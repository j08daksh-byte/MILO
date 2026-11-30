"""
Unified Personal Assistant Engine for MILO.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from .blocker_detector import BlockerDetector
from .decision_summaries import DecisionSummariesManager
from .executive_briefing import ExecutiveBriefingGenerator
from .models import (
    DetectedBlocker,
    ExecutiveBriefing,
    FounderDecisionItem,
    ObjectiveCategory,
    ObjectivePriority,
    ObjectiveStatus,
    PersonalObjective,
    PrioritizedTask,
    RadarOpportunity,
    ReminderItem,
)
from .opportunity_radar import OpportunityRadar
from .personal_objectives import PersonalObjectivesManager
from .progress_tracker import ProgressTracker
from .reminder_manager import ReminderManager
from .task_prioritizer import TaskPrioritizer

logger = logging.getLogger("milo.assistant.engine")


class PersonalAssistantEngine:
    """
    Central coordinator for the 8 personal assistant modules:
    1. Personal objectives & project context
    2. Daily executive briefing
    3. Intelligent task prioritization
    4. Deadline & reminder management
    5. Founder decision summaries
    6. Persistent progress tracking
    7. Opportunity radar
    8. Blocker & contradiction detection
    """

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.objectives = PersonalObjectivesManager(self.workspace_root)
        self.reminders = ReminderManager(self.workspace_root)
        self.decisions = DecisionSummariesManager(self.workspace_root)
        self.progress = ProgressTracker(self.workspace_root)
        self.radar = OpportunityRadar(self.workspace_root)
        self.blockers = BlockerDetector(self.workspace_root)
        self.prioritizer = TaskPrioritizer(self.workspace_root)
        self.briefing = ExecutiveBriefingGenerator(
            self.workspace_root,
            obj_mgr=self.objectives,
            rem_mgr=self.reminders,
            dec_mgr=self.decisions,
            prog_mgr=self.progress,
            radar=self.radar,
            blocker_det=self.blockers,
            prioritizer=self.prioritizer,
        )

    def start_session(self, session_id: str) -> None:
        self.progress.record_session_start(session_id)

    def get_daily_briefing(self, date_str: Optional[str] = None) -> ExecutiveBriefing:
        return self.briefing.generate_briefing(date_str=date_str)

    def run_health_and_blocker_audit(self) -> Dict[str, Any]:
        objs = self.objectives.list_objectives()
        detected_blockers = self.blockers.analyze(objs)
        priorities = self.prioritizer.prioritize_objectives(objs, blockers=detected_blockers)
        reminders = self.reminders.get_urgent_reminders()
        decisions = self.decisions.discover_pending_decisions()
        radar_opps = self.radar.scan_opportunities()

        return {
            "total_objectives": len(objs),
            "active_objectives": len([o for o in objs if o.status == ObjectiveStatus.ACTIVE]),
            "detected_blockers_count": len(detected_blockers),
            "detected_blockers": [b.headline for b in detected_blockers],
            "urgent_reminders_count": len(reminders),
            "pending_decisions_count": len(decisions),
            "radar_opportunities_count": len(radar_opps),
            "top_recommended_action": priorities[0].recommended_action if priorities else "None",
        }
