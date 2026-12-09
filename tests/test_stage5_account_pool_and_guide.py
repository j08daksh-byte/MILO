from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from core.control_room.chat_service import MiloChatService
from core.economy.account_pool import AccountPoolRotator


def _make_chat(ws: Path) -> MiloChatService:
    return MiloChatService(
        ws,
        lambda: {"summary": {"ready_count": 0}},
        lambda _q=None: {"summary": {}},
        lambda *a, **k: {},
    )


def test_account_pool_auto_rotation_and_refill_recovery(tmp_path: Path) -> None:
    pool = AccountPoolRotator(tmp_path)
    pool.register_account(provider="gemini_cli", email_or_label="primary@gmail.com", priority=1)
    pool.register_account(provider="gemini_cli", email_or_label="backup@gmail.com", priority=2)

    sel1 = pool.select_best_account("gemini_cli", now_ts=1000.0)
    assert sel1["status"] == "ACCOUNT_SELECTED"
    assert sel1["account"]["email_or_label"] == "primary@gmail.com"

    # Primary hits 429 -> rotates immediately to backup@gmail.com
    rot = pool.mark_exhausted_and_rotate(
        provider="gemini_cli",
        email_or_label="primary@gmail.com",
        cooldown_seconds=600.0,
        now_ts=1000.0,
    )
    assert rot["status"] == "ROTATED_TO_NEXT_ACCOUNT"
    assert rot["next_account"]["email_or_label"] == "backup@gmail.com"

    # Backup also hits 429 -> all in cooldown -> beep triggered
    with patch("core.economy.account_pool.play_three_beeps_async", return_value=True) as mock_beep:
        rot2 = pool.mark_exhausted_and_rotate(
            provider="gemini_cli",
            email_or_label="backup@gmail.com",
            cooldown_seconds=300.0,
            now_ts=1050.0,
        )
    assert mock_beep.call_count == 1
    assert rot2["status"] == "ALL_ACCOUNTS_IN_COOLDOWN"
    assert rot2["beep_triggered"] is True

    # After 300s from 1050.0 -> backup recovers automatically at 1360.0
    sel2 = pool.select_best_account("gemini_cli", now_ts=1360.0)
    assert sel2["status"] == "ACCOUNT_SELECTED"
    assert sel2["account"]["email_or_label"] == "backup@gmail.com"


def test_chat_service_account_pool_and_companion_guide(tmp_path: Path) -> None:
    chat = _make_chat(tmp_path)

    _, m_add1, tok1, _ = chat._route_reply(
        "add model account gemini_cli: main@gmail.com",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert m_add1 == "deterministic_account_registered"
    assert tok1 == 0

    chat._route_reply("add model account gemini_cli: second@gmail.com", confirm_goal_submit=False, allow_ai=False)

    t_rot, m_rot, _, _ = chat._route_reply(
        "rotate account gemini_cli: main@gmail.com",
        confirm_goal_submit=False,
        allow_ai=False,
    )
    assert m_rot == "deterministic_account_rotated"
    assert "second@gmail.com" in t_rot

    t_pool, m_pool, _, st = chat._route_reply("account pool status", confirm_goal_submit=False, allow_ai=False)
    assert m_pool == "deterministic_account_pool_status"
    assert st["active_accounts"] == 1
    assert st["cooldown_accounts"] == 1

    t_guide, m_guide, tok_g, _ = chat._route_reply("guide me", confirm_goal_submit=False, allow_ai=False)
    assert m_guide == "deterministic_companion_guide"
    assert tok_g == 0
    assert "MILO Companion Guide" in t_guide
