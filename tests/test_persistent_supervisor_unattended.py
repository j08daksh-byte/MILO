from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.council.economy import EconomyMode, TokenQuotaEconomy
from core.council.telemetry import UsageLedger
from core.self_dev.worker_registry import WorkerJobRecord, WorkerJobRegistry
from scripts.run_milo_supervised_worker import (
    acquire_runner_lock,
    read_runner_control,
    run_bounded_pass,
    write_runner_control,
)


def _init_minimal_sup_ws(tmp_path: Path) -> Path:
    (tmp_path / "core").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "milestones").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_supervisor_preserves_restricted_mode_without_valid_or_unexpired_auth(tmp_path: Path) -> None:
    ws = _init_minimal_sup_ws(tmp_path)

    # 1. Missing founder_authorization.json -> restricted_mode=True even if inbox_only=False
    res_missing = run_bounded_pass(
        workspace_root=ws,
        max_cycles=1,
        poll_interval_seconds=0.01,
        enforce_singleton=False,
        resident=True,
        inbox_only=False,
    )
    assert res_missing["restricted_mode"] is True
    assert res_missing["auth_gate_reason"] == "MISSING_FOUNDER_AUTHORIZATION"

    # 2. Expired founder_authorization.json -> restricted_mode=True
    auth_file = ws / "data" / "activation" / "founder_authorization.json"
    auth_file.parent.mkdir(parents=True, exist_ok=True)
    auth_file.write_text(
        json.dumps(
            {
                "founder_approved": True,
                "authorized_by": "j08daksh-byte",
                "founder_identity": "j08daksh-byte",
                "max_spend_usd": 0.0,
                "auto_promote": False,
                "nonce": "expired_sup_nonce_0123456789abcd",
                "expires_at": (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    res_exp = run_bounded_pass(
        workspace_root=ws,
        max_cycles=1,
        poll_interval_seconds=0.01,
        enforce_singleton=False,
        resident=True,
        inbox_only=False,
    )
    assert res_exp["restricted_mode"] is True
    assert str(res_exp["auth_gate_reason"]).startswith("AUTHORIZATION_EXPIRED")


def test_supervisor_singleton_lock_cancellation_resource_watchdog_holds_and_recovery(tmp_path: Path) -> None:
    ws = _init_minimal_sup_ws(tmp_path)

    # Preserve unresolved UNCERTAIN_SPEND_HELD reservation without reset
    res_file = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_file.parent.mkdir(parents=True, exist_ok=True)
    hold_payload = {
        "UDEV3-TASK-1B-CHAT-INTEGRATED-DIGEST": {
            "goal_key": "chat_integrated_digest",
            "status": "UNCERTAIN_SPEND_HELD",
            "tokens": 15000,
        }
    }
    res_file.write_text(json.dumps(hold_payload), encoding="utf-8")

    # Seed stale running worker job for startup interruption recovery
    reg = WorkerJobRegistry(workspace_root=ws)
    rec = WorkerJobRecord(
        milestone_id="MS-STALE-01",
        subtask_id="STEP-2-PROPOSE",
        invocation_id="INV-STALE-SUP-01",
        run_nonce="nonce-stale-01",
        worker_type="agy_cli",
        execution_policy="DOCUMENTATION_ONLY",
        state="RUNNING",
        process_identity={"pid": 999999},
    )
    reg.create_or_load_job(rec)

    # 1. Single-worker ownership check
    lock_path = ws / "data" / "worker_jobs" / "supervised_runner.lock"
    with acquire_runner_lock(lock_path):
        dup_res = run_bounded_pass(workspace_root=ws, max_cycles=1, enforce_singleton=True)
        assert dup_res["skipped_concurrent_instance"] is True

    # 2. Resource watchdog pauses cleanly when RAM bound exceeded (while preserving holds & recovering stale job)
    ram_res = run_bounded_pass(
        workspace_root=ws,
        max_cycles=1,
        poll_interval_seconds=0.01,
        enforce_singleton=False,
        max_memory_mb=0.01,
        inbox_only=True,
    )
    assert ram_res["paused_resource_limit"] is True
    assert ram_res["unresolved_holds_count"] == 1
    assert ram_res["stale_jobs_reconciled"] >= 1
    assert json.loads(res_file.read_text(encoding="utf-8")) == hold_payload

    # 3. Provider unavailability (PAUSED_QUOTA) safely pauses model-dependent execution
    ledger = UsageLedger(ledger_path=str(ws / "data" / "council_usage_ledger.jsonl"))
    econ = TokenQuotaEconomy(ledger=ledger)
    econ.set_mode(EconomyMode.PAUSED_QUOTA, reason="provider_unavailable_test")
    quota_res = run_bounded_pass(
        workspace_root=ws,
        max_cycles=1,
        poll_interval_seconds=0.01,
        enforce_singleton=False,
        economy=econ,
        inbox_only=True,
    )
    assert quota_res["paused_quota"] is True
    assert quota_res["restricted_mode"] is True

    # 4. Safe cancellation (founder STOP kill-switch)
    write_runner_control(ws, stop_requested=True, stopped_by_founder=True, reason="founder_cancel_test")
    assert read_runner_control(ws)["stopped_by_founder"] is True
    cancel_res = run_bounded_pass(
        workspace_root=ws,
        max_cycles=1,
        enforce_singleton=False,
        clear_stale_stop=True,
    )
    assert cancel_res["stopped_by_founder"] is True
    assert cancel_res["cycles_run"] == 0
    assert cancel_res["restricted_mode"] is True
