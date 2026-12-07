"""
MILO Final-Only Notification System.

Provides a single local, MILO-owned audible and durable notification mechanism
strictly enforcing the final-only three-beep policy:

Invariants:
1. NO BEEPS during intermediate steps, tests, retries, polling, or individual milestones.
2. EXACTLY THREE BEEPS once after an entire assigned mission reaches verified completion.
3. EXACTLY THREE BEEPS once for an unavoidable critical blocker requiring founder intervention.
4. WRITE-BEFORE-BEEP: The complete final report / blocker evidence is durably persisted
   and fsynced to disk BEFORE audio emission is attempted.
5. DEDUPLICATION: Played alert keys are durably tracked in data/attention/audio_alert_state.json
   to guarantee zero duplicate beeps across restarts, repeated receipts, or multiple agents.
6. ZERO POPUPS: Emits audio purely via in-process Win32 API calls (winsound.Beep / kernel32.Beep);
   never spawns PowerShell, CMD, or console windows.
7. SOUND ON/OFF COMPLIANCE: If sound is disabled in preferences (e.g. during soak tests),
   no audio is played, but durable records are safely persisted.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
import struct
import sys
import tempfile
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger("milo.self_dev.final_only_notifier")

BEEP_COUNT = 3
BEEP_FREQUENCY_HZ = 1000
BEEP_DURATION_MS = 120
BEEP_INTERVAL_MS = 80


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def _build_three_beep_wav_bytes(
    frequency: int = BEEP_FREQUENCY_HZ,
    duration_ms: int = BEEP_DURATION_MS,
    interval_ms: int = BEEP_INTERVAL_MS,
    count: int = BEEP_COUNT,
    sample_rate: int = 22050,
    amplitude: int = 14000,
) -> bytes:
    """Build an in-memory 16-bit mono PCM WAV buffer containing `count` clean tones."""
    tone_samples = max(1, int(sample_rate * (duration_ms / 1000.0)))
    gap_samples = max(0, int(sample_rate * (interval_ms / 1000.0)))
    fade_samples = min(max(1, int(sample_rate * 0.005)), tone_samples // 4)
    silence = b"\x00\x00" * gap_samples

    pcm = bytearray()
    for idx in range(max(1, count)):
        for i in range(tone_samples):
            env = 1.0
            if i < fade_samples:
                env = i / fade_samples
            elif i >= (tone_samples - fade_samples):
                env = (tone_samples - 1 - i) / fade_samples
            sample = int(amplitude * env * math.sin(2.0 * math.pi * frequency * (i / sample_rate)))
            pcm.extend(struct.pack("<h", max(-32767, min(32767, sample))))
        if idx < count - 1 and gap_samples > 0:
            pcm.extend(silence)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


def _has_windows_audio_output_device() -> Optional[bool]:
    """Query winmm waveOutGetNumDevs() to detect whether an audio output endpoint exists."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return int(ctypes.windll.winmm.waveOutGetNumDevs()) > 0
    except Exception:
        return None


def play_windowless_three_beeps(
    frequency: int = BEEP_FREQUENCY_HZ,
    duration_ms: int = BEEP_DURATION_MS,
    interval_ms: int = BEEP_INTERVAL_MS,
    count: int = BEEP_COUNT,
    workspace_root: Optional[Path] = None,
) -> bool:
    """
    Play exactly `count` short audible beeps synchronously using in-process Win32 PCM audio.
    Routes through the active Windows audio endpoint (Audiosrv / PlaySound SND_MEMORY)
    with zero console popups, zero CMD windows, and zero PowerShell invocations.
    STRICT SOAK REQUIREMENT: Hard-muted if soak active or preferences/gate disallow audio.
    """
    from .master_audio_gate import MasterAudioGate
    if not MasterAudioGate.is_audio_allowed(workspace_root):
        logger.debug("play_windowless_three_beeps suppressed by MasterAudioGate (sound OFF / soak active).")
        return False

    if sys.platform == "win32":
        if _has_windows_audio_output_device() is False:
            logger.info("No Windows audio output endpoint detected (waveOutGetNumDevs == 0); using durable fallback.")
            return False

        # Method 1: In-memory PCM WAV via Windows multimedia endpoint (Audiosrv -> active speaker/BT)
        try:
            import winsound
            wav_bytes = _build_three_beep_wav_bytes(
                frequency=frequency,
                duration_ms=duration_ms,
                interval_ms=interval_ms,
                count=count,
            )
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            return True
        except Exception as ps_err:
            logger.debug(f"winsound.PlaySound(SND_MEMORY) failed, trying Beep fallback: {ps_err}")

        # Method 2: Legacy winsound.Beep
        try:
            import winsound
            for i in range(count):
                winsound.Beep(frequency, duration_ms)
                if i < count - 1:
                    time.sleep(interval_ms / 1000.0)
            return True
        except Exception as ws_err:
            logger.debug(f"winsound.Beep failed, trying kernel32 fallback: {ws_err}")

        # Method 3: Direct Win32 kernel32.Beep via ctypes
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            for i in range(count):
                if not kernel32.Beep(ctypes.c_uint32(frequency), ctypes.c_uint32(duration_ms)):
                    return False
                if i < count - 1:
                    time.sleep(interval_ms / 1000.0)
            return True
        except Exception as ct_err:
            logger.debug(f"ctypes kernel32.Beep failed: {ct_err}")
            return False

    # Fallback on POSIX/other
    try:
        for i in range(count):
            sys.stdout.write("\a")
            sys.stdout.flush()
            if i < count - 1:
                time.sleep(interval_ms / 1000.0)
        return True
    except Exception:
        return False


class FinalOnlyNotifier:
    """
    MILO-owned final-only notification manager.
    Enforces Write-Before-Beep, decision-level deduplication, and windowless execution.
    """

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        sound_fn: Optional[Callable[[], bool]] = None,
    ):
        try:
            from core.paths import ACTIVE_WORKSPACE_ROOT
            default_ws = Path(ACTIVE_WORKSPACE_ROOT).resolve()
        except Exception:
            default_ws = Path.cwd().resolve()

        self.workspace_root = Path(workspace_root).resolve() if workspace_root else default_ws
        self.attention_dir = self.workspace_root / "data" / "attention"
        self.attention_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.attention_dir / "audio_alert_state.json"
        self.lock_path = self.state_path.with_suffix(".lock")
        self.inbox_path = self.attention_dir / "notification_inbox.jsonl"
        self.reports_dir = self.attention_dir / "final_reports"
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self._sound_fn = sound_fn or (lambda: play_windowless_three_beeps(workspace_root=self.workspace_root))

    def _is_sound_enabled(self) -> bool:
        """Check if sound notifications are enabled in preferences."""
        try:
            from .audio_notifier import is_sound_enabled
            return is_sound_enabled(self.workspace_root)
        except Exception:
            return False

    def _load_state(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            return {"updated_at": datetime.now(timezone.utc).isoformat(), "alerts": {}}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {"updated_at": datetime.now(timezone.utc).isoformat(), "alerts": {}}

    def _save_state(self, state: Dict[str, Any]) -> None:
        from .gate import cross_process_file_lock
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        with cross_process_file_lock(self.lock_path):
            _atomic_write_json(self.state_path, state)

    def is_decision_alerted(self, decision_key: str) -> bool:
        """Return True if an audible alert was already claimed/played for this decision key."""
        from .gate import cross_process_file_lock
        with cross_process_file_lock(self.lock_path):
            state = self._load_state()
            alerts = state.get("alerts", {})
            if decision_key in alerts:
                return True
            base = decision_key.split(":", 1)[0]
            return f"{base}:FINAL_TERMINAL" in alerts

    def _claim_and_emit_terminal(
        self,
        *,
        clean_mission_id: str,
        actionable_state: str,
        record: Dict[str, Any],
        force_sound: bool,
        is_terminal_mission: bool,
        extra_meta: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """Atomically claim one terminal notification under cross-process lock before playback."""
        from .gate import cross_process_file_lock

        campaign_key = f"{clean_mission_id}:FINAL_TERMINAL"
        now_iso = datetime.now(timezone.utc).isoformat()
        suppress_intermediate = (not is_terminal_mission) or (
            os.environ.get("MILO_SUPPRESS_INTERMEDIATE_AUDIO", "").strip() == "1"
        )
        if suppress_intermediate:
            record["audio_alert_triggered"] = False
            # Do NOT mark terminal campaign delivered when intermediate notification is suppressed
            return False, "intermediate_mission_audio_suppressed", record

        with cross_process_file_lock(self.lock_path):
            state = self._load_state()
            alerts = state.setdefault("alerts", {})
            if (
                campaign_key in alerts
                or f"{clean_mission_id}:FINAL_COMPLETION" in alerts
                or f"{clean_mission_id}:CRITICAL_BLOCKER" in alerts
            ):
                logger.info(f"Terminal alert for campaign '{clean_mission_id}' already claimed/played. Silencing duplicate.")
                return False, f"already_alerted:{campaign_key}", {}

            should_play = force_sound or self._is_sound_enabled()
            alerts[campaign_key] = {
                "mission_id": clean_mission_id,
                "actionable_state": actionable_state,
                "status": "CLAIMED_IN_FLIGHT" if should_play else "DURABLE_ONLY_SOUND_DISABLED",
                "claimed_at": now_iso,
                "play_count": 0,
                "sound_played": False,
                **(extra_meta or {}),
            }
            _atomic_write_json(self.state_path, {**state, "updated_at": now_iso})

        sound_played = False
        reason = "sound_disabled_in_preferences"
        final_status = "DURABLE_ONLY_SOUND_DISABLED"
        if should_play:
            try:
                sound_played = bool(self._sound_fn())
                reason = "three_beeps_played" if sound_played else "sound_fn_returned_false"
                final_status = "PLAYED" if sound_played else "UNCERTAIN_OR_FAILED"
            except Exception as snd_err:
                logger.warning(f"Error during audio beep playback: {snd_err}")
                reason = f"sound_error:{snd_err}"
                final_status = "UNCERTAIN_OR_FAILED"

        record["audio_alert_triggered"] = sound_played
        with cross_process_file_lock(self.lock_path):
            state2 = self._load_state()
            entry = dict(state2.setdefault("alerts", {}).get(campaign_key) or {})
            entry.update({
                "status": final_status,
                "played_at": datetime.now(timezone.utc).isoformat(),
                "play_count": 1 if sound_played else 0,
                "sound_played": sound_played,
            })
            state2["alerts"][campaign_key] = entry
            _atomic_write_json(self.state_path, {**state2, "updated_at": datetime.now(timezone.utc).isoformat()})

        return sound_played, reason, record

    def notify_mission_completed(
        self,
        mission_id: str,
        final_report: Dict[str, Any],
        force_sound: bool = False,
        is_terminal_mission: bool = True,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Record verified mission completion and emit exactly ONE 3-beep sequence.
        """
        clean_mission_id = str(mission_id).strip()
        decision_key = f"{clean_mission_id}:FINAL_TERMINAL"

        if is_terminal_mission and self.is_decision_alerted(decision_key):
            logger.info(f"Final completion for mission '{clean_mission_id}' already alerted. Silencing duplicate.")
            return False, f"already_alerted:{decision_key}", {}

        now_iso = datetime.now(timezone.utc).isoformat()
        report_file = self.reports_dir / f"{clean_mission_id}_final_report.json"
        _atomic_write_json(report_file, {
            "mission_id": clean_mission_id,
            "status": "COMPLETED",
            "completed_at": now_iso,
            "report": final_report,
        })

        item_id = f"ATTN-COMPLETED-{clean_mission_id}"
        record = {
            "notification_id": f"NOTIF-{hashlib.sha256(f'{item_id}:{now_iso}'.encode('utf-8')).hexdigest()[:12]}",
            "item_id": item_id,
            "dedup_key": decision_key,
            "category": "MILESTONE_COMPLETED",
            "severity": "INFO",
            "milestone_id": clean_mission_id,
            "subtask_id": None,
            "reason": f"Entire assigned mission '{clean_mission_id}' reached verified completion.",
            "required_action": "Review final deliverable and execution report.",
            "evidence_path": str(report_file),
            "channel": "final_only_notifier",
            "audio_alert_triggered": False,
            "created_at": now_iso,
        }

        from .gate import cross_process_file_lock
        inbox_lock = self.inbox_path.with_suffix(".lock")
        with cross_process_file_lock(inbox_lock):
            with open(self.inbox_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

        return self._claim_and_emit_terminal(
            clean_mission_id=clean_mission_id,
            actionable_state="FINAL_COMPLETION",
            record=record,
            force_sound=force_sound,
            is_terminal_mission=is_terminal_mission,
            extra_meta={"report_file": str(report_file)},
        )

    def notify_founder_blocker(
        self,
        mission_id: str,
        blocker_reason: str,
        required_action: str,
        evidence_path: str = "",
        force_sound: bool = False,
        is_terminal_mission: bool = True,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Record an unavoidable critical blocker requiring founder intervention and emit exactly ONE 3-beep sequence.
        """
        clean_mission_id = str(mission_id).strip()
        decision_key = f"{clean_mission_id}:FINAL_TERMINAL"

        if is_terminal_mission and self.is_decision_alerted(decision_key):
            logger.info(f"Critical blocker for mission '{clean_mission_id}' already alerted. Silencing duplicate.")
            return False, f"already_alerted:{decision_key}", {}

        now_iso = datetime.now(timezone.utc).isoformat()
        item_id = f"ATTN-BLOCKER-{clean_mission_id}"
        record = {
            "notification_id": f"NOTIF-{hashlib.sha256(f'{item_id}:{now_iso}'.encode('utf-8')).hexdigest()[:12]}",
            "item_id": item_id,
            "dedup_key": decision_key,
            "category": "TASK_BLOCKED",
            "severity": "CRITICAL",
            "milestone_id": clean_mission_id,
            "subtask_id": None,
            "reason": blocker_reason,
            "required_action": required_action,
            "evidence_path": evidence_path,
            "channel": "final_only_notifier",
            "audio_alert_triggered": False,
            "created_at": now_iso,
        }

        from .gate import cross_process_file_lock
        inbox_lock = self.inbox_path.with_suffix(".lock")
        with cross_process_file_lock(inbox_lock):
            with open(self.inbox_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

        return self._claim_and_emit_terminal(
            clean_mission_id=clean_mission_id,
            actionable_state="CRITICAL_BLOCKER",
            record=record,
            force_sound=force_sound,
            is_terminal_mission=is_terminal_mission,
            extra_meta={"reason": blocker_reason},
        )

    def notify_intermediate_step(self, milestone_id: str, step_name: str) -> Tuple[bool, str]:
        """
        Intermediate milestones, subtasks, and test steps are STRICTLY SILENCED.
        Always returns (False, 'silenced_intermediate_step') with zero audio.
        """
        logger.debug(f"Intermediate step '{step_name}' of '{milestone_id}' silenced.")
        return False, "silenced_intermediate_step"

    def notify_retry(self, milestone_id: str, attempt: int, error: str) -> Tuple[bool, str]:
        """
        Retryable failures are STRICTLY SILENCED.
        Always returns (False, 'silenced_retry') with zero audio.
        """
        logger.debug(f"Retry attempt {attempt} for '{milestone_id}' silenced: {error}")
        return False, "silenced_retry"

    def notify_polling_cycle(self) -> Tuple[bool, str]:
        """Routine polling cycles are STRICTLY SILENCED."""
        return False, "silenced_polling_cycle"
