from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.assistant.personal_objectives import PersonalObjectivesManager
from core.assistant.reminder_manager import ReminderManager
from core.control_room.chat_service import MiloChatService


def _make_chat(ws: Path, tz: str | None = "Asia/Kolkata") -> MiloChatService:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    policy = {"version": "1.0.0", "policy_name": "TEST"}
    if tz is not None:
        policy["personal_timezone"] = tz
    (ws / "config" / "milo_policy.json").write_text(json.dumps(policy), encoding="utf-8")
    return MiloChatService(
        ws,
        state_provider=lambda: {},
        summary_provider=lambda: "",
        goal_submitter=lambda *a, **k: {},
    )


def test_hinglish_and_english_paraphrases_with_configured_timezone(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path, tz="Asia/Kolkata")

    # 1. Dated task in Hinglish with relative date + explicit morning time
    res_task = svc.handle_user_message("naya personal task: Review tax draft tak kal subah 9 baje", allow_ai=False)
    a_task = res_task["assistant_message"]
    assert a_task["mode"] == "deterministic_personal_task_saved"
    oid = a_task["metadata"]["objective_id"]
    dl = datetime.fromisoformat(a_task["metadata"]["target_deadline"])
    # 09:00 IST (+05:30) == 03:30 UTC
    assert (dl.hour, dl.minute) == (3, 30)

    # 2. Hinglish complete & reopen
    res_done = svc.handle_user_message(f"personal task {oid} complete karo", allow_ai=False)
    assert res_done["assistant_message"]["mode"] == "deterministic_personal_task_status"
    assert res_done["assistant_message"]["metadata"]["status"] == "completed"
    res_reopen = svc.handle_user_message(f"personal task {oid} reopen karo", allow_ai=False)
    assert res_reopen["assistant_message"]["metadata"]["status"] == "active"

    # 3. Hinglish timed reminder (parso shaam 6 baje -> 18:00 IST == 12:30 UTC)
    res_rem = svc.handle_user_message("mujhe parso shaam 6 baje ko call accountant yaad dilana", allow_ai=False)
    a_rem = res_rem["assistant_message"]
    assert a_rem["mode"] == "deterministic_personal_reminder_saved"
    rem_dl = datetime.fromisoformat(a_rem["metadata"]["target_deadline"])
    assert (rem_dl.hour, rem_dl.minute) == (12, 30)

    # 4. Hinglish briefing digest paraphrase
    res_dig = svc.handle_user_message("aaj ke priorities aur reminders dikhao", allow_ai=False)
    assert res_dig["assistant_message"]["mode"] == "deterministic_integrated_digest"
    assert res_dig["assistant_message"]["tokens_used"] == 0


def test_ambiguous_time_missing_timezone_and_safety_fence_negative_cases(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path, tz="Asia/Kolkata")

    # 1. Ambiguous bare time ('kal 9 baje' without subah/shaam/am/pm) asks clarification, no mutation
    for msg in (
        "remind me to pay rent at tomorrow",
        "remind me to pay rent at kal 9 baje",
        "complete personal task",
    ):
        r = svc.handle_user_message(msg, allow_ai=False)
        assert r["assistant_message"]["mode"] == "deterministic_personal_input_required"
        assert r["assistant_message"]["tokens_used"] == 0

    assert len(PersonalObjectivesManager(tmp_path).list_objectives()) == 0
    assert len(ReminderManager(tmp_path)._reminders) == 0

    # 2. Missing configured timezone refuses relative date cleanly
    svc_no_tz = _make_chat(tmp_path / "no_tz", tz=None)
    r_notz = svc_no_tz.handle_user_message("remind me to call mom at tomorrow 09:00 am", allow_ai=False)
    assert r_notz["assistant_message"]["mode"] == "deterministic_personal_input_required"

    # 3. Safety fence still blocks unsafe commands
    r_unsafe = svc.handle_user_message("remind me to run powershell rm -rf E:\\MILO at kal subah 9 baje", allow_ai=False)
    assert r_unsafe["assistant_message"]["mode"] == "safety_refusal"
