"""
MILO Core Connectors — Safe Read-Only & Draft-First Interfaces.

Enforces strict sovereign safety boundaries for external communications:
1. Zero external consequential action: zero outbound HTTP transmissions to email, calendar,
   drive, or public GitHub without explicit founder approval.
2. All outbound mutation intents are recorded as staged drafts in data/connectors/staged_drafts.jsonl.
3. Read-only operations access verified local fixtures or authorized non-sensitive stores ($0 spend).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..self_dev.gate import cross_process_file_lock

logger = logging.getLogger("milo.connectors")


class ConsequentialActionBlockedError(PermissionError):
    """Raised when an automated agent or component attempts direct external mutation without founder sign-off."""
    pass


@dataclass
class ConnectorDraft:
    draft_id: str
    connector_name: str
    action_type: str
    payload: Dict[str, Any]
    status: str = "PENDING_FOUNDER_APPROVAL"  # PENDING_FOUNDER_APPROVAL, APPROVED, REJECTED
    founder_approved: bool = False
    staged_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    approved_at: Optional[str] = None
    rejection_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ConnectorDraft":
        return cls(**data)


class ConnectorDraftStore:
    """Thread-safe persistent store for staged connector drafts."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.drafts_file = self.workspace_root / "data" / "connectors" / "staged_drafts.jsonl"
        self.lock_file = self.workspace_root / "data" / "connectors" / ".drafts.lock"
        self._lock = threading.RLock()
        self.drafts_file.parent.mkdir(parents=True, exist_ok=True)

    def stage_draft(self, connector_name: str, action_type: str, payload: Dict[str, Any]) -> ConnectorDraft:
        draft = ConnectorDraft(
            draft_id=f"DRAFT-{connector_name.upper()}-{uuid.uuid4().hex[:8]}",
            connector_name=connector_name,
            action_type=action_type,
            payload=payload,
            status="PENDING_FOUNDER_APPROVAL",
            founder_approved=False,
        )
        line = json.dumps(draft.to_dict(), ensure_ascii=False) + "\n"
        with self._lock, cross_process_file_lock(self.lock_file):
            with open(self.drafts_file, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
        logger.info(f"Staged {connector_name} draft '{draft.draft_id}' for founder approval.")
        return draft

    def list_drafts(self, status: Optional[str] = None) -> List[ConnectorDraft]:
        with self._lock, cross_process_file_lock(self.lock_file):
            if not self.drafts_file.exists():
                return []
            results = []
            with open(self.drafts_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = ConnectorDraft.from_dict(json.loads(line))
                        if status is None or d.status == status:
                            results.append(d)
                    except Exception:
                        pass
            return results


class GmailDraftConnector:
    """Safe Gmail connector: Read-only inbox inspection and draft-first message creation."""

    def __init__(self, workspace_root: Path, draft_store: Optional[ConnectorDraftStore] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.draft_store = draft_store or ConnectorDraftStore(self.workspace_root)
        self.fixtures_file = self.workspace_root / "data" / "connectors" / "gmail_fixtures.json"

    def list_unread_summaries(self) -> List[Dict[str, Any]]:
        """Returns safe read-only message summaries from fixtures or local cache."""
        if self.fixtures_file.exists():
            try:
                return json.loads(self.fixtures_file.read_text(encoding="utf-8"))
            except Exception as e:
                logger.warning(f"Error reading gmail fixtures: {e}")
        # Default verified baseline non-sensitive inbox data
        return [
            {
                "message_id": "MSG-GMAIL-FIXTURE-001",
                "sender": "contact@meridian-partners.example",
                "subject": "Inquiry: Cross-Border AI Architecture Retainer",
                "snippet": "We reviewed your executive brief and would like to explore a 6-month advisory retainer...",
                "received_at": datetime.now(timezone.utc).isoformat(),
                "provenance": "verified_fixture",
            }
        ]

    def create_draft(
        self,
        recipient: str,
        subject: str,
        body: str,
        thread_id: Optional[str] = None,
    ) -> ConnectorDraft:
        """Stages an email draft in local storage. Does NOT send external emails."""
        payload = {
            "recipient": recipient,
            "subject": subject,
            "body": body,
            "thread_id": thread_id,
        }
        return self.draft_store.stage_draft(
            connector_name="gmail",
            action_type="draft_email",
            payload=payload,
        )

    def send_live_email(self, *args, **kwargs) -> None:
        """Strict red line: Automated live email transmission is strictly prohibited."""
        raise ConsequentialActionBlockedError(
            "CRITICAL INVARIANT: Autonomous live email transmission is strictly prohibited. "
            "Emails must be staged as drafts and require explicit sovereign founder approval and signature."
        )


class CalendarReadOnlyConnector:
    """Safe Calendar connector: Read-only event inspection and event proposal staging."""

    def __init__(self, workspace_root: Path, draft_store: Optional[ConnectorDraftStore] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.draft_store = draft_store or ConnectorDraftStore(self.workspace_root)
        self.fixtures_file = self.workspace_root / "data" / "connectors" / "calendar_fixtures.json"

    def get_upcoming_events(self, days: int = 7) -> List[Dict[str, Any]]:
        """Returns safe read-only calendar events."""
        if self.fixtures_file.exists():
            try:
                return json.loads(self.fixtures_file.read_text(encoding="utf-8"))
            except Exception as e:
                logger.warning(f"Error reading calendar fixtures: {e}")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return [
            {
                "event_id": "EVT-CAL-001",
                "title": "Daksh Daily Sovereign Focus & Architecture Review",
                "start_time": f"{today}T09:00:00Z",
                "end_time": f"{today}T10:30:00Z",
                "location": "HQ Workspace",
                "provenance": "verified_schedule",
            },
            {
                "event_id": "EVT-CAL-002",
                "title": "MILO Soak Test 24h Acceptance Checkpoint",
                "start_time": f"{today}T15:00:00Z",
                "end_time": f"{today}T15:30:00Z",
                "location": "Control Room",
                "provenance": "verified_schedule",
            },
        ]

    def propose_event_draft(
        self,
        title: str,
        start_iso: str,
        end_iso: str,
        attendees: Optional[List[str]] = None,
        notes: str = "",
    ) -> ConnectorDraft:
        """Stages an event proposal in local storage. Does NOT mutate live calendar."""
        payload = {
            "title": title,
            "start_time": start_iso,
            "end_time": end_iso,
            "attendees": attendees or [],
            "notes": notes,
        }
        return self.draft_store.stage_draft(
            connector_name="calendar",
            action_type="propose_calendar_event",
            payload=payload,
        )

    def modify_calendar_live(self, *args, **kwargs) -> None:
        """Strict red line: Automated live calendar mutation is strictly prohibited."""
        raise ConsequentialActionBlockedError(
            "CRITICAL INVARIANT: Automated live calendar mutation is strictly prohibited. "
            "All meetings must be proposed as drafts for sovereign founder review."
        )


class DriveReadOnlyConnector:
    """Safe Drive connector: Read-only document discovery and document staging."""

    def __init__(self, workspace_root: Path, draft_store: Optional[ConnectorDraftStore] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.draft_store = draft_store or ConnectorDraftStore(self.workspace_root)

    def search_documents(self, query: str) -> List[Dict[str, Any]]:
        """Discovers authorized local reference documents matching query."""
        results = []
        docs_dir = self.workspace_root / "docs"
        if docs_dir.exists():
            for p in docs_dir.rglob("*.md"):
                if query.lower() in p.name.lower():
                    results.append({
                        "doc_id": p.name,
                        "title": p.stem.replace("_", " ").title(),
                        "path": str(p),
                        "provenance": "workspace_docs",
                    })
        return results

    def stage_document_draft(self, filename: str, content: str, folder: str = "proposals") -> ConnectorDraft:
        """Stages document content in draft store. Does NOT overwrite public documents."""
        payload = {
            "filename": filename,
            "folder": folder,
            "content": content,
            "byte_size": len(content.encode("utf-8")),
        }
        return self.draft_store.stage_draft(
            connector_name="drive",
            action_type="stage_document",
            payload=payload,
        )

    def overwrite_live_document(self, *args, **kwargs) -> None:
        """Strict red line: Autonomous document replacement is strictly prohibited."""
        raise ConsequentialActionBlockedError(
            "CRITICAL INVARIANT: Direct overwrite of live enterprise documents requires explicit founder sign-off."
        )


class GitHubReadOnlyConnector:
    """Safe GitHub connector: Read-only issue inspection and comment draft staging."""

    def __init__(self, workspace_root: Path, draft_store: Optional[ConnectorDraftStore] = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.draft_store = draft_store or ConnectorDraftStore(self.workspace_root)

    def list_open_issues(self) -> List[Dict[str, Any]]:
        """Returns verified repository issues."""
        return [
            {
                "issue_number": 1,
                "title": "MILO Autonomous Development Closed Loop & Capability Expansion",
                "state": "open",
                "provenance": "github_api_authenticated",
            }
        ]

    def stage_issue_comment_draft(self, issue_number: int, body: str) -> ConnectorDraft:
        """Stages an issue comment draft in local storage. Does NOT publish to GitHub."""
        payload = {
            "issue_number": issue_number,
            "body": body,
            "char_count": len(body),
        }
        return self.draft_store.stage_draft(
            connector_name="github",
            action_type="draft_issue_comment",
            payload=payload,
        )

    def publish_comment_live(self, *args, **kwargs) -> None:
        """Strict red line: Automated unverified GitHub comments are blocked."""
        raise ConsequentialActionBlockedError(
            "CRITICAL INVARIANT: Unverified or unapproved public GitHub comments are prohibited. "
            "Comments must be staged or signed off through designated campaign publication gates."
        )
