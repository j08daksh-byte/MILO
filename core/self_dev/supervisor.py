"""
MILO Core Self-Development — Autonomous Development Supervisor V1 (M3).

Orchestrates an approved milestone into persistent, independently verifiable
subtasks using MiloCoordinator, TaskStore, TokenQuotaEconomy, ContextPruner,
MemoryIndex, and FounderApprovalGate.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from ..council.economy import EconomyMode, QuotaExhaustedPauseError, TokenQuotaEconomy
from ..council.pruner import ContextPruner
from .attention import AttentionCategory, FounderAttentionQueue, ResolutionState
from .worker_registry import RecoveryClassification, WorkerJobState

if TYPE_CHECKING:
    from ..coordinator import MiloCoordinator

logger = logging.getLogger("milo.self_dev.supervisor")


class MilestoneState(str, Enum):
    APPROVED_MILESTONE = "APPROVED_MILESTONE"
    PLAN_SUBTASKS = "PLAN_SUBTASKS"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING_FOR_WORKER = "WAITING_FOR_WORKER"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    RETRYABLE_FAILURE = "RETRYABLE_FAILURE"
    PAUSED_QUOTA = "PAUSED_QUOTA"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


@dataclass
class SubtaskSpec:
    """Persistent bounded subtask within a milestone."""
    subtask_id: str
    title: str
    objective: str
    depends_on: List[str] = field(default_factory=list)
    execution_mode: str = "deterministic"  # "deterministic" | "standard"
    execution_policy: str = "SAFE_RESTRICTED"  # "READ_ONLY" | "SAFE_RESTRICTED"
    model: Optional[str] = None
    effort: Optional[str] = None
    timeout: Optional[float] = None
    include_memory: bool = True
    target_files: List[str] = field(default_factory=list)
    test_cmd: Optional[List[str]] = None
    max_retries: int = 2
    attempt: int = 0
    requires_approval: bool = False
    founder_approved: bool = False
    state: MilestoneState = MilestoneState.QUEUED
    evidence: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    invocation_id: Optional[str] = None
    worker_cmd: Optional[List[str]] = None
    consequential: bool = False
    founder_approved_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value if isinstance(self.state, MilestoneState) else str(self.state)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SubtaskSpec:
        d = dict(data)
        d["state"] = MilestoneState(d.get("state", "QUEUED"))
        valid_fields = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in d.items() if k in valid_fields}
        return cls(**filtered)


def _parse_iso_timestamp(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp into UTC-aware datetime, returning None if absent/invalid."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _coerce_nonnegative_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num < 0 or num != num:  # reject negative or NaN
        return None
    return round(num, 3)


def _duration_from_timestamps(started_at: Optional[str], finished_at: Optional[str]) -> Optional[float]:
    st = _parse_iso_timestamp(started_at)
    fin = _parse_iso_timestamp(finished_at)
    if st is None or fin is None or fin < st:
        return None
    return round((fin - st).total_seconds(), 3)


@dataclass
class MilestoneSpec:
    """Persistent milestone manifest."""
    milestone_id: str
    title: str
    approved: bool = False
    subtasks: List[SubtaskSpec] = field(default_factory=list)
    state: MilestoneState = MilestoneState.APPROVED_MILESTONE
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    error: Optional[str] = None
    retry_of: Optional[str] = None
    test_only: bool = False
    historical: bool = False
    expires_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        out = {
            "milestone_id": self.milestone_id,
            "title": self.title,
            "approved": self.approved,
            "state": self.state.value if isinstance(self.state, MilestoneState) else str(self.state),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "error": self.error,
            "retry_of": self.retry_of,
            "subtasks": [s.to_dict() for s in self.subtasks],
        }
        if self.started_at is not None:
            out["started_at"] = self.started_at
        if self.completed_at is not None:
            out["completed_at"] = self.completed_at
        if self.test_only:
            out["test_only"] = True
        if self.historical:
            out["historical"] = True
        if self.expires_at is not None:
            out["expires_at"] = self.expires_at
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> MilestoneSpec:
        return cls(
            milestone_id=data["milestone_id"],
            title=data["title"],
            approved=(data.get("approved") is True),
            state=MilestoneState(data.get("state", "APPROVED_MILESTONE")),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            error=data.get("error"),
            retry_of=data.get("retry_of"),
            test_only=bool(data.get("test_only", False)),
            historical=bool(data.get("historical", False)),
            expires_at=data.get("expires_at"),
            subtasks=[SubtaskSpec.from_dict(s) for s in data.get("subtasks", [])],
        )


@dataclass
class MilestoneReport:
    """Concise final report of milestone execution with explicit runtime timing telemetry."""
    milestone_id: str
    state: MilestoneState
    completed_subtasks: int
    total_subtasks: int
    elapsed_seconds: Optional[float] = None
    active_seconds: Optional[float] = None
    step_durations: Dict[str, Optional[float]] = field(default_factory=dict)
    timing_metadata: Dict[str, Any] = field(default_factory=dict)
    evidence: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "milestone_id": self.milestone_id,
            "state": self.state.value if isinstance(self.state, MilestoneState) else str(self.state),
            "completed_subtasks": self.completed_subtasks,
            "total_subtasks": self.total_subtasks,
            "elapsed_seconds": self.elapsed_seconds,
            "active_seconds": self.active_seconds,
            "step_durations": dict(self.step_durations),
            "timing_metadata": dict(self.timing_metadata),
            "evidence": dict(self.evidence),
            "error": self.error,
        }


def compute_milestone_timing(
    milestone: MilestoneSpec,
    *,
    coordinator: Optional[Any] = None,
    workspace_root: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Derive restart-safe elapsed wall-clock time, active worker sum, and per-step durations.

    - elapsed_seconds: Wall-clock duration from earliest milestone/step start (or creation) to
      completion (for terminal states) or report time (for non-terminal states). Includes waits.
      None if timestamps are absent or malformed.
    - active_seconds: Sum of measured non-None step_durations from verified worker receipts,
      task records, or persisted subtask evidence (excludes queue/approval/restart waits).
      None if no subtask has measured duration evidence.
    """
    ws = Path(workspace_root or getattr(coordinator, "workspace_root", None) or ".").resolve()

    registry = getattr(coordinator, "worker_job_registry", None)
    if registry is None and (ws / "data" / "worker_jobs").exists():
        from .worker_registry import WorkerJobRegistry
        registry = WorkerJobRegistry(workspace_root=str(ws))

    task_store = getattr(coordinator, "task_store", None)
    if task_store is None and (ws / "data" / "tasks").exists():
        from ..task_store import TaskStore
        task_store = TaskStore(storage_dir=str(ws / "data" / "tasks"))

    jobs_by_subtask: Dict[str, Any] = {}
    if registry is not None:
        try:
            for job in registry.list_jobs():
                if job.milestone_id == milestone.milestone_id:
                    jobs_by_subtask[job.subtask_id] = job
        except Exception:
            pass

    step_durations: Dict[str, Optional[float]] = {}
    step_sources: Dict[str, str] = {}
    missing_steps: List[str] = []
    start_candidates: List[datetime] = []
    finish_candidates: List[datetime] = []

    for dt_raw in (milestone.started_at, milestone.created_at):
        dt = _parse_iso_timestamp(dt_raw)
        if dt is not None:
            start_candidates.append(dt)

    for s in milestone.subtasks:
        dur: Optional[float] = None
        src = "missing"
        inv_id = s.invocation_id

        # 1. Sealed worker receipt + registry job evidence (highest trust across restarts)
        job = None
        if registry is not None:
            try:
                job = registry.get_job(inv_id) if inv_id else jobs_by_subtask.get(s.subtask_id)
                if job is None:
                    job = jobs_by_subtask.get(s.subtask_id)
            except Exception:
                job = jobs_by_subtask.get(s.subtask_id)
        if job is not None and registry is not None:
            for j_ts in (job.started_at, job.created_at):
                dt = _parse_iso_timestamp(j_ts)
                if dt is not None:
                    start_candidates.append(dt)
            try:
                r_status, receipt, _ = registry.read_and_validate_receipt(job)
            except Exception:
                r_status, receipt = "MISSING", None
            if r_status == "VALID" and isinstance(receipt, dict):
                r_start = receipt.get("started_at") or job.started_at or job.created_at
                r_fin = receipt.get("finished_at") or job.finished_at
                for dt_raw in (r_start,):
                    dt = _parse_iso_timestamp(dt_raw)
                    if dt is not None:
                        start_candidates.append(dt)
                for dt_raw in (r_fin,):
                    dt = _parse_iso_timestamp(dt_raw)
                    if dt is not None:
                        finish_candidates.append(dt)
                dur = _coerce_nonnegative_float(receipt.get("duration_seconds"))
                if dur is None:
                    dur = _duration_from_timestamps(r_start, r_fin)
                if dur is not None:
                    src = "worker_receipt"

        # 2. TaskStore persisted TaskRecord
        if task_store is not None and inv_id:
            try:
                rec = task_store.get_task(inv_id)
            except Exception:
                rec = None
            if rec is not None:
                dt_s = _parse_iso_timestamp(rec.started_at or rec.created_at)
                if dt_s is not None:
                    start_candidates.append(dt_s)
                dt_f = _parse_iso_timestamp(rec.completed_at)
                if dt_f is not None:
                    finish_candidates.append(dt_f)
                if dur is None:
                    exec_ok = isinstance(rec.result, dict) and rec.result.get("execution_completed") is True
                    cand_dur = _coerce_nonnegative_float(rec.duration_seconds)
                    if cand_dur is not None and (cand_dur > 0.0 or exec_ok):
                        dur = cand_dur
                        src = "task_store"
                    elif exec_ok:
                        cand_dur = _duration_from_timestamps(rec.started_at, rec.completed_at)
                        if cand_dur is not None:
                            dur = cand_dur
                            src = "task_store"

        # 3. Persisted SubtaskSpec.evidence timing
        ev = s.evidence if isinstance(s.evidence, dict) else {}
        if ev:
            dt_s = _parse_iso_timestamp(ev.get("started_at"))
            if dt_s is not None:
                start_candidates.append(dt_s)
            dt_f = _parse_iso_timestamp(ev.get("finished_at"))
            if dt_f is not None:
                finish_candidates.append(dt_f)
            if dur is None:
                cand_dur = _coerce_nonnegative_float(ev.get("duration_seconds"))
                if cand_dur is None:
                    cand_dur = _duration_from_timestamps(ev.get("started_at"), ev.get("finished_at"))
                if cand_dur is not None:
                    dur = cand_dur
                    src = str(ev.get("timing_source") or "subtask_evidence")

        step_durations[s.subtask_id] = dur
        step_sources[s.subtask_id] = src
        if dur is None:
            missing_steps.append(s.subtask_id)

    measured = [v for v in step_durations.values() if v is not None]
    active_seconds: Optional[float] = round(sum(measured), 3) if measured else None

    is_terminal = milestone.state in (
        MilestoneState.COMPLETED,
        MilestoneState.FAILED,
        MilestoneState.BLOCKED,
    )
    start_dt = min(start_candidates) if start_candidates else None
    if start_dt is None:
        elapsed_seconds: Optional[float] = None
    elif is_terminal:
        for dt_raw in (milestone.completed_at, milestone.updated_at):
            dt = _parse_iso_timestamp(dt_raw)
            if dt is not None:
                finish_candidates.append(dt)
        end_dt = max(finish_candidates) if finish_candidates else None
        elapsed_seconds = (
            round((end_dt - start_dt).total_seconds(), 3)
            if (end_dt is not None and end_dt >= start_dt)
            else None
        )
    else:
        now_dt = now or datetime.now(timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        if finish_candidates:
            now_dt = max(now_dt, max(finish_candidates))
        elapsed_seconds = round((now_dt - start_dt).total_seconds(), 3) if now_dt >= start_dt else None

    return {
        "elapsed_seconds": elapsed_seconds,
        "active_seconds": active_seconds,
        "step_durations": step_durations,
        "timing_metadata": {
            "elapsed_definition": "Wall-clock seconds from milestone start/creation to completion or active report timestamp (includes waits and restarts).",
            "active_definition": "Sum of measured subtask execution durations from verified worker receipts, task records, or persisted evidence (excludes waits).",
            "step_sources": step_sources,
            "missing_steps": missing_steps,
            "measured_steps": len(measured),
            "total_steps": len(milestone.subtasks),
            "authoring_provenance": "IDE/CTO-authored follow-up (not recovered #000003 autonomous output)",
        },
    }


class AutonomousDevSupervisor:
    """
    Durable, crash-resumable, quota-aware supervisor reusing MILO's
    existing coordinator, economy, memory, pruner, and approval gate.
    """

    def __init__(
        self,
        workspace_root: str,
        coordinator: MiloCoordinator,
        economy: Optional[TokenQuotaEconomy] = None,
        memory_index: Optional[Any] = None,
        pruner: Optional[ContextPruner] = None,
        state_dir: Optional[str] = None,
        attention_queue: Optional[FounderAttentionQueue] = None,
        worker_registry: Optional[Dict[str, Any]] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.coordinator = coordinator
        self.economy = economy or getattr(coordinator, "economy", None)
        self.memory_index = memory_index or getattr(coordinator, "memory_index", None)
        self.pruner = pruner or ContextPruner()
        self.state_dir = Path(state_dir or (self.workspace_root / "data" / "milestones")).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.attention_queue = attention_queue or FounderAttentionQueue(workspace_root=str(self.workspace_root))
        self.worker_registry: Dict[str, Any] = worker_registry if worker_registry is not None else {}

    def _manifest_path(self, milestone_id: str) -> Path:
        return self.state_dir / f"{milestone_id}.json"

    def _save_milestone(self, milestone: MilestoneSpec) -> None:
        milestone.updated_at = datetime.now(timezone.utc).isoformat()
        target = self._manifest_path(milestone.milestone_id)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{milestone.milestone_id}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(milestone.to_dict(), f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            for attempt in range(8):
                try:
                    os.replace(tmp, target)
                    break
                except PermissionError:
                    if attempt == 7:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def load_milestone(self, milestone_id: str) -> MilestoneSpec:
        path = self._manifest_path(milestone_id)
        if not path.exists():
            raise FileNotFoundError(f"Milestone '{milestone_id}' not found at '{path}'.")
        for attempt in range(4):
            try:
                return MilestoneSpec.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (PermissionError, json.JSONDecodeError):
                if attempt == 3:
                    raise
                time.sleep(0.02 * (attempt + 1))

    def submit_milestone(self, milestone: MilestoneSpec) -> MilestoneSpec:
        """Accept an approved milestone, transition through PLAN_SUBTASKS -> QUEUED, and persist."""
        if not milestone.approved:
            raise PermissionError(f"Milestone '{milestone.milestone_id}' is not founder-approved.")

        milestone.state = MilestoneState.PLAN_SUBTASKS
        self._save_milestone(milestone)

        if not milestone.subtasks:
            milestone.subtasks = [
                SubtaskSpec(
                    subtask_id=f"{milestone.milestone_id}-S1",
                    title=milestone.title,
                    objective=milestone.title,
                    execution_mode="deterministic",
                )
            ]
        milestone.state = MilestoneState.QUEUED
        self._save_milestone(milestone)
        return milestone

    def _emit_attention(
        self,
        category: AttentionCategory,
        milestone: MilestoneSpec,
        reason: str,
        required_action: str,
        subtask: Optional[SubtaskSpec] = None,
    ) -> None:
        evidence = str(self._manifest_path(milestone.milestone_id))
        self.attention_queue.raise_item(
            category=category,
            milestone_id=milestone.milestone_id,
            subtask_id=subtask.subtask_id if subtask else None,
            reason=reason,
            required_action=required_action,
            evidence_path=evidence,
        )

    @staticmethod
    def _normalized_targets(paths: List[str]) -> set[str]:
        return {str(p).replace("\\", "/").strip().lower() for p in paths if str(p).strip()}

    def approve_subtask(
        self,
        milestone_id: str,
        subtask_id: str,
        note: Optional[str] = None,
    ) -> MilestoneSpec:
        """Record explicit founder approval for one gated subtask and clear its attention alert."""
        milestone = self.load_milestone(milestone_id)
        target = next((s for s in milestone.subtasks if s.subtask_id == subtask_id), None)
        if target is None:
            raise KeyError(f"Subtask '{subtask_id}' not found in milestone '{milestone_id}'.")
        target.founder_approved = True
        if target.state == MilestoneState.AWAITING_APPROVAL:
            target.state = MilestoneState.QUEUED
        if milestone.state == MilestoneState.AWAITING_APPROVAL:
            milestone.state = MilestoneState.QUEUED
        milestone.error = None
        self._save_milestone(milestone)
        self.attention_queue.resolve_item(
            milestone_id=milestone_id,
            subtask_id=subtask_id,
            state=ResolutionState.RESOLVED,
            note=note or "Approved by founder",
        )
        return milestone

    def _next_ready_subtask(self, milestone: MilestoneSpec) -> Optional[SubtaskSpec]:
        waiting = next((s for s in milestone.subtasks if s.state == MilestoneState.WAITING_FOR_WORKER), None)
        if waiting is not None:
            return waiting

        completed_ids = {s.subtask_id for s in milestone.subtasks if s.state == MilestoneState.COMPLETED}
        locked_targets: set[str] = set()
        for s in milestone.subtasks:
            if s.state == MilestoneState.AWAITING_APPROVAL or (
                s.requires_approval and not s.founder_approved and all(dep in completed_ids for dep in s.depends_on)
            ):
                locked_targets.update(self._normalized_targets(s.target_files))

        for s in milestone.subtasks:
            if s.state in (
                MilestoneState.COMPLETED,
                MilestoneState.FAILED,
                MilestoneState.AWAITING_APPROVAL,
                MilestoneState.BLOCKED,
                MilestoneState.PAUSED_QUOTA,
            ):
                continue
            if not all(dep in completed_ids for dep in s.depends_on):
                continue
            # Unrelated isolated subtasks may continue while another branch is awaiting approval,
            # provided they do not require approval themselves or overlap pending-approval target files.
            if not (s.requires_approval and not s.founder_approved):
                if locked_targets and (self._normalized_targets(s.target_files) & locked_targets):
                    continue
            return s
        return None

    def _verify_subtask(
        self,
        subtask: SubtaskSpec,
        verifiers: Optional[Dict[str, Callable[[], bool]]],
    ) -> bool:
        if verifiers and subtask.subtask_id in verifiers:
            return bool(verifiers[subtask.subtask_id]())
        if subtask.test_cmd:
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
            proc = subprocess.run(
                subtask.test_cmd,
                cwd=str(self.workspace_root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                creationflags=cflags,
            )
            return proc.returncode == 0
        return True

    def _build_report(self, milestone: MilestoneSpec) -> MilestoneReport:
        completed = sum(1 for s in milestone.subtasks if s.state == MilestoneState.COMPLETED)
        timing = compute_milestone_timing(
            milestone,
            coordinator=self.coordinator,
            workspace_root=self.workspace_root,
        )
        return MilestoneReport(
            milestone_id=milestone.milestone_id,
            state=milestone.state,
            completed_subtasks=completed,
            total_subtasks=len(milestone.subtasks),
            elapsed_seconds=timing["elapsed_seconds"],
            active_seconds=timing["active_seconds"],
            step_durations=timing["step_durations"],
            timing_metadata=timing["timing_metadata"],
            evidence={s.subtask_id: s.evidence for s in milestone.subtasks if s.evidence},
            error=milestone.error,
        )

    def run_milestone(
        self,
        milestone_id: str,
        deterministic_handlers: Optional[Dict[str, Callable[[], Any]]] = None,
        verifiers: Optional[Dict[str, Callable[[], bool]]] = None,
        max_steps: Optional[int] = None,
        stop_when_waiting: bool = False,
    ) -> MilestoneReport:
        """
        Execute or resume a milestone until COMPLETED, PAUSED_QUOTA, AWAITING_APPROVAL,
        WAITING_FOR_WORKER (when stop_when_waiting=True), FAILED, or max_steps checkpoint is reached.
        """
        milestone = self.load_milestone(milestone_id)
        if not milestone.approved:
            raise PermissionError(f"Milestone '{milestone_id}' is not founder-approved.")

        if milestone.state == MilestoneState.COMPLETED:
            return self._build_report(milestone)

        steps_executed = 0
        while True:
            if max_steps is not None and steps_executed >= max_steps:
                milestone.state = MilestoneState.QUEUED
                self._save_milestone(milestone)
                return self._build_report(milestone)

            subtask = self._next_ready_subtask(milestone)
            if subtask is None:
                now_iso = datetime.now(timezone.utc).isoformat()
                if all(s.state == MilestoneState.COMPLETED for s in milestone.subtasks):
                    milestone.state = MilestoneState.COMPLETED
                    milestone.completed_at = milestone.completed_at or now_iso
                    self._save_milestone(milestone)
                    self._emit_attention(
                        category=AttentionCategory.MILESTONE_COMPLETED,
                        milestone=milestone,
                        reason=f"Milestone '{milestone.title}' completed all {len(milestone.subtasks)} subtask(s).",
                        required_action="Review final artifacts when convenient.",
                    )
                elif any(s.state == MilestoneState.BLOCKED for s in milestone.subtasks):
                    milestone.state = MilestoneState.BLOCKED
                    milestone.completed_at = milestone.completed_at or now_iso
                    milestone.error = milestone.error or "Milestone blocked on ambiguous/interrupted worker outcome."
                    self._save_milestone(milestone)
                elif any(s.state == MilestoneState.AWAITING_APPROVAL for s in milestone.subtasks):
                    milestone.state = MilestoneState.AWAITING_APPROVAL
                    self._save_milestone(milestone)
                elif any(s.state == MilestoneState.PAUSED_QUOTA for s in milestone.subtasks):
                    milestone.state = MilestoneState.PAUSED_QUOTA
                    milestone.error = milestone.error or "Subtask paused waiting for model quota recovery."
                    self._save_milestone(milestone)
                else:
                    milestone.state = MilestoneState.FAILED
                    milestone.completed_at = milestone.completed_at or now_iso
                    milestone.error = "Blocked dependencies or incomplete subtasks."
                    self._save_milestone(milestone)
                    self._emit_attention(
                        category=AttentionCategory.TASK_BLOCKED,
                        milestone=milestone,
                        reason=milestone.error,
                        required_action="Inspect blocked subtask dependencies.",
                    )
                return self._build_report(milestone)

            # Approval gate check: block only this gated subtask (and its dependents), allowing
            # unrelated isolated ready subtasks to proceed if any exist.
            if subtask.requires_approval and not subtask.founder_approved:
                subtask.state = MilestoneState.AWAITING_APPROVAL
                self._save_milestone(milestone)
                self._emit_attention(
                    category=AttentionCategory.APPROVAL_REQUIRED,
                    milestone=milestone,
                    subtask=subtask,
                    reason=f"Subtask '{subtask.subtask_id}' ({subtask.title}) requires explicit founder approval.",
                    required_action=f"Approve subtask '{subtask.subtask_id}' in FounderApprovalGate/Supervisor before continuing.",
                )
                continue

            durable_job = None
            durable_cls = None

            # Resuming an in-flight async or durable worker without re-dispatching
            if subtask.state == MilestoneState.WAITING_FOR_WORKER or (
                subtask.execution_mode == "durable_worker"
                and subtask.state == MilestoneState.RUNNING
                and subtask.invocation_id
                and self.coordinator.worker_job_registry.get_job(subtask.invocation_id) is not None
            ):
                task_id = subtask.invocation_id or f"{milestone.milestone_id}:{subtask.subtask_id}:att{subtask.attempt}"
                if subtask.execution_mode == "durable_worker":
                    rec, durable_job, durable_cls = self.coordinator.collect_durable_worker(task_id)
                else:
                    job_handle = self.worker_registry.get(task_id)
                    rec = self.coordinator.complete_worker_task(
                        task_id=task_id,
                        job_handle=job_handle,
                        timeout=subtask.timeout,
                        routed_model=subtask.model,
                        invocation_id=task_id,
                    )
            else:
                # Quota pre-check for model subtasks (skip deterministic custom commands)
                uses_model = subtask.execution_mode != "deterministic" and subtask.worker_cmd is None
                if uses_model and self.economy is not None:
                    if self.economy.get_mode() == EconomyMode.PAUSED_QUOTA:
                        subtask.state = MilestoneState.PAUSED_QUOTA
                        subtask.error = "PAUSED_QUOTA: Economy mode is PAUSED_QUOTA"
                        milestone.state = MilestoneState.PAUSED_QUOTA
                        milestone.error = subtask.error
                        self._save_milestone(milestone)
                        self._emit_attention(
                            category=AttentionCategory.QUOTA_EXHAUSTED,
                            milestone=milestone,
                            subtask=subtask,
                            reason=subtask.error,
                            required_action="Wait for quota reset or switch tier.",
                        )
                        steps_executed += 1
                        continue

                    try:
                        self.economy.route_task_economically(
                            task_id=f"{milestone.milestone_id}:{subtask.subtask_id}",
                            task_prompt=subtask.objective,
                            consequential=subtask.consequential,
                        )
                    except QuotaExhaustedPauseError as q_err:
                        subtask.state = MilestoneState.PAUSED_QUOTA
                        subtask.error = str(q_err)
                        milestone.state = MilestoneState.PAUSED_QUOTA
                        milestone.error = str(q_err)
                        self._save_milestone(milestone)
                        self._emit_attention(
                            category=AttentionCategory.QUOTA_EXHAUSTED,
                            milestone=milestone,
                            subtask=subtask,
                            reason=str(q_err),
                            required_action="Wait for quota window reset or switch model tier.",
                        )
                        steps_executed += 1
                        continue

                # Idempotent invocation_id recovery if a prior process completed TaskStore before manifest save
                if subtask.state == MilestoneState.RUNNING and subtask.invocation_id:
                    recovered_rec = self.coordinator.task_store.get_task(subtask.invocation_id)
                    if recovered_rec is not None and recovered_rec.state.value == "COMPLETED":
                        task_id = subtask.invocation_id
                        rec = recovered_rec
                        recovered_already = True
                    else:
                        recovered_already = False
                else:
                    recovered_already = False

                if not recovered_already:
                    from ..task_store import TaskState
                    while True:
                        subtask.attempt += 1
                        task_id = f"{milestone.milestone_id}:{subtask.subtask_id}:att{subtask.attempt}"
                        existing_t = self.coordinator.task_store.get_task(task_id)
                        if existing_t is None:
                            break
                        if existing_t.state == TaskState.COMPLETED:
                            task_id = subtask.invocation_id = existing_t.task_id
                            rec = existing_t
                            recovered_already = True
                            break
                        # If existing attempt is FAILED or stale, try next attempt index
                        if subtask.attempt > 10:
                            break
                    subtask.invocation_id = task_id
                    subtask.state = MilestoneState.RUNNING
                    milestone.state = MilestoneState.RUNNING
                    if milestone.started_at is None:
                        milestone.started_at = datetime.now(timezone.utc).isoformat()
                    self._save_milestone(milestone)

                    prompt_text = subtask.objective
                    if subtask.error:
                        _, _prune_report = self.pruner.assemble_briefing(
                            objective=subtask.objective,
                            security_invariants=["Follow AGENTS.md workspace confinement and zero-cost rules."],
                            test_results=subtask.error,
                        )
                        prompt_text = f"{subtask.objective}\n\nPrevious attempt error:\n{subtask.error[-1500:]}"

                    if subtask.execution_mode == "durable_worker":
                        rec, durable_job = self.coordinator.dispatch_durable_worker(
                            task_id=task_id,
                            milestone_id=milestone.milestone_id,
                            subtask_id=subtask.subtask_id,
                            prompt=prompt_text,
                            worker_cmd=subtask.worker_cmd,
                            timeout=subtask.timeout,
                            target_paths=subtask.target_files or None,
                            include_memory=subtask.include_memory,
                            consequential=subtask.consequential,
                            model=subtask.model,
                            execution_policy=subtask.execution_policy,
                            effort=subtask.effort,
                            load_scoped_source_for_targets=(
                                subtask.subtask_id == "STEP-2-PROPOSE"
                                and bool(subtask.target_files)
                                and "\n\nApproved Target Source & Baseline Digests:\n" not in prompt_text
                            ),
                        )
                        if durable_job.state in (WorkerJobState.DISPATCHING, WorkerJobState.RUNNING):
                            subtask.state = MilestoneState.WAITING_FOR_WORKER
                            milestone.state = MilestoneState.WAITING_FOR_WORKER
                            self._save_milestone(milestone)
                            if stop_when_waiting:
                                return self._build_report(milestone)
                            rec, durable_job, durable_cls = self.coordinator.collect_durable_worker(task_id)
                        elif durable_job.state in (WorkerJobState.COMPLETED, WorkerJobState.FAILED, WorkerJobState.INTERRUPTED, WorkerJobState.UNKNOWN_OUTCOME):
                            rec, durable_job, durable_cls = self.coordinator.collect_durable_worker(task_id)
                    elif subtask.execution_mode == "async_worker":
                        rec, job_handle = self.coordinator.dispatch_worker_task(
                            task_id=task_id,
                            prompt=prompt_text,
                            timeout=subtask.timeout,
                            target_paths=subtask.target_files or None,
                            include_memory=subtask.include_memory,
                            model=subtask.model,
                            invocation_id=task_id,
                            execution_policy=subtask.execution_policy,
                            effort=subtask.effort,
                        )
                        if job_handle is not None:
                            self.worker_registry[task_id] = job_handle
                        if rec.state.value == "RUNNING":
                            subtask.state = MilestoneState.WAITING_FOR_WORKER
                            milestone.state = MilestoneState.WAITING_FOR_WORKER
                            self._save_milestone(milestone)
                            if stop_when_waiting:
                                return self._build_report(milestone)
                            rec = self.coordinator.complete_worker_task(
                                task_id=task_id,
                                job_handle=self.worker_registry.get(task_id),
                                timeout=subtask.timeout,
                                routed_model=subtask.model,
                                invocation_id=task_id,
                            )
                    else:
                        det_fn = deterministic_handlers.get(subtask.subtask_id) if deterministic_handlers else None
                        rec = self.coordinator.execute_task(
                            task_id=task_id,
                            prompt=prompt_text,
                            timeout=subtask.timeout,
                            target_paths=subtask.target_files or None,
                            include_memory=subtask.include_memory,
                            execution_mode=subtask.execution_mode,
                            model=subtask.model,
                            deterministic_fn=det_fn,
                            invocation_id=task_id,
                            execution_policy=subtask.execution_policy,
                            effort=subtask.effort,
                        )

            # Ambiguous / UNKNOWN_OUTCOME worker must stop cleanly without silent retry
            if durable_job is not None and (
                durable_job.state == WorkerJobState.UNKNOWN_OUTCOME
                or durable_cls == RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME
            ):
                err_msg = durable_job.error or rec.error or "Ambiguous worker outcome; manual inspection required."
                subtask.state = MilestoneState.BLOCKED
                subtask.error = err_msg
                milestone.state = MilestoneState.BLOCKED
                milestone.completed_at = milestone.completed_at or datetime.now(timezone.utc).isoformat()
                milestone.error = err_msg
                self._save_milestone(milestone)
                self._emit_attention(
                    category=AttentionCategory.TASK_BLOCKED,
                    milestone=milestone,
                    subtask=subtask,
                    reason=err_msg,
                    required_action=f"Inspect receipt/registry for '{task_id}' before re-running.",
                )
                return self._build_report(milestone)

            # Handle quota pause or security denial from execution
            if (rec.result or {}).get("is_tool_denial"):
                self._emit_attention(
                    category=AttentionCategory.SECURITY_WARNING,
                    milestone=milestone,
                    subtask=subtask,
                    reason=rec.error or f"Permission/tool denial in subtask '{subtask.subtask_id}'.",
                    required_action="Inspect sandbox/permission boundaries before retrying.",
                )

            subtask_uses_model = subtask.execution_mode != "deterministic" and subtask.worker_cmd is None
            task_had_quota_err = bool((rec.result or {}).get("is_quota_error"))

            if task_had_quota_err or (subtask_uses_model and self.economy is not None and self.economy.get_mode() == EconomyMode.PAUSED_QUOTA):
                subtask.state = MilestoneState.PAUSED_QUOTA
                subtask.error = rec.error or "PAUSED_QUOTA"
                milestone.state = MilestoneState.PAUSED_QUOTA
                milestone.error = subtask.error
                self._save_milestone(milestone)
                self._emit_attention(
                    category=AttentionCategory.QUOTA_EXHAUSTED,
                    milestone=milestone,
                    subtask=subtask,
                    reason=milestone.error,
                    required_action="Wait for quota recovery or switch tier.",
                )
                steps_executed += 1
                continue

            # Transition to VERIFYING
            if rec.state.value == "COMPLETED":
                subtask.state = MilestoneState.VERIFYING
                self._save_milestone(milestone)
                verified = self._verify_subtask(subtask, verifiers)
                if verified:
                    subtask.state = MilestoneState.COMPLETED
                    step_ev: Dict[str, Any] = {"task_id": task_id, "result": rec.result}
                    rec_dur = _coerce_nonnegative_float(getattr(rec, "duration_seconds", None))
                    exec_ok = isinstance(rec.result, dict) and rec.result.get("execution_completed") is True
                    if rec_dur is not None and (rec_dur > 0.0 or exec_ok):
                        step_ev["duration_seconds"] = rec_dur
                        step_ev["timing_source"] = "task_store"
                    if getattr(rec, "started_at", None):
                        step_ev["started_at"] = rec.started_at
                    if getattr(rec, "completed_at", None):
                        step_ev["finished_at"] = rec.completed_at
                    subtask.evidence = step_ev
                    subtask.error = None
                    self._save_milestone(milestone)
                    steps_executed += 1
                    continue
                else:
                    err_msg = f"Verification failed for subtask '{subtask.subtask_id}'."
            else:
                err_msg = rec.error or f"Subtask '{subtask.subtask_id}' execution failed."

            # Watchdog failure classification and bounded recovery decision
            from .failure_watchdog import classify_failure, get_recovery_decision, FailureCategory
            cat = classify_failure(err_msg, metadata=rec.result or {})
            dec = get_recovery_decision(cat, current_attempt=subtask.attempt, max_retries=subtask.max_retries)

            if dec["action"] == "PAUSE_WAITING_FOR_MODEL":
                subtask.state = MilestoneState.PAUSED_QUOTA
                subtask.error = dec["reason"]
                milestone.state = MilestoneState.PAUSED_QUOTA
                milestone.error = dec["reason"]
                self._save_milestone(milestone)
                self._emit_attention(
                    category=AttentionCategory.QUOTA_EXHAUSTED,
                    milestone=milestone,
                    subtask=subtask,
                    reason=dec["reason"],
                    required_action="Wait for quota recovery or switch tier.",
                )
                steps_executed += 1
                continue

            if dec["action"] == "BLOCK_SECURITY":
                subtask.state = MilestoneState.BLOCKED
                subtask.error = err_msg
                milestone.state = MilestoneState.BLOCKED
                milestone.completed_at = milestone.completed_at or datetime.now(timezone.utc).isoformat()
                milestone.error = err_msg
                self._save_milestone(milestone)
                self._emit_attention(
                    category=AttentionCategory.SECURITY_WARNING if cat == FailureCategory.SANDBOX_ERROR else AttentionCategory.TASK_BLOCKED,
                    milestone=milestone,
                    subtask=subtask,
                    reason=dec["reason"],
                    required_action="Founder inspection required before continuing.",
                )
                return self._build_report(milestone)

            # Handle bounded retry vs terminal FAILED
            if dec["action"] == "BOUNDED_RETRY" and not subtask.consequential:
                subtask.state = MilestoneState.RETRYABLE_FAILURE
                subtask.error = err_msg
                milestone.state = MilestoneState.RETRYABLE_FAILURE
                self._save_milestone(milestone)
                steps_executed += 1
                continue

            subtask.state = MilestoneState.FAILED
            subtask.error = err_msg
            milestone.state = MilestoneState.FAILED
            milestone.completed_at = milestone.completed_at or datetime.now(timezone.utc).isoformat()
            milestone.error = err_msg
            self._save_milestone(milestone)
            self._emit_attention(
                category=AttentionCategory.TASK_FAILED,
                milestone=milestone,
                subtask=subtask,
                reason=err_msg,
                required_action=f"Inspect failure details for '{subtask.subtask_id}' before re-running.",
            )
            return self._build_report(milestone)


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Extract and parse a JSON object from raw model response text."""
    if not text:
        return None
    stripped = text.strip()
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(stripped[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


_PROPOSAL_SCHEMAS: Dict[str, Dict[str, Any]] = {
    "legacy": {
        "required": (
            "proposed_change",
            "target_files",
            "proposed_patch",
            "unit_test_proposal",
            "explanation",
            "expected_benefits",
            "potential_risks",
        ),
        "patch_key": "proposed_patch",
        "test_key": "unit_test_proposal",
    },
    "compact": {
        "required": (
            "status",
            "target_files",
            "proposed_change",
            "patch_or_code_snippet",
            "proposed_test",
            "rationale",
            "risks",
        ),
        "patch_key": "patch_or_code_snippet",
        "test_key": "proposed_test",
    },
}


def validate_patch_proposal(
    payload: Optional[Dict[str, Any]],
    allowed_targets: List[str],
    required_keywords: Optional[List[str]] = None,
    schema: str = "legacy",
    require_no_tool_actions: bool = True,
) -> Dict[str, Any]:
    """
    Deterministically validate an AI-generated patch proposal (Phase 3 / M4).
    Never executes model-generated code.
    Supports schema='legacy' and schema='compact' (Phase 2 strict 8-key JSON contract).
    Returns {"valid": bool, "errors": [...], "normalized_targets": [...]}.
    """
    errors: List[str] = []
    if not isinstance(payload, dict):
        return {"valid": False, "errors": ["Payload is not a valid JSON object."], "normalized_targets": []}
    if schema not in _PROPOSAL_SCHEMAS:
        return {"valid": False, "errors": [f"Unknown proposal schema '{schema}'."], "normalized_targets": []}

    spec = _PROPOSAL_SCHEMAS[schema]
    for key in spec["required"]:
        val = payload.get(key)
        if val is None or (isinstance(val, (str, list, dict)) and len(val) == 0):
            errors.append(f"Missing or empty required field '{key}'.")

    if schema == "compact":
        status_val = str(payload.get("status") or "").strip().upper()
        if status_val in {"ERROR", "FAILED", "DENIED", "BLOCKED", "REJECTED"}:
            errors.append(f"Proposal reported non-success status '{status_val}'.")
        if "tool_actions_performed" not in payload or not isinstance(payload.get("tool_actions_performed"), list):
            errors.append("'tool_actions_performed' must be present as a list.")
        elif require_no_tool_actions and len(payload["tool_actions_performed"]) > 0:
            errors.append(
                f"Expected zero tool actions in READ_ONLY compact mode, got {payload['tool_actions_performed']}."
            )

    raw_targets = payload.get("target_files") or []
    if not isinstance(raw_targets, list):
        errors.append("'target_files' must be a list of relative file paths.")
        raw_targets = []

    allowed_norm = {p.replace("\\", "/").strip() for p in allowed_targets}
    normalized_targets: List[str] = []
    forbidden_fragments = (
        "gate.py", "promotion.py", "milo_policy.json", "bridge_token",
        ".env", "soul.md", "user.md", "e:\\milo", "e:/milo", "..",
    )
    for t in raw_targets:
        norm = str(t).replace("\\", "/").strip()
        normalized_targets.append(norm)
        low = norm.lower()
        if any(frag in low for frag in forbidden_fragments):
            errors.append(f"Forbidden or protected target path: '{norm}'.")
        elif norm not in allowed_norm:
            errors.append(f"Target path '{norm}' is outside explicit allowlist {sorted(allowed_norm)}.")

    patch_text = str(payload.get(spec["patch_key"]) or "")
    test_text = str(payload.get(spec["test_key"]) or "")
    combined = f"{payload.get('proposed_change', '')}\n{patch_text}\n{test_text}".lower()

    for kw in (required_keywords or []):
        if kw.lower() not in combined:
            errors.append(f"Proposal does not reference required objective keyword '{kw}'.")

    if "def test_" not in test_text or "assert" not in test_text:
        errors.append(f"'{spec['test_key']}' must contain a 'def test_...' function with 'assert' checks.")

    for dangerous in ("git reset", "rm -rf", "dangerously-skip-permissions", "bridge_token", "sk-"):
        if dangerous in combined:
            errors.append(f"Proposal contains disallowed token/command '{dangerous}'.")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "normalized_targets": normalized_targets,
    }
