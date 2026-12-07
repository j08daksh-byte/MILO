from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.github_inbox import (
    GitHubInboxManager,
    _reconcile_milestone_budget,
    reserve_remote_pilot_budget,
)
from core.self_dev.worker_registry import WorkerJobRecord, WorkerJobRegistry, compute_receipt_sha256


def _setup_budget_env(ws: Path, task_id: str) -> None:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "remote_pilot_authorization.json").write_text(
        json.dumps({
            "authorization_id": "CAMP-REC-1",
            "expires_at": "2099-01-01T00:00:00+00:00",
            "authorized_commit_sha": "a" * 40,
            "authorized_tree_sha": "b" * 40,
            "authorized_goal_keys": ["chat_integrated_digest"],
            "max_coding_calls": 2,
            "max_aggregate_tokens": 40000,
            "reserved_remaining_tokens": 40000,
            "scoped_tasks": {
                task_id: {
                    "goal_key": "chat_integrated_digest",
                    "allowed_target_files": ["core/control_room/chat_service.py"],
                    "token_budget": 15000,
                }
            },
        }),
        encoding="utf-8",
    )
    reserve_remote_pilot_budget(ws, task_id=task_id, goal_key="chat_integrated_digest", requested_calls=1, requested_tokens=15000)


def test_reconcile_releases_verified_zero_model_job_and_holds_model_job(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    from core.self_dev.dev_activation import DevActivationWorkflow

    monkeypatch.setattr(
        DevActivationWorkflow,
        "validate_git_native_baseline",
        lambda self, **kwargs: SimpleNamespace(to_dict=lambda: {"is_valid": True, "rollback_baseline_verified": True}),
    )
    # 1. Positive: exception with ONLY verified deterministic STEP-1-CONTEXT (zero_model) releases budget
    ws_pos = tmp_path / "pos"
    _setup_budget_env(ws_pos, "T-POS")
    reg_pos = WorkerJobRegistry(workspace_root=ws_pos)
    rpath_pos = reg_pos.receipt_path_for("MS-POS:STEP-1-CONTEXT:att1")
    job_pos = WorkerJobRecord(
        milestone_id="MS-POS",
        subtask_id="STEP-1-CONTEXT",
        invocation_id="MS-POS:STEP-1-CONTEXT:att1",
        run_nonce="nonce-pos-1",
        worker_type="subprocess_raw",
        execution_policy="READ_ONLY",
        receipt_path=str(rpath_pos),
    )
    reg_pos.create_or_load_job(job_pos)
    receipt_payload = {
        "invocation_id": "MS-POS:STEP-1-CONTEXT:att1",
        "run_nonce": "nonce-pos-1",
        "model": "deterministic-subprocess",
        "status": "SUCCESS",
        "exit_code": 0,
        "usage": {"usage_source": "zero_model", "total_tokens": 0},
    }
    receipt_payload["receipt_sha256"] = compute_receipt_sha256(receipt_payload)
    rpath_pos.parent.mkdir(parents=True, exist_ok=True)
    rpath_pos.write_text(json.dumps(receipt_payload), encoding="utf-8")
    released = _reconcile_milestone_budget(ws_pos, "T-POS", "MS-POS", exc=RuntimeError("SecurityViolationError"))
    assert released is True
    res_pos = json.loads((ws_pos / "data" / "github_inbox" / "pilot_budget_reservations.json").read_text(encoding="utf-8"))
    assert "T-POS" not in res_pos

    # 2. Negative: exception with an agy_cli model job (even if missing/incomplete receipt) MUST hold UNCERTAIN_SPEND_HELD
    ws_neg = tmp_path / "neg"
    _setup_budget_env(ws_neg, "T-NEG")
    reg_neg = WorkerJobRegistry(workspace_root=ws_neg)
    reg_neg.create_or_load_job(
        WorkerJobRecord(
            milestone_id="MS-NEG",
            subtask_id="STEP-2-PROPOSE",
            invocation_id="MS-NEG:STEP-2-PROPOSE:att1",
            run_nonce="nonce-neg-1",
            worker_type="agy_cli",
            execution_policy="READ_ONLY",
        )
    )
    released_neg = _reconcile_milestone_budget(ws_neg, "T-NEG", "MS-NEG", exc=RuntimeError("worker_failed"))
    assert released_neg is False
    res_neg = json.loads((ws_neg / "data" / "github_inbox" / "pilot_budget_reservations.json").read_text(encoding="utf-8"))
    assert res_neg["T-NEG"]["status"] == "UNCERTAIN_SPEND_HELD"


def test_unknown_exception_labels_unknown_and_retains_pending_on_missing_comment_id(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "github_inbox.json").write_text(
        json.dumps({
            "repository": "j08daksh-byte/MILO",
            "issue_number": 2,
            "authorized_users": ["j08daksh-byte"],
            "allowed_task_types": ["status", "coding_task"],
        }),
        encoding="utf-8",
    )
    (tmp_path / "config" / "remote_pilot_authorization.json").write_text(
        json.dumps({
            "authorization_id": "CAMP-UNK-1",
            "expires_at": "2099-01-01T00:00:00+00:00",
            "scoped_tasks": {"T-UNK-1": {"goal_key": "chat_integrated_digest"}},
        }),
        encoding="utf-8",
    )

    class _FakeClient:
        def list_issues(self, *_a, **_kw):
            return [{"number": 2, "title": "Inbox", "user": {"login": "j08daksh-byte"}, "labels": [{"name": "milo-task"}]}]

        def list_comments(self, *_a, **_kw):
            return [{
                "id": 9201,
                "user": {"login": "j08daksh-byte"},
                "created_at": "2026-12-07T07:00:00Z",
                "body": "<!-- milo-task-execute -->\n```yaml\nmilo_task_version: 1\ntask_id: T-UNK-1\ntask_type: coding_task\ngoal_key: chat_integrated_digest\n```",
            }]

        def post_comment(self, *_a, **_kw):
            return {}  # Missing comment ID -> must retain pending_receipt file

    mgr = GitHubInboxManager(workspace_root=str(tmp_path), client=_FakeClient())
    st_init = mgr.load_state()
    st_init["processed_tasks"]["GH-ISSUE-2-ROOT"] = {"status": "COMPLETED"}
    mgr.save_state(st_init)

    def _boom(_task):
        raise RuntimeError("unexpected mid-flight crash")

    mgr.execute_task = _boom  # type: ignore[assignment]
    res = mgr.poll_and_execute_once()
    assert res["executed"][0]["status"] == "RECOVERY_REQUIRED"
    assert res["executed"][0]["receipt_post_pending"] is True
    pending_file = tmp_path / "data" / "github_inbox" / "pending_receipts" / "T-UNK-1.json"
    assert pending_file.is_file()
    assert "Model Invocation:** `UNKNOWN`" in pending_file.read_text(encoding="utf-8")
