"""
MILO Core Self-Development — Autonomous Self-Development Runner.

Coordinates the 13-stage autonomous self-development lifecycle:
1. Accept a founder objective.
2. Persist the objective and its requirements atomically.
3. Reconstruct relevant project, memory, and founder context.
4. Inspect current codebase and identify capability gaps.
5. Request Council multi-model dialectic deliberation for implementation plan.
6. Define acceptance criteria and bounded test assertions.
7. Create an isolated development workspace.
8. Delegate bounded implementation work through AntigravityAdapter.
9. Collect diffs, outputs, and execution evidence.
10. Perform independent verification under strict security boundaries (no unrestricted host execution).
11. Produce structured proposal containing implementation results, diffs, risks, and rollback details.
12. Submit consequential changes to FounderApprovalGate (AWAITING_APPROVAL).
13. Persist lifecycle state and enable reliable restart recovery.

Anti-Reset Guarantee: Strictly zero use of git reset --hard, git clean, or git stash.
Founder Governance: Autonomous execution of untrusted code is disabled without explicit founder approval.
"""

from __future__ import annotations

import json
import logging
import os
import py_compile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..antigravity import AntigravityAdapter, sanitize_text
from ..context.decisions import DecisionCategory, DecisionLogger
from ..context.models import SessionReconstruction
from ..context.store import ContextStore
from ..council.engine import CouncilEngine
from ..paths import ACTIVE_WORKSPACE_ROOT, resolve_runtime_context_paths
from ..council.models import CouncilDossier, DeliberationOutcome, TaskComplexity, VerificationStatus
from ..task_store import TaskState, TaskStore
from .gate import FounderApprovalGate, GateApprovalError, RedLineViolationError
from .introspection import CodebaseIntrospector
from .isolation import OSIsolationManager
from .models import (
    IntrospectionReport,
    IsolationMode,
    IsolationProfile,
    ObjectiveState,
    ProposalStatus,
    SelfDevObjective,
    SelfDevProposal,
)
from .promotion import SafePromotionManager
from .workspace import WorkspaceIsolationError, WorkspaceManager

logger = logging.getLogger("milo.self_dev.runner")


class SelfDevRunnerError(Exception):
    """Base error for autonomous runner failures."""
    pass


class SecurityBoundaryViolationError(SelfDevRunnerError):
    """Raised when an action violates host isolation or execution policy."""
    pass


class RemediationLimitExceededError(SelfDevRunnerError):
    """Raised when an objective fails after reaching maximum remediation attempts."""
    pass


class AutonomousSelfDevRunner:
    """
    Autonomous Self-Development Runner connecting all executive, deliberation,
    workspace, verification, and governance components.
    """

    def __init__(
        self,
        workspace_root: str = ACTIVE_WORKSPACE_ROOT,
        coordinator: Optional[Any] = None,
        council_engine: Optional[CouncilEngine] = None,
        adapter: Optional[AntigravityAdapter] = None,
        workspace_manager: Optional[WorkspaceManager] = None,
        approval_gate: Optional[FounderApprovalGate] = None,
        promotion_manager: Optional[SafePromotionManager] = None,
        context_store: Optional[ContextStore] = None,
        decision_logger: Optional[DecisionLogger] = None,
        task_store: Optional[TaskStore] = None,
        isolation_manager: Optional[OSIsolationManager] = None,
        introspector: Optional[CodebaseIntrospector] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        ctx_paths = resolve_runtime_context_paths(self.workspace_root)
        self.task_store = task_store or TaskStore(storage_dir=str(self.workspace_root / "data" / "tasks"))
        self.context_store = context_store or ContextStore(
            workspace_root=str(self.workspace_root),
            task_store=self.task_store,
        )
        self.decision_logger = decision_logger or DecisionLogger(
            decisions_dir=str(ctx_paths["decisions_dir"])
        )
        self.adapter = adapter or AntigravityAdapter()
        self.approval_gate = approval_gate or FounderApprovalGate(workspace_root=str(self.workspace_root))
        self.workspace_manager = workspace_manager or WorkspaceManager(workspace_root=str(self.workspace_root))
        self.isolation_manager = isolation_manager or OSIsolationManager(workspace_root=str(self.workspace_root))
        self.promotion_manager = promotion_manager or SafePromotionManager(production_root=str(self.workspace_root))
        self.introspector = introspector or CodebaseIntrospector(
            workspace_root=str(self.workspace_root),
            context_store=self.context_store,
        )
        if coordinator is not None:
            self.coordinator = coordinator
        else:
            from ..coordinator import MiloCoordinator
            self.coordinator = MiloCoordinator(
                workspace_root=str(self.workspace_root),
                adapter=self.adapter,
                task_store=self.task_store,
                context_store=self.context_store,
                founder_gate=self.approval_gate,
            )
        self.council_engine = council_engine or CouncilEngine(
            adapter=self.adapter,
            gate=self.approval_gate,
            workspace_root=str(self.workspace_root),
        )

        self.objectives_dir = self.workspace_root / "data" / "objectives"
        self.objectives_dir.mkdir(parents=True, exist_ok=True)

    def _atomic_write_objective(self, obj: SelfDevObjective) -> None:
        """Atomically persist objective to disk."""
        target = self.objectives_dir / f"{obj.objective_id}.json"
        obj.updated_at = datetime.now(timezone.utc).isoformat()
        temp_fd, temp_dst = tempfile.mkstemp(dir=self.objectives_dir, prefix="obj_tmp_")
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
                json.dump(obj.to_dict(), f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_dst, target)
        except Exception:
            if os.path.exists(temp_dst):
                try:
                    os.unlink(temp_dst)
                except OSError:
                    pass
            raise

    def get_objective(self, objective_id: str) -> Optional[SelfDevObjective]:
        """Load objective from disk."""
        target = self.objectives_dir / f"{objective_id}.json"
        if not target.exists():
            return None
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        return SelfDevObjective.from_dict(data)

    def list_objectives(self) -> List[SelfDevObjective]:
        """List all persisted objectives in chronological order."""
        objs = []
        for p in sorted(self.objectives_dir.glob("*.json")):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                objs.append(SelfDevObjective.from_dict(data))
            except Exception as ex:
                logger.warning(f"Error reading objective file '{p}': {ex}")
        return objs

    # ---------------------------------------------------------------------------
    # Lifecycle Step 1 & 2: Ingest & Persist Objective
    # ---------------------------------------------------------------------------
    def submit_objective(
        self,
        objective_id: str,
        title: str,
        description: str,
        constraints: Optional[List[str]] = None,
        acceptance_criteria: Optional[List[str]] = None,
        category: str = "AUTONOMOUS_IMPROVEMENT",
        max_remediations: int = 3,
    ) -> SelfDevObjective:
        """Accept a founder objective and persist its requirements atomically."""
        if self.get_objective(objective_id) is not None:
            raise SelfDevRunnerError(f"Objective '{objective_id}' already exists.")

        obj = SelfDevObjective(
            objective_id=objective_id,
            title=title,
            description=description,
            category=category,
            constraints=constraints or [],
            acceptance_criteria=acceptance_criteria or [],
            state=ObjectiveState.RECEIVED,
            max_remediations=max_remediations,
        )
        self._atomic_write_objective(obj)
        logger.info(f"Ingested objective '{objective_id}': {title}")
        return obj

    # ---------------------------------------------------------------------------
    # Lifecycle Step 3: Reconstruct Relevant Context
    # ---------------------------------------------------------------------------
    def reconstruct_context(self, obj: SelfDevObjective) -> SessionReconstruction:
        """Reconstruct working executive context and founder memory."""
        reconstruction = self.context_store.reconstruct_session()
        obj.metadata["reconstructed_founder"] = reconstruction.founder_name
        obj.metadata["active_milestone"] = reconstruction.active_milestone
        obj.metadata["verified_invariants"] = reconstruction.verified_invariants
        obj.state = ObjectiveState.CONTEXT_RECONSTRUCTED
        self._atomic_write_objective(obj)
        logger.info(f"Reconstructed context for objective '{obj.objective_id}' (Milestone {reconstruction.active_milestone})")
        return reconstruction

    # ---------------------------------------------------------------------------
    # Lifecycle Step 4: Inspect Codebase Gaps
    # ---------------------------------------------------------------------------
    def inspect_codebase(self, obj: SelfDevObjective) -> IntrospectionReport:
        """Inspect current codebase and identify capability gaps."""
        report = self.introspector.inspect_codebase()
        obj.metadata["introspection"] = {
            "total_modules": report.total_modules,
            "total_tests": report.total_tests,
            "identified_gaps": report.identified_gaps,
            "open_limitations": report.open_limitations,
        }
        obj.state = ObjectiveState.INTROSPECTED
        self._atomic_write_objective(obj)
        logger.info(f"Codebase introspection complete for objective '{obj.objective_id}': {len(report.identified_gaps)} gap(s) found.")
        return report

    # ---------------------------------------------------------------------------
    # Lifecycle Step 5 & 6: Request Council Deliberation & Plan
    # ---------------------------------------------------------------------------
    def deliberate_plan(
        self,
        obj: SelfDevObjective,
        reconstruction: SessionReconstruction,
        report: IntrospectionReport,
        force_complexity: Optional[TaskComplexity] = None,
    ) -> CouncilDossier:
        """
        Request Council multi-model deliberation on the implementation plan.
        Produces an adversarial dialectic (proposer, challenger, rebuttal, arbitrator).
        """
        obj.state = ObjectiveState.COUNCIL_DELIBERATING
        self._atomic_write_objective(obj)

        objective_text = (
            f"TITLE: {obj.title}\n"
            f"REQUIREMENTS: {obj.description}\n"
            f"CONSTRAINTS:\n- " + "\n- ".join(obj.constraints or ["None specified"]) + "\n"
            f"ACCEPTANCE CRITERIA:\n- " + "\n- ".join(obj.acceptance_criteria or ["Automated passing verification", "Governance boundaries preserved"])
        )

        founder_mandates = list(reconstruction.verified_invariants)
        if reconstruction.founder_name:
            founder_mandates.insert(0, f"Sole Principal: {reconstruction.founder_name}")

        proj_state = {
            "active_milestone": reconstruction.active_milestone,
            "state_sequence": getattr(reconstruction, "state_sequence", 1),
            "milestone_status": "ACTIVE",
            "active_queue": "QUEUE_2.6.1A",
        }

        # Get recent architectural decisions
        recent_decisions = []
        try:
            raw_decs = self.decision_logger.list_decisions()
            for rd in raw_decs[-3:]:
                recent_decisions.append({
                    "title": rd.get("title", ""),
                    "decision": rd.get("decision", ""),
                })
        except Exception:
            pass

        # Deduplicate and prioritize gaps
        prioritized_gaps = report.identified_gaps[:3] if report.identified_gaps else []

        dossier = self.council_engine.deliberate(
            task_id=f"TASK-PLAN-{obj.objective_id}",
            objective=objective_text,
            founder_instructions=founder_mandates,
            security_invariants=reconstruction.verified_invariants,
            project_state=proj_state,
            architectural_decisions=recent_decisions,
            codebase_gaps=prioritized_gaps,
            consequential=False,  # Deliberation phase itself is informational
            force_complexity=force_complexity,
        )

        obj.council_task_id = dossier.task_id
        obj.metadata["council_recommendation"] = dossier.synthesized_recommendation
        obj.metadata["council_uncertainty_score"] = dossier.uncertainty_score
        obj.metadata["council_dissent_count"] = len(dossier.dissents)
        delib_outcome = getattr(dossier, "deliberation_outcome", DeliberationOutcome.FULL_COUNCIL_SUCCESS)
        obj.metadata["deliberation_outcome"] = delib_outcome.value if hasattr(delib_outcome, "value") else str(delib_outcome)
        obj.metadata["consensus_reached"] = dossier.consensus_reached
        if dossier.rounds:
            first_round = dossier.rounds[0]
            obj.metadata["council_roles"] = {
                "proposer": getattr(first_round.proposer_contribution, "model_id", None),
                "challenger": getattr(first_round.challenger_contribution, "model_id", None) if first_round.challenger_contribution else None,
                "arbitrator": dossier.metadata.get("arbitrator_model"),
            }
        if dossier.metadata.get("pruning_report"):
            obj.metadata["council_pruning"] = dossier.metadata["pruning_report"]

        # Council Truthfulness Mandate: A deliberation failure must NEVER transition to PLAN_APPROVED
        if delib_outcome == DeliberationOutcome.DELIBERATION_FAILED:
            obj.state = ObjectiveState.FAILED
            obj.error = f"Council deliberation failed ({delib_outcome.value}): {dossier.synthesized_recommendation}"
            self._atomic_write_objective(obj)
            raise SelfDevRunnerError(obj.error)

        # Extract criteria if not already explicit
        if not obj.acceptance_criteria:
            obj.acceptance_criteria = [
                "100% automated passing verification without host privilege escalation",
                "Strict preservation of immutable governance red lines",
                "Atomic rollback verification and diff documentation",
            ]

        obj.state = ObjectiveState.PLAN_APPROVED
        self._atomic_write_objective(obj)
        logger.info(f"Council deliberation completed for objective '{obj.objective_id}'. State: PLAN_APPROVED (Outcome: {delib_outcome.value})")
        return dossier

    # ---------------------------------------------------------------------------
    # Lifecycle Step 7: Create Isolated Development Workspace
    # ---------------------------------------------------------------------------
    def stage_workspace(self, obj: SelfDevObjective) -> Path:
        """Provision a clean, isolated development workspace."""
        ws_path = self.workspace_manager.create_isolated_workspace(obj.objective_id)
        obj.workspace_path = str(ws_path)
        obj.state = ObjectiveState.WORKSPACE_STAGED
        self._atomic_write_objective(obj)
        logger.info(f"Staged isolated workspace for '{obj.objective_id}' at {ws_path}")
        return ws_path

    # ---------------------------------------------------------------------------
    # Lifecycle Step 8: Delegate Bounded Implementation Work
    # ---------------------------------------------------------------------------
    def execute_implementation(
        self,
        obj: SelfDevObjective,
        ws_path: Path,
        implementation_fn: Optional[Callable[[Path], Dict[str, str]]] = None,
    ) -> Dict[str, str]:
        """
        Delegate bounded implementation work into the isolated workspace.
        Does not touch production files.
        Transitions explicitly through:
        IMPLEMENTATION_REQUESTED -> CLI_EXECUTION_STARTED -> CLI_EXECUTION_COMPLETED.
        """
        obj.state = ObjectiveState.IMPLEMENTATION_REQUESTED
        self._atomic_write_objective(obj)

        if implementation_fn is not None:
            # Explicitly record test harness / callback execution mode
            obj.metadata["cli_execution"] = {
                "adapter_invoked": False,
                "execution_mode": "HARNESS_FUNCTION",
                "function_name": getattr(implementation_fn, "__name__", "custom_callback"),
            }
            self._atomic_write_objective(obj)
            files_modified = implementation_fn(ws_path)
        else:
            # Real bounded AntigravityAdapter CLI execution
            obj.state = ObjectiveState.CLI_EXECUTION_STARTED
            self._atomic_write_objective(obj)

            task_prompt = (
                f"OBJECTIVE: {obj.title}\n"
                f"REQUIREMENTS: {obj.description}\n"
                f"WORKSPACE: {ws_path}\n"
                f"Provide a comprehensive, structured technical documentation report proposing three evidence-backed improvements to MILO's context engine.\n"
                f"Do not invoke external tools or commands. Return the complete Markdown documentation text directly in your response."
            )

            result = self.adapter.execute_prompt(
                prompt=task_prompt,
                workspace=str(ws_path),
                model="gemini-4-hydrogen-medium",
            )

            obj.state = ObjectiveState.CLI_EXECUTION_COMPLETED

            is_mock = (
                type(self.adapter).__name__ == "MagicMock"
                or type(getattr(self.adapter, "execute_prompt", None)).__name__ == "MagicMock"
            )

            obj.metadata["cli_execution"] = {
                "adapter_invoked": True,
                "execution_mode": "MOCK_CLI" if is_mock else "LIVE_CLI",
                "cli_path": getattr(self.adapter, "cli_path", "agy.exe"),
                "pid": getattr(result, "pid", None),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "gemini-4-hydrogen-medium",
                "status": result.status,
                "exit_code": result.exit_code,
                "duration_seconds": result.duration_seconds,
                "conversation_id": result.conversation_id,
                "raw_stdout_bytes": len(result.raw_stdout or ""),
                "raw_stderr_bytes": len(result.raw_stderr or ""),
                "error": result.error,
            }
            self._atomic_write_objective(obj)

            if result.status != "SUCCESS" or result.exit_code != 0:
                err_msg = f"Antigravity CLI execution failed with status '{result.status}' (code {result.exit_code}): {result.error}"
                logger.error(err_msg)
                raise SelfDevRunnerError(err_msg)

            response_text = result.response or ""

            # 1. Primary deliverable: technical specification in docs/
            docs_dir = ws_path / "docs"
            docs_dir.mkdir(parents=True, exist_ok=True)
            doc_target = docs_dir / "CONTEXT_ENGINE_IMPROVEMENTS.md"
            doc_target.write_text(response_text, encoding="utf-8")

            # 2. Executive run summary in IMPLEMENTATION_SUMMARY.md
            import hashlib
            doc_hash = hashlib.sha256(response_text.encode("utf-8")).hexdigest()
            summary_content = (
                f"# Autonomous Implementation Summary\n\n"
                f"- **Objective ID:** `{obj.objective_id}`\n"
                f"- **Title:** {obj.title}\n"
                f"- **Execution Timestamp:** {datetime.now(timezone.utc).isoformat()}\n"
                f"- **Generating Model:** {obj.metadata.get('cli_execution', {}).get('model', 'gemini-4-hydrogen-medium')}\n"
                f"- **Conversation ID:** `{obj.metadata.get('cli_execution', {}).get('conversation_id', 'N/A')}`\n"
                f"- **Subprocess PID:** `{obj.metadata.get('cli_execution', {}).get('pid', 'N/A')}`\n"
                f"- **Primary Deliverable:** `docs/CONTEXT_ENGINE_IMPROVEMENTS.md` ({len(response_text)} characters, SHA-256: `{doc_hash}`)\n"
                f"- **Status:** IMPLEMENTATION_COMPLETED (Pending Verification & Founder Approval)\n\n"
                f"## Deliverable Overview\n"
                f"{response_text[:400]}...\n"
            )
            summary_path = ws_path / "IMPLEMENTATION_SUMMARY.md"
            summary_path.write_text(summary_content, encoding="utf-8")

            files_modified = {
                "docs/CONTEXT_ENGINE_IMPROVEMENTS.md": response_text,
                "IMPLEMENTATION_SUMMARY.md": summary_content,
            }

        logger.info(f"Implementation executed for '{obj.objective_id}': {len(files_modified)} file(s) generated.")
        return files_modified

    # ---------------------------------------------------------------------------
    # Lifecycle Step 9: Collect Diffs & Evidence
    # ---------------------------------------------------------------------------
    def collect_diffs_and_evidence(
        self,
        obj: SelfDevObjective,
        ws_path: Path,
        target_files: List[str],
    ) -> Dict[str, str]:
        """Compute unified diffs against production for all staged files."""
        diffs = {}
        for rel_path in target_files:
            diff = self.workspace_manager.generate_diff(ws_path, rel_path)
            diffs[rel_path] = diff
        obj.metadata["diffs_collected"] = list(diffs.keys())
        self._atomic_write_objective(obj)
        return diffs

    # ---------------------------------------------------------------------------
    # Lifecycle Step 10: Perform Independent Verification (Strict Security Boundary)
    # ---------------------------------------------------------------------------
    def verify_solution(
        self,
        obj: SelfDevObjective,
        ws_path: Path,
        target_files: List[str],
        custom_verifier: Optional[Callable[[Path], Tuple[bool, str]]] = None,
    ) -> Dict[str, Any]:
        """
        Verify the implemented solution under strict host isolation boundaries:
        1. Compiles Python files to check syntax without executing arbitrary module code.
        2. Enforces Governance Red Lines (prohibiting unauthorized modification of USER.md, SOUL.md, gate.py).
        3. Evaluates OS isolation profile.
        4. Runs bounded custom verifier if provided.
        """
        obj.state = ObjectiveState.VERIFICATION_PERFORMED
        self._atomic_write_objective(obj)

        errors = []
        verified_files = []

        # 1. Syntax check on all generated Python files
        for rel_path in target_files:
            file_path = ws_path / rel_path
            if file_path.exists() and file_path.suffix == ".py":
                try:
                    py_compile.compile(str(file_path), doraise=True)
                    verified_files.append(rel_path)
                except py_compile.PyCompileError as pe:
                    errors.append(f"Syntax compilation error in '{rel_path}': {pe}")

        # 2. Check Governance Red Lines
        for rel_path in target_files:
            for immutable in FounderApprovalGate.IMMUTABLE_FILE_PATTERNS:
                if rel_path.replace("\\", "/").endswith(immutable):
                    raise RedLineViolationError(f"Governance Red Line Violation: target file '{rel_path}' is immutable.")

        # 3. Security Boundary Audit: No unrestricted execution of untrusted code on host
        isolation_profile = self.isolation_manager.evaluate_isolation_profile(ws_path)
        if not isolation_profile.is_os_sandbox_active:
            # Document restriction
            logger.info("Host isolation audit: OS sandbox inactive. Autonomous host code execution disabled.")

        # 4. Optional Custom Verifier
        verifier_output = "No custom verifier provided."
        verifier_passed = True
        if custom_verifier is not None:
            try:
                raw = custom_verifier(ws_path)
                if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[0], bool):
                    verifier_passed, verifier_output = raw
                else:
                    verifier_passed = False
                    verifier_output = f"Malformed verifier result: {raw}"
            except Exception as ve:
                verifier_passed = False
                verifier_output = f"Verifier exception: {ve}"

        if not verifier_passed:
            errors.append(f"Custom verifier failed: {verifier_output}")

        is_success = len(errors) == 0
        verification_report = {
            "passed": is_success,
            "errors": errors,
            "syntax_verified_files": verified_files,
            "verifier_output": verifier_output,
            "isolation_profile": isolation_profile.to_dict(),
        }
        obj.metadata["verification_report"] = verification_report
        self._atomic_write_objective(obj)
        return verification_report

    # ---------------------------------------------------------------------------
    # Lifecycle Step 11 & 12: Package Proposal & Submit to Founder Approval Gate
    # ---------------------------------------------------------------------------
    def package_and_submit_proposal(
        self,
        obj: SelfDevObjective,
        target_files: List[str],
        diffs: Dict[str, str],
        verification_report: Dict[str, Any],
    ) -> SelfDevProposal:
        """
        Package implementation into a formal SelfDevProposal and submit to FounderApprovalGate.
        Transitions state to AWAITING_FOUNDER_DECISION.
        """
        proposal_id = f"PROP-{obj.objective_id}"
        proposal = SelfDevProposal(
            proposal_id=proposal_id,
            title=obj.title,
            description=obj.description,
            category=obj.category,
            target_files=target_files,
            diffs=diffs,
            test_results={
                "verification_passed": verification_report.get("passed", False),
                "errors": verification_report.get("errors", []),
                "syntax_verified": verification_report.get("syntax_verified_files", []),
                "verifier_output": verification_report.get("verifier_output", ""),
            },
            status=ProposalStatus.AWAITING_APPROVAL,
            isolation_profile=verification_report.get("isolation_profile"),
            founder_approved=False,
        )

        # Submit proposal to Founder Approval Gate
        submitted_prop = self.approval_gate.submit_proposal(proposal)

        # Log Architectural Decision Record
        self.decision_logger.log_decision(
            title=f"Autonomous Self-Dev Proposal: {obj.title}",
            decision=f"Proposal '{proposal_id}' submitted to Founder Approval Gate for review.",
            rationale=f"Deliberated by Council (Task {obj.council_task_id}) and verified in isolated workspace.",
            category=DecisionCategory.ARCHITECTURE,
            context=f"Objective ID: {obj.objective_id}",
        )

        obj.proposal_id = submitted_prop.proposal_id
        obj.state = ObjectiveState.PROPOSAL_SUBMITTED
        self._atomic_write_objective(obj)

        obj.state = ObjectiveState.AWAITING_FOUNDER_DECISION
        self._atomic_write_objective(obj)

        # Update ContextStore objective status if available
        if hasattr(self, "context_store") and self.context_store:
            try:
                state = self.context_store.get_project_state()
                state.active_objective_id = obj.objective_id
                state.objective_status = obj.state.value
                self.context_store.save_project_state(state)
            except Exception as e:
                logger.warning(f"Could not update ContextStore objective status: {e}")

        logger.info(f"Proposal '{proposal_id}' successfully submitted for founder decision.")
        return submitted_prop

    # ---------------------------------------------------------------------------
    # End-to-End Orchestrator: Execute Complete Objective Lifecycle
    # ---------------------------------------------------------------------------
    def execute_objective(
        self,
        objective_id: str,
        title: str,
        description: str,
        constraints: Optional[List[str]] = None,
        acceptance_criteria: Optional[List[str]] = None,
        category: str = "AUTONOMOUS_IMPROVEMENT",
        implementation_fn: Optional[Callable[[Path], Dict[str, str]]] = None,
        verifier_fn: Optional[Callable[[Path], Tuple[bool, str]]] = None,
        max_remediations: int = 3,
        force_complexity: Optional[TaskComplexity] = None,
    ) -> SelfDevObjective:
        """
        Execute the full autonomous self-development lifecycle for an objective:
        1. Ingest & persist
        2. Reconstruct context
        3. Introspect codebase
        4. Council deliberation & plan approval
        5. Workspace staging
        6. Bounded implementation with retry/remediation loop (up to max_remediations)
        7. Collect diffs
        8. Independent verification
        9. Proposal packaging & Founder Approval Gate submission
        """
        # 1. Ingest & Persist
        obj = self.submit_objective(
            objective_id=objective_id,
            title=title,
            description=description,
            constraints=constraints,
            acceptance_criteria=acceptance_criteria,
            category=category,
            max_remediations=max_remediations,
        )

        try:
            # 2. Reconstruct context
            reconstruction = self.reconstruct_context(obj)

            # 3. Introspect codebase
            report = self.inspect_codebase(obj)

            # 4. Council Deliberation
            self.deliberate_plan(obj, reconstruction, report, force_complexity=force_complexity)

            # 5. Stage Workspace
            ws_path = self.stage_workspace(obj)

            # Remediation Loop
            remediation_attempts = 0
            verification_report: Dict[str, Any] = {}
            target_files: List[str] = []
            diffs: Dict[str, str] = {}

            while remediation_attempts < obj.max_remediations:
                remediation_attempts += 1
                obj.remediation_count = remediation_attempts

                # 6. Execute Implementation
                files_dict = self.execute_implementation(obj, ws_path, implementation_fn)
                target_files = list(files_dict.keys())

                # 7. Collect Diffs
                diffs = self.collect_diffs_and_evidence(obj, ws_path, target_files)

                # 8. Verify Solution
                verification_report = self.verify_solution(obj, ws_path, target_files, verifier_fn)

                if verification_report["passed"]:
                    break
                else:
                    logger.warning(
                        f"Objective '{objective_id}' verification failed attempt {remediation_attempts}/{obj.max_remediations}: "
                        f"{verification_report['errors']}"
                    )

            if not verification_report.get("passed", False):
                obj.state = ObjectiveState.FAILED
                obj.error = f"Verification failed after {remediation_attempts} attempt(s): {verification_report.get('errors')}"
                self._atomic_write_objective(obj)
                raise RemediationLimitExceededError(obj.error)

            # 9. Package & Submit Proposal to Founder Approval Gate
            self.package_and_submit_proposal(obj, target_files, diffs, verification_report)
            return obj

        except RedLineViolationError as rle:
            obj.state = ObjectiveState.FAILED
            obj.error = f"Governance Red Line Violation: {rle}"
            self._atomic_write_objective(obj)
            logger.error(f"Objective '{objective_id}' blocked by red lines: {rle}")
            raise
        except Exception as ex:
            if obj.state not in (ObjectiveState.COMPLETED, ObjectiveState.AWAITING_FOUNDER_DECISION):
                obj.state = ObjectiveState.FAILED
                obj.error = f"Lifecycle error: {type(ex).__name__}: {str(ex)}"
                self._atomic_write_objective(obj)
            logger.error(f"Objective '{objective_id}' execution failed: {ex}")
            raise

    # ---------------------------------------------------------------------------
    # Lifecycle Step 13: Reliable Restart Recovery
    # ---------------------------------------------------------------------------
    def recover_in_flight_objectives(self) -> List[SelfDevObjective]:
        """
        Scan for any non-terminal in-flight objectives following a system restart.
        Marks incomplete or crashed objectives as INTERRUPTED so they can be inspected
        or safely resumed without corrupting production.
        """
        recovered = []
        for obj in self.list_objectives():
            if obj.state in (
                ObjectiveState.RECEIVED,
                ObjectiveState.CONTEXT_RECONSTRUCTED,
                ObjectiveState.INTROSPECTED,
                ObjectiveState.COUNCIL_DELIBERATING,
                ObjectiveState.PLAN_APPROVED,
                ObjectiveState.WORKSPACE_STAGED,
                ObjectiveState.IMPLEMENTATION_REQUESTED,
                ObjectiveState.CLI_EXECUTION_STARTED,
                ObjectiveState.CLI_EXECUTION_COMPLETED,
                ObjectiveState.IMPLEMENTING,
                ObjectiveState.VERIFICATION_PERFORMED,
                ObjectiveState.VERIFYING,
                ObjectiveState.PROPOSAL_SUBMITTED,
            ):
                logger.warning(f"Found in-flight interrupted objective '{obj.objective_id}' in state '{obj.state.value}'. Marking INTERRUPTED.")
                obj.state = ObjectiveState.INTERRUPTED
                obj.error = "Interrupted by system restart or process termination before proposal submission."
                self._atomic_write_objective(obj)
                recovered.append(obj)
            elif obj.state == ObjectiveState.AWAITING_FOUNDER_DECISION:
                # Valid stable state awaiting human decision
                recovered.append(obj)

        return recovered
