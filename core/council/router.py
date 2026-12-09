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

    def select_task_based_provider_plan(
        self,
        *,
        task_type: str,
        complexity: TaskComplexity = TaskComplexity.SIMPLE,
        eligible_providers: Optional[Dict[str, Dict[str, Any]]] = None,
        cooldown_until_by_provider: Optional[Dict[str, float]] = None,
        now_ts: Optional[float] = None,
        high_priority: bool = False,
        sensitive_code: bool = False,
    ) -> Dict[str, Any]:
        """
        Task-based free-first provider routing with automatic fallback shifting & refill auto-resume:
        - Deterministic tasks spend 0 AI tokens.
        - Routine/research tasks prefer Groq ZDR / low-effort Gemini / free APIs to preserve high-tier coding quota.
        - High-priority coding/architecture tasks route to Antigravity Medium/High -> Codex -> Groq fallback.
        - When all eligible providers hit 429 cooldown, schedules earliest refill auto-resume timestamp.
        """
        import time as _time
        from datetime import datetime, timezone

        now_val = float(_time.time() if now_ts is None else now_ts)
        low_task = str(task_type or "").strip().lower()

        if low_task in ("deterministic", "reminders", "schedule", "file_ops", "local_automation"):
            return {
                "status": "DETERMINISTIC_ZERO_TOKEN",
                "provider": None,
                "model": None,
                "estimated_tokens": 0,
                "cost_usd": 0.0,
                "auto_shifted": False,
                "auto_resume_scheduled": False,
            }

        # Task-based provider & model preference ladders (strictly $0.00 free-tier providers)
        if high_priority or complexity == TaskComplexity.COMPLEX:
            ladder = [
                ("antigravity", "gemini-4-hydrogen-high" if high_priority else "gemini-4-hydrogen-medium"),
                ("codex", "gpt-6-luna"),
                ("groq", "openai/gpt-oss-120b"),
            ]
        elif complexity == TaskComplexity.MODERATE or low_task in ("coding", "website_build", "debugging"):
            ladder = [
                ("antigravity", "gemini-4-hydrogen-medium"),
                ("codex", "gpt-6-luna"),
                ("groq", "qwen/qwen3.8-27b"),
                ("openrouter", "meta-llama/llama-3.3-70b-instruct:free"),
            ]
        else:
            # Routine chat / research / cold-email drafting saves Antigravity high-tier coding quota
            ladder = [
                ("groq", "openai/gpt-oss-120b"),
                ("antigravity", "gemini-4-hydrogen-low"),
                ("codex", "gpt-6-luna"),
                ("gemini_api", "gemini-2.5-flash"),
                ("openrouter", "meta-llama/llama-3.3-70b-instruct:free"),
                ("ollama", "llama3.2:3b"),
            ]

        prov_map = eligible_providers or {}
        cooldowns = cooldown_until_by_provider or {}
        cooldown_resets: List[float] = []
        skipped: List[Dict[str, str]] = []

        for idx, (prov, mod) in enumerate(ladder):
            p_info = prov_map.get(prov)
            if eligible_providers is not None:
                if not isinstance(p_info, dict) or not p_info.get("eligible"):
                    skipped.append({"provider": prov, "reason": "not_eligible"})
                    continue
                if sensitive_code and p_info.get("may_train_on_free_tier"):
                    skipped.append({"provider": prov, "reason": "blocked_sensitive_free_tier_training"})
                    continue

            reset_at = cooldowns.get(prov)
            if reset_at is not None and float(reset_at) > now_val:
                cooldown_resets.append(float(reset_at))
                skipped.append({"provider": prov, "reason": "cooldown_429"})
                continue

            return {
                "status": "PROVIDER_SELECTED",
                "provider": prov,
                "model": mod,
                "cost_usd": 0.0,
                "auto_shifted": idx > 0 or len(skipped) > 0,
                "skipped_providers": skipped,
                "auto_resume_scheduled": False,
            }

        if cooldown_resets:
            earliest = min(cooldown_resets)
            resume_iso = datetime.fromtimestamp(earliest, tz=timezone.utc).isoformat()
            return {
                "status": "COOLDOWN_AUTO_RESUME_SCHEDULED",
                "provider": None,
                "model": None,
                "cost_usd": 0.0,
                "auto_shifted": False,
                "skipped_providers": skipped,
                "auto_resume_scheduled": True,
                "resume_at_epoch": earliest,
                "resume_at_iso": resume_iso,
            }

        return {
            "status": "NO_ELIGIBLE_FREE_PROVIDER",
            "provider": None,
            "model": None,
            "cost_usd": 0.0,
            "auto_shifted": False,
            "skipped_providers": skipped,
            "auto_resume_scheduled": False,
        }

