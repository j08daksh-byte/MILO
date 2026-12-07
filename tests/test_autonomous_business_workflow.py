from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.business.autonomous_orchestrator import resume_autonomous_business_workflow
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


def test_autonomous_business_workflow_end_to_end_and_restart_recovery(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)

    # Single founder objective progresses automatically through planning -> tasks -> site_builder -> Playwright -> Founder Review
    res = svc.handle_user_message(
        "autonomous business workflow: client: Apex Grid; build telemetry portal and QA suite",
        allow_ai=False,
    )["assistant_message"]
    assert res["mode"] == "deterministic_autonomous_business"
    assert res["tokens_used"] == 0
    meta = res["metadata"]
    assert meta["status"] == "AWAITING_FOUNDER_DECISION"
    assert meta["stage"] == "FOUNDER_REVIEW"
    assert meta["coo_execution"]["completed_tasks"] == 2

    # Verify all generated site files have recorded SHA-256 hashes
    coo_tasks = json.loads((tmp_path / "data" / "business" / "coo_tasks.json").read_text(encoding="utf-8"))
    pid = meta["project_id"]
    m1 = coo_tasks[pid][0]
    assert len(m1["acceptance_evidence"]["file_hashes"]) >= 1

    # Restart recovery: resuming does NOT repeat M1/M2 and remains at AWAITING_FOUNDER_DECISION
    resumed = resume_autonomous_business_workflow(tmp_path, pid)
    assert resumed["status"] == "AWAITING_FOUNDER_DECISION"
    assert resumed["coo_execution"]["completed_tasks"] == 2
