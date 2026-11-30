"""
MILO Site Builder — Visual Quality & Client-Readiness Checklist Evaluator.

Analyzes generated static website artifacts (HTML, CSS, JS) to assess:
1. Navigation Integrity: Broken anchors or missing section IDs.
2. Placeholder Content: Lorem ipsum, template brackets, or unpopulated copy.
3. Imagery Status: Placeholder SVGs/CSS gradients vs production brand photography.
4. Form Simulation: Simulated local demo forms vs real backend endpoints.
5. Client-Readiness Verdict: NEVER claims client readiness when placeholders or simulated forms remain.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class SiteQualityChecklistEvaluator:
    """Evaluates visual quality, navigation, and client-readiness of generated website files."""

    LOREM_PATTERNS = [
        re.compile(r"\blorem\s+ipsum\b", re.IGNORECASE),
        re.compile(r"\bdolor\s+sit\s+amet\b", re.IGNORECASE),
        re.compile(r"\bconsectetur\s+adipiscing\b", re.IGNORECASE),
    ]

    TEMPLATE_BRACKET_PATTERNS = [
        re.compile(r"\[(?:insert|brand|phone|email|address|city|country|todo|replace)[\w\s_-]*\]", re.IGNORECASE),
        re.compile(r"\{\{[\w\s_.-]+\}\}"),
        re.compile(r"\bTODO\b:\s*\w+"),
        re.compile(r"\bTBD\b"),
    ]

    def evaluate(self, files: Dict[str, str], brand_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Run comprehensive visual quality and client-readiness evaluation.
        """
        html = files.get("index.html", "")
        css = files.get("styles.css", "")
        js = files.get("app.js", "")

        nav_check = self._check_navigation(html)
        placeholder_check = self._check_placeholders(html, css, js)
        imagery_check = self._check_imagery(html, css)
        forms_check = self._check_forms(html, js)

        # Determine overall client readiness
        # NEVER claim client readiness if simulated forms, missing production imagery, or broken navigation exist
        reasons_not_ready: List[str] = []
        if not nav_check["passed"]:
            reasons_not_ready.append("Broken internal navigation anchors detected.")
        if not placeholder_check["passed"]:
            reasons_not_ready.append("Unreplaced template or lorem ipsum placeholder text detected.")
        if not imagery_check["passed"]:
            reasons_not_ready.append("Production photography missing (uses geometric SVG/CSS placeholders).")
        if not forms_check["passed"]:
            reasons_not_ready.append("Form submissions are simulated prototype handlers without live backend/CRM integration.")

        client_ready = len(reasons_not_ready) == 0
        verdict = "CLIENT_READY" if client_ready else "PROTOTYPE_DEMO_ONLY"

        if client_ready:
            verdict_message = "All visual quality, navigation, asset, and form checks passed. Client readiness verified."
        else:
            verdict_message = (
                f"Prototype demonstration verified. NOT CLIENT-READY: {'; '.join(reasons_not_ready)}"
            )

        checks = [nav_check, placeholder_check, imagery_check, forms_check]
        for c in checks:
            c["check_id"] = c["id"]
        passed_count = sum(1 for c in checks if c["passed"])
        warn_count = sum(1 for c in checks if not c["passed"] and c.get("severity") == "WARNING")
        fail_count = sum(1 for c in checks if not c["passed"] and c.get("severity") == "ERROR")

        return {
            "verdict": verdict,
            "client_ready": client_ready,
            "verdict_message": verdict_message,
            "brand_name": brand_name,
            "summary": {
                "total_checks": len(checks),
                "passed_checks": passed_count,
                "warning_checks": warn_count,
                "failed_checks": fail_count,
            },
            "checks": checks,
            "navigation": nav_check,
            "placeholders": placeholder_check,
            "imagery": imagery_check,
            "forms": forms_check,
        }

    def _check_navigation(self, html: str) -> Dict[str, Any]:
        """Check whether internal navigation hash links resolve to valid element IDs in the DOM."""
        if not html:
            return {
                "id": "navigation_integrity",
                "name": "Navigation Anchor Integrity",
                "passed": False,
                "severity": "ERROR",
                "status": "FAILED",
                "details": "No HTML markup found to inspect navigation links.",
                "broken_links": [],
                "valid_links": [],
            }

        # Find all IDs defined in the document
        dom_ids = set(re.findall(r"""\bid=['"]([^'"]+)['"]""", html, re.IGNORECASE))

        # Find all href="#..." anchors
        href_targets = re.findall(r"""<a\b[^>]*\bhref=['"]#([^'"]+)['"]""", html, re.IGNORECASE)

        broken: List[str] = []
        valid: List[str] = []

        for target in href_targets:
            t_clean = target.strip()
            if not t_clean or t_clean in ("top", "main", "content"):
                continue
            if t_clean in dom_ids:
                if t_clean not in valid:
                    valid.append(f"#{t_clean}")
            else:
                if t_clean not in broken:
                    broken.append(f"#{t_clean}")

        passed = len(broken) == 0
        if passed:
            details = f"All {len(valid)} internal navigation anchors resolve to matching element IDs in DOM."
        else:
            details = f"Broken navigation anchor(s) detected: {', '.join(broken)} have no matching element ID."

        return {
            "id": "navigation_integrity",
            "name": "Navigation Anchor Integrity",
            "passed": passed,
            "severity": "ERROR" if not passed else "INFO",
            "status": "PASSED" if passed else "FAILED",
            "details": details,
            "broken_links": broken,
            "valid_links": valid,
        }

    def _check_placeholders(self, html: str, css: str, js: str) -> Dict[str, Any]:
        """Check for lorem ipsum copy or unreplaced template brackets."""
        all_text = f"{html}\n{css}\n{js}"
        found_placeholders: List[str] = []

        for pat in self.LOREM_PATTERNS:
            matches = pat.findall(all_text)
            if matches:
                found_placeholders.extend(matches[:3])

        for pat in self.TEMPLATE_BRACKET_PATTERNS:
            matches = pat.findall(all_text)
            if matches:
                found_placeholders.extend(matches[:3])

        passed = len(found_placeholders) == 0
        if passed:
            details = "Clean bespoke copy. No lorem ipsum text or unreplaced template brackets found."
        else:
            details = f"Placeholder copy detected: {', '.join(set(found_placeholders[:5]))}."

        return {
            "id": "placeholder_content",
            "name": "Copy & Narrative Text Quality",
            "passed": passed,
            "severity": "ERROR" if not passed else "INFO",
            "status": "PASSED" if passed else "FAILED",
            "details": details,
            "placeholders_found": list(set(found_placeholders)),
        }

    def _check_imagery(self, html: str, css: str) -> Dict[str, Any]:
        """Check imagery status: placeholder SVGs/CSS versus production photography."""
        has_svg = "<svg" in html.lower()
        has_img = "<img" in html.lower()
        has_bg_img = "background-image" in css.lower() or "background:" in css.lower()

        # Check if real external or local bitmap images (.jpg, .png, .webp) are used
        bitmap_matches = re.findall(r"""['"][^'"]+\.(?:jpg|jpeg|png|webp)['"]""", f"{html} {css}", re.IGNORECASE)

        # For autonomous static prototypes, we deliberately use bespoke SVG / CSS styling
        # so zero network calls are made. This is safe for demo, but NOT client ready.
        is_placeholder_only = len(bitmap_matches) == 0 and (has_svg or has_bg_img or not has_img)

        # For client readiness, imagery passes ONLY if production photography is linked
        passed = not is_placeholder_only and len(bitmap_matches) > 0
        if passed:
            details = f"Production photography referenced ({len(bitmap_matches)} bitmap asset(s))."
        else:
            details = "Imagery utilizes bespoke geometric SVG and CSS gradient placeholders. Production photography required before client launch."

        return {
            "id": "imagery_status",
            "name": "Asset & Imagery Readiness",
            "passed": passed,
            "severity": "WARNING" if not passed else "INFO",
            "status": "PASSED" if passed else "WARNING",
            "details": details,
            "has_svg_graphics": has_svg,
            "has_bitmap_assets": len(bitmap_matches) > 0,
            "bitmap_references": bitmap_matches[:5],
            "uses_placeholders": is_placeholder_only,
        }

    def _check_forms(self, html: str, js: str) -> Dict[str, Any]:
        """Check interactive forms: identify simulated prototype handlers versus live backend."""
        has_form = "<form" in html.lower()
        if not has_form:
            return {
                "id": "simulated_forms",
                "name": "Form Backend & Data Transmission",
                "passed": True,
                "severity": "INFO",
                "status": "PASSED",
                "details": "No interactive input forms present on site.",
                "has_form": False,
                "is_simulated": False,
            }

        # Check for prototype disclaimers and simulated handlers
        has_disclaimer = any(
            kw in html.lower()
            for kw in ["demonstration prototype", "simulated and not transmitted", "sample only", "prototype inquiry"]
        )
        has_event_prevent = "preventdefault" in js.lower() and ("form" in js.lower() or "submit" in js.lower())

        is_simulated = has_disclaimer or has_event_prevent

        # If the form is a simulated prototype, it CANNOT be claimed client-ready
        passed = not is_simulated
        if is_simulated:
            details = "Form submissions are simulated locally with on-page feedback. Requires live CRM/API endpoint integration before client launch."
        else:
            details = "Form connected to live transmission endpoint."

        return {
            "id": "simulated_forms",
            "name": "Form Backend & Data Transmission",
            "passed": passed,
            "severity": "WARNING" if is_simulated else "INFO",
            "status": "PASSED" if passed else "WARNING",
            "details": details,
            "has_form": True,
            "is_simulated": is_simulated,
            "has_prototype_disclaimer": has_disclaimer,
        }
