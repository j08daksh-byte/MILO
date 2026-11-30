"""
MILO Core Self-Development Engine — Data Models & State Representations.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class ProposalStatus(str, Enum):
    DRAFT = "DRAFT"
    SYNTHESIZING = "SYNTHESIZING"
    TESTING = "TESTING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    MERGED = "MERGED"
    REJECTED = "REJECTED"
    ROLLED_BACK = "ROLLED_BACK"


class ObjectiveState(str, Enum):
    """Lifecycle states for autonomous self-development objectives."""
    RECEIVED = "RECEIVED"
    CONTEXT_RECONSTRUCTED = "CONTEXT_RECONSTRUCTED"
    INTROSPECTED = "INTROSPECTED"
    COUNCIL_DELIBERATING = "COUNCIL_DELIBERATING"
    PLAN_APPROVED = "PLAN_APPROVED"
    WORKSPACE_STAGED = "WORKSPACE_STAGED"
    IMPLEMENTATION_REQUESTED = "IMPLEMENTATION_REQUESTED"
    CLI_EXECUTION_STARTED = "CLI_EXECUTION_STARTED"
    CLI_EXECUTION_COMPLETED = "CLI_EXECUTION_COMPLETED"
    IMPLEMENTING = "IMPLEMENTING"  # General implementation phase
    VERIFICATION_PERFORMED = "VERIFICATION_PERFORMED"
    VERIFYING = "VERIFYING"  # General verification phase
    PROPOSAL_SUBMITTED = "PROPOSAL_SUBMITTED"
    AWAITING_FOUNDER_DECISION = "AWAITING_FOUNDER_DECISION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"


class IsolationMode(str, Enum):
    WORKTREE_ONLY = "WORKTREE_ONLY"               # Code-level isolation only; not an OS sandbox
    SUPERVISED_RESTRICTED = "SUPERVISED_RESTRICTED" # Worktree + filtered environment + coordinator safety
    WINDOWS_APPCONTAINER = "WINDOWS_APPCONTAINER" # Win32 AppContainer (0 capabilities) + JobObject + ACLs
    WINDOWS_SANDBOX = "WINDOWS_SANDBOX"           # Hardware-isolated Disposable VM (.wsb)
    CONTAINER_CLOUD = "CONTAINER_CLOUD"           # Ephemeral Linux container on remote host


@dataclass
class IsolationProfile:
    """Documents the active execution security boundary."""
    mode: IsolationMode
    is_os_sandbox_active: bool
    workspace_path: str
    host_os: str
    network_enabled: bool = False
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["mode"] = self.mode.value if isinstance(self.mode, IsolationMode) else str(self.mode)
        return d


@dataclass
class IntrospectionReport:
    """Represents a static and telemetry audit of MILO's codebase."""
    timestamp: str
    total_modules: int
    total_tests: int
    open_limitations: List[str]
    identified_gaps: List[str]
    recommended_actions: List[str]
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SelfDevProposal:
    """Structured proposal for self-improvement or refactoring."""
    proposal_id: str
    title: str
    description: str
    category: str
    target_files: List[str]
    diffs: Dict[str, str] = field(default_factory=dict)
    test_results: Dict[str, Any] = field(default_factory=dict)
    status: ProposalStatus = ProposalStatus.DRAFT
    isolation_profile: Optional[Dict[str, Any]] = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    founder_approved: bool = False
    founder_approved_at: Optional[str] = None
    founder_notes: Optional[str] = None
    red_lines_checked: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value if isinstance(self.status, ProposalStatus) else str(self.status)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SelfDevProposal:
        st = data.get("status", "DRAFT")
        return cls(
            proposal_id=data["proposal_id"],
            title=data["title"],
            description=data["description"],
            category=data.get("category", "REFACTOR"),
            target_files=data.get("target_files", []),
            diffs=data.get("diffs", {}),
            test_results=data.get("test_results", {}),
            status=ProposalStatus(st) if st in ProposalStatus.__members__ else ProposalStatus.DRAFT,
            isolation_profile=data.get("isolation_profile"),
            created_at=data.get("created_at", datetime.now(timezone.utc).isoformat()),
            founder_approved=data.get("founder_approved", False),
            founder_approved_at=data.get("founder_approved_at"),
            founder_notes=data.get("founder_notes"),
            red_lines_checked=data.get("red_lines_checked", False),
        )


@dataclass
class FounderInstruction:
    """Captures an approved directive or requirement from Daksh with source tracking."""
    instruction_id: str
    timestamp: str
    source: str
    directive: str
    category: str
    status: str = "ACTIVE"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SelfDevObjective:
    """Represents a high-level self-development objective assigned to MILO."""
    objective_id: str
    title: str
    description: str
    category: str = "AUTONOMOUS_IMPROVEMENT"
    constraints: List[str] = field(default_factory=list)
    acceptance_criteria: List[str] = field(default_factory=list)
    state: ObjectiveState = ObjectiveState.RECEIVED
    remediation_count: int = 0
    max_remediations: int = 3
    workspace_path: Optional[str] = None
    proposal_id: Optional[str] = None
    council_task_id: Optional[str] = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value if isinstance(self.state, ObjectiveState) else str(self.state)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SelfDevObjective":
        st = data.get("state", "RECEIVED")
        state_enum = ObjectiveState(st) if st in ObjectiveState.__members__ else ObjectiveState.RECEIVED
        return cls(
            objective_id=data["objective_id"],
            title=data["title"],
            description=data["description"],
            category=data.get("category", "AUTONOMOUS_IMPROVEMENT"),
            constraints=data.get("constraints", []),
            acceptance_criteria=data.get("acceptance_criteria", []),
            state=state_enum,
            remediation_count=data.get("remediation_count", 0),
            max_remediations=data.get("max_remediations", 3),
            workspace_path=data.get("workspace_path"),
            proposal_id=data.get("proposal_id"),
            council_task_id=data.get("council_task_id"),
            created_at=data.get("created_at", datetime.now(timezone.utc).isoformat()),
            updated_at=data.get("updated_at", datetime.now(timezone.utc).isoformat()),
            error=data.get("error"),
            metadata=data.get("metadata", {}),
        )


