from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import IntEnum
import json
from typing import Any, Optional


class ReviewQuality(IntEnum):
    """SM-2 recall quality ratings from 0 (blackout) to 5 (perfect)."""

    BLACKOUT = 0
    INCORRECT = 1
    HARD_RECALL = 2
    DIFFICULT = 3
    GOOD = 4
    EASY = 5


def _parse_iso_date(value: str | date, field_name: str = "date") -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid ISO date for {field_name}: {value!r}") from exc
    raise ValueError(f"Expected ISO date string or date for {field_name}, got {type(value).__name__}")


def _parse_hhmm(value: str) -> time:
    if not isinstance(value, str):
        raise ValueError(f"Expected HH:MM string for start_time, got {type(value).__name__}")
    parts = value.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid start_time format {value!r}; expected HH:MM")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        return time(hour=hour, minute=minute)
    except ValueError as exc:
        raise ValueError(f"Invalid start_time value {value!r}; expected HH:MM") from exc


@dataclass
class StudyItem:
    """Represents a single study or spaced-repetition review item."""

    item_id: str
    topic: str
    subject: str
    estimated_minutes: int = 15
    priority: int = 3
    repetitions: int = 0
    interval_days: int = 0
    ease_factor: float = 2.5
    next_review_date: str = field(default_factory=lambda: date.today().isoformat())
    last_reviewed_at: Optional[str] = None
    lapses: int = 0
    tags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.item_id, str) or not self.item_id.strip():
            raise ValueError("item_id must be a non-empty string")
        if not isinstance(self.topic, str) or not self.topic.strip():
            raise ValueError("topic must be a non-empty string")
        if not isinstance(self.subject, str) or not self.subject.strip():
            raise ValueError("subject must be a non-empty string")
        if self.estimated_minutes <= 0:
            raise ValueError("estimated_minutes must be positive")
        if not (1 <= self.priority <= 5):
            raise ValueError("priority must be between 1 (highest) and 5 (lowest)")
        if self.repetitions < 0:
            raise ValueError("repetitions cannot be negative")
        if self.interval_days < 0:
            raise ValueError("interval_days cannot be negative")
        if self.ease_factor < 1.3:
            raise ValueError("ease_factor must be at least 1.3")
        if self.lapses < 0:
            raise ValueError("lapses cannot be negative")
        self.next_review_date = _parse_iso_date(self.next_review_date, "next_review_date").isoformat()
        if self.last_reviewed_at is not None:
            self.last_reviewed_at = _parse_iso_date(self.last_reviewed_at, "last_reviewed_at").isoformat()
        self.tags = [str(t) for t in self.tags]

    @property
    def is_new(self) -> bool:
        """Return True if the item has never been reviewed."""
        return self.repetitions == 0 and self.last_reviewed_at is None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the study item to a JSON-compatible dictionary."""
        return {
            "item_id": self.item_id,
            "topic": self.topic,
            "subject": self.subject,
            "estimated_minutes": self.estimated_minutes,
            "priority": self.priority,
            "repetitions": self.repetitions,
            "interval_days": self.interval_days,
            "ease_factor": self.ease_factor,
            "next_review_date": self.next_review_date,
            "last_reviewed_at": self.last_reviewed_at,
            "lapses": self.lapses,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StudyItem:
        """Deserialize a study item from a dictionary."""
        if not isinstance(data, dict):
            raise ValueError("StudyItem data must be a dictionary")
        required = ("item_id", "topic", "subject")
        for key in required:
            if key not in data:
                raise ValueError(f"Missing required field: {key}")
        return cls(
            item_id=data["item_id"],
            topic=data["topic"],
            subject=data["subject"],
            estimated_minutes=int(data.get("estimated_minutes", 15)),
            priority=int(data.get("priority", 3)),
            repetitions=int(data.get("repetitions", 0)),
            interval_days=int(data.get("interval_days", 0)),
            ease_factor=float(data.get("ease_factor", 2.5)),
            next_review_date=data.get("next_review_date", date.today().isoformat()),
            last_reviewed_at=data.get("last_reviewed_at"),
            lapses=int(data.get("lapses", 0)),
            tags=list(data.get("tags", [])),
        )


@dataclass
class FocusBlock:
    """A scheduled focus study block containing one or more study items."""

    block_id: str
    start_time: str
    end_time: str
    duration_minutes: int
    break_minutes: int
    subject: str
    block_type: str
    item_ids: list[str]
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize the focus block to a JSON-compatible dictionary."""
        return {
            "block_id": self.block_id,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_minutes": self.duration_minutes,
            "break_minutes": self.break_minutes,
            "subject": self.subject,
            "block_type": self.block_type,
            "item_ids": list(self.item_ids),
            "notes": self.notes,
        }


@dataclass
class DailyPlan:
    """Complete scheduled study plan for a single day."""

    plan_date: str
    total_available_minutes: int
    scheduled_study_minutes: int
    scheduled_break_minutes: int
    due_item_count: int
    scheduled_item_count: int
    deferred_item_ids: list[str]
    focus_blocks: list[FocusBlock]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the daily plan to a JSON-compatible dictionary."""
        return {
            "plan_date": self.plan_date,
            "total_available_minutes": self.total_available_minutes,
            "scheduled_study_minutes": self.scheduled_study_minutes,
            "scheduled_break_minutes": self.scheduled_break_minutes,
            "due_item_count": self.due_item_count,
            "scheduled_item_count": self.scheduled_item_count,
            "deferred_item_ids": list(self.deferred_item_ids),
            "focus_blocks": [block.to_dict() for block in self.focus_blocks],
        }

    def to_json(self, indent: int = 2) -> str:
        """Serialize the daily plan to a JSON string."""
        return json.dumps(self.to_dict(), indent=indent)


class StudySessionPlanner:
    """Adaptive spaced-repetition and focus-block study session planner."""

    def __init__(
        self,
        focus_block_minutes: int = 50,
        short_break_minutes: int = 10,
        min_ease_factor: float = 1.3,
        max_new_items_per_day: int = 5,
    ) -> None:
        if focus_block_minutes <= 0:
            raise ValueError("focus_block_minutes must be positive")
        if short_break_minutes < 0:
            raise ValueError("short_break_minutes cannot be negative")
        if min_ease_factor < 1.3:
            raise ValueError("min_ease_factor must be at least 1.3")
        if max_new_items_per_day < 0:
            raise ValueError("max_new_items_per_day cannot be negative")

        self.focus_block_minutes = focus_block_minutes
        self.short_break_minutes = short_break_minutes
        self.min_ease_factor = min_ease_factor
        self.max_new_items_per_day = max_new_items_per_day
        self._items: dict[str, StudyItem] = {}

    @property
    def items(self) -> dict[str, StudyItem]:
        """Return a shallow copy of the tracked study items."""
        return dict(self._items)

    def add_item(self, item: StudyItem) -> StudyItem:
        """Register a new study item with the planner."""
        if item.item_id in self._items:
            raise ValueError(f"StudyItem with item_id {item.item_id!r} already exists")
        self._items[item.item_id] = item
        return item

    def get_item(self, item_id: str) -> StudyItem:
        """Retrieve a study item by ID."""
        if item_id not in self._items:
            raise KeyError(f"Unknown item_id: {item_id!r}")
        return self._items[item_id]

    def remove_item(self, item_id: str) -> StudyItem:
        """Remove and return a study item by ID."""
        if item_id not in self._items:
            raise KeyError(f"Unknown item_id: {item_id!r}")
        return self._items.pop(item_id)

    def record_review(
        self,
        item_id: str,
        quality: int | ReviewQuality,
        review_date: Optional[str | date] = None,
    ) -> StudyItem:
        """Update an item's SM-2 spaced-repetition schedule based on recall quality."""
        item = self.get_item(item_id)
        q = int(quality)
        if not (0 <= q <= 5):
            raise ValueError("quality must be between 0 and 5")

        rev_date = _parse_iso_date(review_date, "review_date") if review_date is not None else date.today()

        if q < 3:
            item.repetitions = 0
            item.interval_days = 1
            item.lapses += 1
        else:
            if item.repetitions == 0:
                item.interval_days = 1
            elif item.repetitions == 1:
                item.interval_days = 6
            else:
                item.interval_days = max(1, round(item.interval_days * item.ease_factor))
            item.repetitions += 1

        updated_ef = item.ease_factor + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
        item.ease_factor = round(max(self.min_ease_factor, updated_ef), 4)
        item.last_reviewed_at = rev_date.isoformat()
        item.next_review_date = (rev_date + timedelta(days=item.interval_days)).isoformat()
        return item

    def get_due_items(
        self,
        as_of_date: Optional[str | date] = None,
        subject: Optional[str] = None,
    ) -> list[StudyItem]:
        """Return due items on or before as_of_date, sorted by urgency and difficulty."""
        target_date = _parse_iso_date(as_of_date, "as_of_date") if as_of_date is not None else date.today()
        due: list[StudyItem] = []
        for item in self._items.values():
            if subject is not None and item.subject != subject:
                continue
            if _parse_iso_date(item.next_review_date, "next_review_date") <= target_date:
                due.append(item)

        due.sort(
            key=lambda x: (
                x.next_review_date,
                x.priority,
                x.ease_factor,
                x.item_id,
            )
        )
        return due

    def schedule_session(
        self,
        plan_date: Optional[str | date] = None,
        available_minutes: int = 120,
        start_time: str = "09:00",
        subject: Optional[str] = None,
        include_new_items: bool = True,
    ) -> DailyPlan:
        """Schedule due review items and new study items into focus blocks."""
        if available_minutes < 0:
            raise ValueError("available_minutes cannot be negative")

        target_date = _parse_iso_date(plan_date, "plan_date") if plan_date is not None else date.today()
        start_clock = _parse_hhmm(start_time)
        due_items = self.get_due_items(as_of_date=target_date, subject=subject)

        candidates: list[StudyItem] = []
        deferred_ids: list[str] = []
        new_count = 0

        for item in due_items:
            if item.is_new:
                if not include_new_items or new_count >= self.max_new_items_per_day:
                    deferred_ids.append(item.item_id)
                    continue
                new_count += 1
            candidates.append(item)

        focus_blocks: list[FocusBlock] = []
        remaining_minutes = available_minutes
        cursor_dt = datetime.combine(target_date, start_clock)

        current_items: list[StudyItem] = []
        current_duration = 0

        def _flush_current_block(break_after: int) -> None:
            nonlocal cursor_dt, current_items, current_duration
            if not current_items:
                return
            block_start = cursor_dt
            block_end = block_start + timedelta(minutes=current_duration)
            subjects = {it.subject for it in current_items}
            block_subject = next(iter(subjects)) if len(subjects) == 1 else "Mixed"
            if all(it.is_new for it in current_items):
                block_type = "deep_study"
            elif all(not it.is_new for it in current_items):
                block_type = "review"
            else:
                block_type = "mixed"
            topics_preview = ", ".join(it.topic for it in current_items)
            focus_blocks.append(
                FocusBlock(
                    block_id=f"block-{len(focus_blocks) + 1}",
                    start_time=block_start.isoformat(timespec="seconds"),
                    end_time=block_end.isoformat(timespec="seconds"),
                    duration_minutes=current_duration,
                    break_minutes=break_after,
                    subject=block_subject,
                    block_type=block_type,
                    item_ids=[it.item_id for it in current_items],
                    notes=f"Focus on: {topics_preview}",
                )
            )
            cursor_dt = block_end + timedelta(minutes=break_after)
            current_items = []
            current_duration = 0

        scheduled_item_count = 0

        for item in candidates:
            dur = item.estimated_minutes
            if current_items:
                can_fit_in_current = (
                    current_duration + dur <= self.focus_block_minutes
                    and remaining_minutes >= dur
                )
                if can_fit_in_current:
                    current_items.append(item)
                    current_duration += dur
                    remaining_minutes -= dur
                    scheduled_item_count += 1
                    continue

                needed_for_new_block = self.short_break_minutes + dur
                if remaining_minutes >= needed_for_new_block:
                    _flush_current_block(break_after=self.short_break_minutes)
                    remaining_minutes -= self.short_break_minutes
                    current_items = [item]
                    current_duration = dur
                    remaining_minutes -= dur
                    scheduled_item_count += 1
                else:
                    deferred_ids.append(item.item_id)
            else:
                if remaining_minutes >= dur:
                    current_items = [item]
                    current_duration = dur
                    remaining_minutes -= dur
                    scheduled_item_count += 1
                else:
                    deferred_ids.append(item.item_id)

        _flush_current_block(break_after=0)

        scheduled_study_minutes = sum(b.duration_minutes for b in focus_blocks)
        scheduled_break_minutes = sum(b.break_minutes for b in focus_blocks)

        return DailyPlan(
            plan_date=target_date.isoformat(),
            total_available_minutes=available_minutes,
            scheduled_study_minutes=scheduled_study_minutes,
            scheduled_break_minutes=scheduled_break_minutes,
            due_item_count=len(due_items),
            scheduled_item_count=scheduled_item_count,
            deferred_item_ids=deferred_ids,
            focus_blocks=focus_blocks,
        )

    def schedule_session_json(
        self,
        plan_date: Optional[str | date] = None,
        available_minutes: int = 120,
        start_time: str = "09:00",
        subject: Optional[str] = None,
        include_new_items: bool = True,
        indent: int = 2,
    ) -> str:
        """Schedule a study session and return the resulting DailyPlan as JSON."""
        plan = self.schedule_session(
            plan_date=plan_date,
            available_minutes=available_minutes,
            start_time=start_time,
            subject=subject,
            include_new_items=include_new_items,
        )
        return plan.to_json(indent=indent)

    def get_stats(self, as_of_date: Optional[str | date] = None) -> dict[str, Any]:
        """Compute summary statistics across all tracked study items."""
        target_date = _parse_iso_date(as_of_date, "as_of_date") if as_of_date is not None else date.today()
        total = len(self._items)
        due_count = len(self.get_due_items(as_of_date=target_date))
        mastered = sum(
            1 for it in self._items.values() if it.repetitions >= 3 and it.interval_days >= 21
        )
        total_lapses = sum(it.lapses for it in self._items.values())
        avg_ef = (
            round(sum(it.ease_factor for it in self._items.values()) / total, 4)
            if total > 0
            else 0.0
        )
        subjects: dict[str, int] = {}
        for it in self._items.values():
            subjects[it.subject] = subjects.get(it.subject, 0) + 1

        return {
            "total_items": total,
            "due_items": due_count,
            "mastered_items": mastered,
            "average_ease_factor": avg_ef,
            "total_lapses": total_lapses,
            "subjects": subjects,
        }

    def to_json(self, indent: int = 2) -> str:
        """Serialize the planner configuration and items to a JSON string."""
        payload = {
            "config": {
                "focus_block_minutes": self.focus_block_minutes,
                "short_break_minutes": self.short_break_minutes,
                "min_ease_factor": self.min_ease_factor,
                "max_new_items_per_day": self.max_new_items_per_day,
            },
            "items": [item.to_dict() for item in self._items.values()],
        }
        return json.dumps(payload, indent=indent)

    @classmethod
    def from_json(cls, payload: str) -> StudySessionPlanner:
        """Reconstruct a StudySessionPlanner from a JSON string."""
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError("Invalid JSON payload for StudySessionPlanner") from exc
        if not isinstance(data, dict):
            raise ValueError("Planner JSON payload must decode to an object")

        config = data.get("config", {})
        if not isinstance(config, dict):
            raise ValueError("Planner config must be an object")

        planner = cls(
            focus_block_minutes=int(config.get("focus_block_minutes", 50)),
            short_break_minutes=int(config.get("short_break_minutes", 10)),
            min_ease_factor=float(config.get("min_ease_factor", 1.3)),
            max_new_items_per_day=int(config.get("max_new_items_per_day", 5)),
        )
        items_data = data.get("items", [])
        if not isinstance(items_data, list):
            raise ValueError("Planner items must be a list")
        for raw_item in items_data:
            planner.add_item(StudyItem.from_dict(raw_item))
        return planner