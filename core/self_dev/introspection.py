"""
MILO Core Self-Development — Codebase Introspection Engine.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..context.store import ContextStore
from ..paths import ACTIVE_WORKSPACE_ROOT
from .models import IntrospectionReport

logger = logging.getLogger("milo.self_dev.introspection")


class CodebaseIntrospector:
    """Inspects MILO's own codebase, test matrices, and telemetry to identify capability gaps."""

    def __init__(
        self,
        workspace_root: str = ACTIVE_WORKSPACE_ROOT,
        context_store: Optional[ContextStore] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.context_store = context_store or ContextStore(workspace_root=str(self.workspace_root))

    def inspect_codebase(self) -> IntrospectionReport:
        """Run comprehensive static and state inspection across the MILO repository."""
        core_dir = self.workspace_root / "core"
        tests_dir = self.workspace_root / "tests"

        core_modules = list(core_dir.glob("**/*.py")) if core_dir.exists() else []
        test_modules = list(tests_dir.glob("test_*.py")) if tests_dir.exists() else []

        state = self.context_store.get_project_state()
        open_limitations = state.open_limitations

        identified_gaps = []
        recommended_actions = []

        # 1. Audit known limitations
        for lim in open_limitations:
            if "AUDIT-01" in lim:
                identified_gaps.append(
                    "CLI lack of native sandbox: agy.exe operates with host user permissions in print mode."
                )
                recommended_actions.append(
                    "Enforce strict coordinator pre-screening and restrict self-dev execution to supervised worktrees."
                )

        # 2. Check for missing architecture components vs roadmap
        self_dev_pkg = core_dir / "self_dev"
        if not (self_dev_pkg / "workspace.py").exists():
            identified_gaps.append("Missing isolated workspace manager for self-development.")
            recommended_actions.append("Implement WorkspaceManager supporting dev_workspaces isolation.")

        if not (self_dev_pkg / "gate.py").exists():
            identified_gaps.append("Missing sovereign founder approval gate for self-modifications.")
            recommended_actions.append("Implement FounderApprovalGate with immutable red lines.")

        report = IntrospectionReport(
            timestamp=datetime.now(timezone.utc).isoformat(),
            total_modules=len(core_modules),
            total_tests=len(test_modules),
            open_limitations=open_limitations,
            identified_gaps=identified_gaps,
            recommended_actions=recommended_actions,
            metadata={
                "core_files": [str(p.relative_to(self.workspace_root)) for p in core_modules],
                "test_files": [str(p.relative_to(self.workspace_root)) for p in test_modules],
                "active_milestone": state.active_milestone,
            },
        )

        logger.info(
            f"Introspection complete: {len(core_modules)} modules, {len(test_modules)} test files, "
            f"{len(identified_gaps)} identified gaps."
        )
        return report

