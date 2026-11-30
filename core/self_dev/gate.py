"""
MILO Core Self-Development — Sovereign Founder Approval Gate & Red Lines.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import msvcrt
except ImportError:
    msvcrt = None

try:
    import fcntl
except ImportError:
    fcntl = None

from ..paths import ACTIVE_WORKSPACE_ROOT
from .models import FounderInstruction, ProposalStatus, SelfDevProposal

logger = logging.getLogger("milo.self_dev.gate")


class RedLineViolationError(Exception):
    """Raised when a proposal violates immutable governance red lines."""
    pass


class GateApprovalError(Exception):
    """Raised when an invalid approval operation is attempted."""
    pass


class SecurityViolationError(GateApprovalError):
    """Raised when an operation violates security invariants or mandatory governance gates."""
    pass


@contextmanager
def cross_process_file_lock(
    lock_path: Path,
    timeout: float = 15.0,
    retry_delay: float = 0.05,
):
    """
    Acquire an exclusive cross-process byte-range lock on Windows (or POSIX flock).

    Properties:
    - OS kernel managed: when the process terminates or crashes, Windows/POSIX kernel
      automatically releases the lock, preventing stale locks.
    - Zero external dependencies (uses built-in msvcrt on Windows, fcntl on Unix).
    - Blocks with polling until acquired or timeout expires.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a+b")
    start_time = time.time()
    acquired = False
    try:
        while not acquired:
            try:
                f.seek(0)
                if msvcrt is not None:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                elif fcntl is not None:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except (OSError, PermissionError):
                if time.time() - start_time >= timeout:
                    raise TimeoutError(
                        f"Cross-process lock acquisition timed out after {timeout:.1f}s on '{lock_path}'"
                    )
                time.sleep(retry_delay)
        yield
    finally:
        if acquired:
            try:
                f.seek(0)
                if msvcrt is not None:
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                elif fcntl is not None:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
        try:
            f.close()
        except Exception:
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

    def __init__(self, workspace_root: str = ACTIVE_WORKSPACE_ROOT):
        self.workspace_root = Path(workspace_root).resolve()
        self.proposals_dir = self.workspace_root / "data" / "proposals"
        self.proposals_dir.mkdir(parents=True, exist_ok=True)
        self.instructions_file = self.workspace_root / "memory" / "founder" / "instructions.json"
        self.instructions_file.parent.mkdir(parents=True, exist_ok=True)
        self._thread_lock = threading.Lock()

    def _get_proposal_lock_path(self, proposal_id: str) -> Path:
        return self.proposals_dir / f".{proposal_id}.lock"

    @contextmanager
    def _proposal_lock(self, proposal_id: str, timeout: float = 15.0):
        lock_path = self._get_proposal_lock_path(proposal_id)
        with self._thread_lock:
            with cross_process_file_lock(lock_path, timeout=timeout):
                yield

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
        with self._proposal_lock(proposal.proposal_id):
            self.verify_red_lines(proposal)
            save_path = self.proposals_dir / f"{proposal.proposal_id}.json"
            if save_path.exists():
                try:
                    with open(save_path, "r", encoding="utf-8") as f:
                        existing_data = json.load(f)
                    existing_status = existing_data.get("status", "UNKNOWN")
                except Exception:
                    existing_status = "UNKNOWN"
                raise GateApprovalError(
                    f"Proposal '{proposal.proposal_id}' already exists with status '{existing_status}' and cannot be overwritten."
                )

            proposal.status = ProposalStatus.AWAITING_APPROVAL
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
        with self._proposal_lock(proposal_id):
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

    def reject_proposal(
        self,
        proposal_id: str,
        reason: Optional[str] = None,
    ) -> SelfDevProposal:
        """
        Explicitly record sovereign founder rejection of a proposal.
        """
        with self._proposal_lock(proposal_id):
            save_path = self.proposals_dir / f"{proposal_id}.json"
            if not save_path.exists():
                raise GateApprovalError(f"Proposal '{proposal_id}' not found.")

            with open(save_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            proposal = SelfDevProposal.from_dict(data)
            if proposal.status != ProposalStatus.AWAITING_APPROVAL:
                raise GateApprovalError(
                    f"Cannot reject proposal in state '{proposal.status.value}'. Must be AWAITING_APPROVAL."
                )

            proposal.status = ProposalStatus.REJECTED
            proposal.founder_approved = False
            proposal.founder_notes = reason

            self._atomic_write(save_path, proposal.to_dict())
            logger.info(f"Founder rejected proposal '{proposal_id}' (reason: {reason})")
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
        instruction_lock = self.instructions_file.with_suffix(".lock")
        with self._thread_lock:
            with cross_process_file_lock(instruction_lock):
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

    def list_proposals(self, status: Optional[ProposalStatus] = None) -> List[SelfDevProposal]:
        """List stored proposals, optionally filtered by status."""
        proposals: List[SelfDevProposal] = []
        for path in sorted(self.proposals_dir.glob("*.json")):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    prop = SelfDevProposal.from_dict(json.load(f))
            except Exception:
                continue
            if status is not None and prop.status != status:
                continue
            proposals.append(prop)
        return proposals

