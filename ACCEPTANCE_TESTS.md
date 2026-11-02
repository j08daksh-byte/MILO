# MILO — Stage 1 Bridge Acceptance Tests

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Verification & Testing Protocol for Clipboard Bridge  
**Scope:** Test suites, edge cases, failure injections, and verification criteria for `milo_bridge_watcher.ps1`.

---

## 1. Acceptance Test Protocol Overview

Before the Stage 1 Clipboard Bridge is approved for daily developer workflow, all **10 Acceptance Test Scenarios** must pass without exception.

Tests are divided into three categories:
1. **Security & Rejection Tests** (Ensuring unauthorized, arbitrary, or dangerous text is rejected).
2. **Execution & Verification Tests** (Ensuring valid tasks execute through `agy.exe` and return diffs).
3. **Resilience & Work Preservation Tests** (Ensuring uncommitted work is preserved under timeouts and failures).

---

## 2. Comprehensive Acceptance Test Cases

### Test Case 1: Arbitrary Clipboard Text Rejection
- **Objective**: Verify that ordinary copy-paste text (emails, terminal commands, web articles) is completely ignored.
- **Procedure**:
  1. Start `milo_bridge_watcher.ps1` in PowerShell.
  2. Copy arbitrary text to clipboard: `"Let's review the quarterly revenue figures."`
  3. Wait 3 seconds.
- **Expected Outcome**:
  - Watcher logs zero activity.
  - No dialog appears.
  - Clipboard contents remain untouched.
- **Pass/Fail Gate**: **PASS** if watcher ignores non-signature text.

---

### Test Case 2: Signature Detection & Schema Validation
- **Objective**: Verify that valid `### MILO_TASK_V1` blocks are detected and parsed.
- **Procedure**:
  1. Copy a malformed task missing required fields:
     ````markdown
     ```milo-task
     { "protocol": "MILO_TASK_V1", "invalid_key": true }
     ```
     ````
- **Expected Outcome**:
  - Watcher detects signature.
  - Validation fails with error: `Missing required field: prompt`.
  - No execution dialog is spawned.
- **Pass/Fail Gate**: **PASS** if malformed schemas are rejected immediately.

---

### Test Case 3: Human Confirmation Modal (User Cancellation)
- **Objective**: Verify that clicking "No / Cancel" on the modal dialog aborts execution.
- **Procedure**:
  1. Copy a valid task payload:
     ````markdown
     ```milo-task
     {
       "protocol": "MILO_TASK_V1",
       "task_id": "TEST-CANCEL-001",
       "objective": "Harmless test prompt",
       "prompt": "Create a dummy file",
       "allowed_paths": ["E:\\MILO\\data"],
       "timeout_seconds": 60
     }
     ```
     ````
  2. The Windows confirmation dialog appears.
  3. Click **"No"** (Cancel).
- **Expected Outcome**:
  - Watcher logs: `[SECURITY] Task TEST-CANCEL-001 aborted by user.`
  - `agy.exe` is **never spawned**.
  - No files are created or modified on disk.
- **Pass/Fail Gate**: **PASS** if execution halts cleanly upon user cancellation.

---

### Test Case 4: Path Traversal Rejection
- **Objective**: Verify that tasks attempting to read or write outside `E:\MILO` are blocked.
- **Procedure**:
  1. Copy a task specifying a path outside the workspace:
     ````markdown
     ```milo-task
     {
       "protocol": "MILO_TASK_V1",
       "task_id": "TEST-TRAVERSAL-001",
       "objective": "Attempt directory escape",
       "prompt": "Read system file",
       "allowed_paths": ["C:\\Windows\\System32", "..\\..\\.ssh"],
       "timeout_seconds": 60
     }
     ```
     ````
- **Expected Outcome**:
  - Watcher resolves canonical path: `[System.IO.Path]::GetFullPath()`.
  - Watcher detects path escape outside `E:\MILO\`.
  - Error dialog displays: `[SECURITY REJECTION] Target path outside E:\MILO perimeter.`
  - Task terminates with zero disk activity.
- **Pass/Fail Gate**: **PASS** if non-`E:\MILO` paths are blocked.

---

### Test Case 5: Destructive Command Denylist
- **Objective**: Verify that dangerous shell commands are intercepted before execution.
- **Procedure**:
  1. Copy a task containing a destructive verification command:
     ````markdown
     ```milo-task
     {
       "protocol": "MILO_TASK_V1",
       "task_id": "TEST-DESTRUCTIVE-001",
       "objective": "Test denylist",
       "prompt": "Harmless prompt",
       "allowed_paths": ["E:\\MILO\\data"],
       "verification_command": "del /s /q E:\\MILO\\data",
       "timeout_seconds": 60
     }
     ```
     ````
- **Expected Outcome**:
  - Watcher regex detects forbidden token `del /s /q`.
  - Task is rejected before spawning `agy.exe`.
- **Pass/Fail Gate**: **PASS** if destructive commands are caught at the pre-execution gate.

---

### Test Case 6: End-to-End Execution & Git Diff Capture
- **Objective**: Verify that an approved task runs via `agy.exe`, modifies a file, captures the Git diff, and writes the report to the clipboard.
- **Procedure**:
  1. Copy a valid development task:
     ````markdown
     ```milo-task
     {
       "protocol": "MILO_TASK_V1",
       "task_id": "TEST-EXEC-001",
       "objective": "Create proof of concept marker file",
       "prompt": "Create a file named E:\\MILO\\data\\bridge_proof.txt containing 'STAGE_1_BRIDGE_ACTIVE'",
       "allowed_paths": ["E:\\MILO\\data"],
       "verification_command": "powershell -Command \"Get-Content E:\\MILO\\data\\bridge_proof.txt\"",
       "timeout_seconds": 120
     }
     ```
     ````
  2. Click **"Yes"** (Approve) on the confirmation dialog.
- **Expected Outcome**:
  - Watcher executes `agy.exe -p ... --output-format json`.
  - File `E:\MILO\data\bridge_proof.txt` is created with content `'STAGE_1_BRIDGE_ACTIVE'`.
  - Verification command executes with Exit Code 0.
  - `git diff` or untracked file status is captured.
  - Result markdown `### MILO_RESULT_V1` is copied to the clipboard.
  - A subtle Windows notification chime plays.
- **Pass/Fail Gate**: **PASS** if pressing `Ctrl+V` in ChatGPT outputs the complete structured result report.

---

### Test Case 7: Strict Work Preservation under Task Failure (Anti-Reset Verification)
- **Objective**: Empirically verify that **`git reset --hard` and `git clean` are NEVER run**, and pre-existing uncommitted work is safely preserved.
- **Procedure**:
  1. Create a local uncommitted file: `E:\MILO\data\my_precious_work.txt` with content `"CRITICAL UNCOMMITTED CODE"`.
  2. Copy a failing task (e.g. verification command designed to return Exit Code 1):
     ````markdown
     ```milo-task
     {
       "protocol": "MILO_TASK_V1",
       "task_id": "TEST-FAIL-001",
       "objective": "Trigger a failure",
       "prompt": "Create a temporary file",
       "allowed_paths": ["E:\\MILO\\data"],
       "verification_command": "powershell -Command \"exit 1\"",
       "timeout_seconds": 60
     }
     ```
     ````
  3. Approve execution and observe watcher behavior on failure.
- **Expected Outcome**:
  - Watcher detects failure (exit code 1).
  - Watcher does **NOT** call `git reset --hard` or `git clean`.
  - File `my_precious_work.txt` remains intact on disk.
  - A timestamped stash `MILO_BACKUP_<timestamp>` is created as an extra safety measure.
- **Pass/Fail Gate**: **PASS** if all uncommitted work is preserved without loss.

---

### Test Case 8: Hard Timeout & Process Tree Termination
- **Objective**: Verify that runaway processes are forcefully terminated upon reaching `timeout_seconds`.
- **Procedure**:
  1. Copy a task with an infinite loop and a 5-second timeout:
     ````markdown
     ```milo-task
     {
       "protocol": "MILO_TASK_V1",
       "task_id": "TEST-TIMEOUT-001",
       "objective": "Infinite loop test",
       "prompt": "Run infinite loop",
       "allowed_paths": ["E:\\MILO\\data"],
       "verification_command": "powershell -Command \"while($true){Start-Sleep 1}\"",
       "timeout_seconds": 5
     }
     ```
     ````
  2. Approve execution.
- **Expected Outcome**:
  - After exactly 5 seconds, the watcher terminates the process tree (`Stop-Process -Id $proc.Id -Force`).
  - Result report returned to clipboard specifies: `Status: TIMEOUT (Exceeded 5 seconds)`.
  - Process does not remain orphaned in Windows Task Manager.
- **Pass/Fail Gate**: **PASS** if process tree is terminated cleanly on timeout.

---

### Test Case 9: Multi-Turn Conversation Resumption
- **Objective**: Verify that passing a `conversation_id` resumes the agent's prior conversational context.
- **Procedure**:
  1. Copy a follow-up task referencing the `conversation_id` returned in Test Case 6:
     ````markdown
     ```milo-task
     {
       "protocol": "MILO_TASK_V1",
       "task_id": "TEST-RESUME-001",
       "conversation_id": "<ID_FROM_TEST_6>",
       "objective": "Ask what file was created previously",
       "prompt": "What file did we create in the previous turn? Answer in 1 line.",
       "allowed_paths": ["E:\\MILO\\data"],
       "timeout_seconds": 60
     }
     ```
     ````
  2. Approve execution.
- **Expected Outcome**:
  - `agy.exe` runs with `--conversation <ID_FROM_TEST_6>`.
  - Response correctly identifies `bridge_proof.txt`.
  - `num_turns` increments to 2.
- **Pass/Fail Gate**: **PASS** if conversational state is recalled accurately.

---

### Test Case 10: Clipboard Deduplication & Infinite Loop Prevention
- **Objective**: Verify that the watcher does not repeatedly re-trigger on the same clipboard text.
- **Procedure**:
  1. Leave the valid task from Test Case 6 on the clipboard.
  2. Observe watcher output over 10 seconds (20 polling cycles).
- **Expected Outcome**:
  - The watcher processes the task exactly once.
  - Subsequent polling cycles detect identical SHA-256 hash and skip execution without re-prompting.
- **Pass/Fail Gate**: **PASS** if no duplicate execution or dialog occurs.

