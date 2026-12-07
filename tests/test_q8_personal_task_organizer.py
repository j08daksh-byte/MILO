from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.assistant.models import ObjectivePriority, ObjectiveStatus
from core.assistant.personal_objectives import PersonalObjectivesManager
from core.control_room.chat_service import MiloChatService


def test_q8_personal_task_organizer_prioritize_edit_revert_restart_and_missing_data(tmp_path: Path) -> None:
    mgr = PersonalObjectivesManager(tmp_path)
    # Missing / empty store distinguished explicitly
    empty_plan = mgr.get_prioritized_plan()
    assert empty_plan["store_exists"] is False
    assert empty_plan["data_present"] is False
    assert "empty" in empty_plan["missing_data_notice"].lower()

    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    mgr.create_objective(
        "TASK-LOW",
        "Clean scratch folder",
        "Low priority item without deadline",
        priority=ObjectivePriority.P2_MEDIUM,
        target_deadline=None,
    )
    mgr.create_objective(
        "TASK-URGENT",
        "Verify Q8 backup",
        "Urgent item with imminent deadline",
        priority=ObjectivePriority.P0_CRITICAL,
        target_deadline=(now + timedelta(hours=3)).isoformat(),
    )

    plan1 = mgr.get_prioritized_plan()
    assert plan1["store_exists"] is True
    assert plan1["active_count"] == 2
    assert plan1["prioritized"][0]["objective_id"] == "TASK-URGENT"
    assert plan1["missing_deadline_ids"] == ["TASK-LOW"]
    assert "missing target_deadline" in plan1["missing_data_notice"]

    # Validated reversible edit + restart persistence check
    mgr.update_objective("TASK-LOW", title="Clean scratch folder (Revised)", priority=ObjectivePriority.P1_HIGH)
    mgr_restarted = PersonalObjectivesManager(tmp_path)
    assert mgr_restarted.get_objective("TASK-LOW").title == "Clean scratch folder (Revised)"
    assert mgr_restarted.get_objective("TASK-LOW").priority == ObjectivePriority.P1_HIGH

    reverted = mgr_restarted.revert_last_edit("TASK-LOW")
    assert reverted.title == "Clean scratch folder"
    assert reverted.priority == ObjectivePriority.P2_MEDIUM

    # Deterministic chat organizer (0 model tokens)
    chat = MiloChatService(
        workspace_root=tmp_path,
        state_provider=lambda: {"runner_health": {"state": "IDLE"}, "runner_control": {}, "milestones_by_state": {}, "pending_proposals": []},
        summary_provider=lambda _m: {},
        goal_submitter=lambda *_a: {},
    )
    add_res = chat.handle_user_message("add personal task Review Q8 budget", allow_ai=False)
    assert add_res["assistant_message"]["tokens_used"] == 0
    list_res = chat.handle_user_message("prioritize my personal tasks", allow_ai=False)
    assert "TASK-URGENT" in list_res["assistant_message"]["content"]
    assert list_res["assistant_message"]["tokens_used"] == 0
