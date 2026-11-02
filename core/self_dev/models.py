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


class IsolationMode(str, Enum):
    WORKTREE_ONLY = "WORKTREE_ONLY"               # Code-level isolation only; not an OS sandbox
    SUPERVISED_RESTRICTED = "SUPERVISED_RESTRICTED" # Worktree + filtered environment + coordinator safety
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

