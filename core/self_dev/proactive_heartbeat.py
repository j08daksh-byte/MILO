"""
MILO Mastermind Upgrade #3 — Always-On Proactive Heartbeat & Event Bus.

Persists scheduled automation rules (interval checks, lead scans, inbox sweeps,
stalled-task recovery) in `data/heartbeat/rules.json`, evaluates due triggers,
and emits a 3-beep attention notification only when actionable output lands.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root
from .audio_notifier import play_three_beeps_async
from .gate import cross_process_file_lock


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


class ProactiveHeartbeatEngine:
    """Manages periodic & event-driven autonomous background triggers."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing ProactiveHeartbeatEngine inside READ-ONLY production '{self.ws}'.")
        self.base_dir = assert_dev_path_contained(self.ws / "data" / "heartbeat", self.ws)
        self.rules_path = assert_dev_path_contained(self.base_dir / "rules.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.base_dir / ".heartbeat.lock", self.ws)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.rules_path.exists():
            return {"rules": []}
        try:
            data = json.loads(self.rules_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("rules"), list):
                return data
        except Exception:
            pass
        return {"rules": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.rules_path, payload)

    def register_rule(
        self,
        *,
        name: str,
        action_kind: str,
        interval_sec: float = 1800.0,
        beep_on_finding: bool = True,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        rule = {
            "rule_id": f"hb_{uuid.uuid4().hex[:8]}",
            "name": str(name).strip(),
            "action_kind": str(action_kind).strip(),
            "interval_sec": max(10.0, float(interval_sec)),
            "beep_on_finding": bool(beep_on_finding),
            "enabled": bool(enabled),
            "last_run_ts": 0.0,
            "run_count": 0,
            "last_result": None,
            "created_at": _utc_now_iso(),
        }
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            data["rules"].append(rule)
            self._save(data)
        return rule

    def _default_executor(self, action_kind: str) -> Dict[str, Any]:
        if action_kind == "watchdog_sweep":
            from .self_healer import SelfHealerWatchdog
            res = SelfHealerWatchdog(self.ws).inspect_stalled_tasks()
            return {"needs_attention": res["stalled_recovered_count"] > 0, "summary": res}
        if action_kind == "system_audit":
            from .self_healer import SelfHealerWatchdog
            res = SelfHealerWatchdog(self.ws).run_full_system_audit()
            return {"needs_attention": res["status"] != "HEALTHY", "summary": res}
        return {"needs_attention": False, "summary": {"action_kind": action_kind, "status": "TICK_OK"}}

    def evaluate_due_rules(
        self,
        *,
        now_ts: Optional[float] = None,
        executor: Optional[Callable[[str], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        ts = float(now_ts if now_ts is not None else time.time())
        exec_fn = executor or self._default_executor
        executed: List[Dict[str, Any]] = []
        attention_raised = False

        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for r in data["rules"]:
                if not r.get("enabled", True):
                    continue
                due_at = float(r.get("last_run_ts") or 0.0) + float(r.get("interval_sec") or 60.0)
                if ts >= due_at or float(r.get("last_run_ts") or 0.0) == 0.0:
                    res = exec_fn(str(r.get("action_kind")))
                    r["last_run_ts"] = ts
                    r["run_count"] = int(r.get("run_count", 0)) + 1
                    r["last_result"] = res
                    executed.append({"rule_id": r["rule_id"], "name": r["name"], "result": res})
                    if res.get("needs_attention") and r.get("beep_on_finding"):
                        attention_raised = True
            if executed:
                self._save(data)

        if attention_raised:
            try:
                play_three_beeps_async(category="APPROVAL_REQUIRED", workspace_root=self.ws, force=False)
            except Exception:
                pass

        return {"executed_count": len(executed), "executed": executed, "attention_raised": attention_raised}

    def list_rules(self) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            rules = list(self._load().get("rules", []))
        return {"total": len(rules), "enabled": sum(1 for r in rules if r.get("enabled", True)), "rules": rules}
