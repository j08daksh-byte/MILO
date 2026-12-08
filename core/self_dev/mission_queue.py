"""
MILO Resident Unattended Mission Queue.

Dev-only persistent queue for preauthorized autonomous development goals:
PENDING -> READY -> RUNNING -> VERIFYING -> STAGED / COMPLETED
(or WAITING_FOR_MODEL / NEEDS_FOUNDER / BLOCKED).

Enforces:
- Canonical goal ID + run ID.
- Allowlisted goal templates only.
- Automatic sequential continuation without founder re-prompting.
- Staged proposals at founder gate do NOT block unrelated authorized tasks.
- Anti-promotion: source code remains untouched (founder_approved: false).
- Bounded model expenditure ($0 spend, quota-capped).
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..coordinator import MiloCoordinator
from ..paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, is_production_root
from .attention import AttentionCategory, FounderAttentionQueue
from .gate import FounderApprovalGate
from .goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, build_dev_goal_milestone
from .supervisor import AutonomousDevSupervisor, MilestoneState

logger = logging.getLogger("milo.mission_queue")


class MissionGoalStatus(str, Enum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    STAGED = "STAGED"
    COMPLETED = "COMPLETED"
    WAITING_FOR_MODEL = "WAITING_FOR_MODEL"
    NEEDS_FOUNDER = "NEEDS_FOUNDER"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


@dataclass
class MissionGoalItem:
    goal_id: str
    goal_key: str
    title: str
    status: MissionGoalStatus = MissionGoalStatus.PENDING
    force_fresh: bool = False
    milestone_id: Optional[str] = None
    proposal_id: Optional[str] = None
    staging_id: Optional[str] = None
    worktree_dir: Optional[str] = None
    diff_sha256: Optional[str] = None
    base_revision_digest: Optional[str] = None
    sandbox_test_passed: bool = False
    isolation_mode: Optional[str] = None
    model_calls: int = 0
    tokens_consumed: int = 0
    receipt_sha256: Optional[str] = None
    issue_number: Optional[int] = None
    last_posted_comment_id: Optional[int] = None
    receipt_revision: int = 1
    last_posted_hash: Optional[str] = None
    error: Optional[str] = None
    is_genuine_ai: bool = False
    execution_mode: str = "UNKNOWN"
    objective_spec: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value if isinstance(self.status, MissionGoalStatus) else str(self.status)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> MissionGoalItem:
        d = dict(data)
        d["status"] = MissionGoalStatus(d.get("status", "PENDING"))
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in valid})


class MissionQueueManager:
    """Persistent resident unattended mission queue manager."""

    def __init__(self, workspace_root: str | Path = ACTIVE_WORKSPACE_ROOT):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing mission queue on READ-ONLY production root '{self.ws}'.")

        self.queue_dir = assert_dev_path_contained(self.ws / "data" / "mission_queue", self.ws)
        self.queue_dir.mkdir(parents=True, exist_ok=True)
        self.queue_file = self.queue_dir / "queue.json"
        self.attention_queue = FounderAttentionQueue(workspace_root=str(self.ws))

    def load_queue(self) -> List[MissionGoalItem]:
        if not self.queue_file.exists():
            return []
        try:
            data = json.loads(self.queue_file.read_text(encoding="utf-8"))
            return [MissionGoalItem.from_dict(it) for it in data.get("goals", [])]
        except Exception as exc:
            logger.warning(f"Error loading mission queue: {exc}")
            return []

    def save_queue(self, items: List[MissionGoalItem]) -> None:
        payload = {
            "version": "1.0.0",
            "workspace": str(self.ws),
            "goals": [it.to_dict() for it in items],
            "last_updated": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(self.queue_file, payload)

    def enqueue_goal(
        self,
        goal_key: str,
        *,
        title: Optional[str] = None,
        force_fresh: bool = False,
        issue_number: Optional[int] = None,
        goal_id: Optional[str] = None,
        objective_spec: Optional[Dict[str, Any]] = None,
    ) -> MissionGoalItem:
        clean_key = goal_key.lower().strip()
        if clean_key not in ALLOWED_DEV_GOAL_TEMPLATES:
            raise ValueError(f"Goal key '{clean_key}' is not in allowlisted templates: {sorted(ALLOWED_DEV_GOAL_TEMPLATES)}")

        template = ALLOWED_DEV_GOAL_TEMPLATES[clean_key]
        items = self.load_queue()
        gid = goal_id or f"MQ-GOAL-{len(items) + 1:02d}-{clean_key[:12]}"

        # Prevent duplicate enqueue of exact same active goal_id or active/completed normalized title
        norm_title = " ".join((title or template.title).lower().split())
        for it in items:
            if it.goal_id == gid and it.status in (MissionGoalStatus.PENDING, MissionGoalStatus.READY, MissionGoalStatus.RUNNING):
                return it
            if " ".join(it.title.lower().split()) == norm_title and it.status in (
                MissionGoalStatus.PENDING,
                MissionGoalStatus.READY,
                MissionGoalStatus.RUNNING,
                MissionGoalStatus.STAGED,
                MissionGoalStatus.COMPLETED,
            ):
                return it

        item = MissionGoalItem(
            goal_id=gid,
            goal_key=clean_key,
            title=title or template.title,
            status=MissionGoalStatus.PENDING,
            force_fresh=force_fresh,
            issue_number=issue_number,
            objective_spec=dict(objective_spec or {}),
        )
        items.append(item)
        self.save_queue(items)
        return item

    def auto_enqueue_next_eligible(
        self,
        *,
        candidate_objectives: Sequence[Dict[str, Any]],
        goal_key_map: Dict[str, str],
        journal: Any,
        approved_objective_ids: Optional[Sequence[str]] = None,
        issue_number: Optional[int] = None,
        require_complete_spec: bool = False,
    ) -> Optional[MissionGoalItem]:
        """Use RoadmapSelector + verified learnings to prioritize, decompose, and enqueue the next eligible objective."""
        from ..intelligence.learning_store import ExecutionLearningStore
        from .roadmap_selector import RoadmapSelector

        learnings = []
        try:
            learnings = ExecutionLearningStore(self.ws).query_verified_learnings(limit=10)
        except Exception:
            learnings = []

        selector = RoadmapSelector(sort_by_priority=True)
        plan = selector.prioritize_authorized_objectives(
            candidate_objectives,
            journal,
            approved_objective_ids,
            verified_learnings=learnings,
            require_complete_spec=require_complete_spec,
        )
        selected = plan.get("selected_objective")
        if not selected:
            return None
        next_id = selected["objective_id"]
        if next_id not in goal_key_map:
            return None

        items = self.load_queue()
        norm_title = " ".join(str(selected.get("title") or next_id).lower().split())
        for existing in items:
            if (
                existing.goal_id == f"MQ-{next_id}"
                or " ".join(existing.title.lower().split()) == norm_title
            ) and existing.status in (
                MissionGoalStatus.PENDING,
                MissionGoalStatus.READY,
                MissionGoalStatus.RUNNING,
                MissionGoalStatus.STAGED,
                MissionGoalStatus.COMPLETED,
            ):
                return None

        return self.enqueue_goal(
            goal_key=goal_key_map[next_id],
            title=str(selected.get("title") or next_id),
            issue_number=issue_number,
            goal_id=f"MQ-{next_id}",
            objective_spec={
                "objective_id": next_id,
                "priority_score": selected.get("priority_score"),
                "affected_scope": selected.get("affected_scope") or [],
                "acceptance_criteria": selected.get("acceptance_criteria") or [],
                "resource_estimate": selected.get("resource_estimate") or {},
                "expected_measurable_benefit": selected.get("expected_measurable_benefit") or "",
                "dependencies": selected.get("dependencies") or [],
                "verified_learnings_consulted": len(learnings),
            },
        )

    def get_next_runnable_goal(self) -> Optional[MissionGoalItem]:
        items = self.load_queue()
        for it in items:
            if it.status in (MissionGoalStatus.PENDING, MissionGoalStatus.READY, MissionGoalStatus.RUNNING):
                return it
        return None

    def advance_queue_once(
        self,
        coordinator: Optional[MiloCoordinator] = None,
        supervisor: Optional[AutonomousDevSupervisor] = None,
    ) -> Dict[str, Any]:
        """
        Advance one runnable goal in the mission queue unattended.
        """
        items = self.load_queue()
        target_idx: Optional[int] = None
        for idx, it in enumerate(items):
            if it.status in (MissionGoalStatus.PENDING, MissionGoalStatus.READY, MissionGoalStatus.RUNNING):
                target_idx = idx
                break

        if target_idx is None:
            return {
                "executed_count": 0,
                "status": "IDLE_WAITING_FOR_AUTHORIZED_WORK",
                "remaining_runnable": 0,
            }

        goal = items[target_idx]
        if goal.status == MissionGoalStatus.RUNNING and goal.milestone_id:
            # Check if this was an interrupted run from a previous process restart
            from .worker_registry import WorkerJobRegistry, verify_process_alive
            reg = WorkerJobRegistry(workspace_root=self.ws)
            alive = False
            for job in reg.list_jobs():
                if job.milestone_id == goal.milestone_id and job.state.value == "RUNNING":
                    if verify_process_alive(job.process_identity):
                        alive = True
                        break
            if not alive:
                logger.warning(f"Goal '{goal.goal_id}' was left RUNNING without active process. Recovering from interruption.")
                goal.error = "INTERRUPTED: Worker process was terminated or restarted."

        goal.status = MissionGoalStatus.RUNNING
        goal.started_at = goal.started_at or datetime.now(timezone.utc).isoformat()
        self.save_queue(items)

        coord = coordinator or MiloCoordinator(workspace_root=str(self.ws))
        sup = supervisor or AutonomousDevSupervisor(
            workspace_root=str(self.ws),
            coordinator=coord,
            economy=getattr(coord, "economy", None),
        )

        ms_id = goal.milestone_id or f"MS-MQ-{re.sub(r'[^A-Za-z0-9_-]', '-', goal.goal_id)}-{goal.goal_key.upper()}"
        goal.milestone_id = ms_id
        self.save_queue(items)

        # Roadmap P2: Task-Specific Worktree & Exclusive File Ownership Lease
        template = ALLOWED_DEV_GOAL_TEMPLATES.get(goal.goal_key)
        target_files = list(template.allowed_target_files) if template else []
        from .worktree import TaskWorktreeManager, TaskWorktree, FileOwnershipLeaseError
        wt_mgr = TaskWorktreeManager(workspace_root=self.ws)
        task_wt: Optional[TaskWorktree] = None

        if target_files:
            try:
                task_wt = wt_mgr.acquire_worktree(
                    task_id=goal.goal_id,
                    target_files=target_files,
                    goal_id=ms_id,
                )
                goal.worktree_dir = str(task_wt.worktree_dir)
                goal.base_revision_digest = task_wt.base_revision_digest
                self.save_queue(items)
            except FileOwnershipLeaseError as lease_err:
                goal.status = MissionGoalStatus.BLOCKED
                goal.error = f"Worktree file lease conflict: {lease_err}"
                self.save_queue(items)
                return {
                    "executed_count": 0,
                    "goal_id": goal.goal_id,
                    "status": "BLOCKED",
                    "error": str(lease_err),
                }

        try:
            ms_spec = build_dev_goal_milestone(
                workspace_root=self.ws,
                goal_text=goal.title,
                goal_key=goal.goal_key,
                milestone_id=ms_id,
                approved=True,
                force_fresh=goal.force_fresh,
            )
            sup.submit_milestone(ms_spec)
            report = sup.run_milestone(ms_id)
        except Exception as exc:
            if task_wt is not None:
                wt_mgr.release_leases(goal.goal_id)
            goal.status = MissionGoalStatus.FAILED
            goal.error = str(exc)
            goal.completed_at = datetime.now(timezone.utc).isoformat()
            self.save_queue(items)
            return {
                "executed_count": 1,
                "goal_id": goal.goal_id,
                "status": "FAILED",
                "error": str(exc),
            }

        # Inspect stage test report
        stage_report_file = self.ws / "data" / "self_dev_runs" / ms_id / "stage_test_report.json"
        if stage_report_file.exists():
            try:
                s_data = json.loads(stage_report_file.read_text(encoding="utf-8"))
                goal.sandbox_test_passed = s_data.get("status") == "SUCCESS"
                goal.staging_id = s_data.get("staging_id")
                goal.proposal_id = s_data.get("proposal_id")
                goal.isolation_mode = s_data.get("isolation_mode")
            except Exception:
                pass

        # Finalize worktree staging & deterministic verification ladder
        if task_wt is not None:
            try:
                if goal.staging_id:
                    snapshot_dir = self.ws / "data" / "patch_staging" / goal.staging_id / "snapshot"
                    if snapshot_dir.exists():
                        for rel in task_wt.leased_files:
                            staged_src = snapshot_dir / rel
                            if staged_src.exists():
                                task_wt.stage_file(rel, staged_src.read_text(encoding="utf-8", errors="replace"))
                wt_res = task_wt.finalize_for_staging()
                goal.diff_sha256 = wt_res.get("diff_sha256")
                goal.worktree_dir = wt_res.get("worktree_dir")
            except Exception as wt_err:
                logger.warning(f"Error finalizing worktree for {goal.goal_id}: {wt_err}")
                wt_mgr.release_leases(goal.goal_id)

        # Inspect worker receipts for tokens
        receipts_dir = self.ws / "data" / "worker_jobs" / "receipts"
        if receipts_dir.exists():
            for rf in receipts_dir.glob(f"*{ms_id}*.receipt.json"):
                try:
                    r_data = json.loads(rf.read_text(encoding="utf-8"))
                    toks = int((r_data.get("usage") or {}).get("total_tokens") or 0)
                    if toks > 0:
                        goal.tokens_consumed += toks
                        goal.model_calls += 1
                        goal.receipt_sha256 = r_data.get("receipt_sha256")
                except Exception:
                    pass

        # Check supervisor state and failure classification
        ms_loaded = sup.load_milestone(ms_id)
        if ms_loaded.state == MilestoneState.AWAITING_APPROVAL:
            goal.status = MissionGoalStatus.STAGED
            goal.completed_at = datetime.now(timezone.utc).isoformat()
        elif ms_loaded.state == MilestoneState.COMPLETED:
            goal.status = MissionGoalStatus.COMPLETED
            goal.completed_at = datetime.now(timezone.utc).isoformat()
        elif ms_loaded.state == MilestoneState.PAUSED_QUOTA:
            goal.status = MissionGoalStatus.WAITING_FOR_MODEL
            goal.error = ms_loaded.error or "Paused for quota recovery."
        elif ms_loaded.state == MilestoneState.BLOCKED:
            goal.status = MissionGoalStatus.BLOCKED
            goal.error = ms_loaded.error or "Milestone blocked by security or governance gate."
        else:
            from .failure_watchdog import classify_failure, FailureCategory
            cat = classify_failure(ms_loaded.error)
            if cat == FailureCategory.PROVIDER_QUOTA:
                goal.status = MissionGoalStatus.WAITING_FOR_MODEL
            elif cat in (FailureCategory.AUTH_FAILURE, FailureCategory.SANDBOX_ERROR):
                goal.status = MissionGoalStatus.BLOCKED
            else:
                goal.status = MissionGoalStatus.FAILED
            goal.error = ms_loaded.error or "Did not reach AWAITING_APPROVAL."
            goal.completed_at = datetime.now(timezone.utc).isoformat()

        self.save_queue(items)

        # Post GitHub receipt with durable deduplication and revision tracking
        comment_id = goal.last_posted_comment_id
        html_url = None
        if goal.issue_number:
            cur_hash = f"{goal.status.value}:{goal.sandbox_test_passed}:{goal.proposal_id}:{goal.staging_id}:{goal.tokens_consumed}:{goal.model_calls}:{goal.diff_sha256}"
            if goal.last_posted_comment_id and goal.last_posted_hash == cur_hash:
                logger.info(f"Receipt for '{goal.goal_id}' already published (comment #{goal.last_posted_comment_id}). Skipping duplicate.")
            else:
                try:
                    from .github_inbox import GitHubInboxManager, build_system_coding_task_receipt
                    gh_inbox = GitHubInboxManager(workspace_root=self.ws)
                    supersedes_id = goal.last_posted_comment_id if goal.last_posted_hash else None
                    if supersedes_id:
                        goal.receipt_revision += 1

                    rcpt_body = build_system_coding_task_receipt(
                        workspace_root=self.ws,
                        task_id=goal.goal_id,
                        goal_key=goal.goal_key,
                        milestone_id=ms_id,
                        report=report,
                        revision=goal.receipt_revision,
                        supersedes_comment_id=supersedes_id,
                    )
                    tag = f"<!-- milo-task-receipt: {goal.goal_id} -->\n"
                    res = gh_inbox.client.post_comment(gh_inbox.repo, goal.issue_number, f"{tag}{rcpt_body}")
                    comment_id = res.get("id")
                    html_url = res.get("html_url")
                    goal.last_posted_comment_id = comment_id
                    goal.last_posted_hash = cur_hash
                    self.save_queue(items)
                except Exception as gh_post_err:
                    logger.warning(f"Could not post GitHub receipt for {goal.goal_id}: {gh_post_err}")

        # Check remaining runnable
        remaining = sum(1 for it in items if it.status in (MissionGoalStatus.PENDING, MissionGoalStatus.READY, MissionGoalStatus.RUNNING))

        return {
            "executed_count": 1,
            "goal_id": goal.goal_id,
            "goal_key": goal.goal_key,
            "status": goal.status.value,
            "proposal_id": goal.proposal_id,
            "staging_id": goal.staging_id,
            "sandbox_test_passed": goal.sandbox_test_passed,
            "worktree_dir": goal.worktree_dir,
            "diff_sha256": goal.diff_sha256,
            "base_revision_digest": goal.base_revision_digest,
            "model_calls": goal.model_calls,
            "tokens_consumed": goal.tokens_consumed,
            "comment_id": comment_id,
            "html_url": html_url,
            "remaining_runnable": remaining,
        }

