"""Council Institutional Memory Bridge."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Union
import uuid


@dataclass(frozen=True)
class OutcomeRecord:
    """Immutable record of a single council model execution outcome."""

    record_id: str
    objective_id: str
    success: bool
    model_used: str
    error_hint: Optional[str] = None
    timestamp: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the outcome record into a plain dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OutcomeRecord":
        """Deserialize an outcome record from a dictionary."""
        return cls(
            record_id=str(data["record_id"]),
            objective_id=str(data["objective_id"]),
            success=bool(data["success"]),
            model_used=str(data["model_used"]),
            error_hint=data.get("error_hint"),
            timestamp=str(data.get("timestamp", "")),
        )


class CouncilMemoryBridge:
    """Thread-safe bridge for recording and querying council institutional memory."""

    def __init__(
        self,
        storage_path: Optional[Union[str, Path]] = None,
        max_records_per_objective: Optional[int] = None,
    ) -> None:
        if max_records_per_objective is not None and (
            isinstance(max_records_per_objective, bool)
            or not isinstance(max_records_per_objective, int)
            or max_records_per_objective <= 0
        ):
            raise ValueError("max_records_per_objective must be a positive integer")

        self._storage_path: Optional[Path] = (
            Path(storage_path) if storage_path is not None else None
        )
        self._max_records_per_objective = max_records_per_objective
        self._lock = threading.RLock()
        self._records: Dict[str, List[OutcomeRecord]] = {}

        if self._storage_path is not None:
            self._load()

    @staticmethod
    def _validate_non_empty_str(value: Any, field_name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} must be a non-empty string")
        return value.strip()

    def record_outcome(
        self,
        objective_id: str,
        success: bool,
        model_used: str,
        error_hint: Optional[str] = None,
    ) -> None:
        """Record the outcome of a council execution for an objective."""
        clean_objective = self._validate_non_empty_str(objective_id, "objective_id")
        clean_model = self._validate_non_empty_str(model_used, "model_used")
        if not isinstance(success, bool):
            raise TypeError("success must be a bool")
        if error_hint is not None and not isinstance(error_hint, str):
            raise TypeError("error_hint must be a str or None")

        record = OutcomeRecord(
            record_id=uuid.uuid4().hex,
            objective_id=clean_objective,
            success=success,
            model_used=clean_model,
            error_hint=error_hint,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        with self._lock:
            bucket = self._records.setdefault(clean_objective, [])
            bucket.append(record)
            if (
                self._max_records_per_objective is not None
                and len(bucket) > self._max_records_per_objective
            ):
                del bucket[: len(bucket) - self._max_records_per_objective]
            self._persist()

    def query_priors(self, objective_id: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Return up to `limit` most recent prior outcomes for an objective (newest first)."""
        clean_objective = self._validate_non_empty_str(objective_id, "objective_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit must be a non-negative integer")
        if limit == 0:
            return []

        with self._lock:
            bucket = self._records.get(clean_objective, [])
            recent = bucket[-limit:][::-1]
            return [record.to_dict() for record in recent]

    def get_success_rate(self, objective_id: str) -> float:
        """Return the historical success rate in [0.0, 1.0] for an objective."""
        clean_objective = self._validate_non_empty_str(objective_id, "objective_id")
        with self._lock:
            bucket = self._records.get(clean_objective, [])
            if not bucket:
                return 0.0
            successes = sum(1 for record in bucket if record.success)
            return successes / len(bucket)

    def get_error_hints(self, objective_id: str, limit: int = 5) -> List[str]:
        """Return up to `limit` most recent non-empty error hints for failed outcomes."""
        clean_objective = self._validate_non_empty_str(objective_id, "objective_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit must be a non-negative integer")
        if limit == 0:
            return []

        with self._lock:
            bucket = self._records.get(clean_objective, [])
            hints: List[str] = []
            for record in reversed(bucket):
                if not record.success and record.error_hint:
                    hints.append(record.error_hint)
                    if len(hints) >= limit:
                        break
            return hints

    def get_model_stats(
        self, objective_id: Optional[str] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Aggregate outcome counts and success rates per model."""
        target_objective: Optional[str] = None
        if objective_id is not None:
            target_objective = self._validate_non_empty_str(objective_id, "objective_id")

        with self._lock:
            if target_objective is not None:
                records = list(self._records.get(target_objective, []))
            else:
                records = [
                    record
                    for bucket in self._records.values()
                    for record in bucket
                ]

        stats: Dict[str, Dict[str, Any]] = {}
        for record in records:
            entry = stats.setdefault(
                record.model_used,
                {"total": 0, "successes": 0, "failures": 0, "success_rate": 0.0},
            )
            entry["total"] += 1
            if record.success:
                entry["successes"] += 1
            else:
                entry["failures"] += 1

        for entry in stats.values():
            entry["success_rate"] = entry["successes"] / entry["total"]

        return stats

    def list_objectives(self) -> List[str]:
        """Return a sorted list of objective IDs stored in memory."""
        with self._lock:
            return sorted(self._records.keys())

    def clear(self, objective_id: Optional[str] = None) -> None:
        """Clear stored outcomes for a specific objective or all objectives."""
        with self._lock:
            if objective_id is not None:
                clean_objective = self._validate_non_empty_str(
                    objective_id, "objective_id"
                )
                self._records.pop(clean_objective, None)
            else:
                self._records.clear()
            self._persist()

    def _load(self) -> None:
        if self._storage_path is None or not self._storage_path.exists():
            return
        raw = self._storage_path.read_text(encoding="utf-8").strip()
        if not raw:
            return
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Corrupted institutional memory file: {self._storage_path}"
            ) from exc
        if not isinstance(payload, dict):
            raise ValueError("Institutional memory payload must be a JSON object")

        loaded: Dict[str, List[OutcomeRecord]] = {}
        for obj_id, items in payload.items():
            if not isinstance(items, list):
                raise ValueError(f"Invalid record list for objective: {obj_id}")
            loaded[str(obj_id)] = [OutcomeRecord.from_dict(item) for item in items]
        self._records = loaded

    def _persist(self) -> None:
        if self._storage_path is None:
            return
        self._storage_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = {
            obj_id: [record.to_dict() for record in bucket]
            for obj_id, bucket in self._records.items()
        }
        tmp_path = self._storage_path.with_suffix(self._storage_path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(serialized, indent=2, sort_keys=True), encoding="utf-8"
        )
        tmp_path.replace(self._storage_path)