"""Step 3 empirical verification: outreach, web search, IMAP, GUI, creator, trading, and cloud continuity."""

from __future__ import annotations

import email.message
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from core.business.creator_pipeline import AgentOrchestrator, CreatorContentPipeline
from core.business.market_backtester import MarketFeedAndBacktester
from core.business.marketing_engine import ClientOutreachEngine
from core.business.media_assembler import MediaAssembler
from core.business.trading_analyst import TradingAnalystEngine
from core.cloud.cloud_continuity import PortableHealthMonitor, StateBundleManager, SupervisorLeaseManager
from core.connectors.remote_and_mail_bridge import ImapInboxWatcher
from core.operator.cross_app_operator import CrossAppAutomationOperator
from core.operator.full_laptop_controller import FullLaptopController


def test_full_laptop_controller_search_web_and_ssrf_redirect_block(tmp_path: Path) -> None:
    ctrl = FullLaptopController(tmp_path)
    ddg_html = (
        '<div class="result">'
        '<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexampleclinic.com%2F">Example Clinic</a>'
        '<a class="result__snippet">Dental clinic looking for online booking.</a>'
        '</div>'
    )
    res = ctrl.search_web("dental clinic Jaipur", max_results=5, fetcher=lambda _u: ddg_html)
    assert res["count"] == 1
    assert res["results"][0]["url"] == "https://exampleclinic.com/"

    # SSRF redirect protection
    fake_resp = SimpleNamespace(url="http://127.0.0.1:8770/secret", text="secret", status_code=200, raise_for_status=lambda: None)
    with patch("requests.get", return_value=fake_resp):
        with pytest.raises(PermissionError, match="Blocked internal loopback"):
            ctrl.summarize_webpage("https://example.com")


def test_outreach_engine_contact_followup_deterministic_ids_and_imap_fetch(tmp_path: Path) -> None:
    eng = ClientOutreachEngine(tmp_path)

    def _fake_search(q: str, max_results: int):
        return [{"title": "Bright Solar", "url": "https://brightsolar.example", "snippet": "Solar EPC team"}]

    def _fake_fetch(u: str):
        if u.endswith("/contact"):
            return {"status": 200, "url": u, "html": "Reach us at hello@brightsolar.example", "error": ""}
        return {
            "status": 200,
            "url": u,
            "html": '<html><body><a href="/contact">Contact Us</a></body></html>',
            "error": "",
        }

    disc1 = eng.discover_website_prospects(niche="solar", region="Jaipur", search_fn=_fake_search, fetch_fn=_fake_fetch)
    disc2 = eng.discover_website_prospects(niche="solar", region="Jaipur", search_fn=_fake_search, fetch_fn=_fake_fetch)
    assert disc1["emails_found_count"] == 1
    assert disc1["prospects"][0]["public_emails"] == ["hello@brightsolar.example"]
    assert disc1["prospects"][0]["prospect_id"] == disc2["prospects"][0]["prospect_id"]

    # IMAP real message fetch & triage
    msg = email.message.EmailMessage()
    msg["From"] = "Client <founder@brightsolar.example>"
    msg["Subject"] = "Website pricing?"
    msg.set_content("Hi Daksh, how much does a brand showcase site cost?")
    raw_bytes = msg.as_bytes()

    class _FakeImap:
        def __init__(self, _host: str):
            pass

        def login(self, _u: str, _p: str):
            return ("OK", [b"Logged in"])

        def select(self, _folder: str):
            return ("OK", [b"1"])

        def search(self, _charset, _crit: str):
            return ("OK", [b"101"])

        def fetch(self, _uid: bytes, _parts: str):
            return ("OK", [(b"101 (BODY[])", raw_bytes)])

        def logout(self):
            return ("BYE", [])

    watcher = ImapInboxWatcher(tmp_path)
    polled = watcher.poll_live_imap(imap_factory=_FakeImap)
    assert polled["status"] == "POLLED"
    assert polled["unseen_count"] == 1
    assert polled["processed_count"] == 1
    assert polled["results"][0]["intent"] == "ASK_PRICE"
    assert polled["results"][0]["draft_id"].startswith("REP-")


def test_creator_upload_honesty_agent_routing_and_gui_actions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. publish_package does not fake PUBLISHED without actual uploader transport
    monkeypatch.setenv("MILO_YOUTUBE_TOKEN", "fake_token_present")
    cp = CreatorContentPipeline(tmp_path)
    pkg = cp.create_short_package(topic="Local AI automation")
    ready = cp.publish_package(pkg["package_id"], founder_approved=True)
    assert ready["status"] == "APPROVED_READY_FOR_UPLOAD"
    pub = cp.publish_package(pkg["package_id"], founder_approved=True, uploader=lambda p: {"video_id": "YT-99"})
    assert pub["status"] == "PUBLISHED"
    assert pub["upload_receipt"]["video_id"] == "YT-99"

    # 2. AgentOrchestrator routes Shorts agent tasks to CreatorContentPipeline
    orch = AgentOrchestrator(tmp_path)
    orch.spawn_agent(name="creator_bot", role="Daily YouTube Shorts Producer")
    run_out = orch.run_agent_task("creator_bot", task_text="create instagram reel about solar websites")
    assert "instagram_reels" in run_out["output"]

    # 3. MediaAssembler assembles poster & SRT cleanly without erroring
    asm = MediaAssembler(tmp_path)
    bundle = asm.assemble_short_bundle(topic="MILO Shorts Test", with_ffmpeg_render=False, with_voiceover=False)
    assert Path(bundle["poster_path"]).is_file()
    assert Path(bundle["srt_path"]).is_file()

    # 4. CrossAppAutomationOperator real click/type dispatch path (mocked user32 on Windows)
    cap = CrossAppAutomationOperator(tmp_path)
    if sys.platform == "win32":
        calls = {"cursor": 0, "mouse": 0, "input": 0}
        with patch("ctypes.windll.user32.SetCursorPos", side_effect=lambda *_: calls.__setitem__("cursor", calls["cursor"] + 1)), \
             patch("ctypes.windll.user32.mouse_event", side_effect=lambda *_: calls.__setitem__("mouse", calls["mouse"] + 1)), \
             patch("ctypes.windll.user32.SendInput", side_effect=lambda *_: calls.__setitem__("input", calls["input"] + 1)):
            c_res = cap.execute_gui_action(action_label="Click search", action_type="click", x=10, y=20, dry_run=False)
            t_res = cap.execute_gui_action(action_label="Type query", action_type="type", text="MILO", dry_run=False)
        assert c_res["status"] == "EXECUTED" and calls["mouse"] >= 2
        assert t_res["typed_chars"] == 4 and calls["input"] == 4


def test_trading_indicators_sizing_and_cloud_continuity_hardening(tmp_path: Path) -> None:
    bt = MarketFeedAndBacktester(tmp_path)
    bars = bt.fetch_yahoo_candles(
        symbol="^NSEI",
        fetcher=lambda _u: {
            "chart": {
                "result": [
                    {
                        "timestamp": list(range(1000, 1020)),
                        "indicators": {"quote": [{"close": [24000.0 + i * 25.0 for i in range(20)]}]},
                    }
                ]
            }
        },
    )
    assert len(bars) == 20
    ind = bt.compute_technical_indicators([b["close"] for b in bars])
    assert ind["trend_bias"] == "BULLISH"
    assert ind["rsi_14"] > 50.0

    with pytest.raises(RuntimeError, match="refusing synthetic"):
        bt.fetch_yahoo_candles(symbol="^NSEI", fetcher=lambda _u: {"chart": {"result": [], "error": "rate_limit"}})

    tr = TradingAnalystEngine(tmp_path)
    sz = tr.calculate_position_size(capital=100000.0, risk_pct=1.0, entry_price=250.0, stop_loss=240.0, target_price=280.0)
    assert sz["max_risk_amount"] == 1000.0
    assert sz["position_units"] == 100.0
    assert sz["risk_reward_ratio"] == 3.0

    # Cloud continuity directories & health telemetry
    mgr = StateBundleManager(tmp_path)
    assert "data/control_room" in mgr.STATE_DIRECTORIES
    assert "data/business" in mgr.STATE_DIRECTORIES
    tel = PortableHealthMonitor.sample_telemetry()
    assert tel.working_set_mb > 0.0
    lm = SupervisorLeaseManager(tmp_path)
    ok, _ = lm.acquire_lease("win-primary")
    assert ok is True
    assert lm.release_lease("win-primary") is True
