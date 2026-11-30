"""
Complete V3 Nonce Lifecycle & Activation Recovery Tests.
All fixtures are strictly isolated to tmp_path so live activation/inbox stores are never contaminated.
"""
import hashlib
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.antigravity import AntigravityAdapter
from core.self_dev.founder_auth import CANDIDATE_V3_ID, FounderAuthorizationValidator
from core.self_dev.github_inbox import GitHubApiError, GitHubInboxManager


def _setup_isolated_v3_ws(tmp_path: Path) -> tuple[Path, str, str, str, str]:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "core" / "self_dev").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "activation").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
    (tmp_path / "core" / "self_dev" / "genuine_ai_executor.py").write_text("# marker\n", encoding="utf-8")

    shutil.copy2(_WS / "config" / "github_inbox.json", tmp_path / "config" / "github_inbox.json")
    rc_dir = tmp_path / "release_candidates" / CANDIDATE_V3_ID
    rc_dir.mkdir(parents=True, exist_ok=True)
    m_dst = rc_dir / "candidate_manifest.json"
    shutil.copy2(_WS / "release_candidates" / CANDIDATE_V3_ID / "candidate_manifest.json", m_dst)
    digest = hashlib.sha256(m_dst.read_bytes()).hexdigest()

    nonce = "feedface0123456789abcdef01234567"
    exp = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    objs = ["AUTODEV-OBJ-005", "AUTODEV-OBJ-006", "AUTODEV-OBJ-007", "AUTODEV-OBJ-008"]
    camp = "AUTODEV-BOUNDED-CAMPAIGN-V3-20261127"

    binding = FounderAuthorizationValidator.compute_authorization_binding_sha256(
        founder_identity="j08daksh-byte",
        candidate_id=CANDIDATE_V3_ID,
        manifest_digest_sha256=digest,
        permitted_action="CAMPAIGN_ACTIVATION",
        nonce=nonce,
        expires_at=exp,
        approved_objective_ids=objs,
        campaign_id=camp,
        scope="DEV_ONLY_CAMPAIGN",
        zero_spend_limit_usd=0.0,
    )
    (tmp_path / "data" / "activation" / "founder_authorization.json").write_text(
        json.dumps({
            "founder_identity": "j08daksh-byte",
            "candidate_id": CANDIDATE_V3_ID,
            "campaign_id": camp,
            "manifest_digest_sha256": digest,
            "permitted_action": "CAMPAIGN_ACTIVATION",
            "approved_objective_ids": objs,
            "nonce": nonce,
            "expires_at": exp,
            "scope": "DEV_ONLY_CAMPAIGN",
            "financial_expenditure_usd": 0.0,
            "authorization_binding_sha256": binding,
        }),
        encoding="utf-8",
    )
    comment_body = (
        "<!-- milo-task-execute -->\n"
        "```yaml\n"
        "milo_task_version: 1\n"
        "task_type: activate\n"
        f"candidate_id: {CANDIDATE_V3_ID}\n"
        f"manifest_digest_sha256: {digest}\n"
        "permitted_action: CAMPAIGN_ACTIVATION\n"
        f"nonce: {nonce}\n"
        f"expires_at: {exp}\n"
        "```\n"
    )
    return tmp_path, digest, nonce, exp, comment_body


def test_transient_post_failure_after_nonce_consumption_does_not_trigger_replay(tmp_path):
    """
    Reproduce exact failure from #7220701915/#7220809085:
    1. Poll 1 consumes nonce, runs dispatch, then post_comment fails with transient DNS error.
    2. Poll 2 runs 30s later: must NOT re-validate the same comment as REPLAY_ATTACK_DETECTED,
       and must flush the queued pending receipt when DNS recovers.
    """
    ws, _, nonce, _, comment_body = _setup_isolated_v3_ws(tmp_path)

    client = MagicMock()
    client.list_issues.return_value = [{"number": 1, "title": "MILO", "user": {"login": "j08daksh-byte"}, "body": ""}]
    client.list_comments.return_value = [
        {"id": 7220701915, "user": {"login": "j08daksh-byte"}, "body": comment_body, "created_at": "2026-11-27T14:22:30Z"}
    ]
    # Simulate DNS failure on first post_comment, then recovery on second poll
    client.post_comment.side_effect = [
        GitHubApiError("GitHub connection error: [Errno 11001] getaddrinfo failed"),
        {"id": 888001, "html_url": "https://github.com/j08daksh-byte/MILO/issues/1#issuecomment-888001"},
    ]

    mgr = GitHubInboxManager(workspace_root=ws, client=client)
    fake_dispatch = {"status": "CAMPAIGN_PARTIAL", "halt_reason": "MAX_RETRIES_EXHAUSTED:AUTODEV-OBJ-006", "executed_objectives": ["AUTODEV-OBJ-005"], "completed_count": 1, "max_objectives": 4, "receipts": []}

    with patch("core.self_dev.dev_activation.DevActivationWorkflow.execute_bounded_campaign_sequence", return_value=fake_dispatch):
        res1 = mgr.poll_and_execute_once()

    assert res1["status"] == "OK"
    assert res1["executed_count"] == 1
    assert res1["executed"][0]["status"] == "AUTHORIZED_DEV_ONLY"
    assert res1["executed"][0]["receipt_post_pending"] is True

    # Poll 2: network recovered -> pending receipt is flushed, comment is NOT re-executed (no REPLAY_ATTACK_DETECTED)
    res2 = mgr.poll_and_execute_once()
    assert res2["status"] == "OK"
    assert res2["executed_count"] == 0
    assert client.post_comment.call_count == 2
    state = mgr.load_state()
    assert state["processed_tasks"]["GH-COMMENT-1-7220701915"]["receipt_post_pending"] is False
    assert state["processed_tasks"]["GH-COMMENT-1-7220701915"]["comment_id"] == 888001


def test_distinct_duplicate_comment_with_same_nonce_still_triggers_replay_attack(tmp_path):
    """A different comment/task_id reusing an already-consumed nonce MUST still fail closed with REPLAY_ATTACK_DETECTED."""
    ws, _, nonce, _, comment_body = _setup_isolated_v3_ws(tmp_path)

    client = MagicMock()
    client.list_issues.return_value = [{"number": 1, "title": "MILO", "user": {"login": "j08daksh-byte"}, "body": ""}]
    client.list_comments.return_value = [
        {"id": 1001, "user": {"login": "j08daksh-byte"}, "body": comment_body, "created_at": "2026-11-27T14:22:30Z"},
        {"id": 1002, "user": {"login": "j08daksh-byte"}, "body": comment_body, "created_at": "2026-11-27T14:23:30Z"},
    ]
    client.post_comment.return_value = {"id": 9991, "html_url": "https://example.invalid/1"}

    mgr = GitHubInboxManager(workspace_root=ws, client=client)
    with patch("core.self_dev.dev_activation.DevActivationWorkflow.execute_bounded_campaign_sequence", return_value={"status": "CAMPAIGN_COMPLETED", "executed_objectives": [], "receipts": []}):
        res = mgr.poll_and_execute_once()

    assert res["executed_count"] == 2
    assert res["executed"][0]["status"] == "AUTHORIZED_DEV_ONLY"
    assert res["executed"][1]["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res["executed"][1]["code"] == "REPLAY_ATTACK_DETECTED"


def test_concurrent_poll_lock_prevents_double_consumption(tmp_path):
    """If poll.lock is already held, a concurrent poll_and_execute_once() skips safely."""
    ws, _, _, _, _ = _setup_isolated_v3_ws(tmp_path)
    mgr = GitHubInboxManager(workspace_root=ws, client=MagicMock())
    lock_path = mgr.state_file.parent / "poll.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text("99999", encoding="utf-8")

    res = mgr.poll_and_execute_once()
    assert res["status"] == "SKIPPED_CONCURRENT_POLL"
    lock_path.unlink(missing_ok=True)


def test_hydrogen_effort_suffixed_model_omits_effort_flag(tmp_path):
    """Effort-suffixed Gemini 4 Hydrogen models must omit --effort so agy CLI does not exit rc=1."""
    adapter = AntigravityAdapter(cli_path="agy.EXE", default_workspace=str(tmp_path))
    cmd, tmp_cfg, chosen = adapter._build_command(
        prompt="hello",
        model="gemini-4-hydrogen-medium",
        effort="medium",
        execution_policy="DOCUMENTATION_ONLY",
        working_dir=str(tmp_path),
    )
    assert chosen == "gemini-4-hydrogen-medium"
    assert "--effort" not in cmd
    if tmp_cfg:
        Path(tmp_cfg).unlink(missing_ok=True)
