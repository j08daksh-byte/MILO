"""Bounded Conflict Detector & File Lock Journal for Multi-Objective Pipelines.

Domain: pipeline_concurrency
Module: file_lock_journal
"""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
from typing import Dict, List, Optional, Set


@dataclass(frozen=True)
class LockConflict:
    """Represents a detected lock contention/conflict event."""
    file_path: str
    requesting_task_id: str
    holding_task_id: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class LockRecord:
    """Represents an active lock record."""
    file_path: str
    task_id: str
    acquired_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class FileLockJournal:
    """Thread-safe bounded conflict detector and lock journal for pipeline tasks.

    Tracks active locks on file resources and maintains a bounded journal of
    conflict events occurring when tasks attempt to acquire locked files.
    """

    def __init__(self, max_conflicts: int = 1000) -> None:
        if max_conflicts <= 0:
            raise ValueError("max_conflicts must be positive")
        self._max_conflicts: int = max_conflicts
        self._lock: threading.RLock = threading.RLock()
        # Maps canonical file_path -> LockRecord
        self._active_locks: Dict[str, LockRecord] = {}
        # Bounded queue of conflict records
        self._conflicts: deque[LockConflict] = deque(maxlen=max_conflicts)

    @staticmethod
    def _normalize_path(file_path: str) -> str:
        """Normalizes path strings for consistent identity checking."""
        if not isinstance(file_path, str) or not file_path.strip():
            raise ValueError("file_path must be a non-empty string")
        return file_path.strip().replace("\\", "/")

    @staticmethod
    def _validate_task_id(task_id: str) -> str:
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("task_id must be a non-empty string")
        return task_id.strip()

    def acquire_lock(self, file_path: str, task_id: str) -> bool:
        """Attempts to acquire an exclusive lock on file_path for task_id.

        Returns:
            bool: True if lock was acquired, False if conflict occurred.
        """
        normalized_path = self._normalize_path(file_path)
        valid_task = self._validate_task_id(task_id)

        with self._lock:
            existing_lock = self._active_locks.get(normalized_path)
            if existing_lock is not None:
                if existing_lock.task_id == valid_task:
                    # Re-entrant acquisition by the same task
                    return True
                # Conflict detected: another task holds the lock
                conflict = LockConflict(
                    file_path=normalized_path,
                    requesting_task_id=valid_task,
                    holding_task_id=existing_lock.task_id,
                )
                self._conflicts.append(conflict)
                return False

            # Successfully acquire
            self._active_locks[normalized_path] = LockRecord(
                file_path=normalized_path,
                task_id=valid_task,
            )
            return True

    def release_lock(self, file_path: str, task_id: str) -> bool:
        """Releases lock on file_path if held by task_id.

        Returns:
            bool: True if lock was held by task_id and successfully released,
                  False if file was not locked or locked by a different task.
        """
        normalized_path = self._normalize_path(file_path)
        valid_task = self._validate_task_id(task_id)

        with self._lock:
            existing_lock = self._active_locks.get(normalized_path)
            if existing_lock is None:
                return False
            if existing_lock.task_id != valid_task:
                return False
            del self._active_locks[normalized_path]
            return True

    def get_conflicts(self) -> List[LockConflict]:
        """Returns a snapshot list of recorded lock conflicts within the bounded limit."""
        with self._lock:
            return list(self._conflicts)

    def is_locked(self, file_path: str) -> bool:
        """Checks if a file is currently locked."""
        normalized_path = self._normalize_path(file_path)
        with self._lock:
            return normalized_path in self._active_locks

    def get_holder(self, file_path: str) -> Optional[str]:
        """Returns the task_id holding the lock, or None if unlocked."""
        normalized_path = self._normalize_path(file_path)
        with self._lock:
            record = self._active_locks.get(normalized_path)
            return record.task_id if record else None

    def get_active_locks(self) -> Dict[str, str]:
        """Returns a mapping of active file_path -> task_id."""
        with self._lock:
            return {path: record.task_id for path, record in self._active_locks.items()}

    def clear_conflicts(self) -> None:
        """Clears all tracked conflict records."""
        with self._lock:
            self._conflicts.clear()