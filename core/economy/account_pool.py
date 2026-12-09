"""
MILO Stage 5 — Multi-Account / Multi-Email Quota Pool & Auto-Rotation.

Manages authorized provider accounts/profiles (e.g. multiple Gemini CLI /
Antigravity / Groq / Codex email profiles) in `data/quota/account_pool.json`.
- Automatically selects the highest-priority healthy account for a provider.
- Automatically clears expired cooldowns when quota refills.
- On 429 / RESOURCE_EXHAUSTED, marks the current email/account in cooldown
  and rotates immediately to the next healthy account (or signals fallback).
- Never fabricates credentials or bypasses OAuth/CAPTCHA: new accounts are
  registered by the founder once, then rotated automatically by MILO.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root
from ..self_dev.audio_notifier import play_three_beeps_async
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


class AccountPoolRotator:
    """Tracks authorized email/account profiles per provider and rotates on quota exhaustion."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing AccountPoolRotator inside READ-ONLY production '{self.ws}'.")
        self.pool_dir = assert_dev_path_contained(self.ws / "data" / "quota", self.ws)
        self.pool_path = assert_dev_path_contained(self.pool_dir / "account_pool.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.pool_dir / ".account_pool.lock", self.ws)
        self.pool_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.pool_path.exists():
            return {"accounts": []}
        try:
            data = json.loads(self.pool_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("accounts"), list):
                return data
        except Exception:
            pass
        return {"accounts": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.pool_path, payload)

    def register_account(
        self,
        *,
        provider: str,
        email_or_label: str,
        agy_account: Optional[str] = None,
        priority: int = 10,
    ) -> Dict[str, Any]:
        prov = re.sub(r"[^a-z0-9_-]+", "_", str(provider or "").strip().lower()).strip("_")
        label = str(email_or_label or "").strip()
        if not prov or not label:
            raise ValueError("Both provider and email_or_label are required.")

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for acc in data["accounts"]:
                if acc.get("provider") == prov and acc.get("email_or_label", "").lower() == label.lower():
                    acc["priority"] = int(priority)
                    if agy_account:
                        acc["agy_account"] = agy_account
                    acc["status"] = "ACTIVE"
                    acc["cooldown_until"] = 0.0
                    acc["updated_at"] = _utc_now_iso()
                    self._save(data)
                    return dict(acc)

            record = {
                "account_id": f"acc_{uuid.uuid4().hex[:8]}",
                "provider": prov,
                "email_or_label": label,
                "agy_account": agy_account or label,
                "priority": int(priority),
                "status": "ACTIVE",
                "cooldown_until": 0.0,
                "last_error": None,
                "rotations_count": 0,
                "created_at": _utc_now_iso(),
                "updated_at": _utc_now_iso(),
            }
            data["accounts"].append(record)
            self._save(data)
            return dict(record)

    def _refresh_expired(self, accounts: List[Dict[str, Any]], now_ts: float) -> bool:
        changed = False
        for acc in accounts:
            cd = float(acc.get("cooldown_until") or 0.0)
            if acc.get("status") == "COOLDOWN" and cd > 0 and now_ts >= cd:
                acc["status"] = "ACTIVE"
                acc["cooldown_until"] = 0.0
                acc["last_error"] = None
                acc["updated_at"] = _utc_now_iso()
                changed = True
        return changed

    def select_best_account(self, provider: str, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        prov = str(provider or "").strip().lower()
        ts = float(now_ts if now_ts is not None else time.time())
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            if self._refresh_expired(data["accounts"], ts):
                self._save(data)

            matching = [a for a in data["accounts"] if a.get("provider") == prov]
            if not matching:
                return {"status": "NO_ACCOUNTS_REGISTERED", "provider": prov, "account": None}

            healthy = [a for a in matching if a.get("status") == "ACTIVE"]
            if healthy:
                healthy.sort(key=lambda x: (int(x.get("priority", 10)), float(x.get("rotations_count", 0))))
                return {"status": "ACCOUNT_SELECTED", "provider": prov, "account": dict(healthy[0])}

            soonest = min(float(a.get("cooldown_until") or ts) for a in matching)
            return {
                "status": "ALL_ACCOUNTS_IN_COOLDOWN",
                "provider": prov,
                "account": None,
                "next_refill_in_sec": max(0, int(soonest - ts)),
            }

    def mark_exhausted_and_rotate(
        self,
        *,
        provider: str,
        email_or_label: str,
        cooldown_seconds: float = 900.0,
        reason: str = "429 RESOURCE_EXHAUSTED",
        now_ts: Optional[float] = None,
        beep_if_all_exhausted: bool = True,
    ) -> Dict[str, Any]:
        prov = str(provider or "").strip().lower()
        target_label = str(email_or_label or "").strip().lower()
        ts = float(now_ts if now_ts is not None else time.time())

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            self._refresh_expired(data["accounts"], ts)
            matched = False
            for acc in data["accounts"]:
                if acc.get("provider") == prov and acc.get("email_or_label", "").lower() == target_label:
                    acc["status"] = "COOLDOWN"
                    acc["cooldown_until"] = ts + max(1.0, float(cooldown_seconds))
                    acc["last_error"] = reason
                    acc["rotations_count"] = int(acc.get("rotations_count", 0)) + 1
                    acc["updated_at"] = _utc_now_iso()
                    matched = True
                    break
            if matched:
                self._save(data)

        nxt = self.select_best_account(prov, now_ts=ts)
        if nxt["status"] == "ACCOUNT_SELECTED":
            return {
                "status": "ROTATED_TO_NEXT_ACCOUNT",
                "provider": prov,
                "previous_account": email_or_label,
                "next_account": nxt["account"],
            }

        beep_sent = False
        if beep_if_all_exhausted:
            try:
                beep_sent = bool(
                    play_three_beeps_async(
                        category="QUOTA_EXHAUSTED",
                        workspace_root=self.ws,
                        force=False,
                    )
                )
            except Exception:
                beep_sent = False
        return {
            "status": "ALL_ACCOUNTS_IN_COOLDOWN",
            "provider": prov,
            "previous_account": email_or_label,
            "next_refill_in_sec": nxt.get("next_refill_in_sec", 0),
            "beep_triggered": beep_sent,
        }

    def get_status(self, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        ts = float(now_ts if now_ts is not None else time.time())
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            if self._refresh_expired(data["accounts"], ts):
                self._save(data)
            accounts = list(data["accounts"])
        return {
            "total_accounts": len(accounts),
            "active_accounts": sum(1 for a in accounts if a.get("status") == "ACTIVE"),
            "cooldown_accounts": sum(1 for a in accounts if a.get("status") == "COOLDOWN"),
            "accounts": accounts,
        }
