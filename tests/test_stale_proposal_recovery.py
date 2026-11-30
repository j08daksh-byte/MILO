"""Regression tests reproducing #7244711252 stale proposal cache reuse & verifying binding."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.gate import FounderApprovalGate
from core.self_dev.goal_intake import (
    ALLOWED_DEV_GOAL_TEMPLATES,
    _active_candidate_digest,
    _build_bounded_prompt,
    build_dev_goal_milestone,
    find_reusable_proposal,
)
from core.self_dev.models import ProposalStatus, SelfDevProposal


def test_stale_defective_proposal_never_reused_and_selects_fresh_generation(tmp_path: Path):
    """Reproduce #7244711252: cached proposal with undeclared memory_index.py diff must NOT be reused."""
    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    defective = SelfDevProposal(
        proposal_id="PROP-MS-GH-GH-COMMENT-1-723-PILOT_RECOVERY_DEDUP",
        title="Defective cached proposal",
        description="Has undeclared memory_index.py diff",
        category="RECOVERY_RELIABILITY",
        target_files=["core/self_dev/restart_dedup_journal.py", "tests/test_restart_dedup_journal.py"],
        diffs={"core/context/memory_index.py": "def stale(): pass"},
        status=ProposalStatus.AWAITING_APPROVAL,
    )
    gate.submit_proposal(defective)

    # Also verify real workspace gate rejects the actual historical defective proposal
    real_gate = FounderApprovalGate(workspace_root=str(_WS))
    tpl = ALLOWED_DEV_GOAL_TEMPLATES["pilot_recovery_dedup"]
    cand_dig = _active_candidate_digest(_WS)
    prompt = _build_bounded_prompt(tpl, "PROP-CHECK", json.dumps(list(tpl.allowed_target_files)))
    p_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

    assert (
        find_reusable_proposal(
            real_gate,
            allowed_targets=tpl.allowed_target_files,
            goal_key="pilot_recovery_dedup",
            candidate_digest=cand_dig,
            prompt_hash=p_hash,
        )
        is None
    )

    # Build milestone on real workspace without invoking model: must select fresh generation, NOT recover-proposal
    ms = build_dev_goal_milestone(
        workspace_root=_WS,
        goal_text=tpl.title,
        goal_key="pilot_recovery_dedup",
        milestone_id="MS-FRESH-CHECK-01",
        approved=True,
    )
    step2 = next(s for s in ms.subtasks if s.subtask_id == "STEP-2-PROPOSE")
    assert step2.model == "gemini-4-hydrogen-low"
    assert step2.worker_cmd is None
    assert "core/self_dev/restart_dedup_journal.py" in step2.objective
    assert "memory_index.py" not in step2.objective


def test_valid_proposal_reuse_bound_to_goal_candidate_and_prompt_hash(tmp_path: Path):
    """Valid proposal is reused ONLY when goal_key, candidate_digest, prompt_hash, and diff keys all match."""
    gate = FounderApprovalGate(workspace_root=str(tmp_path))
    tpl = ALLOWED_DEV_GOAL_TEMPLATES["pilot_recovery_dedup"]
    prompt = _build_bounded_prompt(tpl, "PROP-VALID-01", json.dumps(list(tpl.allowed_target_files)))
    p_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

    valid = SelfDevProposal(
        proposal_id="PROP-VALID-01",
        title=tpl.title,
        description="Valid proposal",
        category="RECOVERY_RELIABILITY",
        target_files=list(tpl.allowed_target_files),
        diffs={
            "core/self_dev/restart_dedup_journal.py": "class RestartDedupJournal: pass\n",
            "tests/test_restart_dedup_journal.py": "def test_ok(): assert True\n",
        },
        status=ProposalStatus.AWAITING_APPROVAL,
        isolation_profile={
            "goal_key": "pilot_recovery_dedup",
            "candidate_digest": "digest_abc",
            "prompt_hash": p_hash,
            "validation_failed": False,
        },
    )
    gate.submit_proposal(valid)

    # Exact match -> reused
    assert (
        find_reusable_proposal(
            gate,
            allowed_targets=tpl.allowed_target_files,
            goal_key="pilot_recovery_dedup",
            candidate_digest="digest_abc",
            prompt_hash=p_hash,
        )
        is not None
    )

    # Candidate digest mismatch -> NOT reused
    assert (
        find_reusable_proposal(
            gate,
            allowed_targets=tpl.allowed_target_files,
            goal_key="pilot_recovery_dedup",
            candidate_digest="digest_different",
            prompt_hash=p_hash,
        )
        is None
    )

    # Prompt hash mismatch -> NOT reused
    assert (
        find_reusable_proposal(
            gate,
            allowed_targets=tpl.allowed_target_files,
            goal_key="pilot_recovery_dedup",
            candidate_digest="digest_abc",
            prompt_hash="other_hash",
        )
        is None
    )
