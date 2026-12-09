"""
MILO Mastermind Upgrade #2 — Cross-App Browser CDP & Desktop GUI Operator.

Provides:
- Chrome DevTools Protocol (`127.0.0.1:9222`) open-tab discovery & inspection
  for coordinating between live web sessions (ChatGPT, Antigravity, YouTube Studio, etc.)
  when launched with `--remote-debugging-port`.
- Windows `user32.dll` / Win32 screen-size & bounded GUI action planning.
- Strict fail-closed gate on irreversible UI actions (`pay`, `checkout`, `transfer`,
  `delete`, `publish`, `send email`) unless `founder_approved=True`.
"""

from __future__ import annotations

import ctypes
import json
import os
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..paths import is_production_root

IRREVERSIBLE_UI_KEYWORDS = (
    "pay",
    "checkout",
    "transfer",
    "wire",
    "delete",
    "remove account",
    "publish",
    "post live",
    "send email",
    "submit order",
)


class CrossAppAutomationOperator:
    """Coordinates Chrome CDP tabs and gated Windows GUI actions."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing CrossAppAutomationOperator inside READ-ONLY production '{self.ws}'.")

    def list_cdp_tabs(
        self,
        *,
        port: int = 9222,
        fetcher: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
    ) -> Dict[str, Any]:
        url = f"http://127.0.0.1:{int(port)}/json/list"
        if fetcher is not None:
            tabs = fetcher(url)
            return {"status": "CDP_CONNECTED", "port": port, "tabs_count": len(tabs), "tabs": tabs}
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                tabs = json.loads(resp.read().decode("utf-8"))
            clean_tabs = [
                {"id": t.get("id"), "title": t.get("title"), "url": t.get("url"), "type": t.get("type")}
                for t in tabs
                if isinstance(t, dict) and t.get("type") == "page"
            ]
            return {"status": "CDP_CONNECTED", "port": port, "tabs_count": len(clean_tabs), "tabs": clean_tabs}
        except Exception as exc:
            return {
                "status": "CDP_NOT_RUNNING",
                "port": port,
                "tabs_count": 0,
                "tabs": [],
                "hint": f"Launch Chrome with --remote-debugging-port={port} to attach MILO to live tabs ({exc}).",
            }

    @staticmethod
    def get_screen_metrics() -> Dict[str, int]:
        if os.name == "nt":
            try:
                w = int(ctypes.windll.user32.GetSystemMetrics(0))
                h = int(ctypes.windll.user32.GetSystemMetrics(1))
                return {"width": w, "height": h}
            except Exception:
                pass
        return {"width": 1920, "height": 1080}

    def execute_gui_action(
        self,
        *,
        action_label: str,
        action_type: str = "click",
        x: Optional[int] = None,
        y: Optional[int] = None,
        text: Optional[str] = None,
        founder_approved: bool = False,
        dry_run: bool = True,
    ) -> Dict[str, Any]:
        low = f"{action_label} {text or ''}".lower()
        if any(k in low for k in IRREVERSIBLE_UI_KEYWORDS) and not founder_approved:
            raise PermissionError(
                f"Irreversible GUI action '{action_label}' blocked until founder_approved=True."
            )

        metrics = self.get_screen_metrics()
        if x is not None and (x < 0 or x > metrics["width"]):
            raise ValueError(f"X coordinate {x} outside screen width {metrics['width']}.")
        if y is not None and (y < 0 or y > metrics["height"]):
            raise ValueError(f"Y coordinate {y} outside screen height {metrics['height']}.")

        if dry_run or os.name != "nt":
            return {
                "status": "DRY_RUN_PLANNED",
                "action_label": action_label,
                "action_type": action_type,
                "coords": (x, y),
                "screen": metrics,
            }

        if action_type == "click" and x is not None and y is not None:
            ctypes.windll.user32.SetCursorPos(int(x), int(y))
        return {
            "status": "EXECUTED",
            "action_label": action_label,
            "action_type": action_type,
            "coords": (x, y),
            "screen": metrics,
        }
