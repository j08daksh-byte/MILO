"""
Bounded, Resumable Autonomous Business Execution Orchestrator.

Coordinates:
1. Requirement analysis & project planning (CEO planner)
2. Milestone-to-task conversion (COOProjectExecutor)
3. Bounded local deliverable execution & functional verification
4. Progress tracking & founder review (ExecutiveSnapshot)

Uses atomic durable checkpoints (`tempfile` + `os.replace`) and single-owner
`cross_process_file_lock` so MILO's persistent supervisor can execute authorized
business objectives independently of chat/browser sessions and resume safely
after process interruption/restart. Terminal workflows never auto-resume.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained
from ..self_dev.gate import cross_process_file_lock
from .ceo_planner import plan_ceo_business_workflow
from .coo_executor import COOProjectExecutor
from .executive_snapshot import build_executive_snapshot

TERMINAL_WORKFLOW_STATUSES = frozenset(
    {"AWAITING_FOUNDER_DECISION", "BLOCKED", "FAILED", "ALL_COMPLETED", "NO_TASKS", "CANCELLED"}
)


def _workflows_dir(ws: Path) -> Path:
    return assert_dev_path_contained(ws / "data" / "business" / "autonomous_workflows", ws)


def _checkpoint_path(ws: Path, project_id: str) -> Path:
    return assert_dev_path_contained(_workflows_dir(ws) / f"{project_id}.json", ws)


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".wf_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def _save_checkpoint(ws: Path, ckpt: Dict[str, Any]) -> None:
    ckpt["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_write_json(_checkpoint_path(ws, ckpt["project_id"]), ckpt)


def enqueue_authorized_business_workflow(
    workspace_root: Path,
    requirement_text: str,
    *,
    max_steps: int = 10,
    ttl_seconds: int = 7200,
) -> Dict[str, Any]:
    """Plan, convert milestones, and atomically enqueue an authorized business workflow."""
    ws = Path(workspace_root).resolve()
    plan = plan_ceo_business_workflow(ws, requirement_text, confirm_save=True)
    pid = plan["project_id"]
    ckpt_p = _checkpoint_path(ws, pid)
    if ckpt_p.exists():
        return json.loads(ckpt_p.read_text(encoding="utf-8"))

    COOProjectExecutor(ws).convert_milestones_to_tasks(pid)
    now = datetime.now(timezone.utc)
    ckpt: Dict[str, Any] = {
        "project_id": pid,
        "proposal_id": plan["proposal_id"],
        "authorized": True,
        "cancelled": False,
        "expires_at": (now + timedelta(seconds=int(ttl_seconds))).isoformat(),
        "max_steps": int(max_steps),
        "steps_executed_count": 0,
        "owner_pid": None,
        "stage": "EXECUTION",
        "steps_executed": [],
        "status": "QUEUED",
        "started_at": now.isoformat(),
    }
    _save_checkpoint(ws, ckpt)
    return ckpt


def cancel_autonomous_business_workflow(workspace_root: Path, project_id: str) -> Dict[str, Any]:
    """Cancel a queued or running workflow so it cannot resume."""
    ws = Path(workspace_root).resolve()
    ckpt_p = _checkpoint_path(ws, project_id)
    if not ckpt_p.exists():
        raise ValueError(f"No autonomous workflow checkpoint found for '{project_id}'.")
    ckpt = json.loads(ckpt_p.read_text(encoding="utf-8"))
    ckpt["cancelled"] = True
    ckpt["status"] = "CANCELLED"
    ckpt["stage"] = "CANCELLED"
    _save_checkpoint(ws, ckpt)
    return ckpt


def tick_authorized_business_workflows(
    workspace_root: Path,
    *,
    max_steps_per_tick: int = 1,
    target_project_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Single-owner supervisor tick: advance non-terminal authorized workflows by <= max_steps_per_tick."""
    ws = Path(workspace_root).resolve()
    wf_dir = _workflows_dir(ws)
    if not wf_dir.is_dir():
        return []

    lock_path = assert_dev_path_contained(wf_dir / ".supervisor.lock", ws)
    outcomes: List[Dict[str, Any]] = []
    now_utc = datetime.now(timezone.utc)
    with cross_process_file_lock(lock_path):
        for cf in sorted(wf_dir.glob("*.json")):
            if target_project_id and cf.stem != target_project_id:
                continue
            try:
                ckpt = json.loads(cf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(ckpt, dict) or not ckpt.get("authorized") or ckpt.get("cancelled"):
                continue
            if ckpt.get("status") in TERMINAL_WORKFLOW_STATUSES:
                continue
            exp_raw = ckpt.get("expires_at")
            if exp_raw and now_utc >= datetime.fromisoformat(str(exp_raw)).astimezone(timezone.utc):
                ckpt["status"] = "BLOCKED"
                ckpt["stage"] = "EXPIRED"
                _save_checkpoint(ws, ckpt)
                outcomes.append({"project_id": cf.stem, "status": "BLOCKED", "reason": "expired"})
                continue

            pid = str(ckpt.get("project_id") or cf.stem)
            max_steps = int(ckpt.get("max_steps", 10))
            ex = COOProjectExecutor(ws)
            ckpt["status"] = "RUNNING"
            ckpt["owner_pid"] = os.getpid()
            _save_checkpoint(ws, ckpt)

            for _ in range(max_steps_per_tick):
                if int(ckpt.get("steps_executed_count", 0)) >= max_steps:
                    ckpt["status"] = "BLOCKED"
                    ckpt["stage"] = "BUDGET_EXHAUSTED"
                    _save_checkpoint(ws, ckpt)
                    break
                res = ex.execute_next_task(pid)
                st = res.get("status")
                ckpt["steps_executed"].append(res)
                ckpt["steps_executed_count"] = int(ckpt.get("steps_executed_count", 0)) + 1
                if st in TERMINAL_WORKFLOW_STATUSES:
                    ckpt["stage"] = "FOUNDER_REVIEW" if st == "AWAITING_FOUNDER_DECISION" else st
                    ckpt["status"] = st
                    _save_checkpoint(ws, ckpt)
                    break
                _save_checkpoint(ws, ckpt)

            outcomes.append({"project_id": pid, "status": ckpt["status"], "steps_executed_count": ckpt["steps_executed_count"]})
    return outcomes


def run_autonomous_business_workflow(
    workspace_root: Path,
    requirement_text: str,
    *,
    max_steps: int = 10,
) -> Dict[str, Any]:
    """Enqueue and run a bounded autonomous business workflow to completion/boundary."""
    ws = Path(workspace_root).resolve()
    ckpt = enqueue_authorized_business_workflow(ws, requirement_text, max_steps=max_steps)
    return resume_autonomous_business_workflow(ws, ckpt["project_id"], max_steps=max_steps)


def resume_autonomous_business_workflow(
    workspace_root: Path,
    project_id: str,
    *,
    max_steps: int = 10,
) -> Dict[str, Any]:
    """Resume a non-terminal checkpointed workflow; terminal workflows are not re-executed."""
    ws = Path(workspace_root).resolve()
    ckpt_p = _checkpoint_path(ws, project_id)
    if not ckpt_p.exists():
        raise ValueError(f"No autonomous workflow checkpoint found for '{project_id}'.")
    ckpt = json.loads(ckpt_p.read_text(encoding="utf-8"))
    if ckpt.get("status") not in TERMINAL_WORKFLOW_STATUSES:
        tick_authorized_business_workflows(ws, max_steps_per_tick=max_steps, target_project_id=project_id)
        ckpt = json.loads(ckpt_p.read_text(encoding="utf-8"))

    snap = build_executive_snapshot(ws)
    return {
        "project_id": project_id,
        "proposal_id": ckpt.get("proposal_id"),
        "status": ckpt["status"],
        "stage": ckpt["stage"],
        "steps_executed": ckpt["steps_executed"],
        "coo_execution": snap.get("coo_execution"),
    }
