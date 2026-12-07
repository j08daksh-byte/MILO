"""Read-only executive snapshot of existing local business records.

Records are self-reported local evidence, not proof of revenue, signed contracts,
external activity, or market demand. No new ledger, financial estimates or writes.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from ..antigravity import sanitize_text
from ..paths import assert_dev_path_contained, is_production_root
from ..security.local_credential_store import detect_secret_in_text

_MAX_BYTES = 2_000_000
_STORES = {
    "clients": ("clients.json", "client_id"),
    "projects": ("projects.json", "project_id"),
    "proposals": ("proposals.json", "proposal_id"),
    "campaigns": ("campaigns.json", "campaign_id"),
}
_CLIENT_STATES = {"PROSPECT", "ACTIVE", "COMPLETED", "INACTIVE"}
_PROJECT_STATES = {"SCOPED", "IN_PROGRESS", "DELIVERED"}
_PROPOSAL_STATES = {"DRAFT", "PENDING_FOUNDER_APPROVAL", "APPROVED", "REJECTED"}


def _read_records(root: Path, name: str, id_key: str) -> tuple[str, list[dict[str, Any]]]:
    try:
        path = assert_dev_path_contained(root / "data" / "business" / name, root)
        if not path.exists():
            return "MISSING", []
        if not path.is_file():
            return "UNREADABLE", []
        with path.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return "OVERSIZED", []
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return "INVALID", []
        if any(not isinstance(v, dict) or v.get(id_key) != k for k, v in data.items()):
            return "INVALID", []
        return ("AVAILABLE" if data else "EMPTY"), list(data.values())
    except (OSError, ValueError, TypeError):
        return "UNREADABLE", []


def _label(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return "(unnamed)"
    if detect_secret_in_text(value):
        return "[REDACTED]"
    return sanitize_text(" ".join(value.split()))[:160]


def _status(record: dict[str, Any], key: str, allowed: set[str]) -> str:
    value = record.get(key)
    return value if isinstance(value, str) and value in allowed else "UNKNOWN"


def build_executive_snapshot(workspace_root: Path) -> dict[str, Any]:
    root = Path(workspace_root).resolve()
    if is_production_root(root):
        raise PermissionError("Executive snapshot requires a DEV workspace.")
    states: dict[str, str] = {}
    stores: dict[str, list[dict[str, Any]]] = {}
    for key, (filename, id_key) in _STORES.items():
        states[key], stores[key] = _read_records(root, filename, id_key)

    counts = {
        key: len(records) if states[key] in {"AVAILABLE", "EMPTY"} else None
        for key, records in stores.items()
    }
    clients = Counter(_status(r, "status", _CLIENT_STATES) for r in stores["clients"])
    projects = Counter(_status(r, "status", _PROJECT_STATES) for r in stores["projects"])
    proposals = Counter(_status(r, "approval_status", _PROPOSAL_STATES) for r in stores["proposals"])
    pending = []
    inconsistent = 0
    for record in stores["proposals"]:
        status = _status(record, "approval_status", _PROPOSAL_STATES)
        approved = record.get("founder_approved")
        consistent = type(approved) is bool and (
            (status == "APPROVED" and approved) or
            (status in {"DRAFT", "PENDING_FOUNDER_APPROVAL", "REJECTED"} and not approved)
        )
        if not consistent:
            inconsistent += 1
        elif status == "PENDING_FOUNDER_APPROVAL":
            pending.append({
                "id": _label(record["proposal_id"]),
                "title": _label(record.get("title")),
            })
    pending.sort(key=lambda p: p["id"])
    known_clients = {r["client_id"] for r in stores["clients"]}
    linked = states["clients"] in {"AVAILABLE", "EMPTY"}
    unlinked = {
        key: sum(
            not isinstance(r.get("client_id"), str) or r["client_id"] not in known_clients
            for r in stores[key]
        ) if linked and states[key] in {"AVAILABLE", "EMPTY"} else None
        for key in ("projects", "proposals")
    }
    return {
        "source_states": states,
        "counts": counts,
        "client_status_counts": dict(clients),
        "project_status_counts": dict(projects),
        "proposal_status_counts": dict(proposals),
        "pending_review": pending[:8],
        "pending_review_count": len(pending) if counts["proposals"] is not None else None,
        "inconsistent_proposals": inconsistent if counts["proposals"] is not None else None,
        "unlinked_records": unlinked,
        "coo_execution": __import__("core.business.coo_executor", fromlist=["COOProjectExecutor"]).COOProjectExecutor(Path(workspace_root)).get_summary(),
    }


def format_executive_snapshot(report: dict[str, Any]) -> str:
    lines = [
        "**MILO executive business review**",
        "Local business records only; no external account or payment verification.",
        "",
        "**Operating position**",
    ]
    for key, count in report["counts"].items():
        state = report["source_states"][key]
        lines.append(f"- {key.title()}: {count if count is not None else 'unknown'} ({state}).")
    for label, key in (
        ("Client stages", "client_status_counts"),
        ("Project stages", "project_status_counts"),
        ("Proposal stages", "proposal_status_counts"),
    ):
        groups = report[key]
        if groups:
            lines.append(f"- {label}: " + ", ".join(f"{k}={v}" for k, v in sorted(groups.items())))
    lines.extend(["", "**Founder decisions**"])
    pending = report["pending_review_count"]
    if pending is None:
        lines.append("- Pending proposal count unknown; source unavailable.")
    else:
        lines.append(f"- {pending} locally recorded proposals awaiting review.")
        for item in report["pending_review"]:
            lines.append(f"  - {item['id']}: {item['title']}")
        if pending > len(report["pending_review"]):
            lines.append(f"  - {pending - len(report['pending_review'])} more.")
    if report["inconsistent_proposals"]:
        lines.append(f"- {report['inconsistent_proposals']} proposal approval inconsistencies require review.")
    for key, count in report["unlinked_records"].items():
        if count:
            lines.append(f"- {count} {key} lack a matching local client.")
    lines.extend([
        "", "**CFO evidence boundary**",
        "- Actual revenue, cash receipts, expenses, profit and runway: not verified by these stores.",
        "- Draft pricing and contract values are not collected revenue.",
        "", "**Next actions**",
    ])
    unavailable = [key for key, count in report["counts"].items() if count is None]
    if unavailable:
        lines.append("- Establish or repair missing/unreadable local records: " + ", ".join(unavailable) + ".")
    if pending:
        lines.append("- Review pending proposal scope and pricing before approving any commitment.")
    if report["inconsistent_proposals"] or any(report["unlinked_records"].values()):
        lines.append("- Reconcile inconsistent approval states and client links.")
    lines.append("- Supply verified income and expense evidence before making financial conclusions.")
    return "\n".join(lines)
