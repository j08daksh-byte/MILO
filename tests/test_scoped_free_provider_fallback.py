"""Offline authorization regressions for the scoped free-provider execution lane."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.self_dev import github_inbox
from core.self_dev.dev_activation import DevActivationWorkflow
from core.council.free_provider_adapters import _parse_reset_delay, _parse_retry_after
from core.council.free_provider_adapters import GroqFreeAdapter, ProviderRequestError
from core.economy.quota_recovery_controller import QuotaExhaustionEvent, QuotaRecoveryController
from core.self_dev.goal_intake import AllowedDevGoalTemplate
from scripts import self_dev_step


def _scope(tmp_path: Path, monkeypatch, spec: dict):
    (tmp_path / "config").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_provider_acceptance.py").write_text(
        "from pathlib import Path\n\ndef test_acceptance_target_name_is_canonical():\n    assert Path(__file__).name == 'test_provider_acceptance.py'\n",
        encoding="utf-8",
    )
    manifest = tmp_path / "candidate.json"
    manifest.write_text("synthetic-candidate", encoding="utf-8")
    manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    (tmp_path / "config" / "remote_pilot_authorization.json").write_text(
        json.dumps({
            "authorization_id": "SYNTHETIC-GROQ-TEST",
            "expires_at": "2099-01-01T00:00:00+00:00",
            "authorized_candidate_id": "SYNTHETIC_CANDIDATE",
            "authorized_manifest_sha256": manifest_sha,
            "scoped_tasks": {"SYNTHETIC-GROQ-01": spec},
        }), encoding="utf-8",
    )
    monkeypatch.setattr(
        DevActivationWorkflow, "validate_release_candidate",
        lambda self, **_: SimpleNamespace(to_dict=lambda: {
            "is_valid": True, "candidate_id": "SYNTHETIC_CANDIDATE", "manifest_path": str(manifest),
        }),
    )
    return github_inbox.resolve_authorized_scoped_task(
        tmp_path, task_id="SYNTHETIC-GROQ-01", goal_key="synthetic_quota_recovery",
    )


def _valid_spec(**overrides):
    return {
        "goal_key": "synthetic_quota_recovery",
        "title": "[SYNTHETIC] Select an eligible free provider",
        "description": "[SYNTHETIC] Add an eligibility helper using existing cooldown state.",
        "allowed_target_files": ["core/economy/quota_recovery_controller.py"],
        "test_target": "tests/test_provider_acceptance.py",
        "provider": "groq_free",
        "model": "openai/gpt-oss-20b",
        "synthetic_only": True,
        "token_budget": 1200,
        **overrides,
    }


def test_groq_scope_is_bound_and_synthetic_only(tmp_path, monkeypatch):
    scope = _scope(tmp_path, monkeypatch, _valid_spec())
    assert scope["provider"] == "groq_free"
    assert scope["model"] == "openai/gpt-oss-20b"
    assert scope["synthetic_only"] is True
    assert scope["scope_digest"]
    assert scope["canonical_proposal_id"].startswith("PROP-MS-")


@pytest.mark.parametrize("overrides, message", [
    ({"provider": "unknown"}, "unauthorized provider"),
    ({"synthetic_only": False}, "synthetic_only"),
    ({"model": "llama-3.3-70b-versatile"}, "unauthorized free Groq model"),
])
def test_groq_scope_rejects_unapproved_provider_modes(tmp_path, monkeypatch, overrides, message):
    with pytest.raises(PermissionError, match=message):
        _scope(tmp_path, monkeypatch, _valid_spec(**overrides))


def test_remote_envelope_cannot_select_provider(tmp_path, monkeypatch):
    _scope(tmp_path, monkeypatch, _valid_spec())
    with pytest.raises(PermissionError, match="cannot override 'provider'"):
        github_inbox.resolve_authorized_scoped_task(
            tmp_path,
            task_id="SYNTHETIC-GROQ-01",
            goal_key="synthetic_quota_recovery",
            envelope={"provider": "groq_free"},
        )


def test_provider_reset_hints_are_parsed_without_fabricating_values():
    assert _parse_retry_after("12") == 12.0
    assert _parse_reset_delay("2m59.5s") == 179.5
    assert _parse_reset_delay("7.25s") == 7.25
    assert _parse_reset_delay("unknown") is None


def test_scoped_provider_unknown_transport_is_held_and_never_retried(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    test_target = tmp_path / "tests" / "test_acceptance.py"
    test_target.write_text(
        "from pathlib import Path\n\ndef test_acceptance_target_name_is_canonical():\n    assert Path(__file__).name == 'test_acceptance.py'\n",
        encoding="utf-8",
    )
    (tmp_path / "config").mkdir()
    now = datetime.now(timezone.utc).isoformat()
    (tmp_path / "config" / "groq_free_tier_policy.json").write_text(json.dumps({
        "privacy_and_billing_controls": {
            "configured_budget_limit_usd": 0.0,
            "zero_data_retention": True,
            "no_training_on_customer_data": True,
            "no_automatic_paid_fallback": True,
            "no_subscription_upgrade": True,
        },
        "zero_cost_eligibility_evidence": {
            "free_plan_verified": True,
            "no_active_paid_subscription": True,
            "model_free_tier_entitlement_verified": True,
            "provider_billing_behavior_verified": True,
            "zdr_enabled_verified": True,
            "explicit_founder_authorization": True,
            "evidence_verified_at": now,
            "evidence_max_age_hours": 168,
        },
    }), encoding="utf-8")
    recovery = QuotaRecoveryController(
        storage_path=tmp_path / "data" / "economy" / "quota_recovery_state.json",
    )
    recovery.checkpoint_on_exhaustion(
        task_id="synthetic-primary-quota",
        state_snapshot={"synthetic_only": True},
        event=QuotaExhaustionEvent(
            provider="antigravity", model="gemini-4-hydrogen-low",
            retry_after_seconds=120, reason="INJECTED_SYNTHETIC_QUOTA_REJECTION",
        ),
    )
    template = AllowedDevGoalTemplate(
        goal_key="synthetic_quota_recovery", title="[SYNTHETIC] scoped proposal",
        description="[SYNTHETIC] scoped proposal", allowed_target_files=("core/economy/probe.py",),
        required_keywords=(), model="openai/gpt-oss-20b", provider="groq_free",
        synthetic_only=True, token_budget=1200,
    )
    scope = {
        "provider": "groq_free", "synthetic_only": True, "model": "openai/gpt-oss-20b",
        "task_id": "synthetic-unknown-provider-outcome", "scope_digest": "a" * 64,
        "canonical_staging_id": "STAGE-MS-SYNTHETIC-UNKNOWN",
        "canonical_proposal_id": "PROP-MS-SYNTHETIC-UNKNOWN",
        "allowed_target_files": ["core/economy/probe.py"], "test_target": "tests/test_acceptance.py",
        "title": "[SYNTHETIC] scoped proposal", "description": "[SYNTHETIC] scoped proposal",
        "token_budget": 1200,
    }
    monkeypatch.setattr(self_dev_step, "_resolve_worker_template", lambda *_: (template, scope))
    calls = []

    def injected_transport_failure(self, request):
        calls.append(request)
        raise ProviderRequestError("synthetic injected transport interruption", retryable=True)

    monkeypatch.setattr(GroqFreeAdapter, "invoke", injected_transport_failure)
    result = self_dev_step.run_step(
        ws=tmp_path, milestone_id="MS-SYNTHETIC-UNKNOWN", goal_key=template.goal_key,
        step="provider-propose",
    )
    assert len(calls) == 1
    assert result["error"] == "provider_transport_outcome_unknown"
    assert result["usage"]["usage_unknown"] is True
    assert result["usage"]["call_attempted"] is True
