"""Unit tests for companion_digest_builder."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from companion_digest_builder import (
    CompanionDigest,
    CompanionDigestBuilder,
    DecisionFollowUp,
    DigestConfig,
    DigestPeriod,
    HabitEntry,
    HabitStatus,
    HealthSnapshot,
    KnowledgeHighlight,
)


FIXED_NOW = datetime(2026, 11, 27, 8, 30, tzinfo=timezone.utc)


def test_infer_period_morning_and_evening() -> None:
    morning_dt = datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)
    evening_dt = datetime(2026, 11, 27, 20, 15, tzinfo=timezone.utc)
    assert CompanionDigestBuilder.infer_period(morning_dt) == DigestPeriod.MORNING
    assert CompanionDigestBuilder.infer_period(evening_dt) == DigestPeriod.EVENING


def test_digest_config_validation() -> None:
    with pytest.raises(ValueError, match="max_habits"):
        DigestConfig(max_habits=0)
    with pytest.raises(ValueError, match="max_summary_chars"):
        DigestConfig(max_summary_chars=10)
    with pytest.raises(ValueError, match="target_sleep_hours"):
        DigestConfig(target_sleep_hours=0)


def test_invalid_period_raises_value_error() -> None:
    builder = CompanionDigestBuilder()
    with pytest.raises(ValueError, match="Unsupported digest period"):
        builder.build("afternoon", now=FIXED_NOW)


def test_empty_inputs_produce_clean_digest() -> None:
    builder = CompanionDigestBuilder()
    digest = builder.build_morning(now=FIXED_NOW, user_name="Daksh")

    assert isinstance(digest, CompanionDigest)
    assert digest.period == DigestPeriod.MORNING
    assert digest.greeting == "Good morning, Daksh."
    assert digest.readiness_score is None
    assert digest.action_items == []
    assert digest.concise_summary == "All sections are clear with no pending items."
    assert set(digest.sections.keys()) == {"habits", "knowledge", "decisions", "health"}
    assert digest.stats["health"]["recorded"] is False


def test_morning_digest_combines_all_domains() -> None:
    builder = CompanionDigestBuilder()
    habits = [
        HabitEntry(
            habit_id="h1",
            name="Deep Work Block",
            status=HabitStatus.PENDING,
            streak_days=5,
            scheduled_period=DigestPeriod.MORNING,
            priority=1,
        ),
        HabitEntry(
            habit_id="h2",
            name="Evening Journal",
            status=HabitStatus.PENDING,
            streak_days=1,
            scheduled_period=DigestPeriod.EVENING,
            priority=2,
        ),
    ]
    highlights = [
        KnowledgeHighlight(
            item_id="k1",
            title="Retrieval Practice",
            summary="Active recall improves long-term retention compared to passive re-reading.",
            source="Research Note",
            relevance_score=0.95,
            captured_at=FIXED_NOW - timedelta(hours=2),
        ),
        KnowledgeHighlight(
            item_id="k2",
            title="Minor Note",
            summary="Low relevance snippet.",
            relevance_score=0.2,
        ),
    ]
    decisions = [
        DecisionFollowUp(
            decision_id="d1",
            title="Approve Q1 cloud budget",
            due_at=FIXED_NOW - timedelta(hours=3),
            status="open",
            impact_level="critical",
        ),
        DecisionFollowUp(
            decision_id="d2",
            title="Select backup vendor",
            due_at=FIXED_NOW + timedelta(hours=6),
            status="open",
            impact_level="high",
        ),
    ]
    health = HealthSnapshot(
        sleep_hours=7.5,
        sleep_quality=85,
        energy_level=8,
        mood_score=8,
        steps=3000,
        hydration_ml=500,
    )

    digest = builder.build(
        "morning",
        habits=habits,
        highlights=highlights,
        decisions=decisions,
        health=health,
        now=FIXED_NOW,
        user_name="Daksh",
    )

    assert digest.period == DigestPeriod.MORNING
    assert digest.readiness_score is not None
    assert 0.0 <= digest.readiness_score <= 100.0

    # Habits: morning pending habit with 5d streak prioritized and alerted
    assert digest.sections["habits"].items[0].startswith("[pending] Deep Work Block (5d streak)")
    assert any("5-day streak" in a for a in digest.sections["habits"].alerts)

    # Knowledge: ranked by relevance_score descending
    assert digest.sections["knowledge"].items[0].startswith("Retrieval Practice [Research Note]:")

    # Decisions: overdue critical first, alerts populated
    assert digest.sections["decisions"].items[0].startswith("[OVERDUE | critical] Approve Q1 cloud budget")
    assert any("Overdue decision follow-up" in a for a in digest.sections["decisions"].alerts)
    assert any("High-impact decision due soon" in a for a in digest.sections["decisions"].alerts)

    # Action items prioritize decisions and streak protection
    assert "Follow up overdue decision: Approve Q1 cloud budget" in digest.action_items
    assert "Complete habit: Deep Work Block" in digest.action_items


def test_evening_digest_recap_and_health_alerts() -> None:
    evening_now = datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)
    builder = CompanionDigestBuilder()
    habits = [
        HabitEntry(habit_id="h1", name="Morning Run", status=HabitStatus.COMPLETED, streak_days=4),
        HabitEntry(habit_id="h2", name="Read 20 pages", status=HabitStatus.MISSED, streak_days=0),
    ]
    decisions = [
        DecisionFollowUp(
            decision_id="d1",
            title="Finalize sprint scope",
            status="completed",
            outcome_note="Locked 4 items",
        )
    ]
    health = HealthSnapshot(
        sleep_hours=5.5,
        energy_level=3,
        steps=2000,
        hydration_ml=800,
        resting_hr_bpm=88,
    )

    digest = builder.build_evening(
        habits=habits,
        decisions=decisions,
        health=health,
        now=evening_now,
    )

    assert digest.greeting == "Good evening."
    assert digest.stats["habits"]["completion_rate"] == 50.0
    assert any("missed" in a for a in digest.sections["habits"].alerts)
    assert any("[completed] Finalize sprint scope - Locked 4 items" in item for item in digest.sections["decisions"].items)
    health_alerts = " ".join(digest.sections["health"].alerts)
    assert "Low sleep" in health_alerts
    assert "Low energy" in health_alerts
    assert "step target" in health_alerts
    assert "Hydration" in health_alerts
    assert "resting heart rate" in health_alerts


def test_deduplication_and_truncation_limits() -> None:
    config = DigestConfig(max_habits=1, max_highlights=1, max_decisions=1, max_summary_chars=30)
    builder = CompanionDigestBuilder(config=config)

    habits = [
        HabitEntry(habit_id="h1", name="Hydrate", status=HabitStatus.PENDING),
        HabitEntry(habit_id="h1", name="Hydrate", status=HabitStatus.COMPLETED),
    ]
    highlights = [
        KnowledgeHighlight(
            item_id="k1",
            title="Long Summary",
            summary="This is a very long summary that definitely exceeds thirty characters.",
            relevance_score=1.4,
        ),
        KnowledgeHighlight(
            item_id="k2",
            title="Second",
            summary="Should be excluded by max_highlights=1.",
            relevance_score=0.5,
        ),
    ]
    decisions = [
        DecisionFollowUp(decision_id="d1", title="First", status="open"),
        DecisionFollowUp(decision_id="d2", title="Second", status="open"),
    ]

    digest = builder.build_morning(
        habits=habits,
        highlights=highlights,
        decisions=decisions,
        now=FIXED_NOW,
    )

    assert digest.stats["habits"]["total"] == 1
    assert digest.stats["habits"]["completed"] == 1
    assert len(digest.sections["habits"].items) == 1
    assert len(digest.sections["knowledge"].items) == 1
    assert digest.sections["knowledge"].items[0].endswith("...")
    assert len(digest.sections["decisions"].items) == 1


def test_naive_and_aware_datetimes_and_serialization() -> None:
    builder = CompanionDigestBuilder()
    naive_due = datetime(2026, 11, 27, 7, 0)  # naive, earlier than FIXED_NOW
    decisions = [
        DecisionFollowUp(decision_id="d1", title="Naive due date", due_at=naive_due, status="open")
    ]
    digest = builder.build_morning(decisions=decisions, now=FIXED_NOW)

    assert digest.stats["decisions"]["overdue"] == 1
    text = digest.to_text()
    assert "Good morning." in text
    assert "[Decision Follow-Ups]" in text

    payload = digest.to_dict()
    serialized = json.dumps(payload)
    roundtrip = json.loads(serialized)
    assert roundtrip["period"] == "morning"
    assert roundtrip["stats"]["decisions"]["overdue"] == 1