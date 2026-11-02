"""
Unit Tests for Local Task Store & State Persistence Engine.
"""

import sys
from pathlib import Path
import pytest

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from core.task_store import TaskStore, TaskState, TaskRecord, DuplicateTaskError, TaskNotFoundError


def test_task_creation_and_persistence(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    task = store.create_task(task_id="TASK-001", prompt="Initial test prompt")

    assert task.task_id == "TASK-001"
    assert task.state == TaskState.PENDING
    assert task.created_at is not None

    # Check file exists on disk
    task_file = tmp_path / "TASK-001.json"
    assert task_file.exists()

    # Retrieve from store
    loaded = store.get_task("TASK-001")
    assert loaded is not None
    assert loaded.task_id == "TASK-001"
    assert loaded.state == TaskState.PENDING


def test_duplicate_task_rejection(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    store.create_task(task_id="TASK-DUP-01", prompt="First creation")

    with pytest.raises(DuplicateTaskError):
        store.create_task(task_id="TASK-DUP-01", prompt="Second creation attempt")


def test_task_state_transitions(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    task = store.create_task(task_id="TASK-STATE-01", prompt="State test")

    # Move to RUNNING
    running = store.update_task_state("TASK-STATE-01", TaskState.RUNNING)
    assert running.state == TaskState.RUNNING
    assert running.started_at is not None
    assert running.completed_at is None

    # Move to COMPLETED
    completed = store.update_task_state(
        "TASK-STATE-01",
        TaskState.COMPLETED,
        result={"summary": "Success"},
        duration_seconds=3.14,
        conversation_id="conv-123",
    )
    assert completed.state == TaskState.COMPLETED
    assert completed.completed_at is not None
    assert completed.duration_seconds == 3.14
    assert completed.conversation_id == "conv-123"


def test_list_tasks_returns_ordered_records(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    store.create_task("T-1", "Prompt 1")
    store.create_task("T-2", "Prompt 2")

    tasks = store.list_tasks()
    assert len(tasks) == 2
    assert [t.task_id for t in tasks] == ["T-1", "T-2"]


def test_restart_recovery_transitions_running_to_failed(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    t1 = store.create_task("T-RUNNING-1", "Hanging task")
    store.update_task_state("T-RUNNING-1", TaskState.RUNNING)

    t2 = store.create_task("T-COMPLETED-1", "Done task")
    store.update_task_state("T-COMPLETED-1", TaskState.RUNNING)
    store.update_task_state("T-COMPLETED-1", TaskState.COMPLETED)

    # Simulate restart by instantiating new store
    new_store = TaskStore(storage_dir=str(tmp_path))
    recovered = new_store.recover_interrupted_tasks()

    assert len(recovered) == 1
    assert recovered[0].task_id == "T-RUNNING-1"
    assert recovered[0].state == TaskState.FAILED
    assert "interrupted by system restart" in (recovered[0].error or "")

    # Ensure completed task was untouched
    assert new_store.get_task("T-COMPLETED-1").state == TaskState.COMPLETED



def test_task_exists_behavior(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    assert not store.task_exists("TASK-NONEXISTENT")

    store.create_task("TASK-EXIST-01", "Testing existence")
    assert store.task_exists("TASK-EXIST-01")
    assert not store.task_exists("..")  # Invalid task ID returns False safely


def test_list_tasks_state_filtering(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    store.create_task("T-PENDING", "Pending task")
    store.create_task("T-RUNNING", "Running task")
    store.update_task_state("T-RUNNING", TaskState.RUNNING)
    store.create_task("T-COMPLETED", "Completed task")
    store.update_task_state("T-COMPLETED", TaskState.RUNNING)
    store.update_task_state("T-COMPLETED", TaskState.COMPLETED)
    store.create_task("T-FAILED", "Failed task")
    store.update_task_state("T-FAILED", TaskState.FAILED)

    # Filter single state Enum
    completed = store.list_tasks(state=TaskState.COMPLETED)
    assert len(completed) == 1
    assert completed[0].task_id == "T-COMPLETED"

    # Filter single state str
    failed = store.list_tasks(state="FAILED")
    assert len(failed) == 1
    assert failed[0].task_id == "T-FAILED"

    # Filter multiple states
    active = store.list_tasks(state=[TaskState.PENDING, TaskState.RUNNING])
    assert len(active) == 2
    assert {t.task_id for t in active} == {"T-PENDING", "T-RUNNING"}


def test_list_tasks_pagination_and_ordering(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    store.create_task("T-A", "First")
    store.create_task("T-B", "Second")
    store.create_task("T-C", "Third")

    # Limit
    limited = store.list_tasks(limit=2)
    assert len(limited) == 2
    assert [t.task_id for t in limited] == ["T-A", "T-B"]

    # Reverse
    reversed_tasks = store.list_tasks(reverse=True)
    assert [t.task_id for t in reversed_tasks] == ["T-C", "T-B", "T-A"]

    # Limit + Reverse
    latest_one = store.list_tasks(reverse=True, limit=1)
    assert len(latest_one) == 1
    assert latest_one[0].task_id == "T-C"


def test_count_by_state(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    store.create_task("T-1", "1")
    store.create_task("T-2", "2")
    store.update_task_state("T-2", TaskState.RUNNING)
    store.create_task("T-3", "3")
    store.update_task_state("T-3", TaskState.FAILED)

    counts = store.count_by_state()
    assert counts["PENDING"] == 1
    assert counts["RUNNING"] == 1
    assert counts["COMPLETED"] == 0
    assert counts["FAILED"] == 1


def test_list_tasks_edge_cases(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    store.create_task("T-1", "Prompt 1")
    store.create_task("T-2", "Prompt 2")

    # Empty limit (limit=0) returns empty list
    assert store.list_tasks(limit=0) == []

    # Negative limit (limit=-1, limit=-10) returns empty list
    assert store.list_tasks(limit=-1) == []
    assert store.list_tasks(limit=-10) == []

    # Empty collection of states returns empty list
    assert store.list_tasks(state=[]) == []
    assert store.list_tasks(state=set()) == []

    # Non-existent/invalid state returns empty list
    assert store.list_tasks(state="NON_EXISTENT_STATE") == []
    assert store.list_tasks(state=["NON_EXISTENT_1", "NON_EXISTENT_2"]) == []


def test_task_exists_security_validation(tmp_path):
    store = TaskStore(storage_dir=str(tmp_path))
    store.create_task("VALID-TASK-001", "Valid task")

    # Valid task exists
    assert store.task_exists("VALID-TASK-001") is True
    assert store.task_exists("VALID-TASK-NONEXISTENT") is False

    # Path traversal attempts must return False
    assert store.task_exists("../../etc/passwd") is False
    assert store.task_exists("..\\..\\Windows\\system32") is False
    assert store.task_exists("..") is False
    assert store.task_exists(".") is False

    # Illegal character attempts (spaces, dots, punctuation) must return False
    assert store.task_exists("VALID-TASK-001.json") is False
    assert store.task_exists("VALID TASK 001") is False
    assert store.task_exists("VALID;rm -rf") is False

    # Non-string or empty inputs must return False safely
    assert store.task_exists("") is False
    assert store.task_exists(None) is False
