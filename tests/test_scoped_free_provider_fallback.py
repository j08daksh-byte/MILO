"""Offline authorization regressions for the scoped free-provider execution lane."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.self_dev import github_inbox
from core.self_dev.dev_activation import DevActivationWorkflow
from core.council.free_provider_adapters import _parse_reset_delay, _parse_retry_after


def _scope(tmp_path: Path, monkeypatch, spec: dict):
    (tmp_path / "config").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_provider_acceptance.py").write_text("def test_placeholder():\n    assert 1 == 1\n", encoding="utf-8")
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
