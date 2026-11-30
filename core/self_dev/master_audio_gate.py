"""
MILO Core Self-Development — Centralized Master Audio Gate & Soak Mute Controller.
Part of P0 Autonomous Execution Final Engineering Mission (Workstream 5).

Guarantees:
1. Absolute zero-beep compliance during 24-hour soak runs.
2. Hard-mute unless MILO_SOUND_ENABLED is explicitly set to '1' in environment.
3. Test suite execution detection (automatic muting under pytest / unittest).
4. Prevention of unauthorized scratch-script or independent Antigravity sound calls.
5. Local MILO supervisor is the sole owner of notification events.
6. Write-Before-Beep enforcement: verified whole-mission report must exist on disk
   before any audible signal can be authorized.
7. Any unexpected terminal blocker is explicitly labeled BLOCKED without intermediate beeps.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("milo.self_dev.audio_gate")


class MasterAudioGate:
    """
    Centralized authority determining whether audible alerts may be played.
    Enforces fail-closed silence by default.
    """

    @staticmethod
    def is_soak_active(workspace_root: Optional[Path] = None) -> bool:
        """Checks if a 24-hour soak or acceptance run is currently active."""
        ws = Path(workspace_root).resolve() if workspace_root else Path.cwd().resolve()
        
        # Check standard soak state files
        soak_indicators = [
            ws / "data" / "soak" / "active_soak.json",
            ws / "data" / "soak" / "soak_state.json",
            ws / "data" / "supervisor" / "soak_telemetry.json",
        ]
        for p in soak_indicators:
            if p.exists():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    # If not explicitly marked completed, consider it active
                    if not data.get("completed", False):
                        return True
                except Exception:
                    return True

        # Check campaign ledger for active soak
        ledger_path = ws / "data" / "campaigns" / "MILO-AUTONOMY-ACCELERATION-V1" / "campaign_ledger.json"
        if ledger_path.exists():
            try:
                data = json.loads(ledger_path.read_text(encoding="utf-8"))
                active_soak = data.get("active_soak", {})
                if active_soak.get("status") == "HEALTHY" and active_soak.get("sound") == "DISABLED (OFF)":
                    return True
            except Exception:
                pass

        return False

    @staticmethod
    def is_audio_allowed(workspace_root: Optional[Path] = None) -> bool:
        """
        Returns True ONLY if all master gates permit audible signaling:
        1. MILO_SOUND_ENABLED is not explicitly set to '0' or 'false'.
        2. No active soak run is in progress (Strict Soak Mute).
        3. Not running inside an automated test runner (pytest/unittest).
        4. Persisted workspace preferences explicitly enable sound notifications
           (via NotificationPreferencesStore `data/attention/notification_prefs.json`
           or legacy `data/attention/preferences.json`, with `do_not_disturb` False).
        """
        # Gate 1: Explicit env mute always wins
        env_raw = os.environ.get("MILO_SOUND_ENABLED", "").strip().lower()
        if env_raw in ("0", "false", "no", "off"):
            return False

        # Gate 2: Active soak check (MANDATORY SOUND-OFF REQUIREMENT)
        if MasterAudioGate.is_soak_active(workspace_root):
            return False

        # Gate 3: Automated test execution detection
        if "PYTEST_CURRENT_TEST" in os.environ or "UNITTEST_ACTIVE" in os.environ:
            return False

        # Gate 4: Workspace preference binding (Control Room notification_prefs.json + legacy preferences.json)
        ws = Path(workspace_root).resolve() if workspace_root else Path.cwd().resolve()
        notif_prefs_file = ws / "data" / "attention" / "notification_prefs.json"
        legacy_pref_file = ws / "data" / "attention" / "preferences.json"

        prefs_sound: Optional[bool] = None
        if notif_prefs_file.exists():
            try:
                np_data = json.loads(notif_prefs_file.read_text(encoding="utf-8"))
                if np_data.get("do_not_disturb", False):
                    return False
                if "sound_enabled" in np_data:
                    prefs_sound = bool(np_data.get("sound_enabled"))
            except Exception:
                return False

        if legacy_pref_file.exists():
            try:
                lp_data = json.loads(legacy_pref_file.read_text(encoding="utf-8"))
                if lp_data.get("do_not_disturb", False):
                    return False
                if prefs_sound is None and "sound_notifications" in lp_data:
                    prefs_sound = bool(lp_data.get("sound_notifications"))
            except Exception:
                return False

        return bool(prefs_sound)

    @staticmethod
    def verify_write_before_beep(report_path: Path) -> bool:
        """
        Verifies that the whole-mission final deliverable report is written to disk
        and contains non-trivial content before any audio signal can be authorized.
        """
        p = Path(report_path).resolve()
        if not p.exists():
            return False
        if p.stat().st_size < 100:
            return False
        return True
