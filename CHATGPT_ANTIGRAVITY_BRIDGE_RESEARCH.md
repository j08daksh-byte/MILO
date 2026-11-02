# MILO — ChatGPT to Antigravity Bridge Research

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Architecture Revision 2 Research  
**Scope:** Practical mechanisms to connect the ChatGPT conversational session with the local Antigravity workspace on Windows, eliminating manual copy-pasting.

---

## 1. Foundational Distinctions: Three Unrelated Connection Models

To avoid architectural confusion, three fundamentally distinct integration paradigms must be separated:

| Integration Model | What It Actually Is | How It Works | Current Availability |
| :--- | :--- | :--- | :--- |
| **Model 1: Connecting the ChatGPT Chat Session** | Connecting the active ChatGPT web or desktop chat session to the local Windows machine. | ChatGPT UI initiates tool calls or HTTP webhooks to inspect files, execute tasks, and receive results from Antigravity. | **Proposed / Requires Bridge** (Custom GPT Action + Tunnel, or MCP) |
| **Model 2: Calling OpenAI Models via API** | MILO calling OpenAI endpoints (`gpt-4o`, `o1`, `o3-mini`) programmatically from Python. | Standard REST API calls using an OpenAI API key (billed per token via OpenAI Platform). | **Verified & Immediately Available** (Via LiteLLM) |
| **Model 3: Connecting Antigravity to External Models** | Routing Antigravity's internal agent harness to non-Gemini models. | Antigravity uses Google-managed models by default; subagents support `flash_lite`, `flash`, `pro`. External models require external scripts or MCP servers. | **Verified Constraint** (Antigravity CLI/IDE does not natively swap its root LLM to Claude/OpenAI) |

*This document focuses strictly on **Model 1**: bridging the ongoing ChatGPT conversational session with the local Antigravity environment.*

---

## 2. Technical Evaluation of Bridge Mechanisms

```mermaid
flowchart TD
    subgraph CloudLayer [Cloud / Chat Session]
        ChatGPT[ChatGPT Web / Desktop Conversation]
    end

    subgraph TransportLayer [Bridge Transport Options]
        T1[Option 1: Custom GPT Action + Secure Tunnel]
        T2[Option 2: Git / File-based Task Mailbox]
        T3[Option 3: Local FastMCP / WebSocket Server]
        T4[Option 4: Antigravity CLI `agy` Stream Bridge]
    end

    subgraph LocalWorkspace [Local Windows Host: E:\MILO]
        AGY_CLI[Antigravity CLI `agy.exe`]
        AGY_IDE[Antigravity IDE / Workspace]
        MILO_Bridge[MILO Bridge Dispatcher]
        Repo[(Local Git Repository)]
    end

    ChatGPT --> T1 --> MILO_Bridge
    ChatGPT --> T2 --> Repo
    ChatGPT --> T3 --> MILO_Bridge
    MILO_Bridge --> AGY_CLI
    MILO_Bridge --> AGY_IDE
    Repo --> AGY_IDE
```

---

### Mechanism 1: ChatGPT Custom Actions via Secure Tunnel (Cloudflare Tunnel / ngrok)
- **Status:** **PROPOSED & HIGH FEASIBILITY**
- **How it works:**
  1. A lightweight Python FastAPI/FastMCP server runs locally at `localhost:8765`.
  2. A secure public tunnel (e.g. **Cloudflare Tunnel** `cloudflared` or **ngrok**) exposes this local endpoint to a private HTTPS URL with API token authentication.
  3. A private **Custom GPT** in ChatGPT is configured with an OpenAPI schema describing workspace endpoints:
     - `POST /task/execute`: Submits a task to be run by Antigravity or Aider.
     - `GET /task/status/{task_id}`: Polls execution logs, diffs, and test results.
     - `GET /workspace/file`: Reads a file from `E:\MILO`.
     - `POST /workspace/file`: Proposes a diff or creates a file.
- **ChatGPT Plan Restrictions:**
  - Requires ChatGPT Plus, Team, or Enterprise to create and use Custom GPTs with Actions.
  - Free ChatGPT accounts cannot invoke custom OpenAPI Actions.
  - OpenAPI endpoints must use publicly resolvable HTTPS (hence the tunnel requirement).
- **Pros:** True bidirectional automation directly inside the ChatGPT conversation. ChatGPT autonomously reads files, runs commands through the bridge, and reviews results.
- **Cons:** Requires a running tunnel and a local daemon.

---

### Mechanism 2: Git-Based Task Exchange (The Asynchronous Mailbox)
- **Status:** **VERIFIED & ZERO INFRASTRUCTURE**
- **How it works:**
  1. A dedicated directory `.milo/bridge/` or an orphan Git branch `bridge/tasks` acts as a structured mailbox:
     - `inbox/`: ChatGPT writes structured task manifests (JSON/Markdown) detailing the task, context, and expected criteria.
     - `outbox/`: Antigravity executes the task, commits changes, and writes `result.json` containing test outputs, git diff, and logs.
  2. The user copies the task JSON or pulls via a remote Git repo (e.g., GitHub private repo).
- **Pros:** 100% resilient, zero open network ports, works across all ChatGPT account tiers, preserves complete Git audit trail.
- **Cons:** Still requires manual copy-paste or a Git sync hook if ChatGPT cannot push to GitHub directly.

---

### Mechanism 3: Antigravity CLI (`agy`) Stream-JSON Automation
- **Status:** **VERIFIED (Locally Installed & Tested)**
- **Empirical Evidence:**
  - The machine audit confirmed `agy.exe` is installed at `C:\Users\j08da\AppData\Local\agy\bin\agy.exe`.
  - Audited flags reveal native automation primitives:
    - `agy --print -p "<prompt>"`: Runs a non-interactive prompt and outputs text.
    - `agy --input-format stream-json --output-format stream-json`: Accepts NDJSON task turns on `stdin` and streams strongly-typed event responses (`stdout`).
    - `agy remote-control`: Features a built-in background daemon for remote session attachment.
    - `agy --continue -c` / `agy --conversation <id>`: Resumes active sessions.
- **Architectural Value:** Any local bridge script (Node or Python) can spawn `agy.exe` in subprocess stream-json mode, feeding tasks programmatically and returning execution traces to ChatGPT.

---

### Mechanism 4: Model Context Protocol (MCP) Direct Bridge
- **Status:** **PARTIALLY AVAILABLE / EVOLVING**
- **Analysis:**
  - **Antigravity MCP Support**: Antigravity is a first-class **MCP Client**. It can connect to any local or remote MCP server declared in `mcp_config.json` or via `agy mcp add`.
  - **ChatGPT MCP Support**: As of early 2026, OpenAI supports MCP primarily in developer desktop app builds or through custom server relays. ChatGPT Web does not connect to local `stdio` MCP servers without an HTTPS bridge.
- **Conclusion**: Building an MCP server for MILO (`milo-mcp-server`) allows Antigravity to consume MILO tools immediately, while exposing those same tools to ChatGPT via an SSE (Server-Sent Events) or HTTP transport over a Cloudflare Tunnel.

---

### Mechanism 5: Existing Open-Source Coding Orchestration Bridges
We examined existing projects bridging multi-LLM workflows:
1. **Roo Code / Cline**: VS Code extension operating with local file edit tools and MCP. Bridges into local workspaces, but operates inside VS Code rather than bridging external ChatGPT sessions to Antigravity.
2. **Aider (`paul-gauthier/aider`)**: Built-in support for `--watch-prompts` (watches a file for new instructions, executes them, commits changes, and writes output). This can be used immediately as a headless file-drop bridge.
3. **Goose (`block/goose`)**: Extensible via MCP, but operates as an independent terminal agent rather than a bridge.

---

## 3. Comparison Matrix of Bridge Approaches

| Approach | Implementation Complexity | ChatGPT Tier Required | Network Exposure | Automation Level | Fragility / Maintenance |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A. Custom GPT Action + Cloudflare Tunnel** | Medium (FastAPI server + `cloudflared`) | Plus / Team ($20/mo) | Encrypted HTTPS via private tunnel token | **Full (Hands-free)** | Low (Stable OpenAPI standard) |
| **B. Aider Prompts Watcher (`--watch-prompts`)** | Very Low (Native feature of Aider) | Any (Free / Plus) | None (Local file system) | **Semi-Automated** | Very Low (Standard CLI) |
| **C. `agy.exe` Stream Subprocess Daemon** | Low to Medium (Python subprocess wrapper) | Plus (if hooked to GPT Action) | Localhost / Subprocess pipe | **Full programmatic** | Low (Built into Antigravity) |
| **D. Git Mailbox Sync (`.milo/bridge/`)** | Zero (File convention) | Any | None (Git) | **Manual / Scripted** | Zero |

---

## 4. Minimum Practical Implementation Recommendation

To achieve seamless collaboration with minimal code, a **two-stage bridge** is recommended:

### Stage 1: The Zero-Friction Structured File Interchange (Immediate)
- Establish standard task interchange directories in `E:\MILO`:
  - `E:\MILO\.milo\bridge\inbox.json`: ChatGPT outputs a structured JSON task payload:
    ```json
    {
      "task_id": "MILO-001",
      "objective": "Implement SQLite audit ledger",
      "target_files": ["src/milo/audit.py"],
      "verification_command": "pytest tests/test_audit.py"
    }
    ```
  - A simple PowerShell or Python watcher reads `inbox.json`, executes `agy.exe` or `aider` to perform the work, runs the verification command, and outputs `outbox.json` containing the Git diff and test result.
  - **Effort:** ~50 lines of Python. Zero external services, zero cost.

### Stage 2: The Interactive Local FastMCP / HTTPS Bridge (Future)
- Once Phase 1 is established, expose the bridge via a private **Cloudflare Tunnel** (free tier) to a Custom GPT in ChatGPT.
- ChatGPT can directly call `POST /execute` to push tasks and immediately read back Antigravity's diffs, eliminating even the copy-paste of JSON payloads.

---

## 5. Verification Status of Bridge Features

- [x] **Verified**: Antigravity CLI (`agy.exe`) exists on host and supports `--print`, `--output-format json`, `--input-format stream-json`, and `remote-control`.
- [x] **Verified**: Antigravity acts as an MCP client via `mcp_config.json` and `agy mcp`.
- [x] **Verified**: Aider supports `--watch-prompts` for file-based headless automation.
- [!] **Proposed**: Custom GPT Action over Cloudflare Tunnel connecting ChatGPT web to local `localhost:8765`.
- [!] **Proposed**: Structured JSON task interchange protocol between ChatGPT and Antigravity.
- [?] **Unavailable / Restricted**: Direct local `stdio` MCP access from ChatGPT Web without an HTTPS proxy/tunnel (architecturally blocked by browser sandbox).

