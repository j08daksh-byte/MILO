"""Frozen independent acceptance test for UDEV2-TASK-1: connect reminder & priority digests to ExecutiveBriefingGenerator."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.assistant.executive_briefing import ExecutiveBriefingGenerator
from core.assistant.models import ObjectivePriority


def test_executive_briefing_connects_reminder_and_priority_digests(tmp_path: Path) -> None:
    gen = ExecutiveBriefingGenerator(workspace_root=tmp_path)
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)

    gen.obj_mgr.create_objective(
        "OBJ-UDEV2-1",
        "Verify integrated briefing",
        "Ensure ExecutiveBriefingGenerator connects both digests",
        priority=ObjectivePriority.P0_CRITICAL,
        target_deadline=(now + timedelta(hours=2)).isoformat(),
    )
    gen.rem_mgr.add_reminder(
        "REM-UDEV2-1",
        "Check staged diffs",
        (now + timedelta(minutes=45)).isoformat(),
    )

    section = gen.build_integrated_digest_section(now=now)
    assert section["reminder_digest"]["pending_count"] == 1
    assert "REM-UDEV2-1" in section["reminder_digest"]["critical_ids"]
    assert section["priority_briefing"]["total_active"] == 1
    assert section["priority_briefing"]["top_tasks"][0]["objective_id"] == "OBJ-UDEV2-1"
    assert isinstance(section["summary"], str) and len(section["summary"]) > 0
