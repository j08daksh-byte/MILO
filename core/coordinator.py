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
from .paths import ACTIVE_WORKSPACE_ROOT
from .self_dev.gate import FounderApprovalGate, GateApprovalError, SecurityViolationError
from .self_dev.worker_registry import (
    RecoveryClassification,
    WorkerJobRecord,
    WorkerJobRegistry,
    WorkerJobState,
    capture_process_identity,
    wait_for_process_exit,
)
from .task_store import (
    DuplicateTaskError,
    InvalidStateTransitionError,
    TaskNotFoundError,
    TaskRecord,
    TaskState,
    TaskStore,
)

logger = logging.getLogger("milo.coordinator")


class TaskStage:
    """Explicit lifecycle stages for MILO tasks."""
    DELIBERATION_COMPLETED = "DELIBERATION_COMPLETED"
    VERIFICATION_PASSED = "VERIFICATION_PASSED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    EXECUTION_RUNNING = "EXECUTION_RUNNING"
    EXECUTION_COMPLETED = "EXECUTION_COMPLETED"
    EXECUTION_FAILED = "EXECUTION_FAILED"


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


class MiloCoordinator:
    """
    Central Coordinator for MILO. Orchestrates task lifecycle, memory loading,
    safety validation, and execution through Antigravity CLI.
    """

    DEFAULT_WORKSPACE = ACTIVE_WORKSPACE_ROOT

    def __init__(
        self,
        workspace_root: str = DEFAULT_WORKSPACE,
        config_path: Optional[str] = None,
        memory_dir: Optional[str] = None,
        task_store_dir: Optional[str] = None,
        adapter: Optional[AntigravityAdapter] = None,
        task_store: Optional[TaskStore] = None,
        context_store: Optional[ContextStore] = None,
        founder_gate: Optional[Any] = None,
        council_engine: Optional[Any] = None,
        economy: Optional[Any] = None,
        memory_index: Optional[Any] = None,
        memory_namespace: str = "milo",
        worker_job_registry: Optional[WorkerJobRegistry] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.config_path = Path(config_path or (self.workspace_root / "config" / "milo_policy.json"))
        self._explicit_memory_dir = memory_dir
        self.memory_dir = Path(memory_dir or (self.workspace_root / "memory"))
        self.policy = self._load_policy()
        self.council_engine = council_engine
        self.economy = economy
        self.memory_index = memory_index
        self.memory_namespace = memory_namespace
        self.founder_gate = founder_gate or FounderApprovalGate(workspace_root=str(self.workspace_root))
        self.worker_job_registry = worker_job_registry or WorkerJobRegistry(workspace_root=str(self.workspace_root))

        # Initialize Task Store (confine policy-derived path strictly inside workspace_root unless caller overrode)
        default_store = str(self.workspace_root / "data" / "tasks")
        raw_store = task_store_dir or self.policy.get("storage", {}).get("task_store_dir", default_store)
        if not task_store_dir:
            try:
                resolved_store = Path(raw_store).resolve()
                if not resolved_store.is_relative_to(self.workspace_root):
                    logger.warning(
                        f"Policy task_store_dir '{raw_store}' falls outside workspace '{self.workspace_root}'; "
                        f"using isolated '{default_store}'."
                    )
                    raw_store = default_store
            except Exception:
                raw_store = default_store
        self.task_store = task_store or TaskStore(storage_dir=raw_store)

        # Initialize Context Continuity Engine (keeps mutable runtime state in explicit non-executable roots)
        self.context_store = context_store or ContextStore(
            workspace_root=str(self.workspace_root),
            memory_dir=self._explicit_memory_dir,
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
        interrupted = self.task_store.recover_interrupted_tasks(skip_awaiting_workers=True)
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
        3. Scans full prompt for external path references, traversal, env vars, and invariant conflicts.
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
            if raw_root_path.startswith(("/api/", "/api", "/healthz")):
                continue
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
        retrieval_budget_chars: int = 2000,
    ) -> str:
        """
        Construct execution prompt framed with trusted SOUL/USER memory contexts
        and (when MemoryIndex is attached) bounded retrieved context in a separate
        UNTRUSTED_RETRIEVED_DATA section.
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

        if self.memory_index is not None:
            pkg = self.memory_index.package_context(
                query=user_prompt,
                namespace=self.memory_namespace,
                max_chars=retrieval_budget_chars,
                limit=5,
            )
            if pkg.get("packaged_text"):
                parts.append(pkg["packaged_text"] + "\n")

        parts.append("<user_task>")
        parts.append(escape_framing_tags(user_prompt))
        parts.append("</user_task>")

        return "\n".join(parts)

    def _validate_injected_council_engine(self, engine: Any, consequential: bool) -> None:
        """
        Validate injected CouncilEngine for governance integrity.
        For consequential tasks:
        - Must have a functioning FounderApprovalGate.
        - Must NOT be an arbitrary mock or fake object lacking FounderApprovalGate type integrity.
        - Workspace root must canonically match coordinator workspace_root.
        - Proposal storage dir must canonically match coordinator data/proposals.
        - Engine workspace_root (if defined) must match coordinator workspace_root.
        """
        if not consequential:
            return

        gate = getattr(engine, "gate", None)
        if gate is None:
            raise SecurityViolationError(
                "Injected CouncilEngine has no FounderApprovalGate configured for consequential task."
            )

        from .self_dev.gate import FounderApprovalGate
        if not isinstance(gate, FounderApprovalGate):
            raise SecurityViolationError(
                f"Injected CouncilEngine gate is of invalid type '{type(gate).__name__}'. "
                f"Must be an instance of FounderApprovalGate."
            )

        coord_ws = self.workspace_root.resolve()
        gate_ws = Path(gate.workspace_root).resolve()
        if gate_ws != coord_ws:
            raise SecurityViolationError(
                f"Injected CouncilEngine gate workspace '{gate_ws}' does not match "
                f"coordinator workspace '{coord_ws}'. Cross-workspace gate injection is strictly forbidden."
            )

        expected_proposals = (coord_ws / "data" / "proposals").resolve()
        gate_proposals = Path(gate.proposals_dir).resolve()
        if gate_proposals != expected_proposals:
            raise SecurityViolationError(
                f"Injected CouncilEngine proposals directory '{gate_proposals}' does not match "
                f"expected directory '{expected_proposals}'."
            )

        engine_ws = getattr(engine, "workspace_root", None)
        if engine_ws is not None:
            resolved_engine_ws = Path(engine_ws).resolve()
            if resolved_engine_ws != coord_ws:
                raise SecurityViolationError(
                    f"Injected CouncilEngine workspace_root '{resolved_engine_ws}' does not match "
                    f"coordinator workspace '{coord_ws}'."
                )

    def execute_task(
        self,
        task_id: str,
        prompt: str,
        conversation_id: Optional[str] = None,
        timeout: Optional[float] = None,
        target_paths: Optional[List[str]] = None,
        include_memory: bool = True,
        execution_mode: str = "standard",
        consequential: bool = False,
        test_verifier: Optional[Any] = None,
        council_engine: Optional[Any] = None,
        model: Optional[str] = None,
        deterministic_fn: Optional[Any] = None,
        invocation_id: Optional[str] = None,
        execution_policy: str = "SAFE_RESTRICTED",
        effort: Optional[str] = None,
    ) -> TaskRecord:
        """
        Full lifecycle task execution:
        - Safety validation
        - PENDING -> RUNNING -> COMPLETED / FAILED
        - Output persistence and error handling
        - Optional Council multi-model deliberation mode
        """
        # 1. Enforce safety
        self.validate_safety(prompt, target_paths=target_paths)

        # 2. Create task record (Rejects duplicates)
        record = self.task_store.create_task(
            task_id=task_id,
            prompt=prompt,
            conversation_id=conversation_id,
            metadata={
                "target_paths": target_paths or [],
                "execution_mode": execution_mode,
                "consequential": consequential,
                "awaiting_worker": True,
            },
        )

        # 3. Transition to RUNNING
        self.task_store.update_task_state(task_id, TaskState.RUNNING)

        # 4. Council Mode
        if execution_mode == "council":
            engine = council_engine or getattr(self, "council_engine", None)
            if engine is None:
                from .council.engine import CouncilEngine
                engine = CouncilEngine(
                    adapter=self.adapter,
                    gate=self.founder_gate,
                    workspace_root=str(self.workspace_root),
                )
            else:
                try:
                    self._validate_injected_council_engine(engine, consequential=consequential)
                except Exception as val_ex:
                    logger.error(f"Injected CouncilEngine validation failed for task '{task_id}': {val_ex}")
                    err_msg = f"Council execution failed: {type(val_ex).__name__}: {str(val_ex)}"
                    updated_record = self.task_store.update_task_state(
                        task_id=task_id,
                        state=TaskState.FAILED,
                        error=err_msg,
                        result={
                            "stage": TaskStage.EXECUTION_FAILED,
                            "error": str(val_ex),
                            "founder_approval_pending": False,
                            "execution_completed": False,
                        },
                    )
                    updated_record.metadata.update({
                        "execution_mode": "council",
                        "consequential": consequential,
                        "failure_exception": type(val_ex).__name__,
                    })
                    self.task_store._atomic_write(self.task_store._task_path(task_id), updated_record.to_dict())
                    return updated_record

            try:
                dossier = engine.deliberate(
                    task_id=task_id,
                    objective=prompt,
                    consequential=consequential,
                    test_verifier=test_verifier,
                )
            except Exception as ex:
                logger.error(f"Council deliberation failed for task '{task_id}': {ex}", exc_info=True)
                err_msg = f"Council execution failed: {type(ex).__name__}: {str(ex)}"
                updated_record = self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.FAILED,
                    error=err_msg,
                    result={
                        "stage": "DELIBERATION_FAILED",
                        "error": str(ex),
                        "founder_approval_pending": False,
                        "execution_completed": False,
                    },
                )
                updated_record.metadata.update({
                    "execution_mode": "council",
                    "consequential": consequential,
                    "failure_exception": type(ex).__name__,
                })
                self.task_store._atomic_write(self.task_store._task_path(task_id), updated_record.to_dict())
                return updated_record

            dossier_dict = dossier.to_dict()
            metadata_updates = {
                "council_dossier": dossier_dict,
                "dissent_count": len(dossier.dissents),
                "uncertainty_score": dossier.uncertainty_score,
                "verification_status": dossier.verification_status.value,
                "founder_approval_required": dossier.founder_approval_required,
                "founder_approval_pending": consequential,
                "execution_completed": False,
            }
            if "proposal_id" in dossier.metadata:
                metadata_updates["proposal_id"] = dossier.metadata["proposal_id"]
                metadata_updates["proposal_status"] = dossier.metadata["proposal_status"]

            from .council.models import VerificationStatus
            is_success = (
                dossier.consensus_reached
                and dossier.verification_status in (VerificationStatus.PASSED, VerificationStatus.NOT_REQUIRED)
            )

            # Determine explicit semantic stage
            if is_success:
                if consequential:
                    current_stage = TaskStage.AWAITING_APPROVAL
                elif dossier.verification_status == VerificationStatus.PASSED:
                    current_stage = TaskStage.VERIFICATION_PASSED
                else:
                    current_stage = TaskStage.DELIBERATION_COMPLETED
            else:
                current_stage = "DELIBERATION_FAILED"

            result_payload = {
                "stage": current_stage,
                "deliberation_stage": TaskStage.DELIBERATION_COMPLETED if is_success else "DELIBERATION_FAILED",
                "founder_approval_pending": consequential and is_success,
                "execution_completed": False,  # Deliberation is NOT execution
                "recommendation": dossier.synthesized_recommendation,
                "dossier": dossier_dict,
            }

            if is_success:
                updated_record = self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.COMPLETED,
                    result=result_payload,
                    duration_seconds=dossier.total_duration_seconds,
                )
                updated_record.metadata.update(metadata_updates)
                self.task_store._atomic_write(self.task_store._task_path(task_id), updated_record.to_dict())
                logger.info(f"Council Task '{task_id}' COMPLETED successfully in {dossier.total_duration_seconds}s.")
                return updated_record
            else:
                updated_record = self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.FAILED,
                    error=dossier.synthesized_recommendation,
                    result=result_payload,
                    duration_seconds=dossier.total_duration_seconds,
                )
                updated_record.metadata.update(metadata_updates)
                self.task_store._atomic_write(self.task_store._task_path(task_id), updated_record.to_dict())
                logger.warning(f"Council Task '{task_id}' FAILED/REJECTED: {dossier.synthesized_recommendation[:120]}")
                return updated_record

        # 4b. Deterministic Zero-Model Mode (Tier 0)
        if execution_mode == "deterministic":
            import time as _time
            t0 = _time.perf_counter()
            if deterministic_fn is None or not callable(deterministic_fn):
                return self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.FAILED,
                    error="Deterministic execution requested without callable deterministic_fn.",
                    result={"stage": TaskStage.EXECUTION_FAILED, "execution_completed": False},
                    duration_seconds=0.0,
                )
            try:
                det_out = deterministic_fn()
                det_dur = round(_time.perf_counter() - t0, 3)
                if self.economy is not None:
                    self.economy.route_task_economically(
                        task_id=task_id,
                        task_prompt=prompt,
                        deterministic=True,
                    )
                    self.economy.record_execution(
                        task_id=task_id,
                        model_id="deterministic-python",
                        input_tokens=0,
                        output_tokens=0,
                        duration_seconds=det_dur,
                        success=True,
                        invocation_id=invocation_id or f"{task_id}:deterministic",
                        usage_source="zero_model",
                        conversation_id=conversation_id,
                    )
                return self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.COMPLETED,
                    result={
                        "stage": TaskStage.EXECUTION_COMPLETED,
                        "execution_completed": True,
                        "model": "deterministic-python",
                        "output": det_out,
                    },
                    duration_seconds=det_dur,
                    conversation_id=conversation_id,
                )
            except Exception as det_ex:
                det_dur = round(_time.perf_counter() - t0, 3)
                return self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.FAILED,
                    error=f"Deterministic execution failed: {det_ex}",
                    result={"stage": TaskStage.EXECUTION_FAILED, "execution_completed": False},
                    duration_seconds=det_dur,
                    conversation_id=conversation_id,
                )

        # 5. Standard Mode (Task-aware Capability & Intelligence Routing)
        routed_model = model
        routed_effort = effort
        route_decision_summary: Optional[Dict[str, Any]] = None
        if self.economy is not None:
            try:
                decision = self.economy.route_task_economically(
                    task_id=task_id,
                    task_prompt=prompt,
                    consequential=consequential,
                )
                if routed_model is None:
                    routed_model = decision.model_id
                    if routed_effort is None:
                        routed_effort = decision.effort
            except Exception as econ_ex:
                err_msg = f"PAUSED_QUOTA / Economy blocked execution: {econ_ex}"
                logger.warning(f"Task '{task_id}' blocked by TokenQuotaEconomy: {econ_ex}")
                return self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.FAILED,
                    error=err_msg,
                    result={
                        "stage": TaskStage.EXECUTION_FAILED,
                        "execution_completed": False,
                        "economy_blocked": True,
                    },
                    duration_seconds=0.0,
                )

        if model is None:
            try:
                from .router.capability_router import CapabilityRouter

                intel_decision = CapabilityRouter.select_intelligence_route(
                    prompt=prompt,
                    workspace_root=self.workspace_root,
                    requires_coding_tools=bool(target_paths) or execution_policy == "TOOL_AUTHORIZED",
                    consequential=consequential,
                    economy=self.economy,
                    probe_runtime=False,
                )
                route_decision_summary = {
                    "task_category": intel_decision.task_category.value,
                    "complexity": intel_decision.complexity.value,
                    "data_classification": intel_decision.data_classification.value,
                    "selected_provider": intel_decision.selected_provider,
                    "selected_model": intel_decision.selected_model,
                    "selected_effort": intel_decision.selected_effort,
                    "selected_agent": intel_decision.selected_agent,
                    "decision_reason": intel_decision.decision_reason,
                }
                if intel_decision.selected_provider == "antigravity" and intel_decision.selected_model:
                    routed_model = intel_decision.selected_model
                    if routed_effort is None and intel_decision.selected_effort not in ("none", "local"):
                        routed_effort = intel_decision.selected_effort
            except Exception as route_ex:
                logger.debug(f"Task-aware route advisory skipped for '{task_id}': {route_ex}")

        framed_prompt = self.build_task_prompt(prompt, include_memory=include_memory)

        result: AntigravityResult = self.adapter.execute_prompt(
            prompt=framed_prompt,
            conversation_id=conversation_id,
            workspace=str(self.workspace_root),
            timeout=timeout,
            model=routed_model,
            effort=routed_effort,
            execution_policy=execution_policy,
        )
        updated_record = self._finalize_standard_result(
            task_id=task_id,
            result=result,
            routed_model=routed_model,
            conversation_id=conversation_id,
            invocation_id=invocation_id or f"{task_id}:standard",
        )
        if route_decision_summary is not None:
            updated_record.metadata["route_decision"] = route_decision_summary
            self.task_store._atomic_write(self.task_store._task_path(task_id), updated_record.to_dict())
        return updated_record

    def _finalize_standard_result(
        self,
        task_id: str,
        result: AntigravityResult,
        routed_model: Optional[str],
        conversation_id: Optional[str],
        invocation_id: str,
    ) -> TaskRecord:
        """Record telemetry, enforce failure-closed checks, and persist terminal TaskStore state."""
        used_model = result.model or routed_model or getattr(self.adapter, "default_model", None) or "gemini-4-hydrogen-medium"
        usage_dict = result.usage or {}
        in_tok = int(usage_dict.get("input_tokens") or 0)
        out_tok = int(usage_dict.get("output_tokens") or 0)
        think_tok = int(usage_dict.get("thinking_tokens") or 0)
        cache_tok = int(usage_dict.get("cache_read_tokens") or 0)
        usage_src = "cli_reported" if (in_tok > 0 or out_tok > 0 or think_tok > 0) else "unknown"

        response_empty = not (result.response or "").strip()
        effective_success = (
            result.status == "SUCCESS"
            and not getattr(result, "is_tool_denial", False)
            and not getattr(result, "is_quota_error", False)
            and not response_empty
        )

        if self.economy is not None:
            if getattr(result, "is_quota_error", False):
                self.economy.handle_rate_limit_429(used_model, result.error or "HTTP 429 rate limit")
            self.economy.record_execution(
                task_id=task_id,
                model_id=used_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                thinking_tokens=think_tok,
                cache_read_tokens=cache_tok,
                duration_seconds=result.duration_seconds,
                success=effective_success,
                error=result.error,
                invocation_id=invocation_id,
                usage_source=usage_src,
                conversation_id=result.conversation_id or conversation_id,
            )

        if effective_success:
            res_dict = result.to_dict()
            res_dict["stage"] = TaskStage.EXECUTION_COMPLETED
            res_dict["execution_completed"] = True
            updated_record = self.task_store.update_task_state(
                task_id=task_id,
                state=TaskState.COMPLETED,
                result=res_dict,
                duration_seconds=result.duration_seconds,
                conversation_id=result.conversation_id,
            )
            logger.info(f"Task '{task_id}' COMPLETED successfully in {result.duration_seconds}s.")
            return updated_record

        res_dict = result.to_dict()
        res_dict["stage"] = TaskStage.EXECUTION_FAILED
        res_dict["execution_completed"] = False
        fail_reason = result.error
        if not fail_reason:
            if getattr(result, "is_tool_denial", False):
                fail_reason = "Worker execution failed closed due to tool/permission denial."
            elif response_empty:
                fail_reason = "Worker execution failed closed due to empty response."
            else:
                fail_reason = "Unknown failure"
        updated_record = self.task_store.update_task_state(
            task_id=task_id,
            state=TaskState.FAILED,
            error=fail_reason,
            result=res_dict,
            duration_seconds=result.duration_seconds,
            conversation_id=result.conversation_id,
        )
        logger.warning(f"Task '{task_id}' FAILED: {fail_reason}")
        return updated_record

    def dispatch_worker_task(
        self,
        task_id: str,
        prompt: str,
        conversation_id: Optional[str] = None,
        timeout: Optional[float] = None,
        target_paths: Optional[List[str]] = None,
        include_memory: bool = True,
        consequential: bool = False,
        model: Optional[str] = None,
        invocation_id: Optional[str] = None,
        execution_policy: str = "SAFE_RESTRICTED",
        effort: Optional[str] = None,
    ) -> tuple[TaskRecord, Optional[Any]]:
        """
        Idempotently dispatch a non-blocking worker job using stable `task_id`/`invocation_id`.
        Returns (TaskRecord, WorkerJobHandle | None).
        If task_id is already RUNNING/COMPLETED/FAILED on disk, never re-dispatches the worker.
        """
        self.validate_safety(prompt, target_paths=target_paths)
        stable_inv = invocation_id or f"{task_id}:async"

        existing = self.task_store.get_task(task_id)
        if existing is not None:
            return existing, None

        self.task_store.create_task(
            task_id=task_id,
            prompt=prompt,
            conversation_id=conversation_id,
            metadata={
                "target_paths": target_paths or [],
                "execution_mode": "async_worker",
                "awaiting_worker": True,
                "consequential": consequential,
                "invocation_id": stable_inv,
                "execution_policy": execution_policy,
            },
        )
        record = self.task_store.update_task_state(task_id, TaskState.RUNNING)

        routed_model = model
        if self.economy is not None:
            try:
                decision = self.economy.route_task_economically(
                    task_id=task_id,
                    task_prompt=prompt,
                    consequential=consequential,
                )
                if routed_model is None:
                    routed_model = decision.model_id
            except Exception as econ_ex:
                err_msg = f"PAUSED_QUOTA / Economy blocked execution: {econ_ex}"
                failed = self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.FAILED,
                    error=err_msg,
                    result={
                        "stage": TaskStage.EXECUTION_FAILED,
                        "execution_completed": False,
                        "economy_blocked": True,
                    },
                    duration_seconds=0.0,
                )
                return failed, None

        framed_prompt = self.build_task_prompt(prompt, include_memory=include_memory)
        job_handle = self.adapter.start_prompt_job(
            invocation_id=stable_inv,
            prompt=framed_prompt,
            conversation_id=conversation_id,
            workspace=str(self.workspace_root),
            timeout=timeout,
            model=routed_model,
            effort=effort,
            execution_policy=execution_policy,
        )
        return record, job_handle

    def complete_worker_task(
        self,
        task_id: str,
        job_handle: Optional[Any] = None,
        timeout: Optional[float] = None,
        routed_model: Optional[str] = None,
        conversation_id: Optional[str] = None,
        invocation_id: Optional[str] = None,
    ) -> TaskRecord:
        """
        Event-wait for a dispatched worker job without AI tokens or busy polling,
        and idempotently persist its terminal TaskRecord.
        """
        existing = self.task_store.get_task(task_id)
        if existing is not None and existing.state in (TaskState.COMPLETED, TaskState.FAILED):
            return existing

        if job_handle is None:
            return self.task_store.update_task_state(
                task_id=task_id,
                state=TaskState.FAILED,
                error="Missing worker job handle during WAITING_FOR_WORKER recovery.",
                result={"stage": TaskStage.EXECUTION_FAILED, "execution_completed": False},
                duration_seconds=0.0,
            )

        res = job_handle.wait(timeout=timeout)
        if res is None:
            res = AntigravityResult(
                status="TIMEOUT",
                exit_code=-2,
                duration_seconds=float(timeout or 0.0),
                error=f"Worker wait timed out after {timeout} seconds",
            )
        return self._finalize_standard_result(
            task_id=task_id,
            result=res,
            routed_model=routed_model,
            conversation_id=conversation_id,
            invocation_id=invocation_id or getattr(job_handle, "invocation_id", f"{task_id}:async"),
        )

    def build_codex_worker_command(
        self,
        *,
        prompt: str,
        workspace: str | Path,
        output_last_message_path: str | Path,
        execution_policy: str = "READ_ONLY",
        model: Optional[str] = None,
        effort: Optional[str] = None,
        cli_path: Optional[str] = None,
    ) -> tuple[List[str], str]:
        """
        Build a scoped, non-interactive `codex exec` command without arbitrary bypass flags.
        Raises PermissionError if workspace targets production or subscription verification fails.
        """
        from .paths import is_production_root
        from .security.local_credential_store import probe_codex_subscription_status, resolve_codex_cli_path

        ws_resolved = Path(workspace).resolve()
        if is_production_root(ws_resolved):
            raise PermissionError(f"Refusing Codex worker inside READ-ONLY production '{ws_resolved}'.")

        sub = probe_codex_subscription_status()
        resolved_cli = resolve_codex_cli_path(cli_path) or sub.get("cli_path")
        if not resolved_cli:
            raise FileNotFoundError("Official Codex CLI binary is not installed.")
        if cli_path is None and not sub.get("eligible"):
            raise PermissionError(sub.get("block_reason") or "Codex subscription eligibility unverified.")

        chosen_model = (model or sub.get("configured_model") or "gpt-6-luna").strip()
        sandbox_mode = "workspace-write" if execution_policy == "TOOL_AUTHORIZED" else "read-only"
        cmd: List[str] = [
            str(resolved_cli),
            "exec",
            "--json",
            "-o",
            str(output_last_message_path),
            "-C",
            str(ws_resolved),
            "--sandbox",
            sandbox_mode,
            "--ephemeral",
            "--skip-git-repo-check",
            "-m",
            chosen_model,
        ]
        if effort and effort in ("low", "medium", "high"):
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        cmd.append(prompt)
        return cmd, chosen_model

    def _get_worker_quota_state(self, provider: str) -> Any:
        from .council.free_provider_adapters import ReviewQuotaState

        q_path = self.workspace_root / "data" / "council" / f"worker_{provider}_quota_state.json"
        return ReviewQuotaState(
            rpm_limit=30,
            tpm_limit=200000,
            rpd_limit=1000,
            tpd_limit=500000,
            max_mission_requests=100,
            max_mission_tokens=500000,
            state_path=q_path,
        )

    def dispatch_durable_worker(
        self,
        task_id: str,
        milestone_id: str,
        subtask_id: str,
        prompt: str,
        worker_cmd: Optional[List[str]] = None,
        worker_type: str = "agy_cli",
        worker_workspace: Optional[str | Path] = None,
        conversation_id: Optional[str] = None,
        timeout: Optional[float] = None,
        target_paths: Optional[List[str]] = None,
        include_memory: bool = True,
        consequential: bool = False,
        model: Optional[str] = None,
        execution_policy: str = "READ_ONLY",
        effort: Optional[str] = None,
        load_scoped_source_for_targets: bool = False,
    ) -> tuple[TaskRecord, WorkerJobRecord]:
        """
        Idempotently dispatch a detached OS worker via core.self_dev.worker_shim
        and record durable WorkerJobRegistry state BEFORE launching the external process.
        Zero duplicate dispatches if `task_id` already exists in TaskStore or WorkerJobRegistry.
        """
        import hashlib
        import subprocess
        import sys
        import uuid
        from datetime import datetime, timedelta, timezone

        self.validate_safety(prompt, target_paths=target_paths)

        # Only AFTER full trusted-prompt validation passes, optionally append independently
        # loaded & SHA-256 hash-bound read-only source for exact workspace-contained target_paths.
        if load_scoped_source_for_targets and target_paths:
            from types import SimpleNamespace
            from core.self_dev.goal_intake import _build_target_source_context

            ctx = _build_target_source_context(
                self.workspace_root,
                SimpleNamespace(
                    allowed_target_files=tuple(target_paths),
                    goal_key="scoped_dispatch",
                    title="Scoped Dispatch",
                    description=prompt[:300],
                ),
            )
            if ctx:
                prompt = prompt + f"\n\nApproved Target Source & Baseline Digests:\n{ctx}\n"
            else:
                blocks: List[str] = []
                for p_str in target_paths:
                    norm_p = str(p_str).replace("\\", "/").strip()
                    resolved_p = (self.workspace_root / norm_p).resolve()
                    if resolved_p.is_relative_to(self.workspace_root) and resolved_p.is_file():
                        raw_bytes = resolved_p.read_bytes()
                        digest = hashlib.sha256(raw_bytes).hexdigest()
                        snippet = raw_bytes.decode("utf-8", errors="replace")[:4000]
                        blocks.append(f"Target `{norm_p}`: existing_file=true, baseline_sha256={digest}\n```python\n{snippet}\n```")
                if blocks:
                    prompt = prompt + "\n\nApproved Target Source & Baseline Digests:\n" + "\n".join(blocks) + "\n"

        existing_job = self.worker_job_registry.get_job(task_id)
        existing_task = self.task_store.get_task(task_id)
        if existing_job is not None:
            if existing_task is None:
                existing_task = self.task_store.create_task(
                    task_id=task_id,
                    prompt=prompt,
                    conversation_id=conversation_id,
                    metadata={"awaiting_worker": True, "durable_worker": True},
                )
            return existing_task, existing_job

        to_secs = float(timeout or getattr(self.adapter, "default_timeout_seconds", 120.0))
        deadline_iso = (datetime.now(timezone.utc) + timedelta(seconds=to_secs)).isoformat()
        run_nonce = uuid.uuid4().hex
        resolved_worker_type = "subprocess_raw" if worker_cmd else worker_type
        worker_ws = Path(worker_workspace or self.workspace_root).resolve()
        estimated_tokens = max(800, min(8000, len(prompt) * 2 + 600))
        reserved_provider: Optional[str] = None

        # Pre-check command construction, economy & durable reservation BEFORE creating job or spawning process
        routed_model = model
        logs_dir = self.worker_job_registry.base_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        temp_settings_path: Optional[str] = None
        agy_log_path: Optional[str] = None
        codex_output_path: Optional[str] = None
        spec_path = self.worker_job_registry.spec_path_for(task_id)

        if resolved_worker_type in ("agy_cli", "codex_cli"):
            try:
                if self.economy is not None:
                    decision = self.economy.route_task_economically(
                        task_id=task_id,
                        task_prompt=prompt,
                        consequential=consequential,
                    )
                    if routed_model is None and resolved_worker_type == "agy_cli":
                        routed_model = decision.model_id
                if resolved_worker_type == "codex_cli":
                    codex_output_path = str(logs_dir / f"{spec_path.stem.replace('.spec', '')}.codex.last.txt")
                    framed = self.build_task_prompt(prompt, include_memory=include_memory)
                    cmd, chosen_model = self.build_codex_worker_command(
                        prompt=framed,
                        workspace=worker_ws,
                        output_last_message_path=codex_output_path,
                        execution_policy=execution_policy,
                        model=routed_model,
                        effort=effort,
                    )
                    qstate = self._get_worker_quota_state("codex")
                    if not qstate.reserve(estimated_tokens):
                        raise PermissionError("Codex worker quota limit reached or prior uncertain-usage hold active.")
                    reserved_provider = "codex"
            except Exception as econ_ex:
                if existing_task is None:
                    self.task_store.create_task(task_id=task_id, prompt=prompt, conversation_id=conversation_id)
                    self.task_store.update_task_state(task_id, TaskState.RUNNING)
                failed_task = self.task_store.update_task_state(
                    task_id=task_id,
                    state=TaskState.FAILED,
                    error=f"PAUSED_QUOTA / Economy blocked execution: {econ_ex}",
                    result={"stage": TaskStage.EXECUTION_FAILED, "execution_completed": False, "economy_blocked": True},
                    duration_seconds=0.0,
                )
                blocked_job, _ = self.worker_job_registry.create_or_load_job(
                    WorkerJobRecord(
                        milestone_id=milestone_id,
                        subtask_id=subtask_id,
                        invocation_id=task_id,
                        run_nonce=run_nonce,
                        worker_type=resolved_worker_type,
                        execution_policy=execution_policy,
                        consequential=consequential,
                        state=WorkerJobState.FAILED,
                        timeout_seconds=to_secs,
                        timeout_deadline=deadline_iso,
                        error=failed_task.error,
                        retry_eligible=False,
                    )
                )
                return failed_task, blocked_job

        if existing_task is None:
            self.task_store.create_task(
                task_id=task_id,
                prompt=prompt,
                conversation_id=conversation_id,
                metadata={
                    "target_paths": target_paths or [],
                    "execution_mode": "durable_worker",
                    "awaiting_worker": True,
                    "durable_worker": True,
                    "consequential": consequential,
                    "invocation_id": task_id,
                    "run_nonce": run_nonce,
                    "execution_policy": execution_policy,
                    "worker_type": resolved_worker_type,
                    "reserved_provider": reserved_provider,
                    "reserved_tokens": estimated_tokens if reserved_provider else 0,
                },
            )
            task_rec = self.task_store.update_task_state(task_id, TaskState.RUNNING)
        else:
            task_rec = existing_task
            if task_rec.state == TaskState.PENDING:
                task_rec = self.task_store.update_task_state(task_id, TaskState.RUNNING)

        receipt_path = self.worker_job_registry.receipt_path_for(task_id)
        job_rec, created = self.worker_job_registry.create_or_load_job(
            WorkerJobRecord(
                milestone_id=milestone_id,
                subtask_id=subtask_id,
                invocation_id=task_id,
                run_nonce=run_nonce,
                worker_type=resolved_worker_type,
                execution_policy=execution_policy,
                consequential=consequential,
                state=WorkerJobState.DISPATCHING,
                timeout_seconds=to_secs,
                timeout_deadline=deadline_iso,
                receipt_path=str(receipt_path),
                status_evidence="Persisted pre-dispatch record",
                retry_eligible=not consequential,
            )
        )
        if not created:
            return task_rec, job_rec

        if worker_cmd:
            cmd = list(worker_cmd)
            chosen_model = model or "deterministic-subprocess"
        elif resolved_worker_type == "codex_cli":
            pass  # Already validated and built pre-reservation
        else:
            agy_log_path = str(logs_dir / f"{spec_path.stem.replace('.spec', '')}.agy.log")
            framed = self.build_task_prompt(prompt, include_memory=include_memory)
            cmd, temp_settings_path, chosen_model = self.adapter._build_command(
                prompt=framed,
                model=routed_model,
                effort=effort,
                disable_slash_commands=False,
                conversation_id=conversation_id,
                dangerously_skip_permissions=False,
                execution_policy=execution_policy,
                log_file=agy_log_path,
            )

        spec_payload = {
            "invocation_id": task_id,
            "run_nonce": run_nonce,
            "milestone_id": milestone_id,
            "subtask_id": subtask_id,
            "worker_type": resolved_worker_type,
            "execution_policy": execution_policy,
            "workspace_root": str(self.workspace_root),
            "workspace": str(worker_ws),
            "registry_base_dir": str(self.worker_job_registry.base_dir),
            "receipt_path": str(receipt_path),
            "agy_log_path": agy_log_path,
            "codex_output_path": codex_output_path,
            "cmd": cmd,
            "timeout_seconds": to_secs,
            "model": chosen_model,
            "conversation_id": conversation_id,
            "temp_settings_path": temp_settings_path,
        }
        WorkerJobRegistry._atomic_write_json(spec_path, spec_payload)

        shim_path = str((Path(__file__).resolve().parent / "self_dev" / "worker_shim.py").resolve())
        stderr_log_path = logs_dir / f"{spec_path.stem.replace('.spec', '')}.shim.stderr.log"

        spawn_kwargs: Dict[str, Any] = {
            "cwd": str(self.workspace_root),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
        }
        py_exe = sys.executable
        if sys.platform == "win32":
            pyw = Path(sys.executable).with_name("pythonw.exe")
            if pyw.exists():
                py_exe = str(pyw)
            spawn_kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP
                | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            )
        else:
            spawn_kwargs["start_new_session"] = True

        stderr_fp = open(stderr_log_path, "ab")
        try:
            proc = subprocess.Popen(
                [py_exe, shim_path, "--spec", str(spec_path)],
                stderr=stderr_fp,
                **spawn_kwargs,
            )
        finally:
            stderr_fp.close()

        proc_ident = capture_process_identity(proc.pid)
        job_rec = self.worker_job_registry.mark_dispatched_running(
            task_id,
            proc_ident,
            f"Detached worker spawned (pid={proc.pid})",
        )
        return task_rec, job_rec

    def _reconcile_worker_quota_hold(
        self,
        existing_task: Optional[TaskRecord],
        receipt: Optional[Dict[str, Any]],
        *,
        succeeded: bool,
    ) -> None:
        if existing_task is None:
            return
        meta = existing_task.metadata or {}
        provider = meta.get("reserved_provider")
        est = int(meta.get("reserved_tokens") or 0)
        if not provider or est <= 0 or meta.get("reservation_reconciled"):
            return
        qstate = self._get_worker_quota_state(str(provider))
        usage = (receipt or {}).get("usage") or {}
        usage_src = str(usage.get("usage_source") or "unknown")
        tot = int(usage.get("total_tokens") or 0)
        if tot == 0:
            tot = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
        if succeeded and usage_src == "cli_reported" and tot > 0:
            qstate.reconcile(est, tot)
        else:
            qstate.reconcile(est, est, headers={"x-ratelimit-remaining-requests": "0"})
        existing_task.metadata["reservation_reconciled"] = True
        self.task_store._atomic_write(self.task_store._task_path(existing_task.task_id), existing_task.to_dict())

    def collect_durable_worker(
        self,
        task_id: str,
        max_wait_seconds: Optional[float] = None,
    ) -> tuple[TaskRecord, WorkerJobRecord, RecoveryClassification]:
        """
        Recover / wait for a durable worker without busy loops or LLM tokens,
        and apply deterministic Cases A-E recovery.
        """
        import time
        from datetime import datetime, timezone

        job = self.worker_job_registry.get_job(task_id)
        if job is None:
            raise FileNotFoundError(f"Durable worker job '{task_id}' missing from registry.")

        cls, receipt, detail = self.worker_job_registry.classify_recovery(task_id)
        if cls == RecoveryClassification.CASE_C_ACTIVE_WORKER:
            wait_budget = max_wait_seconds if max_wait_seconds is not None else (job.timeout_seconds + 5.0)
            if job.timeout_deadline:
                try:
                    rem = (datetime.fromisoformat(job.timeout_deadline) - datetime.now(timezone.utc)).total_seconds()
                    # Allow shim 5s grace beyond worker timeout to kill child & flush sealed receipt
                    wait_budget = min(wait_budget, max(0.05, rem + 5.0))
                except Exception:
                    pass
            exited = wait_for_process_exit(job.process_identity, timeout_seconds=max(0.05, wait_budget))
            if exited:
                # Flush grace so atomic receipt write on child exit is visible on disk
                for _ in range(30):
                    cls, receipt, detail = self.worker_job_registry.classify_recovery(task_id)
                    if cls in (RecoveryClassification.CASE_A_VALID_RECEIPT, RecoveryClassification.CASE_B_FAILED_RECEIPT):
                        break
                    time.sleep(0.05)
            else:
                cls, receipt, detail = self.worker_job_registry.classify_recovery(task_id)

        job = self.worker_job_registry.get_job(task_id) or job
        existing_task = self.task_store.get_task(task_id)

        if cls == RecoveryClassification.CASE_A_VALID_RECEIPT and receipt is not None:
            updated_job = self.worker_job_registry.update_job(
                task_id,
                state=WorkerJobState.COMPLETED,
                finished_at=receipt.get("finished_at") or datetime.now(timezone.utc).isoformat(),
                validation_state="VALID",
                token_usage=receipt.get("usage") or {"usage_source": "unknown"},
                error=None,
                retry_eligible=False,
                recovery_classification=cls.value,
                status_evidence=detail,
            )
            if existing_task is not None and existing_task.state == TaskState.COMPLETED:
                return existing_task, updated_job, cls
            res = AntigravityResult(
                status="SUCCESS",
                exit_code=int(receipt.get("exit_code") or 0),
                duration_seconds=float(receipt.get("duration_seconds") or 0.0),
                conversation_id=receipt.get("conversation_id"),
                response=receipt.get("response"),
                usage=receipt.get("usage") or {},
                raw_stdout=receipt.get("raw_stdout") or "",
                raw_stderr=receipt.get("raw_stderr") or "",
                pid=receipt.get("pid"),
                model=receipt.get("model"),
                is_quota_error=bool(receipt.get("is_quota_error")),
                is_tool_denial=bool(receipt.get("is_tool_denial")),
            )
            self._reconcile_worker_quota_hold(existing_task, receipt, succeeded=True)
            task_rec = self._finalize_standard_result(
                task_id=task_id,
                result=res,
                routed_model=receipt.get("model"),
                conversation_id=receipt.get("conversation_id"),
                invocation_id=task_id,
            )
            return task_rec, updated_job, cls

        if cls == RecoveryClassification.CASE_B_FAILED_RECEIPT and receipt is not None:
            is_denial = bool(receipt.get("is_tool_denial"))
            is_quota = bool(receipt.get("is_quota_error"))
            r_status = str(receipt.get("status") or "FAILED").upper()
            retry_ok = (not job.consequential) and (not is_denial) and (r_status != "AMBIGUOUS")
            updated_job = self.worker_job_registry.update_job(
                task_id,
                state=WorkerJobState.FAILED,
                finished_at=receipt.get("finished_at") or datetime.now(timezone.utc).isoformat(),
                validation_state="INVALID" if r_status != "TIMEOUT" else "MISSING",
                token_usage=receipt.get("usage") or {"usage_source": "unknown"},
                error=receipt.get("error") or detail,
                retry_eligible=retry_ok,
                recovery_classification=cls.value,
                status_evidence=detail,
            )
            if existing_task is not None and existing_task.state == TaskState.FAILED:
                return existing_task, updated_job, cls
            res = AntigravityResult(
                status="TIMEOUT" if r_status == "TIMEOUT" else "FAILED",
                exit_code=int(receipt.get("exit_code") if receipt.get("exit_code") is not None else -1),
                duration_seconds=float(receipt.get("duration_seconds") or 0.0),
                conversation_id=receipt.get("conversation_id"),
                response=receipt.get("response"),
                usage=receipt.get("usage") or {},
                error=receipt.get("error") or detail,
                raw_stdout=receipt.get("raw_stdout") or "",
                raw_stderr=receipt.get("raw_stderr") or "",
                pid=receipt.get("pid"),
                model=receipt.get("model"),
                is_quota_error=is_quota,
                is_tool_denial=is_denial,
            )
            self._reconcile_worker_quota_hold(existing_task, receipt, succeeded=False)
            task_rec = self._finalize_standard_result(
                task_id=task_id,
                result=res,
                routed_model=receipt.get("model"),
                conversation_id=receipt.get("conversation_id"),
                invocation_id=task_id,
            )
            return task_rec, updated_job, cls

        if cls == RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME:
            updated_job = self.worker_job_registry.update_job(
                task_id,
                state=WorkerJobState.UNKNOWN_OUTCOME,
                finished_at=datetime.now(timezone.utc).isoformat(),
                validation_state="AMBIGUOUS",
                error=detail,
                retry_eligible=False,
                recovery_classification=cls.value,
                status_evidence=detail,
            )
            if existing_task is not None and existing_task.state == TaskState.FAILED:
                return existing_task, updated_job, cls
            self._reconcile_worker_quota_hold(existing_task, None, succeeded=False)
            task_rec = self.task_store.update_task_state(
                task_id=task_id,
                state=TaskState.FAILED,
                error=f"UNKNOWN_OUTCOME: {detail}",
                result={"stage": "UNKNOWN_OUTCOME", "execution_completed": False, "ambiguous": True},
                duration_seconds=0.0,
            )
            return task_rec, updated_job, cls

        # CASE_D_DEAD_NO_RECEIPT or active still past wait_budget
        new_state = WorkerJobState.UNKNOWN_OUTCOME if job.consequential else WorkerJobState.INTERRUPTED
        retry_ok = (not job.consequential) and (cls == RecoveryClassification.CASE_D_DEAD_NO_RECEIPT) and (job.process_identity.get("pid") is None)
        updated_job = self.worker_job_registry.update_job(
            task_id,
            state=new_state,
            finished_at=datetime.now(timezone.utc).isoformat(),
            validation_state="MISSING",
            error=detail,
            retry_eligible=retry_ok,
            recovery_classification=cls.value,
            status_evidence=detail,
        )
        if existing_task is not None and existing_task.state == TaskState.FAILED:
            return existing_task, updated_job, cls
        self._reconcile_worker_quota_hold(existing_task, None, succeeded=False)
        task_rec = self.task_store.update_task_state(
            task_id=task_id,
            state=TaskState.FAILED,
            error=f"{new_state.value}: {detail}",
            result={"stage": f"EXECUTION_{new_state.value}", "execution_completed": False},
            duration_seconds=0.0,
        )
        return task_rec, updated_job, cls

