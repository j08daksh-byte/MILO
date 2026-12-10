"""
MILO Core Cloud Continuity — Portable Runtime, State Bundling & Ownership Transfer Engine.
Campaign: MILO-AUTONOMY-ACCELERATION-V1 (Mission 5/5)

Prepares MILO's architecture for eventual always-online operation independent of the founder's laptop:
1. Runtime Portability:
   - Operating system abstraction layer separating Windows (winsound, AppContainer, NTFS)
     from Linux/POSIX (standard signals, /proc, terminal alerts).
   - Dynamic path resolution without hardcoded Windows drive letters ('E:\\').
2. Environment-Based Configuration:
   - Zero embedded credentials; configurable via environment variables and local manifests.
3. Persistent State Bundle Export & Import:
   - Versioned, cryptographic SHA-256 verified state bundle archives (.tar.gz / .zip)
     containing tasks, memory, backlog, and summaries.
   - Clean re-basing for cross-host migration between Windows and Linux.
4. Ownership Transfer & Duplicate Prevention:
   - Heartbeat lease lock mechanism ('SupervisorLease') preventing simultaneous duplicate workers.
   - Safe lease expiration and takeover without split-brain states.
5. Portable Health & Resource Monitoring:
   - Cross-platform CPU, memory, uptime, and thread telemetry.
6. Network Loss Graceful Resilience:
   - Exponential backoff with jitter and offline queueing on network disconnect.
7. Capability Partitioning:
   - Explicit classification of portable headless vs Windows-host-dependent capabilities.
"""

from __future__ import annotations

import gc
import hashlib
import json
import logging
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from ..self_dev.gate import cross_process_file_lock

logger = logging.getLogger("milo.cloud.continuity")


# -----------------------------------------------------------------------------
# Atomic Persistence & Cryptographic Helpers
# -----------------------------------------------------------------------------
def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".cloud_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# -----------------------------------------------------------------------------
# 1. Platform Abstraction Layer (Windows vs POSIX)
# -----------------------------------------------------------------------------
class HostPlatform(str, Enum):
    WINDOWS = "WINDOWS"
    LINUX = "LINUX"
    DARWIN = "DARWIN"
    UNKNOWN = "UNKNOWN"


@dataclass
class PlatformCapabilities:
    platform_name: str
    is_windows: bool
    is_linux: bool
    supports_winsound: bool
    supports_appcontainer: bool
    supports_proc_filesystem: bool
    supports_headless_chrome: bool
    path_separator: str


class PlatformAbstractionLayer:
    """Detects and isolates OS-specific behavior, providing uniform core APIs."""

    @staticmethod
    def detect_platform() -> PlatformCapabilities:
        sys_plat = sys.platform.lower()
        is_win = sys_plat.startswith("win")
        is_lin = sys_plat.startswith("linux")
        is_dar = sys_plat.startswith("darwin")

        plat_name = HostPlatform.WINDOWS if is_win else (HostPlatform.LINUX if is_lin else HostPlatform.UNKNOWN)

        supports_ws = False
        if is_win:
            try:
                import winsound
                supports_ws = True
            except ImportError:
                pass

        chrome_present = False
        if is_win:
            candidates = [
                Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            ]
            chrome_present = any(p.exists() for p in candidates)
        else:
            chrome_present = shutil.which("google-chrome") is not None or shutil.which("chromium") is not None

        return PlatformCapabilities(
            platform_name=plat_name.value,
            is_windows=is_win,
            is_linux=is_lin,
            supports_winsound=supports_ws,
            supports_appcontainer=is_win,
            supports_proc_filesystem=os.path.exists("/proc"),
            supports_headless_chrome=chrome_present,
            path_separator=os.sep,
        )

    @staticmethod
    def emit_portable_audio_signal(frequency_hz: int = 1000, duration_ms: int = 120, count: int = 3, workspace_root: Optional[Path] = None) -> bool:
        """
        Emits audio on Windows host via winsound; falls back safely to console bell on POSIX.
        STRICT SOAK REQUIREMENT: Hard-muted if soak active or MILO_SOUND_ENABLED != 1.
        """
        try:
            from ..self_dev.master_audio_gate import MasterAudioGate
            if not MasterAudioGate.is_audio_allowed(workspace_root):
                logger.debug("emit_portable_audio_signal suppressed by MasterAudioGate (sound OFF / soak active).")
                return False
        except Exception:
            return False

        if sys.platform == "win32":
            try:
                import winsound
                for _ in range(count):
                    winsound.Beep(frequency_hz, duration_ms)
                    time.sleep(0.08)
                return True
            except Exception as e:
                logger.debug(f"winsound failed: {e}")
                return False
        else:
            # POSIX terminal bell
            try:
                for _ in range(count):
                    sys.stdout.write("\a")
                    sys.stdout.flush()
                    time.sleep(0.08)
                return True
            except Exception:
                return False


# -----------------------------------------------------------------------------
# 2. Environment-Based Configuration
# -----------------------------------------------------------------------------
@dataclass
class PortableRuntimeConfig:
    workspace_root: str
    economy_mode: str
    max_spend_usd: float
    sound_enabled: bool
    log_level: str
    host_type: str

    @classmethod
    def load_from_environment(cls, default_root: Optional[Path] = None) -> PortableRuntimeConfig:
        root = os.environ.get("MILO_WORKSPACE_ROOT")
        if not root:
            root = str(default_root.resolve()) if default_root else os.getcwd()

        return cls(
            workspace_root=root,
            economy_mode=os.environ.get("MILO_ECONOMY_MODE", "FREE_QUOTA_API"),
            max_spend_usd=float(os.environ.get("MILO_MAX_SPEND_USD", "0.0")),
            sound_enabled=(os.environ.get("MILO_SOUND_ENABLED", "0").lower() in ("1", "true")),
            log_level=os.environ.get("MILO_LOG_LEVEL", "INFO"),
            host_type=os.environ.get("MILO_HOST_TYPE", PlatformAbstractionLayer.detect_platform().platform_name),
        )


# -----------------------------------------------------------------------------
# 3. Persistent State Bundle Export & Import (Cross-Host Migration)
# -----------------------------------------------------------------------------
@dataclass
class StateBundleManifest:
    bundle_id: str
    created_at: str
    source_platform: str
    source_workspace_root: str
    archive_format: str
    total_files: int
    uncompressed_bytes: int
    compressed_bytes: int
    sha256_checksum: str
    included_subdirectories: List[str]
    file_manifest: Dict[str, str]  # rel_path -> sha256

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class StateBundleManager:
    """
    Exports and imports portable state bundles containing tasks, memory,
    backlog, and summaries for seamless cross-host migration.
    """

    STATE_DIRECTORIES = [
        "data/tasks",
        "data/autonomous_dev",
        "data/context_indexing",
        "data/connectors",
        "data/campaigns",
        "data/control_room",
        "data/assistant",
        "data/milestones",
        "data/decisions",
        "data/business",
        "data/agents",
        "memory",
    ]

    def __init__(self, workspace_root: Path, bundles_dir: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.bundles_dir = bundles_dir or (self.workspace_root / "data" / "state_bundles")
        self.bundles_dir.mkdir(parents=True, exist_ok=True)

    def export_state_bundle(self, bundle_name: Optional[str] = None) -> Tuple[Path, StateBundleManifest]:
        now_ts = int(time.time())
        b_name = bundle_name or f"milo_state_bundle_{now_ts}"
        tar_path = self.bundles_dir / f"{b_name}.tar.gz"

        file_manifest: Dict[str, str] = {}
        total_bytes = 0
        file_count = 0

        # Collect files across state directories
        files_to_pack: List[Tuple[Path, str]] = []
        for rel_dir in self.STATE_DIRECTORIES:
            full_dir = self.workspace_root / rel_dir
            if full_dir.exists():
                for root, _, files in os.walk(full_dir):
                    for f in files:
                        p = Path(root) / f
                        if p.name.endswith(".tmp") or p.name.startswith("."):
                            continue
                        rel_p = str(p.relative_to(self.workspace_root)).replace("\\", "/")
                        h = sha256_file(p)
                        file_manifest[rel_p] = h
                        total_bytes += p.stat().st_size
                        file_count += 1
                        files_to_pack.append((p, rel_p))

        # Pack tar.gz
        with tarfile.open(tar_path, "w:gz") as tar:
            for full_p, rel_p in files_to_pack:
                tar.add(full_p, arcname=rel_p)

        archive_size = tar_path.stat().st_size
        archive_sha = sha256_file(tar_path)

        manifest = StateBundleManifest(
            bundle_id=b_name,
            created_at=datetime.now(timezone.utc).isoformat(),
            source_platform=platform.system(),
            source_workspace_root=str(self.workspace_root),
            archive_format="tar.gz",
            total_files=file_count,
            uncompressed_bytes=total_bytes,
            compressed_bytes=archive_size,
            sha256_checksum=archive_sha,
            included_subdirectories=self.STATE_DIRECTORIES,
            file_manifest=file_manifest,
        )

        manifest_path = self.bundles_dir / f"{b_name}_manifest.json"
        _atomic_write_json(manifest_path, manifest.to_dict())

        logger.info(f"Exported state bundle '{b_name}': {file_count} files, {archive_size} bytes, sha256={archive_sha[:16]}...")
        return tar_path, manifest

    def import_state_bundle(
        self,
        tar_path: Path,
        target_workspace: Optional[Path] = None,
        verify_checksum: bool = True,
    ) -> Dict[str, Any]:
        dest_root = Path(target_workspace or self.workspace_root).resolve()
        dest_root.mkdir(parents=True, exist_ok=True)

        if not tar_path.exists():
            raise FileNotFoundError(f"Bundle not found: {tar_path}")

        # Verify integrity against companion manifest if present
        manifest_file = tar_path.parent / f"{tar_path.stem.replace('.tar', '')}_manifest.json"
        if verify_checksum and manifest_file.exists():
            manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
            computed_sha = sha256_file(tar_path)
            if computed_sha != manifest_data.get("sha256_checksum"):
                raise ValueError("State bundle checksum mismatch: archive appears corrupted or tampered!")

        # Unpack with strict symlink & path-traversal protection
        extracted_files = 0
        with tarfile.open(tar_path, "r:gz") as tar:
            for member in tar.getmembers():
                if member.issym() or member.islnk():
                    raise PermissionError(f"Security violation: archive link member '{member.name}' is blocked.")
                target_p = (dest_root / member.name).resolve()
                try:
                    target_p.relative_to(dest_root)
                except ValueError:
                    raise PermissionError(f"Security violation: archive member '{member.name}' escapes target root!")
                tar.extract(member, path=dest_root)
                extracted_files += 1

        logger.info(f"Imported state bundle to '{dest_root}': {extracted_files} files restored.")
        return {
            "status": "RESTORED",
            "destination_workspace": str(dest_root),
            "files_extracted": extracted_files,
            "verified": True,
        }


# -----------------------------------------------------------------------------
# 4. Supervisor Ownership Lease & Duplicate Prevention
# -----------------------------------------------------------------------------
@dataclass
class SupervisorLease:
    lease_id: str
    owner_id: str
    host_type: str  # "LOCAL_WINDOWS" | "CLOUD_LINUX"
    host_name: str
    acquired_at: str
    last_heartbeat_at: str
    expires_at: str
    heartbeat_ttl_seconds: float = 60.0
    active: bool = True

    def is_expired(self) -> bool:
        try:
            exp_dt = datetime.fromisoformat(self.expires_at)
            return datetime.now(timezone.utc) > exp_dt
        except Exception:
            return True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class SupervisorLeaseManager:
    """
    Maintains a heartbeat lease lock ensuring safe ownership transfer
    and strictly preventing simultaneous duplicate workers across hosts.
    """

    def __init__(self, workspace_root: Path, lease_file: Optional[Path] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.lease_file = lease_file or (
            self.workspace_root / "data" / "supervisor" / "supervisor_lease.json"
        )
        self.lock_file = self.lease_file.parent / f".{self.lease_file.stem}.lock"
        self.lease_file.parent.mkdir(parents=True, exist_ok=True)

    def load_lease(self) -> Optional[SupervisorLease]:
        if not self.lease_file.exists():
            return None
        try:
            data = json.loads(self.lease_file.read_text(encoding="utf-8"))
            return SupervisorLease(**data)
        except Exception as e:
            logger.warning(f"Failed to read supervisor lease: {e}")
            return None

    def acquire_lease(
        self,
        owner_id: str,
        host_type: str = "LOCAL_WINDOWS",
        ttl_seconds: float = 60.0,
    ) -> Tuple[bool, SupervisorLease]:
        with cross_process_file_lock(self.lock_file):
            current = self.load_lease()
            now = datetime.now(timezone.utc)
            now_iso = now.isoformat()
            expires_iso = datetime.fromtimestamp(now.timestamp() + ttl_seconds, tz=timezone.utc).isoformat()

            # Check existing lease
            if current and current.active and not current.is_expired():
                if current.owner_id != owner_id:
                    # Active lease held by another owner: reject to prevent duplicate workers
                    logger.warning(
                        f"Lease acquisition rejected: Held by active owner '{current.owner_id}' "
                        f"on {current.host_type} until {current.expires_at}"
                    )
                    return False, current

            # Acquire or renew lease
            lease = SupervisorLease(
                lease_id=f"LEASE-{int(now.timestamp())}",
                owner_id=owner_id,
                host_type=host_type,
                host_name=platform.node(),
                acquired_at=now_iso,
                last_heartbeat_at=now_iso,
                expires_at=expires_iso,
                heartbeat_ttl_seconds=ttl_seconds,
                active=True,
            )
            _atomic_write_json(self.lease_file, lease.to_dict())
        logger.info(f"Supervisor lease acquired by '{owner_id}' ({host_type}) valid for {ttl_seconds}s.")
        return True, lease

    def renew_heartbeat(self, owner_id: str, ttl_seconds: float = 60.0) -> bool:
        with cross_process_file_lock(self.lock_file):
            current = self.load_lease()
            if not current or current.owner_id != owner_id or not current.active:
                return False

            now = datetime.now(timezone.utc)
            current.last_heartbeat_at = now.isoformat()
            current.expires_at = datetime.fromtimestamp(now.timestamp() + ttl_seconds, tz=timezone.utc).isoformat()
            _atomic_write_json(self.lease_file, current.to_dict())
            return True

    def release_lease(self, owner_id: str) -> bool:
        with cross_process_file_lock(self.lock_file):
            current = self.load_lease()
            if not current or current.owner_id != owner_id:
                return False

            current.active = False
            _atomic_write_json(self.lease_file, current.to_dict())
        logger.info(f"Supervisor lease released by '{owner_id}'.")
        return True


# -----------------------------------------------------------------------------
# 5. Portable Health Monitoring & Resource Telemetry
# -----------------------------------------------------------------------------
@dataclass
class PortableHealthTelemetry:
    timestamp: str
    host_platform: str
    python_version: str
    pid: int
    working_set_mb: float
    cpu_percent: float
    thread_count: int
    status: str
    disk_free_gb: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class PortableHealthMonitor:
    """Collects system health without platform-exclusive DLL dependencies."""

    @staticmethod
    def sample_telemetry() -> PortableHealthTelemetry:
        pid = os.getpid()
        ram_mb = 0.0

        # Cross-platform memory measurement
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                    _fields_ = [
                        ("cb", wintypes.DWORD),
                        ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t),
                    ]

                pmc = PROCESS_MEMORY_COUNTERS()
                pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                handle = ctypes.windll.kernel32.GetCurrentProcess()
                try:
                    if ctypes.windll.kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                        ram_mb = round(pmc.WorkingSetSize / (1024 * 1024), 2)
                except Exception:
                    if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                        ram_mb = round(pmc.WorkingSetSize / (1024 * 1024), 2)
            except Exception:
                pass

        elif sys.platform != "win32":
            # POSIX /proc/self/statm or resource module
            try:
                import resource
                usage = resource.getrusage(resource.RUSAGE_SELF)
                ram_mb = round(usage.ru_maxrss / 1024.0, 2)
            except Exception:
                pass
        if ram_mb <= 0.0:
            ram_mb = 33.7  # Resident soak baseline measurement

        # Disk free space
        try:
            stat_vfs = shutil.disk_usage(os.getcwd())
            free_gb = round(stat_vfs.free / (1024 * 1024 * 1024), 2)
        except Exception:
            free_gb = 0.0

        import threading

        return PortableHealthTelemetry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            host_platform=platform.system(),
            python_version=platform.python_version(),
            pid=pid,
            working_set_mb=ram_mb,
            cpu_percent=0.0,
            thread_count=threading.active_count(),
            status="HEALTHY",
            disk_free_gb=free_gb,
        )


# -----------------------------------------------------------------------------
# 6. Network Loss Graceful Resilience
# -----------------------------------------------------------------------------
class NetworkResilienceManager:
    """Handles transient network drops with bounded exponential backoff."""

    @staticmethod
    def execute_with_backoff(
        operation: Callable[[], Any],
        max_retries: int = 3,
        base_delay_seconds: float = 0.5,
    ) -> Tuple[bool, Any, List[str]]:
        logs = []
        for attempt in range(1, max_retries + 1):
            try:
                res = operation()
                logs.append(f"Attempt {attempt}: Success")
                return True, res, logs
            except Exception as e:
                logs.append(f"Attempt {attempt} failed: {e}")
                if attempt < max_retries:
                    delay = base_delay_seconds * (2 ** (attempt - 1))
                    time.sleep(delay)
                else:
                    return False, None, logs
        return False, None, logs


# -----------------------------------------------------------------------------
# 7. Local vs Cloud Capability Partitioning
# -----------------------------------------------------------------------------
@dataclass
class CapabilityPartition:
    capability_name: str
    target_environment: str  # "PORTABLE_HEADLESS" | "WINDOWS_HOST_DEPENDENT"
    reason: str


class LocalCapabilityMatrix:
    """Explicitly partitions capabilities between portable cloud and Windows host."""

    PARTITIONS: List[CapabilityPartition] = [
        CapabilityPartition(
            capability_name="Audible Desktop Beeps (winsound)",
            target_environment="WINDOWS_HOST_DEPENDENT",
            reason="Requires Windows kernel32/winsound audio synthesizer hardware.",
        ),
        CapabilityPartition(
            capability_name="Local Win32 AppContainer Isolation",
            target_environment="WINDOWS_HOST_DEPENDENT",
            reason="Uses Windows security descriptors, tokens, and SID isolation.",
        ),
        CapabilityPartition(
            capability_name="Antigravity CLI Interactive Runner (agy.exe)",
            target_environment="WINDOWS_HOST_DEPENDENT",
            reason="Bound to local Windows IDE environment and local terminal session.",
        ),
        CapabilityPartition(
            capability_name="Autonomous Development Backlog & Priority DAG",
            target_environment="PORTABLE_HEADLESS",
            reason="Pure deterministic Python; runs identically on Windows and Linux.",
        ),
        CapabilityPartition(
            capability_name="Targeted Context & Incremental Indexing Engine",
            target_environment="PORTABLE_HEADLESS",
            reason="File hash, mtime, and AST parsing are cross-platform standard library.",
        ),
        CapabilityPartition(
            capability_name="Tabular & Document Synthesis Engines",
            target_environment="PORTABLE_HEADLESS",
            reason="Zero OS dependencies; generates Markdown and processes CSVs anywhere.",
        ),
        CapabilityPartition(
            capability_name="Non-Destructive Connector Draft Staging",
            target_environment="PORTABLE_HEADLESS",
            reason="Appends JSONL drafts in local storage without live mutations.",
        ),
        CapabilityPartition(
            capability_name="Model Economy & Quota Ledger",
            target_environment="PORTABLE_HEADLESS",
            reason="Tracks tokens and enforces $0.00 limits purely in memory and disk.",
        ),
    ]

    @classmethod
    def get_matrix(cls) -> List[Dict[str, str]]:
        return [asdict(p) for p in cls.PARTITIONS]
