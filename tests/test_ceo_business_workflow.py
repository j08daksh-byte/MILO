from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.business.proposal_engine import ProposalQuotationEngine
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


def test_ceo_workflow_readonly_preview_idempotent_save_milestones_and_approval_protection(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)
    prompt_no_budget = "plan business idea: client: Acme Solar; build customer intake portal and quote PDF"
    biz_dir = tmp_path / "data" / "business"

    # 1. Preview MUST NOT write any business records to disk and MUST NOT invent $12,000
    prev = svc.handle_user_message(prompt_no_budget, confirm_goal_submit=False, allow_ai=False)
    a_prev = prev["assistant_message"]
    assert a_prev["mode"] == "deterministic_ceo_business_preview"
    assert a_prev["tokens_used"] == 0
    meta_prev = a_prev["metadata"]
    assert meta_prev["persisted"] is False
    assert meta_prev["approval_status"] == "PREVIEW_ONLY"
    assert meta_prev["quotation"]["total_contract_value_usd"] is None
    assert not (biz_dir / "proposals.json").exists()
    assert not (biz_dir / "clients.json").exists()
    assert not (biz_dir / "projects.json").exists()
    assert not (biz_dir / "campaigns.json").exists()

    # 2. Confirmed save persists proposal, client, project milestones, and zero-reach/ROI marketing stub
    saved1 = svc.handle_user_message(prompt_no_budget, confirm_goal_submit=True, allow_ai=False)
    meta1 = saved1["assistant_message"]["metadata"]
    assert meta1["persisted"] is True
    assert meta1["approval_status"] == "PENDING_FOUNDER_APPROVAL"
    assert meta1["milestone_count"] >= 1
    assert (biz_dir / "proposals.json").exists()
    assert (biz_dir / "projects.json").exists()
    camps = json.loads((biz_dir / "campaigns.json").read_text(encoding="utf-8"))
    camp_rec = next(iter(camps.values()))
    assert camp_rec["projected_reach"] == 0
    assert camp_rec["expected_roi_multiplier"] == 0.0

    # 3. Repeated confirmation is idempotent
    saved2 = svc.handle_user_message(prompt_no_budget, confirm_goal_submit=True, allow_ai=False)
    assert saved2["assistant_message"]["metadata"]["idempotent_reuse"] is True

    # 4. Approved proposal protection: once founder approves, repeated generation MUST NOT overwrite/reset
    prop_id = meta1["proposal_id"]
    ProposalQuotationEngine(tmp_path).approve_proposal(prop_id, "j08daksh-byte")
    saved3 = svc.handle_user_message(prompt_no_budget, confirm_goal_submit=True, allow_ai=False)
    meta3 = saved3["assistant_message"]["metadata"]
    assert meta3["preserved_existing"] is True
    assert meta3["persisted"] is False
    assert ProposalQuotationEngine(tmp_path).get_proposal(prop_id).approval_status.value == "APPROVED"


def test_ceo_business_workflow_blocks_secrets(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)
    res = svc.handle_user_message(
        "ceo plan: integrate token ghp_1234567890abcdef1234567890abcdef1234",
        confirm_goal_submit=True,
        allow_ai=False,
    )
    assert res["assistant_message"]["mode"] == "safety_refusal"
    assert res["assistant_message"]["metadata"].get("persisted", False) is False
