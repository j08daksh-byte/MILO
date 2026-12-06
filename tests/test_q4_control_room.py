from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.server import create_app
from core.economy.quota_recovery_controller import QuotaRecoveryController, QuotaScope
from core.task_store import TaskState, TaskStore


def test_q4_control_room_real_task_history_capabilities_and_auth(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "tasks").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "economy").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "attention").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "model_routing.json").write_text(
        json.dumps({"tiers": {"tier_1": {"model": "gemini-4-hydrogen-low"}}}),
        encoding="utf-8",
    )

    store = TaskStore(storage_dir=str(tmp_path / "data" / "tasks"))
    store.create_task("TASK-DONE-1", "Run local audit check", metadata={"worker_type": "codex_cli", "reserved_provider": "codex"})
    store.update_task_state("TASK-DONE-1", TaskState.RUNNING)
    store.update_task_state("TASK-DONE-1", TaskState.COMPLETED, result={"ok": True})

    store.create_task("TASK-FAIL-1", "Sample failed job")
    store.update_task_state("TASK-FAIL-1", TaskState.RUNNING)
    store.update_task_state("TASK-FAIL-1", TaskState.FAILED, error="synthetic failure check")

    qrc = QuotaRecoveryController(storage_path=tmp_path / "data" / "economy" / "quota_recovery_state.json")
    qrc.checkpoint_on_exhaustion(
        task_id="TASK-FAIL-1",
        state_snapshot={"stage": "paused"},
        provider="google_gemini",
        model="gemini-4-hydrogen-low",
        scope=QuotaScope.ROLLING_5H,
        reason="quota cooldown verify",
    )

    token = "q4-test-session-token-1234567890"
    app = create_app(workspace_root=tmp_path, session_token=token)
    client = TestClient(app, base_url="http://127.0.0.1:8769")

    # 1. Auth enforcement preserved
    assert client.get("/api/overview").status_code == 401
    unlock_resp = client.post("/api/auth/unlock", json={"token": token})
    assert unlock_resp.status_code == 200
    csrf = unlock_resp.json()["csrf_token"]

    # 2. Static assets preserved & served
    idx = client.get("/")
    assert idx.status_code == 200
    assert "Active Workspace" in idx.text
    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert "Capability Truth & Provider Eligibility" in js_resp.text

    # 3. Overview surfaces dynamic workspace name, real TaskStore history, capability truth & provider eligibility
    ov_resp = client.get("/api/overview")
    assert ov_resp.status_code == 200
    ov = ov_resp.json()
    assert ov["workspace_name"] == tmp_path.name
    assert "Dev M2.6" not in ov["presence"]["headline"]
    assert len(ov["durable_tasks"]) == 2
    assert ov["durable_task_counts"]["COMPLETED"] == 1
    assert ov["durable_task_counts"]["FAILED"] == 1
    assert ov["quota_recovery"]["active_count"] == 1
    assert len(ov["capability_truth"]["verified_live"]) >= 4
    assert len(ov["provider_eligibility"]) >= 4

    # 4. Missions & System endpoints surface durable tasks + checkpoints
    ms_resp = client.get("/api/missions")
    assert ms_resp.status_code == 200
    ms_data = ms_resp.json()
    assert {t["task_id"] for t in ms_data["durable_tasks"]} == {"TASK-DONE-1", "TASK-FAIL-1"}
    assert ms_data["quota_recovery"]["checkpoints"][0]["task_id"] == "TASK-FAIL-1"

    sys_resp = client.get("/api/system?refresh_scheduler=false")
    assert sys_resp.status_code == 200
    assert sys_resp.json()["quota_recovery"]["active_count"] == 1

    # 5. Deterministic chat capability truth reflects current runtime (no legacy SKIPPED_NO_OS_ISOLATION lie)
    chat_resp = client.post(
        "/api/chat",
        headers={"X-MILO-Token": csrf},
        json={"text": "Explain MILO's autonomy boundaries and capabilities", "allow_ai": False},
    )
    assert chat_resp.status_code == 200
    chat_body = chat_resp.json()["assistant_message"]
    assert chat_body["tokens_used"] == 0
    assert "Current Capability Truth" in chat_body["content"]
    assert "SKIPPED_NO_OS_ISOLATION" not in chat_body["content"]

    # 6. Local dry-run routing evaluation endpoint works without AI spend
    rt_resp = client.post(
        "/api/routing/evaluate",
        headers={"X-MILO-Token": csrf},
        json={"prompt": "Summarize internal status", "data_classification": "CONFIDENTIAL_PRIVATE", "probe_runtime": False},
    )
    assert rt_resp.status_code == 200
    rt_data = rt_resp.json()
    assert "decision_reason" in rt_data and "selected_provider" in rt_data
