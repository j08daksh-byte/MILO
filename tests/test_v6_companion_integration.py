"""
End-to-End V6 Personal Companion Integration Tests (Synthetic Data Only).
Verifies integration into ExecutiveBriefingGenerator & ControlRoomService,
local privacy/namespace isolation, and V7 candidate manifest integrity.
"""
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
import pytest

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.assistant.daily_habit_tracker import DailyHabitTracker
from core.assistant.decision_journal import DecisionJournal
from core.assistant.executive_briefing import ExecutiveBriefingGenerator
from core.assistant.personal_knowledge_vault import PersonalKnowledgeVault
from core.control_room.service import ControlRoomService
from core.self_dev.dev_activation import DevActivationWorkflow


def test_end_to_end_synthetic_companion_workflow_in_briefing_and_control_room(tmp_path):
    """Verify habits, vault, and decision journal flow into ExecutiveBriefing & ControlRoomService."""
    comp_dir = tmp_path / "data" / "companion"
    comp_dir.mkdir(parents=True, exist_ok=True)

    # 1. Synthetic habit & focus block
    tracker = DailyHabitTracker(storage_path=comp_dir / "habits.json")
    tracker.register_habit("Synthetic Study Block", target_per_week=5)
    tracker.check_in("Synthetic Study Block")
    tracker.log_focus_block(
        topic="Algorithms review",
        duration_minutes=45,
        habit_name="Synthetic Study Block",
    )

    # 2. Synthetic knowledge vault note
    vault = PersonalKnowledgeVault(vault_dir=comp_dir / "vault", auto_index=True)
    vault.add_note(
        note_id="study-01.md",
        title="Graph Traversal Notes",
        content="BFS shortest path on unweighted graphs.",
        tags=["study", "algorithms"],
        persist=True,
    )
    hits = vault.search("BFS")
    assert len(hits) >= 1

    # 3. Synthetic decision journal entry due today
    dj = DecisionJournal()
    dj.record_decision(
        title="Prioritize spaced repetition",
        decision="Use spaced repetition flashcards daily",
        rationale="Improves long-term retention",
        follow_up_date=date.today(),
    )
    (comp_dir / "decision_journal.json").write_text(dj.to_json(), encoding="utf-8")

    # 4. ExecutiveBriefingGenerator consumes isolated data/companion
    briefing_gen = ExecutiveBriefingGenerator(workspace_root=tmp_path)
    digest = briefing_gen.get_companion_digest(period="morning")
    assert digest["vault_stats"]["total_notes"] >= 1
    assert digest["journal_stats"]["total"] == 1
    assert "Synthetic Study Block" in digest["habits_daily"]["completed_habits"]

    full_briefing = briefing_gen.generate_briefing()
    assert "## 8. Personal Companion Digest" in full_briefing.markdown_content

    # 5. ControlRoomService exposes companion summary cleanly
    svc = ControlRoomService(workspace_root=tmp_path)
    cr_summary = svc.get_companion_summary(period="evening")
    assert cr_summary["period"] == "evening"
    assert cr_summary["vault_stats"]["total_notes"] >= 1


def test_v7_manifest_and_activation_preview_valid_in_both_workspaces():
    for root in (
        Path("E:/MILO/dev_workspaces/dev_M2_6"),
        Path("E:/MILO/dev_workspaces/dev_candidate_p0"),
    ):
        res = DevActivationWorkflow(workspace_root=root).validate_release_candidate()
        d = res.to_dict()
        assert d["candidate_id"] == "RC_MILO_P3_INTEGRATED_PIPELINE_V7_20261129"
        assert d["is_valid"] is True, f"Invalid V7.7 manifest in {root}: {d}"

    proc = subprocess.run(
        [sys.executable, str(_WS / "scripts" / "founder_confirm_activation_v7.py")],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0
    assert "RC_MILO_P3_COMPANION_OPS_V7_20261127" in proc.stdout
