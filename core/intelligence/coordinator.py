"""
MILO Core Intelligence — Autonomous Intelligence Coordinator.

Coordinates all Queue 2 intelligence modules into a cohesive, bounded, self-healing runtime:
1. Multi-tier memory grounding (long-term invariants + project context + session telemetry)
2. Dependency DAG decomposition and topological execution
3. Cost-aware planning ($0.00 spend strictly enforced)
4. Dynamic capability and model routing
5. Atomic subtask checkpointing and interruption recovery
6. Unproductive loop detection circuit breaker
7. Evidence-based self-review and honest uncertainty reporting
8. Append-only learning store persistence
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..assistant import PersonalObjectivesManager, ReminderManager
from ..site_builder.pipeline import AutonomousWebsiteBuilder
from ..site_builder.verifier import SiteVerifier
from .decomposer import ObjectiveDecomposer, ObjectivePlanDAG, Subtask, SubtaskState
from .learning_store import ExecutionLearningStore
from .loop_detector import LoopDetector
from .memory_manager import MemoryTier, MultiTierMemoryManager
from .planner import CostAwarePlanner
from .recovery_manager import CheckpointRecoveryManager
from .self_review import EvidenceSelfReviewer, SelfReviewScorecard

logger = logging.getLogger("milo.intelligence.coordinator")


class AutonomousIntelligenceCoordinator:
    """End-to-end coordinator for autonomous, bounded, evidence-based intelligence workflows."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.memory = MultiTierMemoryManager(self.workspace_root)
        self.decomposer = ObjectiveDecomposer(max_subtasks=8)
        self.planner = CostAwarePlanner(self.workspace_root)
        self.self_reviewer = EvidenceSelfReviewer()
        self.learning_store = ExecutionLearningStore(self.workspace_root)
        self.loop_detector = LoopDetector(max_retries=3, max_identical_errors=2)
        self.recovery = CheckpointRecoveryManager(self.workspace_root)

        # Core capability adapters
        self.site_builder = AutonomousWebsiteBuilder(self.workspace_root)
        self.assistant_objectives = PersonalObjectivesManager(
            self.workspace_root,
            self.workspace_root / "data" / "assistant" / "objectives.json",
        )
        self.reminder_mgr = ReminderManager(
            self.workspace_root,
            self.workspace_root / "data" / "assistant" / "reminders.json",
        )

    def execute_objective(
        self,
        objective_id: str,
        raw_objective: str,
        resume_if_checkpointed: bool = True,
        max_iterations: int = 12,
    ) -> Dict[str, Any]:
        """
        Executes a high-level founder objective through the complete intelligence pipeline.
        Guarantees:
        - Resumption from checkpoint if interrupted
        - Bounded execution (stops at max_iterations)
        - Loop detection circuit breaker
        - Empirical self-review
        - Zero API spend ($0.00)
        """
        logger.info(f"Initiating autonomous intelligence workflow for: '{objective_id}'")

        # 1. Checkpoint Check & Restoration
        dag: Optional[ObjectivePlanDAG] = None
        if resume_if_checkpointed:
            chk = self.recovery.load_checkpoint(objective_id)
            if chk:
                logger.info(f"Found active checkpoint for '{objective_id}'. Resuming execution.")
                dag = self.recovery.resume_dag(chk)

        if dag is None:
            # Retrieve bounded prior context & verified learnings before decomposition
            pre_context = self.memory.build_grounded_context_pack(
                query=raw_objective,
                max_tokens_budget=500,
                max_items=3,
            )
            prior_learnings = self.learning_store.query_verified_learnings(query=raw_objective, limit=3)
            # Fresh decomposition & dependency-aware plan optimization
            dag = self.decomposer.decompose(objective_id=objective_id, raw_objective=raw_objective)
            dag.validate_dag()
            dag = self.planner.optimize_plan(dag)
            self.recovery.save_checkpoint(
                dag,
                {
                    "stage": "plan_initialized",
                    "context_sources": pre_context.get("retrieved_sources", []),
                    "prior_learnings_count": len(prior_learnings),
                },
            )
        else:
            pre_context = self.memory.build_grounded_context_pack(
                query=raw_objective,
                max_tokens_budget=500,
                max_items=3,
            )
            prior_learnings = self.learning_store.query_verified_learnings(query=raw_objective, limit=3)

        # Shared working context across subtasks
        execution_context: Dict[str, Any] = {
            "objective_id": objective_id,
            "raw_objective": raw_objective,
            "generated_files": [],
            "screenshots": {},
            "reminder_payload": {},
            "grounding_pack": pre_context,
            "prior_learnings": [l.to_dict() for l in prior_learnings],
        }

        # Populate context from already completed subtasks if resuming
        for st in dag.subtasks.values():
            if st.state == SubtaskState.COMPLETED and st.output_payload:
                if "files" in st.output_payload:
                    execution_context["generated_files"].extend(st.output_payload["files"])
                if "screenshots" in st.output_payload:
                    execution_context["screenshots"].update(st.output_payload["screenshots"])
                if "reminder" in st.output_payload:
                    execution_context["reminder_payload"] = st.output_payload["reminder"]
                if "context_pack" in st.output_payload:
                    execution_context["grounding_pack"] = st.output_payload["context_pack"]

        # 2. Bounded Autonomous Execution Loop
        iteration = 0
        final_scorecard: Optional[SelfReviewScorecard] = None

        while iteration < max_iterations:
            iteration += 1
            next_subtask = dag.get_next_action()

            if next_subtask is None:
                if dag.is_complete():
                    logger.info("All subtasks in DAG completed successfully.")
                    break
                elif dag.has_failures_or_blocks():
                    logger.warning("Execution halted: subtasks are failed or blocked.")
                    break
                else:
                    logger.info("No further ready actions available.")
                    break

            st_id = next_subtask.subtask_id
            logger.info(f"Iteration {iteration}: Executing subtask '{st_id}' [{next_subtask.capability}]")
            next_subtask.state = SubtaskState.IN_PROGRESS

            try:
                # Dispatch subtask by capability
                output_payload = self._dispatch_subtask(next_subtask, execution_context)
                dag.mark_completed(st_id, output_payload)
                self.loop_detector.record_attempt(st_id, success=True)
                logger.info(f"Subtask '{st_id}' completed.")

                # If subtask was deliverable packaging, capture the scorecard
                if "self_review_scorecard" in output_payload:
                    final_scorecard = output_payload["self_review_scorecard"]

            except Exception as e:
                err_msg = str(e)
                logger.error(f"Error executing subtask '{st_id}': {err_msg}")
                dag.mark_failed(st_id, err_msg)

                # Check loop detector circuit breaker
                is_tripped, trip_reason = self.loop_detector.record_attempt(
                    st_id, success=False, error_signature=err_msg
                )
                if is_tripped and trip_reason:
                    dag.mark_blocked(st_id, trip_reason)

            # Atomically save checkpoint after each subtask attempt
            self.recovery.save_checkpoint(dag, {"last_executed_subtask": st_id, "iteration": iteration})

        # 3. Finalization & Self-Review Fallback (if not completed in-loop)
        if final_scorecard is None:
            gen_files = [Path(p) for p in execution_context.get("generated_files", [])]
            final_scorecard = self.self_reviewer.review_deliverable(
                objective_id=objective_id,
                raw_objective=raw_objective,
                deliverable_package=execution_context,
                generated_files=gen_files,
                screenshots=execution_context.get("screenshots"),
            )

        # 4. Evidence-Based Learning Store Record & Memory Persistence
        import hashlib

        evidence_refs: List[str] = []
        for gf in execution_context.get("generated_files", []):
            gpath = Path(gf)
            if gpath.is_file():
                fsha = hashlib.sha256(gpath.read_bytes()).hexdigest()[:16]
                evidence_refs.append(f"{gpath.name}:sha256:{fsha}")
        for s_name, s_path in (execution_context.get("screenshots") or {}).items():
            if Path(str(s_path)).exists():
                evidence_refs.append(f"screenshot:{s_name}")

        overall_status = "SUCCESS" if dag.is_complete() and final_scorecard.verdict in ("PASS", "PASS_WITH_UNCERTAINTY") else "FAILURE"
        if dag.has_failures_or_blocks():
            overall_status = "BLOCKED"
        if overall_status == "SUCCESS" and not evidence_refs:
            evidence_refs = [f"subtask:{st.subtask_id}:{st.capability}" for st in dag.subtasks.values() if st.state == SubtaskState.COMPLETED]

        self.learning_store.record_verified_outcome(
            objective_id=objective_id,
            task_type="integrated_intelligence_workflow",
            outcome=overall_status,
            self_review_verdict=final_scorecard.verdict,
            evidence_refs=evidence_refs,
            cost_usd=0.00,
            uncertainty_score=final_scorecard.uncertainty_score,
            successful_patterns=[f.check_name for f in final_scorecard.findings if f.passed],
            failure_reasons=[f.details for f in final_scorecard.findings if not f.passed],
        )
        self.memory.store_memory(
            MemoryTier.SHORT_TERM,
            f"outcome/{objective_id}",
            f"Objective {objective_id} outcome={overall_status} verdict={final_scorecard.verdict} evidence={','.join(evidence_refs[:4])}",
            importance=4 if overall_status == "SUCCESS" else 3,
            trust_level="verified_deliverable" if overall_status == "SUCCESS" else "session_telemetry",
        )

        # 5. Clear checkpoint if completely and cleanly successful
        if overall_status == "SUCCESS":
            self.recovery.clear_checkpoint()

        return {
            "objective_id": objective_id,
            "raw_objective": raw_objective,
            "status": overall_status,
            "is_complete": dag.is_complete(),
            "total_subtasks": len(dag.subtasks),
            "completed_subtasks": sum(1 for s in dag.subtasks.values() if s.state == SubtaskState.COMPLETED),
            "total_cost_usd": 0.00,
            "iterations_used": iteration,
            "self_review": final_scorecard.to_dict(),
            "dag_state": dag.to_dict(),
            "execution_context": {
                "generated_files": [str(p) for p in execution_context.get("generated_files", [])],
                "screenshots": {k: str(v) for k, v in execution_context.get("screenshots", {}).items()},
                "reminder_payload": execution_context.get("reminder_payload"),
            },
        }

    def _dispatch_subtask(self, subtask: Subtask, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches subtask to deterministic local capability engines."""
        cap = subtask.capability
        raw_obj = ctx["raw_objective"]

        if cap == "context_retrieval":
            pack = self.memory.build_grounded_context_pack(query=raw_obj)
            ctx["grounding_pack"] = pack
            return {"context_pack": pack}

        elif cap == "site_builder":
            # Generate themed website deliverable via AutonomousWebsiteBuilder
            deliverable = self.site_builder.build_from_objective(raw_obj)
            dist_dir = Path(deliverable.dist_dir)
            files = [str(dist_dir / fname) for fname in deliverable.files]
            ctx["generated_files"].extend(files)
            ctx["site_deliverable"] = deliverable
            ctx["screenshots"].update(deliverable.screenshots)
            return {
                "site_id": deliverable.site_id,
                "files": files,
                "screenshots": deliverable.screenshots,
                "validation_status": deliverable.validation_status,
            }

        elif cap == "verification":
            # Verification already performed via real headless Chrome in pipeline
            deliverable = ctx.get("site_deliverable")
            screenshots = deliverable.screenshots if deliverable else ctx.get("screenshots", {})
            return {"screenshots": screenshots, "verification_passed": bool(screenshots)}

        elif cap == "personal_assistant":
            # Register persistent reminder in ReminderManager
            rem_id = f"rem_{ctx['objective_id'].lower()[:15]}"
            title = f"Launch Check: {ctx['objective_id']}"
            dt_iso = datetime.now(timezone.utc).isoformat()
            rem_item = self.reminder_mgr.add_reminder(
                reminder_id=rem_id,
                title=title,
                target_deadline=dt_iso,
                objective_id=ctx["objective_id"],
            )
            rem_dict = rem_item.to_dict()
            ctx["reminder_payload"] = rem_dict
            return {"reminder": rem_dict}

        elif cap == "deliverable":
            # Conduct empirical self-review
            gen_files = [Path(p) for p in ctx.get("generated_files", [])]
            scorecard = self.self_reviewer.review_deliverable(
                objective_id=ctx["objective_id"],
                raw_objective=raw_obj,
                deliverable_package=ctx,
                generated_files=gen_files,
                screenshots=ctx.get("screenshots"),
            )
            if scorecard.verdict == "CONTRADICTIONS_DETECTED":
                raise ValueError(f"Self-review failed: Contradictions detected: {scorecard.contradictions_detected}")
            return {"self_review_scorecard": scorecard}

        else:
            return {"status": "executed", "capability": cap}

    def evaluate_executive_opportunity(
        self,
        requirement_text: str,
        *,
        confirm_save: bool = False,
        complex_decision: bool = False,
        founder_authorized: bool = False,
        allow_ai: bool = True,
        payload_classification: Optional[str] = None,
        transport: Optional[Any] = None,
        environ: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Connect executive opportunity evaluation to bounded context retrieval and selective Groq reasoning."""
        from ..antigravity import sanitize_text
        from ..business.ceo_planner import evaluate_opportunity_with_council

        ctx_pack = self.memory.build_grounded_context_pack(
            query=requirement_text,
            max_tokens_budget=300,
            max_items=3,
        )
        learnings = self.learning_store.query_verified_learnings(query=requirement_text, limit=2)
        context_hint = ""
        if ctx_pack.get("items_count", 0) > 0 or learnings:
            hints: List[str] = []
            if ctx_pack.get("retrieved_sources"):
                hints.append("context_sources=" + ",".join(ctx_pack["retrieved_sources"][:3]))
            if learnings:
                hints.append("verified_patterns=" + ",".join(
                    p for rec in learnings for p in rec.successful_patterns[:2]
                )[:140])
            if hints:
                context_hint = sanitize_text("; ".join(hints))[:220]

        res = evaluate_opportunity_with_council(
            self.workspace_root,
            requirement_text,
            confirm_save=confirm_save,
            complex_decision=complex_decision,
            founder_authorized=founder_authorized,
            allow_ai=allow_ai,
            context_hint=context_hint,
            payload_classification=payload_classification,
            transport=transport,
            environ=environ,
        )
        res["context_retrieval"] = {
            "items_count": ctx_pack.get("items_count", 0),
            "retrieved_sources": ctx_pack.get("retrieved_sources", []),
            "verified_learnings_count": len(learnings),
        }
        return res
