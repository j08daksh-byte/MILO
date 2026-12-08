from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.council.economy import QuotaExhaustedPauseError
from core.control_room.server import create_app
from core.control_room.voice import (
    LocalVoiceController,
    probe_windows_sapi_capabilities,
    strip_markdown_for_speech,
)
from core.paths import PRODUCTION_ROOT
from scripts.launch_milo_control_room import ensure_background_supervisor


def test_voice_capabilities_wav_synthesis_barge_in_and_secret_block(tmp_path: Path) -> None:
    cleaned = strip_markdown_for_speech("Hey **Daksh**, check [notes](file:///e:/MILO/notes.md) and `status`.")
    assert "Daksh" in cleaned
    assert "[" not in cleaned
    assert "**" not in cleaned

    caps = probe_windows_sapi_capabilities()
    assert caps["browser_speech_api_supported"] is True
    if sys.platform == "win32":
        assert caps["sapi_tts_available"] is True
        assert len(caps["sapi_voices"]) >= 1

    ctrl = LocalVoiceController()
    dry = ctrl.speak("Hello Daksh, voice test ready.", dry_run=True)
    assert dry["status"] == "DRY_RUN"
    assert "Hello Daksh" in dry["spoken_text"]

    # Secret refusal check (synthesize non-secret token shape in code via concatenation)
    fake_secret = "gsk_" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
    with pytest.raises(PermissionError):
        ctrl.speak(f"My key is {fake_secret}", dry_run=True)

    # Real local Windows SAPI5 WAV synthesis check
    if sys.platform == "win32":
        wav_file = tmp_path / "milo_reply.wav"
        res = ctrl.speak("Namaste Daksh, MILO companion ready.", wav_output_path=wav_file)
        assert res["status"] == "SYNTHESIZED_WAV"
        assert wav_file.exists()
        raw = wav_file.read_bytes()
        assert raw[:4] == b"RIFF"
        assert len(raw) > 2000

    # Barge-in / stop interruption check
    class _FakeProc:
        def __init__(self) -> None:
            self.pid = 424242
            self.terminated = False

        def poll(self) -> Any:
            return None if not self.terminated else 0

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout: float = 1.5) -> int:
            return 0

    fake_proc = _FakeProc()
    with patch("core.control_room.voice.subprocess.Popen", return_value=fake_proc):
        started = ctrl.speak("Speaking response for interruption test.")
        assert started["status"] == "SPEAKING"
        stopped = ctrl.stop()
        assert stopped["status"] == "STOPPED"
        assert stopped["interrupted"] is True
        assert fake_proc.terminated is True


def test_voice_endpoints_and_graceful_provider_fallback(tmp_path: Path) -> None:
    app = create_app(workspace_root=tmp_path, session_token="q3-voice-token-123456")
    chat_svc = app.state.service.chat_service

    client = TestClient(app, base_url="http://127.0.0.1:8770")

    # Fail-closed unauthenticated voice access
    assert client.get("/api/voice/capabilities").status_code == 401
    assert client.post("/api/voice/speak", json={"text": "hello", "dry_run": True}).status_code == 401
    assert client.post("/api/voice/stop").status_code == 401

    boot = client.get("/?bootstrap=q3-voice-token-123456", follow_redirects=False)
    assert boot.status_code == 303
    csrf = client.get("/api/session").json()["csrf_token"]
    hdrs = {"X-MILO-Token": csrf}

    caps_res = client.get("/api/voice/capabilities", headers=hdrs)
    assert caps_res.status_code == 200
    assert caps_res.json()["browser_speech_api_supported"] is True
    assert caps_res.json()["cloud_stt_opt_in"] is False
    assert caps_res.json()["secret_check_enforced"] is True

    # Preferences persist informed opt-in for cloud STT
    assert client.get("/api/voice/preferences", headers=hdrs).json()["cloud_stt_opt_in"] is False
    pref_set = client.post("/api/voice/preferences", headers=hdrs, json={"cloud_stt_opt_in": True})
    assert pref_set.status_code == 200
    assert pref_set.json()["cloud_stt_opt_in"] is True

    # Backend secret check blocks /api/voice/speak with HTTP 403
    secret_payload = "gsk_" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
    blocked_spk = client.post("/api/voice/speak", headers=hdrs, json={"text": f"token {secret_payload}", "dry_run": True})
    assert blocked_spk.status_code == 403

    speak_res = client.post("/api/voice/speak", headers=hdrs, json={"text": "Hello **Daksh**", "dry_run": True})
    assert speak_res.status_code == 200
    assert speak_res.json()["status"] == "DRY_RUN"
    assert speak_res.json()["spoken_text"] == "Hello Daksh"

    stop_res = client.post("/api/voice/stop", headers=hdrs)
    assert stop_res.status_code == 200
    assert stop_res.json()["status"] == "STOPPED"

    # Graceful handling when free AI provider raises transient outage
    def _failing_provider(prompt: str, snapshot: dict) -> dict:
        raise RuntimeError("Upstream 503 temporary provider issue")

    chat_svc._ai_responder = _failing_provider
    r1 = client.post("/api/chat", headers=hdrs, json={"text": "explain focus planning today", "allow_ai": True})
    assert r1.status_code == 200
    msg1 = r1.json()["assistant_message"]
    assert msg1["mode"] == "ai_unavailable_graceful"
    assert "Traceback" not in msg1["content"]
    assert "$0.00" in msg1["content"]

    # Graceful handling when quota guard pauses external reasoning
    def _quota_provider(prompt: str, snapshot: dict) -> dict:
        raise QuotaExhaustedPauseError("5h free quota reached")

    chat_svc._ai_responder = _quota_provider
    r2 = client.post("/api/chat", headers=hdrs, json={"text": "brainstorm a tagline", "allow_ai": True})
    assert r2.status_code == 200
    msg2 = r2.json()["assistant_message"]
    assert msg2["mode"] == "quota_paused"
    assert msg2["metadata"]["quota_blocked"] is True
    assert "$0.00" in msg2["content"]


def test_background_supervisor_recovery_and_production_guard(tmp_path: Path) -> None:
    with pytest.raises(PermissionError):
        ensure_background_supervisor(Path(PRODUCTION_ROOT))

    health_path = tmp_path / "data" / "runner" / "health.json"
    health_path.parent.mkdir(parents=True, exist_ok=True)

    # Current PID should report already_running without launching a second process
    health_path.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    res_alive = ensure_background_supervisor(tmp_path)
    assert res_alive["status"] == "already_running"
    assert res_alive["recovered"] is False

    # Dead/stale PID should trigger recovery spawn
    health_path.write_text(json.dumps({"pid": 999999}), encoding="utf-8")

    class _DummyPopen:
        pid = 778899

    with patch("scripts.launch_milo_control_room.subprocess.Popen", return_value=_DummyPopen()) as mock_popen:
        res_rec = ensure_background_supervisor(tmp_path, poll_interval=10)
        assert res_rec["status"] == "started"
        assert res_rec["recovered"] is True
        assert res_rec["pid"] == 778899
        assert mock_popen.called


def test_companion_voice_ui_and_friendly_labels_playwright(tmp_path: Path) -> None:
    import socket
    import threading
    import time
    import uvicorn

    from core.self_dev.gate import FounderApprovalGate
    from core.self_dev.models import ProposalStatus, SelfDevProposal

    # Seed one pending proposal via domain gate so Approvals tab verifies friendly "Needs approval" state label
    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    gate.submit_proposal(
        SelfDevProposal(
            proposal_id="PROP-Q3-CHECK-01",
            title="Sample companion polish check",
            description="Synthetic pending proposal for UI label verification.",
            category="UI_POLISH",
            target_files=["docs/readme.md"],
            status=ProposalStatus.AWAITING_APPROVAL,
        )
    )

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    app = create_app(workspace_root=tmp_path, session_token="pw-q3-voice-token-123456")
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

        page_errors = []
        console_errors = []
        speak_calls = []

        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="chrome",
                headless=True,
                args=["--no-first-run", "--disable-extensions"],
            )
            page = browser.new_page(viewport={"width": 1366, "height": 860})
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )

            def _mock_speak_route(route) -> None:
                speak_calls.append(route.request.post_data_json)
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(
                        {
                            "status": "LOCAL_UNAVAILABLE_USE_BROWSER",
                            "spoken_text": "intercepted",
                            "secret_checked": True,
                            "browser_fallback_allowed": True,
                        }
                    ),
                )

            page.add_init_script(
                "window.__speechCalls = []; "
                "window.__srStarted = 0; "
                "if (window.speechSynthesis) { "
                "window.speechSynthesis.speak = (u) => { window.__speechCalls.push(u.text || ''); }; "
                "} "
                "window.SpeechRecognition = function() { "
                "this.start = () => { "
                "window.__srStarted += 1; "
                "if (this.onresult) this.onresult({ resultIndex: 0, results: [{ isFinal: true, 0: { transcript: 'add task Review deck tomorrow 10am' } }] }); "
                "if (this.onend) this.onend(); "
                "}; "
                "this.stop = () => {}; "
                "}; "
                "window.webkitSpeechRecognition = window.SpeechRecognition;"
            )
            page.route("**/api/voice/speak", _mock_speak_route)
            page.goto(
                f"http://127.0.0.1:{port}/?bootstrap=pw-q3-voice-token-123456",
                wait_until="networkidle",
            )
            page.wait_for_selector("#view-chat.active .composer-textarea", timeout=8000)

            assert page.locator(".voice-mic-btn").is_visible()
            assert page.locator('label.checkbox-label:has-text("Voice Replies")').is_visible()
            # Clean new-conversation screen without dev clutter
            assert page.locator("#view-chat .chat-welcome").is_visible()

            # Mic requires informed opt-in before invoking cloud SpeechRecognition, and lets user review dictation
            page.locator(".voice-mic-btn").click()
            page.wait_for_selector('#confirm-overlay:not(.hidden) #confirm-title:has-text("Browser Speech Recognition Consent")', timeout=4000)
            page.locator("#confirm-submit-btn").click()
            page.wait_for_timeout(300)
            assert page.evaluate("window.__srStarted") == 1
            ta = page.locator("#view-chat .composer-textarea")
            assert "Review deck" in ta.input_value()
            # Must NOT auto-submit dictated text
            assert page.locator("#view-chat .turn-founder").count() == 0

            # Clear dictation draft and test Hinglish greeting (0 tokens local) + Speak security route
            ta.fill("hello kase ho")
            ta.press("Enter")
            page.wait_for_selector('#view-chat .turn-founder:has-text("hello kase ho")', timeout=6000)
            page.wait_for_selector("#view-chat .turn-milo .voice-btn", timeout=6000)
            page.locator("#view-chat .turn-milo .voice-btn").last.click()
            page.wait_for_timeout(350)
            assert len(speak_calls) >= 1
            assert len(page.evaluate("window.__speechCalls")) >= 1

            # Verify navigation across My Day, Business, Activity (with Needs approval badge), and Advanced Settings
            page.locator('.nav-item[data-view="day"]').click()
            page.wait_for_selector('#view-day.active:has-text("My Day")', timeout=5000)
            page.locator('.nav-item[data-view="business"]').click()
            page.wait_for_selector('#view-business.active:has-text("Business")', timeout=5000)
            page.locator('.nav-item[data-view="activity"]').click()
            page.wait_for_selector('#view-activity.active .tag:has-text("Needs approval")', timeout=6000)
            page.locator('.nav-item[data-view="system"]').click()
            page.wait_for_selector('#view-system.active:has-text("Advanced Settings")', timeout=5000)

            browser.close()

        assert not page_errors, f"Page errors: {page_errors}"
        assert not console_errors, f"Console errors: {console_errors}"
    finally:
        srv.should_exit = True
        th.join(timeout=3)


def test_personal_routing_schedule_grounding_and_lane_separation(tmp_path: Path) -> None:
    from core.control_room.chat_service import MiloChatService
    from core.self_dev.gate import FounderApprovalGate
    from core.self_dev.models import ProposalStatus, SelfDevProposal

    # Seed legacy mixed dev/synthetic + personal chat history BEFORE initializing service
    hist_path = tmp_path / "data" / "control_room" / "chat_history.jsonl"
    hist_path.parent.mkdir(parents=True, exist_ok=True)
    hist_path.write_text(
        "\n".join(
            [
                json.dumps({"message_id": "M1", "role": "founder", "content": "select self-dev backlog", "mode": "user_input", "created_at": "2026-12-07T00:00:00Z"}),
                json.dumps({"message_id": "M2", "role": "milo", "content": "**Self-Development Backlog Selection**", "mode": "deterministic_self_dev_backlog", "created_at": "2026-12-07T00:00:01Z"}),
                json.dumps({"message_id": "M3", "role": "founder", "content": "hello", "mode": "user_input", "created_at": "2026-12-07T01:00:00Z"}),
                json.dumps({"message_id": "M4", "role": "milo", "content": "Hello Daksh!", "mode": "deterministic_greeting", "created_at": "2026-12-07T01:00:01Z"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # Seed one pending engineering proposal that previously hijacked "Mere pending tasks batao"
    FounderApprovalGate(workspace_root=str(tmp_path)).submit_proposal(
        SelfDevProposal(
            proposal_id="PROP-ENG-HIJACK-01",
            title="Internal engineering patch",
            description="Should never hijack personal tasks",
            category="REFACTOR",
            target_files=["core/example.py"],
            status=ProposalStatus.AWAITING_APPROVAL,
        )
    )

    ai_prompts = []

    def _mock_ai(prompt: str, snapshot: dict) -> dict:
        ai_prompts.append((prompt, snapshot.get("personal_records_summary", ""), snapshot.get("bounded_history", "")))
        return {"reply": "Grounded planning note ready.", "tokens_used": 30, "provider": "groq", "model": "openai/gpt-oss-120b"}

    app = create_app(workspace_root=tmp_path, session_token="overhaul-token-123456")
    svc_chat: MiloChatService = app.state.service.chat_service
    svc_chat._ai_responder = _mock_ai

    # Verify historical lines untouched on disk, while dev/synthetic is cleanly separated from active personal thread
    raw_lines = [l for l in hist_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(raw_lines) == 4
    threads_all = svc_chat.list_threads()["threads"]
    assert any(t["lane"] == "dev_synthetic" for t in threads_all)
    assert svc_chat.list_messages(lane="personal", thread_id=svc_chat.list_threads()["active_thread_id"]) == []

    # 1. Ordinary greetings stay 0-token local even when allow_ai=True
    g = svc_chat.handle_user_message("hello", allow_ai=True)
    assert g["assistant_message"]["mode"] == "deterministic_greeting"
    assert g["assistant_message"]["tokens_used"] == 0
    assert len(ai_prompts) == 0

    # 2. "Mere pending tasks batao" MUST answer from personal records (not engineering PROP-ENG-HIJACK-01!)
    pt_empty = svc_chat.handle_user_message("Mere pending tasks batao", allow_ai=True)
    assert pt_empty["assistant_message"]["mode"] == "deterministic_personal_tasks_list"
    assert "0 active personal tasks" in pt_empty["assistant_message"]["content"]
    assert "PROP-ENG-HIJACK-01" not in pt_empty["assistant_message"]["content"]

    # 3. "Aaj mera kya schedule hai?" MUST answer from stored records (not LLM hallucination!)
    sch_empty = svc_chat.handle_user_message("Aaj mera kya schedule hai?", allow_ai=True)
    assert sch_empty["assistant_message"]["mode"] == "deterministic_daily_schedule"
    assert "0 active tasks" in sch_empty["assistant_message"]["content"]
    assert len(ai_prompts) == 0

    # 4. Add real task + reminder, verify grounded retrieval + My Day payload + AI grounding snapshot
    svc_chat.handle_user_message("add task Call Horizon vendor tomorrow at 11am", allow_ai=False)
    pt_real = svc_chat.handle_user_message("Mere pending tasks batao", allow_ai=True)
    assert "Call Horizon vendor" in pt_real["assistant_message"]["content"]
    sch_real = svc_chat.handle_user_message("Aaj mera kya schedule hai?", allow_ai=True)
    assert sch_real["assistant_message"]["mode"] == "deterministic_daily_schedule"
    assert "Call Horizon vendor" in sch_real["assistant_message"]["content"]

    day_data = svc_chat.get_my_day_overview()
    assert day_data["counts"]["tasks"] == 1
    assert day_data["tasks"][0]["title"] == "Call Horizon vendor"

    # Genuine AI question receives personal_records_summary AND no dev_synthetic leakage in bounded_history
    svc_chat.handle_user_message("explain how to stay focused while balancing calls", allow_ai=True)
    assert len(ai_prompts) == 1
    assert "Call Horizon vendor" in ai_prompts[0][1]
    assert "Self-Development Backlog" not in ai_prompts[0][2]

