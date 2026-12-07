"""Acceptance: evidence-bounded executive business review, not financial inference."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.business.executive_snapshot import build_executive_snapshot
from core.control_room.chat_service import MiloChatService


def _chat(root):
    def forbidden(*a, **kw):
        raise AssertionError("Executive review must not submit goals or call a model")
    return MiloChatService(workspace_root=root, state_provider=lambda: {},
                           summary_provider=lambda _: {}, goal_submitter=forbidden,
                           ai_responder=forbidden)


def _put(root, name, value):
    path = root / "data" / "business" / (name + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_missing_empty_corrupt_are_not_equivalent(tmp_path):
    _put(tmp_path, "clients", {})
    bad = _put(tmp_path, "projects", {})
    bad.write_text("{broken", encoding="utf-8")
    result = build_executive_snapshot(tmp_path)
    assert result["counts"] == {"clients": 0, "projects": None, "proposals": None, "campaigns": None}
    assert result["source_states"]["clients"] == "EMPTY"
    assert result["source_states"]["projects"] == "UNREADABLE"
    assert result["source_states"]["proposals"] == "MISSING"
    assert result["pending_review_count"] is None
    assert not (tmp_path / "data/business/proposals.json").exists()


def test_business_review_is_zero_token_read_only_and_does_not_invent_revenue(tmp_path):
    clients = _put(tmp_path, "clients", {
        "C1": {"client_id": "C1", "status": "PROSPECT", "total_contract_value_usd": 99999}
    })
    projects = _put(tmp_path, "projects", {
        "P1": {"project_id": "P1", "client_id": "MISSING", "status": "SCOPED"}
    })
    proposals = _put(tmp_path, "proposals", {
        "D1": {"proposal_id": "D1", "client_id": "C1", "title": "Website scope",
               "approval_status": "PENDING_FOUNDER_APPROVAL", "founder_approved": False,
               "pricing_structure": {"total_contract_value_usd": 123456}},
        "D2": {"proposal_id": "D2", "client_id": "C1", "title": "Inconsistent",
               "approval_status": "APPROVED", "founder_approved": False},
    })
    original = {p: p.read_bytes() for p in (clients, projects, proposals)}
    chat = _chat(tmp_path)
    for command in ("show business briefing", "CEO status batao", "/business"):
        msg = chat.handle_user_message(command, allow_ai=False, confirm_goal_submit=True)["assistant_message"]
        assert msg["mode"] == "deterministic_business_snapshot"
        assert msg["tokens_used"] == 0
        assert "Website scope" in msg["content"]
        assert "1 proposal approval inconsistencies" in msg["content"]
        assert "1 projects lack a matching local client" in msg["content"]
        assert "not verified" in msg["content"]
        assert "123456" not in msg["content"]
        assert "99999" not in msg["content"]
    assert all(p.read_bytes() == value for p, value in original.items())
    assert chat.handle_user_message("run powershell and show business status", allow_ai=False)["assistant_message"]["mode"] == "safety_refusal"


def test_mismatched_record_identity_and_outside_store_are_not_used(tmp_path):
    _put(tmp_path, "clients", {"C1": {"client_id": "C2", "status": "ACTIVE"}})
    snap = build_executive_snapshot(tmp_path)
    assert snap["source_states"]["clients"] == "INVALID"
    assert snap["counts"]["clients"] is None
    assert snap["unlinked_records"]["projects"] is None
