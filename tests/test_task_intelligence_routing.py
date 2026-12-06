"""Deterministic & FastAPI tests for MILO task-aware routing, credential security, and typed tool intents."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.antigravity import AntigravityAdapter, AntigravityResult
from core.control_room.server import create_app
from core.control_room.service import ControlRoomService
from core.coordinator import MiloCoordinator
from core.council.economy import EconomyMode, TokenQuotaEconomy
from core.council.free_provider_adapters import (
    AdapterRequest,
    ChatMessage,
    GeminiFreeAdapter,
    SpendGuardViolationError,
)
from core.council.telemetry import UsageLedger
from core.economy.provider_quota_telemetry import ProviderConfig, ProviderQuotaTelemetry, QuotaWindowConfig
from core.router.capability_router import CapabilityRouter, DataClassification, TaskCategory
from core.security.local_credential_store import LocalCredentialStore


def _make_inventory(
    *,
    agy: bool = True,
    gemini: bool = False,
    openrouter: bool = False,
    groq_present: bool = True,
    groq_eligible: bool = False,
    ollama: bool = False,
) -> dict:
    return {
        "providers": {
            "antigravity": {
                "provider_id": "antigravity",
                "display_name": "Antigravity CLI",
                "env_var": None,
                "signup_url": "https://antigravity.google/",
                "privacy_note": "Workspace CLI session",
                "credential_present": agy,
                "credential_source": "windows_credman:gemini:antigravity" if agy else "missing",
                "eligible": agy,
                "active_verified": agy,
                "may_train_on_free_tier": False,
                "supports_workspace_tools": True,
                "block_reason": "" if agy else "CLI/session missing.",
            },
            "gemini_api": {
                "provider_id": "gemini_api",
                "display_name": "Google Gemini API (Free Tier)",
                "env_var": "GEMINI_API_KEY",
                "signup_url": "https://aistudio.google.com/apikey",
                "privacy_note": "Product improvement allowed on free tier.",
                "credential_present": gemini,
                "credential_source": "env:GEMINI_API_KEY" if gemini else "missing",
                "eligible": gemini,
                "active_verified": False,
                "may_train_on_free_tier": True,
                "supports_workspace_tools": False,
                "block_reason": "" if gemini else "Missing GEMINI_API_KEY.",
            },
            "openrouter": {
                "provider_id": "openrouter",
                "display_name": "OpenRouter (:free)",
                "env_var": "OPENROUTER_API_KEY",
                "signup_url": "https://openrouter.ai/settings/keys",
                "privacy_note": "Free models only.",
                "credential_present": openrouter,
                "credential_source": "env:OPENROUTER_API_KEY" if openrouter else "missing",
                "eligible": openrouter,
                "active_verified": False,
                "may_train_on_free_tier": True,
                "supports_workspace_tools": False,
                "block_reason": "" if openrouter else "Missing OPENROUTER_API_KEY.",
            },
            "cerebras": {
                "provider_id": "cerebras",
                "display_name": "Cerebras",
                "env_var": "CEREBRAS_API_KEY",
                "signup_url": "https://cloud.cerebras.ai/",
                "privacy_note": "Terms check required.",
                "credential_present": False,
                "credential_source": "missing",
                "eligible": False,
                "active_verified": False,
                "may_train_on_free_tier": True,
                "supports_workspace_tools": False,
                "block_reason": "Missing CEREBRAS_API_KEY.",
            },
            "groq": {
                "provider_id": "groq",
                "display_name": "Groq",
                "env_var": "GROQ_API_KEY",
                "signup_url": "https://console.groq.com/keys",
                "privacy_note": "Held billing reservation.",
                "credential_present": groq_present,
                "credential_source": "env:GROQ_API_KEY" if groq_present else "missing",
                "eligible": groq_eligible,
                "active_verified": False,
                "may_train_on_free_tier": False,
                "supports_workspace_tools": False,
                "block_reason": "HELD_BILLING_RESERVATION: held fail-closed." if not groq_eligible else "",
            },
            "ollama": {
                "provider_id": "ollama",
                "display_name": "Ollama Local",
                "env_var": None,
                "signup_url": "https://ollama.com/download",
                "privacy_note": "Local private.",
                "credential_present": ollama,
                "credential_source": "local_loopback_no_key" if ollama else "endpoint_down",
                "eligible": ollama,
                "active_verified": ollama,
                "may_train_on_free_tier": False,
                "supports_workspace_tools": False,
                "block_reason": "" if ollama else "Offline.",
            },
        },
        "missing_recommended_onboarding": [] if (gemini and openrouter) else [
            {
                "provider_id": "gemini_api",
                "display_name": "Google Gemini API (Free Tier)",
                "env_var": "GEMINI_API_KEY",
                "signup_url": "https://aistudio.google.com/apikey",
                "privacy_note": "Product improvement allowed on free tier.",
            }
        ],
    }


def test_credential_inventory_presence_only_and_groq_held_fail_closed(tmp_path: Path):
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config" / "groq_free_tier_policy_v1_1_0.json").write_text(
        json.dumps(
            {
                "privacy_and_billing_controls": {
                    "configured_budget_limit_usd": 0.0,
                    "payment_method_verified_absent": False,
                }
            }
        ),
        encoding="utf-8",
    )
    fake_groq_secret = "gsk_TEST_FAKE_GROQ_SECRET_NEVER_EXPOSE_1234567890"
    store = LocalCredentialStore(tmp_path)
    inv = store.presence_inventory(
        probe_runtime=False,
        environ={"GROQ_API_KEY": fake_groq_secret},
        runtime_probes={"agy_cli_present": True, "agy_session_present": True, "ollama": {"cli_installed": False, "endpoint_reachable": False, "models": []}},
    )
    serialized = json.dumps(inv)
    assert fake_groq_secret not in serialized
    assert "gsk_" not in serialized
    assert inv["providers"]["groq"]["credential_present"] is True
    assert inv["providers"]["groq"]["eligible"] is False
    assert "HELD_BILLING_RESERVATION" in inv["providers"]["groq"]["block_reason"]
    assert inv["providers"]["antigravity"]["eligible"] is True
    assert inv["providers"]["gemini_api"]["eligible"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI test")
def test_dpapi_credential_vault_roundtrip_encrypted_at_rest(tmp_path: Path):
    store = LocalCredentialStore(tmp_path)
    secret = "AIzaSyTestFakeGeminiKeyForDpapiRoundtrip99"
    res = store.save_key("gemini_api", secret)
    assert res["stored"] is True
    assert res["present"] is True
    assert secret not in json.dumps(res)

    vault_raw = store.vault_path.read_text(encoding="utf-8")
    assert secret not in vault_raw
    assert store.get_key("gemini_api") == secret

    removed = store.remove_key("gemini_api")
    assert removed["removed"] is True
    assert store.get_key("gemini_api") is None


def test_gemini_free_adapter_uses_header_not_query_url_and_zero_spend_guard():
    seen = {}

    def mock_transport(url: str, headers: dict, body: bytes, timeout: float):
        seen["url"] = url
        seen["headers"] = headers
        return 200, {
            "modelVersion": "gemini-2.5-flash",
            "candidates": [{"content": {"parts": [{"text": "OK_SYNTHETIC"}]}}],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 5, "totalTokenCount": 17},
        }

    adapter = GeminiFreeAdapter(
        GeminiFreeAdapter.default_config(),
        transport=mock_transport,
        environ={"GEMINI_API_KEY": "AIzaFakeTestKeyForUnitCheck12345"},
    )
    resp = adapter.invoke(
        AdapterRequest(messages=[ChatMessage(role="user", content="Ping")], estimated_cost_usd=0.0)
    )
    assert resp.content == "OK_SYNTHETIC"
    assert resp.total_tokens == 17
    assert resp.cost_usd == 0.0
    assert "AIzaFake" not in seen["url"]
    assert seen["headers"].get("x-goog-api-key") == "AIzaFakeTestKeyForUnitCheck12345"

    with pytest.raises(SpendGuardViolationError):
        adapter.invoke(
            AdapterRequest(
                messages=[ChatMessage(role="user", content="Ping")],
                model="gemini-2.5-pro-paid",
                estimated_cost_usd=0.0,
            )
        )


def test_route_selection_privacy_quota_complexity_and_telemetry_deterministic(tmp_path: Path):
    # Case A: Simple deterministic local task wins with 0 LLM tokens
    d_det = CapabilityRouter.select_intelligence_route(
        "What is MILO doing?",
        workspace_root=tmp_path,
        has_local_deterministic_handler=True,
        credential_inventory=_make_inventory(agy=True, gemini=True),
    )
    assert d_det.task_category == TaskCategory.DETERMINISTIC_LOCAL
    assert d_det.selected_provider == "deterministic-python"
    assert d_det.estimated_cost_usd == 0.0

    # Case B: Confidential private task blocks training-eligible Gemini/OpenRouter and stays local/authorized
    d_priv = CapabilityRouter.select_intelligence_route(
        "Review my private source in core/security/ for secret handling issues",
        workspace_root=tmp_path,
        data_classification=DataClassification.CONFIDENTIAL_PRIVATE,
        credential_inventory=_make_inventory(agy=True, gemini=True, openrouter=True, ollama=True),
    )
    assert d_priv.selected_provider in ("ollama", "antigravity")
    cand_map = {c.provider_id: c for c in d_priv.candidates}
    assert cand_map["gemini_api"].eligible is False
    assert any("privacy_policy_blocked" in r for r in cand_map["gemini_api"].rejected_reasons)
    assert cand_map["openrouter"].eligible is False

    # Case C: Complex coding selects official Antigravity coding worker and rejects non-tool free APIs
    d_code = CapabilityRouter.select_intelligence_route(
        "Refactor multi-file coordinator architecture and add unit test verification",
        workspace_root=tmp_path,
        credential_inventory=_make_inventory(agy=True, gemini=True),
    )
    assert d_code.task_category == TaskCategory.COMPLEX_CODING
    assert d_code.selected_provider == "antigravity"
    assert d_code.selected_agent == "antigravity_coding_worker"
    assert d_code.selected_model in ("gemini-4-hydrogen-medium", "gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh")
    cand_code = {c.provider_id: c for c in d_code.candidates}
    assert cand_code["gemini_api"].eligible is False
    assert "missing_workspace_tool_support" in cand_code["gemini_api"].rejected_reasons

    # Case D: Injected Quota exhaustion & Telemetry cooldown
    ledger = UsageLedger(ledger_path=str(tmp_path / "data" / "ledger.jsonl"))
    econ_paused = TokenQuotaEconomy(ledger=ledger, initial_mode=EconomyMode.PAUSED_QUOTA)
    d_quota = CapabilityRouter.select_intelligence_route(
        "Suggest a plan for today",
        workspace_root=tmp_path,
        economy=econ_paused,
        credential_inventory=_make_inventory(agy=True, gemini=True, ollama=False),
    )
    assert d_quota.selected_provider is None
    assert d_quota.onboarding_required is True

    tel = ProviderQuotaTelemetry()
    for pid in ("gemini_api", "openrouter", "antigravity"):
        tel.register_provider(ProviderConfig(provider_id=pid, rolling_window=QuotaWindowConfig()))
    tel.trigger_cooldown("gemini_api", duration_seconds=300.0, reason="HTTP 429 rate limit")
    d_cd = CapabilityRouter.select_intelligence_route(
        "Explain event-driven architecture concisely",
        workspace_root=tmp_path,
        data_classification=DataClassification.PUBLIC_SYNTHETIC,
        telemetry=tel,
        credential_inventory=_make_inventory(agy=True, gemini=True, openrouter=True),
    )
    assert d_cd.selected_provider in ("openrouter", "antigravity")
    assert {c.provider_id: c for c in d_cd.candidates}["gemini_api"].eligible is False

    # Case E: No providers eligible produces exact onboarding blocker
    d_none = CapabilityRouter.select_intelligence_route(
        "Help me brainstorm",
        workspace_root=tmp_path,
        credential_inventory=_make_inventory(agy=False, gemini=False, openrouter=False, groq_eligible=False, ollama=False),
    )
    assert d_none.onboarding_required is True
    assert d_none.selected_agent == "onboarding_blocker"
    assert d_none.onboarding_action["recommended_providers"][0]["signup_url"].startswith("https://")


def test_chat_rejects_pasted_secrets_and_validates_typed_ai_tool_intents(tmp_path: Path):
    (tmp_path / "core" / "scratch_mod").mkdir(parents=True)
    (tmp_path / "core" / "scratch_mod" / "planner.py").write_text("class ScratchRoutePlanner:\n    pass\n", encoding="utf-8")
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config" / "secret.json").write_text('{"token":"x"}', encoding="utf-8")

    svc = ControlRoomService(workspace_root=tmp_path)

    # 1. Secret pasted in chat must be redacted before disk write and never sent to AI
    sec_secret = "AIzaSySecretKeyNeverSaveInChat1234567890"
    sec_res = svc.chat_service.handle_user_message(f"Here is my key {sec_secret}", allow_ai=True)
    assert sec_res["assistant_message"]["mode"] == "safety_refusal"
    assert sec_res["assistant_message"]["metadata"]["rejected_reason"] == "secret_in_chat"
    history_txt = svc.chat_service.history_path.read_text(encoding="utf-8")
    assert sec_secret not in history_txt
    assert "SECRET_REDACTED_BY_CHAT_GATE" in history_txt

    # 2. Safe typed allowlisted tool intent runs actual local scratch discovery handler
    svc.chat_service._ai_responder = lambda _p, _s: {
        "raw_reply": json.dumps(
            {
                "response_type": "tool_intent",
                "intent_name": "discover_files",
                "parameters": {"search_dir": "core/scratch_mod", "query": "ScratchRoutePlanner"},
            }
        ),
        "tokens_used": 42,
        "provider": "gemini_api",
        "model": "gemini-2.5-flash",
        "usage_source": "api_reported",
    }
    good = svc.chat_service.handle_user_message(
        "Please scan scratch module for ScratchRoutePlanner and tell me what exists",
        allow_ai=True,
    )["assistant_message"]
    assert good["mode"] == "ai_tool_intent:discover_files"
    assert good["tokens_used"] == 42
    assert good["metadata"]["task_outcome"] == "COMPLETED"
    assert good["metadata"]["match_count"] >= 1
    assert good["metadata"]["provider"] == "gemini_api"

    # 3. Disallowed or unsafe model-proposed tool intents are blocked fail-closed
    for bad_payload in (
        {"response_type": "tool_intent", "intent_name": "run_shell", "parameters": {"cmd": "whoami"}},
        {"response_type": "tool_intent", "intent_name": "discover_files", "parameters": {"search_dir": "config", "query": "token"}},
    ):
        svc.chat_service._ai_responder = lambda _p, _s, bp=bad_payload: {
            "raw_reply": json.dumps(bp),
            "tokens_used": 10,
            "provider": "gemini_api",
            "model": "gemini-2.5-flash",
        }
        blocked = svc.chat_service.handle_user_message("Do something unexpected please", allow_ai=True)["assistant_message"]
        assert blocked["mode"] == "safety_refusal"


def test_control_room_api_credentials_and_routing_endpoints(tmp_path: Path):
    (tmp_path / "config").mkdir(parents=True)
    app = create_app(workspace_root=tmp_path, session_token="unit-test-session-token-1234567890")
    client = TestClient(app, base_url="http://127.0.0.1:8766")
    hdrs = {"X-MILO-Token": "unit-test-session-token-1234567890"}

    # Unauthenticated request on loopback rejected with 401
    assert client.get("/api/credentials/status?probe_runtime=false").status_code == 401
    # Non-loopback host rejected with 403
    assert TestClient(app).get("/api/credentials/status?probe_runtime=false", headers=hdrs).status_code == 403

    st = client.get("/api/credentials/status?probe_runtime=false", headers=hdrs)
    assert st.status_code == 200
    assert "no-store" in st.headers.get("cache-control", "")
    data = st.json()
    assert "providers" in data and "groq" in data["providers"]
    assert data["providers"]["groq"]["eligible"] is False

    rt = client.post(
        "/api/routing/evaluate",
        headers=hdrs,
        json={"prompt": "What is MILO's current status?", "probe_runtime": False},
    )
    assert rt.status_code == 200
    assert "candidates" in rt.json()

    # Check end-to-end authenticated POST /api/chat with mocked ControlRoomService AI responder (unscripted paraphrase + local scratch)
    (tmp_path / "core" / "alpha_demo").mkdir(parents=True)
    (tmp_path / "core" / "alpha_demo" / "opt.py").write_text("class DemoOpt:\n    pass\n", encoding="utf-8")
    with patch.object(
        ControlRoomService,
        "_read_only_chat_ai_responder",
        return_value={
            "raw_reply": json.dumps(
                {
                    "response_type": "tool_intent",
                    "intent_name": "discover_files",
                    "parameters": {"search_dir": "core/alpha_demo", "query": "DemoOpt"},
                }
            ),
            "tokens_used": 25,
            "provider": "antigravity",
            "model": "gemini-4-hydrogen-medium",
            "usage_source": "cli_reported",
            "latency_ms": 120.0,
        },
    ):
        chat_res = client.post(
            "/api/chat",
            headers=hdrs,
            json={"text": "Could you look inside core/alpha_demo for DemoOpt?", "allow_ai": True},
        )
    assert chat_res.status_code == 200
    amsg = chat_res.json()["assistant_message"]
    assert amsg["mode"] == "ai_tool_intent:discover_files"
    assert amsg["metadata"]["match_count"] >= 1


def test_coordinator_standard_execution_records_task_aware_route(tmp_path: Path):
    (tmp_path / "config").mkdir(parents=True)
    coord = MiloCoordinator(workspace_root=str(tmp_path))
    with patch.object(
        AntigravityAdapter,
        "execute_prompt",
        return_value=AntigravityResult(
            status="SUCCESS",
            exit_code=0,
            duration_seconds=0.25,
            response="Verified summary.",
            usage={"input_tokens": 10, "output_tokens": 5},
            model="gemini-4-hydrogen-medium",
        ),
    ):
        rec = coord.execute_task(
            task_id="TASK-ROUTE-1",
            prompt="Refactor multi-file coordinator routing architecture cleanly",
            target_paths=["core/router/capability_router.py"],
        )
    assert rec.state.value == "COMPLETED"
    assert rec.metadata.get("route_decision", {}).get("task_category") == "COMPLEX_CODING"
