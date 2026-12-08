from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.assistant.reminder_manager import ReminderManager
from core.control_room.chat_service import MiloChatService


def test_frozen_milo_fix_001_reminder_and_chat_contract(tmp_path: Path) -> None:
    """Independent frozen acceptance test for MILO-FIX-001 (immutable by model patches)."""
    rm = ReminderManager(tmp_path, tmp_path / "reminders.json")
    future_iso = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    rm.add_reminder("r-a", "Review Backup", future_iso)
    rm.add_reminder("r-b", "review   backup", future_iso)
    digest = rm.build_actionable_reminder_digest()
    assert isinstance(digest, dict)
    assert "summary" in digest

    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
    overview = svc.get_my_day_overview()
    assert isinstance(overview, dict)
