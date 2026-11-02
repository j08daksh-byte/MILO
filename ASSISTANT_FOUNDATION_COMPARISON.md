# MILO — Assistant Foundation Comparison

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Scope:** In-depth comparative evaluation of candidate base platforms to serve as MILO's central executive core.

---

## 1. Candidate Overview

To deliver a single, unified MILO (avoiding the fragmentation of dozens of disjointed bots), the central foundation must handle:
1. Long-running conversational identity and user relationship.
2. Cross-session episodic, semantic, and procedural memory.
3. Multi-channel user access (terminal, web, mobile/messaging like Telegram/WhatsApp).
4. Tool orchestration and delegation to specialist subsystems.
5. Self-improvement and capability growth.
6. Local-first privacy with optional cloud execution.

The five primary foundation candidates evaluated are:
1. **Hermes Agent** (`NousResearch/hermes-agent`)
2. **OpenClaw** (`openclaw/openclaw`)
3. **Khoj** (`khoj-ai/khoj`)
4. **AnythingLLM** (`Mintplex-Labs/anything-llm`)
5. **Open Interpreter** (`openinterpreter/openinterpreter`)

---

## 2. In-Depth Multi-Dimensional Comparison

| Evaluation Dimension | Hermes Agent | OpenClaw | Khoj | AnythingLLM | Open Interpreter |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Official Repository** | [`NousResearch/hermes-agent`](https://github.com/NousResearch/hermes-agent) | [`openclaw/openclaw`](https://github.com/openclaw/openclaw) | [`khoj-ai/khoj`](https://github.com/khoj-ai/khoj) | [`Mintplex-Labs/anything-llm`](https://github.com/Mintplex-Labs/anything-llm) | [`openinterpreter/openinterpreter`](https://github.com/openinterpreter/openinterpreter) |
| **Primary Language & Runtime** | Python 3.11+ | Node.js / TypeScript | Python / FastAPI | Node.js / React | Python |
| **License** | **MIT** (Fully permissive) | **MIT** (Fully permissive) | **AGPL-3.0** (Copyleft, commercial restrictions) | **MIT** (Permissive) | **MIT** (Permissive) |
| **Maintenance Activity** | High (backed by Nous Research) | Very High (large open community) | High (backed by Khoj Inc.) | Very High (commercial SaaS + desktop) | Moderate (stable core) |
| **Native Windows Compatibility** | **Yes** (Native PowerShell installer + Desktop app + WSL2) | **Yes** (Node/npm on Windows, native installer) | **Partial** (Best via Docker/WSL; Windows manual setup) | **Yes** (Native Windows `.exe` desktop installer) | **Yes** (pip installable on Windows) |
| **Hardware Requirements** | Very light (harness runs on CPU, <500MB RAM) | Light (Node process, ~300-600MB RAM) | Moderate (FastAPI + local vector search) | Moderate (Electron desktop, ~800MB–1.5GB RAM) | Light (runs in terminal process) |
| **Persistent Memory Model** | **Layered Markdown & Profiles** (`~/.hermes/`, auto-summaries, cross-session skills) | SQLite / local state files / session memory | Embeddings + vector search over documents + chat logs | Vector DB (LanceDB/Chroma) + SQL chat history | In-memory conversation buffer + ephemeral state |
| **Self-Improvement System** | **Built-in Skill Creator** (generates and persists python/bash skills from experience) | Plugin loader / manual extension | Static prompts / RAG document ingestion | Static workspace prompts / agent skills | Ephemeral python script execution |
| **Multi-Channel Gateways** | **Native Built-in**: Telegram, Discord, Slack, WhatsApp, Signal | **Native Built-in**: WhatsApp, Telegram, Discord, Slack | Web UI, Obsidian plugin, Emacs, WhatsApp | Web UI, Desktop app, REST API | Terminal CLI, Local Web UI, Android Companion |
| **Tool Protocol Support** | **MCP (Model Context Protocol)**, native Python tools, external CLIs | Custom plugins, tool sandbox | Search connectors, document extractors | Internal plugins, workspace RAG agents | Local shell execution, python REPL, OS automation |
| **Model Independence** | Any OpenAI-compatible endpoint, OpenRouter, local endpoints, Nous Portal | Multi-provider API keys, Ollama, OpenAI, Anthropic | Local LLMs (Ollama) + Cloud APIs | Built-in local model runners + Cloud APIs | Local models + Cloud APIs |
| **Security Track Record** | Clean track record; standard API and local process isolation | **High-Severity Incidents** (CVE-2026-25253 RCE, loopback hijacking, permission leakage) | Clean; standard web app security | Clean; hardened multi-user RBAC | Execution warnings; relies on user prompt confirmation |
| **Antigravity Synergy** | **Excellent** (Shares Python ecosystem, MCP standard, modular design) | Moderate (Node runtime, separate ecosystem) | Low (AGPL restricts embedding into modular frameworks) | Low (Monolithic desktop/server, hard to decouple) | Moderate (CLI driven, lacks orchestration state machine) |

---

## 3. Deep-Dive Candidate Evaluations

### 3.1 Candidate 1: Hermes Agent (`NousResearch/hermes-agent`)
- **Architecture**: A persistent, self-improving personal agent harness built in Python. Features a core agent execution loop, an integrated multi-platform messaging gateway, an autonomous skill generation loop, and native Model Context Protocol (MCP) support.
- **Strengths**:
  - Memory is transparent and inspectable: stored as structured Markdown files in `~/.hermes/`, matching MILO's philosophy of inspectable, local-first intelligence.
  - Native autonomous skill creation: When Hermes accomplishes a complex multi-step task, it can synthesize and save the procedural solution as an executable skill for future re-use.
  - Model flexibility: Completely decoupled from any single LLM provider. Routes seamlessly through LiteLLM, OpenRouter, or direct API keys.
  - Multi-channel out-of-the-box: Can be contacted via Telegram, Discord, or CLI while sharing the exact same underlying memory and skill base.
- **Weaknesses**:
  - Requires sandboxing for automated script execution on Windows to avoid unintended host modifications.
  - While it supports tools and sub-agents, it does not include an integrated visual IDE or deep git-level multi-file refactoring engine like Aider.

### 3.2 Candidate 2: OpenClaw (`openclaw/openclaw`)
- **Architecture**: A Node.js/TypeScript-based autonomous personal agent gateway and runtime, originally known as Clawdbot/Moltbot.
- **Strengths**:
  - Extremely fast node runtime; matches our machine audit showing Node.js v24.12.0 installed.
  - Broad community-contributed plugin library and out-of-the-box messaging integrations.
- **Critical Vulnerabilities & Reasons for Rejection**:
  - **Severe Security History**: In early 2026, OpenClaw suffered from critical Remote Code Execution vulnerabilities (CVE-2026-25253 "ClawBleed") due to improper WebSocket cross-origin authentication on loopback interfaces. Malicious websites could silently hijack local OpenClaw instances.
  - **Permission Boundary Failure**: Rigorous security audits (including Trail of Bits) proved that OpenClaw frequently drops execution permissions between multi-step tool calls, allowing downstream autonomous tasks to exceed user-authorized boundaries.
  - **Maintainer Disclaimer**: Official documentation explicitly clarifies that OpenClaw is *not* designed as a hardened boundary against malicious or prompt-injected inputs.
  - **Conclusion**: Unacceptable security posture for an agent handling financial, business, and personal operations.

### 3.3 Candidate 3: Khoj (`khoj-ai/khoj`)
- **Architecture**: An offline-first, personal "second brain" and RAG engine built in Python and FastAPI.
- **Strengths**:
  - Superb document retrieval and personal knowledge management across Obsidian vaults, Markdown notes, PDFs, and web searches.
  - Privacy-first design with native local indexing.
- **Weaknesses & Rejection Reasons**:
  - **Licensing Constraint**: AGPL-3.0 is a strong copyleft license. Incorporating Khoj code directly into MILO would force all proprietary business logic, custom agents, and wrappers to be open-sourced under AGPL.
  - **Limited Agentic Autonomy**: Designed primarily for personal search and chat-assisted retrieval, not complex multi-step computer automation, coding pipelines, or autonomous business tasks.

### 3.4 Candidate 4: AnythingLLM (`Mintplex-Labs/anything-llm`)
- **Architecture**: A full-stack, desktop/server AI application providing chat, workspace separation, and RAG over documents.
- **Strengths**:
  - Zero-friction installer, clean desktop UI, robust multi-vector-database support.
- **Weaknesses & Rejection Reasons**:
  - **Monolithic Web/Electron Wrapper**: Built as a self-contained consumer application, making it rigid and clumsy to extend with custom headless business workflows, specialized coding agents, or CLI background daemons.
  - High idle resource usage (Electron desktop process) on a 16 GB machine.

### 3.5 Candidate 5: Open Interpreter (`openinterpreter/openinterpreter`)
- **Architecture**: Python-based natural language execution shell that runs code directly on the host computer.
- **Strengths**:
  - Instant terminal and OS interaction; highly capable at ad-hoc scripting and direct computer automation.
- **Weaknesses & Rejection Reasons**:
  - **Lack of Persistent State & Memory**: Open Interpreter is an execution shell, not an autonomous companion. It lacks multi-channel gateways, long-term personal user modeling, and multi-agent business planning.
  - Highly dangerous when unconstrained: executes shell commands directly on the user's host environment without structured verification gates.

---

## 4. Foundation Evaluation Scorecard

Each candidate is scored from 1 (poor) to 5 (exceptional) across MILO's essential criteria:

| Evaluation Metric | Weight | Hermes Agent | OpenClaw | Khoj | AnythingLLM | Open Interpreter |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Unified Personality & Memory** | 15% | **5** (Layered MD) | 4 | 4 | 3 | 2 |
| **Security & Permission Model** | 20% | **4** (Clean audit) | 1 (Severe RCEs) | 4 | 4 | 2 (Unconstrained) |
| **Tool Extensibility (MCP/API)** | 15% | **5** (Native MCP) | 4 | 2 | 3 | 4 |
| **Multi-Channel Access** | 10% | **5** (Telegram/etc.) | 5 | 3 | 2 | 1 |
| **Software Dev & Coding Synergy** | 10% | **4** | 3 | 2 | 2 | 4 |
| **Resource Efficiency on Windows** | 10% | **5** (<500MB RAM) | 4 | 3 | 3 (Heavy) | 4 |
| **License & Commercial Freedom** | 10% | **5** (MIT) | 5 (MIT) | 1 (AGPL-3.0) | 5 (MIT) | 5 (MIT) |
| **Self-Improvement Capability** | 10% | **5** (Skill synthesis)| 3 | 1 | 2 | 2 |
| **Weighted Total Score (out of 5.0)** | 100% | **4.70** | **3.40** | **2.85** | **3.05** | **2.80** |

---

## 5. Architectural Verdict & Foundation Recommendation

### The Primary Winner: Hermes Agent (`NousResearch/hermes-agent`)
**Hermes Agent** is overwhelmingly the strongest foundation for MILO's central core.
1. **True Unified Identity**: It operates as a persistent, learning companion rather than a transactional prompt bot.
2. **Transparent, Local-First Memory**: Its layered markdown memory model (`~/.hermes/memories/` and `skills/`) guarantees that private personal knowledge remains local, fully human-readable, and git-versionable.
3. **Open Architecture & Permissive MIT License**: Zero proprietary or AGPL lock-in.
4. **Clean Security Hygiene**: It avoids the systemic loopback RCE and permission-dropping architecture that compromised OpenClaw.
5. **Native Multi-Channel & MCP**: Supports Telegram messaging out of the box and natively connects to Model Context Protocol (MCP) servers, enabling clean integration with specialist engines.

### How Deficiencies Are Compensated
While Hermes Agent serves as the **Executive Mind and Communication Hub**, it will not be forced to do tasks where other tools excel:
- Coding and refactoring will be delegated to **Aider** via sub-process execution.
- Complex browser navigation will be delegated to **Browser Use** via MCP.
- Model routing, budget caps, and failovers will be governed by **LiteLLM**.
- Secure credentials will be locked in **Windows Credential Manager** via `keyring`.

