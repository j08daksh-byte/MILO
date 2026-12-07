"""
MILO Practical Scoped Windows App Control (Q7).

Reuses built-in Windows UI Automation (.NET System.Windows.Automation)
without external installs or global keyboard hooks. Strictly restricted to
benign disposable `.txt` scratch documents opened in `notepad.exe`.
"""

from __future__ import annotations

import base64
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Union

from ..paths import assert_dev_path_contained


class ScopedWindowsAppOperator:
    """Strictly allowlisted Windows UI Automation operator for disposable local documents."""

    ALLOWED_APPS = frozenset({"notepad.exe"})

    def __init__(self, workspace_root: Union[str, Path]):
        self.ws = Path(workspace_root).resolve()
        self.scratch_dir = assert_dev_path_contained(self.ws / "data" / "scratch", self.ws)
        self.scratch_dir.mkdir(parents=True, exist_ok=True)

    def validate_target_document(self, file_path: Union[str, Path], *, app_name: str = "notepad.exe") -> Path:
        clean_app = Path(app_name).name.lower()
        if clean_app not in self.ALLOWED_APPS:
            raise PermissionError(f"Application '{app_name}' is not in allowlist {sorted(self.ALLOWED_APPS)}.")
        raw = Path(file_path)
        candidate = (raw if raw.is_absolute() else (self.ws / raw)).resolve()
        if candidate.is_symlink() or candidate.suffix.lower() != ".txt":
            raise PermissionError(f"Target must be a non-symlink .txt document: {candidate}")
        inside_ws = candidate.is_relative_to(self.ws)
        if inside_ws:
            if not candidate.is_relative_to((self.ws / "data").resolve()):
                raise PermissionError(
                    f"Document '{candidate}' outside workspace data/ scratch directory; source/personal files blocked."
                )
        else:
            tmp_root = Path(tempfile.gettempdir()).resolve()
            if not candidate.is_relative_to(tmp_root):
                raise PermissionError(
                    f"Document '{candidate}' outside workspace data/ or OS temp scratch directory; personal files blocked."
                )
        if not candidate.exists():
            raise FileNotFoundError(f"Disposable document does not exist: {candidate}")
        return candidate

    def inspect_and_append_document(
        self,
        file_path: Union[str, Path],
        *,
        append_line: Optional[str] = None,
        app_name: str = "notepad.exe",
        timeout_seconds: float = 25.0,
    ) -> Dict[str, Any]:
        """
        Launch `notepad.exe` against a disposable `.txt` scratch file, locate its
        live UI Automation window by exact document filename, read its UIA
        Document/Text content, optionally perform a scoped edit/save, and close PID.
        """
        doc = self.validate_target_document(file_path, app_name=app_name)
        doc_literal = str(doc).replace("'", "''")
        doc_name_b64 = base64.b64encode(doc.name.encode("utf-8")).decode("ascii")
        append_b64 = base64.b64encode(str(append_line).encode("utf-8")).decode("ascii") if append_line is not None else ""

        ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$targetName = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{doc_name_b64}'))
$stub = Start-Process -FilePath 'notepad.exe' -ArgumentList '"{doc_literal}"' -PassThru
$winPid = 0
try {{
    $root = $null
    $deadline = (Get-Date).AddSeconds(12)
    while ($null -eq $root -and (Get-Date) -lt $deadline) {{
        Start-Sleep -Milliseconds 250
        $children = [System.Windows.Automation.AutomationElement]::RootElement.FindAll(
            [System.Windows.Automation.TreeScope]::Children,
            [System.Windows.Automation.Condition]::TrueCondition
        )
        foreach ($c in $children) {{
            $nm = $c.Current.Name
            if ($nm -and $nm -like "*$targetName*") {{
                $root = $c
                $winPid = [int]$c.Current.ProcessId
                break
            }}
        }}
    }}
    if ($null -eq $root) {{ throw "Timed out waiting for Notepad UIA window matching '$targetName'." }}
    $winTitle = $root.Current.Name

    $condDoc = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Document
    )
    $condEdit = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Edit
    )
    $textEl = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condDoc)
    if ($null -eq $textEl) {{
        $textEl = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condEdit)
    }}
    if ($null -eq $textEl) {{ throw "No UIA Document/Edit control found in Notepad." }}

    $readText = {{
        param($el)
        $patObj = $null
        if ($el.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$patObj)) {{
            return $patObj.DocumentRange.GetText(-1)
        }}
        if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$patObj)) {{
            return $patObj.Current.Value
        }}
        return ""
    }}

    $beforeText = & $readText $textEl
    $updated = $false
    $afterText = $beforeText
    if ('{append_b64}' -ne '') {{
        $newLine = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{append_b64}'))
        $patVal = $null
        if ($textEl.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$patVal) -and -not $patVal.Current.IsReadOnly) {{
            $targetContent = if ([string]::IsNullOrEmpty($beforeText)) {{ $newLine }} else {{ $beforeText.TrimEnd("`r","`n") + "`r`n" + $newLine }}
            $patVal.SetValue($targetContent)
            Start-Sleep -Milliseconds 200
            $afterText = & $readText $textEl
            $updated = $true
        }} else {{
            # Focus exact UIA Document element (no global hooks), append text, then save via UIA File -> Save MenuItem
            $textEl.SetFocus()
            Start-Sleep -Milliseconds 300
            Add-Type -AssemblyName System.Windows.Forms
            [System.Windows.Forms.SendKeys]::SendWait('^{{END}}{{ENTER}}' + $newLine)
            Start-Sleep -Milliseconds 250
            $afterText = & $readText $textEl
            $updated = $true

            $condMenu = New-Object System.Windows.Automation.PropertyCondition(
                [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
                [System.Windows.Automation.ControlType]::MenuItem
            )
            $menus = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condMenu)
            foreach ($m in $menus) {{
                if ($m.Current.Name -eq 'File') {{
                    $exp = $null
                    $inv = $null
                    if ($m.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$exp)) {{
                        $exp.Expand()
                    }} elseif ($m.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$inv)) {{
                        $inv.Invoke()
                    }}
                    Start-Sleep -Milliseconds 400
                    $subMenus = [System.Windows.Automation.AutomationElement]::RootElement.FindAll(
                        [System.Windows.Automation.TreeScope]::Descendants,
                        $condMenu
                    )
                    foreach ($sm in $subMenus) {{
                        if ($sm.Current.ProcessId -eq $winPid -and $sm.Current.Name -eq 'Save') {{
                            $sInv = $null
                            if ($sm.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$sInv)) {{
                                $sInv.Invoke()
                                Start-Sleep -Milliseconds 1000
                                break
                            }}
                        }}
                    }}
                    break
                }}
            }}
        }}
    }}
    [ordered]@{{
        pid = $winPid
        control_type = $textEl.Current.ControlType.ProgrammaticName
        window_title = $winTitle
        before_text = $beforeText
        after_text = $afterText
        updated = $updated
    }} | ConvertTo-Json -Compress
}} finally {{
    if ($winPid -gt 0) {{
        Stop-Process -Id $winPid -Force -ErrorAction SilentlyContinue
    }}
    if ($stub -and -not $stub.HasExited) {{
        Stop-Process -Id $stub.Id -Force -ErrorAction SilentlyContinue
    }}
}}
"""
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            creationflags=cflags,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Windows UIA operation failed (rc={proc.returncode}): {proc.stderr or proc.stdout}")
        data = json.loads((proc.stdout or "").strip().splitlines()[-1])
        disk_text = doc.read_text(encoding="utf-8", errors="replace")
        return {
            "status": "COMPLETED",
            "app": "notepad.exe",
            "document_path": str(doc),
            "pid": data.get("pid"),
            "control_type": data.get("control_type"),
            "window_title": data.get("window_title"),
            "before_text": data.get("before_text"),
            "after_text": data.get("after_text"),
            "updated": bool(data.get("updated")),
            "disk_verified_text": disk_text,
        }
