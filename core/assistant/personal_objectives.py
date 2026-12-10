"""
Requirement 1: Persistent Personal Objectives & Project Context Manager.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import ObjectiveCategory, ObjectivePriority, ObjectiveStatus, PersonalObjective
from .reminder_manager import ReminderManager
from .task_prioritizer import TaskPrioritizer

logger = logging.getLogger("milo.assistant.objectives")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".obj_", suffix=".tmp")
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


class PersonalObjectivesManager:
    """Manages persistent personal objectives and project context."""

    def __init__(self, workspace_root: Path, store_file: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.store_file = store_file or (self.workspace_root / "data" / "personal_assistant" / "objectives.json")
        self._objectives: Dict[str, PersonalObjective] = {}
        self.load()

    def load(self) -> None:
        if not self.store_file.exists():
            self._objectives = {}
            return
        try:
            raw = json.loads(self.store_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._objectives = {k: PersonalObjective.from_dict(v) for k, v in raw.items()}
        except Exception as e:
            logger.warning(f"Error loading objectives from {self.store_file}: {e}")
            self._objectives = {}

    def save(self) -> None:
        data = {k: v.to_dict() for k, v in self._objectives.items()}
        _atomic_write_json(self.store_file, data)

    def create_objective(
        self,
        objective_id: str,
        title: str,
        description: str,
        category: ObjectiveCategory = ObjectiveCategory.EXECUTIVE,
        priority: ObjectivePriority = ObjectivePriority.P1_HIGH,
        target_deadline: Optional[str] = None,
        context_tags: Optional[List[str]] = None,
        dependencies: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PersonalObjective:
        obj = PersonalObjective(
            objective_id=objective_id,
            title=title,
            description=description,
            category=category,
            priority=priority,
            status=ObjectiveStatus.ACTIVE,
            target_deadline=target_deadline,
            context_tags=context_tags or [],
            dependencies=dependencies or [],
            metadata=metadata or {},
        )
        self._objectives[objective_id] = obj
        self.save()
        return obj

    def get_objective(self, objective_id: str) -> Optional[PersonalObjective]:
        return self._objectives.get(objective_id)

    def update_status(self, objective_id: str, new_status: ObjectiveStatus) -> Optional[PersonalObjective]:
        obj = self._objectives.get(objective_id)
        if obj:
            obj.status = new_status
            obj.updated_at = datetime.now(timezone.utc).isoformat()
            self.save()
        return obj

    def add_sub_milestone(self, objective_id: str, milestone_id: str, title: str, completed: bool = False) -> bool:
        obj = self._objectives.get(objective_id)
        if not obj:
            return False
        obj.sub_milestones.append({
            "milestone_id": milestone_id,
            "title": title,
            "completed": completed,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        obj.updated_at = datetime.now(timezone.utc).isoformat()
        self.save()
        return True

    def list_objectives(
        self,
        category: Optional[ObjectiveCategory] = None,
        status: Optional[ObjectiveStatus] = None,
        tag: Optional[str] = None,
    ) -> List[PersonalObjective]:
        res = list(self._objectives.values())
        if category:
            res = [o for o in res if o.category == category]
        if status:
            res = [o for o in res if o.status == status]
        if tag:
            res = [o for o in res if tag in o.context_tags]
        return sorted(res, key=lambda x: (x.priority.value, x.created_at))

    def update_objective(
        self,
        objective_id: str,
        *,
        title: Optional[str] = None,
        description: Optional[str] = None,
        priority: Optional[ObjectivePriority] = None,
        status: Optional[ObjectiveStatus] = None,
        target_deadline: Optional[str] = None,
        clear_deadline: bool = False,
    ) -> PersonalObjective:
        """Validate and apply a reversible edit to an existing local personal objective."""
        obj = self._objectives.get(objective_id)
        if obj is None:
            raise KeyError(f"Objective '{objective_id}' not found.")

        if target_deadline is not None and not clear_deadline:
            clean_dl = str(target_deadline).strip()
            datetime.fromisoformat(clean_dl.replace("Z", "+00:00"))
        snapshot = {
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "title": obj.title,
            "description": obj.description,
            "priority": obj.priority.value,
            "status": obj.status.value,
            "target_deadline": obj.target_deadline,
        }
        history = list(obj.metadata.get("edit_history") or [])
        history.append(snapshot)
        obj.metadata["edit_history"] = history[-10:]

        if title is not None:
            clean_title = str(title).strip()
            if not clean_title:
                raise ValueError("Objective title must not be empty.")
            obj.title = clean_title
        if description is not None:
            obj.description = str(description).strip()
        if priority is not None:
            obj.priority = priority
        if status is not None:
            obj.status = status
        if clear_deadline:
            obj.target_deadline = None
        elif target_deadline is not None:
            obj.target_deadline = str(target_deadline).strip()

        obj.updated_at = datetime.now(timezone.utc).isoformat()
        self.save()
        return obj

    def delete_objective(self, objective_id: str) -> Dict[str, Any]:
        """Delete a personal objective cleanly from disk."""
        obj = self._objectives.pop(objective_id, None)
        if obj is None:
            raise KeyError(f"Objective '{objective_id}' not found.")
        self.save()
        return {"deleted": objective_id, "title": obj.title}

    def revert_last_edit(self, objective_id: str) -> PersonalObjective:
        """Revert the most recent reversible edit recorded in edit_history."""
        obj = self._objectives.get(objective_id)
        if obj is None:
            raise KeyError(f"Objective '{objective_id}' not found.")
        history = list(obj.metadata.get("edit_history") or [])
        if not history:
            raise ValueError(f"No reversible edit history recorded for '{objective_id}'.")
        prev = history.pop()
        obj.metadata["edit_history"] = history
        obj.title = prev["title"]
        obj.description = prev["description"]
        obj.priority = ObjectivePriority(prev["priority"])
        obj.status = ObjectiveStatus(prev["status"])
        obj.target_deadline = prev["target_deadline"]
        obj.updated_at = datetime.now(timezone.utc).isoformat()
        self.save()
        return obj

    def delete_objective(self, objective_id: str) -> Dict[str, Any]:
        """Delete a personal objective cleanly from disk."""
        obj = self._objectives.pop(objective_id, None)
        if obj is None:
            raise KeyError(f"Objective '{objective_id}' not found.")
        self.save()
        return {"deleted": objective_id, "title": obj.title}

    def get_prioritized_plan(self, blockers: Optional[List[Any]] = None) -> Dict[str, Any]:
        """Prioritize active objectives via TaskPrioritizer while distinguishing missing deadline/store data."""
        store_exists = self.store_file.exists()
        all_objs = list(self._objectives.values())
        active = [o for o in all_objs if o.status != ObjectiveStatus.COMPLETED]
        if not active:
            return {
                "store_exists": store_exists,
                "data_present": bool(all_objs),
                "total_objectives": len(all_objs),
                "active_count": 0,
                "prioritized": [],
                "missing_deadline_ids": [],
                "urgent_reminders": [],
                "missing_data_notice": (
                    "Objectives store not created or empty; add a local task first."
                    if not all_objs
                    else "No active uncompleted tasks remaining."
                ),
            }

        prioritized = TaskPrioritizer(self.workspace_root).prioritize_objectives(active, blockers=blockers)
        missing_deadlines = [o.objective_id for o in active if not (o.target_deadline or "").strip()]
        rem_mgr = ReminderManager(workspace_root=self.workspace_root)
        urgent = [
            {"reminder_id": r.reminder_id, "title": r.title, "severity": r.severity.value}
            for r in rem_mgr.get_urgent_reminders()
        ]
        return {
            "store_exists": store_exists,
            "data_present": True,
            "total_objectives": len(all_objs),
            "active_count": len(active),
            "prioritized": [
                {
                    "task_id": p.task_id,
                    "objective_id": p.objective_id or p.task_id,
                    "title": p.title,
                    "score": p.score,
                    "urgency_score": p.urgency_score,
                    "importance_score": p.importance_score,
                    "readiness_score": p.readiness_score,
                    "recommended_action": p.recommended_action,
                    "blockers": list(p.blockers),
                }
                for p in prioritized
            ],
            "missing_deadline_ids": missing_deadlines,
            "urgent_reminders": urgent,
            "missing_data_notice": (
                f"{len(missing_deadlines)} active task(s) missing target_deadline."
                if missing_deadlines
                else None
            ),
        }
