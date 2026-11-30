"""Deterministic regression tests for P0 Autonomous Development Root Cause Remediation."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.github_inbox import GitHubInboxManager, build_system_coding_task_receipt
from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, build_dev_goal_milestone
from core.self_dev.models import ProposalStatus, SelfDevProposal
from core.self_dev.patch_pipeline import IsolatedPatchPipeline, PatchValidationError


def test_pilot_recovery_dedup_prompt_does_not_leak_memory_index():
    """Ensure STEP-2-PROPOSE prompt for pilot_recovery_dedup never references memory_index.py."""
    tpl = ALLOWED_DEV_GOAL_TEMPLATES["pilot_recovery_dedup"]
    ms = build_dev_goal_milestone(
        workspace_root=_WS,
        goal_text=tpl.title,
        goal_key="pilot_recovery_dedup",
        milestone_id="MS-REMEDIATION-PROMPT-CHECK",
        approved=True,
        force_fresh=True,
    )
    step2 = next(s for s in ms.subtasks if s.subtask_id == "STEP-2-PROPOSE")
    assert "core/self_dev/restart_dedup_journal.py" in step2.objective
    assert "tests/test_restart_dedup_journal.py" in step2.objective
    assert "memory_index.py" not in step2.objective
    assert "test_persistent_memory_and_recovery.py" not in step2.objective


def test_patch_pipeline_rejects_undeclared_target_file_diff(tmp_path: Path):
    """Preserve strict target-file validation: undeclared diff keys must fail closed."""
    pipeline = IsolatedPatchPipeline(workspace_root=_WS)
    bad_proposal = SelfDevProposal(
        proposal_id="PROP-BAD-TARGET",
        title="Unauthorized target diff",
        description="Should fail validation",
        category="RECOVERY_RELIABILITY",
        target_files=["core/self_dev/restart_dedup_journal.py"],
        diffs={"core/context/memory_index.py": "def bad(): pass"},
        status=ProposalStatus.DRAFT,
    )
    with pytest.raises(PatchValidationError):
        pipeline.preview_proposal(
            bad_proposal,
            preview_dir=tmp_path / "preview",
            allowed_targets=["core/self_dev/restart_dedup_journal.py"],
        )


def test_coding_task_receipt_never_contradicts_failed_staging(tmp_path: Path):
    """Failed / NOT_RUN coding tasks must never claim staging artifacts were persisted."""
    (tmp_path / "data" / "self_dev_runs" / "MS-FAIL-01").mkdir(parents=True, exist_ok=True)
    report = SimpleNamespace(state="FAILED", error="PatchValidationError: bad target")
    md = build_system_coding_task_receipt(
        workspace_root=tmp_path,
        task_id="GH-COMMENT-1-999",
        goal_key="pilot_recovery_dedup",
        milestone_id="MS-FAIL-01",
        report=report,
    )
    assert "No staging artifacts persisted" in md
    assert "Proposal diff, sandbox receipt, and manifest SHA256 persisted in staging" not in md


def test_remote_diagnose_task_and_restart_dedup(tmp_path: Path):
    """Verify task_type: diagnose runs deterministically ($0.00, 0 calls) and deduplicates across restarts."""
    cfg_path = tmp_path / "config" / "github_inbox.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    state_path = tmp_path / "data" / "github_inbox" / "processed_state.json"
    cfg_path.write_text(
        json.dumps(
            {
                "enabled": True,
                "repository": "j08daksh-byte/MILO",
                "authorized_users": ["j08daksh-byte"],
                "allowed_task_types": ["status", "diagnose", "coding_task"],
                "state_path": str(state_path),
            }
        ),
        encoding="utf-8",
    )
    ms_dir = tmp_path / "data" / "self_dev_runs" / "MS-DIAG-01"
    ms_dir.mkdir(parents=True, exist_ok=True)
    (ms_dir / "context_and_proposal.json").write_text(
        json.dumps({"goal_key": "pilot_recovery_dedup", "allowed_targets": ["core/self_dev/restart_dedup_journal.py"]}),
        encoding="utf-8",
    )

    mock_client = MagicMock()
    mock_client.list_issues.return_value = [{"number": 1, "body": "status", "user": {"login": "j08daksh-byte"}}]
    mock_client.list_comments.return_value = [
        {
            "id": 880001,
            "user": {"login": "j08daksh-byte"},
            "body": (
                "<!-- milo-task-execute -->\n"
                "```yaml\n"
                "milo_task_version: 1\n"
                "task_type: diagnose\n"
                "milestone_id: MS-DIAG-01\n"
                "```\n"
            ),
        }
    ]
    mock_client.post_comment.return_value = {"id": 880002, "html_url": "https://github.com/j08daksh-byte/MILO/issues/1#issuecomment-880002"}

    mgr1 = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)
    res1 = mgr1.poll_and_execute_once()
    assert len(res1["executed"]) == 1
    posted_body = mock_client.post_comment.call_args[0][2]
    assert "MILO Remote Diagnostic Report" in posted_body
    assert "MS-DIAG-01" in posted_body
    assert "0 calls" in posted_body

    mgr2 = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)
    res2 = mgr2.poll_and_execute_once()
    assert len(res2["executed"]) == 0
