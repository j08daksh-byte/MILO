"""V7 Acceptance Test: End-to-End Companion Workflows, Reminder Delivery, and Groq Free-Tier Transition."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))
if str(_WS / "core" / "assistant") not in sys.path:
    sys.path.insert(0, str(_WS / "core" / "assistant"))
if str(_WS / "core" / "council") not in sys.path:
    sys.path.insert(0, str(_WS / "core" / "council"))

import pytest

from core.assistant.companion_workflow_runner import (
    CompanionWorkflowRunner,
    PrivacyBoundaryGuard,
    ReminderManager,
    ReminderPriority,
    ReminderStatus,
)
from core.assistant.daily_habit_tracker import DailyHabitTracker
from core.assistant.daily_schedule_optimizer import (
    EnergyLevel,
    FixedCommitment,
    TaskCategory,
    TimeSlot,
    WorkTask,
)
from core.assistant.decision_journal import DecisionJournal
from core.assistant.executive_briefing import ExecutiveBriefingGenerator
from core.assistant.personal_knowledge_vault import PersonalKnowledgeVault
from core.assistant.study_session_planner import StudyItem, StudySessionPlanner
from core.control_room.service import ControlRoomService
from core.council.free_provider_adapters import (
    BillingVerificationError,
    GroqFreeAdapter,
    ProviderAdapterError,
    ProviderRequestError,
    QuotaAwareIndependentReviewer,
    ReviewQuotaState,
)
from core.council.intelligence_council import IntelligenceCouncilCoordinator


def test_end_to_end_companion_planning_study_knowledge_and_briefing(tmp_path: Path):
    """Verify V6+V7 companion workflows end-to-end through ControlRoomService & ExecutiveBriefingGenerator."""
    comp_dir = tmp_path / "data" / "companion"
    comp_dir.mkdir(parents=True, exist_ok=True)

    # 1. Synthetic habits
    tracker = DailyHabitTracker(storage_path=comp_dir / "habits.json")
    tracker.register_habit("Synthetic Deep Study", target_per_week=5)
    tracker.check_in("Synthetic Deep Study")

    # 2. Synthetic knowledge vault
    vault = PersonalKnowledgeVault(vault_dir=comp_dir / "vault", auto_index=True)
    vault.add_note(
        note_id="algorithms-01.md",
        title="Dijkstra Shortest Path",
        content="Use a min-heap priority queue for non-negative edge weights.",
        tags=["algorithms", "study"],
        persist=True,
    )

    # 3. Synthetic decision follow-up
    dj = DecisionJournal()
    dj.record_decision(
        title="Adopt SM-2 spaced repetition",
        decision="Schedule daily 30-min SM-2 review blocks",
        rationale="Maximizes recall with minimal time",
        follow_up_date=date.today(),
    )
    (comp_dir / "decision_journal.json").write_text(dj.to_json(), encoding="utf-8")

    # 4. Synthetic study planner
    planner = StudySessionPlanner()
    planner.add_item(
        StudyItem(
            item_id="STUDY-SYNTH-01",
            topic="Dijkstra Complexity Proof",
            subject="Graphs",
            estimated_minutes=25,
            priority=5,
        )
    )
    (comp_dir / "study_planner.json").write_text(planner.to_json(), encoding="utf-8")

    # 5. ExecutiveBriefingGenerator & ControlRoomService integration
    briefing_gen = ExecutiveBriefingGenerator(workspace_root=tmp_path)
    digest = briefing_gen.get_companion_digest(period="morning")
    assert digest["study_stats"]["total_items"] == 1
    assert len(digest["due_study_items"]) == 1
    assert len(digest["top_nudges"]) >= 2

    full_briefing = briefing_gen.generate_briefing()
    assert "## 8. Personal Companion Digest" in full_briefing.markdown_content
    assert "Study Due Items" in full_briefing.markdown_content

    svc = ControlRoomService(workspace_root=tmp_path)
    summary = svc.get_companion_summary(period="morning")
    assert summary["study_stats"]["total_items"] == 1

    hits = svc.search_companion_knowledge("priority queue")
    assert len(hits) == 1
    assert hits[0]["title"] == "Dijkstra Shortest Path"

    # 6. Daily planning & multi-step study workflow through ControlRoomService
    schedule = svc.optimize_companion_schedule(
        commitments=[
            FixedCommitment(
                title="Synthetic Standup",
                start_minute=10 * 60,
                end_minute=10 * 60 + 30,
            )
        ],
        tasks=[
            WorkTask(
                task_id="T-STUDY-1",
                title="Dijkstra Review",
                duration_minutes=45,
                category=TaskCategory.STUDY,
                required_energy=EnergyLevel.HIGH,
                priority=5,
            )
        ],
    )
    assert len(schedule["blocks"]) >= 1

    wf = svc.run_companion_study_workflow(
        namespace="synthetic_personal",
        topic="Dijkstra Review",
        start_at=datetime.now(timezone.utc) + timedelta(minutes=30),
        duration_minutes=30,
    )
    assert wf["success"] is True
    assert len(wf["steps"]) >= 1


def test_genuine_reminder_scheduling_and_delivery():
    """Verify reminders transition genuinely from PENDING -> TRIGGERED -> ACKNOWLEDGED."""
    now = datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc)
    mgr = ReminderManager(PrivacyBoundaryGuard())
    rem = mgr.add_reminder(
        namespace="synthetic_personal",
        title="Start SM-2 Graph Review",
        due_at=now + timedelta(minutes=15),
        priority=ReminderPriority.HIGH,
    )
    assert rem.status == ReminderStatus.PENDING

    # Before due time: not delivered
    assert mgr.trigger_due_reminders("synthetic_personal", as_of=now) == []

    # At/after due time: genuinely triggered and delivered
    delivered = mgr.trigger_due_reminders("synthetic_personal", as_of=now + timedelta(minutes=16))
    assert len(delivered) == 1
    assert delivered[0].reminder_id == rem.reminder_id
    assert delivered[0].status == ReminderStatus.TRIGGERED

    acked = mgr.acknowledge_reminder("synthetic_personal", rem.reminder_id)
    assert acked.status == ReminderStatus.ACKNOWLEDGED

    # Also verify CompanionWorkflowRunner.execute_study_tick triggers due reminders
    runner = CompanionWorkflowRunner()
    wf_res = runner.plan_study_workflow(
        namespace="synthetic_personal",
        topic="Spaced Repetition",
        start_at=now + timedelta(minutes=30),
        duration_minutes=25,
        reminder_lead_minutes=15,
    )
    tick_res = runner.execute_study_tick(
        namespace="synthetic_personal",
        as_of=now + timedelta(minutes=25),
    )
    assert len(tick_res["triggered_reminders"]) == 1
    wf_rem_id = tick_res["triggered_reminders"][0]
    assert runner.read_reminder("synthetic_personal", "synthetic_personal", wf_rem_id).status == ReminderStatus.TRIGGERED


def test_groq_free_tier_policy_and_synthetic_cross_provider_review():
    """Verify corrected Groq model config, discovery, quota bounds, and synthetic review."""
    cfg = GroqFreeAdapter.default_config()
    assert cfg.default_model == "openai/gpt-oss-120b"
    assert cfg.max_spend_usd == 0.0

    policy_path = _WS / "config" / "groq_free_tier_policy.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    assert policy["default_model"] == "openai/gpt-oss-120b"
    assert "llama-3.3-70b-versatile" in policy["enterprise_only_excluded_models"]
    assert policy["privacy_and_billing_controls"]["zero_data_retention"] is True
    assert policy["privacy_and_billing_controls"]["payment_method_status"] == "UNVERIFIED"
    assert policy["privacy_and_billing_controls"]["payment_method_verified_absent"] is False
    assert policy["privacy_and_billing_controls"]["configured_budget_limit_usd"] == 0.0
    assert policy["privacy_and_billing_controls"]["require_explicit_founder_authorization"] is True
    assert policy["zero_cost_eligibility_evidence"]["free_plan_verified"] is True

    # Offline mock transports (zero external API calls)
    def mock_get_models(url: str, headers: dict, timeout: float):
        assert url.endswith("/models")
        assert headers["Authorization"] == "Bearer gsk_synthetic_test_token"
        return 200, {
            "data": [
                {"id": "llama-3.3-70b-versatile"},
                {"id": "openai/gpt-oss-120b"},
            ]
        }

    captured_models = []

    def mock_post_chat(url: str, headers: dict, body: bytes, timeout: float):
        payload = json.loads(body.decode("utf-8"))
        captured_models.append(payload["model"])
        return 200, {
            "model": payload["model"],
            "choices": [{"message": {"content": "APPROVE: Synthetic architecture summary looks sound."}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
        }

    adapter = GroqFreeAdapter(
        cfg,
        transport=mock_post_chat,
        environ={"GROQ_API_KEY": "gsk_synthetic_test_token"},
    )
    discovered = adapter.discover_available_models(get_transport=mock_get_models)
    selected = adapter.select_free_tier_model(discovered)
    assert selected == "openai/gpt-oss-120b"

    # Fail-closed when billing eligibility is unverified (no policy or stale evidence)
    unverified_reviewer = QuotaAwareIndependentReviewer(
        adapter,
        billing_verified=False,
    )
    with pytest.raises(BillingVerificationError):
        unverified_reviewer.review("Synthetic review should block without zero-cost eligibility evidence")

    # Evidence-based policy v1.2.0 passes eligibility gate
    evidenced_reviewer = QuotaAwareIndependentReviewer(
        adapter,
        policy_path=policy_path,
    )
    assert evidenced_reviewer.billing_verified is True

    reviewer = QuotaAwareIndependentReviewer(
        adapter,
        quota_state=ReviewQuotaState(rpm_limit=24, tpm_limit=6400, rpd_limit=800, tpd_limit=160000),
        billing_verified=True,
    )

    # Sensitive payload must be blocked before any outbound call
    with pytest.raises(ProviderAdapterError):
        reviewer.review("Leak test gsk_123456")

    # Synthetic non-sensitive review succeeds at $0.00
    resp = reviewer.review(
        "Synthetic review: StudySessionPlanner uses SM-2 intervals and isolated JSON persistence.",
        discovered_models=discovered,
        estimated_tokens=200,
    )
    assert resp.model == "openai/gpt-oss-120b"
    assert resp.cost_usd == 0.0
    assert "APPROVE" in resp.content
    assert captured_models == ["openai/gpt-oss-120b"]
    assert reviewer.receipts[-1].status == "SUCCESS"

    # Quota exhaustion guard
    reviewer.quota_state.tpm_used = 6300
    with pytest.raises(ProviderRequestError):
        reviewer.review("Another synthetic review", estimated_tokens=200)


def test_council_groq_review_risk_gating_and_fail_closed(tmp_path: Path):
    """Verify IntelligenceCouncilCoordinator risk-based gating, billing gate, and synthetic offline review."""
    council = IntelligenceCouncilCoordinator(workspace_root=tmp_path)

    # Low-risk objective skips external review
    skipped = council.run_independent_groq_review(
        objective_id="OBJ-LOW",
        sanitized_summary="Synthetic trivial formatting note",
        high_risk=False,
        uncertainty_score=1,
        founder_authorized=True,
    )
    assert skipped["status"] == "SKIPPED_LOW_RISK"

    # High-risk without founder authorization blocks
    no_auth = council.run_independent_groq_review(
        objective_id="OBJ-HIGH-1",
        sanitized_summary="Synthetic auth flow",
        high_risk=True,
        founder_authorized=False,
    )
    assert no_auth["status"] == "BLOCKED_FOUNDER_AUTHORIZATION"

    # High-risk with unverified billing blocks fail-closed
    unverified = council.run_independent_groq_review(
        objective_id="OBJ-HIGH-2",
        sanitized_summary="Synthetic auth flow",
        high_risk=True,
        founder_authorized=True,
        billing_verified=False,
    )
    assert unverified["status"] == "BLOCKED_BILLING_VERIFICATION"

    # Authorized + billing verified + offline mock transport completes cleanly
    def mock_post(url: str, headers: dict, body: bytes, timeout: float):
        return 200, {
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": "PASS: Synthetic review verified."}}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 20, "total_tokens": 110},
        }

    completed = council.run_independent_groq_review(
        objective_id="OBJ-HIGH-3",
        sanitized_summary="Synthetic auth flow",
        high_risk=True,
        founder_authorized=True,
        billing_verified=True,
        transport=mock_post,
        environ={"GROQ_API_KEY": "gsk_synthetic_test_token"},
    )
    assert completed["status"] == "COMPLETED"
    assert completed["verdict"] == "PASS"
    assert completed["cost_usd"] == 0.0
