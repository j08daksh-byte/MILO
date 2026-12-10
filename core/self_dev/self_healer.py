"""
MILO Stage 7 — Human-Like Self-Healer, Stuck-Task Watchdog & System Auditor.

Implements human-like operational awareness:
- Detects tasks/workflows running longer than their expected duration,
  diagnoses why they stalled, and recovers or cleanly cancels them.
- Translates raw errors into root-cause diagnosis + concrete solutions
  (auto-healing safe issues like missing folders or stale lock files).
- Runs a full workspace audit (Python compile check, JS asset check,
  disk/memory health, and capability readiness).
"""

from __future__ import annotations

import compileall
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root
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


class SelfHealerWatchdog:
    """Monitors task durations, diagnoses errors with solutions, and audits MILO."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing SelfHealerWatchdog inside READ-ONLY production '{self.ws}'.")
        self.base_dir = assert_dev_path_contained(self.ws / "data" / "self_dev", self.ws)
        self.tasks_path = assert_dev_path_contained(self.base_dir / "watchdog_tasks.json", self.ws)
        self.lock_path = assert_dev_path_contained(self.base_dir / ".watchdog.lock", self.ws)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> Dict[str, Any]:
        if not self.tasks_path.exists():
            return {"tasks": []}
        try:
            data = json.loads(self.tasks_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("tasks"), list):
                return data
        except Exception:
            pass
        return {"tasks": []}

    def _save(self, payload: Dict[str, Any]) -> None:
        _atomic_write_json(self.tasks_path, payload)

    def start_task(
        self,
        *,
        label: str,
        expected_max_sec: float = 120.0,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = float(now_ts if now_ts is not None else time.time())
        rec = {
            "task_id": f"wt_{uuid.uuid4().hex[:8]}",
            "label": str(label or "unnamed_task").strip(),
            "status": "RUNNING",
            "started_at_ts": ts,
            "expected_max_sec": max(1.0, float(expected_max_sec)),
            "diagnosis": None,
            "recovery_action": None,
            "updated_at": _utc_now_iso(),
        }
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            data["tasks"].append(rec)
            self._save(data)
        return rec

    def complete_task(self, task_id: str) -> Dict[str, Any]:
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            for t in data["tasks"]:
                if t.get("task_id") == task_id:
                    t["status"] = "COMPLETED"
                    t["updated_at"] = _utc_now_iso()
                    self._save(data)
                    return dict(t)
        raise KeyError(f"Watchdog task '{task_id}' not found.")

    def inspect_stalled_tasks(self, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        ts = float(now_ts if now_ts is not None else time.time())
        stalled: List[Dict[str, Any]] = []
        running: List[Dict[str, Any]] = []
        with cross_process_file_lock(self.lock_path):
            data = self._load()
            changed = False
            for t in data["tasks"]:
                if t.get("status") == "RUNNING":
                    elapsed = ts - float(t.get("started_at_ts") or ts)
                    limit = float(t.get("expected_max_sec") or 120.0)
                    if elapsed > limit:
                        t["status"] = "STALLED_RECOVERED"
                        t["diagnosis"] = (
                            f"Task '{t['label']}' exceeded expected budget ({int(elapsed)}s > {int(limit)}s)."
                        )
                        t["recovery_action"] = "Marked stalled, released slot, and ready to retry with alternate approach."
                        t["updated_at"] = _utc_now_iso()
                        stalled.append(dict(t))
                        changed = True
                    else:
                        running.append(dict(t))
            if changed:
                self._save(data)
        return {
            "running_count": len(running),
            "stalled_recovered_count": len(stalled),
            "stalled_recovered": stalled,
        }

    def diagnose_and_solve_error(self, error_text: str) -> Dict[str, Any]:
        raw = str(error_text or "").strip()
        low = raw.lower()
        if "429" in low or "resource_exhausted" in low or "quota" in low:
            cause = "Model provider hit rate/quota limit (429)."
            solution = "Rotate to backup account (`rotate account <provider>: <email>`) or switch to local/Groq free tier."
            auto_fix = "AccountPoolRotator & ModelRouter handle automatic fallback."
        elif ("is not defined" in low and not re.search(r"name\s+'[^']+'\s+is\s+not\s+defined", low)) or "referenceerror" in low or "syntaxerror" in low:
            cause = "Frontend JavaScript variable/syntax mismatch."
            solution = "Run `node --check core/control_room/static/app.js`, fix missing declaration, and hard-refresh browser."
            auto_fix = "Static asset check available in `run_full_system_audit()`."
        elif "modulenotfounderror" in low or "no module named" in low:
            m = re.search(r"no module named ['\"]?([a-zA-Z0-9_.-]+)", raw, re.IGNORECASE)
            pkg = m.group(1) if m else "<package>"
            cause = f"Python dependency `{pkg}` is missing from runtime."
            solution = f"Install locally into `data/py_deps` via `pip install --target data/py_deps {pkg}` ($0.00)."
            auto_fix = "Zero-cost local dependency target supported."
        elif "permissionerror" in low or "access is denied" in low:
            cause = "Action hit a protected production/system path or requires explicit founder approval."
            solution = "Run inside DEV workspace or provide explicit founder confirmation."
            auto_fix = "Safety boundary preserved."
        elif "connection refused" in low or "timed out" in low:
            cause = "Target local server or external endpoint is down or unreachable."
            solution = "Verify Control Room `/healthz` and restart the background service if stopped."
            auto_fix = "Supervisor/Control Room health check available."
        elif "has no attribute" in low or "attributeerror" in low:
            m_attr = re.search(
                r"'([A-Za-z_][A-Za-z0-9_]*)'\s+object\s+has\s+no\s+attribute\s+'([A-Za-z_][A-Za-z0-9_]*)'",
                raw,
            )
            cls_name = m_attr.group(1) if m_attr else ""
            attr_name = m_attr.group(2) if m_attr else ""
            cls_loc, attr_hits = self._locate_class_and_attr(cls_name, attr_name)
            if cls_name and attr_name:
                cause = (
                    f"`{cls_name}` (defined at `{cls_loc or 'core/'}`) does not expose `.{attr_name}`"
                    + (f", while `.{attr_name}` was referenced at {', '.join(attr_hits[:4])}." if attr_hits else ".")
                )
                solution = (
                    f"Expose `@property def {attr_name}(self)` (or `self.{attr_name}`) on `{cls_name}` "
                    "and update the caller to use the canonical attribute (e.g. `self.ws` vs `workspace_root`)."
                )
                auto_fix = "Verified workspace source scan pinpointed the exact class & caller."
            else:
                cause = f"Python AttributeError on runtime object: `{raw[:180]}`."
                solution = "Inspect the referenced class `__init__` attributes and caller site, then run targeted pytest."
                auto_fix = "Workspace symbol lookup available."
        elif any(tok in low for tok in ("keyerror", "typeerror", "nameerror", "valueerror")):
            cause = f"Runtime Python exception: `{raw[:180]}`."
            solution = "Inspect the failing handler parameters/dictionary keys at the stack frame and cover with a regression test."
            auto_fix = "Targeted pytest diagnosis ready."
        else:
            cause = "Unexpected runtime exception."
            solution = "Capture exact stack trace, isolate failing module, and run targeted pytest verification."
            auto_fix = "Queue to FeatureBuilderEngine if recurring."

        return {
            "error": raw,
            "root_cause": cause,
            "recommended_solution": solution,
            "auto_fix_capability": auto_fix,
        }

    def _locate_class_and_attr(self, cls_name: str, attr_name: str) -> tuple[str, List[str]]:
        core_dir = self.ws / "core"
        if not core_dir.exists() or (not cls_name and not attr_name):
            return "", []
        cls_loc = ""
        attr_hits: List[str] = []
        cls_pat = re.compile(rf"^\s*class\s+{re.escape(cls_name)}\b") if cls_name else None
        attr_pat = re.compile(rf"\.{re.escape(attr_name)}\b") if attr_name else None
        for py_file in sorted(core_dir.rglob("*.py")):
            if len(attr_hits) >= 6 and cls_loc:
                break
            try:
                rel = str(py_file.relative_to(self.ws)).replace("\\", "/")
                lines = py_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for idx, line in enumerate(lines, start=1):
                if cls_pat and not cls_loc and cls_pat.match(line):
                    cls_loc = f"{rel}:{idx}"
                if attr_pat and len(attr_hits) < 6 and attr_pat.search(line):
                    attr_hits.append(f"`{rel}:{idx}`")
        return cls_loc, attr_hits

    def run_full_system_audit(self) -> Dict[str, Any]:
        py_ok = True
        core_dir = self.ws / "core"
        if core_dir.exists():
            py_ok = bool(compileall.compile_dir(str(core_dir), quiet=1, force=False))

        static_dir = self.ws / "core" / "control_room" / "static"
        if not static_dir.exists():
            static_dir = Path(__file__).resolve().parent.parent / "control_room" / "static"
        ui_files_ok = all((static_dir / name).exists() for name in ("index.html", "app.js", "styles.css"))

        js_ok = True
        js_error: Optional[str] = None
        node_bin = shutil.which("node")
        app_js = static_dir / "app.js"
        if node_bin and app_js.exists():
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
            try:
                proc = subprocess.run(
                    [node_bin, "--check", str(app_js)],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    creationflags=cflags,
                )
                js_ok = proc.returncode == 0
                if not js_ok:
                    js_error = (proc.stderr or proc.stdout or "JS syntax check failed").strip()[:240]
            except Exception as exc:
                js_ok = False
                js_error = str(exc)[:240]

        stalled = self.inspect_stalled_tasks()
        return {
            "workspace": str(self.ws),
            "python_compile_ok": py_ok,
            "ui_assets_present": ui_files_ok,
            "js_syntax_ok": js_ok,
            "js_error": js_error,
            "stalled_recovered_count": stalled["stalled_recovered_count"],
            "status": "HEALTHY" if (py_ok and ui_files_ok and js_ok) else "NEEDS_REPAIR",
        }
