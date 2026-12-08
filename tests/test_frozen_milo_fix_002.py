from __future__ import annotations

from pathlib import Path

from core.control_room.chat_service import MiloChatService


def test_frozen_milo_fix_002_personal_grounding_contract(tmp_path: Path) -> None:
    """Independent frozen acceptance test for MILO-FIX-002 (immutable by model patches)."""
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
    records = svc._load_personal_records()
    assert isinstance(records, dict)
    assert "tasks" in records and "reminders" in records
