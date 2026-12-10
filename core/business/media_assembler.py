"""
MILO Mastermind Upgrade #5 — Shorts/Reels Vertical Poster, TTS Audio & Video Assembler.

Renders a real 1080x1920 vertical poster/thumbnail PNG using `pillow` ($0.00),
optionally builds Windows SAPI voiceover WAV + MP4 video if `ffmpeg` is available,
and cleanly reports `ASSEMBLED_AWAITING_FFMPEG` when `ffmpeg` is not installed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from ..paths import assert_dev_path_contained, is_production_root
from .creator_pipeline import CreatorContentPipeline


class MediaAssembler:
    """Assembles vertical Shorts/Reels poster PNG, local voiceover, and optional MP4."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing MediaAssembler inside READ-ONLY production '{self.ws}'.")
        self.creator = CreatorContentPipeline(self.ws)

    def render_vertical_poster(
        self,
        *,
        out_path: Path,
        title: str,
        hook: str,
        platform: str = "youtube_shorts",
    ) -> Path:
        from PIL import Image, ImageDraw

        target = assert_dev_path_contained(out_path, self.ws)
        target.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (1080, 1920), color=(11, 17, 22))
        draw = ImageDraw.Draw(img)

        # Clean editorial frame without neon clichés
        draw.rectangle([(48, 48), (1032, 1872)], outline=(45, 212, 191), width=4)
        draw.rectangle([(84, 160), (420, 226)], fill=(20, 184, 166))
        draw.text((104, 182), platform.upper(), fill=(10, 14, 18))
        draw.text((84, 340), title[:54], fill=(241, 245, 249))
        draw.text((84, 460), hook[:88], fill=(148, 163, 184))
        img.save(target, format="PNG")
        return target

    def synthesize_voiceover(self, *, text: str, out_wav: Path) -> Optional[Path]:
        """Generate a free local Windows SAPI5 voiceover WAV without blocking UI windows."""
        import os
        target = assert_dev_path_contained(out_wav, self.ws)
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            return None
        safe_txt = " ".join(str(text or "").split())[:600].replace("'", " ")
        if not safe_txt:
            return None
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.SetOutputToWaveFile('{str(target).replace(chr(39), '')}'); "
            f"$s.Speak('{safe_txt}'); "
            "$s.Dispose()"
        )
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=12,
                creationflags=cflags,
            )
            if proc.returncode == 0 and target.exists() and target.stat().st_size > 44:
                return target
        except Exception:
            pass
        return None

    def assemble_short_bundle(
        self,
        *,
        topic: str,
        platform: str = "youtube_shorts",
        language: str = "hinglish",
        with_ffmpeg_render: bool = True,
        with_voiceover: bool = False,
    ) -> Dict[str, Any]:
        pkg = self.creator.create_short_package(topic=topic, platform=platform, language=language)
        pkg_dir = Path(pkg["package_dir"])
        poster_path = self.render_vertical_poster(
            out_path=pkg_dir / "poster.png",
            title=pkg["topic"],
            hook=pkg["hook"],
            platform=pkg["platform"],
        )
        voice_wav: Optional[Path] = None
        if with_voiceover:
            script_text = " ".join(pkg.get("script") or [pkg["hook"]])
            voice_wav = self.synthesize_voiceover(text=script_text, out_wav=pkg_dir / "voiceover.wav")

        ffmpeg_bin = shutil.which("ffmpeg")
        mp4_path = pkg_dir / "short_preview.mp4"
        rendered_mp4 = False
        if with_ffmpeg_render and ffmpeg_bin:
            cmd = [ffmpeg_bin, "-y", "-loop", "1", "-i", str(poster_path)]
            if voice_wav is not None:
                cmd.extend(["-i", str(voice_wav), "-c:a", "aac", "-shortest"])
            else:
                cmd.extend(["-t", "5"])
            cmd.extend(["-pix_fmt", "yuv420p", "-vf", "scale=1080:1920", str(mp4_path)])
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=cflags)
            rendered_mp4 = proc.returncode == 0 and mp4_path.exists()

        return {
            "package_id": pkg["package_id"],
            "package_dir": str(pkg_dir),
            "poster_path": str(poster_path),
            "srt_path": pkg["srt_path"],
            "voiceover_path": str(voice_wav) if voice_wav else None,
            "ffmpeg_available": bool(ffmpeg_bin),
            "mp4_path": str(mp4_path) if rendered_mp4 else None,
            "status": "RENDERED_MP4" if rendered_mp4 else "ASSEMBLED_AWAITING_FFMPEG",
            "cost_usd": 0.0,
        }
