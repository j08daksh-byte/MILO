"""
MILO Core Context Engine — Data Models and State Representations.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class DecisionCategory(str, Enum):
    ARCHITECTURE = "ARCHITECTURE"
    SECURITY = "SECURITY"
    FINANCIAL = "FINANCIAL"
    OPERATIONAL = "OPERATIONAL"
    GOVERNANCE = "GOVERNANCE"


@dataclass
class DecisionRecord:
    """Represents an Architecture or Business Decision Record (ADR/BDR)."""
    decision_id: str
    timestamp: str
    title: str
    category: DecisionCategory
    proposer: str
    context: str
    decision: str
    rationale: str
    alternatives_considered: List[Dict[str, str]] = field(default_factory=list)
    founder_approved: bool = True
    supersedes: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["category"] = self.category.value if isinstance(self.category, DecisionCategory) else str(self.category)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> DecisionRecord:
        cat = data.get("category", "ARCHITECTURE")
        return cls(
            decision_id=data["decision_id"],
            timestamp=data["timestamp"],
            title=data["title"],
            category=DecisionCategory(cat) if cat in DecisionCategory.__members__ else DecisionCategory.ARCHITECTURE,
            proposer=data.get("proposer", "Antigravity Lead"),
            context=data.get("context", ""),
            decision=data["decision"],
            rationale=data.get("rationale", ""),
            alternatives_considered=data.get("alternatives_considered", []),
            founder_approved=data.get("founder_approved", True),
            supersedes=data.get("supersedes"),
            metadata=data.get("metadata", {}),
        )


@dataclass
class ProjectState:
    """Represents the single source of truth for runtime project state."""
    version: str
    last_updated: str
    founder: str
    active_milestone: str
    milestone_status: str
    workspace_root: str
    test_metrics: Dict[str, Any] = field(default_factory=dict)
    open_limitations: List[str] = field(default_factory=list)
    active_priorities: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ProjectState:
        return cls(
            version=data.get("version", "1.0.0"),
            last_updated=data.get("last_updated", datetime.now(timezone.utc).isoformat()),
            founder=data.get("founder", "Daksh"),
            active_milestone=data.get("active_milestone", "1.9"),
            milestone_status=data.get("milestone_status", "ACTIVE"),
            workspace_root=data.get("workspace_root", r"E:\MILO"),
            test_metrics=data.get("test_metrics", {}),
            open_limitations=data.get("open_limitations", []),
            active_priorities=data.get("active_priorities", []),
        )


@dataclass
class SessionReconstruction:
    """Complete executive context reconstructed on cold start or restart."""
    founder_name: str
    workspace_root: str
    active_milestone: str
    milestone_status: str
    master_vision_summary: str
    verified_invariants: List[str]
    recent_decisions: List[Dict[str, Any]]
    unfinished_tasks: List[Dict[str, Any]]
    open_limitations: List[str]
    next_actions: List[str]
    reconstructed_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

