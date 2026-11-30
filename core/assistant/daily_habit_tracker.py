from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Dict, List, Optional
import uuid


class HabitTrackerError(ValueError):
    """Raised when habit tracker validation or persistence fails."""


@dataclass(frozen=True)
class Habit:
    """Represents a tracked daily habit."""

    name: str
    target_per_week: int = 7
    category: str = "general"
    created_at: str = ""
    active: bool = True


@dataclass(frozen=True)
class FocusBlock:
    """Represents a recorded deep-work focus block."""

    block_id: str
    topic: str
    duration_minutes: int
    day: str
    habit_name: Optional[str] = None
    notes: str = ""
    recorded_at: str = ""


@dataclass(frozen=True)
class StreakSummary:
    """Summary of check-in streaks for a single habit."""

    habit_name: str
    current_streak: int
    longest_streak: int
    total_checkins: int
    last_checkin: Optional[str]
    completed_today: bool


class DailyHabitTracker:
    """Tracks daily habit check-ins, deep-work focus blocks, and streaks in JSON."""

    SCHEMA_VERSION = 1

    def __init__(
        self,
        storage_path: str | Path,
        *,
        today_provider: Optional[Callable[[], date]] = None,
    ) -> None:
        self.storage_path = Path(storage_path)
        self._today_provider = today_provider or date.today
        self._habits: Dict[str, Habit] = {}
        self._checkins: Dict[str, List[str]] = {}
        self._focus_blocks: List[FocusBlock] = []
        self._streak_summaries: Dict[str, StreakSummary] = {}
        self._load()

    def _today(self) -> date:
        return self._today_provider()

    @staticmethod
    def _normalize_non_empty(value: str, field_name: str) -> str:
        if not isinstance(value, str):
            raise HabitTrackerError(f"{field_name} must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise HabitTrackerError(f"{field_name} must be a non-empty string.")
        return cleaned

    @staticmethod
    def _validate_positive_int(
        value: int,
        field_name: str,
        *,
        min_value: int = 1,
        max_value: Optional[int] = None,
    ) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise HabitTrackerError(f"{field_name} must be an integer.")
        if value < min_value:
            raise HabitTrackerError(f"{field_name} must be >= {min_value}.")
        if max_value is not None and value > max_value:
            raise HabitTrackerError(f"{field_name} must be <= {max_value}.")
        return value

    def _parse_day(self, day: Optional[date | str]) -> date:
        if day is None:
            return self._today()
        if isinstance(day, datetime):
            return day.date()
        if isinstance(day, date):
            return day
        if isinstance(day, str):
            try:
                return date.fromisoformat(day.strip())
            except ValueError as exc:
                raise HabitTrackerError(f"Invalid ISO date string: {day!r}.") from exc
        raise HabitTrackerError(f"Unsupported day type: {type(day).__name__}.")

    def _load(self) -> None:
        if not self.storage_path.exists():
            return
        try:
            raw_text = self.storage_path.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
        except (OSError, json.JSONDecodeError) as exc:
            raise HabitTrackerError(
                f"Failed to load tracker storage from {self.storage_path}: {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise HabitTrackerError("Tracker storage root must be a JSON object.")

        habits_raw = payload.get("habits", {})
        checkins_raw = payload.get("checkins", {})
        blocks_raw = payload.get("focus_blocks", [])

        if not isinstance(habits_raw, dict) or not isinstance(checkins_raw, dict) or not isinstance(blocks_raw, list):
            raise HabitTrackerError("Tracker storage has invalid section types.")

        for name, item in habits_raw.items():
            if not isinstance(item, dict):
                raise HabitTrackerError(f"Invalid habit entry for {name!r}.")
            habit = Habit(
                name=item["name"],
                target_per_week=int(item.get("target_per_week", 7)),
                category=str(item.get("category", "general")),
                created_at=str(item.get("created_at", "")),
                active=bool(item.get("active", True)),
            )
            self._habits[habit.name] = habit

        for name, days in checkins_raw.items():
            if not isinstance(days, list):
                raise HabitTrackerError(f"Invalid checkins list for {name!r}.")
            normalized_days = sorted({self._parse_day(d).isoformat() for d in days})
            self._checkins[name] = normalized_days

        for item in blocks_raw:
            if not isinstance(item, dict):
                raise HabitTrackerError("Invalid focus block entry.")
            self._focus_blocks.append(
                FocusBlock(
                    block_id=str(item["block_id"]),
                    topic=str(item["topic"]),
                    duration_minutes=int(item["duration_minutes"]),
                    day=self._parse_day(item["day"]).isoformat(),
                    habit_name=item.get("habit_name"),
                    notes=str(item.get("notes", "")),
                    recorded_at=str(item.get("recorded_at", "")),
                )
            )

        self._refresh_all_streak_summaries()

    def _save(self) -> None:
        self._refresh_all_streak_summaries()
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.SCHEMA_VERSION,
            "habits": {name: asdict(habit) for name, habit in self._habits.items()},
            "checkins": {name: list(days) for name, days in self._checkins.items()},
            "focus_blocks": [asdict(block) for block in self._focus_blocks],
            "streak_summaries": {
                name: asdict(summary) for name, summary in self._streak_summaries.items()
            },
        }
        serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.storage_path.parent),
            prefix=".habit_tracker_",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.storage_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def _compute_streak_summary(self, habit_name: str, as_of: date) -> StreakSummary:
        day_strings = self._checkins.get(habit_name, [])
        parsed_days = sorted({date.fromisoformat(ds) for ds in day_strings})
        day_set = set(parsed_days)

        longest_streak = 0
        running = 0
        prev_day: Optional[date] = None
        for current in parsed_days:
            if prev_day is not None and current == prev_day + timedelta(days=1):
                running += 1
            else:
                running = 1
            if running > longest_streak:
                longest_streak = running
            prev_day = current

        if as_of in day_set:
            cursor = as_of
        elif (as_of - timedelta(days=1)) in day_set:
            cursor = as_of - timedelta(days=1)
        else:
            cursor = None

        current_streak = 0
        while cursor is not None and cursor in day_set:
            current_streak += 1
            cursor -= timedelta(days=1)

        return StreakSummary(
            habit_name=habit_name,
            current_streak=current_streak,
            longest_streak=longest_streak,
            total_checkins=len(parsed_days),
            last_checkin=parsed_days[-1].isoformat() if parsed_days else None,
            completed_today=as_of in day_set,
        )

    def _refresh_all_streak_summaries(self, as_of: Optional[date] = None) -> None:
        ref_day = as_of if as_of is not None else self._today()
        self._streak_summaries = {
            name: self._compute_streak_summary(name, ref_day) for name in self._habits
        }

    def register_habit(
        self,
        name: str,
        *,
        target_per_week: int = 7,
        category: str = "general",
        created_at: Optional[date | str] = None,
    ) -> Habit:
        norm_name = self._normalize_non_empty(name, "Habit name")
        if norm_name in self._habits:
            raise HabitTrackerError(f"Habit '{norm_name}' already exists.")
        validated_target = self._validate_positive_int(
            target_per_week, "target_per_week", min_value=1, max_value=7
        )
        norm_category = self._normalize_non_empty(category, "Category")
        created_day = self._parse_day(created_at).isoformat()

        habit = Habit(
            name=norm_name,
            target_per_week=validated_target,
            category=norm_category,
            created_at=created_day,
            active=True,
        )
        self._habits[norm_name] = habit
        self._checkins.setdefault(norm_name, [])
        self._save()
        return habit

    def archive_habit(self, name: str) -> Habit:
        norm_name = self._normalize_non_empty(name, "Habit name")
        habit = self._habits.get(norm_name)
        if habit is None:
            raise HabitTrackerError(f"Unknown habit '{norm_name}'.")
        archived = Habit(
            name=habit.name,
            target_per_week=habit.target_per_week,
            category=habit.category,
            created_at=habit.created_at,
            active=False,
        )
        self._habits[norm_name] = archived
        self._save()
        return archived

    def list_habits(self, *, active_only: bool = False) -> List[Habit]:
        habits = list(self._habits.values())
        if active_only:
            return [h for h in habits if h.active]
        return habits

    def check_in(
        self,
        habit_name: str,
        day: Optional[date | str] = None,
        *,
        auto_register: bool = False,
    ) -> StreakSummary:
        norm_name = self._normalize_non_empty(habit_name, "Habit name")
        target_day = self._parse_day(day)

        habit = self._habits.get(norm_name)
        if habit is None:
            if not auto_register:
                raise HabitTrackerError(f"Unknown habit '{norm_name}'.")
            habit = self.register_habit(norm_name, created_at=target_day)
        elif not habit.active:
            raise HabitTrackerError(f"Habit '{norm_name}' is archived.")

        day_iso = target_day.isoformat()
        existing = self._checkins.setdefault(norm_name, [])
        if day_iso not in existing:
            existing.append(day_iso)
            existing.sort()

        self._save()
        return self._streak_summaries[norm_name]

    def remove_check_in(
        self, habit_name: str, day: Optional[date | str] = None
    ) -> StreakSummary:
        norm_name = self._normalize_non_empty(habit_name, "Habit name")
        if norm_name not in self._habits:
            raise HabitTrackerError(f"Unknown habit '{norm_name}'.")
        day_iso = self._parse_day(day).isoformat()
        days = self._checkins.get(norm_name, [])
        if day_iso in days:
            days.remove(day_iso)
        self._save()
        return self._streak_summaries[norm_name]

    def log_focus_block(
        self,
        topic: str,
        duration_minutes: int,
        *,
        day: Optional[date | str] = None,
        habit_name: Optional[str] = None,
        notes: str = "",
    ) -> FocusBlock:
        norm_topic = self._normalize_non_empty(topic, "Topic")
        validated_duration = self._validate_positive_int(
            duration_minutes, "duration_minutes", min_value=1, max_value=1440
        )
        target_day = self._parse_day(day).isoformat()

        linked_habit: Optional[str] = None
        if habit_name is not None:
            linked_habit = self._normalize_non_empty(habit_name, "Habit name")
            if linked_habit not in self._habits:
                raise HabitTrackerError(f"Unknown habit '{linked_habit}'.")

        block = FocusBlock(
            block_id=f"fb-{uuid.uuid4().hex[:12]}",
            topic=norm_topic,
            duration_minutes=validated_duration,
            day=target_day,
            habit_name=linked_habit,
            notes=notes.strip(),
            recorded_at=datetime.now(timezone.utc).isoformat(),
        )
        self._focus_blocks.append(block)
        self._save()
        return block

    def get_focus_blocks(
        self,
        *,
        day: Optional[date | str] = None,
        start_day: Optional[date | str] = None,
        end_day: Optional[date | str] = None,
        habit_name: Optional[str] = None,
    ) -> List[FocusBlock]:
        exact_day = self._parse_day(day).isoformat() if day is not None else None
        start_iso = self._parse_day(start_day).isoformat() if start_day is not None else None
        end_iso = self._parse_day(end_day).isoformat() if end_day is not None else None
        norm_habit = (
            self._normalize_non_empty(habit_name, "Habit name")
            if habit_name is not None
            else None
        )

        results: List[FocusBlock] = []
        for block in self._focus_blocks:
            if exact_day is not None and block.day != exact_day:
                continue
            if start_iso is not None and block.day < start_iso:
                continue
            if end_iso is not None and block.day > end_iso:
                continue
            if norm_habit is not None and block.habit_name != norm_habit:
                continue
            results.append(block)
        return results

    def get_streak_summary(
        self, habit_name: str, *, as_of: Optional[date | str] = None
    ) -> StreakSummary:
        norm_name = self._normalize_non_empty(habit_name, "Habit name")
        if norm_name not in self._habits:
            raise HabitTrackerError(f"Unknown habit '{norm_name}'.")
        ref_day = self._parse_day(as_of)
        return self._compute_streak_summary(norm_name, ref_day)

    def get_all_streak_summaries(
        self, *, as_of: Optional[date | str] = None, active_only: bool = False
    ) -> Dict[str, StreakSummary]:
        ref_day = self._parse_day(as_of)
        return {
            name: self._compute_streak_summary(name, ref_day)
            for name, habit in self._habits.items()
            if not active_only or habit.active
        }

    def get_daily_summary(self, day: Optional[date | str] = None) -> Dict[str, Any]:
        target_day = self._parse_day(day)
        day_iso = target_day.isoformat()

        completed_habits = sorted(
            name for name, days in self._checkins.items() if day_iso in days
        )
        active_names = [h.name for h in self._habits.values() if h.active]
        completed_set = set(completed_habits)
        missed_active = sorted(name for name in active_names if name not in completed_set)
        completed_active_count = sum(1 for name in active_names if name in completed_set)
        completion_rate = (
            completed_active_count / len(active_names) if active_names else 0.0
        )

        blocks = self.get_focus_blocks(day=target_day)
        minutes_by_habit: Dict[str, int] = {}
        for block in blocks:
            key = block.habit_name if block.habit_name is not None else "unassigned"
            minutes_by_habit[key] = minutes_by_habit.get(key, 0) + block.duration_minutes

        return {
            "day": day_iso,
            "completed_habits": completed_habits,
            "missed_active_habits": missed_active,
            "active_habit_completion_rate": completion_rate,
            "focus_blocks_count": len(blocks),
            "total_focus_minutes": sum(b.duration_minutes for b in blocks),
            "focus_minutes_by_habit": minutes_by_habit,
        }

    def get_weekly_summary(self, end_day: Optional[date | str] = None) -> Dict[str, Any]:
        end_d = self._parse_day(end_day)
        start_d = end_d - timedelta(days=6)
        blocks = self.get_focus_blocks(start_day=start_d, end_day=end_d)

        habit_checkins: Dict[str, int] = {}
        habit_target_met: Dict[str, bool] = {}
        for name, habit in self._habits.items():
            count = sum(
                1
                for ds in self._checkins.get(name, [])
                if start_d <= date.fromisoformat(ds) <= end_d
            )
            habit_checkins[name] = count
            habit_target_met[name] = count >= habit.target_per_week

        return {
            "start_day": start_d.isoformat(),
            "end_day": end_d.isoformat(),
            "total_focus_minutes": sum(b.duration_minutes for b in blocks),
            "focus_blocks_count": len(blocks),
            "habit_checkins": habit_checkins,
            "habit_target_met": habit_target_met,
        }