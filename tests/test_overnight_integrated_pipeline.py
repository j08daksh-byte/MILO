"""Integrated overnight pipeline acceptance tests: new-file creation, modify, guardrails & budget."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.gate import FounderApprovalGate
from core.self_dev.models import ProposalStatus, SelfDevProposal
from core.self_dev.patch_pipeline import IsolatedPatchPipeline, PatchValidationError


def test_patch_pipeline_requires_explicit_allow_new_files_for_absent_targets(tmp_path: Path):
    """Missing target fails closed by default; succeeds only when allow_new_files=True."""
    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    prop = SelfDevProposal(
        proposal_id="PROP-NEW-FILE-01",
        title="New module",
        description="Create new module safely",
        category="RECOVERY_RELIABILITY",
        target_files=["core/self_dev/new_mod.py", "tests/test_new_mod.py"],
        diffs={
            "core/self_dev/new_mod.py": "def ok() -> bool:\n    return True\n",
            "tests/test_new_mod.py": "from core.self_dev.new_mod import ok\ndef test_ok():\n    assert ok()\n",
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    gate.submit_proposal(prop)
    pipeline = IsolatedPatchPipeline(workspace_root=str(tmp_path))

    # Default allow_new_files=False must reject missing targets
    with pytest.raises(PatchValidationError, match="does not exist"):
        pipeline.preview_proposal(prop, preview_dir=tmp_path / "prev1", allow_new_files=False)

    # Explicit allow_new_files=True succeeds without touching workspace source
    prev = pipeline.preview_proposal(
        prop,
        preview_dir=tmp_path / "prev2",
        allowed_targets=["core/self_dev/new_mod.py", "tests/test_new_mod.py"],
        allow_new_files=True,
    )
    assert prev["trusted_source_untouched"] is True
    assert prev["baseline_hashes"]["core/self_dev/new_mod.py"] == "__ABSENT__"
    assert not (tmp_path / "core" / "self_dev" / "new_mod.py").exists()


def test_patch_pipeline_modifies_existing_file_in_preview_without_mutating_source(tmp_path: Path):
    """Existing file modification previews cleanly while preserving original source SHA."""
    mod_dir = tmp_path / "core" / "sample"
    mod_dir.mkdir(parents=True, exist_ok=True)
    target = mod_dir / "existing.py"
    target.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")

    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    prop = SelfDevProposal(
        proposal_id="PROP-MOD-01",
        title="Modify existing module",
        description="Add helper",
        category="DEV_OBJECTIVE",
        target_files=["core/sample/existing.py"],
        diffs={"core/sample/existing.py": "def ping():\n    return 'pong'\n"},
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    gate.submit_proposal(prop)
    pipeline = IsolatedPatchPipeline(workspace_root=str(tmp_path))
    prev = pipeline.preview_proposal(
        prop,
        preview_dir=tmp_path / "prev_mod",
        allowed_targets=["core/sample/existing.py"],
    )
    assert prev["trusted_source_untouched"] is True
    assert "ping" not in target.read_text(encoding="utf-8")


def test_pilot_authorization_reconciles_to_3_remaining_calls_and_45k_reserved():
    auth = json.loads((_WS / "config" / "remote_pilot_authorization.json").read_text(encoding="utf-8"))
    assert auth["max_coding_calls"] == 5
    assert auth["max_aggregate_tokens"] == 75000
    assert auth["reserved_remaining_tokens"] == 45000
