from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.assistant.reminder_manager import ReminderManager
from core.control_room.server import _derive_csrf_token, create_app
from core.economy.quota_recovery_controller import QuotaRecoveryController
from core.self_dev.attention import AttentionCategory, AttentionSeverity, FounderAttentionQueue
from core.self_dev.github_inbox import GitHubInboxManager


def test_unified_dev_end_to_end_control_room_operators_and_recovery(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "model_routing.json").write_text('{"providers": {}}', encoding="utf-8")

    # Seed scoped disposable HTML (Q6) and Notepad .txt (Q7) fixtures inside tmp_path
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    html_fixture = data_dir / "q6_unified.html"
    html_fixture.write_text(
        "<!doctype html><html><head><title>Unified Q6</title></head>"
        "<body><input id='note' /><button id='go' onclick=\"document.getElementById('out').innerText='OK:'+document.getElementById('note').value\">Run</button>"
        "<div id='out'>idle</div></body></html>",
        encoding="utf-8",
    )
    txt_fixture = data_dir / "q7_unified_disposable.txt"
    txt_fixture.write_text("UNIFIED_Q7_INITIAL\n", encoding="utf-8")

    # Seed intervention-only alert + INFO alert (Q11)
    queue = FounderAttentionQueue(workspace_root=tmp_path)
    queue.raise_item(
        category=AttentionCategory.QUOTA_EXHAUSTED,
        milestone_id="MS-UNIFIED-1",
        reason="Groq quota hold preserved",
        required_action="Keep hold until reset",
        severity=AttentionSeverity.ACTION_REQUIRED,
        notify=False,
    )
    queue.raise_item(
        category=AttentionCategory.MILESTONE_COMPLETED,
        milestone_id="MS-UNIFIED-INFO",
        reason="Routine info",
        required_action="None",
        severity=AttentionSeverity.INFO,
        notify=False,
    )

    token = "unified-dev-test-token"
    csrf = _derive_csrf_token(token)
    app = create_app(workspace_root=tmp_path, session_token=token)
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.post("/api/auth/unlock", json={"token": token}).status_code == 200
    headers = {"X-MILO-Token": csrf}

    # Q4 + Q11: Overview, credentials, dry-run routing, and founder triage
    ov = client.get("/api/overview", headers=headers)
    assert ov.status_code == 200
    triage = ov.json()["founder_triage"]
    assert len(triage["intervention_only_notifications"]) == 1
    assert client.get("/api/credentials/status", headers=headers).status_code == 200
    route = client.post("/api/routing/evaluate", json={"prompt": "hello"}, headers=headers)
    assert route.status_code == 200

    # Q5: Deterministic fast path (0 tokens)
    r_hi = client.post("/api/chat", json={"text": "hello", "allow_ai": False}, headers=headers)
    assert r_hi.status_code == 200
    assert r_hi.json()["assistant_message"]["tokens_used"] == 0

    # Q6: Scoped local browser fixture through authenticated Control Room chat
    r_q6 = client.post(
        "/api/chat",
        json={"text": f"inspect local fixture {html_fixture}", "allow_ai": False},
        headers=headers,
    )
    assert r_q6.status_code == 200
    assert r_q6.json()["assistant_message"]["mode"] == "deterministic_scoped_browser"
    assert r_q6.json()["assistant_message"]["tokens_used"] == 0

    # Q7: Scoped Windows 11 Notepad UIA through authenticated Control Room chat
    r_q7 = client.post(
        "/api/chat",
        json={"text": f"inspect notepad fixture {txt_fixture}", "allow_ai": False},
        headers=headers,
    )
    assert r_q7.status_code == 200
    assert r_q7.json()["assistant_message"]["mode"] == "deterministic_windows_uia"
    assert "UNIFIED_Q7_INITIAL" in r_q7.json()["assistant_message"]["content"]

    # Q8: Personal task organizer through Control Room chat
    r_add = client.post("/api/chat", json={"text": "add personal task Unified Q8 check", "allow_ai": False}, headers=headers)
    assert r_add.status_code == 200
    r_plan = client.post("/api/chat", json={"text": "prioritize my personal tasks", "allow_ai": False}, headers=headers)
    assert r_plan.status_code == 200
    assert "Unified Q8 check" in r_plan.json()["assistant_message"]["content"]

    # Q9: Persistent task memory query through Control Room chat
    r_mem = client.post("/api/chat", json={"text": "recall task memory nonexistent_unified_key", "allow_ai": False}, headers=headers)
    assert r_mem.status_code == 200
    assert r_mem.json()["assistant_message"]["mode"] == "deterministic_task_memory"

    # Q10: Self-dev backlog selection through Control Room chat (0 AI calls, no dispatch)
    r_q10 = client.post("/api/chat", json={"text": "select self-dev backlog", "allow_ai": False}, headers=headers)
    assert r_q10.status_code == 200
    assert r_q10.json()["assistant_message"]["mode"] == "deterministic_self_dev_backlog"

    # Q11: Safe DEV pause/stop controls
    assert client.post("/api/control/pause", json={"reason": "Unified pause"}, headers=headers).status_code == 200
    assert client.post("/api/control/stop", json={"reason": "Unified stop", "confirm": True}, headers=headers).status_code == 200

    # Q2 Task 1 recovered & verified via ReminderManager
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    rm = ReminderManager(workspace_root=tmp_path)
    digest = rm.build_actionable_reminder_digest(now=now)
    assert digest["store_exists"] is True and digest["pending_count"] == 0

    # Deterministic dispatcher recovery check (restart / no replay / expired auth)
    (tmp_path / "config" / "github_inbox.json").write_text(
        json.dumps({"repository": "j08daksh-byte/MILO", "issue_number": 3, "authorized_users": ["j08daksh-byte"]}),
        encoding="utf-8",
    )
    t_clock = [1_700_000_000.0]
    (tmp_path / "config" / "remote_pilot_authorization.json").write_text(
        json.dumps({"expires_at": datetime.fromtimestamp(t_clock[0] - 3600, timezone.utc).isoformat(), "authorized_tasks": ["T1"]}),
        encoding="utf-8",
    )
    qrc1 = QuotaRecoveryController(
        storage_path=str(tmp_path / "data" / "quota_recovery_state.json"),
        clock=lambda: t_clock[0],
    )
    qrc1.checkpoint_on_exhaustion(
        task_id="T1",
        provider="gemini",
        model="gemini-4-hydrogen-low",
        state_snapshot={"task_id": "T1", "state": "PENDING"},
        retry_after_seconds=60.0,
    )
    # Simulate restart
    qrc2 = QuotaRecoveryController(
        storage_path=str(tmp_path / "data" / "quota_recovery_state.json"),
        clock=lambda: t_clock[0],
    )
    assert len(qrc2.list_checkpoints()) == 1
    assert qrc2.can_auto_resume("T1").can_resume is False
    t_clock[0] += 120.0
    assert qrc2.can_auto_resume("T1").can_resume is True
    qrc2.mark_resumed("T1")
    # No duplicate replay after resumed
    assert qrc2.can_auto_resume("T1").can_resume is False
    mgr = GitHubInboxManager(workspace_root=str(tmp_path), clock=lambda: t_clock[0])
    assert mgr.quota_recovery_path.name == "quota_recovery_state.json"
    ok_auth, reason_auth = mgr._is_recovery_task_authorized_and_unexpired("T1", "reminder_digest_report")
    assert ok_auth is False and reason_auth == "authorization_expired"
