"""Targeted V6 Companion Campaign Readiness & Runtime Boundary Tests."""
import json
import subprocess
import sys
from pathlib import Path
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.dev_activation import DevActivationWorkflow
from core.self_dev.founder_auth import validate_objective_governance_boundary
from core.self_dev.genuine_ai_executor import ALLOWLISTED_OBJECTIVES, GenuineAIExecutor


def test_runtime_duration_boundary_halts_cleanly(tmp_path):
    """execute_campaign_sequence must halt with HALTED_DURATION_BOUNDARY when max_duration_seconds=0."""
    (tmp_path / "data" / "autonomous_dev").mkdir(parents=True, exist_ok=True)
    ex = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=True)
    res = ex.execute_campaign_sequence(
        start_objective_id="AUTODEV-OBJ-017",
        max_objectives=4,
        max_duration_seconds=0.0,
        campaign_id="TEST-DURATION-CAP",
    )
    assert res["status"] == "HALTED_DURATION_BOUNDARY"
    assert "DURATION_BOUNDARY_REACHED" in res["halt_reason"]
    assert res["completed_count"] == 0


def test_v6_companion_objectives_are_governance_safe_and_non_infrastructure():
    plan = json.loads((_WS / "data" / "autonomous_dev" / "v6_companion_campaign_plan.json").read_text(encoding="utf-8"))
    assert plan["boundaries"]["max_spend_usd"] == 0.0
    assert plan["boundaries"]["max_duration_hours"] == 24
    for obj in plan["objectives"]:
        oid = obj["objective_id"]
        assert oid in ALLOWLISTED_OBJECTIVES
        spec = ALLOWLISTED_OBJECTIVES[oid]
        assert spec["domain"] == "personal_companion"
        validate_objective_governance_boundary(spec["target_files"])


def test_v6_manifest_and_activation_preview_valid_in_both_workspaces():
    for root in (
        Path("E:/MILO/dev_workspaces/dev_M2_6"),
        Path("E:/MILO/dev_workspaces/dev_candidate_p0"),
    ):
        res = DevActivationWorkflow(workspace_root=root).validate_release_candidate()
        d = res.to_dict()
        assert d["candidate_id"] == "RC_MILO_P3_COMPANION_V6_20261127"
        assert d["is_valid"] is True, f"Invalid V6 manifest in {root}: {d}"

    proc = subprocess.run(
        [sys.executable, str(_WS / "scripts" / "founder_confirm_activation_v6.py")],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0
    assert "RC_MILO_P3_COMPANION_V6_20261127" in proc.stdout
