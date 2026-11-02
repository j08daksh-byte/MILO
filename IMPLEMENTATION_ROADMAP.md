# MILO — Phased Implementation Roadmap (Revision 2)

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Staged Implementation Plan (Revision 2 — Awaiting User Approval)

---

## 1. Roadmap Architecture & Execution Principles

MILO’s implementation is divided into **5 sequential phases**. Every phase follows the **Empirical Verification Mandate**:
- No phase begins until the preceding phase’s automated verification tests pass.
- All code is backed by automated tests, linting, and git tracking on drive `E:\`.
- **Zero unapproved API spending**: Hardware-backed credential management and LiteLLM budget caps are verified in Phase 1 before any external API is called.

```mermaid
flowchart LR
    Phase1[Phase 1: Secure Core & Router] --> Phase2[Phase 2: AI Bridge & Executive Mind]
    Phase2 --> Phase3[Phase 3: Multi-Model Council]
    Phase3 --> Phase4[Phase 4: Specialist Engines & UI]
    Phase4 --> Phase5[Phase 5: 24/7 Cloud Sentinel]
```

---

## 2. Phase Breakdown & Deliverables

### Phase 1: Environment, Credential Vault & Budget Router
**Estimated Effort:** 2–3 Days  
**Prerequisites:** User decision on Python 3.12 installation.  
**Budget Required:** ₹0  

*   **Task 1.1**: Initialize standard Python 3.12 virtual environment at `E:\MILO\.venv`.
*   **Task 1.2**: Implement `milo.security.vault` using `jaraco/keyring` to store secrets exclusively in the Windows Credential Manager (`win32cred`); zero plaintext `.env` files.
*   **Task 1.3**: Implement `milo.routing.router` wrapping `litellm` to enforce [`config/model_routing.json`](file:///e:/MILO/config/model_routing.json):
    - Strict `$0.00` default budget limit.
    - 5-hour rolling quota and weekly quota counters.
    - Automatic provider fallbacks.
*   **Task 1.4**: Implement append-only SQLite Audit Ledger with SHA-256 hash chaining at `E:\MILO\data\audit_ledger.db`.
*   **Verification Criteria**:
    - [ ] `pytest tests/test_vault.py`: Secrets saved/retrieved from Windows Credential Manager; zero plaintext keys on disk.
    - [ ] `pytest tests/test_router.py`: Budget limits reject unauthorized paid calls before dispatching network requests.
    - [ ] `pytest tests/test_audit.py`: Cryptographic hash chain verifies immutability of transaction logs.

---

### Phase 2: AI Collaboration Bridge & Executive Core
**Estimated Effort:** 3–4 Days  
**Prerequisites:** Phase 1 verified.  
**Budget Required:** ₹0  

*   **Task 2.1 (ChatGPT Bridge - Stage 1)**: Implement file-based task mailbox at `E:\MILO\.milo\bridge/`:
    - `inbox.json`: ChatGPT generates structured task specifications.
    - `bridge_watcher.py`: Reads `inbox.json`, executes tasks via `agy.exe` or `aider`, runs automated test verification, and outputs `outbox.json` with diffs and test results.
*   **Task 2.2**: Integrate **Hermes Agent** executive loop into `milo.core.engine` with persistent identity and system prompt.
*   **Task 2.3**: Implement Layered Memory at `E:\MILO\memory/`:
    - Human-readable markdown files for user profiles and preferences.
    - Embedded **LanceDB** vector database on `E:\` for semantic retrieval over documents and conversation history.
*   **Task 2.4**: Connect asynchronous Telegram Bot gateway (`python-telegram-bot`) for remote mobile access and Ring 2 approval notifications.
*   **Verification Criteria**:
    - [ ] A sample task manifest dropped into `inbox.json` runs via `agy.exe`, executes tests, and writes complete diff to `outbox.json`.
    - [ ] Hermes core retains memory across process restarts; memories are inspectable in `E:\MILO\memory/*.md`.
    - [ ] User can send a prompt via Telegram and receive a verified response in <3 seconds.

---

### Phase 3: Multi-Model Decision Council & Escalation Protocol
**Estimated Effort:** 3–4 Days  
**Prerequisites:** Phase 2 verified.  
**Budget Required:** ₹0 (Within free tier) or ₹500 (Prepaid OpenRouter balance)  

*   **Task 3.1**: Implement `milo.council.orchestrator`:
    - Manages multi-model dialectic rounds: Proposer (Claude Sonnet) vs Adversarial Challenger (GPT-OSS / Gemini Pro).
    - Anonymizes inputs to prevent model brand sycophancy.
    - Limits debates to maximum 2 rounds to avoid token inflation.
*   **Task 3.2**: Implement Context Pruner utility: extracts only task objective, concrete evidence, isolated error logs, and git diffs before dispatching to council members.
*   **Task 3.3**: Implement Chairman Synthesis & Disagreement Logger:
    - Synthesizes the final balanced recommendation.
    - Explicitly records points of irreconcilable contention and an uncertainty score (1–5).
*   **Task 3.4**: Implement Empirical Sandbox Verification Gate:
    - Code proposals from the council are automatically run against unit tests, linters, and compiler checks. **Majority voting is rejected; tests decide correctness.**
*   **Task 3.5**: Wire Ring 2 Human Approval Gate for all consequential decisions.
*   **Verification Criteria**:
    - [ ] Council triggers on a sample architectural dilemma; Proposer and Challenger produce blind analyses; Chairman synthesizes report with logged disagreements.
    - [ ] A flawed code proposal backed by model consensus is automatically vetoed by a failing unit test in the sandbox.
    - [ ] Ring 2 action halts execution until explicit approval is received via Telegram / UI.

---

### Phase 4: Specialist Workforce & Unified Dashboard
**Estimated Effort:** 3–5 Days  
**Prerequisites:** Phase 3 verified.  
**Budget Required:** ₹0  

*   **Task 4.1**: Integrate **Aider** specialist module (`milo.specialists.coder`) for automated multi-file code editing, git diffing, and test generation.
*   **Task 4.2**: Integrate **Browser Use** specialist module (`milo.specialists.browser`) for visual web research and portal automation via Playwright.
*   **Task 4.3**: Build **NiceGUI** reactive web control center at `localhost:8080`:
    - Live chat stream with MILO.
    - Real-time telemetry dashboard (5-hour quota, weekly spend, model latencies).
    - Interactive "Approval Required" cards for Ring 2 actions.
    - Memory viewer to inspect and edit what MILO knows.
*   **Task 4.4**: Integrate **Piper TTS** for ultra-fast local neural voice output on CPU (zero cloud audio billing).
*   **Verification Criteria**:
    - [ ] MILO autonomously instructs Aider to add a feature to a test repository; passes tests and commits cleanly.
    - [ ] NiceGUI dashboard launches in browser, consuming <80MB RAM.
    - [ ] Piper TTS synthesizes clean voice output locally in <500ms on CPU.

---

### Phase 5: 24/7 Cloud Sentinel & Interactive Tunnel Bridge
**Estimated Effort:** 2–3 Days  
**Prerequisites:** Phase 4 verified.  
**Budget Required:** ₹0 (Cloudflare Free Tier)  

*   **Task 5.1**: Deploy a lightweight **Cloudflare Worker** with Cron Trigger running every 30 minutes in the cloud.
*   **Task 5.2**: Cloud Sentinel checks RSS feeds, business alerts, and inbox priority flags while the laptop is asleep; sends instant Telegram alerts on anomalies.
*   **Task 5.3 (ChatGPT Bridge - Stage 2)**: Expose local FastMCP server via a private **Cloudflare Tunnel** (`cloudflared`) to a private Custom GPT in ChatGPT, allowing hands-free task execution and file inspection directly from the ChatGPT chat window.
*   **Verification Criteria**:
    - [ ] Laptop is placed in sleep mode; Cloud Sentinel successfully triggers on schedule in the cloud.
    - [ ] Urgent alert fires and delivers directly to user's Telegram phone app.
    - [ ] Custom GPT in ChatGPT executes a tool call through the tunnel to inspect a file in `E:\MILO`.
