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
    parser.add_argument("--allow-ai", action="store_true", help="Allow bounded zero-cost AI routing if needed")
    parser.add_argument("--credentials-status", action="store_true", help="Show presence-only credential and host inventory")
    parser.add_argument("--evaluate-route", action="store_true", help="Evaluate task-aware model/tool route without calling AI")
    parser.add_argument("--resume-task-id", default="", help="Inspect/resume a previously recorded operator task")
    args = parser.parse_args(argv)

    ws = Path(args.workspace).resolve()
    repo_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo_root))

    from core.control_room.service import ControlRoomService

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

    cr = ControlRoomService(workspace_root=ws)

    if args.credentials_status:
        print(json.dumps(cr.get_credentials_and_routing_status(probe_runtime=True), indent=2))
        return 0

    if not args.message.strip():
        parser.error("--message is required unless --resume-task-id or --credentials-status is provided")

    if args.evaluate_route:
        print(json.dumps(cr.evaluate_route(prompt=args.message, probe_runtime=True), indent=2))
        return 0

    res = cr.chat_service.handle_user_message(
        args.message,
        confirm_goal_submit=args.confirm,
        allow_ai=args.allow_ai,
    )
    print(json.dumps(res["assistant_message"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
