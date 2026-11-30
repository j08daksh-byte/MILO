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
