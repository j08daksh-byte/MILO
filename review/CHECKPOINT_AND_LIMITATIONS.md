# MILO DEV Source Review Checkpoint & Limitations

- **Candidate ID:** `RC_MILO_P3_INTEGRATED_PIPELINE_V7_20261129`
- **Candidate Manifest SHA256:** `ac29477c3840b15228251b126d298f852701ae111aeb423b1c9d01264773a63c`
- **Artifact Count:** `139`
- **Review Branch Base:** `dev-source-review` at `54118ca77d32f59eb421d2bd693a77fc613e94b6`
- **Staged Proposal Diff:** `review/staged_proposals/PROP-MS-GH-GH-COMMENT-1-7245856725-PILOT_RECOVERY_DEDUP.diff` (review-only; NOT applied to DEV or production; verified in `WINDOWS_APPCONTAINER` via `STAGE-REPLAY-7245856725-ACCEPTANCE`, `1 passed in 0.78s`).
- **Pilot Budget State:** `2/5` calls used, `27,133/75,000` tokens consumed; `3` calls and `45,000` reserved ceiling remaining.
- **Limitations:**
  - This branch is a sanitized, read-only review snapshot of DEV source, tests, scripts, non-sensitive config templates, and declarative campaign plans.
  - Runtime state, personal memory, databases, logs, receipts, `.env`/credentials, backups, and virtual environments are intentionally excluded.
  - Per-call 15,000-token ceiling cannot be hard-aborted mid-inference by the Antigravity CLI; enforced via pre-call reservation ledger and post-call reconciliation.
