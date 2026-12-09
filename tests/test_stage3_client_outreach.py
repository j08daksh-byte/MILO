from __future__ import annotations

from pathlib import Path

import pytest

from core.business.marketing_engine import ClientOutreachEngine
from core.control_room.chat_service import MiloChatService


def test_outreach_lead_extraction_drafting_approval_gate_and_daily_cap(tmp_path: Path) -> None:
    eng = ClientOutreachEngine(tmp_path)

    # 1. Extract real leads from local HTML directory via BeautifulSoup
    html_file = tmp_path / "directory.html"
    html_file.write_text(
        "<html><body>"
        "<div>Apex Solar <a href='mailto:hello@apexsolar.example' data-company='Apex Solar' data-niche='solar'>Email</a></div>"
        "<div>Apex Dup <a href='mailto:hello@apexsolar.example' data-company='Apex Solar'>Email</a></div>"
        "</body></html>",
        encoding="utf-8",
    )
    res = eng.extract_leads_from_local_html(html_file)
    assert res["total_leads"] == 1
    assert res["added"] == 1
    assert res["leads"][0]["fit_score"] >= 75

    # 2. Draft cold email & reply (always PENDING_FOUNDER_APPROVAL initially)
    draft = eng.draft_cold_email(
        lead_email="hello@apexsolar.example",
        value_proposition="automated booking site and quote calculator",
        prototype_preview_path="data/site_builds/apex_preview.html",
    )
    assert draft["status"] == "PENDING_FOUNDER_APPROVAL"
    assert draft["founder_approved"] is False

    rep = eng.draft_reply(
        from_email="hello@apexsolar.example",
        incoming_message="Can you send pricing?",
        reply_goal="Share fixed-fee website package and schedule a 10-min intro call.",
    )
    assert rep["status"] == "PENDING_FOUNDER_APPROVAL"

    # 3. Unapproved send blocked fail-closed
    with pytest.raises(PermissionError, match="founder_approved=True required"):
        eng.approve_and_send_draft(draft["draft_id"], founder_approved=False)

    # 4. Approved send without SMTP env records APPROVED_AWAITING_SMTP_CONFIG safely
    no_smtp = eng.approve_and_send_draft(draft["draft_id"], founder_approved=True, environ={})
    assert no_smtp["status"] == "APPROVED_AWAITING_SMTP_CONFIG"
    assert no_smtp["sent"] is False

    # 5. Approved send with mocked transport sends cleanly & enforces daily cap
    sent_log: list[dict] = []
    sent_res = eng.approve_and_send_draft(
        draft["draft_id"],
        founder_approved=True,
        max_daily_sends=1,
        smtp_sender=lambda **kw: sent_log.append(kw),
    )
    assert sent_res["status"] == "SENT"
    assert sent_res["sent_today"] == 1
    assert len(sent_log) == 1

    with pytest.raises(RuntimeError, match="Daily cold-email cap reached"):
        eng.approve_and_send_draft(
            rep["draft_id"],
            founder_approved=True,
            max_daily_sends=1,
            smtp_sender=lambda **kw: sent_log.append(kw),
        )


def test_chat_service_outreach_draft_and_status(tmp_path: Path) -> None:
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})

    reply, mode, tok, meta = svc._route_reply(
        "draft cold email for Bright Clinic (contact@brightclinic.example): automated patient booking",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert mode == "deterministic_outreach_draft"
    assert tok == 0
    assert meta["status"] == "PENDING_FOUNDER_APPROVAL"
    assert "Bright Clinic" in reply

    s_reply, s_mode, s_tok, s_meta = svc._route_reply("outreach status", confirm_goal_submit=False, allow_ai=False)
    assert s_mode == "deterministic_outreach_status"
    assert s_tok == 0
    assert s_meta["leads_count"] == 1
    assert s_meta["pending_drafts_count"] == 1
