"""
MILO M12 — Bounded Deterministic Self-Development Step Worker.

Executed by AutonomousDevSupervisor (`worker_cmd`) for deterministic stages of
allowlisted `dev_goal` milestones:
- `context`: Retrieves bounded persistent MemoryIndex context + AST target summary + proposal discovery.
- `recover-proposal`: Verifies and reuses an existing red-line-clean proposal (`0` LLM calls).
- `validate-preview`: Runs deterministic diff preview, AST/compile static checks, and OS isolation gate.

Security invariants:
- Strictly refuses E:\\MILO production root.
- All state artifacts written via `assert_dev_path_contained` inside `data/self_dev_runs/<milestone_id>`.
- Never modifies target source files, never auto-approves proposals, never executes generated code.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.antigravity import AntigravityAdapter
from core.context.memory_index import MemoryIndex
from core.paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, is_production_root
from core.self_dev.gate import FounderApprovalGate
from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, find_reusable_proposal
from core.self_dev.models import ProposalStatus, SelfDevProposal
from core.self_dev.patch_pipeline import IsolatedPatchPipeline
from core.self_dev.promotion import compute_sha256
from core.self_dev.worker_registry import WorkerJobRegistry


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def _inspect_python_symbols(file_path: Path) -> List[str]:
    if not file_path.exists() or file_path.suffix != ".py":
        return []
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    symbols: List[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            symbols.append(f"class {node.name}({', '.join(methods)})")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append(f"def {node.name}")
    return symbols


def _load_proposal_id(ws: Path, template_key: str, proposal_id: str) -> str:
    if proposal_id:
        return proposal_id
    template = ALLOWED_DEV_GOAL_TEMPLATES[template_key]
    gate = FounderApprovalGate(workspace_root=str(ws))
    found = find_reusable_proposal(
        gate=gate,
        allowed_targets=template.allowed_target_files,
        preferred_proposal_id=template.preferred_proposal_id,
    )
    if found is None:
        raise FileNotFoundError(f"No eligible proposal found for goal_key='{template_key}'.")
    return found.proposal_id


def _extract_and_submit_proposal_from_receipt(
    ws: Path,
    milestone_id: str,
    proposal_id: str,
    template: Any,
    gate: FounderApprovalGate,
) -> SelfDevProposal:
    registry = WorkerJobRegistry(workspace_root=str(ws))
    receipt_data = None
    for att in range(1, 4):
        cand = registry.receipt_path_for(f"{milestone_id}:STEP-2-PROPOSE:att{att}")
        if cand.exists():
            try:
                receipt_data = json.loads(cand.read_text(encoding="utf-8"))
                break
            except Exception:
                pass

    if receipt_data is None:
        receipts_dir = ws / "data" / "worker_jobs" / "receipts"
        matches = sorted(receipts_dir.glob(f"*{milestone_id}*STEP-2-PROPOSE*.receipt.json"))
        if matches:
            receipt_data = json.loads(matches[-1].read_text(encoding="utf-8"))

    if receipt_data is None:
        raise FileNotFoundError(
            f"No STEP-2-PROPOSE receipt found for milestone '{milestone_id}'."
        )

    raw_text = str(receipt_data.get("response") or receipt_data.get("raw_stdout") or "")
    prop_dict = AntigravityAdapter._parse_json_payload(raw_text)
    if not prop_dict:
        import re
        m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw_text)
        if m:
            try:
                prop_dict = json.loads(m.group(1))
            except Exception:
                pass
    if not prop_dict:
        start = raw_text.find("{")
        end = raw_text.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                prop_dict = json.loads(raw_text[start : end + 1])
            except Exception:
                pass

    if not prop_dict or not isinstance(prop_dict, dict):
        raise ValueError(
            f"Could not parse valid proposal JSON from STEP-2-PROPOSE receipt for '{milestone_id}'. Raw response: {raw_text[:200]}"
        )

    pid = proposal_id or prop_dict.get("proposal_id") or f"PROP-{milestone_id}"
    norm_targets = [str(t).replace("\\", "/").strip() for t in prop_dict.get("target_files", [])]
    if not norm_targets:
        norm_targets = list(template.allowed_target_files)

    diffs = prop_dict.get("diffs", {})
    if not isinstance(diffs, dict) or not diffs:
        raise ValueError(f"Extracted proposal '{pid}' contains no valid diffs dictionary.")

    # Keep persisted proposal payloads in the existing string contract so
    # red-line scanning, previews, staging and replay see identical content.
    if any(not isinstance(v, (str, dict)) for v in diffs.values()):
        raise ValueError("Proposal edit payload must be a string or structured edit object.")
    diffs = {
        k: json.dumps(v, ensure_ascii=False, sort_keys=True) if isinstance(v, dict) else v
        for k, v in diffs.items()
    }

    allowed_set = {t.replace("\\", "/").strip() for t in template.allowed_target_files}
    diff_keys = {str(k).replace("\\", "/").strip() for k in diffs.keys()}
    validation_failed = not (diff_keys.issubset(set(norm_targets)) and diff_keys.issubset(allowed_set))

    import hashlib
    from core.self_dev.goal_intake import _active_candidate_digest, _build_bounded_prompt
    expected_prompt = _build_bounded_prompt(
        template, pid, json.dumps(list(template.allowed_target_files)), workspace_root=ws
    )
    prompt_hash = hashlib.sha256(expected_prompt.encode("utf-8")).hexdigest()
    candidate_digest = _active_candidate_digest(ws)

    prop = SelfDevProposal(
        proposal_id=pid,
        title=prop_dict.get("title") or template.title,
        description=prop_dict.get("description") or f"AI-generated proposal for {template.goal_key}",
        category=prop_dict.get("category") or "MEMORY_OBSERVABILITY",
        target_files=norm_targets,
        diffs=diffs,
        status=ProposalStatus.REJECTED if validation_failed else ProposalStatus.DRAFT,
        isolation_profile={
            "execution_policy": getattr(template, "execution_policy", "READ_ONLY"),
            "model": receipt_data.get("model"),
            "generator": "antigravity_cli_durable_worker",
            "goal_key": template.goal_key,
            "task_identity": milestone_id,
            "candidate_digest": candidate_digest,
            "prompt_hash": prompt_hash,
            "validation_failed": validation_failed,
        },
    )
    saved = gate.submit_proposal(prop)
    if validation_failed:
        raise ValueError(f"Extracted proposal '{pid}' contains undeclared/unauthorized diff keys: {sorted(diff_keys - allowed_set)}")
    return saved


def _resolve_worker_template(
    ws: Path, milestone_id: str, goal_key: str
) -> Tuple[AllowedDevGoalTemplate, Optional[Dict[str, Any]]]:
    """Consult shared scoped_tasks authorization BEFORE legacy templates; fail-closed on invalid scope."""
    from core.self_dev.github_inbox import resolve_authorized_scoped_task
    from core.self_dev.goal_intake import AllowedDevGoalTemplate

    scope_meta = resolve_authorized_scoped_task(ws, milestone_id=milestone_id, goal_key=goal_key)
    if scope_meta is not None:
        tpl = AllowedDevGoalTemplate(
            goal_key=scope_meta["goal_key"],
            title=scope_meta["title"],
            description=scope_meta["description"],
            allowed_target_files=tuple(scope_meta["allowed_target_files"]),
            required_keywords=(),
            model=scope_meta["model"],
            token_budget=scope_meta["token_budget"],
            preferred_proposal_id=None,
        )
        return tpl, scope_meta

    if goal_key not in ALLOWED_DEV_GOAL_TEMPLATES:
        raise ValueError(f"Unsupported goal_key '{goal_key}'.")
    return ALLOWED_DEV_GOAL_TEMPLATES[goal_key], None


def _verify_scoped_proposal_file(ws: Path, pid: str, scope_meta: Dict[str, Any]) -> None:
    from core.self_dev.patch_pipeline import _validate_relative_target_path
    pfile = assert_dev_path_contained(ws / "data" / "proposals" / f"{pid}.json", ws)
    if not pfile.is_file():
        return
    pdata = json.loads(pfile.read_text(encoding="utf-8"))
    if pdata.get("proposal_id") != scope_meta["canonical_proposal_id"]:
        raise PermissionError(f"Proposal ID mismatch '{pdata.get('proposal_id')}' != '{scope_meta['canonical_proposal_id']}'")
    allowed_set = set(scope_meta["allowed_target_files"])
    tfiles = [_validate_relative_target_path(str(t)) for t in (pdata.get("target_files") or [])]
    diffs = {_validate_relative_target_path(str(k)) for k in (pdata.get("diffs") or {}).keys()}
    if not tfiles or not set(tfiles).issubset(allowed_set) or diffs != set(tfiles):
        raise PermissionError(f"Proposal '{pid}' target set {tfiles} / diffs {sorted(diffs)} violates scoped allowlist {sorted(allowed_set)}")


def _assert_scoped_cache_valid(
    cached: Dict[str, Any],
    scope_meta: Optional[Dict[str, Any]],
    *,
    milestone_id: str,
    sid: str = "",
    label: str = "cache",
) -> None:
    if scope_meta is None:
        return
    if cached.get("milestone_id") != milestone_id or cached.get("scope_digest") != scope_meta["scope_digest"]:
        raise PermissionError(f"Scoped {label} invalidated by scope_digest or milestone_id mismatch")
    if sid and cached.get("staging_id") and cached.get("staging_id") != sid:
        raise PermissionError(f"Scoped {label} staging_id mismatch '{cached.get('staging_id')}' != '{sid}'")
    if cached.get("proposal_id") and cached.get("proposal_id") != scope_meta["canonical_proposal_id"]:
        raise PermissionError(f"Scoped {label} proposal_id mismatch '{cached.get('proposal_id')}' != '{scope_meta['canonical_proposal_id']}'")


def run_step(
    ws: Path,
    milestone_id: str,
    goal_key: str,
    step: str,
    goal_text: str = "",
    proposal_id: str = "",
    staging_id: str = "",
    test_targets: str = "",
    repair_json: str = "",
    dry_run_fixture: bool = False,
) -> Dict[str, Any]:
    if is_production_root(ws):
        raise PermissionError(f"Refusing self_dev_step execution against READ-ONLY production root '{ws}'.")
    template, scope_meta = _resolve_worker_template(ws, milestone_id, goal_key)
    run_dir = assert_dev_path_contained(ws / "data" / "self_dev_runs" / milestone_id, ws)
    run_dir.mkdir(parents=True, exist_ok=True)
    sid = staging_id or f"STAGE-{milestone_id}"
    test_list = [t.strip() for t in str(test_targets or "").split(",") if t.strip()] or None

    if scope_meta is not None:
        if step in ("bounded-repair", "promote-staged") or repair_json:
            raise PermissionError(f"Route '{step}' / repair_json blocked for scoped stage-only task '{milestone_id}'.")
        if proposal_id and proposal_id != scope_meta["canonical_proposal_id"]:
            raise PermissionError(f"Non-canonical proposal_id '{proposal_id}' != '{scope_meta['canonical_proposal_id']}'.")
        if staging_id and staging_id != scope_meta["canonical_staging_id"]:
            raise PermissionError(f"Non-canonical staging_id '{staging_id}' != '{scope_meta['canonical_staging_id']}'.")
        sid = scope_meta["canonical_staging_id"]
        if test_list is not None and test_list != [scope_meta["test_target"]]:
            raise PermissionError(f"Unapproved test_targets override {test_list} != [{scope_meta['test_target']}].")
        test_list = [scope_meta["test_target"]]

    if step == "provider-propose":
        if scope_meta is None or scope_meta.get("provider") != "groq_free" or not scope_meta.get("synthetic_only"):
            raise PermissionError("Free-provider proposal requires an exact synthetic-only scoped authorization.")
        from core.council.free_provider_adapters import (
            AdapterRequest, ChatMessage, GroqFreeAdapter, ReviewQuotaState,
            QuotaAwareIndependentReviewer, ProviderRequestError,
        )
        from core.economy.quota_recovery_controller import (
            QuotaExhaustionEvent, QuotaRecoveryController,
        )
        from core.self_dev.github_inbox import (
            release_remote_pilot_budget, mark_remote_pilot_budget_uncertain,
        )
        policy_path = ws / "config" / "groq_free_tier_policy.json"
        reviewer = QuotaAwareIndependentReviewer(
            GroqFreeAdapter(GroqFreeAdapter.default_config(default_model=scope_meta["model"])),
            policy_path=policy_path,
            max_retries=0,
        )
        reviewer.validate_billing_eligibility()
        recovery = QuotaRecoveryController(
            storage_path=ws / "data" / "economy" / "quota_recovery_state.json",
        )
        candidates = [
            ("antigravity", "gemini-4-hydrogen-low"),
            ("groq", scope_meta["model"]),
        ]
        selected = recovery.select_available_provider(candidates)
        if selected != ("groq", scope_meta["model"]):
            return {
                "status": "DEFERRED", "response": "", "model": scope_meta["model"],
                "usage": {"total_tokens": 0, "cost_usd": 0.0,
                          "usage_source": "persisted_quota_cooldown", "call_attempted": False},
                "quota_recovery": "ALTERNATE_NOT_ELIGIBLE", "selected_provider": selected,
            }
        quota = ReviewQuotaState(
            max_mission_requests=1,
            max_mission_tokens=min(2000, int(scope_meta["token_budget"])),
            state_path=ws / "data" / "council" / "groq_quota_state.json",
        )
        estimated_tokens = min(1000, quota.max_mission_tokens)
        if not quota.reserve(estimated_tokens):
            raise PermissionError("Free-provider quota reservation is unavailable; no request dispatched.")
        # Scope metadata, not caller text or workspace source, is the complete outbound payload.
        target = scope_meta["allowed_target_files"][0]
        target_exists = assert_dev_path_contained(ws / target, ws).is_file()
        edit_contract = (
            "The approved implementation target already exists; provide its exact single-anchor replacement contract."
            if target_exists else
            "The approved implementation target is absent; use operation='create_file', existing_file=false, "
            "baseline_sha256='__ABSENT__', and content."
        )
        prompt = (
            "[SYNTHETIC ONLY] Return one JSON object with keys proposal_id, title, description, category, "
            "target_files, diffs. Propose a minimal change only to this implementation target: "
            f"{target}. {edit_contract} Acceptance test is independently authored and frozen at "
            f"{scope_meta['test_target']}; never write or modify tests, configuration, gates, or runtime files. "
            f"Synthetic task: {scope_meta['title']}. Requirement: {scope_meta['description']}. "
            "Use the exact canonical proposal_id and exact allowed target list; diffs must contain only the implementation target. "
            "Return only JSON, no markdown. Do not request tools or include credentials."
        )
        adapter = reviewer.adapter
        try:
            response = adapter.invoke(AdapterRequest(
                messages=[
                    ChatMessage(role="system", content="Implement the explicitly scoped synthetic code proposal. Output JSON only."),
                    ChatMessage(role="user", content=prompt),
                ],
                model=scope_meta["model"], max_tokens=1200, estimated_cost_usd=0.0,
            ))
        except ProviderRequestError as exc:
            quota.reconcile(estimated_tokens, 0)
            if exc.status_code == 429:
                recovery.checkpoint_on_exhaustion(
                    task_id=scope_meta["task_id"],
                    state_snapshot={"scope_digest": scope_meta["scope_digest"], "synthetic_only": True},
                    event=QuotaExhaustionEvent(
                        provider="groq", model=scope_meta["model"],
                        reset_at=exc.reset_at, retry_after_seconds=exc.retry_after_seconds,
                        reason="live_http_429",
                    ),
                )
                return {
                    "status": "FAILED", "response": "", "model": scope_meta["model"],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                              "cost_usd": 0.0, "usage_source": "provider_429", "call_attempted": True},
                    "error": "provider_http_429_quota_rejection",
                    "provider_error": {"kind": "http", "status_code": 429,
                                        "retry_after_seconds": exc.retry_after_seconds,
                                        "reset_at": exc.reset_at},
                    "is_quota_error": True, "quota_recovery": "LIVE_PROVIDER_429_CHECKPOINTED",
                }
            mark_remote_pilot_budget_uncertain(ws, scope_meta["task_id"], "provider_outcome_uncertain")
            return {
                "status": "FAILED", "response": "", "model": scope_meta["model"],
                "usage": {"total_tokens": 0, "cost_usd": 0.0, "usage_source": "unknown",
                          "call_attempted": True, "usage_unknown": True},
                "error": "provider_http_outcome_unknown" if exc.status_code is not None else "provider_transport_outcome_unknown",
                "provider_error": {"kind": "http" if exc.status_code is not None else "transport",
                                    "status_code": exc.status_code, "retryable": bool(exc.retryable)},
                "is_quota_error": False, "quota_recovery": "UNCERTAIN_OUTCOME_HELD",
            }
        except Exception:
            quota.reconcile(estimated_tokens, 0)
            mark_remote_pilot_budget_uncertain(ws, scope_meta["task_id"], "provider_outcome_uncertain")
            raise

        actual = response.total_tokens or estimated_tokens
        quota.reconcile(estimated_tokens, actual)
        release_remote_pilot_budget(ws, scope_meta["task_id"])
        return {
            "status": "SUCCESS", "response": response.content, "model": response.model,
            "usage": {"prompt_tokens": response.prompt_tokens,
                      "completion_tokens": response.completion_tokens,
                      "total_tokens": actual, "cost_usd": 0.0,
                      "usage_source": "provider_response", "call_attempted": True},
            "provider": "groq_free", "is_quota_error": False,
            "scope_digest": scope_meta["scope_digest"],
        }

    if step == "context":
        out_path = assert_dev_path_contained(run_dir / "context_and_proposal.json", ws)
        if out_path.exists():
            cached = json.loads(out_path.read_text(encoding="utf-8"))
            _assert_scoped_cache_valid(cached, scope_meta, milestone_id=milestone_id, label="context")
            cached["reused_cached_step"] = True
            return cached

        db_path = assert_dev_path_contained(ws / "data" / "memory_index" / "index.db", ws)
        mem = MemoryIndex(db_path=str(db_path))
        indexed_files: List[Dict[str, Any]] = []
        for rel in template.allowed_target_files:
            fpath = assert_dev_path_contained(ws / rel, ws)
            if fpath.exists():
                content = fpath.read_text(encoding="utf-8")
                mem.upsert_record(
                    namespace=f"self_dev_{goal_key}",
                    source_path=rel,
                    content=content,
                    trust_level="retrieved_workspace",
                )
                indexed_files.append(
                    {
                        "path": rel,
                        "sha256": compute_sha256(fpath),
                        "line_count": len(content.splitlines()),
                        "symbols": _inspect_python_symbols(fpath),
                    }
                )

        packaged = mem.package_context(
            query=goal_text or template.title,
            namespace=f"self_dev_{goal_key}",
            max_chars=1600,
            limit=4,
        )
        gate = FounderApprovalGate(workspace_root=str(ws))
        reusable = find_reusable_proposal(
            gate=gate,
            allowed_targets=template.allowed_target_files,
            preferred_proposal_id=template.preferred_proposal_id,
        )
        result = {
            "status": "SUCCESS",
            "step": "context",
            "milestone_id": milestone_id,
            "goal_key": goal_key,
            "indexed_targets": indexed_files,
            "retrieved_context_sources": packaged.get("sources", []),
            "retrieved_context_count": packaged.get("included_count", 0),
            "reused_proposal_id": reusable.proposal_id if reusable else None,
            "reused_proposal_status": reusable.status.value if reusable else None,
            "scope_digest": scope_meta["scope_digest"] if scope_meta else None,
            "total_tokens": 0,
            "usage_source": "zero_model",
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(out_path, result)
        return result

    if step == "recover-proposal":
        out_path = assert_dev_path_contained(run_dir / "proposal_recovery.json", ws)
        if out_path.exists():
            cached = json.loads(out_path.read_text(encoding="utf-8"))
            _assert_scoped_cache_valid(cached, scope_meta, milestone_id=milestone_id, label="recover-proposal")
            cached["reused_cached_step"] = True
            return cached

        gate = FounderApprovalGate(workspace_root=str(ws))
        if scope_meta is not None:
            _verify_scoped_proposal_file(ws, scope_meta["canonical_proposal_id"], scope_meta)
        reusable = find_reusable_proposal(
            gate=gate,
            allowed_targets=template.allowed_target_files,
            preferred_proposal_id=proposal_id or template.preferred_proposal_id,
        )
        if reusable is None:
            raise FileNotFoundError(f"Expected reusable proposal '{proposal_id}' not found or ineligible.")

        result = {
            "status": "SUCCESS",
            "step": "recover-proposal",
            "milestone_id": milestone_id,
            "proposal_id": reusable.proposal_id,
            "proposal_status": reusable.status.value,
            "founder_approved": reusable.founder_approved,
            "target_files": reusable.target_files,
            "model_calls_avoided": 1,
            "total_tokens": 0,
            "usage_source": "zero_model",
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(out_path, result)
        return result

    if step == "validate-preview":
        preview_dir = assert_dev_path_contained(run_dir / "preview", ws)
        bundle_path = assert_dev_path_contained(preview_dir / "preview_bundle.json", ws)
        if bundle_path.exists():
            cached = json.loads(bundle_path.read_text(encoding="utf-8"))
            _assert_scoped_cache_valid(cached, scope_meta, milestone_id=milestone_id, label="validate-preview")
            cached["status"] = "SUCCESS"
            cached["reused_cached_step"] = True
            return cached

        gate = FounderApprovalGate(workspace_root=str(ws))
        pid = proposal_id or (scope_meta["canonical_proposal_id"] if scope_meta else "")
        if pid:
            pfile = gate.proposals_dir / f"{pid}.json"
            if not pfile.exists():
                _extract_and_submit_proposal_from_receipt(
                    ws=ws,
                    milestone_id=milestone_id,
                    proposal_id=pid,
                    template=template,
                    gate=gate,
                )
        else:
            found = find_reusable_proposal(
                gate=gate,
                allowed_targets=template.allowed_target_files,
                preferred_proposal_id=template.preferred_proposal_id,
            )
            if found is None:
                prop = _extract_and_submit_proposal_from_receipt(
                    ws=ws,
                    milestone_id=milestone_id,
                    proposal_id=f"PROP-{milestone_id}",
                    template=template,
                    gate=gate,
                )
                pid = prop.proposal_id
            else:
                pid = found.proposal_id

        if scope_meta is not None:
            _verify_scoped_proposal_file(ws, pid, scope_meta)
        pipeline = IsolatedPatchPipeline(workspace_root=str(ws))
        preview = pipeline.preview_proposal(
            pid,
            preview_dir=preview_dir,
            allowed_targets=list(template.allowed_target_files),
            allow_new_files=True,
        )
        preview["status"] = "SUCCESS"
        preview["step"] = "validate-preview"
        preview["milestone_id"] = milestone_id
        if scope_meta is not None:
            preview["scope_digest"] = scope_meta["scope_digest"]
            _atomic_write_json(bundle_path, preview)
        return preview

    if step == "isolated-stage-test":
        report_path = assert_dev_path_contained(run_dir / "stage_test_report.json", ws)
        if report_path.exists():
            cached = json.loads(report_path.read_text(encoding="utf-8"))
            _assert_scoped_cache_valid(cached, scope_meta, milestone_id=milestone_id, sid=sid, label="isolated-stage-test")
            if cached.get("status") == "SUCCESS":
                if scope_meta is not None:
                    cached_te = cached.get("test_execution") or {}
                    if cached_te.get("test_targets") != [scope_meta["test_target"]]:
                        raise PermissionError("Scoped cached stage report test_targets mismatch")
                    _verify_scoped_proposal_file(ws, cached.get("proposal_id", ""), scope_meta)
                cached["reused_cached_step"] = True
                return cached

        pid = scope_meta["canonical_proposal_id"] if scope_meta is not None else _load_proposal_id(ws, goal_key, proposal_id)
        if scope_meta is not None:
            _verify_scoped_proposal_file(ws, pid, scope_meta)
        pipeline = IsolatedPatchPipeline(workspace_root=str(ws))
        bundle_file = pipeline.staging_base / sid / "patch_bundle.json"
        if bundle_file.exists():
            if scope_meta is not None:
                bdata = json.loads(bundle_file.read_text(encoding="utf-8"))
                mfile = pipeline.staging_base / sid / "manifest_sha256.json"
                if bdata.get("proposal_id") != pid or not mfile.is_file():
                    raise PermissionError("Existing staged bundle fails scoped proposal/manifest verification")
                mdata = json.loads(mfile.read_text(encoding="utf-8"))
                if not set(mdata.get("target_files") or []).issubset(set(scope_meta["allowed_target_files"])):
                    raise PermissionError("Existing staged manifest target_files exceed scoped allowlist")
            staged = pipeline.execute_isolated_tests(sid, test_targets=test_list)
        else:
            staged = pipeline.stage_proposal(
                pid,
                staging_id=sid,
                dry_run_fixture=dry_run_fixture,
                run_isolated_tests=True,
                test_targets=test_list,
                allow_new_files=True,
                allowed_targets=(list(template.allowed_target_files) if scope_meta is not None else None),
            )

        passed = bool(staged.test_execution.get("passed")) and bool(staged.trusted_source_untouched)
        if passed:
            gate = FounderApprovalGate(workspace_root=str(ws))
            pfile = gate.proposals_dir / f"{pid}.json"
            if pfile.exists():
                try:
                    pdata = json.loads(pfile.read_text(encoding="utf-8"))
                    if pdata.get("status") == ProposalStatus.DRAFT.value:
                        pdata["status"] = ProposalStatus.AWAITING_APPROVAL.value
                    pdata["test_results"] = {
                        "sandbox_test_passed": True,
                        "isolation_mode": staged.test_execution.get("isolation_mode"),
                        "staging_id": sid,
                        "tested_at": datetime.now(timezone.utc).isoformat(),
                    }
                    _atomic_write_json(pfile, pdata)
                except Exception:
                    pass

        initial_test_execution = dict(staged.test_execution)
        repair_attempts_used = 0
        if not passed and repair_json:
            rj_path = assert_dev_path_contained(Path(repair_json), ws)
            repairs_payload = json.loads(rj_path.read_text(encoding="utf-8"))
            attempts = repairs_payload if isinstance(repairs_payload, list) else [repairs_payload]
            if len(attempts) > 2:
                raise ValueError("Bounded repair limit exceeded (maximum 2 repair attempts).")
            for idx, repair_diffs in enumerate(attempts, 1):
                repair_attempts_used = idx
                pipeline.apply_repair_diffs(sid, repair_diffs)
                staged = pipeline.execute_isolated_tests(sid, test_targets=test_list)
                passed = bool(staged.test_execution.get("passed")) and bool(staged.trusted_source_untouched)
                if passed:
                    gate = FounderApprovalGate(workspace_root=str(ws))
                    pfile = gate.proposals_dir / f"{pid}.json"
                    if pfile.exists():
                        try:
                            pdata = json.loads(pfile.read_text(encoding="utf-8"))
                            if pdata.get("status") == ProposalStatus.DRAFT.value:
                                pdata["status"] = ProposalStatus.AWAITING_APPROVAL.value
                            pdata["test_results"] = {
                                "sandbox_test_passed": True,
                                "isolation_mode": staged.test_execution.get("isolation_mode"),
                                "staging_id": sid,
                                "tested_at": datetime.now(timezone.utc).isoformat(),
                            }
                            _atomic_write_json(pfile, pdata)
                        except Exception:
                            pass
                    break
                if passed:
                    break

        report = {
            "status": "SUCCESS" if passed else "FAILED",
            "step": "isolated-stage-test",
            "milestone_id": milestone_id,
            "staging_id": sid,
            "proposal_id": pid,
            "scope_digest": scope_meta["scope_digest"] if scope_meta else None,
            "dry_run_fixture": staged.dry_run_fixture,
            "bundle_path": staged.bundle_path,
            "snapshot_root": staged.snapshot_root,
            "isolation_mode": staged.test_execution.get("isolation_mode"),
            "appcontainer_sid": staged.test_execution.get("appcontainer_sid"),
            "capability_count": staged.test_execution.get("capability_count", 0),
            "acl_revoked": bool(staged.test_execution.get("acl_revoked")),
            "trusted_source_untouched": staged.trusted_source_untouched,
            "initial_test_execution": initial_test_execution,
            "repair_attempts_used": repair_attempts_used,
            "test_execution": staged.test_execution,
            "total_tokens": 0,
            "usage_source": "zero_model",
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(report_path, report)
        if not passed:
            raise RuntimeError(
                f"Isolated AppContainer test execution failed for '{sid}': "
                f"{staged.test_execution.get('status')} rc={staged.test_execution.get('returncode')}"
            )
        return report

    if step == "bounded-repair":
        stage_report_path = assert_dev_path_contained(run_dir / "stage_test_report.json", ws)
        repair_report_path = assert_dev_path_contained(run_dir / "repair_report.json", ws)
        if stage_report_path.exists():
            sr = json.loads(stage_report_path.read_text(encoding="utf-8"))
            if sr.get("status") == "SUCCESS":
                res = {
                    "status": "SUCCESS",
                    "step": "bounded-repair",
                    "milestone_id": milestone_id,
                    "staging_id": sid,
                    "repaired": False,
                    "reason": "stage_test_already_passed",
                    "total_tokens": 0,
                    "usage_source": "zero_model",
                }
                _atomic_write_json(repair_report_path, res)
                return res

        if not repair_json:
            raise ValueError("bounded-repair requires --repair-json when initial isolated tests did not pass.")
        rj_path = assert_dev_path_contained(Path(repair_json), ws)
        repairs_payload = json.loads(rj_path.read_text(encoding="utf-8"))
        attempts = repairs_payload if isinstance(repairs_payload, list) else [repairs_payload]
        if len(attempts) > 2:
            raise ValueError("Bounded repair limit exceeded (maximum 2 repair attempts).")

        pipeline = IsolatedPatchPipeline(workspace_root=str(ws))
        last_staged = None
        attempt_idx = 0
        for idx, repair_diffs in enumerate(attempts, 1):
            attempt_idx = idx
            pipeline.apply_repair_diffs(sid, repair_diffs)
            last_staged = pipeline.execute_isolated_tests(sid, test_targets=test_list)
            if last_staged.test_execution.get("passed"):
                break

        passed = bool(last_staged and last_staged.test_execution.get("passed")) and bool(
            last_staged and last_staged.trusted_source_untouched
        )
        res = {
            "status": "SUCCESS" if passed else "FAILED",
            "step": "bounded-repair",
            "milestone_id": milestone_id,
            "staging_id": sid,
            "repaired": True,
            "attempts_used": attempt_idx,
            "max_attempts": 2,
            "test_execution": last_staged.test_execution if last_staged else {},
            "trusted_source_untouched": last_staged.trusted_source_untouched if last_staged else True,
            "total_tokens": 0,
            "usage_source": "zero_model",
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(repair_report_path, res)
        if not passed:
            raise RuntimeError(f"Bounded repair exhausted ({attempt_idx}/2 attempts) without passing sandbox tests.")
        return res

    if step == "verify-sandbox-evidence":
        ev_path = assert_dev_path_contained(run_dir / "evidence_verified.json", ws)
        if ev_path.exists():
            cached = json.loads(ev_path.read_text(encoding="utf-8"))
            _assert_scoped_cache_valid(cached, scope_meta, milestone_id=milestone_id, sid=sid, label="verify-sandbox-evidence")
            cached["reused_cached_step"] = True
            return cached

        pipeline = IsolatedPatchPipeline(workspace_root=str(ws))
        bundle_path = assert_dev_path_contained(pipeline.staging_base / sid / "patch_bundle.json", ws)
        if not bundle_path.exists():
            raise FileNotFoundError(f"Expected staged bundle at '{bundle_path}'.")
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        te = bundle.get("test_execution") or {}
        if not (
            te.get("tests_executed") is True
            and te.get("passed") is True
            and te.get("isolation_mode") == "WINDOWS_APPCONTAINER"
            and te.get("acl_revoked") is True
            and bundle.get("trusted_source_untouched") is True
        ):
            raise RuntimeError(
                f"Sandbox evidence verification failed for '{sid}': test_execution={te.get('status')}, "
                f"acl_revoked={te.get('acl_revoked')}, trusted_untouched={bundle.get('trusted_source_untouched')}"
            )
        ev = {
            "status": "SUCCESS",
            "step": "verify-sandbox-evidence",
            "milestone_id": milestone_id,
            "staging_id": sid,
            "proposal_id": bundle.get("proposal_id"),
            "scope_digest": scope_meta["scope_digest"] if scope_meta else None,
            "isolation_mode": te.get("isolation_mode"),
            "acl_revoked": te.get("acl_revoked"),
            "trusted_source_untouched": bundle.get("trusted_source_untouched"),
            "peak_job_memory_bytes": te.get("peak_job_memory_bytes"),
            "total_tokens": 0,
            "usage_source": "zero_model",
            "verified_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(ev_path, ev)
        return ev

    if step == "promote-staged":
        promo_path = assert_dev_path_contained(run_dir / "promotion_report.json", ws)
        if promo_path.exists():
            cached = json.loads(promo_path.read_text(encoding="utf-8"))
            cached["reused_cached_step"] = True
            return cached

        pipeline = IsolatedPatchPipeline(workspace_root=str(ws))
        promo = pipeline.promote_staged_bundle(sid)
        promo_out = {
            **promo,
            "promotion_status": promo.get("status"),
            "status": "SUCCESS",
            "step": "promote-staged",
            "milestone_id": milestone_id,
            "total_tokens": 0,
            "usage_source": "zero_model",
        }
        _atomic_write_json(promo_path, promo_out)
        return promo_out

    raise ValueError(f"Unknown self_dev_step '{step}'.")


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MILO M12/M15 Bounded Self-Dev Deterministic Step Worker")
    parser.add_argument("--workspace", default=ACTIVE_WORKSPACE_ROOT)
    parser.add_argument("--milestone-id", required=True)
    parser.add_argument("--goal-key", required=True)
    parser.add_argument(
        "--step",
        required=True,
        choices=(
            "context",
            "provider-propose",
            "recover-proposal",
            "validate-preview",
            "isolated-stage-test",
            "bounded-repair",
            "verify-sandbox-evidence",
            "promote-staged",
        ),
    )
    parser.add_argument("--goal-text", default="")
    parser.add_argument("--proposal-id", default="")
    parser.add_argument("--staging-id", default="")
    parser.add_argument("--test-targets", default="")
    parser.add_argument("--repair-json", default="")
    parser.add_argument("--dry-run-fixture", action="store_true", default=False)
    args = parser.parse_args(argv)

    result = run_step(
        ws=Path(args.workspace).resolve(),
        milestone_id=args.milestone_id,
        goal_key=args.goal_key,
        step=args.step,
        goal_text=args.goal_text,
        proposal_id=args.proposal_id,
        staging_id=args.staging_id,
        test_targets=args.test_targets,
        repair_json=args.repair_json,
        dry_run_fixture=args.dry_run_fixture,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

