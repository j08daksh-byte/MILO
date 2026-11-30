"""
Requirement 8: Automatic Detection of Missing Information, Contradictions and Blockers.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import BlockerType, DetectedBlocker, ObjectiveStatus, PersonalObjective

logger = logging.getLogger("milo.assistant.blockers")


class BlockerDetector:
    """Analyzes objectives and system state for missing info, contradictions, and blockers."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()

    def analyze(self, objectives: List[PersonalObjective], system_context: Optional[Dict[str, Any]] = None) -> List[DetectedBlocker]:
        blockers: List[DetectedBlocker] = []
        obj_map = {o.objective_id: o for o in objectives}
        now_dt = datetime.now(timezone.utc)

        for obj in objectives:
            # 1. Missing Information Checks
            if obj.status == ObjectiveStatus.ACTIVE:
                if not obj.target_deadline:
                    blockers.append(
                        DetectedBlocker(
                            blocker_id=f"BLK-MISSING-DL-{obj.objective_id}",
                            blocker_type=BlockerType.MISSING_INFORMATION,
                            target_id=obj.objective_id,
                            headline=f"Missing Target Deadline for Active Objective: {obj.title}",
                            description=f"Objective '{obj.objective_id}' is active but has no explicit completion deadline.",
                            remediation_advice="Set an explicit ISO-8601 target_deadline to enable automated reminder escalation.",
                            severity="medium",
                        )
                    )
                if not obj.context_tags:
                    blockers.append(
                        DetectedBlocker(
                            blocker_id=f"BLK-MISSING-TAG-{obj.objective_id}",
                            blocker_type=BlockerType.MISSING_INFORMATION,
                            target_id=obj.objective_id,
                            headline=f"Missing Context Tags for Objective: {obj.title}",
                            description=f"Objective '{obj.objective_id}' has no context tags for contextual memory retrieval.",
                            remediation_advice="Add domain tags (e.g. ['personal', 'nova_horology', 'executive']).",
                            severity="low",
                        )
                    )

            # 2. Contradiction Checks
            if obj.status == ObjectiveStatus.COMPLETED:
                unfinished_sub = [sm for sm in obj.sub_milestones if not sm.get("completed", False)]
                if unfinished_sub:
                    blockers.append(
                        DetectedBlocker(
                            blocker_id=f"BLK-CONTRA-UNFINISHED-{obj.objective_id}",
                            blocker_type=BlockerType.CONTRADICTION,
                            target_id=obj.objective_id,
                            headline=f"Contradiction: Completed Objective with Unfinished Sub-Milestones: {obj.title}",
                            description=(
                                f"Objective '{obj.objective_id}' is marked COMPLETED, but contains "
                                f"{len(unfinished_sub)} uncompleted sub-milestones."
                            ),
                            remediation_advice="Either mark all sub-milestones completed or restore objective status to ACTIVE.",
                            severity="high",
                        )
                    )

            # Check past deadline with active status
            if obj.status == ObjectiveStatus.ACTIVE and obj.target_deadline:
                try:
                    dl = datetime.fromisoformat(obj.target_deadline.replace("Z", "+00:00"))
                    if dl < now_dt:
                        blockers.append(
                            DetectedBlocker(
                                blocker_id=f"BLK-CONTRA-OVERDUE-{obj.objective_id}",
                                blocker_type=BlockerType.CONTRADICTION,
                                target_id=obj.objective_id,
                                headline=f"Contradiction: Active Objective Past Deadline: {obj.title}",
                                description=(
                                    f"Objective '{obj.objective_id}' is marked ACTIVE, but its target deadline "
                                    f"({obj.target_deadline}) has expired."
                                ),
                                remediation_advice="Review progress, complete remaining items, or extend the deadline.",
                                severity="high",
                            )
                        )
                except Exception:
                    pass

            # 3. Dependency Blocked Checks
            for dep_id in obj.dependencies:
                dep_obj = obj_map.get(dep_id)
                if not dep_obj:
                    blockers.append(
                        DetectedBlocker(
                            blocker_id=f"BLK-DEP-MISSING-{obj.objective_id}-{dep_id}",
                            blocker_type=BlockerType.DEPENDENCY_BLOCKED,
                            target_id=obj.objective_id,
                            headline=f"Unresolved Dependency for Objective: {obj.title}",
                            description=f"Objective '{obj.objective_id}' depends on missing objective '{dep_id}'.",
                            remediation_advice=f"Create objective '{dep_id}' or remove it from dependencies.",
                            severity="high",
                        )
                    )
                elif dep_obj.status in (ObjectiveStatus.BLOCKED, ObjectiveStatus.PAUSED):
                    blockers.append(
                        DetectedBlocker(
                            blocker_id=f"BLK-DEP-STALLED-{obj.objective_id}-{dep_id}",
                            blocker_type=BlockerType.DEPENDENCY_BLOCKED,
                            target_id=obj.objective_id,
                            headline=f"Blocked by Upstream Objective: {obj.title}",
                            description=(
                                f"Objective '{obj.objective_id}' is active but blocked because dependency "
                                f"'{dep_id}' is {dep_obj.status.value.upper()}."
                            ),
                            remediation_advice=f"Prioritize resolving blockers on upstream objective '{dep_id}'.",
                            severity="high",
                        )
                    )

        return blockers
