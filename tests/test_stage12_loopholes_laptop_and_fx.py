from __future__ import annotations

import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from core.control_room.chat_service import MiloChatService
from core.operator.full_laptop_controller import FullLaptopController
from core.site_builder.anti_ai_slop import AntiAISlopDetector


def _make_chat(ws: Path) -> MiloChatService:
    return MiloChatService(ws, lambda: {}, lambda _=None: {}, lambda *a, **k: {})


def test_full_laptop_docx_csv_chart_zip_url_and_app_safety(tmp_path: Path) -> None:
    ctrl = FullLaptopController(tmp_path)

    # 1. Native DOCX reader
    docx_p = tmp_path / "brief.docx"
    with zipfile.ZipFile(docx_p, "w") as zf:
        zf.writestr(
            "word/document.xml",
            "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
            "<w:body><w:p><w:r><w:t>Hello from MILO DOCX</w:t></w:r></w:p></w:body></w:document>",
        )
    doc_res = ctrl.read_any_document(docx_p)
    assert doc_res["format"] == "docx"
    assert "Hello from MILO DOCX" in doc_res["text"]

    # 2. CSV Analysis + Matplotlib Chart PNG
    csv_p = tmp_path / "sales.csv"
    csv_p.write_text("day,revenue\n1,120\n2,250\n3,310\n", encoding="utf-8")
    ch = ctrl.analyze_csv_and_chart(csv_p, chart_title="Weekly Revenue")
    assert ch["rows"] == 3
    assert Path(ch["chart_path"]).exists()

    # 3. Zip + Unzip round-trip
    zr = ctrl.zip_path(csv_p, archive_name="sales_bundle")
    assert Path(zr["archive_path"]).exists()
    uz = ctrl.unzip_archive(Path(zr["archive_path"]))
    assert (Path(uz["dest_dir"]) / "sales.csv").exists()

    # 4. SSRF guard + BeautifulSoup webpage summary
    with pytest.raises(PermissionError, match="Blocked internal loopback"):
        ctrl.summarize_webpage("http://127.0.0.1:8770/secret")
    web = ctrl.summarize_webpage(
        "https://example.com/article",
        fetcher=lambda _u: "<html><head><title>Grand Line</title></head><body><h1>One Piece</h1><p>Freedom</p></body></html>",
    )
    assert web["title"] == "Grand Line"
    assert "One Piece" in web["excerpt"]

    # 5. Critical process protection
    with pytest.raises(PermissionError, match="critical OS process"):
        ctrl.close_app("explorer", founder_approved=True)
    with pytest.raises(PermissionError, match="founder confirmation"):
        ctrl.close_app("notepad", founder_approved=False)


def test_chat_service_loophole_fixes_self_healer_and_ui_fx(tmp_path: Path) -> None:
    chat = _make_chat(tmp_path)

    # Greeting with "milo" + typo-tolerant "whatt all things you can do ??" must succeed warmly
    r_hi, m_hi, _, _ = chat._route_reply("hello milo how are you ??", confirm_goal_submit=False, allow_ai=False)
    assert m_hi == "deterministic_greeting"
    assert "Daksh" in r_hi

    r_what, m_what, _, _ = chat._route_reply("whatt all things you can do ??", confirm_goal_submit=False, allow_ai=False)
    assert m_what == "deterministic_companion_guide"
    assert "$0.00" not in r_what

    # Normal conversational questions must NOT hijack into dev proposals/approvals
    _, m_conv1, _, _ = chat._route_reply("how should I launch my coffee brand?", confirm_goal_submit=False, allow_ai=False)
    assert m_conv1 != "deterministic_unified_proposal"

    _, m_conv2, _, _ = chat._route_reply("help me make a life decision", confirm_goal_submit=False, allow_ai=False)
    assert m_conv2 != "deterministic_approvals"

    # Self-healing wrapper catches unexpected internal exception gracefully
    with patch.object(chat, "_route_reply", side_effect=ModuleNotFoundError("No module named 'xyz_pkg'")):
        res = chat.handle_user_message("hello", allow_ai=False)
    assert res["assistant_message"]["mode"] == "deterministic_self_healed_error"
    assert "xyz_pkg" in res["assistant_message"]["content"]

    # New laptop chat routes
    csv_p = tmp_path / "metrics.csv"
    csv_p.write_text("x,y\n1,10\n2,20\n", encoding="utf-8")
    _, m_csv, tok_c, _ = chat._route_reply(f"chart csv {csv_p}", confirm_goal_submit=False, allow_ai=False)
    assert m_csv == "deterministic_csv_chart"
    assert tok_c == 0

    _, m_zip, _, _ = chat._route_reply(f"zip {csv_p}", confirm_goal_submit=False, allow_ai=False)
    assert m_zip == "deterministic_zip_created"

    # Clean minimal shell + Settings appearance controls + Anti-AI-Slop check
    static_dir = Path(__file__).resolve().parent.parent / "core" / "control_room" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert "app-shell sidebar-collapsed" in html
    assert "btn-quick-settings" in html
    assert "btn-focus-mode" not in html
    assert "Appearance, Theme & Status" in js
    assert "Ask MILO to Fix" in js
    assert "minimal-hero" in js
    assert AntiAISlopDetector().audit_directory(static_dir)["ai_slop_score"] == 0
