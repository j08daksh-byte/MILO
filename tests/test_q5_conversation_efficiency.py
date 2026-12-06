from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.chat_service import MiloChatService
from core.control_room.service import ControlRoomService


def _build_test_chat(tmp_path: Path, ai_calls: list[dict]) -> MiloChatService:
    def _fake_ai(prompt: str, snapshot: dict) -> dict:
        ai_calls.append({"prompt": prompt, "snapshot": snapshot})
        return {
            "reply": "Deterministic test AI reply.",
            "raw_reply": json.dumps({"response_type": "chat_reply", "reply": "Deterministic test AI reply."}),
            "tokens_used": 10,
            "provider": "mock",
            "model": "mock-low",
        }

    return MiloChatService(
        workspace_root=tmp_path,
        state_provider=lambda: {
            "runner_health": {"state": "IDLE", "pid": 1234, "working_set_mb": 42.0},
            "runner_control": {"paused": False, "stopped_by_founder": False},
            "milestones_by_state": {"COMPLETED": 1, "AWAITING_APPROVAL": 0},
            "pending_proposals": [],
            "pending_subtask_gates": [],
            "economy_mode": "NORMAL",
            "unresolved_notifications": 0,
            "recent_activity": [],
        },
        summary_provider=lambda ms_id: {"milestone_id": ms_id or "none", "milestone_state": "COMPLETED"},
        goal_submitter=lambda text, key, confirmed: {"milestone": {"milestone_id": "MS-TEST", "subtasks": [], "state": "QUEUED"}},
        ai_responder=_fake_ai,
    )


def test_q5_deterministic_greetings_and_provider_queries_avoid_ai_calls(tmp_path: Path) -> None:
    ai_calls: list[dict] = []
    chat = _build_test_chat(tmp_path, ai_calls)

    for q in ("Hi MILO!", "Thanks!", "Who are you?", "Check quota status"):
        res = chat.handle_user_message(q, allow_ai=True)
        msg = res["assistant_message"]
        assert msg["tokens_used"] == 0, f"Expected 0 tokens for '{q}', got {msg}"
    assert ai_calls == []


def test_q5_preserves_arbitrary_questions_nl_routing_and_bounded_history(tmp_path: Path) -> None:
    ai_calls: list[dict] = []
    chat = _build_test_chat(tmp_path, ai_calls)

    # Seed two turns then ask an arbitrary open-ended question with allow_ai=True
    chat.handle_user_message("Hi MILO", allow_ai=True)
    chat.handle_user_message("Explain why exponential backoff prevents retry storms", allow_ai=True)
    assert len(ai_calls) == 1
    assert "Hi MILO" in (ai_calls[0]["snapshot"].get("bounded_history") or "")

    # Natural language discovery still executes deterministically without invoking AI
    ai_calls.clear()
    disc = chat.handle_user_message("Find files in core about ContextCompactor", allow_ai=True)
    assert disc["assistant_message"]["tokens_used"] == 0
    assert len(ai_calls) == 0


def test_q5_offline_prompt_serialization_bytes_and_privacy_isolation() -> None:
    snapshot = {
        "runner_health": {"state": "IDLE"},
        "economy_mode": "NORMAL",
        "pending_proposals": [{"proposal_id": "PROP-SECRET-INTERNAL-1"}],
        "bounded_history": "U: Check previous task\nM: Completed cleanly in isolated workspace.",
    }

    # 1. Simple arbitrary Q&A (internal route): schema omitted, bytes & tokens reduced cleanly
    qa_pkg = ControlRoomService.build_compact_chat_prompt(
        prompt="Explain how Raft consensus elects leaders clearly in 3 bullets.",
        snapshot=snapshot,
        provider="antigravity",
        model_id="gemini-4-hydrogen-medium",
        classification_value="INTERNAL_WORKSPACE",
    )
    assert qa_pkg["tool_schema_attached"] is False
    assert qa_pkg["bytes_saved"] > 700
    assert qa_pkg["serialized_bytes"] < qa_pkg["legacy_serialized_bytes"]
    assert qa_pkg["estimated_input_tokens"] < qa_pkg["legacy_estimated_input_tokens"]
    assert "CLI harness total" in qa_pkg["usage_accounting_note"]

    # 2. Operator intent hint attaches compact schema preserving tool intent capability
    tool_pkg = ControlRoomService.build_compact_chat_prompt(
        prompt="Inspect core/control_room files and write a markdown briefing report",
        snapshot=snapshot,
        provider="antigravity",
        model_id="gemini-4-hydrogen-medium",
        classification_value="INTERNAL_WORKSPACE",
    )
    assert tool_pkg["tool_schema_attached"] is True
    assert tool_pkg["serialized_bytes"] < tool_pkg["legacy_serialized_bytes"]

    # 3. Public synthetic route never leaks internal state or history
    pub_pkg = ControlRoomService.build_compact_chat_prompt(
        prompt="Explain Python decorators with a small example.",
        snapshot=snapshot,
        provider="gemini_api",
        model_id="gemini-2.5-flash",
        classification_value="PUBLIC_SYNTHETIC",
    )
    assert pub_pkg["is_public_synthetic"] is True
    assert "PROP-SECRET-INTERNAL-1" not in pub_pkg["serialized_prompt"]
    assert "Completed cleanly in isolated workspace" not in pub_pkg["serialized_prompt"]
