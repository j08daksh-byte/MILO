from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.assistant.reminder_manager import ReminderManager
from core.assistant.scheduler import ScheduledReminderDeliveryWorker
from core.control_room.service import ControlRoomService


def test_reminder_lifecycle_scheduling_overdue_restart_dedup_and_inbox(tmp_path: Path) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    overdue_dl = (now - timedelta(minutes=15)).isoformat()
    due_soon_dl = (now + timedelta(minutes=30)).isoformat()
    future_dl = (now + timedelta(days=2)).isoformat()

    # 1. Persist reminders across a separate manager instance (like chat_service)
    writer = ReminderManager(tmp_path)
    writer.add_reminder("REM-OVERDUE", "Submit tax check", overdue_dl)
    writer.add_reminder("REM-DUE", "Join CTO sync", due_soon_dl)
    writer.add_reminder("REM-FUTURE", "Quarterly planning", future_dl)

    # 2. Scheduler worker ticks (overdue recovery + due delivery) without duplicating or playing audio
    worker = ScheduledReminderDeliveryWorker(ReminderManager(tmp_path), interval_seconds=1.0)
    delivered = worker.tick(now=now)
    delivered_ids = {d["reminder_id"] for d in delivered}
    assert delivered_ids == {"REM-OVERDUE", "REM-DUE"}

    # 3. Verify silent local-only inbox persistence (no audio/toast)
    inbox_path = tmp_path / "data" / "attention" / "notification_inbox.jsonl"
    assert inbox_path.exists()
    inbox_records = [json.loads(line) for line in inbox_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rem_records = [r for r in inbox_records if str(r.get("item_id", "")).startswith("REM-")]
    assert len(rem_records) == 2
    assert all(r.get("audio_alert_triggered") is False for r in rem_records)
    assert all(r.get("delivered_desktop") is False for r in rem_records)

    # 4. Restart persistence & duplicate prevention: new ReminderManager + worker must NOT re-deliver
    worker_restarted = ScheduledReminderDeliveryWorker(ReminderManager(tmp_path), interval_seconds=1.0)
    delivered_again = worker_restarted.tick(now=now + timedelta(minutes=5))
    assert delivered_again == []

    # Even if reminders.json lost notified=True, reminder_delivery_history.jsonl prevents duplicate delivery
    rem_mgr_tamper = ReminderManager(tmp_path)
    rem_mgr_tamper._reminders["REM-OVERDUE"].notified = False
    rem_mgr_tamper.save()
    assert ScheduledReminderDeliveryWorker(ReminderManager(tmp_path)).tick(now=now + timedelta(minutes=6)) == []

    # 5. Control Room inbox surfaces both delivered alerts and scheduled personal reminders
    svc = ControlRoomService(workspace_root=tmp_path)
    inbox_snapshot = svc.list_notifications()
    alert_titles = " ".join(a.get("title", "") for a in inbox_snapshot["alerts"])
    assert "Submit tax check" in alert_titles
    assert "Join CTO sync" in alert_titles
    personal_ids = {r["reminder_id"] for r in inbox_snapshot["personal_reminders"]}
    assert personal_ids == {"REM-OVERDUE", "REM-DUE", "REM-FUTURE"}
