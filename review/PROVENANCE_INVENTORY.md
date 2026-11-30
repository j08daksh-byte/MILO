# MILO DEV Source Review — Provenance Inventory & Manifest Omission Analysis

- **Checkpoint Binding:** `RC_MILO_P3_INTEGRATED_PIPELINE_V7_20261129` (Manifest SHA256: `ac29477c3840b15228251b126d298f852701ae111aeb423b1c9d01264773a63c`)
- **Prior Partial Review Commit:** `4880637f0e275b72f0c3a1aab9d1778e44d2a8ed`
- **Baseline Parent Commit:** `54118ca77d32f59eb421d2bd693a77fc613e94b6`

## 1. Candidate Manifest Omission Analysis

- **Why `core/self_dev/patch_pipeline.py` and `scripts/self_dev_step.py` were omitted from the 139-artifact manifest:**
  - In `scripts/build_v7_7_manifest_and_sync.py`, `RC_MILO_P3_INTEGRATED_PIPELINE_V7_20261129` inherited `138` artifact entries from `RC_MILO_P3_TASK_IDENTITY_V7_20261129` and appended only `extra_files = ["tests/test_overnight_integrated_pipeline.py"]` (`139` total).
  - Meanwhile, `sync_files` in the same script copied `core/self_dev/patch_pipeline.py` and `scripts/self_dev_step.py` to `dev_candidate_p0`, so both DEV workspaces contain the updated files, **but the manifest builder omitted them from `artifacts`**. Earlier incremental V1-V7 manifests likewise tracked campaign deliverables rather than the full runtime dependency closure.
- **Is candidate coverage incomplete?** **Yes.** The 139-artifact candidate manifest is an incremental deliverable ledger, not a dependency-closed source snapshot. The 42 supplemental files exported here close the local dependency graph for review without modifying the immutable candidate manifest or trusted DEV source.

## 2. Current DEV Files — Candidate Manifest Deliverables (139 files)

Exported from `E:\MILO\dev_workspaces\dev_M2_6` and byte-verified against `candidate_manifest.json` (`ac29477c3840b15228251b126d298f852701ae111aeb423b1c9d01264773a63c`). See `review/EXPORT_MANIFEST.json`.

## 3. Current DEV Files — Supplemental Dependency-Closed Export (42 files)

Exported from `E:\MILO\dev_workspaces\dev_M2_6` (current DEV state; see `review/SUPPLEMENTAL_REVIEW_MANIFEST.json` for SHA256s):

- `config/milo_policy.json` (current DEV)
- `core/__init__.py` (current DEV)
- `core/assistant/engine.py` (current DEV)
- `core/assistant/natural_language_parser.py` (current DEV)
- `core/assistant/progress_tracker.py` (current DEV)
- `core/assistant/scheduler.py` (current DEV)
- `core/assistant/task_prioritizer.py` (current DEV)
- `core/briefing/mission_briefing.py` (current DEV)
- `core/context/__init__.py` (current DEV)
- `core/context/conflict.py` (current DEV)
- `core/context/decisions.py` (current DEV)
- `core/context/memory_index.py` (current DEV)
- `core/context/models.py` (current DEV)
- `core/context/store.py` (current DEV)
- `core/control_room/preferences.py` (current DEV)
- `core/control_room/server.py` (current DEV)
- `core/paths.py` (current DEV)
- `core/router/capability_router.py` (current DEV)
- `core/self_dev/__init__.py` (current DEV)
- `core/self_dev/attention.py` (current DEV)
- `core/self_dev/campaign.py` (current DEV)
- `core/self_dev/engine.py` (current DEV)
- `core/self_dev/introspection.py` (current DEV)
- `core/self_dev/models.py` (current DEV)
- `core/self_dev/patch_pipeline.py` (current DEV)
- `core/self_dev/promotion.py` (current DEV)
- `core/self_dev/soak_tracker.py` (current DEV)
- `core/self_dev/workspace.py` (current DEV)
- `core/task_store.py` (current DEV)
- `pytest.ini` (current DEV)
- `scripts/launch_milo_control_room.py` (current DEV)
- `scripts/milo_control.py` (current DEV)
- `scripts/milo_service_manager.py` (current DEV)
- `scripts/self_dev_step.py` (current DEV)
- `tests/test_adversarial_security.py` (current DEV)
- `tests/test_file_lock_journal.py` (current DEV)
- `tests/test_github_inbox.py` (current DEV)
- `tests/test_m6_durable_worker_and_crash_recovery.py` (current DEV)
- `tests/test_p0_live_activation_governance.py` (current DEV)
- `tests/test_quota_reconciliation.py` (current DEV)
- `tests/test_secret_redaction.py` (current DEV)
- `tests/test_self_dev.py` (current DEV)

## 4. Retained Baseline Files from `54118ca77d32f59eb421d2bd693a77fc613e94b6` (40 files — NOT Current DEV)

These files remain from the `54118ca77d32f59eb421d2bd693a77fc613e94b6` baseline and should **not** be assumed to reflect current `dev_M2_6` runtime state:

- `.gitignore` (retained baseline `54118ca7`)
- `ACCEPTANCE_TESTS.md` (retained baseline `54118ca7`)
- `AGENTS.md` (retained baseline `54118ca7`)
- `AGENT_AND_AUTOMATION_ECOSYSTEM.md` (retained baseline `54118ca7`)
- `ASSISTANT_FOUNDATION_COMPARISON.md` (retained baseline `54118ca7`)
- `BRIDGE_IMPLEMENTATION_PLAN.md` (retained baseline `54118ca7`)
- `BRIDGE_STAGE1_FEASIBILITY.md` (retained baseline `54118ca7`)
- `CHATGPT_ANTIGRAVITY_BRIDGE_RESEARCH.md` (retained baseline `54118ca7`)
- `COST_AND_FEASIBILITY.md` (retained baseline `54118ca7`)
- `DECISIONS_REQUIRED.md` (retained baseline `54118ca7`)
- `FOUNDATION_CLAIM_VERIFICATION.md` (retained baseline `54118ca7`)
- `FOUNDATION_LANDSCAPE.md` (retained baseline `54118ca7`)
- `IMPLEMENTATION_ROADMAP.md` (retained baseline `54118ca7`)
- `MACHINE_CAPABILITY_AUDIT.md` (retained baseline `54118ca7`)
- `MILO_AI_PROVIDER_REGISTRY.md` (retained baseline `54118ca7`)
- `MILO_CAPABILITY_MATRIX.md` (retained baseline `54118ca7`)
- `MILO_CONTEXT_ENGINE_DESIGN.md` (retained baseline `54118ca7`)
- `MILO_CURRENT_STATE.md` (retained baseline `54118ca7`)
- `MILO_EXISTING_FOUNDATION_EVALUATION.md` (retained baseline `54118ca7`)
- `MILO_FOUNDATION_INTEGRITY_REPORT.md` (retained baseline `54118ca7`)
- `MILO_INFRASTRUCTURE_PORTABILITY.md` (retained baseline `54118ca7`)
- `MILO_MASTER_PROJECT_BIBLE.md` (retained baseline `54118ca7`)
- `MILO_MILESTONE_1_5_SECURITY_REPORT.md` (retained baseline `54118ca7`)
- `MILO_MILESTONE_1_6_REPORT.md` (retained baseline `54118ca7`)
- `MILO_MILESTONE_1_7_VERIFICATION_REPORT.md` (retained baseline `54118ca7`)
- `MILO_MILESTONE_1_REPORT.md` (retained baseline `54118ca7`)
- `MILO_RECOMMENDED_ARCHITECTURE.md` (retained baseline `54118ca7`)
- `MILO_ROADMAP.md` (retained baseline `54118ca7`)
- `MILO_SELF_DEVELOPMENT_ENGINE.md` (retained baseline `54118ca7`)
- `MILO_STORAGE_AND_DATABASE_ARCHITECTURE.md` (retained baseline `54118ca7`)
- `MULTI_MODEL_COUNCIL_DESIGN.md` (retained baseline `54118ca7`)
- `SECURITY_AND_CREDENTIAL_ARCHITECTURE.md` (retained baseline `54118ca7`)
- `SECURITY_THREAT_MODEL.md` (retained baseline `54118ca7`)
- `tests/__init__.py` (retained baseline `54118ca7`)
- `tests/test_antigravity.py` (retained baseline `54118ca7`)
- `tests/test_context_engine.py` (retained baseline `54118ca7`)
- `tests/test_coordinator.py` (retained baseline `54118ca7`)
- `tests/test_live_agy.py` (retained baseline `54118ca7`)
- `tests/test_memory.py` (retained baseline `54118ca7`)
- `tests/test_task_store.py` (retained baseline `54118ca7`)

## 5. Explicit Baseline Removals & Intentional Exclusions

- **Explicitly removed from review checkout:** `memory/SOUL.md`, `memory/USER.md`, `memory/decisions/index.json`, `memory/founder/instructions.json`, `memory/state/project_state.json`, `data/proposals/BENCHMARK_PROP_2026_001.json`, `data/proposals/PROP-2026-001.json`, `data/tasks/.gitkeep`.
- **Intentionally excluded:** all runtime/state/data directories (`data/milestones`, `data/tasks`, `data/worker_jobs`, `data/self_dev_runs`, `data/patch_staging`, `data/sandbox_runtime`, `data/github_inbox`, `data/activation`, `data/proposals`), `memory/`, databases/sqlite/caches, logs/raw provider transcripts, receipts with runtime/private info, `.env`/tokens/keys/cookies/sessions, `backups/`, `release_candidates/`, and `.venv`.
