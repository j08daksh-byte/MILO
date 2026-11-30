"""End-to-end task identity & execution integrity tests using actual conflicting IDs 7244707384 & 7245154878."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.attention import AttentionCategory, FounderAttentionQueue
from core.self_dev.gate import FounderApprovalGate
from core.self_dev.github_inbox import (
    GitHubInboxManager,
    build_canonical_milestone_id,
    build_system_coding_task_receipt,
)
from core.self_dev.models import ProposalStatus, SelfDevProposal
from core.self_dev.supervisor import MilestoneReport, MilestoneState


def test_canonical_milestone_id_prevents_7244707384_and_7245154878_collision():
    ms1 = build_canonical_milestone_id("GH-COMMENT-1-7244707384", "pilot_recovery_dedup")
    ms2 = build_canonical_milestone_id("GH-COMMENT-1-7245154878", "pilot_recovery_dedup")
    assert ms1 == "MS-GH-GH-COMMENT-1-7244707384-PILOT_RECOVERY_DEDUP"
    assert ms2 == "MS-GH-GH-COMMENT-1-7245154878-PILOT_RECOVERY_DEDUP"
    assert ms1 != ms2
    assert len(ms1) <= 79 and len(ms2) <= 79

    # Long goal keys remain collision-resistant within 79 chars
    long1 = build_canonical_milestone_id("GH-COMMENT-1-7244707384", "very_long_objective_name_exceeding_normal_limits_alpha")
    long2 = build_canonical_milestone_id("GH-COMMENT-1-7245154878", "very_long_objective_name_exceeding_normal_limits_alpha")
    assert long1 != long2
    assert len(long1) <= 79 and len(long2) <= 79

    # Ambiguous truncated legacy IDs are rejected
    with pytest.raises(ValueError, match="Ambiguous truncated"):
        build_canonical_milestone_id("GH-COMMENT-1-724", "pilot_recovery_dedup")


def test_receipt_distinguishes_fresh_cache_and_failure(tmp_path: Path):
    ms_fail = "MS-GH-GH-COMMENT-1-7244707384-PILOT_RECOVERY_DEDUP"
    (tmp_path / "data" / "self_dev_runs" / ms_fail).mkdir(parents=True, exist_ok=True)
    fail_md = build_system_coding_task_receipt(
        workspace_root=tmp_path,
        task_id="GH-COMMENT-1-7244707384",
        goal_key="pilot_recovery_dedup",
        milestone_id=ms_fail,
        report=SimpleNamespace(state="FAILED", error="Stage failed"),
    )
    assert "Failed Execution (0 model calls)" in fail_md
    assert "Cached / Recovered Proposal" not in fail_md

    # Fresh generation receipt
    ms_fresh = "MS-GH-GH-COMMENT-1-7245154878-PILOT_RECOVERY_DEDUP"
    (tmp_path / "data" / "self_dev_runs" / ms_fresh).mkdir(parents=True, exist_ok=True)
    rdir = tmp_path / "data" / "worker_jobs" / "receipts"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / f"{ms_fresh}_STEP-2-PROPOSE_att1.receipt.json").write_text(
        json.dumps({"model": "gemini-4-hydrogen-low", "usage": {"total_tokens": 1200}}),
        encoding="utf-8",
    )
    fresh_md = build_system_coding_task_receipt(
        workspace_root=tmp_path,
        task_id="GH-COMMENT-1-7245154878",
        goal_key="pilot_recovery_dedup",
        milestone_id=ms_fresh,
        report=SimpleNamespace(state="AWAITING_APPROVAL", error=None),
    )
    assert "Fresh Model Generation" in fresh_md


def test_resident_dispatch_e2e_isolation_replay_and_budget_reconciliation(tmp_path: Path):
    """Exercise actual GitHubInboxManager -> Supervisor -> AttentionQueue -> Receipt path without live model calls."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    state_path = tmp_path / "data" / "github_inbox" / "processed_state.json"
    (cfg_dir / "github_inbox.json").write_text(
        json.dumps(
            {
                "enabled": True,
                "repository": "j08daksh-byte/MILO",
                "authorized_users": ["j08daksh-byte"],
                "allowed_task_types": ["coding_task"],
                "state_path": str(state_path),
            }
        ),
        encoding="utf-8",
    )
    import hashlib
    from datetime import datetime, timedelta, timezone
    m_path = tmp_path / "candidate_manifest.json"
    m_path.write_text('{"candidate_id": "RC_TEST"}', encoding="utf-8")
    m_sha = hashlib.sha256(m_path.read_bytes()).hexdigest()
    (cfg_dir / "remote_pilot_authorization.json").write_text(
        json.dumps(
            {
                "authorization_id": "PILOT-E2E",
                "authorized_candidate_id": "RC_TEST",
                "authorized_manifest_sha256": m_sha,
                "window_start": "2026-11-28T06:00:00+00:00",
                "expires_at": (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(),
                "max_coding_calls": 5,
                "max_aggregate_tokens": 75000,
                "reserved_remaining_tokens": 60000,
            }
        ),
        encoding="utf-8",
    )

    # Seed historical defective proposal (from 723) — must NOT contaminate 7244707384 or 7245154878
    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    gate.submit_proposal(
        SelfDevProposal(
            proposal_id="PROP-MS-GH-GH-COMMENT-1-723-PILOT_RECOVERY_DEDUP",
            title="Defective historical proposal",
            description="Contaminated memory_index diff",
            category="RECOVERY_RELIABILITY",
            target_files=["core/self_dev/restart_dedup_journal.py", "tests/test_restart_dedup_journal.py"],
            diffs={"core/context/memory_index.py": "def bad(): pass"},
            status=ProposalStatus.AWAITING_APPROVAL,
        )
    )

    mock_client = MagicMock()
    mock_client.list_issues.return_value = [{"number": 1, "body": "status", "user": {"login": "j08daksh-byte"}}]
    task_body = (
        "<!-- milo-task-execute -->\n"
        "```yaml\n"
        "milo_task_version: 1\n"
        "task_type: coding_task\n"
        "goal_key: pilot_recovery_dedup\n"
        "model_calls_allowed: 1\n"
        "token_budget: 15000\n"
        "production_access: none\n"
        "```\n"
    )
    mock_client.list_comments.return_value = [
        {"id": 7244707384, "user": {"login": "j08daksh-byte"}, "body": task_body},
        {"id": 7245154878, "user": {"login": "j08daksh-byte"}, "body": task_body},
    ]
    posted_comments = []

    def _post(repo, issue, body):
        cid = 900000 + len(posted_comments) + 1
        posted_comments.append((cid, body))
        return {"id": cid, "html_url": f"https://github.com/{repo}/issues/{issue}#issuecomment-{cid}"}

    mock_client.post_comment.side_effect = _post

    seen_milestones = []
    attn_q = FounderAttentionQueue(workspace_root=str(tmp_path))

    def _deterministic_run_milestone(self, milestone_id: str):
        seen_milestones.append(milestone_id)
        # Verify reservation is active during execution
        res_file = tmp_path / "data" / "github_inbox" / "pilot_budget_reservations.json"
        active_res = json.loads(res_file.read_text(encoding="utf-8"))
        assert len(active_res) == 1
        # Record distinct decision object per milestone (notify=False for zero test audio)
        attn_q.raise_item(
            category=AttentionCategory.APPROVAL_REQUIRED,
            milestone_id=milestone_id,
            reason=f"Synthetic E2E gate for {milestone_id}",
            required_action="Approve synthetic test",
            evidence_path=str(tmp_path / "data" / "self_dev_runs" / milestone_id),
            notify=False,
        )
        return MilestoneReport(
            milestone_id=milestone_id,
            state=MilestoneState.AWAITING_APPROVAL,
            completed_subtasks=4,
            total_subtasks=5,
        )

    fake_wf = MagicMock()
    fake_wf.to_dict.return_value = {"candidate_id": "RC_TEST", "is_valid": True, "manifest_path": str(m_path)}

    with patch("core.self_dev.dev_activation.DevActivationWorkflow.validate_release_candidate", return_value=fake_wf), patch(
        "core.self_dev.supervisor.AutonomousDevSupervisor.submit_milestone", return_value=None
    ), patch("core.self_dev.supervisor.AutonomousDevSupervisor.run_milestone", _deterministic_run_milestone):
        mgr = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)
        res1 = mgr.poll_and_execute_once()
        assert len(res1["executed"]) == 2

        # Exact replay does NOT execute twice (even after manager restart)
        mgr_restarted = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)
        res2 = mgr_restarted.poll_and_execute_once()
        assert len(res2["executed"]) == 0

    assert seen_milestones == [
        "MS-GH-GH-COMMENT-1-7244707384-PILOT_RECOVERY_DEDUP",
        "MS-GH-GH-COMMENT-1-7245154878-PILOT_RECOVERY_DEDUP",
    ]
    assert len(posted_comments) == 2
    assert "MS-GH-GH-COMMENT-1-7244707384-PILOT_RECOVERY_DEDUP" in posted_comments[0][1]
    assert "MS-GH-GH-COMMENT-1-7245154878-PILOT_RECOVERY_DEDUP" in posted_comments[1][1]

    # Distinct decision objects per milestone
    items = attn_q.list_items()
    assert len(items) == 2
    assert len({it.item_id for it in items}) == 2

    # Budget reservations cleanly released after execution
    res_after = json.loads((tmp_path / "data" / "github_inbox" / "pilot_budget_reservations.json").read_text(encoding="utf-8"))
    assert res_after == {}
