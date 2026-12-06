"""Trusted independent acceptance tests for Q2 Task 1: actionable daily task briefing & missing-data handling."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.assistant.executive_briefing import ExecutiveBriefingGenerator
from core.assistant.models import ObjectivePriority, ObjectiveStatus


def test_actionable_briefing_missing_data_honest_reporting(tmp_path: Path):
    gen = ExecutiveBriefingGenerator(workspace_root=tmp_path)
    soak = gen._read_soak_telemetry()
    assert soak["data_status"] == "MISSING"
    assert soak["run_id"] is None

    digest = gen.build_actionable_task_digest()
    assert digest["telemetry_status"] == "MISSING"
    assert "soak_telemetry" in digest["missing_sources"]
    assert "objectives" in digest["missing_sources"]
    assert digest["pending_tasks"] == []
    assert isinstance(digest["actionable_summary"], str) and len(digest["actionable_summary"]) > 0


def test_actionable_briefing_with_real_pending_objectives_and_reminders(tmp_path: Path):
    soak_file = tmp_path / "data" / "worker_jobs" / "soak_run_state.json"
    soak_file.parent.mkdir(parents=True, exist_ok=True)
    soak_file.write_text(
        json.dumps({"run_id": "RUN-Q2-REAL", "heartbeat_count": 42, "working_set_mb": 28.5, "completed": True}),
        encoding="utf-8",
    )

    gen = ExecutiveBriefingGenerator(workspace_root=tmp_path)
    soon = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    gen.obj_mgr.create_objective(
        objective_id="OBJ-LIVE-1",
        title="Verify Q2 pipeline delivery",
        description="Ship isolated staging deliverable",
        priority=ObjectivePriority.P0_CRITICAL,
        target_deadline=soon,
        context_tags=["q2", "dev"],
    )
    gen.obj_mgr.create_objective(
        objective_id="OBJ-DONE-1",
        title="Already finished task",
        description="Should not appear in pending tasks",
        priority=ObjectivePriority.P2_MEDIUM,
    )
    gen.obj_mgr.update_status("OBJ-DONE-1", ObjectiveStatus.COMPLETED)
    gen.rem_mgr.add_reminder(
        reminder_id="REM-1",
        title="Urgent Q2 check",
        target_deadline=soon,
        objective_id="OBJ-LIVE-1",
    )

    digest = gen.build_actionable_task_digest()
    assert digest["telemetry_status"] == "AVAILABLE"
    assert "soak_telemetry" not in digest["missing_sources"]
    assert len(digest["pending_tasks"]) == 1
    assert digest["pending_tasks"][0]["objective_id"] == "OBJ-LIVE-1"
    assert digest["urgent_reminders_count"] == 1
    assert "Verify Q2 pipeline delivery" in digest["actionable_summary"] or "1" in digest["actionable_summary"]
