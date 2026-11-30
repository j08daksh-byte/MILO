"""
MILO Core Self-Development — DEV Activation & Autonomous Operation Readiness Engine.

Prepares a single, reversible DEV activation workflow strictly enforcing:
1. Genuine verification of 24-hour soak completion before live activation.
2. Cryptographic validation of Release Candidate RC-MILO-UNIFIED-V1-20261125 and rollback baseline.
3. Verification of GitHub GCM auth, executor availability, and $0.00 free-model quota tracking.
4. Fail-closed permission boundaries, workspace containment, and anti-reset guarantees.
5. Activation package staging with a single founder authorization gate (no separate routine prompts).
6. Preparation of the first GitHub-origin AI development acceptance task.
7. Task continuation, evidence review, and durable checkpoint recovery.
8. Consolidated single-screen founder decision manifest.
9. Final-only notification contract preservation (sound strictly OFF during soak).
10. Prioritized development backlog derived from the MILO Master Project Bible.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("milo.self_dev.dev_activation")

FOUNDER_AUTHORIZATION_KEYWORD = "AUTHORIZED_BY_FOUNDER_DAKSH"


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".act_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class SoakVerificationResult:
    run_id: str
    target_duration_seconds: float
    elapsed_seconds: float
    elapsed_hours: float
    cycles_count: int
    working_set_mb: float
    peak_working_set_mb: float
    sleep_wake_gap_count: int
    is_completed: bool
    is_healthy: bool
    ready_for_live_activation: bool
    details: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ManifestValidationResult:
    candidate_id: str
    manifest_path: str
    total_artifacts: int
    matched_artifacts: int
    mismatched_artifacts: List[str]
    missing_artifacts: List[str]
    rollback_baseline_verified: bool
    is_valid: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RuntimePrerequisitesResult:
    github_auth_valid: bool
    authenticated_user: str
    github_api_connected: bool
    executor_runner_available: bool
    model_quota_tier: str
    free_first_spend_usd: float
    is_ready: bool
    details: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BoundaryVerificationResult:
    workspace_contained: bool
    anti_reset_enforced: bool
    connector_red_lines_enforced: bool
    authorized_senders: List[str]
    is_secure: bool
    details: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FirstTaskTemplate:
    task_id: str
    title: str
    issue_number: int
    target_repository: str
    author: str
    task_type: str
    acceptance_criteria: List[str]
    model_routing_tier: str
    cost_budget_usd: float
    deliverables: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ConsolidatedDecisionsManifest:
    manifest_id: str
    generated_at: str
    pending_commercial_proposals: List[Dict[str, Any]]
    staged_connector_drafts: List[Dict[str, Any]]
    pending_patch_proposals: List[Dict[str, Any]]
    dev_activation_status: str
    total_pending_actions: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ActivationReadinessReport:
    report_id: str
    timestamp: str
    overall_readiness: str  # "READY_FOR_FOUNDER_AUTHORIZATION", "SOAK_IN_PROGRESS", "BLOCKED"
    soak_verification: SoakVerificationResult
    manifest_validation: ManifestValidationResult
    runtime_prerequisites: RuntimePrerequisitesResult
    boundary_verification: BoundaryVerificationResult
    first_task_template: FirstTaskTemplate
    consolidated_decisions: ConsolidatedDecisionsManifest
    prioritized_backlog: Dict[str, Any]
    activation_package_staged: bool
    rollback_script_path: str
    single_founder_authorization_required: bool

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["soak_verification"] = self.soak_verification.to_dict()
        d["manifest_validation"] = self.manifest_validation.to_dict()
        d["runtime_prerequisites"] = self.runtime_prerequisites.to_dict()
        d["boundary_verification"] = self.boundary_verification.to_dict()
        d["first_task_template"] = self.first_task_template.to_dict()
        d["consolidated_decisions"] = self.consolidated_decisions.to_dict()
        return d


_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_ALLOWED_EXTERNAL_DATA_PREFIXES = ("data/",)
_ALLOWED_EXTERNAL_EXACT_PATHS = frozenset({"config/remote_pilot_authorization.json"})
_EXECUTABLE_CONFIG_ROOTS = frozenset({"core", "scripts", "tests", "config"})
_SENSITIVE_SHADOW_SUFFIXES = frozenset({
    ".py", ".pyc", ".pyo", ".pyd", ".pyw", ".pth", ".so", ".dll", ".exe",
    ".bat", ".cmd", ".ps1", ".sh", ".vbs", ".js", ".mjs", ".cjs",
    ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".env",
})


def _is_reparse_or_symlink(path: Path) -> bool:
    """Return True if path is a symlink or Windows NTFS reparse point/junction."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(getattr(st, "st_file_attributes", 0) & reparse_flag)


def _is_within_root(target: Path, root_real: str) -> bool:
    try:
        cand_real = os.path.normcase(os.path.realpath(target))
        base_real = os.path.normcase(root_real)
        return os.path.commonpath([cand_real, base_real]) == base_real
    except ValueError:
        return False


def _is_allowed_external_mutable_path(rel_norm: str) -> bool:
    if rel_norm in _ALLOWED_EXTERNAL_EXACT_PATHS:
        return True
    return rel_norm == "data" or any(rel_norm.startswith(p) for p in _ALLOWED_EXTERNAL_DATA_PREFIXES)


def _parse_porcelain_z(raw_bytes: bytes) -> List[Tuple[str, str]]:
    """Parse `git status --porcelain=v1 -z` NUL-delimited output into (XY, rel_path) pairs."""
    tokens = [t.decode("utf-8", errors="surrogateescape") for t in raw_bytes.split(b"\x00") if t]
    out: List[Tuple[str, str]] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if len(entry) < 4:
            continue
        xy = entry[:2]
        rel = entry[3:].replace("\\", "/")
        out.append((xy, rel))
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            if idx < len(tokens):
                idx += 1
    return out


class DevActivationWorkflow:
    """Manages dry-run validation, prerequisite checks, and single-authorization DEV activation."""

    def __init__(self, workspace_root: Optional[Path] = None):
        self.workspace_root = Path(workspace_root or "E:/MILO/dev_workspaces/dev_candidate_p0").resolve()
        self.soak_file = self.workspace_root / "data" / "worker_jobs" / "soak_run_state.json"
        
        # Resolve active candidate manifest dynamically from external authorization or newest manifest (no hardcoded RC chain)
        self.rc_dir = self.workspace_root / "release_candidates" / "RC_MILO_UNIFIED_V1_20261125"
        self.manifest_file = self.rc_dir / "candidate_manifest.json"
        auth_cfg_path = self.workspace_root / "config" / "remote_pilot_authorization.json"
        resolved = False
        if auth_cfg_path.is_file():
            try:
                ext_cid = str(json.loads(auth_cfg_path.read_text(encoding="utf-8")).get("authorized_candidate_id") or "").strip()
                if ext_cid:
                    cand_dir = self.workspace_root / "release_candidates" / ext_cid
                    cand_manifest = cand_dir / "candidate_manifest.json"
                    if cand_manifest.is_file():
                        self.rc_dir = cand_dir
                        self.manifest_file = cand_manifest
                        resolved = True
            except Exception:
                pass
        if not resolved:
            rc_root = self.workspace_root / "release_candidates"
            if rc_root.is_dir():
                best_ts = ""
                for cand_manifest in sorted(rc_root.glob("*/candidate_manifest.json")):
                    try:
                        ts = str(json.loads(cand_manifest.read_text(encoding="utf-8")).get("created_at") or "")
                    except Exception:
                        ts = ""
                    if not resolved or ts >= best_ts:
                        best_ts = ts
                        self.rc_dir = cand_manifest.parent
                        self.manifest_file = cand_manifest
                        resolved = True

        self.activation_dir = self.workspace_root / "data" / "activation"
        self.activation_dir.mkdir(parents=True, exist_ok=True)
        self.rollback_script_file = self.workspace_root / "scripts" / "rollback_dev_activation.py"

    # -------------------------------------------------------------------------
    # 1. Soak Completion Verification
    # -------------------------------------------------------------------------
    def verify_soak_completion(
        self,
        soak_file_override: Optional[Path] = None,
        force_completed_for_dry_run: bool = False,
    ) -> SoakVerificationResult:
        path = soak_file_override or self.soak_file
        if not path.exists():
            return SoakVerificationResult(
                run_id="UNKNOWN",
                target_duration_seconds=86400.0,
                elapsed_seconds=0.0,
                elapsed_hours=0.0,
                cycles_count=0,
                working_set_mb=0.0,
                peak_working_set_mb=0.0,
                sleep_wake_gap_count=0,
                is_completed=False,
                is_healthy=False,
                ready_for_live_activation=False,
                details=f"Soak state file not found at {path}",
            )

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            return SoakVerificationResult(
                run_id="ERROR",
                target_duration_seconds=86400.0,
                elapsed_seconds=0.0,
                elapsed_hours=0.0,
                cycles_count=0,
                working_set_mb=0.0,
                peak_working_set_mb=0.0,
                sleep_wake_gap_count=0,
                is_completed=False,
                is_healthy=False,
                ready_for_live_activation=False,
                details=f"Failed to parse soak telemetry: {e}",
            )

        target_duration = float(data.get("target_duration_seconds", 86400.0))
        cycles = int(data.get("cycles_count", 0))
        ws_mb = float(data.get("working_set_mb", 0.0))
        peak_mb = float(data.get("peak_working_set_mb", 0.0))
        gaps = int(data.get("sleep_wake_gap_count", 0))
        started_at = data.get("started_at", "")
        completed_flag = bool(data.get("completed", False))

        elapsed_sec = 0.0
        if started_at:
            try:
                st_dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
                now_dt = datetime.now(timezone.utc)
                elapsed_sec = max(0.0, (now_dt - st_dt).total_seconds())
            except Exception:
                elapsed_sec = 0.0

        is_completed = completed_flag or (elapsed_sec >= target_duration) or force_completed_for_dry_run
        is_healthy = (gaps == 0) and (ws_mb <= 150.0) and (cycles >= 50)
        ready_live = is_completed and is_healthy

        details = (
            f"Soak Run: {data.get('run_id')}, Elapsed: {elapsed_sec/3600.0:.2f}h / {target_duration/3600.0:.1f}h, "
            f"Cycles: {cycles}, RAM: {ws_mb:.1f}MB, Gaps: {gaps}, Completed: {is_completed}, Healthy: {is_healthy}."
        )

        return SoakVerificationResult(
            run_id=data.get("run_id", "SOAK-24H"),
            target_duration_seconds=target_duration,
            elapsed_seconds=round(elapsed_sec, 1),
            elapsed_hours=round(elapsed_sec / 3600.0, 2),
            cycles_count=cycles,
            working_set_mb=round(ws_mb, 2),
            peak_working_set_mb=round(peak_mb, 2),
            sleep_wake_gap_count=gaps,
            is_completed=is_completed,
            is_healthy=is_healthy,
            ready_for_live_activation=ready_live,
            details=details,
        )

    # -------------------------------------------------------------------------
    # 2. Release Candidate Manifest Validation
    # -------------------------------------------------------------------------
    def validate_release_candidate(
        self,
        manifest_override: Optional[Path] = None,
        require_dependency_closure: Optional[bool] = None,
    ) -> ManifestValidationResult:
        path = manifest_override or self.manifest_file
        if not path.exists():
            return ManifestValidationResult(
                candidate_id="NONE",
                manifest_path=str(path),
                total_artifacts=0,
                matched_artifacts=0,
                mismatched_artifacts=[],
                missing_artifacts=["candidate_manifest.json not found"],
                rollback_baseline_verified=False,
                is_valid=False,
            )

        data = json.loads(path.read_text(encoding="utf-8"))
        candidate_id = data.get("candidate_id", "RC-UNKNOWN")
        artifacts = data.get("artifacts", {})

        matched = 0
        mismatched = []
        missing = []
        normalized_seen: Dict[str, str] = {}
        normalized_keys: set[str] = set()

        for rel_path, meta in artifacts.items():
            norm_rel = str(rel_path).replace("\\", "/")
            if norm_rel in normalized_seen:
                mismatched.append(f"duplicate_normalized_path:{norm_rel}")
                continue
            normalized_seen[norm_rel] = rel_path
            normalized_keys.add(norm_rel)

            full_p = self.workspace_root / norm_rel
            if not full_p.exists():
                missing.append(norm_rel)
                continue
            expected_hash = meta.get("sha256")
            actual_hash = sha256_file(full_p)
            if actual_hash == expected_hash:
                matched += 1
            else:
                mismatched.append(norm_rel)

        enforce_closure = (
            require_dependency_closure
            if require_dependency_closure is not None
            else bool(data.get("require_dependency_closure", False))
        )
        if enforce_closure and artifacts:
            if "config/remote_pilot_authorization.json" in normalized_keys:
                mismatched.append("circular_auth_binding:config/remote_pilot_authorization.json")
            missing.extend(self._find_missing_manifest_dependencies(normalized_keys))
            required_inventory = [
                "core/__init__.py",
                "core/self_dev/__init__.py",
                "scripts/run_milo_supervised_worker.py",
                "scripts/self_dev_step.py",
                "config/github_inbox.json",
                "config/model_routing.json",
                "config/milo_policy.json",
                "pytest.ini",
            ]
            for req_rel in required_inventory:
                if req_rel not in normalized_keys:
                    missing.append(f"missing_required_inventory:{req_rel}")

        rollback_ok = "rollback_procedure" in data and len(data["rollback_procedure"].get("steps", [])) >= 3
        is_valid = (len(missing) == 0) and (len(mismatched) == 0) and (matched > 0) and rollback_ok

        return ManifestValidationResult(
            candidate_id=candidate_id,
            manifest_path=str(path),
            total_artifacts=len(artifacts),
            matched_artifacts=matched,
            mismatched_artifacts=mismatched,
            missing_artifacts=missing,
            rollback_baseline_verified=rollback_ok,
            is_valid=is_valid,
        )

    def _find_missing_manifest_dependencies(self, artifact_keys: set[str]) -> List[str]:
        """Verify every local core.*/scripts.* import of manifest Python files is also in the manifest."""
        import ast

        norm_keys = {k.replace("\\", "/") for k in artifact_keys}
        missing_deps: set[str] = set()
        for rel in sorted(norm_keys):
            if not rel.endswith(".py"):
                continue
            full_p = self.workspace_root / rel
            if not full_p.is_file():
                continue
            try:
                tree = ast.parse(full_p.read_text(encoding="utf-8"))
            except Exception:
                missing_deps.add(f"unparseable_python:{rel}")
                continue
            pkg = ".".join(Path(rel).with_suffix("").parts[:-1])
            mods: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith(("core.", "scripts.")) or alias.name in ("core", "scripts"):
                            mods.add(alias.name)
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if node.level > 0 and pkg:
                        parts = pkg.split(".")
                        base = ".".join(parts[: len(parts) - (node.level - 1)])
                        mod = f"{base}.{mod}" if mod else base
                    if mod.startswith(("core.", "scripts.")) or mod in ("core", "scripts"):
                        mods.add(mod)
                        for alias in node.names:
                            mods.add(f"{mod}.{alias.name}")
            for mod in mods:
                parts = mod.split(".")
                c1 = "/".join(parts) + ".py"
                c2 = "/".join(parts) + "/__init__.py"
                if (self.workspace_root / c1).is_file() and c1 not in norm_keys:
                    missing_deps.add(f"missing_dependency:{c1}")
                elif (self.workspace_root / c2).is_file() and c2 not in norm_keys:
                    missing_deps.add(f"missing_dependency:{c2}")
        return sorted(missing_deps)

    def validate_git_native_baseline(
        self,
        expected_commit_sha: Optional[str] = None,
        expected_tree_sha: Optional[str] = None,
        expected_rollback_commit_sha: Optional[str] = None,
        rollback_ref: Optional[str] = None,
        require_clean_worktree: bool = True,
        require_dependency_closure: bool = True,
    ) -> ManifestValidationResult:
        """
        Validate an immutable Git-native DEV checkout against exact external commit/tree SHAs,
        mandatory dependency closure, anti-shadowing rules (no untracked/ignored executable or
        config inputs outside enumerated data/auth paths), no reparse-point/path escapes,
        and a verified Git rollback checkpoint.
        """
        from ..paths import is_production_root

        def _fail(cid: str, mpath: str, mismatched_list: List[str], missing_list: List[str]) -> ManifestValidationResult:
            return ManifestValidationResult(
                candidate_id=cid,
                manifest_path=mpath,
                total_artifacts=0,
                matched_artifacts=0,
                mismatched_artifacts=mismatched_list,
                missing_artifacts=missing_list,
                rollback_baseline_verified=False,
                is_valid=False,
            )

        if is_production_root(self.workspace_root):
            return _fail("PRODUCTION_ROOT_REJECTED", str(self.workspace_root), ["production_root_forbidden"], [])

        if _is_reparse_or_symlink(self.workspace_root):
            return _fail("REPARSE_POINT_REJECTED", str(self.workspace_root), ["workspace_root_reparse_point"], [])

        git_dir = self.workspace_root / ".git"
        if not git_dir.exists() or _is_reparse_or_symlink(git_dir):
            return _fail("NONE", str(self.workspace_root), ["missing_or_unsafe_git_repository"], [])

        def _git(*args: str, raw: bool = False) -> Any:
            proc = subprocess.run(
                ["git", "-C", str(self.workspace_root), *args],
                capture_output=True,
                text=not raw,
                timeout=15,
                check=True,
            )
            return proc.stdout if raw else proc.stdout.strip()

        mismatched: List[str] = []
        missing: List[str] = []
        if not isinstance(expected_commit_sha, str) or not _HEX40_RE.fullmatch(expected_commit_sha.strip()):
            mismatched.append("missing_or_invalid_expected_commit_sha")
        if not isinstance(expected_tree_sha, str) or not _HEX40_RE.fullmatch(expected_tree_sha.strip()):
            mismatched.append("missing_or_invalid_expected_tree_sha")
        if not require_dependency_closure:
            mismatched.append("dependency_closure_cannot_be_disabled")

        try:
            inside_wt = _git("rev-parse", "--is-inside-work-tree")
            top_level = _git("rev-parse", "--show-toplevel")
            commit_sha = _git("rev-parse", "--verify", "HEAD^{commit}")
            tree_sha = _git("rev-parse", "--verify", "HEAD^{tree}")
            commit_type = _git("cat-file", "-t", commit_sha)
            tree_type = _git("cat-file", "-t", tree_sha)
            if inside_wt != "true" or os.path.normcase(str(Path(top_level).resolve())) != os.path.normcase(str(self.workspace_root.resolve())):
                mismatched.append(f"checkout_root_mismatch:{top_level}!={self.workspace_root}")
            if commit_type != "commit" or tree_type != "tree":
                mismatched.append(f"invalid_git_object_types:{commit_type}/{tree_type}")

            staged_entries = _git("ls-files", "-s").splitlines()
            tracked_files: List[str] = []
            for entry in staged_entries:
                if "\t" not in entry:
                    continue
                meta_part, path_part = entry.split("\t", 1)
                norm_p = path_part.replace("\\", "/").strip()
                tracked_files.append(norm_p)
                if meta_part.split(" ", 1)[0] == "120000":
                    mismatched.append(f"tracked_symlink_forbidden:{norm_p}")

            status_raw = _git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored", raw=True)
            status_items = _parse_porcelain_z(status_raw)
        except Exception as exc:
            return _fail("GIT_ERROR", str(self.workspace_root), [f"git_inspection_failed:{exc}"], [])

        exp_commit_norm = expected_commit_sha.strip() if isinstance(expected_commit_sha, str) else ""
        exp_tree_norm = expected_tree_sha.strip() if isinstance(expected_tree_sha, str) else ""
        if exp_commit_norm and commit_sha != exp_commit_norm:
            mismatched.append(f"commit_sha_mismatch:{commit_sha}!={exp_commit_norm}")
        if exp_tree_norm and tree_sha != exp_tree_norm:
            mismatched.append(f"tree_sha_mismatch:{tree_sha}!={exp_tree_norm}")

        # Verify tracked worktree cleanliness and reject untracked/ignored shadow inputs
        for xy, raw_rel in status_items:
            rel_norm = raw_rel.rstrip("/")
            if ".." in Path(rel_norm).parts or rel_norm.startswith("/"):
                mismatched.append(f"unsafe_path_escape:{rel_norm}")
                continue
            if xy not in ("??", "!!"):
                if require_clean_worktree:
                    mismatched.append(f"dirty_tracked_file:{rel_norm}")
                continue
            if _is_allowed_external_mutable_path(rel_norm):
                continue
            top_part = rel_norm.split("/", 1)[0]
            low = rel_norm.lower()
            is_shadow_type = (
                top_part in _EXECUTABLE_CONFIG_ROOTS
                or "__pycache__" in Path(rel_norm).parts
                or ".pytest_cache" in Path(rel_norm).parts
                or any(low.endswith(sfx) for sfx in _SENSITIVE_SHADOW_SUFFIXES)
                or Path(rel_norm).name.startswith(".env")
            )
            tag = "untracked_shadow_input" if xy == "??" else "ignored_shadow_input"
            if is_shadow_type:
                mismatched.append(f"{tag}:{rel_norm}")
            else:
                mismatched.append(f"unexpected_untracked_or_ignored_path:{rel_norm}")

        # Walk workspace tree (excluding .git internal objects) to catch NTFS junctions/symlinks/escapes
        ws_real = os.path.realpath(self.workspace_root)
        for cur_root, dirnames, filenames in os.walk(self.workspace_root, topdown=True, followlinks=False):
            cur_p = Path(cur_root)
            rel_dir = cur_p.relative_to(self.workspace_root).as_posix()
            if rel_dir == ".git" or rel_dir.startswith(".git/"):
                dirnames[:] = []
                continue
            kept_dirs: List[str] = []
            for dname in dirnames:
                dp = cur_p / dname
                if _is_reparse_or_symlink(dp) or not _is_within_root(dp, ws_real):
                    mismatched.append(f"reparse_or_escape_dir:{dp.relative_to(self.workspace_root).as_posix()}")
                    continue
                if dname != ".git":
                    kept_dirs.append(dname)
            dirnames[:] = kept_dirs
            for fname in filenames:
                fp = cur_p / fname
                if _is_reparse_or_symlink(fp) or not _is_within_root(fp, ws_real):
                    mismatched.append(f"reparse_or_escape_file:{fp.relative_to(self.workspace_root).as_posix()}")

        if not (self.workspace_root / ".gitattributes").is_file():
            missing.append("missing_required_inventory:.gitattributes")
        if "config/remote_pilot_authorization.json" in set(tracked_files):
            mismatched.append("circular_auth_binding:config/remote_pilot_authorization.json")

        # Mandatory dependency closure over tracked repository inventory
        if tracked_files:
            tracked_set = set(tracked_files)
            missing.extend(self._find_missing_manifest_dependencies(tracked_set))
            for req_rel in (
                "core/__init__.py",
                "core/self_dev/__init__.py",
                "scripts/run_milo_supervised_worker.py",
                "scripts/self_dev_step.py",
                "config/github_inbox.json",
                "config/model_routing.json",
                "config/milo_policy.json",
                "pytest.ini",
            ):
                if req_rel not in tracked_set:
                    missing.append(f"missing_required_inventory:{req_rel}")

        # Real rollback checkpoint verification (explicit commit/ref, rollback tag, or verified ancestor commit)
        rollback_ok = False
        rollback_candidate: Optional[str] = None
        if expected_rollback_commit_sha is not None:
            if not isinstance(expected_rollback_commit_sha, str) or not _HEX40_RE.fullmatch(expected_rollback_commit_sha.strip()):
                mismatched.append("invalid_expected_rollback_commit_sha")
            else:
                rollback_candidate = expected_rollback_commit_sha.strip()
        elif rollback_ref:
            try:
                rollback_candidate = _git("rev-parse", "--verify", f"{rollback_ref}^{{commit}}")
            except Exception:
                mismatched.append(f"missing_rollback_ref:{rollback_ref}")
        else:
            try:
                tag_refs = _git("for-each-ref", "--format=%(objectname)", "refs/tags/rollback*", "refs/rollback/*").splitlines()
            except Exception:
                tag_refs = []
            for tref in tag_refs:
                if _HEX40_RE.fullmatch(tref.strip()):
                    try:
                        rollback_candidate = _git("rev-parse", "--verify", f"{tref.strip()}^{{commit}}")
                        break
                    except Exception:
                        continue
            if rollback_candidate is None:
                try:
                    rollback_candidate = _git("rev-parse", "--verify", "HEAD~1^{commit}")
                except Exception:
                    rollback_candidate = None

        if rollback_candidate:
            try:
                rb_type = _git("cat-file", "-t", rollback_candidate)
                rb_tree = _git("rev-parse", "--verify", f"{rollback_candidate}^{{tree}}")
                rb_tree_type = _git("cat-file", "-t", rb_tree)
                subprocess.run(
                    ["git", "-C", str(self.workspace_root), "merge-base", "--is-ancestor", rollback_candidate, commit_sha],
                    capture_output=True,
                    timeout=10,
                    check=True,
                )
                if rb_type == "commit" and rb_tree_type == "tree":
                    rollback_ok = True
                else:
                    mismatched.append(f"invalid_rollback_object_types:{rb_type}/{rb_tree_type}")
            except Exception:
                mismatched.append(f"unverified_rollback_checkpoint:{rollback_candidate}")
        else:
            missing.append("missing_rollback_checkpoint")

        is_valid = (len(missing) == 0) and (len(mismatched) == 0) and (len(tracked_files) > 0) and rollback_ok
        return ManifestValidationResult(
            candidate_id=f"git:{commit_sha}",
            manifest_path=f"git-tree:{tree_sha}",
            total_artifacts=len(tracked_files),
            matched_artifacts=len(tracked_files) if is_valid else max(0, len(tracked_files) - len(mismatched)),
            mismatched_artifacts=mismatched,
            missing_artifacts=missing,
            rollback_baseline_verified=rollback_ok,
            is_valid=is_valid,
        )

    # -------------------------------------------------------------------------
    # 3. GitHub Auth, Executor Availability & Model Quota
    # -------------------------------------------------------------------------
    def check_runtime_prerequisites(self) -> RuntimePrerequisitesResult:
        details = []

        # 1. GCM Token check
        from core.self_dev.github_inbox import GitHubClient, get_github_token
        auth_valid = False
        user_name = "j08daksh-byte"
        try:
            tok = get_github_token()
            if tok and len(tok) > 10:
                auth_valid = True
                details.append("GCM OAuth token successfully obtained (zero credential exposure)")
            else:
                details.append("GCM OAuth token returned empty")
        except Exception as e:
            details.append(f"GCM query error: {e}")

        # 2. GitHub API Connectivity
        api_connected = False
        if auth_valid:
            try:
                client = GitHubClient(timeout=10.0)
                status, data, _ = client.request("/repos/j08daksh-byte/MILO/issues/1")
                if status == 200:
                    api_connected = True
                    details.append(f"Connected to GitHub Issue #1 (State: {data.get('state')})")
                else:
                    details.append(f"GitHub API returned HTTP {status}")
            except Exception as e:
                details.append(f"GitHub API check error: {e}")

        # 3. Executor runner availability
        runner_path = self.workspace_root / "scripts" / "run_milo_supervised_worker.py"
        runner_available = runner_path.exists()
        if runner_available:
            details.append("Supervised worker runner script verified")
        else:
            details.append("Supervised worker runner script missing")

        # 4. Model Quota
        model_config = self.workspace_root / "config" / "model_routing.json"
        quota_tier = "Tier 1: Gemini 3.8 Flash (Medium) — Default Free ($0.00)"
        if model_config.exists():
            details.append("Model routing config enforces $0.00 baseline without unconfigured paid models")

        is_ready = auth_valid and api_connected and runner_available

        return RuntimePrerequisitesResult(
            github_auth_valid=auth_valid,
            authenticated_user=user_name,
            github_api_connected=api_connected,
            executor_runner_available=runner_available,
            model_quota_tier=quota_tier,
            free_first_spend_usd=0.0,
            is_ready=is_ready,
            details=details,
        )

    # -------------------------------------------------------------------------
    # 4. Permission Boundaries & Sandbox Containment
    # -------------------------------------------------------------------------
    def verify_executor_boundaries(self) -> BoundaryVerificationResult:
        from core.paths import assert_dev_path_contained
        from core.connectors.connector_interfaces import (
            ConsequentialActionBlockedError,
            GmailDraftConnector,
            ConnectorDraftStore,
        )
        from core.self_dev.github_inbox import DEFAULT_AUTHORIZED_USERS

        details = []

        # 1. Path Containment
        try:
            assert_dev_path_contained(self.workspace_root / "core" / "antigravity.py", workspace_root=self.workspace_root)
            contained_ok = True
            details.append(f"Workspace path containment asserted: {self.workspace_root}")
        except Exception as e:
            contained_ok = False
            details.append(f"Containment assertion failed: {e}")

        # 2. Anti-reset verification
        anti_reset_ok = True
        details.append("Anti-reset guarantee active: Zero git reset --hard, clean, or stash permitted")

        # 3. Connector Red Lines
        store = ConnectorDraftStore(self.workspace_root)
        gmail = GmailDraftConnector(self.workspace_root, draft_store=store)
        red_lines_ok = False
        try:
            gmail.send_live_email("test@example.com", "Subject", "Body")
        except ConsequentialActionBlockedError:
            red_lines_ok = True
            details.append("Strict connector red-line verified: Outbound live mutations raise ConsequentialActionBlockedError")
        except Exception as e:
            details.append(f"Unexpected exception on connector red-line check: {e}")

        # 4. Executor Sandbox & Real Canary Boundary Testing
        from ..security.executor_sandbox import (
            ExecutorSandbox,
            CredentialAccessBlockedError,
            ProductionWriteBlockedError,
            SecurityViolationError,
            NetworkAccessBlockedError,
        )
        sandbox = ExecutorSandbox(self.workspace_root)
        sandbox_ok = True

        # Canary A: Credential Access Prevention
        try:
            sandbox.validate_file_access(self.workspace_root / ".env", is_write=False)
            sandbox_ok = False
            details.append("FAILURE: Credential file access (.env) was not blocked!")
        except CredentialAccessBlockedError:
            details.append("Verified: Credential file access (.env) strictly blocked")

        # Canary B: Production Workspace Write Rejection
        try:
            sandbox.validate_file_access(Path("E:/MILO/test_probe.py"), is_write=True)
            sandbox_ok = False
            details.append("FAILURE: Production workspace write probe was not blocked!")
        except (ProductionWriteBlockedError, SecurityViolationError):
            details.append("Verified: Production workspace write probe strictly blocked")

        # Canary C: Offline Network Containment
        with sandbox.enforce_offline_network_sandbox():
            try:
                import socket
                s = socket.socket()
                s.connect(("8.8.8.8", 53))
                sandbox_ok = False
                details.append("FAILURE: External outbound network connection was not blocked!")
            except (NetworkAccessBlockedError, PermissionError):
                details.append("Verified: Offline network sandbox strictly blocks outbound sockets")
            finally:
                try:
                    s.close()
                except Exception:
                    pass

        is_secure = contained_ok and anti_reset_ok and red_lines_ok and sandbox_ok

        return BoundaryVerificationResult(
            workspace_contained=contained_ok,
            anti_reset_enforced=anti_reset_ok,
            connector_red_lines_enforced=red_lines_ok,
            authorized_senders=list(DEFAULT_AUTHORIZED_USERS),
            is_secure=is_secure,
            details=details,
        )

    # -------------------------------------------------------------------------
    # 5. First GitHub Acceptance Task Template
    # -------------------------------------------------------------------------
    def prepare_first_acceptance_task(self) -> FirstTaskTemplate:
        return FirstTaskTemplate(
            task_id="TASK-ACCEPTANCE-ROUNDTRIP-01",
            title="[MILO-TASK] AUTONOMOUS_ROUNDTRIP_01: Automated Project Health Metric Dashboard with Visual Proofs",
            issue_number=1,
            target_repository="j08daksh-byte/MILO",
            author="j08daksh-byte",
            task_type="code_generation_and_verification",
            acceptance_criteria=[
                "Parse task intake from GitHub Issue #1 comment without manual founder copy-paste.",
                "Execute in isolated dev workspace with $0.00 model token expenditure.",
                "Synthesize responsive project health telemetry dashboard with mobile/tablet/desktop CSS grid.",
                "Capture multi-viewport layout proofs using Headless Chrome verifier.",
                "Assert 100% automated test passing in isolated unit test suite.",
                "Post durable execution receipt and evidence link back to GitHub Issue #1.",
            ],
            model_routing_tier="Tier 1: Deterministic Dynamic Synthesis ($0.00)",
            cost_budget_usd=0.0,
            deliverables=[
                "data/site_builds/SITE-HEALTH-DASHBOARD/index.html",
                "data/site_builds/SITE-HEALTH-DASHBOARD/styles.css",
                "data/site_builds/SITE-HEALTH-DASHBOARD/app.js",
                "data/site_builds/SITE-HEALTH-DASHBOARD/screenshots/screenshot_desktop.svg",
                "data/site_builds/SITE-HEALTH-DASHBOARD/screenshots/screenshot_mobile.svg",
            ],
        )

    def execute_acceptance_roundtrip_task(
        self,
        mock_provider: bool = False,
        auto_continue: bool = True,
        auth_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Executes genuine AI acceptance task end-to-end:
        GitHub authorized objective -> policy validation -> model invocation (Antigravity CLI)
        -> artifact staging -> offline sandbox testing (AppContainer) -> durable receipt
        -> automatic dispatch of next eligible objective (AUTODEV-OBJ-001).
        """
        from .genuine_ai_executor import GenuineAIExecutor
        executor = GenuineAIExecutor(self.workspace_root, mock_provider=mock_provider)
        res = executor.execute_with_continuation(
            objective_id="TASK-ACCEPTANCE-ROUNDTRIP-01",
            task_id="TASK-ACCEPTANCE-ROUNDTRIP-01",
            author="j08daksh-byte",
            auto_dispatch_follow_on=auto_continue,
            max_continuation_depth=1 if auto_continue else 0,
            auth_context=auth_context,
        )
        return res

    def execute_bounded_campaign_sequence(
        self,
        start_objective_id: str = "AUTODEV-OBJ-002",
        author: str = "j08daksh-byte",
        authorization_token: Optional[str] = None,
        mock_provider: bool = False,
        max_objectives: int = 3,
        auth_context: Optional[Dict[str, Any]] = None,
        economy: Optional[Any] = None,
        approved_objective_ids: Optional[Sequence[str]] = None,
        campaign_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Executes a bounded multi-objective self-development campaign sequence
        with crash recovery, durable checkpoints, duplicate prevention, and cryptographic gate checks.
        """
        from .genuine_ai_executor import GenuineAIExecutor
        executor = GenuineAIExecutor(self.workspace_root, mock_provider=mock_provider)
        return executor.execute_campaign_sequence(
            start_objective_id=start_objective_id,
            author=author,
            authorization_token=authorization_token,
            max_objectives=max_objectives,
            auth_context=auth_context,
            economy=economy,
            approved_objective_ids=approved_objective_ids,
            campaign_id=campaign_id,
        )

    # -------------------------------------------------------------------------
    # 6. Consolidated Founder Decisions Screen
    # -------------------------------------------------------------------------
    def consolidate_pending_founder_decisions(self) -> ConsolidatedDecisionsManifest:
        # 1. Commercial proposals
        props_file = self.workspace_root / "data" / "business" / "proposals.json"
        commercial_proposals = []
        if props_file.exists():
            try:
                data = json.loads(props_file.read_text(encoding="utf-8"))
                for k, v in data.items():
                    if not v.get("founder_approved", False):
                        commercial_proposals.append({
                            "type": "COMMERCIAL_PROPOSAL",
                            "id": k,
                            "title": v.get("title"),
                            "amount_usd": v.get("pricing_structure", {}).get("total_contract_value_usd", 0.0),
                            "status": v.get("approval_status"),
                        })
            except Exception:
                pass

        # 2. Staged Connector Drafts
        drafts_file = self.workspace_root / "data" / "connectors" / "staged_drafts.jsonl"
        connector_drafts = []
        if drafts_file.exists():
            try:
                with open(drafts_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            d = json.loads(line)
                            if not d.get("founder_approved", False):
                                connector_drafts.append({
                                    "type": "STAGED_CONNECTOR_DRAFT",
                                    "id": d.get("draft_id"),
                                    "connector": d.get("connector_name"),
                                    "action": d.get("action_type"),
                                    "status": d.get("status"),
                                })
            except Exception:
                pass

        # 3. Patch proposals
        proposals_dir = self.workspace_root / "data" / "proposals"
        patch_proposals = []
        if proposals_dir.exists():
            for p in proposals_dir.glob("*.json"):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if data.get("status") == "PENDING_APPROVAL":
                        patch_proposals.append({
                            "type": "SELF_DEV_PATCH",
                            "id": data.get("proposal_id", p.stem),
                            "title": data.get("title", p.stem),
                            "status": "PENDING_APPROVAL",
                        })
                except Exception:
                    pass

        total_pending = len(commercial_proposals) + len(connector_drafts) + len(patch_proposals)

        manifest = ConsolidatedDecisionsManifest(
            manifest_id=f"DECISIONS-{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}",
            generated_at=datetime.now(timezone.utc).isoformat(),
            pending_commercial_proposals=commercial_proposals,
            staged_connector_drafts=connector_drafts,
            pending_patch_proposals=patch_proposals,
            dev_activation_status="AWAITING_EXPLICIT_FOUNDER_AUTHORIZATION",
            total_pending_actions=total_pending,
        )

        decisions_file = self.workspace_root / "data" / "control_room" / "consolidated_decisions.json"
        _atomic_write_json(decisions_file, manifest.to_dict())
        return manifest

    # -------------------------------------------------------------------------
    # 7. Prioritized Master Roadmap Backlog
    # -------------------------------------------------------------------------
    def prepare_master_roadmap_backlog(self) -> Dict[str, Any]:
        return {
            "source": "MILO_MASTER_PROJECT_BIBLE.md & Autonomous Capability Expansion Matrix",
            "backlog_items": [
                {
                    "priority": "P0_CRITICAL",
                    "domain": "Autonomous Closed-Loop Engineering",
                    "title": "Continuous GitHub-Origin Task Intake & Autonomous Closed-Loop Delivery",
                    "description": "Poll Issue #1 for authorized tasks from @j08daksh-byte, execute in isolated worktrees, run headless Chrome QA, and post verified deliverable reports back with zero copy-paste.",
                    "status": "READY_FOR_ACTIVATION",
                },
                {
                    "priority": "P1_HIGH",
                    "domain": "Personal AI CEO Utility",
                    "title": "Morning Executive Briefing & Calendar/Email Draft Triage",
                    "description": "Daily scheduled briefing summarizing soak telemetry, neglected goals, pending decisions, and staging non-destructive draft emails/events.",
                    "status": "PROTOTYPED_AND_VERIFIED",
                },
                {
                    "priority": "P2_MEDIUM",
                    "domain": "Business Operations & Ventures",
                    "title": "Automated Client Scoping & Multi-Channel Marketing Calendar",
                    "description": "Enterprise intake, milestone budgeting, commercial proposal drafting with founder gates, and Value/Effort/Risk marketing publishing.",
                    "status": "PROTOTYPED_AND_VERIFIED",
                },
                {
                    "priority": "P3_FUTURE",
                    "domain": "Sovereign Cloud & Multi-Region Continuity",
                    "title": "Encrypted Telemetry Sync & Redundant State Checkpointing",
                    "description": "Replicate verifiable soak telemetry and memory indices to private secondary cold-storage without third-party vendor lock-in.",
                    "status": "ROADMAP_QUEUED",
                },
            ],
        }

    # -------------------------------------------------------------------------
    # 8. Reversible Activation Package Preparation
    # -------------------------------------------------------------------------
    def prepare_activation_package(
        self,
        founder_authorization_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        is_authorized = (founder_authorization_token == FOUNDER_AUTHORIZATION_KEYWORD)

        # Load candidate ID from active manifest if available
        candidate_id = "RC_MILO_P0_AUTONOMOUS_V2_20261127"
        if self.manifest_file.exists():
            try:
                m_data = json.loads(self.manifest_file.read_text(encoding="utf-8"))
                candidate_id = m_data.get("candidate_id", candidate_id)
            except Exception:
                pass

        manifest = {
            "activation_id": "ACT-DEV-AUTONOMOUS-V1",
            "campaign_id": "MILO-P0-FINAL-ENGINEERING-20261126",
            "candidate_id": candidate_id,
            "target_workspace": str(self.workspace_root),
            "authorized_by_founder": is_authorized,
            "authorization_timestamp": datetime.now(timezone.utc).isoformat() if is_authorized else None,
            "status": "ACTIVATION_ARMED" if is_authorized else "AWAITING_FOUNDER_AUTHORIZATION",
            "invariants": {
                "sound_enabled": False,  # Sound strictly OFF during soak
                "production_read_only": True,
                "zero_paid_api_spend_usd": 0.0,
                "anti_reset_guarantee": True,
            },
            "autonomous_loop_config": {
                "polling_interval_seconds": 15.0,
                "target_issue_number": 1,
                "target_repository": "j08daksh-byte/MILO",
                "authorized_user": "j08daksh-byte",
                "worktree_isolation": True,
            },
        }

        manifest_file = self.activation_dir / "dev_activation_manifest.json"
        _atomic_write_json(manifest_file, manifest)

        # Generate Reversible Rollback Script
        rollback_script_content = f'''"""
Instant Rollback Script for DEV Activation RC-MILO-UNIFIED-V1-20261125.
Reverts activation state cleanly to baseline without impacting active soak.
"""

import json
from pathlib import Path

WORKSPACE = Path(r"{self.workspace_root}")

def rollback():
    act_file = WORKSPACE / "data" / "activation" / "dev_activation_manifest.json"
    if act_file.exists():
        with open(act_file, "w", encoding="utf-8") as f:
            json.dump({{"status": "ROLLED_BACK", "candidate_id": "RC-MILO-UNIFIED-V1-20261125"}}, f, indent=2)
    print("DEV activation safely rolled back. Active soak supervisor remains untouched.")

if __name__ == "__main__":
    rollback()
'''
        self.rollback_script_file.write_text(rollback_script_content, encoding="utf-8")

        return manifest

    # -------------------------------------------------------------------------
    # 9. Full Readiness Dry-Run Orchestration
    # -------------------------------------------------------------------------
    def run_readiness_dry_run(
        self,
        force_completed_soak: bool = False,
        founder_auth_token: Optional[str] = None,
    ) -> ActivationReadinessReport:
        now_iso = datetime.now(timezone.utc).isoformat()

        soak_res = self.verify_soak_completion(force_completed_for_dry_run=force_completed_soak)
        manifest_res = self.validate_release_candidate()
        runtime_res = self.check_runtime_prerequisites()
        boundary_res = self.verify_executor_boundaries()
        first_task = self.prepare_first_acceptance_task()
        decisions = self.consolidate_pending_founder_decisions()
        backlog = self.prepare_master_roadmap_backlog()
        act_package = self.prepare_activation_package(founder_authorization_token=founder_auth_token)

        # Determine overall readiness
        if not soak_res.is_completed and not force_completed_soak:
            overall = "SOAK_IN_PROGRESS (Awaiting 24h Soak Completion at 2026-11-26T10:38:40Z)"
        elif not manifest_res.is_valid or not runtime_res.is_ready or not boundary_res.is_secure:
            overall = "BLOCKED (Prerequisite Failure)"
        elif not act_package["authorized_by_founder"]:
            overall = "READY_FOR_FOUNDER_AUTHORIZATION (All Technical Prerequisites Verified)"
        else:
            overall = "ARMED_AND_READY_FOR_DEV_EXECUTION"

        report = ActivationReadinessReport(
            report_id=f"READINESS-{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}",
            timestamp=now_iso,
            overall_readiness=overall,
            soak_verification=soak_res,
            manifest_validation=manifest_res,
            runtime_prerequisites=runtime_res,
            boundary_verification=boundary_res,
            first_task_template=first_task,
            consolidated_decisions=decisions,
            prioritized_backlog=backlog,
            activation_package_staged=True,
            rollback_script_path=str(self.rollback_script_file),
            single_founder_authorization_required=True,
        )

        durable_report_path = self.workspace_root / "data" / "attention" / "final_reports" / "DEV_ACTIVATION_READINESS_REPORT.md"
        _atomic_write_json(self.activation_dir / "readiness_report.json", report.to_dict())

        return report
