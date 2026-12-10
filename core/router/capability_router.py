"""
MILO Core — Unified Task-Aware Capability & Intelligence Router.

Routes founder objectives, chat queries, and coding tasks through one unified
eligibility and ranking engine across:
- Local deterministic handlers (`deterministic-python`, $0.00 / 0 tokens)
- Authenticated Antigravity CLI workers (`gemini-4-hydrogen-*`)
- Free-tier external API adapters (`gemini_api`, `openrouter`, `cerebras`, `groq`)
- Local private runtimes (`ollama` when installed and hardware-suitable)

Enforces task fit, complexity, privacy/data classification, authorization,
quota, credential presence vs runtime eligibility, $0.00 budget, and observed
quality/latency without creating a duplicate router.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..council.economy import EconomyMode, TokenQuotaEconomy
from ..council.models import CouncilTier, TaskComplexity
from ..council.router import ModelRouter
from ..economy.provider_quota_telemetry import HealthStatus, ProviderQuotaTelemetry
from ..security.local_credential_store import LocalCredentialStore, detect_secret_in_text

logger = logging.getLogger("milo.router.capability")


class CapabilityType(str, Enum):
    WEBSITE_BUILDER = "website_builder"
    PERSONAL_ASSISTANT = "personal_assistant"
    SUPERVISOR_DEV_GOAL = "supervisor_dev_goal"
    DECISION_AUDIT = "decision_audit"
    SYSTEM_TELEMETRY = "system_telemetry"


class ExecutionFidelity(str, Enum):
    REAL_BROWSER_HEADLESS = "REAL_BROWSER_HEADLESS"
    REAL_SCHEDULER_TIMER = "REAL_SCHEDULER_TIMER"
    REAL_DISK_PERSISTENCE = "REAL_DISK_PERSISTENCE"
    DETERMINISTIC_SYNTHESIS = "DETERMINISTIC_SYNTHESIS"
    MOCKED_TEST_ONLY = "MOCKED_TEST_ONLY"


class DataClassification(str, Enum):
    PUBLIC_SYNTHETIC = "PUBLIC_SYNTHETIC"
    INTERNAL_WORKSPACE = "INTERNAL_WORKSPACE"
    CONFIDENTIAL_PRIVATE = "CONFIDENTIAL_PRIVATE"


class TaskCategory(str, Enum):
    DETERMINISTIC_LOCAL = "DETERMINISTIC_LOCAL"
    CONVERSATION_QA = "CONVERSATION_QA"
    STRUCTURED_PLANNING = "STRUCTURED_PLANNING"
    COMPLEX_CODING = "COMPLEX_CODING"
    SENSITIVE_PRIVATE = "SENSITIVE_PRIVATE"
    INDEPENDENT_REVIEW = "INDEPENDENT_REVIEW"


@dataclass
class RoutedCapabilityPlan:
    objective_id: str
    raw_prompt: str
    primary_capability: CapabilityType
    secondary_capabilities: List[CapabilityType]
    required_fidelities: List[ExecutionFidelity]
    routing_reason: str
    target_modules: List[str]
    model_routing_tier: str
    estimated_cost_usd: float = 0.00
    founder_approved_required: bool = True

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["primary_capability"] = self.primary_capability.value
        d["secondary_capabilities"] = [c.value for c in self.secondary_capabilities]
        d["required_fidelities"] = [f.value for f in self.required_fidelities]
        return d


@dataclass
class CandidateEvaluation:
    provider_id: str
    model_id: str
    agent_role: str
    effort: str
    eligible: bool
    active_verified: bool
    credential_present: bool
    score: float
    rejected_reasons: List[str] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class IntelligenceRouteDecision:
    task_category: TaskCategory
    complexity: TaskComplexity
    data_classification: DataClassification
    selected_provider: Optional[str]
    selected_model: Optional[str]
    selected_effort: str
    selected_agent: str
    selected_tools: List[str]
    privacy_compatible: bool
    requires_independent_review: bool
    estimated_cost_usd: float
    decision_reason: str
    onboarding_required: bool
    onboarding_action: Dict[str, Any] = field(default_factory=dict)
    candidates: List[CandidateEvaluation] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_category": self.task_category.value,
            "complexity": self.complexity.value,
            "data_classification": self.data_classification.value,
            "selected_provider": self.selected_provider,
            "selected_model": self.selected_model,
            "selected_effort": self.selected_effort,
            "selected_agent": self.selected_agent,
            "selected_tools": list(self.selected_tools),
            "privacy_compatible": self.privacy_compatible,
            "requires_independent_review": self.requires_independent_review,
            "estimated_cost_usd": self.estimated_cost_usd,
            "decision_reason": self.decision_reason,
            "onboarding_required": self.onboarding_required,
            "onboarding_action": dict(self.onboarding_action),
            "candidates": [c.to_dict() for c in self.candidates],
        }


class CapabilityRouter:
    """Unified router mapping founder tasks to MILO capabilities, providers, models, agents, and tools."""

    WEBSITE_KEYWORDS = [
        "website", "site", "portal", "landing", "page", "showcase",
        "atelier", "radar", "dashboard", "ui", "frontend", "html",
    ]
    ASSISTANT_KEYWORDS = [
        "remind", "reminder", "deadline", "briefing", "objective",
        "priority", "prioritize", "blocker", "track", "milestone", "session",
    ]
    DEV_GOAL_KEYWORDS = [
        "fix", "bug", "patch", "refactor", "supervisor", "test",
        "regression", "soak", "bridge", "inbox", "daemon",
    ]
    DECISION_KEYWORDS = [
        "approve", "reject", "proposal", "gate", "decision", "audit", "review",
    ]

    _PRIVATE_PATH_RE = re.compile(
        r"(?i)(\.env|credentials|secret|password|private\s+source|vault|dpapi|token|e:\\milo|core/|scripts/|config/)"
    )
    _CODING_RE = re.compile(
        r"\b(refactor|implement|patch|bug|debug|architecture|multi-file|codebase|unit test|pytest|pull request|commit)\b",
        re.IGNORECASE,
    )
    _PLANNING_RE = re.compile(
        r"\b(plan|roadmap|strategy|prioritize|design|compare|break down|decompose|schedule|workflow)\b",
        re.IGNORECASE,
    )
    _REVIEW_RE = re.compile(
        r"\b(security audit|independent review|critical review|verify risk|high-stakes|consequential)\b",
        re.IGNORECASE,
    )

    @classmethod
    def classify_data_privacy(cls, prompt: str, explicit: Optional[DataClassification] = None) -> DataClassification:
        """
        Fail-safe privacy classification:
        - Private/secret/source markers -> CONFIDENTIAL_PRIVATE
        - Explicit PUBLIC_SYNTHETIC override or explicit '[PUBLIC_SYNTHETIC]' marker -> PUBLIC_SYNTHETIC
        - Explicit workspace/milestone/repo context -> INTERNAL_WORKSPACE
        - Default for all unclassified personal/unknown text -> CONFIDENTIAL_PRIVATE
        """
        if explicit is not None:
            return explicit
        raw = prompt or ""
        if detect_secret_in_text(raw) or cls._PRIVATE_PATH_RE.search(raw):
            return DataClassification.CONFIDENTIAL_PRIVATE
        if "[PUBLIC_SYNTHETIC]" in raw.upper():
            return DataClassification.PUBLIC_SYNTHETIC
        lower = raw.lower()
        if any(w in lower for w in ("workspace", "briefing", "milestone", "proposal", "task", "milo", "repo")):
            return DataClassification.INTERNAL_WORKSPACE
        return DataClassification.CONFIDENTIAL_PRIVATE

    @classmethod
    def classify_task_and_complexity(
        cls,
        prompt: str,
        *,
        has_local_deterministic_handler: bool = False,
        requires_coding_tools: Optional[bool] = None,
        consequential: bool = False,
        high_risk: bool = False,
        data_classification: DataClassification = DataClassification.PUBLIC_SYNTHETIC,
    ) -> Tuple[TaskCategory, TaskComplexity, bool]:
        model_router = ModelRouter()
        is_coding = (
            requires_coding_tools
            if requires_coding_tools is not None
            else bool(cls._CODING_RE.search(prompt or ""))
        )
        complexity = model_router.should_escalate(
            task_prompt=prompt or "",
            requires_multi_file=is_coding and any(w in (prompt or "").lower() for w in ("multi-file", "architecture", "refactor", "system")),
            residual_uncertainty=3 if high_risk else 1,
            consequential=consequential,
        )

        if has_local_deterministic_handler:
            return TaskCategory.DETERMINISTIC_LOCAL, TaskComplexity.SIMPLE, False
        if high_risk or cls._REVIEW_RE.search(prompt or ""):
            return TaskCategory.INDEPENDENT_REVIEW, TaskComplexity.COMPLEX, is_coding
        if is_coding:
            if complexity == TaskComplexity.SIMPLE:
                complexity = TaskComplexity.MODERATE
            return TaskCategory.COMPLEX_CODING, complexity, True
        if data_classification == DataClassification.CONFIDENTIAL_PRIVATE:
            return TaskCategory.SENSITIVE_PRIVATE, complexity, False
        if cls._PLANNING_RE.search(prompt or "") or complexity != TaskComplexity.SIMPLE:
            return TaskCategory.STRUCTURED_PLANNING, complexity if complexity != TaskComplexity.SIMPLE else TaskComplexity.MODERATE, False
        return TaskCategory.CONVERSATION_QA, complexity, False

    @classmethod
    def select_intelligence_route(
        cls,
        prompt: str,
        *,
        workspace_root: Optional[Path | str] = None,
        has_local_deterministic_handler: bool = False,
        requires_coding_tools: Optional[bool] = None,
        data_classification: Optional[DataClassification] = None,
        consequential: bool = False,
        high_risk: bool = False,
        speed_priority: bool = False,
        economy: Optional[TokenQuotaEconomy] = None,
        telemetry: Optional[ProviderQuotaTelemetry] = None,
        credential_inventory: Optional[Dict[str, Any]] = None,
        allow_training_provider_for_internal: bool = False,
        probe_runtime: bool = True,
    ) -> IntelligenceRouteDecision:
        """
        Select the single best eligible (provider, model, agent, tools) route
        across task, complexity, quality, speed, quota, cost ($0.00), and privacy.
        """
        ws = Path(workspace_root).resolve() if workspace_root else None
        privacy = cls.classify_data_privacy(prompt, explicit=data_classification)
        category, complexity, needs_tools = cls.classify_task_and_complexity(
            prompt,
            has_local_deterministic_handler=has_local_deterministic_handler,
            requires_coding_tools=requires_coding_tools,
            consequential=consequential,
            high_risk=high_risk,
            data_classification=privacy,
        )

        # Tier 0: Deterministic local handlers win immediately ($0.00, 0 LLM tokens)
        if category == TaskCategory.DETERMINISTIC_LOCAL:
            return IntelligenceRouteDecision(
                task_category=category,
                complexity=TaskComplexity.SIMPLE,
                data_classification=privacy,
                selected_provider="deterministic-python",
                selected_model="deterministic-python",
                selected_effort="none",
                selected_agent="local_tool_handler",
                selected_tools=["local_validated_handler"],
                privacy_compatible=True,
                requires_independent_review=False,
                estimated_cost_usd=0.0,
                decision_reason="Deterministic local handler matches request at 0 tokens and $0.00 spend.",
                onboarding_required=False,
                candidates=[
                    CandidateEvaluation(
                        provider_id="deterministic-python",
                        model_id="deterministic-python",
                        agent_role="local_tool_handler",
                        effort="none",
                        eligible=True,
                        active_verified=True,
                        credential_present=True,
                        score=100.0,
                        notes="Zero-token local deterministic execution.",
                    )
                ],
            )

        if credential_inventory is None:
            store = LocalCredentialStore(ws or Path.cwd())
            inventory = store.presence_inventory(probe_runtime=probe_runtime)
        else:
            inventory = credential_inventory

        # Check EconomyMode fail-closed quota gate
        econ_blocked_reason = ""
        t1_headroom = True
        t2_headroom = True
        if economy is not None:
            if economy.mode == EconomyMode.OFFLINE:
                econ_blocked_reason = "EconomyMode is OFFLINE (remote model calls disabled)."
            elif economy.mode == EconomyMode.PAUSED_QUOTA:
                econ_blocked_reason = f"EconomyMode is PAUSED_QUOTA ({economy._paused_reason or 'quota exhausted'})."
            else:
                t1_headroom = economy.ledger.check_headroom(CouncilTier.TIER_1_DEFAULT.value)
                t2_headroom = economy.ledger.check_headroom(CouncilTier.TIER_2_ADVANCED.value)
                if not t1_headroom:
                    econ_blocked_reason = "Local 5-hour Tier 1 soft token threshold reached."

        # Choose target Antigravity model/effort according to complexity & speed
        if complexity == TaskComplexity.COMPLEX and t2_headroom:
            agy_model = "gemini-4-hydrogen-high" if not (consequential and high_risk) else "gemini-4-hydrogen-xhigh"
            agy_effort = "xhigh" if agy_model.endswith("-xhigh") else "high"
        elif complexity == TaskComplexity.MODERATE:
            agy_model = "gemini-4-hydrogen-medium"
            agy_effort = "medium"
        else:
            agy_model = "gemini-4-hydrogen-low" if speed_priority else "gemini-4-hydrogen-medium"
            agy_effort = "low" if agy_model.endswith("-low") else "medium"

        ollama_models = list(
            ((inventory.get("providers") or {}).get("ollama") or {}).get("models_installed")
            or (inventory.get("cli_status") or {}).get("ollama_models")
            or []
        )
        ollama_model = str(ollama_models[0]) if ollama_models else "llama3.2:3b"

        candidate_specs: List[Tuple[str, str, str, str]] = [
            ("ollama", ollama_model, "advisory_model", "local"),
            (
                "antigravity",
                agy_model,
                "antigravity_coding_worker" if needs_tools else "advisory_model",
                agy_effort,
            ),
            (
                "codex",
                str(((inventory.get("providers") or {}).get("codex") or {}).get("default_model") or "gpt-6-luna"),
                "codex_independent_reviewer" if category == TaskCategory.INDEPENDENT_REVIEW else "codex_coding_worker",
                "medium" if complexity != TaskComplexity.COMPLEX else "high",
            ),
            (
                "gemini_api",
                "gemini-2.5-flash-lite" if speed_priority else "gemini-2.5-flash",
                "advisory_model",
                "low" if speed_priority else "medium",
            ),
            ("openrouter", "meta-llama/llama-3.3-70b-instruct:free", "advisory_model", "medium"),
            ("cerebras", "llama-3.3-70b", "advisory_model", "medium"),
            (
                "groq",
                "openai/gpt-oss-120b",
                "independent_reviewer" if category == TaskCategory.INDEPENDENT_REVIEW else "advisory_model",
                "medium",
            ),
        ]

        providers_map = inventory.get("providers") or {}
        evals: List[CandidateEvaluation] = []

        for pid, model_id, agent_role, effort in candidate_specs:
            pinfo = providers_map.get(pid) or {}
            cred_present = bool(pinfo.get("credential_present"))
            base_eligible = bool(pinfo.get("eligible"))
            active_verified = bool(pinfo.get("active_verified"))
            may_train = bool(pinfo.get("may_train_on_free_tier", False))
            supports_tools = bool(pinfo.get("supports_workspace_tools", False))

            reasons: List[str] = []
            if not base_eligible:
                reasons.append(str(pinfo.get("block_reason") or f"Provider '{pid}' is not eligible."))

            # Remote quota economy check (does not block local ollama)
            if pid != "ollama" and econ_blocked_reason:
                reasons.append(econ_blocked_reason)

            # Tool capability check
            if needs_tools and not supports_tools:
                reasons.append("missing_workspace_tool_support")

            # Data privacy check
            if may_train:
                if privacy == DataClassification.CONFIDENTIAL_PRIVATE:
                    reasons.append("privacy_policy_blocked: CONFIDENTIAL_PRIVATE cannot route to training-eligible free tier.")
                elif privacy == DataClassification.INTERNAL_WORKSPACE and not allow_training_provider_for_internal:
                    reasons.append("privacy_policy_blocked: internal workspace data restricted from free training route.")

            # Telemetry health / cooldown / latency check
            tel_snap = None
            if telemetry is not None and pid in telemetry.list_providers():
                tel_snap = telemetry.get_provider_snapshot(pid)
                if not tel_snap.available or tel_snap.status in (HealthStatus.COOLDOWN, HealthStatus.EXHAUSTED):
                    reasons.append(
                        f"telemetry_{tel_snap.status.value}: {tel_snap.cooldown_reason or 'cooldown/exhausted'}"
                    )

            eligible = len(reasons) == 0
            score = 0.0
            if eligible:
                # Task fit + quality + speed + privacy + observed telemetry scoring
                score = 50.0
                if pid == "ollama":
                    score += 20.0 if privacy == DataClassification.CONFIDENTIAL_PRIVATE else 5.0
                elif pid == "antigravity":
                    score += 35.0 if needs_tools else 18.0
                    if privacy == DataClassification.CONFIDENTIAL_PRIVATE:
                        score += 15.0
                    if complexity == TaskComplexity.COMPLEX:
                        score += 10.0
                elif pid == "codex":
                    if category == TaskCategory.INDEPENDENT_REVIEW:
                        score += 34.0  # Prefer cross-provider family for independent verification
                    elif needs_tools or category == TaskCategory.COMPLEX_CODING:
                        score += 33.0
                    else:
                        score += 14.0
                    if privacy == DataClassification.CONFIDENTIAL_PRIVATE:
                        score += 12.0
                elif pid == "gemini_api":
                    score += 24.0 if category in (TaskCategory.CONVERSATION_QA, TaskCategory.STRUCTURED_PLANNING) else 10.0
                    if speed_priority:
                        score += 8.0
                elif pid == "openrouter":
                    score += 20.0 if category in (TaskCategory.CONVERSATION_QA, TaskCategory.STRUCTURED_PLANNING) else 8.0
                elif pid == "cerebras":
                    score += 18.0 if category in (TaskCategory.CONVERSATION_QA, TaskCategory.STRUCTURED_PLANNING) else 8.0
                    if speed_priority:
                        score += 6.0
                elif pid == "groq":
                    if not needs_tools and category in (TaskCategory.CONVERSATION_QA, TaskCategory.STRUCTURED_PLANNING, TaskCategory.SENSITIVE_PRIVATE):
                        score += 30.0
                        if speed_priority:
                            score += 10.0

                if not may_train:
                    score += 6.0  # privacy margin bonus
                if active_verified:
                    score += 4.0  # observed reachable endpoint over unverified key alone

                if tel_snap is not None:
                    score += max(0.0, (tel_snap.success_rate - 0.5) * 20.0)
                    if tel_snap.status == HealthStatus.DEGRADED:
                        score -= 15.0
                    if tel_snap.avg_latency_ms is not None and tel_snap.avg_latency_ms > 4000.0:
                        score -= 8.0

            evals.append(
                CandidateEvaluation(
                    provider_id=pid,
                    model_id=model_id,
                    agent_role=agent_role,
                    effort=effort,
                    eligible=eligible,
                    active_verified=active_verified,
                    credential_present=cred_present,
                    score=round(score, 2),
                    rejected_reasons=reasons,
                    notes=str(pinfo.get("privacy_note") or ""),
                )
            )

        eligible_sorted = sorted([c for c in evals if c.eligible], key=lambda c: c.score, reverse=True)
        chosen = eligible_sorted[0] if eligible_sorted else None

        requires_review = bool(consequential or high_risk or category == TaskCategory.INDEPENDENT_REVIEW)
        tools = ["workspace_coding_tools"] if needs_tools else ["read_only_typed_intent"]
        onboarding = LocalCredentialStore.format_onboarding_action(
            inventory,
            need_reason="No eligible external AI credential or local runtime available."
            if chosen is None
            else "Optional free-tier API keys can expand fast chat/independent review capacity.",
        )

        if chosen is None:
            reason = (
                "No eligible AI provider passed policy, quota, privacy, and credential gates; "
                "failing closed with minimal secure local onboarding guidance."
            )
            return IntelligenceRouteDecision(
                task_category=category,
                complexity=complexity,
                data_classification=privacy,
                selected_provider=None,
                selected_model=None,
                selected_effort="none",
                selected_agent="onboarding_blocker",
                selected_tools=[],
                privacy_compatible=True,
                requires_independent_review=requires_review,
                estimated_cost_usd=0.0,
                decision_reason=reason,
                onboarding_required=True,
                onboarding_action=onboarding,
                candidates=evals,
            )

        reason = (
            f"Selected '{chosen.provider_id}' ({chosen.model_id}, effort={chosen.effort}) as '{chosen.agent_role}' "
            f"for {category.value}/{complexity.value} under {privacy.value} privacy at $0.00."
        )
        return IntelligenceRouteDecision(
            task_category=category,
            complexity=complexity,
            data_classification=privacy,
            selected_provider=chosen.provider_id,
            selected_model=chosen.model_id,
            selected_effort=chosen.effort,
            selected_agent=chosen.agent_role,
            selected_tools=tools,
            privacy_compatible=True,
            requires_independent_review=requires_review,
            estimated_cost_usd=0.0,
            decision_reason=reason,
            onboarding_required=False,
            onboarding_action=onboarding if onboarding.get("optional_expansion") else {},
            candidates=evals,
        )

    @classmethod
    def route_objective(cls, objective_text: str, objective_id: str = "OBJ-ROUTED") -> RoutedCapabilityPlan:
        text = objective_text.lower()

        is_site = any(k in text for k in cls.WEBSITE_KEYWORDS)
        is_assistant = any(k in text for k in cls.ASSISTANT_KEYWORDS) or bool(
            re.search(r"\b(p[0-3]|#\w+|by \d{4}-\d{2}-\d{2})\b", text)
        )
        is_dev = any(k in text for k in cls.DEV_GOAL_KEYWORDS)
        is_decision = any(k in text for k in cls.DECISION_KEYWORDS)

        secondary: List[CapabilityType] = []
        fidelities: List[ExecutionFidelity] = [ExecutionFidelity.REAL_DISK_PERSISTENCE]

        # Determine primary and secondary capabilities
        if is_site and is_assistant:
            primary = CapabilityType.WEBSITE_BUILDER
            secondary.append(CapabilityType.PERSONAL_ASSISTANT)
            fidelities.append(ExecutionFidelity.REAL_BROWSER_HEADLESS)
            fidelities.append(ExecutionFidelity.REAL_SCHEDULER_TIMER)
            fidelities.append(ExecutionFidelity.DETERMINISTIC_SYNTHESIS)
            reason = "Detected combined Founder Objective: multi-domain website synthesis with personal deadline tracking."
            modules = [
                "core.assistant.natural_language_parser",
                "core.assistant.personal_objectives",
                "core.assistant.reminder_manager",
                "core.assistant.scheduler",
                "core.site_builder.dynamic_generator",
                "core.site_builder.preview_server",
                "core.task_store.TaskStore",
            ]
        elif is_site:
            primary = CapabilityType.WEBSITE_BUILDER
            fidelities.append(ExecutionFidelity.REAL_BROWSER_HEADLESS)
            fidelities.append(ExecutionFidelity.DETERMINISTIC_SYNTHESIS)
            reason = "Detected standalone website generation request."
            modules = [
                "core.site_builder.dynamic_generator",
                "core.site_builder.preview_server",
                "core.task_store.TaskStore",
            ]
        elif is_assistant:
            primary = CapabilityType.PERSONAL_ASSISTANT
            fidelities.append(ExecutionFidelity.REAL_SCHEDULER_TIMER)
            fidelities.append(ExecutionFidelity.DETERMINISTIC_SYNTHESIS)
            reason = "Detected personal assistant objective or deadline reminder query."
            modules = [
                "core.assistant.personal_objectives",
                "core.assistant.reminder_manager",
                "core.assistant.scheduler",
                "core.assistant.executive_briefing",
            ]
        elif is_dev:
            primary = CapabilityType.SUPERVISOR_DEV_GOAL
            fidelities.append(ExecutionFidelity.DETERMINISTIC_SYNTHESIS)
            reason = "Detected internal development or supervisor goal query."
            modules = ["core.coordinator.MiloCoordinator", "core.task_store.TaskStore"]
        elif is_decision:
            primary = CapabilityType.DECISION_AUDIT
            fidelities.append(ExecutionFidelity.DETERMINISTIC_SYNTHESIS)
            reason = "Detected founder decision or approval gate review."
            modules = ["core.assistant.decision_summaries", "core.self_dev.gate.FounderApprovalGate"]
        else:
            primary = CapabilityType.PERSONAL_ASSISTANT
            fidelities.append(ExecutionFidelity.DETERMINISTIC_SYNTHESIS)
            reason = "Defaulting to personal assistant objective intake."
            modules = ["core.assistant.personal_objectives"]

        model_tier = "Tier 1: Deterministic Dynamic Synthesis & Local Verification ($0.00 spend)"

        return RoutedCapabilityPlan(
            objective_id=objective_id,
            raw_prompt=objective_text,
            primary_capability=primary,
            secondary_capabilities=secondary,
            required_fidelities=fidelities,
            routing_reason=reason,
            target_modules=modules,
            model_routing_tier=model_tier,
            estimated_cost_usd=0.00,
            founder_approved_required=True,
        )
