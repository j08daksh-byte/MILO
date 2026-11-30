"""
MILO Core Site Builder Package.

Provides autonomous multi-domain website synthesis, SEO/accessibility auditing,
versioned revisions, and real headless browser QA.
"""

from .dynamic_generator import DynamicSiteGenerator
from .generator import SiteCodeGenerator
from .models import (
    DesignSystemTokens,
    SEOA11yReport,
    SiteBuildSpec,
    SiteBuildStage,
    SiteDeliverable,
    SitemapNode,
)
from .pipeline import AutonomousWebsiteBuilder
from .preview_server import SitePreviewServer
from .revisions import RevisionEntry, SiteRevisionManager
from .seo_a11y import SEOA11yAuditor, calculate_contrast_ratio
from .verifier import SiteVerifier

__all__ = [
    "SiteBuildSpec",
    "SiteBuildStage",
    "SiteDeliverable",
    "DesignSystemTokens",
    "SitemapNode",
    "SEOA11yReport",
    "DynamicSiteGenerator",
    "SiteCodeGenerator",
    "SiteVerifier",
    "SitePreviewServer",
    "AutonomousWebsiteBuilder",
    "SEOA11yAuditor",
    "calculate_contrast_ratio",
    "SiteRevisionManager",
    "RevisionEntry",
]
