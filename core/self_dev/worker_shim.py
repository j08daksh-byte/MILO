"""
MILO Core Self-Development — Detached Worker Shim (M6).

Runs an approved external worker command in its own OS process group,
independent of the supervising Python process lifetime:
- Records verified OS process identity (pid, creation_filetime) in WorkerJobRegistry
- Emits periodic low-cost heartbeats while running
- Enforces timeout termination via OS process-tree cleanup
- Writes a SHA-256-sealed durable completion receipt atomically on completion/failure
- Cleans up session-only --settings override files safely in finally
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

DEV_ROOT = Path(__file__).resolve().parent.parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.antigravity import AntigravityAdapter
from core.self_dev.worker_registry import (
    WorkerJobRegistry,
    WorkerJobState,
    capture_process_identity,
)


def run_worker_spec(spec_path: Path) -> int:
    import json

    spec: Dict[str, Any] = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    invocation_id = spec["invocation_id"]
    run_nonce = spec["run_nonce"]
    milestone_id = spec["milestone_id"]
    subtask_id = spec["subtask_id"]
    worker_type = spec.get("worker_type", "agy_cli")
    execution_policy = spec.get("execution_policy", "READ_ONLY")
    workspace = spec["workspace"]
    cmd = spec["cmd"]
    timeout_seconds = float(spec.get("timeout_seconds") or 120.0)
    chosen_model = spec.get("model")
    conversation_id = spec.get("conversation_id")
    receipt_path = Path(spec["receipt_path"])
    temp_settings_path = spec.get("temp_settings_path")
    agy_log_path = spec.get("agy_log_path")

    registry = WorkerJobRegistry(
        workspace_root=spec.get("workspace_root") or workspace,
        base_dir=spec.get("registry_base_dir"),
    )

    shim_identity = capture_process_identity(os.getpid())
    started_at = datetime.now(timezone.utc).isoformat()
    registry.update_job(
        invocation_id,
        state=WorkerJobState.RUNNING,
        process_identity=shim_identity,
        started_at=started_at,
        last_heartbeat_at=started_at,
        status_evidence=f"Detached worker shim running (pid={shim_identity.get('pid')})",
    )

    stop_hb = threading.Event()

    def _heartbeat_loop() -> None:
        while not stop_hb.wait(timeout=0.5):
            try:
                registry.update_job(
                    invocation_id,
                    last_heartbeat_at=datetime.now(timezone.utc).isoformat(),
                    status_evidence=f"Heartbeat alive (pid={shim_identity.get('pid')})",
                )
            except Exception:
                break

    hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
    hb_thread.start()

    t0 = time.perf_counter()
    adapter = AntigravityAdapter(default_workspace=workspace)
    proc: subprocess.Popen | None = None
    receipt_payload: Dict[str, Any]
    exit_rc = 0

    try:
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            cmd,
            cwd=workspace,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=cflags,
        )
        stdout_data, stderr_data = proc.communicate(timeout=timeout_seconds)
        duration = round(time.perf_counter() - t0, 3)

        if worker_type == "subprocess_raw":
            raw_out = stdout_data or ""
            raw_err = stderr_data or ""
            ok = proc.returncode == 0
            # Parse JSON payload if worker emitted valid JSON, otherwise treat raw stdout cleanly
            parsed = AntigravityAdapter._parse_json_payload(raw_out)
            import re
            is_denial = bool(re.search(r"(permission\s+denied|tool\s+denied)", f"{raw_err} {raw_out}", re.IGNORECASE))
            is_quota = bool(not ok and re.search(r"\b(429|quota|rate\s*limit|resource_exhausted)\b", f"{raw_err} {raw_out}", re.IGNORECASE))
            if parsed is not None:
                raw_st = str(parsed.get("status") or ("SUCCESS" if ok else "FAILED")).upper()
                res_status = "SUCCESS" if raw_st in ("SUCCESS", "PASSED") and ok else raw_st
                response_text = parsed.get("response") or raw_out.strip()
                err_text = parsed.get("error") or (raw_err.strip() if not ok else None)
                usage = parsed.get("usage") or {"usage_source": "zero_model"}
            else:
                res_status = "SUCCESS" if (ok and not is_denial) else "FAILED"
                response_text = raw_out.strip()
                err_text = raw_err.strip() if not ok else None
                usage = {"usage_source": "zero_model"}
            receipt_payload = {
                "invocation_id": invocation_id,
                "run_nonce": run_nonce,
                "milestone_id": milestone_id,
                "subtask_id": subtask_id,
                "worker_type": worker_type,
                "execution_policy": execution_policy,
                "pid": shim_identity.get("pid"),
                "creation_filetime": shim_identity.get("creation_filetime"),
                "status": res_status if (ok and not is_denial) else "FAILED",
                "exit_code": int(proc.returncode),
                "response": response_text,
                "error": err_text,
                "raw_stdout": raw_out,
                "raw_stderr": raw_err,
                "conversation_id": conversation_id,
                "model": chosen_model or "deterministic-subprocess",
                "usage": usage,
                "is_quota_error": is_quota,
                "is_tool_denial": is_denial,
                "duration_seconds": duration,
                "started_at": started_at,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            exit_rc = 0 if (receipt_payload["status"] == "SUCCESS") else 1
        else:
            res = adapter._finalize_process_output(
                stdout_data=stdout_data or "",
                stderr_data=stderr_data or "",
                exit_code=int(proc.returncode),
                duration=duration,
                proc_pid=shim_identity.get("pid"),
                chosen_model=chosen_model,
                conversation_id=conversation_id,
            )
            receipt_payload = {
                "invocation_id": invocation_id,
                "run_nonce": run_nonce,
                "milestone_id": milestone_id,
                "subtask_id": subtask_id,
                "worker_type": worker_type,
                "execution_policy": execution_policy,
                "pid": shim_identity.get("pid"),
                "creation_filetime": shim_identity.get("creation_filetime"),
                "status": res.status,
                "exit_code": res.exit_code,
                "response": res.response,
                "error": res.error,
                "raw_stdout": res.raw_stdout,
                "raw_stderr": res.raw_stderr,
                "conversation_id": res.conversation_id,
                "model": res.model,
                "usage": res.usage or {"usage_source": "unknown"},
                "is_quota_error": res.is_quota_error,
                "is_tool_denial": res.is_tool_denial,
                "duration_seconds": res.duration_seconds,
                "agy_log_path": agy_log_path,
                "started_at": started_at,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            exit_rc = 0 if res.status == "SUCCESS" else 1

    except subprocess.TimeoutExpired:
        duration = round(time.perf_counter() - t0, 3)
        if proc is not None:
            AntigravityAdapter._kill_process_tree(proc)
        receipt_payload = {
            "invocation_id": invocation_id,
            "run_nonce": run_nonce,
            "milestone_id": milestone_id,
            "subtask_id": subtask_id,
            "worker_type": worker_type,
            "execution_policy": execution_policy,
            "pid": shim_identity.get("pid"),
            "creation_filetime": shim_identity.get("creation_filetime"),
            "status": "TIMEOUT",
            "exit_code": -2,
            "response": None,
            "error": f"Worker execution timed out after {timeout_seconds} seconds",
            "raw_stdout": "",
            "raw_stderr": "",
            "conversation_id": conversation_id,
            "model": chosen_model,
            "usage": {"usage_source": "unknown"},
            "is_quota_error": False,
            "is_tool_denial": False,
            "duration_seconds": duration,
            "agy_log_path": agy_log_path,
            "started_at": started_at,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        exit_rc = 2
    except Exception as ex:
        duration = round(time.perf_counter() - t0, 3)
        receipt_payload = {
            "invocation_id": invocation_id,
            "run_nonce": run_nonce,
            "milestone_id": milestone_id,
            "subtask_id": subtask_id,
            "worker_type": worker_type,
            "execution_policy": execution_policy,
            "pid": shim_identity.get("pid"),
            "creation_filetime": shim_identity.get("creation_filetime"),
            "status": "FAILED",
            "exit_code": -3,
            "response": None,
            "error": f"Detached worker shim exception: {ex}",
            "raw_stdout": "",
            "raw_stderr": "",
            "conversation_id": conversation_id,
            "model": chosen_model,
            "usage": {"usage_source": "unknown"},
            "is_quota_error": False,
            "is_tool_denial": False,
            "duration_seconds": duration,
            "agy_log_path": agy_log_path,
            "started_at": started_at,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        exit_rc = 3
    finally:
        stop_hb.set()
        hb_thread.join(timeout=1.0)
        AntigravityAdapter._unlink_quietly(temp_settings_path)

    # Atomic durable receipt written BEFORE updating registry terminal state
    sealed = WorkerJobRegistry.write_receipt(receipt_path, receipt_payload)
    terminal_state = (
        WorkerJobState.COMPLETED
        if sealed["status"] in ("SUCCESS", "PASSED") and sealed["exit_code"] == 0
        else WorkerJobState.FAILED
    )
    try:
        registry.update_job(
            invocation_id,
            state=terminal_state,
            finished_at=sealed["finished_at"],
            last_heartbeat_at=sealed["finished_at"],
            status_evidence=f"Receipt written (status={sealed['status']}, exit_code={sealed['exit_code']})",
            token_usage=sealed.get("usage") or {"usage_source": "unknown"},
            error=sealed.get("error"),
            validation_state="VALID" if terminal_state == WorkerJobState.COMPLETED else "FAILED",
        )
    except Exception:
        pass
    return exit_rc


def main() -> int:
    parser = argparse.ArgumentParser(description="MILO Detached Durable Worker Shim")
    parser.add_argument("--spec", required=True, help="Path to worker spec JSON file")
    args = parser.parse_args()
    return run_worker_spec(Path(args.spec))


if __name__ == "__main__":
    raise SystemExit(main())

