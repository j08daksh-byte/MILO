import pytest
from continuous_acceptance_gate import (
    AcceptanceReport,
    ContinuousAcceptanceGate,
    DriftReport,
    GateCheckResult,
)


def test_deliverable_scope_passes_within_allowed_prefix():
    gate = ContinuousAcceptanceGate(allowed_scope=["src/continuous_acceptance", "tests"])
    res = gate.verify_deliverable_scope(["src/continuous_acceptance/gate.py", "tests/test_gate.py"])
    assert isinstance(res, GateCheckResult)
    assert res.passed is True
    assert res.violations == ()


def test_deliverable_scope_fails_outside_allowed_scope():
    gate = ContinuousAcceptanceGate(allowed_scope=["src/continuous_acceptance"])
    res = gate.verify_deliverable_scope(["src/continuous_acceptance/gate.py", "README.md"])
    assert res.passed is False
    assert len(res.violations) == 1
    assert "README.md" in res.violations[0]


def test_deliverable_scope_empty_modified_paths_passes():
    gate = ContinuousAcceptanceGate(allowed_scope=[])
    res = gate.verify_deliverable_scope([])
    assert res.passed is True


def test_governance_immutability_detects_modified_governance_path():
    gate = ContinuousAcceptanceGate(immutable_governance_paths=["AGENTS.md", "config/model_routing.json"])
    res = gate.verify_governance_immutability(["src/app.py", "AGENTS.md"])
    assert res.passed is False
    assert any("AGENTS.md" in v for v in res.violations)


def test_governance_immutability_detects_hash_mismatch_and_missing():
    gate = ContinuousAcceptanceGate(immutable_governance_paths=["AGENTS.md"])
    res = gate.verify_governance_immutability(
        modified_paths=["src/app.py"],
        baseline_hashes={"AGENTS.md": "abc", "BIBLE.md": "xyz"},
        governance_hashes={"AGENTS.md": "def"},
    )
    assert res.passed is False
    assert len(res.violations) == 2


def test_zero_spend_invariant_passes_and_fails():
    gate = ContinuousAcceptanceGate(max_spend_usd=0.0)
    ok = gate.verify_zero_spend(spend_usd=0.0, paid_api_calls=0)
    assert ok.passed is True

    fail_spend = gate.verify_zero_spend(spend_usd=0.01, paid_api_calls=0)
    assert fail_spend.passed is False

    fail_calls = gate.verify_zero_spend(spend_usd=0.0, paid_api_calls=2)
    assert fail_calls.passed is False


def test_evaluate_aggregates_all_checks():
    gate = ContinuousAcceptanceGate(
        allowed_scope=["src"],
        immutable_governance_paths=["AGENTS.md"],
        max_spend_usd=0.0,
    )
    report = gate.evaluate(
        modified_paths=["src/module.py"],
        spend_usd=0.0,
        paid_api_calls=0,
        baseline_hashes={"AGENTS.md": "h1"},
        governance_hashes={"AGENTS.md": "h1"},
    )
    assert isinstance(report, AcceptanceReport)
    assert report.passed is True
    assert len(report.checks) == 3
    assert report.violations == ()


def test_detect_drift_within_and_outside_tolerance():
    gate = ContinuousAcceptanceGate()
    no_drift = gate.detect_drift({"latency": 1.0, "accuracy": 0.95}, {"latency": 1.02, "accuracy": 0.94}, tolerance=0.05)
    assert isinstance(no_drift, DriftReport)
    assert no_drift.drifted is False

    with_drift = gate.detect_drift({"latency": 1.0, "accuracy": 0.95}, {"latency": 1.2, "extra": 0.5}, tolerance=0.05)
    assert with_drift.drifted is True
    assert "latency" in with_drift.drifted_metrics
    assert with_drift.missing_metrics == ("accuracy",)
    assert with_drift.unexpected_metrics == ("extra",)


def test_invalid_negative_thresholds_raise():
    with pytest.raises(ValueError):
        ContinuousAcceptanceGate(max_spend_usd=-1.0)
    gate = ContinuousAcceptanceGate()
    with pytest.raises(ValueError):
        gate.detect_drift({}, {}, tolerance=-0.1)