from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.business.autonomous_orchestrator import (
    enqueue_authorized_business_workflow,
    tick_authorized_business_workflows,
)


def _run_supervisor_tick_subprocess(ws: Path) -> list[dict]:
    code = (
        "import json, sys; from pathlib import Path; "
        f"sys.path.insert(0, {repr(str(DEV_ROOT))}); "
        "from core.business.autonomous_orchestrator import tick_authorized_business_workflows; "
        f"res = tick_authorized_business_workflows(Path({repr(str(ws))}), max_steps_per_tick=1); "
        "print(json.dumps(res))"
    )
    proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout.strip())


def test_supervisor_interruption_process_restart_and_terminal_stop(tmp_path: Path) -> None:
    ckpt = enqueue_authorized_business_workflow(
        tmp_path,
        "client: Nova Energy; build telemetry portal and QA suite",
        max_steps=5,
    )
    pid = ckpt["project_id"]
    ckpt_file = tmp_path / "data" / "business" / "autonomous_workflows" / f"{pid}.json"
    assert ckpt["status"] == "QUEUED"

    # Process 1: executes M1 (site_builder), then stops mid-workflow (simulating interruption)
    out1 = _run_supervisor_tick_subprocess(tmp_path)
    assert out1 == [{"project_id": pid, "status": "RUNNING", "steps_executed_count": 1}]
    c1 = json.loads(ckpt_file.read_text(encoding="utf-8"))
    assert c1["steps_executed"][0]["capability"] == "site_builder"

    # Process 2 (fresh process after restart): continues from M2 (real Playwright) without repeating M1
    out2 = _run_supervisor_tick_subprocess(tmp_path)
    assert out2 == [{"project_id": pid, "status": "RUNNING", "steps_executed_count": 2}]
    c2 = json.loads(ckpt_file.read_text(encoding="utf-8"))
    assert c2["steps_executed"][1]["capability"] == "browser_verify"

    # Process 3: reaches M3 (founder_signoff) and terminates at AWAITING_FOUNDER_DECISION
    out3 = _run_supervisor_tick_subprocess(tmp_path)
    assert out3 == [{"project_id": pid, "status": "AWAITING_FOUNDER_DECISION", "steps_executed_count": 3}]

    # Process 4: terminal workflow MUST NOT resume automatically
    out4 = tick_authorized_business_workflows(tmp_path, max_steps_per_tick=1)
    assert out4 == []
    c4 = json.loads(ckpt_file.read_text(encoding="utf-8"))
    assert c4["steps_executed_count"] == 3
