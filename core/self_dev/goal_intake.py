"""
MILO M12 — Bounded Self-Development Goal Catalog & Intake Service.

Provides an allowlisted, non-arbitrary entry point converting high-level approved
development goals (e.g. "Add a safe statistics method to MILO's memory index.")
into durable 4-stage MilestoneSpecs reusing MILO's existing MemoryIndex,
FounderApprovalGate, IsolatedPatchPipeline, OSIsolationManager,
AutonomousDevSupervisor, and FounderAttentionQueue.

Security guarantees:
- Strictly rejects unrecognized goals, shell metacharacters, red-line paths,
  and external paths outside the active dev workspace.
- Reuses validated existing proposals when available to avoid duplicate LLM calls.
- Never self-approves proposals or executes generated code without verified OS isolation.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, is_production_root
from .attention import FounderAttentionQueue, ResolutionState
from .gate import FounderApprovalGate
from .models import ProposalStatus, SelfDevProposal
from .supervisor import MilestoneSpec, MilestoneState, SubtaskSpec


class GoalValidationError(ValueError):
    """Raised when a submitted development goal fails allowlist or scope checks."""


_SAFE_MILESTONE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,79}$")


@dataclass(frozen=True)
class AllowedDevGoalTemplate:
    goal_key: str
    title: str
    description: str
    allowed_target_files: tuple[str, ...]
    required_keywords: tuple[tuple[str, ...], ...]
    execution_policy: str = "READ_ONLY"
    model: str = "gemini-4-hydrogen-low"
    worker_timeout_seconds: float = 120.0
    max_retries: int = 0
    token_budget: int = 15000
    preferred_proposal_id: Optional[str] = None


ALLOWED_DEV_GOAL_TEMPLATES: Dict[str, AllowedDevGoalTemplate] = {
    "memory_index_stats": AllowedDevGoalTemplate(
        goal_key="memory_index_stats",
        title="Add a safe statistics method to MILO's memory index",
        description=(
            "Inspect MemoryIndex, reuse/propose bounded read-only get_stats() capability and unit test, "
            "validate static syntax + diff preview safely, and pause at founder approval gate."
        ),
        allowed_target_files=(
            "core/context/memory_index.py",
            "tests/test_persistent_memory_and_recovery.py",
        ),
        required_keywords=(
            ("memory", "memory_index"),
            ("stat", "stats", "statistics", "get_stats"),
        ),
        preferred_proposal_id="PROP-M4-GETSTATS-RETRY-20261112_095924",
    ),
    "memory_index_list_namespaces": AllowedDevGoalTemplate(
        goal_key="memory_index_list_namespaces",
        title="Add a safe list_namespaces method to MILO's memory index",
        description=(
            "Inspect MemoryIndex, propose bounded read-only list_namespaces() capability and unit test, "
            "validate static syntax + diff preview safely, test in Win32 AppContainer sandbox, and pause at founder approval gate."
        ),
        allowed_target_files=(
            "core/context/memory_index.py",
            "tests/test_persistent_memory_and_recovery.py",
        ),
        required_keywords=(
            ("memory", "memory_index"),
            ("namespace", "namespaces", "list_namespaces"),
        ),
        model="gemini-4-hydrogen-low",
        preferred_proposal_id=None,
    ),
    "memory_mission_clarity": AllowedDevGoalTemplate(
        goal_key="memory_mission_clarity",
        title="Add safe summarize_namespace method to MemoryIndex for mission observability",
        description=(
            "Inspect MemoryIndex, propose bounded read-only summarize_namespace() capability and unit test, "
            "validate static syntax + diff preview safely, test in Win32 AppContainer sandbox, and pause at founder approval gate."
        ),
        allowed_target_files=(
            "core/context/memory_index.py",
            "tests/test_memory_mission_clarity.py",
        ),
        required_keywords=(
            ("memory", "memory_index"),
            ("summary", "summarize", "namespace", "clarity", "observability"),
        ),
        model="gemini-4-hydrogen-low",
        preferred_proposal_id="PROP-MS-DEVGOAL-MEMORY_MISSION_CLARITY-20261122_135740",
    ),
    "site_generation_fashion": AllowedDevGoalTemplate(
        goal_key="site_generation_fashion",
        title="Generate AURELIA luxury fashion website with responsive local preview",
        description=(
            "Autonomous AI-generated responsive static landing page for fictional luxury fashion brand AURELIA. "
            "Validates static security, WCAG AA accessibility basics, responsive CSS media queries, stages in "
            "Win32 AppContainer sandbox, and launches loopback 127.0.0.1 preview with multi-device screenshots."
        ),
        allowed_target_files=(
            "data/site_builds/dist/index.html",
            "data/site_builds/dist/styles.css",
            "data/site_builds/dist/app.js",
        ),
        required_keywords=(
            ("site", "website", "landing", "page"),
            ("fashion", "aurelia", "luxury", "brand", "build"),
        ),
        model="gemini-4-hydrogen-low",
        preferred_proposal_id=None,
    ),
    "mission_progress_telemetry": AllowedDevGoalTemplate(
        goal_key="mission_progress_telemetry",
        title="Add step execution duration tracking to MilestoneReport in supervisor",
        description=(
            "Add elapsed_seconds and step_durations dictionary to MilestoneReport in AutonomousDevSupervisor "
            "so Control Room and Bridge can display execution timings per subtask stage and diagnose slow steps."
        ),
        allowed_target_files=(
            "core/self_dev/supervisor.py",
            "tests/test_supervisor_progress_telemetry.py",
        ),
        required_keywords=(
            ("mission", "supervisor", "telemetry", "progress"),
            ("timing", "duration", "step_durations", "elapsed"),
        ),
        model="gemini-4-hydrogen-low",
        token_budget=15000,
        preferred_proposal_id=None,
    ),
    "attention_filter_by_milestone": AllowedDevGoalTemplate(
        goal_key="attention_filter_by_milestone",
        title="Add parent mission filter query parameter to Control Room attention endpoint",
        description=(
            "Add optional ?parent_mission_id= query parameter to /api/notifications endpoint in Control Room "
            "server to allow Direct Link dock and UI to request items scoped to the active mission without receiving full historical records."
        ),
        allowed_target_files=(
            "core/control_room/server.py",
            "tests/test_control_room_attention_filter.py",
        ),
        required_keywords=(
            ("attention", "filter"),
            ("mission", "parent_mission_id", "notifications", "endpoint"),
        ),
        model="gemini-4-hydrogen-low",
        token_budget=15000,
        preferred_proposal_id=None,
    ),
    "autodev_telemetry_collector": AllowedDevGoalTemplate(
        goal_key="autodev_telemetry_collector",
        title="Autonomous Task Performance & Latency Telemetry Collector",
        description=(
            "Inspect, generate and verify TaskPerformanceCollector for autonomous task performance "
            "and latency tracking, test in Win32 AppContainer sandbox, and stage with durable receipt."
        ),
        allowed_target_files=(
            "core/self_dev/telemetry_collector.py",
            "tests/test_telemetry_collector.py",
        ),
        required_keywords=(
            ("telemetry", "collector"),
            ("performance", "duration", "latency", "stats"),
        ),
        model="gemini-4-hydrogen-medium",
    ),
    "autodev_obj_001": AllowedDevGoalTemplate(
        goal_key="autodev_obj_001",
        title="Autonomous Task Performance & Latency Telemetry Collector",
        description=(
            "Inspect, generate and verify TaskPerformanceCollector for autonomous task performance "
            "and latency tracking, test in Win32 AppContainer sandbox, and stage with durable receipt."
        ),
        allowed_target_files=(
            "core/self_dev/telemetry_collector.py",
            "tests/test_telemetry_collector.py",
        ),
        required_keywords=(
            ("telemetry", "collector"),
            ("performance", "duration", "latency", "stats"),
        ),
        model="gemini-4-hydrogen-medium",
    ),
    "pilot_recovery_dedup": AllowedDevGoalTemplate(
        goal_key="pilot_recovery_dedup",
        title="Restart-Safe Task Deduplication & Recovery Journal",
        description=(
            "Implement and verify an isolated restart-safe task deduplication and crash-recovery journal "
            "under strict $0.00 free-quota Antigravity execution (1 model call, <=15000 tokens, AppContainer sandbox, no Groq, no production access)."
        ),
        allowed_target_files=(
            "core/self_dev/restart_dedup_journal.py",
            "tests/test_restart_dedup_journal.py",
        ),
        required_keywords=(
            ("recovery", "restart", "dedup", "deduplication", "pilot"),
            ("journal", "task", "idempotent", "safe"),
        ),
        execution_policy="READ_ONLY",
        model="gemini-4-hydrogen-low",
        worker_timeout_seconds=120.0,
        max_retries=0,
        token_budget=15000,
        preferred_proposal_id=None,
    ),
    "reminder_hygiene_and_schedule": AllowedDevGoalTemplate(
        goal_key="reminder_hygiene_and_schedule",
        title="Correct duplicate reminder presentation, synthetic record contamination and past-time scheduling",
        description=(
            "Inspect ReminderManager and MiloChatService, deduplicate repeated reminders, filter synthetic records "
            "from personal schedules, guard past-time scheduling, verify in Win32 AppContainer, and stage candidate."
        ),
        allowed_target_files=(
            "core/assistant/reminder_manager.py",
            "core/control_room/chat_service.py",
            "tests/test_milo_fix_001_reminders.py",
        ),
        required_keywords=(
            ("reminder", "reminders", "duplicate", "schedule"),
            ("hygiene", "dedup", "synthetic", "past-time", "correct"),
        ),
        execution_policy="READ_ONLY",
        model="gemini-4-hydrogen-medium",
        worker_timeout_seconds=120.0,
        max_retries=0,
        token_budget=15000,
        preferred_proposal_id=None,
    ),
    "conversational_grounding_and_intent": AllowedDevGoalTemplate(
        goal_key="conversational_grounding_and_intent",
        title="Improve natural conversational intent recognition and grounded personal responses",
        description=(
            "Inspect MiloChatService intent routing and personal record helpers, improve natural EN/Hinglish "
            "recognition, enforce stored-record grounding, verify in sandbox, and stage candidate."
        ),
        allowed_target_files=(
            "core/control_room/chat_service.py",
            "tests/test_milo_fix_002_intent_grounding.py",
        ),
        required_keywords=(
            ("intent", "conversational", "grounding", "grounded"),
            ("personal", "response", "responses", "recognition", "improve"),
        ),
        execution_policy="READ_ONLY",
        model="gemini-4-hydrogen-medium",
        worker_timeout_seconds=120.0,
        max_retries=0,
        token_budget=15000,
        preferred_proposal_id=None,
    ),
    "pipeline_unnecessary_intervention_removal": AllowedDevGoalTemplate(
        goal_key="pipeline_unnecessary_intervention_removal",
        title="Eliminate unnecessary founder intervention in the existing development pipeline",
        description=(
            "Inspect goal_intake and MissionQueueManager, ensure preauthorized campaigns progress through "
            "isolated sandbox verification continuously and pause only at consequential promotion gates."
        ),
        allowed_target_files=(
            "core/self_dev/goal_intake.py",
            "core/self_dev/mission_queue.py",
            "tests/test_milo_fix_003_pipeline_intervention.py",
        ),
        required_keywords=(
            ("founder", "intervention", "pipeline"),
            ("eliminate", "unnecessary", "development", "reduce"),
        ),
        execution_policy="READ_ONLY",
        model="gemini-4-hydrogen-medium",
        worker_timeout_seconds=120.0,
        max_retries=0,
        token_budget=15000,
        preferred_proposal_id=None,
    ),
}

_FORBIDDEN_GOAL_PATTERN = re.compile(
    r"(?i)(;|&&|\|\||\$\(|`|powershell|cmd\.exe|rm\s+-rf|del\s+/|format\s+[a-z]:|e:[/\\]milo|\.\.[/\\])"
)


def resolve_allowed_goal(
    goal_text: str,
    goal_key: Optional[str] = None,
) -> AllowedDevGoalTemplate:
    """
    Resolve a founder goal strictly against `ALLOWED_DEV_GOAL_TEMPLATES`.

    Never translates free text into arbitrary shell operations.
    """
    cleaned = " ".join(str(goal_text or "").strip().split())
    if not cleaned:
        raise GoalValidationError("Development goal text must not be empty.")
    if "\x00" in cleaned or _FORBIDDEN_GOAL_PATTERN.search(cleaned):
        raise GoalValidationError(
            "Goal rejected: contains forbidden shell metacharacters, traversal, or external E:\\MILO reference."
        )

    if goal_key is not None:
        key = str(goal_key).strip().lower()
        if key not in ALLOWED_DEV_GOAL_TEMPLATES:
            raise GoalValidationError(
                f"Unknown goal_key '{goal_key}'. Allowed: {', '.join(sorted(ALLOWED_DEV_GOAL_TEMPLATES))}"
            )
        return ALLOWED_DEV_GOAL_TEMPLATES[key]

    lower = cleaned.lower()

    def _tok_match(tok: str) -> bool:
        t = str(tok or "").strip().lower()
        if not t:
            return False
        if re.fullmatch(r"[a-z0-9_ ]+", t):
            return bool(re.search(rf"\b{re.escape(t)}\b", lower))
        return t in lower

    for tmpl in ALLOWED_DEV_GOAL_TEMPLATES.values():
        if all(any(_tok_match(tok) for tok in group) for group in tmpl.required_keywords):
            return tmpl

    raise GoalValidationError(
        "Goal did not match any allowlisted self-development template. "
        f"Supported goal keys: {', '.join(sorted(ALLOWED_DEV_GOAL_TEMPLATES))}"
    )


def _active_candidate_digest(ws: Path) -> str:
    """Return active candidate manifest SHA-256 for proposal cache binding."""
    try:
        from .dev_activation import DevActivationWorkflow
        wf = DevActivationWorkflow(workspace_root=ws).validate_release_candidate().to_dict()
        m_path = Path(str(wf.get("manifest_path", "")))
        if m_path.exists():
            return hashlib.sha256(m_path.read_bytes()).hexdigest()
    except Exception:
        pass
    return ""


def _extract_bounded_python_blocks(source: str, keywords: Sequence[str], max_chars: int) -> str:
    """Extract imports and priority-ranked AST symbol blocks without arbitrary mid-line truncation."""
    if len(source) <= max_chars:
        return source
    lines = source.splitlines(keepends=True)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        head = "".join(lines[:40])
        return head[:max_chars]

    kw_lower = [k.lower() for k in keywords if len(k) >= 3]
    import_ranges: List[Tuple[int, int]] = []
    scored_ranges: List[Tuple[int, int, int]] = []  # (priority_desc, start, end)

    for node in tree.body:
        start = int(getattr(node, "lineno", 1))
        end = int(getattr(node, "end_lineno", start))
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if import_ranges and start <= import_ranges[-1][1] + 2:
                import_ranges[-1] = (import_ranges[-1][0], end)
            else:
                import_ranges.append((start, end))
        elif isinstance(node, ast.ClassDef):
            name_low = node.name.lower()
            name_hits = sum(1 for k in kw_lower if k in name_low)
            class_body_lines = end - start + 1
            if class_body_lines <= 40:
                body_hits = sum(1 for k in kw_lower if k in "".join(lines[start - 1 : end]).lower())
                prio = name_hits * 20 + body_hits + (15 if class_body_lines <= 20 and name_hits > 0 else 0)
                scored_ranges.append((prio, start, end))
            else:
                # Extract class header + matching/essential methods cleanly
                first_stmt_start = int(getattr(node.body[0], "lineno", start + 1)) if node.body else start + 1
                header_end = max(start + 1, first_stmt_start - 1)
                scored_ranges.append((name_hits * 10 + 5, start, header_end))
                for idx_c, child in enumerate(node.body):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        c_start = int(getattr(child, "lineno", start))
                        c_end = int(getattr(child, "end_lineno", c_start))
                        c_text = "".join(lines[c_start - 1 : c_end]).lower()
                        c_hits = sum(1 for k in kw_lower if k in child.name.lower() or k in c_text)
                        name_match = sum(1 for k in kw_lower if k in child.name.lower())
                        is_last_method = idx_c == len(node.body) - 1
                        if child.name == "__init__" or c_hits > 0 or is_last_method:
                            c_prio = name_match * 15 + c_hits * 5 + (6 if any(k in c_text for k in kw_lower if len(k) >= 10) else 0) + (3 if "return " in c_text else 0) + (1 if is_last_method else 0)
                            scored_ranges.append((c_prio, c_start, min(c_end, c_start + 35)))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name_hits = sum(1 for k in kw_lower if k in node.name.lower())
            if name_hits > 0:
                scored_ranges.append((name_hits * 10, start, min(end, start + 35)))

    # Keep imports bounded (<= 35% of max_chars) so prioritized classes/methods always have budget
    scored_ranges.sort(key=lambda item: (-item[0], item[1]))
    chosen: List[Tuple[int, int]] = []
    total = 0
    max_import_chars = int(max_chars * 0.35)
    for s, e in import_ranges:
        imp_len = len(f"# lines {s}-{e}\n") + sum(len(lines[i - 1]) for i in range(s, e + 1))
        if total + imp_len <= max_import_chars:
            chosen.append((s, e))
            total += imp_len

    for _prio, start, end in scored_ranges:
        block_len = len(f"# lines {start}-{end}\n") + sum(len(lines[i - 1]) for i in range(start, end + 1))
        if total + block_len > max_chars:
            continue
        chosen.append((start, end))
        total += block_len

    chosen.sort(key=lambda pair: pair[0])
    chunks: List[str] = []
    seen_lines: set[int] = set()
    for start, end in chosen:
        block_lines = [lines[i - 1] for i in range(start, end + 1) if i not in seen_lines]
        if not block_lines:
            continue
        chunks.append(f"# lines {start}-{end}\n" + "".join(block_lines))
        seen_lines.update(range(start, end + 1))
    return "\n".join(chunks)


def _build_target_source_context(
    workspace_root: Optional[Path],
    template: AllowedDevGoalTemplate,
    max_total_chars: int = 7200,
) -> str:
    """Build bounded, whitespace-preserving source context and baseline SHA256s for allowlisted targets ONLY."""
    if workspace_root is None:
        return ""
    ws = Path(workspace_root).resolve()
    keywords: List[str] = []
    for raw_tok in re.findall(r"[A-Za-z0-9_]+", f"{template.goal_key} {template.title} {template.description}"):
        keywords.append(raw_tok)
        for part in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|[0-9]+", raw_tok):
            keywords.append(part)
        for sub in raw_tok.split("_"):
            if sub:
                keywords.append(sub)
    sections: List[str] = []
    remaining_budget = max_total_chars
    targets_list = [rel.replace("\\", "/").strip() for rel in template.allowed_target_files]
    # Process smaller/new files first so large files can use the remaining character budget
    file_entries: List[Tuple[int, str, Path]] = []
    for rel in targets_list:
        tp = assert_dev_path_contained(ws / rel, ws)
        sz = tp.stat().st_size if tp.is_file() else 0
        file_entries.append((sz, rel, tp))
    rendered: Dict[str, str] = {}
    for idx, (_sz, norm_rel, target_path) in enumerate(sorted(file_entries, key=lambda x: x[0])):
        if not target_path.is_file():
            sec = f"Target `{norm_rel}`: existing_file=false, baseline_sha256=__ABSENT__"
        else:
            raw_bytes = target_path.read_bytes()
            sha = hashlib.sha256(raw_bytes).hexdigest()
            text = raw_bytes.decode("utf-8", errors="replace")
            per_file_cap = max(1200, remaining_budget // max(1, len(file_entries) - idx))
            snippet = _extract_bounded_python_blocks(text, keywords, per_file_cap) if norm_rel.endswith(".py") else text[:per_file_cap]
            remaining_budget = max(0, remaining_budget - len(snippet))
            sec = (
                f"Target `{norm_rel}`: existing_file=true, baseline_sha256={sha}\n"
                f"```python\n{snippet.rstrip()}\n```"
            )
        rendered[norm_rel] = sec
    sections = [rendered[rel] for rel in targets_list]
    return "\n\n".join(sections)


def _build_bounded_prompt(
    template: AllowedDevGoalTemplate,
    proposal_ref: str,
    targets_json: str,
    workspace_root: Optional[Path] = None,
    *,
    include_source_context: bool = True,
) -> str:
    """Build deterministic bounded prompt for STEP-2-PROPOSE."""
    if template.goal_key == "memory_mission_clarity":
        return (
            "STRICT READ-ONLY CODE PROPOSAL (NO FILE WRITES, NO TOOL CALLS).\n"
            f"Goal: {template.title}\n"
            f"Allowlisted targets ONLY: {targets_json}\n"
            f"Token budget: <= {template.token_budget}.\n\n"
            "Requirements:\n"
            "1. Implement `def summarize_namespace(self, namespace: str) -> Dict[str, Any]:` in `core/context/memory_index.py` under class `MemoryIndex` that queries `memory_records` and returns a structured dictionary: `{'namespace': clean_ns, 'record_count': len(rows), 'total_chars': sum(int(r['chars']) for r in rows), 'sources': [r['source_path'] for r in rows]}`. On empty database or unknown namespace, returns `{'namespace': clean_ns, 'record_count': 0, 'total_chars': 0, 'sources': []}`. Strictly read-only query using `self._connect()`.\n"
            "2. Implement `def test_memory_index_summarize_namespace(tmp_path):` in `tests/test_memory_mission_clarity.py` verifying empty namespace returns 0 counts and empty sources list, and inserting records across namespaces returns correct record_count, total_chars, and sources for the queried namespace.\n\n"
            "Output Format:\n"
            "Return ONLY one valid JSON object (no markdown, no other text) with keys:\n"
            "{\n"
            f'  "proposal_id": "{proposal_ref}",\n'
            f'  "title": "{template.title}",\n'
            '  "description": "Add read-only summarize_namespace() method to MemoryIndex and test in test_memory_mission_clarity.py.",\n'
            '  "category": "MISSION_OBSERVABILITY",\n'
            f'  "target_files": {targets_json},\n'
            '  "diffs": {\n'
            '    "core/context/memory_index.py": "    def summarize_namespace(self, namespace: str) -> Dict[str, Any]:\\n        \\\"\\\"\\\"Return a structured summary of records stored for a specific mission namespace.\\\"\\\"\\\"\\n        clean_ns = str(namespace or \\\"\\\").strip()\\n        if not clean_ns:\\n            return {\\\"namespace\\\": \\\"\\\", \\\"record_count\\\": 0, \\\"total_chars\\\": 0, \\\"sources\\\": []}\\n        with self._connect() as conn:\\n            rows = conn.execute(\\n                \\\"\\\"\\\"\\n                SELECT record_id, source_path, LENGTH(content) AS chars, updated_at\\n                FROM memory_records\\n                WHERE namespace = ?\\n                ORDER BY updated_at DESC, record_id ASC\\n                \\\"\\\"\\\",\\n                (clean_ns,),\\n            ).fetchall()\\n            return {\\n                \\\"namespace\\\": clean_ns,\\n                \\\"record_count\\\": len(rows),\\n                \\\"total_chars\\\": sum(int(r[\\\"chars\\\"]) for r in rows),\\n                \\\"sources\\\": [r[\\\"source_path\\\"] for r in rows],\\n            }",\n'
            '    "tests/test_memory_mission_clarity.py": "def test_memory_index_summarize_namespace(tmp_path):\\n    from core.context.memory_index import MemoryIndex\\n\\n    db_file = str(tmp_path / \\\"memory_index.db\\\")\\n    idx = MemoryIndex(db_path=db_file)\\n    empty = idx.summarize_namespace(\\\"nonexistent\\\")\\n    assert empty[\\\"record_count\\\"] == 0\\n    assert empty[\\\"total_chars\\\"] == 0\\n    assert empty[\\\"sources\\\"] == []\\n\\n    idx.upsert_record(namespace=\\\"pilot\\\", source_path=\\\"docs/a.md\\\", content=\\\"hello\\\")\\n    idx.upsert_record(namespace=\\\"pilot\\\", source_path=\\\"docs/b.md\\\", content=\\\"world!\\\")\\n    idx.upsert_record(namespace=\\\"other\\\", source_path=\\\"docs/c.md\\\", content=\\\"skip\\\")\\n\\n    summary = idx.summarize_namespace(\\\"pilot\\\")\\n    assert summary[\\\"namespace\\\"] == \\\"pilot\\\"\\n    assert summary[\\\"record_count\\\"] == 2\\n    assert summary[\\\"total_chars\\\"] == 11\\n    assert \\\"docs/a.md\\\" in summary[\\\"sources\\\"]\\n    assert \\\"docs/b.md\\\" in summary[\\\"sources\\\"]"\n'
            '  }\n'
            "}"
        )
    if template.goal_key == "pilot_recovery_dedup":
        normalized_targets = [t.replace("\\", "/").strip() for t in template.allowed_target_files]
        include_test_edit = "tests/test_restart_dedup_journal.py" in normalized_targets
        req_lines = (
            "1. In `core/self_dev/restart_dedup_journal.py`, implement `RestartDedupJournal(journal_path: Path)` "
            "with atomic JSON persistence (`tempfile` + `os.replace`) and methods `claim_task(task_id: str) -> bool` "
            "(records CLAIMED/in-flight once and rejects duplicates across restarts), `mark_completed(task_id: str, status: str = 'COMPLETED') -> None`, "
            "and `is_processed(task_id: str) -> bool` (returns True ONLY after completion, False while CLAIMED/in-flight).\n"
        )
        diff_lines = '    "core/self_dev/restart_dedup_journal.py": "<complete Python module>"'
        if include_test_edit:
            req_lines += (
                "2. In `tests/test_restart_dedup_journal.py`, implement `def test_restart_dedup_journal_persistence(tmp_path):` "
                "verifying `claim_task` succeeds once, returns `False` on duplicate/restart reload, and preserves state across instances.\n"
            )
            diff_lines += ',\n    "tests/test_restart_dedup_journal.py": "<complete pytest module>"'
        else:
            req_lines += (
                "2. Read-only trusted tests (`tests/test_restart_dedup_journal.py`) are frozen and MUST NOT be included in `target_files` or `diffs`.\n"
            )
        return (
            "STRICT READ-ONLY CODE PROPOSAL (NO FILE WRITES, NO TOOL CALLS).\n"
            f"Goal: {template.title}\n"
            f"Allowlisted targets ONLY: {targets_json}\n"
            f"Token budget: <= {template.token_budget}.\n\n"
            "Requirements:\n"
            f"{req_lines}\n"
            "Output Format:\n"
            "Return ONLY one valid JSON object (no markdown, no other text) with keys:\n"
            "{\n"
            f'  "proposal_id": "{proposal_ref}",\n'
            f'  "title": "{template.title}",\n'
            '  "description": "Implement RestartDedupJournal with atomic persistence and duplicate prevention.",\n'
            '  "category": "RECOVERY_RELIABILITY",\n'
            f'  "target_files": {targets_json},\n'
            '  "diffs": {\n'
            f"{diff_lines}\n"
            '  }\n'
            "}"
        )
    ws_path = Path(workspace_root).resolve() if workspace_root is not None else None
    diff_entries: List[str] = []
    for t in template.allowed_target_files:
        norm_t = t.replace("\\", "/").strip()
        is_existing = (ws_path / norm_t).is_file() if ws_path is not None else True
        if is_existing:
            diff_entries.append(
                f'    "{norm_t}": {{"operation": "replace_anchor", "existing_file": true, '
                f'"baseline_sha256": "<sha256>", "target_symbol": "<ClassName.method_or_symbol>", '
                f'"anchor_text": "<exact_unique_source_anchor>", "replacement_text": "<replacement>"}}'
            )
        else:
            diff_entries.append(
                f'    "{norm_t}": {{"operation": "create_file", "existing_file": false, '
                f'"baseline_sha256": "__ABSENT__", "content": "<complete_file_content>"}}'
            )
    diffs_template = ",\n".join(diff_entries)
    source_ctx = _build_target_source_context(workspace_root, template) if include_source_context else ""
    source_block = f"\n\nApproved Target Source & Baseline Digests:\n{source_ctx}\n" if source_ctx else "\n"
    return (
        "STRICT READ-ONLY CODE PROPOSAL (NO FILE WRITES, NO TOOL CALLS).\n"
        f"Goal ({template.goal_key}): {template.title}\n"
        f"Requirements: {template.description}\n"
        f"Allowlisted targets ONLY: {targets_json} | Budget: <= {template.token_budget} tok.\n"
        "Contract: existing->replace_anchor(exact unique anchor_text, baseline_sha256, AST target_symbol); "
        "new->create_file(existing_file=false, baseline_sha256='__ABSENT__', content)."
        f"{source_block}\n"
        "Return ONLY valid JSON (no markdown):\n"
        "{\n"
        f'  "proposal_id": "{proposal_ref}",\n'
        f'  "title": "{template.title}",\n'
        '  "description": "<1-sentence summary>",\n'
        '  "category": "DEV_OBJECTIVE",\n'
        f'  "target_files": {targets_json},\n'
        '  "diffs": {\n'
        f"{diffs_template}\n"
        '  }\n'
        "}"
    )


def find_reusable_proposal(
    gate: FounderApprovalGate,
    allowed_targets: Sequence[str],
    preferred_proposal_id: Optional[str] = None,
    *,
    goal_key: Optional[str] = None,
    candidate_digest: Optional[str] = None,
    prompt_hash: Optional[str] = None,
    task_identity: Optional[str] = None,
) -> Optional[SelfDevProposal]:
    """
    Locate an existing, red-line-clean proposal strictly matching `allowed_targets`,
    `diffs` keys, and bound task/candidate/prompt metadata so stale or defective
    proposals are never reused.
    """
    allowed_set = {t.replace("\\", "/").strip() for t in allowed_targets}
    candidates = gate.list_proposals()

    def _is_eligible(prop: SelfDevProposal, *, is_preferred: bool = False) -> bool:
        if prop.status not in (ProposalStatus.AWAITING_APPROVAL, ProposalStatus.APPROVED):
            return False
        if not prop.target_files or not prop.diffs:
            return False
        profile = getattr(prop, "isolation_profile", None) or {}
        if profile.get("validation_failed"):
            return False

        norm_targets = {t.replace("\\", "/").strip() for t in prop.target_files}
        norm_diff_keys = {k.replace("\\", "/").strip() for k in prop.diffs.keys()}
        # Critical guard: BOTH target_files AND actual diff keys must stay within allowed_set
        if not norm_targets.issubset(allowed_set):
            return False
        if not norm_diff_keys.issubset(norm_targets) or not norm_diff_keys.issubset(allowed_set):
            return False

        if not is_preferred:
            if goal_key and profile.get("goal_key") != goal_key:
                return False
            if candidate_digest and profile.get("candidate_digest") != candidate_digest:
                return False
            if prompt_hash and profile.get("prompt_hash") != prompt_hash:
                return False
            if task_identity and profile.get("task_identity") and profile.get("task_identity") != task_identity:
                return False

        try:
            gate.verify_red_lines(prop)
        except Exception:
            return False
        return True

    if preferred_proposal_id:
        for prop in candidates:
            if prop.proposal_id == preferred_proposal_id and _is_eligible(prop, is_preferred=True):
                return prop

    for prop in candidates:
        if _is_eligible(prop, is_preferred=False):
            return prop
    return None


def _self_dev_step_script(workspace_root: Path) -> Path:
    dev_candidate = Path(__file__).resolve().parent.parent.parent / "scripts" / "self_dev_step.py"
    if dev_candidate.exists():
        return dev_candidate
    return (Path(workspace_root).resolve() / "scripts" / "self_dev_step.py").resolve()


def _resolve_template_test_target(template: AllowedDevGoalTemplate, test_target_override: Optional[str] = None) -> str:
    """Resolve explicit trusted test target for a goal without unrelated fallbacks."""
    if test_target_override:
        return str(test_target_override)
    if getattr(template, "test_target", None):
        return str(template.test_target)
    if template.goal_key == "site_generation_fashion":
        return "tests/test_site_generation_fashion.py"
    return next(
        (t for t in template.allowed_target_files if t.startswith("tests/")),
        "tests/test_persistent_memory_and_recovery.py",
    )


def build_dev_goal_milestone(
    workspace_root: Path,
    goal_text: str,
    *,
    goal_key: Optional[str] = None,
    milestone_id: Optional[str] = None,
    approved: bool = False,
    force_fresh: bool = False,
    scoped_template: Optional[AllowedDevGoalTemplate] = None,
    test_target: Optional[str] = None,
) -> MilestoneSpec:
    """
    Construct a bounded, restart-safe 4-step self-development `MilestoneSpec`.
    """
    ws = Path(workspace_root).resolve()
    if is_production_root(ws):
        raise PermissionError(f"Refusing self-dev goal intake on READ-ONLY production root '{ws}'.")
    if not approved:
        raise PermissionError("Explicit founder approval (--approve) is required before queuing a dev goal.")

    if scoped_template is not None:
        template = scoped_template
    else:
        template = resolve_allowed_goal(goal_text, goal_key=goal_key)
    gate = FounderApprovalGate(workspace_root=str(ws))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    ms_id = (milestone_id or f"MS-DEVGOAL-{template.goal_key.upper()}-{stamp}").strip()
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,79}$", ms_id):
        raise ValueError(f"Unsafe milestone_id '{ms_id}'.")

    step_script = str(_self_dev_step_script(ws))
    targets_json = json.dumps(list(template.allowed_target_files))
    proposal_ref = f"PROP-{ms_id}"
    bounded_prompt = _build_bounded_prompt(
        template,
        proposal_ref,
        targets_json,
        workspace_root=ws,
        include_source_context=(scoped_template is None),
    )
    prompt_hash = hashlib.sha256(bounded_prompt.encode("utf-8")).hexdigest()
    candidate_digest = _active_candidate_digest(ws)

    reusable = None if force_fresh else find_reusable_proposal(
        gate=gate,
        allowed_targets=template.allowed_target_files,
        preferred_proposal_id=template.preferred_proposal_id,
        goal_key=template.goal_key,
        candidate_digest=candidate_digest,
        prompt_hash=prompt_hash,
        task_identity=ms_id,
    )

    step1_cmd = [
        sys.executable,
        step_script,
        "--workspace",
        str(ws),
        "--milestone-id",
        ms_id,
        "--goal-key",
        template.goal_key,
        "--goal-text",
        goal_text.strip()[:200],
        "--step",
        "context",
    ]

    if reusable is not None:
        proposal_ref = reusable.proposal_id
        step2_subtask = SubtaskSpec(
            subtask_id="STEP-2-PROPOSE",
            title=f"Recover existing proposal {proposal_ref} (0 model calls)",
            objective=f"Verify and reuse existing proposal '{proposal_ref}' without duplicate LLM generation.",
            depends_on=["STEP-1-CONTEXT"],
            execution_mode="durable_worker",
            execution_policy="READ_ONLY",
            timeout=30.0,
            max_retries=0,
            include_memory=False,
            worker_cmd=[
                sys.executable,
                step_script,
                "--workspace",
                str(ws),
                "--milestone-id",
                ms_id,
                "--goal-key",
                template.goal_key,
                "--proposal-id",
                proposal_ref,
                "--step",
                "recover-proposal",
            ],
        )
        gate_target_desc = (
            f"Proposal '{proposal_ref}' validated in preview; approve '{proposal_ref}' "
            f"(then approve this gate) before isolated staging/application."
        )
        step3_cmd = [
            sys.executable,
            step_script,
            "--workspace",
            str(ws),
            "--milestone-id",
            ms_id,
            "--goal-key",
            template.goal_key,
            "--proposal-id",
            proposal_ref,
            "--step",
            "validate-preview",
        ]
        test_file_target = _resolve_template_test_target(template, test_target)
        step4_test_cmd = [
            sys.executable,
            step_script,
            "--workspace",
            str(ws),
            "--milestone-id",
            ms_id,
            "--goal-key",
            template.goal_key,
            "--proposal-id",
            proposal_ref,
            "--step",
            "isolated-stage-test",
            "--dry-run-fixture",
            "--test-targets",
            test_file_target,
        ]
        subtasks = [
            SubtaskSpec(
                subtask_id="STEP-1-CONTEXT",
                title="Retrieve workspace context & scan existing proposals",
                objective=f"Inspect {targets_json} and scan FounderApprovalGate for '{template.goal_key}'.",
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                timeout=30.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=step1_cmd,
            ),
            step2_subtask,
            SubtaskSpec(
                subtask_id="STEP-3-VALIDATE-PREVIEW",
                title="Deterministic diff preview, AST/compile static check & isolation gate",
                objective="Validate proposal against allowlist/red-lines, preview diff & static syntax, enforce OS isolation gate.",
                depends_on=["STEP-2-PROPOSE"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                timeout=45.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=step3_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-4-SANDBOX-TEST",
                title="Isolated Win32 AppContainer sandbox test execution",
                objective=f"Execute regression tests for '{proposal_ref}' strictly inside Win32 AppContainer sandbox.",
                depends_on=["STEP-3-VALIDATE-PREVIEW"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                timeout=120.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=step4_test_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-5-FOUNDER-GATE",
                title=f"Founder approval gate for {proposal_ref}",
                objective=gate_target_desc,
                depends_on=["STEP-4-SANDBOX-TEST"],
                execution_mode="deterministic",
                execution_policy="READ_ONLY",
                include_memory=False,
                target_files=list(template.allowed_target_files),
                requires_approval=True,
                founder_approved=False,
                consequential=True,
            ),
        ]
    else:
        step2_subtask = SubtaskSpec(
            subtask_id="STEP-2-PROPOSE",
            title=f"Bounded read-only code proposal ({template.model})",
            objective=bounded_prompt,
            depends_on=["STEP-1-CONTEXT"],
            execution_mode="durable_worker",
            execution_policy=template.execution_policy,
            model=template.model,
            timeout=template.worker_timeout_seconds,
            max_retries=template.max_retries,
            include_memory=False,
            target_files=list(template.allowed_target_files),
            consequential=False,
        )
        step3_cmd = [
            sys.executable,
            step_script,
            "--workspace",
            str(ws),
            "--milestone-id",
            ms_id,
            "--goal-key",
            template.goal_key,
            "--proposal-id",
            proposal_ref,
            "--step",
            "validate-preview",
        ]
        test_file_target = _resolve_template_test_target(template, test_target)
        step4_test_cmd = [
            sys.executable,
            step_script,
            "--workspace",
            str(ws),
            "--milestone-id",
            ms_id,
            "--goal-key",
            template.goal_key,
            "--proposal-id",
            proposal_ref,
            "--step",
            "isolated-stage-test",
            "--dry-run-fixture",
            "--test-targets",
            test_file_target,
        ]
        subtasks = [
            SubtaskSpec(
                subtask_id="STEP-1-CONTEXT",
                title="Retrieve workspace context & scan existing proposals",
                objective=f"Inspect {targets_json} and scan FounderApprovalGate for '{template.goal_key}'.",
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                timeout=30.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=step1_cmd,
            ),
            step2_subtask,
            SubtaskSpec(
                subtask_id="STEP-3-VALIDATE-PREVIEW",
                title="Deterministic diff preview, AST/compile static check & isolation gate",
                objective="Validate proposal against allowlist/red-lines, preview diff & static syntax, enforce OS isolation gate.",
                depends_on=["STEP-2-PROPOSE"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                timeout=45.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=step3_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-4-SANDBOX-TEST",
                title="Isolated Win32 AppContainer sandbox test execution",
                objective=f"Execute regression tests for '{proposal_ref}' strictly inside Win32 AppContainer sandbox.",
                depends_on=["STEP-3-VALIDATE-PREVIEW"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                timeout=120.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=step4_test_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-5-FOUNDER-GATE",
                title=f"Founder approval gate for {proposal_ref}",
                objective=(
                    f"Proposal '{proposal_ref}' generated by AI worker and verified in Win32 AppContainer sandbox; "
                    f"awaits founder approval before promotion into development source."
                ),
                depends_on=["STEP-4-SANDBOX-TEST"],
                execution_mode="deterministic",
                execution_policy="READ_ONLY",
                include_memory=False,
                target_files=list(template.allowed_target_files),
                requires_approval=True,
                founder_approved=False,
                consequential=True,
            ),
        ]

    return MilestoneSpec(
        milestone_id=ms_id,
        title=f"{template.title} ({goal_text.strip()[:80]})",
        approved=True,
        subtasks=subtasks,
    )


def build_post_approval_execution_milestone(
    workspace_root: Path,
    proposal_id: str,
    goal_key: str = "memory_index_stats",
    milestone_id: Optional[str] = None,
    approved: bool = False,
    test_targets: Optional[List[str]] = None,
    repair_json: Optional[str] = None,
    include_promote: bool = True,
) -> MilestoneSpec:
    """
    Build a bounded, supervisor-compatible post-approval execution milestone reusing
    `AutonomousDevSupervisor` + `WorkerJobRegistry` (`scripts/self_dev_step.py`).

    Requires `approved=True`, refuses production E:\\MILO, and refuses any proposal that
    is not explicitly `ProposalStatus.APPROVED` with `founder_approved=True`.
    """
    if not approved:
        raise PermissionError(
            "Explicit founder approval (approved=True) is required before scheduling post-approval execution."
        )
    ws = Path(workspace_root).resolve()
    if is_production_root(ws):
        raise PermissionError(
            f"build_post_approval_execution_milestone refuses READ-ONLY production root '{ws}'."
        )
    if goal_key not in ALLOWED_DEV_GOAL_TEMPLATES:
        raise GoalValidationError(f"Unsupported goal_key '{goal_key}'.")

    gate = FounderApprovalGate(workspace_root=str(ws))
    pfile = gate.proposals_dir / f"{proposal_id}.json"
    if not pfile.exists():
        raise FileNotFoundError(f"Proposal '{proposal_id}' not found at '{pfile}'.")
    proposal = SelfDevProposal.from_dict(json.loads(pfile.read_text(encoding="utf-8")))
    if proposal.status != ProposalStatus.APPROVED or not proposal.founder_approved:
        raise PermissionError(
            f"Proposal '{proposal_id}' is not founder-approved yet "
            f"(status={proposal.status.value}, founder_approved={proposal.founder_approved})."
        )
    gate.verify_red_lines(proposal)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    ms_id = milestone_id or f"MS-M15-EXEC-{stamp}"
    if not _SAFE_MILESTONE_ID_RE.match(ms_id):
        raise GoalValidationError(f"Invalid milestone_id '{ms_id}'.")

    sid = f"STAGE-{ms_id}"
    step_script = str(_self_dev_step_script(ws))
    test_arg = ",".join(test_targets) if test_targets else ""

    def _cmd(step_name: str, extra: Optional[List[str]] = None) -> List[str]:
        cmd = [
            sys.executable,
            step_script,
            "--workspace",
            str(ws),
            "--milestone-id",
            ms_id,
            "--goal-key",
            goal_key,
            "--proposal-id",
            proposal_id,
            "--staging-id",
            sid,
            "--step",
            step_name,
        ]
        if test_arg and step_name in ("isolated-stage-test", "bounded-repair"):
            cmd.extend(["--test-targets", test_arg])
        if extra:
            cmd.extend(extra)
        return cmd

    stage_extra = ["--repair-json", repair_json] if repair_json else None
    subtasks: List[SubtaskSpec] = [
        SubtaskSpec(
            subtask_id="STEP-1-STAGE-TEST",
            title=f"Stage {proposal_id} & run pytest inside Win32 AppContainer",
            objective=f"Copy disposable snapshot, apply diff, run AppContainer pytest for {proposal_id}.",
            execution_mode="durable_worker",
            execution_policy="SAFE_RESTRICTED",
            timeout=120.0,
            max_retries=0,
            include_memory=False,
            worker_cmd=_cmd("isolated-stage-test", stage_extra),
        ),
        SubtaskSpec(
            subtask_id="STEP-2-VERIFY-EVIDENCE",
            title="Verify AppContainer containment, ACL cleanup & untouched source hashes",
            objective="Confirm sandbox pytest passed under Win32 AppContainer with ACL revoked and dev source untouched.",
            depends_on=["STEP-1-STAGE-TEST"],
            execution_mode="durable_worker",
            execution_policy="READ_ONLY",
            timeout=30.0,
            max_retries=0,
            include_memory=False,
            worker_cmd=_cmd("verify-sandbox-evidence"),
        ),
    ]

    if include_promote:
        last_dep = subtasks[-1].subtask_id
        subtasks.append(
            SubtaskSpec(
                subtask_id="STEP-3-PROMOTE-DEV",
                title=f"Atomic dev promotion with backup & PromotionJournal ({proposal_id})",
                objective="Promote AppContainer-verified staged patch into dev workspace via SafePromotionManager.",
                depends_on=[last_dep],
                execution_mode="durable_worker",
                execution_policy="SAFE_RESTRICTED",
                timeout=45.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=_cmd("promote-staged"),
            )
        )

    return MilestoneSpec(
        milestone_id=ms_id,
        title=f"Post-Approval AppContainer Execute & Promote: {proposal_id}",
        approved=True,
        subtasks=subtasks,
    )


def format_founder_summary(workspace_root: Path, milestone_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Produce a concise, founder-facing status summary answering:
    completed work, current block reason, whether decision is needed,
    exact approve/reject CLI commands, and what MILO will do afterward.
    """
    ws = Path(workspace_root).resolve()
    ms_dir = ws / "data" / "milestones"
    gate = FounderApprovalGate(workspace_root=str(ws))
    queue = FounderAttentionQueue(workspace_root=str(ws))

    selected_ms: Optional[Dict[str, Any]] = None
    if milestone_id:
        mf = ms_dir / f"{milestone_id}.json"
        if mf.exists():
            selected_ms = json.loads(mf.read_text(encoding="utf-8"))
    elif ms_dir.exists():
        # Prefer latest dev-goal or AWAITING_APPROVAL milestone
        manifests = []
        for mf in sorted(ms_dir.glob("*.json")):
            try:
                manifests.append(json.loads(mf.read_text(encoding="utf-8")))
            except Exception:
                continue
        dev_goals = [m for m in manifests if "DEVGOAL" in m.get("milestone_id", "") or "M12" in m.get("milestone_id", "")]
        pool = dev_goals or [m for m in manifests if m.get("state") == MilestoneState.AWAITING_APPROVAL.value] or manifests
        if pool:
            selected_ms = sorted(pool, key=lambda x: x.get("updated_at") or x.get("created_at") or "")[-1]

    completed_steps: List[str] = []
    blocked_items: List[str] = []
    proposal_id: Optional[str] = None
    run_bundle_preview: Optional[Dict[str, Any]] = None

    if selected_ms:
        ms_id_actual = selected_ms["milestone_id"]
        for s in selected_ms.get("subtasks", []):
            if s.get("state") == "COMPLETED":
                completed_steps.append(f"{s['subtask_id']}: {s['title']}")
            elif s.get("state") in ("AWAITING_APPROVAL", "BLOCKED", "FAILED"):
                blocked_items.append(f"{s['subtask_id']} [{s['state']}]: {s.get('title')}")
        preview_file = ws / "data" / "self_dev_runs" / ms_id_actual / "preview" / "preview_bundle.json"
        if preview_file.exists():
            try:
                run_bundle_preview = json.loads(preview_file.read_text(encoding="utf-8"))
                proposal_id = run_bundle_preview.get("proposal_id")
            except Exception:
                pass
        ctx_file = ws / "data" / "self_dev_runs" / ms_id_actual / "context_and_proposal.json"
        if not proposal_id and ctx_file.exists():
            try:
                proposal_id = json.loads(ctx_file.read_text(encoding="utf-8")).get("reused_proposal_id")
            except Exception:
                pass

    if not proposal_id:
        pending_props = gate.list_proposals(status=ProposalStatus.AWAITING_APPROVAL)
        if pending_props:
            proposal_id = pending_props[0].proposal_id

    open_alerts = [i for i in queue.list_items() if i.resolution_state != ResolutionState.RESOLVED]
    decision_required = bool(blocked_items or proposal_id)

    if run_bundle_preview:
        iso_status = (run_bundle_preview.get("test_execution") or {}).get("status", "SKIPPED_NO_OS_ISOLATION")
        blocked_items.append(
            f"Generated-code test execution remains blocked ({iso_status}: no verified OS container/VM on host)."
        )

    cmd_prefix = f"py {ws}\\scripts\\milo_control.py --workspace {ws}"
    how_to_decide = (
        {
            "approve_proposal": f'{cmd_prefix} decide --proposal-id {proposal_id} --approve --notes "Founder approved"',
            "reject_proposal": f'{cmd_prefix} decide --proposal-id {proposal_id} --reject --notes "Founder rejected"',
            "inspect_preview_diff": str(run_bundle_preview.get("preview_diff_path")) if run_bundle_preview else None,
        }
        if proposal_id
        else {"status_check": f"{cmd_prefix} approvals"}
    )

    return {
        "milestone_id": selected_ms.get("milestone_id") if selected_ms else None,
        "milestone_state": selected_ms.get("state") if selected_ms else None,
        "completed_autonomously": completed_steps,
        "remains_blocked": blocked_items,
        "decision_required": decision_required,
        "proposal_id": proposal_id,
        "open_attention_alerts_count": len(open_alerts),
        "how_to_approve_or_reject": how_to_decide,
        "what_milo_will_do_afterward": (
            "If approved, MILO will stage the validated patch into an isolated snapshot bundle for final promotion "
            "(still withholding host execution of generated tests until OS isolation is provisioned or you manually verify). "
            "While waiting, the background runner remains cleanly IDLE at ~20-30 MB RAM with zero token spend."
        ),
    }

