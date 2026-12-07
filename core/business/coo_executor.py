"""
Capability-Backed COO Project Execution Engine.

Reuses ClientProjectManager, ProjectPlan, TaskStore, PersistentTaskMemory,
and ScopedBrowserOperator (Playwright) to:
1. Convert confirmed project milestones into actionable, dependency-aware tasks.
2. Revalidate dependency evidence on disk (path + SHA-256) before executing subsequent tasks.
3. Route eligible tasks to real executable capabilities:
   - `site_builder`: generates a functional local HTML/JS dashboard inside `data/site_builds/<project_id>/index.html`.
   - `browser_verify`: verifies the generated site using real Playwright (`ScopedBrowserOperator`).
   - `founder_signoff`: halts at `AWAITING_FOUNDER_DECISION` before external deployment.
4. Persist failures, blockers, and verified acceptance evidence honestly.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..antigravity import sanitize_text
from ..context.task_memory import PersistentTaskMemory
from ..operator.browser_tool import ScopedBrowserOperator
from ..paths import assert_dev_path_contained
from ..task_store import TaskState, TaskStore
from .client_project_manager import ClientProjectManager


class COOProjectExecutor:
    """Dependency-aware, capability-backed local project execution engine."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        self.store_path = assert_dev_path_contained(
            self.ws / "data" / "business" / "coo_tasks.json", self.ws
        )
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.site_builds_root = assert_dev_path_contained(
            self.ws / "data" / "site_builds", self.ws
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

    def _revalidate_dependency(self, dep_task: Dict[str, Any]) -> Optional[str]:
        """Revalidate that a completed dependency's deliverable still exists and matches its SHA-256."""
        if dep_task.get("status") != "COMPLETED":
            return f"Dependency {dep_task.get('task_id')} is not COMPLETED."
        ev_path = dep_task.get("evidence_path")
        ev_sha = dep_task.get("evidence_sha256")
        if not ev_path or not ev_sha:
            return f"Dependency {dep_task.get('task_id')} lacks recorded evidence."
        full_p = assert_dev_path_contained(self.ws / ev_path, self.ws)
        if not full_p.is_file() or full_p.stat().st_size == 0:
            return f"Dependency evidence missing or empty: {ev_path}"
        actual_sha = hashlib.sha256(full_p.read_bytes()).hexdigest()
        if actual_sha != ev_sha:
            return f"Dependency evidence SHA-256 mismatch for {ev_path}."
        return None

    def convert_milestones_to_tasks(
        self,
        project_id: str,
        *,
        capability_overrides: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Convert confirmed ProjectPlan milestones into dependency-aware capability tasks (idempotent)."""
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
        milestones = list(getattr(plan, "milestones", []))
        for idx, ms in enumerate(milestones, start=1):
            ms_id = str(ms["milestone_id"] if isinstance(ms, dict) else getattr(ms, "milestone_id", f"M{idx}"))
            ms_title = str(ms.get("title", ms_id) if isinstance(ms, dict) else getattr(ms, "title", ms_id))
            ms_deliv = str(ms.get("deliverable", "") if isinstance(ms, dict) else getattr(ms, "deliverable", ""))
            tid = f"COO-{project_id}-{ms_id}"
            ms_text = f"{ms_id} {ms_title} {ms_deliv}".lower()
            plan_text = str(getattr(plan, "title", "")).lower()
            if capability_overrides and ms_id in capability_overrides:
                cap = str(capability_overrides[ms_id])
            elif any(k in ms_text for k in ("handover", "sign-off", "signoff", "external", "deploy")) or idx == len(milestones):
                cap = "founder_signoff"
            elif any(k in ms_text for k in ("prototype", "regression", "qa", "verify", "test", "browser")) or idx == 2 and any(k in plan_text for k in ("site", "portal", "dashboard", "qa")):
                cap = "browser_verify"
            elif any(k in f"{ms_text} {plan_text}" for k in ("architecture", "spec", "site", "portal", "dashboard", "build", "blueprint")):
                cap = "site_builder"
            else:
                cap = "unsupported_capability"

            ts_rec = ts.create_task(
                task_id=tid,
                prompt=f"[{project_id}] {ms_title}: {ms_deliv}",
            )
            t_dict = {
                "task_id": ts_rec.task_id,
                "project_id": project_id,
                "milestone_id": ms_id,
                "project_title": sanitize_text(str(getattr(plan, "title", project_id))),
                "title": sanitize_text(ms_title),
                "deliverable": sanitize_text(ms_deliv),
                "priority": idx,
                "depends_on": [prev_tid] if prev_tid else [],
                "required_capability": cap,
                "status": "PENDING",
                "evidence_path": None,
                "evidence_sha256": None,
                "acceptance_evidence": None,
                "blocker": None,
            }
            tasks.append(t_dict)
            prev_tid = tid

        all_tasks[project_id] = tasks
        self._save_tasks(all_tasks)
        return {"project_id": project_id, "created": len(tasks), "tasks": tasks}

    def verify_tasks_match_action_plan(self, project_id: str, action_plan: Dict[str, Any]) -> Optional[str]:
        """Verify queued COO tasks match the authorized structured action plan 1-for-1."""
        steps = action_plan.get("steps") if isinstance(action_plan, dict) else None
        if not isinstance(steps, list) or not steps:
            return "Authorized action plan has no steps."
        tasks = self._load_tasks().get(project_id, [])
        if len(tasks) != len(steps):
            return f"Task count mismatch: queued={len(tasks)} vs authorized={len(steps)}."
        prev_tid: Optional[str] = None
        for idx, (task, step) in enumerate(zip(tasks, steps), start=1):
            expected_deps = [prev_tid] if prev_tid else []
            if (
                task.get("milestone_id") != step.get("milestone_id")
                or task.get("title") != step.get("title")
                or task.get("deliverable") != step.get("deliverable")
                or task.get("required_capability") != step.get("capability")
                or int(task.get("priority") or 0) != idx
                or list(task.get("depends_on") or []) != expected_deps
            ):
                return f"Task mismatch at step {idx} ({task.get('task_id')})."
            prev_tid = task.get("task_id")
        return None

    def select_next_eligible_task(self, project_id: str) -> Optional[Dict[str, Any]]:
        """Select highest-priority PENDING task whose dependencies are COMPLETED."""
        tasks = self._load_tasks().get(project_id, [])
        by_id = {t["task_id"]: t for t in tasks}
        pending = [t for t in tasks if t.get("status") == "PENDING"]
        pending.sort(key=lambda t: int(t.get("priority", 999)))
        for t in pending:
            deps = t.get("depends_on") or []
            if all(by_id.get(d, {}).get("status") == "COMPLETED" for d in deps):
                return t
        return None

    def execute_next_task(self, project_id: str) -> Dict[str, Any]:
        """Execute the next eligible capability-backed task after revalidating dependency evidence."""
        all_tasks = self._load_tasks()
        tasks = all_tasks.get(project_id, [])
        if not tasks:
            return {"project_id": project_id, "status": "NO_TASKS"}

        nxt_sel = self.select_next_eligible_task(project_id)
        nxt = next((t for t in tasks if t["task_id"] == nxt_sel["task_id"]), None) if nxt_sel else None
        if nxt is None:
            done_cnt = sum(1 for t in tasks if t.get("status") == "COMPLETED")
            awaiting = [t for t in tasks if t.get("status") == "AWAITING_FOUNDER_DECISION"]
            blocked = [t for t in tasks if t.get("status") == "BLOCKED"]
            status = "AWAITING_FOUNDER_DECISION" if awaiting else ("BLOCKED" if blocked else ("ALL_COMPLETED" if done_cnt == len(tasks) else "BLOCKED"))
            return {
                "project_id": project_id,
                "status": status,
                "completed_count": done_cnt,
                "total_count": len(tasks),
                "awaiting_decisions": [t["task_id"] for t in awaiting],
            }

        by_id = {t["task_id"]: t for t in tasks}
        cap = str(nxt.get("required_capability") or "")
        for dep_id in nxt.get("depends_on") or []:
            dep_t = by_id.get(dep_id, {})
            err = self._revalidate_dependency(dep_t)
            if err:
                nxt["status"] = "BLOCKED"
                nxt["blocker"] = err
                self._save_tasks(all_tasks)
                return {"project_id": project_id, "status": "BLOCKED", "task_id": nxt["task_id"], "blocker": err}
            # Also revalidate all generated site files if recorded
            dep_hashes = (dep_t.get("acceptance_evidence") or {}).get("file_hashes") or {}
            dep_dir = Path(dep_t.get("evidence_path", "")).parent
            for fname, exp_sha in dep_hashes.items():
                fp = assert_dev_path_contained(self.ws / dep_dir / fname, self.ws)
                if not fp.is_file() or hashlib.sha256(fp.read_bytes()).hexdigest() != exp_sha:
                    err_f = f"Dependency site file tampered or missing: {fname}"
                    nxt["status"] = "BLOCKED"
                    nxt["blocker"] = err_f
                    self._save_tasks(all_tasks)
                    return {"project_id": project_id, "status": "BLOCKED", "task_id": nxt["task_id"], "blocker": err_f}

        cap = nxt.get("required_capability")
        if cap == "founder_signoff":
            nxt["status"] = "AWAITING_FOUNDER_DECISION"
            nxt["blocker"] = "Requires explicit founder sign-off before external deployment."
            self._save_tasks(all_tasks)
            return {"project_id": project_id, "status": "AWAITING_FOUNDER_DECISION", "task_id": nxt["task_id"], "reason": nxt["blocker"]}

        ts = TaskStore(storage_dir=str(assert_dev_path_contained(self.ws / "data" / "tasks", self.ws)))
        ts.update_task_state(nxt["task_id"], TaskState.RUNNING)

        if cap == "site_builder":
            from ..site_builder.generator import SiteCodeGenerator
            from ..site_builder.models import SiteBuildSpec

            site_dir = assert_dev_path_contained(self.site_builds_root / project_id, self.ws)
            site_dir.mkdir(parents=True, exist_ok=True)
            title_safe = sanitize_text(nxt.get("project_title") or project_id)
            spec = SiteBuildSpec(
                site_id=project_id,
                brand_name=title_safe,
                tagline=sanitize_text(nxt.get("deliverable") or "Local Business Portal"),
                industry="technology",
                description=f"{title_safe} — READY_FOR_LOCAL_QA",
            )
            files = SiteCodeGenerator.generate_site(spec)
            file_hashes: Dict[str, str] = {}
            for fname, fcontent in files.items():
                target_f = assert_dev_path_contained(site_dir / fname, site_dir)
                target_f.parent.mkdir(parents=True, exist_ok=True)
                target_f.write_text(fcontent, encoding="utf-8")
                fbytes = target_f.read_bytes()
                if not fbytes:
                    nxt["status"] = "FAILED"
                    nxt["blocker"] = f"Generated site file empty: {fname}"
                    self._save_tasks(all_tasks)
                    ts.update_task_state(nxt["task_id"], TaskState.FAILED, error=nxt["blocker"])
                    return {"project_id": project_id, "status": "FAILED", "task_id": nxt["task_id"], "blocker": nxt["blocker"]}
                file_hashes[fname] = hashlib.sha256(fbytes).hexdigest()
            out_file = assert_dev_path_contained(site_dir / "index.html", site_dir)
            raw_bytes = out_file.read_bytes()
            if b"<html" not in raw_bytes.lower() or b"<title>" not in raw_bytes.lower():
                nxt["status"] = "FAILED"
                nxt["blocker"] = "Generated site failed structural acceptance criteria."
                self._save_tasks(all_tasks)
                ts.update_task_state(nxt["task_id"], TaskState.FAILED, error=nxt["blocker"])
                return {"project_id": project_id, "status": "FAILED", "task_id": nxt["task_id"], "blocker": nxt["blocker"]}
            sha = file_hashes["index.html"]
            rel_path = str(out_file.relative_to(self.ws)).replace("\\", "/")
            acceptance = {"criteria": "site_code_generator_build", "files": sorted(files.keys()), "file_hashes": file_hashes, "bytes": len(raw_bytes)}

        elif cap == "browser_verify":
            dep_id = (nxt.get("depends_on") or [None])[0]
            dep_rel = by_id.get(dep_id, {}).get("evidence_path") if dep_id else None
            if not dep_rel:
                nxt["status"] = "BLOCKED"
                nxt["blocker"] = "No site_builder HTML artifact path found in dependency."
                self._save_tasks(all_tasks)
                ts.update_task_state(nxt["task_id"], TaskState.FAILED, error=nxt["blocker"])
                return {"project_id": project_id, "status": "BLOCKED", "task_id": nxt["task_id"], "blocker": nxt["blocker"]}
            try:
                b_res = ScopedBrowserOperator(self.ws).run_fixture_workflow(
                    dep_rel,
                    actions=[{"action": "read_title"}, {"action": "extract_text", "selector": "body"}],
                )
                body_txt = str(b_res.get("extracted", {}).get("body") or "")
                title_txt = str(b_res.get("title") or b_res.get("page_title") or b_res.get("extracted", {}).get("title") or "")
                if not title_txt or len(body_txt.strip()) < 20:
                    raise RuntimeError("Playwright acceptance check failed: rendered page empty or missing title.")
                rel_path = dep_rel
                sha = hashlib.sha256((self.ws / dep_rel).read_bytes()).hexdigest()
                acceptance = {"criteria": "playwright_live_render", "channel": b_res.get("channel"), "title": title_txt}
            except Exception as exc:
                nxt["status"] = "FAILED"
                nxt["blocker"] = sanitize_text(str(exc))
                self._save_tasks(all_tasks)
                ts.update_task_state(nxt["task_id"], TaskState.FAILED, error=nxt["blocker"])
                return {"project_id": project_id, "status": "FAILED", "task_id": nxt["task_id"], "blocker": nxt["blocker"]}

        else:
            nxt["status"] = "BLOCKED"
            nxt["blocker"] = f"Unsupported capability: {cap}"
            self._save_tasks(all_tasks)
            ts.update_task_state(nxt["task_id"], TaskState.FAILED, error=nxt["blocker"])
            return {"project_id": project_id, "status": "BLOCKED", "task_id": nxt["task_id"], "blocker": nxt["blocker"]}

        nxt["status"] = "COMPLETED"
        nxt["evidence_path"] = rel_path
        nxt["evidence_sha256"] = sha
        nxt["acceptance_evidence"] = acceptance
        nxt["completed_at"] = datetime.now(timezone.utc).isoformat()
        self._save_tasks(all_tasks)
        ts.update_task_state(nxt["task_id"], TaskState.COMPLETED)

        PersistentTaskMemory(self.ws).record_operator_outcome(
            nxt["task_id"],
            f"Completed {nxt['milestone_id']} ({cap}) -> {rel_path}",
            outcome="COMPLETED",
            source="coo_executor",
        )
        return {
            "project_id": project_id,
            "status": "COMPLETED",
            "task_id": nxt["task_id"],
            "milestone_id": nxt["milestone_id"],
            "capability": cap,
            "evidence_path": rel_path,
            "evidence_sha256": sha,
            "acceptance_evidence": acceptance,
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
                if t.get("status") == "COMPLETED" and t.get("acceptance_evidence"):
                    completed += 1
                elif t.get("status") == "AWAITING_FOUNDER_DECISION":
                    awaiting.append({"project_id": pid, "task_id": t["task_id"], "title": t.get("title", "")})
        return {
            "projects_tracked": len(all_tasks),
            "total_tasks": total,
            "completed_tasks": completed,
            "awaiting_founder_decisions": awaiting,
        }
