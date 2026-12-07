"""
MILO Core Self-Development — Persistent Founder Attention Queue & Local Notification Adapter (M5).

Provides:
- Durable, cross-process-locked attention items for boundary events only
  (Approval required, Task blocked, Quota exhausted, Task failed,
   Milestone completed, Security warning).
- Alert deduplication on unresolved dedup keys so repeated runs/checks never spam.
- Local notification delivery adapter (optional local desktop toast + durable
  JSONL inbox fallback). Zero external emails, push APIs, or cloud webhooks.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..antigravity import sanitize_text
from .gate import cross_process_file_lock

logger = logging.getLogger("milo.self_dev.attention")


class AttentionCategory(str, Enum):
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    TASK_BLOCKED = "TASK_BLOCKED"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    TASK_FAILED = "TASK_FAILED"
    MILESTONE_COMPLETED = "MILESTONE_COMPLETED"
    SECURITY_WARNING = "SECURITY_WARNING"
    MISSION_BRIEFING = "MISSION_BRIEFING"


class AttentionSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ACTION_REQUIRED = "ACTION_REQUIRED"
    CRITICAL = "CRITICAL"


class ResolutionState(str, Enum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


DEFAULT_SEVERITY_BY_CATEGORY: Dict[AttentionCategory, AttentionSeverity] = {
    AttentionCategory.APPROVAL_REQUIRED: AttentionSeverity.ACTION_REQUIRED,
    AttentionCategory.TASK_BLOCKED: AttentionSeverity.WARNING,
    AttentionCategory.QUOTA_EXHAUSTED: AttentionSeverity.WARNING,
    AttentionCategory.TASK_FAILED: AttentionSeverity.CRITICAL,
    AttentionCategory.MILESTONE_COMPLETED: AttentionSeverity.INFO,
    AttentionCategory.SECURITY_WARNING: AttentionSeverity.CRITICAL,
    AttentionCategory.MISSION_BRIEFING: AttentionSeverity.INFO,
}


@dataclass
class FounderAttentionItem:
    """Single deduplicated boundary alert requiring or informing the founder."""

    item_id: str
    dedup_key: str
    category: AttentionCategory
    milestone_id: str
    subtask_id: Optional[str]
    severity: AttentionSeverity
    reason: str
    required_action: str
    evidence_path: str
    created_at: str
    updated_at: str
    occurrences: int = 1
    resolution_state: ResolutionState = ResolutionState.OPEN
    resolution_note: Optional[str] = None
    resolved_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["category"] = self.category.value if isinstance(self.category, Enum) else str(self.category)
        d["severity"] = self.severity.value if isinstance(self.severity, Enum) else str(self.severity)
        d["resolution_state"] = (
            self.resolution_state.value if isinstance(self.resolution_state, Enum) else str(self.resolution_state)
        )
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> FounderAttentionItem:
        return cls(
            item_id=data["item_id"],
            dedup_key=data["dedup_key"],
            category=AttentionCategory(data["category"]),
            milestone_id=data["milestone_id"],
            subtask_id=data.get("subtask_id"),
            severity=AttentionSeverity(data["severity"]),
            reason=data["reason"],
            required_action=data["required_action"],
            evidence_path=data.get("evidence_path", ""),
            created_at=data["created_at"],
            updated_at=data.get("updated_at", data["created_at"]),
            occurrences=int(data.get("occurrences", 1)),
            resolution_state=ResolutionState(data.get("resolution_state", "OPEN")),
            resolution_note=data.get("resolution_note"),
            resolved_at=data.get("resolved_at"),
        )


class LocalNotificationAdapter:
    """
    Local-only founder notification delivery:
    - Tries local Windows desktop notification only when explicitly enabled
      or an injectable local notifier callback is provided.
    - Always falls back to appending a durable local JSONL inbox record.
    - Strictly local: never sends external emails, push notifications, or webhooks.
    """

    def __init__(
        self,
        inbox_path: str,
        enable_windows_toast: bool = False,
        desktop_notifier: Optional[Callable[[FounderAttentionItem], bool]] = None,
        enable_audio_beeps: bool = True,
        workspace_root: Optional[Path] = None,
    ):
        self.inbox_path = Path(inbox_path).resolve()
        self.inbox_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.inbox_path.with_suffix(".lock")
        self.enable_windows_toast = enable_windows_toast
        self.desktop_notifier = desktop_notifier
        self.enable_audio_beeps = enable_audio_beeps
        self.workspace_root = Path(workspace_root).resolve() if workspace_root else self.inbox_path.parent.parent.parent

    def _probe_and_send_windows_toast(self, item: FounderAttentionItem) -> Tuple[bool, str]:
        """
        Best-effort local Windows desktop notification without stealing focus.

        Returns `(delivered_bool, status_detail)`. Never claims desktop delivery
        when OS notifications are disabled by the user/policy.
        """
        if not self.enable_windows_toast:
            return False, "desktop_toast_disabled_by_config"
        if sys.platform != "win32":
            return False, f"unsupported_platform:{sys.platform}"

        title = f"MILO: {item.category.value}"
        body = f"[{item.milestone_id}] {sanitize_text(item.reason)[:140]}"
        ps_script = (
            "$ErrorActionPreference = 'Stop'; "
            "$reg = Get-ItemProperty -Path 'HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\PushNotifications' "
            "-ErrorAction SilentlyContinue; "
            "if ($null -ne $reg -and $null -ne $reg.ToastEnabled -and [int]$reg.ToastEnabled -eq 0) { "
            "  Write-Output 'DELIVERY_BLOCKED:ToastEnabled=0'; exit 0 "
            "}; "
            "try { "
            "  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
            "  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
            "  $appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; "
            "  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId); "
            "  if ([string]$notifier.Setting -ne 'Enabled') { "
            "    Write-Output ('DELIVERY_BLOCKED:WinRTSetting=' + $notifier.Setting); exit 0 "
            "  }; "
            "  Add-Type -AssemblyName System.Web; "
            "  $escTitle = [System.Web.HttpUtility]::HtmlEncode(" + json.dumps(title) + "); "
            "  $escBody = [System.Web.HttpUtility]::HtmlEncode(" + json.dumps(body) + "); "
            "  $xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
            "  $xml.LoadXml('<toast><visual><binding template=\"ToastText02\"><text id=\"1\">' + $escTitle + '</text><text id=\"2\">' + $escBody + '</text></binding></visual></toast>'); "
            "  $toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
            "  $notifier.Show($toast); "
            "  Write-Output 'DELIVERY_OK:WINRT_TOAST'; exit 0 "
            "} catch { "
            "  Write-Output ('DELIVERY_ERROR:' + $_.Exception.Message); exit 1 "
            "}"
        )
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            startupinfo = None
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    ps_script,
                ],
                capture_output=True,
                text=True,
                timeout=4.0,
                check=False,
                creationflags=creation_flags,
                startupinfo=startupinfo,
            )
            out = (proc.stdout or "").strip()
            if proc.returncode == 0 and out.startswith("DELIVERY_OK:"):
                return True, out
            if out.startswith("DELIVERY_BLOCKED:"):
                return False, out
            return False, out or (proc.stderr or "").strip() or f"powershell_rc={proc.returncode}"
        except Exception as ex:
            logger.debug(f"Local Windows notification fallback triggered: {ex}")
            return False, f"exception:{ex}"

    def _try_windows_toast(self, item: FounderAttentionItem) -> bool:
        """Legacy boolean wrapper around `_probe_and_send_windows_toast`."""
        ok, _detail = self._probe_and_send_windows_toast(item)
        return ok

    def notify(self, item: FounderAttentionItem) -> Dict[str, Any]:
        """Deliver notification locally and persist an inbox record."""
        delivered_desktop = False
        desktop_status = "desktop_toast_disabled_by_config"
        if self.desktop_notifier is not None:
            try:
                delivered_desktop = bool(self.desktop_notifier(item))
                desktop_status = "DELIVERY_OK:CUSTOM_NOTIFIER" if delivered_desktop else "DELIVERY_DECLINED:CUSTOM_NOTIFIER"
            except Exception as ex:
                logger.warning(f"Custom local notifier failed; using inbox fallback: {ex}")
                delivered_desktop = False
                desktop_status = f"exception:{ex}"
        elif self.enable_windows_toast:
            delivered_desktop, desktop_status = self._probe_and_send_windows_toast(item)

        channel = "desktop_toast" if delivered_desktop else "inbox_fallback"
        now_iso = datetime.now(timezone.utc).isoformat()

        # Evaluate if intervention-only audio alert should play BEFORE emitting sound (never force)
        audio_triggered = False
        audio_gate_reason = "audio_beeps_disabled_in_adapter"
        decision_key_to_record = None
        parent_mission_to_record = None
        # Intermediate attention-adapter audio is suppressed by default across processes via
        # workspace-bound policy (`notification_prefs.json` allow_intermediate_audio=True required);
        # only FinalOnlyNotifier owns the single terminal campaign three-beep signal.
        allow_intermediate = False
        prefs_file = self.workspace_root / "data" / "attention" / "notification_prefs.json"
        if prefs_file.exists():
            try:
                allow_intermediate = bool(json.loads(prefs_file.read_text(encoding="utf-8")).get("allow_intermediate_audio", False))
            except Exception:
                allow_intermediate = False

        if self.enable_audio_beeps and allow_intermediate and os.environ.get("MILO_SUPPRESS_INTERMEDIATE_AUDIO", "").strip() != "1":
            try:
                from .audio_notifier import get_audio_tracker
                from .master_audio_gate import MasterAudioGate
                tracker = get_audio_tracker(self.workspace_root)
                should_play, reason, decision_key = tracker.should_play_alert(
                    item, workspace_root=self.workspace_root
                )
                decision_key_to_record = decision_key
                parent_mission_to_record = tracker.extract_parent_mission_id(item.milestone_id, item.subtask_id)
                if should_play and decision_key:
                    if MasterAudioGate.is_audio_allowed(self.workspace_root):
                        audio_triggered = True
                        audio_gate_reason = "eligible_actionable_sound"
                    else:
                        audio_gate_reason = "master_audio_gate_blocked_durable_fallback"
                else:
                    audio_gate_reason = reason
                    logger.debug(f"Audio notification suppressed for item '{item.item_id}': {reason}")
            except Exception as a_chk_ex:
                audio_gate_reason = f"audio_check_error:{a_chk_ex}"
                logger.debug(f"Audio notification check failed: {a_chk_ex}")

        delivery_mode = "audio_and_inbox" if audio_triggered else "durable_inbox_fallback"
        record = {
            "notification_id": f"NOTIF-{hashlib.sha256(f'{item.item_id}:{now_iso}'.encode('utf-8')).hexdigest()[:12]}",
            "item_id": item.item_id,
            "dedup_key": item.dedup_key,
            "category": item.category.value,
            "severity": item.severity.value,
            "milestone_id": item.milestone_id,
            "subtask_id": item.subtask_id,
            "reason": sanitize_text(item.reason),
            "required_action": sanitize_text(item.required_action),
            "evidence_path": item.evidence_path,
            "channel": channel,
            "delivery_mode": delivery_mode,
            "delivered_desktop": delivered_desktop,
            "audio_alert_triggered": audio_triggered,
            "audio_status_detail": audio_gate_reason,
            "desktop_delivery_status": sanitize_text(desktop_status),
            "created_at": now_iso,
        }

        # WRITE-BEFORE-BEEP: Durably persist and fsync the inbox record to disk BEFORE playing audio sound
        with cross_process_file_lock(self.lock_path):
            with open(self.inbox_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

        # Durable write completed: attempt intervention audio without forcing, or record durable fallback dedup
        if audio_triggered and decision_key_to_record:
            try:
                from .audio_notifier import get_audio_tracker, play_three_beeps_async
                tracker = get_audio_tracker(self.workspace_root)
                scheduled = play_three_beeps_async(
                    category=item.category.value if hasattr(item.category, "value") else str(item.category),
                    workspace_root=self.workspace_root,
                    force=False,
                )
                if scheduled:
                    tracker.record_alert_played(
                        decision_key=decision_key_to_record,
                        item_id=item.item_id,
                        category=item.category.value if hasattr(item.category, "value") else str(item.category),
                        parent_mission_id=parent_mission_to_record,
                    )
            except Exception as a_play_ex:
                logger.debug(f"Audio notification playback failed cleanly (durable inbox retained): {a_play_ex}")

        return record

    def list_notifications(self) -> List[Dict[str, Any]]:
        if not self.inbox_path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        with cross_process_file_lock(self.lock_path):
            for line in self.inbox_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return entries


class FounderAttentionQueue:
    """
    Persistent deduplicated queue for founder-level notifications and decisions.
    """

    def __init__(
        self,
        workspace_root: str,
        queue_path: Optional[str] = None,
        notifier: Optional[LocalNotificationAdapter] = None,
        enable_windows_toast: bool = False,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        default_dir = self.workspace_root / "data" / "attention"
        self.queue_path = Path(queue_path or (default_dir / "attention_queue.json")).resolve()
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.queue_path.with_suffix(".lock")
        self.notifier = notifier or LocalNotificationAdapter(
            inbox_path=str(self.queue_path.parent / "notification_inbox.jsonl"),
            enable_windows_toast=enable_windows_toast,
            workspace_root=self.workspace_root,
        )

    def _load_unlocked(self) -> List[FounderAttentionItem]:
        if not self.queue_path.exists():
            return []
        try:
            raw = json.loads(self.queue_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw_items = raw.get("items", [])
            elif isinstance(raw, list):
                raw_items = raw
            else:
                raw_items = []
            return [FounderAttentionItem.from_dict(x) for x in raw_items]
        except Exception as ex:
            logger.error(f"Failed loading attention queue '{self.queue_path}': {ex}")
            return []

    def _save_unlocked(self, items: List[FounderAttentionItem]) -> None:
        payload = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "items": [i.to_dict() for i in items],
        }
        fd, tmp = tempfile.mkstemp(dir=self.queue_path.parent, prefix=".attn_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.queue_path)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    @staticmethod
    def build_dedup_key(
        category: AttentionCategory,
        milestone_id: str,
        subtask_id: Optional[str] = None,
        reason_tag: Optional[str] = None,
    ) -> str:
        parts = [category.value, milestone_id, subtask_id or "", reason_tag or ""]
        return ":".join(parts)

    def raise_item(
        self,
        category: AttentionCategory,
        milestone_id: str,
        reason: str,
        required_action: str,
        subtask_id: Optional[str] = None,
        evidence_path: str = "",
        severity: Optional[AttentionSeverity] = None,
        dedup_key: Optional[str] = None,
        notify: bool = True,
    ) -> Tuple[FounderAttentionItem, bool]:
        """
        Create or deduplicate a founder attention item.
        If an unresolved item (OPEN or ACKNOWLEDGED) already exists with the same dedup_key,
        increment `occurrences`, update timestamp, and suppress duplicate notifications.
        Returns (item, created_new_bool).
        """
        cat = category if isinstance(category, AttentionCategory) else AttentionCategory(category)
        sev = severity or DEFAULT_SEVERITY_BY_CATEGORY[cat]
        key = dedup_key or self.build_dedup_key(cat, milestone_id, subtask_id)
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_reason = sanitize_text(reason)
        clean_action = sanitize_text(required_action)

        created = False
        with cross_process_file_lock(self.lock_path):
            items = self._load_unlocked()
            existing = next(
                (
                    it
                    for it in items
                    if it.dedup_key == key and it.resolution_state != ResolutionState.RESOLVED
                ),
                None,
            )
            if existing is not None:
                existing.occurrences += 1
                existing.updated_at = now_iso
                existing.reason = clean_reason
                if evidence_path:
                    existing.evidence_path = evidence_path
                self._save_unlocked(items)
                return existing, False

            digest = hashlib.sha256(f"{key}:{now_iso}".encode("utf-8")).hexdigest()[:12]
            item = FounderAttentionItem(
                item_id=f"ATTN-{digest}",
                dedup_key=key,
                category=cat,
                milestone_id=milestone_id,
                subtask_id=subtask_id,
                severity=sev,
                reason=clean_reason,
                required_action=clean_action,
                evidence_path=evidence_path,
                created_at=now_iso,
                updated_at=now_iso,
                occurrences=1,
                resolution_state=ResolutionState.OPEN,
            )
            items.append(item)
            self._save_unlocked(items)
            created = True

        if created and notify and self.notifier is not None:
            self.notifier.notify(item)
        return item, created

    def list_items(
        self,
        resolution_state: Optional[ResolutionState] = None,
        category: Optional[AttentionCategory] = None,
        milestone_id: Optional[str] = None,
    ) -> List[FounderAttentionItem]:
        with cross_process_file_lock(self.lock_path):
            items = self._load_unlocked()
        out: List[FounderAttentionItem] = []
        for it in items:
            if resolution_state is not None and it.resolution_state != resolution_state:
                continue
            if category is not None and it.category != category:
                continue
            if milestone_id is not None and it.milestone_id != milestone_id:
                continue
            out.append(it)
        return out

    def resolve_item(
        self,
        item_id: Optional[str] = None,
        dedup_key: Optional[str] = None,
        milestone_id: Optional[str] = None,
        subtask_id: Optional[str] = None,
        state: ResolutionState = ResolutionState.RESOLVED,
        note: Optional[str] = None,
    ) -> int:
        """Resolve or acknowledge matching unresolved attention items. Returns count updated."""
        now_iso = datetime.now(timezone.utc).isoformat()
        updated = 0
        with cross_process_file_lock(self.lock_path):
            items = self._load_unlocked()
            for it in items:
                if it.resolution_state == ResolutionState.RESOLVED:
                    continue
                matched = False
                if item_id and it.item_id == item_id:
                    matched = True
                elif dedup_key and it.dedup_key == dedup_key:
                    matched = True
                elif milestone_id and it.milestone_id == milestone_id and (
                    subtask_id is None or it.subtask_id == subtask_id
                ):
                    matched = True
                if matched:
                    it.resolution_state = state
                    it.updated_at = now_iso
                    if state == ResolutionState.RESOLVED:
                        it.resolved_at = now_iso
                    if note is not None:
                        it.resolution_note = sanitize_text(note)
                    updated += 1
            if updated:
                self._save_unlocked(items)
                if state == ResolutionState.RESOLVED:
                    try:
                        from .audio_notifier import extract_parent_mission_id, get_audio_tracker
                        tracker = get_audio_tracker(self.workspace_root)
                        resolved_parents = {
                            extract_parent_mission_id(it.milestone_id, it.subtask_id)
                            for it in items
                            if it.resolution_state == ResolutionState.RESOLVED
                            and (
                                (item_id and it.item_id == item_id)
                                or (dedup_key and it.dedup_key == dedup_key)
                                or (milestone_id and it.milestone_id == milestone_id and (subtask_id is None or it.subtask_id == subtask_id))
                            )
                        }
                        for pm in resolved_parents:
                            tracker.clear_decision(pm)
                    except Exception as trk_err:
                        logger.debug(f"Failed clearing decision tracker on resolve: {trk_err}")
        return updated

    def format_status_report(self, include_resolved: bool = False) -> str:
        """Build a concise human-readable local founder status report."""
        items = self.list_items()
        if not include_resolved:
            items = [i for i in items if i.resolution_state != ResolutionState.RESOLVED]
        if not items:
            return "MILO Attention Queue: 0 unresolved items."
        lines = [f"MILO Attention Queue: {len(items)} unresolved item(s):"]
        for it in items:
            sub = f":{it.subtask_id}" if it.subtask_id else ""
            lines.append(
                f"- [{it.severity.value}] {it.category.value} ({it.milestone_id}{sub}) "
                f"x{it.occurrences} | {it.reason} | Action: {it.required_action} | Evidence: {it.evidence_path}"
            )
        return "\n".join(lines)

