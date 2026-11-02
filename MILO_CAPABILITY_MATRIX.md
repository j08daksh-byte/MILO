# MILO Capability Matrix & Orchestration Strategy

**Document Version**: 1.0.0 (Milestone 1.8.1)  
**Status**: Architectural Specification & Decision Framework  
**Author**: MILO Systems Architecture  
**Target Scope**: Capability-Based Model Routing, Cost vs Latency Optimization & Multi-Model Review  

---

## 1. Executive Summary & Orchestration Concept

MILO does not bind specific agent roles to static models. Instead, MILO implements **Capability-Based Orchestration**:
- Every inbound task is profiled by its required **functional capabilities** (e.g. multi-file reasoning, fast code syntax check, image generation, web scraping, financial reconciliation).
- Tasks are matched dynamically against an evaluated **Capability Matrix** balancing five runtime dimensions:
  1. **Quality & Reasoning Depth**
  2. **Cost & Token Burn Rate**
  3. **Latency & Execution Time**
  4. **Context Window Requirements**
  5. **Tool Permissions & Sandboxing Safety**

This decoupled design allows any model provider to be upgraded, swapped, or demoted with zero modification to core coordinator logic.

---

## 2. Master Capability Matrix

| Capability Dimension | Antigravity CLI (`agy.exe`) | Google Gemini 2.5/3.8 Flash | Claude 3.7 Sonnet (Thinking) | Claude 3 Opus | OpenAI GPT-4o / o3-mini | DeepSeek R1 (OpenRouter) | Local CPU Model (Qwen 7B) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Code Generation & Edit** | **High** (Verified) | **High** | **State of Art** | **High** | **State of Art** | **High** | **Moderate** |
| **Architectural Reasoning**| **High** (Verified) | **High** | **State of Art** | **State of Art**| **High** | **State of Art** | **Low / Basic** |
| **Repo / File Tree Audit** | **High** (Verified) | **State of Art** (2M ctx)| **High** | **High** | **High** | **Moderate** | **Low** (Context limit) |
| **Adversarial Security** | **Moderate** | **Moderate** | **High** | **State of Art**| **High** | **High** | **Low** |
| **Cost per 1M Input** | **$0.00** (Session) | **$0.075** (Free tier) | **$3.00** | **$15.00** | **$0.15 - $2.50** | **$0.55** | **$0.00** |
| **Latency / Turn Time** | 10–20s (Subprocess) | 1–3s (API) | 5–15s (Thinking) | 15–30s | 2–8s | 8–20s | 15–40s (CPU bound)|
| **Context Window Size** | ~128K tokens | 1M - 2M tokens | 200K tokens | 200K tokens | 128K - 200K tokens| 128K tokens | 8K - 32K tokens |
| **Tool Execution Safety**| Host user perms | Client-side sandbox | Native computer-use| Client-side | Client-side | Client-side | Full local isolation|
| **Current MILO Status** | **VERIFIED** | **PROPOSED** | **PROPOSED** | **PROPOSED** | **PROPOSED** | **PROPOSED** | **PROPOSED** |

---

## 3. Dynamic Routing Decision Trees

```mermaid
flowchart TD
    TaskIn[Inbound Task Request] --> Profiler[Task Capability Profiler]

    Profiler --> IsCritical{Is task high-risk, security-critical, or >$100 impact?}
    Profiler --> RequiresLargeContext{Does task require >128K tokens?}
    Profiler --> IsRoutine{Is task routine coding, research, or docs?}

    IsCritical -->|Yes| CouncilFlow[Route to Multi-Model Council Tier 2/3: Dual-Review]
    CouncilFlow --> M1[Primary: Claude Sonnet Thinking]
    CouncilFlow --> M2[Challenger: DeepSeek R1 or GPT-4o]
    M1 & M2 --> Reconciler[Council Synthesis & Founder Approval]

    RequiresLargeContext -->|Yes| GeminiContext[Route to Gemini Flash / Pro 2M Window]

    IsRoutine -->|Yes| CostCheck{Free Quota Available?}
    CostCheck -->|Yes: Default| AgyCLI[Execute via Antigravity CLI agy.exe]
    CostCheck -->|Quota Depleted| GeminiAPI[Fallback to Gemini API Free Tier]
    CostCheck -->|Offline / Emergency| LocalModel[Fallback to Local CPU Model]
```

### Routing Profiles by Task Type

#### Profile A: Routine Engineering & Repository Inspection (Default)
- **Primary Model**: Antigravity CLI (`agy.exe`) / Gemini Flash.
- **Criteria**: Zero dollar cost, fast local file access, verified subprocess adapter.
- **Trigger**: 80% of daily coding, unit testing, documentation, and routine debugging.

#### Profile B: Complex Architecture & Multi-File Refactoring (Escalation)
- **Primary Model**: Claude 3.7 Sonnet Thinking (via API when approved).
- **Secondary / Peer**: Gemini Flash or GPT-4o.
- **Criteria**: High reasoning depth, rigorous logic validation, deep structural insight.

#### Profile C: Critical Security, Financial Audits & Final Deployment Gates
- **Deliberative AI Council**: Dual independent models from completely different provider stacks (e.g. Claude Sonnet + DeepSeek R1 via OpenRouter).
- **Protocol**: Model A writes proposal; Model B attempts red-team penetration; both outputs submitted to Daksh for sovereign founder sign-off.

---

## 4. Multi-Model Independence Audit

A major goal of the AI Council is **genuine independence of thought**. Sending a prompt to three different wrappers of the same underlying model is fake redundancy.

```mermaid
flowchart LR
    subgraph FamilyGoogle [Google AI Family]
        GeminiFlash[Gemini 3.8 Flash]
        GeminiPro[Gemini Pro]
    end

    subgraph FamilyAnthropic [Anthropic Family]
        ClaudeSonnet[Claude 3.7 Sonnet]
        ClaudeOpus[Claude 3 Opus]
    end

    subgraph FamilyOpenAI [OpenAI Family]
        GPT4o[GPT-4o]
        o3mini[o3-mini]
    end

    subgraph FamilyOpenSource [Independent Frontier Weights]
        DeepSeek[DeepSeek R1 / V3]
        QwenCoder[Qwen 2.5 Coder]
    end

    FamilyGoogle -.->|Genuine Independence| FamilyAnthropic
    FamilyAnthropic -.->|Genuine Independence| FamilyOpenAI
    FamilyOpenAI -.->|Genuine Independence| FamilyOpenSource
```

### Rules for Genuine Multi-Model Council Review
1. **Diverse Provider Lineage**: The reviewing model must originate from an independent model family and training pipeline (e.g. pairing Google Gemini with Anthropic Claude or DeepSeek, not Gemini Flash with Gemini Pro).
2. **Asymmetric Prompts**: The challenger model receives an adversarial mandate ("Identify three ways this architecture will fail, leak memory, or get exploited"), not a request to agree.
3. **Selective Activation**: Dual review is triggered only for high-risk operations (security remediations, financial authorizations, architectural pivots) to prevent token waste.

---

## 5. Cost & Latency Optimization Matrix

| Operational Tier | Model Allocation | Estimated Cost per 1,000 Tasks | Target Latency | Optimization Tactic |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1 (Routine)** | Antigravity CLI / Gemini Flash Free | **$0.00** | 5 – 15 sec | Use local CLI session allowances |
| **Tier 2 (Escalation)** | Claude Sonnet / GPT-4o-mini | **$1.50 – $4.00** | 10 – 25 sec | Prune transcript history; send only diffs |
| **Tier 3 (Critical Council)** | Claude Opus / DeepSeek R1 | **$8.00 – $20.00** | 20 – 45 sec | Run only on founder-approved milestones |

---

## 6. Implementation Status & Limitations

- **VERIFIED**:
  - `MiloCoordinator` successfully routes tasks to `AntigravityAdapter` (`agy.exe`).
  - Model routing rules and tiers documented in `AGENTS.md` and `config/model_routing.json`.
- **PROPOSED (Not Implemented)**:
  - Dynamic `CapabilityRouter` runtime class with circuit breakers.
  - Live API client drivers for OpenAI, Anthropic, Gemini API, and OpenRouter.
  - Automated council debate aggregator.
- **REAL LIMITATIONS**:
  - True multi-model review requires live API accounts with paid credits for non-Google providers. Under the $0 initial spending baseline, independent review must be simulated or deferred until paid budgets are authorized by Daksh.

