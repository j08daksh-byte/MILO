"""Autonomous Task Performance & Latency Telemetry Collector.

Provides standard-library-only telemetry collection, latency tracking, and
performance summary aggregation for autonomous tasks.
"""

from collections import defaultdict
import math
from threading import Lock
import time
from typing import Any, Dict, List, Optional


class TaskPerformanceCollector:
    """Thread-safe collector for autonomous task execution metrics and latency telemetry."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._records: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    def record_metric(
        self, task_name: str, latency_ms: float, success: bool, timestamp: Optional[float] = None
    ) -> None:
        """Record execution metrics for a specific task.

        Args:
            task_name: Name/identifier of the task.
            latency_ms: Execution duration in milliseconds.
            success: Whether the task completed successfully.
            timestamp: Optional epoch timestamp. Defaults to current time.
        """
        if not isinstance(task_name, str) or not task_name.strip():
            raise ValueError("task_name must be a non-empty string")
        if not isinstance(latency_ms, (int, float)) or latency_ms < 0:
            raise ValueError("latency_ms must be a non-negative number")
        if not isinstance(success, bool):
            raise ValueError("success must be a boolean")

        ts = time.time() if timestamp is None else float(timestamp)
        entry = {
            "latency_ms": float(latency_ms),
            "success": success,
            "timestamp": ts,
        }

        with self._lock:
            self._records[task_name].append(entry)

    def clear(self) -> None:
        """Clear all recorded telemetry data."""
        with self._lock:
            self._records.clear()

    def _compute_percentile(self, sorted_values: List[float], percentile: float) -> float:
        """Compute a percentile value from a sorted list of floats."""
        if not sorted_values:
            return 0.0
        k = (len(sorted_values) - 1) * (percentile / 100.0)
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return sorted_values[int(k)]
        d0 = sorted_values[int(f)] * (c - k)
        d1 = sorted_values[int(c)] * (k - f)
        return round(d0 + d1, 3)

    def get_summary(self) -> Dict[str, Any]:
        """Generate an aggregate performance summary across all tracked tasks.

        Returns:
            A dictionary containing total_tasks, overall_success_rate,
            and per-task performance statistics including latencies and percentiles.
        """
        with self._lock:
            snapshot = {
                task: [dict(item) for item in items]
                for task, items in self._records.items()
            }

        total_records = 0
        total_successes = 0
        tasks_summary: Dict[str, Any] = {}

        for task_name, entries in snapshot.items():
            count = len(entries)
            if count == 0:
                continue

            total_records += count
            success_count = sum(1 for e in entries if e["success"])
            failure_count = count - success_count
            total_successes += success_count

            latencies = sorted(e["latency_ms"] for e in entries)
            min_latency = round(latencies[0], 3)
            max_latency = round(latencies[-1], 3)
            avg_latency = round(sum(latencies) / count, 3)

            p50 = self._compute_percentile(latencies, 50.0)
            p90 = self._compute_percentile(latencies, 90.0)
            p99 = self._compute_percentile(latencies, 99.0)

            tasks_summary[task_name] = {
                "total_runs": count,
                "successful_runs": success_count,
                "failed_runs": failure_count,
                "success_rate": round(success_count / count, 4),
                "min_latency_ms": min_latency,
                "max_latency_ms": max_latency,
                "avg_latency_ms": avg_latency,
                "p50_latency_ms": p50,
                "p90_latency_ms": p90,
                "p99_latency_ms": p99,
            }

        overall_success_rate = (
            round(total_successes / total_records, 4) if total_records > 0 else 0.0
        )

        return {
            "total_recorded": total_records,
            "overall_success_rate": overall_success_rate,
            "tasks": tasks_summary,
        }