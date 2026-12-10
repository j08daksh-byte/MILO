"""
MILO Core Site Builder — Autonomous AI Orchestrator & Lifecycle Manager.

Orchestrates the end-to-end website generation pipeline:
1. Formulates bounded AI worker prompts requiring complete semantic HTML5, responsive CSS, and vanilla JS.
2. Invokes MILO's AI worker via MiloCoordinator / AntigravityAdapter under the free subscription tier.
3. Deterministically parses and extracts the generated files.
4. Validates static security, accessibility, and responsiveness.
5. Stages files in a disposable directory and verifies containment inside Win32 AppContainer sandbox.
6. Serves the site via loopback-only SitePreviewServer and captures responsive multi-device screenshots.
7. Stores durable build receipts, file manifests, and usage accounting.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..coordinator import MiloCoordinator
from ..council.models import CouncilTier, ModelUsageEntry
from ..council.telemetry import UsageLedger
from ..paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained
from .models import SiteBuildRecord, SiteBuildSpec, SiteValidationResult
from .preview_server import SitePreviewServer
from .sandbox_runner import SiteSandboxRunner
from .validator import SiteValidator

logger = logging.getLogger("milo.site_builder.orchestrator")


class SiteBuilderOrchestrator:
    """Coordinates autonomous website generation, validation, sandboxing, and preview."""

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        coordinator: Optional[MiloCoordinator] = None,
        validator: Optional[SiteValidator] = None,
        sandbox_runner: Optional[SiteSandboxRunner] = None,
    ):
        self.workspace_root = Path(workspace_root or ACTIVE_WORKSPACE_ROOT).resolve()
        self.coordinator = coordinator or MiloCoordinator(workspace_root=str(self.workspace_root))
        self.validator = validator or SiteValidator()
        self.sandbox_runner = sandbox_runner or SiteSandboxRunner(self.workspace_root)
        self.builds_dir = self.workspace_root / "data" / "site_builds"
        self.builds_dir.mkdir(parents=True, exist_ok=True)
        self._active_servers: Dict[str, SitePreviewServer] = {}

    @staticmethod
    def create_fashion_demo_spec(site_id: Optional[str] = None) -> SiteBuildSpec:
        """Construct the official M19 demonstration specification for AURELIA premium fashion brand."""
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        sid = site_id or f"SITE-AURELIA-{ts}"
        return SiteBuildSpec(
            site_id=sid,
            brand_name="AURELIA",
            tagline="Haute Couture & Architectural Minimalism",
            industry="luxury_fashion",
            description=(
                "A fictional high-end luxury fashion maison specializing in architectural tailoring, "
                "sculptural silhouettes, and sustainable silk and cashmere. The aesthetic is Parisian haute couture "
                "meets timeless minimalism with deep obsidian (#0c0e12), warm champagne gold (#c5a059), "
                "and alabaster white (#f8f9fa)."
            ),
            required_sections=[
                "navigation",
                "hero",
                "collections",
                "showcase",
                "about",
                "contact_cta",
                "footer",
            ],
            target_model="gemini-4-hydrogen-low",
        )

    def build_ai_prompt(self, spec: SiteBuildSpec) -> str:
        """Formulate a strict, bounded prompt for MILO's AI worker."""
        return (
            f"You are MILO's autonomous front-end design & web engineering worker.\n"
            f"Build a complete, elegant, fully responsive static website for the fictional luxury brand '{spec.brand_name}'.\n\n"
            f"BRAND BRIEF:\n"
            f"- Brand Name: {spec.brand_name}\n"
            f"- Tagline: {spec.tagline}\n"
            f"- Industry: {spec.industry}\n"
            f"- Description: {spec.description}\n\n"
            f"REQUIRED SECTIONS:\n"
            f"1. Navigation: Header with brand logo/monogram, navigation links (#collections, #showcase, #about, #contact), "
            f"and a 'Book Viewing' CTA button. Must have mobile hamburger menu support.\n"
            f"2. Hero: Evocative headline, editorial subtitle, primary CTA ('Explore Collection'), secondary CTA ('Atelier Story').\n"
            f"3. Curated Collections: 3 editorial collection cards with imagery descriptions/placeholders and badges.\n"
            f"4. Product Showcase: 4 luxury products with prices, fabric tags, and interactive 'Quick View' triggers.\n"
            f"5. About the Maison: Narrative on craftsmanship, atelier heritage, and sustainable luxury.\n"
            f"6. VIP Booking / Newsletter CTA: Accessible email/appointment form with client confirmation.\n"
            f"7. Footer: Brand copyright, boutique locations (Paris, Milan, New York, Tokyo), and client service links.\n\n"
            f"STRICT IMPLEMENTATION INVARIANTS:\n"
            f"- Generate three standalone files: 'index.html', 'styles.css', and 'app.js'.\n"
            f"- Zero external CDN links or scripts (<script src='http...'> or <link href='http...'> are forbidden).\n"
            f"- Zero remote network requests or data exfiltration in JS.\n"
            f"- Complete semantic HTML5: <!DOCTYPE html>, <html lang='en'>, <meta name='viewport' content='width=device-width, initial-scale=1.0'>, accessible landmarks (<header>, <main>, <section>, <footer>), alt attributes on images.\n"
            f"- Responsive CSS: Use CSS Grid and Flexbox, custom properties, and @media queries for mobile (<768px), tablet (<1024px), and desktop.\n"
            f"- Navigation Viewport Adaptability: Navigation must adapt cleanly to 768px tablet portrait without horizontal overflow. Either collapse to hamburger menu at <= 1024px or provide compact spacing so scrollWidth does not exceed innerWidth.\n"
            f"- Interactive Forms & Submissions: Any interactive form (such as booking, newsletter, or consultation) MUST explicitly declare that it is a demonstration prototype (e.g. helper text: 'Demonstration Prototype — Requests are simulated and not transmitted'). The submission confirmation message MUST explicitly state that the reservation/inquiry is a simulated demonstration so real customer inquiries are never silently misled.\n"
            f"- Vanilla JavaScript in app.js: Mobile nav toggle with aria-expanded, product quick-view modal dialog (ESC key closes modal), and form submission handler with accessible confirmation feedback.\n\n"
            f"OUTPUT FORMAT REQUIREMENT:\n"
            f"Return ONLY a single valid JSON object mapping filename to file content. Do not output conversational preamble.\n"
            f"Example format:\n"
            f"{{\n"
            f'  "index.html": "<!DOCTYPE html>...",\n'
            f'  "styles.css": "/* CSS */...",\n'
            f'  "app.js": "// JS..."\n'
            f"}}"
        )

    def extract_files_from_response(self, raw_text: str) -> Dict[str, str]:
        """
        Extract the generated website files from the worker's response payload.
        Handles direct JSON, fenced markdown code blocks, and structured delimiter fallbacks.
        """
        text = raw_text.strip()

        # 1. Direct JSON parse
        try:
            data = json.loads(text)
            if isinstance(data, dict) and "index.html" in data:
                return {k: str(v) for k, v in data.items() if isinstance(v, str)}
        except Exception:
            pass

        # 2. Extract from markdown code fences ```json ... ```
        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if json_match:
            try:
                data = json.loads(json_match.group(1))
                if isinstance(data, dict) and "index.html" in data:
                    return {k: str(v) for k, v in data.items() if isinstance(v, str)}
            except Exception:
                pass

        # 3. Search for outermost JSON braces
        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            try:
                candidate = text[first_brace : last_brace + 1]
                data = json.loads(candidate)
                if isinstance(data, dict) and "index.html" in data:
                    return {k: str(v) for k, v in data.items() if isinstance(v, str)}
            except Exception:
                pass

        # 4. Fallback: Parse individual fenced code blocks by language or heading
        extracted: Dict[str, str] = {}
        patterns = [
            (r"(?:###?\s*index\.html|```html)\s*\n(.*?)\n```", "index.html"),
            (r"(?:###?\s*styles\.css|```css)\s*\n(.*?)\n```", "styles.css"),
            (r"(?:###?\s*app\.js|```(?:javascript|js))\s*\n(.*?)\n```", "app.js"),
        ]
        for pat, fname in patterns:
            m = re.search(pat, text, re.DOTALL | re.IGNORECASE)
            if m:
                extracted[fname] = m.group(1).strip()

        return extracted

    def build_website(
        self,
        spec: SiteBuildSpec,
        start_preview: bool = True,
        capture_screenshots: bool = True,
    ) -> SiteBuildRecord:
        """
        Execute the full autonomous website generation pipeline with at most one model call.
        """
        site_id = spec.site_id
        site_dir = assert_dev_path_contained(self.builds_dir / site_id, self.workspace_root)
        dist_dir = site_dir / "dist"
        site_dir.mkdir(parents=True, exist_ok=True)

        record = SiteBuildRecord(
            site_id=site_id,
            brand_name=spec.brand_name,
            status="GENERATING",
            output_dir=str(dist_dir),
            created_at=datetime.now(timezone.utc).isoformat(),
        )

        # Enforceable pre-execution budget & quota checks
        if spec.enforce_budget:
            if spec.max_cost_usd > 0.0:
                raise ValueError("Free-First principle: paid website generation ($>0.00) requires explicit founder approval.")
            if getattr(self.coordinator, "economy", None) is not None:
                if self.coordinator.economy.get_mode().value == "PAUSED_QUOTA":
                    record.status = "FAILED"
                    record.error = f"TokenQuotaEconomy is in PAUSED_QUOTA mode: {self.coordinator.economy._paused_reason}"
                    self._save_record(record)
                    return record

        # 1. Dispatch prompt to MILO's AI worker (Free subscription route, at most 1 call)
        task_id = f"SITE-GEN-{site_id}"
        existing_task = self.coordinator.task_store.get_task(task_id)
        if existing_task and existing_task.result and existing_task.result.get("response"):
            logger.info(f"Reusing existing AI worker response for '{task_id}' (0 model calls).")
            raw_output = existing_task.result.get("response") or ""
            usage = existing_task.result.get("usage", {})
            toks = usage.get("total_tokens") or existing_task.result.get("total_tokens", 0)
            model_receipt: Dict[str, Any] = {
                "task_id": task_id,
                "model": spec.target_model,
                "duration_seconds": existing_task.duration_seconds or 0.0,
                "exit_code": 0,
                "success": True,
                "tokens_used": toks,
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "cost_usd": 0.0,
                "model_used": spec.target_model,
                "budget_tokens_limit": spec.max_output_tokens,
                "budget_time_limit_seconds": spec.max_duration_seconds,
                "budget_exceeded": bool(toks > spec.max_output_tokens),
            }
        else:
            prompt = self.build_ai_prompt(spec)
            t0 = time.perf_counter()
            logger.info(f"Dispatching website generation task '{task_id}' using model '{spec.target_model}'...")
            task_res = self.coordinator.execute_task(
                task_id=task_id,
                prompt=prompt,
                model=spec.target_model,
                execution_mode="standard",
                execution_policy="READ_ONLY",
                timeout=spec.max_duration_seconds,
                effort="low",
                consequential=False,
                include_memory=False,
            )
            gen_duration = round(time.perf_counter() - t0, 3)

            # Retrieve AI response payload
            raw_output = ""
            model_receipt = {
                "task_id": task_id,
                "model": spec.target_model,
                "duration_seconds": gen_duration,
                "exit_code": getattr(task_res, "exit_code", 0) if hasattr(task_res, "exit_code") else 0,
                "success": task_res.state.value == "COMPLETED" if hasattr(task_res, "state") else False,
            }

            if hasattr(task_res, "result") and isinstance(task_res.result, dict):
                raw_output = task_res.result.get("output") or task_res.result.get("response") or ""
                usage = task_res.result.get("usage", {})
                toks = usage.get("total_tokens") or task_res.result.get("total_tokens", 0)
                model_receipt.update({
                    "tokens_used": toks,
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "cost_usd": 0.0,
                    "model_used": task_res.result.get("model", spec.target_model),
                    "budget_tokens_limit": spec.max_output_tokens,
                    "budget_time_limit_seconds": spec.max_duration_seconds,
                    "budget_exceeded": bool(toks > spec.max_output_tokens or gen_duration > spec.max_duration_seconds),
                })
            elif hasattr(task_res, "output"):
                raw_output = getattr(task_res, "output", "")

        record.model_receipt = model_receipt

        if not raw_output:
            record.status = "FAILED"
            record.error = f"Worker failed to produce response: {getattr(task_res, 'error', 'Empty output')}"
            self._save_record(record)
            return record

        # 2. Extract generated files
        files = self.extract_files_from_response(raw_output)
        if not files or "index.html" not in files:
            record.status = "FAILED"
            record.error = "Could not parse valid index.html from AI worker output."
            self._save_record(record)
            return record

        record.status = "GENERATED"
        record.files = {fname: len(content.encode("utf-8")) for fname, content in files.items()}

        # 3. Static Validation (Security, Accessibility, Semantics)
        val_result = self.validator.validate(files, required_sections=spec.required_sections)
        record.validation = val_result.to_dict()

        if not val_result.valid:
            record.status = "FAILED"
            record.error = f"Validation failed with errors: {'; '.join(val_result.errors)}"
            self._save_record(record)
            return record

        record.status = "VALIDATED"

        # 4. Disposable Staging & Win32 AppContainer Sandbox Verification
        stage_res = self.sandbox_runner.stage_and_verify(site_id=site_id, files=files, output_dir=dist_dir)
        if stage_res.get("status") != "PASSED":
            record.status = "FAILED"
            record.error = (
                f"Sandbox verification failed. Missing assets: {stage_res.get('missing_local_assets')}; "
                f"Syntax errors: {stage_res.get('syntax_errors')}"
            )
            self._save_record(record)
            return record

        record.status = "SANDBOX_VERIFIED"

        # 5. Start Isolated Localhost Preview Server
        if start_preview:
            preview_srv = SitePreviewServer(root_dir=dist_dir)
            preview_url = preview_srv.start()
            self._active_servers[site_id] = preview_srv
            record.preview_url = preview_url
            record.preview_port = preview_srv.port

            # 6. Capture Responsive Multi-Device Screenshots (Desktop, Tablet, Mobile)
            if capture_screenshots:
                shots_dir = site_dir / "screenshots"
                shots = preview_srv.capture_responsive_screenshots(output_dir=shots_dir)
                record.screenshots = [Path(s).name for s in shots]

            record.status = "PREVIEW_READY"

        record.completed_at = datetime.now(timezone.utc).isoformat()
        self._save_record(record)
        return record

    def _safe_site_dir(self, site_id: str) -> Path:
        import re as _re
        sid = str(site_id or "").strip()
        if not _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,95}", sid) or ".." in sid or "/" in sid or "\\" in sid:
            raise ValueError(f"Invalid site_id '{site_id}'.")
        target = (self.builds_dir / sid).resolve()
        target.relative_to(self.builds_dir.resolve())
        return target

    def _save_record(self, record: SiteBuildRecord) -> None:
        """Persist durable delivery receipt for this site build."""
        rec_path = self._safe_site_dir(record.site_id) / "receipt.json"
        rec_path.parent.mkdir(parents=True, exist_ok=True)
        rec_path.write_text(json.dumps(record.to_dict(), indent=2), encoding="utf-8")

    def get_site(self, site_id: str) -> Optional[SiteBuildRecord]:
        """Load a site build record by site_id."""
        try:
            rec_path = self._safe_site_dir(site_id) / "receipt.json"
        except Exception:
            return None
        if not rec_path.exists():
            return None
        try:
            data = json.loads(rec_path.read_text(encoding="utf-8"))
            return SiteBuildRecord.from_dict(data)
        except Exception:
            return None

    def list_sites(self) -> List[SiteBuildRecord]:
        """List all durable site builds in the workspace."""
        sites: List[SiteBuildRecord] = []
        if not self.builds_dir.exists():
            return sites
        for p in self.builds_dir.iterdir():
            if p.is_dir():
                s = self.get_site(p.name)
                if s:
                    sites.append(s)
        sites.sort(key=lambda s: s.created_at, reverse=True)
        return sites

    def stop_preview(self, site_id: str) -> bool:
        """Cleanly terminate an active preview server."""
        if site_id in self._active_servers:
            self._active_servers[site_id].stop()
            del self._active_servers[site_id]
            return True
        return False
