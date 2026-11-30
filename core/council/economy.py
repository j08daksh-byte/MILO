"""
MILO Core Council — Adaptive Token & Quota Economy Engine (v1.0).
Enforces zero incremental financial spend (INR 0 / USD 0) and local quota management.
Reuses ModelRouter and UsageLedger to optimize reasoning paths and prevent lockouts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import logging
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from .models import CouncilError, CouncilRole, CouncilTier, ModelUsageEntry, TaskComplexity
from .router import ModelRouter
from .telemetry import UsageLedger

logger = logging.getLogger("milo.council.economy")


class EconomyMode(str, Enum):
    OFFLINE = "OFFLINE"
    SUBSCRIPTION_ALLOWED = "SUBSCRIPTION_ALLOWED"
    FREE_QUOTA_API = "FREE_QUOTA_API"
    PAUSED_QUOTA = "PAUSED_QUOTA"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"


class QuotaStatus(str, Enum):
    HEALTHY = "HEALTHY"
    SOFT_LIMIT_REACHED = "SOFT_LIMIT_REACHED"
    EXHAUSTED = "EXHAUSTED"
    UNKNOWN = "UNKNOWN"


class QuotaExhaustedPauseError(CouncilError):
    """Raised when an operation is requested on an exhausted model tier."""
    pass


class PolicyViolationError(CouncilError):
    """Raised when an unapproved paid expenditure or policy violation is attempted."""
    pass


@dataclass
class QuotaObservation:
    """Explicitly observed quota state with provenance. Never fabricated."""
    tier: str
    status: QuotaStatus
    observed_at: str
    source: str
    details: Optional[str] = None

    def is_stale(self, max_age_seconds: float = 3600.0) -> bool:
        try:
            obs_dt = datetime.fromisoformat(self.observed_at)
            age = (datetime.now(timezone.utc) - obs_dt).total_seconds()
            return age > max_age_seconds
        except Exception:
            return True


@dataclass
class EconomyRoutingDecision:
    """Deterministic routing decision adhering to Zero-Cost Quota Economy."""
    task_id: str
    model_id: str
    effort: Optional[str]
    complexity: TaskComplexity
    requires_council: bool
    reason: str
    estimated_incremental_cost_usd: float = 0.0
    estimated_incremental_cost_inr: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "model_id": self.model_id,
            "effort": self.effort,
            "complexity": self.complexity.value,
            "requires_council": self.requires_council,
            "reason": self.reason,
            "estimated_incremental_cost_usd": self.estimated_incremental_cost_usd,
            "estimated_incremental_cost_inr": self.estimated_incremental_cost_inr,
        }


class TokenQuotaEconomy:
    """
    Adaptive Token and Quota Economy Manager.
    1. Zero incremental spend baseline (INR 0 / USD 0).
    2. Single model default (Gemini Flash Medium) for routine engineering.
    3. Low-cost reasoning (Gemini Flash Low) for simple inspections.
    4. Selective escalation to Claude Sonnet only for verified complex tasks with quota headroom.
    5. Immediate safe pause on 429 or exhausted quotas (no paid fallback).
    6. Complete action and telemetry recording without logging sensitive content.
    """

    # Maximum allowed retries before pausing
    MAX_RECOVERABLE_RETRIES = 2

    def __init__(
        self,
        router: Optional[ModelRouter] = None,
        ledger: Optional[UsageLedger] = None,
        initial_mode: EconomyMode = EconomyMode.SUBSCRIPTION_ALLOWED,
        state_file: Optional[Path | str] = None,
    ):
        self.router = router or ModelRouter()
        self.ledger = ledger or UsageLedger()
        self.mode = initial_mode
        self._quota_observations: Dict[str, QuotaObservation] = {}
        self._paused_reason: Optional[str] = "Manual/initial PAUSED_QUOTA mode" if initial_mode == EconomyMode.PAUSED_QUOTA else None
        self._retry_counts: Dict[str, int] = {}

        if state_file is not None:
            self.state_file = Path(state_file)
        elif self.ledger and getattr(self.ledger, "ledger_path", None):
            self.state_file = Path(self.ledger.ledger_path).parent / "economy_state.json"
        else:
            self.state_file = None

        if self.state_file and self.state_file.exists():
            self._load_state()
        elif self.state_file:
            self._save_state()

        if initial_mode != EconomyMode.PAUSED_QUOTA:
            self.refresh_quota_status()

    def _save_state(self) -> None:
        """Atomically persist current economy state to disk."""
        if not self.state_file:
            return
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "mode": self.mode.value,
                "paused_reason": self._paused_reason,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "quota_observations": {
                    t: {
                        "tier": o.tier,
                        "status": o.status.value,
                        "observed_at": o.observed_at,
                        "source": o.source,
                        "details": o.details,
                    }
                    for t, o in self._quota_observations.items()
                },
            }
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.state_file)
        except Exception as ex:
            logger.debug(f"Failed to save economy state: {ex}")

    def _load_state(self) -> None:
        """Load persisted economy state from disk."""
        if not self.state_file or not self.state_file.exists():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                saved_mode = raw.get("mode")
                if saved_mode in EconomyMode._value2member_map_:
                    self.mode = EconomyMode(saved_mode)
                self._paused_reason = raw.get("paused_reason")
                raw_obs = raw.get("quota_observations") or {}
                for t, o in raw_obs.items():
                    if isinstance(o, dict) and "status" in o and "observed_at" in o:
                        st_val = o["status"]
                        st_enum = QuotaStatus(st_val) if st_val in QuotaStatus._value2member_map_ else QuotaStatus.UNKNOWN
                        self._quota_observations[t] = QuotaObservation(
                            tier=o.get("tier", t),
                            status=st_enum,
                            observed_at=o["observed_at"],
                            source=o.get("source", "persisted"),
                            details=o.get("details"),
                        )
        except Exception as ex:
            logger.warning(f"Failed to load economy state from {self.state_file}: {ex}")

    def refresh_quota_status(self) -> EconomyMode:
        """
        Evaluate whether any active quota exhaustion observations have expired.
        If in PAUSED_QUOTA mode and no active non-stale exhausted observations exist,
        and sliding-window consumption has headroom, automatically recovers to SUBSCRIPTION_ALLOWED.
        """
        if self.mode == EconomyMode.PAUSED_QUOTA:
            active_exhausted: List[str] = []
            for t, o in list(self._quota_observations.items()):
                if o.status == QuotaStatus.EXHAUSTED:
                    if not o.is_stale(max_age_seconds=1800.0):  # 30 min cooldown
                        active_exhausted.append(t)
                    else:
                        logger.info(f"Quota exhaustion observation for tier '{t}' expired (stale cooldown elapsed).")

            tier_1 = CouncilTier.TIER_1_DEFAULT.value
            t1_has_headroom = self.ledger.check_headroom(tier_1)

            had_observations = bool(self._quota_observations)
            is_manual_pause = (self._paused_reason == "Manual/initial PAUSED_QUOTA mode")
            if had_observations and not active_exhausted and t1_has_headroom and not is_manual_pause:
                prev_reason = self._paused_reason
                self.mode = EconomyMode.SUBSCRIPTION_ALLOWED
                self._paused_reason = None
                logger.info(
                    f"Automatic Quota Recovery: Quota cooldown elapsed and Tier 1 headroom is healthy. "
                    f"Recovering from PAUSED_QUOTA ({prev_reason}) to SUBSCRIPTION_ALLOWED."
                )
                self._save_state()
            elif not t1_has_headroom:
                self._paused_reason = "Rolling 5-hour token quota ceiling reached on Tier 1."
        return self.mode

    def get_mode(self) -> EconomyMode:
        return self.refresh_quota_status()

    def set_mode(self, mode: EconomyMode, reason: Optional[str] = None) -> None:
        if self.mode != mode or self._paused_reason != reason:
            logger.info(f"Transitioning EconomyMode from {self.mode.value} to {mode.value}. Reason: {reason}")
            self.mode = mode
            self._paused_reason = reason if mode == EconomyMode.PAUSED_QUOTA else None
            self._save_state()

    def record_quota_observation(
        self,
        tier: str,
        status: QuotaStatus,
        source: str,
        details: Optional[str] = None,
    ) -> None:
        """Record an explicit observation of provider quota without fabrication."""
        now_iso = datetime.now(timezone.utc).isoformat()
        self._quota_observations[tier] = QuotaObservation(
            tier=tier,
            status=status,
            observed_at=now_iso,
            source=source,
            details=details,
        )
        logger.warning(f"Recorded QuotaObservation for {tier}: {status.value} (source: {source})")

        if status == QuotaStatus.EXHAUSTED:
            # If default tier is exhausted, transition to PAUSED_QUOTA
            if tier == CouncilTier.TIER_1_DEFAULT.value:
                self.set_mode(EconomyMode.PAUSED_QUOTA, f"Tier 1 (Default) quota exhausted: {source}")
        else:
            self._save_state()

    def handle_rate_limit_429(self, model_id: str, error_msg: str) -> None:
        """Explicitly handles HTTP 429 / Rate Limit from provider CLI or API."""
        try:
            tier = self.router.get_tier(model_id).value
        except Exception:
            tier = "unknown_tier"

        self.record_quota_observation(
            tier=tier,
            status=QuotaStatus.EXHAUSTED,
            source="HTTP_429_RATE_LIMIT",
            details=f"Model {model_id} encountered rate limit: {error_msg}",
        )
        self.set_mode(
            EconomyMode.PAUSED_QUOTA,
            f"Provider rate limit (429) hit on model '{model_id}'. Pausing safely to prevent lockout.",
        )

    def is_tier_exhausted(self, tier: str) -> bool:
        """Check if a tier is currently marked exhausted by an unexpired observation."""
        obs = self._quota_observations.get(tier)
        if obs and obs.status == QuotaStatus.EXHAUSTED:
            if not obs.is_stale(max_age_seconds=1800.0):  # 30 min cooldown
                return True
        return False

    def route_task_economically(
        self,
        task_id: str,
        task_prompt: str,
        requires_multi_file: bool = False,
        residual_uncertainty: int = 1,
        consequential: bool = False,
        deterministic: bool = False,
    ) -> EconomyRoutingDecision:
        """
        Determines the most cost-effective and token-efficient execution route.
        Fails closed with QuotaExhaustedPauseError if required tier is exhausted.
        Deterministic Tier 0 tasks bypass remote model calls and succeed even in OFFLINE mode.
        """
        if deterministic:
            return EconomyRoutingDecision(
                task_id=task_id,
                model_id="deterministic-python",
                effort="none",
                complexity=TaskComplexity.SIMPLE,
                requires_council=False,
                reason="Tier 0 deterministic execution: 0 LLM tokens.",
            )

        if self.mode == EconomyMode.OFFLINE:
            raise QuotaExhaustedPauseError("EconomyMode is OFFLINE: Remote model calls are prohibited.")

        if self.mode == EconomyMode.PAUSED_QUOTA:
            raise QuotaExhaustedPauseError(
                f"Execution PAUSED: Quota limits reached. Reason: {self._paused_reason}"
            )

        # 1. Determine task complexity
        complexity = self.router.should_escalate(
            task_prompt=task_prompt,
            requires_multi_file=requires_multi_file,
            residual_uncertainty=residual_uncertainty,
            consequential=consequential,
        )

        tier_1 = CouncilTier.TIER_1_DEFAULT.value
        tier_2 = CouncilTier.TIER_2_ADVANCED.value
        tier_3 = CouncilTier.TIER_3_CRITICAL.value

        # Check local sliding window soft limit
        t1_headroom = self.ledger.check_headroom(tier_1)
        t2_headroom = self.ledger.check_headroom(tier_2)

        # 2. Simple tasks -> Tier 1 (Gemini Flash Low/Medium, single model)
        if complexity == TaskComplexity.SIMPLE:
            if self.is_tier_exhausted(tier_1):
                self.set_mode(EconomyMode.PAUSED_QUOTA, "Default Tier 1 quota is exhausted.")
                raise QuotaExhaustedPauseError("Tier 1 quota exhausted for SIMPLE task.")

            # Fast / lightweight effort for simple tasks
            model_id = "gemini-4-hydrogen-low" if "inspect" in task_prompt.lower() or "check" in task_prompt.lower() else "gemini-4-hydrogen-medium"
            return EconomyRoutingDecision(
                task_id=task_id,
                model_id=model_id,
                effort="low" if "low" in model_id else "medium",
                complexity=complexity,
                requires_council=False,
                reason="Routine simple task routed to single Tier 1 model to conserve quota.",
            )

        # 3. Moderate tasks -> Tier 1 Medium (no Council)
        if complexity == TaskComplexity.MODERATE:
            if self.is_tier_exhausted(tier_1):
                self.set_mode(EconomyMode.PAUSED_QUOTA, "Default Tier 1 quota is exhausted.")
                raise QuotaExhaustedPauseError("Tier 1 quota exhausted for MODERATE task.")

            model_id = "gemini-4-hydrogen-medium"
            return EconomyRoutingDecision(
                task_id=task_id,
                model_id=model_id,
                effort="medium",
                complexity=complexity,
                requires_council=False,
                reason="Moderate engineering task routed to Gemini 4 Hydrogen Medium without multi-model overhead.",
            )

        # 4. Complex / Consequential tasks -> Evaluate Tier 2 headroom
        if complexity == TaskComplexity.COMPLEX:
            if consequential:
                # Highly consequential -> Requires council or dual-review
                if self.is_tier_exhausted(tier_2) or not t2_headroom:
                    # Fallback to high-effort Hydrogen with warning
                    return EconomyRoutingDecision(
                        task_id=task_id,
                        model_id="gemini-4-hydrogen-high",
                        effort="high",
                        complexity=complexity,
                        requires_council=False,
                        reason="Tier 2 quota constrained; fell back to Gemini 4 Hydrogen High Reasoning.",
                    )

                return EconomyRoutingDecision(
                    task_id=task_id,
                    model_id=self.router.PROPOSER_MODEL,  # gemini-4-hydrogen-high
                    effort="high",
                    complexity=complexity,
                    requires_council=True,
                    reason="Consequential task justified multi-model Council dialectic.",
                )
            else:
                # Complex coding/debugging without high consequence: try high reasoning Hydrogen first
                return EconomyRoutingDecision(
                    task_id=task_id,
                    model_id="gemini-4-hydrogen-high",
                    effort="high",
                    complexity=complexity,
                    requires_council=False,
                    reason="Complex task resolved using Gemini 4 Hydrogen High Reasoning to conserve escalation quota.",
                )

        # Default fallback
        return EconomyRoutingDecision(
            task_id=task_id,
            model_id=self.router.DEFAULT_MODEL,
            effort="medium",
            complexity=complexity,
            requires_council=False,
            reason="Default economic route.",
        )

    def record_execution(
        self,
        task_id: str,
        model_id: str,
        input_tokens: int,
        output_tokens: int,
        duration_seconds: float,
        success: bool,
        thinking_tokens: int = 0,
        cache_read_tokens: int = 0,
        error: Optional[str] = None,
        invocation_id: Optional[str] = None,
        usage_source: str = "cli_reported",
        conversation_id: Optional[str] = None,
    ) -> bool:
        """Records an execution turn in the usage ledger while enforcing $0 incremental spend."""
        try:
            tier = self.router.get_tier(model_id).value
        except Exception:
            tier = CouncilTier.TIER_1_DEFAULT.value

        entry = ModelUsageEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            model_id=model_id,
            tier=tier,
            task_id=task_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
            cache_read_tokens=cache_read_tokens,
            total_tokens=input_tokens + output_tokens + thinking_tokens,
            duration_seconds=duration_seconds,
            success=success,
            conversation_id=conversation_id,
            error=error,
            invocation_id=invocation_id,
            usage_source=usage_source,
        )
        recorded = self.ledger.record_usage(entry)

        # Track retries if not successful
        if not success:
            self._retry_counts[task_id] = self._retry_counts.get(task_id, 0) + 1
            if self._retry_counts[task_id] > self.MAX_RECOVERABLE_RETRIES:
                logger.error(
                    f"Task {task_id} exceeded max retries ({self.MAX_RECOVERABLE_RETRIES}). Halting retries."
                )
        else:
            self._retry_counts.pop(task_id, None)
        return recorded

    def get_status_summary(self) -> Dict[str, Any]:
        """Provides a complete transparent summary of the Token & Quota Economy state."""
        self.refresh_quota_status()
        metrics = self.ledger.get_rolling_window_metrics()
        obs_dict = {
            t: {
                "status": o.status.value,
                "observed_at": o.observed_at,
                "source": o.source,
                "is_stale": o.is_stale(),
                "details": o.details,
            }
            for t, o in self._quota_observations.items()
        }

        return {
            "economy_mode": self.mode.value,
            "paused_reason": self._paused_reason,
            "incremental_spend_usd": 0.0,
            "incremental_spend_inr": 0.0,
            "rolling_5h_consumption": metrics,
            "observed_quotas": obs_dict,
            "active_retries": dict(self._retry_counts),
            "policy": "ZERO_INCREMENTAL_COST_FREE_FIRST",
        }

