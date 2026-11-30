"""
Requirement 6: Persistent Progress Tracking Across Sessions.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("milo.assistant.progress")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".prog_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class ProgressTracker:
    """Tracks cumulative progress, milestones, and session activity across restarts."""

    def __init__(self, workspace_root: Path, state_file: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.state_file = state_file or (self.workspace_root / "data" / "personal_assistant" / "progress_state.json")
        self._state: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        if not self.state_file.exists():
            return {
                "version": "1.0.0",
                "milestones_completed": 0,
                "tasks_completed": 0,
                "sessions_count": 0,
                "history": [],
                "last_active_at": None,
            }
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"Failed loading progress state from {self.state_file}: {e}")
            return {"version": "1.0.0", "milestones_completed": 0, "tasks_completed": 0, "sessions_count": 0, "history": []}

    def save(self) -> None:
        _atomic_write_json(self.state_file, self._state)

    def record_session_start(self, session_id: str) -> None:
        self._state["sessions_count"] = self._state.get("sessions_count", 0) + 1
        self._state["last_active_at"] = datetime.now(timezone.utc).isoformat()
        self._state.setdefault("history", []).append({
            "event": "session_start",
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        self.save()

    def record_task_completed(self, task_id: str, title: str, category: str = "general") -> None:
        self._state["tasks_completed"] = self._state.get("tasks_completed", 0) + 1
        self._state["last_active_at"] = datetime.now(timezone.utc).isoformat()
        self._state.setdefault("history", []).append({
            "event": "task_completed",
            "task_id": task_id,
            "title": title,
            "category": category,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        self.save()

    def record_milestone_completed(self, milestone_id: str, title: str) -> None:
        self._state["milestones_completed"] = self._state.get("milestones_completed", 0) + 1
        self._state["last_active_at"] = datetime.now(timezone.utc).isoformat()
        self._state.setdefault("history", []).append({
            "event": "milestone_completed",
            "milestone_id": milestone_id,
            "title": title,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        self.save()

    def get_progress_summary(self) -> Dict[str, Any]:
        return {
            "milestones_completed": self._state.get("milestones_completed", 0),
            "tasks_completed": self._state.get("tasks_completed", 0),
            "sessions_count": self._state.get("sessions_count", 0),
            "last_active_at": self._state.get("last_active_at"),
            "recent_events": self._state.get("history", [])[-5:],
        }
