"""
MILO Core Self-Development — Isolated Workspace & Branch Manager.
"""

from __future__ import annotations

import difflib
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import ACTIVE_WORKSPACE_ROOT, default_storage_manifest
from .worktree import (
    FileOwnershipLeaseError,
    TaskWorktree,
    TaskWorktreeManager,
    WorktreeIsolationError,
)

logger = logging.getLogger("milo.self_dev.workspace")


class WorkspaceIsolationError(Exception):
    """Raised when an operation breaches workspace boundaries."""
    pass


class WorkspaceManager:
    """
    Manages isolated development workspaces for self-improvement and refactoring.
    
    CRITICAL SECURITY NOTICE (DECISION 2):
    Worktree and subdirectory isolation provides code change and file versioning
    isolation only. It does NOT constitute an OS-level security sandbox.
    Subprocesses executed within a worktree still run with host user privileges
    unless specifically confined by an OS sandbox (e.g. Windows Sandbox / container).
    """

    DEFAULT_BASE_DIR = default_storage_manifest()["dev_workspaces_base"]

    def __init__(
        self,
        workspace_root: str = ACTIVE_WORKSPACE_ROOT,
        dev_base_dir: Optional[str] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.dev_base_dir = Path(dev_base_dir or (self.workspace_root / "dev_workspaces")).resolve()
        self.dev_base_dir.mkdir(parents=True, exist_ok=True)

    def create_isolated_workspace(self, proposal_id: str) -> Path:
        """Create a dedicated, isolated workspace directory for a self-dev proposal."""
        safe_id = "".join(c for c in proposal_id if c.isalnum() or c in ("-", "_"))
        ws_path = (self.dev_base_dir / f"dev_{safe_id}").resolve()

        if not ws_path.is_relative_to(self.dev_base_dir):
            raise WorkspaceIsolationError(f"Workspace path '{ws_path}' escapes dev base directory.")

        if ws_path.exists():
            shutil.rmtree(ws_path, ignore_errors=True)

        ws_path.mkdir(parents=True, exist_ok=True)
        logger.info(f"Created isolated development workspace at '{ws_path}'")
        return ws_path

    def stage_file(self, ws_path: Path, relative_path: str, content: str) -> Path:
        """Write synthesized code to an isolated file path inside the workspace."""
        target = (ws_path / relative_path).resolve()
        if not target.is_relative_to(ws_path):
            raise WorkspaceIsolationError(f"Target path '{relative_path}' resolves outside workspace '{ws_path}'")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def generate_diff(self, ws_path: Path, relative_path: str) -> str:
        """Compute unified diff between production file and workspace version."""
        prod_file = (self.workspace_root / relative_path).resolve()
        ws_file = (ws_path / relative_path).resolve()

        prod_lines = []
        if prod_file.exists():
            prod_lines = prod_file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

        ws_lines = []
        if ws_file.exists():
            ws_lines = ws_file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

        diff = difflib.unified_diff(
            prod_lines,
            ws_lines,
            fromfile=f"a/{relative_path}",
            tofile=f"b/{relative_path}",
        )
        return "".join(diff)

    def rollback_workspace(self, ws_path: Path) -> None:
        """Safely destroy an isolated development workspace without touching production."""
        if ws_path.exists() and ws_path.is_relative_to(self.dev_base_dir):
            shutil.rmtree(ws_path, ignore_errors=True)
            logger.info(f"Rolled back and cleaned workspace at '{ws_path}'")
        else:
            logger.warning(f"Refusing to delete path '{ws_path}': outside dev base directory.")

