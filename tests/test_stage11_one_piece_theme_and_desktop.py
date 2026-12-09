from __future__ import annotations

from pathlib import Path

from core.control_room.chat_service import MiloChatService
from core.site_builder.anti_ai_slop import AntiAISlopDetector


def test_one_piece_dual_layer_assets_desktop_and_cloud_files() -> None:
    ws = Path(__file__).resolve().parent.parent
    theme_dir = ws / "core" / "control_room" / "static" / "themes" / "one_piece"
    for name in ("gear5_luffy", "zoro_enma", "zoro_moon", "crimson_luffy"):
        assert (theme_dir / f"{name}_color.jpg").exists()
        assert (theme_dir / f"{name}_bw.jpg").exists()

    assert (ws / "core" / "control_room" / "static" / "milo_onepiece.ico").exists()
    assert (ws / "core" / "control_room" / "static" / "milo_companion_v2.ico").exists()
    assert (ws / "core" / "control_room" / "static" / "milo_logo.png").exists()
    html = (ws / "core" / "control_room" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ws / "core" / "control_room" / "static" / "app.js").read_text(encoding="utf-8")
    assert "op-liquid-goo" in html
    assert "op-fluid-blob" in js
    assert (ws / "scripts" / "Launch_MILO_Desktop_App.cmd").exists()
    assert (ws / "Dockerfile").exists()
    assert (ws / "docker-compose.yml").exists()

    slop = AntiAISlopDetector().audit_directory(ws / "core" / "control_room" / "static")
    assert slop["ai_slop_score"] == 0
    assert slop["human_authentic"] is True


def test_chat_service_dynamic_one_piece_theme_routing(tmp_path: Path) -> None:
    chat = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})

    _, m1, tok1, meta1 = chat._route_reply("change theme to zoro moon", confirm_goal_submit=False, allow_ai=False)
    assert m1 == "deterministic_theme_changed"
    assert tok1 == 0
    assert meta1["ui_theme"] == "zoro_moon"

    _, m2, _, meta2 = chat._route_reply("switch theme to crimson luffy", confirm_goal_submit=False, allow_ai=False)
    assert m2 == "deterministic_theme_changed"
    assert meta2["ui_theme"] == "crimson_luffy"

    _, m3, _, meta3 = chat._route_reply("set theme to gear 5", confirm_goal_submit=False, allow_ai=False)
    assert m3 == "deterministic_theme_changed"
    assert meta3["ui_theme"] == "gear5_luffy"
