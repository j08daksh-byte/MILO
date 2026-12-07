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
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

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
    est_amount = explicit_budget if explicit_budget is not None else 12000.0

    # Derive bounded scope & deliverables
    parts = [p.strip(" .;") for p in re.split(r"[;,]|\band\b", clean) if len(p.strip(" .;")) >= 4]
    scope_items = parts[:5] if parts else [clean[:120]]
    deliverables = [f"Deliverable {i + 1}: {item[:80]}" for i, item in enumerate(scope_items[:4])]
    if len(deliverables) < 2:
        deliverables.append("Deliverable 2: Acceptance verification & handover documentation")

    # Execution plan phases
    execution_plan = [
        "Phase 1 (Discovery & Scope Lock): Confirm client assets, access, and acceptance criteria.",
        "Phase 2 (Core Build & Integration): Implement deliverables in isolated DEV with automated tests.",
        "Phase 3 (Verification & Handover): Run sandbox acceptance checks and obtain founder/client sign-off.",
    ]

    # Reuse ProposalQuotationEngine for structured quotation & epistemic separation
    slug = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:10].upper()
    prop_id = f"PROP-CEO-{slug}"
    client_id = f"CLI-CEO-{slug[:6]}"
    prop_engine = ProposalQuotationEngine(ws)
    draft = prop_engine.draft_proposal(
        proposal_id=prop_id,
        client_id=client_id,
        client_company=client_company,
        title=clean[:90],
        scope_items=scope_items,
        deliverables=deliverables,
        pricing_model=pricing_model,
        amount_usd=est_amount,
        raw_client_inputs=clean,
    )

    # Distinct epistemic buckets
    verified_facts: List[str] = [
        f"Founder requirement received ({len(clean)} chars).",
        f"Canonical workspace state: {snap['counts'].get('clients', 0)} client(s), {snap.get('pending_review_count', 0)} pending proposal(s).",
    ]
    if has_explicit_client:
        verified_facts.append(f"Client name provided: {client_company}.")
    if explicit_budget is not None:
        verified_facts.append(f"Target budget provided: ${explicit_budget:,.2f} USD ({pricing_model}).")

    estimates: List[str] = [
        f"Estimated quotation: ${est_amount:,.2f} USD ({pricing_model}, draft only; not confirmed revenue).",
        f"Estimated delivery horizon: {max(2, len(deliverables))} week(s) across 3 phases (estimate).",
    ]

    assumptions = list(getattr(draft, "assumptions", []))
    missing_info = list(getattr(draft, "missing_information", getattr(draft, "missing_info", [])))
    if not has_explicit_client:
        missing_info.append("Client organization/contact name not specified.")
    if explicit_budget is None:
        missing_info.append("Target budget not specified; placeholder $12,000.00 estimate used.")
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
    if confirm_save:
        # Persist client + proposal + marketing launch stub locally (PENDING_FOUNDER_APPROVAL, no external sends)
        cm = ClientProjectManager(ws)
        if cm.get_client(client_id) is None:
            cm.register_client(
                client_id=client_id,
                name=client_company,
                company_name=client_company,
                industry="general",
                contact_email="unconfirmed@local.invalid",
            )
        prop_engine.save()
        mp = MarketingCampaignPlanner(ws)
        if mp.get_campaign(f"MKT-CEO-{slug[:6]}") is None:
            mp.plan_campaign(
                campaign_id=f"MKT-CEO-{slug[:6]}",
                title=f"Launch Plan: {clean[:60]}",
                objective=clean[:120],
                target_persona=client_company,
                channels=["direct_proposal"],
                content_blueprints=[],
            )
        persisted = True

    return {
        "proposal_id": prop_id,
        "client_id": client_id,
        "client_company": client_company,
        "approval_status": "PENDING_FOUNDER_APPROVAL",
        "persisted": persisted,
        "execution_plan": execution_plan,
        "deliverables": deliverables,
        "quotation": draft.pricing_structure,
        "verified_facts": verified_facts,
        "estimates": estimates,
        "assumptions": assumptions,
        "missing_info": missing_info,
        "risks": risks,
        "next_steps": next_steps,
    }
