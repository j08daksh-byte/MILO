"""
Bounded, Resumable Autonomous Business Execution Orchestrator.

Coordinates:
1. Requirement analysis & project planning (CEO planner)
2. Milestone-to-task conversion (COOProjectExecutor)
3. Bounded local deliverable execution & functional verification
4. Automatic terminal executive summary, GitHub receipt, and final-only audio alert.

Uses atomic durable checkpoints (`tempfile` + `os.replace`) and single-owner
`cross_process_file_lock` for execution and cancellation.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..antigravity import sanitize_text
from ..paths import assert_dev_path_contained
from ..self_dev.gate import cross_process_file_lock
from .ceo_planner import plan_ceo_business_workflow, validate_structured_action_plan
from .client_project_manager import ClientProjectManager
from .coo_executor import COOProjectExecutor
from .executive_snapshot import build_executive_snapshot
from .models import MilestonePlanItem

TERMINAL_WORKFLOW_STATUSES = frozenset(
    {"AWAITING_FOUNDER_DECISION", "BLOCKED", "FAILED", "ALL_COMPLETED", "NO_TASKS", "CANCELLED"}
)


_SAFE_WF_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,95}$")


def _workflows_dir(ws: Path) -> Path:
    return assert_dev_path_contained(ws / "data" / "business" / "autonomous_workflows", ws)


def _checkpoint_path(ws: Path, project_id: str) -> Path:
    pid = str(project_id or "").strip()
    if not _SAFE_WF_ID_RE.fullmatch(pid) or ".." in pid or "/" in pid or "\\" in pid:
        raise ValueError(f"Invalid workflow project_id '{project_id}'.")
    wf_dir = _workflows_dir(ws)
    target = (wf_dir / f"{pid}.json").resolve()
    try:
        target.relative_to(wf_dir.resolve())
    except ValueError as exc:
        raise PermissionError(f"Workflow path '{target}' escapes workflows root '{wf_dir}'.") from exc
    return assert_dev_path_contained(target, ws)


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


def _validate_auth_record(ckpt: Any) -> Optional[str]:
    if not isinstance(ckpt, dict):
        return "Malformed workflow record: expected JSON object."
    if ckpt.get("authorized") is not True:
        return "Unauthorized workflow record."
    if type(ckpt.get("max_steps")) is not int or ckpt["max_steps"] < 1:
        return "Malformed max_steps in workflow record."
    exp_raw = ckpt.get("expires_at")
    if not isinstance(exp_raw, str) or not exp_raw.strip():
        return "Missing expires_at in workflow record."
    try:
        datetime.fromisoformat(exp_raw).astimezone(timezone.utc)
    except Exception:
        return "Malformed expires_at timestamp."
    if ckpt.get("plan_source") == "model_generated_validated":
        if not isinstance(ckpt.get("action_plan"), dict) or not ckpt.get("action_plan_sha256"):
            return "Model-generated workflow missing bound action_plan or hash."
    if ckpt.get("action_plan") is not None or ckpt.get("action_plan_sha256"):
        ap = ckpt.get("action_plan")
        expected_sha = ckpt.get("action_plan_sha256")
        if not isinstance(ap, dict) or not isinstance(ap.get("steps"), list) or not ap["steps"] or not expected_sha:
            return "Malformed bound structured action plan."
        actual_sha = hashlib.sha256(json.dumps(ap["steps"], sort_keys=True).encode("utf-8")).hexdigest()
        if actual_sha != expected_sha:
            return "Action plan authorization hash mismatch."
        allow_unsup = any(s.get("capability") == "unsupported_capability" for s in ap["steps"] if isinstance(s, dict))
        try:
            validate_structured_action_plan(
                ap,
                allow_unsupported_for_gate=allow_unsup,
                require_founder_boundary=(ckpt.get("plan_source") == "model_generated_validated"),
            )
        except ValueError as exc:
            return f"Invalid bound action plan: {exc}"
    return None


def _emit_terminal_feedback(ws: Path, ckpt: Dict[str, Any]) -> Dict[str, Any]:
    """Automatically generate executive summary, publish GitHub receipt, and emit final-only alert once."""
    pid = ckpt["project_id"]
    status = ckpt["status"]
    deliverables = [
        f"- `{s.get('milestone_id', '')}` (`{s.get('capability', '')}`): `{s.get('evidence_path', 'none')}`"
        for s in ckpt.get("steps_executed", [])
        if s.get("status") == "COMPLETED"
    ]
    decision_req = (
        "Founder sign-off required before external deployment/handover."
        if status == "AWAITING_FOUNDER_DECISION"
        else f"Review terminal workflow state `{status}`."
    )
    plan_source = ckpt.get("plan_source") or "manual_or_deterministic"
    auto_intel_ok = plan_source == "model_generated_validated" and status == "AWAITING_FOUNDER_DECISION"
    summary_md = "\n".join([
        f"### Autonomous Business Workflow Terminal Summary (`{pid}`)",
        f"- **Status:** `{status}` (`{ckpt.get('stage', '')}`)",
        f"- **Proposal ID:** `{ckpt.get('proposal_id', 'NONE')}`",
        f"- **Plan Source:** `{plan_source}` (`autonomous_intelligence_verified={auto_intel_ok}`)",
        f"- **Steps Executed:** `{ckpt.get('steps_executed_count', 0)}`",
        f"- **Decision Required:** {decision_req}",
        "- **Verified Deliverables:**",
        *(deliverables or ["- None"]),
    ])
    summary_path = assert_dev_path_contained(_workflows_dir(ws) / f"{pid}_summary.md", ws)
    summary_path.write_text(sanitize_text(summary_md) + "\n", encoding="utf-8")

    gh_url = None
    notif_res: Dict[str, Any] = {"sound_played": False}
    if not ckpt.get("suppress_external_feedback"):
        try:
            from ..self_dev.github_inbox import GitHubInboxManager

            mgr = GitHubInboxManager(workspace_root=str(ws))
            notif_res = mgr.finalize_campaign_notification(
                f"BIZ-{pid}",
                {"campaign_id": f"BIZ-{pid}", "project_id": pid, "status": status},
                blocked_reason=decision_req if status in ("AWAITING_FOUNDER_DECISION", "BLOCKED", "FAILED") else None,
                required_action=decision_req,
                evidence_path=str(summary_path),
            )
            if (ws / "config" / "github_inbox.json").exists():
                c_res = mgr.client.post_comment(mgr.repo, 3, sanitize_text(summary_md))
                gh_url = c_res.get("html_url")
        except Exception:
            pass

    return {"summary_path": str(summary_path), "github_receipt_url": gh_url, "notification": notif_res}


def enqueue_authorized_business_workflow(
    workspace_root: Path,
    requirement_text: str,
    *,
    structured_action_plan: Optional[Dict[str, Any]] = None,
    plan_source: str = "manual_or_deterministic",
    allow_unsupported_for_gate: bool = False,
    suppress_external_feedback: bool = False,
    max_steps: int = 10,
    ttl_seconds: int = 7200,
) -> Dict[str, Any]:
    """Plan, convert milestones, and atomically enqueue an authorized business workflow."""
    ws = Path(workspace_root).resolve()
    validated_plan: Optional[Dict[str, Any]] = None
    capability_overrides: Optional[Dict[str, str]] = None
    if structured_action_plan is not None:
        validated_plan = validate_structured_action_plan(
            structured_action_plan,
            allow_unsupported_for_gate=allow_unsupported_for_gate,
            require_founder_boundary=not allow_unsupported_for_gate,
        )

    plan = plan_ceo_business_workflow(ws, requirement_text, confirm_save=True)
    pid = plan["project_id"]
    ckpt_p = _checkpoint_path(ws, pid)
    if ckpt_p.exists():
        existing = json.loads(ckpt_p.read_text(encoding="utf-8"))
        if validated_plan is not None and existing.get("action_plan_sha256") != validated_plan["plan_sha256"]:
            raise ValueError(f"Existing workflow '{pid}' has a different authorized action_plan_sha256.")
        return existing

    if validated_plan is not None:
        cm = ClientProjectManager(ws)
        proj = getattr(cm, "_projects", {}).get(pid)
        if proj is not None:
            now_date = datetime.now(timezone.utc).date().isoformat()
            proj.milestones = [
                MilestonePlanItem(
                    milestone_id=step["milestone_id"],
                    title=step["title"],
                    target_date=now_date,
                    deliverable=step["deliverable"],
                )
                for step in validated_plan["steps"]
            ]
            cm.save()
        capability_overrides = {step["milestone_id"]: step["capability"] for step in validated_plan["steps"]}

    ex = COOProjectExecutor(ws)
    ex.convert_milestones_to_tasks(pid, capability_overrides=capability_overrides)
    if validated_plan is not None:
        mismatch_err = ex.verify_tasks_match_action_plan(pid, validated_plan)
        if mismatch_err:
            raise ValueError(f"Queued tasks do not match authorized structured action plan: {mismatch_err}")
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
        "terminal_reported": False,
        "started_at": now.isoformat(),
        "action_plan": validated_plan,
        "action_plan_sha256": validated_plan["plan_sha256"] if validated_plan is not None else None,
        "plan_source": "model_generated_validated" if (validated_plan is not None and plan_source == "model_generated_validated") else "manual_or_deterministic",
        "suppress_external_feedback": bool(suppress_external_feedback),
    }
    _save_checkpoint(ws, ckpt)
    return ckpt


def cancel_autonomous_business_workflow(workspace_root: Path, project_id: str) -> Dict[str, Any]:
    """Cancel a queued or running workflow, serialized with supervisor execution ownership."""
    ws = Path(workspace_root).resolve()
    wf_dir = _workflows_dir(ws)
    lock_path = assert_dev_path_contained(wf_dir / ".supervisor.lock", ws)
    with cross_process_file_lock(lock_path):
        ckpt_p = _checkpoint_path(ws, project_id)
        if not ckpt_p.exists():
            raise ValueError(f"No autonomous workflow checkpoint found for '{project_id}'.")
        ckpt = json.loads(ckpt_p.read_text(encoding="utf-8"))
        ckpt["cancelled"] = True
        ckpt["status"] = "CANCELLED"
        ckpt["stage"] = "CANCELLED"
        _save_checkpoint(ws, ckpt)
        return ckpt


def get_autonomous_workflow_status(workspace_root: Path, project_id: str) -> Dict[str, Any]:
    """Read-only workflow status and deliverable evidence."""
    ws = Path(workspace_root).resolve()
    ckpt_p = _checkpoint_path(ws, project_id)
    if not ckpt_p.exists():
        raise ValueError(f"No autonomous workflow checkpoint found for '{project_id}'.")
    return json.loads(ckpt_p.read_text(encoding="utf-8"))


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
    with cross_process_file_lock(lock_path):
        for cf in sorted(wf_dir.glob("*.json")):
            if target_project_id and cf.stem != target_project_id:
                continue
            try:
                ckpt = json.loads(cf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if ckpt.get("cancelled") or ckpt.get("status") in TERMINAL_WORKFLOW_STATUSES:
                continue
            auth_err = _validate_auth_record(ckpt)
            if auth_err:
                if isinstance(ckpt, dict) and ckpt.get("project_id"):
                    ckpt["status"] = "BLOCKED"
                    ckpt["stage"] = "INVALID_AUTHORIZATION"
                    _save_checkpoint(ws, ckpt)
                continue

            pid = str(ckpt.get("project_id") or cf.stem)
            max_steps = int(ckpt["max_steps"])
            ex = COOProjectExecutor(ws)
            ckpt["status"] = "RUNNING"
            ckpt["owner_pid"] = os.getpid()
            _save_checkpoint(ws, ckpt)

            for _ in range(max_steps_per_tick):
                now_utc = datetime.now(timezone.utc)
                if now_utc >= datetime.fromisoformat(str(ckpt["expires_at"])).astimezone(timezone.utc):
                    ckpt["status"] = "BLOCKED"
                    ckpt["stage"] = "EXPIRED"
                    _save_checkpoint(ws, ckpt)
                    break
                if int(ckpt.get("steps_executed_count", 0)) >= max_steps:
                    ckpt["status"] = "BLOCKED"
                    ckpt["stage"] = "BUDGET_EXHAUSTED"
                    _save_checkpoint(ws, ckpt)
                    break
                if ckpt.get("action_plan") is not None:
                    mismatch_err = ex.verify_tasks_match_action_plan(pid, ckpt["action_plan"])
                    if mismatch_err:
                        ckpt["status"] = "BLOCKED"
                        ckpt["stage"] = "TASK_PLAN_MISMATCH"
                        ckpt["error"] = mismatch_err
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

            if ckpt["status"] in TERMINAL_WORKFLOW_STATUSES and not ckpt.get("terminal_reported"):
                fb = _emit_terminal_feedback(ws, ckpt)
                ckpt["terminal_reported"] = True
                ckpt["terminal_feedback"] = fb
                _save_checkpoint(ws, ckpt)

            outcomes.append({"project_id": pid, "status": ckpt["status"], "steps_executed_count": ckpt["steps_executed_count"]})
    return outcomes


def run_autonomous_business_workflow(
    workspace_root: Path,
    requirement_text: str,
    *,
    structured_action_plan: Optional[Dict[str, Any]] = None,
    allow_unsupported_for_gate: bool = False,
    max_steps: int = 10,
) -> Dict[str, Any]:
    """Enqueue and run a bounded autonomous business workflow to completion/boundary."""
    ws = Path(workspace_root).resolve()
    ckpt = enqueue_authorized_business_workflow(
        ws,
        requirement_text,
        structured_action_plan=structured_action_plan,
        allow_unsupported_for_gate=allow_unsupported_for_gate,
        max_steps=max_steps,
    )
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
        "terminal_feedback": ckpt.get("terminal_feedback"),
        "coo_execution": snap.get("coo_execution"),
    }
