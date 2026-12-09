from __future__ import annotations

from pathlib import Path

from core.control_room.chat_service import MiloChatService
from core.operator.full_laptop_controller import FullLaptopController
from core.self_dev.self_healer import SelfHealerWatchdog


def _make_chat(ws: Path) -> MiloChatService:
    return MiloChatService(
        ws,
        lambda: {"summary": {"ready_count": 0}},
        lambda _q=None: {"summary": {}},
        lambda *a, **k: {},
    )


def test_self_healer_watchdog_stalled_tasks_and_error_diagnosis(tmp_path: Path) -> None:
    wd = SelfHealerWatchdog(tmp_path)
    t1 = wd.start_task(label="long_scrape", expected_max_sec=30.0, now_ts=1000.0)
    res_ok = wd.inspect_stalled_tasks(now_ts=1010.0)
    assert res_ok["running_count"] == 1
    assert res_ok["stalled_recovered_count"] == 0

    res_stalled = wd.inspect_stalled_tasks(now_ts=1045.0)
    assert res_stalled["stalled_recovered_count"] == 1
    assert res_stalled["stalled_recovered"][0]["task_id"] == t1["task_id"]

    diag = wd.diagnose_and_solve_error("ReferenceError: aiRequested is not defined")
    assert "JavaScript" in diag["root_cause"]
    assert "node --check" in diag["recommended_solution"]

    diag_429 = wd.diagnose_and_solve_error("429 RESOURCE_EXHAUSTED")
    assert "quota limit" in diag_429["root_cause"].lower()


def test_full_laptop_controller_pdf_roundtrip_search_and_telemetry(tmp_path: Path) -> None:
    ctrl = FullLaptopController(tmp_path)
    tel = ctrl.get_laptop_telemetry()
    assert tel["cpu_count"] >= 1
    assert tel["disk_total_gb"] > 0

    pdf_res = ctrl.create_pdf_report(
        title="MILO Q1 Summary",
        body="Revenue baseline: $0.00\nAll systems healthy.",
        filename="q1_summary.pdf",
    )
    assert pdf_res["status"] == "CREATED"
    pdf_path = Path(pdf_res["path"])
    assert pdf_path.exists()

    extracted = ctrl.extract_pdf_text(pdf_path)
    assert extracted["total_pages"] == 1
    assert "MILO Q1 Summary" in extracted["text"]

    found = ctrl.find_files("q1_summary", search_roots=[tmp_path])
    assert found["count"] == 1


def test_chat_service_stage7_routes(tmp_path: Path) -> None:
    chat = _make_chat(tmp_path)

    _, m_aud, tok_a, aud = chat._route_reply("system audit", confirm_goal_submit=False, allow_ai=False)
    assert m_aud == "deterministic_system_audit"
    assert tok_a == 0
    assert aud["status"] == "HEALTHY"

    _, m_err, _, _ = chat._route_reply("fix error: No module named 'foo'", confirm_goal_submit=False, allow_ai=False)
    assert m_err == "deterministic_error_diagnosis"

    # Real codebase AttributeError diagnosis (no generic boilerplate!)
    from core.control_room.service import ControlRoomService
    svc = ControlRoomService(tmp_path)
    assert svc.workspace_root == svc.ws
    reply_attr, m_attr, _, d_attr = chat._route_reply(
        "fix error: Control Room error: 'ControlRoomService' object has no attribute 'workspace_root'",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert m_attr == "deterministic_error_diagnosis"
    assert "ControlRoomService" in d_attr["root_cause"]
    assert "workspace_root" in reply_attr

    _, m_tel, _, _ = chat._route_reply("laptop status", confirm_goal_submit=False, allow_ai=False)
    assert m_tel == "deterministic_laptop_telemetry"

    _, m_pdf, _, pdf_meta = chat._route_reply(
        "make pdf report: Daily Plan | Step 1: Audit\nStep 2: Ship",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert m_pdf == "deterministic_laptop_pdf_report"
    assert Path(pdf_meta["path"]).exists()
