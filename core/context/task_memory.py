"""
MILO Persistent Task Memory (Q9).

Reuses `MemoryIndex` (FTS5 + SHA-256 deduplication) and `TaskStore` / milestone
records to answer deterministic task-history queries, cleanly separating
verified observations from suggestions while enforcing secret redaction.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from ..antigravity import sanitize_text
from ..paths import assert_dev_path_contained
from ..security.local_credential_store import detect_secret_in_text
from ..task_store import TaskState, TaskStore
from .memory_index import MemoryIndex

TASK_HISTORY_NAMESPACE = "task_history"


class PersistentTaskMemory:
    """Indexes durable TaskStore & milestone outcomes in MemoryIndex for restart-safe retrieval."""

    def __init__(self, workspace_root: Union[str, Path], db_path: Optional[Union[str, Path]] = None):
        self.ws = Path(workspace_root).resolve()
        target_db = Path(db_path) if db_path else assert_dev_path_contained(
            self.ws / "data" / "memory_index" / "task_memory.db", self.ws
        )
        target_db.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = target_db
        self.index = MemoryIndex(db_path=str(self.db_path))

    def sync_task_records(self) -> Dict[str, int]:
        """Index existing TaskStore & milestone outcomes into MemoryIndex (zero secrets, zero training)."""
        indexed = 0
        skipped_secrets = 0

        tasks_dir = self.ws / "data" / "tasks"
        if tasks_dir.is_dir():
            store = TaskStore(storage_dir=str(tasks_dir))
            for rec in store.list_tasks(reverse=True):
                if rec.state not in (TaskState.COMPLETED, TaskState.FAILED):
                    continue
                outcome = "COMPLETED" if rec.state == TaskState.COMPLETED else f"FAILED: {rec.error or 'unknown'}"
                prompt_clean = sanitize_text(rec.prompt)[:240]
                if detect_secret_in_text(prompt_clean) or detect_secret_in_text(outcome):
                    skipped_secrets += 1
                    continue
                body = (
                    f"task_id={rec.task_id}\n"
                    f"source=task_store\n"
                    f"outcome={rec.state.value}\n"
                    f"prompt={prompt_clean}\n"
                    f"detail={sanitize_text(outcome)}"
                )
                self.index.upsert_record(
                    namespace=TASK_HISTORY_NAMESPACE,
                    source_path=f"task_store/{rec.task_id}.json",
                    content=body,
                    trust_level="retrieved_task_history",
                )
                indexed += 1

        ms_dir = self.ws / "data" / "milestones"
        if ms_dir.is_dir():
            for mf in sorted(ms_dir.glob("*.json")):
                try:
                    data = json.loads(mf.read_text(encoding="utf-8"))
                except Exception:
                    continue
                ms_id = str(data.get("milestone_id") or mf.stem)
                state = str(data.get("state") or data.get("status") or "UNKNOWN")
                title = sanitize_text(str(data.get("title") or ms_id))[:200]
                err = sanitize_text(str(data.get("error") or ""))[:200]
                if detect_secret_in_text(title) or detect_secret_in_text(err):
                    skipped_secrets += 1
                    continue
                body = (
                    f"task_id={ms_id}\n"
                    f"source=milestone\n"
                    f"outcome={state}\n"
                    f"title={title}\n"
                    f"detail={err or 'none'}"
                )
                self.index.upsert_record(
                    namespace=TASK_HISTORY_NAMESPACE,
                    source_path=f"milestones/{mf.name}",
                    content=body,
                    trust_level="retrieved_task_history",
                )
                indexed += 1

        obj_file = self.ws / "data" / "personal_assistant" / "objectives.json"
        if obj_file.is_file():
            try:
                objs = json.loads(obj_file.read_text(encoding="utf-8"))
            except Exception:
                objs = {}
            if isinstance(objs, dict):
                for oid, odata in sorted(objs.items()):
                    if not isinstance(odata, dict):
                        continue
                    status = str(odata.get("status") or "").lower()
                    if status != "completed":
                        continue
                    title = sanitize_text(str(odata.get("title") or oid))[:200]
                    if detect_secret_in_text(title):
                        skipped_secrets += 1
                        continue
                    body = (
                        f"task_id={oid}\n"
                        f"source=personal_objective\n"
                        f"outcome=COMPLETED\n"
                        f"title={title}\n"
                        f"detail={title}"
                    )
                    self.index.upsert_record(
                        namespace=TASK_HISTORY_NAMESPACE,
                        source_path=f"personal_objectives/{oid}",
                        content=body,
                        trust_level="retrieved_task_history",
                    )
                    indexed += 1

        camp_dir = self.ws / "data" / "campaigns"
        if camp_dir.is_dir():
            for cf in sorted(camp_dir.glob("*.json")):
                try:
                    cdata = json.loads(cf.read_text(encoding="utf-8"))
                except Exception:
                    continue
                sid = str(cdata.get("session_id") or cf.stem)
                cstatus = str(cdata.get("status") or "UNKNOWN")
                if detect_secret_in_text(sid) or detect_secret_in_text(cstatus):
                    skipped_secrets += 1
                    continue
                body = (
                    f"task_id={sid}\n"
                    f"source=campaign\n"
                    f"outcome={cstatus}\n"
                    f"title={sanitize_text(sid)}\n"
                    f"detail=branch={sanitize_text(str(cdata.get('baseline_branch') or 'unknown'))}"
                )
                self.index.upsert_record(
                    namespace=TASK_HISTORY_NAMESPACE,
                    source_path=f"campaigns/{cf.name}",
                    content=body,
                    trust_level="retrieved_task_history",
                )
                indexed += 1

        return {"indexed_records": indexed, "skipped_secrets": skipped_secrets}

    def answer_task_history_query(self, query: str, *, limit: int = 5) -> Dict[str, Any]:
        """Retrieve relevant historical tasks, separating grounded observations from read-only suggestions."""
        clean_q = " ".join(str(query or "").strip().split())
        if not clean_q:
            return {
                "status": "EMPTY_QUERY",
                "query": "",
                "match_count": 0,
                "observations": [],
                "suggestions": ["Provide a task ID or topic keyword to search indexed task history."],
                "summary": "No task-history query supplied.",
            }

        records = self.index.search(query=clean_q, namespace=TASK_HISTORY_NAMESPACE, limit=limit)
        observations: List[Dict[str, str]] = []
        for r in records:
            fields: Dict[str, str] = {}
            for line in r.content.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    fields[k.strip()] = sanitize_text(v.strip())
            observations.append(
                {
                    "task_id": fields.get("task_id", r.source_path),
                    "source": fields.get("source", r.source_path),
                    "outcome": fields.get("outcome", "UNKNOWN"),
                    "summary": fields.get("title") or fields.get("prompt") or fields.get("detail") or "",
                    "trust_level": r.trust_level,
                }
            )

        if not observations:
            return {
                "status": "NO_MATCH",
                "query": clean_q,
                "match_count": 0,
                "observations": [],
                "suggestions": ["Sync recent TaskStore/milestone logs or broaden your query keyword."],
                "summary": f"No indexed task history records matched '{clean_q}'.",
            }

        suggestions = [
            "Review any FAILED/BLOCKED observations above before re-dispatching.",
            "Completed items in TaskStore remain deduplicated against duplicate replay.",
        ]
        summary_lines = [f"{o['task_id']} [{o['source']}] -> {o['outcome']}" for o in observations]
        return {
            "status": "MATCHED",
            "query": clean_q,
            "match_count": len(observations),
            "observations": observations,
            "suggestions": suggestions,
            "summary": f"Found {len(observations)} historical record(s): " + "; ".join(summary_lines),
        }

    def record_operator_outcome(
        self,
        task_id: str,
        summary: str,
        outcome: str = "COMPLETED",
        *,
        source: str = "local_operator",
    ) -> Dict[str, Any]:
        """Persist a scoped local operator outcome into MemoryIndex, blocking raw secrets."""
        raw_id = str(task_id or "").strip()
        raw_summary = str(summary or "").strip()
        raw_outcome = str(outcome or "COMPLETED").strip()
        raw_source = str(source or "local_operator").strip() or "local_operator"
        if (
            detect_secret_in_text(raw_id)
            or detect_secret_in_text(raw_summary)
            or detect_secret_in_text(raw_outcome)
        ):
            return {"recorded": False, "reason": "secret_detected"}

        clean_id = sanitize_text(raw_id)
        clean_summary = sanitize_text(raw_summary)
        clean_outcome = sanitize_text(raw_outcome)
        clean_source = sanitize_text(raw_source)
        body = (
            f"task_id={clean_id}\n"
            f"source={clean_source}\n"
            f"outcome={clean_outcome}\n"
            f"title={clean_summary}\n"
            f"detail={clean_summary}"
        )
        self.index.upsert_record(
            namespace=TASK_HISTORY_NAMESPACE,
            source_path=f"{clean_source}/{clean_id}",
            content=body,
            trust_level="retrieved_task_history",
        )
        return {"recorded": True, "task_id": clean_id, "outcome": clean_outcome}
