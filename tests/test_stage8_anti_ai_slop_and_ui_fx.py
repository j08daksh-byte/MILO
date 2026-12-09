from __future__ import annotations

from pathlib import Path

from core.control_room.chat_service import MiloChatService
from core.site_builder.anti_ai_slop import AntiAISlopDetector


def test_anti_ai_slop_detector_flags_cliches_and_passes_milo_ui(tmp_path: Path) -> None:
    det = AntiAISlopDetector()
    slop = det.audit_text(
        "<div style='background:#667eea'>Elevate your seamless experience! Trusted by 10,000+ happy users — John Doe</div>",
        source_name="slop.html",
    )
    assert slop["human_authentic"] is False
    assert slop["ai_slop_score"] > 0
    assert slop["findings_count"] >= 4

    static_dir = Path(__file__).resolve().parent.parent / "core" / "control_room" / "static"
    milo_audit = det.audit_directory(static_dir)
    assert milo_audit["files_scanned"] >= 3
    assert milo_audit["ai_slop_score"] == 0
    assert milo_audit["human_authentic"] is True

    chat = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
    reply, mode, tok, meta = chat._route_reply("audit ui for ai slop", confirm_goal_submit=False, allow_ai=False)
    assert mode == "deterministic_anti_ai_slop_audit"
    assert tok == 0
    assert meta["human_authentic"] is True
    assert "0/100" in reply


def test_interactive_cursor_processing_and_poster_assets() -> None:
    static_dir = Path(__file__).resolve().parent.parent / "core" / "control_room" / "static"
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    assert "minimal-hero" in js
    assert "spawnCharacterParticles" in js
    assert "--cursor-x" in js
    assert "beamSlide" in css
    assert "op-light-glass" in css
