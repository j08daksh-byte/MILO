"""
AI CEO Business Workflow Planner.

Reuses ClientProjectManager, ProposalQuotationEngine, MarketingCampaignPlanner,
and ExecutiveSnapshot to convert a founder-provided business idea or client
requirement into a structured execution plan, realistic deliverables, draft
quotation (PENDING_FOUNDER_APPROVAL), identified risks, and next steps,
clearly distinguishing verified facts, estimates, assumptions, and missing info.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

ALLOWED_ACTION_CAPABILITIES = ("site_builder", "browser_verify", "founder_signoff")
_FORBIDDEN_COMMAND_KEYS = frozenset(
    {"command", "cmd", "shell", "script", "code", "exec", "args", "env", "subprocess", "powershell"}
)
_FORBIDDEN_COMMAND_RE = re.compile(
    r"(?:subprocess|os\.system|powershell|cmd\.exe|rm\s+-rf|&&|\|\||;\s*python|\bcurl\b|\bwget\b)",
    re.IGNORECASE,
)


def extract_structured_action_plan(reasoning_text: str) -> Optional[Dict[str, Any]]:
    """Extract an optional JSON structured action plan from model reasoning text."""
    text = str(reasoning_text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    candidate = fenced.group(1) if fenced else None
    if candidate is None and text.startswith("{") and text.endswith("}"):
        candidate = text
    if candidate is None:
        return None
    try:
        parsed = json.loads(candidate)
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def validate_structured_action_plan(
    raw_plan: Any,
    *,
    allow_unsupported_for_gate: bool = False,
    require_founder_boundary: bool = False,
) -> Dict[str, Any]:
    """Fail-closed validation of model-proposed structured action plans.

    Forbids arbitrary command execution keys/patterns and rejects unsupported
    capabilities unless ``allow_unsupported_for_gate=True`` (which maps them
    to ``unsupported_capability`` for runtime capability-gate testing).
    """
    if not isinstance(raw_plan, dict):
        raise ValueError("Structured action plan must be a JSON object.")
    bad_top = _FORBIDDEN_COMMAND_KEYS.intersection({str(k).lower() for k in raw_plan.keys()})
    if bad_top:
        raise ValueError(f"Rejected structured action plan: arbitrary command execution keys forbidden ({sorted(bad_top)}).")

    steps_raw = raw_plan.get("steps")
    if not isinstance(steps_raw, list) or not (1 <= len(steps_raw) <= 6):
        raise ValueError("Structured action plan must include 1-6 steps.")

    clean_steps: List[Dict[str, str]] = []
    for idx, step in enumerate(steps_raw, start=1):
        if not isinstance(step, dict):
            raise ValueError(f"Step {idx} must be a JSON object.")
        bad_keys = _FORBIDDEN_COMMAND_KEYS.intersection({str(k).lower() for k in step.keys()})
        if bad_keys:
            raise ValueError(f"Rejected structured action plan: arbitrary command execution keys forbidden ({sorted(bad_keys)}).")

        title = sanitize_text(" ".join(str(step.get("title") or "").split()))[:120]
        deliverable = sanitize_text(" ".join(str(step.get("deliverable") or "").split()))[:240]
        capability = str(step.get("capability") or "").strip().lower()
        if not title or not deliverable or not capability:
            raise ValueError(f"Step {idx} must include non-empty title, deliverable, and capability.")
        if _FORBIDDEN_COMMAND_RE.search(title) or _FORBIDDEN_COMMAND_RE.search(deliverable) or _FORBIDDEN_COMMAND_RE.search(capability):
            raise ValueError("Rejected structured action plan: arbitrary command execution pattern detected.")
        if detect_secret_in_text(title) or detect_secret_in_text(deliverable):
            raise ValueError("Rejected structured action plan: secret detected.")

        if capability not in ALLOWED_ACTION_CAPABILITIES:
            if not allow_unsupported_for_gate:
                raise ValueError(f"Unsupported action capability: {capability}")
            capability = "unsupported_capability"

        clean_steps.append({
            "milestone_id": f"M{idx}",
            "title": title,
            "deliverable": deliverable,
            "capability": capability,
        })

    if require_founder_boundary and clean_steps[-1]["capability"] != "founder_signoff":
        raise ValueError("Structured action plan must end with a mandatory founder_signoff boundary.")

    plan_sha256 = hashlib.sha256(json.dumps(clean_steps, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "recommended_option": sanitize_text(str(raw_plan.get("recommended_option") or ""))[:80],
        "summary": sanitize_text(str(raw_plan.get("summary") or ""))[:300],
        "steps": clean_steps,
        "plan_sha256": plan_sha256,
    }

from ..antigravity import sanitize_text
from ..security.local_credential_store import detect_secret_in_text
from .client_project_manager import ClientProjectManager
from .executive_snapshot import build_executive_snapshot
from .marketing_engine import MarketingCampaignPlanner
from .proposal_engine import ProposalQuotationEngine


def plan_ceo_business_workflow(
    workspace_root: Path,
    requirement_text: str,
    *,
    confirm_save: bool = False,
) -> Dict[str, Any]:
    """Convert a business idea or client requirement into a structured CEO plan."""
    ws = Path(workspace_root).resolve()
    raw = " ".join(str(requirement_text or "").strip().split())
    if not raw or len(raw) > 1000:
        raise ValueError("Provide a business idea or client requirement (1-1000 chars).")
    if detect_secret_in_text(raw):
        raise PermissionError("Input triggered secret detection and was blocked.")

    clean = sanitize_text(raw)
    snap = build_executive_snapshot(ws)

    # Extract optional client, budget, and pricing model hints from text
    m_client = re.search(r"\bclient\s*[:=]\s*([A-Za-z0-9 &._-]{2,60})", clean, re.IGNORECASE)
    client_company = m_client.group(1).strip(" .,:;") if m_client else "Unassigned Prospect"
    has_explicit_client = m_client is not None

    m_budget = re.search(r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", clean)
    explicit_budget: Optional[float] = float(m_budget.group(1).replace(",", "")) if m_budget else None
    pricing_model = "monthly_retainer" if "retainer" in clean.lower() else "fixed_fee"

    # Derive bounded scope & deliverables
    parts = [p.strip(" .;") for p in re.split(r"[;,]|\band\b", clean) if len(p.strip(" .;")) >= 4]
    scope_items = parts[:5] if parts else [clean[:120]]
    deliverables = [f"Deliverable {i + 1}: {item[:80]}" for i, item in enumerate(scope_items[:4])]
    if len(deliverables) < 2:
        deliverables.append("Deliverable 2: Acceptance verification & handover documentation")

    execution_plan = [
        "Phase 1 (Discovery & Scope Lock): Confirm client assets, access, and acceptance criteria.",
        "Phase 2 (Core Build & Integration): Implement deliverables in isolated DEV with automated tests.",
        "Phase 3 (Verification & Handover): Run sandbox acceptance checks and obtain founder/client sign-off.",
    ]

    slug = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:10].upper()
    prop_id = f"PROP-CEO-{slug}"
    client_id = f"CLI-CEO-{slug[:6]}"
    proj_id = f"PROJ-CEO-{slug[:6]}"

    # Build in-memory quotation structure first (genuinely read-only on preview)
    quotation: Dict[str, Any] = {
        "model": pricing_model,
        "total_contract_value_usd": explicit_budget,
        "mobilization_deposit_usd": (explicit_budget * 0.40 if pricing_model == "fixed_fee" else explicit_budget) if explicit_budget is not None else None,
        "completion_balance_usd": (explicit_budget * 0.60 if pricing_model == "fixed_fee" else 0.0) if explicit_budget is not None else None,
        "currency": "USD",
    }

    verified_facts: List[str] = [
        f"Founder requirement received ({len(clean)} chars).",
        f"Canonical workspace state: {snap['counts'].get('clients', 0)} client(s), {snap.get('pending_review_count', 0)} pending proposal(s).",
    ]
    if has_explicit_client:
        verified_facts.append(f"Client name provided: {client_company}.")
    if explicit_budget is not None:
        verified_facts.append(f"Target budget provided: ${explicit_budget:,.2f} USD ({pricing_model}).")

    estimates: List[str] = []
    if explicit_budget is not None:
        estimates.append(f"Draft quotation: ${explicit_budget:,.2f} USD ({pricing_model}, draft only; not confirmed revenue).")
    else:
        estimates.append("Draft quotation amount: UNKNOWN (no budget specified; no arbitrary figure invented).")
    estimates.append(f"Estimated delivery horizon: {max(2, len(deliverables))} week(s) across 3 phases (estimate).")

    assumptions = [
        "Client provides required API keys, domain access, and design assets within 5 business days.",
        "Scope changes exceeding 10% of total hours require a separate change order.",
    ]
    missing_info: List[str] = []
    if len(scope_items) < 2:
        missing_info.append("Detailed functional scope requirements not fully articulated.")
    if "nda" not in clean.lower() and "agreement" not in clean.lower():
        missing_info.append("Status of executed bilateral confidentiality agreement unconfirmed.")
    if not has_explicit_client:
        missing_info.append("Client organization/contact name not specified.")
    if explicit_budget is None:
        missing_info.append("Target budget not specified; quotation amount remains unknown.")
    if "deadline" not in clean.lower() and "timeline" not in clean.lower() and "week" not in clean.lower():
        missing_info.append("Target delivery deadline/timeline not specified.")

    risks = [
        "Scope creep if acceptance criteria are not locked before Phase 2.",
        "Delivery delay if client credentials/assets are not provided within 5 business days.",
        "Commercial exposure if work begins before founder approval and mobilization deposit.",
    ]
    next_steps = [
        "Confirm missing client/budget/timeline details.",
        f"Review draft quotation {prop_id} (status: PENDING_FOUNDER_APPROVAL).",
        "Approve locally before any external client commitment or outreach.",
    ]

    persisted = False
    preserved_existing = False
    idempotent_reuse = False
    approval_status = "PREVIEW_ONLY"
    milestone_count = 0

    if confirm_save:
        prop_engine = ProposalQuotationEngine(ws)
        existing_prop = prop_engine.get_proposal(prop_id)
        if existing_prop is not None:
            existing_status = (
                existing_prop.approval_status.value
                if hasattr(existing_prop.approval_status, "value")
                else str(existing_prop.approval_status)
            )
            approval_status = existing_status
            if existing_status != "PENDING_FOUNDER_APPROVAL":
                preserved_existing = True
                persisted = False
            else:
                idempotent_reuse = True
                persisted = True
        else:
            draft = prop_engine.draft_proposal(
                proposal_id=prop_id,
                client_id=client_id,
                client_company=client_company,
                title=clean[:90],
                scope_items=scope_items,
                deliverables=deliverables,
                pricing_model=pricing_model,
                amount_usd=explicit_budget,
                raw_client_inputs=clean,
            )
            approval_status = (
                draft.approval_status.value
                if hasattr(draft.approval_status, "value")
                else str(draft.approval_status)
            )
            persisted = True

        if persisted:
            cm = ClientProjectManager(ws)
            if cm.get_client(client_id) is None:
                cm.register_client(
                    client_id=client_id,
                    name=client_company,
                    company_name=client_company,
                    industry="general",
                    contact_email="unconfirmed@local.invalid",
                )
            if proj_id not in getattr(cm, "_projects", {}):
                proj = cm.extract_requirements_and_plan_project(
                    project_id=proj_id,
                    client_id=client_id,
                    project_title=clean[:90],
                    raw_founder_notes=clean,
                    budget_usd=explicit_budget,
                )
                milestone_count = len(getattr(proj, "milestones", []))
            else:
                milestone_count = len(getattr(cm._projects[proj_id], "milestones", []))

            mp = MarketingCampaignPlanner(ws)
            if mp.get_campaign(f"MKT-CEO-{slug[:6]}") is None:
                mp.plan_campaign(
                    campaign_id=f"MKT-CEO-{slug[:6]}",
                    title=f"Launch Plan: {clean[:60]}",
                    objective=clean[:120],
                    target_persona=client_company,
                    channels=["direct_proposal"],
                    content_blueprints=[],
                    projected_reach=0,
                    expected_roi_multiplier=0.0,
                )

    return {
        "proposal_id": prop_id,
        "client_id": client_id,
        "project_id": proj_id,
        "milestone_count": milestone_count,
        "client_company": client_company,
        "approval_status": approval_status,
        "persisted": persisted,
        "preserved_existing": preserved_existing,
        "idempotent_reuse": idempotent_reuse,
        "execution_plan": execution_plan,
        "deliverables": deliverables,
        "quotation": quotation,
        "verified_facts": verified_facts,
        "estimates": estimates,
        "assumptions": assumptions,
        "missing_info": missing_info,
        "risks": risks,
        "next_steps": next_steps,
    }


def evaluate_opportunity_with_council(
    workspace_root: Path,
    requirement_text: str,
    *,
    confirm_save: bool = False,
    complex_decision: bool = False,
    founder_authorized: bool = False,
    allow_ai: bool = True,
    context_hint: str = "",
    payload_classification: Optional[str] = None,
    transport: Optional[Any] = None,
    environ: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Run deterministic CEO planning and selectively invoke Groq executive reasoning for complex decisions."""
    from ..council.intelligence_council import IntelligenceCouncilCoordinator

    ws = Path(workspace_root).resolve()
    base = plan_ceo_business_workflow(ws, requirement_text, confirm_save=confirm_save)
    council = IntelligenceCouncilCoordinator(workspace_root=ws)
    summary_input = sanitize_text(requirement_text)
    if context_hint.strip():
        summary_input = f"{summary_input}\n[grounded_context: {sanitize_text(context_hint)[:220]}]"
    model_res = council.run_executive_opportunity_reasoning(
        objective_id=base["proposal_id"],
        sanitized_summary=summary_input,
        complex_decision=complex_decision,
        founder_authorized=founder_authorized,
        allow_ai=allow_ai,
        payload_classification=payload_classification,
        transport=transport,
        environ=environ,
    )
    base["model_reasoning"] = model_res
    base["validated_action_plan"] = None
    if model_res.get("status") == "COMPLETED" and model_res.get("reasoning"):
        extracted = extract_structured_action_plan(str(model_res["reasoning"]))
        if extracted is not None:
            try:
                base["validated_action_plan"] = validate_structured_action_plan(
                    extracted,
                    require_founder_boundary=True,
                )
            except ValueError as exc:
                base["action_plan_error"] = str(exc)
    return base
