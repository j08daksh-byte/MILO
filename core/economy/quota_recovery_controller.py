"""Quota Exhaustion Checkpoint & Auto-Resume Controller.

Provides deterministic checkpointing on quota exhaustion, exponential backoff
cooldowns, sliding-window anti-retry-storm rate limiting, and atomic JSON
persistence using only the Python standard library.
"""

from __future__ import annotations

import copy
import json
import os
import random
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple, Union


class QuotaScope(str, Enum):
    """Scope of the exhausted quota."""

    ROLLING_5H = "rolling_5h"
    WEEKLY = "weekly"
    DAILY = "daily"
    RPM = "rpm"
    TPM = "tpm"
    UNKNOWN = "unknown"


class RecoveryStatus(str, Enum):
    """Lifecycle status of a checkpointed task."""

    CHECKPOINTED = "checkpointed"
    COOLING_DOWN = "cooling_down"
    READY_TO_RESUME = "ready_to_resume"
    RESUMED = "resumed"
    EXHAUSTED_MAX_ATTEMPTS = "exhausted_max_attempts"
    CANCELLED = "cancelled"


class CooldownActiveError(RuntimeError):
    """Raised when attempting to resume a task before its cooldown or rate limit clears."""


@dataclass(frozen=True)
class QuotaExhaustionEvent:
    """Describes a quota exhaustion signal from a provider/model."""

    provider: str
    model: str
    scope: QuotaScope = QuotaScope.ROLLING_5H
    reset_at: Optional[float] = None
    retry_after_seconds: Optional[float] = None
    reason: str = ""
    occurred_at: Optional[float] = None


@dataclass
class CooldownPolicy:
    """Configuration for backoff cooldowns and anti-retry-storm protection."""

    base_cooldown_seconds: float = 30.0
    max_cooldown_seconds: float = 3600.0
    backoff_multiplier: float = 2.0
    jitter_ratio: float = 0.0
    min_resume_interval_seconds: float = 5.0
    max_attempts: int = 5
    max_resumes_per_window: int = 3
    rate_limit_window_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.base_cooldown_seconds < 0:
            raise ValueError("base_cooldown_seconds must be >= 0")
        if self.max_cooldown_seconds < self.base_cooldown_seconds:
            raise ValueError("max_cooldown_seconds must be >= base_cooldown_seconds")
        if self.backoff_multiplier < 1.0:
            raise ValueError("backoff_multiplier must be >= 1.0")
        if not (0.0 <= self.jitter_ratio <= 1.0):
            raise ValueError("jitter_ratio must be between 0.0 and 1.0")
        if self.min_resume_interval_seconds < 0:
            raise ValueError("min_resume_interval_seconds must be >= 0")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.max_resumes_per_window < 1:
            raise ValueError("max_resumes_per_window must be >= 1")
        if self.rate_limit_window_seconds <= 0:
            raise ValueError("rate_limit_window_seconds must be > 0")

    def compute_cooldown(
        self,
        attempt_count: int,
        retry_after_seconds: Optional[float] = None,
        reset_at: Optional[float] = None,
        now: Optional[float] = None,
        jitter_fn: Optional[Callable[[], float]] = None,
    ) -> float:
        """Compute cooldown duration in seconds with exponential backoff and hints."""
        exponent = max(0, attempt_count - 1)
        backoff = min(
            self.max_cooldown_seconds,
            self.base_cooldown_seconds * (self.backoff_multiplier ** exponent),
        )
        cooldown = backoff

        if retry_after_seconds is not None and retry_after_seconds > 0:
            cooldown = max(cooldown, retry_after_seconds)

        current_time = time.time() if now is None else now
        if reset_at is not None and reset_at > current_time:
            cooldown = max(cooldown, reset_at - current_time)

        if self.jitter_ratio > 0 and cooldown > 0:
            unit_random = jitter_fn() if jitter_fn is not None else random.uniform(0.0, 1.0)
            unit_random = max(0.0, min(1.0, unit_random))
            cooldown += cooldown * self.jitter_ratio * unit_random

        return max(cooldown, self.min_resume_interval_seconds)


@dataclass
class CheckpointRecord:
    """Persisted state and recovery metadata for an exhausted task."""

    checkpoint_id: str
    task_id: str
    provider: str
    model: str
    scope: QuotaScope
    status: RecoveryStatus
    state_snapshot: Dict[str, Any]
    created_at: float
    updated_at: float
    next_resume_at: float
    cooldown_seconds: float
    attempt_count: int = 1
    max_attempts: int = 5
    last_error: str = ""
    resume_history: List[float] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize checkpoint record to a JSON-compatible dictionary."""
        return {
            "checkpoint_id": self.checkpoint_id,
            "task_id": self.task_id,
            "provider": self.provider,
            "model": self.model,
            "scope": self.scope.value,
            "status": self.status.value,
            "state_snapshot": copy.deepcopy(self.state_snapshot),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "next_resume_at": self.next_resume_at,
            "cooldown_seconds": self.cooldown_seconds,
            "attempt_count": self.attempt_count,
            "max_attempts": self.max_attempts,
            "last_error": self.last_error,
            "resume_history": list(self.resume_history),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CheckpointRecord":
        """Deserialize a checkpoint record from a dictionary."""
        return cls(
            checkpoint_id=str(data["checkpoint_id"]),
            task_id=str(data["task_id"]),
            provider=str(data["provider"]),
            model=str(data["model"]),
            scope=QuotaScope(data["scope"]),
            status=RecoveryStatus(data["status"]),
            state_snapshot=copy.deepcopy(dict(data.get("state_snapshot", {}))),
            created_at=float(data["created_at"]),
            updated_at=float(data["updated_at"]),
            next_resume_at=float(data["next_resume_at"]),
            cooldown_seconds=float(data["cooldown_seconds"]),
            attempt_count=int(data["attempt_count"]),
            max_attempts=int(data["max_attempts"]),
            last_error=str(data.get("last_error", "")),
            resume_history=[float(ts) for ts in data.get("resume_history", [])],
        )


@dataclass(frozen=True)
class ResumeDecision:
    """Outcome of evaluating whether a checkpointed task can auto-resume."""

    can_resume: bool
    status: RecoveryStatus
    wait_seconds: float
    next_resume_at: float
    reason: str
    checkpoint_id: str
    attempt_count: int


class QuotaRecoveryController:
    """Coordinates quota exhaustion checkpoints, cooldowns, and storm-free auto-resume."""

    def __init__(
        self,
        policy: Optional[CooldownPolicy] = None,
        storage_path: Optional[Union[str, Path]] = None,
        clock: Optional[Callable[[], float]] = None,
        jitter_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self.policy = policy or CooldownPolicy()
        self.storage_path = Path(storage_path) if storage_path is not None else None
        self._clock = clock or time.time
        self._jitter_fn = jitter_fn
        self._lock = threading.RLock()

        self._checkpoints: Dict[str, CheckpointRecord] = {}
        self._provider_cooldowns: Dict[Tuple[str, str], float] = {}
        self._recent_resumes: Dict[Tuple[str, str], Deque[float]] = {}
        self._last_resume_at: Dict[Tuple[str, str], float] = {}

        if self.storage_path is not None and self.storage_path.exists():
            self._load_state()

    def checkpoint_on_exhaustion(
        self,
        task_id: str,
        state_snapshot: Dict[str, Any],
        event: Optional[QuotaExhaustionEvent] = None,
        *,
        provider: str = "default",
        model: str = "default",
        scope: QuotaScope = QuotaScope.ROLLING_5H,
        reset_at: Optional[float] = None,
        retry_after_seconds: Optional[float] = None,
        reason: str = "",
    ) -> CheckpointRecord:
        """Save task state upon quota exhaustion and schedule cooldown."""
        if not task_id or not task_id.strip():
            raise ValueError("task_id must be a non-empty string")

        if event is not None:
            eff_provider = event.provider
            eff_model = event.model
            eff_scope = event.scope
            eff_reset_at = event.reset_at
            eff_retry_after = event.retry_after_seconds
            eff_reason = event.reason
            now = event.occurred_at if event.occurred_at is not None else self._clock()
        else:
            eff_provider = provider
            eff_model = model
            eff_scope = scope
            eff_reset_at = reset_at
            eff_retry_after = retry_after_seconds
            eff_reason = reason
            now = self._clock()

        snapshot_copy = copy.deepcopy(state_snapshot)
        key = (eff_provider, eff_model)

        with self._lock:
            existing = self._checkpoints.get(task_id)
            if existing is not None:
                attempt_count = existing.attempt_count + 1
                checkpoint_id = existing.checkpoint_id
                created_at = existing.created_at
                resume_history = list(existing.resume_history)
            else:
                attempt_count = 1
                checkpoint_id = f"chk_{uuid.uuid4().hex[:12]}"
                created_at = now
                resume_history = []

            cooldown = self.policy.compute_cooldown(
                attempt_count=attempt_count,
                retry_after_seconds=eff_retry_after,
                reset_at=eff_reset_at,
                now=now,
                jitter_fn=self._jitter_fn,
            )
            next_resume_at = now + cooldown

            if attempt_count > self.policy.max_attempts:
                status = RecoveryStatus.EXHAUSTED_MAX_ATTEMPTS
            else:
                status = RecoveryStatus.COOLING_DOWN

            record = CheckpointRecord(
                checkpoint_id=checkpoint_id,
                task_id=task_id,
                provider=eff_provider,
                model=eff_model,
                scope=eff_scope,
                status=status,
                state_snapshot=snapshot_copy,
                created_at=created_at,
                updated_at=now,
                next_resume_at=next_resume_at,
                cooldown_seconds=cooldown,
                attempt_count=attempt_count,
                max_attempts=self.policy.max_attempts,
                last_error=eff_reason,
                resume_history=resume_history,
            )
            self._checkpoints[task_id] = record

            prev_provider_until = self._provider_cooldowns.get(key, 0.0)
            self._provider_cooldowns[key] = max(prev_provider_until, next_resume_at)

            self._persist_state()
            return copy.deepcopy(record)

    def can_auto_resume(self, task_id: str) -> ResumeDecision:
        """Evaluate whether a checkpointed task may resume without causing a retry storm."""
        with self._lock:
            record = self._checkpoints.get(task_id)
            if record is None:
                return ResumeDecision(
                    can_resume=False,
                    status=RecoveryStatus.CANCELLED,
                    wait_seconds=0.0,
                    next_resume_at=0.0,
                    reason=f"No checkpoint found for task '{task_id}'",
                    checkpoint_id="",
                    attempt_count=0,
                )

            if record.status == RecoveryStatus.EXHAUSTED_MAX_ATTEMPTS:
                return ResumeDecision(
                    can_resume=False,
                    status=record.status,
                    wait_seconds=0.0,
                    next_resume_at=record.next_resume_at,
                    reason="Maximum recovery attempts exhausted",
                    checkpoint_id=record.checkpoint_id,
                    attempt_count=record.attempt_count,
                )

            if record.status in (RecoveryStatus.CANCELLED, RecoveryStatus.RESUMED):
                return ResumeDecision(
                    can_resume=False,
                    status=record.status,
                    wait_seconds=0.0,
                    next_resume_at=record.next_resume_at,
                    reason=f"Checkpoint is already in terminal state '{record.status.value}'",
                    checkpoint_id=record.checkpoint_id,
                    attempt_count=record.attempt_count,
                )

            now = self._clock()
            key = (record.provider, record.model)
            provider_until = self._provider_cooldowns.get(key, 0.0)
            effective_resume_at = max(record.next_resume_at, provider_until)

            if now < effective_resume_at:
                wait = effective_resume_at - now
                return ResumeDecision(
                    can_resume=False,
                    status=RecoveryStatus.COOLING_DOWN,
                    wait_seconds=wait,
                    next_resume_at=effective_resume_at,
                    reason="Cooldown period has not elapsed",
                    checkpoint_id=record.checkpoint_id,
                    attempt_count=record.attempt_count,
                )

            last_resume = self._last_resume_at.get(key)
            if last_resume is not None:
                elapsed_since_last = now - last_resume
                if elapsed_since_last < self.policy.min_resume_interval_seconds:
                    wait = self.policy.min_resume_interval_seconds - elapsed_since_last
                    return ResumeDecision(
                        can_resume=False,
                        status=RecoveryStatus.COOLING_DOWN,
                        wait_seconds=wait,
                        next_resume_at=now + wait,
                        reason="Minimum resume interval not elapsed",
                        checkpoint_id=record.checkpoint_id,
                        attempt_count=record.attempt_count,
                    )

            window = self._prune_window(key, now)
            if len(window) >= self.policy.max_resumes_per_window:
                oldest = window[0]
                wait = max(0.0, (oldest + self.policy.rate_limit_window_seconds) - now)
                return ResumeDecision(
                    can_resume=False,
                    status=RecoveryStatus.COOLING_DOWN,
                    wait_seconds=wait,
                    next_resume_at=now + wait,
                    reason="Provider/model resume rate limit reached",
                    checkpoint_id=record.checkpoint_id,
                    attempt_count=record.attempt_count,
                )

            return ResumeDecision(
                can_resume=True,
                status=RecoveryStatus.READY_TO_RESUME,
                wait_seconds=0.0,
                next_resume_at=effective_resume_at,
                reason="Cooldown elapsed and rate limit clear",
                checkpoint_id=record.checkpoint_id,
                attempt_count=record.attempt_count,
            )

    def mark_resumed(self, task_id: str) -> CheckpointRecord:
        """Mark a task as resumed after verifying cooldown and rate limits."""
        with self._lock:
            if task_id not in self._checkpoints:
                raise KeyError(f"No checkpoint found for task '{task_id}'")

            decision = self.can_auto_resume(task_id)
            if not decision.can_resume:
                raise CooldownActiveError(
                    f"Cannot resume task '{task_id}': {decision.reason} "
                    f"(wait {decision.wait_seconds:.2f}s)"
                )

            now = self._clock()
            record = self._checkpoints[task_id]
            key = (record.provider, record.model)

            record.status = RecoveryStatus.RESUMED
            record.updated_at = now
            record.resume_history.append(now)

            window = self._prune_window(key, now)
            window.append(now)
            self._last_resume_at[key] = now

            self._persist_state()
            return copy.deepcopy(record)

    def cancel_checkpoint(self, task_id: str) -> bool:
        """Cancel a pending checkpoint so it will not auto-resume."""
        with self._lock:
            record = self._checkpoints.get(task_id)
            if record is None:
                return False
            record.status = RecoveryStatus.CANCELLED
            record.updated_at = self._clock()
            self._persist_state()
            return True

    def remove_checkpoint(self, task_id: str) -> bool:
        """Remove a checkpoint record completely."""
        with self._lock:
            if task_id not in self._checkpoints:
                return False
            del self._checkpoints[task_id]
            self._persist_state()
            return True

    def get_checkpoint(self, task_id: str) -> Optional[CheckpointRecord]:
        """Retrieve a copy of the checkpoint record for a task, if present."""
        with self._lock:
            record = self._checkpoints.get(task_id)
            return copy.deepcopy(record) if record is not None else None

    def list_checkpoints(
        self,
        status: Optional[RecoveryStatus] = None,
        provider: Optional[str] = None,
    ) -> List[CheckpointRecord]:
        """List checkpoint records optionally filtered by status or provider."""
        with self._lock:
            results: List[CheckpointRecord] = []
            for record in self._checkpoints.values():
                if status is not None and record.status != status:
                    continue
                if provider is not None and record.provider != provider:
                    continue
                results.append(copy.deepcopy(record))
            results.sort(key=lambda r: r.created_at)
            return results

    def get_ready_tasks(self) -> List[str]:
        """Return task IDs that are currently eligible to auto-resume."""
        with self._lock:
            ordered = sorted(self._checkpoints.values(), key=lambda r: r.created_at)
            return [
                record.task_id
                for record in ordered
                if self.can_auto_resume(record.task_id).can_resume
            ]

    def get_provider_cooldown_remaining(
        self, provider: str, model: str = "default"
    ) -> float:
        """Return remaining cooldown seconds for a provider/model pair."""
        with self._lock:
            until = self._provider_cooldowns.get((provider, model), 0.0)
            return max(0.0, until - self._clock())

    def select_available_provider(
        self, candidates: Sequence[Tuple[str, str]]
    ) -> Optional[Tuple[str, str]]:
        """Select the first explicitly supplied provider/model outside its persisted cooldown."""
        normalized: List[Tuple[str, str]] = []
        for candidate in candidates:
            if (
                not isinstance(candidate, tuple)
                or len(candidate) != 2
                or not all(isinstance(part, str) and part.strip() for part in candidate)
            ):
                raise ValueError("provider candidates must be (non-empty provider, non-empty model) pairs")
            pair = (candidate[0].strip(), candidate[1].strip())
            if pair not in normalized:
                normalized.append(pair)
        with self._lock:
            now = self._clock()
            for provider, model in normalized:
                if self._provider_cooldowns.get((provider, model), 0.0) <= now:
                    return provider, model
        return None

    def clear_provider_cooldown(self, provider: str, model: str = "default") -> None:
        """Manually clear the shared cooldown for a provider/model pair."""
        with self._lock:
            self._provider_cooldowns.pop((provider, model), None)
            self._persist_state()

    def _prune_window(self, key: Tuple[str, str], now: float) -> Deque[float]:
        window = self._recent_resumes.setdefault(key, deque())
        cutoff = now - self.policy.rate_limit_window_seconds
        while window and window[0] <= cutoff:
            window.popleft()
        return window

    def _persist_state(self) -> None:
        if self.storage_path is None:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "checkpoints": {
                tid: rec.to_dict() for tid, rec in self._checkpoints.items()
            },
            "provider_cooldowns": {
                f"{p}::{m}": until
                for (p, m), until in self._provider_cooldowns.items()
            },
            "recent_resumes": {
                f"{p}::{m}": list(dq)
                for (p, m), dq in self._recent_resumes.items()
            },
            "last_resume_at": {
                f"{p}::{m}": ts for (p, m), ts in self._last_resume_at.items()
            },
        }
        tmp_path = self.storage_path.with_suffix(f"{self.storage_path.suffix}.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.storage_path)

    def _load_state(self) -> None:
        if self.storage_path is None or not self.storage_path.exists():
            return
        raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
        self._checkpoints = {
            tid: CheckpointRecord.from_dict(rec_data)
            for tid, rec_data in raw.get("checkpoints", {}).items()
        }
        self._provider_cooldowns = {
            self._split_key(k): float(v)
            for k, v in raw.get("provider_cooldowns", {}).items()
        }
        self._recent_resumes = {
            self._split_key(k): deque(float(ts) for ts in v)
            for k, v in raw.get("recent_resumes", {}).items()
        }
        self._last_resume_at = {
            self._split_key(k): float(v)
            for k, v in raw.get("last_resume_at", {}).items()
        }

    @staticmethod
    def _split_key(encoded: str) -> Tuple[str, str]:
        provider, _, model = encoded.partition("::")
        return (provider, model)
