"""
MILO Core Council — Data Models and Representations.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class CouncilRole(str, Enum):
    CHAIRMAN = "CHAIRMAN"
    PROPOSER = "PROPOSER"
    CHALLENGER = "CHALLENGER"
    ARBITRATOR = "ARBITRATOR"


class CouncilTier(str, Enum):
    TIER_1_DEFAULT = "tier_1_default"
    TIER_2_ADVANCED = "tier_2_advanced_reasoning"
    TIER_3_CRITICAL = "tier_3_critical_escalation"
    INDEPENDENT_FALLBACK = "independent_reviewer_fallback"


class TaskComplexity(str, Enum):
    SIMPLE = "SIMPLE"
    MODERATE = "MODERATE"
    COMPLEX = "COMPLEX"


class DeliberationOutcome(str, Enum):
    FULL_COUNCIL_SUCCESS = "FULL_COUNCIL_SUCCESS"
    DEGRADED_COUNCIL = "DEGRADED_COUNCIL"
    SINGLE_MODEL_FALLBACK = "SINGLE_MODEL_FALLBACK"
    DELIBERATION_FAILED = "DELIBERATION_FAILED"


class VerificationStatus(str, Enum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    UNVERIFIED = "UNVERIFIED"
    NOT_REQUIRED = "NOT_REQUIRED"
    ERROR = "ERROR"


class CouncilError(Exception):
    """Base exception for council operations."""
    pass


class InvalidModelError(CouncilError):
    """Raised when an unknown or unverified model identifier is requested."""
    pass


class ModelRoutingError(CouncilError):
    """Raised when model escalation or execution fails."""
    pass


class QuotaWarningError(CouncilError):
    """Raised when rolling consumption exceeds safe thresholds."""
    pass


@dataclass
class ModelUsageEntry:
    """Individual invocation usage recorded in the rolling ledger."""
    timestamp: str
    model_id: str
    tier: str
    task_id: str
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    cache_read_tokens: int
    total_tokens: int
    duration_seconds: float
    success: bool
    conversation_id: Optional[str] = None
    error: Optional[str] = None
    invocation_id: Optional[str] = None
    usage_source: str = "cli_reported"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ModelUsageEntry:
        clean = dict(data)
        clean.setdefault("invocation_id", None)
        clean.setdefault("usage_source", "cli_reported")
        return cls(**clean)


@dataclass
class DebateContribution:
    """Individual model contribution within a dialectic round."""
    role: CouncilRole
    model_id: str
    round_number: int
    content: str
    concrete_evidence: List[str] = field(default_factory=list)
    identified_risks: List[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    tokens_used: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["role"] = self.role.value if isinstance(self.role, CouncilRole) else str(self.role)
        return d


@dataclass
class DebateRound:
    """A complete dialectic round exchange."""
    round_number: int
    proposer_contribution: DebateContribution
    challenger_contribution: Optional[DebateContribution] = None
    rebuttal_contribution: Optional[DebateContribution] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "round_number": self.round_number,
            "proposer_contribution": self.proposer_contribution.to_dict(),
            "challenger_contribution": self.challenger_contribution.to_dict() if self.challenger_contribution else None,
            "rebuttal_contribution": self.rebuttal_contribution.to_dict() if self.rebuttal_contribution else None,
        }


@dataclass
class DissentRecord:
    """Preserved point of contention where models disagreed."""
    topic: str
    proposer_stance: str
    challenger_stance: str
    empirical_test_result: Optional[str] = None
    unresolved_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CouncilDossier:
    """Consolidated record of a council deliberation and outcome."""
    task_id: str
    complexity: TaskComplexity
    synthesized_recommendation: str
    consensus_reached: bool
    uncertainty_score: int  # 1 (Absolute certainty) to 5 (High ambiguity)
    rounds: List[DebateRound] = field(default_factory=list)
    dissents: List[DissentRecord] = field(default_factory=list)
    deliberation_outcome: DeliberationOutcome = DeliberationOutcome.FULL_COUNCIL_SUCCESS
    verification_status: VerificationStatus = VerificationStatus.NOT_REQUIRED
    empirical_verification_passed: bool = False
    empirical_test_output: str = ""
    total_tokens_burned: int = 0
    total_duration_seconds: float = 0.0
    founder_approval_required: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["complexity"] = self.complexity.value if isinstance(self.complexity, TaskComplexity) else str(self.complexity)
        d["deliberation_outcome"] = self.deliberation_outcome.value if isinstance(self.deliberation_outcome, DeliberationOutcome) else str(self.deliberation_outcome)
        d["verification_status"] = self.verification_status.value if isinstance(self.verification_status, VerificationStatus) else str(self.verification_status)
        d["rounds"] = [r.to_dict() for r in self.rounds]
        d["dissents"] = [ds.to_dict() for ds in self.dissents]
        return d

