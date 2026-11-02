# MILO — Current System State & Architectural Audit

**Author:** Senior Technical Architect & Engineering Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Baseline Architectural Audit & Free-First Roadmap Alignment  
**Working Directory:** `E:\MILO`

---

## 1. Actual Repository State (Section A)

A thorough inspection of `E:\MILO` reveals an extensive architectural and research foundation, but **zero application source code or executable scripts implemented to date**.

### 1.1 Physical Inventory
- **Source Code**: None (`src/`, `milo/`, or `.py` / `.ps1` operational files do not exist yet).
- **Test Suites**: None (`tests/` directory does not exist yet).
- **Git Version Control**:
  - Initialized on `master` branch.
  - **Zero commits recorded** (`No commits yet`).
  - 18 untracked markdown/config files present.
- **Config & Governance**:
  - [`E:\MILO\AGENTS.md`](file:///e:/MILO/AGENTS.md): Model routing and governance policy (actively ingested into Antigravity runtime prompt under `<user_rules>`).
  - [`E:\MILO\config\model_routing.json`](file:///e:/MILO/config/model_routing.json): Structured JSON schema defining tiers, fallback rules, and `$0.00` budget limit.
  - [`E:\MILO\.gitignore`](file:///e:/MILO/.gitignore): Comprehensive ignore rules covering keys, logs, caches, and telemetry.
- **Architectural & Research Documents (15 Files)**:
  - `FOUNDATION_LANDSCAPE.md`, `ASSISTANT_FOUNDATION_COMPARISON.md`, `AGENT_AND_AUTOMATION_ECOSYSTEM.md`
  - `SECURITY_AND_CREDENTIAL_ARCHITECTURE.md`, `MACHINE_CAPABILITY_AUDIT.md`, `MILO_RECOMMENDED_ARCHITECTURE.md`
  - `COST_AND_FEASIBILITY.md`, `DECISIONS_REQUIRED.md`, `IMPLEMENTATION_ROADMAP.md`
  - `CHATGPT_ANTIGRAVITY_BRIDGE_RESEARCH.md`, `MULTI_MODEL_COUNCIL_DESIGN.md`, `FOUNDATION_CLAIM_VERIFICATION.md`
  - `BRIDGE_STAGE1_FEASIBILITY.md`, `BRIDGE_IMPLEMENTATION_PLAN.md`, `SECURITY_THREAT_MODEL.md`, `ACCEPTANCE_TESTS.md`

### 1.2 Host Environment Audit Discoveries
- **OS**: Windows 11 Home (Build 10.0.26300, 64-bit).
- **CPU**: 13th Gen Intel Core i7-13620H (10 cores, 16 threads). High processing capability.
- **RAM**: 16 GB DDR (~4.1 GB currently free).
- **GPU**: Intel UHD Graphics (Integrated, shared 2 GB). **Zero CUDA acceleration**.
- **Storage**:
  - `C:\`: **10.9 GB free** (94% full). Critical constraint: no heavy dependencies or Docker images can be placed on `C:\`.
  - `E:\`: **165.57 GB free** (99.9% free). All MILO virtual environments, packages, and data must reside on `E:\`.
- **Runtimes & Available Tools**:
  - `agy.exe`: **Installed and operational** at `C:\Users\j08da\AppData\Local\agy\bin\agy.exe`.
  - `Node.js`: `v24.12.0` & `npm 11.6.2` installed.
  - `Git`: `2.50.1.windows.1` installed.
  - `PowerShell`: 5.1 / 7+ with native `Get-Clipboard` and `Set-Clipboard`.
  - `Python`: `Python 3.14.3` installed via `py`.
    - *Correction to Previous Assumption*: An empirical check of `py -m pip list` revealed that Python 3.14 **already has modern wheels installed**, including `pytest` (9.1.1), `torch` (2.14.0), `fastapi` (0.141.1), `uvicorn` (0.52.4), `pydantic` (2.13.5), `onnxruntime` (1.29.0), `watchfiles` (1.2.0), and `websockets` (17.1). Installing Python 3.12 is therefore **optional**, not a hard blocker.
  - `Docker` & `WSL2`: **Not installed**.

---

## 2. Verified Implementation Status (Section B)

Every capability in the MILO project is categorized below into **VERIFIED**, **PARTIALLY VERIFIED**, **PROPOSED**, or **NOT IMPLEMENTED**:

| Component / Capability | Status | Evidence / Verification Basis |
| :--- | :--- | :--- |
| **Antigravity Rule Injection (`AGENTS.md`)** | **VERIFIED** | Active in current system prompt under `<RULE[e:\MILO\AGENTS.md]>`. |
| **CLI Non-Interactive JSON Execution (`agy -p`)** | **VERIFIED** | Live test passed: returned structured JSON with conversation ID, token counts, and success status in 5.1s. |
| **CLI Conversation Resumption (`--conversation`)** | **VERIFIED** | Live test passed: resumed turn 2 on conversation `a78c4207...`, recalled context accurately. |
| **CLI Scoped Permissions & Tool Denylists** | **VERIFIED** | Ingested via `~/.gemini/antigravity-cli/settings.json` (denying `rm -rf`, `format`, `diskpart`, etc.). |
| **Git Ignore & Repository Safety** | **VERIFIED** | Verified with `git check-ignore`; excludes `.env`, secrets, and cache paths. |
| **PowerShell Native Clipboard Access** | **VERIFIED** | Built-in cmdlets `Get-Clipboard` and `Set-Clipboard` confirmed operational without packages. |
| **OpenClaw Security Vulnerability Claims** | **VERIFIED** | Authoritative confirmation of `CVE-2026-25253` (ClawBleed RCE), Trail of Bits audit metrics (24 CVEs), and ClawJacked. |
| **Clipboard Bridge Watcher (`milo_bridge_watcher.ps1`)** | **NOT IMPLEMENTED** | Fully designed in `BRIDGE_IMPLEMENTATION_PLAN.md` with 10 acceptance tests; zero code written. |
| **Model Routing Dispatcher (`config/model_routing.json`)** | **NOT IMPLEMENTED** | JSON config exists, but no executable Python/PowerShell dispatcher reads or enforces it yet. |
| **Multi-Model Decision Council** | **PROPOSED** | Architecture designed (`MULTI_MODEL_COUNCIL_DESIGN.md`); no orchestration logic implemented. |
| **Memory System (Markdown + LanceDB)** | **NOT IMPLEMENTED** | Planned; no `E:\MILO\memory/` directory or database initialized. |
| **Audit Ledger (`audit_ledger.db`)** | **NOT IMPLEMENTED** | Planned; no database schema or hash-chaining engine created. |
| **Telegram Gateway** | **NOT IMPLEMENTED** | Planned; no bot token configured or polling process running. |
| **24/7 Cloud Sentinel (Cloudflare Worker)** | **PROPOSED** | Planned; no worker deployed. |

---

## 3. Remaining Architecture Decisions (Section C)

Before scaling beyond the Stage 1 bridge, the following four decisions require formal sign-off:

1. **Python Environment Standardization**:
   - *Finding*: Python 3.14.3 already has `torch`, `onnxruntime`, `pydantic`, `fastapi`, and `pytest` installed.
   - *Decision*: We can proceed immediately using existing Python 3.14 without forcing a Python 3.12 install, falling back to 3.12 only if a specific library fails to build.
2. **Bridge Watcher Implementation Language**:
   - *Finding*: PowerShell 5.1/7+ natively handles clipboard read/write, JSON parse, and modal Windows confirmation dialogs with **zero external dependencies**.
   - *Decision*: Approve native PowerShell (`milo_bridge_watcher.ps1`) for Stage 1 to achieve an absolute minimum dependency footprint.
3. **Multi-Model Council Invocation Policy**:
   - *Decision*: Maintain strict adherence to Rule 5 of [`AGENTS.md`](file:///e:/MILO/AGENTS.md) — dual-review and council debates are **never** triggered on routine coding; reserved exclusively for high-risk architectural deadlocks.
4. **Prepaid Wallet Aggregator**:
   - *Decision*: Maintain a strict zero-overdraft policy via OpenRouter prepaid wallet (topped up with ₹1,000 when needed) rather than attaching post-paid credit cards to multiple provider consoles.

---

## 4. Free vs. Paid Capability Breakdown (Section D)

In line with our **Free-First strategy**, MILO is partitioned into capabilities that run at **₹0 cost** versus capabilities requiring paid credits:

```mermaid
flowchart TD
    subgraph ZeroCostTier [100% Free / Local Tier: ₹0.00]
        F1[Antigravity CLI Agent Tasks: Gemini 3.8 Flash via Platform Quota]
        F2[PowerShell Clipboard Development Bridge]
        F3[Local Git Repository on Drive E:\]
        F4[Local Automated Testing: pytest]
        F5[Local Audit Ledger: SQLite with SHA-256]
        F6[Local Memory: Markdown Profiles + SQLite FTS5]
        F7[Telegram Personal Bot Gateway: python-telegram-bot]
        F8[Offline Voice: Piper TTS on CPU]
        F9[24/7 Background Sentinel: Cloudflare Workers Free Tier]
    end

    subgraph PaidTier [Paid Tier: Reserved for High-Value Escalations]
        P1[Tier 2 Escalations: Claude 3.7 / 3.5 Sonnet via OpenRouter]
        P2[Tier 3 Critical Arbitration: Claude Opus Thinking]
        P3[Direct OpenAI API: gpt-4o / o1 via paid platform balance]
    end

    ZeroCostTier -->|Handles 90%+ of all daily tasks| MILO_Core[MILO Operations]
    PaidTier -.->|Invoked strictly on complex deadlocks within prepaid cap| MILO_Core
```

| Operational Domain | Free-First Component (₹0) | When Paid Spending is Required | Monthly Cost (Target) |
| :--- | :--- | :--- | :--- |
| **Development Bridge** | PowerShell native clipboard watcher (`milo_bridge_watcher.ps1`) | Never. Completely local. | **₹0.00** |
| **Routine Coding & Research** | `agy.exe` driving Gemini 3.8 Flash (platform quota) | Only if platform daily quota is exceeded. | **₹0.00** |
| **Automated Testing** | `py -m pytest` running locally on CPU | Never. Runs locally. | **₹0.00** |
| **Memory & Audit Logs** | Local Markdown + SQLite ledger on `E:\MILO` | Never. Embedded local databases. | **₹0.00** |
| **Mobile Gateway** | Telegram Bot API (1-on-1 personal bot) | Never. Official API is free. | **₹0.00** |
| **24/7 Monitoring** | Cloudflare Workers Cron Trigger (Free Tier: 100k req/day) | Never within personal volume (~50 req/day). | **₹0.00** |
| **Multi-Model Council** | Gemini Flash (Proposer) vs Gemini Pro (Challenger) | When escalating to Claude Sonnet/Opus for critical reviews. | **₹0 – ₹500** (Prepaid) |

---

## 5. Security and Autonomy Gaps (Section E)

Current security analysis identifies five concrete gaps that must be closed during implementation:

1. **Uncommitted Work Vulnerability**:
   - *Risk*: An automated agent modifying code might overwrite uncommitted developer edits.
   - *Control*: The bridge watcher must assert a clean Git state or create an automated snapshot (`git stash push -m "MILO_PRE_TASK_SNAPSHOT"`) before executing any task. **`git reset --hard` and `git clean` remain strictly forbidden.**
2. **Arbitrary Clipboard Ingestion Risk**:
   - *Risk*: A user copying random code, passwords, or emails from a browser triggering unintended execution.
   - *Control*: Strict signature matching (`### MILO_TASK_V1` + `protocol: MILO_TASK_V1`) + **Mandatory Modal Confirmation Dialog** before execution.
3. **Path Traversal Escape**:
   - *Risk*: A malicious prompt referencing paths on drive `C:\` (e.g. `C:\Windows`, `.ssh`).
   - *Control*: The watcher enforces canonical path validation: `[System.IO.Path]::GetFullPath($p).StartsWith("E:\MILO\")`.
4. **Unbounded Process Runaway**:
   - *Risk*: An agent entering an infinite loop or hanging on a blocked network socket.
   - *Control*: Hard subprocess timeout ceiling (default 300s) with forceful process-tree termination.
5. **No Audit Trail for Clipboard Executions**:
   - *Risk*: Actions taken via the bridge leaving no verifiable local record.
   - *Control*: Every executed task, exit code, and git diff hash must be written to an append-only log: `E:\MILO\data\bridge_audit.log`.

---

## 6. Recommended Implementation Sequence (Section F)

To maximize immediate productivity while maintaining zero financial risk:

```mermaid
flowchart LR
    M1[Milestone 1: Stage 1 Bridge] --> M2[Milestone 2: Vault & Audit Ledger]
    M2 --> M3[Milestone 3: Local Memory Engine]
    M3 --> M4[Milestone 4: Multi-Model Council]
    M4 --> M5[Milestone 5: Telegram & Sentinel]
```

1. **Milestone 1: Stage 1 Clipboard Development Bridge (`milo_bridge_watcher.ps1`)**  
   - Eliminates copy-paste friction immediately.
   - Provides a verified pipe between ChatGPT and local Antigravity.
   - Zero packages, zero spending, zero infrastructure.
2. **Milestone 2: Security Vault & Append-Only Audit Ledger**  
   - Implements hardware-backed Windows Credential Manager integration.
   - Implements SQLite SHA-256 hash-chained audit ledger.
3. **Milestone 3: Persistent Layered Memory Engine**  
   - Initializes `E:\MILO\memory/` with Markdown user profiles and local embedded search.
4. **Milestone 4: Multi-Model Council Dispatcher**  
   - Implements the adversarial proposer-challenger loop using free-tier Gemini and optional prepaid OpenRouter for Claude Sonnet.
5. **Milestone 5: Telegram Mobile Gateway & 24/7 Cloud Sentinel**  
   - Deploys `python-telegram-bot` and Cloudflare Worker for off-laptop alerts.

---

## 7. The Single Best Next Task with Acceptance Criteria (Section G)

### The Single Best Task:
> **Implement and empirically verify the native PowerShell Stage 1 Clipboard Bridge (`milo_bridge_watcher.ps1`) in `E:\MILO\scripts\`.**

### Why This Task First:
1. **Zero Financial Risk**: ₹0.00 setup cost, ₹0.00 recurring cost.
2. **Zero External Dependencies**: Uses Windows 11 built-in PowerShell cmdlets and .NET APIs.
3. **Immediate Developer Leverage**: Once operational, all subsequent MILO tasks can be handed off from ChatGPT to Antigravity with a single click, radically speeding up all future milestones.
4. **Pre-Existing Verification Protocol**: Comprehensive test cases are already authored in [`ACCEPTANCE_TESTS.md`](file:///e:/MILO/ACCEPTANCE_TESTS.md).

### Concrete Acceptance Criteria:
- [ ] **AC-1 (Signature Filtering)**: Arbitrary clipboard text (plain text, emails, random code) produces zero activity, zero popups, and zero disk writes.
- [ ] **AC-2 (Schema Validation)**: Inbound payloads lacking `protocol: MILO_TASK_V1` or `prompt` are rejected with an error log.
- [ ] **AC-3 (Path Sandboxing)**: Any task specifying an `allowed_paths` entry resolving outside `E:\MILO\` is blocked with a security warning.
- [ ] **AC-4 (Human Confirmation Modal)**: Spawns a Windows modal confirmation dialog showing Task ID, Objective, and Paths. Clicking "No" cleanly aborts with zero disk changes.
- [ ] **AC-5 (Execution via `agy.exe`)**: Clicking "Yes" executes `agy.exe -p ... --output-format json` non-interactively on the workspace.
- [ ] **AC-6 (Git Diff & Test Execution)**: Runs the specified `verification_command`, captures `git status --porcelain` and `git diff`, and formats a structured `### MILO_RESULT_V1` report.
- [ ] **AC-7 (Clipboard Output & Chime)**: Sets the result markdown onto the clipboard via `Set-Clipboard` and plays a native Windows notification chime.
- [ ] **AC-8 (Work Preservation)**: Under failure or timeout, **neither `git reset --hard` nor `git clean` is ever executed**; uncommitted files remain intact and a timestamped stash snapshot is created.
- [ ] **AC-9 (Hard Timeout Watchdog)**: If execution exceeds `timeout_seconds`, the process tree is killed cleanly without leaving orphan processes.
- [ ] **AC-10 (Deduplication)**: The watcher records the SHA-256 hash of processed payloads, preventing duplicate re-triggers on identical clipboard contents.

