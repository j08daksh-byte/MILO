"""
MILO Core Council — Dialectic Adversarial Debate Protocol.

Coordinates multi-model debate rounds:
1. Blind Initial Formulation (Proposer)
2. Blind Adversarial Critique (Challenger)
3. Bounded Rebuttal & Concession (Proposer)
4. Optional Critical Arbitration (Arbitrator)
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..antigravity import AntigravityAdapter, AntigravityResult
from .models import (
    CouncilRole,
    CouncilTier,
    DebateContribution,
    DebateRound,
    DeliberationOutcome,
    ModelUsageEntry,
    TaskComplexity,
)
from .pruner import ContextPruner, escape_framing
from .router import ModelRouter
from .telemetry import UsageLedger

logger = logging.getLogger("milo.council.dialectic")


class DialecticCoordinator:
    """
    Executes bounded, structured dialectic rounds between independent models
    via the AntigravityAdapter.
    """

    DEFAULT_TURN_TIMEOUT = 120.0
    OPUS_TURN_TIMEOUT = 150.0

    def __init__(
        self,
        adapter: AntigravityAdapter,
        router: ModelRouter,
        ledger: UsageLedger,
    ):
        self.adapter = adapter
        self.router = router
        self.ledger = ledger
        self.last_outcome: DeliberationOutcome = DeliberationOutcome.FULL_COUNCIL_SUCCESS

    def _execute_model_turn(
        self,
        model_id: str,
        role: CouncilRole,
        prompt: str,
        task_id: str,
        timeout: float,
        conversation_id: Optional[str] = None,
    ) -> Tuple[AntigravityResult, ModelUsageEntry]:
        """Execute a single model turn, record usage telemetry, and handle retries."""
        cli_kwargs = self.router.build_cli_kwargs(model_id=model_id)

        # Retry once on transient failure
        last_result: Optional[AntigravityResult] = None
        for attempt in range(2):
            result = self.adapter.execute_prompt(
                prompt=prompt,
                conversation_id=conversation_id,
                timeout=timeout,
                model=cli_kwargs["model"],
                effort=cli_kwargs.get("effort"),
                disable_slash_commands=cli_kwargs.get("disable_slash_commands", True),
            )
            last_result = result
            if result.status == "SUCCESS":
                break
            # If error is a hard quota exhaustion (HTTP 429), fast-fail without indefinite retries
            if result.error and ("RESOURCE_EXHAUSTED" in result.error or "quota reached" in result.error.lower()):
                logger.warning(
                    f"Turn for model '{model_id}' failed due to quota exhaustion (HTTP 429). Fast-failing without indefinite retries."
                )
                break
            logger.warning(
                f"Turn for model '{model_id}' attempt {attempt + 1} failed: {result.error}. Retrying..."
            )

        tier = self.router.get_tier(model_id).value
        usage = last_result.usage or {}
        entry = ModelUsageEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            model_id=model_id,
            tier=tier,
            task_id=task_id,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            thinking_tokens=int(usage.get("thinking_tokens", 0)),
            cache_read_tokens=int(usage.get("cache_read_tokens", 0)),
            total_tokens=int(usage.get("total_tokens", 0)),
            duration_seconds=last_result.duration_seconds,
            success=(last_result.status == "SUCCESS"),
            conversation_id=last_result.conversation_id,
            error=last_result.error,
        )
        self.ledger.record_usage(entry)
        return last_result, entry

    def run_debate(
        self,
        task_id: str,
        pruned_briefing: str,
        complexity: TaskComplexity = TaskComplexity.COMPLEX,
        escalate_to_arbitrator: bool = False,
    ) -> Tuple[List[DebateRound], Optional[DebateContribution], int, float]:
        """
        Execute dialectic deliberation:
        Returns (rounds, arbitrator_contribution, total_tokens, total_duration).
        """
        rounds: List[DebateRound] = []
        total_tokens = 0
        total_duration = 0.0
        outcome = DeliberationOutcome.FULL_COUNCIL_SUCCESS

        proposer_model = self.router.resolve_model_for_role(CouncilRole.PROPOSER, complexity=complexity)
        challenger_model = self.router.resolve_model_for_role(CouncilRole.CHALLENGER, complexity=complexity)

        # =====================================================================
        # Step 1: Proposer Formulation
        # =====================================================================
        proposer_prompt, _ = ContextPruner.prune_turn_payload(
            base_briefing=pruned_briefing,
            role_instruction=(
                "You are the Proposer for this technical task.\n"
                "Propose 3 concrete, evidence-backed improvements to MILO's context engine in structured, concise markdown.\n"
                "Do not invoke external tools or commands. Provide a direct markdown text response only."
            ),
        )
        p_res, p_entry = self._execute_model_turn(
            model_id=proposer_model,
            role=CouncilRole.PROPOSER,
            prompt=proposer_prompt,
            task_id=task_id,
            timeout=self.DEFAULT_TURN_TIMEOUT,
        )
        total_tokens += p_entry.total_tokens
        total_duration += p_entry.duration_seconds

        # Fallback handling if Proposer failed (e.g. Quota Exhaustion / 429 / Timeout)
        if p_res.status != "SUCCESS":
            fallback_model = self.router.default_model
            if fallback_model != proposer_model:
                logger.warning(
                    f"Proposer model '{proposer_model}' failed ({p_res.error}). "
                    f"Attempting single-model fallback with default model '{fallback_model}'..."
                )
                p_fb_res, p_fb_entry = self._execute_model_turn(
                    model_id=fallback_model,
                    role=CouncilRole.PROPOSER,
                    prompt=proposer_prompt,
                    task_id=task_id,
                    timeout=self.DEFAULT_TURN_TIMEOUT,
                )
                total_tokens += p_fb_entry.total_tokens
                total_duration += p_fb_entry.duration_seconds
                if p_fb_res.status == "SUCCESS":
                    p_res = p_fb_res
                    p_entry = p_fb_entry
                    proposer_model = fallback_model
                    outcome = DeliberationOutcome.SINGLE_MODEL_FALLBACK
                else:
                    outcome = DeliberationOutcome.DELIBERATION_FAILED
            else:
                outcome = DeliberationOutcome.DELIBERATION_FAILED

        proposer_contrib = DebateContribution(
            role=CouncilRole.PROPOSER,
            model_id=proposer_model,
            round_number=1,
            content=p_res.response or f"ERROR: {p_res.error}",
            duration_seconds=p_res.duration_seconds,
            tokens_used=p_entry.total_tokens,
        )

        if complexity == TaskComplexity.SIMPLE:
            outcome = DeliberationOutcome.SINGLE_MODEL_FALLBACK if p_res.status == "SUCCESS" else DeliberationOutcome.DELIBERATION_FAILED
            self.last_outcome = outcome
            rounds.append(DebateRound(round_number=1, proposer_contribution=proposer_contrib))
            return rounds, None, total_tokens, total_duration

        if p_res.status != "SUCCESS" or outcome in (DeliberationOutcome.DELIBERATION_FAILED, DeliberationOutcome.SINGLE_MODEL_FALLBACK):
            self.last_outcome = outcome
            rounds.append(DebateRound(round_number=1, proposer_contribution=proposer_contrib))
            return rounds, None, total_tokens, total_duration

        # =====================================================================
        # Step 2: Blind Adversarial Critique (Challenger)
        # =====================================================================
        challenger_prompt, _ = ContextPruner.prune_turn_payload(
            base_briefing=pruned_briefing,
            role_instruction=(
                "You are an independent Adversarial Challenger (Red Team Reviewer).\n"
                "Critique the proposed 3 improvements with rigorous technical scrutiny in concise markdown.\n"
                "Identify security vulnerabilities, edge-case regressions, performance bugs, "
                "and unstated assumptions. If the proposal is solid, confirm why.\n"
                "Do not invoke external tools or commands. Provide a direct markdown text response only."
            ),
            prior_turns={
                "proposed_solution_under_review": proposer_contrib.content,
            },
        )
        c_res, c_entry = self._execute_model_turn(
            model_id=challenger_model,
            role=CouncilRole.CHALLENGER,
            prompt=challenger_prompt,
            task_id=task_id,
            timeout=self.DEFAULT_TURN_TIMEOUT,
        )
        total_tokens += c_entry.total_tokens
        total_duration += c_entry.duration_seconds

        # Fallback handling if Challenger failed
        if c_res.status != "SUCCESS":
            fallback_challenger = self.router.CHALLENGER_FALLBACK_MODEL
            if fallback_challenger != challenger_model:
                logger.warning(
                    f"Challenger model '{challenger_model}' failed ({c_res.error}). "
                    f"Attempting fallback challenger '{fallback_challenger}'..."
                )
                c_fb_res, c_fb_entry = self._execute_model_turn(
                    model_id=fallback_challenger,
                    role=CouncilRole.CHALLENGER,
                    prompt=challenger_prompt,
                    task_id=task_id,
                    timeout=self.DEFAULT_TURN_TIMEOUT,
                )
                total_tokens += c_fb_entry.total_tokens
                total_duration += c_fb_entry.duration_seconds
                if c_fb_res.status == "SUCCESS":
                    c_res = c_fb_res
                    c_entry = c_fb_entry
                    challenger_model = fallback_challenger
                    outcome = DeliberationOutcome.DEGRADED_COUNCIL
                else:
                    outcome = DeliberationOutcome.DEGRADED_COUNCIL
            else:
                outcome = DeliberationOutcome.DEGRADED_COUNCIL

        challenger_contrib = DebateContribution(
            role=CouncilRole.CHALLENGER,
            model_id=challenger_model,
            round_number=1,
            content=c_res.response or f"ERROR: {c_res.error}",
            duration_seconds=c_res.duration_seconds,
            tokens_used=c_entry.total_tokens,
        )

        if c_res.status != "SUCCESS":
            # Challenger completely unavailable; cannot proceed to rebuttal
            self.last_outcome = DeliberationOutcome.DEGRADED_COUNCIL
            rounds.append(
                DebateRound(
                    round_number=1,
                    proposer_contribution=proposer_contrib,
                    challenger_contribution=challenger_contrib,
                )
            )
            return rounds, None, total_tokens, total_duration

        # =====================================================================
        # Step 3: Bounded Rebuttal & Concession (Proposer)
        # =====================================================================
        rebuttal_prompt, _ = ContextPruner.prune_turn_payload(
            base_briefing=pruned_briefing,
            role_instruction=(
                "Review the critique from the independent challenger.\n"
                "Defend valid points, concede shortcomings, and synthesize final agreed improvements in concise markdown.\n"
                "Do not invoke external tools or commands. Provide a direct markdown text response only."
            ),
            prior_turns={
                "your_initial_proposal": proposer_contrib.content,
                "challenger_critique": challenger_contrib.content,
            },
        )
        r_res, r_entry = self._execute_model_turn(
            model_id=proposer_model,
            role=CouncilRole.PROPOSER,
            prompt=rebuttal_prompt,
            task_id=task_id,
            timeout=self.DEFAULT_TURN_TIMEOUT,
        )
        total_tokens += r_entry.total_tokens
        total_duration += r_entry.duration_seconds

        if r_res.status != "SUCCESS":
            outcome = DeliberationOutcome.DEGRADED_COUNCIL

        rebuttal_contrib = DebateContribution(
            role=CouncilRole.PROPOSER,
            model_id=proposer_model,
            round_number=1,
            content=r_res.response or f"ERROR: {r_res.error}",
            duration_seconds=r_res.duration_seconds,
            tokens_used=r_entry.total_tokens,
        )

        rounds.append(
            DebateRound(
                round_number=1,
                proposer_contribution=proposer_contrib,
                challenger_contribution=challenger_contrib,
                rebuttal_contribution=rebuttal_contrib,
            )
        )

        # =====================================================================
        # Step 4: Optional Critical Arbitration (Arbitrator - Claude Opus)
        # =====================================================================
        arbitrator_contrib: Optional[DebateContribution] = None
        if escalate_to_arbitrator:
            arbitrator_model = self.router.resolve_model_for_role(CouncilRole.ARBITRATOR)
            arbitrator_prompt, _ = ContextPruner.prune_turn_payload(
                base_briefing=pruned_briefing,
                role_instruction=(
                    "You are the Critical Arbitrator (Tier 3). An unresolved deadlock or high-impact "
                    "decision requires your definitive architectural resolution. Deliver the final ruling."
                ),
                prior_turns={
                    "proposer_rebuttal": rebuttal_contrib.content,
                    "challenger_critique": challenger_contrib.content,
                },
            )
            a_res, a_entry = self._execute_model_turn(
                model_id=arbitrator_model,
                role=CouncilRole.ARBITRATOR,
                prompt=arbitrator_prompt,
                task_id=task_id,
                timeout=self.OPUS_TURN_TIMEOUT,
            )
            total_tokens += a_entry.total_tokens
            total_duration += a_entry.duration_seconds

            if a_res.status != "SUCCESS":
                outcome = DeliberationOutcome.DEGRADED_COUNCIL

            arbitrator_contrib = DebateContribution(
                role=CouncilRole.ARBITRATOR,
                model_id=arbitrator_model,
                round_number=2,
                content=a_res.response or f"ERROR: {a_res.error}",
                duration_seconds=a_res.duration_seconds,
                tokens_used=a_entry.total_tokens,
            )

        self.last_outcome = outcome
        return rounds, arbitrator_contrib, total_tokens, total_duration

