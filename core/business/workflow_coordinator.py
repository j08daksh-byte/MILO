"""
MILO Core Business Operations — Unified Personal & Business Workflow Coordinator.

Harmonizes personal executive workflows (briefings, daily plans, neglected goals, reminders)
with commercial business operations (client intake, milestone scoping, proposals, marketing,
performance telemetry) and strict read-only/draft-first connector safety boundaries.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.assistant.decision_summaries import DecisionSummariesManager
from core.assistant.executive_briefing import ExecutiveBriefingGenerator
from core.assistant.intelligent_planner import IntelligentDailyPlanner
from core.assistant.opportunity_radar import OpportunityRadar
from core.assistant.personal_objectives import PersonalObjectivesManager
from core.assistant.reminder_manager import ReminderManager
from core.connectors.connector_interfaces import (
    CalendarReadOnlyConnector,
    ConnectorDraftStore,
    DriveReadOnlyConnector,
    GitHubReadOnlyConnector,
    GmailDraftConnector,
)

from .client_project_manager import ClientProjectManager
from .marketing_engine import MarketingCampaignPlanner
from .models import ClientProfile, ClientTier, ProjectPlan, ProposalDraft
from .performance_reporter import BusinessPerformanceReporter
from .proposal_engine import ProposalQuotationEngine

logger = logging.getLogger("milo.business.coordinator")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".biz_coord_", suffix=".tmp")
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


class PersonalAndBusinessWorkflowCoordinator:
    """Unified executive operating system coordinator for Daksh."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()

        # Connectors
        self.draft_store = ConnectorDraftStore(self.workspace_root)
        self.gmail = GmailDraftConnector(self.workspace_root, draft_store=self.draft_store)
        self.calendar = CalendarReadOnlyConnector(self.workspace_root, draft_store=self.draft_store)
        self.drive = DriveReadOnlyConnector(self.workspace_root, draft_store=self.draft_store)
        self.github = GitHubReadOnlyConnector(self.workspace_root, draft_store=self.draft_store)

        # Personal Assistant
        self.obj_mgr = PersonalObjectivesManager(self.workspace_root)
        self.rem_mgr = ReminderManager(self.workspace_root)
        self.dec_mgr = DecisionSummariesManager(self.workspace_root)
        self.radar = OpportunityRadar(self.workspace_root)
        self.briefing_gen = ExecutiveBriefingGenerator(
            workspace_root=self.workspace_root,
            obj_mgr=self.obj_mgr,
            rem_mgr=self.rem_mgr,
            dec_mgr=self.dec_mgr,
            radar=self.radar,
        )
        self.daily_planner = IntelligentDailyPlanner(
            workspace_root=self.workspace_root,
            obj_mgr=self.obj_mgr,
            rem_mgr=self.rem_mgr,
            dec_mgr=self.dec_mgr,
        )

        # Business Operations
        self.client_mgr = ClientProjectManager(self.workspace_root)
        self.proposal_engine = ProposalQuotationEngine(self.workspace_root)
        self.marketing_planner = MarketingCampaignPlanner(self.workspace_root)
        self.performance_reporter = BusinessPerformanceReporter(self.workspace_root)

        self.orchestration_dir = self.workspace_root / "data" / "business" / "daily_orchestrations"

    def run_daily_orchestration_cycle(self, date_str: Optional[str] = None) -> Dict[str, Any]:
        """
        Executes daily executive cycle:
        1. Compiles Executive Briefing.
        2. Compiles Intelligent Daily Action Plan with proactive neglect detection.
        3. Lists pending commercial proposals requiring founder approval.
        4. Lists staged connector drafts (Gmail, Calendar, Drive, GitHub).
        5. Persists durable orchestration manifest.
        """
        now_utc = datetime.now(timezone.utc)
        today = date_str or now_utc.strftime("%Y-%m-%d")

        briefing = self.briefing_gen.generate_briefing(date_str=today)
        daily_plan = self.daily_planner.build_daily_action_plan(date_str=today, now=now_utc)

        # Pending proposals
        pending_props = [
            p.to_dict()
            for p in self.proposal_engine._proposals.values()
            if not p.founder_approved
        ]

        # Staged drafts
        staged_drafts = [d.to_dict() for d in self.draft_store.list_drafts(status="PENDING_FOUNDER_APPROVAL")]

        orchestration_manifest = {
            "cycle_id": f"CYCLE-{today}-{now_utc.strftime('%H%M%S')}",
            "date": today,
            "generated_at": now_utc.isoformat(),
            "briefing_headline": briefing.headline,
            "daily_plan": daily_plan.to_dict(),
            "pending_proposals": pending_props,
            "staged_connector_drafts": staged_drafts,
            "governance_summary": {
                "zero_external_consequential_actions": True,
                "zero_paid_api_spend": True,
                "founder_signoff_required_for_proposals": len(pending_props),
                "founder_signoff_required_for_connector_drafts": len(staged_drafts),
            },
        }

        cycle_file = self.orchestration_dir / f"{today}.json"
        _atomic_write_json(cycle_file, orchestration_manifest)
        logger.info(f"Executed daily orchestration cycle for {today} -> {cycle_file}")
        return orchestration_manifest

    def execute_business_intake_and_proposal(
        self,
        client_id: str,
        name: str,
        company_name: str,
        industry: str,
        project_title: str,
        raw_notes: str,
        budget_usd: float = 25000.0,
        pricing_model: str = "fixed_fee",
        contact_email: str = "",
        tier: ClientTier = ClientTier.TIER_2_MID_MARKET,
    ) -> Dict[str, Any]:
        """
        End-to-end client onboarding and proposal drafting:
        1. Registers client account.
        2. Performs requirement extraction & milestone scoping (facts vs assumptions).
        3. Drafts commercial proposal with founder sign-off gate.
        4. Stages safe draft email for founder review (zero live send).
        5. Stages safe kickoff event draft for calendar (zero live schedule).
        6. Stages proposal document in Drive draft store (zero overwrite).
        """
        # 1. Register Client
        client = self.client_mgr.register_client(
            client_id=client_id,
            name=name,
            company_name=company_name,
            industry=industry,
            tier=tier,
            contact_email=contact_email,
            contract_value=budget_usd,
        )

        # 2. Extract Requirements & Scoping
        project_id = f"PRJ-{client_id}-001"
        project_plan = self.client_mgr.extract_requirements_and_plan_project(
            project_id=project_id,
            client_id=client_id,
            project_title=project_title,
            raw_founder_notes=raw_notes,
            budget_usd=budget_usd,
        )

        # 3. Draft Proposal
        proposal_id = f"PROP-{client_id}-001"
        scope_items = [
            f"Phase 1: Architecture blueprint and data schema for {project_title}",
            f"Phase 2: Core autonomous pipeline development and sandboxed verification",
            f"Phase 3: Acceptance testing, multi-viewport layout verification, and technical handover",
        ]
        deliverables = [
            f"Production-ready codebase with 100% automated test coverage",
            f"Executive technical documentation and deployment guide",
            f"Founder acceptance sign-off verification report",
        ]
        proposal = self.proposal_engine.draft_proposal(
            proposal_id=proposal_id,
            client_id=client_id,
            client_company=company_name,
            title=f"Commercial Proposal: {project_title}",
            scope_items=scope_items,
            deliverables=deliverables,
            pricing_model=pricing_model,
            amount_usd=budget_usd,
            raw_client_inputs=raw_notes,
        )

        # 4. Stage Draft Email (Safe - Zero Live Send)
        email_draft = None
        if contact_email:
            email_body = (
                f"Dear {name},\n\n"
                f"Thank you for sharing your requirements for '{project_title}'.\n"
                f"We have prepared a comprehensive commercial proposal ({proposal_id}) "
                f"structured around {len(project_plan.milestones)} verified milestone deliverables.\n\n"
                f"Summary of Investment: ${budget_usd:,.2f} USD ({pricing_model.replace('_', ' ').title()})\n\n"
                f"Best regards,\nDaksh\nPrincipal, MILO Systems"
            )
            email_draft = self.gmail.create_draft(
                recipient=contact_email,
                subject=f"Proposal Draft: {project_title} — {company_name}",
                body=email_body,
            )

        # 5. Stage Calendar Event Proposal (Safe - Zero Live Mutation)
        now_utc = datetime.now(timezone.utc)
        today = now_utc.strftime("%Y-%m-%d")
        cal_draft = self.calendar.propose_event_draft(
            title=f"Client Kickoff & Architecture Alignment: {company_name}",
            start_iso=f"{today}T14:00:00Z",
            end_iso=f"{today}T15:00:00Z",
            attendees=[contact_email] if contact_email else [],
            notes=f"Review milestones for proposal {proposal_id}.",
        )

        # 6. Stage Document Draft (Safe)
        doc_draft = self.drive.stage_document_draft(
            filename=f"Proposal_{company_name}_{project_id}.md",
            content=f"# Commercial Proposal: {project_title}\n\nClient: {company_name}\nAmount: ${budget_usd:,.2f} USD\n\nExecutive Summary:\n{proposal.executive_summary}",
        )

        return {
            "client": client.to_dict(),
            "project_plan": project_plan.to_dict(),
            "proposal": proposal.to_dict(),
            "staged_email_draft": email_draft.to_dict() if email_draft else None,
            "staged_calendar_draft": cal_draft.to_dict(),
            "staged_document_draft": doc_draft.to_dict(),
            "status": "AWAITING_FOUNDER_SIGN_OFF",
        }
