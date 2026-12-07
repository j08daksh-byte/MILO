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
        transport=_mock_timeout,
        environ=env,
    )
    assert r_replay["model_reasoning"]["status"] == "BLOCKED_UNCERTAIN_HOLD_EXISTS"
