"""
Targeted Operational Readiness (V5) Verification Tests.
Tests wired V4 modules in executor/inbox, intermediate audio suppression,
clipboard approval formatting, 24h unattended boundaries, and V5 manifest integrity.
"""
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.dev_activation import DevActivationWorkflow
from core.self_dev.final_only_notifier import FinalOnlyNotifier
from core.self_dev.genuine_ai_executor import ALLOWLISTED_OBJECTIVES, GenuineAIExecutor
from core.self_dev.github_inbox import GitHubInboxManager
from scripts.founder_confirm_activation_v5 import copy_to_windows_clipboard, format_github_approval_block


def test_executor_wires_v4_modules_and_exposes_selector_and_providers(tmp_path):
    (tmp_path / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
    ex = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=True)
    res = ex.execute_campaign_sequence(
        start_objective_id="AUTODEV-OBJ-013",
        max_objectives=1,
        campaign_id="TEST-WIRED-V5",
    )
    assert res["consensus_verifier_active"] is True
    assert isinstance(res["registered_free_providers"], list)
    assert "groq" in res["registered_free_providers"]
    assert "selector_next_eligible" in res


def test_github_inbox_poll_failure_checkpoints_quota_recovery(tmp_path):
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "github_inbox.json").write_text(
        json.dumps({"enabled": True, "repository": "j08daksh-byte/MILO"}), encoding="utf-8"
    )
    client = MagicMock()
    client.list_issues.side_effect = RuntimeError("DNS outage")
    mgr = GitHubInboxManager(workspace_root=tmp_path, client=client)
    res = mgr.poll_and_execute_once()
    assert res["status"] == "POLL_FAILED"
    rec_file = tmp_path / "data" / "economy" / "quota_recovery_state.json"
    assert rec_file.exists()


def test_final_only_notifier_suppresses_intermediate_queued_audio(tmp_path):
    played = []
    notifier = FinalOnlyNotifier(workspace_root=tmp_path, sound_fn=lambda: played.append(1) or True)

    ok1, reason1, _ = notifier.notify_mission_completed(
        "M-INTERMEDIATE", {"step": 1}, force_sound=True, is_terminal_mission=False
    )
    assert ok1 is False
    assert reason1 == "intermediate_mission_audio_suppressed"
    assert len(played) == 0

    ok2, reason2, _ = notifier.notify_mission_completed(
        "M-TERMINAL", {"step": 2}, force_sound=True, is_terminal_mission=True
    )
    assert ok2 is True
    assert reason2 == "three_beeps_played"
    assert len(played) == 1


def test_v5_approval_block_format_and_clipboard_helper():
    block = format_github_approval_block({
        "candidate_id": "RC_MILO_P2_AUTONOMOUS_OPS_V5_20261127",
        "manifest_digest_sha256": "a" * 64,
        "permitted_action": "CAMPAIGN_ACTIVATION",
        "nonce": "1234567890abcdef1234567890abcdef",
        "expires_at": "2099-01-01T00:00:00+00:00",
    })
    assert "<!-- milo-task-execute -->" in block
    assert "candidate_id: RC_MILO_P2_AUTONOMOUS_OPS_V5_20261127" in block

    with patch("scripts.founder_confirm_activation_v5.subprocess.run") as mock_run:
        assert copy_to_windows_clipboard(block) is True
        mock_run.assert_called_once()


def test_unattended_24h_plan_and_v5_manifest_valid_in_both_workspaces():
    plan = json.loads((_WS / "data" / "autonomous_dev" / "unattended_24h_campaign_plan.json").read_text(encoding="utf-8"))
    assert plan["boundaries"]["max_duration_hours"] == 24
    assert plan["boundaries"]["max_spend_usd"] == 0.0
    for obj in plan["objectives"]:
        assert obj["objective_id"] in ALLOWLISTED_OBJECTIVES

    for root in (
        Path("E:/MILO/dev_workspaces/dev_M2_6"),
        Path("E:/MILO/dev_workspaces/dev_candidate_p0"),
    ):
        res = DevActivationWorkflow(workspace_root=root).validate_release_candidate()
        d = res.to_dict()
        assert d["candidate_id"] == "RC_MILO_P2_AUTONOMOUS_OPS_V5_20261127"
        assert d["is_valid"] is True, f"Invalid V5 manifest in {root}: {d}"

    proc = subprocess.run(
        [sys.executable, str(_WS / "scripts" / "founder_confirm_activation_v5.py")],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0
    assert "RC_MILO_P2_AUTONOMOUS_OPS_V5_20261127" in proc.stdout
