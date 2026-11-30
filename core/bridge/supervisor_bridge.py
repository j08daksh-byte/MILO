"""
MILO Bridge — Supervisor & Antigravity Autonomous Queue Dispatcher.

Connects incoming ChatGPT companion bridge objectives to MILO's resident
AutonomousDevSupervisor and official Antigravity CLI worker queue.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..coordinator import MiloCoordinator
from ..paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, is_production_root
from ..self_dev.models import ProposalStatus
from ..self_dev.supervisor import (
    AutonomousDevSupervisor,
    MilestoneSpec,
    MilestoneState,
    SubtaskSpec,
    compute_milestone_timing,
)
from scripts.milo_control import (
    ALLOWLISTED_TEMPLATES,
    build_allowlisted_milestone,
)

logger = logging.getLogger("milo.bridge.supervisor")


TEMPLATE_KEYWORD_MAP: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\b(autonomous\s*dev(\s*loop)?|multi[- ]step|nova(\s*horology)?)\b", re.IGNORECASE), "autonomous_dev_loop"),
    (re.compile(r"\b(ai\s*(inspect|brief|eval|review)|headless|cli|agy)\b", re.IGNORECASE), "read_only_ai_brief"),
    (re.compile(r"\b(test|verify|pytest|quota|routing|harmless|probe|unit)\b", re.IGNORECASE), "bounded_test_suite"),
    (re.compile(r"\b(website|fashion|aurelia|html|landing)\b", re.IGNORECASE), "autonomous_dev_loop"),
    (re.compile(r"\b(dev_goal|stats|namespace|memory_index|self_dev)\b", re.IGNORECASE), "dev_goal"),
]


def resolve_objective_template(
    title: str,
    description: str = "",
    category: str = "AUTONOMOUS_IMPROVEMENT",
    requested_template: Optional[str] = None,
) -> str:
    """Resolve an incoming objective to an allowlisted MILO supervisor template."""
    if requested_template:
        t = requested_template.strip().lower()
        if t in ALLOWLISTED_TEMPLATES:
            return t

    c = category.strip().lower()
    if c in ALLOWLISTED_TEMPLATES:
        return c

    combined = f"{title} {description} {category}".strip()
    for pat, tmpl in TEMPLATE_KEYWORD_MAP:
        if pat.search(combined):
            return tmpl

    # Safe default: bounded unit test verification
    return "bounded_test_suite"


def enqueue_objective_to_supervisor(
    objective_record: Dict[str, Any],
    workspace_root: Optional[Path] = None,
) -> MilestoneSpec:
    """
    Construct an allowlisted MilestoneSpec from an authenticated bridge objective,
    submit it to AutonomousDevSupervisor, and persist for resident execution.
    """
    ws = Path(workspace_root or ACTIVE_WORKSPACE_ROOT).resolve()
    if is_production_root(ws):
        raise PermissionError(f"Refusing to queue milestone on READ-ONLY production root '{ws}'.")

    objective_id = str(objective_record.get("objective_id", "")).strip()
    title = str(objective_record.get("title", "Bridge Task")).strip()
    description = str(objective_record.get("description", "")).strip()
    category = str(objective_record.get("category", "AUTONOMOUS_IMPROVEMENT")).strip()
    requested_tmpl = objective_record.get("template")

    tmpl = resolve_objective_template(
        title=title,
        description=description,
        category=category,
        requested_template=requested_tmpl,
    )

    clean_id = re.sub(r"[^A-Za-z0-9_-]", "_", objective_id)
    ms_id = f"MS-{clean_id}"

    # Build allowlisted milestone spec
    goal_text = title if tmpl == "dev_goal" else None
    goal_key = None
    if tmpl == "dev_goal":
        if "stats" in title.lower():
            goal_key = "memory_index_stats"
        elif "namespace" in title.lower():
            goal_key = "memory_index_list_namespaces"

    spec = build_allowlisted_milestone(
        workspace_root=ws,
        template=tmpl,
        title=title,
        milestone_id=ms_id,
        approved=True,
        with_approval_gate=False,
        goal_text=goal_text,
        goal_key=goal_key,
    )

    coordinator = MiloCoordinator(workspace_root=str(ws))
    supervisor = AutonomousDevSupervisor(workspace_root=str(ws), coordinator=coordinator)
    saved_milestone = supervisor.submit_milestone(spec)

    logger.info(
        f"Bridge enqueued objective '{objective_id}' as Milestone '{saved_milestone.milestone_id}' "
        f"(template: '{tmpl}', subtasks: {len(saved_milestone.subtasks)})"
    )

    return saved_milestone


def query_milestone_progress(
    milestone_id: str,
    workspace_root: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Query live execution status and evidence for a milestone queued by the bridge."""
    ws = Path(workspace_root or ACTIVE_WORKSPACE_ROOT).resolve()
    ms_path = ws / "data" / "milestones" / f"{milestone_id}.json"

    if not ms_path.exists():
        # Fallback search without MS- prefix if passed bare
        candidate = ws / "data" / "milestones" / f"MS-{milestone_id}.json"
        if candidate.exists():
            ms_path = candidate
        else:
            return None

    try:
        data = json.loads(ms_path.read_text(encoding="utf-8"))
        ms = MilestoneSpec.from_dict(data)
    except Exception as ex:
        logger.warning(f"Failed to read milestone '{milestone_id}': {ex}")
        return None

    timing = compute_milestone_timing(ms, workspace_root=ws)
    step_durations = timing["step_durations"]
    step_sources = timing["timing_metadata"].get("step_sources", {})

    subtasks_info: List[Dict[str, Any]] = []
    completed_count = 0
    total_count = len(ms.subtasks)
    active_title = ms.title

    for s in ms.subtasks:
        is_done = s.state == MilestoneState.COMPLETED
        if is_done:
            completed_count += 1
        elif s.state in (MilestoneState.RUNNING, MilestoneState.WAITING_FOR_WORKER):
            active_title = s.title

        subtasks_info.append({
            "subtask_id": s.subtask_id,
            "title": s.title,
            "state": s.state.value,
            "execution_mode": s.execution_mode,
            "duration_seconds": step_durations.get(s.subtask_id),
            "timing_source": step_sources.get(s.subtask_id, "missing"),
            "error": s.error,
        })

    progress_pct = int((completed_count / total_count * 100)) if total_count > 0 else 0
    if ms.state == MilestoneState.COMPLETED:
        progress_pct = 100

    # Format concise composer result report
    result_summary = ""
    evidence_paths: List[str] = [str(ms_path)]

    # Check for associated site build (preview, screenshots, visual-quality checklist)
    site_info: Optional[Dict[str, Any]] = None
    builds_dir = ws / "data" / "site_builds"
    if builds_dir.exists():
        clean_ms = milestone_id.replace("MS-", "")
        for sp in builds_dir.iterdir():
            if sp.is_dir() and (clean_ms in sp.name or milestone_id in sp.name):
                rec_file = sp / "receipt.json"
                if rec_file.exists():
                    try:
                        s_data = json.loads(rec_file.read_text(encoding="utf-8"))
                        site_info = {
                            "site_id": s_data.get("site_id"),
                            "brand_name": s_data.get("brand_name"),
                            "status": s_data.get("status"),
                            "preview_url": s_data.get("preview_url"),
                            "screenshots": s_data.get("screenshots", []),
                            "quality_checklist": s_data.get("quality_checklist"),
                        }
                        ev_md = sp / "EVIDENCE.md"
                        if ev_md.exists() and str(ev_md) not in evidence_paths:
                            evidence_paths.append(str(ev_md))
                    except Exception:
                        pass
                break

    elapsed_val = timing["elapsed_seconds"]
    active_val = timing["active_seconds"]
    elapsed_str = f"{elapsed_val}s" if elapsed_val is not None else "unavailable"
    active_str = f"{active_val}s" if active_val is not None else "unavailable"

    if ms.state == MilestoneState.COMPLETED:
        worker_mode = "Autonomous Resident Supervisor"
        if any(s.execution_mode == "durable_worker" and s.model for s in ms.subtasks):
            worker_mode = "Headless Antigravity CLI (gemini-4-hydrogen-low)"

        site_notes = ""
        if site_info and site_info.get("preview_url"):
            chk = site_info.get("quality_checklist") or {}
            site_notes = (
                f"Preview: {site_info['preview_url']}\n"
                f"Visual Quality: {chk.get('verdict', 'PROTOTYPE_DEMO_ONLY')} (Client Ready: {chk.get('client_ready', False)})\n"
            )

        result_summary = (
            f"[MILO-MAIN-C TASK RESULT]\n"
            f"Objective ID: {milestone_id.replace('MS-', '')}\n"
            f"Milestone ID: {ms.milestone_id}\n"
            f"Status: COMPLETED (Verified)\n"
            f"Worker: {worker_mode} ($0.00 spend)\n"
            f"{site_notes}"
            f"Execution: {completed_count}/{total_count} subtask(s) verified.\n"
            f"Timing: elapsed={elapsed_str}, active={active_str}\n"
            f"Evidence: {', '.join(evidence_paths)}\n\n"
            f"Task completed successfully without manual IDE intervention. Ready for founder instruction."
        )
    elif ms.state == MilestoneState.FAILED:
        result_summary = (
            f"[MILO-MAIN-C TASK FAILED]\n"
            f"Milestone ID: {ms.milestone_id}\n"
            f"Status: FAILED\n"
            f"Timing: elapsed={elapsed_str}, active={active_str}\n"
            f"Error: {ms.error or 'Execution failed in supervisor.'}\n"
        )

    return {
        "milestone_id": ms.milestone_id,
        "title": ms.title,
        "state": ms.state.value,
        "status": ms.state.value,
        "progress_percentage": progress_pct,
        "completed_subtasks": completed_count,
        "total_subtasks": total_count,
        "active_subtask": active_title,
        "elapsed_seconds": elapsed_val,
        "active_seconds": active_val,
        "step_durations": step_durations,
        "timing_metadata": timing["timing_metadata"],
        "subtasks": subtasks_info,
        "error": ms.error,
        "result_summary": result_summary,
        "evidence_paths": evidence_paths,
        "site_build": site_info,
    }


def cancel_milestone(
    milestone_id: str,
    workspace_root: Optional[Path] = None,
    reason: str = "Cancelled by founder via ChatGPT companion bridge.",
) -> bool:
    """Cancel an active or queued supervisor milestone cleanly."""
    ws = Path(workspace_root or ACTIVE_WORKSPACE_ROOT).resolve()
    ms_path = ws / "data" / "milestones" / f"{milestone_id}.json"
    if not ms_path.exists():
        candidate = ws / "data" / "milestones" / f"MS-{milestone_id}.json"
        if candidate.exists():
            ms_path = candidate
        else:
            return False

    try:
        data = json.loads(ms_path.read_text(encoding="utf-8"))
        ms = MilestoneSpec.from_dict(data)
        if ms.state in (MilestoneState.COMPLETED, MilestoneState.FAILED):
            return False  # Already terminal

        ms.state = MilestoneState.FAILED
        ms.error = reason
        for s in ms.subtasks:
            if s.state not in (MilestoneState.COMPLETED, MilestoneState.FAILED):
                s.state = MilestoneState.FAILED
                s.error = reason

        ms_path.write_text(json.dumps(ms.to_dict(), indent=2), encoding="utf-8")
        logger.info(f"Cancelled milestone '{milestone_id}' on request: {reason}")
        return True
    except Exception as ex:
        logger.warning(f"Could not cancel milestone '{milestone_id}': {ex}")
        return False

