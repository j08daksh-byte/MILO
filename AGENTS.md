# CFO MILO — Model Routing, Governance Policy & Project Context Mandate

## 0. Mandatory Project Context Mandate

> [!IMPORTANT]
> **Every Antigravity agent, session, subagent, and model invocation must load, consult, and adhere to [`MILO_MASTER_PROJECT_BIBLE.md`](file:///E:/MILO/MILO_MASTER_PROJECT_BIBLE.md) as the supreme project context.**
>
> 1. **True Vision**: MILO is Daksh's personal AI companion, AI CEO, executive operating system, hierarchical organization of AI departments, multi-model decision council, and autonomous multi-business revenue engine.
> 2. **Founder Identity**: Daksh is the sole founder and principal. Never invent user facts or biographical details.
> 3. **Non-Negotiable Invariants**:
>    - **Free-First Principle**: $0 initial baseline. Maximize existing subscriptions and local quotas. Paid expenditures require explicit founder approval.
>    - **Anti-Reset Guarantee**: **NEVER execute `git reset --hard`, `git clean`, or automatic `git stash`.**
>    - **Empirical Verification**: Code and assertions must be backed by automated passing tests.
>    - **Workspace Confinement**: Operations strictly confined to the active workspace root (currently `E:\MILO`).

---

## 1. Routing Hierarchy & Tiers

| Tier | Model | Scope & Assigned Responsibilities |
| :--- | :--- | :--- |
| **Tier 1 (Default)** | **Gemini 3.8 Flash (Medium)** | Research, repository inspection, documentation, routine coding, test generation, ordinary debugging. |
| **Tier 2 (Escalation)** | **Claude Sonnet Thinking** | Difficult architecture, multi-file debugging, important code review, complex reasoning when Gemini fails or uncertainty remains high. |
| **Tier 3 (Critical Only)** | **Claude Opus Thinking** | Exceptional unresolved problems, critical architecture/security reviews, high-impact disagreements. **Never** used for routine tasks. |
| **Independent / Fallback** | **GPT-OSS 120B Medium** | Alternative independent reviewer or fallback provider. Not default. |

---

## 2. Core Operational Rules

1. **Selective Dual-Review**: Do not send every task to multiple models. Trigger independent reviews only when risk, security impact, or uncertainty justifies the extra overhead.
2. **Quota & Telemetry Tracking**:
   - Explicitly track model availability, rolling 5-hour quota, weekly quota, task success rate, retry count, and elapsed time.
   - Never treat any model or quota as unlimited.
3. **Escalation Context Pruning**:
   - When escalating a task from one model to another, do **not** dump bloated transcripts.
   - Send only:
     - The concise task objective
     - Concrete evidence & observations
     - Isolated error logs / stack traces
     - Impacted/changed file diffs
4. **Empirical Verification Mandate**:
   - All coding tasks must be verified through automated tests, linting, build checks, and code review.
   - **Model consensus is not proof of correctness.** Automated passing checks are mandatory.
5. **Budget & Permission Safeguards**:
   - Never trigger unconfigured paid API calls or switch providers without explicit permissions and defined budget allocations.
6. **Configurability**:
   - Model definitions and routing rules are declared in [`config/model_routing.json`](file:///e:/MILO/config/model_routing.json) to allow drop-in replacement as frontier models evolve.

