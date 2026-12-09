from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from core.business.creator_pipeline import AgentOrchestrator, CreatorContentPipeline
from core.control_room.chat_service import MiloChatService
from core.self_dev.feature_builder import FeatureBuilderEngine


def _make_chat(ws: Path) -> MiloChatService:
    return MiloChatService(
        ws,
        lambda: {"summary": {"ready_count": 0}},
        lambda _q=None: {"summary": {}},
        lambda *a, **k: {},
    )


def test_feature_builder_request_propose_approve_and_beep(tmp_path: Path):
    eng = FeatureBuilderEngine(tmp_path)

    with patch("core.self_dev.feature_builder.play_three_beeps_async", return_value=True) as mock_beep:
        req = eng.request_feature(description="Auto-sync daily leads into local CRM sheet")
        prop = eng.propose_improvement(
            title="Auto-retry failed HTML scrape with cache",
            reason="Detected 2 repeated manual retries in outreach workflow",
            target_area="core/business/marketing_engine.py",
        )

    assert mock_beep.call_count == 2
    assert req["beep_triggered"] is True
    assert req["founder_approved"] is False
    assert Path(req["scaffold"]["module_path"]).exists()
    assert Path(req["scaffold"]["test_path"]).exists()
    assert Path(req["scaffold"]["blueprint_path"]).exists()
    assert prop["source"] == "MILO_PROPOSAL"

    listing = eng.list_features()
    assert listing["total"] == 2
    assert listing["pending_count"] == 2

    approved = eng.approve_feature(req["feature_id"])
    assert approved["founder_approved"] is True
    assert approved["status"] == "APPROVED_FOR_BUILD"


def test_creator_pipeline_and_agent_orchestrator(tmp_path: Path):
    cp = CreatorContentPipeline(tmp_path)
    pkg = cp.create_short_package(topic="AI cold email automation", platform="youtube_shorts")
    assert pkg["cost_usd"] == 0.0
    assert Path(pkg["srt_path"]).exists()
    assert len(pkg["script"]) >= 3

    with pytest.raises(PermissionError):
        cp.publish_package(pkg["package_id"], founder_approved=False)

    pub = cp.publish_package(pkg["package_id"], founder_approved=True)
    assert pub["founder_approved"] is True
    assert pub["status"] == "APPROVED_AWAITING_PLATFORM_CREDENTIALS"

    orch = AgentOrchestrator(tmp_path)
    ag = orch.spawn_agent(name="ShortsBot", role="Daily Shorts Script & Subtitle Producer")
    assert ag["name"] == "shortsbot"
    trig = orch.trigger_agent("shortsbot", task_note="morning batch")
    assert trig["run_count"] == 1
    assert orch.list_agents()["active"] == 1


def test_chat_service_stage4_flows(tmp_path: Path):
    chat = _make_chat(tmp_path)

    _, m_beep, tok, _ = chat._route_reply("beep on", confirm_goal_submit=False, allow_ai=False)
    assert m_beep == "deterministic_beep_config"
    assert tok == 0

    with patch("core.self_dev.feature_builder.play_three_beeps_async", return_value=True):
        _, m_feat, _, meta_feat = chat._route_reply(
            "build feature: WhatsApp lead notifier",
            confirm_goal_submit=False,
            allow_ai=False,
        )
    assert m_feat == "deterministic_feature_staged"
    fid = meta_feat["feature_id"]

    t_back, m_back, _, _ = chat._route_reply("feature backlog", confirm_goal_submit=False, allow_ai=False)
    assert m_back == "deterministic_feature_backlog"
    assert fid in t_back

    _, m_app, _, _ = chat._route_reply(f"approve feature {fid}", confirm_goal_submit=False, allow_ai=False)
    assert m_app == "deterministic_feature_approved"

    _, m_short, _, _ = chat._route_reply("create short about AI website builder", confirm_goal_submit=False, allow_ai=False)
    assert m_short == "deterministic_creator_short"

    _, m_spawn, _, _ = chat._route_reply("spawn agent growth_bot: Client Finder", confirm_goal_submit=False, allow_ai=False)
    assert m_spawn == "deterministic_agent_spawned"

    _, m_trig, _, _ = chat._route_reply("trigger agent growth_bot: daily scan", confirm_goal_submit=False, allow_ai=False)
    assert m_trig == "deterministic_agent_triggered"

    t_list, m_list, _, _ = chat._route_reply("list agents", confirm_goal_submit=False, allow_ai=False)
    assert m_list == "deterministic_agents_list"
    assert "growth_bot" in t_list
