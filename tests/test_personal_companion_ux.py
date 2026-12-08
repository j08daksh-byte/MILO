from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from datetime import datetime, timedelta
from core.control_room.chat_service import MiloChatService, _parse_reminder_deadline
from core.control_room.server import create_app


def test_timed_reminder_parsing_and_unscheduled_default() -> None:
    anchor = datetime(2026, 12, 8, 10, 0, 0).astimezone()
    t1, due1, exp1 = _parse_reminder_deadline("tomorrow at 9am to check Solar Portal", now_local=anchor)
    assert exp1 is True
    assert t1 == "check Solar Portal"
    assert due1.startswith("2026-12-09T09:00:00")

    t2, due2, exp2 = _parse_reminder_deadline("in 2 hours call supplier", now_local=anchor)
    assert exp2 is True
    assert t2 == "call supplier"
    assert due2.startswith("2026-12-08T12:00:00")

    t3, due3, exp3 = _parse_reminder_deadline("2 ghante baad check invoice", now_local=anchor)
    assert exp3 is True
    assert t3 == "check invoice"
    assert due3.startswith("2026-12-08T12:00:00")

    t4, due4, exp4 = _parse_reminder_deadline("review deck", now_local=anchor)
    assert exp4 is False
    assert datetime.fromisoformat(due4) > anchor + timedelta(hours=23)


def test_hinglish_greeting_reminders_memory_business_and_ai_routing(tmp_path: Path) -> None:
    ai_calls = []

    def _mock_ai(prompt: str, snapshot: dict) -> dict:
        ai_calls.append((prompt, snapshot.get("bounded_history", "")))
        return {
            "reply": "Bilkul Daksh — main theek hoon! Aap bataiye kya plan hai?",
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

    # 1. With allow_ai=False, Hinglish greeting works warmly at 0 tokens
    g = chat.handle_user_message("hello kase ho", allow_ai=False)
    assert g["assistant_message"]["mode"] == "deterministic_greeting"
    assert g["assistant_message"]["tokens_used"] == 0
    assert "theek" in g["assistant_message"]["content"].lower()
    assert len(ai_calls) == 0

    # 2. Even with allow_ai=True, ordinary greetings stay local at 0 model calls; genuine reasoning calls AI
    g_local = chat.handle_user_message("hello kase ho", allow_ai=True)
    assert g_local["assistant_message"]["mode"] == "deterministic_greeting"
    assert g_local["assistant_message"]["tokens_used"] == 0
    assert len(ai_calls) == 0

    g_ai = chat.handle_user_message("explain why keeping infra at $0 first helps a solo founder", allow_ai=True)
    assert g_ai["assistant_message"]["mode"] == "ai_read_only"
    assert g_ai["assistant_message"]["tokens_used"] == 42
    assert len(ai_calls) == 1

    # 3. Natural-language timed reminders (Hinglish & English) + listing
    r1 = chat.handle_user_message("yaad dilana in 2 hours call Horizon supplier")
    assert r1["assistant_message"]["mode"] == "deterministic_reminder_created"
    assert r1["assistant_message"]["metadata"]["explicit_deadline_parsed"] is True
    r2 = chat.handle_user_message("remind me tomorrow at 9am to review solar proposal")
    assert r2["assistant_message"]["mode"] == "deterministic_reminder_created"
    assert r2["assistant_message"]["metadata"]["explicit_deadline_parsed"] is True

    rl = chat.handle_user_message("show my reminders")
    assert rl["assistant_message"]["mode"] == "deterministic_reminders_list"
    assert rl["assistant_message"]["metadata"]["count"] == 2

    # 4. Contextual follow-up when allow_ai=False references previous reminder turn
    fu = chat.handle_user_message("aur batao", allow_ai=False)
    assert fu["assistant_message"]["mode"] == "deterministic_contextual_followup"
    assert "2 active reminder" in fu["assistant_message"]["content"]

    # 5. Conversational memory save & recall + business preview confirmation card
    ms = chat.handle_user_message("remember that Free-First baseline is $0.00")
    assert ms["assistant_message"]["mode"] == "deterministic_memory_saved"
    mr = chat.handle_user_message("what do you remember about Free-First")
    assert mr["assistant_message"]["mode"] == "deterministic_memory_recall"
    assert "Free-First" in mr["assistant_message"]["content"]

    bp = chat.handle_user_message("prepare business plan for client: Synthetic Apex Solar")
    assert bp["assistant_message"]["mode"] == "deterministic_business_confirmation"
    assert bp["assistant_message"]["metadata"]["requires_confirmation"] is True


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
