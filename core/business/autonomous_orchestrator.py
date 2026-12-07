"""
Bounded, Resumable Autonomous Business Execution Orchestrator.

Coordinates:
1. Requirement analysis & project planning (CEO planner)
2. Milestone-to-task conversion (COOProjectExecutor)
3. Bounded local deliverable execution & functional verification
4. Progress tracking & founder review (ExecutiveSnapshot)

Persists durable checkpoints in `data/business/autonomous_workflows/<project_id>.json`
and safely resumes after process restart without repeating completed steps.
Halts at unsupported capabilities or consequential founder approval boundaries.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained
from .ceo_planner import plan_ceo_business_workflow
from .coo_executor import COOProjectExecutor
from .executive_snapshot import build_executive_snapshot


def _checkpoint_path(ws: Path, project_id: str) -> Path:
    return assert_dev_path_contained(
        ws / "data" / "business" / "autonomous_workflows" / f"{project_id}.json", ws
    )


def _save_checkpoint(ws: Path, ckpt: Dict[str, Any]) -> None:
    p = _checkpoint_path(ws, ckpt["project_id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    ckpt["updated_at"] = datetime.now(timezone.utc).isoformat()
    p.write_text(json.dumps(ckpt, indent=2), encoding="utf-8")


def run_autonomous_business_workflow(
    workspace_root: Path,
    requirement_text: str,
    *,
    max_steps: int = 10,
) -> Dict[str, Any]:
    """Run a bounded autonomous business workflow end-to-end from a single founder objective."""
    ws = Path(workspace_root).resolve()
    plan = plan_ceo_business_workflow(ws, requirement_text, confirm_save=True)
    pid = plan["project_id"]

    ckpt_p = _checkpoint_path(ws, pid)
    if ckpt_p.exists():
        return resume_autonomous_business_workflow(ws, pid, max_steps=max_steps)

    ckpt: Dict[str, Any] = {
        "project_id": pid,
        "proposal_id": plan["proposal_id"],
        "stage": "TASK_CONVERSION",
        "steps_executed": [],
        "status": "RUNNING",
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_checkpoint(ws, ckpt)

    ex = COOProjectExecutor(ws)
    ex.convert_milestones_to_tasks(pid)
    ckpt["stage"] = "EXECUTION"
    _save_checkpoint(ws, ckpt)

    return resume_autonomous_business_workflow(ws, pid, max_steps=max_steps)


def resume_autonomous_business_workflow(
    workspace_root: Path,
    project_id: str,
    *,
    max_steps: int = 10,
) -> Dict[str, Any]:
    """Resume a checkpointed autonomous business workflow safely without repeating completed steps."""
    ws = Path(workspace_root).resolve()
    ckpt_p = _checkpoint_path(ws, project_id)
    if not ckpt_p.exists():
        raise ValueError(f"No autonomous workflow checkpoint found for '{project_id}'.")
    ckpt = json.loads(ckpt_p.read_text(encoding="utf-8"))

    ex = COOProjectExecutor(ws)
    for _ in range(max_steps):
        res = ex.execute_next_task(project_id)
        st = res.get("status")
        ckpt["steps_executed"].append(res)
        if st in ("AWAITING_FOUNDER_DECISION", "BLOCKED", "FAILED", "ALL_COMPLETED", "NO_TASKS"):
            ckpt["stage"] = "FOUNDER_REVIEW" if st == "AWAITING_FOUNDER_DECISION" else st
            ckpt["status"] = st
            _save_checkpoint(ws, ckpt)
            break
        _save_checkpoint(ws, ckpt)

    snap = build_executive_snapshot(ws)
    return {
        "project_id": project_id,
        "proposal_id": ckpt.get("proposal_id"),
        "status": ckpt["status"],
        "stage": ckpt["stage"],
        "steps_executed": ckpt["steps_executed"],
        "coo_execution": snap.get("coo_execution"),
    }
