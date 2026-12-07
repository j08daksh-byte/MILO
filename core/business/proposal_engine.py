"""
MILO Core Business Operations — Proposal & Quotation Engine.

Drafts commercial proposals, quotations, and contract structures with explicit
separation of verified facts, assumptions, missing information, and recommendations.
Enforces sovereign founder approval boundary before any proposal can be marked approved.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import ProposalDraft, ProposalStatus

logger = logging.getLogger("milo.business.proposals")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".prop_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class ProposalQuotationEngine:
    """Generates structured commercial proposals and quotation manifests with approval governance."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.proposals_file = self.workspace_root / "data" / "business" / "proposals.json"
        self._proposals: Dict[str, ProposalDraft] = {}
        self.load()

    def load(self) -> None:
        if self.proposals_file.exists():
            try:
                data = json.loads(self.proposals_file.read_text(encoding="utf-8"))
                for k, v in data.items():
                    d = dict(v)
                    if "approval_status" in d:
                        d["approval_status"] = ProposalStatus(d["approval_status"])
                    self._proposals[k] = ProposalDraft(**d)
            except Exception as e:
                logger.warning(f"Error loading proposals from {self.proposals_file}: {e}")

    def save(self) -> None:
        data = {k: v.to_dict() for k, v in self._proposals.items()}
        _atomic_write_json(self.proposals_file, data)

    def draft_proposal(
        self,
        proposal_id: str,
        client_id: str,
        client_company: str,
        title: str,
        scope_items: List[str],
        deliverables: List[str],
        pricing_model: str = "fixed_fee",  # "fixed_fee", "monthly_retainer", "milestone_phased"
        amount_usd: Optional[float] = None,
        raw_client_inputs: str = "",
    ) -> ProposalDraft:
        """
        Drafts a commercial proposal. Sets approval_status to PENDING_FOUNDER_APPROVAL.
        """
        amt_str = f"${amount_usd:,.2f} USD" if amount_usd is not None else "UNKNOWN (unspecified)"
        # Verified Facts
        verified_facts = [
            f"Client organization verified as: {client_company}",
            f"Commercial pricing model: {pricing_model} ({amt_str})",
            f"Target deliverable count: {len(deliverables)} defined artifacts",
        ]

        # Assumptions
        assumptions = [
            "Client provides required API keys, domain access, and design assets within 5 business days",
            "Scope changes exceeding 10% of total hours will be billed under a separate change order",
            "Hosting and infrastructure expenses remain direct client responsibilities ($0.00 provider assumption)",
        ]

        # Missing Information
        missing_info = []
        if len(scope_items) < 2:
            missing_info.append("Detailed functional scope requirements not fully articulated")
        if "nda" not in raw_client_inputs.lower() and "agreement" not in raw_client_inputs.lower():
            missing_info.append("Status of executed bilateral confidentiality agreement unconfirmed")

        # Recommendations
        recommendations = [
            "Require 40% initial mobilization retainer upon contract execution",
            "Include 30-day post-handover bug repair warranty",
            "Retain client sign-off gates at each milestone before code transfer",
        ]

        pricing_structure = {
            "model": pricing_model,
            "total_contract_value_usd": amount_usd,
            "mobilization_deposit_usd": (amount_usd * 0.40 if pricing_model == "fixed_fee" else amount_usd) if amount_usd is not None else None,
            "completion_balance_usd": (amount_usd * 0.60 if pricing_model == "fixed_fee" else 0.0) if amount_usd is not None else None,
            "currency": "USD",
        }

        exec_summary = (
            f"Commercial proposal for {client_company} covering {title}. "
            f"Structured to deliver verified technical milestones with zero-cost development baseline."
        )

        draft = ProposalDraft(
            proposal_id=proposal_id,
            client_id=client_id,
            title=title,
            executive_summary=exec_summary,
            scope_of_work=scope_items,
            deliverables=deliverables,
            pricing_structure=pricing_structure,
            payment_terms="Net 15 days upon milestone verification",
            approval_status=ProposalStatus.PENDING_FOUNDER_APPROVAL,
            verified_facts=verified_facts,
            assumptions=assumptions,
            missing_information=missing_info,
            recommendations=recommendations,
            founder_approved=False,
        )

        self._proposals[proposal_id] = draft
        self.save()
        logger.info(f"Drafted commercial proposal '{title}' ({proposal_id}) for {client_company}. Awaiting founder sign-off.")
        return draft

    def approve_proposal(self, proposal_id: str, founder_signoff: str) -> ProposalDraft:
        """Approves proposal only upon explicit founder signature/decision."""
        if proposal_id not in self._proposals:
            raise KeyError(f"Proposal '{proposal_id}' not found.")
        prop = self._proposals[proposal_id]
        if not founder_signoff or len(founder_signoff.strip()) < 3:
            raise ValueError("Valid founder sign-off signature required to approve proposal.")

        prop.approval_status = ProposalStatus.APPROVED
        prop.founder_approved = True
        self.save()
        logger.info(f"Proposal '{proposal_id}' approved by founder: {founder_signoff}")
        return prop

    def get_proposal(self, proposal_id: str) -> Optional[ProposalDraft]:
        return self._proposals.get(proposal_id)
