# MILO — Master Strategic Roadmap

**Document Version**: 2.0.0 (Milestone 1.8)  
**Workspace**: `E:\MILO`  
**Founder & Executive Lead**: Daksh  
**Current Phase**: Phase 1 (Foundation, Security & Context Continuity)  

---

## 1. Executive Vision & Strategic North Star

MILO is an evolving autonomous intelligence built to serve as:
1. **Daksh's Personal AI Companion**: Lifelong context continuity, personal assistance, empathetic reasoning, and strategic alignment.
2. **AI CEO & Executive Operating System**: Autonomous task decomposition, department management, resource allocation, and project governance.
3. **Hierarchical AI Organization**: Integrated departments (Finance/CFO, Engineering/CTO, Growth/CMO, Operations/COO) coordinating autonomously.
4. **Multi-Model Council**: Multi-tier routing, peer review, and adversarial debate between frontier models (Gemini Flash, Claude Sonnet, Claude Opus, GPT-OSS).
5. **Autonomous Business Operator**: End-to-end ideation, software engineering, deployment, and management of profitable digital businesses.
6. **Multi-Business Revenue Engine**: Simultaneously managing multiple online businesses and revenue channels with strict financial isolation.

---

## 2. Current Progress & Completed Milestones

```text
[COMPLETED] M 1.0: Core Execution Proof of Concept (Python Coordinator + agy.exe Adapter + TaskStore)
[COMPLETED] M 1.5: Independent Security & Reliability Audit (9 Vulnerabilities Identified)
[COMPLETED] M 1.6: Security Remediation (All 9 Vulnerabilities Fixed; 34 Automated Tests Passed)
[COMPLETED] M 1.7: Independent Security Verification (Live Empirical Proof; Controlled Testing Approved)
[COMPLETED] M 1.8: Project Context Continuity (Master Bible + Context Engine Design + Master Roadmap)
[COMPLETED] M 1.8.1: Infrastructure Portability & Universal AI Capabilities (Vendor/Storage/Host Agnosticism)
[COMPLETED] M 1.9: Context Continuity & Bounded Stream Engine (AUDIT-02 & AUDIT-03 Closed, Self-Dev Architecture)
[COMPLETED] M 2.0: Controlled Self-Development Engine (OS Isolation Audit, Workspace Branching, Red-Line Gates)
[COMPLETED] M 2.1: First Real Self-Improvement Demonstration (Hardened TaskStore Querying & Metrics, 52 Tests)
[PENDING]   M 2.5: Multi-Model AI Council Runtime & Tiered Routing
[PLANNED]   Phase 3: Desktop Bridge & Omnichannel Interface
[PLANNED]   Phase 4: Autonomous Online Business Operator
[PLANNED]   Phase 5: Full Autonomy & Controlled Night Shift
```

### Detailed Milestone Scorecard

| Milestone | Deliverables | Verification Outcome | Status |
| :--- | :--- | :--- | :--- |
| **M 1.0: Core Coordinator POC** | `core/coordinator.py`, `core/antigravity.py`, `core/task_store.py`, memory files | 33 automated tests passed; task execution verified. | **COMPLETED** |
| **M 1.5: Security & Reliability Audit** | Adversarial tests, bypass demos, process & credential leak reports | Discovered SEC-01 through SEC-09. | **COMPLETED** |
| **M 1.6: Security Remediation** | Regex hardening, credential scrubbing, process tree kill, state machine invariants | 34 automated regression tests passed. | **COMPLETED** |
| **M 1.7: Security Verification** | Live CLI tests, memory tracing, Win32 process audit, sandbox gap identification | Controlled testing approved; limitations cataloged. | **COMPLETED** |
| **M 1.8: Context Continuity** | `MILO_MASTER_PROJECT_BIBLE.md`, `MILO_CONTEXT_ENGINE_DESIGN.md`, `MILO_ROADMAP.md` | Formal context continuity framework established. | **COMPLETED** |
| **M 1.8.1: Portability & Universal Registry** | `MILO_INFRASTRUCTURE_PORTABILITY.md`, `MILO_STORAGE_AND_DATABASE_ARCHITECTURE.md`, `MILO_AI_PROVIDER_REGISTRY.md`, `MILO_CAPABILITY_MATRIX.md` | Pluggable storage & universal capability architecture established. | **COMPLETED** |
| **M 1.9: Context Engine & Streaming** | `core/context/`, `DecisionLogger`, `ConflictDetector`, bounded reader, path scanner, `MILO_SELF_DEVELOPMENT_ENGINE.md` | 40 automated tests passed; AUDIT-02 and AUDIT-03 remediated; cold restart verified. | **COMPLETED** |
| **M 2.0: Controlled Self-Development** | `core/self_dev/`, isolated workspace branching, test-first synthesis, OS isolation audit, founder gate | Implemented `core/self_dev/`; verified Windows Sandbox absent; enforced supervised mode; 46 tests passed. | **COMPLETED** |
| **M 2.1: Real Self-Improvement** | Hardened `core/task_store.py` querying, filtering, pagination bounds, O(1) `task_exists()`, metrics | Verified in isolated workspace; audited by founder; 52 automated tests passed; merged safely. | **COMPLETED** |
| **M 2.5: AI Council Runtime** | Multi-model routing engine, dual-review debate protocol, provider drivers | Tiered escalation operationalized. | **PENDING** |

---

## 3. Unfinished Capabilities & Gap Analysis

Before MILO can safely operate unattended or manage commercial business operations, the following concrete architectural gaps must be closed:

1. **AUDIT-01: Lack of Native CLI Sandbox**:
   - *Current Reality*: `agy.exe` ignores `"allowNonWorkspaceAccess": false` and command denylists during print mode when `toolPermission: "always-proceed"` is set.
   - *Required Action*: Ensure all invocations pass through `MiloCoordinator.validate_safety()` or implement per-session `--settings` overrides.
2. **AUDIT-02: Unbounded Output Memory Buffering (CLOSED)**:
   - *Status*: **REMEDIATED in Milestone 1.9**. Replaced `proc.communicate()` with `_read_bounded_stream()` chunked threaded stream reader enforcing a hard 10 MB ceiling during ingestion.
3. **AUDIT-03: Prompt Path Scanning Blind Spots (CLOSED)**:
   - *Status*: **REMEDIATED in Milestone 1.9**. Added regex inspection for drive-relative paths (`\Windows\...`, `/etc/...`) and sensitive environment variables (`%APPDATA%`, `$env:USERPROFILE`).
4. **Context Continuity Engine (CLOSED)**:
   - *Status*: **IMPLEMENTED in Milestone 1.9**. `core/context/` operational with `ContextStore`, `DecisionLogger`, `ConflictDetector`, and $<100$ms session restart reconstruction.
5. **Multi-Model Council Implementation**:
   - *Current Reality*: Routing policy defined in [`AGENTS.md`](file:///E:/MILO/AGENTS.md); council debate protocols designed in [`MULTI_MODEL_COUNCIL_DESIGN.md`](file:///E:/MILO/MULTI_MODEL_COUNCIL_DESIGN.md); runtime coordinator implementation pending.
6. **Desktop & Local Bridge**:
   - *Current Reality*: Clipboard and persistent bridge designs documented in [`BRIDGE_IMPLEMENTATION_PLAN.md`](file:///E:/MILO/BRIDGE_IMPLEMENTATION_PLAN.md); execution daemon pending.

---

## 4. Multi-Phase Master Implementation Plan

```mermaid
gantt
    title MILO Master Strategic Roadmap
    dateFormat  YYYY-MM
    section Phase 1: Core & Context
    Milestone 1.0 - 1.7 (Engine & Security)       :done,    m1, 2026-10, 2026-11
    Milestone 1.8 (Context Architecture)         :done,    m2, 2026-11, 2026-11
    Milestone 1.9 (CCE Implementation)           :active,  m3, 2026-11, 2026-12
    section Phase 2: AI Council & Depts
    Milestone 2.0 (Council Runtime & Debate)     :         m4, 2026-12, 2027-01
    Milestone 2.1 (Hierarchical Department Hubs) :         m5, 2027-01, 2027-02
    section Phase 3: Bridge & Interfaces
    Milestone 3.0 (Local Windows Dev Bridge)     :         m6, 2027-02, 2027-03
    Milestone 3.1 (Desktop & Voice UI)           :         m7, 2027-03, 2027-04
    section Phase 4: Autonomous Business
    Milestone 4.0 (Market & Product Discovery)   :         m8, 2027-04, 2027-05
    Milestone 4.1 (Multi-Business Portfolio Hub) :         m9, 2027-05, 2027-06
    section Phase 5: Full Autonomy
    Milestone 5.0 (Bounded Night Shift Daemon)   :         m10, 2027-06, 2027-07
```

### Phase 1: Core Foundation, Security & Context Continuity (Current Phase)
- **Goal**: Rock-solid, highly reliable single-node coordinator with unbreakable memory continuity and absolute safety invariants.
- **Key Milestones**:
  - `M 1.8` (Active): Master Project Bible, Context Continuity Engine Design, Strategic Roadmap.
  - `M 1.9` (Next): Context Continuity Engine Implementation (`core/context/`), structured Decision Records (ADRs), and automated session reconstruction.
  - `M 1.10`: Streaming Output Buffer remediation (AUDIT-02) and path scanning expansion (AUDIT-03).

### Phase 2: Multi-Model Decision Council & Department Orchestration
- **Goal**: Operationalize the tiered routing policy from `AGENTS.md` and establish specialized AI departments.
- **Key Milestones**:
  - `M 2.0`: Multi-Model Council Runtime: Task routing between Gemini Flash, Claude Sonnet, and Claude Opus with dual-review protocols.
  - `M 2.1`: Department Scoping: CFO Finance Hub (cost tracking & budget limits) and CTO Engineering Hub (automated lint, test, refactor pipelines).
  - `M 2.2`: Cross-Model Consensus & Debate Engine: Structured debate protocol for high-risk decisions.

### Phase 3: Local Bridge & Omnichannel Interface
- **Goal**: Seamless, low-friction interaction between Daksh and MILO across desktop, web, and mobile.
- **Key Milestones**:
  - `M 3.0`: Local Windows Development Bridge (Clipboard & file drop watchers with schema validation).
  - `M 3.1`: Desktop Notification & Status Dashboard (Lightweight local web/tray app).
  - `M 3.2`: Omnichannel Gateway (Secure Telegram/Signal mobile interface with strict authentication).

### Phase 4: Autonomous Online Business Operator
- **Goal**: Enable MILO to conduct commercial market research, build digital products, deploy micro-services, and operate businesses.
- **Key Milestones**:
  - `M 4.0`: Automated Market Opportunity Scanner & Web Research Specialist.
  - `M 4.1`: Product Assembly Engine (Rapid prototyping of micro-SaaS, utilities, and APIs).
  - `M 4.2`: Multi-Business Portfolio Manager: Isolated memory, revenue tracking, and operational sandboxes for distinct digital ventures.

### Phase 5: Full Autonomy & Controlled Night Shift
- **Goal**: Supervised background execution of long-running tasks, research cycles, and automated operations while Daksh is away.
- **Key Milestones**:
  - `M 5.0`: Night Shift Daemon with strict quota gates, automatic pause on uncertainty, and morning executive digest.
  - `M 5.1`: Self-Improving Code & Verification Harness (Autonomous test suite expansion and performance optimization under founder review).

---

## 5. Immediate Next Steps (Milestone 1.9 Preparation)

When approved by Daksh, the immediate next technical tasks are:
1. **Implement `core/context/` Foundation**:
   - Build `ContextStore` supporting atomic JSON operations.
   - Implement `DecisionLogger` with append-only ADR indexing.
   - Implement `ConflictDetector` enforcing project invariants.
2. **Implement Bounded Chunked Streaming in `core/antigravity.py`**:
   - Close AUDIT-02 vulnerability to guarantee $O(1)$ memory consumption on large stdout/stderr streams.
3. **Expand Path Heuristics in `core/coordinator.py`**:
   - Close AUDIT-03 by intercepting drive-relative slashes (`\Windows`) and environment variable expansions (`$env:`).
4. **Automated Context Unit Tests**:
   - Write comprehensive tests in `tests/test_context_engine.py` covering session restart reconstruction, conflict detection, and decision logging.

