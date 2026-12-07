from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.business.coo_executor import COOProjectExecutor
from core.business.executive_snapshot import build_executive_snapshot
from core.control_room.chat_service import MiloChatService


def _make_chat(ws: Path) -> MiloChatService:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "milo_policy.json").write_text(
        json.dumps({"version": "1.0.0", "personal_timezone": "Asia/Kolkata"}),
        encoding="utf-8",
    )
    return MiloChatService(
        ws,
        state_provider=lambda: {},
        summary_provider=lambda: "",
        goal_submitter=lambda *a, **k: {},
    )


def test_complete_local_site_builder_and_real_playwright_workflow(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)

    # 1. CEO plan with NO budget -> unknown financials preserved as None
    plan_res = svc.handle_user_message(
        "plan business idea: client: Horizon Robotics; build local telemetry dashboard",
        confirm_goal_submit=True,
        allow_ai=False,
    )
    pid = plan_res["assistant_message"]["metadata"]["project_id"]
    projects = json.loads((tmp_path / "data" / "business" / "projects.json").read_text(encoding="utf-8"))
    assert projects[pid]["budget_usd"] is None
    assert all(m["fee_allocation_usd"] is None for m in projects[pid]["milestones"])

    # 2. COO converts milestones to dependency-aware capability tasks
    conv = svc.handle_user_message(f"coo convert project {pid}", allow_ai=False)["assistant_message"]["metadata"]
    assert conv["created"] == 3

    # 3. M1 (site_builder) creates functional local HTML dashboard
    ex1 = svc.handle_user_message(f"coo execute project {pid}", allow_ai=False)["assistant_message"]["metadata"]
    assert ex1["status"] == "COMPLETED"
    assert ex1["capability"] == "site_builder"
    assert ex1["evidence_path"].endswith("index.html")
    assert ex1["acceptance_evidence"]["criteria"] == "valid_html_structure_and_markers"
    assert (tmp_path / ex1["evidence_path"]).is_file()

    # 4. M2 (browser_verify) verifies the generated site through REAL Playwright
    ex2 = svc.handle_user_message(f"coo execute project {pid}", allow_ai=False)["assistant_message"]["metadata"]
    assert ex2["status"] == "COMPLETED"
    assert ex2["capability"] == "browser_verify"
    assert ex2["acceptance_evidence"]["criteria"] == "playwright_live_render"
    assert "READY_FOR_LOCAL_QA" or ex2["acceptance_evidence"]["title"]

    # 5. M3 (founder_signoff) stops before external deployment
    ex3 = svc.handle_user_message(f"coo execute project {pid}", allow_ai=False)["assistant_message"]["metadata"]
    assert ex3["status"] == "AWAITING_FOUNDER_DECISION"

    # 6. ExecutiveSnapshot reports 2 completed capability tasks + 1 awaiting founder decision
    snap = build_executive_snapshot(tmp_path)
    assert snap["coo_execution"]["completed_tasks"] == 2
    assert len(snap["coo_execution"]["awaiting_founder_decisions"]) == 1


def test_dependency_evidence_revalidation_blocks_tampered_artifact(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)
    pid = svc.handle_user_message(
        "plan business idea: client: Tamper Test; build local site",
        confirm_goal_submit=True,
        allow_ai=False,
    )["assistant_message"]["metadata"]["project_id"]

    ex = COOProjectExecutor(tmp_path)
    ex.convert_milestones_to_tasks(pid)
    r1 = ex.execute_next_task(pid)
    assert r1["status"] == "COMPLETED"

    # Tamper with M1's HTML artifact on disk -> M2 MUST be BLOCKED by revalidation
    (tmp_path / r1["evidence_path"]).write_text("<html><body>corrupted</body></html>", encoding="utf-8")
    r2 = ex.execute_next_task(pid)
    assert r2["status"] == "BLOCKED"
    assert "SHA-256 mismatch" in r2["blocker"]
