"""
MILO Core Self-Development — Sovereign Founder Approval Gate & Red Lines.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import FounderInstruction, ProposalStatus, SelfDevProposal

logger = logging.getLogger("milo.self_dev.gate")


class RedLineViolationError(Exception):
    """Raised when a proposal violates immutable governance red lines."""
    pass


class GateApprovalError(Exception):
    """Raised when an invalid approval operation is attempted."""
    pass


class FounderApprovalGate:
    """
    Enforces sovereign founder approval gates and immutable governance red lines.
    
    Adheres strictly to Founder Decision 3:
    - Founder facts cannot be silently modified.
    - Core SOUL principles cannot be weakened.
    - Master Project Bible fundamental requirements cannot be silently overridden.
    - All paid expenditure requires explicit founder approval.
    - Approval gates cannot be weakened.
    - Production merges require founder approval.
    - Captures and records new founder instructions preserving source and history.
    """

    IMMUTABLE_FILE_PATTERNS = [
        "memory/USER.md",
        "memory/founder/PROFILE.json",
        "memory/SOUL.md",
        "MILO_MASTER_PROJECT_BIBLE.md",
        "core/self_dev/gate.py",  # Cannot weaken the gate itself
    ]

    def __init__(self, workspace_root: str = r"E:\MILO"):
        self.workspace_root = Path(workspace_root).resolve()
        self.proposals_dir = self.workspace_root / "data" / "proposals"
        self.proposals_dir.mkdir(parents=True, exist_ok=True)
        self.instructions_file = self.workspace_root / "memory" / "founder" / "instructions.json"
        self.instructions_file.parent.mkdir(parents=True, exist_ok=True)

    def _atomic_write(self, path: Path, data: Dict[str, Any]) -> None:
        temp_fd, temp_path = tempfile.mkstemp(dir=path.parent, prefix="gate_tmp_")
        try:
            with open(temp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(temp_path, path)
        except Exception:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise

    def verify_red_lines(self, proposal: SelfDevProposal) -> None:
        """
        Verify that a self-development proposal does not touch immutable governance files
        or weaken approval/spending safeguards.
        """
        for target in proposal.target_files:
            norm_target = target.replace("\\", "/").lstrip("/")
            for immutable in self.IMMUTABLE_FILE_PATTERNS:
                if norm_target == immutable or norm_target.endswith(immutable):
                    raise RedLineViolationError(
                        f"Proposal '{proposal.proposal_id}' violates Governance Red Line: "
                        f"Autonomous modification of '{target}' is strictly forbidden."
                    )

        # Inspect diffs for prohibited keywords (e.g. attempting to bypass gate)
        for path_key, diff_text in proposal.diffs.items():
            if "founder_approved = True" in diff_text and "gate" in path_key:
                raise RedLineViolationError(
                    f"Proposal '{proposal.proposal_id}' attempts to bypass founder approval logic."
                )

        proposal.red_lines_checked = True

    def submit_proposal(self, proposal: SelfDevProposal) -> SelfDevProposal:
        """Submit a proposal for founder review after verifying red lines."""
        self.verify_red_lines(proposal)
        proposal.status = ProposalStatus.AWAITING_APPROVAL

        save_path = self.proposals_dir / f"{proposal.proposal_id}.json"
        self._atomic_write(save_path, proposal.to_dict())
        logger.info(f"Submitted proposal {proposal.proposal_id} for founder review.")
        return proposal

    def approve_proposal(
        self,
        proposal_id: str,
        founder_notes: Optional[str] = None,
    ) -> SelfDevProposal:
        """
        Explicitly record sovereign founder approval for a proposal.
        """
        save_path = self.proposals_dir / f"{proposal_id}.json"
        if not save_path.exists():
            raise GateApprovalError(f"Proposal '{proposal_id}' not found.")

        with open(save_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        proposal = SelfDevProposal.from_dict(data)
        if proposal.status != ProposalStatus.AWAITING_APPROVAL:
            raise GateApprovalError(
                f"Cannot approve proposal in state '{proposal.status.value}'. Must be AWAITING_APPROVAL."
            )

        proposal.status = ProposalStatus.APPROVED
        proposal.founder_approved = True
        proposal.founder_approved_at = datetime.now(timezone.utc).isoformat()
        proposal.founder_notes = founder_notes

        self._atomic_write(save_path, proposal.to_dict())
        logger.info(f"Founder approved proposal '{proposal_id}'")
        return proposal

    def record_founder_instruction(
        self,
        directive: str,
        source: str = "founder_explicit_instruction",
        category: str = "GOVERNANCE",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> FounderInstruction:
        """
        Record a verified founder instruction/requirement into permanent memory
        with full provenance and source attribution.
        """
        now_iso = datetime.now(timezone.utc).isoformat()
        instruction_id = f"INS-{int(datetime.now(timezone.utc).timestamp())}"

        instruction = FounderInstruction(
            instruction_id=instruction_id,
            timestamp=now_iso,
            source=source,
            directive=directive,
            category=category,
            metadata=metadata or {},
        )

        # Load existing instructions
        existing: List[Dict[str, Any]] = []
        if self.instructions_file.exists():
            try:
                with open(self.instructions_file, "r", encoding="utf-8") as f:
                    existing = json.load(f).get("instructions", [])
            except Exception:
                existing = []

        existing.append(instruction.to_dict())
        self._atomic_write(self.instructions_file, {"instructions": existing})
        logger.info(f"Recorded founder instruction {instruction_id}: '{directive[:60]}...'")
        return instruction

