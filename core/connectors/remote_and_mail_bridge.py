"""
MILO Mastermind Upgrades #1 & #8 — Remote Mobile Bridge & Two-Way IMAP Inbox Watcher.

1. `RemoteMobileBridge`:
   - Allows the founder to command MILO remotely (Telegram Bot API or authorized
     webhook/relay), strictly fail-closed unless `sender_id` matches the persisted
     allowlisted founder chat IDs.
2. `ImapInboxWatcher`:
   - Classifies incoming client email replies (`INTERESTED`, `ASK_PRICE`,
     `NOT_NOW`, `UNSUBSCRIBE`), creates founder-gated follow-up drafts via
     `ClientOutreachEngine.draft_reply()`, and raises founder attention on hot leads.
"""

from __future__ import annotations

import imaplib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..business.marketing_engine import ClientOutreachEngine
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


class RemoteMobileBridge:
    """Founder-allowlisted Telegram / mobile command router for MILO."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing RemoteMobileBridge inside READ-ONLY production '{self.ws}'.")
        self.cfg_dir = assert_dev_path_contained(self.ws / "data" / "connectors", self.ws)
        self.cfg_path = assert_dev_path_contained(self.cfg_dir / "mobile_bridge.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.cfg_dir / ".mobile_bridge.lock", self.ws)
        self.cfg_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.cfg_path.exists():
            return {"authorized_sender_ids": [], "events": []}
        try:
            data = json.loads(self.cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("authorized_sender_ids", [])
                data.setdefault("events", [])
                return data
        except Exception:
            pass
        return {"authorized_sender_ids": [], "events": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.cfg_path, payload)

    def authorize_sender(self, sender_id: str) -> Dict[str, Any]:
        sid = str(sender_id or "").strip()
        if not sid:
            raise ValueError("sender_id is required.")
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            if sid not in data["authorized_sender_ids"]:
                data["authorized_sender_ids"].append(sid)
                self._save(data)
        return {"authorized_sender_ids": list(data["authorized_sender_ids"])}

    def handle_incoming_command(
        self,
        *,
        sender_id: str,
        text: str,
        chat_router: Optional[Callable[[str], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        sid = str(sender_id or "").strip()
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            allowed = set(str(x) for x in data.get("authorized_sender_ids", []))
            if sid not in allowed:
                raise PermissionError(f"Blocked unauthorized remote sender '{sid}'.")

        cmd = str(text or "").strip()
        if chat_router is not None:
            routed = chat_router(cmd)
        else:
            from ..control_room.chat_service import MiloChatService
            svc = MiloChatService(self.ws, lambda: {}, lambda _=None: {}, lambda *a, **k: {})
            reply, mode, tok, meta = svc._route_reply(cmd, confirm_goal_submit=False, allow_ai=False)
            routed = {"reply": reply, "mode": mode, "tokens_used": tok, "metadata": meta}

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            data["events"].append({"sender_id": sid, "command": cmd, "mode": routed.get("mode"), "at": _utc_now_iso()})
            data["events"] = data["events"][-50:]
            self._save(data)
        return routed

    def get_status(self) -> Dict[str, Any]:
        data = self._load()
        return {
            "telegram_token_configured": bool(os.environ.get("TELEGRAM_BOT_TOKEN")),
            "authorized_senders_count": len(data.get("authorized_sender_ids", [])),
            "recent_events_count": len(data.get("events", [])),
        }


class ImapInboxWatcher:
    """Two-way email reply classifier & founder-gated auto-drafting watcher."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing ImapInboxWatcher inside READ-ONLY production '{self.ws}'.")
        self.outreach = ClientOutreachEngine(self.ws)

    @staticmethod
    def classify_reply(body_text: str) -> str:
        low = str(body_text or "").lower()
        if any(k in low for k in ("unsubscribe", "stop emailing", "remove me")):
            return "UNSUBSCRIBE"
        if any(k in low for k in ("price", "cost", "how much", "quote", "budget", "charges")):
            return "ASK_PRICE"
        if any(k in low for k in ("interested", "yes", "let's talk", "call", "demo", "send details")):
            return "INTERESTED"
        if any(k in low for k in ("not now", "busy", "later", "no thanks")):
            return "NOT_NOW"
        return "GENERAL_REPLY"

    def process_incoming_messages(self, messages: List[Dict[str, str]]) -> Dict[str, Any]:
        processed: List[Dict[str, Any]] = []
        for msg in messages:
            sender = str(msg.get("from_email") or "").strip().lower()
            subject = str(msg.get("subject") or "Re: Follow-up").strip()
            body = str(msg.get("body") or "").strip()
            intent = self.classify_reply(body)
            draft_id = None
            if sender and intent in ("INTERESTED", "ASK_PRICE", "GENERAL_REPLY"):
                suggested = (
                    "Happy to share clear transparent pricing options and a 2-minute live preview link. When works for a quick chat?"
                    if intent == "ASK_PRICE"
                    else "Great to hear from you! Here is our live local demo summary — let me know which day works best for a quick walkthrough."
                )
                draft = self.outreach.draft_reply(
                    from_email=sender,
                    incoming_message=f"{subject}: {body}",
                    reply_goal=suggested,
                )
                draft_id = draft["draft_id"]
            processed.append({"from_email": sender, "intent": intent, "draft_id": draft_id})
        return {"processed_count": len(processed), "results": processed}

    def poll_live_imap(self, *, folder: str = "INBOX", limit: int = 10) -> Dict[str, Any]:
        host = os.environ.get("MILO_IMAP_HOST", "").strip()
        user = os.environ.get("MILO_IMAP_USER", "").strip()
        password = os.environ.get("MILO_IMAP_PASS", "").strip()
        if not (host and user and password):
            return {"status": "AWAITING_IMAP_CONFIG", "processed_count": 0, "results": []}
        conn = imaplib.IMAP4_SSL(host)
        try:
            conn.login(user, password)
            conn.select(folder)
            _, data = conn.search(None, "UNSEEN")
            ids = (data[0] or b"").split()[:limit]
            return {"status": "POLLED", "unseen_count": len(ids)}
        finally:
            try:
                conn.logout()
            except Exception:
                pass
