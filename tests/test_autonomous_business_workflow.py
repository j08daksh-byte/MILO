from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.business.autonomous_orchestrator import (
    cancel_autonomous_business_workflow,
    enqueue_authorized_business_workflow,
    resume_autonomous_business_workflow,
    tick_authorized_business_workflows,
)
from core.control_room.chat_service import MiloChatService


def _make_chat(ws: Path) -> MiloChatService:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "milo_policy.json").write_text(
        json.dumps({"version": "1.0.0", "personal_timezone": "Asia/Kolkata"}),
        encoding="utf-8",
    )
    return MiloChatService(
        ws,
        state_provider=lambda: {},
        summary_provider=lambda: "",
        goal_submitter=lambda *a, **k: {},
    )


def test_autonomous_business_queue_contract_feedback_and_restart_recovery(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)

    # 1. Unconfirmed chat request requires founder confirmation
    unconf = svc.handle_user_message(
        "autonomous business workflow: client: Apex Grid; build telemetry portal and QA suite",
        confirm_goal_submit=False,
        allow_ai=False,
    )["assistant_message"]
    assert unconf["mode"] == "deterministic_ceo_input_required"

    # 2. Confirmed chat request enqueues into background supervisor queue
    queued = svc.handle_user_message(
        "autonomous business workflow: client: Apex Grid; build telemetry portal and QA suite",
        confirm_goal_submit=True,
        allow_ai=False,
    )["assistant_message"]
    assert queued["mode"] == "deterministic_autonomous_business_queued"
    assert queued["tokens_used"] == 0
    pid = queued["metadata"]["project_id"]

    # 3. Supervisor ticks advance to AWAITING_FOUNDER_DECISION and emit terminal summary once
    resumed = resume_autonomous_business_workflow(tmp_path, pid, max_steps=10)
    assert resumed["status"] == "AWAITING_FOUNDER_DECISION"
    assert resumed["stage"] == "FOUNDER_REVIEW"
    assert resumed["coo_execution"]["completed_tasks"] == 2
    summary_p = tmp_path / "data" / "business" / "autonomous_workflows" / f"{pid}_summary.md"
    assert summary_p.is_file()
    assert "Founder sign-off required" in summary_p.read_text(encoding="utf-8")


def test_workflow_cancellation_and_malformed_auth_rejection(tmp_path: Path) -> None:
    ckpt = enqueue_authorized_business_workflow(
        tmp_path,
        "client: Cancel Corp; build telemetry portal",
        max_steps=5,
    )
    pid = ckpt["project_id"]
    cancelled = cancel_autonomous_business_workflow(tmp_path, pid)
    assert cancelled["status"] == "CANCELLED"
    assert tick_authorized_business_workflows(tmp_path) == []

    # Malformed authorization record (max_steps=0) is rejected and blocked
    bad_p = tmp_path / "data" / "business" / "autonomous_workflows" / "BAD-WF.json"
    bad_p.write_text(
        json.dumps({"project_id": "BAD-WF", "authorized": True, "max_steps": 0, "expires_at": "2099-01-01T00:00:00+00:00", "status": "QUEUED"}),
        encoding="utf-8",
    )
    assert tick_authorized_business_workflows(tmp_path) == []
    bad_after = json.loads(bad_p.read_text(encoding="utf-8"))
    assert bad_after["status"] == "BLOCKED"
    assert bad_after["stage"] == "INVALID_AUTHORIZATION"
