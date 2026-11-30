"""
MILO Audio Attention Notifier.
Provides non-blocking, audible 3-beep attention notifications for critical boundary events
(task completed, approval required, critical blocker/failure) on the founder's Windows desktop.

Enforces the single-beep-sequence-per-decision policy:
- Exactly ONE 3-beep sequence per actionable founder decision.
- Routine progress, intermediate milestone steps, subtask successes, and retries are silenced.
- Delivery state persists across runner restarts in data/attention/audio_alert_state.json.
- Pre-seeds from notification_inbox.jsonl to prevent replaying historical alerts.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("milo.self_dev.audio_notifier")

BEEP_COUNT = 3
BEEP_FREQUENCY_HZ = 1000
BEEP_DURATION_MS = 120
BEEP_INTERVAL_MS = 80


def _get_prefs_store(workspace_root: Optional[Path] = None):
    try:
        from core.control_room.preferences import NotificationPreferencesStore
        from core.paths import ACTIVE_WORKSPACE_ROOT, is_production_root
        ws = Path(workspace_root or ACTIVE_WORKSPACE_ROOT).resolve()
        if is_production_root(ws):
            dev_candidate = ws / "dev_workspaces" / "dev_M2_6"
            if dev_candidate.exists():
                ws = dev_candidate
        return NotificationPreferencesStore(ws)
    except Exception as e:
        logger.debug(f"Could not load NotificationPreferencesStore: {e}")
        return None


def is_sound_enabled(workspace_root: Optional[Path] = None) -> bool:
    """Return True if sound notifications are enabled in founder preferences. Default is False (OFF)."""
    store = _get_prefs_store(workspace_root)
    if store is None:
        return False
    try:
        prefs = store.get_preferences()
        if prefs.get("do_not_disturb", False):
            return False
        return bool(prefs.get("sound_enabled", False))
    except Exception:
        return False


def set_sound_enabled(enabled: bool, workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Toggle or set sound notifications preference."""
    store = _get_prefs_store(workspace_root)
    if store is None:
        return {"sound_enabled": enabled}
    return store.update_preferences({"sound_enabled": bool(enabled)})


def should_play_sound_for_category(category: Optional[str], workspace_root: Optional[Path] = None) -> bool:
    """Check if the given attention category is configured to play audible beeps."""
    if not is_sound_enabled(workspace_root):
        return False
    if not category:
        return True
    cat = str(category).strip().upper()
    store = _get_prefs_store(workspace_root)
    prefs = store.get_preferences() if store else {}
    if prefs.get("do_not_disturb", False):
        return False

    if cat == "MILESTONE_COMPLETED":
        return bool(prefs.get("task_completed", True))
    elif cat == "APPROVAL_REQUIRED":
        return bool(prefs.get("approval_required", True))
    elif cat in ("TASK_BLOCKED", "TASK_FAILED", "SECURITY_WARNING", "QUOTA_EXHAUSTED"):
        return bool(prefs.get("critical_errors", True))
    elif cat in ("ROUTINE_PROGRESS", "MISSION_BRIEFING"):
        return bool(prefs.get("routine_progress", False))
    return False


def extract_parent_mission_id(milestone_id: str, subtask_id: Optional[str] = None) -> str:
    """
    Extract canonical parent mission identifier from milestone / subtask strings.
    Strips operational prefixes (PATCH:, STAGE-, PROP-) and step-suffix shards (-01, -02, -LIVE).
    """
    if not milestone_id:
        return "UNKNOWN_MISSION"

    mid = str(milestone_id).strip()

    # Strip any embedded :subtask segment if present
    if ":" in mid:
        parts = mid.split(":")
        if parts[0].upper() in ("PATCH", "PROP", "STAGE", "MILESTONE"):
            mid = ":".join(parts[1:])
        else:
            mid = parts[0]

    # Iteratively strip known operational prefixes
    while True:
        original = mid
        for prefix in ("PATCH:", "STAGE-", "PROP-", "STAGE:", "PROP:"):
            if mid.upper().startswith(prefix):
                mid = mid[len(prefix):].strip()
        if mid == original:
            break

    # Strip trailing step / shard suffixes like -01, -02, -LIVE, -FINAL
    mid = re.sub(r'-(?:LIVE|FINAL|STAGE\d+|0[1-9]|[1-9][0-9])$', '', mid, flags=re.IGNORECASE)

    return mid.strip() or "UNKNOWN_MISSION"


def classify_actionable_sound_state(
    category: str,
    reason: str = "",
    required_action: str = "",
    milestone_id: str = "",
    subtask_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """
    Classify an attention event into an actionable sound state:
    - 'APPROVAL_REQUIRED': Founder authorization/approval gate required
    - 'CRITICAL_BLOCKER': Terminal error, unrecoverable quota exhaustion, security denial
    - 'DELIVERABLE_REVIEW': Final deliverable / site build ready for founder review
    - None: Silenced (routine progress, briefings, retryable failures, intermediate milestones, routine checks)
    """
    cat = str(category).strip().upper()
    mid = str(milestone_id).strip()
    mid_upper = mid.upper()
    text = f"{reason} {required_action}".lower()

    # 1. Silenced categories
    if cat in ("ROUTINE_PROGRESS", "MISSION_BRIEFING"):
        return None

    # 2. Actionable Approval
    if cat == "APPROVAL_REQUIRED":
        return "APPROVAL_REQUIRED"

    # 3. Security Warning is always a critical blocker
    if cat == "SECURITY_WARNING":
        return "CRITICAL_BLOCKER"

    # 4. Quota Exhausted is a blocker when the runner/model is halted
    if cat == "QUOTA_EXHAUSTED":
        return "CRITICAL_BLOCKER"

    # 5. Task Blocked
    if cat == "TASK_BLOCKED":
        return "CRITICAL_BLOCKER"

    # 6. Task Failed: Silence retryable/non-terminal failures; alert on terminal blockers
    if cat == "TASK_FAILED":
        if metadata and metadata.get("retry_scheduled"):
            return None
        if "attempt 1 of" in text or "retrying" in text or "retryable" in text:
            return None
        # False failure where exit code was 0
        if "passed, exit_code=0" in text or "cleanly with status=passed" in text:
            return None
        return "CRITICAL_BLOCKER"

    # 7. Milestone Completed: Silence routine checks & intermediate milestones; alert on final deliverable review
    if cat == "MILESTONE_COMPLETED":
        # Check routine checks:
        routine_markers = (
            "DETERMINISTIC_VERIFY", "TEST_ONLY", "PROBE", "HEALTH_CHECK",
            "HARMLESS", "UNATTENDED-VERIFY", "ACCEPT-01", "PAUSE-02"
        )
        if any(rm in mid_upper for rm in routine_markers):
            return None

        # Check intermediate numbered milestones (e.g. MS-...-01, MS-...-02, MS-...-03)
        # unless explicitly marked LIVE or FINAL
        if re.search(r'-(?:0[1-9]|[1-9][0-9])$', mid_upper) and not any(k in mid_upper for k in ("-LIVE", "-FINAL")):
            return None

        # Final deliverable indicators
        final_markers = (
            "preview active", "preview ready", "site-", "review local preview",
            "autonomous development loop completed", "final deliverable",
            "-live", "-final", "step-6", "founder review", "deliverable ready"
        )
        if any(fm in text or fm in mid_upper.lower() for fm in final_markers):
            return "DELIVERABLE_REVIEW"

        # Standalone deliverable completion
        if "review" in text and ("founder" in text or "artifacts" in text or "preview" in text):
            return "DELIVERABLE_REVIEW"

        return None

    return None


class AudioAlertDeliveryTracker:
    """
    Durable cross-process tracker for audible attention alert delivery.
    Enforces the single-beep-sequence-per-decision policy:
    - Exactly ONE 3-beep sequence per actionable decision (parent_mission_id:actionable_state).
    - Silences intermediate progress, subtask completions, retries, and routine checks.
    - Persists played decisions across runner restarts in data/attention/audio_alert_state.json.
    - Pre-seeds from existing notification_inbox.jsonl on initialization.
    """

    extract_parent_mission_id = staticmethod(extract_parent_mission_id)
    classify_actionable_sound_state = staticmethod(classify_actionable_sound_state)

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        state_path: Optional[Path] = None,
        inbox_path: Optional[Path] = None,
    ):
        try:
            from core.paths import ACTIVE_WORKSPACE_ROOT
            default_ws = Path(ACTIVE_WORKSPACE_ROOT).resolve()
        except Exception:
            default_ws = Path.cwd().resolve()
        self.workspace_root = Path(workspace_root).resolve() if workspace_root else default_ws
        attn_dir = self.workspace_root / "data" / "attention"
        self.state_path = Path(state_path).resolve() if state_path else (attn_dir / "audio_alert_state.json")
        self.lock_path = self.state_path.with_suffix(".lock")
        self.inbox_path = Path(inbox_path).resolve() if inbox_path else (attn_dir / "notification_inbox.jsonl")
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._seed_from_inbox_if_needed()

    def _load_state(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            return {"updated_at": datetime.now(timezone.utc).isoformat(), "alerts": {}}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
            return {"updated_at": datetime.now(timezone.utc).isoformat(), "alerts": {}}
        except Exception as ex:
            logger.warning(f"Failed loading audio alert state '{self.state_path}': {ex}")
            return {"updated_at": datetime.now(timezone.utc).isoformat(), "alerts": {}}

    def _save_state(self, state: Dict[str, Any]) -> None:
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.state_path.parent, prefix=".audio_alert_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.state_path)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    def _seed_from_inbox_if_needed(self) -> None:
        if self.state_path.exists():
            return
        alerts: Dict[str, Any] = {}
        if self.inbox_path.exists():
            try:
                for line in self.inbox_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if not rec.get("audio_alert_triggered"):
                        continue
                    mid = rec.get("milestone_id", "")
                    sid = rec.get("subtask_id")
                    cat = rec.get("category", "")
                    parent_mid = extract_parent_mission_id(mid, sid)
                    act_state = classify_actionable_sound_state(
                        category=cat,
                        reason=rec.get("reason", ""),
                        required_action=rec.get("required_action", ""),
                        milestone_id=mid,
                        subtask_id=sid,
                    )
                    if not act_state:
                        act_state = cat
                    decision_key = f"{parent_mid}:{act_state}"
                    alerts[decision_key] = {
                        "parent_mission_id": parent_mid,
                        "actionable_state": act_state,
                        "item_id": rec.get("item_id", ""),
                        "category": cat,
                        "played_at": rec.get("created_at", datetime.now(timezone.utc).isoformat()),
                        "play_count": 1,
                        "seeded_from_inbox": True,
                    }
            except Exception as ex:
                logger.warning(f"Error seeding audio alert state from inbox: {ex}")

        from .gate import cross_process_file_lock
        with cross_process_file_lock(self.lock_path):
            if not self.state_path.exists():
                initial_state = {
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "alerts": alerts,
                }
                try:
                    self._save_state(initial_state)
                except Exception as save_err:
                    logger.warning(f"Failed to persist seeded audio alert state: {save_err}")

    def should_play_alert(
        self,
        item: Any,
        workspace_root: Optional[Path] = None,
        force: bool = False,
    ) -> Tuple[bool, str, Optional[str]]:
        """
        Evaluate if an attention item should play audible beeps.
        Returns: (should_play_bool, reason_string, decision_key_or_none)
        """
        if force:
            return True, "forced", None

        ws = workspace_root or self.workspace_root
        if not is_sound_enabled(ws):
            return False, "sound_disabled_in_preferences", None

        cat_val = getattr(item.category, "value", str(item.category))
        if not should_play_sound_for_category(cat_val, ws):
            return False, f"category_{cat_val}_disabled_in_preferences", None

        reason = getattr(item, "reason", "")
        required_action = getattr(item, "required_action", "")
        milestone_id = getattr(item, "milestone_id", "")
        subtask_id = getattr(item, "subtask_id", None)

        actionable_state = classify_actionable_sound_state(
            category=cat_val,
            reason=reason,
            required_action=required_action,
            milestone_id=milestone_id,
            subtask_id=subtask_id,
        )
        if actionable_state is None:
            return False, f"silenced_intermediate_or_routine_event:{cat_val}", None

        parent_mission_id = extract_parent_mission_id(milestone_id, subtask_id)
        decision_key = f"{parent_mission_id}:{actionable_state}"

        from .gate import cross_process_file_lock
        with cross_process_file_lock(self.lock_path):
            state = self._load_state()
            alerts = state.get("alerts", {})
            if decision_key in alerts:
                return False, f"already_alerted_for_decision:{decision_key}", decision_key

        return True, "eligible_actionable_sound", decision_key

    def record_alert_played(
        self,
        decision_key: str,
        item_id: str,
        category: str,
        parent_mission_id: str,
    ) -> None:
        """Record that an alert has been played for a decision key."""
        from .gate import cross_process_file_lock
        with cross_process_file_lock(self.lock_path):
            state = self._load_state()
            alerts = state.setdefault("alerts", {})
            existing = alerts.get(decision_key, {})
            alerts[decision_key] = {
                "parent_mission_id": parent_mission_id,
                "item_id": item_id,
                "category": category,
                "played_at": datetime.now(timezone.utc).isoformat(),
                "play_count": int(existing.get("play_count", 0)) + 1,
            }
            self._save_state(state)

    def clear_decision(
        self,
        parent_mission_id: str,
        actionable_state: Optional[str] = None,
    ) -> int:
        """Clear decision tracking for a resolved mission, allowing future decisions to alert."""
        from .gate import cross_process_file_lock
        cleared = 0
        with cross_process_file_lock(self.lock_path):
            state = self._load_state()
            alerts = state.get("alerts", {})
            to_remove = []
            target_key = f"{parent_mission_id}:{actionable_state}" if actionable_state else None
            for k, val in list(alerts.items()):
                if target_key and k == target_key:
                    to_remove.append(k)
                elif not actionable_state and (
                    k.startswith(f"{parent_mission_id}:")
                    or val.get("parent_mission_id") == parent_mission_id
                ):
                    to_remove.append(k)
            for k in to_remove:
                del alerts[k]
                cleared += 1
            if cleared:
                self._save_state(state)
        return cleared

    def get_alerts(self) -> Dict[str, Any]:
        from .gate import cross_process_file_lock
        with cross_process_file_lock(self.lock_path):
            state = self._load_state()
            return state.get("alerts", {})


_audio_tracker_instance: Optional[AudioAlertDeliveryTracker] = None
_tracker_lock = threading.Lock()


def get_audio_tracker(workspace_root: Optional[Path] = None) -> AudioAlertDeliveryTracker:
    global _audio_tracker_instance
    with _tracker_lock:
        if workspace_root is not None:
            ws_path = Path(workspace_root).resolve()
            if _audio_tracker_instance is None or _audio_tracker_instance.workspace_root != ws_path:
                _audio_tracker_instance = AudioAlertDeliveryTracker(workspace_root=ws_path)
            return _audio_tracker_instance
        if _audio_tracker_instance is None:
            _audio_tracker_instance = AudioAlertDeliveryTracker()
        return _audio_tracker_instance


def reset_audio_tracker() -> None:
    global _audio_tracker_instance
    with _tracker_lock:
        _audio_tracker_instance = None


def play_three_beeps_sync(
    frequency: int = BEEP_FREQUENCY_HZ,
    duration_ms: int = BEEP_DURATION_MS,
    interval_ms: int = BEEP_INTERVAL_MS,
    count: int = BEEP_COUNT,
    workspace_root: Optional[Path] = None,
) -> bool:
    """
    Play exactly `count` short audible beeps synchronously.
    Uses winsound.Beep if available on Windows, with PowerShell console beep fallback.
    STRICT SOAK REQUIREMENT: Hard-muted if soak active or MILO_SOUND_ENABLED != 1.
    """
    try:
        from .master_audio_gate import MasterAudioGate
        if not MasterAudioGate.is_audio_allowed(workspace_root):
            logger.debug("play_three_beeps_sync suppressed by MasterAudioGate (sound OFF / soak active).")
            return False
    except Exception:
        return False

    # Primary Windows method: winsound.Beep
    if sys.platform == "win32":
        try:
            import winsound
            for i in range(count):
                winsound.Beep(frequency, duration_ms)
                if i < count - 1:
                    time.sleep(interval_ms / 1000.0)
            return True
        except Exception as ws_err:
            logger.debug(f"winsound.Beep failed, trying Win32 kernel32 fallback: {ws_err}")

        # Secondary Windows method: pure in-process ctypes Win32 kernel32.Beep
        # Guaranteed zero-popup, zero-console, zero-PowerShell execution
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            for i in range(count):
                kernel32.Beep(ctypes.c_uint32(frequency), ctypes.c_uint32(duration_ms))
                if i < count - 1:
                    time.sleep(interval_ms / 1000.0)
            return True
        except Exception as ct_err:
            logger.debug(f"kernel32.Beep failed: {ct_err}")

    # Fallback 2: Terminal bell
    try:
        for i in range(count):
            sys.stdout.write("\a")
            sys.stdout.flush()
            if i < count - 1:
                time.sleep(interval_ms / 1000.0)
        return True
    except Exception:
        return False


def play_three_beeps_async(
    category: Optional[str] = None,
    workspace_root: Optional[Path] = None,
    force: bool = False,
) -> bool:
    """
    Play 3 beeps in a detached daemon thread respecting MasterAudioGate and workspace binding.
    Returns True when playback thread was scheduled, False when gated/disabled.
    """
    if not force and not should_play_sound_for_category(category, workspace_root):
        return False
    try:
        from .master_audio_gate import MasterAudioGate
        if not MasterAudioGate.is_audio_allowed(workspace_root):
            return False
    except Exception:
        return False

    def _worker():
        try:
            play_three_beeps_sync(workspace_root=workspace_root)
        except Exception as e:
            logger.warning(f"Audio notification thread error: {e}")

    t = threading.Thread(target=_worker, name="milo-audio-beep", daemon=True)
    t.start()
    return True


def test_sound(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Play 3 beeps honoring workspace preference and MasterAudioGate binding."""
    success = play_three_beeps_sync(workspace_root=workspace_root)
    enabled = is_sound_enabled(workspace_root)
    return {
        "status": "SUCCESS" if success else "GATED_OR_UNAVAILABLE",
        "sound_enabled": enabled,
        "beeps_played": BEEP_COUNT if success else 0,
        "frequency_hz": BEEP_FREQUENCY_HZ,
        "duration_ms": BEEP_DURATION_MS,
    }
