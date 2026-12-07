from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))
PY_DEPS = DEV_ROOT / "data" / "py_deps"
if PY_DEPS.is_dir() and str(PY_DEPS) not in sys.path:
    sys.path.insert(0, str(PY_DEPS))

import uvicorn
from playwright.sync_api import expect, sync_playwright

from core.control_room.server import create_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_client_intake_portal_real_browser_persistence_status_and_xss(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MILO_DISABLE_BACKGROUND_REMINDER_WORKER", "1")
    port = _free_port()
    app = create_app(tmp_path, session_token="test-tok")
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(30):
            if server.started:
                break
            time.sleep(0.1)

        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/portal?token=test-tok", wait_until="networkidle")

            # 1. Fill and submit client intake form with XSS payload
            page.fill("#client_name", "<script>window.__xss=1</script>Acme")
            page.fill("#company_name", "Acme Corp")
            page.fill("#contact_email", "ops@acme.example")
            page.fill("#project_title", "Solar Portal")
            page.fill("#notes", "Build intake")
            page.click("#submit-btn")

            expect(page.locator("#m-projects")).to_have_text("1")
            assert page.locator("#m-clients").text_content() == "1"
            assert page.evaluate("() => window.__xss === undefined") is True

            # 2. Verify persistence on disk + reload (restart simulation)
            assert (tmp_path / "data" / "business" / "clients.json").is_file()
            assert (tmp_path / "data" / "business" / "projects.json").is_file()
            page.reload(wait_until="networkidle")
            assert page.locator("#m-clients").text_content() == "1"
            assert page.locator("#m-projects").text_content() == "1"
            assert "Solar Portal" in page.locator("#projects-list").text_content()

            # 3. Update project status via UI button and verify dashboard metric + disk
            page.click("button:has-text('Mark IN_PROGRESS')")
            expect(page.locator("#m-progress")).to_have_text("1")
            projs = json.loads((tmp_path / "data" / "business" / "projects.json").read_text(encoding="utf-8"))
            assert next(iter(projs.values()))["status"] == "IN_PROGRESS"
            browser.close()
    finally:
        server.should_exit = True
        t.join(timeout=3.0)
