from __future__ import annotations

import sys
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.coordinator import MiloCoordinator, SecurityViolationError
from core.self_dev.final_only_notifier import FinalOnlyNotifier


def test_final_only_notifier_suppresses_intermediate_and_dedups_terminal(tmp_path: Path) -> None:
    calls: list[int] = []

    def fake_sound() -> bool:
        calls.append(1)
        return True

    notifier = FinalOnlyNotifier(workspace_root=tmp_path, sound_fn=fake_sound)

    # Intermediate step must stay silent AND NOT mark terminal campaign alerted
    played_mid, reason_mid, _ = notifier.notify_mission_completed(
        "CAMP-1",
        {"step": 1},
        force_sound=True,
        is_terminal_mission=False,
    )
    assert played_mid is False
    assert reason_mid == "intermediate_mission_audio_suppressed"
    assert len(calls) == 0

    # First terminal call plays once
    played_1, reason_1, _ = notifier.notify_mission_completed(
        "CAMP-1",
        {"step": "final"},
        force_sound=True,
        is_terminal_mission=True,
    )
    assert played_1 is True
    assert reason_1 == "three_beeps_played"
    assert len(calls) == 1

    # Duplicate completion OR blocker for same campaign is silenced across restarts
    notifier2 = FinalOnlyNotifier(workspace_root=tmp_path, sound_fn=fake_sound)
    played_dup, reason_dup, _ = notifier2.notify_founder_blocker(
        "CAMP-1",
        "Duplicate blocker",
        "None",
        force_sound=True,
    )
    assert played_dup is False
    assert reason_dup.startswith("already_alerted:")
    assert len(calls) == 1


def test_coordinator_scoped_dispatch_boundary_positive_and_negative(tmp_path: Path) -> None:
    (tmp_path / "core").mkdir(parents=True, exist_ok=True)
    coord = MiloCoordinator(workspace_root=str(tmp_path))

    # Positive: safe requested action + workspace target_paths + read-only source snippet containing "$0.00 Spend" / "E:\MILO"
    safe_scoped = (
        "STRICT READ-ONLY CODE PROPOSAL.\nGoal: Add helper.\n\n"
        "Approved Target Source & Baseline Digests:\n"
        'sys_status = {"spend_usd": "$0.00"}\n# Blocked: touch E:\\MILO production\n'
    )
    coord.validate_safety(safe_scoped, target_paths=["core/helper.py"])

    # Negative 1: dangerous spend/external path in requested_action still blocked even with marker
    with pytest.raises(SecurityViolationError):
        coord.validate_safety(
            "charge card and touch E:\\MILO\\secret.txt\n\nApproved Target Source & Baseline Digests:\nclean",
            target_paths=["core/helper.py"],
        )

    # Negative 2: missing target_paths still scans full prompt
    with pytest.raises(SecurityViolationError):
        coord.validate_safety(safe_scoped, target_paths=None)
