from __future__ import annotations

import heapq
import logging
import threading
import time
import tracemalloc
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_WALL_CLOCK_SECONDS = 24.0 * 60.0 * 60.0  # 86,400 seconds (24 hours)
DEFAULT_SPEND_LIMIT_USD = 0.0


class CampaignStatus(str, Enum):
    """Lifecycle status of an unattended campaign run."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    HALTED_WALL_CLOCK = "halted_wall_clock"
    HALTED_SPEND_LIMIT = "halted_spend_limit"
    HALTED_MEMORY_LIMIT = "halted_memory_limit"
    HALTED_RETRY_EXHAUSTED = "halted_retry_exhausted"
    STOPPED = "stopped"


class TaskStatus(str, Enum):
    """Execution status of an individual scheduled task."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class WatchdogViolation(RuntimeError):
    """Base exception raised when a resource or schedule bound is violated."""


class WallClockExceededError(WatchdogViolation):
    """Raised when the campaign exceeds its maximum wall-clock duration."""


class SpendLimitExceededError(WatchdogViolation):
    """Raised when campaign spend exceeds the configured spend limit."""


class MemoryLimitExceededError(WatchdogViolation):
    """Raised when memory usage exceeds the configured bound."""


@dataclass(frozen=True)
class CampaignConfig:
    """Configuration bounds for an unattended 24-hour campaign."""

    max_wall_clock_seconds: float = DEFAULT_WALL_CLOCK_SECONDS
    max_spend_usd: float = DEFAULT_SPEND_LIMIT_USD
    max_memory_mb: float = 512.0
    default_max_retries: int = 3
    retry_backoff_seconds: float = 0.0
    backoff_multiplier: float = 2.0
    max_retry_delay_seconds: float = 60.0
    max_total_retries: Optional[int] = None
    halt_on_task_failure: bool = False

    def __post_init__(self) -> None:
        if self.max_wall_clock_seconds <= 0:
            raise ValueError("max_wall_clock_seconds must be positive")
        if self.max_spend_usd < 0:
            raise ValueError("max_spend_usd must be non-negative")
        if self.max_memory_mb <= 0:
            raise ValueError("max_memory_mb must be positive")
        if self.default_max_retries < 0:
            raise ValueError("default_max_retries must be non-negative")
        if self.retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds must be non-negative")
        if self.backoff_multiplier < 1.0:
            raise ValueError("backoff_multiplier must be >= 1.0")
        if self.max_retry_delay_seconds < 0:
            raise ValueError("max_retry_delay_seconds must be non-negative")
        if self.max_total_retries is not None and self.max_total_retries < 0:
            raise ValueError("max_total_retries must be non-negative")


@dataclass
class CampaignTask:
    """Unit of work scheduled inside an unattended campaign."""

    task_id: str
    fn: Callable[[], Any]
    estimated_spend_usd: float = 0.0
    max_retries: Optional[int] = None
    priority: int = 0
    interval_seconds: float = 0.0
    max_runs: Optional[int] = 1

    def __post_init__(self) -> None:
        if not self.task_id:
            raise ValueError("task_id must be non-empty")
        if self.estimated_spend_usd < 0:
            raise ValueError("estimated_spend_usd must be non-negative")
        if self.max_retries is not None and self.max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if self.interval_seconds < 0:
            raise ValueError("interval_seconds must be non-negative")
        if self.max_runs is not None and self.max_runs < 1:
            raise ValueError("max_runs must be >= 1 when specified")


@dataclass
class TaskResult:
    """Execution summary for a single campaign task."""

    task_id: str
    status: TaskStatus = TaskStatus.PENDING
    attempts: int = 0
    runs_completed: int = 0
    spend_usd: float = 0.0
    duration_seconds: float = 0.0
    output: Any = None
    error: Optional[str] = None


@dataclass
class CampaignReport:
    """Final report produced by UnattendedCampaignRunner.run()."""

    status: CampaignStatus
    started_at: float
    ended_at: float
    elapsed_seconds: float
    total_spend_usd: float
    peak_memory_mb: float
    total_attempts: int
    total_retries: int
    tasks_completed: int
    tasks_failed: int
    results: Dict[str, TaskResult] = field(default_factory=dict)
    halt_reason: Optional[str] = None


class ResourceWatchdog:
    """Enforces wall-clock, spend, and memory limits for an unattended campaign."""

    def __init__(
        self,
        config: CampaignConfig,
        clock: Optional[Callable[[], float]] = None,
        memory_provider: Optional[Callable[[], float]] = None,
    ) -> None:
        self._config = config
        self._clock = clock or time.monotonic
        self._memory_provider = memory_provider
        self._start_time: float = self._clock()
        self._spent_usd: float = 0.0
        self._peak_memory_mb: float = 0.0
        self._lock = threading.Lock()

    @property
    def start_time(self) -> float:
        return self._start_time

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return self._spent_usd

    @property
    def peak_memory_mb(self) -> float:
        with self._lock:
            return self._peak_memory_mb

    def reset(self, start_time: Optional[float] = None) -> None:
        with self._lock:
            self._start_time = start_time if start_time is not None else self._clock()
            self._spent_usd = 0.0
            self._peak_memory_mb = 0.0

    def elapsed_seconds(self) -> float:
        return max(0.0, self._clock() - self._start_time)

    def remaining_seconds(self) -> float:
        return max(0.0, self._config.max_wall_clock_seconds - self.elapsed_seconds())

    def current_memory_mb(self) -> float:
        if self._memory_provider is not None:
            return float(self._memory_provider())
        if tracemalloc.is_tracing():
            current_bytes, _ = tracemalloc.get_traced_memory()
            return current_bytes / (1024.0 * 1024.0)
        return 0.0

    def check_wall_clock(self) -> float:
        elapsed = self.elapsed_seconds()
        if elapsed >= self._config.max_wall_clock_seconds:
            raise WallClockExceededError(
                f"Wall-clock limit exceeded: {elapsed:.2f}s >= {self._config.max_wall_clock_seconds:.2f}s"
            )
        return elapsed

    def check_spend(self, projected_additional_usd: float = 0.0) -> float:
        if projected_additional_usd < 0:
            raise ValueError("projected_additional_usd must be non-negative")
        with self._lock:
            projected_total = self._spent_usd + projected_additional_usd
            if projected_total > self._config.max_spend_usd + 1e-12:
                raise SpendLimitExceededError(
                    f"Spend limit exceeded: ${projected_total:.4f} > ${self._config.max_spend_usd:.4f}"
                )
            return self._spent_usd

    def record_spend(self, amount_usd: float) -> float:
        if amount_usd < 0:
            raise ValueError("amount_usd must be non-negative")
        with self._lock:
            new_total = self._spent_usd + amount_usd
            if new_total > self._config.max_spend_usd + 1e-12:
                raise SpendLimitExceededError(
                    f"Spend limit exceeded: ${new_total:.4f} > ${self._config.max_spend_usd:.4f}"
                )
            self._spent_usd = new_total
            return self._spent_usd

    def check_memory(self) -> float:
        mem_mb = self.current_memory_mb()
        with self._lock:
            if mem_mb > self._peak_memory_mb:
                self._peak_memory_mb = mem_mb
        if mem_mb > self._config.max_memory_mb:
            raise MemoryLimitExceededError(
                f"Memory limit exceeded: {mem_mb:.2f} MB > {self._config.max_memory_mb:.2f} MB"
            )
        return mem_mb

    def check_all(self, projected_spend_usd: float = 0.0) -> None:
        self.check_wall_clock()
        self.check_spend(projected_spend_usd)
        self.check_memory()


class UnattendedCampaignRunner:
    """Schedules and executes unattended campaign tasks under strict 24h, $0.00, memory, and retry bounds."""

    def __init__(
        self,
        config: Optional[CampaignConfig] = None,
        clock: Optional[Callable[[], float]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
        memory_provider: Optional[Callable[[], float]] = None,
    ) -> None:
        self._config = config or CampaignConfig()
        self._clock = clock or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self._watchdog = ResourceWatchdog(
            self._config,
            clock=self._clock,
            memory_provider=memory_provider,
        )
        self._tasks: Dict[str, CampaignTask] = {}
        self._stop_event = threading.Event()
        self._memory_provider = memory_provider

    @property
    def config(self) -> CampaignConfig:
        return self._config

    @property
    def watchdog(self) -> ResourceWatchdog:
        return self._watchdog

    def add_task(self, task: CampaignTask) -> None:
        if task.task_id in self._tasks:
            raise ValueError(f"Duplicate task_id: {task.task_id!r}")
        self._tasks[task.task_id] = task

    def schedule(
        self,
        task_id: str,
        fn: Callable[[], Any],
        estimated_spend_usd: float = 0.0,
        max_retries: Optional[int] = None,
        priority: int = 0,
        interval_seconds: float = 0.0,
        max_runs: Optional[int] = 1,
    ) -> CampaignTask:
        task = CampaignTask(
            task_id=task_id,
            fn=fn,
            estimated_spend_usd=estimated_spend_usd,
            max_retries=max_retries,
            priority=priority,
            interval_seconds=interval_seconds,
            max_runs=max_runs,
        )
        self.add_task(task)
        return task

    def report_spend(self, amount_usd: float) -> float:
        """Record runtime spend from within a task; raises SpendLimitExceededError if over limit."""
        return self._watchdog.record_spend(amount_usd)

    def request_stop(self) -> None:
        """Signal the campaign runner to stop gracefully before the next task or attempt."""
        self._stop_event.set()

    def _compute_retry_delay(self, retry_index: int) -> float:
        if self._config.retry_backoff_seconds <= 0:
            return 0.0
        delay = self._config.retry_backoff_seconds * (
            self._config.backoff_multiplier ** retry_index
        )
        return min(self._config.max_retry_delay_seconds, delay)

    def run(self) -> CampaignReport:
        """Execute all scheduled tasks until completion or a watchdog/retry bound is reached."""
        self._stop_event.clear()
        started_at = self._clock()
        self._watchdog.reset(start_time=started_at)

        started_tracemalloc = False
        if self._memory_provider is None and not tracemalloc.is_tracing():
            tracemalloc.start()
            started_tracemalloc = True

        results: Dict[str, TaskResult] = {
            tid: TaskResult(task_id=tid) for tid in self._tasks
        }
        heap: List[Tuple[float, int, int, str]] = []
        seq_counter = 0
        for tid, task in self._tasks.items():
            heapq.heappush(heap, (started_at, task.priority, seq_counter, tid))
            seq_counter += 1

        total_attempts = 0
        total_retries = 0
        final_status = CampaignStatus.COMPLETED
        halt_reason: Optional[str] = None

        try:
            deadline = started_at + self._config.max_wall_clock_seconds
            while heap:
                if self._stop_event.is_set():
                    final_status = CampaignStatus.STOPPED
                    halt_reason = "Stop requested"
                    break

                try:
                    self._watchdog.check_wall_clock()
                    self._watchdog.check_memory()
                except WallClockExceededError as exc:
                    final_status = CampaignStatus.HALTED_WALL_CLOCK
                    halt_reason = str(exc)
                    break
                except MemoryLimitExceededError as exc:
                    final_status = CampaignStatus.HALTED_MEMORY_LIMIT
                    halt_reason = str(exc)
                    break

                next_run_time, _, _, task_id = heap[0]
                if next_run_time >= deadline:
                    final_status = CampaignStatus.HALTED_WALL_CLOCK
                    halt_reason = (
                        f"Next scheduled run for '{task_id}' exceeds "
                        f"{self._config.max_wall_clock_seconds:.2f}s wall-clock cap"
                    )
                    break

                now = self._clock()
                if next_run_time > now:
                    wait_time = min(next_run_time - now, deadline - now)
                    if wait_time > 0:
                        self._sleep(wait_time)
                    continue

                heapq.heappop(heap)
                task = self._tasks[task_id]

                try:
                    self._watchdog.check_spend(task.estimated_spend_usd)
                except SpendLimitExceededError as exc:
                    final_status = CampaignStatus.HALTED_SPEND_LIMIT
                    halt_reason = str(exc)
                    break

                max_retries = (
                    task.max_retries
                    if task.max_retries is not None
                    else self._config.default_max_retries
                )
                result = results[task_id]
                result.status = TaskStatus.RUNNING
                task_succeeded = False
                halted = False

                for attempt_idx in range(max_retries + 1):
                    if self._stop_event.is_set():
                        final_status = CampaignStatus.STOPPED
                        halt_reason = "Stop requested"
                        halted = True
                        break

                    try:
                        self._watchdog.check_wall_clock()
                        self._watchdog.check_memory()
                    except WallClockExceededError as exc:
                        final_status = CampaignStatus.HALTED_WALL_CLOCK
                        halt_reason = str(exc)
                        halted = True
                        break
                    except MemoryLimitExceededError as exc:
                        final_status = CampaignStatus.HALTED_MEMORY_LIMIT
                        halt_reason = str(exc)
                        halted = True
                        break

                    if attempt_idx > 0:
                        if (
                            self._config.max_total_retries is not None
                            and total_retries + 1 > self._config.max_total_retries
                        ):
                            result.status = TaskStatus.FAILED
                            final_status = CampaignStatus.HALTED_RETRY_EXHAUSTED
                            halt_reason = (
                                f"Total campaign retry limit ({self._config.max_total_retries}) exceeded"
                            )
                            halted = True
                            break
                        total_retries += 1

                    total_attempts += 1
                    result.attempts += 1
                    attempt_start = self._clock()

                    try:
                        output = task.fn()
                        attempt_end = self._clock()
                        result.duration_seconds += max(0.0, attempt_end - attempt_start)
                        if task.estimated_spend_usd > 0:
                            self._watchdog.record_spend(task.estimated_spend_usd)
                            result.spend_usd += task.estimated_spend_usd
                        result.output = output
                        result.error = None
                        result.status = TaskStatus.COMPLETED
                        result.runs_completed += 1
                        task_succeeded = True
                        try:
                            self._watchdog.check_memory()
                        except MemoryLimitExceededError as exc:
                            final_status = CampaignStatus.HALTED_MEMORY_LIMIT
                            halt_reason = str(exc)
                            halted = True
                        break
                    except WallClockExceededError as exc:
                        final_status = CampaignStatus.HALTED_WALL_CLOCK
                        halt_reason = str(exc)
                        result.status = TaskStatus.FAILED
                        result.error = str(exc)
                        halted = True
                        break
                    except SpendLimitExceededError as exc:
                        final_status = CampaignStatus.HALTED_SPEND_LIMIT
                        halt_reason = str(exc)
                        result.status = TaskStatus.FAILED
                        result.error = str(exc)
                        halted = True
                        break
                    except MemoryLimitExceededError as exc:
                        final_status = CampaignStatus.HALTED_MEMORY_LIMIT
                        halt_reason = str(exc)
                        result.status = TaskStatus.FAILED
                        result.error = str(exc)
                        halted = True
                        break
                    except Exception as exc:
                        attempt_end = self._clock()
                        result.duration_seconds += max(0.0, attempt_end - attempt_start)
                        result.error = f"{type(exc).__name__}: {exc}"
                        logger.warning(
                            "Task %s attempt %d/%d failed: %s",
                            task_id,
                            attempt_idx + 1,
                            max_retries + 1,
                            result.error,
                        )
                        if attempt_idx < max_retries:
                            delay = self._compute_retry_delay(attempt_idx)
                            if delay > 0:
                                remaining = self._watchdog.remaining_seconds()
                                if delay >= remaining:
                                    final_status = CampaignStatus.HALTED_WALL_CLOCK
                                    halt_reason = "Retry backoff would exceed wall-clock cap"
                                    result.status = TaskStatus.FAILED
                                    halted = True
                                    break
                                self._sleep(delay)
                        else:
                            result.status = TaskStatus.FAILED

                if halted:
                    break

                if not task_succeeded:
                    if self._config.halt_on_task_failure:
                        final_status = CampaignStatus.HALTED_RETRY_EXHAUSTED
                        halt_reason = (
                            f"Task '{task_id}' failed after {result.attempts} attempt(s): {result.error}"
                        )
                        break
                else:
                    if task.max_runs is None or result.runs_completed < task.max_runs:
                        next_time = self._clock() + task.interval_seconds
                        seq_counter += 1
                        heapq.heappush(heap, (next_time, task.priority, seq_counter, task_id))
        finally:
            if started_tracemalloc:
                tracemalloc.stop()

        if final_status != CampaignStatus.COMPLETED:
            for res in results.values():
                if res.status == TaskStatus.PENDING:
                    res.status = TaskStatus.SKIPPED

        ended_at = self._clock()
        elapsed_seconds = max(0.0, ended_at - started_at)
        tasks_completed = sum(
            1 for res in results.values() if res.status == TaskStatus.COMPLETED
        )
        tasks_failed = sum(
            1 for res in results.values() if res.status == TaskStatus.FAILED
        )

        return CampaignReport(
            status=final_status,
            started_at=started_at,
            ended_at=ended_at,
            elapsed_seconds=elapsed_seconds,
            total_spend_usd=self._watchdog.spent_usd,
            peak_memory_mb=self._watchdog.peak_memory_mb,
            total_attempts=total_attempts,
            total_retries=total_retries,
            tasks_completed=tasks_completed,
            tasks_failed=tasks_failed,
            results=results,
            halt_reason=halt_reason,
        )