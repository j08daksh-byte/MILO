"""
Targeted V4 Independent AI Integration & Continuous Development Readiness Tests.
Strictly offline, zero live API calls, zero live store contamination.
"""
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.council.free_provider_adapters import (
    FreeProviderAdapter,
    FreeProviderRegistry,
    SUPPORTED_FREE_PROVIDERS,
)
from core.council.independent_consensus_verifier import IndependentConsensusVerifier
from core.economy.quota_recovery_controller import QuotaRecoveryController
from core.self_dev.dev_activation import DevActivationWorkflow
from core.self_dev.founder_auth import GovernanceModificationBlockedError
from core.self_dev.roadmap_selector import RoadmapSelector


def test_free_provider_adapter_enforces_zero_spend_and_free_suffix():
    with pytest.raises(PermissionError):
        FreeProviderAdapter(SUPPORTED_FREE_PROVIDERS["groq"], max_spend_usd=0.01)

    adapter = FreeProviderAdapter(SUPPORTED_FREE_PROVIDERS["openrouter_free"])
    with pytest.raises(PermissionError):
        adapter.invoke("hello", model="openai/gpt-4o")  # missing :free suffix


def test_free_provider_adapter_fails_closed_without_credentials(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    adapter = FreeProviderAdapter(SUPPORTED_FREE_PROVIDERS["groq"])
    assert adapter.is_configured() is False
    with pytest.raises(PermissionError):
        adapter.invoke("review this diff")


def test_free_provider_registry_health_cooldown_and_selection(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "dummy-test-key")
    reg = FreeProviderRegistry()
    spec = reg.select_independent_reviewer(primary_family="google_gemini")
    assert spec is not None
    assert spec.provider_family != "google_gemini"

    reg.record_failure("groq", "HTTP 429 rate limit", cooldown_seconds=120.0)
    assert reg.health["groq"].healthy is False
    spec2 = reg.select_independent_reviewer(primary_family="google_gemini")
    assert spec2 is None or spec2.provider_id != "groq"


def test_roadmap_selector_skips_only_live_verified_and_blocks_governance():
    sel = RoadmapSelector()
    allowlist = {
        "OBJ-A": {"target_files": ["core/a.py"], "dependencies": []},
        "OBJ-B": {"target_files": ["core/b.py"], "dependencies": ["OBJ-A"]},
        "OBJ-GOV": {"target_files": ["core/self_dev/founder_auth.py"], "dependencies": ["OBJ-A"]},
    }
    journal = {
        "executions": {
            "OBJ-A": {"status": "VERIFIED_SUCCESS", "is_genuine_ai": True, "provider_mode": "LIVE_ANTIGRAVITY_CLI"},
            "OBJ-B": {"status": "VERIFIED_SUCCESS", "is_genuine_ai": False, "provider_mode": "MOCKED_PRE_ACTIVATION"},
        }
    }
    pick = sel.select_next_eligible(allowlist, journal, approved_scope=["OBJ-A", "OBJ-B"])
    assert pick["selected_objective_id"] == "OBJ-B"

    with pytest.raises(GovernanceModificationBlockedError):
        sel.select_next_eligible(allowlist, journal, approved_scope=["OBJ-GOV"])


def test_quota_recovery_controller_pause_cooldown_and_auto_resume(tmp_path):
    ctrl = QuotaRecoveryController(tmp_path, base_cooldown_seconds=60.0)
    cp = ctrl.checkpoint_pause(reason="HTTP 429", objective_id="AUTODEV-OBJ-009", campaign_id="V4")
    assert cp.paused is True

    early = ctrl.can_auto_resume(auth_valid=True, quota_available=True, now_epoch=cp.paused_at_epoch + 10)
    assert early["can_resume"] is False
    assert "COOLDOWN_ACTIVE" in early["reason"]

    invalid_auth = ctrl.can_auto_resume(auth_valid=False, quota_available=True, now_epoch=cp.resume_after_epoch + 1)
    assert invalid_auth["can_resume"] is False
    assert invalid_auth["reason"] == "AUTHORIZATION_INVALID_OR_EXPIRED"

    ready = ctrl.can_auto_resume(auth_valid=True, quota_available=True, now_epoch=cp.resume_after_epoch + 1)
    assert ready["can_resume"] is True


def test_independent_consensus_verifier_distinguishes_same_family_and_empirical_supremacy():
    v = IndependentConsensusVerifier()
    # Same-family Gemini escalation is NOT independent multi-provider consensus
    same = v.verify(
        primary_provider_family="google_gemini",
        reviewer_provider_families=["google_gemini"],
        reviewer_agreements=[True],
        sandbox_passed=True,
    )
    assert same.is_independent_multi_provider is False
    assert same.consensus_reached is False

    # Cross-provider consensus overridden when sandbox fails
    failed_test = v.verify(
        primary_provider_family="google_gemini",
        reviewer_provider_families=["groq_lpu"],
        reviewer_agreements=[True],
        sandbox_passed=False,
    )
    assert failed_test.final_status == "REJECTED_EMPIRICAL_FAILURE"
    assert failed_test.empirical_overrode_consensus is True

    # Cross-provider + passing sandbox -> accepted independent multi-provider
    ok = v.verify(
        primary_provider_family="google_gemini",
        reviewer_provider_families=["groq_lpu"],
        reviewer_agreements=[True],
        sandbox_passed=True,
    )
    assert ok.final_status == "ACCEPTED_INDEPENDENT_MULTI_PROVIDER"
    assert ok.is_independent_multi_provider is True


def test_v4_manifest_and_activation_preview_valid_in_both_workspaces():
    for root in (
        Path("E:/MILO/dev_workspaces/dev_M2_6"),
        Path("E:/MILO/dev_workspaces/dev_candidate_p0"),
    ):
        res = DevActivationWorkflow(workspace_root=root).validate_release_candidate()
        d = res.to_dict()
        assert d["candidate_id"] == "RC_MILO_P2_INDEPENDENT_AI_V4_20261127"
        assert d["is_valid"] is True, f"Invalid V4 manifest in {root}: {d}"

    proc = subprocess.run(
        [sys.executable, str(_WS / "scripts" / "founder_confirm_activation_v4.py")],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0
    assert "RC_MILO_P2_INDEPENDENT_AI_V4_20261127" in proc.stdout
