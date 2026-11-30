"""
MILO Core Council — Council Engine.

Central execution interface unifying routing, context pruning,
dialectic deliberation, empirical test verification, and reconciliation.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..antigravity import AntigravityAdapter
from ..paths import ACTIVE_WORKSPACE_ROOT
from ..self_dev.gate import FounderApprovalGate, GateApprovalError, SecurityViolationError
from ..self_dev.models import ProposalStatus, SelfDevProposal
from .dialectic import DialecticCoordinator
from .models import CouncilDossier, CouncilTier, TaskComplexity, VerificationStatus
from .pruner import ContextPruner
from .reconciler import CouncilReconciler
from .router import ModelRouter
from .telemetry import UsageLedger

logger = logging.getLogger("milo.council.engine")

_GATE_UNSET = object()


class CouncilEngine:
    """
    Main Council Engine.
    Coordinates multi-model evaluation, dialectic debate, empirical verification,
    and founder approval gate enforcement.
    """

    def __init__(
        self,
        adapter: Optional[AntigravityAdapter] = None,
        router: Optional[ModelRouter] = None,
        ledger: Optional[UsageLedger] = None,
        gate: Any = _GATE_UNSET,
        workspace_root: str = ACTIVE_WORKSPACE_ROOT,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.adapter = adapter or AntigravityAdapter(default_workspace=str(self.workspace_root))
        self.router = router or ModelRouter()
        self.ledger = ledger or UsageLedger(
            ledger_path=str(self.workspace_root / "data" / "council_usage_ledger.jsonl")
        )
        if gate is _GATE_UNSET:
            self.gate = FounderApprovalGate(workspace_root=str(self.workspace_root))
        else:
            self.gate = gate
        self.dialectic = DialecticCoordinator(
            adapter=self.adapter,
            router=self.router,
            ledger=self.ledger,
        )

    def run_empirical_tests(
        self,
        test_command: Optional[str] = None,
        timeout: float = 60.0,
    ) -> tuple[bool, str]:
        """
        Execute automated test verification.
        Default runs pytest in the workspace.
        Returns (passed: bool, output: str).
        """
        cmd = test_command or f"{sys.executable} -m pytest tests/ -q"
        try:
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
            res = subprocess.run(
                cmd,
                shell=True,
                cwd=str(self.workspace_root),
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=cflags,
            )
            passed = (res.returncode == 0)
            output = (res.stdout + "\n" + res.stderr).strip()
            return passed, output
        except subprocess.TimeoutExpired:
            return False, f"Test execution timed out after {timeout} seconds."
        except Exception as ex:
            return False, f"Test execution encountered exception: {ex}"

    def deliberate(
        self,
        task_id: str,
        objective: str,
        founder_instructions: Optional[List[str]] = None,
        security_invariants: Optional[List[str]] = None,
        project_state: Optional[Dict[str, Any]] = None,
        architectural_decisions: Optional[List[Dict[str, str]]] = None,
        codebase_gaps: Optional[List[str]] = None,
        source_excerpts: Optional[Dict[str, str]] = None,
        code_diff: Optional[str] = None,
        test_results: Optional[str] = None,
        consequential: bool = False,
        residual_uncertainty: int = 1,
        requires_multi_file: bool = False,
        test_verifier: Optional[Callable[[], tuple[bool, str]]] = None,
        force_complexity: Optional[TaskComplexity] = None,
        escalate_to_arbitrator: bool = False,
        char_budget: int = ContextPruner.DEFAULT_MAX_BRIEFING_CHARS,
    ) -> CouncilDossier:
        """
        Execute full council deliberation for a task.
        """
        # 1. Determine Complexity
        complexity = force_complexity or self.router.should_escalate(
            task_prompt=objective,
            requires_multi_file=requires_multi_file,
            residual_uncertainty=residual_uncertainty,
            consequential=consequential,
        )

        # 2. Check Quota Headroom
        if complexity != TaskComplexity.SIMPLE:
            tier2_headroom = self.ledger.check_headroom(CouncilTier.TIER_2_ADVANCED.value)
            if not tier2_headroom:
                logger.warning("Tier 2 local rolling quota soft limit reached. Demoting to SIMPLE execution.")
                complexity = TaskComplexity.SIMPLE

        # 3. Prune Context
        pruned_briefing, pruning_report = ContextPruner.assemble_briefing(
            objective=objective,
            founder_instructions=founder_instructions,
            security_invariants=security_invariants,
            project_state=project_state,
            architectural_decisions=architectural_decisions,
            codebase_gaps=codebase_gaps,
            source_excerpts=source_excerpts,
            code_diff=code_diff,
            test_results=test_results,
            char_budget=char_budget,
        )

        # 4. Run Dialectic Deliberation
        rounds, arb_contrib, tokens_burned, duration = self.dialectic.run_debate(
            task_id=task_id,
            pruned_briefing=pruned_briefing,
            complexity=complexity,
            escalate_to_arbitrator=escalate_to_arbitrator,
        )

        # 5. Extract Final Positions
        if not rounds:
            proposer_final = "No deliberation rounds generated."
            challenger_critique = None
        else:
            final_round = rounds[-1]
            if final_round.rebuttal_contribution:
                proposer_final = final_round.rebuttal_contribution.content
            else:
                proposer_final = final_round.proposer_contribution.content

            challenger_critique = (
                final_round.challenger_contribution.content
                if final_round.challenger_contribution
                else None
            )

        arbitrator_text = arb_contrib.content if arb_contrib else None

        # 6. Empirical Verification (Fail-Closed)
        if complexity == TaskComplexity.SIMPLE:
            if test_verifier:
                try:
                    raw = test_verifier()
                    if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[0], bool):
                        test_passed, test_out = raw
                        v_status = VerificationStatus.PASSED if test_passed else VerificationStatus.FAILED
                    else:
                        test_passed, test_out = False, f"MALFORMED_VERIFIER_RESULT: Expected (bool, str), got {raw}"
                        v_status = VerificationStatus.ERROR
                except Exception as ex:
                    test_passed, test_out = False, f"VERIFIER_EXECUTION_ERROR: {ex}"
                    v_status = VerificationStatus.ERROR
            else:
                test_passed = False
                test_out = "No automated test verifier required for simple informational task."
                v_status = VerificationStatus.NOT_REQUIRED
        else:
            # MODERATE or COMPLEX tasks: missing verifier must NEVER produce a passing result
            if test_verifier is None:
                test_passed = False
                test_out = f"UNVERIFIED: {complexity.value} task executed without an automated test verifier."
                v_status = VerificationStatus.UNVERIFIED
            else:
                try:
                    raw = test_verifier()
                    if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[0], bool):
                        test_passed, test_out = raw
                        v_status = VerificationStatus.PASSED if test_passed else VerificationStatus.FAILED
                    else:
                        test_passed, test_out = False, f"MALFORMED_VERIFIER_RESULT: Expected (bool, str), got {raw}"
                        v_status = VerificationStatus.ERROR
                except Exception as ex:
                    test_passed = False
                    test_out = f"VERIFIER_EXECUTION_ERROR: {ex}"
                    v_status = VerificationStatus.ERROR

        # 7. Synthesize Dossier via Reconciler
        deliberation_outcome = getattr(self.dialectic, "last_outcome", None)
        dossier = CouncilReconciler.reconcile(
            task_id=task_id,
            complexity=complexity,
            rounds=rounds,
            empirical_test_passed=test_passed,
            empirical_test_output=test_out,
            proposer_final_text=proposer_final,
            challenger_critique_text=challenger_critique,
            arbitrator_text=arbitrator_text,
            total_tokens=tokens_burned,
            total_duration=duration,
            founder_approval_required=consequential,
            verification_status=v_status,
            deliberation_outcome=deliberation_outcome,
        )

        dossier.metadata["pruning_report"] = pruning_report.to_dict()

        # 8. Founder Approval Gate Integration for Consequential Tasks
        if consequential:
            if getattr(self, "gate", None) is None:
                raise SecurityViolationError(
                    f"Consequential Council task '{task_id}' requires an active FounderApprovalGate, but none is configured."
                )
            if not isinstance(self.gate, FounderApprovalGate):
                raise SecurityViolationError(
                    f"CouncilEngine gate is of invalid type '{type(self.gate).__name__}'. Must be FounderApprovalGate."
                )
            gate_ws = Path(self.gate.workspace_root).resolve()
            engine_ws = Path(self.workspace_root).resolve()
            if gate_ws != engine_ws:
                raise SecurityViolationError(
                    f"CouncilEngine gate workspace '{gate_ws}' does not match engine workspace '{engine_ws}'. "
                    f"Cross-workspace gate usage is strictly forbidden."
                )
            expected_proposals = (engine_ws / "data" / "proposals").resolve()
            if Path(self.gate.proposals_dir).resolve() != expected_proposals:
                raise SecurityViolationError(
                    f"CouncilEngine proposals directory '{self.gate.proposals_dir}' does not match expected '{expected_proposals}'."
                )
            proposal_id = f"PROP-{task_id}"
            proposal = SelfDevProposal(
                proposal_id=proposal_id,
                title=f"Council Recommendation for {task_id}",
                description=dossier.synthesized_recommendation[:1000],
                category="COUNCIL_CONSEQUENTIAL",
                target_files=list(source_excerpts.keys()) if source_excerpts else [],
                test_results={
                    "test_passed": dossier.empirical_verification_passed,
                    "verification_status": dossier.verification_status.value,
                    "output": dossier.empirical_test_output[:500],
                },
                status=ProposalStatus.AWAITING_APPROVAL,
                founder_approved=False,
            )
            submitted = self.gate.submit_proposal(proposal)
            dossier.founder_approval_required = True
            dossier.metadata["proposal_id"] = submitted.proposal_id
            dossier.metadata["proposal_status"] = submitted.status.value
            dossier.metadata["proposal_path"] = str(self.gate.proposals_dir / f"{submitted.proposal_id}.json")

        return dossier

