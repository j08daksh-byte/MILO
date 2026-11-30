"""
Requirement 4: Deadline & Reminder Management.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import ReminderItem, ReminderSeverity

logger = logging.getLogger("milo.assistant.reminders")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".rem_", suffix=".tmp")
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


class ReminderManager:
    """Manages deadlines, alerts, and time-sensitive reminders with auto-escalation."""

    def __init__(self, workspace_root: Path, store_file: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.store_file = store_file or (self.workspace_root / "data" / "personal_assistant" / "reminders.json")
        self._reminders: Dict[str, ReminderItem] = {}
        self.load()

    def load(self) -> None:
        if not self.store_file.exists():
            self._reminders = {}
            return
        try:
            raw = json.loads(self.store_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._reminders = {k: ReminderItem.from_dict(v) for k, v in raw.items()}
        except Exception as e:
            logger.warning(f"Error loading reminders from {self.store_file}: {e}")
            self._reminders = {}

    def save(self) -> None:
        data = {k: v.to_dict() for k, v in self._reminders.items()}
        _atomic_write_json(self.store_file, data)

    def add_reminder(
        self,
        reminder_id: str,
        title: str,
        target_deadline: str,
        objective_id: Optional[str] = None,
    ) -> ReminderItem:
        item = ReminderItem(
            reminder_id=reminder_id,
            title=title,
            target_deadline=target_deadline,
            objective_id=objective_id,
        )
        self.evaluate_severity(item)
        self._reminders[reminder_id] = item
        self.save()
        return item

    def get_reminder(self, reminder_id: str) -> Optional[ReminderItem]:
        return self._reminders.get(reminder_id)

    def evaluate_severity(self, item: ReminderItem, now: Optional[datetime] = None) -> ReminderSeverity:
        current_time = now or datetime.now(timezone.utc)
        try:
            dl = datetime.fromisoformat(item.target_deadline.replace("Z", "+00:00"))
            if dl.tzinfo is None:
                dl = dl.replace(tzinfo=timezone.utc)
            delta = (dl - current_time).total_seconds()
            if delta < 0:
                item.severity = ReminderSeverity.OVERDUE
            elif delta <= 2 * 3600:  # <= 2 hours
                item.severity = ReminderSeverity.CRITICAL
            elif delta <= 24 * 3600:  # <= 24 hours
                item.severity = ReminderSeverity.WARNING
            else:
                item.severity = ReminderSeverity.INFO
        except Exception as e:
            logger.warning(f"Failed parsing deadline for reminder {item.reminder_id}: {e}")
            item.severity = ReminderSeverity.INFO
        return item.severity

    def update_all_severities(self, now: Optional[datetime] = None) -> List[ReminderItem]:
        for r in self._reminders.values():
            self.evaluate_severity(r, now=now)
        self.save()
        return list(self._reminders.values())

    def get_urgent_reminders(self) -> List[ReminderItem]:
        self.update_all_severities()
        urgent = [
            r for r in self._reminders.values()
            if r.severity in (ReminderSeverity.CRITICAL, ReminderSeverity.OVERDUE, ReminderSeverity.WARNING)
        ]
        return sorted(urgent, key=lambda x: (x.severity.value, x.target_deadline))

    def deliver_due_reminders(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """
        Check for urgent/overdue reminders that have not yet been notified,
        durably record delivery into reminder_delivery_history.jsonl, and mark notified=True.
        Prevents duplicate deliveries across supervisor restarts.
        """
        self.update_all_severities(now=now)
        delivered: List[Dict[str, Any]] = []
        delivery_file = self.store_file.parent / "reminder_delivery_history.jsonl"
        delivery_file.parent.mkdir(parents=True, exist_ok=True)

        for item in self._reminders.values():
            if item.severity in (ReminderSeverity.CRITICAL, ReminderSeverity.OVERDUE) and not item.notified:
                rec = {
                    "delivery_id": f"DELIV-{item.reminder_id}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
                    "reminder_id": item.reminder_id,
                    "title": item.title,
                    "severity": item.severity.value,
                    "target_deadline": item.target_deadline,
                    "delivered_at": datetime.now(timezone.utc).isoformat(),
                    "channel": "control_room_inbox",
                }
                with open(delivery_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
                item.notified = True
                delivered.append(rec)

        if delivered:
            self.save()

        return delivered
