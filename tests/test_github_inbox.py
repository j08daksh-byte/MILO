"""
Automated Verification for MILO GitHub Issue Inbox Adapter.

Validates:
1. Safe credential acquisition and strict redaction of all secret tokens.
2. Allowlisted user and task intake parsing (status only).
3. Safe rejection of unauthorized commands/users.
4. Strict deduplication across local storage and remote issue comments.
5. Deterministic system status report generation ($0 spend, 0 tokens, no leaks).
6. Supervisor integration idempotency.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest
from unittest.mock import MagicMock, patch

from core.self_dev.github_inbox import (
    DEFAULT_REPO,
    GitHubAuthRequiredError,
    GitHubClient,
    GitHubInboxManager,
    GitHubTaskRequest,
    build_system_status_receipt,
    clear_token_cache,
    get_github_token,
    sanitize_text,
)


def test_sanitize_text_redacts_secrets():
    raw = (
        "Here is a token: gho_123456789012345678901234567890 and "
        "ghp_abcdefabcdefabcdefabcdefabcdef and github_pat_11AAAAAA_BBBBBBBBBBBBBBB. "
        'Also {"token": "secret_session_token_12345"} and '
        "http://127.0.0.1:8766/?bootstrap=secret_bootstrap_123 and password=SuperSecretPassword123"
    )
    sanitized = sanitize_text(raw)
    assert "gho_123" not in sanitized
    assert "ghp_abc" not in sanitized
    assert "github_pat_" not in sanitized
    assert "secret_session_token" not in sanitized
    assert "secret_bootstrap_123" not in sanitized
    assert "SuperSecretPassword123" not in sanitized
    assert "[REDACTED_GH_TOKEN]" in sanitized
    assert "[REDACTED]" in sanitized


def test_get_github_token_from_env(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "gho_mock_test_token_12345678901234")
    tok = get_github_token()
    assert tok == "gho_mock_test_token_12345678901234"


def test_get_github_token_missing(monkeypatch):
    clear_token_cache()
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    with patch("subprocess.Popen") as mock_popen:
        proc_mock = MagicMock()
        proc_mock.communicate.return_value = ("protocol=https\nhost=github.com\n\n", "")
        mock_popen.return_value = proc_mock
        with pytest.raises(GitHubAuthRequiredError):
            get_github_token()


def test_parse_tasks_from_issue_authorized():
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    issue = {
        "number": 1,
        "title": "[MILO-TASK] status report requested",
        "body": "Please provide health status",
        "user": {"login": "j08daksh-byte"},
        "labels": [{"name": "milo-task"}],
        "created_at": "2026-11-23T00:00:00Z",
    }
    tasks = mgr.parse_tasks_from_issue(issue)
    assert len(tasks) == 1
    assert tasks[0].task_type == "status"
    assert tasks[0].author == "j08daksh-byte"
    assert tasks[0].issue_number == 1


def test_parse_tasks_unauthorized_author():
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    issue = {
        "number": 2,
        "title": "[MILO-TASK] run rogue code",
        "body": "do something malicious",
        "user": {"login": "random_untrusted_user"},
        "labels": [{"name": "milo-task"}],
        "created_at": "2026-11-23T00:00:00Z",
    }
    tasks = mgr.parse_tasks_from_issue(issue)
    assert len(tasks) == 0


def test_parse_tasks_from_comments():
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    comments = [
        {
            "id": 101,
            "user": {"login": "j08daksh-byte"},
            "body": "/milo status",
            "created_at": "2026-11-23T00:01:00Z",
        },
        {
            "id": 102,
            "user": {"login": "j08daksh-byte"},
            "body": "Just asking a question, not a task",
            "created_at": "2026-11-23T00:02:00Z",
        },
        {
            "id": 103,
            "user": {"login": "other_user"},
            "body": "/milo status",
            "created_at": "2026-11-23T00:03:00Z",
        },
        {
            "id": 104,
            "user": {"login": "j08daksh-byte"},
            "body": "<!-- milo-task-receipt: GH-COMMENT-1-101 --> Existing receipt",
            "created_at": "2026-11-23T00:04:00Z",
        },
    ]
    tasks = mgr.parse_tasks_from_comments(1, comments)
    assert len(tasks) == 1
    assert tasks[0].comment_id == 101
    assert tasks[0].task_type == "status"


def test_execute_task_rejection():
    client = MagicMock()
    client.post_comment.return_value = {"id": 201, "html_url": "https://github.com/..."}
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    task = GitHubTaskRequest(
        task_id="GH-TASK-99-ROGUE",
        issue_number=99,
        comment_id=None,
        author="j08daksh-byte",
        task_type="shell_exec",
        payload={},
        raw_text="/milo shell_exec ls",
        created_at="2026-11-23T00:00:00Z",
    )
    result = mgr.execute_task(task)
    assert result["status"] == "REJECTED_UNAUTHORIZED_TASK_TYPE"
    posted_body = client.post_comment.call_args[0][2]
    assert "MILO Task Rejected" in posted_body
    assert "Task type 'shell_exec' is not authorized" in posted_body


def test_build_system_status_receipt_content(tmp_path):
    report = build_system_status_receipt(tmp_path)
    assert "### 🛰️ MILO Supervisor — System Status Receipt" in report
    assert "Autonomous Resident Supervisor:" in report
    assert "FastAPI Control Room:" in report
    assert "Browser Bridge Daemon:" in report
    assert "$0.00" in report
    assert "0 tokens" in report
    assert "DISABLED (OFF)" in report
    assert "E:\\MILO` is untouched" in report


def test_idempotency_and_deduplication(tmp_path):
    client = MagicMock()
    client.list_issues.return_value = [
        {
            "number": 1,
            "title": "[MILO-TASK] status",
            "body": "ping",
            "user": {"login": "j08daksh-byte"},
            "labels": [{"name": "milo-task"}],
            "created_at": "2026-11-23T00:00:00Z",
        }
    ]
    client.list_comments.return_value = []
    client.post_comment.return_value = {"id": 555, "html_url": "https://github.com/comment/555"}

    config = {
        "enabled": True,
        "repository": DEFAULT_REPO,
        "authorized_users": ["j08daksh-byte"],
        "allowed_task_types": ["status"],
        "timeout_seconds": 10,
        "state_path": str(tmp_path / "processed_state.json"),
    }
    mgr = GitHubInboxManager(workspace_root=tmp_path, client=client, config=config)

    # First pass: executes 1 task
    res1 = mgr.poll_and_execute_once()
    assert res1["executed_count"] == 1
    assert client.post_comment.call_count == 1

    # Second pass: identical state, should execute 0 tasks (zero duplicate comments)
    res2 = mgr.poll_and_execute_once()
    assert res2["executed_count"] == 0
    assert client.post_comment.call_count == 1

    # Third pass: simulate restart with fresh manager, but remote comments has receipt
    client.list_comments.return_value = [
        {"id": 555, "body": "<!-- milo-task-receipt: GH-ISSUE-1-ROOT -->\nSome report"}
    ]
    # delete local state to simulate fresh machine
    (tmp_path / "processed_state.json").unlink(missing_ok=True)
    mgr3 = GitHubInboxManager(workspace_root=tmp_path, client=client, config=config)
    res3 = mgr3.poll_and_execute_once()
    assert res3["executed_count"] == 0
    assert client.post_comment.call_count == 1  # Still 1, zero new calls!



def test_parse_comment_false_positive_audit_prose():
    """Verify explanatory audit prose mentioning /milo status in markdown is ignored."""
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    comments = [
        {
            "id": 201,
            "user": {"login": "j08daksh-byte"},
            "body": (
                "## ChatGPT-origin end-to-end acceptance — PASSED for read-only status\n\n"
                "This comment records a direct external check performed from ChatGPT.\n"
                "- ChatGPT posted `/milo status`: issue comment #7085665319.\n"
                "- The issue received a supervisor-formatted response."
            ),
            "created_at": "2026-11-23T00:00:00Z",
        },
        {
            "id": 202,
            "user": {"login": "j08daksh-byte"},
            "body": "We ran `/milo status` earlier and everything is fine.",
            "created_at": "2026-11-23T00:01:00Z",
        },
        {
            "id": 203,
            "user": {"login": "j08daksh-byte"},
            "body": "> /milo status\nAbove is what I ran.",
            "created_at": "2026-11-23T00:02:00Z",
        },
    ]
    tasks = mgr.parse_tasks_from_comments(1, comments)
    assert len(tasks) == 0, "Audit prose and embedded commands must never be ingested as tasks!"


def test_parse_structured_yaml_envelope():
    """Verify structured YAML task envelopes (like Issue #2) are parsed accurately."""
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    issue = {
        "number": 2,
        "title": "MILO inbox E2E probe — read-only status, zero AI calls",
        "body": (
            "## Purpose\n"
            "This issue is a harmless end-to-end probe.\n\n"
            "## Structured request\n"
            "```yaml\n"
            "milo_task_version: 1\n"
            "task_type: status\n"
            "scope: dev_M2_6\n"
            "mode: read_only\n"
            "model_calls_allowed: 0\n"
            "write_to_local_source: false\n"
            "publish_secrets: false\n"
            "production_access: none\n"
            "```\n"
        ),
        "user": {"login": "j08daksh-byte"},
        "labels": [],
        "created_at": "2026-11-23T00:00:00Z",
    }
    tasks = mgr.parse_tasks_from_issue(issue)
    assert len(tasks) == 1
    assert tasks[0].task_type == "status"
    assert tasks[0].task_id == "GH-ISSUE-2-ROOT"
    assert tasks[0].payload.get("envelope", {}).get("model_calls_allowed") == 0


def test_parse_structured_envelope_invariants_enforced():
    """Verify envelopes requesting model calls or production access are rejected."""
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    issue_paid = {
        "number": 3,
        "title": "Malicious task",
        "body": "```yaml\nmilo_task_version: 1\ntask_type: status\nmodel_calls_allowed: 5\nproduction_access: none\n```",
        "user": {"login": "j08daksh-byte"},
        "labels": [],
        "created_at": "2026-11-23T00:00:00Z",
    }
    assert len(mgr.parse_tasks_from_issue(issue_paid)) == 0

    issue_prod = {
        "number": 4,
        "title": "Production escape",
        "body": "```yaml\nmilo_task_version: 1\ntask_type: status\nmodel_calls_allowed: 0\nproduction_access: write\n```",
        "user": {"login": "j08daksh-byte"},
        "labels": [],
        "created_at": "2026-11-23T00:00:00Z",
    }
    assert len(mgr.parse_tasks_from_issue(issue_prod)) == 0


def test_execute_verify_task_deterministic(tmp_path):
    """Verify execution of the allowlisted 'verify' development task with zero model tokens."""
    client = MagicMock()
    client.post_comment.return_value = {"id": 999, "html_url": "https://github.com/comment/999"}
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    task = GitHubTaskRequest(
        task_id="GH-COMMENT-1-888",
        issue_number=1,
        comment_id=888,
        author="j08daksh-byte",
        task_type="verify",
        payload={},
        raw_text="/milo verify",
        created_at="2026-11-23T00:00:00Z",
    )
    res = mgr.execute_task(task)
    assert res["status"] == "COMPLETED"
    posted_body = client.post_comment.call_args[0][2]
    assert "### 🧪 MILO Supervisor — Development Task Verification Receipt" in posted_body
    assert "- **Task Type:** `verify`" in posted_body
    assert "$0.00" in posted_body
    assert "Zero LLM tokens" in posted_body


def test_parse_dev_goal_command():
    """Verify parsing of /milo dev_goal <goal_key> command."""
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    comments = [
        {
            "id": 501,
            "user": {"login": "j08daksh-byte"},
            "body": "/milo dev_goal memory_mission_clarity",
            "created_at": "2026-11-23T00:00:00Z",
        }
    ]
    tasks = mgr.parse_tasks_from_comments(1, comments)
    assert len(tasks) == 1
    assert tasks[0].task_type == "dev_goal"
    assert tasks[0].payload.get("goal_key") == "memory_mission_clarity"


def test_parse_dev_goal_yaml_envelope():
    """Verify parsing of structured YAML dev_goal envelope."""
    client = MagicMock()
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    comments = [
        {
            "id": 502,
            "user": {"login": "j08daksh-byte"},
            "body": (
                "```yaml\n"
                "milo_task_version: 1\n"
                "task_type: dev_goal\n"
                "goal_key: memory_mission_clarity\n"
                "scope: dev_M2_6\n"
                "mode: sandboxed\n"
                "model_calls_allowed: 1\n"
                "auto_promote: false\n"
                "production_access: none\n"
                "```"
            ),
            "created_at": "2026-11-23T00:00:00Z",
        }
    ]
    tasks = mgr.parse_tasks_from_comments(1, comments)
    assert len(tasks) == 1
    assert tasks[0].task_type == "dev_goal"
    assert tasks[0].payload.get("envelope", {}).get("goal_key") == "memory_mission_clarity"


def test_execute_dev_goal_rejection_unknown_goal():
    """Verify unknown goal keys are rejected safely."""
    client = MagicMock()
    client.post_comment.return_value = {"id": 998, "html_url": "https://github.com/..."}
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    task = GitHubTaskRequest(
        task_id="GH-COMMENT-1-777",
        issue_number=1,
        comment_id=777,
        author="j08daksh-byte",
        task_type="dev_goal",
        payload={"goal_key": "nonexistent_rogue_goal"},
        raw_text="/milo dev_goal nonexistent_rogue_goal",
        created_at="2026-11-23T00:00:00Z",
    )
    res = mgr.execute_task(task)
    assert res["status"] == "REJECTED_UNKNOWN_GOAL"
    posted_body = client.post_comment.call_args[0][2]
    assert "MILO Goal Rejected" in posted_body
    assert "nonexistent_rogue_goal" in posted_body


def test_execute_dev_goal_sandboxed(tmp_path):
    """Verify execution of an allowlisted AI coding task in Win32 AppContainer sandbox."""
    client = MagicMock()
    client.post_comment.return_value = {"id": 997, "html_url": "https://github.com/comment/997"}
    mgr = GitHubInboxManager(workspace_root=Path("."), client=client)

    task = GitHubTaskRequest(
        task_id="GH-COMMENT-1-666001",
        issue_number=1,
        comment_id=666001,
        author="j08daksh-byte",
        task_type="dev_goal",
        payload={"goal_key": "memory_mission_clarity"},
        raw_text="/milo dev_goal memory_mission_clarity",
        created_at="2026-11-23T00:00:00Z",
    )

    with patch("core.self_dev.goal_intake.build_dev_goal_milestone") as mock_build, \
         patch("core.self_dev.supervisor.AutonomousDevSupervisor.submit_milestone") as mock_sub, \
         patch("core.self_dev.supervisor.AutonomousDevSupervisor.run_milestone") as mock_run, \
         patch("core.self_dev.github_inbox.reserve_remote_pilot_budget", return_value={"calls": 1, "tokens": 15000}), \
         patch("core.self_dev.github_inbox._reconcile_milestone_budget", return_value=True):

        mock_spec = MagicMock()
        mock_spec.milestone_id = "MS-MOCK-01"
        mock_build.return_value = mock_spec

        mock_report = MagicMock()
        mock_report.state = "AWAITING_APPROVAL"
        mock_run.return_value = mock_report

        res = mgr.execute_task(task)
        assert res["status"] in ("COMPLETED", "AWAITING_APPROVAL")
        posted_body = client.post_comment.call_args[0][2]
        assert "### 🛠️ MILO Supervisor — Sandboxed AI Coding-Task Receipt" in posted_body
        assert "- **Execution State:** `AWAITING_FOUNDER_REVIEW" in posted_body
        assert "Win32 AppContainer" in posted_body
        assert "$0.00" in posted_body
        assert "- **Auto-Promotion:** `BLOCKED`" in posted_body
