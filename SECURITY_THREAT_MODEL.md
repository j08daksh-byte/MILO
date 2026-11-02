# MILO — Stage 1 Bridge Security Threat Model

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Security Baseline & Risk Assessment for Clipboard Bridge  
**Scope:** Threat modeling, attack surfaces, vulnerability analysis, and mitigation controls for the clipboard-based development bridge.

---

## 1. Threat Modeling Overview

Using the OS clipboard as an inter-process communication (IPC) channel introduces unique security boundaries. Unlike an authenticated network socket with private keys, the Windows clipboard is a **shared system-wide resource**. Any application running under the user's desktop session can read and write to the clipboard.

Therefore, the watcher must operate under a **Zero-Trust Input Model**: every clipboard event is presumed hostile until cryptographically verified, structurally validated, and explicitly confirmed by a human.

---

## 2. Attack Surface Analysis

```mermaid
flowchart TD
    subgraph PotentialThreatActors [Threat Actors & Sources]
        A1[Malicious Webpage via Browser Copy Event]
        A2[Background Malware / Untrusted Local Process]
        A3[Compromised Prompt / Indirect Prompt Injection from Web]
        A4[Accidental User Copy of Unrelated Code Snippet]
    end

    subgraph ClipboardPerimeter [Clipboard Defense Perimeter]
        Gate1{Signature & Magic Header Check}
        Gate2{Strict JSON Schema & Path Traversal Check}
        Gate3{Destructive Command Denylist}
        Gate4{Modal Human Confirmation Dialog}
    end

    subgraph ExecutionPerimeter [Execution Perimeter]
        CLI[Antigravity CLI with Scoped Permissions]
        Sandbox[(Working Directory: E:\MILO Only)]
    end

    A1 -->|Injects text| Gate1
    A2 -->|Pollutes clipboard| Gate1
    A3 -->|Prompt Injection| Gate1
    A4 -->|Copies random text| Gate1

    Gate1 -->|Non-matching text| Ignored[Silently Dropped / Zero Action]
    Gate1 -->|Matches signature| Gate2
    Gate2 -->|Invalid JSON or Path ../| Reject1[Rejected & Logged]
    Gate2 -->|Valid Schema| Gate3
    Gate3 -->|Contains format/del/rm| Reject2[Rejected & Alerted]
    Gate3 -->|Clean Command| Gate4
    Gate4 -->|User Clicks Cancel| Abort[Aborted by User]
    Gate4 -->|User Approves| CLI --> Sandbox
```

---

## 3. Threat Matrix & Concrete Mitigation Controls

| Threat ID | Threat Description & Attack Vector | Impact Severity | Mitigation Control Implemented in Watcher |
| :--- | :--- | :--- | :--- |
| **THREAT-01** | **Accidental Execution of Arbitrary Clipboard Text**: User copies text from an email, article, or terminal. | **Critical** | **Strict Signature Gating**: Watcher evaluates text *only* if it begins with the exact string ```` ```milo-task ```` followed by `"protocol": "MILO_TASK_V1"`. All other text is ignored. |
| **THREAT-02** | **Malicious Website Clipboard Hijacking**: Malicious website uses JavaScript `navigator.clipboard.writeText()` to inject a fake `MILO_TASK_V1` block. | **Critical** | **Mandatory Human Modal Gate**: A native Windows modal dialog appears displaying the task prompt, target files, and a prominent `[Approve]` / `[Cancel]` button. Script will **never** execute autonomously without an active human click. |
| **THREAT-03** | **Path Traversal Escape**: A prompt specifies files outside the workspace (e.g. `allowed_paths: ["C:\\Windows\\System32", "..\\..\\.ssh"]`). | **High** | **Canonical Path Sandboxing**: Watcher resolves all targets using `[System.IO.Path]::GetFullPath()`. If any path does not start with `E:\MILO\`, the task is instantly rejected. |
| **THREAT-04** | **Destructive Command Injection**: Task attempts to execute destructive commands (e.g. `rm -rf`, `format`, `del /s /q`, `diskpart`, `shutdown`). | **Critical** | **Two-Tier Command Denylist**: <br>1. Watcher regex denylist rejects task before execution.<br>2. Antigravity CLI's `~/.gemini/antigravity-cli/settings.json` hard-denies destructive commands at the agent runtime level. |
| **THREAT-05** | **Repository Data Loss**: Agent script introduces bugs or corrupts working tree during a crash or timeout. | **High** | **Anti-Reset Guarantee**: `git reset --hard` and `git clean` are strictly forbidden. The watcher creates timestamped git stashes (`git stash push -m "BACKUP"`) before and after any failure. |
| **THREAT-06** | **Infinite Loop & Resource Exhaustion**: Runaway task consumes CPU, fills memory, or hangs indefinitely. | **Medium** | **Hard Timeout Watchdog**: Process execution is bound to a strict 300-second ceiling (`timeout_seconds`). When elapsed, the watcher kills the PID process tree. |
| **THREAT-07** | **Clipboard Re-Trigger Loop**: Watcher writes `### MILO_RESULT_V1` to clipboard; watcher detects its own output and enters an infinite loop. | **Medium** | **Hash Deduplication & Distinct Header**: Watcher tracks SHA-256 hashes of processed payloads and ignores text starting with `### MILO_RESULT_V1`. |

---

## 4. Modal Human Confirmation Specification

To satisfy Requirement 4 ("Require explicit user confirmation before every task execution initially"), the watcher displays a modal popup using the Windows .NET Forms API:

```powershell
Add-Type -AssemblyName System.Windows.Forms
$dialogText = @"
MILO BRIDGE — EXECUTION APPROVAL REQUIRED

Task ID:      $($task.task_id)
Objective:    $($task.objective)
Target Paths: $($task.allowed_paths -join ', ')
Test Command: $($task.verification_command)

Do you authorize Antigravity CLI to execute this task on E:\MILO?
"@
$dialogTitle = "MILO Security Gate — Authorize Execution?"
$result = [System.Windows.Forms.MessageBox]::Show(
    $dialogText, 
    $dialogTitle, 
    [System.Windows.Forms.MessageBoxButtons]::YesNo, 
    [System.Windows.Forms.MessageBoxIcon]::Question
)
if ($result -ne [System.Windows.Forms.DialogResult]::Yes) {
    Write-Host "[SECURITY] Task execution rejected by user."
    return
}
```

---

## 5. Security Invariants (Rules That Must Never Be Broken)

1. **The Read-Only Default**: The watcher never modifies files on disk outside of invoking `agy.exe` within `E:\MILO`.
2. **The Non-Destructive Invariant**: The watcher never deletes or wipes git history. All recovery is append-only via Git stash.
3. **The Local Isolation Invariant**: The watcher opens zero listening network ports, requires no firewall exceptions, and connects to no external servers.

