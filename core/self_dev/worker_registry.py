"""
MILO Core Self-Development — Durable Cross-Process Worker Job Registry (M6).

Eliminates reliance on in-memory worker handles across supervisor restarts:
- Captures Windows OS process identity as (pid, creation_filetime) via kernel32
  GetProcessTimes so Windows PID reuse never spoofs a live worker.
- Uses Windows WaitForSingleObject on the verified process handle for zero-token,
  non-busy kernel blocking wait.
- Persists durable job records and SHA-256-sealed completion receipts atomically
  under cross-process file locks.
- Implements deterministic recovery classification (Cases A-E), stopping safely on
  UNKNOWN_OUTCOME / ambiguous consequential work rather than silently retrying.
"""

from __future__ import annotations

try:
    import ctypes
except ImportError:  # Hardened Windows AppContainer environments may block libffi/_ctypes
    ctypes = None  # type: ignore[assignment]
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..antigravity import sanitize_text
from .gate import cross_process_file_lock

logger = logging.getLogger("milo.self_dev.worker_registry")

_STILL_ACTIVE = 259
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000


if ctypes is not None:
    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]
else:  # pragma: no cover - AppContainer fallback
    _FILETIME = None  # type: ignore[assignment,misc]


def _filetime_to_int(ft: Any) -> int:
    return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def capture_process_identity(pid: Optional[int]) -> Dict[str, Any]:
    """
    Capture OS process identity (pid + 64-bit Windows creation FILETIME).
    Returns {"pid": pid, "creation_filetime": int | None, "verified": bool}.
    """
    if pid is None or pid <= 0:
        return {"pid": pid, "creation_filetime": None, "verified": False}
    if sys.platform != "win32":
        return {"pid": pid, "creation_filetime": None, "verified": os.path.exists(f"/proc/{pid}")}
    if ctypes is None or _FILETIME is None:
        return {"pid": int(pid), "creation_filetime": None, "verified": False}

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return {"pid": pid, "creation_filetime": None, "verified": False}
    try:
        ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        ok = kernel32.GetProcessTimes(
            handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
        )
        if not ok:
            return {"pid": pid, "creation_filetime": None, "verified": False}
        return {"pid": int(pid), "creation_filetime": _filetime_to_int(ct), "verified": True}
    finally:
        kernel32.CloseHandle(handle)


def verify_process_alive(identity: Optional[Dict[str, Any]]) -> bool:
    """
    Return True ONLY if `pid` exists AND its creation_filetime matches `identity`
    AND its Windows exit code is STILL_ACTIVE (prevents PID-reuse false positives).
    """
    if not identity:
        return False
    pid = identity.get("pid")
    expected_ct = identity.get("creation_filetime")
    if pid is None or int(pid) <= 0:
        return False
    if sys.platform != "win32":
        if not os.path.exists(f"/proc/{pid}"):
            return False
        return True
    if expected_ct is None or ctypes is None or _FILETIME is None:
        return False

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
        ):
            return False
        if _filetime_to_int(ct) != int(expected_ct):
            return False  # PID reused by an unrelated process!
        exit_code = ctypes.c_uint32(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return int(exit_code.value) == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def wait_for_process_exit(
    identity: Optional[Dict[str, Any]],
    timeout_seconds: float,
) -> bool:
    """
    Block in OS kernel until the exact (pid, creation_filetime) process exits or timeout elapses.
    Returns True if process exited (or is already dead), False on timeout.
    """
    if not verify_process_alive(identity):
        return True
    if sys.platform != "win32":
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        while time.monotonic() < deadline:
            if not verify_process_alive(identity):
                return True
            time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
        return not verify_process_alive(identity)

    if ctypes is None or _FILETIME is None:
        return True
    pid = int(identity["pid"])
    expected_ct = int(identity["creation_filetime"])
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid
    )
    if not handle:
        return not verify_process_alive(identity)
    try:
        ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
        ):
            return True
        if _filetime_to_int(ct) != expected_ct:
            return True  # Original process gone; PID reused
        wait_ms = max(1, int(timeout_seconds * 1000))
        rc = kernel32.WaitForSingleObject(handle, wait_ms)
        return rc == _WAIT_OBJECT_0 or not verify_process_alive(identity)
    finally:
        kernel32.CloseHandle(handle)


class WorkerJobState(str, Enum):
    DISPATCHING = "DISPATCHING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"


class RecoveryClassification(str, Enum):
    CASE_A_VALID_RECEIPT = "CASE_A_VALID_RECEIPT"
    CASE_B_FAILED_RECEIPT = "CASE_B_FAILED_RECEIPT"
    CASE_C_ACTIVE_WORKER = "CASE_C_ACTIVE_WORKER"
    CASE_D_DEAD_NO_RECEIPT = "CASE_D_DEAD_NO_RECEIPT"
    CASE_E_AMBIGUOUS_OUTCOME = "CASE_E_AMBIGUOUS_OUTCOME"


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_\-]+", "_", name).strip("_")
    if not cleaned:
        raise ValueError(f"Invalid job identifier '{name}'")
    return cleaned


def compute_receipt_sha256(payload: Dict[str, Any]) -> str:
    """Compute canonical SHA-256 digest over core receipt fields excluding `receipt_sha256`."""
    core = {k: payload[k] for k in sorted(payload.keys()) if k != "receipt_sha256"}
    encoded = json.dumps(core, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class WorkerJobRecord:
    """Persistent registry record representing one bounded external worker invocation."""

    milestone_id: str
    subtask_id: str
    invocation_id: str
    run_nonce: str
    worker_type: str
    execution_policy: str
    consequential: bool = False
    process_identity: Dict[str, Any] = field(
        default_factory=lambda: {"pid": None, "creation_filetime": None, "verified": False}
    )
    state: WorkerJobState = WorkerJobState.DISPATCHING
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    timeout_seconds: float = 120.0
    timeout_deadline: Optional[str] = None
    last_heartbeat_at: Optional[str] = None
    status_evidence: str = ""
    receipt_path: str = ""
    validation_state: str = "PENDING"  # PENDING | VALID | INVALID | MISSING | AMBIGUOUS
    token_usage: Dict[str, Any] = field(default_factory=lambda: {"usage_source": "unknown"})
    error: Optional[str] = None
    retry_eligible: bool = False
    recovery_classification: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value if isinstance(self.state, Enum) else str(self.state)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> WorkerJobRecord:
        d = dict(data)
        d["state"] = WorkerJobState(d.get("state", "DISPATCHING"))
        return cls(**d)


class WorkerJobRegistry:
    """
    Durable, cross-process-locked registry for worker jobs and SHA-256 completion receipts.
    """

    def __init__(self, workspace_root: str, base_dir: Optional[str] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.base_dir = Path(base_dir or (self.workspace_root / "data" / "worker_jobs")).resolve()
        self.jobs_dir = self.base_dir / "jobs"
        self.receipts_dir = self.base_dir / "receipts"
        self.specs_dir = self.base_dir / "specs"
        for d in (self.jobs_dir, self.receipts_dir, self.specs_dir):
            d.mkdir(parents=True, exist_ok=True)

    def job_path(self, invocation_id: str) -> Path:
        return (self.jobs_dir / f"{_safe_filename(invocation_id)}.json").resolve()

    def receipt_path_for(self, invocation_id: str) -> Path:
        return (self.receipts_dir / f"{_safe_filename(invocation_id)}.receipt.json").resolve()

    def spec_path_for(self, invocation_id: str) -> Path:
        return (self.specs_dir / f"{_safe_filename(invocation_id)}.spec.json").resolve()

    @staticmethod
    def _atomic_write_json(target: Path, data: Dict[str, Any]) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    def create_or_load_job(self, record: WorkerJobRecord) -> Tuple[WorkerJobRecord, bool]:
        """Atomically persist a new job record or return the existing one (idempotent)."""
        path = self.job_path(record.invocation_id)
        lock = path.with_suffix(".lock")
        if not record.receipt_path:
            record.receipt_path = str(self.receipt_path_for(record.invocation_id))
        with cross_process_file_lock(lock):
            if path.exists():
                existing = WorkerJobRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
                return existing, False
            self._atomic_write_json(path, record.to_dict())
            return record, True

    def get_job(self, invocation_id: str) -> Optional[WorkerJobRecord]:
        path = self.job_path(invocation_id)
        if not path.exists():
            return None
        lock = path.with_suffix(".lock")
        with cross_process_file_lock(lock):
            if not path.exists():
                return None
            return WorkerJobRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def update_job(self, invocation_id: str, **updates: Any) -> WorkerJobRecord:
        path = self.job_path(invocation_id)
        lock = path.with_suffix(".lock")
        with cross_process_file_lock(lock):
            if not path.exists():
                raise FileNotFoundError(f"Worker job '{invocation_id}' not found in registry.")
            rec = WorkerJobRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
            for k, v in updates.items():
                if hasattr(rec, k):
                    setattr(rec, k, v)
            self._atomic_write_json(path, rec.to_dict())
            return rec

    def mark_dispatched_running(
        self,
        invocation_id: str,
        process_identity: Dict[str, Any],
        status_evidence: str,
    ) -> WorkerJobRecord:
        """
        Atomically attach OS process_identity and transition DISPATCHING -> RUNNING
        without ever regressing a fast worker that already completed/failed.
        """
        path = self.job_path(invocation_id)
        lock = path.with_suffix(".lock")
        with cross_process_file_lock(lock):
            if not path.exists():
                raise FileNotFoundError(f"Worker job '{invocation_id}' not found in registry.")
            rec = WorkerJobRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
            if (process_identity or {}).get("pid"):
                rec.process_identity = dict(process_identity)
            if rec.state == WorkerJobState.DISPATCHING:
                rec.state = WorkerJobState.RUNNING
                rec.status_evidence = status_evidence
            self._atomic_write_json(path, rec.to_dict())
            return rec

    @classmethod
    def write_receipt(
        cls,
        receipt_path: Path,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Write an integrity-sealed completion receipt atomically."""
        sealed = dict(payload)
        if "raw_stdout" in sealed and isinstance(sealed["raw_stdout"], str):
            sealed["raw_stdout"] = sanitize_text(sealed["raw_stdout"])
        if "raw_stderr" in sealed and isinstance(sealed["raw_stderr"], str):
            sealed["raw_stderr"] = sanitize_text(sealed["raw_stderr"])
        if "error" in sealed and isinstance(sealed["error"], str):
            sealed["error"] = sanitize_text(sealed["error"])
        sealed["receipt_sha256"] = compute_receipt_sha256(sealed)
        cls._atomic_write_json(Path(receipt_path), sealed)
        return sealed

    def read_and_validate_receipt(
        self, job: WorkerJobRecord
    ) -> Tuple[str, Optional[Dict[str, Any]], str]:
        """
        Validate existence, JSON integrity, SHA-256 seal, invocation_id, and run_nonce.
        Returns (receipt_status, parsed_dict_or_none, detail).
        receipt_status in {"MISSING", "VALID", "AMBIGUOUS"}
        """
        rpath = Path(job.receipt_path or self.receipt_path_for(job.invocation_id))
        if not rpath.exists():
            return "MISSING", None, f"Receipt missing at '{rpath}'."
        try:
            data = json.loads(rpath.read_text(encoding="utf-8"))
        except Exception as ex:
            return "AMBIGUOUS", None, f"Corrupt/unparseable receipt JSON at '{rpath}': {ex}"
        if not isinstance(data, dict):
            return "AMBIGUOUS", None, "Receipt payload is not a JSON object."

        expected_sha = data.get("receipt_sha256")
        if not expected_sha or compute_receipt_sha256(data) != expected_sha:
            return "AMBIGUOUS", None, "Receipt SHA-256 verification failed (truncated or tampered)."

        if data.get("invocation_id") != job.invocation_id:
            return "AMBIGUOUS", None, (
                f"Receipt invocation_id mismatch: expected '{job.invocation_id}', got '{data.get('invocation_id')}'."
            )
        if data.get("run_nonce") != job.run_nonce:
            return "AMBIGUOUS", None, (
                f"Receipt run_nonce mismatch: expected '{job.run_nonce}', got '{data.get('run_nonce')}'."
            )
        return "VALID", data, "Receipt integrity verified."

    def is_deadline_expired(self, job: WorkerJobRecord) -> bool:
        if not job.timeout_deadline:
            return False
        try:
            dl = datetime.fromisoformat(job.timeout_deadline)
            return datetime.now(timezone.utc) >= dl
        except Exception:
            return False

    def classify_recovery(
        self, invocation_id: str
    ) -> Tuple[RecoveryClassification, Optional[Dict[str, Any]], str]:
        """
        Determine exact recovery action (Cases A-E) for an existing worker invocation.
        """
        job = self.get_job(invocation_id)
        if job is None:
            return RecoveryClassification.CASE_D_DEAD_NO_RECEIPT, None, "Job record missing."

        r_status, receipt, r_detail = self.read_and_validate_receipt(job)
        if r_status == "AMBIGUOUS":
            return RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME, None, r_detail

        if r_status == "VALID" and receipt is not None:
            status_val = str(receipt.get("status") or "").upper()
            exit_code = receipt.get("exit_code")
            if status_val in ("SUCCESS", "PASSED") and exit_code == 0:
                return RecoveryClassification.CASE_A_VALID_RECEIPT, receipt, r_detail
            return RecoveryClassification.CASE_B_FAILED_RECEIPT, receipt, (
                receipt.get("error") or f"Worker failed cleanly with status={status_val}, exit_code={exit_code}."
            )

        # Receipt missing: check verified (pid, creation_filetime) process identity
        if verify_process_alive(job.process_identity):
            if self.is_deadline_expired(job):
                return (
                    RecoveryClassification.CASE_D_DEAD_NO_RECEIPT,
                    None,
                    f"Active worker PID {job.process_identity.get('pid')} exceeded timeout deadline without receipt.",
                )
            return (
                RecoveryClassification.CASE_C_ACTIVE_WORKER,
                None,
                f"Verified active worker PID={job.process_identity.get('pid')} "
                f"(creation_filetime={job.process_identity.get('creation_filetime')}).",
            )

        if job.consequential:
            return (
                RecoveryClassification.CASE_E_AMBIGUOUS_OUTCOME,
                None,
                "Consequential worker terminated without a verified receipt; refusing silent retry.",
            )
        return (
            RecoveryClassification.CASE_D_DEAD_NO_RECEIPT,
            None,
            "Worker process is dead/missing and produced no completion receipt.",
        )

    def list_jobs(self, state: Optional[WorkerJobState] = None) -> List[WorkerJobRecord]:
        out: List[WorkerJobRecord] = []
        for p in sorted(self.jobs_dir.glob("*.json")):
            try:
                rec = WorkerJobRecord.from_dict(json.loads(p.read_text(encoding="utf-8")))
                if state is None or rec.state == state:
                    out.append(rec)
            except Exception:
                continue
        return out
