from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.self_dev.genuine_ai_executor import (
    ALLOWLISTED_OBJECTIVES,
    GenuineAIExecutor,
    ModelQuotaExhaustedError,
    UntrustedPromptRejectedError,
)

DEV_ROOT = Path(__file__).resolve().parent.parent


def _seed_ws(tmp_path: Path) -> Path:
    for rel_dir in ("core", "config"):
        shutil.copytree(DEV_ROOT / rel_dir, tmp_path / rel_dir)
    (tmp_path / "tests").mkdir(parents=True, exist_ok=True)
    ft = DEV_ROOT / "tests" / "test_frozen_milo_fix_001.py"
    if ft.exists():
        shutil.copy2(ft, tmp_path / "tests" / "test_frozen_milo_fix_001.py")
    if (DEV_ROOT / "pytest.ini").exists():
        shutil.copy2(DEV_ROOT / "pytest.ini", tmp_path / "pytest.ini")
    return tmp_path


def test_incomplete_implementation_and_broken_dependency_rejected(tmp_path: Path) -> None:
    ws = _seed_ws(tmp_path)
    ex = GenuineAIExecutor(workspace_root=ws, mock_provider=True, max_spend_usd=0.0)
    spec = ALLOWLISTED_OBJECTIVES["MILO-FIX-001"]

    # 1. Incomplete stub (pass / TODO / NotImplementedError) rejected
    bad_stub = {
        "core/assistant/reminder_manager.py": "    def stub_fn(self):\n        # TODO: implement\n        pass\n",
        "core/control_room/chat_service.py": "    def stub_chat(self):\n        raise NotImplementedError('later')\n",
        "tests/test_milo_fix_001_reminders.py": "def test_ok():\n    assert True\n",
    }
    eval_stub = ex.evaluate_generated_artifacts(objective_id="MILO-FIX-001", spec=spec, generated_files=bad_stub)
    assert eval_stub["passed"] is False
    assert any("stub_marker_comment" in x for x in eval_stub["incomplete_issues"])
    assert any("stub_empty_body" in x for x in eval_stub["incomplete_issues"])
    assert any("not_implemented_error" in x for x in eval_stub["incomplete_issues"])

    # 2. Broken local dependency import rejected
    bad_dep = {
        "core/assistant/reminder_manager.py": "from core.nonexistent_module import Ghost\ndef ok():\n    return 1\n",
        "core/control_room/chat_service.py": "def ok2():\n    return 2\n",
        "tests/test_milo_fix_001_reminders.py": "def test_ok():\n    assert True\n",
    }
    eval_dep = ex.evaluate_generated_artifacts(objective_id="MILO-FIX-001", spec=spec, generated_files=bad_dep)
    assert eval_dep["passed"] is False
    assert any("unresolved_local_import" in x and "core.nonexistent_module" in x for x in eval_dep["dependency_issues"])

    # 3. Staging refuses incomplete artifact cleanly without accepting model-only tests
    st_status, sb, _, st_info = ex._stage_and_verify_isolated_candidate(
        objective_id="MILO-FIX-001",
        task_id="TASK-BAD-STUB",
        spec=spec,
        generated_files=bad_stub,
    )
    assert st_status == "FAILED_VERIFICATION"
    assert st_info["staging_status"] == "REJECTED_INCOMPLETE_OR_BROKEN_ARTIFACT"
    assert sb["trusted_source_untouched"] is True
    assert st_info["promoted"] is False


def test_model_only_tests_blocked_and_misleading_claims_rejected(tmp_path: Path) -> None:
    ws = _seed_ws(tmp_path)
    ex = GenuineAIExecutor(workspace_root=ws, mock_provider=True, max_spend_usd=0.0)
    spec_no_frozen = {
        **ALLOWLISTED_OBJECTIVES["MILO-FIX-002"],
        "frozen_test_files": [],
        "trusted_regression_tests": [],
    }
    good_files = {
        "core/control_room/chat_service.py": "    def ok_helper(self):\n        return True\n",
        "tests/test_milo_fix_002_intent_grounding.py": "def test_model_only():\n    assert True\n",
    }
    st_status, sb, _, st_info = ex._stage_and_verify_isolated_candidate(
        objective_id="MILO-FIX-002",
        task_id="TASK-MODEL-ONLY",
        spec=spec_no_frozen,
        generated_files=good_files,
    )
    assert st_status == "FAILED_VERIFICATION"
    assert st_info["staging_status"] == "REJECTED_MODEL_TESTS_ONLY"

    # Reject misleading receipt claiming VERIFIED_SUCCESS without frozen acceptance / real sandbox
    ok, reason = GenuineAIExecutor.verify_receipt_truthfulness({
        "status": "VERIFIED_SUCCESS",
        "sandbox_results": {
            "exit_code": 0,
            "real_sandbox_verified": True,
            "trusted_source_untouched": True,
            "frozen_acceptance_verified": False,
        },
        "staging_info": {"promoted": False, "founder_approved": False},
    })
    assert ok is False
    assert "MISLEADING_CLAIM" in reason


def test_bounded_correction_requires_separate_auth_respects_holds_and_recovers(tmp_path: Path) -> None:
    ws = _seed_ws(tmp_path)
    ex = GenuineAIExecutor(workspace_root=ws, mock_provider=True, max_spend_usd=0.0)

    # First stage a real multi-file candidate cleanly
    rcpt = ex.execute_authorized_objective("MILO-FIX-001", "TASK-STAGE-FOR-CORR", "j08daksh-byte")
    assert rcpt.status == "VERIFIED_SUCCESS"
    staging_id = rcpt.staging_info["staging_id"]

    repair_diffs = {
        "core/assistant/reminder_manager.py": (
            "    def deduplicate_active_reminders(self) -> List[ReminderItem]:\n"
            "        seen = set()\n"
            "        out: List[ReminderItem] = []\n"
            "        for r in self._reminders.values():\n"
            "            if 'synthetic' in r.title.lower():\n"
            "                continue\n"
            "            k = (' '.join(r.title.lower().split()), r.target_deadline[:16])\n"
            "            if k not in seen:\n"
            "                seen.add(k)\n"
            "                out.append(r)\n"
            "        return out\n"
        )
    }

    # 1. Unauthorized correction rejected
    with pytest.raises(UntrustedPromptRejectedError, match="correction_authorized=True required"):
        ex.execute_authorized_correction(
            staging_id=staging_id,
            objective_id="MILO-FIX-001",
            repair_diffs=repair_diffs,
            correction_auth=None,
        )

    # 2. Hold on domain blocks correction cleanly
    res_file = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_file.parent.mkdir(parents=True, exist_ok=True)
    res_file.write_text(
        json.dumps({"HOLD-COMP": {"goal_key": "companion_reliability", "status": "UNCERTAIN_SPEND_HELD", "tokens": 5000}}),
        encoding="utf-8",
    )
    future = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    valid_corr_auth = {
        "correction_authorized": True,
        "founder_approved": True,
        "authorized_by": "j08daksh-byte",
        "max_correction_calls": 1,
        "max_spend_usd": 0.0,
        "auto_promote": False,
        "expires_at": future,
        "nonce": "corr_nonce_0123456789abcdef0123",
    }
    with pytest.raises(ModelQuotaExhaustedError, match="HALTED_USAGE_HOLD"):
        ex.execute_authorized_correction(
            staging_id=staging_id,
            objective_id="MILO-FIX-001",
            repair_diffs=repair_diffs,
            correction_auth=valid_corr_auth,
        )

    # 3. Clear test-only hold -> authorized bounded correction verifies in isolation without promoting
    res_file.write_text("{}", encoding="utf-8")
    corr_res = ex.execute_authorized_correction(
        staging_id=staging_id,
        objective_id="MILO-FIX-001",
        repair_diffs=repair_diffs,
        correction_auth=valid_corr_auth,
    )
    assert corr_res["status"] == "CORRECTION_VERIFIED"
    assert corr_res["trusted_source_untouched"] is True
    assert corr_res["promoted"] is False

    # 4. Reusing same correction nonce fails closed
    with pytest.raises(UntrustedPromptRejectedError, match="already been consumed"):
        ex.execute_authorized_correction(
            staging_id=staging_id,
            objective_id="MILO-FIX-001",
            repair_diffs=repair_diffs,
            correction_auth=valid_corr_auth,
        )


def test_corrupted_quota_ledger_and_reservations_fail_closed_preserving_files(tmp_path: Path) -> None:
    ws = _seed_ws(tmp_path)
    ex = GenuineAIExecutor(workspace_root=ws, mock_provider=False, max_spend_usd=0.0)

    # 1. Corrupted pilot_budget_reservations.json fails closed and is NOT overwritten
    res_file = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_file.parent.mkdir(parents=True, exist_ok=True)
    corrupt_bytes = "{corrupt-json-preserve-me"
    res_file.write_text(corrupt_bytes, encoding="utf-8")

    guard = ex._check_campaign_guardrails("MILO-FIX-001")
    assert guard is not None and guard[0] == "HALTED_QUOTA_LEDGER_CORRUPTED"
    with pytest.raises(ModelQuotaExhaustedError, match="HALTED_QUOTA_LEDGER_CORRUPTED"):
        ex._reserve_live_call_quota(
            reservation_key="K1",
            goal_key="companion_reliability",
            reserved_tokens=15000,
            provider="antigravity",
            model="gemini-4-hydrogen-medium",
        )
    assert res_file.read_text(encoding="utf-8") == corrupt_bytes

    # 2. Corrupted council_usage_ledger.jsonl fails closed
    res_file.write_text("{}", encoding="utf-8")
    ledger_file = ws / "data" / "council_usage_ledger.jsonl"
    ledger_file.write_text("{not-valid-jsonl\n", encoding="utf-8")
    guard2 = ex._check_campaign_guardrails("MILO-FIX-001")
    assert guard2 is not None and guard2[0] == "HALTED_QUOTA_LEDGER_CORRUPTED"

