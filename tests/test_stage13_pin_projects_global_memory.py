from __future__ import annotations

from pathlib import Path

from core.context.semantic_graph_memory import SemanticGraphMemory
from core.control_room.chat_service import MiloChatService


def test_pin_projects_and_cross_chat_global_memory(tmp_path: Path) -> None:
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})

    # 1. Create Projects & Threads, pin secondary thread
    proj = svc.create_project(name="Trading Desk")
    t1 = svc.create_thread(title="Normal chat")["thread"]
    t2 = svc.create_thread(title="Important BTC Strategy", project_id=proj["project_id"])["thread"]
    svc.pin_thread(thread_id=t2["thread_id"], pinned=True)

    listing = svc.list_threads(lane="personal")
    assert listing["projects"][0]["name"] == "Trading Desk"
    # Pinned thread sorts first
    personal = [t for t in listing["threads"] if t["lane"] == "personal"]
    assert personal[0]["thread_id"] == t2["thread_id"]
    assert personal[0]["pinned"] is True
    assert personal[0]["project_id"] == proj["project_id"]

    # Assign t1 to project too
    svc.assign_thread_project(thread_id=t1["thread_id"], project_id=proj["project_id"])
    assert any(t["thread_id"] == t1["thread_id"] and t["project_id"] == proj["project_id"] for t in svc.list_threads()["threads"])

    # 2. Cross-chat Global Memory: remembered in any chat is retrieved in summary for another chat
    SemanticGraphMemory(tmp_path).remember(text="Daksh prefers scalping 15m Nifty breakouts with 1% risk")
    summary = svc._build_personal_records_ai_summary(query="what Nifty breakout risk do I prefer?")
    assert "GlobalMemory" in summary
    assert "15m Nifty" in summary


def test_chatgpt_minimal_composer_and_no_clutter() -> None:
    ws = Path(__file__).resolve().parent.parent
    html = (ws / "core" / "control_room" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ws / "core" / "control_room" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ws / "core" / "control_room" / "static" / "styles.css").read_text(encoding="utf-8")

    assert "focus-badge" not in html
    assert "btn-new-project" in html
    assert "chatgpt-composer" in js
    assert "composer-plus-btn" in js
    assert "autoGrowTextarea" in js
    assert "composer-send-circle" in js
    assert 'btn.textContent = state.micListening ? "Listening..." : "Mic"' not in js
    assert "Smart AI ($0.00)" not in js
    assert "Guide me" not in js and "Guide me" not in html
    assert "Trading Desk" not in js and "Trading Desk" not in html
    assert "Today's Log Pose" not in js and "Today's Log Pose" not in html
    assert "centered-chatgpt" in css
    assert "max-width: 720px" in css
    assert ".turn-meta {\n  display: none;\n}" in css
    assert "background: transparent;" in css
    assert "body.op-light-glass .surface" in css
    assert "body.op-light-glass .toggle-row" in css
    assert "body.op-light-glass .composer-send-circle" in css
    assert "thread-del-btn" in js
    assert "thread-del-btn" in css
    assert "header-status-pill" in html
    assert "view-agents" in html
    assert "Log Pose" not in html and "Bounties" not in html
    assert "renderAgents" in js


def test_agent_create_run_history_and_plain_chat_route(tmp_path: Path) -> None:
    from core.business.creator_pipeline import AgentOrchestrator
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
    reply, mode, tok, meta = svc._route_reply(
        "create an agent for my gmail outreach",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert mode == "deterministic_agent_created"
    assert tok == 0
    assert "Agents" in reply
    agent_name = meta["name"]

    orch = AgentOrchestrator(tmp_path)
    run_res = orch.run_agent_task(agent_name, task_text="check outreach status")
    assert run_res["agent"]["run_count"] == 1
    assert len(run_res["agent"]["history"]) == 1
    assert "Outreach ready" in run_res["output"]

    del_res = orch.delete_agent(agent_name)
    assert del_res["remaining"] == 0


def test_delete_chat_thread_purges_messages_and_memory(tmp_path: Path) -> None:
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
    t = svc.create_thread(title="Secret Scratch Chat")["thread"]
    tid = t["thread_id"]
    svc.handle_user_message("remember my temp secret code 9944", thread_id=tid, allow_ai=False)
    SemanticGraphMemory(tmp_path).remember(text="temp secret code 9944", tags=[tid])

    assert any(x["thread_id"] == tid for x in svc.list_threads(lane="personal")["threads"])
    assert len(SemanticGraphMemory(tmp_path).semantic_search("9944")["memories"]) >= 1

    res = svc.delete_thread(thread_id=tid, purge_memory=True)
    assert res["deleted_thread_id"] == tid
    assert res["deleted_messages_count"] >= 2
    assert res["purged_memories_count"] >= 1
    assert not any(x["thread_id"] == tid for x in svc.list_threads(lane="personal")["threads"])
    assert len(SemanticGraphMemory(tmp_path).semantic_search("9944")["memories"]) == 0
