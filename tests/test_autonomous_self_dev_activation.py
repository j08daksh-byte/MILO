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
    """Copy minimal needed source/config trees + frozen acceptance tests into tmp_path."""
    for rel_dir in ("core", "config"):
        shutil.copytree(DEV_ROOT / rel_dir, tmp_path / rel_dir)
    (tmp_path / "tests").mkdir(parents=True, exist_ok=True)
    for frozen_name in (
        "test_frozen_milo_fix_001.py",
        "test_frozen_milo_fix_002.py",
        "test_frozen_milo_fix_003.py",
    ):
        src_ft = DEV_ROOT / "tests" / frozen_name
        if src_ft.exists():
            shutil.copy2(src_ft, tmp_path / "tests" / frozen_name)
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
        assert rcpt["sandbox_results"]["real_sandbox_verified"] is True
        assert rcpt["sandbox_results"]["frozen_acceptance_verified"] is True
        assert rcpt["sandbox_results"]["capability_count"] == 0
        assert rcpt["sandbox_results"]["acl_revoked"] is True
        assert rcpt["sandbox_results"]["exit_code"] == 0
        assert rcpt["staging_info"]["trusted_source_untouched"] is True
        assert rcpt["staging_info"]["founder_approved"] is False
        assert rcpt["staging_info"]["promoted"] is False
    # MILO-FIX-001 must produce validated multi-file patch (reminder_manager.py + chat_service.py + test)
    fix1_paths = {d["relative_path"] for d in result["receipts"][0]["deliverable_files"]}
    assert {"core/assistant/reminder_manager.py", "core/control_room/chat_service.py", "tests/test_milo_fix_001_reminders.py"} <= fix1_paths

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


def _write_bound_live_auth(
    ws: Path,
    *,
    objective_id: str = "MILO-FIX-001",
    nonce: str = "nonce_0123456789abcdef0123456789abcdef",
    expires_offset_s: int = 3600,
    baseline_commit: str = "a" * 40,
    baseline_tree: str = "b" * 40,
    selected_model: str = "gemini-4-hydrogen-medium",
    max_coding_calls: int = 1,
) -> dict:
    from datetime import datetime, timedelta, timezone

    spec = ALLOWLISTED_OBJECTIVES[objective_id]
    permitted = sorted(set(list(spec["target_files"]) + list(spec["test_files"])))
    exp = (datetime.now(timezone.utc) + timedelta(seconds=expires_offset_s)).isoformat()
    rec = {
        "authorization_request_id": "AUTODEV-TEST-LIVE-01",
        "founder_approved": True,
        "authorized_by": "j08daksh-byte",
        "founder_identity": "j08daksh-byte",
        "candidate_id": "RC_MILO_AUTODEV_ACTIVATION_20261208",
        "campaign_id": "MILO-AUTODEV-TEST-01",
        "baseline_commit_sha": baseline_commit,
        "baseline_tree_sha": baseline_tree,
        "approved_objective_ids": [objective_id],
        "permitted_files": permitted,
        "selected_provider": "antigravity",
        "selected_model": selected_model,
        "max_coding_calls": max_coding_calls,
        "max_tokens_per_call": 15000,
        "max_spend_usd": 0.0,
        "auto_promote": False,
        "production_access": "none",
        "expires_at": exp,
        "nonce": nonce,
    }
    rec["authorization_binding_sha256"] = GenuineAIExecutor.compute_live_auth_binding_sha256(rec)
    p = ws / "data" / "activation" / "founder_authorization.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def test_cryptographic_live_binding_scope_expiry_and_single_use_nonce(tmp_path: Path) -> None:
    live_ex = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=False, max_spend_usd=0.0)

    # 1. Raw unverified auth_context dict without verified disk founder_authorization.json fails closed
    with pytest.raises(UntrustedPromptRejectedError, match="missing verified local authorization"):
        live_ex.validate_objective_authorization(
            "MILO-FIX-001",
            "j08daksh-byte",
            auth_context={"authorized": True, "founder_identity": "j08daksh-byte", "nonce": "fake_nonce_1234567890"},
        )

    # 2. Expired authorization fails closed
    _write_bound_live_auth(tmp_path, expires_offset_s=-60, nonce="expired_nonce_0123456789abcdef01")
    with pytest.raises(UntrustedPromptRejectedError, match="expired"):
        live_ex.validate_objective_authorization("MILO-FIX-001", "j08daksh-byte")

    # 3. Caller-supplied scope expansion rejected even when valid disk auth exists
    valid_rec = _write_bound_live_auth(tmp_path, nonce="valid_nonce_0123456789abcdef012345")
    with pytest.raises(UntrustedPromptRejectedError, match="scope expansion rejected"):
        live_ex.validate_objective_authorization(
            "MILO-FIX-001",
            "j08daksh-byte",
            approved_objective_ids=["MILO-FIX-001", "MILO-FIX-002"],
        )

    # 4. Valid bound authorization succeeds once and consumes nonce; replay fails closed
    spec = live_ex.validate_objective_authorization("MILO-FIX-001", "j08daksh-byte", auth_context=valid_rec)
    assert spec["domain"] == "companion_reliability"

    live_ex2 = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=False, max_spend_usd=0.0)
    with pytest.raises(UntrustedPromptRejectedError, match="already been consumed"):
        live_ex2.validate_objective_authorization("MILO-FIX-001", "j08daksh-byte", auth_context=valid_rec)


def test_single_call_cap_no_fallback_quota_hold_and_multifile_validation(tmp_path: Path, monkeypatch) -> None:
    from core.self_dev.genuine_ai_executor import ModelQuotaExhaustedError

    # Preserve existing unrelated hold
    res_file = tmp_path / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_file.parent.mkdir(parents=True, exist_ok=True)
    res_file.write_text(
        json.dumps({"UDEV3-TASK-1B-CHAT-INTEGRATED-DIGEST": {"status": "UNCERTAIN_SPEND_HELD", "tokens": 15000}}),
        encoding="utf-8",
    )

    _write_bound_live_auth(tmp_path, nonce="quota_nonce_0123456789abcdef0123")
    live_ex = GenuineAIExecutor(workspace_root=tmp_path, mock_provider=False, max_spend_usd=0.0)
    live_ex.validate_objective_authorization("MILO-FIX-001", "j08daksh-byte")

    # Multi-file validator rejects partial single-file payload for multi-target MILO-FIX-001
    with pytest.raises(ValueError, match="requires multi-file patch"):
        GenuineAIExecutor._extract_multi_file_payload(
            json.dumps({"code": "def f(): pass", "test": "def test_f(): pass"}),
            target_files=["core/assistant/reminder_manager.py", "core/control_room/chat_service.py"],
            test_files=["tests/test_milo_fix_001_reminders.py"],
            required_target_files=["core/assistant/reminder_manager.py", "core/control_room/chat_service.py"],
        )

    # Simulate CLI failure with incomplete accounting -> single call only (no fallback), UNCERTAIN_SPEND_HELD retained
    cli_calls: list[str] = []

    def fake_run(cmd, **_kwargs):
        cli_calls.append(" ".join(str(c) for c in cmd))
        raise RuntimeError("simulated_cli_interrupt")

    monkeypatch.setattr("subprocess.run", fake_run)
    # Create dummy agy path check bypass via shutil.which
    dummy_agy = tmp_path / "agy.exe"
    dummy_agy.write_text("stub", encoding="utf-8")
    monkeypatch.setattr("shutil.which", lambda name: str(dummy_agy) if name == "agy" else None)

    with pytest.raises(RuntimeError, match="simulated_cli_interrupt"):
        live_ex.invoke_model_for_objective("MILO-FIX-001", ALLOWLISTED_OBJECTIVES["MILO-FIX-001"])

    # Exactly 1 CLI attempt (no model fallback, no retry)
    assert len(cli_calls) == 1
    assert live_ex._coding_calls_made == 1

    # Second CLI call blocked immediately at boundary
    with pytest.raises(ModelQuotaExhaustedError, match="Enforced CLI call limit reached"):
        live_ex._invoke_antigravity_cli("prompt", model="gemini-4-hydrogen-medium", allow_fallback=False, max_calls=1)

    # Reservation turned into UNCERTAIN_SPEND_HELD while original UDEV3 hold stayed intact
    holds = json.loads(res_file.read_text(encoding="utf-8"))
    assert holds["UDEV3-TASK-1B-CHAT-INTEGRATED-DIGEST"]["status"] == "UNCERTAIN_SPEND_HELD"
    autodev_holds = [v for k, v in holds.items() if k.startswith("AUTODEV:MILO-FIX-001:")]
    assert len(autodev_holds) == 1 and autodev_holds[0]["status"] == "UNCERTAIN_SPEND_HELD"


def test_resident_supervisor_executes_one_authorized_and_returns_restricted(tmp_path: Path, monkeypatch) -> None:
    from scripts.run_milo_supervised_worker import run_bounded_pass

    (tmp_path / "core").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "milestones").mkdir(parents=True, exist_ok=True)
    _write_bound_live_auth(tmp_path, nonce="sup_nonce_0123456789abcdef012345")

    seen_campaigns: list[str] = []

    def fake_campaign(self, **kwargs):
        seen_campaigns.append(kwargs["start_objective_id"])
        return {"status": "CAMPAIGN_COMPLETED", "executed_objectives": [kwargs["start_objective_id"]]}

    monkeypatch.setattr(GenuineAIExecutor, "execute_campaign_sequence", fake_campaign)
    # Run 2 bounded cycles with execute_one_authorized=True: cycle 1 executes 1 objective, then latches restricted_mode=True
    res = run_bounded_pass(
        workspace_root=tmp_path,
        max_cycles=2,
        poll_interval_seconds=0.01,
        enforce_singleton=False,
        inbox_only=False,
        execute_one_authorized=True,
    )
    assert seen_campaigns == ["MILO-FIX-001"]
    assert res["restricted_mode"] is True
    mode_state = json.loads((tmp_path / "data" / "autonomous_dev" / "supervisor_mode_state.json").read_text(encoding="utf-8"))
    assert mode_state["mode"] == "RESTRICTED_INBOX_ONLY"
    assert mode_state["restricted_mode"] is True
    assert mode_state["execute_one_authorized_completed"] is True
