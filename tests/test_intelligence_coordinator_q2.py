from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.intelligence.coordinator import AutonomousIntelligenceCoordinator
from core.intelligence.memory_manager import MemoryTier


def _write_groq_policy(ws: Path) -> None:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    pol = {
        "policy_id": "MILO_GROQ_FREE_TIER_SECURITY_POLICY",
        "version": "1.2.0",
        "provider": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "openai/gpt-oss-120b",
        "privacy_and_billing_controls": {
            "zero_data_retention": True,
            "no_training_on_customer_data": True,
            "no_automatic_paid_fallback": True,
            "no_subscription_upgrade": True,
            "configured_budget_limit_usd": 0.0,
            "payment_method_verified_absent": False,
        },
        "zero_cost_eligibility_evidence": {
            "free_plan_verified": True,
            "no_active_paid_subscription": True,
            "model_free_tier_entitlement_verified": True,
            "provider_billing_behavior_verified": True,
            "zdr_enabled_verified": True,
            "explicit_founder_authorization": True,
            "evidence_verified_at": datetime.now(timezone.utc).isoformat(),
            "evidence_max_age_hours": 168,
        },
    }
    (ws / "config" / "groq_free_tier_policy.json").write_text(json.dumps(pol), encoding="utf-8")


def test_bounded_context_retrieval_and_anti_fabrication_learning(tmp_path: Path) -> None:
    coord = AutonomousIntelligenceCoordinator(workspace_root=tmp_path)

    # 1. Seed multi-tier memory & verify bounded, deduplicated retrieval
    coord.memory.store_memory(
        MemoryTier.LONG_TERM,
        "invariants/free_first",
        "Free-First Principle: solar portal builds must stay $0.00 and require founder signoff.",
        importance=5,
        trust_level="founder_bible_invariant",
    )
    coord.memory.store_memory(
        MemoryTier.PROJECT_CONTEXT,
        "specs/solar_portal",
        "Solar portal specification: lead capture form, service showcase, Playwright check.",
        importance=4,
        trust_level="workspace_source",
    )
    coord.memory.store_memory(
        MemoryTier.SHORT_TERM,
        "notes/extra_1",
        "Solar portal extra context item 1.",
        importance=2,
        trust_level="session_telemetry",
    )
    coord.memory.store_memory(
        MemoryTier.SHORT_TERM,
        "notes/extra_2",
        "Solar portal extra context item 2.",
        importance=2,
        trust_level="session_telemetry",
    )

    pack = coord.memory.build_grounded_context_pack(query="solar portal", max_tokens_budget=250, max_items=2)
    assert pack["items_count"] <= 2
    assert len(pack["retrieved_sources"]) == len(set(pack["retrieved_sources"]))
    assert len(pack["context_pack_text"]) <= 250 * 4

    # 2. Anti-fabrication guard: SUCCESS without evidence or failing self-review is rejected
    with pytest.raises(ValueError, match="evidence_refs"):
        coord.learning_store.record_verified_outcome(
            objective_id="OBJ-FAKE-1",
            task_type="test",
            outcome="SUCCESS",
            self_review_verdict="PASS",
            evidence_refs=[],
        )

    with pytest.raises(ValueError, match="self-review verdict"):
        coord.learning_store.record_verified_outcome(
            objective_id="OBJ-FAKE-2",
            task_type="test",
            outcome="SUCCESS",
            self_review_verdict="CONTRADICTIONS_DETECTED",
            evidence_refs=["index.html:sha256:abc"],
        )

    # Unverified record_learning(outcome="SUCCESS") without evidence_refs stays verified=False
    unver = coord.learning_store.record_learning(
        objective_id="OBJ-UNVER",
        task_type="test",
        outcome="SUCCESS",
    )
    assert unver.verified is False
    assert coord.learning_store.query_verified_learnings(query="OBJ-UNVER") == []


def test_multistep_objective_execution_self_review_learning_and_mocked_reasoning(tmp_path: Path) -> None:
    _write_groq_policy(tmp_path)
    coord = AutonomousIntelligenceCoordinator(workspace_root=tmp_path)
    coord.memory.store_memory(
        MemoryTier.LONG_TERM,
        "invariants/solar_launch",
        "Solar lead-capture reminder and deliverable checks require empirical verification.",
        importance=5,
        trust_level="founder_bible_invariant",
    )

    # 1. Execute multi-step objective (context_retrieval -> personal_assistant reminder -> deliverable self-review)
    res = coord.execute_objective(
        objective_id="OBJ-SOLAR-Q2",
        raw_objective="Set a solar launch reminder for client review",
        resume_if_checkpointed=False,
    )
    assert res["status"] == "SUCCESS"
    assert res["is_complete"] is True
    assert res["total_cost_usd"] == 0.0
    assert res["self_review"]["verdict"] in ("PASS", "PASS_WITH_UNCERTAINTY")

    # Verified learning and outcome memory were persisted
    verified_learnings = coord.learning_store.query_verified_learnings(query="OBJ-SOLAR-Q2", limit=5)
    assert len(verified_learnings) == 1
    assert verified_learnings[0].verified is True
    assert verified_learnings[0].outcome == "SUCCESS"
    assert verified_learnings[0].evidence_refs

    # 2. Subsequent executive evaluation retrieves grounded context & verified learnings without altering proposal_id
    captured_prompts: list[str] = []

    def _mock_groq(url, headers, body, timeout):
        req_json = json.loads(body.decode("utf-8"))
        captured_prompts.append(req_json["messages"][1]["content"])
        plan = {
            "recommended_option": "Option A",
            "summary": "Build solar portal grounded in verified memory.",
            "steps": [
                {"title": "Build solar portal", "deliverable": "Local site", "capability": "site_builder"},
                {"title": "Verify solar portal", "deliverable": "Browser check", "capability": "browser_verify"},
                {"title": "Founder review", "deliverable": "Sign-off", "capability": "founder_signoff"},
            ],
        }
        return 200, {
            "id": "chatcmpl-q2",
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": json.dumps(plan)}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 60, "total_tokens": 110},
        }

    req_text = "client: Solar Recall Co; compare Option A solar portal vs Option B retainer"
    baseline = coord.evaluate_executive_opportunity(
        req_text,
        complex_decision=False,
        founder_authorized=True,
        payload_classification="synthetic_non_sensitive",
    )
    reasoned = coord.evaluate_executive_opportunity(
        req_text,
        complex_decision=True,
        founder_authorized=True,
        allow_ai=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_groq,
        environ={"GROQ_API_KEY": "gsk_test_dummy_only"},
    )
    assert reasoned["proposal_id"] == baseline["proposal_id"]
    assert reasoned["context_retrieval"]["items_count"] >= 1
    assert reasoned["context_retrieval"]["verified_learnings_count"] >= 1
    assert "[grounded_context:" in captured_prompts[0]
    assert reasoned["validated_action_plan"] is not None
    assert reasoned["validated_action_plan"]["steps"][-1]["capability"] == "founder_signoff"
