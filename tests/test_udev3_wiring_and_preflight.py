from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.coordinator import MiloCoordinator
from core.economy.quota_recovery_controller import QuotaRecoveryController
from core.self_dev.github_inbox import GitHubInboxManager, GitHubTaskRequest
from core.self_dev.goal_intake import AllowedDevGoalTemplate, build_dev_goal_milestone


def test_scoped_dispatch_preflight_on_real_briefing_and_chat_sources(tmp_path: Path) -> None:
    (tmp_path / "core" / "assistant").mkdir(parents=True, exist_ok=True)
    (tmp_path / "core" / "control_room").mkdir(parents=True, exist_ok=True)
    (tmp_path / "core" / "assistant" / "executive_briefing.py").write_text(
        (DEV_ROOT / "core" / "assistant" / "executive_briefing.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (tmp_path / "core" / "control_room" / "chat_service.py").write_text(
        (DEV_ROOT / "core" / "control_room" / "chat_service.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    coord = MiloCoordinator(workspace_root=str(tmp_path))

    for gid, target in (
        ("briefing_digest_connect", "core/assistant/executive_briefing.py"),
        ("chat_integrated_digest", "core/control_room/chat_service.py"),
    ):
        tmpl = AllowedDevGoalTemplate(
            goal_key=gid,
            title=f"Scoped task {gid}",
            description="Add read-only deterministic helper method.",
            allowed_target_files=(target,),
            required_keywords=(("helper",),),
        )
        ms = build_dev_goal_milestone(
            goal_text=f"Scoped task {gid}",
            workspace_root=str(tmp_path),
            approved=True,
            milestone_id=f"MS-SCOPED-{gid.upper()}",
            scoped_template=tmpl,
        )
        step2 = next(s for s in ms.subtasks if s.subtask_id == "STEP-2-PROPOSE")
        # Trusted structured action has NO source context yet; full validate_safety passes,
        # and dispatch_durable_worker appends hash-bound source ONLY after validation.
        assert "Approved Target Source & Baseline Digests:" not in step2.objective
        rec, _job = coord.dispatch_durable_worker(
            task_id=f"PREFLIGHT-{gid}",
            prompt=step2.objective,
            milestone_id=ms.milestone_id,
            subtask_id=step2.subtask_id,
            target_paths=step2.target_files,
            worker_cmd=["python", "-c", "print('ok')"],
            load_scoped_source_for_targets=True,
        )
        assert "Approved Target Source & Baseline Digests:" in rec.prompt
        assert "baseline_sha256=" in rec.prompt


def test_poll_and_execute_once_auto_finalizes_and_respects_recoverable_cooldown(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "github_inbox.json").write_text(
        json.dumps({"repository": "j08daksh-byte/MILO", "issue_number": 2, "authorized_users": ["j08daksh-byte"]}),
        encoding="utf-8",
    )
    (tmp_path / "config" / "remote_pilot_authorization.json").write_text(
        json.dumps({
            "authorization_id": "CAMP-AUTO-FIN-1",
            "scoped_tasks": {"T-FINAL-1": {"goal_key": "chat_integrated_digest"}},
        }),
        encoding="utf-8",
    )

    class _FakeClient:
        def __init__(self) -> None:
            self.comments = [{
                "id": 9001,
                "user": {"login": "j08daksh-byte"},
                "created_at": "2026-12-07T07:00:00Z",
                "body": "[MILO-TASK]\n```json\n{\"task_id\": \"T-FINAL-1\", \"task_type\": \"status\"}\n```",
            }]

        def list_issues(self, *_a, **_kw):
            return [{"number": 2, "title": "[MILO-TASK] Remote", "user": {"login": "j08daksh-byte"}}]

        def list_comments(self, *_a, **_kw):
            return list(self.comments)

        def post_comment(self, *_a, **_kw):
            return {"id": 9002}

    mgr = GitHubInboxManager(workspace_root=str(tmp_path), client=_FakeClient())
    # 1. Recoverable quota checkpoint pending -> nonterminal, silent (campaign_finalization is None)
    qrc = QuotaRecoveryController(storage_path=str(mgr.quota_recovery_path))
    qrc.checkpoint_on_exhaustion(
        task_id="T-WAIT-1",
        provider="antigravity",
        model="gemini-4-hydrogen-low",
        state_snapshot={"task_id": "T-WAIT-1"},
        retry_after_seconds=300.0,
    )
    res_cool = mgr.poll_and_execute_once()
    assert len(res_cool["executed"]) == 1
    assert res_cool["campaign_finalization"] is None

    # 2. Clear recoverable checkpoint in a clean terminal workspace -> automatic terminal finalization
    ws2 = tmp_path / "term"
    (ws2 / "config").mkdir(parents=True, exist_ok=True)
    (ws2 / "config" / "github_inbox.json").write_text(
        json.dumps({"repository": "j08daksh-byte/MILO", "issue_number": 2, "authorized_users": ["j08daksh-byte"]}),
        encoding="utf-8",
    )
    (ws2 / "config" / "remote_pilot_authorization.json").write_text(
        json.dumps({
            "authorization_id": "CAMP-AUTO-FIN-2",
            "scoped_tasks": {"GH-ISSUE-2-ROOT": {"goal_key": "chat_integrated_digest"}},
        }),
        encoding="utf-8",
    )
    mgr2 = GitHubInboxManager(workspace_root=str(ws2), client=_FakeClient())
    res_fin = mgr2.poll_and_execute_once()
    assert res_fin["campaign_finalization"] is not None, res_fin
    assert res_fin["campaign_finalization"]["campaign_id"] == "CAMP-AUTO-FIN-2"
