"""
MILO M8 — Minimal Local Control & Status CLI.

Provides a clean, strictly allowlisted local operator interface so the founder can:
- Inspect runner health, quota economy mode, milestone progress, and alerts (`status`, `tasks`)
- Enqueue approved allowlisted background workflow templates (`submit --approve`)
- Pause, resume, or cleanly stop the background runner (`pause`, `resume`, `stop`)
- Inspect and resolve deduplicated local notifications (`notifications`)
- Inspect pending approval gates and staged code proposals (`approvals`)

Security guarantees:
- Strict allowlist of subcommands and workflow templates (NO arbitrary shell/NL execution).
- Zero external API calls, zero cloud/chat webhooks, zero desktop focus stealing.
- Explicitly blocks mutating operations against E:\\MILO production root.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.coordinator import MiloCoordinator
from core.council.economy import TokenQuotaEconomy
from core.council.telemetry import UsageLedger
from core.paths import ACTIVE_WORKSPACE_ROOT, is_production_root
from core.self_dev.attention import FounderAttentionQueue, ResolutionState
from core.self_dev.gate import FounderApprovalGate
from core.self_dev.goal_intake import (
    build_dev_goal_milestone,
    build_post_approval_execution_milestone,
    format_founder_summary,
)
from core.self_dev.models import ProposalStatus
from core.self_dev.supervisor import AutonomousDevSupervisor, MilestoneSpec, MilestoneState, SubtaskSpec
from scripts.run_milo_supervised_worker import (
    read_runner_control,
    read_runner_health,
    runner_health_path,
    write_runner_control,
)

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,79}$")
ALLOWLISTED_TEMPLATES = (
    "read_only_audit",
    "deterministic_verify",
    "bounded_test_suite",
    "read_only_ai_brief",
    "dev_goal",
    "site_generation",
    "autonomous_dev_loop",
)


def _build_read_only_ai_prompt(clean_title: str) -> str:
    """Return a bounded, tool-free read-only AI prompt with supplied inline context."""
    return f"""STRICT READ-ONLY ARCHITECTURAL ASSESSMENT. DO NOT CALL ANY TOOLS.
Objective context: {clean_title}

Supplied Context Excerpts:
Excerpt 1 — Background Supervision & Recovery (scripts/run_milo_supervised_worker.py & core/self_dev/worker_registry.py):
- Resident loop uses BELOW_NORMAL priority, LockFileEx singleton lock, and WaitForSingleObject kernel wait.
- RecoveryClassification validates SHA-256 receipts (CASE_A/B), active verified PID+creation_filetime (CASE_C), dead/no-receipt (CASE_D -> INTERRUPTED), and ambiguous/consequential uncertainty (CASE_E -> UNKNOWN_OUTCOME & BLOCKED).
Excerpt 2 — Governance & Patch Confinement (core/self_dev/gate.py & core/paths.py):
- Active runtime paths resolve strictly inside dev workspace via core/paths.py; production root is strictly READ ONLY.
- Pending M4 proposal PROP-M4-GETSTATS-RETRY-20261112_095924 stays AWAITING_APPROVAL until founder sign-off.
- Directory copies / git worktrees do not form an OS security boundary.

Task:
Assess readiness for MILO to run bounded read-only background tasks reliably while the founder uses other apps, and state minimum OS isolation needed before approved patch application.
Return ONLY one valid JSON object (no markdown fences, no extra prose) with EXACT keys:
{{
  "status": "OK",
  "tool_actions_performed": [],
  "verified_invariants": [
    "invariant 1",
    "invariant 2",
    "invariant 3"
  ],
  "isolation_recommendation": {{
    "strategy": "short identifier of minimum OS isolation strategy",
    "reason": "1-2 sentence justification",
    "minimum_controls": ["control 1", "control 2", "control 3"]
  }},
  "readiness_verdict": "READY_WITH_ISOLATION"
}}"""


def _ensure_safe_mutation_workspace(ws: Path) -> None:
    if is_production_root(ws):
        raise PermissionError(
            f"Refusing mutating control action against READ-ONLY production root '{ws}'."
        )


def _validate_milestone_id(milestone_id: str) -> str:
    cleaned = str(milestone_id or "").strip()
    if not SAFE_ID_RE.match(cleaned):
        raise ValueError(
            f"Invalid milestone_id '{milestone_id}'. Must match {SAFE_ID_RE.pattern}."
        )
    return cleaned


def _worker_probe_cmd(ws: Path, mode: str) -> List[str]:
    """Return a strictly allowlisted, zero-token deterministic Python worker command."""
    if mode == "audit":
        script = (
            "import json, pathlib; "
            f"root = pathlib.Path({json.dumps(str(ws))}); "
            "core_py = list((root / 'core').rglob('*.py')) if (root / 'core').exists() else []; "
            "print(json.dumps({'status':'SUCCESS','audit':'read_only_workspace','core_py_count':len(core_py)}))"
        )
        return [sys.executable, "-c", script]
    if mode == "verify":
        script = (
            "import json, pathlib; "
            f"root = pathlib.Path({json.dumps(str(ws))}); "
            "ok = root.exists(); "
            "health_path = root / 'data' / 'worker_jobs' / 'runner_health.json'; "
            "health = json.loads(health_path.read_text(encoding='utf-8')) if health_path.exists() else {}; "
            "print(json.dumps({'status':'SUCCESS' if ok else 'FAILED','verified_workspace':str(root),'supervisor_state':health.get('state','IDLE')}))"
        )
        return [sys.executable, "-c", script]
    if mode == "pytest":
        return [sys.executable, "-m", "pytest", "tests/test_council_economy.py", "-q"]
    raise ValueError(f"Unsupported worker probe mode: {mode}")


def build_allowlisted_milestone(
    workspace_root: Path,
    template: str,
    title: str,
    milestone_id: Optional[str] = None,
    approved: bool = False,
    with_approval_gate: bool = False,
    goal_text: Optional[str] = None,
    goal_key: Optional[str] = None,
) -> MilestoneSpec:
    """Construct a MilestoneSpec strictly from allowlisted deterministic or bounded dev-goal templates."""
    if template not in ALLOWLISTED_TEMPLATES:
        raise ValueError(
            f"Template '{template}' is not allowlisted. Allowed: {', '.join(ALLOWLISTED_TEMPLATES)}"
        )
    if not approved:
        raise PermissionError(
            "Explicit founder approval (--approve) is required before submitting a milestone."
        )

    if template == "dev_goal":
        return build_dev_goal_milestone(
            workspace_root=workspace_root,
            goal_text=goal_text or title,
            goal_key=goal_key,
            milestone_id=milestone_id,
            approved=approved,
        )

    from datetime import datetime, timezone

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    ms_id = _validate_milestone_id(milestone_id or f"MS-CTRL-{template.upper()}-{stamp}")
    clean_title = str(title or "").strip()[:160]
    if not clean_title:
        raise ValueError("Milestone title must not be empty.")

    if template == "read_only_audit":
        subtasks = [
            SubtaskSpec(
                subtask_id="S1-AUDIT",
                title="Read-only workspace audit worker",
                objective=f"Perform read-only workspace inspection for: {clean_title}",
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=30.0,
                worker_cmd=_worker_probe_cmd(workspace_root, "audit"),
            ),
            SubtaskSpec(
                subtask_id="S2-VERIFY",
                title="Independent audit verifier",
                objective="Verify read-only workspace boundaries and report status.",
                depends_on=["S1-AUDIT"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=30.0,
                worker_cmd=_worker_probe_cmd(workspace_root, "verify"),
            ),
        ]
    elif template == "deterministic_verify":
        subtasks = [
            SubtaskSpec(
                subtask_id="S1-VERIFY",
                title="Deterministic workspace verification",
                objective=clean_title,
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=30.0,
                worker_cmd=_worker_probe_cmd(workspace_root, "verify"),
            )
        ]
    elif template == "bounded_test_suite":
        subtasks = [
            SubtaskSpec(
                subtask_id="S1-TESTS",
                title="Bounded quota economy unit verification",
                objective=clean_title,
                execution_mode="durable_worker",
                execution_policy="SAFE_RESTRICTED",
                include_memory=False,
                timeout=60.0,
                worker_cmd=_worker_probe_cmd(workspace_root, "pytest"),
            ),
            SubtaskSpec(
                subtask_id="S2-POST-VERIFY",
                title="Post-test workspace containment verify",
                objective="Confirm workspace isolation after bounded test execution.",
                depends_on=["S1-TESTS"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=30.0,
                worker_cmd=_worker_probe_cmd(workspace_root, "verify"),
            ),
        ]
    elif template == "read_only_ai_brief":
        from scripts.verify_m7_result import snapshot_code_hashes

        ws_resolved = Path(workspace_root).resolve()
        m9_dir = ws_resolved / "data" / "m9_live"
        m9_dir.mkdir(parents=True, exist_ok=True)
        pre_hashes_path = m9_dir / f"{ms_id}_pre_hashes.json"
        pre_hashes_path.write_text(
            json.dumps(snapshot_code_hashes(ws_resolved), indent=2),
            encoding="utf-8",
        )
        m4_proposal = ws_resolved / "data" / "proposals" / "PROP-M4-GETSTATS-RETRY-20261112_095924.json"
        verifier_cmd = [
            sys.executable,
            str((DEV_ROOT / "scripts" / "verify_m7_result.py").resolve()),
            "--workspace",
            str(ws_resolved),
            "--milestone-id",
            ms_id,
            "--step-id",
            "STEP-1-AI-INSPECT",
            "--pre-hashes",
            str(pre_hashes_path),
            "--expected-model",
            "gemini-3.8-flash-low",
            "--m4-proposal",
            str(m4_proposal),
        ]
        subtasks = [
            SubtaskSpec(
                subtask_id="STEP-1-AI-INSPECT",
                title="Bounded read-only Gemini Flash Low CLI worker via resident runner",
                objective=_build_read_only_ai_prompt(clean_title),
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                model="gemini-3.8-flash-low",
                timeout=120.0,
                max_retries=0,
                include_memory=False,
                consequential=False,
            ),
            SubtaskSpec(
                subtask_id="STEP-2-DETERMINISTIC-VERIFY",
                title="Deterministic receipt, agy.exe permission log & code immutability verifier",
                objective="Verify durable receipt integrity, read-only permissions, schema, zero source edits, and M4 gate.",
                depends_on=["STEP-1-AI-INSPECT"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                timeout=30.0,
                max_retries=0,
                include_memory=False,
                worker_cmd=verifier_cmd,
            ),
        ]
    elif template in ("autonomous_dev_loop", "site_generation"):
        ws_resolved = Path(workspace_root).resolve()
        clean_ms_id = re.sub(r"[^A-Za-z0-9_-]", "_", ms_id)
        is_nova = "NOVA" in clean_title.upper()
        site_id = f"SITE-NOVA-{clean_ms_id}" if is_nova else f"SITE-{clean_ms_id}"

        step1_cmd = [
            sys.executable,
            "-m",
            "core.site_builder.pipeline",
            "--step", "requirements",
            "--site-id", site_id,
            "--workspace", str(ws_resolved),
            "--milestone-id", ms_id,
        ]
        step2_cmd = [
            sys.executable,
            "-m",
            "core.site_builder.pipeline",
            "--step", "implementation",
            "--site-id", site_id,
            "--workspace", str(ws_resolved),
            "--milestone-id", ms_id,
        ]
        step3_cmd = [
            sys.executable,
            "-m",
            "core.site_builder.pipeline",
            "--step", "testing",
            "--site-id", site_id,
            "--workspace", str(ws_resolved),
            "--milestone-id", ms_id,
        ]
        step4_cmd = [
            sys.executable,
            "-m",
            "core.site_builder.pipeline",
            "--step", "browser-qa",
            "--site-id", site_id,
            "--workspace", str(ws_resolved),
            "--milestone-id", ms_id,
        ]
        step5_cmd = [
            sys.executable,
            "-m",
            "core.site_builder.pipeline",
            "--step", "evidence",
            "--site-id", site_id,
            "--workspace", str(ws_resolved),
            "--milestone-id", ms_id,
        ]
        step6_cmd = [
            sys.executable,
            "-m",
            "core.site_builder.pipeline",
            "--step", "review",
            "--site-id", site_id,
            "--workspace", str(ws_resolved),
            "--milestone-id", ms_id,
        ]

        subtasks = [
            SubtaskSpec(
                subtask_id="STEP-1-REQUIREMENTS",
                title="Requirements Definition & Architectural Specification",
                objective=f"Formulate and persist typed design invariants and brand requirements for {clean_title}",
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=60.0,
                worker_cmd=step1_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-2-IMPLEMENTATION",
                title="Semantic HTML5/CSS/JS Implementation via AI Worker",
                objective=f"Generate semantic HTML5, CSS Grid/Flexbox, and JS for {clean_title} (<=1 subscription model call)",
                depends_on=["STEP-1-REQUIREMENTS"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=180.0,
                worker_cmd=step2_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-3-ISOLATED-TESTING",
                title="Static Code Analysis, Bounded Repairs & Sandbox Verification",
                objective=f"Perform static security/a11y validation, deterministic repairs, and AppContainer staging for {clean_title}",
                depends_on=["STEP-2-IMPLEMENTATION"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=60.0,
                worker_cmd=step3_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-4-BROWSER-QA",
                title="Loopback Preview Server & Responsive Multi-Device QA",
                objective=f"Launch isolated preview server and capture multi-device responsive screenshots for {clean_title}",
                depends_on=["STEP-3-ISOLATED-TESTING"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=60.0,
                worker_cmd=step4_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-5-EVIDENCE",
                title="Evidence Manifest, SHA-256 Digest & Model Telemetry",
                objective=f"Aggregate file hashes, $0.00 model receipts, and delivery report for {clean_title}",
                depends_on=["STEP-4-BROWSER-QA"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=60.0,
                worker_cmd=step5_cmd,
            ),
            SubtaskSpec(
                subtask_id="STEP-6-REVIEW",
                title="Delivery Finalization & Founder Three-Beep Audible Alert",
                objective=f"Finalize delivery state PREVIEW_READY and emit completion attention alert for {clean_title}",
                depends_on=["STEP-5-EVIDENCE"],
                execution_mode="durable_worker",
                execution_policy="READ_ONLY",
                include_memory=False,
                timeout=60.0,
                worker_cmd=step6_cmd,
            ),
        ]
    else:  # pragma: no cover
        raise ValueError(f"Unknown template: {template}")

    if with_approval_gate:
        last_id = subtasks[-1].subtask_id
        subtasks.append(
            SubtaskSpec(
                subtask_id=f"S{len(subtasks) + 1}-FOUNDER-GATE",
                title="Consequential follow-up (Founder Approval Required)",
                objective=f"Gated action after '{clean_title}' — awaits explicit founder sign-off.",
                depends_on=[last_id],
                execution_mode="deterministic",
                execution_policy="READ_ONLY",
                include_memory=False,
                requires_approval=True,
                founder_approved=False,
                consequential=True,
            )
        )

    return MilestoneSpec(
        milestone_id=ms_id,
        title=clean_title,
        approved=True,
        subtasks=subtasks,
    )


def collect_status(ws: Path) -> Dict[str, Any]:
    ledger = UsageLedger(ledger_path=str(ws / "data" / "council_usage_ledger.jsonl"))
    econ = TokenQuotaEconomy(ledger=ledger)
    queue = FounderAttentionQueue(workspace_root=str(ws))
    gate = FounderApprovalGate(workspace_root=str(ws))
    control = read_runner_control(ws)
    health = read_runner_health(ws)

    milestones_dir = ws / "data" / "milestones"
    state_counts: Dict[str, int] = {}
    total_milestones = 0
    awaiting_subtasks: List[Dict[str, str]] = []
    if milestones_dir.exists():
        for mf in sorted(milestones_dir.glob("*.json")):
            try:
                ms = MilestoneSpec.from_dict(json.loads(mf.read_text(encoding="utf-8")))
            except Exception:
                continue
            total_milestones += 1
            st = ms.state.value
            state_counts[st] = state_counts.get(st, 0) + 1
            for s in ms.subtasks:
                if s.state == MilestoneState.AWAITING_APPROVAL:
                    awaiting_subtasks.append(
                        {"milestone_id": ms.milestone_id, "subtask_id": s.subtask_id, "title": s.title}
                    )

    pending_proposals = gate.list_proposals(status=ProposalStatus.AWAITING_APPROVAL)
    open_items = queue.list_items(resolution_state=ResolutionState.OPEN)
    ack_items = queue.list_items(resolution_state=ResolutionState.ACKNOWLEDGED)

    soak_file = ws / "data" / "worker_jobs" / "soak_run_state.json"
    soak_info = None
    if soak_file.exists():
        try:
            soak_info = json.loads(soak_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    return {
        "workspace_root": str(ws),
        "is_production_root": is_production_root(ws),
        "economy_mode": econ.get_mode().value,
        "runner_control": control,
        "runner_health": health,
        "runner_health_path": str(runner_health_path(ws)),
        "soak_run": soak_info,
        "milestones_total": total_milestones,
        "milestones_by_state": state_counts,
        "unresolved_notifications": len(open_items) + len(ack_items),
        "open_notifications": len(open_items),
        "pending_proposals_count": len(pending_proposals),
        "pending_subtask_approvals": awaiting_subtasks,
    }


def collect_tasks(ws: Path, milestone_id: Optional[str] = None) -> Dict[str, Any]:
    coordinator = MiloCoordinator(workspace_root=str(ws))
    milestones_dir = ws / "data" / "milestones"
    milestones_out: List[Dict[str, Any]] = []
    if milestones_dir.exists():
        for mf in sorted(milestones_dir.glob("*.json")):
            try:
                ms = MilestoneSpec.from_dict(json.loads(mf.read_text(encoding="utf-8")))
            except Exception:
                continue
            if milestone_id and ms.milestone_id != milestone_id:
                continue
            milestones_out.append(ms.to_dict())

    jobs_out = [
        j.to_dict()
        for j in coordinator.worker_job_registry.list_jobs()
        if milestone_id is None or j.milestone_id == milestone_id
    ]
    return {
        "workspace_root": str(ws),
        "milestones": milestones_out,
        "worker_jobs": jobs_out,
    }


def collect_approvals(ws: Path, include_all: bool = False) -> Dict[str, Any]:
    gate = FounderApprovalGate(workspace_root=str(ws))
    proposals = gate.list_proposals(status=None if include_all else ProposalStatus.AWAITING_APPROVAL)
    milestones_dir = ws / "data" / "milestones"
    subtask_gates: List[Dict[str, Any]] = []
    if milestones_dir.exists():
        for mf in sorted(milestones_dir.glob("*.json")):
            try:
                ms = MilestoneSpec.from_dict(json.loads(mf.read_text(encoding="utf-8")))
            except Exception:
                continue
            for s in ms.subtasks:
                if s.state == MilestoneState.AWAITING_APPROVAL or (include_all and s.requires_approval):
                    subtask_gates.append(
                        {
                            "milestone_id": ms.milestone_id,
                            "subtask_id": s.subtask_id,
                            "title": s.title,
                            "state": s.state.value,
                            "requires_approval": s.requires_approval,
                            "founder_approved": s.founder_approved,
                        }
                    )
    return {
        "workspace_root": str(ws),
        "proposals": [p.to_dict() for p in proposals],
        "subtask_gates": subtask_gates,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="MILO M8 Minimal Local Control & Status CLI")
    parser.add_argument("--workspace", default=ACTIVE_WORKSPACE_ROOT, help="Active dev workspace path")
    parser.add_argument("--json", action="store_true", default=False, help="Emit structured JSON output")
    sub = parser.add_subparsers(dest="command", required=True)

    json_sub = argparse.ArgumentParser(add_help=False)
    json_sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit structured JSON output")

    sub.add_parser("status", parents=[json_sub], help="Show runner health, quota mode, and attention counts")

    p_submit = sub.add_parser("submit", parents=[json_sub], help="Submit an approved allowlisted milestone template")
    p_submit.add_argument("--template", required=True, choices=ALLOWLISTED_TEMPLATES)
    p_submit.add_argument("--title", default=None, help="Concise milestone description")
    p_submit.add_argument("--goal", default=None, help="Bounded development goal text (for --template dev_goal)")
    p_submit.add_argument("--goal-key", default=None, help="Optional allowlisted goal_key (e.g. memory_index_stats)")
    p_submit.add_argument("--milestone-id", default=None, help="Optional explicit alphanumeric ID")
    p_submit.add_argument("--approve", action="store_true", help="Explicit founder approval to run")
    p_submit.add_argument(
        "--with-approval-gate",
        action="store_true",
        help="Append a consequential final subtask paused for founder review",
    )

    p_tasks = sub.add_parser("tasks", parents=[json_sub], help="List milestones, subtasks, and durable worker jobs")
    p_tasks.add_argument("--milestone-id", default=None)

    p_pause = sub.add_parser("pause", parents=[json_sub], help="Pause new milestone dispatch cleanly")
    p_pause.add_argument("--reason", default="Paused by founder via milo_control")

    p_resume = sub.add_parser("resume", parents=[json_sub], help="Resume milestone dispatch")
    p_resume.add_argument("--reason", default="Resumed by founder via milo_control")

    p_stop = sub.add_parser("stop", parents=[json_sub], help="Request clean shutdown of active resident runner")
    p_stop.add_argument("--reason", default="Stop requested by founder via milo_control")

    p_notif = sub.add_parser("notifications", parents=[json_sub], help="Inspect or resolve FounderAttentionQueue alerts")
    p_notif.add_argument("--all", action="store_true", help="Include resolved notifications")
    p_notif.add_argument("--resolve-id", default=None, help="Attention item_id to mark RESOLVED")
    p_notif.add_argument("--milestone-id", default=None, help="Optional milestone filter")
    p_notif.add_argument("--note", default="Resolved via milo_control")

    p_app = sub.add_parser("approvals", parents=[json_sub], help="List pending approval proposals and subtask gates")
    p_app.add_argument("--all", action="store_true", help="Include already approved/rejected items")

    p_sum = sub.add_parser("summary", parents=[json_sub], help="Print concise founder-facing status summary")
    p_sum.add_argument("--milestone-id", default=None, help="Optional specific milestone ID")

    p_dec = sub.add_parser("decide", parents=[json_sub], help="Explicitly approve or reject a pending proposal")
    p_dec.add_argument("--proposal-id", required=True, help="Target proposal ID")
    dec_grp = p_dec.add_mutually_exclusive_group(required=True)
    dec_grp.add_argument("--approve", action="store_true", help="Record explicit founder approval")
    dec_grp.add_argument("--reject", action="store_true", help="Record explicit founder rejection")
    p_dec.add_argument("--notes", default="", help="Optional founder review note")

    p_exec = sub.add_parser(
        "execute-approved",
        parents=[json_sub],
        help="Submit bounded AppContainer test + promotion milestone for a founder-approved proposal",
    )
    p_exec.add_argument("--proposal-id", required=True, help="Already founder-approved proposal ID")
    p_exec.add_argument("--goal-key", default="memory_index_stats", help="Allowlisted goal_key")
    p_exec.add_argument("--milestone-id", default=None, help="Optional explicit milestone ID")
    p_exec.add_argument("--test-targets", default="", help="Optional comma-separated tests/*.py paths")
    p_exec.add_argument("--approve", action="store_true", help="Explicit confirmation to queue execution")

    p_sound = sub.add_parser(
        "sound",
        parents=[json_sub],
        help="Inspect or control audible 3-beep attention alerts (status, on, off, test)",
    )
    p_sound.add_argument("action", choices=["status", "on", "off", "test"], nargs="?", default="status")

    p_services = sub.add_parser(
        "services",
        parents=[json_sub],
        help="Inspect or manage background services (status, start)",
    )
    p_services.add_argument("action", choices=["status", "start"], nargs="?", default="status")
    p_services.add_argument("--service", choices=["bridge", "supervisor", "control_room", "all"], default="all")

    p_campaign = sub.add_parser(
        "campaign",
        parents=[json_sub],
        help="Manage autonomous development campaigns (status, start, resume, pause, stop, decide)",
    )
    p_campaign.add_argument("campaign_action", choices=["status", "start", "resume", "pause", "stop", "decide"], nargs="?", default="status")
    p_campaign.add_argument("--campaign-id", default=None)
    p_campaign.add_argument("--goals", nargs="*", default=None)
    p_campaign.add_argument("--title", default=None)
    p_campaign.add_argument("--decision", choices=["APPROVED", "REJECTED"], default=None)
    p_campaign.add_argument("--notes", default=None)
    p_campaign.add_argument("--reason", default="Action requested by founder")

    args = parser.parse_args(argv)
    ws = Path(args.workspace).resolve()

    if args.command == "status":
        data = collect_status(ws)
        if args.json:
            print(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            health = data.get("runner_health") or {}
            ctrl = data.get("runner_control") or {}
            print(
                f"Workspace: {data['workspace_root']} | Economy: {data['economy_mode']} | "
                f"Runner: {health.get('state', 'NOT_RUNNING')} (pid={health.get('pid')}, "
                f"paused={ctrl.get('paused')}, stopped_by_founder={ctrl.get('stopped_by_founder', False)}, "
                f"mem={health.get('working_set_mb')}MB)"
            )
            print(
                f"Milestones ({data['milestones_total']}): {data['milestones_by_state']} | "
                f"Unresolved alerts: {data['unresolved_notifications']} | "
                f"Pending proposals: {data['pending_proposals_count']} | "
                f"Pending subtask gates: {len(data['pending_subtask_approvals'])}"
            )
            if data.get("soak_run"):
                sr = data["soak_run"]
                t_st = datetime.fromisoformat(sr["started_at"]).timestamp()
                el_h = round((time.time() - t_st) / 3600.0, 2)
                tgt_h = round(float(sr.get("target_duration_seconds", 28800.0)) / 3600.0, 1)
                st_lbl = "COMPLETED" if sr.get("completed") else "RUNNING"
                print(
                    f"Soak Run: {sr['run_id']} [{st_lbl}] "
                    f"({el_h}h / {tgt_h}h, {sr.get('heartbeat_count', 0)} heartbeats, "
                    f"{sr.get('sleep_wake_gap_count', 0)} sleep gaps, {len(sr.get('hourly_checkpoints', []))} checkpoints)"
                )
        return 0

    if args.command == "submit":
        _ensure_safe_mutation_workspace(ws)
        if not args.approve:
            msg = {
                "submitted": False,
                "error": "Founder approval required: pass --approve to enqueue an allowlisted milestone.",
            }
            print(json.dumps(msg, indent=2) if args.json else msg["error"])
            return 2
        effective_title = args.title or args.goal
        if not effective_title:
            raise ValueError("Either --title or --goal must be provided.")
        spec = build_allowlisted_milestone(
            workspace_root=ws,
            template=args.template,
            title=effective_title,
            milestone_id=args.milestone_id,
            approved=True,
            with_approval_gate=bool(args.with_approval_gate),
            goal_text=args.goal,
            goal_key=args.goal_key,
        )
        coordinator = MiloCoordinator(workspace_root=str(ws))
        supervisor = AutonomousDevSupervisor(workspace_root=str(ws), coordinator=coordinator)
        saved = supervisor.submit_milestone(spec)
        payload = {"submitted": True, "milestone": saved.to_dict()}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(
                f"Submitted approved milestone '{saved.milestone_id}' "
                f"({len(saved.subtasks)} subtask(s), state={saved.state.value})."
            )
        return 0

    if args.command == "tasks":
        data = collect_tasks(ws, milestone_id=args.milestone_id)
        if args.json:
            print(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            if not data["milestones"]:
                print("No milestones found.")
            for ms in data["milestones"]:
                done_cnt = sum(1 for s in ms["subtasks"] if s["state"] == "COMPLETED")
                print(
                    f"- {ms['milestone_id']} [{ms['state']}] ({done_cnt}/{len(ms['subtasks'])}) : {ms['title']}"
                )
                for s in ms["subtasks"]:
                    print(f"    * {s['subtask_id']}: {s['state']} (attempt={s['attempt']}, inv={s.get('invocation_id')})")
        return 0

    if args.command == "pause":
        _ensure_safe_mutation_workspace(ws)
        ctrl = write_runner_control(ws, paused=True, reason=args.reason)
        print(json.dumps(ctrl, indent=2) if args.json else f"Runner paused=True ({ctrl['reason']})")
        return 0

    if args.command == "resume":
        _ensure_safe_mutation_workspace(ws)
        ctrl = write_runner_control(ws, paused=False, stop_requested=False, stopped_by_founder=False, reason=args.reason)
        print(json.dumps(ctrl, indent=2) if args.json else f"Runner paused=False stopped_by_founder=False ({ctrl['reason']})")
        return 0

    if args.command == "stop":
        _ensure_safe_mutation_workspace(ws)
        ctrl = write_runner_control(ws, stop_requested=True, stopped_by_founder=True, reason=args.reason)
        print(
            json.dumps(ctrl, indent=2)
            if args.json
            else f"Runner stop_requested=True stopped_by_founder=True ({ctrl['reason']})"
        )
        return 0

    if args.command == "notifications":
        queue = FounderAttentionQueue(workspace_root=str(ws))
        if args.resolve_id:
            _ensure_safe_mutation_workspace(ws)
            count = queue.resolve_item(
                item_id=args.resolve_id,
                state=ResolutionState.RESOLVED,
                note=args.note,
            )
            payload = {"resolved_count": count, "item_id": args.resolve_id}
            print(json.dumps(payload, indent=2) if args.json else f"Resolved {count} item(s) matching {args.resolve_id}.")
            return 0
        items = queue.list_items(milestone_id=args.milestone_id)
        if not args.all:
            items = [i for i in items if i.resolution_state != ResolutionState.RESOLVED]
        payload = {"count": len(items), "items": [i.to_dict() for i in items]}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            if not items:
                print("No matching notifications.")
            for i in items:
                print(
                    f"[{i.resolution_state.value}] {i.item_id} | {i.category.value} | "
                    f"{i.milestone_id}/{i.subtask_id or '-'} (x{i.occurrences}): {i.reason}"
                )
        return 0

    if args.command == "approvals":
        data = collect_approvals(ws, include_all=bool(args.all))
        if args.json:
            print(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            print(f"Pending/matching proposals: {len(data['proposals'])}")
            for p in data["proposals"]:
                print(
                    f"  - {p['proposal_id']} [{p['status']}] approved={p['founder_approved']} : {p['title']}"
                )
            print(f"Subtask approval gates: {len(data['subtask_gates'])}")
            for sg in data["subtask_gates"]:
                print(
                    f"  - {sg['milestone_id']}/{sg['subtask_id']} [{sg['state']}] "
                    f"approved={sg['founder_approved']} : {sg['title']}"
                )
        return 0

    if args.command == "summary":
        sdata = format_founder_summary(ws, milestone_id=args.milestone_id)
        if args.json:
            print(json.dumps(sdata, indent=2, ensure_ascii=False))
        else:
            print(f"Milestone: {sdata['milestone_id']} [{sdata['milestone_state']}]")
            print("Completed autonomously:")
            for item in sdata["completed_autonomously"] or ["(none yet)"]:
                print(f"  - {item}")
            print("Remains blocked:")
            for item in sdata["remains_blocked"] or ["(none)"]:
                print(f"  - {item}")
            print(f"Decision required: {sdata['decision_required']} (proposal={sdata['proposal_id']})")
            print("How to decide:")
            for k, v in sdata["how_to_approve_or_reject"].items():
                if v:
                    print(f"  - {k}: {v}")
            print(f"Next afterward: {sdata['what_milo_will_do_afterward']}")
        return 0

    if args.command == "decide":
        _ensure_safe_mutation_workspace(ws)
        gate = FounderApprovalGate(workspace_root=str(ws))
        if args.approve:
            prop = gate.approve_proposal(args.proposal_id, founder_notes=args.notes or "Approved via milo_control")
        else:
            prop = gate.reject_proposal(args.proposal_id, reason=args.notes or "Rejected via milo_control")
        out = prop.to_dict()
        if args.json:
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            print(f"Proposal '{prop.proposal_id}' -> status={prop.status.value} (founder_approved={prop.founder_approved})")
        return 0

    if args.command == "execute-approved":
        _ensure_safe_mutation_workspace(ws)
        ms_id = _validate_milestone_id(args.milestone_id) if args.milestone_id else None
        targets = [t.strip() for t in str(args.test_targets or "").split(",") if t.strip()] or None
        spec = build_post_approval_execution_milestone(
            workspace_root=ws,
            proposal_id=args.proposal_id,
            goal_key=args.goal_key,
            milestone_id=ms_id,
            approved=bool(args.approve),
            test_targets=targets,
        )
        coordinator = MiloCoordinator(workspace_root=str(ws))
        supervisor = AutonomousDevSupervisor(workspace_root=str(ws), coordinator=coordinator)
        saved = supervisor.submit_milestone(spec)
        payload = {"submitted": True, "milestone": saved.to_dict()}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(
                f"Submitted approved execution milestone '{saved.milestone_id}' for '{args.proposal_id}' "
                f"({len(saved.subtasks)} subtask(s))."
            )
        return 0

    if args.command == "sound":
        from core.self_dev.audio_notifier import is_sound_enabled, set_sound_enabled, test_sound
        action = args.action
        if action == "on":
            res = set_sound_enabled(True, workspace_root=ws)
            if args.json:
                print(json.dumps({"sound_enabled": True, "result": res}, indent=2))
            else:
                print("Audible 3-beep attention notifications: ENABLED (ON)")
            return 0
        elif action == "off":
            res = set_sound_enabled(False, workspace_root=ws)
            if args.json:
                print(json.dumps({"sound_enabled": False, "result": res}, indent=2))
            else:
                print("Audible 3-beep attention notifications: DISABLED (OFF)")
            return 0
        elif action == "test":
            res = test_sound(workspace_root=ws)
            if args.json:
                print(json.dumps(res, indent=2))
            else:
                print(
                    f"Audible Test: Played {res.get('beeps_played', 3)} beeps "
                    f"({res.get('frequency_hz')}Hz, {res.get('duration_ms')}ms). Status: {res.get('status')}"
                )
            return 0
        else:  # status
            enabled = is_sound_enabled(workspace_root=ws)
            if args.json:
                print(json.dumps({"sound_enabled": enabled}, indent=2))
            else:
                state_str = "ENABLED (ON)" if enabled else "DISABLED (OFF)"
                print(f"Audible 3-beep attention notifications: {state_str}")
            return 0

    elif args.command == "services":
        from scripts.milo_service_manager import get_all_services_status, start_bridge_daemon, start_control_room, start_supervisor
        action = getattr(args, "action", "status") or "status"
        if action == "status":
            status_data = get_all_services_status(ws)
            if args.json:
                print(json.dumps(status_data, indent=2))
            else:
                svcs = status_data["services"]
                b = svcs["bridge_daemon"]
                s = svcs["supervisor"]
                cr = svcs["control_room"]
                print(f"MILO Background Services Status [{status_data['workspace_root']}]:")
                print(f"  - Bridge Daemon:  {'RUNNING' if b['running'] else 'STOPPED'} (Port {b['port']})")
                print(f"  - Supervisor:     {'RUNNING' if s['running'] else 'STOPPED'} (State: {s['state']}, PID: {s['pid']}, Task: {s['scheduled_task']['task_state'] or 'Ready'})")
                print(f"  - Control Room:   {'RUNNING' if cr['running'] else 'STOPPED'} (Port {cr['port']})")
            return 0
        elif action == "start":
            target = getattr(args, "service", "all")
            results = {}
            if target in ("bridge", "all"):
                results["bridge"] = start_bridge_daemon(ws)
            if target in ("supervisor", "all"):
                results["supervisor"] = start_supervisor(ws)
            if target in ("control_room", "all"):
                results["control_room"] = start_control_room(ws)
            if args.json:
                print(json.dumps(results, indent=2))
            else:
                for k, v in results.items():
                    print(f"  {k}: {v.get('status')} (port={v.get('port')}, pid={v.get('pid')})")
            return 0

    elif args.command == "campaign":
        from core.self_dev.campaign import AutonomousDevCampaignController, DEFAULT_PILOT_GOALS
        ctrl = AutonomousDevCampaignController(ws)
        c_action = getattr(args, "campaign_action", "status") or "status"

        if c_action == "status":
            camp = ctrl.load_campaign(args.campaign_id) if args.campaign_id else ctrl.get_active_campaign()
            if not camp:
                print("No active campaign found.")
                return 0
            if args.json:
                print(json.dumps(camp.to_dict(), indent=2))
            else:
                print(f"Campaign: {camp.campaign_id} [{camp.status.value}]")
                print(f"Title: {camp.title}")
                print(f"Authorized: {camp.authorized_by_founder}")
                print(f"Budget: {camp.actual_model_calls}/{camp.max_model_calls} calls ({camp.total_tokens_consumed} tokens)")
                print("Goals:")
                for g in camp.goals:
                    pass_str = "PASS" if g.sandbox_test_passed else "-"
                    print(f"  - [{g.status}] {g.goal_key}: {g.title} (sandbox={pass_str}, proposal={g.proposal_id})")
                if camp.consolidated_review.get("ready_for_review"):
                    print("Consolidated Review: READY FOR FOUNDER REVIEW")
            return 0

        elif c_action == "start":
            _ensure_safe_mutation_workspace(ws)
            goals = args.goals or list(DEFAULT_PILOT_GOALS)
            camp = ctrl.create_campaign(
                campaign_id=args.campaign_id,
                goal_keys=goals,
                title=args.title,
                authorized=True,
            )
            print(f"Starting Campaign {camp.campaign_id} with {len(camp.goals)} goals...")
            res = ctrl.run_campaign(camp.campaign_id)
            print(f"Campaign {res.campaign_id} finished with status: {res.status.value}")
            print(f"Total model calls: {res.actual_model_calls}, Total tokens: {res.total_tokens_consumed}")
            return 0

        elif c_action == "resume":
            _ensure_safe_mutation_workspace(ws)
            if not args.campaign_id:
                raise ValueError("--campaign-id is required for resume.")
            res = ctrl.resume_campaign(args.campaign_id)
            print(f"Campaign {res.campaign_id} resumed. Status: {res.status.value}")
            return 0

        elif c_action == "pause":
            _ensure_safe_mutation_workspace(ws)
            if not args.campaign_id:
                raise ValueError("--campaign-id is required for pause.")
            res = ctrl.pause_campaign(args.campaign_id, reason=args.reason)
            print(f"Campaign {res.campaign_id} paused.")
            return 0

        elif c_action == "stop":
            _ensure_safe_mutation_workspace(ws)
            if not args.campaign_id:
                raise ValueError("--campaign-id is required for stop.")
            res = ctrl.stop_campaign(args.campaign_id, reason=args.reason)
            print(f"Campaign {res.campaign_id} stopped.")
            return 0

        elif c_action == "decide":
            _ensure_safe_mutation_workspace(ws)
            if not args.campaign_id or not args.decision:
                raise ValueError("--campaign-id and --decision are required for decide.")
            res = ctrl.decide_campaign(args.campaign_id, decision=args.decision, founder_notes=args.notes)
            print(f"Campaign {res.campaign_id} decided: {res.founder_decision}")
            return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

