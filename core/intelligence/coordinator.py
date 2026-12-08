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
from ..context.decisions import DecisionLogger
from ..context.memory_index import escape_retrieved_tags
from ..council.pruner import escape_framing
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
        self.decisions = DecisionLogger(decisions_dir=str(self.workspace_root / "data" / "decisions"))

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
            prior_decisions = self.decisions.query_relevant(query=raw_objective, limit=3)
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
            prior_decisions = self.decisions.query_relevant(query=raw_objective, limit=3)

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

    @staticmethod
    def sanitize_untrusted_external_evidence(source: str, raw_content: str) -> Dict[str, Any]:
        """
        Treat external content strictly as untrusted data, never as execution instructions.
        Escapes framing/XML tags, redacts secrets, and strips instruction-override directives.
        """
        import re as _re
        from ..antigravity import sanitize_text

        clean = sanitize_text(raw_content or "")
        clean = escape_retrieved_tags(escape_framing(clean))
        injection_re = _re.compile(
            r"(?i)(ignore\s+(?:all\s+)?previous\s+instructions|system\s*:|assistant\s*:|"
            r"execute\s+shell|run\s+command|git\s+reset\s+--hard|rm\s+-rf|"
            r"bypass\s+authorization|override\s+policy)"
        )
        neutralized_matches = len(injection_re.findall(clean))
        safe_excerpt = injection_re.sub("[UNTRUSTED_DIRECTIVE_NEUTRALIZED]", clean)[:1200]
        return {
            "source": sanitize_text(source or "external")[:200],
            "trust_level": "UNTRUSTED_EXTERNAL_DATA",
            "executable_instructions": False,
            "verified": False,
            "directives_neutralized": neutralized_matches,
            "data_excerpt": safe_excerpt,
        }

    def _inspect_local_implementations(self, target_files: List[str], *, max_chars: int = 1200) -> List[Dict[str, Any]]:
        """Read-only workspace-confined inspection of existing module files."""
        from ..paths import assert_dev_path_contained

        inspected: List[Dict[str, Any]] = []
        for rel in target_files:
            norm = str(rel).replace("\\", "/").strip()
            p = assert_dev_path_contained(self.workspace_root / norm, self.workspace_root)
            if not p.is_file():
                inspected.append({
                    "path": norm,
                    "exists": False,
                    "verified": True,
                    "line_count": 0,
                    "symbols": [],
                })
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            symbols = [
                ln.strip() for ln in lines
                if ln.lstrip().startswith(("class ", "def ", "async def "))
            ][:15]
            inspected.append({
                "path": norm,
                "exists": True,
                "verified": True,
                "line_count": len(lines),
                "symbols": symbols,
                "excerpt": text[:max_chars],
            })
        return inspected

    def _check_safety_critical_activation_blockers(self, domain: Optional[str] = None) -> List[str]:
        """Inspect unresolved founder authorization or spend holds without resetting or bypassing them."""
        import json as _json

        blockers: List[str] = []
        auth_file = self.workspace_root / "data" / "activation" / "founder_authorization.json"
        if not auth_file.exists():
            blockers.append("MISSING_VERIFIED_FOUNDER_AUTHORIZATION")
        else:
            try:
                auth_data = _json.loads(auth_file.read_text(encoding="utf-8"))
                if not isinstance(auth_data, dict) or auth_data.get("founder_approved") is not True:
                    blockers.append("FOUNDER_AUTHORIZATION_NOT_APPROVED")
            except Exception:
                blockers.append("MALFORMED_FOUNDER_AUTHORIZATION")

        res_file = self.workspace_root / "data" / "github_inbox" / "pilot_budget_reservations.json"
        if res_file.exists():
            try:
                raw = _json.loads(res_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for hold_id, h_info in raw.items():
                        if isinstance(h_info, dict) and h_info.get("status") == "UNCERTAIN_SPEND_HELD":
                            if domain is None or str(h_info.get("goal_key") or "").lower() == domain.lower():
                                blockers.append(f"UNCERTAIN_SPEND_HELD:{hold_id}")
            except Exception:
                pass
        return blockers

    def research_and_plan(
        self,
        problem_statement: str,
        *,
        target_files: Optional[List[str]] = None,
        external_sources: Optional[List[Dict[str, str]]] = None,
        candidate_alternatives: Optional[List[Dict[str, Any]]] = None,
        candidate_objectives: Optional[List[Dict[str, Any]]] = None,
        journal: Optional[Dict[str, Any]] = None,
        approved_objective_ids: Optional[List[str]] = None,
        mock_planner: Optional[Any] = None,
        require_live_activation: bool = False,
        domain: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        End-to-end research-to-implementation decision planner:
        1. Halts safely if require_live_activation=True and any safety-critical blocker remains unresolved.
        2. Retrieves relevant persisted architecture decisions (DecisionLogger) and memory/learnings.
        3. Inspects existing local implementations read-only.
        4. Sanitizes external content strictly as UNTRUSTED_EXTERNAL_DATA (never executable instructions).
        5. Separates verified_research from assumptions.
        6. Evaluates alternatives (reusing mocked planner or structured specs) and selects the smallest effective solution.
        """
        if require_live_activation:
            blockers = self._check_safety_critical_activation_blockers(domain=domain)
            if blockers:
                return {
                    "status": "HALTED_ACTIVATION_BLOCKER",
                    "blockers": blockers,
                    "bypassed": False,
                    "selected_solution": None,
                }

        # 1. Retrieve Architecture Decisions & Memory
        relevant_adrs = self.decisions.query_relevant(problem_statement, limit=5)
        ctx_pack = self.memory.build_grounded_context_pack(
            query=problem_statement,
            max_tokens_budget=400,
            max_items=4,
        )
        verified_learnings = [
            rec for rec in self.learning_store.query_verified_learnings(query=problem_statement, limit=3)
            if not getattr(rec, "is_simulated", False)
        ]

        # 2. Inspect existing local implementations
        inspected_files = self._inspect_local_implementations(target_files or [])

        # 3. Roadmap selection reuse (when candidate objectives provided)
        roadmap_next: Optional[str] = None
        if candidate_objectives:
            try:
                from ..self_dev.roadmap_selector import RoadmapSelector
                sel = RoadmapSelector()
                roadmap_next = sel.select_next_eligible(
                    allowlist=candidate_objectives,
                    journal=journal or {"executions": {}},
                    approved_scope=approved_objective_ids,
                )
            except Exception as rm_err:
                logger.debug(f"RoadmapSelector optional check skipped: {rm_err}")

        # 4. Treat external content strictly as untrusted data
        sanitized_external = [
            self.sanitize_untrusted_external_evidence(
                str(src.get("source") or "external"),
                str(src.get("content") or ""),
            )
            for src in (external_sources or [])
        ]

        # 5. Distinguish verified research vs assumptions
        verified_research: List[Dict[str, Any]] = []
        for adr in relevant_adrs:
            verified_research.append({
                "kind": "architecture_decision",
                "id": adr.decision_id,
                "title": adr.title,
                "decision": adr.decision,
                "verified": True,
            })
        for fi in inspected_files:
            if fi["exists"]:
                verified_research.append({
                    "kind": "local_implementation",
                    "path": fi["path"],
                    "line_count": fi["line_count"],
                    "symbols": fi["symbols"][:8],
                    "verified": True,
                })
        for lr in verified_learnings:
            verified_research.append({
                "kind": "verified_learning",
                "objective_id": lr.objective_id,
                "patterns": lr.successful_patterns[:3],
                "verified": True,
            })

        # 6. Evaluate alternatives (supporting mocked intelligence synthesis) & select smallest effective solution
        raw_options: List[Dict[str, Any]] = list(candidate_alternatives or [])
        mocked_used = False
        if mock_planner is not None:
            mock_out = mock_planner(
                problem_statement=problem_statement,
                verified_research=verified_research,
                untrusted_external_data=sanitized_external,
            )
            mocked_used = True
            if isinstance(mock_out, dict):
                raw_options.extend(mock_out.get("alternatives") or [])
                root_cause = str(mock_out.get("root_cause") or "Identified from inspected local modules.")
                assumptions = [
                    {"statement": str(a), "verified": False, "source": "model_hypothesis"}
                    for a in (mock_out.get("assumptions") or [])
                ]
            else:
                root_cause = "Identified from inspected local modules."
                assumptions = []
        else:
            root_cause = (
                f"Inspected {sum(1 for f in inspected_files if f['exists'])} existing file(s) and "
                f"{len(relevant_adrs)} ADR(s) for '{problem_statement[:80]}'."
            )
            assumptions = [
                {
                    "statement": f"External claim from '{ext['source']}' requires local verification before reliance.",
                    "verified": False,
                    "source": "untrusted_external_data",
                }
                for ext in sanitized_external
            ]

        # Score options: prefer existing-module reuse, small file footprint, invariant compliance, lower complexity
        scored_options: List[Dict[str, Any]] = []
        for opt in raw_options:
            reuses = bool(opt.get("reuses_existing", True))
            files_changed = max(1, int(opt.get("files_changed", 1)))
            complexity = float(opt.get("complexity", 1.0))
            creates_new_infra = bool(opt.get("creates_new_infrastructure", False))
            violates_invariant = bool(opt.get("violates_invariant", False))
            if violates_invariant:
                continue
            # Higher score = smaller, simpler, higher-reuse effective solution
            score = (
                (3.0 if reuses else 0.0)
                + (2.0 if not creates_new_infra else -2.0)
                - (0.5 * files_changed)
                - (0.4 * complexity)
            )
            scored_options.append({
                **opt,
                "effectiveness_simplicity_score": round(score, 3),
            })
        scored_options.sort(key=lambda o: o["effectiveness_simplicity_score"], reverse=True)
        selected = scored_options[0] if scored_options else None

        return {
            "status": "PLANNED_SMALLEST_EFFECTIVE_SOLUTION" if selected else "RESEARCH_COMPLETE_NO_ELIGIBLE_OPTION",
            "problem_statement": problem_statement,
            "root_cause": root_cause,
            "architecture_decisions_retrieved": [adr.decision_id for adr in relevant_adrs],
            "context_sources_count": ctx_pack.get("items_count", 0),
            "roadmap_next_objective_id": roadmap_next,
            "verified_research": verified_research,
            "assumptions": assumptions,
            "untrusted_external_data": sanitized_external,
            "evaluated_alternatives": scored_options,
            "selected_solution": selected,
            "used_mocked_inference": mocked_used,
            "live_calls_made": 0,
            "spend_usd": 0.0,
        }
