"""Frozen independent acceptance tests for Task 2: RestartDedupJournal persistence & idempotency."""

from __future__ import annotations

import sys
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.self_dev.restart_dedup_journal import RestartDedupJournal


def test_restart_dedup_journal_persistence(tmp_path: Path) -> None:
    journal_file = tmp_path / "data" / "restart_dedup_journal.json"
    j1 = RestartDedupJournal(journal_file)

    assert j1.is_processed("TASK-ALPHA") is False
    assert j1.claim_task("TASK-ALPHA") is True
    # Duplicate claim in same instance must fail closed
    assert j1.claim_task("TASK-ALPHA") is False

    j1.mark_completed("TASK-ALPHA", status="COMPLETED")
    assert j1.is_processed("TASK-ALPHA") is True

    # Simulate process restart with fresh instance reading persisted JSON
    j2 = RestartDedupJournal(journal_file)
    assert j2.is_processed("TASK-ALPHA") is True
    assert j2.claim_task("TASK-ALPHA") is False

    # Independent second task succeeds cleanly
    assert j2.claim_task("TASK-BETA") is True
    assert j2.is_processed("TASK-BETA") is False
