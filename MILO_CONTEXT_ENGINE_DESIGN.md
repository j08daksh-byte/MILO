# MILO Context Continuity Engine (CCE) — Design Specification

**Document Version**: 1.0.0  
**Status**: Architecture Design (Not Implemented)  
**Author**: Antigravity Systems Architecture  
**Target Workspace**: `E:\MILO\core\context\`  

---

## 1. Executive Summary & Purpose

The **Context Continuity Engine (CCE)** is the cognitive backbone of MILO. 

In long-running agentic systems, conversational context inevitably fragments due to:
- Context window truncation and session compaction.
- Agent restarts, crashes, and OS reboots.
- Handoffs between diverse AI models in the decision council.
- The cognitive dissonance of managing multiple digital businesses simultaneously.

The CCE solves this by establishing a **structured, persistent, hierarchical memory and state graph** stored locally on `E:\MILO`. It ensures that MILO always knows who Daksh is, what the company vision is, which decisions have been made, what every department is doing, and exactly where tasks left off.

> [!NOTE]
> This document specifies the complete architecture, data models, and test criteria for the Context Continuity Engine. Per the project directives, **this design is not yet implemented**; implementation will proceed only upon explicit founder approval.

---

## 2. Architectural Blueprint

```mermaid
flowchart TD
    subgraph Inputs [Runtime Ingestion & Session Events]
        Prompt[Founder Prompt / Directives]
        TaskRes[Task Results & Diffs]
        CouncilDec[AI Council Deliberations]
    end

    subgraph CCE [Context Continuity Engine Core]
        Ingest[Context Ingestion & Validation Gateway]
        Conflict[Conflict Detection & Invariant Checker]
        Graph[(Hierarchical Context Store)]
        Pruner[Agent-Specific Context Synthesizer]
        Snapshots[Versioning & Snapshot Engine]
    end

    subgraph MemoryLayers [Hierarchical Memory Layers]
        Graph --- M_Founder[(1. Permanent Founder Memory)]
        Graph --- M_Vision[(2. Master Company Vision)]
        Graph --- M_Depts[(3. Department Memories)]
        Graph --- M_Biz[(4. Multi-Business Profiles)]
        Graph --- M_Decisions[(5. Decision Records - ADR/BDR)]
        Graph --- M_Tasks[(6. Task History & State)]
    end

    subgraph Output [Downstream Agent Invocations]
        Pruner --> A_CFO[CFO Scoped Context]
        Pruner --> A_CTO[CTO Scoped Context]
        Pruner --> A_Council[Council Scoped Context]
        Pruner --> A_Live[Session Restart Reconstruction]
    end

    Inputs --> Ingest
    Ingest --> Conflict
    Conflict --> Graph
    Graph --> Snapshots
    Graph --> Pruner
```

---

## 3. The 10 Core Subsystems

### 3.1 Permanent Founder Memory
- **Location**: `memory/founder/`
- **Purpose**: Stores immutable and verified knowledge regarding Daksh.
- **Rules**:
  - Contains only facts explicitly validated by Daksh (Identity, core values, working style, non-negotiables, verified hardware profile).
  - Strictly forbids unverified extrapolation or biographical hallucination.
  - Speculative or inferred preferences are tagged `status: "provisional"` and must not be treated as ground truth until confirmed.

### 3.2 Master Company Vision
- **Location**: `memory/vision/`
- **Purpose**: Defines the enduring objectives of MILO as an enterprise.
- **Components**:
  - High-level 5-year vision and monetization goals.
  - Active portfolio of online businesses and autonomous ventures.
  - Invariant rules (Free-first development, zero unapproved debt, anti-reset policy).

### 3.3 Department and Business Memory
- **Location**: `memory/departments/` and `memory/businesses/`
- **Partitioning**:
  - `departments/finance/`: CFO ledger, quota burn, compute budgets, revenue tracking.
  - `departments/engineering/`: CTO architecture blueprints, tech debt logs, test matrices.
  - `departments/marketing/`: CMO positioning, market opportunities, messaging frameworks.
  - `departments/operations/`: COO workflow runbooks, scheduled cron tasks, uptime logs.
  - `businesses/<biz_id>/`: Complete sandbox memory for each online enterprise operated by MILO (e.g. `biz_saas_01`, `biz_content_02`), preventing cross-business context contamination.

### 3.4 Project State Engine
- **Location**: `memory/state/project_state.json`
- **Purpose**: Maintains a single source of truth for the active engineering state.
- **Fields**:
  - Current Milestone and active phase.
  - Open blockers and known limitations.
  - Latest verified test run metrics (pass/fail count, execution duration).
  - Active Git branch, latest commit hash, and uncommitted modification manifest.

### 3.5 Decision History with Rationale (ADR / BDR)
- **Location**: `memory/decisions/`
- **Format**: Structured Architecture & Business Decision Records (`DEC-XXXX.json` / `.md`).
- **Required Schema**:
  - `decision_id`: Sequential identifier (e.g., `DEC-0012`).
  - `timestamp`: UTC ISO timestamp.
  - `title`: Short descriptive title.
  - `category`: `ARCHITECTURE`, `SECURITY`, `FINANCIAL`, `OPERATIONAL`.
  - `proposer`: Model or role proposing the action.
  - `context`: Problem statement and background constraints.
  - `alternatives_considered`: Array of discarded options with explicit reasons for rejection.
  - `decision`: Chosen strategy.
  - `rationale`: Core reasons why this decision triumphed.
  - `founder_approval`: `MANDATORY_APPROVED`, `DELEGATED_AUTO`, or `PENDING`.

### 3.6 Task History & Restart Recovery
- **Integration**: Extends [`core/task_store.py`](file:///E:/MILO/core/task_store.py).
- **Functionality**:
  - Tracks task execution metadata: model used, prompt hash, exit code, execution turn count, duration, token usage.
  - Recovery State Machine: Interrupted tasks in `RUNNING` state automatically transition to `FAILED` with explicit crash breadcrumbs upon system reboot.

### 3.7 Agent-Specific Context Construction (Context Pruning)
- **Purpose**: Prevents prompt bloat and eliminates context contamination.
- **Mechanism**:
  - An engineering subagent debugging a Python function receives:
    - Base Soul & relevant founder rules.
    - Engineering department standards.
    - Specific file diffs, error logs, and the focused prompt.
  - It does **not** receive marketing campaign drafts, unrelated financial ledgers, or entire conversational transcripts.

### 3.8 Context Conflict Detection
- **Purpose**: Proactively catches logical contradictions before execution.
- **Detection Vectors**:
  - *Policy Violations*: Proposal suggests spending money $\rightarrow$ Blocked by Free-First rule.
  - *Decision Contradictions*: Proposal suggests migrating to an unapproved framework $\rightarrow$ Blocked by active ADR.
  - *Data Clashes*: Contradictory facts asserted about system status or user preferences.
- **Action**: Raises `ContextConflictError` and triggers an escalation to the AI Council or Daksh.

### 3.9 Context Versioning & Snapshots
- **Location**: `memory/snapshots/`
- **Purpose**: Provides point-in-time recovery and auditable change tracking.
- **Implementation**:
  - Atomic JSON snapshots tagged with semantic version or milestone identifier.
  - Cryptographic content hashes (SHA-256) ensuring memory state cannot be tampered with undetected.

### 3.10 Session Restart Reconstruction
- **Latency Target**: $< 50$ ms.
- **Process**:
  - Upon fresh startup, `ContextEngine.reconstruct_session()` reads `project_state.json`, the latest snapshot, and unresolved task pointers.
  - Outputs a concise, complete executive context payload ready for immediate agent prompt injection.

---

## 4. Proposed Data Structures & Schemas

### 4.1 Decision Record Schema (`DEC-XXXX.json`)
```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "decision_id": "DEC-0004",
  "timestamp": "2026-11-03T00:30:00Z",
  "title": "Adoption of Lean Python Coordinator over Hermes Framework",
  "category": "ARCHITECTURE",
  "proposer": "Antigravity Research Lead",
  "status": "APPROVED",
  "context": "Evaluated building MILO on Hermes Agent vs lean custom Python coordinator.",
  "alternatives_considered": [
    {
      "option": "Hermes Agent Framework",
      "rejection_reason": "Heavy dependency footprint, no native Windows CLI agy subprocess support without major modification, potential hidden API dependencies."
    }
  ],
  "decision": "Implement custom lean Python coordinator wrapping verified local agy.exe CLI.",
  "rationale": "Zero cost, zero API credits required, total control over Windows security boundary, microscopic disk footprint (<10 MB).",
  "founder_approved": true,
  "supersedes": null
}
```

### 4.2 Project State Schema (`project_state.json`)
```json
{
  "version": "1.0.0",
  "last_updated": "2026-11-03T00:30:00Z",
  "founder": "Daksh",
  "active_milestone": "1.8",
  "milestone_status": "ACTIVE",
  "workspace_root": "E:\\MILO",
  "test_metrics": {
    "total_tests": 34,
    "passing": 34,
    "failing": 0,
    "last_run_timestamp": "2026-11-02T19:00:20Z"
  },
  "open_limitations": [
    "AUDIT-01: agy.exe does not self-enforce workspace restrictions without coordinator wrapper",
    "AUDIT-02: proc.communicate() buffers output in RAM before truncation"
  ],
  "active_priorities": [
    "Milestone 1.8 Context Continuity Engine Design",
    "Master Project Bible establishment"
  ]
}
```

---

## 5. File & Directory Organization

```text
E:\MILO\
├── memory\
│   ├── founder\
│   │   ├── PROFILE.json            # Verified personal facts and hardware setup
│   │   └── PREFERENCES.md          # Working habits, communication format, values
│   ├── vision\
│   │   ├── MASTER_VISION.md        # 5-year company vision & business models
│   │   └── PRINCIPLES.md           # Non-negotiables and operating invariants
│   ├── departments\
│   │   ├── finance\
│   │   │   ├── ledger.json         # Cost tracking, quota burn, ROI
│   │   │   └── policy.md           # Spending authorizations & models
│   │   ├── engineering\
│   │   │   ├── architecture.md     # Current system design standards
│   │   │   └── tech_debt.json      # Known debt and remediation backlog
│   │   ├── marketing\
│   │   │   └── positioning.md      # Market segments, value propositions
│   │   └── operations\
│   │       └── runbooks.md         # Operational playbooks & schedules
│   ├── businesses\
│   │   └── .gitkeep                # Directory for multi-business isolated memory
│   ├── decisions\
│   │   ├── index.json              # Fast lookup catalog of all ADRs/BDRs
│   │   └── DEC-0001.json           # Individual decision records
│   ├── state\
│   │   ├── project_state.json      # Single source of truth for runtime state
│   │   └── environment.json        # Verified toolpaths, python versions, hardware
│   └── snapshots\
│       └── snapshot_v1.0.0.json    # Cryptographic point-in-time state images
```

---

## 6. Update Rules & Invariant Preservation

1. **Monotonic Decision Log**: Decision records are append-only. A decision cannot be deleted or secretly edited; it can only be superseded by a new record referencing `supersedes: "DEC-XXXX"`.
2. **Founder Fact Verification Gate**: No new fact regarding Daksh may be written to `memory/founder/` unless tagged with an explicit verification source (e.g. `verified_by: "Daksh_explicit_instruction"`).
3. **Atomic File Persistence**: All memory mutations must execute via atomic file writes (`tempfile.mkstemp` + `os.replace`) to prevent file corruption during sudden system shutdowns.
4. **Credential Scrubbing at the Gate**: Every incoming memory entry is scrubbed through `sanitize_text()` before serialization to disk. Secrets are never persisted in memory stores.
5. **Conflict Pre-Check**: Before committing any state update, the engine runs an internal conflict check against established decisions and core invariants.

---

## 7. Security, Privacy & Scrubbing Boundaries

- **Local Storage Only**: All context data remains strictly on `E:\MILO`. No remote sync, telemetry, or third-party vector databases may be used without authorization.
- **Privacy Boundary**: Founder personal context is segregated from departmental business context. Subagents running business operations never receive founder personal preferences.
- **Input Sanitization**: Injected context envelopes are structurally framed and escaped to prevent prompt injection spoofing from external task outputs.

---

## 8. Verification Tests & Acceptance Criteria (When Implemented)

When this design is implemented in a future milestone, it must satisfy these exact acceptance criteria:

1. **Snapshot Creation & Integrity**: Engine creates a full snapshot of all memory tiers; content hashes match 100%.
2. **Crash Reconstruction Speed**: Complete context reconstruction from disk into Python memory executes in $< 50$ ms.
3. **Conflict Detection Accuracy**: An intentional conflicting update (e.g., asserting a paid API can be used) raises `ContextConflictError` and blocks state mutation.
4. **Context Synthesis Scoping**: Synthesizing a context packet for `engineering` includes engineering memory and excludes unrelated marketing/personal data.
5. **Decision Supersession**: Updating a decision properly links the old and new ADRs without deleting historical rationale.
6. **Zero Plaintext Secrets**: Injecting credentials into memory updates results in redacted storage (`[REDACTED_CREDENTIAL]`).

