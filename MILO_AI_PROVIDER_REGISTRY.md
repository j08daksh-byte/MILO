# MILO Universal AI Provider Registry & Capability Integration

**Document Version**: 1.0.0 (Milestone 1.8.1)  
**Status**: Architectural Specification & Capability Audit  
**Author**: MILO Systems Architecture  
**Target Scope**: Model Agnosticism, Provider Registry, Authentication & Fallback Matrices  

---

## 1. Executive Summary & Reality Check

To build an autonomous executive operating system, MILO must be capable of orchestrating diverse frontier, open-source, and multimodal models across multiple vendors. Vendor lock-in to a single provider (whether Google, OpenAI, or Anthropic) introduces existential vulnerabilities: rate limits, API outages, sudden price hikes, context truncation, or platform censorship.

### Critical Industry Truths & Boundary Assertions
> [!CAUTION]
> **Subscription vs API Access Distinction**:
> - A consumer web subscription (e.g. **ChatGPT Plus / Pro**, **Claude Pro**, or **Google Gemini Advanced**) provides access **exclusively to consumer web/mobile chat interfaces**. It does **NOT** grant programmatic API keys, endpoints, or SDK access.
> - Programmatic API access (OpenAI Platform API, Anthropic Console API, Google Cloud Vertex / AI Studio API) is a completely separate commercial entity billed per token.
> - **ChatGPT–Antigravity Interactive Session Reality**: There is **no verified direct API or WebSocket channel** connecting the interactive ChatGPT browser interface to Antigravity CLI without manual clipboard copy-pasting or custom local bridge watchers. We do NOT claim direct native bridge connectivity exists today.

---

## 2. Universal Provider Abstraction Architecture

```mermaid
flowchart TD
    subgraph MILOCoordinator [MILO Coordinator & Decision Council]
        Router[Capability-Based Model Router]
        FallbackEngine[Circuit Breaker & Fallback Engine]
        UsageTracker[Quota & Cost Governor]
    end

    subgraph ProviderRegistry [Universal AI Provider Registry]
        IModelAdapter[Model Provider Adapter Interface]
    end

    subgraph ConcreteProviders [Concrete Provider Drivers]
        P_Agy[Antigravity CLI Subprocess Adapter]
        P_Gemini[Google Gemini API Driver]
        P_OpenAI[OpenAI Platform API Driver]
        P_Anthropic[Anthropic Claude API Driver]
        P_OpenRouter[OpenRouter Unified Gateway Driver]
        P_Local[Local Ollama / llama.cpp Driver]
        P_Multimodal[Multimodal Image/Audio/Video Driver]
        P_Browser[Browser & Computer-Use Driver]
    end

    MILOCoordinator --> ProviderRegistry
    ProviderRegistry --> IModelAdapter
    IModelAdapter --> P_Agy
    IModelAdapter --> P_Gemini
    IModelAdapter --> P_OpenAI
    IModelAdapter --> P_Anthropic
    IModelAdapter --> P_OpenRouter
    IModelAdapter --> P_Local
    IModelAdapter --> P_Multimodal
    IModelAdapter --> P_Browser
```

### 2.1 Provider Interface Protocol (`core/providers/base.py`)
```python
from typing import Protocol, Dict, Any, List, Optional, Generator
from dataclasses import dataclass

@dataclass
class CompletionRequest:
    prompt: str
    system_instruction: Optional[str] = None
    temperature: float = 0.2
    max_tokens: Optional[int] = None
    tools: Optional[List[Dict[str, Any]]] = None
    stop_sequences: Optional[List[str]] = None

@dataclass
class CompletionResponse:
    text: str
    finish_reason: str
    usage: Dict[str, int]
    cost_usd: float
    model_name: str
    provider_name: str
    raw_response: Any

class AIProviderAdapter(Protocol):
    """Universal interface for all model providers."""
    provider_id: str
    
    def generate(self, req: CompletionRequest) -> CompletionResponse: ...
    def stream_generate(self, req: CompletionRequest) -> Generator[str, None, None]: ...
    def check_health(self) -> bool: ...
    def get_remaining_quota(self) -> Dict[str, Any]: ...
```

---

## 3. Comprehensive Provider Audit & Registry

### 3.1 Antigravity CLI / IDE Driver (`agy.exe`)
- **Status**: **VERIFIED (Active Milestone 1.0 Baseline)**
- **Authentication**: Authenticated via local Google account session in Antigravity IDE/CLI (`~/.gemini/antigravity-cli/`).
- **Access Type**: Local desktop application quota allowance ($0 marginal cost within session limits).
- **Available Capabilities**:
  - Code generation, reasoning, repository inspection, file reading, file editing, shell command execution, web browsing.
- **Cost & Limits**: Included with current developer environment. Subject to rolling 5-hour quota and weekly rate limit ceilings.
- **Context & Transfers**: Context handled automatically by agent session; output format: structured JSON (`--output-format json`).
- **Tool Permissions**: Terminal execution, file read/write, web fetching.
- **Failure & Fallback Strategy**: On CLI crash, timeout, or rate-limit exhaustion $\rightarrow$ Fall back to Gemini API via AI Studio, OpenRouter, or local queue.

### 3.2 Google Gemini API (Direct Cloud Integration)
- **Status**: **PROPOSED (Not Activated; $0 Spend Invariant)**
- **Authentication**: API Key (`GEMINI_API_KEY`) via Google AI Studio or Google Cloud Service Account ADC.
- **Access Type**: Separate API billing (Free-tier available in AI Studio up to RPM/TPM limits; pay-as-you-go beyond).
- **Available Capabilities**:
  - Gemini 2.5/3.8 Flash, Gemini Pro, 1M–2M token context windows, native multimodal ingestion (audio, video, PDF, images), function calling / structured tool use.
- **Cost**: AI Studio free tier: $0.00 (within rate limits). Paid tier: ~$0.075 / 1M input tokens (Flash), ~$1.25 / 1M input tokens (Pro).
- **Context Limits**: Up to 1,000,000 – 2,000,000 tokens per request.
- **Tool Permissions**: Function calling declarations executed client-side by MILO coordinator.
- **Failure Strategy**: Primary fallback for routine Tier 1 tasks when local Antigravity quota is depleted.

### 3.3 OpenAI Models (OpenAI Platform API)
- **Status**: **PROPOSED (Not Activated; Requires Founder Approval)**
- **Authentication**: API Key (`OPENAI_API_KEY`) via HTTP Bearer token.
- **Access Type**: Programmatic Platform API (Prepaid credit balance required; **ChatGPT Plus subscription does NOT apply**).
- **Available Capabilities**:
  - GPT-4o, GPT-4o-mini, o1-preview, o3-mini reasoning models.
  - Native JSON Schema enforcement (`response_format: json_schema`), function calling, vision.
- **Cost**: GPT-4o-mini (~$0.15 / 1M input tokens); GPT-4o (~$2.50 / 1M input); o3-mini (~$1.10 / 1M input).
- **Context Limits**: 128,000 tokens standard.
- **Tool Permissions**: Function calling schemas; no direct shell execution (must be dispatched through MILO coordinator).
- **Failure Strategy**: Utilized for independent peer review in the AI Council or fallback when Google services face outages.

### 3.4 Anthropic Claude (Anthropic Console API)
- **Status**: **PROPOSED (Not Activated; Requires Founder Approval)**
- **Authentication**: API Key (`ANTHROPIC_API_KEY`) via `x-api-key` header.
- **Access Type**: Programmatic Console API (Separate credit balance; **Claude Pro web subscription does NOT apply**).
- **Available Capabilities**:
  - Claude 3.5 Sonnet, Claude 3.7 Sonnet Thinking, Claude 3 Opus.
  - Deep architectural reasoning, multi-file code review, computer use tool capabilities.
- **Cost**: Sonnet (~$3.00 / 1M input tokens, $15.00 / 1M output); Opus (~$15.00 / 1M input, $75.00 / 1M output).
- **Context Limits**: 200,000 tokens.
- **Tool Permissions**: Custom tool declarations and native Anthropic Computer Use API (cursor movement, keyboard input, screenshot capture).
- **Failure Strategy**: Tier 2/Tier 3 escalation for high-complexity architecture reviews when Gemini reasoning proves insufficient.

### 3.5 OpenRouter (Multi-Provider Unified Gateway)
- **Status**: **PROPOSED (Not Activated)**
- **Authentication**: Single API Key (`OPENROUTER_API_KEY`).
- **Access Type**: Aggregator API with pay-per-token balance.
- **Available Capabilities**: Access to DeepSeek R1, Llama 3.3 70B, Mistral Large, Qwen 2.5, alongside OpenAI and Anthropic models via a single unified OpenAI-compatible SDK endpoint.
- **Cost**: Provider pass-through pricing + small margin.
- **Failure Strategy**: Excellent candidate for independent AI Council fallback because a single account provides access to non-US or open-source frontier models (e.g. DeepSeek, Qwen).

### 3.6 Local Models (Ollama / llama.cpp / vLLM)
- **Status**: **PROPOSED (Hardware Constrained)**
- **Authentication**: None (Local HTTP endpoint: `http://localhost:11434`).
- **Access Type**: 100% Free, local compute.
- **Available Capabilities**: Llama 3.2 3B, Qwen 2.5 Coder 7B, Mistral 7B, embedding models (nomic-embed-text).
- **Hardware Reality Check on Host**:
  - Host RAM: 16 GB Physical.
  - GPU: Integrated Intel UHD (Shared 2GB VRAM; no dedicated CUDA).
  - Heavy 70B+ models **cannot run locally**.
  - Small quantized 3B–7B models run on CPU with moderate latency (8–15 tokens/sec).
- **Cost**: $0.00.
- **Failure Strategy**: Ultimate offline fallback for basic data parsing, regex generation, and embedding generation if external internet is completely severed.

---

## 4. Specialized Multimodal & Agent Capability Integrations

### 4.1 Image Generation Models
| Model / Service | Access Mode | Cost / Limit | Primary Use Case in MILO |
| :--- | :--- | :--- | :--- |
| **Imagen 3 (Google)** | Vertex API / Antigravity skill | Pay-per-image (~$0.03) or free quota | Marketing banners, digital product assets, UI mocks |
| **Flux.1 Schnell (Black Forest)** | OpenRouter / Replicate / Local | ~$0.003/img or free CPU | Rapid graphic generation for micro-SaaS sites |
| **DALL-E 3 (OpenAI)** | OpenAI API | $0.04 - $0.08 / image | Highly structured prompt following with text rendering |

### 4.2 Audio & Voice Models (STT & TTS)
| Capability | Engine | Access & Auth | Cost / Performance |
| :--- | :--- | :--- | :--- |
| **Speech-to-Text (STT)** | OpenAI Whisper (Local or API) | Local `whisper.cpp` / OpenAI API | Local CPU: Free ($0). API: $0.006 / minute. |
| **Text-to-Speech (TTS)** | Edge-TTS (Microsoft Edge backend) | Open-source Python package (Free) | $0.00; zero API keys required; high-quality neural voices. |
| **Expressive Voice (TTS)** | ElevenLabs | API Key (`ELEVENLABS_API_KEY`) | Paid tiers; strictly deferred until revenue justifies. |

### 4.3 Browser & Computer-Use Automation Agents
| System | Mechanism | Sandboxing & Permissions | Status |
| :--- | :--- | :--- | :--- |
| **Playwright (Headless Browser)** | Python Playwright library driving local Chrome/Chromium | Scoped to browser context; no OS file access | **PROPOSED** |
| **Chrome DevTools Protocol** | Direct CDP connection to local browser | Scoped to specific tabs; inspect DOM, extract text | **PROPOSED** |
| **Anthropic Computer Use** | Claude vision model emitting mouse/key coordinates | Requires strict OS sandbox; high risk of misclick | **PROPOSED (Deferred)** |
| **Browserbase / Cloud Browser** | Remote cloud browser session via API | Fully isolated cloud sandbox; $0.05/min | **PROPOSED (Deferred)** |

---

## 5. Circuit Breaker & Provider Fallback Matrix

```mermaid
sequenceDiagram
    participant Coord as MiloCoordinator
    participant Router as Capability Router
    participant T1 as Tier 1: Antigravity CLI / Gemini Flash
    participant T2 as Tier 2: OpenRouter / Claude Sonnet
    participant T3 as Tier 3: Local Fallback (Ollama / CPU)

    Coord->>Router: Dispatch Task(prompt, category="CODING")
    Router->>T1: Attempt Generation (Timeout: 60s)
    alt T1 Success
        T1-->>Coord: Return Structured Result (Cost: $0.00)
    else T1 Rate Limited / Crashes (Circuit Tripped)
        Router->>Router: Log Circuit Trip, Increment Retry Counter
        Router->>T2: Failover to Secondary Provider (Claude Sonnet via API)
        alt T2 Success
            T2-->>Coord: Return Verified Result (Log Cost)
        else T2 Unavailable / Budget Limit Reached
            Router->>T3: Failover to Local CPU Model (Offline Mode)
            T3-->>Coord: Return Degraded Result / Alert Founder
        end
    end
```

### Fallback Invariants
1. **Budget Circuit Breaker**: If any paid API call would cause monthly spend to exceed the founder-approved limit (currently **$0.00**), the coordinator hard-aborts the call and alerts Daksh.
2. **Graceful Degradation**: If frontier models are unreachable, MILO pauses autonomous business execution, safeguards state to disk, and enters standby mode rather than executing hallucinated tasks.

