from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.founder_auth import (
    FounderAuthorizationValidator,
    GovernanceModificationBlockedError,
    validate_objective_governance_boundary,
)
from core.self_dev.genuine_ai_executor import (
    ALLOWLISTED_OBJECTIVES,
    GenuineAIExecutor,
    UntrustedPromptRejectedError,
)
from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, build_dev_goal_milestone
from core.self_dev.mission_queue import MissionGoalStatus, MissionQueueManager
from core.self_dev.roadmap_selector import RoadmapSelector


def _seed_isolated_workspace(tmp_path: Path) -> Path:
    """Copy minimal needed source/config trees into tmp_path so IsolatedPatchPipeline runs fast and cleanly."""
    for rel_dir in ("core", "config"):
        shutil.copytree(DEV_ROOT / rel_dir, tmp_path / rel_dir)
    (tmp_path / "tests").mkdir(parents=True, exist_ok=True)
    if (DEV_ROOT / "pytest.ini").exists():
        shutil.copy2(DEV_ROOT / "pytest.ini", tmp_path / "pytest.ini")
    return tmp_path


def test_bounded_autonomous_campaign_auto_select_isolated_staging_and_provenance(tmp_path: Path) -> None:
    ws = _seed_isolated_workspace(tmp_path)

    # Preserve simulated usage hold in tmp workspace without resetting
    res_path = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_path.parent.mkdir(parents=True, exist_ok=True)
    res_path.write_text(
        json.dumps(
            {
                "UDEV3-TASK-1B-CHAT-INTEGRATED-DIGEST": {
                    "goal_key": "chat_integrated_digest",
                    "status": "UNCERTAIN_SPEND_HELD",
                    "tokens": 15000,
                }
            }
        ),
        encoding="utf-8",
    )

    ex = GenuineAIExecutor(workspace_root=ws, mock_provider=True, max_spend_usd=0.0)
    pre_reminder_bytes = (ws / "core" / "assistant" / "reminder_manager.py").read_bytes()

    # Run bounded campaign auto-selecting MILO-FIX-001 -> MILO-FIX-002 -> MILO-FIX-003 via RoadmapSelector
    result = ex.execute_campaign_sequence(
        start_objective_id="MILO-FIX-001",
        author="j08daksh-byte",
        max_objectives=3,
        approved_objective_ids=["MILO-FIX-001", "MILO-FIX-002", "MILO-FIX-003"],
        campaign_id="TEST-AUTODEV-CAMPAIGN-01",
        auto_select=True,
        objective_ids=["MILO-FIX-001", "MILO-FIX-002", "MILO-FIX-003"],
        emit_terminal_report=True,
    )

    assert result["status"] == "CAMPAIGN_COMPLETED"
    assert result["executed_objectives"] == ["MILO-FIX-001", "MILO-FIX-002", "MILO-FIX-003"]
    assert len(result["receipts"]) == 3

    # Trusted live files MUST remain untouched (staged inside IsolatedPatchPipeline only!)
    assert (ws / "core" / "assistant" / "reminder_manager.py").read_bytes() == pre_reminder_bytes
    for rcpt in result["receipts"]:
        assert rcpt["status"] == "VERIFIED_SUCCESS"
        assert rcpt["sandbox_results"]["offline_enforced"] is True
        assert rcpt["sandbox_results"]["network_attempted"] is False
        assert rcpt["sandbox_results"]["exit_code"] == 0
        assert rcpt["staging_info"]["trusted_source_untouched"] is True
        assert rcpt["staging_info"]["founder_approved"] is False
        assert rcpt["staging_info"]["promoted"] is False

    # Provenance check: offline simulation MUST NEVER pass as genuine live autonomous coding
    review = result["acceptance_review"]
    assert review["acceptance_classification"] == "SIMULATION_ONLY_NOT_LIVE_ACCEPTED"
    assert review["provenance_audit"]["genuine_autonomous_cli_count"] == 0
    assert review["provenance_audit"]["simulated_mocked_count"] == 3
    assert review["provenance_audit"]["cached_replay_count"] == 0
    assert review["candidate_integrity"]["all_candidates_isolated_and_unpromoted"] is True

    # Automatic terminal report persisted cleanly in FounderAttentionQueue
    attn_file = ws / "data" / "attention" / "attention_queue.json"
    assert attn_file.exists()
    attn_text = attn_file.read_text(encoding="utf-8")
    assert "TEST-AUTODEV-CAMPAIGN-01" in attn_text

    # Unrelated UDEV3 hold preserved untouched
    holds_after = json.loads(res_path.read_text(encoding="utf-8"))
    assert holds_after["UDEV3-TASK-1B-CHAT-INTEGRATED-DIGEST"]["status"] == "UNCERTAIN_SPEND_HELD"


def test_live_gate_fail_closed_holds_resource_bounds_and_recovery(tmp_path: Path) -> None:
    ws = tmp_path

    # 1. Live mode refuses static authorization keyword and unauthenticated runs
    live_ex = GenuineAIExecutor(workspace_root=ws, mock_provider=False, max_spend_usd=0.0)
    halt_res = live_ex.execute_campaign_sequence(
        start_objective_id="MILO-FIX-001",
        authorization_token="AUTHORIZED_BY_FOUNDER_DAKSH",
        max_objectives=1,
        campaign_id="TEST-LIVE-REJECT-01",
    )
    assert halt_res["status"] == "HALTED_AT_APPROVAL_GATE"
    assert halt_res["completed_count"] == 0

    with pytest.raises(UntrustedPromptRejectedError):
        live_ex.validate_objective_authorization("UNLISTED-OBJ", "j08daksh-byte")

    # 2. Governance immutability blocks any target in governance/security baseline
    with pytest.raises(GovernanceModificationBlockedError):
        validate_objective_governance_boundary(["core/self_dev/founder_auth.py"])

    # 3. Matching unresolved usage hold halts fail-closed without clearing hold
    res_path = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_path.parent.mkdir(parents=True, exist_ok=True)
    res_path.write_text(
        json.dumps(
            {
                "MILO-FIX-001": {
                    "goal_key": "companion_reliability",
                    "status": "UNCERTAIN_SPEND_HELD",
                    "tokens": 15000,
                }
            }
        ),
        encoding="utf-8",
    )
    sim_ex = GenuineAIExecutor(workspace_root=ws, mock_provider=True, max_spend_usd=0.0)
    guard = sim_ex._check_campaign_guardrails("MILO-FIX-001")
    assert guard is not None and guard[0] == "HALTED_USAGE_HOLD"

    # 4. Bounded working-set RAM check halts cleanly when ceiling is exceeded
    mem_guard = sim_ex._check_campaign_guardrails("MILO-FIX-002", max_memory_mb=0.01)
    if sim_ex._current_working_set_mb() is not None:
        assert mem_guard is not None and mem_guard[0] == "HALTED_RESOURCE_BOUNDARY"

    # 5. Restart recovery marks interrupted IN_PROGRESS journal entries as INTERRUPTED cleanly
    sim_ex._record_continuation_journal(
        parent_id="MILO-FIX-001",
        child_id="MILO-FIX-002",
        parent_receipt_id="IN_PROGRESS",
        child_receipt_id=None,
        status="IN_PROGRESS",
    )
    rec = sim_ex.recover_interrupted_executions()
    assert any(r.get("objective_id") == "MILO-FIX-001" and r.get("recovery_status") == "MARKED_RETRY_PENDING" for r in rec)


def test_unnecessary_intervention_eliminated_and_roadmap_auto_enqueue(tmp_path: Path) -> None:
    # Check 3 initial defect goal templates exist in goal_intake and produce single terminal gate only
    for key in (
        "reminder_hygiene_and_schedule",
        "conversational_grounding_and_intent",
        "pipeline_unnecessary_intervention_removal",
    ):
        assert key in ALLOWED_DEV_GOAL_TEMPLATES
        ms = build_dev_goal_milestone(tmp_path, ALLOWED_DEV_GOAL_TEMPLATES[key].title, goal_key=key, approved=True)
        gated = [s for s in ms.subtasks if s.requires_approval]
        assert len(gated) == 1
        assert gated[0].subtask_id == "STEP-5-FOUNDER-GATE"
        for intermediate in ms.subtasks[:-1]:
            assert intermediate.requires_approval is False

    # Check MissionQueueManager.auto_enqueue_next_eligible uses RoadmapSelector & respects dependencies
    mq = MissionQueueManager(workspace_root=tmp_path)
    candidates = [
        {"objective_id": oid, "title": ALLOWLISTED_OBJECTIVES[oid]["title"], "dependencies": ALLOWLISTED_OBJECTIVES[oid]["dependencies"]}
        for oid in ("MILO-FIX-001", "MILO-FIX-002", "MILO-FIX-003")
    ]
    g_map = {
        "MILO-FIX-001": "reminder_hygiene_and_schedule",
        "MILO-FIX-002": "conversational_grounding_and_intent",
        "MILO-FIX-003": "pipeline_unnecessary_intervention_removal",
    }
    first = mq.auto_enqueue_next_eligible(
        candidate_objectives=candidates,
        goal_key_map=g_map,
        journal={"executions": {}},
        approved_objective_ids=["MILO-FIX-001", "MILO-FIX-002", "MILO-FIX-003"],
    )
    assert first is not None and first.goal_id == "MQ-MILO-FIX-001"

    # Once MILO-FIX-001 is verified, selector advances automatically to MILO-FIX-002
    second = mq.auto_enqueue_next_eligible(
        candidate_objectives=candidates,
        goal_key_map=g_map,
        journal={"executions": {"MILO-FIX-001": {"status": "VERIFIED_SUCCESS"}}},
        approved_objective_ids=["MILO-FIX-001", "MILO-FIX-002", "MILO-FIX-003"],
    )
    assert second is not None and second.goal_id == "MQ-MILO-FIX-002"
    assert len(mq.load_queue()) == 2
