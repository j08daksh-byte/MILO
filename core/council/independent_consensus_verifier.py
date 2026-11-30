"""Independent Multi-Provider Consensus & Empirical Verifier.

Enforces distinct provider family diversity and empirical sandbox test supremacy
so that model consensus alone can never override failing automated verification.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
from typing import Any, Optional, Sequence


class ProviderFamily(str, Enum):
    """Canonical provider families for model independence checks."""

    GOOGLE = "google"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    META = "meta"
    MISTRAL = "mistral"
    DEEPSEEK = "deepseek"
    ALIBABA = "alibaba"
    LOCAL = "local"
    UNKNOWN = "unknown"


class Verdict(str, Enum):
    """Individual reviewer verdict."""

    APPROVE = "approve"
    REJECT = "reject"
    ABSTAIN = "abstain"
    ERROR = "error"


class ConsensusStatus(str, Enum):
    """Overall verification outcome."""

    VERIFIED = "verified"
    EMPIRICALLY_FAILED = "empirically_failed"
    EMPIRICAL_MISSING = "empirical_missing"
    INSUFFICIENT_DIVERSITY = "insufficient_diversity"
    QUORUM_NOT_MET = "quorum_not_met"
    CONSENSUS_REJECTED = "consensus_rejected"


_FAMILY_ALIASES: dict[str, str] = {
    "google": ProviderFamily.GOOGLE.value,
    "google_deepmind": ProviderFamily.GOOGLE.value,
    "deepmind": ProviderFamily.GOOGLE.value,
    "gcp": ProviderFamily.GOOGLE.value,
    "gemini": ProviderFamily.GOOGLE.value,
    "anthropic": ProviderFamily.ANTHROPIC.value,
    "claude": ProviderFamily.ANTHROPIC.value,
    "openai": ProviderFamily.OPENAI.value,
    "gpt": ProviderFamily.OPENAI.value,
    "meta": ProviderFamily.META.value,
    "llama": ProviderFamily.META.value,
    "mistral": ProviderFamily.MISTRAL.value,
    "deepseek": ProviderFamily.DEEPSEEK.value,
    "alibaba": ProviderFamily.ALIBABA.value,
    "qwen": ProviderFamily.ALIBABA.value,
    "local": ProviderFamily.LOCAL.value,
    "ollama": ProviderFamily.LOCAL.value,
    "vllm": ProviderFamily.LOCAL.value,
}

_MODEL_PREFIX_MAP: tuple[tuple[str, str], ...] = (
    ("gemini", ProviderFamily.GOOGLE.value),
    ("gemma", ProviderFamily.GOOGLE.value),
    ("palm", ProviderFamily.GOOGLE.value),
    ("claude", ProviderFamily.ANTHROPIC.value),
    ("sonnet", ProviderFamily.ANTHROPIC.value),
    ("opus", ProviderFamily.ANTHROPIC.value),
    ("haiku", ProviderFamily.ANTHROPIC.value),
    ("gpt", ProviderFamily.OPENAI.value),
    ("o1", ProviderFamily.OPENAI.value),
    ("o3", ProviderFamily.OPENAI.value),
    ("o4", ProviderFamily.OPENAI.value),
    ("chatgpt", ProviderFamily.OPENAI.value),
    ("llama", ProviderFamily.META.value),
    ("mistral", ProviderFamily.MISTRAL.value),
    ("mixtral", ProviderFamily.MISTRAL.value),
    ("codestral", ProviderFamily.MISTRAL.value),
    ("deepseek", ProviderFamily.DEEPSEEK.value),
    ("qwen", ProviderFamily.ALIBABA.value),
    ("ollama", ProviderFamily.LOCAL.value),
    ("vllm", ProviderFamily.LOCAL.value),
    ("local", ProviderFamily.LOCAL.value),
)


def normalize_provider_family(family: str) -> str:
    """Normalize a provider family string into a canonical identifier."""
    cleaned = family.strip().lower().replace("-", "_").replace(" ", "_")
    if not cleaned:
        return ProviderFamily.UNKNOWN.value
    return _FAMILY_ALIASES.get(cleaned, cleaned)


def infer_provider_family(model_name: str) -> str:
    """Infer the canonical provider family from a model name."""
    lowered = model_name.strip().lower()
    if not lowered:
        return ProviderFamily.UNKNOWN.value
    for token, family in _MODEL_PREFIX_MAP:
        if token in lowered:
            return family
    return ProviderFamily.UNKNOWN.value


@dataclass(frozen=True)
class ProviderReview:
    """A single independent review from a model provider."""

    reviewer_id: str
    model_name: str
    verdict: Verdict
    confidence: float = 1.0
    provider_family: str = ""
    rationale: str = ""
    findings: tuple[str, ...] = ()
    latency_ms: float = 0.0

    def __post_init__(self) -> None:
        if not self.reviewer_id or not self.reviewer_id.strip():
            raise ValueError("reviewer_id must be a non-empty string")
        if not self.model_name or not self.model_name.strip():
            raise ValueError("model_name must be a non-empty string")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0.0 and 1.0")
        if self.latency_ms < 0.0:
            raise ValueError("latency_ms must be non-negative")

        resolved_family = (
            normalize_provider_family(self.provider_family)
            if self.provider_family.strip()
            else infer_provider_family(self.model_name)
        )
        object.__setattr__(self, "provider_family", resolved_family)


@dataclass(frozen=True)
class EmpiricalTestResult:
    """Outcome of automated empirical sandbox verification."""

    suite_name: str
    passed: bool
    total_tests: int
    passed_tests: int
    failed_tests: int
    skipped_tests: int = 0
    exit_code: int = 0
    execution_time_ms: float = 0.0
    stdout_hash: str = ""
    error_summary: str = ""

    def __post_init__(self) -> None:
        if not self.suite_name or not self.suite_name.strip():
            raise ValueError("suite_name must be a non-empty string")
        if (
            self.total_tests < 0
            or self.passed_tests < 0
            or self.failed_tests < 0
            or self.skipped_tests < 0
        ):
            raise ValueError("test counts must be non-negative")
        if self.passed_tests + self.failed_tests + self.skipped_tests > self.total_tests:
            raise ValueError("sum of passed, failed, and skipped tests cannot exceed total_tests")
        if self.execution_time_ms < 0.0:
            raise ValueError("execution_time_ms must be non-negative")

    @property
    def empirically_passed(self) -> bool:
        """Return True only when all empirical integrity conditions hold."""
        return (
            self.passed
            and self.exit_code == 0
            and self.failed_tests == 0
            and self.total_tests > 0
            and self.passed_tests > 0
        )


@dataclass(frozen=True)
class VerificationPolicy:
    """Policy governing multi-provider consensus and empirical supremacy."""

    min_distinct_families: int = 2
    min_votes: int = 2
    approval_threshold: float = 0.66
    require_empirical_pass: bool = True
    use_confidence_weighting: bool = False
    block_on_critical_findings: bool = True
    critical_keywords: tuple[str, ...] = (
        "security",
        "vulnerability",
        "data loss",
        "injection",
        "bypass",
        "hardcoded secret",
    )

    def __post_init__(self) -> None:
        if self.min_distinct_families < 1:
            raise ValueError("min_distinct_families must be at least 1")
        if self.min_votes < 1:
            raise ValueError("min_votes must be at least 1")
        if not 0.0 < self.approval_threshold <= 1.0:
            raise ValueError("approval_threshold must be in (0.0, 1.0]")


@dataclass(frozen=True)
class ConsensusReport:
    """Immutable audit report produced by IndependentConsensusVerifier."""

    task_id: str
    status: ConsensusStatus
    approved: bool
    empirical_passed: bool
    distinct_families: tuple[str, ...]
    family_counts: dict[str, int]
    total_reviews: int
    valid_votes: int
    approve_count: int
    reject_count: int
    abstain_count: int
    error_count: int
    approval_ratio: float
    weighted_approval_score: float
    critical_findings: tuple[str, ...]
    reasons: tuple[str, ...]
    evidence_digest: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize the report to a JSON-compatible dictionary."""
        return {
            "task_id": self.task_id,
            "status": self.status.value,
            "approved": self.approved,
            "empirical_passed": self.empirical_passed,
            "distinct_families": list(self.distinct_families),
            "family_counts": dict(self.family_counts),
            "total_reviews": self.total_reviews,
            "valid_votes": self.valid_votes,
            "approve_count": self.approve_count,
            "reject_count": self.reject_count,
            "abstain_count": self.abstain_count,
            "error_count": self.error_count,
            "approval_ratio": self.approval_ratio,
            "weighted_approval_score": self.weighted_approval_score,
            "critical_findings": list(self.critical_findings),
            "reasons": list(self.reasons),
            "evidence_digest": self.evidence_digest,
        }


class IndependentConsensusVerifier:
    """Verifies multi-provider consensus under empirical sandbox test supremacy."""

    def __init__(self, policy: Optional[VerificationPolicy] = None) -> None:
        self.policy = policy or VerificationPolicy()

    def verify(
        self,
        task_id: str,
        reviews: Sequence[ProviderReview],
        empirical_result: Optional[EmpiricalTestResult] = None,
    ) -> ConsensusReport:
        """Evaluate provider reviews and empirical test results against policy."""
        if not task_id or not task_id.strip():
            raise ValueError("task_id must be a non-empty string")

        seen_reviewers: set[str] = set()
        for review in reviews:
            if review.reviewer_id in seen_reviewers:
                raise ValueError(f"Duplicate reviewer_id detected: {review.reviewer_id}")
            seen_reviewers.add(review.reviewer_id)

        approves = [r for r in reviews if r.verdict == Verdict.APPROVE]
        rejects = [r for r in reviews if r.verdict == Verdict.REJECT]
        abstains = [r for r in reviews if r.verdict == Verdict.ABSTAIN]
        errors = [r for r in reviews if r.verdict == Verdict.ERROR]

        valid_reviews = approves + rejects
        valid_votes = len(valid_reviews)

        family_counts: dict[str, int] = {}
        for review in valid_reviews:
            family_counts[review.provider_family] = (
                family_counts.get(review.provider_family, 0) + 1
            )
        distinct_families = tuple(sorted(family_counts.keys()))

        approval_ratio = len(approves) / valid_votes if valid_votes > 0 else 0.0
        total_confidence = sum(r.confidence for r in valid_reviews)
        if total_confidence > 0.0:
            weighted_approval_score = sum(r.confidence for r in approves) / total_confidence
        else:
            weighted_approval_score = approval_ratio

        critical_findings = self._collect_critical_findings(reviews)
        empirical_passed = (
            empirical_result.empirically_passed if empirical_result is not None else False
        )

        reasons: list[str] = []
        status: ConsensusStatus
        approved = False

        # Empirical sandbox test supremacy: a failing empirical run always blocks approval.
        if empirical_result is not None and not empirical_passed:
            status = ConsensusStatus.EMPIRICALLY_FAILED
            reasons.append(
                f"Empirical sandbox suite '{empirical_result.suite_name}' failed "
                f"(exit_code={empirical_result.exit_code}, failed={empirical_result.failed_tests}, "
                f"passed={empirical_result.passed_tests}/{empirical_result.total_tests})."
            )
        elif self.policy.require_empirical_pass and empirical_result is None:
            status = ConsensusStatus.EMPIRICAL_MISSING
            reasons.append("Empirical sandbox test result is required but missing.")
        elif valid_votes < self.policy.min_votes:
            status = ConsensusStatus.QUORUM_NOT_MET
            reasons.append(
                f"Valid votes ({valid_votes}) below required minimum ({self.policy.min_votes})."
            )
        elif len(distinct_families) < self.policy.min_distinct_families:
            status = ConsensusStatus.INSUFFICIENT_DIVERSITY
            reasons.append(
                f"Distinct provider families ({len(distinct_families)}: {list(distinct_families)}) "
                f"below required minimum ({self.policy.min_distinct_families})."
            )
        elif self.policy.block_on_critical_findings and critical_findings:
            status = ConsensusStatus.CONSENSUS_REJECTED
            reasons.append(
                f"Blocked due to {len(critical_findings)} critical finding(s)."
            )
        else:
            effective_score = (
                weighted_approval_score
                if self.policy.use_confidence_weighting
                else approval_ratio
            )
            if effective_score >= self.policy.approval_threshold:
                status = ConsensusStatus.VERIFIED
                approved = True
                reasons.append(
                    f"Verified across {len(distinct_families)} distinct provider families "
                    f"with score {effective_score:.3f} >= {self.policy.approval_threshold:.3f}."
                )
            else:
                status = ConsensusStatus.CONSENSUS_REJECTED
                reasons.append(
                    f"Approval score {effective_score:.3f} below threshold "
                    f"{self.policy.approval_threshold:.3f}."
                )

        evidence_digest = self._compute_digest(task_id, reviews, empirical_result)

        return ConsensusReport(
            task_id=task_id,
            status=status,
            approved=approved,
            empirical_passed=empirical_passed,
            distinct_families=distinct_families,
            family_counts=family_counts,
            total_reviews=len(reviews),
            valid_votes=valid_votes,
            approve_count=len(approves),
            reject_count=len(rejects),
            abstain_count=len(abstains),
            error_count=len(errors),
            approval_ratio=round(approval_ratio, 6),
            weighted_approval_score=round(weighted_approval_score, 6),
            critical_findings=critical_findings,
            reasons=tuple(reasons),
            evidence_digest=evidence_digest,
        )

    def _collect_critical_findings(self, reviews: Sequence[ProviderReview]) -> tuple[str, ...]:
        keywords = tuple(kw.lower() for kw in self.policy.critical_keywords)
        matched: list[str] = []
        for review in reviews:
            for finding in review.findings:
                lowered = finding.lower()
                if any(kw in lowered for kw in keywords):
                    matched.append(f"[{review.reviewer_id}] {finding}")
        return tuple(matched)

    @staticmethod
    def _compute_digest(
        task_id: str,
        reviews: Sequence[ProviderReview],
        empirical_result: Optional[EmpiricalTestResult],
    ) -> str:
        payload = {
            "task_id": task_id,
            "reviews": [
                {
                    "reviewer_id": r.reviewer_id,
                    "model_name": r.model_name,
                    "provider_family": r.provider_family,
                    "verdict": r.verdict.value,
                    "confidence": r.confidence,
                    "findings": list(r.findings),
                }
                for r in sorted(reviews, key=lambda item: item.reviewer_id)
            ],
            "empirical_result": (
                {
                    "suite_name": empirical_result.suite_name,
                    "passed": empirical_result.passed,
                    "total_tests": empirical_result.total_tests,
                    "passed_tests": empirical_result.passed_tests,
                    "failed_tests": empirical_result.failed_tests,
                    "skipped_tests": empirical_result.skipped_tests,
                    "exit_code": empirical_result.exit_code,
                    "stdout_hash": empirical_result.stdout_hash,
                }
                if empirical_result is not None
                else None
            ),
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()