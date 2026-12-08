from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from core.intelligence.learning_store import ExecutionLearningStore
from core.self_dev.genuine_ai_executor import ALLOWLISTED_OBJECTIVES, GenuineAIExecutor
from core.self_dev.mission_queue import MissionGoalStatus, MissionQueueManager
from core.self_dev.roadmap_selector import RoadmapSelector, RoadmapSelectorError


def test_prioritize_defects_rejects_cycles_duplicates_speculative_and_locks() -> None:
    sel = RoadmapSelector(sort_by_priority=True)

    # 1. Circular dependencies rejected fail-closed
    cyclic = [
        {"objective_id": "A", "dependencies": ["B"]},
        {"objective_id": "B", "dependencies": ["A"]},
    ]
    with pytest.raises(RoadmapSelectorError, match="Circular dependency"):
        sel.prioritize_authorized_objectives(cyclic, journal={}, approved_scope=["A", "B"])

    # 2. Value prioritization + guards
    candidates = [
        {
            "objective_id": "SPEC-1",
            "title": "Speculative plugin marketplace rewrite",
            "speculative": True,
            "affected_scope": ["core/assistant/reminder_manager.py"],
            "acceptance_criteria": ["tests pass"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 5000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "New speculative UI",
        },
        {
            "objective_id": "REFAC-1",
            "title": "Cosmetic rename of helper methods",
            "unnecessary_refactoring": True,
            "affected_scope": ["core/assistant/reminder_manager.py"],
            "acceptance_criteria": ["tests pass"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 5000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "Cleaner names",
        },
        {
            "objective_id": "GOV-LOCK-1",
            "title": "Modify founder_auth gate",
            "is_product_defect": True,
            "affected_scope": ["core/self_dev/founder_auth.py"],
            "acceptance_criteria": ["tests pass"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 5000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "None",
        },
        {
            "objective_id": "INCOMPLETE-1",
            "title": "Missing acceptance & estimate",
            "affected_scope": ["core/assistant/reminder_manager.py"],
        },
        {
            "objective_id": "MILO-FIX-002",
            "title": "Improve natural conversational intent recognition",
            "is_product_defect": False,
            "founder_time_saved_score": 15.0,
            "reliability_impact": 10.0,
            "intelligence_impact": 15.0,
            "practical_usefulness": 12.0,
            "affected_scope": ["core/control_room/chat_service.py"],
            "acceptance_criteria": ["Intent accuracy >= 95% on synthetic test prompts"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 15000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "Grounded EN/Hinglish answers with zero misrouted proposals",
        },
        {
            "objective_id": "MILO-FIX-001",
            "title": "Correct duplicate reminder presentation and past-time scheduling",
            "is_product_defect": True,
            "founder_time_saved_score": 22.0,
            "reliability_impact": 20.0,
            "intelligence_impact": 8.0,
            "practical_usefulness": 14.0,
            "affected_scope": ["core/assistant/reminder_manager.py", "core/control_room/chat_service.py"],
            "acceptance_criteria": ["Zero duplicate reminders", "Synthetic records filtered", "Past-time rejected"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 15000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "100% clean daily reminder schedule",
        },
        {
            "objective_id": "DUP-FIX-001",
            "title": "Correct duplicate reminder presentation and past-time scheduling",
            "is_product_defect": True,
            "affected_scope": ["core/assistant/reminder_manager.py", "core/control_room/chat_service.py"],
            "acceptance_criteria": ["Duplicate check"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 15000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "Duplicate check",
        },
    ]

    approved = [c["objective_id"] for c in candidates]
    res = sel.prioritize_authorized_objectives(candidates, journal={"executions": {}}, approved_scope=approved)

    assert res["selected_objective"]["objective_id"] == "MILO-FIX-001"
    assert res["selected_objective"]["is_product_defect"] is True
    assert "speculative_or_unnecessary_refactor" in res["rejected"]["SPEC-1"]
    assert "speculative_or_unnecessary_refactor" in res["rejected"]["REFAC-1"]
    assert "governance_boundary_locked" in res["rejected"]["GOV-LOCK-1"]
    assert "incomplete_objective_specification" in res["rejected"]["INCOMPLETE-1"]
    assert "duplicate_objective" in res["rejected"]["DUP-FIX-001"]


def test_mission_queue_auto_enqueue_and_automatic_progression_mocked(tmp_path: Path) -> None:
    store = ExecutionLearningStore(tmp_path)
    store.record_learning(
        objective_id="MILO-FIX-001",
        task_type="companion_reliability",
        outcome="SUCCESS",
        successful_patterns=["deduplicate reminders"],
        evidence_refs=["tests/test_frozen_milo_fix_001.py"],
        verified=True,
    )

    mq = MissionQueueManager(workspace_root=tmp_path)
    candidates = [
        {
            "objective_id": "MILO-FIX-001",
            "title": ALLOWLISTED_OBJECTIVES["MILO-FIX-001"]["title"],
            "dependencies": [],
            "is_product_defect": True,
            "founder_time_saved_score": 20.0,
            "reliability_impact": 20.0,
            "affected_scope": ALLOWLISTED_OBJECTIVES["MILO-FIX-001"]["target_files"],
            "acceptance_criteria": ["Frozen test_frozen_milo_fix_001 passes"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 15000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "Eliminate duplicate/synthetic reminders",
        },
        {
            "objective_id": "MILO-FIX-002",
            "title": ALLOWLISTED_OBJECTIVES["MILO-FIX-002"]["title"],
            "dependencies": ["MILO-FIX-001"],
            "is_product_defect": True,
            "intelligence_impact": 15.0,
            "affected_scope": ALLOWLISTED_OBJECTIVES["MILO-FIX-002"]["target_files"],
            "acceptance_criteria": ["Frozen test_frozen_milo_fix_002 passes"],
            "resource_estimate": {"max_calls": 1, "estimated_tokens": 15000, "max_spend_usd": 0.0},
            "expected_measurable_benefit": "Accurate grounded conversational responses",
        },
    ]
    g_map = {
        "MILO-FIX-001": "reminder_hygiene_and_schedule",
        "MILO-FIX-002": "conversational_grounding_and_intent",
    }

    first = mq.auto_enqueue_next_eligible(
        candidate_objectives=candidates,
        goal_key_map=g_map,
        journal={"executions": {}},
        approved_objective_ids=["MILO-FIX-001", "MILO-FIX-002"],
        require_complete_spec=True,
    )
    assert first is not None and first.goal_id == "MQ-MILO-FIX-001"
    assert first.objective_spec["acceptance_criteria"]
    assert first.objective_spec["affected_scope"]
    assert first.objective_spec["resource_estimate"]["max_spend_usd"] == 0.0
    assert first.objective_spec["expected_measurable_benefit"]
    assert first.objective_spec["verified_learnings_consulted"] >= 1

    # Duplicate enqueue refused while active
    dup = mq.auto_enqueue_next_eligible(
        candidate_objectives=candidates,
        goal_key_map=g_map,
        journal={"executions": {}},
        approved_objective_ids=["MILO-FIX-001", "MILO-FIX-002"],
        require_complete_spec=True,
    )
    assert dup is None

    # After MILO-FIX-001 is verified, progression advances automatically to MILO-FIX-002
    second = mq.auto_enqueue_next_eligible(
        candidate_objectives=candidates,
        goal_key_map=g_map,
        journal={"executions": {"MILO-FIX-001": {"status": "VERIFIED_SUCCESS"}}},
        approved_objective_ids=["MILO-FIX-001", "MILO-FIX-002"],
        require_complete_spec=True,
    )
    assert second is not None and second.goal_id == "MQ-MILO-FIX-002"
    assert len(mq.load_queue()) == 2
