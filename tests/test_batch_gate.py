import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.self_dev.github_inbox import (
    BatchAuthorizationRejection,
    GitHubInboxManager,
    build_canonical_milestone_id,
    build_system_status_receipt,
    reserve_remote_pilot_budget,
)
from core.self_dev.worker_registry import WorkerJobRecord, WorkerJobRegistry


def _init_git_repo(ws: Path) -> tuple[str, str, str]:
    subprocess.run(["git", "init"], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(ws), check=True, capture_output=True)
    (ws / ".gitattributes").write_text("* text=auto\n", encoding="utf-8")
    (ws / "README.md").write_text("base\n", encoding="utf-8")
    for rel in (
        "core/__init__.py",
        "core/self_dev/__init__.py",
        "scripts/run_milo_supervised_worker.py",
        "scripts/self_dev_step.py",
        "config/github_inbox.json",
        "config/model_routing.json",
        "config/milo_policy.json",
        "pytest.ini",
    ):
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}\n" if rel.endswith(".json") else "# stub\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "rollback"], cwd=str(ws), check=True, capture_output=True)
    rb = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(ws), text=True).strip()
    (ws / "README.md").write_text("active\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "active"], cwd=str(ws), check=True, capture_output=True)
    c_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(ws), text=True).strip()
    t_sha = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=str(ws), text=True).strip()
    return c_sha, t_sha, rb


def _write_auth(ws: Path, c_sha: str, t_sha: str, rb: str) -> None:
    now = datetime.now(timezone.utc)
    cfg = {
        "authorization_id": "BATCH-TEST-01",
        "authorized_workspace_root": str(ws),
        "authorized_commit_sha": c_sha,
        "authorized_tree_sha": t_sha,
        "authorized_rollback_commit_sha": rb,
        "authorized_goal_keys": ["memory_mission_clarity", "site_generation_fashion"],
        "authorized_task_sequence": [
            {"task_id": "T-1", "goal_key": "memory_mission_clarity"},
            {"task_id": "T-2", "goal_key": "site_generation_fashion"},
        ],
        "require_dependency_closure": True,
        "window_start": (now - timedelta(minutes=5)).isoformat(),
        "expires_at": (now + timedelta(hours=24)).isoformat(),
        "max_coding_calls": 2,
        "max_aggregate_tokens": 30000,
        "reserved_remaining_tokens": 30000,
        "max_tokens_per_call": 15000,
        "soft_target_tokens": 15000,
        "halt_on_over_soft_target": True,
    }
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "remote_pilot_authorization.json").write_text(json.dumps(cfg), encoding="utf-8")


def test_batch_gate_binding_order_and_non_poisoning(tmp_path: Path):
    c_sha, t_sha, rb = _init_git_repo(tmp_path)
    _write_auth(tmp_path, c_sha, t_sha, rb)

    # Unauthorized / stale task_id raises BatchAuthorizationRejection without halting T-1
    with pytest.raises(BatchAuthorizationRejection):
        reserve_remote_pilot_budget(tmp_path, task_id="STALE-999", goal_key="memory_mission_clarity")

    # Wrong goal for T-1 raises BatchAuthorizationRejection
    with pytest.raises(BatchAuthorizationRejection):
        reserve_remote_pilot_budget(tmp_path, task_id="T-1", goal_key="site_generation_fashion")

    # Out-of-order T-2 before T-1 completed is blocked
    with pytest.raises(PermissionError, match="has not completed"):
        reserve_remote_pilot_budget(tmp_path, task_id="T-2", goal_key="site_generation_fashion")

    # Valid T-1 still succeeds (was NOT poisoned by stale/wrong attempts)
    res = reserve_remote_pilot_budget(tmp_path, task_id="T-1", goal_key="memory_mission_clarity")
    assert res["status"] == "RESERVED"


def test_batch_gate_persists_halt_across_restarts_and_requires_sealed_receipt(tmp_path: Path):
    c_sha, t_sha, rb = _init_git_repo(tmp_path)
    _write_auth(tmp_path, c_sha, t_sha, rb)

    # Persisted halt in processed_state.json blocks across fresh restarts
    ps_path = tmp_path / "data" / "github_inbox" / "processed_state.json"
    ps_path.parent.mkdir(parents=True, exist_ok=True)
    ps_path.write_text(
        json.dumps({
            "version": "1.0.0",
            "repository": "j08daksh-byte/MILO",
            "processed_tasks": {},
            "batch_control": {"halted": True, "authorization_id": "BATCH-TEST-01", "reason": "hard_failure"},
        }),
        encoding="utf-8",
    )
    with pytest.raises(PermissionError, match="Batch halted"):
        reserve_remote_pilot_budget(tmp_path, task_id="T-1", goal_key="memory_mission_clarity")

    # Clear halt and seed T-1 completed + sealed receipt -> unlocks T-2
    ps_path.write_text(
        json.dumps({
            "version": "1.0.0",
            "repository": "j08daksh-byte/MILO",
            "processed_tasks": {
                "T-1": {
                    "issue_number": 2,
                    "task_type": "dev_goal",
                    "status": "AWAITING_APPROVAL",
                    "comment_id": 12345,
                    "receipt_post_pending": False,
                }
            },
        }),
        encoding="utf-8",
    )
    ms_id = build_canonical_milestone_id("T-1", "memory_mission_clarity")
    reg = WorkerJobRegistry(workspace_root=tmp_path)
    inv_id = f"{ms_id}_STEP-2-PROPOSE_att1"
    r_path = reg.receipt_path_for(inv_id)
    job = WorkerJobRecord(
        invocation_id=inv_id,
        milestone_id=ms_id,
        subtask_id="STEP-2-PROPOSE",
        run_nonce="nonce-1",
        worker_type="antigravity_cli",
        execution_policy="READ_ONLY",
        receipt_path=str(r_path),
    )
    reg.create_or_load_job(job)
    WorkerJobRegistry.write_receipt(
        r_path,
        {
            "invocation_id": inv_id,
            "run_nonce": "nonce-1",
            "milestone_id": ms_id,
            "subtask_id": "STEP-2-PROPOSE",
            "model": "gemini-4-hydrogen-low",
            "status": "SUCCESS",
            "exit_code": 0,
            "usage": {"total_tokens": 12000},
            "started_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    res2 = reserve_remote_pilot_budget(tmp_path, task_id="T-2", goal_key="site_generation_fashion")
    assert res2["status"] == "RESERVED"


def test_receipt_identity_labels_reflect_actual_workspace_and_branch(tmp_path: Path):
    _init_git_repo(tmp_path)
    report = build_system_status_receipt(tmp_path)
    assert f"**Workspace:** `{tmp_path.name}`" in report
    assert "dev_workspaces/dev_M2_6" not in report
