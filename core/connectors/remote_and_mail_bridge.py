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

import email
import imaplib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from email.header import decode_header
from email.utils import parseaddr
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

    _AUTOMATED_SENDER_RE = re.compile(
        r"(?i)(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer[-_]daemon|postmaster|notifications?@|updates?@|alerts?@|security@|support@|billing@|receipts?@|newsletter@|accounts\.google\.com|googlecommunityteam|@google\.com$|mail\.instagram\.com|facebookmail\.com|instagram\.com|linkedin\.com|github\.com|amazon\.)"
    )

    def process_incoming_messages(
        self,
        messages: List[Dict[str, str]],
        *,
        require_known_lead: bool = False,
    ) -> Dict[str, Any]:
        processed: List[Dict[str, Any]] = []
        known_emails: set[str] = set()
        known_domains: set[str] = set()
        if require_known_lead:
            try:
                for k in self.outreach._load_json_dict(self.outreach.leads_file).keys():
                    em_k = str(k).strip().lower()
                    known_emails.add(em_k)
                    if "@" in em_k:
                        known_domains.add(em_k.split("@", 1)[1])
                for d in self.outreach._load_json_dict(self.outreach.queue_file).values():
                    if d.get("status") == "SENT" and d.get("to_email"):
                        em_d = str(d["to_email"]).strip().lower()
                        known_emails.add(em_d)
                        if "@" in em_d:
                            known_domains.add(em_d.split("@", 1)[1])
            except Exception:
                pass
        for msg in messages:
            sender = str(msg.get("from_email") or "").strip().lower()
            subject = str(msg.get("subject") or "Re: Follow-up").strip()
            body = str(msg.get("body") or "").strip()
            if not sender or self._AUTOMATED_SENDER_RE.search(sender):
                processed.append({"from_email": sender, "intent": "IGNORED_AUTOMATED", "draft_id": None})
                continue
            intent = self.classify_reply(body)
            s_dom = sender.split("@", 1)[1] if "@" in sender else ""
            is_known = (sender in known_emails) or (bool(s_dom) and s_dom in known_domains)
            is_outreach_reply = subject.lower().startswith("re:") and any(w in f"{subject} {body}".lower() for w in ("website", "e-commerce", "ecommerce", "brand", "site"))
            if require_known_lead and not is_known and not is_outreach_reply:
                processed.append({"from_email": sender, "intent": "IGNORED_NON_LEAD", "draft_id": None})
                continue
            draft_id = None
            if intent in ("INTERESTED", "ASK_PRICE", "GENERAL_REPLY"):
                suggested = (
                    "Happy to share clear pricing and how our team can help your brand stand out. When works for a quick 10-minute call or WhatsApp chat?"
                    if intent == "ASK_PRICE"
                    else "Thanks for getting back! Let us know a good time for a quick call or WhatsApp chat to walk through ideas for your brand."
                )
                draft = self.outreach.draft_reply(
                    from_email=sender,
                    incoming_message=f"{subject}: {body}",
                    reply_goal=suggested,
                    sender_name="Daksh Jain",
                )
                draft_id = draft["draft_id"]
            processed.append({"from_email": sender, "intent": intent, "draft_id": draft_id, "body": body, "subject": subject})
        return {"processed_count": len(processed), "results": processed}

    @staticmethod
    def _decode_mime_header(raw_val: str) -> str:
        parts = []
        for chunk, charset in decode_header(str(raw_val or "")):
            if isinstance(chunk, bytes):
                parts.append(chunk.decode(charset or "utf-8", errors="replace"))
            else:
                parts.append(str(chunk))
        return " ".join("".join(parts).split()).strip()

    @staticmethod
    def _extract_email_body(msg: email.message.Message) -> str:
        plain_parts: List[str] = []
        html_parts: List[str] = []
        if msg.is_multipart():
            for part in msg.walk():
                ctype = str(part.get_content_type() or "").lower()
                disp = str(part.get("Content-Disposition") or "").lower()
                if "attachment" in disp:
                    continue
                payload = part.get_payload(decode=True)
                if not isinstance(payload, bytes):
                    continue
                charset = part.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
                if ctype == "text/plain":
                    plain_parts.append(text)
                elif ctype == "text/html":
                    html_parts.append(text)
        else:
            payload = msg.get_payload(decode=True)
            if isinstance(payload, bytes):
                charset = msg.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
                if str(msg.get_content_type() or "").lower() == "text/html":
                    html_parts.append(text)
                else:
                    plain_parts.append(text)
            else:
                plain_parts.append(str(msg.get_payload() or ""))
        if plain_parts:
            return " ".join("\n".join(plain_parts).split())[:1200]
        if html_parts:
            stripped = re.sub(r"<[^>]+>", " ", "\n".join(html_parts))
            return " ".join(stripped.split())[:1200]
        return ""

    def poll_live_imap(
        self,
        *,
        folder: str = "INBOX",
        limit: int = 10,
        imap_factory: Optional[Callable[[str], Any]] = None,
    ) -> Dict[str, Any]:
        host = os.environ.get("MILO_IMAP_HOST", "").strip()
        user = os.environ.get("MILO_IMAP_USER", "").strip()
        password = os.environ.get("MILO_IMAP_PASS", "").strip()
        if not (host and user and password):
            try:
                from ..security.local_credential_store import LocalCredentialStore
                mc = LocalCredentialStore(self.ws).get_mail_config(include_secret=True)
                if mc.get("configured") and mc.get("imap_pass"):
                    host = str(mc.get("imap_host") or "imap.gmail.com")
                    user = str(mc.get("imap_user") or mc.get("email") or "")
                    password = str(mc.get("imap_pass") or "")
            except Exception:
                pass
        if imap_factory is None and not (host and user and password):
            return {"status": "AWAITING_IMAP_CONFIG", "processed_count": 0, "results": []}
        conn = imap_factory(host) if imap_factory is not None else imaplib.IMAP4_SSL(host)
        fetched_msgs: List[Dict[str, str]] = []
        try:
            conn.login(user, password)
            conn.select(folder)
            _, data = conn.search(None, "UNSEEN")
            ids = (data[0] or b"").split()[: max(1, int(limit))]
            for uid in ids:
                status, msg_data = conn.fetch(uid, "(BODY.PEEK[])")
                if status != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for item in msg_data:
                    if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                        raw_bytes = bytes(item[1])
                        break
                if not raw_bytes:
                    continue
                parsed = email.message_from_bytes(raw_bytes)
                _, from_addr = parseaddr(str(parsed.get("From") or ""))
                subj = self._decode_mime_header(str(parsed.get("Subject") or "Re: Follow-up"))
                body = self._extract_email_body(parsed)
                if from_addr:
                    fetched_msgs.append({"from_email": from_addr, "subject": subj, "body": body})
        finally:
            try:
                conn.logout()
            except Exception:
                pass

        triage_res = self.process_incoming_messages(fetched_msgs, require_known_lead=True) if fetched_msgs else {"processed_count": 0, "results": []}
        return {
            "status": "POLLED",
            "unseen_count": len(ids),
            "processed_count": triage_res["processed_count"],
            "results": triage_res["results"],
        }
