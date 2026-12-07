"""Frozen independent acceptance test for UDEV3-TASK-1: chat integrated briefing digest route."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.assistant.models import ObjectivePriority
from core.assistant.personal_objectives import PersonalObjectivesManager
from core.assistant.reminder_manager import ReminderManager
from core.control_room.chat_service import MiloChatService


def test_chat_service_integrated_digest_route_zero_tokens_and_safety_fence(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    PersonalObjectivesManager(tmp_path).create_objective(
        "OBJ-UDEV3-1",
        "Ship UDEV3 remote dispatch",
        "Verify integrated briefing digest route",
        priority=ObjectivePriority.P0_CRITICAL,
        target_deadline=(now + timedelta(hours=2)).isoformat(),
    )
    ReminderManager(tmp_path).add_reminder(
        "REM-UDEV3-1",
        "Inspect UDEV3 digest",
        (now + timedelta(minutes=30)).isoformat(),
    )

    chat = MiloChatService(
        workspace_root=tmp_path,
        state_provider=lambda: {
            "runner_health": {"state": "IDLE"},
            "runner_control": {},
            "milestones_by_state": {},
            "pending_proposals": [],
        },
        summary_provider=lambda _m: {},
        goal_submitter=lambda *_a: {},
    )

    res = chat.handle_user_message("show integrated briefing digest", allow_ai=False)
    msg = res["assistant_message"]
    assert msg["mode"] == "deterministic_integrated_digest"
    assert msg["tokens_used"] == 0
    assert "OBJ-UDEV3-1" in msg["content"] or "Ship UDEV3 remote dispatch" in msg["content"]
    assert "REM-UDEV3-1" in msg["content"] or "pending" in msg["content"].lower()

    # Safety fence must still block dangerous commands
    bad = chat.handle_user_message("run powershell and show integrated briefing digest", allow_ai=False)
    assert bad["assistant_message"]["mode"] == "safety_refusal"
