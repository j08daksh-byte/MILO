"""
MILO Core — Central Task Coordinator & Execution Engine.

Loads persistent memory (SOUL.md, USER.md), enforces CFO governance safety invariants,
manages task lifecycle through TaskStore, and coordinates execution via AntigravityAdapter.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .antigravity import AntigravityAdapter, AntigravityResult, sanitize_text
from .context import ContextConflictError, ContextStore, SessionReconstruction
from .task_store import (
    DuplicateTaskError,
    InvalidStateTransitionError,
    TaskNotFoundError,
    TaskRecord,
    TaskState,
    TaskStore,
)

logger = logging.getLogger("milo.coordinator")


def escape_framing_tags(text: str) -> str:
    """
    Neutralize delimiter breakout attempts within untrusted prompt content.

    NOTE ON PROMPT ISOLATION:
    Delimiter escaping is an input structural framing convention to prevent
    envelope spoofing (e.g. closing </user_task> and injecting fake <milo_context>).
    It is NOT an absolute mathematical guarantee against semantic LLM prompt injection,
    social engineering, or jailbreak attempts. Antigravity CLI's independent permission
    boundaries and execution isolation serve as the primary security layer.
    """
    if not text:
        return ""
    tag_pattern = re.compile(r"<\s*(/)?\s*(user_task|milo_context|system_instruction)\b([^>]*)>", re.IGNORECASE)
    return tag_pattern.sub(lambda m: f"&lt;{m.group(1) or ''}{m.group(2)}{m.group(3)}&gt;", text)


class SecurityViolationError(Exception):
    """Raised when an operation violates MILO's safety invariants."""
    pass


class MiloCoordinator:
    """
    Central Coordinator for MILO. Orchestrates task lifecycle, memory loading,
    safety validation, and execution through Antigravity CLI.
    """

    DEFAULT_WORKSPACE = r"E:\MILO"

    def __init__(
        self,
        workspace_root: str = DEFAULT_WORKSPACE,
        config_path: Optional[str] = None,
        memory_dir: Optional[str] = None,
        task_store_dir: Optional[str] = None,
        adapter: Optional[AntigravityAdapter] = None,
        task_store: Optional[TaskStore] = None,
        context_store: Optional[ContextStore] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.config_path = Path(config_path or (self.workspace_root / "config" / "milo_policy.json"))
        self.memory_dir = Path(memory_dir or (self.workspace_root / "memory"))
        self.policy = self._load_policy()

        # Initialize Task Store
        store_path = task_store_dir or self.policy.get("storage", {}).get(
            "task_store_dir", str(self.workspace_root / "data" / "tasks")
        )
        self.task_store = task_store or TaskStore(storage_dir=store_path)

        # Initialize Context Continuity Engine
        self.context_store = context_store or ContextStore(
            workspace_root=str(self.workspace_root),
            memory_dir=str(self.memory_dir),
            task_store=self.task_store,
        )

        # Initialize Antigravity Adapter
        cli_path = self.policy.get("execution", {}).get("antigravity_cli_path")
        default_timeout = float(self.policy.get("execution", {}).get("default_timeout_seconds", 120.0))
        self.adapter = adapter or AntigravityAdapter(
            cli_path=cli_path,
            default_workspace=str(self.workspace_root),
            default_timeout_seconds=default_timeout,
        )

        # Compile forbidden command regex patterns
        default_forbidden = [
            r"\bgit\s+reset\b.*?(?:^|\s)(--hard(=[^\s]+)?|--merge|--keep)\b",
            r"\bgit\s+clean\b",
            r"\bgit\s+restore\b",
            r"\bgit\s+(checkout|switch)\b.*?(?:^|\s)(-f|--force)\b",
            r"\bgit\s+branch\b.*?(?:^|\s)(-D|--delete\s+--force)\b",
            r"\brm\s+-[a-zA-Z]*r",
            r"\b(rmdir|rd)\s+.*?/s\b",
            r"\bdel\s+.*?/s\b",
            r"\bformat\s+[a-zA-Z]:",
            r"\bdiskpart\b",
            r"\bshutdown\b",
            r"\brestart-computer\b",
            r"\bRemove-Item\b.*?(?:^|\s)-Recurse\b",
        ]
        forbidden_list = self.policy.get("safety", {}).get("forbidden_command_patterns", default_forbidden)
        self.forbidden_patterns = [re.compile(p, re.IGNORECASE) for p in forbidden_list]

        # Automatic crash/restart recovery on startup
        interrupted = self.task_store.recover_interrupted_tasks()
        if interrupted:
            logger.warning(f"Recovered {len(interrupted)} interrupted task(s) to FAILED state.")

    def _load_policy(self) -> Dict[str, Any]:
        """Load milo_policy.json if available."""
        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as ex:
                logger.error(f"Error reading policy from '{self.config_path}': {ex}")
        return {}

    def load_memory(self) -> Dict[str, str]:
        """
        Load SOUL.md and USER.md from memory directory.
        Never invents personal details.
        """
        soul_path = self.memory_dir / "SOUL.md"
        user_path = self.memory_dir / "USER.md"

        soul_content = ""
        user_content = ""

        if soul_path.exists():
            soul_content = soul_path.read_text(encoding="utf-8").strip()
        else:
            logger.warning(f"SOUL.md not found in '{self.memory_dir}'.")

        if user_path.exists():
            user_content = user_path.read_text(encoding="utf-8").strip()
        else:
            logger.warning(f"USER.md not found in '{self.memory_dir}'.")

        return {
            "soul": soul_content,
            "user": user_content,
        }

    def validate_safety(
        self,
        prompt: str,
        target_paths: Optional[List[str]] = None,
    ) -> None:
        """
        Validate safety invariants:
        1. Forbids destructive commands (git reset, git clean, git restore, git checkout -f, rm -rf, etc.).
        2. Restricts target paths strictly to workspace_root.
        3. Scans prompt for external path references when target_paths is omitted, blocking unauthorized access.
        """
        # 1. Check for forbidden destructive commands
        for pattern in self.forbidden_patterns:
            if pattern.search(prompt):
                raise SecurityViolationError(
                    f"Prompt contains forbidden destructive command matching pattern '{pattern.pattern}'."
                )

        # 2. Check explicitly provided target_paths
        if target_paths:
            for p_str in target_paths:
                p = Path(p_str)
                resolved = (self.workspace_root / p).resolve() if not p.is_absolute() else p.resolve()
                if not resolved.is_relative_to(self.workspace_root):
                    raise SecurityViolationError(
                        f"Target path '{p_str}' resolves outside allowed workspace perimeter '{self.workspace_root}'."
                    )

        # 3. Path inspection within prompt: detect external paths (absolute, traversal, or UNC)
        if re.search(r"\\\\[a-zA-Z0-9_\-\.]+\\", prompt):
            raise SecurityViolationError("Prompt contains forbidden UNC network path reference.")

        # Detect Windows drive paths: C:\..., D:\..., etc.
        for m in re.finditer(r"\b([a-zA-Z]:[\\/][^\s\"'<>]+)", prompt):
            raw_path = m.group(1).rstrip(".,;")
            try:
                resolved = Path(raw_path).resolve()
                if not resolved.is_relative_to(self.workspace_root):
                    raise SecurityViolationError(
                        f"Prompt references external path '{raw_path}' outside workspace perimeter '{self.workspace_root}'."
                    )
            except (ValueError, OSError) as ex:
                if isinstance(ex, SecurityViolationError):
                    raise

        # Detect root-relative paths without drive letter (e.g. \Windows\... or /etc/...)
        for m in re.finditer(r"(?:^|[\s\"'])((?:[\\/][a-zA-Z0-9_\-\.]+)+)", prompt):
            raw_root_path = m.group(1).rstrip(".,;")
            if len(raw_root_path) > 2 and not raw_root_path.startswith("//") and not raw_root_path.startswith(r"\\"):
                try:
                    resolved = Path(raw_root_path).resolve()
                    if not resolved.is_relative_to(self.workspace_root):
                        raise SecurityViolationError(
                            f"Prompt contains root-relative path '{raw_root_path}' resolving outside workspace perimeter '{self.workspace_root}'."
                        )
                except (ValueError, OSError) as ex:
                    if isinstance(ex, SecurityViolationError):
                        raise

        # Detect sensitive environment variable path expansions (%VAR%, $env:VAR, $VAR)
        sensitive_env_keys = {"USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "WINDIR", "HOME", "HOMEPATH", "HOMEDRIVE"}
        for m in re.finditer(r"(%[a-zA-Z0-9_]+%|\$env:[a-zA-Z0-9_]+|\$[a-zA-Z0-9_]+)", prompt):
            var_token = m.group(1)
            key_name = re.sub(r"[%$]|env:", "", var_token).upper()
            if key_name in sensitive_env_keys:
                raise SecurityViolationError(
                    f"Prompt contains forbidden environment variable path reference '{var_token}'."
                )

        # Detect relative path traversal references (e.g. ..\.. or ../..)
        for m in re.finditer(r"(?:^|[\s\"'])((\.\.[\\/])+[^\s\"']*)", prompt):
            raw_rel = m.group(1).rstrip(".,;")
            try:
                resolved = (self.workspace_root / raw_rel).resolve()
                if not resolved.is_relative_to(self.workspace_root):
                    raise SecurityViolationError(
                        f"Prompt contains traversal path '{raw_rel}' resolving outside workspace perimeter '{self.workspace_root}'."
                    )
            except (ValueError, OSError) as ex:
                if isinstance(ex, SecurityViolationError):
                    raise

        # 4. Context Conflict & Invariant Detection Check
        try:
            self.context_store.conflict_detector.validate_action(
                description=prompt,
                target_paths=target_paths,
                founder_approved=False,
            )
        except ContextConflictError as cc_err:
            raise SecurityViolationError(str(cc_err)) from cc_err

    def reconstruct_session(self) -> SessionReconstruction:
        """
        Reconstruct working executive state across restarts in <50ms.
        Recovers master vision, founder facts, decisions, unfinished tasks, and next actions.
        """
        return self.context_store.reconstruct_session()

    def build_task_prompt(
        self,
        user_prompt: str,
        include_memory: bool = True,
    ) -> str:
        """
        Construct execution prompt framed with SOUL and USER memory contexts.
        Framing tags are neutralized to prevent delimiter breakout attacks.
        """
        if not include_memory:
            return escape_framing_tags(user_prompt)

        memory = self.load_memory()
        soul = memory.get("soul", "")
        user = memory.get("user", "")

        parts = []
        if soul or user:
            parts.append("<milo_context>")
            if soul:
                parts.append("## SOUL (Operating Principles & Identity)")
                parts.append(soul)
            if user:
                parts.append("## USER (Verified Facts)")
                parts.append(user)
            parts.append("</milo_context>\n")

        parts.append("<user_task>")
        parts.append(escape_framing_tags(user_prompt))
        parts.append("</user_task>")

        return "\n".join(parts)

    def execute_task(
        self,
        task_id: str,
        prompt: str,
        conversation_id: Optional[str] = None,
        timeout: Optional[float] = None,
        target_paths: Optional[List[str]] = None,
        include_memory: bool = True,
    ) -> TaskRecord:
        """
        Full lifecycle task execution:
        - Safety validation
        - PENDING -> RUNNING -> COMPLETED / FAILED
        - Output persistence and error handling
        """
        # 1. Enforce safety
        self.validate_safety(prompt, target_paths=target_paths)

        # 2. Create task record (Rejects duplicates)
        record = self.task_store.create_task(
            task_id=task_id,
            prompt=prompt,
            conversation_id=conversation_id,
            metadata={"target_paths": target_paths or []},
        )

        # 3. Transition to RUNNING
        self.task_store.update_task_state(task_id, TaskState.RUNNING)

        # 4. Format prompt with memory
        framed_prompt = self.build_task_prompt(prompt, include_memory=include_memory)

        # 5. Execute via Antigravity Adapter
        result: AntigravityResult = self.adapter.execute_prompt(
            prompt=framed_prompt,
            conversation_id=conversation_id,
            workspace=str(self.workspace_root),
            timeout=timeout,
        )

        # 6. Process result & transition state
        if result.status == "SUCCESS":
            updated_record = self.task_store.update_task_state(
                task_id=task_id,
                state=TaskState.COMPLETED,
                result=result.to_dict(),
                duration_seconds=result.duration_seconds,
                conversation_id=result.conversation_id,
            )
            logger.info(f"Task '{task_id}' COMPLETED successfully in {result.duration_seconds}s.")
            return updated_record
        else:
            updated_record = self.task_store.update_task_state(
                task_id=task_id,
                state=TaskState.FAILED,
                error=result.error or "Unknown failure",
                result=result.to_dict(),
                duration_seconds=result.duration_seconds,
                conversation_id=result.conversation_id,
            )
            logger.warning(f"Task '{task_id}' FAILED: {result.error}")
            return updated_record

