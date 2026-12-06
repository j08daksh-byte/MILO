"""Trusted independent acceptance tests for Q2 Task 1: ReminderManager actionable digest & invalid-deadline tracking."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.assistant.reminder_manager import ReminderManager


def test_reminder_digest_missing_store_honest_defaults(tmp_path: Path):
    mgr = ReminderManager(workspace_root=tmp_path)
    digest = mgr.build_actionable_reminder_digest()
    assert digest["store_exists"] is False
    assert digest["total_reminders"] == 0
    assert digest["pending_count"] == 0
    assert digest["overdue_ids"] == []
    assert digest["critical_ids"] == []
    assert digest["warning_ids"] == []
    assert digest["invalid_deadline_ids"] == []
    assert isinstance(digest["summary"], str) and len(digest["summary"]) > 0


def test_reminder_digest_classifies_due_notified_and_invalid_deadlines(tmp_path: Path):
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    mgr = ReminderManager(workspace_root=tmp_path)
    mgr.add_reminder("REM-OVERDUE", "Submit tax check", (now - timedelta(hours=2)).isoformat())
    mgr.add_reminder("REM-CRIT", "Prepare investor deck", (now + timedelta(hours=1)).isoformat())
    mgr.add_reminder("REM-WARN", "Sync weekly report", (now + timedelta(hours=12)).isoformat())
    r_done = mgr.add_reminder("REM-SENT", "Already notified alert", (now - timedelta(minutes=30)).isoformat())
    r_done.notified = True
    mgr.save()
    mgr.add_reminder("REM-BAD", "Corrupt deadline date", "not-a-valid-iso-date")

    digest = mgr.build_actionable_reminder_digest(now=now)
    assert digest["store_exists"] is True
    assert digest["total_reminders"] == 5
    assert digest["overdue_ids"] == ["REM-OVERDUE"]
    assert digest["critical_ids"] == ["REM-CRIT"]
    assert digest["warning_ids"] == ["REM-WARN"]
    assert digest["invalid_deadline_ids"] == ["REM-BAD"]
    # Overdue, critical, warning pending items exclude already notified alert
    assert digest["pending_count"] == 3
    assert "REM-SENT" not in digest["overdue_ids"]
    assert isinstance(digest["summary"], str) and len(digest["summary"]) > 0
