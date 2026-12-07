from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.operator import OPERATOR_STAGES, ResumableOperatorWorkflow


def test_resumable_operator_workflow_e2e_with_interruption_and_browser(tmp_path: Path) -> None:
    src_dir = tmp_path / "inputs"
    src_dir.mkdir(parents=True, exist_ok=True)

    # Synthetic safe local inputs (CSV + Markdown + skipped secret-named file)
    (src_dir / "leads.csv").write_text(
        "lead_id,category,amount_usd\n"
        "L1,solar_portal,12000\n"
        "L2,solar_portal,6000\n"
        "L3,advisory_retainer,2500\n",
        encoding="utf-8",
    )
    (src_dir / "brief.md").write_text(
        "# Synthetic CleanEnergy Intake\nTarget: build local lead portal and verify totals.\n",
        encoding="utf-8",
    )
    (src_dir / "ignored_secret_notes.txt").write_text("should be skipped by filename filter", encoding="utf-8")

    # Local workspace HTML fixture for real headless Chrome interaction
    html_rel = "inputs/intake_portal.html"
    (tmp_path / html_rel).write_text(
        "<!doctype html><html><head><title>Synthetic Intake Portal</title></head>"
        "<body>"
        "<input id='budget' type='text' value='' />"
        "<button id='apply' onclick=\"document.getElementById('summary').textContent='VERIFIED:' + document.getElementById('budget').value;\">Apply</button>"
        "<div id='summary'>PENDING</div>"
        "</body></html>",
        encoding="utf-8",
    )

    wf = ResumableOperatorWorkflow(tmp_path)

    # 1. Unauthorized execution is blocked
    with pytest.raises(PermissionError, match="Explicit authorization"):
        wf.run(
            workflow_id="OP-UNAUTH",
            source_dir="inputs",
            output_dir="outputs",
            authorized=False,
        )

    # 2. First bounded run interrupts after 2 stages and saves atomic checkpoint
    p1 = wf.run(
        workflow_id="OP-Q3-E2E",
        source_dir="inputs",
        output_dir="outputs",
        browser_target=html_rel,
        browser_actions=[
            {"action": "read_title"},
            {"action": "fill", "selector": "#budget", "value": "{{total_value}}"},
            {"action": "click", "selector": "#apply"},
            {"action": "extract_text", "selector": "#summary"},
        ],
        authorized=True,
        max_steps_per_run=2,
    )
    assert p1["status"] == "PAUSED_INTERRUPTED"
    assert p1["completed_stages"] == ["file_discovery", "document_extraction"]
    assert p1["stage_executions"] == 2
    assert p1["stage_outputs"]["file_discovery"]["count"] == 3  # leads.csv, brief.md, intake_portal.html (ignored_secret_notes.txt skipped)

    # 3. Resume completes remaining 3 stages without re-executing completed ones
    p2 = wf.run(
        workflow_id="OP-Q3-E2E",
        source_dir="inputs",
        output_dir="outputs",
        browser_target=html_rel,
        browser_actions=[
            {"action": "read_title"},
            {"action": "fill", "selector": "#budget", "value": "{{total_value}}"},
            {"action": "click", "selector": "#apply"},
            {"action": "extract_text", "selector": "#summary"},
        ],
        authorized=True,
        max_steps_per_run=5,
    )
    assert p2["status"] == "COMPLETED"
    assert p2["completed_stages"] == list(OPERATOR_STAGES)
    assert p2["stage_executions"] == 5

    # Verify processed metrics, browser DOM extraction, and created deliverables
    proc = p2["stage_outputs"]["data_processing"]
    assert proc["row_count"] == 3
    assert proc["total_value"] == 20500.0
    assert proc["totals_by_group"] == {"solar_portal": 18000.0, "advisory_retainer": 2500.0}

    br = p2["stage_outputs"]["browser_interaction"]
    assert br["skipped"] is False
    assert br["extracted"]["title"] == "Synthetic Intake Portal"
    assert br["extracted"]["#summary"] == "VERIFIED:20500.0"

    deliv = p2["stage_outputs"]["deliverable_creation_and_verification"]
    assert deliv["acceptance_verified"] is True
    assert (tmp_path / deliv["json_path"]).is_file()
    assert (tmp_path / deliv["md_path"]).is_file()
    assert "20500.0" in (tmp_path / deliv["md_path"]).read_text(encoding="utf-8")

    # 4. Terminal idempotency: re-running completed workflow does not re-execute any stages
    p3 = wf.run(
        workflow_id="OP-Q3-E2E",
        source_dir="inputs",
        output_dir="outputs",
        authorized=True,
    )
    assert p3["stage_executions"] == 5

    # 5. External browser navigation blocked
    with pytest.raises(PermissionError, match="Blocked external browser navigation"):
        wf.run(
            workflow_id="OP-EXT-BLOCK",
            source_dir="inputs",
            output_dir="outputs",
            browser_target="https://example.com:443",
            authorized=True,
        )
