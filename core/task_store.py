"""
MILO Core — Local Task Store & State Persistence Engine.

Manages task records, transitions across PENDING, RUNNING, COMPLETED, and FAILED states,
atomic JSON writes, restart recovery, and duplicate execution prevention.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .antigravity import sanitize_text
from .paths import default_storage_manifest

logger = logging.getLogger("milo.task_store")


class TaskState(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


# Valid state machine transitions to prevent regressions and illegal states
VALID_TRANSITIONS: Dict[TaskState, set[TaskState]] = {
    TaskState.PENDING: {TaskState.RUNNING, TaskState.FAILED},
    TaskState.RUNNING: {TaskState.COMPLETED, TaskState.FAILED},
    TaskState.COMPLETED: set(),  # Terminal state: cannot regress
    TaskState.FAILED: set(),     # Terminal state: cannot regress
}


class DuplicateTaskError(Exception):
    """Raised when an attempt is made to create a task with an existing ID."""
    pass


class TaskNotFoundError(Exception):
    """Raised when a task ID cannot be found in the store."""
    pass


class InvalidStateTransitionError(Exception):
    """Raised when an illegal task state transition is attempted."""
    pass


@dataclass
class TaskRecord:
    """Represents a persistent task record."""
    task_id: str
    prompt: str
    state: TaskState
    created_at: str
    conversation_id: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    duration_seconds: Optional[float] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value if isinstance(self.state, TaskState) else str(self.state)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> TaskRecord:
        state_val = data.get("state", "PENDING")
        if isinstance(state_val, str):
            state_enum = TaskState(state_val)
        else:
            state_enum = state_val
        return cls(
            task_id=data["task_id"],
            prompt=data["prompt"],
            state=state_enum,
            created_at=data["created_at"],
            conversation_id=data.get("conversation_id"),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            duration_seconds=data.get("duration_seconds"),
            result=data.get("result"),
            error=data.get("error"),
            metadata=data.get("metadata", {}),
        )


class TaskStore:
    """File-backed persistent store for MILO tasks."""

    def __init__(self, storage_dir: Optional[str] = None):
        self.storage_dir = Path(storage_dir or default_storage_manifest()["tasks"]).resolve()
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    def _task_path(self, task_id: str) -> Path:
        if not task_id or not isinstance(task_id, str):
            raise ValueError("Task ID must be a non-empty string.")
        # Restrict strictly to alphanumeric, dash, and underscore; disallow dots and slashes
        safe_id = "".join(c for c in task_id if c.isalnum() or c in ("-", "_"))
        if not safe_id:
            raise ValueError(f"Invalid task ID '{task_id}': contains no valid alphanumeric characters.")
        resolved = (self.storage_dir / f"{safe_id}.json").resolve()
        if not resolved.is_relative_to(self.storage_dir.resolve()):
            raise ValueError(f"Task ID '{task_id}' resolves outside task store directory.")
        return resolved

    def _atomic_write(self, path: Path, data: Dict[str, Any]) -> None:
        """Write JSON atomically using a temporary file and replace with Windows retry backoff."""
        temp_fd, temp_path = tempfile.mkstemp(dir=self.storage_dir, prefix="milo_tmp_")
        try:
            with open(temp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            for attempt in range(8):
                try:
                    os.replace(temp_path, path)
                    break
                except PermissionError:
                    if attempt == 7:
                        raise
                    time.sleep(0.025 * (attempt + 1))
        except Exception:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise

    def create_task(
        self,
        task_id: str,
        prompt: str,
        conversation_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> TaskRecord:
        """Create a new task in PENDING state. Rejects duplicate task IDs."""
        path = self._task_path(task_id)
        if path.exists():
            existing = self.get_task(task_id)
            raise DuplicateTaskError(
                f"Task '{task_id}' already exists in state '{existing.state.value if existing else 'UNKNOWN'}'."
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        # Sanitize credentials from prompt before persisting to disk to prevent secret leakage
        sanitized_prompt = sanitize_text(prompt)
        record = TaskRecord(
            task_id=task_id,
            prompt=sanitized_prompt,
            state=TaskState.PENDING,
            created_at=now_iso,
            conversation_id=conversation_id,
            metadata=metadata or {},
        )
        self._atomic_write(path, record.to_dict())
        logger.info(f"Created task '{task_id}' in state PENDING.")
        return record

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        """Retrieve a task record by ID, or None if not found."""
        path = self._task_path(task_id)
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return TaskRecord.from_dict(data)
        except Exception as ex:
            logger.error(f"Error reading task record '{task_id}': {ex}")
            return None

    def update_task_state(
        self,
        task_id: str,
        state: TaskState,
        result: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        conversation_id: Optional[str] = None,
    ) -> TaskRecord:
        """Update a task's state, timestamps, and execution output."""
        path = self._task_path(task_id)
        record = self.get_task(task_id)
        if not record:
            raise TaskNotFoundError(f"Task '{task_id}' not found.")

        current_state = record.state
        if current_state in (TaskState.COMPLETED, TaskState.FAILED) and state != current_state:
            is_speculative_recovery = (
                current_state == TaskState.FAILED
                and (
                    record.error == "Task execution interrupted by system restart or crash."
                    or (record.error and "INTERRUPTED" in record.error)
                    or (state == TaskState.COMPLETED and result is not None and (
                        result.get("status") in ("SUCCESS", "PASSED")
                        or result.get("execution_completed") is True
                        or result.get("success") is True
                    ))
                )
            )
            if not is_speculative_recovery:
                raise InvalidStateTransitionError(
                    f"Cannot transition task '{task_id}' from terminal state '{current_state.value}' to '{state.value}'."
                )
        elif state != current_state and state not in VALID_TRANSITIONS.get(current_state, set()):
            raise InvalidStateTransitionError(
                f"Invalid state transition for task '{task_id}': '{current_state.value}' -> '{state.value}'."
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        record.state = state

        if state == TaskState.RUNNING and not record.started_at:
            record.started_at = now_iso
        elif state in (TaskState.COMPLETED, TaskState.FAILED):
            record.completed_at = now_iso

        if result is not None:
            record.result = result
        if error is not None:
            record.error = error
        if duration_seconds is not None:
            record.duration_seconds = duration_seconds
        if conversation_id is not None:
            record.conversation_id = conversation_id

        self._atomic_write(path, record.to_dict())
        logger.info(f"Updated task '{task_id}' to state {state.value}.")
        return record

    def task_exists(self, task_id: str) -> bool:
        """
        Check whether a task exists without loading and parsing its JSON payload.
        Returns True if the task file exists on disk, False otherwise.
        Strictly validates task ID format to prevent path traversals or malformed IDs.
        """
        if not task_id or not isinstance(task_id, str):
            return False
        if not re.match(r"^[a-zA-Z0-9_\-]+$", task_id):
            return False
        try:
            return self._task_path(task_id).exists()
        except ValueError:
            return False

    def list_tasks(
        self,
        state: Optional[Union[TaskState, str, List[Union[TaskState, str]], set[Union[TaskState, str]]]] = None,
        limit: Optional[int] = None,
        reverse: bool = False,
    ) -> List[TaskRecord]:
        """
        List tasks stored in the store with optional state filtering, ordering, and limiting.

        Args:
            state: Optional single TaskState/string or collection of states to filter by.
            limit: Optional maximum number of records to return.
            reverse: If True, sort descending by created_at (most recent first). Default False.
        """
        if limit is not None and limit <= 0:
            return []

        target_states: Optional[set[str]] = None
        if state is not None:
            if isinstance(state, (list, tuple, set)):
                if not state:
                    return []
                target_states = {s.value if isinstance(s, TaskState) else str(s) for s in state}
            elif isinstance(state, TaskState):
                target_states = {state.value}
            else:
                target_states = {str(state)}

        records: List[TaskRecord] = []
        for p in self.storage_dir.glob("*.json"):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)

                # Fast check before full TaskRecord parsing
                file_state = data.get("state")
                if target_states is not None and file_state not in target_states:
                    continue

                records.append(TaskRecord.from_dict(data))
            except Exception as ex:
                logger.warning(f"Skipping invalid task file '{p}': {ex}")

        records.sort(key=lambda t: t.created_at, reverse=reverse)
        if limit is not None:
            return records[:limit]
        return records

    def count_by_state(self) -> Dict[str, int]:
        """
        Return the count of tasks grouped by TaskState.
        Performs lightweight JSON inspection without full TaskRecord construction.
        """
        counts = {s.value: 0 for s in TaskState}
        for p in self.storage_dir.glob("*.json"):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                st = data.get("state")
                if st in counts:
                    counts[st] += 1
            except Exception:
                pass
        return counts

    def recover_interrupted_tasks(
        self,
        skip_awaiting_workers: bool = False,
        min_age_seconds: Optional[float] = None,
    ) -> List[TaskRecord]:
        """
        Identify tasks left in RUNNING state (due to crash or restart)
        and safely transition them to FAILED (optionally preserving active
        async_worker tasks awaiting collection by a resumed supervisor).
        """
        recovered: List[TaskRecord] = []
        for task in self.list_tasks(state=TaskState.RUNNING):
            if skip_awaiting_workers and task.metadata.get("awaiting_worker"):
                continue
            if min_age_seconds is not None and task.started_at:
                try:
                    st_time = datetime.fromisoformat(task.started_at)
                    if (datetime.now(timezone.utc) - st_time).total_seconds() < min_age_seconds:
                        continue
                except Exception:
                    pass
            logger.warning(f"Task '{task.task_id}' was left RUNNING. Recovering to FAILED.")
            updated = self.update_task_state(
                task_id=task.task_id,
                state=TaskState.FAILED,
                error="Task execution interrupted by system restart or crash.",
            )
            recovered.append(updated)
        return recovered

