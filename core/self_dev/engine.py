"""
MILO Core Self-Development — Engine Coordinator & Lifecycle Orchestrator.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..context.store import ContextStore
from .gate import FounderApprovalGate, RedLineViolationError
from .introspection import CodebaseIntrospector
from .isolation import OSIsolationManager
from .models import IntrospectionReport, ProposalStatus, SelfDevProposal
from .workspace import WorkspaceManager

logger = logging.getLogger("milo.self_dev.engine")


class SelfDevelopmentEngine:
    """
    Coordinates MILO's controlled self-development lifecycle.
    
    Enforces all founder decisions:
    - Codebase introspection and capability discovery.
    - Isolated workspace sandboxing (code versioning isolation).
    - OS isolation evaluation and SUPERVISED_RESTRICTED mode enforcement.
    - Inviolable governance red lines.
    - Mandatory sovereign founder approval gate before production merge.
    """

    def __init__(
        self,
        workspace_root: str = r"E:\MILO",
        context_store: Optional[ContextStore] = None,
        workspace_manager: Optional[WorkspaceManager] = None,
        isolation_manager: Optional[OSIsolationManager] = None,
        approval_gate: Optional[FounderApprovalGate] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.context_store = context_store or ContextStore(workspace_root=str(self.workspace_root))
        self.workspace_manager = workspace_manager or WorkspaceManager(workspace_root=str(self.workspace_root))
        self.isolation_manager = isolation_manager or OSIsolationManager(workspace_root=str(self.workspace_root))
        self.approval_gate = approval_gate or FounderApprovalGate(workspace_root=str(self.workspace_root))
        self.introspector = CodebaseIntrospector(
            workspace_root=str(self.workspace_root),
            context_store=self.context_store,
        )

    def run_introspection(self) -> IntrospectionReport:
        """Analyze current codebase and identify capability gaps."""
        return self.introspector.inspect_codebase()

    def prepare_proposal(
        self,
        proposal_id: str,
        title: str,
        description: str,
        category: str,
        file_modifications: Dict[str, str],  # relative_path -> new_content
    ) -> SelfDevProposal:
        """
        Stage and verify a self-development proposal inside an isolated workspace:
        1. Spawn isolated dev workspace.
        2. Evaluate OS isolation profile.
        3. Stage files in workspace.
        4. Compute unified diffs.
        5. Verify governance red lines.
        """
        # 1. Create isolated workspace
        ws_path = self.workspace_manager.create_isolated_workspace(proposal_id)

        # 2. Evaluate isolation profile
        isolation_profile = self.isolation_manager.evaluate_isolation_profile(ws_path)

        # 3. Stage files and compute diffs
        diffs: Dict[str, str] = {}
        target_files = list(file_modifications.keys())

        for rel_path, content in file_modifications.items():
            self.workspace_manager.stage_file(ws_path, rel_path, content)
            diff = self.workspace_manager.generate_diff(ws_path, rel_path)
            diffs[rel_path] = diff

        proposal = SelfDevProposal(
            proposal_id=proposal_id,
            title=title,
            description=description,
            category=category,
            target_files=target_files,
            diffs=diffs,
            status=ProposalStatus.DRAFT,
            isolation_profile=isolation_profile.to_dict(),
        )

        # 4. Check red lines
        self.approval_gate.verify_red_lines(proposal)
        return proposal

    def submit_for_founder_review(self, proposal: SelfDevProposal) -> SelfDevProposal:
        """Submit prepared proposal to the Founder Approval Gate."""
        return self.approval_gate.submit_proposal(proposal)

    def merge_approved_proposal(
        self,
        proposal_id: str,
        dev_workspace_path: Path,
    ) -> None:
        """
        Promote an approved proposal into production.
        STRICT REQUIREMENT: Proposal must be in APPROVED state with founder sign-off.
        """
        save_path = self.approval_gate.proposals_dir / f"{proposal_id}.json"
        if not save_path.exists():
            raise ValueError(f"Proposal '{proposal_id}' not found.")

        proposal = self.approval_gate.approve_proposal  # verify callable
        # Read stored record
        import json
        with open(save_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        record = SelfDevProposal.from_dict(data)

        if not record.founder_approved or record.status != ProposalStatus.APPROVED:
            raise PermissionError(
                f"Cannot merge proposal '{proposal_id}': Sovereign founder approval is required!"
            )

        # Apply files to production workspace
        for rel_path in record.target_files:
            source = (dev_workspace_path / rel_path).resolve()
            destination = (self.workspace_root / rel_path).resolve()
            if source.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
                logger.info(f"Promoted '{rel_path}' to production.")

        record.status = ProposalStatus.MERGED
        self.approval_gate._atomic_write(save_path, record.to_dict())

        # Clean up isolated workspace
        self.workspace_manager.rollback_workspace(dev_workspace_path)
        logger.info(f"Successfully merged proposal '{proposal_id}' and cleaned up workspace.")

