"""
Practical COO Project Execution Capability.

Reuses ClientProjectManager, ProjectPlan, TaskStore, and PersistentTaskMemory to:
1. Convert confirmed project milestones into actionable, dependency-aware tasks.
2. Select the next eligible task based on priority, dependencies, and capabilities.
3. Execute permitted local tasks (deliverable generation inside DEV workspace).
4. Track verified deliverables, progress, failures, and blockers persistently.
5. Report actionable founder decisions (never auto-executing consequential external actions).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..antigravity import sanitize_text
from ..context.task_memory import PersistentTaskMemory
from ..paths import assert_dev_path_contained
from ..task_store import TaskState, TaskStore
from .client_project_manager import ClientProjectManager


class COOProjectExecutor:
    """Dependency-aware, evidence-backed local project execution engine."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        self.store_path = assert_dev_path_contained(
            self.ws / "data" / "business" / "coo_tasks.json", self.ws
        )
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.deliverables_root = assert_dev_path_contained(
            self.ws / "data" / "business" / "deliverables", self.ws
        )

    def _load_tasks(self) -> Dict[str, List[Dict[str, Any]]]:
        if not self.store_path.exists():
            return {}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_tasks(self, data: Dict[str, List[Dict[str, Any]]]) -> None:
        self.store_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def convert_milestones_to_tasks(self, project_id: str) -> Dict[str, Any]:
        """Convert confirmed ProjectPlan milestones into dependency-aware tasks (idempotent)."""
        cm = ClientProjectManager(self.ws)
        plan = getattr(cm, "_projects", {}).get(project_id)
        if plan is None:
            raise ValueError(f"Project '{project_id}' not found.")

        all_tasks = self._load_tasks()
        if project_id in all_tasks and all_tasks[project_id]:
            return {"project_id": project_id, "created": 0, "tasks": all_tasks[project_id]}

        ts = TaskStore(storage_dir=str(assert_dev_path_contained(self.ws / "data" / "tasks", self.ws)))
        tasks: List[Dict[str, Any]] = []
        prev_tid: Optional[str] = None
        for idx, ms in enumerate(getattr(plan, "milestones", []), start=1):
            ms_id = str(getattr(ms, "milestone_id", f"M{idx}"))
            tid = f"COO-{project_id}-{ms_id}"
            # Final handover / external sign-off requires founder decision; earlier milestones are local
            is_consequential = "HANDOVER" in ms_id.upper() or idx == len(plan.milestones)
            cap = "founder_signoff" if is_consequential else "local_artifact_generation"
            ts_rec = ts.create_task(
                task_id=tid,
                prompt=f"[{project_id}] {getattr(ms, 'title', ms_id)}: {getattr(ms, 'deliverable', '')}",
            )
            t_dict = {
                "task_id": ts_rec.task_id,
                "project_id": project_id,
                "milestone_id": ms_id,
                "title": sanitize_text(str(getattr(ms, "title", ms_id))),
                "deliverable": sanitize_text(str(getattr(ms, "deliverable", ""))),
                "priority": idx,
                "depends_on": [prev_tid] if prev_tid else [],
                "required_capability": cap,
                "status": "PENDING",
                "evidence_path": None,
                "evidence_sha256": None,
                "blocker": None,
            }
            tasks.append(t_dict)
            prev_tid = tid

        all_tasks[project_id] = tasks
        self._save_tasks(all_tasks)
        return {"project_id": project_id, "created": len(tasks), "tasks": tasks}

    def select_next_eligible_task(self, project_id: str) -> Optional[Dict[str, Any]]:
        """Select highest-priority PENDING task whose dependencies are COMPLETED with evidence."""
        tasks = self._load_tasks().get(project_id, [])
        completed_ids = {
            t["task_id"]
            for t in tasks
            if t.get("status") == "COMPLETED" and t.get("evidence_sha256")
        }
        pending = [t for t in tasks if t.get("status") == "PENDING"]
        pending.sort(key=lambda t: int(t.get("priority", 999)))
        for t in pending:
            deps = t.get("depends_on") or []
            if all(d in completed_ids for d in deps):
                return t
        return None

    def execute_next_task(self, project_id: str) -> Dict[str, Any]:
        """Execute the next eligible local task, or surface founder decision if consequential."""
        all_tasks = self._load_tasks()
        tasks = all_tasks.get(project_id, [])
        if not tasks:
            return {"project_id": project_id, "status": "NO_TASKS"}

        nxt_sel = self.select_next_eligible_task(project_id)
        nxt = next((t for t in tasks if t["task_id"] == nxt_sel["task_id"]), None) if nxt_sel else None
        if nxt is None:
            done_cnt = sum(1 for t in tasks if t.get("status") == "COMPLETED")
            awaiting = [t for t in tasks if t.get("status") == "AWAITING_FOUNDER_DECISION"]
            return {
                "project_id": project_id,
                "status": "AWAITING_FOUNDER_DECISION" if awaiting else ("ALL_COMPLETED" if done_cnt == len(tasks) else "BLOCKED"),
                "completed_count": done_cnt,
                "total_count": len(tasks),
                "awaiting_decisions": [t["task_id"] for t in awaiting],
            }

        if nxt.get("required_capability") != "local_artifact_generation":
            nxt["status"] = "AWAITING_FOUNDER_DECISION"
            nxt["blocker"] = "Requires explicit founder sign-off before consequential handover."
            self._save_tasks(all_tasks)
            return {
                "project_id": project_id,
                "status": "AWAITING_FOUNDER_DECISION",
                "task_id": nxt["task_id"],
                "reason": nxt["blocker"],
            }

        # Execute permitted local deliverable generation
        proj_dir = assert_dev_path_contained(self.deliverables_root / project_id, self.ws)
        proj_dir.mkdir(parents=True, exist_ok=True)
        out_file = assert_dev_path_contained(proj_dir / f"{nxt['milestone_id']}_deliverable.md", proj_dir)
        content = (
            f"# {nxt['title']} ({project_id} / {nxt['milestone_id']})\n\n"
            f"- **Task ID:** `{nxt['task_id']}`\n"
            f"- **Deliverable:** {nxt['deliverable']}\n"
            f"- **Generated At:** `{datetime.now(timezone.utc).isoformat()}`\n"
            f"- **Verification:** Local DEV artifact generated and SHA-256 sealed.\n"
        )
        out_file.write_text(content, encoding="utf-8")

        # Verify evidence on disk before marking COMPLETED
        if not out_file.is_file() or out_file.stat().st_size == 0:
            nxt["status"] = "FAILED"
            nxt["blocker"] = "Deliverable artifact missing or empty after write."
            self._save_tasks(all_tasks)
            return {"project_id": project_id, "status": "FAILED", "task_id": nxt["task_id"]}

        sha = hashlib.sha256(out_file.read_bytes()).hexdigest()
        rel_path = str(out_file.relative_to(self.ws)).replace("\\", "/")
        nxt["status"] = "COMPLETED"
        nxt["evidence_path"] = rel_path
        nxt["evidence_sha256"] = sha
        nxt["completed_at"] = datetime.now(timezone.utc).isoformat()
        self._save_tasks(all_tasks)

        ts = TaskStore(storage_dir=str(assert_dev_path_contained(self.ws / "data" / "tasks", self.ws)))
        ts.update_task_state(nxt["task_id"], TaskState.RUNNING)
        ts.update_task_state(nxt["task_id"], TaskState.COMPLETED)

        PersistentTaskMemory(self.ws).record_operator_outcome(
            nxt["task_id"],
            f"Completed {nxt['milestone_id']} deliverable -> {rel_path} (sha256={sha[:12]})",
            outcome="COMPLETED",
            source="coo_executor",
        )
        return {
            "project_id": project_id,
            "status": "COMPLETED",
            "task_id": nxt["task_id"],
            "milestone_id": nxt["milestone_id"],
            "evidence_path": rel_path,
            "evidence_sha256": sha,
        }

    def get_summary(self) -> Dict[str, Any]:
        """Return read-only COO execution summary and actionable founder decisions."""
        all_tasks = self._load_tasks()
        total = 0
        completed = 0
        awaiting: List[Dict[str, str]] = []
        for pid, tlist in all_tasks.items():
            for t in tlist:
                total += 1
                if t.get("status") == "COMPLETED" and t.get("evidence_sha256"):
                    completed += 1
                elif t.get("status") == "AWAITING_FOUNDER_DECISION":
                    awaiting.append({"project_id": pid, "task_id": t["task_id"], "title": t.get("title", "")})
        return {
            "projects_tracked": len(all_tasks),
            "total_tasks": total,
            "completed_tasks": completed,
            "awaiting_founder_decisions": awaiting,
        }
