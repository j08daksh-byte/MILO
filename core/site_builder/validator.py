"""
MILO Core Site Builder — Security, Semantic & Accessibility Validator.

Enforces zero-trust validation over untrusted AI-generated static website files:
- Path-traversal defense and strict file extension allowlists.
- Prohibits external remote script/stylesheet dependencies and remote network telemetry.
- Enforces semantic HTML5, WCAG AA accessibility basics, and responsive CSS media queries.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

from .models import SiteValidationResult


ALLOWED_EXTENSIONS = {".html", ".css", ".js", ".svg", ".json", ".png", ".jpg", ".jpeg", ".webp"}
DISALLOWED_EXTENSIONS = {".exe", ".bat", ".cmd", ".py", ".sh", ".ps1", ".vbs", ".dll", ".so", ".bin", ".env"}

PROHIBITED_SECURITY_PATTERNS = [
    re.compile(r"""<\s*script[^>]+src\s*=\s*['"]https?://""", re.IGNORECASE),
    re.compile(r"""<\s*link[^>]+href\s*=\s*['"]https?://""", re.IGNORECASE),
    re.compile(r"""\beval\s*\(""", re.IGNORECASE),
    re.compile(r"""\bnew\s+Function\s*\(""", re.IGNORECASE),
    re.compile(r"""\bdocument\.cookie\b""", re.IGNORECASE),
    re.compile(r"""\bwindow\.localStorage\b""", re.IGNORECASE),
    re.compile(r"""\bnavigator\.sendBeacon\b""", re.IGNORECASE),
    re.compile(r"""\bWebSocket\b""", re.IGNORECASE),
    re.compile(r"""\bXMLHttpRequest\b""", re.IGNORECASE),
    re.compile(r"""\bfetch\s*\(\s*['"]https?://""", re.IGNORECASE),
]


class SiteValidator:
    """Validates generated website files before sandbox execution or preview serving."""

    def validate(self, files: Dict[str, str], required_sections: Optional[List[str]] = None) -> SiteValidationResult:
        errors: List[str] = []
        warnings: List[str] = []
        checked: List[str] = list(files.keys())

        # 1. Structure and Path Traversal Checks
        if not files:
            return SiteValidationResult(
                valid=False,
                files_checked=[],
                errors=["No files provided in generated website payload."],
                warnings=[],
            )

        if "index.html" not in files:
            errors.append("Missing mandatory 'index.html' entrypoint.")

        if "styles.css" not in files and not any(k.endswith(".css") for k in files.keys()):
            warnings.append("No standalone styles.css found; checking for inline style block.")

        for fname, content in files.items():
            norm_name = fname.replace("\\", "/").strip()
            if norm_name.startswith("/") or ".." in norm_name or ":" in norm_name:
                errors.append(f"Security violation: path traversal or absolute path detected in '{fname}'.")

            ext = Path(norm_name).suffix.lower()
            if ext in DISALLOWED_EXTENSIONS or ext not in ALLOWED_EXTENSIONS:
                errors.append(f"Disallowed file extension '{ext}' for file '{fname}'.")

            if not content or not content.strip():
                errors.append(f"Generated file '{fname}' is empty.")

        # 2. Static Security & Network Egress Checks
        security_passed = True
        for fname, content in files.items():
            for pat in PROHIBITED_SECURITY_PATTERNS:
                if pat.search(content):
                    errors.append(
                        f"Security violation in '{fname}': matches forbidden pattern '{pat.pattern}'."
                    )
                    security_passed = False

        # 3. HTML5 Semantic & Responsive Structure
        accessibility_passed = True
        responsive_passed = True
        index_content = files.get("index.html", "")

        if index_content:
            lower_html = index_content.lower()
            if "<!doctype html>" not in lower_html:
                errors.append("index.html lacks standard '<!DOCTYPE html>' declaration.")

            if "<html" not in lower_html or "<body" not in lower_html or "</html" not in lower_html:
                errors.append("index.html lacks valid HTML root or body structure.")

            if not re.search(r"""<meta[^>]+name=['"]viewport['"][^>]*>""", index_content, re.IGNORECASE):
                errors.append("index.html lacks required responsive viewport meta tag.")
                responsive_passed = False

            if "<title>" not in lower_html or "</title>" not in lower_html:
                warnings.append("index.html lacks a descriptive <title> tag.")

            # Semantic landmarks
            has_nav = "<nav" in lower_html or "<header" in lower_html
            has_main = "<main" in lower_html or "<section" in lower_html
            has_footer = "<footer" in lower_html

            if not has_nav:
                warnings.append("index.html missing semantic <header> or <nav> landmark.")
            if not has_main:
                warnings.append("index.html missing semantic <main> or <section> landmark.")
            if not has_footer:
                warnings.append("index.html missing semantic <footer> landmark.")

            # Accessibility: images without alt attributes
            img_tags = re.findall(r"""<img\b([^>]*)>""", index_content, re.IGNORECASE)
            for tag_attrs in img_tags:
                if not re.search(r"""\balt\s*=""", tag_attrs, re.IGNORECASE):
                    warnings.append(f"Accessibility warning: <img> tag without alt attribute: <img {tag_attrs.strip()}>")
                    accessibility_passed = False

            # Check required content sections
            req_sec = required_sections or ["navigation", "hero", "showcase", "collections", "about", "cta"]
            for sec in req_sec:
                sec_kw = sec.lower().replace("_", "")
                found = (
                    sec_kw in lower_html
                    or any(k in lower_html for k in [f"id=\"{sec_kw}\"", f"class=\"{sec_kw}\"", f"id='{sec_kw}'"])
                )
                if not found:
                    warnings.append(f"Recommended section '{sec}' not explicitly identified in markup.")

            # Form demonstration disclaimer check
            if "<form" in lower_html:
                has_demo_disclosure = any(
                    kw in lower_html
                    for kw in ["demo", "prototype", "simulat", "sample", "not transmitted", "no inquiries stored"]
                )
                if not has_demo_disclosure:
                    warnings.append(
                        "Form detected without explicit demonstration disclaimer. "
                        "Interactive forms in static preview sites must clarify that submissions are simulated."
                    )

        # 4. Responsive CSS Verification
        css_content = files.get("styles.css", "")
        if not css_content and "<style" in index_content:
            # Extract inline style blocks
            css_matches = re.findall(r"""<style[^>]*>(.*?)</style>""", index_content, re.DOTALL | re.IGNORECASE)
            css_content = "\n".join(css_matches)

        if css_content:
            has_media_query = bool(re.search(r"""@media\s*\(.*?width""", css_content, re.IGNORECASE))
            has_flex_or_grid = bool(re.search(r"""display\s*:\s*(flex|grid)""", css_content, re.IGNORECASE))

            if not has_media_query:
                warnings.append("CSS lacks @media queries for responsive viewport adaptation.")
                responsive_passed = False

            if not has_flex_or_grid:
                warnings.append("CSS lacks flexbox or grid layout rules.")

        is_valid = len(errors) == 0
        return SiteValidationResult(
            valid=is_valid,
            files_checked=checked,
            errors=errors,
            warnings=warnings,
            security_checks_passed=security_passed and is_valid,
            accessibility_checks_passed=accessibility_passed,
            responsive_checks_passed=responsive_passed,
        )
