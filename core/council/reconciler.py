"""
MILO Core Council — Reconciler, Uncertainty Scorer & Test Arbiter.

Enforces the Core Mandate:
Passing empirical tests and concrete evidence outrank any model consensus.
Preserves explicit dissent and records uncertainty.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .models import (
    CouncilDossier,
    CouncilRole,
    DebateContribution,
    DebateRound,
    DeliberationOutcome,
    DissentRecord,
    TaskComplexity,
    VerificationStatus,
)

logger = logging.getLogger("milo.council.reconciler")


class CouncilReconciler:
    """
    Synthesizes council deliberations, reconciles opposing arguments,
    computes uncertainty metrics, and enforces empirical test supremacy.
    """

    @classmethod
    def reconcile(
        cls,
        task_id: str,
        complexity: TaskComplexity,
        rounds: List[DebateRound],
        empirical_test_passed: bool,
        empirical_test_output: str,
        proposer_final_text: str,
        challenger_critique_text: Optional[str] = None,
        arbitrator_text: Optional[str] = None,
        total_tokens: int = 0,
        total_duration: float = 0.0,
        founder_approval_required: bool = False,
        verification_status: Optional[VerificationStatus] = None,
        deliberation_outcome: Optional[DeliberationOutcome] = None,
    ) -> CouncilDossier:
        """
        Synthesize final council dossier.
        If empirical tests failed or unverified, reject consensus immediately.
        Enforces Council Truthfulness: quota failures or degraded outcomes
        must NEVER be represented as completed multi-model consensus.
        """
        dissents: List[DissentRecord] = []
        consensus_reached = True

        # Infer deliberation outcome if not provided explicitly
        d_outcome = deliberation_outcome
        if d_outcome is None:
            if not rounds or proposer_final_text.strip().startswith("ERROR:"):
                d_outcome = DeliberationOutcome.DELIBERATION_FAILED
            elif len(rounds) == 1 and rounds[0].challenger_contribution is None:
                d_outcome = DeliberationOutcome.SINGLE_MODEL_FALLBACK
            elif any(
                (r.challenger_contribution and r.challenger_contribution.content.startswith(("ERROR:", "UNAVAILABLE:")))
                or (r.rebuttal_contribution and r.rebuttal_contribution.content.startswith("ERROR:"))
                for r in rounds
            ):
                d_outcome = DeliberationOutcome.DEGRADED_COUNCIL
            else:
                d_outcome = DeliberationOutcome.FULL_COUNCIL_SUCCESS

        # Determine explicit verification status if not provided
        v_status = verification_status
        if v_status is None:
            if complexity == TaskComplexity.SIMPLE:
                v_status = VerificationStatus.NOT_REQUIRED
            elif empirical_test_passed:
                v_status = VerificationStatus.PASSED
            else:
                v_status = VerificationStatus.FAILED

        # Check for dissent between proposer and challenger
        if challenger_critique_text and challenger_critique_text.strip():
            lower_critique = challenger_critique_text.lower()
            risk_markers = ["vulnerability", "flaw", "regression", "race condition", "risk", "disagree"]
            found_risks = [rm for rm in risk_markers if rm in lower_critique]
            if found_risks:
                dissents.append(
                    DissentRecord(
                        topic=f"Identified concerns: {', '.join(found_risks)}",
                        proposer_stance=proposer_final_text[:300] + "...",
                        challenger_stance=challenger_critique_text[:300] + "...",
                        empirical_test_result="PASS" if (v_status == VerificationStatus.PASSED) else "FAIL",
                        unresolved_reason="Challenger raised technical concerns during review round.",
                    )
                )

        # Compute uncertainty score & recommendation based on deliberation outcome & verification status
        if d_outcome == DeliberationOutcome.DELIBERATION_FAILED:
            uncertainty_score = 5
            consensus_reached = False
            recommendation = (
                f"DELIBERATION FAILED (No Consensus):\n{proposer_final_text}\n\n"
                f"ERROR: Deliberation could not complete due to model errors or quota exhaustion."
            )
        elif v_status in (VerificationStatus.FAILED, VerificationStatus.ERROR):
            uncertainty_score = 5
            consensus_reached = False
            recommendation = (
                f"REJECTED BY EMPIRICAL TEST: Proposed solution failed automated tests ({v_status.value}).\n"
                f"Model consensus is overruled by test results.\n"
                f"Test Output Excerpt:\n{empirical_test_output[:1000]}"
            )
        elif v_status == VerificationStatus.UNVERIFIED:
            uncertainty_score = 4
            consensus_reached = False
            recommendation = (
                f"UNVERIFIED PROPOSAL (PENDING TESTS):\n{proposer_final_text}\n\n"
                f"WARNING: Missing test_verifier for {complexity.value} task. "
                f"Cannot claim empirical verification success without passing automated tests."
            )
        elif d_outcome == DeliberationOutcome.SINGLE_MODEL_FALLBACK:
            if complexity in (TaskComplexity.COMPLEX, TaskComplexity.MODERATE):
                # A fallback model running alone on a complex task cannot claim multi-model consensus
                uncertainty_score = 3
                consensus_reached = False
                recommendation = (
                    f"SINGLE MODEL FALLBACK (No Multi-Model Consensus):\n{proposer_final_text}\n\n"
                    f"Notice: Executed as single-model fallback due to model tier unavailability."
                )
            else:
                uncertainty_score = 1
                consensus_reached = True
                recommendation = (
                    f"{proposer_final_text}\n\n"
                    f"Empirical verification: NOT_REQUIRED (Informational task)."
                )
        elif d_outcome == DeliberationOutcome.DEGRADED_COUNCIL:
            uncertainty_score = 3 if not dissents else 4
            consensus_reached = False
            recommendation = (
                f"DEGRADED COUNCIL DELIBERATION (Partial Critique):\n{proposer_final_text}\n\n"
                f"Notice: Deliberation completed in degraded mode (one or more seats used fallback or failed)."
            )
        elif v_status == VerificationStatus.NOT_REQUIRED:
            uncertainty_score = 1
            consensus_reached = True
            recommendation = (
                f"{proposer_final_text}\n\n"
                f"Empirical verification: NOT_REQUIRED (Informational task)."
            )
        elif arbitrator_text:
            uncertainty_score = 3
            consensus_reached = True
            recommendation = (
                f"ARBITRATED BY COUNCIL TIER 3 (Claude Opus):\n{arbitrator_text}\n\n"
                f"Empirical tests verified: PASSED."
            )
        elif dissents:
            uncertainty_score = 3 if len(dissents) == 1 else 4
            consensus_reached = False
            recommendation = (
                f"CONDITIONAL ACCEPTANCE WITH LOGGED DISSENT:\n{proposer_final_text}\n\n"
                f"Note: Challenger logged concerns ({len(dissents)} point(s)). Tests PASSED."
            )
        else:
            uncertainty_score = 1 if complexity == TaskComplexity.SIMPLE else 2
            consensus_reached = True
            recommendation = f"{proposer_final_text}\n\nEmpirical verification: PASSED."

        dossier = CouncilDossier(
            task_id=task_id,
            complexity=complexity,
            synthesized_recommendation=recommendation,
            consensus_reached=consensus_reached,
            uncertainty_score=uncertainty_score,
            rounds=rounds,
            dissents=dissents,
            deliberation_outcome=d_outcome,
            verification_status=v_status,
            empirical_verification_passed=(v_status == VerificationStatus.PASSED),
            empirical_test_output=empirical_test_output[:2000],
            total_tokens_burned=total_tokens,
            total_duration_seconds=round(total_duration, 2),
            founder_approval_required=founder_approval_required,
            metadata={
                "arbitrated": arbitrator_text is not None,
                "dissent_count": len(dissents),
                "verification_status": v_status.value,
                "deliberation_outcome": d_outcome.value,
            },
        )
        return dossier
        return dossier

