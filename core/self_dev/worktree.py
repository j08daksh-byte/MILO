"""
MILO Task-Specific Worktree Isolation & File Ownership Lease Engine.

Roadmap P2 (Section 7 & 8):
- One task -> immutable input revision, unique isolated worktree, file ownership lease,
  diff digest, and deterministic tests.
- Mutual exclusion: No concurrent write access to the same file/branch.
- Verification ladder: syntax/ast -> secrets scan -> deterministic tests.
- Anti-promotion guarantee: Changes remain strictly staged; MERGE ONLY after explicit founder approval.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("milo.self_dev.worktree")

# Common patterns that must never appear in staged diffs / worktrees
FORBIDDEN_SECRET_PATTERNS = [
    r"ghp_[a-zA-Z0-9]{36}",
    r"github_pat_[a-zA-Z0-9]{22}_[a-zA-Z0-9]{59}",
    r"bearer\s+[a-zA-Z0-9_\-\.]{24,}",
    r"bootstrap=[a-zA-Z0-9_\-]{20,}",
    r"token=[a-zA-Z0-9_\-]{20,}",
    r"password\s*=\s*['\"][^'\"]{8,}['\"]",
    r"api[_\-]?key\s*=\s*['\"][a-zA-Z0-9_\-]{16,}['\"]",
]


class WorktreeIsolationError(Exception):
    """Raised when an operation breaches worktree boundaries or invariants."""
    pass


class FileOwnershipLeaseError(WorktreeIsolationError):
    """Raised when file ownership lease conflict occurs or unleased file is accessed."""
    pass


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
        import stat
        if stat.S_ISLNK(st.st_mode):
            return True
        file_attrs = getattr(st, "st_file_attributes", 0)
        FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
        return bool(file_attrs & FILE_ATTRIBUTE_REPARSE_POINT)
    except Exception:
        return False


def _normalize_rel_path(path: str) -> str:
    p = path.strip().replace("\\", "/").lstrip("/")
    # Clean traversal references
    parts = []
    for seg in p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise WorktreeIsolationError(f"Path traversal '..' rejected: '{path}'")
        parts.append(seg)
    return "/".join(parts)


class TaskWorktree:
    """
    Dedicated, isolated workspace for a single development task.
    Enforces immutable base revisions, file ownership leases, diff digests,
    and the deterministic verification ladder.
    """

    def __init__(
        self,
        manager: TaskWorktreeManager,
        task_id: str,
        worktree_dir: Path,
        leased_files: List[str],
        base_snapshot_hashes: Dict[str, str],
        goal_id: Optional[str] = None,
        branch_name: Optional[str] = None,
    ):
        self.manager = manager
        self.task_id = task_id
        self.worktree_dir = worktree_dir.resolve()
        self.leased_files = [_normalize_rel_path(f) for f in leased_files]
        self.base_snapshot_hashes = base_snapshot_hashes
        self.goal_id = goal_id
        self.branch_name = branch_name or f"dev/task-{re.sub(r'[^A-Za-z0-9_-]', '-', task_id)}"
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.status = "ACTIVE"
        self.manifest_file = self.worktree_dir / "worktree_manifest.json"

        # Compute immutable tree digest for the input revision
        hasher = hashlib.sha256()
        for rel in sorted(self.base_snapshot_hashes.keys()):
            hasher.update(rel.encode("utf-8"))
            hasher.update(self.base_snapshot_hashes[rel].encode("utf-8"))
        self.base_revision_digest = hasher.hexdigest()

        self._save_manifest()

    def _save_manifest(
        self,
        diff_sha256: Optional[str] = None,
        verification_results: Optional[Dict[str, Any]] = None,
        founder_approved: bool = False,
    ) -> None:
        payload = {
            "task_id": self.task_id,
            "goal_id": self.goal_id,
            "branch_name": self.branch_name,
            "worktree_dir": str(self.worktree_dir),
            "leased_files": self.leased_files,
            "base_revision_digest": self.base_revision_digest,
            "base_snapshot_hashes": self.base_snapshot_hashes,
            "diff_sha256": diff_sha256,
            "verification_results": verification_results,
            "founder_approved": founder_approved,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(self.manifest_file, payload)

    def stage_file(self, rel_path: str, content: str) -> Path:
        """
        Write synthesized file changes inside the worktree.
        Strictly enforces that the file has an active ownership lease.
        """
        clean_rel = _normalize_rel_path(rel_path)
        if clean_rel not in self.leased_files:
            raise FileOwnershipLeaseError(
                f"File '{clean_rel}' is not in leased files {self.leased_files} for task '{self.task_id}'."
            )

        target = (self.worktree_dir / clean_rel).resolve()
        if not target.is_relative_to(self.worktree_dir):
            raise WorktreeIsolationError(f"Target path '{clean_rel}' escapes worktree '{self.worktree_dir}'.")
        if _is_reparse_or_symlink(target):
            raise WorktreeIsolationError(f"Target path '{clean_rel}' is a symlink/junction (rejected).")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        logger.info(f"Worktree '{self.task_id}': Staged '{clean_rel}' ({len(content)} bytes).")
        return target

    def generate_unified_diff(self) -> str:
        """Compute unified diff against the immutable base revision for all leased files."""
        diff_parts: List[str] = []
        for rel in sorted(self.leased_files):
            base_file = (self.worktree_dir / ".base" / rel).resolve()
            wt_file = (self.worktree_dir / rel).resolve()

            base_lines = []
            if base_file.exists():
                base_lines = base_file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

            wt_lines = []
            if wt_file.exists():
                wt_lines = wt_file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

            file_diff = list(
                difflib.unified_diff(
                    base_lines,
                    wt_lines,
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                )
            )
            if file_diff:
                diff_parts.extend(file_diff)

        return "".join(diff_parts)

    def compute_diff_digest(self) -> Tuple[str, str]:
        """Compute unified diff and return (diff_text, diff_sha256)."""
        diff_text = self.generate_unified_diff()
        diff_sha256 = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
        return diff_text, diff_sha256

    def run_verification_ladder(
        self,
        test_command: Optional[List[str]] = None,
        timeout: float = 60.0,
    ) -> Dict[str, Any]:
        """
        Execute deterministic verification ladder inside the worktree:
        1. Syntax check (ast.parse) on all modified Python files.
        2. Anti-secret / credentials scanner on modified content.
        3. Deterministic unit tests (if test_command provided).
        """
        results: Dict[str, Any] = {
            "syntax_passed": True,
            "secrets_clean": True,
            "unit_tests_passed": True,
            "errors": [],
        }

        diff_text, diff_sha256 = self.compute_diff_digest()
        results["diff_sha256"] = diff_sha256

        # Level 1: Python AST syntax validation
        for rel in self.leased_files:
            wt_file = self.worktree_dir / rel
            if wt_file.exists() and rel.endswith(".py"):
                try:
                    code = wt_file.read_text(encoding="utf-8")
                    ast.parse(code, filename=rel)
                except SyntaxError as syn_err:
                    results["syntax_passed"] = False
                    results["errors"].append(f"SyntaxError in '{rel}' line {syn_err.lineno}: {syn_err.msg}")

        # Level 2: Anti-secret scanning on the unified diff
        for pattern in FORBIDDEN_SECRET_PATTERNS:
            if re.search(pattern, diff_text, re.IGNORECASE):
                results["secrets_clean"] = False
                results["errors"].append(f"Secret leakage detected matching pattern '{pattern}' in diff.")

        # Level 3: Deterministic unit test execution
        if test_command and results["syntax_passed"] and results["secrets_clean"]:
            try:
                import subprocess
                cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                proc = subprocess.run(
                    test_command,
                    cwd=str(self.worktree_dir),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    creationflags=cflags,
                )
                if proc.returncode != 0:
                    results["unit_tests_passed"] = False
                    results["errors"].append(
                        f"Unit tests failed (rc={proc.returncode}): {proc.stdout[-500:]}\n{proc.stderr[-500:]}"
                    )
            except Exception as ex:
                results["unit_tests_passed"] = False
                results["errors"].append(f"Test runner error: {str(ex)}")

        results["passed"] = (
            results["syntax_passed"]
            and results["secrets_clean"]
            and results["unit_tests_passed"]
        )
        self._save_manifest(diff_sha256=diff_sha256, verification_results=results, founder_approved=False)
        return results

    def finalize_for_staging(self) -> Dict[str, Any]:
        """
        Finalize worktree changes for staging into the approval gate.
        Guarantees: founder_approved is strictly False; releases file leases.
        """
        diff_text, diff_sha256 = self.compute_diff_digest()
        verif = self.run_verification_ladder()
        if not verif["passed"]:
            raise WorktreeIsolationError(f"Verification ladder failed: {verif['errors']}")

        self.status = "STAGED"
        self._save_manifest(diff_sha256=diff_sha256, verification_results=verif, founder_approved=False)
        self.manager.release_leases(self.task_id)

        return {
            "task_id": self.task_id,
            "goal_id": self.goal_id,
            "branch_name": self.branch_name,
            "worktree_dir": str(self.worktree_dir),
            "leased_files": self.leased_files,
            "diff_text": diff_text,
            "diff_sha256": diff_sha256,
            "base_revision_digest": self.base_revision_digest,
            "verification": verif,
            "founder_approved": False,
        }

    def rollback(self) -> None:
        """Roll back worktree changes and release file ownership leases."""
        self.status = "ROLLED_BACK"
        self._save_manifest(founder_approved=False)
        self.manager.release_leases(self.task_id)
        logger.info(f"Worktree '{self.task_id}' rolled back.")


class TaskWorktreeManager:
    """
    Manages task-specific worktrees, branch namespaces, and durable file ownership leases.
    """

    def __init__(self, workspace_root: Optional[Path | str] = None):
        from ..paths import resolve_workspace_root, is_production_root
        self.ws = resolve_workspace_root(workspace_root)
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing worktree manager on production root '{self.ws}'.")

        self.worktrees_base = self.ws / "data" / "worktrees"
        self.worktrees_base.mkdir(parents=True, exist_ok=True)
        self.leases_file = self.worktrees_base / "leases.json"

    def _load_leases(self) -> Dict[str, str]:
        """Map normalized rel_path -> owning task_id."""
        if not self.leases_file.exists():
            return {}
        try:
            raw = json.loads(self.leases_file.read_text(encoding="utf-8"))
            return raw.get("leases", {}) if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_leases(self, leases: Dict[str, str]) -> None:
        payload = {
            "version": "1.0.0",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "leases": leases,
        }
        _atomic_write_json(self.leases_file, payload)

    def acquire_worktree(
        self,
        task_id: str,
        target_files: List[str],
        goal_id: Optional[str] = None,
    ) -> TaskWorktree:
        """
        Create a task-specific worktree and acquire exclusive ownership leases on target files.
        Raises FileOwnershipLeaseError if any target file is leased by an active concurrent task.
        """
        norm_targets = [_normalize_rel_path(f) for f in target_files]
        if not norm_targets:
            raise WorktreeIsolationError(f"Task '{task_id}' specifies zero target files.")

        # Check lease conflicts
        current_leases = self._load_leases()
        for f in norm_targets:
            owner = current_leases.get(f)
            if owner and owner != task_id:
                raise FileOwnershipLeaseError(
                    f"File '{f}' is already leased by active task '{owner}'. Concurrent access blocked."
                )

        # Allocate worktree directory
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "-", task_id)
        wt_dir = self.worktrees_base / f"wt_{safe_id}"
        if wt_dir.exists():
            shutil.rmtree(wt_dir, ignore_errors=True)
        wt_dir.mkdir(parents=True, exist_ok=True)

        base_dir = wt_dir / ".base"
        base_dir.mkdir(parents=True, exist_ok=True)

        # Snapshot base copies of target files and compute input hashes
        base_hashes: Dict[str, str] = {}
        for rel in norm_targets:
            src_file = (self.ws / rel).resolve()
            if not src_file.is_relative_to(self.ws):
                raise WorktreeIsolationError(f"Target '{rel}' escapes workspace '{self.ws}'.")

            dst_base = base_dir / rel
            dst_wt = wt_dir / rel
            dst_base.parent.mkdir(parents=True, exist_ok=True)
            dst_wt.parent.mkdir(parents=True, exist_ok=True)

            if src_file.exists():
                data = src_file.read_bytes()
                dst_base.write_bytes(data)
                dst_wt.write_bytes(data)
                base_hashes[rel] = hashlib.sha256(data).hexdigest()
            else:
                # Target is a new file to be created
                dst_base.write_text("", encoding="utf-8")
                dst_wt.write_text("", encoding="utf-8")
                base_hashes[rel] = hashlib.sha256(b"").hexdigest()

        # Commit leases
        for f in norm_targets:
            current_leases[f] = task_id
        self._save_leases(current_leases)

        return TaskWorktree(
            manager=self,
            task_id=task_id,
            worktree_dir=wt_dir,
            leased_files=norm_targets,
            base_snapshot_hashes=base_hashes,
            goal_id=goal_id,
        )

    def release_leases(self, task_id: str) -> None:
        """Release all file ownership leases held by a given task."""
        current = self._load_leases()
        updated = {k: v for k, v in current.items() if v != task_id}
        if len(updated) != len(current):
            self._save_leases(updated)
            logger.info(f"Released file ownership leases for task '{task_id}'.")

    def list_active_leases(self) -> Dict[str, str]:
        """Return map of currently leased files -> owning task_id."""
        return self._load_leases()

    def get_worktree(self, task_id: str) -> Optional[TaskWorktree]:
        """Load existing worktree for task_id if active manifest exists."""
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "-", task_id)
        wt_dir = self.worktrees_base / f"wt_{safe_id}"
        manifest_file = wt_dir / "worktree_manifest.json"
        if not manifest_file.exists():
            return None
        try:
            m = json.loads(manifest_file.read_text(encoding="utf-8"))
            return TaskWorktree(
                manager=self,
                task_id=m["task_id"],
                worktree_dir=wt_dir,
                leased_files=m.get("leased_files", []),
                base_snapshot_hashes=m.get("base_snapshot_hashes", {}),
                goal_id=m.get("goal_id"),
                branch_name=m.get("branch_name"),
            )
        except Exception:
            return None

