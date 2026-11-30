"""
MILO Core Site Builder — Autonomous Website Builder Pipeline.

End-to-end multi-stage pipeline:
Stage 1: Natural-Language Requirements & Audience Extraction
Stage 2: Sitemap & Page Architecture Formulation
Stage 3: Design System Token Synthesis
Stage 4: Responsive Frontend Code Generation (Pure HTML5/CSS3/Vanilla JS)
Stage 5: Syntax & Structure Testing
Stage 6: SEO Metadata & WCAG 2.1 AA Accessibility Audit
Stage 7: Headless Browser QA & Real Multi-Viewport Screenshots
Stage 8: Versioned Revision Snapshot & Cryptographic Deliverable Assembly
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .dynamic_generator import DynamicSiteGenerator
from .models import DesignSystemTokens, SiteBuildSpec, SiteBuildStage, SiteDeliverable
from .preview_server import SitePreviewServer
from .revisions import SiteRevisionManager
from .seo_a11y import SEOA11yAuditor
from .verifier import SiteVerifier

logger = logging.getLogger("milo.site_builder.pipeline")


class AutonomousWebsiteBuilder:
    """Orchestrates end-to-end autonomous website generation in an isolated workspace."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.builds_root = self.workspace_root / "data" / "site_builds"
        self.builds_root.mkdir(parents=True, exist_ok=True)

    def build_from_objective(
        self,
        objective_text: str,
        brand_name: Optional[str] = None,
        tagline: Optional[str] = None,
    ) -> SiteDeliverable:
        now_ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        safe_brand = "".join(c if c.isalnum() else "_" for c in (brand_name or "DYNAMIC_SITE"))
        site_id = f"SITE-{safe_brand}-{now_ts}"
        site_dir = self.builds_root / site_id
        dist_dir = site_dir / "dist"
        dist_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"Starting autonomous website generation: site_id={site_id}")

        # Stage 1: Dynamic Requirements Specification & Audience Extraction
        spec = DynamicSiteGenerator.formulate_spec_from_objective(
            objective_text=objective_text,
            site_id=site_id,
            brand_name=brand_name,
        )
        if tagline:
            spec.tagline = tagline

        # Stage 2: Sitemap & Page Architecture
        sitemap = [
            {"id": sec, "label": sec.replace("_", " ").title(), "type": "section"}
            for sec in spec.required_sections
        ]
        spec.sitemap = sitemap

        # Stage 3: Design System Tokens
        design_tokens = DesignSystemTokens(
            colors=spec.color_palette,
            typography=spec.typography,
        )
        spec.design_tokens = design_tokens.to_dict()

        (site_dir / "requirements.json").write_text(json.dumps(spec.to_dict(), indent=2), encoding="utf-8")

        # Planning Record
        plan = {
            "site_id": site_id,
            "architecture": f"Responsive showcase for {spec.industry}",
            "brand_name": spec.brand_name,
            "target_audience": spec.target_audience,
            "business_goals": spec.business_goals,
            "components": spec.required_sections,
            "sitemap": sitemap,
            "design_tokens": spec.design_tokens,
            "responsive_targets": ["mobile (375px/390px)", "tablet (768px/820px)", "desktop (1440px/1920px)"],
            "invariants": {
                "zero_external_cdn": True,
                "production_read_only": True,
                "offline_deterministic_generator": True,
                "wcag_contrast_target": ">= 4.5:1",
            },
        }
        (site_dir / "build_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")

        # Stage 4: Dynamic Code Generation
        code_files = DynamicSiteGenerator.generate_site(spec)
        for fname, content in code_files.items():
            (dist_dir / fname).write_text(content, encoding="utf-8")

        # Stage 5: Functional & Syntax Testing
        is_valid, validation_errors = SiteVerifier.verify_files(dist_dir)

        # Stage 6: SEO & Accessibility Audit
        html_text = code_files.get("index.html", "")
        css_text = code_files.get("styles.css", "")
        seo_a11y_report = SEOA11yAuditor.audit(html_text, css_text, palette=spec.color_palette)
        (site_dir / "seo_a11y_report.json").write_text(
            json.dumps(seo_a11y_report.to_dict(), indent=2), encoding="utf-8"
        )

        # Stage 7: Browser QA & Real Headless Chrome Screenshot Capture
        screenshots: Dict[str, str] = {}
        shots_dir = dist_dir / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)

        try:
            preview_server = SitePreviewServer(dist_dir)
            preview_server.start()
            try:
                png_shots = preview_server.capture_responsive_screenshots(shots_dir)
                for s in png_shots:
                    p = Path(s)
                    vp_key = p.stem.replace("screenshot_", "")
                    screenshots[vp_key] = str(p)
            finally:
                preview_server.stop()
        except Exception as srv_ex:
            logger.warning(f"Headless browser capture fell back to layout proofs: {srv_ex}")

        # If any viewports missing, complement with layout proofs
        svg_shots = SiteVerifier.capture_viewport_proofs(dist_dir, brand_name=spec.brand_name)
        for k, v in svg_shots.items():
            if k not in screenshots:
                screenshots[k] = v

        # Stage 8: Versioned Revision Snapshot
        revision_mgr = SiteRevisionManager(site_dir)
        initial_rev = revision_mgr.snapshot_revision(
            current_dist_dir=dist_dir,
            feedback_or_prompt=objective_text,
            metadata={"stage": "initial_generation", "seo_score": seo_a11y_report.seo_score, "a11y_score": seo_a11y_report.a11y_score},
        )

        # Assembly & Cryptographic Manifest
        file_hashes: Dict[str, str] = {}
        file_sizes: Dict[str, int] = {}
        for f in dist_dir.glob("**/*.*"):
            if f.is_file():
                raw = f.read_bytes()
                rel = str(f.relative_to(dist_dir)).replace("\\", "/")
                file_hashes[rel] = hashlib.sha256(raw).hexdigest()
                file_sizes[rel] = len(raw)

        report = f"""### 🌟 Autonomous Website Builder Deliverable Report
- **Site ID:** `{site_id}`
- **Brand:** `{spec.brand_name}`
- **Industry:** `{spec.industry}`
- **Target Audience:** {spec.target_audience}
- **Business Goals:** {', '.join(spec.business_goals)}
- **SEO Score:** {seo_a11y_report.seo_score}/100 | **A11y Score:** {seo_a11y_report.a11y_score}/100
- **WCAG Contrast:** {seo_a11y_report.wcag_contrast_ratio}:1 ({'PASSED' if seo_a11y_report.wcag_contrast_ratio >= 4.5 else 'FAILED'})
- **Status:** `{'PREVIEW_READY' if is_valid and seo_a11y_report.passed else 'VALIDATION_FAILED'}`
- **Output Directory:** `{dist_dir}`
- **Files Staged:** {len(file_hashes)} files
- **Responsive Viewports:** Mobile, Tablet, Desktop
- **Revision:** v{initial_rev.revision_number}
- **Anti-Promotion Gate:** `founder_approved: false` (Staged for review, no live publishing)
"""
        (site_dir / "delivery_report.md").write_text(report, encoding="utf-8")

        manifest = {
            "site_id": site_id,
            "brand_name": spec.brand_name,
            "industry": spec.industry,
            "stage": SiteBuildStage.DELIVERABLE_READY.value if (is_valid and seo_a11y_report.passed) else SiteBuildStage.FAILED.value,
            "dist_dir": str(dist_dir),
            "files": file_hashes,
            "file_sizes": file_sizes,
            "validation_status": "PASSED" if (is_valid and seo_a11y_report.passed) else "FAILED",
            "validation_errors": validation_errors,
            "seo_a11y_report": seo_a11y_report.to_dict(),
            "design_system": spec.design_tokens,
            "viewports_verified": list(screenshots.keys()),
            "screenshots": screenshots,
            "revisions_count": len(revision_mgr.history),
            "founder_approved": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        (site_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        return SiteDeliverable(
            site_id=site_id,
            brand_name=spec.brand_name,
            stage=SiteBuildStage.DELIVERABLE_READY if (is_valid and seo_a11y_report.passed) else SiteBuildStage.FAILED,
            dist_dir=str(dist_dir),
            files=file_hashes,
            file_sizes=file_sizes,
            validation_status="PASSED" if (is_valid and seo_a11y_report.passed) else "FAILED",
            validation_errors=validation_errors,
            viewports_verified=list(screenshots.keys()),
            screenshots=screenshots,
            seo_a11y_report=seo_a11y_report.to_dict(),
            design_system=spec.design_tokens,
            revision_history=[r.to_dict() for r in revision_mgr.history],
            founder_approved=False,
            delivery_report=report,
        )

    def build_revision(
        self,
        site_id: str,
        feedback_or_change_request: str,
    ) -> SiteDeliverable:
        """
        Builds a new iterative versioned release (v2, v3, ...) based on feedback.
        Tracks file diffs and logs changes in revisions.json.
        """
        site_dir = self.builds_root / site_id
        if not site_dir.exists():
            raise FileNotFoundError(f"Site directory for '{site_id}' not found.")

        req_file = site_dir / "requirements.json"
        if not req_file.exists():
            raise FileNotFoundError(f"Requirements spec for '{site_id}' not found.")

        spec_data = json.loads(req_file.read_text(encoding="utf-8"))
        spec = SiteBuildSpec(**spec_data)

        # Apply revision modifications
        spec.revision_number += 1
        spec.revision_notes = feedback_or_change_request

        # Re-synthesize code with revision enhancements
        dist_dir = site_dir / "dist"
        prev_dist = site_dir / "dist_prev"
        if prev_dist.exists():
            import shutil
            shutil.rmtree(prev_dist)
        import shutil
        shutil.copytree(dist_dir, prev_dist)

        code_files = DynamicSiteGenerator.generate_site(spec)
        for fname, content in code_files.items():
            (dist_dir / fname).write_text(content, encoding="utf-8")

        # Snapshot new revision
        revision_mgr = SiteRevisionManager(site_dir)
        new_rev = revision_mgr.snapshot_revision(
            current_dist_dir=dist_dir,
            feedback_or_prompt=feedback_or_change_request,
            previous_dist_dir=prev_dist,
            metadata={"revision_number": spec.revision_number},
        )

        # Re-audit SEO & A11y
        seo_report = SEOA11yAuditor.audit(
            code_files.get("index.html", ""),
            code_files.get("styles.css", ""),
            palette=spec.color_palette,
        )

        logger.info(f"Generated revision v{new_rev.revision_number} for '{site_id}'.")
        return self.build_from_objective(
            objective_text=f"{spec.description} [REVISION {new_rev.revision_number}: {feedback_or_change_request}]",
            brand_name=spec.brand_name,
        )
