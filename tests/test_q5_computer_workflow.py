from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.control_room.chat_service import MiloChatService
from core.operator.browser_tool import ScopedBrowserOperator
from core.operator.windows_app_tool import ScopedWindowsAppOperator


def _make_chat(ws: Path) -> MiloChatService:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "milo_policy.json").write_text(
        json.dumps({"version": "1.0.0", "personal_timezone": "Asia/Kolkata"}),
        encoding="utf-8",
    )
    return MiloChatService(
        ws,
        state_provider=lambda: {},
        summary_provider=lambda: "",
        goal_submitter=lambda *a, **k: {},
    )


def test_consolidated_computer_workflow_preview_confirm_and_containment(tmp_path: Path, monkeypatch) -> None:
    svc = _make_chat(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "q5_budget.md").write_text("# Q5 Budget\nLocal solar audit budget is $0.00.\n", encoding="utf-8")
    (docs / "notes.txt").write_text("Solar audit checklist item 1.\n", encoding="utf-8")

    monkeypatch.setattr(
        ScopedBrowserOperator,
        "run_fixture_workflow",
        lambda self, target_spec, actions=None: {
            "channel": "playwright_local_fixture",
            "target_url": f"file:///{target_spec}",
            "title": "Solar Fixture",
            "extracted": {"body": "Fixture status: READY"},
        },
    )
    monkeypatch.setattr(
        ScopedWindowsAppOperator,
        "inspect_and_append_document",
        lambda self, target_spec, append_line=None: {
            "app": "notepad_uia",
            "window_title": "scratch.txt - Notepad",
            "before_text": "UIA note: verified local fixture.",
        },
    )

    cmd = (
        "consolidate computer workflow from docs for solar "
        "html data/site_builds/fixture.html txt data/scratch.txt "
        "into data/reports/q5_consolidated.md"
    )

    # 1. Preview without confirmation does NOT write
    prev = svc.handle_user_message(cmd, confirm_goal_submit=False, allow_ai=False)
    a_prev = prev["assistant_message"]
    assert a_prev["mode"] == "deterministic_computer_workflow_preview"
    assert a_prev["metadata"]["written"] is False
    assert not (tmp_path / "data" / "reports" / "q5_consolidated.md").exists()

    # 2. Confirmed execution writes consolidated Markdown report
    done = svc.handle_user_message(cmd, confirm_goal_submit=True, allow_ai=False)
    a_done = done["assistant_message"]
    assert a_done["mode"] == "deterministic_computer_workflow_completed"
    assert a_done["metadata"]["written"] is True
    out_md = (tmp_path / "data" / "reports" / "q5_consolidated.md").read_text(encoding="utf-8")
    assert "Consolidated Computer Workflow Report: solar" in out_md
    assert "Solar Fixture" in out_md
    assert "scratch.txt - Notepad" in out_md

    # 3. Path traversal / containment refusal
    bad = svc.handle_user_message(
        "consolidate computer workflow from docs for solar into ../escape.md",
        confirm_goal_submit=True,
        allow_ai=False,
    )
    assert bad["assistant_message"]["mode"] == "safety_refusal"
    assert bad["assistant_message"]["metadata"].get("written", False) is False
