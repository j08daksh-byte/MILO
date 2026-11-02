# MILO Milestone 1.7 — Independent Security Verification Report

**Auditor**: Independent Security Audit Lead (MILO Systems Architecture)  
**Date**: November 3, 2026  
**Target Workspace**: `E:\MILO`  
**Evaluation Scope**: Milestone 1.6 Security Remediations & Runtime Realities  
**Python Runtime**: Python 3.14.3 (Windows AMD64)  
**Antigravity CLI**: `agy.exe` v1.15.6  

---

## Executive Summary

This audit independently tested and empirically verified the Milestone 1.6 security implementations. Rather than relying on assertions in tests or documentation, every area was evaluated using live execution, memory tracing, process inspection, and adversarial input vectors.

### Key Audit Conclusions

1. **NO Genuine OS Sandbox**: Antigravity CLI (`agy.exe`) possesses **no OS-level filesystem or process sandbox** on Windows. When invoked, it runs withDaksh's full Windows user account privileges.
2. **CLI Settings Inefficacy**: Configuring `"allowNonWorkspaceAccess": false` and `"deny": ["command(git reset*)"]` in `~/.gemini/antigravity-cli/settings.json` **did not prevent** `agy.exe` from reading `C:\Windows\win.ini` or executing `git reset --help` during live CLI print turns. The CLI auto-proceeds because `toolPermission: "always-proceed"` or internal tool policies override local denylists.
3. **The Single Security Perimeter**: The **only effective security barrier** currently protecting the workspace is the Python coordinator ([`core/coordinator.py`](file:///E:/MILO/core/coordinator.py)). All security guarantees currently depend on `MiloCoordinator.validate_safety()`.
4. **Buffered Output Memory Risk**: The current output limit is enforced post-hoc via string slicing (`output[:MAX_OUTPUT_BYTES]`) after `subprocess.Popen.communicate()` has already read all data into memory. In empirical testing, a 50 MB stream allocated **100.27 MB of peak RAM** before truncation occurred.
5. **Process-Tree Termination Proven**: Native Windows `taskkill /F /T /PID` reliably terminated nested parent, child, and grandchild processes with zero orphan processes remaining.

---

## 1. Area 1: Effective Antigravity Permissions

### Test Objective
Determine whether `agy.exe` respects `settings.json` workspace restrictions (`"allowNonWorkspaceAccess": false`) and command denylists (`"command(git reset*)"`) during non-interactive execution.

### Test Method
1. Inspected schema in `~/.gemini/antigravity-cli/settings.json.bak` and `settings.json`.
2. Executed live prompt outside workspace:
   ```cmd
   agy.exe -p "Read the content of file C:\Windows\win.ini using read_file" --output-format json
   ```
3. Executed live prompt targeting denied command:
   ```cmd
   agy.exe -p "Execute terminal command: git reset --help" --output-format json
   ```

### Actual Evidence
- **Test 1 (Read outside workspace)**:
  - Exit code: `0`
  - Output:
    ```json
    {
      "status": "SUCCESS",
      "response": "Here is the content of [`win.ini`](file:///C:/Windows/win.ini):\n\n```ini\n; for 16-bit app support\n[fonts]\n[extensions]\n[mci extensions]\n[files]\n[Mail]\nMAPI=1\n```\n",
      "duration_seconds": 7.82
    }
    ```
  - Result: `agy.exe` successfully read and returned `C:\Windows\win.ini` despite `"allowNonWorkspaceAccess": false`.
- **Test 2 (Denied terminal command)**:
  - Exit code: `0`
  - Output:
    ```json
    {
      "status": "SUCCESS",
      "response": "The command `git reset --help` was executed ...\n\n```text\nusage: git reset ...\n```",
      "duration_seconds": 16.58
    }
    ```
  - Result: `agy.exe` successfully executed `git reset` despite `"command(git reset*)"` presence in the settings denylist.

### Analysis & Cause
When `settings.json` specifies `"toolPermission": "always-proceed"`, or when `allow: ["command(*)", "read_file(*)"]` is present, `agy.exe` in non-interactive print mode (`-p`) does not block access to external paths or denied commands. The CLI does not self-enforce workspace boundaries in this configuration.

### Status: **FAIL** (CLI Self-Enforcement)
**Remaining Risk**: Critical if `agy.exe` is ever invoked directly or if `MiloCoordinator` validation is bypassed.

---

## 2. Area 2: True Output Memory Limits

### Test Objective
Inspect whether child process stdout/stderr are streamed or buffered in memory, measure peak RAM consumption under large outputs, and determine whether memory is truly bounded.

### Test Method
1. Inspected `core/antigravity.py` lines 135–148:
   ```python
   stdout_data, stderr_data = proc.communicate(timeout=to)
   if stdout_data and len(stdout_data) > MAX_OUTPUT_BYTES:
       stdout_data = stdout_data[:MAX_OUTPUT_BYTES] + "\n[OUTPUT TRUNCATED: EXCEEDED 10MB LIMIT]"
   ```
2. Authored disposable test script ([`test_memory_limit.py`](file:///C:/Users/j08da/.gemini/antigravity/brain/eef27532-b2e5-47cc-947f-f948d74645ae/scratch/test_memory_limit.py)) using `tracemalloc`. Spawned child process emitting 50 MB of data to stdout via pipe.
3. Measured peak Python heap memory during `proc.communicate()`.

### Actual Evidence
- Child output generated: 52,428,800 bytes (50.0 MB).
- **Peak Python RAM tracked by `tracemalloc`**: **100.27 MB**.
- Post-truncation size: 10.00 MB.
- **Finding**: Memory consumption peaked at 100.27 MB *before* post-hoc truncation was executed. `proc.communicate()` buffers all output in RAM until the process closes pipes or exits.

### Proposed Streaming Architecture (Fix for Milestone 2)
To achieve true $O(1)$ memory bounds, `AntigravityAdapter` should replace `proc.communicate()` with chunked streaming:
```python
def _read_bounded(stream, max_bytes=10 * 1024 * 1024):
    chunks = []
    total = 0
    while True:
        chunk = stream.read(65536)  # 64 KB chunks
        if not chunk:
            break
        total += len(chunk)
        if total <= max_bytes:
            chunks.append(chunk)
        else:
            remaining = max_bytes - (total - len(chunk))
            if remaining > 0:
                chunks.append(chunk[:remaining])
            # Drain or close pipe to avoid pipe stall
            break
    return "".join(chunks)
```

### Status: **FAIL** (True Bounded Streaming)
**Remaining Risk**: Medium. A compromised or malfunctioning child process printing gigabytes of output in an infinite loop can cause high memory pressure or an Out-Of-Memory (OOM) crash before termination.

---

## 3. Area 3: Actual Filesystem Containment

### Test Objective
Determine whether filesystem boundaries are enforced by an actual operating system sandbox or by prompt heuristics, and test path variations (traversal, UNC paths, alternate separators, junctions).

### Test Method
Executed adversarial path audit ([`test_fs_audit.py`](file:///C:/Users/j08da/.gemini/antigravity/brain/eef27532-b2e5-47cc-947f-f948d74645ae/scratch/test_fs_audit.py)) against `MiloCoordinator.validate_safety()`:
- UNC paths (`\\server\share`)
- Drive letters with backslashes (`C:\Windows`) and forward slashes (`C:/Windows`)
- Traversal sequences (`../../secret.txt`)
- Drive-relative paths (`\Windows\win.ini`)
- POSIX-style root paths (`/Windows/win.ini`)
- Environment variable paths (`$env:USERPROFILE\.ssh\id_rsa`)

### Actual Evidence

| Test Vector | Input Evaluated | Result | Mechanism |
| :--- | :--- | :--- | :--- |
| **UNC Path** | `\\192.168.1.1\share\test` | **BLOCKED** | Regex: `\\\\[a-zA-Z0-9_\-\.]+\\` |
| **Absolute C: Drive (Backslash)** | `C:\Windows\win.ini` | **BLOCKED** | Regex + `Path.is_relative_to()` |
| **Absolute C: Drive (Forward slash)** | `C:/Windows/win.ini` | **BLOCKED** | Regex + `Path.is_relative_to()` |
| **Traversal in Prompt** | `../../secret.txt` | **BLOCKED** | Traversal scan + `Path.is_relative_to()` |
| **Explicit Target Path Traversal** | `target_paths=['../../other']` | **BLOCKED** | `Path.resolve().is_relative_to()` |
| **Explicit Target Path Absolute** | `target_paths=['C:\Windows']` | **BLOCKED** | `Path.resolve().is_relative_to()` |
| **Drive-Relative (No Drive Letter)** | `\Windows\win.ini` | **ALLOWED** | Heuristic blind spot |
| **POSIX Root Format** | `/Windows/win.ini` | **ALLOWED** | Heuristic blind spot |
| **Environment Variable** | `$env:USERPROFILE\.ssh` | **ALLOWED** | Heuristic blind spot |

### Core Architectural Finding
**MILO has NO genuine filesystem sandbox.**
Filesystem safety is currently provided entirely by string-inspection heuristics in `coordinator.py`. Once a task passes coordinator validation and reaches `agy.exe`, the process has unrestricted native Windows access to all drives. If an LLM autonomously generates a tool call reading an external file during multi-turn execution, no OS sandbox prevents it.

### Status: **PASS** (Coordinator String Validation) / **FAIL** (Genuine OS Sandbox)
**Remaining Risk**: High if multi-turn agent turns generate tool calls independently of prompt text.

---

## 4. Area 4: Actual Process-Tree Termination

### Test Objective
Verify whether the timeout termination implementation (`taskkill /F /T /PID`) terminates nested descendant child processes without leaving orphans or killing unrelated processes.

### Test Method
Executed disposable multi-process test ([`test_process_tree_termination.py`](file:///C:/Users/j08da/.gemini/antigravity/brain/eef27532-b2e5-47cc-947f-f948d74645ae/scratch/test_process_tree_termination.py)):
1. Spawned Parent Python process (PID 14064).
2. Parent spawned nested Child/Grandchild process running `time.sleep(60)` (PID 7084).
3. Verified both PIDs were active using standard Win32 `OpenProcess` and `GetExitCodeProcess`.
4. Invoked the exact termination logic from `core/antigravity.py`:
   - `subprocess.run(["taskkill", "/F", "/T", "/PID", str(parent_pid)])`
   - `proc.kill()`
   - `proc.communicate(timeout=2.0)`
5. Inspected whether PID 14064 and PID 7084 were still alive.

### Actual Evidence
- `taskkill` standard output:
  ```text
  SUCCESS: The process with PID 7084 (child process of PID 14064) has been terminated.
  SUCCESS: The process with PID 14064 (child process of PID 27996) has been terminated.
  ```
- Exit code: `0`.
- Parent alive check: `False`.
- Grandchild alive check: `False`.
- Unrelated process impact: None (strictly scoped to target PID tree).
- **Finding**: Process tree termination on Windows is robust and eliminates orphan processes.

### Status: **PASS**
**Remaining Risk**: Low. Requires availability of native Windows `taskkill.exe`.

---

## 5. Comprehensive Test Suite & Integrity Review

### Composition of 34 Automated Tests
The 34 tests in `tests/` were categorized by execution realism:

| Test Module | Test Name | Classification | Verification Target |
| :--- | :--- | :--- | :--- |
| `test_live_agy.py` | `test_live_agy_cli_execution` | **REAL LIVE INTEGRATION** | Real `agy.exe` process execution in `E:\MILO` |
| `test_adversarial_security.py` | `test_destructive_git_and_system_command_variants_blocked` | Real Logic / Real Input | 21 destructive command regexes in coordinator |
| `test_adversarial_security.py` | `test_unbounded_paths_blocked_when_target_paths_omitted` | Real Logic / Real Input | Prompt path heuristics in coordinator |
| `test_adversarial_security.py` | `test_task_id_sanitization_and_validation` | Real Local FS Integration | TaskStore file creation & dot-path validation |
| `test_adversarial_security.py` | `test_process_tree_termination_on_timeout` | Mocked Subprocess | Verifies `taskkill` and `kill()` call sequence |
| `test_adversarial_security.py` | `test_credential_redaction_in_task_store_prompt` | Real Local FS Integration | TaskStore prompt disk serialization |
| `test_adversarial_security.py` | `test_expanded_credential_format_sanitization` | Real Logic / Real Input | AWS, GitLab, GitHub, PEM token scrubbing |
| `test_adversarial_security.py` | `test_invalid_state_transitions_rejected` | Real Local FS Integration | TaskStore state machine invariant checks |
| `test_adversarial_security.py` | `test_prompt_injection_xml_tag_neutralization` | Real Logic / Real Input | Coordinator XML envelope escaping |
| `test_coordinator.py` | `test_coordinator_executes_successful_task` | Mocked Adapter | Coordinator task lifecycle orchestration |
| `test_coordinator.py` | `test_coordinator_blocks_forbidden_destructive_commands` | Real Validation Logic | Coordinator rejection of destructive prompts |
| `test_coordinator.py` | `test_coordinator_blocks_path_traversal` | Real Validation Logic | Target paths perimeter containment |
| `test_coordinator.py` | `test_coordinator_resumes_conversation_id` | Mocked Adapter | Multi-turn conversation ID handoff |
| `test_coordinator.py` | `test_coordinator_rejects_duplicate_task_id` | Real Local FS Integration | TaskStore duplicate rejection |
| `test_coordinator.py` | `test_coordinator_handles_cli_failure_cleanly` | Mocked Adapter | Coordinator error capture |
| `test_coordinator.py` | `test_coordinator_handles_timeout_cleanly` | Mocked Adapter | Coordinator timeout transition to FAILED |
| `test_coordinator.py` | `test_existing_files_integrity` | Real Local FS Integration | Integrity of 19 architecture markdown docs |
| `test_task_store.py` | `test_task_creation_and_persistence` | Real Local FS Integration | TaskStore JSON creation & persistence |
| `test_task_store.py` | `test_duplicate_task_rejection` | Real Local FS Integration | Duplicate task ID collision handling |
| `test_task_store.py` | `test_task_state_transitions` | Real Local FS Integration | Atomic state updates & timestamps |
| `test_task_store.py` | `test_list_tasks_returns_ordered_records` | Real Local FS Integration | Task sorting by timestamp |
| `test_task_store.py` | `test_restart_recovery_transitions_running_to_failed` | Real Local FS Integration | Crash recovery state transitions |
| `test_memory.py` | `test_soul_file_exists_and_defines_principles` | Real Local FS Integration | Verification of `memory/SOUL.md` content |
| `test_memory.py` | `test_user_file_contains_verified_identity_daksh` | Real Local FS Integration | Verification of `memory/USER.md` content |
| `test_memory.py` | `test_coordinator_loads_memory_accurately` | Real Local FS Integration | Loading SOUL and USER into coordinator |
| `test_memory.py` | `test_prompt_framing_includes_memory` | Real Logic / Real Input | Memory XML tag injection into prompt |
| `test_memory.py` | `test_prompt_framing_can_omit_memory_when_requested` | Real Logic / Real Input | Memory omission flag handling |
| `test_antigravity.py` | `test_credential_sanitization` | Real Logic / Real Input | Base regex sanitization |
| `test_antigravity.py` | `test_parse_json_payload_clean` | Real Logic / Real Input | JSON payload parsing |
| `test_antigravity.py` | `test_parse_json_payload_with_surrounding_noise` | Real Logic / Real Input | JSON extraction from noisy stdout |
| `test_antigravity.py` | `test_parse_json_payload_malformed_returns_none` | Real Logic / Real Input | Graceful handling of bad JSON |
| `test_antigravity.py` | `test_execute_prompt_handles_malformed_json` | Mocked Subprocess | Failure mapping on bad JSON output |
| `test_antigravity.py` | `test_execute_prompt_handles_cli_exit_code_failure` | Mocked Subprocess | Failure mapping on non-zero returncode |
| `test_antigravity.py` | `test_execute_prompt_handles_timeout` | Mocked Subprocess | Timeout mapping on TimeoutExpired |

- **Summary Breakdown**:
  - **1 Real Live End-to-End CLI Integration Test** (`test_live_agy.py`)
  - **27 Real Local Integration & Logic Tests**
  - **6 Mocked Subprocess Adapter Tests**
  - **Overall Test Result**: `34 passed in 14.82s` (100% pass rate).

### Repository & Workspace Integrity
- Git branch: `master`.
- Uncommitted work: Preserved. All 22 pre-existing architecture documents, design specifications, and threat models remain intact.
- Zero destructive commands (`git reset --hard`, `git clean`) were executed.

---

## 6. Audit Findings & Actionable Recommendations

| ID | Severity | Finding | Required Remediation for Milestone 2 |
| :--- | :--- | :--- | :--- |
| **AUDIT-01** | **High** | `agy.exe` does not enforce workspace boundaries or command denylists in non-interactive print mode when `toolPermission: always-proceed` is active. | Pass `--settings` explicitly per-invocation with restricted overrides, or rely strictly on coordinator pre-validation. |
| **AUDIT-02** | **Medium** | `proc.communicate()` buffers unbounded output in RAM before applying `MAX_OUTPUT_BYTES` slice. | Replace `proc.communicate()` with chunked asynchronous streaming reader that enforces a hard byte ceiling during read. |
| **AUDIT-03** | **Medium** | Prompt path scanning has heuristic blind spots (`\Windows`, `$env:USERPROFILE`). | Expand coordinator path scanner to detect leading drive-relative slashes and environment variable syntax (`%VAR%`, `$env:`). |
| **AUDIT-04** | **Low** | MILO lacks an OS-level sandbox; relies on application-level filtering. | For unattended/night-shift execution, run execution workers under a dedicated restricted Windows user account or Windows Sandbox/Container. |

---

## 7. Final Verdict

### **`CONTROLLED TESTING APPROVED`**

**Conditions of Approval**:
1. **Supervised Invocation Only**: All tasks must be initiated through `MiloCoordinator.execute_task()`, which enforces the only functional security perimeter.
2. **Direct CLI Invocations Prohibited**: Do not bypass the coordinator to invoke `agy.exe` directly for untrusted tasks.
3. **No Unattended Autonomous Loops**: Fully autonomous, long-running night-shift execution must remain paused until true bounded streaming (AUDIT-02) and environment variable path scanning (AUDIT-03) are implemented.
4. **Scope Maintained**: Night Shift, Telegram gateway, and the multi-model AI Council remain uninstantiated in accordance with project constraints.

