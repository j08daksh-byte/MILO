"""Deterministic regression tests for reusable remote preflight and pilot budget reconciliation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.founder_auth import DEFAULT_CANDIDATE_ID
from core.self_dev.github_inbox import GitHubInboxManager, build_remote_preflight_receipt


def test_remote_preflight_passes_and_reconciles_budget():
    md = build_remote_preflight_receipt(_WS, goal_key="pilot_recovery_dedup", current_poll_pid=os.getpid())
    assert "PREFLIGHT_PASS" in md
    assert DEFAULT_CANDIDATE_ID in md
    assert "PatchValidationError enforced" in md
    assert "2/5` calls" in md
    assert "27133/75000` tokens" in md
    assert "`3` calls, `47867` tokens" in md
    assert "2026-11-29T18:00:00+05:30" in md
    assert "0 model calls" in md


def test_remote_preflight_reusable_and_rejects_unknown_goal():
    ok_md = build_remote_preflight_receipt(_WS, goal_key="memory_mission_clarity", current_poll_pid=os.getpid())
    assert "PREFLIGHT_PASS" in ok_md

    bad_md = build_remote_preflight_receipt(_WS, goal_key="nonexistent_goal_xyz", current_poll_pid=os.getpid())
    assert "PREFLIGHT_FAIL" in bad_md
    assert "unknown_goal_key:nonexistent_goal_xyz" in bad_md


def test_remote_preflight_distinguishes_own_poll_lock_from_conflicting_lock(tmp_path: Path):
    """GitHubInboxManager.poll_and_execute_once holds poll.lock during preflight; must report OWN_DIAGNOSTIC_POLL_LOCK."""
    cfg_path = tmp_path / "config" / "github_inbox.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    state_path = tmp_path / "data" / "github_inbox" / "processed_state.json"
    cfg_path.write_text(
        json.dumps(
            {
                "enabled": True,
                "repository": "j08daksh-byte/MILO",
                "authorized_users": ["j08daksh-byte"],
                "allowed_task_types": ["preflight"],
                "state_path": str(state_path),
            }
        ),
        encoding="utf-8",
    )

    mock_client = MagicMock()
    mock_client.list_issues.return_value = [{"number": 1, "body": "status", "user": {"login": "j08daksh-byte"}}]
    mock_client.list_comments.return_value = [
        {
            "id": 770001,
            "user": {"login": "j08daksh-byte"},
            "body": (
                "<!-- milo-task-execute -->\n"
                "```yaml\n"
                "milo_task_version: 1\n"
                "task_type: preflight\n"
                "goal_key: pilot_recovery_dedup\n"
                "```\n"
            ),
        }
    ]
    mock_client.post_comment.return_value = {"id": 770002, "html_url": "https://github.com/j08daksh-byte/MILO/issues/1#issuecomment-770002"}

    mgr = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)
    res = mgr.poll_and_execute_once()
    assert len(res["executed"]) == 1
    posted = mock_client.post_comment.call_args[0][2]
    assert "OWN_DIAGNOSTIC_POLL_LOCK" in posted
    assert "CONFLICTING_LOCK" not in posted
