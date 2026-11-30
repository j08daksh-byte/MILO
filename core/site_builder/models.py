"""
MILO Core Site Builder — Domain Models, Design System Specs, and SEO/A11y Reports.

Provides comprehensive typing and data structures for:
1. Multi-domain requirements extraction & audience targeting.
2. Design system tokens (colors, typography, spacing, shadows, WCAG contrast).
3. Sitemap architecture & reusable components.
4. SEO metadata & WCAG 2.1 AA accessibility auditing.
5. Versioned releases and iterative revision history.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class SiteBuildStage(str, Enum):
    OBJECTIVE = "OBJECTIVE"
    REQUIREMENTS = "REQUIREMENTS"
    PLANNING = "PLANNING"
    CODE_GENERATION = "CODE_GENERATION"
    TESTING = "TESTING"
    SEO_A11Y_AUDIT = "SEO_A11Y_AUDIT"
    BROWSER_VERIFICATION = "BROWSER_VERIFICATION"
    DELIVERABLE_READY = "DELIVERABLE_READY"
    FAILED = "FAILED"


@dataclass
class DesignSystemTokens:
    colors: Dict[str, str] = field(default_factory=dict)
    typography: Dict[str, str] = field(default_factory=dict)
    spacing: Dict[str, str] = field(
        default_factory=lambda: {
            "xs": "4px",
            "sm": "8px",
            "md": "16px",
            "lg": "24px",
            "xl": "32px",
            "2xl": "48px",
            "3xl": "64px",
        }
    )
    border_radius: Dict[str, str] = field(
        default_factory=lambda: {
            "sm": "4px",
            "md": "8px",
            "lg": "16px",
            "full": "9999px",
        }
    )
    shadows: Dict[str, str] = field(
        default_factory=lambda: {
            "sm": "0 1px 2px rgba(0, 0, 0, 0.05)",
            "md": "0 4px 6px -1px rgba(0, 0, 0, 0.1)",
            "lg": "0 10px 15px -3px rgba(0, 0, 0, 0.15)",
            "glow": "0 0 20px rgba(56, 189, 248, 0.2)",
        }
    )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SitemapNode:
    section_id: str
    title: str
    nav_label: str
    component_name: str
    description: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SiteBuildSpec:
    site_id: str
    brand_name: str
    tagline: str
    industry: str
    description: str
    target_audience: str = "General consumer and professional audience"
    business_goals: List[str] = field(
        default_factory=lambda: ["brand_awareness", "lead_generation", "conversions"]
    )
    color_palette: Dict[str, str] = field(
        default_factory=lambda: {
            "background": "#090a0f",
            "surface": "#131722",
            "accent": "#4fc3f7",
            "accent_gold": "#d4af37",
            "text_primary": "#f8fafc",
            "text_secondary": "#94a3b8",
        }
    )
    typography: Dict[str, str] = field(
        default_factory=lambda: {
            "heading": "Cinzel, Cormorant Garamond, serif",
            "body": "Inter, system-ui, -apple-system, sans-serif",
            "mono": "ui-monospace, monospace",
        }
    )
    design_tokens: Dict[str, Any] = field(default_factory=dict)
    sitemap: List[Dict[str, Any]] = field(default_factory=list)
    required_sections: List[str] = field(
        default_factory=lambda: [
            "header_nav",
            "hero_showcase",
            "catalog_or_services",
            "features_grid",
            "interactive_form_or_cart",
            "footer",
        ]
    )
    features: Dict[str, Any] = field(default_factory=dict)
    seo_meta: Dict[str, str] = field(default_factory=dict)
    revision_number: int = 1
    revision_notes: str = "Initial generation from founder objective"
    target_model: str = "gemini-4-hydrogen-low"
    max_output_tokens: int = 20000
    max_duration_seconds: float = 180.0
    max_cost_usd: float = 0.0
    enforce_budget: bool = True
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SiteBuildSpec:
        import dataclasses
        valid_fields = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


@dataclass
class SiteValidationResult:
    """Outcomes from static security, semantic HTML, and responsive validation."""
    valid: bool
    files_checked: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    security_checks_passed: bool = False
    accessibility_checks_passed: bool = False
    responsive_checks_passed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SiteValidationResult:
        import dataclasses
        valid_fields = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


@dataclass
class SiteBuildRecord:
    """Durable delivery record for a completed or in-flight autonomous site build."""
    site_id: str
    brand_name: str
    status: str  # PENDING, GENERATED, VALIDATED, SANDBOX_VERIFIED, PREVIEW_READY, FAILED
    output_dir: str
    files: Dict[str, int] = field(default_factory=dict)  # filename -> size in bytes
    preview_url: Optional[str] = None
    preview_port: Optional[int] = None
    model_receipt: Optional[Dict[str, Any]] = None
    validation: Optional[Dict[str, Any]] = None
    quality_checklist: Optional[Dict[str, Any]] = None
    screenshots: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    completed_at: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SiteBuildRecord:
        import dataclasses
        valid_fields = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


@dataclass
class SEOA11yReport:
    seo_score: float  # 0 to 100
    a11y_score: float  # 0 to 100
    passed: bool
    wcag_contrast_ratio: float
    has_json_ld: bool
    has_viewport: bool
    has_aria_landmarks: bool
    checks: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SiteDeliverable:
    site_id: str
    brand_name: str
    stage: SiteBuildStage
    dist_dir: str
    files: Dict[str, str]  # filename -> sha256
    file_sizes: Dict[str, int]  # filename -> size bytes
    validation_status: str  # PASSED / FAILED
    validation_errors: List[str]
    viewports_verified: List[str]  # ["mobile", "tablet", "desktop"]
    screenshots: Dict[str, str]  # viewport -> screenshot path
    seo_a11y_report: Optional[Dict[str, Any]] = None
    design_system: Optional[Dict[str, Any]] = None
    revision_history: List[Dict[str, Any]] = field(default_factory=list)
    founder_approved: bool = False  # Anti-promotion invariant
    delivery_report: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["stage"] = self.stage.value
        return d
