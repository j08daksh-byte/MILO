"""
MILO Core Intelligence — Cost-Aware Planner & Dynamic Model Routing Evaluator.

Enforces:
1. $0.00 cost baseline: Deterministic execution takes absolute precedence whenever AI reasoning is unnecessary.
2. Dynamic model routing according to `config/model_routing.json` and CFO MILO Governance:
   - Tier 1 Default: Gemini 3.8 Flash (Routine coding, inspection, test gen, standard tasks)
   - Tier 2 Escalation: Claude Sonnet Thinking (Difficult architecture, multi-file debugging, high uncertainty)
   - Tier 3 Critical: Claude Opus Thinking (Founder-approved critical escalation only; never routine)
3. Zero-spend budget enforcement: Paid calls require explicit permission; unapproved paid calls are rejected.
4. Payload pruning on escalation.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .decomposer import ObjectivePlanDAG, Subtask

logger = logging.getLogger("milo.intelligence.planner")


@dataclass
class ModelRoutingDecision:
    subtask_id: str
    selected_tier: str
    model_id: str
    display_name: str
    cost_tier: str
    execution_fidelity: str  # "deterministic_code", "simulated_ai", "mock"
    estimated_cost_usd: float
    is_escalation: bool
    requires_permission: bool
    permission_granted: bool
    routing_reason: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class CostAwarePlanner:
    """Evaluates task complexity, quotas, permissions, and routes execution cost-effectively."""

    DEFAULT_ROUTING_CONFIG: Dict[str, Any] = {
        "budget_and_permissions": {
            "auto_spend_api_money": False,
            "require_permission_for_paid_tier": True,
            "configured_budget_limit_usd": 0.00,
        },
        "tiers": {
            "tier_1_default": {
                "model_id": "gemini-4-hydrogen-medium",
                "display_name": "Gemini 4 Hydrogen (Medium)",
                "cost_tier": "standard/free/default",
            },
            "tier_2_advanced_reasoning": {
                "model_id": "gemini-4-hydrogen-high",
                "display_name": "Gemini 4 Hydrogen (High)",
                "cost_tier": "elevated",
            },
            "tier_3_critical_escalation": {
                "model_id": "gemini-4-hydrogen-xhigh",
                "display_name": "Gemini 4 Hydrogen (XHigh)",
                "cost_tier": "maximum",
            },
            "independent_reviewer_fallback": {
                "model_id": "gemini-4-hydrogen-high",
                "display_name": "Gemini 4 Hydrogen (High)",
                "cost_tier": "fallback",
            },
        },
    }

    def __init__(self, workspace_root: Path, config_path: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.config_path = config_path or (self.workspace_root / "config" / "model_routing.json")
        self.routing_config = self._load_routing_config()

    def _load_routing_config(self) -> Dict[str, Any]:
        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Failed to parse {self.config_path}: {e}. Using default routing config.")
        return self.DEFAULT_ROUTING_CONFIG

    def evaluate_subtask_routing(
        self,
        subtask: Subtask,
        retry_count: int = 0,
        residual_uncertainty: float = 0.0,
        founder_approved_paid: bool = False,
    ) -> ModelRoutingDecision:
        """
        Determines the optimal model tier and execution fidelity for a given subtask.
        Prioritizes deterministic execution ($0.00 spend) whenever algorithmic code exists.
        """
        tiers = self.routing_config.get("tiers", {})
        budget_perms = self.routing_config.get("budget_and_permissions", {})
        budget_limit = budget_perms.get("configured_budget_limit_usd", 0.0)

        # 1. Deterministic capabilities: 100% deterministic code, zero model spend
        deterministic_capabilities = {
            "context_retrieval",
            "site_builder",
            "verification",
            "deliverable",
            "personal_assistant",
            "system_task",
        }

        if subtask.capability in deterministic_capabilities:
            t1 = tiers.get("tier_1_default", {})
            return ModelRoutingDecision(
                subtask_id=subtask.subtask_id,
                selected_tier="tier_1_default",
                model_id=t1.get("model_id", "gemini-4-hydrogen-medium"),
                display_name=t1.get("display_name", "Gemini 4 Hydrogen (Medium)"),
                cost_tier=t1.get("cost_tier", "standard/free/default"),
                execution_fidelity="deterministic_code",
                estimated_cost_usd=0.00,
                is_escalation=False,
                requires_permission=False,
                permission_granted=True,
                routing_reason="Capability supports deterministic execution; routing to local code at $0.00 spend.",
            )

        # 2. Check for escalation condition (high uncertainty or multiple failures)
        is_high_uncertainty = residual_uncertainty > 0.65
        is_repeated_failure = retry_count >= 2

        if (is_high_uncertainty or is_repeated_failure) and not is_repeated_failure >= 4:
            t2 = tiers.get("tier_2_advanced_reasoning", {})
            # Check permissions
            req_perm = budget_perms.get("require_permission_for_paid_tier", True)
            cost_est = 0.00 if budget_limit == 0.0 else 0.02
            perm_granted = founder_approved_paid or (not req_perm)

            return ModelRoutingDecision(
                subtask_id=subtask.subtask_id,
                selected_tier="tier_2_advanced_reasoning",
                model_id=t2.get("model_id", "gemini-4-hydrogen-high"),
                display_name=t2.get("display_name", "Gemini 4 Hydrogen (High)"),
                cost_tier=t2.get("cost_tier", "elevated"),
                execution_fidelity="simulated_ai" if not perm_granted else "model_call",
                estimated_cost_usd=0.00 if not perm_granted else cost_est,
                is_escalation=True,
                requires_permission=req_perm,
                permission_granted=perm_granted,
                routing_reason=(
                    f"Escalation triggered (retries={retry_count}, uncertainty={residual_uncertainty:.2f}). "
                    + ("Paid tier permission granted." if perm_granted else "Operating under free baseline policy ($0.00 spend).")
                ),
            )

        # 3. Default Tier 1 execution
        t1 = tiers.get("tier_1_default", {})
        return ModelRoutingDecision(
            subtask_id=subtask.subtask_id,
            selected_tier="tier_1_default",
            model_id=t1.get("model_id", "gemini-4-hydrogen-medium"),
            display_name=t1.get("display_name", "Gemini 4 Hydrogen (Medium)"),
            cost_tier=t1.get("cost_tier", "standard/free/default"),
            execution_fidelity="deterministic_code",
            estimated_cost_usd=0.00,
            is_escalation=False,
            requires_permission=False,
            permission_granted=True,
            routing_reason="Standard routine task; executing on Tier 1 default baseline ($0.00 spend).",
        )

    def optimize_plan(self, dag: ObjectivePlanDAG, founder_approved_paid: bool = False) -> ObjectivePlanDAG:
        """Annotates all subtasks in the DAG with optimal model tiers, fidelity, and cost."""
        total_estimated_cost = 0.0
        for st in dag.subtasks.values():
            decision = self.evaluate_subtask_routing(
                subtask=st,
                retry_count=st.retry_count,
                founder_approved_paid=founder_approved_paid,
            )
            st.assigned_tier = decision.selected_tier
            st.fidelity = decision.execution_fidelity
            st.estimated_cost_usd = decision.estimated_cost_usd
            total_estimated_cost += decision.estimated_cost_usd

        logger.info(f"Optimized DAG '{dag.objective_id}': Total estimated cost = ${total_estimated_cost:.4f}")
        return dag
