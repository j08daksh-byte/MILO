from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.chat_service import MiloChatService
from core.operator.browser_tool import ScopedBrowserOperator


def test_q6_real_local_html_fixture_read_fill_click_extract_and_block_external(tmp_path: Path) -> None:
    fixture_dir = tmp_path / "data" / "fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    html_file = fixture_dir / "q6_local_form.html"
    html_file.write_text(
        """<!DOCTYPE html>
<html>
<head><title>Q6 Scoped Fixture</title></head>
<body>
  <h1 id="hdr">Local Operator Form</h1>
  <input id="item-input" type="text" />
  <button id="submit-btn" type="button" onclick="document.getElementById('out').innerText = 'SAVED:' + document.getElementById('item-input').value;">Save</button>
  <div id="out">EMPTY</div>
</body>
</html>""",
        encoding="utf-8",
    )

    op = ScopedBrowserOperator(tmp_path, channel="chrome")
    # External URLs must be rejected immediately before browser launch
    with pytest.raises(PermissionError, match="Blocked external"):
        op.validate_local_target("https://example.com")

    res = op.run_fixture_workflow(
        html_file,
        actions=[
            {"action": "read_title"},
            {"action": "extract_text", "selector": "#hdr"},
            {"action": "fill", "selector": "#item-input", "value": "MILO_Q6_VERIFIED"},
            {"action": "click", "selector": "#submit-btn"},
            {"action": "extract_text", "selector": "#out"},
        ],
    )
    assert res["status"] == "COMPLETED"
    assert res["ephemeral_profile"] is True
    assert res["external_network_blocked"] is True
    assert res["final_title"] == "Q6 Scoped Fixture"
    assert res["extracted"]["#hdr"] == "Local Operator Form"
    assert res["extracted"]["#out"] == "SAVED:MILO_Q6_VERIFIED"

    # Verify smallest allowlisted operator intent in MiloChatService (0 AI tokens)
    chat = MiloChatService(
        workspace_root=tmp_path,
        state_provider=lambda: {"runner_health": {"state": "IDLE"}, "runner_control": {}, "milestones_by_state": {}, "pending_proposals": []},
        summary_provider=lambda _m: {},
        goal_submitter=lambda *_a: {},
    )
    r = chat.handle_user_message("inspect local html data/fixtures/q6_local_form.html", allow_ai=False)
    assert r["assistant_message"]["mode"] == "deterministic_scoped_browser"
    assert r["assistant_message"]["tokens_used"] == 0
    assert "Q6 Scoped Fixture" in r["assistant_message"]["content"]

    blk = chat.handle_user_message("browse local fixture https://example.com", allow_ai=False)
    assert blk["assistant_message"]["mode"] == "safety_refusal"
