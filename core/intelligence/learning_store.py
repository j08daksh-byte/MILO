"""
MILO Core Intelligence — Execution Learning Store.

Records and queries empirical execution outcomes (successful and failed)
to avoid repeating errors, optimize task strategies, and track long-term performance.
Persists learnings in append-only JSONL format at `data/learning/execution_learnings.jsonl`.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("milo.intelligence.learning")


@dataclass
class ExecutionLearningRecord:
    objective_id: str
    task_type: str
    outcome: str  # "SUCCESS", "FAILURE", "BLOCKED", "CONTRADICTION"
    execution_fidelity: str
    cost_usd: float
    uncertainty_score: float
    error_signature: Optional[str] = None
    successful_patterns: List[str] = field(default_factory=list)
    failure_reasons: List[str] = field(default_factory=list)
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExecutionLearningRecord":
        return cls(**data)


class ExecutionLearningStore:
    """Manages append-only execution learnings and provides pattern queries."""

    def __init__(self, workspace_root: Path, file_path: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.file_path = file_path or (
            self.workspace_root / "data" / "learning" / "execution_learnings.jsonl"
        )
        self.file_path.parent.mkdir(parents=True, exist_ok=True)

    def record_learning(
        self,
        objective_id: str,
        task_type: str,
        outcome: str,
        execution_fidelity: str = "deterministic_code",
        cost_usd: float = 0.0,
        uncertainty_score: float = 0.0,
        error_signature: Optional[str] = None,
        successful_patterns: Optional[List[str]] = None,
        failure_reasons: Optional[List[str]] = None,
    ) -> ExecutionLearningRecord:
        """Appends a new execution outcome record to the learning ledger."""
        rec = ExecutionLearningRecord(
            objective_id=objective_id,
            task_type=task_type,
            outcome=outcome,
            execution_fidelity=execution_fidelity,
            cost_usd=cost_usd,
            uncertainty_score=uncertainty_score,
            error_signature=error_signature,
            successful_patterns=successful_patterns or [],
            failure_reasons=failure_reasons or [],
        )

        line = json.dumps(rec.to_dict(), ensure_ascii=False) + "\n"
        with open(self.file_path, "a", encoding="utf-8") as f:
            f.write(line)

        logger.info(
            f"Logged learning for '{objective_id}' [{task_type}]: outcome={outcome}, uncertainty={uncertainty_score}"
        )
        return rec

    def query_learnings(
        self,
        task_type: Optional[str] = None,
        outcome: Optional[str] = None,
        limit: int = 10,
    ) -> List[ExecutionLearningRecord]:
        """Queries recorded learnings matching filters, ordered most recent first."""
        if not self.file_path.exists():
            return []

        records: List[ExecutionLearningRecord] = []
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                        rec = ExecutionLearningRecord.from_dict(data)
                        if task_type and rec.task_type != task_type:
                            continue
                        if outcome and rec.outcome != outcome:
                            continue
                        records.append(rec)
                    except Exception:
                        pass
        except Exception as e:
            logger.warning(f"Error reading learnings file {self.file_path}: {e}")

        records.reverse()
        return records[:limit]

    def get_success_rate(self, task_type: str) -> float:
        """Calculates historical success rate for a given task type."""
        records = self.query_learnings(task_type=task_type, limit=50)
        if not records:
            return 1.0  # Optimistic prior when no data
        successes = sum(1 for r in records if r.outcome == "SUCCESS")
        return round(successes / len(records), 3)
