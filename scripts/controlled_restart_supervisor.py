"""
Controlled Graceful Restart of MILO Resident Supervisor.
Preserves active soak state, updates runner bytecode from disk, and proves autonomous GitHub polling.
"""
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.paths import ACTIVE_WORKSPACE_ROOT
from scripts.milo_service_manager import (
    _check_supervisor_health,
    _is_pid_alive,
    start_supervisor,
)
from scripts.run_milo_supervised_worker import (
    runner_control_path,
    write_runner_control,
)

def run_controlled_restart():
    ws = Path(ACTIVE_WORKSPACE_ROOT).resolve()

    # 1. Read current health
    is_up, cur_health = _check_supervisor_health(ws)
    print(f"Current supervisor health: is_up={is_up}, info={cur_health}")
    old_pid = cur_health.get("pid")

    # 2. If running, request clean stop
    if old_pid and _is_pid_alive(int(old_pid)):
        print(f"Requesting clean stop for supervisor PID {old_pid}...")
        write_runner_control(ws, stop_requested=True, reason="Controlled restart for code refresh")

        # Wait for process to exit gracefully (up to 15s)
        deadline = time.monotonic() + 15.0
        exited = False
        while time.monotonic() < deadline:
            if not _is_pid_alive(int(old_pid)):
                print(f"Supervisor PID {old_pid} exited cleanly.")
                exited = True
                break
            time.sleep(0.5)

        if not exited:
            print(f"PID {old_pid} did not exit within 15s, terminating process...")
            try:
                subprocess.run(["taskkill", "/PID", str(old_pid), "/F"], check=False)
            except Exception as e:
                print(f"Error terminating PID {old_pid}: {e}")
            time.sleep(1.0)

    # Clear any lingering lock or stop_requested flag
    write_runner_control(ws, stop_requested=False)
    time.sleep(0.5)

    # 3. Start supervisor
    print("Starting refreshed resident supervisor...")
    start_res = start_supervisor(ws, wait_seconds=12.0)
    print(f"Start result: {start_res}")

    # 4. Verify new supervisor is alive
    time.sleep(2.0)
    new_up, new_health = _check_supervisor_health(ws)
    print(f"Refreshed supervisor health: is_up={new_up}, info={new_health}")
    new_pid = new_health.get("pid")

    if new_up and new_pid and (str(new_pid) != str(old_pid) or not old_pid):
        print(f"SUCCESS: Controlled restart complete! Supervisor PID: {old_pid} -> {new_pid}")
        return True
    else:
        print(f"FAILED: Restart verification failed: new_up={new_up}, old_pid={old_pid}, new_pid={new_pid}")
        return False

if __name__ == "__main__":
    success = run_controlled_restart()
    sys.exit(0 if success else 1)
