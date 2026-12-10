from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from core.business.autonomous_orchestrator import _checkpoint_path
from core.control_room.preferences import NotificationPreferencesStore
from core.control_room.server import create_app
from core.control_room.service import ControlRoomService, _query_scheduled_task_status
from core.site_builder.orchestrator import SiteBuilderOrchestrator


def test_step1_path_traversal_rate_limit_portal_and_locks(tmp_path: Path) -> None:
    # 1. Autonomous workflow checkpoint containment rejects traversal
    import pytest
    with pytest.raises((ValueError, PermissionError)):
        _checkpoint_path(tmp_path, "../session")
    with pytest.raises((ValueError, PermissionError)):
        _checkpoint_path(tmp_path, r"..\..\data\control_room\session")

    # 2. SiteBuilderOrchestrator rejects traversal site_id
    orch = SiteBuilderOrchestrator(workspace_root=tmp_path)
    assert orch.get_site("../../etc") is None

    # 3. _query_scheduled_task_status handles ws=None safely (no NameError)
    res_sched = _query_scheduled_task_status(ws=None)
    assert isinstance(res_sched, dict)

    # 4. ControlRoomService lock + unified_diff key + preview tracking
    svc = ControlRoomService(tmp_path)
    prev = svc._build_proposal_preview({"proposal_id": "PROP-1", "diffs": {"a.py": "+pass"}})
    assert prev["combined_diff"] == prev["unified_diff"]

    # 5. Notification read_ids bounded to 2000
    prefs = NotificationPreferencesStore(tmp_path)
    ids = [f"ID-{i:04d}" for i in range(2100)]
    saved = prefs.mark_read(ids, read=True)
    assert len(saved) <= 2000

    # 6. Server routes enforce ID validation, unlock throttling, and locked /portal
    token = "test_token_1234567890"
    app = create_app(workspace_root=tmp_path, session_token=token)
    client = TestClient(app, base_url="http://127.0.0.1:8770")

    # /portal without session returns 401 locked page (no empty CSRF token)
    rp = client.get("/portal")
    assert rp.status_code == 401

    # Unlock rate-limiting: 10 bad attempts -> 429 on 11th
    for i in range(10):
        r_bad = client.post("/api/auth/unlock", json={"token": f"wrong_token_{i:010d}"})
        assert r_bad.status_code == 403
    r_429 = client.post("/api/auth/unlock", json={"token": "wrong_token_9999999999"})
    assert r_429.status_code == 429

    # Traversal IDs blocked (400 / 404 from _assert_safe_id)
    r_wf = client.get("/api/portal/workflows/bad..id", headers={"X-MILO-Token": token})
    assert r_wf.status_code == 400
    r_site = client.get("/api/sites/bad..site", headers={"X-MILO-Token": token})
    assert r_site.status_code == 400
