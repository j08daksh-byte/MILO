"""
MILO Lightweight Local Voice Capabilities (Windows SAPI5 + Browser Web Speech Bridge).

Uses zero external downloads and $0.00 spend:
- Windows built-in System.Speech.Synthesis (David / Zira Desktop) for local TTS & interruption (stop)
- Browser Web Speech API (SpeechRecognition / speechSynthesis) metadata & optional fallback
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained
from ..security.local_credential_store import detect_secret_in_text

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")


def strip_markdown_for_speech(text: str, *, max_chars: int = 480) -> str:
    """Convert rich companion markdown into concise, natural spoken text."""
    s = str(text or "")
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _CODE_SPAN_RE.sub(r"\1", s)
    s = re.sub(r"[*_#>]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_chars:
        s = s[: max_chars - 3].rsplit(" ", 1)[0] + "..."
    return s


_MODULE_SAPI_CACHE: Optional[Dict[str, Any]] = None


def probe_windows_sapi_capabilities(*, force_refresh: bool = False) -> Dict[str, Any]:
    """Probe built-in Windows SAPI5 TTS voices and STT recognizers."""
    global _MODULE_SAPI_CACHE
    if _MODULE_SAPI_CACHE is not None and not force_refresh:
        return dict(_MODULE_SAPI_CACHE)
    if sys.platform != "win32":
        return {
            "platform": sys.platform,
            "sapi_tts_available": False,
            "sapi_voices": [],
            "sapi_recognizers": [],
            "browser_speech_api_supported": True,
        }
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$voices = @($s.GetInstalledVoices() | ForEach-Object { @{name=$_.VoiceInfo.Name; culture=$_.VoiceInfo.Culture.Name} }); "
        "$s.Dispose(); "
        "$recs = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | ForEach-Object { @{name=$_.Name; culture=$_.Culture.Name} }); "
        "@{sapi_voices=$voices; sapi_recognizers=$recs} | ConvertTo-Json -Compress"
    )
    try:
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12.0,
            creationflags=cflags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout.strip())
            voices = parsed.get("sapi_voices") or []
            recs = parsed.get("sapi_recognizers") or []
            if isinstance(voices, dict):
                voices = [voices]
            if isinstance(recs, dict):
                recs = [recs]
            result = {
                "platform": "win32",
                "sapi_tts_available": len(voices) > 0,
                "sapi_voices": voices,
                "sapi_recognizers": recs,
                "browser_speech_api_supported": True,
            }
            _MODULE_SAPI_CACHE = dict(result)
            return result
    except Exception:
        pass
    return {
        "platform": sys.platform,
        "sapi_tts_available": False,
        "sapi_voices": [],
        "sapi_recognizers": [],
        "browser_speech_api_supported": True,
    }


class LocalVoiceController:
    """Thread-safe controller for local Windows SAPI speech playback & instant barge-in cancellation."""

    def __init__(self, workspace_root: Optional[Path] = None) -> None:
        self._lock = threading.Lock()
        self._active_proc: Optional[subprocess.Popen[str]] = None
        self._cached_caps: Optional[Dict[str, Any]] = None
        self._ws = Path(workspace_root).resolve() if workspace_root is not None else None
        self._prefs_path: Optional[Path] = (
            assert_dev_path_contained(self._ws / "data" / "control_room" / "voice_preferences.json", self._ws)
            if self._ws is not None
            else None
        )

    def get_preferences(self) -> Dict[str, Any]:
        """Return persisted voice preferences (cloud speech recognition disabled unless opted in)."""
        defaults = {"cloud_stt_opt_in": False, "updated_at": None}
        if self._prefs_path is None or not self._prefs_path.exists():
            return defaults
        try:
            raw = json.loads(self._prefs_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    "cloud_stt_opt_in": bool(raw.get("cloud_stt_opt_in", False)),
                    "updated_at": raw.get("updated_at"),
                }
        except Exception:
            pass
        return defaults

    def update_preferences(self, *, cloud_stt_opt_in: bool) -> Dict[str, Any]:
        payload = {
            "cloud_stt_opt_in": bool(cloud_stt_opt_in),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if self._prefs_path is not None:
            self._prefs_path.parent.mkdir(parents=True, exist_ok=True)
            self._prefs_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    def get_capabilities(self, *, refresh: bool = False) -> Dict[str, Any]:
        with self._lock:
            if self._cached_caps is None or refresh or not self._cached_caps.get("sapi_tts_available"):
                self._cached_caps = probe_windows_sapi_capabilities(force_refresh=refresh)
            speaking = self._active_proc is not None and self._active_proc.poll() is None
            prefs = self.get_preferences()
            return {
                **self._cached_caps,
                "speaking": speaking,
                "cloud_stt_opt_in": prefs["cloud_stt_opt_in"],
                "local_tts_preferred": True,
                "secret_check_enforced": True,
            }

    def stop(self) -> Dict[str, Any]:
        """Interrupt active speech immediately (barge-in support)."""
        stopped = False
        with self._lock:
            proc = self._active_proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                stopped = True
            self._active_proc = None
        return {"status": "STOPPED", "interrupted": stopped}

    def speak(
        self,
        text: str,
        *,
        rate: int = 1,
        wav_output_path: Optional[Path] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Speak sanitized text via verified local Windows SAPI5 first, never bypassing secret checks."""
        if detect_secret_in_text(text):
            raise PermissionError("Refusing to speak text matching secret/credential pattern.")
        spoken = strip_markdown_for_speech(text)
        if not spoken:
            return {"status": "EMPTY", "spoken_text": "", "secret_checked": True, "browser_fallback_allowed": False}
        if dry_run:
            return {"status": "DRY_RUN", "spoken_text": spoken, "secret_checked": True, "browser_fallback_allowed": False}
        if sys.platform != "win32":
            return {
                "status": "LOCAL_UNAVAILABLE_USE_BROWSER",
                "reason": "Non-Windows local SAPI unavailable.",
                "spoken_text": spoken,
                "secret_checked": True,
                "browser_fallback_allowed": True,
            }

        # Cancel any prior in-flight speech before starting new utterance
        self.stop()

        b64_text = base64.b64encode(spoken.encode("utf-8")).decode("ascii")
        bounded_rate = max(-4, min(4, int(rate)))
        if wav_output_path is not None:
            wav_str = str(Path(wav_output_path).resolve()).replace("'", "''")
            ps_cmd = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.Rate = {bounded_rate}; "
                f"$s.SetOutputToWaveFile('{wav_str}'); "
                f"$t = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64_text}')); "
                "$s.Speak($t); $s.Dispose()"
            )
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=15.0,
                creationflags=cflags,
            )
            if proc.returncode != 0:
                return {
                    "status": "LOCAL_UNAVAILABLE_USE_BROWSER",
                    "reason": proc.stderr.strip(),
                    "spoken_text": spoken,
                    "secret_checked": True,
                    "browser_fallback_allowed": True,
                }
            return {
                "status": "SYNTHESIZED_WAV",
                "wav_path": str(wav_output_path),
                "spoken_text": spoken,
                "secret_checked": True,
                "browser_fallback_allowed": False,
            }

        caps = self.get_capabilities()
        if not caps.get("sapi_tts_available"):
            return {
                "status": "LOCAL_UNAVAILABLE_USE_BROWSER",
                "reason": "No local SAPI voices available.",
                "spoken_text": spoken,
                "secret_checked": True,
                "browser_fallback_allowed": True,
            }

        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {bounded_rate}; "
            f"$t = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64_text}')); "
            "$s.Speak($t); $s.Dispose()"
        )
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        with self._lock:
            self._active_proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=cflags,
            )
        return {
            "status": "SPEAKING",
            "spoken_text": spoken,
            "pid": self._active_proc.pid,
            "secret_checked": True,
            "browser_fallback_allowed": False,
            "output_engine": "windows_sapi_local",
        }
