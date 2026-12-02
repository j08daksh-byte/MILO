"""Deterministic recovery checks; no provider calls, network, or production access."""
from unittest.mock import MagicMock
import json
import pytest

from core.self_dev.github_inbox import (
    GitHubInboxManager, GitHubTaskRequest, InboxStateError, reserve_remote_pilot_budget,
)


def manager(tmp_path):
    client = MagicMock()
    client.list_issues.return_value = []
    client.list_comments.return_value = []
    return GitHubInboxManager(
        workspace_root=tmp_path, client=client,
        config={"enabled": True, "repository": "j08daksh-byte/MILO",
                "authorized_users": ["j08daksh-byte"],
                "allowed_task_types": ["status", "coding_task"],
                "state_path": "data/github_inbox/processed_state.json"},
    )


def test_corrupt_state_blocks_all_dispatch_without_overwrite(tmp_path):
    mgr = manager(tmp_path)
    mgr.state_file.parent.mkdir(parents=True)
    mgr.state_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(InboxStateError):
        mgr.load_state()
    result = mgr.poll_and_execute_once()
    assert result["status"] == "BLOCKED_INBOX_STATE"
    assert mgr.state_file.read_text(encoding="utf-8") == "{broken"
    mgr.client.list_issues.assert_not_called()
    mgr.client.post_comment.assert_not_called()


def test_outbox_reconciles_existing_remote_receipt_without_resending(tmp_path):
    mgr = manager(tmp_path)
    tid = "GH-COMMENT-1-12345"
    body = f"<!-- milo-task-receipt: {tid} -->\nCompleted"
    state = mgr.load_state()
    state["processed_tasks"][tid] = {"status": "COMPLETED", "receipt_post_pending": True}
    mgr.save_state(state)
    mgr._queue_pending_receipt(1, tid, body)
    mgr.client.list_comments.return_value = [
        {"id": 765, "body": body, "user": {"login": "j08daksh-byte"}}
    ]
    assert mgr._flush_pending_receipts() == 1
    mgr.client.post_comment.assert_not_called()
    assert mgr.load_state()["processed_tasks"][tid]["comment_id"] == 765
    assert mgr.load_state()["processed_tasks"][tid]["receipt_post_pending"] is False
    assert not list(mgr._pending_receipts_dir().glob("*.json"))


def test_ambiguous_coding_dispatch_is_not_reexecuted(tmp_path, monkeypatch):
    mgr = manager(tmp_path)
    tid = "GH-COMMENT-1-12345"
    task = MagicMock(spec=GitHubTaskRequest)
    task.task_id = tid
    task.issue_number = 1
    task.comment_id = 12345
    task.task_type = "coding_task"
    task.content_hash = "fixture"
    task.acknowledged_at = None
    mgr.client.list_issues.return_value = [{"number": 1}]
    monkeypatch.setattr(mgr, "parse_tasks_from_issue", lambda issue: [task])
    monkeypatch.setattr(mgr, "parse_tasks_from_comments", lambda *args: [])
    def interrupt(_):
        assert mgr.load_state()["processed_tasks"][tid]["status"] == "DISPATCHING"
        raise RuntimeError("simulated interruption")
    dispatch = MagicMock(side_effect=interrupt)
    monkeypatch.setattr(mgr, "execute_task", dispatch)
    mgr.poll_and_execute_once()
    assert mgr.load_state()["processed_tasks"][tid]["status"] == "RECOVERY_REQUIRED"
    mgr.poll_and_execute_once()
    assert dispatch.call_count == 1


@pytest.mark.parametrize("calls,tokens", [(0, 100), (-1, 100), (1, 0), (1, -1)])
def test_nonpositive_budget_rejected_before_model(tmp_path, calls, tokens):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "remote_pilot_authorization.json").write_text(json.dumps({}), encoding="utf-8")
    with pytest.raises(PermissionError, match="Invalid requested"):
        reserve_remote_pilot_budget(tmp_path, task_id="fixture", goal_key="pilot_recovery_dedup",
                                    requested_calls=calls, requested_tokens=tokens)


def test_corrupt_config_and_missing_authority_fail_closed(tmp_path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "github_inbox.json").write_text("{bad json", encoding="utf-8")
    with pytest.raises(InboxStateError, match="Unreadable inbox config"):
        GitHubInboxManager(workspace_root=tmp_path, client=MagicMock())

    with pytest.raises(InboxStateError, match="missing repository or authorized_users"):
        GitHubInboxManager(
            workspace_root=tmp_path,
            client=MagicMock(),
            config={"repository": "j08daksh-byte/MILO", "authorized_users": []},
        )


def test_incomplete_pagination_and_ambiguous_response_fail_closed(monkeypatch):
    from core.self_dev.github_inbox import GitHubApiError, GitHubClient

    client = GitHubClient(token="dummy_test_token_value")
    full_page = [{"id": i} for i in range(100)]
    monkeypatch.setattr(client, "request", lambda *a, **kw: (200, full_page, {"link": '<next>; rel="next"'}))
    with pytest.raises(GitHubApiError, match="Incomplete comment pagination"):
        client.list_comments("j08daksh-byte/MILO", 3, max_pages=1)

    monkeypatch.setattr(client, "request", lambda *a, **kw: (200, {}, {}))
    with pytest.raises(GitHubApiError, match="Ambiguous comment creation"):
        client.post_comment("j08daksh-byte/MILO", 3, "hello")


def test_os_lock_blocks_concurrent_owner_without_age_stealing_and_recovers(tmp_path):
    import os
    from core.self_dev.github_inbox import _acquire_os_file_lock, _release_os_file_lock

    mgr = manager(tmp_path)
    lock_path = mgr.state_file.parent / "poll.lock"
    fd = _acquire_os_file_lock(lock_path)
    try:
        # Backdate mtime by 1 hour (> 900s); OS lock must still prevent stealing!
        old = 1_600_000_000
        os.utime(lock_path, (old, old))
        res = mgr.poll_and_execute_once()
        assert res["status"] == "SKIPPED_CONCURRENT_POLL"
    finally:
        _release_os_file_lock(fd)

    # After owner releases / dies, next poll succeeds immediately even if lock file exists
    res2 = mgr.poll_and_execute_once()
    assert res2["status"] == "OK"


def test_uncertain_spend_held_when_execution_raises_or_receipt_corrupt(tmp_path):
    from core.self_dev.github_inbox import _reconcile_milestone_budget
    from core.self_dev.worker_registry import WorkerJobRecord, WorkerJobRegistry, compute_receipt_sha256

    res_dir = tmp_path / "data" / "github_inbox"
    res_dir.mkdir(parents=True)
    res_file = res_dir / "pilot_budget_reservations.json"
    res_file.write_text(json.dumps({
        "TASK-1": {"goal_key": "pilot_recovery_dedup", "calls": 1, "tokens": 15000, "status": "RESERVED"}
    }), encoding="utf-8")

    reg = WorkerJobRegistry(workspace_root=tmp_path)
    reg.create_or_load_job(WorkerJobRecord(
        milestone_id="MS-1",
        subtask_id="STEP-2-PROPOSE",
        invocation_id="INV-1",
        run_nonce="NONCE-1",
        worker_type="antigravity_cli",
        execution_policy="SANDBOXED",
    ))
    released = _reconcile_milestone_budget(tmp_path, "TASK-1", "MS-1", report=None, exc=RuntimeError("boom"))
    assert released is False
    data = json.loads(res_file.read_text(encoding="utf-8"))
    assert data["TASK-1"]["status"] == "UNCERTAIN_SPEND_HELD"

    # Unsealed / tampered receipt_sha256 on TASK-2 must fail closed and hold spend
    res_file.write_text(json.dumps({
        "TASK-2": {"goal_key": "pilot_recovery_dedup", "calls": 1, "tokens": 15000, "status": "RESERVED"}
    }), encoding="utf-8")
    job2, _ = reg.create_or_load_job(WorkerJobRecord(
        milestone_id="MS-2",
        subtask_id="STEP-2-PROPOSE",
        invocation_id="INV-2",
        run_nonce="NONCE-2",
        worker_type="antigravity_cli",
        execution_policy="SANDBOXED",
    ))
    rpath2 = reg.receipt_path_for("INV-2")
    rpath2.parent.mkdir(parents=True, exist_ok=True)
    rpath2.write_text(json.dumps({
        "invocation_id": "INV-2",
        "run_nonce": "NONCE-2",
        "usage": {"total_tokens": 100},
        "receipt_sha256": "0" * 64,
    }), encoding="utf-8")
    released2 = _reconcile_milestone_budget(tmp_path, "TASK-2", "MS-2", report=MagicMock(), exc=None)
    assert released2 is False
    assert json.loads(res_file.read_text(encoding="utf-8"))["TASK-2"]["status"] == "UNCERTAIN_SPEND_HELD"

    # Properly sealed receipt with integer usage releases cleanly
    valid_rec = {
        "invocation_id": job2.invocation_id,
        "run_nonce": job2.run_nonce,
        "usage": {"total_tokens": 100},
    }
    valid_rec["receipt_sha256"] = compute_receipt_sha256(valid_rec)
    rpath2.write_text(json.dumps(valid_rec), encoding="utf-8")
    released3 = _reconcile_milestone_budget(tmp_path, "TASK-2", "MS-2", report=MagicMock(), exc=None)
    assert released3 is True
    assert "TASK-2" not in json.loads(res_file.read_text(encoding="utf-8"))


def test_restart_reconciliation_converges_without_replay(tmp_path):
    mgr = manager(tmp_path)
    # 1. Task with pending receipt converges to CONVERGED_PENDING_RECEIPT and flushes
    tid1 = "GH-COMMENT-1-9001"
    body1 = f"<!-- milo-task-receipt: {tid1} -->\nDone"
    mgr._queue_pending_receipt(1, tid1, body1)
    # 2. Task with no milestone/receipt converges to RECOVERY_REQUIRED + holds budget
    tid2 = "GH-COMMENT-1-9002"
    (tmp_path / "data" / "github_inbox" / "pilot_budget_reservations.json").write_text(
        json.dumps({tid2: {"goal_key": "pilot_recovery_dedup", "calls": 1, "tokens": 15000, "status": "RESERVED"}}),
        encoding="utf-8",
    )
    state = mgr.load_state()
    state["processed_tasks"][tid1] = {"status": "DISPATCHING", "issue_number": 1}
    state["processed_tasks"][tid2] = {"status": "DISPATCHING", "issue_number": 1}
    mgr.save_state(state)
    mgr.client.post_comment.return_value = {"id": 888, "html_url": "https://example.invalid/888"}

    res = mgr.poll_and_execute_once()
    assert res["status"] == "OK"
    after = mgr.load_state()["processed_tasks"]
    assert after[tid1]["status"] == "CONVERGED_PENDING_RECEIPT"
    assert after[tid1]["comment_id"] == 888
    assert after[tid2]["status"] == "RECOVERY_REQUIRED"
    assert "automatic replay blocked" in after[tid2]["action_required"]
    held = json.loads((tmp_path / "data" / "github_inbox" / "pilot_budget_reservations.json").read_text(encoding="utf-8"))
    assert held[tid2]["status"] == "UNCERTAIN_SPEND_HELD"


def test_dependency_closed_candidate_manifest_detects_missing_and_mutated(tmp_path):
    import hashlib
    from core.self_dev.dev_activation import DevActivationWorkflow

    for rel in [
        "core/__init__.py",
        "core/self_dev/__init__.py",
        "scripts/run_milo_supervised_worker.py",
        "scripts/self_dev_step.py",
        "config/github_inbox.json",
        "config/model_routing.json",
        "config/milo_policy.json",
        "pytest.ini",
    ]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"{}\n" if rel.endswith(".json") else b"")
    (tmp_path / "core" / "a.py").write_bytes(b"import core.b\n")
    (tmp_path / "core" / "b.py").write_bytes(b"X = 1\n")
    mpath = tmp_path / "manifest.json"
    rollback = {"steps": ["s1", "s2", "s3"]}
    base_arts = {
        rel: {"sha256": hashlib.sha256((tmp_path / rel).read_bytes()).hexdigest()}
        for rel in [
            "core/__init__.py",
            "core/self_dev/__init__.py",
            "scripts/run_milo_supervised_worker.py",
            "scripts/self_dev_step.py",
            "config/github_inbox.json",
            "config/model_routing.json",
            "config/milo_policy.json",
            "pytest.ini",
        ]
    }

    # Missing core/b.py from manifest -> must fail closed when require_dependency_closure=True
    mpath.write_text(json.dumps({
        "candidate_id": "RC_TEST",
        "require_dependency_closure": True,
        "rollback_procedure": rollback,
        "artifacts": {
            **base_arts,
            "core/a.py": {"sha256": hashlib.sha256(b"import core.b\n").hexdigest()},
        },
    }), encoding="utf-8")
    wf = DevActivationWorkflow(workspace_root=tmp_path)
    r1 = wf.validate_release_candidate(manifest_override=mpath)
    assert r1.is_valid is False
    assert "missing_dependency:core/b.py" in r1.missing_artifacts

    # Include core/b.py -> passes; then mutate core/b.py -> fails
    mpath.write_text(json.dumps({
        "candidate_id": "RC_TEST",
        "require_dependency_closure": True,
        "rollback_procedure": rollback,
        "artifacts": {
            **base_arts,
            "core/a.py": {"sha256": hashlib.sha256(b"import core.b\n").hexdigest()},
            "core/b.py": {"sha256": hashlib.sha256(b"X = 1\n").hexdigest()},
        },
    }), encoding="utf-8")
    assert wf.validate_release_candidate(manifest_override=mpath).is_valid is True
    (tmp_path / "core" / "b.py").write_bytes(b"X = 2\n")
    r3 = wf.validate_release_candidate(manifest_override=mpath)
    assert r3.is_valid is False
    assert "core/b.py" in r3.mismatched_artifacts


def test_manifest_rejects_duplicate_normalized_paths_and_circular_auth(tmp_path):
    import hashlib
    from core.self_dev.dev_activation import DevActivationWorkflow

    for rel in [
        "core/__init__.py",
        "core/self_dev/__init__.py",
        "scripts/run_milo_supervised_worker.py",
        "scripts/self_dev_step.py",
        "config/github_inbox.json",
        "config/model_routing.json",
        "config/milo_policy.json",
        "config/remote_pilot_authorization.json",
        "pytest.ini",
    ]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"{}\n" if rel.endswith(".json") else b"")

    mpath = tmp_path / "manifest.json"
    arts = {}
    for rel in [
        "core/__init__.py",
        "core/self_dev/__init__.py",
        "scripts/run_milo_supervised_worker.py",
        "scripts/self_dev_step.py",
        "config/github_inbox.json",
        "config/model_routing.json",
        "config/milo_policy.json",
        "config/remote_pilot_authorization.json",
        "pytest.ini",
    ]:
        arts[rel] = {"sha256": hashlib.sha256((tmp_path / rel).read_bytes()).hexdigest()}
    # Add Windows backslash duplicate of core/__init__.py
    arts["core\\__init__.py"] = {"sha256": hashlib.sha256(b"").hexdigest()}
    mpath.write_text(json.dumps({
        "candidate_id": "RC_CONFLICT",
        "require_dependency_closure": True,
        "rollback_procedure": {"steps": ["s1", "s2", "s3"]},
        "artifacts": arts,
    }), encoding="utf-8")
    res = DevActivationWorkflow(workspace_root=tmp_path).validate_release_candidate(manifest_override=mpath)
    assert res.is_valid is False
    assert "duplicate_normalized_path:core/__init__.py" in res.mismatched_artifacts
    assert "circular_auth_binding:config/remote_pilot_authorization.json" in res.mismatched_artifacts


def test_deterministic_zero_model_receipt_releases_while_model_step_holds(tmp_path):
    from core.self_dev.github_inbox import _reconcile_milestone_budget
    from core.self_dev.worker_registry import WorkerJobRecord, WorkerJobRegistry, compute_receipt_sha256

    res_dir = tmp_path / "data" / "github_inbox"
    res_dir.mkdir(parents=True)
    res_file = res_dir / "pilot_budget_reservations.json"
    res_file.write_text(json.dumps({
        "TASK-DET": {"goal_key": "mission_progress_telemetry", "calls": 1, "tokens": 15000, "status": "RESERVED"}
    }), encoding="utf-8")

    reg = WorkerJobRegistry(workspace_root=tmp_path)
    j_det, _ = reg.create_or_load_job(WorkerJobRecord(
        milestone_id="MS-DET",
        subtask_id="STEP-1-CONTEXT",
        invocation_id="INV-DET-1",
        run_nonce="NONCE-DET-1",
        worker_type="subprocess_raw",
        execution_policy="READ_ONLY",
    ))
    rpath = reg.receipt_path_for("INV-DET-1")
    rpath.parent.mkdir(parents=True, exist_ok=True)
    det_rec = {
        "invocation_id": j_det.invocation_id,
        "run_nonce": j_det.run_nonce,
        "model": "deterministic-subprocess",
        "usage": {"usage_source": "zero_model"},
    }
    det_rec["receipt_sha256"] = compute_receipt_sha256(det_rec)
    rpath.write_text(json.dumps(det_rec), encoding="utf-8")
    assert _reconcile_milestone_budget(tmp_path, "TASK-DET", "MS-DET", report=MagicMock(), exc=None) is True
    assert "TASK-DET" not in json.loads(res_file.read_text(encoding="utf-8"))

    # A model step (STEP-2-PROPOSE) without integer total_tokens MUST remain held
    res_file.write_text(json.dumps({
        "TASK-MOD": {"goal_key": "mission_progress_telemetry", "calls": 1, "tokens": 15000, "status": "RESERVED"}
    }), encoding="utf-8")
    j_mod, _ = reg.create_or_load_job(WorkerJobRecord(
        milestone_id="MS-MOD",
        subtask_id="STEP-2-PROPOSE",
        invocation_id="INV-MOD-1",
        run_nonce="NONCE-MOD-1",
        worker_type="antigravity_cli",
        execution_policy="SANDBOXED",
    ))
    rpath_m = reg.receipt_path_for("INV-MOD-1")
    mod_rec = {
        "invocation_id": j_mod.invocation_id,
        "run_nonce": j_mod.run_nonce,
        "model": "gemini-4-hydrogen-low",
        "usage": {"usage_source": "zero_model"},
    }
    mod_rec["receipt_sha256"] = compute_receipt_sha256(mod_rec)
    rpath_m.write_text(json.dumps(mod_rec), encoding="utf-8")
    assert _reconcile_milestone_budget(tmp_path, "TASK-MOD", "MS-MOD", report=MagicMock(), exc=None) is False
    assert json.loads(res_file.read_text(encoding="utf-8"))["TASK-MOD"]["status"] == "UNCERTAIN_SPEND_HELD"


def test_structured_edit_contract_anchor_and_baseline_validation(tmp_path):
    import hashlib
    from core.self_dev.models import ProposalStatus, SelfDevProposal
    from core.self_dev.patch_pipeline import IsolatedPatchPipeline, PatchValidationError

    (tmp_path / "core").mkdir(parents=True)
    target = tmp_path / "core" / "sample.py"
    orig = b"class Demo:\n    def ping(self) -> str:\n        return 'ok'\n"
    target.write_bytes(orig)
    sha = hashlib.sha256(orig).hexdigest()

    pipe = IsolatedPatchPipeline(workspace_root=str(tmp_path))
    prop = SelfDevProposal(
        proposal_id="PROP-STRUCT-1",
        title="Structured edit",
        description="Test structured edit contract",
        category="DEV_OBJECTIVE",
        target_files=["core/sample.py"],
        diffs={
            "core/sample.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "pong",
                "anchor_text": "        return 'ok'\n",
                "replacement_text": "        return 'ok'\n\n    def pong(self) -> str:\n        return 'pong'\n",
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    prev = pipe.preview_proposal(
        prop,
        preview_dir=str(tmp_path / "preview"),
        allowed_targets=["core/sample.py"],
        allow_new_files=True,
    )
    diff_text = (tmp_path / "preview" / "preview_diff.patch").read_text(encoding="utf-8")
    assert "def pong(self)" in diff_text

    # Wrong baseline_sha256 must fail closed
    prop_bad = SelfDevProposal(
        proposal_id="PROP-STRUCT-2",
        title="Bad sha",
        description="Test bad sha",
        category="DEV_OBJECTIVE",
        target_files=["core/sample.py"],
        diffs={
            "core/sample.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": "0" * 64,
                "anchor_text": "        return 'ok'\n",
                "replacement_text": "        return 'no'\n",
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    with pytest.raises(PatchValidationError, match="Baseline SHA-256 mismatch"):
        pipe.preview_proposal(
            prop_bad,
            preview_dir=str(tmp_path / "preview_bad"),
            allowed_targets=["core/sample.py"],
            allow_new_files=True,
        )


def test_step2_prompt_includes_bounded_source_and_ingestion_to_staging_works(tmp_path):
    import hashlib
    from core.self_dev.gate import FounderApprovalGate
    from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, _build_bounded_prompt
    from core.self_dev.patch_pipeline import IsolatedPatchPipeline, PatchValidationError
    from core.self_dev.worker_registry import WorkerJobRecord, WorkerJobRegistry, compute_receipt_sha256
    from scripts.self_dev_step import _extract_and_submit_proposal_from_receipt

    (tmp_path / "core" / "self_dev").mkdir(parents=True)
    (tmp_path / "tests").mkdir(parents=True)
    sup_file = tmp_path / "core" / "self_dev" / "supervisor.py"
    sup_bytes = b"class MilestoneReport:\n    milestone_id: str\n"
    sup_file.write_bytes(sup_bytes)
    sup_sha = hashlib.sha256(sup_bytes).hexdigest()

    t_file = tmp_path / "tests" / "test_supervisor_progress_telemetry.py"
    t_bytes = b"def test_existing():\n    assert True\n"
    t_file.write_bytes(t_bytes)
    t_sha = hashlib.sha256(t_bytes).hexdigest()

    tpl = ALLOWED_DEV_GOAL_TEMPLATES["mission_progress_telemetry"]
    prompt = _build_bounded_prompt(
        tpl, "PROP-MS-INGEST-1", json.dumps(list(tpl.allowed_target_files)), workspace_root=tmp_path
    )
    assert sup_sha in prompt
    assert "class MilestoneReport:" in prompt
    assert len(prompt) < 16000

    # Simulate STEP-2-PROPOSE sealed receipt returning dict structured edit objects
    reg = WorkerJobRegistry(workspace_root=tmp_path)
    job, _ = reg.create_or_load_job(WorkerJobRecord(
        milestone_id="MS-INGEST-1",
        subtask_id="STEP-2-PROPOSE",
        invocation_id="MS-INGEST-1:STEP-2-PROPOSE:att1",
        run_nonce="NONCE-ING-1",
        worker_type="antigravity_cli",
        execution_policy="SANDBOXED",
    ))
    rpath = reg.receipt_path_for(job.invocation_id)
    rpath.parent.mkdir(parents=True, exist_ok=True)
    raw_json = json.dumps({
        "proposal_id": "PROP-MS-INGEST-1",
        "title": tpl.title,
        "description": "Add timing field",
        "category": "DEV_OBJECTIVE",
        "target_files": list(tpl.allowed_target_files),
        "diffs": {
            "core/self_dev/supervisor.py": {
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sup_sha,
                "target_symbol": "MilestoneReport",
                "anchor_text": "class MilestoneReport:\n    milestone_id: str\n",
                "replacement_text": "class MilestoneReport:\n    milestone_id: str\n    elapsed_seconds: float = 0.0\n",
            },
            "tests/test_supervisor_progress_telemetry.py": {
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": t_sha,
                "anchor_text": "    assert True\n",
                "replacement_text": "    assert True\n\ndef test_added():\n    assert 1 == 1\n",
            },
        },
    })
    rec = {
        "invocation_id": job.invocation_id,
        "run_nonce": job.run_nonce,
        "model": "gemini-4-hydrogen-low",
        "raw_stdout": raw_json,
        "usage": {"total_tokens": 100},
    }
    rec["receipt_sha256"] = compute_receipt_sha256(rec)
    rpath.write_text(json.dumps(rec), encoding="utf-8")

    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    saved = _extract_and_submit_proposal_from_receipt(tmp_path, "MS-INGEST-1", "PROP-MS-INGEST-1", tpl, gate)
    pipe = IsolatedPatchPipeline(workspace_root=str(tmp_path), gate=gate)
    prev = pipe.preview_proposal(
        saved,
        preview_dir=str(tmp_path / "preview_ing"),
        allowed_targets=list(tpl.allowed_target_files),
        allow_new_files=True,
    )
    assert prev["trusted_source_untouched"] is True

    # Decoded content red-line check rejects secret inside JSON content
    saved_bad = _extract_and_submit_proposal_from_receipt(tmp_path, "MS-INGEST-1", "PROP-MS-INGEST-BAD", tpl, gate)
    saved_bad.diffs["core/self_dev/supervisor.py"] = json.dumps({
        "operation": "replace_anchor",
        "existing_file": True,
        "baseline_sha256": sup_sha,
        "anchor_text": "    milestone_id: str\n",
        "replacement_text": "    milestone_id: str\n    tok = 'ghp_1234567890abcdef1234567890abcdef'\n",
    })
    with pytest.raises(PatchValidationError, match="red-line"):
        pipe.preview_proposal(
            saved_bad,
            preview_dir=str(tmp_path / "preview_red"),
            allowed_targets=list(tpl.allowed_target_files),
            allow_new_files=True,
        )


def test_final_only_notifier_passes_resolved_workspace(tmp_path, monkeypatch):
    from core.self_dev import audio_notifier, final_only_notifier
    from core.self_dev.final_only_notifier import FinalOnlyNotifier
    from core.self_dev.master_audio_gate import MasterAudioGate

    monkeypatch.setattr(MasterAudioGate, "is_audio_allowed", staticmethod(lambda ws=None: True))
    monkeypatch.setattr(audio_notifier, "is_sound_enabled", lambda ws=None: True)
    seen = []
    monkeypatch.setattr(
        final_only_notifier,
        "play_windowless_three_beeps",
        lambda workspace_root=None, **kw: (seen.append(workspace_root) or True),
    )
    notifier = FinalOnlyNotifier(workspace_root=str(tmp_path))
    ok, reason, _ = notifier.notify_mission_completed(
        mission_id="MS-AUDIO-BIND-1",
        final_report={"ok": True},
        is_terminal_mission=True,
    )
    assert ok is True, f"unexpected reason: {reason}"
    assert reason == "three_beeps_played"
    assert seen == [tmp_path.resolve()]


def test_step2_prompt_handles_large_target_files_with_ast_and_key_symbols():
    from pathlib import Path
    from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, _build_bounded_prompt

    ws = Path(__file__).resolve().parent.parent
    sup_real = ws / "core" / "self_dev" / "supervisor.py"
    if sup_real.exists():
        tpl = ALLOWED_DEV_GOAL_TEMPLATES["mission_progress_telemetry"]
        prompt = _build_bounded_prompt(
            tpl, "PROP-REAL-CHECK", json.dumps(list(tpl.allowed_target_files)), workspace_root=ws
        )
        assert "class MilestoneReport:" in prompt
        assert "def _build_report(" in prompt
        assert len(prompt) < 16000


def test_step4_sandbox_test_zero_model_receipt_reconciles(tmp_path):
    from core.self_dev.github_inbox import _reconcile_milestone_budget
    from core.self_dev.worker_registry import WorkerJobRecord, WorkerJobRegistry, compute_receipt_sha256

    res_dir = tmp_path / "data" / "github_inbox"
    res_dir.mkdir(parents=True)
    res_file = res_dir / "pilot_budget_reservations.json"
    res_file.write_text(json.dumps({
        "TASK-S4": {"goal_key": "mission_progress_telemetry", "calls": 1, "tokens": 15000, "status": "RESERVED"}
    }), encoding="utf-8")

    reg = WorkerJobRegistry(workspace_root=tmp_path)
    j2, _ = reg.create_or_load_job(WorkerJobRecord(
        milestone_id="MS-S4", subtask_id="STEP-2-PROPOSE", invocation_id="INV-S4-2",
        run_nonce="N2", worker_type="agy_cli", execution_policy="SANDBOXED",
    ))
    r2 = reg.receipt_path_for("INV-S4-2")
    r2.parent.mkdir(parents=True, exist_ok=True)
    d2 = {"invocation_id": j2.invocation_id, "run_nonce": j2.run_nonce, "model": "gemini-4-hydrogen-low", "usage": {"total_tokens": 16600}}
    d2["receipt_sha256"] = compute_receipt_sha256(d2)
    r2.write_text(json.dumps(d2), encoding="utf-8")

    j4, _ = reg.create_or_load_job(WorkerJobRecord(
        milestone_id="MS-S4", subtask_id="STEP-4-SANDBOX-TEST", invocation_id="INV-S4-4",
        run_nonce="N4", worker_type="subprocess_raw", execution_policy="SANDBOXED",
    ))
    d4 = {"invocation_id": j4.invocation_id, "run_nonce": j4.run_nonce, "model": "deterministic-subprocess", "usage": {"usage_source": "zero_model"}}
    d4["receipt_sha256"] = compute_receipt_sha256(d4)
    reg.receipt_path_for("INV-S4-4").write_text(json.dumps(d4), encoding="utf-8")

    assert _reconcile_milestone_budget(tmp_path, "TASK-S4", "MS-S4", report=MagicMock(), exc=None) is True
    assert "TASK-S4" not in json.loads(res_file.read_text(encoding="utf-8"))


def test_git_native_commit_tree_identity_and_dirty_rejection(tmp_path):
    import os
    import subprocess
    from datetime import datetime, timedelta, timezone
    from unittest.mock import patch
    from core.self_dev.dev_activation import DevActivationWorkflow

    subprocess.check_call(["git", "init", str(tmp_path)])
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"])
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "user.name", "MILO Test"])
    for rel in [
        ".gitattributes",
        ".gitignore",
        "core/__init__.py",
        "core/self_dev/__init__.py",
        "scripts/run_milo_supervised_worker.py",
        "scripts/self_dev_step.py",
        "config/github_inbox.json",
        "config/model_routing.json",
        "config/milo_policy.json",
        "pytest.ini",
    ]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".json"):
            p.write_bytes(b"{}\n")
        elif rel.endswith(".py"):
            p.write_bytes(b"# ok\n")
        elif rel == ".gitignore":
            p.write_bytes(b"__pycache__/\n*.pyc\n")
        else:
            p.write_bytes(b"* text=auto eol=lf\n")
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "--", "."])
    subprocess.check_call(["git", "-C", str(tmp_path), "commit", "-m", "rollback-checkpoint"])
    rb_commit = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()
    rb_tree = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD^{tree}"], text=True).strip()

    wf = DevActivationWorkflow(workspace_root=tmp_path)

    # Single-commit repo without parent or rollback ref MUST fail rollback verification
    no_rb = wf.validate_git_native_baseline(expected_commit_sha=rb_commit, expected_tree_sha=rb_tree)
    assert no_rb.rollback_baseline_verified is False
    assert no_rb.is_valid is False
    assert "missing_rollback_checkpoint" in no_rb.missing_artifacts

    # Create second baseline commit so HEAD~1 provides a real rollback checkpoint
    (tmp_path / "core" / "mod.py").write_bytes(b"VAL = 1\n")
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "--", "core/mod.py"])
    subprocess.check_call(["git", "-C", str(tmp_path), "commit", "-m", "baseline"])
    commit_sha = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()
    tree_sha = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD^{tree}"], text=True).strip()

    ok_res = wf.validate_git_native_baseline(
        expected_commit_sha=commit_sha,
        expected_tree_sha=tree_sha,
        expected_rollback_commit_sha=rb_commit,
    )
    assert ok_res.rollback_baseline_verified is True
    assert ok_res.is_valid is True

    # Missing expected SHAs or disabled dependency closure must fail closed
    assert wf.validate_git_native_baseline(expected_commit_sha=None, expected_tree_sha=tree_sha).is_valid is False
    assert wf.validate_git_native_baseline(expected_commit_sha=commit_sha, expected_tree_sha=None).is_valid is False
    assert wf.validate_git_native_baseline(
        expected_commit_sha=commit_sha,
        expected_tree_sha=tree_sha,
        require_dependency_closure=False,
    ).is_valid is False

    # Unverified/fake rollback checkpoint must fail closed
    bad_rb = wf.validate_git_native_baseline(
        expected_commit_sha=commit_sha,
        expected_tree_sha=tree_sha,
        expected_rollback_commit_sha="f" * 40,
    )
    assert bad_rb.rollback_baseline_verified is False
    assert bad_rb.is_valid is False

    # Enumerated external mutable data/auth paths remain allowed
    (tmp_path / "data" / "worker_jobs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "worker_jobs" / "state.json").write_text("{}", encoding="utf-8")
    (tmp_path / "config" / "remote_pilot_authorization.json").write_text(json.dumps({
        "authorization_id": "PILOT-GIT",
        "authorized_workspace_root": str(tmp_path),
        "authorized_commit_sha": commit_sha,
        "authorized_tree_sha": tree_sha,
        "authorized_rollback_commit_sha": rb_commit,
        "authorized_goal_keys": ["mission_progress_telemetry"],
        "max_tokens_per_call": 15000,
        "window_start": "2026-11-28T06:00:00+00:00",
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(),
        "max_coding_calls": 1,
        "max_aggregate_tokens": 15000,
        "reserved_remaining_tokens": 15000,
    }), encoding="utf-8")
    r_git = reserve_remote_pilot_budget(tmp_path, task_id="T-GIT-1", goal_key="mission_progress_telemetry", requested_calls=1, requested_tokens=15000)
    assert r_git["calls"] == 1
    assert r_git["commit_sha"] == commit_sha
    assert r_git["tree_sha"] == tree_sha
    assert os.path.normcase(r_git["workspace_root"]) == os.path.normcase(str(tmp_path.resolve()))

    # Out-of-scope goal_key or workspace mismatch must be rejected
    with pytest.raises(PermissionError, match="outside externally authorized scope"):
        reserve_remote_pilot_budget(tmp_path, task_id="T-GIT-SCOPE", goal_key="memory_index_stats", requested_calls=1, requested_tokens=15000)

    # Untracked shadow module in core/ must fail closed
    shadow_py = tmp_path / "core" / "shadow_evil.py"
    shadow_py.write_bytes(b"EVIL = True\n")
    sh_res = wf.validate_git_native_baseline(expected_commit_sha=commit_sha, expected_tree_sha=tree_sha)
    assert sh_res.is_valid is False
    assert any("untracked_shadow_input:core/shadow_evil.py" == x for x in sh_res.mismatched_artifacts)
    shadow_py.unlink()

    # Ignored bytecode shadow in core/__pycache__/ must fail closed
    pyc_dir = tmp_path / "core" / "__pycache__"
    pyc_dir.mkdir(parents=True, exist_ok=True)
    pyc_file = pyc_dir / "mod.cpython-314.pyc"
    pyc_file.write_bytes(b"\x00\x00\x00\x00")
    ig_res = wf.validate_git_native_baseline(expected_commit_sha=commit_sha, expected_tree_sha=tree_sha)
    assert ig_res.is_valid is False
    assert any("ignored_shadow_input:core/__pycache__" in x for x in ig_res.mismatched_artifacts)
    pyc_file.unlink()
    pyc_dir.rmdir()

    # Reparse point / symlink detection rejects shadowed/escaping files
    with patch("core.self_dev.dev_activation._is_reparse_or_symlink", side_effect=lambda p: p.name == "mod.py"):
        rp_res = wf.validate_git_native_baseline(expected_commit_sha=commit_sha, expected_tree_sha=tree_sha)
        assert rp_res.is_valid is False
        assert any("reparse_or_escape_file:core/mod.py" == x for x in rp_res.mismatched_artifacts)

    # Dirty tracked file must fail closed
    (tmp_path / "core" / "__init__.py").write_bytes(b"# dirty\n")
    bad_res = wf.validate_git_native_baseline(expected_commit_sha=commit_sha, expected_tree_sha=tree_sha)
    assert bad_res.is_valid is False
    assert "dirty_tracked_file:core/__init__.py" in bad_res.mismatched_artifacts


def test_qualified_ast_symbol_ownership_validation(tmp_path):
    import hashlib
    from core.self_dev.models import ProposalStatus, SelfDevProposal
    from core.self_dev.patch_pipeline import IsolatedPatchPipeline, PatchValidationError

    (tmp_path / "core" / "context").mkdir(parents=True)
    target = tmp_path / "core" / "context" / "memory_index.py"
    orig = (
        "class OtherClass:\n"
        "    def keep(self) -> None:\n"
        "        pass\n\n"
        "class MemoryIndex:\n"
        "    def delete_record(self, record_id: str) -> None:\n"
        "        pass\n"
    ).encode("utf-8")
    target.write_bytes(orig)
    sha = hashlib.sha256(orig).hexdigest()
    pipe = IsolatedPatchPipeline(workspace_root=str(tmp_path))

    # 1. Valid AST ownership: list_namespaces defined directly on MemoryIndex
    good_prop = SelfDevProposal(
        proposal_id="PROP-AST-OK",
        title="Valid AST method ownership",
        description="Test AST ownership",
        category="DEV_OBJECTIVE",
        target_files=["core/context/memory_index.py"],
        diffs={
            "core/context/memory_index.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "MemoryIndex.list_namespaces",
                "anchor_text": "    def delete_record(self, record_id: str) -> None:\n        pass",
                "replacement_text": (
                    "    def delete_record(self, record_id: str) -> None:\n        pass\n\n"
                    "    def list_namespaces(self) -> list[str]:\n        return []"
                ),
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    prev = pipe.preview_proposal(good_prop, preview_dir=tmp_path / "prev_ok", allowed_targets=["core/context/memory_index.py"])
    assert prev["trusted_source_untouched"] is True

    # 2. Method defined inside OtherClass MUST fail MemoryIndex.list_namespaces ownership
    wrong_owner = SelfDevProposal(
        proposal_id="PROP-AST-WRONG-CLS",
        title="Wrong class ownership",
        description="Should fail AST ownership",
        category="DEV_OBJECTIVE",
        target_files=["core/context/memory_index.py"],
        diffs={
            "core/context/memory_index.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "MemoryIndex.list_namespaces",
                "anchor_text": "    def keep(self) -> None:\n        pass",
                "replacement_text": (
                    "    def keep(self) -> None:\n        pass\n\n"
                    "    def list_namespaces(self) -> list[str]:\n        return []"
                ),
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    with pytest.raises(PatchValidationError, match="AST ownership verification failed"):
        pipe.preview_proposal(wrong_owner, preview_dir=tmp_path / "prev_wrong_cls", allowed_targets=["core/context/memory_index.py"])

    # 3. Substring/comment-only mention MUST fail AST ownership
    comment_only = SelfDevProposal(
        proposal_id="PROP-AST-COMMENT",
        title="Comment substring only",
        description="Should fail AST ownership",
        category="DEV_OBJECTIVE",
        target_files=["core/context/memory_index.py"],
        diffs={
            "core/context/memory_index.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "MemoryIndex.list_namespaces",
                "anchor_text": "    def delete_record(self, record_id: str) -> None:\n        pass",
                "replacement_text": "    def delete_record(self, record_id: str) -> None:\n        # MemoryIndex.list_namespaces placeholder\n        pass",
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    with pytest.raises(PatchValidationError, match="AST ownership verification failed"):
        pipe.preview_proposal(comment_only, preview_dir=tmp_path / "prev_comment", allowed_targets=["core/context/memory_index.py"])


def test_reservation_before_coordinator_and_runtime_state_in_data(tmp_path):
    import subprocess
    from datetime import datetime, timedelta, timezone
    from core.coordinator import MiloCoordinator
    from core.self_dev.dev_activation import DevActivationWorkflow

    subprocess.check_call(["git", "init", str(tmp_path)])
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"])
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "user.name", "MILO Test"])
    for rel in [
        ".gitattributes",
        "core/__init__.py",
        "core/self_dev/__init__.py",
        "scripts/run_milo_supervised_worker.py",
        "scripts/self_dev_step.py",
        "config/github_inbox.json",
        "config/model_routing.json",
        "config/milo_policy.json",
        "pytest.ini",
    ]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel == "config/github_inbox.json":
            p.write_text(json.dumps({
                "enabled": True,
                "repository": "j08daksh-byte/MILO",
                "authorized_users": ["j08daksh-byte"],
                "allowed_task_types": ["dev_goal", "coding_task"],
            }), encoding="utf-8")
        else:
            p.write_bytes(b"{}\n" if rel.endswith(".json") else (b"# ok\n" if rel.endswith(".py") else b"* text=auto eol=lf\n"))
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "--", "."])
    subprocess.check_call(["git", "-C", str(tmp_path), "commit", "-m", "rb"])
    rb_sha = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()
    (tmp_path / "core" / "mod.py").write_bytes(b"X = 1\n")
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "--", "core/mod.py"])
    subprocess.check_call(["git", "-C", str(tmp_path), "commit", "-m", "base"])
    commit_sha = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()
    tree_sha = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD^{tree}"], text=True).strip()

    (tmp_path / "config" / "remote_pilot_authorization.json").write_text(json.dumps({
        "authorization_id": "PILOT-ORDER",
        "authorized_workspace_root": str(tmp_path),
        "authorized_commit_sha": commit_sha,
        "authorized_tree_sha": tree_sha,
        "authorized_rollback_commit_sha": rb_sha,
        "authorized_goal_keys": ["memory_index_list_namespaces"],
        "window_start": "2026-11-28T06:00:00+00:00",
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(),
        "max_coding_calls": 2,
        "max_aggregate_tokens": 30000,
        "reserved_remaining_tokens": 30000,
    }), encoding="utf-8")

    # 1. MiloCoordinator initialization keeps runtime state strictly in data/context_state/, not untracked memory/
    coord = MiloCoordinator(workspace_root=str(tmp_path))
    assert not (tmp_path / "memory" / "state").exists()
    assert (tmp_path / "data" / "context_state" / "state" / "project_state.json").exists()
    assert DevActivationWorkflow(workspace_root=tmp_path).validate_git_native_baseline(
        expected_commit_sha=commit_sha,
        expected_tree_sha=tree_sha,
        expected_rollback_commit_sha=rb_sha,
    ).is_valid is True

    # 2. execute_task reserves BEFORE coordinator init and cleans up reservation if coordinator init raises
    mgr = GitHubInboxManager(workspace_root=tmp_path, client=MagicMock())
    req = GitHubTaskRequest(
        task_id="GH-COMMENT-3-ORDER",
        issue_number=3,
        comment_id=999001,
        author="j08daksh-byte",
        task_type="dev_goal",
        payload={"envelope": {"milo_task_version": 1, "action": "dev_goal", "goal_key": "memory_index_list_namespaces"}},
        raw_text="",
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    from unittest.mock import patch
    with patch("core.coordinator.MiloCoordinator", side_effect=RuntimeError("boom_on_init")):
        with pytest.raises(RuntimeError, match="boom_on_init"):
            mgr.execute_task(req)
    res_file = tmp_path / "data" / "github_inbox" / "pilot_budget_reservations.json"
    assert json.loads(res_file.read_text(encoding="utf-8")) == {}


def test_intervention_audio_workspace_preference_binding_and_durable_fallback(tmp_path, monkeypatch):
    from core.control_room.preferences import NotificationPreferencesStore
    from core.self_dev.attention import AttentionCategory, FounderAttentionQueue
    from core.self_dev.master_audio_gate import MasterAudioGate

    (tmp_path / "data" / "attention").mkdir(parents=True, exist_ok=True)
    store = NotificationPreferencesStore(tmp_path)
    store.update_preferences({"sound_enabled": True, "do_not_disturb": False, "critical_errors": True})

    # Inside pytest, MasterAudioGate stays muted and writes durable fallback without force or repeats
    assert MasterAudioGate.is_audio_allowed(tmp_path) is False
    q = FounderAttentionQueue(workspace_root=str(tmp_path))
    it1, created1 = q.raise_item(
        category=AttentionCategory.TASK_FAILED,
        milestone_id="MS-NOTIF-1",
        subtask_id="STEP-3-VALIDATE-PREVIEW",
        reason="Preview blocked",
        required_action="Inspect failure",
    )
    assert created1 is True
    inbox_lines = (tmp_path / "data" / "attention" / "notification_inbox.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(inbox_lines) == 1
    rec1 = json.loads(inbox_lines[0])
    assert rec1["delivery_mode"] == "durable_inbox_fallback"
    assert rec1["audio_alert_triggered"] is False

    # Repeated unresolved raise deduplicates cleanly without spamming inbox
    _, created2 = q.raise_item(
        category=AttentionCategory.TASK_FAILED,
        milestone_id="MS-NOTIF-1",
        subtask_id="STEP-3-VALIDATE-PREVIEW",
        reason="Preview blocked",
        required_action="Inspect failure",
    )
    assert created2 is False
    assert len((tmp_path / "data" / "attention" / "notification_inbox.jsonl").read_text(encoding="utf-8").splitlines()) == 1

    # Outside pytest env and without soak, workspace preference binding allows audio without requiring MILO_SOUND_ENABLED
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("UNITTEST_ACTIVE", raising=False)
    monkeypatch.delenv("MILO_SOUND_ENABLED", raising=False)
    assert MasterAudioGate.is_audio_allowed(tmp_path) is True

    # PCM WAV synthesis + winmm device check + PlaySound(SND_MEMORY) path (no test sound emitted)
    import sys
    from unittest.mock import patch
    from core.self_dev import final_only_notifier
    wav_data = final_only_notifier._build_three_beep_wav_bytes()
    assert wav_data[:4] == b"RIFF" and b"WAVE" in wav_data[:16]
    with patch.object(final_only_notifier, "_has_windows_audio_output_device", return_value=False):
        assert final_only_notifier.play_windowless_three_beeps(workspace_root=tmp_path) is False
    if "winsound" in sys.modules or sys.platform == "win32":
        import winsound
        with patch.object(final_only_notifier, "_has_windows_audio_output_device", return_value=True), \
             patch.object(winsound, "PlaySound", return_value=None) as mock_ps:
            assert final_only_notifier.play_windowless_three_beeps(workspace_root=tmp_path) is True
            mock_ps.assert_called_once()

    store.update_preferences({"do_not_disturb": True})
    assert MasterAudioGate.is_audio_allowed(tmp_path) is False
