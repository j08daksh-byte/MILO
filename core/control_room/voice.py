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
from pathlib import Path
from typing import Any, Dict, List, Optional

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


def probe_windows_sapi_capabilities() -> Dict[str, Any]:
    """Probe built-in Windows SAPI5 TTS voices and STT recognizers."""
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
            timeout=6.0,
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
            return {
                "platform": "win32",
                "sapi_tts_available": len(voices) > 0,
                "sapi_voices": voices,
                "sapi_recognizers": recs,
                "browser_speech_api_supported": True,
            }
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

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active_proc: Optional[subprocess.Popen[str]] = None
        self._cached_caps: Optional[Dict[str, Any]] = None

    def get_capabilities(self, *, refresh: bool = False) -> Dict[str, Any]:
        with self._lock:
            if self._cached_caps is None or refresh:
                self._cached_caps = probe_windows_sapi_capabilities()
            speaking = self._active_proc is not None and self._active_proc.poll() is None
            return {**self._cached_caps, "speaking": speaking}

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
        """Speak sanitized text via Windows SAPI5 or synthesize cleanly to WAV if wav_output_path is provided."""
        if detect_secret_in_text(text):
            raise PermissionError("Refusing to speak text matching secret/credential pattern.")
        spoken = strip_markdown_for_speech(text)
        if not spoken:
            return {"status": "EMPTY", "spoken_text": ""}
        if dry_run:
            return {"status": "DRY_RUN", "spoken_text": spoken}
        if sys.platform != "win32":
            return {"status": "UNAVAILABLE", "reason": "Non-Windows local SAPI unavailable.", "spoken_text": spoken}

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
                return {"status": "UNAVAILABLE", "reason": proc.stderr.strip(), "spoken_text": spoken}
            return {"status": "SYNTHESIZED_WAV", "wav_path": str(wav_output_path), "spoken_text": spoken}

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
        return {"status": "SPEAKING", "spoken_text": spoken, "pid": self._active_proc.pid}
