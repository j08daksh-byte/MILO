from datetime import datetime, timedelta, timezone

from proactive_reminder_engine import (
    ContextState,
    ProactiveReminderEngine,
    ReminderCategory,
    ReminderItem,
    UrgencyLevel,
)


def _now() -> datetime:
    return datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


def test_completed_and_snoozed_items_are_excluded() -> None:
    now = _now()
    engine = ProactiveReminderEngine()
    context = ContextState(now=now)

    completed = ReminderItem(
        item_id="1",
        title="Completed task",
        category=ReminderCategory.REMINDER,
        due_at=now - timedelta(minutes=10),
        completed=True,
    )
    snoozed = ReminderItem(
        item_id="2",
        title="Snoozed task",
        category=ReminderCategory.REMINDER,
        due_at=now - timedelta(minutes=10),
        snoozed_until=now + timedelta(minutes=30),
    )
    active = ReminderItem(
        item_id="3",
        title="Active task",
        category=ReminderCategory.REMINDER,
        due_at=now - timedelta(minutes=5),
    )

    ranked = engine.rank_nudges([completed, snoozed, active], context)
    assert [n.item.item_id for n in ranked] == ["3"]


def test_overdue_decision_followup_outranks_future_reminder() -> None:
    now = _now()
    engine = ProactiveReminderEngine()
    context = ContextState(now=now, available_minutes=60, energy_level="medium")

    decision = ReminderItem(
        item_id="dec-1",
        title="Approve vendor contract",
        category=ReminderCategory.DECISION_FOLLOW_UP,
        due_at=now - timedelta(minutes=30),
        base_priority=0.8,
        decision_impact=0.9,
    )
    future_reminder = ReminderItem(
        item_id="rem-1",
        title="Water plants",
        category=ReminderCategory.REMINDER,
        due_at=now + timedelta(hours=3),
        base_priority=0.5,
    )

    ranked = engine.rank_nudges([future_reminder, decision], context)
    assert ranked[0].item.item_id == "dec-1"
    assert ranked[0].urgency == UrgencyLevel.CRITICAL
    assert "overdue" in ranked[0].reasons
    assert "high_decision_impact" in ranked[0].reasons


def test_study_review_due_boosts_score_with_repetitions() -> None:
    now = _now()
    engine = ProactiveReminderEngine()
    context = ContextState(now=now)

    review = ReminderItem(
        item_id="study-1",
        title="Spaced repetition: Linear Algebra",
        category=ReminderCategory.STUDY_REVIEW,
        due_at=now - timedelta(minutes=15),
        base_priority=0.6,
        repetition_count=4,
    )

    nudge = engine.score_item(review, context)
    assert nudge is not None
    assert "study_review_due" in nudge.reasons
    assert nudge.score > 55.0


def test_focus_mode_penalizes_non_urgent_future_items() -> None:
    now = _now()
    engine = ProactiveReminderEngine()
    normal_ctx = ContextState(now=now, focus_mode=False)
    focus_ctx = ContextState(now=now, focus_mode=True)

    item = ReminderItem(
        item_id="rem-2",
        title="Organize desktop",
        category=ReminderCategory.REMINDER,
        due_at=now + timedelta(minutes=45),
        base_priority=0.5,
    )

    normal_nudge = engine.score_item(item, normal_ctx)
    focus_nudge = engine.score_item(item, focus_ctx)
    assert normal_nudge is not None and focus_nudge is not None
    assert focus_nudge.score < normal_nudge.score
    assert "deferred_by_focus_mode" in focus_nudge.reasons


def test_context_tag_and_time_fit_affect_ranking() -> None:
    now = _now()
    engine = ProactiveReminderEngine()
    context = ContextState(
        now=now,
        available_minutes=20,
        energy_level="high",
        active_tags=("deep-work",),
    )

    quick_match = ReminderItem(
        item_id="a",
        title="Review architecture RFC",
        category=ReminderCategory.REMINDER,
        due_at=now + timedelta(minutes=30),
        base_priority=0.6,
        estimated_minutes=15,
        tags=("deep-work",),
        required_energy="high",
    )
    too_long = ReminderItem(
        item_id="b",
        title="Full codebase refactor",
        category=ReminderCategory.REMINDER,
        due_at=now + timedelta(minutes=30),
        base_priority=0.6,
        estimated_minutes=90,
        tags=(),
        required_energy="high",
    )

    next_nudge = engine.select_next_nudge([too_long, quick_match], context)
    assert next_nudge is not None
    assert next_nudge.item.item_id == "a"
    assert "context_tag_match" in next_nudge.reasons
    assert "fits_available_time" in next_nudge.reasons


def test_limit_and_min_score_filtering() -> None:
    now = _now()
    engine = ProactiveReminderEngine()
    context = ContextState(now=now)

    items = [
        ReminderItem(
            item_id=f"item-{i}",
            title=f"Task {i}",
            category=ReminderCategory.REMINDER,
            due_at=now + timedelta(minutes=10 * i),
            base_priority=0.2 * i,
        )
        for i in range(1, 5)
    ]

    limited = engine.rank_nudges(items, context, limit=2)
    assert len(limited) == 2

    high_only = engine.rank_nudges(items, context, min_score=1000.0)
    assert high_only == []