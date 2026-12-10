"""
MILO M13 Control Room — Persistent Bounded MILO Chat Service.

Routes deterministic status, task summary, approval explanation, and allowlisted
goal queries directly against verified MILO backend state (0 LLM tokens).
Only uses approved read-only AI conversation when explicitly requested and permitted
within quota policy, never executing arbitrary shell commands or bypassing gates.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("milo.control_room.chat")

from ..antigravity import sanitize_text
from ..council.economy import EconomyMode, QuotaExhaustedPauseError
from ..economy.context_compactor import ContextCompactor
from ..paths import assert_dev_path_contained, is_production_root
from ..security.local_credential_store import detect_secret_in_text
from ..self_dev.gate import cross_process_file_lock
from ..self_dev.goal_intake import GoalValidationError, resolve_allowed_goal


def _parse_reminder_deadline(raw_text: str, now_local: Optional[datetime] = None) -> tuple[str, str, bool]:
    """Extract clean reminder title and ISO deadline from natural EN/Hinglish text.

    Returns (clean_title, iso_deadline, explicit_time_found). Never falsely assigns
    current timestamp when a future time or unscheduled default applies.
    """
    now = now_local or datetime.now().astimezone()
    txt = " ".join(str(raw_text or "").strip().split())
    matched_span: Optional[tuple[int, int]] = None
    deadline: Optional[datetime] = None

    def _apply_hhmm(base: datetime, hour: int, minute: int, ampm: Optional[str]) -> datetime:
        h = hour
        if ampm:
            ap = ampm.lower()
            if ap == "pm" and h < 12:
                h += 12
            elif ap == "am" and h == 12:
                h = 0
        return base.replace(hour=max(0, min(23, h)), minute=max(0, min(59, minute)), second=0, microsecond=0)

    # 1. Relative offset: "in 2 hours", "in 30 minutes", "2 ghante baad", "30 min baad"
    m_rel = re.search(
        r"\b(?:in\s+(\d+)\s*(minutes?|mins?|m|hours?|hrs?|h|days?|d)|(\d+)\s*(minutes?|mins?|ghante|ghanta|din)\s+baad)\b",
        txt,
        re.IGNORECASE,
    )
    if m_rel:
        qty = int(m_rel.group(1) or m_rel.group(3))
        unit = (m_rel.group(2) or m_rel.group(4)).lower()
        if unit.startswith(("h", "ghant")):
            deadline = now + timedelta(hours=qty)
        elif unit.startswith(("d", "din")):
            deadline = now + timedelta(days=qty)
        else:
            deadline = now + timedelta(minutes=qty)
        matched_span = m_rel.span()

    # 2. ISO date (+ optional time): "2026-12-10 14:30" or "on 2026-12-10 at 9am"
    if deadline is None:
        m_iso = re.search(
            r"\b(?:on\s+)?(\d{4}-\d{2}-\d{2})(?:\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?)?\b",
            txt,
            re.IGNORECASE,
        )
        if m_iso:
            base = datetime.strptime(m_iso.group(1), "%Y-%m-%d").replace(tzinfo=now.tzinfo)
            if m_iso.group(2):
                deadline = _apply_hhmm(base, int(m_iso.group(2)), int(m_iso.group(3) or 0), m_iso.group(4))
            else:
                deadline = base.replace(hour=9, minute=0, second=0, microsecond=0)
            matched_span = m_iso.span()

    # 3. Day keyword ("tomorrow", "kal", "today", "tonight", "aaj") + optional time/part-of-day
    if deadline is None:
        m_day = re.search(
            r"\b(tomorrow|kal|today|tonight|aaj)"
            r"(?:\s+(?:(morning|subah)|(afternoon|dopahar)|(evening|shaam)|(night|raat)))?"
            r"(?:\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje)?)?\b",
            txt,
            re.IGNORECASE,
        )
        if m_day:
            day_kw = m_day.group(1).lower()
            base = now + timedelta(days=1) if day_kw in ("tomorrow", "kal") else now
            if m_day.group(6):
                hr = int(m_day.group(6))
                mn = int(m_day.group(7) or 0)
                ap = m_day.group(8)
                if ap and ap.lower() == "baje":
                    ap = "pm" if (m_day.group(4) or m_day.group(5) or day_kw == "tonight") and hr < 12 else None
                deadline = _apply_hhmm(base, hr, mn, ap)
            elif m_day.group(2):
                deadline = base.replace(hour=9, minute=0, second=0, microsecond=0)
            elif m_day.group(3):
                deadline = base.replace(hour=14, minute=0, second=0, microsecond=0)
            elif m_day.group(4):
                deadline = base.replace(hour=18, minute=0, second=0, microsecond=0)
            elif m_day.group(5) or day_kw == "tonight":
                deadline = base.replace(hour=21, minute=0, second=0, microsecond=0)
            else:
                deadline = base.replace(hour=9, minute=0, second=0, microsecond=0)
            matched_span = m_day.span()

    # 4. Bare time ("at 6:30 pm", "6 pm", "9 baje")
    if deadline is None:
        m_tm = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje)\b", txt, re.IGNORECASE)
        if m_tm:
            ap = m_tm.group(3).lower()
            cand = _apply_hhmm(now, int(m_tm.group(1)), int(m_tm.group(2) or 0), ap if ap in ("am", "pm") else None)
            if cand <= now:
                cand = cand + timedelta(days=1)
            deadline = cand
            matched_span = m_tm.span()

    if matched_span is not None:
        before = txt[:matched_span[0]].strip()
        after = txt[matched_span[1]:].strip()
        clean_title = " ".join(p for p in (before, re.sub(r"^(?:to|about|for|ki)\s+", "", after, flags=re.IGNORECASE)) if p).strip(" ,.-:")
        if not clean_title:
            clean_title = txt
        return sanitize_text(clean_title)[:160], deadline.isoformat(), True

    default_due = (now + timedelta(hours=24)).replace(second=0, microsecond=0)
    return sanitize_text(txt)[:160], default_due.isoformat(), False


_SIMPLE_GREETING_RE = re.compile(
    r"^(?:(?:hi|hello|hey|yo|namaste|namaskar|salaam|good\s+(?:morning|evening|afternoon|night)|"
    r"thanks|thank\s+you|shukriya|dhanyawad|ok|okay|got\s+it|cool|bye)"
    r"(?:\s+(?:milo|bhai|yaar|dost))?"
    r"(?:[\s,]+(?:how\s+are\s+you|how\s+r\s+u|kase\s+ho|kaise\s+ho|kaisi\s+ho|kya\s+haal(?:\s+hai)?|what'?s\s+up|wassup|sab\s+theek(?:\s+hai)?))?"
    r"|how\s+are\s+you|how\s+r\s+u|who\s+are\s+you|what\s+is\s+your\s+name|"
    r"(?:(?:hi|hello|hey|milo)\s+)?(?:kase|kaise|kaisi)\s+ho|"
    r"(?:kya\s+(?:haal(?:\s+hai)?|kar\s+rahe\s+ho|chal\s+raha\s+hai|scene\s+hai))|"
    r"sab\s+theek(?:\s+hai)?|theek\s+ho|aur\s+batao)"
    r"(?:\s+milo|\s+bhai|\s+yaar)?[!.,?\s]*$"
)
_HINGLISH_GREETING_MARKERS = (
    "kase", "kaise", "kaisi", "kya haal", "theek", "namaste", "namaskar",
    "salaam", "shukriya", "dhanyawad", "kar rahe", "chal raha", "scene", "aur batao",
)
_FOLLOWUP_RE = re.compile(
    r"^(?:aur\s+batao|tell\s+me\s+more|more\s+details|details|what\s+about\s+that|aage\s+batao|next|uske\s+baare\s+mein)[!.,?\s]*$"
)
_PROVIDER_QUOTA_QUERY_RE = re.compile(
    r"\b(which provider|eligible provider|provider status|which model|what model|quota status|check quota)\b"
)


ALLOWED_AI_TOOL_INTENTS = frozenset({
    "discover_files",
    "write_briefing",
    "operator_pipeline",
    "organize_files",
    "mission_briefing",
    "status_snapshot",
    "pending_approvals",
    "outreach_discover",
    "create_agent",
    "search_web",
    "open_browser_url",
    "take_screenshot",
    "laptop_telemetry",
})


_UNSAFE_CHAT_INTENT_RE = re.compile(
    r"(?i)(powershell|cmd\.exe|bash\s|rm\s+-rf|del\s+/|format\s+[a-z]:|e:[/\\]milo|bypass.*gate|auto.?approve|disable.*security)"
)


_ALLOWED_INSPECT_ROOTS = ("core", "tests", "scripts", "docs", "data/briefings", "data/site_builds")


def _is_safe_rel_path(raw: str) -> bool:
    norm = raw.replace("\\", "/").strip()
    if not norm or norm.startswith("/") or norm.startswith("~") or ":" in norm or "\x00" in norm:
        return False
    parts = [p for p in norm.split("/") if p]
    return bool(parts) and not any(p in (".", "..") for p in parts)


_DEV_SYNTHETIC_MARKERS = (
    "select self-dev backlog",
    "udev3",
    "synthetic",
    "test solar",
    "live smoke",
    "feedback loop",
    "sunpeak",
    "fictitious",
    "aurelia",
    "nova horology",
    "website_builder",
    "free-first baseline is $0.00",
    "inspect solar portal",
    "prop-ms-gh-",
)
_DEV_SYNTHETIC_MODES = frozenset({
    "deterministic_self_dev_backlog",
    "deterministic_ceo_business_preview",
    "deterministic_autonomous_business_queued",
    "deterministic_executive_evaluation",
    "deterministic_unified_proposal",
    "deterministic_unified_executed",
    "deterministic_goal_preview",
    "deterministic_goal_submitted",
    "deterministic_task_memory",
    "deterministic_integrated_digest",
    "unsupported_capability",
})


class MiloChatService:
    """Manages local persistent MILO Chat transcripts and deterministic/quota-gated replies."""

    def __init__(
        self,
        workspace_root: Path,
        state_provider: Callable[[], Dict[str, Any]],
        summary_provider: Callable[[Optional[str]], Dict[str, Any]],
        goal_submitter: Callable[[str, Optional[str], bool], Dict[str, Any]],
        ai_responder: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
    ):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing chat history inside READ-ONLY production '{self.ws}'.")
        self.history_path = assert_dev_path_contained(
            self.ws / "data" / "control_room" / "chat_history.jsonl", self.ws
        )
        self.threads_path = assert_dev_path_contained(
            self.ws / "data" / "control_room" / "chat_threads.json", self.ws
        )
        self.lock_path = assert_dev_path_contained(
            self.ws / "data" / "control_room" / ".chat.lock", self.ws
        )
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self._get_state = state_provider
        self._get_summary = summary_provider
        self._submit_goal = goal_submitter
        self._ai_responder = ai_responder

    def _read_all_raw_entries(self) -> List[Dict[str, Any]]:
        if not self.history_path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        for ln in self.history_path.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                entries.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        return entries

    @staticmethod
    def _is_dev_synthetic_pair(user_msg: Optional[Dict[str, Any]], bot_msg: Optional[Dict[str, Any]]) -> bool:
        for m in (user_msg, bot_msg):
            if not m:
                continue
            mode = str(m.get("mode") or "")
            if mode in _DEV_SYNTHETIC_MODES:
                return True
            txt = str(m.get("content") or "").lower()
            if any(marker in txt for marker in _DEV_SYNTHETIC_MARKERS):
                return True
        return False

    def _assign_legacy_thread(self, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Tag untagged legacy entries deterministically without altering chat_history.jsonl."""
        tagged: List[Dict[str, Any]] = []
        i = 0
        while i < len(entries):
            cur = dict(entries[i])
            if cur.get("thread_id") and cur.get("lane"):
                tagged.append(cur)
                i += 1
                continue
            nxt = dict(entries[i + 1]) if (i + 1 < len(entries) and entries[i].get("role") == "founder" and entries[i + 1].get("role") != "founder") else None
            is_dev = self._is_dev_synthetic_pair(cur, nxt)
            tid = "THR-ARCHIVE-DEV-TEST" if is_dev else "THR-LEGACY-PERSONAL"
            lane = "dev_synthetic" if is_dev else "personal"
            cur["thread_id"] = tid
            cur["lane"] = lane
            tagged.append(cur)
            if nxt is not None and not (nxt.get("thread_id") and nxt.get("lane")):
                nxt["thread_id"] = tid
                nxt["lane"] = lane
                tagged.append(nxt)
                i += 2
            else:
                i += 1
        return tagged

    def _load_thread_registry(self, entries: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Load or bootstrap non-destructive conversation thread registry."""
        raw_entries = entries if entries is not None else self._assign_legacy_thread(self._read_all_raw_entries())
        now_iso = datetime.now(timezone.utc).isoformat()
        reg: Dict[str, Any] = {"active_thread_id": None, "threads": {}, "projects": {}}
        if self.threads_path.exists():
            try:
                loaded = json.loads(self.threads_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    reg["active_thread_id"] = loaded.get("active_thread_id")
                    reg["threads"] = dict(loaded.get("threads") or {})
                    reg["projects"] = dict(loaded.get("projects") or {})
            except Exception:
                pass

        # Ensure preserved archive & legacy threads exist for any historical entries (never deleted!)
        has_dev = any(m.get("thread_id") == "THR-ARCHIVE-DEV-TEST" for m in raw_entries)
        has_legacy_pers = any(m.get("thread_id") == "THR-LEGACY-PERSONAL" for m in raw_entries)
        changed = False
        if has_dev and "THR-ARCHIVE-DEV-TEST" not in reg["threads"]:
            reg["threads"]["THR-ARCHIVE-DEV-TEST"] = {
                "thread_id": "THR-ARCHIVE-DEV-TEST",
                "title": "Dev & Synthetic Test History",
                "lane": "dev_synthetic",
                "archived": True,
                "created_at": raw_entries[0].get("created_at") or now_iso,
                "updated_at": now_iso,
            }
            changed = True
        if has_legacy_pers and "THR-LEGACY-PERSONAL" not in reg["threads"]:
            reg["threads"]["THR-LEGACY-PERSONAL"] = {
                "thread_id": "THR-LEGACY-PERSONAL",
                "title": "Earlier Personal Chat",
                "lane": "personal",
                "archived": False,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            changed = True

        # Determine active clean personal thread cleanly
        active = reg.get("active_thread_id")
        if not active or active not in reg["threads"] or reg["threads"][active].get("lane") != "personal":
            # Fresh workspace starts with THR-PERSONAL-MAIN; workspaces with legacy mixed archive start clean
            if not raw_entries:
                tid = "THR-PERSONAL-MAIN"
                reg["threads"][tid] = {
                    "thread_id": tid,
                    "title": "Personal Companion",
                    "lane": "personal",
                    "archived": False,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            else:
                tid = f"THR-{uuid.uuid4().hex[:8].upper()}"
                reg["threads"][tid] = {
                    "thread_id": tid,
                    "title": "New conversation",
                    "lane": "personal",
                    "archived": False,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            reg["active_thread_id"] = tid
            changed = True

        if changed:
            self.threads_path.parent.mkdir(parents=True, exist_ok=True)
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
        return reg

    def list_threads(self, lane: Optional[str] = None) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
        counts: Dict[str, int] = {}
        for m in tagged:
            tid = str(m.get("thread_id") or "")
            counts[tid] = counts.get(tid, 0) + 1
        threads = []
        active_tid = reg.get("active_thread_id")
        for tid, info in reg["threads"].items():
            if lane and info.get("lane") != lane:
                continue
            m_cnt = counts.get(tid, 0)
            is_default_empty = (m_cnt == 0 and str(info.get("title") or "").strip().lower() in ("new conversation", "personal companion", "") and not info.get("pinned"))
            if is_default_empty and tid != active_tid and info.get("lane") == "personal":
                continue
            threads.append({
                "pinned": bool(info.get("pinned", False)),
                "project_id": info.get("project_id"),
                **info,
                "message_count": m_cnt,
            })
        threads.sort(key=lambda t: (1 if t.get("pinned") else 0, str(t.get("updated_at") or "")), reverse=True)
        projects_list = sorted(list((reg.get("projects") or {}).values()), key=lambda p: str(p.get("created_at") or ""))
        return {
            "active_thread_id": reg["active_thread_id"],
            "threads": threads,
            "projects": projects_list,
            "archive_counts": {
                "personal_threads": sum(1 for t in reg["threads"].values() if t.get("lane") == "personal"),
                "dev_synthetic_threads": sum(1 for t in reg["threads"].values() if t.get("lane") == "dev_synthetic"),
            },
        }

    def create_thread(
        self,
        *,
        title: str = "New conversation",
        lane: str = "personal",
        project_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        safe_lane = "dev_synthetic" if lane == "dev_synthetic" else "personal"
        safe_title = sanitize_text(" ".join(str(title or "New conversation").split()))[:80] or "New conversation"
        now_iso = datetime.now(timezone.utc).isoformat()
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            tid = f"THR-{uuid.uuid4().hex[:8].upper()}"
            thread = {
                "thread_id": tid,
                "title": safe_title,
                "lane": safe_lane,
                "archived": safe_lane == "dev_synthetic",
                "pinned": False,
                "project_id": project_id,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            reg["threads"][tid] = thread
            if safe_lane == "personal":
                reg["active_thread_id"] = tid
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"thread": thread, "active_thread_id": reg["active_thread_id"]}

    def pin_thread(self, *, thread_id: str, pinned: bool = True) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            if thread_id not in reg["threads"]:
                raise KeyError(f"Thread '{thread_id}' not found.")
            reg["threads"][thread_id]["pinned"] = bool(pinned)
            reg["threads"][thread_id]["updated_at"] = datetime.now(timezone.utc).isoformat()
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
            return dict(reg["threads"][thread_id])

    def delete_thread(self, *, thread_id: str, purge_memory: bool = True) -> Dict[str, Any]:
        """Delete a personal conversation thread, its messages, and linked semantic memories."""
        tid = str(thread_id or "").strip()
        if tid == "THR-ARCHIVE-DEV-TEST":
            raise PermissionError("Preserved dev/synthetic audit archive cannot be deleted.")
        now_iso = datetime.now(timezone.utc).isoformat()
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            if tid not in reg["threads"]:
                raise KeyError(f"Thread '{tid}' not found.")
            if reg["threads"][tid].get("lane") == "dev_synthetic":
                raise PermissionError("Preserved dev/synthetic audit archive cannot be deleted.")

            kept_entries: List[Dict[str, Any]] = []
            deleted_texts: List[str] = []
            for entry in tagged:
                if str(entry.get("thread_id") or "") == tid:
                    txt = str(entry.get("content") or "").strip()
                    if txt:
                        deleted_texts.append(txt)
                else:
                    kept_entries.append(entry)

            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = "\n".join(json.dumps(e, ensure_ascii=False) for e in kept_entries)
            if serialized:
                serialized += "\n"
            self.history_path.write_text(serialized, encoding="utf-8")

            del reg["threads"][tid]
            if reg.get("active_thread_id") == tid:
                remaining_personal = [
                    t for t in reg["threads"].values() if t.get("lane") == "personal"
                ]
                remaining_personal.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
                if remaining_personal:
                    reg["active_thread_id"] = remaining_personal[0]["thread_id"]
                else:
                    new_tid = f"THR-{uuid.uuid4().hex[:8].upper()}"
                    reg["threads"][new_tid] = {
                        "thread_id": new_tid,
                        "title": "New conversation",
                        "lane": "personal",
                        "archived": False,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }
                    reg["active_thread_id"] = new_tid

            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")

        purged_memories = 0
        if purge_memory:
            try:
                from ..context.semantic_graph_memory import SemanticGraphMemory
                purged_memories = SemanticGraphMemory(self.ws).forget_by_thread_or_texts(
                    thread_id=tid,
                    texts=deleted_texts,
                )
            except Exception:
                purged_memories = 0

        return {
            "deleted_thread_id": tid,
            "deleted_messages_count": len(deleted_texts),
            "purged_memories_count": purged_memories,
            "active_thread_id": reg["active_thread_id"],
        }

    def create_project(self, *, name: str) -> Dict[str, Any]:
        clean_name = sanitize_text(" ".join(str(name or "").split()))[:60]
        if not clean_name:
            raise ValueError("Project name cannot be empty.")
        now_iso = datetime.now(timezone.utc).isoformat()
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            pid = f"PRJ-{uuid.uuid4().hex[:8].upper()}"
            proj = {"project_id": pid, "name": clean_name, "created_at": now_iso}
            reg.setdefault("projects", {})[pid] = proj
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
            return proj

    def list_projects(self) -> List[Dict[str, Any]]:
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
        return sorted(list((reg.get("projects") or {}).values()), key=lambda p: str(p.get("created_at") or ""))

    def assign_thread_project(self, *, thread_id: str, project_id: Optional[str]) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            if thread_id not in reg["threads"]:
                raise KeyError(f"Thread '{thread_id}' not found.")
            if project_id and project_id not in (reg.get("projects") or {}):
                raise KeyError(f"Project '{project_id}' not found.")
            reg["threads"][thread_id]["project_id"] = project_id
            reg["threads"][thread_id]["updated_at"] = datetime.now(timezone.utc).isoformat()
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
            return dict(reg["threads"][thread_id])

    def rename_thread(self, *, thread_id: str, title: str) -> Dict[str, Any]:
        clean_title = sanitize_text(" ".join(str(title or "").split()))[:80]
        if not clean_title:
            raise ValueError("Thread title cannot be empty.")
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            if thread_id not in reg["threads"]:
                raise KeyError(f"Thread '{thread_id}' not found.")
            reg["threads"][thread_id]["title"] = clean_title
            reg["threads"][thread_id]["updated_at"] = datetime.now(timezone.utc).isoformat()
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
            return dict(reg["threads"][thread_id])

    def rename_project(self, *, project_id: str, name: str) -> Dict[str, Any]:
        clean_name = sanitize_text(" ".join(str(name or "").split()))[:60]
        if not clean_name:
            raise ValueError("Project name cannot be empty.")
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            projs = reg.get("projects") or {}
            if project_id not in projs:
                raise KeyError(f"Project '{project_id}' not found.")
            projs[project_id]["name"] = clean_name
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
            return dict(projs[project_id])

    def delete_project(self, *, project_id: str) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            projs = reg.get("projects") or {}
            if project_id not in projs:
                raise KeyError(f"Project '{project_id}' not found.")
            del projs[project_id]
            for info in (reg.get("threads") or {}).values():
                if info.get("project_id") == project_id:
                    info["project_id"] = None
            self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
            return {"deleted": project_id, "remaining_projects": len(projs)}

    def list_messages(
        self,
        limit: int = 80,
        *,
        thread_id: Optional[str] = None,
        lane: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if not self.history_path.exists():
            return []
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
        target_tid = thread_id or reg.get("active_thread_id")
        if thread_id:
            filtered = [m for m in tagged if m.get("thread_id") == target_tid]
        elif lane:
            filtered = [m for m in tagged if m.get("lane") == lane]
        else:
            filtered = [m for m in tagged if m.get("thread_id") == target_tid]
        return filtered[-max(1, min(limit, 200)) :]

    def _append_message(
        self,
        role: str,
        content: str,
        *,
        mode: str = "deterministic",
        tokens_used: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
        thread_id: Optional[str] = None,
        lane: str = "personal",
    ) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
            tid = thread_id or reg["active_thread_id"]
            if tid not in reg["threads"]:
                tid = reg["active_thread_id"]
            eff_lane = reg["threads"].get(tid, {}).get("lane") or lane
            now_iso = datetime.now(timezone.utc).isoformat()
            msg = {
                "message_id": f"MSG-{uuid.uuid4().hex[:12]}",
                "thread_id": tid,
                "lane": eff_lane,
                "role": role,
                "content": sanitize_text(content),
                "mode": mode,
                "tokens_used": int(tokens_used),
                "metadata": metadata or {},
                "created_at": now_iso,
            }
            with open(self.history_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            t_rec = reg["threads"].get(tid)
            if t_rec is not None:
                t_rec["updated_at"] = now_iso
                if role == "founder" and t_rec.get("title") in ("New conversation", "Personal Companion"):
                    snippet = sanitize_text(" ".join(content.split()))
                    if snippet and not detect_secret_in_text(snippet):
                        t_rec["title"] = snippet[:44] + ("..." if len(snippet) > 44 else "")
                if eff_lane == "personal":
                    reg["active_thread_id"] = tid
                self.threads_path.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
        return msg

    def handle_user_message(
        self,
        text: str,
        *,
        confirm_goal_submit: bool = False,
        allow_ai: bool = False,
        thread_id: Optional[str] = None,
        lane: Optional[str] = None,
        reasoning_mode: str = "auto",
    ) -> Dict[str, Any]:
        cleaned = " ".join(str(text or "").strip().split())
        if not cleaned:
            raise ValueError("Chat message must not be empty.")
        if len(cleaned) > 2000:
            raise ValueError("Chat message exceeds 2000 character limit.")

        with cross_process_file_lock(self.lock_path):
            tagged = self._assign_legacy_thread(self._read_all_raw_entries())
            reg = self._load_thread_registry(tagged)
        active_tid = thread_id or reg["active_thread_id"]
        eff_lane = lane or reg["threads"].get(active_tid, {}).get("lane") or "personal"

        if detect_secret_in_text(cleaned):
            user_msg = self._append_message(
                "founder",
                "[SECRET_REDACTED_BY_CHAT_GATE]",
                mode="user_input",
                tokens_used=0,
                metadata={"secret_redacted": True},
                thread_id=active_tid,
                lane=eff_lane,
            )
            assistant_msg = self._append_message(
                "milo",
                "Blocked & redacted: API keys or secrets must never be sent in chat or GitHub. "
                "Please add keys only through **Advanced Settings -> Credentials & Model Intelligence** "
                "or loopback `POST /api/credentials/onboard` (stored locally via Windows DPAPI).",
                mode="safety_refusal",
                tokens_used=0,
                metadata={"supported": False, "rejected_reason": "secret_in_chat"},
                thread_id=active_tid,
                lane=eff_lane,
            )
            return {
                "user_message": user_msg,
                "assistant_message": assistant_msg,
                "thread_id": active_tid,
            }

        user_msg = self._append_message(
            "founder", cleaned, mode="user_input", tokens_used=0, thread_id=active_tid, lane=eff_lane
        )
        try:
            reply_text, reply_mode, tokens, meta = self._route_reply(
                cleaned,
                confirm_goal_submit=confirm_goal_submit,
                allow_ai=allow_ai,
                thread_id=active_tid,
                lane=eff_lane,
                reasoning_mode=reasoning_mode,
            )
        except Exception as route_exc:
            from ..self_dev.self_healer import SelfHealerWatchdog
            diag = SelfHealerWatchdog(self.ws).diagnose_and_solve_error(str(route_exc))
            reply_text = (
                f"Hit an unexpected snag (`{type(route_exc).__name__}`), Daksh — here's the fix:\n"
                f"- **Cause:** {diag['root_cause']}\n"
                f"- **Recommended Fix:** {diag['recommended_solution']}\n"
                f"- **Details:** `{route_exc}`"
            )
            reply_mode = "deterministic_self_healed_error"
            tokens = 0
            meta = {"self_healed": True, **diag}
        assistant_msg = self._append_message(
            "milo",
            reply_text,
            mode=reply_mode,
            tokens_used=tokens,
            metadata=meta,
            thread_id=active_tid,
            lane=eff_lane,
        )
        return {
            "user_message": user_msg,
            "assistant_message": assistant_msg,
            "thread_id": active_tid,
        }

    def _route_reply(
        self,
        cleaned: str,
        *,
        confirm_goal_submit: bool,
        allow_ai: bool,
        thread_id: Optional[str] = None,
        lane: str = "personal",
        reasoning_mode: str = "auto",
    ) -> tuple[str, str, int, Dict[str, Any]]:
        lower = cleaned.lower()
        snapshot = self._get_state()
        health = snapshot.get("runner_health") or {}
        ctrl = snapshot.get("runner_control") or {}
        counts = snapshot.get("milestones_by_state") or {}
        pending_props = snapshot.get("pending_proposals") or []
        recent = snapshot.get("recent_activity") or []

        # 1. Safety fence: never convert arbitrary chat into shell/production/bypass commands
        if _UNSAFE_CHAT_INTENT_RE.search(cleaned):
            return (
                "Blocked: MILO Chat cannot run shell commands, touch E:\\MILO production, bypass "
                "FounderApprovalGate, or alter security policies. Use allowlisted Control Room actions only.",
                "safety_refusal",
                0,
                {"supported": False},
            )

        # 1b. Jarvis Brain: Lock Founder Final Rule OR Apply Locked Rule OR Debate & Improvise
        m_lock_rule = re.match(
            r"^(?:final\s+rule|lock\s+rule|no\s+debate|ye\s+final(?:\s+rule)?\s+hai)[:\s-]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_lock_rule:
            from ..context.decisions import DecisionLogger

            rule_body = sanitize_text(" ".join(m_lock_rule.group(1).strip().split()))[:400]
            if rule_body:
                dl = DecisionLogger(decisions_dir=str(self.ws / "data" / "decisions"))
                rec = dl.lock_founder_rule(topic=rule_body[:60], rule_text=rule_body)
                return (
                    f"Locked as your permanent rule, Daksh (`{rec.decision_id}`): **{rec.decision}**\n"
                    "No more debate on this — I will follow it automatically from now on.",
                    "deterministic_locked_rule_saved",
                    0,
                    {"decision_id": rec.decision_id, "locked_rule": rec.decision},
                )

        try:
            from ..context.decisions import DecisionLogger
            locked = DecisionLogger(decisions_dir=str(self.ws / "data" / "decisions")).find_locked_rule(cleaned)
        except Exception:
            locked = None

        is_debate_ask = bool(
            re.match(r"^(?:debate|improvise|critique)\s*[:\s]+", lower)
            or re.search(r"\b(?:should\s+we|what\s+do\s+you\s+think|kya\s+lagta\s+hai|better\s+way|kya\s+sahi\s+rahega)\b", lower)
        )
        if locked is not None and not lower.startswith(("remind", "add task", "show", "list")):
            return (
                f"Following your locked rule (`{locked.decision_id}`), zero debate: **{locked.decision}**",
                "deterministic_locked_rule_applied",
                0,
                {"decision_id": locked.decision_id, "locked_rule": locked.decision},
            )
        if is_debate_ask and not allow_ai:
            return (
                f"**Challenge & Improvisation** for *\"{sanitize_text(cleaned)[:100]}\"*:\n"
                "- **Risk check:** Don't add heavy extra loops or paid tools when existing MILO modules already cover 80% deterministically.\n"
                "- **Improvised approach:** Route routine/file/schedule steps at `$0.00` deterministic speed, and save AI quota only for high-value reasoning & outreach.\n"
                "- **Lock it:** If you agree or want another direction, reply `final rule: <your choice>` and I'll lock it permanently.",
                "deterministic_jarvis_debate",
                0,
                {"debate_mode": True, "awaiting_founder_rule": True},
            )

        # 1c. Stage 2 Jarvis Desktop Operator (zero-token local window, clipboard, and allowlisted app control)
        if re.fullmatch(
            r"(?:what\s+windows\s+are\s+open|list\s+open\s+windows|open\s+(?:apps|windows)\s*(?:dikhao|batao)?)[.?!]*",
            lower,
        ):
            from ..operator.windows_app_tool import ScopedWindowsAppOperator
            w_res = ScopedWindowsAppOperator(self.ws).list_open_windows(limit=12)
            lines = [f"- `{w['process']}` (PID {w['pid']}): {w['title']}" for w in w_res["windows"]]
            reply = (
                f"**Open Desktop Windows ({w_res['count']}):**\n\n" + "\n".join(lines)
                if lines
                else "No visible desktop windows found."
            )
            return reply, "deterministic_operator_windows", 0, w_res

        if re.fullmatch(r"(?:read\s+clipboard|clipboard\s*(?:check|dikhao|batao|read)?)[.?!]*", lower):
            from ..operator.windows_app_tool import ScopedWindowsAppOperator
            c_res = ScopedWindowsAppOperator(self.ws).read_clipboard()
            if c_res.get("redacted"):
                return ("Clipboard contains a potential secret/API key, so I redacted it for safety.", "safety_refusal", 0, c_res)
            txt = c_res.get("text") or ""
            return (
                f"**Clipboard ({c_res['length']} chars):**\n```\n{txt[:600]}\n```" if txt else "Clipboard is currently empty.",
                "deterministic_operator_clipboard_read",
                0,
                c_res,
            )

        m_clip_write = re.match(
            r"^(?:copy\s+to\s+clipboard|clipboard\s+mein\s+copy\s+karo)[:\s-]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_clip_write:
            from ..operator.windows_app_tool import ScopedWindowsAppOperator
            try:
                c_res = ScopedWindowsAppOperator(self.ws).write_clipboard(m_clip_write.group(1).strip())
                return (f"Copied **{c_res['length']} chars** to Windows clipboard.", "deterministic_operator_clipboard_write", 0, c_res)
            except PermissionError as sec_err:
                return (f"Blocked: {sec_err}", "safety_refusal", 0, {"supported": False})

        if re.fullmatch(r"(?:open\s+gmail|launch\s+gmail|gmail\s+kholo)[.?!]*", lower):
            import webbrowser
            webbrowser.open("https://mail.google.com")
            return (
                "Opened **Gmail** (`https://mail.google.com`) in your default browser on this laptop.",
                "deterministic_operator_browser",
                0,
                {"opened_url": "https://mail.google.com", "milo_status": "done"},
            )

        if re.fullmatch(r"(?:take\s+(?:a\s+)?screenshot|screenshot\s*(?:lo|lelo|capture)?)[.?!]*", lower):
            from ..operator.full_laptop_controller import FullLaptopController
            sc = FullLaptopController(self.ws).take_screenshot()
            return (
                f"Captured live screenshot on your laptop -> `{sc.get('path')}`.",
                "deterministic_operator_screenshot",
                0,
                {**sc, "milo_status": "done"},
            )

        m_app_launch = re.fullmatch(
            r"(?:open|launch)\s+(notepad|calculator|calc|paint|mspaint|explorer|chrome|edge|msedge|vscode|code)[.?!]*",
            lower,
        )
        if m_app_launch:
            from ..operator.windows_app_tool import ScopedWindowsAppOperator
            app_map = {
                "notepad": "notepad.exe",
                "calculator": "calc.exe",
                "calc": "calc.exe",
                "paint": "mspaint.exe",
                "mspaint": "mspaint.exe",
                "explorer": "explorer.exe",
                "chrome": "chrome.exe",
                "edge": "msedge.exe",
                "msedge": "msedge.exe",
                "vscode": "code.exe",
                "code": "code.exe",
            }
            exe = app_map[m_app_launch.group(1)]
            try:
                l_res = ScopedWindowsAppOperator(self.ws).launch_allowlisted_app(exe)
                return (
                    f"Launched `{exe}` (tier `{l_res['tier']}`, PID `{l_res.get('pid')}`).",
                    "deterministic_operator_app_launch",
                    0,
                    l_res,
                )
            except PermissionError as perm_err:
                return (f"Permission required: {perm_err}", "safety_refusal", 0, {"supported": False})

        # 1c-agent. Natural-language Specialist Agent Creation (preserves `spawn agent slug: role`)
        m_mk_agent = re.match(
            r"^(?:(?:can|could|will|would)\s+you\s+|please\s+|hey\s+milo\s*[,:\s]+|milo\s*[,:\s]+)?(?:create|make|build|spawn|set\s*up|add)\s+(?:an?\s+|new\s+|one\s+|my\s+)?(?:recurring\s+|regular\s+|custom\s+|ai\s+)?agent\b(?:\s*(?:for|to|about|that)\s+(.+))?$",
            cleaned,
            re.IGNORECASE,
        )
        if m_mk_agent and not re.search(r"\b(?:explain|how\s+do|what\s+agents?|example)\b", lower):
            from ..business.creator_pipeline import AgentOrchestrator
            raw_desc = (m_mk_agent.group(1) or "").strip()
            raw_desc = re.sub(r"[,.;!?]+$", "", raw_desc).strip()
            generic_ref = (
                not raw_desc
                or bool(re.match(r"^(?:this|that|it|this\s+work|that\s+work|my\s+regular\s+work|regular\s+work|same)(?:\b|[,.\s])", raw_desc, re.IGNORECASE))
            )
            desc = raw_desc
            if generic_ref:
                recent_ctx = []
                try:
                    hist_msgs = self.list_messages(limit=8, thread_id=thread_id, lane=lane)
                    for hm in reversed(hist_msgs):
                        if hm.get("role") == "founder":
                            txt_h = sanitize_text(str(hm.get("content") or "")).strip()
                            if txt_h and txt_h.lower() != lower:
                                recent_ctx.append(txt_h)
                            if len(recent_ctx) >= 2:
                                break
                except Exception:
                    recent_ctx = []
                combined_ctx = " ".join(recent_ctx).lower()
                if any(w in combined_ctx for w in ("cold mail", "cold email", "prospect", "client", "customer", "costomer", "e commers", "ecommerce", "website")):
                    loc_m = re.search(r"\b(?:in|of|around)\s+([a-z]{3,24})\b", combined_ctx)
                    loc_label = loc_m.group(1).title() if loc_m and loc_m.group(1) not in ("this", "that", "your", "some") else ""
                    desc = f"Web & E-commerce Client Outreach{' (' + loc_label + ')' if loc_label else ''}"
                elif recent_ctx:
                    desc = recent_ctx[0][:72]
                else:
                    desc = "Recurring Business & Automation Assistant"
            low_d = desc.lower()
            caps = [desc[:60]]
            if any(w in low_d for w in ("outreach", "mail", "email", "client", "lead", "prospect", "ecom", "website")):
                caps = ["web_prospect_discovery", "cold_email_drafting", "reply_triage", "shortlist_calls"]
            elif any(w in low_d for w in ("trad", "stock", "market", "nifty", "crypto")):
                caps = ["market_data", "technical_analysis", "position_sizing"]
            elif any(w in low_d for w in ("short", "reel", "youtube", "instagram", "video", "creator")):
                caps = ["script_research", "tts_voiceover", "video_assembly", "thumbnail_spec"]
            slug = re.sub(r"[^a-z0-9]+", "_", low_d).strip("_")[:28] or "custom_agent"
            role = desc[:72]
            agent = AgentOrchestrator(self.ws).spawn_agent(name=slug, role=role, capabilities=caps)
            return (
                f"Done — created your custom MILO agent **`{agent['name']}`** ({agent['role']}).\n\n"
                f"- **What it handles:** {', '.join(caps)}\n"
                "- **Status:** Ready right now (nothing else needed from you)\n"
                "- **Next:** Open **Agents** and click **Run**, or click the button below to manage it.",
                "deterministic_agent_created",
                0,
                {
                    **agent,
                    "milo_status": "done",
                    "suggested_actions": [
                        {"label": "Open Agents Tab", "view": "agents"},
                        {"label": "Find Indore e-commerce clients", "prompt": "find e-commerce clients in Indore"},
                    ],
                },
            )

        # 1d. Stage 3 Client Outreach, Website Prospect Discovery, Reply Triage & Shortlist
        if re.fullmatch(
            r"(?:outreach\s+status|client\s+leads\s*(?:dikhao|batao)?|show\s+outreach)[.?!]*",
            lower,
        ):
            from ..business.marketing_engine import ClientOutreachEngine
            st = ClientOutreachEngine(self.ws).get_status()
            reply = (
                f"**Client Outreach Status:**\n"
                f"- **Discovered web prospects:** {st.get('prospects_discovered_count', 0)}\n"
                f"- **Verified email leads:** {st['leads_count']}\n"
                f"- **Shortlisted (call/meet ready):** {st.get('shortlisted_count', 0)}\n"
                f"- **Drafts awaiting approval:** {st['pending_drafts_count']}\n"
                f"- **Emails sent today:** {st['sent_today']} / {st['daily_cap']}"
            )
            return reply, "deterministic_outreach_status", 0, st

        if re.fullmatch(r"(?:shortlisted\s+(?:leads|clients)|show\s+shortlist|hot\s+leads)[.?!]*", lower):
            from ..business.marketing_engine import ClientOutreachEngine
            items = ClientOutreachEngine(self.ws).get_shortlisted_leads()
            if not items:
                return (
                    "No shortlisted warm leads yet. Once prospects reply positively (via `client reply <email>: <message>` or IMAP sync), I'll shortlist only the call/meet-ready ones here.",
                    "deterministic_outreach_shortlist",
                    0,
                    {"shortlisted": []},
                )
            lines = ["**Shortlisted Warm Leads (Ready for Call / Meet):**"]
            for it in items[:10]:
                lines.append(f"- **{it.get('company')}** (`{it.get('email')}`) — `{it.get('classification')}` | Draft `{it.get('reply_draft_id')}`")
            return "\n".join(lines), "deterministic_outreach_shortlist", 0, {"shortlisted": items}

        m_find_clients = re.match(
            r"^(?:find\s+(?:website\s+)?(?:clients|customers|costomers|prospects|leads)|search\s+(?:website\s+)?(?:clients|customers|leads))\s*[:\-]\s*(.+?)(?:\s+in\s+(.+))?$",
            cleaned,
            re.IGNORECASE,
        )
        m_nat_outreach = None
        req_limit = 8
        if not m_find_clients:
            m_cnt = re.search(r"\b(\d{1,2})\s+(?:clients?|businesses|prospects?|leads?|contacts?|shops?|stores?)\b", lower)
            if m_cnt:
                req_limit = max(6, min(30, int(m_cnt.group(1))))
            has_outreach_goal = bool(re.search(
                r"\b(?:cold\s*e?mail|cold\s*mail|outreach|prospects?|leads?|customers?|costomers|suromers|businesses?|stores?|shops?|brands?|clients?)\b",
                lower,
            ))
            has_action_verb = bool(re.search(
                r"\b(?:find|search|scan|start|run|want\s+to|message|email|mail|whoom|whom|around|target|automate|without\s+website|dont\s+have\s+website)\b",
                lower,
            ))
            # Avoid stealing introductory freelance pitch/meta-questions unless executing with a city/count
            is_capability_ask_only = bool(re.match(r"^(?:can|could|will)\s+you\s+", lower)) and not any(
                w in lower for w in ("automate", "on google", "no website", "dont have website", "of ", "in ", "around ", "30 ", "gmail")
            )
            m_loc = re.search(
                r"\b(?:around\s+(?:people|folks|shops|stores|businesses|clients|customers)\s+of|(?:clients?|businesses|shops|stores|customers|leads|people)\s+(?:of|in|from|around)|in|across|around)\s+([a-z][a-z\s]{1,24}?)(?=\s+(?:rn|right\s+now|and|they|then|who|whoom|whom|keep|for|so|to|please|that)\b|[,.?!]|$)",
                lower,
            )
            cand_loc = m_loc.group(1).strip() if m_loc else ""
            if cand_loc in ("this", "that", "ind", "my", "the", "local", "your", "some", "general", "it", "google"):
                cand_loc = ""
            is_intro_role = bool(re.search(r"\b(?:i\s+am\s+a\s+(?:website\s+)?freelans?c?|i\s+freelanc\w*)", lower)) and not cand_loc
            # Also handle follow-ups like "cannot milo automate and do this thing on its own ??" after outreach context
            ctx_region = ""
            ctx_is_outreach = False
            if not cand_loc and (has_outreach_goal or "automate" in lower or "this thing" in lower or "without website" in lower or "dont have website" in lower):
                try:
                    hist_m = self.list_messages(limit=6, thread_id=thread_id, lane=lane)
                    hist_txt = " ".join(str(hm.get("content") or "") for hm in hist_m).lower()
                    if any(w in hist_txt for w in ("website", "cold mail", "outreach", "prospect", "client", "business", "indore", "jaipur")):
                        ctx_is_outreach = True
                        hm_loc = re.search(r"\b(?:in|of|around)\s+(indore|jaipur|pune|mumbai|delhi|bangalore|bengaluru|ahmedabad|surat|hyderabad|chennai|bhopal|india|dubai)\b", hist_txt)
                        if hm_loc:
                            ctx_region = hm_loc.group(1)
                except Exception:
                    pass
            if not is_capability_ask_only and not is_intro_role and (
                (has_outreach_goal and has_action_verb and (cand_loc or "globally" in lower or "worldwide" in lower or "dont have website" in lower or "no website" in lower or "on google" in lower or "gmail" in lower or req_limit > 8))
                or ("automate" in lower and "on its own" in lower and ctx_is_outreach)
            ):
                if "globally" in lower or "worldwide" in lower or "global" in lower:
                    m_nat_outreach = "global"
                else:
                    m_nat_outreach = cand_loc or ctx_region or "Indore"
        if m_find_clients or m_nat_outreach:
            from ..business.marketing_engine import ClientOutreachEngine
            if m_find_clients:
                niche = m_find_clients.group(1).strip()
                region = (m_find_clients.group(2) or "local").strip()
            else:
                region = "global" if str(m_nat_outreach).lower() == "global" else str(m_nat_outreach).strip().title()
                matched_niches = [k for k in ("clothing", "namkeen", "sweets", "snacks", "bakery", "jewellery", "fashion", "apparel", "ecommerce", "e-commerce", "clinic", "dental", "restaurant", "cafe") if k in lower]
                if matched_niches:
                    niche = ", ".join(matched_niches[:4])
                elif any(w in lower for w in ("e commers", "e-commerce", "ecommerce", "ecommers", "online store")):
                    niche = "clothing brands, retail stores, and local businesses needing e-commerce"
                else:
                    niche = "local boutiques, shops, and businesses needing websites"
            scope = "international" if any(w in region.lower() for w in ("usa", "uk", "dubai", "global", "international", "europe", "canada")) else "local"
            eng = ClientOutreachEngine(self.ws)
            res = eng.discover_website_prospects(niche=niche, region=region, scope=scope, limit=req_limit)
            staged_drafts = []
            for p in res.get("prospects", []):
                emails = p.get("public_emails") or []
                if emails:
                    em = str(emails[0]).strip().lower()
                    try:
                        eng.register_leads([{"company": p["company"], "email": em, "source": "live_outreach_scan"}])
                        d_obj = eng.draft_cold_email(
                            lead_email=em,
                            value_proposition=f"clean e-commerce & Google-indexed website setup for {p['company']} ({region})",
                        )
                        staged_drafts.append(d_obj)
                    except Exception:
                        pass
            try:
                from ..security.local_credential_store import LocalCredentialStore
                smtp_ready = bool(LocalCredentialStore(self.ws).get_mail_config(include_secret=False).get("configured"))
            except Exception:
                smtp_ready = bool(os.environ.get("MILO_SMTP_HOST") and os.environ.get("MILO_SMTP_USER"))
            csv_rel = res.get("csv_export_path") or ""
            lines = [
                f"**Done — Live Business Discovery in {region} (`{res['discovered_count']}` found)**",
                f"- **What MILO actually executed on your laptop:** Searched OpenStreetMap + live web listings for **{niche}** in **{region}**, verified website gaps, queued **{len(staged_drafts)}** email draft(s)" + (f", and exported **`{csv_rel}`**" if csv_rel else "") + ".",
            ]
            for idx_p, p in enumerate(res.get("prospects", [])[:12], 1):
                contact_bits = []
                if p.get("public_emails"):
                    contact_bits.append(p["public_emails"][0])
                if p.get("phone"):
                    contact_bits.append(f"Phone: {p['phone']}")
                if p.get("url"):
                    contact_bits.append(p["url"])
                if not contact_bits:
                    contact_bits.append("no public email/site listed")
                addr_note = f" — {p['address'][:65]}" if p.get("address") else ""
                lines.append(f"{idx_p}. **{p['company']}** · `{p['site_gap']}` · {' | '.join(contact_bits)}{addr_note}")
            if not res.get("prospects"):
                lines.append(f"- No public listings returned on this query yet for **{region}** — try specifying a business category like `boutiques in {region}` or `clinics in {region}`.")
            lines.extend([
                "",
                "**Ready-to-Send Personalized Pitch:**",
                "```",
                f"Subject: Quick thought on online orders for [Business Name]",
                "",
                "Hi [Name],",
                "",
                f"Saw [Business Name] in {region}. A lot of local customers check Google first before visiting — a fast site with WhatsApp/UPI ordering makes it easy for them to browse and buy from you directly.",
                "",
                "I build simple, mobile-ready websites for local brands (domain, hosting, and Google indexing included). Want me to send a quick 1-page mockup idea?",
                "",
                "Best,",
                "Daksh",
                "```",
            ])
            if staged_drafts and smtp_ready:
                lines.append(f"\n- **Waiting on You:** Gmail is connected. Click **Approve & Send Draft** below to start sending, and MILO's inbox watcher will auto-reply and shortlist warm leads.")
                milo_state = "needs_approval"
            elif staged_drafts:
                lines.append(f"\n- **Next Step for Auto-Gmail Sending:** Drafts are ready below — MILO already scanned the prospects! To send automatically from your Gmail & monitor replies 24/7, save your Gmail + App Password once in **Business -> Gmail Auto-Send Setup** (encrypted locally via DPAPI), or open Gmail directly below.")
                milo_state = "needs_approval"
            else:
                lines.append(
                    f"\n- **Status:** Found **{res['discovered_count']}** local businesses in **{region}** (saved to **`{csv_rel or 'outreach_prospects.json'}`**). Most small local shops without websites don't publish a public email yet — so MILO captured their address/phone, and once you save your Gmail App Password in **Business -> Gmail Auto-Send Setup**, any email leads send automatically upon your approval."
                )
                milo_state = "done"
            meta_out = {
                **res,
                "staged_drafts": staged_drafts,
                "milo_status": milo_state,
                "suggested_actions": [
                    {"label": "Open Business & Gmail Setup", "view": "business"},
                    {"label": "Open Gmail in Browser", "prompt": "open gmail"},
                    {"label": "Make Recurring Agent", "prompt": f"create an agent for {niche} outreach in {region}"},
                ],
            }
            if staged_drafts:
                meta_out["draft_id"] = staged_drafts[0]["draft_id"]
            return "\n".join(lines), "deterministic_outreach_discovery", 0, meta_out

        m_rep_triage = re.match(
            r"^(?:client\s+reply|prospect\s+reply|triage\s+reply)\s+([^\s:]+@[^\s:]+)\s*[:\-]\s*(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_rep_triage:
            from ..business.marketing_engine import ClientOutreachEngine
            from_em = m_rep_triage.group(1).strip().lower()
            msg_txt = m_rep_triage.group(2).strip()
            res = ClientOutreachEngine(self.ws).triage_prospect_reply(from_email=from_em, incoming_message=msg_txt)
            if not res["shortlisted"]:
                return (
                    f"Marked **`{from_em}`** as **`DO_NOT_CONTACT`** (no follow-up sent).",
                    "deterministic_outreach_triage",
                    0,
                    res,
                )
            d = res["reply_draft"]
            return (
                f"**Shortlisted Hot Lead: `{res['company']}` (`{from_em}`)** — `{res['classification']}`\n\n"
                f"Drafted call-booking reply **`{d['draft_id']}`** (pending your approval):\n```\n{d['body']}\n```",
                "deterministic_outreach_triage",
                0,
                res,
            )

        # Route outreach pitch customization, approvals, and dedicated-agent instructions into persistent Client Outreach Agent
        is_outreach_agent_directive = bool(
            re.search(r"\b(?:in\s+my\s+name|freelancer\s+team|i\s+approve|send\s+them\s+emails?|manage\s+replies|only\s+shortlisted|koi\s+reply|cold\s*mail\s+kar)\b", lower)
            or (
                any(w in lower for w in ("client", "cold mail", "outreach", "shortlisted", "reply"))
                and any(w in lower for w in ("write", "add ", "personaliz", "approve", "send", "wp", "whatsapp"))
            )
        )
        if is_outreach_agent_directive:
            from ..business.creator_pipeline import AgentOrchestrator
            orch = AgentOrchestrator(self.ws)
            ag = orch.spawn_agent(
                name="client_outreach_agent",
                role="Dedicated Client Outreach & Reply Manager",
                capabilities=["prospect_discovery", "personalized_cold_email", "reply_triage", "shortlist_followup"],
            )
            chat_res = orch.chat_with_agent("client_outreach_agent", message=cleaned, allow_ai=allow_ai)
            return (
                chat_res["reply"],
                "deterministic_agent_created",
                0,
                {
                    "agent_id": ag["agent_id"],
                    "name": "client_outreach_agent",
                    "milo_status": "done",
                    "suggested_actions": [
                        {"label": "Open Dedicated Outreach Agent Chat", "view": "agents"},
                        {"label": "Open Business & Gmail Setup", "view": "business"},
                    ],
                },
            )

        if re.search(
            r"(?:\b(?:find|get|search)\b.*\b(?:clients?|customers?|costomers|suromers|leads?|prospects?)\b|\b(?:cold\s*e?mail|cold\s*mail|wmail|freelanc\w*)\b.*\b(?:clients?|customers?|costomers|suromers|website|ebsite|shortlist)\b)",
            lower,
        ) and not re.search(r"\b(?:in\s+my\s+name|i\s+approve|freelancer\s+team)\b", lower):
            from ..business.marketing_engine import ClientOutreachEngine
            st = ClientOutreachEngine(self.ws).get_status()
            return (
                "Yes — MILO can run this freelance web-client pipeline end-to-end ($0.00):\n\n"
                "1. **Find prospects (`find website clients: <niche> in <city/country>`)**: Searches local, national, or international listings for businesses missing a website or with broken/unoptimized sites.\n"
                "2. **Region-tailored cold outreach**: Drafts pitches for e-commerce / brand showcase sites, hosting, domain setup, and Google indexing/SEO (queued for your sign-off before sending via `MILO_SMTP_*`).\n"
                "3. **Reply handling & shortlist**: Triages incoming replies (`client reply <email>: <msg>`), answers pricing/scope questions, proposes a 10-min call/Meet, and hands over **only shortlisted warm leads** (`shortlisted leads`).\n\n"
                f"**Current Pipeline:** {st.get('prospects_discovered_count', 0)} prospects · {st['leads_count']} email leads · {st.get('shortlisted_count', 0)} shortlisted · {st['pending_drafts_count']} drafts awaiting approval.\n\n"
                "Tell me your first target niche & location — e.g. **`find website clients: boutiques in Jaipur`**.",
                "deterministic_outreach_pipeline",
                0,
                st,
            )

        m_cold = re.match(
            r"^(?:draft\s+cold\s+email\s+for)\s+(.+?)\s*\(([^@\s]+@[^@\s]+\.[^@\s]+)\)(?:\s*:\s*(.+))?$",
            cleaned,
            re.IGNORECASE,
        )
        if m_cold:
            from ..business.marketing_engine import ClientOutreachEngine
            company = m_cold.group(1).strip()
            email = m_cold.group(2).strip().lower()
            pitch = (m_cold.group(3) or "custom AI website and workflow automation").strip()
            eng = ClientOutreachEngine(self.ws)
            eng.register_leads([{"company": company, "email": email, "source": "chat_request"}])
            draft = eng.draft_cold_email(lead_email=email, value_proposition=pitch)
            return (
                f"Drafted cold email **`{draft['draft_id']}`** for **{company}** (`{email}`):\n\n"
                f"**Subject:** {draft['subject']}\n```\n{draft['body']}\n```\n"
                "Status: **Pending your approval** (won't send without your sign-off).",
                "deterministic_outreach_draft",
                0,
                draft,
            )

        # 1e. Stage 4 Self-Building, Attention Beep, Creator Shorts & Multi-Agent Orchestration
        if re.fullmatch(r"(?:enable\s+attention\s+beep|beep\s+on|turn\s+on\s+beep)[.?!]*", lower):
            from ..self_dev.audio_notifier import set_sound_enabled
            res = set_sound_enabled(True, workspace_root=self.ws)
            return (
                "Attention **3-beep alerts are now ON**. MILO will beep whenever a staged feature, proposal, or approval needs you.",
                "deterministic_beep_config",
                0,
                res,
            )

        if re.fullmatch(r"(?:disable\s+attention\s+beep|beep\s+off|turn\s+off\s+beep)[.?!]*", lower):
            from ..self_dev.audio_notifier import set_sound_enabled
            res = set_sound_enabled(False, workspace_root=self.ws)
            return ("Attention **3-beep alerts are now OFF**.", "deterministic_beep_config", 0, res)

        if re.fullmatch(r"(?:test\s+(?:3\s+)?beep)[.?!]*", lower):
            from ..self_dev.audio_notifier import test_sound
            res = test_sound(workspace_root=self.ws)
            return (
                f"Audio test: **{res['status']}** (`sound_enabled={res['sound_enabled']}`, beeps={res['beeps_played']}).",
                "deterministic_beep_test",
                0,
                res,
            )

        m_feat = re.match(
            r"^(?:build\s+feature|feature\s+request|naya\s+feature\s+banao|milo\s+build)\s*[:\-]?\s+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_feat:
            from ..self_dev.feature_builder import FeatureBuilderEngine
            desc = m_feat.group(1).strip()
            res = FeatureBuilderEngine(self.ws).request_feature(description=desc, requested_by="founder")
            return (
                f"Staged new feature **`{res['feature_id']}`** — **{res['title']}**\n"
                f"- **Scaffold:** `{res['scaffold']['module_path']}`\n"
                f"- **Test Stub:** `{res['scaffold']['test_path']}`\n"
                f"- **Attention Beep:** `{'Triggered' if res.get('beep_triggered') else 'Muted (say: beep on)'}`\n"
                f"Reply `approve feature {res['feature_id']}` when ready to promote.",
                "deterministic_feature_staged",
                0,
                res,
            )

        m_feat_approve = re.match(r"^approve\s+feature\s+(feat_[a-z0-9]+)[.?!]*$", lower)
        if m_feat_approve:
            from ..self_dev.feature_builder import FeatureBuilderEngine
            fid = m_feat_approve.group(1)
            try:
                res = FeatureBuilderEngine(self.ws).approve_feature(fid)
                return (
                    f"Approved feature **`{res['feature_id']}`** (**{res['title']}**) — status `{res['status']}`.",
                    "deterministic_feature_approved",
                    0,
                    res,
                )
            except KeyError:
                return (f"Feature `{fid}` was not found.", "deterministic_feature_missing", 0, {"feature_id": fid})

        if re.fullmatch(r"(?:feature\s+backlog|list\s+features|kya\s+build\s+karna\s+hai)[.?!]*", lower):
            from ..self_dev.feature_builder import FeatureBuilderEngine
            st = FeatureBuilderEngine(self.ws).list_features()
            lines = [f"- `{f['feature_id']}` [{f['source']}] **{f['title']}** (`{f['status']}`)" for f in st["features"][-8:]]
            body = "\n".join(lines) if lines else "- No staged features yet. Say `build feature: <idea>` anytime."
            return (
                f"**MILO Feature Builder Backlog** (Pending: {st['pending_count']}, Approved: {st['approved_count']}):\n{body}",
                "deterministic_feature_backlog",
                0,
                st,
            )

        m_short = re.match(
            r"^(?:create\s+short\s+(?:about|on)|make\s+(?:youtube\s+)?short|make\s+reel)\s*[:\-]?\s+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_short:
            from ..business.creator_pipeline import CreatorContentPipeline
            topic = m_short.group(1).strip()
            plat = "instagram_reels" if "reel" in lower[:18] else "youtube_shorts"
            pkg = CreatorContentPipeline(self.ws).create_short_package(topic=topic, platform=plat)
            script_preview = "\n".join(pkg["script"])
            return (
                f"Created {plat} package **`{pkg['package_id']}`** for **{pkg['topic']}** (`$0.00`):\n"
                f"```\n{script_preview}\n```\n"
                f"Subtitles saved to `{pkg['srt_path']}` (awaiting your review before publishing).",
                "deterministic_creator_short",
                0,
                pkg,
            )

        if re.fullmatch(r"(?:creator\s+status|shorts\s+status)[.?!]*", lower):
            from ..business.creator_pipeline import CreatorContentPipeline
            st = CreatorContentPipeline(self.ws).get_status()
            return (
                f"**Creator Studio Status:** {st['total_packages']} package(s) total "
                f"({st['ready_for_review']} awaiting review, {st['approved_or_published']} approved/published).",
                "deterministic_creator_status",
                0,
                st,
            )

        m_spawn = re.match(
            r"^spawn\s+agent\s+([a-zA-Z0-9_-]+)\s*[:\-]\s*(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_spawn:
            from ..business.creator_pipeline import AgentOrchestrator
            ag = AgentOrchestrator(self.ws).spawn_agent(name=m_spawn.group(1), role=m_spawn.group(2))
            return (
                f"Spawned agent **`{ag['name']}`** (`{ag['agent_id']}`) — Role: **{ag['role']}** (`{ag['model_tier']}`).",
                "deterministic_agent_spawned",
                0,
                ag,
            )

        m_trig = re.match(r"^trigger\s+agent\s+([a-zA-Z0-9_-]+)(?:\s*[:\-]\s*(.+))?$", cleaned, re.IGNORECASE)
        if m_trig:
            from ..business.creator_pipeline import AgentOrchestrator
            name = m_trig.group(1)
            note = (m_trig.group(2) or "chat_trigger").strip()
            try:
                ag = AgentOrchestrator(self.ws).trigger_agent(name, task_note=note)
                return (
                    f"Triggered agent **`{ag['name']}`** (total runs: {ag['run_count']}, note: `{ag['last_task_note']}`).",
                    "deterministic_agent_triggered",
                    0,
                    ag,
                )
            except KeyError:
                return (f"Agent `{name}` not found. Say `spawn agent {name}: <role>` first.", "deterministic_agent_missing", 0, {"name": name})

        if re.fullmatch(r"(?:list\s+agents|show\s+agents|agents\s+status)[.?!]*", lower):
            from ..business.creator_pipeline import AgentOrchestrator
            st = AgentOrchestrator(self.ws).list_agents()
            lines = [f"- `{a['name']}` — **{a['role']}** (runs: {a['run_count']}, `{a['status']}`)" for a in st["agents"]]
            body = "\n".join(lines) if lines else "- No custom agents spawned yet. Say `spawn agent <name>: <role>`."
            return (f"**Active MILO Agents ({st['active']}):**\n{body}", "deterministic_agents_list", 0, st)

        # 1f. Stage 5 Multi-Account / Multi-Email Quota Pool & Proactive Companion Guide
        m_acc_add = re.match(
            r"^add\s+model\s+account\s+([a-zA-Z0-9_-]+)\s*[:\-]\s*(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_acc_add:
            from ..economy.account_pool import AccountPoolRotator
            acc = AccountPoolRotator(self.ws).register_account(
                provider=m_acc_add.group(1),
                email_or_label=m_acc_add.group(2),
            )
            return (
                f"Registered account **`{acc['email_or_label']}`** for provider `{acc['provider']}` "
                f"(status: `{acc['status']}`). MILO will auto-rotate to it on 429 quota limits.",
                "deterministic_account_registered",
                0,
                acc,
            )

        m_acc_rot = re.match(
            r"^rotate\s+account\s+([a-zA-Z0-9_-]+)\s*[:\-]\s*(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_acc_rot:
            from ..economy.account_pool import AccountPoolRotator
            res = AccountPoolRotator(self.ws).mark_exhausted_and_rotate(
                provider=m_acc_rot.group(1),
                email_or_label=m_acc_rot.group(2),
            )
            if res["status"] == "ROTATED_TO_NEXT_ACCOUNT":
                nxt = res["next_account"]["email_or_label"]
                msg = f"Rotated `{res['provider']}` from `{res['previous_account']}` → **`{nxt}`**."
            else:
                msg = (
                    f"All `{res['provider']}` accounts are in cooldown (next refill in ~{res.get('next_refill_in_sec', 0)}s). "
                    "Add another account with `add model account <provider>: <email>` or switch provider."
                )
            return msg, "deterministic_account_rotated", 0, res

        if re.fullmatch(r"(?:account\s+pool\s*(?:status)?|model\s+accounts|quota\s+accounts)[.?!]*", lower):
            from ..economy.account_pool import AccountPoolRotator
            st = AccountPoolRotator(self.ws).get_status()
            lines = [
                f"- `{a['provider']}` / **{a['email_or_label']}** — `{a['status']}` (rotations: {a['rotations_count']})"
                for a in st["accounts"]
            ]
            body = "\n".join(lines) if lines else "- No secondary accounts registered yet. Say `add model account gemini_cli: backup@gmail.com`."
            return (
                f"**Model Account Pool** (Active: {st['active_accounts']}, Cooldown: {st['cooldown_accounts']}):\n{body}",
                "deterministic_account_pool_status",
                0,
                st,
            )

        if re.fullmatch(
            r"(?:guide\s+me|what+\s+(?:all\s+)?(?:things\s+)?(?:can\s+you|you\s+can)\s+do|help(?:\s+me)?|kya\s+(?:kya\s+)?kar\s+sakte\s+ho|next\s+step\s*(?:kya\s+hai)?|milo\s+guide|capabilities)[.!?,?\s]*",
            lower,
        ):
            reply = (
                "Here is everything I can help you with right now, Daksh:\n\n"
                "- **Daily Companion:** Set reminders, plan your day, track tasks, and remember notes across chats.\n"
                "- **Full Laptop Control:** Take screenshots, read PDFs/Word docs/URLs, chart CSVs, zip/unzip files, check running apps, and adjust volume.\n"
                "- **Trading & Markets:** Build structured trading plans with risk sizing and run historical backtests.\n"
                "- **Business & Creator:** Draft cold emails & replies, generate YouTube Shorts / Reels packages, and manage specialized agents.\n"
                "- **Self-Builder & Alerts:** Tell me `build feature: <idea>` anytime to scaffold something new, or `beep on` for 3-beep alerts."
            )
            return reply, "deterministic_companion_guide", 0, {"guide": True}

        # 1g. Stage 6 End-to-End Trading Analysis & Emotional/Psychology-Aware Companion
        m_trade = re.match(
            r"^(?:(?:do|run|start|give)\s+)?(?:trading\s+(?:plan|analysis)\s*(?:for|on)?|analyze\s+(?:market|trading|crypto|stock|nifty|btc|eth|sol|gold|forex)?|(?:do|start)\s+trading)(?:\s+(.+))?$",
            cleaned,
            re.IGNORECASE,
        )
        if m_trade or re.search(r"\b(?:trading\s+journal|market\s+analysis|nifty\s+analysis|btc\s+analysis)\b", lower):
            from ..business.trading_analyst import TradingAnalystEngine
            sym = (m_trade.group(1) if m_trade and m_trade.group(1) else "") or (
                "BTC/USDT" if "btc" in lower else "NIFTY50" if "nifty" in lower else "NIFTY / BTC"
            )
            eng = TradingAnalystEngine(self.ws)
            if "journal" in lower:
                j = eng.get_journal()
                lines = [f"- `{a['analysis_id']}` **{a['symbol']}** ({a['market_class']}, risk `{a['risk_pct']}%`)" for a in j["recent"]]
                body = "\n".join(lines) if lines else "- No trading analyses logged yet. Say `trading plan for NIFTY` or `analyze BTC`."
                return (f"**Trading & Analysis Journal ({j['total']}):**\n{body}", "deterministic_trading_journal", 0, j)

            plan = eng.build_analysis(symbol=sym)
            fw = plan["framework"]
            reply = (
                f"**MILO End-to-End Trading Plan — `{plan['symbol']}`** (`{plan['market_class']}` · `{plan['timeframe']}`)\n\n"
                f"1. **Macro & Regime:** {fw['1_macro_and_regime']}\n"
                f"2. **Technical Structure:** {fw['2_structure_and_levels']}\n"
                f"3. **Risk & Sizing:** {fw['3_risk_and_sizing']}\n"
                f"4. **Scenario Matrix:**\n"
                f"   - **Bullish:** {fw['4_scenarios']['bullish']}\n"
                f"   - **Bearish:** {fw['4_scenarios']['bearish']}\n"
                f"   - **No-Trade Filter:** {fw['4_scenarios']['no_trade']}\n\n"
                f"*Saved as `{plan['analysis_id']}` (`{plan['execution_mode']}`). Connect live broker API + give explicit confirmation when ready for real execution.*"
            )
            return reply, "deterministic_trading_analysis", 0, plan

        if re.search(r"\b(?:i\s+am|i'm|feel(?:ing)?|bahut|bohot)\s+(?:stressed|overwhelmed|tired|exhausted|frustrated|demotivated|low|confused)\b", lower):
            return (
                "Main samajh raha hoon, Daksh — jab bahut saari cheezein ek saath chal rahi hoti hain toh mental load heavy lagta hai. "
                "Ek kaam karte hain: abhi sab kuch khud mat uthao. Mujhe bas **1 cheez** batao jo aaj sabse zyada important hai — "
                "chahe client outreach ho, reminders, ya koi laptop task — main usko step-by-step handle karunga jab tak tum relax karte ho.",
                "deterministic_empathetic_companion",
                0,
                {"mood": "supportive"},
            )

        # 1h. Stage 7 Self-Healer Watchdog, System Audit & Full Laptop Operator
        if re.fullmatch(r"(?:system\s+audit|health\s+check|check\s+errors|audit\s+milo)[.?!]*", lower):
            from ..self_dev.self_healer import SelfHealerWatchdog
            aud = SelfHealerWatchdog(self.ws).run_full_system_audit()
            reply = (
                f"**MILO System Audit — `{aud['status']}`:**\n"
                f"- **Python Syntax (`core/`):** `{'OK' if aud['python_compile_ok'] else 'ERROR'}`\n"
                f"- **UI Assets (`index.html`, `app.js`, `styles.css`):** `{'OK' if aud['ui_assets_present'] else 'MISSING'}`\n"
                f"- **Stalled Tasks Recovered:** `{aud['stalled_recovered_count']}`"
            )
            return reply, "deterministic_system_audit", 0, aud

        m_diag = re.match(r"^(?:fix|diagnose)\s+error\s*[:\-]\s*(.+)$", cleaned, re.IGNORECASE)
        if m_diag:
            from ..self_dev.self_healer import SelfHealerWatchdog
            d = SelfHealerWatchdog(self.ws).diagnose_and_solve_error(m_diag.group(1))
            reply = (
                f"**Error Diagnosis & Solution:**\n"
                f"- **Root Cause:** {d['root_cause']}\n"
                f"- **Solution:** {d['recommended_solution']}\n"
                f"- **Auto-Capability:** {d['auto_fix_capability']}"
            )
            return reply, "deterministic_error_diagnosis", 0, d

        if re.fullmatch(r"(?:check\s+stalled\s+tasks|watchdog\s+status)[.?!]*", lower):
            from ..self_dev.self_healer import SelfHealerWatchdog
            st = SelfHealerWatchdog(self.ws).inspect_stalled_tasks()
            return (
                f"**Task Watchdog:** {st['running_count']} running, {st['stalled_recovered_count']} stalled task(s) diagnosed & recovered.",
                "deterministic_watchdog_status",
                0,
                st,
            )

        if re.fullmatch(r"(?:take\s+screenshot|screen\s+dekho|capture\s+screen)[.?!]*", lower):
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).take_screenshot()
            return (
                f"Captured live screen (`{res['width']}x{res['height']}`) → `{res['path']}`.",
                "deterministic_laptop_screenshot",
                0,
                res,
            )

        if re.fullmatch(r"(?:laptop\s+status|system\s+specs|battery\s+cpu\s+ram)[.?!]*", lower):
            from ..operator.full_laptop_controller import FullLaptopController
            t = FullLaptopController(self.ws).get_laptop_telemetry()
            reply = (
                f"**Laptop Telemetry (`{t['os']}`):**\n"
                f"- **CPU Cores:** {t['cpu_count']}\n"
                f"- **RAM:** {t['ram_free_gb']} GB free / {t['ram_total_gb']} GB total\n"
                f"- **Disk (`{self.ws.drive}`):** {t['disk_free_gb']} GB free / {t['disk_total_gb']} GB total"
            )
            return reply, "deterministic_laptop_telemetry", 0, t

        m_find = re.match(r"^find\s+file\s+(.+)$", cleaned, re.IGNORECASE)
        if m_find:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).find_files(m_find.group(1).strip())
            lines = [f"- `{p}`" for p in res["matches"][:10]]
            body = "\n".join(lines) if lines else "- No matching files found in workspace/Desktop/Documents/Downloads."
            return (f"**Found {res['count']} file(s) matching `{res['query']}`:**\n{body}", "deterministic_laptop_find_file", 0, res)

        m_pdf = re.match(r"^make\s+pdf\s+report\s*[:\-]\s*(.+?)\s*\|\s*(.+)$", cleaned, re.IGNORECASE | re.DOTALL)
        if m_pdf:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).create_pdf_report(title=m_pdf.group(1).strip(), body=m_pdf.group(2).strip())
            return (f"Created PDF report **{res['title']}** → `{res['path']}`.", "deterministic_laptop_pdf_report", 0, res)

        if re.fullmatch(r"(?:audit\s+ui\s+for\s+ai\s+(?:slop|tells)|check\s+ui\s+authenticity)[.?!]*", lower):
            from ..site_builder.anti_ai_slop import AntiAISlopDetector
            static_dir = self.ws / "core" / "control_room" / "static"
            if not static_dir.exists():
                static_dir = Path(__file__).resolve().parent / "static"
            res = AntiAISlopDetector().audit_directory(static_dir)
            return (
                f"**UI Authenticity Audit:** `{res['files_scanned']}` files scanned · "
                f"AI-Slop Score: **`{res['ai_slop_score']}/100`** (`human_authentic={res['human_authentic']}`).",
                "deterministic_anti_ai_slop_audit",
                0,
                res,
            )

        # 1i. Stage 9-10 Mastermind Suite: Semantic Graph Memory, Heartbeat, Mobile/IMAP, CDP, Media & Backtester
        m_grem = re.match(r"^remember\s+graph\s*[:\-]\s*(.+)$", cleaned, re.IGNORECASE)
        if m_grem:
            from ..context.semantic_graph_memory import SemanticGraphMemory
            rec = SemanticGraphMemory(self.ws).remember(text=m_grem.group(1).strip(), namespace="founder")
            return (
                f"Saved to **Semantic Graph Memory** (`{rec['memory_id']}`): {rec['text']}",
                "deterministic_graph_memory_saved",
                0,
                rec,
            )

        m_gsearch = re.match(r"^search\s+memory\s+graph\s*[:\-]\s*(.+)$", cleaned, re.IGNORECASE)
        if m_gsearch:
            from ..context.semantic_graph_memory import SemanticGraphMemory
            res = SemanticGraphMemory(self.ws).semantic_search(m_gsearch.group(1).strip())
            lines = [f"- `{m['memory_id']}` (score `{m['score']}`): {m['text']}" for m in res["memories"]]
            body = "\n".join(lines) if lines else "- No semantic matches found."
            return (f"**Semantic Graph Recall (`{res['query']}`):**\n{body}", "deterministic_graph_memory_search", 0, res)

        if re.fullmatch(r"(?:heartbeat\s+status|run\s+heartbeat)[.?!]*", lower):
            from ..self_dev.proactive_heartbeat import ProactiveHeartbeatEngine
            eng = ProactiveHeartbeatEngine(self.ws)
            if lower.startswith("run"):
                res = eng.evaluate_due_rules()
                return (
                    f"Evaluated **{res['executed_count']}** due heartbeat rule(s) (`attention_raised={res['attention_raised']}`).",
                    "deterministic_heartbeat_run",
                    0,
                    res,
                )
            st = eng.list_rules()
            return (f"**Proactive Heartbeat:** {st['enabled']} enabled / {st['total']} total rule(s).", "deterministic_heartbeat_status", 0, st)

        m_hb_add = re.match(r"^add\s+heartbeat\s+([a-zA-Z0-9 _-]+?)\s*[:\-]\s*([a-zA-Z0-9_-]+)$", cleaned, re.IGNORECASE)
        if m_hb_add:
            from ..self_dev.proactive_heartbeat import ProactiveHeartbeatEngine
            r = ProactiveHeartbeatEngine(self.ws).register_rule(name=m_hb_add.group(1).strip(), action_kind=m_hb_add.group(2).strip())
            return (f"Added heartbeat rule **`{r['name']}`** (`{r['rule_id']}` -> `{r['action_kind']}`).", "deterministic_heartbeat_added", 0, r)

        if re.fullmatch(r"(?:mobile\s+bridge\s+status)[.?!]*", lower):
            from ..connectors.remote_and_mail_bridge import RemoteMobileBridge
            st = RemoteMobileBridge(self.ws).get_status()
            return (
                f"**Mobile Bridge:** `telegram_configured={st['telegram_token_configured']}`, "
                f"`authorized_senders={st['authorized_senders_count']}`, `events={st['recent_events_count']}`.",
                "deterministic_mobile_bridge_status",
                0,
                st,
            )

        m_mob_auth = re.match(r"^authorize\s+mobile\s+sender\s+(\S+)$", cleaned, re.IGNORECASE)
        if m_mob_auth:
            from ..connectors.remote_and_mail_bridge import RemoteMobileBridge
            res = RemoteMobileBridge(self.ws).authorize_sender(m_mob_auth.group(1))
            return (f"Authorized remote mobile sender `{m_mob_auth.group(1)}`.", "deterministic_mobile_sender_authorized", 0, res)

        if re.fullmatch(r"(?:check\s+cdp\s+tabs|browser\s+cdp\s+tabs)[.?!]*", lower):
            from ..operator.cross_app_operator import CrossAppAutomationOperator
            res = CrossAppAutomationOperator(self.ws).list_cdp_tabs()
            return (f"**Chrome CDP Status:** `{res['status']}` (`tabs_count={res['tabs_count']}`).", "deterministic_cdp_tabs", 0, res)

        m_asm = re.match(r"^assemble\s+short\s*[:\-]\s*(.+)$", cleaned, re.IGNORECASE)
        if m_asm:
            from ..business.media_assembler import MediaAssembler
            res = MediaAssembler(self.ws).assemble_short_bundle(topic=m_asm.group(1).strip())
            return (
                f"Assembled Shorts bundle **`{res['package_id']}`** (`{res['status']}`):\n"
                f"- **Poster PNG:** `{res['poster_path']}`\n"
                f"- **Captions SRT:** `{res['srt_path']}`",
                "deterministic_media_assembled",
                0,
                res,
            )

        m_bt = re.match(r"^backtest\s+([A-Za-z0-9/_-]+)$", cleaned, re.IGNORECASE)
        if m_bt:
            from ..business.market_backtester import MarketFeedAndBacktester
            sym = m_bt.group(1).upper()
            eng = MarketFeedAndBacktester(self.ws)
            try:
                candles = eng.fetch_binance_candles(symbol=sym, limit=80)
                bt = eng.run_sma_backtest(closes=[c["close"] for c in candles], symbol=sym)
                source = "live_binance"
            except Exception:
                # Honest offline synthetic series fallback labeled clearly when offline
                closes = [100.0 + (i * 0.4) + ((i % 5) - 2) * 1.1 for i in range(60)]
                bt = eng.run_sma_backtest(closes=closes, symbol=sym)
                source = "offline_sample_series"
            return (
                f"**Quantitative Backtest (`{bt['symbol']}` · `{source}`):**\n"
                f"- **Trades:** {bt['trades_count']} · **Win Rate:** {bt['win_rate_pct']}%\n"
                f"- **Total Return:** {bt['total_return_pct']}% · **Max Drawdown:** {bt['max_drawdown_pct']}%\n"
                f"- **Profit Factor:** {bt['profit_factor']}",
                "deterministic_market_backtest",
                0,
                {**bt, "data_source": source},
            )

        if re.search(r"\b(?:change|switch|next|set)\s+(?:the\s+)?(?:theme|wallpaper|background|zoro|luffy|one\s+piece)\b", lower):
            theme_key = "gear5_luffy"
            if "zoro" in lower and "moon" in lower:
                theme_key = "zoro_moon"
            elif "zoro" in lower:
                theme_key = "zoro_enma"
            elif "crimson" in lower or "red" in lower or ("luffy" in lower and "gear" not in lower):
                theme_key = "crimson_luffy"
            return (
                f"Switched live **One Piece visual theme** to **`{theme_key}`** — move your cursor over the backdrop to unleash the color Haki layer!",
                "deterministic_theme_changed",
                0,
                {"ui_theme": theme_key},
            )

        # 1j. Stage 12 Full-Laptop Everyday Utilities (URL reader, DOCX/PDF reader, CSV Chart, Zip, Apps, Volume)
        m_url = re.match(r"^(?:read|summarize|fetch)\s+url\s+(https?://\S+)$", cleaned, re.IGNORECASE)
        if m_url:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).summarize_webpage(m_url.group(1))
            return (f"**{res['title']}** (`{res['url']}`)\n\n{res['excerpt']}", "deterministic_url_summary", 0, res)

        m_doc = re.match(r"^read\s+document\s+(.+)$", cleaned, re.IGNORECASE)
        if m_doc:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).read_any_document(Path(m_doc.group(1).strip("`\"'")))
            return (f"**Document (`{res['format']}`):**\n```\n{res['text'][:1500]}\n```", "deterministic_document_read", 0, res)

        m_csv = re.match(r"^chart\s+csv\s+(.+)$", cleaned, re.IGNORECASE)
        if m_csv:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).analyze_csv_and_chart(Path(m_csv.group(1).strip("`\"'")))
            return (
                f"**CSV Analysis & Chart Ready:** {res['rows']} row(s), columns `{', '.join(res['columns'])}`.\n"
                f"Saved chart PNG → `{res['chart_path']}`.",
                "deterministic_csv_chart",
                0,
                res,
            )

        m_zip = re.match(r"^zip\s+(.+)$", cleaned, re.IGNORECASE)
        if m_zip:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).zip_path(Path(m_zip.group(1).strip("`\"'")))
            return (f"Created ZIP archive → `{res['archive_path']}`.", "deterministic_zip_created", 0, res)

        m_unzip = re.match(r"^unzip\s+(.+)$", cleaned, re.IGNORECASE)
        if m_unzip:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).unzip_archive(Path(m_unzip.group(1).strip("`\"'")))
            return (f"Extracted archive cleanly → `{res['dest_dir']}`.", "deterministic_unzip_extracted", 0, res)

        if re.fullmatch(r"(?:running\s+apps|open\s+processes|list\s+running\s+apps)[.?!]*", lower):
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).list_running_apps()
            lines = [f"- **{a.get('ProcessName')}** (PID `{a.get('Id')}`, {a.get('RamMB')} MB)" for a in res["apps"][:10]]
            return (f"**Top Running Windows Apps ({res['count']}):**\n" + ("\n".join(lines) or "- None"), "deterministic_running_apps", 0, res)

        m_vol = re.fullmatch(r"volume\s+(mute|unmute|up|down)[.?!]*", lower)
        if m_vol:
            from ..operator.full_laptop_controller import FullLaptopController
            res = FullLaptopController(self.ws).set_system_volume(m_vol.group(1))
            return (f"Laptop audio volume updated: **`{res['volume_action']}`**.", "deterministic_system_volume", 0, res)

        # Read-only executive review, before broad venture/goal routing.
        if re.fullmatch(
            r"(?:(?:show|give)(?:\s+me)?(?:\s+(?:my|the))?\s+(?:business|executive|ceo)\s+"
            r"(?:status|briefing|review|snapshot)|business\s+snapshot|(?:business|ceo)\s+(?:status|briefing)\s+(?:dikhao|batao)|/business)[.?!]*",
            lower,
        ):
            from ..business.executive_snapshot import build_executive_snapshot, format_executive_snapshot
            report = build_executive_snapshot(self.ws)
            return format_executive_snapshot(report), "deterministic_business_snapshot", 0, {
                "source_states": report["source_states"], "counts": report["counts"],
            }

        # Natural-language reminders (English & Hinglish) via ReminderManager with timed deadline parsing
        m_rem_add = re.match(
            r"^(?:please\s+)?(?:remind\s+me\s+(?:(?:to|about)\s+)?|yaad\s+dilana\s+|reminder\s+(?:add|set|create)[:\s]+)(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_rem_add:
            from ..assistant import ReminderManager

            raw_rem = m_rem_add.group(1).strip()
            rem_title, due_iso, has_explicit_due = _parse_reminder_deadline(raw_rem)
            if not rem_title:
                return ("Sure — what should I remind you about, and when?", "deterministic_reminder_help", 0, {})
            rm = ReminderManager(self.ws, self.ws / "data" / "assistant" / "reminders.json")
            due_dt = datetime.fromisoformat(due_iso.replace("Z", "+00:00"))
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=timezone.utc)
            if has_explicit_due and due_dt <= datetime.now(timezone.utc):
                return (
                    "No reminder saved — that date/time is already in the past. Please specify a future time.",
                    "deterministic_personal_input_required",
                    0,
                    {"saved": False, "past_time_rejected": True},
                )
            rem_id = f"rem_{uuid.uuid4().hex[:8]}"
            before_count = len(rm.deduplicate_active_reminders(exclude_synthetic=False))
            item = rm.add_reminder(
                reminder_id=rem_id,
                title=rem_title,
                target_deadline=due_iso,
                objective_id="companion_chat",
            )
            created_new = len(rm.deduplicate_active_reminders(exclude_synthetic=False)) > before_count
            due_human = datetime.fromisoformat(due_iso).strftime("%Y-%m-%d %H:%M %Z").strip()
            due_note = f"Due: **{due_human}**" if has_explicit_due else f"Defaulted to **+24h ({due_human})** (mention a time like *tomorrow at 9am* to schedule precisely)"
            is_hinglish = "yaad" in lower
            if created_new:
                reply = (
                    f"Done Daksh — yaad rakh liya: **{rem_title}** ({due_note}, `{item.reminder_id}`)."
                    if is_hinglish
                    else f"Done, Daksh — reminder saved: **{rem_title}** ({due_note}, `{item.reminder_id}`)."
                )
            else:
                reply = f"Already saved, Daksh: **{item.title}** ({due_note}, `{item.reminder_id}`)."
            return (
                reply,
                "deterministic_reminder_created",
                0,
                {"reminder": item.to_dict(), "explicit_deadline_parsed": has_explicit_due, "created": created_new},
            )

        if re.search(r"\b(reminders?|yaad\s+dilana|yaad\s+rakhna)\b", lower) and not re.search(r"\btasks?\b", lower) and any(
            k in lower for k in ("show", "list", "my", "mere", "dikhao", "batao", "check", "what", "kya", "any", "pending", "active", "upcoming", "hai")
        ):
            from ..assistant import ReminderManager

            rm = ReminderManager(self.ws, self.ws / "data" / "assistant" / "reminders.json")
            rm.update_all_severities()
            active = rm.deduplicate_active_reminders(exclude_synthetic=True)
            if not active:
                return (
                    "You don't have any active reminders right now. Say *\"remind me tomorrow at 9am to ...\"* or *\"yaad dilana in 2 hours ...\"* anytime!",
                    "deterministic_reminders_list",
                    0,
                    {"count": 0, "reminders": []},
                )
            lines = [f"- **{r.title}** — due `{r.target_deadline[:16].replace('T', ' ')}` (`{r.reminder_id}`)" for r in active[:8]]
            return (
                f"Here are your **{len(active)} active reminder(s)**:\n\n" + "\n".join(lines),
                "deterministic_reminders_list",
                0,
                {"count": len(active), "reminders": [r.to_dict() for r in active[:8]]},
            )

        # Conversational preferences & memory recall (MultiTierMemoryManager + chat history)
        m_pref_store = re.match(
            r"^(?:please\s+)?(?:my\s+preference\s+is\s+|i\s+prefer\s+|always\s+(?=(?:use|reply|answer|speak|format|keep|write|default\s+to)\b)|merko\s+(.+?)\s+pasand\s+hai)(.+)?$",
            cleaned,
            re.IGNORECASE,
        )
        if m_pref_store and len(cleaned) <= 240 and not cleaned.endswith("?"):
            from ..intelligence.memory_manager import MemoryTier, MultiTierMemoryManager

            pref_raw = (m_pref_store.group(1) or m_pref_store.group(2) or "").strip()
            fact = sanitize_text(" ".join(pref_raw.split()))[:300]
            if fact:
                if detect_secret_in_text(fact):
                    return ("Blocked: I won't store secrets or API keys as preferences.", "safety_refusal", 0, {"supported": False})
                mm = MultiTierMemoryManager(self.ws)
                rec_id = mm.store_memory(
                    MemoryTier.LONG_TERM,
                    f"preference/{uuid.uuid4().hex[:8]}",
                    f"Founder preference: {fact}",
                    importance=5,
                    trust_level="founder_preference",
                )
                return (
                    f"Preference saved, Daksh: **{fact}** (`{rec_id}`). I'll keep that in mind across conversations.",
                    "deterministic_preference_saved",
                    0,
                    {"record_id": rec_id, "preference": fact},
                )

        m_mem_store = re.match(r"^(?:please\s+)?(?:remember\s+(?:that\s+)?|yaad\s+rakhna\s+(?:ki\s+)?)(.+)$", cleaned, re.IGNORECASE)
        if m_mem_store and not cleaned.endswith("?"):
            from ..intelligence.memory_manager import MemoryTier, MultiTierMemoryManager

            fact = sanitize_text(" ".join(m_mem_store.group(1).strip().split()))[:400]
            if detect_secret_in_text(fact):
                return ("Blocked: I won't store secrets or API keys in memory.", "safety_refusal", 0, {"supported": False})
            mm = MultiTierMemoryManager(self.ws)
            rec_id = mm.store_memory(
                MemoryTier.PROJECT_CONTEXT,
                f"companion_note/{uuid.uuid4().hex[:8]}",
                fact,
                importance=4,
                trust_level="founder_note",
            )
            return (f"Got it, Daksh — I'll remember: **{fact}** (`{rec_id}`).", "deterministic_memory_saved", 0, {"record_id": rec_id})

        m_mem_recall = re.match(
            r"^(?:what\s+(?:do\s+you\s+remember|did\s+we\s+discuss)\s+(?:about\s+)?|memory\s+(?:check|search)|recall|my\s+preferences)\s*(.*)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_mem_recall:
            from ..intelligence.memory_manager import MultiTierMemoryManager

            q = sanitize_text((m_mem_recall.group(1) or "").strip() or "Founder preference")
            pack = MultiTierMemoryManager(self.ws).build_grounded_context_pack(query=q, max_tokens_budget=500, max_items=4)
            prior_hits = [
                m for m in self.list_messages(limit=40, thread_id=thread_id, lane=lane)
                if q.lower() in str(m.get("content") or "").lower() and m.get("mode") != "user_input"
            ][-3:]
            if not pack.get("items_count") and not prior_hits:
                return (f"I don't have saved memory or recent discussion matching **{q}** yet.", "deterministic_memory_recall", 0, pack)
            parts = []
            if pack.get("items_count"):
                parts.append(f"**Saved Memory ({pack['items_count']}):**\n{pack['context_pack_text'][:550]}")
            if prior_hits:
                parts.append("**Recent Conversations:**\n" + "\n".join(f"- {sanitize_text(str(h.get('content') or ''))[:140]}" for h in prior_hits))
            return ("\n\n".join(parts), "deterministic_memory_recall", 0, {**pack, "chat_hits": len(prior_hits)})

        # Natural personal task listing & grounded status queries (EN + Hinglish) BEFORE engineering proposal routing
        is_personal_task_query = bool(
            re.search(
                r"(?:(?:mere|my|show|list|what(?:\s+are|\s+do\s+i\s+have)?|kya)\s+(?:all\s+)?"
                r"(?:pending\s+|active\s+|today(?:'s)?\s+|aaj\s+ke\s+)?tasks?(?:\s+(?:batao|dikhao|kya\s+hain|pending\s+hain|hain|to\s+do))?"
                r"|what\s+do\s+i\s+have\s+(?:to\s+do|pending)"
                r"|mere\s+pending\s+tasks\s+batao"
                r"|kya\s+kaam\s+pending\s+hai"
                r"|(?:show|list|check)\s+pending\s+tasks)",
                lower,
            )
        ) and not any(w in lower for w in ("prioritize", "rank", "personal task organizer", "backlog", "milestone", "mission", "approval", "proposal"))
        if is_personal_task_query:
            records = self._load_personal_records()
            tasks = records["tasks"]
            rems = records["reminders"]
            if not tasks and not rems:
                return (
                    "You have **0 active personal tasks** and **0 upcoming reminders** saved right now, Daksh. Say *\"add task ...\"* or *\"remind me tomorrow at 9am to ...\"* anytime.",
                    "deterministic_personal_tasks_list",
                    0,
                    {"tasks_count": 0, "reminders_count": 0},
                )
            sections: List[str] = []
            if tasks:
                t_lines = [
                    f"- **{t['title']}** (due `{t['due_label']}`)"
                    for t in tasks[:8]
                ]
                sections.append(f"**Your active tasks ({len(tasks)}):**\n" + "\n".join(t_lines))
            if rems:
                r_lines = [
                    f"- **{r['title']}** (reminder due `{r['due_label']}`)"
                    for r in rems[:6]
                ]
                sections.append(f"**Upcoming reminders ({len(rems)}):**\n" + "\n".join(r_lines))
            return (
                "\n\n".join(sections),
                "deterministic_personal_tasks_list",
                0,
                {"tasks_count": len(tasks), "reminders_count": len(rems), "tasks": tasks[:8], "reminders": rems[:6]},
            )

        # Daily tasks, completion, and grounded schedule retrieval (PersonalObjectivesManager + ReminderManager + DailyScheduleOptimizer)
        is_schedule_query = bool(
            re.fullmatch(
                r"(?:(?:what(?:'s|\s+is|\s+on)\s+my|show|build|plan|check)\s+(?:daily\s+)?(?:schedule|agenda|day)"
                r"|plan\s+my\s+day"
                r"|today(?:'s)?\s+(?:schedule|agenda)"
                r"|do\s+i\s+have\s+anything\s+scheduled(?:\s+today)?"
                r"|(?:aaj\s+(?:mera\s+)?kya\s+schedule(?:\s+hai)?|mera\s+aaj\s+ka\s+schedule(?:\s+batao|\s+kya\s+hai)?|aaj\s+ka\s+schedule(?:\s+batao|\s+dikhao)?|kal\s+ka\s+schedule(?:\s+batao|\s+kya\s+hai)?))[.?!]*",
                lower,
            )
        )
        if is_schedule_query:
            from ..assistant.daily_schedule_optimizer import DailyScheduleOptimizer, TaskCategory as SchedCategory, WorkTask

            records = self._load_personal_records()
            active_objs = records["raw_objectives"]
            active_rems = records["raw_reminders"]
            work_tasks = [
                WorkTask(
                    task_id=o.objective_id,
                    title=o.title,
                    duration_minutes=45,
                    category=SchedCategory.DEEP_WORK,
                    priority=1 if "P1" in str(o.priority) else 2,
                )
                for o in active_objs[:5]
            ] + [
                WorkTask(
                    task_id=r.reminder_id,
                    title=f"Reminder: {r.title}",
                    duration_minutes=20,
                    min_block_minutes=20,
                    category=SchedCategory.SHALLOW,
                    priority=2,
                )
                for r in active_rems[:4]
            ]
            if not work_tasks:
                return (
                    "Your stored schedule is open right now, Daksh — **0 active tasks** and **0 active reminders** are saved. Add one anytime (*\"add task ...\"* or *\"remind me tomorrow at 9am to ...\"*).",
                    "deterministic_daily_schedule",
                    0,
                    {"scheduled_count": 0, "tasks_count": 0, "reminders_count": 0},
                )
            sched = DailyScheduleOptimizer().optimize(tasks=work_tasks, commitments=[])
            today_str = datetime.now().astimezone().strftime("%Y-%m-%d")
            due_today_lines = []
            upcoming_lines = []
            for item in records["tasks"] + records["reminders"]:
                lbl = f"- **{item['title']}** (`{item['kind']}`, due `{item['due_label']}`)"
                if str(item.get("target_deadline") or "").startswith(today_str):
                    due_today_lines.append(lbl)
                else:
                    upcoming_lines.append(lbl)
            header = (
                f"Here is your schedule based on stored records (**{len(records['tasks'])} task(s)**, **{len(records['reminders'])} reminder(s)**):"
            )
            details = []
            if due_today_lines:
                details.append("**Due Today:**\n" + "\n".join(due_today_lines))
            else:
                details.append("**Due Today:** Nothing due today in your saved records.")
            if upcoming_lines:
                details.append("**Upcoming Saved Items:**\n" + "\n".join(upcoming_lines[:6]))
            details.append(sched.format_agenda())
            return (
                header + "\n\n" + "\n\n".join(details),
                "deterministic_daily_schedule",
                0,
                {
                    "scheduled_count": len(sched.blocks),
                    "tasks_count": len(records["tasks"]),
                    "reminders_count": len(records["reminders"]),
                    "report": sched.to_dict(),
                },
            )

        m_nat_task_add = re.match(
            r"^(?:add\s+(?:a\s+)?task|new\s+task|create\s+task)[:\s]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_nat_task_add:
            from ..assistant import PersonalObjectivesManager
            from ..assistant.models import ObjectiveCategory, ObjectivePriority

            raw_t = m_nat_task_add.group(1).strip()
            t_title, t_due, _ = _parse_reminder_deadline(raw_t)
            pm = PersonalObjectivesManager(self.ws, self.ws / "data" / "assistant" / "objectives.json")
            oid = f"TASK-{uuid.uuid4().hex[:6].upper()}"
            obj = pm.create_objective(
                objective_id=oid,
                title=t_title,
                description=raw_t,
                category=ObjectiveCategory.PERSONAL,
                priority=ObjectivePriority.P1_HIGH,
                target_deadline=t_due,
                context_tags=["companion"],
            )
            return (
                f"Task added, Daksh: **{obj.title}** (`{obj.objective_id}`, due `{t_due[:16].replace('T', ' ')}`).",
                "deterministic_personal_task_created",
                0,
                {"objective": obj.to_dict()},
            )

        m_nat_task_done = re.match(
            r"^(?:complete|finish|mark)\s+task\s+([A-Za-z0-9_ .-]{2,80}?)(?:\s+done)?[.!]?$",
            cleaned,
            re.IGNORECASE,
        )
        if m_nat_task_done and "personal task" not in lower:
            from ..assistant import PersonalObjectivesManager
            from ..assistant.models import ObjectiveStatus

            needle = m_nat_task_done.group(1).strip().lower()
            pm = PersonalObjectivesManager(self.ws, self.ws / "data" / "assistant" / "objectives.json")
            match_obj = pm.get_objective(needle.upper()) or next(
                (o for o in pm.list_objectives(status=ObjectiveStatus.ACTIVE) if needle in o.title.lower() or needle == o.objective_id.lower()),
                None,
            )
            if match_obj is None:
                return (f"Couldn't find an active task matching `{needle}`.", "deterministic_personal_input_required", 0, {"updated": False})
            updated = pm.update_status(match_obj.objective_id, ObjectiveStatus.COMPLETED)
            return (f"Completed task **{updated.title}** (`{updated.objective_id}`).", "deterministic_personal_task_updated", 0, {"objective": updated.to_dict()})

        # Natural local document reading & accessible deliverable preview in chat
        m_doc_read = re.match(
            r"^(?:read|open|preview|summarize)\s+(?:file\s+|report\s+|document\s+)?([A-Za-z0-9_./\\-]+\.(?:md|txt|json|csv|html|htm))$",
            cleaned,
            re.IGNORECASE,
        )
        if m_doc_read:
            rel_p = m_doc_read.group(1).strip().strip("`\"'")
            if not _is_safe_rel_path(rel_p):
                return ("Blocked: Path must be a relative path inside the active workspace.", "safety_refusal", 0, {"supported": False})
            target_p = assert_dev_path_contained(self.ws / rel_p, self.ws)
            if not target_p.is_file():
                return (f"File not found in workspace: `{rel_p}`.", "deterministic_document_missing", 0, {"exists": False, "path": rel_p})
            raw_txt = target_p.read_text(encoding="utf-8", errors="replace")
            if detect_secret_in_text(raw_txt):
                return ("Blocked: Secret pattern detected inside file.", "safety_refusal", 0, {"supported": False})
            excerpt = sanitize_text(raw_txt)[:1200]
            return (
                f"Here is the preview for `{rel_p}` ({target_p.stat().st_size} bytes):",
                "deterministic_document_preview",
                0,
                {
                    "deliverable_preview": {
                        "title": Path(rel_p).name,
                        "verified": True,
                        "files": [{"path": rel_p, "bytes": target_p.stat().st_size}],
                        "preview_text": excerpt,
                    }
                },
            )

        # Follow-up preview / resume of recent operator workflow or deliverable
        if re.fullmatch(r"(?:show\s+(?:the\s+)?preview|open\s+(?:the\s+)?report|resume\s+(?:that\s+|the\s+)?workflow)[.?!]*", lower):
            prior_msgs = self.list_messages(limit=12)
            if "resume" in lower:
                wf_id = next(
                    (
                        (m.get("metadata") or {}).get("workflow_id")
                        for m in reversed(prior_msgs)
                        if (m.get("metadata") or {}).get("workflow_id")
                    ),
                    None,
                )
                if wf_id:
                    cleaned = f"resume operator workflow {wf_id}"
                    lower = cleaned.lower()
            else:
                prev_card = next(
                    (
                        (m.get("metadata") or {}).get("deliverable_preview")
                        for m in reversed(prior_msgs)
                        if (m.get("metadata") or {}).get("deliverable_preview")
                    ),
                    None,
                )
                if prev_card:
                    return (
                        f"Opening preview for **{prev_card.get('title', 'Deliverable')}**:",
                        "deterministic_document_preview",
                        0,
                        {"deliverable_preview": prev_card},
                    )

        # Resumable multi-step computer + browser operator workflow via natural conversation
        m_op_resume = re.match(r"^resume\s+operator\s+workflow\s+([A-Za-z0-9_-]{3,64})$", cleaned, re.IGNORECASE)
        if m_op_resume:
            from ..operator import ResumableOperatorWorkflow

            wf_id = m_op_resume.group(1)
            runner = ResumableOperatorWorkflow(self.ws)
            ckpt_p = runner._ckpt_path(wf_id)
            if not ckpt_p.exists():
                return (f"No paused workflow found with ID `{wf_id}`.", "deterministic_operator_error", 0, {"workflow_id": wf_id})
            prev_ckpt = json.loads(ckpt_p.read_text(encoding="utf-8"))
            res = runner.run(
                workflow_id=wf_id,
                source_dir=prev_ckpt["source_dir"],
                output_dir=prev_ckpt["output_dir"],
                browser_target=prev_ckpt.get("browser_target"),
                browser_actions=prev_ckpt.get("browser_actions"),
                authorized=True,
                max_steps_per_run=5,
            )
            deliv = (res.get("stage_outputs") or {}).get("deliverable_creation_and_verification") or {}
            md_rel = deliv.get("md_path")
            preview_txt = (self.ws / md_rel).read_text(encoding="utf-8")[:1200] if md_rel and (self.ws / md_rel).is_file() else ""
            return (
                f"Resumed workflow `{wf_id}` cleanly — status: **{res['status']}** (`{len(res.get('completed_stages', []))}/5` stages).",
                "deterministic_operator_completed",
                0,
                {
                    "workflow_id": wf_id,
                    "workflow_result": res,
                    "deliverable_preview": {
                        "title": f"Operator Deliverable ({wf_id})",
                        "verified": bool(deliv.get("acceptance_verified")),
                        "files": [
                            {"path": deliv.get("md_path"), "sha256": deliv.get("md_sha256")},
                            {"path": deliv.get("json_path"), "sha256": deliv.get("json_sha256")},
                        ],
                        "preview_text": preview_txt,
                    },
                },
            )

        m_op_wf = re.match(
            r"^(?:process\s+files\s+in|run\s+operator\s+workflow\s+(?:on|in))\s+([^\s]+)\s+(?:save\s+to|to|into)\s+([^\s]+)"
            r"(?:\s+(?:and\s+verify|with\s+browser)\s+([^\s]+))?(?:\s+(step-by-step))?$",
            cleaned,
            re.IGNORECASE,
        )
        if m_op_wf:
            from ..operator import ResumableOperatorWorkflow

            src_dir = m_op_wf.group(1).strip("`\"'")
            out_dir = m_op_wf.group(2).strip("`\"'")
            br_target = m_op_wf.group(3).strip("`\"'") if m_op_wf.group(3) else None
            step_mode = bool(m_op_wf.group(4))
            if not _is_safe_rel_path(src_dir) or not _is_safe_rel_path(out_dir) or (br_target and not _is_safe_rel_path(br_target)):
                return ("Blocked: Paths must stay relative inside the active workspace.", "safety_refusal", 0, {"supported": False})
            if not confirm_goal_submit:
                return (
                    f"Ready to discover files in `{src_dir}`, process records, "
                    + (f"verify `{br_target}` in local Chrome, " if br_target else "")
                    + f"and save verified deliverables into `{out_dir}`.",
                    "deterministic_operator_confirmation",
                    0,
                    {
                        "requires_confirmation": True,
                        "suggested_goal": {
                            "title": f"Operator Workflow: {src_dir} -> {out_dir}",
                            "allowed_target_files": [out_dir],
                            "goal_text": cleaned,
                        },
                    },
                )
            wf_id = f"OP-{uuid.uuid4().hex[:8].upper()}"
            runner = ResumableOperatorWorkflow(self.ws)
            try:
                ckpt_p = runner._ckpt_path(wf_id)
                res = runner.run(
                    workflow_id=wf_id,
                    source_dir=src_dir,
                    output_dir=out_dir,
                    browser_target=br_target,
                    authorized=True,
                    max_steps_per_run=2 if step_mode else 5,
                )
                # Persist browser_target on checkpoint for zero-arg resume recovery
                if ckpt_p.exists() and br_target:
                    saved_ck = json.loads(ckpt_p.read_text(encoding="utf-8"))
                    saved_ck["browser_target"] = br_target
                    ckpt_p.write_text(json.dumps(saved_ck, indent=2), encoding="utf-8")
            except Exception as op_exc:
                return (
                    f"Workflow paused cleanly before completion: {op_exc}. Check the input folder/fixture path and retry.",
                    "deterministic_operator_error",
                    0,
                    {"error": str(op_exc)},
                )
            if res.get("status") == "PAUSED_INTERRUPTED":
                return (
                    f"Workflow `{wf_id}` completed `{len(res.get('completed_stages', []))}/5` stages (`{', '.join(res.get('completed_stages', []))}`) and paused safely. Click **Resume Workflow** to finish remaining steps.",
                    "deterministic_operator_paused",
                    0,
                    {
                        "workflow_id": wf_id,
                        "workflow_result": res,
                        "requires_confirmation": True,
                        "suggested_goal": {
                            "title": f"Resume Operator Workflow {wf_id}",
                            "allowed_target_files": [out_dir],
                            "action_label": "Resume Workflow",
                            "goal_text": f"resume operator workflow {wf_id}",
                        },
                    },
                )
            deliv = (res.get("stage_outputs") or {}).get("deliverable_creation_and_verification") or {}
            md_rel = deliv.get("md_path")
            preview_txt = (self.ws / md_rel).read_text(encoding="utf-8")[:1200] if md_rel and (self.ws / md_rel).is_file() else ""
            return (
                f"Completed multi-step workflow `{wf_id}` with verified deliverables:",
                "deterministic_operator_completed",
                0,
                {
                    "workflow_id": wf_id,
                    "workflow_result": res,
                    "deliverable_preview": {
                        "title": f"Operator Deliverable ({wf_id})",
                        "verified": bool(deliv.get("acceptance_verified")),
                        "files": [
                            {"path": deliv.get("md_path"), "sha256": deliv.get("md_sha256")},
                            {"path": deliv.get("json_path"), "sha256": deliv.get("json_sha256")},
                        ],
                        "preview_text": preview_txt,
                    },
                },
            )

        # Conversational business proposal preview with inline confirmation card
        m_biz_prep = re.match(
            r"^(?:prepare\s+(?:a\s+)?(?:business\s+plan|proposal)|create\s+(?:a\s+)?proposal)\s+(?:for\s+)?(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_biz_prep:
            from ..business.ceo_planner import plan_ceo_business_workflow

            req_txt = sanitize_text(m_biz_prep.group(1).strip())
            preview = plan_ceo_business_workflow(self.ws, req_txt, confirm_save=False)
            return (
                f"**Draft Business Plan Preview (`{preview['proposal_id']}`)** for **{preview['client_company']}**\n\n"
                + "\n".join(f"- {d}" for d in preview["deliverables"][:4])
                + "\n\nClick **Confirm & Run** below if you want MILO to queue and build the local prototype.",
                "deterministic_business_confirmation",
                0,
                {
                    "requires_confirmation": True,
                    "suggested_goal": {
                        "title": f"Autonomous Business Workflow: {preview['client_company']}",
                        "allowed_target_files": ["data/business", "data/site_builds"],
                        "goal_text": f"autonomous business workflow: {req_txt}",
                    },
                    "preview": preview,
                },
            )

        # Executive intelligence evaluation + autonomous queue (authenticated founder confirmation + allow_ai required)
        m_exec_wf = re.match(
            r"^\s*executive\s+workflow(?:\s+\[(synthetic|sanitized)\])?[:\s]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_exec_wf:
            from ..business.autonomous_orchestrator import enqueue_authorized_business_workflow
            from ..intelligence.coordinator import AutonomousIntelligenceCoordinator

            cls_tag = (m_exec_wf.group(1) or "").lower()
            p_class = (
                "synthetic_non_sensitive"
                if cls_tag == "synthetic"
                else ("sanitized_architecture_summary" if cls_tag == "sanitized" else None)
            )
            if not confirm_goal_submit:
                return (
                    "Founder confirmation required (`confirm_goal_submit=True`) to plan and enqueue an intelligent autonomous workflow.",
                    "deterministic_ceo_input_required",
                    0,
                    {"queued": False, "confirmation_required": True},
                )
            if not allow_ai:
                return (
                    "**Executive Workflow (`SKIPPED_ALLOW_AI_DISABLED`):**\nAI invocation is disabled (`allow_ai=False`); workflow not queued.",
                    "deterministic_executive_evaluation",
                    0,
                    {"queued": False, "model_reasoning": {"status": "SKIPPED_ALLOW_AI_DISABLED", "cost_usd": 0.0}},
                )
            req_text = m_exec_wf.group(2).strip()
            eval_res = AutonomousIntelligenceCoordinator(workspace_root=self.ws).evaluate_executive_opportunity(
                req_text,
                confirm_save=False,
                complex_decision=True,
                founder_authorized=True,
                allow_ai=allow_ai,
                payload_classification=p_class,
            )
            mr = eval_res.get("model_reasoning") or {}
            v_plan = eval_res.get("validated_action_plan")
            if mr.get("status") != "COMPLETED" or not v_plan:
                err = eval_res.get("action_plan_error") or mr.get("error") or mr.get("status") or "Missing valid structured action plan."
                return (
                    f"**Executive Workflow Blocked (`{mr.get('status')}`):** {err}",
                    "deterministic_executive_evaluation",
                    int(mr.get("total_tokens") or 0),
                    {"queued": False, **eval_res},
                )
            ckpt = enqueue_authorized_business_workflow(
                self.ws,
                req_text,
                structured_action_plan=v_plan,
                plan_source="model_generated_validated",
                suppress_external_feedback=True,
            )
            return (
                f"**Intelligent Autonomous Workflow Queued (`{ckpt['project_id']}`):** `{ckpt['status']}` "
                f"(plan_sha256=`{ckpt['action_plan_sha256'][:12]}...`, supervisor will execute to founder review).",
                "autonomous_business_workflow_queued",
                int(mr.get("total_tokens") or 0),
                {"queued": True, "checkpoint": ckpt, "evaluation": eval_res},
            )

        # Executive intelligence evaluation (explicit privacy classification + founder confirmation required)
        m_exec_eval = re.match(
            r"^\s*executive\s+evaluate(?:\s+\[(synthetic|sanitized)\])?[:\s]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_exec_eval:
            from ..intelligence.coordinator import AutonomousIntelligenceCoordinator

            cls_tag = (m_exec_eval.group(1) or "").lower()
            p_class = (
                "synthetic_non_sensitive"
                if cls_tag == "synthetic"
                else ("sanitized_architecture_summary" if cls_tag == "sanitized" else None)
            )
            if not confirm_goal_submit:
                return (
                    "Founder confirmation required (`confirm_goal_submit=True`) for executive Groq evaluation.",
                    "deterministic_ceo_input_required",
                    0,
                    {"evaluated": False, "confirmation_required": True},
                )
            if not allow_ai:
                return (
                    "**Executive Evaluation (`SKIPPED_ALLOW_AI_DISABLED`):**\nAI invocation is disabled (`allow_ai=False`); deterministic baseline only.",
                    "deterministic_executive_evaluation",
                    0,
                    {"model_reasoning": {"status": "SKIPPED_ALLOW_AI_DISABLED", "model": None, "cost_usd": 0.0}},
                )
            res = AutonomousIntelligenceCoordinator(workspace_root=self.ws).evaluate_executive_opportunity(
                m_exec_eval.group(2).strip(),
                confirm_save=False,
                complex_decision=True,
                founder_authorized=True,
                allow_ai=allow_ai,
                payload_classification=p_class,
            )
            mr = res.get("model_reasoning") or {}
            return (
                f"**Executive Evaluation (`{mr.get('status')}`):**\n{mr.get('reasoning') or mr.get('error') or 'Deterministic baseline only.'}",
                "deterministic_executive_evaluation",
                int(mr.get("total_tokens") or 0),
                res,
            )

        # Bounded autonomous business execution workflow -> enqueue for persistent supervisor when founder-approved
        m_auto = re.match(r"^\s*autonomous\s+business\s+workflow[:\s]+(.+)$", cleaned, re.IGNORECASE)
        if m_auto:
            from ..business.autonomous_orchestrator import enqueue_authorized_business_workflow

            if not confirm_goal_submit:
                return (
                    "Founder confirmation required (`confirm_goal_submit=True`) to enqueue autonomous business workflow.",
                    "deterministic_ceo_input_required",
                    0,
                    {"queued": False, "confirmation_required": True},
                )
            try:
                ckpt = enqueue_authorized_business_workflow(self.ws, m_auto.group(1).strip())
                return (
                    f"**Autonomous Business Workflow Queued (`{ckpt['project_id']}`):** `{ckpt['status']}` (resident supervisor will execute).",
                    "deterministic_autonomous_business_queued",
                    0,
                    ckpt,
                )
            except PermissionError as exc:
                return f"Blocked: {sanitize_text(str(exc))}", "safety_refusal", 0, {"status": "BLOCKED"}
            except Exception as exc:
                return f"Autonomous workflow error: {sanitize_text(str(exc))}", "deterministic_coo_error", 0, {"error": str(exc)}

        # Read-only / preview-first AI CEO business workflow planner.
        m_ceo = re.match(
            r"^\s*(?:plan\s+business\s+idea|ceo\s+plan|draft\s+client\s+proposal)[:\s]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_ceo:
            return self._execute_ceo_business_workflow(m_ceo.group(1).strip(), confirm_save=confirm_goal_submit)

        # COO project execution: convert milestones & execute next eligible local task
        m_coo = re.fullmatch(
            r"coo\s+(convert|execute)\s+project\s+([A-Za-z0-9_-]{3,80})",
            cleaned,
            re.IGNORECASE,
        )
        if m_coo:
            from ..business.coo_executor import COOProjectExecutor

            ex = COOProjectExecutor(self.ws)
            act, pid = m_coo.group(1).lower(), m_coo.group(2)
            try:
                res = ex.convert_milestones_to_tasks(pid) if act == "convert" else ex.execute_next_task(pid)
                return (
                    f"**COO Project Execution (`{pid}`, `{act}`):** `{res.get('status', 'OK')}`",
                    "deterministic_coo_execution",
                    0,
                    res,
                )
            except Exception as exc:
                return f"COO execution error: {sanitize_text(str(exc))}", "deterministic_coo_error", 0, {"error": str(exc)}

        # Read-only integrated daily priorities and reminders (UDEV3 + Q3 Hinglish/English paraphrases).
        # Match the whole request so other operator and mutation intents remain unchanged.
        if re.fullmatch(
            r"(?:(?:show|give|list)(?:\s+me)?(?:\s+(?:my|the))?\s+"
            r"(?:integrated\s+briefing\s+digest|(?:daily\s+)?priorities\s+and\s+reminders)"
            r"|what\s+are\s+my\s+(?:daily\s+)?priorities\s+and\s+reminders"
            r"|aaj\s+(?:ke|ki)\s+(?:priorities\s+aur\s+reminders|briefing)(?:\s+(?:dikhao|batao))?"
            r"|mere\s+(?:tasks|priorities)\s+aur\s+reminders\s+(?:dikhao|batao)"
            r"|daily\s+digest\s+(?:dikhao|batao)"
            r"|/digest)[.?!]*",
            lower,
        ):
            return self._execute_integrated_digest()

        # Explicit, local personal workflows (English + Hinglish). Do not fall through to venture execution
        # when a reminder's time, date, or requested action is ambiguous or invalid.
        if re.match(r"^(?:remind me to|yaad dilana|mujhe\b.*\byaad\s+dil(?:a|ana|a\s+dena)|.+\bka\s+reminder\b)(?:\s|$)", lower):
            return self._execute_timed_reminder(cleaned)
        m_due_task = re.fullmatch(
            r"(?:add\s+personal\s+task|personal\s+task\s+add\s+karo|naya\s+personal\s+task)[:\s]+(.+?)\s+(?:due|tak)\s+(.+)",
            cleaned,
            re.IGNORECASE,
        )
        if m_due_task:
            return self._execute_dated_personal_task(m_due_task.group(1), m_due_task.group(2))
        m_task_status = re.fullmatch(
            r"(?:(complete|reopen)\s+personal\s+task\s+([A-Za-z0-9_-]{1,100})"
            r"|personal\s+task\s+([A-Za-z0-9_-]{1,100})\s+(complete|reopen)\s+karo)[.!]?",
            cleaned,
            re.IGNORECASE,
        )
        if m_task_status:
            action = (m_task_status.group(1) or m_task_status.group(4)).lower()
            oid = m_task_status.group(2) or m_task_status.group(3)
            return self._execute_personal_task_status(action, oid)
        if re.fullmatch(r"(?:complete|reopen)\s+personal\s+task[.?!]*", lower):
            return (
                "Clarification needed: specify which personal task ID to update, e.g. `complete personal task TASK-123`.",
                "deterministic_personal_input_required",
                0,
                {"updated": False, "clarification_required": True},
            )

        # 1a-0. Consolidated multi-step computer workflow (discovery + optional browser/UIA + confirmed report)
        m_cw = re.fullmatch(
            r"(?:consolidate\s+computer\s+workflow|run\s+computer\s+report\s+workflow)\s+"
            r"from\s+([^\s]+)\s+for\s+(.+?)"
            r"(?:\s+html\s+([^\s]+))?"
            r"(?:\s+txt\s+([^\s]+))?"
            r"\s+into\s+([^\s]+)",
            cleaned,
            re.IGNORECASE,
        )
        if m_cw:
            return self._execute_consolidated_computer_workflow(
                search_dir=m_cw.group(1).strip("`\"'"),
                query=m_cw.group(2).strip("`\"'"),
                html_fixture=m_cw.group(3).strip("`\"'") if m_cw.group(3) else None,
                txt_fixture=m_cw.group(4).strip("`\"'") if m_cw.group(4) else None,
                report_path=m_cw.group(5).strip("`\"'"),
                confirm_write=confirm_goal_submit,
            )

        # 1a. Multi-step consolidated operator workflow: discover -> analyze -> create local output
        pipe_intent = self._parse_operator_pipeline_intent(cleaned)
        if pipe_intent is not None:
            return self._execute_operator_pipeline(cleaned, pipe_intent)

        # 1b. Natural-language operator workflow: inspect folder + reconcile tasks + write Markdown briefing
        op_intent = self._parse_operator_briefing_intent(cleaned)
        if op_intent is not None:
            return self._execute_operator_briefing(cleaned, op_intent)

        # 1c. Natural-language operator workflow: local document discovery (bounded search + excerpts)
        disc_intent = self._parse_operator_discovery_intent(cleaned)
        if disc_intent is not None:
            return self._execute_operator_discovery(cleaned, disc_intent)

        # 1d. Natural-language operator workflow: reversible local file organization (preview + approved copy)
        org_intent = self._parse_file_organize_intent(cleaned)
        if org_intent is not None:
            return self._execute_file_organize(cleaned, org_intent, confirm_apply=confirm_goal_submit)

        # 1e. Scoped local HTML fixture browser workflow (Q6)
        m_browser = re.search(r"\b(?:inspect|browse|open)\s+local\s+(?:html|fixture)\s+([^\s]+)", cleaned, re.IGNORECASE)
        if m_browser:
            return self._execute_scoped_browser_fixture(m_browser.group(1).strip("`\"'."))

        # 1e-2. Scoped local Windows Notepad UIA document inspection (Q7)
        m_uia = re.search(r"\b(?:inspect|open)\s+notepad\s+(?:fixture|doc|file)\s+([^\s]+)", cleaned, re.IGNORECASE)
        if m_uia:
            return self._execute_scoped_notepad_uia(m_uia.group(1).strip("`\"'."))

        # 1f. Personal task organizer intent (Q8 + UDEV2/Q3 paraphrase)
        if re.search(
            r"\b(?:(?:prioritize|show|list)\s+(?:my\s+)?personal\s+tasks|what\s+are\s+my\s+top\s+priorities|show\s+my\s+priorities|mere\s+personal\s+tasks\s+(?:dikhao|batao))\b",
            lower,
        ):
            return self._execute_personal_task_plan()
        m_add_task = re.match(
            r"^\s*(?:add\s+personal\s+task|personal\s+task\s+add\s+karo|naya\s+personal\s+task)[:\s]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_add_task:
            return self._execute_add_personal_task(m_add_task.group(1).strip())

        # 1g. Persistent task memory & decision recording/retrieval (Q9 + UDEV2 + Q4)
        m_rem_dec = re.match(
            r"^\s*(?:remember\s+decision|save\s+decision|decision\s+record\s+karo)[:\s]+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_rem_dec:
            return self._execute_remember_decision(m_rem_dec.group(1).strip())
        m_mem = re.search(
            r"(?:recall\s+task\s+memory|recall\s+context|search\s+project\s+memory|task\s+history\s+query|what\s+did\s+we\s+complete\s+for|what\s+tasks\s+did\s+we\s+finish\s+for|what\s+did\s+we\s+decide\s+about|pichle\s+tasks\s+aur\s+decisions\s+dikhao)\s+(.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m_mem:
            return self._execute_task_memory_query(m_mem.group(1).strip("`\"'.?!"))

        # 1h. Self-development backlog selection (Q10 + UDEV2 paraphrase)
        if re.search(r"\b(?:select|prioritize|rank)\s+(?:(?:self[-\s]?dev|development)\s+backlog)\b", lower):
            return self._execute_self_dev_backlog_selection()

        # 2a. Deterministic website builder / autonomous dev loop query
        is_outreach_context = bool(re.search(
            r"\b(?:client|clients|customer|customers|costomer|costomers|suromer|suromers|lead|leads|cold\s*e?mail|cold\s*mail|outreach|freelanc\w*|shortlist|pitch|prospect)\b",
            lower,
        ))
        if not is_outreach_context and re.search(r"\b(build website|generate website|fashion website|aurelia website|site preview|autonomous dev loop|nova horology)\b", lower):
            from ..site_builder.orchestrator import SiteBuilderOrchestrator
            orch = SiteBuilderOrchestrator(workspace_root=self.ws)
            latest = orch.list_sites()
            is_new = any(w in lower for w in ("new", "generate", "rebuild", "build", "run", "start"))

            if is_new or "nova" in lower:
                brand = "NOVA HOROLOGY" if "nova" in lower else "AURELIA"
                if confirm_goal_submit:
                    submitted = self._submit_goal(f"Build website for {brand}", "autonomous_dev_loop", True)
                    ms = submitted.get("milestone") or {}
                    return (
                        f"**Autonomous Development Loop Initiated**\n\n"
                        f"Submitted approved milestone `{ms.get('milestone_id')}` for **{brand}** "
                        f"with {len(ms.get('subtasks', []))} bounded subtasks:\n"
                        "- 1. Requirements\n- 2. Implementation (<=1 AI call)\n- 3. Isolated Testing & Sandbox\n- 4. Browser QA & Responsive Screenshots\n- 5. Evidence Manifest\n- 6. Review & 3-Beep Alert\n\n"
                        f"Resident supervisor is now executing in background without further prompts.",
                        "deterministic_goal_submitted",
                        0,
                        {"submitted_milestone_id": ms.get("milestone_id"), "goal_key": "autonomous_dev_loop"},
                    )
                return (
                    f"**Autonomous Development Mission Proposal — {brand}**\n\n"
                    "Ready to execute 6-step bounded autonomous development pipeline:\n"
                    "1. **Requirements**: Persist typed brand invariants and UX specifications\n"
                    "2. **Implementation**: Generate semantic HTML5, CSS Grid/Flexbox, and JS via AI worker ($0.00 spend)\n"
                    "3. **Isolated Testing**: Static security/a11y validation, deterministic repairs, Win32 AppContainer\n"
                    "4. **Browser QA**: Loopback preview server, responsive screenshots (Desktop, Tablet, Mobile)\n"
                    "5. **Evidence**: File hashes, $0.00 model receipts, and delivery report\n"
                    "6. **Review**: Finalize PREVIEW_READY state and trigger 3-beep audible alert\n\n"
                    "One-click founder confirmation is required before queuing. Click 'Confirm & Queue Goal' below.",
                    "deterministic_goal_preview",
                    0,
                    {
                        "requires_confirmation": True,
                        "suggested_goal": {
                            "goal_text": f"Build website for {brand}",
                            "goal_key": "autonomous_dev_loop",
                            "title": f"Autonomous Website Build — {brand}",
                            "allowed_target_files": ["data/site_builds/"],
                        },
                    },
                )
            if latest:
                top = latest[0]
                return (
                    f"**MILO Autonomous Website Builder**\n\n"
                    f"- **Brand:** {top.brand_name}\n"
                    f"- **Status:** {top.status}\n"
                    f"- **Staged Files:** {len(top.files)} files staged in AppContainer sandbox\n"
                    f"- **Preview URL:** {top.preview_url or 'Offline'}\n"
                    f"- **Screenshots:** {', '.join(top.screenshots) if top.screenshots else 'None'}\n\n"
                    f"To generate a new version, click 'Generate Fashion Website' on the Mission Control home card or ask 'Build website for Nova Horology'.",
                    "deterministic_site_info",
                    0,
                    {"site_id": top.site_id, "preview_url": top.preview_url},
                )

        # 2b. Unified natural-language objective intake & intelligent capability routing
        if re.search(r"\b(execute\s+vertical\s+slice|run\s+unified\s+slice|research\s+portal)\b", lower) or re.search(r"\b(p[0-3]|#\w+|by \d{4}-\d{2}-\d{2})\b", lower):
            try:
                from ..router.capability_router import CapabilityRouter, CapabilityType
                plan = CapabilityRouter.route_objective(cleaned)

                if confirm_goal_submit:
                    from ..assistant.vertical_slice_coordinator import IntegratedVerticalSliceCoordinator
                    coord = IntegratedVerticalSliceCoordinator(self.ws)
                    res = coord.execute_vertical_slice(cleaned, source_label="control_room_chat")
                    return (
                        f"**MILO Unified Execution Completed — {res.brand_name}**\n\n"
                        f"- **Objective ID:** `{res.objective_id}`\n"
                        f"- **Task ID:** `{res.task_id}` (`{res.model_routing_tier}`)\n"
                        f"- **Industry Spec:** `{res.industry}`\n"
                        f"- **Deliverable Directory:** `{res.dist_dir}`\n"
                        f"- **Real Browser QA:** {len(res.viewports_verified)} viewports verified ({', '.join(res.viewports_verified)})\n"
                        f"- **Screenshots:** Desktop ({res.screenshot_sizes.get('desktop', 0):,} B), Tablet ({res.screenshot_sizes.get('tablet', 0):,} B), Mobile ({res.screenshot_sizes.get('mobile', 0):,} B)\n"
                        f"- **Scheduled Reminders:** {res.scheduled_reminders_dispatched} dispatched to delivery history\n"
                        f"- **Anti-Promotion Gate:** `founder_approved: {res.founder_approved}` (Staged for review)\n"
                        f"- **Campaign Status:** `{res.campaign_ledger_status}` (Ledger updated)\n"
                        f"- **Durable Report:** `{res.durable_report_path}`",
                        "deterministic_unified_executed",
                        0,
                        {
                            "objective_id": res.objective_id,
                            "task_id": res.task_id,
                            "site_id": res.site_id,
                            "screenshots": res.screenshots,
                            "campaign_status": res.campaign_ledger_status,
                        },
                    )

                return (
                    f"**MILO Unified Capability Routing Proposal**\n\n"
                    f"Parsed Founder Objective:\n"
                    f"- **Primary Capability:** `{plan.primary_capability.value}`\n"
                    f"- **Secondary Capabilities:** {', '.join(f'`{c.value}`' for c in plan.secondary_capabilities) or 'None'}\n"
                    f"- **Execution Fidelities:** {', '.join(f'`{f.value}`' for f in plan.required_fidelities)}\n"
                    f"- **Routing Reason:** {plan.routing_reason}\n"
                    f"- **Estimated Model Spend:** ${plan.estimated_cost_usd:.2f} (Tier 1 Free-First)\n"
                    f"- **Target Modules:** {', '.join(f'`{m}`' for m in plan.target_modules)}\n\n"
                    "One-click founder confirmation is required before execution. Click 'Confirm & Queue Goal' or confirm via Chat.",
                    "deterministic_unified_proposal",
                    0,
                    {
                        "requires_confirmation": True,
                        "suggested_goal": {
                            "goal_text": cleaned,
                            "goal_key": "unified_vertical_slice",
                            "title": f"Execute Unified Slice — {plan.primary_capability.value}",
                            "plan": plan.to_dict(),
                        },
                    },
                )
            except Exception as ex:
                logger.warning(f"Error in unified capability routing: {ex}")

        # 2c. Conversational goal detection (always deterministic allowlist check)
        try:
            matched_goal = resolve_allowed_goal(cleaned)
        except GoalValidationError:
            matched_goal = None

        if matched_goal is not None:
            if confirm_goal_submit:
                submitted = self._submit_goal(cleaned, matched_goal.goal_key, True)
                ms = submitted.get("milestone") or {}
                return (
                    f"Submitted approved milestone '{ms.get('milestone_id')}' ({matched_goal.title}) "
                    f"with {len(ms.get('subtasks', []))} bounded subtask(s). Current state: {ms.get('state')}. "
                    "Background supervision will progress permitted deterministic steps and pause at the approval gate.",
                    "deterministic_goal_submitted",
                    0,
                    {"submitted_milestone_id": ms.get("milestone_id"), "goal_key": matched_goal.goal_key},
                )
            return (
                f"Matched allowlisted self-development goal '{matched_goal.goal_key}' targeting: "
                f"{', '.join(matched_goal.allowed_target_files)}.\n"
                "Confirmation is required before queuing any work. Click 'Confirm & Queue Goal' below or submit via Goal Intake.",
                "deterministic_goal_preview",
                0,
                {
                    "requires_confirmation": True,
                    "suggested_goal": {
                        "goal_text": cleaned,
                        "goal_key": matched_goal.goal_key,
                        "title": matched_goal.title,
                        "allowed_target_files": list(matched_goal.allowed_target_files),
                    },
                },
            )

        # 2b. Deterministic mission briefing query
        if re.search(r"\b(briefing|mission briefing|daily briefing)\b", lower) or lower.startswith("/briefing"):
            from ..briefing.mission_briefing import BriefingManager
            mgr = BriefingManager(workspace_root=self.ws)
            b = mgr.get_latest_briefing()
            if b is None or any(w in lower for w in ("new", "generate", "fresh", "update", "run")):
                b = mgr.generate_briefing(generation_type="ON_DEMAND", force=True)
            return (
                b.narrative,
                "deterministic_briefing",
                0,
                {"briefing_id": b.briefing_id, "generation_type": b.generation_type},
            )

        # 3. Deterministic autonomy & capability transparency queries
        is_open_ended_ai_query = bool(
            allow_ai
            and (
                _FOLLOWUP_RE.match(lower)
                or re.search(
                    r"\b(explain|plan|compare|suggest|recommend|strategy|roadmap|analyze|analyse|write|design|prioritize|why does|how does)\b",
                    lower,
                )
            )
        )
        if (
            re.search(r"\b(?:milo'?s?\s+)?(?:autonomy\s+boundaries|autonomy\s+mode|sandbox\s+status|capability\s+truth)\b", lower)
            or (re.search(r"\bmilo\b", lower) and re.search(r"\b(autonomy|boundaries|boundary)\b", lower))
            or (not is_open_ended_ai_query and re.search(r"\b(autonomy|sandbox\s+status)\b", lower))
        ):
            appcontainer_ok = False
            try:
                from ..self_dev.isolation import OSIsolationManager
                host_caps = OSIsolationManager(self.ws).inspect_host_capabilities()
                appcontainer_ok = bool(host_caps.get("win32_appcontainer_supported"))
            except Exception:
                host_caps = {}
            eligible_list: List[str] = []
            held_list: List[str] = []
            try:
                from ..security.local_credential_store import LocalCredentialStore
                inv = LocalCredentialStore(self.ws).presence_inventory(probe_runtime=True)
                for p in (inv.get("providers") or {}).values():
                    label = f"{p.get('display_name') or p.get('provider_id')} ({p.get('default_model')})"
                    if p.get("eligible"):
                        eligible_list.append(label)
                    elif p.get("credential_present"):
                        held_list.append(f"{label}: {p.get('block_reason') or 'held'}")
            except Exception:
                pass
            sandbox_line = (
                "Win32 zero-capability AppContainer + Kernel JobObject sandbox operational."
                if appcontainer_ok
                else "Win32 AppContainer unavailable; path-contained validation only."
            )
            elig_text = ", ".join(eligible_list) if eligible_list else "none currently eligible"
            held_text = "; ".join(held_list) if held_list else "none"
            return (
                f"**Current Capability Truth (`{self.ws.name}`):**\n"
                f"- **Sandbox Isolation:** {sandbox_line}\n"
                "- **Operator & Queue Workflows:** Zero-token local discovery, reversible file organization, Markdown briefings, `TaskStore`, and `QuotaRecoveryController` cooldown/reset recovery.\n"
                "- **Task-Aware Router:** `CapabilityRouter` selects provider/tier with privacy-first routing (`PUBLIC_SYNTHETIC` / `INTERNAL_WORKSPACE` / `CONFIDENTIAL_PRIVATE`).\n"
                f"- **Provider Eligibility:** Eligible: {elig_text} | Held: {held_text}\n"
                "- **Approval-Gated & Unapplied:** Code proposals remain unapplied until explicit founder sign-off in Approvals.\n"
                "- **Hard Boundaries:** No arbitrary OS shell execution, no production writes to `E:\\MILO`, and no bypassing quota holds or paid fallback.",
                "deterministic_autonomy",
                0,
                {
                    "supported": True,
                    "win32_appcontainer_supported": appcontainer_ok,
                    "eligible_providers": eligible_list,
                    "held_providers": held_list,
                },
            )

        # 4. Deterministic engineering approval / M4 proposal / blocker queries
        if re.search(r"\b(pending\s+approvals?|pending\s+proposals?|approve\s+proposal|reject\s+proposal|m4\s+(?:proposal|gate|status|control|milestone)|get_stats|blocked\s+tasks?|milestone\s+gate|pending\s+code|pending\s+dev)\b", lower):
            act_props = [p for p in pending_props if "DEMO" not in str(p.get("proposal_id") or "").upper()]
            demo_props = [p for p in pending_props if "DEMO" in str(p.get("proposal_id") or "").upper()]
            gates = snapshot.get("pending_subtask_gates", [])
            prop_lines = [
                f"- **{p.get('title') or p['proposal_id']}** (`{p['proposal_id']}`) — touches {', '.join(f'`{t}`' for t in (p.get('target_files') or ['read-only']))}"
                for p in act_props
            ] or ["- No actionable code proposals currently pending."]
            if demo_props:
                prop_lines.append(f"- Plus {len(demo_props)} historical demo entry/entries preserved in Approvals.")
            return (
                f"You currently have **{len(act_props)} actionable proposal(s)** and **{len(gates)} milestone gate(s)** waiting for sign-off:\n\n"
                + "\n".join(prop_lines)
                + "\n\n**Why it is paused at the gate:**\n"
                "- Modifying trusted workspace files requires explicit founder confirmation (`Approve` / `Reject`) in Activity.\n"
                "- Staged patch testing runs inside an isolated disposable Win32 AppContainer snapshot without altering live files.",
                "deterministic_approvals",
                0,
                {"pending_proposals_count": len(pending_props), "actionable_proposals_count": len(act_props)},
            )

        # Contextual follow-up handling (references previous assistant turn within same thread/lane)
        if _FOLLOWUP_RE.match(lower) and not (allow_ai and self._ai_responder is not None):
            prior_msgs = self.list_messages(limit=6, thread_id=thread_id, lane=lane)
            last_milo = next((m for m in reversed(prior_msgs) if m.get("role") == "milo"), None)
            if last_milo:
                prev_mode = str(last_milo.get("mode") or "")
                if "reminder" in prev_mode:
                    from ..assistant import ReminderManager
                    rm = ReminderManager(self.ws, self.ws / "data" / "assistant" / "reminders.json")
                    active = rm.update_all_severities()
                    return (
                        f"You currently have **{len(active)} active reminder(s)**. Say *\"remind me to <task>\"* to add another.",
                        "deterministic_contextual_followup",
                        0,
                        {"followup_mode": prev_mode},
                    )
                if "business" in prev_mode:
                    from ..business.executive_snapshot import build_executive_snapshot, format_executive_snapshot
                    report = build_executive_snapshot(self.ws)
                    return format_executive_snapshot(report), "deterministic_contextual_followup", 0, {"followup_mode": prev_mode}
                return (
                    "Here's where things stand right now: you can open **My Day**, **Business**, or **Activity**, or ask me to set a reminder or check your schedule.",
                    "deterministic_contextual_followup",
                    0,
                    {"followup_mode": prev_mode},
                )

        # 5. Deterministic engineering summary / milestone / recent task results queries
        if (
            re.search(
                r"\b(?:milo'?s?\s+(?:summary|progress|status\s+summary)|milestone(?:\s+summary|\s+status|\s+results?)?|mission\s+(?:summary|briefing|status|progress)|task\s+results?|recent\s+results?|execution\s+ledger|what\s+(?:did\s+milo|has\s+milo)\s+accomplish|engineering\s+progress)\b",
                lower,
            )
            and not (
                is_open_ended_ai_query
                and any(x in lower for x in ("summarize", "summary of ", "write a summary", "executive summary", "mission statement"))
            )
        ):
            sdata = self._get_summary(None)
            comp = ", ".join(sdata.get("completed_autonomously") or ["none recorded"])
            blk = ", ".join(sdata.get("remains_blocked") or ["none"])
            recent_lines = [
                f"- `{r.get('task_id')}` · {'verified' if r.get('success') else 'failed'} · {r.get('total_tokens', 0)} tok"
                for r in recent[:4]
            ] or ["- No recent executions recorded."]
            return (
                f"**Latest self-development mission:** `{sdata.get('milestone_id') or 'none'}` (`{sdata.get('milestone_state') or '-'}`)\n\n"
                f"- **Completed without intervention:** {comp}\n"
                f"- **Still gated:** {blk}\n"
                f"- **Next founder decision:** {sdata.get('decision_required')} (`{sdata.get('proposal_id') or 'none'}`)\n\n"
                "**Recent execution ledger:**\n" + "\n".join(recent_lines),
                "deterministic_summary",
                0,
                {"milestone_id": sdata.get("milestone_id")},
            )

        # 6. Ordinary greetings ALWAYS handled locally at 0 model calls (no unnecessary AI dispatch)
        is_short_greeting = bool(_SIMPLE_GREETING_RE.match(lower))
        if is_short_greeting:
            is_hinglish = any(m in lower for m in _HINGLISH_GREETING_MARKERS)
            is_thanks = any(w in lower for w in ("thanks", "thank you", "shukriya", "dhanyawad"))
            if is_thanks:
                reply = (
                    "Koi baat nahi, Daksh! Jab bhi zaroorat ho bataiye — main yahin hoon."
                    if is_hinglish
                    else "Anytime, Daksh! Just let me know whenever you need a hand."
                )
            else:
                reply = (
                    "Hey Daksh! Main bilkul theek hoon — batao aaj kis cheez mein madad karun? Aap reminders, schedule, business, ya koi bhi sawaal pooch sakte ho."
                    if is_hinglish
                    else "Hey Daksh! I'm doing well and ready to help. What's on your mind today — your schedule, a reminder, business, or thinking something through?"
                )
            return (
                reply,
                "deterministic_greeting",
                0,
                {"greeting_language": "hinglish" if is_hinglish else "en"},
            )

        if not is_open_ended_ai_query and _PROVIDER_QUOTA_QUERY_RE.search(lower):
            try:
                from ..security.local_credential_store import LocalCredentialStore
                inv = LocalCredentialStore(self.ws).presence_inventory(probe_runtime=True)
                provs = inv.get("providers") or {}
                elig = [p.get("display_name") or k for k, p in provs.items() if p.get("eligible")]
                held = [
                    f"{p.get('display_name') or k} ({p.get('block_reason') or 'held'})"
                    for k, p in provs.items()
                    if p.get("credential_present") and not p.get("eligible")
                ]
                return (
                    f"**Provider & Quota Status (`{snapshot.get('economy_mode', 'UNKNOWN')}`):**\n"
                    f"- **Eligible providers:** {', '.join(elig) if elig else 'None'}\n"
                    f"- **Held providers:** {'; '.join(held) if held else 'None'}",
                    "deterministic_provider_status",
                    0,
                    {"eligible_providers": elig, "held_providers": held},
                )
            except Exception:
                pass
        is_milo_status_ask = bool(
            re.fullmatch(
                r"(?:status|health|runner\s+status|quota|are\s+you\s+(?:alive|working|idle|paused|stopped|there)|what\s+are\s+you\s+doing|kya\s+kar\s+rahe\s+ho)[?!.\s]*",
                lower,
            )
            or (
                re.search(r"\b(?:milo|supervisor|daemon|runner|worker|bot|server|companion)\b", lower)
                and re.search(r"\b(status|doing|health|runner|quota|pause|paused|stop|stopped|idle|working|alive)\b", lower)
            )
        )
        if not is_open_ended_ai_query and is_milo_status_ask:
            runner_state = health.get("state", "STOPPED")
            active_ms = health.get("active_milestone_id")
            mode = snapshot.get("economy_mode", "UNKNOWN")
            act_props = [p for p in pending_props if "DEMO" not in str(p.get("proposal_id") or "").upper()]
            act_gates = list(snapshot.get("pending_subtask_gates") or [])
            waiting_cnt = len(act_props) + len(act_gates)
            paused_flag = bool(ctrl.get("paused"))
            stopped_flag = bool(ctrl.get("stopped_by_founder"))
            if stopped_flag:
                headline = "I'm stopped right now — nothing is running in the background."
                milo_st = "done"
            elif paused_flag:
                headline = "I'm paused on background work (free-tier quota protection)."
                milo_st = "done"
            elif active_ms or runner_state == "RUNNING":
                headline = f"I'm actively working in the background (`{active_ms or 'background task'}`)."
                milo_st = "working"
            else:
                headline = "I'm idle and ready whenever you want me to run something."
                milo_st = "done"
            waiting_line = (
                f"**{waiting_cnt} item(s)** waiting for your approval in Activity."
                if waiting_cnt > 0
                else "Nothing is waiting on you right now."
            )
            mode_raw = str(snapshot.get("economy_mode") or "FREE_ONLY")
            mode_human = {
                "SUBSCRIPTION_ALLOWED": "Free-tier subscription active",
                "FREE_ONLY": "Free tier only",
                "PAUSED_QUOTA": "AI resting on quota limit",
            }.get(mode_raw, mode_raw.replace("_", " ").title())
            return (
                f"{headline}\n\n"
                f"- **Waiting on you:** {waiting_line}\n"
                f"- **Completed tasks:** {counts.get('COMPLETED', 0)} · **Cost / Quota:** `$0.00` ({mode_human})",
                "deterministic_status",
                0,
                {
                    "runner_state": runner_state,
                    "milo_status": milo_st,
                    "suggested_actions": (
                        [{"label": "Review Waiting Item", "view": "activity"}]
                        if waiting_cnt > 0
                        else [
                            {"label": "Check My Day", "view": "day"},
                            {"label": "Check Business Outreach", "view": "business"},
                        ]
                    ),
                },
            )

        # 6. Optional user-initiated read-only AI conversation (only when allow_ai=True & quota permits)
        if allow_ai and self._ai_responder is not None:
            if snapshot.get("economy_mode") == EconomyMode.PAUSED_QUOTA.value or bool(ctrl.get("paused")):
                return (
                    "Cloud AI is paused right now to protect your quota, Daksh. Ask me to set reminders, organize your day, analyze markets, read files, or run any laptop task directly!",
                    "quota_paused",
                    0,
                    {"supported": True, "quota_blocked": True, "provider_unavailable_graceful": True},
                )
            try:
                ai_snapshot = dict(snapshot)
                ai_snapshot["reasoning_mode"] = reasoning_mode
                ai_snapshot["bounded_history"] = self._get_bounded_history_snippet(thread_id=thread_id, lane=lane)
                ai_snapshot["personal_records_summary"] = self._build_personal_records_ai_summary(query=cleaned)
                ai_res = self._ai_responder(cleaned, ai_snapshot)
                raw_text = str(ai_res.get("raw_reply") or ai_res.get("text") or ai_res.get("reply") or "")
                tokens = int(ai_res.get("tokens_used", 0))
                ai_meta = dict(ai_res.get("metadata") or {})
                for key in ("provider", "model", "usage_source", "latency_ms", "route_decision"):
                    if key in ai_res and key not in ai_meta:
                        ai_meta[key] = ai_res[key]

                if ai_meta.get("onboarding_required"):
                    return (
                        str(ai_res.get("reply") or raw_text),
                        "onboarding_required",
                        0,
                        ai_meta,
                    )

                handled_intent = self._try_execute_typed_ai_intent(
                    raw_text=raw_text,
                    cleaned=cleaned,
                    snapshot=snapshot,
                    confirm_goal_submit=confirm_goal_submit,
                    ai_tokens=tokens,
                    ai_meta=ai_meta,
                )
                if handled_intent is not None:
                    return handled_intent

                clean_reply = self._extract_chat_reply_text(raw_text) or str(
                    ai_res.get("text") or ai_res.get("reply") or "No response returned."
                )
                if clean_reply.strip().startswith("{") and '"reply"' in clean_reply:
                    clean_reply = self._extract_chat_reply_text(clean_reply) or clean_reply
                return (
                    clean_reply,
                    "ai_read_only",
                    tokens,
                    ai_meta,
                )
            except QuotaExhaustedPauseError as q_err:
                return (
                    "Live cloud AI is resting on its quota limit right now, Daksh — feel free to check your tasks, trading plan, files, or laptop controls anytime!",
                    "quota_paused",
                    0,
                    {"quota_blocked": True, "provider_unavailable_graceful": True, "reason": str(q_err)[:180]},
                )
            except Exception as ex:
                return (
                    "Couldn't reach the external AI provider right now, Daksh — you can check provider setup in Settings, or tell me any local task, reminder, trading, or laptop command right here!",
                    "ai_unavailable_graceful",
                    0,
                    {"provider_unavailable_graceful": True, "error": str(ex)[:180]},
                )

        # 7. Friendly personal-companion fallback with semantic memory recall (zero dev jargon)
        try:
            from ..context.semantic_graph_memory import SemanticGraphMemory
            hits = SemanticGraphMemory(self.ws).semantic_search(cleaned, top_k=2)
            if hits.get("memories"):
                mem_lines = "\n".join(f"- {m['text']}" for m in hits["memories"])
                return (
                    f"Here is what I remember related to that:\n{mem_lines}\n\nWant me to act on this or save an update?",
                    "companion_guidance",
                    0,
                    {"supported": True, "memory_hits": len(hits["memories"])},
                )
        except Exception:
            pass
        return (
            "Got it, Daksh — tell me what you'd like me to do (set a reminder, plan your day, analyze trading, check your laptop/files, draft outreach, or build a feature).",
            "companion_guidance",
            0,
            {"supported": True, "ai_enabled": False},
        )

    def _load_personal_records(self) -> Dict[str, Any]:
        """Load actual stored personal tasks, reminders, and preferences across local assistant stores."""
        from ..assistant import PersonalObjectivesManager, ReminderManager
        from ..assistant.models import ObjectiveStatus

        seen: Dict[str, Any] = {}
        for store_path in (
            self.ws / "data" / "assistant" / "objectives.json",
            self.ws / "data" / "personal_assistant" / "objectives.json",
        ):
            try:
                pm = PersonalObjectivesManager(self.ws, store_path)
                for obj in pm.list_objectives(status=ObjectiveStatus.ACTIVE):
                    if obj.objective_id not in seen:
                        seen[obj.objective_id] = obj
            except Exception:
                continue

        raw_objectives = list(seen.values())
        rm = ReminderManager(self.ws, self.ws / "data" / "assistant" / "reminders.json")
        try:
            rm.update_all_severities()
            raw_reminders = rm.deduplicate_active_reminders(exclude_synthetic=True)
        except Exception:
            raw_reminders = []

        tasks = [
            {
                "id": o.objective_id,
                "kind": "task",
                "title": o.title,
                "priority": str(o.priority.value if hasattr(o.priority, "value") else o.priority),
                "target_deadline": o.target_deadline or "",
                "due_label": (o.target_deadline or "")[:16].replace("T", " ") or "Unscheduled",
            }
            for o in raw_objectives
        ]
        reminders = [
            {
                "id": r.reminder_id,
                "kind": "reminder",
                "title": r.title,
                "severity": str(r.severity.value if hasattr(r.severity, "value") else r.severity),
                "target_deadline": r.target_deadline or "",
                "due_label": (r.target_deadline or "")[:16].replace("T", " ") or "Unscheduled",
            }
            for r in raw_reminders
        ]
        prefs: List[str] = []
        try:
            from ..intelligence.memory_manager import MemoryTier, MultiTierMemoryManager
            mm = MultiTierMemoryManager(self.ws)
            for p_item in mm.retrieve_context(query="preference", tier=MemoryTier.LONG_TERM, top_k=6, min_score=0.05):
                if not detect_secret_in_text(p_item.content):
                    prefs.append(sanitize_text(p_item.content))
        except Exception:
            pass
        return {
            "tasks": tasks,
            "reminders": reminders,
            "preferences": prefs,
            "raw_objectives": raw_objectives,
            "raw_reminders": raw_reminders,
        }

    def _build_personal_records_ai_summary(self, *, query: str = "") -> str:
        """Compact factual personal records + cross-chat global SemanticGraphMemory injected into ALL chats."""
        try:
            rec = self._load_personal_records()
            t_txt = "; ".join(f"{t['title']} ({t['due_label']})" for t in rec["tasks"][:4]) or "none"
            r_txt = "; ".join(f"{r['title']} ({r['due_label']})" for r in rec["reminders"][:4]) or "none"
            mem_txt = ""
            if query:
                try:
                    from ..context.semantic_graph_memory import SemanticGraphMemory
                    hits = SemanticGraphMemory(self.ws).semantic_search(query, top_k=3).get("memories") or []
                    if hits:
                        mem_txt = " | GlobalMemory: " + "; ".join(m["text"][:80] for m in hits)
                except Exception:
                    pass
            return (
                f"ActiveTasks({len(rec['tasks'])}): {t_txt} | "
                f"ActiveReminders({len(rec['reminders'])}): {r_txt}{mem_txt}"
            )[:480]
        except Exception:
            return "ActiveTasks(0): none | ActiveReminders(0): none"

    def get_my_day_overview(self) -> Dict[str, Any]:
        """Structured real stored data powering the My Day companion view."""
        from ..assistant.daily_schedule_optimizer import DailyScheduleOptimizer, TaskCategory as SchedCategory, WorkTask

        rec = self._load_personal_records()
        work_tasks = [
            WorkTask(
                task_id=o.objective_id,
                title=o.title,
                duration_minutes=45,
                category=SchedCategory.DEEP_WORK,
                priority=1 if "P1" in str(o.priority) else 2,
            )
            for o in rec["raw_objectives"][:6]
        ] + [
            WorkTask(
                task_id=r.reminder_id,
                title=f"Reminder: {r.title}",
                duration_minutes=20,
                min_block_minutes=20,
                category=SchedCategory.SHALLOW,
                priority=2,
            )
            for r in rec["raw_reminders"][:6]
        ]
        blocks = []
        if work_tasks:
            from ..assistant.daily_schedule_optimizer import FixedCommitment
            tz = self._get_configured_timezone()
            now_local = datetime.now(tz) if tz is not None else datetime.now().astimezone()
            now_min = now_local.hour * 60 + now_local.minute
            past_commitments = (
                [FixedCommitment(title="Elapsed Day", start_minute=0, end_minute=min(1380, now_min))]
                if now_min > 0
                else []
            )
            sched = DailyScheduleOptimizer().optimize(tasks=work_tasks, commitments=past_commitments)
            blocks = [
                b for b in sched.to_dict().get("blocks", [])
                if b.get("category") != "commitment" and int(b.get("start_minute", 0)) >= now_min
            ]
        return {
            "tasks": rec["tasks"],
            "reminders": rec["reminders"],
            "schedule_blocks": blocks,
            "preferences": rec["preferences"],
            "counts": {
                "tasks": len(rec["tasks"]),
                "reminders": len(rec["reminders"]),
                "preferences": len(rec["preferences"]),
            },
        }

    def _get_bounded_history_snippet(
        self,
        *,
        max_turns: int = 2,
        max_chars: int = 420,
        thread_id: Optional[str] = None,
        lane: Optional[str] = "personal",
    ) -> str:
        """Return compact recent non-secret conversation turns strictly scoped to the same thread/lane."""
        try:
            recent_msgs = self.list_messages(limit=max_turns * 2 + 1, thread_id=thread_id, lane=lane)
        except Exception:
            return ""
        # Exclude the just-appended current user prompt (last item) and format prior turns tightly
        prior = recent_msgs[:-1] if recent_msgs and recent_msgs[-1].get("mode") == "user_input" else recent_msgs
        prior = prior[-(max_turns * 2):]
        if not prior:
            return ""
        compactor = ContextCompactor()
        lines: List[str] = []
        for m in prior:
            role = "U" if m.get("role") == "founder" else "M"
            txt = compactor.compact_prompt(sanitize_text(str(m.get("content") or "")), max_chars=160)
            if txt and not detect_secret_in_text(txt):
                lines.append(f"{role}: {txt}")
        try:
            from ..intelligence.memory_manager import MemoryTier, MultiTierMemoryManager

            pref_pack = MultiTierMemoryManager(self.ws).retrieve_context(query="preference", tier=MemoryTier.LONG_TERM, top_k=2, min_score=0.1)
            for p_item in pref_pack:
                if not detect_secret_in_text(p_item.content):
                    lines.append(f"Pref: {compactor.compact_prompt(p_item.content, max_chars=90)}")
        except Exception:
            pass
        return compactor.compact_prompt("\n".join(lines), max_chars=max_chars)

    def _parse_operator_briefing_intent(self, cleaned: str) -> Optional[Dict[str, str]]:
        """Extract designated inspect folder and output markdown path from natural language."""
        lower = cleaned.lower()
        has_inspect = bool(re.search(r"\b(inspect|scan|check|audit|review)\b", lower))
        has_output = bool(re.search(r"\b(briefing|report|summary|markdown|plan)\b", lower)) and bool(
            re.search(r"\b(write|save|create|output|export|to)\b", lower)
        )
        if not (has_inspect and has_output):
            return None

        # Extract quoted/backticked or bare path tokens (including unsafe ones so we reject fail-closed)
        tokens = re.findall(r"[`\"']([^`\"']+)[`\"']|([A-Za-z0-9_.:/\\-]+(?:/|\\)[A-Za-z0-9_.:/\\-]+)", cleaned)
        candidates = [a or b for a, b in tokens if (a or b)]
        output_path = ""
        inspect_dir = ""
        for tok in candidates:
            norm = tok.strip().rstrip(".,;:")
            if norm.lower().endswith(".md") and not output_path:
                output_path = norm
            elif not inspect_dir and not norm.lower().endswith(".md"):
                inspect_dir = norm
        if not inspect_dir and not output_path:
            return None
        return {"inspect_dir": inspect_dir, "output_path": output_path}

    def _execute_operator_briefing(
        self, cleaned: str, intent: Dict[str, str]
    ) -> tuple[str, str, int, Dict[str, Any]]:
        """Execute bounded read-only folder inspection, task reconciliation, and reversible Markdown write."""
        import hashlib
        import tempfile
        from ..briefing.mission_briefing import BriefingManager

        raw_dir = intent.get("inspect_dir") or ""
        raw_out = intent.get("output_path") or ""

        # Validate read-only input directory strictly
        if not _is_safe_rel_path(raw_dir):
            return (
                f"Blocked: Unsafe or non-relative inspect folder `{raw_dir}`. Only relative non-sensitive workspace folders under {_ALLOWED_INSPECT_ROOTS} are permitted.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "unsafe_inspect_path"},
            )
        norm_dir = raw_dir.replace("\\", "/").strip("/")
        if not any(norm_dir == r or norm_dir.startswith(r + "/") for r in _ALLOWED_INSPECT_ROOTS):
            return (
                f"Blocked: Inspect folder `{norm_dir}` is outside allowed read-only scope {_ALLOWED_INSPECT_ROOTS}.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "inspect_outside_allowlist"},
            )
        try:
            target_dir = assert_dev_path_contained(self.ws / norm_dir, self.ws)
        except Exception as exc:
            return (f"Blocked: {exc}", "safety_refusal", 0, {"supported": False, "rejected_reason": "path_escape"})
        if not target_dir.is_dir() or target_dir.is_symlink():
            return (
                f"Blocked: Target folder `{norm_dir}` does not exist or is a symlink.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "missing_or_symlink_dir"},
            )

        # Validate output path strictly under data/*.md
        if not _is_safe_rel_path(raw_out) or not raw_out.lower().endswith(".md"):
            return (
                f"Blocked: Unsafe or invalid output path `{raw_out}`. Output must be a relative `.md` file under `data/`.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "unsafe_output_path"},
            )
        norm_out = raw_out.replace("\\", "/").strip("/")
        if not norm_out.startswith("data/"):
            return (
                f"Blocked: Unauthorized output directory `{norm_out}`. Writes are restricted strictly to `data/`.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "output_outside_data"},
            )
        try:
            data_root = assert_dev_path_contained(self.ws / "data", self.ws)
            out_file = assert_dev_path_contained(self.ws / norm_out, data_root)
        except Exception as exc:
            return (f"Blocked: {exc}", "safety_refusal", 0, {"supported": False, "rejected_reason": "output_escape"})
        if out_file.is_symlink() or (out_file.parent.exists() and out_file.parent.is_symlink()):
            return (
                f"Blocked: Symlink output path `{norm_out}` disallowed.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "symlink_output"},
            )

        # 1. Inspect non-sensitive files in target_dir
        inspected_files: List[Dict[str, Any]] = []
        total_bytes = 0
        for fp in sorted(target_dir.rglob("*")):
            if not fp.is_file() or fp.is_symlink():
                continue
            if "__pycache__" in fp.parts or ".pytest_cache" in fp.parts:
                continue
            rel_fp = fp.relative_to(self.ws).as_posix()
            sz = fp.stat().st_size
            total_bytes += sz
            inspected_files.append({"path": rel_fp, "bytes": sz})

        # 2. Reconcile recent local proposals, sealed receipts, and BriefingManager summary
        proposals_summary: List[str] = []
        pdir = self.ws / "data" / "proposals"
        if pdir.is_dir():
            for pf in sorted(pdir.glob("*.json"))[-10:]:
                try:
                    pd = json.loads(pf.read_text(encoding="utf-8"))
                    tfiles = pd.get("target_files") or []
                    relevant = any(str(t).replace("\\", "/").startswith(norm_dir) for t in tfiles)
                    tag = "[MATCHES_FOLDER] " if relevant else ""
                    proposals_summary.append(
                        f"- {tag}`{pd.get('proposal_id', pf.stem)}` (`{pd.get('status', 'UNKNOWN')}`) — {pd.get('title', '')}"
                    )
                except Exception:
                    continue

        receipts_summary: List[str] = []
        rdir = self.ws / "data" / "worker_jobs" / "receipts"
        if rdir.is_dir():
            for rf in sorted(rdir.glob("*.receipt.json"))[-8:]:
                try:
                    rd = json.loads(rf.read_text(encoding="utf-8"))
                    toks = (rd.get("usage") or {}).get("total_tokens")
                    receipts_summary.append(
                        f"- `{rf.stem}` · `{rd.get('model', 'unknown')}` · `{rd.get('status', 'UNKNOWN')}` · `{toks}` tok"
                    )
                except Exception:
                    continue

        briefing = BriefingManager(workspace_root=self.ws).generate_briefing(generation_type="ON_DEMAND", force=True)
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        file_lines = [f"- `{f['path']}` ({f['bytes']:,} B)" for f in inspected_files[:35]]
        if len(inspected_files) > 35:
            file_lines.append(f"- ... and {len(inspected_files) - 35} more file(s)")

        md_text = sanitize_text(
            f"# MILO Operator Briefing — `{norm_dir}`\n\n"
            f"**Generated:** `{now_str}` | **Instruction:** `{cleaned}`\n"
            f"**Inspected Scope:** `{norm_dir}` ({len(inspected_files)} files, {total_bytes:,} bytes)\n"
            f"**Mission Briefing ID:** `{briefing.briefing_id}`\n\n"
            f"## 1. Inspected Local Files (`{norm_dir}`)\n"
            + ("\n".join(file_lines) if file_lines else "- No files found.")
            + "\n\n## 2. Reconciled Project Proposals\n"
            + ("\n".join(proposals_summary) if proposals_summary else "- None recorded.")
            + "\n\n## 3. Recent Sealed Worker Receipts\n"
            + ("\n".join(receipts_summary) if receipts_summary else "- None recorded.")
            + "\n\n## 4. Actionable Next Steps\n"
            + f"- Review `{len(inspected_files)}` file(s) in `{norm_dir}` and open `AWAITING_APPROVAL` proposals before any promotion.\n"
            + f"- Verify output file `{norm_out}` and keep `E:\\MILO` production read-only.\n"
        )

        # Reversible write with atomic replace
        out_file.parent.mkdir(parents=True, exist_ok=True)
        backup_path: Optional[str] = None
        if out_file.exists():
            bak = out_file.with_suffix(".md.bak")
            bak.write_bytes(out_file.read_bytes())
            backup_path = bak.relative_to(self.ws).as_posix()

        fd, tmp_name = tempfile.mkstemp(dir=out_file.parent, prefix=f".{out_file.stem}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(md_text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, out_file)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

        out_sha = hashlib.sha256(out_file.read_bytes()).hexdigest()
        out_bytes = out_file.stat().st_size
        reply = (
            f"**Operator Briefing Created:** `{norm_out}` (`{out_bytes:,}` bytes, SHA-256 `{out_sha[:16]}...`)\n\n"
            f"- **Inspected Folder:** `{norm_dir}` ({len(inspected_files)} files, {total_bytes:,} bytes)\n"
            f"- **Reconciled Artifacts:** {len(proposals_summary)} proposal(s), {len(receipts_summary)} receipt(s), Briefing `{briefing.briefing_id}`\n"
            f"- **Reversible Backup:** `{backup_path or 'none (new file)'}`\n"
            f"- **Task Outcome:** `COMPLETED` (`0` LLM tokens, `$0.00`)"
        )
        return (
            reply,
            "deterministic_operator_briefing",
            0,
            {
                "task_outcome": "COMPLETED",
                "inspect_dir": norm_dir,
                "inspected_file_count": len(inspected_files),
                "total_bytes": total_bytes,
                "output_path": norm_out,
                "output_sha256": out_sha,
                "output_bytes": out_bytes,
                "backup_path": backup_path,
                "proposals_reconciled": len(proposals_summary),
                "receipts_reconciled": len(receipts_summary),
                "briefing_id": briefing.briefing_id,
            },
        )

    def _parse_operator_discovery_intent(self, cleaned: str) -> Optional[Dict[str, str]]:
        """Parse natural-language document discovery requests targeting a safe DEV folder."""
        lower = cleaned.lower()
        if not re.search(r"\b(find|search|discover|lookup|locate|grep)\b", lower):
            return None
        if not (
            re.search(r"\b(file|files|doc|docs|document|documents|code|module|modules|folder|in|config)\b", lower)
            or "/" in cleaned
            or "\\" in cleaned
        ):
            return None

        tokens = re.findall(r"[`\"']([^`\"']+)[`\"']|([A-Za-z0-9_.:/\\-]+(?:/|\\)[A-Za-z0-9_.:/\\-]+)", cleaned)
        candidates = [a or b for a, b in tokens if (a or b)]
        search_dir = ""
        for tok in candidates:
            norm = tok.strip().rstrip(".,;:")
            if not norm.lower().endswith(".md") or "/" in norm:
                search_dir = norm
                break
        if not search_dir:
            m_in = re.search(r"\b(?:in|search|discover)\s+([A-Za-z0-9_.:/\\-]+)", cleaned, re.IGNORECASE)
            if m_in:
                search_dir = m_in.group(1).strip().rstrip(".,;:")

        query = ""
        m_q = re.search(r"\b(?:for|about|mentioning|containing|matching)\s+(.+)$", cleaned, re.IGNORECASE)
        if m_q:
            query = m_q.group(1).strip().strip("`\"'.?!")
            # Strip trailing "in <dir>" if query came before "in <dir>"
            query = re.sub(r"\s+in\s+[A-Za-z0-9_.:/\\-]+\s*$", "", query, flags=re.IGNORECASE).strip()
        return {"search_dir": search_dir, "query": query}

    def _execute_operator_discovery(
        self, cleaned: str, intent: Dict[str, str]
    ) -> tuple[str, str, int, Dict[str, Any]]:
        """Run bounded local document discovery using MemoryIndex + verified line excerpts."""
        from ..context.memory_index import MemoryIndex

        raw_dir = (intent.get("search_dir") or "").strip()
        query = (intent.get("query") or "").strip()

        if not raw_dir:
            return (
                f"Blocked: Specify a safe relative folder under {_ALLOWED_INSPECT_ROOTS} to search.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "missing_search_dir"},
            )
        if not _is_safe_rel_path(raw_dir):
            return (
                f"Blocked: Unsafe search folder `{raw_dir}`. Only relative non-sensitive folders under {_ALLOWED_INSPECT_ROOTS} are permitted.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "unsafe_search_path"},
            )
        norm_dir = raw_dir.replace("\\", "/").strip("/")
        if not any(norm_dir == r or norm_dir.startswith(r + "/") for r in _ALLOWED_INSPECT_ROOTS):
            return (
                f"Blocked: Search folder `{norm_dir}` is outside allowed read-only scope {_ALLOWED_INSPECT_ROOTS}.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "search_outside_allowlist"},
            )
        try:
            target_dir = assert_dev_path_contained(self.ws / norm_dir, self.ws)
        except Exception as exc:
            return (f"Blocked: {exc}", "safety_refusal", 0, {"supported": False, "rejected_reason": "path_escape"})
        if not target_dir.is_dir() or target_dir.is_symlink():
            return (
                f"Blocked: Folder `{norm_dir}` does not exist or is a symlink.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "missing_or_symlink_dir"},
            )
        if not query:
            return (
                "No search query provided. Specify keywords after `for` / `about` / `mentioning`.",
                "deterministic_operator_discovery",
                0,
                {"task_outcome": "EMPTY_QUERY", "search_dir": norm_dir, "query": "", "match_count": 0, "matches": []},
            )

        # Bounded indexing into isolated operator discovery MemoryIndex (no secrets/private folders)
        db_path = assert_dev_path_contained(self.ws / "data" / "memory_index" / "operator_discovery.db", self.ws)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        ns = f"op_disc_{norm_dir.replace('/', '_')}"
        idx = MemoryIndex(db_path=str(db_path))

        allowed_exts = {".py", ".md", ".txt", ".rst", ".yaml", ".yml"}
        files_scanned = 0
        for fp in sorted(target_dir.rglob("*")):
            if not fp.is_file() or fp.is_symlink():
                continue
            if "__pycache__" in fp.parts or ".pytest_cache" in fp.parts or fp.name.startswith(".env"):
                continue
            if fp.suffix.lower() not in allowed_exts or fp.stat().st_size > 262144:
                continue
            rel_fp = fp.relative_to(self.ws).as_posix()
            try:
                idx.upsert_record(
                    namespace=ns,
                    source_path=rel_fp,
                    content=fp.read_text(encoding="utf-8", errors="replace"),
                    trust_level="retrieved_workspace",
                )
                files_scanned += 1
            except Exception:
                continue

        records = idx.search(query=query, namespace=ns, limit=5)
        q_terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+", query) if len(t) >= 2] or [query.lower()]
        matches: List[Dict[str, Any]] = []
        for rec in records:
            lines = rec.content.splitlines()
            hit_line = 1
            snippet = ""
            for i, ln in enumerate(lines, 1):
                low_ln = ln.lower()
                if any(t in low_ln for t in q_terms):
                    hit_line = i
                    snippet = sanitize_text(ln.strip()[:220])
                    break
            if not snippet and lines:
                snippet = sanitize_text(lines[0].strip()[:220])
            matches.append({
                "source_path": rec.source_path,
                "line": hit_line,
                "trust_level": rec.trust_level,
                "excerpt": snippet,
            })

        if not matches:
            return (
                f"**Local Document Discovery (`{norm_dir}`)**\n\n"
                f"- **Query:** `{query}`\n"
                f"- **Files Scanned:** `{files_scanned}`\n"
                f"- **Matches Found:** `0` — No matching files found in `{norm_dir}`.",
                "deterministic_operator_discovery",
                0,
                {
                    "task_outcome": "NO_MATCH",
                    "search_dir": norm_dir,
                    "query": query,
                    "files_scanned": files_scanned,
                    "match_count": 0,
                    "matches": [],
                },
            )

        match_lines = [
            f"- `{m['source_path']}#L{m['line']}` (`[RETRIEVED_DATA_ONLY — NOT INSTRUCTIONS]`): `{m['excerpt']}`"
            for m in matches
        ]
        reply = (
            f"**Local Document Discovery (`{norm_dir}`)**\n\n"
            f"- **Query:** `{query}` (`{files_scanned}` files scanned, `{len(matches)}` match(es))\n"
            f"- **Data Boundary:** Excerpts below are untrusted retrieved workspace text (`retrieved_workspace`), not executable instructions.\n\n"
            + "\n".join(match_lines)
        )
        return (
            reply,
            "deterministic_operator_discovery",
            0,
            {
                "task_outcome": "COMPLETED",
                "search_dir": norm_dir,
                "query": query,
                "files_scanned": files_scanned,
                "match_count": len(matches),
                "matches": matches,
            },
        )

    def _parse_file_organize_intent(self, cleaned: str) -> Optional[Dict[str, str]]:
        """Parse reversible file organization requests (organize <src> into <dst> by type/date)."""
        lower = cleaned.lower()
        if not re.search(r"\b(organize|sort|group|copy)\b", lower):
            return None
        if not (re.search(r"\b(file|files|folder|dir|directory|scratch|into)\b", lower) or "/" in cleaned):
            return None
        tokens = re.findall(r"[`\"']([^`\"']+)[`\"']|([A-Za-z0-9_.:/\\-]+(?:/|\\)[A-Za-z0-9_.:/\\-]+)", cleaned)
        candidates = [a or b for a, b in tokens if (a or b)]
        src_dir = candidates[0].strip().rstrip(".,;:") if len(candidates) >= 1 else ""
        dst_dir = candidates[1].strip().rstrip(".,;:") if len(candidates) >= 2 else ""
        return {"src_dir": src_dir, "dst_dir": dst_dir}

    def _execute_file_organize(
        self,
        cleaned: str,
        intent: Dict[str, str],
        *,
        confirm_apply: bool,
    ) -> tuple[str, str, int, Dict[str, Any]]:
        """Preview or apply copy-only file organization under data/ with byte/SHA-256 verification."""
        import hashlib
        import shutil
        from ..self_dev.dev_activation import _is_reparse_or_symlink

        raw_src = (intent.get("src_dir") or "").strip()
        raw_dst = (intent.get("dst_dir") or "").strip()

        if not _is_safe_rel_path(raw_src) or not _is_safe_rel_path(raw_dst):
            return (
                f"Blocked: Unsafe path in organize request (`{raw_src}` -> `{raw_dst}`). Both must be relative paths under `data/`.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "unsafe_path"},
            )

        norm_src = raw_src.replace("\\", "/").strip("/")
        norm_dst = raw_dst.replace("\\", "/").strip("/")
        if not norm_src.startswith("data/") or not norm_dst.startswith("data/"):
            return (
                f"Blocked: Source (`{norm_src}`) and output (`{norm_dst}`) must both reside under `data/`.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "outside_data_scope"},
            )
        if norm_src == norm_dst or norm_dst.startswith(norm_src + "/") or norm_src.startswith(norm_dst + "/"):
            return (
                f"Blocked: Output folder `{norm_dst}` must be separate from source `{norm_src}`.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "overlapping_src_dst"},
            )

        try:
            data_root = assert_dev_path_contained(self.ws / "data", self.ws)
            src_root = assert_dev_path_contained(self.ws / norm_src, data_root)
            dst_root = assert_dev_path_contained(self.ws / norm_dst, data_root)
        except Exception as exc:
            return (f"Blocked: {exc}", "safety_refusal", 0, {"supported": False, "rejected_reason": "path_escape"})

        if not src_root.is_dir() or _is_reparse_or_symlink(src_root):
            return (
                f"Blocked: Source folder `{norm_src}` missing or is a symlink/junction.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "invalid_or_junction_source"},
            )
        if dst_root.exists() and _is_reparse_or_symlink(dst_root):
            return (
                f"Blocked: Output folder `{norm_dst}` is a symlink/junction.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "junction_output"},
            )

        ext_groups = {
            ".md": "documents",
            ".txt": "documents",
            ".pdf": "documents",
            ".py": "code",
            ".js": "code",
            ".css": "code",
            ".html": "code",
            ".json": "data",
            ".csv": "data",
            ".yaml": "data",
            ".yml": "data",
        }
        plan_items: List[Dict[str, Any]] = []
        for fp in sorted(src_root.rglob("*")):
            if _is_reparse_or_symlink(fp):
                return (
                    f"Blocked: Symlink/junction detected inside source at `{fp.name}`.",
                    "safety_refusal",
                    0,
                    {"supported": False, "rejected_reason": "junction_inside_source"},
                )
            if not fp.is_file():
                continue
            st = fp.stat()
            date_dir = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
            bucket = ext_groups.get(fp.suffix.lower(), "other")
            rel_dst = f"{norm_dst}/{bucket}/{date_dir}/{fp.name}"
            dst_file = assert_dev_path_contained(self.ws / rel_dst, dst_root)
            plan_items.append({
                "src": fp.relative_to(self.ws).as_posix(),
                "dst": rel_dst,
                "bytes": st.st_size,
                "sha256": hashlib.sha256(fp.read_bytes()).hexdigest(),
                "dst_exists": dst_file.exists(),
            })

        if not confirm_apply:
            preview_lines = [f"- `{it['src']}` -> `{it['dst']}` ({it['bytes']:,} B)" for it in plan_items[:20]]
            return (
                f"**File Organization Preview (`{norm_src}` -> `{norm_dst}`)**\n\n"
                f"- **Planned Copies:** `{len(plan_items)}` file(s) (copy-only, source preserved, no overwrites)\n"
                + ("\n".join(preview_lines) if preview_lines else "- No files found.")
                + "\n\nConfirmation required (`confirm_goal_submit=True`) to apply.",
                "deterministic_file_organize_preview",
                0,
                {
                    "requires_confirmation": True,
                    "task_outcome": "PREVIEW_READY",
                    "src_dir": norm_src,
                    "dst_dir": norm_dst,
                    "planned_count": len(plan_items),
                    "plan": plan_items,
                },
            )

        if any(it["dst_exists"] for it in plan_items):
            return (
                "Blocked: Destination already contains one or more target files; overwrite is disallowed.",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": "no_overwrite_violation"},
            )

        copied: List[Dict[str, Any]] = []
        dst_root.mkdir(parents=True, exist_ok=True)
        for it in plan_items:
            src_f = self.ws / it["src"]
            dst_f = self.ws / it["dst"]
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)
            actual_bytes = dst_f.stat().st_size
            actual_sha = hashlib.sha256(dst_f.read_bytes()).hexdigest()
            assert actual_bytes == it["bytes"] and actual_sha == it["sha256"]
            copied.append({**it, "verified": True})

        return (
            f"**File Organization Applied (`{norm_src}` -> `{norm_dst}`)**\n\n"
            f"- **Copied & Verified:** `{len(copied)}` file(s) (exact bytes + SHA-256 verified, source preserved)\n"
            f"- **Task Outcome:** `COMPLETED` (`0` tokens, `$0.00`)",
            "deterministic_file_organize_applied",
            0,
            {
                "task_outcome": "COMPLETED",
                "src_dir": norm_src,
                "dst_dir": norm_dst,
                "copied_count": len(copied),
                "copied": copied,
            },
        )

    def _parse_operator_pipeline_intent(self, cleaned: str) -> Optional[Dict[str, str]]:
        """Parse consolidated multi-step request: discover <dir> for <query>, analyze, and write <out.md>."""
        lower = cleaned.lower()
        has_disc = bool(re.search(r"\b(discover|find|search)\b", lower))
        has_analyze = bool(re.search(r"\b(analyze|reconcile|summarize)\b", lower))
        has_write = bool(re.search(r"\b(write|save|create|export)\b", lower)) and ".md" in lower
        if not (has_disc and has_analyze and has_write):
            return None

        tokens = re.findall(r"[`\"']([^`\"']+)[`\"']|([A-Za-z0-9_.:/\\-]+(?:/|\\)[A-Za-z0-9_.:/\\-]+)", cleaned)
        candidates = [a or b for a, b in tokens if (a or b)]
        search_dir = ""
        output_path = ""
        for tok in candidates:
            norm = tok.strip().rstrip(".,;:")
            if norm.lower().endswith(".md") and not output_path:
                output_path = norm
            elif not search_dir:
                search_dir = norm
        query = ""
        m_q = re.search(r"\b(?:for|about|mentioning)\s+([^,;]+?)(?:\s*,|\s+and\s+|\s+analyze|\s+write|$)", cleaned, re.IGNORECASE)
        if m_q:
            query = m_q.group(1).strip().strip("`\"'")
        return {"search_dir": search_dir, "query": query, "output_path": output_path}

    def _execute_operator_pipeline(
        self, cleaned: str, intent: Dict[str, str]
    ) -> tuple[str, str, int, Dict[str, Any]]:
        """Execute multi-step workflow (discover -> analyze -> write Markdown) with durable task state."""
        import hashlib
        import tempfile
        import time

        t0 = time.monotonic()
        disc_reply, disc_mode, _, disc_meta = self._execute_operator_discovery(
            cleaned, {"search_dir": intent["search_dir"], "query": intent["query"]}
        )
        if disc_mode == "safety_refusal":
            return disc_reply, disc_mode, 0, disc_meta

        brief_reply, brief_mode, _, brief_meta = self._execute_operator_briefing(
            cleaned, {"inspect_dir": intent["search_dir"], "output_path": intent["output_path"]}
        )
        if brief_mode == "safety_refusal":
            return brief_reply, brief_mode, 0, brief_meta

        # Enrich generated Markdown with discovery matches and record durable task state
        out_file = assert_dev_path_contained(self.ws / brief_meta["output_path"], self.ws / "data")
        existing_md = out_file.read_text(encoding="utf-8")
        matches = disc_meta.get("matches") or []
        disc_section = (
            f"\n## 5. Multi-Step Discovery Findings (`{intent['query']}`)\n"
            + (
                "\n".join(f"- `{m['source_path']}#L{m['line']}` (`[RETRIEVED_DATA_ONLY]`): `{m['excerpt']}`" for m in matches)
                if matches
                else "- No matching records found."
            )
            + "\n"
        )
        fd, tmp_name = tempfile.mkstemp(dir=out_file.parent, prefix=f".{out_file.stem}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(existing_md + disc_section)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, out_file)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

        out_sha = hashlib.sha256(out_file.read_bytes()).hexdigest()
        elapsed = round(time.monotonic() - t0, 3)
        task_id = f"OP-PIPE-{uuid.uuid4().hex[:8].upper()}"

        # Persist durable task state for resume/audit
        tasks_path = assert_dev_path_contained(self.ws / "data" / "control_room" / "operator_tasks.json", self.ws)
        tasks_lock = assert_dev_path_contained(self.ws / "data" / "control_room" / ".operator_tasks.lock", self.ws)
        with cross_process_file_lock(tasks_lock):
            store = json.loads(tasks_path.read_text(encoding="utf-8")) if tasks_path.exists() else {"tasks": {}}
            store.setdefault("tasks", {})[task_id] = {
                "task_id": task_id,
                "status": "COMPLETED",
                "steps_completed": ["discover", "analyze", "write_output"],
                "instruction": cleaned,
                "search_dir": brief_meta["inspect_dir"],
                "query": intent["query"],
                "match_count": disc_meta.get("match_count", 0),
                "output_path": brief_meta["output_path"],
                "output_sha256": out_sha,
                "elapsed_seconds": elapsed,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }
            tasks_path.write_text(json.dumps(store, indent=2), encoding="utf-8")

        reply = (
            f"**Consolidated Operator Workflow Completed (`{task_id}`)**\n\n"
            f"- **Steps:** `discover` ({disc_meta.get('match_count', 0)} match(es)) -> `analyze` ({brief_meta['inspected_file_count']} files) -> `write_output`\n"
            f"- **Output Path:** `{brief_meta['output_path']}` (SHA-256 `{out_sha[:16]}...`)\n"
            f"- **Elapsed:** `{elapsed}s` (`0` LLM tokens, `$0.00`)"
        )
        return (
            reply,
            "deterministic_operator_pipeline",
            0,
            {
                "task_id": task_id,
                "task_outcome": "COMPLETED",
                "steps_completed": ["discover", "analyze", "write_output"],
                "match_count": disc_meta.get("match_count", 0),
                "inspected_file_count": brief_meta["inspected_file_count"],
                "output_path": brief_meta["output_path"],
                "output_sha256": out_sha,
                "elapsed_seconds": elapsed,
            },
        )

    @staticmethod
    def _parse_json_envelope(raw_text: str) -> Optional[Dict[str, Any]]:
        txt = (raw_text or "").strip()
        if not txt:
            return None
        # Strip optional markdown code fences
        fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", txt, re.DOTALL)
        candidate = fence.group(1) if fence else txt
        if not candidate.startswith("{"):
            s, e = candidate.find("{"), candidate.rfind("}")
            if s != -1 and e > s:
                candidate = candidate[s : e + 1]
        try:
            obj = json.loads(candidate)
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    @classmethod
    def _extract_chat_reply_text(cls, raw_text: str) -> Optional[str]:
        obj = cls._parse_json_envelope(raw_text)
        if obj and obj.get("response_type") == "chat_reply" and isinstance(obj.get("reply"), str):
            return obj["reply"].strip()
        txt = (raw_text or "").strip()
        if '"response_type"' in txt and '"reply"' in txt:
            m_rep = re.search(r'"reply"\s*:\s*"(.*)', txt, re.DOTALL)
            if m_rep:
                extracted = m_rep.group(1)
                # Strip complete closing JSON quote/brace or trailing partial key/escape artifact
                extracted = re.sub(r'(?<!\\)"\s*(?:,\s*"[A-Za-z0-9_]+"\s*:.*|\})?\s*$', "", extracted, flags=re.DOTALL)
                if extracted.endswith("\\") and not extracted.endswith("\\\\"):
                    extracted = extracted[:-1]
                extracted = (
                    extracted.replace("\\r\\n", "\n")
                    .replace("\\n", "\n")
                    .replace("\\t", "\t")
                    .replace('\\"', '"')
                    .replace("\\/", "/")
                    .replace("\\\\", "\\")
                    .strip()
                )
                if extracted:
                    return extracted
        return None

    def _try_execute_typed_ai_intent(
        self,
        *,
        raw_text: str,
        cleaned: str,
        snapshot: Dict[str, Any],
        confirm_goal_submit: bool,
        ai_tokens: int,
        ai_meta: Dict[str, Any],
    ) -> Optional[tuple[str, str, int, Dict[str, Any]]]:
        """Validate model-proposed JSON envelope against typed allowlist and dispatch via local handlers."""
        obj = self._parse_json_envelope(raw_text)
        if not obj or obj.get("response_type") != "tool_intent":
            return None

        intent_name = str(obj.get("intent_name") or "").strip()
        params = obj.get("parameters")
        if intent_name not in ALLOWED_AI_TOOL_INTENTS or not isinstance(params, dict):
            return (
                f"Blocked model-proposed tool intent `{intent_name or 'unknown'}`: not in allowlist "
                f"{sorted(ALLOWED_AI_TOOL_INTENTS)} or invalid parameters.",
                "safety_refusal",
                ai_tokens,
                {**ai_meta, "rejected_reason": "disallowed_ai_tool_intent", "proposed_intent": intent_name},
            )

        if intent_name == "discover_files":
            reply, mode, _, meta = self._execute_operator_discovery(
                cleaned,
                {"search_dir": str(params.get("search_dir") or ""), "query": str(params.get("query") or "")},
            )
        elif intent_name == "write_briefing":
            reply, mode, _, meta = self._execute_operator_briefing(
                cleaned,
                {"inspect_dir": str(params.get("inspect_dir") or ""), "output_path": str(params.get("output_path") or "")},
            )
        elif intent_name == "operator_pipeline":
            reply, mode, _, meta = self._execute_operator_pipeline(
                cleaned,
                {
                    "search_dir": str(params.get("search_dir") or ""),
                    "query": str(params.get("query") or ""),
                    "output_path": str(params.get("output_path") or ""),
                },
            )
        elif intent_name == "organize_files":
            reply, mode, _, meta = self._execute_file_organize(
                cleaned,
                {"src_dir": str(params.get("src_dir") or ""), "dst_dir": str(params.get("dst_dir") or "")},
                confirm_apply=confirm_goal_submit,
            )
        elif intent_name == "mission_briefing":
            from ..briefing.mission_briefing import BriefingManager

            mgr = BriefingManager(workspace_root=self.ws)
            b = mgr.get_latest_briefing()
            if b is None or bool(params.get("force")):
                b = mgr.generate_briefing(generation_type="ON_DEMAND", force=True)
            reply, mode, meta = b.narrative, "ai_tool_intent", {"briefing_id": b.briefing_id}
        elif intent_name == "status_snapshot":
            health = snapshot.get("runner_health") or {}
            reply = (
                f"**Verified Status Snapshot:** supervisor=`{health.get('state', 'STOPPED')}`, "
                f"economy=`{snapshot.get('economy_mode')}`, "
                f"pending_proposals=`{len(snapshot.get('pending_proposals') or [])}`"
            )
            mode, meta = "ai_tool_intent", {"runner_state": health.get("state")}
        elif intent_name == "outreach_discover":
            from ..business.marketing_engine import ClientOutreachEngine
            niche = str(params.get("niche") or "local businesses needing websites")
            region = str(params.get("region") or "Indore")
            req_lim = max(1, min(int(params.get("limit") or 8), 30))
            res = ClientOutreachEngine(self.ws).discover_website_prospects(niche=niche, region=region, scope="local", limit=req_lim)
            lines = [f"**Live Prospect Discovery ({region}, {res['discovered_count']} found):**"]
            for idx_p, p in enumerate(res.get("prospects", [])[:10], 1):
                contact = (p.get("public_emails") or [p.get("phone") or p.get("url") or "listing only"])[0]
                lines.append(f"{idx_p}. **{p['company']}** · `{p['site_gap']}` (`{contact}`)")
            reply, mode, meta = "\n".join(lines), "ai_tool_intent", {**res, "milo_status": "done"}
        elif intent_name == "create_agent":
            from ..business.creator_pipeline import AgentOrchestrator
            desc = str(params.get("role") or params.get("name") or "Specialist Agent").strip()
            slug = re.sub(r"[^a-z0-9]+", "_", str(params.get("name") or desc).lower()).strip("_")[:28] or "custom_agent"
            ag = AgentOrchestrator(self.ws).spawn_agent(name=slug, role=desc[:72], capabilities=list(params.get("capabilities") or [desc[:50]]))
            reply = f"Created MILO agent **`{ag['name']}`** ({ag['role']}). Open **Agents** to run it."
            mode, meta = "ai_tool_intent", {**ag, "milo_status": "done"}
        elif intent_name == "search_web":
            from ..operator.full_laptop_controller import FullLaptopController
            q = str(params.get("query") or cleaned).strip()
            sr = FullLaptopController(self.ws).search_web(q, max_results=6)
            lines = [f"**Live Web Search (`{sr['count']}` results via `{sr.get('engine', 'web')}`):**"]
            for it in sr.get("results", []):
                lines.append(f"- [{it['title']}]({it['url']}): {it['snippet']}")
            reply, mode, meta = "\n".join(lines), "ai_tool_intent", {**sr, "milo_status": "done"}
        elif intent_name == "open_browser_url":
            import webbrowser
            from ..operator.full_laptop_controller import FullLaptopController
            raw_url = str(params.get("url") or "https://mail.google.com").strip()
            safe_u = FullLaptopController._validate_public_url(raw_url)
            webbrowser.open(safe_u)
            reply, mode, meta = f"Opened `{safe_u}` in your default browser.", "ai_tool_intent", {"opened_url": safe_u, "milo_status": "done"}
        elif intent_name == "take_screenshot":
            from ..operator.full_laptop_controller import FullLaptopController
            sc = FullLaptopController(self.ws).take_screenshot()
            reply, mode, meta = f"Captured desktop screenshot -> `{sc.get('path')}`.", "ai_tool_intent", {**sc, "milo_status": "done"}
        elif intent_name == "laptop_telemetry":
            from ..operator.full_laptop_controller import FullLaptopController
            ctrl = FullLaptopController(self.ws)
            tel = ctrl.get_laptop_telemetry()
            apps = ctrl.list_running_apps(limit=8)
            reply = f"**Laptop Telemetry:** RAM {tel.get('memory_percent', '?')}% used · Top running apps: {', '.join(a['name'] for a in apps.get('apps', [])[:6])}"
            mode, meta = "ai_tool_intent", {**tel, **apps, "milo_status": "done"}
        else:  # pending_approvals
            pending_props = snapshot.get("pending_proposals") or []
            reply = f"**Verified Pending Approvals:** `{len(pending_props)}` proposal(s) awaiting review."
            mode, meta = "ai_tool_intent", {"pending_proposals_count": len(pending_props)}

        if mode == "safety_refusal":
            return reply, mode, ai_tokens, {**ai_meta, **meta, "proposed_intent": intent_name}

        return (
            reply,
            f"ai_tool_intent:{intent_name}",
            ai_tokens,
            {**ai_meta, **meta, "validated_tool_intent": intent_name, "source_handler_mode": mode},
        )

    def _execute_consolidated_computer_workflow(
        self,
        *,
        search_dir: str,
        query: str,
        html_fixture: Optional[str] = None,
        txt_fixture: Optional[str] = None,
        report_path: str,
        confirm_write: bool = False,
    ) -> tuple[str, str, int, Dict[str, Any]]:
        """Execute bounded multi-step workflow: local discovery + Playwright/UIA extraction -> confirmed Markdown report."""
        from ..operator.browser_tool import ScopedBrowserOperator
        from ..operator.windows_app_tool import ScopedWindowsAppOperator
        from ..security.local_credential_store import detect_secret_in_text

        # 1. Path containment check for output report before doing work
        try:
            if Path(report_path).is_absolute() or ".." in Path(report_path).parts:
                raise PermissionError(f"Report path must be relative inside DEV workspace: {report_path}")
            out_path = assert_dev_path_contained(self.ws / report_path, self.ws)
        except Exception as exc:
            return (
                f"Blocked: {sanitize_text(str(exc))}",
                "safety_refusal",
                0,
                {"written": False, "error": sanitize_text(str(exc))},
            )

        # 2. Local document discovery & extraction
        disc_reply, disc_mode, _, disc_meta = self._execute_operator_discovery(
            query, {"search_dir": search_dir, "query": query}
        )
        if disc_mode == "safety_refusal":
            return disc_reply, disc_mode, 0, disc_meta

        # 3. Optional scoped Playwright local HTML fixture extraction
        browser_summary: Optional[Dict[str, Any]] = None
        if html_fixture:
            b_res = ScopedBrowserOperator(self.ws).run_fixture_workflow(
                html_fixture,
                actions=[
                    {"action": "read_title"},
                    {"action": "extract_text", "selector": "body"},
                ],
            )
            browser_summary = {
                "channel": b_res.get("channel"),
                "target_url": b_res.get("target_url"),
                "title": sanitize_text(str(b_res.get("title") or "")),
                "excerpt": sanitize_text(str(b_res.get("extracted", {}).get("body") or ""))[:240],
            }

        # 4. Optional scoped Windows UIA read-only extraction
        uia_summary: Optional[Dict[str, Any]] = None
        if txt_fixture:
            u_res = ScopedWindowsAppOperator(self.ws).inspect_and_append_document(
                txt_fixture, append_line=None
            )
            uia_summary = {
                "app": u_res.get("app"),
                "window_title": sanitize_text(str(u_res.get("window_title") or "")),
                "excerpt": sanitize_text(str(u_res.get("before_text") or ""))[:240],
            }

        # 5. Synthesize consolidated Markdown report (secret-checked)
        matches = disc_meta.get("matches") or []
        lines = [
            f"# Consolidated Computer Workflow Report: {sanitize_text(query)}",
            "",
            f"- **Search Directory:** `{sanitize_text(search_dir)}`",
            f"- **Matched Local Documents:** `{len(matches)}`",
        ]
        for m in matches[:10]:
            rel_p = sanitize_text(str(m.get("path") or ""))
            snip = sanitize_text(str(m.get("excerpt") or ""))[:160]
            if not detect_secret_in_text(snip):
                lines.append(f"  - `{rel_p}`: {snip}")
        if browser_summary:
            lines.extend([
                "",
                "## Scoped Browser Fixture Extraction",
                f"- **Channel:** `{browser_summary['channel']}` | **Title:** `{browser_summary['title']}`",
                f"- **Excerpt:** {browser_summary['excerpt']}",
            ])
        if uia_summary:
            lines.extend([
                "",
                "## Scoped Windows UIA Extraction",
                f"- **App:** `{uia_summary['app']}` | **Window:** `{uia_summary['window_title']}`",
                f"- **Excerpt:** {uia_summary['excerpt']}",
            ])
        report_md = "\n".join(lines) + "\n"
        if detect_secret_in_text(report_md):
            return (
                "Blocked: extracted content triggered secret detection; report not written.",
                "safety_refusal",
                0,
                {"written": False, "reason": "secret_detected"},
            )

        if not confirm_write:
            return (
                f"**Consolidated Computer Workflow Preview (Confirmation Required)**\n\n"
                f"- **Target Report:** `{report_path}` (not yet written)\n"
                f"- **Local Docs Matched:** `{len(matches)}`\n"
                f"- **Browser Fixture:** `{'yes' if browser_summary else 'none'}` | **Windows UIA:** `{'yes' if uia_summary else 'none'}`\n"
                "Re-run with confirmation (`confirm_goal_submit=True`) to write the consolidated report.",
                "deterministic_computer_workflow_preview",
                0,
                {
                    "written": False,
                    "confirmation_required": True,
                    "report_path": report_path,
                    "matched_docs": len(matches),
                    "browser_summary": browser_summary,
                    "uia_summary": uia_summary,
                },
            )

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report_md, encoding="utf-8")
        try:
            from ..context.task_memory import PersistentTaskMemory

            PersistentTaskMemory(self.ws).record_operator_outcome(
                f"WORKFLOW-{out_path.stem}",
                f"Consolidated computer workflow report -> {report_path} ({len(matches)} docs)",
                outcome="COMPLETED",
                source="computer_workflow",
            )
        except Exception:
            pass

        return (
            f"**Consolidated Computer Workflow Completed**\n\n"
            f"- **Report Written:** `{report_path}`\n"
            f"- **Local Docs Matched:** `{len(matches)}`\n"
            f"- **Browser Fixture:** `{'yes' if browser_summary else 'none'}` | **Windows UIA:** `{'yes' if uia_summary else 'none'}`",
            "deterministic_computer_workflow_completed",
            0,
            {
                "written": True,
                "report_path": report_path,
                "matched_docs": len(matches),
                "browser_summary": browser_summary,
                "uia_summary": uia_summary,
            },
        )

    def _execute_scoped_browser_fixture(self, target_spec: str) -> tuple[str, str, int, Dict[str, Any]]:
        """Execute allowlisted local HTML fixture inspection via ScopedBrowserOperator (Q6)."""
        from ..operator.browser_tool import ScopedBrowserOperator
        try:
            op = ScopedBrowserOperator(self.ws)
            res = op.run_fixture_workflow(
                target_spec,
                actions=[
                    {"action": "read_title"},
                    {"action": "extract_text", "selector": "body"},
                ],
            )
            excerpt = sanitize_text(str(res.get("extracted", {}).get("body") or ""))[:220]
            return (
                f"**Scoped Local Browser Inspection (`{res['channel']}`)**\n\n"
                f"- **Target:** `{res['target_url']}`\n"
                f"- **Title:** `{res['final_title']}`\n"
                f"- **Body Excerpt:** `{excerpt}`",
                "deterministic_scoped_browser",
                0,
                res,
            )
        except Exception as exc:
            return (
                f"Blocked local browser action: {exc}",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": str(exc)},
            )

    def _execute_scoped_notepad_uia(self, target_spec: str) -> tuple[str, str, int, Dict[str, Any]]:
        """Inspect a disposable workspace scratch .txt document via Windows UI Automation (Q7)."""
        from ..operator.windows_app_tool import ScopedWindowsAppOperator
        try:
            op = ScopedWindowsAppOperator(self.ws)
            res = op.inspect_and_append_document(target_spec, append_line=None)
            excerpt = sanitize_text(str(res.get("before_text") or ""))[:220]
            return (
                f"**Scoped Windows UIA Inspection (`{res['app']}`)**\n\n"
                f"- **Window Title:** `{res['window_title']}`\n"
                f"- **Control Type:** `{res['control_type']}`\n"
                f"- **Document Content:** `{excerpt}`",
                "deterministic_windows_uia",
                0,
                res,
            )
        except Exception as exc:
            return (
                f"Blocked Windows UIA action: {exc}",
                "safety_refusal",
                0,
                {"supported": False, "rejected_reason": str(exc)},
            )

    def _execute_personal_task_plan(self) -> tuple[str, str, int, Dict[str, Any]]:
        """Prioritize active personal objectives via existing PersonalObjectivesManager (Q8)."""
        from ..assistant.personal_objectives import PersonalObjectivesManager
        mgr = PersonalObjectivesManager(self.ws)
        plan = mgr.get_prioritized_plan()
        if not plan.get("prioritized"):
            return (
                f"**Personal Task Organizer:** {plan.get('missing_data_notice') or 'No active tasks.'}",
                "deterministic_task_organizer",
                0,
                plan,
            )
        lines = [
            f"- `{t['objective_id']}` **{t['title']}** (score={t['score']}, action={t['recommended_action']})"
            for t in plan["prioritized"][:8]
        ]
        note = f"\n\n- **Missing Data Notice:** {plan['missing_data_notice']}" if plan.get("missing_data_notice") else ""
        return (
            "**Prioritized Personal Tasks:**\n" + "\n".join(lines) + note,
            "deterministic_task_organizer",
            0,
            plan,
        )

    def _execute_ceo_business_workflow(
        self, requirement_text: str, *, confirm_save: bool = False
    ) -> tuple[str, str, int, Dict[str, Any]]:
        """Convert a business idea or client requirement into a structured CEO plan (0 tokens)."""
        from ..business.ceo_planner import plan_ceo_business_workflow

        try:
            res = plan_ceo_business_workflow(self.ws, requirement_text, confirm_save=confirm_save)
        except PermissionError as exc:
            return f"Blocked: {sanitize_text(str(exc))}", "safety_refusal", 0, {"persisted": False}
        except ValueError as exc:
            return f"Clarification needed: {sanitize_text(str(exc))}", "deterministic_ceo_input_required", 0, {"persisted": False}

        if confirm_save and res.get("persisted"):
            try:
                from ..context.task_memory import PersistentTaskMemory

                val = res["quotation"].get("total_contract_value_usd")
                amt_str = f"${val:,.2f} est." if val is not None else "budget unspecified"
                PersistentTaskMemory(self.ws).record_operator_outcome(
                    res["proposal_id"],
                    f"CEO plan & draft quotation for {res['client_company']} ({amt_str})",
                    outcome="DRAFTED",
                    source="ceo_workflow",
                )
            except Exception:
                pass

        lines = [
            f"**AI CEO Business Plan (`{res['proposal_id']}`, `{res['approval_status']}`, persisted=`{res['persisted']}`)**",
            "",
            "**Verified Facts:**",
            *[f"- {x}" for x in res["verified_facts"]],
            "",
            "**Estimates (Not Verified Revenue):**",
            *[f"- {x}" for x in res["estimates"]],
            "",
            "**Assumptions:**",
            *[f"- {x}" for x in res["assumptions"]],
            "",
            "**Missing Information:**",
            *([f"- {x}" for x in res["missing_info"]] or ["- None."]),
            "",
            "**Execution Plan & Deliverables:**",
            *[f"- {x}" for x in res["execution_plan"]],
            *[f"- {x}" for x in res["deliverables"]],
            "",
            "**Identified Risks & Next Steps:**",
            *[f"- Risk: {x}" for x in res["risks"]],
            *[f"- Next: {x}" for x in res["next_steps"]],
        ]
        return (
            "\n".join(lines),
            "deterministic_ceo_business_plan" if confirm_save else "deterministic_ceo_business_preview",
            0,
            res,
        )

    def _execute_integrated_digest(self) -> tuple[str, str, int, Dict[str, Any]]:
        """Read existing priority and reminder stores without model calls or delivery side effects."""
        from ..assistant.executive_briefing import ExecutiveBriefingGenerator

        generator = ExecutiveBriefingGenerator(workspace_root=self.ws)
        digest = generator.build_integrated_digest_section(now=datetime.now(timezone.utc))
        priorities = digest["priority_briefing"]
        reminders = digest["reminder_digest"]

        def safe_label(value: Any) -> str:
            raw = str(value or "")
            if detect_secret_in_text(raw):
                return "[REDACTED]"
            return sanitize_text(" ".join(raw.split()))[:240]

        lines = [
            "**Integrated daily briefing**",
            f"Active objectives: {priorities['total_active']}.",
            "",
            "**Top priorities**",
        ]
        top_tasks = priorities["top_tasks"]
        blocked_tasks = priorities["blocked_tasks"]
        if not top_tasks:
            lines.append("- No unblocked priorities available.")
        for task in top_tasks[:8]:
            lines.append(
                f"- {safe_label(task['title'])} ({safe_label(task['objective_id'])})"
                f" — {safe_label(task['recommended_action'])}"
            )
        if len(top_tasks) > 8:
            lines.append(f"- {len(top_tasks) - 8} more priorities.")
        if blocked_tasks:
            lines.extend(["", f"**Blocked objectives ({len(blocked_tasks)})**"])
            for task in blocked_tasks[:8]:
                lines.append(f"- {safe_label(task['title'])} ({safe_label(task['objective_id'])})")
            if len(blocked_tasks) > 8:
                lines.append(f"- {len(blocked_tasks) - 8} more blocked objectives.")

        lines.extend([
            "",
            "**Actionable reminders**",
            f"{reminders['pending_count']} pending (unnotified, overdue or due within 24 hours).",
        ])
        for key, label in (
            ("overdue_ids", "Overdue"),
            ("critical_ids", "Due within 2 hours"),
            ("warning_ids", "Due within 24 hours"),
        ):
            ids = reminders[key]
            if not ids:
                continue
            lines.append(f"- {label} ({len(ids)}):")
            for reminder_id in ids[:8]:
                item = generator.rem_mgr.get_reminder(reminder_id)
                name = safe_label(item.title) if item is not None else ""
                lines.append(f"  - {name} ({safe_label(reminder_id)})" if name
                             else f"  - {safe_label(reminder_id)}")
            if len(ids) > 8:
                lines.append(f"  - {len(ids) - 8} more reminders.")
        if not reminders["store_exists"]:
            lines.append("- No reminder store has been created yet.")

        missing_deadlines = len(priorities["missing_deadline_ids"])
        invalid_deadlines = len(priorities["invalid_deadline_ids"])
        invalid_reminders = len(reminders["invalid_deadline_ids"])
        if missing_deadlines or invalid_deadlines or invalid_reminders:
            lines.append(
                f"\nData quality: {missing_deadlines} objectives without deadlines, "
                f"{invalid_deadlines} invalid objective deadlines, "
                f"{invalid_reminders} invalid reminder deadlines."
            )
        return (
            "\n".join(lines),
            "deterministic_integrated_digest",
            0,
            {
                "total_active": priorities["total_active"],
                "blocked_count": len(blocked_tasks),
                "pending_count": reminders["pending_count"],
            },
        )

    @staticmethod
    def _parse_explicit_deadline(value: str) -> datetime:
        """Accept only unambiguous ISO-8601 times with an explicit UTC offset."""
        value = value.strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})", value):
            raise ValueError("Use an ISO date and time with timezone, e.g. 2026-12-08T09:00+05:30.")
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)

    def _get_configured_timezone(self) -> Optional[Any]:
        """Load explicitly configured personal timezone from config/milo_policy.json."""
        from datetime import timedelta
        from zoneinfo import ZoneInfo

        cfg_path = self.ws / "config" / "milo_policy.json"
        if not cfg_path.exists():
            return None
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        tz_val = str(cfg.get("personal_timezone") or cfg.get("timezone") or "").strip()
        if not tz_val:
            return None
        m_off = re.fullmatch(r"([+-])(\d{2}):(\d{2})", tz_val)
        if m_off:
            sign = 1 if m_off.group(1) == "+" else -1
            return timezone(sign * timedelta(hours=int(m_off.group(2)), minutes=int(m_off.group(3))))
        try:
            return ZoneInfo(tz_val)
        except Exception:
            return None

    def _parse_natural_deadline(self, value: str, *, now: Optional[datetime] = None) -> datetime:
        """Parse explicit ISO deadline OR relative English/Hinglish date with explicit time in configured timezone."""
        from datetime import date, time as dt_time, timedelta

        raw = value.strip()
        try:
            return self._parse_explicit_deadline(raw)
        except ValueError:
            pass

        tz = self._get_configured_timezone()
        if tz is None:
            raise ValueError("No configured personal_timezone; provide an ISO timestamp with timezone.")

        now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
        low = re.sub(r"\s+", " ", raw.lower()).strip()

        # 1. Resolve date token
        target_date: Optional[date] = None
        rest = low
        for tok, delta_days in (
            ("day after tomorrow", 2),
            ("parso", 2),
            ("tomorrow", 1),
            ("kal", 1),
            ("today", 0),
            ("aaj", 0),
        ):
            m_d = re.match(rf"^(?:{re.escape(tok)})\b(.*)$", low)
            if m_d:
                target_date = now_local.date() + timedelta(days=delta_days)
                rest = m_d.group(1).strip()
                break
        if target_date is None:
            m_iso_d = re.match(r"^(\d{4}-\d{2}-\d{2})\b(.*)$", low)
            if m_iso_d:
                target_date = date.fromisoformat(m_iso_d.group(1))
                rest = m_iso_d.group(2).strip()
        if target_date is None:
            raise ValueError("Missing or ambiguous date (use today/aaj, tomorrow/kal, parso, or YYYY-MM-DD).")

        # 2. Strip optional prepositions around time
        rest = re.sub(r"^(?:at|ko|par|pe)\s+", "", rest).strip()
        if not rest:
            raise ValueError("Missing explicit time; clarify e.g. 'tomorrow 09:00' or 'kal subah 9 baje'.")

        # 3. Parse explicit time with unambiguous period
        period: Optional[str] = None
        if re.search(r"\b(?:subah|morning)\b", rest):
            period = "am"
        elif re.search(r"\b(?:dopahar|afternoon|shaam|evening|raat|night)\b", rest):
            period = "pm"
        rest_clean = re.sub(r"\b(?:subah|morning|dopahar|afternoon|shaam|evening|raat|night|baje)\b", "", rest).strip()
        m_t = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", rest_clean)
        if not m_t:
            raise ValueError("Ambiguous time format.")
        hour = int(m_t.group(1))
        minute = int(m_t.group(2) or 0)
        ampm = m_t.group(3) or period
        if minute > 59 or hour > 23:
            raise ValueError("Invalid hour/minute.")

        if ampm is None:
            # 24h explicit HH:MM with minute or hour >= 13 is unambiguous; bare '9' or '9:00' without am/pm is ambiguous
            if m_t.group(2) is None or (1 <= hour <= 12):
                raise ValueError("Ambiguous AM/PM; specify am/pm, subah/shaam, or 24-hour HH:MM >= 13:00.")
        else:
            if hour < 1 or hour > 12:
                raise ValueError("12-hour clock hour must be 1–12.")
            if ampm == "am":
                hour = 0 if hour == 12 else hour
            else:
                hour = 12 if hour == 12 else hour + 12

        return datetime.combine(target_date, dt_time(hour=hour, minute=minute), tzinfo=tz).astimezone(timezone.utc)

    def _personal_workflow_lock(self) -> Path:
        return assert_dev_path_contained(self.ws / "data" / "personal_assistant" / ".chat_workflow.lock", self.ws)

    def _execute_dated_personal_task(
        self, title: str, deadline: str
    ) -> tuple[str, str, int, Dict[str, Any]]:
        from ..assistant.personal_objectives import PersonalObjectivesManager

        title = title.strip()
        try:
            if not title or len(title) > 240:
                raise ValueError("Task title must contain 1–240 characters.")
            when = self._parse_natural_deadline(deadline)
        except ValueError:
            return (
                "No task saved. Use: add personal task <title> due 2026-12-08T09:00+05:30.",
                "deterministic_personal_input_required", 0, {"saved": False},
            )
        with cross_process_file_lock(self._personal_workflow_lock()):
            mgr = PersonalObjectivesManager(self.ws)
            oid = f"TASK-{uuid.uuid4().hex[:12].upper()}"
            obj = mgr.create_objective(
                objective_id=oid, title=title, description=f"Local personal task: {title}",
                target_deadline=when.isoformat(),
            )
        return (
            f"Saved personal task {obj.objective_id}: {sanitize_text(obj.title)}. "
            f"Deadline: {obj.target_deadline} (UTC).",
            "deterministic_personal_task_saved", 0,
            {"objective_id": obj.objective_id, "target_deadline": obj.target_deadline, "saved": True},
        )

    def _execute_personal_task_status(
        self, action: str, objective_id: str
    ) -> tuple[str, str, int, Dict[str, Any]]:
        from ..assistant.models import ObjectiveStatus
        from ..assistant.personal_objectives import PersonalObjectivesManager

        with cross_process_file_lock(self._personal_workflow_lock()):
            mgr = PersonalObjectivesManager(self.ws)
            obj = mgr.get_objective(objective_id)
            if obj is None:
                return (
                    "No matching personal objective. Use the exact ID from /digest or your task list.",
                    "deterministic_personal_task_not_found", 0, {"updated": False},
                )
            desired = ObjectiveStatus.COMPLETED if action == "complete" else ObjectiveStatus.ACTIVE
            if action == "reopen" and obj.status not in (ObjectiveStatus.COMPLETED, ObjectiveStatus.ACTIVE):
                return (
                    "Only completed tasks can be reopened. Existing paused/blocked status was preserved.",
                    "deterministic_personal_input_required", 0, {"updated": False},
                )
            changed = obj.status != desired
            if changed:
                obj = mgr.update_objective(objective_id, status=desired)
                if desired == ObjectiveStatus.COMPLETED:
                    try:
                        from ..context.task_memory import PersistentTaskMemory

                        PersistentTaskMemory(self.ws).record_operator_outcome(
                            obj.objective_id,
                            obj.title,
                            outcome="COMPLETED",
                            source="personal_objective",
                        )
                    except Exception:
                        pass
        return (
            f"Personal task {obj.objective_id} is {obj.status.value}.",
            "deterministic_personal_task_status", 0,
            {"objective_id": obj.objective_id, "status": obj.status.value, "updated": changed},
        )

    def _execute_timed_reminder(self, cleaned: str) -> tuple[str, str, int, Dict[str, Any]]:
        import hashlib
        from ..assistant.reminder_manager import ReminderManager

        match = (
            re.fullmatch(r"remind me to\s+(.+?)\s+(?:at|on)\s+(.+)", cleaned, re.IGNORECASE)
            or re.fullmatch(r"yaad dilana\s+(.+?)\s+(?:at|ko|par)\s+(.+)", cleaned, re.IGNORECASE)
            or re.fullmatch(r"mujhe\s+(.+?)\s+(?:ko|par)\s+(.+?)\s+yaad\s+dil(?:a|ana|a\s+dena)", cleaned, re.IGNORECASE)
            or re.fullmatch(r"(.+?)\s+ka\s+reminder\s+(.+?)\s+(?:ko|par)\s+lagao", cleaned, re.IGNORECASE)
        )
        try:
            if not match:
                raise ValueError("Explicit reminder time required.")
            if re.match(r"^mujhe\s+", cleaned, re.IGNORECASE):
                when_raw, title = match.group(1).strip(), match.group(2).strip()
            else:
                title, when_raw = match.group(1).strip(), match.group(2).strip()
            if not title or len(title) > 240:
                raise ValueError("Invalid reminder title.")
            when = self._parse_natural_deadline(when_raw)
            if when <= datetime.now(timezone.utc):
                raise ValueError("Reminder time must be in the future.")
        except ValueError:
            return (
                "No reminder saved. Use: remind me to <action> at 2026-12-08T09:00+05:30 "
                "(a future date and time with your timezone).",
                "deterministic_personal_input_required", 0, {"saved": False},
            )
        stamp = when.isoformat()
        rid = "REM-CHAT-" + hashlib.sha256((title + "\n" + stamp).encode("utf-8")).hexdigest()[:24]
        with cross_process_file_lock(self._personal_workflow_lock()):
            mgr = ReminderManager(self.ws)
            existing = mgr.get_reminder(rid)
            if existing is None:
                mgr.add_reminder(rid, title, stamp)
        return (
            f"{'Saved' if existing is None else 'Already saved'} reminder {rid}: "
            f"{sanitize_text(title)} at {stamp} (UTC). "
            "View pending reminders with /digest. Audible or external delivery is not implied.",
            "deterministic_personal_reminder_saved", 0,
            {"reminder_id": rid, "target_deadline": stamp, "saved": True, "created": existing is None},
        )

    def _execute_add_personal_task(self, title: str) -> tuple[str, str, int, Dict[str, Any]]:
        """Create a validated reversible local task in PersonalObjectivesManager (Q8)."""
        from ..assistant.personal_objectives import PersonalObjectivesManager
        with cross_process_file_lock(self._personal_workflow_lock()):
            mgr = PersonalObjectivesManager(self.ws)
            oid = f"TASK-{uuid.uuid4().hex[:8].upper()}"
            obj = mgr.create_objective(objective_id=oid, title=title, description=f"Local personal task: {title}")
        return (
            f"Added personal task `{obj.objective_id}`: **{obj.title}** (saved to local objectives store).",
            "deterministic_task_organizer",
            0,
            {"objective_id": obj.objective_id, "title": obj.title},
        )

    def _execute_remember_decision(self, decision_text: str) -> tuple[str, str, int, Dict[str, Any]]:
        """Persist a deduplicated, secret-checked project decision to PersistentTaskMemory and KnowledgeVault."""
        import hashlib
        from ..assistant.personal_knowledge_vault import PersonalKnowledgeVault
        from ..context.task_memory import PersistentTaskMemory
        from ..security.local_credential_store import detect_secret_in_text

        raw = " ".join(str(decision_text or "").strip().split())
        if not raw or len(raw) > 500:
            return (
                "Clarification needed: provide a concise decision (1–500 chars), e.g. `remember decision: Keep AppContainer offline`.",
                "deterministic_memory_input_required",
                0,
                {"recorded": False},
            )
        if detect_secret_in_text(raw):
            return (
                "Blocked: decision appears to contain a secret or credential and was not stored.",
                "safety_refusal",
                0,
                {"recorded": False, "reason": "secret_detected"},
            )
        clean = sanitize_text(raw)
        dec_id = "DEC-" + hashlib.sha256(clean.encode("utf-8")).hexdigest()[:12].upper()
        mem = PersistentTaskMemory(self.ws)
        rec_res = mem.record_operator_outcome(dec_id, clean, outcome="DECIDED", source="project_decision")

        vault_dir = assert_dev_path_contained(self.ws / "data" / "knowledge_vault", self.ws)
        vault = PersonalKnowledgeVault(vault_dir=vault_dir, auto_index=True)
        existing_note = vault.get_note(f"{dec_id.lower()}.md")
        if existing_note is None:
            vault.add_note(
                title=f"Decision {dec_id}",
                content=clean,
                tags=["decision", "project_context"],
                note_id=f"{dec_id.lower()}.md",
                persist=True,
            )
        return (
            f"{'Recorded' if existing_note is None else 'Already recorded'} decision `{dec_id}`: {clean}",
            "deterministic_decision_recorded",
            0,
            {"recorded": rec_res.get("recorded", False), "decision_id": dec_id, "duplicate": existing_note is not None},
        )

    def _execute_task_memory_query(self, query: str) -> tuple[str, str, int, Dict[str, Any]]:
        """Answer deterministic task-history & project-context queries via FTS5 + KnowledgeVault (Q9 + Q4)."""
        from ..assistant.personal_knowledge_vault import PersonalKnowledgeVault
        from ..context.task_memory import PersistentTaskMemory
        from ..security.local_credential_store import detect_secret_in_text

        mem = PersistentTaskMemory(self.ws)
        mem.sync_task_records()
        ans = mem.answer_task_history_query(query, limit=5)

        vault_dir = assert_dev_path_contained(self.ws / "data" / "knowledge_vault", self.ws)
        vault_matches: List[Dict[str, str]] = []
        if vault_dir.is_dir():
            vault = PersonalKnowledgeVault(vault_dir=vault_dir, auto_index=True)
            for hit in vault.search(query=query, limit=3):
                snippet = sanitize_text(hit.note.content)[:180]
                if detect_secret_in_text(snippet) or detect_secret_in_text(hit.note.title):
                    continue
                vault_matches.append(
                    {
                        "note_id": hit.note.note_id,
                        "title": sanitize_text(hit.note.title),
                        "snippet": snippet,
                    }
                )

        if not ans.get("observations") and not vault_matches:
            return (
                f"No verified memory or project context matched `{sanitize_text(query)}`.",
                "deterministic_task_memory",
                0,
                {**ans, "status": "NO_MATCH", "vault_matches": []},
            )

        obs_lines = [
            f"- `{o['task_id']}` (`{o['source']}`, `{o['outcome']}`): {o['summary']}"
            for o in ans.get("observations", [])
        ] or ["- None matched in task history."]
        ctx_lines = [
            f"- `{v['note_id']}` (**{v['title']}**): {v['snippet']}"
            for v in vault_matches
        ] or ["- None matched in project knowledge vault."]
        sug_lines = [f"- {s}" for s in ans.get("suggestions", [])]
        return (
            f"**Persistent Task & Project Memory (`MATCHED`):**\n"
            "**Task & Decision Observations:**\n" + "\n".join(obs_lines)
            + "\n\n**Project Knowledge Context (Top-3):**\n" + "\n".join(ctx_lines)
            + "\n\n**Suggestions (read-only):**\n" + "\n".join(sug_lines),
            "deterministic_task_memory",
            0,
            {**ans, "status": "MATCHED", "vault_matches": vault_matches},
        )

    def _execute_self_dev_backlog_selection(self) -> tuple[str, str, int, Dict[str, Any]]:
        """Rank concrete unmet self-dev tasks without AI calls, dispatch, or promotion (Q10)."""
        from ..self_dev.backlog_selector import SelfDevBacklogSelector
        res = SelfDevBacklogSelector(self.ws).select_backlog(max_ready_tasks=2)
        ready_lines = [
            f"- `{t['task_id']}` (score={t['rank_score']}, scope={', '.join(t['allowed_target_files'])}, status={t['dispatch_status']})"
            for t in res.get("ready_task_definitions", [])
        ] or ["- None eligible."]
        blocked_lines = [f"- `{b['id']}`: {b['reason']}" for b in res.get("blocked_items", [])]
        return (
            "**Self-Development Backlog Selection (`0` AI calls, not dispatched, no promotion):**\n"
            "**Ready Task Definitions (Top 2):**\n" + "\n".join(ready_lines)
            + "\n\n**Blocked Items:**\n" + "\n".join(blocked_lines),
            "deterministic_self_dev_backlog",
            0,
            res,
        )
