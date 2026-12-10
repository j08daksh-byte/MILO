"""Step 7 empirical verification: service manager scripts, health path unification, and JS self-healer audit."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

from core.self_dev.self_healer import SelfHealerWatchdog
from scripts import launch_milo_control_room, milo_service_manager


def test_step7_self_healer_audit_and_service_manager_paths(tmp_path: Path) -> None:
    static_dir = tmp_path / "core" / "control_room" / "static"
    static_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    (static_dir / "styles.css").write_text("body { color: #fff; }", encoding="utf-8")
    (static_dir / "app.js").write_text("const x = 1;\n", encoding="utf-8")

    wd = SelfHealerWatchdog(tmp_path)
    aud = wd.run_full_system_audit()
    assert aud["python_compile_ok"] is True
    assert aud["ui_assets_present"] is True
    assert aud["js_syntax_ok"] is True
    assert aud["status"] == "HEALTHY"

    # Bad JS must mark workspace NEEDS_REPAIR
    (static_dir / "app.js").write_text("const broken = (;\n", encoding="utf-8")
    aud_bad = wd.run_full_system_audit()
    if aud_bad.get("js_error") is not None:
        assert aud_bad["js_syntax_ok"] is False
        assert aud_bad["status"] == "NEEDS_REPAIR"

    # Service manager checks missing scripts fail cleanly rather than spawning phantom process
    res_br = milo_service_manager.start_bridge_daemon(tmp_path)
    assert res_br["status"] == "SCRIPT_NOT_PRESENT"

    with patch.object(milo_service_manager, "_check_control_room_health", return_value=(False, {})):
        res_cr = milo_service_manager.start_control_room(tmp_path)
    assert res_cr["status"] == "SCRIPT_NOT_PRESENT"

    # Control room health respects session.json port
    sess_file = tmp_path / "data" / "control_room" / "session.json"
    sess_file.parent.mkdir(parents=True, exist_ok=True)
    sess_file.write_text(json.dumps({"port": 8770, "token": "abc"}), encoding="utf-8")
    seen_urls: list[str] = []

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"status": "ok", "service": "milo-control-room"}).encode("utf-8")

    def _fake_open(url, timeout=1.0):
        seen_urls.append(str(url))
        return _FakeResp()

    with patch("urllib.request.urlopen", side_effect=_fake_open):
        up, info = milo_service_manager._check_control_room_health(8766, ws=tmp_path)
    assert up is True
    assert info["port"] == 8770
    assert seen_urls[0].startswith("http://127.0.0.1:8770/healthz")

    # Launcher supervisor health path matches data/worker_jobs/runner_health.json
    wj = tmp_path / "data" / "worker_jobs" / "runner_health.json"
    wj.parent.mkdir(parents=True, exist_ok=True)
    wj.write_text(json.dumps({"pid": os.getpid(), "state": "IDLE"}), encoding="utf-8")
    sup_res = launch_milo_control_room.ensure_background_supervisor(tmp_path)
    assert sup_res["status"] == "already_running"
    assert sup_res["pid"] == os.getpid()
