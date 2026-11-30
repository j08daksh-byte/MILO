from datetime import datetime, timedelta, timezone

import pytest

from companion_workflow_runner import (
    CompanionWorkflowRunner,
    NamespacePolicy,
    NotFoundError,
    PrivacyBoundaryError,
    PrivacyTier,
    ReminderPriority,
    ReminderStatus,
    ScheduleConflictError,
    StudyStatus,
    ValidationError,
)


def _utc(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 27, hour, minute, tzinfo=timezone.utc)


def test_plan_study_workflow_end_to_end() -> None:
    runner = CompanionWorkflowRunner()
    start = _utc(10, 0)

    result = runner.plan_study_workflow(
        namespace="daksh_personal",
        topic="Distributed Systems",
        start_at=start,
        duration_minutes=60,
        reminder_lead_minutes=15,
        priority=ReminderPriority.HIGH,
        privacy_tier=PrivacyTier.PERSONAL,
        notes="Review Raft consensus",
        tags=("systems", "deep-work"),
    )

    assert result.success is True
    assert result.namespace == "daksh_personal"
    assert result.workflow_name == "plan_study_workflow"
    assert len(result.steps) == 3

    session_id = result.steps[0].entity_id
    block_id = result.steps[1].entity_id
    reminder_id = result.steps[2].entity_id

    session = runner.study.get_session("daksh_personal", session_id)
    assert session.topic == "Distributed Systems"
    assert session.status == StudyStatus.PLANNED
    assert session.tags == ("systems", "deep-work")

    block = runner.schedule.get_block("daksh_personal", block_id)
    assert block.start_at == start
    assert block.end_at == start + timedelta(minutes=60)
    assert block.linked_entity_id == session_id

    reminder = runner.reminders.get_reminder("daksh_personal", reminder_id)
    assert reminder.due_at == start - timedelta(minutes=15)
    assert reminder.priority == ReminderPriority.HIGH
    assert reminder.status == ReminderStatus.PENDING
    assert reminder.related_session_id == session_id


def test_plan_study_workflow_rollback_on_schedule_conflict() -> None:
    runner = CompanionWorkflowRunner()
    runner.schedule.schedule_block(
        namespace="ns_one",
        title="Existing Meeting",
        start_at=_utc(9, 30),
        end_at=_utc(10, 30),
    )

    with pytest.raises(ScheduleConflictError):
        runner.plan_study_workflow(
            namespace="ns_one",
            topic="Linear Algebra",
            start_at=_utc(10, 0),
            duration_minutes=45,
            allow_overlap=False,
        )

    assert runner.study.list_sessions("ns_one") == []
    assert runner.reminders.list_reminders("ns_one") == []
    assert len(runner.schedule.get_schedule("ns_one")) == 1


def test_execute_study_tick_lifecycle() -> None:
    runner = CompanionWorkflowRunner()
    start = _utc(14, 0)
    result = runner.plan_study_workflow(
        namespace="study_ns",
        topic="Compiler Design",
        start_at=start,
        duration_minutes=45,
        reminder_lead_minutes=10,
    )
    session_id = result.steps[0].entity_id
    reminder_id = result.steps[2].entity_id

    tick1 = runner.execute_study_tick("study_ns", as_of=_utc(13, 52))
    assert tick1["triggered_reminders"] == [reminder_id]
    assert tick1["activated_sessions"] == []
    assert tick1["completed_sessions"] == []
    assert (
        runner.reminders.get_reminder("study_ns", reminder_id).status
        == ReminderStatus.TRIGGERED
    )

    tick2 = runner.execute_study_tick("study_ns", as_of=_utc(14, 15))
    assert tick2["activated_sessions"] == [session_id]
    assert runner.study.get_session("study_ns", session_id).status == StudyStatus.ACTIVE

    tick3 = runner.execute_study_tick("study_ns", as_of=_utc(14, 45))
    assert tick3["completed_sessions"] == [session_id]
    assert (
        runner.study.get_session("study_ns", session_id).status == StudyStatus.COMPLETED
    )

    ack = runner.reminders.acknowledge_reminder("study_ns", reminder_id)
    assert ack.status == ReminderStatus.ACKNOWLEDGED


def test_namespace_isolation_blocks_cross_namespace_access() -> None:
    runner = CompanionWorkflowRunner()
    res = runner.plan_study_workflow(
        namespace="ns_alpha",
        topic="Private Notes",
        start_at=_utc(8, 0),
        duration_minutes=30,
        privacy_tier=PrivacyTier.PRIVATE,
    )
    session_id, block_id, reminder_id = [s.entity_id for s in res.steps]

    assert runner.read_study_session("ns_alpha", "ns_alpha", session_id).session_id == session_id

    with pytest.raises(PrivacyBoundaryError):
        runner.read_study_session("ns_beta", "ns_alpha", session_id)

    with pytest.raises(PrivacyBoundaryError):
        runner.read_schedule_block("ns_beta", "ns_alpha", block_id)

    with pytest.raises(PrivacyBoundaryError):
        runner.read_reminder("ns_beta", "ns_alpha", reminder_id)

    denied = [
        rec
        for rec in runner.guard.get_audit_log("ns_beta")
        if rec.outcome == "denied"
    ]
    assert len(denied) == 3


def test_namespace_policy_explicit_cross_namespace_read() -> None:
    runner = CompanionWorkflowRunner()
    runner.register_namespace_policy(
        NamespacePolicy(
            namespace="ns_alpha",
            allow_cross_namespace_read=True,
            allowed_readers=frozenset({"ns_auditor"}),
        )
    )
    session = runner.study.create_session("ns_alpha", "Security Audit", 30)

    fetched = runner.read_study_session("ns_auditor", "ns_alpha", session.session_id)
    assert fetched.session_id == session.session_id

    with pytest.raises(PrivacyBoundaryError):
        runner.read_study_session("ns_intruder", "ns_alpha", session.session_id)


def test_schedule_conflict_isolated_per_namespace() -> None:
    runner = CompanionWorkflowRunner()
    runner.schedule.schedule_block("ns_a", "Focus", _utc(11, 0), _utc(12, 0))
    runner.schedule.schedule_block("ns_b", "Focus", _utc(11, 0), _utc(12, 0))

    with pytest.raises(ScheduleConflictError):
        runner.schedule.schedule_block("ns_a", "Overlap", _utc(11, 30), _utc(12, 30))

    overlapped = runner.schedule.schedule_block(
        "ns_a", "Allowed Overlap", _utc(11, 30), _utc(12, 30), allow_overlap=True
    )
    assert overlapped.namespace == "ns_a"


def test_export_namespace_digest_filtering_and_redaction() -> None:
    runner = CompanionWorkflowRunner()
    runner.study.create_session(
        "user_ns",
        "Private Journal",
        20,
        privacy_tier=PrivacyTier.PRIVATE,
        notes="secret",
    )
    runner.study.create_session(
        "user_ns",
        "Personal Goal",
        30,
        privacy_tier=PrivacyTier.PERSONAL,
        notes="personal note",
    )
    runner.study.create_session(
        "user_ns",
        "Team Sync for alice@example.com",
        45,
        privacy_tier=PrivacyTier.SHARED_SUMMARY,
        notes="Call +1-555-123-4567 with key sk-abc123456",
    )
    runner.reminders.add_reminder(
        "user_ns",
        "Public ping bob@corp.org",
        due_at=_utc(16, 0),
        privacy_tier=PrivacyTier.PUBLIC_REDACTED,
    )

    shared = runner.export_namespace_digest("user_ns", PrivacyTier.SHARED_SUMMARY)
    assert len(shared["study_sessions"]) == 1
    exported_session = shared["study_sessions"][0]
    assert "[REDACTED_EMAIL]" in exported_session["topic"]
    assert "[REDACTED_PHONE]" in exported_session["notes"]
    assert "[REDACTED_TOKEN]" in exported_session["notes"]
    assert len(shared["reminders"]) == 1
    assert "[REDACTED_EMAIL]" in shared["reminders"][0]["title"]

    private_export = runner.export_namespace_digest("user_ns", PrivacyTier.PRIVATE)
    assert len(private_export["study_sessions"]) == 3


def test_study_transitions_and_validation_errors() -> None:
    runner = CompanionWorkflowRunner()
    session = runner.study.create_session("ns_val", "Testing", 25)
    runner.study.start_session("ns_val", session.session_id, at=_utc(9, 0))
    runner.study.pause_session("ns_val", session.session_id)
    assert runner.study.get_session("ns_val", session.session_id).status == StudyStatus.PAUSED

    runner.study.complete_session("ns_val", session.session_id, at=_utc(9, 25))
    with pytest.raises(ValidationError):
        runner.study.start_session("ns_val", session.session_id)

    with pytest.raises(NotFoundError):
        runner.study.get_session("ns_val", "std_missing")

    with pytest.raises(ValidationError):
        runner.plan_study_workflow("bad namespace!", "Topic", _utc(10, 0), 30)

    with pytest.raises(ValidationError):
        runner.plan_study_workflow("ns_val", "Topic", _utc(10, 0), 0)

    with pytest.raises(ValidationError):
        runner.plan_study_workflow("ns_val", "Topic", _utc(10, 0), 30, reminder_lead_minutes=-5)

    runner.register_namespace_policy(
        NamespacePolicy(
            namespace="restricted_ns",
            allowed_tiers=frozenset({PrivacyTier.PERSONAL}),
        )
    )
    with pytest.raises(PrivacyBoundaryError):
        runner.study.create_session(
            "restricted_ns", "Blocked", 15, privacy_tier=PrivacyTier.PRIVATE
        )