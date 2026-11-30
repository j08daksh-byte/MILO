"""Unit tests for file_lock_journal module."""

import concurrent.futures
import pytest

from file_lock_journal import FileLockJournal, LockConflict, LockRecord


def test_init_validation():
    journal = FileLockJournal(max_conflicts=50)
    assert journal.get_conflicts() == []
    assert journal.get_active_locks() == {}

    with pytest.raises(ValueError):
        FileLockJournal(max_conflicts=0)
    with pytest.raises(ValueError):
        FileLockJournal(max_conflicts=-5)


def test_acquire_and_release_basic():
    journal = FileLockJournal()
    assert journal.acquire_lock("data/input.csv", "task_1") is True
    assert journal.is_locked("data/input.csv") is True
    assert journal.get_holder("data/input.csv") == "task_1"

    # Re-entrant acquire by same task succeeds without conflict
    assert journal.acquire_lock("data/input.csv", "task_1") is True
    assert len(journal.get_conflicts()) == 0

    # Release by holding task
    assert journal.release_lock("data/input.csv", "task_1") is True
    assert journal.is_locked("data/input.csv") is False
    assert journal.get_holder("data/input.csv") is None


def test_release_non_holder_or_unlocked():
    journal = FileLockJournal()
    # Unlocked release returns False
    assert journal.release_lock("missing.txt", "task_1") is False

    # Locked by task_1, attempted release by task_2 returns False
    journal.acquire_lock("file.txt", "task_1")
    assert journal.release_lock("file.txt", "task_2") is False
    assert journal.is_locked("file.txt") is True


def test_conflict_detection_and_journaling():
    journal = FileLockJournal(max_conflicts=2)
    assert journal.acquire_lock("report.parquet", "task_A") is True

    # Conflict: task_B tries to acquire
    assert journal.acquire_lock("report.parquet", "task_B") is False
    # Conflict: task_C tries to acquire
    assert journal.acquire_lock("report.parquet", "task_C") is False

    conflicts = journal.get_conflicts()
    assert len(conflicts) == 2
    assert conflicts[0].file_path == "report.parquet"
    assert conflicts[0].requesting_task_id == "task_B"
    assert conflicts[0].holding_task_id == "task_A"
    assert conflicts[1].requesting_task_id == "task_C"

    # Bounded overflow: 3rd conflict pushes out the 1st
    assert journal.acquire_lock("report.parquet", "task_D") is False
    conflicts_after = journal.get_conflicts()
    assert len(conflicts_after) == 2
    assert conflicts_after[0].requesting_task_id == "task_C"
    assert conflicts_after[1].requesting_task_id == "task_D"


def test_path_normalization():
    journal = FileLockJournal()
    assert journal.acquire_lock("data\\sub\\file.txt ", "task_1") is True
    # Equivalent normalized path should indicate conflict with task_2
    assert journal.acquire_lock(" data/sub/file.txt", "task_2") is False
    assert journal.release_lock("data/sub/file.txt", "task_1") is True
    assert journal.is_locked("data\\sub\\file.txt") is False


def test_invalid_arguments():
    journal = FileLockJournal()
    with pytest.raises(ValueError):
        journal.acquire_lock("", "task_1")
    with pytest.raises(ValueError):
        journal.acquire_lock("path.txt", "  ")
    with pytest.raises(ValueError):
        journal.release_lock("", "task_1")
    with pytest.raises(ValueError):
        journal.release_lock("path.txt", "")


def test_clear_conflicts_and_active_locks():
    journal = FileLockJournal()
    journal.acquire_lock("a.txt", "task_1")
    journal.acquire_lock("b.txt", "task_2")
    assert journal.get_active_locks() == {"a.txt": "task_1", "b.txt": "task_2"}

    journal.acquire_lock("a.txt", "task_3")  # Conflict
    assert len(journal.get_conflicts()) == 1
    journal.clear_conflicts()
    assert journal.get_conflicts() == []


def test_concurrent_lock_contention():
    journal = FileLockJournal(max_conflicts=1000)
    num_threads = 20
    file_target = "shared_resource.db"

    def try_lock(task_id: str):
        return journal.acquire_lock(file_target, task_id)

    with concurrent.futures.ThreadPoolExecutor(max_workers=num_threads) as executor:
        futures = [executor.submit(try_lock, f"worker_{i}") for i in range(num_threads)]
        results = [f.result() for f in concurrent.futures.as_completed(futures)]

    # Exactly one thread should successfully acquire exclusive lock
    assert results.count(True) == 1
    assert results.count(False) == num_threads - 1
    assert len(journal.get_conflicts()) == num_threads - 1