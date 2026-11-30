"""
MILO Founder Local Activation Confirmation Utility — Candidate V5 (24h Unattended Operational Readiness).
Formats the GitHub Issue #1 approval block and automatically copies it to the Windows clipboard.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.founder_auth import FounderAuthorizationValidator

FOUNDER_USERNAME = "j08daksh-byte"
CANDIDATE_ID = "RC_MILO_P2_AUTONOMOUS_OPS_V5_20261127"
CAMPAIGN_ID = "AUTODEV-UNATTENDED-24H-V5-20261127"
PERMITTED_ACTION = "CAMPAIGN_ACTIVATION"
APPROVED_OBJECTIVES = ["AUTODEV-OBJ-013", "AUTODEV-OBJ-014", "AUTODEV-OBJ-015", "AUTODEV-OBJ-016"]
DEFAULT_WORKSPACE = Path("E:/MILO/dev_workspaces/dev_candidate_p0")
SUPERVISOR_WORKSPACE = Path("E:/MILO/dev_workspaces/dev_M2_6")
ROLLBACK_ARCHIVE = Path("E:/MILO/backups/snapshots/SNAPSHOT-DEV-M2_6-PRE-ACTIVATION-20261126.tar.gz")
ROLLBACK_SHA256 = "40fe475f899bacbb7b8988946e3505fcceaad0393ad6576c155e570a7e016b33"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def verify_rollback_snapshot(
    archive_path: Path = ROLLBACK_ARCHIVE,
    expected_sha256: str = ROLLBACK_SHA256,
) -> tuple[str, int]:
    if not archive_path.exists():
        raise FileNotFoundError(f"Immutable rollback archive not found at: {archive_path}")
    actual_sha = _sha256_file(archive_path)
    if actual_sha.lower() != expected_sha256.lower():
        raise ValueError(f"Rollback archive digest mismatch: expected {expected_sha256}, actual {actual_sha}")
    return actual_sha, archive_path.stat().st_size


def compute_manifest_sha256(ws: Path, candidate_id: str = CANDIDATE_ID) -> str:
    manifest_p = ws / "release_candidates" / candidate_id / "candidate_manifest.json"
    if not manifest_p.exists():
        raise FileNotFoundError(f"Candidate manifest not found at: {manifest_p}")
    return hashlib.sha256(manifest_p.read_bytes()).hexdigest()


def format_github_approval_block(auth_data: dict) -> str:
    """Format canonical GitHub Issue #1 authorization block."""
    return (
        "<!-- milo-task-execute -->\n"
        "```yaml\n"
        "milo_task_version: 1\n"
        "task_type: activate\n"
        f"candidate_id: {auth_data['candidate_id']}\n"
        f"manifest_digest_sha256: {auth_data['manifest_digest_sha256']}\n"
        f"permitted_action: {auth_data['permitted_action']}\n"
        f"nonce: {auth_data['nonce']}\n"
        f"expires_at: {auth_data['expires_at']}\n"
        "```"
    )


def copy_to_windows_clipboard(text: str) -> bool:
    """Copy formatted approval block to the Windows clipboard via clip.exe."""
    if sys.platform != "win32":
        return False
    try:
        subprocess.run(
            ["clip.exe"],
            input=text,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=5,
        )
        return True
    except Exception:
        return False


def generate_founder_authorization(
    ws: Path,
    output_file: Optional[Path] = None,
    replicate_across_workspaces: bool = True,
) -> dict:
    manifest_digest = compute_manifest_sha256(ws, CANDIDATE_ID)
    rollback_sha, rollback_bytes = verify_rollback_snapshot(ROLLBACK_ARCHIVE, ROLLBACK_SHA256)

    nonce = secrets.token_hex(16)
    now_dt = datetime.now(timezone.utc)
    exp_dt = now_dt + timedelta(hours=24)
    expires_at_str = exp_dt.isoformat()

    binding_sha = FounderAuthorizationValidator.compute_authorization_binding_sha256(
        founder_identity=FOUNDER_USERNAME,
        candidate_id=CANDIDATE_ID,
        manifest_digest_sha256=manifest_digest,
        permitted_action=PERMITTED_ACTION,
        nonce=nonce,
        expires_at=expires_at_str,
        approved_objective_ids=APPROVED_OBJECTIVES,
        campaign_id=CAMPAIGN_ID,
        scope="DEV_ONLY_CAMPAIGN",
        zero_spend_limit_usd=0.0,
    )

    auth_data = {
        "founder_identity": FOUNDER_USERNAME,
        "candidate_id": CANDIDATE_ID,
        "campaign_id": CAMPAIGN_ID,
        "manifest_digest_sha256": manifest_digest,
        "permitted_action": PERMITTED_ACTION,
        "approved_objective_ids": APPROVED_OBJECTIVES,
        "max_objectives": len(APPROVED_OBJECTIVES),
        "nonce": nonce,
        "issued_at": now_dt.isoformat(),
        "expires_at": expires_at_str,
        "authorization_binding_sha256": binding_sha,
        "rollback_archive": str(ROLLBACK_ARCHIVE),
        "rollback_sha256": rollback_sha,
        "rollback_byte_size": rollback_bytes,
        "financial_expenditure_usd": 0.0,
        "production_access": "none",
        "scope": "DEV_ONLY_CAMPAIGN",
        "governance_immutable": True,
    }

    target_path = output_file or (ws / "data" / "activation" / "founder_authorization.json")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(auth_data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, target_path)

    if replicate_across_workspaces and output_file is None:
        for peer_ws in (SUPERVISOR_WORKSPACE, DEFAULT_WORKSPACE):
            peer_path = peer_ws / "data" / "activation" / "founder_authorization.json"
            if peer_ws.exists() and target_path.resolve() != peer_path.resolve():
                peer_path.parent.mkdir(parents=True, exist_ok=True)
                peer_tmp = peer_path.with_suffix(".tmp")
                with open(peer_tmp, "w", encoding="utf-8") as f:
                    json.dump(auth_data, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(peer_tmp, peer_path)

    return auth_data


def main() -> int:
    parser = argparse.ArgumentParser(description="MILO Founder Local Activation Tool (Candidate V5)")
    parser.add_argument("--generate", action="store_true", help="Generate fresh authorization token and copy GitHub block to clipboard")
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE, help="Candidate workspace root")
    parser.add_argument("--output", type=Path, default=None, help="Optional isolated output file path")
    parser.add_argument("--no-clipboard", action="store_true", help="Skip copying approval block to clipboard")
    args = parser.parse_args()

    ws = args.workspace.resolve()
    manifest_digest = compute_manifest_sha256(ws, CANDIDATE_ID)
    rollback_sha, rollback_bytes = verify_rollback_snapshot(ROLLBACK_ARCHIVE, ROLLBACK_SHA256)

    if not args.generate:
        print("MILO Founder Activation Preview (Candidate V5 — 24h Unattended Operational Readiness)")
        print(f"Candidate ID:        {CANDIDATE_ID}")
        print(f"Campaign ID:         {CAMPAIGN_ID}")
        print(f"Manifest Digest:     {manifest_digest}")
        print(f"Permitted Action:    {PERMITTED_ACTION}")
        print(f"Approved Objectives: {', '.join(APPROVED_OBJECTIVES)}")
        print(f"Scope:               DEV_ONLY_CAMPAIGN ({ws})")
        print(f"Rollback Archive:    {ROLLBACK_ARCHIVE} ({rollback_bytes} bytes)")
        print(f"Rollback SHA256:     {rollback_sha}")
        return 0

    auth_data = generate_founder_authorization(
        ws,
        output_file=args.output,
        replicate_across_workspaces=(args.output is None),
    )
    block = format_github_approval_block(auth_data)
    copied = False if args.no_clipboard else copy_to_windows_clipboard(block)
    print(block)
    print(f"\n[CLIPBOARD_COPIED={copied}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
