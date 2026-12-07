from __future__ import annotations

import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.chat_service import MiloChatService
from core.self_dev.backlog_selector import SelfDevBacklogSelector


def test_q10_self_dev_backlog_selection_uses_real_artifacts_without_dispatch() -> None:
    selector = SelfDevBacklogSelector(DEV_ROOT)
    res = selector.select_backlog(max_ready_tasks=2)

    assert res["status"] == "SELECTED"
    assert res["ai_calls_used"] == 0
    assert res["dispatched"] is False
    assert res["promoted"] is False

    completed_ids = {item["id"]: item for item in res["completed_or_staged"]}
    assert "Q2-TASK-1-REMINDER-DIGEST" in completed_ids
    assert completed_ids["Q2-TASK-1-REMINDER-DIGEST"]["status"] == "STAGED_VERIFIED_AWAITING_FOUNDER_PROMOTION"
    assert "Q6-BROWSER-CAPABILITY" in completed_ids
    assert "Q8-PERSONAL-TASK-ORGANIZER" in completed_ids
    assert "Q9-PERSISTENT-TASK-MEMORY" in completed_ids

    blocked_ids = {item["id"] for item in res["blocked_items"]}
    assert "GROQ_QUOTA_HOLD" in blocked_ids
    assert "CODEX_USAGE_HOLD" in blocked_ids

    ready = res["ready_task_definitions"]
    assert len(ready) == 2
    for task in ready:
        assert task["dispatch_status"] == "READY_NOT_DISPATCHED"
        assert task["ai_calls_required_for_selection"] == 0
        assert task["allowed_target_files"]
        assert task["acceptance_criteria"]
        assert task["stage_mechanism"]["pipeline"] == "IsolatedPatchPipeline"
        assert task["stage_mechanism"]["stage_only"] is True
        assert task["stage_mechanism"]["no_promotion"] is True
        assert task["task_id"] not in completed_ids
        assert task["task_id"] not in blocked_ids

    assert ready[0]["task_id"] == "Q2-TASK-2-DAILY-PRIORITY-BRIEFING"
    assert ready[1]["task_id"] == "PILOT-RECOVERY-DEDUP"

    chat = MiloChatService(
        workspace_root=DEV_ROOT,
        state_provider=lambda: {"runner_health": {"state": "IDLE"}, "runner_control": {}, "milestones_by_state": {}, "pending_proposals": []},
        summary_provider=lambda _m: {},
        goal_submitter=lambda *_a: {},
    )
    chat_res = chat.handle_user_message("select self-dev backlog", allow_ai=False)
    assert chat_res["assistant_message"]["mode"] == "deterministic_self_dev_backlog"
    assert chat_res["assistant_message"]["tokens_used"] == 0
    assert "Q2-TASK-2-DAILY-PRIORITY-BRIEFING" in chat_res["assistant_message"]["content"]
    assert "PILOT-RECOVERY-DEDUP" in chat_res["assistant_message"]["content"]
