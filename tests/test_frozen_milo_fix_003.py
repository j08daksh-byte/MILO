from __future__ import annotations

from pathlib import Path

from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, build_dev_goal_milestone


def test_frozen_milo_fix_003_single_terminal_gate_contract(tmp_path: Path) -> None:
    """Independent frozen acceptance test for MILO-FIX-003 (immutable by model patches)."""
    assert "pipeline_unnecessary_intervention_removal" in ALLOWED_DEV_GOAL_TEMPLATES
    ms = build_dev_goal_milestone(
        tmp_path,
        ALLOWED_DEV_GOAL_TEMPLATES["pipeline_unnecessary_intervention_removal"].title,
        goal_key="pipeline_unnecessary_intervention_removal",
        approved=True,
    )
    gated = [s for s in ms.subtasks if s.requires_approval]
    assert len(gated) == 1
    assert gated[0].subtask_id == "STEP-5-FOUNDER-GATE"
