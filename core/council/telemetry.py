"""
MILO Core Council — Local Rolling Telemetry & Usage Ledger.

IMPORTANT NOTICE:
This ledger tracks local execution consumption and token metrics.
It DOES NOT and CANNOT measure remaining subscription quota on provider
platforms, as Antigravity CLI does not expose upstream account balances.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import default_storage_manifest
from ..self_dev.gate import cross_process_file_lock
from .models import CouncilTier, ModelUsageEntry, QuotaWarningError

logger = logging.getLogger("milo.council.telemetry")


class UsageLedger:
    """
    Append-only local rolling usage ledger.
    Tracks token burn, duration, error counts, and 5-hour sliding windows.
    """

    DEFAULT_LEDGER_PATH = default_storage_manifest()["usage_ledger"]

    # Soft rolling 5-hour token thresholds to prevent CLI lockout
    DEFAULT_5H_SOFT_LIMITS = {
        CouncilTier.TIER_1_DEFAULT.value: 500000,
        CouncilTier.TIER_2_ADVANCED.value: 200000,
        CouncilTier.TIER_3_CRITICAL.value: 50000,
        CouncilTier.INDEPENDENT_FALLBACK.value: 100000,
    }

    def __init__(
        self,
        ledger_path: Optional[str] = None,
        soft_limits: Optional[Dict[str, int]] = None,
    ):
        self.ledger_path = Path(ledger_path or self.DEFAULT_LEDGER_PATH).resolve()
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.ledger_path.with_suffix(".lock")
        self._lock = threading.RLock()
        self.soft_limits = soft_limits or dict(self.DEFAULT_5H_SOFT_LIMITS)
        self._recorded_invocation_ids: set[str] = self._load_recorded_invocation_ids()

    def _load_recorded_invocation_ids(self) -> set[str]:
        """Load existing invocation IDs from the ledger for durable idempotency."""
        ids: set[str] = set()
        if not self.ledger_path.exists():
            return ids
        try:
            with open(self.ledger_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        inv_id = rec.get("invocation_id")
                        if inv_id:
                            ids.add(str(inv_id))
                    except Exception:
                        continue
        except Exception as ex:
            logger.warning(f"Error scanning invocation IDs in '{self.ledger_path}': {ex}")
        return ids

    def record_usage(self, entry: ModelUsageEntry) -> bool:
        """
        Append an execution turn usage record to the ledger idempotently.
        Returns True if recorded, False if skipped due to duplicate invocation_id.
        """
        with self._lock, cross_process_file_lock(self.lock_path):
            if entry.invocation_id:
                inv_key = str(entry.invocation_id)
                if inv_key in self._recorded_invocation_ids:
                    logger.info(f"Skipping duplicate usage record for invocation_id='{inv_key}'.")
                    return False

            data = entry.to_dict()
            line = json.dumps(data, ensure_ascii=False)
            try:
                with open(self.ledger_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                if entry.invocation_id:
                    self._recorded_invocation_ids.add(str(entry.invocation_id))
                return True
            except Exception as ex:
                logger.error(f"Failed to write to usage ledger '{self.ledger_path}': {ex}")
                return False

    def list_entries(
        self,
        since_timestamp: Optional[str] = None,
        model_id: Optional[str] = None,
        tier: Optional[str] = None,
    ) -> List[ModelUsageEntry]:
        """Read and filter usage entries from the ledger."""
        if not self.ledger_path.exists():
            return []

        since_dt: Optional[datetime] = None
        if since_timestamp:
            try:
                since_dt = datetime.fromisoformat(since_timestamp)
            except Exception:
                pass

        entries: List[ModelUsageEntry] = []
        try:
            with open(self.ledger_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record_dict = json.loads(line)
                        if since_dt:
                            entry_dt = datetime.fromisoformat(record_dict["timestamp"])
                            if entry_dt < since_dt:
                                continue
                        if model_id and record_dict.get("model_id") != model_id:
                            continue
                        if tier and record_dict.get("tier") != tier:
                            continue
                        entries.append(ModelUsageEntry.from_dict(record_dict))
                    except Exception:
                        continue
        except Exception as ex:
            logger.warning(f"Error reading usage ledger '{self.ledger_path}': {ex}")

        return entries

    def get_rolling_window_metrics(
        self,
        window_hours: float = 5.0,
        current_time: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Calculate consumption metrics over a sliding window (default 5 hours).
        Does NOT represent remaining subscription balance.
        """
        now = current_time or datetime.now(timezone.utc)
        cutoff = (now - timedelta(hours=window_hours)).isoformat()

        recent_entries = self.list_entries(since_timestamp=cutoff)

        by_tier: Dict[str, Dict[str, Any]] = {}
        for tier_enum in CouncilTier:
            t_val = tier_enum.value
            by_tier[t_val] = {
                "total_tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "cache_read_tokens": 0,
                "call_count": 0,
                "error_count": 0,
                "soft_limit": self.soft_limits.get(t_val, 0),
                "threshold_reached": False,
            }

        total_tokens = 0
        measured_tokens = 0
        unknown_usage_calls = 0
        zero_model_calls = 0
        total_duration = 0.0

        for e in recent_entries:
            t = e.tier
            if t not in by_tier:
                by_tier[t] = {
                    "total_tokens": 0, "input_tokens": 0, "output_tokens": 0,
                    "thinking_tokens": 0, "cache_read_tokens": 0, "call_count": 0,
                    "error_count": 0, "soft_limit": 0, "threshold_reached": False,
                }
            by_tier[t]["total_tokens"] += e.total_tokens
            by_tier[t]["input_tokens"] += e.input_tokens
            by_tier[t]["output_tokens"] += e.output_tokens
            by_tier[t]["thinking_tokens"] += e.thinking_tokens
            by_tier[t]["cache_read_tokens"] += e.cache_read_tokens
            by_tier[t]["call_count"] += 1
            if not e.success:
                by_tier[t]["error_count"] += 1

            total_tokens += e.total_tokens
            if e.usage_source == "unknown":
                unknown_usage_calls += 1
            elif e.usage_source == "zero_model":
                zero_model_calls += 1
            else:
                measured_tokens += e.total_tokens
            total_duration += e.duration_seconds

        for t, metrics in by_tier.items():
            limit = metrics["soft_limit"]
            if limit > 0 and metrics["total_tokens"] >= limit:
                metrics["threshold_reached"] = True

        return {
            "window_hours": window_hours,
            "calculated_at": now.isoformat(),
            "total_tokens_window": total_tokens,
            "measured_tokens_window": measured_tokens,
            "unknown_usage_calls": unknown_usage_calls,
            "zero_model_calls": zero_model_calls,
            "total_calls_window": len(recent_entries),
            "total_duration_seconds": round(total_duration, 2),
            "by_tier": by_tier,
            "notice": "Metrics represent local client-side consumption, NOT upstream quota allowance.",
        }

    def check_headroom(self, tier: str) -> bool:
        """
        Check if a tier has headroom under its local 5-hour soft cap.
        Returns False if soft cap has been exceeded.
        """
        metrics = self.get_rolling_window_metrics()
        tier_data = metrics.get("by_tier", {}).get(tier)
        if not tier_data:
            return True
        return not tier_data.get("threshold_reached", False)

