"""Step 4 empirical verification: outreach, features, tasks/reminders CRUD, projects/threads, memory search, & SSE stream."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from core.business.marketing_engine import ClientOutreachEngine
from core.control_room.server import create_app
from core.self_dev.feature_builder import FeatureBuilderEngine


def _csrf_headers(token: str) -> dict[str, str]:
    from core.control_room.server import _derive_csrf_token
    return {"X-MILO-Token": _derive_csrf_token(token)}


def test_step4_all_exposed_companion_and_business_apis(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True)
    tok = "step4_test_session_token_abcdef0123456789"
    app = create_app(tmp_path, session_token=tok)
    client = TestClient(app, base_url="http://127.0.0.1:8770")
    hdrs = _csrf_headers(tok)

    # 1. Unlock session cookie persists across window restarts (Max-Age set)
    r_unlock = client.post("/api/auth/unlock", json={"token": tok})
    assert r_unlock.status_code == 200
    assert "max-age=" in (r_unlock.headers.get("set-cookie") or "").lower()

    # 2. Compact overview returns concise polling payload vs full overview
    r_full = client.get("/api/overview", headers=hdrs)
    r_compact = client.get("/api/overview?compact=true", headers=hdrs)
    assert r_full.status_code == 200 and r_compact.status_code == 200
    assert r_compact.json().get("compact") is True
    assert "counts" in r_compact.json()

    # 3. Project CRUD + Thread create inside project + rename + delete project unassigns
    r_prj = client.post("/api/chat/projects", headers=hdrs, json={"name": "Alpha Clients"})
    assert r_prj.status_code == 200
    prj_id = r_prj.json()["project"]["project_id"]

    r_ren_prj = client.patch(f"/api/chat/projects/{prj_id}", headers=hdrs, json={"name": "Alpha Renamed"})
    assert r_ren_prj.status_code == 200
    assert r_ren_prj.json()["project"]["name"] == "Alpha Renamed"

    r_thr = client.post("/api/chat/threads", headers=hdrs, json={"title": "First Chat", "project_id": prj_id})
    assert r_thr.status_code == 200
    thr_id = r_thr.json()["thread"]["thread_id"]
    assert r_thr.json()["thread"]["project_id"] == prj_id

    r_ren_thr = client.patch(f"/api/chat/threads/{thr_id}", headers=hdrs, json={"title": "Renamed Chat"})
    assert r_ren_thr.status_code == 200
    assert r_ren_thr.json()["title"] == "Renamed Chat"

    r_del_prj = client.delete(f"/api/chat/projects/{prj_id}", headers=hdrs)
    assert r_del_prj.status_code == 200

    # 4. Companion task PATCH + DELETE & reminder COMPLETE + DELETE
    r_task = client.post("/api/companion/tasks", headers=hdrs, json={"title": "Call Bright Solar"})
    assert r_task.status_code == 200
    tasks = r_task.json()["day"]["tasks"]
    oid = tasks[0]["id"]

    r_patch_task = client.patch(
        f"/api/companion/tasks/{oid}",
        headers=hdrs,
        json={"title": "Call Bright Solar Updated", "priority": "P1"},
    )
    assert r_patch_task.status_code == 200
    assert r_patch_task.json()["objective"]["title"] == "Call Bright Solar Updated"

    r_del_task = client.delete(f"/api/companion/tasks/{oid}", headers=hdrs)
    assert r_del_task.status_code == 200

    r_rem = client.post("/api/companion/reminders", headers=hdrs, json={"title": "Pay domain invoice", "deadline_hint": "tomorrow 10am"})
    assert r_rem.status_code == 200
    rem_id = r_rem.json()["day"]["reminders"][0]["id"]
    r_done_rem = client.post(f"/api/companion/reminders/{rem_id}/complete", headers=hdrs)
    assert r_done_rem.status_code == 200
    assert len(r_done_rem.json()["day"]["reminders"]) == 0

    r_rem2 = client.post("/api/companion/reminders", headers=hdrs, json={"title": "Temporary reminder", "deadline_hint": "tomorrow 11am"})
    rem_id2 = r_rem2.json()["day"]["reminders"][0]["id"]
    assert client.delete(f"/api/companion/reminders/{rem_id2}", headers=hdrs).status_code == 200

    # 5. Memory search & chat stream immediate status event
    client.post("/api/chat", headers=hdrs, json={"text": "remember that Daksh prefers Next.js landing pages", "thread_id": thr_id})
    r_msearch = client.get("/api/memory/search?q=landing+pages", headers=hdrs)
    assert r_msearch.status_code == 200
    assert "memories" in r_msearch.json()

    r_stream = client.post("/api/chat/stream", headers=hdrs, json={"text": "what are you doing", "thread_id": thr_id, "reasoning_mode": "deep"})
    assert r_stream.status_code == 200
    assert "event: status" in r_stream.text
    assert "Thinking deeply..." in r_stream.text
    assert "event: done" in r_stream.text
    assert "suggested_actions" in r_stream.text

    # 6. Outreach discover / draft approve-send gate / triage / inbox poll
    eng = ClientOutreachEngine(tmp_path)
    draft = eng.draft_website_pitch(company="Jaipur Dental", email="hello@jaipurdental.example", region="Jaipur")
    assert client.get("/api/outreach/status", headers=hdrs).status_code == 200
    assert client.post(f"/api/outreach/drafts/{draft['draft_id']}/approve-send", headers=hdrs, json={"confirm": False}).status_code == 403
    r_send = client.post(f"/api/outreach/drafts/{draft['draft_id']}/approve-send", headers=hdrs, json={"confirm": True})
    assert r_send.status_code == 200
    assert r_send.json()["status"] in ("APPROVED_AWAITING_SMTP_CONFIG", "SENT")

    r_triage = client.post(
        "/api/outreach/triage",
        headers=hdrs,
        json={"from_email": "lead@jaipurdental.example", "incoming_message": "What is the price and timeline?", "company": "Jaipur Dental"},
    )
    assert r_triage.status_code == 200
    assert r_triage.json()["shortlisted"] is True

    with patch.object(ClientOutreachEngine, "discover_website_prospects", return_value={"discovered_count": 1, "emails_found_count": 0, "prospects": []}):
        r_disc = client.post("/api/outreach/discover", headers=hdrs, json={"niche": "dental", "region": "Jaipur"})
        assert r_disc.status_code == 200

    assert client.post("/api/outreach/poll-inbox", headers=hdrs).json()["status"] == "AWAITING_IMAP_CONFIG"

    # 7. Features list + fail-closed approve
    fb = FeatureBuilderEngine(tmp_path).request_feature(description="WhatsApp invoice sync")
    assert client.get("/api/features", headers=hdrs).json()["pending_count"] == 1
    assert client.post(f"/api/features/{fb['feature_id']}/approve", headers=hdrs, json={"confirm": False}).status_code == 403
    r_fapp = client.post(f"/api/features/{fb['feature_id']}/approve", headers=hdrs, json={"confirm": True})
    assert r_fapp.status_code == 200
    assert r_fapp.json()["founder_approved"] is True


def test_natural_outreach_agent_creation_and_json_unwrap(tmp_path: Path) -> None:
    from core.control_room.chat_service import MiloChatService
    from core.control_room.service import ControlRoomService

    # 1. Truncated raw JSON {"response_type": "chat_reply", "reply": "..."} must cleanly unwrap
    truncated_json = (
        '{\n  "response_type": "chat_reply",\n  "reply": "Hey Daksh!\\n\\n'
        'Here is your outreach step:\\nfor row in reader:\\n    pass'
    )
    unwrapped = MiloChatService._extract_chat_reply_text(truncated_json)
    assert unwrapped is not None
    assert unwrapped.startswith("Hey Daksh!")
    assert '"response_type"' not in unwrapped

    # 2. Natural city outreach ask discovers prospects, stages draft, and avoids 1-line AI stub
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    svc = ControlRoomService(tmp_path)
    chat_svc = svc.chat_service
    fake_discovery = {
        "niche": "retail boutiques and local stores needing e-commerce",
        "region": "Indore",
        "scope": "local",
        "discovered_count": 1,
        "emails_found_count": 1,
        "prospects": [
            {
                "company": "Malwa Silk House",
                "website": "https://malwasilk.example",
                "public_emails": ["owner@malwasilk.example"],
                "site_gap": "no_online_checkout",
                "fit_score": 88,
            }
        ],
    }
    with patch.object(ClientOutreachEngine, "discover_website_prospects", return_value=fake_discovery):
        r1 = chat_svc.handle_user_message(
            "i want to build e commers platform cold mail around people of indore rn and tell me whoom you message keep it profeshnal not too long should not sound ai generated",
            allow_ai=False,
        )
    a1 = r1["assistant_message"]
    assert a1["mode"] == "deterministic_outreach_discovery"
    assert "Malwa Silk House" in a1["content"]
    assert "owner@malwasilk.example" in a1["content"]
    assert a1["metadata"].get("draft_id")
    assert a1["metadata"].get("milo_status") == "needs_approval"

    # 3. Conversational "can you make an agent for this" creates real MILO agent using thread context
    r2 = chat_svc.handle_user_message(
        "can you make an agent for this, this would be my regular work in some while",
        thread_id=r1["thread_id"],
        allow_ai=False,
    )
    a2 = r2["assistant_message"]
    assert a2["mode"] == "deterministic_agent_created"
    assert a2["metadata"].get("agent_id")
    assert a2["metadata"].get("milo_status") == "done"
    assert "Zapier" not in a2["content"]
    assert "Agents" in a2["content"]

    # 4. Compact overview carries pending_titles and concise chat prompt omits JSON wrapper when no tool attached
    ov_compact = svc.get_overview(compact=True)
    assert "pending_titles" in ov_compact
    pkg = ControlRoomService.build_compact_chat_prompt(
        prompt="Explain cold email subject line best practices",
        snapshot={"runner_health": {"state": "IDLE"}, "economy_mode": "FREE_ONLY"},
        provider="groq",
        model_id="openai/gpt-oss-120b",
        classification_value="CONFIDENTIAL_PRIVATE",
        include_tool_schema=False,
    )
    assert "never JSON" in pkg["system_part"]
    assert "Optional JSON" not in pkg["system_part"]

    # 5. "email 30 clients of indore" triggers live outreach scan with limit=30 (does not ask user for contacts)
    with patch.object(ClientOutreachEngine, "discover_website_prospects", return_value=fake_discovery) as mock_disc:
        r3 = chat_svc.handle_user_message(
            "on gmail use my mail and i want you to email 30 clients of indore they look and reply them and transfer me the final ones only",
            allow_ai=False,
        )
    assert mock_disc.call_args.kwargs["region"] == "Indore"
    assert mock_disc.call_args.kwargs["limit"] == 30
    assert r3["assistant_message"]["mode"] == "deterministic_outreach_discovery"

    # 6. Gmail DPAPI mail-config save & read never leak secret back over HTTP
    tok = "gmail_dpapi_test_tok_abcdef0123456789"
    app = create_app(tmp_path, session_token=tok)
    cl = TestClient(app, base_url="http://127.0.0.1:8770")
    cl.post("/api/auth/unlock", json={"token": tok})
    hdrs = _csrf_headers(tok)
    r_mc_save = cl.post(
        "/api/outreach/mail-config",
        headers=hdrs,
        json={"email_address": "founder@example.com", "app_password": "abcd efgh ijkl mnop"},
    )
    assert r_mc_save.status_code == 200
    assert r_mc_save.json()["configured"] is True
    assert r_mc_save.json()["email"] == "founder@example.com"
    r_mc_get = cl.get("/api/outreach/mail-config", headers=hdrs)
    assert r_mc_get.status_code == 200
    assert "abcdefghijklmnop" not in r_mc_get.text
    assert "smtp_pass" not in r_mc_get.json()

    # 7. SelfHealer distinguishes Python NameError from frontend JS ReferenceError
    from core.self_dev.self_healer import SelfHealerWatchdog
    diag_py = SelfHealerWatchdog(tmp_path).diagnose_and_solve_error("name 'assert_dev_path_contained' is not defined")
    assert "Python" in diag_py["root_cause"] or "NameError" in diag_py["recommended_solution"] or "stack" in diag_py["recommended_solution"]
    assert "app.js" not in diag_py["recommended_solution"]

    # 8. Dedicated Client Outreach Agent chat remembers Daksh Jain, custom pitch, and checks replies without hijack
    r_cust = chat_svc.handle_user_message(
        "in my name add Daksh Jain we are a freelancer team helping brands grow digital presence reply to connect on call or wp i APPROVE",
        allow_ai=False,
    )
    assert r_cust["assistant_message"]["mode"] == "deterministic_agent_created"
    assert r_cust["assistant_message"]["metadata"].get("name") == "client_outreach_agent"

    r_ag_get = cl.get("/api/agents/client_outreach_agent/chat", headers=hdrs)
    assert r_ag_get.status_code == 200
    assert r_ag_get.json()["memory"]["sender_name"] == "Daksh Jain"

    r_ag_rep = cl.post("/api/agents/client_outreach_agent/chat", headers=hdrs, json={"message": "koi reply aaya?"})
    assert r_ag_rep.status_code == 200
    assert "Inbox & Shortlist Update" in r_ag_rep.json()["reply"]

    # 9. "globally" sets region="global" rather than falling back to Indore
    with patch.object(ClientOutreachEngine, "discover_website_prospects", return_value=fake_discovery) as mock_glob:
        chat_svc.handle_user_message("find e-commerce clients globally and draft cold emails", allow_ai=False)
    assert mock_glob.call_args.kwargs["region"] == "global"

    # 10. Auto-loop start/stop API + natural commands + enriched shortlisted reply_draft_body
    r_loop_on = cl.post("/api/agents/client_outreach_agent/auto-loop", headers=hdrs, json={"enabled": True, "interval_minutes": 15, "stop_when_client_found": True})
    assert r_loop_on.status_code == 200
    assert r_loop_on.json()["memory"]["auto_loop_enabled"] is True

    r_loop_stop = cl.post("/api/agents/client_outreach_agent/chat", headers=hdrs, json={"message": "stop auto loop"})
    assert r_loop_stop.status_code == 200
    assert r_loop_stop.json()["memory"]["auto_loop_enabled"] is False

    r_loop_start = cl.post("/api/agents/client_outreach_agent/chat", headers=hdrs, json={"message": "start auto loop every 10 min"})
    assert r_loop_start.status_code == 200
    assert r_loop_start.json()["memory"]["auto_loop_enabled"] is True
    assert r_loop_start.json()["memory"]["auto_loop_interval_minutes"] == 10

    ClientOutreachEngine(tmp_path).triage_prospect_reply(
        from_email="warm@indoreshop.example",
        incoming_message="Yes interested, what is your pricing?",
        company="Indore Shop",
    )
    ag_chat_now = cl.get("/api/agents/client_outreach_agent/chat", headers=hdrs).json()
    assert len(ag_chat_now["outreach_status"]["shortlisted"]) >= 1
    assert ag_chat_now["outreach_status"]["shortlisted"][0]["reply_draft_body"]

    # 11. ImapInboxWatcher with require_known_lead=True ignores automated noreply & unrelated personal inbox mail
    from core.connectors.remote_and_mail_bridge import ImapInboxWatcher
    watcher = ImapInboxWatcher(tmp_path)
    ClientOutreachEngine(tmp_path).register_leads([{"company": "Real Brand", "email": "reallead@brand.example", "source": "scan"}])
    imap_res = watcher.process_incoming_messages(
        [
            {"from_email": "no-reply@accounts.google.com", "subject": "Terms of Service", "body": "Important update"},
            {"from_email": "security@mail.instagram.com", "subject": "New login", "body": "We noticed a login"},
            {"from_email": "friend@personal.example", "subject": "Dinner tonight?", "body": "Are we meeting?"},
            {"from_email": "reallead@brand.example", "subject": "Re: Brand website", "body": "Interested! How much does it cost?"},
        ],
        require_known_lead=True,
    )
    intents = {r["from_email"]: r["intent"] for r in imap_res["results"]}
    assert intents["no-reply@accounts.google.com"] == "IGNORED_AUTOMATED"
    assert intents["security@mail.instagram.com"] == "IGNORED_AUTOMATED"
    assert intents["friend@personal.example"] == "IGNORED_NON_LEAD"
    assert intents["reallead@brand.example"] == "ASK_PRICE"

    # 12. Dismiss draft endpoint removes queued draft cleanly
    d_rm = ClientOutreachEngine(tmp_path).draft_cold_email(lead_email="reallead@brand.example", value_proposition="website")
    assert cl.delete(f"/api/outreach/drafts/{d_rm['draft_id']}", headers=hdrs).status_code == 200


def test_outreach_email_filter_and_autopilot_tick(tmp_path, monkeypatch):
    from core.business.marketing_engine import ClientOutreachEngine, _is_usable_email
    from core.business.creator_pipeline import AgentOrchestrator
    from core.connectors.remote_and_mail_bridge import ImapInboxWatcher
    from core.security.local_credential_store import LocalCredentialStore

    assert _is_usable_email("hello@indorenamkeen.example") is True
    assert _is_usable_email("logo@2x.png") is False
    assert _is_usable_email("abc@o123.ingest.sentry.io") is False
    assert _is_usable_email("noreply@shop.example") is False

    eng = ClientOutreachEngine(tmp_path)
    res = eng.discover_website_prospects(
        niche="clothing brand",
        region="India",
        limit=2,
        search_fn=lambda q, lim: [{"title": "Indore Threads", "url": "https://indorethreads.example", "snippet": "Contact us"}],
        fetch_fn=lambda url: {"html": "<html><body>hero@2x.png abc@o123.ingest.sentry.io founders@indorethreads.example</body></html>"},
    )
    assert res["leads_added"] == 1
    assert res["prospects"][0]["public_emails"] == ["founders@indorethreads.example"]

    orch = AgentOrchestrator(tmp_path)
    orch.spawn_agent(name="client_outreach_agent", role="Outreach")
    data = orch._load()
    ag = next(a for a in data["agents"] if a["name"] == "client_outreach_agent")
    mem = ag.setdefault("memory", {})
    mem["sender_name"] = "Daksh Jain"
    mem["target_niches"] = ["clothing brand"]
    mem["auto_loop_enabled"] = True
    mem["auto_send_approved"] = True
    mem["last_auto_tick_at"] = None
    orch._save(data)

    monkeypatch.setattr(
        LocalCredentialStore,
        "get_mail_config",
        lambda self, include_secret=False: {"configured": True, "email": "daksh@example.com"},
    )
    monkeypatch.setattr(
        ClientOutreachEngine,
        "discover_website_prospects",
        lambda self, *a, **kw: {
            "leads_added": 1,
            "prospects": [{"company": "Indore Namkeen Co", "public_emails": ["hello@indorenamkeen.example"]}],
        },
    )
    sent_ids = []
    monkeypatch.setattr(
        ClientOutreachEngine,
        "approve_and_send_draft",
        lambda self, draft_id, founder_approved=False: sent_ids.append((draft_id, founder_approved)) or {"sent": True, "draft_id": draft_id},
    )
    monkeypatch.setattr(ImapInboxWatcher, "poll_live_imap", lambda self, limit=15: {"processed_count": 0, "results": []})

    tick = orch.tick_outreach_auto_loop()
    assert "client_outreach_agent" in tick["ticked_agents"]
    assert len(sent_ids) >= 1 and sent_ids[0][1] is True
