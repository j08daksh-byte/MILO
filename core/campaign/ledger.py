"""
MILO Core — Campaign Progress Ledger Manager.
Maintains one durable ledger shared across all 5 queued missions of Campaign MILO-UNIFIED-V1-20261125.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("milo.campaign.ledger")

CAMPAIGN_ID = "MILO-UNIFIED-V1-20261125"


class MissionStatus(str, Enum):
    QUEUED = "QUEUED"
    IN_PROGRESS = "IN_PROGRESS"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


@dataclass
class QueuedMission:
    queue_index: int
    queue_label: str
    title: str
    status: MissionStatus = MissionStatus.QUEUED
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    outcome: Dict[str, Any] = field(default_factory=dict)
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value if isinstance(self.status, MissionStatus) else str(self.status)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> QueuedMission:
        st = data.get("status", MissionStatus.QUEUED.value)
        return cls(
            queue_index=data["queue_index"],
            queue_label=data["queue_label"],
            title=data["title"],
            status=MissionStatus(st) if st in MissionStatus._value2member_map_ else MissionStatus.QUEUED,
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            outcome=data.get("outcome", {}),
            evidence=data.get("evidence", {}),
        )


class CampaignLedgerManager:
    """Manages the shared durable ledger for the 5-mission autonomous campaign."""

    DEFAULT_MISSIONS = [
        (1, "QUEUE 1/5", "Unified Capability Integration & End-to-End Slice"),
        (2, "QUEUE 2/5", "Control Room Interactive Surface & Assistant UI Integration"),
        (3, "QUEUE 3/5", "Autonomous Multi-Domain Site Builder Pipeline & QA Matrix"),
        (4, "QUEUE 4/5", "Resilience Adapter, Fault Injection & Auto-Recovery Gate"),
        (5, "QUEUE 5/5", "Campaign Verification, Consolidated Ledger & Reversible Delivery"),
    ]

    def __init__(
        self,
        workspace_root: Path,
        campaign_id: str = CAMPAIGN_ID,
        custom_missions: Optional[List[Tuple[int, str, str]]] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.campaign_id = campaign_id
        self.custom_missions = custom_missions
        self.ledger_dir = self.workspace_root / "data" / "campaigns" / self.campaign_id
        self.ledger_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.ledger_dir / "campaign_ledger.json"
        self._data: Dict[str, Any] = {}
        self.load()

    def _atomic_save(self, data: Dict[str, Any]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.ledger_dir, prefix=".ledger_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.ledger_file)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

    def load(self) -> Dict[str, Any]:
        if not self.ledger_file.exists():
            now_iso = datetime.now(timezone.utc).isoformat()
            missions_source = self.custom_missions or self.DEFAULT_MISSIONS
            missions = [
                QueuedMission(queue_index=idx, queue_label=lbl, title=t).to_dict()
                for idx, lbl, t in missions_source
            ]
            self._data = {
                "campaign_id": self.campaign_id,
                "created_at": now_iso,
                "updated_at": now_iso,
                "total_missions": len(missions),
                "current_queue_index": 1,
                "overall_status": "ACTIVE",
                "active_soak": {
                    "run_id": "SOAK-24H-ACCEPTANCE-20261125-103840",
                    "supervisor_pid": 31376,
                    "status": "HEALTHY",
                    "sound": "DISABLED (OFF)",
                },
                "governance": {
                    "production_read_only": True,
                    "zero_paid_apis": True,
                    "total_model_spend_usd": 0.00,
                    "anti_promotion_enforced": True,
                },
                "missions": missions,
            }
            self._atomic_save(self._data)
            return self._data

        try:
            self._data = json.loads(self.ledger_file.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"Error loading campaign ledger: {e}")
        return self._data

    def start_mission(self, queue_index: int) -> QueuedMission:
        missions = self._data.get("missions", [])
        for m in missions:
            if m.get("queue_index") == queue_index:
                m["status"] = MissionStatus.IN_PROGRESS.value
                m["started_at"] = datetime.now(timezone.utc).isoformat()
                self._data["current_queue_index"] = queue_index
                self._data["updated_at"] = datetime.now(timezone.utc).isoformat()
                self._atomic_save(self._data)
                return QueuedMission.from_dict(m)
        raise ValueError(f"Mission with queue_index {queue_index} not found in ledger.")

    def complete_mission(
        self,
        queue_index: int,
        outcome: Dict[str, Any],
        evidence: Optional[Dict[str, Any]] = None,
        status: MissionStatus = MissionStatus.VERIFIED,
    ) -> QueuedMission:
        missions = self._data.get("missions", [])
        completed_mission: Optional[QueuedMission] = None
        for m in missions:
            if m.get("queue_index") == queue_index:
                m["status"] = status.value
                m["completed_at"] = datetime.now(timezone.utc).isoformat()
                m["outcome"] = outcome
                m["evidence"] = evidence or {}
                completed_mission = QueuedMission.from_dict(m)
                break

        if not completed_mission:
            raise ValueError(f"Mission with queue_index {queue_index} not found in ledger.")

        # Advance current queue index if there's a next mission
        if queue_index < self._data.get("total_missions", 5):
            self._data["current_queue_index"] = queue_index + 1
        else:
            self._data["overall_status"] = "COMPLETED"

        self._data["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._atomic_save(self._data)
        logger.info(f"Campaign mission {queue_index} completed with status {status.value}")
        return completed_mission

    def get_mission(self, queue_index: int) -> Optional[QueuedMission]:
        for m in self._data.get("missions", []):
            if m.get("queue_index") == queue_index:
                return QueuedMission.from_dict(m)
        return None

    def get_active_mission(self) -> Optional[QueuedMission]:
        idx = self._data.get("current_queue_index", 1)
        return self.get_mission(idx)
