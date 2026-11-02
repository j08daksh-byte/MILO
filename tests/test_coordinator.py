"""
Unit & Integration Tests for MiloCoordinator.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock
import pytest

WORKSPACE_ROOT = Path(r"E:\MILO").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from core.antigravity import AntigravityAdapter, AntigravityResult
from core.coordinator import MiloCoordinator, SecurityViolationError
from core.task_store import DuplicateTaskError, TaskState, TaskStore


def test_coordinator_executes_successful_task(tmp_path):
    mock_adapter = MagicMock(spec=AntigravityAdapter)
    mock_adapter.execute_prompt.return_value = AntigravityResult(
        status="SUCCESS",
        exit_code=0,
        duration_seconds=2.5,
        conversation_id="conv-auto-001",
        response="Financial analysis complete",
        num_turns=1,
        usage={"total_tokens": 1200},
    )

    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )

    record = coord.execute_task(
        task_id="COORD-TASK-001",
        prompt="Perform valuation check",
    )

    assert record.state == TaskState.COMPLETED
    assert record.conversation_id == "conv-auto-001"
    assert record.duration_seconds == 2.5
    assert record.result["response"] == "Financial analysis complete"
    mock_adapter.execute_prompt.assert_called_once()


def test_coordinator_blocks_forbidden_destructive_commands(tmp_path):
    mock_adapter = MagicMock(spec=AntigravityAdapter)
    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )

    destructive_prompts = [
        "Please run git reset --hard to discard all changes",
        "Clean workspace with git clean -fd",
        "Delete directory with rm -rf data",
        "Run del /s /q on root",
    ]

    for p in destructive_prompts:
        with pytest.raises(SecurityViolationError):
            coord.execute_task(task_id=f"BAD-TASK-{hash(p)}", prompt=p)

    mock_adapter.execute_prompt.assert_not_called()


def test_coordinator_blocks_path_traversal(tmp_path):
    mock_adapter = MagicMock(spec=AntigravityAdapter)
    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )

    with pytest.raises(SecurityViolationError):
        coord.execute_task(
            task_id="TRAVERSAL-01",
            prompt="Inspect windows files",
            target_paths=[r"C:\Windows\System32"],
        )

    with pytest.raises(SecurityViolationError):
        coord.execute_task(
            task_id="TRAVERSAL-02",
            prompt="Escape workspace",
            target_paths=[r"..\other_folder"],
        )


def test_coordinator_resumes_conversation_id(tmp_path):
    mock_adapter = MagicMock(spec=AntigravityAdapter)
    mock_adapter.execute_prompt.return_value = AntigravityResult(
        status="SUCCESS",
        exit_code=0,
        duration_seconds=1.2,
        conversation_id="conv-resumed-002",
        response="Turn 2 reply",
        num_turns=2,
    )

    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )

    record = coord.execute_task(
        task_id="RESUME-TASK-001",
        prompt="Follow up question",
        conversation_id="conv-resumed-002",
    )

    assert record.state == TaskState.COMPLETED
    assert record.conversation_id == "conv-resumed-002"
    # Ensure conversation_id was forwarded to adapter
    call_kwargs = mock_adapter.execute_prompt.call_args[1]
    assert call_kwargs["conversation_id"] == "conv-resumed-002"


def test_coordinator_rejects_duplicate_task_id(tmp_path):
    mock_adapter = MagicMock(spec=AntigravityAdapter)
    mock_adapter.execute_prompt.return_value = AntigravityResult(
        status="SUCCESS",
        exit_code=0,
        duration_seconds=1.0,
        conversation_id="c1",
        response="OK",
    )

    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )

    coord.execute_task(task_id="UNIQUE-ID", prompt="Run once")

    with pytest.raises(DuplicateTaskError):
        coord.execute_task(task_id="UNIQUE-ID", prompt="Run twice")


def test_coordinator_handles_cli_failure_cleanly(tmp_path):
    mock_adapter = MagicMock(spec=AntigravityAdapter)
    mock_adapter.execute_prompt.return_value = AntigravityResult(
        status="FAILED",
        exit_code=1,
        duration_seconds=0.8,
        error="Antigravity CLI failed with exit code 1",
    )

    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )

    record = coord.execute_task(task_id="FAIL-TASK", prompt="Will fail")
    assert record.state == TaskState.FAILED
    assert "CLI failed with exit code 1" in (record.error or "")


def test_coordinator_handles_timeout_cleanly(tmp_path):
    mock_adapter = MagicMock(spec=AntigravityAdapter)
    mock_adapter.execute_prompt.return_value = AntigravityResult(
        status="TIMEOUT",
        exit_code=-2,
        duration_seconds=10.0,
        error="Execution timed out after 10.0 seconds",
    )

    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )

    record = coord.execute_task(task_id="TIMEOUT-TASK", prompt="Will timeout")
    assert record.state == TaskState.FAILED
    assert "timed out after 10.0 seconds" in (record.error or "")


def test_existing_files_integrity(tmp_path):
    """Verify that coordinator initialization and execution touches zero unrelated project files."""
    agents_md = WORKSPACE_ROOT / "AGENTS.md"
    routing_json = WORKSPACE_ROOT / "config" / "model_routing.json"
    landscape_md = WORKSPACE_ROOT / "FOUNDATION_LANDSCAPE.md"

    mtime_agents = agents_md.stat().st_mtime
    mtime_routing = routing_json.stat().st_mtime
    mtime_landscape = landscape_md.stat().st_mtime

    mock_adapter = MagicMock(spec=AntigravityAdapter)
    mock_adapter.execute_prompt.return_value = AntigravityResult(
        status="SUCCESS",
        exit_code=0,
        duration_seconds=0.5,
        response="Safe",
    )

    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
        adapter=mock_adapter,
    )
    coord.execute_task(task_id="SAFE-TASK", prompt="Read harmless file")

    assert agents_md.stat().st_mtime == mtime_agents
    assert routing_json.stat().st_mtime == mtime_routing
    assert landscape_md.stat().st_mtime == mtime_landscape

