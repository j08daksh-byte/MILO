"""
MILO M13 Control Room — Unified Backend Service Layer.

Adapts existing MILO subsystems (`MiloCoordinator`, `AutonomousDevSupervisor`,
`FounderApprovalGate`, `FounderAttentionQueue`, `TokenQuotaEconomy`, `UsageLedger`,
`MemoryIndex`, `IsolatedPatchPipeline`, `milo_control`, `run_milo_supervised_worker`)
for the Control Room web/desktop interface without adding a second orchestrator.
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..antigravity import AntigravityAdapter, sanitize_text
from ..council.economy import EconomyMode, QuotaExhaustedPauseError, TokenQuotaEconomy
from ..council.free_provider_adapters import (
    AdapterRequest,
    ChatMessage,
    FreeProviderRegistry,
    ProviderRequestError,
    ReviewQuotaState,
)
from ..council.models import CouncilTier, ModelUsageEntry
from ..council.router import ModelRouter
from ..council.telemetry import UsageLedger
from ..economy.provider_quota_telemetry import ProviderConfig as TelemetryProviderConfig
from ..economy.provider_quota_telemetry import ProviderQuotaTelemetry, QuotaWindowConfig
from ..economy.context_compactor import ContextCompactor
from ..economy.quota_recovery_controller import QuotaRecoveryController
from ..paths import ACTIVE_WORKSPACE_ROOT, PRODUCTION_ROOT, assert_dev_path_contained, is_production_root
from ..router.capability_router import CapabilityRouter, DataClassification
from ..security.local_credential_store import LocalCredentialStore
from ..task_store import TaskStore

logger = logging.getLogger("milo.control_room.service")
from ..self_dev.attention import FounderAttentionQueue, ResolutionState
from ..self_dev.gate import FounderApprovalGate, GateApprovalError, cross_process_file_lock
from ..self_dev.goal_intake import (
    ALLOWED_DEV_GOAL_TEMPLATES,
    GoalValidationError,
    format_founder_summary,
)
from ..self_dev.isolation import OSIsolationManager
from ..self_dev.models import ProposalStatus
from ..self_dev.patch_pipeline import IsolatedPatchPipeline, PatchPipelineError
from ..self_dev.supervisor import AutonomousDevSupervisor, MilestoneSpec, MilestoneState, compute_milestone_timing
from .chat_service import MiloChatService
from .preferences import NotificationPreferencesStore


def _is_historical_demo_record(identifier: str) -> bool:
    """Return True if a proposal_id or milestone_id is an archived demo or legacy pilot record."""
    uid = str(identifier or "").upper()
    return ("DEMO" in uid) or ("PILOT" in uid)


SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,95}$")
_SECRET_FILENAME_RE = re.compile(
    r"(?i)(\.env|token|secret|password|credential|private|api[_-]?key|\.key$|\.pem$|\.pfx$|^profile\.json$)"
)
_INLINE_SECRET_RE = re.compile(r"(?i)(bearer\s+[a-z0-9._-]+|sk-[a-z0-9]{10,}|token[\"':=\s]+[a-z0-9._-]{12,})")
_TOOL_INTENT_HINT_RE = re.compile(
    r"(?i)\b(discover|find|search|scan|inspect|briefing|report|organize|copy|move|pipeline|approve|approval|milestone|queue|file|files|folder|dir|directory|outreach|prospect|client|clients|email|gmail|agent|screenshot|browser|chrome|edge|open|telemetry|laptop)\b"
)


def _sanitize_public_text(text: Any, limit: int = 600) -> str:
    raw = sanitize_text(str(text or ""))
    masked = _INLINE_SECRET_RE.sub("[REDACTED_SECRET]", raw)
    if len(masked) > limit:
        return masked[: limit - 3] + "..."
    return masked


def _classify_mission_group(ms: Dict[str, Any]) -> str:
    state = str(ms.get("state") or "").upper()
    if state == MilestoneState.AWAITING_APPROVAL.value:
        return "awaiting_approval"
    if state in (MilestoneState.FAILED.value, MilestoneState.BLOCKED.value):
        return "failed_blocked"
    if state == MilestoneState.COMPLETED.value:
        return "completed"
    if state == MilestoneState.WAITING_FOR_WORKER.value:
        return "waiting_for_worker"
    if state == MilestoneState.RUNNING.value:
        subtasks = ms.get("subtasks") or []
        for s in subtasks:
            if str(s.get("state") or "").upper() == MilestoneState.RUNNING.value:
                sid = str(s.get("subtask_id") or "").upper()
                title = str(s.get("title") or "").upper()
                if "VERIFY" in sid or "VERIFY" in title or "PREVIEW" in sid or "PREVIEW" in title:
                    return "verification"
        return "running"
    if state == MilestoneState.QUEUED.value:
        return "queued"
    return "queued"


try:
    import ctypes
except ImportError:
    ctypes = None
import xml.etree.ElementTree as ET


def _is_pid_alive(pid: int) -> bool:
    if ctypes is None or sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return exit_code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def _query_scheduled_task_status(
    task_name: str = "MILO-Dev-M2_6-Background-Supervisor",
    ws: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Read Windows Task Scheduler info purely via direct filesystem / XML inspection.
    Spawns ZERO processes and invokes NO shell/PowerShell, preventing disruptive terminal popups.
    """
    if sys.platform != "win32":
        return {"supported": False, "task_name": task_name, "state": "UNSUPPORTED_OS"}

    target_ws = ws or Path(ACTIVE_WORKSPACE_ROOT).resolve()
    task_file = Path(r"C:\Windows\System32\Tasks") / task_name
    if not task_file.exists():
        return {
            "supported": True,
            "task_name": task_name,
            "exists": False,
            "state": "NOT_INSTALLED",
        }

    enabled = True
    try:
        raw = task_file.read_text(encoding="utf-16", errors="replace")
        root = ET.fromstring(raw)
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        el = root.find(".//t:Settings/t:Enabled", ns)
        if el is not None and el.text:
            enabled = el.text.strip().lower() == "true"
    except Exception:
        pass

    # Read runner_health.json to detect actual live running state
    health_file = target_ws / "data" / "worker_jobs" / "runner_health.json"
    health: Dict[str, Any] = {}
    is_running = False
    if health_file.exists():
        try:
            health = json.loads(health_file.read_text(encoding="utf-8"))
            pid = health.get("pid")
            if pid and _is_pid_alive(int(pid)):
                is_running = True
        except Exception:
            pass

    state = "Running" if is_running else ("Ready" if enabled else "Disabled")
    return {
        "supported": True,
        "task_name": task_name,
        "exists": True,
        "enabled": enabled,
        "state": state,
        "last_run": health.get("started_at"),
        "last_result": 0 if is_running else None,
    }


class ControlRoomService:
    """Unified thread-safe read/action facade over MILO's real dev subsystems."""

    def __init__(self, workspace_root: str | Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(
                f"Refusing to run MILO Control Room against READ-ONLY production '{self.ws}'."
            )
        self.data_dir = assert_dev_path_contained(self.ws / "data" / "control_room", self.ws)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.previews_dir = assert_dev_path_contained(self.data_dir / "previews", self.ws)
        self.previews_dir.mkdir(parents=True, exist_ok=True)
        self.prefs = NotificationPreferencesStore(self.ws)
        self._lock = threading.RLock()
        self._active_site_previews: Dict[str, Any] = {}
        self._sched_cache: Optional[Dict[str, Any]] = None
        self._sched_cached_at: float = 0.0
        self._host_caps: Optional[Dict[str, Any]] = None
        self._chat: Optional[MiloChatService] = None
        self.credential_store = LocalCredentialStore(self.ws)
        self.provider_telemetry = ProviderQuotaTelemetry()
        for pid in ("antigravity", "codex", "gemini_api", "openrouter", "cerebras", "ollama", "groq"):
            self.provider_telemetry.register_provider(
                TelemetryProviderConfig(
                    provider_id=pid,
                    rolling_window=QuotaWindowConfig(window_seconds=18000.0),
                    default_cooldown_seconds=60.0,
                    max_cooldown_seconds=1800.0,
                )
            )
        self.free_registry = FreeProviderRegistry.create_default_registry(
            credential_lookup=self.credential_store.get_key
        )

    @property
    def workspace_root(self) -> Path:
        return self.ws

    @property
    def chat_service(self) -> MiloChatService:
        with self._lock:
            if self._chat is None:
                self._chat = MiloChatService(
                    workspace_root=self.ws,
                    state_provider=self._chat_state_snapshot,
                    summary_provider=lambda ms_id: format_founder_summary(self.ws, milestone_id=ms_id),
                    goal_submitter=lambda text, key, confirmed: self.submit_goal(
                        goal_text=text,
                        template=key if key in ("autonomous_dev_loop", "site_generation") else "dev_goal",
                        goal_key=key if key not in ("autonomous_dev_loop", "site_generation") else None,
                        title=text,
                        approved=confirmed,
                    ),
                    ai_responder=self._read_only_chat_ai_responder,
                )
            return self._chat

    def _get_scheduler_status(self, force_refresh: bool = False) -> Dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            if force_refresh or self._sched_cache is None or (now - self._sched_cached_at) > 15.0:
                self._sched_cache = _query_scheduled_task_status(ws=self.ws)
                self._sched_cached_at = now
            return dict(self._sched_cache)

    def _filter_actionable_approvals(self, approvals: Dict[str, Any]) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Partition raw approvals into actionable vs historical/merged proposals and subtask gates."""
        proposals_all = approvals.get("proposals", [])
        actionable_props = [p for p in proposals_all if not _is_historical_demo_record(p.get("proposal_id"))]
        demo_props = [p for p in proposals_all if _is_historical_demo_record(p.get("proposal_id"))]

        gate_mgr = FounderApprovalGate(workspace_root=str(self.ws))
        all_props_dict = {p.proposal_id: p for p in gate_mgr.list_proposals(status=None)}
        gates_all = approvals.get("subtask_gates", [])
        actionable_gates = []
        for g in gates_all:
            if str(g.get("state") or "") != MilestoneState.AWAITING_APPROVAL.value:
                continue
            if _is_historical_demo_record(g.get("milestone_id")):
                continue
            m_prop = re.search(r"\b(PROP-[A-Za-z0-9_-]+)\b", str(g.get("title") or ""))
            if m_prop and m_prop.group(1) in all_props_dict:
                p_ref = all_props_dict[m_prop.group(1)]
                if p_ref.status == ProposalStatus.MERGED or p_ref.founder_approved:
                    continue
            actionable_gates.append(g)
        demo_gates = [g for g in gates_all if g not in actionable_gates]
        return actionable_props, demo_props, actionable_gates, demo_gates

    def _chat_state_snapshot(self) -> Dict[str, Any]:
        from scripts.milo_control import collect_approvals, collect_status

        status = collect_status(self.ws)
        approvals = collect_approvals(self.ws, include_all=False)
        actionable_props, _, actionable_gates, _ = self._filter_actionable_approvals(approvals)
        ledger = UsageLedger(ledger_path=str(self.ws / "data" / "council_usage_ledger.jsonl"))
        entries = [e.to_dict() for e in reversed(ledger.list_entries()[-8:])]
        return {
            **status,
            "pending_proposals": actionable_props,
            "pending_subtask_gates": actionable_gates,
            "recent_activity": entries,
        }

    def _get_chat_quota_state(self, provider: str) -> ReviewQuotaState:
        """Return durable per-provider quota reservation tracker reusing ReviewQuotaState."""
        if provider == "groq":
            q_path = assert_dev_path_contained(
                self.ws / "data" / "council" / "groq_quota_state.json",
                self.ws,
            )
            return ReviewQuotaState(
                rpm_limit=24,
                tpm_limit=6400,
                rpd_limit=800,
                tpd_limit=160000,
                max_mission_requests=500,
                max_mission_tokens=160000,
                reset_mission_daily=True,
                state_path=q_path,
            )
        q_path = assert_dev_path_contained(
            self.ws / "data" / "council" / f"chat_{provider}_quota_state.json",
            self.ws,
        )
        return ReviewQuotaState(
            rpm_limit=30,
            tpm_limit=200000,
            rpd_limit=1000,
            tpd_limit=500000,
            max_mission_requests=500,
            max_mission_tokens=500000,
            reset_mission_daily=True,
            state_path=q_path,
        )

    @classmethod
    def build_compact_chat_prompt(
        cls,
        *,
        prompt: str,
        snapshot: Dict[str, Any],
        provider: str,
        model_id: str,
        classification_value: str,
        include_tool_schema: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Build privacy-bounded, ContextCompactor-reduced prompt payload with input metrics."""
        compactor = ContextCompactor()
        safe_prompt = _sanitize_public_text(prompt, limit=1600)
        is_public = (provider in ("gemini_api", "openrouter", "cerebras")) or (
            str(classification_value or "").upper() == "PUBLIC_SYNTHETIC"
        )

        # Legacy uncompacted template baseline (retained solely for measurable comparison)
        legacy_sys = (
            "You are MILO running in stateless PUBLIC_SYNTHETIC read-only mode. "
            "Respond concisely with JSON: {\"response_type\":\"chat_reply\",\"reply\":\"<answer>\"}."
            if is_public
            else (
                "You are MILO running in strict READ-ONLY Control Room advisory & typed-intent mode. "
                "Never propose shell commands, bypassing approvals, credentials/secrets, or touching E:\\MILO production.\n"
                "If the user is asking a normal question or planning request, respond with JSON:\n"
                '{"response_type":"chat_reply","reply":"<concise helpful answer>"}\n'
                "If the user wants to run a safe local workspace discovery, briefing, pipeline, or file-organize preview, respond ONLY with JSON matching one allowlisted intent:\n"
                '{"response_type":"tool_intent","intent_name":"discover_files|write_briefing|operator_pipeline|organize_files|mission_briefing|status_snapshot|pending_approvals","parameters":{...},"explanation":"<1 sentence>"}\n'
                "Allowed parameters: discover_files{search_dir,query}, write_briefing{inspect_dir,output_path}, "
                "operator_pipeline{search_dir,query,output_path}, organize_files{src_dir,dst_dir}, mission_briefing{force}, status_snapshot{}, pending_approvals{}.\n"
                "Allowed read dirs: core, tests, scripts, docs, data/briefings, data/site_builds. Allowed write dirs: data/... (never core/, config/, or E:\\MILO)."
            )
        )
        legacy_ctx = (
            f"Context: explicit PUBLIC_SYNTHETIC query only.\n\nPrompt: {safe_prompt}"
            if is_public
            else (
                f"Runtime snapshot: runner_state={(snapshot.get('runner_health') or {}).get('state')}, "
                f"economy_mode={snapshot.get('economy_mode')}, "
                f"pending_proposals={len(snapshot.get('pending_proposals') or [])}, "
                f"route={provider}:{model_id} ({classification_value}).\n\n"
                f"Founder prompt: {safe_prompt}"
            )
        )
        legacy_serialized = f"{legacy_sys}\n\n{legacy_ctx}"

        if is_public:
            sys_part = (
                "You are MILO, Daksh's helpful AI companion (PUBLIC_SYNTHETIC). Reply naturally and clearly in English, Hindi, or Hinglish matching the user."
            )
            ctx_part = f"Q: {compactor.compact_prompt(safe_prompt, max_chars=1200)}"
            tool_attached = False
        else:
            tool_attached = (
                bool(_TOOL_INTENT_HINT_RE.search(safe_prompt))
                if include_tool_schema is None
                else bool(include_tool_schema)
            )
            if tool_attached:
                sys_part = (
                    "MILO, Daksh's executive laptop & business companion. Act directly via MILO tools — never tell Daksh to manually collect contacts or use Zapier/Mailshake. "
                    "Plain prose/Markdown OR JSON tool_intent: "
                    "discover_files{search_dir,query} | write_briefing{inspect_dir,output_path} | operator_pipeline{search_dir,query,output_path} | "
                    "organize_files{src_dir,dst_dir} | mission_briefing{force} | status_snapshot{} | pending_approvals{} | "
                    "outreach_discover{niche,region,limit} | search_web{query} | create_agent{name,role} | open_browser_url{url} | take_screenshot{} | laptop_telemetry{}. "
                    'Format: {"response_type":"tool_intent","intent_name":"...","parameters":{},"explanation":"..."}. No shell/E:\\MILO/secrets.'
                )
            else:
                sys_part = (
                    "MILO, Daksh's executive AI partner. Lead with the clearest direct answer, scannable Markdown, and exact next step (never JSON). "
                    "Understand typos/Hinglish/context; ground tasks in PersonalRecords/Recent; use MILO's tools/agents over DIY advice. No shell/E:\\MILO/secrets."
                )
            bounded_hist = _sanitize_public_text(snapshot.get("bounded_history") or "", limit=650)
            hist_line = f"\nRecent:\n{compactor.compact_prompt(bounded_hist, max_chars=600)}" if bounded_hist else ""
            personal_line = _sanitize_public_text(snapshot.get("personal_records_summary") or "", limit=420)
            p_block = f"\nPersonalRecords: {personal_line}" if personal_line else ""
            compact_q = compactor.compact_prompt(safe_prompt, max_chars=1200)
            state_line = (
                f"State: {(snapshot.get('runner_health') or {}).get('state')}/{snapshot.get('economy_mode')}, "
                f"route={provider}:{model_id}"
            )
            ctx_part = f"{state_line}{p_block}{hist_line}\nQ: {compact_q}"

        serialized_prompt = compactor.compact_prompt(f"{sys_part}\n{ctx_part}", max_chars=2400)
        serialized_bytes = len(serialized_prompt.encode("utf-8"))
        legacy_bytes = len(legacy_serialized.encode("utf-8"))
        est_after = compactor.estimate_tokens(serialized_prompt)
        est_before = compactor.estimate_tokens(legacy_serialized)

        return {
            "system_part": sys_part,
            "user_part": ctx_part,
            "serialized_prompt": serialized_prompt,
            "serialized_bytes": serialized_bytes,
            "estimated_input_tokens": est_after,
            "legacy_serialized_bytes": legacy_bytes,
            "legacy_estimated_input_tokens": est_before,
            "bytes_saved": max(0, legacy_bytes - serialized_bytes),
            "tool_schema_attached": tool_attached,
            "is_public_synthetic": is_public,
            "usage_accounting_note": (
                "estimated_input_tokens measures MILO's serialized prompt payload only; "
                "CLI harness total (e.g. agy/codex wrapper instructions) is billed separately."
            ),
        }

    def _read_only_chat_ai_responder(
        self,
        prompt: str,
        snapshot: Dict[str, Any],
        *,
        confirm_goal_submit: bool = False,
    ) -> Dict[str, Any]:
        """Task-aware read-only AI responder with pre-dispatch durable reservation and privacy isolation."""
        ledger_path = assert_dev_path_contained(self.ws / "data" / "council_usage_ledger.jsonl", self.ws)
        ledger = UsageLedger(ledger_path=str(ledger_path))
        econ = TokenQuotaEconomy(ledger=ledger)

        from ..economy.account_pool import AccountPoolRotator
        from ..security.local_credential_store import detect_secret_in_text

        req_mode = str(snapshot.get("reasoning_mode") or "auto").strip().lower()
        deep_mode = req_mode == "deep" or (
            req_mode == "auto"
            and len(str(prompt or "").split()) > 14
            and bool(re.search(r"\b(compare|strategy|analyze|debug|design|architecture|plan|explain\s+why|tradeoff)\b", str(prompt or ""), re.IGNORECASE))
        )
        use_speed_priority = False if deep_mode else True

        decision = CapabilityRouter.select_intelligence_route(
            prompt=prompt,
            workspace_root=self.ws,
            speed_priority=use_speed_priority,
            economy=econ,
            telemetry=self.provider_telemetry,
            probe_runtime=True,
        )

        clean_for_public_fallback = (
            not detect_secret_in_text(prompt)
            and not CapabilityRouter._PRIVATE_PATH_RE.search(prompt)
            and "[PRIVATE]" not in str(prompt or "").upper()
        )
        eligible_candidates = [c for c in decision.candidates if c.eligible]
        active_decision = decision

        if not eligible_candidates and clean_for_public_fallback:
            pub_decision = CapabilityRouter.select_intelligence_route(
                prompt=prompt,
                workspace_root=self.ws,
                speed_priority=True,
                economy=econ,
                telemetry=self.provider_telemetry,
                data_classification=DataClassification.PUBLIC_SYNTHETIC,
                allow_training_provider_for_internal=True,
                probe_runtime=True,
            )
            pub_eligible = [c for c in pub_decision.candidates if c.eligible]
            if pub_eligible:
                eligible_candidates = pub_eligible
                active_decision = pub_decision

        if active_decision.onboarding_required or not eligible_candidates:
            rec_list = (active_decision.onboarding_action or {}).get("recommended_providers") or []
            rec_lines = [
                f"- **{r['display_name']}** (`{r['env_var']}`): {r['signup_url']} — {r['privacy_note']}"
                for r in rec_list
            ]
            msg = (
                "No eligible zero-cost AI provider is currently available for this request.\n\n"
                "**Minimal Secure Local Onboarding:**\n"
                + ("\n".join(rec_lines) if rec_lines else "- Configure an eligible provider key locally.")
                + "\n\nAdd keys ONLY in **System -> Credentials & Model Intelligence** or `POST /api/credentials/onboard` (never paste keys in chat or GitHub). Deterministic local capabilities remain active at `$0.00`."
            )
            return {
                "reply": msg,
                "tokens_used": 0,
                "usage_source": "zero_model",
                "provider": None,
                "model": None,
                "metadata": {
                    "route_decision": active_decision.to_dict(),
                    "onboarding_required": True,
                },
            }

        rotator = AccountPoolRotator(self.ws)
        tried_providers: List[str] = []
        last_quota_err: Optional[QuotaExhaustedPauseError] = None
        last_err_msg: Optional[str] = None

        def _try_candidate(cand: Any, route_dec: Any) -> Dict[str, Any]:
            provider = cand.provider_id
            model_id = cand.model_id
            effort = cand.effort
            prompt_pkg = self.build_compact_chat_prompt(
                prompt=prompt,
                snapshot=snapshot,
                provider=provider,
                model_id=model_id,
                classification_value=route_dec.data_classification.value,
            )
            serialized_prompt = prompt_pkg["serialized_prompt"]
            system_part = prompt_pkg["system_part"]
            user_part = prompt_pkg["user_part"]
            prompt_metrics = {
                k: v
                for k, v in prompt_pkg.items()
                if k not in ("serialized_prompt", "system_part", "user_part")
            }

            estimated_tokens = max(250, min(3000, int(prompt_pkg["estimated_input_tokens"]) + 450))
            qstate = self._get_chat_quota_state(provider)
            if not qstate.reserve(estimated_tokens):
                self.provider_telemetry.trigger_cooldown(
                    provider,
                    duration_seconds=60.0,
                    reason="Durable reservation cap or uncertain-usage hold active",
                )
                raise QuotaExhaustedPauseError(
                    f"Blocked dispatch for '{provider}': quota limit reached or prior uncertain-usage hold active."
                )

            sel_acc = rotator.select_best_account(provider)
            active_acc_label = (sel_acc.get("account") or {}).get("email_or_label") if sel_acc.get("status") == "ACCOUNT_SELECTED" else None
            rotation_info: Optional[Dict[str, Any]] = None

            task_id = f"CHAT-AI-{uuid.uuid4().hex[:8].upper()}"
            t0 = time.monotonic()

            in_tok = 0
            out_tok = 0
            total_tok = 0
            usage_src = "unknown"
            raw_reply = ""
            err_msg: Optional[str] = None
            success = False
            is_rate_limit = False
            resp_headers: Optional[Dict[str, str]] = None

            try:
                if provider == "antigravity":
                    adapter = AntigravityAdapter(default_workspace=str(self.ws))
                    res = adapter.execute_prompt(
                        prompt=serialized_prompt,
                        model=model_id,
                        effort=effort if effort not in ("none", "local") else None,
                        execution_policy="DOCUMENTATION_ONLY",
                        timeout=45.0,
                        disable_slash_commands=True,
                    )
                    latency_ms = round(float(res.duration_seconds or (time.monotonic() - t0)) * 1000.0, 2)
                    usage = res.usage or {}
                    in_tok = int(usage.get("input_tokens") or 0)
                    out_tok = int(usage.get("output_tokens") or 0)
                    think_tok = int(usage.get("thinking_tokens") or 0)
                    total_tok = int(usage.get("total_tokens") or (in_tok + out_tok + think_tok))
                    if total_tok > 0 or in_tok > 0 or out_tok > 0:
                        usage_src = "cli_reported"
                    if res.status == "SUCCESS" and (res.response or "").strip():
                        success = True
                        raw_reply = str(res.response)
                    else:
                        is_rate_limit = bool(res.is_quota_error)
                        err_msg = res.error or res.raw_stderr or "Antigravity worker did not succeed."
                elif provider == "codex":
                    import tempfile
                    from ..coordinator import MiloCoordinator
                    from ..self_dev.worker_shim import _parse_codex_jsonl_output

                    coord = MiloCoordinator(workspace_root=str(self.ws))
                    fd, last_msg_tmp = tempfile.mkstemp(dir=str(self.data_dir), prefix=".codex_chat_", suffix=".txt")
                    os.close(fd)
                    try:
                        cmd, _ = coord.build_codex_worker_command(
                            prompt=serialized_prompt,
                            workspace=self.ws,
                            output_last_message_path=last_msg_tmp,
                            execution_policy="READ_ONLY",
                            model=model_id,
                            effort=effort if effort in ("low", "medium", "high") else None,
                        )
                        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                        proc = subprocess.run(
                            cmd,
                            cwd=str(self.ws),
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=60.0,
                            creationflags=cflags,
                        )
                        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                        msg_text, usage, parsed_err = _parse_codex_jsonl_output(proc.stdout or "", Path(last_msg_tmp))
                        in_tok = int(usage.get("input_tokens") or 0)
                        out_tok = int(usage.get("output_tokens") or 0)
                        total_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
                        if usage.get("usage_source") == "cli_reported" and total_tok > 0:
                            usage_src = "cli_reported"
                        comb_err = f"{proc.stderr or ''} {proc.stdout or ''} {parsed_err or ''}"
                        is_rate_limit = bool(proc.returncode != 0 and re.search(r"\b(429|quota|usage\s*limit|rate\s*limit)\b", comb_err, re.IGNORECASE))
                        if proc.returncode == 0 and parsed_err is None and msg_text.strip():
                            success = True
                            raw_reply = msg_text
                        else:
                            err_msg = parsed_err or (proc.stderr or "").strip() or f"Codex exited {proc.returncode}"
                    finally:
                        AntigravityAdapter._unlink_quietly(last_msg_tmp)
                else:
                    adapter_obj = self.free_registry.get(provider)
                    adapter_meta: Dict[str, Any] = {}
                    if provider == "groq" and prompt_pkg.get("tool_schema_attached"):
                        adapter_meta["response_format"] = {"type": "json_object"}
                    elif provider == "groq" and "gpt-oss" in model_id.lower():
                        # Balance clarity vs thinking budget according to reasoning_mode
                        adapter_meta["reasoning_effort"] = "medium" if deep_mode else "low"
                    req = AdapterRequest(
                        messages=[
                            ChatMessage(role="system", content=system_part),
                            ChatMessage(role="user", content=user_part),
                        ],
                        model=model_id,
                        temperature=0.35,
                        max_tokens=3072 if deep_mode else 2048,
                        estimated_cost_usd=0.0,
                        metadata=adapter_meta,
                    )
                    resp = adapter_obj.invoke(req)
                    latency_ms = round(float(resp.latency_ms or (time.monotonic() - t0) * 1000.0), 2)
                    in_tok = int(resp.prompt_tokens or 0)
                    out_tok = int(resp.completion_tokens or 0)
                    total_tok = int(resp.total_tokens or (in_tok + out_tok))
                    if total_tok > 0 or in_tok > 0 or out_tok > 0:
                        usage_src = "api_reported"
                    raw_reply = str(resp.content)
                    success = bool(raw_reply.strip())
                    if not success:
                        err_msg = f"Empty response from provider '{provider}'."
            except ProviderRequestError as pre:
                latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                err_msg = str(pre)
                is_rate_limit = pre.status_code == 429
            except Exception as exc:
                latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                err_msg = str(exc)

            # Reconcile measured tokens cleanly; hold unknown usage on executed reply, release unused reserve on clean failure
            usage_known = (usage_src in ("cli_reported", "api_reported")) and (total_tok > 0)
            unknown_usage_hold = bool(success and not usage_known)
            telemetry_tokens = total_tok if usage_known else (estimated_tokens if success else 0)
            if usage_known:
                qstate.reconcile(estimated_tokens, total_tok, headers=resp_headers)
            elif success:
                qstate.reconcile(
                    estimated_tokens,
                    estimated_tokens,
                    headers={"x-ratelimit-remaining-requests": "0"},
                )
            elif is_rate_limit:
                qstate.reconcile(
                    estimated_tokens,
                    0,
                    headers={"x-ratelimit-remaining-requests": "0"},
                )
            else:
                qstate.reconcile(estimated_tokens, 0)

            if is_rate_limit and active_acc_label:
                try:
                    rotation_info = rotator.mark_exhausted_and_rotate(
                        provider=provider,
                        email_or_label=active_acc_label,
                        cooldown_seconds=300.0,
                        reason=err_msg or "429 RESOURCE_EXHAUSTED",
                        beep_if_all_exhausted=False,
                    )
                except Exception:
                    rotation_info = None

            try:
                if telemetry_tokens > 0 or success:
                    self.provider_telemetry.record_usage(provider, requests=1, tokens=max(1, telemetry_tokens))
                self.provider_telemetry.record_outcome(
                    provider,
                    success=success,
                    latency_ms=max(1.0, latency_ms),
                    error_type=(
                        "rate_limit"
                        if is_rate_limit
                        else ("provider_error" if not success else None)
                    ),
                )
                if is_rate_limit:
                    self.provider_telemetry.trigger_cooldown(
                        provider,
                        duration_seconds=180.0,
                        reason="HTTP 429 rate-limit cooldown",
                    )
                elif not success:
                    self.provider_telemetry.trigger_cooldown(
                        provider,
                        duration_seconds=45.0,
                        reason="Transient provider failure cooldown",
                    )
            except Exception:
                pass

            try:
                tier_val = (
                    ModelRouter.VERIFIED_MODELS.get(model_id, {}).get("tier", CouncilTier.TIER_1_DEFAULT).value
                    if provider == "antigravity"
                    else CouncilTier.TIER_1_DEFAULT.value
                )
                ledger.record_usage(
                    ModelUsageEntry(
                        timestamp=datetime.now(timezone.utc).isoformat(),
                        model_id=f"{provider}:{model_id}",
                        tier=tier_val,
                        task_id=task_id,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        thinking_tokens=0,
                        cache_read_tokens=0,
                        total_tokens=telemetry_tokens if telemetry_tokens > 0 else estimated_tokens,
                        duration_seconds=round(latency_ms / 1000.0, 3),
                        success=success,
                        error=_sanitize_public_text(err_msg, limit=240) if err_msg else None,
                        invocation_id=task_id,
                        usage_source=usage_src,
                    )
                )
            except Exception:
                pass

            if not success:
                if is_rate_limit:
                    raise QuotaExhaustedPauseError(err_msg or f"Rate limit reached on '{provider}'.")
                raise RuntimeError(err_msg or f"Provider '{provider}' invocation failed.")

            return {
                "reply": _sanitize_public_text(raw_reply, limit=3600),
                "raw_reply": raw_reply,
                "tokens_used": telemetry_tokens,
                "usage_source": usage_src,
                "unknown_usage_hold": unknown_usage_hold,
                "reserved_tokens": estimated_tokens,
                "provider": provider,
                "model": model_id,
                "latency_ms": latency_ms,
                "route_decision": route_dec.to_dict(),
                "metadata": {
                    "provider": provider,
                    "model": model_id,
                    "usage_source": usage_src,
                    "unknown_usage_hold": unknown_usage_hold,
                    "reserved_tokens": estimated_tokens,
                    "latency_ms": latency_ms,
                    "prompt_metrics": prompt_metrics,
                    "route_decision": route_dec.to_dict(),
                    "account_label": active_acc_label,
                    "account_rotation": rotation_info,
                    "fallback_attempted": tried_providers,
                },
            }

        # Sort eligible candidates by score descending, trying up to 3 $0.00 free providers
        ordered = sorted(eligible_candidates, key=lambda c: c.score, reverse=True)
        for cand in ordered[:3]:
            tried_providers.append(cand.provider_id)
            try:
                return _try_candidate(cand, active_decision)
            except QuotaExhaustedPauseError as qexc:
                last_quota_err = qexc
                last_err_msg = str(qexc)
            except Exception as exc:
                last_err_msg = str(exc)

        # If all private/ZDR candidates failed and prompt contains zero secrets/private paths, retry eligible public free-tier routes
        if clean_for_public_fallback and active_decision.data_classification != DataClassification.PUBLIC_SYNTHETIC:
            pub_decision = CapabilityRouter.select_intelligence_route(
                prompt=prompt,
                workspace_root=self.ws,
                speed_priority=True,
                economy=econ,
                telemetry=self.provider_telemetry,
                data_classification=DataClassification.PUBLIC_SYNTHETIC,
                allow_training_provider_for_internal=True,
                probe_runtime=True,
            )
            pub_only = [
                c for c in sorted(pub_decision.candidates, key=lambda x: x.score, reverse=True)
                if c.eligible and c.provider_id not in tried_providers
            ]
            for cand in pub_only[:2]:
                tried_providers.append(cand.provider_id)
                try:
                    return _try_candidate(cand, pub_decision)
                except QuotaExhaustedPauseError as qexc:
                    last_quota_err = qexc
                    last_err_msg = str(qexc)
                except Exception as exc:
                    last_err_msg = str(exc)

        if last_quota_err is not None:
            raise last_quota_err
        raise RuntimeError(last_err_msg or "All eligible AI providers failed.")

    def _get_cached_cred_status(self, ttl_seconds: float = 30.0) -> Dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            cached = getattr(self, "_cred_status_cache", None)
            if cached and (now - cached[0]) < ttl_seconds:
                return cached[1]
        status = self.get_credentials_and_routing_status(probe_runtime=True)
        with self._lock:
            self._cred_status_cache = (time.monotonic(), status)
        return status

    def _collect_durable_task_history(self, limit: int = 40) -> Dict[str, Any]:
        """Load actual durable task records from TaskStore without fabricating entries."""
        tasks_dir = assert_dev_path_contained(self.ws / "data" / "tasks", self.ws)
        if not tasks_dir.exists():
            return {"tasks": [], "counts": {"PENDING": 0, "RUNNING": 0, "COMPLETED": 0, "FAILED": 0}}
        store = TaskStore(storage_dir=str(tasks_dir))
        records = store.list_tasks(reverse=True, limit=limit)
        items: List[Dict[str, Any]] = []
        for rec in records:
            meta = rec.metadata or {}
            items.append(
                {
                    "task_id": rec.task_id,
                    "state": rec.state.value,
                    "created_at": rec.created_at,
                    "started_at": rec.started_at,
                    "completed_at": rec.completed_at,
                    "duration_seconds": rec.duration_seconds,
                    "prompt_preview": _sanitize_public_text(rec.prompt, limit=160),
                    "error": _sanitize_public_text(rec.error, limit=200) if rec.error else None,
                    "worker_type": meta.get("worker_type"),
                    "reserved_provider": meta.get("reserved_provider"),
                    "reserved_tokens": meta.get("reserved_tokens"),
                    "execution_policy": meta.get("execution_policy"),
                    "invocation_id": meta.get("invocation_id"),
                }
            )
        return {"tasks": items, "counts": store.count_by_state()}

    def _collect_quota_recovery_state(self) -> Dict[str, Any]:
        """Inspect QuotaRecoveryController checkpoint file read-only without forcing recovery."""
        rec_path = assert_dev_path_contained(self.ws / "data" / "economy" / "quota_recovery_state.json", self.ws)
        if not rec_path.exists():
            return {"exists": False, "checkpoints": [], "active_count": 0}
        try:
            ctrl = QuotaRecoveryController(storage_path=rec_path)
            all_chks = ctrl.list_checkpoints()
            items = [
                {
                    "checkpoint_id": c.checkpoint_id,
                    "task_id": c.task_id,
                    "provider": c.provider,
                    "model": c.model,
                    "scope": c.scope.value,
                    "status": c.status.value,
                    "attempt_count": c.attempt_count,
                    "max_attempts": c.max_attempts,
                    "next_resume_at": c.next_resume_at,
                    "cooldown_seconds": c.cooldown_seconds,
                    "last_error": _sanitize_public_text(c.last_error, limit=200),
                }
                for c in all_chks
            ]
            active = sum(1 for i in items if i["status"] in ("checkpointed", "cooling_down", "ready_to_resume"))
            return {"exists": True, "checkpoints": items, "active_count": active}
        except Exception as exc:
            return {"exists": True, "checkpoints": [], "active_count": 0, "error": _sanitize_public_text(exc, limit=160)}

    def _build_capability_truth(
        self,
        host_caps: Dict[str, Any],
        cred_status: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Derive current live vs gated vs unsupported capabilities from actual host and provider state."""
        providers = cred_status.get("providers") or {}
        eligible_providers = [p for p in providers.values() if p.get("eligible")]
        held_providers = [p for p in providers.values() if p.get("credential_present") and not p.get("eligible")]
        appcontainer_ok = bool(host_caps.get("win32_appcontainer_supported"))
        codex_info = providers.get("codex") or {}
        return {
            "workspace_name": self.ws.name,
            "verified_live": [
                {
                    "id": "sandbox",
                    "name": "Isolated Staging Sandbox",
                    "status": "OPERATIONAL" if appcontainer_ok else "FALLBACK",
                    "detail": (
                        "Win32 zero-capability AppContainer + Kernel JobObject verified on host."
                        if appcontainer_ok
                        else "Win32 AppContainer unavailable; path-contained workspace validation only."
                    ),
                },
                {
                    "id": "operator_workflows",
                    "name": "Deterministic Chat & Local Operator Workflows",
                    "status": "OPERATIONAL",
                    "detail": "Zero-token status, local workspace discovery, reversible file organization, and Markdown briefings.",
                },
                {
                    "id": "durable_queue_recovery",
                    "name": "Durable Task Queue & Quota Recovery",
                    "status": "OPERATIONAL",
                    "detail": "TaskStore atomic persistence and QuotaRecoveryController cooldown/reset auto-resume.",
                },
                {
                    "id": "capability_router",
                    "name": "Task-Aware Model & Privacy Router",
                    "status": "OPERATIONAL" if eligible_providers else "LIMITED",
                    "detail": (
                        f"{len(eligible_providers)} eligible provider(s); {len(held_providers)} held provider(s); "
                        "private-by-default routing enforced before dispatch."
                    ),
                },
                {
                    "id": "codex_worker",
                    "name": "Scoped Codex CLI Coding Worker",
                    "status": "ELIGIBLE" if codex_info.get("eligible") else ("HELD" if codex_info.get("credential_present") else "UNAVAILABLE"),
                    "detail": _sanitize_public_text(codex_info.get("block_reason") or codex_info.get("privacy_note") or "Scoped read-only worker lane.", limit=180),
                },
            ],
            "provider_eligibility": [
                {
                    "provider_id": pid,
                    "display_name": p.get("display_name") or pid,
                    "default_model": p.get("default_model"),
                    "eligible": bool(p.get("eligible")),
                    "credential_present": bool(p.get("credential_present")),
                    "credential_source": p.get("credential_source"),
                    "block_reason": _sanitize_public_text(p.get("block_reason") or "", limit=180) or None,
                    "privacy_note": _sanitize_public_text(p.get("privacy_note") or "", limit=180),
                }
                for pid, p in providers.items()
            ],
            "unsupported_or_blocked": [
                "Unrestricted OS shell execution",
                f"Automated promotion/writes to production {PRODUCTION_ROOT}",
                "Docker / Hyper-V / Windows Sandbox VM isolation (Win32 AppContainer + JobObject used instead)",
                "Paid API fallback or bypassing unresolved quota holds",
            ],
        }

    def get_overview(self, *, compact: bool = False) -> Dict[str, Any]:
        from scripts.milo_control import collect_approvals, collect_status

        status = collect_status(self.ws)
        ledger_path = assert_dev_path_contained(self.ws / "data" / "council_usage_ledger.jsonl", self.ws)
        ledger = UsageLedger(ledger_path=str(ledger_path))
        econ = TokenQuotaEconomy(ledger=ledger)
        econ_summary = econ.get_status_summary()

        if compact:
            notifs = self.list_notifications()
            approvals = collect_approvals(self.ws, include_all=False)
            m_counts = status.get("milestone_counts") or {}
            actionable_props, _, actionable_gates, _ = self._filter_actionable_approvals(approvals)
            pending_titles = [
                str(p.get("title") or p.get("proposal_id")) for p in actionable_props
            ] + [
                str(g.get("title") or g.get("milestone_id")) for g in actionable_gates
            ]
            counts = {
                "active": int(m_counts.get("IN_PROGRESS", 0)),
                "queued": int(m_counts.get("QUEUED", 0)),
                "awaiting_approval": int(m_counts.get("AWAITING_APPROVAL", 0)),
                "completed": int(m_counts.get("COMPLETED", 0)),
                "failed_blocked": int(m_counts.get("FAILED", 0)) + int(m_counts.get("BLOCKED", 0)),
                "pending_proposals": len(actionable_props),
                "actionable_pending_proposals": len(actionable_props),
                "pending_subtask_gates": len(actionable_gates),
                "unread_notifications": notifs["unread_count"],
                "unresolved_attention": notifs["unresolved_count"],
            }
            return {
                "compact": True,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "workspace_name": self.ws.name,
                "status": status,
                "economy": econ_summary,
                "counts": counts,
                "presence": self._build_human_status_summary(status, counts, []),
                "founder_triage": self._build_founder_triage(status, counts, notifs),
                "pending_titles": pending_titles,
                "recent_notifications": notifs["grouped_alerts"][:6],
                "active_campaign": self.get_active_campaign(),
            }

        recent_entries = [e.to_dict() for e in reversed(ledger.list_entries()[-12:])]
        approvals = collect_approvals(self.ws, include_all=False)
        missions_data = self.list_missions()
        missions = missions_data["missions"]
        jobs = missions_data["worker_jobs"]
        notifs = self.list_notifications()
        active_ms = [m for m in missions if m["ui_group"] in ("running", "waiting_for_worker", "verification")]
        awaiting_ms = [m for m in missions if m["ui_group"] == "awaiting_approval"]
        completed_ms = [m for m in missions if m["ui_group"] == "completed"]
        failed_ms = [m for m in missions if m["ui_group"] == "failed_blocked"]

        routing_cfg = self._read_model_routing_config()
        proposals_all = approvals.get("proposals", [])
        actionable_props = [p for p in proposals_all if not _is_historical_demo_record(p.get("proposal_id"))]
        demo_props = [p for p in proposals_all if _is_historical_demo_record(p.get("proposal_id"))]
        
        gate_mgr = FounderApprovalGate(workspace_root=str(self.ws))
        all_props_dict = {p.proposal_id: p for p in gate_mgr.list_proposals(status=None)}

        gates_all = approvals.get("subtask_gates", [])
        actionable_gates = []
        for g in gates_all:
            if str(g.get("state") or "") != MilestoneState.AWAITING_APPROVAL.value:
                continue
            if _is_historical_demo_record(g.get("milestone_id")):
                continue
            m = re.search(r"\b(PROP-[A-Za-z0-9_-]+)\b", str(g.get("title") or ""))
            if m and m.group(1) in all_props_dict:
                p_ref = all_props_dict[m.group(1)]
                if p_ref.status == ProposalStatus.MERGED or p_ref.founder_approved:
                    continue
            actionable_gates.append(g)

        demo_gates = [g for g in gates_all if g not in actionable_gates]
        if self._host_caps is None:
            self._host_caps = OSIsolationManager(self.ws).inspect_host_capabilities()
        host_caps = self._host_caps
        cred_status = self._get_cached_cred_status()
        durable_hist = self._collect_durable_task_history(limit=25)
        quota_rec = self._collect_quota_recovery_state()
        capability_truth = self._build_capability_truth(host_caps, cred_status)

        counts = {
            "active": len(active_ms),
            "queued": sum(1 for m in missions if m["ui_group"] == "queued"),
            "awaiting_approval": len(awaiting_ms),
            "completed": len(completed_ms),
            "failed_blocked": len(failed_ms),
            "pending_proposals": len(actionable_props),
            "actionable_pending_proposals": len(actionable_props),
            "historical_demo_proposals": len(demo_props),
            "total_proposals_including_historical": len(proposals_all),
            "pending_subtask_gates": len(actionable_gates),
            "historical_subtask_gates": len(demo_gates),
            "unread_notifications": notifs["unread_count"],
            "unresolved_attention": notifs["unresolved_count"],
            "durable_tasks_total": sum(durable_hist["counts"].values()),
            "durable_tasks_completed": durable_hist["counts"].get("COMPLETED", 0),
            "durable_tasks_failed": durable_hist["counts"].get("FAILED", 0),
            "quota_recovery_active": quota_rec.get("active_count", 0),
            "active_worker_jobs": sum(
                1 for j in jobs if str(j.get("status") or "").lower() in ("queued", "running", "starting")
            ),
        }
        presence_info = self._build_human_status_summary(status, counts, active_ms)
        founder_triage = self._build_founder_triage(status, counts, notifs)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "workspace_root": str(self.ws),
            "workspace_name": self.ws.name,
            "production_root": str(PRODUCTION_ROOT),
            "status": status,
            "economy": econ_summary,
            "model_routing": routing_cfg,
            "counts": counts,
            "presence": presence_info,
            "founder_triage": founder_triage,
            "host_isolation_capabilities": host_caps,
            "capability_truth": capability_truth,
            "provider_eligibility": capability_truth["provider_eligibility"],
            "durable_tasks": durable_hist["tasks"][:10],
            "durable_task_counts": durable_hist["counts"],
            "quota_recovery": quota_rec,
            "autonomy_boundaries": {
                "antigravity_ide": f"Control Room & workspace engineering in isolated {self.ws.name}.",
                "autonomous_supervisor": "Background runner executes approved allowlisted milestones and stops cleanly at gates.",
                "test_sandbox": (
                    "Win32 zero-capability AppContainer + Kernel JobObject sandbox operational for disposable snapshot testing."
                    if host_caps.get("win32_appcontainer_supported")
                    else "Win32 AppContainer unavailable; fallback to supervised workspace path checks."
                ),
                "unapplied_proposals": (
                    f"{len(actionable_props)} actionable proposal(s) awaiting sign-off "
                    f"({len(demo_props)} historical demo entry/entries archived); 0 auto-applied."
                ),
                "not_yet_supported": capability_truth["unsupported_or_blocked"],
            },
            "active_missions": active_ms[:6],
            "awaiting_missions": awaiting_ms[:6],
            "completed_missions": completed_ms[:6],
            "recent_executions": recent_entries,
            "recent_notifications": notifs["grouped_alerts"][:6],
            "pending_proposals_preview": actionable_props[:5],
            "actionable_proposals_preview": actionable_props[:5],
            "historical_proposals_preview": demo_props[:5],
            "scheduled_task": self._get_scheduler_status(force_refresh=False),
            "latest_briefing": self.get_latest_briefing(),
            "latest_site": self.list_sites()[0] if self.list_sites() else None,
            "bridge": self.get_bridge_status(),
            "active_campaign": self.get_active_campaign(),
        }

    def _build_founder_triage(
        self,
        status: Dict[str, Any],
        counts: Dict[str, int],
        notifs: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build low-friction single-next-action triage using existing controls and intervention-only alerts (Q11)."""
        inv = self.credential_store.presence_inventory(probe_runtime=False)
        missing_creds: List[Dict[str, str]] = []
        antigravity_entry = (inv.get("providers") or {}).get("antigravity") or {}
        if not antigravity_entry.get("credential_present"):
            missing_creds.append({
                "provider_id": "antigravity",
                "reason": str(antigravity_entry.get("block_reason") or "Missing Antigravity CLI login"),
            })

        intervention_alerts = [
            {
                "id": str(it.get("id") or ""),
                "category": str(it.get("category") or "ATTENTION"),
                "title": str(it.get("title") or ""),
                "body": str(it.get("body") or ""),
                "milestone_id": it.get("milestone_id"),
            }
            for it in (notifs.get("alerts") or [])
            if str(it.get("resolution_state") or "OPEN").upper() == "OPEN"
            and str(it.get("severity") or "").upper() != "INFO"
        ]

        ctrl = status.get("runner_control") or {}
        if missing_creds:
            first_cred = missing_creds[0]["provider_id"]
            next_action = f"Onboard missing required credential/login for {first_cred} via System -> Credentials."
        elif intervention_alerts:
            next_action = f"Resolve intervention item '{intervention_alerts[0]['title']}'."
        elif counts.get("actionable_pending_proposals", 0) > 0:
            next_action = f"Review {counts['actionable_pending_proposals']} pending proposal(s) awaiting founder sign-off."
        elif counts.get("pending_subtask_gates", 0) > 0:
            next_action = f"Review {counts['pending_subtask_gates']} pending subtask gate(s)."
        elif ctrl.get("stop_requested") or ctrl.get("paused"):
            next_action = "DEV campaign is paused/stopped; click Resume DEV Campaign when ready."
        elif counts.get("active", 0) > 0 or counts.get("queued", 0) > 0:
            next_action = "No founder action needed; DEV campaign is running autonomously."
        else:
            next_action = "No founder action required; DEV workspace is idle."

        return {
            "next_founder_action": next_action,
            "queue_outcomes": {
                "active": counts.get("active", 0),
                "queued": counts.get("queued", 0),
                "awaiting_approval": counts.get("awaiting_approval", 0),
                "completed": counts.get("completed", 0),
                "failed_blocked": counts.get("failed_blocked", 0),
                "unresolved_attention": counts.get("unresolved_attention", 0),
            },
            "missing_credentials": missing_creds,
            "intervention_only_notifications": intervention_alerts,
            "dev_campaign_controls": {
                "paused": bool(ctrl.get("paused")),
                "stop_requested": bool(ctrl.get("stop_requested")),
                "pause_endpoint": "/api/control/pause",
                "stop_endpoint": "/api/control/stop",
                "resume_endpoint": "/api/control/resume",
                "stop_requires_confirm": True,
                "production_supervisor_untouched": True,
            },
        }

    def _build_human_status_summary(
        self,
        status: Dict[str, Any],
        counts: Dict[str, int],
        active_ms: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        health = status.get("runner_health") or {}
        ctrl = status.get("runner_control") or {}
        raw_state = str(health.get("state") or "STOPPED").upper()
        paused = bool(ctrl.get("paused"))
        stopped = bool(ctrl.get("stopped_by_founder"))
        actionable_pend = counts.get("actionable_pending_proposals", counts["pending_proposals"]) + counts["pending_subtask_gates"]
        demo_pend = counts.get("historical_demo_proposals", 0)

        if active_ms:
            top = active_ms[0]
            group = top.get("ui_group")
            pstate = "waiting" if group == "waiting_for_worker" else "working"
            return {
                "state": pstate,
                "label": "Waiting on worker" if pstate == "waiting" else "Working",
                "headline": f"Focused on {top.get('display_title') or top.get('title')}.",
                "subline": f"Updating live from TaskStore · {actionable_pend} actionable item(s) waiting after.",
            }
        if stopped or raw_state == "STOPPED":
            return {
                "state": "approval" if actionable_pend else "idle",
                "label": "Supervisor stopped",
                "headline": (
                    f"Everything is safely stopped — {actionable_pend} actionable decision(s) waiting for whenever you resume."
                    if actionable_pend
                    else "Background dispatch is stopped and your workspace is quiet."
                ),
                "subline": f"{demo_pend} historical demo item(s) archived in Approvals." if demo_pend else "Zero idle token spend.",
            }
        if paused or raw_state == "PAUSED":
            return {
                "state": "approval" if actionable_pend else "idle",
                "label": "Paused",
                "headline": (
                    f"Dispatch is paused cleanly — {actionable_pend} decision(s) ready for review."
                    if actionable_pend
                    else "Dispatch is paused. Ask a question or resume whenever you're ready."
                ),
                "subline": "Deterministic chat and diff inspection remain ready at 0 tokens.",
            }
        if actionable_pend > 0:
            return {
                "state": "approval",
                "label": "Ready for input",
                "headline": f"All quiet in {self.ws.name} — {actionable_pend} decision(s) waiting for your review.",
                "subline": "Background supervisor is healthy with zero idle token consumption.",
            }
        return {
            "state": "idle",
            "label": "Ready",
            "headline": f"Standing by cleanly in {self.ws.name}.",
            "subline": "No active tasks or pending gates. Ask anything or stage a bounded mission.",
        }

    def get_companion_summary(self, period: Optional[str] = None) -> Dict[str, Any]:
        """Return end-to-end personal companion digest (habits, vault, decision journal, study, nudges) for Control Room."""
        from core.assistant.executive_briefing import ExecutiveBriefingGenerator
        gen = ExecutiveBriefingGenerator(self.ws)
        return gen.get_companion_digest(period=period)

    def search_companion_knowledge(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Retrieve matching notes from the isolated personal knowledge vault."""
        from core.assistant.personal_knowledge_vault import PersonalKnowledgeVault
        vault = PersonalKnowledgeVault(
            vault_dir=self.ws / "data" / "companion" / "vault",
            auto_index=True,
        )
        results = vault.search(query, limit=limit)
        return [
            {
                "note_id": r.note.note_id,
                "title": r.note.title,
                "tags": list(r.note.tags),
                "score": round(r.score, 4),
                "snippet": r.note.content[:160],
            }
            for r in results
        ]

    def run_companion_study_workflow(
        self,
        *,
        namespace: str,
        topic: str,
        start_at: Any,
        duration_minutes: int,
        reminder_lead_minutes: int = 15,
    ) -> Dict[str, Any]:
        """Execute multi-step study scheduling + reminder creation through CompanionWorkflowRunner."""
        from core.assistant.companion_workflow_runner import CompanionWorkflowRunner
        runner = CompanionWorkflowRunner()
        res = runner.plan_study_workflow(
            namespace=namespace,
            topic=topic,
            start_at=start_at,
            duration_minutes=duration_minutes,
            reminder_lead_minutes=reminder_lead_minutes,
        )
        return {
            "success": res.success,
            "run_id": res.run_id,
            "namespace": res.namespace,
            "workflow_name": res.workflow_name,
            "steps": [{"step_name": s.step_name, "status": s.status, "entity_id": s.entity_id, "details": s.details} for s in res.steps],
        }

    def optimize_companion_schedule(
        self,
        *,
        commitments: List[Any],
        tasks: List[Any],
    ) -> Dict[str, Any]:
        """Optimize daily planning agenda using DailyScheduleOptimizer."""
        from core.assistant.daily_schedule_optimizer import DailyScheduleOptimizer
        optimizer = DailyScheduleOptimizer()
        report = optimizer.optimize(
            commitments=commitments,
            tasks=tasks,
        )
        return report.to_dict()

    def list_missions(self, group: Optional[str] = None, search: Optional[str] = None) -> Dict[str, Any]:
        from scripts.milo_control import collect_tasks

        raw = collect_tasks(self.ws)
        jobs = raw.get("worker_jobs", [])
        jobs_by_ms: Dict[str, List[Dict[str, Any]]] = {}
        for j in jobs:
            ms_id = str(j.get("milestone_id") or "")
            jobs_by_ms.setdefault(ms_id, []).append(j)

        runs_dir = assert_dev_path_contained(self.ws / "data" / "self_dev_runs", self.ws)
        missions_enriched: List[Dict[str, Any]] = []
        group_counts: Dict[str, int] = {
            "all": 0,
            "queued": 0,
            "running": 0,
            "waiting_for_worker": 0,
            "verification": 0,
            "completed": 0,
            "failed_blocked": 0,
            "awaiting_approval": 0,
        }

        q = (search or "").strip().lower()
        for ms in raw.get("milestones", []):
            ui_grp = _classify_mission_group(ms)
            group_counts["all"] += 1
            group_counts[ui_grp] = group_counts.get(ui_grp, 0) + 1

            ms_id = str(ms.get("milestone_id") or "")
            ms_jobs = jobs_by_ms.get(ms_id, [])
            run_info: Dict[str, Any] = {}
            ms_run_dir = runs_dir / ms_id
            if ms_run_dir.exists() and ms_run_dir.is_dir():
                for fname in ("goal_intake.json", "proposal_receipt.json", "preview/preview_bundle.json"):
                    fpath = ms_run_dir / fname
                    if fpath.exists():
                        try:
                            run_info[fname] = json.loads(fpath.read_text(encoding="utf-8"))
                        except Exception:
                            pass

            try:
                ms_spec = MilestoneSpec.from_dict(ms)
                timing = compute_milestone_timing(ms_spec, workspace_root=self.ws)
            except Exception:
                timing = {
                    "elapsed_seconds": None,
                    "active_seconds": None,
                    "step_durations": {},
                    "timing_metadata": {},
                }
            step_durations = timing["step_durations"]
            step_sources = (timing.get("timing_metadata") or {}).get("step_sources", {})

            timeline: List[Dict[str, Any]] = [
                {
                    "timestamp": ms.get("created_at"),
                    "kind": "milestone",
                    "label": f"Milestone created ({ms.get('milestone_id')})",
                    "state": "CREATED",
                    "detail": ms.get("title"),
                }
            ]
            for s in ms.get("subtasks", []):
                job_for_step = next(
                    (j for j in ms_jobs if j.get("subtask_id") == s.get("subtask_id")),
                    None,
                )
                sid = str(s.get("subtask_id") or "")
                timeline.append(
                    {
                        "timestamp": (job_for_step or {}).get("finished_at")
                        or (job_for_step or {}).get("started_at")
                        or ms.get("updated_at"),
                        "kind": "subtask",
                        "subtask_id": s.get("subtask_id"),
                        "label": s.get("title"),
                        "state": s.get("state"),
                        "execution_mode": s.get("execution_mode"),
                        "execution_policy": s.get("execution_policy"),
                        "model": s.get("model") or (job_for_step or {}).get("model_used"),
                        "duration_seconds": step_durations.get(sid),
                        "timing_source": step_sources.get(sid, "missing"),
                        "requires_approval": bool(s.get("requires_approval")),
                        "founder_approved": bool(s.get("founder_approved")),
                        "error": s.get("error"),
                        "evidence": s.get("evidence"),
                        "worker_job": job_for_step,
                    }
                )

            subtasks_list = ms.get("subtasks", [])
            done_steps = sum(1 for s in subtasks_list if str(s.get("state") or "").upper() == "COMPLETED")
            total_steps = len(subtasks_list)
            current_step = next(
                (s.get("title") for s in subtasks_list if str(s.get("state") or "").upper() != "COMPLETED"),
                subtasks_list[-1].get("title") if subtasks_list else None,
            )
            raw_title = str(ms.get("title") or "")
            clean_title = raw_title
            if " (" in raw_title and raw_title.endswith(")"):
                head_part, _, paren_part = raw_title.rpartition(" (")
                if head_part.strip().rstrip(".").lower() == paren_part[:-1].strip().rstrip(".").lower():
                    clean_title = head_part.strip()

            item = {
                **ms,
                "display_title": clean_title,
                "progress": {
                    "completed": done_steps,
                    "total": total_steps,
                    "percent": int((done_steps / total_steps) * 100) if total_steps else 0,
                    "current_step": current_step,
                },
                "timing": timing,
                "elapsed_seconds": timing["elapsed_seconds"],
                "active_seconds": timing["active_seconds"],
                "step_durations": step_durations,
                "ui_group": ui_grp,
                "worker_jobs": ms_jobs,
                "run_info": run_info,
                "timeline": timeline,
            }

            if group and group != "all" and ui_grp != group:
                continue
            if q:
                hay = f"{ms_id} {ms.get('title', '')} {ms.get('state', '')} {ms.get('error') or ''}".lower()
                if q not in hay:
                    continue
            missions_enriched.append(item)

        durable_hist = self._collect_durable_task_history(limit=40)
        durable_items = durable_hist["tasks"]
        if q:
            durable_items = [
                t for t in durable_items
                if q in f"{t.get('task_id', '')} {t.get('state', '')} {t.get('prompt_preview', '')} {t.get('error') or ''}".lower()
            ]
        missions_enriched.sort(key=lambda m: str(m.get("updated_at") or m.get("created_at") or ""), reverse=True)
        return {
            "missions": missions_enriched,
            "worker_jobs": jobs,
            "group_counts": group_counts,
            "durable_tasks": durable_items,
            "durable_task_counts": durable_hist["counts"],
            "quota_recovery": self._collect_quota_recovery_state(),
        }

    def _build_proposal_preview(self, proposal: Dict[str, Any]) -> Dict[str, Any]:
        diffs_dict = proposal.get("diffs") or {}
        combined_diff = "\n\n".join(
            f"=== {path} ===\n{diff_text}" for path, diff_text in sorted(diffs_dict.items())
        )
        preview_info: Dict[str, Any] = {
            "has_diffs": bool(combined_diff.strip()),
            "combined_diff": combined_diff,
            "unified_diff": combined_diff,
            "static_checks": [],
            "predicted_hashes": {},
            "preview_status": "DIFF_LOADED" if combined_diff.strip() else "NO_DIFF_ATTACHED",
            "preview_error": None,
        }

        # Check existing self_dev_runs preview artifacts first (fast, non-mutating)
        runs_dir = assert_dev_path_contained(self.ws / "data" / "self_dev_runs", self.ws)
        pid = str(proposal.get("proposal_id") or "")
        if runs_dir.exists() and pid:
            for psummary in runs_dir.glob("*/preview/preview_bundle.json"):
                try:
                    pdata = json.loads(psummary.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if pdata.get("proposal_id") == pid:
                    preview_info["static_checks"] = pdata.get("static_validation") or []
                    preview_info["predicted_hashes"] = pdata.get("predicted_hashes") or {}
                    preview_info["preview_status"] = (
                        (pdata.get("test_execution") or {}).get("status") or "VERIFIED_PREVIEW"
                    )
                    diff_file = psummary.parent / "preview_diff.patch"
                    if diff_file.exists() and not combined_diff.strip():
                        preview_info["combined_diff"] = diff_file.read_text(encoding="utf-8")
                        preview_info["has_diffs"] = bool(preview_info["combined_diff"].strip())
                    return preview_info

        # Compute deterministic static preview when target files exist under core/tests/scripts/config
        if proposal.get("target_files") and diffs_dict and SAFE_ID_RE.match(pid):
            pipeline = IsolatedPatchPipeline(workspace_root=str(self.ws))
            out_dir = assert_dev_path_contained(self.previews_dir / pid, self.ws)
            try:
                res = pipeline.preview_proposal(pid, out_dir)
                preview_info["static_checks"] = res.get("static_validation") or []
                preview_info["predicted_hashes"] = res.get("predicted_hashes") or {}
                preview_info["preview_status"] = (
                    (res.get("test_execution") or {}).get("status") or "PREVIEW_READY"
                )
            except (PatchPipelineError, FileNotFoundError, Exception) as exc:
                preview_info["preview_status"] = "PREVIEW_INFO_ONLY"
                preview_info["preview_error"] = str(exc)
        return preview_info

    def list_approvals(self, include_all: bool = True) -> Dict[str, Any]:
        from scripts.milo_control import collect_approvals

        raw = collect_approvals(self.ws, include_all=include_all)
        enriched_proposals: List[Dict[str, Any]] = []
        for p in raw.get("proposals", []):
            is_demo = _is_historical_demo_record(p.get("proposal_id"))
            enriched_proposals.append(
                {
                    **p,
                    "is_historical_demo": is_demo,
                    "origin_kind": "historical_demo" if is_demo else "actionable",
                    "preview": self._build_proposal_preview(p),
                }
            )
        enriched_proposals.sort(
            key=lambda p: (
                1 if (p.get("status") == ProposalStatus.AWAITING_APPROVAL.value and not p.get("is_historical_demo")) else 0,
                1 if p.get("status") == ProposalStatus.AWAITING_APPROVAL.value else 0,
                str(p.get("created_at") or ""),
            ),
            reverse=True,
        )
        enriched_gates: List[Dict[str, Any]] = []
        gate_mgr = FounderApprovalGate(workspace_root=str(self.ws))
        all_props_dict = {p.proposal_id: p for p in gate_mgr.list_proposals(status=None)}
        for s in raw.get("subtask_gates", []):
            is_hist_gate = _is_historical_demo_record(s.get("milestone_id"))
            m = re.search(r"\b(PROP-[A-Za-z0-9_-]+)\b", str(s.get("title") or ""))
            is_obsolete = False
            if m and m.group(1) in all_props_dict:
                p_ref = all_props_dict[m.group(1)]
                if p_ref.status == ProposalStatus.MERGED or p_ref.founder_approved:
                    is_obsolete = True
            is_inactive = is_hist_gate or is_obsolete
            enriched_gates.append(
                {
                    **s,
                    "is_historical_demo": is_inactive,
                    "is_obsolete_satisfied": is_obsolete,
                    "origin_kind": "historical_demo" if is_inactive else "actionable",
                }
            )
        return {
            "proposals": enriched_proposals,
            "subtask_gates": enriched_gates,
            "pending_count": sum(
                1 for p in enriched_proposals if p.get("status") == ProposalStatus.AWAITING_APPROVAL.value
            )
            + sum(
                1 for s in enriched_gates if s.get("state") == MilestoneState.AWAITING_APPROVAL.value
            ),
            "actionable_pending_count": sum(
                1
                for p in enriched_proposals
                if p.get("status") == ProposalStatus.AWAITING_APPROVAL.value and not p.get("is_historical_demo")
            )
            + sum(
                1
                for s in enriched_gates
                if s.get("state") == MilestoneState.AWAITING_APPROVAL.value and not s.get("is_historical_demo")
            ),
        }

    def decide_proposal(
        self,
        proposal_id: str,
        decision: str,
        notes: Optional[str] = None,
        *,
        confirm: bool = False,
    ) -> Dict[str, Any]:
        if not confirm:
            raise PermissionError("Explicit confirmation (confirm=True) is required before deciding a proposal.")
        if not SAFE_ID_RE.match(str(proposal_id or "")):
            raise ValueError(f"Invalid proposal_id '{proposal_id}'.")
        clean_decision = str(decision or "").strip().lower()
        if clean_decision not in ("approve", "reject"):
            raise ValueError("Decision must be 'approve' or 'reject'.")

        gate = FounderApprovalGate(workspace_root=str(self.ws))
        if clean_decision == "approve":
            prop = gate.approve_proposal(proposal_id, founder_notes=notes or "Approved via MILO Control Room")
        else:
            prop = gate.reject_proposal(proposal_id, reason=notes or "Rejected via MILO Control Room")

        queue = FounderAttentionQueue(workspace_root=str(self.ws))
        for item in queue.list_items():
            if (
                item.milestone_id == proposal_id
                or proposal_id in str(item.reason or "")
                or proposal_id in str(item.evidence_path or "")
            ):
                queue.resolve_item(
                    item_id=item.item_id,
                    state=ResolutionState.RESOLVED,
                    note=f"Proposal {clean_decision}ed via Control Room",
                )

        return {"proposal": prop.to_dict(), "decision": clean_decision}

    def _build_supervisor(self) -> AutonomousDevSupervisor:
        from ..coordinator import MiloCoordinator

        coord = MiloCoordinator(workspace_root=str(self.ws))
        return AutonomousDevSupervisor(coordinator=coord, workspace_root=str(self.ws))

    def decide_subtask(
        self,
        milestone_id: str,
        subtask_id: str,
        decision: str,
        notes: Optional[str] = None,
        *,
        confirm: bool = False,
    ) -> Dict[str, Any]:
        if not confirm:
            raise PermissionError("Explicit confirmation (confirm=True) is required before deciding a gated subtask.")
        if not SAFE_ID_RE.match(str(milestone_id or "")) or not SAFE_ID_RE.match(str(subtask_id or "")):
            raise ValueError("Invalid milestone_id or subtask_id.")
        clean_decision = str(decision or "").strip().lower()
        if clean_decision not in ("approve", "reject"):
            raise ValueError("Decision must be 'approve' or 'reject'.")

        sup = self._build_supervisor()
        if clean_decision == "approve":
            ms = sup.approve_subtask(milestone_id, subtask_id, note=notes or "Approved via Control Room")
        else:
            ms = sup.load_milestone(milestone_id)
            target = next((s for s in ms.subtasks if s.subtask_id == subtask_id), None)
            if target is None:
                raise KeyError(f"Subtask '{subtask_id}' not found in milestone '{milestone_id}'.")
            if target.state != MilestoneState.AWAITING_APPROVAL:
                raise GateApprovalError(
                    f"Cannot reject subtask '{subtask_id}' in state '{target.state.value}'; must be AWAITING_APPROVAL."
                )
            reason = notes or "Rejected by founder via Control Room"
            target.founder_approved = False
            target.state = MilestoneState.BLOCKED
            target.error = reason
            target.evidence = {**(target.evidence or {}), "decision": "rejected", "reason": reason}
            ms.state = MilestoneState.BLOCKED
            ms.error = f"Founder rejected subtask '{subtask_id}': {reason}"
            sup._save_milestone(ms)
            sup.attention_queue.resolve_item(
                milestone_id=milestone_id,
                subtask_id=subtask_id,
                state=ResolutionState.RESOLVED,
                note=reason,
            )
        return {"milestone": ms.to_dict(), "decision": clean_decision}

    def list_notifications(self, parent_mission_id: Optional[str] = None) -> Dict[str, Any]:
        queue = FounderAttentionQueue(workspace_root=str(self.ws))
        prefs = self.prefs.get_preferences()
        read_ids = self.prefs.get_read_ids()

        items = [it.to_dict() for it in queue.list_items()]
        inbox = queue.notifier.list_notifications()
        inbox_desc = list(reversed(inbox))

        alerts: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()
        for it in items:
            iid = str(it.get("item_id") or "")
            seen_ids.add(iid)
            cat = str(it.get("category") or "ATTENTION")
            ms_id = it.get("milestone_id")
            if parent_mission_id and ms_id != parent_mission_id:
                continue
            alerts.append(
                {
                    "id": iid,
                    "source": "attention_queue",
                    "category": cat,
                    "severity": str(it.get("severity") or "ACTION_REQUIRED"),
                    "title": str(it.get("reason") or iid),
                    "body": str(it.get("required_action") or ""),
                    "resolution_state": str(it.get("resolution_state") or "OPEN"),
                    "milestone_id": ms_id,
                    "subtask_id": it.get("subtask_id"),
                    "created_at": it.get("updated_at") or it.get("created_at"),
                    "read": iid in read_ids,
                    "delivered_by_prefs": self.prefs.category_enabled(cat, prefs),
                }
            )
        for n in inbox_desc:
            nid = str(n.get("notification_id") or "")
            ref_item_id = str(n.get("item_id") or "")
            if not nid or (ref_item_id and ref_item_id in seen_ids):
                continue
            seen_ids.add(nid)
            cat = str(n.get("category") or "INFO")
            ms_id = n.get("milestone_id")
            if parent_mission_id and ms_id != parent_mission_id:
                continue
            alerts.append(
                {
                    "id": nid,
                    "source": "notification_inbox",
                    "category": cat,
                    "severity": str(n.get("severity") or "INFO"),
                    "title": str(n.get("reason") or nid),
                    "body": str(n.get("required_action") or ""),
                    "resolution_state": "LOGGED",
                    "milestone_id": ms_id,
                    "subtask_id": n.get("subtask_id"),
                    "created_at": n.get("created_at"),
                    "read": nid in read_ids,
                    "delivered_by_prefs": self.prefs.category_enabled(cat, prefs),
                }
            )

        last_toast_ok = next((bool(n.get("delivered_desktop")) for n in inbox_desc if "delivered_desktop" in n), False)
        last_toast_status = next((n.get("desktop_delivery_status") for n in inbox_desc if n.get("desktop_delivery_status")), "desktop_toast_disabled_by_config")

        alerts.sort(key=lambda a: str(a.get("created_at") or ""), reverse=True)
        grouped_map: Dict[tuple[str, str], Dict[str, Any]] = {}
        for a in alerts:
            gkey = (a["category"], a["title"])
            if gkey not in grouped_map:
                grouped_map[gkey] = {
                    **a,
                    "occurrences": 1,
                    "ids": [a["id"]],
                }
            else:
                grp = grouped_map[gkey]
                grp["occurrences"] += 1
                grp["ids"].append(a["id"])
                grp["read"] = grp["read"] and a["read"]
        grouped_alerts = list(grouped_map.values())

        unread_count = sum(1 for a in alerts if not a["read"] and a["delivered_by_prefs"])
        unresolved_count = sum(
            1 for a in alerts if a["source"] == "attention_queue" and a["resolution_state"] != ResolutionState.RESOLVED.value
        )
        personal_reminders: List[Dict[str, Any]] = []
        try:
            from ..assistant.reminder_manager import ReminderManager

            rem_mgr = ReminderManager(self.ws)
            for r in sorted(rem_mgr._reminders.values(), key=lambda x: str(x.target_deadline)):
                personal_reminders.append(r.to_dict())
        except Exception:
            personal_reminders = []

        return {
            "alerts": alerts,
            "grouped_alerts": grouped_alerts,
            "personal_reminders": personal_reminders,
            "unread_count": unread_count,
            "unresolved_count": unresolved_count,
            "preferences": prefs,
            "delivery_channel": {
                "backend": "LocalNotificationAdapter (data/notification_inbox.jsonl)",
                "desktop_ui_alerts": True,
                "os_native_toast": last_toast_ok,
                "os_toast_status": last_toast_status,
                "note": "In-app notifications & inbox persistence active; OS native toast status reflects latest LocalNotificationAdapter delivery.",
            },
        }

    def update_notification_preferences(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        return self.prefs.update_preferences(updates)

    def mark_notifications_read(self, notification_ids: List[str], *, read: bool = True) -> Dict[str, Any]:
        updated = sorted(self.prefs.mark_read(notification_ids, read=read))
        return {"read_ids": updated, "count": len(updated)}

    def resolve_notification(
        self,
        item_id: str,
        state: str = "RESOLVED",
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not SAFE_ID_RE.match(str(item_id or "")):
            raise ValueError(f"Invalid attention item_id '{item_id}'.")
        res_state = ResolutionState(str(state).upper())
        queue = FounderAttentionQueue(workspace_root=str(self.ws))
        updated = queue.resolve_item(item_id=item_id, state=res_state, note=note)
        self.prefs.mark_read([item_id], read=True)
        return {"item": updated.to_dict() if updated else None}

    def control_runner(
        self,
        action: str,
        reason: Optional[str] = None,
        *,
        confirm: bool = False,
    ) -> Dict[str, Any]:
        from scripts.run_milo_supervised_worker import read_runner_health, write_runner_control

        clean = str(action or "").strip().lower()
        if clean not in ("pause", "resume", "stop"):
            raise ValueError("Unsupported control action. Must be 'pause', 'resume', or 'stop'.")
        if clean == "stop" and not confirm:
            raise PermissionError("Explicit confirmation (confirm=True) is required before stopping the runner.")

        if clean == "pause":
            ctrl = write_runner_control(
                self.ws,
                paused=True,
                stop_requested=False,
                reason=reason or "Paused via MILO Control Room",
            )
        elif clean == "resume":
            ctrl = write_runner_control(
                self.ws,
                paused=False,
                stop_requested=False,
                stopped_by_founder=False,
                reason=reason or "Resumed via MILO Control Room",
            )
        else:
            ctrl = write_runner_control(
                self.ws,
                paused=True,
                stop_requested=True,
                stopped_by_founder=True,
                reason=reason or "Stopped cleanly via MILO Control Room",
            )
        return {
            "action": clean,
            "runner_control": ctrl,
            "runner_health": read_runner_health(self.ws),
        }

    def get_system_control_state(self, *, refresh_scheduler: bool = True) -> Dict[str, Any]:
        from scripts.milo_control import collect_status

        status = collect_status(self.ws)
        ledger = UsageLedger(ledger_path=str(self.ws / "data" / "council_usage_ledger.jsonl"))
        econ = TokenQuotaEconomy(ledger=ledger)
        entries = [e.to_dict() for e in ledger.list_entries()]
        last_success = next((e for e in reversed(entries) if e.get("success")), None)
        last_error = next((e for e in reversed(entries) if not e.get("success")), None)

        recent_logs: List[str] = []
        srv_log = assert_dev_path_contained(self.data_dir / "server.log", self.ws)
        if srv_log.exists():
            try:
                raw_lines = srv_log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
                recent_logs = [_sanitize_public_text(ln, limit=240) for ln in raw_lines if ln.strip()]
            except Exception:
                pass

        return {
            "status": status,
            "economy": econ.get_status_summary(),
            "last_successful_execution": last_success,
            "last_failed_execution": last_error,
            "scheduled_task": self._get_scheduler_status(force_refresh=refresh_scheduler),
            "model_routing": self._read_model_routing_config(),
            "quota_recovery": self._collect_quota_recovery_state(),
            "server_logs": recent_logs,
        }

    def get_goal_catalog(self) -> Dict[str, Any]:
        from scripts.milo_control import ALLOWLISTED_TEMPLATES

        goals = [
            {
                "goal_key": g.goal_key,
                "title": g.title,
                "allowed_target_files": list(g.allowed_target_files),
                "requires_approval_to_apply": True,
            }
            for g in ALLOWED_DEV_GOAL_TEMPLATES.values()
        ]
        return {
            "templates": list(ALLOWLISTED_TEMPLATES),
            "dev_goals": goals,
        }

    def submit_goal(
        self,
        *,
        goal_text: Optional[str] = None,
        template: str = "dev_goal",
        goal_key: Optional[str] = None,
        title: Optional[str] = None,
        approved: bool = False,
        with_approval_gate: bool = False,
        milestone_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from scripts.milo_control import build_allowlisted_milestone

        if milestone_id and not SAFE_ID_RE.match(milestone_id):
            raise ValueError(f"Invalid milestone_id '{milestone_id}'.")

        spec = build_allowlisted_milestone(
            self.ws,
            template=template,
            title=title,
            milestone_id=milestone_id,
            approved=bool(approved),
            with_approval_gate=bool(with_approval_gate),
            goal_text=goal_text,
            goal_key=goal_key,
        )
        sup = self._build_supervisor()
        submitted = sup.submit_milestone(spec)
        return {"milestone": submitted.to_dict()}

    def _read_model_routing_config(self) -> Dict[str, Any]:
        cfg_path = self.ws / "config" / "model_routing.json"
        if not cfg_path.exists():
            return {"loaded": False, "tiers": []}
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            return {"loaded": False, "tiers": []}
        tiers = raw.get("tiers") or raw.get("models") or raw
        return {"loaded": True, "summary": tiers}

    def _inspect_memory_db(self, rel_db_path: str) -> Dict[str, Any]:
        db_path = assert_dev_path_contained(self.ws / rel_db_path, self.ws)
        info: Dict[str, Any] = {
            "relative_path": rel_db_path,
            "exists": db_path.exists(),
            "size_bytes": db_path.stat().st_size if db_path.exists() else 0,
            "namespaces": [],
            "recent_records": [],
        }
        if not db_path.exists():
            return info

        try:
            uri = f"file:{db_path.as_posix()}?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=2.0) as conn:
                conn.row_factory = sqlite3.Row
                tables = {
                    r["name"]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "memory_records" in tables:
                    ns_rows = conn.execute(
                        "SELECT namespace, COUNT(*) AS cnt, MAX(updated_at) AS last_updated "
                        "FROM memory_records GROUP BY namespace ORDER BY cnt DESC"
                    ).fetchall()
                    info["namespaces"] = [dict(r) for r in ns_rows]
                    rec_rows = conn.execute(
                        "SELECT record_id, namespace, source_path, trust_level, updated_at, content "
                        "FROM memory_records ORDER BY updated_at DESC LIMIT 12"
                    ).fetchall()
                    clean_recs = []
                    for r in rec_rows:
                        src = str(r["source_path"] or "")
                        if _SECRET_FILENAME_RE.search(src):
                            continue
                        clean_recs.append(
                            {
                                "record_id": r["record_id"],
                                "namespace": r["namespace"],
                                "source_path": src,
                                "trust_level": r["trust_level"],
                                "updated_at": r["updated_at"],
                                "excerpt": _sanitize_public_text(r["content"], limit=220),
                            }
                        )
                    info["recent_records"] = clean_recs
        except Exception as exc:
            info["error"] = str(exc)
        return info

    def list_memory_and_workspaces(self) -> Dict[str, Any]:
        memory_dbs = [
            self._inspect_memory_db("data/memory_index/index.db"),
            self._inspect_memory_db("data/m4_pilot/pilot_memory.db"),
        ]
        curated_files: List[Dict[str, Any]] = []
        mem_dir = assert_dev_path_contained(self.ws / "memory", self.ws)
        if mem_dir.exists() and mem_dir.is_dir():
            for fp in sorted(mem_dir.rglob("*")):
                if not fp.is_file():
                    continue
                if _SECRET_FILENAME_RE.search(fp.name):
                    continue
                if fp.suffix.lower() not in (".md", ".txt", ".json"):
                    continue
                rel = fp.relative_to(self.ws).as_posix()
                try:
                    preview = _sanitize_public_text(fp.read_text(encoding="utf-8"), limit=260)
                except Exception:
                    preview = "[unreadable text]"
                curated_files.append(
                    {
                        "relative_path": rel,
                        "size_bytes": fp.stat().st_size,
                        "modified_at": datetime.fromtimestamp(
                            fp.stat().st_mtime, tz=timezone.utc
                        ).isoformat(),
                        "excerpt": preview,
                    }
                )

        workspaces = [
            {
                "id": "dev_m2_6",
                "name": "MILO Development Runtime (dev_M2_6)",
                "path": str(self.ws),
                "mode": "READ_WRITE_DEV",
                "active": True,
                "status": "ONLINE",
                "description": "Active development workspace separate from E:\\MILO (staged tests execute inside Win32 AppContainer + JobObject sandbox).",
            },
            {
                "id": "production_baseline",
                "name": "MILO Production Baseline (Read-Only)",
                "path": str(PRODUCTION_ROOT),
                "mode": "READ_ONLY_PROTECTED",
                "active": False,
                "status": "PROTECTED",
                "description": "Immutable production directory enforced by core.paths & approval gates.",
            },
            {
                "id": "personal_companion",
                "name": "Personal Companion Space",
                "path": None,
                "mode": "PLANNED",
                "active": False,
                "status": "OFFLINE_PLANNED",
                "description": "Reserved extensible namespace for study, routines & personal productivity (not yet connected).",
            },
            {
                "id": "business_ventures",
                "name": "Autonomous Business Ventures",
                "path": None,
                "mode": "PLANNED",
                "active": False,
                "status": "OFFLINE_PLANNED",
                "description": "Reserved extensible workspace registry for future revenue units (offline).",
            },
        ]
        return {
            "workspaces": workspaces,
            "memory_databases": memory_dbs,
            "curated_memory_files": curated_files[:30],
            "secret_hygiene": "Sensitive files (.env*, *token*, *secret*, *.key, *.pem, PROFILE.json) are strictly filtered out.",
        }

    def get_latest_briefing(self) -> Optional[Dict[str, Any]]:
        """Retrieve the most recent Daily Mission Briefing."""
        from ..briefing.mission_briefing import BriefingManager
        mgr = BriefingManager(workspace_root=self.ws)
        b = mgr.get_latest_briefing()
        return b.to_dict() if b else None

    def list_briefings(self, limit: int = 10) -> List[Dict[str, Any]]:
        """List historical Daily Mission Briefings."""
        from ..briefing.mission_briefing import BriefingManager
        mgr = BriefingManager(workspace_root=self.ws)
        return [b.to_dict() for b in mgr.list_briefings(limit=limit)]

    def generate_briefing(self, generation_type: str = "ON_DEMAND") -> Dict[str, Any]:
        """Generate a new Daily Mission Briefing on-demand (0 LLM tokens, $0 spend)."""
        from ..briefing.mission_briefing import BriefingManager
        mgr = BriefingManager(workspace_root=self.ws)
        b = mgr.generate_briefing(generation_type=generation_type, force=True)
        return b.to_dict()

    def generate_site(
        self,
        brand_name: Optional[str] = None,
        tagline: Optional[str] = None,
        industry: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Trigger autonomous static website generation using MILO's AI worker."""
        from ..site_builder.orchestrator import SiteBuilderOrchestrator
        orch = SiteBuilderOrchestrator(workspace_root=self.ws)
        if brand_name:
            from ..site_builder.models import SiteBuildSpec
            import time
            sid = f"SITE-{brand_name.upper().replace(' ', '_')}-{int(time.time())}"
            spec = SiteBuildSpec(
                site_id=sid,
                brand_name=brand_name,
                tagline=tagline or "Haute Couture & Minimalist Luxury",
                industry=industry or "luxury_fashion",
                description=description or f"Luxury brand showcase for {brand_name}.",
            )
        else:
            spec = orch.create_fashion_demo_spec()
        rec = orch.build_website(spec, start_preview=True, capture_screenshots=True)
        return rec.to_dict()

    def list_sites(self) -> List[Dict[str, Any]]:
        """List all generated site build records."""
        from ..site_builder.orchestrator import SiteBuilderOrchestrator
        orch = SiteBuilderOrchestrator(workspace_root=self.ws)
        return [s.to_dict() for s in orch.list_sites()]

    def get_site(self, site_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a site build record by site_id."""
        from ..site_builder.orchestrator import SiteBuilderOrchestrator
        orch = SiteBuilderOrchestrator(workspace_root=self.ws)
        s = orch.get_site(site_id)
        return s.to_dict() if s else None

    def start_site_preview(self, site_id: str) -> Dict[str, Any]:
        """Ensure preview server is active for a given site without leaking sockets."""
        from ..site_builder.orchestrator import SiteBuilderOrchestrator
        orch = SiteBuilderOrchestrator(workspace_root=self.ws)
        s = orch.get_site(site_id)
        if not s:
            raise FileNotFoundError(f"Site '{site_id}' not found.")
        dist_dir = assert_dev_path_contained(Path(s.output_dir), self.ws)
        if not dist_dir.exists():
            raise FileNotFoundError(f"Site output directory not found at '{dist_dir}'.")
        with self._lock:
            prev_srv = self._active_site_previews.get(site_id)
            if prev_srv is not None and getattr(prev_srv, "port", None):
                return {"site_id": site_id, "preview_url": f"http://127.0.0.1:{prev_srv.port}", "port": prev_srv.port}
            from ..site_builder.preview_server import SitePreviewServer
            srv = SitePreviewServer(root_dir=dist_dir)
            url = srv.start()
            self._active_site_previews[site_id] = srv
            s.preview_url = url
            s.preview_port = srv.port
            orch._save_record(s)
            return {"site_id": site_id, "preview_url": url, "port": srv.port}

    def stop_site_preview(self, site_id: str) -> Dict[str, Any]:
        """Stop an active site preview server cleanly."""
        with self._lock:
            srv = self._active_site_previews.pop(site_id, None)
            if srv is not None:
                try:
                    srv.stop()
                except Exception:
                    pass
            return {"site_id": site_id, "stopped": srv is not None}

    def get_site_quality(self, site_id: str) -> Dict[str, Any]:
        """Retrieve visual quality checklist & client-readiness assessment for a site."""
        from ..site_builder.orchestrator import SiteBuilderOrchestrator
        from ..site_builder.quality_checklist import SiteQualityChecklistEvaluator
        orch = SiteBuilderOrchestrator(workspace_root=self.ws)
        s = orch.get_site(site_id)
        if not s:
            raise FileNotFoundError(f"Site '{site_id}' not found.")
        if s.quality_checklist:
            return s.quality_checklist
        dist_dir = assert_dev_path_contained(Path(s.output_dir), self.ws)
        if dist_dir.exists():
            files = {f.name: f.read_text(encoding="utf-8") for f in dist_dir.glob("*") if f.is_file()}
            chk = SiteQualityChecklistEvaluator().evaluate(files, brand_name=s.brand_name)
            s.quality_checklist = chk
            orch._save_record(s)
            return chk
        return {
            "verdict": "PROTOTYPE_DEMO_ONLY",
            "client_ready": False,
            "verdict_message": "Site output directory not found.",
            "checks": [],
        }

    def get_site_screenshot_path(self, site_id: str, filename: str) -> Optional[Path]:
        """Return contained path to a generated responsive screenshot PNG."""
        from ..paths import assert_dev_path_contained
        from ..site_builder.orchestrator import SiteBuilderOrchestrator
        orch = SiteBuilderOrchestrator(workspace_root=self.ws)
        s = orch.get_site(site_id)
        if not s:
            return None
        safe_name = Path(filename).name
        shot_path = assert_dev_path_contained(self.ws / "data" / "site_builds" / site_id / "screenshots" / safe_name, self.ws)
        return shot_path if shot_path.exists() else None

    def get_bridge_status(self) -> Dict[str, Any]:
        """Return live health and status of the ChatGPT Companion loopback bridge."""
        token_path = self.ws / "memory" / "bridge_token.json"
        token_info: Dict[str, Any] = {
            "configured": False,
            "created_at": None,
            "allowed_extension_id": None,
        }
        if token_path.exists():
            try:
                tdata = json.loads(token_path.read_text(encoding="utf-8"))
                token_info["configured"] = bool(tdata.get("auth_token") or tdata.get("token"))
                token_info["created_at"] = tdata.get("created_at")
                token_info["allowed_extension_id"] = tdata.get(
                    "allowed_extension_id", "phjihmehiheiepdflpkkkbmajoknjknb"
                )
            except Exception:
                pass

        # Socket probe to 127.0.0.1:8765
        is_running = False
        try:
            with socket.create_connection(("127.0.0.1", 8765), timeout=0.15):
                is_running = True
        except Exception:
            is_running = False

        obj_dir = self.ws / "data" / "objectives"
        obj_count = len(list(obj_dir.glob("*.json"))) if obj_dir.exists() else 0

        audit_path = self.ws / "data" / "bridge_audit.jsonl"
        audit_events = 0
        if audit_path.exists():
            try:
                with open(audit_path, "r", encoding="utf-8") as f:
                    audit_events = sum(1 for _ in f)
            except Exception:
                pass

        return {
            "running": is_running,
            "port": 8765,
            "loopback_url": "http://127.0.0.1:8765",
            "token_status": token_info,
            "objectives_count": obj_count,
            "audit_events_count": audit_events,
            "pinned_extension_id": token_info.get("allowed_extension_id") or "phjihmehiheiepdflpkkkbmajoknjknb",
        }

    def list_bridge_objectives(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Return recently submitted bridge objectives with live linked supervisor progress."""
        from ..bridge.supervisor_bridge import query_milestone_progress

        obj_dir = self.ws / "data" / "objectives"
        if not obj_dir.exists():
            return []

        results: List[Dict[str, Any]] = []
        files = sorted(obj_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                obj_id = data.get("objective_id", f.stem)
                clean_id = re.sub(r"[^A-Za-z0-9_-]", "_", obj_id)
                ms_id = f"MS-{clean_id}"

                progress = query_milestone_progress(ms_id, workspace_root=self.ws)
                item: Dict[str, Any] = {
                    "objective_id": obj_id,
                    "title": data.get("title", ""),
                    "category": data.get("category", "AUTONOMOUS_IMPROVEMENT"),
                    "created_at": data.get("created_at"),
                    "conversation_ref": data.get("conversation_ref"),
                    "state": data.get("state", "RECEIVED"),
                    "milestone_id": ms_id,
                    "milestone_progress": progress,
                }
                if progress:
                    item["live_state"] = progress.get("state")
                    item["progress_pct"] = progress.get("progress_percentage", 0)
                    item["active_subtask"] = progress.get("active_subtask")
                    item["completed_subtasks"] = progress.get("completed_subtasks")
                    item["total_subtasks"] = progress.get("total_subtasks")
                    item["summary"] = progress.get("result_summary")
                    item["composer_text"] = progress.get("result_summary")
                results.append(item)
            except Exception:
                continue

        return results

    def get_active_campaign(self) -> Optional[Dict[str, Any]]:
        """Return active autonomous self-development campaign summary if present."""
        try:
            from core.self_dev.campaign import AutonomousDevCampaignController

            ctrl = AutonomousDevCampaignController(self.ws)
            camp = ctrl.get_active_campaign()
            return camp.to_dict() if camp else None
        except Exception as ex:
            logger.debug(f"Error querying active campaign: {ex}")
            return None

    def decide_campaign(self, campaign_id: str, decision: str, notes: Optional[str] = None) -> Dict[str, Any]:
        """Record consolidated founder approval or rejection for a self-dev campaign."""
        from core.self_dev.campaign import AutonomousDevCampaignController

        ctrl = AutonomousDevCampaignController(self.ws)
        camp = ctrl.decide_campaign(campaign_id, decision=decision, founder_notes=notes)
        return camp.to_dict()

    def get_credentials_and_routing_status(self, *, probe_runtime: bool = True) -> Dict[str, Any]:
        """Return safe presence-only credential inventory, host fitness, and live telemetry snapshot."""
        inv = self.credential_store.presence_inventory(probe_runtime=probe_runtime)
        tel = self.provider_telemetry.get_aggregated_snapshot()
        tel_summary = {
            pid: {
                "status": snap.status.value,
                "available": snap.available,
                "in_cooldown": snap.in_cooldown,
                "total_requests": snap.total_requests,
                "success_rate": snap.success_rate,
                "avg_latency_ms": snap.avg_latency_ms,
            }
            for pid, snap in tel.providers.items()
        }
        return {
            **inv,
            "telemetry": tel_summary,
            "onboarding": self.credential_store.format_onboarding_action(inv),
            "routing_policy": self._read_model_routing_config(),
        }

    def onboard_credential(self, *, provider_id: str, api_key: str) -> Dict[str, Any]:
        """Encrypt and persist a provider API key locally via DPAPI without echoing secrets."""
        res = self.credential_store.save_key(provider_id=provider_id, secret_value=api_key)
        self._cred_status_cache = None
        return res

    def evaluate_route(
        self,
        *,
        prompt: str,
        data_classification: Optional[str] = None,
        requires_coding_tools: Optional[bool] = None,
        consequential: bool = False,
        high_risk: bool = False,
        speed_priority: bool = False,
        probe_runtime: bool = True,
    ) -> Dict[str, Any]:
        """Evaluate unified task-aware route selection without making an external AI call."""
        ledger = UsageLedger(ledger_path=str(self.ws / "data" / "council_usage_ledger.jsonl"))
        econ = TokenQuotaEconomy(ledger=ledger)
        cls_enum = DataClassification(data_classification) if data_classification else None
        decision = CapabilityRouter.select_intelligence_route(
            prompt=prompt,
            workspace_root=self.ws,
            requires_coding_tools=requires_coding_tools,
            data_classification=cls_enum,
            consequential=consequential,
            high_risk=high_risk,
            speed_priority=speed_priority,
            economy=econ,
            telemetry=self.provider_telemetry,
            probe_runtime=probe_runtime,
        )
        return decision.to_dict()

