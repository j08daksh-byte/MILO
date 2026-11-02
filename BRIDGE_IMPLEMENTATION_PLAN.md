# MILO — Stage 1 Clipboard Bridge Implementation Plan

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Approved for Stage 1 Minimal Architecture  
**Scope:** Engineering blueprint for a zero-dependency local Windows clipboard watcher bridging ChatGPT to Antigravity without cloud tunnels or remote repositories.

---

## 1. Executive Summary & Design Constraints

Stage 1 delivers a secure, local, single-click development bridge between the ongoing ChatGPT conversation and the local Antigravity workspace at `E:\MILO`.

### Core Architectural Mandates:
1. **Zero External Dependencies**: Implemented as a native PowerShell script (`milo_bridge_watcher.ps1`) leveraging Windows built-in `Get-Clipboard` / `Set-Clipboard` and native .NET UI dialogs. Requires **zero pip installs, zero npm packages, and zero external runtime daemons**.
2. **Explicit Signature Verification**: Only clipboard text matching an exact, cryptographically structured `### MILO_TASK_V1` block is ingested. Ordinary copy-paste activity is completely ignored.
3. **Mandatory Human-in-the-Loop Confirmation**: Every task displays a native Windows confirmation dialog showing the task ID, prompt summary, and affected paths before execution.
4. **Work Preservation Guarantee**: **`git reset --hard` and `git clean` are strictly forbidden.** Under any failure, crash, or timeout, uncommitted work is preserved via timestamped git stashes (`git stash push -m "MILO_BACKUP_<timestamp>"`).
5. **Verified Antigravity CLI Execution**: Dispatches tasks through the audited `agy.exe` binary located at `C:\Users\j08da\AppData\Local\agy\bin\agy.exe`.

---

## 2. Dependency Evaluation: PowerShell Native vs. Python

We evaluated whether the clipboard watcher can be built with fewer dependencies than the proposed 40-line Python script:

| Dimension | Native PowerShell (`milo_bridge_watcher.ps1`) | Python Implementation (`milo_bridge.py`) |
| :--- | :--- | :--- |
| **External Dependencies** | **ZERO**. Built into Windows 11. | Requires `pyperclip` or `tkinter` / Win32 `ctypes` bindings. |
| **Clipboard Cmdlets** | Native `Get-Clipboard` and `Set-Clipboard` (PowerShell 5.1/7+). | Requires Windows API calls or third-party wrappers. |
| **User Confirmation Dialog** | Native `[System.Windows.Forms.MessageBox]::Show()`. | Requires `tkinter.messagebox` or `ctypes.windll.user32.MessageBoxW`. |
| **Subprocess Execution** | Native `Start-Process` / `& agy.exe` with process ID tracking. | `subprocess.Popen` / `subprocess.run`. |
| **JSON Parsing** | Built-in `ConvertFrom-Json` and `ConvertTo-Json`. | Built-in `json` module. |
| **Launch Friction** | Double-click or run `powershell -File milo_bridge_watcher.ps1`. | Must invoke specific Python virtualenv (`E:\MILO\.venv`). |
| **Architectural Verdict** | 🟢 **RECOMMENDED**: Pure native PowerShell provides a true zero-dependency footprint. | 🟡 Alternative: Supported if Python ecosystem is strictly mandated. |

---

## 3. Persistent `stream-json` Sessions vs. Separate CLI Processes

Requirement 6 mandates investigating persistent streaming sessions versus discrete processes:

```mermaid
flowchart TD
    subgraph ArchitectureComparison [Execution Architecture Trade-offs]
        subgraph OptionA [Option A: Separate CLI Processes]
            A1[Watcher spawns discrete `agy.exe -p ... --conversation <id>`]
            A2[Subprocess runs -> writes JSON -> terminates]
            A3[Clean memory teardown + absolute crash isolation]
        end
        subgraph OptionB [Option B: Persistent `stream-json` Session]
            B1[Watcher opens persistent bidirectional stdin/stdout pipe]
            B2[Feeds NDJSON turns -> reads streaming event deltas]
            B3[Zero process spawn overhead, but high pipe deadlock risk]
        end
    end
```

| Evaluation Parameter | Separate CLI Processes (`agy -p --output-format json`) | Persistent `stream-json` Session (`--input-format stream-json`) |
| :--- | :--- | :--- |
| **Crash & Fault Isolation** | **Total**: If `agy.exe` crashes, the watcher remains 100% healthy; process exit code is captured cleanly. | **Fragile**: If the persistent process crashes, stdio pipes break with `BrokenPipeError`; watcher must detect and restart. |
| **Timeout & Cancellation** | **Trivial**: Watcher terminates specific Process ID (`Stop-Process -Id $proc.Id -Force`). | **Complex**: Must write cancel tokens or interrupt signals across an active stream. |
| **Resource & Memory Footprint** | **Zero idle memory**: Process exists only while executing a task, then completely frees RAM. | Process remains resident in RAM indefinitely. |
| **Multi-Turn State Recall** | **Full Context Recall**: Guaranteed via `--conversation <id>` (empirically verified in Phase 1 audit). | In-memory conversation state. |
| **Spawn Overhead Latency** | ~1.5–2.5 seconds per task turn (CLI initialization). | Near-zero turn latency (<100ms). |
| **Windows Pipe Stability** | **100% reliable standard output capture**. | Windows named pipes and stdin buffer flushes can cause deadlock if output hangs. |
| **Stage 1 Recommendation** | 🟢 **SELECTED FOR STAGE 1**: Bulletproof reliability, clean timeouts, and zero risk of pipe buffer deadlocks. | ⚪ Deferred to Stage 2 optimization if latency becomes a user concern. |

---

## 4. End-to-End Data Flow

```mermaid
sequenceDiagram
    autonumber
    actor User as User (in ChatGPT)
    participant ChatGPT as ChatGPT Session
    participant Clip as Windows OS Clipboard
    participant Watcher as Native PowerShell Watcher (`milo_bridge_watcher.ps1`)
    participant Dialog as Windows Confirmation Dialog
    participant AGY as Antigravity CLI (`agy.exe`)
    participant Repo as Local Git Repository (`E:\MILO`)

    Note over ChatGPT,User: Step 1: Task Generation
    ChatGPT->>User: Formats structured `### MILO_TASK_V1` block
    User->>Clip: Clicks "Copy" button in ChatGPT UI

    Note over Clip,Watcher: Step 2: Signature Detection
    loop Every 500ms
        Watcher->>Clip: Polls clipboard text
    end
    Clip-->>Watcher: Text starting with `### MILO_TASK_V1`
    
    Note over Watcher,Dialog: Step 3: Schema Validation & Security Gate
    Watcher->>Watcher: Validates JSON schema & asserts paths within `E:\MILO`
    Watcher->>Dialog: Spawns modal confirmation (Prompt, Target, Risk)
    alt User Clicks "Cancel"
        Dialog-->>Watcher: Denied
        Watcher->>Watcher: Clears cached hash; resumes polling
    else User Clicks "Approve"
        Dialog-->>Watcher: Approved
    end

    Note over Watcher,AGY: Step 4: Execution & Safety Snapshot
    Watcher->>Repo: Checks git status (warns if uncommitted changes exist)
    Watcher->>AGY: Spawns `agy.exe -p ... --output-format json` (Timeout: 300s)
    AGY->>Repo: Performs file edits / tests
    AGY-->>Watcher: Returns structured JSON result

    Note over Watcher,Clip: Step 5: Git Diff Capture & Clipboard Output
    Watcher->>Repo: Executes `git status --porcelain` & `git diff`
    Watcher->>Watcher: Formats `### MILO_RESULT_V1` markdown report
    Watcher->>Clip: Writes report to clipboard via `Set-Clipboard`
    Watcher->>Watcher: Plays native Windows chime (`[System.Media.SystemSounds]::Asterisk.Play()`)
    User->>ChatGPT: Presses Ctrl+V to paste verified result
```

---

## 5. Specification of Task and Result Schemas

### 5.1 Inbound Task Schema (`### MILO_TASK_V1`)
ChatGPT outputs a single markdown code block with the exact header `milo-task`:

````markdown
```milo-task
{
  "protocol": "MILO_TASK_V1",
  "task_id": "MILO-2026-001",
  "conversation_id": "optional-resume-uuid",
  "objective": "Concise 1-line description of task",
  "prompt": "Detailed instruction passed to Antigravity CLI",
  "allowed_paths": [
    "E:\\MILO\\src",
    "E:\\MILO\\tests"
  ],
  "verification_command": "powershell -Command \"py -m pytest tests/test_vault.py\"",
  "timeout_seconds": 300
}
```
````

### 5.2 Outbound Result Schema (`### MILO_RESULT_V1`)
The watcher synthesizes the report and places it on the clipboard:

````markdown
### MILO_RESULT_V1
- **Task ID:** MILO-2026-001
- **Status:** SUCCESS | FAILED | TIMEOUT | CANCELLED
- **Conversation ID:** a78c4207-2ad5-4779-8d94-51037b1e01ba
- **Duration:** 14.2 seconds
- **Token Usage:** 12,450 tokens (Prompt: 11,800, Output: 650)

#### 1. CLI Execution Summary
[Synthesized response from agy.exe]

#### 2. Verification Command Output
```
Command: py -m pytest tests/test_vault.py
Exit Code: 0
Output:
===== 3 passed in 0.42s =====
```

#### 3. Workspace Changes (Git Diff)
```diff
--- a/src/vault.py
+++ b/src/vault.py
@@ -10,2 +10,4 @@
+def get_secret(key: str) -> str:
+    return keyring.get_password("milo", key)
```
````

---

## 6. Work Preservation Protocol (The Anti-Reset Guarantee)

In strict adherence to Requirement 11:
> **`git reset --hard` and `git clean` are strictly forbidden under all conditions.**

### The 4 Failure Scenarios & Preservation Rules:
1. **Pre-Existing Dirty State**: If uncommitted edits exist before the task starts, the watcher logs:
   `[WARN] Uncommitted files detected. Stashing safe snapshot.`
   It runs `git stash push -m "MILO_PRE_TASK_SNAPSHOT_<timestamp>"` so the developer's work is 100% preserved in the git reflog.
2. **Task Execution Failure**: If `agy.exe` fails or throws an error:
   - Any modified files are left untouched in the working directory for user inspection.
   - A backup stash is created: `git stash create`, and the SHA is recorded in the result report.
3. **Execution Timeout (Exceeding 300s)**:
   - The watcher terminates the `agy.exe` process tree.
   - It captures `git diff` of any partial edits performed before the timeout.
   - It creates a dedicated branch: `git checkout -b timeout-backup-<timestamp>` or stashes the partial work. No files are deleted.
4. **Laptop Sleep / Suspend during Execution**:
   - The watcher uses wall-clock timestamps. If the laptop wakes and the duration exceeded the timeout, the watcher flags `STATUS: ABORTED_DUE_TO_SLEEP`, preserves all uncommitted files, and notifies the user.

---

## 7. Financial & Resource Footprint

| Category | Item | Setup Cost | Monthly Cost |
| :--- | :--- | :--- | :--- |
| **Software Infrastructure** | Native PowerShell script (`milo_bridge_watcher.ps1`) | **₹0.00** | **₹0.00** |
| **Dependencies** | Built-in Windows cmdlets & .NET Framework | **₹0.00** | **₹0.00** |
| **Cloud Services** | None (Zero cloud tunnels, zero external servers) | **₹0.00** | **₹0.00** |
| **Antigravity CLI** | Uses local platform agent session quota | **₹0.00** | **₹0.00** |
| **Total Expenditure** | — | **₹0.00** | **₹0.00** |

