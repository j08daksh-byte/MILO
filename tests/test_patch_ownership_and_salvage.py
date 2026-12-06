from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.models import ProposalStatus, SelfDevProposal
from core.self_dev.patch_pipeline import IsolatedPatchPipeline, PatchValidationError


def _make_sample(tmp_path: Path) -> tuple[IsolatedPatchPipeline, str]:
    (tmp_path / "core").mkdir(parents=True, exist_ok=True)
    target = tmp_path / "core" / "sample_mod.py"
    raw = (
        "GLOBAL_FLAG = True\n\n"
        "def top_helper() -> int:\n"
        "    return 1\n\n"
        "class TargetSvc:\n"
        "    def first(self) -> int:\n"
        "        return 10\n\n"
        "    def second(self) -> int:\n"
        "        return 20\n\n"
        "class OtherSvc:\n"
        "    def other(self) -> int:\n"
        "        return 99\n"
    ).encode("utf-8")
    target.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    return IsolatedPatchPipeline(workspace_root=str(tmp_path)), sha


def test_tail_anchor_adds_scoped_new_method_under_verified_class(tmp_path: Path) -> None:
    pipe, sha = _make_sample(tmp_path)
    prop = SelfDevProposal(
        proposal_id="PROP-TAIL-NEW-METHOD",
        title="Tail anchor addition",
        description="Add third() directly after second() in TargetSvc",
        category="DEV_OBJECTIVE",
        target_files=["core/sample_mod.py"],
        diffs={
            "core/sample_mod.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "TargetSvc.second",
                "anchor_text": "    def second(self) -> int:\n        return 20",
                "replacement_text": (
                    "    def second(self) -> int:\n        return 20\n\n"
                    "    def third(self) -> int:\n        return 30"
                ),
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    # Even when anchor only includes tail line of TargetSvc.second without repeating 'def second':
    prop.diffs["core/sample_mod.py"] = json.dumps({
        "operation": "replace_anchor",
        "existing_file": True,
        "baseline_sha256": sha,
        "target_symbol": "TargetSvc.second",
        "anchor_text": "        return 20",
        "replacement_text": (
            "        return 20\n\n"
            "    def third(self) -> int:\n        return 30"
        ),
    })
    prev = pipe.preview_proposal(prop, preview_dir=tmp_path / "prev_tail", allowed_targets=["core/sample_mod.py"])
    assert prev["trusted_source_untouched"] is True


def test_rejects_sibling_method_modification_even_when_target_symbol_exists_elsewhere(tmp_path: Path) -> None:
    pipe, sha = _make_sample(tmp_path)
    # TargetSvc.second exists in file, yet anchor actually mutates TargetSvc.first!
    prop = SelfDevProposal(
        proposal_id="PROP-SIBLING-BYPASS",
        title="Mutate wrong sibling",
        description="Must reject anchoring inside sibling TargetSvc.first",
        category="DEV_OBJECTIVE",
        target_files=["core/sample_mod.py"],
        diffs={
            "core/sample_mod.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "TargetSvc.second",
                "anchor_text": "        return 10",
                "replacement_text": "        return 11  # TargetSvc.second spoof",
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    with pytest.raises(PatchValidationError, match="AST ownership verification failed"):
        pipe.preview_proposal(prop, preview_dir=tmp_path / "prev_sib", allowed_targets=["core/sample_mod.py"])


def test_rejects_other_class_and_module_scope_tampering(tmp_path: Path) -> None:
    pipe, sha = _make_sample(tmp_path)
    other_cls = SelfDevProposal(
        proposal_id="PROP-OTHER-CLS",
        title="Mutate OtherSvc",
        description="Must reject editing OtherSvc when targeting TargetSvc.second",
        category="DEV_OBJECTIVE",
        target_files=["core/sample_mod.py"],
        diffs={
            "core/sample_mod.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "TargetSvc.second",
                "anchor_text": "        return 99",
                "replacement_text": "        return 100",
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    with pytest.raises(PatchValidationError, match="AST ownership verification failed"):
        pipe.preview_proposal(other_cls, preview_dir=tmp_path / "prev_other", allowed_targets=["core/sample_mod.py"])

    mod_global = SelfDevProposal(
        proposal_id="PROP-MOD-GLOBAL",
        title="Mutate top helper",
        description="Must reject editing top-level function when targeting TargetSvc.second",
        category="DEV_OBJECTIVE",
        target_files=["core/sample_mod.py"],
        diffs={
            "core/sample_mod.py": json.dumps({
                "operation": "replace_anchor",
                "existing_file": True,
                "baseline_sha256": sha,
                "target_symbol": "TargetSvc.second",
                "anchor_text": "    return 1\n",
                "replacement_text": "    return 2\n",
            })
        },
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    with pytest.raises(PatchValidationError, match="AST ownership verification failed"):
        pipe.preview_proposal(mod_global, preview_dir=tmp_path / "prev_mod", allowed_targets=["core/sample_mod.py"])
