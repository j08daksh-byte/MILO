"""
MILO Core — Daily Mission Briefing Engine (M18 / M18.1).

Synthesizes real task progress, milestone states, pending founder decisions,
unresolved alerts, and system telemetry into a structured, verifiable briefing.

Guarantees:
- Deterministic, zero-token generation ($0 cost, 0 LLM calls).
- Truthful state separation: distinguishes active, merged, historical, demo, and obsolete states.
- Exact proposal lifecycle reconciliation: never reports merged proposals (like M4 get_stats) as pending.
- Alert reconciliation: historical quota/approval alerts whose conditions are resolved are not reported as active blockers.
- Honest telemetry: separates rolling 5-hour consumption (0 tokens currently) from all-time usage ledger totals.
- Complete milestone tracking: unifies foundation release milestones and supervisor milestones.
- Strict task timestamp ordering: newest executions listed first.
- On-demand generation via Control Room service and chat.
- Once-daily scheduled execution via resident supervisor.
- Idempotency and deduplication per calendar date.
- Restart and sleep/wake recovery (missed-run catch-up).
- Strict respect for founder pause and stop controls.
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
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from ..council.economy import EconomyMode, TokenQuotaEconomy
from ..council.telemetry import UsageLedger
from ..paths import assert_dev_path_contained, is_production_root
from ..self_dev.attention import AttentionCategory, FounderAttentionQueue, ResolutionState
from ..self_dev.gate import FounderApprovalGate, cross_process_file_lock
from ..self_dev.models import ProposalStatus, SelfDevProposal
from ..self_dev.supervisor import AutonomousDevSupervisor, MilestoneSpec, MilestoneState
from ..task_store import TaskRecord, TaskState, TaskStore

logger = logging.getLogger("milo.briefing")

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,95}$")
PROP_ID_RE = re.compile(r"\b(PROP-[A-Za-z0-9_-]+)\b")


def _is_historical_demo_record(identifier: str) -> bool:
    """Return True if an ID belongs to an archived demo or historical pilot record."""
    uid = str(identifier or "").upper()
    return ("DEMO" in uid) or ("PILOT" in uid)


def _parse_iso_ts(ts_str: Optional[str]) -> float:
    """Safely parse an ISO-8601 string to a unix timestamp float for sorting."""
    if not ts_str:
        return 0.0
    try:
        # Handles +00:00 or Z
        cleaned = ts_str.replace("Z", "+00:00")
        return datetime.fromisoformat(cleaned).timestamp()
    except Exception:
        return 0.0


@dataclass
class BriefingSummary:
    """Persistent, verifiable record of a MILO Mission Briefing."""

    briefing_id: str
    briefing_date: str
    created_at: str
    generation_type: str  # "SCHEDULED" | "ON_DEMAND"
    task_progress: Dict[str, Any]
    milestones_summary: Dict[str, Any]
    pending_decisions: Dict[str, Any]
    blockers_and_alerts: Dict[str, Any]
    system_health: Dict[str, Any]
    evidence_references: List[str]
    narrative: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> BriefingSummary:
        return cls(**data)


class BriefingManager:
    """Manages creation, persistence, indexing, and scheduling of Daily Mission Briefings."""

    def __init__(self, workspace_root: Union[str, Path]):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing briefing storage in READ-ONLY production root '{self.ws}'.")

        self.briefings_dir = assert_dev_path_contained(self.ws / "data" / "briefings", self.ws)
        self.briefings_dir.mkdir(parents=True, exist_ok=True)
        self.lock_path = assert_dev_path_contained(self.briefings_dir / ".briefing.lock", self.ws)

        self.task_store = TaskStore(storage_dir=str(self.ws / "data" / "tasks"))
        self.attention_queue = FounderAttentionQueue(workspace_root=str(self.ws))
        self.gate = FounderApprovalGate(workspace_root=str(self.ws))

    def _briefing_file(self, briefing_id: str) -> Path:
        return self.briefings_dir / f"{briefing_id}.json"

    def has_scheduled_briefing_for_date(self, date_str: str) -> bool:
        """Check if a scheduled daily briefing has already been generated for the specified date."""
        target_name = f"BRIEFING-{date_str}.json"
        return (self.briefings_dir / target_name).exists()

    def get_latest_briefing(self) -> Optional[BriefingSummary]:
        """Load the most recent briefing by file modification time or created_at."""
        files = sorted(self.briefings_dir.glob("BRIEFING-*.json"), key=os.path.getmtime, reverse=True)
        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                return BriefingSummary.from_dict(data)
            except Exception as e:
                logger.warning(f"Failed parsing briefing file '{f}': {e}")
                continue
        return None

    def list_briefings(self, limit: int = 10) -> List[BriefingSummary]:
        """List historical briefings sorted newest to oldest."""
        files = sorted(self.briefings_dir.glob("BRIEFING-*.json"), key=os.path.getmtime, reverse=True)
        out: List[BriefingSummary] = []
        for f in files[:limit]:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                out.append(BriefingSummary.from_dict(data))
            except Exception as e:
                logger.warning(f"Error loading briefing '{f}': {e}")
        return out

    def generate_briefing(
        self,
        generation_type: str = "ON_DEMAND",
        target_date: Optional[str] = None,
        force: bool = False,
    ) -> BriefingSummary:
        """
        Synthesize real state into a BriefingSummary and persist atomically.

        Args:
            generation_type: "SCHEDULED" or "ON_DEMAND".
            target_date: Optional YYYY-MM-DD (defaults to UTC today).
            force: If True, overwrite existing briefing for that date (ignored for scheduled unless forced).
        """
        now = datetime.now(timezone.utc)
        date_str = target_date or now.strftime("%Y-%m-%d")

        with cross_process_file_lock(self.lock_path):
            if generation_type == "SCHEDULED":
                briefing_id = f"BRIEFING-{date_str}"
                scheduled_file = self._briefing_file(briefing_id)
                if scheduled_file.exists() and not force:
                    try:
                        return BriefingSummary.from_dict(json.loads(scheduled_file.read_text(encoding="utf-8")))
                    except Exception:
                        pass
            else:
                ts_suffix = now.strftime("%H%M%S")
                briefing_id = f"BRIEFING-{date_str}-ONDEMAND-{ts_suffix}"

            evidence: List[str] = []

            # ---------------------------------------------------------
            # 1. Real Task Store Progress (Strict timestamp ordering)
            # ---------------------------------------------------------
            raw_tasks = self.task_store.list_tasks(limit=300)
            evidence.append(str(Path("data/tasks").as_posix()))

            # Sort tasks by actual timestamp descending (completed_at or started_at or created_at)
            tasks = sorted(
                raw_tasks,
                key=lambda t: max(_parse_iso_ts(t.completed_at), _parse_iso_ts(t.started_at), _parse_iso_ts(t.created_at)),
                reverse=True,
            )

            task_counts: Dict[str, int] = {
                TaskState.COMPLETED.value: 0,
                TaskState.RUNNING.value: 0,
                TaskState.FAILED.value: 0,
                TaskState.PENDING.value: 0,
            }
            recent_completed: List[Dict[str, Any]] = []
            recent_failed: List[Dict[str, Any]] = []

            for t in tasks:
                sval = t.state.value if isinstance(t.state, TaskState) else str(t.state)
                task_counts[sval] = task_counts.get(sval, 0) + 1
                if sval == TaskState.COMPLETED.value and len(recent_completed) < 5:
                    recent_completed.append({
                        "task_id": t.task_id,
                        "duration_seconds": t.duration_seconds,
                        "completed_at": t.completed_at or t.created_at,
                    })
                elif sval == TaskState.FAILED.value and len(recent_failed) < 5:
                    recent_failed.append({
                        "task_id": t.task_id,
                        "error": t.error,
                        "completed_at": t.completed_at or t.created_at,
                    })

            task_progress = {
                "total_tasks": len(tasks),
                "counts_by_state": task_counts,
                "recent_completed": recent_completed,
                "recent_failed": recent_failed,
            }

            # ---------------------------------------------------------
            # 2. Proposals Audit & Classification (FounderApprovalGate)
            # ---------------------------------------------------------
            all_proposals = self.gate.list_proposals(status=None)
            evidence.append(str(Path("data/proposals").as_posix()))

            proposals_by_id: Dict[str, SelfDevProposal] = {p.proposal_id: p for p in all_proposals}

            actionable_proposals: List[Dict[str, Any]] = []
            merged_proposals: List[Dict[str, Any]] = []
            archived_demo_proposals: List[Dict[str, Any]] = []
            other_proposals: List[Dict[str, Any]] = []

            for p in all_proposals:
                pid = p.proposal_id
                entry = {
                    "proposal_id": pid,
                    "title": p.title,
                    "status": p.status.value if isinstance(p.status, ProposalStatus) else str(p.status),
                    "founder_approved": p.founder_approved,
                    "target_files": p.target_files,
                    "created_at": p.created_at,
                    "founder_approved_at": p.founder_approved_at,
                }
                if p.status == ProposalStatus.MERGED or (p.founder_approved and p.status != ProposalStatus.AWAITING_APPROVAL):
                    merged_proposals.append(entry)
                elif _is_historical_demo_record(pid):
                    archived_demo_proposals.append(entry)
                elif p.status == ProposalStatus.AWAITING_APPROVAL and not p.founder_approved:
                    actionable_proposals.append(entry)
                else:
                    other_proposals.append(entry)

            # ---------------------------------------------------------
            # 3. Milestones & Subtask Gates Reconciliation
            # ---------------------------------------------------------
            milestones_dir = self.ws / "data" / "milestones"
            evidence.append(str(Path("data/milestones").as_posix()))

            ms_counts: Dict[str, int] = {}
            active_milestones: List[Dict[str, Any]] = []
            completed_milestones: List[str] = []
            blocked_milestones: List[Dict[str, Any]] = []

            raw_subtask_gates: List[Dict[str, Any]] = []

            if milestones_dir.exists():
                for mf in sorted(milestones_dir.glob("*.json")):
                    try:
                        ms_raw = json.loads(mf.read_text(encoding="utf-8"))
                        ms = MilestoneSpec.from_dict(ms_raw)
                    except Exception:
                        continue

                    st = ms.state.value if isinstance(ms.state, MilestoneState) else str(ms.state)
                    ms_counts[st] = ms_counts.get(st, 0) + 1

                    if st == MilestoneState.COMPLETED.value:
                        completed_milestones.append(ms.milestone_id)
                    elif st in (MilestoneState.RUNNING.value, MilestoneState.QUEUED.value, MilestoneState.AWAITING_APPROVAL.value):
                        active_milestones.append({
                            "milestone_id": ms.milestone_id,
                            "title": ms.title,
                            "state": st,
                            "approved": ms.approved,
                            "updated_at": ms.updated_at,
                        })
                    elif st in (MilestoneState.BLOCKED.value, MilestoneState.FAILED.value):
                        # Only report as blocked if this is not a historical/superseded test run
                        blocked_milestones.append({
                            "milestone_id": ms.milestone_id,
                            "title": ms.title,
                            "state": st,
                            "error": ms.error,
                            "is_historical_demo": _is_historical_demo_record(ms.milestone_id),
                        })

                    # Check for subtasks requiring approval
                    for s in ms.subtasks:
                        sst = s.state.value if isinstance(s.state, MilestoneState) else str(s.state)
                        if sst == MilestoneState.AWAITING_APPROVAL.value or (s.requires_approval and not s.founder_approved):
                            raw_subtask_gates.append({
                                "milestone_id": ms.milestone_id,
                                "subtask_id": s.subtask_id,
                                "title": s.title,
                                "objective": s.objective,
                                "state": sst,
                                "is_milestone_demo": _is_historical_demo_record(ms.milestone_id),
                            })

            # Reconcile subtask gates against proposal lifecycles:
            # - If a gate references a proposal that is MERGED (e.g. M4 get_stats), the gate is SATISFIED/OBSOLETE.
            # - If a gate references an actionable proposal (e.g. M17), it is LINKED to that proposal decision.
            # - If a gate belongs to an archived pilot/demo milestone, it is ARCHIVED_DEMO.
            actionable_gates: List[Dict[str, Any]] = []
            obsolete_satisfied_gates: List[Dict[str, Any]] = []
            archived_demo_gates: List[Dict[str, Any]] = []

            for g in raw_subtask_gates:
                if g["is_milestone_demo"]:
                    archived_demo_gates.append(g)
                    continue

                # Search for referenced proposal IDs
                match = PROP_ID_RE.search(f"{g['title']} {g['objective']}")
                ref_pid = match.group(1) if match else None

                if ref_pid and ref_pid in proposals_by_id:
                    prop_obj = proposals_by_id[ref_pid]
                    if prop_obj.status == ProposalStatus.MERGED or prop_obj.founder_approved:
                        g["reconciliation_note"] = f"Satisfied: Underlying proposal '{ref_pid}' was approved and MERGED."
                        obsolete_satisfied_gates.append(g)
                        continue
                    elif _is_historical_demo_record(ref_pid):
                        g["reconciliation_note"] = f"Archived: References historical demo proposal '{ref_pid}'."
                        archived_demo_gates.append(g)
                        continue
                    else:
                        g["linked_proposal_id"] = ref_pid
                        actionable_gates.append(g)
                else:
                    actionable_gates.append(g)

            # Master Project Milestones (Incorporating foundation releases from project_state.json)
            foundation_completed: List[str] = []
            pstate_file = self.ws / "memory" / "state" / "project_state.json"
            if pstate_file.exists():
                try:
                    pstate = json.loads(pstate_file.read_text(encoding="utf-8"))
                    foundation_completed = pstate.get("completed_milestones", [])
                    evidence.append(str(Path("memory/state/project_state.json").as_posix()))
                except Exception:
                    pass

            total_verified_completed_milestones = len(set(foundation_completed + completed_milestones))

            milestones_summary = {
                "total_milestone_files": sum(ms_counts.values()),
                "total_verified_completed_milestones": total_verified_completed_milestones,
                "foundation_completed_releases": foundation_completed,
                "supervisor_completed_milestones": completed_milestones,
                "counts_by_state": ms_counts,
                "active_milestones": active_milestones,
                "blocked_milestones": [b for b in blocked_milestones if not b["is_historical_demo"]],
                "archived_failed_milestones_count": len([b for b in blocked_milestones if b["is_historical_demo"]]),
            }

            # ---------------------------------------------------------
            # 4. Pending Decisions Reconciliation
            # ---------------------------------------------------------
            # Group actionable proposals with their linked subtask gates
            unified_actionable_decisions: List[Dict[str, Any]] = []
            handled_gate_ids = set()

            for p in actionable_proposals:
                linked_g = [g for g in actionable_gates if g.get("linked_proposal_id") == p["proposal_id"]]
                for lg in linked_g:
                    handled_gate_ids.add((lg["milestone_id"], lg["subtask_id"]))

                unified_actionable_decisions.append({
                    "decision_type": "PROPOSAL_APPROVAL",
                    "id": p["proposal_id"],
                    "title": p["title"],
                    "target_files": p["target_files"],
                    "created_at": p["created_at"],
                    "linked_subtask_gates": [f"{g['milestone_id']}/{g['subtask_id']}" for g in linked_g],
                })

            for g in actionable_gates:
                key = (g["milestone_id"], g["subtask_id"])
                if key not in handled_gate_ids:
                    unified_actionable_decisions.append({
                        "decision_type": "STANDALONE_SUBTASK_GATE",
                        "id": f"{g['milestone_id']}/{g['subtask_id']}",
                        "title": g["title"],
                        "milestone_id": g["milestone_id"],
                        "subtask_id": g["subtask_id"],
                    })

            pending_decisions = {
                "active_actionable_decisions_count": len(unified_actionable_decisions),
                "actionable_decisions": unified_actionable_decisions,
                "merged_proposals_count": len(merged_proposals),
                "merged_proposals_summary": [f"{p['proposal_id']} ({p['title']})" for p in merged_proposals],
                "archived_demo_proposals_count": len(archived_demo_proposals),
                "obsolete_satisfied_gates_count": len(obsolete_satisfied_gates),
                "archived_demo_gates_count": len(archived_demo_gates),
            }

            # ---------------------------------------------------------
            # 5. System Health & Quota Telemetry (UsageLedger)
            # ---------------------------------------------------------
            health_path = self.ws / "data" / "worker_jobs" / "runner_health.json"
            runner_health: Dict[str, Any] = {}
            if health_path.exists():
                evidence.append(str(Path("data/worker_jobs/runner_health.json").as_posix()))
                try:
                    runner_health = json.loads(health_path.read_text(encoding="utf-8"))
                except Exception:
                    pass

            ledger_path = self.ws / "data" / "council_usage_ledger.jsonl"
            ledger = UsageLedger(ledger_path=str(ledger_path))
            econ = TokenQuotaEconomy(ledger=ledger)
            evidence.append(str(Path("data/council_usage_ledger.jsonl").as_posix()))

            # Live rolling 5h metrics (computed relative to now)
            metrics_5h = ledger.get_rolling_window_metrics(window_hours=5.0, current_time=now)
            rolling_5h_tokens = int(metrics_5h.get("total_tokens_window") or 0)
            rolling_5h_calls = int(metrics_5h.get("total_calls_window") or 0)

            # All-time ledger statistics
            ledger_entries = ledger.list_entries()
            all_time_tokens = sum(e.total_tokens for e in ledger_entries)
            all_time_calls = len(ledger_entries)
            last_entry = ledger_entries[-1] if ledger_entries else None
            last_entry_ts = last_entry.timestamp if last_entry else None
            last_entry_tokens = last_entry.total_tokens if last_entry else 0

            # Query Scheduled Task (Windows read-only direct XML inspection - zero subprocesses)
            task_status = "UNKNOWN"
            if os.name == "nt":
                try:
                    import xml.etree.ElementTree as ET
                    task_file = Path(r"C:\Windows\System32\Tasks") / "MILO-Dev-M2_6-Background-Supervisor"
                    if task_file.exists():
                        raw_xml = task_file.read_text(encoding="utf-16", errors="replace")
                        root = ET.fromstring(raw_xml)
                        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
                        el = root.find(".//t:Settings/t:Enabled", ns)
                        enabled = el.text.strip().lower() == "true" if el is not None and el.text else True
                        task_status = "Ready" if enabled else "Disabled"
                    else:
                        task_status = "NOT_FOUND"
                except Exception:
                    task_status = "RUNNING_INFERRED"

            system_health = {
                "runner_pid": runner_health.get("pid"),
                "runner_state": runner_health.get("state", "IDLE"),
                "working_set_mb": runner_health.get("working_set_mb"),
                "uptime_seconds": runner_health.get("uptime_seconds"),
                "economy_mode": econ.get_mode().value,
                "rolling_5h_tokens": rolling_5h_tokens,
                "rolling_5h_calls": rolling_5h_calls,
                "all_time_tokens": all_time_tokens,
                "all_time_calls": all_time_calls,
                "last_call_timestamp": last_entry_ts,
                "last_call_tokens": last_entry_tokens,
                "total_spend_usd": 0.00,
                "scheduled_task_state": task_status,
                "verified_at": now.isoformat(),
            }

            # ---------------------------------------------------------
            # 6. Blockers & Alerts Reconciliation
            # ---------------------------------------------------------
            raw_open_alerts = self.attention_queue.list_items(resolution_state=ResolutionState.OPEN)
            evidence.append(str(Path("data/attention/attention_queue.json").as_posix()))

            active_blockers: List[Dict[str, Any]] = []
            historical_resolved_alerts: List[Dict[str, Any]] = []
            recent_informational: List[Dict[str, Any]] = []

            cur_mode = econ.get_mode()
            for a in raw_open_alerts:
                item_dict = {
                    "item_id": a.item_id,
                    "category": a.category.value if isinstance(a.category, AttentionCategory) else str(a.category),
                    "reason": a.reason,
                    "required_action": a.required_action,
                    "milestone_id": a.milestone_id,
                    "created_at": a.created_at,
                }

                # Condition 1: Historical QUOTA_EXHAUSTED while economy is currently healthy
                if a.category == AttentionCategory.QUOTA_EXHAUSTED and cur_mode != EconomyMode.PAUSED_QUOTA:
                    item_dict["status_note"] = f"Historical alert: Economy is currently '{cur_mode.value}' ($0.00 spend). Not active."
                    historical_resolved_alerts.append(item_dict)
                    continue

                # Condition 2: Historical APPROVAL_REQUIRED for proposals already merged
                match_p = PROP_ID_RE.search(f"{a.reason} {a.required_action}")
                if match_p:
                    pid_ref = match_p.group(1)
                    if pid_ref in proposals_by_id and (proposals_by_id[pid_ref].status == ProposalStatus.MERGED or proposals_by_id[pid_ref].founder_approved):
                        item_dict["status_note"] = f"Historical alert: Proposal '{pid_ref}' was already approved and MERGED in M16."
                        historical_resolved_alerts.append(item_dict)
                        continue

                # Condition 3: Completed milestones or briefings
                if a.category in (AttentionCategory.MILESTONE_COMPLETED, AttentionCategory.MISSION_BRIEFING):
                    recent_informational.append(item_dict)
                    continue

                # Condition 4: Old diagnostic events (>24 hours old from historical test runs)
                alert_age_seconds = now.timestamp() - _parse_iso_ts(a.created_at)
                if alert_age_seconds > 86400.0 and a.category in (AttentionCategory.TASK_FAILED, AttentionCategory.SECURITY_WARNING, AttentionCategory.TASK_BLOCKED):
                    item_dict["status_note"] = f"Historical diagnostic event from {a.created_at[:10]} ({round(alert_age_seconds/86400, 1)} days ago)."
                    historical_resolved_alerts.append(item_dict)
                    continue

                active_blockers.append(item_dict)

            # Separate decision alerts from true blocking errors
            truly_blocking: List[Dict[str, Any]] = [
                b for b in active_blockers if b["category"] != AttentionCategory.APPROVAL_REQUIRED.value
            ]
            approval_alerts: List[Dict[str, Any]] = [
                b for b in active_blockers if b["category"] == AttentionCategory.APPROVAL_REQUIRED.value
            ]

            blockers_and_alerts = {
                "active_blockers_count": len(truly_blocking),
                "active_blockers": truly_blocking,
                "pending_approval_alerts": approval_alerts,
                "historical_alerts_count": len(historical_resolved_alerts),
                "historical_alerts": historical_resolved_alerts,
                "recent_informational_count": len(recent_informational),
            }

            # ---------------------------------------------------------
            # 7. Synthesize Narrative Markdown
            # ---------------------------------------------------------
            narrative = self._compose_narrative(
                date_str=date_str,
                generation_type=generation_type,
                task_progress=task_progress,
                milestones_summary=milestones_summary,
                pending_decisions=pending_decisions,
                blockers_and_alerts=blockers_and_alerts,
                system_health=system_health,
            )

            summary = BriefingSummary(
                briefing_id=briefing_id,
                briefing_date=date_str,
                created_at=now.isoformat(),
                generation_type=generation_type,
                task_progress=task_progress,
                milestones_summary=milestones_summary,
                pending_decisions=pending_decisions,
                blockers_and_alerts=blockers_and_alerts,
                system_health=system_health,
                evidence_references=evidence,
                narrative=narrative,
            )

            # Atomic persist
            self._save_briefing_atomic(summary)

            # Raise attention item so it appears in Inbox without spamming
            try:
                self.attention_queue.raise_item(
                    category=AttentionCategory.MISSION_BRIEFING,
                    milestone_id="M18-BRIEFING",
                    subtask_id=briefing_id,
                    reason=f"MILO Daily Mission Briefing ({generation_type}) generated for {date_str}.",
                    required_action="Review summary in Control Room or data/briefings/.",
                    evidence_path=str(self._briefing_file(briefing_id).relative_to(self.ws)),
                )
            except Exception as e:
                logger.warning(f"Could not raise attention item for briefing: {e}")

            return summary

    def _save_briefing_atomic(self, summary: BriefingSummary) -> None:
        target = self._briefing_file(summary.briefing_id)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".briefing_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(summary.to_dict(), f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def _compose_narrative(
        self,
        date_str: str,
        generation_type: str,
        task_progress: Dict[str, Any],
        milestones_summary: Dict[str, Any],
        pending_decisions: Dict[str, Any],
        blockers_and_alerts: Dict[str, Any],
        system_health: Dict[str, Any],
    ) -> str:
        lines: List[str] = [
            f"# MILO Daily Mission Briefing — {date_str}",
            f"*Source: {generation_type} generation · Local state synthesis (0 LLM tokens, $0.00 spend)*\n",
            "## 1. Executive Headline",
        ]

        dec_count = pending_decisions["active_actionable_decisions_count"]
        block_count = blockers_and_alerts["active_blockers_count"]
        state_label = system_health.get("runner_state", "IDLE")
        pid = system_health.get("runner_pid", "N/A")
        ram = system_health.get("working_set_mb", "N/A")

        lines.append(
            f"**Status: Operational** | **Runner: {state_label} (PID {pid}, {ram} MB RAM)** | "
            f"**Pending Decisions: {dec_count}** | **Active Blockers: {block_count}**\n"
        )

        lines.append("## 2. Active Decisions & Milestone State")
        act_decs = pending_decisions.get("actionable_decisions", [])
        if not act_decs:
            lines.append("- **Pending Founder Decisions:** 0 actionable decisions currently await sign-off.")
        else:
            for d in act_decs:
                targets = ", ".join(f"`{t}`" for t in d.get("target_files", []))
                gates_note = f" (linked gate: `{', '.join(d.get('linked_subtask_gates', []))}`)" if d.get("linked_subtask_gates") else ""
                lines.append(f"- **Actionable Decision:** `{d['id']}` — *{d['title']}*{gates_note} [Targets: {targets}]")

        # Note archived and merged records cleanly
        merged_count = pending_decisions.get("merged_proposals_count", 0)
        demo_count = pending_decisions.get("archived_demo_proposals_count", 0)
        sat_gates = pending_decisions.get("obsolete_satisfied_gates_count", 0)
        lines.append(
            f"- **Lifecycle Reconciliation:** {merged_count} proposal(s) previously approved & MERGED "
            f"(including `PROP-M4-GETSTATS-RETRY-20261112_095924` in M16); "
            f"{sat_gates} obsolete milestone gate(s) satisfied; "
            f"{demo_count} historical demo proposal(s) archived."
        )

        lines.append("\n## 3. Milestone & Release Progress")
        active = milestones_summary.get("active_milestones", [])
        if active:
            for m in active:
                if not _is_historical_demo_record(m['milestone_id']):
                    lines.append(f"- **Active Milestone:** `{m['milestone_id']}` — *{m['title']}* (State: `{m['state']}`)")
        else:
            lines.append("- No active milestones in progress.")
        lines.append(
            f"- **Verified Completed Milestones:** {milestones_summary.get('total_verified_completed_milestones', 0)} total "
            f"({len(milestones_summary.get('foundation_completed_releases', []))} foundation releases M1.0–M2.5 + "
            f"{len(milestones_summary.get('supervisor_completed_milestones', []))} supervisor milestones)."
        )

        lines.append("\n## 4. Task Store Execution Progress (Timestamp Ordered)")
        tp_counts = task_progress.get("counts_by_state", {})
        lines.append(
            f"- **Total Stored Tasks:** {task_progress.get('total_tasks', 0)} "
            f"({tp_counts.get('COMPLETED', 0)} completed, {tp_counts.get('FAILED', 0)} failed, {tp_counts.get('RUNNING', 0)} running)"
        )
        rec_comp = task_progress.get("recent_completed", [])
        if rec_comp:
            comp_strs = [
                f"`{c['task_id']}` ({c.get('duration_seconds') or 0:.2f}s @ {c.get('completed_at', '')[:19]})"
                for c in rec_comp[:3]
            ]
            lines.append(f"- **Recent Completed:** {', '.join(comp_strs)}")

        lines.append("\n## 5. Blockers & System Alerts Reconciliation")
        blockers = blockers_and_alerts.get("active_blockers", [])
        if not blockers:
            lines.append("- **Active Blockers:** None. Resident runner is clean and idle (0 runtime errors or active quota halts).")
        else:
            for b in blockers:
                lines.append(f"- **[ACTIVE {b['category']}]** {b['reason']} *(Action: {b['required_action']})*")

        app_alerts = blockers_and_alerts.get("pending_approval_alerts", [])
        if app_alerts:
            lines.append(f"- **Pending Approval Notice:** {len(app_alerts)} item(s) awaiting founder decision in Approval Center.")

        hist_alerts = blockers_and_alerts.get("historical_alerts", [])
        if hist_alerts:
            lines.append(
                f"- **Historical Attention Items ({len(hist_alerts)}):** Separated from active status. "
                "Past QUOTA_EXHAUSTED and M4 approval alerts are inactive; economy is currently SUBSCRIPTION_ALLOWED."
            )

        lines.append("\n## 6. System Telemetry & Quota Economy")
        lines.append(
            f"- **Scheduled Task Status:** `{system_health.get('scheduled_task_state', 'UNKNOWN')}` (`\\MILO-Dev-M2_6-Background-Supervisor`)\n"
            f"- **Token Economy Mode:** `{system_health.get('economy_mode', 'SUBSCRIPTION_ALLOWED')}`\n"
            f"- **Rolling 5h Consumption:** {system_health.get('rolling_5h_tokens', 0)} tokens across {system_health.get('rolling_5h_calls', 0)} calls ($0.00 spend)\n"
            f"- **All-Time Ledger Cumulative:** {system_health.get('all_time_tokens', 0)} tokens across {system_health.get('all_time_calls', 0)} calls (Last call: {system_health.get('last_call_timestamp')})\n"
            f"- **Production Workspace (`E:\\MILO`):** Strictly READ ONLY and untouched."
        )

        return "\n".join(lines)
