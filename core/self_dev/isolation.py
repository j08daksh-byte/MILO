"""
MILO Core Self-Development — OS-Level Isolation & Sandbox Verification.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import IsolationMode, IsolationProfile

logger = logging.getLogger("milo.self_dev.isolation")


class OSIsolationManager:
    """
    Manages OS-level sandboxing, Windows Sandbox detection, and safe execution constraints.
    
    Adheres strictly to Founder Decision 2:
    - Never treat directory isolation / worktrees as an OS security boundary.
    - Empirically verify OS sandbox presence.
    - If genuine OS isolation is absent, enforce SUPERVISED_RESTRICTED execution mode.
    """

    WINDOWS_SANDBOX_PATH = Path(r"C:\Windows\System32\WindowsSandbox.exe")

    def __init__(self, workspace_root: str = r"E:\MILO"):
        self.workspace_root = Path(workspace_root).resolve()

    def detect_windows_sandbox(self) -> bool:
        """
        Empirically check whether Windows Sandbox binary exists on the host system.
        Note: Windows 11 Home editions omit WindowsSandbox.exe by default.
        """
        if self.WINDOWS_SANDBOX_PATH.exists():
            return True
        return bool(shutil.which("WindowsSandbox.exe") or shutil.which("WindowsSandbox"))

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

        wsb_content = f"""<Configuration>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>{mapped_folder}</HostFolder>
      <SandboxFolder>C:\\MILO_Dev</SandboxFolder>
      <ReadOnly>{ro_str}</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <Networking>Disable</Networking>{cmd_xml}
</Configuration>"""
        return wsb_content

    def evaluate_isolation_profile(self, dev_workspace_path: Path) -> IsolationProfile:
        """
        Evaluate and return the effective isolation profile for self-development tasks.
        Enforces SUPERVISED_RESTRICTED when native OS sandbox is absent.
        """
        has_sandbox = self.detect_windows_sandbox()
        os_name = sys.platform

        if has_sandbox:
            mode = IsolationMode.WINDOWS_SANDBOX
            notes = "Genuine Windows Sandbox VM detected. Untrusted code can execute inside disposable container."
        else:
            mode = IsolationMode.SUPERVISED_RESTRICTED
            notes = (
                "Native OS Sandbox (WindowsSandbox.exe) NOT present on Windows 11 Home host. "
                "Execution strictly restricted to SUPERVISED_RESTRICTED mode. "
                "Untrusted code must NOT execute with host user privileges."
            )

        profile = IsolationProfile(
            mode=mode,
            is_os_sandbox_active=has_sandbox,
            workspace_path=str(dev_workspace_path),
            host_os=os_name,
            network_enabled=False,
            notes=notes,
        )
        logger.info(f"Isolation Profile Evaluated: Mode={profile.mode.value}, OSSandbox={has_sandbox}")
        return profile

