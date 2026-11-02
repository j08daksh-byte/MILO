# MILO — Key Architectural Decisions Required (Revision 3)

**Author:** Principal AI Systems Architect  
**Project:** MILO (AI CEO, Operating System & Personal Companion)  
**Date:** November 3, 2026  
**Status:** Reconciled with Milestones 1.0–1.9 Completion; Awaiting Founder Review for Milestone 2.0  

---

## 1. Overview & Context Reconciliation

Following the completion and verification of **Milestones 1.0 through 1.9** (including `ContextStore`, `DecisionLogger`, `ConflictDetector`, bounded stream capture, expanded path validation, and 40 passing automated tests), this document reconciles earlier planning documents with the current state of the project.

### Reconciliation of Revision 2 Decisions

| Revision 2 Decision | Status / Outcome | Reconciled Reality |
| :--- | :--- | :--- |
| **Decision 1: Python 3.12 Downgrade** | **RESOLVED / CLOSED** | Kept Python 3.14.3. All 40 tests and core modules execute cleanly with zero wheel build issues because the architecture is lean and standard-library focused. Downgrade is unnecessary. |
| **Decision 2: ChatGPT Collaboration Bridge** | **RESOLVED / RE-SEQUENCED** | The Python coordinator + verified Antigravity CLI adapter (`agy.exe`) is established as the primary local execution engine. Remote bridges are scheduled for Phase 3. |
| **Decision 3: Multi-Model Decision Council** | **RE-SEQUENCED TO M 2.5** | Per founder directive, the Multi-Model Council runtime is deferred to Milestone 2.5 to prioritize Milestone 2.0: **Controlled Self-Development Engine**. |
| **Decision 4: API Billing & OpenRouter Wallet** | **RESOLVED / GATED** | Free-First baseline ($0.00 initial spend) is maintained. No paid API activation or prepaid wallets will be triggered without explicit founder authorization. |
| **Decision 5: Mobile Gateway (Telegram)** | **RE-SEQUENCED TO PHASE 3** | Scheduled for Milestone 3.2 after core engine and self-development are hardened. |
| **Decision 6: 24/7 Cloudflare Sentinel** | **RE-SEQUENCED TO PHASE 5** | Scheduled for Phase 5 (Night Shift / Cloud Sentinel). |

---

## 2. Ordinary Technical Decisions (Made Autonomously by Architect)

The following ordinary technical decisions have been made autonomously within architectural authority, requiring no founder intervention:
1. **Initial Storage Engine**: Using Python built-in `sqlite3` + atomic JSON replacement (`tempfile.mkstemp` + `os.replace`) to maintain 0 MB background RAM overhead and zero external database daemons.
2. **Stream Buffer Size**: Enforced 64 KB chunked threaded stream reader with a hard 10 MB ceiling (`MAX_OUTPUT_BYTES = 10485760`), completely closing the peak memory buffering vulnerability (`AUDIT-02`).
3. **Path Heuristics**: Added regex scanning for drive-relative slashes (`\Windows`, `/etc/`) and environment variable expansions (`%APPDATA%`, `$env:USERPROFILE`), closing `AUDIT-03`.
4. **Append-Only Decision Log**: Storing ADRs in `memory/decisions/DEC-XXXX.json` with an atomic lookup index `index.json`.

---

## 3. Exact Decisions Requiring Founder Approval for Milestone 2.0

### Decision 1: Milestone 2.0 Scope — Controlled Self-Development Engine
- **Context**: The founder has directed that MILO must be capable of inspecting its own codebase, identifying missing capabilities, researching improvements, planning changes, creating modules, integrating tools, testing changes, reviewing results, repairing bugs, and improving itself.
- **Proposed Scope for Milestone 2.0**:
  1. `core/self_dev/`: Introspection and capability gap discovery engine.
  2. Isolated workspace branching (`dev_workspaces/<branch_id>/` or Git worktrees).
  3. Test-first synthesis harness (requires 100% automated regression pass before staging).
  4. Non-destructive rollback protocol.
  5. Founder approval gate mechanism.
  6. OS-level isolation verification audit.
- **Options**:
  - **Option A (Recommended)**: **Approve Milestone 2.0 Scope as Defined**. Focus entirely on safe, controlled self-development before proceeding to the multi-model council.
  - **Option B**: Amend scope or prioritize alternative capabilities.
- **Founder Action Required**: Sign-off on Option A or provide modifications.

---

### Decision 2: Isolation Sandbox Mechanism for Self-Development Execution
- **Context**: Milestone 1.7 proved that `agy.exe` runs with Daksh's full Windows user privileges without a native OS sandbox. When MILO executes self-development tasks that generate, modify, and test code, what isolation mechanism should guard execution?
- **Options**:
  - **Option A (Recommended for Immediate Free-First Execution)**: **Subdirectory / Worktree Sandboxing + Hardened Coordinator Boundary**:
    - Self-development tasks execute strictly inside `dev_workspaces/dev_<id>/`.
    - Coordinator pre-validates that all file writes and command executions remain within `dev_workspaces/dev_<id>/`.
    - *Cost*: $0.00. *Overhead*: 0 MB RAM. *Setup*: Immediate.
  - **Option B**: **Windows Sandbox / Disposable Hyper-V Container**:
    - Spawns a disposable, isolated Windows Sandbox instance for executing untrusted test code.
    - *Cost*: $0.00. *Overhead*: ~2–4 GB RAM, requires Windows Virtualization enabled on host.
  - **Option C**: **Ephemeral Linux Cloud Worker**:
    - Dispatches self-development test runs to a remote Docker container on a Linux VPS over an encrypted tunnel.
    - *Cost*: ~$5.00/month. *Setup*: Requires VPS provisioning.
- **Recommendation**: **Option A** for Milestone 2.0 implementation, with an empirical isolation audit evaluating Option B/C for unattended execution.
- **Founder Action Required**: Select Option A, B, or C.

---

### Decision 3: Governance Red Lines & Approval Gate Enforcement
- **Context**: To prevent runaway or chaotic self-modification, strict boundaries must be established defining what MILO can and cannot modify autonomously.
- **Proposed Red Lines (Immutable to Self-Modification)**:
  1. [`memory/USER.md`](file:///E:/MILO/memory/USER.md) and `memory/founder/` (Founder identity and facts cannot be self-altered).
  2. [`memory/SOUL.md`](file:///E:/MILO/memory/SOUL.md) (Prime Directives and core values cannot be self-altered).
  3. [`MILO_MASTER_PROJECT_BIBLE.md`](file:///E:/MILO/MILO_MASTER_PROJECT_BIBLE.md) (Supreme governance mandate cannot be self-altered).
  4. Spending Limits ($0.00 initial baseline cannot be raised autonomously).
  5. The Approval Gate itself (MILO cannot remove or weaken the founder approval requirement).
  6. Production Promotion: Merging from `dev_workspaces/` to `master` strictly requires Daksh's manual confirmation.
- **Options**:
  - **Option A (Recommended)**: **Approve Proposed Red Lines & Mandatory Founder Gate**.
  - **Option B**: Permit autonomous merging of non-breaking patches (e.g. documentation or low-risk bug fixes) if 100% of tests pass, notifying the founder post-facto.
- **Recommendation**: **Option A**. Absolute safety and owner sovereignty.
- **Founder Action Required**: Confirm approval of Option A or specify adjustments.

---

### Decision 4: Multi-Model AI Council Sequence & Timing
- **Context**: The AI Council requires multi-model routing and adversarial peer review (e.g., Gemini Flash + Claude Sonnet Thinking).
- **Proposed Sequencing**:
  - Milestone 2.0: Controlled Self-Development Engine.
  - Milestone 2.5: Multi-Model AI Council Runtime & Tiered Routing.
- **Founder Action Required**: Confirm that Milestone 2.5 is the appropriate placement for the AI Council.
