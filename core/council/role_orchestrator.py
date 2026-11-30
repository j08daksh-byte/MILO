from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional


class ModelTier(str, Enum):
    """Supported model routing tiers."""

    TIER_1_DEFAULT = "tier_1_default"
    TIER_2_ESCALATION = "tier_2_escalation"
    TIER_3_CRITICAL = "tier_3_critical"
    FALLBACK_INDEPENDENT = "fallback_independent"


class CouncilRole(str, Enum):
    """Roles assigned within the orchestration council."""

    PRIMARY_SOLVER = "primary_solver"
    CRITIC_REVIEWER = "critic_reviewer"
    ARBITER = "arbiter"
    FALLBACK_AUDITOR = "fallback_auditor"


@dataclass(frozen=True)
class OrchestrationConfig:
    """Configuration thresholds and model mappings for RoleOrchestrator."""

    complexity_tier2_threshold: float = 0.5
    complexity_tier3_threshold: float = 0.85
    confidence_multi_model_threshold: float = 0.75
    multi_model_complexity_threshold: float = 0.65
    max_single_model_attempts: int = 2
    tier1_model: str = "gemini-3.8-flash-medium"
    tier2_model: str = "claude-sonnet-thinking"
    tier3_model: str = "claude-opus-thinking"
    fallback_model: str = "gpt-oss-120b-medium"

    def __post_init__(self) -> None:
        for field_name in (
            "complexity_tier2_threshold",
            "complexity_tier3_threshold",
            "confidence_multi_model_threshold",
            "multi_model_complexity_threshold",
        ):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{field_name} must be a numeric value")
            if not 0.0 <= float(value) <= 1.0:
                raise ValueError(f"{field_name} must be between 0.0 and 1.0")

        if self.complexity_tier2_threshold > self.complexity_tier3_threshold:
            raise ValueError(
                "complexity_tier2_threshold cannot exceed complexity_tier3_threshold"
            )

        if (
            isinstance(self.max_single_model_attempts, bool)
            or not isinstance(self.max_single_model_attempts, int)
            or self.max_single_model_attempts < 1
        ):
            raise ValueError("max_single_model_attempts must be an integer >= 1")


class RoleOrchestrator:
    """Role-Based Council Orchestrator & Single-vs-Multi Escalator."""

    def __init__(self, config: Optional[OrchestrationConfig] = None) -> None:
        self.config: OrchestrationConfig = config or OrchestrationConfig()
        self._assigned_models: Dict[str, str] = {}
        self._last_assignment_meta: Dict[str, Any] = {}

    @staticmethod
    def _validate_unit_interval(value: float, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a float between 0.0 and 1.0")
        numeric = float(value)
        if not 0.0 <= numeric <= 1.0:
            raise ValueError(f"{name} must be between 0.0 and 1.0")
        return numeric

    @staticmethod
    def _validate_attempt(attempt: int) -> int:
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            raise ValueError("attempt must be an integer >= 1")
        return attempt

    def should_use_multi_model(
        self, confidence_score: float, complexity: float
    ) -> bool:
        """Determine whether to escalate from single-model to multi-model council."""
        conf = self._validate_unit_interval(confidence_score, "confidence_score")
        comp = self._validate_unit_interval(complexity, "complexity")
        return (
            conf < self.config.confidence_multi_model_threshold
            or comp >= self.config.multi_model_complexity_threshold
        )

    def assign_roles(self, task_complexity: float, attempt: int) -> Dict[str, Any]:
        """Assign council roles and models based on complexity and attempt count."""
        complexity = self._validate_unit_interval(task_complexity, "task_complexity")
        attempt_num = self._validate_attempt(attempt)

        use_multi = (
            attempt_num > self.config.max_single_model_attempts
            or complexity >= self.config.multi_model_complexity_threshold
        )
        mode = "multi_model" if use_multi else "single_model"

        if complexity >= self.config.complexity_tier3_threshold or attempt_num >= 3:
            primary_model = self.config.tier3_model
        elif complexity >= self.config.complexity_tier2_threshold or attempt_num == 2:
            primary_model = self.config.tier2_model
        else:
            primary_model = self.config.tier1_model

        roles: Dict[str, str] = {
            CouncilRole.PRIMARY_SOLVER.value: primary_model,
        }

        if use_multi:
            if primary_model in (self.config.tier2_model, self.config.tier3_model):
                critic_model = self.config.fallback_model
            else:
                critic_model = self.config.tier2_model

            arbiter_model = (
                self.config.tier3_model
                if complexity >= self.config.complexity_tier3_threshold or attempt_num >= 3
                else self.config.tier2_model
            )

            roles[CouncilRole.CRITIC_REVIEWER.value] = critic_model
            roles[CouncilRole.ARBITER.value] = arbiter_model

            if complexity >= self.config.complexity_tier3_threshold or attempt_num >= 3:
                roles[CouncilRole.FALLBACK_AUDITOR.value] = self.config.fallback_model

        self._assigned_models = dict(roles)
        self._last_assignment_meta = {
            "mode": mode,
            "task_complexity": complexity,
            "attempt": attempt_num,
        }

        return {
            "mode": mode,
            "task_complexity": complexity,
            "attempt": attempt_num,
            "roles": dict(roles),
        }

    def get_assigned_models(self) -> Dict[str, str]:
        """Return a copy of the currently assigned role-to-model mapping."""
        return dict(self._assigned_models)

    def get_last_assignment_metadata(self) -> Dict[str, Any]:
        """Return metadata from the most recent role assignment."""
        return dict(self._last_assignment_meta)

    def reset(self) -> None:
        """Clear current role assignments and metadata."""
        self._assigned_models.clear()
        self._last_assignment_meta.clear()