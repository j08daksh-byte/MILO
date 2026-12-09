"""
MILO Stage 8 — AI-Slop Website Detector & Authenticity Quality Gate.

Detects common visual, copy, and structural tells that expose a website
as AI-generated ("AI slop"):
1. Generic AI copy clichés ("elevate your", "unleash the power", "delve into", etc.)
2. Fake placeholder personas & inflated vanity metrics ("John Doe", "10,000+ happy users")
3. Overused purple-indigo-violet template gradients (#667eea / #764ba2 / #6366f1+#a855f7)
4. Emoji-bullet overload & Lorem Ipsum placeholders.

Used both to audit MILO's own UI and to gate any website MILO builds for clients.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

AI_COPY_CLICHES = (
    "elevate your",
    "unleash the power",
    "revolutionize your",
    "in today's fast-paced world",
    "seamless experience",
    "delve into",
    "tapestry of",
    "unlock your potential",
    "game-changer",
    "synergy",
)

FAKE_PLACEHOLDERS = (
    "lorem ipsum",
    "john doe",
    "jane doe",
    "jane smith",
    "sarah chen",
    "acme corp",
    "10,000+ happy",
    "99.9% satisfaction",
)

AI_GRADIENT_CLICHES = (
    "#667eea",
    "#764ba2",
    "from-indigo-500 via-purple-500 to-pink-500",
)

_EMOJI_BULLET_RE = re.compile(r"[🚀✨💡🔥⚡🎯🌟]")


class AntiAISlopDetector:
    """Scans HTML/CSS/JS files or directories for AI-generated website tells."""

    def audit_text(self, content: str, *, source_name: str = "inline") -> Dict[str, Any]:
        raw = str(content or "")
        low = raw.lower()
        findings: List[Dict[str, str]] = []

        for phrase in AI_COPY_CLICHES:
            if phrase in low:
                findings.append({"category": "ai_copy_cliche", "tell": phrase, "source": source_name})

        for ph in FAKE_PLACEHOLDERS:
            if ph in low:
                findings.append({"category": "fake_placeholder", "tell": ph, "source": source_name})

        for grad in AI_GRADIENT_CLICHES:
            if grad in low:
                findings.append({"category": "ai_gradient_cliche", "tell": grad, "source": source_name})

        emoji_hits = len(_EMOJI_BULLET_RE.findall(raw))
        if emoji_hits > 4:
            findings.append({"category": "emoji_overload", "tell": f"{emoji_hits} cliché emojis", "source": source_name})

        score = min(100, len(findings) * 15)
        return {
            "source": source_name,
            "ai_slop_score": score,
            "human_authentic": score == 0,
            "findings_count": len(findings),
            "findings": findings,
        }

    def audit_directory(self, target_dir: Path) -> Dict[str, Any]:
        root = Path(target_dir).resolve()
        if not root.exists():
            raise FileNotFoundError(f"Directory not found: {root}")
        all_findings: List[Dict[str, str]] = []
        files_scanned = 0
        for p in root.rglob("*"):
            if p.is_file() and p.suffix.lower() in {".html", ".css", ".js", ".tsx", ".jsx"}:
                files_scanned += 1
                txt = p.read_text(encoding="utf-8", errors="ignore")
                res = self.audit_text(txt, source_name=p.name)
                all_findings.extend(res["findings"])
        score = min(100, len(all_findings) * 15)
        return {
            "directory": str(root),
            "files_scanned": files_scanned,
            "ai_slop_score": score,
            "human_authentic": score == 0,
            "findings_count": len(all_findings),
            "findings": all_findings,
        }
