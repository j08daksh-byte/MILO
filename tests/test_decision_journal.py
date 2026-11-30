from datetime import date, datetime, timezone
import pytest

from decision_journal import (
    DecisionEntry,
    DecisionJournal,
    DecisionStatus,
    OutcomeRating,
)


def test_record_decision_and_get() -> None:
    journal = DecisionJournal()
    entry = journal.record_decision(
        title="Switch to annual billing",
        decision="Offer 20% discount for annual plans",
        rationale="Improves upfront cash flow and reduces churn",
        follow_up_date=date(2026, 12, 15),
        tags=["pricing", "revenue", " "],
    )
    assert entry.decision_id
    assert entry.status == DecisionStatus.PENDING
    assert entry.tags == ["pricing", "revenue"]
    assert entry.retrospective is None
    assert journal.get_decision(entry.decision_id) is entry


def test_record_decision_validation() -> None:
    journal = DecisionJournal()
    with pytest.raises(ValueError, match="title"):
        journal.record_decision("  ", "Do X", "Because Y", date(2026, 12, 1))
    with pytest.raises(ValueError, match="decision"):
        journal.record_decision("Title", "", "Because Y", date(2026, 12, 1))
    with pytest.raises(ValueError, match="rationale"):
        journal.record_decision("Title", "Do X", "   ", date(2026, 12, 1))


def test_record_retrospective_and_supersede() -> None:
    journal = DecisionJournal()
    e1 = journal.record_decision(
        title="Hire contractor",
        decision="Engage part-time designer",
        rationale="Speed up landing page launch",
        follow_up_date=date(2026, 11, 30),
    )
    updated = journal.record_retrospective(
        decision_id=e1.decision_id,
        summary="Launched 2 weeks early with strong conversion",
        rating=OutcomeRating.POSITIVE,
        lessons_learned=["Clear brief saved revision cycles", ""],
    )
    assert updated.status == DecisionStatus.REVIEWED
    assert updated.retrospective is not None
    assert updated.retrospective.rating == OutcomeRating.POSITIVE
    assert updated.retrospective.lessons_learned == ["Clear brief saved revision cycles"]

    e2 = journal.record_decision(
        title="Old infra choice",
        decision="Use single region",
        rationale="Keep initial setup simple",
        follow_up_date=date(2026, 12, 10),
    )
    journal.supersede_decision(e2.decision_id)
    assert e2.status == DecisionStatus.SUPERSEDED


def test_retrospective_validation_and_missing_id() -> None:
    journal = DecisionJournal()
    with pytest.raises(KeyError):
        journal.get_decision("missing-id")
    with pytest.raises(ValueError, match="summary"):
        journal.record_retrospective("missing-id", "  ", OutcomeRating.NEUTRAL)
    with pytest.raises(KeyError):
        journal.record_retrospective("missing-id", "Valid summary", OutcomeRating.NEUTRAL)


def test_due_follow_ups_and_filtering() -> None:
    journal = DecisionJournal()
    t0 = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
    e1 = journal.record_decision(
        title="D1",
        decision="Action 1",
        rationale="Reason 1",
        follow_up_date=date(2026, 11, 20),
        tags=["ops"],
        created_at=t0,
    )
    e2 = journal.record_decision(
        title="D2",
        decision="Action 2",
        rationale="Reason 2",
        follow_up_date=date(2026, 11, 15),
        tags=["ops", "hiring"],
        created_at=t1,
    )
    e3 = journal.record_decision(
        title="D3",
        decision="Action 3",
        rationale="Reason 3",
        follow_up_date=date(2026, 12, 5),
        tags=["hiring"],
    )
    journal.record_retrospective(e2.decision_id, "Done", OutcomeRating.MIXED)

    due = journal.get_due_follow_ups(as_of=date(2026, 11, 25))
    assert [e.decision_id for e in due] == [e1.decision_id]

    assert [e.decision_id for e in journal.list_decisions(tag="hiring")] == [
        e2.decision_id,
        e3.decision_id,
    ]
    assert [e.decision_id for e in journal.list_decisions(status=DecisionStatus.REVIEWED)] == [
        e2.decision_id
    ]


def test_summary_stats_and_json_round_trip() -> None:
    journal = DecisionJournal()
    e1 = journal.record_decision(
        title="Pricing test",
        decision="Raise price by 10%",
        rationale="Test willingness to pay",
        follow_up_date=date(2026, 12, 1),
        tags=["pricing"],
    )
    journal.record_retrospective(e1.decision_id, "Revenue up 8%", OutcomeRating.POSITIVE)
    journal.record_decision(
        title="Ad spend",
        decision="Pause paid ads",
        rationale="CAC too high",
        follow_up_date=date(2026, 12, 20),
    )

    stats = journal.summary_stats()
    assert stats["total"] == 2
    assert stats["by_status"]["reviewed"] == 1
    assert stats["by_status"]["pending"] == 1
    assert stats["by_rating"]["positive"] == 1

    restored = DecisionJournal.from_json(journal.to_json())
    assert restored.summary_stats() == stats
    restored_entry = restored.get_decision(e1.decision_id)
    assert isinstance(restored_entry, DecisionEntry)
    assert restored_entry.retrospective is not None
    assert restored_entry.retrospective.rating == OutcomeRating.POSITIVE