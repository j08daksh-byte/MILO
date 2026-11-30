from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any


class CompanionWorkflowError(Exception):
    """Base exception for companion workflow and privacy boundary errors."""


class PrivacyBoundaryError(CompanionWorkflowError):
    """Raised when an operation violates namespace or privacy tier boundaries."""


class ValidationError(CompanionWorkflowError):
    """Raised when input arguments or state transitions are invalid."""


class ScheduleConflictError(CompanionWorkflowError):
    """Raised when a schedule block overlaps an existing block in the same namespace."""


class NotFoundError(CompanionWorkflowError):
    """Raised when a requested entity does not exist in the target namespace."""


class PrivacyTier(str, Enum):
    """Sensitivity levels governing data visibility and export."""

    PUBLIC_REDACTED = "public_redacted"
    SHARED_SUMMARY = "shared_summary"
    PERSONAL = "personal"
    PRIVATE = "private"


_TIER_RANK: dict[PrivacyTier, int] = {
    PrivacyTier.PUBLIC_REDACTED: 0,
    PrivacyTier.SHARED_SUMMARY: 1,
    PrivacyTier.PERSONAL: 2,
    PrivacyTier.PRIVATE: 3,
}


class StudyStatus(str, Enum):
    """Lifecycle states for a study session."""

    PLANNED = "planned"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ReminderPriority(str, Enum):
    """Priority levels for companion reminders."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class ReminderStatus(str, Enum):
    """Lifecycle states for a reminder."""

    PENDING = "pending"
    TRIGGERED = "triggered"
    ACKNOWLEDGED = "acknowledged"
    DISMISSED = "dismissed"


_NAMESPACE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+?\d{1,3}[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}\b")
_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{6,}|Bearer\s+[A-Za-z0-9._-]+)")


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive or aware datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_namespace(namespace: str) -> str:
    """Validate namespace format and return the normalized string."""
    if not isinstance(namespace, str) or not _NAMESPACE_RE.match(namespace):
        raise ValidationError(
            f"Invalid namespace {namespace!r}; must match {_NAMESPACE_RE.pattern}"
        )
    return namespace


def _validate_non_empty(value: str, field_name: str) -> str:
    """Ensure a string field is non-empty after stripping whitespace."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty string")
    return value.strip()


def redact_text(text: str) -> str:
    """Redact common PII and credential patterns from free-form text."""
    if not text:
        return text
    redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    redacted = _TOKEN_RE.sub("[REDACTED_TOKEN]", redacted)
    redacted = _PHONE_RE.sub("[REDACTED_PHONE]", redacted)
    return redacted


@dataclass(frozen=True)
class NamespacePolicy:
    """Privacy and isolation policy for a single companion namespace."""

    namespace: str
    allowed_tiers: frozenset[PrivacyTier] = field(
        default_factory=lambda: frozenset(PrivacyTier)
    )
    allow_cross_namespace_read: bool = False
    allowed_readers: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        _validate_namespace(self.namespace)
        if not self.allowed_tiers:
            raise ValidationError("allowed_tiers cannot be empty")
        for reader in self.allowed_readers:
            _validate_namespace(reader)


@dataclass(frozen=True)
class AuditRecord:
    """Immutable audit entry for privacy checks and workflow actions."""

    audit_id: str
    timestamp: datetime
    actor_namespace: str
    target_namespace: str
    action: str
    outcome: str
    detail: str = ""


@dataclass
class StudySession:
    """Represents a tracked study session inside a namespace."""

    session_id: str
    namespace: str
    topic: str
    duration_minutes: int
    privacy_tier: PrivacyTier
    status: StudyStatus = StudyStatus.PLANNED
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    notes: str = ""
    tags: tuple[str, ...] = ()


@dataclass
class Reminder:
    """Represents a scheduled reminder inside a namespace."""

    reminder_id: str
    namespace: str
    title: str
    due_at: datetime
    priority: ReminderPriority = ReminderPriority.MEDIUM
    privacy_tier: PrivacyTier = PrivacyTier.PERSONAL
    status: ReminderStatus = ReminderStatus.PENDING
    related_session_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class ScheduleBlock:
    """Represents a time-boxed schedule entry inside a namespace."""

    block_id: str
    namespace: str
    title: str
    start_at: datetime
    end_at: datetime
    privacy_tier: PrivacyTier = PrivacyTier.PERSONAL
    category: str = "study"
    linked_entity_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class WorkflowStepResult:
    """Result of an individual step within an end-to-end workflow."""

    step_name: str
    status: str
    entity_id: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkflowRunResult:
    """Aggregated result of an end-to-end companion workflow execution."""

    run_id: str
    namespace: str
    workflow_name: str
    success: bool
    steps: tuple[WorkflowStepResult, ...]
    started_at: datetime
    finished_at: datetime


class PrivacyBoundaryGuard:
    """Enforces namespace isolation, tier policies, redaction, and auditing."""

    def __init__(self) -> None:
        self._policies: dict[str, NamespacePolicy] = {}
        self._audit_log: list[AuditRecord] = []

    def register_policy(self, policy: NamespacePolicy) -> None:
        """Register or replace the policy for a namespace."""
        self._policies[policy.namespace] = policy

    def get_policy(self, namespace: str) -> NamespacePolicy:
        """Return the registered policy or a strict default policy."""
        _validate_namespace(namespace)
        return self._policies.get(namespace, NamespacePolicy(namespace=namespace))

    def record_audit(
        self,
        actor_namespace: str,
        target_namespace: str,
        action: str,
        outcome: str,
        detail: str = "",
    ) -> AuditRecord:
        """Append an immutable audit record."""
        record = AuditRecord(
            audit_id=f"aud_{uuid.uuid4().hex[:12]}",
            timestamp=datetime.now(timezone.utc),
            actor_namespace=actor_namespace,
            target_namespace=target_namespace,
            action=action,
            outcome=outcome,
            detail=detail,
        )
        self._audit_log.append(record)
        return record

    def assert_tier_allowed(self, namespace: str, tier: PrivacyTier, action: str) -> None:
        """Verify that the namespace policy permits the requested privacy tier."""
        policy = self.get_policy(namespace)
        if tier not in policy.allowed_tiers:
            self.record_audit(
                actor_namespace=namespace,
                target_namespace=namespace,
                action=action,
                outcome="denied",
                detail=f"tier={tier.value}",
            )
            raise PrivacyBoundaryError(
                f"Privacy tier {tier.value!r} is not permitted in namespace {namespace!r}"
            )

    def assert_namespace_access(
        self, actor_namespace: str, target_namespace: str, action: str
    ) -> None:
        """Enforce strict namespace isolation unless explicitly permitted."""
        _validate_namespace(actor_namespace)
        _validate_namespace(target_namespace)
        if actor_namespace == target_namespace:
            self.record_audit(
                actor_namespace=actor_namespace,
                target_namespace=target_namespace,
                action=action,
                outcome="allowed",
            )
            return

        policy = self.get_policy(target_namespace)
        reader_ok = (
            not policy.allowed_readers or actor_namespace in policy.allowed_readers
        )
        if policy.allow_cross_namespace_read and reader_ok:
            self.record_audit(
                actor_namespace=actor_namespace,
                target_namespace=target_namespace,
                action=action,
                outcome="allowed",
                detail="cross_namespace_policy",
            )
            return

        self.record_audit(
            actor_namespace=actor_namespace,
            target_namespace=target_namespace,
            action=action,
            outcome="denied",
            detail="cross_namespace_blocked",
        )
        raise PrivacyBoundaryError(
            f"Namespace {actor_namespace!r} is not authorized to access {target_namespace!r}"
        )

    def is_exportable(self, item_tier: PrivacyTier, target_tier: PrivacyTier) -> bool:
        """Return True when an item's tier can be included in target_tier output."""
        return _TIER_RANK[item_tier] <= _TIER_RANK[target_tier]

    def sanitize_text_for_tier(self, text: str, target_tier: PrivacyTier) -> str:
        """Redact sensitive patterns when exporting to shared or public tiers."""
        if target_tier in (PrivacyTier.PUBLIC_REDACTED, PrivacyTier.SHARED_SUMMARY):
            return redact_text(text)
        return text

    def get_audit_log(self, namespace: str | None = None) -> list[AuditRecord]:
        """Return audit records, optionally filtered by actor or target namespace."""
        if namespace is None:
            return list(self._audit_log)
        _validate_namespace(namespace)
        return [
            rec
            for rec in self._audit_log
            if rec.actor_namespace == namespace or rec.target_namespace == namespace
        ]


class StudyManager:
    """Manages study sessions partitioned by namespace."""

    def __init__(self, guard: PrivacyBoundaryGuard) -> None:
        self._guard = guard
        self._sessions: dict[str, dict[str, StudySession]] = {}

    def create_session(
        self,
        namespace: str,
        topic: str,
        duration_minutes: int,
        privacy_tier: PrivacyTier = PrivacyTier.PERSONAL,
        notes: str = "",
        tags: tuple[str, ...] = (),
    ) -> StudySession:
        _validate_namespace(namespace)
        clean_topic = _validate_non_empty(topic, "topic")
        if duration_minutes <= 0:
            raise ValidationError("duration_minutes must be positive")
        self._guard.assert_tier_allowed(namespace, privacy_tier, "study.create")

        session = StudySession(
            session_id=f"std_{uuid.uuid4().hex[:12]}",
            namespace=namespace,
            topic=clean_topic,
            duration_minutes=duration_minutes,
            privacy_tier=privacy_tier,
            notes=notes,
            tags=tuple(tags),
        )
        self._sessions.setdefault(namespace, {})[session.session_id] = session
        self._guard.record_audit(namespace, namespace, "study.create", "allowed", session.session_id)
        return session

    def get_session(self, namespace: str, session_id: str) -> StudySession:
        _validate_namespace(namespace)
        session = self._sessions.get(namespace, {}).get(session_id)
        if session is None:
            raise NotFoundError(f"Study session {session_id!r} not found in {namespace!r}")
        return session

    def start_session(
        self, namespace: str, session_id: str, at: datetime | None = None
    ) -> StudySession:
        session = self.get_session(namespace, session_id)
        if session.status in (StudyStatus.COMPLETED, StudyStatus.CANCELLED):
            raise ValidationError(
                f"Cannot start study session in status {session.status.value!r}"
            )
        session.status = StudyStatus.ACTIVE
        if session.started_at is None:
            session.started_at = _ensure_utc(at or datetime.now(timezone.utc))
        return session

    def pause_session(self, namespace: str, session_id: str) -> StudySession:
        session = self.get_session(namespace, session_id)
        if session.status != StudyStatus.ACTIVE:
            raise ValidationError("Only active study sessions can be paused")
        session.status = StudyStatus.PAUSED
        return session

    def complete_session(
        self, namespace: str, session_id: str, at: datetime | None = None
    ) -> StudySession:
        session = self.get_session(namespace, session_id)
        if session.status == StudyStatus.CANCELLED:
            raise ValidationError("Cannot complete a cancelled study session")
        session.status = StudyStatus.COMPLETED
        now = _ensure_utc(at or datetime.now(timezone.utc))
        if session.started_at is None:
            session.started_at = now
        session.completed_at = now
        return session

    def delete_session(self, namespace: str, session_id: str) -> None:
        _validate_namespace(namespace)
        ns_sessions = self._sessions.get(namespace, {})
        if session_id not in ns_sessions:
            raise NotFoundError(f"Study session {session_id!r} not found in {namespace!r}")
        del ns_sessions[session_id]

    def list_sessions(
        self, namespace: str, status: StudyStatus | None = None
    ) -> list[StudySession]:
        _validate_namespace(namespace)
        sessions = list(self._sessions.get(namespace, {}).values())
        if status is not None:
            sessions = [s for s in sessions if s.status == status]
        return sorted(sessions, key=lambda s: s.created_at)


class ReminderManager:
    """Manages reminders partitioned by namespace."""

    def __init__(self, guard: PrivacyBoundaryGuard) -> None:
        self._guard = guard
        self._reminders: dict[str, dict[str, Reminder]] = {}

    def add_reminder(
        self,
        namespace: str,
        title: str,
        due_at: datetime,
        priority: ReminderPriority = ReminderPriority.MEDIUM,
        privacy_tier: PrivacyTier = PrivacyTier.PERSONAL,
        related_session_id: str | None = None,
    ) -> Reminder:
        _validate_namespace(namespace)
        clean_title = _validate_non_empty(title, "title")
        self._guard.assert_tier_allowed(namespace, privacy_tier, "reminder.create")

        reminder = Reminder(
            reminder_id=f"rem_{uuid.uuid4().hex[:12]}",
            namespace=namespace,
            title=clean_title,
            due_at=_ensure_utc(due_at),
            priority=priority,
            privacy_tier=privacy_tier,
            related_session_id=related_session_id,
        )
        self._reminders.setdefault(namespace, {})[reminder.reminder_id] = reminder
        self._guard.record_audit(
            namespace, namespace, "reminder.create", "allowed", reminder.reminder_id
        )
        return reminder

    def get_reminder(self, namespace: str, reminder_id: str) -> Reminder:
        _validate_namespace(namespace)
        reminder = self._reminders.get(namespace, {}).get(reminder_id)
        if reminder is None:
            raise NotFoundError(f"Reminder {reminder_id!r} not found in {namespace!r}")
        return reminder

    def trigger_due_reminders(self, namespace: str, as_of: datetime) -> list[Reminder]:
        _validate_namespace(namespace)
        cutoff = _ensure_utc(as_of)
        triggered: list[Reminder] = []
        for reminder in self._reminders.get(namespace, {}).values():
            if reminder.status == ReminderStatus.PENDING and reminder.due_at <= cutoff:
                reminder.status = ReminderStatus.TRIGGERED
                triggered.append(reminder)
        return sorted(triggered, key=lambda r: r.due_at)

    def acknowledge_reminder(self, namespace: str, reminder_id: str) -> Reminder:
        reminder = self.get_reminder(namespace, reminder_id)
        if reminder.status == ReminderStatus.DISMISSED:
            raise ValidationError("Cannot acknowledge a dismissed reminder")
        reminder.status = ReminderStatus.ACKNOWLEDGED
        return reminder

    def dismiss_reminder(self, namespace: str, reminder_id: str) -> Reminder:
        reminder = self.get_reminder(namespace, reminder_id)
        reminder.status = ReminderStatus.DISMISSED
        return reminder

    def delete_reminder(self, namespace: str, reminder_id: str) -> None:
        _validate_namespace(namespace)
        ns_reminders = self._reminders.get(namespace, {})
        if reminder_id not in ns_reminders:
            raise NotFoundError(f"Reminder {reminder_id!r} not found in {namespace!r}")
        del ns_reminders[reminder_id]

    def list_reminders(
        self, namespace: str, status: ReminderStatus | None = None
    ) -> list[Reminder]:
        _validate_namespace(namespace)
        items = list(self._reminders.get(namespace, {}).values())
        if status is not None:
            items = [r for r in items if r.status == status]
        return sorted(items, key=lambda r: r.due_at)


class ScheduleManager:
    """Manages time-boxed schedule blocks partitioned by namespace."""

    def __init__(self, guard: PrivacyBoundaryGuard) -> None:
        self._guard = guard
        self._blocks: dict[str, dict[str, ScheduleBlock]] = {}

    def schedule_block(
        self,
        namespace: str,
        title: str,
        start_at: datetime,
        end_at: datetime,
        privacy_tier: PrivacyTier = PrivacyTier.PERSONAL,
        category: str = "study",
        linked_entity_id: str | None = None,
        allow_overlap: bool = False,
    ) -> ScheduleBlock:
        _validate_namespace(namespace)
        clean_title = _validate_non_empty(title, "title")
        start_utc = _ensure_utc(start_at)
        end_utc = _ensure_utc(end_at)
        if end_utc <= start_utc:
            raise ValidationError("end_at must be strictly after start_at")
        self._guard.assert_tier_allowed(namespace, privacy_tier, "schedule.create")

        existing = self._blocks.get(namespace, {}).values()
        if not allow_overlap:
            for block in existing:
                if start_utc < block.end_at and end_utc > block.start_at:
                    raise ScheduleConflictError(
                        f"Schedule conflict with block {block.block_id!r} "
                        f"({block.start_at.isoformat()} - {block.end_at.isoformat()})"
                    )

        block = ScheduleBlock(
            block_id=f"blk_{uuid.uuid4().hex[:12]}",
            namespace=namespace,
            title=clean_title,
            start_at=start_utc,
            end_at=end_utc,
            privacy_tier=privacy_tier,
            category=category,
            linked_entity_id=linked_entity_id,
        )
        self._blocks.setdefault(namespace, {})[block.block_id] = block
        self._guard.record_audit(
            namespace, namespace, "schedule.create", "allowed", block.block_id
        )
        return block

    def get_block(self, namespace: str, block_id: str) -> ScheduleBlock:
        _validate_namespace(namespace)
        block = self._blocks.get(namespace, {}).get(block_id)
        if block is None:
            raise NotFoundError(f"Schedule block {block_id!r} not found in {namespace!r}")
        return block

    def remove_block(self, namespace: str, block_id: str) -> None:
        _validate_namespace(namespace)
        ns_blocks = self._blocks.get(namespace, {})
        if block_id not in ns_blocks:
            raise NotFoundError(f"Schedule block {block_id!r} not found in {namespace!r}")
        del ns_blocks[block_id]

    def get_schedule(
        self,
        namespace: str,
        start_after: datetime | None = None,
        end_before: datetime | None = None,
    ) -> list[ScheduleBlock]:
        _validate_namespace(namespace)
        blocks = list(self._blocks.get(namespace, {}).values())
        if start_after is not None:
            sa = _ensure_utc(start_after)
            blocks = [b for b in blocks if b.end_at > sa]
        if end_before is not None:
            eb = _ensure_utc(end_before)
            blocks = [b for b in blocks if b.start_at < eb]
        return sorted(blocks, key=lambda b: b.start_at)


class CompanionWorkflowRunner:
    """Coordinates study, reminders, schedule, and privacy namespace isolation."""

    def __init__(self) -> None:
        self.guard = PrivacyBoundaryGuard()
        self.study = StudyManager(self.guard)
        self.reminders = ReminderManager(self.guard)
        self.schedule = ScheduleManager(self.guard)

    def register_namespace_policy(self, policy: NamespacePolicy) -> None:
        """Register a privacy policy for a namespace."""
        self.guard.register_policy(policy)

    def plan_study_workflow(
        self,
        namespace: str,
        topic: str,
        start_at: datetime,
        duration_minutes: int,
        reminder_lead_minutes: int = 15,
        priority: ReminderPriority = ReminderPriority.MEDIUM,
        privacy_tier: PrivacyTier = PrivacyTier.PERSONAL,
        notes: str = "",
        tags: tuple[str, ...] = (),
        allow_overlap: bool = False,
    ) -> WorkflowRunResult:
        """Create a coordinated study session, schedule block, and reminder atomically."""
        started_at = datetime.now(timezone.utc)
        _validate_namespace(namespace)
        if reminder_lead_minutes < 0:
            raise ValidationError("reminder_lead_minutes cannot be negative")

        start_utc = _ensure_utc(start_at)
        end_utc = start_utc + timedelta(minutes=duration_minutes)
        reminder_due = start_utc - timedelta(minutes=reminder_lead_minutes)

        session = self.study.create_session(
            namespace=namespace,
            topic=topic,
            duration_minutes=duration_minutes,
            privacy_tier=privacy_tier,
            notes=notes,
            tags=tags,
        )
        created_block_id: str | None = None
        try:
            block = self.schedule.schedule_block(
                namespace=namespace,
                title=f"Study: {session.topic}",
                start_at=start_utc,
                end_at=end_utc,
                privacy_tier=privacy_tier,
                category="study",
                linked_entity_id=session.session_id,
                allow_overlap=allow_overlap,
            )
            created_block_id = block.block_id
            reminder = self.reminders.add_reminder(
                namespace=namespace,
                title=f"Upcoming study: {session.topic}",
                due_at=reminder_due,
                priority=priority,
                privacy_tier=privacy_tier,
                related_session_id=session.session_id,
            )
        except Exception:
            if created_block_id is not None:
                self.schedule.remove_block(namespace, created_block_id)
            self.study.delete_session(namespace, session.session_id)
            raise

        finished_at = datetime.now(timezone.utc)
        steps = (
            WorkflowStepResult(
                step_name="create_study_session",
                status="completed",
                entity_id=session.session_id,
                details={"topic": session.topic, "duration_minutes": duration_minutes},
            ),
            WorkflowStepResult(
                step_name="schedule_study_block",
                status="completed",
                entity_id=block.block_id,
                details={
                    "start_at": block.start_at.isoformat(),
                    "end_at": block.end_at.isoformat(),
                },
            ),
            WorkflowStepResult(
                step_name="create_study_reminder",
                status="completed",
                entity_id=reminder.reminder_id,
                details={"due_at": reminder.due_at.isoformat(), "priority": priority.value},
            ),
        )
        return WorkflowRunResult(
            run_id=f"run_{uuid.uuid4().hex[:12]}",
            namespace=namespace,
            workflow_name="plan_study_workflow",
            success=True,
            steps=steps,
            started_at=started_at,
            finished_at=finished_at,
        )

    def execute_study_tick(
        self, namespace: str, as_of: datetime, auto_complete: bool = True
    ) -> dict[str, list[str]]:
        """Advance reminders and scheduled study sessions as of the given timestamp."""
        _validate_namespace(namespace)
        now = _ensure_utc(as_of)
        triggered = self.reminders.trigger_due_reminders(namespace, now)

        activated_ids: list[str] = []
        completed_ids: list[str] = []

        for block in self.schedule.get_schedule(namespace):
            if block.category != "study" or not block.linked_entity_id:
                continue
            try:
                session = self.study.get_session(namespace, block.linked_entity_id)
            except NotFoundError:
                continue

            if block.start_at <= now < block.end_at:
                if session.status == StudyStatus.PLANNED:
                    self.study.start_session(namespace, session.session_id, at=now)
                    activated_ids.append(session.session_id)
            elif auto_complete and block.end_at <= now:
                if session.status in (StudyStatus.PLANNED, StudyStatus.ACTIVE):
                    self.study.complete_session(namespace, session.session_id, at=now)
                    completed_ids.append(session.session_id)

        return {
            "triggered_reminders": [r.reminder_id for r in triggered],
            "activated_sessions": activated_ids,
            "completed_sessions": completed_ids,
        }

    def read_study_session(
        self, actor_namespace: str, target_namespace: str, session_id: str
    ) -> StudySession:
        """Read a study session after enforcing namespace isolation."""
        self.guard.assert_namespace_access(actor_namespace, target_namespace, "study.read")
        return self.study.get_session(target_namespace, session_id)

    def read_reminder(
        self, actor_namespace: str, target_namespace: str, reminder_id: str
    ) -> Reminder:
        """Read a reminder after enforcing namespace isolation."""
        self.guard.assert_namespace_access(
            actor_namespace, target_namespace, "reminder.read"
        )
        return self.reminders.get_reminder(target_namespace, reminder_id)

    def read_schedule_block(
        self, actor_namespace: str, target_namespace: str, block_id: str
    ) -> ScheduleBlock:
        """Read a schedule block after enforcing namespace isolation."""
        self.guard.assert_namespace_access(
            actor_namespace, target_namespace, "schedule.read"
        )
        return self.schedule.get_block(target_namespace, block_id)

    def export_namespace_digest(
        self, namespace: str, target_tier: PrivacyTier = PrivacyTier.SHARED_SUMMARY
    ) -> dict[str, Any]:
        """Export namespace data filtered by privacy tier and redacted when required."""
        _validate_namespace(namespace)
        self.guard.record_audit(
            namespace, namespace, "namespace.export", "allowed", f"tier={target_tier.value}"
        )

        sessions_out = [
            {
                "session_id": s.session_id,
                "topic": self.guard.sanitize_text_for_tier(s.topic, target_tier),
                "status": s.status.value,
                "duration_minutes": s.duration_minutes,
                "notes": self.guard.sanitize_text_for_tier(s.notes, target_tier),
                "privacy_tier": s.privacy_tier.value,
            }
            for s in self.study.list_sessions(namespace)
            if self.guard.is_exportable(s.privacy_tier, target_tier)
        ]

        reminders_out = [
            {
                "reminder_id": r.reminder_id,
                "title": self.guard.sanitize_text_for_tier(r.title, target_tier),
                "due_at": r.due_at.isoformat(),
                "priority": r.priority.value,
                "status": r.status.value,
                "privacy_tier": r.privacy_tier.value,
            }
            for r in self.reminders.list_reminders(namespace)
            if self.guard.is_exportable(r.privacy_tier, target_tier)
        ]

        schedule_out = [
            {
                "block_id": b.block_id,
                "title": self.guard.sanitize_text_for_tier(b.title, target_tier),
                "start_at": b.start_at.isoformat(),
                "end_at": b.end_at.isoformat(),
                "category": b.category,
                "privacy_tier": b.privacy_tier.value,
            }
            for b in self.schedule.get_schedule(namespace)
            if self.guard.is_exportable(b.privacy_tier, target_tier)
        ]

        return {
            "namespace": namespace,
            "target_tier": target_tier.value,
            "study_sessions": sessions_out,
            "reminders": reminders_out,
            "schedule_blocks": schedule_out,
        }