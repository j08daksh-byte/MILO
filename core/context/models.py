"""
MILO Core Context Engine — Data Models and State Representations.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from ..paths import ACTIVE_WORKSPACE_ROOT


class DecisionCategory(str, Enum):
    ARCHITECTURE = "ARCHITECTURE"
    SECURITY = "SECURITY"
    FINANCIAL = "FINANCIAL"
    OPERATIONAL = "OPERATIONAL"
    GOVERNANCE = "GOVERNANCE"


class MilestoneStatus(str, Enum):
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    PROPOSED = "PROPOSED"
    BLOCKED = "BLOCKED"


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
    """
    Represents the single authoritative versioned record for runtime project state.
    Supports cryptographic integrity hashing, parent state hash chaining,
    provenance tracking, and explicit milestone lifecycle states.
    """
    project_id: str = "MILO-CORE"
    version: str = "2.1.0"
    schema_version: str = "2.1.0"
    state_sequence: int = 1
    last_updated: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    founder: str = "Daksh"
    current_milestone: str = "2.6"
    active_queue: str = "QUEUE_2.6.1A"
    milestone_status: str = "ACTIVE"
    completed_milestones: List[str] = field(default_factory=list)
    active_objective_id: Optional[str] = None
    objective_status: Optional[str] = None
    production_baseline_identifier: str = "PKG-M2.5-PROMOTION-20261103"
    workspace_root: str = ACTIVE_WORKSPACE_ROOT
    last_verified_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    provenance: Dict[str, Any] = field(default_factory=dict)
    integrity_hash: Optional[str] = None
    previous_state_hash: Optional[str] = None
    test_metrics: Dict[str, Any] = field(default_factory=dict)
    open_limitations: List[str] = field(default_factory=list)
    active_priorities: List[str] = field(default_factory=list)

    # Backward compatibility properties
    @property
    def active_milestone(self) -> str:
        return self.current_milestone

    @active_milestone.setter
    def active_milestone(self, value: str) -> None:
        self.current_milestone = value

    @property
    def state_hash(self) -> Optional[str]:
        return self.integrity_hash

    @state_hash.setter
    def state_hash(self, value: Optional[str]) -> None:
        self.integrity_hash = value

    @property
    def last_verified_update(self) -> str:
        return self.last_verified_at

    @last_verified_update.setter
    def last_verified_update(self, value: str) -> None:
        self.last_verified_at = value

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "project_id": self.project_id,
            "version": self.version,
            "schema_version": self.schema_version,
            "state_sequence": self.state_sequence,
            "last_updated": self.last_updated,
            "founder": self.founder,
            "current_milestone": self.current_milestone,
            "active_milestone": self.current_milestone,  # legacy compatibility
            "active_queue": self.active_queue,
            "milestone_status": self.milestone_status,
            "completed_milestones": list(self.completed_milestones),
            "active_objective_id": self.active_objective_id,
            "objective_status": self.objective_status,
            "production_baseline_identifier": self.production_baseline_identifier,
            "workspace_root": self.workspace_root,
            "last_verified_at": self.last_verified_at,
            "provenance": dict(self.provenance),
            "integrity_hash": self.integrity_hash,
            "state_hash": self.integrity_hash,  # legacy compatibility
            "previous_state_hash": self.previous_state_hash,
            "test_metrics": dict(self.test_metrics),
            "open_limitations": list(self.open_limitations),
            "active_priorities": list(self.active_priorities),
        }
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ProjectState:
        milestone = data.get("current_milestone") or data.get("active_milestone") or "2.6"
        hash_val = data.get("integrity_hash") or data.get("state_hash")
        completed = data.get("completed_milestones")
        if completed is None:
            if milestone == "2.6":
                completed = ["1.0", "1.5", "1.6", "1.7", "1.8", "1.8.1", "1.9", "2.0", "2.1", "2.5"]
            else:
                completed = ["1.0"]

        return cls(
            project_id=data.get("project_id", "MILO-CORE"),
            version=data.get("version", "2.1.0"),
            schema_version=data.get("schema_version", "2.1.0"),
            state_sequence=data.get("state_sequence", 1),
            last_updated=data.get("last_updated", datetime.now(timezone.utc).isoformat()),
            founder=data.get("founder", "Daksh"),
            current_milestone=milestone,
            active_queue=data.get("active_queue", "QUEUE_2.6.1A"),
            milestone_status=data.get("milestone_status", "ACTIVE"),
            completed_milestones=completed,
            active_objective_id=data.get("active_objective_id"),
            objective_status=data.get("objective_status"),
            production_baseline_identifier=data.get("production_baseline_identifier", "PKG-M2.5-PROMOTION-20261103"),
            workspace_root=data.get("workspace_root", ACTIVE_WORKSPACE_ROOT),
            last_verified_at=data.get("last_verified_at", datetime.now(timezone.utc).isoformat()),
            provenance=data.get("provenance", {}),
            integrity_hash=hash_val,
            previous_state_hash=data.get("previous_state_hash"),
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
    state_sequence: int = 1
    last_verified_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    provenance: Dict[str, Any] = field(default_factory=dict)
    is_state_verified: bool = True
    active_queue: str = "QUEUE_2.6.1A"
    integrity_hash: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
