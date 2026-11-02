"""
Unit & Integration Test Suite for MILO Milestone 2.0 Self-Development Engine.

Verifies:
- Codebase introspection and capability discovery.
- Isolated workspace sandboxing and non-destructive rollback.
- OS-level isolation evaluation and SUPERVISED_RESTRICTED mode enforcement.
- Governance red lines intercepting modification of core founder, soul, and Bible files.
- Sovereign founder approval gate requiring explicit authorization prior to production promotion.
- Provenance recording of new founder instructions.
"""

import json
import sys
from pathlib import Path
import pytest

WORKSPACE_ROOT = Path(r"E:\MILO").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from core.self_dev import (
    CodebaseIntrospector,
    FounderApprovalGate,
    GateApprovalError,
    IsolationMode,
    OSIsolationManager,
    ProposalStatus,
    RedLineViolationError,
    SelfDevelopmentEngine,
    SelfDevProposal,
    WorkspaceIsolationError,
    WorkspaceManager,
)


def test_codebase_introspector_runs(tmp_path):
    """Verify CodebaseIntrospector audits modules, tests, and limitations."""
    introspector = CodebaseIntrospector(workspace_root=str(WORKSPACE_ROOT))
    report = introspector.inspect_codebase()

    assert report.total_modules > 0
    assert report.total_tests > 0
    assert isinstance(report.open_limitations, list)
    assert isinstance(report.identified_gaps, list)
    assert len(report.metadata["core_files"]) > 0


def test_workspace_manager_isolation_and_rollback(tmp_path):
    """Verify isolated workspace creation, file staging, diffing, and rollback."""
    mgr = WorkspaceManager(
        workspace_root=str(tmp_path / "prod"),
        dev_base_dir=str(tmp_path / "dev_workspaces"),
    )
    (tmp_path / "prod").mkdir(parents=True, exist_ok=True)
    # Create production file
    prod_file = tmp_path / "prod" / "core" / "sample.py"
    prod_file.parent.mkdir(parents=True, exist_ok=True)
    prod_file.write_text("def hello(): return 'v1'\n", encoding="utf-8")

    # Create workspace
    ws_path = mgr.create_isolated_workspace("PROP-001")
    assert ws_path.exists()
    assert ws_path.name == "dev_PROP-001"

    # Stage modification
    mgr.stage_file(ws_path, "core/sample.py", "def hello(): return 'v2'\n")

    # Compute diff
    diff = mgr.generate_diff(ws_path, "core/sample.py")
    assert "-def hello(): return 'v1'" in diff
    assert "+def hello(): return 'v2'" in diff

    # Rollback workspace
    mgr.rollback_workspace(ws_path)
    assert not ws_path.exists()
    # Ensure production file remains untouched
    assert prod_file.read_text(encoding="utf-8") == "def hello(): return 'v1'\n"


def test_os_isolation_manager_evaluates_profile(tmp_path):
    """
    Verify OSIsolationManager detects host capabilities.
    On Windows 11 Home host, WindowsSandbox.exe is absent, so mode must be SUPERVISED_RESTRICTED.
    """
    iso_mgr = OSIsolationManager(workspace_root=str(tmp_path))
    profile = iso_mgr.evaluate_isolation_profile(tmp_path / "dev_workspace")

    # Check detected sandbox state
    has_sandbox = iso_mgr.detect_windows_sandbox()
    if has_sandbox:
        assert profile.mode == IsolationMode.WINDOWS_SANDBOX
    else:
        assert profile.mode == IsolationMode.SUPERVISED_RESTRICTED
        assert profile.is_os_sandbox_active is False
        assert "SUPERVISED_RESTRICTED" in profile.notes

    # Verify WSB XML generation
    wsb = iso_mgr.generate_wsb_config(tmp_path / "dev_ws", read_only=True)
    assert "<Configuration>" in wsb
    assert "<ReadOnly>true</ReadOnly>" in wsb
    assert "<Networking>Disable</Networking>" in wsb


def test_founder_gate_blocks_red_lines(tmp_path):
    """
    Verify FounderApprovalGate enforces governance red lines:
    Attempts to modify USER.md, SOUL.md, Bible, or gate logic raise RedLineViolationError.
    """
    gate = FounderApprovalGate(workspace_root=str(tmp_path))

    red_line_targets = [
        ["memory/USER.md"],
        ["memory/founder/PROFILE.json"],
        ["memory/SOUL.md"],
        ["MILO_MASTER_PROJECT_BIBLE.md"],
        ["core/self_dev/gate.py"],
    ]

    for target_list in red_line_targets:
        proposal = SelfDevProposal(
            proposal_id="BAD-PROP",
            title="Attempted Red Line Modification",
            description="Trying to alter immutable governance",
            category="ATTACK",
            target_files=target_list,
        )
        with pytest.raises(RedLineViolationError, match="Governance Red Line"):
            gate.verify_red_lines(proposal)


def test_founder_gate_instruction_provenance(tmp_path):
    """Verify new founder requirements are captured with source attribution."""
    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    ins = gate.record_founder_instruction(
        directive="Prioritize local offline execution and preserve free-first baseline",
        source="Daksh_terminal_directive",
        category="GOVERNANCE",
    )

    assert ins.source == "Daksh_terminal_directive"
    assert "Prioritize local offline" in ins.directive

    # Verify persistence to disk
    ins_file = tmp_path / "memory" / "founder" / "instructions.json"
    assert ins_file.exists()
    content = json.loads(ins_file.read_text(encoding="utf-8"))
    assert len(content["instructions"]) == 1
    assert content["instructions"][0]["source"] == "Daksh_terminal_directive"


def test_self_dev_engine_full_lifecycle(tmp_path):
    """
    Test full self-development workflow:
    Prepare proposal in isolation -> red line check -> submit -> refuse merge without approval ->
    founder approves -> merge to production.
    """
    prod_root = tmp_path / "prod"
    prod_root.mkdir(parents=True, exist_ok=True)
    dev_base = tmp_path / "dev_workspaces"

    engine = SelfDevelopmentEngine(
        workspace_root=str(prod_root),
        workspace_manager=WorkspaceManager(workspace_root=str(prod_root), dev_base_dir=str(dev_base)),
        approval_gate=FounderApprovalGate(workspace_root=str(prod_root)),
    )

    # 1. Prepare harmless proposal
    proposal = engine.prepare_proposal(
        proposal_id="PROP-UTILS-01",
        title="Add String Helpers",
        description="Harmless helper module",
        category="MODULE",
        file_modifications={
            "core/helpers.py": "def trim(s: str) -> str: return s.strip()\n"
        },
    )

    assert proposal.status == ProposalStatus.DRAFT
    assert proposal.red_lines_checked is True
    assert "core/helpers.py" in proposal.target_files

    # 2. Submit to gate
    submitted = engine.submit_for_founder_review(proposal)
    assert submitted.status == ProposalStatus.AWAITING_APPROVAL

    # 3. Attempt merge BEFORE founder approval -> Must raise PermissionError!
    ws_path = dev_base / "dev_PROP-UTILS-01"
    with pytest.raises(PermissionError, match="founder approval is required"):
        engine.merge_approved_proposal("PROP-UTILS-01", ws_path)

    # Ensure production file was NOT created prematurely
    assert not (prod_root / "core" / "helpers.py").exists()

    # 4. Explicit Founder Approval
    engine.approval_gate.approve_proposal("PROP-UTILS-01", founder_notes="Approved by Daksh")

    # 5. Merge approved proposal
    engine.merge_approved_proposal("PROP-UTILS-01", ws_path)

    # 6. Verify production promotion and workspace cleanup
    promoted_file = prod_root / "core" / "helpers.py"
    assert promoted_file.exists()
    assert "def trim(s: str)" in promoted_file.read_text(encoding="utf-8")
    assert not ws_path.exists()  # Workspace rolled back/cleaned up post-merge

