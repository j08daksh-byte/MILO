"""
MILO Core Intelligence — Checkpoint & Interruption Recovery Manager.

Provides atomic persistence and state restoration for multi-step DAG executions:
1. Atomically saves plan DAG state and intermediate outputs to disk.
2. Supports instant resumption from interruptions without re-executing already COMPLETED subtasks.
3. Checkpoint storage located at `data/checkpoints/checkpoint_state.json`.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .decomposer import ObjectivePlanDAG

logger = logging.getLogger("milo.intelligence.recovery")


class CheckpointRecoveryManager:
    """Manages atomic checkpoint persistence and state recovery for DAG executions."""

    def __init__(self, workspace_root: Path, checkpoint_path: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.checkpoint_path = checkpoint_path or (
            self.workspace_root / "data" / "checkpoints" / "checkpoint_state.json"
        )
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

    def save_checkpoint(
        self, dag: ObjectivePlanDAG, metadata: Optional[Dict[str, Any]] = None
    ) -> Path:
        """
        Atomically saves the current execution state of the objective DAG.
        Uses a temporary file and atomic replace to prevent corrupt state during crashes.
        """
        payload = {
            "version": "1.0.0",
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "objective_id": dag.objective_id,
            "raw_objective": dag.raw_objective,
            "is_complete": dag.is_complete(),
            "dag": dag.to_dict(),
            "metadata": metadata or {},
        }

        temp_path = self.checkpoint_path.with_suffix(".tmp")
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

        # Atomic replacement
        temp_path.replace(self.checkpoint_path)
        logger.info(f"Saved atomic checkpoint for objective '{dag.objective_id}' to {self.checkpoint_path}")
        return self.checkpoint_path

    def load_checkpoint(self, objective_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Loads the saved checkpoint if present and matches objective_id (if given)."""
        if not self.checkpoint_path.exists():
            return None
        try:
            with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if objective_id and data.get("objective_id") != objective_id:
                return None
            return data
        except Exception as e:
            logger.warning(f"Failed to load checkpoint from {self.checkpoint_path}: {e}")
            return None

    def resume_dag(self, checkpoint_data: Dict[str, Any]) -> ObjectivePlanDAG:
        """
        Reconstructs the ObjectivePlanDAG from checkpoint data.
        Maintains completed subtasks and immediately resolves the next ready actions.
        """
        dag_data = checkpoint_data.get("dag", {})
        dag = ObjectivePlanDAG.from_dict(dag_data)
        dag.update_ready_states()
        logger.info(
            f"Resumed DAG '{dag.objective_id}' from checkpoint: "
            f"{sum(1 for s in dag.subtasks.values() if s.state == 'COMPLETED')}/{len(dag.subtasks)} subtasks already completed."
        )
        return dag

    def clear_checkpoint(self) -> None:
        """Removes the checkpoint file once an objective is cleanly completed."""
        if self.checkpoint_path.exists():
            try:
                self.checkpoint_path.unlink()
                logger.info(f"Cleared checkpoint {self.checkpoint_path}")
            except Exception as e:
                logger.warning(f"Could not delete checkpoint file {self.checkpoint_path}: {e}")
