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
                    body=json.dumps({"status": "DRY_RUN", "spoken_text": "intercepted"}),
                )

            page.add_init_script(
                "window.__speechCalls = []; "
                "if (window.speechSynthesis) { "
                "const origSpeak = window.speechSynthesis.speak.bind(window.speechSynthesis); "
                "window.speechSynthesis.speak = (u) => { window.__speechCalls.push(u.text || ''); }; "
                "}"
            )
            page.route("**/api/voice/speak", _mock_speak_route)
            page.goto(
                f"http://127.0.0.1:{port}/?bootstrap=pw-q3-voice-token-123456",
                wait_until="networkidle",
            )
            page.wait_for_selector("#view-chat.active .composer-textarea", timeout=8000)

            assert page.locator(".voice-mic-btn").is_visible()
            assert page.locator('label.checkbox-label:has-text("Voice Replies")').is_visible()

            ai_chk = page.locator('.composer-footer input[type="checkbox"]').first
            if ai_chk.is_checked():
                ai_chk.uncheck()

            ta = page.locator("#view-chat .composer-textarea")
            ta.fill("hello kase ho")
            ta.press("Enter")
            page.wait_for_selector('#view-chat .turn-founder:has-text("hello kase ho")', timeout=6000)
            page.wait_for_selector("#view-chat .turn-milo .voice-btn", timeout=6000)
            page.locator("#view-chat .turn-milo .voice-btn").last.click()
            page.wait_for_timeout(400)
            synth_calls = page.evaluate("window.__speechCalls")
            assert len(speak_calls) >= 1 or len(synth_calls) >= 1

            # Verify Approvals tab shows human-friendly label instead of raw enum
            page.locator('.nav-item:has-text("Approvals")').click()
            page.wait_for_selector('#view-approvals.active .tag:has-text("Needs approval")', timeout=6000)

            browser.close()

        assert not page_errors, f"Page errors: {page_errors}"
        assert not console_errors, f"Console errors: {console_errors}"
    finally:
        srv.should_exit = True
        th.join(timeout=3)

