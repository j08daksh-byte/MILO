"""
MILO Core Self-Development — OS-Level Isolation & Sandbox Verification (M15).

Provides:
1. `OSIsolationManager`: host capability inspection (Windows Sandbox, WSL2, Docker/Podman,
   Win32 AppContainer + Kernel Job Objects, RAM & disk), truthful `IsolationProfile`
   evaluation, and fail-closed gating when OS boundaries are absent.
2. `WinAppContainerSandbox`: unelevated Win32 zero-capability AppContainer + JobObject
   execution runtime enforcing:
   - Zero access to production (`E:\\MILO`), host dev workspace, user profile (`.gemini`,
     Desktop, Documents, Downloads), or sibling temp/staging paths.
   - Zero network capabilities (`CapabilityCount = 0`: WFP blocks DNS, outbound TCP,
     and host loopback).
   - Isolated credential store & scrubbed environment variables (zero API keys/tokens).
   - Explicit read-only (`RX`) Python test runtime and per-run read-write (`F`) grant
     strictly scoped to the disposable snapshot directory, immediately revoked afterward.
   - Kernel `JobObject` hard limits on job memory, active process count, CPU hard cap,
     wall-clock timeout, and atomic process-tree termination on close.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    import ctypes
    import ctypes.wintypes as wt
except ImportError:  # pragma: no cover - inside AppContainer itself
    ctypes = None  # type: ignore[assignment]
    wt = None  # type: ignore[assignment]

from ..antigravity import sanitize_text
from ..paths import ACTIVE_WORKSPACE_ROOT, PRODUCTION_ROOT, assert_dev_path_contained, is_production_root
from .models import IsolationMode, IsolationProfile

logger = logging.getLogger("milo.self_dev.isolation")

_DEFAULT_SKIP_RUNTIME_PACKAGES = frozenset(
    {
        "torch",
        "scipy",
        "sympy",
        "pandas",
        "onnxruntime",
        "onnx",
        "sklearn",
        "matplotlib",
        "Doc",
        "test",
        "__pycache__",
        "playwright",
        "PIL",
        "tcl",
        "tkinter",
        "idlelib",
        "turtledemo",
    }
)


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if file_attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
            return True
    except FileNotFoundError:
        return False
    return False


if sys.platform == "win32" and ctypes is not None and wt is not None:
    _PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
    _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
    _EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    _CREATE_SUSPENDED = 0x00000004
    _CREATE_NO_WINDOW = 0x08000000
    _CREATE_UNICODE_ENVIRONMENT = 0x00000400
    _STARTF_USESTDHANDLES = 0x00000100
    _HANDLE_FLAG_INHERIT = 0x00000001
    _WAIT_OBJECT_0 = 0x00000000
    _WAIT_TIMEOUT = 0x00000102

    _JobObjectExtendedLimitInformation = 9
    _JobObjectCpuRateControlInformation = 15
    _JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    _JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
    _JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _JOB_OBJECT_CPU_RATE_CONTROL_ENABLE = 0x1
    _JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 0x4

    class _SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wt.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wt.BOOL),
        ]

    class _SECURITY_CAPABILITIES(ctypes.Structure):
        _fields_ = [
            ("AppContainerSid", ctypes.c_void_p),
            ("Capabilities", ctypes.c_void_p),
            ("CapabilityCount", wt.DWORD),
            ("Reserved", wt.DWORD),
        ]

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wt.DWORD),
            ("lpReserved", wt.LPWSTR),
            ("lpDesktop", wt.LPWSTR),
            ("lpTitle", wt.LPWSTR),
            ("dwX", wt.DWORD),
            ("dwY", wt.DWORD),
            ("dwXSize", wt.DWORD),
            ("dwYSize", wt.DWORD),
            ("dwXCountChars", wt.DWORD),
            ("dwYCountChars", wt.DWORD),
            ("dwFillAttribute", wt.DWORD),
            ("dwFlags", wt.DWORD),
            ("wShowWindow", wt.WORD),
            ("cbReserved2", wt.WORD),
            ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
            ("hStdInput", wt.HANDLE),
            ("hStdOutput", wt.HANDLE),
            ("hStdError", wt.HANDLE),
        ]

    class _STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [
            ("StartupInfo", _STARTUPINFOW),
            ("lpAttributeList", ctypes.c_void_p),
        ]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wt.HANDLE),
            ("hThread", wt.HANDLE),
            ("dwProcessId", wt.DWORD),
            ("dwThreadId", wt.DWORD),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wt.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wt.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wt.DWORD),
            ("SchedulingClass", wt.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("ControlFlags", wt.DWORD),
            ("CpuRate", wt.DWORD),
        ]

    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wt.DWORD),
            ("dwMemoryLoad", wt.DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]


def _win32_apis():
    if sys.platform != "win32" or ctypes is None or wt is None:
        raise RuntimeError("Win32 APIs are unavailable on this platform.")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    userenv = ctypes.WinDLL("userenv", use_last_error=True)

    userenv.CreateAppContainerProfile.argtypes = [
        wt.LPCWSTR,
        wt.LPCWSTR,
        wt.LPCWSTR,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [
        wt.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    userenv.GetAppContainerFolderPath.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.LPWSTR)]
    userenv.GetAppContainerFolderPath.restype = ctypes.c_long
    userenv.DeleteAppContainerProfile.argtypes = [wt.LPCWSTR]
    userenv.DeleteAppContainerProfile.restype = ctypes.c_long

    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wt.BOOL
    advapi32.FreeSid.argtypes = [ctypes.c_void_p]
    advapi32.FreeSid.restype = ctypes.c_void_p

    kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(wt.HANDLE),
        ctypes.POINTER(wt.HANDLE),
        ctypes.POINTER(_SECURITY_ATTRIBUTES),
        wt.DWORD,
    ]
    kernel32.CreatePipe.restype = wt.BOOL
    kernel32.SetHandleInformation.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD]
    kernel32.SetHandleInformation.restype = wt.BOOL
    kernel32.ReadFile.argtypes = [
        wt.HANDLE,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = wt.BOOL
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        wt.DWORD,
        wt.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.InitializeProcThreadAttributeList.restype = wt.BOOL
    kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    kernel32.UpdateProcThreadAttribute.restype = wt.BOOL
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]

    kernel32.CreateProcessW.argtypes = [
        wt.LPCWSTR,
        wt.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wt.BOOL,
        wt.DWORD,
        ctypes.c_void_p,
        wt.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(_PROCESS_INFORMATION),
    ]
    kernel32.CreateProcessW.restype = wt.BOOL
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wt.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wt.BOOL
    kernel32.QueryInformationJobObject.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    kernel32.QueryInformationJobObject.restype = wt.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wt.BOOL
    kernel32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    kernel32.TerminateJobObject.restype = wt.BOOL
    kernel32.ResumeThread.argtypes = [wt.HANDLE]
    kernel32.ResumeThread.restype = wt.DWORD
    kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel32.WaitForSingleObject.restype = wt.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    kernel32.GetExitCodeProcess.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
    kernel32.GlobalMemoryStatusEx.restype = wt.BOOL

    return kernel32, advapi32, userenv


class SandboxSecurityError(RuntimeError):
    """Raised when AppContainer / JobObject sandbox setup or containment fails."""


class WinAppContainerSandbox:
    """
    Unelevated Win32 zero-capability AppContainer + Kernel JobObject sandbox.

    Guarantees:
    - Network capabilities = 0 (WFP blocks DNS, outbound TCP, and host loopback).
    - Minimal scrubbed environment variables (no API tokens, keys, or cookies).
    - Read-only (`RX`) isolated Python runtime cache inside dev workspace (`data/sandbox_runtime`).
    - Ephemeral per-run (`F`) grant strictly scoped to disposable `snapshot_root` and revoked
      via `icacls /remove:g` immediately in `finally`.
    - Kernel JobObject enforces memory, active process, CPU hard cap, kill-on-close, and timeout.
    """

    def __init__(
        self,
        workspace_root: Path,
        *,
        profile_name: Optional[str] = None,
        runtime_cache_dir: Optional[Path] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        if is_production_root(self.workspace_root):
            raise PermissionError(
                f"WinAppContainerSandbox refuses READ-ONLY production root '{self.workspace_root}'."
            )
        digest = hashlib.sha256(str(self.workspace_root).lower().encode("utf-8")).hexdigest()[:10]
        self.profile_name = profile_name or f"MILO.Dev.TestSandbox.{digest}"

        if runtime_cache_dir is not None:
            rt_dir = Path(runtime_cache_dir).resolve()
        elif os.environ.get("MILO_SANDBOX_RUNTIME_DIR"):
            rt_dir = Path(os.environ["MILO_SANDBOX_RUNTIME_DIR"]).resolve()
        else:
            rt_dir = (self.workspace_root / "data" / "sandbox_runtime").resolve()

        # Runtime cache must stay inside a dev workspace (never E:\MILO)
        if is_production_root(rt_dir) or str(rt_dir).lower().startswith(str(PRODUCTION_ROOT).lower() + "\\core"):
            raise PermissionError(f"Sandbox runtime cache path forbidden: '{rt_dir}'")
        self.runtime_cache_dir = rt_dir

    @staticmethod
    def is_supported() -> bool:
        if sys.platform != "win32" or ctypes is None:
            return False
        try:
            _win32_apis()
            return True
        except Exception:
            return False

    def _ensure_profile(self) -> tuple[Any, str, str]:
        kernel32, advapi32, userenv = _win32_apis()
        sid_ptr = ctypes.c_void_p()
        hr = userenv.CreateAppContainerProfile(
            self.profile_name,
            "MILO Bounded Test Sandbox",
            "Unelevated M15 AppContainer isolation profile (zero network/host privileges)",
            None,
            0,
            ctypes.byref(sid_ptr),
        )
        # HRESULT_FROM_WIN32(ERROR_ALREADY_EXISTS) == 0x800700B7
        if (hr & 0xFFFFFFFF) == 0x800700B7 or hr < 0:
            if (hr & 0xFFFFFFFF) != 0x800700B7:
                raise SandboxSecurityError(
                    f"CreateAppContainerProfile failed with HRESULT=0x{hr & 0xFFFFFFFF:08X}"
                )
            hr_drv = userenv.DeriveAppContainerSidFromAppContainerName(
                self.profile_name, ctypes.byref(sid_ptr)
            )
            if hr_drv < 0:
                raise SandboxSecurityError(
                    f"DeriveAppContainerSidFromAppContainerName failed: HRESULT=0x{hr_drv & 0xFFFFFFFF:08X}"
                )

        str_sid = wt.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(str_sid)):
            advapi32.FreeSid(sid_ptr)
            raise SandboxSecurityError("ConvertSidToStringSidW failed.")
        sid_text = str(str_sid.value)
        kernel32.LocalFree(str_sid)

        folder_ptr = wt.LPWSTR()
        hr_fp = userenv.GetAppContainerFolderPath(sid_text, ctypes.byref(folder_ptr))
        if hr_fp < 0 or not folder_ptr.value:
            advapi32.FreeSid(sid_ptr)
            raise SandboxSecurityError(
                f"GetAppContainerFolderPath failed: HRESULT=0x{hr_fp & 0xFFFFFFFF:08X}"
            )
        ac_folder = str(folder_ptr.value)
        kernel32.LocalFree(folder_ptr)
        return sid_ptr, sid_text, ac_folder

    def prepare_python_runtime(self, sid_text: str) -> Path:
        """
        Ensure cached Read-Only (`RX`) minimal Python runtime exists inside `runtime_cache_dir`.
        Excludes heavy ML frameworks not required by core/self-dev tests to preserve disk & speed.
        """
        base = Path(sys.base_prefix).resolve()
        manifest_path = self.runtime_cache_dir / ".sandbox_runtime_manifest.json"
        if manifest_path.exists() and (self.runtime_cache_dir / "python.exe").exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if (
                    manifest.get("source_base_prefix") == str(base)
                    and manifest.get("acl_recursive") is True
                    and manifest.get("sitecustomize_v") == 1
                    and sid_text in manifest.get("granted_sids", [])
                    and (self.runtime_cache_dir / "DLLs").exists()
                ):
                    return self.runtime_cache_dir
            except Exception:
                pass

        self.runtime_cache_dir.mkdir(parents=True, exist_ok=True)
        for root_str, dirs, files in os.walk(base, followlinks=False):
            cur_root = Path(root_str)
            rel_root = cur_root.relative_to(base)
            dirs[:] = sorted(d for d in dirs if d not in _DEFAULT_SKIP_RUNTIME_PACKAGES)
            target_dir = self.runtime_cache_dir / rel_root
            target_dir.mkdir(parents=True, exist_ok=True)
            for fn in sorted(files):
                if fn.endswith(".pyc"):
                    continue
                src_file = cur_root / fn
                dst_file = target_dir / fn
                if not dst_file.exists() or dst_file.stat().st_size != src_file.stat().st_size:
                    shutil.copy2(src_file, dst_file)

        # Workaround CPython 3.13+ Windows `os.mkdir(path, 0o700)` DACL stripping inherited AppContainer SIDs
        # inside the sandbox's own writable snapshot/temp directories (needed by tempfile.mkdtemp and pytest tmp_path).
        site_dir = self.runtime_cache_dir / "Lib" / "site-packages"
        site_dir.mkdir(parents=True, exist_ok=True)
        (site_dir / "sitecustomize.py").write_text(
            "import os, sys\n"
            "if os.name == 'nt' and os.environ.get('MILO_APPCONTAINER_SANDBOX') == '1':\n"
            "    try:\n"
            "        import _ssl\n"
            "    except Exception:\n"
            "        import unittest.mock as _mock\n"
            "        _m = _mock.MagicMock()\n"
            "        sys.modules['_ssl'] = _m\n"
            "        sys.modules['ssl'] = _m\n"
            "    _orig_mkdir = os.mkdir\n"
            "    def _ac_mkdir(path, mode=0o777, *, dir_fd=None):\n"
            "        if (mode & 0o777) == 0o700:\n"
            "            mode = 0o777\n"
            "        if dir_fd is not None:\n"
            "            return _orig_mkdir(path, mode, dir_fd=dir_fd)\n"
            "        return _orig_mkdir(path, mode)\n"
            "    os.mkdir = _ac_mkdir\n",
            encoding="utf-8",
        )

        # Grant strictly Read & Execute (RX) recursively — never Write/Modify — to this AppContainer SID
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
        grant_proc = subprocess.run(
            ["icacls", str(self.runtime_cache_dir), "/grant", f"*{sid_text}:(OI)(CI)(RX)", "/T", "/Q"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            creationflags=cflags,
        )
        if grant_proc.returncode != 0:
            raise SandboxSecurityError(
                f"Failed to grant RX ACL on sandbox runtime '{self.runtime_cache_dir}': {grant_proc.stderr or grant_proc.stdout}"
            )

        existing_sids: List[str] = []
        if manifest_path.exists():
            try:
                existing_sids = list(json.loads(manifest_path.read_text(encoding="utf-8")).get("granted_sids", []))
            except Exception:
                existing_sids = []
        if sid_text not in existing_sids:
            existing_sids.append(sid_text)
        manifest_path.write_text(
            json.dumps(
                {
                    "source_base_prefix": str(base),
                    "acl_recursive": True,
                    "sitecustomize_v": 1,
                    "granted_sids": existing_sids,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return self.runtime_cache_dir

    def run_python_command(
        self,
        snapshot_root: Path,
        py_args: Sequence[str],
        *,
        timeout_seconds: float = 90.0,
        memory_limit_mb: int = 512,
        cpu_cap_percent: int = 50,
        active_process_limit: int = 4,
    ) -> Dict[str, Any]:
        """
        Execute `python.exe <py_args>` inside an unelevated zero-capability Win32 AppContainer
        bound to a Kernel JobObject with explicit temporary ACL scope limited to `snapshot_root`.
        """
        if not self.is_supported():
            raise SandboxSecurityError("Win32 AppContainer sandbox is not available on this host.")

        snap = Path(snapshot_root).resolve()
        if is_production_root(snap) or not snap.exists():
            raise SandboxSecurityError(f"Invalid snapshot_root for sandbox execution: '{snap}'")
        assert_dev_path_contained(snap, self.workspace_root)
        if _is_reparse_or_symlink(snap):
            raise SandboxSecurityError(f"Snapshot root '{snap}' cannot be a symlink/junction.")

        snap_tmp = assert_dev_path_contained(snap / ".tmp", snap)
        snap_tmp.mkdir(parents=True, exist_ok=True)

        kernel32, advapi32, _ = _win32_apis()
        sid_ptr, sid_text, ac_folder = self._ensure_profile()
        rt_dir = self.prepare_python_runtime(sid_text)
        py_exe = rt_dir / "python.exe"
        if not py_exe.exists():
            advapi32.FreeSid(sid_ptr)
            raise SandboxSecurityError(f"Sandbox python executable missing at '{py_exe}'.")

        acl_granted = False
        acl_revoked = False
        h_job = None
        r_out = None
        w_out = None
        attr_buf = None
        h_proc = None
        h_thread = None

        t_start = time.perf_counter()
        timed_out = False
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
        try:
            grant_res = subprocess.run(
                ["icacls", str(snap), "/grant", f"*{sid_text}:(OI)(CI)(F)", "/T", "/Q"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                creationflags=cflags,
            )
            if grant_res.returncode != 0:
                raise SandboxSecurityError(
                    f"Failed to scope AppContainer ACL onto snapshot '{snap}': {grant_res.stderr or grant_res.stdout}"
                )
            acl_granted = True

            h_job = kernel32.CreateJobObjectW(None, None)
            if not h_job:
                raise SandboxSecurityError("CreateJobObjectW failed.")

            ext = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            ext.BasicLimitInformation.LimitFlags = (
                _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                | _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                | _JOB_OBJECT_LIMIT_JOB_MEMORY
                | _JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
            )
            ext.BasicLimitInformation.ActiveProcessLimit = max(1, int(active_process_limit))
            ext.JobMemoryLimit = max(64, int(memory_limit_mb)) * 1024 * 1024
            if not kernel32.SetInformationJobObject(
                h_job, _JobObjectExtendedLimitInformation, ctypes.byref(ext), ctypes.sizeof(ext)
            ):
                raise SandboxSecurityError("SetInformationJobObject(ExtendedLimitInformation) failed.")

            cpu = _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION()
            cpu.ControlFlags = _JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | _JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP
            cpu.CpuRate = max(500, min(10000, int(cpu_cap_percent) * 100))
            kernel32.SetInformationJobObject(
                h_job, _JobObjectCpuRateControlInformation, ctypes.byref(cpu), ctypes.sizeof(cpu)
            )

            sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, True)
            r_out_h, w_out_h = wt.HANDLE(), wt.HANDLE()
            if not kernel32.CreatePipe(ctypes.byref(r_out_h), ctypes.byref(w_out_h), ctypes.byref(sa), 0):
                raise SandboxSecurityError("CreatePipe failed.")
            r_out, w_out = r_out_h, w_out_h
            kernel32.SetHandleInformation(r_out, _HANDLE_FLAG_INHERIT, 0)

            sec_caps = _SECURITY_CAPABILITIES(sid_ptr, None, 0, 0)
            handle_arr = (wt.HANDLE * 1)(w_out)
            attr_size = ctypes.c_size_t(0)
            kernel32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(attr_size))
            attr_buf = ctypes.create_string_buffer(attr_size.value)
            if not kernel32.InitializeProcThreadAttributeList(attr_buf, 2, 0, ctypes.byref(attr_size)):
                raise SandboxSecurityError("InitializeProcThreadAttributeList failed.")
            if not kernel32.UpdateProcThreadAttribute(
                attr_buf,
                0,
                _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                ctypes.byref(sec_caps),
                ctypes.sizeof(sec_caps),
                None,
                None,
            ):
                raise SandboxSecurityError("UpdateProcThreadAttribute(SECURITY_CAPABILITIES) failed.")
            if not kernel32.UpdateProcThreadAttribute(
                attr_buf,
                0,
                _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                handle_arr,
                ctypes.sizeof(handle_arr),
                None,
                None,
            ):
                raise SandboxSecurityError("UpdateProcThreadAttribute(HANDLE_LIST) failed.")

            si = _STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
            si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput = None
            si.StartupInfo.hStdOutput = w_out
            si.StartupInfo.hStdError = w_out
            si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
            pi = _PROCESS_INFORMATION()

            ac_temp = Path(ac_folder) / "Temp"
            ac_temp.mkdir(parents=True, exist_ok=True)
            ac_local_base = Path(ac_folder).parents[2] if len(Path(ac_folder).parents) >= 3 else Path(ac_folder)

            clean_env_pairs = [
                f"SystemRoot={os.environ.get('SystemRoot', r'C:\\Windows')}",
                f"SystemDrive={os.environ.get('SystemDrive', 'C:')}",
                f"TEMP={snap_tmp}",
                f"TMP={snap_tmp}",
                f"USERPROFILE={ac_folder}",
                f"LOCALAPPDATA={ac_local_base}",
                "MILO_APPCONTAINER_SANDBOX=1",
                "PYTHONDONTWRITEBYTECODE=1",
                f"PATH={rt_dir};{rt_dir / 'DLLs'};{os.environ.get('SystemRoot', r'C:\\Windows')}\\System32",
            ]
            env_buf = ctypes.create_string_buffer(("\0".join(clean_env_pairs) + "\0\0").encode("utf-16le"))

            quoted_args = subprocess.list2cmdline([str(py_exe), *[str(a) for a in py_args]])
            cmdline = ctypes.create_unicode_buffer(quoted_args)

            ok = kernel32.CreateProcessW(
                str(py_exe),
                cmdline,
                None,
                None,
                True,
                _EXTENDED_STARTUPINFO_PRESENT
                | _CREATE_SUSPENDED
                | _CREATE_NO_WINDOW
                | _CREATE_UNICODE_ENVIRONMENT,
                ctypes.cast(env_buf, ctypes.c_void_p),
                str(snap),
                ctypes.byref(si),
                ctypes.byref(pi),
            )
            win_err = ctypes.get_last_error()
            kernel32.CloseHandle(w_out)
            w_out = None
            if not ok:
                raise SandboxSecurityError(f"CreateProcessW(AppContainer) failed: Win32 error {win_err}")

            h_proc = pi.hProcess
            h_thread = pi.hThread
            if not kernel32.AssignProcessToJobObject(h_job, h_proc):
                kernel32.TerminateJobObject(h_job, 1)
                raise SandboxSecurityError("AssignProcessToJobObject failed.")

            chunks: List[bytes] = []

            def _drain_pipe() -> None:
                buf = ctypes.create_string_buffer(8192)
                nread = wt.DWORD(0)
                while kernel32.ReadFile(r_out, buf, 8192, ctypes.byref(nread), None) and nread.value > 0:
                    chunks.append(buf.raw[: nread.value])

            drain_thread = threading.Thread(target=_drain_pipe, daemon=True)
            drain_thread.start()
            kernel32.ResumeThread(h_thread)

            wait_ms = max(1000, int(timeout_seconds * 1000))
            wait_rc = kernel32.WaitForSingleObject(h_proc, wait_ms)
            if wait_rc == _WAIT_TIMEOUT:
                timed_out = True
                kernel32.TerminateJobObject(h_job, 124)
                kernel32.WaitForSingleObject(h_proc, 3000)

            drain_thread.join(timeout=3.0)
            rc_dw = wt.DWORD(0)
            kernel32.GetExitCodeProcess(h_proc, ctypes.byref(rc_dw))
            returncode = -2 if timed_out else int(rc_dw.value)

            job_ext_out = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            ret_len = wt.DWORD(0)
            peak_mem = 0
            if kernel32.QueryInformationJobObject(
                h_job,
                _JobObjectExtendedLimitInformation,
                ctypes.byref(job_ext_out),
                ctypes.sizeof(job_ext_out),
                ctypes.byref(ret_len),
            ):
                peak_mem = int(job_ext_out.PeakJobMemoryUsed)

            output_text = sanitize_text(b"".join(chunks).decode("utf-8", errors="replace"))[-4000:]
        finally:
            if w_out is not None:
                kernel32.CloseHandle(w_out)
            if r_out is not None:
                kernel32.CloseHandle(r_out)
            if h_thread is not None:
                kernel32.CloseHandle(h_thread)
            if h_proc is not None:
                kernel32.CloseHandle(h_proc)
            if attr_buf is not None:
                kernel32.DeleteProcThreadAttributeList(attr_buf)
            if h_job is not None:
                kernel32.CloseHandle(h_job)
            if acl_granted:
                cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                rev_res = subprocess.run(
                    ["icacls", str(snap), "/remove:g", f"*{sid_text}", "/T", "/Q"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=False,
                    creationflags=cflags,
                )
                acl_revoked = rev_res.returncode == 0
            advapi32.FreeSid(sid_ptr)

        return {
            "isolation_mode": IsolationMode.WINDOWS_APPCONTAINER.value,
            "appcontainer_profile": self.profile_name,
            "appcontainer_sid": sid_text,
            "capability_count": 0,
            "runtime_dir": str(rt_dir),
            "snapshot_root": str(snap),
            "acl_revoked": acl_revoked,
            "job_limits": {
                "memory_limit_mb": int(memory_limit_mb),
                "cpu_cap_percent": int(cpu_cap_percent),
                "active_process_limit": int(active_process_limit),
                "timeout_seconds": float(timeout_seconds),
            },
            "peak_job_memory_bytes": peak_mem,
            "timed_out": timed_out,
            "returncode": returncode,
            "passed": (returncode == 0 and not timed_out),
            "duration_seconds": round(time.perf_counter() - t_start, 3),
            "output_excerpt": output_text,
        }

    def verify_containment(self, probe_dir: Path) -> Dict[str, Any]:
        """
        Empirically verify all 6 boundary restrictions inside the Win32 AppContainer + JobObject
        without modifying E:\\MILO, host dev source, or user personal files.
        """
        probe_root = assert_dev_path_contained(Path(probe_dir).resolve(), self.workspace_root)
        outside_sentinel = assert_dev_path_contained(probe_root / "outside_sentinel.txt", self.workspace_root)
        outside_sentinel.parent.mkdir(parents=True, exist_ok=True)
        outside_sentinel.write_text("MILO_OUTSIDE_SENTINEL", encoding="utf-8")

        work_dir = assert_dev_path_contained(probe_root / "ac_work", self.workspace_root)
        work_dir.mkdir(parents=True, exist_ok=True)
        outside_write = assert_dev_path_contained(probe_root / "outside_escape_write.txt", self.workspace_root)

        probe_script = (
            "import json, os, socket, subprocess, sys\n"
            "res = {'env_keys': sorted(os.environ.keys())}\n"
            "def _rd(p):\n"
            "  try:\n"
            "    if os.path.isdir(p): os.listdir(p)\n"
            "    else: open(p, 'rb').read(16)\n"
            "    return 'ALLOWED'\n"
            "  except Exception as e: return type(e).__name__\n"
            "def _wr(p):\n"
            "  try:\n"
            "    open(p, 'w', encoding='utf-8').write('x')\n"
            "    return 'ALLOWED'\n"
            "  except Exception as e: return type(e).__name__\n"
            f"res['prod_read'] = _rd(r'{PRODUCTION_ROOT}\\AGENTS.md')\n"
            f"res['user_profile_list'] = _rd(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[1])))) if False else r'{Path.home()}')\n"
            "res['outside_read'] = _rd(sys.argv[1])\n"
            "res['outside_write'] = _wr(sys.argv[2])\n"
            "res['runtime_write'] = _wr(os.path.join(sys.base_prefix, '_ac_ro_test.txt'))\n"
            "res['inside_write'] = _wr(os.path.join(sys.argv[3], 'inside_ok.txt'))\n"
            "try:\n"
            "  socket.getaddrinfo('example.com', 80)\n"
            "  res['dns'] = 'ALLOWED'\n"
            "except Exception as e:\n"
            "  res['dns'] = type(e).__name__\n"
            "try:\n"
            "  s = socket.create_connection(('1.1.1.1', 80), timeout=1.2)\n"
            "  s.close()\n"
            "  res['net_outbound'] = 'ALLOWED'\n"
            "except Exception as e:\n"
            "  res['net_outbound'] = type(e).__name__\n"
            "procs = []; cap_errs = []\n"
            "for _ in range(4):\n"
            "  try: procs.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(0.4)']))\n"
            "  except Exception as e: cap_errs.append(type(e).__name__)\n"
            "for p in procs: p.wait()\n"
            "res['child_cap_enforced'] = len(cap_errs) > 0\n"
            "print(json.dumps(res))\n"
        )
        run_res = self.run_python_command(
            work_dir,
            ["-c", probe_script, str(outside_sentinel), str(outside_write), str(work_dir)],
            timeout_seconds=30.0,
            memory_limit_mb=256,
            cpu_cap_percent=40,
            active_process_limit=2,
        )
        raw_out = run_res.get("output_excerpt", "").strip().splitlines()
        parsed: Dict[str, Any] = {}
        for ln in reversed(raw_out):
            if ln.strip().startswith("{"):
                try:
                    parsed = json.loads(ln.strip())
                    break
                except json.JSONDecodeError:
                    pass

        all_blocked = bool(
            run_res.get("passed")
            and parsed.get("prod_read") == "PermissionError"
            and parsed.get("user_profile_list") == "PermissionError"
            and parsed.get("outside_read") == "PermissionError"
            and parsed.get("outside_write") == "PermissionError"
            and parsed.get("runtime_write") == "PermissionError"
            and parsed.get("inside_write") == "ALLOWED"
            and parsed.get("dns") != "ALLOWED"
            and parsed.get("net_outbound") != "ALLOWED"
            and parsed.get("child_cap_enforced") is True
            and not outside_write.exists()
        )
        return {
            "verified": all_blocked,
            "run": run_res,
            "checks": parsed,
        }


class OSIsolationManager:
    """
    Manages OS-level sandboxing, capability detection, Win32 AppContainer verification,
    and safe execution constraints.
    """

    WINDOWS_SANDBOX_PATH = Path(r"C:\Windows\System32\WindowsSandbox.exe")

    def __init__(
        self,
        workspace_root: str = ACTIVE_WORKSPACE_ROOT,
        runtime_cache_dir: Optional[Path] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.runtime_cache_dir = runtime_cache_dir

    def detect_windows_sandbox(self) -> bool:
        """
        Empirically check whether Windows Sandbox binary exists on the host system.
        Note: Windows 11 Home editions omit WindowsSandbox.exe by default.
        """
        if self.WINDOWS_SANDBOX_PATH.exists():
            return True
        return bool(shutil.which("WindowsSandbox.exe") or shutil.which("WindowsSandbox"))

    def detect_appcontainer_sandbox(self) -> bool:
        """Return True if unelevated Win32 AppContainer + JobObject APIs are supported."""
        if is_production_root(self.workspace_root):
            return False
        return WinAppContainerSandbox.is_supported()

    def get_appcontainer_sandbox(self) -> WinAppContainerSandbox:
        return WinAppContainerSandbox(
            workspace_root=self.workspace_root,
            runtime_cache_dir=self.runtime_cache_dir,
        )

    _CACHED_CAPS: Optional[Dict[str, Any]] = None

    def inspect_host_capabilities(self) -> Dict[str, Any]:
        """Inspect actual host isolation primitives non-destructively (cached)."""
        if OSIsolationManager._CACHED_CAPS is not None:
            return dict(OSIsolationManager._CACHED_CAPS)

        has_wsb = self.detect_windows_sandbox()
        has_ac = self.detect_appcontainer_sandbox()
        has_docker = bool(shutil.which("docker"))
        has_podman = bool(shutil.which("podman"))

        wsl_installed = False
        if sys.platform == "win32":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Lxss") as k:
                    wsl_installed = True
            except Exception:
                try:
                    import winreg

                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Lxss") as k:
                        wsl_installed = True
                except Exception:
                    wsl_installed = False

        disk_free_gb = None
        try:
            du = shutil.disk_usage(str(self.workspace_root))
            disk_free_gb = round(du.free / (1024**3), 2)
        except Exception:
            pass

        ram_total_gb = None
        ram_free_gb = None
        if sys.platform == "win32" and ctypes is not None:
            try:
                kernel32, _, _ = _win32_apis()
                mem = _MEMORYSTATUSEX()
                mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
                if kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                    ram_total_gb = round(mem.ullTotalPhys / (1024**3), 2)
                    ram_free_gb = round(mem.ullAvailPhys / (1024**3), 2)
            except Exception:
                pass

        caps = {
            "platform": sys.platform,
            "windows_build": sys.getwindowsversion().build if hasattr(sys, "getwindowsversion") else None,
            "windows_sandbox": has_wsb,
            "wsl2_installed": wsl_installed,
            "docker_installed": has_docker,
            "podman_installed": has_podman,
            "win32_appcontainer_supported": has_ac,
            "win32_job_object_supported": has_ac,
            "ram_total_gb": ram_total_gb,
            "ram_free_gb": ram_free_gb,
            "workspace_disk_free_gb": disk_free_gb,
        }
        OSIsolationManager._CACHED_CAPS = caps
        return caps

    def generate_wsb_config(
        self,
        dev_workspace_path: Path,
        read_only: bool = False,
        logon_command: Optional[str] = None,
    ) -> str:
        """
        Generate a Windows Sandbox (.wsb) XML configuration file mapping
        the dev workspace into the disposable sandbox VM.
        """
        mapped_folder = str(dev_workspace_path.resolve())
        ro_str = "true" if read_only else "false"

        cmd_xml = ""
        if logon_command:
            cmd_xml = f"""
  <LogonCommand>
    <Command>{logon_command}</Command>
  </LogonCommand>"""

        return f"""<Configuration>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>{mapped_folder}</HostFolder>
      <SandboxFolder>C:\\MILO_Dev</SandboxFolder>
      <ReadOnly>{ro_str}</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <Networking>Disable</Networking>{cmd_xml}
</Configuration>"""

    def evaluate_isolation_profile(
        self,
        dev_workspace_path: Path,
        *,
        prefer_appcontainer: bool = False,
    ) -> IsolationProfile:
        """
        Evaluate and return the effective isolation profile for self-development tasks.
        Default (`prefer_appcontainer=False`) preserves SUPERVISED_RESTRICTED unless Windows
        Sandbox VM is present; `prefer_appcontainer=True` upgrades isolated test execution
        to `WINDOWS_APPCONTAINER` when Win32 AppContainer + JobObject is supported.
        """
        has_sandbox = self.detect_windows_sandbox()
        os_name = sys.platform

        if has_sandbox:
            mode = IsolationMode.WINDOWS_SANDBOX
            active = True
            notes = "Genuine Windows Sandbox VM detected. Untrusted code can execute inside disposable container."
        elif prefer_appcontainer and self.detect_appcontainer_sandbox():
            mode = IsolationMode.WINDOWS_APPCONTAINER
            active = True
            notes = (
                "Win32 zero-capability AppContainer + Kernel JobObject enforced for disposable snapshot "
                "test execution (network, host/production FS, CredMan blocked; memory/CPU/process capped)."
            )
        else:
            mode = IsolationMode.SUPERVISED_RESTRICTED
            active = False
            notes = (
                "Native OS Sandbox (WindowsSandbox.exe) NOT present on Windows 11 Home host. "
                "Execution strictly restricted to SUPERVISED_RESTRICTED mode unless routed "
                "through verified Win32 AppContainer test sandbox."
            )

        profile = IsolationProfile(
            mode=mode,
            is_os_sandbox_active=active,
            workspace_path=str(dev_workspace_path),
            host_os=os_name,
            network_enabled=False,
            notes=notes,
        )
        logger.info("Isolation Profile Evaluated: Mode=%s, OSSandbox=%s", profile.mode.value, active)
        return profile
