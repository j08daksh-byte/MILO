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

    def publish_package(
        self,
        package_id: str,
        *,
        founder_approved: bool = False,
        uploader: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Fail closed unless founder explicitly approves publishing; never fake PUBLISHED without real upload."""
        if not founder_approved:
            raise PermissionError("Founder approval is required before publishing any Short or Reel externally.")
        pid = str(package_id or "").strip()
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for pkg in data["packages"]:
                if pkg.get("package_id") == pid:
                    pkg["founder_approved"] = True
                    has_creds = bool(os.environ.get("MILO_YOUTUBE_TOKEN") or os.environ.get("MILO_IG_TOKEN"))
                    if uploader is not None and has_creds:
                        receipt = uploader(dict(pkg))
                        pkg["status"] = "PUBLISHED" if receipt else "APPROVED_READY_FOR_UPLOAD"
                        pkg["upload_receipt"] = receipt
                    elif has_creds:
                        pkg["status"] = "APPROVED_READY_FOR_UPLOAD"
                    else:
                        pkg["status"] = "APPROVED_AWAITING_PLATFORM_CREDENTIALS"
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
                "last_result": None,
                "history": [],
                "memory": {
                    "sender_name": "Daksh Jain",
                    "pitch_instructions": "",
                    "target_niches": [],
                    "target_region": "Indore",
                    "excluded_niches": ["medical store", "pharmacy", "photocopy"],
                    "contact_cta": "Reply to connect on call or WhatsApp",
                    "chat_history": [],
                },
                "created_at": _utc_now_iso(),
                "updated_at": _utc_now_iso(),
            }
            data["agents"].append(agent)
            self._save(data)
            return dict(agent)

    def trigger_agent(self, name: str, *, task_note: str = "", result_summary: str = "") -> Dict[str, Any]:
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        now_iso = _utc_now_iso()
        note_clean = str(task_note or "manual_trigger").strip()
        res_clean = str(result_summary or f"Completed: {note_clean}").strip()
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for agent in data["agents"]:
                if agent.get("name") == clean_name:
                    agent["run_count"] = int(agent.get("run_count", 0)) + 1
                    agent["last_run_at"] = now_iso
                    agent["last_task_note"] = note_clean
                    agent["last_result"] = res_clean
                    hist = list(agent.get("history") or [])
                    hist.append({
                        "run_at": now_iso,
                        "task": note_clean,
                        "result": res_clean,
                        "status": "DONE",
                    })
                    agent["history"] = hist[-12:]
                    agent["updated_at"] = now_iso
                    self._save(data)
                    return dict(agent)
        raise KeyError(f"Agent '{clean_name}' not found.")

    def run_agent_task(self, name: str, *, task_text: str, allow_ai: bool = False) -> Dict[str, Any]:
        """Execute a concrete local task through a created specialist agent and log its output."""
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        task_clean = str(task_text or "").strip()
        if not task_clean:
            raise ValueError("Task instruction cannot be empty.")

        agents_data = self.list_agents()["agents"]
        target = next((a for a in agents_data if a.get("name") == clean_name), None)
        if not target:
            raise KeyError(f"Agent '{clean_name}' not found.")

        blob = f"{clean_name} {target.get('role', '')} {task_clean}".lower()
        output_text = ""

        if any(k in blob for k in ("gmail", "mail", "email", "outreach", "client", "lead", "customer", "prospect", "shortlist")):
            chat_res = self.chat_with_agent(clean_name, message=task_clean, allow_ai=allow_ai)
            output_text = chat_res["reply"].strip()[:480]
            updated = self.trigger_agent(clean_name, task_note=task_clean, result_summary=output_text)
            return {"agent": updated, "output": output_text}
        elif any(k in blob for k in ("short", "reel", "youtube", "instagram", "tiktok", "video", "caption")) and not re.search(r"\b(?:build\s+(?:a\s+|an\s+)?(?:feature|website|site)|create\s+(?:a\s+)?website|feature\s+request)\b", task_clean.lower()):
            cp = CreatorContentPipeline(self.ws)
            plat = "instagram_reels" if any(x in blob for x in ("insta", "instagram", "reel")) else "youtube_shorts"
            lang = "english" if "english" in blob else "hinglish"
            pkg = cp.create_short_package(topic=task_clean[:90], platform=plat, language=lang)
            output_text = f"Prepared {plat} package `{pkg['package_id']}` (captions saved: {Path(pkg['srt_path']).name}); awaiting your approval to publish."
        elif any(k in blob for k in ("feature", "build", "code", "website", "site")):
            from ..self_dev.feature_builder import FeatureBuilderEngine
            fb = FeatureBuilderEngine(self.ws).request_feature(description=f"[{target.get('role')}] {task_clean}", requested_by=f"agent:{clean_name}")
            output_text = f"Staged '{fb['title']}' ({fb['feature_id']}) for your review."
        elif any(k in blob for k in ("audit", "health", "error", "laptop", "file", "screen", "battery")):
            from ..self_dev.self_healer import SelfHealerWatchdog
            aud = SelfHealerWatchdog(self.ws).run_full_system_audit()
            output_text = f"System check: {aud['status']} (Python OK={aud['python_compile_ok']}, UI OK={aud['ui_assets_present']})."
        else:
            from ..control_room.chat_service import MiloChatService
            svc = MiloChatService(self.ws, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
            reply, _, _, _ = svc._route_reply(task_clean, confirm_goal_submit=False, allow_ai=allow_ai)
            output_text = reply.strip()[:420]

        updated = self.trigger_agent(clean_name, task_note=task_clean, result_summary=output_text)
        return {"agent": updated, "output": output_text}

    def delete_agent(self, name: str) -> Dict[str, Any]:
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            before = len(data["agents"])
            data["agents"] = [a for a in data["agents"] if a.get("name") != clean_name]
            if len(data["agents"]) == before:
                raise KeyError(f"Agent '{clean_name}' not found.")
            self._save(data)
        return {"deleted": clean_name, "remaining": len(data["agents"])}

    def list_agents(self) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            agents = list(self._load().get("agents", []))
        return {
            "total": len(agents),
            "active": sum(1 for a in agents if a.get("status") == "ACTIVE"),
            "agents": agents,
        }

    def get_agent_chat(self, name: str) -> Dict[str, Any]:
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            agent = next((a for a in data["agents"] if a.get("name") == clean_name), None)
            if not agent:
                raise KeyError(f"Agent '{clean_name}' not found.")
            mem = dict(agent.get("memory") or {})
        from .marketing_engine import ClientOutreachEngine
        from ..security.local_credential_store import LocalCredentialStore
        out_status = ClientOutreachEngine(self.ws).get_status()
        mail_cfg = LocalCredentialStore(self.ws).get_mail_config(include_secret=False)
        return {
            "agent": dict(agent),
            "memory": mem,
            "messages": list(mem.get("chat_history") or []),
            "outreach_status": out_status,
            "mail_config": mail_cfg,
        }

    def chat_with_agent(self, name: str, *, message: str, allow_ai: bool = False) -> Dict[str, Any]:
        """Conversational dedicated workspace for a specialist agent with persistent memory."""
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        msg_clean = " ".join(str(message or "").strip().split())
        if not msg_clean:
            raise ValueError("Message cannot be empty.")
        low = msg_clean.lower()
        now_iso = _utc_now_iso()

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            agent = next((a for a in data["agents"] if a.get("name") == clean_name), None)
            if not agent:
                raise KeyError(f"Agent '{clean_name}' not found.")
            mem = agent.setdefault("memory", {
                "sender_name": "Daksh Jain",
                "pitch_instructions": "",
                "target_niches": [],
                "target_region": "Indore",
                "excluded_niches": ["medical store", "pharmacy", "photocopy"],
                "contact_cta": "Reply to connect on call or WhatsApp",
                "chat_history": [],
            })
            hist = list(mem.get("chat_history") or [])
            hist.append({"role": "founder", "content": msg_clean, "created_at": now_iso})

            # Learn persistent rules/preferences from Daksh's message automatically
            learned_notes: List[str] = []
            m_name = re.search(r"(?:my\s+name\s+(?:is|add)|in\s+my\s+name\s+add|sender\s*name\s*[:=])\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", msg_clean)
            if m_name:
                mem["sender_name"] = m_name.group(1).strip()
                learned_notes.append(f"Sender name = **{mem['sender_name']}**")
            if any(k in low for k in ("freelancer team", "freelance", "no need for agency", "digital presence", "competitor", "compeltiters", "minimal cost", "no website and nothing")):
                mem["pitch_instructions"] = msg_clean[:500]
                learned_notes.append("Saved custom freelancer-team pitch & no-link/no-number rule")
            if any(k in low for k in ("call or wp", "whatsapp", "connect with call", "reply to this")):
                mem["contact_cta"] = "Reply to connect on call or WhatsApp"
                learned_notes.append("CTA = **Reply to connect on call or WhatsApp**")

            found_niches = [n for n in ("clothing brand", "clothing", "namkeen", "sweets", "snacks", "bakery", "jewellery", "fashion", "apparel", "handicraft", "furniture") if n in low]
            if found_niches:
                mem["target_niches"] = list(dict.fromkeys(list(mem.get("target_niches") or []) + found_niches))[:8]
                learned_notes.append(f"Target niches = **{', '.join(mem['target_niches'])}**")
            if any(x in low for x in ("not medical", "no medical", "avoid medical", "medical store and boutique will not")):
                ex = list(mem.get("excluded_niches") or [])
                for item in ("medical store", "pharmacy", "boutique"):
                    if item in low and item not in ex:
                        ex.append(item)
                mem["excluded_niches"] = ex
                learned_notes.append(f"Excluded = {', '.join(ex)}")
            m_reg = re.search(r"\b(?:in|of|around)\s+(indore|jaipur|pune|mumbai|delhi|bangalore|ahmedabad|surat|india|global)\b", low)
            if "globally" in low or "worldwide" in low:
                mem["target_region"] = "global"
            elif m_reg:
                mem["target_region"] = "global" if m_reg.group(1) == "global" else m_reg.group(1).title()

            is_outreach_agent = any(
                k in f"{clean_name} {agent.get('role', '')} {' '.join(agent.get('capabilities') or [])}".lower()
                for k in ("outreach", "client", "mail", "email", "lead", "prospect", "sales")
            )

            reply_text = ""
            if is_outreach_agent:
                from .marketing_engine import ClientOutreachEngine
                from ..connectors.remote_and_mail_bridge import ImapInboxWatcher
                from ..security.local_credential_store import LocalCredentialStore

                eng = ClientOutreachEngine(self.ws)
                mail_cfg = LocalCredentialStore(self.ws).get_mail_config(include_secret=False)
                st = eng.get_status()
                sender = str(mem.get("sender_name") or "Daksh Jain")

                is_loop_start = bool(re.search(r"\b(?:start\s+(?:auto[\s-]*)?loop|auto[\s-]*check\s+start|chalu\s+karo|resume\s+loop)\b", low))
                is_loop_stop = bool(re.search(r"\b(?:stop\s+(?:auto[\s-]*)?loop|band\s+karo|ruko|pause\s+loop|stop\s+outreach)\b", low))
                is_check_replies = bool(re.search(r"\b(reply|replies|inbox|shortlist|warm|kiska\s+reply|koi\s+reply)\b", low)) and not ("approve" in low or "send" in low)
                is_approve_send = bool(re.search(r"\b(i\s+approve|approve|send\s+(?:them|emails?|mails?|drafts?)|cold\s*mail\s+(?:kar|bhejo|send))\b", low))
                is_find_ask = bool(re.search(r"\b(find|search|scan|dhund|nikal|prospects?|leads?|30)\b", low)) and not is_approve_send

                if is_loop_start:
                    m_min = re.search(r"\b(\d{1,3})\s*(?:min|mins|minutes?)\b", low)
                    if m_min:
                        mem["auto_loop_interval_minutes"] = max(1, min(120, int(m_min.group(1))))
                    mem["auto_loop_enabled"] = True
                    mem["stop_when_client_found"] = True
                    iv = int(mem.get("auto_loop_interval_minutes") or 15)
                    reply_text = (
                        f"**Auto-Loop Started (`{iv}m` interval):** Main har **{iv} minute** mein aapka Gmail inbox check karunga, "
                        "warm replies ko call/WhatsApp schedule reply dunga, aur jab tak aapko client nahi milta ya aap **`stop`** nahi bolte, yeh chalta rahega!"
                    )
                elif is_loop_stop:
                    mem["auto_loop_enabled"] = False
                    reply_text = "**Auto-Loop Stopped:** Maine automatic checking rok di hai. Jab dobara chalu karna ho to **`start auto loop`** bol dena ya upar **Start Auto-Loop** click kar dena."
                elif is_check_replies:
                    poll_err = ""
                    if mail_cfg.get("configured"):
                        try:
                            poll_res = ImapInboxWatcher(self.ws).poll_live_imap(limit=15)
                        except Exception as imap_exc:
                            poll_res = {"status": "IMAP_ERROR", "results": []}
                            poll_err = str(imap_exc)[:160]
                    else:
                        poll_res = {"status": "AWAITING_IMAP_CONFIG", "results": []}
                    warm = eng.get_shortlisted_leads()
                    pending_d = st.get("pending_drafts") or []
                    lines = ["**Inbox & Shortlist Update:**"]
                    if poll_err:
                        lines.append(f"- Gmail IMAP check hit an auth/connection error (`{poll_err}`). Please verify your 16-char App Password in **Business -> Gmail Auto-Send Setup**.")
                    elif poll_res.get("status") == "AWAITING_IMAP_CONFIG":
                        lines.append("- Gmail IMAP abhi connect nahi hai (`Business -> Gmail Auto-Send Setup` mein App Password save karte hi main live replies read kar paunga).")
                    else:
                        lines.append(f"- Live Gmail inbox checked (`{poll_res.get('processed_count', 0)}` new message(s) processed).")
                    if warm:
                        lines.append(f"- **Warm Replies ({len(warm)}):** Inka reply aaya hai — ab inke saath call/WhatsApp schedule kar sakte hain:")
                        for w in warm[:8]:
                            lines.append(f"  - **{w.get('company') or w.get('email')}** (`{w.get('email')}`) — `{w.get('classification')}`")
                    else:
                        lines.append("- Abhi tak koi positive client reply shortlist nahi hua hai.")
                    if pending_d:
                        lines.append(f"- **Ready to Cold Mail ({len(pending_d)}):** Yeh drafts send karne ke liye ready hain — bolo **`i APPROVE`** to main Gmail se bhej dunga:")
                        for dr in pending_d[:5]:
                            lines.append(f"  - `{dr.get('to_email')}` — *{dr.get('subject')}*")
                    reply_text = "\n".join(lines)
                elif is_approve_send:
                    # Update any pending drafts with Daksh's saved sender name & pitch rules, then send!
                    pending_d = list(st.get("pending_drafts") or [])
                    if not pending_d:
                        leads_dict = eng._load_json_dict(eng.leads_file)
                        for em_key, l_rec in list(leads_dict.items())[:10]:
                            try:
                                custom_body = (
                                    f"Hi {l_rec.get('company', 'Team')},\n\n"
                                    f"We are a freelancer team helping local businesses build their online presence and stand out cleanly against competitors on Google.\n\n"
                                    f"If you'd like, just reply to this email to connect on call or WhatsApp — happy to share a quick plan.\n\n"
                                    f"Best,\n{sender}"
                                )
                                d_new = eng.draft_cold_email(lead_email=em_key, value_proposition="digital presence & competitor edge")
                                # Update body with personalized pitch rules
                                q_all = eng._load_json_dict(eng.queue_file)
                                if d_new["draft_id"] in q_all:
                                    q_all[d_new["draft_id"]]["body"] = custom_body
                                    _atomic_write_json(eng.queue_file, q_all)
                                pending_d.append(q_all[d_new["draft_id"]])
                            except Exception:
                                pass
                    if not pending_d:
                        reply_text = (
                            "Abhi queue mein koi verified email address wala lead nahi hai (jo prospects mile unme se zyadatar ne public email list nahi kiya).\n\n"
                            "- **Kya karein:** Mujhe bolo **`find clothing brands in Indore with email`** ya koi email paste karo, main turant personalized draft banakar send kar dunga."
                        )
                    elif not mail_cfg.get("configured"):
                        reply_text = (
                            f"**{len(pending_d)} draft(s) personalized with `{sender}`** ready hain, par aapka **Gmail App Password** abhi save nahi hai.\n\n"
                            "- **Ek baar setup karo:** **Business -> Client Outreach & Leads -> Gmail Auto-Send Setup** mein apna Gmail + 16-char App Password save karo, phir yahin **`send`** bolna — main sabhi email leads ko automatic bhej dunga!"
                        )
                    else:
                        sent_ok, failed_cnt = 0, 0
                        for dr in pending_d[:15]:
                            try:
                                r_send = eng.approve_and_send_draft(dr["draft_id"], founder_approved=True)
                                if r_send.get("sent"):
                                    sent_ok += 1
                                else:
                                    failed_cnt += 1
                            except Exception:
                                failed_cnt += 1
                        reply_text = (
                            f"**Done — `{sent_ok}` email(s) Gmail se bhej diye!**"
                            + (f" ({failed_cnt} could not send right now.)" if failed_cnt else "")
                            + "\n\nMain replies monitor karunga aur jo log reply karenge unhe yahin **Shortlisted** mein dikha dunga."
                        )
                elif is_find_ask:
                    niches = found_niches or mem.get("target_niches") or ["clothing brands", "namkeen & food brands"]
                    niche_str = ", ".join(niches[:3])
                    region = str(mem.get("target_region") or "Indore")
                    m_cnt = re.search(r"\b(\d{1,2})\b", low)
                    lim = max(8, min(30, int(m_cnt.group(1)))) if m_cnt else 15
                    disc = eng.discover_website_prospects(
                        niche=niche_str,
                        region=region,
                        scope="international" if region.lower() == "global" else "local",
                        limit=lim,
                    )
                    staged = 0
                    for p in disc.get("prospects", []):
                        for em in (p.get("public_emails") or [])[:1]:
                            try:
                                eng.register_leads([{"company": p["company"], "email": em, "source": f"agent:{clean_name}"}])
                                d_obj = eng.draft_cold_email(lead_email=em, value_proposition=f"digital presence & growth for {p['company']}")
                                q_all = eng._load_json_dict(eng.queue_file)
                                if d_obj["draft_id"] in q_all:
                                    q_all[d_obj["draft_id"]]["body"] = (
                                        f"Hi {p['company']} Team,\n\n"
                                        f"We are a freelancer team helping growing {niche_str} brands build a strong digital presence so customers find you ahead of competitors.\n\n"
                                        f"Reply to this email if you'd like to connect on call or WhatsApp — happy to share a quick sample.\n\n"
                                        f"Best,\n{sender}"
                                    )
                                    _atomic_write_json(eng.queue_file, q_all)
                                staged += 1
                            except Exception:
                                pass
                    lines = [f"**Scanned `{disc['discovered_count']}` `{niche_str}` prospect(s) in `{region}`** (`{disc['emails_found_count']}` with public email, `{staged}` personalized draft(s) saved as `{sender}`):"]
                    for idx_p, p in enumerate(disc.get("prospects", [])[:10], 1):
                        ct = (p.get("public_emails") or [p.get("phone") or p.get("url") or "no email exposed"])[0]
                        lines.append(f"{idx_p}. **{p['company']}** · `{p['site_gap']}` (`{ct}`)")
                    lines.append("\n- Ab bolo **`i APPROVE`** to jin leads ke emails mile hain unko Gmail se bhej dunga, ya **`check replies`** bolo to inbox check karunga!")
                    reply_text = "\n".join(lines)
                else:
                    reply_text = (
                        (f"**Memory updated:** {'; '.join(learned_notes)}.\n\n" if learned_notes else "")
                        + f"**Outreach ready (`{clean_name}`):**\n"
                        f"- **Sender:** {sender}\n"
                        f"- **Target Niches:** {', '.join(mem.get('target_niches') or ['clothing brands, namkeen, e-commerce'])}\n"
                        f"- **Region:** {mem.get('target_region') or 'Indore'}\n"
                        f"- **Pipeline:** {st['prospects_discovered_count']} prospects · {st['leads_count']} email leads · {st['pending_drafts_count']} drafts ready · {st['shortlisted_count']} warm replies\n\n"
                        "Bolo: **`find clothing and namkeen brands in Indore`**, **`i APPROVE`**, ya **`koi reply aaya?`**!"
                    )
            else:
                res = self.run_agent_task(clean_name, task_text=msg_clean, allow_ai=allow_ai)
                reply_text = res.get("output") or f"Completed: {msg_clean}"

            hist.append({"role": "agent", "content": reply_text, "created_at": _utc_now_iso()})
            mem["chat_history"] = hist[-60:]
            agent["memory"] = mem
            agent["updated_at"] = _utc_now_iso()
            self._save(data)

        return {
            "agent": dict(agent),
            "reply": reply_text,
            "messages": list(mem["chat_history"]),
            "memory": dict(mem),
        }

    def set_auto_loop(
        self,
        name: str,
        *,
        enabled: bool,
        interval_minutes: Optional[int] = None,
        stop_when_client_found: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Enable or stop the recurring outreach polling/reply loop for a specialist agent."""
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", str(name or "").strip().lower()).strip("_")
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            agent = next((a for a in data["agents"] if a.get("name") == clean_name), None)
            if not agent:
                raise KeyError(f"Agent '{clean_name}' not found.")
            mem = agent.setdefault("memory", {})
            mem["auto_loop_enabled"] = bool(enabled)
            if interval_minutes is not None:
                mem["auto_loop_interval_minutes"] = max(1, min(120, int(interval_minutes)))
            elif "auto_loop_interval_minutes" not in mem:
                mem["auto_loop_interval_minutes"] = 15
            if stop_when_client_found is not None:
                mem["stop_when_client_found"] = bool(stop_when_client_found)
            elif "stop_when_client_found" not in mem:
                mem["stop_when_client_found"] = True
            mem["last_auto_summary"] = (
                f"Auto-loop {'started' if enabled else 'stopped'} ({mem['auto_loop_interval_minutes']}m)."
            )
            agent["updated_at"] = _utc_now_iso()
            self._save(data)
            return {"agent": dict(agent), "memory": dict(mem)}

    def tick_outreach_auto_loop(self) -> Dict[str, Any]:
        """Run one safe, non-blocking poll/reply tick for any agent with auto_loop_enabled=True."""
        from .marketing_engine import ClientOutreachEngine
        from ..connectors.remote_and_mail_bridge import ImapInboxWatcher
        from ..security.local_credential_store import LocalCredentialStore

        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        ticked: List[str] = []
        warm_hits = 0

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            agents = data.get("agents") or []
            changed = False
            for agent in agents:
                mem = agent.get("memory") or {}
                if not mem.get("auto_loop_enabled"):
                    continue
                iv_sec = max(60, int(mem.get("auto_loop_interval_minutes") or 15) * 60)
                last_s = mem.get("last_auto_tick_at")
                if last_s:
                    try:
                        elapsed = (now_dt - datetime.fromisoformat(str(last_s).replace("Z", "+00:00"))).total_seconds()
                        if elapsed < iv_sec:
                            continue
                    except Exception:
                        pass

                mem["last_auto_tick_at"] = now_iso
                changed = True
                ticked.append(str(agent.get("name")))
                mail_cfg = LocalCredentialStore(self.ws).get_mail_config(include_secret=False)
                eng = ClientOutreachEngine(self.ws)
                before_warm = len(eng.get_shortlisted_leads())
                sender_name = str(mem.get("sender_name") or "Daksh Jain")
                niches = list(mem.get("target_niches") or ["clothing brand", "namkeen", "fashion", "ecommerce"])
                region = str(mem.get("target_region") or "India")
                status_now = eng.get_status()
                sent_batch = 0
                staged_batch = 0

                # Step 1: Discover fresh desired email leads & draft Daksh Jain's trained pitch when queue is low
                if status_now["pending_drafts_count"] == 0 and status_now["sent_today"] < status_now["daily_cap"]:
                    try:
                        disc = eng.discover_website_prospects(
                            niche=", ".join(niches[:3]),
                            region=region,
                            scope="international" if region.lower() == "global" else "local",
                            limit=15,
                        )
                        existing_queue_emails = {
                            str(d.get("to_email") or "").strip().lower()
                            for d in eng._load_json_dict(eng.queue_file).values()
                        }
                        for p in disc.get("prospects") or []:
                            for em in (p.get("public_emails") or [])[:1]:
                                em_l = str(em).strip().lower()
                                if not em_l or em_l in existing_queue_emails:
                                    continue
                                try:
                                    eng.register_leads([{"company": p["company"], "email": em_l, "source": f"autopilot:{agent.get('name')}"}])
                                    d_obj = eng.draft_cold_email(lead_email=em_l, value_proposition=f"online growth for {p['company']}")
                                    q_all = eng._load_json_dict(eng.queue_file)
                                    if d_obj["draft_id"] in q_all:
                                        q_all[d_obj["draft_id"]]["subject"] = f"Quick question for {p['company']}"
                                        q_all[d_obj["draft_id"]]["body"] = (
                                            f"Hi {p['company']} Team,\n\n"
                                            f"We are a freelancer team helping businesses build a strong digital presence so customers find you ahead of competitors.\n\n"
                                            f"If you'd like to explore this, just reply to this email to connect on call or WhatsApp — happy to share a quick plan.\n\n"
                                            f"Best,\n{sender_name}"
                                        )
                                        _atomic_write_json(eng.queue_file, q_all)
                                    existing_queue_emails.add(em_l)
                                    staged_batch += 1
                                except Exception:
                                    pass
                    except Exception:
                        pass

                # Step 2: Send up to 5 queued desired cold emails per tick when founder authorized autopilot sending
                if mem.get("auto_send_approved") and mail_cfg.get("configured"):
                    st_after_draft = eng.get_status()
                    for dr in (st_after_draft.get("pending_drafts") or [])[:5]:
                        if dr.get("kind") in ("cold_email", "website_pitch", "cold_outreach"):
                            try:
                                r_send = eng.approve_and_send_draft(dr["draft_id"], founder_approved=True)
                                if r_send.get("sent"):
                                    sent_batch += 1
                            except Exception:
                                pass

                # Step 3: Poll Gmail inbox (noreply & unrelated personal mail strictly filtered) & auto-reply to schedule call
                note = f"Autopilot ready (staged {staged_batch} draft(s); Gmail not connected yet)."
                if mail_cfg.get("configured"):
                    try:
                        poll_res = ImapInboxWatcher(self.ws).poll_live_imap(limit=15)
                        for item in poll_res.get("results") or []:
                            if item.get("intent") in ("IGNORED_AUTOMATED", "IGNORED_NON_LEAD", "NOT_INTERESTED"):
                                continue
                            frm = str(item.get("from_email") or "").strip()
                            body_s = str(item.get("body") or item.get("subject") or "").strip()
                            if frm and body_s:
                                tr = eng.triage_prospect_reply(
                                    from_email=frm,
                                    incoming_message=body_s,
                                    sender_name=sender_name,
                                )
                                if tr.get("shortlisted") and tr.get("reply_draft") and mem.get("auto_reply_calls", True):
                                    try:
                                        eng.approve_and_send_draft(tr["reply_draft"]["draft_id"], founder_approved=True)
                                    except Exception:
                                        pass
                        after_warm = len(eng.get_shortlisted_leads())
                        new_warm = max(0, after_warm - before_warm)
                        warm_hits += new_warm
                        note = (
                            f"Autopilot tick: staged {staged_batch}, sent {sent_batch} cold email(s), "
                            f"checked Gmail ({poll_res.get('processed_count', 0)} scanned); {after_warm} warm client(s)."
                        )
                        if sent_batch > 0 or new_warm > 0:
                            hist = list(mem.get("chat_history") or [])
                            hist.append({"role": "agent", "content": note, "created_at": now_iso})
                            mem["chat_history"] = hist[-60:]
                        if new_warm > 0 and mem.get("stop_when_client_found", True):
                            mem["auto_loop_enabled"] = False
                            note = f"Client replied! {new_warm} new warm lead(s) shortlisted & call reply sent — auto-loop paused for you."
                            hist = list(mem.get("chat_history") or [])
                            hist.append({"role": "agent", "content": note, "created_at": now_iso})
                            mem["chat_history"] = hist[-60:]
                            try:
                                from ..self_dev.audio_notifier import play_three_beeps_sync
                                play_three_beeps_sync()
                            except Exception:
                                pass
                    except Exception as exc:
                        note = f"Auto-poll error: {str(exc)[:120]}"
                mem["last_auto_summary"] = note
                agent["memory"] = mem
                agent["updated_at"] = now_iso
            if changed:
                self._save(data)
        return {"ticked_count": len(ticked), "ticked_agents": ticked, "new_warm_leads": warm_hits}
