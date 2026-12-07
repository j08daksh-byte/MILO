"""
Requirement 3: Intelligent Task Prioritization & Next-Action Recommendations.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import DetectedBlocker, ObjectivePriority, ObjectiveStatus, PersonalObjective, PrioritizedTask

logger = logging.getLogger("milo.assistant.prioritizer")


class TaskPrioritizer:
    """Computes deterministic multi-factor priority scores and next-action recommendations."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()

    def prioritize_objectives(
        self,
        objectives: List[PersonalObjective],
        blockers: Optional[List[DetectedBlocker]] = None,
    ) -> List[PrioritizedTask]:
        blocker_map: Dict[str, List[str]] = {}
        if blockers:
            for b in blockers:
                blocker_map.setdefault(b.target_id, []).append(b.headline)

        now_dt = datetime.now(timezone.utc)
        results: List[PrioritizedTask] = []

        for obj in objectives:
            if obj.status == ObjectiveStatus.COMPLETED:
                continue

            # 1. Urgency Score (0 - 40)
            urgency = 5.0
            if obj.target_deadline:
                try:
                    dl = datetime.fromisoformat(obj.target_deadline.replace("Z", "+00:00"))
                    diff_hours = (dl - now_dt).total_seconds() / 3600.0
                    if diff_hours < 0:
                        urgency = 40.0  # Overdue
                    elif diff_hours <= 24:
                        urgency = 35.0  # Due within 24h
                    elif diff_hours <= 72:
                        urgency = 25.0  # Due within 3 days
                    elif diff_hours <= 168:
                        urgency = 15.0  # Due within 7 days
                    else:
                        urgency = 10.0
                except Exception:
                    urgency = 5.0

            # 2. Importance Score (0 - 40)
            importance_map = {
                ObjectivePriority.P0_CRITICAL: 40.0,
                ObjectivePriority.P1_HIGH: 30.0,
                ObjectivePriority.P2_MEDIUM: 20.0,
                ObjectivePriority.P3_LOW: 10.0,
            }
            importance = importance_map.get(obj.priority, 20.0)

            # 3. Readiness / Blocker Penalty (-50 to +20)
            obj_blockers = blocker_map.get(obj.objective_id, [])
            if obj.status == ObjectiveStatus.BLOCKED or any("Blocked by" in bk for bk in obj_blockers):
                readiness = -50.0
            elif obj_blockers:
                readiness = -10.0
            else:
                readiness = 20.0

            total_score = round(max(0.0, urgency + importance + readiness), 2)

            # Recommendation synthesis
            if readiness < 0:
                rec_action = f"Unblock upstream dependency: {obj_blockers[0] if obj_blockers else 'Resolve active blocker'}."
            elif urgency >= 35.0:
                rec_action = "Execute immediately: deadline approaching within 24 hours."
            elif importance >= 30.0:
                rec_action = "High strategic impact: schedule dedicated focus block today."
            else:
                rec_action = "Progress according to standard sprint backlog."

            results.append(
                PrioritizedTask(
                    task_id=f"TASK-PRIO-{obj.objective_id}",
                    title=obj.title,
                    objective_id=obj.objective_id,
                    score=total_score,
                    urgency_score=urgency,
                    importance_score=importance,
                    readiness_score=readiness,
                    recommended_action=rec_action,
                    blockers=obj_blockers,
                )
            )

        return sorted(results, key=lambda x: x.score, reverse=True)

    def build_daily_priority_briefing(
        self,
        objectives: List[PersonalObjective],
        blockers: Optional[List[DetectedBlocker]] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        active_objs = [o for o in objectives if o.status != ObjectiveStatus.COMPLETED]
        total_active = len(active_objs)
        prioritized = self.prioritize_objectives(active_objs, blockers=blockers)

        missing_deadline_ids = [o.objective_id for o in active_objs if not o.target_deadline]
        invalid_deadline_ids: List[str] = []
        for o in active_objs:
            if o.target_deadline:
                try:
                    datetime.fromisoformat(o.target_deadline.replace("Z", "+00:00"))
                except Exception:
                    invalid_deadline_ids.append(o.objective_id)

        obj_by_id = {o.objective_id: o for o in active_objs}
        blocked_tasks: List[Dict[str, Any]] = []
        top_tasks: List[Dict[str, Any]] = []
        for task in prioritized:
            obj = obj_by_id.get(task.objective_id)
            is_blocked = (
                (obj is not None and obj.status == ObjectiveStatus.BLOCKED)
                or any("Blocked by" in bk for bk in task.blockers)
            )
            if is_blocked:
                blocked_tasks.append(
                    {
                        "objective_id": task.objective_id,
                        "title": task.title,
                        "score": task.score,
                        "recommended_action": task.recommended_action,
                    }
                )
            else:
                top_tasks.append(
                    {
                        "objective_id": task.objective_id,
                        "title": task.title,
                        "score": task.score,
                        "recommended_action": task.recommended_action,
                        "blockers": list(task.blockers),
                    }
                )

        if top_tasks:
            summary = (
                f"Daily briefing: {total_active} active objectives; "
                f"top priority is '{top_tasks[0]['title']}' (score {top_tasks[0]['score']})."
            )
        else:
            summary = f"Daily briefing: {total_active} active objectives; no unblocked top tasks available."

        return {
            "total_active": total_active,
            "top_tasks": top_tasks,
            "blocked_tasks": blocked_tasks,
            "missing_deadline_ids": missing_deadline_ids,
            "invalid_deadline_ids": invalid_deadline_ids,
            "summary": summary,
        }
