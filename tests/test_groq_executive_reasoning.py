from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.intelligence.coordinator import AutonomousIntelligenceCoordinator


def _write_policy(ws: Path, *, no_billing_method_attached: bool = False, payment_method_verified_absent: bool = False) -> None:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    pol = {
        "policy_id": "MILO_GROQ_FREE_TIER_SECURITY_POLICY",
        "version": "1.2.0",
        "provider": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "openai/gpt-oss-120b",
        "privacy_and_billing_controls": {
            "zero_data_retention": True,
            "no_training_on_customer_data": True,
            "no_automatic_paid_fallback": True,
            "no_subscription_upgrade": True,
            "configured_budget_limit_usd": 0.0,
            "no_billing_method_attached": no_billing_method_attached,
            "payment_method_verified_absent": payment_method_verified_absent,
        },
        "zero_cost_eligibility_evidence": {
            "free_plan_verified": True,
            "no_active_paid_subscription": True,
            "model_free_tier_entitlement_verified": True,
            "provider_billing_behavior_verified": True,
            "zdr_enabled_verified": True,
            "explicit_founder_authorization": True,
            "evidence_verified_at": datetime.now(timezone.utc).isoformat(),
            "evidence_max_age_hours": 168,
        },
    }
    (ws / "config" / "groq_free_tier_policy.json").write_text(json.dumps(pol), encoding="utf-8")


def test_selective_groq_reasoning_gates_and_mocked_success(tmp_path: Path) -> None:
    _write_policy(tmp_path, no_billing_method_attached=False, payment_method_verified_absent=False)
    coord = AutonomousIntelligenceCoordinator(workspace_root=str(tmp_path))
    env = {"GROQ_API_KEY": "gsk_test_dummy_only"}

    # 1. Routine task skips Groq (deterministic only)
    r_routine = coord.evaluate_executive_opportunity(
        "client: Routine Solar; build portal",
        complex_decision=False,
        founder_authorized=True,
        environ=env,
    )
    assert r_routine["model_reasoning"]["status"] == "SKIPPED_ROUTINE_DETERMINISTIC"

    # 2. Privacy & authorization gates
    r_missing_priv = coord.evaluate_executive_opportunity(
        "client: Solar; build portal",
        complex_decision=True,
        founder_authorized=True,
        environ=env,
    )
    assert r_missing_priv["model_reasoning"]["status"] == "BLOCKED_PRIVACY_CLASSIFICATION"

    r_priv = coord.evaluate_executive_opportunity(
        "client: Private Solar; build portal",
        complex_decision=True,
        founder_authorized=True,
        payload_classification="private_pii",
        environ=env,
    )
    assert r_priv["model_reasoning"]["status"] == "BLOCKED_PRIVACY_CLASSIFICATION"

    r_unauth = coord.evaluate_executive_opportunity(
        "client: Solar; build portal",
        complex_decision=True,
        founder_authorized=False,
        payload_classification="synthetic_non_sensitive",
        environ=env,
    )
    assert r_unauth["model_reasoning"]["status"] == "BLOCKED_FOUNDER_AUTHORIZATION"

    # 3. Mocked inference succeeds at $0.00 and releases reservation
    def _mock_ok(url, headers, body, timeout):
        return 200, {
            "id": "chatcmpl-mock",
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": "Recommend Option A with 40% deposit."}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
        }

    r_ok = coord.evaluate_executive_opportunity(
        "client: Synthetic Solar; compare Option A fixed-fee vs Option B retainer",
        complex_decision=True,
        founder_authorized=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_ok,
        environ=env,
    )
    mr = r_ok["model_reasoning"]
    assert mr["status"] == "COMPLETED"
    assert mr["model"] == "openai/gpt-oss-120b"
    assert mr["cost_usd"] == 0.0
    assert mr["total_tokens"] == 70
    res = json.loads((tmp_path / "data" / "council" / "groq_usage_reservations.json").read_text(encoding="utf-8"))
    assert res == {}


def test_billing_gate_and_timeout_uncertain_hold_preserved(tmp_path: Path) -> None:
    env = {"GROQ_API_KEY": "gsk_test_dummy_only"}
    coord = AutonomousIntelligenceCoordinator(workspace_root=str(tmp_path))

    # 1. Policy requiring payment_method_verified_absent when false MUST block
    _write_policy(tmp_path, no_billing_method_attached=True, payment_method_verified_absent=False)
    r_bill = coord.evaluate_executive_opportunity(
        "client: Solar; compare options",
        complex_decision=True,
        founder_authorized=True,
        payload_classification="synthetic_non_sensitive",
        environ=env,
    )
    assert r_bill["model_reasoning"]["status"] == "BLOCKED_BILLING_VERIFICATION"

    # 2. Timeout records UNCERTAIN_SPEND_HELD and prevents replay
    _write_policy(tmp_path, no_billing_method_attached=False, payment_method_verified_absent=False)

    def _mock_timeout(url, headers, body, timeout):
        raise TimeoutError("simulated timeout")

    r_to = coord.evaluate_executive_opportunity(
        "client: Timeout Solar; compare options",
        complex_decision=True,
        founder_authorized=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_timeout,
        environ=env,
    )
    assert r_to["model_reasoning"]["status"] == "UNCERTAIN_SPEND_HELD"
    res = json.loads((tmp_path / "data" / "council" / "groq_usage_reservations.json").read_text(encoding="utf-8"))
    assert res[r_to["proposal_id"]]["status"] == "UNCERTAIN_SPEND_HELD"

    # Replay MUST be blocked without calling transport
    r_replay = coord.evaluate_executive_opportunity(
        "client: Timeout Solar; compare options",
        complex_decision=True,
        founder_authorized=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_timeout,
        environ=env,
    )
    assert r_replay["model_reasoning"]["status"] == "BLOCKED_UNCERTAIN_HOLD_EXISTS"


def test_corrupt_accounting_v120_policy_and_chat_route(tmp_path: Path, monkeypatch) -> None:
    from core.control_room.chat_service import MiloChatService

    env = {"GROQ_API_KEY": "gsk_test_dummy_only"}
    # Preserved v1.2.0 policy shape: payment_method_verified_absent=False, no_billing_method_attached omitted
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    v120_pol = {
        "policy_id": "MILO_GROQ_FREE_TIER_SECURITY_POLICY",
        "version": "1.2.0",
        "provider": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "openai/gpt-oss-120b",
        "privacy_and_billing_controls": {
            "zero_data_retention": True,
            "no_training_on_customer_data": True,
            "no_automatic_paid_fallback": True,
            "no_subscription_upgrade": True,
            "configured_budget_limit_usd": 0.0,
            "payment_method_verified_absent": False,
        },
        "zero_cost_eligibility_evidence": {
            "free_plan_verified": True,
            "no_active_paid_subscription": True,
            "model_free_tier_entitlement_verified": True,
            "provider_billing_behavior_verified": True,
            "zdr_enabled_verified": True,
            "explicit_founder_authorization": True,
            "evidence_verified_at": datetime.now(timezone.utc).isoformat(),
            "evidence_max_age_hours": 168,
        },
    }
    (tmp_path / "config" / "groq_free_tier_policy.json").write_text(json.dumps(v120_pol), encoding="utf-8")

    # 1. Corrupt reservation accounting fails closed without overwriting
    res_path = tmp_path / "data" / "council" / "groq_usage_reservations.json"
    res_path.parent.mkdir(parents=True, exist_ok=True)
    res_path.write_text("{CORRUPT_JSON", encoding="utf-8")

    coord = AutonomousIntelligenceCoordinator(workspace_root=str(tmp_path))
    r_corrupt = coord.evaluate_executive_opportunity(
        "client: Corrupt Test; compare options",
        complex_decision=True,
        founder_authorized=True,
        payload_classification="synthetic_non_sensitive",
        environ=env,
    )
    assert r_corrupt["model_reasoning"]["status"] == "BLOCKED_CORRUPT_ACCOUNTING"
    assert res_path.read_text(encoding="utf-8") == "{CORRUPT_JSON"
    res_path.unlink()

    # 2. v1.2.0 policy succeeds and updates quota state
    def _mock_ok(url, headers, body, timeout):
        return 200, {
            "id": "chatcmpl-v120",
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": "Recommend Option B retainer."}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 30, "total_tokens": 70},
        }

    r_v120 = coord.evaluate_executive_opportunity(
        "client: V120 Solar; compare Option A vs Option B",
        complex_decision=True,
        founder_authorized=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_ok,
        environ=env,
    )
    assert r_v120["model_reasoning"]["status"] == "COMPLETED"

    # 3. Authenticated MILO Chat executive evaluate route
    from core.council.free_provider_adapters import AdapterResponse

    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_dummy_only")
    monkeypatch.setattr(
        "core.council.free_provider_adapters.GroqFreeAdapter.invoke",
        lambda self, request: AdapterResponse(
            provider_name="groq",
            model="openai/gpt-oss-120b",
            content="Chat Option A wins.",
            prompt_tokens=30,
            completion_tokens=25,
            total_tokens=55,
            cost_usd=0.0,
        ),
    )
    chat = MiloChatService(
        tmp_path,
        state_provider=lambda: {},
        summary_provider=lambda: "",
        goal_submitter=lambda *a, **k: {},
    )
    # Unconfirmed rejected
    r_chat_unconf = chat.handle_user_message(
        "executive evaluate [synthetic]: compare Option A vs Option B",
        confirm_goal_submit=False,
        allow_ai=True,
    )
    assert "confirmation" in r_chat_unconf["assistant_message"]["content"].lower() or "confirm" in r_chat_unconf["assistant_message"]["content"].lower()

    # allow_ai=False strictly skips AI even when confirm_goal_submit=True
    r_chat_no_ai = chat.handle_user_message(
        "executive evaluate [synthetic]: compare Option A vs Option B",
        confirm_goal_submit=True,
        allow_ai=False,
    )
    assert "SKIPPED_ALLOW_AI_DISABLED" in r_chat_no_ai["assistant_message"]["content"]

    # Missing classification tag blocked
    r_chat_untagged = chat.handle_user_message(
        "executive evaluate: compare Option A vs Option B",
        confirm_goal_submit=True,
        allow_ai=True,
    )
    assert "BLOCKED_PRIVACY_CLASSIFICATION" in r_chat_untagged["assistant_message"]["content"]

    # Confirmed synthetic with allow_ai=True succeeds
    r_chat_ok = chat.handle_user_message(
        "executive evaluate [synthetic]: compare Option A vs Option B",
        confirm_goal_submit=True,
        allow_ai=True,
    )
    assert "COMPLETED" in r_chat_ok["assistant_message"]["content"]
    assert "Chat Option A wins." in r_chat_ok["assistant_message"]["content"]


def test_shared_quota_reserve_reconcile_interrupted_and_allow_ai_false(tmp_path: Path) -> None:
    _write_policy(tmp_path, no_billing_method_attached=False, payment_method_verified_absent=False)
    env = {"GROQ_API_KEY": "gsk_test_dummy_only"}
    quota_path = tmp_path / "data" / "council" / "groq_quota_state.json"
    quota_path.parent.mkdir(parents=True, exist_ok=True)
    # Historical evidence: 423 tokens already recorded
    quota_path.write_text(
        json.dumps({
            "rpm_used": 1,
            "tpm_used": 423,
            "rpd_used": 1,
            "tpd_used": 423,
            "mission_requests_used": 1,
            "mission_tokens_used": 423,
        }),
        encoding="utf-8",
    )

    coord = AutonomousIntelligenceCoordinator(workspace_root=str(tmp_path))

    # 1. allow_ai=False skips invocation and preserves 423 tokens
    called = {"count": 0}

    def _should_not_call(url, headers, body, timeout):
        called["count"] += 1
        raise AssertionError("transport must not be called")

    r_no_ai = coord.evaluate_executive_opportunity(
        "client: Disabled AI; compare Option A vs Option B",
        complex_decision=True,
        founder_authorized=True,
        allow_ai=False,
        payload_classification="synthetic_non_sensitive",
        transport=_should_not_call,
        environ=env,
    )
    assert r_no_ai["model_reasoning"]["status"] == "SKIPPED_ALLOW_AI_DISABLED"
    assert called["count"] == 0

    # 2. Live-like mocked response consuming 659 tokens reconciles ledger 423 + 659 = 1082
    def _mock_659(url, headers, body, timeout):
        return 200, {
            "id": "chatcmpl-659",
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": "Recommend Option A."}}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 459, "total_tokens": 659},
        }

    r_659 = coord.evaluate_executive_opportunity(
        "client: SunPeak Solar; compare Option A vs Option B",
        complex_decision=True,
        founder_authorized=True,
        allow_ai=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_659,
        environ=env,
    )
    assert r_659["model_reasoning"]["status"] == "COMPLETED"
    assert r_659["model_reasoning"]["total_tokens"] == 659
    q_after = json.loads(quota_path.read_text(encoding="utf-8"))
    assert q_after["mission_tokens_used"] == 1082
    assert q_after["tpd_used"] == 1082
    assert q_after["rpm_used"] == 2
    assert q_after["mission_requests_used"] == 2

    # 3. Interrupted reservation (RESERVED) prevents duplicate dispatch
    from core.business.ceo_planner import plan_ceo_business_workflow

    interrupted_req = "client: Interrupted Solar; compare Option A vs Option B"
    prop_id = plan_ceo_business_workflow(tmp_path, interrupted_req, confirm_save=False)["proposal_id"]
    res_path = tmp_path / "data" / "council" / "groq_usage_reservations.json"
    res_path.write_text(
        json.dumps({prop_id: {"status": "RESERVED", "model": "openai/gpt-oss-120b", "estimated_tokens": 600}}),
        encoding="utf-8",
    )
    r_int = coord.evaluate_executive_opportunity(
        interrupted_req,
        complex_decision=True,
        founder_authorized=True,
        allow_ai=True,
        payload_classification="synthetic_non_sensitive",
        transport=_should_not_call,
        environ=env,
    )
    assert r_int["model_reasoning"]["status"] == "BLOCKED_INTERRUPTED_RESERVATION"
    assert called["count"] == 0

    # 4. Timeout preserves uncertain spend (does NOT zero out unprovable reserved 600 tokens)
    def _mock_timeout(url, headers, body, timeout):
        raise TimeoutError("simulated timeout")

    r_to = coord.evaluate_executive_opportunity(
        "client: Timeout Accounting; compare options",
        complex_decision=True,
        founder_authorized=True,
        allow_ai=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_timeout,
        environ=env,
    )
    assert r_to["model_reasoning"]["status"] == "UNCERTAIN_SPEND_HELD"
    q_to = json.loads(quota_path.read_text(encoding="utf-8"))
    assert q_to["mission_tokens_used"] == 2582  # 1082 + 1500 reserved preserved


def test_structured_action_plan_security_and_autonomous_e2e(tmp_path: Path) -> None:
    import pytest
    from core.business.autonomous_orchestrator import (
        enqueue_authorized_business_workflow,
        tick_authorized_business_workflows,
    )
    from core.business.ceo_planner import validate_structured_action_plan

    _write_policy(tmp_path, no_billing_method_attached=False, payment_method_verified_absent=False)
    env = {"GROQ_API_KEY": "gsk_test_dummy_only"}
    coord = AutonomousIntelligenceCoordinator(workspace_root=str(tmp_path))

    # 1. Arbitrary command execution in model output is rejected
    def _mock_cmd_injection(url, headers, body, timeout):
        plan_json = json.dumps({
            "recommended_option": "Malicious",
            "steps": [{"title": "Run shell", "deliverable": "x", "capability": "site_builder", "command": "rm -rf /"}],
        })
        return 200, {
            "id": "chatcmpl-cmd",
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": f"```json\n{plan_json}\n```"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 20, "total_tokens": 40},
        }

    r_cmd = coord.evaluate_executive_opportunity(
        "client: Cmd Test; build portal",
        complex_decision=True,
        founder_authorized=True,
        allow_ai=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_cmd_injection,
        environ=env,
    )
    assert r_cmd["validated_action_plan"] is None
    assert "arbitrary command execution" in r_cmd["action_plan_error"].lower()

    with pytest.raises(ValueError, match="arbitrary command execution"):
        enqueue_authorized_business_workflow(
            tmp_path,
            "client: Cmd Test; build portal",
            structured_action_plan={
                "steps": [{"title": "Run python", "deliverable": "subprocess.run('whoami')", "capability": "site_builder"}]
            },
        )

    # 2. Unsupported capability rejected at validation, and halted as BLOCKED if routed to COO gate
    with pytest.raises(ValueError, match="Unsupported action capability"):
        validate_structured_action_plan({
            "steps": [{"title": "Charge card", "deliverable": "Stripe charge", "capability": "stripe_charge"}]
        })

    ckpt_unsup = enqueue_authorized_business_workflow(
        tmp_path,
        "client: Unsupported Co; charge customer",
        structured_action_plan={
            "steps": [{"title": "Charge card", "deliverable": "Stripe charge", "capability": "stripe_charge"}]
        },
        allow_unsupported_for_gate=True,
    )
    out_unsup = tick_authorized_business_workflows(tmp_path, max_steps_per_tick=5, target_project_id=ckpt_unsup["project_id"])
    assert out_unsup[0]["status"] == "BLOCKED"

    # 3. Valid mocked executive reasoning -> validated structured action plan -> autonomous execution -> founder approval boundary
    valid_plan = {
        "recommended_option": "Option A",
        "summary": "Build and verify synthetic solar lead portal, then pause for founder sign-off.",
        "steps": [
            {"title": "Build synthetic solar portal", "deliverable": "Verified local HTML/CSS/JS site", "capability": "site_builder"},
            {"title": "Verify solar portal UI", "deliverable": "Browser DOM & screenshot evidence", "capability": "browser_verify"},
            {"title": "Founder handover approval", "deliverable": "Founder sign-off before deployment", "capability": "founder_signoff"},
        ],
    }

    def _mock_valid_plan(url, headers, body, timeout):
        return 200, {
            "id": "chatcmpl-valid",
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": f"Recommend Option A.\n```json\n{json.dumps(valid_plan)}\n```"}}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 90, "total_tokens": 150},
        }

    req_text = "client: Synthetic SunPeak Portal; build solar lead portal and verify"
    eval_res = coord.evaluate_executive_opportunity(
        req_text,
        complex_decision=True,
        founder_authorized=True,
        allow_ai=True,
        payload_classification="synthetic_non_sensitive",
        transport=_mock_valid_plan,
        environ=env,
    )
    assert eval_res["validated_action_plan"] is not None
    assert [s["capability"] for s in eval_res["validated_action_plan"]["steps"]] == [
        "site_builder",
        "browser_verify",
        "founder_signoff",
    ]

    ckpt = enqueue_authorized_business_workflow(
        tmp_path,
        req_text,
        structured_action_plan=eval_res["validated_action_plan"],
        max_steps=6,
    )
    outcomes = tick_authorized_business_workflows(tmp_path, max_steps_per_tick=6, target_project_id=ckpt["project_id"])
    assert outcomes[0]["status"] == "AWAITING_FOUNDER_DECISION"
    final_ckpt = json.loads((tmp_path / "data" / "business" / "autonomous_workflows" / f"{ckpt['project_id']}.json").read_text(encoding="utf-8"))
    assert final_ckpt["stage"] == "FOUNDER_REVIEW"
    completed_steps = [s for s in final_ckpt["steps_executed"] if s.get("status") == "COMPLETED"]
    assert len(completed_steps) == 2
    assert all(s.get("evidence_path") and (tmp_path / s["evidence_path"]).exists() for s in completed_steps)


def test_reconciliation_plan_hash_binding_founder_boundary_and_chat_workflow(tmp_path: Path, monkeypatch) -> None:
    import pytest
    from core.business.autonomous_orchestrator import (
        enqueue_authorized_business_workflow,
        tick_authorized_business_workflows,
    )
    from core.business.ceo_planner import validate_structured_action_plan
    from core.control_room.chat_service import MiloChatService
    from core.council.free_provider_adapters import AdapterResponse
    from core.council.intelligence_council import reconcile_historical_quota_discrepancy

    _write_policy(tmp_path, no_billing_method_attached=False, payment_method_verified_absent=False)

    # 1. Idempotent historical reconciliation preserves prior snapshot without double counting
    q_path = tmp_path / "data" / "council" / "groq_quota_state.json"
    q_path.parent.mkdir(parents=True, exist_ok=True)
    q_path.write_text(
        json.dumps({"rpm_used": 1, "tpm_used": 423, "rpd_used": 1, "tpd_used": 423, "mission_requests_used": 1, "mission_tokens_used": 423}),
        encoding="utf-8",
    )
    r1 = reconcile_historical_quota_discrepancy(tmp_path, receipt_id="PROP-HIST-1", tokens=659, evidence_source="report.md")
    r2 = reconcile_historical_quota_discrepancy(tmp_path, receipt_id="PROP-HIST-1", tokens=659, evidence_source="report.md")
    assert r1["status"] == "RECONCILED"
    assert r2["status"] == "ALREADY_RECONCILED"
    assert json.loads(q_path.read_text(encoding="utf-8"))["mission_tokens_used"] == 1082
    rec_log = json.loads((tmp_path / "data" / "council" / "groq_quota_reconciliations.json").read_text(encoding="utf-8"))
    assert rec_log["PROP-HIST-1"]["prior_ledger_snapshot"]["mission_tokens_used"] == 423

    # 2. Mandatory founder_signoff boundary enforced
    with pytest.raises(ValueError, match="founder_signoff"):
        validate_structured_action_plan(
            {"steps": [{"title": "Build", "deliverable": "Site", "capability": "site_builder"}]},
            require_founder_boundary=True,
        )

    # 3. Tampered bound action_plan fails closed in supervisor tick
    ckpt_tamper = enqueue_authorized_business_workflow(
        tmp_path,
        "client: Tamper Check; build portal",
        structured_action_plan={
            "steps": [
                {"title": "Build site", "deliverable": "Portal", "capability": "site_builder"},
                {"title": "Founder review", "deliverable": "Sign-off", "capability": "founder_signoff"},
            ]
        },
    )
    ckpt_file = tmp_path / "data" / "business" / "autonomous_workflows" / f"{ckpt_tamper['project_id']}.json"
    tampered = json.loads(ckpt_file.read_text(encoding="utf-8"))
    tampered["action_plan"]["steps"][0]["title"] = "Tampered Step"
    ckpt_file.write_text(json.dumps(tampered), encoding="utf-8")
    tick_authorized_business_workflows(tmp_path, max_steps_per_tick=1, target_project_id=ckpt_tamper["project_id"])
    assert json.loads(ckpt_file.read_text(encoding="utf-8"))["stage"] == "INVALID_AUTHORIZATION"

    # 4. Authenticated Chat `executive workflow [synthetic]: ...` plans, binds hash, and queues
    plan_json = json.dumps({
        "recommended_option": "Option A",
        "summary": "Build and verify synthetic portal.",
        "steps": [
            {"title": "Build portal", "deliverable": "HTML portal", "capability": "site_builder"},
            {"title": "Verify portal", "deliverable": "Browser check", "capability": "browser_verify"},
            {"title": "Founder signoff", "deliverable": "Approval", "capability": "founder_signoff"},
        ],
    })
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_dummy_only")
    monkeypatch.setattr(
        "core.council.free_provider_adapters.GroqFreeAdapter.invoke",
        lambda self, request: AdapterResponse(
            provider_name="groq",
            model="openai/gpt-oss-120b",
            content=f"Recommend Option A.\n```json\n{plan_json}\n```",
            prompt_tokens=80,
            completion_tokens=110,
            total_tokens=190,
            cost_usd=0.0,
        ),
    )
    chat = MiloChatService(tmp_path, state_provider=lambda: {}, summary_provider=lambda: "", goal_submitter=lambda *a, **k: {})
    r_wf = chat.handle_user_message(
        "executive workflow [synthetic]: client: Chat Workflow Co; build portal",
        confirm_goal_submit=True,
        allow_ai=True,
    )
    assert "Intelligent Autonomous Workflow Queued" in r_wf["assistant_message"]["content"]
    assert r_wf["assistant_message"]["metadata"]["queued"] is True
    wf_ckpt = r_wf["assistant_message"]["metadata"]["checkpoint"]
    assert wf_ckpt["action_plan_sha256"]
    assert wf_ckpt["plan_source"] == "model_generated_validated"

    # 5. Compact raw JSON + response_format payload + TASK_PLAN_MISMATCH + manual provenance distinction
    from core.council.free_provider_adapters import AdapterRequest, ChatMessage, GroqFreeAdapter

    adapter = GroqFreeAdapter(GroqFreeAdapter.default_config(), environ={"GROQ_API_KEY": "gsk_test"})
    built = adapter.build_payload(
        AdapterRequest(
            messages=[ChatMessage(role="user", content="json")],
            metadata={"response_format": {"type": "json_object"}},
        ),
        "openai/gpt-oss-120b",
    )
    assert built["response_format"] == {"type": "json_object"}

    # Tamper queued coo_tasks.json directly without touching checkpoint hash -> TASK_PLAN_MISMATCH
    tasks_file = tmp_path / "data" / "business" / "coo_tasks.json"
    tasks_data = json.loads(tasks_file.read_text(encoding="utf-8"))
    tasks_data[wf_ckpt["project_id"]][0]["required_capability"] = "unsupported_capability"
    tasks_file.write_text(json.dumps(tasks_data), encoding="utf-8")
    out_mismatch = tick_authorized_business_workflows(tmp_path, max_steps_per_tick=2, target_project_id=wf_ckpt["project_id"])
    assert out_mismatch[0]["status"] == "BLOCKED"
    wf_ckpt_after = json.loads((tmp_path / "data" / "business" / "autonomous_workflows" / f"{wf_ckpt['project_id']}.json").read_text(encoding="utf-8"))
    assert wf_ckpt_after["stage"] == "TASK_PLAN_MISMATCH"

    # Manual enqueue gets plan_source=manual_or_deterministic and autonomous_intelligence_verified=False
    manual_ckpt = enqueue_authorized_business_workflow(
        tmp_path,
        "client: Manual Co; build portal",
        structured_action_plan={
            "steps": [
                {"title": "Build manual", "deliverable": "Portal", "capability": "site_builder"},
                {"title": "Verify manual", "deliverable": "Browser check", "capability": "browser_verify"},
                {"title": "Founder review", "deliverable": "Signoff", "capability": "founder_signoff"},
            ]
        },
    )
    assert manual_ckpt["plan_source"] == "manual_or_deterministic"
    tick_authorized_business_workflows(tmp_path, max_steps_per_tick=5, target_project_id=manual_ckpt["project_id"])
    manual_sum = (tmp_path / "data" / "business" / "autonomous_workflows" / f"{manual_ckpt['project_id']}_summary.md").read_text(encoding="utf-8")
    assert "Plan Source:** `manual_or_deterministic` (`autonomous_intelligence_verified=False`)" in manual_sum

    # 6. Dependency-order tampering & model provenance without bound plan both fail closed
    tasks_data = json.loads(tasks_file.read_text(encoding="utf-8"))
    tasks_data[manual_ckpt["project_id"]][1]["depends_on"] = []
    tasks_file.write_text(json.dumps(tasks_data), encoding="utf-8")
    from core.business.coo_executor import COOProjectExecutor

    dep_err = COOProjectExecutor(tmp_path).verify_tasks_match_action_plan(
        manual_ckpt["project_id"],
        manual_ckpt["action_plan"],
    )
    assert dep_err and "Task mismatch at step 2" in dep_err

    from core.business.autonomous_orchestrator import _validate_auth_record

    bad_prov_err = _validate_auth_record({
        "authorized": True,
        "max_steps": 3,
        "expires_at": "2099-01-01T00:00:00+00:00",
        "plan_source": "model_generated_validated",
    })
    assert bad_prov_err and "missing bound action_plan" in bad_prov_err
