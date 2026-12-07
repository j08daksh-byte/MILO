"""
MILO Resumable Local Operator Workflow Runner.

Reuses ScopedBrowserOperator, cross_process_file_lock, and atomic checkpointing
to execute authorized multi-step local computer & browser workflows:
1. file_discovery
2. document_extraction
3. data_processing
4. browser_interaction
5. deliverable_creation_and_verification
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..antigravity import sanitize_text
from ..paths import assert_dev_path_contained
from ..security.local_credential_store import detect_secret_in_text
from ..self_dev.gate import cross_process_file_lock
from .browser_tool import ScopedBrowserOperator

OPERATOR_STAGES = (
    "file_discovery",
    "document_extraction",
    "data_processing",
    "browser_interaction",
    "deliverable_creation_and_verification",
)

_ALLOWED_EXTENSIONS = frozenset({".txt", ".md", ".csv", ".json", ".html", ".htm"})
_BLOCKED_NAME_MARKERS = ("secret", "credential", "token", ".env", "password", "private_key")


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".opwf_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".optxt_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class ResumableOperatorWorkflow:
    """Bounded, atomic-checkpointed computer + browser operator workflow runner."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        self.workflows_dir = assert_dev_path_contained(self.ws / "data" / "operator" / "workflows", self.ws)
        self.workflows_dir.mkdir(parents=True, exist_ok=True)
        self.lock_path = assert_dev_path_contained(self.workflows_dir / ".operator_wf.lock", self.ws)

    def _ckpt_path(self, workflow_id: str) -> Path:
        safe_id = "".join(c for c in workflow_id if c.isalnum() or c in ("-", "_"))[:64]
        if not safe_id:
            raise ValueError("Invalid workflow_id.")
        return assert_dev_path_contained(self.workflows_dir / f"{safe_id}.json", self.ws)

    def run(
        self,
        *,
        workflow_id: str,
        source_dir: str,
        output_dir: str,
        browser_target: Optional[str] = None,
        browser_actions: Optional[Sequence[Dict[str, Any]]] = None,
        authorized: bool = False,
        max_steps_per_run: int = 5,
        numeric_column: str = "amount_usd",
        group_column: str = "category",
        browser_channel: str = "chrome",
    ) -> Dict[str, Any]:
        """Execute or resume an authorized multi-step operator workflow with atomic checkpoints."""
        if not authorized:
            raise PermissionError("Explicit authorization (`authorized=True`) is required for operator workflows.")

        src_root = assert_dev_path_contained(self.ws / source_dir, self.ws)
        out_root = assert_dev_path_contained(self.ws / output_dir, self.ws)
        if not src_root.is_dir():
            raise ValueError(f"Source directory does not exist inside workspace: {src_root}")

        with cross_process_file_lock(self.lock_path):
            ckpt_p = self._ckpt_path(workflow_id)
            if ckpt_p.exists():
                ckpt = json.loads(ckpt_p.read_text(encoding="utf-8"))
                if ckpt.get("status") == "COMPLETED":
                    return ckpt
            else:
                ckpt = {
                    "workflow_id": workflow_id,
                    "authorized": True,
                    "source_dir": source_dir,
                    "output_dir": output_dir,
                    "status": "QUEUED",
                    "completed_stages": [],
                    "stage_outputs": {},
                    "stage_executions": 0,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                _atomic_write_json(ckpt_p, ckpt)

            steps_this_run = 0
            for stage in OPERATOR_STAGES:
                if stage in ckpt["completed_stages"]:
                    continue
                if steps_this_run >= max_steps_per_run:
                    ckpt["status"] = "PAUSED_INTERRUPTED"
                    ckpt["updated_at"] = datetime.now(timezone.utc).isoformat()
                    _atomic_write_json(ckpt_p, ckpt)
                    return ckpt

                ckpt["status"] = "IN_PROGRESS"
                if stage == "file_discovery":
                    out = self._stage_discover(src_root)
                elif stage == "document_extraction":
                    out = self._stage_extract(ckpt["stage_outputs"]["file_discovery"])
                elif stage == "data_processing":
                    out = self._stage_process(
                        ckpt["stage_outputs"]["document_extraction"],
                        numeric_column=numeric_column,
                        group_column=group_column,
                    )
                elif stage == "browser_interaction":
                    out = self._stage_browser(
                        browser_target=browser_target,
                        browser_actions=browser_actions,
                        processed=ckpt["stage_outputs"]["data_processing"],
                        channel=browser_channel,
                    )
                elif stage == "deliverable_creation_and_verification":
                    out = self._stage_deliver_and_verify(
                        workflow_id=workflow_id,
                        out_root=out_root,
                        discovery=ckpt["stage_outputs"]["file_discovery"],
                        processed=ckpt["stage_outputs"]["data_processing"],
                        browser_res=ckpt["stage_outputs"]["browser_interaction"],
                    )
                else:
                    raise ValueError(f"Unknown operator stage: {stage}")

                ckpt["stage_outputs"][stage] = out
                ckpt["completed_stages"].append(stage)
                ckpt["stage_executions"] = int(ckpt.get("stage_executions", 0)) + 1
                steps_this_run += 1
                ckpt["updated_at"] = datetime.now(timezone.utc).isoformat()
                if len(ckpt["completed_stages"]) == len(OPERATOR_STAGES):
                    ckpt["status"] = "COMPLETED"
                _atomic_write_json(ckpt_p, ckpt)

            return ckpt

    def _stage_discover(self, src_root: Path) -> Dict[str, Any]:
        discovered: List[Dict[str, Any]] = []
        for p in sorted(src_root.rglob("*")):
            if not p.is_file():
                continue
            low = p.name.lower()
            if any(m in low for m in _BLOCKED_NAME_MARKERS):
                continue
            if p.suffix.lower() not in _ALLOWED_EXTENSIONS:
                continue
            contained = assert_dev_path_contained(p, self.ws)
            raw = contained.read_bytes()
            discovered.append({
                "rel_path": str(contained.relative_to(self.ws)).replace("\\", "/"),
                "ext": contained.suffix.lower(),
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            if len(discovered) >= 50:
                break
        if not discovered:
            raise ValueError(f"No eligible documents found under {src_root}.")
        return {"count": len(discovered), "files": discovered}

    def _stage_extract(self, discovery: Dict[str, Any]) -> Dict[str, Any]:
        docs: List[Dict[str, Any]] = []
        rows: List[Dict[str, Any]] = []
        for item in discovery.get("files", []):
            fp = assert_dev_path_contained(self.ws / item["rel_path"], self.ws)
            text = fp.read_text(encoding="utf-8", errors="replace")
            if detect_secret_in_text(text):
                raise PermissionError(f"Secret detected in local file '{item['rel_path']}'; blocked.")
            ext = item["ext"]
            if ext == ".csv":
                reader = csv.DictReader(text.splitlines())
                for row in reader:
                    rows.append({k: sanitize_text(str(v or "")) for k, v in row.items() if k})
            elif ext == ".json":
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    for obj in parsed:
                        if isinstance(obj, dict):
                            rows.append({str(k): obj[k] for k in obj})
                elif isinstance(parsed, dict):
                    docs.append({"rel_path": item["rel_path"], "keys": sorted(parsed.keys()), "summary": sanitize_text(json.dumps(parsed))[:300]})
            else:
                docs.append({"rel_path": item["rel_path"], "chars": len(text), "excerpt": sanitize_text(" ".join(text.split()))[:300]})
        return {"documents": docs, "rows": rows, "row_count": len(rows), "doc_count": len(docs)}

    def _stage_process(
        self,
        extracted: Dict[str, Any],
        *,
        numeric_column: str,
        group_column: str,
    ) -> Dict[str, Any]:
        rows = extracted.get("rows", [])
        total = 0.0
        parsed_count = 0
        by_group: Dict[str, float] = {}
        group_counts: Dict[str, int] = {}
        for r in rows:
            grp = str(r.get(group_column) or "uncategorized").strip() or "uncategorized"
            group_counts[grp] = group_counts.get(grp, 0) + 1
            raw_val = r.get(numeric_column)
            if raw_val is not None and str(raw_val).strip() != "":
                try:
                    val = float(str(raw_val).replace(",", "").replace("$", ""))
                    total += val
                    parsed_count += 1
                    by_group[grp] = round(by_group.get(grp, 0.0) + val, 2)
                except ValueError:
                    pass
        return {
            "row_count": len(rows),
            "doc_count": extracted.get("doc_count", 0),
            "numeric_column": numeric_column,
            "parsed_numeric_count": parsed_count,
            "total_value": round(total, 2),
            "average_value": round(total / parsed_count, 2) if parsed_count else 0.0,
            "totals_by_group": by_group,
            "counts_by_group": group_counts,
        }

    def _stage_browser(
        self,
        *,
        browser_target: Optional[str],
        browser_actions: Optional[Sequence[Dict[str, Any]]],
        processed: Dict[str, Any],
        channel: str,
    ) -> Dict[str, Any]:
        if not browser_target:
            return {"skipped": True, "reason": "no_browser_target"}
        op = ScopedBrowserOperator(self.ws, channel=channel)
        actions = list(browser_actions or [{"action": "read_title"}, {"action": "extract_text", "selector": "body"}])
        # Substitute processed metrics into any template tokens in fill values
        rendered_actions: List[Dict[str, Any]] = []
        for act in actions:
            a = dict(act)
            if isinstance(a.get("value"), str):
                a["value"] = (
                    a["value"]
                    .replace("{{total_value}}", str(processed["total_value"]))
                    .replace("{{row_count}}", str(processed["row_count"]))
                )
            rendered_actions.append(a)
        res = op.run_fixture_workflow(browser_target, actions=rendered_actions, headless=True)
        return {"skipped": False, **res}

    def _stage_deliver_and_verify(
        self,
        *,
        workflow_id: str,
        out_root: Path,
        discovery: Dict[str, Any],
        processed: Dict[str, Any],
        browser_res: Dict[str, Any],
    ) -> Dict[str, Any]:
        out_root.mkdir(parents=True, exist_ok=True)
        json_path = assert_dev_path_contained(out_root / f"{workflow_id}_data.json", self.ws)
        md_path = assert_dev_path_contained(out_root / f"{workflow_id}_report.md", self.ws)

        payload = {
            "workflow_id": workflow_id,
            "files_discovered": discovery.get("count", 0),
            "processed": processed,
            "browser_interaction": browser_res,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(json_path, payload)

        group_lines = [
            f"- **{grp}**: {cnt} record(s), total={processed['totals_by_group'].get(grp, 0.0)}"
            for grp, cnt in sorted(processed.get("counts_by_group", {}).items())
        ]
        md_lines = [
            f"# Operator Workflow Report (`{workflow_id}`)",
            f"- **Files Discovered:** `{discovery.get('count', 0)}`",
            f"- **Documents Extracted:** `{processed.get('doc_count', 0)}`",
            f"- **Records Processed:** `{processed.get('row_count', 0)}`",
            f"- **Total (`{processed.get('numeric_column')}`):** `{processed.get('total_value')}` (avg `{processed.get('average_value')}`)",
            f"- **Browser Verified:** `{not browser_res.get('skipped', True)}` (`{browser_res.get('title', 'n/a')}`)",
            "",
            "## Breakdown by Group",
            *(group_lines or ["- None"]),
        ]
        _atomic_write_text(md_path, "\n".join(md_lines) + "\n")

        # Meaningful acceptance verification on created local deliverables
        if not json_path.is_file() or not md_path.is_file():
            raise RuntimeError("Deliverable files missing after creation.")
        parsed_back = json.loads(json_path.read_text(encoding="utf-8"))
        md_back = md_path.read_text(encoding="utf-8")
        if parsed_back.get("processed", {}).get("row_count") != processed.get("row_count"):
            raise RuntimeError("Deliverable JSON verification failed: row_count mismatch.")
        if str(processed.get("total_value")) not in md_back:
            raise RuntimeError("Deliverable Markdown verification failed: total_value missing.")
        if not browser_res.get("skipped") and not browser_res.get("extracted"):
            raise RuntimeError("Browser interaction verification failed: no extracted DOM output.")

        return {
            "json_path": str(json_path.relative_to(self.ws)).replace("\\", "/"),
            "json_sha256": hashlib.sha256(json_path.read_bytes()).hexdigest(),
            "md_path": str(md_path.relative_to(self.ws)).replace("\\", "/"),
            "md_sha256": hashlib.sha256(md_path.read_bytes()).hexdigest(),
            "acceptance_verified": True,
        }
