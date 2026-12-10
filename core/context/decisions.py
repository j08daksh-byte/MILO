"""
MILO Core Context Engine — Append-Only Decision Logger (ADR/BDR Registry).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..antigravity import sanitize_text
from ..paths import default_storage_manifest
from .models import DecisionCategory, DecisionRecord

logger = logging.getLogger("milo.context.decisions")


class DecisionNotFoundError(Exception):
    """Raised when a decision record cannot be found."""
    pass


class DecisionLogger:
    """Manages append-only Architecture & Business Decision Records."""

    def __init__(self, decisions_dir: Optional[str] = None):
        self.decisions_dir = Path(decisions_dir or default_storage_manifest()["decisions"]).resolve()
        self.decisions_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.decisions_dir / "index.json"
        self._ensure_index()

    def _ensure_index(self) -> None:
        if not self.index_path.exists():
            self._atomic_write(self.index_path, {"decisions": []})

    def _atomic_write(self, path: Path, data: Dict[str, Any]) -> None:
        temp_fd, temp_path = tempfile.mkstemp(dir=self.decisions_dir, prefix="dec_tmp_")
        try:
            with open(temp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(temp_path, path)
        except Exception:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise

    def log_decision(
        self,
        title: str,
        decision: str,
        rationale: str,
        category: DecisionCategory = DecisionCategory.ARCHITECTURE,
        proposer: str = "Antigravity Systems Lead",
        context: str = "",
        alternatives_considered: Optional[List[Dict[str, str]]] = None,
        founder_approved: bool = True,
        supersedes: Optional[str] = None,
        decision_id: Optional[str] = None,
    ) -> DecisionRecord:
        """Create and atomically persist a new decision record."""
        # Sanitize sensitive tokens from text fields
        title = sanitize_text(title)
        decision = sanitize_text(decision)
        rationale = sanitize_text(rationale)
        context = sanitize_text(context)

        index_data = self._read_index()
        existing_ids = [d["decision_id"] for d in index_data.get("decisions", [])]

        if not decision_id:
            next_num = len(existing_ids) + 1
            decision_id = f"DEC-{next_num:04d}"
            while decision_id in existing_ids:
                next_num += 1
                decision_id = f"DEC-{next_num:04d}"

        now_iso = datetime.now(timezone.utc).isoformat()
        record = DecisionRecord(
            decision_id=decision_id,
            timestamp=now_iso,
            title=title,
            category=category,
            proposer=proposer,
            context=context,
            decision=decision,
            rationale=rationale,
            alternatives_considered=alternatives_considered or [],
            founder_approved=founder_approved,
            supersedes=supersedes,
        )

        # Write decision file
        dec_file = self.decisions_dir / f"{decision_id}.json"
        self._atomic_write(dec_file, record.to_dict())

        # Update index
        index_data["decisions"].append({
            "decision_id": decision_id,
            "timestamp": now_iso,
            "title": title,
            "category": record.category.value,
            "supersedes": supersedes,
        })
        self._atomic_write(self.index_path, index_data)

        logger.info(f"Recorded decision {decision_id}: '{title}'")
        return record

    def get_decision(self, decision_id: str) -> Optional[DecisionRecord]:
        """Retrieve a specific decision by ID."""
        safe_id = "".join(c for c in decision_id if c.isalnum() or c in ("-", "_"))
        path = self.decisions_dir / f"{safe_id}.json"
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return DecisionRecord.from_dict(data)
        except Exception as ex:
            logger.error(f"Error reading decision '{decision_id}': {ex}")
            return None

    def list_decisions(self) -> List[Dict[str, Any]]:
        """List summary of all decisions from the index."""
        index_data = self._read_index()
        return index_data.get("decisions", [])

    def list_recent(self, limit: int = 5) -> List[Dict[str, Any]]:
        """List the most recent N decision summaries."""
        all_decs = self.list_decisions()
        return all_decs[-limit:]

    def query_relevant(self, query: str, limit: int = 5) -> List[DecisionRecord]:
        """Retrieve relevant persisted Architecture & Business Decision Records by keyword relevance."""
        import re as _re

        tokens = {t.lower() for t in _re.findall(r"[A-Za-z0-9_]{3,}", query or "")}
        scored: List[tuple[int, DecisionRecord]] = []
        for summary in self.list_decisions():
            did = str(summary.get("decision_id") or "")
            rec = self.get_decision(did)
            if rec is None:
                continue
            haystack = " ".join([
                rec.title,
                rec.decision,
                rec.rationale,
                rec.context,
                rec.category.value if hasattr(rec.category, "value") else str(rec.category),
            ]).lower()
            score = sum(1 for tok in tokens if tok in haystack) if tokens else 1
            if score > 0:
                scored.append((score, rec))
        scored.sort(key=lambda pair: (pair[0], pair[1].timestamp), reverse=True)
        return [rec for _, rec in scored[: max(1, limit)]]

    def lock_founder_rule(
        self,
        topic: str,
        rule_text: str,
        *,
        rationale: str = "Founder final ruling (no further debate)",
    ) -> DecisionRecord:
        """Persist an authoritative, locked founder decision that overrides future debate."""
        return self.log_decision(
            title=f"Locked Rule: {topic[:90]}",
            decision=rule_text.strip(),
            rationale=rationale,
            category=DecisionCategory.ARCHITECTURE,
            proposer="Founder Daksh",
            context="LOCKED_FOUNDER_RULE",
            founder_approved=True,
        )

    def find_locked_rule(self, query: str) -> Optional[DecisionRecord]:
        """Return the highest-matching locked founder rule for a query, if any."""
        import re as _re

        stopwords = {
            "the", "and", "for", "with", "that", "this", "what", "when", "where",
            "why", "how", "are", "you", "your", "can", "could", "would", "should",
            "will", "not", "hai", "kya", "nahi", "karo", "kaise", "kase", "please",
            "milo", "daksh", "from", "into", "about", "have", "has", "was", "were",
            "does", "did", "mein", "batao", "dikhao", "mera", "meri", "mere",
        }
        tokens = {
            t.lower()
            for t in _re.findall(r"[A-Za-z0-9_]{3,}", query or "")
            if t.lower() not in stopwords
        }
        if len(tokens) < 2:
            return None
        best_score = 0.0
        best_rec: Optional[DecisionRecord] = None
        for summary in reversed(self.list_decisions()):
            rec = self.get_decision(str(summary.get("decision_id") or ""))
            if rec is None or not rec.founder_approved or "LOCKED_FOUNDER_RULE" not in (rec.context or ""):
                continue
            hay = f"{rec.title} {rec.decision}".lower()
            hay_tokens = {
                t
                for t in _re.findall(r"[A-Za-z0-9_]{3,}", hay)
                if t not in stopwords and t != "locked" and t != "rule"
            }
            if not hay_tokens:
                continue
            overlap_tokens = tokens & hay_tokens
            coverage = len(overlap_tokens) / max(1, len(hay_tokens))
            if len(overlap_tokens) >= 2 and (len(overlap_tokens) >= 3 or coverage >= 0.35):
                score = len(overlap_tokens) + coverage
                if score > best_score:
                    best_score = score
                    best_rec = rec
        return best_rec

    def _read_index(self) -> Dict[str, Any]:
        try:
            with open(self.index_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"decisions": []}

