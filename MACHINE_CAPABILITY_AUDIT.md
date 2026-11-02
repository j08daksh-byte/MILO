# MILO — Machine Capability & Environment Audit

**Author:** Principal AI Systems Architect & Research Lead  
**Auditor:** MILO Verification Engineer  
**Audit Date:** 2026-11-02  
**Host Machine:** Windows 11 Development Host  
**Working Directory:** `E:\MILO`

---

## 1. Executive Hardware & Environment Summary

A comprehensive, read-only empirical audit of the host machine was performed on November 2, 2026. The host possesses a powerful, high-tier 13th-generation Intel processor and ample storage on drive `E:\`, but is constrained by **low available disk space on the system drive `C:\`**, **integrated graphics (no discrete NVIDIA CUDA GPU)**, and **uninstalled containerization tooling (Docker & WSL2)**.

| Hardware / Component | Audited Specification | Architectural Implication for MILO |
| :--- | :--- | :--- |
| **CPU** | **13th Gen Intel(R) Core(TM) i7-13620H**<br>• 10 Cores (6 Performance + 4 Efficient)<br>• 16 Logical Processors | **Exceptional CPU Power**: Fast multi-threaded Python execution, fast AST parsing, smooth CPU-based quantized inference (Piper TTS, faster-whisper base). |
| **System RAM** | **16 GB Physical DDR**<br>• Total visible: 15.70 GB (16,462,712 KB)<br>• Currently free: ~4.14 GB | **Moderate Memory Headroom**: Sufficient for light multi-process agents, but cannot host large local in-memory LLMs (e.g. 13B+ models). Central agent core must maintain <1.5 GB memory footprint. |
| **GPU / VRAM** | **Intel(R) UHD Graphics Family**<br>• Adapter RAM: 2.00 GB (Shared system memory)<br>• Discrete GPU (NVIDIA/AMD): **None detected** | **Zero CUDA Acceleration**: Heavy local LLMs (Llama 70B, Qwen 72B) cannot run locally. Inference must either be offloaded to Cloud APIs (Gemini/Claude) or use quantized lightweight CPU models. |
| **Operating System** | **Microsoft Windows 11 Home Single Language**<br>• Version: 10.0.26300 (64-bit) | Native Windows APIs, PowerShell, and Windows Credential Locker are fully accessible. Windows Home lacks native Hyper-V management without WSL2. |

---

## 2. Storage & Drive Partition Analysis

A deep volume query revealed critical storage asymmetries across the three logical drives:

```mermaid
xychart-beta
    title "Drive Storage: Free vs Used Space (GB)"
    x-axis ["C: (Windows-SSD)", "D: (New Volume)", "E: (Project Volume)"]
    y-axis "Gigabytes (GB)" 0 --> 200
    bar [171.6, 46.6, 0.1]
    bar [10.9, 114.9, 165.6]
```

| Drive Letter | Volume Label | File System | Total Size | Size Remaining | Utilization % | Risk Assessment & Directives |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`C:\`** | `Windows-SSD` | NTFS | 182.57 GB | **10.92 GB** | **94.0% Full** | ⚠️ **HIGH CRITICAL RISK**: Low disk headroom. Installing large container runtimes, node caches, or torch packages on `C:\` risks crashing Windows. **No MILO repositories or virtualenvs should be stored on `C:\`.** |
| **`D:\`** | `New Volume` | NTFS | 161.48 GB | **114.88 GB** | 28.9% Full | **Safe & Available**: Ideal secondary backup or archive partition. |
| **`E:\`** | `New Volume` | NTFS | 165.67 GB | **165.57 GB** | **0.1% Full** | 🟢 **OPTIMAL PRIMARY LOCATION**: 154+ GB completely free. All MILO code, virtualenvs, local vector stores, and cache files must reside on `E:\`. |

---

## 3. Installed Software & Runtime Matrix

| Runtime / Tool | Audited Version / Status | Verification Evidence | Operational Impact |
| :--- | :--- | :--- | :--- |
| **Python** | **Python 3.14.3** (Pre-release) | `py -0p` shows `pythoncore-3.14-64\python.exe` | ⚠️ **Compatibility Caution**: Python 3.14 is a pre-release/early version. Several compiled AI wheels (e.g. PyTorch, onnxruntime, llama-cpp-python) lack stable pre-built binaries for 3.14 on Windows. Installing Python 3.11 or 3.12 via `py` launcher or winget is strongly recommended for AI compatibility. |
| **Node.js** | **v24.12.0** | `node --version` exited 0 | 🟢 **Modern & Ready**: Latest generation Node.js runtime ready for TypeScript/JavaScript tooling, web frontends, and MCP extensions. |
| **NPM** | **11.6.2** | `npm --version` exited 0 | 🟢 **Operational**: Standard package manager ready. |
| **Git** | **2.50.1.windows.1** | `git --version` exited 0 | 🟢 **Operational**: Modern Git version control ready for repository diffing and tracking. |
| **WSL2** | **Not Installed** | `wsl --status` reports *"The Windows Subsystem for Linux is not installed"* | Linux-only tools and Bash-dependent scripts cannot run natively without installing WSL2. |
| **Docker** | **Not Installed / Not Recognized** | `docker : The term 'docker' is not recognized` | Container-dependent architectures (e.g., OpenHands full sandbox, local Dify) cannot run locally without Docker Desktop. |
| **Ollama** | **Not Installed** | `ollama : The term 'ollama' is not recognized` | No existing local LLM inference daemon is currently running. |

---

## 4. Architectural Boundaries Dictated by the Machine

Based on the empirical audit, MILO's architecture **must strictly respect** the following physical machine constraints:

1. **Lightweight Local Process (No Heavy Docker)**:
   - Because Docker is not installed and drive `C:\` has only 10.9 GB free, MILO **must not require Docker** for its primary execution. It should run as a native Python and Node service on Windows.
2. **Drive `E:\` Isolation**:
   - All virtual environments (`.venv`), package caches, vector stores (LanceDB), and SQLite audit logs must be explicitly configured to live on `E:\MILO` or `E:\caches`.
3. **Cloud-First Model Reasoning**:
   - With an Intel UHD integrated GPU and ~4.1 GB free RAM, attempting to run local 8B–70B LLMs on the CPU would cause severe thermal throttling, slow token generation (<2 tokens/sec), and system memory exhaustion.
   - **Architectural Directive**: Primary reasoning, planning, and coding must be routed to cloud models (Gemini 3.8 Flash for Tier 1; Claude Sonnet/Opus for Tier 2/3 via LiteLLM) within the defined ₹0–₹3,000 budget.
4. **Lightweight Local Voice and Embeddings**:
   - Fast, CPU-friendly utilities (like Piper TTS and LanceDB vector search) run smoothly on the i7-13620H and require minimal memory.

