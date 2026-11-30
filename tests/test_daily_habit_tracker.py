from datetime import date
import json
import pytest

from daily_habit_tracker import (
    DailyHabitTracker,
    FocusBlock,
    Habit,
    HabitTrackerError,
    StreakSummary,
)


def make_tracker(tmp_path, today=date(2026, 11, 27)):
    return DailyHabitTracker(
        tmp_path / "habits.json",
        today_provider=lambda: today,
    )


def test_register_and_archive_habits(tmp_path):
    tracker = make_tracker(tmp_path)
    h1 = tracker.register_habit("meditation", target_per_week=5, category="mindfulness")
    h2 = tracker.register_habit("deep_work", target_per_week=6, category="craft")

    assert isinstance(h1, Habit)
    assert h1.created_at == "2026-11-27"
    assert h1.active is True
    assert len(tracker.list_habits()) == 2

    archived = tracker.archive_habit("meditation")
    assert archived.active is False
    assert [h.name for h in tracker.list_habits(active_only=True)] == ["deep_work"]

    with pytest.raises(HabitTrackerError):
        tracker.register_habit("deep_work")

    with pytest.raises(HabitTrackerError):
        tracker.register_habit("", target_per_week=3)

    with pytest.raises(HabitTrackerError):
        tracker.register_habit("reading", target_per_week=8)

    with pytest.raises(HabitTrackerError):
        tracker.archive_habit("nonexistent")


def test_checkin_validation_and_idempotency(tmp_path):
    tracker = make_tracker(tmp_path)

    with pytest.raises(HabitTrackerError):
        tracker.check_in("unregistered")

    summary = tracker.check_in("journal", auto_register=True)
    assert isinstance(summary, StreakSummary)
    assert summary.total_checkins == 1
    assert summary.current_streak == 1
    assert summary.completed_today is True

    # Idempotent check-in for the same day
    summary_repeat = tracker.check_in("journal", "2026-11-27")
    assert summary_repeat.total_checkins == 1

    tracker.archive_habit("journal")
    with pytest.raises(HabitTrackerError):
        tracker.check_in("journal")


def test_streak_calculations_current_yesterday_and_longest(tmp_path):
    tracker = make_tracker(tmp_path, today=date(2026, 11, 27))
    tracker.register_habit("exercise")

    empty = tracker.get_streak_summary("exercise")
    assert empty.current_streak == 0
    assert empty.longest_streak == 0
    assert empty.last_checkin is None
    assert empty.completed_today is False

    # Earlier 4-day streak
    for day in ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"]:
        tracker.check_in("exercise", day)

    # Current 2-day streak ending yesterday (still alive before today's check-in)
    tracker.check_in("exercise", "2026-11-25")
    tracker.check_in("exercise", "2026-11-26")

    before_today = tracker.get_streak_summary("exercise")
    assert before_today.current_streak == 2
    assert before_today.longest_streak == 4
    assert before_today.last_checkin == "2026-11-26"
    assert before_today.completed_today is False

    # Checking in today extends current streak to 3
    after_today = tracker.check_in("exercise", "2026-11-27")
    assert after_today.current_streak == 3
    assert after_today.longest_streak == 4
    assert after_today.completed_today is True

    # Removing a check-in recalculates streaks
    after_remove = tracker.remove_check_in("exercise", "2026-11-26")
    assert after_remove.current_streak == 1
    assert after_remove.total_checkins == 6

    # Gap of >= 2 days breaks current streak
    broken = tracker.get_streak_summary("exercise", as_of="2026-11-29")
    assert broken.current_streak == 0


def test_focus_blocks_logging_and_filtering(tmp_path):
    tracker = make_tracker(tmp_path)
    tracker.register_habit("deep_work")

    b1 = tracker.log_focus_block(
        "System architecture",
        50,
        day="2026-11-26",
        habit_name="deep_work",
        notes="Outlined core API",
    )
    b2 = tracker.log_focus_block("Inbox zero", 25, day="2026-11-27")

    assert isinstance(b1, FocusBlock)
    assert b1.block_id.startswith("fb-")
    assert b1.habit_name == "deep_work"
    assert b2.habit_name is None

    assert len(tracker.get_focus_blocks()) == 2
    assert [b.topic for b in tracker.get_focus_blocks(day="2026-11-26")] == [
        "System architecture"
    ]
    assert [b.topic for b in tracker.get_focus_blocks(habit_name="deep_work")] == [
        "System architecture"
    ]
    assert (
        len(
            tracker.get_focus_blocks(
                start_day="2026-11-26", end_day="2026-11-27"
            )
        )
        == 2
    )

    with pytest.raises(HabitTrackerError):
        tracker.log_focus_block("", 30)
    with pytest.raises(HabitTrackerError):
        tracker.log_focus_block("Focus", 0)
    with pytest.raises(HabitTrackerError):
        tracker.log_focus_block("Focus", True)
    with pytest.raises(HabitTrackerError):
        tracker.log_focus_block("Focus", 30, habit_name="missing")


def test_daily_and_weekly_summaries(tmp_path):
    tracker = make_tracker(tmp_path, today=date(2026, 11, 27))
    tracker.register_habit("deep_work", target_per_week=3)
    tracker.register_habit("reading", target_per_week=5)

    tracker.check_in("deep_work", "2026-11-25")
    tracker.check_in("deep_work", "2026-11-26")
    tracker.check_in("deep_work", "2026-11-27")
    tracker.check_in("reading", "2026-11-27")

    tracker.log_focus_block("Code review", 45, day="2026-11-27", habit_name="deep_work")
    tracker.log_focus_block("Planning", 15, day="2026-11-27")

    daily = tracker.get_daily_summary("2026-11-27")
    assert daily["day"] == "2026-11-27"
    assert daily["completed_habits"] == ["deep_work", "reading"]
    assert daily["missed_active_habits"] == []
    assert daily["active_habit_completion_rate"] == 1.0
    assert daily["focus_blocks_count"] == 2
    assert daily["total_focus_minutes"] == 60
    assert daily["focus_minutes_by_habit"] == {"deep_work": 45, "unassigned": 15}

    weekly = tracker.get_weekly_summary("2026-11-27")
    assert weekly["start_day"] == "2026-11-21"
    assert weekly["end_day"] == "2026-11-27"
    assert weekly["total_focus_minutes"] == 60
    assert weekly["habit_checkins"] == {"deep_work": 3, "reading": 1}
    assert weekly["habit_target_met"] == {"deep_work": True, "reading": False}


def test_json_persistence_and_reload(tmp_path):
    storage = tmp_path / "nested" / "tracker.json"
    tracker = DailyHabitTracker(storage, today_provider=lambda: date(2026, 11, 27))
    tracker.register_habit("deep_work", target_per_week=5)
    tracker.check_in("deep_work", "2026-11-26")
    tracker.check_in("deep_work", "2026-11-27")
    tracker.log_focus_block("Write module", 90, habit_name="deep_work")

    raw = json.loads(storage.read_text(encoding="utf-8"))
    assert "habits" in raw
    assert "checkins" in raw
    assert "focus_blocks" in raw
    assert "streak_summaries" in raw
    assert raw["streak_summaries"]["deep_work"]["current_streak"] == 2

    reloaded = DailyHabitTracker(storage, today_provider=lambda: date(2026, 11, 27))
    assert reloaded.get_streak_summary("deep_work") == tracker.get_streak_summary("deep_work")
    assert len(reloaded.get_focus_blocks()) == 1
    assert reloaded.get_focus_blocks()[0].duration_minutes == 90

    bad_file = tmp_path / "corrupt.json"
    bad_file.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(HabitTrackerError):
        DailyHabitTracker(bad_file)