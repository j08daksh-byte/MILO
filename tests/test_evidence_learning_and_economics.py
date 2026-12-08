from __future__ import annotations

from pathlib import Path

import pytest

from core.context.decisions import DecisionLogger
from core.context.models import DecisionCategory
from core.council.intelligence_council import IntelligenceCouncilCoordinator
from core.intelligence.learning_store import ExecutionLearningStore
from core.self_dev.goal_intake import build_dev_goal_milestone


def test_evidence_learning_blocks_fabrication_misleading_confidence_and_repeats(tmp_path: Path) -> None:
    store = ExecutionLearningStore(tmp_path)

    # 1. Neutral 0.5 prior when no data exists (never misleading 1.0)
    assert store.get_success_rate("companion_reliability") == 0.5

    # 2. Fabricated SUCCESS without evidence rejected
    with pytest.raises(ValueError, match="without non-empty evidence_refs"):
        store.record_verified_outcome(
            objective_id="MILO-FIX-001",
            task_type="companion_reliability",
            outcome="SUCCESS",
            self_review_verdict="PASS",
            evidence_refs=[],
        )

    # 3. Simulated run NEVER becomes verified live learning
    sim_rec = store.record_learning(
        objective_id="MILO-FIX-001",
        task_type="SIMULATED::MILO-FIX-001",
        outcome="SUCCESS",
        execution_fidelity="SIMULATED_MOCK",
        evidence_refs=["sim_receipt.json"],
        verified=True,
    )
    assert sim_rec.verified is False
    assert store.query_verified_learnings(query="MILO-FIX-001") == []

    # 4. Verified outcome + ADR + known failure retrieved before future selection
    store.record_verified_outcome(
        objective_id="MILO-FIX-001",
        task_type="companion_reliability",
        outcome="SUCCESS",
        self_review_verdict="PASS",
        evidence_refs=["tests/test_frozen_milo_fix_001.py"],
        successful_patterns=["deduplicate reminders by normalized title"],
    )
    store.record_learning(
        objective_id="MILO-FIX-001",
        task_type="companion_reliability",
        outcome="FAILURE",
        error_signature="IndentationError:bad_snippet",
        failure_reasons=["Raw snippet replaced full file"],
    )
    store.record_learning(
        objective_id="MILO-FIX-001",
        task_type="companion_reliability",
        outcome="FAILURE",
        error_signature="IndentationError:bad_snippet",
        failure_reasons=["Raw snippet replaced full file"],
    )

    dl = DecisionLogger(decisions_dir=str(tmp_path / "data" / "decisions"))
    dl.log_decision(
        title="Use AST Snippet Insertion for Reminder Fixes",
        decision="Stage patches via IsolatedPatchPipeline instead of raw overwrites.",
        rationale="Prevents syntax corruption.",
        category=DecisionCategory.ARCHITECTURE,
        context="MILO-FIX-001 reminder deduplication",
    )

    briefing = store.retrieve_pre_selection_briefing(query="MILO-FIX-001 reminder deduplicate", limit=5)
    assert len(briefing["verified_outcomes"]) == 1
    assert "deduplicate reminders by normalized title" in briefing["successful_strategies"]
    assert len(briefing["known_failure_patterns"]) == 2
    assert len(briefing["architecture_decisions"]) == 1

    # 5. Repetitive failure detected cleanly
    is_rep, count = store.detect_repetitive_failure(
        objective_id="MILO-FIX-001",
        error_signature="IndentationError:bad_snippet",
    )
    assert is_rep is True and count == 2


def test_selective_model_collaboration_economic_separation_and_measurable_reduction(tmp_path: Path) -> None:
    council = IntelligenceCouncilCoordinator(workspace_root=tmp_path)

    # 1. Deterministic / cached verified pattern avoids unnecessary model invocation (0 calls)
    skip_plan = council.evaluate_model_necessity_and_collaboration(
        objective_id="MILO-FIX-001",
        spec={"domain": "companion_reliability", "max_complexity": 2.0},
        deterministic_available=True,
        is_simulated=True,
    )
    assert skip_plan["invoke_model"] is False
    assert skip_plan["use_second_model"] is False

    # 2. Free-first single model used when second model gain is low (< 0.25)
    single_plan = council.evaluate_model_necessity_and_collaboration(
        objective_id="MILO-FIX-001",
        spec={"domain": "companion_reliability", "max_complexity": 2.5},
        estimated_second_model_gain=0.10,
        consequential=False,
        is_simulated=True,
    )
    assert single_plan["invoke_model"] is True
    assert single_plan["use_second_model"] is False
    assert single_plan["reviewer_model"] is None

    # 3. Second model enabled ONLY when contribution materially improves outcome
    multi_plan = council.evaluate_model_necessity_and_collaboration(
        objective_id="MILO-FIX-001",
        spec={"domain": "companion_reliability", "max_complexity": 2.5},
        estimated_second_model_gain=0.40,
        consequential=True,
        is_simulated=True,
    )
    assert multi_plan["invoke_model"] is True
    assert multi_plan["use_second_model"] is True
    assert multi_plan["reviewer_model"] is not None

    # 4. Strict separation of verified costs, estimated savings, actual revenue, and hypothetical opportunities
    ledger = council.build_economic_separation_ledger(
        verified_spend_usd=0.0,
        verified_tokens=1200,
        estimated_calls_avoided=3,
        estimated_tokens_saved=4500,
        settled_revenue_usd=500.0,
        revenue_settlement_ref=None,  # No settlement proof -> actual_revenue stays 0.0!
        hypothetical_opportunities=[{"title": "AI Concierge Retainer", "projected_value_usd": 1500.0}],
    )
    assert ledger["verified_costs"]["actual_spend_usd"] == 0.0
    assert ledger["estimated_savings"]["realized"] is False
    assert ledger["actual_revenue"]["settled_usd"] == 0.0
    assert ledger["actual_revenue"]["verified"] is False
    assert ledger["hypothetical_opportunities"][0]["hypothetical"] is True
    assert ledger["hypothetical_opportunities"][0]["validated"] is False

    # 5. Measurable reduction in repeated failed work & founder intervention gates
    council.record_outcome_memory(
        objective_id="MILO-FIX-002",
        model_used="gemini-4-hydrogen-medium",
        success=False,
        tokens_used=100,
        duration_seconds=1.0,
        error_signature="RepeatErr:X",
        is_simulated=False,
    )
    council.record_outcome_memory(
        objective_id="MILO-FIX-002",
        model_used="gemini-4-hydrogen-medium",
        success=False,
        tokens_used=100,
        duration_seconds=1.0,
        error_signature="RepeatErr:X",
        is_simulated=False,
    )
    blocked_repeat = council.evaluate_model_necessity_and_collaboration(
        objective_id="MILO-FIX-002",
        spec={"domain": "companion_intelligence", "max_complexity": 2.0},
        prior_error_signature="RepeatErr:X",
        is_simulated=True,
    )
    assert blocked_repeat["invoke_model"] is False
    assert blocked_repeat["blocked_repetitive_failure"] is True

    # Single terminal founder gate reduces mid-pipeline founder stops from 5 steps to 1 terminal gate
    ms = build_dev_goal_milestone(tmp_path, "Fix reminder bug", goal_key="reminder_hygiene_and_schedule", approved=True)
    founder_gates = [s for s in ms.subtasks if s.requires_approval]
    assert len(founder_gates) == 1
