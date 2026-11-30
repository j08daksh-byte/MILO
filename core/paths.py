"""
Shared path-containment and workspace-relative default resolution for MILO.

Ensures every storage destination, ledger, notification log, worker job/receipt,
proposal queue, memory store, and temporary workspace artifact resolves inside the
active workspace root (e.g. ``E:\\MILO\\dev_workspaces\\dev_M2_6`` in dev) rather than
hardcoding ``E:\\MILO`` production paths.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Optional, Union

PRODUCTION_ROOT: str = os.path.normpath(r"E:\MILO")
ACTIVE_WORKSPACE_ROOT: str = str(Path(__file__).resolve().parent.parent)


def resolve_workspace_root(workspace_root: Optional[Union[str, Path]] = None) -> Path:
    """Resolve the active workspace root directory."""
    if workspace_root is None or not str(workspace_root).strip():
        return Path(ACTIVE_WORKSPACE_ROOT).resolve()
    return Path(workspace_root).expanduser().resolve()


def is_production_root(workspace_root: Optional[Union[str, Path]] = None) -> bool:
    """Return True if the resolved root equals E:\\MILO production."""
    return os.path.normcase(str(resolve_workspace_root(workspace_root))) == os.path.normcase(
        str(Path(PRODUCTION_ROOT).resolve())
    )


def default_storage_manifest(
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, str]:
    """
    Return the canonical map of MILO runtime storage paths inside ``workspace_root``.

    Every path returned here is strictly nested inside the active workspace root.
    """
    root = resolve_workspace_root(workspace_root)
    return {
        "workspace_root": str(root),
        "tasks": str(root / "data" / "tasks"),
        "memory": str(root / "memory"),
        "decisions": str(root / "memory" / "decisions"),
        "logs": str(root / "logs"),
        "proposals": str(root / "data" / "proposals"),
        "worker_jobs": str(root / "data" / "worker_jobs"),
        "worker_receipts": str(root / "data" / "worker_jobs" / "receipts"),
        "worker_tmp": str(root / "data" / "worker_jobs" / "tmp"),
        "notifications": str(root / "data" / "attention" / "notification_inbox.jsonl"),
        "attention_queue": str(root / "data" / "attention" / "attention_queue.json"),
        "milestones": str(root / "data" / "milestones"),
        "usage_ledger": str(root / "data" / "council_usage_ledger.jsonl"),
        "memory_index": str(root / "data" / "memory_index"),
        "context_state": str(root / "data" / "context_state"),
        "runner_control": str(root / "data" / "worker_jobs" / "runner_control.json"),
        "runner_health": str(root / "data" / "worker_jobs" / "runner_health.json"),
        "dev_workspaces_base": str(root / "dev_workspaces"),
    }


def resolve_runtime_context_paths(
    workspace_root: Optional[Union[str, Path]] = None,
    memory_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Path]:
    """
    Resolve ContextStore state/decision runtime directories inside explicit permitted
    non-executable roots (`data/context_state` on clean Git-native checkouts, or legacy
    `memory/` when `memory_dir` is explicitly provided or legacy state already exists).
    """
    root = resolve_workspace_root(workspace_root)
    read_memory_dir = Path(memory_dir).resolve() if memory_dir else (root / "memory")
    has_legacy_state = (read_memory_dir / "state" / "project_state.json").exists() or (
        read_memory_dir / "decisions" / "index.json"
    ).exists()
    if memory_dir is not None or has_legacy_state:
        runtime_base = read_memory_dir
    else:
        runtime_base = root / "data" / "context_state"
    return {
        "read_memory_dir": read_memory_dir,
        "runtime_base": runtime_base,
        "state_dir": runtime_base / "state",
        "decisions_dir": runtime_base / "decisions",
    }


def _realpath_no_strict(target: Union[str, Path]) -> str:
    text = str(target or "")
    if not text.strip():
        raise ValueError("Path must not be empty.")
    if "\x00" in text:
        raise ValueError("Path contains illegal NUL byte.")
    return os.path.realpath(os.path.expanduser(text))


def is_within_directory(target: Union[str, Path], base_dir: Union[str, Path]) -> bool:
    """Return True when ``target`` resolves (including NTFS junctions/symlinks) inside ``base_dir``."""
    try:
        target_norm = os.path.normcase(_realpath_no_strict(target))
        base_norm = os.path.normcase(_realpath_no_strict(base_dir))
        return os.path.commonpath([target_norm, base_norm]) == base_norm
    except ValueError:
        return False


def assert_dev_path_contained(
    target: Union[str, Path],
    workspace_root: Optional[Union[str, Path]] = None,
) -> Path:
    """
    Verify ``target`` resolves strictly within ``workspace_root`` after resolving
    ``..`` traversal, symlinks, and Windows NTFS junctions.
    """
    root = Path(_realpath_no_strict(resolve_workspace_root(workspace_root)))
    candidate_str = str(target or "")
    if not candidate_str.strip():
        raise ValueError("Target path must not be empty.")
    if "\x00" in candidate_str:
        raise ValueError("Target path contains illegal NUL byte.")
    candidate_path = Path(os.path.expanduser(candidate_str))
    if not candidate_path.is_absolute():
        candidate_path = root / candidate_path
    resolved = Path(_realpath_no_strict(candidate_path))
    if not is_within_directory(resolved, root):
        raise ValueError(
            f"Path containment violation: '{resolved}' escapes active workspace '{root}'."
        )
    return resolved


def resolve_dev_temp_dir(workspace_root: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """
    Return a workspace-local temporary directory for worker artifacts when running
    inside a non-production dev workspace that already exists on disk.
    """
    root = resolve_workspace_root(workspace_root)
    if is_production_root(root) or not root.exists():
        return None
    tmp_dir = root / "data" / "worker_jobs" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    return tmp_dir
