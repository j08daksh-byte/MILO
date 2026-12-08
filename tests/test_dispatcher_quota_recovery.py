from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.github_inbox import GitHubInboxManager


class _FakeInboxClient:
    def __init__(self, comments: list[dict] | None = None) -> None:
        self.comments = list(comments or [])
        self.posted: list[dict] = []

    def list_issues(self, repo: str, state: str = "open") -> list[dict]:
        return [{"number": 3, "title": "MILO Inbox", "body": "", "user": {"login": "j08daksh-byte"}}]

    def list_comments(self, repo: str, issue_number: int) -> list[dict]:
        return list(self.comments)

    def post_comment(self, repo: str, issue_number: int, body: str) -> dict:
        cid = 5000 + len(self.posted) + 1
        rec = {"id": cid, "html_url": f"sim://github/{cid}", "body": body}
        self.posted.append(rec)
        return rec


def _init_git_pilot_ws(ws: Path) -> tuple[str, str, str]:
    subprocess.check_call(["git", "init", str(ws)])
    subprocess.check_call(["git", "-C", str(ws), "config", "user.email", "test@example.invalid"])
    subprocess.check_call(["git", "-C", str(ws), "config", "user.name", "MILO Test"])
    for rel in [
        ".gitattributes",
        "core/__init__.py",
        "core/assistant/__init__.py",
        "core/self_dev/__init__.py",
        "scripts/run_milo_supervised_worker.py",
        "scripts/self_dev_step.py",
        "config/github_inbox.json",
        "config/model_routing.json",
        "config/milo_policy.json",
        "pytest.ini",
    ]:
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel == "config/github_inbox.json":
            p.write_text(json.dumps({
                "enabled": True,
                "repository": "j08daksh-byte/MILO",
                "authorized_users": ["j08daksh-byte"],
                "allowed_task_types": ["status", "coding_task", "cancel"],
            }), encoding="utf-8")
        else:
            p.write_bytes(b"{}\n" if rel.endswith(".json") else (b"# ok\n" if rel.endswith(".py") else b"* text=auto eol=lf\n"))
    subprocess.check_call(["git", "-C", str(ws), "add", "--", "."])
    subprocess.check_call(["git", "-C", str(ws), "commit", "-m", "rb"])
    rb_sha = subprocess.check_output(["git", "-C", str(ws), "rev-parse", "HEAD"], text=True).strip()

    (ws / "core" / "assistant" / "task_prioritizer.py").write_text("class TaskPrioritizer:\n    pass\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "tests" / "test_q2_priority_briefing.py").write_text("def test_stub():\n    assert True\n", encoding="utf-8")
    subprocess.check_call(["git", "-C", str(ws), "add", "--", "core/assistant/task_prioritizer.py", "tests/test_q2_priority_briefing.py"])
    subprocess.check_call(["git", "-C", str(ws), "commit", "-m", "base"])
    commit_sha = subprocess.check_output(["git", "-C", str(ws), "rev-parse", "HEAD"], text=True).strip()
    tree_sha = subprocess.check_output(["git", "-C", str(ws), "rev-parse", "HEAD^{tree}"], text=True).strip()
    return rb_sha, commit_sha, tree_sha


def _write_auth(ws: Path, rb_sha: str, commit_sha: str, tree_sha: str, expires_at_dt: datetime) -> None:
    auth = {
        "authorization_id": "SIM-QRECOVERY-AUTH",
        "authorized_by": "j08daksh-byte",
        "authorized_workspace_root": str(ws.resolve()),
        "authorized_commit_sha": commit_sha,
        "authorized_tree_sha": tree_sha,
        "authorized_rollback_commit_sha": rb_sha,
        "authorized_goal_keys": ["priority_briefing_report"],
        "require_dependency_closure": True,
        "expires_at": expires_at_dt.isoformat(),
        "max_coding_calls": 2,
        "max_aggregate_tokens": 30000,
        "reserved_remaining_tokens": 30000,
        "scoped_tasks": {
            "SIM-TASK-1": {
                "goal_key": "priority_briefing_report",
                "title": "Priority Briefing Report",
                "description": "Add build_daily_priority_briefing.",
                "allowed_target_files": ["core/assistant/task_prioritizer.py"],
                "test_target": "tests/test_q2_priority_briefing.py",
                "model": "gemini-4-hydrogen-low",
                "token_budget": 15000,
            }
        },
    }
    (ws / "config" / "remote_pilot_authorization.json").write_text(json.dumps(auth), encoding="utf-8")


def _make_task_comment(task_id: str, comment_id: int = 101, goal_key: str = "priority_briefing_report") -> dict:
    return {
        "id": comment_id,
        "user": {"login": "j08daksh-byte"},
        "created_at": "2026-12-07T00:00:00Z",
        "body": (
            "[MILO-TASK]\n```yaml\n"
            "milo_task_version: 1\n"
            f"task_id: {task_id}\n"
            "task_type: coding_task\n"
            f"goal_key: {goal_key}\n"
            "model_calls_allowed: 1\n"
            "token_budget: 15000\n"
            "production_access: none\n"
            "```"
        ),
    }


def _mgr_cfg() -> dict:
    return {
        "enabled": True,
        "repository": "j08daksh-byte/MILO",
        "authorized_users": ["j08daksh-byte"],
        "allowed_task_types": ["status", "coding_task", "cancel"],
        "state_path": "data/github_inbox/processed_state.json",
    }


def test_simulated_dispatcher_quota_pause_restart_and_single_resume(tmp_path: Path) -> None:
    """[SIMULATED FAKE CLOCK/PROVIDER] End-to-end quota pause, restart persistence, single resume, and dedup."""
    rb_sha, commit_sha, tree_sha = _init_git_pilot_ws(tmp_path)
    base_ts = datetime.now(timezone.utc).timestamp()
    fake_now = [base_ts]
    provider_avail = [False]
    _write_auth(tmp_path, rb_sha, commit_sha, tree_sha, datetime.fromtimestamp(base_ts + 3600.0, timezone.utc))

    client = _FakeInboxClient(comments=[_make_task_comment("SIM-TASK-1")])
    dispatch_count = [0]

    def fake_probe(_prov: str, _mod: str):
        if provider_avail[0]:
            return True, None, "eligible"
        return False, base_ts + 60.0, "simulated_quota_exhausted"

    def fake_run_milestone(_self, ms_id: str):
        dispatch_count[0] += 1
        return SimpleNamespace(
            state=SimpleNamespace(value="AWAITING_APPROVAL"),
            proposal_id="PROP-SIM-1",
            error=None,
        )

    with patch("core.self_dev.supervisor.AutonomousDevSupervisor.run_milestone", new=fake_run_milestone), \
         patch("core.self_dev.supervisor.AutonomousDevSupervisor.submit_milestone", return_value=None):
        # Cycle 1: Confirmed pre-dispatch quota rejection persists task without firing supervisor
        mgr1 = GitHubInboxManager(
            workspace_root=tmp_path,
            client=client,
            config=_mgr_cfg(),
            clock=lambda: fake_now[0],
            provider_probe=fake_probe,
        )
        p1 = mgr1.poll_and_execute_once()
        assert p1["executed_count"] == 1
        assert p1["executed"][0]["status"] == "PAUSED_QUOTA_RECOVERY"
        assert dispatch_count[0] == 0
        res_file = tmp_path / "data" / "github_inbox" / "pilot_budget_reservations.json"
        assert json.loads(res_file.read_text(encoding="utf-8")) == {}

        # Cycle 2 (t + 30s): Cooldown still active even if provider probe flips early -> refuses auto-resume
        fake_now[0] = base_ts + 30.0
        provider_avail[0] = True
        mgr2 = GitHubInboxManager(
            workspace_root=tmp_path,
            client=client,
            config=_mgr_cfg(),
            clock=lambda: fake_now[0],
            provider_probe=fake_probe,
        )
        p2 = mgr2.poll_and_execute_once()
        assert p2["executed_count"] == 0
        assert dispatch_count[0] == 0

        # Cycle 3 (t + 65s, simulated restart with fresh GitHubInboxManager): Resumes ONCE
        fake_now[0] = base_ts + 65.0
        mgr3 = GitHubInboxManager(
            workspace_root=tmp_path,
            client=client,
            config=_mgr_cfg(),
            clock=lambda: fake_now[0],
            provider_probe=fake_probe,
        )
        p3 = mgr3.poll_and_execute_once()
        assert p3["executed_count"] == 1
        assert p3["executed"][0]["status"] == "AWAITING_APPROVAL"
        assert dispatch_count[0] == 1

        # Cycle 4 (restart again): Completed/awaiting task MUST NEVER replay
        mgr4 = GitHubInboxManager(
            workspace_root=tmp_path,
            client=client,
            config=_mgr_cfg(),
            clock=lambda: fake_now[0],
            provider_probe=fake_probe,
        )
        p4 = mgr4.poll_and_execute_once()
        assert p4["executed_count"] == 0
        assert dispatch_count[0] == 1


def test_simulated_dispatcher_cancellation_expiry_ambiguous_and_non_quota_distinct(tmp_path: Path) -> None:
    """[SIMULATED] Verify cancel, expiry, ambiguous/nonce blocks, and non-quota failures remain distinct."""
    rb_sha, commit_sha, tree_sha = _init_git_pilot_ws(tmp_path)
    base_ts = datetime.now(timezone.utc).timestamp()
    fake_now = [base_ts]
    provider_avail = [False]
    _write_auth(tmp_path, rb_sha, commit_sha, tree_sha, datetime.fromtimestamp(base_ts + 120.0, timezone.utc))

    def fake_probe(_prov: str, _mod: str):
        return (True, None, "eligible") if provider_avail[0] else (False, base_ts + 60.0, "quota_wait")

    client = _FakeInboxClient(comments=[_make_task_comment("SIM-TASK-1", 101)])
    mgr = GitHubInboxManager(
        workspace_root=tmp_path,
        client=client,
        config=_mgr_cfg(),
        clock=lambda: fake_now[0],
        provider_probe=fake_probe,
    )
    res1 = mgr.poll_and_execute_once()
    assert res1["executed"][0]["status"] == "PAUSED_QUOTA_RECOVERY"

    # 1. Expiration cancels checkpoint cleanly instead of resuming past authorization window
    fake_now[0] = base_ts + 150.0  # past expires_at (base + 120s)
    provider_avail[0] = True
    res_exp = mgr.poll_and_execute_once()
    assert res_exp["executed_count"] == 0
    assert mgr.load_state()["processed_tasks"]["SIM-TASK-1"]["status"] == "EXPIRED_OR_CANCELLED"

    # 2. Ambiguous in-flight state (INTERRUPTED_AFTER_NONCE_CONSUMPTION) refuses resume
    _write_auth(tmp_path, rb_sha, commit_sha, tree_sha, datetime.fromtimestamp(base_ts + 3600.0, timezone.utc))
    st = mgr.load_state()
    st["processed_tasks"]["SIM-TASK-1"]["status"] = "INTERRUPTED_AFTER_NONCE_CONSUMPTION"
    mgr.save_state(st)
    mgr._get_quota_recovery().checkpoint_on_exhaustion(
        task_id="SIM-TASK-1",
        state_snapshot=mgr._serialize_task_for_recovery(
            mgr.parse_tasks_from_comments(3, client.comments)[0], goal_key="priority_briefing_report"
        ),
        provider="antigravity",
        model="gemini-4-hydrogen-low",
        reset_at=base_ts + 160.0,
    )
    fake_now[0] = base_ts + 200.0
    res_ambig = mgr.poll_and_execute_once()
    assert res_ambig["executed_count"] == 0
    assert mgr._get_quota_recovery().get_checkpoint("SIM-TASK-1").status.value == "cancelled"

    # 3. Non-quota validation failure (unauthorized goal_key) does NOT enter QuotaRecoveryController
    bad_comment = _make_task_comment("SIM-BAD-GOAL", 102, goal_key="unlisted_invalid_goal")
    client.comments.append(bad_comment)
    res_bad = mgr.poll_and_execute_once()
    assert res_bad["executed_count"] == 0
    assert any("SIM-BAD-GOAL" in err for err in res_bad["errors"])
    assert mgr.load_state()["processed_tasks"]["SIM-BAD-GOAL"]["status"] in ("PRE_DISPATCH_REJECTED", "RECOVERY_REQUIRED")
    assert mgr._get_quota_recovery().get_checkpoint("SIM-BAD-GOAL") is None
