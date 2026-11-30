"""
P1 Multi-AI Intelligence Council & Autonomous Development Expansion
Readiness Test Suite

Tests verify (using real API signatures from intelligence_council.py v1):
1. Governance boundary guard rejects immutable files
2. P1 objectives OBJ-005..008 present with correct chain
3. PERMITTED_ACTIONS contains both DEV_ACTIVATION and CAMPAIGN_ACTIVATION
4. FounderAuthorizationValidator._find_candidate_manifest V3 preference
5. PromptDeduplicationCache basic round-trip (real API)
6. IntelligenceCouncilCoordinator.assess_confidence_and_plan (is_simulated=True)
7. IntelligenceCouncilCoordinator.build_compact_briefing compression
8. record_outcome_memory and consult_institutional_memory with SIMULATED:: isolation
9. GenuineAIExecutor mock campaign with OBJ-005 start
10. Governance block in campaign sequence (fake objective with title/domain fields)
11. V3 activate script dry-run (no --generate)
12. Campaign-level auth scoping (approved_objective_ids, correct 'author' param)
"""

import hashlib
import json
import os
import shutil
import sys
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional
from unittest.mock import MagicMock, patch
import pytest

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
_WORKSPACE_M2_6 = Path(__file__).parent.parent
_CORE_SELF_DEV = _WORKSPACE_M2_6 / "core" / "self_dev"
_CORE_ECONOMY = _WORKSPACE_M2_6 / "core" / "economy"

for _p in [str(_WORKSPACE_M2_6), str(_CORE_SELF_DEV), str(_CORE_ECONOMY)]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ---------------------------------------------------------------------------
# Imports (after path setup)
# ---------------------------------------------------------------------------
from core.self_dev.founder_auth import (
    PERMITTED_ACTIONS,
    CANDIDATE_V3_ID,
    GovernanceModificationBlockedError,
    validate_objective_governance_boundary,
    FounderAuthorizationValidator,
)
from core.self_dev.genuine_ai_executor import (
    ALLOWLISTED_OBJECTIVES,
    GenuineAIExecutor,
    UntrustedPromptRejectedError,
)
from core.council.intelligence_council import (
    IntelligenceCouncilCoordinator,
    PromptDeduplicationCache,
    CouncilEscalationPlan,
    CouncilSynthesisResult,
    SpecialistRole,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_minimal_v3_manifest(workspace: Path) -> Path:
    rc_dir = workspace / "release_candidates" / "RC_MILO_P1_COUNCIL_V3_20261127"
    rc_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = rc_dir / "candidate_manifest.json"
    manifest_data = {
        "candidate_id": "RC_MILO_P1_COUNCIL_V3_20261127",
        "version": "3.0.0",
        "created_at": "2026-11-27T00:00:00Z",
        "artifacts": [],
        "governance": {"immutability_guard": True},
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
    return manifest_path


def _make_minimal_v2_manifest(workspace: Path) -> Path:
    rc_dir = workspace / "release_candidates" / "RC_MILO_P0_AUTONOMOUS_V2_20261127"
    rc_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = rc_dir / "candidate_manifest.json"
    manifest_data = {
        "candidate_id": "RC_MILO_P0_AUTONOMOUS_V2_20261127",
        "version": "2.0.0",
        "created_at": "2026-11-26T00:00:00Z",
        "artifacts": [],
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")
    return manifest_path


def _make_council_coordinator(tmp_path: Path) -> IntelligenceCouncilCoordinator:
    """Create IntelligenceCouncilCoordinator with tmp workspace (no is_simulated on init)."""
    (tmp_path / "data" / "economy").mkdir(parents=True, exist_ok=True)
    return IntelligenceCouncilCoordinator(workspace_root=tmp_path)


def _make_dummy_plan(objective_id: str = "AUTODEV-OBJ-005") -> CouncilEscalationPlan:
    """Return a minimal CouncilEscalationPlan for synthesize tests."""
    return CouncilEscalationPlan(
        objective_id=objective_id,
        specialist_role=SpecialistRole.ENGINEERING,
        primary_model="gemini-3.8-flash-low",
        reviewer_model=None,
        arbitrator_model=None,
        use_multi_model=False,
        confidence_score=0.85,
        historical_success_rate=0.80,
        estimated_cost_usd=0.0,
        reason="single model suffices",
        escalated_from_retry=False,
    )


# ===========================================================================
# TEST 1 — Governance boundary guard
# ===========================================================================

class TestGovernanceBoundaryGuard:

    def test_blocks_founder_auth(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["core/self_dev/founder_auth.py"])

    def test_blocks_github_inbox_py(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["core/self_dev/github_inbox.py"])

    def test_blocks_gate_py(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["core/self_dev/gate.py"])

    def test_blocks_dev_activation(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["core/self_dev/dev_activation.py"])

    def test_blocks_master_audio_gate(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["core/self_dev/master_audio_gate.py"])

    def test_blocks_github_inbox_json(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["config/github_inbox.json"])

    def test_blocks_model_routing_json(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["config/model_routing.json"])

    def test_blocks_founder_confirm_script(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["scripts/founder_confirm_activation.py"])

    def test_blocks_security_prefix(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary(["core/security/executor_sandbox.py"])

    def test_allows_council_module(self):
        validate_objective_governance_boundary(["core/council/dialectic_synthesizer.py"])

    def test_allows_learning_store(self):
        validate_objective_governance_boundary(["core/intelligence/learning_store.py"])

    def test_mixed_list_blocked_if_any_immutable(self):
        with pytest.raises(GovernanceModificationBlockedError):
            validate_objective_governance_boundary([
                "core/council/intelligence_council.py",
                "core/self_dev/founder_auth.py",
            ])

    def test_empty_list_allowed(self):
        validate_objective_governance_boundary([])


# ===========================================================================
# TEST 2 — P1 objectives OBJ-005..008 chain
# ===========================================================================

class TestP1ObjectivesChain:
    _CHAIN = ["AUTODEV-OBJ-005", "AUTODEV-OBJ-006", "AUTODEV-OBJ-007", "AUTODEV-OBJ-008"]

    def test_all_p1_objectives_present(self):
        for obj_id in self._CHAIN:
            assert obj_id in ALLOWLISTED_OBJECTIVES, f"{obj_id} missing"

    def test_obj005_next_is_006(self):
        assert ALLOWLISTED_OBJECTIVES["AUTODEV-OBJ-005"]["next_objective_id"] == "AUTODEV-OBJ-006"

    def test_obj006_next_is_007(self):
        assert ALLOWLISTED_OBJECTIVES["AUTODEV-OBJ-006"]["next_objective_id"] == "AUTODEV-OBJ-007"

    def test_obj007_next_is_008(self):
        assert ALLOWLISTED_OBJECTIVES["AUTODEV-OBJ-007"]["next_objective_id"] == "AUTODEV-OBJ-008"

    def test_obj008_next_is_009(self):
        assert ALLOWLISTED_OBJECTIVES["AUTODEV-OBJ-008"]["next_objective_id"] == "AUTODEV-OBJ-009"

    def test_all_have_required_fields(self):
        for obj_id in self._CHAIN:
            spec = ALLOWLISTED_OBJECTIVES[obj_id]
            assert spec.get("target_files"), f"{obj_id} missing target_files"
            assert spec.get("test_files"), f"{obj_id} missing test_files"
            assert spec.get("hint"), f"{obj_id} missing hint"

    def test_v2_chain_still_intact(self):
        assert ALLOWLISTED_OBJECTIVES["AUTODEV-OBJ-002"]["next_objective_id"] == "AUTODEV-OBJ-003"
        assert ALLOWLISTED_OBJECTIVES["AUTODEV-OBJ-003"]["next_objective_id"] == "AUTODEV-OBJ-004"
        assert ALLOWLISTED_OBJECTIVES["AUTODEV-OBJ-004"]["next_objective_id"] == "AUTODEV-OBJ-005"

    def test_all_p1_target_files_not_governance_locked(self):
        for obj_id in self._CHAIN:
            spec = ALLOWLISTED_OBJECTIVES[obj_id]
            try:
                validate_objective_governance_boundary(spec.get("target_files", []))
            except GovernanceModificationBlockedError as e:
                pytest.fail(f"{obj_id} target_files trigger governance block: {e}")


# ===========================================================================
# TEST 3 — PERMITTED_ACTIONS
# ===========================================================================

class TestPermittedActions:
    def test_dev_activation_permitted(self):
        assert "DEV_ACTIVATION" in PERMITTED_ACTIONS

    def test_campaign_activation_permitted(self):
        assert "CAMPAIGN_ACTIVATION" in PERMITTED_ACTIONS

    def test_is_frozenset(self):
        assert isinstance(PERMITTED_ACTIONS, frozenset)

    def test_exact_set(self):
        assert PERMITTED_ACTIONS == frozenset({"DEV_ACTIVATION", "CAMPAIGN_ACTIVATION"})


# ===========================================================================
# TEST 4 — FounderAuthorizationValidator V3 manifest preference
# ===========================================================================

class TestV3ManifestPreference:
    def test_prefers_v3_over_v2(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _make_minimal_v3_manifest(ws)
            _make_minimal_v2_manifest(ws)
            validator = FounderAuthorizationValidator(workspace_root=ws)
            manifest_path = validator._find_candidate_manifest()
            assert manifest_path is not None
            manifest_data = json.loads(manifest_path.read_text())
            assert manifest_data["candidate_id"] == "RC_MILO_P1_COUNCIL_V3_20261127"

    def test_falls_back_to_v2_when_no_v3(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _make_minimal_v2_manifest(ws)
            validator = FounderAuthorizationValidator(workspace_root=ws)
            manifest_path = validator._find_candidate_manifest()
            assert manifest_path is not None
            manifest_data = json.loads(manifest_path.read_text())
            assert manifest_data["candidate_id"] == "RC_MILO_P0_AUTONOMOUS_V2_20261127"

    def test_returns_none_when_no_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            validator = FounderAuthorizationValidator(workspace_root=ws)
            assert validator._find_candidate_manifest() is None


# ===========================================================================
# TEST 5 — PromptDeduplicationCache (real API)
# ===========================================================================

class TestPromptDeduplicationCache:
    """Uses real PromptDeduplicationCache API: build_cache_key + store + lookup."""

    def _build_key(self, prompt: str, obj_id: str = "AUTODEV-OBJ-005") -> str:
        return PromptDeduplicationCache.build_cache_key(
            objective_id=obj_id,
            prompt_text=prompt,
            model_id="gemini-3.8-flash-low",
            target_files=["core/council/intelligence_council.py"],
        )

    def test_store_and_lookup_verified_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = PromptDeduplicationCache(
                cache_path=Path(tmp) / "cache.json",
                max_entries=100,
            )
            key = self._build_key("hello world test prompt")
            stored = cache.store(
                key,
                objective_id="AUTODEV-OBJ-005",
                model_id="gemini-3.8-flash-low",
                generated_files={"core/council/intelligence_council.py": "def foo(): pass"},
                tokens_used=50,
                verified_success=True,
                mode="SIMULATED_MOCK",
            )
            assert stored is True
            entry = cache.lookup(key, max_age_seconds=3600)
            assert entry is not None, "Cache lookup returned None for stored verified entry"
            assert entry.get("objective_id") == "AUTODEV-OBJ-005"

    def test_store_unverified_returns_false(self):
        """store() with verified_success=False must return False and not persist."""
        with tempfile.TemporaryDirectory() as tmp:
            cache = PromptDeduplicationCache(cache_path=Path(tmp) / "cache.json")
            key = self._build_key("unverified prompt")
            stored = cache.store(
                key,
                objective_id="AUTODEV-OBJ-005",
                model_id="gemini-3.8-flash-low",
                generated_files={"x.py": "code"},
                tokens_used=10,
                verified_success=False,
                mode="SIMULATED_MOCK",
            )
            assert stored is False
            # lookup must also return None
            entry = cache.lookup(key, max_age_seconds=3600)
            assert entry is None

    def test_expired_entry_not_returned(self):
        """Entries older than max_age_seconds must not be returned (requires max_age > 0 to trigger check)."""
        with tempfile.TemporaryDirectory() as tmp:
            cache = PromptDeduplicationCache(cache_path=Path(tmp) / "cache.json")
            key = self._build_key("expiring prompt")
            cache.store(
                key,
                objective_id="AUTODEV-OBJ-005",
                model_id="gemini-3.8-flash-low",
                generated_files={"x.py": "code"},
                tokens_used=20,
                verified_success=True,
                mode="SIMULATED_MOCK",
            )
            time.sleep(0.05)
            # Use tiny positive max_age so entry has aged past it
            entry = cache.lookup(key, max_age_seconds=0.001)
            assert entry is None, "Expired entry must not be returned"
    def test_cache_miss_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = PromptDeduplicationCache(cache_path=Path(tmp) / "cache.json")
            assert cache.lookup("nonexistent-key", max_age_seconds=3600) is None

    def test_get_stats_returns_dict(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = PromptDeduplicationCache(cache_path=Path(tmp) / "cache.json")
            key = self._build_key("stats prompt")
            cache.store(key, objective_id="AUTODEV-OBJ-005", model_id="gemini-3.8-flash-low",
                        generated_files={"x.py": "code"}, tokens_used=100,
                        verified_success=True, mode="SIMULATED_MOCK")
            cache.lookup(key, max_age_seconds=3600)   # hit
            cache.lookup("missing-key", max_age_seconds=3600)  # miss
            stats = cache.get_stats()
            assert isinstance(stats, dict)
            assert stats.get("hits", 0) >= 1
            assert stats.get("misses", 0) >= 1

    def test_tokens_saved_accumulates(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = PromptDeduplicationCache(cache_path=Path(tmp) / "cache.json")
            key = self._build_key("tokens prompt")
            cache.store(key, objective_id="AUTODEV-OBJ-005", model_id="gemini-3.8-flash-low",
                        generated_files={"x.py": "code"}, tokens_used=200,
                        verified_success=True, mode="SIMULATED_MOCK")
            cache.lookup(key, max_age_seconds=3600)
            cache.lookup(key, max_age_seconds=3600)
            stats = cache.get_stats()
            assert stats.get("tokens_saved", 0) >= 200


# ===========================================================================
# TEST 6 — IntelligenceCouncilCoordinator.assess_confidence_and_plan
# ===========================================================================

class TestCouncilAssessConfidenceAndPlan:
    """assess_confidence_and_plan — keyword-only: objective_id, spec, attempt, is_simulated."""

    def test_first_attempt_low_complexity_no_multi_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            obj_spec = {
                "id": "AUTODEV-OBJ-005",
                "max_complexity": 2.0,  # spec key is max_complexity
                "domain": "engineering",
                "hint": "Implement intelligence council coordinator",
            }
            plan = coord.assess_confidence_and_plan(
                objective_id="AUTODEV-OBJ-005",
                spec=obj_spec,
                attempt=1,
                is_simulated=True,
            )
            assert isinstance(plan, CouncilEscalationPlan)
            assert plan.use_multi_model is False, (
                "First attempt, low complexity must not trigger multi-model"
            )

    def test_retry_attempt_sets_escalated_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            obj_spec = {
                "id": "AUTODEV-OBJ-005",
                "max_complexity": 2.5,
                "domain": "engineering",
            }
            plan = coord.assess_confidence_and_plan(
                objective_id="AUTODEV-OBJ-005",
                spec=obj_spec,
                attempt=2,
                is_simulated=True,
            )
            assert isinstance(plan, CouncilEscalationPlan)
            assert plan.escalated_from_retry is True

    def test_synthesize_rejects_on_empirical_failure(self):
        """synthesize_and_reconcile_outcome must reject even when reviewer agrees if sandbox_passed=False."""
        dummy_plan = _make_dummy_plan()
        result = IntelligenceCouncilCoordinator.synthesize_and_reconcile_outcome(
            objective_id="AUTODEV-OBJ-005",
            plan=dummy_plan,
            sandbox_passed=False,
            sandbox_summary="AssertionError: 1 test failed",
            reviewer_agreed=True,     # reviewer agrees but sandbox failed
            dissent_points=[],
        )
        assert isinstance(result, CouncilSynthesisResult)
        assert result.final_status == "REJECTED_EMPIRICAL_FAILURE", (
            f"Expected REJECTED_EMPIRICAL_FAILURE but got {result.final_status}"
        )
        assert result.empirical_verification_passed is False

    def test_synthesize_accepts_on_sandbox_pass(self):
        dummy_plan = _make_dummy_plan()
        result = IntelligenceCouncilCoordinator.synthesize_and_reconcile_outcome(
            objective_id="AUTODEV-OBJ-005",
            plan=dummy_plan,
            sandbox_passed=True,
            sandbox_summary="1 passed",
            reviewer_agreed=True,
            dissent_points=[],
        )
        assert isinstance(result, CouncilSynthesisResult)
        assert result.final_status == "ACCEPTED_VERIFIED"
        assert result.empirical_verification_passed is True

    def test_synthesize_accepted_with_dissent_on_disagreement(self):
        """When reviewer disagrees (dissent_points non-empty) but sandbox passes → ACCEPTED_WITH_DISSENT."""
        dummy_plan = _make_dummy_plan()
        result = IntelligenceCouncilCoordinator.synthesize_and_reconcile_outcome(
            objective_id="AUTODEV-OBJ-005",
            plan=dummy_plan,
            sandbox_passed=True,
            sandbox_summary="1 passed",
            reviewer_agreed=False,
            dissent_points=["logic is incorrect — counter-example found"],  # non-empty → triggers dissent path
        )
        assert isinstance(result, CouncilSynthesisResult)
        assert result.final_status == "ACCEPTED_WITH_DISSENT", (
            f"Unexpected status: {result.final_status}"
        )


# ===========================================================================
# TEST 7 — IntelligenceCouncilCoordinator.build_compact_briefing
# ===========================================================================

class TestBuildCompactBriefing:
    """build_compact_briefing(objective_id, prompt_text, prior_error, is_simulated) -> (str, dict)."""

    def test_returns_tuple_of_str_and_dict(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            result = coord.build_compact_briefing(
                objective_id="AUTODEV-OBJ-005",
                prompt_text="Implement council coordinator",
                prior_error=None,
                is_simulated=True,
            )
            assert isinstance(result, tuple) and len(result) == 2
            briefing, metrics = result
            assert isinstance(briefing, str)
            assert isinstance(metrics, dict)

    def test_compression_reduces_size_on_long_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            long_prompt = "Implement the full intelligence council coordinator module. " * 60
            briefing, metrics = coord.build_compact_briefing(
                objective_id="AUTODEV-OBJ-005",
                prompt_text=long_prompt,
                prior_error=None,
                max_chars=800,
                is_simulated=True,
            )
            # briefing must be shorter than raw long_prompt
            assert len(briefing) <= len(long_prompt), (
                f"Briefing ({len(briefing)}) not shorter than input ({len(long_prompt)})"
            )
            assert metrics.get("compacted_chars", 0) > 0

    def test_prior_error_referenced_in_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            briefing, metrics = coord.build_compact_briefing(
                objective_id="AUTODEV-OBJ-005",
                prompt_text="Short hint",
                prior_error="NameError: name 'x' is not defined",
                is_simulated=True,
            )
            # metrics should show original_chars from the combined (prompt + error) text
            assert metrics.get("original_chars", 0) > len("Short hint"), (
                "original_chars must include prior_error contribution"
            )


# ===========================================================================
# TEST 8 — record_outcome_memory with SIMULATED:: isolation
# ===========================================================================

class TestRecordOutcomeMemory:
    """record_outcome_memory params: objective_id, model_used, success, tokens_used,
    duration_seconds, error_signature, resolution, is_simulated."""

    def test_record_simulated_stored_under_simulated_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            coord.record_outcome_memory(
                objective_id="AUTODEV-OBJ-005",
                model_used="gemini-3.8-flash-low",
                success=True,
                tokens_used=500,
                duration_seconds=30.0,
                is_simulated=True,
            )
            # consult_institutional_memory with is_simulated=True should find the record
            mem = coord.consult_institutional_memory("AUTODEV-OBJ-005", is_simulated=True)
            # task_key must have SIMULATED:: prefix
            assert "SIMULATED" in mem["task_key"], (
                f"Simulated record task_key missing SIMULATED:: prefix: {mem['task_key']}"
            )

    def test_live_namespace_does_not_see_simulated_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            coord.record_outcome_memory(
                objective_id="AUTODEV-OBJ-005",
                model_used="gemini-3.8-flash-low",
                success=True,
                tokens_used=100,
                duration_seconds=10.0,
                is_simulated=True,  # stored under SIMULATED::AUTODEV-OBJ-005
            )
            # Query live namespace (is_simulated=False → task_key="AUTODEV-OBJ-005")
            mem_live = coord.consult_institutional_memory("AUTODEV-OBJ-005", is_simulated=False)
            # live namespace key should NOT have SIMULATED:: prefix
            assert "SIMULATED" not in mem_live["task_key"], (
                "Live namespace must not contain SIMULATED:: prefix"
            )
            # Live record_count should be 0 since we only recorded simulated
            assert mem_live["record_count"] == 0, (
                f"Live namespace should have 0 records; got {mem_live['record_count']}"
            )

    def test_consult_returns_expected_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            coord = _make_council_coordinator(Path(tmp))
            mem = coord.consult_institutional_memory("AUTODEV-OBJ-005", is_simulated=True)
            assert "task_key" in mem
            assert "record_count" in mem
            assert "historical_success_rate" in mem
            assert "failure_hints" in mem
            assert isinstance(mem["failure_hints"], list)


# ===========================================================================
# TEST 9 — GenuineAIExecutor mock campaign with OBJ-005 start
# ===========================================================================

class TestMockCampaignP1:
    def test_mock_campaign_starts_at_obj005_no_security_halt(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "core" / "self_dev").mkdir(parents=True, exist_ok=True)
            (ws / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
            executor = GenuineAIExecutor(workspace_root=ws, mock_provider=True)
            result = executor.execute_campaign_sequence(
                start_objective_id="AUTODEV-OBJ-005",
                max_objectives=2,
                campaign_id="TEST-P1-CAMPAIGN-V3",
            )
            assert isinstance(result, dict)
            assert result.get("status") != "HALTED_SECURITY_FAILURE", (
                f"Campaign halted with security failure: {result}"
            )
            assert result.get("completed_count", 0) <= 2

    def test_mock_campaign_respects_max_objectives(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "core" / "self_dev").mkdir(parents=True, exist_ok=True)
            (ws / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
            executor = GenuineAIExecutor(workspace_root=ws, mock_provider=True)
            result = executor.execute_campaign_sequence(
                start_objective_id="AUTODEV-OBJ-005",
                max_objectives=1,
                campaign_id="TEST-P1-CAMPAIGN-MAX-1",
            )
            assert result.get("completed_count", 0) <= 1


# ===========================================================================
# TEST 10 — Governance block in campaign sequence
# ===========================================================================

class TestGovernanceBlockInCampaignSequence:
    def test_campaign_halts_on_governance_blocked_objective(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "core" / "self_dev").mkdir(parents=True, exist_ok=True)
            (ws / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)

            # Fake objective must include all required fields that prepare_next_eligible_objective uses
            fake_obj = {
                "AUTODEV-OBJ-GOVERNANCE-TEST": {
                    "description": "Fake objective targeting immutable file",
                    "title": "Fake Governance Test Objective",    # required by prepare_next_eligible_objective
                    "domain": "engineering",                       # required
                    "target_files": ["core/self_dev/founder_auth.py"],
                    "test_files": ["tests/test_fake.py"],
                    "hint": "This must be blocked by governance guard",
                    "next_objective_id": None,
                    "max_complexity": 1.0,
                    "dependencies": [],
                }
            }
            executor = GenuineAIExecutor(workspace_root=ws, mock_provider=True)
            with patch.dict(
                "core.self_dev.genuine_ai_executor.ALLOWLISTED_OBJECTIVES",
                fake_obj,
                clear=False,
            ):
                result = executor.execute_campaign_sequence(
                    start_objective_id="AUTODEV-OBJ-GOVERNANCE-TEST",
                    max_objectives=1,
                    campaign_id="TEST-GOVERNANCE-BLOCK",
                )
            assert result.get("status") == "HALTED_SECURITY_FAILURE", (
                f"Expected HALTED_SECURITY_FAILURE but got: {result.get('status')}"
            )


# ===========================================================================
# TEST 11 — V3 activate script dry-run
# ===========================================================================

class TestV3ActivateScriptDryRun:
    def test_v3_script_preview_mode(self):
        script = _WORKSPACE_M2_6 / "scripts" / "founder_confirm_activation_v3.py"
        if not script.exists():
            pytest.skip(f"V3 activate script not found: {script}")

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _make_minimal_v3_manifest(ws)
            proc = subprocess.run(
                [sys.executable, str(script), "--workspace", str(ws)],
                capture_output=True,
                text=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
            )
            assert proc.returncode == 0, (
                f"V3 script preview failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )


# ===========================================================================
# TEST 12 — Campaign-level auth scoping (approved_objective_ids)
# ===========================================================================

class TestCampaignAuthScoping:
    """validate_objective_authorization uses 'author' not 'requester'."""

    def test_objective_outside_approved_scope_rejected(self):
        """OBJ-006 not in [OBJ-005] → UntrustedPromptRejectedError."""
        executor = GenuineAIExecutor(workspace_root=_WORKSPACE_M2_6, mock_provider=True)
        with pytest.raises((UntrustedPromptRejectedError, ValueError, PermissionError)):
            executor.validate_objective_authorization(
                objective_id="AUTODEV-OBJ-006",
                author="j08daksh-byte",
                approved_objective_ids=["AUTODEV-OBJ-005"],
            )

    def test_objective_within_approved_scope_accepted(self):
        """OBJ-005 in [OBJ-005] → returns spec dict."""
        executor = GenuineAIExecutor(workspace_root=_WORKSPACE_M2_6, mock_provider=True)
        spec = executor.validate_objective_authorization(
            objective_id="AUTODEV-OBJ-005",
            author="j08daksh-byte",
            approved_objective_ids=["AUTODEV-OBJ-005"],
        )
        assert isinstance(spec, dict)
        assert spec.get("target_files")

    def test_all_p1_allowed_when_scope_is_none(self):
        """With approved_objective_ids=None, all P1 objectives must be accepted."""
        executor = GenuineAIExecutor(workspace_root=_WORKSPACE_M2_6, mock_provider=True)
        for obj_id in ["AUTODEV-OBJ-005", "AUTODEV-OBJ-006", "AUTODEV-OBJ-007", "AUTODEV-OBJ-008"]:
            spec = executor.validate_objective_authorization(
                objective_id=obj_id,
                author="j08daksh-byte",
                approved_objective_ids=None,
            )
            assert isinstance(spec, dict), f"Expected dict for {obj_id}"

    def test_unknown_objective_always_rejected(self):
        """An objective not in ALLOWLISTED_OBJECTIVES must always be rejected."""
        executor = GenuineAIExecutor(workspace_root=_WORKSPACE_M2_6, mock_provider=True)
        with pytest.raises((UntrustedPromptRejectedError, KeyError, ValueError)):
            executor.validate_objective_authorization(
                objective_id="AUTODEV-OBJ-FAKE-9999",
                author="j08daksh-byte",
                approved_objective_ids=None,
            )

    def test_unknown_author_rejected(self):
        """An author not in allowlist must be rejected."""
        executor = GenuineAIExecutor(workspace_root=_WORKSPACE_M2_6, mock_provider=True)
        with pytest.raises((UntrustedPromptRejectedError, ValueError, PermissionError)):
            executor.validate_objective_authorization(
                objective_id="AUTODEV-OBJ-005",
                author="malicious-actor",
                approved_objective_ids=None,
            )
