from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.chat_service import MiloChatService
from core.control_room.server import create_app


def test_everyday_preferences_tasks_schedule_docs_and_operator_recovery(tmp_path: Path) -> None:
    src_dir = tmp_path / "inputs"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "leads.csv").write_text(
        "lead_id,category,amount_usd\nL1,solar,8000\nL2,retainer,2500\n",
        encoding="utf-8",
    )
    (src_dir / "brief.md").write_text(
        "# Solar Work Brief\nCheck local fixture and verify synthetic totals.\n",
        encoding="utf-8",
    )
    (src_dir / "fixture.html").write_text(
        "<!doctype html><html><head><title>Daily Fixture</title></head><body><h1>Ready</h1></body></html>",
        encoding="utf-8",
    )

    ai_prompts = []

    def _mock_ai(prompt: str, snapshot: dict) -> dict:
        ai_prompts.append((prompt, snapshot.get("bounded_history", "")))
        return {"reply": "Hinglish update: 10500 total solar leads ready hain.", "tokens_used": 25, "provider": "groq", "model": "openai/gpt-oss-120b"}

    app = create_app(workspace_root=tmp_path, session_token="everyday-token-123456")
    # Attach mocked AI responder cleanly
    chat_svc = app.state.service.chat_service
    chat_svc._ai_responder = _mock_ai

    client = TestClient(app, base_url="http://127.0.0.1:8770")
    boot = client.get("/?bootstrap=everyday-token-123456", follow_redirects=False)
    assert boot.status_code == 303
    csrf = client.get("/api/session").json()["csrf_token"]
    hdrs = {"X-MILO-Token": csrf}

    def _ask(text: str, *, confirm: bool = False, allow_ai: bool = False) -> dict:
        r = client.post("/api/chat", headers=hdrs, json={"text": text, "confirm_goal_submit": confirm, "allow_ai": allow_ai})
        assert r.status_code == 200
        return r.json()["assistant_message"]

    # 1. Preferences & memory across turns + AI context injection
    p = _ask("my preference is concise Hinglish updates")
    assert p["mode"] == "deterministic_preference_saved"
    rec = _ask("my preferences")
    assert rec["mode"] == "deterministic_memory_recall"
    assert "concise Hinglish updates" in rec["content"]

    # 2. Tasks, reminders & schedule management
    t1 = _ask("add task review Horizon deck tomorrow 11am")
    assert t1["mode"] == "deterministic_personal_task_created"
    r1 = _ask("remind me in 2 hours check Horizon leads")
    assert r1["mode"] == "deterministic_reminder_created"
    sched = _ask("what's my schedule")
    assert sched["mode"] == "deterministic_daily_schedule"
    assert sched["metadata"]["scheduled_count"] >= 2
    done = _ask("complete task review Horizon deck")
    assert done["mode"] == "deterministic_personal_task_updated"

    # 3. Document reading & accessible preview card inside chat
    doc = _ask("read file inputs/brief.md")
    assert doc["mode"] == "deterministic_document_preview"
    assert doc["metadata"]["deliverable_preview"]["verified"] is True
    assert "Solar Work Brief" in doc["metadata"]["deliverable_preview"]["preview_text"]

    # 4. Operator error recovery on missing folder
    err_res = _ask("process files in inputs/missing_folder save to outputs", confirm=True)
    assert err_res["mode"] == "deterministic_operator_error"
    assert "paused cleanly before completion" in err_res["content"].lower()

    # 5. Multi-step computer + browser workflow: confirmation card -> step-by-step interruption -> resume -> follow-up preview
    ask_conf = _ask("process files in inputs save to outputs and verify inputs/fixture.html step-by-step", confirm=False)
    assert ask_conf["mode"] == "deterministic_operator_confirmation"
    assert ask_conf["metadata"]["requires_confirmation"] is True

    paused = _ask("process files in inputs save to outputs and verify inputs/fixture.html step-by-step", confirm=True)
    assert paused["mode"] == "deterministic_operator_paused"
    assert paused["metadata"]["suggested_goal"]["action_label"] == "Resume Workflow"
    wf_id = paused["metadata"]["workflow_id"]

    # Resume via natural contextual follow-up ("resume that workflow")
    resumed = _ask("resume that workflow", confirm=True)
    assert resumed["mode"] == "deterministic_operator_completed"
    assert resumed["metadata"]["deliverable_preview"]["verified"] is True
    assert "10500.0" in resumed["metadata"]["deliverable_preview"]["preview_text"]
    assert f"Operator Deliverable ({wf_id})" == resumed["metadata"]["deliverable_preview"]["title"]

    # Follow-up preview ("show preview") + AI reasoning receives stored preference in bounded_history
    prev = _ask("show preview")
    assert prev["mode"] == "deterministic_document_preview"
    assert "10500.0" in prev["metadata"]["deliverable_preview"]["preview_text"]

    ai_turn = _ask("aur batao, explain what matters next", allow_ai=True)
    assert ai_turn["mode"] == "ai_read_only"
    assert "Pref:" in ai_prompts[0][1]


def test_everyday_deliverable_preview_and_resume_ui_playwright(tmp_path: Path) -> None:
    import socket
    import threading
    import time
    import uvicorn

    src_dir = tmp_path / "inputs"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "sales.csv").write_text("id,category,amount_usd\n1,solar,5000\n", encoding="utf-8")
    (src_dir / "note.md").write_text("# Daily Note\nSynthetic local note.\n", encoding="utf-8")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    app = create_app(workspace_root=tmp_path, session_token="pw-everyday-token-123456")
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    try:
        for _ in range(30):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.15)

        sys.path.insert(0, str(DEV_ROOT / "data" / "py_deps"))
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "0"
        from playwright.sync_api import sync_playwright

        errors = []
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True, args=["--no-first-run", "--disable-extensions"])
            page = browser.new_page(viewport={"width": 1280, "height": 840})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/?bootstrap=pw-everyday-token-123456", wait_until="networkidle")
            page.wait_for_selector("#view-chat.active .composer-textarea", timeout=8000)

            chk = page.locator('.composer-footer input[type="checkbox"]').first
            if chk.is_checked():
                chk.uncheck()

            ta = page.locator("#view-chat .composer-textarea")
            ta.fill("process files in inputs save to outputs step-by-step")
            ta.press("Enter")
            page.wait_for_selector('.confirm-action-card button:has-text("Confirm & Run")', timeout=6000)
            page.locator('.confirm-action-card button:has-text("Confirm & Run")').first.click()

            page.wait_for_selector('.confirm-action-card button:has-text("Resume Workflow")', timeout=6000)
            page.locator('.confirm-action-card button:has-text("Resume Workflow")').first.click()

            page.wait_for_selector(".deliverable-preview-card .preview-excerpt", timeout=8000)
            excerpt = page.locator(".deliverable-preview-card .preview-excerpt").last.inner_text()
            assert "5000.0" in excerpt
            browser.close()
        assert not errors
    finally:
        srv.should_exit = True
        th.join(timeout=3)

