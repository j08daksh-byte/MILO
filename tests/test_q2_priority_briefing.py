"""Trusted independent acceptance tests for Q2 Task 2: TaskPrioritizer daily briefing & deadline validation."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.assistant.models import DetectedBlocker, BlockerType, ObjectivePriority, ObjectiveStatus, PersonalObjective
from core.assistant.task_prioritizer import TaskPrioritizer


def test_daily_priority_briefing_empty_input_handled_cleanly(tmp_path: Path):
    tp = TaskPrioritizer(workspace_root=tmp_path)
    briefing = tp.build_daily_priority_briefing([])
    assert briefing["total_active"] == 0
    assert briefing["top_tasks"] == []
    assert briefing["blocked_tasks"] == []
    assert briefing["missing_deadline_ids"] == []
    assert briefing["invalid_deadline_ids"] == []
    assert isinstance(briefing["summary"], str) and len(briefing["summary"]) > 0


def test_daily_priority_briefing_ranks_active_tracks_missing_invalid_and_blocked(tmp_path: Path):
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    tp = TaskPrioritizer(workspace_root=tmp_path)
    objectives = [
        PersonalObjective(
            objective_id="OBJ-URGENT",
            title="Ship Q2 Staging",
            description="Deliver stage bundle",
            priority=ObjectivePriority.P0_CRITICAL,
            status=ObjectiveStatus.ACTIVE,
            target_deadline=(now + timedelta(hours=4)).isoformat(),
        ),
        PersonalObjective(
            objective_id="OBJ-NODATE",
            title="Clean backlog",
            description="No deadline assigned",
            priority=ObjectivePriority.P2_MEDIUM,
            status=ObjectiveStatus.ACTIVE,
            target_deadline=None,
        ),
        PersonalObjective(
            objective_id="OBJ-BADDATE",
            title="Fix legacy entry",
            description="Malformed deadline",
            priority=ObjectivePriority.P1_HIGH,
            status=ObjectiveStatus.ACTIVE,
            target_deadline="bad-iso-timestamp",
        ),
        PersonalObjective(
            objective_id="OBJ-BLOCKED",
            title="Wait on external approval",
            description="Blocked upstream",
            priority=ObjectivePriority.P1_HIGH,
            status=ObjectiveStatus.BLOCKED,
            target_deadline=(now + timedelta(hours=10)).isoformat(),
        ),
        PersonalObjective(
            objective_id="OBJ-DONE",
            title="Completed milestone",
            description="Ignore",
            priority=ObjectivePriority.P0_CRITICAL,
            status=ObjectiveStatus.COMPLETED,
        ),
    ]
    blockers = [
        DetectedBlocker(
            blocker_id="BLK-1",
            blocker_type=BlockerType.DEPENDENCY_BLOCKED,
            target_id="OBJ-BLOCKED",
            headline="Blocked by upstream dep",
            description="Waiting",
            remediation_advice="Resolve dep",
        )
    ]

    briefing = tp.build_daily_priority_briefing(objectives, blockers=blockers, now=now)
    assert briefing["total_active"] == 4
    assert briefing["top_tasks"][0]["objective_id"] == "OBJ-URGENT"
    assert [b["objective_id"] for b in briefing["blocked_tasks"]] == ["OBJ-BLOCKED"]
    assert briefing["missing_deadline_ids"] == ["OBJ-NODATE"]
    assert briefing["invalid_deadline_ids"] == ["OBJ-BADDATE"]
    assert "Ship Q2 Staging" in briefing["summary"]
