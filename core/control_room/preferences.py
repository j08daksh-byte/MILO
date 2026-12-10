"""
MILO M13 Control Room — Local Notification Preferences & Read State Store.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Set

from ..paths import assert_dev_path_contained, is_production_root
from ..self_dev.gate import cross_process_file_lock


DEFAULT_NOTIFICATION_PREFS: Dict[str, Any] = {
    "task_completed": True,
    "approval_required": True,
    "critical_errors": True,
    "routine_progress": False,
    "do_not_disturb": False,
    "sound_enabled": False,
    "updated_at": None,
}


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp, target)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class NotificationPreferencesStore:
    """Persists founder notification filter preferences and read/unread markers inside dev_M2_6."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing control room state inside READ-ONLY production '{self.ws}'.")
        self.prefs_path = assert_dev_path_contained(self.ws / "data" / "attention" / "notification_prefs.json", self.ws)
        self.read_path = assert_dev_path_contained(
            self.ws / "data" / "attention" / "notification_read_state.json", self.ws
        )
        self.lock_path = assert_dev_path_contained(self.ws / "data" / "attention" / ".prefs.lock", self.ws)
        self.prefs_path.parent.mkdir(parents=True, exist_ok=True)

    def get_preferences(self) -> Dict[str, Any]:
        prefs = dict(DEFAULT_NOTIFICATION_PREFS)
        if not self.prefs_path.exists():
            return prefs
        with cross_process_file_lock(self.lock_path):
            if self.prefs_path.exists():
                try:
                    loaded = json.loads(self.prefs_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        for k in DEFAULT_NOTIFICATION_PREFS:
                            if k in loaded and k != "updated_at":
                                prefs[k] = bool(loaded[k])
                        prefs["updated_at"] = loaded.get("updated_at")
                except Exception:
                    pass
        return prefs

    def update_preferences(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            prefs = dict(DEFAULT_NOTIFICATION_PREFS)
            if self.prefs_path.exists():
                try:
                    loaded = json.loads(self.prefs_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        for k in DEFAULT_NOTIFICATION_PREFS:
                            if k in loaded and k != "updated_at":
                                prefs[k] = bool(loaded[k])
                except Exception:
                    pass
            for k in ("task_completed", "approval_required", "critical_errors", "routine_progress", "do_not_disturb", "sound_enabled"):
                if k in updates and updates[k] is not None:
                    prefs[k] = bool(updates[k])
            prefs["updated_at"] = datetime.now(timezone.utc).isoformat()
            _atomic_write_json(self.prefs_path, prefs)
            return prefs

    def get_read_ids(self) -> Set[str]:
        if not self.read_path.exists():
            return set()
        with cross_process_file_lock(self.lock_path):
            if not self.read_path.exists():
                return set()
            try:
                data = json.loads(self.read_path.read_text(encoding="utf-8"))
                ids = data.get("read_ids", []) if isinstance(data, dict) else []
                return {str(x) for x in ids if str(x).strip()}
            except Exception:
                return set()

    def mark_read(self, item_ids: Iterable[str], read: bool = True) -> Set[str]:
        cleaned = {str(x).strip() for x in item_ids if str(x).strip()}
        with cross_process_file_lock(self.lock_path):
            current: Set[str] = set()
            if self.read_path.exists():
                try:
                    data = json.loads(self.read_path.read_text(encoding="utf-8"))
                    current = {str(x) for x in data.get("read_ids", []) if str(x).strip()}
                except Exception:
                    current = set()
            if read:
                current.update(cleaned)
            else:
                current.difference_update(cleaned)
            trimmed = sorted(current)[-2000:]
            _atomic_write_json(
                self.read_path,
                {
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "read_ids": trimmed,
                },
            )
            return set(trimmed)

    @staticmethod
    def category_enabled(category: str, prefs: Dict[str, Any]) -> bool:
        if prefs.get("do_not_disturb"):
            return False
        cat = str(category or "").upper()
        if cat == "MILESTONE_COMPLETED":
            return bool(prefs.get("task_completed", True))
        if cat == "APPROVAL_REQUIRED":
            return bool(prefs.get("approval_required", True))
        if cat in ("TASK_FAILED", "TASK_BLOCKED", "SECURITY_WARNING", "QUOTA_EXHAUSTED"):
            return bool(prefs.get("critical_errors", True))
        return bool(prefs.get("routine_progress", False))

