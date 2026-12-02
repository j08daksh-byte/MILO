import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.self_dev.github_inbox import (
    BatchAuthorizationRejection,
    GitHubInboxManager,
    _resolve_scoped_task_definition,
    build_canonical_milestone_id,
    build_system_coding_task_receipt,
)
from core.self_dev.goal_intake import AllowedDevGoalTemplate, build_dev_goal_milestone
from core.self_dev.models import ProposalStatus, SelfDevProposal
from core.self_dev.patch_pipeline import FounderApprovalGate, IsolatedPatchPipeline


def _init_git(ws: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=str(ws), check=True, capture_output=True)
    (ws / "README.md").write_text("hi\n", encoding="utf-8")
    (ws / "tests").mkdir(exist_ok=True)
    (ws / "tests" / "test_scoped_sample.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    (ws / "core").mkdir(exist_ok=True)
    (ws / "core" / "sample.py").write_text("def hello():\n    return 'a'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(ws), check=True, capture_output=True)


def test_scoped_contract_positive_and_negative_with_real_stage(tmp_path: Path):
    _init_git(tmp_path)
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "remote_pilot_authorization.json").write_text(
        json.dumps({
            "authorization_id": "SCOPED-TEST-01",
            "scoped_tasks": {
                "SCOPED-01": {
                    "goal_key": "custom_scoped_utility",
                    "title": "Bounded utility update",
                    "description": "Update core/sample.py",
                    "allowed_target_files": ["core/sample.py"],
                    "test_target": "tests/test_scoped_sample.py",
                    "model": "gemini-4-hydrogen-low",
                    "token_budget": 15000,
                }
            },
        }),
        encoding="utf-8",
    )

    # Negative: remote envelope cannot override allowed_target_files, test_target, model, or token_budget
    with pytest.raises(PermissionError, match="cannot override"):
        _resolve_scoped_task_definition(tmp_path, "SCOPED-01", {"allowed_target_files": ["core/other.py"]}, "custom_scoped_utility")
    with pytest.raises(PermissionError, match="exceeds scoped task"):
        _resolve_scoped_task_definition(tmp_path, "SCOPED-01", {"token_budget": 20000}, "custom_scoped_utility")
    with pytest.raises(BatchAuthorizationRejection):
        _resolve_scoped_task_definition(tmp_path, "UNKNOWN-99", {}, "custom_scoped_utility")

    # Positive: resolve scoped contract -> build_dev_goal_milestone -> real IsolatedPatchPipeline.stage_proposal -> verified receipt
    spec = _resolve_scoped_task_definition(tmp_path, "SCOPED-01", {"token_budget": 15000}, "custom_scoped_utility")
    assert spec is not None
    tpl = AllowedDevGoalTemplate(
        goal_key="custom_scoped_utility",
        title=spec["title"],
        description=spec["description"],
        allowed_target_files=tuple(spec["allowed_target_files"]),
        required_keywords=(),
        model=spec["model"],
        token_budget=spec["token_budget"],
    )
    ms_id = build_canonical_milestone_id("SCOPED-01", "custom_scoped_utility")
    ms = build_dev_goal_milestone(tmp_path, tpl.title, goal_key="custom_scoped_utility", milestone_id=ms_id, approved=True, scoped_template=tpl, test_target=spec["test_target"])
    step4 = next(s for s in ms.subtasks if s.subtask_id == "STEP-4-SANDBOX-TEST")
    assert "tests/test_scoped_sample.py" in json.dumps(step4.__dict__)

    pid = f"PROP-{ms_id}"
    sid = f"STAGE-{ms_id}"
    gate = FounderApprovalGate(workspace_root=tmp_path)
    gate.submit_proposal(
        SelfDevProposal(
            proposal_id=pid,
            title=tpl.title,
            description=tpl.description,
            category="DEV_OBJECTIVE",
            target_files=["core/sample.py"],
            diffs={"core/sample.py": "def hello():\n    return 'b'\n"},
            status=ProposalStatus.DRAFT,
        )
    )
    pipe = IsolatedPatchPipeline(workspace_root=tmp_path)
    staged = pipe.stage_proposal(pid, staging_id=sid, dry_run_fixture=True, run_isolated_tests=False)
    rdir = tmp_path / "data" / "self_dev_runs" / ms_id
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "stage_test_report.json").write_text(json.dumps({"proposal_id": pid, "staging_id": sid}), encoding="utf-8")

    receipt = build_system_coding_task_receipt(tmp_path, task_id="SCOPED-01", goal_key="custom_scoped_utility", milestone_id=ms_id, report=None)
    assert f"**Workspace:** `{tmp_path.name}`" in receipt
    assert "Proposal JSON SHA-256:" in receipt
    assert "Diff Bundle SHA-256:" in receipt
    assert "(`VERIFIED`)" in receipt
    assert "INTERVENTION_ONLY" in receipt
    assert "DISABLED (OFF)" not in receipt


def test_inbox_end_to_end_posts_verified_evidence_mock_transport(tmp_path: Path):
    _init_git(tmp_path)
    ms_id = build_canonical_milestone_id("T-RELAY-01", "memory_mission_clarity")
    pid = f"PROP-{ms_id}"
    sid = f"STAGE-{ms_id}"
    gate = FounderApprovalGate(workspace_root=tmp_path)
    gate.submit_proposal(
        SelfDevProposal(
            proposal_id=pid,
            title="t",
            description="d",
            category="DEV_OBJECTIVE",
            target_files=["core/sample.py"],
            diffs={"core/sample.py": "def hello():\n    return 'c'\n"},
            status=ProposalStatus.DRAFT,
        )
    )
    IsolatedPatchPipeline(workspace_root=tmp_path).stage_proposal(pid, staging_id=sid, dry_run_fixture=True, run_isolated_tests=False)
    rdir = tmp_path / "data" / "self_dev_runs" / ms_id
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "stage_test_report.json").write_text(json.dumps({"proposal_id": pid, "staging_id": sid}), encoding="utf-8")

    mock_client = MagicMock()
    mock_client.list_issues.return_value = [{"number": 2, "title": "Inbox", "body": "", "user": {"login": "j08daksh-byte"}}]
    mock_client.list_comments.return_value = [
        {
            "id": 9001,
            "user": {"login": "j08daksh-byte"},
            "body": (
                "<!-- milo-task-execute -->\n```yaml\n"
                "milo_task_version: 1\ntask_id: T-RELAY-01\ntask_type: dev_goal\n"
                "goal_key: memory_mission_clarity\nmodel_calls_allowed: 1\ntoken_budget: 15000\nproduction_access: none\n```"
            ),
        }
    ]
    mock_client.post_comment.return_value = {"id": 9002, "html_url": "https://example.test/9002"}
    fake_report = MagicMock(state="AWAITING_APPROVAL", elapsed_seconds=1.0, active_seconds=0.8)

    mgr = GitHubInboxManager(
        workspace_root=tmp_path,
        client=mock_client,
        config={"enabled": True, "repository": "j08daksh-byte/MILO", "authorized_users": ["j08daksh-byte"], "allowed_task_types": ["status", "dev_goal"], "state_path": "data/github_inbox/processed_state.json"},
    )
    with (
        patch("core.self_dev.github_inbox.reserve_remote_pilot_budget", return_value={"status": "RESERVED"}),
        patch("core.self_dev.github_inbox._reconcile_milestone_budget", return_value=True),
        patch("core.coordinator.MiloCoordinator"),
        patch("core.self_dev.supervisor.AutonomousDevSupervisor") as mock_sup_cls,
    ):
        mock_sup_cls.return_value.run_milestone.return_value = fake_report
        res = mgr.poll_and_execute_once()

    assert res["executed_count"] == 1
    posted_body = mock_client.post_comment.call_args.args[2]
    assert "Proposal JSON SHA-256:" in posted_body
    assert "Diff Bundle SHA-256:" in posted_body
    assert "(`VERIFIED`)" in posted_body
