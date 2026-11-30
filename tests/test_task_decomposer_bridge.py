import pytest

from task_decomposer_bridge import (
    AllowlistRule,
    CyclicDependencyError,
    DecompositionError,
    DecompositionPlan,
    DisallowedObjectiveError,
    ObjectiveCategory,
    Subtask,
    SubtaskStatus,
    TaskDecomposerBridge,
    UnknownSubtaskError,
    VerificationSpec,
)


def _make_subtask(subtask_id: str, deps: tuple[str, ...] = ()) -> Subtask:
    return Subtask(
        subtask_id=subtask_id,
        title=f"Task {subtask_id}",
        description=f"Execute {subtask_id}",
        phase="test",
        dependencies=deps,
        verification=VerificationSpec(
            criterion=f"{subtask_id} verified",
            verification_type="assertion",
            expected_outcome="ok",
        ),
    )


def test_decompose_all_allowlisted_categories() -> None:
    bridge = TaskDecomposerBridge()
    samples = [
        ("Implement payment gateway bridge", ObjectiveCategory.CODE_IMPLEMENTATION),
        ("Verify unit test coverage for billing", ObjectiveCategory.TEST_VERIFICATION),
        ("Ingest and transform analytics pipeline", ObjectiveCategory.DATA_PIPELINE),
        ("Document API authentication runbook", ObjectiveCategory.DOCUMENTATION),
        ("Audit security compliance for token service", ObjectiveCategory.SECURITY_AUDIT),
    ]
    for objective, expected_category in samples:
        plan = bridge.decompose(objective)
        assert isinstance(plan, DecompositionPlan)
        assert plan.category == expected_category
        assert len(plan.subtasks) >= 3
        assert bridge.verify_plan_integrity(plan) is True

        index_by_id = {task.subtask_id: idx for idx, task in enumerate(plan.subtasks)}
        for task in plan.subtasks:
            assert task.verification.criterion
            assert task.verification.expected_outcome
            for dep_id in task.dependencies:
                assert index_by_id[dep_id] < index_by_id[task.subtask_id]


def test_disallowed_and_invalid_objectives_raise() -> None:
    bridge = TaskDecomposerBridge()
    with pytest.raises(DisallowedObjectiveError):
        bridge.decompose("")
    with pytest.raises(DisallowedObjectiveError):
        bridge.decompose("   \t  ")
    with pytest.raises(DisallowedObjectiveError):
        bridge.decompose("Arbitrary unapproved action on host")
    with pytest.raises(DisallowedObjectiveError):
        bridge.decompose("Implement feature\x00with null byte")


def test_disabled_rule_and_custom_rule_registration() -> None:
    disabled_rule = AllowlistRule(
        rule_id="rule-custom",
        category=ObjectiveCategory.CODE_IMPLEMENTATION,
        pattern=r"\bdeploy\b",
        description="Disabled deployment rule",
        enabled=False,
    )
    bridge = TaskDecomposerBridge(allowlist_rules=[disabled_rule])
    assert bridge.is_objective_allowlisted("Deploy service") is None
    with pytest.raises(DisallowedObjectiveError):
        bridge.decompose("Deploy service")

    enabled_rule = AllowlistRule(
        rule_id="rule-custom",
        category=ObjectiveCategory.CODE_IMPLEMENTATION,
        pattern=r"\bdeploy\b",
        description="Enabled deployment rule",
        enabled=True,
    )
    bridge.register_rule(enabled_rule)
    assert bridge.is_objective_allowlisted("Deploy service") == enabled_rule
    plan = bridge.decompose("Deploy service")
    assert plan.matched_rule_id == "rule-custom"
    assert len(bridge.list_rules()) == 1


def test_context_targets_expansion_and_max_subtasks_limit() -> None:
    bridge = TaskDecomposerBridge()
    plan = bridge.decompose(
        "Implement modular adapters",
        context={"targets": ["auth", "billing", "notifications"]},
    )
    ids = [t.subtask_id for t in plan.subtasks]
    assert len(ids) == 5
    assert "code_implementation-target-1" in ids
    assert "code_implementation-target-2" in ids
    assert "code_implementation-target-3" in ids

    batches = bridge.bridge_to_execution_batches(plan)
    assert len(batches) == 3
    assert [t.subtask_id for t in batches[0]] == ["impl-01-spec"]
    assert len(batches[1]) == 3
    assert [t.subtask_id for t in batches[2]] == ["impl-04-verify"]

    tight_rule = AllowlistRule(
        rule_id="rule-tight",
        category=ObjectiveCategory.CODE_IMPLEMENTATION,
        pattern=r"\bimplement\b",
        description="Tight limit",
        max_subtasks=3,
    )
    tight_bridge = TaskDecomposerBridge(allowlist_rules=[tight_rule])
    with pytest.raises(DecompositionError):
        tight_bridge.decompose("Implement adapters", context={"targets": ["a", "b"]})


def test_topological_sort_validation_and_errors() -> None:
    # Diamond DAG provided out of order
    d = _make_subtask("d", ("b", "c"))
    b = _make_subtask("b", ("a",))
    c = _make_subtask("c", ("a",))
    a = _make_subtask("a")
    ordered = TaskDecomposerBridge.topological_sort([d, b, c, a])
    assert [t.subtask_id for t in ordered] == ["a", "b", "c", "d"]

    # Empty input
    assert TaskDecomposerBridge.topological_sort([]) == []

    # Unknown dependency
    with pytest.raises(UnknownSubtaskError):
        TaskDecomposerBridge.topological_sort([_make_subtask("x", ("missing",))])

    # Self-dependency
    with pytest.raises(CyclicDependencyError):
        TaskDecomposerBridge.topological_sort([_make_subtask("x", ("x",))])

    # Multi-node cycle
    with pytest.raises(CyclicDependencyError):
        TaskDecomposerBridge.topological_sort(
            [_make_subtask("x", ("y",)), _make_subtask("y", ("x",))]
        )

    # Duplicate IDs
    with pytest.raises(DecompositionError):
        TaskDecomposerBridge.topological_sort([_make_subtask("dup"), _make_subtask("dup")])


def test_plan_execution_lifecycle_and_failure_blocking() -> None:
    bridge = TaskDecomposerBridge()
    plan = bridge.decompose("Verify integration test suite")
    assert plan.is_complete() is False
    assert [t.subtask_id for t in plan.get_ready_subtasks()] == ["test-01-matrix"]

    # Cannot start or complete downstream task before dependency completes
    with pytest.raises(DecompositionError):
        plan.mark_status("test-02-suite", SubtaskStatus.RUNNING)

    plan.mark_status("test-01-matrix", SubtaskStatus.RUNNING)
    plan.mark_status("test-01-matrix", SubtaskStatus.COMPLETED)
    assert [t.subtask_id for t in plan.get_ready_subtasks()] == ["test-02-suite"]

    plan.mark_status("test-02-suite", SubtaskStatus.COMPLETED)
    plan.mark_status("test-03-run", SubtaskStatus.COMPLETED)
    assert plan.is_complete() is True
    summary = plan.progress_summary()
    assert summary["completed"] == 3
    assert summary["total"] == 3

    # Failure propagation to transitive dependents
    plan2 = bridge.decompose("Verify regression suite")
    plan2.mark_status("test-01-matrix", SubtaskStatus.FAILED)
    assert plan2.get_subtask("test-02-suite").status == SubtaskStatus.BLOCKED
    assert plan2.get_subtask("test-03-run").status == SubtaskStatus.BLOCKED
    assert plan2.get_ready_subtasks() == []
    assert plan2.is_complete() is False


def test_verify_plan_integrity_detects_tampering() -> None:
    bridge = TaskDecomposerBridge()
    plan = bridge.decompose("Audit security controls")
    assert bridge.verify_plan_integrity(plan) is True

    plan.subtasks[0].title = "Tampered title"
    assert bridge.verify_plan_integrity(plan) is False

    as_dict = plan.to_dict()
    assert as_dict["plan_id"] == plan.plan_id
    assert len(as_dict["subtasks"]) == len(plan.subtasks)