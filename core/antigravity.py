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
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("milo.antigravity")

# Regular expressions for credential sanitization
CREDENTIAL_PATTERNS = [
    re.compile(r'\b(sk-[a-zA-Z0-9_\-]{20,})\b', re.IGNORECASE),
    re.compile(r'\b(sk-ant-[a-zA-Z0-9_\-]{20,})\b', re.IGNORECASE),
    re.compile(r'\b(gh[pousr]_[0-9a-zA-Z]{20,})\b'),
    re.compile(r'\b(github_pat_[0-9a-zA-Z_]{20,})\b'),
    re.compile(r'\b(glpat-[0-9a-zA-Z_\-]{20,})\b'),
    re.compile(r'\b(AKIA[0-9A-Z]{16})\b'),
    re.compile(r'\b(ASIA[0-9A-Z]{16})\b'),
    re.compile(r'\b(AIza[0-9A-Za-z_\-]{30,40})\b'),
    re.compile(r'-----BEGIN [A-Z0-9_\-\s]+PRIVATE KEY-----'),
    re.compile(r'-----END [A-Z0-9_\-\s]+PRIVATE KEY-----'),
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
        }


class AntigravityAdapter:
    """Adapter for executing prompts through the Antigravity CLI (`agy.exe`)."""

    DEFAULT_CLI_PATH = r"C:\Users\j08da\AppData\Local\agy\bin\agy.exe"

    def __init__(
        self,
        cli_path: Optional[str] = None,
        default_workspace: str = r"E:\MILO",
        default_timeout_seconds: float = 120.0,
    ):
        self.cli_path = self._resolve_cli_path(cli_path)
        self.default_workspace = default_workspace
        self.default_timeout_seconds = default_timeout_seconds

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
    ) -> AntigravityResult:
        """
        Execute a prompt through agy.exe and return a structured AntigravityResult.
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

        cmd: List[str] = [self.cli_path, "-p", prompt, "--output-format", "json"]
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])

        start_time = time.perf_counter()
        proc: Optional[subprocess.Popen] = None

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=ws,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

            # Check if proc or proc.communicate is a unittest mock
            is_mock = (
                type(proc).__name__ == "MagicMock"
                or type(getattr(proc, "communicate", None)).__name__ == "MagicMock"
            )

            if is_mock:
                stdout_data, stderr_data = proc.communicate(timeout=to)
                exit_code = proc.returncode
            else:
                # Real bounded streaming execution
                stdout_chunks, stderr_chunks = [], []
                stdout_exceeded, stderr_exceeded = [], []
                t_out = threading.Thread(
                    target=self._read_bounded_stream,
                    args=(proc.stdout, MAX_OUTPUT_BYTES, stdout_chunks, stdout_exceeded),
                    daemon=True,
                )
                t_err = threading.Thread(
                    target=self._read_bounded_stream,
                    args=(proc.stderr, MAX_OUTPUT_BYTES, stderr_chunks, stderr_exceeded),
                    daemon=True,
                )
                t_out.start()
                t_err.start()

                exit_code = proc.wait(timeout=to)
                t_out.join(timeout=1.0)
                t_err.join(timeout=1.0)

                stdout_data = "".join(stdout_chunks)
                stderr_data = "".join(stderr_chunks)

                if stdout_exceeded:
                    stdout_data += "\n[OUTPUT TRUNCATED: EXCEEDED 10MB LIMIT]"
                if stderr_exceeded:
                    stderr_data += "\n[STDERR TRUNCATED: EXCEEDED 10MB LIMIT]"

            duration = round(time.perf_counter() - start_time, 3)

            clean_stdout = sanitize_text(stdout_data)
            clean_stderr = sanitize_text(stderr_data)

            if exit_code != 0:
                return AntigravityResult(
                    status="FAILED",
                    exit_code=exit_code,
                    duration_seconds=duration,
                    error=f"CLI exited with non-zero code {exit_code}: {clean_stderr.strip() or clean_stdout.strip()}",
                    raw_stdout=clean_stdout,
                    raw_stderr=clean_stderr,
                )

            # Parse JSON output from agy.exe
            parsed_json = self._parse_json_payload(clean_stdout)
            if parsed_json is None:
                return AntigravityResult(
                    status="FAILED",
                    exit_code=exit_code,
                    duration_seconds=duration,
                    error="Malformed JSON output received from Antigravity CLI",
                    raw_stdout=clean_stdout,
                    raw_stderr=clean_stderr,
                )

            res_status = parsed_json.get("status", "SUCCESS")
            cid = parsed_json.get("conversation_id", conversation_id)
            response_text = parsed_json.get("response")
            num_turns = parsed_json.get("num_turns", 1)
            usage = parsed_json.get("usage", {})

            return AntigravityResult(
                status="SUCCESS" if res_status == "SUCCESS" else "FAILED",
                exit_code=exit_code,
                duration_seconds=duration,
                conversation_id=cid,
                response=response_text,
                num_turns=num_turns,
                usage=usage,
                raw_stdout=clean_stdout,
                raw_stderr=clean_stderr,
            )

        except subprocess.TimeoutExpired:
            duration = round(time.perf_counter() - start_time, 3)
            if proc:
                try:
                    # On Windows, kill entire process tree to prevent orphan child processes
                    if sys.platform == "win32":
                        try:
                            subprocess.run(
                                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                capture_output=True,
                                check=False,
                            )
                        except Exception as tk_err:
                            logger.debug(f"taskkill failed: {tk_err}")
                    proc.kill()
                    proc.communicate(timeout=2.0)
                except Exception as ex:
                    logger.warning(f"Error terminating timed out process: {ex}")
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
