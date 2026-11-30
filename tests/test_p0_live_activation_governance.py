"""
Unit & Integration Verification for P0 Live Activation Governance Gate.

Verifies:
1. Activation gate disabled in governance policy fails closed.
2. Untrusted author fails closed (UNTRUSTED_AUTHOR).
3. Candidate ID mismatch / not permitted fails closed (CANDIDATE_NOT_PERMITTED).
4. Missing cryptographic nonce fails closed (MISSING_NONCE).
5. Manifest digest mismatch fails closed (MANIFEST_DIGEST_MISMATCH).
6. Missing local confirmation file fails closed (LOCAL_CONFIRMATION_MISSING).
7. Expired authorization TTL fails closed (AUTHORIZATION_EXPIRED).
8. Replayed nonce fails closed (REPLAY_ATTACK_DETECTED).
9. Valid test authorization succeeds cleanly (AUTHORIZED_DEV_ONLY) and consumes nonce.
10. Routine tasks remain governed by allowed_task_types, while 'activate' is strictly a governance gate.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.self_dev.github_inbox import (
    GitHubInboxManager,
    GitHubTaskRequest,
    parse_structured_task_envelope,
)
from core.self_dev.founder_auth import (
    DEFAULT_LOCAL_CONFIRMATION,
    DEFAULT_NONCE_JOURNAL,
    FOUNDER_USERNAME,
    FounderAuthorizationValidator,
)

CANDIDATE_ID = "RC_MILO_P0_AUTONOMOUS_V1_20261126"


@pytest.fixture
def test_env(tmp_path: Path):
    """Sets up an isolated workspace with required candidate manifest and folders."""
    ws = tmp_path / "mock_ws"
    ws.mkdir(parents=True, exist_ok=True)

    # Candidate manifest
    manifest_dir = ws / "release_candidates" / CANDIDATE_ID
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / "candidate_manifest.json"
    manifest_data = {
        "candidate_id": CANDIDATE_ID,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "artifacts": {"test_artifact.py": {"sha256": "abcdef"}},
    }
    manifest_bytes = json.dumps(manifest_data).encode("utf-8")
    manifest_path.write_bytes(manifest_bytes)
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()

    # Governance config
    config = {
        "version": "1.0.0",
        "enabled": True,
        "repository": "j08daksh-byte/MILO",
        "authorized_users": ["j08daksh-byte"],
        "poll_interval_seconds": 30,
        "task_label": "milo-task",
        "title_prefix": "[MILO-TASK]",
        "allowed_task_types": [
            "status",
            "verify",
            "verify_tests",
            "dev_goal",
            "coding_task",
            "campaign",
        ],
        "governance": {
            "activation_gate_enabled": True,
            "authorized_founder": "j08daksh-byte",
            "permitted_candidate_ids": [CANDIDATE_ID],
        },
        "timeout_seconds": 15,
        "state_path": "data/github_inbox/processed_state.json",
    }
    cfg_path = ws / "config" / "github_inbox.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(config, indent=2), encoding="utf-8")

    mock_client = MagicMock()
    mock_client.post_comment.return_value = {"id": 999001, "html_url": "https://github.com/mock/comment/999001"}

    mgr = GitHubInboxManager(workspace_root=ws, client=mock_client, config=config)

    return {
        "ws": ws,
        "manifest_path": manifest_path,
        "manifest_digest": manifest_digest,
        "config": config,
        "client": mock_client,
        "mgr": mgr,
    }


def test_allowed_tasks_does_not_contain_activate(test_env):
    """Ensure activate is not in routine allowed_task_types."""
    mgr = test_env["mgr"]
    assert "activate" not in mgr.allowed_tasks
    assert "status" in mgr.allowed_tasks


def test_activation_gate_disabled_fails_closed(test_env):
    """Verify that if activation_gate_enabled is False, task is rejected fail-closed."""
    mgr = test_env["mgr"]
    mgr.config["governance"]["activation_gate_enabled"] = False

    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-01",
        issue_number=1,
        comment_id=101,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={"candidate_id": CANDIDATE_ID},
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res = mgr.execute_task(task)
    assert res["status"] == "FAIL_CLOSED_GATE_DISABLED"
    assert res["code"] == "ACTIVATION_GATE_DISABLED"


def test_activation_untrusted_author_fails_closed(test_env):
    """Verify that non-founder author is rejected fail-closed."""
    mgr = test_env["mgr"]
    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-02",
        issue_number=1,
        comment_id=102,
        author="mallory_attacker",
        task_type="activate",
        payload={"candidate_id": CANDIDATE_ID},
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res = mgr.execute_task(task)
    assert res["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res["code"] == "UNTRUSTED_AUTHOR"


def test_activation_candidate_not_permitted_fails_closed(test_env):
    """Verify unpermitted candidate ID is rejected fail-closed."""
    mgr = test_env["mgr"]
    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-03",
        issue_number=1,
        comment_id=103,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={"candidate_id": "RC_UNAUTHORIZED_EXPANSION_CANDIDATE"},
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res = mgr.execute_task(task)
    assert res["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res["code"] == "CANDIDATE_NOT_PERMITTED"


def test_activation_missing_nonce_fails_closed(test_env):
    """Verify activation without cryptographic nonce fails closed."""
    mgr = test_env["mgr"]
    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-04",
        issue_number=1,
        comment_id=104,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={
            "candidate_id": CANDIDATE_ID,
            "manifest_digest_sha256": test_env["manifest_digest"],
            "permitted_action": "DEV_ACTIVATION",
        },
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res = mgr.execute_task(task)
    assert res["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res["code"] == "MISSING_NONCE"


def test_activation_manifest_digest_mismatch_fails_closed(test_env):
    """Verify corrupted manifest digest fails closed."""
    mgr = test_env["mgr"]
    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-05",
        issue_number=1,
        comment_id=105,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={
            "candidate_id": CANDIDATE_ID,
            "manifest_digest_sha256": "badbeef000000000000000000000000000000000000000000000000000000000",
            "permitted_action": "DEV_ACTIVATION",
            "nonce": "testnonce1234567890123456789012",
        },
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res = mgr.execute_task(task)
    assert res["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res["code"] == "MANIFEST_DIGEST_MISMATCH"


def test_activation_local_confirmation_missing_fails_closed(test_env):
    """Verify that without local confirmation file, remote activation fails closed."""
    mgr = test_env["mgr"]
    nonce = secrets.token_hex(16)
    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-06",
        issue_number=1,
        comment_id=106,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={
            "candidate_id": CANDIDATE_ID,
            "manifest_digest_sha256": test_env["manifest_digest"],
            "permitted_action": "DEV_ACTIVATION",
            "nonce": nonce,
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        },
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res = mgr.execute_task(task)
    assert res["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res["code"] == "LOCAL_CONFIRMATION_MISSING"


def test_activation_expired_ttl_fails_closed(test_env):
    """Verify expired token TTL fails closed."""
    ws = test_env["ws"]
    mgr = test_env["mgr"]
    nonce = secrets.token_hex(16)
    expired_time = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()

    # Create local confirmation with expired time
    local_conf = ws / DEFAULT_LOCAL_CONFIRMATION
    local_conf.parent.mkdir(parents=True, exist_ok=True)
    local_conf.write_text(
        json.dumps({
            "founder_identity": FOUNDER_USERNAME,
            "candidate_id": CANDIDATE_ID,
            "manifest_digest_sha256": test_env["manifest_digest"],
            "permitted_action": "DEV_ACTIVATION",
            "nonce": nonce,
            "expires_at": expired_time,
        }),
        encoding="utf-8",
    )

    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-07",
        issue_number=1,
        comment_id=107,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={
            "candidate_id": CANDIDATE_ID,
            "manifest_digest_sha256": test_env["manifest_digest"],
            "permitted_action": "DEV_ACTIVATION",
            "nonce": nonce,
            "expires_at": expired_time,
        },
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res = mgr.execute_task(task)
    assert res["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res["code"] == "AUTHORIZATION_EXPIRED"


def test_activation_authorized_dev_only_and_replay_detection(test_env):
    """
    Verify complete authorized pathway:
    1. Matching local confirmation and valid request succeeds cleanly with AUTHORIZED_DEV_ONLY.
    2. Nonce is recorded in journal.
    3. Replay with same nonce is rejected fail-closed (REPLAY_ATTACK_DETECTED).
    """
    ws = test_env["ws"]
    mgr = test_env["mgr"]
    nonce = secrets.token_hex(16)
    exp_time = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()

    # Create matching local confirmation
    local_conf = ws / DEFAULT_LOCAL_CONFIRMATION
    local_conf.parent.mkdir(parents=True, exist_ok=True)
    local_conf.write_text(
        json.dumps({
            "founder_identity": FOUNDER_USERNAME,
            "candidate_id": CANDIDATE_ID,
            "manifest_digest_sha256": test_env["manifest_digest"],
            "permitted_action": "DEV_ACTIVATION",
            "nonce": nonce,
            "expires_at": exp_time,
        }),
        encoding="utf-8",
    )

    task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-08",
        issue_number=1,
        comment_id=108,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={
            "envelope": {
                "milo_task_version": 1,
                "task_type": "activate",
                "candidate_id": CANDIDATE_ID,
                "manifest_digest_sha256": test_env["manifest_digest"],
                "permitted_action": "DEV_ACTIVATION",
                "nonce": nonce,
                "expires_at": exp_time,
            }
        },
        raw_text="activate",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    # First execution: Must succeed
    res = mgr.execute_task(task)
    assert res["status"] == "AUTHORIZED_DEV_ONLY"
    assert res["nonce"] == nonce

    # Check that receipt was posted
    posted_comments = [c.args[2] for c in test_env["client"].post_comment.call_args_list]
    assert any("MILO DEV Activation Authorized" in c for c in posted_comments)

    # Verify journal file exists and contains the nonce
    journal_path = ws / DEFAULT_NONCE_JOURNAL
    assert journal_path.exists()
    journal_data = json.loads(journal_path.read_text(encoding="utf-8"))
    assert nonce in journal_data["consumed_nonces"]

    # Second execution (Replay attack attempt with same nonce): Must fail closed
    replay_task = GitHubTaskRequest(
        task_id="GH-TEST-ACTIVATE-08-REPLAY",
        issue_number=1,
        comment_id=109,
        author=FOUNDER_USERNAME,
        task_type="activate",
        payload={
            "envelope": {
                "milo_task_version": 1,
                "task_type": "activate",
                "candidate_id": CANDIDATE_ID,
                "manifest_digest_sha256": test_env["manifest_digest"],
                "permitted_action": "DEV_ACTIVATION",
                "nonce": nonce,
                "expires_at": exp_time,
            }
        },
        raw_text="activate replay",
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    res_replay = mgr.execute_task(replay_task)
    assert res_replay["status"] == "FAIL_CLOSED_UNAUTHORIZED"
    assert res_replay["code"] == "REPLAY_ATTACK_DETECTED"


def test_routine_tasks_remain_governed_by_allowlist(test_env):
    """Verify unauthorized routine tasks are rejected while authorized routine tasks pass."""
    mgr = test_env["mgr"]

    # 1. Unknown task type rejected
    task_bad = GitHubTaskRequest(
        task_id="GH-TEST-BAD-01",
        issue_number=1,
        comment_id=110,
        author=FOUNDER_USERNAME,
        task_type="destroy_data",
        payload={},
        raw_text="destroy",
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    res_bad = mgr.execute_task(task_bad)
    assert res_bad["status"] == "REJECTED_UNAUTHORIZED_TASK_TYPE"

    # 2. Status task permitted
    task_status = GitHubTaskRequest(
        task_id="GH-TEST-STATUS-01",
        issue_number=1,
        comment_id=111,
        author=FOUNDER_USERNAME,
        task_type="status",
        payload={},
        raw_text="status",
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    res_status = mgr.execute_task(task_status)
    assert res_status["status"] == "COMPLETED"
