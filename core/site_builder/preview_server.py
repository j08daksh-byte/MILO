"""
MILO Core Site Builder — Isolated Localhost Preview Server & Responsive Screenshot Engine.

Provides:
- Strict loopback-only HTTP server bound to 127.0.0.1 on an ephemeral port.
- Mandatory Content-Security-Policy and anti-framing headers on every response.
- Headless responsive screenshot capture across Desktop (1440x900), Tablet (768x1024), and Mobile (375x812).
"""

from __future__ import annotations

import http.server
import io
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("milo.site_builder.preview")


class SecureSiteHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Restricted static file request handler enforcing strict local isolation and preview disclaimers."""

    PREVIEW_BANNER = (
        b'<div id="milo-preview-mode-banner" style="position: sticky; top: 0; left: 0; right: 0; '
        b'z-index: 999999; background: #0c0e12; color: #c5a059; border-bottom: 1px solid rgba(197, 160, 89, 0.4); '
        b'font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif; font-size: 11px; '
        b'letter-spacing: 0.08em; padding: 6px 16px; display: flex; align-items: center; justify-content: space-between; '
        b'text-transform: uppercase;">'
        b'<span><strong style="color: #f8f9fa;">MILO PREVIEW ENVIRONMENT</strong> \xe2\x80\xa2 '
        b'SIMULATED PROTOTYPE ONLY \xe2\x80\xa2 NO INQUIRIES OR FORM DATA TRANSMITTED</span>'
        b'<span style="opacity: 0.8; font-size: 10px;">127.0.0.1 LOCALHOST</span>'
        b'</div>\n'
    )

    def __init__(self, *args, directory: str, **kwargs):
        self.served_directory = Path(directory).resolve()
        super().__init__(*args, directory=str(self.served_directory), **kwargs)

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            for index in ["index.html", "index.htm"]:
                index_path = os.path.join(path, index)
                if os.path.exists(index_path):
                    path = index_path
                    break
        ctype = self.guess_type(path)
        if ctype.startswith("text/html") and os.path.isfile(path):
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                modified = re.sub(rb"(<body[^>]*>)", rb"\1\n" + self.PREVIEW_BANNER, raw, count=1, flags=re.IGNORECASE)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(modified)))
                self.end_headers()
                return io.BytesIO(modified)
            except OSError:
                pass
        return super().send_head()

    def end_headers(self):
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "font-src 'self' data:; "
            "connect-src 'none'; "
            "frame-ancestors 'none';",
        )
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Connection", "close")
        super().end_headers()

    def log_message(self, format, *args):
        pass


class SitePreviewServer:
    """Manages the background loopback HTTP preview server and browser launches."""

    DEFAULT_BROWSER_PATHS = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]

    def __init__(self, root_dir: Path, host: str = "127.0.0.1", port: Optional[int] = None):
        self.root_dir = Path(root_dir).resolve()
        self.host = host
        self.port = port or self._find_free_port()
        self._server: Optional[http.server.HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False

    def _find_free_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((self.host, 0))
            return s.getsockname()[1]

    def start(self) -> str:
        if self._running:
            return self.get_url()

        handler_cls = lambda *args, **kwargs: SecureSiteHTTPRequestHandler(
            *args, directory=str(self.root_dir), **kwargs
        )
        self._server = http.server.ThreadingHTTPServer((self.host, self.port), handler_cls)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self._running = True
        logger.info(f"Site preview server active at {self.get_url()} serving '{self.root_dir}'")
        return self.get_url()

    def stop(self) -> None:
        if self._server:
            srv = self._server
            self._server = None
            t = threading.Thread(target=srv.shutdown, daemon=True)
            t.start()
            t.join(timeout=0.8)
            try:
                srv.server_close()
            except Exception:
                pass
        self._running = False
        logger.info("Site preview server stopped.")

    def get_url(self) -> str:
        return f"http://{self.host}:{self.port}/index.html"

    @classmethod
    def resolve_browser_binary(cls) -> Optional[str]:
        for path in cls.DEFAULT_BROWSER_PATHS:
            if os.path.exists(path):
                return path
        for name in ["chrome.exe", "msedge.exe"]:
            w = shutil.which(name)
            if w:
                return w
        return None

    def capture_responsive_screenshots(
        self,
        output_dir: Path,
        viewports: Optional[List[Tuple[str, int, int]]] = None,
    ) -> List[str]:
        browser_exe = self.resolve_browser_binary()
        if not browser_exe:
            logger.warning("No Chrome or Edge browser binary found for headless screenshot capture.")
            return []

        if not self._running:
            self.start()

        time.sleep(0.3)

        out_path = Path(output_dir).resolve()
        out_path.mkdir(parents=True, exist_ok=True)

        specs = viewports or [
            ("desktop", 1440, 900),
            ("tablet", 768, 1024),
            ("mobile", 375, 812),
        ]

        captured_files: List[str] = []
        site_url = self.get_url()

        for name, width, height in specs:
            shot_file = out_path / f"screenshot_{name}.png"
            temp_profile = tempfile.mkdtemp(prefix=f"milo_shot_{name}_")
            try:
                cmd = [
                    browser_exe,
                    "--headless=new",
                    f"--window-size={width},{height}",
                    f"--user-data-dir={temp_profile}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-plugins",
                    "--disable-sync",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-gpu",
                    "--hide-scrollbars",
                    f"--screenshot={str(shot_file)}",
                    site_url,
                ]
                cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                    creationflags=cflags,
                )
                if shot_file.exists() and shot_file.stat().st_size > 0:
                    captured_files.append(str(shot_file))
                    logger.info(f"Captured {name} screenshot ({width}x{height}) -> {shot_file.name}")
            except Exception as ex:
                logger.warning(f"Failed to capture {name} screenshot: {ex}")
            finally:
                try:
                    shutil.rmtree(temp_profile, ignore_errors=True)
                except Exception:
                    pass

        return captured_files
