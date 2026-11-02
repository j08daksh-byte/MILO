# MILO Infrastructure Portability Architecture

**Document Version**: 1.0.0 (Milestone 1.8.1)  
**Status**: Architectural Specification & Design  
**Author**: MILO Systems Architecture  
**Target Scope**: Cross-Environment Portability, Hybrid Topologies & Multi-Drive Governance  

---

## 1. Executive Summary & Core Mandate

MILO was initially prototyped on Daksh's personal Windows 11 laptop within the directory `E:\MILO`. While this environment provided an immediate, zero-friction launchpad for Milestones 1.0 through 1.8, **hardcoding environment assumptions into code or policy creates fatal technical debt**.

MILO is an evolving AI CEO and autonomous business operating system intended to manage multiple commercial entities. Consequently, MILO must be architecturally detached from any single physical computer, operating system, drive letter, or hosting vendor.

### Fundamental Portability Principles
1. **Separation of Concerns**: The Control Plane (orchestrator, memory graph, state machine), the Execution Plane (subagents, model calls, tools), and the Storage Plane (databases, blobs, artifacts) must be decoupled.
2. **Path Abstraction**: Zero hardcoded filesystem paths. All paths are derived dynamically from environment variables, configuration profiles, and platform-agnostic URI schemes (`milo://...`, `file://...`).
3. **Topology Agnosticism**: MILO must support running entirely local, purely in the cloud, or in a hybrid topology without code refactoring.
4. **Host Interoperability**: Seamless operation across Windows 11 (current host), Linux (headless cloud VM / Docker containers), and macOS, with OS-specific primitives isolated behind driver interfaces.

---

## 2. Infrastructure Topologies

```mermaid
flowchart TD
    subgraph Topology1 [1. Local Single-Host (Current)]
        WinHost[Windows 11 Laptop]
        WinHost --- C1[Control Plane: Python Coordinator]
        WinHost --- S1[Storage: Local NVMe/SSD E:\MILO]
        WinHost --- E1[Execution: Local agy.exe CLI]
    end

    subgraph Topology2 [2. Multi-Drive & Removable Storage]
        Host2[Local Workstation]
        Host2 --- C2[Control Plane: Local Host]
        Host2 --- DriveE[Fast Primary Drive: Code & Cache]
        Host2 --- ExtUSB[External SSD / NAS: Heavy Backups & Portfolios]
    end

    subgraph Topology3 [3. Hybrid Local/Cloud]
        LocalDev[Local Machine: Windows 11]
        CloudVM[Cloud Node: Linux VPS]
        LocalDev <-->|Encrypted WireGuard / Tailscale| CloudVM
        LocalDev --- C3[Control Plane: Local Coordinator]
        CloudVM --- Worker[Execution: Headless Background Worker]
        CloudVM --- CloudDB[(Remote Postgres / S3 Storage)]
    end

    subgraph Topology4 [4. Headless Cloud / Multi-Node]
        CloudCluster[Cloud Daemon / Container]
        CloudCluster --- C4[Control Plane: Headless MILO Service]
        CloudCluster --- S4[(Managed DB & Object Store)]
        CloudCluster --- E4[Distributed Subagent Runners]
    end
```

### Topology 1: Local Single-Host (Current Baseline)
- **Status**: **VERIFIED**
- **Description**: Control plane, storage, and agent execution execute on the founder's Windows 11 laptop.
- **Characteristics**: Zero network latency, zero hosting cost, absolute data sovereignty, high sensitivity to local RAM (16 GB) and drive space.

### Topology 2: Multi-Drive & Removable Storage
- **Status**: **PROPOSED (Near-Term)**
- **Description**: Distributes workloads across multiple local physical disks.
  - *Fast Scratch/NVMe*: Active test execution, git checkouts, volatile cache.
  - *Secondary Drive*: Task store, audit logs, vector indices.
  - *External Storage (USB SSD / Network Share)*: Cold backups, large datasets, multi-business long-term archives.
- **Implementation**: Virtual volume mapping via configuration (`MILO_DATA_DIR`, `MILO_CACHE_DIR`, `MILO_ARCHIVE_DIR`).

### Topology 3: Hybrid Local/Cloud Execution
- **Status**: **PROPOSED (Mid-Term)**
- **Description**: Control plane and sensitive founder memory remain on the local trusted machine; compute-heavy, bandwidth-intensive, or 24/7 background tasks (e.g. web scraping, continuous integration) are dispatched to an ephemeral or low-cost cloud worker over a secure encrypted overlay (Tailscale / SSH tunnel).
- **Security Boundary**: Remote workers run in dedicated sandboxes with zero access to founder credentials or unrelated businesses.

### Topology 4: Full Cloud / Headless Deployment
- **Status**: **PROPOSED (Long-Term)**
- **Description**: MILO runs as an autonomous, persistent daemon inside a hardened Linux container (Docker / Podman) on a virtual private server (VPS).
- **Trigger**: When autonomous business revenue justifies dedicated infrastructure and 99.9% uptime is required.

---

## 3. Dynamic Environment & Path Resolution

To eradicate hardcoded paths (`E:\MILO`, `C:\Users\j08da\...`), MILO adopts a dynamic configuration hierarchy:

```mermaid
flowchart LR
    CLI_Flags[CLI Arguments --workspace] --> Precedence
    Env_Vars[Environment Variables MILO_HOME] --> Precedence
    Config_File[Active Profile: milo_env.json] --> Precedence
    Auto_Discover[Git Root / CWD Discovery] --> Precedence
    Precedence --> ResolvedContext[Resolved Runtime Context]
```

### 3.1 Path Resolution Specification

```python
# PROPOSED SPECIFICATION: core/environment.py
from dataclasses import dataclass
from pathlib import Path
import os
import sys

@dataclass(frozen=True)
class MiloEnvironment:
    workspace_root: Path
    data_dir: Path
    memory_dir: Path
    config_dir: Path
    cache_dir: Path
    logs_dir: Path
    is_cloud: bool
    platform_name: str

    @classmethod
    def resolve(cls, override_root: str | None = None) -> "MiloEnvironment":
        # 1. Explicit override argument
        if override_root:
            root = Path(override_root).resolve()
        # 2. Environment variable
        elif os.environ.get("MILO_WORKSPACE_ROOT"):
            root = Path(os.environ["MILO_WORKSPACE_ROOT"]).resolve()
        # 3. Discovery via repository marker (.milo or .git)
        else:
            root = cls._discover_root(Path.cwd())

        data = Path(os.environ.get("MILO_DATA_DIR", root / "data")).resolve()
        memory = Path(os.environ.get("MILO_MEMORY_DIR", root / "memory")).resolve()
        config = Path(os.environ.get("MILO_CONFIG_DIR", root / "config")).resolve()
        cache = Path(os.environ.get("MILO_CACHE_DIR", root / ".milo_cache")).resolve()
        logs = Path(os.environ.get("MILO_LOGS_DIR", root / "logs")).resolve()

        return cls(
            workspace_root=root,
            data_dir=data,
            memory_dir=memory,
            config_dir=config,
            cache_dir=cache,
            logs_dir=logs,
            is_cloud=bool(os.environ.get("MILO_CLOUD_DEPLOYED", False)),
            platform_name=sys.platform,
        )
```

### 3.2 Operating System Normalization Layer
- **Windows**: Handles drive letters (`E:\`), backslashes, long paths (`\\?\`), case-insensitivity, NTFS junctions.
- **Linux / macOS**: Handles POSIX paths (`/`), case-sensitivity, permissions (`chmod`), symlinks.
- **Rule**: Internal representations inside memory graphs, task records, and network handoffs must use normalized URI syntax (`milo://workspace/core/coordinator.py` or POSIX-standard relative paths `core/coordinator.py`).

---

## 4. Machine Migration Protocol

When migrating MILO from one physical machine to another (or from local to cloud):

```mermaid
sequenceDiagram
    participant Source as Source Machine (Windows Laptop)
    participant Bundle as Portable Migration Bundle (.milo_bundle)
    participant Target as Target Machine (New PC / Cloud VPS)

    Source->>Source: 1. Atomic Freeze (Stop active tasks, write checkpoint)
    Source->>Source: 2. Verify all uncommitted git diffs & task states
    Source->>Bundle: 3. Export Context Graph & State (Decisions, TaskStore, Profiles)
    Source->>Bundle: 4. Cryptographic Checksum (SHA-256 Manifest)
    Bundle->>Target: 5. Secure Transfer (Encrypted archive / rsync / Git push)
    Target->>Target: 6. Import & Verify Checksums
    Target->>Target: 7. Path Re-mapping (Adapt drive letters to target environment)
    Target->>Target: 8. Execute Verification Test Suite (py -m pytest)
    Target->>Target: 9. Resume Controlled Operations
```

### Invariants during Migration:
- **No Private Key Ingestion in Bundles**: Machine-specific credentials and auth tokens are not bundled; target hosts must re-authenticate locally.
- **State Integrity**: Migration bundle contains task records, ADR decision history, and memory trees.
- **Automatic Re-baselining**: The target system runs `pytest` immediately; if any test fails, operations remain locked until reconciled.

---

## 5. Security & Isolation Across Infrastructure Boundaries

| Boundary Level | Threat Model | Enforcement Mechanism | Status |
| :--- | :--- | :--- | :--- |
| **Local Inter-Drive** | Agent accessing unapproved physical drive | Coordinator `is_relative_to()` validation against configured volume list | **VERIFIED (Coordinator layer)** |
| **Local to Cloud Wire** | Eavesdropping / credential interception | Mutual TLS (mTLS), WireGuard / Tailscale end-to-end encryption | **PROPOSED** |
| **Cloud Worker Sandbox** | Compromised worker escaping to host | Unprivileged Linux containers, read-only root filesystems, ephemeral storage | **PROPOSED** |
| **Multi-Business Tenant** | Cross-contamination between Business A and B | Isolated storage directories, distinct database schemas, scoped credentials | **PROPOSED** |

---

## 6. Implementation Status & Limitations

- **VERIFIED**:
  - Python `pathlib.Path.resolve()` handles Windows backslashes, relative traversals, and drive changes within coordinator validation.
  - Test suite passes cleanly on Windows 11 AMD64 host.
- **PROPOSED (Not Implemented)**:
  - Dynamic `MiloEnvironment` class and multi-drive config mapping.
  - Migration bundle packager and unpacker.
  - Remote worker RPC and hybrid execution daemon.
- **REAL LIMITATIONS**:
  - `agy.exe` has binary dependencies tied to local operating systems; running `agy.exe` inside a headless Linux cloud container requires native Linux Antigravity CLI binaries.
  - Windows file locking (`SharingViolation`) behaves differently than Linux POSIX file unlinking, requiring strict atomic replacement wrappers (`os.replace`) across all platforms.

