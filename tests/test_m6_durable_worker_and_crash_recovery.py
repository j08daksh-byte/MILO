"""
Milestone 6 (M6) — Durable Cross-Process Worker Supervision & Real OS Crash Recovery Tests.

Covers:
1. Real separate OS process termination (`proc.kill()`) while detached worker is running,
   followed by fresh supervisor OS process recovery via (pid, creation_filetime) +
   WaitForSingleObject + sealed receipt -> automatic dependent verifier -> approval gate ->
   post-approval resumption with exactly 1 worker execution and 0 LLM tokens.
2. Crash windows:
   - Crash before external dispatch
   - Crash after dispatch before completion
   - Crash after receipt written before TaskStore/milestone commit
   - Crash during result persistence (corrupt/truncated receipt -> Case E UNKNOWN_OUTCOME)
3. Windows PID reuse protection via GetProcessTimes 64-bit creation FILETIME.
4. Case D (INTERRUPTED) vs Case E (consequential UNKNOWN_OUTCOME no silent retry).
5. Bounded local supervised runner pass (`scripts/run_milo_supervised_worker.py`).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

DEV_ROOT = Path(r"E:\MILO\dev_workspaces\dev_M2_6").resolve()
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.coordinator import MiloCoordinator
from core.council.economy import TokenQuotaEconomy
from core.council.telemetry import UsageLedger
from core.self_dev.attention import AttentionCategory, FounderAttentionQueue, ResolutionState
from core.self_dev.supervisor import (
    AutonomousDevSupervisor,
    MilestoneSpec,
    MilestoneState,
    SubtaskSpec,
)
from core.self_dev.worker_registry import (
    RecoveryClassification,
    WorkerJobRecord,
    WorkerJobRegistry,
    WorkerJobState,
    capture_process_identity,
    verify_process_alive,
)
from scripts.run_milo_supervised_worker import run_bounded_pass


def _write_worker_script(tmp_path: Path, delay_secs: float = 0.6) -> Path:
    worker = tmp_path / "safe_local_worker.py"
    worker.write_text(
        f"""import json, sys, time
from pathlib import Path

runs_log = Path({repr(str(tmp_path / "worker_runs.log"))})
artifact = Path({repr(str(tmp_path / "worker_artifact.txt"))})
with open(runs_log, "a", encoding="utf-8") as f:
    f.write("RUN\\n")
time.sleep({delay_secs})
artifact.write_text("durable-artifact-v1", encoding="utf-8")
print(json.dumps({{"status": "SUCCESS", "response": "worker-ok"}}))
""",
        encoding="utf-8",
    )
    return worker


def _write_supervisor_driver(tmp_path: Path, worker_script: Path) -> Path:
    driver = tmp_path / "disposable_supervisor.py"
    driver.write_text(
        f"""import json, sys
from pathlib import Path

DEV_ROOT = Path({repr(str(DEV_ROOT))})
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.coordinator import MiloCoordinator
from core.council.economy import TokenQuotaEconomy
from core.council.telemetry import UsageLedger
from core.self_dev.attention import FounderAttentionQueue
from core.self_dev.supervisor import AutonomousDevSupervisor, MilestoneSpec, SubtaskSpec

ws = Path({repr(str(tmp_path / "ws"))})
ws.mkdir(parents=True, exist_ok=True)
ledger = UsageLedger(ledger_path=str(ws / "usage.jsonl"))
econ = TokenQuotaEconomy(ledger=ledger)
queue = FounderAttentionQueue(workspace_root=str(ws))
coord = MiloCoordinator(workspace_root=str(ws), memory_dir=str(ws / "memory"), economy=econ)
sup = AutonomousDevSupervisor(workspace_root=str(ws), coordinator=coord, economy=econ, attention_queue=queue)

mode = sys.argv[1]
milestone_id = "MS-M6-OSCRASH"
worker_cmd = [sys.executable, {repr(str(worker_script))}]
verifier_log = Path({repr(str(tmp_path / "verifier_runs.log"))})
approved_log = Path({repr(str(tmp_path / "approved_runs.log"))})
artifact = Path({repr(str(tmp_path / "worker_artifact.txt"))})

def step_b():
    with open(verifier_log, "a", encoding="utf-8") as f:
        f.write("VERIFIED\\n")
    return {{"artifact_exists": artifact.exists()}}

def step_c():
    with open(approved_log, "a", encoding="utf-8") as f:
        f.write("APPLIED\\n")
    return {{"applied": True}}

handlers = {{"STEP-B": step_b, "STEP-C": step_c}}
verifiers = {{
    "STEP-A": lambda: artifact.exists() and artifact.read_text(encoding="utf-8") == "durable-artifact-v1",
    "STEP-B": lambda: verifier_log.exists(),
}}

if mode == "init_and_run":
    sup.submit_milestone(
        MilestoneSpec(
            milestone_id=milestone_id,
            title="Real OS Crash Proof Milestone",
            approved=True,
            subtasks=[
                SubtaskSpec(
                    subtask_id="STEP-A",
                    title="Detached durable worker",
                    objective="Generate artifact in external process",
                    execution_mode="durable_worker",
                    execution_policy="READ_ONLY",
                    worker_cmd=worker_cmd,
                    timeout=20.0,
                    max_retries=0,
                ),
                SubtaskSpec(
                    subtask_id="STEP-B",
                    title="Dependent verifier",
                    objective="Verify STEP-A output automatically",
                    depends_on=["STEP-A"],
                    execution_mode="deterministic",
                ),
                SubtaskSpec(
                    subtask_id="STEP-C",
                    title="Founder-gated final step",
                    objective="Finalize after founder approval",
                    depends_on=["STEP-B"],
                    execution_mode="deterministic",
                    requires_approval=True,
                    founder_approved=False,
                ),
            ],
        )
    )
    rep = sup.run_milestone(milestone_id, deterministic_handlers=handlers, verifiers=verifiers)
elif mode == "resume":
    rep = sup.run_milestone(milestone_id, deterministic_handlers=handlers, verifiers=verifiers)
elif mode == "approve_and_resume":
    sup.approve_subtask(milestone_id, "STEP-C", note="Founder approved STEP-C")
    rep = sup.run_milestone(milestone_id, deterministic_handlers=handlers, verifiers=verifiers)
else:
    raise ValueError(mode)

print(json.dumps({{
    "state": rep.state.value,
    "completed_subtasks": rep.completed_subtasks,
    "total_subtasks": rep.total_subtasks,
}}))
""",
        encoding="utf-8",
    )
    return driver


def test_real_separate_os_process_crash_recovery_and_continuation(tmp_path):
    """
    Phase 4 Real Separate OS Process Proof:
    1. Launch disposable supervisor OS process 1 -> dispatches detached test worker -> enters WAITING_FOR_WORKER.
    2. Kill supervisor OS process 1 while worker is STILL RUNNING (`sup1.kill()`).
    3. Start NEW supervisor OS process 2 -> reconnects via verified (pid, creation_filetime) +
       WaitForSingleObject -> collects receipt -> completes STEP-A & STEP-B -> stops at STEP-C AWAITING_APPROVAL.
    4. Restart NEW supervisor OS process 3 -> idempotent, zero duplicate alerts or work.
    5. Explicitly approve STEP-C and resume OS process 4 -> COMPLETED, exactly 1 worker run, 0 tokens.
    """
    worker_script = _write_worker_script(tmp_path, delay_secs=0.7)
    driver_script = _write_supervisor_driver(tmp_path, worker_script)
    ws = tmp_path / "ws"
    manifest_path = ws / "data" / "milestones" / "MS-M6-OSCRASH.json"
    runs_log = tmp_path / "worker_runs.log"

    # 1. Start OS Process 1 (disposable supervisor)
    sup_proc_1 = subprocess.Popen(
        [sys.executable, str(driver_script), "init_and_run"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    # Wait until milestone enters WAITING_FOR_WORKER AND detached worker has started
    deadline = time.monotonic() + 10.0
    entered_wait = False
    while time.monotonic() < deadline:
        if manifest_path.exists() and runs_log.exists():
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
                if data.get("state") == "WAITING_FOR_WORKER":
                    entered_wait = True
                    break
            except Exception:
                pass
        time.sleep(0.03)
    assert entered_wait, "Supervisor OS Process 1 never entered WAITING_FOR_WORKER"

    # 2. Terminate Supervisor OS Process 1 mid-flight while detached worker is running
    sup_proc_1.kill()
    sup_proc_1.wait(timeout=5.0)
    # Confirm receipt does not yet exist at moment of supervisor kill (worker still sleeping)
    receipt_path = ws / "data" / "worker_jobs" / "receipts" / "MS-M6-OSCRASH_STEP-A_att1.receipt.json"
    assert not receipt_path.exists()

    # 3. Start Supervisor OS Process 2 -> reconnects to live worker, waits without AI calls, runs STEP-B, blocks STEP-C
    proc2 = subprocess.run(
        [sys.executable, str(driver_script), "resume"],
        capture_output=True,
        text=True,
        timeout=20.0,
        check=True,
    )
    out2 = json.loads(proc2.stdout.strip().splitlines()[-1])
    assert out2["state"] == "AWAITING_APPROVAL"
    assert out2["completed_subtasks"] == 2

    # Verify exact single worker execution and single verifier execution
    assert runs_log.read_text(encoding="utf-8").splitlines() == ["RUN"]
    assert (tmp_path / "verifier_runs.log").read_text(encoding="utf-8").splitlines() == ["VERIFIED"]
    assert not (tmp_path / "approved_runs.log").exists()
    assert receipt_path.exists()

    # Verify registry persisted verified (pid, creation_filetime) + CASE_C / CASE_A metadata
    reg = WorkerJobRegistry(workspace_root=str(ws))
    job = reg.get_job("MS-M6-OSCRASH:STEP-A:att1")
    assert job is not None
    assert job.state == WorkerJobState.COMPLETED
    assert job.process_identity.get("verified") is True
    assert job.process_identity.get("creation_filetime") is not None

    # Verify ONE deduplicated approval notification
    queue = FounderAttentionQueue(workspace_root=str(ws))
    assert len(queue.list_items(category=AttentionCategory.APPROVAL_REQUIRED, resolution_state=ResolutionState.OPEN)) == 1
    assert len(queue.notifier.list_notifications()) == 1

    # 4. Restart OS Process 3 before approval -> preserves state cleanly, 0 duplicates
    proc3 = subprocess.run(
        [sys.executable, str(driver_script), "resume"],
        capture_output=True,
        text=True,
        timeout=15.0,
        check=True,
    )
    out3 = json.loads(proc3.stdout.strip().splitlines()[-1])
    assert out3["state"] == "AWAITING_APPROVAL"
    assert runs_log.read_text(encoding="utf-8").splitlines() == ["RUN"]
    assert len(queue.notifier.list_notifications()) == 1

    # 5. Explicitly approve STEP-C & run OS Process 4 -> COMPLETED once
    proc4 = subprocess.run(
        [sys.executable, str(driver_script), "approve_and_resume"],
        capture_output=True,
        text=True,
        timeout=15.0,
        check=True,
    )
    out4 = json.loads(proc4.stdout.strip().splitlines()[-1])
    assert out4["state"] == "COMPLETED"
    assert out4["completed_subtasks"] == 3
    assert runs_log.read_text(encoding="utf-8").splitlines() == ["RUN"]
    assert (tmp_path / "verifier_runs.log").read_text(encoding="utf-8").splitlines() == ["VERIFIED"]
    assert (tmp_path / "approved_runs.log").read_text(encoding="utf-8").splitlines() == ["APPLIED"]

    # Zero model tokens consumed
    ledger = UsageLedger(ledger_path=str(ws / "usage.jsonl"))
    assert sum(e.total_tokens for e in ledger.list_entries()) == 0


def test_crash_windows_before_dispatch_after_receipt_and_corrupt_receipt(tmp_path):
    """
    Tests:
    - Crash before dispatch (manifest RUNNING, no WorkerJobRecord) -> dispatches cleanly once.
    - Crash after receipt written before TaskStore/milestone commit -> Case A recovers without re-dispatch.
    - Crash during result persistence (corrupt/truncated receipt) -> Case E UNKNOWN_OUTCOME, BLOCKED, no retry.
    """
    worker_script = _write_worker_script(tmp_path, delay_secs=0.05)

    # A) Crash BEFORE dispatch
    ws1 = tmp_path / "ws_before"
    coord1 = MiloCoordinator(workspace_root=str(ws1), memory_dir=str(ws1 / "memory"))
    sup1 = AutonomousDevSupervisor(workspace_root=str(ws1), coordinator=coord1)
    ms_before = MilestoneSpec(
        milestone_id="MS-CRASH-BEFORE",
        title="Crash before dispatch",
        approved=True,
        state=MilestoneState.RUNNING,
        subtasks=[
            SubtaskSpec(
                subtask_id="W1",
                title="Run worker",
                objective="Test before dispatch",
                execution_mode="durable_worker",
                worker_cmd=[sys.executable, str(worker_script)],
                state=MilestoneState.RUNNING,
                attempt=1,
                invocation_id="MS-CRASH-BEFORE:W1:att1",
            )
        ],
    )
    sup1.submit_milestone(ms_before)
    # Restore simulated crashed RUNNING state prior to dispatch (submit_milestone sets QUEUED)
    ms_before.state = MilestoneState.RUNNING
    ms_before.subtasks[0].state = MilestoneState.RUNNING
    sup1._save_milestone(ms_before)

    rep_before = sup1.run_milestone("MS-CRASH-BEFORE")
    assert rep_before.state == MilestoneState.COMPLETED
    assert (tmp_path / "worker_runs.log").read_text(encoding="utf-8").splitlines() == ["RUN"]

    # B) Crash AFTER receipt written, BEFORE TaskStore commit
    ws2 = tmp_path / "ws_after_receipt"
    coord2 = MiloCoordinator(workspace_root=str(ws2), memory_dir=str(ws2 / "memory"))
    sup2 = AutonomousDevSupervisor(workspace_root=str(ws2), coordinator=coord2)
    inv_b = "MS-AFTER-RECEIPT:W1:att1"
    nonce_b = uuid.uuid4().hex
    coord2.task_store.create_task(inv_b, "after receipt", metadata={"awaiting_worker": True, "durable_worker": True})
    coord2.task_store.update_task_state(inv_b, coord2.task_store.get_task(inv_b).state.RUNNING)
    rpath_b = coord2.worker_job_registry.receipt_path_for(inv_b)
    coord2.worker_job_registry.create_or_load_job(
        WorkerJobRecord(
            milestone_id="MS-AFTER-RECEIPT",
            subtask_id="W1",
            invocation_id=inv_b,
            run_nonce=nonce_b,
            worker_type="subprocess_raw",
            execution_policy="READ_ONLY",
            state=WorkerJobState.RUNNING,
            receipt_path=str(rpath_b),
        )
    )
    WorkerJobRegistry.write_receipt(
        rpath_b,
        {
            "invocation_id": inv_b,
            "run_nonce": nonce_b,
            "status": "SUCCESS",
            "exit_code": 0,
            "response": "pre-committed-receipt",
            "usage": {"usage_source": "zero_model"},
            "finished_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    sup2.submit_milestone(
        MilestoneSpec(
            milestone_id="MS-AFTER-RECEIPT",
            title="After receipt",
            approved=True,
            subtasks=[
                SubtaskSpec(
                    subtask_id="W1",
                    title="Collect receipt",
                    objective="Recover receipt without re-dispatch",
                    execution_mode="durable_worker",
                    worker_cmd=[sys.executable, str(worker_script)],
                    attempt=1,
                    invocation_id=inv_b,
                    state=MilestoneState.WAITING_FOR_WORKER,
                )
            ],
        )
    )
    rep_after = sup2.run_milestone("MS-AFTER-RECEIPT")
    assert rep_after.state == MilestoneState.COMPLETED
    # Worker did NOT run a second time!
    assert (tmp_path / "worker_runs.log").read_text(encoding="utf-8").splitlines() == ["RUN"]
    assert coord2.task_store.get_task(inv_b).state.value == "COMPLETED"

    # C) Crash DURING result persistence (corrupt/truncated receipt) -> Case E UNKNOWN_OUTCOME, BLOCKED, no retry
    ws3 = tmp_path / "ws_corrupt"
    queue3 = FounderAttentionQueue(workspace_root=str(ws3))
    coord3 = MiloCoordinator(workspace_root=str(ws3), memory_dir=str(ws3 / "memory"))
    sup3 = AutonomousDevSupervisor(workspace_root=str(ws3), coordinator=coord3, attention_queue=queue3)
    inv_c = "MS-CORRUPT:W1:att1"
    rpath_c = coord3.worker_job_registry.receipt_path_for(inv_c)
    coord3.task_store.create_task(inv_c, "corrupt", metadata={"awaiting_worker": True, "durable_worker": True})
    coord3.task_store.update_task_state(inv_c, coord3.task_store.get_task(inv_c).state.RUNNING)
    coord3.worker_job_registry.create_or_load_job(
        WorkerJobRecord(
            milestone_id="MS-CORRUPT",
            subtask_id="W1",
            invocation_id=inv_c,
            run_nonce=uuid.uuid4().hex,
            worker_type="subprocess_raw",
            execution_policy="TOOL_AUTHORIZED",
            consequential=True,
            state=WorkerJobState.RUNNING,
            receipt_path=str(rpath_c),
        )
    )
    rpath_c.write_text('{"invocation_id": "truncated', encoding="utf-8")
    sup3.submit_milestone(
        MilestoneSpec(
            milestone_id="MS-CORRUPT",
            title="Corrupt receipt test",
            approved=True,
            subtasks=[
                SubtaskSpec(
                    subtask_id="W1",
                    title="Recover corrupt receipt",
                    objective="Must block on ambiguous outcome",
                    execution_mode="durable_worker",
                    consequential=True,
                    max_retries=2,
                    attempt=1,
                    invocation_id=inv_c,
                    state=MilestoneState.WAITING_FOR_WORKER,
                )
            ],
        )
    )
    rep_corrupt = sup3.run_milestone("MS-CORRUPT")
    assert rep_corrupt.state == MilestoneState.BLOCKED
    job_c = coord3.worker_job_registry.get_job(inv_c)
    assert job_c.state == WorkerJobState.UNKNOWN_OUTCOME
    assert job_c.retry_eligible is False
    assert job_c.recovery_classification == RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME.value
    assert len(queue3.list_items(category=AttentionCategory.TASK_BLOCKED)) == 1
    assert (tmp_path / "worker_runs.log").read_text(encoding="utf-8").splitlines() == ["RUN"]


def test_pid_reuse_spoof_rejected_and_dead_consequential_case_e(tmp_path):
    """
    1. Live PID with mismatched creation_filetime (simulating Windows PID reuse) MUST return False.
    2. Dead consequential worker without receipt classifies as CASE_E_AMBIGUOUS_OUTCOME (no silent retry).
    3. Dead non-consequential worker without receipt classifies as CASE_D_DEAD_NO_RECEIPT (INTERRUPTED).
    """
    real_ident = capture_process_identity(os.getpid())
    assert real_ident["verified"] is True
    assert verify_process_alive(real_ident) is True

    spoofed_pid_reuse = dict(real_ident, creation_filetime=(real_ident["creation_filetime"] or 999) + 1)
    assert verify_process_alive(spoofed_pid_reuse) is False

    reg = WorkerJobRegistry(workspace_root=str(tmp_path))
    reg.create_or_load_job(
        WorkerJobRecord(
            milestone_id="MS-ID",
            subtask_id="CONSEQ",
            invocation_id="MS-ID:CONSEQ:att1",
            run_nonce="n1",
            worker_type="agy_cli",
            execution_policy="TOOL_AUTHORIZED",
            consequential=True,
            process_identity=spoofed_pid_reuse,
            state=WorkerJobState.RUNNING,
        )
    )
    cls_e, _, _ = reg.classify_recovery("MS-ID:CONSEQ:att1")
    assert cls_e == RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME

    reg.create_or_load_job(
        WorkerJobRecord(
            milestone_id="MS-ID",
            subtask_id="RO",
            invocation_id="MS-ID:RO:att1",
            run_nonce="n2",
            worker_type="agy_cli",
            execution_policy="READ_ONLY",
            consequential=False,
            process_identity=spoofed_pid_reuse,
            state=WorkerJobState.RUNNING,
        )
    )
    cls_d, _, _ = reg.classify_recovery("MS-ID:RO:att1")
    assert cls_d == RecoveryClassification.CASE_D_DEAD_NO_RECEIPT


def test_bounded_local_supervised_runner_processes_only_eligible_milestones(tmp_path):
    """scripts/run_milo_supervised_worker.py runs QUEUED approved milestones and skips AWAITING_APPROVAL/BLOCKED."""
    coord = MiloCoordinator(workspace_root=str(tmp_path), memory_dir=str(tmp_path / "memory"))
    sup = AutonomousDevSupervisor(workspace_root=str(tmp_path), coordinator=coord)

    # 1. AWAITING_APPROVAL milestone (must be skipped)
    sup.submit_milestone(
        MilestoneSpec(
            milestone_id="MS-SKIP-APPR",
            title="Blocked approval",
            approved=True,
            subtasks=[SubtaskSpec(subtask_id="S1", title="Wait", objective="Wait", requires_approval=True)],
        )
    )
    sup.run_milestone("MS-SKIP-APPR")

    # 2. Eligible QUEUED deterministic milestone (test_cmd succeeds with exit code 0)
    sup.submit_milestone(
        MilestoneSpec(
            milestone_id="MS-RUN-ELIGIBLE",
            title="Runnable deterministic",
            approved=True,
            subtasks=[
                SubtaskSpec(
                    subtask_id="S1",
                    title="Check python version",
                    objective="Verify python runs",
                    execution_mode="durable_worker",
                    execution_policy="READ_ONLY",
                    worker_cmd=[sys.executable, "-c", 'print(\'{"status":"SUCCESS","response":"ok"}\')'],
                )
            ],
        )
    )

    summary = run_bounded_pass(workspace_root=tmp_path, max_cycles=1, poll_interval_seconds=0.25)
    ran_ids = [p["milestone_id"] for p in summary["processed"]]
    assert ran_ids == ["MS-RUN-ELIGIBLE"]
    assert sup.load_milestone("MS-RUN-ELIGIBLE").state == MilestoneState.COMPLETED
    assert sup.load_milestone("MS-SKIP-APPR").state == MilestoneState.AWAITING_APPROVAL

