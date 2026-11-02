# MILO — Agent and Automation Ecosystem

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Scope:** Exhaustive evaluation of specialist engines, libraries, and automation frameworks to augment MILO's central core.

---

## 1. Architectural Philosophy: The Specialist Delegation Pattern

MILO operates on the **Single Executive, Specialized Workforce** pattern:
- The user only ever talks to **MILO**.
- When MILO encounters a complex specialized domain (e.g., deep multi-file codebase refactoring, visual web interaction, long-horizon data scraping, voice streaming), it dispatches the task to a battle-tested **Specialist Subsystem**.
- The specialist executes within a bounded sandbox, verifies its output, and reports back a concise synthesized summary and diff to MILO.

---

## 2. Specialist Domain Deep-Dives

### 2.1 Software Engineering & Coding: Aider vs. OpenHands vs. Goose

| Metric | Aider (`paul-gauthier/aider`) | OpenHands (`All-Hands-AI/OpenHands`) | Goose (`block/goose`) |
| :--- | :--- | :--- | :--- |
| **Repository URL** | [`paul-gauthier/aider`](https://github.com/paul-gauthier/aider) | [`All-Hands-AI/OpenHands`](https://github.com/All-Hands-AI/OpenHands) | [`block/goose`](https://github.com/block/goose) |
| **License** | **Apache-2.0** | **MIT** | **Apache-2.0** |
| **Architecture** | Lightweight Python CLI, Tree-sitter repo map, Git integration | Full-stack Python/Node/Docker sandbox environment | Rust binary / Python CLI with MCP tool integration |
| **Windows Support** | **Native Windows** (runs directly in PowerShell/cmd) | Requires Docker & WSL2 (heavy on Windows) | Native Windows support |
| **Resource Footprint** | Negligible (<100MB RAM, fast launch) | Heavy (Multi-GB Docker containers, high RAM) | Low (<200MB RAM) |
| **Git Awareness** | Exceptional (Auto-commits, clean diffs, rollback) | Moderate (Docker git workspace) | Moderate |
| **Model Efficiency** | Highly token-efficient (Architect mode, repo map pruning) | Token-heavy (Long autonomous loop prompts) | Token-efficient |
| **Maintenance** | Extremely active, weekly releases | Very active, venture-backed | Very active, Block-backed |
| **Verdict for MILO** | **SELECTED**: The undisputed best choice for MILO's coding engine. Runs natively on Windows without Docker, respects Git diffs, and matches MILO's empirical verification mandate. | **REJECTED**: Docker requirement is too heavy for current Windows setup (Docker not installed; C: low disk space). | **RESERVE**: Excellent secondary tool, especially for standalone MCP tasks. |

---

### 2.2 Browser Automation & Computer Use: Browser Use vs. Stagehand vs. Playwright

| Metric | Browser Use (`browser-use/browser-use`) | Stagehand (`browserbase/stagehand`) | Direct Playwright (`microsoft/playwright`) |
| :--- | :--- | :--- | :--- |
| **Repository URL** | [`browser-use/browser-use`](https://github.com/browser-use/browser-use) | [`browserbase/stagehand`](https://github.com/browserbase/stagehand) | [`microsoft/playwright`](https://github.com/microsoft/playwright) |
| **License** | **MIT** | **Apache-2.0** | **Apache-2.0** |
| **Core Mechanism** | Visual + DOM agent: uses Vision LLMs to navigate and act | AI-assisted Playwright wrapper (observe, act, extract) | Pure programmatic headless browser automation |
| **Language** | Python / TypeScript | TypeScript / Node.js | Python / Node.js / C# / Java |
| **Windows Support** | Native (installs Playwright Chromium binaries on Windows) | Native (Node-based) | Native |
| **Cost Profile** | Depends on Vision LLM tokens (Gemini Flash is ideal) | Token-efficient; cloud browser options available | **Zero LLM tokens** (Deterministic code) |
| **Reliability** | High on dynamic/unfamiliar websites | High for specific form workflows | **100% deterministic** for fixed target websites |
| **Verdict for MILO** | **SELECTED for Exploratory Research**: Perfect for ad-hoc business research, market discovery, and navigating novel portals. | **RESERVE**: Strong alternative if TypeScript runtime is preferred. | **SELECTED for Routine Automation**: Used directly for repetitive scheduled scraping tasks to avoid token expenditure. |

---

### 2.3 Model Routing, Gateway & Telemetry: LiteLLM vs. RouteLLM vs. OpenRouter

| Metric | LiteLLM (`BerriAI/litellm`) | RouteLLM (`lmsys/RouteLLM`) | OpenRouter (Hosted Cloud) |
| :--- | :--- | :--- | :--- |
| **Repository URL** | [`BerriAI/litellm`](https://github.com/BerriAI/litellm) | [`lmsys/RouteLLM`](https://github.com/lmsys/RouteLLM) | [openrouter.ai](https://openrouter.ai) (Hosted) |
| **License** | **MIT** | **Apache-2.0** | Proprietary Cloud API |
| **Execution** | Local Python library or lightweight proxy server | Local Python routing model / router | Remote cloud proxy |
| **Features** | 100+ provider bindings, budget caps, fallback chains, retries, quota tracking, caching | Smart routing between cheap and expensive models | Aggregated billing, model variety, fallback chains |
| **Cost Control** | **Enforces strict USD spend limits** and rate limits locally | Minimizes API cost via predictive routing | Spend limits set per API key in dashboard |
| **Telemetry** | Direct Prometheus/Langfuse export, latency & error logs | Routing accuracy statistics | Cloud usage dashboard |
| **Verdict for MILO** | **SELECTED**: Essential infrastructure. Directly implements MILO's Model Routing Policy (`config/model_routing.json`), tracking 5-hour quotas, retries, fallbacks, and zero unapproved spend. | **COMPLEMENTARY**: Can be integrated into LiteLLM to dynamically route between Tier 1 (Gemini) and Tier 2 (Claude). | **SUPPORTED PROVIDER**: Can serve as the backend gateway for LiteLLM to access Anthropic and GPT-OSS models with one credit balance. |

---

### 2.4 Voice & Conversational Multimodal: LiveKit vs. Piper + faster-whisper

| Metric | LiveKit Agents (`livekit/agents`) | Local Pipeline: faster-whisper + Piper |
| :--- | :--- | :--- |
| **Repository URLs** | [`livekit/agents`](https://github.com/livekit/agents) | [`SYSTRAN/faster-whisper`](https://github.com/SYSTRAN/faster-whisper) + [`rhasspy/piper`](https://github.com/rhasspy/piper) |
| **License** | **Apache-2.0** | **MIT** |
| **Architecture** | WebRTC-based real-time multimodal loop (Server + Client) | Direct audio capture $\rightarrow$ local STT $\rightarrow$ LLM $\rightarrow$ local TTS |
| **Latency** | <500ms conversational turn-around | ~800ms–1500ms on CPU |
| **Resource Cost** | Offloads audio stream to LiveKit Cloud (Free tier) or local server | Runs entirely on CPU; requires ~500MB RAM for models |
| **Windows Fit** | Web browser or desktop client connects via WebRTC | Native Python bindings running locally |
| **Verdict for MILO** | **PHASE 3 WINNER (Interactive Voice)**: Superior natural conversational feel with interruption handling. | **PHASE 1-2 WINNER (Offline Voice)**: Piper provides zero-cost, high-quality offline speech synthesis on Windows without GPU. |

---

### 2.5 Workflow Automation & Scheduling: Activepieces vs. n8n vs. APScheduler

| Metric | Activepieces (`activepieces/activepieces`) | n8n (`n8n-io/n8n`) | APScheduler (`agronholm/apscheduler`) |
| :--- | :--- | :--- | :--- |
| **Repository URL** | [`activepieces/activepieces`](https://github.com/activepieces/activepieces) | [`n8n-io/n8n`](https://github.com/n8n-io/n8n) | [`agronholm/apscheduler`](https://github.com/agronholm/apscheduler) |
| **License** | **MIT** (Permissive core) | **Sustainable Use License** (Fair-code) | **MIT** |
| **Runtime** | Node.js / TypeScript | Node.js / TypeScript | Python in-process |
| **Infrastructure** | Light server (Node process or Docker) | Server (Node process or Docker) | **Zero infrastructure** (embedded in MILO) |
| **Connectors** | 100+ business pieces (Gmail, Slack, Notion, Airtable) | 400+ nodes and enterprise connectors | Python code only (custom connectors) |
| **Visual Canvas** | Yes (clean, modern web workflow builder) | Yes (advanced flow canvas) | No (code-based cron/interval) |
| **Verdict for MILO** | **SELECTED for Visual Business Flows**: When the user needs a clean visual pipeline for business integrations. | **RESERVE**: Extremely powerful, but licensing requires care for commercial resale. | **SELECTED for Core Daemon Scheduling**: Runs MILO's internal heartbeats, proactive sweeps, and cron tasks with zero background overhead. |

---

### 2.6 User Interface & Frontends: NiceGUI vs. OpenUI vs. Next.js

| Metric | NiceGUI (`zauberzeug/nicegui`) | OpenUI (`wandb/openui`) | Next.js + shadcn/ui |
| :--- | :--- | :--- | :--- |
| **Repository URL** | [`zauberzeug/nicegui`](https://github.com/zauberzeug/nicegui) | [`wandb/openui`](https://github.com/wandb/openui) | [`vercel/next.js`](https://github.com/vercel/next.js) |
| **License** | **MIT** | **Apache-2.0** | **MIT** |
| **Architecture** | Python-native (FastAPI + Vue/Tailwind auto-binding) | Generative UI engine (React/HTML components) | Full-stack React framework |
| **Development Speed** | **Fastest**: Python developer builds full UI in 50 lines | High for dynamic ad-hoc generated components | Moderate; requires full frontend codebase |
| **Real-time State** | Automatic bidirectional WebSocket state sync | Component preview & export | Requires state management (Zustand/TanStack) |
| **Verdict for MILO** | **SELECTED for Primary Desktop/Web Dashboard**: Enables building a reactive, beautiful control center for MILO entirely in Python with zero build tools. | **SELECTED for Generative UI Cards**: Used by MILO to dynamically create interactive mini-widgets (financial charts, decision pills, approval forms) inside NiceGUI. | **FUTURE EXPANSION**: Can be introduced later if MILO is productized as a multi-tenant web application. |

---

## 3. Recommended Ecosystem Stack Matrix

| Capability Requirement | Selected Component | Repository Link | License | Windows Feasibility |
| :--- | :--- | :--- | :--- | :--- |
| **Central Mind & Gateway** | **Hermes Agent** | [`NousResearch/hermes-agent`](https://github.com/NousResearch/hermes-agent) | MIT | Native Windows / Python |
| **Coding Specialist** | **Aider** | [`paul-gauthier/aider`](https://github.com/paul-gauthier/aider) | Apache-2.0 | Native Windows / Python |
| **Browser Specialist** | **Browser Use** | [`browser-use/browser-use`](https://github.com/browser-use/browser-use) | MIT | Native Playwright on Windows |
| **Model Gateway & Routing** | **LiteLLM** | [`BerriAI/litellm`](https://github.com/BerriAI/litellm) | MIT | Native Python library/proxy |
| **Credential Vault** | **`keyring` (WinVault)** | [`jaraco/keyring`](https://github.com/jaraco/keyring) | MIT | Native Windows Credential Manager |
| **Local Vector & Memory** | **LanceDB** + SQLite FTS5 | [`lancedb/lancedb`](https://github.com/lancedb/lancedb) | Apache-2.0 | Native serverless embedded |
| **Local Scheduling Engine** | **APScheduler** | [`agronholm/apscheduler`](https://github.com/agronholm/apscheduler) | MIT | Native in-process Python |
| **Visual Dashboard** | **NiceGUI** + **OpenUI** | [`zauberzeug/nicegui`](https://github.com/zauberzeug/nicegui) | MIT | Native Python / Web |
| **Local Voice Synthesis** | **Piper TTS** | [`rhasspy/piper`](https://github.com/rhasspy/piper) | MIT | Fast CPU ONNX binary |
| **Observability & Tracing** | **Langfuse** (Self-host / Free Cloud) | [`langfuse/langfuse`](https://github.com/langfuse/langfuse) | MIT (Core) | Cloud free tier / local |

