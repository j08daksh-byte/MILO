"""
Typed Data Models for MILO Personal Assistant Workflow.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class ObjectivePriority(str, Enum):
    P0_CRITICAL = "P0"
    P1_HIGH = "P1"
    P2_MEDIUM = "P2"
    P3_LOW = "P3"


class ObjectiveStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    BLOCKED = "blocked"


class ObjectiveCategory(str, Enum):
    PERSONAL = "personal"
    VENTURE = "venture"
    TECHNICAL = "technical"
    EXECUTIVE = "executive"


@dataclass
class PersonalObjective:
    objective_id: str
    title: str
    description: str
    category: ObjectiveCategory = ObjectiveCategory.EXECUTIVE
    priority: ObjectivePriority = ObjectivePriority.P1_HIGH
    status: ObjectiveStatus = ObjectiveStatus.ACTIVE
    target_deadline: Optional[str] = None  # ISO-8601 string
    context_tags: List[str] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)  # list of objective_ids
    sub_milestones: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["category"] = self.category.value
        d["priority"] = self.priority.value
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> PersonalObjective:
        d = dict(data)
        if "category" in d:
            d["category"] = ObjectiveCategory(d["category"])
        if "priority" in d:
            d["priority"] = ObjectivePriority(d["priority"])
        if "status" in d:
            d["status"] = ObjectiveStatus(d["status"])
        return cls(**d)


class ReminderSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"
    OVERDUE = "overdue"


@dataclass
class ReminderItem:
    reminder_id: str
    title: str
    target_deadline: str  # ISO-8601 string
    severity: ReminderSeverity = ReminderSeverity.INFO
    objective_id: Optional[str] = None
    notified: bool = False
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ReminderItem:
        d = dict(data)
        if "severity" in d:
            d["severity"] = ReminderSeverity(d["severity"])
        return cls(**d)


@dataclass
class FounderDecisionItem:
    decision_id: str
    proposal_id: str
    title: str
    summary: str
    impact_analysis: str
    recommended_action: str
    options: List[str]  # e.g. ["APPROVE", "REJECT", "REVISE"]
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class RadarOpportunity:
    opportunity_id: str
    title: str
    category: str
    description: str
    source_citation: str
    strategic_value: str
    feasibility_score: float  # 0.0 to 1.0
    estimated_effort: str     # e.g. "Low (1-2 days)", "Medium"
    confidence: float         # 0.0 to 1.0


class BlockerType(str, Enum):
    MISSING_INFORMATION = "missing_information"
    CONTRADICTION = "contradiction"
    DEPENDENCY_BLOCKED = "dependency_blocked"


@dataclass
class DetectedBlocker:
    blocker_id: str
    blocker_type: BlockerType
    target_id: str           # e.g. objective_id or task_id
    headline: str
    description: str
    remediation_advice: str
    severity: str = "high"


@dataclass
class PrioritizedTask:
    task_id: str
    title: str
    objective_id: Optional[str]
    score: float
    urgency_score: float
    importance_score: float
    readiness_score: float
    recommended_action: str
    blockers: List[str] = field(default_factory=list)


@dataclass
class ExecutiveBriefing:
    briefing_date: str
    generated_at: str
    headline: str
    system_status: Dict[str, Any]
    soak_telemetry: Dict[str, Any]
    top_priorities: List[PrioritizedTask]
    pending_decisions: List[FounderDecisionItem]
    urgent_reminders: List[ReminderItem]
    radar_opportunities: List[RadarOpportunity]
    active_blockers: List[DetectedBlocker]
    markdown_content: str


@dataclass
class NeglectedObjective:
    objective_id: str
    title: str
    category: str
    priority: str
    days_inactive: float
    reasons: List[str]
    recommended_remedy: str
    severity: str = "warning"  # "warning", "critical"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DailyActionPlan:
    plan_date: str
    generated_at: str
    p0_critical_actions: List[Dict[str, Any]]
    p1_high_priority_actions: List[Dict[str, Any]]
    neglected_objectives: List[NeglectedObjective]
    urgent_reminders: List[Dict[str, Any]]
    pending_decisions: List[Dict[str, Any]]
    suggested_time_blocks: List[Dict[str, Any]]
    confidence_score: float = 1.0
    verified_facts: List[str] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["neglected_objectives"] = [
            n.to_dict() if isinstance(n, NeglectedObjective) else n for n in self.neglected_objectives
        ]
        return d

