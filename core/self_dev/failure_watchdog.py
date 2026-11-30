"""
MILO Failure Watchdog & Unattended Recovery Engine.

Provides:
- Failure classification: provider 429 quota vs auth vs timeout vs deterministic test vs sandbox vs interrupted.
- Bounded recovery decisions (max 1 retry / repair, pause on quota, block on security/auth).
- Local resource inspection (RAM, CPU, GPU, C: and E: disk space) with strict zero-secret/identifier guarantees.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("milo.failure_watchdog")


class FailureCategory(str, Enum):
    PROVIDER_QUOTA = "PROVIDER_QUOTA"
    AUTH_FAILURE = "AUTH_FAILURE"
    TIMEOUT = "TIMEOUT"
    DETERMINISTIC_TEST = "DETERMINISTIC_TEST"
    SANDBOX_ERROR = "SANDBOX_ERROR"
    PROCESS_INTERRUPTED = "PROCESS_INTERRUPTED"
    UNKNOWN = "UNKNOWN"


def classify_failure(
    error_text: Optional[str] = None,
    exit_code: Optional[int] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> FailureCategory:
    """
    Classify an execution failure into a canonical category for deterministic recovery decisions.
    """
    meta = metadata or {}
    text = (error_text or "").strip()
    status_str = str(meta.get("status") or "").upper()

    # Explicit metadata signals
    if meta.get("is_quota_error") or "QUOTA" in status_str:
        return FailureCategory.PROVIDER_QUOTA
    if meta.get("timed_out") or status_str == "TIMEOUT":
        return FailureCategory.TIMEOUT

    # Provider Quota & Rate limits (429)
    quota_patterns = [
        r"\b429\b",
        r"quota[_\s-]?exhausted",
        r"resource[_\s-]?exhausted",
        r"rate[_\s-]?limit",
        r"insufficient[_\s-]?quota",
        r"tokens[_\s-]?per[_\s-]?minute",
        r"requests[_\s-]?per[_\s-]?minute",
    ]
    if any(re.search(p, text, re.IGNORECASE) for p in quota_patterns):
        return FailureCategory.PROVIDER_QUOTA

    # AppContainer Sandbox / Boundary failures (checked before general auth/access-denied)
    sandbox_patterns = [
        r"failed_isolated_sandbox",
        r"appcontainer",
        r"sandboxsecurityerror",
        r"0x80070005",
        r"isolation gate",
        r"dll load failed while importing _ctypes",
        r"sandbox\s*(violation|failure|error|breach)",
        r"\bsandbox\b",
    ]
    if any(re.search(p, text, re.IGNORECASE) for p in sandbox_patterns):
        return FailureCategory.SANDBOX_ERROR

    # Authentication & Permission Denials
    auth_patterns = [
        r"\b401\b",
        r"\b403\b",
        r"unauthorized",
        r"invalid session token",
        r"invalid token",
        r"permission denied",
        r"access denied",
        r"authentication required",
        r"forbidden host header",
    ]
    if any(re.search(p, text, re.IGNORECASE) for p in auth_patterns):
        return FailureCategory.AUTH_FAILURE

    # Timeout
    timeout_patterns = [
        r"timed?\s*out",
        r"timeout expired",
        r"timedout",
        r"deadline exceeded",
    ]
    if any(re.search(p, text, re.IGNORECASE) for p in timeout_patterns):
        return FailureCategory.TIMEOUT

    # Process Crashes / Interrupted
    interrupted_patterns = [
        r"interrupted",
        r"worker process is dead/missing",
        r"crash or restart",
        r"process was killed",
        r"unexpected termination",
        r"case_d_dead_no_receipt",
        r"case_d_interrupted_process",
    ]
    if any(re.search(p, text, re.IGNORECASE) for p in interrupted_patterns):
        return FailureCategory.PROCESS_INTERRUPTED

    # Deterministic Test Failures (pytest / compiler / syntax)
    test_patterns = [
        r"assertionerror",
        r"failed \(failures=",
        r"failed tests/",
        r"pytest",
        r"test execution failed",
        r"verification failed",
        r"syntaxerror",
        r"patchvalidationerror",
    ]
    if any(re.search(p, text, re.IGNORECASE) for p in test_patterns):
        return FailureCategory.DETERMINISTIC_TEST

    if exit_code is not None and exit_code != 0:
        return FailureCategory.DETERMINISTIC_TEST

    return FailureCategory.UNKNOWN


def get_recovery_decision(
    category: FailureCategory,
    current_attempt: int = 1,
    max_retries: int = 1,
) -> Dict[str, Any]:
    """
    Compute bounded recovery action based on failure category and attempt count.
    Enforces maximum 1 bounded retry per eligible failure.
    """
    if category == FailureCategory.PROVIDER_QUOTA:
        return {
            "category": category.value,
            "can_retry": False,
            "action": "PAUSE_WAITING_FOR_MODEL",
            "reason": "Provider quota/rate-limit reached. Paused waiting for model reset; zero-model tasks continue.",
            "next_eligible_retry_seconds": 300,
        }

    if category == FailureCategory.AUTH_FAILURE:
        return {
            "category": category.value,
            "can_retry": False,
            "action": "BLOCK_SECURITY",
            "reason": "Authentication or credential failure. Refusing auto-retry to prevent account lockouts.",
            "next_eligible_retry_seconds": None,
        }

    if category == FailureCategory.SANDBOX_ERROR:
        return {
            "category": category.value,
            "can_retry": False,
            "action": "BLOCK_SECURITY",
            "reason": "AppContainer sandbox boundary failure. Isolation must not be bypassed or auto-weakened.",
            "next_eligible_retry_seconds": None,
        }

    if category in (FailureCategory.TIMEOUT, FailureCategory.DETERMINISTIC_TEST, FailureCategory.PROCESS_INTERRUPTED):
        if current_attempt <= max_retries:
            return {
                "category": category.value,
                "can_retry": True,
                "action": "BOUNDED_RETRY",
                "reason": f"Bounded single retry attempt ({current_attempt}/{max_retries}) permitted for {category.value}.",
                "next_eligible_retry_seconds": 5,
            }
        return {
            "category": category.value,
            "can_retry": False,
            "action": "FAIL_CLOSED",
            "reason": f"Bounded retry limit ({max_retries}) exhausted for {category.value}. Stopping cleanly.",
            "next_eligible_retry_seconds": None,
        }

    return {
        "category": FailureCategory.UNKNOWN.value,
        "can_retry": False,
        "action": "FAIL_CLOSED",
        "reason": "Unclassified error. Stopping cleanly to prevent uncontrolled retry loops.",
        "next_eligible_retry_seconds": None,
    }


def inspect_system_resources() -> Dict[str, Any]:
    """
    Query clean hardware and system resource metrics locally on Windows.
    Strictly filters out usernames, machine names, MAC addresses, and credentials.
    """
    specs: Dict[str, Any] = {
        "os": f"{platform.system()} {platform.release()} (Build {platform.version()})",
        "architecture": platform.machine(),
        "python_version": platform.python_version(),
        "cpu_logical_threads": os.cpu_count() or 1,
    }

    # CPU Name via Windows Registry (instant, no child process)
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            cpu_name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            specs["cpu_model"] = cpu_name.strip()
        except Exception:
            specs["cpu_model"] = platform.processor() or "Unknown CPU"
    else:
        specs["cpu_model"] = platform.processor() or "Unknown CPU"

    # GPU Model via silent Windows Registry inspection (zero subprocesses)
    if sys.platform == "win32":
        try:
            import winreg
            gpu_found = None
            class_key_path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, class_key_path) as base_key:
                idx = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(base_key, idx)
                        idx += 1
                        if sub_name.isdigit():
                            with winreg.OpenKey(base_key, sub_name) as sub_key:
                                try:
                                    desc, _ = winreg.QueryValueEx(sub_key, "DriverDesc")
                                    if desc and "mirage" not in desc.lower():
                                        gpu_found = desc.strip()
                                        break
                                except FileNotFoundError:
                                    pass
                    except OSError:
                        break
            specs["gpu_model"] = gpu_found or "Integrated/Standard Graphics"
        except Exception:
            specs["gpu_model"] = "Integrated/Standard Graphics"
    else:
        specs["gpu_model"] = "Standard Graphics"

    # RAM via GlobalMemoryStatusEx
    if sys.platform == "win32":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                specs["ram_total_gb"] = round(stat.ullTotalPhys / (1024**3), 2)
                specs["ram_free_gb"] = round(stat.ullAvailPhys / (1024**3), 2)
                specs["ram_used_percent"] = stat.dwMemoryLoad
        except Exception:
            pass

    # Disk Free on C: and E:
    disks: Dict[str, Any] = {}
    for drive in ["C:", "E:"]:
        if os.path.exists(drive):
            try:
                usage = shutil.disk_usage(drive)
                disks[drive] = {
                    "total_gb": round(usage.total / (1024**3), 2),
                    "free_gb": round(usage.free / (1024**3), 2),
                    "used_percent": round((usage.used / usage.total) * 100, 1),
                }
            except Exception:
                pass
    specs["disks"] = disks

    # Health warnings based on hardware budgets
    warnings = []
    c_disk = disks.get("C:", {})
    if c_disk.get("free_gb", 100) < 10.0:
        warnings.append(f"C: drive storage constrained ({c_disk.get('free_gb')} GB free); store models and builds on E:.")
    ram_free = specs.get("ram_free_gb", 16)
    if ram_free < 2.0:
        warnings.append(f"System free RAM low ({ram_free} GB free); heavy local workers must be throttled.")

    specs["warnings"] = warnings
    return specs


def reconcile_services(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Watchdog recovery hook: auto-detect and safely recover failed dependent services.
    Delegates to the existing service manager with bounded retry guarantees.
    """
    ws = workspace_root or Path(__file__).resolve().parent.parent.parent
    try:
        from scripts.milo_service_manager import reconcile_dependent_services
        return reconcile_dependent_services(ws)
    except Exception as ex:
        logger.warning(f"Watchdog service reconciliation error: {ex}")
        return {"error": str(ex), "reconciled": False}

