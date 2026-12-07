from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.business.executive_snapshot import build_executive_snapshot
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


def test_complete_local_business_project_workflow_and_unknown_financials(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)

    # 1. CEO plan with NO budget -> persisted proposals.json & projects.json MUST preserve None (no 0.0 or $5000/$8000)
    plan_res = svc.handle_user_message(
        "plan business idea: client: Horizon Robotics; build local telemetry dashboard and QA suite",
        confirm_goal_submit=True,
        allow_ai=False,
    )
    meta = plan_res["assistant_message"]["metadata"]
    assert meta["persisted"] is True
    pid = meta["project_id"]
    prop_id = meta["proposal_id"]

    proposals = json.loads((tmp_path / "data" / "business" / "proposals.json").read_text(encoding="utf-8"))
    assert proposals[prop_id]["pricing_structure"]["total_contract_value_usd"] is None

    projects = json.loads((tmp_path / "data" / "business" / "projects.json").read_text(encoding="utf-8"))
    assert projects[pid]["budget_usd"] is None
    assert all(m["fee_allocation_usd"] is None for m in projects[pid]["milestones"])

    # 2. COO converts milestones to dependency-aware tasks
    conv = svc.handle_user_message(f"coo convert project {pid}", allow_ai=False)["assistant_message"]
    assert conv["mode"] == "deterministic_coo_execution"
    assert conv["metadata"]["created"] == 3

    # 3. Execute M1_DISCOVERY -> verified deliverable on disk
    ex1 = svc.handle_user_message(f"coo execute project {pid}", allow_ai=False)["assistant_message"]["metadata"]
    assert ex1["status"] == "COMPLETED"
    assert ex1["milestone_id"] == "M1"
    assert (tmp_path / ex1["evidence_path"]).is_file()

    # 4. Execute M2_PROTOTYPE -> verified deliverable on disk
    ex2 = svc.handle_user_message(f"coo execute project {pid}", allow_ai=False)["assistant_message"]["metadata"]
    assert ex2["status"] == "COMPLETED"
    assert ex2["milestone_id"] == "M2"
    assert (tmp_path / ex2["evidence_path"]).is_file()

    # 5. M3_HANDOVER requires founder sign-off -> MUST NOT auto-execute
    ex3 = svc.handle_user_message(f"coo execute project {pid}", allow_ai=False)["assistant_message"]["metadata"]
    assert ex3["status"] == "AWAITING_FOUNDER_DECISION"

    # 6. ExecutiveSnapshot reports completed tasks & actionable founder decision
    snap = build_executive_snapshot(tmp_path)
    assert snap["coo_execution"]["completed_tasks"] == 2
    assert len(snap["coo_execution"]["awaiting_founder_decisions"]) == 1
