"""
MILO M13 Control Room — Single-Click Desktop Window & Local Server Launcher.

Launches the FastAPI Control Room strictly on 127.0.0.1:<port> inside a
standalone Edge app window (--app=... --user-data-dir=...) with zero OS startup
modifications and zero external network exposure.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, is_production_root


def find_free_loopback_port(preferred: int = 8766) -> int:
    for port in (preferred, 8767, 8768, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if sys.platform != "win32":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("Unable to bind a local loopback port on 127.0.0.1.")


def find_app_browser_exe() -> Optional[Path]:
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if c.exists() and c.is_file():
            return c
    for name in ("msedge.exe", "msedge", "chrome.exe", "chrome"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _check_healthz(port: int, timeout: float = 0.6) -> bool:
    url = f"http://127.0.0.1:{port}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("status") == "ok" and data.get("service") == "milo-control-room"
    except Exception:
        return False


def _resolve_pythonw_exe() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        return exe
    cand = exe.with_name("pythonw.exe")
    if cand.exists():
        return cand
    return exe


def run_server_blocking(ws: Path, port: int, session_token: str) -> int:
    import traceback
    try:
        import uvicorn
        from core.control_room.server import create_app

        # Guard against pythonw.exe None streams on Windows
        if sys.stdin is None:
            sys.stdin = open(os.devnull, "r", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")

        session_file = assert_dev_path_contained(ws / "data" / "control_room" / "session.json", ws)
        _atomic_write_json(
            session_file,
            {
                "host": "127.0.0.1",
                "port": port,
                "pid": os.getpid(),
                "token": session_token,
                "started_at": datetime.now(timezone.utc).isoformat(),
            },
        )

        import logging
        from logging.handlers import RotatingFileHandler
        log_path = ws / "data" / "control_room" / "server.log"
        file_handler = RotatingFileHandler(str(log_path), maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        root_logger.addHandler(file_handler)
        root_logger.info("MILO Control Room server starting on pid=%d port=%d", os.getpid(), port)

        root_logger.info("Calling create_app...")
        app = create_app(workspace_root=ws, session_token=session_token)
        root_logger.info("App created. Setting up uvicorn.Config...")
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="info",
            access_log=False,
            log_config=None,
        )
        server = uvicorn.Server(config)
        import contextlib
        server.capture_signals = lambda: contextlib.nullcontext()
        root_logger.info("Calling server.run()...")
        server.run()
        root_logger.info("server.run() returned cleanly!")
        return 0
    except BaseException as ex:
        if 'root_logger' in locals():
            root_logger.exception("Exception in run_server_blocking: %s", ex)
        crash_log = ws / "data" / "control_room" / "crash.log"
        with open(crash_log, "w", encoding="utf-8") as f:
            traceback.print_exc(file=f)
            f.write(f"\nExited with: {type(ex).__name__}: {ex}\n")
        raise
    finally:
        if 'root_logger' in locals():
            root_logger.info("Exiting run_server_blocking (pid=%d)", os.getpid())


def _kill_pid_safe(pid: int) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    try:
        if sys.platform == "win32":
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                creationflags=cflags,
                check=False,
            )
        else:
            os.kill(pid, 15)
    except Exception:
        pass


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == 259  # STILL_ACTIVE
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def ensure_background_supervisor(ws: Path, *, poll_interval: int = 10) -> Dict[str, Any]:
    """Ensure MILO's persistent dev background supervisor is running, recovering it if absent."""
    if is_production_root(ws):
        raise PermissionError(f"Refusing to start background supervisor for production '{ws}'.")

    health_file = assert_dev_path_contained(ws / "data" / "worker_jobs" / "runner_health.json", ws)
    if health_file.exists():
        try:
            data = json.loads(health_file.read_text(encoding="utf-8"))
            pid = int(data.get("pid") or 0)
            if _is_pid_alive(pid):
                return {"status": "already_running", "pid": pid, "recovered": False}
        except Exception:
            pass

    worker_script = DEV_ROOT / "scripts" / "run_milo_supervised_worker.py"
    if not worker_script.exists():
        return {"status": "missing_script", "pid": None, "recovered": False}

    py_exe = Path(sys.executable)
    if sys.platform == "win32":
        pyw = py_exe.with_name("pythonw.exe")
        if pyw.exists():
            py_exe = pyw

    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    sup_log = assert_dev_path_contained(ws / "data" / "worker_jobs" / "launcher_supervisor.log", ws)
    sup_log.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with open(sup_log, "a", encoding="utf-8") as log_f:
        proc = subprocess.Popen(
            [
                str(py_exe),
                "-B",
                str(worker_script),
                "--workspace",
                str(ws),
                "--resident",
                "--poll-interval",
                str(int(poll_interval)),
                "--below-normal",
                "--inbox-only",
            ],
            cwd=str(ws),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_f,
            stderr=log_f,
            close_fds=(sys.platform != "win32"),
            creationflags=creationflags,
        )
    return {"status": "started", "pid": int(proc.pid), "recovered": True}


def launch_control_room(
    ws: Path,
    *,
    preferred_port: int = 8766,
    open_browser: bool = True,
    wait_seconds: float = 15.0,
    rotate_token: bool = False,
    ensure_supervisor: bool = False,
) -> Dict[str, Any]:
    if is_production_root(ws):
        raise PermissionError(f"Refusing to launch Control Room for production '{ws}'.")

    supervisor_info: Optional[Dict[str, Any]] = None
    if ensure_supervisor:
        supervisor_info = ensure_background_supervisor(ws)

    session_file = assert_dev_path_contained(ws / "data" / "control_room" / "session.json", ws)
    port: Optional[int] = None
    token: Optional[str] = None
    persisted_token: Optional[str] = None
    reused = False

    if session_file.exists():
        try:
            existing = json.loads(session_file.read_text(encoding="utf-8"))
            e_port = int(existing.get("port") or 0)
            e_pid = int(existing.get("pid") or 0)
            e_token = str(existing.get("token") or "")
            if e_token and not rotate_token:
                persisted_token = e_token
            if rotate_token and e_pid > 0:
                _kill_pid_safe(e_pid)
                time.sleep(0.3)
            elif e_port > 0 and e_token and _check_healthz(e_port):
                port = e_port
                token = e_token
                reused = True
        except Exception:
            pass

    if not reused:
        port = find_free_loopback_port(preferred_port)
        token = persisted_token or secrets.token_urlsafe(32)
        py_exe = _resolve_pythonw_exe()
        env = os.environ.copy()
        env["MILO_CR_SESSION_TOKEN"] = token
        creationflags = 0
        if sys.platform == "win32":
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        log_path = assert_dev_path_contained(ws / "data" / "control_room" / "server.log", ws)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as log_f:
            subprocess.Popen(
                [
                    str(py_exe),
                    str(Path(__file__).resolve()),
                    "--workspace",
                    str(ws),
                    "--serve-only",
                    "--port",
                    str(port),
                ],
                cwd=str(ws),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_f,
                stderr=log_f,
                close_fds=(sys.platform != "win32"),
                creationflags=creationflags,
            )

        deadline = time.monotonic() + wait_seconds
        ready = False
        while time.monotonic() < deadline:
            if _check_healthz(port):
                ready = True
                break
            time.sleep(0.15)
        if not ready:
            raise TimeoutError(f"MILO Control Room server failed to become ready on 127.0.0.1:{port}.")

    assert port is not None and token is not None
    bootstrap_url = f"http://127.0.0.1:{port}/?bootstrap={token}"
    browser_mode = "none"
    if open_browser:
        browser_exe = find_app_browser_exe()
        if browser_exe is not None:
            profile_dir = assert_dev_path_contained(
                ws / "data" / "control_room" / "edge_profile", ws
            )
            profile_dir.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                [
                    str(browser_exe),
                    f"--app={bootstrap_url}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1420,900",
                    "--new-window",
                ],
                cwd=str(ws),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            browser_mode = f"app_window:{browser_exe.name}"
        else:
            import webbrowser

            webbrowser.open(bootstrap_url)
            browser_mode = "default_webbrowser"

    return {
        "host": "127.0.0.1",
        "port": port,
        "reused_existing": reused,
        "browser_mode": browser_mode,
        "session_file": str(session_file),
        "supervisor": supervisor_info,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Launch MILO Control Room Desktop Window")
    parser.add_argument("--workspace", default=ACTIVE_WORKSPACE_ROOT)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--serve-only", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--rotate-token", action="store_true", help="Rotate session bearer token and restart server")
    parser.add_argument("--ensure-supervisor", action="store_true", help="Ensure background supervisor is alive")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    ws = Path(args.workspace).resolve()
    if is_production_root(ws):
        print(f"ERROR: Production root '{ws}' is read-only.", file=sys.stderr)
        return 2

    if args.serve_only:
        tok = os.environ.get("MILO_CR_SESSION_TOKEN") or ""
        if not tok and not args.rotate_token:
            sf = assert_dev_path_contained(ws / "data" / "control_room" / "session.json", ws)
            if sf.exists():
                try:
                    tok = str(json.loads(sf.read_text(encoding="utf-8")).get("token") or "").strip()
                except Exception:
                    tok = ""
        if not tok:
            tok = secrets.token_urlsafe(32)
        return run_server_blocking(ws, args.port, tok)

    info = launch_control_room(
        ws,
        preferred_port=args.port,
        open_browser=not args.no_browser,
        rotate_token=bool(args.rotate_token),
        ensure_supervisor=bool(args.ensure_supervisor),
    )
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print(f"MILO Control Room running on http://127.0.0.1:{info['port']} ({info['browser_mode']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

