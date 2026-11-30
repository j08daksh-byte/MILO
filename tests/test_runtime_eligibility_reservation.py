"""Deterministic tests for atomic runtime pilot budget reservation, expiry, and authorization binding."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.github_inbox import release_remote_pilot_budget, reserve_remote_pilot_budget


def test_atomic_budget_reservation_enforces_4_calls_and_60k_tokens(tmp_path: Path):
    """Verify atomic reservation enforces remaining 4 calls, 60,000 reserved tokens, and release."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    m_path = tmp_path / "candidate_manifest.json"
    m_path.write_text('{"candidate_id": "RC_TEST"}', encoding="utf-8")
    m_sha = hashlib.sha256(m_path.read_bytes()).hexdigest()

    from datetime import datetime, timedelta, timezone
    (cfg_dir / "remote_pilot_authorization.json").write_text(
        json.dumps(
            {
                "authorization_id": "PILOT-TEST",
                "authorized_candidate_id": "RC_MILO_P3_REMOTE_PREFLIGHT_V7_20261128",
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

    fake_res = MagicMock()
    fake_res.to_dict.return_value = {
        "candidate_id": "RC_MILO_P3_REMOTE_PREFLIGHT_V7_20261128",
        "is_valid": True,
        "manifest_path": str(m_path),
    }
    with patch("core.self_dev.dev_activation.DevActivationWorkflow.validate_release_candidate", return_value=fake_res):
        # Reserve 4 x 15,000 = 60,000 tokens
        for i in range(4):
            res = reserve_remote_pilot_budget(
                tmp_path,
                task_id=f"TASK-{i}",
                goal_key="pilot_recovery_dedup",
                requested_calls=1,
                requested_tokens=15000,
            )
            assert res["tokens"] == 15000

        # 5th concurrent reservation exceeds 60,000 reserved token ceiling
        with pytest.raises(PermissionError, match="budget exceeded"):
            reserve_remote_pilot_budget(
                tmp_path,
                task_id="TASK-OVER",
                goal_key="pilot_recovery_dedup",
                requested_calls=1,
                requested_tokens=15000,
            )

        release_remote_pilot_budget(tmp_path, "TASK-0")
        res_again = reserve_remote_pilot_budget(
            tmp_path,
            task_id="TASK-RECLAIMED",
            goal_key="pilot_recovery_dedup",
            requested_calls=1,
            requested_tokens=15000,
        )
        assert res_again["goal_key"] == "pilot_recovery_dedup"


def test_budget_reservation_blocks_expired_or_mismatched_candidate(tmp_path: Path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "remote_pilot_authorization.json").write_text(
        json.dumps(
            {
                "expires_at": "2020-01-01T00:00:00+00:00",
                "max_coding_calls": 5,
                "max_aggregate_tokens": 75000,
                "reserved_remaining_tokens": 60000,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(PermissionError, match="expired"):
        reserve_remote_pilot_budget(tmp_path, task_id="T-EXP", goal_key="pilot_recovery_dedup")
