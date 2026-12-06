"""
MILO Core — Antigravity CLI Subprocess Adapter.

Handles execution of agent prompts via `agy.exe`, structured JSON extraction,
multi-turn conversation resumption, timeout handling, and credential sanitization.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .paths import ACTIVE_WORKSPACE_ROOT, resolve_dev_temp_dir

logger = logging.getLogger("milo.antigravity")

# Regular expressions for credential sanitization
CREDENTIAL_PATTERNS = [
    re.compile(r'\b(sk-or-[a-zA-Z0-9_\-]{16,})\b', re.IGNORECASE),
    re.compile(r'\b(sk-ant-[a-zA-Z0-9_\-]{20,})\b', re.IGNORECASE),
    re.compile(r'\b(sk-[a-zA-Z0-9_\-]{20,})\b', re.IGNORECASE),
    re.compile(r'\b(gsk_[a-zA-Z0-9_\-]{20,})\b'),
    re.compile(r'\b(csk-[a-zA-Z0-9_\-]{16,})\b', re.IGNORECASE),
    re.compile(r'\b(gh[pousr]_[0-9a-zA-Z]{20,})\b'),
    re.compile(r'\b(github_pat_[0-9a-zA-Z_]{20,})\b'),
    re.compile(r'\b(glpat-[0-9a-zA-Z_\-]{20,})\b'),
    re.compile(r'\b(AKIA[0-9A-Z]{16})\b'),
    re.compile(r'\b(ASIA[0-9A-Z]{16})\b'),
    re.compile(r'\b(AIza[0-9A-Za-z_\-]{30,40})\b'),
    re.compile(r'-----BEGIN [A-Z0-9_\-\s]+PRIVATE KEY-----'),
    re.compile(r'-----END [A-Z0-9_\-\s]+PRIVATE KEY-----'),
    re.compile(r'(?i)(https?://[^\s\?]+(?:\?|&)bootstrap=)[a-zA-Z0-9_\-]+'),
    re.compile(r'(?i)\bbootstrap=[a-zA-Z0-9_\-]+'),
    re.compile(r'(?i)\bmilo_cr_session=[a-zA-Z0-9_\-]+'),
    re.compile(r'(?i)(api[_-]?key|token|secret|password|bearer)\s*[:=]\s*["\']?([a-zA-Z0-9_\-\.]{12,})["\']?'),
]

MAX_OUTPUT_BYTES = 10 * 1024 * 1024  # 10 MB limit for stdout/stderr capture


def sanitize_text(text: Optional[str]) -> str:
    """Scrub potential credentials and API tokens from strings."""
    if not text:
        return ""
    sanitized = text
    for pattern in CREDENTIAL_PATTERNS:
        sanitized = pattern.sub("[REDACTED_CREDENTIAL]", sanitized)
    return sanitized


@dataclass
class AntigravityResult:
    """Structured result of an Antigravity CLI execution turn."""
    status: str  # "SUCCESS", "FAILED", "TIMEOUT"
    exit_code: int
    duration_seconds: float
    conversation_id: Optional[str] = None
    response: Optional[str] = None
    num_turns: int = 0
    usage: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    raw_stdout: str = ""
    raw_stderr: str = ""
    pid: Optional[int] = None
    model: Optional[str] = None
    is_quota_error: bool = False
    is_tool_denial: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "duration_seconds": self.duration_seconds,
            "conversation_id": self.conversation_id,
            "response": self.response,
            "num_turns": self.num_turns,
            "usage": self.usage,
            "error": self.error,
            "raw_stdout": self.raw_stdout,
            "raw_stderr": self.raw_stderr,
            "pid": self.pid,
            "model": self.model,
            "is_quota_error": self.is_quota_error,
            "is_tool_denial": self.is_tool_denial,
        }


class WorkerJobHandle:
    """
    Event-driven handle for an asynchronous subprocess / worker execution.
    Uses threading.Event (OS condition wait) with zero busy polling and zero AI calls.
    """

    def __init__(
        self,
        invocation_id: str,
        wait_fn: Optional[Any] = None,
    ):
        self.invocation_id = invocation_id
        self._done_event = threading.Event()
        self._result: Optional[AntigravityResult] = None
        self._wait_fn = wait_fn
        self.pid: Optional[int] = None

    def complete(self, result: AntigravityResult) -> None:
        self._result = result
        self._done_event.set()

    def is_done(self) -> bool:
        return self._done_event.is_set()

    def wait(self, timeout: Optional[float] = None) -> Optional[AntigravityResult]:
        if self._done_event.is_set():
            return self._result
        if self._wait_fn is not None and not self._done_event.is_set():
            res = self._wait_fn(timeout)
            if res is not None:
                self._result = res
                self._done_event.set()
            return self._result
        signaled = self._done_event.wait(timeout=timeout)
        return self._result if signaled else None

    @property
    def result(self) -> Optional[AntigravityResult]:
        return self._result


class AntigravityAdapter:
    """Adapter for executing prompts through the Antigravity CLI (`agy.exe`)."""

    DEFAULT_CLI_PATH = r"C:\Users\j08da\AppData\Local\agy\bin\agy.exe"

    def __init__(
        self,
        cli_path: Optional[str] = None,
        default_workspace: str = ACTIVE_WORKSPACE_ROOT,
        default_timeout_seconds: float = 120.0,
        default_model: Optional[str] = "gemini-4-hydrogen-medium",
    ):
        self.cli_path = self._resolve_cli_path(cli_path)
        self.default_workspace = default_workspace
        self.default_timeout_seconds = default_timeout_seconds
        self.default_model = default_model

    def _resolve_cli_path(self, override_path: Optional[str]) -> str:
        """Resolve the executable path to agy.exe."""
        if override_path and os.path.exists(override_path):
            return override_path
        which_path = shutil.which("agy") or shutil.which("agy.exe")
        if which_path and os.path.exists(which_path):
            return which_path
        if os.path.exists(self.DEFAULT_CLI_PATH):
            return self.DEFAULT_CLI_PATH
        return override_path or "agy.exe"

    @staticmethod
    def _read_bounded_stream(stream, max_bytes: int, buffer_chunks: list, exceeded: list) -> None:
        """Read a stream in 64KB chunks up to max_bytes to guarantee O(1) memory bound."""
        total = 0
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                if total < max_bytes:
                    remaining = max_bytes - total
                    if len(chunk) <= remaining:
                        buffer_chunks.append(chunk)
                        total += len(chunk)
                    else:
                        buffer_chunks.append(chunk[:remaining])
                        total += remaining
                        exceeded.append(True)
                else:
                    exceeded.append(True)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def execute_prompt(
        self,
        prompt: str,
        conversation_id: Optional[str] = None,
        workspace: Optional[str] = None,
        timeout: Optional[float] = None,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        disable_slash_commands: bool = False,
        dangerously_skip_permissions: bool = False,
        execution_policy: str = "SAFE_RESTRICTED",
    ) -> AntigravityResult:
        """
        Execute a prompt through agy.exe and return a structured AntigravityResult.
        
        Execution Policy:
        - "DOCUMENTATION_ONLY": Direct text synthesis only; tool calls prohibited; skip permissions disabled.
        - "SAFE_RESTRICTED": Default host-safe policy; dangerous permission skips strictly disabled.
        - "TOOL_AUTHORIZED": Only for explicit isolated workflows where tools are explicitly permitted.
        """
        ws = workspace or self.default_workspace
        to = timeout if timeout is not None else self.default_timeout_seconds

        if not os.path.exists(self.cli_path) and not shutil.which(self.cli_path):
            return AntigravityResult(
                status="FAILED",
                exit_code=-1,
                duration_seconds=0.0,
                error=f"Antigravity CLI binary not found at '{self.cli_path}'",
            )

        cmd, temp_settings_path, chosen_model = self._build_command(
            prompt=prompt,
            model=model,
            effort=effort,
            disable_slash_commands=disable_slash_commands,
            conversation_id=conversation_id,
            dangerously_skip_permissions=dangerously_skip_permissions,
            execution_policy=execution_policy,
        )

        start_time = time.perf_counter()
        proc: Optional[subprocess.Popen] = None

        try:
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
            proc = subprocess.Popen(
                cmd,
                cwd=ws,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=cflags,
            )

            stdout_data, stderr_data = proc.communicate(timeout=to)
            duration = round(time.perf_counter() - start_time, 3)
            return self._finalize_process_output(
                stdout_data=stdout_data,
                stderr_data=stderr_data,
                exit_code=proc.returncode,
                duration=duration,
                proc_pid=getattr(proc, "pid", None) if proc else None,
                chosen_model=chosen_model,
                conversation_id=conversation_id,
            )

        except subprocess.TimeoutExpired:
            duration = round(time.perf_counter() - start_time, 3)
            if proc:
                self._kill_process_tree(proc)
            return AntigravityResult(
                status="TIMEOUT",
                exit_code=-2,
                duration_seconds=duration,
                error=f"Execution timed out after {to} seconds",
            )
        except Exception as ex:
            duration = round(time.perf_counter() - start_time, 3)
            return AntigravityResult(
                status="FAILED",
                exit_code=-3,
                duration_seconds=duration,
                error=f"Unexpected exception during CLI execution: {str(ex)}",
            )
        finally:
            self._unlink_quietly(temp_settings_path)

    def start_prompt_job(
        self,
        invocation_id: str,
        prompt: str,
        conversation_id: Optional[str] = None,
        workspace: Optional[str] = None,
        timeout: Optional[float] = None,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        disable_slash_commands: bool = False,
        dangerously_skip_permissions: bool = False,
        execution_policy: str = "SAFE_RESTRICTED",
    ) -> WorkerJobHandle:
        """
        Dispatch a non-blocking subprocess worker job and return an event-driven WorkerJobHandle.
        Completes asynchronously via OS process pipe wait without busy polling or AI status checks.
        """
        handle = WorkerJobHandle(invocation_id=invocation_id)
        ws = workspace or self.default_workspace
        to = timeout if timeout is not None else self.default_timeout_seconds

        if not os.path.exists(self.cli_path) and not shutil.which(self.cli_path):
            handle.complete(
                AntigravityResult(
                    status="FAILED",
                    exit_code=-1,
                    duration_seconds=0.0,
                    error=f"Antigravity CLI binary not found at '{self.cli_path}'",
                )
            )
            return handle

        cmd, temp_settings_path, chosen_model = self._build_command(
            prompt=prompt,
            model=model,
            effort=effort,
            disable_slash_commands=disable_slash_commands,
            conversation_id=conversation_id,
            dangerously_skip_permissions=dangerously_skip_permissions,
            execution_policy=execution_policy,
        )
        start_time = time.perf_counter()

        def _worker_thread() -> None:
            proc: Optional[subprocess.Popen] = None
            try:
                cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                proc = subprocess.Popen(
                    cmd,
                    cwd=ws,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=cflags,
                )
                handle.pid = getattr(proc, "pid", None)
                stdout_data, stderr_data = proc.communicate(timeout=to)
                duration = round(time.perf_counter() - start_time, 3)
                handle.complete(
                    self._finalize_process_output(
                        stdout_data=stdout_data,
                        stderr_data=stderr_data,
                        exit_code=proc.returncode,
                        duration=duration,
                        proc_pid=handle.pid,
                        chosen_model=chosen_model,
                        conversation_id=conversation_id,
                    )
                )
            except subprocess.TimeoutExpired:
                duration = round(time.perf_counter() - start_time, 3)
                if proc:
                    self._kill_process_tree(proc)
                handle.complete(
                    AntigravityResult(
                        status="TIMEOUT",
                        exit_code=-2,
                        duration_seconds=duration,
                        error=f"Execution timed out after {to} seconds",
                    )
                )
            except Exception as ex:
                duration = round(time.perf_counter() - start_time, 3)
                handle.complete(
                    AntigravityResult(
                        status="FAILED",
                        exit_code=-3,
                        duration_seconds=duration,
                        error=f"Unexpected exception during CLI execution: {str(ex)}",
                    )
                )
            finally:
                self._unlink_quietly(temp_settings_path)

        t = threading.Thread(target=_worker_thread, daemon=True, name=f"agy-worker-{invocation_id[:24]}")
        t.start()
        return handle

    def _build_command(
        self,
        prompt: str,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        disable_slash_commands: bool = False,
        conversation_id: Optional[str] = None,
        dangerously_skip_permissions: bool = False,
        execution_policy: str = "READ_ONLY",
        log_file: Optional[str] = None,
        working_dir: Optional[str] = None,
    ) -> tuple[List[str], Optional[str], Optional[str]]:
        chosen_model = model or self.default_model
        cmd: List[str] = [self.cli_path, "-p", prompt, "--output-format", "json"]
        temp_settings_path: Optional[str] = None
        if execution_policy in ("READ_ONLY", "DOCUMENTATION_ONLY"):
            cmd.extend(["--mode", "plan", "--sandbox"])
            disable_slash_commands = True
            deny_rules = [
                "command(*)",
                "write_file(*)",
                "read_url(*)",
                "execute_url(*)",
            ]
            if execution_policy == "DOCUMENTATION_ONLY":
                deny_rules.append("read_file(*)")
            readonly_settings = {
                "toolPermission": "request-review",
                "enableTerminalSandbox": True,
                "allowNonWorkspaceAccess": False,
                "permissions": {
                    "allow": [],
                    "deny": deny_rules,
                },
            }
            dev_tmp = resolve_dev_temp_dir(working_dir or self.default_workspace)
            fd, temp_settings_path = tempfile.mkstemp(
                prefix="agy_readonly_",
                suffix=".json",
                dir=str(dev_tmp) if dev_tmp is not None else None,
            )
            with os.fdopen(fd, "w", encoding="utf-8") as sf:
                json.dump(readonly_settings, sf)
            cmd.extend(["--settings", temp_settings_path])
        elif dangerously_skip_permissions and execution_policy == "TOOL_AUTHORIZED":
            cmd.append("--dangerously-skip-permissions")
        if chosen_model:
            cmd.extend(["--model", chosen_model])
        # Effort-suffixed Gemini 4 Hydrogen models reject an explicit --effort flag in agy CLI
        has_effort_suffix = bool(
            chosen_model
            and any(chosen_model.endswith(sfx) for sfx in ("-low", "-medium", "-high", "-xhigh"))
            and chosen_model.startswith("gemini-4-hydrogen")
        )
        if effort and not has_effort_suffix:
            cmd.extend(["--effort", effort])
        if disable_slash_commands:
            cmd.append("--disable-slash-commands")
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        if log_file:
            cmd.extend(["--log-file", log_file])
        return cmd, temp_settings_path, chosen_model

    @staticmethod
    def _kill_process_tree(proc: subprocess.Popen) -> None:
        try:
            if sys.platform == "win32":
                try:
                    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True,
                        check=False,
                        creationflags=cflags,
                    )
                except Exception as tk_err:
                    logger.debug(f"taskkill failed: {tk_err}")
            proc.kill()
            proc.communicate(timeout=2.0)
        except Exception as ex:
            logger.warning(f"Error terminating timed out process: {ex}")

    @staticmethod
    def _unlink_quietly(path: Optional[str]) -> None:
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass

    def _finalize_process_output(
        self,
        stdout_data: str,
        stderr_data: str,
        exit_code: int,
        duration: float,
        proc_pid: Optional[int],
        chosen_model: Optional[str],
        conversation_id: Optional[str],
    ) -> AntigravityResult:
        if len(stdout_data) > MAX_OUTPUT_BYTES:
            stdout_data = stdout_data[:MAX_OUTPUT_BYTES] + "\n[OUTPUT TRUNCATED: EXCEEDED 10MB LIMIT]"
        if len(stderr_data) > MAX_OUTPUT_BYTES:
            stderr_data = stderr_data[:MAX_OUTPUT_BYTES] + "\n[STDERR TRUNCATED: EXCEEDED 10MB LIMIT]"

        clean_stdout = sanitize_text(stdout_data)
        clean_stderr = sanitize_text(stderr_data)

        quota_pattern = r"\b(429|quota|rate\s*limit|resource_exhausted)\b"
        tool_denial_pattern = r"(tool\s+(?:execution|call|approval)\s+(?:denied|rejected|blocked)|permission\s+denied|requires\s+user\s+approval|user\s+denied\s+tool)"

        # Check quota error only if exit_code != 0 or clean_stderr has explicit provider error.
        # Never search the model's successful response body for the word 'quota'.
        is_quota = False
        if exit_code != 0:
            is_quota = bool(re.search(quota_pattern, f"{clean_stderr} {clean_stdout}", re.IGNORECASE))
        elif clean_stderr:
            is_quota = bool(re.search(quota_pattern, clean_stderr, re.IGNORECASE))

        is_denial = bool(re.search(tool_denial_pattern, clean_stderr, re.IGNORECASE))
        if exit_code != 0 and not is_denial:
            is_denial = bool(re.search(tool_denial_pattern, clean_stdout, re.IGNORECASE))

        if exit_code != 0:
            return AntigravityResult(
                status="FAILED",
                exit_code=exit_code,
                duration_seconds=duration,
                error=f"CLI exited with non-zero code {exit_code}: {clean_stderr.strip() or clean_stdout.strip()}",
                raw_stdout=clean_stdout,
                raw_stderr=clean_stderr,
                pid=proc_pid,
                model=chosen_model,
                is_quota_error=is_quota,
                is_tool_denial=is_denial,
            )

        parsed_json = self._parse_json_payload(clean_stdout)
        if parsed_json is None:
            return AntigravityResult(
                status="FAILED",
                exit_code=exit_code,
                duration_seconds=duration,
                error="Malformed JSON output received from Antigravity CLI",
                raw_stdout=clean_stdout,
                raw_stderr=clean_stderr,
                pid=proc_pid,
                model=chosen_model,
                is_quota_error=is_quota,
                is_tool_denial=is_denial,
            )

        res_status = parsed_json.get("status", "SUCCESS")
        cid = parsed_json.get("conversation_id", conversation_id)
        response_text = parsed_json.get("response")
        num_turns = parsed_json.get("num_turns", 1)
        usage = parsed_json.get("usage", {})
        err_msg = parsed_json.get("error")

        if res_status != "SUCCESS" and err_msg:
            if re.search(quota_pattern, str(err_msg), re.IGNORECASE):
                is_quota = True

        if response_text and re.search(tool_denial_pattern, str(response_text), re.IGNORECASE):
            is_denial = True

        final_status = "SUCCESS" if (res_status == "SUCCESS" and not is_denial and not is_quota) else "FAILED"
        final_error = "Tool/permission denial detected in CLI output." if is_denial else (
            "Model quota exhausted." if is_quota else parsed_json.get("error")
        )

        return AntigravityResult(
            status=final_status,
            exit_code=exit_code,
            duration_seconds=duration,
            conversation_id=cid,
            response=response_text,
            num_turns=num_turns,
            usage=usage,
            error=final_error,
            raw_stdout=clean_stdout,
            raw_stderr=clean_stderr,
            pid=proc_pid,
            model=chosen_model,
            is_quota_error=is_quota,
            is_tool_denial=is_denial,
        )

    @staticmethod
    def _parse_json_payload(stdout_text: str) -> Optional[Dict[str, Any]]:
        """Extract and parse JSON object from CLI stdout."""
        text = stdout_text.strip()
        if not text:
            return None
        # Attempt direct JSON parse
        try:
            val = json.loads(text)
            if isinstance(val, dict):
                return val
        except Exception:
            pass

        # Attempt to find JSON between outermost braces
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                candidate = text[start : end + 1]
                val = json.loads(candidate)
                if isinstance(val, dict):
                    return val
            except Exception:
                pass
        return None
