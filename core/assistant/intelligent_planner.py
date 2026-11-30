"""
MILO Core Personal Assistant — Intelligent Daily Planner & Proactive Neglect Detector.

Synthesizes high-priority personal objectives, deadline escalations, pending founder
decisions, and proactively flags neglected or stalled goals (>3 days inactive, overdue,
or missing next actions) into an actionable Daily Action Plan.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .decision_summaries import DecisionSummariesManager
from .models import (
    DailyActionPlan,
    NeglectedObjective,
    ObjectivePriority,
    ObjectiveStatus,
    PersonalObjective,
)
from .personal_objectives import PersonalObjectivesManager
from .reminder_manager import ReminderManager
from .task_prioritizer import TaskPrioritizer

logger = logging.getLogger("milo.assistant.intelligent_planner")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".plan_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class IntelligentDailyPlanner:
    """Generates optimized daily action schedules and detects neglected commitments."""

    def __init__(
        self,
        workspace_root: Path,
        obj_mgr: Optional[PersonalObjectivesManager] = None,
        rem_mgr: Optional[ReminderManager] = None,
        dec_mgr: Optional[DecisionSummariesManager] = None,
        prioritizer: Optional[TaskPrioritizer] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.obj_mgr = obj_mgr or PersonalObjectivesManager(self.workspace_root)
        self.rem_mgr = rem_mgr or ReminderManager(self.workspace_root)
        self.dec_mgr = dec_mgr or DecisionSummariesManager(self.workspace_root)
        self.prioritizer = prioritizer or TaskPrioritizer(self.workspace_root)
        self.plans_dir = self.workspace_root / "data" / "personal_assistant" / "daily_plans"

    def detect_neglected_objectives(
        self,
        now: Optional[datetime] = None,
        stale_threshold_days: float = 3.0,
    ) -> List[NeglectedObjective]:
        """
        Proactively identifies objectives that are:
        1. Stale (> 3 days with no progress/updates).
        2. Overdue past deadline while active.
        3. Missing defined sub-milestones / next actions.
        4. Dormant P0/P1 objectives.
        """
        now_dt = now or datetime.now(timezone.utc)
        neglected: List[NeglectedObjective] = []

        objectives = self.obj_mgr.list_objectives()
        for obj in objectives:
            if obj.status == ObjectiveStatus.COMPLETED or obj.status == ObjectiveStatus.PAUSED:
                continue

            reasons: List[str] = []
            severity = "warning"

            # 1. Staleness check
            try:
                updated_dt = datetime.fromisoformat(obj.updated_at.replace("Z", "+00:00"))
                days_inactive = max(0.0, (now_dt - updated_dt).total_seconds() / 86400.0)
            except Exception:
                days_inactive = 0.0

            if days_inactive >= stale_threshold_days:
                reasons.append(f"No logged progress or updates for {days_inactive:.1f} days (exceeds {stale_threshold_days}d SLA)")
                if obj.priority in (ObjectivePriority.P0_CRITICAL, ObjectivePriority.P1_HIGH):
                    severity = "critical"

            # 2. Overdue check
            if obj.target_deadline:
                try:
                    dl_dt = datetime.fromisoformat(obj.target_deadline.replace("Z", "+00:00"))
                    if now_dt > dl_dt:
                        diff_hours = (now_dt - dl_dt).total_seconds() / 3600.0
                        reasons.append(f"Target deadline expired {diff_hours:.1f} hours ago")
                        severity = "critical"
                except Exception:
                    pass

            # 3. Missing next actions check
            if not obj.sub_milestones:
                reasons.append("Zero executable sub-milestones or next actions defined")
            else:
                uncompleted = [sm for sm in obj.sub_milestones if not sm.get("completed", False)]
                if not uncompleted and obj.status == ObjectiveStatus.ACTIVE:
                    reasons.append("All sub-milestones marked complete but objective remains active without follow-up phase")

            # 4. Dormant Critical Goal
            if obj.priority == ObjectivePriority.P0_CRITICAL and days_inactive >= 1.5:
                if not any("stale" in r.lower() for r in reasons):
                    reasons.append(f"P0 Critical priority objective dormant for {days_inactive:.1f} days")
                    severity = "critical"

            if reasons:
                remedy = (
                    f"Define next immediate 30-minute action block and assign explicit target completion milestone for '{obj.title}'."
                )
                neglected.append(
                    NeglectedObjective(
                        objective_id=obj.objective_id,
                        title=obj.title,
                        category=obj.category.value,
                        priority=obj.priority.value,
                        days_inactive=round(days_inactive, 1),
                        reasons=reasons,
                        recommended_remedy=remedy,
                        severity=severity,
                    )
                )

        neglected.sort(key=lambda x: (0 if x.severity == "critical" else 1, -x.days_inactive))
        return neglected

    def build_daily_action_plan(
        self,
        date_str: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> DailyActionPlan:
        """
        Assembles a coherent Daily Action Plan for Daksh synthesizing top priorities,
        remedies for neglected objectives, urgent reminders, and pending decisions.
        """
        now_dt = now or datetime.now(timezone.utc)
        plan_date = date_str or now_dt.strftime("%Y-%m-%d")

        # 1. Proactive Neglect Scan
        neglected = self.detect_neglected_objectives(now=now_dt)

        # 2. Prioritized Tasks
        objectives = self.obj_mgr.list_objectives()
        prioritized = self.prioritizer.prioritize_objectives(objectives)

        p0_actions: List[Dict[str, Any]] = []
        p1_actions: List[Dict[str, Any]] = []

        for pt in prioritized:
            item = {
                "task_id": pt.task_id,
                "title": pt.title,
                "objective_id": pt.objective_id,
                "priority_score": pt.score,
                "recommended_action": pt.recommended_action,
                "urgency_score": pt.urgency_score,
            }
            if pt.urgency_score >= 35.0 or pt.importance_score >= 40.0:
                p0_actions.append(item)
            else:
                p1_actions.append(item)

        # 3. Urgent Reminders
        reminders = self.rem_mgr.get_urgent_reminders()
        reminder_dicts = [r.to_dict() for r in reminders]

        # 4. Pending Founder Decisions
        decisions = self.dec_mgr.discover_pending_decisions()
        decision_dicts = [d.to_dict() if hasattr(d, "to_dict") else dict(d.__dict__) for d in decisions]

        # 5. Suggested Structured Time Blocks
        suggested_time_blocks = [
            {
                "time_slot": "09:00 - 11:30",
                "focus_type": "Deep Sovereign Engineering & Architecture",
                "recommended_focus": p0_actions[0]["title"] if p0_actions else "Autonomous loop optimization",
            },
            {
                "time_slot": "13:00 - 14:30",
                "focus_type": "Commercial & Client Mandate Scoping",
                "recommended_focus": "Review pending proposals and execute founder decision gates",
            },
            {
                "time_slot": "16:00 - 17:00",
                "focus_type": "Neglected Goal Remediation & Soak Verification",
                "recommended_focus": (
                    f"Address neglected objective: {neglected[0].title}"
                    if neglected
                    else "Verify active soak telemetry and update campaign ledger"
                ),
            },
        ]

        # 6. Facts vs Assumptions
        verified_facts = [
            f"Active objective inventory: {len(objectives)} goals tracked in persistent store",
            f"Neglected objectives detected: {len(neglected)} requiring executive intervention",
            f"Pending founder decision items: {len(decisions)} awaiting sign-off",
        ]
        assumptions = [
            "Founder availability permits two 90-minute uninterrupted deep work blocks",
            "Third-party external actions remain strictly confined to draft staging ($0.00 spend)",
        ]
        recommendations = [
            f"Immediately review {len(p0_actions)} P0 critical execution items before noon",
            f"Clear {len(decisions)} pending founder approvals to unblock commercial proposal delivery",
        ]

        plan = DailyActionPlan(
            plan_date=plan_date,
            generated_at=now_dt.isoformat(),
            p0_critical_actions=p0_actions[:5],
            p1_high_priority_actions=p1_actions[:5],
            neglected_objectives=neglected,
            urgent_reminders=reminder_dicts,
            pending_decisions=decision_dicts,
            suggested_time_blocks=suggested_time_blocks,
            confidence_score=0.98,
            verified_facts=verified_facts,
            assumptions=assumptions,
            recommendations=recommendations,
        )

        plan_file = self.plans_dir / f"{plan_date}.json"
        _atomic_write_json(plan_file, plan.to_dict())
        logger.info(f"Persisted daily action plan for {plan_date} to {plan_file}.")
        return plan
