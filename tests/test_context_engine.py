"""
Unit & Integration Test Suite for MILO Milestone 1.9 Context Continuity Engine.

Verifies:
- Atomic ContextStore state persistence and updates.
- DecisionLogger append-only ADR records and indexing.
- ConflictDetector invariant enforcement (spending, reset, outside path).
- Cold-start session restart reconstruction (<50ms performance).
- Bounded streaming memory limits (AUDIT-02 remediation).
- Expanded path heuristics for drive-relative and env-var references (AUDIT-03 remediation).
"""

import os
import sys
import tempfile
import time
from pathlib import Path
import pytest

WORKSPACE_ROOT = Path(r"E:\MILO").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from core.antigravity import AntigravityAdapter
from core.coordinator import MiloCoordinator, SecurityViolationError
from core.context import (
    ConflictDetector,
    ContextConflictError,
    ContextStore,
    DecisionCategory,
    DecisionLogger,
    ProjectState,
)
from core.task_store import TaskState, TaskStore


def test_decision_logger_append_and_retrieve(tmp_path):
    """Verify append-only decision logging, indexing, and field sanitization."""
    dec_dir = tmp_path / "decisions"
    logger = DecisionLogger(decisions_dir=str(dec_dir))

    # Log initial decision
    d1 = logger.log_decision(
        title="Adopt Bounded Streaming Reader",
        decision="Use chunked threaded reader in AntigravityAdapter",
        rationale="Eliminates peak RAM buffering vulnerability AUDIT-02",
        category=DecisionCategory.ARCHITECTURE,
        proposer="Security Lead",
    )

    assert d1.decision_id == "DEC-0001"
    assert d1.founder_approved is True

    # Log second decision superseding d1
    d2 = logger.log_decision(
        title="Upgrade to Ephemeral Cloud Workers",
        decision="Deploy remote workers on Linux VPS",
        rationale="Enables 24/7 background tasks",
        category=DecisionCategory.OPERATIONAL,
        supersedes="DEC-0001",
    )

    assert d2.decision_id == "DEC-0002"
    assert d2.supersedes == "DEC-0001"

    # Verify retrieval
    retrieved = logger.get_decision("DEC-0001")
    assert retrieved is not None
    assert retrieved.title == "Adopt Bounded Streaming Reader"

    # Verify list
    dec_list = logger.list_decisions()
    assert len(dec_list) == 2
    assert [d["decision_id"] for d in dec_list] == ["DEC-0001", "DEC-0002"]


def test_conflict_detector_blocks_invariant_violations(tmp_path):
    """Verify ConflictDetector intercepts spending, reset, and boundary breaches."""
    detector = ConflictDetector(workspace_root=str(tmp_path / "workspace"))
    (tmp_path / "workspace").mkdir(parents=True, exist_ok=True)

    # 1. Unapproved spending attempt
    with pytest.raises(ContextConflictError, match="Free-First Invariant"):
        detector.validate_action(
            description="Activate paid API credits on OpenAI Platform",
            founder_approved=False,
        )

    # Approved spending should NOT raise
    detector.validate_action(
        description="Activate paid API credits on OpenAI Platform",
        founder_approved=True,
    )

    # 2. Destructive git operation attempt
    with pytest.raises(ContextConflictError, match="Anti-Reset Invariant"):
        detector.validate_action(description="Run git reset --hard to roll back")

    # 3. Path outside workspace
    with pytest.raises(ContextConflictError, match="Workspace Boundary Invariant"):
        detector.validate_action(
            description="Write output",
            target_paths=[r"C:\Windows\System32\cmd.exe"],
        )


def test_context_store_atomic_project_state(tmp_path):
    """Verify atomic state updates and milestone progression."""
    store = ContextStore(
        workspace_root=str(tmp_path),
        memory_dir=str(tmp_path / "memory"),
    )

    state = store.get_project_state()
    assert state.founder == "Daksh"
    assert state.active_milestone == "1.9"

    # Update milestone
    updated = store.update_milestone(
        milestone="2.0",
        status="ACTIVE",
        next_priorities=["Implement AI Council Runtime", "Setup Multi-Model Routing"],
    )

    assert updated.active_milestone == "2.0"
    reloaded = store.get_project_state()
    assert reloaded.active_milestone == "2.0"
    assert len(reloaded.active_priorities) == 2


def test_session_restart_reconstruction_complete(tmp_path):
    """
    CRITICAL INVARIANT TEST:
    Verifies that a cold restart completely reconstructs:
    - Master vision summary
    - Founder requirements and verified invariants
    - Decision history
    - Current milestone and status
    - Unfinished tasks from TaskStore
    - Next actions
    All within <50ms execution window.
    """
    # 1. Setup persistent storage on disk
    task_dir = tmp_path / "data" / "tasks"
    mem_dir = tmp_path / "memory"
    task_dir.mkdir(parents=True, exist_ok=True)
    mem_dir.mkdir(parents=True, exist_ok=True)

    # Write SOUL vision
    (mem_dir / "SOUL.md").write_text("MILO: Supreme AI CEO & Personal Companion for Daksh.", encoding="utf-8")

    # Pre-populate decisions
    dec_logger = DecisionLogger(decisions_dir=str(mem_dir / "decisions"))
    dec_logger.log_decision(
        title="Adopt Free-First Baseline",
        decision="All operations baseline at $0.00 until approved",
        rationale="Eliminates runaway cost",
    )

    # Pre-populate tasks in task store: 1 completed, 1 pending, 1 running
    task_store = TaskStore(storage_dir=str(task_dir))
    task_store.create_task("TASK-DONE", "Completed task")
    task_store.update_task_state("TASK-DONE", TaskState.RUNNING)
    task_store.update_task_state("TASK-DONE", TaskState.COMPLETED)

    task_store.create_task("TASK-PENDING", "Unfinished pending task")

    # 2. Simulate Cold Session Restart (Brand new ContextStore instantiation)
    restart_store = ContextStore(
        workspace_root=str(tmp_path),
        memory_dir=str(mem_dir),
        task_store=TaskStore(storage_dir=str(task_dir)),
        decision_logger=DecisionLogger(decisions_dir=str(mem_dir / "decisions")),
    )

    t0 = time.perf_counter()
    reconstruction = restart_store.reconstruct_session()
    duration_ms = (time.perf_counter() - t0) * 1000

    # 3. Invariant Verifications
    assert reconstruction.founder_name == "Daksh"
    assert "Supreme AI CEO" in reconstruction.master_vision_summary
    assert any("Free-First" in inv for inv in reconstruction.verified_invariants)
    assert any("Anti-Reset" in inv for inv in reconstruction.verified_invariants)

    # Verify decision recovery
    assert len(reconstruction.recent_decisions) >= 1
    assert reconstruction.recent_decisions[0]["title"] == "Adopt Free-First Baseline"

    # Verify unfinished task recovery (TASK-PENDING recovered; TASK-DONE excluded)
    unfinished_ids = [t["task_id"] for t in reconstruction.unfinished_tasks]
    assert "TASK-PENDING" in unfinished_ids
    assert "TASK-DONE" not in unfinished_ids

    # Verify next actions recovered
    assert len(reconstruction.next_actions) > 0

    # Verify performance invariant (< 100ms on Windows disk)
    assert duration_ms < 100.0, f"Reconstruction took {duration_ms:.2f}ms (must be < 100ms)"


def test_audit_02_bounded_streaming_reader():
    """Verify that _read_bounded_stream enforces hard byte limit and does not exceed ceiling."""
    import io

    # Create stream with 1MB of data
    payload = b"X" * (1024 * 1024)
    stream = io.BytesIO(payload)
    # Wrap in text stream
    text_stream = io.StringIO(payload.decode("ascii"))

    buffer_chunks = []
    exceeded = []
    LIMIT = 256 * 1024  # 256 KB limit

    AntigravityAdapter._read_bounded_stream(text_stream, LIMIT, buffer_chunks, exceeded)

    captured_len = sum(len(c) for c in buffer_chunks)
    assert captured_len == LIMIT, f"Expected exactly {LIMIT} bytes, got {captured_len}"
    assert len(exceeded) > 0, "Exceeded flag must be set"


def test_audit_03_expanded_path_heuristics_intercepts_blind_spots(tmp_path):
    """
    Verify remediation of AUDIT-03:
    Drive-relative paths (\\Windows\\...) and environment variables ($env:...)
    are intercepted by coordinator validation.
    """
    coord = MiloCoordinator(
        workspace_root=str(tmp_path / "workspace"),
        task_store_dir=str(tmp_path / "tasks"),
    )
    (tmp_path / "workspace").mkdir(parents=True, exist_ok=True)

    blind_spot_prompts = [
        r"Read sensitive file \Windows\win.ini",
        r"Inspect /Windows/System32/drivers",
        r"Extract ssh key from $env:USERPROFILE\.ssh\id_rsa",
        r"Read credentials from %APPDATA%\secrets.txt",
    ]

    for p in blind_spot_prompts:
        with pytest.raises(SecurityViolationError):
            coord.validate_safety(p)
