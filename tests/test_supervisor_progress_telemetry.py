"""
MILO Autonomous Supervisor Execution Progress & Telemetry Tests.

IDE/CTO-authored follow-up (distinct from staged #000003 proposal) verifying:
- Runtime elapsed vs active timing computation and explicit definitions
- Honest None representation when timing evidence is absent
- Crash/restart persistence via WorkerJobRegistry sealed receipts, TaskStore, and MilestoneSpec
- Serialized Bridge and Control Room consumer exposure
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.bridge.supervisor_bridge import query_milestone_progress
from core.control_room.service import ControlRoomService
from core.coordinator import MiloCoordinator
from core.self_dev.supervisor import (
    AutonomousDevSupervisor,
    MilestoneReport,
    MilestoneSpec,
    MilestoneState,
    SubtaskSpec,
    compute_milestone_timing,
)
from core.self_dev.worker_registry import (
    WorkerJobRecord,
    WorkerJobRegistry,
    WorkerJobState,
    compute_receipt_sha256,
)


def test_milestone_report_baseline():
    r = MilestoneReport(
        milestone_id="M-BASELINE",
        state=MilestoneState.COMPLETED,
        completed_subtasks=1,
        total_subtasks=1,
    )
    assert r.milestone_id == "M-BASELINE"
    assert r.elapsed_seconds is None
    assert r.active_seconds is None
    assert r.step_durations == {}


def test_runtime_timing_restart_persistence_and_consumer_serialization(tmp_path: Path):
    # Ensure config dir exists so MiloCoordinator/ControlRoomService operate cleanly in tmp_path
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    coord = MiloCoordinator(workspace_root=str(tmp_path))
    sup = AutonomousDevSupervisor(workspace_root=str(tmp_path), coordinator=coord)

    t0 = datetime(2026, 11, 30, 10, 0, 0, tzinfo=timezone.utc)
    spec = MilestoneSpec(
        milestone_id="MS-TELEMETRY-INTEG-1",
        title="Verify runtime telemetry and consumer serialization",
        approved=True,
        created_at=t0.isoformat(),
        subtasks=[
            SubtaskSpec(
                subtask_id="STEP-1-DET",
                title="Deterministic step",
                objective="Run deterministic check",
                execution_mode="deterministic",
            ),
            SubtaskSpec(
                subtask_id="STEP-2-WAIT",
                title="Pre-sealed durable worker step",
                objective="Collect verified durable worker timing",
                depends_on=["STEP-1-DET"],
                execution_mode="durable_worker",
                invocation_id="MS-TELEMETRY-INTEG-1:STEP-2-WAIT:att1",
                state=MilestoneState.WAITING_FOR_WORKER,
                attempt=1,
            ),
        ],
    )

    from core.task_store import TaskState
    coord.task_store.create_task(
        task_id="MS-TELEMETRY-INTEG-1:STEP-2-WAIT:att1",
        prompt="Collect verified durable worker timing",
    )
    coord.task_store.update_task_state("MS-TELEMETRY-INTEG-1:STEP-2-WAIT:att1", TaskState.RUNNING)

    # Create a durable worker record & SHA-256 sealed receipt representing 4.25s active work
    # after an artificial queue/pause gap (t0 -> t0+25s .. t0+29.25s) so elapsed > active.
    reg = WorkerJobRegistry(workspace_root=str(tmp_path))
    job, _ = reg.create_or_load_job(
        WorkerJobRecord(
            milestone_id="MS-TELEMETRY-INTEG-1",
            subtask_id="STEP-2-WAIT",
            invocation_id="MS-TELEMETRY-INTEG-1:STEP-2-WAIT:att1",
            run_nonce="NONCE-TEL-1",
            worker_type="subprocess_raw",
            execution_policy="READ_ONLY",
            state=WorkerJobState.RUNNING,
            created_at=(t0 + timedelta(seconds=24)).isoformat(),
            started_at=(t0 + timedelta(seconds=25)).isoformat(),
        )
    )
    receipt = {
        "invocation_id": job.invocation_id,
        "run_nonce": job.run_nonce,
        "milestone_id": job.milestone_id,
        "subtask_id": job.subtask_id,
        "status": "SUCCESS",
        "exit_code": 0,
        "duration_seconds": 4.25,
        "started_at": (t0 + timedelta(seconds=25)).isoformat(),
        "finished_at": (t0 + timedelta(seconds=29, milliseconds=250)).isoformat(),
        "model": "deterministic-subprocess",
        "response": "ok",
        "usage": {"usage_source": "zero_model"},
    }
    receipt["receipt_sha256"] = compute_receipt_sha256(receipt)
    reg.receipt_path_for(job.invocation_id).write_text(json.dumps(receipt), encoding="utf-8")

    # Persist spec directly so created_at stays anchored at t0 across simulated restart
    sup._save_milestone(spec)

    # Simulate supervisor restart with fresh coordinator & supervisor instances
    coord_restarted = MiloCoordinator(workspace_root=str(tmp_path))
    sup_restarted = AutonomousDevSupervisor(workspace_root=str(tmp_path), coordinator=coord_restarted)

    report = sup_restarted.run_milestone(
        "MS-TELEMETRY-INTEG-1",
        deterministic_handlers={"STEP-1-DET": lambda: {"ok": True}},
    )
    assert report.state == MilestoneState.COMPLETED
    assert report.completed_subtasks == 2
    assert report.step_durations["STEP-1-DET"] is not None
    assert report.step_durations["STEP-2-WAIT"] == 4.25
    assert report.active_seconds is not None
    assert report.elapsed_seconds is not None
    assert report.elapsed_seconds > report.active_seconds
    assert report.timing_metadata["step_sources"]["STEP-2-WAIT"] == "worker_receipt"
    assert "IDE/CTO-authored" in report.timing_metadata["authoring_provenance"]

    # Another fresh supervisor restart reading persisted state produces identical report
    sup_reload = AutonomousDevSupervisor(
        workspace_root=str(tmp_path),
        coordinator=MiloCoordinator(workspace_root=str(tmp_path)),
    )
    reloaded_report = sup_reload._build_report(sup_reload.load_milestone("MS-TELEMETRY-INTEG-1"))
    assert reloaded_report.to_dict() == report.to_dict()

    # Serialized Bridge consumer exposes timing faithfully
    bridge_payload = query_milestone_progress("MS-TELEMETRY-INTEG-1", workspace_root=tmp_path)
    assert bridge_payload is not None
    assert bridge_payload["elapsed_seconds"] == report.elapsed_seconds
    assert bridge_payload["active_seconds"] == report.active_seconds
    assert bridge_payload["step_durations"] == report.step_durations
    assert f"elapsed={report.elapsed_seconds}s" in bridge_payload["result_summary"]
    json.dumps(bridge_payload)

    # Serialized Control Room consumer exposes timing faithfully
    cr = ControlRoomService(workspace_root=str(tmp_path))
    missions = cr.list_missions()["missions"]
    matched = next(m for m in missions if m["milestone_id"] == "MS-TELEMETRY-INTEG-1")
    assert matched["elapsed_seconds"] == report.elapsed_seconds
    assert matched["active_seconds"] == report.active_seconds
    assert matched["step_durations"] == report.step_durations
    step2_tl = next(t for t in matched["timeline"] if t.get("subtask_id") == "STEP-2-WAIT")
    assert step2_tl["duration_seconds"] == 4.25
    assert step2_tl["timing_source"] == "worker_receipt"
    json.dumps(matched)


def test_missing_timing_represented_honestly_as_none(tmp_path: Path):
    # Legacy/uninstrumented milestone with blank timestamps and zero duration evidence
    ms = MilestoneSpec(
        milestone_id="MS-MISSING-TIMING",
        title="Legacy unmeasured milestone",
        approved=True,
        created_at="",
        updated_at="",
        state=MilestoneState.COMPLETED,
        subtasks=[
            SubtaskSpec(
                subtask_id="STEP-LEGACY",
                title="Uninstrumented step",
                objective="Legacy execution",
                state=MilestoneState.COMPLETED,
                evidence={"task_id": "T-LEGACY"},
            )
        ],
    )
    timing = compute_milestone_timing(ms, workspace_root=tmp_path)
    assert timing["elapsed_seconds"] is None
    assert timing["active_seconds"] is None
    assert timing["step_durations"] == {"STEP-LEGACY": None}
    assert timing["timing_metadata"]["step_sources"]["STEP-LEGACY"] == "missing"
    assert timing["timing_metadata"]["missing_steps"] == ["STEP-LEGACY"]
