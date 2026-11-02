"""
MILO Core Self-Development Engine Package.
"""

from .engine import SelfDevelopmentEngine
from .gate import FounderApprovalGate, GateApprovalError, RedLineViolationError
from .introspection import CodebaseIntrospector
from .isolation import OSIsolationManager
from .models import (
    FounderInstruction,
    IntrospectionReport,
    IsolationMode,
    IsolationProfile,
    ProposalStatus,
    SelfDevProposal,
)
from .workspace import WorkspaceIsolationError, WorkspaceManager

__all__ = [
    "SelfDevelopmentEngine",
    "CodebaseIntrospector",
    "WorkspaceManager",
    "WorkspaceIsolationError",
    "OSIsolationManager",
    "FounderApprovalGate",
    "RedLineViolationError",
    "GateApprovalError",
    "SelfDevProposal",
    "ProposalStatus",
    "IntrospectionReport",
    "IsolationMode",
    "IsolationProfile",
    "FounderInstruction",
]

