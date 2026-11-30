from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Iterable


class ReminderCategory(str, Enum):
    REMINDER = "reminder"
    STUDY_REVIEW = "study_review"
    DECISION_FOLLOW_UP = "decision_follow_up"


class UrgencyLevel(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass(frozen=True)
class ContextState:
    now: datetime
    focus_mode: bool = False
    available_minutes: int = 60
    energy_level: str = "medium"
    active_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReminderItem:
    item_id: str
    title: str
    category: ReminderCategory
    due_at: datetime
    base_priority: float = 0.5
    estimated_minutes: int = 15
    tags: tuple[str, ...] = ()
    snoozed_until: datetime | None = None
    completed: bool = False
    repetition_count: int = 0
    decision_impact: float = 0.5
    required_energy: str = "medium"


@dataclass(frozen=True)
class RankedNudge:
    item: ReminderItem
    score: float
    urgency: UrgencyLevel
    reasons: tuple[str, ...] = field(default_factory=tuple)


class ProactiveReminderEngine:
    DEFAULT_CATEGORY_WEIGHTS: dict[ReminderCategory, float] = {
        ReminderCategory.DECISION_FOLLOW_UP: 1.15,
        ReminderCategory.REMINDER: 1.0,
        ReminderCategory.STUDY_REVIEW: 0.95,
    }

    def __init__(
        self,
        category_weights: dict[ReminderCategory, float] | None = None,
    ) -> None:
        self.category_weights = dict(self.DEFAULT_CATEGORY_WEIGHTS)
        if category_weights:
            self.category_weights.update(category_weights)

    @staticmethod
    def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
        return max(low, min(high, value))

    @staticmethod
    def _urgency_for_score(score: float) -> UrgencyLevel:
        if score >= 75.0:
            return UrgencyLevel.CRITICAL
        if score >= 55.0:
            return UrgencyLevel.HIGH
        if score >= 35.0:
            return UrgencyLevel.MEDIUM
        return UrgencyLevel.LOW

    def score_item(self, item: ReminderItem, context: ContextState) -> RankedNudge | None:
        if item.completed:
            return None
        if item.snoozed_until is not None and item.snoozed_until > context.now:
            return None

        reasons: list[str] = []
        base = self._clamp(item.base_priority) * 40.0
        score = base

        delta_minutes = (item.due_at - context.now).total_seconds() / 60.0
        if delta_minutes <= 0:
            overdue_bonus = 30.0 + min(20.0, abs(delta_minutes) / 15.0)
            score += overdue_bonus
            reasons.append("overdue")
        elif delta_minutes <= 60:
            soon_bonus = 20.0 * (1.0 - delta_minutes / 60.0)
            score += soon_bonus
            reasons.append("due_soon")
        elif delta_minutes <= 1440:
            score += 5.0 * (1.0 - delta_minutes / 1440.0)

        if item.category == ReminderCategory.STUDY_REVIEW and delta_minutes <= 0:
            score += min(10.0, max(0, item.repetition_count) * 2.0)
            reasons.append("study_review_due")
        elif item.category == ReminderCategory.DECISION_FOLLOW_UP:
            impact_bonus = self._clamp(item.decision_impact) * 15.0
            score += impact_bonus
            if impact_bonus >= 10.0:
                reasons.append("high_decision_impact")

        if item.tags and context.active_tags:
            if set(item.tags).intersection(context.active_tags):
                score += 8.0
                reasons.append("context_tag_match")

        if item.estimated_minutes <= context.available_minutes:
            score += 5.0
            reasons.append("fits_available_time")
        else:
            score -= 15.0
            reasons.append("exceeds_available_time")

        if item.required_energy == context.energy_level:
            score += 4.0
            reasons.append("energy_match")
        elif context.energy_level == "low" and item.required_energy == "high":
            score -= 10.0
            reasons.append("energy_mismatch")

        if context.focus_mode and delta_minutes > 0 and item.base_priority < 0.8:
            score -= 20.0
            reasons.append("deferred_by_focus_mode")

        weight = self.category_weights.get(item.category, 1.0)
        final_score = round(max(0.0, score * weight), 2)
        urgency = self._urgency_for_score(final_score)

        return RankedNudge(
            item=item,
            score=final_score,
            urgency=urgency,
            reasons=tuple(reasons),
        )

    def rank_nudges(
        self,
        items: Iterable[ReminderItem],
        context: ContextState,
        limit: int | None = None,
        min_score: float = 0.0,
    ) -> list[RankedNudge]:
        ranked: list[RankedNudge] = []
        for item in items:
            nudge = self.score_item(item, context)
            if nudge is not None and nudge.score >= min_score:
                ranked.append(nudge)

        ranked.sort(key=lambda n: (-n.score, n.item.due_at, n.item.item_id))
        if limit is not None:
            return ranked[: max(0, limit)]
        return ranked

    def select_next_nudge(
        self,
        items: Iterable[ReminderItem],
        context: ContextState,
    ) -> RankedNudge | None:
        ranked = self.rank_nudges(items, context, limit=1)
        return ranked[0] if ranked else None