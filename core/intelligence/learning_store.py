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
    evidence_refs: List[str] = field(default_factory=list)
    verified: bool = False
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExecutionLearningRecord":
        d = dict(data)
        d.setdefault("evidence_refs", [])
        d.setdefault("verified", False)
        return cls(**d)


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
        evidence_refs: Optional[List[str]] = None,
        verified: bool = False,
    ) -> ExecutionLearningRecord:
        """Appends a new execution outcome record to the learning ledger."""
        refs = [str(r) for r in (evidence_refs or []) if str(r).strip()]
        is_simulated = (
            str(execution_fidelity or "").upper().startswith("SIMULATED")
            or str(task_type or "").upper().startswith("SIMULATED::")
        )
        is_verified = bool(verified and not is_simulated and (outcome != "SUCCESS" or refs))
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
            evidence_refs=refs,
            verified=is_verified,
        )

        line = json.dumps(rec.to_dict(), ensure_ascii=False) + "\n"
        with open(self.file_path, "a", encoding="utf-8") as f:
            f.write(line)

        logger.info(
            f"Logged learning for '{objective_id}' [{task_type}]: outcome={outcome}, verified={is_verified}, uncertainty={uncertainty_score}"
        )
        return rec

    def record_verified_outcome(
        self,
        *,
        objective_id: str,
        task_type: str,
        outcome: str,
        self_review_verdict: str,
        evidence_refs: List[str],
        cost_usd: float = 0.0,
        uncertainty_score: float = 0.0,
        successful_patterns: Optional[List[str]] = None,
        failure_reasons: Optional[List[str]] = None,
    ) -> ExecutionLearningRecord:
        """Strictly record only empirically verified outcomes; rejects fabricated SUCCESS claims."""
        clean_refs = [str(r).strip() for r in evidence_refs if str(r).strip()]
        if outcome == "SUCCESS":
            if self_review_verdict not in ("PASS", "PASS_WITH_UNCERTAINTY"):
                raise ValueError(f"Cannot record verified SUCCESS with self-review verdict '{self_review_verdict}'.")
            if not clean_refs:
                raise ValueError("Cannot record verified SUCCESS without non-empty evidence_refs.")
        return self.record_learning(
            objective_id=objective_id,
            task_type=task_type,
            outcome=outcome,
            cost_usd=cost_usd,
            uncertainty_score=uncertainty_score,
            successful_patterns=successful_patterns,
            failure_reasons=failure_reasons,
            evidence_refs=clean_refs,
            verified=bool(clean_refs) or outcome != "SUCCESS",
        )

    def query_verified_learnings(
        self,
        *,
        query: Optional[str] = None,
        task_type: Optional[str] = None,
        limit: int = 5,
    ) -> List[ExecutionLearningRecord]:
        """Return verified learnings filtered by optional keyword overlap, most recent first."""
        all_recs = [r for r in self.query_learnings(task_type=task_type, limit=100) if r.verified]
        if not query or not query.strip():
            return all_recs[:limit]
        tokens = {w.lower() for w in query.split() if len(w) >= 3}
        if not tokens:
            return all_recs[:limit]
        scored: List[tuple[int, ExecutionLearningRecord]] = []
        for rec in all_recs:
            hay = " ".join([
                rec.objective_id,
                rec.task_type,
                " ".join(rec.successful_patterns),
                " ".join(rec.failure_reasons),
                " ".join(rec.evidence_refs),
            ]).lower()
            overlap = sum(1 for tok in tokens if tok in hay)
            if overlap > 0:
                scored.append((overlap, rec))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [pair[1] for pair in scored[:limit]]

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
        """Calculates historical success rate for a given task type (neutral 0.5 prior when no data)."""
        records = self.query_learnings(task_type=task_type, limit=50)
        if not records:
            return 0.5  # Neutral prior avoids misleading 1.0 confidence when no verified data exists
        successes = sum(1 for r in records if r.outcome == "SUCCESS")
        return round(successes / len(records), 3)

    def detect_repetitive_failure(
        self,
        *,
        objective_id: str,
        error_signature: str,
        task_type: Optional[str] = None,
        threshold: int = 2,
    ) -> tuple[bool, int]:
        """Detect repeated identical failure signatures so MILO stops repeating failed approaches."""
        clean_sig = str(error_signature or "").strip().lower()
        if not clean_sig:
            return False, 0
        recs = self.query_learnings(task_type=task_type, outcome="FAILURE", limit=50)
        count = sum(
            1
            for r in recs
            if r.objective_id == objective_id
            and str(r.error_signature or "").strip().lower() == clean_sig
        )
        return count >= max(1, threshold), count

    def retrieve_pre_selection_briefing(
        self,
        *,
        query: str,
        decisions_dir: Optional[Path] = None,
        limit: int = 5,
    ) -> Dict[str, Any]:
        """
        Retrieve verified past outcomes, known failure patterns, successful strategies,
        and relevant architecture decisions before selecting future development work.
        """
        from ..context.decisions import DecisionLogger

        verified_recs = self.query_verified_learnings(query=query, limit=limit)
        failure_recs = self.query_learnings(outcome="FAILURE", limit=25)
        q_tokens = {w.lower() for w in (query or "").split() if len(w) >= 3}

        known_failures: List[Dict[str, Any]] = []
        for fr in failure_recs:
            hay = f"{fr.objective_id} {fr.task_type} {fr.error_signature or ''} {' '.join(fr.failure_reasons)}".lower()
            if not q_tokens or any(tok in hay for tok in q_tokens):
                known_failures.append({
                    "objective_id": fr.objective_id,
                    "error_signature": fr.error_signature,
                    "failure_reasons": fr.failure_reasons[:3],
                })
            if len(known_failures) >= limit:
                break

        successful_strategies: List[str] = []
        for vr in verified_recs:
            for pat in vr.successful_patterns:
                if pat not in successful_strategies:
                    successful_strategies.append(pat)

        dec_dir = decisions_dir or (self.workspace_root / "data" / "decisions")
        adrs = DecisionLogger(decisions_dir=str(dec_dir)).query_relevant(query, limit=limit)
        return {
            "verified_outcomes": [r.to_dict() for r in verified_recs],
            "known_failure_patterns": known_failures,
            "successful_strategies": successful_strategies[:limit],
            "architecture_decisions": [
                {"decision_id": a.decision_id, "title": a.title, "decision": a.decision}
                for a in adrs
            ],
        }
