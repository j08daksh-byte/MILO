from datetime import date, timedelta
import json
import pytest

from study_session_planner import (
    DailyPlan,
    FocusBlock,
    ReviewQuality,
    StudyItem,
    StudySessionPlanner,
)


def test_study_item_validation_and_roundtrip():
    item = StudyItem(
        item_id="cs-1",
        topic="Binary Search",
        subject="Algorithms",
        estimated_minutes=20,
        priority=2,
        next_review_date="2026-11-27",
        tags=["trees", "search"],
    )
    assert item.is_new is True
    restored = StudyItem.from_dict(item.to_dict())
    assert restored == item

    with pytest.raises(ValueError):
        StudyItem(item_id="", topic="T", subject="S")
    with pytest.raises(ValueError):
        StudyItem(item_id="i1", topic="", subject="S")
    with pytest.raises(ValueError):
        StudyItem(item_id="i1", topic="T", subject="S", estimated_minutes=0)
    with pytest.raises(ValueError):
        StudyItem(item_id="i1", topic="T", subject="S", priority=6)
    with pytest.raises(ValueError):
        StudyItem(item_id="i1", topic="T", subject="S", ease_factor=1.1)
    with pytest.raises(ValueError):
        StudyItem(item_id="i1", topic="T", subject="S", next_review_date="2026/11/27")


def test_planner_init_and_item_crud():
    with pytest.raises(ValueError):
        StudySessionPlanner(focus_block_minutes=0)
    with pytest.raises(ValueError):
        StudySessionPlanner(short_break_minutes=-1)
    with pytest.raises(ValueError):
        StudySessionPlanner(min_ease_factor=1.2)
    with pytest.raises(ValueError):
        StudySessionPlanner(max_new_items_per_day=-1)

    planner = StudySessionPlanner()
    item = StudyItem(item_id="a1", topic="Graphs", subject="CS", next_review_date="2026-11-27")
    planner.add_item(item)
    assert planner.get_item("a1") is item

    with pytest.raises(ValueError):
        planner.add_item(item)
    with pytest.raises(KeyError):
        planner.get_item("missing")

    removed = planner.remove_item("a1")
    assert removed is item
    with pytest.raises(KeyError):
        planner.remove_item("a1")


def test_sm2_record_review_progression_and_lapse():
    planner = StudySessionPlanner()
    item = StudyItem(item_id="m1", topic="Integrals", subject="Math", next_review_date="2026-11-01")
    planner.add_item(item)

    d0 = date(2026, 11, 1)
    planner.record_review("m1", ReviewQuality.GOOD, review_date=d0)
    assert item.repetitions == 1
    assert item.interval_days == 1
    assert item.is_new is False
    assert item.next_review_date == (d0 + timedelta(days=1)).isoformat()

    d1 = d0 + timedelta(days=1)
    planner.record_review("m1", ReviewQuality.EASY, review_date=d1)
    assert item.repetitions == 2
    assert item.interval_days == 6
    assert item.ease_factor > 2.5
    assert item.next_review_date == (d1 + timedelta(days=6)).isoformat()

    d2 = d1 + timedelta(days=6)
    expected_ef = item.ease_factor
    planner.record_review("m1", ReviewQuality.GOOD, review_date=d2)
    assert item.repetitions == 3
    assert item.interval_days == round(6 * expected_ef)

    d3 = d2 + timedelta(days=item.interval_days)
    planner.record_review("m1", ReviewQuality.HARD_RECALL, review_date=d3)
    assert item.repetitions == 0
    assert item.interval_days == 1
    assert item.lapses == 1

    with pytest.raises(ValueError):
        planner.record_review("m1", 6, review_date=d3)


def test_get_due_items_filtering_and_ordering():
    planner = StudySessionPlanner()
    planner.add_item(StudyItem("i1", "Topic 1", "Math", priority=3, ease_factor=2.5, next_review_date="2026-11-27"))
    planner.add_item(StudyItem("i2", "Topic 2", "Math", priority=1, ease_factor=2.5, next_review_date="2026-11-27"))
    planner.add_item(StudyItem("i3", "Topic 3", "CS", priority=5, ease_factor=2.5, next_review_date="2026-11-25"))
    planner.add_item(StudyItem("i4", "Topic 4", "CS", priority=1, ease_factor=2.5, next_review_date="2026-11-30"))

    due = planner.get_due_items(as_of_date="2026-11-27")
    assert [x.item_id for x in due] == ["i3", "i2", "i1"]

    due_math = planner.get_due_items(as_of_date="2026-11-27", subject="Math")
    assert [x.item_id for x in due_math] == ["i2", "i1"]


def test_schedule_session_blocks_breaks_and_deferrals():
    planner = StudySessionPlanner(
        focus_block_minutes=50,
        short_break_minutes=10,
        max_new_items_per_day=2,
    )
    # Review item (not new)
    planner.add_item(
        StudyItem(
            item_id="rev-1",
            topic="Linear Algebra",
            subject="Math",
            estimated_minutes=30,
            priority=1,
            repetitions=2,
            interval_days=6,
            next_review_date="2026-11-26",
            last_reviewed_at="2026-11-20",
        )
    )
    # New items
    planner.add_item(StudyItem("new-1", "Trees", "CS", estimated_minutes=20, priority=1, next_review_date="2026-11-27"))
    planner.add_item(StudyItem("new-2", "Heaps", "CS", estimated_minutes=35, priority=2, next_review_date="2026-11-27"))
    planner.add_item(StudyItem("new-3", "Tries", "CS", estimated_minutes=15, priority=3, next_review_date="2026-11-27"))

    plan = planner.schedule_session(plan_date="2026-11-27", available_minutes=100, start_time="09:00")
    assert isinstance(plan, DailyPlan)
    assert plan.due_item_count == 4
    assert plan.scheduled_item_count == 3
    assert plan.deferred_item_ids == ["new-3"]
    assert len(plan.focus_blocks) == 2

    b1, b2 = plan.focus_blocks
    assert isinstance(b1, FocusBlock)
    assert b1.item_ids == ["rev-1", "new-1"]
    assert b1.duration_minutes == 50
    assert b1.break_minutes == 10
    assert b1.subject == "Mixed"
    assert b1.block_type == "mixed"
    assert b1.start_time == "2026-11-27T09:00:00"
    assert b1.end_time == "2026-11-27T09:50:00"

    assert b2.item_ids == ["new-2"]
    assert b2.duration_minutes == 35
    assert b2.break_minutes == 0
    assert b2.subject == "CS"
    assert b2.block_type == "deep_study"
    assert b2.start_time == "2026-11-27T10:00:00"
    assert b2.end_time == "2026-11-27T10:35:00"

    assert plan.scheduled_study_minutes == 85
    assert plan.scheduled_break_minutes == 10
    assert plan.scheduled_study_minutes + plan.scheduled_break_minutes <= plan.total_available_minutes

    json_str = planner.schedule_session_json(plan_date="2026-11-27", available_minutes=100, start_time="09:00")
    assert json.loads(json_str) == plan.to_dict()


def test_schedule_session_edge_cases():
    planner = StudySessionPlanner()
    planner.add_item(StudyItem("n1", "Topic", "CS", estimated_minutes=25, next_review_date="2026-11-27"))

    zero_plan = planner.schedule_session(plan_date="2026-11-27", available_minutes=0)
    assert zero_plan.focus_blocks == []
    assert zero_plan.deferred_item_ids == ["n1"]

    no_new_plan = planner.schedule_session(plan_date="2026-11-27", available_minutes=60, include_new_items=False)
    assert no_new_plan.scheduled_item_count == 0
    assert no_new_plan.deferred_item_ids == ["n1"]

    with pytest.raises(ValueError):
        planner.schedule_session(available_minutes=-5)
    with pytest.raises(ValueError):
        planner.schedule_session(start_time="25:99")


def test_stats_and_planner_json_roundtrip():
    empty_planner = StudySessionPlanner()
    empty_stats = empty_planner.get_stats(as_of_date="2026-11-27")
    assert empty_stats["total_items"] == 0
    assert empty_stats["average_ease_factor"] == 0.0

    planner = StudySessionPlanner(focus_block_minutes=45, short_break_minutes=5, max_new_items_per_day=3)
    planner.add_item(
        StudyItem(
            item_id="m1",
            topic="Calculus",
            subject="Math",
            repetitions=4,
            interval_days=30,
            ease_factor=2.6,
            next_review_date="2026-12-10",
            last_reviewed_at="2026-11-10",
        )
    )
    planner.add_item(StudyItem("c1", "Recursion", "CS", lapses=2, next_review_date="2026-11-27"))

    stats = planner.get_stats(as_of_date="2026-11-27")
    assert stats["total_items"] == 2
    assert stats["due_items"] == 1
    assert stats["mastered_items"] == 1
    assert stats["total_lapses"] == 2
    assert stats["subjects"] == {"Math": 1, "CS": 1}

    payload = planner.to_json()
    restored = StudySessionPlanner.from_json(payload)
    assert restored.focus_block_minutes == 45
    assert restored.short_break_minutes == 5
    assert restored.max_new_items_per_day == 3
    assert set(restored.items.keys()) == {"m1", "c1"}
    assert restored.get_item("m1") == planner.get_item("m1")

    with pytest.raises(ValueError):
        StudySessionPlanner.from_json("{not valid json")