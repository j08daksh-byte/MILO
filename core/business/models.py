"""
MILO Core Business Operations — Data Models & Schemas.

Provides typed structures for:
1. Client and account profiles.
2. Project scoping, milestone plans, and risk ratings.
3. Commercial proposals, quotations, and pricing structures with explicit
   separation of verified facts, assumptions, missing information, and recommendations.
4. Marketing campaigns and multi-channel content calendars.
5. Business performance telemetry, KPI reporting, and opportunity radar integration.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class ClientTier(str, Enum):
    TIER_1_ENTERPRISE = "ENTERPRISE"
    TIER_2_MID_MARKET = "MID_MARKET"
    TIER_3_STARTUP = "STARTUP"


class ProposalStatus(str, Enum):
    DRAFT = "DRAFT"
    PENDING_FOUNDER_APPROVAL = "PENDING_FOUNDER_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ContentFormat(str, Enum):
    ARTICLE = "ARTICLE"
    NEWSLETTER = "NEWSLETTER"
    CASE_STUDY = "CASE_STUDY"
    EXECUTIVE_MEMO = "EXECUTIVE_MEMO"
    THREAD = "THREAD"


@dataclass
class ClientProfile:
    client_id: str
    name: str
    company_name: str
    industry: str
    tier: ClientTier = ClientTier.TIER_2_MID_MARKET
    contact_email: str = ""
    status: str = "PROSPECT"  # PROSPECT, ACTIVE, COMPLETED, INACTIVE
    total_contract_value_usd: float = 0.0
    notes: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["tier"] = self.tier.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ClientProfile":
        d = dict(data)
        if "tier" in d and isinstance(d["tier"], str):
            d["tier"] = ClientTier(d["tier"])
        return cls(**d)


@dataclass
class MilestonePlanItem:
    milestone_id: str
    title: str
    target_date: str
    deliverable: str
    status: str = "PENDING"  # PENDING, IN_PROGRESS, COMPLETED
    fee_allocation_usd: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ProjectPlan:
    project_id: str
    client_id: str
    title: str
    scope_summary: str
    milestones: List[MilestonePlanItem] = field(default_factory=list)
    budget_usd: float = 0.0
    risk_rating: str = "MEDIUM"  # LOW, MEDIUM, HIGH, CRITICAL
    status: str = "SCOPED"  # SCOPED, IN_PROGRESS, DELIVERED
    verified_facts: List[str] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    missing_information: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["milestones"] = [m.to_dict() if isinstance(m, MilestonePlanItem) else m for m in self.milestones]
        return d


@dataclass
class ProposalDraft:
    proposal_id: str
    client_id: str
    title: str
    executive_summary: str
    scope_of_work: List[str]
    deliverables: List[str]
    pricing_structure: Dict[str, Any]  # e.g. {"model": "monthly_retainer", "amount_usd": 25000, "term_months": 6}
    payment_terms: str
    approval_status: ProposalStatus = ProposalStatus.PENDING_FOUNDER_APPROVAL
    verified_facts: List[str] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    missing_information: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    founder_approved: bool = False
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["approval_status"] = self.approval_status.value
        return d


@dataclass
class ContentCalendarItem:
    item_id: str
    title: str
    format: ContentFormat
    channel: str  # e.g. "LinkedIn", "Substack", "TechBlog"
    target_date: str
    summary_or_draft: str
    expected_value_score: float  # 0.0 to 1.0
    effort_estimate_hours: float
    risk_level: str  # "LOW", "MEDIUM", "HIGH"
    status: str = "DRAFT_READY"  # DRAFT_READY, SCHEDULED, PUBLISHED
    assumptions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["format"] = self.format.value
        return d


@dataclass
class MarketingCampaign:
    campaign_id: str
    title: str
    objective: str
    target_persona: str
    channels: List[str]
    content_items: List[ContentCalendarItem] = field(default_factory=list)
    projected_reach: int = 10000
    expected_roi_multiplier: float = 3.5
    status: str = "PLANNED"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["content_items"] = [c.to_dict() if isinstance(c, ContentCalendarItem) else c for c in self.content_items]
        return d


@dataclass
class BusinessPerformanceReport:
    report_id: str
    period: str
    mrr_usd: float
    arr_usd: float
    gross_margin_percent: float
    pipeline_total_usd: float
    weighted_pipeline_usd: float
    active_clients_count: int
    client_retention_rate: float
    operational_burn_usd: float
    key_growth_drivers: List[str] = field(default_factory=list)
    top_business_risks: List[str] = field(default_factory=list)
    actionable_recommendations: List[str] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
