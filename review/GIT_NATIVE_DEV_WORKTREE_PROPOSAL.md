# Phased Git-Native DEV Identity & Worktree Proposal

**Status:** Proposal Only (No Production Changes, Approvals & AppContainer Retained, Sanitized Source Only)

## Objective
Eliminate circular `candidate_manifest.json` SHA-256 churn (`V8 → V8.1 → V8.2 → V8.3`) and bespoke snapshot copying (`2,886` staging files) by moving DEV source identity and staging isolation onto Git primitives while preserving every founder approval gate, zero-spend ceiling, and `Win32 AppContainer` execution boundary.

## Phase 1 — Git-Native Candidate Identity (No Semantic Behavior Change)
1. **Normalize DEV Line Endings:** Add `.gitattributes` enforcing `* text=auto eol=lf` across `main`, `dev`, and DEV worktrees to eliminate Windows CRLF/LF hash mismatches.
2. **Make `dev_M2_6` a Clean Git `dev` Branch Checkout/Worktree:** Stop manually syncing 182 files between unversioned directories; bind `config/remote_pilot_authorization.json` to an explicit `(git_commit_sha, git_tree_sha)` pair verified via `git rev-parse HEAD` + `git status --porcelain` clean-tree check.
3. **Retire Incremental Manifest Churn:** Keep existing `release_candidates/` read-only for historical audit/rollback, and bind new DEV activations to signed/annotated Git tags (`rc/v9-*`) so adding an ID or updating a test does not require re-hashing a 182-entry checked-in manifest file.
4. **Founder Gate Retained:** Moving `HEAD` or changing `authorized_commit_sha` still requires explicit founder approval before any live model call or merge.

## Phase 2 — Worktree-Backed Staging + `Win32 AppContainer` Execution
1. **Use `core/self_dev/worktree.py` Instead of Recursive Snapshot Copying:** Create an ephemeral detached `git worktree` at `authorized_commit_sha` under `data/patch_staging/STAGE-<id>/` and apply the canonical unified diff generated from `_apply_structured_edit_spec` with `git apply --check` + `git apply`.
2. **Retain `Win32 AppContainer` ACL & Job Object Limits:** Mount ONLY the ephemeral worktree + read-only slim Python runtime inside `WinAppContainerSandbox` (`capability_count=0`, `512 MB`, `50%` CPU, `90s` timeout, `acl_revoked=True`). Zero weakening of sandbox isolation.
3. **Fix Minor Accounting Edge Case:** Include `STEP-4-SANDBOX-TEST` alongside `STEP-1-CONTEXT` / `STEP-3-VALIDATE-PREVIEW` in `_NO_MODEL_STEPS` so passing deterministic sandbox runs do not leave `UNCERTAIN_SPEND_HELD`.

## Phase 3 — SQLite WAL State & Outbox (Deferred Pending Transaction Contract)
- Only **after** defining an explicit SQLite `BEGIN IMMEDIATE` transaction/recovery contract for `(task_claims, pilot_reservations, outbox_receipts, worker_jobs)`, migrate JSON state files into one WAL-mode database (`data/milo_state.db`) while retaining external GitHub receipt reconciliation before any retry.
