from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.control_room.chat_service import MiloChatService
from core.operator.windows_app_tool import ScopedWindowsAppOperator


def test_windows_operator_permission_tiers_clipboard_and_deliverable_bridge(tmp_path: Path) -> None:
    op = ScopedWindowsAppOperator(tmp_path)

    # 1. Default SAFE tier allows notepad/calc, blocks chrome, hard-blocks regedit
    assert op.get_permission_tier() == "SAFE"
    assert op.launch_allowlisted_app("notepad.exe", dry_run=True)["status"] == "VALIDATED_DRY_RUN"
    with pytest.raises(PermissionError, match="not allowed in tier 'SAFE'"):
        op.launch_allowlisted_app("chrome.exe", dry_run=True)
    with pytest.raises(PermissionError, match="Hard-blocked"):
        op.launch_allowlisted_app("regedit.exe", dry_run=True)

    # 2. Explicit TRUSTED_JARVIS tier unlocks chrome/edge/code while still blocking regedit
    perm_file = tmp_path / "data" / "operator" / "jarvis_permissions.json"
    perm_file.parent.mkdir(parents=True, exist_ok=True)
    perm_file.write_text(json.dumps({"trusted_jarvis_enabled": True}), encoding="utf-8")
    assert op.get_permission_tier() == "TRUSTED_JARVIS"
    assert op.launch_allowlisted_app("chrome.exe", dry_run=True)["tier"] == "TRUSTED_JARVIS"
    with pytest.raises(PermissionError, match="Hard-blocked"):
        op.launch_allowlisted_app("regedit.exe", dry_run=True)

    # 3. Secret-blocking in clipboard & data/ deliverable confinement
    with pytest.raises(PermissionError, match="secret/token"):
        op.write_clipboard("ghp_1234567890abcdef1234567890abcdef1234")

    outside = tmp_path / "core_secret.txt"
    outside.write_text("hi", encoding="utf-8")
    with pytest.raises(PermissionError, match="inside data/"):
        op.copy_deliverable_to_clipboard(outside)

    # 4. Window listing returns valid structure
    wins = op.list_open_windows(limit=5)
    assert wins["status"] == "OK"
    assert isinstance(wins["windows"], list)


def test_chat_service_routes_jarvis_operator_intents_without_ai_tokens(tmp_path: Path, monkeypatch) -> None:
    svc = MiloChatService(tmp_path, lambda: {}, lambda _=None: {}, lambda *a, **k: {})

    monkeypatch.setattr(
        ScopedWindowsAppOperator,
        "list_open_windows",
        lambda self, limit=15: {"status": "OK", "count": 1, "windows": [{"process": "chrome", "pid": 1234, "title": "MILO"}]},
    )
    reply, mode, tok, _ = svc._route_reply("what windows are open?", confirm_goal_submit=False, allow_ai=False)
    assert mode == "deterministic_operator_windows"
    assert tok == 0
    assert "chrome" in reply

    monkeypatch.setattr(
        ScopedWindowsAppOperator,
        "write_clipboard",
        lambda self, txt: {"status": "COPIED", "length": len(txt), "preview": txt[:40]},
    )
    c_reply, c_mode, c_tok, _ = svc._route_reply("copy to clipboard: Hello Daksh", confirm_goal_submit=False, allow_ai=False)
    assert c_mode == "deterministic_operator_clipboard_write"
    assert c_tok == 0
    assert "11 chars" in c_reply

    monkeypatch.setattr(
        ScopedWindowsAppOperator,
        "launch_allowlisted_app",
        lambda self, exe, dry_run=False: {"status": "LAUNCHED", "app": exe, "tier": "SAFE", "pid": 4321},
    )
    a_reply, a_mode, a_tok, _ = svc._route_reply("open notepad", confirm_goal_submit=False, allow_ai=False)
    assert a_mode == "deterministic_operator_app_launch"
    assert a_tok == 0
    assert "notepad.exe" in a_reply
