"""
MILO M6/M7 — Bounded Local Supervised Worker Runner.

Processes founder-approved milestones in QUEUED, RUNNING, WAITING_FOR_WORKER,
or RETRYABLE_FAILURE states, collects durable detached worker receipts, emits
deduplicated FounderAttentionQueue status, pauses safely on PAUSED_QUOTA /
AWAITING_APPROVAL / BLOCKED, enforces one active runner instance per workspace,
logs startup/errors cleanly, and exits cleanly without registering OS startup tasks.

Usage:
    py scripts/run_milo_supervised_worker.py --workspace E:\\MILO\\dev_workspaces\\dev_M2_6 --once
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import signal
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.coordinator import MiloCoordinator
from core.council.economy import EconomyMode, TokenQuotaEconomy
from core.council.telemetry import UsageLedger
from core.paths import ACTIVE_WORKSPACE_ROOT
from core.self_dev.attention import AttentionCategory, FounderAttentionQueue
from core.self_dev.gate import SecurityViolationError, cross_process_file_lock
from core.self_dev.supervisor import AutonomousDevSupervisor, MilestoneState
from core.self_dev.worker_registry import RecoveryClassification, WorkerJobState

DEV_ROOT = Path(ACTIVE_WORKSPACE_ROOT).resolve()

RUNNABLE_STATES = {
    MilestoneState.QUEUED,
    MilestoneState.RUNNING,
    MilestoneState.WAITING_FOR_WORKER,
    MilestoneState.RETRYABLE_FAILURE,
    MilestoneState.PAUSED_QUOTA,
}


class RunnerAlreadyActiveError(RuntimeError):
    """Raised when another supervised runner instance already holds the workspace lock."""


def get_process_memory_mb() -> Dict[str, Optional[float]]:
    """Measure current and peak working-set RAM in MB and CPU seconds (Windows / safe fallback)."""
    result: Dict[str, Optional[float]] = {
        "working_set_mb": None,
        "peak_working_set_mb": None,
        "cpu_time_seconds": round(time.process_time(), 4),
    }
    if sys.platform != "win32":
        return result
    try:
        class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.WinDLL("psapi")
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        h_proc = kernel32.GetCurrentProcess()
        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
        if psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
            mb = 1024.0 * 1024.0
            result["working_set_mb"] = round(pmc.WorkingSetSize / mb, 2)
            result["peak_working_set_mb"] = round(pmc.PeakWorkingSetSize / mb, 2)
    except Exception:
        pass
    return result


@contextmanager
def acquire_runner_lock(lock_path: Path) -> Iterator[Path]:
    """
    Acquire an instant non-blocking cross-process OS file lock so at most one
    supervised runner executes per workspace at any instant.
    """
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        if sys.platform == "win32":
            import msvcrt

            class _OVERLAPPED(ctypes.Structure):
                _fields_ = [
                    ("Internal", ctypes.c_void_p),
                    ("InternalHigh", ctypes.c_void_p),
                    ("Offset", ctypes.c_uint32),
                    ("OffsetHigh", ctypes.c_uint32),
                    ("hEvent", ctypes.c_void_p),
                ]

            handle = msvcrt.get_osfhandle(fd)
            ov = _OVERLAPPED()
            # LOCKFILE_FAIL_IMMEDIATELY (0x1) | LOCKFILE_EXCLUSIVE_LOCK (0x2)
            ok = ctypes.windll.kernel32.LockFileEx(handle, 0x00000003, 0, 1, 0, ctypes.byref(ov))
            if not ok:
                raise RunnerAlreadyActiveError(
                    f"Another supervised runner instance already holds lock '{lock_path}'."
                )
            locked = True
        else:
            import fcntl

            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except BlockingIOError as exc:
                raise RunnerAlreadyActiveError(
                    f"Another supervised runner instance already holds lock '{lock_path}'."
                ) from exc

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(
                fd,
                f"pid={os.getpid()} started_at={datetime.now(timezone.utc).isoformat()}\n".encode("utf-8"),
            )
        except Exception:
            pass
        yield lock_path
    finally:
        if locked:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    class _OVERLAPPED(ctypes.Structure):
                        _fields_ = [
                            ("Internal", ctypes.c_void_p),
                            ("InternalHigh", ctypes.c_void_p),
                            ("Offset", ctypes.c_uint32),
                            ("OffsetHigh", ctypes.c_uint32),
                            ("hEvent", ctypes.c_void_p),
                        ]

                    handle = msvcrt.get_osfhandle(fd)
                    ov = _OVERLAPPED()
                    ctypes.windll.kernel32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(ov))
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception:
                pass
        os.close(fd)


def _setup_runner_logger(workspace_root: Path) -> logging.Logger:
    logs_dir = workspace_root / "data" / "worker_jobs" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "supervised_runner.log"
    run_logger = logging.getLogger(f"milo.supervised_runner.{workspace_root}")
    run_logger.setLevel(logging.INFO)
    if not any(isinstance(h, logging.FileHandler) and Path(h.baseFilename) == log_path for h in run_logger.handlers):
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        run_logger.addHandler(fh)
        run_logger.propagate = False
        milo_logger = logging.getLogger("milo")
        if milo_logger.level == logging.NOTSET or milo_logger.level > logging.INFO:
            milo_logger.setLevel(logging.INFO)
        if not any(isinstance(h, logging.FileHandler) and Path(h.baseFilename) == log_path for h in milo_logger.handlers):
            milo_logger.addHandler(fh)
    return run_logger


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp, target)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.015 * (attempt + 1))
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def runner_control_path(workspace_root: Path) -> Path:
    return (Path(workspace_root).resolve() / "data" / "worker_jobs" / "runner_control.json").resolve()


def runner_health_path(workspace_root: Path) -> Path:
    return (Path(workspace_root).resolve() / "data" / "worker_jobs" / "runner_health.json").resolve()


def read_runner_control(workspace_root: Path) -> Dict[str, Any]:
    path = runner_control_path(workspace_root)
    default_state: Dict[str, Any] = {
        "paused": False,
        "stop_requested": False,
        "stopped_by_founder": False,
        "reason": None,
        "updated_at": None,
    }
    if not path.exists():
        return default_state
    lock = path.with_suffix(".lock")
    with cross_process_file_lock(lock):
        if not path.exists():
            return default_state
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                default_state.update(data)
        except Exception:
            pass
    return default_state


def write_runner_control(
    workspace_root: Path,
    *,
    paused: Optional[bool] = None,
    stop_requested: Optional[bool] = None,
    stopped_by_founder: Optional[bool] = None,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    path = runner_control_path(workspace_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    with cross_process_file_lock(lock):
        state: Dict[str, Any] = {
            "paused": False,
            "stop_requested": False,
            "stopped_by_founder": False,
            "reason": None,
            "updated_at": None,
        }
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    state.update(loaded)
            except Exception:
                pass
        if paused is not None:
            state["paused"] = bool(paused)
        if stop_requested is not None:
            state["stop_requested"] = bool(stop_requested)
        if stopped_by_founder is not None:
            state["stopped_by_founder"] = bool(stopped_by_founder)
        if reason is not None:
            state["reason"] = reason
        elif (paused is False and stop_requested is False and stopped_by_founder is False) or (
            stop_requested is False and not state.get("stopped_by_founder") and not state.get("paused")
        ):
            state["reason"] = None
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        _atomic_write_json(path, state)
        return state


def evaluate_auto_dispatch_eligibility(manifest_path: Path, milestone: Any) -> tuple[bool, Optional[str]]:
    """
    Strictly reject historical, expired, test-only, or ambiguously approved milestones
    before autonomous background dispatch.
    """
    try:
        raw = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"Unreadable milestone manifest JSON: {exc}"
    if not isinstance(raw, dict):
        return False, "Milestone manifest root must be a JSON object."

    if raw.get("approved") is not True:
        return False, f"Ambiguous or unapproved milestone manifest (approved={raw.get('approved')!r})."
    if bool(raw.get("historical", False)) or bool(raw.get("archived", False)):
        return False, "Milestone marked historical/archived; auto-dispatch refused."
    if bool(raw.get("test_only", False)):
        return False, "Milestone marked test_only=True; auto-dispatch refused."

    expires_at = raw.get("expires_at")
    if isinstance(expires_at, str) and expires_at.strip():
        try:
            exp_dt = datetime.fromisoformat(expires_at.strip().replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if exp_dt <= datetime.now(timezone.utc):
                return False, f"Milestone expired at {expires_at}; auto-dispatch refused."
        except Exception as exc:
            return False, f"Invalid expires_at timestamp '{expires_at}': {exc}"

    if not getattr(milestone, "subtasks", None):
        return False, "Milestone contains zero subtasks; auto-dispatch refused."
    return True, None


def read_runner_health(workspace_root: Path) -> Optional[Dict[str, Any]]:
    path = runner_health_path(workspace_root)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def set_below_normal_priority() -> bool:
    """Lower current process CPU scheduling priority so desktop focus is preserved."""
    if sys.platform != "win32":
        return False
    try:
        below_normal_priority_class = 0x00004000
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass.restype = ctypes.c_int
        return bool(kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), below_normal_priority_class))
    except Exception:
        return False


def detect_sleep_wake_gap(
    wall_delta_seconds: float,
    mono_delta_seconds: float,
    threshold_seconds: float = 15.0,
) -> Optional[float]:
    """
    Detect host sleep/hibernation gaps by comparing wall-clock delta vs monotonic delta.
    Returns elapsed sleep gap in seconds if threshold is exceeded, else None.
    """
    gap = float(wall_delta_seconds) - float(mono_delta_seconds)
    if gap >= float(threshold_seconds):
        return round(gap, 2)
    return None


def reconcile_stale_worker_jobs(
    coordinator: MiloCoordinator,
    supervisor: AutonomousDevSupervisor,
    attention_queue: FounderAttentionQueue,
    run_logger: logging.Logger,
) -> Dict[str, Any]:
    """
    Reconcile interrupted or stale durable worker jobs cleanly across restarts and wakeups.

    - Live jobs within timeout (CASE_C_ACTIVE_WORKER) are preserved untouched.
    - Jobs owned by runnable, founder-approved milestones are left for `run_milestone()`
      to collect cleanly through normal durable recovery.
    - Orphaned or dead non-runnable jobs are collected safely via `collect_durable_worker()`
      and surfaced as deduplicated FounderAttentionQueue items if manual review is needed.
    """
    reconciled = 0
    active_count = 0
    blocked_ids: List[str] = []

    jobs = coordinator.worker_job_registry.list_jobs()
    for job in jobs:
        if job.state not in (WorkerJobState.DISPATCHING, WorkerJobState.RUNNING):
            continue
        cls, _receipt, detail = coordinator.worker_job_registry.classify_recovery(job.invocation_id)
        if cls == RecoveryClassification.CASE_C_ACTIVE_WORKER:
            active_count += 1
            continue

        manifest_runnable = False
        try:
            ms = supervisor.load_milestone(job.milestone_id)
            manifest_runnable = bool(ms.approved and ms.state in RUNNABLE_STATES)
        except Exception:
            manifest_runnable = False

        if manifest_runnable:
            continue

        try:
            if coordinator.task_store.get_task(job.invocation_id) is not None:
                _, updated_job, recovery_cls = coordinator.collect_durable_worker(
                    job.invocation_id,
                    max_wait_seconds=0.05,
                )
            else:
                recovery_cls = cls
                target_state = (
                    WorkerJobState.UNKNOWN_OUTCOME
                    if (job.consequential or cls == RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME)
                    else WorkerJobState.INTERRUPTED
                )
                updated_job = coordinator.worker_job_registry.update_job(
                    job.invocation_id,
                    state=target_state,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                    validation_state="AMBIGUOUS" if target_state == WorkerJobState.UNKNOWN_OUTCOME else "MISSING",
                    error=detail,
                    retry_eligible=(target_state == WorkerJobState.INTERRUPTED),
                    recovery_classification=cls.value,
                    status_evidence=detail,
                )
            reconciled += 1
            run_logger.info(
                f"Reconciled orphaned durable worker job '{job.invocation_id}' "
                f"-> state={updated_job.state.value}, classification={recovery_cls.value}"
            )
            if recovery_cls in (
                RecoveryClassification.CASE_D_DEAD_NO_RECEIPT,
                RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME,
            ):
                blocked_ids.append(job.invocation_id)
                attention_queue.raise_item(
                    category=AttentionCategory.TASK_BLOCKED,
                    milestone_id=job.milestone_id,
                    subtask_id=job.subtask_id,
                    reason=f"Stale worker job '{job.invocation_id}' reconciled cleanly ({recovery_cls.value}): {detail}",
                    required_action="Inspect worker receipt/registry state before re-running.",
                    evidence_path=str(coordinator.worker_job_registry.job_path(job.invocation_id)),
                )
        except Exception as rec_err:
            run_logger.warning(f"Failed reconciling stale worker job '{job.invocation_id}': {rec_err}")

    return {
        "reconciled": reconciled,
        "active_workers": active_count,
        "blocked_invocations": blocked_ids,
    }


def _has_valid_activation_authorization(ws: Path) -> tuple[bool, str]:
    """Read-only check whether a non-expired, approved local activation authorization exists (never consumes nonce)."""
    auth_file = ws / "data" / "activation" / "founder_authorization.json"
    if not auth_file.exists():
        return False, "MISSING_FOUNDER_AUTHORIZATION"
    try:
        rec = json.loads(auth_file.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"MALFORMED_FOUNDER_AUTHORIZATION:{exc}"
    if not isinstance(rec, dict) or rec.get("founder_approved") is not True:
        return False, "FOUNDER_AUTHORIZATION_NOT_APPROVED"
    if rec.get("authorized_by") != "j08daksh-byte" or rec.get("founder_identity") != "j08daksh-byte":
        return False, "FOUNDER_IDENTITY_MISMATCH"
    if float(rec.get("max_spend_usd", 0.0)) > 0.0 or rec.get("auto_promote") is not False:
        return False, "INVALID_SPEND_OR_PROMOTE_POLICY"
    nonce = str(rec.get("nonce") or "").strip()
    if len(nonce) < 16:
        return False, "MISSING_VALID_NONCE"
    exp_raw = str(rec.get("expires_at") or "").strip()
    if not exp_raw:
        return False, "MISSING_EXPIRES_AT"
    try:
        exp_dt = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) >= exp_dt:
            return False, f"AUTHORIZATION_EXPIRED:{exp_raw}"
    except Exception as exc:
        return False, f"INVALID_EXPIRES_AT:{exc}"
    return True, "VALID_ACTIVATION_AUTHORIZATION"


def _count_unresolved_holds(ws: Path) -> int:
    """Count persisted UNCERTAIN_SPEND_HELD reservations without modifying or resetting them."""
    res_file = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    if not res_file.exists():
        return 0
    try:
        raw = json.loads(res_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return sum(
                1 for v in raw.values()
                if isinstance(v, dict) and v.get("status") == "UNCERTAIN_SPEND_HELD"
            )
    except Exception:
        pass
    return 0


def _inspect_resource_bounds(
    ws: Path,
    max_memory_mb: Optional[float],
    min_free_disk_gb: Optional[float],
) -> tuple[bool, str, Dict[str, Any]]:
    """Enforce working-set RAM and free-disk ceilings to protect laptop responsiveness."""
    import shutil as _shutil

    mem = get_process_memory_mb()
    cur_ws = mem.get("working_set_mb")
    try:
        free_gb = round(_shutil.disk_usage(ws).free / (1024.0 ** 3), 2)
    except Exception:
        free_gb = None

    if max_memory_mb is not None and cur_ws is not None and float(cur_ws) > float(max_memory_mb):
        return False, f"RAM_LIMIT_EXCEEDED:{cur_ws}>{max_memory_mb}", {"working_set_mb": cur_ws, "free_disk_gb": free_gb}
    if min_free_disk_gb is not None and free_gb is not None and float(free_gb) < float(min_free_disk_gb):
        return False, f"DISK_SPACE_LOW:{free_gb}<{min_free_disk_gb}", {"working_set_mb": cur_ws, "free_disk_gb": free_gb}
    return True, "RESOURCES_WITHIN_BOUNDS", {"working_set_mb": cur_ws, "free_disk_gb": free_gb}


def run_bounded_pass(
    workspace_root: Path,
    milestone_id: Optional[str] = None,
    max_cycles: Optional[int] = 1,
    poll_interval_seconds: float = 2.0,
    enforce_singleton: bool = True,
    economy: Optional[TokenQuotaEconomy] = None,
    resident: bool = False,
    max_runtime_seconds: Optional[float] = None,
    apply_below_normal_priority: bool = False,
    clear_stale_stop: bool = False,
    inbox_only: bool = False,
    execute_one_authorized: bool = False,
    max_memory_mb: Optional[float] = None,
    min_free_disk_gb: Optional[float] = 1.0,
    require_valid_activation_for_unrestricted: bool = True,
) -> Dict[str, object]:
    """
    Execute bounded (`--once` / `--max-cycles`) or resident (`--resident`) supervision passes
    across runnable approved milestones.

    Zero busy loops and zero LLM tokens spent while idle, paused, or blocked on approvals.
    """
    t0 = time.perf_counter()
    started_at_iso = datetime.now(timezone.utc).isoformat()
    ws = Path(workspace_root).resolve()
    run_logger = _setup_runner_logger(ws)
    lock_path = ws / "data" / "worker_jobs" / "supervised_runner.lock"

    def _run_unlocked() -> Dict[str, object]:
        signal_stop = False

        def _on_signal(_signum, _frame) -> None:
            nonlocal signal_stop
            signal_stop = True
            run_logger.info("Received shutdown signal; finishing safely after current boundary.")

        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, _on_signal)
                except Exception:
                    pass

        if apply_below_normal_priority or resident:
            if set_below_normal_priority():
                run_logger.info("Applied BELOW_NORMAL process priority for background runner.")

        ctrl_init = read_runner_control(ws)
        auth_ok_init, auth_gate_reason = _has_valid_activation_authorization(ws)
        effective_inbox_only = bool(inbox_only) or (
            bool(require_valid_activation_for_unrestricted) and not auth_ok_init
        )
        autodev_one_shot_done = False
        autodev_one_shot_result: Optional[Dict[str, Any]] = None
        paused_resource_limit = False
        resource_limit_reason: Optional[str] = None
        if clear_stale_stop and not ctrl_init.get("stopped_by_founder"):
            if ctrl_init.get("stop_requested"):
                ctrl_init = write_runner_control(ws, stop_requested=False)
                run_logger.info(
                    "Cleared stale crash-recovery stop_requested flag on runner startup (--clear-stale-stop)."
                )
        elif clear_stale_stop and ctrl_init.get("stopped_by_founder"):
            run_logger.info(
                "Preserving intentional founder STOP kill-switch (stopped_by_founder=True) despite --clear-stale-stop."
            )

        ledger = UsageLedger(ledger_path=str(ws / "data" / "council_usage_ledger.jsonl"))
        econ = economy or TokenQuotaEconomy(ledger=ledger)
        queue = FounderAttentionQueue(workspace_root=str(ws), enable_windows_toast=False)
        coordinator = MiloCoordinator(workspace_root=str(ws), economy=econ)
        supervisor = AutonomousDevSupervisor(
            workspace_root=str(ws),
            coordinator=coordinator,
            economy=econ,
            attention_queue=queue,
        )

        processed: List[Dict[str, str]] = []
        errors: List[str] = []
        cycles_run = 0

        soak_tracker = None
        try:
            from core.self_dev.soak_tracker import SoakRunTracker
            soak_tracker = SoakRunTracker(workspace_root=ws)
        except Exception as st_err:
            run_logger.debug(f"Soak tracker init warning: {st_err}")
        paused_quota = False
        paused_by_control = bool(ctrl_init.get("paused", False))
        stopped_by_control = bool(ctrl_init.get("stopped_by_founder", False))
        stopped_by_founder = bool(ctrl_init.get("stopped_by_founder", False))
        sleep_wake_gap_count = 0
        last_sleep_wake_gap_seconds: Optional[float] = None
        stale_jobs_reconciled = 0
        active_milestone_id: Optional[str] = None
        peak_working_set_mb: Optional[float] = None
        cycle_limit = max_cycles if resident else max(1, max_cycles or 1)

        def _publish_health(state_label: str, ctrl: Optional[Dict[str, Any]] = None) -> None:
            nonlocal peak_working_set_mb
            mem = get_process_memory_mb()
            cur_ws = mem.get("working_set_mb")
            if mem.get("peak_working_set_mb") is not None:
                peak_working_set_mb = mem.get("peak_working_set_mb")
            elif cur_ws is not None:
                peak_working_set_mb = max(peak_working_set_mb or 0.0, cur_ws)
            ctrl_data = ctrl if ctrl is not None else read_runner_control(ws)
            payload = {
                "pid": os.getpid(),
                "state": state_label,
                "resident": resident,
                "workspace_root": str(ws),
                "cycles_run": cycles_run,
                "processed_count": len(processed),
                "active_milestone_id": active_milestone_id,
                "paused": bool(ctrl_data.get("paused", False)),
                "stop_requested": bool(ctrl_data.get("stop_requested", False)),
                "stopped_by_founder": bool(ctrl_data.get("stopped_by_founder", False)),
                "control_reason": ctrl_data.get("reason"),
                "paused_quota": paused_quota,
                "paused_resource_limit": paused_resource_limit,
                "resource_limit_reason": resource_limit_reason,
                "restricted_mode": effective_inbox_only,
                "auth_gate_reason": auth_gate_reason,
                "unresolved_holds_count": _count_unresolved_holds(ws),
                "economy_mode": econ.get_mode().value,
                "sleep_wake_gap_count": sleep_wake_gap_count,
                "last_sleep_wake_gap_seconds": last_sleep_wake_gap_seconds,
                "stale_jobs_reconciled": stale_jobs_reconciled,
                "working_set_mb": cur_ws,
                "peak_working_set_mb": peak_working_set_mb,
                "cpu_time_seconds": mem.get("cpu_time_seconds"),
                "started_at": started_at_iso,
                "last_heartbeat_at": datetime.now(timezone.utc).isoformat(),
                "uptime_seconds": round(time.perf_counter() - t0, 2),
            }
            try:
                _atomic_write_json(runner_health_path(ws), payload)
            except Exception as health_err:
                run_logger.debug(f"Health status write warning: {health_err}")

            if soak_tracker:
                try:
                    soak_state = soak_tracker.record_cycle_heartbeat(
                        active_state=state_label,
                        working_set_mb=cur_ws,
                        peak_working_set_mb=peak_working_set_mb,
                        cpu_time_seconds=mem.get("cpu_time_seconds"),
                        sleep_wake_gap_count=sleep_wake_gap_count,
                        last_sleep_wake_gap_seconds=last_sleep_wake_gap_seconds,
                        stale_jobs_reconciled=stale_jobs_reconciled,
                        cycle_interval_seconds=poll_interval_seconds,
                    )
                    if soak_state and soak_state.completed and not soak_state.final_receipt_posted:
                        try:
                            from core.self_dev.github_inbox import GitHubInboxManager
                            from core.self_dev.mission_queue import MissionQueueManager
                            gh_mgr = GitHubInboxManager(workspace_root=ws)
                            mq_mgr = MissionQueueManager(workspace_root=ws)
                            final_rep = soak_tracker.build_soak_progress_report(soak_state, mq_mgr.load_queue())
                            res = gh_mgr.client.post_comment(gh_mgr.repo, soak_state.issue_number, final_rep)
                            soak_state.final_receipt_posted = True
                            soak_state.final_comment_id = res.get("id")
                            soak_tracker.save_state(soak_state)
                            run_logger.info(
                                f"Soak Run '{soak_state.run_id}': Final 8-hour acceptance report posted to GitHub (comment #{res.get('id')})."
                            )
                        except Exception as post_err:
                            run_logger.warning(f"Failed posting final soak report to GitHub: {post_err}")
                except Exception as soak_err:
                    run_logger.debug(f"Soak tracker cycle error: {soak_err}")

        def _sleep_responsive(seconds: float) -> None:
            nonlocal sleep_wake_gap_count, last_sleep_wake_gap_seconds, stopped_by_control, stopped_by_founder, stale_jobs_reconciled
            remaining = max(0.1, float(seconds))
            deadline = time.monotonic() + remaining
            while remaining > 0.0 and not signal_stop:
                if max_runtime_seconds is not None and (time.perf_counter() - t0) >= max_runtime_seconds:
                    break
                ctrl_now = read_runner_control(ws)
                if ctrl_now.get("stop_requested") or ctrl_now.get("stopped_by_founder"):
                    stopped_by_control = True
                    stopped_by_founder = bool(ctrl_now.get("stopped_by_founder", False))
                    break
                step = min(0.5, remaining)
                prev_wall = time.time()
                prev_mono = time.monotonic()
                time.sleep(step)
                wall_delta = time.time() - prev_wall
                mono_delta = time.monotonic() - prev_mono
                gap = detect_sleep_wake_gap(wall_delta, mono_delta)
                if gap is not None:
                    sleep_wake_gap_count += 1
                    last_sleep_wake_gap_seconds = gap
                    run_logger.warning(
                        f"Detected host sleep/wake gap of {gap}s; reconciling stale durable worker jobs."
                    )
                    rec_summary = reconcile_stale_worker_jobs(coordinator, supervisor, queue, run_logger)
                    stale_jobs_reconciled += int(rec_summary.get("reconciled", 0))
                    _publish_health("RECOVERING_FROM_SLEEP")
                    break
                remaining = deadline - time.monotonic()

        if stopped_by_founder:
            run_logger.info(
                "Intentional founder STOP kill-switch active (stopped_by_founder=True); "
                "exiting cleanly without resurrection until 'milo_control.py resume'."
            )
            _publish_health("STOPPED", ctrl_init)
            mem = get_process_memory_mb()
            return {
                "cycles_run": 0,
                "processed": [],
                "errors": [],
                "paused_quota": False,
                "paused_by_control": paused_by_control,
                "stopped_by_control": True,
                "stopped_by_founder": True,
                "skipped_concurrent_instance": False,
                "attention_summary": queue.format_status_report(),
                "stopped_gracefully": True,
                "signal_interrupted": False,
                "sleep_wake_gap_count": 0,
                "stale_jobs_reconciled": 0,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "memory_mb": mem,
                "restricted_mode": True,
            }

        _publish_health("STARTING", ctrl_init)
        startup_rec = reconcile_stale_worker_jobs(coordinator, supervisor, queue, run_logger)
        stale_jobs_reconciled += int(startup_rec.get("reconciled", 0))

        # Reconcile dependent background services upon startup
        try:
            from scripts.milo_service_manager import reconcile_dependent_services
            reconcile_dependent_services(ws)
        except Exception as svc_init_err:
            run_logger.warning(f"Error during startup service reconciliation: {svc_init_err}")

        prev_economy_mode: Optional[EconomyMode] = None
        last_gh_poll_monotonic: float = 0.0
        gh_poll_interval: float = 30.0
        last_svc_reconcile_monotonic: float = 0.0
        svc_reconcile_interval: float = 30.0

        while True:
            ctrl = read_runner_control(ws)
            if signal_stop:
                break
            if ctrl.get("stop_requested") or ctrl.get("stopped_by_founder"):
                stopped_by_control = True
                stopped_by_founder = bool(ctrl.get("stopped_by_founder", False))
                run_logger.info("Control stop observed; shutting down cleanly.")
                break
            if max_runtime_seconds is not None and (time.perf_counter() - t0) >= max_runtime_seconds:
                run_logger.info("Reached max_runtime_seconds bound; exiting cleanly.")
                break
            if cycle_limit is not None and cycles_run >= cycle_limit:
                break

            cycles_run += 1
            active_milestone_id = None

            if ctrl.get("paused"):
                paused_by_control = True
                _publish_health("PAUSED", ctrl)
                if not resident:
                    break
                _sleep_responsive(poll_interval_seconds)
                continue

            # Preserve restricted resident mode unless valid activation authorization exists (and hasn't expired)
            if require_valid_activation_for_unrestricted and not autodev_one_shot_done:
                auth_ok_now, auth_gate_reason = _has_valid_activation_authorization(ws)
                if not auth_ok_now:
                    effective_inbox_only = True

            # Resource watchdog check: avoid burning CPU/RAM/disk if bounds exceeded
            res_ok, res_reason, _res_info = _inspect_resource_bounds(ws, max_memory_mb, min_free_disk_gb)
            if not res_ok:
                paused_resource_limit = True
                resource_limit_reason = res_reason
                run_logger.warning(f"Resource watchdog paused unattended work cleanly: {res_reason}")
                _publish_health("PAUSED_RESOURCE_LIMIT", ctrl)
                if not resident:
                    break
                _sleep_responsive(poll_interval_seconds)
                continue
            paused_resource_limit = False
            resource_limit_reason = None

            paused_by_control = False
            manifests = sorted(supervisor.state_dir.glob("*.json"))
            current_econ_mode = econ.get_mode()

            if current_econ_mode != prev_economy_mode:
                if current_econ_mode == EconomyMode.PAUSED_QUOTA:
                    run_logger.warning(
                        "EconomyMode transitioned to PAUSED_QUOTA; pausing model-dependent tasks safely while permitting deterministic execution."
                    )
                elif prev_economy_mode == EconomyMode.PAUSED_QUOTA:
                    run_logger.info(
                        f"Economy recovered from PAUSED_QUOTA to {current_econ_mode.value}; model task execution resumed."
                    )
                prev_economy_mode = current_econ_mode

            is_economy_paused = (current_econ_mode == EconomyMode.PAUSED_QUOTA)
            paused_quota = is_economy_paused
            any_progressed = False

            # M18: Daily Mission Briefing (Once-daily scheduled local synthesis)
            today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            try:
                from core.briefing.mission_briefing import BriefingManager
                bm = BriefingManager(workspace_root=ws)
                if not bm.has_scheduled_briefing_for_date(today_utc):
                    run_logger.info(f"Generating scheduled daily mission briefing for {today_utc}...")
                    scheduled_briefing = bm.generate_briefing(generation_type="SCHEDULED", target_date=today_utc)
                    run_logger.info(f"Generated scheduled daily mission briefing: {scheduled_briefing.briefing_id}")
            except Exception as briefing_err:
                run_logger.warning(f"Error during daily briefing generation: {briefing_err}")

            # Phase 1: Safe GitHub Issue Inbox Adapter (Poll remote tasks)
            if (time.monotonic() - last_gh_poll_monotonic) >= gh_poll_interval:
                last_gh_poll_monotonic = time.monotonic()
                try:
                    from core.self_dev.github_inbox import GitHubInboxManager
                    gh_inbox = GitHubInboxManager(workspace_root=ws)
                    gh_res = gh_inbox.poll_and_execute_once()
                    if gh_res.get("executed_count", 0) > 0:
                        run_logger.info(
                            f"GitHub Inbox executed {gh_res['executed_count']} tasks: {gh_res.get('executed')}"
                        )
                    from core.business.autonomous_orchestrator import tick_authorized_business_workflows
                    biz_outcomes = tick_authorized_business_workflows(ws, max_steps_per_tick=1)
                    if biz_outcomes:
                        run_logger.info(f"Supervisor business workflow tick: {biz_outcomes}")
                    from core.self_dev.proactive_heartbeat import ProactiveHeartbeatEngine
                    hb_res = ProactiveHeartbeatEngine(ws).evaluate_due_rules()
                    if hb_res.get("executed_count", 0) > 0:
                        run_logger.info(f"Proactive heartbeat evaluated {hb_res['executed_count']} rule(s)")
                    from core.business.creator_pipeline import AgentOrchestrator
                    auto_tick = AgentOrchestrator(ws).tick_outreach_auto_loop()
                    if auto_tick.get("ticked_count", 0) > 0:
                        run_logger.info(f"Outreach auto-loop tick: {auto_tick}")
                except Exception as gh_err:
                    run_logger.warning(f"Error during GitHub Inbox polling: {gh_err}")

            # Phase 1a: Dependent Background Services Reconciliation
            if (time.monotonic() - last_svc_reconcile_monotonic) >= svc_reconcile_interval:
                last_svc_reconcile_monotonic = time.monotonic()
                try:
                    from scripts.milo_service_manager import reconcile_dependent_services
                    svc_rec = reconcile_dependent_services(ws)
                    for s_name in ("bridge", "control_room"):
                        s_info = svc_rec.get(s_name, {})
                        if s_info.get("action") == "RESTARTED":
                            run_logger.info(
                                f"Supervisor recovered failed dependent service '{s_name}': {s_info.get('status')}"
                            )
                except Exception as svc_err:
                    run_logger.warning(f"Error during dependent service reconciliation: {svc_err}")

            # Phase 1a-autodev: Single-shot authorized self-dev execution, latching back to restricted --inbox-only at termination
            if execute_one_authorized and not autodev_one_shot_done and not effective_inbox_only:
                mode_state_path = ws / "data" / "autonomous_dev" / "supervisor_mode_state.json"
                mode_state_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    from core.self_dev.genuine_ai_executor import GenuineAIExecutor

                    auth_file = ws / "data" / "activation" / "founder_authorization.json"
                    if not auth_file.exists():
                        raise RuntimeError(f"Missing verified local authorization '{auth_file}'.")
                    auth_data = json.loads(auth_file.read_text(encoding="utf-8"))
                    bound_objs = list(auth_data.get("approved_objective_ids") or [])
                    if len(bound_objs) != 1:
                        raise RuntimeError(f"Single-objective execution requires exactly 1 bound objective, got {bound_objs}.")
                    ex = GenuineAIExecutor(workspace_root=ws, mock_provider=False, max_spend_usd=0.0, max_coding_calls=1)
                    autodev_one_shot_result = ex.execute_campaign_sequence(
                        start_objective_id=bound_objs[0],
                        author="j08daksh-byte",
                        max_objectives=1,
                        campaign_id=str(auth_data.get("campaign_id") or "MILO-AUTODEV-SINGLE-01"),
                        auto_select=False,
                        emit_terminal_report=True,
                    )
                    any_progressed = True
                    # Publish consolidated single-objective receipt to GitHub Issue #3 when reachable
                    try:
                        from core.self_dev.github_inbox import GitHubInboxManager
                        gh_mgr = GitHubInboxManager(workspace_root=ws)
                        rcpt_summary = (
                            f"### MILO Resident Single-Objective Execution Receipt (`{bound_objs[0]}`)\n"
                            f"- **Status:** `{autodev_one_shot_result.get('status')}`\n"
                            f"- **Executed:** `{autodev_one_shot_result.get('executed_objectives')}`\n"
                            f"- **Spend:** `$0.00` (auto_promote=False, restricted_mode_restored=True)"
                        )
                        gh_res = gh_mgr.client.post_comment(gh_mgr.repo, 3, rcpt_summary)
                        autodev_one_shot_result["github_receipt_id"] = gh_res.get("id")
                    except Exception as gh_pub_err:
                        run_logger.warning(f"Non-blocking GitHub receipt publish warning: {gh_pub_err}")
                except Exception as one_err:
                    errors.append(f"single_authorized_autodev_error:{one_err}")
                    autodev_one_shot_result = {"status": "FAILED_OR_BLOCKED", "error": str(one_err)}
                finally:
                    autodev_one_shot_done = True
                    effective_inbox_only = True
                    try:
                        mode_payload = {
                            "mode": "RESTRICTED_INBOX_ONLY",
                            "restricted_mode": True,
                            "execute_one_authorized_completed": True,
                            "returned_to_restricted_at": datetime.now(timezone.utc).isoformat(),
                            "single_authorized_execution": autodev_one_shot_result,
                        }
                        mode_state_path.write_text(json.dumps(mode_payload, indent=2), encoding="utf-8")
                    except Exception:
                        pass
                    run_logger.info(
                        "Single authorized objective terminated; automatically returning resident supervisor to restricted --inbox-only mode."
                    )

            # Phase 1b: Resident Unattended Mission Queue (skipped in --inbox-only restricted mode)
            if not effective_inbox_only:
                try:
                    from core.self_dev.mission_queue import MissionQueueManager
                    mq = MissionQueueManager(workspace_root=ws)
                    mq_res = mq.advance_queue_once(coordinator=coordinator, supervisor=supervisor)
                    if mq_res.get("executed_count", 0) > 0:
                        any_progressed = True
                        run_logger.info(
                            f"Mission Queue executed goal '{mq_res.get('goal_id')}': "
                            f"status={mq_res.get('status')}, proposal={mq_res.get('proposal_id')}, "
                            f"sandbox_passed={mq_res.get('sandbox_test_passed')}, "
                            f"remaining={mq_res.get('remaining_runnable')}"
                        )
                except Exception as mq_err:
                    run_logger.warning(f"Error advancing Mission Queue: {mq_err}")

            for mf in ([] if effective_inbox_only else manifests):
                ctrl_inner = read_runner_control(ws)
                if signal_stop:
                    break
                if ctrl_inner.get("stop_requested") or ctrl_inner.get("stopped_by_founder"):
                    stopped_by_control = True
                    stopped_by_founder = bool(ctrl_inner.get("stopped_by_founder", False))
                    break
                if ctrl_inner.get("paused"):
                    paused_by_control = True
                    break
                try:
                    ms = supervisor.load_milestone(mf.stem)
                except Exception as load_err:
                    run_logger.exception(f"Failed loading milestone manifest '{mf}': {load_err}")
                    errors.append(f"{mf.name}: {load_err}")
                    continue
                if milestone_id and ms.milestone_id != milestone_id:
                    continue
                if ms.state not in RUNNABLE_STATES:
                    continue
                eligible, ineligible_reason = evaluate_auto_dispatch_eligibility(mf, ms)
                if not eligible:
                    if not ms.approved and "approved=" in (ineligible_reason or ""):
                        run_logger.info(f"Skipping non-approved runnable milestone '{ms.milestone_id}': {ineligible_reason}")
                    else:
                        run_logger.warning(f"Blocking ineligible milestone '{ms.milestone_id}': {ineligible_reason}")
                        try:
                            ms.state = MilestoneState.BLOCKED
                            ms.error = ineligible_reason
                            supervisor._save_milestone(ms)
                        except Exception as save_blk_err:
                            run_logger.warning(f"Could not mark '{ms.milestone_id}' BLOCKED: {save_blk_err}")
                        queue.raise_item(
                            category=AttentionCategory.TASK_BLOCKED,
                            milestone_id=ms.milestone_id,
                            subtask_id=None,
                            reason=ineligible_reason or "Milestone failed auto-dispatch eligibility checks.",
                            required_action="Review and explicitly re-submit via milo_control.py if intended.",
                            evidence_path=str(mf),
                        )
                    continue

                # Evaluate whether the milestone's next runnable subtask requires an AI model
                next_subtask = None
                for st in getattr(ms, "subtasks", []):
                    if st.state in RUNNABLE_STATES:
                        next_subtask = st
                        break

                if is_economy_paused and next_subtask is not None:
                    uses_model = (next_subtask.execution_mode != "deterministic" and next_subtask.worker_cmd is None)
                    if uses_model:
                        queue.raise_item(
                            category=AttentionCategory.QUOTA_EXHAUSTED,
                            milestone_id=ms.milestone_id,
                            subtask_id=next_subtask.subtask_id,
                            reason=f"Model subtask '{next_subtask.subtask_id}' paused because EconomyMode is PAUSED_QUOTA.",
                            required_action="Wait for quota window reset or run deterministic tasks.",
                            evidence_path=str(mf),
                        )
                        continue

                active_milestone_id = ms.milestone_id
                _publish_health("SUPERVISING", ctrl_inner)
                try:
                    report = supervisor.run_milestone(ms.milestone_id)
                    processed.append({"milestone_id": report.milestone_id, "state": report.state.value})
                    any_progressed = True
                    _publish_health("SUPERVISING", ctrl_inner)
                    run_logger.info(
                        f"Milestone '{report.milestone_id}' -> {report.state.value} "
                        f"({report.completed_subtasks}/{report.total_subtasks})"
                    )
                except Exception as run_err:
                    run_logger.exception(f"Unhandled error supervising milestone '{ms.milestone_id}': {run_err}")
                    errors.append(f"{ms.milestone_id}: {run_err}")
                    is_sec = isinstance(run_err, SecurityViolationError)
                    terminal_state = MilestoneState.BLOCKED if is_sec else MilestoneState.FAILED
                    try:
                        ms_err = supervisor.load_milestone(ms.milestone_id)
                        ms_err.state = terminal_state
                        ms_err.error = str(run_err)
                        for st in ms_err.subtasks:
                            if st.state == MilestoneState.RUNNING:
                                st.state = terminal_state
                                st.error = str(run_err)
                        supervisor._save_milestone(ms_err)
                    except Exception as save_err:
                        run_logger.warning(f"Could not transition failing milestone '{ms.milestone_id}': {save_err}")
                    queue.raise_item(
                        category=AttentionCategory.SECURITY_WARNING if is_sec else AttentionCategory.TASK_FAILED,
                        milestone_id=ms.milestone_id,
                        subtask_id=None,
                        reason=f"Supervised runner caught error: {run_err}",
                        required_action=f"Inspect '{ws / 'data' / 'worker_jobs' / 'logs' / 'supervised_runner.log'}'.",
                        evidence_path=str(mf),
                    )
                finally:
                    active_milestone_id = None

            if is_economy_paused and not any_progressed:
                _publish_health("PAUSED_QUOTA", ctrl)
            else:
                _publish_health("PAUSED" if paused_by_control else "IDLE_WAITING_FOR_AUTHORIZED_WORK", ctrl)

            if stopped_by_control or signal_stop:
                break
            if cycle_limit is not None and cycles_run >= cycle_limit:
                break
            if not resident and not any_progressed:
                break

            _sleep_responsive(poll_interval_seconds)

        if stopped_by_control:
            # Consume transient stop_requested IPC flag upon clean shutdown while preserving stopped_by_founder.
            write_runner_control(ws, stop_requested=False)

        _publish_health("STOPPED")
        mem = get_process_memory_mb()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        run_logger.info(
            f"Runner pass finished in {elapsed_ms}ms: cycles={cycles_run}, processed={len(processed)}, "
            f"paused_quota={paused_quota}, paused_control={paused_by_control}, "
            f"stopped_control={stopped_by_control}, stopped_by_founder={stopped_by_founder}, "
            f"working_set_mb={mem.get('working_set_mb')}"
        )
        return {
            "cycles_run": cycles_run,
            "processed": processed,
            "errors": errors,
            "paused_quota": paused_quota,
            "paused_by_control": paused_by_control,
            "stopped_by_control": stopped_by_control,
            "stopped_by_founder": stopped_by_founder,
            "skipped_concurrent_instance": False,
            "attention_summary": queue.format_status_report(),
            "stopped_gracefully": True,
            "signal_interrupted": signal_stop,
            "sleep_wake_gap_count": sleep_wake_gap_count,
            "stale_jobs_reconciled": stale_jobs_reconciled,
            "elapsed_ms": elapsed_ms,
            "memory_mb": mem,
            "restricted_mode": effective_inbox_only,
            "auth_gate_reason": auth_gate_reason,
            "paused_resource_limit": paused_resource_limit,
            "resource_limit_reason": resource_limit_reason,
            "unresolved_holds_count": _count_unresolved_holds(ws),
            "single_authorized_execution": autodev_one_shot_result,
        }

    if not enforce_singleton:
        return _run_unlocked()

    try:
        with acquire_runner_lock(lock_path):
            return _run_unlocked()
    except RunnerAlreadyActiveError as lock_err:
        run_logger.warning(str(lock_err))
        queue = FounderAttentionQueue(workspace_root=str(ws))
        return {
            "cycles_run": 0,
            "processed": [],
            "errors": [],
            "paused_quota": False,
            "paused_by_control": False,
            "stopped_by_control": False,
            "skipped_concurrent_instance": True,
            "lock_reason": str(lock_err),
            "attention_summary": queue.format_status_report(),
            "stopped_gracefully": True,
            "signal_interrupted": False,
            "sleep_wake_gap_count": 0,
            "stale_jobs_reconciled": 0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "memory_mb": get_process_memory_mb(),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="MILO M6/M7/M8 Bounded & Resident Supervised Worker Runner")
    parser.add_argument("--workspace", default=str(DEV_ROOT), help="Workspace root directory")
    parser.add_argument("--milestone-id", default=None, help="Optional single milestone ID to process")
    parser.add_argument("--once", action="store_true", help="Run a single pass and exit")
    parser.add_argument("--resident", action="store_true", help="Run continuously in bounded low-priority loop")
    parser.add_argument("--max-cycles", type=int, default=None, help="Maximum supervision cycles before clean exit")
    parser.add_argument("--max-runtime", type=float, default=None, help="Optional max runtime seconds safety bound")
    parser.add_argument("--poll-interval", type=float, default=2.0, help="Idle seconds between passes")
    parser.add_argument(
        "--below-normal",
        action="store_true",
        help="Lower process priority to BELOW_NORMAL to protect desktop responsiveness",
    )
    parser.add_argument(
        "--clear-stale-stop",
        action="store_true",
        help="Clear leftover stop_requested flag before starting startup loop",
    )
    parser.add_argument(
        "--no-singleton-lock",
        action="store_true",
        help="Disable cross-process singleton lock (test/debug only)",
    )
    parser.add_argument(
        "--inbox-only",
        action="store_true",
        help="Restrict resident loop strictly to the shared gated GitHub inbox lane (skip mission_queue and generic manifests)",
    )
    parser.add_argument(
        "--execute-one-authorized",
        action="store_true",
        help="Execute at most one verified authorized objective and automatically return to restricted --inbox-only mode at termination",
    )
    args = parser.parse_args()

    if args.once:
        max_c: Optional[int] = 1
        is_resident = False
    elif args.resident:
        max_c = args.max_cycles
        is_resident = True
    else:
        max_c = max(1, args.max_cycles or 1)
        is_resident = False

    summary = run_bounded_pass(
        workspace_root=Path(args.workspace).resolve(),
        milestone_id=args.milestone_id,
        max_cycles=max_c,
        poll_interval_seconds=args.poll_interval,
        enforce_singleton=not args.no_singleton_lock,
        resident=is_resident,
        max_runtime_seconds=args.max_runtime,
        apply_below_normal_priority=bool(args.below_normal or is_resident),
        clear_stale_stop=bool(args.clear_stale_stop),
        inbox_only=bool(args.inbox_only),
        execute_one_authorized=bool(args.execute_one_authorized),
    )
    print(summary["attention_summary"])
    print(
        f"PROCESSED={len(summary['processed'])} "
        f"SKIPPED_CONCURRENT={summary['skipped_concurrent_instance']} "
        f"PAUSED={summary['paused_by_control']} "
        f"STOPPED_CONTROL={summary['stopped_by_control']} "
        f"ELAPSED_MS={summary['elapsed_ms']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
