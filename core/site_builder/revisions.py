"""
MILO Core Site Builder — Versioned Artifacts & Revision History Manager.

Manages versioned deliverables, change tracking, and rollbacks for websites:
1. Versioned snapshots: dist/ -> revisions/v1/, revisions/v2/, ...
2. Structured changelog and file diff recording in `revisions.json`.
3. Bounded iterative revision generation from user feedback.
"""

from __future__ import annotations

import difflib
import json
import logging
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("milo.site_builder.revisions")


@dataclass
class RevisionEntry:
    revision_number: int
    created_at: str
    prompt_or_feedback: str
    files_changed: List[str]
    diff_summary: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RevisionEntry":
        return cls(**data)


class SiteRevisionManager:
    """Manages versioned releases and tracks revision history for a website build."""

    def __init__(self, site_root: Path):
        self.site_root = Path(site_root).resolve()
        self.revisions_dir = self.site_root / "revisions"
        self.manifest_file = self.site_root / "revisions.json"
        self.revisions_dir.mkdir(parents=True, exist_ok=True)
        self.history: List[RevisionEntry] = self._load_history()

    def _load_history(self) -> List[RevisionEntry]:
        if not self.manifest_file.exists():
            return []
        try:
            with open(self.manifest_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return [RevisionEntry.from_dict(d) for d in data.get("revisions", [])]
        except Exception as e:
            logger.warning(f"Error loading revision manifest from {self.manifest_file}: {e}")
            return []

    def _save_history(self) -> None:
        payload = {
            "site_id": self.site_root.name,
            "total_revisions": len(self.history),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "revisions": [r.to_dict() for r in self.history],
        }
        with open(self.manifest_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    def snapshot_revision(
        self,
        current_dist_dir: Path,
        feedback_or_prompt: str,
        previous_dist_dir: Optional[Path] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> RevisionEntry:
        """
        Creates a versioned snapshot of the current dist directory and computes file diffs.
        """
        rev_num = len(self.history) + 1
        snapshot_dest = self.revisions_dir / f"v{rev_num}"
        snapshot_dest.mkdir(parents=True, exist_ok=True)

        # Copy current files into snapshot directory
        files_changed: List[str] = []
        diff_summary: Dict[str, str] = {}

        for item in current_dist_dir.iterdir():
            if item.is_file():
                dest_file = snapshot_dest / item.name
                shutil.copy2(item, dest_file)
                files_changed.append(item.name)

                # Compute unified diff if previous dist is available
                if previous_dist_dir and (previous_dist_dir / item.name).exists():
                    prev_text = (previous_dist_dir / item.name).read_text(encoding="utf-8", errors="ignore").splitlines()
                    curr_text = item.read_text(encoding="utf-8", errors="ignore").splitlines()
                    diff = list(difflib.unified_diff(prev_text, curr_text, lineterm="", n=2))
                    if diff:
                        diff_summary[item.name] = "\n".join(diff[:25])  # Cap at first 25 diff lines

        entry = RevisionEntry(
            revision_number=rev_num,
            created_at=datetime.now(timezone.utc).isoformat(),
            prompt_or_feedback=feedback_or_prompt,
            files_changed=files_changed,
            diff_summary=diff_summary,
            metadata=metadata or {},
        )

        self.history.append(entry)
        self._save_history()
        logger.info(f"Recorded revision v{rev_num} for '{self.site_root.name}' ({len(files_changed)} files snapshot).")
        return entry

    def get_latest_revision(self) -> Optional[RevisionEntry]:
        return self.history[-1] if self.history else None
