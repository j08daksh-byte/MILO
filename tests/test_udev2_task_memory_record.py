"""Frozen independent acceptance test for UDEV2-TASK-2: PersistentTaskMemory.record_operator_outcome."""

from __future__ import annotations

import sys
from pathlib import Path

_WS = Path(__file__).resolve().parent.parent
if str(_WS) not in sys.path:
    sys.path.insert(0, str(_WS))

from core.context.task_memory import PersistentTaskMemory


def test_persistent_task_memory_records_operator_outcome_and_blocks_secrets(tmp_path: Path) -> None:
    mem1 = PersistentTaskMemory(tmp_path)

    blocked = mem1.record_operator_outcome(
        "OP-SEC-1",
        "Attempted token sk-ant-api03-secretvalue1234567890",
        "FAILED",
        source="local_operator",
    )
    assert blocked["recorded"] is False

    ok = mem1.record_operator_outcome(
        "OP-UIA-99",
        "Inspected disposable Notepad fixture and verified UIA readback",
        "COMPLETED",
        source="windows_uia",
    )
    assert ok["recorded"] is True
    assert ok["task_id"] == "OP-UIA-99"

    # Restart persistence check
    mem2 = PersistentTaskMemory(tmp_path)
    ans = mem2.answer_task_history_query("disposable Notepad fixture")
    assert ans["status"] == "MATCHED"
    assert ans["observations"][0]["task_id"] == "OP-UIA-99"
    assert ans["observations"][0]["source"] == "windows_uia"
    assert ans["observations"][0]["outcome"] == "COMPLETED"
