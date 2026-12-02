import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.self_dev.github_inbox import (
    GitHubInboxManager,
    build_canonical_milestone_id,
    build_system_coding_task_receipt,
)


def _seed_staged_artifacts(ws: Path, task_id: str, goal_key: str) -> tuple[str, str, str]:
    ms_id = build_canonical_milestone_id(task_id, goal_key)
    pid = f"PROP-{ms_id}"
    sid = f"STAGE-{ms_id}"

    pdir = ws / "data" / "proposals"
    pdir.mkdir(parents=True, exist_ok=True)
    pfile = pdir / f"{pid}.json"
    pfile.write_text(json.dumps({"proposal_id": pid, "status": "AWAITING_APPROVAL"}), encoding="utf-8")
    p_sha = hashlib.sha256(pfile.read_bytes()).hexdigest()

    sdir = ws / "data" / "patch_staging" / sid
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "manifest_sha256.json").write_text(
        json.dumps({
            "staging_id": sid,
            "proposal_id": pid,
            "target_files": ["core/example.py"],
            "baseline_hashes": {"core/example.py": "aaa111"},
            "post_hashes": {"core/example.py": "bbb222"},
        }),
        encoding="utf-8",
    )
    (sdir / "patch_bundle.json").write_text(
        json.dumps({
            "test_execution": {
                "passed": True,
                "isolation_mode": "WINDOWS_APPCONTAINER",
                "test_targets": ["tests/test_example.py"],
                "returncode": 0,
            }
        }),
        encoding="utf-8",
    )
    (sdir / "diff_bundle.patch").write_text("--- a/core/example.py\n+++ b/core/example.py\n+def ok(): return True\n", encoding="utf-8")

    rdir = ws / "data" / "self_dev_runs" / ms_id
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "stage_test_report.json").write_text(
        json.dumps({"proposal_id": pid, "staging_id": sid, "status": "SUCCESS", "sandbox_test_passed": True}),
        encoding="utf-8",
    )
    return ms_id, pid, p_sha


def test_coding_receipt_includes_automated_review_evidence_and_actual_identity(tmp_path: Path):
    subprocess.run(["git", "init"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=str(tmp_path), check=True, capture_output=True)
    (tmp_path / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), check=True, capture_output=True)

    ms_id, pid, p_sha = _seed_staged_artifacts(tmp_path, "T-EVID-01", "memory_mission_clarity")
    receipt = build_system_coding_task_receipt(
        workspace_root=tmp_path,
        task_id="T-EVID-01",
        goal_key="memory_mission_clarity",
        milestone_id=ms_id,
        report=None,
    )
    assert f"**Workspace:** `{tmp_path.name}`" in receipt
    assert "dev_workspaces/dev_M2_6" not in receipt
    assert f"**Proposal Bundle SHA-256:** `{p_sha}`" in receipt
    assert "`aaa111` -> `bbb222`" in receipt
    assert "mode=WINDOWS_APPCONTAINER" in receipt
    assert "+def ok(): return True" in receipt


def test_inbox_end_to_end_posts_automated_review_evidence_without_relay(tmp_path: Path):
    ms_id, pid, p_sha = _seed_staged_artifacts(tmp_path, "T-RELAY-01", "memory_mission_clarity")

    mock_client = MagicMock()
    mock_client.list_issues.return_value = [{"number": 2, "title": "Inbox", "body": "", "user": {"login": "j08daksh-byte"}}]
    mock_client.list_comments.return_value = [
        {
            "id": 9001,
            "user": {"login": "j08daksh-byte"},
            "body": (
                "<!-- milo-task-execute -->\n```yaml\n"
                "milo_task_version: 1\n"
                "task_id: T-RELAY-01\n"
                "task_type: dev_goal\n"
                "goal_key: memory_mission_clarity\n"
                "model_calls_allowed: 1\n"
                "token_budget: 15000\n"
                "production_access: none\n```"
            ),
        }
    ]
    mock_client.post_comment.return_value = {"id": 9002, "html_url": "https://example.test/9002"}

    fake_report = MagicMock()
    fake_report.state = "AWAITING_APPROVAL"
    fake_report.elapsed_seconds = 1.2
    fake_report.active_seconds = 1.0

    mgr = GitHubInboxManager(
        workspace_root=tmp_path,
        client=mock_client,
        config={
            "enabled": True,
            "repository": "j08daksh-byte/MILO",
            "authorized_users": ["j08daksh-byte"],
            "allowed_task_types": ["status", "dev_goal"],
            "state_path": "data/github_inbox/processed_state.json",
        },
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
    assert mock_client.post_comment.called
    posted_body = mock_client.post_comment.call_args.args[2]
    assert f"**Proposal Bundle SHA-256:** `{p_sha}`" in posted_body
    assert "`aaa111` -> `bbb222`" in posted_body
    assert "+def ok(): return True" in posted_body
