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


def test_freelance_website_prospect_discovery_pitch_triage_and_no_aurelia_hijack(tmp_path: Path) -> None:
    eng = ClientOutreachEngine(tmp_path)

    fake_results = [
        {"title": "Jaipur Silk House", "url": "https://www.justdial.com/Jaipur/Silk-House", "snippet": "Contact: silk@jaipursilk.example"},
        {"title": "Old Bakery", "url": "http://oldbakery.example", "snippet": "Fresh cakes"},
    ]
    def fake_fetch(url: str):
        return {"status": 200, "url": url, "html": "<html><body>Reach us: orders@oldbakery.example</body></html>", "error": ""}

    disc = eng.discover_website_prospects(
        niche="boutiques",
        region="Jaipur",
        scope="local",
        search_fn=lambda q, m: fake_results,
        fetch_fn=fake_fetch,
    )
    assert disc["discovered_count"] == 2
    assert disc["emails_found_count"] == 2
    assert disc["prospects"][0]["site_gap"] == "NO_WEBSITE"
    assert disc["prospects"][1]["site_gap"] == "WEAK_OR_UNOPTIMIZED_SITE"

    pitch = eng.draft_website_pitch(
        company="Jaipur Silk House",
        email="silk@jaipursilk.example",
        region="Jaipur",
        site_gap="NO_WEBSITE",
    )
    assert pitch["status"] == "PENDING_FOUNDER_APPROVAL"
    assert "Google indexing" in pitch["body"]
    assert "Jaipur" in pitch["body"]

    # Triage negative vs warm reply
    neg = eng.triage_prospect_reply(from_email="nope@example.com", incoming_message="Not interested, please stop.")
    assert neg["classification"] == "DO_NOT_CONTACT"
    assert neg["shortlisted"] is False

    warm = eng.triage_prospect_reply(
        from_email="silk@jaipursilk.example",
        incoming_message="How much does an e-commerce website cost and what is the timeline?",
        region="Jaipur",
    )
    assert warm["shortlisted"] is True
    assert warm["classification"] == "HOT_QUESTION"
    assert len(eng.get_shortlisted_leads()) == 1

    # Ensure Daksh's exact freelance messages NEVER hijack into AURELIA website build
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
    r1, m1, _, _ = svc._route_reply("can you find me costomers and cold mail them ??", confirm_goal_submit=False, allow_ai=False)
    assert m1 == "deterministic_outreach_pipeline"
    assert "find website clients:" in r1

    r2, m2, _, _ = svc._route_reply(
        "see i am a website freelanser i make websites so find suromers on google who dont have e commers ebsite and wmail them",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert m2 == "deterministic_outreach_pipeline"
    assert "AURELIA" not in r2

    r3, m3, _, _ = svc._route_reply("shortlisted leads", confirm_goal_submit=False, allow_ai=False)
    assert m3 == "deterministic_outreach_shortlist"
    assert "silk@jaipursilk.example" in r3
