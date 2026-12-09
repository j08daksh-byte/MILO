from __future__ import annotations

from pathlib import Path

from core.control_room.chat_service import MiloChatService
from core.council.models import TaskComplexity
from core.council.router import ModelRouter


def test_jarvis_debate_then_lock_rule_overrides_future_debate(tmp_path: Path) -> None:
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})

    # 1. Before locking a rule, debate/improvise challenges & suggests improvements
    reply1, mode1, tok1, meta1 = svc._route_reply(
        "should we use PostgreSQL or SQLite for local MILO memory?",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert mode1 == "deterministic_jarvis_debate"
    assert tok1 == 0
    assert meta1["awaiting_founder_rule"] is True

    # 2. Founder locks final rule -> stored in DecisionLogger
    reply2, mode2, tok2, meta2 = svc._route_reply(
        "final rule: use SQLite for local MILO memory",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert mode2 == "deterministic_locked_rule_saved"
    assert tok2 == 0
    assert "use SQLite for local MILO memory" in meta2["locked_rule"]

    # 3. Future question on same topic follows locked rule with zero debate
    reply3, mode3, tok3, meta3 = svc._route_reply(
        "what do you think about local MILO memory SQLite?",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert mode3 == "deterministic_locked_rule_applied"
    assert tok3 == 0
    assert "zero debate" in reply3.lower()
    assert meta3["decision_id"] == meta2["decision_id"]


def test_task_based_routing_auto_shift_and_refill_auto_resume() -> None:
    router = ModelRouter()
    eligible = {
        "antigravity": {"eligible": True, "may_train_on_free_tier": False},
        "codex": {"eligible": True, "may_train_on_free_tier": False},
        "groq": {"eligible": True, "may_train_on_free_tier": False},
        "gemini_api": {"eligible": True, "may_train_on_free_tier": True},
    }

    # 1. Deterministic tasks spend 0 AI tokens
    det = router.select_task_based_provider_plan(task_type="reminders", eligible_providers=eligible)
    assert det["status"] == "DETERMINISTIC_ZERO_TOKEN"
    assert det["estimated_tokens"] == 0

    # 2. Routine research prefers Groq ZDR to save Antigravity coding quota
    routine = router.select_task_based_provider_plan(
        task_type="research",
        complexity=TaskComplexity.SIMPLE,
        eligible_providers=eligible,
    )
    assert routine["status"] == "PROVIDER_SELECTED"
    assert routine["provider"] == "groq"

    # 3. High-priority coding routes to Antigravity High, and auto-shifts to Codex if Antigravity hits 429
    shifted = router.select_task_based_provider_plan(
        task_type="coding",
        complexity=TaskComplexity.COMPLEX,
        eligible_providers=eligible,
        cooldown_until_by_provider={"antigravity": 2000.0},
        now_ts=1000.0,
        high_priority=True,
        sensitive_code=True,
    )
    assert shifted["status"] == "PROVIDER_SELECTED"
    assert shifted["provider"] == "codex"
    assert shifted["model"] == "gpt-6-luna"
    assert shifted["auto_shifted"] is True

    # 4. If all eligible providers are in 429 cooldown, schedules earliest refill auto-resume
    all_cd = router.select_task_based_provider_plan(
        task_type="coding",
        complexity=TaskComplexity.MODERATE,
        eligible_providers=eligible,
        cooldown_until_by_provider={"antigravity": 1600.0, "codex": 1300.0, "groq": 1900.0},
        now_ts=1000.0,
        sensitive_code=True,
    )
    assert all_cd["status"] == "COOLDOWN_AUTO_RESUME_SCHEDULED"
    assert all_cd["auto_resume_scheduled"] is True
    assert all_cd["resume_at_epoch"] == 1300.0
