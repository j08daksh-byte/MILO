import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.self_dev.github_inbox import (
    BatchAuthorizationRejection,
    build_canonical_milestone_id,
    resolve_authorized_scoped_task,
)
from core.self_dev.models import ProposalStatus, SelfDevProposal
from core.self_dev.patch_pipeline import FounderApprovalGate, IsolatedPatchPipeline, PatchValidationError


def test_adversarial_worker_cli_scope_and_real_appcontainer():
    sr = Path(__file__).resolve().parent.parent
    auth_p = sr / "config" / "remote_pilot_authorization.json"
    orig_auth = auth_p.read_text(encoding="utf-8") if auth_p.exists() else None
    tid = "ADV-WORKER-CLI-01"
    gkey = "custom_memory_observability"
    ms_id = build_canonical_milestone_id(tid, gkey)
    pid = f"PROP-{ms_id}"
    sid = f"STAGE-{ms_id}"
    step_script = str(sr / "scripts" / "self_dev_step.py")
    gate = FounderApprovalGate(workspace_root=sr)
    (gate.proposals_dir / f"{pid}.json").unlink(missing_ok=True)
    (gate.proposals_dir / f".{pid}.lock").unlink(missing_ok=True)
    shutil.rmtree(sr / "data" / "self_dev_runs" / ms_id, ignore_errors=True)
    shutil.rmtree(sr / "data" / "patch_staging" / sid, ignore_errors=True)

    def _write_auth(scoped_val):
        auth_p.write_text(
            json.dumps({
                "authorization_id": "ADV-CLI-PROOF-01",
                "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
                "scoped_tasks": scoped_val,
            }),
            encoding="utf-8",
        )

    def _run_cli(*args: str):
        return subprocess.run(
            [sys.executable, "-B", step_script, "--workspace", str(sr), "--milestone-id", ms_id, *args],
            capture_output=True,
            text=True,
        )

    try:
        # 1. Malformed scoped_tasks fails closed even for legacy goal_key
        _write_auth("not-a-dict")
        with pytest.raises(PermissionError, match="Malformed"):
            resolve_authorized_scoped_task(sr, milestone_id="MS-ANY", goal_key="memory_mission_clarity")

        # 2. Overlapping test_target & remote override fail closed
        _write_auth({
            tid: {
                "goal_key": gkey,
                "title": "Scoped test",
                "allowed_target_files": ["tests/test_memory_mission_clarity.py"],
                "test_target": "tests/test_memory_mission_clarity.py",
                "model": "gemini-4-hydrogen-low",
                "token_budget": 15000,
            }
        })
        with pytest.raises(PermissionError, match="overlaps writable targets"):
            resolve_authorized_scoped_task(sr, task_id=tid, goal_key=gkey)

        # Seed valid scoped authorization (writable target != trusted test)
        _write_auth({
            tid: {
                "goal_key": gkey,
                "title": "Adversarial real worker AppContainer proof",
                "allowed_target_files": ["core/context/memory_index.py"],
                "test_target": "tests/test_memory_mission_clarity.py",
                "model": "gemini-4-hydrogen-low",
                "token_budget": 15000,
            }
        })

        # 3. Direct stage_proposal rejects undeclared allowed_targets
        bad_prop = SelfDevProposal(
            proposal_id="PROP-BAD-SCOPE",
            title="bad",
            description="bad",
            category="DEV_OBJECTIVE",
            target_files=["core/self_dev/github_inbox.py"],
            diffs={"core/self_dev/github_inbox.py": "def noop(): pass"},
            status=ProposalStatus.DRAFT,
        )
        with pytest.raises(PatchValidationError, match="outside scoped allowed_targets"):
            IsolatedPatchPipeline(workspace_root=sr).stage_proposal(
                bad_prop,
                dry_run_fixture=True,
                allowed_targets=["core/context/memory_index.py"],
            )

        # Preseed valid proposal
        gate.submit_proposal(
            SelfDevProposal(
                proposal_id=pid,
                title="Adversarial real worker AppContainer proof",
                description="Valid preseeded diff",
                category="DEV_OBJECTIVE",
                target_files=["core/context/memory_index.py"],
                diffs={"core/context/memory_index.py": "    def summarize_namespace_ping(self) -> bool:\n        return True\n"},
                status=ProposalStatus.DRAFT,
            )
        )

        # 4. Adversarial CLI negatives: wrong test_targets, non-canonical proposal/staging IDs, repair route
        assert _run_cli("--goal-key", gkey, "--proposal-id", "PROP-WRONG", "--step", "validate-preview").returncode != 0
        assert _run_cli("--goal-key", gkey, "--staging-id", "STAGE-WRONG", "--step", "isolated-stage-test", "--dry-run-fixture").returncode != 0
        assert _run_cli("--goal-key", gkey, "--proposal-id", pid, "--step", "isolated-stage-test", "--dry-run-fixture", "--test-targets", "tests/test_github_inbox.py").returncode != 0
        assert _run_cli("--goal-key", gkey, "--step", "bounded-repair").returncode != 0

        # 5. Positive real CLI chain -> real Win32 AppContainer execution of trusted tests/test_memory_mission_clarity.py
        for step_name, extra in [
            ("context", []),
            ("validate-preview", []),
            ("isolated-stage-test", ["--dry-run-fixture", "--test-targets", "tests/test_memory_mission_clarity.py"]),
        ]:
            proc = _run_cli("--goal-key", gkey, "--proposal-id", pid, "--step", step_name, *extra)
            assert proc.returncode == 0, proc.stderr

        report = json.loads((sr / "data" / "self_dev_runs" / ms_id / "stage_test_report.json").read_text(encoding="utf-8"))
        te = report.get("test_execution") or {}
        assert report.get("status") == "SUCCESS"
        assert te.get("isolation_mode") == "WINDOWS_APPCONTAINER"
        assert te.get("passed") is True
        assert te.get("test_targets") == ["tests/test_memory_mission_clarity.py"]

        # 6. Changed scope invalidates cached stage report (fail-closed, not reused!)
        _write_auth({
            tid: {
                "goal_key": gkey,
                "title": "Mutated scope title",
                "allowed_target_files": ["core/context/memory_index.py"],
                "test_target": "tests/test_memory_mission_clarity.py",
                "model": "gemini-4-hydrogen-low",
                "token_budget": 14000,
            }
        })
        mutated_proc = _run_cli("--goal-key", gkey, "--proposal-id", pid, "--step", "isolated-stage-test", "--dry-run-fixture")
        assert mutated_proc.returncode != 0
        assert "scope_digest" in mutated_proc.stderr
    finally:
        if orig_auth is not None:
            auth_p.write_text(orig_auth, encoding="utf-8")
        else:
            auth_p.unlink(missing_ok=True)
        (gate.proposals_dir / f"{pid}.json").unlink(missing_ok=True)
        (gate.proposals_dir / f".{pid}.lock").unlink(missing_ok=True)
        shutil.rmtree(sr / "data" / "self_dev_runs" / ms_id, ignore_errors=True)
        shutil.rmtree(sr / "data" / "patch_staging" / sid, ignore_errors=True)
