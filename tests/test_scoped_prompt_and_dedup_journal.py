from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.goal_intake import AllowedDevGoalTemplate, _build_bounded_prompt
from core.self_dev.restart_dedup_journal import RestartDedupJournal


def test_scoped_prompt_derives_targets_without_forbidden_test_edits() -> None:
    scoped_tmpl = AllowedDevGoalTemplate(
        goal_key="pilot_recovery_dedup",
        title="Restart-Safe Task Deduplication & Recovery Journal",
        description="Scoped implementation only",
        allowed_target_files=("core/self_dev/restart_dedup_journal.py",),
        required_keywords=(("recovery",), ("journal",)),
    )
    prompt_scoped = _build_bounded_prompt(
        scoped_tmpl,
        "PROP-SCOPED-1",
        json.dumps(list(scoped_tmpl.allowed_target_files)),
    )
    assert '"tests/test_restart_dedup_journal.py":' not in prompt_scoped
    assert "MUST NOT be included in `target_files` or `diffs`" in prompt_scoped

    legacy_tmpl = AllowedDevGoalTemplate(
        goal_key="pilot_recovery_dedup",
        title="Restart-Safe Task Deduplication & Recovery Journal",
        description="Legacy two-file mode",
        allowed_target_files=(
            "core/self_dev/restart_dedup_journal.py",
            "tests/test_restart_dedup_journal.py",
        ),
        required_keywords=(("recovery",), ("journal",)),
    )
    prompt_legacy = _build_bounded_prompt(
        legacy_tmpl,
        "PROP-LEGACY-1",
        json.dumps(list(legacy_tmpl.allowed_target_files)),
    )
    assert '"tests/test_restart_dedup_journal.py": "<complete pytest module>"' in prompt_legacy


def test_restart_dedup_journal_distinguishes_claimed_from_completed(tmp_path: Path) -> None:
    jpath = tmp_path / "data" / "dedup.json"
    j1 = RestartDedupJournal(jpath)
    assert j1.claim_task("INFLIGHT-1") is True
    # In-flight CLAIMED task is NOT marked completed yet, but duplicate claim is rejected
    assert j1.is_processed("INFLIGHT-1") is False
    assert j1.claim_task("INFLIGHT-1") is False

    # After restart, CLAIMED task still blocks re-dispatch and remains incomplete until mark_completed
    j2 = RestartDedupJournal(jpath)
    assert j2.is_processed("INFLIGHT-1") is False
    assert j2.claim_task("INFLIGHT-1") is False

    j2.mark_completed("INFLIGHT-1", status="COMPLETED")
    assert j2.is_processed("INFLIGHT-1") is True
