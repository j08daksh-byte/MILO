"""Step 2 empirical verification: AI routing, quota window recovery, multi-provider fallback, & NLU fixes."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from core.antigravity import AntigravityAdapter, AntigravityResult
from core.context.decisions import DecisionLogger
from core.context.memory_index import MemoryIndex
from core.control_room.chat_service import MiloChatService
from core.control_room.service import ControlRoomService
from core.council.economy import EconomyMode, QuotaExhaustedPauseError
from core.council.free_provider_adapters import ReviewQuotaState
from core.economy.account_pool import AccountPoolRotator
from core.intelligence.decomposer import Subtask
from core.intelligence.planner import CostAwarePlanner
from core.router.capability_router import CapabilityRouter
from core.security.local_credential_store import LocalCredentialStore
from core.self_dev.genuine_ai_executor import GenuineAIExecutor
from core.self_dev.goal_intake import GoalValidationError, resolve_allowed_goal


def _inv(
    *,
    agy: bool = False,
    codex: bool = False,
    groq: bool = False,
    gemini: bool = False,
    openrouter: bool = False,
    cerebras: bool = False,
    ollama_models: list[str] | None = None,
) -> dict:
    return {
        "inventory_timestamp": "2026-12-10T00:00:00Z",
        "cli_status": {"ollama_models": list(ollama_models or [])},
        "providers": {
            "antigravity": {
                "provider_id": "antigravity",
                "display_name": "Antigravity CLI",
                "default_model": "gemini-4-hydrogen-medium",
                "credential_present": agy,
                "eligible": agy,
                "active_verified": agy,
                "may_train_on_free_tier": False,
                "supports_workspace_tools": True,
                "block_reason": "" if agy else "Missing session",
            },
            "codex": {
                "provider_id": "codex",
                "display_name": "Codex CLI",
                "default_model": "gpt-6-luna",
                "credential_present": codex,
                "eligible": codex,
                "active_verified": codex,
                "may_train_on_free_tier": False,
                "supports_workspace_tools": True,
                "block_reason": "" if codex else "Missing codex",
            },
            "groq": {
                "provider_id": "groq",
                "display_name": "Groq API",
                "default_model": "openai/gpt-oss-120b",
                "credential_present": groq,
                "eligible": groq,
                "active_verified": False,
                "may_train_on_free_tier": False,
                "supports_workspace_tools": False,
                "block_reason": "" if groq else "Missing GROQ_API_KEY",
            },
            "gemini_api": {
                "provider_id": "gemini_api",
                "display_name": "Gemini API Free",
                "default_model": "gemini-2.5-flash",
                "env_var": "GEMINI_API_KEY",
                "signup_url": "https://aistudio.google.com/",
                "privacy_note": "Free tier",
                "credential_present": gemini,
                "eligible": gemini,
                "active_verified": False,
                "may_train_on_free_tier": True,
                "supports_workspace_tools": False,
                "block_reason": "" if gemini else "Missing GEMINI_API_KEY",
            },
            "openrouter": {
                "provider_id": "openrouter",
                "display_name": "OpenRouter Free",
                "default_model": "meta-llama/llama-3.3-70b-instruct:free",
                "env_var": "OPENROUTER_API_KEY",
                "signup_url": "https://openrouter.ai/",
                "privacy_note": "Free tier",
                "credential_present": openrouter,
                "eligible": openrouter,
                "active_verified": False,
                "may_train_on_free_tier": True,
                "supports_workspace_tools": False,
                "block_reason": "" if openrouter else "Missing OPENROUTER_API_KEY",
            },
            "cerebras": {
                "provider_id": "cerebras",
                "display_name": "Cerebras Free",
                "default_model": "llama-3.3-70b",
                "credential_present": cerebras,
                "eligible": cerebras,
                "active_verified": False,
                "may_train_on_free_tier": True,
                "supports_workspace_tools": False,
                "block_reason": "" if cerebras else "Missing CEREBRAS_API_KEY",
            },
            "ollama": {
                "provider_id": "ollama",
                "display_name": "Ollama",
                "default_model": (ollama_models or ["llama3.2:3b"])[0],
                "models_installed": list(ollama_models or []),
                "credential_present": bool(ollama_models),
                "eligible": bool(ollama_models),
                "active_verified": bool(ollama_models),
                "may_train_on_free_tier": False,
                "supports_workspace_tools": False,
                "block_reason": "" if ollama_models else "Offline",
            },
        },
        "missing_recommended_onboarding": [],
    }


def test_review_quota_state_window_expiration_and_fresh_hold(tmp_path: Path) -> None:
    q_path = tmp_path / "data" / "council" / "chat_antigravity_quota_state.json"
    q_path.parent.mkdir(parents=True, exist_ok=True)
    # 1. Simulate legacy stale quota file with provider_remaining_requests=0 older than 180s
    q_path.write_text(
        json.dumps(
            {
                "rpm_used": 24,
                "tpm_used": 6400,
                "rpd_used": 10,
                "tpd_used": 5000,
                "mission_requests_used": 25,
                "mission_tokens_used": 50000,
                "provider_remaining_requests": 0,
                "provider_remaining_tokens": None,
            }
        ),
        encoding="utf-8",
    )
    stale_time = time.time() - 300.0
    os.utime(q_path, (stale_time, stale_time))

    q_recovered = ReviewQuotaState(
        rpm_limit=24,
        tpm_limit=6400,
        max_mission_requests=500,
        max_mission_tokens=500000,
        reset_mission_daily=True,
        state_path=q_path,
    )
    assert q_recovered.provider_remaining_requests is None
    assert q_recovered.rpm_used == 0
    assert q_recovered.tpm_used == 0
    assert q_recovered.can_consume(500) is True

    # 2. Fresh 0-remaining header blocks immediately inside cooldown window
    assert q_recovered.reserve(400) is True
    q_recovered.reconcile(400, 400, headers={"x-ratelimit-remaining-requests": "0"})
    assert q_recovered.can_consume(400) is False


def test_cerebras_and_ollama_model_discovery(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True)
    store = LocalCredentialStore(tmp_path)
    inv = store.presence_inventory(
        probe_runtime=False,
        environ={"CEREBRAS_API_KEY": "csk_test_fake_key_0000"},
        runtime_probes={
            "agy_cli_present": False,
            "agy_session_present": False,
            "ollama": {"cli_installed": True, "endpoint_reachable": True, "models": ["qwen2.5:7b-instruct"]},
        },
    )
    assert inv["providers"]["cerebras"]["eligible"] is True
    assert inv["providers"]["ollama"]["models_installed"] == ["qwen2.5:7b-instruct"]

    dec = CapabilityRouter.select_intelligence_route(
        "Explain Python async generators",
        workspace_root=tmp_path,
        credential_inventory=inv,
    )
    assert dec.selected_provider == "ollama"
    assert dec.selected_model == "qwen2.5:7b-instruct"


def test_chat_ai_responder_rotates_account_and_falls_back_cleanly(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True)
    svc = ControlRoomService(workspace_root=tmp_path)
    pool = AccountPoolRotator(tmp_path)
    pool.register_account(provider="groq", email_or_label="primary@gmail.com", priority=1)
    pool.register_account(provider="groq", email_or_label="backup@gmail.com", priority=2)

    class _FakeResp:
        content = '{"response_type":"chat_reply","reply":"AGY_FALLBACK_OK"}'
        prompt_tokens = 25
        completion_tokens = 12
        total_tokens = 37
        latency_ms = 42.0

    class _Fake429GroqAdapter:
        def invoke(self, req):
            from core.council.free_provider_adapters import ProviderRequestError
            raise ProviderRequestError("Rate limit 429", provider_name="groq", status_code=429, retryable=True)

    with patch.object(
        LocalCredentialStore,
        "presence_inventory",
        return_value=_inv(agy=True, groq=True),
    ), patch.object(
        AntigravityAdapter,
        "execute_prompt",
        return_value=AntigravityResult(
            status="SUCCESS",
            exit_code=0,
            duration_seconds=0.2,
            response='{"response_type":"chat_reply","reply":"AGY_FALLBACK_OK"}',
            usage={"input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
            model="gemini-4-hydrogen-medium",
        ),
    ), patch.object(svc.free_registry, "get", return_value=_Fake429GroqAdapter()):
        res = svc._read_only_chat_ai_responder(
            "Explain Docker layer caching clearly",
            snapshot={"runner_health": {"state": "IDLE"}, "economy_mode": "SUBSCRIPTION_ALLOWED", "pending_proposals": []},
        )

    assert res["provider"] == "antigravity"
    assert "AGY_FALLBACK_OK" in res["reply"]
    pool_status = pool.get_status()
    acc_map = {a["email_or_label"]: a for a in pool_status["accounts"]}
    assert acc_map["primary@gmail.com"]["status"] == "COOLDOWN"
    assert acc_map["backup@gmail.com"]["status"] == "ACTIVE"

    class _FakeOkGeminiAdapter:
        def invoke(self, req):
            return _FakeResp()

    # Also verify non-secret public fallback succeeds when only gemini_api is configured & private providers fail
    with patch.object(
        LocalCredentialStore,
        "presence_inventory",
        return_value=_inv(agy=False, gemini=True),
    ), patch.object(svc.free_registry, "get", return_value=_FakeOkGeminiAdapter()):
        pub_res = svc._read_only_chat_ai_responder(
            "Compare SQLite and Postgres indexing",
            snapshot={"runner_health": {"state": "IDLE"}, "economy_mode": "SUBSCRIPTION_ALLOWED", "pending_proposals": []},
        )
    assert pub_res["provider"] == "gemini_api"
    assert "AGY_FALLBACK_OK" in pub_res["reply"]


def test_nlu_hijacks_devanagari_memory_decisions_planner_goal_and_ast(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True)
    ai_calls: list[str] = []

    def _fake_ai(prompt: str, snap: dict) -> dict:
        ai_calls.append(prompt)
        return {"reply": f"AI_ANSWERED:{prompt[:40]}", "tokens_used": 10, "provider": "groq", "model": "gpt-oss-120b"}

    chat = MiloChatService(
        workspace_root=tmp_path,
        state_provider=lambda: {
            "runner_health": {"state": "IDLE"},
            "economy_mode": "SUBSCRIPTION_ALLOWED",
            "control_state": {"paused": False, "stopped_by_founder": False},
            "milestone_counts": {},
            "pending_proposals": [],
            "pending_subtask_gates": [],
            "recent_activity": [],
            "unresolved_notifications": 0,
        },
        summary_provider=lambda _ms: {"milestone_id": None, "milestone_state": "NONE", "decision_required": "None"},
        goal_submitter=lambda text, key, ok: {"milestone": {"milestone_id": "MS-1", "subtasks": [], "state": "QUEUED"}},
        ai_responder=_fake_ai,
    )

    for q in (
        "Summarize the Indian budget PDF key points",
        "Compare MacBook M4 vs MacBook M3",
        "Explain REST API boundary error handling",
        "Give me 5 morning health habits",
        "Always check why 2FA matters?",
        "Remember that movie from 2020?",
    ):
        resp = chat.handle_user_message(q, allow_ai=True)
        assert resp["assistant_message"]["mode"] == "ai_read_only", f"Prompt hijacked by {resp['assistant_message']['mode']}: {q}"

    # Devanagari query in MemoryIndex
    mem_idx = MemoryIndex(db_path=str(tmp_path / "data" / "mem.db"))
    fts_q = mem_idx._build_fts_query("मेरा बजट प्लान")
    assert "बजट" in fts_q
    mem_idx.upsert_record("personal", "notes.md", "# प्लान\nमेरा बजट प्लान 50000 रुपये का है।\n")
    hits = mem_idx.search("मेरा बजट", namespace="personal", limit=5)
    assert len(hits) >= 1

    # DecisionLogger stopword hardening
    dl = DecisionLogger(decisions_dir=str(tmp_path / "data" / "decisions"))
    dl.lock_founder_rule(topic="Python backend architecture", rule_text="Use FastAPI and Pydantic strictly for API routes")
    assert dl.find_locked_rule("what is the status for milo today") is None
    matched = dl.find_locked_rule("Which FastAPI Pydantic routes pattern?")
    assert matched is not None

    # CostAwarePlanner retry_count >= 4 reachable fix
    planner = CostAwarePlanner(tmp_path)
    st = Subtask(subtask_id="ST-1", title="Complex refactor", description="Refactor module", capability="complex_architecture")
    d_retry2 = planner.evaluate_subtask_routing(st, retry_count=2)
    d_retry4 = planner.evaluate_subtask_routing(st, retry_count=4)
    assert d_retry2.selected_tier == "tier_2_advanced_reasoning"
    assert d_retry4.selected_tier == "tier_1_default"

    # GoalIntake word-boundary matching
    with pytest.raises(GoalValidationError):
        resolve_allowed_goal("Explain file permission settings and status clearly")

    # GenuineAIExecutor AST bypass removal
    ex = GenuineAIExecutor(workspace_root=tmp_path)
    eval_res = ex.evaluate_generated_artifacts(
        objective_id="OBJ-AST",
        spec={"target_files": ["core/foo.py"], "test_files": [], "frozen_test_files": []},
        generated_files={"core/foo.py": "# @@\ndef broken(:\n    pass\n"},
    )
    assert any("syntax_error" in issue for issue in eval_res["incomplete_issues"])
