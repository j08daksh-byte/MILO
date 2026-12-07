from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.server import _derive_csrf_token, create_app
from core.self_dev.attention import AttentionCategory, AttentionSeverity, FounderAttentionQueue


def test_q11_founder_triage_next_action_intervention_alerts_and_safe_controls(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "model_routing.json").write_text('{"providers": {}}', encoding="utf-8")

    # Seed one intervention-only alert + one INFO alert (INFO must be excluded from intervention_only_notifications)
    queue = FounderAttentionQueue(workspace_root=tmp_path)
    queue.raise_item(
        category=AttentionCategory.QUOTA_EXHAUSTED,
        milestone_id="MS-Q11-1",
        reason="Groq quota hold active",
        required_action="Wait for reset or review DEV status",
        severity=AttentionSeverity.ACTION_REQUIRED,
        notify=False,
    )
    queue.raise_item(
        category=AttentionCategory.MILESTONE_COMPLETED,
        milestone_id="MS-Q11-INFO",
        reason="Routine milestone info",
        required_action="None",
        severity=AttentionSeverity.INFO,
        notify=False,
    )

    token = "q11-test-session-token"
    csrf = _derive_csrf_token(token)
    app = create_app(workspace_root=tmp_path, session_token=token)
    client = TestClient(app, base_url="http://127.0.0.1")

    unlock = client.post("/api/auth/unlock", json={"token": token})
    assert unlock.status_code == 200
    headers = {"X-MILO-Token": csrf}

    ov = client.get("/api/overview", headers=headers)
    assert ov.status_code == 200
    triage = ov.json()["founder_triage"]

    assert isinstance(triage["next_founder_action"], str) and len(triage["next_founder_action"]) > 0
    assert set(triage["queue_outcomes"].keys()) == {
        "active",
        "queued",
        "awaiting_approval",
        "completed",
        "failed_blocked",
        "unresolved_attention",
    }
    # Intervention-only notifications exclude INFO chatter
    interventions = triage["intervention_only_notifications"]
    assert len(interventions) == 1
    assert interventions[0]["title"] == "Groq quota hold active"

    # Missing credentials list contains only unconfigured providers (never secret values)
    for c in triage["missing_credentials"]:
        assert "provider_id" in c and "reason" in c
        assert "api_key" not in c and "secret" not in c

    # Safe pause and confirm-gated stop on isolated DEV workspace
    pause_res = client.post("/api/control/pause", json={"reason": "Q11 test pause"}, headers=headers)
    assert pause_res.status_code == 200
    assert pause_res.json()["runner_control"]["paused"] is True

    stop_unconfirmed = client.post("/api/control/stop", json={"reason": "No confirm", "confirm": False}, headers=headers)
    assert stop_unconfirmed.status_code == 403

    stop_confirmed = client.post("/api/control/stop", json={"reason": "Q11 safe stop", "confirm": True}, headers=headers)
    assert stop_confirmed.status_code == 200
    assert stop_confirmed.json()["runner_control"]["stop_requested"] is True
    assert triage["dev_campaign_controls"]["production_supervisor_untouched"] is True
