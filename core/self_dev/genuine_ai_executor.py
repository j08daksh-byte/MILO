"""
MILO Core Self-Development — Genuine AI Execution & End-to-End Acceptance Engine.
Part of P0 Autonomous Execution Final Engineering Mission (Workstream 1).

Orchestrates the genuine execution pathway:
GitHub authorized objective -> MILO supervisor -> policy validation -> Antigravity CLI / Model Broker
-> generated artifact -> independent functional verification (Sandbox) -> durable GitHub receipt
-> next eligible authorized objective.

Invariants:
- Fixed allowlist of authorized objectives; arbitrary untrusted prompts rejected fail-closed.
- Clear separation between deterministic synthesis and genuine AI model invocation.
- Mocked provider mode for pre-activation testing explicitly marked is_genuine_ai=False.
- Model quota tracking with strict $0.00 spend invariant (using verified free-tier gemini-4-hydrogen-medium).
- Offline sandbox isolation for generated artifact verification (Windows AppContainer).
- Durable, idempotent continuation mechanism connected to MissionQueueManager.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("milo.self_dev.genuine_ai")

from ..antigravity import AntigravityAdapter
from ..security.executor_sandbox import (
    ExecutorSandbox,
    SandboxExecutionResult,
    SecurityViolationError,
)

# Allowlisted objectives from master roadmap
ALLOWLISTED_OBJECTIVES: Dict[str, Dict[str, Any]] = {
    "AUTODEV-OBJ-001": {
        "title": "Autonomous Task Performance & Latency Telemetry Collector",
        "domain": "autonomous_telemetry",
        "target_files": ["core/self_dev/telemetry_collector.py"],
        "test_files": ["tests/test_telemetry_collector.py"],
        "max_complexity": 2.0,
        "dependencies": ["TASK-ACCEPTANCE-ROUNDTRIP-01"],
        "next_objective_id": "AUTODEV-OBJ-002",
        "hint": "Include TaskPerformanceCollector class with record_metric(task_name: str, latency_ms: float, success: bool) and get_summary() -> dict method.",
    },
    "AUTODEV-OBJ-002": {
        "title": "Bounded Conflict Detector & File Lock Journal for Multi-Objective Pipelines",
        "domain": "pipeline_concurrency",
        "target_files": ["core/self_dev/file_lock_journal.py"],
        "test_files": ["tests/test_file_lock_journal.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-001"],
        "next_objective_id": "AUTODEV-OBJ-003",
        "hint": "Include FileLockJournal class with acquire_lock(file_path: str, task_id: str) -> bool, release_lock(file_path: str, task_id: str) -> bool, and get_conflicts() -> list method.",
    },
    "AUTODEV-OBJ-003": {
        "title": "Autonomous Revision & Self-Correction Engine with Test Failure Recovery",
        "domain": "self_correction",
        "target_files": ["core/self_dev/revision_engine.py"],
        "test_files": ["tests/test_revision_engine.py"],
        "max_complexity": 3.0,
        "dependencies": ["AUTODEV-OBJ-002"],
        "next_objective_id": "AUTODEV-OBJ-004",
        "hint": "Include RevisionEngine class with propose_revision(original_code: str, test_failure_trace: str) -> str, and should_retry(attempt_count: int, max_attempts: int = 2) -> bool method.",
    },
    "AUTODEV-OBJ-004": {
        "title": "Intelligent Token Economy & Free-Tier Context Compaction",
        "domain": "context_compaction",
        "target_files": ["core/economy/context_compactor.py"],
        "test_files": ["tests/test_context_compactor.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-003"],
        "next_objective_id": "AUTODEV-OBJ-005",
        "hint": "Include ContextCompactor class with compact_prompt(prompt: str, max_chars: int = 2000) -> str, and estimate_tokens(text: str) -> int method.",
    },
    "AUTODEV-OBJ-005": {
        "title": "Multi-Model Dialectic Review & Consensus Synthesizer",
        "domain": "consensus_synthesis",
        "target_files": ["core/council/dialectic_synthesizer.py"],
        "test_files": ["tests/test_dialectic_synthesizer.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-004"],
        "next_objective_id": "AUTODEV-OBJ-006",
        "hint": "Include DialecticSynthesizer class with synthesize_reviews(reviews: list) -> dict, and has_consensus(reviews: list, threshold: float = 0.8) -> bool method.",
    },
    "AUTODEV-OBJ-006": {
        "title": "Role-Based Council Orchestrator & Single-vs-Multi Escalator",
        "domain": "council_orchestration",
        "target_files": ["core/council/role_orchestrator.py"],
        "test_files": ["tests/test_role_orchestrator.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-005"],
        "next_objective_id": "AUTODEV-OBJ-007",
        "hint": "Include RoleOrchestrator class with assign_roles(task_complexity: float, attempt: int) -> dict, should_use_multi_model(confidence_score: float, complexity: float) -> bool, and get_assigned_models() -> dict method.",
    },
    "AUTODEV-OBJ-007": {
        "title": "Redundant-Call Cache & Free-Tier Quota Guard",
        "domain": "call_deduplication",
        "target_files": ["core/economy/call_deduplicator.py"],
        "test_files": ["tests/test_call_deduplicator.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-006"],
        "next_objective_id": "AUTODEV-OBJ-008",
        "hint": "Include CallDeduplicator class with build_key(objective_id: str, prompt_hash: str, model_id: str) -> str, is_cached(key: str) -> bool, store_result(key: str, result: dict) -> None, and get_stats() -> dict method.",
    },
    "AUTODEV-OBJ-008": {
        "title": "Council Institutional Memory Bridge",
        "domain": "institutional_memory",
        "target_files": ["core/intelligence/council_memory_bridge.py"],
        "test_files": ["tests/test_council_memory_bridge.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-007"],
        "next_objective_id": "AUTODEV-OBJ-009",
        "hint": "Include CouncilMemoryBridge class with record_outcome(objective_id: str, success: bool, model_used: str, error_hint: str = None) -> None, query_priors(objective_id: str, limit: int = 5) -> list, and get_success_rate(objective_id: str) -> float method.",
    },
    "AUTODEV-OBJ-009": {
        "title": "Provider-Agnostic Free-Tier Multi-Provider Adapters",
        "domain": "multi_provider_adapters",
        "target_files": ["core/council/free_provider_adapters.py"],
        "test_files": ["tests/test_free_provider_adapters.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-008"],
        "next_objective_id": "AUTODEV-OBJ-010",
        "hint": "Include FreeProviderRegistry and FreeProviderAdapter (Groq, Cerebras, OpenRouter :free, Ollama local) with $0.00 spend guard and no hardcoded credentials.",
    },
    "AUTODEV-OBJ-010": {
        "title": "Automatic Dependency & Quota-Aware Roadmap Selector",
        "domain": "roadmap_selection",
        "target_files": ["core/self_dev/roadmap_selector.py"],
        "test_files": ["tests/test_roadmap_selector.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-009"],
        "next_objective_id": "AUTODEV-OBJ-011",
        "hint": "Include RoadmapSelector class with select_next_eligible(allowlist, journal, approved_scope) -> Optional[str] skipping verified objectives and respecting governance locks.",
    },
    "AUTODEV-OBJ-011": {
        "title": "Quota Exhaustion Checkpoint & Auto-Resume Controller",
        "domain": "quota_recovery",
        "target_files": ["core/economy/quota_recovery_controller.py"],
        "test_files": ["tests/test_quota_recovery_controller.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-010"],
        "next_objective_id": "AUTODEV-OBJ-012",
        "hint": "Include QuotaRecoveryController with checkpoint_on_exhaustion(), can_auto_resume(), and cooldown tracking without retry storms.",
    },
    "AUTODEV-OBJ-012": {
        "title": "Independent Multi-Provider Consensus & Empirical Verifier",
        "domain": "independent_consensus",
        "target_files": ["core/council/independent_consensus_verifier.py"],
        "test_files": ["tests/test_independent_consensus_verifier.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-011"],
        "next_objective_id": "AUTODEV-OBJ-013",
        "hint": "Include IndependentConsensusVerifier enforcing distinct provider families and empirical sandbox test supremacy.",
    },
    "AUTODEV-OBJ-013": {
        "title": "24-Hour Unattended Campaign Scheduler & Resource Watchdog",
        "domain": "unattended_operations",
        "target_files": ["core/self_dev/unattended_campaign_runner.py"],
        "test_files": ["tests/test_unattended_campaign_runner.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-012"],
        "next_objective_id": "AUTODEV-OBJ-014",
        "hint": "Include UnattendedCampaignRunner enforcing 24h wall-clock cap, $0.00 spend limit, and memory/retry bounds.",
    },
    "AUTODEV-OBJ-014": {
        "title": "Automatic Task Decomposition & Dependency Subtask Bridge",
        "domain": "task_decomposition",
        "target_files": ["core/self_dev/task_decomposer_bridge.py"],
        "test_files": ["tests/test_task_decomposer_bridge.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-013"],
        "next_objective_id": "AUTODEV-OBJ-015",
        "hint": "Include TaskDecomposerBridge decomposing allowlisted objectives into dependency-ordered verifiable subtasks.",
    },
    "AUTODEV-OBJ-015": {
        "title": "Multi-Provider Quota & Health Telemetry Aggregator",
        "domain": "provider_telemetry",
        "target_files": ["core/economy/provider_quota_telemetry.py"],
        "test_files": ["tests/test_provider_quota_telemetry.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-014"],
        "next_objective_id": "AUTODEV-OBJ-016",
        "hint": "Include ProviderQuotaTelemetry aggregating rolling quota, cooldowns, and provider health snapshots.",
    },
    "AUTODEV-OBJ-016": {
        "title": "Continuous Empirical Acceptance & Drift Gate",
        "domain": "continuous_acceptance",
        "target_files": ["core/self_dev/continuous_acceptance_gate.py"],
        "test_files": ["tests/test_continuous_acceptance_gate.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-015"],
        "next_objective_id": "AUTODEV-OBJ-017",
        "hint": "Include ContinuousAcceptanceGate verifying deliverable scope, governance immutability, and zero-spend invariants.",
    },
    "AUTODEV-OBJ-017": {
        "title": "Daily Habit & Deep-Work Streak Tracker",
        "domain": "personal_companion",
        "target_files": ["core/assistant/daily_habit_tracker.py"],
        "test_files": ["tests/test_daily_habit_tracker.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-016"],
        "next_objective_id": "AUTODEV-OBJ-018",
        "hint": "Include DailyHabitTracker class persisting local habit check-ins, focus blocks, and streak summaries in JSON.",
    },
    "AUTODEV-OBJ-018": {
        "title": "Local Personal Knowledge & Note Search Vault",
        "domain": "personal_companion",
        "target_files": ["core/assistant/personal_knowledge_vault.py"],
        "test_files": ["tests/test_personal_knowledge_vault.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-017"],
        "next_objective_id": "AUTODEV-OBJ-019",
        "hint": "Include PersonalKnowledgeVault class indexing local markdown/JSON notes with fast tag and keyword search.",
    },
    "AUTODEV-OBJ-019": {
        "title": "Founder Decision & Outcome Retrospective Journal",
        "domain": "personal_companion",
        "target_files": ["core/assistant/decision_journal.py"],
        "test_files": ["tests/test_decision_journal.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-018"],
        "next_objective_id": "AUTODEV-OBJ-020",
        "hint": "Include DecisionJournal class recording decisions, rationale, follow-up dates, and outcome retrospectives.",
    },
    "AUTODEV-OBJ-020": {
        "title": "Unified Morning & Evening Companion Digest Builder",
        "domain": "personal_companion",
        "target_files": ["core/assistant/companion_digest_builder.py"],
        "test_files": ["tests/test_companion_digest_builder.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-019"],
        "next_objective_id": "AUTODEV-OBJ-021",
        "hint": "Include CompanionDigestBuilder combining habits, knowledge highlights, decision follow-ups, and health into one concise briefing.",
    },
    "AUTODEV-OBJ-021": {
        "title": "Adaptive Study & Spaced-Repetition Planner",
        "domain": "personal_companion",
        "target_files": ["core/assistant/study_session_planner.py"],
        "test_files": ["tests/test_study_session_planner.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-020"],
        "next_objective_id": "AUTODEV-OBJ-022",
        "hint": "Include StudySessionPlanner scheduling spaced-repetition review items and focus study blocks in JSON.",
    },
    "AUTODEV-OBJ-022": {
        "title": "Context-Aware Reminder & Priority Nudge Engine",
        "domain": "personal_companion",
        "target_files": ["core/assistant/proactive_reminder_engine.py"],
        "test_files": ["tests/test_proactive_reminder_engine.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-021"],
        "next_objective_id": "AUTODEV-OBJ-023",
        "hint": "Include ProactiveReminderEngine ranking due reminders, study reviews, and decision follow-ups.",
    },
    "AUTODEV-OBJ-023": {
        "title": "Energy & Deep-Work Daily Schedule Optimizer",
        "domain": "personal_companion",
        "target_files": ["core/assistant/daily_schedule_optimizer.py"],
        "test_files": ["tests/test_daily_schedule_optimizer.py"],
        "max_complexity": 2.0,
        "dependencies": ["AUTODEV-OBJ-022"],
        "next_objective_id": "AUTODEV-OBJ-024",
        "hint": "Include DailyScheduleOptimizer allocating deep-work and study blocks around fixed commitments.",
    },
    "AUTODEV-OBJ-024": {
        "title": "End-to-End Companion Workflow & Privacy Boundary Runner",
        "domain": "personal_companion",
        "target_files": ["core/assistant/companion_workflow_runner.py"],
        "test_files": ["tests/test_companion_workflow_runner.py"],
        "max_complexity": 2.5,
        "dependencies": ["AUTODEV-OBJ-023"],
        "next_objective_id": None,
        "hint": "Include CompanionWorkflowRunner coordinating study, reminders, schedule, and privacy namespace isolation.",
    },
    "TASK-ACCEPTANCE-ROUNDTRIP-01": {
        "title": "[MILO-TASK] AUTONOMOUS_ROUNDTRIP_01: Automated Project Health Metric Dashboard with Visual Proofs",
        "domain": "health_telemetry_dashboard",
        "target_files": ["core/telemetry/health_dashboard.py"],
        "test_files": ["tests/test_health_dashboard.py"],
        "max_complexity": 2.0,
        "dependencies": [],
        "next_objective_id": "AUTODEV-OBJ-001",
        "hint": "Include ProjectHealthMetrics dataclass with fields (working_set_mb: float, healthy: bool, active_soak: bool) and to_summary() -> dict method.",
    },
    "MILO-FIX-001": {
        "title": "Correct duplicate reminder presentation, synthetic record contamination and past-time scheduling",
        "domain": "companion_reliability",
        "target_files": ["core/assistant/reminder_manager.py", "core/control_room/chat_service.py"],
        "test_files": ["tests/test_milo_fix_001_reminders.py"],
        "patch_mode": "isolated_candidate",
        "max_complexity": 2.5,
        "dependencies": [],
        "next_objective_id": "MILO-FIX-002",
        "hint": "Deduplicate reminders by normalized title/deadline, filter synthetic records, and guard past-time scheduling cleanly.",
    },
    "MILO-FIX-002": {
        "title": "Improve natural conversational intent recognition and grounded personal responses",
        "domain": "companion_intelligence",
        "target_files": ["core/control_room/chat_service.py"],
        "test_files": ["tests/test_milo_fix_002_intent_grounding.py"],
        "patch_mode": "isolated_candidate",
        "max_complexity": 2.5,
        "dependencies": ["MILO-FIX-001"],
        "next_objective_id": "MILO-FIX-003",
        "hint": "Improve conversational EN/Hinglish intent routing and factual personal grounding strictly from stored records.",
    },
    "MILO-FIX-003": {
        "title": "Eliminate unnecessary founder intervention in the existing development pipeline",
        "domain": "autonomous_pipeline_efficiency",
        "target_files": ["core/self_dev/goal_intake.py", "core/self_dev/mission_queue.py"],
        "test_files": ["tests/test_milo_fix_003_pipeline_intervention.py"],
        "patch_mode": "isolated_candidate",
        "max_complexity": 2.5,
        "dependencies": ["MILO-FIX-002"],
        "next_objective_id": None,
        "hint": "Ensure preauthorized milestones flow continuously through sandbox verification and pause only once at the final candidate gate.",
    },
}

FOUNDER_AUTHORIZATION_KEYWORD = "AUTHORIZED_BY_FOUNDER_DAKSH"  # Disallowed as live authorization substitute


def _snapshot_workspace_code_hashes(root: Path) -> Dict[str, str]:
    """Compute SHA-256 hashes of protected code/test/script/config files under `root`."""
    hashes: Dict[str, str] = {}
    for folder in ("core", "tests", "scripts", "config"):
        base = root / folder
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or f.suffix == ".pyc":
                continue
            rel = str(f.relative_to(root)).replace("\\", "/")
            hashes[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
    return hashes


def verify_cli_tool_denial_log(
    log_path: Path,
    expected_model: str,
    require_read_file_denied: bool = True,
) -> Dict[str, Any]:
    """
    Fail-closed verification of actual `agy.exe` CLI permission enforcement log.
    Proves user shared allow=66 permissions were overridden with empty allow list,
    explicit deny rules, request-review toolPermission, plan mode, and terminal sandbox.
    """
    if not log_path.exists():
        raise PermissionError(f"Enforceable CLI permission log missing at '{log_path}'.")
    text = log_path.read_text(encoding="utf-8", errors="replace")

    required_markers = {
        "empty_allow": "Allow:[]",
        "deny_command": "command(*)",
        "deny_write": "write_file(*)",
        "deny_read_url": "read_url(*)",
        "deny_exec_url": "execute_url(*)",
        "tool_permission_restricted": "toolPermission=request-review",
        "plan_mode": "Print mode: applying agent mode plan",
        "terminal_sandbox": "Print mode: enabling terminal sandbox",
        "slash_disabled": "Print mode: slash command expansion disabled",
        "expected_model": expected_model,
    }
    if require_read_file_denied:
        required_markers["deny_read_file"] = "read_file(*)"

    missing = [name for name, needle in required_markers.items() if needle not in text]
    if "toolPermission=always-proceed" in text:
        missing.append("overrode_always_proceed_detected")
    if missing:
        raise PermissionError(
            f"CLI tool denial verification failed (fail-closed): missing/invalid={missing}"
        )

    return {
        "verified": True,
        "log_path": str(log_path),
        "tool_permission": "request-review",
        "mode": "plan",
        "terminal_sandbox": True,
        "slash_commands_disabled": True,
        "allow_rules": [],
        "deny_rules": [
            "command(*)",
            "write_file(*)",
            "read_url(*)",
            "execute_url(*)",
            *(["read_file(*)"] if require_read_file_denied else []),
        ],
    }


class UntrustedPromptRejectedError(PermissionError):
    """Raised when an incoming objective prompt is not in the authorized allowlist."""


class ModelQuotaExhaustedError(RuntimeError):
    """Raised when model spending exceeds the $0.00 free-first threshold."""


@dataclass
class ModelExecutionTelemetry:
    is_genuine_ai: bool
    model_name: str
    provider_mode: str  # "MOCKED_PRE_ACTIVATION" | "LIVE_ANTIGRAVITY_CLI"
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    duration_seconds: float
    invoked_at: str
    cli_permission_audit: Dict[str, Any] = field(default_factory=dict)
    cli_log_path: Optional[str] = None
    coding_origin: str = "MOCKED_PRE_ACTIVATION"  # "GENUINE_AUTONOMOUS_CLI" | "MOCKED_PRE_ACTIVATION" | "CACHED_REPLAY" | "IDE_AUTHORED"
    is_cached_replay: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AcceptanceExecutionReceipt:
    receipt_id: str
    objective_id: str
    task_id: str
    title: str
    author: str
    status: str  # "VERIFIED_SUCCESS", "FAILED_VERIFICATION", "REJECTED_UNTRUSTED"
    model_telemetry: ModelExecutionTelemetry
    sandbox_results: Dict[str, Any]
    deliverable_files: List[Dict[str, Any]]
    durable_receipt_path: str
    next_eligible_objective_id: Optional[str] = None
    staging_info: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d


class GenuineAIExecutor:
    """
    Executes authorized development objectives through genuine model prompts,
    enforcing allowlists, sandbox verification, and durable receipt generation.
    """

    def __init__(
        self,
        workspace_root: Path,
        mock_provider: bool = False,
        max_spend_usd: float = 0.0,
        custom_patch_provider: Optional[Callable[[str, Dict[str, Any], str], Tuple[Dict[str, str], ModelExecutionTelemetry]]] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.mock_provider = mock_provider
        self.max_spend_usd = max_spend_usd
        self._custom_patch_provider = custom_patch_provider if mock_provider else None
        self.sandbox = ExecutorSandbox(self.workspace_root)
        # Strictly separate simulated pre-activation storage from genuine live execution storage
        self.receipts_dir = self.workspace_root / "data" / "autonomous_dev" / (
            "simulated_receipts" if mock_provider else "receipts"
        )
        self.receipts_dir.mkdir(parents=True, exist_ok=True)
        self.journal_path = self.workspace_root / "data" / "autonomous_dev" / (
            "simulated_continuation_journal.json" if mock_provider else "continuation_journal.json"
        )
        self.cli_logs_dir = self.workspace_root / "data" / "autonomous_dev" / "cli_logs"
        self.cli_logs_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoints_dir = self.workspace_root / "data" / "autonomous_dev" / "checkpoints"
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        self.total_spend_usd = 0.0
        self._last_cli_audit: Dict[str, Any] = {}
        self._last_cli_log_path: Optional[str] = None

    @staticmethod
    def validate_cryptographic_auth_context(
        auth_context: Optional[Dict[str, Any]],
        authorization_token: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Verify a cryptographic authorization proof returned by FounderAuthorizationValidator.
        Explicitly rejects static authorization keywords as substitutes.
        """
        if authorization_token and str(authorization_token).strip().upper() in (
            FOUNDER_AUTHORIZATION_KEYWORD,
            "AUTHORIZED_BY_FOUNDER",
        ):
            return False, (
                "Static authorization keyword rejected. Valid cryptographic FounderAuthorizationValidator "
                "approval bound to candidate manifest, nonce, expiry, and local confirmation is mandatory."
            )
        if not isinstance(auth_context, dict) or not auth_context.get("authorized"):
            return False, "Missing verified cryptographic FounderAuthorizationValidator record."
        if auth_context.get("founder_identity") != "j08daksh-byte":
            return False, "Cryptographic auth founder_identity mismatch."
        from .founder_auth import PERMITTED_ACTIONS
        permitted_action = auth_context.get("permitted_action")
        if permitted_action not in PERMITTED_ACTIONS:
            return False, f"Cryptographic auth permitted_action '{permitted_action}' not in {sorted(PERMITTED_ACTIONS)}."
        if permitted_action == "CAMPAIGN_ACTIVATION" and (
            not auth_context.get("approved_objective_ids") or not auth_context.get("campaign_id")
        ):
            return False, "Cryptographic CAMPAIGN_ACTIVATION auth missing bound approved_objective_ids or campaign_id."
        if float(auth_context.get("financial_expenditure_usd", 0.0)) > 0.0:
            return False, "Cryptographic auth non-zero financial_expenditure_usd rejected under $0.00 baseline."
        digest = str(auth_context.get("manifest_digest_sha256") or "").strip()
        if len(digest) != 64:
            return False, "Cryptographic auth missing 64-char manifest_digest_sha256."
        nonce = str(auth_context.get("nonce") or "").strip()
        if len(nonce) < 16:
            return False, "Cryptographic auth missing valid single-use nonce."
        if not auth_context.get("verified_at"):
            return False, "Cryptographic auth missing verified_at timestamp."
        if auth_context.get("verification_method") != "CRYPTOGRAPHIC_MANIFEST_NONCE_LOCAL_CONFIRMATION":
            return False, "Cryptographic auth missing verified cryptographic method marker."
        return True, "CRYPTOGRAPHIC_AUTH_VERIFIED"

    @staticmethod
    def _is_live_entry_verified(entry: Any) -> bool:
        """Return True ONLY if journal entry represents a genuine live AI verified execution."""
        if not isinstance(entry, dict):
            return False
        return (
            entry.get("status") in ("VERIFIED_SUCCESS", "CHAIN_COMPLETED")
            and entry.get("is_genuine_ai") is True
            and entry.get("provider_mode") == "LIVE_ANTIGRAVITY_CLI"
        )

    def validate_objective_authorization(
        self,
        objective_id: str,
        author: str,
        authorization_token: Optional[str] = None,
        auth_context: Optional[Dict[str, Any]] = None,
        approved_objective_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Validates that the objective is allowlisted, sender is authorized,
        governance boundary is not violated, and in live mode a genuine
        cryptographic authorization proof is present.
        """
        if author not in ("j08daksh-byte", "MILO-SUPERVISOR"):
            raise UntrustedPromptRejectedError(f"Unauthorized task author: '{author}'. Only allowlisted users permitted.")

        if objective_id not in ALLOWLISTED_OBJECTIVES:
            raise UntrustedPromptRejectedError(
                f"Objective '{objective_id}' rejected: Not in allowlisted roadmap objectives. Arbitrary prompts blocked."
            )

        # Governance immutability guard: reject any objective targeting governance/security files
        spec = ALLOWLISTED_OBJECTIVES[objective_id]
        from .founder_auth import validate_objective_governance_boundary
        validate_objective_governance_boundary(spec.get("target_files", []))

        # Scoped campaign authorization: enforce explicit approved_objective_ids or auth_context bound scope
        effective_scope = approved_objective_ids
        if effective_scope is None and isinstance(auth_context, dict):
            effective_scope = auth_context.get("approved_objective_ids")
        if effective_scope is not None and objective_id not in effective_scope:
            raise UntrustedPromptRejectedError(
                f"Objective '{objective_id}' rejected: Not in campaign-scoped approved_objective_ids."
            )

        if not self.mock_provider:
            ok, reason = self.validate_cryptographic_auth_context(auth_context, authorization_token)
            if not ok:
                raise UntrustedPromptRejectedError(reason)

        return spec

    @staticmethod
    def _extract_code_test_payload(raw_resp: str) -> Dict[str, str]:
        """Extract and validate a JSON object containing non-empty 'code' and 'test' strings."""
        clean_str = (raw_resp or "").strip()
        if not clean_str:
            raise ValueError("Empty response received from Antigravity model.")

        candidates: List[str] = [clean_str]
        for fence_match in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", clean_str, re.IGNORECASE):
            candidates.insert(0, fence_match.group(1).strip())

        decoder = json.JSONDecoder()
        for cand in candidates:
            if not cand:
                continue
            try:
                parsed = json.loads(cand)
                if isinstance(parsed, dict) and isinstance(parsed.get("code"), str) and isinstance(parsed.get("test"), str):
                    if parsed["code"].strip() and parsed["test"].strip():
                        return {"code": parsed["code"].strip(), "test": parsed["test"].strip()}
            except Exception:
                pass

            for idx, ch in enumerate(cand):
                if ch != "{":
                    continue
                try:
                    parsed, _ = decoder.raw_decode(cand[idx:])
                    if isinstance(parsed, dict) and isinstance(parsed.get("code"), str) and isinstance(parsed.get("test"), str):
                        if parsed["code"].strip() and parsed["test"].strip():
                            return {"code": parsed["code"].strip(), "test": parsed["test"].strip()}
                except Exception:
                    continue

        raise ValueError(f"Failed to parse valid code/test JSON from model response: {clean_str[:300]}")

    def _invoke_antigravity_cli(
        self,
        prompt: str,
        model: str = "gemini-4-hydrogen-medium",
        timeout_seconds: float = 180.0,
        response_validator: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Tuple[Dict[str, Any], float, str]:
        """
        Invoke local Antigravity CLI binary under enforceable DOCUMENTATION_ONLY controls:
        - --mode plan --sandbox --disable-slash-commands
        - --settings <ephemeral_readonly_json> denying command(*), write_file(*),
          read_url(*), execute_url(*), and read_file(*), and overriding toolPermission=request-review
        - --log-file verification (fail-closed)
        - Pre/post workspace code hash immutability verification
        """
        agy_bin = shutil.which("agy") or r"C:\Users\j08da\AppData\Local\agy\bin\agy.EXE"
        if not Path(agy_bin).exists():
            raise RuntimeError(f"Antigravity CLI binary not found at '{agy_bin}'.")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
        cli_cwd = self.workspace_root
        adapter = AntigravityAdapter(cli_path=str(agy_bin), default_workspace=str(cli_cwd))

        # Respect requested verified free-tier model first; fall back cleanly across Gemini 4 Hydrogen tiers
        candidate_models = list(
            dict.fromkeys([model or "gemini-4-hydrogen-medium", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-low"])
        )
        tool_denial_re = re.compile(
            r"(tool\s+(?:execution|call|approval)\s+(?:denied|rejected|blocked)|permission\s+denied|requires\s+user\s+approval|user\s+denied\s+tool)",
            re.IGNORECASE,
        )

        last_err: Optional[Exception] = None
        for candidate in candidate_models:
            stamp_ms = int(time.time() * 1000)
            cli_log_path = self.cli_logs_dir / f"agy_cli_{candidate}_{stamp_ms}.agy.log"
            effort_map = {
                "gemini-4-hydrogen-low": "low",
                "gemini-4-hydrogen-medium": "medium",
                "gemini-4-hydrogen-high": "high",
                "gemini-4-hydrogen-xhigh": "xhigh",
            }
            cmd, temp_settings_path, chosen_model = adapter._build_command(
                prompt=prompt,
                model=candidate,
                effort=None if candidate.startswith("gemini-4-hydrogen-") else effort_map.get(candidate, "medium"),
                disable_slash_commands=True,
                dangerously_skip_permissions=False,
                execution_policy="DOCUMENTATION_ONLY",
                log_file=str(cli_log_path),
                working_dir=str(cli_cwd),
            )
            pre_hashes = _snapshot_workspace_code_hashes(cli_cwd)
            t0 = time.perf_counter()
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(cli_cwd),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    timeout=timeout_seconds,
                    creationflags=creationflags,
                )
                duration = time.perf_counter() - t0
                post_hashes = _snapshot_workspace_code_hashes(cli_cwd)
                changed = [k for k in set(pre_hashes) | set(post_hashes) if pre_hashes.get(k) != post_hashes.get(k)]
                if changed:
                    raise PermissionError(
                        f"Enforceable confinement breach: CLI mutated protected files during diff synthesis: {changed}"
                    )

                if proc.returncode != 0:
                    err_msg = (proc.stderr or "").strip() or (proc.stdout or "").strip()
                    logger.warning(f"Antigravity CLI with model {chosen_model} returned rc {proc.returncode}: {err_msg}")
                    last_err = RuntimeError(f"Antigravity CLI invocation failed ({chosen_model}, rc {proc.returncode}): {err_msg}")
                    continue

                audit = verify_cli_tool_denial_log(
                    cli_log_path,
                    expected_model=chosen_model or candidate,
                    require_read_file_denied=True,
                )
                self._last_cli_audit = audit
                self._last_cli_log_path = str(cli_log_path)

                data = json.loads(proc.stdout)
                if data.get("status") == "ERROR":
                    err_msg = (proc.stderr or "").strip() or str(data.get("response", "Unknown error"))
                    last_err = RuntimeError(f"Antigravity model execution error ({chosen_model}): {err_msg}")
                    continue

                combined_out = f"{proc.stderr or ''}\n{data.get('response') or ''}"
                if tool_denial_re.search(combined_out):
                    raise PermissionError(
                        f"CLI reported tool call/denial attempt during DOCUMENTATION_ONLY run: {combined_out[:300]}"
                    )

                if response_validator is not None:
                    try:
                        response_validator(data)
                    except Exception as val_err:
                        diag_path = self.cli_logs_dir / f"agy_cli_{candidate}_{stamp_ms}_invalid_response.json"
                        self._atomic_write_json(
                            diag_path,
                            {
                                "model": chosen_model or candidate,
                                "error": str(val_err),
                                "cli_status": data.get("status"),
                                "num_turns": data.get("num_turns"),
                                "response_excerpt": str(data.get("response") or "")[:1500],
                                "stderr_excerpt": str(proc.stderr or "")[:500],
                            },
                        )
                        logger.warning(f"Model {candidate} response validation failed ({val_err}); saved diagnostic '{diag_path.name}'.")
                        last_err = val_err
                        continue

                return data, duration, chosen_model or candidate
            except PermissionError:
                raise
            except (subprocess.TimeoutExpired, Exception) as e:
                logger.warning(f"Antigravity CLI with model {candidate} failed: {e}")
                last_err = e
                continue
            finally:
                AntigravityAdapter._unlink_quietly(temp_settings_path)

        raise RuntimeError(f"All Antigravity model candidates failed. Last error: {last_err}")

    def _inspect_relevant_code(self, spec: Dict[str, Any], *, max_chars_per_file: int = 1600) -> str:
        """Read bounded read-only AST excerpts of relevant target & test files for grounded patching."""
        try:
            from .goal_intake import _extract_bounded_python_blocks
        except Exception:
            _extract_bounded_python_blocks = None  # type: ignore[assignment]

        keywords = [
            w for w in re.findall(r"[A-Za-z_]{3,}", f"{spec.get('title', '')} {spec.get('hint', '')}")
        ][:12]
        snippets: List[str] = []
        for rel in list(spec.get("target_files") or []) + list(spec.get("test_files") or []):
            p = (self.workspace_root / rel).resolve()
            self.sandbox.validate_file_access(p, is_write=False)
            if not p.is_file():
                continue
            raw = p.read_text(encoding="utf-8", errors="replace")
            if _extract_bounded_python_blocks is not None and p.suffix == ".py":
                excerpt = _extract_bounded_python_blocks(raw, keywords, max_chars_per_file)
            else:
                excerpt = raw[:max_chars_per_file]
            snippets.append(f"# --- {rel} ---\n{excerpt}")
        return "\n\n".join(snippets)[:3600]

    def invoke_model_for_objective(
        self,
        objective_id: str,
        spec: Dict[str, Any],
        prompt_override: Optional[str] = None,
    ) -> Tuple[Dict[str, str], ModelExecutionTelemetry]:
        """
        Invokes model (or mocked provider in pre-activation test mode) to generate code and tests.
        Returns generated file mapping (rel_path/diff -> content) and execution telemetry.
        """
        t0 = time.perf_counter()
        now_iso = datetime.now(timezone.utc).isoformat()
        inspected_context = self._inspect_relevant_code(spec)

        if self.mock_provider:
            if self._custom_patch_provider is not None:
                return self._custom_patch_provider(objective_id, spec, inspected_context)
            # Mocked provider for pre-activation testing (consumes 0 live quota)
            if objective_id == "TASK-ACCEPTANCE-ROUNDTRIP-01":
                code_content = (
                    '"""Automated Project Health Metric Dashboard with Visual Proofs."""\n\n'
                    'from dataclasses import dataclass\n'
                    'from typing import Dict, Any\n\n'
                    '@dataclass\n'
                    'class ProjectHealthMetrics:\n'
                    '    working_set_mb: float\n'
                    '    healthy: bool\n'
                    '    active_soak: bool\n\n'
                    '    def to_summary(self) -> Dict[str, Any]:\n'
                    '        return {"ram_mb": self.working_set_mb, "healthy": self.healthy, "soak": self.active_soak}\n'
                )
                test_content = (
                    'import pytest\n'
                    'from core.telemetry.health_dashboard import ProjectHealthMetrics\n\n'
                    'def test_health_metrics_summary():\n'
                    '    m = ProjectHealthMetrics(working_set_mb=33.7, healthy=True, active_soak=True)\n'
                    '    s = m.to_summary()\n'
                    '    assert s["ram_mb"] == 33.7\n'
                    '    assert s["healthy"] is True\n'
                    '    assert s["soak"] is True\n'
                )
            elif objective_id == "AUTODEV-OBJ-001":
                code_content = (
                    '"""Autonomous Task Performance & Latency Telemetry Collector."""\n\n'
                    'from typing import Dict, Any, List\n\n'
                    'class TaskPerformanceCollector:\n'
                    '    def __init__(self):\n'
                    '        self.durations: List[float] = []\n\n'
                    '    def record_task_duration(self, task_id: str, duration_s: float) -> None:\n'
                    '        self.durations.append(float(duration_s))\n\n'
                    '    def get_stats(self) -> Dict[str, Any]:\n'
                    '        if not self.durations:\n'
                    '            return {"total_tasks": 0, "mean_duration_s": 0.0, "max_duration_s": 0.0}\n'
                    '        return {\n'
                    '            "total_tasks": len(self.durations),\n'
                    '            "mean_duration_s": round(sum(self.durations) / len(self.durations), 3),\n'
                    '            "max_duration_s": round(max(self.durations), 3),\n'
                    '        }\n'
                )
                test_content = (
                    'import pytest\n'
                    'from core.self_dev.telemetry_collector import TaskPerformanceCollector\n\n'
                    'def test_collector_stats():\n'
                    '    c = TaskPerformanceCollector()\n'
                    '    assert c.get_stats()["total_tasks"] == 0\n'
                    '    c.record_task_duration("T1", 1.5)\n'
                    '    c.record_task_duration("T2", 2.5)\n'
                    '    s = c.get_stats()\n'
                    '    assert s["total_tasks"] == 2\n'
                    '    assert s["mean_duration_s"] == 2.0\n'
                    '    assert s["max_duration_s"] == 2.5\n'
                )
            elif objective_id == "AUTODEV-OBJ-002":
                code_content = (
                    '"""Bounded Conflict Detector & File Lock Journal for Multi-Objective Pipelines."""\n\n'
                    'from __future__ import annotations\n'
                    'import time\n'
                    'from dataclasses import asdict, dataclass\n'
                    'from typing import Any, Dict, List, Optional\n\n'
                    '@dataclass\n'
                    'class FileLockEntry:\n'
                    '    file_path: str\n'
                    '    task_id: str\n'
                    '    acquired_at: float\n'
                    '    timeout_seconds: float = 300.0\n\n'
                    '    def is_expired(self) -> bool:\n'
                    '        return (time.time() - self.acquired_at) > self.timeout_seconds\n\n'
                    '    def to_dict(self) -> Dict[str, Any]:\n'
                    '        return asdict(self)\n\n'
                    'class FileLockJournal:\n'
                    '    def __init__(self):\n'
                    '        self._locks: Dict[str, FileLockEntry] = {}\n\n'
                    '    def acquire_lock(self, file_path: str, task_id: str, timeout_seconds: float = 300.0) -> bool:\n'
                    '        norm = file_path.replace("\\\\", "/").lower()\n'
                    '        now = time.time()\n'
                    '        if norm in self._locks:\n'
                    '            existing = self._locks[norm]\n'
                    '            if not existing.is_expired() and existing.task_id != task_id:\n'
                    '                return False\n'
                    '        self._locks[norm] = FileLockEntry(file_path=norm, task_id=task_id, acquired_at=now, timeout_seconds=timeout_seconds)\n'
                    '        return True\n\n'
                    '    def release_lock(self, file_path: str, task_id: str) -> bool:\n'
                    '        norm = file_path.replace("\\\\", "/").lower()\n'
                    '        if norm in self._locks and self._locks[norm].task_id == task_id:\n'
                    '            del self._locks[norm]\n'
                    '            return True\n'
                    '        return False\n\n'
                    '    def get_conflicts(self) -> List[Dict[str, Any]]:\n'
                    '        return [entry.to_dict() for entry in self._locks.values() if not entry.is_expired()]\n\n'
                    '    def is_locked(self, file_path: str) -> bool:\n'
                    '        norm = file_path.replace("\\\\", "/").lower()\n'
                    '        if norm in self._locks:\n'
                    '            return not self._locks[norm].is_expired()\n'
                    '        return False\n'
                )
                test_content = (
                    'import pytest\n'
                    'from core.self_dev.file_lock_journal import FileLockJournal\n\n'
                    'def test_file_lock_journal():\n'
                    '    j = FileLockJournal()\n'
                    '    assert j.acquire_lock("core/site_builder/models.py", "TASK-1") is True\n'
                    '    assert j.is_locked("core/site_builder/models.py") is True\n'
                    '    assert j.acquire_lock("core/site_builder/models.py", "TASK-2") is False\n'
                    '    assert j.release_lock("core/site_builder/models.py", "TASK-1") is True\n'
                    '    assert j.is_locked("core/site_builder/models.py") is False\n'
                )
            elif objective_id == "AUTODEV-OBJ-003":
                code_content = (
                    '"""Autonomous Revision & Self-Correction Engine with Test Failure Recovery."""\n\n'
                    'from __future__ import annotations\n'
                    'from dataclasses import asdict, dataclass, field\n'
                    'from datetime import datetime, timezone\n'
                    'from typing import Any, Dict, List, Optional\n\n'
                    '@dataclass\n'
                    'class RevisionAttempt:\n'
                    '    attempt_number: int\n'
                    '    test_failure_trace: str\n'
                    '    proposed_revision: str\n'
                    '    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())\n\n'
                    'class RevisionEngine:\n'
                    '    def __init__(self, max_retries: int = 2):\n'
                    '        self.max_retries = max_retries\n'
                    '        self.history: List[RevisionAttempt] = []\n\n'
                    '    def should_retry(self, attempt_count: int, max_attempts: Optional[int] = None) -> bool:\n'
                    '        limit = max_attempts if max_attempts is not None else self.max_retries\n'
                    '        return attempt_count < limit\n\n'
                    '    def propose_revision(self, original_code: str, test_failure_trace: str) -> str:\n'
                    '        attempt_num = len(self.history) + 1\n'
                    '        summary = test_failure_trace.strip().split("\\n")[-1] if test_failure_trace else "Test assertion failed"\n'
                    '        revised = f"# Autonomous revision attempt {attempt_num} addressing: {summary}\\n" + original_code\n'
                    '        self.history.append(RevisionAttempt(attempt_number=attempt_num, test_failure_trace=test_failure_trace, proposed_revision=revised))\n'
                    '        return revised\n\n'
                    '    def get_revision_summary(self) -> Dict[str, Any]:\n'
                    '        return {"total_attempts": len(self.history), "max_retries": self.max_retries}\n'
                )
                test_content = (
                    'import pytest\n'
                    'from core.self_dev.revision_engine import RevisionEngine\n\n'
                    'def test_revision_engine():\n'
                    '    eng = RevisionEngine(max_retries=2)\n'
                    '    assert eng.should_retry(0) is True\n'
                    '    assert eng.should_retry(1) is True\n'
                    '    assert eng.should_retry(2) is False\n'
                    '    rev = eng.propose_revision("def add(a, b): return a + b", "AssertionError")\n'
                    '    assert "Autonomous revision attempt 1" in rev\n'
                    '    assert eng.get_revision_summary()["total_attempts"] == 1\n'
                )
            elif objective_id == "AUTODEV-OBJ-004":
                code_content = (
                    '"""Intelligent Token Economy & Free-Tier Context Compaction."""\n\n'
                    'from __future__ import annotations\n'
                    'import re\n'
                    'from typing import Any, Dict, List, Optional\n\n'
                    'class ContextCompactor:\n'
                    '    def __init__(self, max_chars: int = 2000):\n'
                    '        self.max_chars = max_chars\n\n'
                    '    def estimate_tokens(self, text: str) -> int:\n'
                    '        return max(1, len(text) // 4)\n\n'
                    '    def compact_prompt(self, prompt: str, max_chars: Optional[int] = None) -> str:\n'
                    '        limit = max_chars or self.max_chars\n'
                    '        cleaned = re.sub(r"\\n\\s*\\n+", "\\n\\n", prompt.strip())\n'
                    '        lines = [line.strip() for line in cleaned.splitlines() if line.strip()]\n'
                    '        result = "\\n".join(lines[:25])\n'
                    '        if len(result) > limit:\n'
                    '            result = result[:limit - 3] + "..."\n'
                    '        return result\n\n'
                    '    def get_metrics(self, original: str, compacted: str) -> Dict[str, Any]:\n'
                    '        orig_tokens = self.estimate_tokens(original)\n'
                    '        comp_tokens = self.estimate_tokens(compacted)\n'
                    '        savings = round(((orig_tokens - comp_tokens) / orig_tokens) * 100.0, 1) if orig_tokens > 0 else 0.0\n'
                    '        return {"original_tokens": orig_tokens, "compacted_tokens": comp_tokens, "savings_percent": savings}\n'
                )
                test_content = (
                    'import pytest\n'
                    'from core.economy.context_compactor import ContextCompactor\n\n'
                    'def test_context_compactor():\n'
                    '    c = ContextCompactor(max_chars=200)\n'
                    '    text = "Line 1\\n\\n\\nLine 2\\n" + ("Extra details " * 20)\n'
                    '    comp = c.compact_prompt(text, max_chars=100)\n'
                    '    assert len(comp) <= 100\n'
                    '    m = c.get_metrics(text, comp)\n'
                    '    assert m["compacted_tokens"] <= m["original_tokens"]\n'
                )
            elif objective_id == "MILO-FIX-001":
                code_content = (
                    "    def deduplicate_active_reminders(self) -> List[ReminderItem]:\n"
                    "        seen_keys = set()\n"
                    "        unique: List[ReminderItem] = []\n"
                    "        for r in self._reminders.values():\n"
                    "            if 'synthetic' in r.title.lower():\n"
                    "                continue\n"
                    "            key = (' '.join(r.title.lower().split()), r.target_deadline[:16])\n"
                    "            if key in seen_keys:\n"
                    "                continue\n"
                    "            seen_keys.add(key)\n"
                    "            unique.append(r)\n"
                    "        return unique\n"
                )
                test_content = (
                    "from pathlib import Path\n"
                    "from core.assistant.reminder_manager import ReminderManager\n\n"
                    "def test_milo_fix_001_deduplicate_and_filter(tmp_path: Path) -> None:\n"
                    "    rm = ReminderManager(tmp_path, tmp_path / 'reminders.json')\n"
                    "    rm.add_reminder('r1', 'Check Solar', '2026-12-10T09:00:00+05:30')\n"
                    "    rm.add_reminder('r2', 'check  solar', '2026-12-10T09:00:00+05:30')\n"
                    "    rm.add_reminder('r3', 'Synthetic fixture task', '2026-12-10T10:00:00+05:30')\n"
                    "    res = rm.deduplicate_active_reminders()\n"
                    "    assert len(res) == 1\n"
                    "    assert res[0].title == 'Check Solar'\n"
                )
            elif objective_id == "MILO-FIX-002":
                code_content = (
                    "    def summarize_grounded_intents(self) -> Dict[str, Any]:\n"
                    "        rec = self._load_personal_records()\n"
                    "        return {'tasks': len(rec['tasks']), 'reminders': len(rec['reminders']), 'grounded': True}\n"
                )
                test_content = (
                    "from pathlib import Path\n"
                    "from core.control_room.chat_service import MiloChatService\n\n"
                    "def test_milo_fix_002_grounded_summary(tmp_path: Path) -> None:\n"
                    "    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})\n"
                    "    out = svc.summarize_grounded_intents()\n"
                    "    assert out['grounded'] is True\n"
                )
            elif objective_id == "MILO-FIX-003":
                code_content = (
                    "def has_single_terminal_founder_gate(milestone: MilestoneSpec) -> bool:\n"
                    "    gated = [s for s in milestone.subtasks if s.requires_approval]\n"
                    "    return len(gated) <= 1 and (not gated or gated[0].subtask_id == 'STEP-5-FOUNDER-GATE')\n"
                )
                test_content = (
                    "from pathlib import Path\n"
                    "from core.self_dev.goal_intake import build_dev_goal_milestone, has_single_terminal_founder_gate\n\n"
                    "def test_milo_fix_003_single_gate(tmp_path: Path) -> None:\n"
                    "    ms = build_dev_goal_milestone(tmp_path, 'memory stats', goal_key='memory_index_stats', approved=True)\n"
                    "    assert has_single_terminal_founder_gate(ms) is True\n"
                )
            else:
                code_content = f'"""Implementation for {objective_id}."""\ndef run():\n    return True\n'
                test_content = f'from {spec["target_files"][0].replace(".py","").replace("/",".")} import run\ndef test_run():\n    assert run() is True\n'

            duration = time.perf_counter() - t0
            telemetry = ModelExecutionTelemetry(
                is_genuine_ai=False,  # Explicitly corrected: Mocked execution is NOT genuine AI!
                model_name="gemini-4-hydrogen (pre-activation-mock)",
                provider_mode="MOCKED_PRE_ACTIVATION",
                prompt_tokens=450,
                completion_tokens=220,
                total_tokens=670,
                cost_usd=0.0,
                duration_seconds=round(duration, 6),
                invoked_at=now_iso,
            )
            files = {
                spec["target_files"][0]: code_content,
                spec["test_files"][0]: test_content,
            }
            return files, telemetry

        else:
            # Genuine Antigravity CLI invocation using verified free-tier gemini-4-hydrogen-medium
            target_file_rel = spec["target_files"][0]
            test_file_rel = spec["test_files"][0]
            canonical_mod = target_file_rel.replace(".py", "").replace("/", ".")

            clean_title = spec["title"].split(":")[-1].strip() if ":" in spec["title"] else spec["title"]
            mod_name = Path(target_file_rel).stem

            hint_str = f"- {spec['hint']}\n" if spec.get("hint") else ""

            ctx_block = (
                f"\nBounded Existing Code Excerpts (read-only):\n{inspected_context}\n"
                if inspected_context and spec.get("patch_mode") == "isolated_candidate"
                else ""
            )
            prompt = prompt_override or (
                f"Generate Python module source code (or targeted method/function patch snippet) and pytest unit test code for: {clean_title} (module: {mod_name}).\n"
                f"Domain: {spec['domain']}.\n"
                f"{ctx_block}"
                f"Requirements:\n"
                f"- IMPORTANT: All tools and filesystem operations (read_file, write_file, command, URL fetch) are DISABLED in this session.\n"
                f"- Do NOT attempt, invoke, or request any tool calls or file reads/writes.\n"
                f"- Module code must implement complete, production-grade logic using Python standard library only.\n"
                f"{hint_str}"
                f"- Test code must import the classes/functions from {canonical_mod} (or {mod_name}) and verify them thoroughly with pytest.\n"
                f"- All unit tests in 'test' must pass cleanly with exit code 0 when run with pytest.\n"
                f"- Ensure test assertions match the exact implementation in 'code' so all tests pass.\n"
                f"- Reply in a single response with ONLY a raw JSON object containing exact keys 'code' and 'test' (strings).\n"
                f"- Do not include markdown fences or commentary outside the JSON object."
            )

            def _validate_response(cli_data: Dict[str, Any]) -> Dict[str, str]:
                import textwrap

                extracted = self._extract_code_test_payload(str(cli_data.get("response") or ""))
                if "@@" not in extracted["code"]:
                    compile(textwrap.dedent(extracted["code"]), target_file_rel, "exec")
                compile(textwrap.dedent(extracted["test"]), test_file_rel, "exec")
                return extracted

            self._last_cli_audit = {}
            self._last_cli_log_path = None
            data, duration, chosen_model = self._invoke_antigravity_cli(
                prompt,
                model="gemini-4-hydrogen-medium",
                response_validator=_validate_response,
            )

            usage = data.get("usage") or {}
            prompt_tokens = int(usage.get("input_tokens", 0))
            completion_tokens = int(usage.get("output_tokens", 0))
            total_tokens = int(usage.get("total_tokens", prompt_tokens + completion_tokens))

            telemetry = ModelExecutionTelemetry(
                is_genuine_ai=True,
                model_name=chosen_model,
                provider_mode="LIVE_ANTIGRAVITY_CLI",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                cost_usd=0.0,
                duration_seconds=round(duration, 3),
                invoked_at=now_iso,
                cli_permission_audit=dict(self._last_cli_audit),
                cli_log_path=self._last_cli_log_path,
                coding_origin="GENUINE_AUTONOMOUS_CLI",
                is_cached_replay=False,
            )

            extracted = _validate_response(data)
            files = {
                target_file_rel: extracted["code"],
                test_file_rel: extracted["test"],
            }
            return files, telemetry

    def _stage_and_verify_isolated_candidate(
        self,
        *,
        objective_id: str,
        task_id: str,
        spec: Dict[str, Any],
        generated_files: Dict[str, str],
    ) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
        """Stage generated patch inside IsolatedPatchPipeline without mutating live workspace files."""
        from .gate import FounderApprovalGate
        from .models import ProposalStatus, SelfDevProposal
        from .patch_pipeline import IsolatedPatchPipeline

        target_files = [rel for rel in generated_files.keys() if rel not in set(spec.get("test_files") or [])]
        if not target_files:
            target_files = list(spec.get("target_files") or [])[:1]
        test_files = list(spec.get("test_files") or [])
        all_allowed = list(dict.fromkeys(list(spec.get("target_files") or []) + test_files))

        # Validate access boundaries on every generated artifact
        deliverables: List[Dict[str, Any]] = []
        for rel_path, content in generated_files.items():
            full_path = self.workspace_root / rel_path
            self.sandbox.validate_file_access(full_path, is_write=True)
            deliverables.append({
                "relative_path": rel_path,
                "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "byte_size": len(content.encode("utf-8")),
            })

        pre_hashes = _snapshot_workspace_code_hashes(self.workspace_root)
        safe_task = re.sub(r"[^A-Za-z0-9_.-]", "-", task_id)[:40]
        prop_id = f"PROP-AUTODEV-{objective_id}-{safe_task}-{uuid.uuid4().hex[:6]}"
        proposal = SelfDevProposal(
            proposal_id=prop_id,
            title=f"{objective_id}: {spec['title']}",
            description=f"Staged autonomous candidate patch for {objective_id} (unpromoted until founder sign-off).",
            category="AUTODEV_CANDIDATE",
            target_files=list(generated_files.keys()),
            diffs=dict(generated_files),
            status=ProposalStatus.AWAITING_APPROVAL,
            founder_approved=False,
        )
        gate = FounderApprovalGate(workspace_root=str(self.workspace_root))
        gate.submit_proposal(proposal)

        pipeline = IsolatedPatchPipeline(workspace_root=self.workspace_root)
        staging_id = f"STAGE-{re.sub(r'[^A-Za-z0-9_.-]', '-', task_id)}-{uuid.uuid4().hex[:6]}"[:90]
        staging_res = pipeline.stage_proposal(
            proposal,
            staging_id=staging_id,
            dry_run_fixture=True,
            run_isolated_tests=True,
            test_targets=test_files,
            allow_new_files=True,
            allowed_targets=all_allowed,
        )
        post_hashes = _snapshot_workspace_code_hashes(self.workspace_root)
        mutated = [k for k in set(pre_hashes) | set(post_hashes) if pre_hashes.get(k) != post_hashes.get(k)]
        if mutated:
            raise SecurityViolationError(
                f"Candidate staging must not alter live trusted workspace files before founder sign-off: {mutated}"
            )

        test_exec = dict(staging_res.test_execution or {})
        iso_profile = dict(staging_res.isolation_profile or {})
        overall_ok = bool(
            staging_res.status in {"STAGED_SANDBOX_TESTS_PASSED", "ISOLATED_TESTS_PASSED"}
            and staging_res.trusted_source_untouched
        )
        overall_status = "VERIFIED_SUCCESS" if overall_ok else "FAILED_VERIFICATION"

        sandbox_results = {
            "exit_code": int(test_exec.get("exit_code", test_exec.get("returncode", 0 if overall_ok else 1))),
            "offline_enforced": True,
            "network_attempted": False,
            "isolation_mode": iso_profile.get("isolation_mode", "WINDOWS_APPCONTAINER"),
            "trusted_source_untouched": bool(staging_res.trusted_source_untouched),
            "stdout": str(test_exec.get("stdout", test_exec.get("stdout_tail", "")))[:1000],
            "stderr": str(test_exec.get("stderr", test_exec.get("stderr_tail", "")))[:1000],
        }
        diff_preview = ""
        if getattr(staging_res, "diff_bundle_path", None) and Path(staging_res.diff_bundle_path).exists():
            try:
                diff_preview = Path(staging_res.diff_bundle_path).read_text(encoding="utf-8", errors="replace")[:1200]
            except OSError:
                diff_preview = ""
        staging_info = {
            "proposal_id": prop_id,
            "staging_id": staging_res.staging_id,
            "staging_status": staging_res.status,
            "trusted_source_untouched": bool(staging_res.trusted_source_untouched),
            "founder_approved": False,
            "promoted": False,
            "bundle_path": staging_res.bundle_path,
            "diff_bundle_path": staging_res.diff_bundle_path,
            "manifest_path": staging_res.manifest_path,
            "unified_diff_preview": diff_preview,
        }
        return overall_status, sandbox_results, deliverables, staging_info

    def execute_authorized_objective(
        self,
        objective_id: str,
        task_id: str,
        author: str,
        authorization_token: Optional[str] = None,
        next_objective_id: Optional[str] = None,
        auth_context: Optional[Dict[str, Any]] = None,
    ) -> AcceptanceExecutionReceipt:
        """
        Executes an authorized objective end-to-end:
        Validate -> Inspect & Invoke Model -> Stage Artifacts -> Run Tests in Sandbox -> Write Durable Receipt.
        """
        # 1. Policy & Cryptographic Authorization Validation
        spec = self.validate_objective_authorization(
            objective_id,
            author,
            authorization_token=authorization_token,
            auth_context=auth_context,
        )

        # 2. Invoke Model (or mock in test mode)
        generated_files, telemetry = self.invoke_model_for_objective(objective_id, spec)

        # 3 & 4. Stage & verify without mutating live files when patch_mode == "isolated_candidate"
        staging_info: Dict[str, Any] = {}
        if spec.get("patch_mode") == "isolated_candidate":
            overall_status, sandbox_dict, deliverables, staging_info = self._stage_and_verify_isolated_candidate(
                objective_id=objective_id,
                task_id=task_id,
                spec=spec,
                generated_files=generated_files,
            )
        else:
            # Legacy direct standalone module mode (preserved for existing AUTODEV-OBJ tests)
            deliverables = []
            for rel_path, content in generated_files.items():
                full_path = self.workspace_root / rel_path
                self.sandbox.validate_file_access(full_path, is_write=True)
                full_path.parent.mkdir(parents=True, exist_ok=True)
                full_path.write_text(content, encoding="utf-8")
                h = hashlib.sha256(content.encode("utf-8")).hexdigest()
                deliverables.append({
                    "relative_path": rel_path,
                    "sha256": h,
                    "byte_size": len(content.encode("utf-8")),
                })

            test_file_rel = spec["test_files"][0]
            staging: Dict[str, str] = {}
            for tf in spec["target_files"]:
                p = self.workspace_root / tf
                if p.exists():
                    staging[tf] = p.read_text(encoding="utf-8")
            for tf in spec["test_files"]:
                p = self.workspace_root / tf
                if p.exists():
                    staging[tf] = p.read_text(encoding="utf-8")

            staging_dirs = set()
            for f in staging.keys():
                parent_dir = str(Path(f).parent).replace("\\", "/")
                if parent_dir and parent_dir != ".":
                    staging_dirs.add(parent_dir)

            path_inserts = "\n".join([f"sys.path.insert(0, '{d}')" for d in staging_dirs])
            staging["run_tests.py"] = (
                f"import sys\n"
                f"sys.path.insert(0, '.')\n"
                f"{path_inserts}\n"
                f"import pytest\n"
                f"rc = pytest.main(['{test_file_rel}', '-q', '-c', 'pytest.ini', '--rootdir=.'])\n"
                f"sys.exit(rc)\n"
            )

            sandbox_result = self.sandbox.execute_code_in_appcontainer(
                staging_files=staging,
                test_command=["run_tests.py"],
                timeout_seconds=25.0,
            )
            sandbox_dict = sandbox_result.to_dict()
            overall_status = "VERIFIED_SUCCESS" if sandbox_result.exit_code == 0 else "FAILED_VERIFICATION"

        # 5. Create Durable Receipt
        receipt_id = f"RECEIPT-{objective_id}-{int(time.time())}"
        receipt_file = self.receipts_dir / f"{receipt_id}.json"

        receipt = AcceptanceExecutionReceipt(
            receipt_id=receipt_id,
            objective_id=objective_id,
            task_id=task_id,
            title=spec["title"],
            author=author,
            status=overall_status,
            model_telemetry=telemetry,
            sandbox_results=sandbox_dict,
            deliverable_files=deliverables,
            durable_receipt_path=str(receipt_file),
            next_eligible_objective_id=next_objective_id,
            staging_info=staging_info,
        )

        with open(receipt_file, "w", encoding="utf-8") as f:
            json.dump(receipt.to_dict(), f, indent=2)

        logger.info(f"Generated durable receipt '{receipt_id}' with status '{overall_status}'")
        return receipt

    def _record_continuation_in_mission_queue(
        self,
        objective_id: str,
        spec: Dict[str, Any],
        receipt: AcceptanceExecutionReceipt,
    ) -> None:
        """
        Record the executed objective in MissionQueueManager for persistent tracking.
        """
        try:
            from .mission_queue import MissionQueueManager, MissionGoalItem, MissionGoalStatus
            mq = MissionQueueManager(workspace_root=self.workspace_root)
            items = mq.load_queue()
            gid = f"MQ-{objective_id}"

            receipt_sha = hashlib.sha256(Path(receipt.durable_receipt_path).read_bytes()).hexdigest()
            status = MissionGoalStatus.STAGED if receipt.status == "VERIFIED_SUCCESS" else MissionGoalStatus.FAILED

            existing = None
            for it in items:
                if it.goal_id == gid:
                    existing = it
                    break

            is_genuine = bool(receipt.model_telemetry.is_genuine_ai) and not self.mock_provider
            exec_mode = receipt.model_telemetry.provider_mode

            if existing:
                existing.status = status
                existing.sandbox_test_passed = (receipt.status == "VERIFIED_SUCCESS")
                existing.isolation_mode = "WINDOWS_APPCONTAINER"
                existing.tokens_consumed = receipt.model_telemetry.total_tokens
                existing.model_calls = 1
                existing.receipt_sha256 = receipt_sha
                existing.is_genuine_ai = is_genuine
                existing.execution_mode = exec_mode
                existing.completed_at = datetime.now(timezone.utc).isoformat()
            else:
                goal_item = MissionGoalItem(
                    goal_id=gid,
                    goal_key="autodev_telemetry_collector" if "AUTODEV-OBJ-001" in objective_id else "mission_progress_telemetry",
                    title=spec["title"],
                    status=status,
                    sandbox_test_passed=(receipt.status == "VERIFIED_SUCCESS"),
                    isolation_mode="WINDOWS_APPCONTAINER",
                    tokens_consumed=receipt.model_telemetry.total_tokens,
                    model_calls=1,
                    receipt_sha256=receipt_sha,
                    is_genuine_ai=is_genuine,
                    execution_mode=exec_mode,
                    completed_at=datetime.now(timezone.utc).isoformat(),
                )
                items.append(goal_item)

            mq.save_queue(items)
            logger.info(f"Recorded objective '{objective_id}' into MissionQueueManager as '{status.value}' ({exec_mode})")
        except Exception as e:
            logger.warning(f"Could not record continuation into MissionQueueManager: {e}")

    def _record_continuation_journal(
        self,
        parent_id: str,
        child_id: Optional[str],
        parent_receipt_id: str,
        child_receipt_id: Optional[str],
        status: str,
    ) -> None:
        """
        Record continuation transitions atomically in durable JSON journal.
        Strictly writes to `continuation_journal.json` for genuine live runs
        and `simulated_continuation_journal.json` for mock/offline runs.
        """
        journal_path = self.journal_path
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        is_genuine = not self.mock_provider
        provider_mode = "MOCKED_PRE_ACTIVATION" if self.mock_provider else "LIVE_ANTIGRAVITY_CLI"
        data: Dict[str, Any] = {
            "version": "1.0.0",
            "journal_kind": "SIMULATED" if self.mock_provider else "LIVE_GENUINE",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "executions": {},
        }
        if journal_path.exists():
            try:
                data = json.loads(journal_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        data["journal_kind"] = "SIMULATED" if self.mock_provider else "LIVE_GENUINE"
        data.setdefault("executions", {})[parent_id] = {
            "receipt_id": parent_receipt_id,
            "status": status,
            "is_genuine_ai": is_genuine,
            "provider_mode": provider_mode,
            "dispatched_continuation": child_id,
            "continuation_receipt_id": child_receipt_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if child_id and child_receipt_id:
            data.setdefault("executions", {})[child_id] = {
                "receipt_id": child_receipt_id,
                "status": "VERIFIED_SUCCESS" if status == "CHAIN_COMPLETED" else "FAILED",
                "is_genuine_ai": is_genuine,
                "provider_mode": provider_mode,
                "dispatched_continuation": None,
                "continuation_receipt_id": None,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        data["updated_at"] = datetime.now(timezone.utc).isoformat()

        fd, tmp = tempfile.mkstemp(dir=journal_path.parent, prefix=".cont_journal_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, journal_path)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def execute_with_continuation(
        self,
        objective_id: str,
        task_id: str,
        author: str,
        authorization_token: Optional[str] = None,
        auto_dispatch_follow_on: bool = True,
        max_continuation_depth: int = 1,
        auth_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Executes primary objective and, if authorized and eligible, automatically
        dispatches exactly one follow-on objective with dependency checks and loop prevention.
        """
        # 1. Primary execution
        spec = self.validate_objective_authorization(
            objective_id,
            author,
            authorization_token=authorization_token,
            auth_context=auth_context,
        )
        next_obj_id = spec.get("next_objective_id")

        primary_receipt = self.execute_authorized_objective(
            objective_id=objective_id,
            task_id=task_id,
            author=author,
            authorization_token=authorization_token,
            next_objective_id=next_obj_id,
            auth_context=auth_context,
        )

        # Record primary in mission queue
        self._record_continuation_in_mission_queue(objective_id, spec, primary_receipt)

        if primary_receipt.status != "VERIFIED_SUCCESS":
            self._record_continuation_journal(objective_id, None, primary_receipt.receipt_id, None, "PRIMARY_FAILED")
            return {
                "primary_receipt": primary_receipt.to_dict(),
                "continuation_receipt": None,
                "status": "PRIMARY_FAILED",
                "chain_depth": 0,
            }

        # 2. Check continuation eligibility
        if not auto_dispatch_follow_on or max_continuation_depth <= 0 or not next_obj_id:
            self._record_continuation_journal(objective_id, None, primary_receipt.receipt_id, None, "HALTED_BOUNDED")
            return {
                "primary_receipt": primary_receipt.to_dict(),
                "continuation_receipt": None,
                "status": primary_receipt.status,
                "chain_depth": 0,
            }

        # Validate follow-on objective is allowlisted
        if next_obj_id not in ALLOWLISTED_OBJECTIVES:
            logger.warning(f"Follow-on objective '{next_obj_id}' rejected: Not in allowlist.")
            self._record_continuation_journal(objective_id, next_obj_id, primary_receipt.receipt_id, None, "UNAUTHORIZED_FOLLOW_ON")
            return {
                "primary_receipt": primary_receipt.to_dict(),
                "continuation_receipt": None,
                "status": "FOLLOW_ON_UNAUTHORIZED",
                "chain_depth": 0,
            }

        # Idempotency / Duplicate check strictly on separated live vs simulated journal
        journal_path = self.journal_path
        if journal_path.exists():
            try:
                j_data = json.loads(journal_path.read_text(encoding="utf-8"))
                execs = j_data.get("executions", {})
                already_done = (
                    self._is_live_entry_verified(execs.get(next_obj_id))
                    if not self.mock_provider
                    else (execs.get(next_obj_id, {}).get("status") in ("CHAIN_COMPLETED", "VERIFIED_SUCCESS"))
                )
                if already_done:
                    logger.info(f"Follow-on objective '{next_obj_id}' already executed cleanly in {journal_path.name}; skipping duplicate.")
                    return {
                        "primary_receipt": primary_receipt.to_dict(),
                        "continuation_receipt": None,
                        "status": "FOLLOW_ON_ALREADY_COMPLETED",
                        "chain_depth": 0,
                    }
                parent_entry = execs.get(objective_id, {})
                parent_done = (
                    parent_entry.get("dispatched_continuation") == next_obj_id
                    and (
                        self._is_live_entry_verified(parent_entry)
                        if not self.mock_provider
                        else parent_entry.get("status") == "CHAIN_COMPLETED"
                    )
                )
                if parent_done:
                    logger.info(f"Follow-on objective '{next_obj_id}' already dispatched by parent '{objective_id}'; skipping duplicate.")
                    return {
                        "primary_receipt": primary_receipt.to_dict(),
                        "continuation_receipt": None,
                        "status": "FOLLOW_ON_ALREADY_COMPLETED",
                        "chain_depth": 0,
                    }
            except Exception:
                pass

        # 3. Dispatch follow-on objective (bounded to 1 hop)
        logger.info(f"Auto-dispatching follow-on objective: '{next_obj_id}'")
        fo_spec = ALLOWLISTED_OBJECTIVES[next_obj_id]
        follow_on_receipt = self.execute_authorized_objective(
            objective_id=next_obj_id,
            task_id=f"TASK-AUTO-FOLLOWON-{next_obj_id}",
            author="MILO-SUPERVISOR",
            authorization_token=authorization_token,
            next_objective_id=fo_spec.get("next_objective_id"),
            auth_context=auth_context,
        )

        # Record follow-on in mission queue
        self._record_continuation_in_mission_queue(next_obj_id, fo_spec, follow_on_receipt)

        chain_status = "CHAIN_COMPLETED" if follow_on_receipt.status == "VERIFIED_SUCCESS" else "FOLLOW_ON_FAILED"
        self._record_continuation_journal(
            parent_id=objective_id,
            child_id=next_obj_id,
            parent_receipt_id=primary_receipt.receipt_id,
            child_receipt_id=follow_on_receipt.receipt_id,
            status=chain_status,
        )

        return {
            "primary_receipt": primary_receipt.to_dict(),
            "continuation_receipt": follow_on_receipt.to_dict(),
            "status": chain_status,
            "chain_depth": 1,
        }

    def recover_interrupted_executions(self) -> List[Dict[str, Any]]:
        """
        Inspect the mode-appropriate continuation journal for executions
        interrupted by crash/restart, and safely reconcile their state.
        """
        journal_path = self.journal_path
        if not journal_path.exists():
            return []

        try:
            data = json.loads(journal_path.read_text(encoding="utf-8"))
        except Exception:
            return []

        recovered = []
        executions = data.get("executions", {})
        for obj_id, entry in executions.items():
            if entry.get("status") == "IN_PROGRESS":
                logger.info(f"Crash recovery: found interrupted execution for '{obj_id}'")
                spec = ALLOWLISTED_OBJECTIVES.get(obj_id)
                genuine_receipt_exists = False
                if not self.mock_provider:
                    for rf in self.receipts_dir.glob(f"RECEIPT-{obj_id}-*.json"):
                        try:
                            rdata = json.loads(rf.read_text(encoding="utf-8"))
                            if rdata.get("model_telemetry", {}).get("is_genuine_ai") is True and rdata.get("status") == "VERIFIED_SUCCESS":
                                genuine_receipt_exists = True
                                break
                        except Exception:
                            pass

                if spec and (self.mock_provider or genuine_receipt_exists):
                    target_file = self.workspace_root / spec["target_files"][0]
                    test_file = self.workspace_root / spec["test_files"][0]
                    if target_file.exists() and test_file.exists():
                        staging = {
                            spec["target_files"][0]: target_file.read_text(encoding="utf-8"),
                            spec["test_files"][0]: test_file.read_text(encoding="utf-8"),
                            "run_tests.py": (
                                "import sys\nimport pytest\n"
                                f"rc = pytest.main(['{spec['test_files'][0]}', '-q'])\nsys.exit(rc)\n"
                            ),
                        }
                        sandbox_res = self.sandbox.execute_code_in_appcontainer(
                            staging_files=staging,
                            test_command=["run_tests.py"],
                            timeout_seconds=20.0,
                        )
                        if sandbox_res.exit_code == 0:
                            entry["status"] = "VERIFIED_SUCCESS"
                            entry["is_genuine_ai"] = not self.mock_provider
                            entry["provider_mode"] = "MOCKED_PRE_ACTIVATION" if self.mock_provider else "LIVE_ANTIGRAVITY_CLI"
                            entry["recovered_at"] = datetime.now(timezone.utc).isoformat()
                            recovered.append({"objective_id": obj_id, "recovery_status": "RECOVERED_VERIFIED_SUCCESS"})
                            continue

                entry["status"] = "CRASH_RECOVERED_RETRY_PENDING"
                entry["recovered_at"] = datetime.now(timezone.utc).isoformat()
                recovered.append({"objective_id": obj_id, "recovery_status": "MARKED_RETRY_PENDING"})

        if recovered:
            data["updated_at"] = datetime.now(timezone.utc).isoformat()
            fd, tmp = tempfile.mkstemp(dir=journal_path.parent, prefix=".recov_journal_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, journal_path)
            except Exception:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        return recovered

    @staticmethod
    def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    def _write_objective_checkpoint(
        self,
        objective_id: str,
        status: str,
        attempt: int = 0,
        details: Optional[Dict[str, Any]] = None,
    ) -> Path:
        prefix = "sim_" if self.mock_provider else ""
        chk_path = self.checkpoints_dir / f"{prefix}chk_{objective_id}.json"
        payload = {
            "objective_id": objective_id,
            "status": status,
            "attempt": attempt,
            "journal_kind": "SIMULATED" if self.mock_provider else "LIVE_GENUINE",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "details": details or {},
        }
        self._atomic_write_json(chk_path, payload)
        return chk_path

    @staticmethod
    def _current_working_set_mb() -> Optional[float]:
        """Measure current process working-set RAM in MB (Windows kernel/psapi, safe None on non-win)."""
        if sys.platform != "win32":
            return None
        try:
            import ctypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            k32 = ctypes.windll.kernel32
            psapi = ctypes.WinDLL("psapi")
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / (1024.0 * 1024.0), 2)
        except Exception:
            pass
        return None

    def _inspect_unresolved_holds(self) -> Dict[str, Any]:
        """Inspect persisted usage/budget holds read-only without clearing or bypassing them."""
        res_file = self.workspace_root / "data" / "github_inbox" / "pilot_budget_reservations.json"
        if not res_file.exists():
            return {}
        try:
            raw = json.loads(res_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    k: v for k, v in raw.items()
                    if isinstance(v, dict) and v.get("status") == "UNCERTAIN_SPEND_HELD"
                }
        except Exception:
            pass
        return {}

    def _check_campaign_guardrails(
        self,
        objective_id: str,
        economy: Optional[Any] = None,
        *,
        max_memory_mb: Optional[float] = None,
    ) -> Optional[Tuple[str, str]]:
        """Enforce fail-closed free-tier financial budget, quota/hold state, memory bound, and founder gates."""
        if self.max_spend_usd > 0.0 or self.total_spend_usd > self.max_spend_usd or self.total_spend_usd > 0.0:
            return (
                "HALTED_FINANCIAL_GUARDRAIL",
                f"Financial invariant violated (spend=${self.total_spend_usd:.2f}, max=${self.max_spend_usd:.2f}). Paid calls require explicit founder approval.",
            )

        if max_memory_mb is not None:
            ws_mb = self._current_working_set_mb()
            if ws_mb is not None and ws_mb > float(max_memory_mb):
                return (
                    "HALTED_RESOURCE_BOUNDARY",
                    f"Working-set RAM {ws_mb:.1f} MB exceeded bounded limit {max_memory_mb:.1f} MB.",
                )

        spec = ALLOWLISTED_OBJECTIVES.get(objective_id, {})
        if spec.get("consequential_founder_decision"):
            return (
                "HALTED_CONSEQUENTIAL_DECISION",
                f"Objective '{objective_id}' touches consequential founder decision scope and requires explicit founder review.",
            )

        active_holds = self._inspect_unresolved_holds()
        goal_key = str(spec.get("goal_key") or spec.get("domain") or "").lower()
        for hold_id, h_info in active_holds.items():
            h_goal = str(h_info.get("goal_key") or "").lower()
            if objective_id == hold_id or (h_goal and goal_key and h_goal == goal_key):
                return (
                    "HALTED_USAGE_HOLD",
                    f"Unresolved usage hold '{hold_id}' ({h_info.get('held_reason', 'held')}) preserved without reset.",
                )

        try:
            from ..council.economy import EconomyMode, TokenQuotaEconomy
            from ..council.telemetry import UsageLedger
            econ = economy
            if econ is None:
                ledger_path = self.workspace_root / "data" / "council_usage_ledger.jsonl"
                econ = TokenQuotaEconomy(ledger=UsageLedger(ledger_path=str(ledger_path)))
            if econ.get_mode() == EconomyMode.PAUSED_QUOTA:
                return (
                    "HALTED_QUOTA_EXHAUSTED",
                    getattr(econ, "_paused_reason", None) or "EconomyMode is PAUSED_QUOTA; halting model-dependent campaign safely.",
                )
        except Exception as econ_err:
            logger.debug(f"Economy guardrail check fallback: {econ_err}")

        return None

    def _check_dependencies_met(
        self,
        objective_id: str,
        start_objective_id: str,
        journal_execs: Dict[str, Any],
    ) -> Tuple[bool, str]:
        """Verify dependency ordering and reject offline simulation as live dependency proof."""
        spec = ALLOWLISTED_OBJECTIVES.get(objective_id, {})
        deps = spec.get("dependencies") or []
        for dep in deps:
            dep_entry = journal_execs.get(dep)
            if self.mock_provider:
                if objective_id != start_objective_id and (
                    not isinstance(dep_entry, dict) or dep_entry.get("status") != "VERIFIED_SUCCESS"
                ):
                    return False, f"Simulated dependency '{dep}' not completed prior to '{objective_id}'."
            else:
                if isinstance(dep_entry, dict):
                    if not self._is_live_entry_verified(dep_entry):
                        return False, (
                            f"Dependency '{dep}' in live journal lacks verified LIVE_ANTIGRAVITY_CLI provenance "
                            f"(simulated entries never satisfy live acceptance)."
                        )
                elif objective_id != start_objective_id:
                    return False, f"Required prerequisite '{dep}' not verified live prior to '{objective_id}'."
        return True, "DEPENDENCIES_SATISFIED"

    def prepare_next_eligible_objective(self, next_obj_id: Optional[str]) -> Optional[Dict[str, Any]]:
        """Stage the next eligible roadmap objective metadata without executing beyond authorized scope."""
        prefix = "simulated_" if self.mock_provider else ""
        stage_file = self.workspace_root / "data" / "autonomous_dev" / f"{prefix}next_eligible_objective.json"
        if not next_obj_id or next_obj_id not in ALLOWLISTED_OBJECTIVES:
            payload = {
                "objective_id": next_obj_id,
                "status": "NO_FURTHER_ROADMAP_OBJECTIVE" if not next_obj_id else "UNKNOWN_OBJECTIVE",
                "executed": False,
                "prepared_at": datetime.now(timezone.utc).isoformat(),
            }
            self._atomic_write_json(stage_file, payload)
            return payload

        spec = ALLOWLISTED_OBJECTIVES[next_obj_id]
        payload = {
            "objective_id": next_obj_id,
            "title": spec["title"],
            "domain": spec["domain"],
            "target_files": spec["target_files"],
            "test_files": spec["test_files"],
            "dependencies": spec.get("dependencies", []),
            "next_objective_id": spec.get("next_objective_id"),
            "status": "PREPARED_AWAITING_FOUNDER_AUTHORIZATION",
            "executed": False,
            "journal_kind": "SIMULATED" if self.mock_provider else "LIVE_GENUINE",
            "prepared_at": datetime.now(timezone.utc).isoformat(),
        }
        self._atomic_write_json(stage_file, payload)
        return payload

    def generate_post_campaign_acceptance_review(self, campaign_result: Dict[str, Any]) -> Dict[str, Any]:
        """
        Produce structured post-campaign acceptance review strictly distinguishing:
        1) Genuine live CLI execution (with verified CLI tool-denial audit and $0.00 spend),
        2) Isolated Windows AppContainer sandbox verification, and
        3) Offline simulation records (excluded from live acceptance).
        """
        genuine_live: List[Dict[str, Any]] = []
        isolated_verification: List[Dict[str, Any]] = []
        simulated_offline: List[Dict[str, Any]] = []

        for r in campaign_result.get("receipts", []):
            obj_id = r.get("objective_id")
            mt = r.get("model_telemetry") or {}
            sbox = r.get("sandbox_results") or {}
            audit = mt.get("cli_permission_audit") or {}
            deliverables = r.get("deliverable_files") or []

            is_cached = bool(mt.get("is_cached_replay", False))
            coding_origin = str(mt.get("coding_origin") or ("GENUINE_AUTONOMOUS_CLI" if not self.mock_provider else "MOCKED_PRE_ACTIVATION"))
            is_genuine = (
                not self.mock_provider
                and not is_cached
                and coding_origin == "GENUINE_AUTONOMOUS_CLI"
                and mt.get("is_genuine_ai") is True
                and mt.get("provider_mode") == "LIVE_ANTIGRAVITY_CLI"
                and float(mt.get("cost_usd", 0.0)) == 0.0
                and r.get("status") == "VERIFIED_SUCCESS"
                and bool(audit.get("verified"))
            )
            isolated_ok = (
                sbox.get("offline_enforced") is True
                and sbox.get("network_attempted") is False
                and sbox.get("exit_code") == 0
            )
            isolated_verification.append({
                "objective_id": obj_id,
                "isolated_passed": isolated_ok,
                "offline_enforced": sbox.get("offline_enforced"),
                "network_attempted": sbox.get("network_attempted"),
                "exit_code": sbox.get("exit_code"),
                "duration_seconds": sbox.get("duration_seconds"),
                "memory_peak_mb": sbox.get("memory_peak_mb"),
                "artifact_mode": "GENUINE_AI" if is_genuine else "SIMULATED_OFFLINE",
            })
            if is_genuine:
                genuine_live.append({
                    "objective_id": obj_id,
                    "receipt_id": r.get("receipt_id"),
                    "model_name": mt.get("model_name"),
                    "provider_mode": mt.get("provider_mode"),
                    "total_tokens": mt.get("total_tokens"),
                    "cost_usd": mt.get("cost_usd"),
                    "duration_seconds": mt.get("duration_seconds"),
                    "cli_log_path": mt.get("cli_log_path"),
                    "cli_tool_denial_verified": bool(audit.get("verified")),
                    "deliverable_files": deliverables,
                })
            else:
                simulated_offline.append({
                    "objective_id": obj_id,
                    "receipt_id": r.get("receipt_id"),
                    "provider_mode": mt.get("provider_mode"),
                    "counts_for_live_acceptance": False,
                })

        # Surface any offline simulated journal records separately so they can never be confused with live
        sim_journal = self.workspace_root / "data" / "autonomous_dev" / "simulated_continuation_journal.json"
        if sim_journal.exists():
            try:
                sj_data = json.loads(sim_journal.read_text(encoding="utf-8"))
                known_sim = {s["objective_id"] for s in simulated_offline}
                for obj_id, entry in sj_data.get("executions", {}).items():
                    if obj_id not in known_sim:
                        simulated_offline.append({
                            "objective_id": obj_id,
                            "receipt_id": entry.get("receipt_id"),
                            "provider_mode": entry.get("provider_mode", "MOCKED_PRE_ACTIVATION"),
                            "counts_for_live_acceptance": False,
                        })
            except Exception:
                pass

        # Preserve prior genuine live baseline records from live journal
        prior_genuine_baseline: List[Dict[str, Any]] = []
        live_journal = self.workspace_root / "data" / "autonomous_dev" / "continuation_journal.json"
        if live_journal.exists():
            try:
                lj_data = json.loads(live_journal.read_text(encoding="utf-8"))
                executed_now = {g["objective_id"] for g in genuine_live}
                for obj_id, entry in lj_data.get("executions", {}).items():
                    if obj_id not in executed_now and self._is_live_entry_verified(entry):
                        prior_genuine_baseline.append({
                            "objective_id": obj_id,
                            "receipt_id": entry.get("receipt_id"),
                            "model_name": entry.get("model_name"),
                            "provider_mode": entry.get("provider_mode"),
                            "status": entry.get("status"),
                        })
            except Exception:
                pass

        prior_scope_ids = set(campaign_result.get("prior_verified_in_scope") or [])
        prior_baseline_ids = {p["objective_id"] for p in prior_genuine_baseline}
        prior_scope_verified = prior_scope_ids.issubset(prior_baseline_ids)
        cumulative_count = int(
            campaign_result.get("cumulative_completed_count", campaign_result.get("completed_count", 0))
        )

        if self.mock_provider:
            classification = "SIMULATION_ONLY_NOT_LIVE_ACCEPTED"
        elif (
            campaign_result.get("status") == "CAMPAIGN_COMPLETED"
            and cumulative_count > 0
            and len(genuine_live) == campaign_result.get("completed_count", 0)
            and prior_scope_verified
            and all(v["isolated_passed"] for v in isolated_verification)
        ):
            classification = "ACCEPTED_GENUINE_LIVE_CAMPAIGN"
        elif str(campaign_result.get("status", "")).startswith("HALTED_"):
            classification = str(campaign_result.get("status"))
        else:
            classification = "PARTIAL_OR_UNVERIFIED"

        staged_receipts = [r for r in campaign_result.get("receipts", []) if isinstance(r.get("staging_info"), dict) and r.get("staging_info")]
        all_isolated_unpromoted = all(
            bool(r["staging_info"].get("trusted_source_untouched")) and r["staging_info"].get("promoted") is False
            for r in staged_receipts
        ) if staged_receipts else True

        prefix = "simulated_" if self.mock_provider else ""
        review_path = self.workspace_root / "data" / "autonomous_dev" / f"{prefix}latest_campaign_acceptance_review.json"
        review = {
            "campaign_id": campaign_result.get("campaign_id"),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "journal_kind": campaign_result.get("journal_kind"),
            "campaign_status": campaign_result.get("status"),
            "halt_reason": campaign_result.get("halt_reason"),
            "acceptance_classification": classification,
            "simulated_never_counts_for_live": True,
            "provenance_audit": {
                "genuine_autonomous_cli_count": len(genuine_live),
                "simulated_mocked_count": len(simulated_offline),
                "cached_replay_count": sum(1 for r in campaign_result.get("receipts", []) if (r.get("model_telemetry") or {}).get("is_cached_replay")),
                "ide_authored_count": 0,
                "rejected_non_autonomous_origins": ["IDE_AUTHORED", "CACHED_REPLAY", "MOCKED_PRE_ACTIVATION"],
            },
            "candidate_integrity": {
                "staged_candidate_count": len(staged_receipts),
                "all_candidates_isolated_and_unpromoted": all_isolated_unpromoted,
                "trusted_source_untouched": all_isolated_unpromoted,
            },
            "prior_genuine_baseline": prior_genuine_baseline,
            "genuine_live_objectives": genuine_live,
            "isolated_verification_objectives": isolated_verification,
            "simulated_offline_objectives": simulated_offline,
            "next_eligible_objective": campaign_result.get("next_pending_objective"),
            "review_report_path": str(review_path),
        }
        self._atomic_write_json(review_path, review)
        return review

    def execute_campaign_sequence(
        self,
        start_objective_id: str = "AUTODEV-OBJ-002",
        author: str = "j08daksh-byte",
        authorization_token: Optional[str] = None,
        max_objectives: int = 3,
        auth_context: Optional[Dict[str, Any]] = None,
        economy: Optional[Any] = None,
        approved_objective_ids: Optional[List[str]] = None,
        campaign_id: Optional[str] = None,
        max_duration_seconds: float = 86400.0,
        *,
        auto_select: bool = False,
        objective_ids: Optional[List[str]] = None,
        max_memory_mb: Optional[float] = 1024.0,
        emit_terminal_report: bool = True,
    ) -> Dict[str, Any]:
        """
        Executes a bounded, dependency-aware campaign sequence of up to `max_objectives`
        with crash recovery, durable checkpoints, duplicate prevention, fail-closed quota/security halts,
        next-objective preparation, and automatic post-campaign acceptance review.
        Integrates FileLockJournal for file-contention detection, RevisionEngine for structured
        retry hints, and IntelligenceCouncilCoordinator for empirical-first confidence assessment.
        """
        effective_campaign_id = campaign_id or "AUTODEV-BOUNDED-CAMPAIGN-V3-20261127"
        # Step 1: Crash recovery check
        recoveries = self.recover_interrupted_executions()

        # Step 2: Validate cryptographic founder authorization gate for live execution (no static keywords)
        if not self.mock_provider:
            is_auth_valid, auth_reason = self.validate_cryptographic_auth_context(auth_context, authorization_token)
            if not is_auth_valid:
                logger.warning(f"Live execution halted at Founder Approval Gate: {auth_reason}")
                return {
                    "status": "HALTED_AT_APPROVAL_GATE",
                    "halt_reason": "FOUNDER_AUTHORIZATION_REQUIRED",
                    "campaign_id": effective_campaign_id,
                    "journal_kind": "LIVE_GENUINE",
                    "executed_objectives": [],
                    "completed_count": 0,
                    "recoveries": recoveries,
                    "reason": auth_reason,
                    "pending_start_objective": start_objective_id,
                    "next_pending_objective": start_objective_id,
                }

        # Step 3: Initialise P1/V2/V4 security & reliability dependencies (fail-closed if unavailable)
        try:
            from ..self_dev.file_lock_journal import FileLockJournal
            from ..self_dev.revision_engine import RevisionEngine
            from ..self_dev.roadmap_selector import RoadmapSelector
            from ..council.intelligence_council import IntelligenceCouncilCoordinator
            from ..council.free_provider_adapters import FreeProviderRegistry
            from ..council.independent_consensus_verifier import IndependentConsensusVerifier
            from ..economy.quota_recovery_controller import QuotaRecoveryController

            _file_lock_journal = FileLockJournal(max_conflicts=500)
            _revision_engine = RevisionEngine(max_attempts=2)
            _council = IntelligenceCouncilCoordinator(workspace_root=self.workspace_root, max_spend_usd=0.0)
            _roadmap_selector = RoadmapSelector()
            _provider_registry = FreeProviderRegistry.create_default_registry()
            _consensus_verifier = IndependentConsensusVerifier()
            _quota_recovery = QuotaRecoveryController(
                storage_path=self.workspace_root / "data" / "economy" / "quota_recovery_state.json"
            )
        except Exception as dep_err:
            logger.error(f"Fail-closed: critical P1/V2 dependency unavailable: {dep_err}")
            return {
                "status": "HALTED_SECURITY_FAILURE",
                "halt_reason": f"CRITICAL_DEPENDENCY_MISSING:{dep_err}",
                "campaign_id": effective_campaign_id,
                "journal_kind": "SIMULATED" if self.mock_provider else "LIVE_GENUINE",
                "executed_objectives": [],
                "completed_count": 0,
                "max_objectives": max_objectives,
                "receipts": [],
                "recoveries": recoveries,
                "next_pending_objective": start_objective_id,
            }

        executed_receipts: List[Dict[str, Any]] = []
        prior_verified_in_scope: List[Dict[str, Any]] = []
        journal_path = self.journal_path
        halt_status: Optional[str] = None
        halt_reason: Optional[str] = None
        campaign_deadline = time.monotonic() + max(0.0, float(max_duration_seconds))

        scoped_pool = list(objective_ids or approved_objective_ids or [])
        if auto_select:
            pool_ids = scoped_pool or [oid for oid in ALLOWLISTED_OBJECTIVES if oid.startswith("MILO-FIX-")]
            roadmap_pool = [
                {
                    "objective_id": oid,
                    "target_files": ALLOWLISTED_OBJECTIVES[oid].get("target_files", []),
                    "dependencies": ALLOWLISTED_OBJECTIVES[oid].get("dependencies", []),
                }
                for oid in pool_ids
                if oid in ALLOWLISTED_OBJECTIVES
            ]
            init_j = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path.exists() else {"executions": {}}
            current_obj_id: Optional[str] = _roadmap_selector.select_next_eligible(roadmap_pool, init_j, pool_ids)
        else:
            roadmap_pool = []
            current_obj_id = start_objective_id

        while current_obj_id and (len(executed_receipts) + len(prior_verified_in_scope)) < max_objectives:
            if time.monotonic() >= campaign_deadline:
                halt_status = "HALTED_DURATION_BOUNDARY"
                halt_reason = f"DURATION_BOUNDARY_REACHED:{max_duration_seconds}s"
                logger.warning(f"Campaign halted at runtime duration boundary before '{current_obj_id}': {halt_reason}")
                break
            if current_obj_id not in ALLOWLISTED_OBJECTIVES:
                logger.warning(f"Objective '{current_obj_id}' not in allowlist. Halting campaign chain.")
                halt_status = "HALTED_SECURITY_FAILURE"
                halt_reason = f"UNALLOWLISTED_OBJECTIVE:{current_obj_id}"
                break

            # Pre-execution quota, financial ($0.00), resource-bound, hold, and decision guardrails
            guard = self._check_campaign_guardrails(
                current_obj_id,
                economy=economy,
                max_memory_mb=max_memory_mb,
            )
            if guard is not None:
                halt_status, halt_detail = guard
                halt_reason = halt_status.replace("HALTED_", "")
                self._write_objective_checkpoint(current_obj_id, halt_status, details={"reason": halt_detail})
                logger.warning(f"Campaign halted before '{current_obj_id}' ({halt_status}): {halt_detail}")
                break

            spec = ALLOWLISTED_OBJECTIVES[current_obj_id]
            next_obj_id = spec.get("next_objective_id")

            # Load journal for duplicate check & dependency ordering check
            execs: Dict[str, Any] = {}
            if journal_path.exists():
                try:
                    j_data = json.loads(journal_path.read_text(encoding="utf-8"))
                    execs = j_data.get("executions", {})
                except Exception:
                    execs = {}

            entry = execs.get(current_obj_id)
            already_verified = (
                self._is_live_entry_verified(entry)
                if not self.mock_provider
                else (isinstance(entry, dict) and entry.get("status") == "VERIFIED_SUCCESS")
            )
            if already_verified:
                logger.info(f"Objective '{current_obj_id}' already verified in {journal_path.name}. Counting toward cumulative scope and advancing.")
                prior_verified_in_scope.append({
                    "objective_id": current_obj_id,
                    "receipt_id": entry.get("receipt_id") if isinstance(entry, dict) else None,
                    "status": entry.get("status") if isinstance(entry, dict) else "VERIFIED_SUCCESS",
                })
                current_obj_id = next_obj_id
                continue

            deps_ok, deps_reason = self._check_dependencies_met(current_obj_id, start_objective_id, execs)
            if not deps_ok:
                halt_status = "HALTED_DEPENDENCY_GATE"
                halt_reason = deps_reason
                self._write_objective_checkpoint(current_obj_id, halt_status, details={"reason": deps_reason})
                logger.warning(f"Campaign halted on dependency gate for '{current_obj_id}': {deps_reason}")
                break

            # In-flight checkpoint (both journal and checkpoints_dir)
            self._write_objective_checkpoint(current_obj_id, "IN_PROGRESS", attempt=0)
            self._record_continuation_journal(
                parent_id=current_obj_id,
                child_id=next_obj_id,
                parent_receipt_id="IN_PROGRESS",
                child_receipt_id=None,
                status="IN_PROGRESS",
            )

            # Acquire FileLockJournal locks fail-closed: halt safely on contention rather than proceeding
            acquired_locks: List[str] = []
            lock_conflict_msg: Optional[str] = None
            for tf in spec.get("target_files", []):
                if not _file_lock_journal.acquire_lock(tf, current_obj_id):
                    holder = _file_lock_journal.get_holder(tf)
                    lock_conflict_msg = f"FILE_LOCK_CONTENTION:{tf}:held_by={holder}"
                    break
                acquired_locks.append(tf)

            if lock_conflict_msg is not None:
                for held_tf in acquired_locks:
                    _file_lock_journal.release_lock(held_tf, current_obj_id)
                halt_status = "HALTED_LOCK_CONTENTION"
                halt_reason = lock_conflict_msg
                self._write_objective_checkpoint(current_obj_id, halt_status, details={"reason": halt_reason})
                self._record_continuation_journal(
                    parent_id=current_obj_id,
                    child_id=next_obj_id,
                    parent_receipt_id="LOCK_CONTENTION_HALT",
                    child_receipt_id=None,
                    status=halt_status,
                )
                logger.error(f"Campaign halted safely on lock contention for '{current_obj_id}': {halt_reason}")
                break

            # Bounded retry execution (up to 2 attempts; security/quota halts fail closed immediately)
            receipt = None
            last_failure_error: Optional[str] = None
            max_attempts = 2
            prior_failure_trace: Optional[str] = None
            for attempt in range(1, max_attempts + 1):
                try:
                    self._write_objective_checkpoint(current_obj_id, "IN_PROGRESS", attempt=attempt)

                    # On retry (attempt 2+), consult RevisionEngine for structured failure hint
                    if attempt > 1 and prior_failure_trace and _revision_engine is not None:
                        if _revision_engine.should_retry(attempt - 1, max_attempts=max_attempts):
                            failure_analysis = _revision_engine.analyze_trace(prior_failure_trace)
                            logger.info(
                                f"RevisionEngine analysis attempt {attempt}: "
                                f"error_type={failure_analysis.error_type}, "
                                f"strategy={failure_analysis.suggested_patch_strategy}"
                            )
                        # Council confidence re-assessment on retry (non-blocking, fail open)
                        if _council is not None:
                            try:
                                plan = _council.assess_confidence_and_plan(
                                    objective_id=current_obj_id,
                                    spec=spec,
                                    attempt=attempt,
                                    is_simulated=self.mock_provider,
                                )
                                logger.info(f"Council plan attempt {attempt}: {plan.reason}")
                            except Exception as ce:
                                logger.debug(f"Council assessment non-critical error: {ce}")

                    receipt = self.execute_authorized_objective(
                        objective_id=current_obj_id,
                        task_id=f"TASK-CAMPAIGN-{current_obj_id}-ATTEMPT-{attempt}",
                        author=author,
                        authorization_token=authorization_token,
                        next_objective_id=next_obj_id,
                        auth_context=auth_context,
                    )
                    if receipt.status == "VERIFIED_SUCCESS":
                        # Release FileLockJournal locks on success
                        if _file_lock_journal is not None:
                            for tf in spec.get("target_files", []):
                                _file_lock_journal.release_lock(tf, current_obj_id)
                        # Record institutional memory
                        if _council is not None:
                            try:
                                _council.record_outcome_memory(
                                    objective_id=current_obj_id,
                                    model_used=receipt.model_telemetry.model_name,
                                    success=True,
                                    tokens_used=receipt.model_telemetry.total_tokens,
                                    duration_seconds=receipt.model_telemetry.duration_seconds,
                                    is_simulated=self.mock_provider,
                                )
                            except Exception:
                                pass
                        break
                    last_failure_error = receipt.sandbox_results.get("stderr") or f"Status {receipt.status}"
                    prior_failure_trace = last_failure_error
                    logger.warning(f"Objective '{current_obj_id}' attempt {attempt} failed verification: {last_failure_error[:200]}")
                except (UntrustedPromptRejectedError, SecurityViolationError, PermissionError) as sec_exc:
                    halt_status = "HALTED_SECURITY_FAILURE"
                    halt_reason = str(sec_exc)
                    self._write_objective_checkpoint(
                        current_obj_id,
                        halt_status,
                        attempt=attempt,
                        details={"reason": halt_reason},
                    )
                    self._record_continuation_journal(
                        parent_id=current_obj_id,
                        child_id=next_obj_id,
                        parent_receipt_id="SECURITY_HALT",
                        child_receipt_id=None,
                        status=halt_status,
                    )
                    logger.error(f"Security boundary halted '{current_obj_id}': {sec_exc}")
                    receipt = None
                    break
                except ModelQuotaExhaustedError as q_exc:
                    halt_status = "HALTED_QUOTA_EXHAUSTED"
                    halt_reason = str(q_exc)
                    try:
                        _quota_recovery.checkpoint_on_exhaustion(
                            task_id=current_obj_id,
                            state_snapshot={"campaign_id": effective_campaign_id, "attempt": attempt},
                            provider="google_gemini",
                            model="gemini-4-hydrogen-medium",
                            reason=halt_reason,
                        )
                    except Exception:
                        pass
                    self._write_objective_checkpoint(
                        current_obj_id,
                        halt_status,
                        attempt=attempt,
                        details={"reason": halt_reason},
                    )
                    self._record_continuation_journal(
                        parent_id=current_obj_id,
                        child_id=next_obj_id,
                        parent_receipt_id="QUOTA_HALT",
                        child_receipt_id=None,
                        status=halt_status,
                    )
                    logger.error(f"Quota/financial limit halted '{current_obj_id}': {q_exc}")
                    receipt = None
                    break
                except Exception as exc:
                    last_failure_error = str(exc)
                    logger.error(f"Error executing objective '{current_obj_id}' attempt {attempt}: {exc}")
                    if attempt == max_attempts:
                        fail_ts = int(time.time())
                        fail_receipt_id = f"RECEIPT-{current_obj_id}-FAILED-{fail_ts}"
                        fail_receipt_path = self.receipts_dir / f"{fail_receipt_id}.json"
                        receipt = AcceptanceExecutionReceipt(
                            receipt_id=fail_receipt_id,
                            objective_id=current_obj_id,
                            task_id=f"TASK-CAMPAIGN-{current_obj_id}",
                            title=spec["title"],
                            author=author,
                            status="FAILED",
                            model_telemetry=ModelExecutionTelemetry(
                                is_genuine_ai=False,
                                model_name="failed",
                                provider_mode="ERROR",
                                prompt_tokens=0,
                                completion_tokens=0,
                                total_tokens=0,
                                cost_usd=0.0,
                                duration_seconds=0.0,
                                invoked_at=datetime.now(timezone.utc).isoformat(),
                                cli_permission_audit=dict(self._last_cli_audit),
                                cli_log_path=self._last_cli_log_path,
                            ),
                            sandbox_results={"exit_code": 1, "error": last_failure_error},
                            deliverable_files=[],
                            durable_receipt_path=str(fail_receipt_path),
                            next_eligible_objective_id=next_obj_id,
                        )
                        self._atomic_write_json(fail_receipt_path, receipt.to_dict())

            # Always release acquired target-file locks after retry loop exits (success, halt, or max retries)
            for held_tf in acquired_locks:
                _file_lock_journal.release_lock(held_tf, current_obj_id)

            if halt_status is not None:
                break

            if not receipt or receipt.status != "VERIFIED_SUCCESS":
                self._write_objective_checkpoint(
                    current_obj_id,
                    "FAILED_MAX_RETRIES",
                    attempt=max_attempts,
                    details={
                        "receipt_id": receipt.receipt_id if receipt else "NONE",
                        "receipt_path": receipt.durable_receipt_path if receipt else "",
                        "last_error": (last_failure_error or "Verification failed")[:500],
                    },
                )
                self._record_continuation_journal(
                    parent_id=current_obj_id,
                    child_id=next_obj_id,
                    parent_receipt_id=receipt.receipt_id if receipt else "NONE",
                    child_receipt_id=None,
                    status="FAILED_MAX_RETRIES",
                )
                halt_status = "CAMPAIGN_PARTIAL"
                halt_reason = f"MAX_RETRIES_EXHAUSTED:{current_obj_id}"
                logger.error(
                    f"Objective '{current_obj_id}' failed after {max_attempts} attempts "
                    f"(error={last_failure_error}). Halting campaign."
                )
                break

            # Record in mission queue and checkpoints
            self._record_continuation_in_mission_queue(current_obj_id, spec, receipt)
            self._write_objective_checkpoint(
                current_obj_id,
                "VERIFIED_SUCCESS",
                details={"receipt_id": receipt.receipt_id},
            )

            # Update durable journal to verified success
            self._record_continuation_journal(
                parent_id=current_obj_id,
                child_id=next_obj_id,
                parent_receipt_id=receipt.receipt_id,
                child_receipt_id=None,
                status="VERIFIED_SUCCESS",
            )

            executed_receipts.append(receipt.to_dict())
            logger.info(f"Campaign successfully completed objective '{current_obj_id}' ({len(executed_receipts)}/{max_objectives}).")
            if auto_select and roadmap_pool:
                upd_j = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path.exists() else {"executions": {}}
                current_obj_id = _roadmap_selector.select_next_eligible(roadmap_pool, upd_j, scoped_pool or None)
            else:
                current_obj_id = next_obj_id

        cumulative_completed_count = len(executed_receipts) + len(prior_verified_in_scope)
        if halt_status is not None:
            overall_status = halt_status
        elif cumulative_completed_count >= max_objectives or (auto_select and current_obj_id is None and cumulative_completed_count > 0):
            overall_status = "CAMPAIGN_COMPLETED"
            halt_reason = "APPROVED_BOUNDARY_REACHED"
        else:
            overall_status = "CAMPAIGN_PARTIAL"
            halt_reason = halt_reason or "NO_FURTHER_ELIGIBLE_OBJECTIVES"

        # Stage next eligible roadmap objective cleanly via RoadmapSelector WITHOUT executing beyond boundary
        next_prepared = self.prepare_next_eligible_objective(current_obj_id)
        try:
            j_snapshot = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path.exists() else {"executions": {}}
            roadmap_items = roadmap_pool or [
                {
                    "objective_id": oid,
                    "target_files": sp.get("target_files", []),
                    "dependencies": sp.get("dependencies", []),
                }
                for oid, sp in ALLOWLISTED_OBJECTIVES.items()
                if oid.startswith("AUTODEV-OBJ-")
            ]
            selector_next = _roadmap_selector.select_next_eligible(roadmap_items, j_snapshot, approved_objective_ids)
        except Exception:
            selector_next = current_obj_id

        result: Dict[str, Any] = {
            "status": overall_status,
            "halt_reason": halt_reason,
            "campaign_id": effective_campaign_id,
            "journal_kind": "SIMULATED" if self.mock_provider else "LIVE_GENUINE",
            "executed_objectives": [r["objective_id"] for r in executed_receipts],
            "prior_verified_in_scope": [p["objective_id"] for p in prior_verified_in_scope],
            "completed_count": len(executed_receipts),
            "cumulative_completed_count": cumulative_completed_count,
            "max_objectives": max_objectives,
            "receipts": executed_receipts,
            "recoveries": recoveries,
            "unresolved_holds": self._inspect_unresolved_holds(),
            "working_set_mb": self._current_working_set_mb(),
            "next_pending_objective": current_obj_id,
            "selector_next_eligible": selector_next,
            "registered_free_providers": _provider_registry.list_providers(),
            "consensus_verifier_active": _consensus_verifier is not None,
            "next_prepared_objective": next_prepared,
        }
        review = self.generate_post_campaign_acceptance_review(result)
        result["acceptance_review"] = review

        # Automatic terminal campaign reporting to FounderAttentionQueue (no mid-campaign spam)
        if emit_terminal_report:
            try:
                from .attention import AttentionCategory, FounderAttentionQueue

                attn = FounderAttentionQueue(workspace_root=str(self.workspace_root))
                is_ok = overall_status == "CAMPAIGN_COMPLETED"
                attn.raise_item(
                    category=AttentionCategory.MILESTONE_COMPLETED if is_ok else AttentionCategory.TASK_BLOCKED,
                    milestone_id=effective_campaign_id,
                    reason=(
                        f"Autonomous Campaign '{effective_campaign_id}': {overall_status}. "
                        f"Executed {len(executed_receipts)} objective(s) ({result['executed_objectives']}); "
                        f"classification={review.get('acceptance_classification')}; "
                        f"halt_reason={halt_reason}."
                    ),
                    required_action=(
                        "Review staged candidate(s) in Activity / Approvals or authorize live run."
                        if is_ok
                        else f"Inspect halt reason: {halt_reason}"
                    ),
                    evidence_path=str(review.get("review_report_path") or ""),
                    notify=False,
                )
            except Exception as attn_err:
                logger.debug(f"Non-blocking terminal report emission error: {attn_err}")

        return result
