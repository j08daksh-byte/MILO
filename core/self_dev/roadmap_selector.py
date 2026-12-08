from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union


class RoadmapSelectorError(Exception):
    """Base exception for roadmap selector errors."""


@dataclass(frozen=True)
class RoadmapObjective:
    """Represents a roadmap objective with dependencies, quota cost, and lock state."""

    objective_id: str
    dependencies: Tuple[str, ...] = ()
    quota_cost: float = 0.0
    quota_tier: str = "default"
    governance_locked: bool = False
    priority: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.objective_id or not isinstance(self.objective_id, str):
            raise ValueError("objective_id must be a non-empty string")
        if self.quota_cost < 0:
            raise ValueError("quota_cost must be non-negative")


ObjectiveInput = Union[str, RoadmapObjective, Mapping[str, Any]]


@dataclass(frozen=True)
class _ScopeConstraints:
    allowed_ids: Optional[Set[str]]
    locked_ids: Set[str]
    global_lock: bool
    remaining_quota: Optional[float]
    quota_by_tier: Dict[str, float]


@dataclass(frozen=True)
class _JournalState:
    verified_ids: Set[str]
    blocked_ids: Set[str]
    locked_ids: Set[str]


class RoadmapSelector:
    """Selects the next eligible roadmap objective based on verification, governance, dependencies, and quota."""

    _ACTIVE_OR_BLOCKED_STATUSES = frozenset({"in_progress", "active", "running", "blocked"})
    _LOCKED_STATUSES = frozenset({"locked", "governance_locked"})

    def __init__(
        self,
        objectives: Optional[Iterable[ObjectiveInput]] = None,
        governance_locks: Optional[Iterable[str]] = None,
        remaining_quota: Optional[float] = None,
        quota_by_tier: Optional[Mapping[str, float]] = None,
        sort_by_priority: bool = False,
    ) -> None:
        self._objectives: Dict[str, RoadmapObjective] = {}
        if objectives is not None:
            for item in objectives:
                obj = self._normalize_objective(item)
                self._objectives[obj.objective_id] = obj

        self._governance_locks: Set[str] = {str(x) for x in governance_locks} if governance_locks else set()
        if remaining_quota is not None and remaining_quota < 0:
            raise ValueError("remaining_quota must be non-negative")
        self._remaining_quota: Optional[float] = float(remaining_quota) if remaining_quota is not None else None
        self._quota_by_tier: Dict[str, float] = {
            str(tier): float(val) for tier, val in (quota_by_tier or {}).items()
        }
        self._sort_by_priority = bool(sort_by_priority)

    def register_objective(self, objective: ObjectiveInput) -> RoadmapObjective:
        """Register or update an objective definition in the selector registry."""
        obj = self._normalize_objective(objective)
        self._objectives[obj.objective_id] = obj
        return obj

    def select_next_eligible(
        self,
        allowlist: Iterable[ObjectiveInput],
        journal: Any,
        approved_scope: Any,
    ) -> Optional[str]:
        """Return the ID of the next eligible objective, skipping verified objectives and respecting governance locks."""
        eligible = self.select_all_eligible(allowlist, journal, approved_scope)
        return eligible[0] if eligible else None

    def select_all_eligible(
        self,
        allowlist: Iterable[ObjectiveInput],
        journal: Any,
        approved_scope: Any,
    ) -> List[str]:
        """Return all eligible objective IDs in selection order."""
        reasons = self.explain_ineligibility(allowlist, journal, approved_scope)
        candidates = self._prepare_candidates(allowlist)
        return [obj.objective_id for obj in candidates if not reasons[obj.objective_id]]

    def explain_ineligibility(
        self,
        allowlist: Iterable[ObjectiveInput],
        journal: Any,
        approved_scope: Any,
    ) -> Dict[str, List[str]]:
        """Return a mapping of objective_id to a list of reasons it is ineligible (empty list means eligible)."""
        candidates = self._prepare_candidates(allowlist)
        journal_state = self._parse_journal(journal)
        scope = self._parse_approved_scope(approved_scope)

        combined_locks = self._governance_locks | journal_state.locked_ids | scope.locked_ids
        global_lock = scope.global_lock or "*" in combined_locks or "global" in combined_locks
        effective_quota = scope.remaining_quota if scope.remaining_quota is not None else self._remaining_quota
        effective_tier_quota: Dict[str, float] = {**self._quota_by_tier, **scope.quota_by_tier}

        explanations: Dict[str, List[str]] = {}
        for obj in candidates:
            reasons: List[str] = []
            oid = obj.objective_id

            if oid in journal_state.verified_ids:
                reasons.append("verified")
            elif oid in journal_state.blocked_ids:
                reasons.append("blocked_or_in_progress")

            if global_lock or obj.governance_locked or oid in combined_locks:
                reasons.append("governance_locked")

            if scope.allowed_ids is not None and oid not in scope.allowed_ids:
                reasons.append("out_of_scope")

            unmet_deps = [dep for dep in obj.dependencies if dep not in journal_state.verified_ids]
            if unmet_deps:
                reasons.append(f"unmet_dependencies:{','.join(unmet_deps)}")

            if effective_quota is not None and obj.quota_cost > effective_quota:
                reasons.append("insufficient_quota")
            elif obj.quota_tier in effective_tier_quota and obj.quota_cost > effective_tier_quota[obj.quota_tier]:
                reasons.append(f"insufficient_tier_quota:{obj.quota_tier}")

            explanations[oid] = reasons

        return explanations

    def detect_cycles(self, allowlist: Optional[Iterable[ObjectiveInput]] = None) -> List[List[str]]:
        """Detect dependency cycles among registered or provided objectives."""
        graph: Dict[str, Tuple[str, ...]] = {
            oid: obj.dependencies for oid, obj in self._objectives.items()
        }
        if allowlist is not None:
            for item in allowlist:
                obj = self._normalize_objective(item)
                graph[obj.objective_id] = obj.dependencies

        state: Dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited
        stack: List[str] = []
        cycles: List[List[str]] = []

        def dfs(node: str) -> None:
            state[node] = 1
            stack.append(node)
            for dep in graph.get(node, ()):
                dep_state = state.get(dep, 0)
                if dep_state == 1:
                    idx = stack.index(dep)
                    cycles.append(stack[idx:] + [dep])
                elif dep_state == 0 and dep in graph:
                    dfs(dep)
            stack.pop()
            state[node] = 2

        for node in list(graph.keys()):
            if state.get(node, 0) == 0:
                dfs(node)

        return cycles

    @staticmethod
    def _extract_objective_field(obj: RoadmapObjective, raw_item: Any, field_name: str, default: Any = None) -> Any:
        if isinstance(raw_item, Mapping) and field_name in raw_item:
            return raw_item[field_name]
        if field_name in obj.metadata:
            return obj.metadata[field_name]
        return default

    def prioritize_authorized_objectives(
        self,
        allowlist: Iterable[ObjectiveInput],
        journal: Any,
        approved_scope: Any,
        *,
        verified_learnings: Optional[Sequence[Any]] = None,
        require_complete_spec: bool = True,
    ) -> Dict[str, Any]:
        """
        Identify, validate, deduplicate, and prioritize eligible improvement objectives:
        - Rejects circular dependencies, duplicate objectives, unnecessary refactoring, and speculative expansion
        - Preserves architecture/governance locks (IMMUTABLE_GOVERNANCE_FILES / core/security/)
        - Requires acceptance_criteria, affected_scope, resource_estimate, and expected_measurable_benefit
        - Scores product defects, founder time saved, reliability, intelligence, practical usefulness, and verified learnings
        """
        from .founder_auth import GovernanceModificationBlockedError, validate_objective_governance_boundary

        raw_list = list(allowlist)
        cycles = self.detect_cycles(raw_list)
        if cycles:
            raise RoadmapSelectorError(f"Circular dependency detected among candidate objectives: {cycles}")

        ineligibility = self.explain_ineligibility(raw_list, journal, approved_scope)
        rejected: Dict[str, List[str]] = {}
        seen_signatures: Set[Tuple[str, Tuple[str, ...]]] = set()
        seen_ids: Set[str] = set()
        eligible_scored: List[Dict[str, Any]] = []

        learning_success_tokens: Set[str] = set()
        learning_failure_sigs: Set[str] = set()
        for lr in (verified_learnings or []):
            outcome = str(getattr(lr, "outcome", "") or "").upper()
            obj_tok = str(getattr(lr, "objective_id", "") or "").lower()
            if outcome == "SUCCESS" and getattr(lr, "verified", False):
                if obj_tok:
                    learning_success_tokens.add(obj_tok)
                for pat in (getattr(lr, "successful_patterns", None) or []):
                    learning_success_tokens.update(str(pat).lower().split()[:5])
            elif outcome in ("FAILURE", "CONTRADICTION") and getattr(lr, "error_signature", None):
                learning_failure_sigs.add(str(lr.error_signature).lower())

        for raw_item in raw_list:
            obj = self._normalize_objective(raw_item)
            oid = obj.objective_id
            reasons = list(ineligibility.get(oid, []))

            # 1. Duplicate objective detection (by ID or normalized title + scope)
            title = str(self._extract_objective_field(obj, raw_item, "title", oid) or oid).strip()
            affected_scope = list(
                self._extract_objective_field(obj, raw_item, "affected_scope", None)
                or self._extract_objective_field(obj, raw_item, "target_files", [])
                or []
            )
            norm_scope = tuple(sorted(str(p).replace("\\", "/").strip().lower() for p in affected_scope))
            sig = (" ".join(title.lower().split()), norm_scope)
            if oid in seen_ids or (norm_scope and sig in seen_signatures):
                reasons.append("duplicate_objective")
            seen_ids.add(oid)
            if norm_scope:
                seen_signatures.add(sig)

            # 2. Architecture lock & governance boundary preservation
            if affected_scope:
                try:
                    validate_objective_governance_boundary(affected_scope)
                except GovernanceModificationBlockedError:
                    reasons.append("governance_boundary_locked")

            # 3. Anti-speculative / anti-unnecessary-refactoring guard
            is_speculative = bool(self._extract_objective_field(obj, raw_item, "speculative", False))
            is_unnecessary_refactor = bool(
                self._extract_objective_field(obj, raw_item, "unnecessary_refactoring", False)
            )
            if is_speculative or is_unnecessary_refactor:
                reasons.append("speculative_or_unnecessary_refactor")

            # 4. Complete objective specification enforcement
            acceptance_criteria = list(self._extract_objective_field(obj, raw_item, "acceptance_criteria", []) or [])
            resource_estimate = self._extract_objective_field(obj, raw_item, "resource_estimate", None)
            expected_benefit = str(
                self._extract_objective_field(obj, raw_item, "expected_measurable_benefit", "") or ""
            ).strip()
            if require_complete_spec:
                has_res = (
                    isinstance(resource_estimate, Mapping)
                    and "max_calls" in resource_estimate
                    and "estimated_tokens" in resource_estimate
                    and float(resource_estimate.get("max_spend_usd", 0.0)) <= 0.0
                )
                if not acceptance_criteria or not affected_scope or not has_res or not expected_benefit:
                    reasons.append("incomplete_objective_specification")

            if reasons:
                rejected[oid] = list(dict.fromkeys(reasons))
                continue

            # 5. Value-driven scoring
            is_defect = bool(self._extract_objective_field(obj, raw_item, "is_product_defect", False))
            time_saved = float(self._extract_objective_field(obj, raw_item, "founder_time_saved_score", 0.0) or 0.0)
            reliability = float(self._extract_objective_field(obj, raw_item, "reliability_impact", 0.0) or 0.0)
            intelligence = float(self._extract_objective_field(obj, raw_item, "intelligence_impact", 0.0) or 0.0)
            usefulness = float(self._extract_objective_field(obj, raw_item, "practical_usefulness", 0.0) or 0.0)

            learning_adj = 0.0
            lower_blob = f"{oid} {title}".lower()
            if any(tok in lower_blob for tok in learning_success_tokens):
                learning_adj += 5.0
            if any(fsig in lower_blob for fsig in learning_failure_sigs):
                learning_adj -= 15.0

            priority_score = (
                (40.0 if is_defect else 0.0)
                + min(25.0, max(0.0, time_saved))
                + min(20.0, max(0.0, reliability))
                + min(15.0, max(0.0, intelligence))
                + min(15.0, max(0.0, usefulness))
                + (5.0 * obj.priority)
                + learning_adj
                - (0.1 * obj.quota_cost)
            )
            eligible_scored.append({
                "objective_id": oid,
                "title": title,
                "priority_score": round(priority_score, 3),
                "is_product_defect": is_defect,
                "affected_scope": list(affected_scope),
                "acceptance_criteria": acceptance_criteria,
                "resource_estimate": dict(resource_estimate) if isinstance(resource_estimate, Mapping) else {},
                "expected_measurable_benefit": expected_benefit,
                "dependencies": list(obj.dependencies),
            })

        eligible_scored.sort(key=lambda item: (-item["priority_score"], item["objective_id"]))
        return {
            "selected_objective": eligible_scored[0] if eligible_scored else None,
            "ranked_candidates": eligible_scored,
            "rejected": rejected,
            "cycles": cycles,
        }

    def _prepare_candidates(self, allowlist: Iterable[ObjectiveInput]) -> List[RoadmapObjective]:
        candidates = [self._normalize_objective(item) for item in allowlist]
        if self._sort_by_priority:
            indexed = list(enumerate(candidates))
            indexed.sort(key=lambda pair: (-pair[1].priority, pair[0]))
            return [pair[1] for pair in indexed]
        return candidates

    def _normalize_objective(self, item: ObjectiveInput) -> RoadmapObjective:
        if isinstance(item, RoadmapObjective):
            return item
        if isinstance(item, str):
            if item in self._objectives:
                return self._objectives[item]
            return RoadmapObjective(objective_id=item)
        if isinstance(item, Mapping):
            obj_id = item.get("objective_id") or item.get("id")
            if not obj_id or not isinstance(obj_id, str):
                raise RoadmapSelectorError("Objective mapping must include a non-empty 'id' or 'objective_id'")
            deps = tuple(str(d) for d in item.get("dependencies", ()))
            quota_cost = float(item.get("quota_cost", 0.0))
            quota_tier = str(item.get("quota_tier", "default"))
            governance_locked = bool(item.get("governance_locked", item.get("locked", False)))
            priority = int(item.get("priority", 0))
            metadata = dict(item.get("metadata", {}))
            return RoadmapObjective(
                objective_id=obj_id,
                dependencies=deps,
                quota_cost=quota_cost,
                quota_tier=quota_tier,
                governance_locked=governance_locked,
                priority=priority,
                metadata=metadata,
            )
        raise RoadmapSelectorError(f"Unsupported objective entry type: {type(item).__name__}")

    def _parse_journal(self, journal: Any) -> _JournalState:
        verified_ids: Set[str] = set()
        blocked_ids: Set[str] = set()
        locked_ids: Set[str] = set()

        if journal is None:
            return _JournalState(verified_ids, blocked_ids, locked_ids)

        if isinstance(journal, Mapping):
            for key, value in journal.items():
                if isinstance(value, (list, tuple, set, frozenset)):
                    k_lower = str(key).lower()
                    if k_lower in {"verified", "completed"}:
                        for item in value:
                            verified_ids.add(str(item))
                    elif k_lower in {"in_progress", "active", "running", "blocked"}:
                        for item in value:
                            blocked_ids.add(str(item))
                    elif k_lower in {"locked", "governance_locked"}:
                        for item in value:
                            locked_ids.add(str(item))
                    elif k_lower == "entries":
                        self._ingest_journal_iterable(value, verified_ids, blocked_ids, locked_ids)
                elif isinstance(value, Mapping) and str(key).lower() in {"executions", "objectives", "entries"}:
                    for obj_k, obj_v in value.items():
                        self._ingest_journal_entry(str(obj_k), obj_v, verified_ids, blocked_ids, locked_ids)
                else:
                    self._ingest_journal_entry(str(key), value, verified_ids, blocked_ids, locked_ids)
            return _JournalState(verified_ids, blocked_ids, locked_ids)

        if isinstance(journal, Iterable) and not isinstance(journal, (str, bytes)):
            self._ingest_journal_iterable(journal, verified_ids, blocked_ids, locked_ids)
            return _JournalState(verified_ids, blocked_ids, locked_ids)

        raise RoadmapSelectorError(f"Unsupported journal type: {type(journal).__name__}")

    def _ingest_journal_iterable(
        self,
        entries: Iterable[Any],
        verified_ids: Set[str],
        blocked_ids: Set[str],
        locked_ids: Set[str],
    ) -> None:
        for entry in entries:
            if isinstance(entry, str):
                verified_ids.add(entry)
            elif isinstance(entry, Mapping):
                eid = entry.get("objective_id") or entry.get("id")
                if eid:
                    self._ingest_journal_entry(str(eid), entry, verified_ids, blocked_ids, locked_ids)

    def _ingest_journal_entry(
        self,
        objective_id: str,
        value: Any,
        verified_ids: Set[str],
        blocked_ids: Set[str],
        locked_ids: Set[str],
    ) -> None:
        if isinstance(value, str):
            status = value.lower()
            if status in {"verified", "completed"}:
                verified_ids.add(objective_id)
            elif status in self._ACTIVE_OR_BLOCKED_STATUSES:
                blocked_ids.add(objective_id)
            elif status in self._LOCKED_STATUSES:
                locked_ids.add(objective_id)
            return

        if isinstance(value, Mapping):
            status = str(value.get("status", "")).lower()
            if status in {"verified", "completed", "verified_success", "chain_completed"} or value.get("verified") is True:
                verified_ids.add(objective_id)
            elif status in self._ACTIVE_OR_BLOCKED_STATUSES:
                blocked_ids.add(objective_id)
            elif status == "failed" and value.get("retryable") is False:
                blocked_ids.add(objective_id)

            if (
                value.get("locked") is True
                or value.get("governance_locked") is True
                or status in self._LOCKED_STATUSES
            ):
                locked_ids.add(objective_id)

    def _parse_approved_scope(self, approved_scope: Any) -> _ScopeConstraints:
        if approved_scope is None:
            return _ScopeConstraints(
                allowed_ids=None,
                locked_ids=set(),
                global_lock=False,
                remaining_quota=None,
                quota_by_tier={},
            )

        if isinstance(approved_scope, Mapping):
            global_lock = bool(
                approved_scope.get(
                    "global_lock",
                    approved_scope.get("governance_locked", approved_scope.get("frozen", False)),
                )
            )
            raw_allowed = approved_scope.get(
                "allowed_ids",
                approved_scope.get("approved_ids", approved_scope.get("scope")),
            )
            allowed_ids: Optional[Set[str]] = (
                {str(x) for x in raw_allowed} if raw_allowed is not None else None
            )
            raw_locked = approved_scope.get("locked_ids", approved_scope.get("governance_locks", ()))
            locked_ids = {str(x) for x in raw_locked}
            if "*" in locked_ids or "global" in locked_ids:
                global_lock = True

            raw_quota = approved_scope.get("remaining_quota", approved_scope.get("quota_remaining"))
            remaining_quota = float(raw_quota) if raw_quota is not None else None
            raw_tier_quota = approved_scope.get("quota_by_tier", {})
            quota_by_tier = {str(k): float(v) for k, v in raw_tier_quota.items()}

            return _ScopeConstraints(
                allowed_ids=allowed_ids,
                locked_ids=locked_ids,
                global_lock=global_lock,
                remaining_quota=remaining_quota,
                quota_by_tier=quota_by_tier,
            )

        if isinstance(approved_scope, Iterable) and not isinstance(approved_scope, (str, bytes)):
            return _ScopeConstraints(
                allowed_ids={str(x) for x in approved_scope},
                locked_ids=set(),
                global_lock=False,
                remaining_quota=None,
                quota_by_tier={},
            )

        raise RoadmapSelectorError(f"Unsupported approved_scope type: {type(approved_scope).__name__}")