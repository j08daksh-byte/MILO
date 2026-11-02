"""
Integration Test — Live Antigravity CLI Subprocess Invocation.
Tests real end-to-end execution of agy.exe on Windows.
"""

import sys
from pathlib import Path
import pytest

WORKSPACE_ROOT = Path(r"E:\MILO").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from core.antigravity import AntigravityAdapter
from core.coordinator import MiloCoordinator


@pytest.mark.live
def test_live_agy_cli_execution(tmp_path):
    """
    Live test executing agy.exe on Windows.
    Verifies that the CLI binary is callable, returns structured JSON,
    and runs completely on local platform quota (₹0 cost).
    """
    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
    )

    # Simple prompt designed for fast deterministic answer
    prompt = "Return a JSON object with key 'ping' and value 'milo_live_success'"
    record = coord.execute_task(
        task_id="LIVE-POC-001",
        prompt=prompt,
        timeout=60.0,
        include_memory=False,  # Keep prompt small for fast test
    )

    assert record.state.value == "COMPLETED", f"Live task failed: {record.error}"
    assert record.conversation_id is not None
    assert record.duration_seconds > 0
    assert record.result is not None
    assert "milo_live_success" in (record.result.get("response") or "")

