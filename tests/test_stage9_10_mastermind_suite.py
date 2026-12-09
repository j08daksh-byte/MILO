from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from core.business.market_backtester import MarketFeedAndBacktester
from core.business.media_assembler import MediaAssembler
from core.connectors.remote_and_mail_bridge import ImapInboxWatcher, RemoteMobileBridge
from core.context.semantic_graph_memory import SemanticGraphMemory
from core.control_room.chat_service import MiloChatService
from core.operator.cross_app_operator import CrossAppAutomationOperator
from core.self_dev.proactive_heartbeat import ProactiveHeartbeatEngine
from core.site_builder.staging_deployer import StagingDeployer


def _make_chat(ws: Path) -> MiloChatService:
    return MiloChatService(ws, lambda: {}, lambda _=None: {}, lambda *a, **k: {})


def test_semantic_graph_memory_and_heartbeat(tmp_path: Path) -> None:
    mem = SemanticGraphMemory(tmp_path)
    mem.remember(text="Rahul wants a solar quote portal under 25k INR", namespace="clients", tags=["rahul", "solar"])
    mem.link_entities(subject="Rahul", predicate="requested_project", obj="Solar Quote Portal")
    hit = mem.semantic_search("solar portal budget rahul")
    assert len(hit["memories"]) == 1
    assert len(hit["relations"]) == 1
    assert mem.stats()["memories_count"] == 1

    hb = ProactiveHeartbeatEngine(tmp_path)
    hb.register_rule(name="Nightly Watchdog", action_kind="watchdog_sweep", interval_sec=60.0)
    res = hb.evaluate_due_rules(now_ts=2000.0)
    assert res["executed_count"] == 1
    assert hb.list_rules()["enabled"] == 1


def test_remote_mobile_imap_and_cross_app_gates(tmp_path: Path) -> None:
    mob = RemoteMobileBridge(tmp_path)
    with pytest.raises(PermissionError, match="unauthorized"):
        mob.handle_incoming_command(sender_id="unknown_999", text="system audit")

    mob.authorize_sender("daksh_tg_1")
    routed = mob.handle_incoming_command(sender_id="daksh_tg_1", text="system audit")
    assert routed["mode"] == "deterministic_system_audit"

    imap = ImapInboxWatcher(tmp_path)
    inbox_res = imap.process_incoming_messages([
        {"from_email": "lead@solar.example", "subject": "Re: Portal", "body": "Interested! What is the price?"},
        {"from_email": "stop@spam.example", "subject": "Re: Intro", "body": "Please unsubscribe me."},
    ])
    assert inbox_res["processed_count"] == 2
    assert inbox_res["results"][0]["intent"] == "ASK_PRICE"
    assert inbox_res["results"][0]["draft_id"] is not None
    assert inbox_res["results"][1]["intent"] == "UNSUBSCRIBE"
    assert inbox_res["results"][1]["draft_id"] is None

    cap = CrossAppAutomationOperator(tmp_path)
    with pytest.raises(PermissionError, match="Irreversible GUI action"):
        cap.execute_gui_action(action_label="Click Pay Now", x=200, y=300, founder_approved=False)

    safe_res = cap.execute_gui_action(action_label="Inspect chart tab", x=100, y=100, dry_run=True)
    assert safe_res["status"] == "DRY_RUN_PLANNED"
    tabs = cap.list_cdp_tabs(fetcher=lambda _u: [{"id": "t1", "title": "ChatGPT", "url": "https://chatgpt.com", "type": "page"}])
    assert tabs["tabs_count"] == 1


def test_media_assembler_backtester_staging_deployer_and_chat_routes(tmp_path: Path) -> None:
    asm = MediaAssembler(tmp_path)
    bundle = asm.assemble_short_bundle(topic="Automated Lead Finder", with_ffmpeg_render=False)
    assert Path(bundle["poster_path"]).exists()
    assert Path(bundle["srt_path"]).exists()
    assert bundle["status"] == "ASSEMBLED_AWAITING_FFMPEG"

    bt_eng = MarketFeedAndBacktester(tmp_path)
    closes = [100.0 + (i * 0.5) + ((i % 4) - 1.5) for i in range(60)]
    bt = bt_eng.run_sma_backtest(closes=closes, symbol="BTCUSDT")
    assert bt["candles_count"] == 60
    assert bt["trades_count"] >= 1

    site_src = tmp_path / "clean_site"
    site_src.mkdir()
    (site_src / "index.html").write_text("<html><body><h1>Daksh Studio</h1><p>Real solar calculators.</p></body></html>", encoding="utf-8")
    dep = StagingDeployer(tmp_path)
    staged = dep.prepare_staging_bundle(source_dir=site_src, project_name="daksh-studio")
    assert staged["human_authentic"] is True
    with pytest.raises(PermissionError, match="founder_approved=True"):
        dep.execute_deploy(deploy_id=staged["deploy_id"], project_name="daksh-studio", founder_approved=False)
    ok_dep = dep.execute_deploy(deploy_id=staged["deploy_id"], project_name="daksh-studio", founder_approved=True)
    assert ok_dep["status"] == "APPROVED_READY_FOR_CLI_PUSH"

    chat = _make_chat(tmp_path)
    assert chat._route_reply("remember graph: Client Priya wants an e-commerce app", confirm_goal_submit=False, allow_ai=False)[1] == "deterministic_graph_memory_saved"
    assert chat._route_reply("search memory graph: priya app", confirm_goal_submit=False, allow_ai=False)[1] == "deterministic_graph_memory_search"
    assert chat._route_reply("add heartbeat Daily Audit: system_audit", confirm_goal_submit=False, allow_ai=False)[1] == "deterministic_heartbeat_added"
    assert chat._route_reply("run heartbeat", confirm_goal_submit=False, allow_ai=False)[1] == "deterministic_heartbeat_run"
    assert chat._route_reply("mobile bridge status", confirm_goal_submit=False, allow_ai=False)[1] == "deterministic_mobile_bridge_status"
    assert chat._route_reply("assemble short: AI Receptionist", confirm_goal_submit=False, allow_ai=False)[1] == "deterministic_media_assembled"
    with patch.object(MarketFeedAndBacktester, "fetch_binance_candles", side_effect=RuntimeError("offline")):
        assert chat._route_reply("backtest BTCUSDT", confirm_goal_submit=False, allow_ai=False)[1] == "deterministic_market_backtest"
