"""Trusted independent acceptance tests for Q2 Task 2: actionable decision filtering & consolidated proposal report."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.assistant.decision_summaries import DecisionSummariesManager


def test_decision_summaries_filters_rejected_merged_demo_and_tracks_corrupt(tmp_path: Path):
    prop_dir = tmp_path / "data" / "proposals"
    prop_dir.mkdir(parents=True)

    # 1. Truly pending awaiting approval
    (prop_dir / "PROP-LIVE-1.json").write_text(
        json.dumps({
            "proposal_id": "PROP-LIVE-1",
            "milestone_id": "MS-LIVE-1",
            "status": "AWAITING_APPROVAL",
            "founder_approved": False,
            "target_files": ["core/assistant/executive_briefing.py"],
            "created_at": "2026-12-07T00:00:00+00:00",
        }),
        encoding="utf-8",
    )
    # 2. Rejected with founder_approved=False -> MUST NOT appear as pending
    (prop_dir / "PROP-REJ-1.json").write_text(
        json.dumps({
            "proposal_id": "PROP-REJ-1",
            "status": "REJECTED",
            "founder_approved": False,
            "target_files": ["core/x.py"],
        }),
        encoding="utf-8",
    )
    # 3. Historical demo -> MUST NOT appear as pending
    (prop_dir / "PROP-DEMO-1.json").write_text(
        json.dumps({
            "proposal_id": "PROP-DEMO-1",
            "status": "AWAITING_APPROVAL",
            "founder_approved": False,
            "target_files": ["core/demo.py"],
        }),
        encoding="utf-8",
    )
    # 4. Corrupt JSON -> must be tracked safely without crashing
    (prop_dir / "PROP-BAD-1.json").write_text("{broken json", encoding="utf-8")

    mgr = DecisionSummariesManager(workspace_root=tmp_path)
    pending = mgr.discover_pending_decisions()
    assert [p.proposal_id for p in pending] == ["PROP-LIVE-1"]

    report = mgr.build_consolidated_proposal_report()
    assert report["proposals_dir_exists"] is True
    assert report["pending_count"] == 1
    assert report["resolved_or_skipped_count"] == 2
    assert report["corrupt_files"] == ["PROP-BAD-1.json"]
    assert isinstance(report["summary"], str) and len(report["summary"]) > 0


def test_decision_summaries_isolated_when_proposals_dir_missing(tmp_path: Path):
    # Must NOT leak sibling dev_M2_6/data/proposals when workspace proposals dir is absent
    mgr = DecisionSummariesManager(workspace_root=tmp_path)
    assert mgr.discover_pending_decisions() == []
    report = mgr.build_consolidated_proposal_report()
    assert report["proposals_dir_exists"] is False
    assert report["pending_count"] == 0
    assert report["corrupt_files"] == []
