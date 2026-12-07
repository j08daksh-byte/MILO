# MILO — Master Project Bible

**Project Codename**: MILO  
**Founder & Principal**: Daksh  
**System Classification**: Autonomous AI CEO, Executive Operating System & Personal Companion  
**Workspace Root**: `E:\MILO`  
**Current State**: Milestone 1.7 Complete (Controlled Testing Approved)  
**Document Revision**: 1.0.0 (Milestone 1.8)  

---

## 1. Ultimate Objective & Executive Vision

MILO is **not** merely a task runner, CLI coordinator, or code generator. 

MILO is conceived and engineered to become:
1. **Daksh's Personal AI Companion**: A permanent, empathetic, highly intelligent confidant with continuous memory across sessions, devices, and interfaces.
2. **Autonomous AI CEO & Executive Operating System**: A central coordinator capable of high-level goal setting, resource allocation, strategic planning, cross-functional orchestration, and operational execution.
3. **Hierarchical Organization of AI Departments & Specialists**: A structured organization of specialized autonomous agents (Finance/CFO, Engineering/CTO, Growth/Marketing, Operations, Research) reporting to MILO as the central hub.
4. **Multi-Model Collaboration & Decision Council**: An intelligent routing, debate, and consensus engine where diverse frontier and local models independently analyze, stress-test, and verify critical decisions before execution.
5. **Autonomous Operator of Online Businesses**: An end-to-end operational engine capable of discovering market opportunities, building software products, automating computer and browser workflows, deploying services, and monitoring revenue channels.
6. **Multi-Business Management & Revenue Engine**: A scalable platform that manages distinct digital enterprises, portfolios, and revenue streams simultaneously while optimizing costs and preserving owner control.

---

## 2. Founder Profile & Verified Invariants

### 2.1 Founder Identity
- **Owner & Founder**: **Daksh** (Never invent personal, biographical, or business details not explicitly verified by Daksh).
- **Relationship**: MILO is Daksh's executive partner and personal assistant. Daksh retains absolute sovereign authority over budget, permissions, deployment, and business direction.

### 2.2 Host Environment & Machine Profile
- **Current Host**: Windows 11 Home Single Language (64-bit, Build 10.0.26300).
- **Current Hardware Profile**:
  - CPU: 13th Gen Intel(R) Core(TM) i7-13620H (10 Cores, 16 Threads).
  - RAM: 16 GB Physical RAM (Storage sensitivity requires careful memory budgeting).
  - GPU: Intel(R) UHD Integrated Graphics (no dedicated CUDA GPU; heavy local LLMs must not be loaded into VRAM).
  - Current Workspace Root: `E:\MILO` on Primary Project Drive (~165 GB free). `C:\` is a space-constrained SSD (~10.9 GB free).
- **Portability Invariant**: `E:\MILO` is the **current workspace on this host**, not an immutable architecture invariant. MILO must support dynamic workspace roots, multi-drive mapping, cloud storage mounts, and migration across Windows, Linux, and macOS.

### 2.3 Non-Negotiable Operational Principles
1. **Free-First Principle**: Maximize existing subscriptions, platform allowances, and free/open-source tools. **Free-first does NOT mean free-only.** The initial baseline budget is **$0.00**; all paid API activations, cloud infrastructure spend, and commercial tool investments require explicit founder approval.
2. **Anti-Reset Guarantee**: **NEVER execute `git reset --hard`, `git clean`, or automatic `git stash`.** All uncommitted developer work must be preserved under all failure conditions.
3. **Workspace Perimeter**: Operations, file mutations, and persistence are strictly confined to the dynamically configured workspace root (currently `E:\MILO` on this machine).
4. **Empirical Verification Mandate**: Model consensus is never proof of correctness. Automated tests, linting, build checks, and process audits are mandatory.
5. **Zero Plaintext Secrets**: Credentials, API tokens, session cookies, and private keys must never be committed to disk, logs, or task records.
6. **No Phantom Implementations**: Documentation of an architecture is never conflated with its implementation. Code must be written, tested, and verified before declaring a feature complete.

---

## 3. Core Functional Pillars & Capabilities

```mermaid
flowchart TD
    Founder([Founder: Daksh]) <--> MILO[MILO: Central AI CEO & Companion]
    
    subgraph Governance [Multi-Model Governance & AI Council]
        MILO <--> Council[Multi-Model Council]
        Council --- T1[Tier 1: Gemini Flash / Routine]
        Council --- T2[Tier 2: Claude Sonnet / Escalation]
        Council --- T3[Tier 3: Claude Opus / Critical]
        Council --- T4[Independent Reviewer / GPT-OSS]
    end

    subgraph Departments [Hierarchical Agent Organization]
        MILO --> CFO[Finance / CFO Department]
        MILO --> CTO[Engineering / CTO Department]
        MILO --> CMO[Growth & Marketing Department]
        MILO --> COO[Operations & Research Department]
    end

    subgraph Operations [Autonomous Execution Engines]
        CTO --> LocalBridge[Antigravity CLI & Local Dev Bridge]
        COO --> BrowserComp[Computer Use & Browser Automation]
        CFO --> RevStream[Multi-Business Revenue Portfolios]
        CMO --> Comms[Omnichannel Messaging & Notifications]
    end

    subgraph Continuity [Context Continuity Engine]
        MILO <--> CCE[(Permanent Context & Memory Engine)]
        CCE --- M1[(Founder Memory)]
        CCE --- M2[(Company Vision)]
        CCE --- M3[(Decisions & State)]
        CCE --- M4[(Department Memory)]
    end
```

### Pillar 1: Personal AI Companion
- **Unified Persona**: One singular MILO intelligence maintaining continuous rapport with Daksh.
- **Multimodal Interaction**: Text, future local voice interaction, desktop notifications, and mobile messaging gateways.
- **Context Awareness**: Deep recall of Daksh's working style, preferences, current priorities, and life context.

### Pillar 2: AI CEO & Executive Operating System
- **Strategic Goal Decomposition**: Converts high-level commercial or technical goals into multi-phase roadmaps, department task boards, and actionable agent sprints.
- **Priority & Task Management**: Tracks deadlines, unblocks bottlenecks, schedules long-running background tasks, and reports daily progress digests.
- **Audit & Governance**: Enforces operational invariants, risk limits, and architectural standards across all reporting subagents.

### Pillar 3: Hierarchical AI Departments
- **Finance Department (CFO MILO)**: Cost tracking, free-tier quota optimization, ROI analysis, financial projections, and strict $0 spend enforcement.
- **Engineering Department (CTO MILO)**: Architecture design, coding, test suite maintenance, refactoring, security audits, and continuous local integration.
- **Growth & Marketing (CMO MILO)**: Competitor intelligence, market research, content creation, social media engagement planning, and audience analysis.
- **Operations & Research (COO MILO)**: Background data gathering, web research, scheduled automations, computer-use task workflows, and system health monitoring.

### Pillar 4: Multi-Model Collaboration & Decision Council
- **Tiered Escalation**:
  - *Tier 1 (Default)*: High-speed, high-quota models (e.g. Gemini 3.8 Flash) for routine exploration, coding, and inspection.
  - *Tier 2 (Escalation)*: High-reasoning models (e.g. Claude 3.7 Sonnet Thinking) for complex architectural design, multi-file debugging, and difficult logic.
  - *Tier 3 (Critical Only)*: Frontier models (e.g. Claude 3.7 Opus Thinking) strictly reserved for high-stakes trade-offs and critical security reviews.
  - *Independent / Fallback*: Unbiased challenge models (e.g. GPT-OSS 120B) for independent review.
- **Deliberative Council Protocol**: For pivotal architectural or business crossroads, at least two independent models review, challenge, and debate proposals before founder sign-off.

### Pillar 5: Autonomous Online Business Operator
- **Opportunity Discovery**: Automated scouting of profitable niches, open-source trends, SaaS gaps, and digital product opportunities.
- **Product Deployment**: Autonomous development of lightweight micro-SaaS, tools, APIs, and content portals.
- **Automated Workflow Execution**: Browser navigation, form submission, report generation, and computer-use tasks under supervised safety boundaries.
- **Multi-Business Portfolio**: Managing distinct digital brands with isolated memory, customer contexts, and financial accounting.

### Pillar 6: Context Continuity Engine (CCE)
- **Zero Memory Loss**: Preserves complete state, strategic decisions, task histories, and founder directives across application crashes, process restarts, and IDE turn resets.
- **Cross-Session Reconstruction**: Rebuilds complete working context instantly upon startup without re-reading bloated transcripts.

---

## 4. Milestone Development History & Audit Log

| Milestone | Title | Focus & Core Objective | Verified Outcome | Status |
| :--- | :--- | :--- | :--- | :--- |
| **M 1.0** | Core Coordinator POC | Lean Python coordinator + `agy.exe` adapter + atomic TaskStore. | 33 automated tests passed; task execution verified. | **COMPLETED** |
| **M 1.5** | Security & Reliability Audit | Adversarial security audit of Milestone 1.0 code. | Identified 9 vulnerabilities (SEC-01 to SEC-09). | **COMPLETED** |
| **M 1.6** | Security Remediation | Fixed path traversal, state machine, secrets, and git regexes. | All 9 findings fixed; 34 regression tests passed. | **COMPLETED** |
| **M 1.7** | Independent Security Verification | Empirical verification with live tests, process trees, and heap tracing. | Proved `agy.exe` lacks OS sandbox; approved for controlled testing. | **COMPLETED** |
| **M 1.8** | Project Context Continuity | Master Project Bible, CCE Design, Roadmap, and AGENTS.md mandate. | Established cognitive continuity and context mandate. | **COMPLETED** |
| **M 1.8.1** | Infrastructure Portability & Universal Registry | Cross-environment portability, multi-storage abstraction, universal AI provider registry. | Decoupled vendor/machine dependencies; updated Bible and Roadmap. | **COMPLETED** |
| **M 1.9** | Context Continuity & Bounded Stream Engine | Implemented `core/context/`, `DecisionLogger`, `ConflictDetector`, bounded streaming (AUDIT-02), path heuristics (AUDIT-03), and Self-Development Architecture. | 40 automated tests passed (including live CLI and cold restart reconstruction). | **COMPLETED** |
| **M 2.0** | Controlled Self-Development Engine | Codebase introspection, isolated workspace branching, test-first synthesis, OS isolation audit, and founder approval gate. | Implemented `core/self_dev/`; empirically audited Windows Sandbox absence; enforced `SUPERVISED_RESTRICTED` mode; blocked red lines; 46 automated tests passed. | **COMPLETED** |
| **M 2.1** | Real Self-Improvement Demonstration | Hardened TaskStore querying, state filtering, pagination bounds, reverse ordering, O(1) existence checks, and state metrics. Staged in dev workspace, audited by founder, benchmarked on 100/1k/10k datasets, merged under sovereign approval. | Verified in isolated workspace; 52 automated tests passed; 56.4% RAM reduction on filtered queries; merged cleanly with zero regressions. | **COMPLETED** |
| **M 2.5** | Multi-Model AI Council Runtime | Operationalize tiered routing (Gemini Flash, Claude Sonnet, Claude Opus), dual-review, and debate engine. | Next immediate milestone. | **PENDING** |

---

## 5. Exclusions & Strict Deferrals (What NOT to do yet)

1. **NO Night Shift Activation**: Background autonomous daemon execution remains deferred until true bounded streaming (AUDIT-02) and environment variable path scanning (AUDIT-03) are implemented.
2. **NO Unapproved Messaging Gateways**: Telegram, Discord, and WhatsApp bot gateways remain on hold until the core coordinator and context engine are hardened.
3. **NO Paid API Credit Consumption**: All tasks must leverage local free CLI quotas or local open-source tools.
4. **NO Heavy Local LLM Weight Downloads**: No multi-gigabyte GGUF/Ollama model downloads to `C:\` or memory-saturating local GPU runs.
5. **NO Direct CLI Invocation**: All untrusted tasks must pass through `MiloCoordinator.execute_task()` to guarantee safety screening.

---

## 6. Document Governance

This Master Project Bible is the supreme source of truth for the MILO project. Any subagent, council deliberation, or autonomous worker must consult this document before initiating architectural, operational, or developmental tasks.


---

## 7. Founder Usability & Personal Companion Experience Mandate (Permanent Roadmap Requirement)

Recorded per CTO Priority Override (2026-12-08): MILO must prioritize the founder's day-to-day experience as a **personal AI companion**, not a raw engineering dashboard:

1. **Natural Multilingual Conversation**: Support natural English, Hindi, and Hinglish conversation (e.g., `"hello kase ho"`, `"yaad dilana ..."`), contextual follow-ups, warm companion tone, and intelligent intent recognition without rigid CLI prefixes.
2. **Seamless Quota-Safe AI Integration**: Route conversational reasoning through existing eligible free providers (`CapabilityRouter`, `GroqFreeAdapter`, `ReviewQuotaState`) respecting privacy, authorization, quota, and `$0.00` marginal-spend controls.
3. **Chat-First Minimalist Interface**: Land directly in a clean, readable, responsive **Companion Chat** view with simple access to **Overview, Tasks, Approvals, Memory, Activity**, and move technical diagnostics, supervisor controls, and raw logs into **Advanced Settings**.
4. **One-Click Local Launch & Frictionless Auth**: Provide one-click local launch (`scripts/Launch_MILO.cmd` / `launch_milo_control_room.py`) with automatic `/?bootstrap={token}` `HttpOnly SameSite=Strict` cookie exchange — no routine manual token copying.
5. **Human-Friendly Status & Zero Misleading Copy**: Use clear companion language in primary views while preserving exact backend audit/telemetry semantics in Advanced Settings.
