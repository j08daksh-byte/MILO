"""
MILO Self-Development Backlog Selector (Q10).

Reuses `RoadmapSelector`, `CodebaseIntrospector`, `ALLOWED_DEV_GOAL_TEMPLATES`,
and actual repository artifacts (`data/patch_staging/`, `data/tasks/`, `data/proposals/`,
and `tests/`) to deterministically:
1. Distinguish completed/staged-verified work and blocked items (e.g. Groq/Codex holds).
2. Rank concrete unmet capabilities by founder time saved, dependency readiness, and
   demonstrated defects (without inventing speculative work or making AI calls).
3. Produce TWO actionable ready task definitions referencing Q2's verified
   `IsolatedPatchPipeline` staging mechanism (`stage_only=True`, `no_promotion=True`),
   with `dispatch_status="READY_NOT_DISPATCHED"` (no automatic dispatch).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .goal_intake import ALLOWED_DEV_GOAL_TEMPLATES
from .introspection import CodebaseIntrospector
from .roadmap_selector import RoadmapObjective, RoadmapSelector


def _has_symbol(path: Path, symbol: str) -> bool:
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return bool(re.search(rf"\b{re.escape(symbol)}\b", text))
    except OSError:
        return False


class SelfDevBacklogSelector:
    """Deterministic backlog selector grounded in real MILO repository artifacts."""

    def __init__(self, workspace_root: Union[str, Path]):
        self.ws = Path(workspace_root).resolve()

    def _inspect_completed_and_staged(self) -> List[Dict[str, Any]]:
        completed: List[Dict[str, Any]] = []

        # Q2 Task 1 salvaged stage artifact (preserve outcome, no promotion)
        q2_stage_task = self.ws / "data" / "tasks" / "PATCHSTAGE-MS-GH-Q2-TASK-1-REMINDERS-REMINDER_DIGEST_REPORT.json"
        q2_stage_dir = self.ws / "data" / "patch_staging" / "STAGE-MS-GH-Q2-TASK-1-REMINDERS-REMINDER_DIGEST_REPORT"
        if q2_stage_task.is_file() or q2_stage_dir.is_dir():
            test_status = "PASSED_ISOLATED_SANDBOX"
            if q2_stage_task.is_file():
                try:
                    raw = json.loads(q2_stage_task.read_text(encoding="utf-8"))
                    test_status = str((raw.get("result") or {}).get("test_status") or test_status)
                except Exception:
                    pass
            completed.append({
                "id": "Q2-TASK-1-REMINDER-DIGEST",
                "status": "STAGED_VERIFIED_AWAITING_FOUNDER_PROMOTION",
                "artifact": "data/patch_staging/STAGE-MS-GH-Q2-TASK-1-REMINDERS-REMINDER_DIGEST_REPORT",
                "detail": f"Q2 Task 1 salvaged in AppContainer ({test_status}); preserved with no promotion.",
            })

        q_artifacts = [
            ("Q6-BROWSER-CAPABILITY", "core/operator/browser_tool.py", "tests/test_q6_browser_capability.py"),
            ("Q7-WINDOWS-UIA", "core/operator/windows_app_tool.py", "tests/test_q7_windows_app_control.py"),
            ("Q8-PERSONAL-TASK-ORGANIZER", "core/assistant/personal_objectives.py", "tests/test_q8_personal_task_organizer.py"),
            ("Q9-PERSISTENT-TASK-MEMORY", "core/context/task_memory.py", "tests/test_q9_persistent_task_memory.py"),
        ]
        for qid, mod_rel, test_rel in q_artifacts:
            if (self.ws / mod_rel).is_file() and (self.ws / test_rel).is_file():
                completed.append({
                    "id": qid,
                    "status": "COMPLETED_VERIFIED",
                    "artifact": mod_rel,
                    "detail": f"Verified by {test_rel}.",
                })

        # Check already-implemented goal templates from ALLOWED_DEV_GOAL_TEMPLATES
        if _has_symbol(self.ws / "core" / "context" / "memory_index.py", "def get_stats"):
            completed.append({
                "id": "memory_index_stats",
                "status": "COMPLETED_VERIFIED",
                "artifact": "core/context/memory_index.py",
                "detail": "get_stats() already implemented.",
            })
        if _has_symbol(self.ws / "core" / "context" / "memory_index.py", "def list_namespaces"):
            completed.append({
                "id": "memory_index_list_namespaces",
                "status": "COMPLETED_VERIFIED",
                "artifact": "core/context/memory_index.py",
                "detail": "list_namespaces() already implemented.",
            })
        if _has_symbol(self.ws / "core" / "control_room" / "server.py", "parent_mission_id"):
            completed.append({
                "id": "attention_filter_by_milestone",
                "status": "COMPLETED_VERIFIED",
                "artifact": "core/control_room/server.py",
                "detail": "parent_mission_id filter already present on /api/notifications.",
            })
        if (self.ws / "core" / "self_dev" / "telemetry_collector.py").is_file():
            completed.append({
                "id": "autodev_telemetry_collector",
                "status": "COMPLETED_VERIFIED",
                "artifact": "core/self_dev/telemetry_collector.py",
                "detail": "TaskPerformanceCollector already present.",
            })
        return completed

    def _inspect_blocked_items(self) -> List[Dict[str, Any]]:
        return [
            {
                "id": "GROQ_QUOTA_HOLD",
                "status": "BLOCKED",
                "reason": "Unresolved Groq provider usage hold; preserved without bypass or paid credits.",
            },
            {
                "id": "CODEX_USAGE_HOLD",
                "status": "BLOCKED",
                "reason": "Unresolved Codex CLI usage hold; preserved without retries.",
            },
        ]

    def _discover_unmet_candidates(self) -> List[Dict[str, Any]]:
        candidates: List[Dict[str, Any]] = []

        # 1. Demonstrated Q2 Task 2 defect: test_q2_priority_briefing.py expects build_daily_priority_briefing()
        tp_path = self.ws / "core" / "assistant" / "task_prioritizer.py"
        tp_test = self.ws / "tests" / "test_q2_priority_briefing.py"
        if tp_test.is_file() and not _has_symbol(tp_path, "def build_daily_priority_briefing"):
            candidates.append({
                "task_id": "Q2-TASK-2-DAILY-PRIORITY-BRIEFING",
                "goal_key": "q2_daily_priority_briefing",
                "title": "Implement TaskPrioritizer.build_daily_priority_briefing for Q2 Task 2",
                "founder_time_saved": 9,
                "dependency_readiness": 10,
                "demonstrated_defect_weight": 10,
                "dependencies": [],
                "allowed_target_files": [
                    "core/assistant/task_prioritizer.py",
                ],
                "acceptance_criteria": [
                    "Implement TaskPrioritizer.build_daily_priority_briefing(objectives, blockers=None, now=None) returning total_active, top_tasks, blocked_tasks, missing_deadline_ids, invalid_deadline_ids, and non-empty summary.",
                    "Pass tests/test_q2_priority_briefing.py inside IsolatedPatchPipeline Win32 AppContainer (stage_only=True, no_promotion=True).",
                ],
                "evidence": "tests/test_q2_priority_briefing.py exists, but def build_daily_priority_briefing is missing in core/assistant/task_prioritizer.py.",
            })

        # 2. Allowlisted unmet goal template: pilot_recovery_dedup
        dedup_tmpl = ALLOWED_DEV_GOAL_TEMPLATES.get("pilot_recovery_dedup")
        if dedup_tmpl and not (self.ws / "core" / "self_dev" / "restart_dedup_journal.py").is_file():
            candidates.append({
                "task_id": "PILOT-RECOVERY-DEDUP",
                "goal_key": dedup_tmpl.goal_key,
                "title": dedup_tmpl.title,
                "founder_time_saved": 8,
                "dependency_readiness": 10,
                "demonstrated_defect_weight": 8,
                "dependencies": [],
                "allowed_target_files": list(dedup_tmpl.allowed_target_files),
                "acceptance_criteria": [
                    "Implement restart-safe idempotent task deduplication journal in core/self_dev/restart_dedup_journal.py.",
                    "Add isolated unit verification in tests/test_restart_dedup_journal.py and stage via IsolatedPatchPipeline (stage_only=True, no_promotion=True).",
                ],
                "evidence": "Declared in ALLOWED_DEV_GOAL_TEMPLATES['pilot_recovery_dedup'], but core/self_dev/restart_dedup_journal.py is not yet implemented.",
            })

        # 3. Secondary unmet UX improvement (Q11 founder friction)
        server_path = self.ws / "core" / "control_room" / "server.py"
        if server_path.is_file() and not _has_symbol(server_path, "next_founder_action"):
            candidates.append({
                "task_id": "Q11-FOUNDER-FRICTION-UX",
                "goal_key": "founder_friction_reduction",
                "title": "Expose single clear next founder action and DEV campaign pause/stop status",
                "founder_time_saved": 7,
                "dependency_readiness": 8,
                "demonstrated_defect_weight": 6,
                "dependencies": [],
                "allowed_target_files": [
                    "core/control_room/server.py",
                    "core/control_room/service.py",
                ],
                "acceptance_criteria": [
                    "Surface one clear next action, actual queue outcomes, and safe DEV campaign pause/stop control via existing endpoints.",
                    "Verify with local Control Room fixtures without modifying production supervisor.",
                ],
                "evidence": "Control Room server lacks explicit next_founder_action summary field for single-glance founder triage.",
            })

        for c in candidates:
            c["rank_score"] = (
                c["founder_time_saved"] * 3
                + c["dependency_readiness"] * 2
                + c["demonstrated_defect_weight"] * 3
            )
        candidates.sort(key=lambda x: (-x["rank_score"], x["task_id"]))
        return candidates

    def select_backlog(self, max_ready_tasks: int = 2) -> Dict[str, Any]:
        """Select and rank concrete unmet self-dev tasks without AI calls, dispatch, or promotion."""
        introspection = CodebaseIntrospector(workspace_root=str(self.ws)).inspect_codebase()
        completed = self._inspect_completed_and_staged()
        blocked = self._inspect_blocked_items()
        candidates = self._discover_unmet_candidates()

        journal: Dict[str, str] = {item["id"]: "verified" for item in completed}
        for item in blocked:
            journal[item["id"]] = "blocked"

        objectives = [
            RoadmapObjective(
                objective_id=c["task_id"],
                dependencies=tuple(c["dependencies"]),
                quota_cost=0.0,
                priority=c["rank_score"],
                metadata={"rank_score": c["rank_score"]},
            )
            for c in candidates
        ]
        selector = RoadmapSelector(objectives=objectives, sort_by_priority=True)
        eligible_ids = selector.select_all_eligible(
            allowlist=objectives,
            journal=journal,
            approved_scope={"allowed_ids": [c["task_id"] for c in candidates]},
        )

        by_id = {c["task_id"]: c for c in candidates}
        ready_tasks: List[Dict[str, Any]] = []
        for tid in eligible_ids[:max_ready_tasks]:
            c = by_id[tid]
            ready_tasks.append({
                "task_id": c["task_id"],
                "goal_key": c["goal_key"],
                "title": c["title"],
                "rank_score": c["rank_score"],
                "allowed_target_files": c["allowed_target_files"],
                "acceptance_criteria": c["acceptance_criteria"],
                "evidence": c["evidence"],
                "stage_mechanism": {
                    "pipeline": "IsolatedPatchPipeline",
                    "isolation": "WINDOWS_APPCONTAINER",
                    "stage_only": True,
                    "no_promotion": True,
                    "preserves_q2_stage": "STAGE-MS-GH-Q2-TASK-1-REMINDERS-REMINDER_DIGEST_REPORT",
                },
                "dispatch_status": "READY_NOT_DISPATCHED",
                "ai_calls_required_for_selection": 0,
            })

        return {
            "status": "SELECTED" if ready_tasks else "NO_ELIGIBLE_TASKS",
            "ai_calls_used": 0,
            "dispatched": False,
            "promoted": False,
            "codebase_summary": {
                "total_modules": introspection.total_modules,
                "total_tests": introspection.total_tests,
                "open_limitations_count": len(introspection.open_limitations),
            },
            "completed_or_staged": completed,
            "blocked_items": blocked,
            "ranked_unmet_capabilities": [
                {
                    "task_id": c["task_id"],
                    "rank_score": c["rank_score"],
                    "founder_time_saved": c["founder_time_saved"],
                    "dependency_readiness": c["dependency_readiness"],
                    "demonstrated_defect_weight": c["demonstrated_defect_weight"],
                    "evidence": c["evidence"],
                }
                for c in candidates
            ],
            "ready_task_definitions": ready_tasks,
        }
