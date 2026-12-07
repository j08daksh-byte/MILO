"""Restart-safe task deduplication and crash-recovery journal (IDE-authored bounded correction)."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from .gate import cross_process_file_lock


class RestartDedupJournal:
    """Persists CLAIMED (in-flight) and COMPLETED task states atomically across restarts."""

    def __init__(self, journal_path: Path | str):
        self.journal_path = Path(journal_path).resolve()
        self.lock_path = self.journal_path.with_suffix(self.journal_path.suffix + ".lock")

    def _read_unlocked(self) -> Dict[str, Dict[str, Any]]:
        if not self.journal_path.exists():
            return {}
        try:
            raw = json.loads(self.journal_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"Corrupt RestartDedupJournal JSON at {self.journal_path}") from exc
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid RestartDedupJournal structure at {self.journal_path}: expected JSON object")
        return raw

    def _write_unlocked(self, data: Dict[str, Dict[str, Any]]) -> None:
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.journal_path.parent, prefix=".dedup_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.journal_path)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    def claim_task(self, task_id: str) -> bool:
        """Claim a task once as CLAIMED; reject duplicates/re-dispatches across restarts."""
        tid = str(task_id or "").strip()
        if not tid:
            return False
        with cross_process_file_lock(self.lock_path):
            data = self._read_unlocked()
            if tid in data:
                return False
            data[tid] = {
                "status": "CLAIMED",
                "claimed_at": datetime.now(timezone.utc).isoformat(),
            }
            self._write_unlocked(data)
            return True

    def mark_completed(self, task_id: str, status: str = "COMPLETED") -> None:
        """Mark a claimed or new task with its terminal status and persist atomically."""
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id must not be empty")
        with cross_process_file_lock(self.lock_path):
            data = self._read_unlocked()
            entry = dict(data.get(tid) or {})
            entry["status"] = str(status or "COMPLETED").strip().upper()
            entry["completed_at"] = datetime.now(timezone.utc).isoformat()
            data[tid] = entry
            self._write_unlocked(data)

    def is_processed(self, task_id: str) -> bool:
        """Return True only when task reached terminal COMPLETED state (False while CLAIMED)."""
        tid = str(task_id or "").strip()
        if not tid:
            return False
        with cross_process_file_lock(self.lock_path):
            entry = self._read_unlocked().get(tid)
            return isinstance(entry, dict) and str(entry.get("status") or "").upper() == "COMPLETED"
