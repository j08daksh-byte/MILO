"""Tests for P0 Autonomous Development Unblock: structured envelope, free-quota, deduplication & recovery."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from unittest.mock import MagicMock

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.github_inbox import GitHubInboxManager, parse_structured_task_envelope
from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, build_dev_goal_milestone


def test_structured_coding_task_envelope_validation_and_bounds():
    valid_comment = (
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
    parsed = parse_structured_task_envelope(valid_comment, is_comment=True)
    assert parsed is not None
    assert parsed["task_type"] == "coding_task"
    assert parsed["goal_key"] == "pilot_recovery_dedup"
    assert parsed["model_calls_allowed"] == 1
    assert parsed["token_budget"] == 15000
    assert parsed["production_access"] == "none"

    # Non-executable coordination note (like #7235253781) is safely ignored
    coord_note = "## CTO — Bounded DEV pilot readiness request\nNon-executable coordination note; not an activation envelope."
    assert parse_structured_task_envelope(coord_note, is_comment=True) is None

    # Excessive token budget (>15000), >1 model call, or production access are rejected
    bad_tokens = valid_comment.replace("token_budget: 15000", "token_budget: 25000")
    assert parse_structured_task_envelope(bad_tokens, is_comment=True) is None
    bad_calls = valid_comment.replace("model_calls_allowed: 1", "model_calls_allowed: 2")
    assert parse_structured_task_envelope(bad_calls, is_comment=True) is None
    bad_prod = valid_comment.replace("production_access: none", "production_access: write")
    assert parse_structured_task_envelope(bad_prod, is_comment=True) is None


def test_pilot_recovery_dedup_goal_template_and_milestone_bounds():
    tpl = ALLOWED_DEV_GOAL_TEMPLATES["pilot_recovery_dedup"]
    assert tpl.model == "gemini-4-hydrogen-low"
    assert tpl.token_budget == 15000
    assert tpl.max_retries == 0
    assert tpl.execution_policy == "READ_ONLY"
    assert tpl.allowed_target_files == (
        "core/self_dev/restart_dedup_journal.py",
        "tests/test_restart_dedup_journal.py",
    )

    ms = build_dev_goal_milestone(
        workspace_root=_WS,
        goal_text=tpl.title,
        goal_key="pilot_recovery_dedup",
        milestone_id="MS-TEST-PILOT-DEDUP",
        approved=True,
        force_fresh=True,
    )
    assert ms.milestone_id == "MS-TEST-PILOT-DEDUP"
    assert len(ms.subtasks) == 5
    assert ms.subtasks[-1].subtask_id == "STEP-5-FOUNDER-GATE"


def test_github_inbox_restart_safe_duplicate_prevention(tmp_path: Path):
    """Verify processed_state.json persists across manager restarts and prevents duplicate execution."""
    cfg_path = tmp_path / "config" / "github_inbox.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    state_path = tmp_path / "data" / "github_inbox" / "processed_state.json"
    cfg_path.write_text(
        json.dumps(
            {
                "enabled": True,
                "repository": "j08daksh-byte/MILO",
                "authorized_users": ["j08daksh-byte"],
                "allowed_task_types": ["status", "verify_tests", "coding_task"],
                "state_path": str(state_path),
            }
        ),
        encoding="utf-8",
    )

    mock_client = MagicMock()
    mock_client.list_issues.return_value = [{"number": 1, "body": "status", "user": {"login": "j08daksh-byte"}}]
    mock_client.list_comments.return_value = [
        {
            "id": 990001,
            "user": {"login": "j08daksh-byte"},
            "body": "<!-- milo-task-execute -->\n```yaml\nmilo_task_version: 1\ntask_type: status\n```\n",
        }
    ]
    mock_client.post_comment.return_value = {"id": 990002, "html_url": "https://github.com/j08daksh-byte/MILO/issues/1#issuecomment-990002"}

    mgr1 = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)
    res1 = mgr1.poll_and_execute_once()
    assert len(res1["executed"]) == 1
    assert mock_client.post_comment.call_count == 1

    # Simulate process restart: new GitHubInboxManager instance loads persisted state_path
    mgr2 = GitHubInboxManager(workspace_root=tmp_path, client=mock_client)
    res2 = mgr2.poll_and_execute_once()
    assert len(res2["executed"]) == 0
    assert mock_client.post_comment.call_count == 1
