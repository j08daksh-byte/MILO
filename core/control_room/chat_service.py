"""
MILO M13 Control Room — Persistent Bounded MILO Chat Service.

Routes deterministic status, task summary, approval explanation, and allowlisted
goal queries directly against verified MILO backend state (0 LLM tokens).
Only uses approved read-only AI conversation when explicitly requested and permitted
within quota policy, never executing arbitrary shell commands or bypassing gates.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("milo.control_room.chat")

from ..antigravity import sanitize_text
from ..council.economy import EconomyMode, QuotaExhaustedPauseError
from ..paths import assert_dev_path_contained, is_production_root
from ..self_dev.gate import cross_process_file_lock
from ..self_dev.goal_intake import GoalValidationError, resolve_allowed_goal


_UNSAFE_CHAT_INTENT_RE = re.compile(
    r"(?i)(powershell|cmd\.exe|bash\s|rm\s+-rf|del\s+/|format\s+[a-z]:|e:[/\\]milo|bypass.*gate|auto.?approve|disable.*security)"
)


class MiloChatService:
    """Manages local persistent MILO Chat transcripts and deterministic/quota-gated replies."""

    def __init__(
        self,
        workspace_root: Path,
        state_provider: Callable[[], Dict[str, Any]],
        summary_provider: Callable[[Optional[str]], Dict[str, Any]],
        goal_submitter: Callable[[str, Optional[str], bool], Dict[str, Any]],
        ai_responder: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
    ):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing chat history inside READ-ONLY production '{self.ws}'.")
        self.history_path = assert_dev_path_contained(
            self.ws / "data" / "control_room" / "chat_history.jsonl", self.ws
        )
        self.lock_path = assert_dev_path_contained(
            self.ws / "data" / "control_room" / ".chat.lock", self.ws
        )
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self._get_state = state_provider
        self._get_summary = summary_provider
        self._submit_goal = goal_submitter
        self._ai_responder = ai_responder

    def list_messages(self, limit: int = 80) -> List[Dict[str, Any]]:
        if not self.history_path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        with cross_process_file_lock(self.lock_path):
            for ln in self.history_path.read_text(encoding="utf-8").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    entries.append(json.loads(ln))
                except json.JSONDecodeError:
                    continue
        return entries[-max(1, min(limit, 200)) :]

    def _append_message(
        self,
        role: str,
        content: str,
        *,
        mode: str = "deterministic",
        tokens_used: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        msg = {
            "message_id": f"MSG-{uuid.uuid4().hex[:12]}",
            "role": role,
            "content": sanitize_text(content),
            "mode": mode,
            "tokens_used": int(tokens_used),
            "metadata": metadata or {},
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with cross_process_file_lock(self.lock_path):
            with open(self.history_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        return msg

    def handle_user_message(
        self,
        text: str,
        *,
        confirm_goal_submit: bool = False,
        allow_ai: bool = False,
    ) -> Dict[str, Any]:
        cleaned = " ".join(str(text or "").strip().split())
        if not cleaned:
            raise ValueError("Chat message must not be empty.")
        if len(cleaned) > 2000:
            raise ValueError("Chat message exceeds 2000 character limit.")

        user_msg = self._append_message("founder", cleaned, mode="user_input", tokens_used=0)
        reply_text, reply_mode, tokens, meta = self._route_reply(
            cleaned,
            confirm_goal_submit=confirm_goal_submit,
            allow_ai=allow_ai,
        )
        assistant_msg = self._append_message(
            "milo",
            reply_text,
            mode=reply_mode,
            tokens_used=tokens,
            metadata=meta,
        )
        return {
            "user_message": user_msg,
            "assistant_message": assistant_msg,
        }

    def _route_reply(
        self,
        cleaned: str,
        *,
        confirm_goal_submit: bool,
        allow_ai: bool,
    ) -> tuple[str, str, int, Dict[str, Any]]:
        lower = cleaned.lower()
        snapshot = self._get_state()
        health = snapshot.get("runner_health") or {}
        ctrl = snapshot.get("runner_control") or {}
        counts = snapshot.get("milestones_by_state") or {}
        pending_props = snapshot.get("pending_proposals") or []
        recent = snapshot.get("recent_activity") or []

        # 1. Safety fence: never convert arbitrary chat into shell/production/bypass commands
        if _UNSAFE_CHAT_INTENT_RE.search(cleaned):
            return (
                "Blocked: MILO Chat cannot run shell commands, touch E:\\MILO production, bypass "
                "FounderApprovalGate, or alter security policies. Use allowlisted Control Room actions only.",
                "safety_refusal",
                0,
                {"supported": False},
            )

        # 2a. Deterministic website builder / autonomous dev loop query
        if re.search(r"\b(build website|generate website|fashion website|aurelia website|site preview|autonomous dev loop|nova horology)\b", lower):
            from ..site_builder.orchestrator import SiteBuilderOrchestrator
            orch = SiteBuilderOrchestrator(workspace_root=self.ws)
            latest = orch.list_sites()
            is_new = any(w in lower for w in ("new", "generate", "rebuild", "build", "run", "start"))

            if is_new or "nova" in lower:
                brand = "NOVA HOROLOGY" if "nova" in lower else "AURELIA"
                if confirm_goal_submit:
                    submitted = self._submit_goal(f"Build website for {brand}", "autonomous_dev_loop", True)
                    ms = submitted.get("milestone") or {}
                    return (
                        f"**Autonomous Development Loop Initiated**\n\n"
                        f"Submitted approved milestone `{ms.get('milestone_id')}` for **{brand}** "
                        f"with {len(ms.get('subtasks', []))} bounded subtasks:\n"
                        "- 1. Requirements\n- 2. Implementation (<=1 AI call)\n- 3. Isolated Testing & Sandbox\n- 4. Browser QA & Responsive Screenshots\n- 5. Evidence Manifest\n- 6. Review & 3-Beep Alert\n\n"
                        f"Resident supervisor is now executing in background without further prompts.",
                        "deterministic_goal_submitted",
                        0,
                        {"submitted_milestone_id": ms.get("milestone_id"), "goal_key": "autonomous_dev_loop"},
                    )
                return (
                    f"**Autonomous Development Mission Proposal — {brand}**\n\n"
                    "Ready to execute 6-step bounded autonomous development pipeline:\n"
                    "1. **Requirements**: Persist typed brand invariants and UX specifications\n"
                    "2. **Implementation**: Generate semantic HTML5, CSS Grid/Flexbox, and JS via AI worker ($0.00 spend)\n"
                    "3. **Isolated Testing**: Static security/a11y validation, deterministic repairs, Win32 AppContainer\n"
                    "4. **Browser QA**: Loopback preview server, responsive screenshots (Desktop, Tablet, Mobile)\n"
                    "5. **Evidence**: File hashes, $0.00 model receipts, and delivery report\n"
                    "6. **Review**: Finalize PREVIEW_READY state and trigger 3-beep audible alert\n\n"
                    "One-click founder confirmation is required before queuing. Click 'Confirm & Queue Goal' below.",
                    "deterministic_goal_preview",
                    0,
                    {
                        "requires_confirmation": True,
                        "suggested_goal": {
                            "goal_text": f"Build website for {brand}",
                            "goal_key": "autonomous_dev_loop",
                            "title": f"Autonomous Website Build — {brand}",
                            "allowed_target_files": ["data/site_builds/"],
                        },
                    },
                )
            if latest:
                top = latest[0]
                return (
                    f"**MILO Autonomous Website Builder**\n\n"
                    f"- **Brand:** {top.brand_name}\n"
                    f"- **Status:** {top.status}\n"
                    f"- **Staged Files:** {len(top.files)} files staged in AppContainer sandbox\n"
                    f"- **Preview URL:** {top.preview_url or 'Offline'}\n"
                    f"- **Screenshots:** {', '.join(top.screenshots) if top.screenshots else 'None'}\n\n"
                    f"To generate a new version, click 'Generate Fashion Website' on the Mission Control home card or ask 'Build website for Nova Horology'.",
                    "deterministic_site_info",
                    0,
                    {"site_id": top.site_id, "preview_url": top.preview_url},
                )

        # 2b. Unified natural-language objective intake & intelligent capability routing
        if re.search(r"\b(deploy|launch|portal|radar|research portal|remind|prioritize|objective|deadline)\b", lower) or re.search(r"\b(p[0-3]|#\w+|by \d{4}-\d{2}-\d{2})\b", lower):
            try:
                from ..router.capability_router import CapabilityRouter, CapabilityType
                plan = CapabilityRouter.route_objective(cleaned)

                if confirm_goal_submit:
                    from ..assistant.vertical_slice_coordinator import IntegratedVerticalSliceCoordinator
                    coord = IntegratedVerticalSliceCoordinator(self.ws)
                    res = coord.execute_vertical_slice(cleaned, source_label="control_room_chat")
                    return (
                        f"**MILO Unified Execution Completed — {res.brand_name}**\n\n"
                        f"- **Objective ID:** `{res.objective_id}`\n"
                        f"- **Task ID:** `{res.task_id}` (`{res.model_routing_tier}`)\n"
                        f"- **Industry Spec:** `{res.industry}`\n"
                        f"- **Deliverable Directory:** `{res.dist_dir}`\n"
                        f"- **Real Browser QA:** {len(res.viewports_verified)} viewports verified ({', '.join(res.viewports_verified)})\n"
                        f"- **Screenshots:** Desktop ({res.screenshot_sizes.get('desktop', 0):,} B), Tablet ({res.screenshot_sizes.get('tablet', 0):,} B), Mobile ({res.screenshot_sizes.get('mobile', 0):,} B)\n"
                        f"- **Scheduled Reminders:** {res.scheduled_reminders_dispatched} dispatched to delivery history\n"
                        f"- **Anti-Promotion Gate:** `founder_approved: {res.founder_approved}` (Staged for review)\n"
                        f"- **Campaign Status:** `{res.campaign_ledger_status}` (Ledger updated)\n"
                        f"- **Durable Report:** `{res.durable_report_path}`",
                        "deterministic_unified_executed",
                        0,
                        {
                            "objective_id": res.objective_id,
                            "task_id": res.task_id,
                            "site_id": res.site_id,
                            "screenshots": res.screenshots,
                            "campaign_status": res.campaign_ledger_status,
                        },
                    )

                return (
                    f"**MILO Unified Capability Routing Proposal**\n\n"
                    f"Parsed Founder Objective:\n"
                    f"- **Primary Capability:** `{plan.primary_capability.value}`\n"
                    f"- **Secondary Capabilities:** {', '.join(f'`{c.value}`' for c in plan.secondary_capabilities) or 'None'}\n"
                    f"- **Execution Fidelities:** {', '.join(f'`{f.value}`' for f in plan.required_fidelities)}\n"
                    f"- **Routing Reason:** {plan.routing_reason}\n"
                    f"- **Estimated Model Spend:** ${plan.estimated_cost_usd:.2f} (Tier 1 Free-First)\n"
                    f"- **Target Modules:** {', '.join(f'`{m}`' for m in plan.target_modules)}\n\n"
                    "One-click founder confirmation is required before execution. Click 'Confirm & Queue Goal' or confirm via Chat.",
                    "deterministic_unified_proposal",
                    0,
                    {
                        "requires_confirmation": True,
                        "suggested_goal": {
                            "goal_text": cleaned,
                            "goal_key": "unified_vertical_slice",
                            "title": f"Execute Unified Slice — {plan.primary_capability.value}",
                            "plan": plan.to_dict(),
                        },
                    },
                )
            except Exception as ex:
                logger.warning(f"Error in unified capability routing: {ex}")

        # 2c. Conversational goal detection (always deterministic allowlist check)
        try:
            matched_goal = resolve_allowed_goal(cleaned)
        except GoalValidationError:
            matched_goal = None

        if matched_goal is not None:
            if confirm_goal_submit:
                submitted = self._submit_goal(cleaned, matched_goal.goal_key, True)
                ms = submitted.get("milestone") or {}
                return (
                    f"Submitted approved milestone '{ms.get('milestone_id')}' ({matched_goal.title}) "
                    f"with {len(ms.get('subtasks', []))} bounded subtask(s). Current state: {ms.get('state')}. "
                    "Background supervision will progress permitted deterministic steps and pause at the approval gate.",
                    "deterministic_goal_submitted",
                    0,
                    {"submitted_milestone_id": ms.get("milestone_id"), "goal_key": matched_goal.goal_key},
                )
            return (
                f"Matched allowlisted self-development goal '{matched_goal.goal_key}' targeting: "
                f"{', '.join(matched_goal.allowed_target_files)}.\n"
                "Confirmation is required before queuing any work. Click 'Confirm & Queue Goal' below or submit via Goal Intake.",
                "deterministic_goal_preview",
                0,
                {
                    "requires_confirmation": True,
                    "suggested_goal": {
                        "goal_text": cleaned,
                        "goal_key": matched_goal.goal_key,
                        "title": matched_goal.title,
                        "allowed_target_files": list(matched_goal.allowed_target_files),
                    },
                },
            )

        # 2b. Deterministic mission briefing query
        if re.search(r"\b(briefing|mission briefing|daily briefing)\b", lower) or lower.startswith("/briefing"):
            from ..briefing.mission_briefing import BriefingManager
            mgr = BriefingManager(workspace_root=self.ws)
            b = mgr.get_latest_briefing()
            if b is None or any(w in lower for w in ("new", "generate", "fresh", "update", "run")):
                b = mgr.generate_briefing(generation_type="ON_DEMAND", force=True)
            return (
                b.narrative,
                "deterministic_briefing",
                0,
                {"briefing_id": b.briefing_id, "generation_type": b.generation_type},
            )

        # 3. Deterministic autonomy & capability transparency queries
        if re.search(r"\b(autonomy|capability|capabilities|boundaries|boundary|what can you|help)\b", lower):
            return (
                "Autonomy & Capability Boundaries:\n"
                "- Autonomous Background Supervisor: Executes founder-approved allowlisted workflows (read-only audits, deterministic checks, bounded test suites, isolated patch preview staging) and pauses automatically at approval gates.\n"
                "- Antigravity IDE Engineering: Source edits for MILO Control Room UI/backend are authored by Antigravity IDE, not unreviewed self-rewriting.\n"
                "- Approval-Gated & Unapplied: Code proposals remain unapplied until you approve them in Approvals.\n"
                "- Not Yet Supported: Arbitrary shell execution, modifying E:\\MILO production, unverified OS sandbox test execution on Windows 11 Home, and external live business/companion integrations.",
                "deterministic_autonomy",
                0,
                {"supported": True},
            )

        # 4. Deterministic approval / M4 proposal / blocker queries
        if any(k in lower for k in ("approval", "approve", "reject", "proposal", "m4", "get_stats", "blocked", "blocker", "pending", "decision", "review")):
            act_props = [p for p in pending_props if "DEMO" not in str(p.get("proposal_id") or "").upper()]
            demo_props = [p for p in pending_props if "DEMO" in str(p.get("proposal_id") or "").upper()]
            gates = snapshot.get("pending_subtask_gates", [])
            prop_lines = [
                f"- **{p.get('title') or p['proposal_id']}** (`{p['proposal_id']}`) — touches {', '.join(f'`{t}`' for t in (p.get('target_files') or ['read-only']))}"
                for p in act_props
            ] or ["- No actionable code proposals currently pending."]
            if demo_props:
                prop_lines.append(f"- Plus {len(demo_props)} historical demo entry/entries preserved in Approvals.")
            return (
                f"You currently have **{len(act_props)} actionable proposal(s)** and **{len(gates)} milestone gate(s)** waiting for sign-off:\n\n"
                + "\n".join(prop_lines)
                + "\n\n**Why it is paused at the gate:**\n"
                "- Modifying files requires explicit founder confirmation (`Approve` / `Reject`) in Approvals.\n"
                "- Running generated tests under unreviewed model code stays blocked (`SKIPPED_NO_OS_ISOLATION` — no container/VM sandbox on Windows 11 Home).",
                "deterministic_approvals",
                0,
                {"pending_proposals_count": len(pending_props), "actionable_proposals_count": len(act_props)},
            )

        # 5. Deterministic summary / recent tasks / results queries
        if any(k in lower for k in ("summary", "task", "milestone", "recent", "result", "progress", "history", "accomplish")):
            sdata = self._get_summary(None)
            comp = ", ".join(sdata.get("completed_autonomously") or ["none recorded"])
            blk = ", ".join(sdata.get("remains_blocked") or ["none"])
            recent_lines = [
                f"- `{r.get('task_id')}` · {'verified' if r.get('success') else 'failed'} · {r.get('total_tokens', 0)} tok"
                for r in recent[:4]
            ] or ["- No recent executions recorded."]
            return (
                f"**Latest self-development mission:** `{sdata.get('milestone_id') or 'none'}` (`{sdata.get('milestone_state') or '-'}`)\n\n"
                f"- **Completed without intervention:** {comp}\n"
                f"- **Still gated:** {blk}\n"
                f"- **Next founder decision:** {sdata.get('decision_required')} (`{sdata.get('proposal_id') or 'none'}`)\n\n"
                "**Recent execution ledger:**\n" + "\n".join(recent_lines),
                "deterministic_summary",
                0,
                {"milestone_id": sdata.get("milestone_id")},
            )

        # 6. Deterministic status / doing / health / quota queries
        if re.search(
            r"\b(status|doing|health|runner|quota|pause|paused|stop|stopped|idle|working|alive|hello|hi|hey)\b",
            lower,
        ):
            runner_state = health.get("state", "STOPPED")
            active_ms = health.get("active_milestone_id")
            mem_mb = health.get("working_set_mb")
            mem_str = f"{mem_mb} MB" if mem_mb is not None else "n/a"
            mode = snapshot.get("economy_mode", "UNKNOWN")
            act_props = [p for p in pending_props if "DEMO" not in str(p.get("proposal_id") or "").upper()]
            paused_flag = bool(ctrl.get("paused"))
            stopped_flag = bool(ctrl.get("stopped_by_founder"))
            mood = (
                "stopped cleanly at your request"
                if stopped_flag
                else "paused cleanly"
                if paused_flag
                else "running quietly in the background (0 idle tokens)"
                if runner_state == "IDLE"
                else f"currently {runner_state.lower()}"
            )
            return (
                f"Hey Daksh — MILO's background supervisor is **{mood}**.\n\n"
                f"- **Active mission:** {active_ms or 'None executing right now'}\n"
                f"- **Actionable approvals:** {len(act_props)} proposal(s) & {len(snapshot.get('pending_subtask_gates', []))} subtask gate(s)\n"
                f"- **Milestones recorded:** {counts.get('COMPLETED', 0)} completed, {counts.get('AWAITING_APPROVAL', 0)} awaiting sign-off\n"
                f"- **Runtime & quota:** PID `{health.get('pid') or '-'}` · `{mem_str}` · `{mode}` · Unresolved alerts: {snapshot.get('unresolved_notifications', 0)}",
                "deterministic_status",
                0,
                {"runner_state": runner_state},
            )

        # 6. Optional user-initiated read-only AI conversation (only when allow_ai=True & quota permits)
        if allow_ai and self._ai_responder is not None:
            if snapshot.get("economy_mode") == EconomyMode.PAUSED_QUOTA.value or bool(ctrl.get("paused")):
                return (
                    "AI chat is paused cleanly because quota economy is PAUSED_QUOTA or supervisor pause is active. "
                    "Deterministic status, mission, and approval queries remain available at zero token cost.",
                    "quota_paused",
                    0,
                    {"supported": True, "quota_blocked": True},
                )
            try:
                ai_res = self._ai_responder(cleaned, snapshot)
                return (
                    str(ai_res.get("text") or ai_res.get("reply") or "No response returned."),
                    "ai_read_only",
                    int(ai_res.get("tokens_used", 0)),
                    dict(ai_res.get("metadata") or {}),
                )
            except QuotaExhaustedPauseError as q_err:
                return (f"AI responder paused due to quota guard: {q_err}", "quota_paused", 0, {})
            except Exception as ex:
                return (f"Read-only AI reply unavailable right now: {ex}", "ai_error", 0, {})

        # 7. Honest explanation when request is outside supported deterministic/chat capabilities
        return (
            "That request is outside MILO Control Room V1's supported deterministic actions (or AI chat toggle is off). "
            "Try asking: 'What is MILO doing?', 'Summarize recent tasks', 'Explain pending approvals', "
            "or propose the allowlisted goal: \"Add a safe statistics method to MILO's memory index.\"",
            "unsupported_capability",
            0,
            {"supported": False},
        )
