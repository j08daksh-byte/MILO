from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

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


def test_ceo_business_workflow_preview_persist_and_executive_snapshot(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)
    prompt = (
        "plan business idea: client: Acme Solar; build customer intake portal and automated quote PDF "
        "for $18000 fixed fee"
    )

    # 1. Preview-first does not mutate disk
    prev = svc.handle_user_message(prompt, confirm_goal_submit=False, allow_ai=False)
    a_prev = prev["assistant_message"]
    assert a_prev["mode"] == "deterministic_ceo_business_preview"
    assert a_prev["tokens_used"] == 0
    meta = a_prev["metadata"]
    assert meta["persisted"] is False
    assert meta["approval_status"] == "PENDING_FOUNDER_APPROVAL"
    assert meta["verified_facts"] and meta["estimates"] and meta["assumptions"] and meta["missing_info"]
    assert meta["risks"] and meta["next_steps"] and meta["deliverables"]

    # 2. Confirmed save persists locally and updates /business ExecutiveSnapshot
    saved = svc.handle_user_message(prompt, confirm_goal_submit=True, allow_ai=False)
    a_saved = saved["assistant_message"]
    assert a_saved["mode"] == "deterministic_ceo_business_plan"
    assert a_saved["metadata"]["persisted"] is True
    assert a_saved["metadata"]["quotation"]["total_contract_value_usd"] == 18000.0

    biz = svc.handle_user_message("/business", allow_ai=False)["assistant_message"]
    assert biz["mode"] == "deterministic_business_snapshot"
    assert biz["tokens_used"] == 0


def test_ceo_business_workflow_blocks_secrets(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)
    res = svc.handle_user_message(
        "ceo plan: integrate token ghp_1234567890abcdef1234567890abcdef1234",
        confirm_goal_submit=True,
        allow_ai=False,
    )
    assert res["assistant_message"]["mode"] == "safety_refusal"
    assert res["assistant_message"]["metadata"].get("persisted", False) is False
