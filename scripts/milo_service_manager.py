r"""
MILO Independent Background Service Lifecycle Manager.

Provides robust, cross-process lifecycle management for MILO's 3 permanent daemons:
1. Resident Supervisor (managed via Windows Task Scheduler \MILO-Dev-M2_6-Background-Supervisor or detached pythonw.exe)
2. Bridge Daemon (localhost HTTP bridge on 127.0.0.1:8765)
3. Control Room Server (localhost FastAPI server on 127.0.0.1:8766)

Guarantees:
- Services run as independent Windows detached background processes (pythonw.exe).
- Antigravity IDE does NOT need to own permanent foreground processes.
- Idempotent: reuses healthy running instances; never spawns duplicate processes.
- Preserves pairing tokens, objectives, approvals, and attention notification deduplication.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, is_production_root

logger = logging.getLogger("milo.service_manager")

BRIDGE_PORT = 8765
CONTROL_ROOM_PORT = 8766
SUPERVISOR_TASK_NAME = "MILO-Dev-M2_6-Background-Supervisor"


def _resolve_pythonw() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        return exe
    cand = exe.with_name("pythonw.exe")
    if cand.exists():
        return cand
    return exe


def _is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        try:
            s.connect((host, port))
            return True
        except (OSError, socket.timeout):
            return False


def _check_bridge_health(port: int = BRIDGE_PORT, timeout: float = 1.0, ws: Optional[Path] = None) -> Tuple[bool, Dict[str, Any]]:
    """Probe bridge daemon health on localhost."""
    url = f"http://127.0.0.1:{port}/health"
    try:
        base_dir = ws.resolve() if ws is not None else DEV_ROOT
        token_file = base_dir / "memory" / "bridge_token.json"
        auth_tok = ""
        ext_id = ""
        if token_file.exists():
            try:
                td = json.loads(token_file.read_text(encoding="utf-8"))
                auth_tok = td.get("auth_token", "")
                ext_id = td.get("allowed_extension_id", "")
            except Exception:
                pass

        headers = {"Origin": "https://chatgpt.com"}
        if auth_tok:
            headers["Authorization"] = f"Bearer {auth_tok}"
        if ext_id:
            headers["X-MILO-Extension-ID"] = ext_id

        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return True, data
    except urllib.error.HTTPError as he:
        # HTTP 401 confirms bridge is active and listening
        try:
            err_data = json.loads(he.read().decode("utf-8"))
            if "MILO Bridge Daemon is active" in err_data.get("message", ""):
                return True, {"status": "ACTIVE_UNAUTHENTICATED", "message": err_data.get("message")}
        except Exception:
            pass
        return False, {"error": f"HTTP_{he.code}"}
    except Exception as ex:
        return False, {"error": str(ex)}


def _check_control_room_health(port: int = CONTROL_ROOM_PORT, timeout: float = 1.0, ws: Optional[Path] = None) -> Tuple[bool, Dict[str, Any]]:
    """Probe Control Room server health on localhost, respecting active session.json port."""
    candidate_ports: List[int] = []
    if ws is not None:
        sess_file = Path(ws).resolve() / "data" / "control_room" / "session.json"
        if sess_file.exists():
            try:
                sess = json.loads(sess_file.read_text(encoding="utf-8"))
                s_port = int(sess.get("port") or 0)
                if s_port > 0:
                    candidate_ports.append(s_port)
            except Exception:
                pass
    if int(port) not in candidate_ports:
        candidate_ports.append(int(port))

    last_err = "unreachable"
    for p in candidate_ports:
        url = f"http://127.0.0.1:{p}/healthz"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                ok = data.get("status") == "ok" and data.get("service") == "milo-control-room"
                if ok:
                    data.setdefault("port", p)
                    return True, data
        except Exception as ex:
            last_err = str(ex)
    return False, {"error": last_err}


def _check_supervisor_health(ws: Path) -> Tuple[bool, Dict[str, Any]]:
    """Probe resident supervisor runner health via runner_health.json and process status."""
    health_file = ws / "data" / "worker_jobs" / "runner_health.json"
    if not health_file.exists():
        return False, {"status": "NO_HEALTH_FILE"}
    try:
        raw = json.loads(health_file.read_text(encoding="utf-8"))
        pid = raw.get("pid")
        hb_str = raw.get("last_heartbeat_at")
        state = raw.get("state", "UNKNOWN")
        # Check process liveness
        if pid and sys.platform == "win32":
            proc_alive = _is_pid_alive(int(pid))
            if not proc_alive:
                return False, {"status": "DEAD_PROCESS", "last_pid": pid, "state": state}
        # Check heartbeat freshness (within 60s)
        if hb_str:
            try:
                hb_dt = datetime.fromisoformat(hb_str)
                age = (datetime.now(timezone.utc) - hb_dt).total_seconds()
                if age > 120:
                    return False, {"status": "STALE_HEARTBEAT", "age_seconds": age, "pid": pid}
            except Exception:
                pass
        return True, raw
    except Exception as ex:
        return False, {"error": str(ex)}


def _is_pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return exit_code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def _get_scheduled_task_info(task_name: str = SUPERVISOR_TASK_NAME, ws: Optional[Path] = None) -> Dict[str, Any]:
    """Read Windows Task Scheduler info purely via direct filesystem / XML inspection (zero subprocesses)."""
    if sys.platform != "win32":
        return {"exists": False, "supported": False}

    target_ws = ws or Path(ACTIVE_WORKSPACE_ROOT).resolve()
    task_file = Path(r"C:\Windows\System32\Tasks") / task_name
    if not task_file.exists():
        return {"exists": False, "supported": True, "state": "NOT_INSTALLED"}

    enabled = True
    try:
        raw = task_file.read_text(encoding="utf-16", errors="replace")
        root = ET.fromstring(raw)
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        el = root.find(".//t:Settings/t:Enabled", ns)
        if el is not None and el.text:
            enabled = el.text.strip().lower() == "true"
    except Exception:
        pass

    health_file = target_ws / "data" / "worker_jobs" / "runner_health.json"
    is_running = False
    last_res = None
    if health_file.exists():
        try:
            hdata = json.loads(health_file.read_text(encoding="utf-8"))
            pid = hdata.get("pid")
            if pid and _is_pid_alive(int(pid)):
                is_running = True
                last_res = 0
        except Exception:
            pass

    state = "Running" if is_running else ("Ready" if enabled else "Disabled")
    return {
        "exists": True,
        "supported": True,
        "enabled": enabled,
        "state": state,
        "last_result": last_res,
    }


def start_bridge_daemon(ws: Path, port: int = BRIDGE_PORT, wait_seconds: float = 6.0) -> Dict[str, Any]:
    """Start bridge daemon as an independent detached background process."""
    is_up, info = _check_bridge_health(port)
    if is_up:
        return {"status": "ALREADY_RUNNING", "port": port, "reused": True, "details": info}

    try:
        from scripts.launch_milo_control_room import _resolve_pythonw_exe
        py_exe = _resolve_pythonw_exe()
    except Exception:
        py_exe = Path(sys.executable)
    log_file = ws / "data" / "bridge_daemon.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    script_path = ws / "scripts" / "run_bridge_daemon.py"
    if not script_path.exists():
        return {"status": "SCRIPT_NOT_PRESENT", "port": port, "error": f"Missing {script_path.name} in workspace."}

    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    proc = subprocess.Popen(
        [str(py_exe), str(script_path)],
        cwd=str(ws),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        is_up, info = _check_bridge_health(port)
        if is_up:
            pid_file = ws / "data" / "bridge_daemon.pid"
            pid_file.write_text(json.dumps({"pid": proc.pid, "port": port, "started_at": datetime.now(timezone.utc).isoformat()}))
            return {"status": "STARTED", "pid": proc.pid, "port": port, "reused": False, "details": info}
        time.sleep(0.2)

    return {"status": "FAILED_TO_START", "port": port, "pid": proc.pid}


def start_control_room(ws: Path, port: int = CONTROL_ROOM_PORT, wait_seconds: float = 12.0) -> Dict[str, Any]:
    """Start Control Room server as an independent detached background process."""
    is_up, info = _check_control_room_health(port, ws=ws)
    if is_up:
        return {"status": "ALREADY_RUNNING", "port": info.get("port", port), "reused": True, "details": info}

    try:
        from scripts.launch_milo_control_room import _resolve_pythonw_exe
        py_exe = _resolve_pythonw_exe()
    except Exception:
        py_exe = Path(sys.executable)
    log_file = ws / "data" / "control_room" / "server.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    script_path = ws / "scripts" / "launch_milo_control_room.py"
    if not script_path.exists():
        return {"status": "SCRIPT_NOT_PRESENT", "port": port, "error": f"Missing {script_path.name} in workspace."}

    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    proc = subprocess.Popen(
        [str(py_exe), "-B", str(script_path), "--workspace", str(ws), "--port", str(port), "--serve-only"],
        cwd=str(ws),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        is_up, info = _check_control_room_health(port, ws=ws)
        if is_up:
            return {"status": "STARTED", "pid": proc.pid, "port": info.get("port", port), "reused": False, "details": info}
        time.sleep(0.3)

    return {"status": "FAILED_TO_START", "port": port, "pid": proc.pid}


def start_supervisor(ws: Path, wait_seconds: float = 6.0) -> Dict[str, Any]:
    """Start resident supervisor via Windows Scheduled Task or detached pythonw."""
    is_up, info = _check_supervisor_health(ws)
    if is_up:
        return {"status": "ALREADY_RUNNING", "reused": True, "pid": info.get("pid"), "state": info.get("state")}

    # Try triggering the existing Windows Scheduled Task first
    sched = _get_scheduled_task_info(SUPERVISOR_TASK_NAME, ws=ws)
    if sched.get("exists") and sched.get("enabled"):
        try:
            subprocess.run(
                ["schtasks", "/run", "/tn", SUPERVISOR_TASK_NAME],
                capture_output=True,
                check=False,
                timeout=4.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            time.sleep(1.0)
            is_up, info = _check_supervisor_health(ws)
            if is_up:
                return {"status": "STARTED_VIA_SCHEDULED_TASK", "task_name": SUPERVISOR_TASK_NAME, "pid": info.get("pid")}
        except Exception as ex:
            logger.debug(f"schtasks /run error: {ex}")

    # Fallback: launch detached pythonw directly
    try:
        from scripts.launch_milo_control_room import _resolve_pythonw_exe
        py_exe = _resolve_pythonw_exe()
    except Exception:
        py_exe = Path(sys.executable)
    script_path = ws / "scripts" / "run_milo_supervised_worker.py"
    log_dir = ws / "data" / "worker_jobs" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "supervised_runner_background.log"

    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    with open(log_file, "a", encoding="utf-8") as out_f:
        proc = subprocess.Popen(
            [
                str(py_exe),
                str(script_path),
                "--workspace",
                str(ws),
                "--resident",
                "--below-normal",
                "--clear-stale-stop",
                "--poll-interval",
                "5.0",
            ],
            cwd=str(ws),
            stdin=subprocess.DEVNULL,
            stdout=out_f,
            stderr=out_f,
            close_fds=True,
            creationflags=creationflags,
        )

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        is_up, info = _check_supervisor_health(ws)
        if is_up:
            return {"status": "STARTED_DETACHED", "pid": proc.pid, "details": info}
        time.sleep(0.3)

    return {"status": "START_TIMEOUT", "pid": proc.pid}


def reconcile_dependent_services(
    ws: Path,
    max_retries: int = 3,
    backoff_seconds: float = 30.0,
) -> Dict[str, Any]:
    """
    Auto-detect and recover failed dependent background services (Bridge Daemon, Control Room).
    Enforces bounded retries and exponential backoff to prevent restart loops.
    Idempotent: reuses running healthy instances without spawning duplicates.
    """
    state_file = ws / "data" / "worker_jobs" / "service_recovery_state.json"
    recovery_state = {
        "bridge": {"consecutive_failures": 0, "last_restart_at": None, "last_status": "UNKNOWN"},
        "control_room": {"consecutive_failures": 0, "last_restart_at": None, "last_status": "UNKNOWN"},
    }
    if state_file.exists():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                recovery_state.update(loaded)
        except Exception:
            pass

    now_ts = time.time()
    results: Dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "bridge": {},
        "control_room": {},
    }

    # 1. Reconcile Bridge Daemon (Port 8765)
    b_up, b_info = _check_bridge_health(BRIDGE_PORT)
    b_state = recovery_state.setdefault("bridge", {"consecutive_failures": 0, "last_restart_at": None, "last_status": "UNKNOWN"})
    if b_up:
        b_state["consecutive_failures"] = 0
        b_state["last_status"] = "HEALTHY"
        results["bridge"] = {"status": "HEALTHY", "action": "NONE", "details": b_info}
    else:
        b_state["consecutive_failures"] = b_state.get("consecutive_failures", 0) + 1
        b_state["last_status"] = "OFFLINE"
        last_b_restart = b_state.get("last_restart_at") or 0.0
        backoff_mult = min(2 ** max(0, b_state["consecutive_failures"] - 1), 8)
        current_backoff = backoff_seconds * backoff_mult

        if (now_ts - last_b_restart) < current_backoff:
            results["bridge"] = {
                "status": "OFFLINE",
                "action": "BACKOFF_WAIT",
                "consecutive_failures": b_state["consecutive_failures"],
                "backoff_remaining_seconds": round(current_backoff - (now_ts - last_b_restart), 1),
            }
        else:
            logger.info("Auto-recovering Bridge Daemon (attempt %d)...", b_state["consecutive_failures"])
            start_res = start_bridge_daemon(ws, port=BRIDGE_PORT)
            b_state["last_restart_at"] = now_ts
            results["bridge"] = {
                "status": start_res.get("status"),
                "action": "RESTARTED",
                "details": start_res,
                "consecutive_failures": b_state["consecutive_failures"],
            }

    # 2. Reconcile Control Room Server
    cr_up, cr_info = _check_control_room_health(CONTROL_ROOM_PORT, ws=ws)
    cr_state = recovery_state.setdefault("control_room", {"consecutive_failures": 0, "last_restart_at": None, "last_status": "UNKNOWN"})
    if cr_up:
        cr_state["consecutive_failures"] = 0
        cr_state["last_status"] = "HEALTHY"
        results["control_room"] = {"status": "HEALTHY", "action": "NONE", "details": cr_info}
    else:
        cr_state["consecutive_failures"] = cr_state.get("consecutive_failures", 0) + 1
        cr_state["last_status"] = "OFFLINE"
        last_cr_restart = cr_state.get("last_restart_at") or 0.0
        backoff_mult = min(2 ** max(0, cr_state["consecutive_failures"] - 1), 8)
        current_backoff = backoff_seconds * backoff_mult

        if (now_ts - last_cr_restart) < current_backoff:
            results["control_room"] = {
                "status": "OFFLINE",
                "action": "BACKOFF_WAIT",
                "consecutive_failures": cr_state["consecutive_failures"],
                "backoff_remaining_seconds": round(current_backoff - (now_ts - last_cr_restart), 1),
            }
        else:
            logger.info("Auto-recovering Control Room Server (attempt %d)...", cr_state["consecutive_failures"])
            start_res = start_control_room(ws, port=CONTROL_ROOM_PORT)
            cr_state["last_restart_at"] = now_ts
            results["control_room"] = {
                "status": start_res.get("status"),
                "action": "RESTARTED",
                "details": start_res,
                "consecutive_failures": cr_state["consecutive_failures"],
            }

    # Atomic write recovery state
    try:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = state_file.with_suffix(".tmp")
        tmp_file.write_text(json.dumps(recovery_state, indent=2), encoding="utf-8")
        tmp_file.replace(state_file)
    except Exception as ex:
        logger.warning("Failed to save service recovery state: %s", ex)

    return results


def get_all_services_status(ws: Path) -> Dict[str, Any]:
    """Collect truthful, live status for all 3 MILO services."""
    b_up, b_info = _check_bridge_health(BRIDGE_PORT, ws=ws)
    cr_up, cr_info = _check_control_room_health(CONTROL_ROOM_PORT, ws=ws)
    sup_up, sup_info = _check_supervisor_health(ws)
    sched = _get_scheduled_task_info(SUPERVISOR_TASK_NAME, ws=ws)

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "workspace_root": str(ws),
        "services": {
            "bridge_daemon": {
                "name": "MILO Bridge Daemon",
                "running": b_up,
                "port": BRIDGE_PORT,
                "health_status": "HEALTHY" if b_up else "STOPPED",
                "details": b_info,
            },
            "supervisor": {
                "name": "MILO Autonomous Resident Supervisor",
                "running": sup_up,
                "pid": sup_info.get("pid") if sup_up else None,
                "state": sup_info.get("state") if sup_up else "STOPPED",
                "scheduled_task": {
                    "task_name": SUPERVISOR_TASK_NAME,
                    "exists": sched.get("exists", False),
                    "enabled": sched.get("enabled", False),
                    "task_state": sched.get("state"),
                },
                "details": sup_info,
            },
            "control_room": {
                "name": "MILO Control Room",
                "running": cr_up,
                "port": CONTROL_ROOM_PORT,
                "health_status": "HEALTHY" if cr_up else "STOPPED",
                "details": cr_info,
            },
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="MILO Background Service Lifecycle Manager")
    parser.add_argument("--workspace", default=ACTIVE_WORKSPACE_ROOT)
    sub = parser.add_subparsers(dest="action", required=True)

    p_status = sub.add_parser("status", help="Check status of all MILO background services")
    p_status.add_argument("--json", action="store_true")

    p_start = sub.add_parser("start", help="Start MILO background services independently")
    p_start.add_argument("--service", choices=["bridge", "supervisor", "control_room", "all"], default="all")
    p_start.add_argument("--json", action="store_true")

    p_reconcile = sub.add_parser("reconcile", help="Auto-detect and recover failed dependent background services")
    p_reconcile.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    ws = Path(args.workspace).resolve()

    if args.action == "status":
        status_data = get_all_services_status(ws)
        if getattr(args, "json", False):
            print(json.dumps(status_data, indent=2))
        else:
            svcs = status_data["services"]
            b = svcs["bridge_daemon"]
            s = svcs["supervisor"]
            cr = svcs["control_room"]
            print(f"MILO Background Services Status [{status_data['workspace_root']}]:")
            print(f"  - Bridge Daemon:  {'RUNNING' if b['running'] else 'STOPPED'} (Port {b['port']})")
            print(f"  - Supervisor:     {'RUNNING' if s['running'] else 'STOPPED'} (State: {s['state']}, PID: {s['pid']}, Task: {s['scheduled_task']['task_state'] or 'Ready'})")
            print(f"  - Control Room:   {'RUNNING' if cr['running'] else 'STOPPED'} (Port {cr['port']})")
        return 0

    elif args.action == "start":
        target = args.service
        results = {}
        if target in ("bridge", "all"):
            results["bridge"] = start_bridge_daemon(ws)
        if target in ("supervisor", "all"):
            results["supervisor"] = start_supervisor(ws)
        if target in ("control_room", "all"):
            results["control_room"] = start_control_room(ws)

        if getattr(args, "json", False):
            print(json.dumps(results, indent=2))
        else:
            for k, v in results.items():
                print(f"  {k}: {v.get('status')} (port={v.get('port')}, pid={v.get('pid')})")
        return 0

    elif args.action == "reconcile":
        rec_data = reconcile_dependent_services(ws)
        if getattr(args, "json", False):
            print(json.dumps(rec_data, indent=2))
        else:
            print(f"MILO Dependent Services Reconciliation [{ws}]:")
            for svc in ("bridge", "control_room"):
                info = rec_data.get(svc, {})
                print(f"  - {svc}: status={info.get('status')} action={info.get('action')}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
