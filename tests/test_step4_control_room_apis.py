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

    # 1. Unlock session cookie
    r_unlock = client.post("/api/auth/unlock", json={"token": tok})
    assert r_unlock.status_code == 200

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

    r_stream = client.post("/api/chat/stream", headers=hdrs, json={"text": "hello milo", "thread_id": thr_id})
    assert r_stream.status_code == 200
    assert "event: status" in r_stream.text
    assert "event: done" in r_stream.text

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
