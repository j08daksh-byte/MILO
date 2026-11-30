from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping


def _normalize_path(path: str) -> str:
    return path.replace("\\", "/").strip().rstrip("/")


@dataclass(frozen=True)
class GateCheckResult:
    name: str
    passed: bool
    violations: tuple[str, ...] = ()
    details: str = ""


@dataclass(frozen=True)
class AcceptanceReport:
    passed: bool
    checks: tuple[GateCheckResult, ...]
    violations: tuple[str, ...] = ()


@dataclass(frozen=True)
class DriftReport:
    drifted: bool
    drifted_metrics: dict[str, tuple[float, float]] = field(default_factory=dict)
    missing_metrics: tuple[str, ...] = ()
    unexpected_metrics: tuple[str, ...] = ()


class ContinuousAcceptanceGate:
    """Continuous Empirical Acceptance & Drift Gate.

    Verifies deliverable scope, governance immutability, zero-spend invariants,
    and empirical metric drift.
    """

    def __init__(
        self,
        allowed_scope: Iterable[str] | None = None,
        immutable_governance_paths: Iterable[str] | None = None,
        max_spend_usd: float = 0.0,
    ) -> None:
        if max_spend_usd < 0.0:
            raise ValueError("max_spend_usd must be non-negative")
        self.allowed_scope: tuple[str, ...] = tuple(
            _normalize_path(p) for p in (allowed_scope or ()) if _normalize_path(p)
        )
        self.immutable_governance_paths: tuple[str, ...] = tuple(
            _normalize_path(p)
            for p in (immutable_governance_paths or ())
            if _normalize_path(p)
        )
        self.max_spend_usd: float = float(max_spend_usd)

    def _in_scope(self, path: str) -> bool:
        norm = _normalize_path(path)
        for prefix in self.allowed_scope:
            if norm == prefix or norm.startswith(prefix + "/"):
                return True
        return False

    def verify_deliverable_scope(self, modified_paths: Iterable[str]) -> GateCheckResult:
        paths = [_normalize_path(p) for p in modified_paths if _normalize_path(p)]
        if not paths:
            return GateCheckResult(
                name="deliverable_scope",
                passed=True,
                details="No modified paths to verify.",
            )
        if not self.allowed_scope:
            violations = tuple(f"Out of scope (no allowed scope configured): {p}" for p in paths)
            return GateCheckResult(
                name="deliverable_scope",
                passed=False,
                violations=violations,
                details="Modified paths found with empty allowed_scope.",
            )
        out_of_scope = tuple(
            f"Out of scope: {p}" for p in paths if not self._in_scope(p)
        )
        return GateCheckResult(
            name="deliverable_scope",
            passed=len(out_of_scope) == 0,
            violations=out_of_scope,
            details="All modified paths within allowed scope." if not out_of_scope else "Scope violation detected.",
        )

    def verify_governance_immutability(
        self,
        modified_paths: Iterable[str],
        governance_hashes: Mapping[str, str] | None = None,
        baseline_hashes: Mapping[str, str] | None = None,
    ) -> GateCheckResult:
        violations: list[str] = []
        paths = [_normalize_path(p) for p in modified_paths if _normalize_path(p)]
        for p in paths:
            for gov in self.immutable_governance_paths:
                if p == gov or p.startswith(gov + "/"):
                    violations.append(f"Governance path modified: {p}")
                    break

        if baseline_hashes is not None:
            current = governance_hashes or {}
            for key, expected_hash in baseline_hashes.items():
                if key not in current:
                    violations.append(f"Governance hash missing: {key}")
                elif current[key] != expected_hash:
                    violations.append(f"Governance hash mismatch: {key}")

        return GateCheckResult(
            name="governance_immutability",
            passed=len(violations) == 0,
            violations=tuple(violations),
            details="Governance artifacts immutable." if not violations else "Governance immutability violated.",
        )

    def verify_zero_spend(self, spend_usd: float, paid_api_calls: int = 0) -> GateCheckResult:
        violations: list[str] = []
        if spend_usd < 0.0:
            violations.append(f"Negative spend reported: {spend_usd}")
        if spend_usd > self.max_spend_usd:
            violations.append(
                f"Spend {spend_usd:.4f} exceeds max allowed {self.max_spend_usd:.4f}"
            )
        if paid_api_calls < 0:
            violations.append(f"Negative paid_api_calls reported: {paid_api_calls}")
        elif paid_api_calls > 0:
            violations.append(f"Paid API calls detected: {paid_api_calls}")

        return GateCheckResult(
            name="zero_spend",
            passed=len(violations) == 0,
            violations=tuple(violations),
            details="Zero-spend invariant satisfied." if not violations else "Zero-spend invariant violated.",
        )

    def evaluate(
        self,
        modified_paths: Iterable[str],
        spend_usd: float = 0.0,
        paid_api_calls: int = 0,
        governance_hashes: Mapping[str, str] | None = None,
        baseline_hashes: Mapping[str, str] | None = None,
    ) -> AcceptanceReport:
        paths = list(modified_paths)
        scope_res = self.verify_deliverable_scope(paths)
        gov_res = self.verify_governance_immutability(
            paths,
            governance_hashes=governance_hashes,
            baseline_hashes=baseline_hashes,
        )
        spend_res = self.verify_zero_spend(spend_usd=spend_usd, paid_api_calls=paid_api_calls)
        checks = (scope_res, gov_res, spend_res)
        all_violations = tuple(v for c in checks for v in c.violations)
        return AcceptanceReport(
            passed=all(c.passed for c in checks),
            checks=checks,
            violations=all_violations,
        )

    def detect_drift(
        self,
        baseline_metrics: Mapping[str, float],
        current_metrics: Mapping[str, float],
        tolerance: float = 0.05,
    ) -> DriftReport:
        if tolerance < 0.0:
            raise ValueError("tolerance must be non-negative")
        drifted_metrics: dict[str, tuple[float, float]] = {}
        missing: list[str] = []
        for key, base_val in baseline_metrics.items():
            if key not in current_metrics:
                missing.append(key)
                continue
            curr_val = current_metrics[key]
            if abs(curr_val - base_val) > tolerance:
                drifted_metrics[key] = (float(base_val), float(curr_val))
        unexpected = tuple(k for k in current_metrics if k not in baseline_metrics)
        drifted = bool(drifted_metrics or missing or unexpected)
        return DriftReport(
            drifted=drifted,
            drifted_metrics=drifted_metrics,
            missing_metrics=tuple(missing),
            unexpected_metrics=unexpected,
        )