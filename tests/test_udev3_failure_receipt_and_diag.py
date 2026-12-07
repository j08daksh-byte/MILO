from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.github_inbox import GitHubInboxManager, build_remote_diagnostic_receipt


def test_diagnose_missing_milestone_returns_not_found_without_fallback(tmp_path: Path) -> None:
    runs = tmp_path / "data" / "self_dev_runs" / "MS-OLD-UNRELATED"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "context_and_proposal.json").write_text('{"goal_key": "old"}', encoding="utf-8")

    rep = build_remote_diagnostic_receipt(tmp_path, milestone_id="MS-EXACT-UDEV3-ABSENT")
    assert "NOT_FOUND" in rep
    assert "MS-EXACT-UDEV3-ABSENT" in rep
    assert "MS-OLD-UNRELATED" not in rep


def test_pre_dispatch_rejection_publishes_receipt_and_distinguishes_from_ambiguous(tmp_path: Path) -> None:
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
            "authorization_id": "CAMP-PRE-REJ-1",
            "expires_at": "2020-01-01T00:00:00+00:00",
            "scoped_tasks": {"T-REJ-1": {"goal_key": "chat_integrated_digest"}},
        }),
        encoding="utf-8",
    )

    posted: list[str] = []

    class _FakeClient:
        def list_issues(self, *_a, **_kw):
            return [{"number": 2, "title": "Inbox", "user": {"login": "j08daksh-byte"}, "labels": [{"name": "milo-task"}]}]

        def list_comments(self, *_a, **_kw):
            return [{
                "id": 9101,
                "user": {"login": "j08daksh-byte"},
                "created_at": "2026-12-07T07:00:00Z",
                "body": (
                    "<!-- milo-task-execute -->\n"
                    "```yaml\n"
                    "milo_task_version: 1\n"
                    "task_id: T-REJ-1\n"
                    "task_type: coding_task\n"
                    "goal_key: chat_integrated_digest\n"
                    "```"
                ),
            }]

        def post_comment(self, _repo, _issue, body):
            posted.append(body)
            return {"id": 9102, "html_url": "https://example.invalid/9102"}

    mgr = GitHubInboxManager(workspace_root=str(tmp_path), client=_FakeClient())
    st_init = mgr.load_state()
    st_init["processed_tasks"]["GH-ISSUE-2-ROOT"] = {"status": "COMPLETED"}
    mgr.save_state(st_init)
    res = mgr.poll_and_execute_once()
    assert len(posted) == 1
    assert "T-REJ-1" in posted[0]
    assert "PRE_DISPATCH_REJECTED" in posted[0]
    assert "NONE_PRE_DISPATCH" in posted[0]
    assert mgr.load_state()["processed_tasks"]["T-REJ-1"]["status"] == "PRE_DISPATCH_REJECTED"
    assert res["campaign_finalization"] is not None
    assert res["campaign_finalization"]["campaign_id"] == "CAMP-PRE-REJ-1"

    # Repeat poll must not replay rejected task
    res2 = mgr.poll_and_execute_once()
    assert res2["executed_count"] == 0
    assert len(posted) == 1
