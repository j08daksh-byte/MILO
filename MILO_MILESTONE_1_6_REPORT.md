# MILO Milestone 1.6 — Security Remediation Report

**Date**: November 3, 2026  
**Auditor / Security Lead**: Antigravity (Advanced Agentic Systems Lead)  
**Workspace**: `E:\MILO`  
**Execution Environment**: Python 3.14.3 on Windows 11 AMD64  
**Antigravity CLI Version**: 1.15.6  
**Status**: Completed & Verified  

---

## Executive Summary

Following the adversarial security audit documented in [`MILO_MILESTONE_1_5_SECURITY_REPORT.md`](file:///E:/MILO/MILO_MILESTONE_1_5_SECURITY_REPORT.md), Milestone 1.6 implemented defense-in-depth remediations across the coordinator, task store, Antigravity CLI adapter, and engine permission boundaries.

Every identified finding (SEC-01 through SEC-09) has been systematically remediated in the codebase and backed by automated regression tests in [`tests/test_adversarial_security.py`](file:///E:/MILO/tests/test_adversarial_security.py). The entire automated test suite (34 tests including live execution against `agy.exe`) passes with zero failures.

---

## 1. Remediation Matrix (Findings SEC-01 to SEC-09)

| Vulnerability ID | Category | Severity | Remediation Strategy | Status |
| :--- | :--- | :--- | :--- | :--- |
| **SEC-01** | Antigravity Permissions | High | Enforced `"allowNonWorkspaceAccess": false` and added denylist rules in `settings.json`. | **REMEDIATED** |
| **SEC-02** | Command Execution | Critical | Replaced naive regex with flag-insensitive patterns; backed by CLI denylist. | **REMEDIATED** |
| **SEC-03** | TaskStore Secret Leak | High | Prompt sanitized before persisting to `data/tasks/<id>.json`. | **REMEDIATED** |
| **SEC-04** | Credential Regex Gaps | High | Expanded patterns to cover AWS, GitLab, GitHub, PEM keys, and bearer tokens. | **REMEDIATED** |
| **SEC-05** | Windows Child Orphans | Medium | Implemented `taskkill /F /T /PID` process tree termination on Windows timeouts. | **REMEDIATED** |
| **SEC-06** | State Machine Regression | High | Enforced strict `VALID_TRANSITIONS` map; terminal states immutable. | **REMEDIATED** |
| **SEC-07** | Filesystem Scope Omission| High | Active prompt scanning for external drives, UNC network paths, and traversal. | **REMEDIATED** |
| **SEC-08** | Task ID Traversal / Dots | Low | Disallowed dots and pure non-alphanumeric IDs; strict path boundary assertion. | **REMEDIATED** |
| **SEC-09** | XML Framing Breakout | Medium | Neutralized delimiter tags (`</user_task>`, `<milo_context>`) via escaping. | **REMEDIATED** |

---

## 2. Detailed Findings & Remediation Records

### SEC-01: Antigravity Permission Boundary Hardening
- **Original Vulnerability**: `~/.gemini/antigravity-cli/settings.json` previously allowed unrestricted filesystem and command operations without explicit workspace sandboxing or tool denylists.
- **Code Changes**:
  - Backed up original settings to `~/.gemini/antigravity-cli/settings.json.bak`.
  - Configured `"allowNonWorkspaceAccess": false` in [`settings.json`](file:///C:/Users/j08da/.gemini/antigravity-cli/settings.json).
  - Configured explicit denylist rules for destructive commands (`git reset*`, `git clean*`, `git restore*`, `git checkout -f*`, `git switch -f*`, `rm -rf`, `rmdir /s*`, `del /s*`, `format*`, `diskpart`, `shutdown`, `Remove-Item * -Recurse*`) and sensitive directories (`write_file(C:\Windows\*)`, `write_file(C:\Users\*\.ssh)`).
- **Regression Tests**: Verified via [`tests/test_live_agy.py`](file:///E:/MILO/tests/test_live_agy.py) with live CLI execution turn.
- **Test Outcome**: `test_live_agy_cli_execution` PASSED in 13.26s.
- **Remaining Limitations**: `agy.exe` operates with user-level privileges on Windows; OS-level DACLs remain the ultimate barrier if the binary itself were compromised.

---

### SEC-02: Command Execution Bypass Remediation
- **Original Vulnerability**: Regex `r"git\s+reset\s+--hard"` failed to block intervening flags (`git reset -q --hard`), assignment syntax (`git reset --hard=HEAD`), or equivalent destructive commands (`git checkout -f`, `git switch -f`, `git restore .`, `git clean -fdx`).
- **Code Changes**:
  - In [`config/milo_policy.json`](file:///E:/MILO/config/milo_policy.json) and [`core/coordinator.py`](file:///E:/MILO/core/coordinator.py):
    - Replaced with robust regex: `\bgit\s+reset\b.*?(?:^|\s)(--hard(=[^\s]+)?|--merge|--keep)\b`.
    - Added comprehensive matches: `\bgit\s+clean\b`, `\bgit\s+restore\b`, `\bgit\s+(checkout|switch)\b.*?(?:^|\s)(-f|--force)\b`, `\bgit\s+branch\b.*?(?:^|\s)(-D|--delete\s+--force)\b`, `\brm\s+-[a-zA-Z]*r`, `\b(rmdir|rd)\s+.*?/s\b`, `\bdel\s+.*?/s\b`, `\bRemove-Item\b.*?(?:^|\s)-Recurse\b`.
- **Regression Tests**: [`tests/test_adversarial_security.py::test_destructive_git_and_system_command_variants_blocked`](file:///E:/MILO/tests/test_adversarial_security.py) testing 21 distinct destructive command permutations.
- **Test Outcome**: PASSED. All 21 variations raise `SecurityViolationError`.
- **Remaining Limitations**: Obfuscated base64 scripts or PowerShell sub-shells (`powershell -enc ...`) are guarded by secondary CLI tool permissions rather than prompt regex alone.

---

### SEC-03 & SEC-04: Credential Security & TaskStore Scrubbing
- **Original Vulnerability**:
  1. While stdout/stderr were sanitized, `TaskStore.create_task()` wrote raw prompts containing secrets directly to `data/tasks/<id>.json`.
  2. `sanitize_text()` lacked coverage for AWS access keys (`AKIA...`), GitLab PATs (`glpat-...`), GitHub tokens (`ghp_...`), and PEM private key headers.
- **Code Changes**:
  - In [`core/antigravity.py`](file:///E:/MILO/core/antigravity.py):
    - Added `re.compile(r'\b(AKIA[0-9A-Z]{16})\b')`, `re.compile(r'\b(ASIA[0-9A-Z]{16})\b')`, `re.compile(r'\b(glpat-[0-9a-zA-Z_\-]{20,})\b')`, `re.compile(r'\b(gh[pousr]_[0-9a-zA-Z]{20,})\b')`, `re.compile(r'-----BEGIN [A-Z0-9_\-\s]+PRIVATE KEY-----')`, and `re.compile(r'-----END [A-Z0-9_\-\s]+PRIVATE KEY-----')`.
  - In [`core/task_store.py`](file:///E:/MILO/core/task_store.py):
    - In `create_task()`, sanitized prompt via `sanitized_prompt = sanitize_text(prompt)` prior to instantiating `TaskRecord` and writing atomic JSON to disk.
- **Regression Tests**:
  - `test_credential_redaction_in_task_store_prompt`: Verifies raw secrets never reach the filesystem.
  - `test_expanded_credential_format_sanitization`: Verifies AWS, GitLab, GitHub, Google, and RSA PEM blocks are replaced with `[REDACTED_CREDENTIAL]`.
- **Test Outcome**: Both PASSED.
- **Remaining Limitations**: Custom high-entropy secrets without known prefixes or key-value markers (e.g. raw 64-char hex strings in prose) cannot be heuristically distinguished from git hashes without entropy analysis.

---

### SEC-05: Process Containment & Output Size Limits
- **Original Vulnerability**: On Windows, Python's `proc.kill()` signals only the root process handle; subprocess trees spawned by `agy.exe` could remain orphaned. Additionally, unbounded stdout/stderr capture posed memory exhaustion risks.
- **Code Changes**:
  - In [`core/antigravity.py`](file:///E:/MILO/core/antigravity.py):
    - In `TimeoutExpired`, added native Windows process tree kill:
      `subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)`.
    - Added `MAX_OUTPUT_BYTES = 10 * 1024 * 1024` (10 MB buffer limit) to truncate overflowing stdout/stderr data before decoding and parsing.
- **Regression Tests**: [`tests/test_adversarial_security.py::test_process_tree_termination_on_timeout`](file:///E:/MILO/tests/test_adversarial_security.py).
- **Test Outcome**: PASSED. Mocked timeout verified invocation of `taskkill /F /T /PID` and `proc.kill()`.
- **Remaining Limitations**: Requires standard Windows `taskkill.exe` (present in all Windows installations).

---

### SEC-06: TaskStore State Machine Hardening
- **Original Vulnerability**: `TaskStore.update_task_state()` allowed tasks in terminal states (`COMPLETED`, `FAILED`) to regress back to `RUNNING` or `PENDING`, violating state machine invariants and risking duplicate executions.
- **Code Changes**:
  - Defined `InvalidStateTransitionError(Exception)`.
  - Implemented immutable `VALID_TRANSITIONS` map:
    - `PENDING -> {RUNNING, FAILED}`
    - `RUNNING -> {COMPLETED, FAILED}`
    - `COMPLETED -> set()` (Immutable)
    - `FAILED -> set()` (Immutable)
  - `update_task_state()` raises `InvalidStateTransitionError` on any regression or illegal transition.
- **Regression Tests**: [`tests/test_adversarial_security.py::test_invalid_state_transitions_rejected`](file:///E:/MILO/tests/test_adversarial_security.py).
- **Test Outcome**: PASSED. Verified `COMPLETED -> RUNNING`, `COMPLETED -> FAILED`, and `PENDING -> COMPLETED` are blocked.
- **Remaining Limitations**: None for single-coordinator concurrency; file locks on JSON records provide crash-safety.

---

### SEC-07 & SEC-08: Filesystem Scope & Task ID Sanitization
- **Original Vulnerability**:
  1. When `target_paths` was omitted, prompts containing explicit external paths (e.g., `C:\Users\...\.ssh\id_rsa`) bypassed coordinator checks.
  2. `_task_path()` permitted dot sequences (e.g. `..`), which created unusual filename patterns.
- **Code Changes**:
  - In [`core/coordinator.py`](file:///E:/MILO/core/coordinator.py):
    - In `validate_safety()`, added active regex inspection of prompts for:
      - Windows UNC network paths (`\\server\share\...`)
      - External drive paths (`C:\...`, `D:\...`) resolving outside `workspace_root`
      - Relative traversal sequences (`..\..`) resolving outside `workspace_root`
  - In [`core/task_store.py`](file:///E:/MILO/core/task_store.py):
    - In `_task_path()`, restricted `safe_id` strictly to alphanumeric, hyphen, and underscore characters (`[a-zA-Z0-9\-_]`). Disallowed `.` entirely.
    - Verified `resolved.is_relative_to(self.storage_dir.resolve())`.
- **Regression Tests**:
  - `test_unbounded_paths_blocked_when_target_paths_omitted`: PASSED.
  - `test_task_id_sanitization_and_validation`: PASSED.
- **Remaining Limitations**: Dynamic shell evaluation of environment variables (e.g., `$env:USERPROFILE`) within the agent subprocess is constrained by Antigravity CLI's `"allowNonWorkspaceAccess": false` policy.

---

### SEC-09: Prompt Isolation & Framing Tag Neutralization
- **Original Vulnerability**: User task prompts could inject closing XML tags (`</user_task>`) and forge `<milo_context>` blocks, potentially spoofing memory or system instructions.
- **Code Changes**:
  - In [`core/coordinator.py`](file:///E:/MILO/core/coordinator.py):
    - Implemented `escape_framing_tags(text)` using case-insensitive regex substitution to replace `<user_task>`, `</user_task>`, `<milo_context>`, and `</milo_context>` with HTML entities (`&lt;...&gt;`).
    - Applied tag escaping in `build_task_prompt()`.
    - Added architectural documentation noting that structural delimiter escaping is an input envelope protection, not a substitute for execution-layer authorization.
- **Regression Tests**: [`tests/test_adversarial_security.py::test_prompt_injection_xml_tag_neutralization`](file:///E:/MILO/tests/test_adversarial_security.py).
- **Test Outcome**: PASSED. Tag count remains strictly 1 and injected contexts are escaped.
- **Remaining Limitations**: LLM prompt injection is inherently semantic; semantic attacks cannot be fully prevented by syntactic escaping alone. The defense relies on the isolated tool permission sandbox in `settings.json`.

---

## 3. Automated Verification Summary

```text
============================= test session starts =============================
platform win32 -- Python 3.14.3, pytest-9.1.1, pluggy-1.6.0
rootdir: E:\MILO
configfile: pytest.ini
collected 34 items

tests/test_adversarial_security.py::test_destructive_git_and_system_command_variants_blocked PASSED
tests/test_adversarial_security.py::test_unbounded_paths_blocked_when_target_paths_omitted PASSED
tests/test_adversarial_security.py::test_task_id_sanitization_and_validation PASSED
tests/test_adversarial_security.py::test_process_tree_termination_on_timeout PASSED
tests/test_adversarial_security.py::test_credential_redaction_in_task_store_prompt PASSED
tests/test_adversarial_security.py::test_expanded_credential_format_sanitization PASSED
tests/test_adversarial_security.py::test_invalid_state_transitions_rejected PASSED
tests/test_adversarial_security.py::test_prompt_injection_xml_tag_neutralization PASSED
tests/test_antigravity.py::test_credential_sanitization PASSED
tests/test_antigravity.py::test_parse_json_payload_clean PASSED
tests/test_antigravity.py::test_parse_json_payload_with_surrounding_noise PASSED
tests/test_antigravity.py::test_parse_json_payload_malformed_returns_none PASSED
tests/test_antigravity.py::test_execute_prompt_handles_malformed_json PASSED
tests/test_antigravity.py::test_execute_prompt_handles_cli_exit_code_failure PASSED
tests/test_antigravity.py::test_execute_prompt_handles_timeout PASSED
tests/test_coordinator.py::test_coordinator_executes_successful_task PASSED
tests/test_coordinator.py::test_coordinator_blocks_forbidden_destructive_commands PASSED
tests/test_coordinator.py::test_coordinator_blocks_path_traversal PASSED
tests/test_coordinator.py::test_coordinator_resumes_conversation_id PASSED
tests/test_coordinator.py::test_coordinator_rejects_duplicate_task_id PASSED
tests/test_coordinator.py::test_coordinator_handles_cli_failure_cleanly PASSED
tests/test_coordinator.py::test_coordinator_handles_timeout_cleanly PASSED
tests/test_coordinator.py::test_existing_files_integrity PASSED
tests/test_live_agy.py::test_live_agy_cli_execution PASSED
tests/test_memory.py::test_soul_file_exists_and_defines_principles PASSED
tests/test_memory.py::test_user_file_contains_verified_identity_daksh PASSED
tests/test_memory.py::test_coordinator_loads_memory_accurately PASSED
tests/test_memory.py::test_prompt_framing_includes_memory PASSED
tests/test_memory.py::test_prompt_framing_can_omit_memory_when_requested PASSED
tests/test_task_store.py::test_task_creation_and_persistence PASSED
tests/test_task_store.py::test_duplicate_task_rejection PASSED
tests/test_task_store.py::test_task_state_transitions PASSED
tests/test_task_store.py::test_list_tasks_returns_ordered_records PASSED
tests/test_task_store.py::test_restart_recovery_transitions_running_to_failed PASSED

============================= 34 passed in 13.79s =============================
```

---

## 4. Final Security Verdict

**VERDICT**: **`SAFE FOR CONTROLLED TESTING`**

With the completion of Milestone 1.6:
1. Destructive Git and system command variants are intercepted at both coordinator validation and CLI tool permission layers.
2. Uncommitted work preservation is enforced.
3. Credentials (API keys, private keys, bearer tokens) are scrubbed from disk persistence, stdout/stderr, and task records.
4. Process trees on Windows are forcefully terminated on timeout to prevent zombie orphans.
5. Filesystem access is strictly bounded to `E:\MILO`.
6. State transitions in `TaskStore` are formally constrained against regressions.
7. Delimiter breakout attacks are neutralized at prompt assembly.

MILO is now secure for controlled development tasks under supervised invocation.

