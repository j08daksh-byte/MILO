"""
MILO Autonomous Supervisor Execution Progress & Telemetry Tests.
"""
from core.self_dev.supervisor import MilestoneReport, MilestoneState

def test_milestone_report_baseline():
    r = MilestoneReport(
        milestone_id="M-BASELINE",
        state=MilestoneState.COMPLETED,
        completed_subtasks=1,
        total_subtasks=1,
    )
    assert r.milestone_id == "M-BASELINE"

