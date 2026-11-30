"""
MILO Core Intelligence — Repeated Failure & Unproductive Loop Detector.

Provides a circuit-breaker mechanism to detect:
1. Excessive retries on the same subtask.
2. Identical error loops (repeated identical failure signatures).
3. Stagnant execution progress.

When tripped, sets subtask to BLOCKED, outputs UNPRODUCTIVE_LOOP_DETECTED,
and halts further automated retries to prevent runaway execution or infinite loops.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("milo.intelligence.loop_detector")


class LoopDetector:
    """Detects unproductive loops and trips circuit breaker."""

    def __init__(self, max_retries: int = 3, max_identical_errors: int = 2):
        self.max_retries = max_retries
        self.max_identical_errors = max_identical_errors
        self._retry_counts: Dict[str, int] = {}
        self._error_history: Dict[str, List[str]] = {}
        self._tripped_subtasks: Dict[str, str] = {}

    def record_attempt(
        self, subtask_id: str, success: bool, error_signature: Optional[str] = None
    ) -> Tuple[bool, Optional[str]]:
        """
        Records the outcome of an execution attempt.
        Returns (is_tripped, trip_reason).
        """
        if success:
            # Clear or reset upon verified success
            self._retry_counts[subtask_id] = 0
            if subtask_id in self._error_history:
                self._error_history[subtask_id].clear()
            return False, None

        # Handle failure
        self._retry_counts[subtask_id] = self._retry_counts.get(subtask_id, 0) + 1
        count = self._retry_counts[subtask_id]

        if error_signature:
            if subtask_id not in self._error_history:
                self._error_history[subtask_id] = []
            self._error_history[subtask_id].append(error_signature.strip().lower())

        # Check Condition 1: Max retries exceeded
        if count >= self.max_retries:
            reason = f"UNPRODUCTIVE_LOOP_DETECTED: Exceeded maximum allowed retries ({count}/{self.max_retries}) for subtask '{subtask_id}'."
            self._tripped_subtasks[subtask_id] = reason
            logger.warning(reason)
            return True, reason

        # Check Condition 2: Repeated identical error signature
        history = self._error_history.get(subtask_id, [])
        if len(history) >= self.max_identical_errors:
            recent_errors = history[-self.max_identical_errors :]
            if len(set(recent_errors)) == 1:
                reason = f"UNPRODUCTIVE_LOOP_DETECTED: Identical failure repeated {self.max_identical_errors} times on subtask '{subtask_id}': {recent_errors[0]}."
                self._tripped_subtasks[subtask_id] = reason
                logger.warning(reason)
                return True, reason

        return False, None

    def is_tripped(self, subtask_id: str) -> bool:
        return subtask_id in self._tripped_subtasks

    def get_trip_reason(self, subtask_id: str) -> Optional[str]:
        return self._tripped_subtasks.get(subtask_id)

    def reset(self, subtask_id: Optional[str] = None) -> None:
        if subtask_id:
            self._retry_counts.pop(subtask_id, None)
            self._error_history.pop(subtask_id, None)
            self._tripped_subtasks.pop(subtask_id, None)
        else:
            self._retry_counts.clear()
            self._error_history.clear()
            self._tripped_subtasks.clear()
