# MILO Multi-Storage & Database Architecture

**Document Version**: 1.0.0 (Milestone 1.8.1)  
**Status**: Architectural Specification & Design  
**Author**: MILO Systems Architecture  
**Target Scope**: Pluggable Storage Abstraction, Relational, Document, Vector, and Event Stores  

---

## 1. Executive Summary & Storage Philosophy

MILO's storage architecture must balance **radical simplicity in development** with **high-scale reliability in production**.

To avoid premature optimization, unnecessary dependency bloat, and vendor lock-in, MILO establishes a **pluggable storage abstraction layer**. In early milestones, storage runs on zero-dependency, local file-based engines (atomic JSON, SQLite, flat markdown). As workloads, data volume, and multi-business concurrency expand, individual backends can be swapped for high-concurrency relational databases, managed object stores, or distributed vector search engines without changing application code.

### Core Invariants
1. **Data Sovereignty**: All founder context, proprietary business intelligence, financial records, and memory graphs are owned exclusively by Daksh. Zero vendor lock-in.
2. **Minimal Initial Footprint**: No external database processes (Postgres, MongoDB, Redis) are required to run MILO today.
3. **Trigger-Based Migration**: Database upgrades are driven by measured scale or concurrency bottlenecks, not theoretical necessity.
4. **Encryption by Default**: Sensitive records are encrypted at rest using industry-standard cryptography (AES-256-GCM / XChaCha20-Poly1305).

---

## 2. Pluggable Storage Layer Taxonomy

```mermaid
flowchart TD
    subgraph AppLayer [MILO Application & Agent Layer]
        Coord[Coordinator]
        CCE[Context Engine]
        Council[AI Council]
        Tasks[Task Store]
        BizOps[Business Operators]
    end

    subgraph StorageAbstraction [MILO Storage Abstraction Layer]
        IRelational[RelationalStore Interface]
        IDocument[DocumentBlobStore Interface]
        IVector[VectorMemoryStore Interface]
        IEventLog[EventLogStore Interface]
        IBackup[ArchiveBackupStore Interface]
    end

    subgraph LocalBackends [Stage 1: Minimal Local Implementations]
        L_Rel[SQLite / Atomic JSON]
        L_Doc[Local Filesystem / Flat MD]
        L_Vec[sqlite-vec / Local JSON Index]
        L_Log[JSONL Append-Only Files]
        L_Bak[Atomic ZIP / SHA-256 Manifests]
    end

    subgraph CloudBackends [Stage 2: Pluggable Scale Backends]
        C_Rel[PostgreSQL / Cloud SQL]
        C_Doc[S3-Compatible Object Store / MinIO]
        C_Vec[Qdrant / pgvector / Milvus]
        C_Log[Kafka / ClickHouse / CloudWatch]
        C_Bak[Encrypted Cloud Cold Storage / Glacier]
    end

    AppLayer --> StorageAbstraction
    IRelational -.-> L_Rel
    IDocument -.-> L_Doc
    IVector -.-> L_Vec
    IEventLog -.-> L_Log
    IBackup -.-> L_Bak

    IRelational -.-> C_Rel
    IDocument -.-> C_Doc
    IVector -.-> C_Vec
    IEventLog -.-> C_Log
    IBackup -.-> C_Bak
```

---

## 3. Storage Categories & Backend Evolution

| Storage Category | Data Type & Use Case | Stage 1: Minimal Baseline | Stage 2: Triggered Upgrade | Upgrade Trigger Point |
| :--- | :--- | :--- | :--- | :--- |
| **1. Relational & State** | Task state machine, billing records, metadata, business profiles | Atomic JSON + `sqlite3` (Built-in Python standard library) | PostgreSQL | Concurrent write transactions $> 50$ ops/sec or multi-node access |
| **2. Documents & Artifacts** | Markdown artifacts, reports, raw files, generated images | Local filesystem (`data/artifacts/`, `memory/`) | S3-Compatible Object Store (MinIO / Cloudflare R2 / AWS S3) | Blob volume $> 50$ GB or multi-machine distributed access |
| **3. Semantic / Vector Memory** | Long-term associative recall, code semantic search, business docs | Inverted keyword index / BM25 / `sqlite-vec` | Dedicated Vector DB (Qdrant / `pgvector`) | Memory entries $> 100,000$ chunks requiring sub-10ms similarity search |
| **4. Event Logs & Task History** | Execution telemetry, token usage, tool invocation streams | Atomic JSON records + JSONL streams (`data/tasks/`) | ClickHouse or DuckDB column store | Log volume $> 10$ GB requiring complex analytical queries |
| **5. Snapshots & Archives** | Cryptographic point-in-time system state, milestone backups | Local ZIP archives with SHA-256 manifests | Offsite encrypted cloud backup (R2 / Glacier) | Milestone promotion or automated nightly disaster-recovery schedule |

---

## 4. Storage Abstraction Interfaces (Proposed Python Protocol)

```python
# PROPOSED SPECIFICATION: core/storage/interfaces.py
from typing import Protocol, Any, Dict, List, Optional, BinaryIO
from pathlib import Path

class RelationalStore(Protocol):
    """Abstraction for structured state, transactions, and relational queries."""
    def execute(self, query: str, params: tuple = ()) -> List[Dict[str, Any]]: ...
    def execute_write(self, statement: str, params: tuple = ()) -> int: ...
    def transaction(self) -> Any: ...

class DocumentStore(Protocol):
    """Abstraction for unstructured documents, code files, and binary artifacts."""
    def put(self, key: str, data: bytes | str, metadata: Optional[Dict[str, Any]] = None) -> str: ...
    def get(self, key: str) -> Optional[bytes]: ...
    def get_text(self, key: str) -> Optional[str]: ...
    def delete(self, key: str) -> bool: ...
    def exists(self, key: str) -> bool: ...
    def list_keys(self, prefix: str = "") -> List[str]: ...

class VectorStore(Protocol):
    """Abstraction for semantic embeddings and similarity retrieval."""
    def upsert(self, vector_id: str, embedding: List[float], metadata: Dict[str, Any], text: str) -> None: ...
    def query_similarity(self, embedding: List[float], top_k: int = 5, filter_meta: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]: ...

class EventLogStore(Protocol):
    """Abstraction for immutable, append-only operational and audit logs."""
    def append_event(self, topic: str, payload: Dict[str, Any]) -> str: ...
    def read_events(self, topic: str, start_time: str, limit: int = 100) -> List[Dict[str, Any]]: ...
```

---

## 5. Data Governance, Security & Lifecycle

### 5.1 Data Ownership & Tenant Segregation
- **Founder Context**: Root level, absolute privacy. Subagents operating business tasks have strictly zero read access to founder personal files.
- **Multi-Business Isolation**: Each commercial business venture receives an isolated namespace (`biz_<id>/`). Storage adapters enforce cryptographic and directory path containment so Business A can never query Business B's transactions or customers.

### 5.2 Encryption Architecture
- **In-Transit**: TLS 1.3 for all cloud and local socket communications.
- **At-Rest**:
  - *Standard Files*: Local drive BitLocker / LUKS encryption at the OS storage volume level.
  - *Sensitive Vault Secrets*: Application-level envelope encryption (AES-256-GCM) with founder-controlled master key. Secrets are never stored unencrypted.

### 5.3 Retention & Archival Policies
- **Hot Tier (0–30 Days)**: Full task payloads, raw tool stdout/stderr, live state JSON. Kept on fast NVMe drive.
- **Warm Tier (30–180 Days)**: Compressed task records, structured execution telemetry, summarized conversations.
- **Cold Tier (180+ Days)**: Consolidated ADR decisions, milestone artifacts, audited accounting statements. Packaged into immutable archives with cryptographic hash trees.
- **Ephemeral Trash**: Volatile scratch scripts and temporary command outputs are purged after 72 hours.

### 5.4 Synchronization & Conflict Resolution
- **Concurrency Model**: Single-coordinator writes; concurrent worker reads.
- **Atomic File Operations**: All file-based mutations use `tempfile.mkstemp` followed by `os.replace` to prevent half-written files.
- **Optimistic Concurrency Control (OCC)**: Every structured entity maintains a `version` or `timestamp` counter. Concurrent updates failing the OCC check are rejected, prompting re-read and deliberate reconciliation.

---

## 6. Minimal Initial Implementation Selection

### Selected Minimal Backend: **Python Standard Library (`json` + `sqlite3`) + Local Filesystem**
- **Justification**:
  1. **Zero External Dependencies**: `sqlite3` and `json` are built directly into standard Python 3.14. No pip packages, no external daemons, no Docker containers required.
  2. **Microscopic Resource Footprint**: 0 MB background RAM usage when idle. Extremely fast on NVMe SSD.
  3. **Transactional ACID Guarantees**: SQLite provides full ACID compliance for relational records without complex setup.
  4. **Instant Portability**: The entire storage state is a directory of files and an SQLite database file that can be copied or backed up in a single operation.

---

## 7. Status & Technical Limitations

- **VERIFIED**:
  - `TaskStore` atomic JSON persistence verified with 34 automated unit/adversarial tests.
  - Directory path resolution and workspace perimeter checks verified.
- **PROPOSED (Not Implemented)**:
  - SQLite backend adapter for task records and decision logs.
  - `sqlite-vec` integration for local semantic embeddings.
  - S3-compatible remote blob driver.
- **REAL LIMITATIONS**:
  - SQLite on networked filesystems (NFS / SMB) can encounter locking bugs; SQLite should only be used on local block storage (NVMe/SSD).
  - High-dimension vector search on CPU without dedicated vector libraries degrades in latency once vector chunks exceed 50,000 items.

