from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.chat_service import MiloChatService
from core.control_room.server import create_app


def test_hinglish_greeting_reminders_followup_and_mocked_ai(tmp_path: Path) -> None:
    ai_calls = []

    def _mock_ai(prompt: str, snapshot: dict) -> dict:
        ai_calls.append((prompt, snapshot.get("bounded_history", "")))
        return {
            "reply": "Bilkul Daksh — Solar option A zyada fast ROI dega.",
            "tokens_used": 42,
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
        }

    chat = MiloChatService(
        tmp_path,
        state_provider=lambda: {"pending_proposals": [], "runner_health": {"state": "IDLE"}, "runner_control": {}},
        summary_provider=lambda _=None: {"milestone_id": "M1", "milestone_state": "COMPLETED", "decision_required": "None"},
        goal_submitter=lambda *a, **k: {},
        ai_responder=_mock_ai,
    )

    # 1. Hinglish greeting works warmly at 0 tokens
    g = chat.handle_user_message("hello kase ho")
    assert g["assistant_message"]["mode"] == "deterministic_greeting"
    assert g["assistant_message"]["tokens_used"] == 0
    assert "theek" in g["assistant_message"]["content"].lower()

    # 2. Natural-language reminders (Hinglish & English) + listing
    r1 = chat.handle_user_message("yaad dilana call Horizon supplier")
    assert r1["assistant_message"]["mode"] == "deterministic_reminder_created"
    r2 = chat.handle_user_message("remind me to review solar proposal")
    assert r2["assistant_message"]["mode"] == "deterministic_reminder_created"

    rl = chat.handle_user_message("show my reminders")
    assert rl["assistant_message"]["mode"] == "deterministic_reminders_list"
    assert rl["assistant_message"]["metadata"]["count"] == 2

    # 3. Contextual follow-up references previous reminder turn
    fu = chat.handle_user_message("aur batao")
    assert fu["assistant_message"]["mode"] == "deterministic_contextual_followup"
    assert "2 active reminder" in fu["assistant_message"]["content"]

    # 4. Open-ended AI reasoning with allow_ai=True passes bounded history cleanly
    ai_res = chat.handle_user_message("compare solar option A vs B for us", allow_ai=True)
    assert ai_res["assistant_message"]["mode"] == "ai_read_only"
    assert ai_res["assistant_message"]["tokens_used"] == 42
    assert len(ai_calls) == 1


def test_chat_first_ui_and_one_click_bootstrap_session(tmp_path: Path) -> None:
    app = create_app(workspace_root=tmp_path, session_token="test-companion-token-123456")
    client = TestClient(app, base_url="http://127.0.0.1:8770")

    # 1. Unauthenticated API access fails closed
    assert client.get("/api/portal/state").status_code == 401

    # 2. Chat-first HTML landing (view-chat active, zero inline script)
    html = client.get("/").text
    assert '<section id="view-chat" class="view-pane active"></section>' in html
    assert "<script>" not in html

    # 3. One-click bootstrap sets HttpOnly cookie and unlocks /api/session + /api/chat without manual token copying
    boot = client.get("/?bootstrap=test-companion-token-123456", follow_redirects=False)
    assert boot.status_code == 303
    assert "milo_cr_session=" in boot.headers.get("set-cookie", "")

    sess = client.get("/api/session")
    assert sess.status_code == 200
    csrf_tok = sess.json()["csrf_token"]

    chat_resp = client.post(
        "/api/chat",
        headers={"X-MILO-Token": csrf_tok},
        json={"text": "hello kase ho", "confirm_goal_submit": False, "allow_ai": False},
    )
    assert chat_resp.status_code == 200
    am = chat_resp.json()["assistant_message"]
    assert am["mode"] == "deterministic_greeting"
    assert "theek" in am["content"].lower()
