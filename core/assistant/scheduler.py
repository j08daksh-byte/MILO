"""
Workstream A: Actual Unattended Scheduler for Reminder Delivery.
Periodically evaluates active reminders and delivers notifications on scheduled deadlines.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .reminder_manager import ReminderManager

logger = logging.getLogger("milo.assistant.scheduler")


class ScheduledReminderDeliveryWorker:
    """Unattended scheduled delivery daemon for time-sensitive reminders."""

    def __init__(
        self,
        reminder_mgr: ReminderManager,
        interval_seconds: float = 1.0,
    ):
        self.reminder_mgr = reminder_mgr
        self.interval = interval_seconds
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self.tick_count = 0
        self.total_dispatched = 0
        self.last_tick_at: Optional[str] = None

    def tick(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Single deterministic execution step of the scheduler."""
        self.tick_count += 1
        now_dt = now or datetime.now(timezone.utc)
        self.last_tick_at = now_dt.isoformat()
        dispatched = self.reminder_mgr.deliver_due_reminders(now=now_dt)
        self.total_dispatched += len(dispatched)
        if dispatched:
            logger.info(f"[SCHEDULER] Dispatched {len(dispatched)} due reminder(s) at {self.last_tick_at}")
        return dispatched

    def _loop(self) -> None:
        while self._running:
            try:
                self.tick()
            except Exception as e:
                logger.warning(f"Scheduler tick error: {e}")
            time.sleep(self.interval)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="MiloScheduledReminderWorker")
        self._thread.start()
        logger.info("Scheduled reminder delivery worker started.")

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        logger.info("Scheduled reminder delivery worker stopped.")
