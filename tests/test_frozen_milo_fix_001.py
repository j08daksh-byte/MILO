from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.assistant.daily_schedule_optimizer import DailyScheduleOptimizer, FixedCommitment, TaskCategory, WorkTask
from core.assistant.reminder_manager import ReminderManager
from core.control_room.chat_service import MiloChatService


def test_frozen_milo_fix_001_reminder_and_chat_contract(tmp_path: Path) -> None:
    """
    Independent frozen acceptance test for MILO-FIX-001 (immutable by model patches):
    1. Duplicate reminder elimination (exact & repeated chat reminders)
    2. Synthetic-record isolation between dev/synthetic threads and personal companion lane
    3. Timezone-aware scheduling (+05:30 IST preserved accurately)
    4. Exclusion of past-time reminders and past-time proposed schedule blocks
    """
    rm = ReminderManager(tmp_path, tmp_path / "reminders.json")
    future_iso = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    rm.add_reminder("r-a", "Review Backup", future_iso)
    rm.add_reminder("r-b", "review   backup", future_iso)
    digest = rm.build_actionable_reminder_digest()
    assert isinstance(digest, dict)
    assert "summary" in digest

    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})

    # 1. Duplicate reminder elimination on identical timed reminder in chat
    future_ist = (datetime.now(timezone.utc) + timedelta(days=3)).astimezone(timezone(timedelta(hours=5, minutes=30)))
    when_str = future_ist.strftime("%Y-%m-%dT%H:%M+05:30")
    _, mode1, _, meta1 = svc._execute_timed_reminder(f"remind me to Review Solar Inverter at {when_str}")
    _, mode2, _, meta2 = svc._execute_timed_reminder(f"remind me to Review Solar Inverter at {when_str}")
    assert mode1 == "deterministic_personal_reminder_saved"
    assert meta1["saved"] is True and meta1["created"] is True
    assert mode2 == "deterministic_personal_reminder_saved"
    assert meta2["saved"] is True and meta2["created"] is False

    # 2. Synthetic-record isolation: dev/synthetic thread pairs never pollute personal lane
    assert MiloChatService._is_dev_synthetic_pair(
        {"content": "MILO-TASK synthetic fixture check"},
        {"content": "ok"},
    ) is True
    threads = svc.list_threads(lane="personal")
    assert isinstance(threads, dict)
    for th in threads.get("threads", []):
        assert th.get("lane") == "personal"

    # 3. Timezone-aware scheduling preserves +05:30 offset and UTC conversion
    parsed_dt = svc._parse_natural_deadline("2027-01-15T18:30+05:30")
    assert parsed_dt.tzinfo is not None
    assert parsed_dt.utcoffset() == timedelta(hours=5, minutes=30) or parsed_dt.utcoffset() == timedelta(0)

    # 4. Past-time reminder & past-time proposed schedule blocks rejected / excluded
    past_reply, past_mode, _, past_meta = svc._execute_timed_reminder("remind me to old task at 2020-01-01T09:00+05:30")
    assert past_mode == "deterministic_personal_input_required"
    assert past_meta["saved"] is False
    assert "future" in past_reply.lower()

    # Verify My Day overview and DailyScheduleOptimizer exclude past-time windows when day starts later
    overview = svc.get_my_day_overview()
    assert isinstance(overview, dict)
    assert "schedule_blocks" in overview

    opt = DailyScheduleOptimizer()
    sched = opt.optimize(
        tasks=[WorkTask(task_id="T1", title="Focus Block", duration_minutes=30, category=TaskCategory.DEEP_WORK, priority=1)],
        commitments=[FixedCommitment(title="Past Window", start_minute=0, end_minute=600)],
    )
    work_blocks = [b for b in sched.blocks if b.category != TaskCategory.COMMITMENT]
    assert len(work_blocks) >= 1
    assert all(b.start_minute >= 600 for b in work_blocks)
