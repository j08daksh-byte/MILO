"""MILO Consolidated Local DEV Operator CLI Entrypoint."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MILO Local DEV Operator Entrypoint")
    parser.add_argument("--workspace", required=True, help="Path to isolated DEV workspace")
    parser.add_argument("--message", default="", help="Natural-language operator instruction")
    parser.add_argument("--confirm", action="store_true", help="Confirm previewed reversible action")
    parser.add_argument("--resume-task-id", default="", help="Inspect/resume a previously recorded operator task")
    args = parser.parse_args(argv)

    ws = Path(args.workspace).resolve()
    repo_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo_root))

    from core.control_room.chat_service import MiloChatService

    if args.resume_task_id:
        tpath = ws / "data" / "control_room" / "operator_tasks.json"
        if not tpath.exists():
            print(json.dumps({"status": "NOT_FOUND", "task_id": args.resume_task_id}))
            return 1
        data = json.loads(tpath.read_text(encoding="utf-8"))
        rec = (data.get("tasks") or {}).get(args.resume_task_id)
        if not rec:
            print(json.dumps({"status": "NOT_FOUND", "task_id": args.resume_task_id}))
            return 1
        print(json.dumps({"status": "RESUMED_STATE", "task": rec}, indent=2))
        return 0

    if not args.message.strip():
        parser.error("--message is required unless --resume-task-id is provided")

    svc = MiloChatService(
        workspace_root=ws,
        state_provider=lambda: {
            "runner_health": {"state": "IDLE"},
            "runner_control": {},
            "milestones_by_state": {},
            "pending_proposals": [],
            "recent_activity": [],
            "economy_mode": "NORMAL",
        },
        summary_provider=lambda _ms=None: {},
        goal_submitter=lambda *_a, **_kw: {},
    )
    res = svc.handle_user_message(args.message, confirm_goal_submit=args.confirm)
    print(json.dumps(res["assistant_message"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
