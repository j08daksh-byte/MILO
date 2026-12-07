"""
MILO Scoped Local Browser Capability (Q6).

Reuses installed Edge/Chrome via Playwright Python (`data/py_deps`) with
zero browser binary downloads, zero personal profiles, and strict loopback /
workspace-local HTML fixture confinement.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union
from urllib.parse import urlparse

from ..paths import assert_dev_path_contained


def _ensure_playwright_loaded(ws: Path):
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")
    try:
        from playwright.sync_api import sync_playwright
        return sync_playwright
    except ImportError:
        for base in (ws, Path(__file__).resolve().parent.parent.parent):
            py_deps = base / "data" / "py_deps"
            if py_deps.is_dir() and str(py_deps) not in sys.path:
                sys.path.insert(0, str(py_deps))
        from playwright.sync_api import sync_playwright
        return sync_playwright


class ScopedBrowserOperator:
    """Strictly workspace-fixture and loopback-bounded Playwright operator."""

    ALLOWED_CHANNELS = ("chrome", "msedge")

    def __init__(self, workspace_root: Union[str, Path], *, channel: str = "chrome"):
        self.ws = Path(workspace_root).resolve()
        if channel not in self.ALLOWED_CHANNELS:
            raise ValueError(f"Unsupported browser channel '{channel}'; allowed: {self.ALLOWED_CHANNELS}")
        self.channel = channel

    def validate_local_target(self, target: Union[str, Path]) -> str:
        """Allow ONLY workspace-contained .html/.htm files or 127.0.0.1 loopback HTTP URLs."""
        if isinstance(target, Path) or (isinstance(target, str) and "://" not in target):
            raw_p = Path(target)
            cand = raw_p if raw_p.is_absolute() else (self.ws / raw_p)
            contained = assert_dev_path_contained(cand, self.ws)
            if not contained.is_file() or contained.suffix.lower() not in (".html", ".htm"):
                raise PermissionError(f"Browser fixture must be an existing .html/.htm file inside workspace: {contained}")
            return contained.as_uri()

        parsed = urlparse(str(target).strip())
        if parsed.scheme == "file":
            from urllib.request import url2pathname
            local_path = Path(url2pathname(parsed.path))
            contained = assert_dev_path_contained(local_path, self.ws)
            if not contained.is_file() or contained.suffix.lower() not in (".html", ".htm"):
                raise PermissionError(f"Blocked non-HTML file URI: {contained}")
            return contained.as_uri()
        if parsed.scheme in ("http", "https"):
            host = (parsed.hostname or "").lower()
            if host not in ("127.0.0.1", "localhost"):
                raise PermissionError(f"Blocked external browser navigation to host '{host}'.")
            if parsed.port is None:
                raise PermissionError("Loopback URL requires explicit port.")
            return str(target).strip()
        raise PermissionError(f"Blocked unsupported URL scheme '{parsed.scheme}'.")

    def run_fixture_workflow(
        self,
        target: Union[str, Path],
        actions: Sequence[Dict[str, Any]],
        *,
        headless: bool = True,
    ) -> Dict[str, Any]:
        """Execute bounded read/extract/fill/click actions in an isolated ephemeral profile."""
        url = self.validate_local_target(target)
        sync_playwright = _ensure_playwright_loaded(self.ws)

        action_results: List[Dict[str, Any]] = []
        extracted: Dict[str, Any] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel=self.channel,
                headless=headless,
                args=["--disable-extensions", "--no-first-run"],
            )
            context = browser.new_context(accept_downloads=False)
            try:
                page = context.new_page()
                # Block all non-local network requests at route level as defense-in-depth
                def _route_guard(route):
                    req_url = route.request.url
                    r_parsed = urlparse(req_url)
                    if r_parsed.scheme in ("file", "data", "about"):
                        route.continue_()
                    elif r_parsed.scheme in ("http", "https") and (r_parsed.hostname or "").lower() in ("127.0.0.1", "localhost"):
                        route.continue_()
                    else:
                        route.abort()

                page.route("**/*", _route_guard)
                page.goto(url, wait_until="domcontentloaded", timeout=15000)

                for step in actions:
                    kind = str(step.get("action") or "").strip().lower()
                    sel = str(step.get("selector") or "").strip()
                    if kind == "read_title":
                        val = page.title()
                        extracted["title"] = val
                        action_results.append({"action": kind, "value": val})
                    elif kind == "extract_text":
                        val = page.locator(sel).first.inner_text(timeout=5000)
                        extracted[sel] = val
                        action_results.append({"action": kind, "selector": sel, "value": val})
                    elif kind == "fill":
                        val = str(step.get("value") or "")
                        page.locator(sel).first.fill(val, timeout=5000)
                        action_results.append({"action": kind, "selector": sel, "filled": True})
                    elif kind == "click":
                        page.locator(sel).first.click(timeout=5000)
                        action_results.append({"action": kind, "selector": sel, "clicked": True})
                    elif kind == "screenshot":
                        out_rel = str(step.get("path") or "").strip()
                        if not out_rel:
                            raise ValueError("Screenshot action requires workspace-relative 'path'.")
                        shot_p = assert_dev_path_contained(self.ws / out_rel, self.ws)
                        shot_p.parent.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=str(shot_p), full_page=True)
                        extracted["screenshot"] = str(shot_p.relative_to(self.ws)).replace("\\", "/")
                        action_results.append({"action": kind, "path": extracted["screenshot"]})
                    else:
                        raise ValueError(f"Unsupported allowlisted browser action '{kind}'.")

                final_title = page.title()
            finally:
                context.close()
                browser.close()

        return {
            "status": "COMPLETED",
            "channel": self.channel,
            "target_url": url,
            "ephemeral_profile": True,
            "downloads_blocked": True,
            "external_network_blocked": True,
            "final_title": final_title,
            "action_results": action_results,
            "extracted": extracted,
        }
