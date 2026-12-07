from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.business.ceo_planner import execute_ceo_economic_workflow


def test_ceo_economic_workflow_creates_verified_founder_package_without_fabrication(tmp_path: Path) -> None:
    res = execute_ceo_economic_workflow(
        tmp_path,
        "client: Synthetic Apex Solar (fictional); $12,000 fixed-fee lead-capture portal and service showcase site; timeline 2 weeks",
        founder_approved_prototype=True,
    )

    # 1. Service selection & CFO economics: $0.00 spend, zero fabricated revenue, explicit estimate label
    assert res["selected_service"] == "local_lead_portal_and_showcase"
    econ = res["cfo_unit_economics"]
    assert econ["marginal_software_ai_cost_usd"] == 0.0
    assert econ["confirmed_revenue_usd"] == 0.0
    assert econ["estimated_quote_usd"] == 12000.0
    assert econ["estimated_effective_hourly_usd"] == 750.0
    assert econ["status_label"] == "ESTIMATE_AND_ASSUMPTION_ONLY_NOT_CONFIRMED_REVENUE"

    # 2. Approval boundary & zero external actions
    assert res["approval_status"] == "PENDING_FOUNDER_APPROVAL"
    assert res["external_actions_taken"] == []

    # 3. Local prototype delivery + Playwright browser verification + self-review
    assert len(res["prototype_files"]) == 3
    for rel in res["prototype_files"]:
        assert (tmp_path / rel).is_file()
    assert res["browser_verification"]["criteria"] == "playwright_live_render"
    assert res["self_review"]["verdict"] in ("PASS", "PASS_WITH_UNCERTAINTY")

    # 4. Founder-reviewable Markdown & JSON package created with clear evidence vs assumptions separation
    pkg_json = tmp_path / res["package_json_path"]
    pkg_md = tmp_path / res["package_md_path"]
    assert pkg_json.is_file() and pkg_md.is_file()
    md_text = pkg_md.read_text(encoding="utf-8")
    assert "Verified Evidence (Observed Local Facts Only)" in md_text
    assert "CFO Cost & Profitability Estimates (Assumptions Only — Not Confirmed Revenue)" in md_text
    assert "PENDING_FOUNDER_APPROVAL" in md_text
    parsed_pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
    assert parsed_pkg["cfo_unit_economics"]["confirmed_revenue_usd"] == 0.0
