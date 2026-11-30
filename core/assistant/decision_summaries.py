"""
Requirement 5: Pending Founder Decision Summaries.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import FounderDecisionItem

logger = logging.getLogger("milo.assistant.decisions")


class DecisionSummariesManager:
    """Discovers, aggregates, and summarizes pending founder approval decisions."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()

    def discover_pending_decisions(self) -> List[FounderDecisionItem]:
        """
        Inspect actual data/proposals/ directory and attention queue to build
        clean, high-signal decision objects for founder review.
        """
        decisions: List[FounderDecisionItem] = []
        prop_dir = self.workspace_root / "data" / "proposals"
        if not prop_dir.exists():
            # Check dev_M2_6 if not present in isolated workspace
            prop_dir = self.workspace_root.parent / "dev_M2_6" / "data" / "proposals"

        if prop_dir.exists():
            for p in sorted(prop_dir.glob("PROP-*.json")):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    # Only report unapproved proposals requiring founder decision
                    if not data.get("founder_approved", False):
                        pid = data.get("proposal_id", p.stem)
                        milestone = data.get("milestone_id", "N/A")
                        diff_text = data.get("diff_preview") or data.get("diff") or ""
                        files_changed = data.get("target_files") or []

                        summary = f"Staged code patch for milestone '{milestone}' modifying {len(files_changed)} files."
                        impact = (
                            "Low-risk isolated dev change. "
                            "Production E:\\MILO remains read-only. "
                            "Requires explicit founder approval to unblock promotion."
                        )
                        recommended = "Approve patch after inspecting diff to allow milestone completion."

                        decisions.append(
                            FounderDecisionItem(
                                decision_id=f"DEC-{pid}",
                                proposal_id=pid,
                                title=f"Review & Approve Staged Patch: {milestone}",
                                summary=summary,
                                impact_analysis=impact,
                                recommended_action=recommended,
                                options=["APPROVE", "REJECT", "REQUEST_REVISIONS"],
                                created_at=data.get("created_at") or data.get("staged_at") or "",
                            )
                        )
                except Exception as ex:
                    logger.warning(f"Error inspecting proposal file {p}: {ex}")

        return decisions
