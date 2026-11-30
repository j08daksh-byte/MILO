"""Unified Morning & Evening Companion Digest Builder."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Iterable, Optional, Union


class DigestPeriod(str, Enum):
    """Supported daily digest periods."""

    MORNING = "morning"
    EVENING = "evening"


class HabitStatus(str, Enum):
    """Completion status for a tracked habit."""

    PENDING = "pending"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    MISSED = "missed"


@dataclass(frozen=True)
class HabitEntry:
    """Represents a habit item for inclusion in a companion digest."""

    habit_id: str
    name: str
    status: HabitStatus = HabitStatus.PENDING
    streak_days: int = 0
    scheduled_period: Optional[DigestPeriod] = None
    priority: int = 1  # Lower number means higher priority (1 = highest)


@dataclass(frozen=True)
class KnowledgeHighlight:
    """Represents a captured knowledge note or insight."""

    item_id: str
    title: str
    summary: str
    source: str = ""
    tags: list[str] = field(default_factory=list)
    relevance_score: float = 0.5
    captured_at: Optional[datetime] = None


@dataclass(frozen=True)
class DecisionFollowUp:
    """Represents a decision requiring follow-up or outcome review."""

    decision_id: str
    title: str
    due_at: Optional[datetime] = None
    status: str = "open"  # open, completed, deferred, cancelled
    outcome_note: str = ""
    impact_level: str = "medium"  # low, medium, high, critical


@dataclass(frozen=True)
class HealthSnapshot:
    """Represents personal health and wellness telemetry."""

    sleep_hours: Optional[float] = None
    sleep_quality: Optional[int] = None  # 0-100
    energy_level: Optional[int] = None  # 1-10
    mood_score: Optional[int] = None  # 1-10
    steps: Optional[int] = None
    active_minutes: Optional[int] = None
    hydration_ml: Optional[int] = None
    resting_hr_bpm: Optional[int] = None
    notes: str = ""


@dataclass(frozen=True)
class DigestConfig:
    """Configuration thresholds and limits for digest generation."""

    max_habits: int = 5
    max_highlights: int = 3
    max_decisions: int = 4
    max_summary_chars: int = 160
    target_sleep_hours: float = 7.5
    target_steps: int = 8000
    target_hydration_ml: int = 2000
    due_soon_hours: int = 24

    def __post_init__(self) -> None:
        if self.max_habits < 1:
            raise ValueError("max_habits must be at least 1")
        if self.max_highlights < 1:
            raise ValueError("max_highlights must be at least 1")
        if self.max_decisions < 1:
            raise ValueError("max_decisions must be at least 1")
        if self.max_summary_chars < 20:
            raise ValueError("max_summary_chars must be at least 20")
        if self.target_sleep_hours <= 0:
            raise ValueError("target_sleep_hours must be positive")
        if self.target_steps < 0:
            raise ValueError("target_steps cannot be negative")
        if self.target_hydration_ml < 0:
            raise ValueError("target_hydration_ml cannot be negative")
        if self.due_soon_hours < 0:
            raise ValueError("due_soon_hours cannot be negative")


@dataclass
class DigestSection:
    """Structured section within a companion digest."""

    key: str
    title: str
    headline: str
    items: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "headline": self.headline,
            "items": list(self.items),
            "alerts": list(self.alerts),
        }


@dataclass
class CompanionDigest:
    """Unified morning or evening companion briefing."""

    period: DigestPeriod
    generated_at: datetime
    greeting: str
    concise_summary: str
    sections: dict[str, DigestSection]
    action_items: list[str]
    readiness_score: Optional[float]
    stats: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "period": self.period.value,
            "generated_at": self.generated_at.isoformat(),
            "greeting": self.greeting,
            "concise_summary": self.concise_summary,
            "sections": {k: v.to_dict() for k, v in self.sections.items()},
            "action_items": list(self.action_items),
            "readiness_score": self.readiness_score,
            "stats": dict(self.stats),
        }

    def to_text(self) -> str:
        lines: list[str] = [
            f"{self.greeting} ({self.period.value.title()} Digest)",
            self.concise_summary,
        ]
        if self.readiness_score is not None:
            lines.append(f"Readiness Score: {self.readiness_score:.1f}/100")

        for section in self.sections.values():
            lines.append("")
            lines.append(f"[{section.title}] {section.headline}")
            for item in section.items:
                lines.append(f"  - {item}")
            for alert in section.alerts:
                lines.append(f"  ! {alert}")

        if self.action_items:
            lines.append("")
            lines.append("[Next Actions]")
            for idx, action in enumerate(self.action_items, start=1):
                lines.append(f"  {idx}. {action}")

        return "\n".join(lines)


_IMPACT_WEIGHTS: dict[str, int] = {
    "critical": 4,
    "high": 3,
    "medium": 2,
    "low": 1,
}


def _normalize_utc(dt: datetime) -> datetime:
    """Convert naive or offset-aware datetime to UTC-aware datetime."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _truncate_text(text: str, max_chars: int) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_chars:
        return cleaned
    cutoff = max_chars - 3
    if cutoff <= 0:
        return cleaned[:max_chars]
    snippet = cleaned[:cutoff]
    if " " in snippet:
        word_boundary = snippet.rsplit(" ", 1)[0]
        if word_boundary:
            snippet = word_boundary
    return f"{snippet}..."


def _parse_period(period: Union[DigestPeriod, str]) -> DigestPeriod:
    if isinstance(period, DigestPeriod):
        return period
    if isinstance(period, str):
        normalized = period.strip().lower()
        for member in DigestPeriod:
            if member.value == normalized:
                return member
    raise ValueError(f"Unsupported digest period: {period!r}")


class CompanionDigestBuilder:
    """Builds a concise morning or evening briefing across habits, knowledge, decisions, and health."""

    def __init__(self, config: Optional[DigestConfig] = None) -> None:
        self.config = config or DigestConfig()

    @staticmethod
    def infer_period(now: Optional[datetime] = None) -> DigestPeriod:
        """Infer morning vs evening period from local or UTC hour."""
        ref = now or datetime.now(timezone.utc)
        return DigestPeriod.MORNING if ref.hour < 15 else DigestPeriod.EVENING

    def build_morning(
        self,
        *,
        habits: Optional[Iterable[HabitEntry]] = None,
        highlights: Optional[Iterable[KnowledgeHighlight]] = None,
        decisions: Optional[Iterable[DecisionFollowUp]] = None,
        health: Optional[HealthSnapshot] = None,
        now: Optional[datetime] = None,
        user_name: Optional[str] = None,
    ) -> CompanionDigest:
        """Convenience wrapper for building a morning digest."""
        return self.build(
            DigestPeriod.MORNING,
            habits=habits,
            highlights=highlights,
            decisions=decisions,
            health=health,
            now=now,
            user_name=user_name,
        )

    def build_evening(
        self,
        *,
        habits: Optional[Iterable[HabitEntry]] = None,
        highlights: Optional[Iterable[KnowledgeHighlight]] = None,
        decisions: Optional[Iterable[DecisionFollowUp]] = None,
        health: Optional[HealthSnapshot] = None,
        now: Optional[datetime] = None,
        user_name: Optional[str] = None,
    ) -> CompanionDigest:
        """Convenience wrapper for building an evening digest."""
        return self.build(
            DigestPeriod.EVENING,
            habits=habits,
            highlights=highlights,
            decisions=decisions,
            health=health,
            now=now,
            user_name=user_name,
        )

    def build(
        self,
        period: Union[DigestPeriod, str],
        *,
        habits: Optional[Iterable[HabitEntry]] = None,
        highlights: Optional[Iterable[KnowledgeHighlight]] = None,
        decisions: Optional[Iterable[DecisionFollowUp]] = None,
        health: Optional[HealthSnapshot] = None,
        now: Optional[datetime] = None,
        user_name: Optional[str] = None,
    ) -> CompanionDigest:
        """Build a unified companion digest for the requested period."""
        resolved_period = _parse_period(period)
        ref_now = _normalize_utc(now or datetime.now(timezone.utc))

        habit_section, habit_stats, habit_actions = self._build_habits_section(
            resolved_period, list(habits or [])
        )
        knowledge_section, knowledge_stats = self._build_knowledge_section(
            resolved_period, list(highlights or [])
        )
        decision_section, decision_stats, decision_actions = self._build_decisions_section(
            resolved_period, list(decisions or []), ref_now
        )
        health_section, readiness_score, health_stats, health_actions = self._build_health_section(
            resolved_period, health
        )

        sections = {
            "habits": habit_section,
            "knowledge": knowledge_section,
            "decisions": decision_section,
            "health": health_section,
        }

        action_items = self._merge_action_items(
            decision_actions, habit_actions, health_actions
        )
        greeting = self._format_greeting(resolved_period, user_name)
        concise_summary = self._build_concise_summary(
            resolved_period,
            readiness_score,
            habit_stats,
            knowledge_stats,
            decision_stats,
        )
        stats = {
            "habits": habit_stats,
            "knowledge": knowledge_stats,
            "decisions": decision_stats,
            "health": health_stats,
        }

        return CompanionDigest(
            period=resolved_period,
            generated_at=ref_now,
            greeting=greeting,
            concise_summary=concise_summary,
            sections=sections,
            action_items=action_items,
            readiness_score=readiness_score,
            stats=stats,
        )

    def _format_greeting(self, period: DigestPeriod, user_name: Optional[str]) -> str:
        base = "Good morning" if period == DigestPeriod.MORNING else "Good evening"
        if user_name and user_name.strip():
            return f"{base}, {user_name.strip()}."
        return f"{base}."

    def _build_habits_section(
        self, period: DigestPeriod, raw_habits: list[HabitEntry]
    ) -> tuple[DigestSection, dict[str, Any], list[str]]:
        deduped: dict[str, HabitEntry] = {}
        for entry in raw_habits:
            deduped[entry.habit_id] = entry
        entries = list(deduped.values())

        total = len(entries)
        completed = sum(1 for h in entries if h.status == HabitStatus.COMPLETED)
        pending = sum(1 for h in entries if h.status == HabitStatus.PENDING)
        missed = sum(1 for h in entries if h.status == HabitStatus.MISSED)
        skipped = sum(1 for h in entries if h.status == HabitStatus.SKIPPED)
        completion_rate = round((completed / total) * 100.0, 1) if total > 0 else 0.0

        stats = {
            "total": total,
            "completed": completed,
            "pending": pending,
            "missed": missed,
            "skipped": skipped,
            "completion_rate": completion_rate,
        }

        if not entries:
            return (
                DigestSection(
                    key="habits",
                    title="Habits",
                    headline="No habits scheduled.",
                    items=["No active habits tracked for this window."],
                ),
                stats,
                [],
            )

        if period == DigestPeriod.MORNING:
            def morning_sort_key(h: HabitEntry) -> tuple[int, int, int, int, str]:
                is_pending = 0 if h.status == HabitStatus.PENDING else 1
                period_match = 0 if h.scheduled_period in (DigestPeriod.MORNING, None) else 1
                return (is_pending, period_match, h.priority, -h.streak_days, h.name.lower())

            ordered = sorted(entries, key=morning_sort_key)[: self.config.max_habits]
            headline = f"{pending} pending to start the day ({completed}/{total} done)."
        else:
            def evening_sort_key(h: HabitEntry) -> tuple[int, int, int, str]:
                status_rank = {
                    HabitStatus.PENDING: 0,
                    HabitStatus.MISSED: 1,
                    HabitStatus.COMPLETED: 2,
                    HabitStatus.SKIPPED: 3,
                }[h.status]
                return (status_rank, h.priority, -h.streak_days, h.name.lower())

            ordered = sorted(entries, key=evening_sort_key)[: self.config.max_habits]
            headline = f"{completed}/{total} completed ({completion_rate:.0f}%)."

        items: list[str] = []
        alerts: list[str] = []
        actions: list[str] = []

        for habit in ordered:
            streak_label = f" ({habit.streak_days}d streak)" if habit.streak_days > 0 else ""
            items.append(f"[{habit.status.value}] {habit.name}{streak_label}")

        for habit in entries:
            if habit.status == HabitStatus.PENDING and habit.streak_days >= 3:
                alerts.append(f"Protect {habit.streak_days}-day streak on '{habit.name}'.")
                actions.append(f"Complete habit: {habit.name}")
            elif habit.status == HabitStatus.PENDING and len(actions) < 2:
                actions.append(f"Complete habit: {habit.name}")

        if period == DigestPeriod.EVENING and missed > 0:
            alerts.append(f"{missed} habit(s) marked missed today.")

        return (
            DigestSection(
                key="habits",
                title="Habits",
                headline=headline,
                items=items,
                alerts=alerts,
            ),
            stats,
            actions,
        )

    def _build_knowledge_section(
        self, period: DigestPeriod, raw_highlights: list[KnowledgeHighlight]
    ) -> tuple[DigestSection, dict[str, Any]]:
        deduped: dict[str, KnowledgeHighlight] = {}
        for item in raw_highlights:
            deduped[item.item_id] = item
        entries = list(deduped.values())

        stats = {
            "total": len(entries),
            "selected": min(len(entries), self.config.max_highlights),
        }

        if not entries:
            return (
                DigestSection(
                    key="knowledge",
                    title="Knowledge Highlights",
                    headline="No new highlights captured.",
                    items=["Capture notes or reading highlights to surface them here."],
                ),
                stats,
            )

        def sort_key(item: KnowledgeHighlight) -> tuple[float, float, str]:
            score = _clamp(item.relevance_score, 0.0, 1.0)
            ts = _normalize_utc(item.captured_at).timestamp() if item.captured_at else 0.0
            return (-score, -ts, item.title.lower())

        selected = sorted(entries, key=sort_key)[: self.config.max_highlights]
        items: list[str] = []
        for item in selected:
            summary = _truncate_text(item.summary, self.config.max_summary_chars)
            source_suffix = f" [{item.source}]" if item.source else ""
            items.append(f"{item.title}{source_suffix}: {summary}")

        headline = (
            f"Top {len(selected)} insight(s) for today."
            if period == DigestPeriod.MORNING
            else f"Evening recap of {len(selected)} key insight(s)."
        )
        return (
            DigestSection(
                key="knowledge",
                title="Knowledge Highlights",
                headline=headline,
                items=items,
            ),
            stats,
        )

    def _build_decisions_section(
        self,
        period: DigestPeriod,
        raw_decisions: list[DecisionFollowUp],
        ref_now: datetime,
    ) -> tuple[DigestSection, dict[str, Any], list[str]]:
        deduped: dict[str, DecisionFollowUp] = {}
        for decision in raw_decisions:
            deduped[decision.decision_id] = decision
        entries = list(deduped.values())

        open_decisions = [d for d in entries if d.status.strip().lower() == "open"]
        completed_decisions = [d for d in entries if d.status.strip().lower() == "completed"]
        due_soon_cutoff = ref_now + timedelta(hours=self.config.due_soon_hours)

        overdue: list[DecisionFollowUp] = []
        due_soon: list[DecisionFollowUp] = []
        upcoming: list[DecisionFollowUp] = []
        unscheduled: list[DecisionFollowUp] = []

        for d in open_decisions:
            if d.due_at is None:
                unscheduled.append(d)
            else:
                due_utc = _normalize_utc(d.due_at)
                if due_utc < ref_now:
                    overdue.append(d)
                elif due_utc <= due_soon_cutoff:
                    due_soon.append(d)
                else:
                    upcoming.append(d)

        stats = {
            "total": len(entries),
            "open": len(open_decisions),
            "completed": len(completed_decisions),
            "overdue": len(overdue),
            "due_soon": len(due_soon),
        }

        if not open_decisions and not completed_decisions:
            return (
                DigestSection(
                    key="decisions",
                    title="Decision Follow-Ups",
                    headline="No pending decision follow-ups.",
                    items=["Decision log is clear."],
                ),
                stats,
                [],
            )

        def urgency_rank(d: DecisionFollowUp) -> tuple[int, int, float, str]:
            if d.due_at is None:
                bucket = 3
                ts = float("inf")
            else:
                due_utc = _normalize_utc(d.due_at)
                ts = due_utc.timestamp()
                if due_utc < ref_now:
                    bucket = 0
                elif due_utc <= due_soon_cutoff:
                    bucket = 1
                else:
                    bucket = 2
            impact = -_IMPACT_WEIGHTS.get(d.impact_level.strip().lower(), 2)
            return (bucket, impact, ts, d.title.lower())

        ordered_open = sorted(open_decisions, key=urgency_rank)[: self.config.max_decisions]
        items: list[str] = []
        alerts: list[str] = []
        actions: list[str] = []

        for d in ordered_open:
            tag = "unscheduled"
            if d.due_at is not None:
                due_utc = _normalize_utc(d.due_at)
                if due_utc < ref_now:
                    tag = "OVERDUE"
                elif due_utc <= due_soon_cutoff:
                    tag = "due soon"
                else:
                    tag = due_utc.strftime("%Y-%m-%d")
            items.append(f"[{tag} | {d.impact_level}] {d.title}")

        if period == DigestPeriod.EVENING and len(items) < self.config.max_decisions:
            for d in completed_decisions[: self.config.max_decisions - len(items)]:
                note = f" - {d.outcome_note}" if d.outcome_note else ""
                items.append(f"[completed] {d.title}{note}")

        for d in overdue:
            alerts.append(f"Overdue decision follow-up: {d.title}")
            actions.append(f"Follow up overdue decision: {d.title}")

        for d in due_soon:
            if d.impact_level.strip().lower() in ("high", "critical"):
                alerts.append(f"High-impact decision due soon: {d.title}")
            actions.append(f"Review decision due soon: {d.title}")

        if overdue:
            headline = f"{len(overdue)} overdue, {len(open_decisions)} open follow-up(s)."
        elif open_decisions:
            headline = f"{len(open_decisions)} open follow-up(s), {len(due_soon)} due soon."
        else:
            headline = f"All {len(completed_decisions)} decision follow-up(s) closed."

        return (
            DigestSection(
                key="decisions",
                title="Decision Follow-Ups",
                headline=headline,
                items=items,
                alerts=alerts,
            ),
            stats,
            actions,
        )

    def _build_health_section(
        self, period: DigestPeriod, health: Optional[HealthSnapshot]
    ) -> tuple[DigestSection, Optional[float], dict[str, Any], list[str]]:
        if health is None:
            return (
                DigestSection(
                    key="health",
                    title="Health & Readiness",
                    headline="No health telemetry recorded.",
                    items=["Log sleep, energy, or activity to calculate readiness."],
                ),
                None,
                {"recorded": False},
                [],
            )

        components: list[float] = []
        items: list[str] = []
        alerts: list[str] = []
        actions: list[str] = []

        if health.sleep_hours is not None:
            sleep_score = _clamp(
                (health.sleep_hours / self.config.target_sleep_hours) * 100.0, 0.0, 100.0
            )
            components.append(sleep_score)
            items.append(
                f"Sleep: {health.sleep_hours:.1f}h (target {self.config.target_sleep_hours:.1f}h)"
            )
            if health.sleep_hours < 6.0:
                alerts.append(f"Low sleep recorded ({health.sleep_hours:.1f}h).")
                if period == DigestPeriod.MORNING:
                    actions.append("Pace morning workload and schedule recovery.")
                else:
                    actions.append("Prioritize an early wind-down tonight.")

        if health.sleep_quality is not None:
            quality_score = _clamp(float(health.sleep_quality), 0.0, 100.0)
            components.append(quality_score)
            items.append(f"Sleep quality: {health.sleep_quality}/100")

        if health.energy_level is not None:
            components.append(_clamp(health.energy_level * 10.0, 0.0, 100.0))
            items.append(f"Energy: {health.energy_level}/10")
            if health.energy_level <= 4:
                alerts.append(f"Low energy level ({health.energy_level}/10).")

        if health.mood_score is not None:
            components.append(_clamp(health.mood_score * 10.0, 0.0, 100.0))
            items.append(f"Mood: {health.mood_score}/10")

        if health.steps is not None:
            if self.config.target_steps > 0:
                components.append(
                    _clamp((health.steps / self.config.target_steps) * 100.0, 0.0, 100.0)
                )
            items.append(f"Steps: {health.steps:,} (target {self.config.target_steps:,})")
            if (
                period == DigestPeriod.EVENING
                and self.config.target_steps > 0
                and health.steps < self.config.target_steps * 0.5
            ):
                alerts.append("Daily movement is below 50% of step target.")
                actions.append("Take a short evening walk if possible.")

        if health.active_minutes is not None:
            items.append(f"Active minutes: {health.active_minutes} min")

        if health.hydration_ml is not None:
            if self.config.target_hydration_ml > 0:
                components.append(
                    _clamp(
                        (health.hydration_ml / self.config.target_hydration_ml) * 100.0,
                        0.0,
                        100.0,
                    )
                )
            items.append(
                f"Hydration: {health.hydration_ml} ml (target {self.config.target_hydration_ml} ml)"
            )
            if (
                period == DigestPeriod.EVENING
                and self.config.target_hydration_ml > 0
                and health.hydration_ml < self.config.target_hydration_ml * 0.6
            ):
                alerts.append("Hydration is below 60% of daily target.")
                actions.append("Drink water before winding down.")

        if health.resting_hr_bpm is not None:
            items.append(f"Resting HR: {health.resting_hr_bpm} bpm")
            if health.resting_hr_bpm >= 85:
                alerts.append(f"Elevated resting heart rate ({health.resting_hr_bpm} bpm).")

        if health.notes.strip():
            items.append(f"Note: {health.notes.strip()}")

        readiness_score = (
            round(sum(components) / len(components), 1) if components else None
        )
        if not items:
            items.append("Health snapshot provided with no populated metrics.")

        headline = (
            f"Readiness {readiness_score:.1f}/100."
            if readiness_score is not None
            else "Health notes recorded."
        )
        stats = {
            "recorded": True,
            "readiness_score": readiness_score,
            "metrics_count": len(components),
        }
        return (
            DigestSection(
                key="health",
                title="Health & Readiness",
                headline=headline,
                items=items,
                alerts=alerts,
            ),
            readiness_score,
            stats,
            actions,
        )

    def _merge_action_items(
        self,
        decision_actions: list[str],
        habit_actions: list[str],
        health_actions: list[str],
    ) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        for action in [*decision_actions, *habit_actions, *health_actions]:
            if action not in seen:
                seen.add(action)
                merged.append(action)
            if len(merged) >= 5:
                break
        return merged

    def _build_concise_summary(
        self,
        period: DigestPeriod,
        readiness_score: Optional[float],
        habit_stats: dict[str, Any],
        knowledge_stats: dict[str, Any],
        decision_stats: dict[str, Any],
    ) -> str:
        parts: list[str] = []
        if readiness_score is not None:
            parts.append(f"Readiness is {readiness_score:.1f}/100")
        if habit_stats["total"] > 0:
            if period == DigestPeriod.MORNING:
                parts.append(
                    f"{habit_stats['pending']} of {habit_stats['total']} habits pending"
                )
            else:
                parts.append(
                    f"{habit_stats['completed']}/{habit_stats['total']} habits completed"
                )
        if decision_stats["open"] > 0:
            if decision_stats["overdue"] > 0:
                parts.append(
                    f"{decision_stats['overdue']} overdue decision follow-up(s)"
                )
            else:
                parts.append(
                    f"{decision_stats['open']} open decision follow-up(s)"
                )
        if knowledge_stats["selected"] > 0:
            parts.append(f"{knowledge_stats['selected']} knowledge highlight(s)")

        if not parts:
            return "All sections are clear with no pending items."
        return ", ".join(parts) + "."