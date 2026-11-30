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
