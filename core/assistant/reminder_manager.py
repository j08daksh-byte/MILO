"""
Requirement 4: Deadline & Reminder Management.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..self_dev.gate import cross_process_file_lock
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
        self.lock_file = self.store_file.with_suffix(".lock")
        self._lock = threading.RLock()
        self._reminders: Dict[str, ReminderItem] = {}
        self.load()

    def _load_unlocked(self) -> None:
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

    def load(self) -> None:
        with self._lock, cross_process_file_lock(self.lock_file):
            self._load_unlocked()

    def _save_unlocked(self) -> None:
        data = {k: v.to_dict() for k, v in self._reminders.items()}
        _atomic_write_json(self.store_file, data)

    def save(self) -> None:
        with self._lock, cross_process_file_lock(self.lock_file):
            self._save_unlocked()

    @staticmethod
    def is_synthetic_title(title: str) -> bool:
        low = " ".join(str(title or "").lower().split())
        return (
            "synthetic" in low
            or "fixture" in low
            or low.startswith("milo-task")
            or low.startswith("test-")
        )

    def deduplicate_active_reminders(self, *, exclude_synthetic: bool = True) -> List[ReminderItem]:
        seen_keys = set()
        unique: List[ReminderItem] = []
        for r in self._reminders.values():
            if exclude_synthetic and self.is_synthetic_title(r.title):
                continue
            key = (" ".join(r.title.lower().split()), str(r.target_deadline or "")[:16])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            unique.append(r)
        return unique

    def add_reminder(
        self,
        reminder_id: str,
        title: str,
        target_deadline: str,
        objective_id: Optional[str] = None,
    ) -> ReminderItem:
        norm_key = (" ".join(str(title or "").lower().split()), str(target_deadline or "")[:16])
        for existing in self._reminders.values():
            ex_key = (" ".join(existing.title.lower().split()), str(existing.target_deadline or "")[:16])
            if ex_key == norm_key:
                self.evaluate_severity(existing)
                return existing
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

    def complete_reminder(self, reminder_id: str) -> Dict[str, Any]:
        """Mark a reminder done by archiving it to delivery history and removing it from active reminders."""
        rid = str(reminder_id or "").strip()
        with self._lock, cross_process_file_lock(self.lock_file):
            self._load_unlocked()
            item = self._reminders.pop(rid, None)
            if item is None:
                raise KeyError(f"Reminder '{rid}' not found.")
            item.notified = True
            self._save_unlocked()
            delivery_file = self.store_file.parent / "reminder_delivery_history.jsonl"
            delivery_file.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "delivery_id": f"DONE-{rid}",
                "reminder_id": rid,
                "title": item.title,
                "severity": item.severity.value,
                "target_deadline": item.target_deadline,
                "delivered_at": datetime.now(timezone.utc).isoformat(),
                "channel": "completed_by_founder",
            }
            with open(delivery_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            return {"completed": rid, "title": item.title}

    def delete_reminder(self, reminder_id: str) -> Dict[str, Any]:
        """Remove a reminder cleanly from active storage."""
        rid = str(reminder_id or "").strip()
        with self._lock, cross_process_file_lock(self.lock_file):
            self._load_unlocked()
            item = self._reminders.pop(rid, None)
            if item is None:
                raise KeyError(f"Reminder '{rid}' not found.")
            self._save_unlocked()
            return {"deleted": rid, "title": item.title}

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

    def _update_all_severities_unlocked(self, now: Optional[datetime] = None) -> List[ReminderItem]:
        for r in self._reminders.values():
            self.evaluate_severity(r, now=now)
        return list(self._reminders.values())

    def update_all_severities(self, now: Optional[datetime] = None) -> List[ReminderItem]:
        with self._lock, cross_process_file_lock(self.lock_file):
            items = self._update_all_severities_unlocked(now=now)
            self._save_unlocked()
            return items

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
        durably record delivery into reminder_delivery_history.jsonl and Control Room
        notification_inbox.jsonl (silent, local-only), and mark notified=True.
        Prevents duplicate deliveries across supervisor restarts.
        """
        with self._lock, cross_process_file_lock(self.lock_file):
            return self._deliver_due_reminders_unlocked(now=now)

    def _deliver_due_reminders_unlocked(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        self._load_unlocked()
        self._update_all_severities_unlocked(now=now)
        delivered: List[Dict[str, Any]] = []
        delivery_file = self.store_file.parent / "reminder_delivery_history.jsonl"
        delivery_file.parent.mkdir(parents=True, exist_ok=True)

        already_delivered_ids: set[str] = set()
        if delivery_file.exists():
            for line in delivery_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    if rec.get("reminder_id"):
                        already_delivered_ids.add(str(rec["reminder_id"]))
                except Exception:
                    continue

        from core.self_dev.attention import (
            AttentionCategory,
            AttentionSeverity,
            FounderAttentionItem,
            LocalNotificationAdapter,
        )

        adapter = LocalNotificationAdapter(
            inbox_path=str(self.workspace_root / "data" / "attention" / "notification_inbox.jsonl"),
            enable_windows_toast=False,
            enable_audio_beeps=False,
            workspace_root=self.workspace_root,
        )
        now_dt = now or datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()

        for item in self.deduplicate_active_reminders(exclude_synthetic=True):
            if item.reminder_id in already_delivered_ids:
                if not item.notified:
                    item.notified = True
                continue
            if item.severity in (ReminderSeverity.CRITICAL, ReminderSeverity.OVERDUE) and not item.notified:
                rec = {
                    "delivery_id": f"DELIV-{item.reminder_id}-{now_dt.strftime('%Y%m%d%H%M%S')}",
                    "reminder_id": item.reminder_id,
                    "title": item.title,
                    "severity": item.severity.value,
                    "target_deadline": item.target_deadline,
                    "delivered_at": now_iso,
                    "channel": "control_room_inbox",
                }
                with open(delivery_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
                already_delivered_ids.add(item.reminder_id)

                att_sev = (
                    AttentionSeverity.WARNING
                    if item.severity == ReminderSeverity.OVERDUE
                    else AttentionSeverity.INFO
                )
                att_item = FounderAttentionItem(
                    item_id=f"REM-{item.reminder_id}",
                    dedup_key=f"reminder:{item.reminder_id}",
                    category=AttentionCategory.MISSION_BRIEFING,
                    milestone_id=item.objective_id or "PERSONAL_REMINDER",
                    subtask_id=item.reminder_id,
                    severity=att_sev,
                    reason=f"Personal reminder ({item.severity.value}): {item.title}",
                    required_action=f"Deadline: {item.target_deadline}",
                    evidence_path=str(self.store_file),
                    created_at=now_iso,
                    updated_at=now_iso,
                )
                adapter.notify(att_item)

                item.notified = True
                delivered.append(rec)

        if delivered or any(r.notified for r in self._reminders.values()):
            self._save_unlocked()

        return delivered

    def build_actionable_reminder_digest(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Build a read-only digest of actionable unnotified reminders and invalid deadlines."""
        store_exists = self.store_file.exists()
        current_time = now or datetime.now(timezone.utc)

        overdue_entries: List[tuple[datetime, str]] = []
        critical_entries: List[tuple[datetime, str]] = []
        warning_entries: List[tuple[datetime, str]] = []
        invalid_deadline_ids: List[str] = []

        for item in self.deduplicate_active_reminders(exclude_synthetic=True):
            try:
                dl = datetime.fromisoformat(item.target_deadline.replace("Z", "+00:00"))
                if dl.tzinfo is None:
                    dl = dl.replace(tzinfo=timezone.utc)
            except Exception:
                invalid_deadline_ids.append(item.reminder_id)
                continue

            if item.notified is True:
                continue

            delta = (dl - current_time).total_seconds()
            if delta < 0:
                overdue_entries.append((dl, item.reminder_id))
            elif delta <= 7200:
                critical_entries.append((dl, item.reminder_id))
            elif delta <= 86400:
                warning_entries.append((dl, item.reminder_id))

        overdue_ids = [rid for _, rid in sorted(overdue_entries, key=lambda x: (x[0], x[1]))]
        critical_ids = [rid for _, rid in sorted(critical_entries, key=lambda x: (x[0], x[1]))]
        warning_ids = [rid for _, rid in sorted(warning_entries, key=lambda x: (x[0], x[1]))]
        invalid_deadline_ids = sorted(invalid_deadline_ids)

        dedup_items = self.deduplicate_active_reminders(exclude_synthetic=True)
        total_reminders = len(dedup_items)
        pending_count = len(overdue_ids) + len(critical_ids) + len(warning_ids)
        summary = (
            f"Reminders: {total_reminders} total, {pending_count} pending "
            f"({len(overdue_ids)} overdue, {len(critical_ids)} critical, {len(warning_ids)} warning), "
            f"{len(invalid_deadline_ids)} invalid."
        )

        return {
            "store_exists": store_exists,
            "total_reminders": total_reminders,
            "pending_count": pending_count,
            "overdue_ids": overdue_ids,
            "critical_ids": critical_ids,
            "warning_ids": warning_ids,
            "invalid_deadline_ids": invalid_deadline_ids,
            "summary": summary,
        }
