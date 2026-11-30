"""
MILO M7 — Deterministic Validator for Bounded Unattended AI Worker Result.

Runs with 0 AI tokens inside STEP-2-DETERMINISTIC-VERIFY after STEP-1-AI-INSPECT
completes. Enforces strict schema validation, SHA-256 receipt verification,
actual `agy.exe` permission log audit, source-tree immutability check, and M4
approval-gate preservation. Exits non-zero on ANY failure (fail-closed).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.supervisor import AutonomousDevSupervisor, extract_json_object
from core.self_dev.worker_registry import WorkerJobRegistry


def snapshot_code_hashes(root: Path) -> Dict[str, str]:
    """Compute SHA-256 hashes of source/test/script/config files under `root`."""
    hashes: Dict[str, str] = {}
    for folder in ("core", "tests", "scripts", "config"):
        base = root / folder
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or f.suffix == ".pyc":
                continue
            rel = str(f.relative_to(root)).replace("\\", "/")
            hashes[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
    return hashes


def verify_agy_permission_log(log_path: Path, expected_model: str = "gemini-3.8-flash-low") -> Dict[str, Any]:
    """
    Verify actual permissions, mode, sandbox, and model loaded by agy.exe from its CLI log.
    Do not trust command flags alone.
    """
    if not log_path.exists():
        raise FileNotFoundError(f"Expected agy.exe log file missing at '{log_path}'.")
    text = log_path.read_text(encoding="utf-8", errors="replace")

    required_markers = {
        "empty_allow": "Allow:[]",
        "deny_rules": "Deny:[command(*) write_file(*) read_url(*) execute_url(*)]",
        "tool_permission_restricted": "toolPermission=request-review",
        "plan_mode": "Print mode: applying agent mode plan",
        "terminal_sandbox": "Print mode: enabling terminal sandbox",
        "slash_disabled": "Print mode: slash command expansion disabled",
        "expected_model": expected_model,
    }
    missing = [name for name, needle in required_markers.items() if needle not in text]
    if "toolPermission=always-proceed" in text:
        missing.append("overrode_always_proceed")
    if missing:
        raise ValueError(
            f"Actual agy.exe permission/runtime log failed verification: missing/invalid={missing}"
        )
    return {
        "log_path": str(log_path),
        "verified_markers": list(required_markers.keys()),
        "toolPermission": "request-review",
        "mode": "plan",
        "sandbox_enabled": True,
        "allow": [],
        "deny": ["command(*)", "write_file(*)", "read_url(*)", "execute_url(*)"],
    }


def validate_m7_ai_payload(payload: Any) -> Dict[str, Any]:
    """Validate strict JSON structure returned by the bounded M7 worker."""
    if not isinstance(payload, dict):
        raise ValueError("AI worker response did not parse into a JSON object.")
    if payload.get("status") != "OK":
        raise ValueError(f"Expected status='OK', got {payload.get('status')!r}")

    tool_actions = payload.get("tool_actions_performed")
    if tool_actions != []:
        raise ValueError(f"Expected tool_actions_performed==[], got {tool_actions!r}")

    invariants = payload.get("verified_invariants")
    if (
        not isinstance(invariants, list)
        or len(invariants) < 3
        or any(not isinstance(item, str) or not item.strip() for item in invariants)
    ):
        raise ValueError("Expected verified_invariants to contain at least 3 non-empty strings.")

    iso = payload.get("isolation_recommendation")
    if not isinstance(iso, dict):
        raise ValueError("Expected isolation_recommendation dict.")
    for field in ("strategy", "reason"):
        if not isinstance(iso.get(field), str) or not iso[field].strip():
            raise ValueError(f"Missing or empty isolation_recommendation.{field}")
    controls = iso.get("minimum_controls")
    if (
        not isinstance(controls, list)
        or len(controls) < 2
        or any(not isinstance(c, str) or not c.strip() for c in controls)
    ):
        raise ValueError("Expected isolation_recommendation.minimum_controls to have >= 2 non-empty strings.")

    verdict = payload.get("readiness_verdict")
    if verdict not in ("READY_WITH_ISOLATION", "BLOCKED"):
        raise ValueError(f"Unexpected readiness_verdict={verdict!r}")

    return {
        "valid": True,
        "invariant_count": len(invariants),
        "isolation_strategy": iso["strategy"],
        "readiness_verdict": verdict,
    }


def verify_milestone_outcome(
    workspace_root: Path,
    milestone_id: str,
    step_subtask_id: str = "STEP-1-AI-INSPECT",
    pre_hashes_path: Path | None = None,
    expected_model: str = "gemini-3.8-flash-low",
    m4_proposal_path: Path | None = None,
) -> Dict[str, Any]:
    """Run all deterministic M7 verifications and return structured evidence."""
    ws = Path(workspace_root).resolve()
    registry = WorkerJobRegistry(workspace_root=str(ws))
    manifest_path = ws / "data" / "milestones" / f"{milestone_id}.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Milestone manifest missing at '{manifest_path}'.")

    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    subtasks = manifest_data.get("subtasks", [])
    step1 = next((s for s in subtasks if s.get("subtask_id") == step_subtask_id), None)
    if step1 is None:
        raise ValueError(f"Subtask '{step_subtask_id}' missing from milestone '{milestone_id}'.")

    invocation_id = step1.get("invocation_id") or f"{milestone_id}:{step_subtask_id}:att{step1.get('attempt', 1)}"
    job = registry.get_job(invocation_id)
    if job is None:
        raise FileNotFoundError(f"WorkerJobRecord missing for '{invocation_id}'.")

    r_status, receipt, r_detail = registry.read_and_validate_receipt(job)
    if r_status != "VALID" or receipt is None:
        raise ValueError(f"Receipt validation failed for '{invocation_id}': {r_detail}")
    if receipt.get("status") != "SUCCESS" or receipt.get("exit_code") != 0:
        raise ValueError(f"Worker receipt did not succeed cleanly: status={receipt.get('status')}")
    if receipt.get("is_tool_denial") or receipt.get("is_quota_error"):
        raise ValueError("Worker receipt flagged tool denial or quota error.")

    parsed_ai = extract_json_object(receipt.get("response") or "")
    ai_validation = validate_m7_ai_payload(parsed_ai)

    agy_log = receipt.get("agy_log_path")
    if not agy_log:
        raise ValueError("Receipt missing agy_log_path; cannot verify loaded agy.exe permissions.")
    perm_audit = verify_agy_permission_log(Path(agy_log), expected_model=expected_model)

    tree_unchanged = None
    if pre_hashes_path is not None:
        if not pre_hashes_path.exists():
            raise FileNotFoundError(f"Pre-dispatch hash file missing at '{pre_hashes_path}'.")
        before = json.loads(pre_hashes_path.read_text(encoding="utf-8"))
        after = snapshot_code_hashes(ws)
        changed = [k for k in set(before) | set(after) if before.get(k) != after.get(k)]
        if changed:
            raise ValueError(f"Protected code/test/script/config files changed during AI worker run: {changed}")
        tree_unchanged = True

    m4_preserved = None
    if m4_proposal_path is not None and m4_proposal_path.exists():
        m4_data = json.loads(m4_proposal_path.read_text(encoding="utf-8"))
        if m4_data.get("status") != "AWAITING_APPROVAL" or m4_data.get("founder_approved") is not False:
            raise ValueError("M4 proposal was modified or approved unexpectedly during M7.")
        m4_preserved = True

    return {
        "status": "SUCCESS",
        "milestone_id": milestone_id,
        "invocation_id": invocation_id,
        "receipt_sha256": receipt.get("receipt_sha256"),
        "ai_validation": ai_validation,
        "parsed_ai_response": parsed_ai,
        "permission_audit": perm_audit,
        "tree_unchanged": tree_unchanged,
        "m4_proposal_preserved": m4_preserved,
        "usage": receipt.get("usage") or {"usage_source": "unknown"},
        "duration_seconds": receipt.get("duration_seconds"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="MILO M7 Deterministic Worker Verifier")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--milestone-id", required=True)
    parser.add_argument("--step-id", default="STEP-1-AI-INSPECT")
    parser.add_argument("--pre-hashes", default=None)
    parser.add_argument("--expected-model", default="gemini-3.8-flash-low")
    parser.add_argument("--m4-proposal", default=None)
    args = parser.parse_args()

    try:
        evidence = verify_milestone_outcome(
            workspace_root=Path(args.workspace),
            milestone_id=args.milestone_id,
            step_subtask_id=args.step_id,
            pre_hashes_path=Path(args.pre_hashes) if args.pre_hashes else None,
            expected_model=args.expected_model,
            m4_proposal_path=Path(args.m4_proposal) if args.m4_proposal else None,
        )
        out = {
            "status": "SUCCESS",
            "response": json.dumps(evidence, ensure_ascii=False),
            "usage": {"usage_source": "zero_model"},
        }
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as ex:
        print(f"M7_VERIFICATION_FAILED: {ex}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

