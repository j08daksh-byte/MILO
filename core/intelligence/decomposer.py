"""
MILO Core Intelligence — Dependency-Aware Objective Decomposer & Task DAG.

Decomposes complex, multi-step founder objectives into a Directed Acyclic Graph (DAG)
of executable subtasks with explicit dependencies, state tracking, and topological validation.
Prevents unconstrained recursion and ensures strictly deterministic task dependency resolution.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("milo.intelligence.decomposer")


class SubtaskState(str, Enum):
    PENDING = "PENDING"
    READY = "READY"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


@dataclass
class Subtask:
    subtask_id: str
    title: str
    description: str
    capability: str  # e.g. "context_retrieval", "site_builder", "personal_assistant", "verification", "deliverable"
    fidelity: str = "deterministic_code"  # "deterministic_code", "simulated_ai", "mock"
    dependencies: List[str] = field(default_factory=list)
    estimated_cost_usd: float = 0.0
    expected_value_score: float = 0.8
    state: SubtaskState = SubtaskState.PENDING
    output_payload: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    retry_count: int = 0
    assigned_tier: str = "tier_1_default"

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value if isinstance(self.state, SubtaskState) else self.state
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Subtask":
        data_copy = dict(data)
        if "state" in data_copy and isinstance(data_copy["state"], str):
            data_copy["state"] = SubtaskState(data_copy["state"])
        return cls(**data_copy)


class ObjectivePlanDAG:
    """Manages an acyclic graph of subtasks for a single objective."""

    def __init__(self, objective_id: str, raw_objective: str):
        self.objective_id = objective_id
        self.raw_objective = raw_objective
        self.subtasks: Dict[str, Subtask] = {}

    def add_subtask(self, subtask: Subtask) -> None:
        if subtask.subtask_id in self.subtasks:
            raise ValueError(f"Subtask '{subtask.subtask_id}' already exists in plan DAG.")
        self.subtasks[subtask.subtask_id] = subtask

    def validate_dag(self) -> None:
        """Validates that all referenced dependencies exist and that no cycle exists."""
        # 1. Dependency existence check
        for st_id, st in self.subtasks.items():
            for dep_id in st.dependencies:
                if dep_id not in self.subtasks:
                    raise ValueError(f"Subtask '{st_id}' references unknown dependency '{dep_id}'")

        # 2. Cycle detection via Kahn's algorithm
        in_degree: Dict[str, int] = {st_id: 0 for st_id in self.subtasks}
        for st in self.subtasks.values():
            for dep_id in st.dependencies:
                in_degree[st.subtask_id] += 1  # st depends on dep_id

        # Queue nodes with in-degree 0 (no prerequisites)
        queue = [st_id for st_id, deg in in_degree.items() if deg == 0]
        visited_count = 0

        # Build adjacency: dep_id -> list of subtasks waiting on it
        adj: Dict[str, List[str]] = {st_id: [] for st_id in self.subtasks}
        for st_id, st in self.subtasks.items():
            for dep_id in st.dependencies:
                adj[dep_id].append(st_id)

        while queue:
            curr = queue.pop(0)
            visited_count += 1
            for dependent_id in adj.get(curr, []):
                in_degree[dependent_id] -= 1
                if in_degree[dependent_id] == 0:
                    queue.append(dependent_id)

        if visited_count != len(self.subtasks):
            raise ValueError("Circular dependency detected in subtask DAG plan.")

    def get_topological_order(self) -> List[str]:
        """Returns subtask IDs in topological dependency execution order."""
        self.validate_dag()
        in_degree: Dict[str, int] = {st_id: len(st.dependencies) for st_id, st in self.subtasks.items()}
        queue = [st_id for st_id, deg in in_degree.items() if deg == 0]
        order: List[str] = []

        adj: Dict[str, List[str]] = {st_id: [] for st_id in self.subtasks}
        for st_id, st in self.subtasks.items():
            for dep_id in st.dependencies:
                adj[dep_id].append(st_id)

        while queue:
            curr = queue.pop(0)
            order.append(curr)
            for dependent_id in adj.get(curr, []):
                in_degree[dependent_id] -= 1
                if in_degree[dependent_id] == 0:
                    queue.append(dependent_id)

        return order

    def update_ready_states(self) -> List[Subtask]:
        """Updates states of PENDING subtasks whose prerequisites are COMPLETED to READY."""
        newly_ready: List[Subtask] = []
        for st in self.subtasks.values():
            if st.state == SubtaskState.PENDING:
                all_deps_completed = all(
                    self.subtasks[dep_id].state == SubtaskState.COMPLETED
                    for dep_id in st.dependencies
                )
                if all_deps_completed:
                    st.state = SubtaskState.READY
                    newly_ready.append(st)
        return newly_ready

    def get_ready_subtasks(self) -> List[Subtask]:
        """Returns all subtasks currently in READY state."""
        self.update_ready_states()
        return [st for st in self.subtasks.values() if st.state == SubtaskState.READY]

    def get_next_action(self) -> Optional[Subtask]:
        """
        Selects the next optimal subtask to execute based on:
        1. Readiness (all dependencies COMPLETED)
        2. Expected value score (descending)
        3. Cost (ascending)
        """
        ready_tasks = self.get_ready_subtasks()
        if not ready_tasks:
            return None
        # Sort by expected value descending, cost ascending
        ready_tasks.sort(key=lambda x: (-x.expected_value_score, x.estimated_cost_usd))
        return ready_tasks[0]

    def mark_completed(self, subtask_id: str, output_payload: Optional[Dict[str, Any]] = None) -> None:
        if subtask_id not in self.subtasks:
            raise KeyError(f"Unknown subtask '{subtask_id}'")
        st = self.subtasks[subtask_id]
        st.state = SubtaskState.COMPLETED
        st.output_payload = output_payload or {}
        st.error_message = None
        self.update_ready_states()

    def mark_failed(self, subtask_id: str, error_message: str) -> None:
        if subtask_id not in self.subtasks:
            raise KeyError(f"Unknown subtask '{subtask_id}'")
        st = self.subtasks[subtask_id]
        st.state = SubtaskState.FAILED
        st.error_message = error_message
        st.retry_count += 1

    def mark_blocked(self, subtask_id: str, reason: str) -> None:
        if subtask_id not in self.subtasks:
            raise KeyError(f"Unknown subtask '{subtask_id}'")
        st = self.subtasks[subtask_id]
        st.state = SubtaskState.BLOCKED
        st.error_message = reason

    def is_complete(self) -> bool:
        return all(st.state == SubtaskState.COMPLETED for st in self.subtasks.values())

    def has_failures_or_blocks(self) -> bool:
        return any(st.state in (SubtaskState.FAILED, SubtaskState.BLOCKED) for st in self.subtasks.values())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "objective_id": self.objective_id,
            "raw_objective": self.raw_objective,
            "subtasks": {st_id: st.to_dict() for st_id, st in self.subtasks.items()},
            "is_complete": self.is_complete(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ObjectivePlanDAG":
        dag = cls(objective_id=data["objective_id"], raw_objective=data["raw_objective"])
        for st_id, st_data in data.get("subtasks", {}).items():
            dag.subtasks[st_id] = Subtask.from_dict(st_data)
        return dag


class ObjectiveDecomposer:
    """
    Decomposes natural language objectives into executable DAG plans.
    Employs deterministic heuristic decomposition for known operational patterns
    to guarantee zero API cost and strict bounded execution.
    """

    def __init__(self, max_subtasks: int = 8):
        self.max_subtasks = max_subtasks

    def decompose(self, objective_id: str, raw_objective: str) -> ObjectivePlanDAG:
        """Decomposes a raw objective into an ordered DAG of subtasks."""
        dag = ObjectivePlanDAG(objective_id=objective_id, raw_objective=raw_objective)
        obj_lower = raw_objective.lower()

        # Check for multi-capability compound requests:
        is_site_request = any(k in obj_lower for k in ["site", "website", "landing", "page", "portfolio", "nexus"])
        is_assistant_request = any(k in obj_lower for k in ["reminder", "briefing", "schedule", "priority", "task", "decision"])
        
        # Subtask 1: Context & Grounding Retrieval (always first)
        dag.add_subtask(
            Subtask(
                subtask_id="st_1_grounding",
                title="Grounding & Context Retrieval",
                description="Query multi-tier memory for founder invariants, active specs, and relevant context.",
                capability="context_retrieval",
                fidelity="deterministic_code",
                dependencies=[],
                expected_value_score=0.9,
                state=SubtaskState.READY,
            )
        )

        if is_site_request and is_assistant_request:
            # Compound Workflow: Build Site + Schedule Follow-up Reminder + QA Verification + Final Evidence
            dag.add_subtask(
                Subtask(
                    subtask_id="st_2_site_gen",
                    title="Website Deliverable Generation",
                    description="Generate responsive, themed HTML/CSS/JS package matching objective specifications.",
                    capability="site_builder",
                    fidelity="deterministic_code",
                    dependencies=["st_1_grounding"],
                    expected_value_score=0.95,
                )
            )
            dag.add_subtask(
                Subtask(
                    subtask_id="st_3_site_qa",
                    title="Browser QA & Responsive Visual Verification",
                    description="Run headless preview server and capture multi-viewport screenshots for verification.",
                    capability="verification",
                    fidelity="deterministic_code",
                    dependencies=["st_2_site_gen"],
                    expected_value_score=0.95,
                )
            )
            dag.add_subtask(
                Subtask(
                    subtask_id="st_4_schedule_reminder",
                    title="Schedule Reminder & Update Assistant State",
                    description="Register persistent deadline and scheduled reminder in personal assistant store.",
                    capability="personal_assistant",
                    fidelity="deterministic_code",
                    dependencies=["st_1_grounding"],
                    expected_value_score=0.85,
                )
            )
            dag.add_subtask(
                Subtask(
                    subtask_id="st_5_evidence_package",
                    title="Self-Review & Durable Evidence Packaging",
                    description="Conduct evidence-based self-review, check contradictions, and persist campaign deliverable.",
                    capability="deliverable",
                    fidelity="deterministic_code",
                    dependencies=["st_3_site_qa", "st_4_schedule_reminder"],
                    expected_value_score=1.0,
                )
            )
        elif is_site_request:
            dag.add_subtask(
                Subtask(
                    subtask_id="st_2_site_gen",
                    title="Website Deliverable Generation",
                    description="Generate responsive themed web package matching requirements.",
                    capability="site_builder",
                    fidelity="deterministic_code",
                    dependencies=["st_1_grounding"],
                    expected_value_score=0.95,
                )
            )
            dag.add_subtask(
                Subtask(
                    subtask_id="st_3_site_qa",
                    title="Browser QA & Visual Verification",
                    description="Capture multi-viewport screenshots and verify DOM structure.",
                    capability="verification",
                    fidelity="deterministic_code",
                    dependencies=["st_2_site_gen"],
                    expected_value_score=0.95,
                )
            )
            dag.add_subtask(
                Subtask(
                    subtask_id="st_4_evidence_package",
                    title="Self-Review & Deliverable Packaging",
                    description="Perform self-review and persist deliverable report.",
                    capability="deliverable",
                    fidelity="deterministic_code",
                    dependencies=["st_3_site_qa"],
                    expected_value_score=1.0,
                )
            )
        elif is_assistant_request:
            dag.add_subtask(
                Subtask(
                    subtask_id="st_2_assistant_exec",
                    title="Personal Assistant Execution",
                    description="Process objectives, prioritize tasks, or update persistent reminders.",
                    capability="personal_assistant",
                    fidelity="deterministic_code",
                    dependencies=["st_1_grounding"],
                    expected_value_score=0.9,
                )
            )
            dag.add_subtask(
                Subtask(
                    subtask_id="st_3_evidence_package",
                    title="Self-Review & Executive Summary Packaging",
                    description="Format executive briefing and update persistent memory.",
                    capability="deliverable",
                    fidelity="deterministic_code",
                    dependencies=["st_2_assistant_exec"],
                    expected_value_score=1.0,
                )
            )
        else:
            # General Task Decomposition
            dag.add_subtask(
                Subtask(
                    subtask_id="st_2_core_execution",
                    title="Execute Core Objective",
                    description=f"Execute deterministic task for objective: {raw_objective[:100]}",
                    capability="general_task",
                    fidelity="deterministic_code",
                    dependencies=["st_1_grounding"],
                    expected_value_score=0.8,
                )
            )
            dag.add_subtask(
                Subtask(
                    subtask_id="st_3_evidence_package",
                    title="Self-Review & Deliverable Packaging",
                    description="Verify execution results and record evidence.",
                    capability="deliverable",
                    fidelity="deterministic_code",
                    dependencies=["st_2_core_execution"],
                    expected_value_score=1.0,
                )
            )

        dag.validate_dag()
        dag.update_ready_states()
        logger.info(f"Decomposed objective '{objective_id}' into {len(dag.subtasks)} DAG subtasks.")
        return dag
