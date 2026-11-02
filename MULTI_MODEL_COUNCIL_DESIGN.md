# MILO — Multi-Model Decision Council Architecture

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Status:** Architecture Revision 2 Design  
**Scope:** Architectural blueprint for a rigorous, cost-aware multi-model council for consequential decisions, architecture reviews, and high-impact verification.

---

## 1. Core Principles: Why "Majority Voting" is Rejected

In classical distributed consensus, majority voting ($N/2 + 1$) determines correctness. In LLMs, **majority voting is dangerous and rejected as proof of correctness** for three empirical reasons:
1. **Shared Pretraining Biases**: Frontier models trained on similar Internet corpora often share identical misconceptions, syntax hallucinations, and security blind spots. Multiple models agreeing can simply represent correlated error.
2. **Sycophancy & Cascade Failures**: When models see each other's outputs without strict anonymity and adversarial structuring, they rapidly cave to peer pressure and converge on plausible-sounding but erroneous conclusions.
3. **Empirical Verification Primacy**: Code and operational logic can be mechanically executed and proven. **A single passing unit test or compiler run outweighs a unanimous consensus of five models.**

Therefore, MILO’s Multi-Model Council operates on **adversarial dialectic, evidence-based rebuttals, explicit uncertainty logging, and empirical verification gates**, not raw voting.

---

## 2. Survey of Existing Multi-Agent Debate Frameworks

We audited open-source debate and consensus repositories to identify patterns worth adopting:

| Framework / Repository | Mechanism | Strengths | Weaknesses / Limitations |
| :--- | :--- | :--- | :--- |
| **LLM-Consensus / Council**<br>[`rahultapase/llm-consensus`](https://github.com/rahultapase/llm-consensus) | 3-Stage pipeline: Independent opinions $\rightarrow$ Anonymous peer review $\rightarrow$ Chairman synthesis | Enforces strict anonymity in peer review to eliminate model brand bias | Uses simple ranking rather than concrete counter-evidence verification |
| **Agent4Debate**<br>[`ZhangYiqun018/agent-for-debate`](https://github.com/ZhangYiqun018/agent-for-debate) | Formal debating roles: Searcher, Analyzer, Writer, Reviewer | Structured constructive and rebuttal phases | Academic focus on competitive debate rather than technical system design |
| **Multi-Agent Debate**<br>[`imohitparkash/multi-agent-debate`](https://github.com/imohitparkash/multi-agent-debate) | Multi-round iterative cross-critique | Simple, lightweight Python loop | Prone to token inflation and conversational drift if rounds are unconstrained |
| **Ensemble**<br>[`raiyanyahya/ensemble`](https://github.com/raiyanyahya/ensemble) | Filesystem-backed consensus with Markdown logging | Highly auditable; saves proposals, reviews, and rebuttals as inspectable files | Lacks native cost-aware routing and human approval gates |

---

## 3. MILO Multi-Model Council Architecture

MILO remains the **Central Coordinator and Chairman**. Other models participate as specialized council members, not autonomous rogue agents.

```mermaid
sequenceDiagram
    autonumber
    actor User as User / Consequential Trigger
    participant MILO as MILO Central Coordinator (Gemini 3.8 Flash)
    participant Proposer as Proposer Specialist (Tier 2: Claude Sonnet)
    participant Challenger as Adversarial Challenger (Tier 2/Fallback: GPT-OSS / Gemini Pro)
    participant Verifier as Empirical Verifier (Test/Lint/Compiler Sandbox)
    participant Human as User Approval Gate

    Note over MILO: Stage 0: Cost & Risk Filter
    MILO->>MILO: Check risk score & budget cap
    
    Note over MILO,Challenger: Stage 1: Independent Formulations
    par Independent Initial Analysis
        MILO->>Proposer: Dispatches pruned context (Objective + Evidence)
        MILO->>Challenger: Dispatches pruned context (Blind to Proposer)
    end
    Proposer-->>MILO: Proposal A (Architecture / Diff / Rationale)
    Challenger-->>MILO: Analysis B (Independent critique / Approach)

    Note over MILO,Challenger: Stage 2: Adversarial Cross-Examination
    MILO->>Challenger: Blind Proposal A: "Identify flaws, edge cases & security risks"
    Challenger-->>MILO: Rebuttal & Counter-Evidence
    MILO->>Proposer: Feedback from Challenger: "Defend or refine proposal"
    Proposer-->>MILO: Refined Proposal + Concessions

    Note over MILO,Verifier: Stage 3: Empirical Verification Gate
    MILO->>Verifier: Execute automated tests, linter & diff checks
    Verifier-->>MILO: Execution Result (Pass/Fail + Stack Trace)

    Note over MILO: Stage 4: Chairman Synthesis & Disagreement Mapping
    MILO->>MILO: Synthesize recommendation, log residual uncertainty & trade-offs

    alt Consequential Action (Ring 2)
        MILO->>Human: Present Council Dossier + Approval Card
        Human-->>MILO: Sign-off / Veto
    end
```

---

## 4. Council Roles and Structural Safeguards

### 4.1 Designated Council Roles
1. **The Chairman (MILO / Default Gemini 3.8 Flash)**:
   - Formulates the problem statement and prunes context.
   - Preserves strict anonymity between peer evaluations.
   - Enforces cost ceilings and round limits (maximum 2 debate rounds).
   - Synthesizes the final balanced recommendation.
2. **The Proposer (Tier 2: Claude Sonnet Thinking)**:
   - Formulates the primary solution, architecture, or code patch.
   - Provides concrete rationale and anticipated failure modes.
3. **The Adversarial Challenger (Tier 2 / Fallback: GPT-OSS 120B or Gemini Pro)**:
   - Specifically tasked to act as a "Red Team" / devil's advocate.
   - Prompted to find security flaws, performance regressions, race conditions, and unstated assumptions.
4. **The Critical Arbitrator (Tier 3: Claude Opus Thinking — Escalation Only)**:
   - **Never invoked for routine debates.**
   - Invoked *only* when the Proposer and Challenger reach an irreconcilable deadlock on an architectural, financial, or security-critical decision.

### 4.2 Structural Guardrails
- **Blind Initial Generation**: The Proposer and Challenger formulate their initial positions with zero knowledge of each other’s stance.
- **Anonymized Peer Review**: Critiques are stripped of model identifiers so models do not defer to brand names (e.g., GPT-4 deferring to Claude or vice versa).
- **Mandatory Disagreement & Uncertainty Logging**: The Chairman's final dossier must explicitly record:
  - **Points of Consensus**: Where all models agreed.
  - **Points of Irreconcilable Contention**: Explicitly stating *why* the models disagreed.
  - **Residual Uncertainty Score**: Rated 1 (Certain) to 5 (High Ambiguity).
- **The Empirical Veto**: If a proposed solution fails automated unit tests, lint checks, or compiler runs, it is **instantly rejected**, regardless of how eloquently the models defended it.

---

## 5. Cost-Aware Council Routing

Running a multi-model debate incurs multi-turn token costs across 2–3 models. To respect the ₹0–₹3,000 budget constraint, the Council is **never invoked automatically for routine tasks**.

### Trigger Criteria Matrix

| Decision Level | Example Tasks | Council Mode | Estimated Cost per Invocation |
| :--- | :--- | :--- | :--- |
| **Level 0: Routine** | Bug fix in single file, doc writing, research query | **No Council** (Tier 1 Gemini Flash only) | ₹0.00 (Free Tier) |
| **Level 1: Moderate Architecture** | Multi-file refactoring, database schema migration | **Lightweight Council** (Gemini Flash vs Claude Sonnet, 1 round) | ₹15 – ₹35 (~$0.20–$0.40) |
| **Level 2: Consequential / Financial** | Tool authorization, security policy changes, API spending | **Adversarial Council + Mandatory Human Approval** | ₹30 – ₹70 (~$0.40–$0.85) |
| **Level 3: Critical Deadlock** | Irresolvable architectural flaw, core security compromise | **Tier 3 Escalation** (Claude Opus arbitrates) | ₹100 – ₹200 (~$1.20–$2.40) |

---

## 6. Verification Status of Council Features

- [x] **Verified**: LiteLLM supports multi-model dispatch (Gemini, Claude, GPT-OSS) with cost tracking.
- [x] **Verified**: Model routing policy schema (`config/model_routing.json`) declares tier escalations and selective dual-review.
- [!] **Proposed**: Automated Chairman synthesis and disagreement scoring pipeline.
- [!] **Proposed**: Anonymized cross-examination prompt templates.
- [?] **Unavailable / Anti-Pattern**: Unsupervised majority voting without human approval for Ring 2 actions (explicitly forbidden by governance policy).

