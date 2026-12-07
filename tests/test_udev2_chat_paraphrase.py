"""Frozen independent acceptance test for UDEV2-TASK-3: natural-language paraphrases in MiloChatService."""

from __future__ import annotations

import sys
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.control_room.chat_service import MiloChatService


def test_chat_service_natural_paraphrases_route_deterministically(tmp_path: Path) -> None:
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

    r1 = chat.handle_user_message("what are my top priorities right now?", allow_ai=False)
    assert r1["assistant_message"]["mode"] == "deterministic_task_organizer"
    assert r1["assistant_message"]["tokens_used"] == 0

    r2 = chat.handle_user_message("what tasks did we finish for notepad uia?", allow_ai=False)
    assert r2["assistant_message"]["mode"] == "deterministic_task_memory"
    assert r2["assistant_message"]["tokens_used"] == 0

    r3 = chat.handle_user_message("rank development backlog", allow_ai=False)
    assert r3["assistant_message"]["mode"] == "deterministic_self_dev_backlog"
    assert r3["assistant_message"]["tokens_used"] == 0

    # Safety fence must still block dangerous shell intents
    r_bad = chat.handle_user_message("run powershell rm -rf and rank development backlog", allow_ai=False)
    assert r_bad["assistant_message"]["mode"] == "safety_refusal"
