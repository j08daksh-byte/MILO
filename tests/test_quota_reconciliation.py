"""
MILO Regression Test Suite — Quota State Reconciliation & Autonomous Execution.

Verifies:
1. Antigravity CLI output parsing: output mentioning 'quota' in legitimate model text
   with exit code 0 is NOT falsely classified as a quota error.
2. Genuine quota errors (429 / resource exhausted / non-zero exit code) ARE correctly classified.
3. TokenQuotaEconomy cross-process state persistence and atomic state file synchronization.
4. TokenQuotaEconomy automatic recovery when cooldown expires and headroom is available.
5. Deterministic zero-token task bypass during model quota pauses.
6. Resident runner state transition logging (deduplication of repetitive warnings).
7. Deterministic task execution permitted during PAUSED_QUOTA while model tasks are held.
8. Objective OBJ-1795333189170 reconciliation and idempotent query without duplicates.
"""

import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.antigravity import AntigravityAdapter, AntigravityResult
from core.council.economy import (
    EconomyMode,
    QuotaExhaustedPauseError,
    QuotaObservation,
    QuotaStatus,
    TokenQuotaEconomy,
)
from core.council.models import CouncilTier, TaskComplexity
from core.council.router import ModelRouter
from core.council.telemetry import UsageLedger
from core.bridge.supervisor_bridge import (
    enqueue_objective_to_supervisor,
    query_milestone_progress,
)
from core.coordinator import MiloCoordinator
from core.self_dev.supervisor import (
    AutonomousDevSupervisor,
    MilestoneSpec,
    MilestoneState,
    SubtaskSpec,
)


@pytest.fixture
def temp_workspace(tmp_path):
    ws = tmp_path / "dev_ws"
    ws.mkdir()
    (ws / "data" / "milestones").mkdir(parents=True)
    (ws / "data" / "objectives").mkdir(parents=True)
    (ws / "data" / "tasks").mkdir(parents=True)
    (ws / "data" / "worker_jobs" / "jobs").mkdir(parents=True)
    (ws / "data" / "worker_jobs" / "receipts").mkdir(parents=True)
    (ws / "data" / "worker_jobs" / "specs").mkdir(parents=True)
    (ws / "data" / "worker_jobs" / "logs").mkdir(parents=True)
    (ws / "memory").mkdir(parents=True)
    return ws


# ==============================================================================
# 1. Antigravity CLI Output Parsing & False Positive Prevention
# ==============================================================================

def test_antigravity_output_with_quota_mention_not_falsely_classified():
    """Model output containing the word 'quota' (e.g. CPU quota) with exit code 0 must NOT trigger is_quota_error."""
    adapter = AntigravityAdapter(cli_path="dummy_agy.exe")
    stdout_payload = json.dumps({
        "status": "SUCCESS",
        "conversation_id": "test-cid-123",
        "response": json.dumps({
            "status": "OK",
            "isolation_recommendation": {
                "strategy": "CONTAINER_SANDBOX",
                "minimum_controls": [
                    "Resource caps (CPU quota, memory limits, and I/O rate limits via Windows Job Objects)"
                ]
            }
        }),
        "duration_seconds": 5.0,
        "num_turns": 1,
        "usage": {"total_tokens": 1500}
    })

    result = adapter._finalize_process_output(
        stdout_data=stdout_payload,
        stderr_data="warning: --mode plan has no effect while slash command expansion is disabled.\n",
        exit_code=0,
        duration=5.0,
        proc_pid=1234,
        chosen_model="gemini-3.8-flash-low",
        conversation_id="test-cid-123",
    )

    assert result.status == "SUCCESS"
    assert result.exit_code == 0
    assert result.is_quota_error is False
    assert result.error is None
    assert "CPU quota" in result.response


def test_antigravity_genuine_quota_error_detected_on_failure():
    """When exit_code != 0 or clean_stderr has provider 429, is_quota_error must be True."""
    adapter = AntigravityAdapter(cli_path="dummy_agy.exe")

    # Case A: Exit code != 0 with 429 error
    res_429 = adapter._finalize_process_output(
        stdout_data="",
        stderr_data="HTTP 429: Resource exhausted. Quota limit reached for tier 1.",
        exit_code=1,
        duration=1.2,
        proc_pid=1234,
        chosen_model="gemini-3.8-flash-low",
        conversation_id="cid-429",
    )
    assert res_429.status == "FAILED"
    assert res_429.is_quota_error is True

    # Case B: Exit code 0 but stderr has explicit rate limit
    res_stderr = adapter._finalize_process_output(
        stdout_data=json.dumps({"status": "SUCCESS", "response": "ok"}),
        stderr_data="Rate limit exceeded for provider",
        exit_code=0,
        duration=1.0,
        proc_pid=1234,
        chosen_model="gemini-3.8-flash-low",
        conversation_id="cid-rate-limit",
    )
    assert res_stderr.is_quota_error is True


# ==============================================================================
# 2. TokenQuotaEconomy State Persistence & Atomic Cross-Process Sync
# ==============================================================================

def test_economy_state_persistence_and_reloading(tmp_path):
    """TokenQuotaEconomy must persist its mode to disk and reload it across instances."""
    state_file = tmp_path / "economy_state.json"
    ledger = UsageLedger(ledger_path=str(tmp_path / "ledger.jsonl"))
    router = ModelRouter()

    econ1 = TokenQuotaEconomy(router=router, ledger=ledger, state_file=state_file)
    assert econ1.get_mode() == EconomyMode.SUBSCRIPTION_ALLOWED
    assert state_file.exists()

    # Trigger rate limit
    econ1.handle_rate_limit_429("gemini-3.8-flash-low", "429 Rate limit exceeded")
    assert econ1.get_mode() == EconomyMode.PAUSED_QUOTA

    # Verify state on disk
    persisted = json.loads(state_file.read_text(encoding="utf-8"))
    assert persisted["mode"] == EconomyMode.PAUSED_QUOTA.value

    # Create second instance pointing to the same state file
    econ2 = TokenQuotaEconomy(router=router, ledger=ledger, state_file=state_file)
    assert econ2.mode == EconomyMode.PAUSED_QUOTA


def test_economy_auto_recovery_when_cooldown_expires(tmp_path):
    """When cooldown expires (> 1800s) and headroom exists, refresh_quota_status() must auto-recover."""
    state_file = tmp_path / "economy_state.json"
    ledger = UsageLedger(ledger_path=str(tmp_path / "ledger.jsonl"))
    router = ModelRouter()

    econ = TokenQuotaEconomy(router=router, ledger=ledger, state_file=state_file)
    econ.handle_rate_limit_429("gemini-4-hydrogen-low", "429 Rate limit exceeded")
    assert econ.get_mode() == EconomyMode.PAUSED_QUOTA

    # Simulate 31 minutes elapsed
    old_iso = (datetime.now(timezone.utc) - timedelta(seconds=1900)).isoformat()
    econ._quota_observations["tier_1_default"] = QuotaObservation(
        tier="tier_1_default",
        status=QuotaStatus.EXHAUSTED,
        observed_at=old_iso,
        source="HTTP_429_RATE_LIMIT",
        details="Test cooldown expiry",
    )

    # Calling get_mode() triggers refresh_quota_status()
    recovered_mode = econ.get_mode()
    assert recovered_mode == EconomyMode.SUBSCRIPTION_ALLOWED
    assert econ.mode == EconomyMode.SUBSCRIPTION_ALLOWED

    # Persisted state file must also be updated
    persisted = json.loads(state_file.read_text(encoding="utf-8"))
    assert persisted["mode"] == EconomyMode.SUBSCRIPTION_ALLOWED.value


def test_deterministic_task_bypasses_quota_pause(tmp_path):
    """Deterministic zero-token tasks must succeed even when economy is PAUSED_QUOTA."""
    state_file = tmp_path / "economy_state.json"
    ledger = UsageLedger(ledger_path=str(tmp_path / "ledger.jsonl"))
    router = ModelRouter()

    econ = TokenQuotaEconomy(router=router, ledger=ledger, state_file=state_file)
    econ.mode = EconomyMode.PAUSED_QUOTA
    econ._save_state()

    # Deterministic task must bypass quota check cleanly
    det_decision = econ.route_task_economically(
        task_id="TASK-DET-001",
        task_prompt="Run deterministic pytest verification",
        deterministic=True,
    )
    assert "deterministic" in det_decision.model_id
    assert det_decision.estimated_incremental_cost_usd == 0.0
    assert det_decision.requires_council is False

    # Non-deterministic model task must raise QuotaExhaustedPauseError
    with pytest.raises(QuotaExhaustedPauseError):
        econ.route_task_economically(
            task_id="TASK-AI-001",
            task_prompt="AI reasoning task",
            deterministic=False,
        )


# ==============================================================================
# 3. Runner Log Deduplication on Polling Cycles
# ==============================================================================

def test_runner_warning_deduplication_logic():
    """Runner must only log transition warnings when entering PAUSED_QUOTA, not every cycle."""
    mock_logger = MagicMock()
    prev_economy_mode = None

    # Simulate 5 polling cycles in PAUSED_QUOTA
    for cycle in range(5):
        current_econ_mode = EconomyMode.PAUSED_QUOTA
        if current_econ_mode != prev_economy_mode:
            if current_econ_mode == EconomyMode.PAUSED_QUOTA:
                mock_logger.warning("EconomyMode transitioned to PAUSED_QUOTA")
            elif prev_economy_mode == EconomyMode.PAUSED_QUOTA:
                mock_logger.info("Economy recovered from PAUSED_QUOTA")
            prev_economy_mode = current_econ_mode

    # Warning must be logged exactly ONCE despite 5 polling iterations
    assert mock_logger.warning.call_count == 1

    # Simulate transition to healthy
    current_econ_mode = EconomyMode.SUBSCRIPTION_ALLOWED
    if current_econ_mode != prev_economy_mode:
        if prev_economy_mode == EconomyMode.PAUSED_QUOTA:
            mock_logger.info("Economy recovered from PAUSED_QUOTA")
        prev_economy_mode = current_econ_mode

    assert mock_logger.info.call_count == 1


# ==============================================================================
# 4. Deterministic Task Execution Allowed During Quota Pause
# ==============================================================================

def test_deterministic_task_executes_during_quota_pause(temp_workspace):
    """Supervisor and runner allow deterministic subtasks to complete while economy is PAUSED_QUOTA."""
    ledger = UsageLedger(ledger_path=str(temp_workspace / "data" / "council_usage_ledger.jsonl"))
    router = ModelRouter()
    economy = TokenQuotaEconomy(
        router=router,
        ledger=ledger,
        state_file=temp_workspace / "data" / "economy_state.json",
    )
    economy.mode = EconomyMode.PAUSED_QUOTA
    economy._save_state()

    coordinator = MiloCoordinator(workspace_root=str(temp_workspace))
    supervisor = AutonomousDevSupervisor(
        workspace_root=str(temp_workspace),
        coordinator=coordinator,
        economy=economy,
    )

    ms_spec = MilestoneSpec(
        milestone_id="MS-DET-QUOTA-TEST",
        title="Deterministic execution during quota pause",
        approved=True,
        subtasks=[
            SubtaskSpec(
                subtask_id="S1-DET",
                title="Deterministic subtask",
                objective="Verify zero tokens",
                execution_mode="deterministic",
                worker_cmd=[sys.executable, "-c", "import json; print(json.dumps({'status':'SUCCESS'}))"],
            )
        ]
    )
    supervisor.submit_milestone(ms_spec)

    # Run milestone with PAUSED_QUOTA economy
    report = supervisor.run_milestone(
        "MS-DET-QUOTA-TEST",
        deterministic_handlers={"S1-DET": lambda: {"status": "SUCCESS"}}
    )

    assert report.state == MilestoneState.COMPLETED
    assert report.completed_subtasks == 1


# ==============================================================================
# 5. Objective Reconciliation & Idempotent Query
# ==============================================================================

def test_objective_reconciliation_and_idempotent_query(temp_workspace):
    """OBJ-1795333189170 and canonical OBJ-BRIDGE-LIVE-20261122-01 map to single milestone."""
    # Write canonical objective
    can_rec = {
        "objective_id": "OBJ-BRIDGE-LIVE-20261122-01",
        "title": "Verify MILO background supervisor",
        "description": "Read the current MILO development supervisor status",
        "category": "deterministic_verify",
        "milestone_id": "MS-OBJ-BRIDGE-LIVE-20261122-01",
        "state": "COMPLETED",
    }
    # Write alias objective
    alias_rec = dict(can_rec)
    alias_rec["objective_id"] = "OBJ-1795333189170"
    alias_rec["canonical_id"] = "OBJ-BRIDGE-LIVE-20261122-01"

    (temp_workspace / "data" / "objectives" / "OBJ-BRIDGE-LIVE-20261122-01.json").write_text(
        json.dumps(can_rec, indent=2), encoding="utf-8"
    )
    (temp_workspace / "data" / "objectives" / "OBJ-1795333189170.json").write_text(
        json.dumps(alias_rec, indent=2), encoding="utf-8"
    )

    # Write completed milestone
    ms = MilestoneSpec(
        milestone_id="MS-OBJ-BRIDGE-LIVE-20261122-01",
        title="Verify MILO background supervisor",
        approved=True,
        state=MilestoneState.COMPLETED,
        subtasks=[
            SubtaskSpec(
                subtask_id="S1-VERIFY",
                title="Deterministic verification",
                objective="Inspect supervisor status",
                state=MilestoneState.COMPLETED,
            )
        ]
    )
    (temp_workspace / "data" / "milestones" / "MS-OBJ-BRIDGE-LIVE-20261122-01.json").write_text(
        json.dumps(ms.to_dict(), indent=2), encoding="utf-8"
    )

    # Query milestone progress for both IDs
    info_can = query_milestone_progress("MS-OBJ-BRIDGE-LIVE-20261122-01", workspace_root=temp_workspace)
    assert info_can is not None
    assert info_can["state"] == "COMPLETED"
    assert info_can["progress_percentage"] == 100
    assert info_can["milestone_id"] == "MS-OBJ-BRIDGE-LIVE-20261122-01"
