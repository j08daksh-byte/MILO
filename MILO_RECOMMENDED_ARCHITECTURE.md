# MILO — Recommended Minimal Architecture (Revision 2)

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Architecture Revision 2 (Incorporating AI Collaboration & Multi-Model Council)  
**Scope:** Minimal, high-leverage blueprint for MILO as a unified personal AI companion and autonomous business OS.

---

## 1. Core Architectural Tenets

1. **The Unified Central Coordinator**: The user interacts with **one central MILO**. MILO coordinates all specialist models, subagents, and tools. Specialist models (e.g. Claude Sonnet, GPT-OSS) never operate as disconnected standalone chatbots.
2. **AI Collaboration Bridge**: Native, low-friction task handoff between the active **ChatGPT development conversation** and the **local Antigravity workspace**, minimizing manual copy-pasting.
3. **Multi-Model Decision Council**: Important decisions undergo an adversarial multi-model dialectic (proposer vs. challenger). **Majority voting is explicitly rejected**; empirical automated tests and human sign-off decide correctness.
4. **Zero-Plaintext Security**: API keys live exclusively in the **Windows Credential Manager** (`win32cred`); zero `.env` secrets on disk.
5. **Decoupled Local/Cloud Hybrid**: Personal private memory remains local on drive `E:\`; cloud execution is restricted to pruned context and governed by strict USD budget limits.

---

## 2. Minimal High-Leverage Architecture Diagram

```mermaid
flowchart TD
    subgraph ExternalCollaboration [AI Collaboration & Control]
        ChatGPT[ChatGPT Web / Desktop Conversation]
        Bridge[Local Bridge: File Mailbox + FastMCP / Cloudflare Tunnel]
        User[User Touchpoints: Telegram + NiceGUI Dashboard]
    end

    subgraph CentralCoordinator [MILO Central Mind & Chairman]
        Executive[Hermes Agent Core Execution Loop]
        CouncilMgr[Multi-Model Council Manager]
        MemEngine[Layered Memory: Markdown Profiles + LanceDB on E:\]
    end

    subgraph DecisionCouncil [Multi-Model Adversarial Council]
        Proposer[Proposer Specialist: Claude Sonnet]
        Challenger[Adversarial Challenger: GPT-OSS 120B / Gemini Pro]
        Arbitrator[Critical Arbitrator: Claude Opus - Escalation Only]
    end

    subgraph GovernanceAndSafety [Security & Policy Guardrails]
        Vault[Windows Credential Manager / keyring]
        Router[LiteLLM Gateway & Budget Controller - $0.00 Default]
        Audit[SHA-256 Hash Chained SQLite Audit Ledger]
        Gate[Ring 2 Human Approval Gate]
    end

    subgraph SpecialistExecution [Specialist Workforce]
        AGY_CLI[Antigravity CLI `agy.exe` Harness]
        Coder[Aider Coding Specialist]
        Browser[Browser Use / Playwright Web Specialist]
        Sentinel[APScheduler Local + Cloudflare Worker 24/7 Remote]
    end

    ChatGPT <--> Bridge <--> CentralCoordinator
    User <--> CentralCoordinator
    CentralCoordinator <--> DecisionCouncil
    CentralCoordinator --> GovernanceAndSafety
    GovernanceAndSafety --> SpecialistExecution
    SpecialistExecution --> Verification[Automated Test / Lint / Build Sandbox]
    Verification --> CentralCoordinator
```

---

## 3. Subsystem Breakdown

### 3.1 AI Collaboration Bridge (ChatGPT $\leftrightarrow$ Antigravity)
- **Immediate Mechanism (Stage 1)**: Structured File Mailbox in `E:\MILO\.milo\bridge/`:
  - `inbox.json`: ChatGPT generates structured execution manifests.
  - A local watcher runs tasks using `agy.exe` or `aider`, verifies tests, and writes `outbox.json` containing diffs and execution logs.
- **Interactive Mechanism (Stage 2)**: A local FastMCP server exposed via a private **Cloudflare Tunnel** to a Custom GPT in ChatGPT. ChatGPT can invoke `POST /execute` directly to read files, run tests, and inspect workspace diffs hands-free.

### 3.2 The Multi-Model Decision Council
- **Trigger**: Consequential architectural choices, financial authorizations, security policy modifications, or complex debugging deadlocks.
- **Operational Cycle**:
  1. *Blind Initial Opinions*: Proposer (Claude Sonnet) and Challenger (GPT-OSS / Gemini Pro) draft independent solutions without seeing each other's output.
  2. *Adversarial Cross-Examination*: Arguments are anonymized and swapped for rigorous counter-evidence and flaw detection.
  3. *Empirical Verification*: Proposed code or schema must pass automated unit tests and linter checks in the sandbox.
  4. *Chairman Synthesis*: MILO synthesizes the recommendation, explicitly documenting points of contention and uncertainty scores (1–5).
  5. *Human Sign-Off*: Consequential actions (Ring 2) are held until confirmed by the user.

### 3.3 Specialist Execution Engines
- **Coding Specialist**: **Aider** ([`paul-gauthier/aider`](https://github.com/paul-gauthier/aider)) operating natively on Windows. Handles multi-file refactoring, Git auto-commits, and diff generation.
- **Web Specialist**: **Browser Use** ([`browser-use/browser-use`](https://github.com/browser-use/browser-use)) driving headless Playwright for market research and portal automation.
- **Antigravity Harness**: **`agy.exe`** subprocess integration utilizing `--input-format stream-json` and `--output-format json` for Antigravity-native tasks.

### 3.4 Governance, Memory & Telemetry
- **Model Routing & Budgets**: **LiteLLM** enforces [`config/model_routing.json`](file:///e:/MILO/config/model_routing.json), tracking 5-hour rolling quotas, retries, and a strict `$0.00` default budget limit.
- **Credential Storage**: **`jaraco/keyring`** stores all secrets inside the hardware-backed Windows Credential Locker.
- **Memory**: Personal preferences in `~/.milo/memories/*.md`; semantic vector search in serverless **LanceDB** on drive `E:\`.
- **Audit Ledger**: Append-only SQLite database with SHA-256 hash chaining at `E:\MILO\data\audit_ledger.db`.

---

## 4. 24/7 Awake-Independent Scheduling

- **Local Tasks (Laptop Awake)**: Managed by **APScheduler** in Python (local git sweeps, disk cleanup, morning reports).
- **Remote Sentinel (Laptop Asleep)**: A free **Cloudflare Worker** running on Cron Triggers (every 30 min):
  - Monitors high-priority market alerts, incoming email flags, or webhooks.
  - Sends high-priority push notifications directly to the user's **Telegram** bot.
  - Stashes pending tasks in a cloud queue for local MILO processing upon laptop wake.
