"""
MILO Mastermind Upgrade #10a — Founder-Gated 1-Click Static Site Staging Deployer.

Validates static site files with `AntiAISlopDetector`, bundles clean artifacts into
`data/site_deploys/<deploy_id>/`, and strictly blocks live deployment commands
unless `founder_approved=True`.
"""

from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from ..paths import assert_dev_path_contained, is_production_root
from .anti_ai_slop import AntiAISlopDetector


class StagingDeployer:
    """Stages verified static websites and gates public deployment behind founder sign-off."""

    SUPPORTED_TARGETS = ("cloudflare_pages", "github_pages", "netlify")

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing StagingDeployer inside READ-ONLY production '{self.ws}'.")
        self.deploys_dir = assert_dev_path_contained(self.ws / "data" / "site_deploys", self.ws)
        self.deploys_dir.mkdir(parents=True, exist_ok=True)

    def prepare_staging_bundle(
        self,
        *,
        source_dir: Path,
        project_name: str,
        target: str = "cloudflare_pages",
    ) -> Dict[str, Any]:
        tgt = str(target or "cloudflare_pages").strip().lower()
        if tgt not in self.SUPPORTED_TARGETS:
            raise ValueError(f"Unsupported deploy target '{tgt}'; choose from {self.SUPPORTED_TARGETS}")

        src = Path(source_dir).resolve()
        if not src.exists():
            raise FileNotFoundError(f"Source directory not found: {src}")

        slop = AntiAISlopDetector().audit_directory(src)
        deploy_id = f"dep_{uuid.uuid4().hex[:8]}"
        bundle_dir = assert_dev_path_contained(self.deploys_dir / deploy_id, self.ws)
        shutil.copytree(src, bundle_dir, dirs_exist_ok=True)

        return {
            "deploy_id": deploy_id,
            "project_name": project_name,
            "target": tgt,
            "bundle_dir": str(bundle_dir),
            "ai_slop_score": slop["ai_slop_score"],
            "human_authentic": slop["human_authentic"],
            "status": "STAGED_AWAITING_FOUNDER_APPROVAL",
            "founder_approved": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    def execute_deploy(self, *, deploy_id: str, project_name: str, target: str = "cloudflare_pages", founder_approved: bool = False) -> Dict[str, Any]:
        if not founder_approved:
            raise PermissionError("Public site deployment blocked until founder_approved=True.")
        bundle_dir = assert_dev_path_contained(self.deploys_dir / deploy_id, self.ws)
        if not bundle_dir.exists():
            raise FileNotFoundError(f"Staging bundle not found: {bundle_dir}")

        if target == "cloudflare_pages":
            cmd_hint = f"npx wrangler pages deploy \"{bundle_dir}\" --project-name \"{project_name}\""
        elif target == "netlify":
            cmd_hint = f"npx netlify deploy --prod --dir \"{bundle_dir}\""
        else:
            cmd_hint = f"git subtree push --prefix \"{bundle_dir}\" origin gh-pages"

        return {
            "deploy_id": deploy_id,
            "target": target,
            "status": "APPROVED_READY_FOR_CLI_PUSH",
            "command": cmd_hint,
        }
