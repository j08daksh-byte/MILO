"""
MILO Core Council — Model Router & Provider CLI Flag Formatter.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from .models import CouncilRole, CouncilTier, InvalidModelError, TaskComplexity

logger = logging.getLogger("milo.council.router")


class ModelRouter:
    """
    Manages model registration, tier mapping, capability escalation,
    and provider-specific CLI flag formatting.
    """

    # Verified agy model registry from empirical CLI audit (post-Nov-30-2026 supported lineup)
    VERIFIED_MODELS = {
        "gemini-4-hydrogen-medium": {
            "tier": CouncilTier.TIER_1_DEFAULT,
            "display_name": "Gemini 4 Hydrogen (Medium)",
            "supports_effort": True,
            "default_effort": "medium",
            "family": "google",
        },
        "gemini-4-hydrogen-low": {
            "tier": CouncilTier.TIER_1_DEFAULT,
            "display_name": "Gemini 4 Hydrogen (Low)",
            "supports_effort": True,
            "default_effort": "low",
            "family": "google",
        },
        "gemini-4-hydrogen-high": {
            "tier": CouncilTier.TIER_2_ADVANCED,
            "display_name": "Gemini 4 Hydrogen (High)",
            "supports_effort": True,
            "default_effort": "high",
            "family": "google",
        },
        "gemini-4-hydrogen-xhigh": {
            "tier": CouncilTier.TIER_3_CRITICAL,
            "display_name": "Gemini 4 Hydrogen (XHigh)",
            "supports_effort": True,
            "default_effort": "xhigh",
            "family": "google",
        },
    }

    DEFAULT_MODEL = "gemini-4-hydrogen-medium"
    LOW_EFFORT_MODEL = "gemini-4-hydrogen-low"
    PROPOSER_MODEL = "gemini-4-hydrogen-high"
    CHALLENGER_MODEL = "gemini-4-hydrogen-high"
    CHALLENGER_FALLBACK_MODEL = "gemini-4-hydrogen-xhigh"
    ARBITRATOR_MODEL = "gemini-4-hydrogen-xhigh"

    def __init__(self, default_model: Optional[str] = None):
        self.default_model = default_model or self.DEFAULT_MODEL
        self.validate_model(self.default_model)

    def validate_model(self, model_id: str) -> None:
        """Validate that a model identifier is known and empirically verified."""
        if not model_id or not isinstance(model_id, str):
            raise InvalidModelError(f"Model identifier must be a non-empty string; got {repr(model_id)}")
        if model_id not in self.VERIFIED_MODELS:
            valid = list(self.VERIFIED_MODELS.keys())
            raise InvalidModelError(
                f"Unknown model identifier '{model_id}'. Verified models are: {valid}"
            )

    def get_tier(self, model_id: str) -> CouncilTier:
        """Get the CouncilTier assigned to a model identifier."""
        self.validate_model(model_id)
        return self.VERIFIED_MODELS[model_id]["tier"]

    def resolve_model_for_role(
        self,
        role: CouncilRole,
        complexity: TaskComplexity = TaskComplexity.COMPLEX,
        fallback: bool = False,
    ) -> str:
        """
        Determine the appropriate model identifier for a council role.
        Never silently switches; follows explicit governance hierarchy.
        """
        if role == CouncilRole.CHAIRMAN:
            return self.default_model

        if role == CouncilRole.PROPOSER:
            if complexity == TaskComplexity.SIMPLE:
                return self.default_model
            return self.PROPOSER_MODEL

        if role == CouncilRole.CHALLENGER:
            if fallback:
                return self.CHALLENGER_FALLBACK_MODEL
            return self.CHALLENGER_MODEL

        if role == CouncilRole.ARBITRATOR:
            return self.ARBITRATOR_MODEL

        return self.default_model

    def build_cli_kwargs(
        self,
        model_id: str,
        effort: Optional[str] = None,
        disable_slash_commands: bool = True,
    ) -> Dict[str, Any]:
        """
        Build keyword arguments for AntigravityAdapter.execute_prompt.
        Strictly enforces provider-specific syntax rules:
        - Gemini: passes --effort if supported.
        - Claude & GPT-OSS: strictly omits --effort to avoid fatal exit code 1.
        """
        self.validate_model(model_id)
        model_meta = self.VERIFIED_MODELS[model_id]

        kwargs: Dict[str, Any] = {
            "model": model_id,
            "disable_slash_commands": disable_slash_commands,
        }

        if model_meta["supports_effort"]:
            # Only provide effort if supported
            eff = effort or model_meta.get("default_effort")
            if eff:
                kwargs["effort"] = eff
        else:
            # Strictly omit effort flag for Claude and GPT-OSS
            kwargs["effort"] = None

        return kwargs

    def should_escalate(
        self,
        task_prompt: str,
        requires_multi_file: bool = False,
        residual_uncertainty: int = 1,
        consequential: bool = False,
    ) -> TaskComplexity:
        """
        Determine task complexity and whether multi-model escalation is justified.
        Simple tasks use one model (Tier 1).
        Complex / consequential tasks escalate to dialectic deliberation.
        """
        if consequential or residual_uncertainty >= 4:
            return TaskComplexity.COMPLEX
        if requires_multi_file or residual_uncertainty >= 3:
            return TaskComplexity.MODERATE

        prompt_lower = task_prompt.lower()
        complex_keywords = [
            "architecture", "refactor", "security audit", "vulnerability",
            "deadlock", "consensus", "race condition", "protocol design"
        ]
        if any(kw in prompt_lower for kw in complex_keywords):
            return TaskComplexity.COMPLEX

        return TaskComplexity.SIMPLE

