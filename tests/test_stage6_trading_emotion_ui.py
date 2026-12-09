from __future__ import annotations

from pathlib import Path

from core.business.trading_analyst import TradingAnalystEngine
from core.control_room.chat_service import MiloChatService


def _make_chat(ws: Path) -> MiloChatService:
    return MiloChatService(
        ws,
        lambda: {"summary": {"ready_count": 0}},
        lambda _q=None: {"summary": {}},
        lambda *a, **k: {},
    )


def test_trading_analyst_engine_and_chat_routing(tmp_path: Path) -> None:
    eng = TradingAnalystEngine(tmp_path)
    plan = eng.build_analysis(symbol="BTC/USDT", capital=50000.0, risk_pct=1.5)
    assert plan["symbol"] == "BTC/USDT"
    assert plan["max_risk_amount"] == 750.0
    assert plan["execution_mode"] == "PAPER_ANALYSIS_ONLY"
    assert plan["live_order_requires_founder_approval"] is True

    chat = _make_chat(tmp_path)
    r_trade, m_trade, tok_t, _ = chat._route_reply("do trading", confirm_goal_submit=False, allow_ai=False)
    assert m_trade == "deterministic_trading_analysis"
    assert tok_t == 0
    assert "cannot predict" not in r_trade.lower()
    assert "Risk & Sizing" in r_trade

    r_btc, m_btc, _, _ = chat._route_reply("analyze BTC", confirm_goal_submit=False, allow_ai=False)
    assert m_btc == "deterministic_trading_analysis"
    assert "BTC" in r_btc

    r_jour, m_jour, _, st_j = chat._route_reply("trading journal", confirm_goal_submit=False, allow_ai=False)
    assert m_jour == "deterministic_trading_journal"
    assert st_j["total"] == 3
    assert "BTC" in r_jour


def test_empathetic_companion_and_clean_ui_assets(tmp_path: Path) -> None:
    chat = _make_chat(tmp_path)
    r_mood, m_mood, tok_m, meta_m = chat._route_reply(
        "i am feeling stressed and overwhelmed",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert m_mood == "deterministic_empathetic_companion"
    assert tok_m == 0
    assert meta_m["mood"] == "supportive"
    assert "Daksh" in r_mood

    static_dir = Path(__file__).resolve().parent.parent / "core" / "control_room" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    assert "btn-quick-settings" in html
    assert "milo-thinking-banner" in js
    assert "turn-detail-only" in js
    assert "show-turn-details" in css
    assert "miloPulseOrb" in css
