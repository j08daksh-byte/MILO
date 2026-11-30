"""
MILO Core Self-Development Engine Package.
"""

from .attention import (
    AttentionCategory,
    AttentionSeverity,
    FounderAttentionItem,
    FounderAttentionQueue,
    LocalNotificationAdapter,
    ResolutionState,
)
from .engine import SelfDevelopmentEngine
from .gate import FounderApprovalGate, GateApprovalError, RedLineViolationError
from .introspection import CodebaseIntrospector
from .isolation import OSIsolationManager
from .models import (
    FounderInstruction,
    IntrospectionReport,
    IsolationMode,
    IsolationProfile,
    ObjectiveState,
    ProposalStatus,
    SelfDevObjective,
    SelfDevProposal,
)
from .promotion import SafePromotionManager
from .runner import (
    AutonomousSelfDevRunner,
    RemediationLimitExceededError,
    SecurityBoundaryViolationError,
    SelfDevRunnerError,
)
from .supervisor import (
    AutonomousDevSupervisor,
    MilestoneReport,
    MilestoneSpec,
    MilestoneState,
    SubtaskSpec,
)
from .workspace import (
    FileOwnershipLeaseError,
    TaskWorktree,
    TaskWorktreeManager,
    WorkspaceIsolationError,
    WorkspaceManager,
    WorktreeIsolationError,
)
from .worker_registry import (
    RecoveryClassification,
    WorkerJobRecord,
    WorkerJobRegistry,
    WorkerJobState,
)

__all__ = [
    "AutonomousDevSupervisor",
    "AutonomousSelfDevRunner",
    "AttentionCategory",
    "AttentionSeverity",
    "FounderAttentionItem",
    "FounderAttentionQueue",
    "LocalNotificationAdapter",
    "ResolutionState",
    "MilestoneReport",
    "MilestoneSpec",
    "MilestoneState",
    "SubtaskSpec",
    "SelfDevelopmentEngine",
    "CodebaseIntrospector",
    "WorkspaceManager",
    "WorkspaceIsolationError",
    "OSIsolationManager",
    "FounderApprovalGate",
    "SafePromotionManager",
    "RedLineViolationError",
    "GateApprovalError",
    "WorkerJobRegistry",
    "WorkerJobRecord",
    "WorkerJobState",
    "RecoveryClassification",
    "SelfDevProposal",
    "ProposalStatus",
    "SelfDevObjective",
    "ObjectiveState",
    "IntrospectionReport",
    "IsolationMode",
    "IsolationProfile",
    "FounderInstruction",
    "SelfDevRunnerError",
    "SecurityBoundaryViolationError",
    "RemediationLimitExceededError",
]
