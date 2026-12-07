from __future__ import annotations

import sys
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.chat_service import MiloChatService
from core.operator.windows_app_tool import ScopedWindowsAppOperator


def test_q7_real_notepad_uia_read_interact_and_reject_unsafe_targets(tmp_path: Path) -> None:
    scratch = tmp_path / "data" / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    doc = scratch / "q7_disposable.txt"
    doc.write_text("Q7_INITIAL_LINE", encoding="utf-8")

    op = ScopedWindowsAppOperator(tmp_path)
    # Disallow terminal/system apps and non-scratch paths
    with pytest.raises(PermissionError, match="not in allowlist"):
        op.validate_target_document(doc, app_name="powershell.exe")
    with pytest.raises(PermissionError, match="outside workspace data/"):
        outside = tmp_path / "core" / "secret.txt"
        op.validate_target_document(outside)

    res = op.inspect_and_append_document(doc, append_line="Q7_APPENDED_VIA_UIA")
    assert res["status"] == "COMPLETED"
    assert res["app"] == "notepad.exe"
    assert res["updated"] is True
    assert "q7_disposable" in str(res["window_title"]).lower()
    assert "Q7_INITIAL_LINE" in str(res["before_text"])
    assert "Q7_APPENDED_VIA_UIA" in str(res["after_text"])
    assert res["control_type"] in ("ControlType.Document", "ControlType.Edit")

    # Verify smallest allowlisted UIA chat operator intent (0 AI tokens)
    chat = MiloChatService(
        workspace_root=tmp_path,
        state_provider=lambda: {"runner_health": {"state": "IDLE"}, "runner_control": {}, "milestones_by_state": {}, "pending_proposals": []},
        summary_provider=lambda _m: {},
        goal_submitter=lambda *_a: {},
    )
    chat_res = chat.handle_user_message("inspect notepad fixture data/scratch/q7_disposable.txt", allow_ai=False)
    assert chat_res["assistant_message"]["mode"] == "deterministic_windows_uia"
    assert chat_res["assistant_message"]["tokens_used"] == 0
    assert "Q7_INITIAL_LINE" in chat_res["assistant_message"]["content"]
