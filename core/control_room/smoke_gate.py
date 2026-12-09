"""
MILO Mastermind Upgrade #4 — Pre-Launch Headless Browser Smoke Gate.

Launches installed Chrome/Edge via Playwright (`data/py_deps`) against the running
local Control Room server, checks for zero uncaught `pageerror` or `console.error`
events, and verifies core UI DOM containers mount properly.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List


def _load_playwright(ws: Path):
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


def run_control_room_ui_smoke_gate(
    *,
    workspace_root: Path,
    base_url: str = "http://127.0.0.1:8770",
    channel: str = "chrome",
    send_probe_message: str = "",
) -> Dict[str, Any]:
    ws = Path(workspace_root).resolve()
    sess_path = ws / "data" / "control_room" / "session.json"
    token = ""
    if sess_path.exists():
        token = str(json.loads(sess_path.read_text(encoding="utf-8")).get("token") or "")

    sync_playwright = _load_playwright(ws)
    page_errors: List[str] = []
    console_errors: List[str] = []

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="msedge", headless=True, timeout=8000, args=["--no-first-run"])
        except Exception:
            browser = p.chromium.launch(channel=channel, headless=True, timeout=8000, args=["--no-first-run"])
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            url = f"{base_url.rstrip('/')}/?bootstrap={token}" if token else base_url
            page.goto(url, wait_until="domcontentloaded", timeout=12000)
            page.wait_for_selector("#view-chat", timeout=8000)
            page.wait_for_selector("textarea.composer-textarea", timeout=8000)

            probe_reply_seen = False
            if send_probe_message:
                textarea = page.locator("textarea.composer-textarea").first
                if textarea.count() > 0:
                    textarea.fill(send_probe_message)
                    page.locator("button.composer-send-circle, button:has-text('Send')").first.click()
                    page.wait_for_timeout(1200)
                    body_text = page.locator("#view-chat").inner_text()
                    probe_reply_seen = "MILO" in body_text and len(body_text) > 40

            return {
                "passed": (len(page_errors) == 0 and len(console_errors) == 0),
                "page_errors": page_errors,
                "console_errors": console_errors,
                "probe_reply_seen": probe_reply_seen,
                "url": base_url,
            }
        finally:
            browser.close()
