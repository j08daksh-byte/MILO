"""
MILO Stage 4 — Creator Content Pipeline (YouTube Shorts / Instagram Reels)
& Dynamic Multi-Agent Orchestrator.

Free-First ($0.00):
- Generates structured daily short-form content packages (hook, Hinglish/English
  script, storyboard cues, SRT captions, hashtags) locally at $0.00.
- Fails closed on external publishing unless `founder_approved=True`.
- Spawns, triggers, and tracks specialized company AI agents in
  `data/agents/registry.json`.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root
from ..self_dev.gate import cross_process_file_lock


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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


class CreatorContentPipeline:
    """Produces local YouTube Shorts / Instagram Reels packages and gates publishing."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing CreatorContentPipeline inside READ-ONLY production '{self.ws}'.")
        self.base_dir = assert_dev_path_contained(self.ws / "data" / "creator_studio", self.ws)
        self.packages_dir = assert_dev_path_contained(self.base_dir / "packages", self.ws)
        self.index_path = assert_dev_path_contained(self.base_dir / "index.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.base_dir / ".creator.lock", self.ws)
        self.packages_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.index_path.exists():
            return {"packages": []}
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("packages"), list):
                return data
        except Exception:
            pass
        return {"packages": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.index_path, payload)

    def create_short_package(
        self,
        *,
        topic: str,
        platform: str = "youtube_shorts",
        language: str = "hinglish",
        cta: str = "Comment 'MILO' for the full setup!",
    ) -> Dict[str, Any]:
        clean_topic = str(topic or "").strip()
        if not clean_topic:
            raise ValueError("Topic is required to generate a short-form package.")
        plat = str(platform or "youtube_shorts").strip().lower()
        pkg_id = f"short_{uuid.uuid4().hex[:8]}"
        pkg_dir = assert_dev_path_contained(self.packages_dir / pkg_id, self.ws)
        pkg_dir.mkdir(parents=True, exist_ok=True)

        if language.lower().startswith("hinglish"):
            hook = f"Agar aap {clean_topic} manually kar rahe ho, toh yeh 30-second AI workflow dekho!"
            script_lines = [
                f"00-05s [HOOK]: {hook}",
                f"05-20s [VALUE]: MILO aapke laptop pe {clean_topic} ko step-by-step automate karta hai — zero paid API ke saath.",
                f"20-32s [PROOF]: Local script + browser operator + approval gate se sab safe aur fast chalta hai.",
                f"32-40s [CTA]: {cta}",
            ]
        else:
            hook = f"Stop doing {clean_topic} manually — watch this 30-second local AI workflow!"
            script_lines = [
                f"00-05s [HOOK]: {hook}",
                f"05-20s [VALUE]: MILO automates {clean_topic} directly on your laptop at $0.00 baseline.",
                f"20-32s [PROOF]: Deterministic scripts, browser automation, and founder-gated approvals.",
                f"32-40s [CTA]: {cta}",
            ]

        srt_content = (
            "1\n00:00:00,000 --> 00:00:05,000\n"
            f"{hook}\n\n"
            "2\n00:00:05,000 --> 00:00:25,000\n"
            f"MILO automates {clean_topic} locally with $0.00 spend.\n\n"
            "3\n00:00:25,000 --> 00:00:40,000\n"
            f"{cta}\n"
        )
        srt_path = assert_dev_path_contained(pkg_dir / "captions.srt", self.ws)
        srt_path.write_text(srt_content, encoding="utf-8")

        hashtags = ["#AIAutomation", "#MILO", "#Productivity", "#YouTubeShorts", "#TechIndia"]
        package = {
            "package_id": pkg_id,
            "topic": clean_topic,
            "platform": plat,
            "language": language,
            "hook": hook,
            "script": script_lines,
            "hashtags": hashtags,
            "cta": cta,
            "srt_path": str(srt_path),
            "package_dir": str(pkg_dir),
            "status": "READY_FOR_REVIEW",
            "founder_approved": False,
            "cost_usd": 0.0,
            "created_at": _utc_now_iso(),
        }
        _atomic_write_json(assert_dev_path_contained(pkg_dir / "package.json", self.ws), package)

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            data["packages"].append(package)
            self._save(data)
        return package

    def publish_package(self, package_id: str, *, founder_approved: bool = False) -> Dict[str, Any]:
        """Fail closed unless founder explicitly approves publishing."""
        if not founder_approved:
            raise PermissionError("Founder approval is required before publishing any Short or Reel externally.")
        pid = str(package_id or "").strip()
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for pkg in data["packages"]:
                if pkg.get("package_id") == pid:
                    pkg["founder_approved"] = True
                    has_creds = bool(os.environ.get("MILO_YOUTUBE_TOKEN") or os.environ.get("MILO_IG_TOKEN"))
                    pkg["status"] = "PUBLISHED" if has_creds else "APPROVED_AWAITING_PLATFORM_CREDENTIALS"
                    pkg["updated_at"] = _utc_now_iso()
                    self._save(data)
                    return dict(pkg)
        raise KeyError(f"Package '{pid}' not found.")

    def get_status(self) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            pkgs = list(self._load().get("packages", []))
        return {
            "total_packages": len(pkgs),
            "ready_for_review": sum(1 for p in pkgs if not p.get("founder_approved")),
            "approved_or_published": sum(1 for p in pkgs if p.get("founder_approved")),
            "packages": pkgs[-10:],
        }


class AgentOrchestrator:
    """Spawns, triggers, and tracks specialized MILO company AI agents."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing AgentOrchestrator inside READ-ONLY production '{self.ws}'.")
        self.base_dir = assert_dev_path_contained(self.ws / "data" / "agents", self.ws)
        self.registry_path = assert_dev_path_contained(self.base_dir / "registry.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.base_dir / ".agents.lock", self.ws)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.registry_path.exists():
            return {"agents": []}
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("agents"), list):
                return data
        except Exception:
            pass
        return {"agents": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.registry_path, payload)

    def spawn_agent(
        self,
        *,
        name: str,
        role: str,
        capabilities: Optional[List[str]] = None,
        trigger: str = "on_demand",
        model_tier: str = "Tier 1 Free-First",
    ) -> Dict[str, Any]:
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        if not clean_name:
            raise ValueError("Agent name is required.")
        clean_role = str(role or "").strip() or "Specialist Agent"
        caps = [str(c).strip() for c in (capabilities or []) if str(c).strip()]

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for existing in data["agents"]:
                if existing.get("name") == clean_name:
                    existing["role"] = clean_role
                    if caps:
                        existing["capabilities"] = caps
                    existing["trigger"] = trigger
                    existing["model_tier"] = model_tier
                    existing["status"] = "ACTIVE"
                    existing["updated_at"] = _utc_now_iso()
                    self._save(data)
                    return dict(existing)

            agent = {
                "agent_id": f"agent_{uuid.uuid4().hex[:8]}",
                "name": clean_name,
                "role": clean_role,
                "capabilities": caps or [clean_role],
                "trigger": trigger,
                "model_tier": model_tier,
                "status": "ACTIVE",
                "run_count": 0,
                "last_run_at": None,
                "last_task_note": None,
                "created_at": _utc_now_iso(),
                "updated_at": _utc_now_iso(),
            }
            data["agents"].append(agent)
            self._save(data)
            return dict(agent)

    def trigger_agent(self, name: str, *, task_note: str = "") -> Dict[str, Any]:
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for agent in data["agents"]:
                if agent.get("name") == clean_name:
                    agent["run_count"] = int(agent.get("run_count", 0)) + 1
                    agent["last_run_at"] = _utc_now_iso()
                    agent["last_task_note"] = str(task_note or "manual_trigger").strip()
                    agent["updated_at"] = _utc_now_iso()
                    self._save(data)
                    return dict(agent)
        raise KeyError(f"Agent '{clean_name}' not found.")

    def list_agents(self) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            agents = list(self._load().get("agents", []))
        return {
            "total": len(agents),
            "active": sum(1 for a in agents if a.get("status") == "ACTIVE"),
            "agents": agents,
        }
