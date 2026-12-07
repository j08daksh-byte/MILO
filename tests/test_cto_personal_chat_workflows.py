"""Acceptance coverage for CTO-authored local personal workflows (no model calls)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.assistant.models import ObjectiveStatus
from core.assistant.personal_objectives import PersonalObjectivesManager
from core.assistant.reminder_manager import ReminderManager
from core.control_room.chat_service import MiloChatService


def _chat(root: Path) -> MiloChatService:
    def forbidden(*args, **kwargs):
        raise AssertionError("Personal workflows must not submit development goals or call AI")

    return MiloChatService(
        workspace_root=root,
        state_provider=lambda: {},
        summary_provider=lambda _m: {},
        goal_submitter=forbidden,
        ai_responder=forbidden,
    )


def _send(chat: MiloChatService, text: str, **kwargs):
    msg = chat.handle_user_message(text, allow_ai=False, **kwargs)["assistant_message"]
    assert msg["tokens_used"] == 0
    return msg


def test_dated_task_complete_reopen_persists_and_updates_digest(tmp_path: Path):
    chat = _chat(tmp_path)
    local_zone = timezone(timedelta(hours=5, minutes=30))
    local_deadline = (datetime.now(local_zone) + timedelta(hours=1)).replace(microsecond=0)
    msg = _send(chat, f"add personal task Review account plan due {local_deadline.isoformat()}")
    assert msg["mode"] == "deterministic_personal_task_saved"
    oid = msg["metadata"]["objective_id"]
    obj = PersonalObjectivesManager(tmp_path).get_objective(oid)
    assert obj.title == "Review account plan"
    assert datetime.fromisoformat(obj.target_deadline) == local_deadline.astimezone(timezone.utc)
    assert obj.status == ObjectiveStatus.ACTIVE
    assert oid in _send(chat, "/digest")["content"]

    chat = _chat(tmp_path)
    assert _send(chat, f"complete personal task {oid}")["metadata"]["updated"] is True
    assert PersonalObjectivesManager(tmp_path).get_objective(oid).status == ObjectiveStatus.COMPLETED
    assert oid not in _send(chat, "/digest")["content"]
    assert _send(chat, f"complete personal task {oid}")["metadata"]["updated"] is False
    assert _send(chat, f"reopen personal task {oid}")["metadata"]["status"] == "active"
    assert PersonalObjectivesManager(tmp_path).get_objective(oid).status == ObjectiveStatus.ACTIVE
    assert oid in _send(chat, "/digest")["content"]


def test_timed_reminder_is_persisted_once_and_visible_without_delivery(tmp_path: Path):
    chat = _chat(tmp_path)
    when = (datetime.now(timezone.utc) + timedelta(minutes=30)).replace(microsecond=0)
    text = f"remind me to review notes at {when.isoformat()}"
    first = _send(chat, text)
    assert first["mode"] == "deterministic_personal_reminder_saved"
    rid = first["metadata"]["reminder_id"]
    assert first["metadata"]["created"] is True
    item = ReminderManager(tmp_path).get_reminder(rid)
    assert item.title == "review notes"
    assert datetime.fromisoformat(item.target_deadline) == when
    assert item.notified is False
    second = _send(_chat(tmp_path), text)
    assert second["metadata"]["reminder_id"] == rid
    assert second["metadata"]["created"] is False
    assert rid in _send(chat, "/digest")["content"]
    assert ReminderManager(tmp_path).get_reminder(rid).notified is False
    assert not (tmp_path / "data/personal_assistant/reminder_delivery_history.jsonl").exists()


def test_invalid_or_unsafe_workflows_do_not_mutate_or_fall_through(tmp_path: Path):
    chat = _chat(tmp_path)
    assert _send(chat, "remind me to call tomorrow", confirm_goal_submit=True)["mode"] == "deterministic_personal_input_required"
    assert _send(chat, "remind me to call at 2026-12-08T09:00", confirm_goal_submit=True)["mode"] == "deterministic_personal_input_required"
    assert _send(chat, "add personal task Review notes due not-a-date", confirm_goal_submit=True)["mode"] == "deterministic_personal_input_required"
    assert _send(chat, "complete personal task NO-SUCH-TASK")["mode"] == "deterministic_personal_task_not_found"
    assert _send(chat, "remind me to run powershell at 2026-12-08T09:00+05:30")["mode"] == "safety_refusal"
    assert PersonalObjectivesManager(tmp_path).list_objectives() == []
    assert not (tmp_path / "data/personal_assistant/objectives.json").exists()
    assert not (tmp_path / "data/personal_assistant/reminders.json").exists()


def test_plain_task_and_existing_briefing_are_preserved(tmp_path: Path):
    chat = _chat(tmp_path)
    msg = _send(chat, "add personal task Review notes")
    assert msg["mode"] == "deterministic_task_organizer"
    obj = PersonalObjectivesManager(tmp_path).get_objective(msg["metadata"]["objective_id"])
    assert obj.title == "Review notes"
    assert _send(chat, "show integrated briefing digest")["mode"] == "deterministic_integrated_digest"
