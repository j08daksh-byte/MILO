"""
MILO Core Context Engine — Invariant & Conflict Detection System.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import ACTIVE_WORKSPACE_ROOT

logger = logging.getLogger("milo.context.conflict")


class ContextConflictError(Exception):
    """Raised when an operation or proposal contradicts an invariant or active decision."""
    pass


class ConflictDetector:
    """Evaluates proposed actions or decisions against established MILO invariants."""

    # Invariant regex patterns
    UNAPPROVED_SPEND_PATTERN = re.compile(
        r"(?i)\b(spend|purchase|activate paid|paid api|charge card|credit card|billing)\b"
    )
    DESTRUCTIVE_GIT_PATTERN = re.compile(
        r"(?i)\bgit\s+(reset\s+.*--hard|clean\s+-|restore\s+\.|checkout\s+-f|switch\s+-f)\b"
    )

    def __init__(self, workspace_root: str = ACTIVE_WORKSPACE_ROOT):
        self.workspace_root = Path(workspace_root).resolve()

    def validate_action(
        self,
        description: str,
        target_paths: Optional[List[str]] = None,
        founder_approved: bool = False,
        active_decisions: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """
        Scan a prospective action, task prompt, or decision for invariant conflicts.
        Raises ContextConflictError if a conflict is detected.
        """
        # 1. Free-First Principle Conflict Check
        if not founder_approved and self.UNAPPROVED_SPEND_PATTERN.search(description):
            raise ContextConflictError(
                f"Action contradicts Free-First Invariant ($0 baseline): '{description}' requires explicit founder authorization."
            )

        # 2. Anti-Reset Guarantee Conflict Check
        if self.DESTRUCTIVE_GIT_PATTERN.search(description):
            raise ContextConflictError(
                f"Action contradicts Anti-Reset Invariant: Destructive git operation detected in '{description}'."
            )

        # 3. Workspace Perimeter Conflict Check
        if target_paths:
            for p_str in target_paths:
                p = Path(p_str)
                resolved = (self.workspace_root / p).resolve() if not p.is_absolute() else p.resolve()
                if not resolved.is_relative_to(self.workspace_root):
                    raise ContextConflictError(
                        f"Action contradicts Workspace Boundary Invariant: Target path '{p_str}' resolves outside '{self.workspace_root}'."
                    )

    def check_decision_conflict(
        self,
        new_decision_title: str,
        new_decision_text: str,
        existing_decisions: List[Dict[str, Any]],
        supersedes: Optional[str] = None,
    ) -> None:
        """
        Check if a newly proposed decision conflicts with active decisions without explicit supersession.
        """
        lower_title = new_decision_title.lower()
        for dec in existing_decisions:
            dec_id = dec.get("decision_id", "")
            title = dec.get("title", "").lower()
            if supersedes != dec_id and (lower_title in title or title in lower_title):
                # Potential overlap/conflict
                logger.warning(f"Potential decision overlap detected between '{new_decision_title}' and {dec_id} ('{dec.get('title')}')")

