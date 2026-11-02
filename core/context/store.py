"""
MILO Core Context Engine — Context Store & Session Reconstruction.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..antigravity import sanitize_text
from ..task_store import TaskState, TaskStore
from .conflict import ConflictDetector
from .decisions import DecisionLogger
from .models import DecisionRecord, ProjectState, SessionReconstruction

logger = logging.getLogger("milo.context.store")


class ContextStore:
    """Manages persistent context, memory tiers, and cold-start session reconstruction."""

    DEFAULT_WORKSPACE = r"E:\MILO"

    def __init__(
        self,
        workspace_root: str = DEFAULT_WORKSPACE,
        memory_dir: Optional[str] = None,
        task_store: Optional[TaskStore] = None,
        decision_logger: Optional[DecisionLogger] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.memory_dir = Path(memory_dir or (self.workspace_root / "memory"))
        self.state_dir = self.memory_dir / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.state_dir / "project_state.json"

        # Initialize collaborator stores
        self.task_store = task_store or TaskStore(storage_dir=str(self.workspace_root / "data" / "tasks"))
        self.decision_logger = decision_logger or DecisionLogger(
            decisions_dir=str(self.memory_dir / "decisions")
        )
        self.conflict_detector = ConflictDetector(workspace_root=str(self.workspace_root))

        # Ensure project state file exists
        self._ensure_project_state()

    def _ensure_project_state(self) -> None:
        if not self.state_file.exists():
            initial_state = ProjectState(
                version="1.0.0",
                last_updated=datetime.now(timezone.utc).isoformat(),
                founder="Daksh",
                active_milestone="1.9",
                milestone_status="ACTIVE",
                workspace_root=str(self.workspace_root),
                test_metrics={"total": 34, "passing": 34, "failing": 0},
                open_limitations=[
                    "AUDIT-01: agy.exe print mode does not self-enforce workspace boundaries",
                ],
                active_priorities=[
                    "Milestone 1.9 Context Continuity Engine Implementation",
                    "Bounded Output Streaming (AUDIT-02 remediation)",
                    "Expanded Path Heuristics (AUDIT-03 remediation)",
                ],
            )
            self.save_project_state(initial_state)

    def _atomic_write(self, path: Path, data: Dict[str, Any]) -> None:
        temp_fd, temp_path = tempfile.mkstemp(dir=self.state_dir, prefix="ctx_tmp_")
        try:
            with open(temp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(temp_path, path)
        except Exception:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise

    def get_project_state(self) -> ProjectState:
        """Read current project state from disk."""
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return ProjectState.from_dict(data)
        except Exception as ex:
            logger.error(f"Error reading project state: {ex}")
            return ProjectState.from_dict({})

    def save_project_state(self, state: ProjectState) -> None:
        """Atomically persist updated project state to disk."""
        state.last_updated = datetime.now(timezone.utc).isoformat()
        self._atomic_write(self.state_file, state.to_dict())

    def update_milestone(self, milestone: str, status: str, next_priorities: Optional[List[str]] = None) -> ProjectState:
        """Update active milestone and priorities."""
        state = self.get_project_state()
        state.active_milestone = milestone
        state.milestone_status = status
        if next_priorities is not None:
            state.active_priorities = next_priorities
        self.save_project_state(state)
        return state

    def get_master_vision_summary(self) -> str:
        """Load SOUL.md / Vision summary."""
        soul_path = self.memory_dir / "SOUL.md"
        if soul_path.exists():
            return soul_path.read_text(encoding="utf-8").strip()
        return "MILO: Autonomous AI CEO, executive operating system, and personal AI companion for Daksh."

    def reconstruct_session(self) -> SessionReconstruction:
        """
        Reconstruct complete working executive context in <50ms.
        Recovers master vision, founder facts, active decisions, unfinished tasks, and next steps.
        """
        t0 = time.perf_counter()
        state = self.get_project_state()

        # 1. Load founder identity and invariants
        founder_name = state.founder
        verified_invariants = [
            "Free-First Principle ($0 initial baseline; all paid spend requires founder approval)",
            "Anti-Reset Guarantee (NEVER execute git reset --hard, git clean, or automatic git stash)",
            "Empirical Verification Mandate (100% automated passing tests required)",
            "Workspace Confinement (Dynamically scoped to active workspace)",
            "Zero Plaintext Secrets (Scrub all API tokens, keys, and private blocks)",
        ]

        # 2. Load master vision
        vision_summary = self.get_master_vision_summary()

        # 3. Load recent decisions
        all_decisions = self.decision_logger.list_decisions()
        recent_decisions = all_decisions[-10:] if len(all_decisions) > 10 else all_decisions

        # 4. Load unfinished tasks from TaskStore (PENDING or RUNNING)
        all_tasks = self.task_store.list_tasks()
        unfinished = [
            t.to_dict() for t in all_tasks if t.state in (TaskState.PENDING, TaskState.RUNNING)
        ]

        reconstruction = SessionReconstruction(
            founder_name=founder_name,
            workspace_root=str(self.workspace_root),
            active_milestone=state.active_milestone,
            milestone_status=state.milestone_status,
            master_vision_summary=vision_summary,
            verified_invariants=verified_invariants,
            recent_decisions=recent_decisions,
            unfinished_tasks=unfinished,
            open_limitations=state.open_limitations,
            next_actions=state.active_priorities,
            reconstructed_at=datetime.now(timezone.utc).isoformat(),
        )

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        logger.info(f"Reconstructed working session context in {elapsed_ms}ms")
        return reconstruction

