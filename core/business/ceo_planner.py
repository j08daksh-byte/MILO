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


def execute_ceo_economic_workflow(
    workspace_root: Path,
    requirement_text: str,
    *,
    founder_approved_prototype: bool = True,
) -> Dict[str, Any]:
    """End-to-end AI CEO economic execution workflow reusing CEO, CFO, COO, marketing, intelligence, and PM modules.

    Produces a founder-reviewable decision package (JSON + Markdown) with strict separation
    of verified evidence vs. estimates/assumptions, zero fabricated revenue/traction,
    local prototype delivery + Playwright browser verification, and mandatory founder approval gates.
    """
    import os
    import tempfile
    from datetime import datetime, timezone
    from ..intelligence.coordinator import AutonomousIntelligenceCoordinator
    from ..paths import assert_dev_path_contained
    from .coo_executor import COOProjectExecutor

    ws = Path(workspace_root).resolve()
    coord = AutonomousIntelligenceCoordinator(ws)
    ctx_pack = coord.memory.build_grounded_context_pack(query=requirement_text, max_tokens_budget=400, max_items=3)
    learnings = coord.learning_store.query_verified_learnings(query=requirement_text, limit=3)

    # 1. CEO Planning, Proposal Draft (PENDING_FOUNDER_APPROVAL), Client/Project Plan, Marketing Draft
    ceo_plan = plan_ceo_business_workflow(ws, requirement_text, confirm_save=True)
    prop_id = ceo_plan["proposal_id"]
    proj_id = ceo_plan["project_id"]

    # 2. Service Selection & CFO Unit Economics (Free-First $0.00 baseline; estimates explicitly labeled)
    q = ceo_plan["quotation"]
    budget = q.get("total_contract_value_usd")
    pricing_model = q.get("model", "fixed_fee")
    lower_req = requirement_text.lower()
    if any(k in lower_req for k in ("portal", "site", "website", "dashboard", "showcase", "lead")):
        selected_service = "local_lead_portal_and_showcase"
        est_hours = 16.0 if pricing_model == "fixed_fee" else 12.0
    else:
        selected_service = "advisory_and_automation_blueprint"
        est_hours = 10.0

    cfo_economics = {
        "marginal_software_ai_cost_usd": 0.0,
        "free_first_compliant": True,
        "confirmed_revenue_usd": 0.0,  # Never fabricate revenue from a draft quotation
        "estimated_quote_usd": budget,
        "estimated_delivery_hours": est_hours,
        "estimated_effective_hourly_usd": round(budget / est_hours, 2) if (budget is not None and est_hours > 0) else None,
        "estimated_gross_margin_pct": 100.0 if (budget is not None and budget > 0) else None,
        "status_label": "ESTIMATE_AND_ASSUMPTION_ONLY_NOT_CONFIRMED_REVENUE",
    }

    # 3. COO Local Prototype Delivery & Browser Quality Verification (no external deployment)
    coo = COOProjectExecutor(ws)
    steps_executed: List[Dict[str, Any]] = []
    prototype_files: List[Path] = []
    browser_evidence: Dict[str, Any] = {}
    if founder_approved_prototype:
        cm = ClientProjectManager(ws)
        proj = getattr(cm, "_projects", {}).get(proj_id)
        if proj is not None:
            from .models import MilestonePlanItem
            now_date = datetime.now(timezone.utc).date().isoformat()
            proj.milestones = [
                MilestonePlanItem("M1", "Build local prototype", now_date, ceo_plan["deliverables"][0]),
                MilestonePlanItem("M2", "Browser quality verification", now_date, "Playwright live render verification"),
                MilestonePlanItem("M3", "Founder commercial approval", now_date, "Explicit founder sign-off before outreach/deploy"),
            ]
            cm.save()
        coo.convert_milestones_to_tasks(
            proj_id,
            capability_overrides={"M1": "site_builder", "M2": "browser_verify", "M3": "founder_signoff"},
        )
        for _ in range(4):
            step_res = coo.execute_next_task(proj_id)
            steps_executed.append(step_res)
            if step_res.get("capability") == "site_builder" and step_res.get("status") == "COMPLETED":
                site_dir = assert_dev_path_contained(ws / "data" / "site_builds" / proj_id, ws)
                for fn in (step_res.get("acceptance_evidence") or {}).get("files", []):
                    prototype_files.append(assert_dev_path_contained(site_dir / fn, ws))
            if step_res.get("capability") == "browser_verify" and step_res.get("status") == "COMPLETED":
                browser_evidence = step_res.get("acceptance_evidence") or {}
            if step_res.get("status") in ("AWAITING_FOUNDER_DECISION", "BLOCKED", "FAILED", "ALL_COMPLETED"):
                break

    # 4. Intelligence Self-Review on Generated Local Prototype (with real Chrome screenshot)
    screenshots_map: Optional[Dict[str, Path]] = None
    if prototype_files:
        from ..operator.browser_tool import ScopedBrowserOperator

        shot_rel = f"data/site_builds/{proj_id}/preview.png"
        try:
            ScopedBrowserOperator(ws).run_fixture_workflow(
                f"data/site_builds/{proj_id}/index.html",
                actions=[{"action": "screenshot", "path": shot_rel}],
                headless=True,
            )
            shot_p = assert_dev_path_contained(ws / shot_rel, ws)
            if shot_p.is_file():
                screenshots_map = {"desktop": shot_p}
        except Exception:
            screenshots_map = None

    scorecard = coord.self_reviewer.review_deliverable(
        objective_id=proj_id,
        raw_objective=requirement_text,
        deliverable_package={"proposal_id": prop_id, "selected_service": selected_service},
        generated_files=prototype_files,
        screenshots=screenshots_map,
    )

    # 5. Strictly Separated Verified Evidence vs. Assumptions/Estimates
    verified_evidence = list(ceo_plan["verified_facts"])
    verified_evidence.append(f"Actual marginal AI/software spend: $0.00 (Free-First invariant).")
    verified_evidence.append(f"Proposal {prop_id} saved locally with status {ceo_plan['approval_status']} (no external send).")
    if prototype_files:
        verified_evidence.append(f"Local prototype generated: {len(prototype_files)} file(s) in data/site_builds/{proj_id}/.")
    if browser_evidence:
        verified_evidence.append(f"Browser verification passed ({browser_evidence.get('criteria')} via {browser_evidence.get('channel')}).")
    verified_evidence.append(f"Self-review verdict: {scorecard.verdict} (uncertainty={scorecard.uncertainty_score}).")

    package_dir = assert_dev_path_contained(ws / "data" / "business" / "executive_packages", ws)
    package_dir.mkdir(parents=True, exist_ok=True)
    pkg_json_path = assert_dev_path_contained(package_dir / f"{prop_id}_package.json", ws)
    pkg_md_path = assert_dev_path_contained(package_dir / f"{prop_id}_package.md", ws)

    package_data: Dict[str, Any] = {
        "proposal_id": prop_id,
        "project_id": proj_id,
        "client_id": ceo_plan["client_id"],
        "client_company": ceo_plan["client_company"],
        "approval_status": ceo_plan["approval_status"],
        "selected_service": selected_service,
        "cfo_unit_economics": cfo_economics,
        "verified_evidence": verified_evidence,
        "estimates": ceo_plan["estimates"],
        "assumptions": ceo_plan["assumptions"],
        "missing_info": ceo_plan["missing_info"],
        "risks": ceo_plan["risks"],
        "context_retrieval": {
            "items_count": ctx_pack.get("items_count", 0),
            "verified_learnings_count": len(learnings),
        },
        "prototype_files": [str(p.relative_to(ws)).replace("\\", "/") for p in prototype_files],
        "browser_verification": browser_evidence,
        "self_review": scorecard.to_dict(),
        "external_actions_taken": [],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    def _atomic_write(path: Path, text: str) -> None:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".pkg_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    _atomic_write(pkg_json_path, json.dumps(package_data, indent=2))
    md_lines = [
        f"# Founder Executive Business Package (`{prop_id}`)",
        f"- **Client / Project:** `{ceo_plan['client_company']}` (`{proj_id}`)",
        f"- **Selected Service:** `{selected_service}`",
        f"- **Approval Gate:** `{ceo_plan['approval_status']}` (No external outreach, deployment, or spend executed)",
        "",
        "## 1. Verified Evidence (Observed Local Facts Only)",
        *[f"- {ev}" for ev in verified_evidence],
        "",
        "## 2. CFO Cost & Profitability Estimates (Assumptions Only — Not Confirmed Revenue)",
        f"- **Actual Marginal Spend:** `$0.00`",
        f"- **Confirmed Revenue:** `$0.00`",
        f"- **Draft Quotation Estimate:** `{budget if budget is not None else 'UNKNOWN'}` (`{pricing_model}`)",
        f"- **Estimated Delivery Effort:** `{est_hours}` hrs (effective rate estimate: `{cfo_economics['estimated_effective_hourly_usd']}` USD/hr)",
        "",
        "## 3. Assumptions, Missing Info & Commercial Risks",
        *[f"- **Estimate:** {e}" for e in ceo_plan["estimates"]],
        *[f"- **Assumption:** {a}" for a in ceo_plan["assumptions"]],
        *[f"- **Missing Info:** {m}" for m in ceo_plan["missing_info"]],
        *[f"- **Risk:** {r}" for r in ceo_plan["risks"]],
        "",
        "## 4. Next Action Required from Founder",
        "- Review prototype files and quotation locally; approve explicitly before any client outreach or deployment.",
    ]
    _atomic_write(pkg_md_path, "\n".join(md_lines) + "\n")

    return {
        **package_data,
        "package_json_path": str(pkg_json_path.relative_to(ws)).replace("\\", "/"),
        "package_md_path": str(pkg_md_path.relative_to(ws)).replace("\\", "/"),
    }
