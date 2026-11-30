from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
import json
from typing import Any, Optional
import uuid


class DecisionStatus(str, Enum):
    """Lifecycle status of a recorded founder decision."""

    PENDING = "pending"
    REVIEWED = "reviewed"
    SUPERSEDED = "superseded"


class OutcomeRating(str, Enum):
    """Qualitative rating of a decision outcome during retrospective."""

    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    MIXED = "mixed"


@dataclass
class OutcomeRetrospective:
    """Retrospective evaluation of a decision's actual outcome."""

    summary: str
    rating: OutcomeRating
    lessons_learned: list[str] = field(default_factory=list)
    recorded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "rating": self.rating.value,
            "lessons_learned": list(self.lessons_learned),
            "recorded_at": self.recorded_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OutcomeRetrospective:
        return cls(
            summary=data["summary"],
            rating=OutcomeRating(data["rating"]),
            lessons_learned=list(data.get("lessons_learned", [])),
            recorded_at=datetime.fromisoformat(data["recorded_at"]),
        )


@dataclass
class DecisionEntry:
    """A single founder decision with rationale, follow-up date, and optional retrospective."""

    decision_id: str
    title: str
    decision: str
    rationale: str
    follow_up_date: date
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    tags: list[str] = field(default_factory=list)
    status: DecisionStatus = DecisionStatus.PENDING
    retrospective: Optional[OutcomeRetrospective] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "title": self.title,
            "decision": self.decision,
            "rationale": self.rationale,
            "follow_up_date": self.follow_up_date.isoformat(),
            "created_at": self.created_at.isoformat(),
            "tags": list(self.tags),
            "status": self.status.value,
            "retrospective": self.retrospective.to_dict() if self.retrospective else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DecisionEntry:
        retro_data = data.get("retrospective")
        return cls(
            decision_id=data["decision_id"],
            title=data["title"],
            decision=data["decision"],
            rationale=data["rationale"],
            follow_up_date=date.fromisoformat(data["follow_up_date"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            tags=list(data.get("tags", [])),
            status=DecisionStatus(data["status"]),
            retrospective=OutcomeRetrospective.from_dict(retro_data) if retro_data else None,
        )


class DecisionJournal:
    """Journal for recording founder decisions, scheduling follow-ups, and logging retrospectives."""

    def __init__(self, entries: Optional[list[DecisionEntry]] = None) -> None:
        self._entries: dict[str, DecisionEntry] = {}
        if entries:
            for entry in entries:
                self._entries[entry.decision_id] = entry

    def record_decision(
        self,
        title: str,
        decision: str,
        rationale: str,
        follow_up_date: date,
        tags: Optional[list[str]] = None,
        created_at: Optional[datetime] = None,
    ) -> DecisionEntry:
        """Record a new decision with its rationale and scheduled follow-up date."""
        if not title or not title.strip():
            raise ValueError("title must be a non-empty string")
        if not decision or not decision.strip():
            raise ValueError("decision must be a non-empty string")
        if not rationale or not rationale.strip():
            raise ValueError("rationale must be a non-empty string")

        entry = DecisionEntry(
            decision_id=str(uuid.uuid4()),
            title=title.strip(),
            decision=decision.strip(),
            rationale=rationale.strip(),
            follow_up_date=follow_up_date,
            created_at=created_at or datetime.now(timezone.utc),
            tags=[t.strip() for t in (tags or []) if t.strip()],
            status=DecisionStatus.PENDING,
        )
        self._entries[entry.decision_id] = entry
        return entry

    def record_retrospective(
        self,
        decision_id: str,
        summary: str,
        rating: OutcomeRating,
        lessons_learned: Optional[list[str]] = None,
        recorded_at: Optional[datetime] = None,
    ) -> DecisionEntry:
        """Attach an outcome retrospective to an existing decision and mark it reviewed."""
        if not summary or not summary.strip():
            raise ValueError("summary must be a non-empty string")
        entry = self.get_decision(decision_id)
        entry.retrospective = OutcomeRetrospective(
            summary=summary.strip(),
            rating=rating,
            lessons_learned=[item.strip() for item in (lessons_learned or []) if item.strip()],
            recorded_at=recorded_at or datetime.now(timezone.utc),
        )
        entry.status = DecisionStatus.REVIEWED
        return entry

    def supersede_decision(self, decision_id: str) -> DecisionEntry:
        """Mark an existing decision as superseded."""
        entry = self.get_decision(decision_id)
        entry.status = DecisionStatus.SUPERSEDED
        return entry

    def get_decision(self, decision_id: str) -> DecisionEntry:
        """Retrieve a decision by ID, raising KeyError if not found."""
        if decision_id not in self._entries:
            raise KeyError(f"Decision not found: {decision_id}")
        return self._entries[decision_id]

    def list_decisions(
        self,
        status: Optional[DecisionStatus] = None,
        tag: Optional[str] = None,
    ) -> list[DecisionEntry]:
        """List decisions, optionally filtered by status and/or tag."""
        results = list(self._entries.values())
        if status is not None:
            results = [e for e in results if e.status == status]
        if tag is not None:
            results = [e for e in results if tag in e.tags]
        return sorted(results, key=lambda e: e.created_at)

    def get_due_follow_ups(self, as_of: Optional[date] = None) -> list[DecisionEntry]:
        """Return pending decisions whose follow-up date is on or before as_of."""
        cutoff = as_of or date.today()
        due = [
            e
            for e in self._entries.values()
            if e.status == DecisionStatus.PENDING and e.follow_up_date <= cutoff
        ]
        return sorted(due, key=lambda e: e.follow_up_date)

    def summary_stats(self) -> dict[str, Any]:
        """Return aggregate counts by decision status and outcome rating."""
        status_counts = {s.value: 0 for s in DecisionStatus}
        rating_counts = {r.value: 0 for r in OutcomeRating}
        for entry in self._entries.values():
            status_counts[entry.status.value] += 1
            if entry.retrospective is not None:
                rating_counts[entry.retrospective.rating.value] += 1
        return {
            "total": len(self._entries),
            "by_status": status_counts,
            "by_rating": rating_counts,
        }

    def to_json(self) -> str:
        """Serialize the journal to a JSON string."""
        return json.dumps([entry.to_dict() for entry in self._entries.values()], indent=2)

    @classmethod
    def from_json(cls, payload: str) -> DecisionJournal:
        """Deserialize a journal from a JSON string."""
        raw_entries = json.loads(payload)
        entries = [DecisionEntry.from_dict(item) for item in raw_entries]
        return cls(entries=entries)