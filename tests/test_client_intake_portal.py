from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))
PY_DEPS = DEV_ROOT / "data" / "py_deps"
if PY_DEPS.is_dir() and str(PY_DEPS) not in sys.path:
    sys.path.insert(0, str(PY_DEPS))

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
            context = browser.new_context()
            # Authenticate via existing session cookie (no token in URL!)
            context.add_cookies([{"name": "milo_cr_session", "value": "test-tok", "domain": "127.0.0.1", "path": "/"}])
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{port}/portal", wait_until="networkidle")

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
            projs = json.loads((tmp_path / "data" / "business" / "projects.json").read_text(encoding="utf-8"))
            pid = next(iter(projs.keys()))
            page.reload(wait_until="networkidle")
            assert page.locator("#m-clients").text_content() == "1"
            assert page.locator("#m-projects").text_content() == "1"
            assert "Solar Portal" in page.locator("#projects-list").text_content()

            # 3. Attempting to mark COMPLETED without verified milestone evidence MUST fail (409)
            csrf_tok = page.locator("meta[name='milo-csrf']").get_attribute("content")
            resp_409 = page.request.post(
                f"http://127.0.0.1:{port}/api/portal/projects/{pid}/status",
                headers={"Content-Type": "application/json", "X-MILO-Token": csrf_tok},
                data=json.dumps({"status": "COMPLETED"}),
            )
            assert resp_409.status == 409

            # 4. Update project status to IN_PROGRESS via UI button
            page.click("button:has-text('Mark IN_PROGRESS')")
            expect(page.locator("#m-progress")).to_have_text("1")
            projs_after = json.loads((tmp_path / "data" / "business" / "projects.json").read_text(encoding="utf-8"))
            assert projs_after[pid]["status"] == "IN_PROGRESS"
            browser.close()
    finally:
        server.should_exit = True
        t.join(timeout=3.0)
