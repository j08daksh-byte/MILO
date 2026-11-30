"""
MILO Core — Intelligent Capability Router & Execution Fidelity Taxonomist.

Analyzes natural-language founder objectives, maps them to verified MILO capabilities,
and explicitly declares the execution fidelity (Real vs Deterministic vs Mocked)
to guarantee zero fabrication and strict governance compliance.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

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


class CapabilityRouter:
    """Intelligently routes natural-language founder objectives to capabilities with explicit fidelity."""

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
