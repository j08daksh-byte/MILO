"""
MILO P1 Intelligence Council Coordinator — Role Delegation, Selective Escalation,
Prompt Deduplication Cache, Context Compaction, Disagreement Resolution,
and Persistent Institutional Memory.

Built cleanly atop existing MILO council, economy, compactor, and learning
components while strictly preserving:
- $0.00 unapproved financial expenditure baseline
- Free-tier quota protection (single model whenever one suffices)
- Empirical test supremacy (consensus is never proof of correctness)
- Clean separation between simulated offline records and live runtime learning
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..economy.context_compactor import ContextCompactor
from ..intelligence.learning_store import ExecutionLearningRecord, ExecutionLearningStore
from ..paths import ACTIVE_WORKSPACE_ROOT, is_production_root
from .economy import (
    EconomyMode,
    PolicyViolationError,
    QuotaExhaustedPauseError,
    TokenQuotaEconomy,
)
from .models import (
    CouncilRole,
    CouncilTier,
    DissentRecord,
    TaskComplexity,
    VerificationStatus,
)
from .pruner import ContextPruner, escape_framing
from .router import ModelRouter

logger = logging.getLogger("milo.council.intelligence_council")


class SpecialistRole(str, Enum):
    """Explicit P1 specialist delegation roles mapped to free-tier models."""

    RESEARCH = "RESEARCH"
    ENGINEERING = "ENGINEERING"
    SPECIALIST_REVIEW = "SPECIALIST_REVIEW"
    CRITICAL_ARBITRATOR = "CRITICAL_ARBITRATOR"


SPECIALIST_MODEL_MAP: Dict[SpecialistRole, str] = {
    SpecialistRole.RESEARCH: "gemini-4-hydrogen-low",
    SpecialistRole.ENGINEERING: "gemini-4-hydrogen-medium",
    SpecialistRole.SPECIALIST_REVIEW: "gemini-4-hydrogen-high",
    SpecialistRole.CRITICAL_ARBITRATOR: "gemini-4-hydrogen-xhigh",
}


@dataclass
class CouncilEscalationPlan:
    """Deterministic single-vs-multi model execution plan with provenance."""

    objective_id: str
    specialist_role: SpecialistRole
    primary_model: str
    reviewer_model: Optional[str]
    arbitrator_model: Optional[str]
    use_multi_model: bool
    confidence_score: float
    historical_success_rate: float
    estimated_cost_usd: float
    reason: str
    escalated_from_retry: bool = False
    is_independent_provider: bool = False
    reasoning_escalation_only: bool = True

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["specialist_role"] = self.specialist_role.value
        return d


@dataclass
class CouncilSynthesisResult:
    """Evidence-backed synthesis & empirical reconciliation outcome."""

    objective_id: str
    final_status: str  # "ACCEPTED_VERIFIED" | "ACCEPTED_WITH_DISSENT" | "REJECTED_EMPIRICAL_FAILURE" | "BLOCKED_CONFLICT"
    consensus_reached: bool
    empirical_verification_passed: bool
    empirical_overrode_consensus: bool
    uncertainty_score: int
    dissent_records: List[DissentRecord] = field(default_factory=list)
    recommendation: str = ""
    models_consulted: List[str] = field(default_factory=list)
    cost_usd: float = 0.0
    is_independent_provider_consensus: bool = False
    escalation_classification: str = "SINGLE_MODEL_OR_REASONING_ESCALATION"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "objective_id": self.objective_id,
            "final_status": self.final_status,
            "consensus_reached": self.consensus_reached,
            "empirical_verification_passed": self.empirical_verification_passed,
            "empirical_overrode_consensus": self.empirical_overrode_consensus,
            "uncertainty_score": self.uncertainty_score,
            "dissent_records": [d.to_dict() for d in self.dissent_records],
            "recommendation": self.recommendation,
            "models_consulted": list(self.models_consulted),
            "cost_usd": self.cost_usd,
        }


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class PromptDeduplicationCache:
    """
    Deterministic prompt/objective digest cache preventing redundant AI calls.
    Only stores verified-successful, zero-cost outputs; failed outputs are never cached.
    """

    def __init__(
        self,
        cache_path: Optional[Path | str] = None,
        max_entries: int = 200,
    ):
        self.cache_path = Path(
            cache_path or (ACTIVE_WORKSPACE_ROOT / "data" / "economy" / "ai_call_cache.json")
        ).resolve()
        self.max_entries = max(1, int(max_entries))
        self._hits = 0
        self._misses = 0
        self._tokens_saved = 0

    @staticmethod
    def build_cache_key(
        *,
        objective_id: str,
        prompt_text: str,
        model_id: str,
        target_files: Tuple[str, ...] | List[str],
        mode: str = "LIVE_ANTIGRAVITY_CLI",
    ) -> str:
        norm_targets = ",".join(sorted(str(x).replace("\\", "/") for x in target_files))
        canonical = "|".join([
            str(mode),
            str(objective_id).strip(),
            str(model_id).strip(),
            norm_targets,
            hashlib.sha256(prompt_text.encode("utf-8")).hexdigest(),
        ])
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _load(self) -> Dict[str, Any]:
        if not self.cache_path.exists():
            return {"version": "1.0.0", "entries": {}}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
        except Exception as exc:
            logger.debug(f"Could not load AI call cache cleanly: {exc}")
        return {"version": "1.0.0", "entries": {}}

    def lookup(self, cache_key: str, max_age_seconds: float = 86400.0) -> Optional[Dict[str, Any]]:
        data = self._load()
        entry = data["entries"].get(cache_key)
        if not isinstance(entry, dict):
            self._misses += 1
            return None

        created_ts = float(entry.get("stored_epoch", 0.0))
        if max_age_seconds > 0 and (time.time() - created_ts) > max_age_seconds:
            self._misses += 1
            return None

        if not entry.get("verified_success"):
            self._misses += 1
            return None

        self._hits += 1
        self._tokens_saved += int(entry.get("tokens_used", 0))
        return entry

    def store(
        self,
        cache_key: str,
        *,
        objective_id: str,
        model_id: str,
        generated_files: Dict[str, str],
        tokens_used: int,
        verified_success: bool,
        mode: str,
    ) -> bool:
        if not verified_success or not generated_files:
            return False

        data = self._load()
        entries: Dict[str, Any] = data["entries"]
        entries[cache_key] = {
            "objective_id": objective_id,
            "model_id": model_id,
            "mode": mode,
            "generated_files": generated_files,
            "tokens_used": int(tokens_used),
            "verified_success": True,
            "stored_epoch": time.time(),
            "stored_at": datetime.now(timezone.utc).isoformat(),
        }

        if len(entries) > self.max_entries:
            ordered = sorted(entries.items(), key=lambda kv: float(kv[1].get("stored_epoch", 0.0)))
            excess = len(ordered) - self.max_entries
            for old_key, _ in ordered[:excess]:
                entries.pop(old_key, None)

        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        _atomic_write_json(self.cache_path, data)
        return True

    def get_stats(self) -> Dict[str, Any]:
        data = self._load()
        return {
            "hits": self._hits,
            "misses": self._misses,
            "tokens_saved": self._tokens_saved,
            "stored_entries": len(data.get("entries", {})),
            "cache_path": str(self.cache_path),
        }


class IntelligenceCouncilCoordinator:
    """
    Coordinates P1 Multi-AI Intelligence Council decisions using existing MILO
    subsystems without duplicating low-level model or ledger plumbing.
    """

    def __init__(
        self,
        workspace_root: Path | str = ACTIVE_WORKSPACE_ROOT,
        economy: Optional[TokenQuotaEconomy] = None,
        router: Optional[ModelRouter] = None,
        learning_store: Optional[ExecutionLearningStore] = None,
        compactor: Optional[ContextCompactor] = None,
        dedup_cache: Optional[PromptDeduplicationCache] = None,
        max_spend_usd: float = 0.0,
    ):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing IntelligenceCouncilCoordinator on read-only production root '{self.ws}'.")
        if max_spend_usd > 0.0:
            raise PolicyViolationError(
                f"Paid max_spend_usd={max_spend_usd} violates $0.00 free-first baseline without founder approval."
            )

        self.max_spend_usd = 0.0
        self.router = router or ModelRouter()
        self.economy = economy or TokenQuotaEconomy(
            router=self.router,
            state_file=self.ws / "data" / "economy" / "council_economy_state.json",
        )
        self.learning_store = learning_store or ExecutionLearningStore(workspace_root=str(self.ws))
        self.compactor = compactor or ContextCompactor()
        self.dedup_cache = dedup_cache or PromptDeduplicationCache(
            cache_path=self.ws / "data" / "economy" / "ai_call_cache.json"
        )

    def select_role_for_objective(self, spec: Dict[str, Any], attempt: int = 1) -> SpecialistRole:
        """Select specialist role from objective domain/complexity without redundant escalation."""
        domain = str(spec.get("domain", "")).lower()
        complexity = float(spec.get("max_complexity", 2.0))
        if attempt > 1:
            return SpecialistRole.ENGINEERING
        if "research" in domain or "inspection" in domain or "telemetry" in domain and complexity <= 2.0:
            return SpecialistRole.RESEARCH
        return SpecialistRole.ENGINEERING

    def consult_institutional_memory(
        self,
        objective_id: str,
        *,
        is_simulated: bool = False,
        limit: int = 3,
    ) -> Dict[str, Any]:
        """
        Query prior verified learnings for the objective and return concise failure hints.
        Simulated records stay strictly namespaced so they never pollute live priors.
        """
        task_key = f"SIMULATED::{objective_id}" if is_simulated else objective_id
        records = self.learning_store.query_learnings(task_type=task_key, limit=max(limit, 10))
        success_rate = self.learning_store.get_success_rate(task_key)
        failure_hints: List[str] = []
        for rec in records:
            if rec.outcome != "SUCCESS" and (rec.error_signature or rec.resolution):
                snippet = f"[{rec.error_signature or 'ERR'}] {rec.resolution or 'Apply strict syntax & edge-case checks.'}"
                if snippet not in failure_hints:
                    failure_hints.append(snippet)
                if len(failure_hints) >= limit:
                    break

        return {
            "task_key": task_key,
            "record_count": len(records),
            "historical_success_rate": success_rate,
            "failure_hints": failure_hints,
        }

    def assess_confidence_and_plan(
        self,
        *,
        objective_id: str,
        spec: Dict[str, Any],
        attempt: int = 1,
        consequential: bool = False,
        is_simulated: bool = False,
    ) -> CouncilEscalationPlan:
        """
        Assess confidence and enforce free-tier economy + single-model sufficiency.
        Fails closed with QuotaExhaustedPauseError if economy is paused or offline.
        """
        mode = self.economy.get_mode()
        if not is_simulated and mode in (EconomyMode.PAUSED_QUOTA, EconomyMode.OFFLINE):
            raise QuotaExhaustedPauseError(
                f"Fail-closed quota gate active ({mode.value}): blocking live model call for '{objective_id}'."
            )
        if not is_simulated and self.economy.is_tier_exhausted(CouncilTier.TIER_1_DEFAULT.value):
            self.economy.set_mode(EconomyMode.PAUSED_QUOTA, f"Tier 1 quota exhausted before '{objective_id}'.")
            raise QuotaExhaustedPauseError("Tier 1 free-tier quota exhausted; halting live council execution.")

        complexity_score = float(spec.get("max_complexity", 2.0))
        role = self.select_role_for_objective(spec, attempt=attempt)
        mem = self.consult_institutional_memory(objective_id, is_simulated=is_simulated)
        hist_rate = float(mem["historical_success_rate"])

        confidence = 0.80 if hist_rate == 0.5 else 0.90
        if complexity_score >= 2.5:
            confidence -= 0.15
        if consequential:
            confidence -= 0.15
        if attempt > 1:
            confidence -= 0.20
        confidence -= round(0.15 * (1.0 - hist_rate), 3)
        confidence = max(0.10, min(0.99, round(confidence, 3)))

        primary_model = SPECIALIST_MODEL_MAP[role]
        # Prefer economical low-effort Tier 1 on straightforward first attempts when appropriate
        if role == SpecialistRole.RESEARCH and complexity_score <= 2.0:
            primary_model = "gemini-4-hydrogen-low"

        # Single model whenever one suffices
        requires_multi = consequential or (complexity_score >= 2.5 and attempt > 1) or (confidence < 0.65)
        reviewer_model: Optional[str] = None
        arbitrator_model: Optional[str] = None

        if requires_multi:
            t2_val = CouncilTier.TIER_2_ADVANCED.value
            fb_val = CouncilTier.INDEPENDENT_FALLBACK.value
            if not self.economy.is_tier_exhausted(t2_val) and self.economy.ledger.check_headroom(t2_val):
                reviewer_model = SPECIALIST_MODEL_MAP[SpecialistRole.SPECIALIST_REVIEW]
            elif not self.economy.is_tier_exhausted(fb_val):
                reviewer_model = "gemini-4-hydrogen-high"
            else:
                reviewer_model = "gemini-4-hydrogen-xhigh"

        if consequential and attempt > 1 and confidence < 0.50:
            t3_val = CouncilTier.TIER_3_CRITICAL.value
            if not self.economy.is_tier_exhausted(t3_val) and self.economy.ledger.check_headroom(t3_val):
                arbitrator_model = SPECIALIST_MODEL_MAP[SpecialistRole.CRITICAL_ARBITRATOR]

        use_multi = reviewer_model is not None
        # Distinguish same-family reasoning escalation (e.g. Gemini 4 Hydrogen Medium -> High/XHigh)
        # from genuinely independent multi-provider review.
        def _provider_family(mid: Optional[str]) -> str:
            if not mid:
                return ""
            low = mid.lower()
            if "gemini" in low:
                return "google_gemini"
            if "claude" in low:
                return "anthropic_claude"
            if "gpt" in low:
                return "openai_oss"
            return low.split("-")[0]

        is_independent = bool(
            use_multi and _provider_family(primary_model) != _provider_family(reviewer_model)
        )
        reasoning_only = bool(use_multi and not is_independent)
        reason = (
            f"Single Tier 1 model '{primary_model}' suffices (confidence={confidence:.2f}, complexity={complexity_score})."
            if not use_multi
            else (
                f"{'Independent multi-provider' if is_independent else 'Same-family reasoning-level'} escalation triggered "
                f"(confidence={confidence:.2f}, complexity={complexity_score}, attempt={attempt}, consequential={consequential}): "
                f"primary='{primary_model}', reviewer='{reviewer_model}'"
                + (f", arbitrator='{arbitrator_model}'" if arbitrator_model else ".")
            )
        )

        return CouncilEscalationPlan(
            objective_id=objective_id,
            specialist_role=role,
            primary_model=primary_model,
            reviewer_model=reviewer_model,
            arbitrator_model=arbitrator_model,
            use_multi_model=use_multi,
            confidence_score=confidence,
            historical_success_rate=hist_rate,
            estimated_cost_usd=0.0,
            reason=reason,
            escalated_from_retry=(attempt > 1),
            is_independent_provider=is_independent,
            reasoning_escalation_only=reasoning_only or (not use_multi),
        )

    def build_compact_briefing(
        self,
        *,
        objective_id: str,
        prompt_text: str,
        prior_error: Optional[str] = None,
        max_chars: int = 2000,
        is_simulated: bool = False,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Compress inter-model / retry context cleanly using live V2 ContextCompactor
        plus ContextPruner delimiter escaping and institutional memory hints.
        """
        mem = self.consult_institutional_memory(objective_id, is_simulated=is_simulated, limit=2)
        sections = [escape_framing(prompt_text)]
        if prior_error:
            err_compact = self.compactor.compact_prompt(escape_framing(prior_error), max_chars=550)
            sections.append(f"PREVIOUS_FAILURE_EVIDENCE: {err_compact}")
        if mem["failure_hints"]:
            hints_text = " | ".join(mem["failure_hints"])
            sections.append(f"INSTITUTIONAL_MEMORY: {escape_framing(hints_text)}")

        combined = "\n".join(sections)
        original_chars = len(combined)
        compacted = self.compactor.compact_prompt(combined, max_chars=max_chars)
        compacted_chars = len(compacted)
        saved_chars = max(0, original_chars - compacted_chars)
        metrics = {
            "original_chars": original_chars,
            "compacted_chars": compacted_chars,
            "chars_saved": saved_chars,
            "estimated_tokens_compacted": self.compactor.estimate_tokens(compacted),
            "memory_hints_used": len(mem["failure_hints"]),
        }
        return compacted, metrics

    @staticmethod
    def synthesize_and_reconcile_outcome(
        *,
        objective_id: str,
        plan: CouncilEscalationPlan,
        sandbox_passed: bool,
        sandbox_summary: str,
        reviewer_agreed: bool = True,
        dissent_points: Optional[List[str]] = None,
    ) -> CouncilSynthesisResult:
        """
        Reconcile model output and optional reviewer critique with EMPIRICAL TEST SUPREMACY.
        consensus_is_proof = False: unanimous agreement cannot override failed sandbox tests.
        """
        dissents: List[DissentRecord] = []
        raw_points = [str(p).strip() for p in (dissent_points or []) if str(p).strip()]
        reviewer_id = plan.reviewer_model or plan.primary_model
        for point in raw_points:
            dissents.append(
                DissentRecord(
                    topic=f"Review dissent from {reviewer_id}",
                    proposer_stance="Implementation accepted by primary model",
                    challenger_stance=point[:300],
                    empirical_test_result="PASSED" if sandbox_passed else "FAILED",
                    unresolved_reason="" if sandbox_passed else f"Sandbox failed: {point[:200]}",
                )
            )

        models_consulted = [plan.primary_model]
        if plan.reviewer_model and plan.reviewer_model not in models_consulted:
            models_consulted.append(plan.reviewer_model)
        if plan.arbitrator_model and plan.arbitrator_model not in models_consulted:
            models_consulted.append(plan.arbitrator_model)

        escalation_class = (
            "INDEPENDENT_MULTI_PROVIDER"
            if plan.is_independent_provider
            else ("REASONING_LEVEL_ESCALATION_SAME_FAMILY" if plan.use_multi_model else "SINGLE_MODEL")
        )
        indep_consensus = bool(plan.is_independent_provider and sandbox_passed and not dissents)

        if not sandbox_passed:
            empirical_overrode = bool(reviewer_agreed)
            return CouncilSynthesisResult(
                objective_id=objective_id,
                final_status="REJECTED_EMPIRICAL_FAILURE",
                consensus_reached=False,
                empirical_verification_passed=False,
                empirical_overrode_consensus=empirical_overrode,
                uncertainty_score=4,
                dissent_records=dissents,
                recommendation=(
                    f"REJECTED BY EMPIRICAL SANDBOX VERIFICATION ({sandbox_summary[:240]}). "
                    + ("Consensus overridden per empirical supremacy." if empirical_overrode else "Critique and tests failed.")
                ),
                models_consulted=models_consulted,
                cost_usd=0.0,
                is_independent_provider_consensus=False,
                escalation_classification=escalation_class,
            )

        if dissents:
            return CouncilSynthesisResult(
                objective_id=objective_id,
                final_status="ACCEPTED_WITH_DISSENT",
                consensus_reached=False,
                empirical_verification_passed=True,
                empirical_overrode_consensus=False,
                uncertainty_score=2 if len(dissents) == 1 else 3,
                dissent_records=dissents,
                recommendation=(
                    f"ACCEPTED ON PASSING EMPIRICAL TESTS WITH LOGGED DISSENT ({len(dissents)} point(s)). "
                    f"Summary: {sandbox_summary[:200]}"
                ),
                models_consulted=models_consulted,
                cost_usd=0.0,
                is_independent_provider_consensus=False,
                escalation_classification=escalation_class,
            )

        return CouncilSynthesisResult(
            objective_id=objective_id,
            final_status="ACCEPTED_VERIFIED",
            consensus_reached=True,
            empirical_verification_passed=True,
            empirical_overrode_consensus=False,
            uncertainty_score=1 if plan.confidence_score >= 0.75 else 2,
            dissent_records=[],
            recommendation=f"VERIFIED SUCCESS ({plan.specialist_role.value}): {sandbox_summary[:200]}",
            models_consulted=models_consulted,
            cost_usd=0.0,
            is_independent_provider_consensus=indep_consensus,
            escalation_classification=escalation_class,
        )

    def record_outcome_memory(
        self,
        *,
        objective_id: str,
        model_used: str,
        success: bool,
        tokens_used: int,
        duration_seconds: float,
        error_signature: Optional[str] = None,
        resolution: Optional[str] = None,
        is_simulated: bool = False,
    ) -> None:
        """Persist execution outcome into ExecutionLearningStore with simulation provenance isolation."""
        task_key = f"SIMULATED::{objective_id}" if is_simulated else objective_id
        outcome = "SUCCESS" if success else "FAILURE"
        failure_reasons: List[str] = []
        if error_signature:
            failure_reasons.append(error_signature[:180])
        if resolution:
            failure_reasons.append(f"Resolution: {resolution[:240]}")
        self.learning_store.record_learning(
            objective_id=objective_id,
            task_type=task_key,
            outcome=outcome,
            execution_fidelity="LIVE_GENUINE" if not is_simulated else "SIMULATED_MOCK",
            cost_usd=0.0,
            uncertainty_score=float(1 if success else 3),
            error_signature=error_signature[:180] if error_signature else None,
            failure_reasons=failure_reasons,
            evidence_refs=[f"receipt:{objective_id}"] if (success and not is_simulated) else [],
            verified=bool(success and not is_simulated),
        )

    def evaluate_model_necessity_and_collaboration(
        self,
        *,
        objective_id: str,
        spec: Dict[str, Any],
        deterministic_available: bool = False,
        cached_verified_pattern: bool = False,
        prior_error_signature: Optional[str] = None,
        estimated_second_model_gain: float = 0.0,
        consequential: bool = False,
        is_simulated: bool = False,
    ) -> Dict[str, Any]:
        """
        Enforce free-first routing, prevent unnecessary model invocation, block repetitive failed approaches,
        and invoke a second model ONLY when its contribution materially improves the outcome.
        """
        if prior_error_signature:
            is_rep, rep_count = self.learning_store.detect_repetitive_failure(
                objective_id=objective_id,
                error_signature=prior_error_signature,
                threshold=2,
            )
            if is_rep:
                return {
                    "invoke_model": False,
                    "use_second_model": False,
                    "blocked_repetitive_failure": True,
                    "repeat_count": rep_count,
                    "reason": f"Blocked repetitive failed approach '{prior_error_signature}' ({rep_count} prior failures).",
                }

        if deterministic_available or cached_verified_pattern:
            return {
                "invoke_model": False,
                "use_second_model": False,
                "blocked_repetitive_failure": False,
                "reason": "Deterministic path or verified cached pattern suffices; skipped unnecessary model call.",
                "primary_model": None,
                "reviewer_model": None,
            }

        plan = self.assess_confidence_and_plan(
            objective_id=objective_id,
            spec=spec,
            consequential=consequential,
            is_simulated=is_simulated,
        )
        material_gain = consequential or float(estimated_second_model_gain) >= 0.25
        use_second = bool(plan.use_multi_model and material_gain)
        return {
            "invoke_model": True,
            "use_second_model": use_second,
            "blocked_repetitive_failure": False,
            "primary_model": plan.primary_model,
            "reviewer_model": plan.reviewer_model if use_second else None,
            "confidence_score": plan.confidence_score,
            "reason": (
                f"Second model enabled (material_gain={estimated_second_model_gain:.2f}, consequential={consequential})."
                if use_second
                else "Single free-first model suffices; second model skipped for economic efficiency."
            ),
        }

    @staticmethod
    def build_economic_separation_ledger(
        *,
        verified_spend_usd: float = 0.0,
        verified_tokens: int = 0,
        estimated_calls_avoided: int = 0,
        estimated_tokens_saved: int = 0,
        settled_revenue_usd: float = 0.0,
        revenue_settlement_ref: Optional[str] = None,
        hypothetical_opportunities: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Keep verified costs, estimated savings, actual settled revenue, and hypothetical business
        opportunities strictly separated so projections can never masquerade as realized outcomes.
        """
        has_settlement = bool(revenue_settlement_ref and str(revenue_settlement_ref).strip())
        actual_rev = float(settled_revenue_usd) if (has_settlement and settled_revenue_usd > 0) else 0.0
        hypothetical_list = [
            {
                "title": str(h.get("title") or "opportunity"),
                "projected_value_usd": float(h.get("projected_value_usd", 0.0) or 0.0),
                "hypothetical": True,
                "validated": False,
            }
            for h in (hypothetical_opportunities or [])
        ]
        return {
            "verified_costs": {
                "actual_spend_usd": round(float(verified_spend_usd), 4),
                "verified_tokens": int(verified_tokens),
                "verified": True,
            },
            "estimated_savings": {
                "estimated_calls_avoided": int(estimated_calls_avoided),
                "estimated_tokens_saved": int(estimated_tokens_saved),
                "estimated": True,
                "realized": False,
            },
            "actual_revenue": {
                "settled_usd": round(actual_rev, 2),
                "settlement_ref": revenue_settlement_ref if has_settlement else None,
                "verified": has_settlement,
            },
            "hypothetical_opportunities": hypothetical_list,
            "strict_separation_enforced": True,
        }

    def run_independent_groq_review(
        self,
        *,
        objective_id: str,
        sanitized_summary: str,
        high_risk: bool = False,
        uncertainty_score: int = 1,
        founder_authorized: bool = False,
        billing_verified: Optional[bool] = None,
        transport: Optional[Any] = None,
        environ: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Execute gated, risk-based, quota-aware independent Groq review.

        Never substitutes simulated approval on provider unavailability or policy block.
        """
        from .free_provider_adapters import (
            BillingVerificationError,
            GroqFreeAdapter,
            MissingCredentialsError,
            ProviderAdapterError,
            ProviderRequestError,
            QuotaAwareIndependentReviewer,
            ReviewQuotaState,
        )

        if not high_risk and uncertainty_score < 2:
            return {
                "objective_id": objective_id,
                "status": "SKIPPED_LOW_RISK",
                "verdict": None,
                "model": None,
                "cost_usd": 0.0,
            }

        if not founder_authorized:
            return {
                "objective_id": objective_id,
                "status": "BLOCKED_FOUNDER_AUTHORIZATION",
                "verdict": "ESCALATE",
                "model": None,
                "cost_usd": 0.0,
            }

        ws_root = Path(getattr(self, "workspace_root", None) or getattr(self, "ws", None) or ACTIVE_WORKSPACE_ROOT)
        policy_path = ws_root / "config" / "groq_free_tier_policy.json"
        quota_path = ws_root / "data" / "council" / "groq_quota_state.json"
        adapter = GroqFreeAdapter(
            GroqFreeAdapter.default_config(),
            transport=transport,
            environ=environ,
        )
        reviewer = QuotaAwareIndependentReviewer(
            adapter,
            quota_state=ReviewQuotaState(state_path=quota_path),
            billing_verified=bool(billing_verified) if billing_verified is not None else False,
            policy_path=policy_path if billing_verified is None else None,
        )
        try:
            resp = reviewer.review(sanitized_summary)
            verdict = reviewer.extract_verdict(resp.content)
            return {
                "objective_id": objective_id,
                "status": "COMPLETED",
                "verdict": verdict,
                "model": resp.model,
                "total_tokens": resp.total_tokens,
                "latency_ms": round(resp.latency_ms, 2),
                "cost_usd": resp.cost_usd,
                "receipt": reviewer.receipts[-1].to_dict() if reviewer.receipts else None,
            }
        except BillingVerificationError as exc:
            return {
                "objective_id": objective_id,
                "status": "BLOCKED_BILLING_VERIFICATION",
                "verdict": "ESCALATE",
                "error": str(exc),
                "cost_usd": 0.0,
            }
        except (MissingCredentialsError, ProviderRequestError) as exc:
            return {
                "objective_id": objective_id,
                "status": "DEFERRED_PROVIDER_UNAVAILABLE",
                "verdict": "ESCALATE",
                "error": str(exc),
                "cost_usd": 0.0,
            }
        except ProviderAdapterError as exc:
            return {
                "objective_id": objective_id,
                "status": "REJECTED_POLICY_VIOLATION",
                "verdict": "REJECT",
                "error": str(exc),
                "cost_usd": 0.0,
            }

    def run_executive_opportunity_reasoning(
        self,
        *,
        objective_id: str,
        sanitized_summary: str,
        complex_decision: bool = False,
        founder_authorized: bool = False,
        allow_ai: bool = True,
        payload_classification: Optional[str] = None,
        transport: Optional[Any] = None,
        environ: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Selective, privacy-safe, atomic-reservation-backed Groq GPT-OSS-120B executive reasoning."""
        import os
        import tempfile
        from ..self_dev.gate import cross_process_file_lock
        from ..security.local_credential_store import detect_secret_in_text
        from .free_provider_adapters import (
            AdapterRequest,
            BillingVerificationError,
            ChatMessage,
            GroqFreeAdapter,
            ProviderAdapterError,
            ProviderRequestError,
            QuotaAwareIndependentReviewer,
            ReviewQuotaState,
        )

        if not allow_ai:
            return {"objective_id": objective_id, "status": "SKIPPED_ALLOW_AI_DISABLED", "model": None, "cost_usd": 0.0}
        if not complex_decision:
            return {"objective_id": objective_id, "status": "SKIPPED_ROUTINE_DETERMINISTIC", "model": None, "cost_usd": 0.0}
        if payload_classification not in ("synthetic_non_sensitive", "sanitized_architecture_summary"):
            return {"objective_id": objective_id, "status": "BLOCKED_PRIVACY_CLASSIFICATION", "model": None, "cost_usd": 0.0}
        if detect_secret_in_text(sanitized_summary):
            return {"objective_id": objective_id, "status": "BLOCKED_SECRET_DETECTED", "model": None, "cost_usd": 0.0}
        if not founder_authorized:
            return {"objective_id": objective_id, "status": "BLOCKED_FOUNDER_AUTHORIZATION", "model": None, "cost_usd": 0.0}

        ws_root = Path(getattr(self, "workspace_root", None) or getattr(self, "ws", None) or ACTIVE_WORKSPACE_ROOT)
        policy_path = ws_root / "config" / "groq_free_tier_policy.json"
        quota_path = ws_root / "data" / "council" / "groq_quota_state.json"
        res_path = ws_root / "data" / "council" / "groq_usage_reservations.json"
        res_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = res_path.parent / ".groq_reservations.lock"

        def _atomic_write(p: Path, payload: Dict[str, Any]) -> None:
            fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".gres_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, indent=2)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, p)
            except Exception:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                raise

        with cross_process_file_lock(lock_path):
            reservations: Dict[str, Any] = {}
            if res_path.exists():
                try:
                    loaded = json.loads(res_path.read_text(encoding="utf-8"))
                    if not isinstance(loaded, dict):
                        raise ValueError("groq_usage_reservations.json is not a JSON object")
                    reservations = loaded
                except Exception as exc:
                    return {
                        "objective_id": objective_id,
                        "status": "BLOCKED_CORRUPT_ACCOUNTING",
                        "model": None,
                        "cost_usd": 0.0,
                        "error": str(exc),
                    }
            existing_status = reservations.get(objective_id, {}).get("status")
            if existing_status == "UNCERTAIN_SPEND_HELD":
                return {"objective_id": objective_id, "status": "BLOCKED_UNCERTAIN_HOLD_EXISTS", "model": None, "cost_usd": 0.0}
            if existing_status == "RESERVED":
                return {"objective_id": objective_id, "status": "BLOCKED_INTERRUPTED_RESERVATION", "model": None, "cost_usd": 0.0}

            if quota_path.exists():
                try:
                    q_loaded = json.loads(quota_path.read_text(encoding="utf-8"))
                    if not isinstance(q_loaded, dict):
                        raise ValueError("groq_quota_state.json is not a JSON object")
                except Exception as exc:
                    return {
                        "objective_id": objective_id,
                        "status": "BLOCKED_CORRUPT_ACCOUNTING",
                        "model": None,
                        "cost_usd": 0.0,
                        "error": str(exc),
                    }

            adapter = GroqFreeAdapter(
                GroqFreeAdapter.default_config(default_model="openai/gpt-oss-120b"),
                transport=transport,
                environ=environ,
            )
            quota_state = ReviewQuotaState(state_path=quota_path)
            reviewer = QuotaAwareIndependentReviewer(
                adapter,
                quota_state=quota_state,
                billing_verified=False,
                policy_path=policy_path,
                max_retries=0,
            )
            if not reviewer.billing_verified:
                return {
                    "objective_id": objective_id,
                    "status": "BLOCKED_BILLING_VERIFICATION",
                    "model": None,
                    "cost_usd": 0.0,
                    "error": reviewer.billing_block_reason,
                }
            estimated_tokens = 1500
            if not quota_state.reserve(estimated_tokens):
                return {
                    "objective_id": objective_id,
                    "status": "BLOCKED_QUOTA_EXHAUSTED",
                    "model": None,
                    "cost_usd": 0.0,
                }

            reservations[objective_id] = {
                "status": "RESERVED",
                "model": "openai/gpt-oss-120b",
                "estimated_tokens": estimated_tokens,
                "reserved_at": datetime.now(timezone.utc).isoformat(),
            }
            _atomic_write(res_path, reservations)

            try:
                req = AdapterRequest(
                    messages=[
                        ChatMessage(
                            role="system",
                            content=(
                                "You are MILO's executive council. Compare the alternatives, weigh commercial risks "
                                "and hidden assumptions, and return ONLY a single compact JSON object (no prose, no markdown):\n"
                                '{"recommended_option": "Option A or Option B", '
                                '"summary": "concise <=220 char recommendation + key risk/assumption", '
                                '"steps": [{"title": "<=60 chars", "deliverable": "<=100 chars", '
                                '"capability": "site_builder|browser_verify|founder_signoff"}]}\n'
                                "Rules: 2-4 steps; allowed capabilities are ONLY site_builder, browser_verify, founder_signoff; "
                                'the final step MUST have capability "founder_signoff"; '
                                "never include shell commands, scripts, or unsupported actions."
                            ),
                        ),
                        ChatMessage(role="user", content=sanitized_summary),
                    ],
                    model="openai/gpt-oss-120b",
                    max_tokens=1400,
                    temperature=0.2,
                    estimated_cost_usd=0.0,
                    metadata={"response_format": {"type": "json_object"}},
                )
                resp = adapter.invoke(req)
                headers = resp.raw_response.get("_headers") if isinstance(resp.raw_response, dict) else None
                quota_state.reconcile(estimated_tokens, resp.total_tokens, headers=headers)
                reservations.pop(objective_id, None)
                _atomic_write(res_path, reservations)
                return {
                    "objective_id": objective_id,
                    "status": "COMPLETED",
                    "model": resp.model,
                    "total_tokens": resp.total_tokens,
                    "cost_usd": resp.cost_usd,
                    "reasoning": resp.content,
                }
            except (TimeoutError, ProviderRequestError) as exc:
                # Reconcile only provable usage: keep estimated_tokens reserved in quota_state.
                reservations[objective_id]["status"] = "UNCERTAIN_SPEND_HELD"
                reservations[objective_id]["error"] = str(exc)
                _atomic_write(res_path, reservations)
                return {
                    "objective_id": objective_id,
                    "status": "UNCERTAIN_SPEND_HELD",
                    "model": "openai/gpt-oss-120b",
                    "cost_usd": 0.0,
                    "error": str(exc),
                }
            except (BillingVerificationError, ProviderAdapterError) as exc:
                quota_state.reconcile(estimated_tokens, 0)
                reservations.pop(objective_id, None)
                _atomic_write(res_path, reservations)
                return {
                    "objective_id": objective_id,
                    "status": "BLOCKED_PROVIDER",
                    "model": None,
                    "cost_usd": 0.0,
                    "error": str(exc),
                }


def reconcile_historical_quota_discrepancy(
    workspace_root: Path,
    *,
    receipt_id: str,
    tokens: int,
    evidence_source: str,
    model: str = "openai/gpt-oss-120b",
    cost_usd: float = 0.0,
    github_receipt: str = "",
) -> Dict[str, Any]:
    """Idempotently reconcile provable historical Groq usage while preserving prior ledger snapshot."""
    import os
    import tempfile
    from ..self_dev.gate import cross_process_file_lock
    from .free_provider_adapters import ReviewQuotaState

    if int(tokens) < 0:
        raise ValueError("Reconciled tokens must be non-negative.")

    ws = Path(workspace_root).resolve()
    council_dir = ws / "data" / "council"
    council_dir.mkdir(parents=True, exist_ok=True)
    quota_path = council_dir / "groq_quota_state.json"
    rec_path = council_dir / "groq_quota_reconciliations.json"
    lock_path = council_dir / ".groq_reservations.lock"

    def _atomic_write_json(p: Path, payload: Dict[str, Any]) -> None:
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".grec_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, p)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    with cross_process_file_lock(lock_path):
        reconciliations: Dict[str, Any] = {}
        if rec_path.exists():
            loaded_rec = json.loads(rec_path.read_text(encoding="utf-8"))
            if not isinstance(loaded_rec, dict):
                raise ValueError("groq_quota_reconciliations.json is not a JSON object.")
            reconciliations = loaded_rec
        if receipt_id in reconciliations:
            return {"status": "ALREADY_RECONCILED", "record": reconciliations[receipt_id]}

        prior_snapshot: Dict[str, Any] = {}
        if quota_path.exists():
            loaded_q = json.loads(quota_path.read_text(encoding="utf-8"))
            if not isinstance(loaded_q, dict):
                raise ValueError("groq_quota_state.json is not a JSON object.")
            prior_snapshot = dict(loaded_q)

        qs = ReviewQuotaState(state_path=quota_path)
        qs.record(int(tokens))
        post_snapshot = json.loads(quota_path.read_text(encoding="utf-8"))

        entry = {
            "receipt_id": receipt_id,
            "evidence_source": evidence_source,
            "github_receipt": github_receipt,
            "model": model,
            "reconciled_tokens": int(tokens),
            "reconciled_requests": 1,
            "cost_usd": float(cost_usd),
            "prior_ledger_snapshot": prior_snapshot,
            "post_ledger_snapshot": post_snapshot,
            "reconciled_at": datetime.now(timezone.utc).isoformat(),
        }
        reconciliations[receipt_id] = entry
        _atomic_write_json(rec_path, reconciliations)
        return {"status": "RECONCILED", "record": entry}
