from __future__ import annotations

import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.context.task_memory import PersistentTaskMemory
from core.control_room.chat_service import MiloChatService
from core.task_store import TaskState, TaskStore


def test_q9_persistent_task_memory_sync_restart_observations_and_no_match(tmp_path: Path) -> None:
    store = TaskStore(storage_dir=str(tmp_path / "data" / "tasks"))
    store.create_task("OP-REMINDER-1", "Generate daily reminder digest sk-secret1234567890abcdef")
    store.update_task_state("OP-REMINDER-1", TaskState.RUNNING)
    store.update_task_state("OP-REMINDER-1", TaskState.COMPLETED, result={"summary": "Digest passed"})

    store.create_task("OP-BRIEF-2", "Build daily executive priority briefing")
    store.update_task_state("OP-BRIEF-2", TaskState.RUNNING)
    store.update_task_state("OP-BRIEF-2", TaskState.COMPLETED, result={"summary": "Briefing saved"})

    mem1 = PersistentTaskMemory(tmp_path)
    sync_res = mem1.sync_task_records()
    # OP-REMINDER-1 prompt sanitized at TaskStore creation; both records safely indexed without raw secrets
    assert sync_res["indexed_records"] == 2

    # Simulate restart by constructing fresh PersistentTaskMemory reading SQLite DB
    mem2 = PersistentTaskMemory(tmp_path)
    ans = mem2.answer_task_history_query("executive priority briefing")
    assert ans["status"] == "MATCHED"
    assert ans["match_count"] >= 1
    obs = ans["observations"][0]
    assert obs["task_id"] == "OP-BRIEF-2"
    assert obs["source"] == "task_store"
    assert obs["outcome"] == "COMPLETED"
    assert isinstance(ans["suggestions"], list) and len(ans["suggestions"]) >= 1
    assert "sk-secret1234567890abcdef" not in str(ans)

    no_hit = mem2.answer_task_history_query("quantum_flux_nonexistent_token_xyz")
    assert no_hit["status"] == "NO_MATCH"
    assert no_hit["match_count"] == 0

    chat = MiloChatService(
        workspace_root=tmp_path,
        state_provider=lambda: {"runner_health": {"state": "IDLE"}, "runner_control": {}, "milestones_by_state": {}, "pending_proposals": []},
        summary_provider=lambda _m: {},
        goal_submitter=lambda *_a: {},
    )
    c_res = chat.handle_user_message("recall task memory executive priority", allow_ai=False)
    assert c_res["assistant_message"]["mode"] == "deterministic_task_memory"
    assert c_res["assistant_message"]["tokens_used"] == 0
    assert "Observations:" in c_res["assistant_message"]["content"]
    assert "Suggestions (read-only):" in c_res["assistant_message"]["content"]
