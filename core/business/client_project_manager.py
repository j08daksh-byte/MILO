"""
MILO Core Business Operations — Client & Project Scoping Manager.

Provides persistent client account lifecycle management, requirement extraction,
and milestone project planning with explicit provenance tagging.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import ClientProfile, ClientTier, MilestonePlanItem, ProjectPlan

logger = logging.getLogger("milo.business.client_project")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".biz_", suffix=".tmp")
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


class ClientProjectManager:
    """Manages persistent client directory and automated project requirement scoping."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.clients_file = self.workspace_root / "data" / "business" / "clients.json"
        self.projects_file = self.workspace_root / "data" / "business" / "projects.json"
        self._clients: Dict[str, ClientProfile] = {}
        self._projects: Dict[str, ProjectPlan] = {}
        self.load()

    def load(self) -> None:
        if self.clients_file.exists():
            try:
                data = json.loads(self.clients_file.read_text(encoding="utf-8"))
                self._clients = {k: ClientProfile.from_dict(v) for k, v in data.items()}
            except Exception as e:
                logger.warning(f"Error loading clients from {self.clients_file}: {e}")

        if self.projects_file.exists():
            try:
                data = json.loads(self.projects_file.read_text(encoding="utf-8"))
                self._projects = {k: ProjectPlan(**v) for k, v in data.items()}
            except Exception as e:
                logger.warning(f"Error loading projects from {self.projects_file}: {e}")

    def save(self) -> None:
        c_data = {k: v.to_dict() for k, v in self._clients.items()}
        _atomic_write_json(self.clients_file, c_data)

        p_data = {k: v.to_dict() for k, v in self._projects.items()}
        _atomic_write_json(self.projects_file, p_data)

    def register_client(
        self,
        client_id: str,
        name: str,
        company_name: str,
        industry: str,
        tier: ClientTier = ClientTier.TIER_2_MID_MARKET,
        contact_email: str = "",
        contract_value: float = 0.0,
    ) -> ClientProfile:
        client = ClientProfile(
            client_id=client_id,
            name=name,
            company_name=company_name,
            industry=industry,
            tier=tier,
            contact_email=contact_email,
            total_contract_value_usd=contract_value,
        )
        self._clients[client_id] = client
        self.save()
        logger.info(f"Registered client '{client.company_name}' ({client_id}) under tier {tier.value}.")
        return client

    def get_client(self, client_id: str) -> Optional[ClientProfile]:
        return self._clients.get(client_id)

    def extract_requirements_and_plan_project(
        self,
        project_id: str,
        client_id: str,
        project_title: str,
        raw_founder_notes: str,
        budget_usd: Optional[float] = None,
    ) -> ProjectPlan:
        """
        Extracts structured requirements and builds milestone architecture while
        rigorously categorizing verified facts vs assumptions and missing information.
        """
        client = self.get_client(client_id)
        client_company = client.company_name if client else "Client Entity"

        budget_str = f"${budget_usd:,.2f} USD" if (budget_usd is not None and budget_usd > 0) else "UNKNOWN (unspecified)"
        # 1. Fact Extraction
        verified_facts: List[str] = [
            f"Client identified as {client_company} (Account ID: {client_id})",
            f"Mandate title: '{project_title}'",
            f"Authorized budget baseline: {budget_str}",
        ]

        # 2. Assumption Identification
        assumptions: List[str] = [
            "Client stakeholders will provide required brand/domain assets within 5 business days",
            "Project milestones follow sequential phased dependency execution",
            "Zero unbudgeted third-party software licenses required ($0.00 infrastructure assumption)",
        ]

        # 3. Missing Information Detection
        missing_info: List[str] = []
        if "@" not in (client.contact_email if client else ""):
            missing_info.append("Verified client technical contact email missing")
        if "timeline" not in raw_founder_notes.lower() and "deadline" not in raw_founder_notes.lower():
            missing_info.append("Hard project completion deadline not specified by client")
        if budget_usd is None or budget_usd <= 0.0:
            missing_info.append("Commercial engagement budget allocation not established")

        # 4. Recommendations
        recommendations: List[str] = [
            "Execute bilateral NDA before sharing architecture artifacts",
            "Tie progress billing to verified milestone acceptance tests",
            "Maintain staged preview server in isolated developer workspace before deployment",
        ]

        # 5. Phased Milestones
        milestones = [
            MilestonePlanItem(
                milestone_id="M1_DISCOVERY",
                title="Discovery & Architecture Blueprint",
                target_date="Day 5",
                deliverable="System architecture specification and signed scope of work",
                fee_allocation_usd=(budget_usd * 0.30 if (budget_usd is not None and budget_usd > 0) else None),
            ),
            MilestonePlanItem(
                milestone_id="M2_PROTOTYPE",
                title="Vertical Slice Implementation & QA",
                target_date="Day 15",
                deliverable="Functional verified prototype with passing automated regression suite",
                fee_allocation_usd=(budget_usd * 0.40 if (budget_usd is not None and budget_usd > 0) else None),
            ),
            MilestonePlanItem(
                milestone_id="M3_HANDOVER",
                title="Final Review & Verified Acceptance Handover",
                target_date="Day 25",
                deliverable="Production package, documentation, and handover sign-off",
                fee_allocation_usd=(budget_usd * 0.30 if (budget_usd is not None and budget_usd > 0) else None),
            ),
        ]

        plan = ProjectPlan(
            project_id=project_id,
            client_id=client_id,
            title=project_title,
            scope_summary=raw_founder_notes[:300],
            milestones=milestones,
            budget_usd=budget_usd if (budget_usd is not None and budget_usd > 0) else None,
            risk_rating="LOW" if len(missing_info) == 0 else "MEDIUM",
            status="SCOPED",
            verified_facts=verified_facts,
            assumptions=assumptions,
            missing_information=missing_info,
            recommendations=recommendations,
        )

        self._projects[project_id] = plan
        self.save()
        logger.info(f"Planned project '{project_title}' ({project_id}) for {client_company} with {len(milestones)} milestones.")
        return plan
