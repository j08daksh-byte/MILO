from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import re
from typing import Any, Optional, Sequence


class SubtaskStatus(str, Enum):
    """Execution lifecycle status for a decomposed subtask."""

    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


class ObjectiveCategory(str, Enum):
    """Allowlisted objective categories supported by the decomposer."""

    CODE_IMPLEMENTATION = "code_implementation"
    TEST_VERIFICATION = "test_verification"
    DATA_PIPELINE = "data_pipeline"
    DOCUMENTATION = "documentation"
    SECURITY_AUDIT = "security_audit"


class DecompositionError(Exception):
    """Base exception for task decomposition and dependency bridge errors."""


class DisallowedObjectiveError(DecompositionError):
    """Raised when an objective fails allowlist or safety validation."""


class CyclicDependencyError(DecompositionError):
    """Raised when subtask dependencies form a cycle."""


class UnknownSubtaskError(DecompositionError):
    """Raised when a subtask or dependency ID cannot be resolved."""


@dataclass(frozen=True)
class VerificationSpec:
    """Verifiable acceptance specification attached to each subtask."""

    criterion: str
    verification_type: str
    expected_outcome: str
    required: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "criterion": self.criterion,
            "verification_type": self.verification_type,
            "expected_outcome": self.expected_outcome,
            "required": self.required,
        }


@dataclass
class Subtask:
    """Atomic unit of work produced by task decomposition."""

    subtask_id: str
    title: str
    description: str
    phase: str
    dependencies: tuple[str, ...]
    verification: VerificationSpec
    estimated_effort_minutes: int = 15
    status: SubtaskStatus = SubtaskStatus.PENDING
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "subtask_id": self.subtask_id,
            "title": self.title,
            "description": self.description,
            "phase": self.phase,
            "dependencies": list(self.dependencies),
            "verification": self.verification.to_dict(),
            "estimated_effort_minutes": self.estimated_effort_minutes,
            "status": self.status.value,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class AllowlistRule:
    """Policy rule authorizing and categorizing matching objectives."""

    rule_id: str
    category: ObjectiveCategory
    pattern: str
    description: str
    max_subtasks: int = 20
    enabled: bool = True


def _compute_checksum(
    objective: str,
    category: ObjectiveCategory,
    matched_rule_id: str,
    subtasks: Sequence[Subtask],
) -> str:
    payload = {
        "objective": objective,
        "category": category.value,
        "matched_rule_id": matched_rule_id,
        "subtasks": [
            {
                "subtask_id": task.subtask_id,
                "title": task.title,
                "phase": task.phase,
                "dependencies": list(task.dependencies),
                "verification": task.verification.to_dict(),
            }
            for task in subtasks
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class DecompositionPlan:
    """Dependency-ordered execution plan of verifiable subtasks."""

    plan_id: str
    objective: str
    category: ObjectiveCategory
    matched_rule_id: str
    subtasks: list[Subtask]
    created_at: str
    checksum: str

    def get_subtask(self, subtask_id: str) -> Subtask:
        for task in self.subtasks:
            if task.subtask_id == subtask_id:
                return task
        raise UnknownSubtaskError(f"Unknown subtask_id: '{subtask_id}'")

    def get_ready_subtasks(self) -> list[Subtask]:
        completed_ids = {
            task.subtask_id
            for task in self.subtasks
            if task.status == SubtaskStatus.COMPLETED
        }
        ready: list[Subtask] = []
        for task in self.subtasks:
            if task.status in (SubtaskStatus.PENDING, SubtaskStatus.READY):
                if all(dep_id in completed_ids for dep_id in task.dependencies):
                    ready.append(task)
        return ready

    def mark_status(self, subtask_id: str, new_status: SubtaskStatus) -> Subtask:
        target = self.get_subtask(subtask_id)
        if new_status in (SubtaskStatus.RUNNING, SubtaskStatus.COMPLETED):
            unmet = [
                dep_id
                for dep_id in target.dependencies
                if self.get_subtask(dep_id).status != SubtaskStatus.COMPLETED
            ]
            if unmet:
                raise DecompositionError(
                    f"Cannot transition '{subtask_id}' to {new_status.value}; "
                    f"unmet dependencies: {', '.join(unmet)}"
                )
        target.status = new_status
        if new_status == SubtaskStatus.FAILED:
            self._propagate_blocked(subtask_id)
        return target

    def _propagate_blocked(self, failed_id: str) -> None:
        blocked_sources = {failed_id}
        changed = True
        while changed:
            changed = False
            for task in self.subtasks:
                if task.status in (SubtaskStatus.PENDING, SubtaskStatus.READY):
                    if any(dep_id in blocked_sources for dep_id in task.dependencies):
                        task.status = SubtaskStatus.BLOCKED
                        blocked_sources.add(task.subtask_id)
                        changed = True

    def is_complete(self) -> bool:
        return bool(self.subtasks) and all(
            task.status == SubtaskStatus.COMPLETED for task in self.subtasks
        )

    def progress_summary(self) -> dict[str, int]:
        counts: dict[str, int] = {status.value: 0 for status in SubtaskStatus}
        for task in self.subtasks:
            counts[task.status.value] += 1
        counts["total"] = len(self.subtasks)
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "objective": self.objective,
            "category": self.category.value,
            "matched_rule_id": self.matched_rule_id,
            "created_at": self.created_at,
            "checksum": self.checksum,
            "subtasks": [task.to_dict() for task in self.subtasks],
        }


def default_allowlist_rules() -> list[AllowlistRule]:
    """Return the built-in allowlist rules for supported objective domains."""
    return [
        AllowlistRule(
            rule_id="rule-security-audit",
            category=ObjectiveCategory.SECURITY_AUDIT,
            pattern=r"\b(audit|security|hardening|compliance|scan|sanitize)\b",
            description="Authorize security audits, hardening, and compliance checks.",
            max_subtasks=15,
        ),
        AllowlistRule(
            rule_id="rule-test-verification",
            category=ObjectiveCategory.TEST_VERIFICATION,
            pattern=r"\b(test|verify|validate|benchmark|qa|coverage)\b",
            description="Authorize automated testing, verification, and coverage workflows.",
            max_subtasks=15,
        ),
        AllowlistRule(
            rule_id="rule-data-pipeline",
            category=ObjectiveCategory.DATA_PIPELINE,
            pattern=r"\b(ingest|transform|etl|pipeline|migrate|sync)\b",
            description="Authorize data ingestion, transformation, and migration pipelines.",
            max_subtasks=15,
        ),
        AllowlistRule(
            rule_id="rule-documentation",
            category=ObjectiveCategory.DOCUMENTATION,
            pattern=r"\b(document|doc|readme|specification|guide|runbook)\b",
            description="Authorize technical documentation and runbook authoring.",
            max_subtasks=12,
        ),
        AllowlistRule(
            rule_id="rule-code-implementation",
            category=ObjectiveCategory.CODE_IMPLEMENTATION,
            pattern=r"\b(implement|build|create|refactor|develop)\b",
            description="Authorize software module implementation and refactoring.",
            max_subtasks=20,
        ),
    ]


class TaskDecomposerBridge:
    """Decomposes allowlisted objectives into dependency-ordered verifiable subtasks."""

    _DISALLOWED_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

    def __init__(
        self,
        allowlist_rules: Optional[Sequence[AllowlistRule]] = None,
        strict_mode: bool = True,
    ) -> None:
        self._rules: list[AllowlistRule] = (
            list(allowlist_rules) if allowlist_rules is not None else default_allowlist_rules()
        )
        self._strict_mode = strict_mode

    def register_rule(self, rule: AllowlistRule) -> None:
        """Register or replace an allowlist rule by rule_id."""
        self._rules = [existing for existing in self._rules if existing.rule_id != rule.rule_id]
        self._rules.append(rule)

    def list_rules(self) -> list[AllowlistRule]:
        """Return a copy of configured allowlist rules."""
        return list(self._rules)

    def is_objective_allowlisted(self, objective: str) -> Optional[AllowlistRule]:
        """Return the first matching enabled AllowlistRule, or None if not allowlisted."""
        if not isinstance(objective, str):
            return None
        normalized = objective.strip()
        if not normalized:
            return None
        if self._strict_mode and self._DISALLOWED_CONTROL_RE.search(normalized):
            return None
        for rule in self._rules:
            if not rule.enabled:
                continue
            if re.search(rule.pattern, normalized, re.IGNORECASE):
                return rule
        return None

    def decompose(
        self,
        objective: str,
        context: Optional[dict[str, Any]] = None,
    ) -> DecompositionPlan:
        """Decompose an allowlisted objective into a verified DecompositionPlan."""
        if not isinstance(objective, str) or not objective.strip():
            raise DisallowedObjectiveError("Objective must be a non-empty string.")
        normalized_objective = " ".join(objective.strip().split())
        if self._strict_mode and self._DISALLOWED_CONTROL_RE.search(normalized_objective):
            raise DisallowedObjectiveError("Objective contains disallowed control characters.")

        matched_rule = self.is_objective_allowlisted(normalized_objective)
        if matched_rule is None:
            raise DisallowedObjectiveError(
                f"Objective '{normalized_objective}' is not permitted by any active allowlist rule."
            )

        raw_subtasks = self._build_subtasks(
            objective=normalized_objective,
            category=matched_rule.category,
            context=context or {},
            max_subtasks=matched_rule.max_subtasks,
        )
        ordered_subtasks = self.topological_sort(raw_subtasks)
        checksum = _compute_checksum(
            objective=normalized_objective,
            category=matched_rule.category,
            matched_rule_id=matched_rule.rule_id,
            subtasks=ordered_subtasks,
        )
        plan_id = f"plan-{checksum[:12]}"
        created_at = datetime.now(timezone.utc).isoformat()
        return DecompositionPlan(
            plan_id=plan_id,
            objective=normalized_objective,
            category=matched_rule.category,
            matched_rule_id=matched_rule.rule_id,
            subtasks=ordered_subtasks,
            created_at=created_at,
            checksum=checksum,
        )

    @staticmethod
    def topological_sort(subtasks: Sequence[Subtask]) -> list[Subtask]:
        """Order subtasks by dependencies using Kahn's algorithm."""
        by_id: dict[str, Subtask] = {}
        order_index: dict[str, int] = {}
        for idx, task in enumerate(subtasks):
            if task.subtask_id in by_id:
                raise DecompositionError(f"Duplicate subtask_id: '{task.subtask_id}'")
            by_id[task.subtask_id] = task
            order_index[task.subtask_id] = idx

        in_degree: dict[str, int] = {task.subtask_id: 0 for task in subtasks}
        dependents: dict[str, list[str]] = defaultdict(list)

        for task in subtasks:
            seen_deps: set[str] = set()
            for dep_id in task.dependencies:
                if dep_id not in by_id:
                    raise UnknownSubtaskError(
                        f"Subtask '{task.subtask_id}' depends on unknown subtask '{dep_id}'"
                    )
                if dep_id == task.subtask_id:
                    raise CyclicDependencyError(
                        f"Self-dependency detected on subtask '{task.subtask_id}'"
                    )
                if dep_id not in seen_deps:
                    seen_deps.add(dep_id)
                    in_degree[task.subtask_id] += 1
                    dependents[dep_id].append(task.subtask_id)

        ready = [tid for tid, deg in in_degree.items() if deg == 0]
        ready.sort(key=lambda tid: order_index[tid])
        queue: deque[str] = deque(ready)
        sorted_tasks: list[Subtask] = []

        while queue:
            current_id = queue.popleft()
            sorted_tasks.append(by_id[current_id])
            newly_ready: list[str] = []
            for dep_tid in dependents[current_id]:
                in_degree[dep_tid] -= 1
                if in_degree[dep_tid] == 0:
                    newly_ready.append(dep_tid)
            if newly_ready:
                newly_ready.sort(key=lambda tid: order_index[tid])
                queue.extend(newly_ready)

        if len(sorted_tasks) != len(subtasks):
            remaining = [tid for tid, deg in in_degree.items() if deg > 0]
            raise CyclicDependencyError(
                f"Cyclic dependency detected involving subtasks: {', '.join(remaining)}"
            )

        return sorted_tasks

    def bridge_to_execution_batches(self, plan: DecompositionPlan) -> list[list[Subtask]]:
        """Group plan subtasks into parallelizable dependency waves."""
        ordered = self.topological_sort(plan.subtasks)
        if not ordered:
            return []
        level_by_id: dict[str, int] = {}
        for task in ordered:
            if not task.dependencies:
                level_by_id[task.subtask_id] = 0
            else:
                level_by_id[task.subtask_id] = 1 + max(
                    level_by_id[dep_id] for dep_id in task.dependencies
                )
        max_level = max(level_by_id.values())
        batches: list[list[Subtask]] = [[] for _ in range(max_level + 1)]
        for task in ordered:
            batches[level_by_id[task.subtask_id]].append(task)
        return batches

    def verify_plan_integrity(self, plan: DecompositionPlan) -> bool:
        """Verify DAG acyclicity, verification specs, and plan checksum."""
        if not plan.subtasks:
            return False
        for task in plan.subtasks:
            if not task.verification.criterion.strip():
                return False
            if not task.verification.expected_outcome.strip():
                return False
        try:
            self.topological_sort(plan.subtasks)
        except DecompositionError:
            return False
        expected_checksum = _compute_checksum(
            objective=plan.objective,
            category=plan.category,
            matched_rule_id=plan.matched_rule_id,
            subtasks=plan.subtasks,
        )
        return plan.checksum == expected_checksum

    def _build_subtasks(
        self,
        objective: str,
        category: ObjectiveCategory,
        context: dict[str, Any],
        max_subtasks: int,
    ) -> list[Subtask]:
        templates = self._category_templates(objective, category)
        targets = context.get("targets")
        if isinstance(targets, list) and targets:
            cleaned_targets = [str(t).strip() for t in targets if str(t).strip()]
        else:
            cleaned_targets = []

        if not cleaned_targets:
            return templates[:max_subtasks]

        # Expand the middle execution phase across explicit context targets
        head = templates[0]
        middle = templates[1:-1]
        tail = templates[-1]
        expanded: list[Subtask] = [head]
        target_ids: list[str] = []
        for idx, target_name in enumerate(cleaned_targets, start=1):
            base = middle[0] if middle else head
            tid = f"{category.value}-target-{idx}"
            target_ids.append(tid)
            expanded.append(
                Subtask(
                    subtask_id=tid,
                    title=f"{base.title}: {target_name}",
                    description=f"{base.description} Target scope: {target_name}.",
                    phase=base.phase,
                    dependencies=(head.subtask_id,),
                    verification=VerificationSpec(
                        criterion=f"{base.verification.criterion} ({target_name})",
                        verification_type=base.verification.verification_type,
                        expected_outcome=base.verification.expected_outcome,
                        required=base.verification.required,
                    ),
                    estimated_effort_minutes=base.estimated_effort_minutes,
                    metadata={"target": target_name},
                )
            )

        final_task = Subtask(
            subtask_id=tail.subtask_id,
            title=tail.title,
            description=tail.description,
            phase=tail.phase,
            dependencies=tuple(target_ids),
            verification=tail.verification,
            estimated_effort_minutes=tail.estimated_effort_minutes,
            metadata=dict(tail.metadata),
        )
        expanded.append(final_task)
        if len(expanded) > max_subtasks:
            raise DecompositionError(
                f"Expanded subtask count ({len(expanded)}) exceeds max_subtasks ({max_subtasks})."
            )
        return expanded

    @staticmethod
    def _category_templates(objective: str, category: ObjectiveCategory) -> list[Subtask]:
        if category == ObjectiveCategory.CODE_IMPLEMENTATION:
            return [
                Subtask(
                    subtask_id="impl-01-spec",
                    title="Define interface and data contracts",
                    description=f"Establish contracts and types for: {objective}",
                    phase="design",
                    dependencies=(),
                    verification=VerificationSpec(
                        criterion="Type annotations and interface signatures are complete",
                        verification_type="schema_check",
                        expected_outcome="Zero missing type contracts",
                    ),
                    estimated_effort_minutes=15,
                ),
                Subtask(
                    subtask_id="impl-02-core",
                    title="Implement core logic",
                    description=f"Build primary module behavior for: {objective}",
                    phase="implementation",
                    dependencies=("impl-01-spec",),
                    verification=VerificationSpec(
                        criterion="Core module imports and executes primary paths",
                        verification_type="assertion",
                        expected_outcome="Primary execution path succeeds",
                    ),
                    estimated_effort_minutes=30,
                ),
                Subtask(
                    subtask_id="impl-03-errors",
                    title="Implement boundary and error handling",
                    description=f"Add input validation and structured exceptions for: {objective}",
                    phase="hardening",
                    dependencies=("impl-02-core",),
                    verification=VerificationSpec(
                        criterion="Invalid inputs raise deterministic exceptions",
                        verification_type="assertion",
                        expected_outcome="All negative boundary cases handled",
                    ),
                    estimated_effort_minutes=20,
                ),
                Subtask(
                    subtask_id="impl-04-verify",
                    title="Run automated verification suite",
                    description=f"Execute unit tests and validate acceptance criteria for: {objective}",
                    phase="verification",
                    dependencies=("impl-03-errors",),
                    verification=VerificationSpec(
                        criterion="pytest suite completes with exit code 0",
                        verification_type="exit_code",
                        expected_outcome="exit_code == 0",
                    ),
                    estimated_effort_minutes=15,
                ),
            ]
        if category == ObjectiveCategory.TEST_VERIFICATION:
            return [
                Subtask(
                    subtask_id="test-01-matrix",
                    title="Enumerate test matrix and edge cases",
                    description=f"Identify positive and negative scenarios for: {objective}",
                    phase="planning",
                    dependencies=(),
                    verification=VerificationSpec(
                        criterion="Test matrix covers happy path and edge cases",
                        verification_type="schema_check",
                        expected_outcome="All target cases listed",
                    ),
                    estimated_effort_minutes=15,
                ),
                Subtask(
                    subtask_id="test-02-suite",
                    title="Author deterministic test suite",
                    description=f"Write isolated pytest assertions for: {objective}",
                    phase="implementation",
                    dependencies=("test-01-matrix",),
                    verification=VerificationSpec(
                        criterion="Test suite parses and collects without errors",
                        verification_type="exit_code",
                        expected_outcome="pytest --collect-only succeeds",
                    ),
                    estimated_effort_minutes=25,
                ),
                Subtask(
                    subtask_id="test-03-run",
                    title="Execute and verify test results",
                    description=f"Run full test suite for: {objective}",
                    phase="verification",
                    dependencies=("test-02-suite",),
                    verification=VerificationSpec(
                        criterion="All test assertions pass",
                        verification_type="exit_code",
                        expected_outcome="exit_code == 0",
                    ),
                    estimated_effort_minutes=10,
                ),
            ]
        if category == ObjectiveCategory.DATA_PIPELINE:
            return [
                Subtask(
                    subtask_id="data-01-schema",
                    title="Validate source and target schemas",
                    description=f"Verify input/output schemas for: {objective}",
                    phase="design",
                    dependencies=(),
                    verification=VerificationSpec(
                        criterion="Schema compatibility validated",
                        verification_type="schema_check",
                        expected_outcome="No breaking schema mismatches",
                    ),
                    estimated_effort_minutes=15,
                ),
                Subtask(
                    subtask_id="data-02-transform",
                    title="Implement idempotent transformation stage",
                    description=f"Build deterministic transformation logic for: {objective}",
                    phase="implementation",
                    dependencies=("data-01-schema",),
                    verification=VerificationSpec(
                        criterion="Repeated runs produce identical output",
                        verification_type="assertion",
                        expected_outcome="Idempotency check passes",
                    ),
                    estimated_effort_minutes=30,
                ),
                Subtask(
                    subtask_id="data-03-reconcile",
                    title="Reconcile record counts and integrity",
                    description=f"Verify output completeness and checksums for: {objective}",
                    phase="verification",
                    dependencies=("data-02-transform",),
                    verification=VerificationSpec(
                        criterion="Input and output record counts reconcile",
                        verification_type="assertion",
                        expected_outcome="Zero unaccounted records",
                    ),
                    estimated_effort_minutes=15,
                ),
            ]
        if category == ObjectiveCategory.DOCUMENTATION:
            return [
                Subtask(
                    subtask_id="doc-01-outline",
                    title="Draft documentation structure",
                    description=f"Outline sections and audience scope for: {objective}",
                    phase="planning",
                    dependencies=(),
                    verification=VerificationSpec(
                        criterion="Outline covers overview, usage, and troubleshooting",
                        verification_type="schema_check",
                        expected_outcome="All required sections present",
                    ),
                    estimated_effort_minutes=10,
                ),
                Subtask(
                    subtask_id="doc-02-author",
                    title="Author technical content and examples",
                    description=f"Write accurate documentation for: {objective}",
                    phase="implementation",
                    dependencies=("doc-01-outline",),
                    verification=VerificationSpec(
                        criterion="Examples match current interfaces",
                        verification_type="assertion",
                        expected_outcome="Zero stale symbol references",
                    ),
                    estimated_effort_minutes=25,
                ),
                Subtask(
                    subtask_id="doc-03-review",
                    title="Verify links and formatting",
                    description=f"Validate markdown and references for: {objective}",
                    phase="verification",
                    dependencies=("doc-02-author",),
                    verification=VerificationSpec(
                        criterion="All references and links resolve cleanly",
                        verification_type="artifact_exists",
                        expected_outcome="Zero broken references",
                    ),
                    estimated_effort_minutes=10,
                ),
            ]
        return [
            Subtask(
                subtask_id="sec-01-scope",
                title="Define threat surface and audit scope",
                description=f"Enumerate assets and trust boundaries for: {objective}",
                phase="planning",
                dependencies=(),
                verification=VerificationSpec(
                    criterion="Threat surface and boundaries documented",
                    verification_type="schema_check",
                    expected_outcome="Scope covers all entry points",
                ),
                estimated_effort_minutes=15,
            ),
            Subtask(
                subtask_id="sec-02-inspect",
                title="Execute security controls inspection",
                description=f"Audit input validation, auth, and secrets handling for: {objective}",
                phase="inspection",
                dependencies=("sec-01-scope",),
                verification=VerificationSpec(
                    criterion="All high-risk controls inspected",
                    verification_type="assertion",
                    expected_outcome="Findings list generated",
                ),
                estimated_effort_minutes=30,
            ),
            Subtask(
                subtask_id="sec-03-remediate",
                title="Verify remediation and regression checks",
                description=f"Confirm mitigations and re-test for: {objective}",
                phase="verification",
                dependencies=("sec-02-inspect",),
                verification=VerificationSpec(
                    criterion="No critical or high findings remain open",
                    verification_type="exit_code",
                    expected_outcome="Zero open critical findings",
                ),
                estimated_effort_minutes=20,
            ),
        ]