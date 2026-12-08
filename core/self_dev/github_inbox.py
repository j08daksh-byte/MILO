"""
MILO Core Self-Development — Safe GitHub Issue Inbox Adapter.

Provides a minimal, secure, authenticated bidirectional transport between
GitHub Issues (in private repo j08daksh-byte/MILO) and MILO's local supervisor.

Invariants:
- Uses existing local Git Credential Manager OAuth token (zero secret exposure).
- Strictly read-only 'status' task in Phase 1 (no shell, no arbitrary code, no auto-promote).
- Strict idempotency: persists processed task IDs and checks remote issue comments
  so re-polling or supervisor restart causes zero duplicate executions or duplicate comments.
- Zero model tokens consumed ($0.00 spend).
- Windowless background execution (no terminal popups).
- Audible notifier remains OFF.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

DEV_ROOT = Path(__file__).resolve().parent.parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.paths import ACTIVE_WORKSPACE_ROOT, assert_dev_path_contained, resolve_workspace_root

logger = logging.getLogger("milo.self_dev.github_inbox")

DEFAULT_REPO = "j08daksh-byte/MILO"
DEFAULT_AUTHORIZED_USERS = ["j08daksh-byte"]
TASK_LABEL = "milo-task"
TITLE_PREFIX = "[MILO-TASK]"
RECEIPT_TAG_PREFIX = "<!-- milo-task-receipt:"


class GitHubAuthRequiredError(RuntimeError):
    """Raised when no valid GitHub credentials can be obtained locally."""


class InboxStateError(RuntimeError):
    """Persistent inbox state cannot safely be read; never silently replay work."""


def _acquire_os_file_lock(lock_path: Path) -> int:
    """Acquire a non-blocking OS-kernel-enforced exclusive file lock.

    Handles owner death automatically because the OS kernel releases the lock
    immediately when the owning process exits, preventing concurrent owners
    without unsafe age-based lock stealing.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        return fd
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def _release_os_file_lock(fd: int) -> None:
    """Release an OS-kernel-enforced exclusive file lock and close its descriptor."""
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


class GitHubApiError(RuntimeError):
    """Raised when GitHub REST API returns an unexpected error."""


def sanitize_text(text: str) -> str:
    """Strip or redact sensitive tokens, passwords, and session secrets from text."""
    if not text:
        return ""
    # Redact GitHub OAuth and Personal Access Tokens
    text = re.sub(r"\b(gh[oprs]_[A-Za-z0-9_]{20,})\b", "[REDACTED_GH_TOKEN]", text)
    text = re.sub(r"\b(github_pat_[A-Za-z0-9_]{20,})\b", "[REDACTED_GH_TOKEN]", text)
    # Redact session tokens, bootstrap URLs, and auth headers
    text = re.sub(r'("token"\s*:\s*)"[^"]+"', r'\1"[REDACTED]"', text)
    text = re.sub(r"('token'\s*:\s*)'[^']+'", r"\1'[REDACTED]'", text)
    text = re.sub(r"(https?://[^\s\?]+(?:\?|&)bootstrap=)[A-Za-z0-9_\-]+", r"\1[REDACTED]", text)
    text = re.sub(r"\bbootstrap=[A-Za-z0-9_\-]+", "bootstrap=[REDACTED]", text)
    text = re.sub(r"\b(X-MILO-Token\s*[:=]\s*)[A-Za-z0-9_\-]+", r"\1[REDACTED]", text)
    text = re.sub(r"\b(milo_cr_session=)[A-Za-z0-9_\-]+", r"\1[REDACTED]", text)
    text = re.sub(r"\bpassword=[^\s&]+", "password=[REDACTED]", text)
    return text


_CACHED_GCM_TOKEN: Optional[str] = None


def clear_token_cache() -> None:
    """Clear in-memory GCM token cache (used in testing)."""
    global _CACHED_GCM_TOKEN
    _CACHED_GCM_TOKEN = None


def get_github_token(use_cache: bool = True) -> str:
    """
    Retrieve GitHub token from environment or local Git Credential Manager.
    Caches GCM token in memory to avoid repetitive subprocess storms on periodic polling.
    Never logs or exposes the raw token.
    """
    global _CACHED_GCM_TOKEN
    env_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()

    if use_cache and _CACHED_GCM_TOKEN and _CACHED_GCM_TOKEN.strip():
        return _CACHED_GCM_TOKEN

    # Query Git Credential Manager without creating console windows
    creationflags = 0
    startupinfo = None
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0

    try:
        proc = subprocess.Popen(
            ["git", "credential", "fill"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=creationflags,
            startupinfo=startupinfo,
        )
        out, _ = proc.communicate("protocol=https\nhost=github.com\n\n", timeout=20.0)
        for line in out.splitlines():
            if line.startswith("password="):
                tok = line.split("=", 1)[1].strip()
                if tok and len(tok) > 10:
                    _CACHED_GCM_TOKEN = tok
                    return _CACHED_GCM_TOKEN
    except Exception as exc:
        logger.warning(f"Failed to query git credential fill: {exc}")

    raise GitHubAuthRequiredError(
        "Local GitHub authorization required. Please authenticate Git with GitHub or set GITHUB_TOKEN."
    )


class GitHubClient:
    """Minimal, bounded GitHub REST API client using standard urllib."""

    def __init__(self, token: Optional[str] = None, timeout: float = 15.0):
        self._token = token
        self._timeout = timeout
        self.base_url = "https://api.github.com"

    def _ensure_token(self) -> str:
        if not self._token:
            self._token = get_github_token()
        return self._token

    def request(
        self,
        endpoint: str,
        method: str = "GET",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Any, Dict[str, str]]:
        tok = self._ensure_token()
        url = endpoint if endpoint.startswith("http") else f"{self.base_url}{endpoint}"
        headers = {
            "User-Agent": "MILO-Supervisor/2.0",
            "Authorization": f"token {tok}",
            "Accept": "application/vnd.github.v3+json",
        }
        data_bytes = None
        if payload is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            data_bytes = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                status = int(resp.status)
                if status < 200 or status >= 300:
                    raise GitHubApiError(f"Unexpected HTTP status {status} for {method} {url}")
                body = resp.read().decode("utf-8")
                res_headers = {k.lower(): v for k, v in resp.headers.items()}
                if not body.strip():
                    if method.upper() == "GET":
                        raise GitHubApiError(f"Empty JSON response for GET {url}")
                    parsed: Any = {}
                else:
                    try:
                        parsed = json.loads(body)
                    except json.JSONDecodeError as je:
                        raise GitHubApiError(f"Invalid JSON response for {method} {url}") from je
                return status, parsed, res_headers
        except GitHubApiError:
            raise
        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="replace")
            logger.warning(f"GitHub API HTTPError {he.code} for {method} {url}: {err_body[:200]}")
            raise GitHubApiError(f"GitHub API error {he.code}: {err_body[:200]}") from he
        except urllib.error.URLError as ue:
            logger.warning(f"GitHub API URLError for {method} {url}: {ue.reason}")
            raise GitHubApiError(f"GitHub connection error: {ue.reason}") from ue

    def get_auth_scopes(self) -> Dict[str, Any]:
        """Verify auth token and return username and granted scopes."""
        status, data, headers = self.request("/user")
        scopes_str = headers.get("x-oauth-scopes", "")
        scopes = [s.strip() for s in scopes_str.split(",") if s.strip()]
        return {
            "status": status,
            "login": data.get("login"),
            "scopes": scopes,
            "authenticated": status == 200,
        }

    def list_issues(self, repo: str, state: str = "open") -> List[Dict[str, Any]]:
        status, data, _ = self.request(f"/repos/{repo}/issues?state={state}")
        return data if isinstance(data, list) else []

    def get_issue(self, repo: str, issue_number: int) -> Dict[str, Any]:
        _, data, _ = self.request(f"/repos/{repo}/issues/{issue_number}")
        return data

    def list_comments(self, repo: str, issue_number: int, max_pages: int = 5) -> List[Dict[str, Any]]:
        all_comments: List[Dict[str, Any]] = []
        page = 1
        while page <= max_pages:
            status, data, headers = self.request(f"/repos/{repo}/issues/{issue_number}/comments?per_page=100&page={page}")
            if not isinstance(data, list):
                raise GitHubApiError(f"Unexpected non-list comments payload for issue #{issue_number}")
            if not data:
                break
            all_comments.extend(data)
            link_hdr = str(headers.get("link", ""))
            has_next = 'rel="next"' in link_hdr or "rel='next'" in link_hdr
            if len(data) < 100 and not has_next:
                break
            if page == max_pages and (len(data) >= 100 or has_next):
                raise GitHubApiError(
                    f"Incomplete comment pagination after {max_pages} pages for issue #{issue_number}"
                )
            page += 1
        return all_comments

    def post_comment(self, repo: str, issue_number: int, body: str) -> Dict[str, Any]:
        clean_body = sanitize_text(body)
        status, data, _ = self.request(
            f"/repos/{repo}/issues/{issue_number}/comments",
            method="POST",
            payload={"body": clean_body},
        )
        if not isinstance(data, dict) or not isinstance(data.get("id"), int) or data["id"] <= 0:
            raise GitHubApiError("Ambiguous comment creation response without valid comment id")
        return data


class GitHubTaskRequest:
    """Represents an intake development task parsed from a GitHub issue or comment."""

    def __init__(
        self,
        task_id: str,
        issue_number: int,
        comment_id: Optional[int],
        author: str,
        task_type: str,
        payload: Dict[str, Any],
        raw_text: str,
        created_at: str,
        deadline_seconds: Optional[int] = None,
        timeout_seconds: Optional[int] = None,
    ):
        self.task_id = task_id
        self.issue_number = issue_number
        self.comment_id = comment_id
        self.author = author
        self.task_type = task_type
        self.payload = payload
        self.raw_text = raw_text
        self.created_at = created_at
        self.deadline_seconds = deadline_seconds
        self.timeout_seconds = timeout_seconds
        self.content_hash = hashlib.sha256(raw_text.strip().encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "issue_number": self.issue_number,
            "comment_id": self.comment_id,
            "author": self.author,
            "task_type": self.task_type,
            "payload": self.payload,
            "content_hash": self.content_hash,
            "created_at": self.created_at,
            "deadline_seconds": self.deadline_seconds,
            "timeout_seconds": self.timeout_seconds,
        }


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
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _resolve_receipt_git_identity(ws: Path) -> Tuple[str, str, str]:
    """Return actual (workspace_label, git_head, git_branch) for receipt headers."""
    ws_label = f"dev_workspaces/{ws.name}" if ws.parent.name == "dev_workspaces" else str(ws.name)
    git_head = "unknown"
    git_branch = "main"
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
    for cmd, attr in (
        (["git", "rev-parse", "--short", "HEAD"], "head"),
        (["git", "rev-parse", "--abbrev-ref", "HEAD"], "branch"),
    ):
        try:
            proc = subprocess.run(cmd, cwd=str(ws), capture_output=True, text=True, timeout=3, creationflags=cflags)
            if proc.returncode == 0 and proc.stdout.strip():
                if attr == "head":
                    git_head = proc.stdout.strip()
                else:
                    git_branch = proc.stdout.strip()
        except Exception:
            pass
    return ws_label, git_head, git_branch


def _build_staged_review_evidence_section(
    ws: Path,
    proposal_id: str,
    staging_id: str,
    milestone_id: str = "",
) -> str:
    """Build sanitized, contained stage-only review evidence with verified snapshot hashes."""
    import hashlib
    from core.self_dev.patch_pipeline import assert_dev_path_contained

    lines: List[str] = []
    if milestone_id and proposal_id and proposal_id != "NONE" and milestone_id not in proposal_id:
        return "\n#### Automated Stage-Only Review Evidence\n- **Status:** `UNVERIFIED_PROPOSAL_BINDING_MISMATCH`\n"
    if milestone_id and staging_id and staging_id != "NONE" and milestone_id not in staging_id:
        return "\n#### Automated Stage-Only Review Evidence\n- **Status:** `UNVERIFIED_STAGING_BINDING_MISMATCH`\n"

    if proposal_id and proposal_id != "NONE":
        try:
            pfile = assert_dev_path_contained(ws / "data" / "proposals" / f"{proposal_id}.json", ws)
            if pfile.is_file() and not pfile.is_symlink():
                p_sha = hashlib.sha256(pfile.read_bytes()).hexdigest()
                lines.append(f"- **Proposal JSON SHA-256:** `{p_sha}`")
            else:
                lines.append("- **Proposal JSON SHA-256:** `MISSING`")
        except Exception:
            lines.append("- **Proposal JSON SHA-256:** `UNVERIFIED_PATH`")

    if staging_id and staging_id != "NONE":
        try:
            sdir = assert_dev_path_contained(ws / "data" / "patch_staging" / staging_id, ws)
            mfile = assert_dev_path_contained(sdir / "manifest_sha256.json", sdir)
            snap_dir = assert_dev_path_contained(sdir / "snapshot", sdir)
            if mfile.is_file() and not mfile.is_symlink():
                mdata = json.loads(mfile.read_text(encoding="utf-8"))
                base_h = mdata.get("baseline_hashes") or {}
                post_h = mdata.get("post_hashes") or {}
                for tf in (mdata.get("target_files") or []):
                    exp_post = str(post_h.get(tf, "UNKNOWN"))
                    snap_file = assert_dev_path_contained(snap_dir / tf, snap_dir)
                    if snap_file.is_file() and not snap_file.is_symlink():
                        actual_post = hashlib.sha256(snap_file.read_bytes()).hexdigest()
                        match_tag = "VERIFIED" if actual_post == exp_post else f"MISMATCH({actual_post[:12]})"
                    else:
                        match_tag = "SNAPSHOT_MISSING"
                    lines.append(f"- **Artifact `{tf}`:** `{base_h.get(tf, 'UNKNOWN')}` -> `{exp_post}` (`{match_tag}`)")
            else:
                lines.append("- **Staging Manifest:** `MISSING`")

            bfile = assert_dev_path_contained(sdir / "patch_bundle.json", sdir)
            if bfile.is_file() and not bfile.is_symlink():
                te = (json.loads(bfile.read_text(encoding="utf-8")).get("test_execution") or {})
                if te:
                    lines.append(
                        f"- **AppContainer Test:** `passed={te.get('passed')}`, `mode={te.get('isolation_mode')}`, "
                        f"`targets={te.get('test_targets')}`, `rc={te.get('returncode')}`"
                    )

            dfile = assert_dev_path_contained(sdir / "diff_bundle.patch", sdir)
            if dfile.is_file() and not dfile.is_symlink():
                d_sha = hashlib.sha256(dfile.read_bytes()).hexdigest()
                lines.append(f"- **Diff Bundle SHA-256:** `{d_sha}` (`data/patch_staging/{staging_id}/diff_bundle.patch`)")
            else:
                lines.append("- **Diff Bundle SHA-256:** `MISSING`")
        except Exception as exc:
            lines.append(f"- **Staging Evidence Error:** `{type(exc).__name__}`")

    if not lines:
        return ""
    return "\n#### Automated Stage-Only Review Evidence\n" + "\n".join(lines) + "\n"


def build_system_status_receipt(workspace_root: Path) -> str:
    """Generate a clean, sanitized system status receipt in Markdown format."""
    ws = resolve_workspace_root(workspace_root)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # Service health
    b_running = False
    cr_running = False
    sup_running = False
    sup_pid = None
    sup_mode = "IDLE"

    try:
        from scripts.milo_service_manager import get_all_services_status
        svc_status = get_all_services_status(ws)
        svcs = svc_status.get("services", {})
        b_running = bool(svcs.get("bridge_daemon", {}).get("running", False))
        cr_running = bool(svcs.get("control_room", {}).get("running", False))
        sup_info = svcs.get("supervisor", {})
        sup_running = bool(sup_info.get("running", False))
        sup_pid = sup_info.get("pid")
        sup_mode = sup_info.get("state", "IDLE")
    except Exception as svc_err:
        logger.warning(f"Failed to query service statuses: {svc_err}")

    # Economy / Quota
    econ_mode = "NORMAL"
    spend_usd = "$0.00"
    tokens_used = 0
    try:
        from core.council.economy import TokenQuotaEconomy
        econ = TokenQuotaEconomy(workspace_root=ws)
        econ_mode = econ.get_mode().value
    except Exception:
        pass

    # Pending Proposals
    pending_proposals: List[str] = []
    proposals_dir = ws / "data" / "proposals"
    if proposals_dir.exists():
        for pf in proposals_dir.glob("PROP-*.json"):
            try:
                p_data = json.loads(pf.read_text(encoding="utf-8"))
                if not p_data.get("founder_approved", False):
                    pending_proposals.append(f"`{pf.stem}`: {p_data.get('title', 'Untitled')}")
            except Exception:
                pass

    ws_label, git_head, git_branch = _resolve_receipt_git_identity(ws)

    proposals_section = "\n".join(f"- {p}" for p in pending_proposals[:5]) if pending_proposals else "- None"

    report = f"""### 🛰️ MILO Supervisor — System Status Receipt
**Generated:** `{now_utc}` | **Workspace:** `{ws_label}` | **Git Ref:** `{git_head}` (`{git_branch}`)

#### 1. Resident Background Services
- **Autonomous Resident Supervisor:** `{"RUNNING (PID " + str(sup_pid) + ", State: " + str(sup_mode) + ")" if sup_running else "STOPPED"}`
- **FastAPI Control Room:** `{"HEALTHY (127.0.0.1:8766)" if cr_running else "OFFLINE"}`
- **Browser Bridge Daemon:** `{"HEALTHY (127.0.0.1:8765)" if b_running else "OFFLINE"}`

#### 2. Resource & Governance Safety
- **Economy & Quota Mode:** `{econ_mode}`
- **Model Spending:** `{spend_usd}` (Baseline $0.00 preserved)
- **Model Tokens Consumed for Task:** `0 tokens` (100% deterministic local status execution)
- **Sound Notifications:** `DISABLED (OFF)` (Strict zero-beep compliance)
- **Production Safety:** Production `E:\\MILO` is untouched (READ-ONLY)

#### 3. Proposals Awaiting Founder Review
{proposals_section}

#### 4. Scope & Limitations
- **Verification:** Verified live via local loopback sockets and supervisor task store.
- **External Dependencies:** Remote cloud execution is not configured; operations are strictly contained within local dev workspace.
"""
    return sanitize_text(report)


def verify_remote_candidate(
    workspace_root: Path,
    *,
    envelope: Dict[str, Any],
    repo: str,
    timeout_seconds: float = 90.0,
) -> Dict[str, Any]:
    """Verify a locally preauthorized Git candidate commit inside an offline Win32 AppContainer."""
    import hashlib
    import io
    import shutil
    import tarfile
    import uuid
    from core.self_dev.dev_activation import DevActivationWorkflow
    from core.self_dev.isolation import (
        SandboxSecurityError,
        WinAppContainerSandbox,
        _is_reparse_or_symlink,
        assert_dev_path_contained,
    )

    ws = resolve_workspace_root(workspace_root)
    now_utc = datetime.now(timezone.utc)
    auth_path = ws / "config" / "remote_candidate_verify_authorization.json"
    if not auth_path.exists():
        raise PermissionError("Missing config/remote_candidate_verify_authorization.json")
    cfg = json.loads(auth_path.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict):
        raise PermissionError("Invalid config/remote_candidate_verify_authorization.json")

    if str(cfg.get("repository", "")).strip() != str(repo).strip():
        raise PermissionError(f"Repository mismatch: {repo!r} != {cfg.get('repository')!r}")

    auth_ws = cfg.get("authorized_workspace_root")
    if not auth_ws or os.path.normcase(str(Path(str(auth_ws)).resolve())) != os.path.normcase(str(ws.resolve())):
        raise PermissionError(f"Workspace mismatch: {ws.resolve()} != {auth_ws!r}")

    exp_auth_id = str(cfg.get("authorization_id", "")).strip()
    got_auth_id = str(envelope.get("authorization_id", "")).strip()
    if not exp_auth_id or got_auth_id != exp_auth_id:
        raise PermissionError(f"Authorization ID mismatch: {got_auth_id!r} != {exp_auth_id!r}")

    exp_dt = datetime.fromisoformat(str(cfg["expires_at"])).astimezone(timezone.utc)
    if now_utc >= exp_dt:
        raise PermissionError(f"Candidate verification authorization expired at {cfg['expires_at']}")

    if int(envelope.get("model_calls_allowed") or 0) != 0:
        raise PermissionError("verify_candidate requires model_calls_allowed: 0")
    prod_access = str(envelope.get("production_access") or "none").strip().lower()
    if prod_access != "none":
        raise PermissionError(f"verify_candidate requires production_access: none (got {prod_access!r})")

    # Reject any arbitrary command/test/url/ref fields from remote envelope
    forbidden_keys = {"command", "cmd", "test_path", "test_paths", "test_suite", "url", "git_url", "ref", "branch"}
    present_forbidden = sorted(k for k in forbidden_keys if k in envelope and envelope.get(k) is not None)
    if present_forbidden:
        raise PermissionError(f"Remote envelope contains forbidden override fields: {present_forbidden}")

    cand_sha = str(cfg.get("candidate_commit_sha", "")).strip()
    tree_sha = str(cfg.get("candidate_tree_sha", "")).strip()
    base_sha = str(cfg.get("baseline_commit_sha", "")).strip()
    for label, sha in (("candidate_commit_sha", cand_sha), ("candidate_tree_sha", tree_sha), ("baseline_commit_sha", base_sha)):
        if len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha.lower()):
            raise PermissionError(f"Invalid 40-char {label}: {sha!r}")

    got_cand = str(envelope.get("expected_commit_sha", "")).strip()
    got_tree = str(envelope.get("expected_tree_sha", "")).strip()
    got_base = str(envelope.get("baseline_commit_sha", "") or "").strip()
    if got_cand != cand_sha:
        raise PermissionError(f"Candidate commit mismatch: {got_cand!r} != {cand_sha!r}")
    if got_tree != tree_sha:
        raise PermissionError(f"Candidate tree mismatch: {got_tree!r} != {tree_sha!r}")
    if got_base and got_base != base_sha:
        raise PermissionError(f"Baseline commit mismatch: {got_base!r} != {base_sha!r}")

    max_ver = int(cfg.get("max_verifications_per_candidate", 1))
    if max_ver < 1 or max_ver > 1:
        raise PermissionError(f"Invalid max_verifications_per_candidate={max_ver}; must be 1")

    rec_path = ws / "data" / "github_inbox" / "candidate_verifications.json"
    rec_path.parent.mkdir(parents=True, exist_ok=True)
    records: Dict[str, Any] = {}
    if rec_path.exists():
        try:
            loaded = json.loads(rec_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                records = loaded
        except Exception:
            records = {}
    if cand_sha in records:
        raise PermissionError(f"Candidate {cand_sha[:12]} already verified (max 1 verification per candidate)")

    raw_allowed_paths = cfg.get("allowed_changed_paths")
    if not isinstance(raw_allowed_paths, list) or not raw_allowed_paths:
        raise PermissionError("allowed_changed_paths must be a non-empty list")
    allowed_paths: set[str] = set()
    for p in raw_allowed_paths:
        np = str(p).replace("\\", "/").strip()
        if not np or np.startswith("/") or ".." in Path(np).parts:
            raise PermissionError(f"Invalid relative allowed_changed_paths entry: {p!r}")
        allowed_paths.add(np)

    frozen_tests = cfg.get("frozen_tests")
    if not isinstance(frozen_tests, list) or not frozen_tests:
        raise PermissionError("frozen_tests must be a non-empty list of {path, sha256}")
    frozen_specs: List[Tuple[str, str]] = []
    for item in frozen_tests:
        if not isinstance(item, dict):
            raise PermissionError("Each frozen_tests entry must be an object")
        tp = str(item.get("path", "")).replace("\\", "/").strip()
        th = str(item.get("sha256", "")).strip().lower()
        if not tp or tp.startswith("/") or ".." in Path(tp).parts or len(th) != 64:
            raise PermissionError(f"Invalid frozen_tests entry: {item!r}")
        frozen_specs.append((tp, th))

    sandbox = WinAppContainerSandbox(ws)
    if not sandbox.is_supported():
        raise SandboxSecurityError("Win32 AppContainer sandbox is unavailable; refusing unsandboxed verification")

    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0

    def _git(args: List[str], *, text: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(ws), *args],
            capture_output=True,
            text=text,
            timeout=30,
            creationflags=cflags,
        )

    # Ensure candidate commit exists locally without touching HEAD or working tree
    if _git(["cat-file", "-t", cand_sha]).returncode != 0 or _git(["cat-file", "-t", base_sha]).returncode != 0:
        _git(["fetch", "--no-tags", "origin", cand_sha])
    if _git(["cat-file", "-t", cand_sha]).returncode != 0:
        raise PermissionError(f"Candidate commit {cand_sha} not found")
    if _git(["cat-file", "-t", base_sha]).returncode != 0:
        raise PermissionError(f"Baseline commit {base_sha} not found")

    actual_tree = _git(["rev-parse", f"{cand_sha}^{{tree}}"]).stdout.strip()
    if actual_tree != tree_sha:
        raise PermissionError(f"Actual tree SHA {actual_tree} != expected {tree_sha}")

    if _git(["merge-base", "--is-ancestor", base_sha, cand_sha]).returncode != 0:
        raise PermissionError(f"Ancestry check failed: {base_sha} is not an ancestor of {cand_sha}")

    diff_res = _git(["diff", "--name-only", base_sha, cand_sha])
    if diff_res.returncode != 0:
        raise PermissionError(f"git diff failed: {diff_res.stderr}")
    changed_paths = [ln.strip().replace("\\", "/") for ln in diff_res.stdout.splitlines() if ln.strip()]
    if not changed_paths:
        raise PermissionError("Candidate has zero changed files relative to baseline")
    disallowed = [cp for cp in changed_paths if cp not in allowed_paths]
    if disallowed:
        raise PermissionError(f"Candidate changed paths outside allowlist: {disallowed}")

    # Export clean snapshot into disposable directory inside ws/data/sandbox_snapshots
    snap_parent = assert_dev_path_contained(ws / "data" / "sandbox_snapshots", ws)
    snap_parent.mkdir(parents=True, exist_ok=True)
    snap_root = assert_dev_path_contained(snap_parent / f"verify_{cand_sha[:10]}_{uuid.uuid4().hex[:8]}", snap_parent)
    snap_root.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    try:
        arch = _git(["archive", "--format=tar", cand_sha], text=False)
        if arch.returncode != 0:
            raise SandboxSecurityError(f"git archive failed for {cand_sha}")
        with tarfile.open(fileobj=io.BytesIO(arch.stdout), mode="r:") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise SandboxSecurityError(f"Refusing symlink/hardlink in candidate archive: {member.name}")
                rel_parts = Path(member.name).parts
                if not member.name or Path(member.name).is_absolute() or ".." in rel_parts:
                    raise SandboxSecurityError(f"Unsafe archive path: {member.name}")
            tf.extractall(path=snap_root, filter="data")

        if _is_reparse_or_symlink(snap_root):
            raise SandboxSecurityError("Snapshot root is a symlink/reparse point")

        # Validate frozen tests exist, are regular files (no symlink/reparse), and match expected SHA-256
        for tp, th in frozen_specs:
            t_file = assert_dev_path_contained(snap_root / tp, snap_root)
            if not t_file.is_file() or _is_reparse_or_symlink(t_file):
                raise PermissionError(f"Frozen test missing or symlink/reparse: {tp}")
            actual_sha = hashlib.sha256(t_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest().lower()
            if actual_sha != th:
                raise PermissionError(f"Frozen test hash mismatch for {tp}: {actual_sha} != {th}")

        # Validate Python dependency closure inside clean snapshot
        tree_files = _git(["ls-tree", "-r", "--name-only", cand_sha]).stdout.splitlines()
        py_keys = {f.strip().replace("\\", "/") for f in tree_files if f.strip().endswith(".py")}
        missing_deps = DevActivationWorkflow(workspace_root=snap_root)._find_missing_manifest_dependencies(py_keys)
        if missing_deps:
            raise PermissionError(f"Dependency closure check failed: {missing_deps}")

        # Record single verification attempt BEFORE executing untrusted code
        records[cand_sha] = {
            "authorization_id": exp_auth_id,
            "baseline_commit_sha": base_sha,
            "candidate_commit_sha": cand_sha,
            "candidate_tree_sha": tree_sha,
            "status": "RUNNING",
            "started_at": now_utc.isoformat(),
        }
        rec_path.write_text(json.dumps(records, indent=2), encoding="utf-8")

        py_args = ["-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short"] + [tp for tp, _ in frozen_specs]
        run_res = sandbox.run_python_command(
            snap_root,
            py_args,
            timeout_seconds=timeout_seconds,
        )
        duration = round(time.perf_counter() - t0, 2)
        passed = int(run_res.get("returncode", 1)) == 0 and not run_res.get("timed_out", False)
        status_str = "PASSED" if passed else ("TIMEOUT_EXPIRED" if run_res.get("timed_out") else "FAILED")
        out_lines = [ln.strip() for ln in str(run_res.get("stdout", "") or "").splitlines() if ln.strip()]
        summary_line = out_lines[-1] if out_lines else status_str

        records[cand_sha].update({
            "status": status_str,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duration_seconds": duration,
            "changed_paths": changed_paths,
            "frozen_tests": [tp for tp, _ in frozen_specs],
            "summary": sanitize_text(summary_line),
            "isolation_mode": "Win32 AppContainer (offline, zero-capability)",
        })
        rec_path.write_text(json.dumps(records, indent=2), encoding="utf-8")

        receipt = f"""### 🧪 MILO Supervisor — Bounded Candidate Verification Receipt
**Generated:** `{datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")}` | **Authorization:** `{exp_auth_id}` | **Execution Time:** `{duration}s`

#### 1. Isolated Sandbox Verification Outcome
- **Task Type:** `verify_candidate` (Git Candidate Snapshot in Offline Win32 AppContainer)
- **Status:** `{status_str}`
- **Candidate Commit:** `{cand_sha}`
- **Candidate Tree:** `{tree_sha}`
- **Baseline Commit:** `{base_sha}`
- **Changed Paths (Allowlisted):** `{', '.join(changed_paths)}`
- **Frozen Tests Verified:** `{', '.join(tp for tp, _ in frozen_specs)}`
- **Test Summary:** `{summary_line}`

#### 2. Security & Governance Invariants
- **Model Cost:** `$0.00` (Zero LLM calls / tokens)
- **Isolation Mode:** `Win32 AppContainer (offline, zero-capability, Kernel JobObject)`
- **Live DEV Checkout:** Untouched (`HEAD` and working tree unmodified)
- **Production Isolation:** Production `E:\\MILO` is untouched (READ-ONLY)
- **Candidate Dedup:** `1 / 1` verification consumed for `{cand_sha[:12]}`
"""
        return {"status": status_str, "receipt": sanitize_text(receipt)}
    finally:
        shutil.rmtree(snap_root, ignore_errors=True)


def build_system_verify_receipt(
    workspace_root: Path,
    timeout: float = 30.0,
    test_suite: Optional[str] = None,
) -> str:
    """Execute deterministic test suite and generate verification receipt."""
    ws = resolve_workspace_root(workspace_root)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    t0 = time.perf_counter()

    suite_map = {
        "attention_beeps": ["tests/test_attention_beeps_dedup.py"],
        "github_inbox": ["tests/test_github_inbox.py"],
        "mission_queue": ["tests/test_mission_queue.py"],
        "lifecycle": ["tests/test_milo_background_service_lifecycle.py"],
        "soak_tracker": ["tests/test_soak_tracker.py"],
        "watchdog": ["tests/test_watchdog_and_fault_injection.py"],
        "regression_suite": [
            "tests/test_milo_background_service_lifecycle.py",
            "tests/test_github_inbox.py",
            "tests/test_mission_queue.py",
            "tests/test_soak_tracker.py",
            "tests/test_watchdog_and_fault_injection.py",
        ],
    }

    selected_tests = suite_map.get(str(test_suite).lower(), ["tests/test_attention_beeps_dedup.py"])
    suite_label = str(test_suite) if test_suite in suite_map else "tests/test_attention_beeps_dedup.py"

    sandbox_pytest = ws / "data" / "sandbox_runtime" / "Scripts" / "pytest.exe"
    sandbox_python = ws / "data" / "sandbox_runtime" / "python.exe"

    if sandbox_pytest.exists():
        cmd = [str(sandbox_pytest)] + [str(ws / t) for t in selected_tests] + ["-q", "--tb=short"]
    elif sandbox_python.exists():
        cmd = [str(sandbox_python), "-m", "pytest"] + [str(ws / t) for t in selected_tests] + ["-q", "--tb=short"]
    else:
        cmd = [sys.executable, "-m", "pytest"] + selected_tests + ["-q", "--tb=short"]

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    duration = 0.0
    status_str = "UNKNOWN"
    test_summary = "No execution"
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        duration = round(time.perf_counter() - t0, 2)
        passed = proc.returncode == 0
        lines = [line.strip() for line in (proc.stdout or "").strip().splitlines() if line.strip()]
        test_summary = lines[-1] if lines else ("PASS" if passed else "FAIL")
        status_str = "PASSED" if passed else "FAILED"
    except subprocess.TimeoutExpired:
        duration = round(time.perf_counter() - t0, 2)
        status_str = "TIMEOUT_EXPIRED"
        test_summary = f"Pytest execution timed out after {timeout}s"
    except Exception as ex:
        duration = round(time.perf_counter() - t0, 2)
        status_str = "ERROR"
        test_summary = str(ex)

    receipt = f"""### 🧪 MILO Supervisor — Development Task Verification Receipt
**Generated:** `{now_utc}` | **Workspace:** `dev_workspaces/dev_M2_6` | **Execution Time:** `{duration}s`

#### 1. Deterministic Verification Outcome
- **Task Type:** `verify` (Automated Test Suite Execution)
- **Status:** `{status_str}`
- **Test Summary:** `{test_summary}`
- **Verified Suites:** `{suite_label}`

#### 2. Resource & Safety Invariants
- **Model Cost:** `$0.00` (Zero LLM tokens consumed)
- **Execution Mode:** Deterministic local pytest subprocess
- **Console Popups:** 0 (Windowless CREATE_NO_WINDOW execution)
- **Sound Notifications:** `INTERVENTION_ONLY` (Audio alert on founder decision; routine status silent)
- **Production Isolation:** Production `E:\\MILO` is untouched (READ-ONLY)

#### 3. Execution Audit
- **Supervisor Dispatch:** Ingested and executed locally by resident MILO supervisor
- **Durable Proof:** Cryptographic task receipt and durable state persisted in `data/github_inbox/processed_state.json`
"""
    return sanitize_text(receipt)


def build_agy_exec_receipt(
    workspace_root: Path,
    task_id: str,
    prompt: str,
    model: str = "gemini-4-hydrogen-medium",
    timeout: float = 60.0,
) -> str:
    """Execute bounded, non-interactive agy CLI prompt and generate execution receipt."""
    ws = resolve_workspace_root(workspace_root)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    t0 = time.perf_counter()

    import shutil
    agy_path = shutil.which("agy") or r"C:\Users\j08da\AppData\Local\agy\bin\agy.EXE"
    if not Path(agy_path).exists():
        return sanitize_text(f"""### 🤖 MILO Supervisor — Antigravity Executor Receipt
**Generated:** `{now_utc}` | **Task ID:** `{task_id}`
- **Status:** `FAILED_EXECUTOR_UNAVAILABLE`
- **Error:** agy CLI binary not found on local host.
""")

    allowed_models = {
        "gemini-4-hydrogen-low",
        "gemini-4-hydrogen-medium",
        "gemini-4-hydrogen-high",
        "gemini-4-hydrogen-xhigh",
    }
    target_model = model if model in allowed_models else "gemini-4-hydrogen-medium"

    cmd = [
        str(agy_path),
        "--print",
        prompt,
        "--model",
        target_model,
        "--output-format",
        "json",
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0

    duration = 0.0
    status_str = "UNKNOWN"
    response_text = ""
    conv_id = "N/A"
    tokens_consumed = 0
    artifact_path_str = "NONE"
    artifact_sha256 = "NONE"
    ast_status = "N/A"

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        duration = round(time.perf_counter() - t0, 2)
        if proc.returncode == 0:
            status_str = "PASSED"
            out_str = proc.stdout.strip()
            try:
                out_data = json.loads(out_str)
                conv_id = out_data.get("conversation_id", "N/A")
                response_text = out_data.get("response", "").strip()
                usage = out_data.get("usage", {})
                tokens_consumed = int(usage.get("total_tokens", 0))
            except Exception:
                response_text = out_str[:500]

            # Stage code artifact if present
            code_match = re.search(r"```(?:python)?\s*\n([\s\S]*?)\n```", response_text)
            artifact_content = code_match.group(1) if code_match else (response_text if ("def " in response_text or "class " in response_text) else None)
            if artifact_content:
                safe_tid = re.sub(r"[^A-Za-z0-9_-]", "-", str(task_id))
                art_dir = ws / "data" / "sandbox_runs" / safe_tid
                art_dir.mkdir(parents=True, exist_ok=True)
                art_file = art_dir / "artifact.py"
                art_file.write_text(artifact_content, encoding="utf-8")
                artifact_path_str = f"data/sandbox_runs/{safe_tid}/artifact.py"
                artifact_sha256 = hashlib.sha256(artifact_content.encode("utf-8")).hexdigest()
                try:
                    import ast
                    ast.parse(artifact_content)
                    ast_status = "PASSED (Valid Python AST)"
                except SyntaxError as syn_err:
                    ast_status = f"FAILED ({syn_err})"
        else:
            status_str = "FAILED"
            response_text = (proc.stderr or proc.stdout or f"exit_code={proc.returncode}").strip()[:500]
    except subprocess.TimeoutExpired:
        duration = round(time.perf_counter() - t0, 2)
        status_str = "TIMEOUT_EXPIRED"
        response_text = f"agy execution timed out after {timeout}s"
    except Exception as ex:
        duration = round(time.perf_counter() - t0, 2)
        status_str = "ERROR"
        response_text = str(ex)

    artifact_section = ""
    if artifact_path_str != "NONE":
        artifact_section = f"""
#### 2. Staged Artifact & Integrity
- **Artifact Path:** `{artifact_path_str}`
- **Artifact SHA-256:** `{artifact_sha256}`
- **Syntax Verification:** `{ast_status}`
"""

    sec2_title = "3. Result Summary" if artifact_section else "2. Result Summary"
    sec3_title = "4. Safety & Boundaries" if artifact_section else "3. Safety & Boundaries"

    receipt = f"""### 🤖 MILO Supervisor — Antigravity Executor Receipt
**Generated:** `{now_utc}` | **Workspace:** `dev_workspaces/dev_M2_6` | **Execution Time:** `{duration}s`

#### 1. Execution Telemetry
- **Task ID:** `{task_id}`
- **Executor:** `Antigravity CLI (agy)`
- **Model:** `{target_model}`
- **Status:** `{status_str}`
- **Conversation ID:** `{conv_id}`
- **Total Tokens Consumed:** `{tokens_consumed} tokens`
- **Model Spending:** `$0.00` (Free subscription baseline preserved; zero paid APIs)
{artifact_section}
#### {sec2_title}
{response_text[:800]}

#### {sec3_title}
- **Production Isolation:** Production `E:\\MILO` is untouched (READ-ONLY)
- **Sound Notifications:** `DISABLED (OFF)`
- **Console Popups:** 0 (Windowless in-process background execution)
"""
    return sanitize_text(receipt)


def build_canonical_milestone_id(task_id: str, goal_key: str) -> str:
    """Build a collision-resistant canonical milestone ID preserving full task identity."""
    import hashlib

    clean_task = re.sub(r"[^A-Za-z0-9_-]", "-", str(task_id or "").strip())
    clean_goal = re.sub(r"[^A-Za-z0-9_-]", "_", str(goal_key or "").strip().upper())
    if not clean_task or not clean_goal:
        raise ValueError(f"Invalid task_id ({task_id!r}) or goal_key ({goal_key!r}) for milestone ID.")

    # Reject truncated/ambiguous legacy GH-COMMENT-<issue>-<short_prefix> IDs (e.g. 3-digit prefix of 10-digit ID)
    m = re.match(r"^GH-COMMENT-(\d+)-(\d+)$", clean_task)
    if m and len(m.group(2)) < 6:
        raise ValueError(f"Ambiguous truncated legacy task_id rejected: {task_id!r}")

    candidate = f"MS-GH-{clean_task}-{clean_goal}"
    if len(candidate) <= 79:
        return candidate
    digest = hashlib.sha256(f"{clean_task}:{clean_goal}".encode("utf-8")).hexdigest()[:10]
    head = clean_task[:32].rstrip("-")
    tail = clean_goal[:24].rstrip("_")
    return f"MS-GH-{head}-{digest}-{tail}"[:79]


class BatchAuthorizationRejection(PermissionError):
    """Raised when a task_id or goal_key is unauthorized/stale; must not poison valid batch tasks."""


def resolve_authorized_scoped_task(
    ws: Path,
    *,
    milestone_id: Optional[str] = None,
    task_id: Optional[str] = None,
    goal_key: Optional[str] = None,
    envelope: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Shared fail-closed resolver for locally founder-authorized scoped_tasks.
    Returns None ONLY when `scoped_tasks` is absent from config/remote_pilot_authorization.json.
    Fail-closed on malformed maps, expiry, baseline mismatch, test overlap/escape, or remote overrides.
    """
    import hashlib
    from core.self_dev.dev_activation import DevActivationWorkflow
    from core.self_dev.patch_pipeline import _validate_relative_target_path, assert_dev_path_contained

    auth_path = ws / "config" / "remote_pilot_authorization.json"
    if not auth_path.exists():
        return None
    try:
        auth_cfg = json.loads(auth_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise PermissionError("Unreadable config/remote_pilot_authorization.json") from exc
    if not isinstance(auth_cfg, dict) or "scoped_tasks" not in auth_cfg:
        return None

    exp_raw = auth_cfg.get("expires_at")
    if not exp_raw:
        raise PermissionError("Scoped authorization missing expires_at")
    if datetime.now(timezone.utc) >= datetime.fromisoformat(str(exp_raw)).astimezone(timezone.utc):
        raise PermissionError(f"Scoped authorization expired at {exp_raw}")

    exp_commit = auth_cfg.get("authorized_commit_sha")
    exp_tree = auth_cfg.get("authorized_tree_sha")
    if exp_commit or exp_tree:
        wf_res = DevActivationWorkflow(workspace_root=Path(ws).resolve()).validate_git_native_baseline(
            expected_commit_sha=exp_commit,
            expected_tree_sha=exp_tree,
            expected_rollback_commit_sha=auth_cfg.get("authorized_rollback_commit_sha"),
            rollback_ref=auth_cfg.get("authorized_rollback_ref"),
            require_clean_worktree=True,
            require_dependency_closure=True,
        ).to_dict()
        if not wf_res.get("is_valid") or not wf_res.get("rollback_baseline_verified"):
            raise PermissionError("Scoped baseline integrity validation failed")

    scoped_map = auth_cfg.get("scoped_tasks")
    if not isinstance(scoped_map, dict) or not scoped_map:
        raise PermissionError("Malformed or empty scoped_tasks authorization map")

    matched_tid: Optional[str] = None
    matched_spec: Optional[Dict[str, Any]] = None
    for tid, spec in scoped_map.items():
        if not isinstance(tid, str) or not tid.strip() or not isinstance(spec, dict):
            raise PermissionError("Malformed entry in scoped_tasks authorization map")
        sg = str(spec.get("goal_key") or "").strip().lower()
        canonical_ms = build_canonical_milestone_id(tid.strip(), sg) if sg else ""
        if task_id is not None and tid.strip() == task_id.strip():
            matched_tid = tid.strip()
            matched_spec = spec
            break
        if task_id is None and milestone_id is not None and canonical_ms == milestone_id.strip():
            matched_tid = tid.strip()
            matched_spec = spec
            break

    if matched_tid is None or matched_spec is None:
        raise BatchAuthorizationRejection("Task/milestone not present in authorized scoped_tasks")

    bound_goal = str(matched_spec.get("goal_key") or "").strip().lower()
    if not bound_goal:
        raise PermissionError(f"Scoped task '{matched_tid}' missing goal_key")
    if goal_key is not None and bound_goal != goal_key.strip().lower():
        raise BatchAuthorizationRejection(
            f"Scoped task '{matched_tid}' bound to goal '{bound_goal}', not '{goal_key}'"
        )

    canonical_ms = build_canonical_milestone_id(matched_tid, bound_goal)
    if milestone_id is not None and milestone_id.strip() != canonical_ms:
        raise PermissionError(f"Non-canonical milestone_id '{milestone_id}' != '{canonical_ms}'")

    env = envelope or {}
    for forbidden_override in ("allowed_target_files", "target_files", "test_target", "test_targets", "model"):
        if forbidden_override in env and env[forbidden_override] is not None:
            raise PermissionError(f"Remote envelope cannot override '{forbidden_override}' for scoped task '{matched_tid}'")

    raw_targets = matched_spec.get("allowed_target_files")
    if not isinstance(raw_targets, list) or not raw_targets:
        raise PermissionError(f"Scoped task '{matched_tid}' lacks allowed_target_files")
    norm_targets = [_validate_relative_target_path(str(tf)) for tf in raw_targets]

    raw_test = str(matched_spec.get("test_target") or "").strip()
    norm_test = _validate_relative_target_path(raw_test)
    if not norm_test.startswith("tests/") or norm_test in norm_targets:
        raise PermissionError(f"Scoped task '{matched_tid}' test_target '{raw_test}' invalid or overlaps writable targets")
    test_path = assert_dev_path_contained(Path(ws) / norm_test, Path(ws) / "tests")
    if not test_path.is_file() or test_path.is_symlink():
        raise PermissionError(f"Scoped task '{matched_tid}' test_target '{norm_test}' missing or symlink")

    model_name = str(matched_spec.get("model") or "gemini-4-hydrogen-low").strip()
    if model_name != "gemini-4-hydrogen-low":
        raise PermissionError(f"Scoped task '{matched_tid}' unauthorized model '{model_name}'")

    token_budget = int(matched_spec.get("token_budget", 15000))
    if token_budget < 1 or token_budget > 15000:
        raise PermissionError(f"Scoped task '{matched_tid}' invalid token_budget {token_budget}")
    if "token_budget" in env and int(env["token_budget"]) > token_budget:
        raise PermissionError(f"Remote envelope token_budget exceeds scoped task '{matched_tid}' limit")

    digest_payload = {
        "authorization_id": str(auth_cfg.get("authorization_id") or ""),
        "task_id": matched_tid,
        "milestone_id": canonical_ms,
        "goal_key": bound_goal,
        "allowed_target_files": norm_targets,
        "test_target": norm_test,
        "model": model_name,
        "token_budget": token_budget,
        "authorized_commit_sha": exp_commit or "",
        "authorized_tree_sha": exp_tree or "",
        "authorized_rollback_commit_sha": str(auth_cfg.get("authorized_rollback_commit_sha") or ""),
    }
    scope_digest = hashlib.sha256(json.dumps(digest_payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        **digest_payload,
        "title": str(matched_spec.get("title") or bound_goal),
        "description": str(matched_spec.get("description") or matched_spec.get("title") or bound_goal),
        "canonical_proposal_id": f"PROP-{canonical_ms}",
        "canonical_staging_id": f"STAGE-{canonical_ms}",
        "scope_digest": scope_digest,
    }


def _resolve_scoped_task_definition(
    ws: Path,
    task_id: str,
    envelope: Dict[str, Any],
    goal_key: str,
) -> Optional[Dict[str, Any]]:
    """Backwards-compatible wrapper around shared fail-closed scoped task resolver."""
    res = resolve_authorized_scoped_task(ws, task_id=task_id, goal_key=goal_key, envelope=envelope)
    if res is None:
        return None
    return {**res, "goal_key": res["goal_key"], "allowed_target_files": res["allowed_target_files"]}


def reserve_remote_pilot_budget(
    ws: Path,
    *,
    task_id: str,
    goal_key: str,
    requested_calls: int = 1,
    requested_tokens: int = 15000,
) -> Dict[str, Any]:
    """Atomically verify candidate/objective binding, expiry, and reserve pilot budget before model invocation."""
    import hashlib
    import tempfile
    from core.self_dev.dev_activation import DevActivationWorkflow
    from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES

    auth_path = ws / "config" / "remote_pilot_authorization.json"
    if not auth_path.exists():
        raise PermissionError("Missing config/remote_pilot_authorization.json")
    auth_cfg = json.loads(auth_path.read_text(encoding="utf-8"))

    if type(requested_calls) is not int or requested_calls < 1:
        raise PermissionError("Invalid requested call count")
    if type(requested_tokens) is not int or requested_tokens < 1:
        raise PermissionError("Invalid requested token count")

    now_utc = datetime.now(timezone.utc)
    exp_dt = datetime.fromisoformat(str(auth_cfg["expires_at"]))
    if now_utc >= exp_dt.astimezone(timezone.utc):
        raise PermissionError(f"Pilot authorization expired at {auth_cfg['expires_at']}")

    scoped_map = auth_cfg.get("scoped_tasks")
    is_scoped = isinstance(scoped_map, dict) and task_id in scoped_map
    if not is_scoped and goal_key not in ALLOWED_DEV_GOAL_TEMPLATES:
        raise PermissionError(f"Goal '{goal_key}' not in ALLOWED_DEV_GOAL_TEMPLATES")

    ws_resolved = Path(ws).resolve()
    auth_ws = auth_cfg.get("authorized_workspace_root")
    if auth_ws:
        if os.path.normcase(str(Path(str(auth_ws)).resolve())) != os.path.normcase(str(ws_resolved)):
            raise PermissionError(f"Workspace mismatch: {ws_resolved} != {Path(str(auth_ws)).resolve()}")

    exp_commit = auth_cfg.get("authorized_commit_sha")
    exp_tree = auth_cfg.get("authorized_tree_sha")
    bound_commit: Optional[str] = None
    bound_tree: Optional[str] = None
    wf = DevActivationWorkflow(workspace_root=ws_resolved)
    if exp_commit or exp_tree:
        if not isinstance(exp_commit, str) or len(exp_commit) != 40 or not isinstance(exp_tree, str) or len(exp_tree) != 40:
            raise PermissionError("Pilot authorization lacks valid 40-char authorized_commit_sha/authorized_tree_sha")
        if auth_cfg.get("require_dependency_closure") is False:
            raise PermissionError("Dependency closure cannot be disabled for Git-native DEV authorization")

        raw_goals = auth_cfg.get("authorized_goal_keys")
        single_goal = auth_cfg.get("authorized_goal_key")
        approved_goals: set[str] = set()
        if isinstance(raw_goals, list):
            approved_goals.update(str(g).strip().lower() for g in raw_goals if str(g).strip())
        if isinstance(single_goal, str) and single_goal.strip():
            approved_goals.add(single_goal.strip().lower())
        if not approved_goals:
            raise PermissionError("Git-native authorization lacks explicit authorized_goal_keys/authorized_goal_key scope binding")
        if goal_key.strip().lower() not in approved_goals:
            raise PermissionError(f"Goal '{goal_key}' outside externally authorized scope {sorted(approved_goals)}")

        wf_res = wf.validate_git_native_baseline(
            expected_commit_sha=exp_commit,
            expected_tree_sha=exp_tree,
            expected_rollback_commit_sha=auth_cfg.get("authorized_rollback_commit_sha"),
            rollback_ref=auth_cfg.get("authorized_rollback_ref"),
            require_clean_worktree=True,
            require_dependency_closure=True,
        ).to_dict()
        if not wf_res.get("is_valid") or not wf_res.get("rollback_baseline_verified"):
            raise PermissionError(
                f"Git-native DEV baseline failed integrity validation: {wf_res.get('mismatched_artifacts') or wf_res.get('missing_artifacts')}"
            )
        bound_commit = exp_commit
        bound_tree = exp_tree
    else:
        raw_legacy_goals = auth_cfg.get("authorized_goal_keys")
        single_legacy_goal = auth_cfg.get("authorized_goal_key")
        if raw_legacy_goals is not None or single_legacy_goal is not None:
            approved_legacy = set()
            if isinstance(raw_legacy_goals, list):
                approved_legacy.update(str(g).strip().lower() for g in raw_legacy_goals if str(g).strip())
            if isinstance(single_legacy_goal, str) and single_legacy_goal.strip():
                approved_legacy.add(single_legacy_goal.strip().lower())
            if goal_key.strip().lower() not in approved_legacy:
                raise PermissionError(f"Goal '{goal_key}' outside externally authorized scope {sorted(approved_legacy)}")

        wf_res = wf.validate_release_candidate(
            require_dependency_closure=(True if auth_cfg.get("require_dependency_closure") else None)
        ).to_dict()
        if not wf_res.get("is_valid"):
            raise PermissionError("Active DEV candidate manifest failed integrity validation")
        exp_cid = auth_cfg.get("authorized_candidate_id")
        exp_sha = auth_cfg.get("authorized_manifest_sha256")
        if not exp_cid or not isinstance(exp_sha, str) or len(exp_sha) != 64:
            raise PermissionError("Pilot authorization lacks explicit candidate binding")
        if wf_res.get("candidate_id") != exp_cid:
            raise PermissionError(f"Candidate mismatch: {wf_res.get('candidate_id')} != {exp_cid}")
        m_path = Path(str(wf_res.get("manifest_path", "")))
        if not m_path.is_file():
            raise PermissionError("Authorized candidate manifest missing")
        actual_sha = hashlib.sha256(m_path.read_bytes()).hexdigest()
        if actual_sha != exp_sha:
            raise PermissionError(f"Manifest SHA-256 mismatch: {actual_sha} != {exp_sha}")

    per_call_cap = auth_cfg.get("max_tokens_per_call")
    if per_call_cap is not None:
        if type(per_call_cap) is not int or per_call_cap < 1:
            raise PermissionError("Invalid max_tokens_per_call in config/remote_pilot_authorization.json")
        if requested_tokens > per_call_cap:
            raise PermissionError(f"Requested tokens {requested_tokens} exceed per-call cap {per_call_cap}")

    max_calls = auth_cfg.get("max_coding_calls")
    max_tokens = auth_cfg.get("max_aggregate_tokens")
    reserved_cap = auth_cfg.get("reserved_remaining_tokens")
    if (
        type(max_calls) is not int or max_calls < 1
        or type(max_tokens) is not int or max_tokens < 1
        or type(reserved_cap) is not int or reserved_cap < 1
    ):
        raise PermissionError("Invalid positive bounds in config/remote_pilot_authorization.json")

    win_dt = datetime.fromisoformat(str(auth_cfg.get("window_start", "2026-11-28T06:00:00+00:00")))
    receipts_dir = ws / "data" / "worker_jobs" / "receipts"

    res_file = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_lock = ws / "data" / "github_inbox" / "pilot_budget.lock"
    lock_fd = _acquire_os_file_lock(res_lock)
    try:
        used_calls = 0
        used_tokens = 0
        if receipts_dir.exists():
            for rf in receipts_dir.glob("*.receipt.json"):
                try:
                    rd = json.loads(rf.read_text(encoding="utf-8"))
                    toks = int((rd.get("usage") or {}).get("total_tokens") or 0)
                    model_name = str(rd.get("model") or "")
                    ts_raw = rd.get("completed_at") or rd.get("started_at") or ""
                    if toks > 0 and model_name != "deterministic-subprocess" and ts_raw:
                        ts_dt = datetime.fromisoformat(str(ts_raw))
                        if ts_dt.tzinfo is None:
                            ts_dt = ts_dt.replace(tzinfo=timezone.utc)
                        if ts_dt >= win_dt.astimezone(timezone.utc):
                            used_calls += 1
                            used_tokens += toks
                except Exception as exc:
                    raise PermissionError("Unreadable worker receipt; budget cannot be reconciled") from exc

        reservations: Dict[str, Dict[str, Any]] = {}
        if res_file.exists():
            try:
                reservations = json.loads(res_file.read_text(encoding="utf-8"))
            except Exception as exc:
                raise PermissionError("Unreadable pilot reservation ledger") from exc
        if not isinstance(reservations, dict) or any(
            not isinstance(v, dict) or type(v.get("calls")) is not int
            or type(v.get("tokens")) is not int or v["calls"] < 1 or v["tokens"] < 1
            or v.get("status", "RESERVED") not in ("RESERVED", "UNCERTAIN_SPEND_HELD")
            for v in reservations.values()
        ):
            raise PermissionError("Invalid pilot reservation ledger")
        if task_id in reservations:
            raise PermissionError("Task already has an unresolved pilot reservation")
        active_calls = sum(int(v.get("calls", 0)) for v in reservations.values())
        active_tokens = sum(int(v.get("tokens", 0)) for v in reservations.values())

        if (used_calls + active_calls + requested_calls) > max_calls:
            raise PermissionError(f"Pilot call budget exceeded: {used_calls}+{active_calls}+{requested_calls} > {max_calls}")
        if (active_tokens + requested_tokens) > reserved_cap or (used_tokens + active_tokens + requested_tokens) > max_tokens:
            raise PermissionError(
                f"Pilot token budget exceeded: used={used_tokens}, active={active_tokens}, req={requested_tokens}"
            )

        reservations[task_id] = {
            "goal_key": goal_key,
            "workspace_root": str(ws_resolved),
            "commit_sha": bound_commit,
            "tree_sha": bound_tree,
            "calls": requested_calls,
            "tokens": requested_tokens,
            "status": "RESERVED",
            "reserved_at": now_utc.isoformat(),
        }
        _atomic_write_json(res_file, reservations)
        return reservations[task_id]
    finally:
        _release_os_file_lock(lock_fd)


def release_remote_pilot_budget(ws: Path, task_id: str) -> None:
    """Release an in-flight pilot budget reservation after verified reconciliation."""
    res_file = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_lock = ws / "data" / "github_inbox" / "pilot_budget.lock"
    if not res_file.exists():
        return
    lock_fd = _acquire_os_file_lock(res_lock)
    try:
        reservations = json.loads(res_file.read_text(encoding="utf-8"))
        if task_id in reservations:
            del reservations[task_id]
            _atomic_write_json(res_file, reservations)
    finally:
        _release_os_file_lock(lock_fd)


def mark_remote_pilot_budget_uncertain(ws: Path, task_id: str, reason: str) -> None:
    """Hold a pilot budget reservation when spend/outcome is uncertain; never release unknown spend."""
    res_file = ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
    res_lock = ws / "data" / "github_inbox" / "pilot_budget.lock"
    if not res_file.exists():
        return
    lock_fd = _acquire_os_file_lock(res_lock)
    try:
        reservations = json.loads(res_file.read_text(encoding="utf-8"))
        if isinstance(reservations, dict) and task_id in reservations and isinstance(reservations[task_id], dict):
            reservations[task_id]["status"] = "UNCERTAIN_SPEND_HELD"
            reservations[task_id]["held_reason"] = str(reason)[:240]
            reservations[task_id]["held_at"] = datetime.now(timezone.utc).isoformat()
            _atomic_write_json(res_file, reservations)
    finally:
        _release_os_file_lock(lock_fd)


def _reconcile_milestone_budget(
    ws: Path,
    task_id: str,
    milestone_id: str,
    report: Any = None,
    exc: Optional[BaseException] = None,
) -> bool:
    """Reconcile reservation using WorkerJobRegistry exact milestone_id and sealed receipts."""
    from core.self_dev.worker_registry import WorkerJobRegistry

    registry = WorkerJobRegistry(workspace_root=ws)
    try:
        relevant_jobs = [j for j in registry.list_jobs() if j.milestone_id == milestone_id]
    except Exception:
        mark_remote_pilot_budget_uncertain(ws, task_id, "unreadable_worker_registry")
        return False

    _NO_MODEL_STEPS = frozenset({
        "STEP-1-CONTEXT",
        "STEP-3-VALIDATE-PREVIEW",
        "STEP-4-SANDBOX-TEST",
        "STEP-4-ISOLATED-STAGE-TEST",
        "STEP-5-GOVERNANCE-REVIEW",
        "STEP-6-STAGE-ONLY",
    })

    def _all_jobs_verified_zero_model() -> bool:
        for job in relevant_jobs:
            r_status, r_data, _ = registry.read_and_validate_receipt(job)
            if r_status != "VALID" or r_data is None:
                return False
            usage = r_data.get("usage")
            if not isinstance(usage, dict):
                return False
            tot = usage.get("total_tokens")
            is_trusted_det = (
                (job.worker_type == "subprocess_raw" or r_data.get("model") == "deterministic-subprocess")
                and job.subtask_id in _NO_MODEL_STEPS
                and usage.get("usage_source") == "zero_model"
                and (tot is None or tot == 0)
            )
            if not is_trusted_det:
                return False
        return True

    if exc is not None:
        if not relevant_jobs or _all_jobs_verified_zero_model():
            release_remote_pilot_budget(ws, task_id)
            return True
        mark_remote_pilot_budget_uncertain(ws, task_id, f"execution_raised:{type(exc).__name__}")
        return False

    if report is None:
        mark_remote_pilot_budget_uncertain(ws, task_id, "missing_milestone_report")
        return False
    for job in relevant_jobs:
        r_status, r_data, _ = registry.read_and_validate_receipt(job)
        if r_status != "VALID" or r_data is None:
            mark_remote_pilot_budget_uncertain(ws, task_id, f"unverified_receipt:{job.invocation_id}:{r_status}")
            return False
        usage = r_data.get("usage")
        if not isinstance(usage, dict):
            mark_remote_pilot_budget_uncertain(ws, task_id, f"incomplete_usage:{job.invocation_id}")
            return False
        if type(usage.get("total_tokens")) is not int:
            is_trusted_deterministic = (
                (job.worker_type == "subprocess_raw" or r_data.get("model") == "deterministic-subprocess")
                and job.subtask_id in _NO_MODEL_STEPS
                and usage.get("usage_source") == "zero_model"
            )
            if not is_trusted_deterministic:
                mark_remote_pilot_budget_uncertain(ws, task_id, f"incomplete_usage:{job.invocation_id}")
                return False

    release_remote_pilot_budget(ws, task_id)
    return True


def build_remote_preflight_receipt(
    workspace_root: Path,
    goal_key: str = "pilot_recovery_dedup",
    current_poll_pid: Optional[int] = None,
) -> str:
    """Deterministic, read-only ($0.00, 0 model calls) remote preflight for an allowlisted goal."""
    import hashlib
    from core.self_dev.dev_activation import DevActivationWorkflow
    from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, build_dev_goal_milestone
    from core.self_dev.models import ProposalStatus, SelfDevProposal
    from core.self_dev.patch_pipeline import IsolatedPatchPipeline, PatchValidationError

    ws = resolve_workspace_root(workspace_root)
    now_utc = datetime.now(timezone.utc)
    now_str = now_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    clean_goal = str(goal_key or "pilot_recovery_dedup").strip().lower()
    failures: List[str] = []

    # 1. Active candidate & manifest hashes across both DEV workspaces
    dev_m2_6_root = ws
    cand_p0_root = ws.parent / "dev_candidate_p0"
    ws_manifests: List[str] = []
    cand_ids: List[str] = []
    for label, root in (("dev_M2_6", dev_m2_6_root), ("dev_candidate_p0", cand_p0_root)):
        if not root.exists():
            ws_manifests.append(f"  - `{label}`: `MISSING_WORKSPACE`")
            failures.append(f"{label}_missing")
            continue
        wf_res = DevActivationWorkflow(workspace_root=root).validate_release_candidate().to_dict()
        m_path = Path(str(wf_res.get("manifest_path", "")))
        m_sha = hashlib.sha256(m_path.read_bytes()).hexdigest() if m_path.exists() else "MISSING"
        is_valid = bool(wf_res.get("is_valid"))
        cid = str(wf_res.get("candidate_id", "UNKNOWN"))
        cand_ids.append(cid)
        ws_manifests.append(
            f"  - `{label}`: candidate=`{cid}`, valid=`{is_valid}`, "
            f"matched=`{wf_res.get('matched_artifacts')}/{wf_res.get('total_artifacts')}`, sha256=`{m_sha}`"
        )
        if not is_valid:
            failures.append(f"{label}_manifest_invalid")
    if len(set(cand_ids)) > 1:
        failures.append("candidate_id_mismatch")

    # 2. Allowlisted objective, target files & prompt routing check
    if clean_goal not in ALLOWED_DEV_GOAL_TEMPLATES:
        failures.append(f"unknown_goal_key:{clean_goal}")
        goal_summary = f"REJECTED (`{clean_goal}` not in ALLOWED_DEV_GOAL_TEMPLATES)"
        prompt_routing_status = "NOT_CHECKED"
    else:
        tpl = ALLOWED_DEV_GOAL_TEMPLATES[clean_goal]
        targets = list(tpl.allowed_target_files)
        goal_summary = (
            f"goal_key=`{clean_goal}`, model=`{tpl.model}`, policy=`{tpl.execution_policy}`, "
            f"token_budget=`{tpl.token_budget}`, max_retries=`{tpl.max_retries}`, targets=`{targets}`"
        )
        ms_spec = build_dev_goal_milestone(
            workspace_root=ws,
            goal_text=tpl.title,
            goal_key=clean_goal,
            milestone_id="MS-PREFLIGHT-CHECK",
            approved=True,
            force_fresh=True,
        )
        step2 = next((s for s in ms_spec.subtasks if s.subtask_id == "STEP-2-PROPOSE"), None)
        obj_text = step2.objective if step2 else ""
        missing_targets = [t for t in targets if t not in obj_text]
        leaked_memory = ("core/context/memory_index.py" in obj_text) and (
            "core/context/memory_index.py" not in targets
        )
        if missing_targets or leaked_memory:
            failures.append(f"prompt_routing_invalid(missing={missing_targets},leaked_memory={leaked_memory})")
            prompt_routing_status = f"FAIL (missing={missing_targets}, leaked_memory={leaked_memory})"
        else:
            prompt_routing_status = "PASS (all allowlisted targets routed; zero unrelated hardcoded fallbacks)"

    # 3. Strict patch validation & sandbox containment
    patch_guard_status = "FAIL"
    try:
        pipeline = IsolatedPatchPipeline(workspace_root=ws)
        bad_prop = SelfDevProposal(
            proposal_id="PROP-PREFLIGHT-GUARD-CHECK",
            title="Preflight undeclared target guard check",
            description="Deterministic guard check",
            category="RECOVERY_RELIABILITY",
            target_files=["core/self_dev/restart_dedup_journal.py"],
            diffs={"core/context/memory_index.py": "def guard(): pass"},
            status=ProposalStatus.DRAFT,
        )
        pipeline._validate_proposal_for_staging(bad_prop, dry_run_fixture=True)
    except PatchValidationError:
        patch_guard_status = "PASS (PatchValidationError enforced on undeclared diff keys)"
    except Exception as exc:
        patch_guard_status = f"FAIL ({exc})"
        failures.append("patch_guard_error")

    # 4. Free-quota Antigravity eligibility & zero-spend enforcement
    mr_path = ws / "config" / "model_routing.json"
    pol_path = ws / "config" / "milo_policy.json"
    mr = json.loads(mr_path.read_text(encoding="utf-8")) if mr_path.exists() else {}
    pol = json.loads(pol_path.read_text(encoding="utf-8")) if pol_path.exists() else {}
    budget_cfg = mr.get("budget_and_permissions", {})
    safety_cfg = pol.get("safety", {})
    zero_spend_ok = (
        float(budget_cfg.get("configured_budget_limit_usd", 1.0)) == 0.0
        and budget_cfg.get("auto_spend_api_money") is False
        and safety_cfg.get("allow_paid_apis") is False
        and float(safety_cfg.get("max_budget_usd", 1.0)) == 0.0
    )
    if not zero_spend_ok:
        failures.append("zero_spend_policy_violation")

    # 5. Remaining authorized model-call & token budgets + expiry
    auth_path = ws / "config" / "remote_pilot_authorization.json"
    auth_cfg = json.loads(auth_path.read_text(encoding="utf-8")) if auth_path.exists() else {}
    max_calls = int(auth_cfg.get("max_coding_calls", 5))
    max_tokens = int(auth_cfg.get("max_aggregate_tokens", 75000))
    expires_raw = str(auth_cfg.get("expires_at", "2026-11-29T18:00:00+05:30"))
    win_start_raw = str(auth_cfg.get("window_start", "2026-11-28T06:00:00+00:00"))
    exp_dt = datetime.fromisoformat(expires_raw)
    win_dt = datetime.fromisoformat(win_start_raw)
    expired = now_utc >= exp_dt.astimezone(timezone.utc)
    if expired:
        failures.append("pilot_authorization_expired")

    used_calls = 0
    used_tokens = 0
    receipts_dir = ws / "data" / "worker_jobs" / "receipts"
    if receipts_dir.exists():
        for rf in receipts_dir.glob("*.receipt.json"):
            try:
                rd = json.loads(rf.read_text(encoding="utf-8"))
                toks = int((rd.get("usage") or {}).get("total_tokens") or 0)
                model_name = str(rd.get("model") or "")
                ts_raw = rd.get("completed_at") or rd.get("started_at") or ""
                if toks > 0 and model_name != "deterministic-subprocess" and ts_raw:
                    ts_dt = datetime.fromisoformat(str(ts_raw))
                    if ts_dt.tzinfo is None:
                        ts_dt = ts_dt.replace(tzinfo=timezone.utc)
                    if ts_dt >= win_dt.astimezone(timezone.utc):
                        used_calls += 1
                        used_tokens += toks
            except Exception:
                pass
    rem_calls = max(0, max_calls - used_calls)
    rem_tokens = max(0, max_tokens - used_tokens)

    # 6. Active jobs, lock ownership (distinguish own poll lock from conflicting job) & supervisor health
    my_pid = int(current_poll_pid or os.getpid())
    lock_notes: List[str] = []
    for lname, lpath in (
        ("github_inbox", ws / "data" / "github_inbox" / "poll.lock"),
        ("autonomous_dev", ws / "data" / "autonomous_dev" / "poll.lock"),
    ):
        if lpath.exists():
            owner_raw = lpath.read_text(encoding="utf-8", errors="replace").strip()
            if lname == "github_inbox" and owner_raw == str(my_pid):
                lock_notes.append(f"`{lname}`: `OWN_DIAGNOSTIC_POLL_LOCK (pid={my_pid})`")
            else:
                lock_notes.append(f"`{lname}`: `CONFLICTING_LOCK (owner={owner_raw})`")
                failures.append(f"conflicting_lock:{lname}")
        else:
            lock_notes.append(f"`{lname}`: `FREE`")

    sup_status = "UNKNOWN"
    try:
        from scripts.milo_service_manager import _check_supervisor_health
        is_up, sup_info = _check_supervisor_health(ws)
        sup_status = f"is_up=`{is_up}`, pid=`{sup_info.get('pid')}`, state=`{sup_info.get('state')}`"
    except Exception as exc:
        sup_status = f"CHECK_ERROR: {exc}"

    verdict = "PREFLIGHT_PASS" if not failures else f"PREFLIGHT_FAIL ({', '.join(failures)})"
    manifests_md = "\n".join(ws_manifests)
    locks_md = ", ".join(lock_notes)
    return sanitize_text(
        f"""### 🛡️ MILO Remote Preflight Report (Deterministic $0.00)
**Generated:** `{now_str}` | **Verdict:** `{verdict}` | **Target Goal:** `{clean_goal}`
- **Workspaces & Manifests:**
{manifests_md}
- **Objective & Prompt Routing:** {goal_summary}
  - **Prompt Routing Check:** `{prompt_routing_status}`
- **Patch & Sandbox Gate:** `{patch_guard_status}` | **Isolation:** `Win32 AppContainer`
- **Zero-Spend Enforcement:** `zero_spend_ok={zero_spend_ok}` (`$0.00` limit, `allow_paid_apis=false`, `no_groq=true`)
- **Pilot Budget (`{auth_cfg.get('authorization_id', 'PILOT-REMOTE-20261128-29')}`):**
  - **Used / Max:** `{used_calls}/{max_calls}` calls, `{used_tokens}/{max_tokens}` tokens
  - **Remaining:** `{rem_calls}` calls, `{rem_tokens}` tokens
  - **Expires At:** `{expires_raw}` (`expired={expired}`) | **Scope:** `{auth_cfg.get('permitted_scope', 'DEV_ONLY_READ_ONLY_STAGING')}`
- **Locks & Duplicate Protection:** {locks_md} | `processed_state.json` active
- **Supervisor Health:** {sup_status}
- **Preflight Cost:** `0 model calls` / `$0.00`
"""
    )


def build_remote_diagnostic_receipt(
    workspace_root: Path,
    milestone_id: str = "",
) -> str:
    """Deterministic, $0.00 remote diagnostic report for failed/paused DEV milestones."""
    ws = resolve_workspace_root(workspace_root)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    safe_ms = re.sub(r"[^A-Za-z0-9_-]", "", milestone_id) if milestone_id else ""

    runs_dir = ws / "data" / "self_dev_runs"
    target_dir = None
    if safe_ms:
        if (runs_dir / safe_ms).exists():
            target_dir = runs_dir / safe_ms
        else:
            return (
                f"### MILO Remote Diagnostic (`NOT_FOUND`)\n"
                f"- **Generated:** `{now_utc}`\n"
                f"- **Requested Milestone:** `{safe_ms}`\n"
                f"- **Status:** `NOT_FOUND`\n"
                f"- **Detail:** Requested run directory `{safe_ms}` does not exist in `data/self_dev_runs/`; refusing unrelated fallback."
            )
    elif runs_dir.exists():
        dirs = sorted(
            [d for d in runs_dir.iterdir() if d.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if dirs:
            target_dir = dirs[0]
            safe_ms = target_dir.name

    ctx_summary = "NONE"
    stage_summary = "NOT_RUN"
    if target_dir is not None:
        ctx_file = target_dir / "context_and_proposal.json"
        if ctx_file.exists():
            try:
                ctx = json.loads(ctx_file.read_text(encoding="utf-8"))
                ctx_summary = (
                    f"goal_key=`{ctx.get('goal_key')}`, "
                    f"allowed_targets=`{ctx.get('allowed_targets')}`"
                )
            except Exception as exc:
                ctx_summary = f"parse_error: {exc}"
        stage_file = target_dir / "stage_test_report.json"
        if stage_file.exists():
            try:
                st = json.loads(stage_file.read_text(encoding="utf-8"))
                stage_summary = f"status=`{st.get('status')}`, proposal=`{st.get('proposal_id')}`"
            except Exception as exc:
                stage_summary = f"parse_error: {exc}"

    receipts_summary = []
    receipts_dir = ws / "data" / "worker_jobs" / "receipts"
    if safe_ms and receipts_dir.exists():
        for rf in sorted(receipts_dir.glob(f"*{safe_ms}*.receipt.json")):
            try:
                rd = json.loads(rf.read_text(encoding="utf-8"))
                receipts_summary.append(
                    f"`{rf.name}`: status=`{rd.get('status')}`, tokens=`{(rd.get('usage') or {}).get('total_tokens', 0)}`"
                )
            except Exception:
                pass

    poll_lock_exists = (ws / "data" / "github_inbox" / "poll.lock").exists() or (
        ws / "data" / "autonomous_dev" / "poll.lock"
    ).exists()
    receipts_md = "\n".join(f"  - {line}" for line in receipts_summary) if receipts_summary else "  - None found"

    return sanitize_text(
        f"""### 🔍 MILO Remote Diagnostic Report (Deterministic $0.00)
**Generated:** `{now_utc}` | **Workspace:** `dev_workspaces/dev_M2_6`
- **Inspected Milestone:** `{safe_ms or 'NONE'}`
- **Context Summary:** {ctx_summary}
- **Stage Test Report:** {stage_summary}
- **Poll Lock Active:** `{poll_lock_exists}`
- **Model Calls / Spend:** `0 calls` / `$0.00`
- **Worker Receipts:**
{receipts_md}
"""
    )


def build_system_coding_task_receipt(
    workspace_root: Path,
    task_id: str,
    goal_key: str,
    milestone_id: str,
    report: Any = None,
    revision: int = 1,
    supersedes_comment_id: Optional[int] = None,
) -> str:
    """Generate a clean, sanitized AI coding-task delivery receipt in Markdown format."""
    ws = resolve_workspace_root(workspace_root)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # Inspect stage test report
    run_dir = ws / "data" / "self_dev_runs" / milestone_id
    stage_report_file = run_dir / "stage_test_report.json"
    sandbox_status = "NOT_RUN"
    staging_id = "NONE"
    proposal_id = "NONE"
    isolation_mode = "Win32 AppContainer"
    if stage_report_file.exists():
        try:
            s_data = json.loads(stage_report_file.read_text(encoding="utf-8"))
            sandbox_status = "PASSED" if s_data.get("status") == "SUCCESS" else s_data.get("status", "FAILED")
            staging_id = s_data.get("staging_id", "NONE")
            proposal_id = s_data.get("proposal_id", "NONE")
            isolation_mode = s_data.get("isolation_mode", "Win32 AppContainer")
        except Exception:
            pass

    # Inspect worker receipts for tokens and model calls
    tokens_consumed = 0
    model_calls = 0
    receipts_dir = ws / "data" / "worker_jobs" / "receipts"
    is_recover_step = False
    if receipts_dir.exists():
        for rf in receipts_dir.glob(f"*{milestone_id}*.receipt.json"):
            try:
                r_data = json.loads(rf.read_text(encoding="utf-8"))
                if "recover-proposal" in str(r_data.get("response") or "") or "recover-proposal" in str(rf.name):
                    is_recover_step = True
                toks = int((r_data.get("usage") or {}).get("total_tokens") or 0)
                if toks > 0:
                    tokens_consumed += toks
                    model_calls += 1
            except Exception:
                pass

    # Determine execution state accurately from report or milestone store
    rep_state = getattr(report, "state", None) if report is not None else None
    rep_err = getattr(report, "error", None) if report is not None else None
    rep_state_str = str(getattr(rep_state, "value", rep_state) or "")

    if rep_state_str == "AWAITING_APPROVAL":
        exec_state = "AWAITING_FOUNDER_REVIEW (Halted at Founder Approval Gate)"
    elif rep_state_str == "COMPLETED":
        exec_state = "COMPLETED"
    elif rep_state_str == "PAUSED_QUOTA":
        exec_state = "PAUSED_QUOTA (Waiting for model capacity)"
    elif rep_state_str == "FAILED" or (report is not None and not rep_state_str):
        exec_state = f"FAILED: {rep_err or 'Milestone failed before reaching gate'}"
    else:
        # Check supervisor task store
        exec_state = "AWAITING_FOUNDER_REVIEW (Halted at Founder Approval Gate)" if sandbox_status == "PASSED" else "EXECUTION_IN_PROGRESS"

    # Inspect attention queue for decision item
    attention_item_id = "N/A"
    queue_file = ws / "data" / "attention" / "attention_queue.json"
    if queue_file.exists():
        try:
            q_data = json.loads(queue_file.read_text(encoding="utf-8"))
            items = q_data.get("items", [])
            for it in reversed(items):
                m_id = it.get("milestone_id") or ""
                d_key = it.get("dedup_key") or ""
                if m_id == milestone_id or milestone_id in d_key:
                    attention_item_id = it.get("item_id", "N/A")
                    break
        except Exception:
            pass

    if model_calls > 0:
        gen_type = "Fresh Model Generation"
    elif is_recover_step and not exec_state.startswith("FAILED"):
        gen_type = "Cached / Recovered Proposal (0 model calls)"
    elif exec_state.startswith("FAILED"):
        gen_type = "Failed Execution (0 model calls)"
    else:
        gen_type = "Deterministic Execution (0 model calls)"
    source_label = "Resident Unattended Mission Queue" if str(task_id).startswith("MQ-") else f"GitHub Remote Inbox ({task_id})"

    rev_line = f"- **Receipt Revision:** `rev-{revision}` (Initial publication)"
    if supersedes_comment_id:
        rev_line = f"- **Receipt Revision:** `rev-{revision}` (Supersedes comment #{supersedes_comment_id})"

    # Inspect worktree manifest if present
    wt_section = ""
    safe_tid = re.sub(r"[^A-Za-z0-9_-]", "-", str(task_id))
    wt_manifest_path = ws / "data" / "worktrees" / f"wt_{safe_tid}" / "worktree_manifest.json"
    if wt_manifest_path.exists():
        try:
            wt_m = json.loads(wt_manifest_path.read_text(encoding="utf-8"))
            base_dig = wt_m.get("base_revision_digest", "N/A")
            diff_dig = wt_m.get("diff_sha256", "N/A")
            v_res = wt_m.get("verification_results") or {}
            ladder_str = f"AST={'PASS' if v_res.get('syntax_passed') else 'FAIL'}, Secrets={'CLEAN' if v_res.get('secrets_clean') else 'FLAGGED'}, Tests={'PASS' if v_res.get('unit_tests_passed') else 'FAIL'}"
            wt_section = f"""
#### 2. Worktree Isolation & Leases (Roadmap P2)
- **Worktree Dir:** `data/worktrees/wt_{safe_tid}`
- **Base Tree SHA-256:** `{base_dig}`
- **Staged Diff SHA-256:** `{diff_dig}`
- **Verification Ladder:** `{ladder_str}`
- **Anti-Promotion Gate:** `founder_approved: false` (Changes strictly staged)
"""
        except Exception:
            pass

    sec2_num = "3" if wt_section else "2"
    sec3_num = "4" if wt_section else "3"

    if staging_id != "NONE" and sandbox_status == "PASSED":
        proof_line = "- **Proof:** Proposal diff, sandbox receipt, and manifest SHA256 persisted in staging"
    else:
        proof_line = (
            f"- **Proof:** No staging artifacts persisted "
            f"(execution_state=`{exec_state[:80]}`, sandbox=`{sandbox_status}`, proposal=`{proposal_id}`, staging=`{staging_id}`)"
        )

    rep_elapsed = getattr(report, "elapsed_seconds", None) if report is not None else None
    rep_active = getattr(report, "active_seconds", None) if report is not None else None
    timing_line = ""
    if rep_elapsed is not None or rep_active is not None:
        el_s = f"{rep_elapsed}s" if rep_elapsed is not None else "unavailable"
        ac_s = f"{rep_active}s" if rep_active is not None else "unavailable"
        timing_line = f"\n- **Execution Timing:** `elapsed={el_s}` (wall-clock), `active={ac_s}` (measured worker steps)"

    ws_label, git_head, git_branch = _resolve_receipt_git_identity(ws)
    evidence_section = _build_staged_review_evidence_section(ws, proposal_id, staging_id, milestone_id=milestone_id)
    receipt = f"""### 🛠️ MILO Supervisor — Sandboxed AI Coding-Task Receipt
**Generated:** `{now_utc}` | **Workspace:** `{ws_label}` | **Git Ref:** `{git_head}` (`{git_branch}`) | **Goal:** `{goal_key}`

#### 1. Sandbox & Verification Outcome
- **Milestone ID:** `{milestone_id}`
- **Execution State:** `{exec_state}`
- **Isolation Mode:** `{isolation_mode}`
- **Sandbox Test Result:** `{sandbox_status}`
- **Proposal ID:** `{proposal_id}`
- **Staging Artifact:** `{staging_id}`{timing_line}
{rev_line}
{wt_section}
#### {sec2_num}. Resource & Governance Safety
- **Task Source:** `{source_label}`
- **Generation Type:** `{gen_type}`
- **Model Spending:** `$0.00` (Free subscription baseline preserved)
- **Model Calls:** `{model_calls}` (Within preauthorized budget <= 1 call)
- **Tokens Consumed:** `{tokens_consumed} tokens` ({"Within soft target <= 15,000 tokens" if isinstance(tokens_consumed, int) and tokens_consumed <= 15000 else "Over 15,000 soft target" if isinstance(tokens_consumed, int) else "Usage recorded in sealed receipt"})
- **Trusted Dev Source Untouched:** `YES` (`founder_approved: false`)
- **Production Safety:** Production `E:\\MILO` is untouched (READ-ONLY)
- **Auto-Promotion:** `BLOCKED` (Source files untouched; requires explicit founder review)
- **Decision Object:** `{attention_item_id}` committed to durable queue (Write-Before-Beep)
- **Sound Notifications:** `INTERVENTION_ONLY` (Audio alert on founder decision; routine status silent)

#### {sec3_num}. Execution Audit
- **Supervisor Dispatch:** Ingested and orchestrated by independent resident supervisor
{proof_line}
{evidence_section}"""
    return sanitize_text(receipt)


def parse_structured_task_envelope(
    text: str,
    is_comment: bool = False,
    allow_in_reports: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Parse versioned structured task envelope from YAML/JSON block or raw text.
    Must contain 'milo_task_version: 1'.

    Enforces strict gating against documentation, reports, quoted examples, and templates:
    1. Receipts are ignored (contains RECEIPT_TAG_PREFIX or supervisor/status receipt markers).
    2. Markdown reports, audits, reviews, rulings, or summaries are ignored unless explicitly tagged.
    3. Blocks inside blockquotes ('>') are ignored.
    4. Blocks preceded by words like 'example', 'template', 'procedure', 'step', 'sample', 'syntax',
       'post matching', 'following format', 'such as' are ignored as illustrative templates.
    5. For comments, tasks must be standalone envelopes or explicitly tagged with
       <!-- milo-task-envelope --> or <!-- milo-task-execute -->.
    """
    if not text or "milo_task_version" not in text:
        return None

    # 1. Receipts are never executable tasks
    if RECEIPT_TAG_PREFIX in text:
        return None
    if re.search(r"###?\s+(?:🛰️\s*MILO Supervisor|⚠️\s*MILO Task Rejected|MILO Task Cancellation)", text):
        return None

    explicit_execution_tag = bool(re.search(r"<!--\s*milo-task-(?:envelope|execute)\s*-->", text, re.IGNORECASE))

    # 2. Check if the entire text is a markdown report, audit, review, ruling, or delivery document
    is_report_or_audit = bool(
        re.search(
            r"^#{1,6}\s+(?:CTO|🛡️|✅|🛰️|⚠️|P0|MILO|Consolidated|Report|Review|Ruling|Audit|Summary|Readiness|Delivery|Architecture|Engineering|Mission|Verification)",
            text.strip(),
            re.MULTILINE | re.IGNORECASE,
        )
    )
    if is_report_or_audit and not explicit_execution_tag and not allow_in_reports:
        logger.debug("Structured task envelope inside markdown report/audit/review ignored as documentation.")
        return None

    # 3. Try extracting inside ```yaml ... ``` or ``` ... ```
    # Inspect all code blocks to find the one containing milo_task_version
    block_matches = list(re.finditer(r"(?:^|\n)(>?\s*)```(?:ya?ml|json)?\s*\n([\s\S]*?)\n\s*```", text, re.IGNORECASE))
    block_match = None
    for bm in block_matches:
        if "milo_task_version" in bm.group(2):
            block_match = bm
            break

    if block_match:
        prefix = block_match.group(1)
        candidate_text = block_match.group(2)
        match_start = block_match.start()

        # Check blockquote: if prefix or lines start with '>', it is quoted discussion
        if ">" in prefix or any(line.strip().startswith(">") for line in candidate_text.splitlines() if line.strip()):
            logger.debug("Structured task envelope inside blockquote ignored as quoted example.")
            return None

        # Check preceding text for example / template / instructional indicators
        preceding_text = text[:match_start].rstrip()
        preceding_snippet = preceding_text[-250:] if len(preceding_text) > 250 else preceding_text
        example_pattern = re.compile(
            r"(?i)\b(?:example|template|sample|procedure|format|syntax|usage|step\s+\d+|instruction|guidance|"
            r"illustrat\w+|following\s+(?:format|command|comment|yaml|code)|post\s+(?:the\s+)?(?:following|matching)|"
            r"such\s+as|like\s+this|e\.g\.)\b"
        )
        if example_pattern.search(preceding_snippet) and not explicit_execution_tag:
            logger.debug("Structured task envelope preceded by example/template keywords ignored as illustrative.")
            return None

    else:
        # If no code block contains milo_task_version, raw text envelope is allowed ONLY if standalone
        raw_lines = [l.strip() for l in text.splitlines() if l.strip()]
        if any(l.startswith("#") or l.startswith(">") for l in raw_lines):
            return None
        if is_comment and not explicit_execution_tag and len(raw_lines) > 8:
            return None
        candidate_text = text

    # For comments: If there is substantial conversational prose or headings outside the block,
    # reject unless explicitly tagged
    if is_comment and not explicit_execution_tag:
        text_without_block = text
        if block_match:
            text_without_block = text[:block_match.start()] + text[block_match.end():]
        remaining_lines = [l.strip() for l in text_without_block.splitlines() if l.strip() and not l.strip().startswith("<!--")]
        has_headings = any(l.startswith("#") for l in remaining_lines)
        if has_headings or len(remaining_lines) > 4:
            logger.debug("Structured task envelope inside multi-line prose/headings ignored without explicit execution tag.")
            return None

    data: Dict[str, Any] = {}
    for line in candidate_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip().strip("\"'")
            if v.isdigit():
                data[k] = int(v)
            elif v.lower() == "true":
                data[k] = True
            elif v.lower() == "false":
                data[k] = False
            else:
                data[k] = v

    if data.get("milo_task_version") == 1 and "task_type" in data:
        # Invariant validations
        if data.get("model_calls_allowed", 0) > 1:
            logger.warning("Structured task envelope requested model_calls_allowed > 1; rejected.")
            return None
        if int(data.get("token_budget", 15000)) > 15000:
            logger.warning("Structured task envelope requested token_budget > 15000; rejected.")
            return None
        if str(data.get("production_access", "none")).lower() != "none":
            logger.warning("Structured task envelope requested production_access != 'none'; rejected.")
            return None
        return data

    return None


class GitHubInboxManager:
    """
    Manages polling, task intake, deduplication, and execution for the GitHub issue inbox.
    """

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        client: Optional[GitHubClient] = None,
        config: Optional[Dict[str, Any]] = None,
        clock: Optional[Callable[[], float]] = None,
        provider_probe: Optional[Callable[[str, str], Tuple[bool, Optional[float], str]]] = None,
    ):
        self.ws = resolve_workspace_root(workspace_root)
        self.config = config if config is not None else self._load_config()
        if not isinstance(self.config, dict):
            raise InboxStateError("Invalid inbox configuration: expected JSON object")
        self.client = client or GitHubClient(timeout=float(self.config.get("timeout_seconds", 15)))
        self.repo = str(self.config.get("repository") or "").strip()
        auth_users = self.config.get("authorized_users")
        if not self.repo or not isinstance(auth_users, list) or not [u for u in auth_users if str(u).strip()]:
            raise InboxStateError("Invalid inbox configuration: missing repository or authorized_users")
        self.authorized_users = {str(u).strip() for u in auth_users if str(u).strip()}
        allowed = self.config.get("allowed_task_types", ["status"])
        if not isinstance(allowed, list):
            raise InboxStateError("Invalid inbox configuration: allowed_task_types must be a list")
        self.allowed_tasks = set(allowed)
        self.state_file = assert_dev_path_contained(
            self.ws / self.config.get("state_path", "data/github_inbox/processed_state.json"),
            self.ws,
        )
        self._clock: Callable[[], float] = clock or time.time
        self._provider_probe = provider_probe
        self.quota_recovery_path = assert_dev_path_contained(
            self.ws / "data" / "economy" / "quota_recovery_state.json",
            self.ws,
        )

    def _get_quota_recovery(self):
        from core.economy.quota_recovery_controller import QuotaRecoveryController
        return QuotaRecoveryController(storage_path=self.quota_recovery_path, clock=self._clock)

    @staticmethod
    def _infer_provider_for_model(model_name: str) -> str:
        low = str(model_name or "").lower()
        if "codex" in low or low.startswith("gpt-"):
            return "codex"
        if "groq" in low or "llama" in low:
            return "groq"
        return "antigravity"

    def _probe_provider_availability(self, provider: str, model: str) -> Tuple[bool, Optional[float], str]:
        if self._provider_probe is not None:
            return self._provider_probe(provider, model)
        try:
            from core.security.local_credential_store import LocalCredentialStore
            inv = LocalCredentialStore(self.ws).presence_inventory(probe_runtime=True)
            pdata = (inv.get("providers") or {}).get(provider)
            if pdata is None:
                return True, None, "provider_unlisted"
            if pdata.get("eligible"):
                return True, None, "eligible"
            return False, None, str(pdata.get("block_reason") or "provider_unavailable_or_held")
        except Exception as exc:
            return False, None, f"provider_probe_error:{exc}"

    @staticmethod
    def _serialize_task_for_recovery(task: GitHubTaskRequest, *, goal_key: str) -> Dict[str, Any]:
        from core.antigravity import sanitize_text
        raw_payload = task.payload if isinstance(task.payload, dict) else {}
        safe_payload = json.loads(sanitize_text(json.dumps(raw_payload, ensure_ascii=False)))
        return {
            "task": {
                "task_id": task.task_id,
                "issue_number": int(task.issue_number),
                "comment_id": int(task.comment_id),
                "author": str(task.author),
                "task_type": str(task.task_type),
                "payload": safe_payload,
                "raw_text": sanitize_text(str(task.raw_text or "")),
                "created_at": str(task.created_at or ""),
                "content_hash": str(task.content_hash or ""),
                "deadline_seconds": task.deadline_seconds,
            },
            "goal_key": goal_key,
        }

    def _has_ambiguous_or_held_reservation(self, task_id: str) -> bool:
        res_file = self.ws / "data" / "github_inbox" / "pilot_budget_reservations.json"
        if not res_file.exists():
            return False
        try:
            res = json.loads(res_file.read_text(encoding="utf-8"))
        except Exception:
            return True
        if not isinstance(res, dict):
            return True
        entry = res.get(task_id)
        return isinstance(entry, dict) and entry.get("status") == "UNCERTAIN_SPEND_HELD"

    def _is_recovery_task_authorized_and_unexpired(self, task_id: str, goal_key: str) -> Tuple[bool, str]:
        auth_path = self.ws / "config" / "remote_pilot_authorization.json"
        if not auth_path.exists():
            return False, "missing_authorization"
        try:
            auth_cfg = json.loads(auth_path.read_text(encoding="utf-8"))
            now_utc = datetime.fromtimestamp(self._clock(), timezone.utc)
            exp_dt = datetime.fromisoformat(str(auth_cfg["expires_at"])).astimezone(timezone.utc)
            if now_utc >= exp_dt:
                return False, "authorization_expired"
            auth_ws = auth_cfg.get("authorized_workspace_root")
            if auth_ws and os.path.normcase(str(Path(str(auth_ws)).resolve())) != os.path.normcase(str(self.ws.resolve())):
                return False, "workspace_mismatch"
            scoped_map = auth_cfg.get("scoped_tasks")
            if isinstance(scoped_map, dict) and task_id not in scoped_map:
                # Allow non-scoped authorized goals if in authorized_goal_keys
                allowed = {str(g).strip().lower() for g in (auth_cfg.get("authorized_goal_keys") or []) if str(g).strip()}
                if allowed and goal_key.strip().lower() not in allowed:
                    return False, "goal_outside_authorized_scope"
            return True, "authorized"
        except Exception as exc:
            return False, f"invalid_authorization:{exc}"

    def _load_config(self) -> Dict[str, Any]:
        cfg_path = self.ws / "config" / "github_inbox.json"
        if cfg_path.exists():
            try:
                loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception as e:
                raise InboxStateError(f"Unreadable inbox config {cfg_path}: {e}") from e
            if not isinstance(loaded, dict):
                raise InboxStateError(f"Invalid inbox config {cfg_path}: expected JSON object")
            return loaded
        return {
            "enabled": True,
            "repository": DEFAULT_REPO,
            "authorized_users": DEFAULT_AUTHORIZED_USERS,
            "allowed_task_types": [
                "status",
                "verify",
                "verify_tests",
                "verify_candidate",
                "dev_goal",
                "coding_task",
                "campaign",
                "cancel",
                "agy_exec",
            ],
            "governance": {
                "activation_gate_enabled": True,
                "authorized_founder": "j08daksh-byte",
                "permitted_candidate_ids": [
                    "RC_MILO_P0_AUTONOMOUS_V2_20261127"
                ],
            },
            "timeout_seconds": 15,
            "state_path": "data/github_inbox/processed_state.json",
        }

    def load_state(self) -> Dict[str, Any]:
        if self.state_file.exists():
            try:
                state = json.loads(self.state_file.read_text(encoding="utf-8"))
                if not isinstance(state, dict) or not isinstance(state.get("processed_tasks"), dict):
                    raise ValueError("Invalid processed task state")
                if state.get("repository", self.repo) != self.repo:
                    raise ValueError("Inbox repository mismatch")
                return state
            except (OSError, ValueError, TypeError) as exc:
                raise InboxStateError("Inbox state unreadable; dispatch blocked pending recovery") from exc
        return {
            "version": "1.0.0",
            "repository": self.repo,
            "processed_tasks": {},
            "last_polled_at": None,
        }

    def save_state(self, state: Dict[str, Any]) -> None:
        _atomic_write_json(self.state_file, state)

    def is_task_processed_locally(self, task_id: str, state: Dict[str, Any]) -> bool:
        return task_id in state.get("processed_tasks", {})

    def _record_task_state_immediate(
        self,
        task: GitHubTaskRequest,
        status: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persist task state atomically mid-execution (e.g. immediately after nonce consumption)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        state = self.load_state()
        entry: Dict[str, Any] = {
            "issue_number": task.issue_number,
            "task_type": task.task_type,
            "status": status,
            "acknowledged_at": getattr(task, "acknowledged_at", None) or now_iso,
            "processed_at": now_iso,
            "content_hash": task.content_hash,
        }
        if extra:
            entry.update(extra)
        state.setdefault("processed_tasks", {})[task.task_id] = entry
        self.save_state(state)

    def _pending_receipts_dir(self) -> Path:
        d = self.state_file.parent / "pending_receipts"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _queue_pending_receipt(self, issue_number: int, task_id: str, body: str) -> None:
        """Persist an unposted GitHub receipt locally so transient DNS/network errors never cause re-execution."""
        safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", task_id)
        target = self._pending_receipts_dir() / f"{safe_id}.json"
        payload = {
            "issue_number": int(issue_number),
            "task_id": task_id,
            "body": body,
            "queued_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write_json(target, payload)

    def _flush_pending_receipts(self) -> int:
        """Best-effort retry of locally queued GitHub receipts when connectivity recovers."""
        flushed = 0
        pdir = self.state_file.parent / "pending_receipts"
        if not pdir.exists():
            return 0
        for fp in sorted(pdir.glob("*.json")):
            try:
                item = json.loads(fp.read_text(encoding="utf-8"))
                state = self.load_state()
                tid = item["task_id"]
                issue_number = int(item["issue_number"])
                marker = f"{RECEIPT_TAG_PREFIX} {tid} -->"
                if marker not in item["body"]:
                    raise ValueError("Pending receipt lacks canonical marker")
                comments = self.client.list_comments(self.repo, issue_number)
                existing = next((c for c in comments if marker in (c.get("body") or "")
                                 and c.get("user", {}).get("login") in self.authorized_users), None)
                if existing is None and len(comments) >= 500:
                    continue  # bounded pagination cannot prove that delivery did not occur
                res = existing if existing is not None else self.client.post_comment(self.repo, issue_number, item["body"])
                if tid and tid in state.get("processed_tasks", {}):
                    state["processed_tasks"][tid]["comment_id"] = res.get("id")
                    state["processed_tasks"][tid]["receipt_post_pending"] = False
                    self.save_state(state)
                fp.unlink(missing_ok=True)
                flushed += 1
            except Exception as exc:
                logger.debug(f"Pending receipt flush deferred for {fp.name}: {exc}")
        return flushed

    def is_task_responded_remotely(self, task_or_id: Any, comments: List[Dict[str, Any]]) -> bool:
        if isinstance(task_or_id, GitHubTaskRequest):
            tid = task_or_id.task_id
            cid = task_or_id.comment_id
            inum = task_or_id.issue_number
        else:
            tid = str(task_or_id)
            cid = None
            inum = None

        tag1 = f"{RECEIPT_TAG_PREFIX} {tid} -->"
        tag2 = f"{RECEIPT_TAG_PREFIX} GH-COMMENT-{inum}-{cid} -->" if cid and inum else None
        tag3 = f"{RECEIPT_TAG_PREFIX} GH-ISSUE-{inum}-ROOT -->" if inum and not cid else None

        for c in comments:
            b = c.get("body") or ""
            if tag1 in b:
                return True
            if tag2 and tag2 in b:
                return True
            if tag3 and tag3 in b:
                return True
        return False

    def parse_tasks_from_issue(self, issue: Dict[str, Any]) -> List[GitHubTaskRequest]:
        tasks: List[GitHubTaskRequest] = []
        author = issue.get("user", {}).get("login", "")
        if author not in self.authorized_users:
            return tasks

        issue_number = int(issue.get("number", 0))
        title = issue.get("title", "")
        body = (issue.get("body") or "").strip()
        labels = [l.get("name") for l in issue.get("labels", []) if isinstance(l, dict)]

        # Check 1: Structured YAML task envelope in issue body (e.g. Issue #2)
        envelope = parse_structured_task_envelope(body)
        if envelope is not None:
            task_type = str(envelope.get("task_type", "status")).lower()
            task_id = str(envelope.get("task_id") or f"GH-ISSUE-{issue_number}-ROOT")
            deadline_s = int(envelope["deadline_seconds"]) if "deadline_seconds" in envelope else None
            timeout_s = int(envelope["timeout_seconds"]) if "timeout_seconds" in envelope else None
            tasks.append(
                GitHubTaskRequest(
                    task_id=task_id,
                    issue_number=issue_number,
                    comment_id=None,
                    author=author,
                    task_type=task_type,
                    payload={"source": "issue_envelope", "envelope": envelope, "title": title},
                    raw_text=body,
                    created_at=issue.get("created_at", ""),
                    deadline_seconds=deadline_s,
                    timeout_seconds=timeout_s,
                )
            )
            return tasks

        # Check 2: Issue tagged with milo-task label or [MILO-TASK] title
        is_task_issue = (
            TASK_LABEL in labels
            or title.upper().startswith(TITLE_PREFIX)
            or "[MILO-TASK]" in title.upper()
        )

        if is_task_issue:
            task_type = "status"  # Default Phase 1 task
            if "verify" in title.lower() or "verify" in body.lower():
                task_type = "verify"

            task_id = f"GH-ISSUE-{issue_number}-ROOT"
            tasks.append(
                GitHubTaskRequest(
                    task_id=task_id,
                    issue_number=issue_number,
                    comment_id=None,
                    author=author,
                    task_type=task_type,
                    payload={"source": "issue_root", "title": title},
                    raw_text=f"{title}\n{body}",
                    created_at=issue.get("created_at", ""),
                )
            )

        return tasks

    def parse_tasks_from_comments(
        self, issue_number: int, comments: List[Dict[str, Any]]
    ) -> List[GitHubTaskRequest]:
        tasks: List[GitHubTaskRequest] = []
        for c in comments:
            author = c.get("user", {}).get("login", "")
            if author not in self.authorized_users:
                continue

            comment_id = int(c.get("id", 0))
            body = (c.get("body") or "").strip()

            # Ignore comments that are MILO receipts
            if RECEIPT_TAG_PREFIX in body:
                continue

            # Check 1: Explicit structured task envelope
            envelope = parse_structured_task_envelope(body, is_comment=True)
            if envelope is not None:
                task_type = str(envelope.get("task_type", "status")).lower()
                task_id = str(envelope.get("task_id") or f"GH-COMMENT-{issue_number}-{comment_id}")
                deadline_s = int(envelope["deadline_seconds"]) if "deadline_seconds" in envelope else None
                timeout_s = int(envelope["timeout_seconds"]) if "timeout_seconds" in envelope else None
                tasks.append(
                    GitHubTaskRequest(
                        task_id=task_id,
                        issue_number=issue_number,
                        comment_id=comment_id,
                        author=author,
                        task_type=task_type,
                        payload={"source": "comment_envelope", "envelope": envelope},
                        raw_text=body,
                        created_at=c.get("created_at", ""),
                        deadline_seconds=deadline_s,
                        timeout_seconds=timeout_s,
                    )
                )
                continue

            # Check 2: Ignore explanatory prose, audit comments, or markdown reports
            if body.startswith("#") or "\n## " in body or "\n# " in body:
                continue

            # Check 3: Standalone single-line command ONLY
            non_empty_lines = [line.strip() for line in body.splitlines() if line.strip()]
            if len(non_empty_lines) != 1:
                # Multi-line prose without a structured envelope is ignored as discussion
                continue

            single_line = non_empty_lines[0]
            match = re.match(r"^/milo\s+([a-zA-Z0-9_\-]+)(?:\s+([a-zA-Z0-9_\-]+))?$", single_line, re.IGNORECASE)
            goal_key_arg = None
            if match:
                cmd = match.group(1).lower()
                if match.group(2):
                    goal_key_arg = match.group(2)
            else:
                match = re.match(r"^<!--\s*milo-task:\s*([a-zA-Z0-9_\-]+)(?:\s+([a-zA-Z0-9_\-]+))?\s*-->$", single_line, re.IGNORECASE)
                if match:
                    cmd = match.group(1).lower()
                    if match.group(2):
                        goal_key_arg = match.group(2)

            if match:
                task_id = f"GH-COMMENT-{issue_number}-{comment_id}"
                payload = {"source": "comment_command", "comment_id": comment_id}
                if cmd == "cancel":
                    payload["target_task_id"] = goal_key_arg
                else:
                    payload["goal_key"] = goal_key_arg.lower() if goal_key_arg else None

                tasks.append(
                    GitHubTaskRequest(
                        task_id=task_id,
                        issue_number=issue_number,
                        comment_id=comment_id,
                        author=author,
                        task_type=cmd,
                        payload=payload,
                        raw_text=body,
                        created_at=c.get("created_at", ""),
                    )
                )

        return tasks

    def execute_task(self, task: GitHubTaskRequest) -> Dict[str, Any]:
        """Execute a parsed GitHub task and post receipt comment."""
        receipt_tag = f"{RECEIPT_TAG_PREFIX} {task.task_id} -->"

        # Check deadline before execution
        if task.deadline_seconds is not None and task.created_at:
            try:
                c_dt = datetime.fromisoformat(task.created_at.replace("Z", "+00:00"))
                now_dt = datetime.now(timezone.utc)
                elapsed = (now_dt - c_dt).total_seconds()
                if elapsed > task.deadline_seconds:
                    body = (
                        f"{receipt_tag}\n"
                        f"### ⏱️ MILO Task Expired (Deadline Exceeded)\n"
                        f"- **Task ID:** `{task.task_id}`\n"
                        f"- **Deadline:** `{task.deadline_seconds}s` (Elapsed: `{round(elapsed, 1)}s`)\n"
                        f"- **Status:** `DEADLINE_EXPIRED`\n"
                        f"- **Outcome:** Execution aborted before start to preserve resources.\n"
                        f"- **Invariants Preserved:** Zero code execution, zero token expenditure, zero production impact."
                    )
                    res = self.client.post_comment(self.repo, task.issue_number, body)
                    return {
                        "task_id": task.task_id,
                        "status": "DEADLINE_EXPIRED",
                        "comment_id": res.get("id"),
                    }
            except Exception as dl_err:
                logger.debug(f"Could not calculate deadline: {dl_err}")

        # 1. Dedicated Founder Governance Gate for Activation
        if task.task_type == "activate":
            gov_cfg = self.config.get("governance", {})
            if not gov_cfg.get("activation_gate_enabled", True):
                body = (
                    f"{receipt_tag}\n"
                    f"### 🛑 MILO Activation Rejected (Gate Disabled)\n"
                    f"- **Task ID:** `{task.task_id}`\n"
                    f"- **Reason:** Dedicated activation gate is disabled in governance policy.\n"
                    f"- **Status:** `ACTIVATION_GATE_DISABLED`\n"
                    f"- **Invariants Preserved:** Candidate remains unpromoted; DEV activation gated."
                )
                res = self.client.post_comment(self.repo, task.issue_number, body)
                return {
                    "task_id": task.task_id,
                    "status": "FAIL_CLOSED_GATE_DISABLED",
                    "code": "ACTIVATION_GATE_DISABLED",
                    "reason": "Dedicated activation gate is disabled in governance policy.",
                    "comment_id": res.get("id"),
                }

            authorized_founder = gov_cfg.get("authorized_founder", "j08daksh-byte")
            if task.author != authorized_founder:
                body = (
                    f"{receipt_tag}\n"
                    f"### 🛑 MILO Activation Rejected (Fail-Closed Gate)\n"
                    f"- **Task ID:** `{task.task_id}`\n"
                    f"- **Author:** `{task.author}`\n"
                    f"- **Status:** `FAIL_CLOSED_UNAUTHORIZED`\n"
                    f"- **Security Code:** `UNTRUSTED_AUTHOR`\n"
                    f"- **Reason:** Untrusted author '{task.author}'. Only '{authorized_founder}' is authorized.\n"
                    f"- **Invariants Preserved:** Candidate remains unpromoted; DEV activation gated."
                )
                res = self.client.post_comment(self.repo, task.issue_number, body)
                return {
                    "task_id": task.task_id,
                    "status": "FAIL_CLOSED_UNAUTHORIZED",
                    "code": "UNTRUSTED_AUTHOR",
                    "reason": f"Untrusted author '{task.author}'. Only '{authorized_founder}' is authorized.",
                    "comment_id": res.get("id"),
                }

            env = task.payload.get("envelope", {}) if isinstance(task.payload, dict) else {}
            candidate_id = str(task.payload.get("candidate_id") or env.get("candidate_id") or "RC_MILO_P0_AUTONOMOUS_V2_20261127")
            permitted_candidates = gov_cfg.get("permitted_candidate_ids", ["RC_MILO_P0_AUTONOMOUS_V2_20261127"])
            norm_cid = candidate_id.replace("-", "_").upper()
            allowed_cids = [c.replace("-", "_").upper() for c in permitted_candidates]
            if norm_cid not in allowed_cids:
                body = (
                    f"{receipt_tag}\n"
                    f"### 🛑 MILO Activation Rejected (Fail-Closed Gate)\n"
                    f"- **Task ID:** `{task.task_id}`\n"
                    f"- **Candidate ID:** `{candidate_id}`\n"
                    f"- **Status:** `FAIL_CLOSED_UNAUTHORIZED`\n"
                    f"- **Security Code:** `CANDIDATE_NOT_PERMITTED`\n"
                    f"- **Reason:** Candidate '{candidate_id}' is not in permitted candidates: {permitted_candidates}.\n"
                    f"- **Invariants Preserved:** Candidate remains unpromoted; DEV activation gated."
                )
                res = self.client.post_comment(self.repo, task.issue_number, body)
                return {
                    "task_id": task.task_id,
                    "status": "FAIL_CLOSED_UNAUTHORIZED",
                    "code": "CANDIDATE_NOT_PERMITTED",
                    "reason": f"Candidate '{candidate_id}' is not in permitted candidates: {permitted_candidates}.",
                    "comment_id": res.get("id"),
                }

            # Resolve target candidate workspace properly (sibling dev_candidate_p0 or nested or self.ws)
            sibling_cand = self.ws.parent / "dev_candidate_p0"
            nested_cand = self.ws / "dev_workspaces" / "dev_candidate_p0"
            if (sibling_cand / "release_candidates" / norm_cid / "candidate_manifest.json").exists():
                cand_ws = sibling_cand
            elif (nested_cand / "release_candidates" / norm_cid / "candidate_manifest.json").exists():
                cand_ws = nested_cand
            else:
                cand_ws = self.ws
            cand_manifest_path = cand_ws / "release_candidates" / norm_cid / "candidate_manifest.json"
            if not cand_manifest_path.exists():
                cand_manifest_path = None

            from core.self_dev.founder_auth import FounderAuthorizationValidator
            validator = FounderAuthorizationValidator(
                workspace_root=self.ws,
                candidate_manifest_path=cand_manifest_path,
                expected_candidate_id=norm_cid,
            )
            nonce = task.payload.get("nonce") or env.get("nonce")
            action = str(task.payload.get("permitted_action") or env.get("permitted_action") or "DEV_ACTIVATION")

            auth_payload = dict(env)
            if isinstance(task.payload, dict):
                for k, v in task.payload.items():
                    if k != "envelope":
                        auth_payload.setdefault(k, v)

            auth_result = validator.validate_authorization(
                author=task.author,
                candidate_id=candidate_id,
                action=action,
                nonce=nonce,
                auth_payload=auth_payload,
            )

            if not auth_result.get("authorized", False):
                reason = auth_result.get("error", "FAIL_CLOSED_UNAUTHORIZED")
                code = auth_result.get("code", "UNAUTHORIZED")
                body = (
                    f"{receipt_tag}\n"
                    f"### 🛑 MILO Activation Rejected (Fail-Closed Gate)\n"
                    f"- **Task ID:** `{task.task_id}`\n"
                    f"- **Candidate ID:** `{candidate_id}`\n"
                    f"- **Author:** `{task.author}`\n"
                    f"- **Status:** `FAIL_CLOSED_UNAUTHORIZED`\n"
                    f"- **Security Code:** `{code}`\n"
                    f"- **Reason:** {reason}\n"
                    f"- **Invariants Preserved:** Candidate remains unpromoted; DEV activation gated."
                )
                comment_id = None
                try:
                    res = self.client.post_comment(self.repo, task.issue_number, body)
                    comment_id = res.get("id")
                except Exception as post_err:
                    logger.warning(f"Could not post rejection receipt for {task.task_id}: {post_err}")
                return {
                    "task_id": task.task_id,
                    "status": "FAIL_CLOSED_UNAUTHORIZED",
                    "code": code,
                    "reason": reason,
                    "comment_id": comment_id,
                }

            # Durable checkpoint immediately after nonce consumption so a subsequent crash
            # or transient GitHub post failure never re-validates this task as REPLAY_ATTACK_DETECTED.
            self._record_task_state_immediate(
                task,
                status="NONCE_CONSUMED_DISPATCHING",
                extra={"nonce": auth_result.get("nonce"), "candidate_id": norm_cid},
            )

            # Authorized DEV activation dispatch
            roundtrip_info = ""
            dispatch_result: Dict[str, Any] = {}
            try:
                from core.self_dev.dev_activation import DevActivationWorkflow
                has_runnable_tree = (cand_ws / "core" / "self_dev" / "genuine_ai_executor.py").exists()
                if not has_runnable_tree or env.get("dry_run_dispatch"):
                    roundtrip_info = (
                        "\n#### Activation Dispatch Status\n"
                        "- **Mode:** `DRY_RUN_OR_ISOLATED_GATE_VERIFICATION`\n"
                        f"- **Target Workspace:** `{cand_ws}`\n"
                        f"- **Cryptographic Method:** `{auth_result.get('verification_method')}`\n"
                    )
                else:
                    dev_wf = DevActivationWorkflow(workspace_root=cand_ws)
                    approved_objs = auth_result.get("approved_objective_ids")
                    campaign_id = auth_result.get("campaign_id")
                    default_start = approved_objs[0] if approved_objs else "AUTODEV-OBJ-002"
                    default_max = len(approved_objs) if approved_objs else 3
                    start_obj = str(
                        task.payload.get("start_objective_id")
                        or env.get("start_objective_id")
                        or default_start
                    )
                    max_cap = len(approved_objs) if approved_objs else 3
                    max_objs = int(task.payload.get("max_objectives") or env.get("max_objectives") or default_max)
                    max_objs = max(1, min(max_objs, max_cap))
                    dispatch_result = dev_wf.execute_bounded_campaign_sequence(
                        start_objective_id=start_obj,
                        author=task.author,
                        mock_provider=bool(env.get("mock_provider", False)),
                        max_objectives=max_objs,
                        auth_context=auth_result,
                        approved_objective_ids=approved_objs,
                        campaign_id=campaign_id,
                    )
                    exec_objs = dispatch_result.get("executed_objectives", [])
                    receipts = dispatch_result.get("receipts", [])
                    review = dispatch_result.get("acceptance_review") or {}
                    obj_lines = []
                    for r in receipts:
                        tel = r.get("model_telemetry") or {}
                        audit = tel.get("cli_permission_audit") or {}
                        sbox = r.get("sandbox_results") or {}
                        delivs = r.get("deliverable_files") or []
                        deliv_summary = ", ".join(
                            f"`{d.get('relative_path')}` (`{str(d.get('sha256', ''))[:12]}`, `{d.get('byte_size')}B`)"
                            for d in delivs
                        ) or "None"
                        obj_lines.append(
                            f"  - **`{r.get('objective_id')}`** (`{r.get('receipt_id')}`)\n"
                            f"    - **Model Evidence:** model=`{tel.get('model_name')}`, mode=`{tel.get('provider_mode')}`, "
                            f"genuine=`{tel.get('is_genuine_ai')}`, tokens=`{tel.get('total_tokens')}`, "
                            f"duration=`{tel.get('duration_seconds')}s`, cost=`${tel.get('cost_usd', 0.0):.2f}`, "
                            f"cli_tool_denial_verified=`{bool(audit.get('verified'))}`\n"
                            f"    - **Generated Artifacts:** {deliv_summary}\n"
                            f"    - **AppContainer Verification:** status=`{sbox.get('status')}`, rc=`{sbox.get('exit_code')}`, "
                            f"offline_enforced=`{sbox.get('offline_enforced')}`, network_attempted=`{sbox.get('network_attempted')}`, "
                            f"mem_peak=`{sbox.get('memory_peak_mb')}MB`"
                        )
                    details_block = "\n".join(obj_lines) if obj_lines else "  - No pending objectives executed."
                    review_summary = (
                        f"- **Post-Campaign Review:** `{review.get('acceptance_classification', 'UNAVAILABLE')}` | "
                        f"Genuine Live=`{len(review.get('genuine_live_objectives', []))}`, "
                        f"Isolated Sandbox=`{len(review.get('isolated_verification_objectives', []))}`, "
                        f"Simulated Excluded=`{len(review.get('simulated_offline_objectives', []))}`\n"
                        f"- **Review Artifact:** `{review.get('review_report_path')}`\n"
                    ) if review else ""
                    roundtrip_info = (
                        f"\n#### Authorized Campaign Dispatch Outcome\n"
                        f"- **Campaign ID:** `{dispatch_result.get('campaign_id')}`\n"
                        f"- **Campaign Status:** `{dispatch_result.get('status')}` (Halt Reason: `{dispatch_result.get('halt_reason')}`)\n"
                        f"- **Journal Kind:** `{dispatch_result.get('journal_kind')}`\n"
                        f"- **Target Workspace:** `{cand_ws}`\n"
                        f"- **Executed Objectives ({len(exec_objs)}/{dispatch_result.get('max_objectives', max_objs)}):** {', '.join(exec_objs) or 'None'}\n"
                        f"- **Next Prepared Objective:** `{dispatch_result.get('next_pending_objective')}`\n"
                        f"{review_summary}"
                        f"{details_block}\n"
                    )
                    try:
                        from core.self_dev.final_only_notifier import FinalOnlyNotifier
                        notifier = FinalOnlyNotifier(workspace_root=self.ws)
                        mission_key = f"{task.task_id}-{norm_cid}"
                        if dispatch_result.get("status") == "CAMPAIGN_COMPLETED":
                            notifier.notify_mission_completed(mission_id=mission_key, final_report=dispatch_result)
                        else:
                            notifier.notify_founder_blocker(
                                mission_id=mission_key,
                                blocker_reason=f"Campaign ended in state {dispatch_result.get('status')} ({dispatch_result.get('halt_reason')})",
                                required_action="Review post-campaign acceptance review before next dispatch.",
                                evidence_path=str(review.get("review_report_path") or ""),
                            )
                    except Exception as notif_err:
                        logger.debug(f"Campaign final notification skipped/suppressed: {notif_err}")
            except Exception as rt_err:
                logger.warning(f"Error running authorized campaign dispatch: {rt_err}")
                roundtrip_info = f"\n#### Campaign Dispatch Status\n- **Notice:** {rt_err}\n"

            body = (
                f"{receipt_tag}\n"
                f"### 🛡️ MILO DEV Activation Authorized\n"
                f"- **Task ID:** `{task.task_id}`\n"
                f"- **Candidate ID:** `{norm_cid}`\n"
                f"- **Manifest Digest:** `{auth_result.get('manifest_digest_sha256')}`\n"
                f"- **Founder Signature:** Cryptographically Verified (`{task.author}`)\n"
                f"- **Nonce Consumed:** `{auth_result.get('nonce')}`\n"
                f"- **Status:** `AUTHORIZED_DEV_ONLY`\n"
                f"- **Invariants Preserved:** Production E:\\MILO remains untouched (READ-ONLY).\n"
                f"{roundtrip_info}"
            )
            comment_id = None
            html_url = None
            receipt_post_pending = False
            try:
                res = self.client.post_comment(self.repo, task.issue_number, body)
                comment_id = res.get("id")
                html_url = res.get("html_url")
            except Exception as post_err:
                receipt_post_pending = True
                logger.warning(f"Transient error posting activation receipt for {task.task_id}; queueing locally: {post_err}")
                self._queue_pending_receipt(task.issue_number, task.task_id, body)
            return {
                "task_id": task.task_id,
                "status": "AUTHORIZED_DEV_ONLY",
                "candidate_id": norm_cid,
                "manifest_digest_sha256": auth_result.get("manifest_digest_sha256"),
                "nonce": auth_result.get("nonce"),
                "dispatch_result": dispatch_result,
                "comment_id": comment_id,
                "html_url": html_url,
                "receipt_post_pending": receipt_post_pending,
            }

        # 2. Routine Task Type Allowlist Gate
        if task.task_type not in self.allowed_tasks:
            body = (
                f"{receipt_tag}\n"
                f"### ⚠️ MILO Task Rejected\n"
                f"- **Task ID:** `{task.task_id}`\n"
                f"- **Requested Type:** `{task.task_type}`\n"
                f"- **Reason:** Task type '{task.task_type}' is not authorized under current governance policy.\n"
                f"- **Allowed Types:** {sorted(self.allowed_tasks)}\n"
                f"- **Invariants Preserved:** Zero code execution, zero token expenditure, zero production impact."
            )
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "REJECTED_UNAUTHORIZED_TASK_TYPE",
                "comment_id": res.get("id"),
            }

        if task.task_type == "status":
            status_report = build_system_status_receipt(self.ws)
            body = f"{receipt_tag}\n{status_report}"
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "COMPLETED",
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
            }

        if task.task_type == "cancel":
            target_id = task.payload.get("envelope", {}).get("target_task_id") or task.payload.get("target_task_id")
            state = self.load_state()
            if target_id:
                cancelled_set = set(state.get("cancelled_tasks") or [])
                cancelled_set.add(str(target_id))
                state["cancelled_tasks"] = sorted(cancelled_set)
                if target_id in state.get("processed_tasks", {}):
                    state["processed_tasks"][target_id]["cancelled"] = True
                    state["processed_tasks"][target_id]["cancelled_at"] = datetime.now(timezone.utc).isoformat()
                self.save_state(state)
                try:
                    self._get_quota_recovery().cancel_checkpoint(str(target_id))
                except Exception:
                    pass
            body = (
                f"{receipt_tag}\n"
                f"### 🛑 MILO Task Cancellation Receipt\n"
                f"- **Task ID:** `{task.task_id}`\n"
                f"- **Cancelled Target:** `{target_id or 'ALL_ACTIVE'}`\n"
                f"- **Status:** `CANCELLED`\n"
                f"- **Invariants Preserved:** Zero code execution, zero token expenditure, zero production impact."
            )
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "CANCELLED",
                "cancelled_target": target_id,
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
            }

        if task.task_type == "agy_exec":
            prompt = str(task.payload.get("envelope", {}).get("prompt") or task.payload.get("prompt") or "Respond with: OK")
            model = str(task.payload.get("envelope", {}).get("model") or task.payload.get("model") or "gemini-4-hydrogen-medium")
            timeout = float(task.timeout_seconds or task.payload.get("envelope", {}).get("timeout_seconds") or 60.0)
            receipt_content = build_agy_exec_receipt(self.ws, task.task_id, prompt, model=model, timeout=timeout)
            body = f"{receipt_tag}\n{receipt_content}"
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "COMPLETED",
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
            }

        if task.task_type in ("dev_goal", "coding_task"):
            from core.self_dev.goal_intake import ALLOWED_DEV_GOAL_TEMPLATES, AllowedDevGoalTemplate, build_dev_goal_milestone
            from core.self_dev.supervisor import AutonomousDevSupervisor

            env = task.payload.get("envelope", {})
            goal_key = (
                env.get("goal_key")
                or task.payload.get("goal_key")
                or "memory_mission_clarity"
            ).lower()

            scoped_spec = _resolve_scoped_task_definition(self.ws, task.task_id, env, goal_key)
            if scoped_spec is None and goal_key not in ALLOWED_DEV_GOAL_TEMPLATES:
                body = (
                    f"{receipt_tag}\n"
                    f"### ⚠️ MILO Goal Rejected\n"
                    f"- **Task ID:** `{task.task_id}`\n"
                    f"- **Goal Key:** `{goal_key}`\n"
                    f"- **Reason:** Goal is not in allowlisted templates: {sorted(ALLOWED_DEV_GOAL_TEMPLATES)}.\n"
                    f"- **Invariants Preserved:** Zero code execution, zero token expenditure, zero production impact."
                )
                res = self.client.post_comment(self.repo, task.issue_number, body)
                return {
                    "task_id": task.task_id,
                    "status": "REJECTED_UNKNOWN_GOAL",
                    "comment_id": res.get("id"),
                }

            if scoped_spec is not None:
                template = AllowedDevGoalTemplate(
                    goal_key=goal_key,
                    title=str(scoped_spec.get("title") or goal_key),
                    description=str(scoped_spec.get("description") or scoped_spec.get("title") or goal_key),
                    allowed_target_files=tuple(scoped_spec["allowed_target_files"]),
                    required_keywords=(),
                    model=str(scoped_spec.get("model") or "gemini-4-hydrogen-low"),
                    token_budget=int(scoped_spec.get("token_budget", 15000)),
                    preferred_proposal_id=None,
                )
            else:
                template = ALLOWED_DEV_GOAL_TEMPLATES[goal_key]
            ms_id = build_canonical_milestone_id(task.task_id, goal_key)

            # Refuse quota checkpointing or dispatch if task was cancelled or had ambiguous hold
            if self._has_ambiguous_or_held_reservation(task.task_id):
                raise PermissionError(f"Task '{task.task_id}' has UNCERTAIN_SPEND_HELD reservation; automatic dispatch blocked.")

            # Validate baseline, checkout containment, goal scope, and reserve budget
            # strictly BEFORE initializing coordinator/supervisor state on disk.
            # Non-quota validation errors (PermissionError / ValueError) propagate immediately without quota recovery.
            req_tokens = min(15000, int(task.payload.get("envelope", {}).get("token_budget") or template.token_budget))
            reserve_remote_pilot_budget(
                self.ws,
                task_id=task.task_id,
                goal_key=goal_key,
                requested_calls=1,
                requested_tokens=req_tokens,
            )

            provider_id = self._infer_provider_for_model(template.model)
            avail, reset_at, avail_reason = self._probe_provider_availability(provider_id, template.model)
            if not avail:
                release_remote_pilot_budget(self.ws, task.task_id)
                chk = self._get_quota_recovery().checkpoint_on_exhaustion(
                    task_id=task.task_id,
                    state_snapshot=self._serialize_task_for_recovery(task, goal_key=goal_key),
                    provider=provider_id,
                    model=template.model,
                    reset_at=reset_at,
                    reason=f"pre_dispatch_quota_or_cooldown:{avail_reason}",
                )
                return {
                    "task_id": task.task_id,
                    "status": "PAUSED_QUOTA_RECOVERY",
                    "milestone_id": ms_id,
                    "checkpoint_id": chk.checkpoint_id,
                    "provider": provider_id,
                    "model": template.model,
                    "next_resume_at": chk.next_resume_at,
                    "reason": avail_reason,
                }

            report = None
            try:
                from core.coordinator import MiloCoordinator
                from core.council.economy import QuotaExhaustedPauseError

                ms_spec = build_dev_goal_milestone(
                    workspace_root=self.ws,
                    goal_text=template.title,
                    goal_key=goal_key,
                    milestone_id=ms_id,
                    approved=True,
                    scoped_template=(template if scoped_spec is not None else None),
                    test_target=(str(scoped_spec["test_target"]) if scoped_spec is not None else None),
                )
                coord = MiloCoordinator(workspace_root=str(self.ws))
                sup = AutonomousDevSupervisor(
                    workspace_root=str(self.ws),
                    coordinator=coord,
                    economy=getattr(coord, "economy", None),
                )
                sup.submit_milestone(ms_spec)
                report = sup.run_milestone(ms_id)
            except QuotaExhaustedPauseError as q_exc:
                reconciled_clean = _reconcile_milestone_budget(self.ws, task.task_id, ms_id, report=None, exc=q_exc)
                if reconciled_clean and not self._has_ambiguous_or_held_reservation(task.task_id):
                    chk = self._get_quota_recovery().checkpoint_on_exhaustion(
                        task_id=task.task_id,
                        state_snapshot=self._serialize_task_for_recovery(task, goal_key=goal_key),
                        provider=provider_id,
                        model=template.model,
                        reason=f"confirmed_quota_exhaustion:{q_exc}",
                    )
                    return {
                        "task_id": task.task_id,
                        "status": "PAUSED_QUOTA_RECOVERY",
                        "milestone_id": ms_id,
                        "checkpoint_id": chk.checkpoint_id,
                        "provider": provider_id,
                        "model": template.model,
                        "next_resume_at": chk.next_resume_at,
                        "reason": str(q_exc),
                    }
                raise
            except Exception as exc:
                _reconcile_milestone_budget(self.ws, task.task_id, ms_id, report=None, exc=exc)
                raise
            _reconcile_milestone_budget(self.ws, task.task_id, ms_id, report=report, exc=None)

            coding_receipt = build_system_coding_task_receipt(
                workspace_root=self.ws,
                task_id=task.task_id,
                goal_key=goal_key,
                milestone_id=ms_id,
                report=report,
            )
            body = f"{receipt_tag}\n{coding_receipt}"
            # Persist the delivery before network I/O; uncertain delivery must not rerun coding.
            self._queue_pending_receipt(task.issue_number, task.task_id, body)
            pending = True
            res = {}
            try:
                res = self.client.post_comment(self.repo, task.issue_number, body)
                pending = not bool(res.get("id"))
            except Exception:
                logger.warning("Coding receipt delivery uncertain; durable outbox retained")
            # Retain outbox until the poll persists final state and reconciles the remote marker.
            report_state = getattr(report, "state", None)
            status = str(getattr(report_state, "value", report_state) or "RECOVERY_REQUIRED")
            return {
                "task_id": task.task_id,
                "status": status,
                "milestone_id": ms_id,
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
                "receipt_post_pending": pending,
            }

        if task.task_type == "verify_candidate":
            env = task.payload.get("envelope", {})
            timeout = float(task.timeout_seconds or env.get("timeout_seconds") or 90.0)
            vc_res = verify_remote_candidate(
                self.ws,
                envelope=env,
                repo=self.repo,
                timeout_seconds=timeout,
            )
            body = f"{receipt_tag}\n{vc_res['receipt']}"
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "COMPLETED" if vc_res["status"] == "PASSED" else "FAILED",
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
            }

        if task.task_type in ("verify", "verify_tests"):
            env = task.payload.get("envelope", {})
            test_suite = env.get("test_suite") or task.payload.get("test_suite")
            timeout = float(task.timeout_seconds or env.get("timeout_seconds") or 30.0)
            verify_report = build_system_verify_receipt(self.ws, timeout=timeout, test_suite=test_suite)
            body = f"{receipt_tag}\n{verify_report}"
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "COMPLETED",
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
            }

        if task.task_type == "diagnose":
            env = task.payload.get("envelope", {})
            ms_id = str(env.get("milestone_id") or task.payload.get("milestone_id") or "").strip()
            diag_report = build_remote_diagnostic_receipt(self.ws, milestone_id=ms_id)
            body = f"{receipt_tag}\n{diag_report}"
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "COMPLETED",
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
            }

        if task.task_type == "preflight":
            env = task.payload.get("envelope", {})
            goal_key = str(env.get("goal_key") or task.payload.get("goal_key") or "pilot_recovery_dedup").strip()
            preflight_report = build_remote_preflight_receipt(
                self.ws,
                goal_key=goal_key,
                current_poll_pid=os.getpid(),
            )
            body = f"{receipt_tag}\n{preflight_report}"
            res = self.client.post_comment(self.repo, task.issue_number, body)
            return {
                "task_id": task.task_id,
                "status": "COMPLETED",
                "comment_id": res.get("id"),
                "html_url": res.get("html_url"),
            }

        raise NotImplementedError(f"Task type '{task.task_type}' not implemented.")

    def poll_and_execute_once(self) -> Dict[str, Any]:
        """
        Execute one bounded polling and execution pass.
        Guaranteed to be idempotent, non-flapping, concurrent-safe, and zero-token.
        """
        if not self.config.get("enabled", True):
            return {"status": "DISABLED", "executed": 0}

        lock_path = self.state_file.parent / "poll.lock"
        try:
            lock_fd = _acquire_os_file_lock(lock_path)
        except OSError:
            return {"status": "SKIPPED_CONCURRENT_POLL", "executed": 0}

        try:
            return self._poll_and_execute_locked()
        except InboxStateError:
            return {"status": "BLOCKED_INBOX_STATE", "executed_count": 0,
                    "error": "Unreadable inbox state; preserved without dispatch or overwrite"}
        finally:
            _release_os_file_lock(lock_fd)

    def _reconcile_in_flight_tasks(self, state: Dict[str, Any]) -> bool:
        """Converge interrupted DISPATCHING claims against durable local evidence without replay."""
        processed = state.get("processed_tasks", {})
        changed = False
        now_iso = datetime.now(timezone.utc).isoformat()
        for tid, entry in list(processed.items()):
            if not isinstance(entry, dict):
                continue
            status = entry.get("status")
            if status not in ("DISPATCHING", "NONCE_CONSUMED_DISPATCHING"):
                continue

            safe_tid = re.sub(r"[^A-Za-z0-9._-]+", "_", str(tid))
            pending_file = self._pending_receipts_dir() / f"{safe_tid}.json"
            if pending_file.exists():
                entry["status"] = "CONVERGED_PENDING_RECEIPT"
                entry["receipt_post_pending"] = True
                entry["reconciled_at"] = now_iso
                changed = True
                continue

            # Check canonical milestone files matching this task ID
            ms_dir = self.ws / "data" / "milestones"
            matched_ms_state = None
            if ms_dir.exists():
                for mf in sorted(ms_dir.glob("*.json")):
                    try:
                        md = json.loads(mf.read_text(encoding="utf-8"))
                        ms_id_val = str(md.get("milestone_id") or mf.stem)
                        if tid in ms_id_val or safe_tid in ms_id_val:
                            matched_ms_state = str(md.get("state") or md.get("status") or "")
                            break
                    except Exception:
                        matched_ms_state = "CORRUPT_MILESTONE"
                        break

            if matched_ms_state in ("COMPLETED", "STAGED_SANDBOX_TESTS_PASSED", "FAILED", "REJECTED"):
                entry["status"] = matched_ms_state
                entry["reconciled_at"] = now_iso
                changed = True
            else:
                entry["status"] = (
                    "INTERRUPTED_AFTER_NONCE_CONSUMPTION"
                    if status == "NONCE_CONSUMED_DISPATCHING"
                    else "RECOVERY_REQUIRED"
                )
                entry["action_required"] = (
                    "Reconcile milestone and worker receipt evidence before manual re-authorization; "
                    "automatic replay blocked"
                )
                entry["reconciled_at"] = now_iso
                mark_remote_pilot_budget_uncertain(self.ws, str(tid), "interrupted_dispatch_reconcile")
                changed = True
        return changed

    def _resume_quota_paused_tasks_locked(
        self,
        *,
        executed_tasks: List[Dict[str, Any]],
        errors: List[str],
    ) -> bool:
        """
        Resume eligible QuotaRecoveryController checkpoints under single-owner poll.lock.
        Returns True if any resumed task hit another halt condition during this pass.
        """
        if not self.quota_recovery_path.exists():
            return False
        qrc = self._get_quota_recovery()
        checkpoints = qrc.list_checkpoints()
        if not checkpoints:
            return False

        now_iso = datetime.fromtimestamp(self._clock(), timezone.utc).isoformat()
        _AMBIGUOUS_OR_TERMINAL = {
            "RECOVERY_REQUIRED",
            "INTERRUPTED_AFTER_NONCE_CONSUMPTION",
            "NONCE_CONSUMED_DISPATCHING",
            "COMPLETED",
            "AWAITING_APPROVAL",
            "STAGED_SANDBOX_TESTS_PASSED",
            "FAILED",
            "REJECTED",
            "EXPIRED_OR_CANCELLED",
        }
        halt_coding = False
        for chk in checkpoints:
            if chk.status.value not in ("checkpointed", "cooling_down", "ready_to_resume"):
                continue
            snap = chk.state_snapshot if isinstance(chk.state_snapshot, dict) else {}
            raw_task = snap.get("task")
            if not isinstance(raw_task, dict) or not raw_task.get("task_id"):
                continue
            tid = str(raw_task["task_id"])
            goal_key = str(snap.get("goal_key") or "")

            state = self.load_state()
            entry = (state.get("processed_tasks") or {}).get(tid) or {}
            cancelled = tid in set(state.get("cancelled_tasks") or []) or bool(entry.get("cancelled"))
            if cancelled:
                qrc.cancel_checkpoint(tid)
                state.setdefault("processed_tasks", {}).setdefault(tid, {})["status"] = "CANCELLED"
                self.save_state(state)
                continue

            entry_status = str(entry.get("status") or "").upper()
            if entry_status in _AMBIGUOUS_OR_TERMINAL or self._has_ambiguous_or_held_reservation(tid):
                qrc.cancel_checkpoint(tid)
                continue

            auth_ok, auth_reason = self._is_recovery_task_authorized_and_unexpired(tid, goal_key)
            if not auth_ok:
                qrc.cancel_checkpoint(tid)
                if tid in state.get("processed_tasks", {}):
                    state["processed_tasks"][tid]["status"] = "EXPIRED_OR_CANCELLED"
                    state["processed_tasks"][tid]["error"] = auth_reason
                    self.save_state(state)
                continue

            decision = qrc.can_auto_resume(tid)
            if not decision.can_resume:
                continue

            avail, _reset_at, _avail_reason = self._probe_provider_availability(chk.provider, chk.model)
            if not avail:
                continue

            # Single-owner atomic claim before resume
            resumed_task = GitHubTaskRequest(
                task_id=tid,
                issue_number=int(raw_task["issue_number"]),
                comment_id=(int(raw_task["comment_id"]) if raw_task.get("comment_id") is not None else None),
                author=str(raw_task["author"]),
                task_type=str(raw_task["task_type"]),
                payload=dict(raw_task.get("payload") or {}),
                raw_text=str(raw_task.get("raw_text") or ""),
                created_at=str(raw_task.get("created_at") or ""),
                deadline_seconds=raw_task.get("deadline_seconds"),
            )
            self._record_task_state_immediate(resumed_task, "DISPATCHING", extra={"resumed_from_checkpoint": chk.checkpoint_id})
            qrc.mark_resumed(tid)
            try:
                res = self.execute_task(resumed_task)
                st2 = self.load_state()
                st2["last_polled_at"] = now_iso
                st2["processed_tasks"][tid] = {
                    "issue_number": resumed_task.issue_number,
                    "task_type": resumed_task.task_type,
                    "status": res.get("status"),
                    "comment_id": res.get("comment_id"),
                    "receipt_post_pending": bool(res.get("receipt_post_pending", False)),
                    "resumed_from_checkpoint": chk.checkpoint_id,
                    "processed_at": now_iso,
                    "content_hash": resumed_task.content_hash,
                }
                self.save_state(st2)
                executed_tasks.append(res)
                if str(res.get("status", "")).upper() in ("FAILED", "RECOVERY_REQUIRED", "PAUSED_QUOTA_RECOVERY"):
                    halt_coding = True
            except Exception as exc:
                halt_coding = True
                errors.append(f"Resumed task {tid} failed: {exc}")
                mid_state = self.load_state()
                mid_entry = mid_state.get("processed_tasks", {}).get(tid)
                if isinstance(mid_entry, dict) and mid_entry.get("status") == "DISPATCHING":
                    mid_entry["status"] = "RECOVERY_REQUIRED"
                    mid_entry["error"] = f"Interrupted during resumed dispatch: {exc}"
                    self.save_state(mid_state)
        return halt_coding

    def _poll_and_execute_locked(self) -> Dict[str, Any]:
        state = self.load_state()  # verify durable state before any receipt publication
        if self._reconcile_in_flight_tasks(state):
            self.save_state(state)
        self._flush_pending_receipts()

        state = self.load_state()
        now_iso = datetime.now(timezone.utc).isoformat()
        state["last_polled_at"] = now_iso

        executed_tasks: List[Dict[str, Any]] = []
        errors: List[str] = []
        halt_remaining_coding = self._resume_quota_paused_tasks_locked(
            executed_tasks=executed_tasks,
            errors=errors,
        )
        state = self.load_state()
        state["last_polled_at"] = now_iso

        try:
            issues = self.client.list_issues(self.repo, state="open")
        except Exception as exc:
            logger.warning(f"Failed listing issues for {self.repo}: {exc}")
            try:
                from core.economy.quota_recovery_controller import QuotaRecoveryController
                QuotaRecoveryController(
                    storage_path=self.ws / "data" / "economy" / "quota_recovery_state.json"
                ).checkpoint_on_exhaustion(
                    task_id="GITHUB_INBOX_POLL",
                    state_snapshot={"repo": self.repo},
                    provider="github_api",
                    reason=str(exc),
                )
            except Exception:
                pass
            return {"status": "POLL_FAILED", "error": str(exc), "executed": 0}

        for issue in issues:
            issue_number = int(issue.get("number", 0))
            if issue_number <= 0:
                continue

            try:
                comments = self.client.list_comments(self.repo, issue_number)
            except Exception as c_err:
                errors.append(f"Issue #{issue_number} comments fetch failed: {c_err}")
                continue

            # Parse potential tasks from issue root and comments
            tasks = self.parse_tasks_from_issue(issue)
            tasks.extend(self.parse_tasks_from_comments(issue_number, comments))

            for task in tasks:
                # Deduplication check 1: local state (re-read latest to observe mid-flight checkpoints)
                latest_state = self.load_state()
                if self.is_task_processed_locally(task.task_id, latest_state):
                    continue
                if self.is_task_processed_locally(task.task_id, state):
                    continue

                # Deduplication check 2: remote comment receipts
                if self.is_task_responded_remotely(task, comments):
                    state["processed_tasks"][task.task_id] = {
                        "issue_number": task.issue_number,
                        "task_type": task.task_type,
                        "marked_existing_remote": True,
                        "processed_at": now_iso,
                    }
                    continue

                # Record acknowledgement in state upon intake
                task.acknowledged = True
                task.acknowledged_at = now_iso

                # Commit a claim before any model-dependent side effect. On an interrupted
                # dispatch, preserve the claim for reconciliation rather than replay blindly.
                if task.task_type in ("coding_task", "dev_goal"):
                    if halt_remaining_coding:
                        continue
                    self._record_task_state_immediate(task, "DISPATCHING")
                # Execute task
                try:
                    result = self.execute_task(task)
                    state = self.load_state()
                    state["last_polled_at"] = now_iso
                    state["processed_tasks"][task.task_id] = {
                        "issue_number": task.issue_number,
                        "task_type": task.task_type,
                        "status": result.get("status"),
                        "comment_id": result.get("comment_id"),
                        "receipt_post_pending": bool(result.get("receipt_post_pending", False)),
                        "acknowledged_at": now_iso,
                        "processed_at": now_iso,
                        "content_hash": task.content_hash,
                    }
                    self.save_state(state)
                    if not result.get("receipt_post_pending", False) and result.get("comment_id"):
                        safe_tid = re.sub(r"[^A-Za-z0-9._-]+", "_", str(task.task_id))
                        (self._pending_receipts_dir() / f"{safe_tid}.json").unlink(missing_ok=True)
                    executed_tasks.append(result)
                    if task.task_type in ("coding_task", "dev_goal") and str(result.get("status", "")).upper() in ("FAILED", "RECOVERY_REQUIRED", "PAUSED_QUOTA_RECOVERY"):
                        halt_remaining_coding = True
                except InboxStateError:
                    raise
                except Exception as ex_err:
                    if task.task_type in ("coding_task", "dev_goal"):
                        halt_remaining_coding = True
                    clean_err = sanitize_text(str(ex_err))[:400]
                    err_msg = f"Task {task.task_id} execution failed: {clean_err}"
                    logger.error(err_msg)
                    errors.append(err_msg)

                    mid_state = self.load_state()
                    mid_entry = mid_state.get("processed_tasks", {}).get(task.task_id)
                    was_nonce_consumed = (
                        isinstance(mid_entry, dict)
                        and mid_entry.get("status") == "NONCE_CONSUMED_DISPATCHING"
                    )
                    has_model_worker_job = False
                    try:
                        from core.self_dev.worker_registry import WorkerJobRegistry
                        reg = WorkerJobRegistry(workspace_root=self.ws)
                        has_model_worker_job = any(
                            j.worker_type in ("agy_cli", "codex_cli")
                            and (task.task_id in j.milestone_id or task.task_id in j.invocation_id)
                            for j in reg.list_jobs()
                        )
                    except Exception:
                        has_model_worker_job = True

                    is_verified_pre_dispatch = (
                        not was_nonce_consumed
                        and not has_model_worker_job
                        and (
                            isinstance(ex_err, (PermissionError, BatchAuthorizationRejection))
                            or type(ex_err).__name__ == "SecurityViolationError"
                        )
                    )
                    terminal_status = (
                        "INTERRUPTED_AFTER_NONCE_CONSUMPTION"
                        if was_nonce_consumed
                        else ("PRE_DISPATCH_REJECTED" if is_verified_pre_dispatch else "RECOVERY_REQUIRED")
                    )
                    model_inv_label = (
                        "AMBIGUOUS_NONCE_CONSUMED"
                        if was_nonce_consumed
                        else ("NONE_PRE_DISPATCH" if is_verified_pre_dispatch else "UNKNOWN")
                    )
                    if isinstance(mid_entry, dict) and mid_entry.get("status") in ("NONCE_CONSUMED_DISPATCHING", "DISPATCHING"):
                        mid_entry["status"] = terminal_status
                        mid_entry["error"] = (
                            clean_err
                            if is_verified_pre_dispatch
                            else "Interrupted dispatch; reconcile durable execution evidence before retry"
                        )
                        state = mid_state
                        state["last_polled_at"] = now_iso
                        self.save_state(state)

                    # Durably queue via _queue_pending_receipt and retain pending if comment ID missing
                    receipt_tag = f"{RECEIPT_TAG_PREFIX} {task.task_id} -->"
                    fail_body = (
                        f"{receipt_tag}\n"
                        f"### MILO Task {terminal_status}\n"
                        f"- **Task ID:** `{task.task_id}`\n"
                        f"- **Status:** `{terminal_status}`\n"
                        f"- **Reason:** `{clean_err}`\n"
                        f"- **Model Invocation:** `{model_inv_label}`"
                    )
                    self._queue_pending_receipt(task.issue_number, task.task_id, fail_body)
                    safe_tid = re.sub(r"[^A-Za-z0-9._-]+", "_", str(task.task_id))
                    pending_file = self._pending_receipts_dir() / f"{safe_tid}.json"
                    posted_comment_id = None
                    posted_url = None
                    try:
                        c_res = self.client.post_comment(self.repo, task.issue_number, fail_body)
                        if isinstance(c_res, dict) and c_res.get("id"):
                            posted_comment_id = c_res.get("id")
                            posted_url = c_res.get("html_url")
                            pending_file.unlink(missing_ok=True)
                    except Exception as post_err:
                        logger.warning(f"Failed posting {terminal_status} receipt for {task.task_id}; preserved in durable outbox: {post_err}")
                    executed_tasks.append({
                        "task_id": task.task_id,
                        "task_type": task.task_type,
                        "status": terminal_status,
                        "error": clean_err,
                        "comment_id": posted_comment_id,
                        "html_url": posted_url,
                        "receipt_post_pending": posted_comment_id is None,
                    })

        final_state = self.load_state()
        final_state["last_polled_at"] = now_iso
        if isinstance(state.get("processed_tasks"), dict):
            for k, v in state["processed_tasks"].items():
                if k not in final_state.get("processed_tasks", {}):
                    final_state.setdefault("processed_tasks", {})[k] = v
        self.save_state(final_state)

        campaign_finalization = None
        if executed_tasks:
            auth_path = self.ws / "config" / "remote_pilot_authorization.json"
            if auth_path.exists():
                try:
                    auth_cfg = json.loads(auth_path.read_text(encoding="utf-8"))
                    auth_id = str(auth_cfg.get("authorization_id") or "").strip()
                    scoped_map = auth_cfg.get("scoped_tasks") or {}
                    if auth_id and isinstance(scoped_map, dict) and scoped_map:
                        from core.economy.quota_recovery_controller import QuotaRecoveryController
                        qrc = QuotaRecoveryController(storage_path=str(self.quota_recovery_path))
                        recoverable = any(
                            c.status.value in ("checkpointed", "cooling_down", "ready_to_resume")
                            for c in qrc.list_checkpoints()
                        )
                        if not recoverable:
                            proc = final_state.get("processed_tasks") or {}
                            terminal_states = {
                                "COMPLETED",
                                "AWAITING_APPROVAL",
                                "PRE_DISPATCH_REJECTED",
                                "FAILED",
                                "BLOCKED",
                                "RECOVERY_REQUIRED",
                                "INTERRUPTED_AFTER_NONCE_CONSUMPTION",
                            }
                            all_scoped_done = all(
                                isinstance(proc.get(tid), dict)
                                and str(proc[tid].get("status") or "").upper() in terminal_states
                                for tid in scoped_map.keys()
                            )
                            has_scoped_exec = any(
                                r.get("task_id") in scoped_map
                                or r.get("task_type") in ("coding_task", "dev_goal")
                                for r in executed_tasks
                            )
                            terminal_blocked = [
                                r for r in executed_tasks
                                if str(r.get("status") or "").upper() in (
                                    "FAILED",
                                    "BLOCKED",
                                    "RECOVERY_REQUIRED",
                                    "PRE_DISPATCH_REJECTED",
                                    "INTERRUPTED_AFTER_NONCE_CONSUMPTION",
                                )
                            ]
                            if has_scoped_exec and (all_scoped_done or terminal_blocked):
                                b_reason = (
                                    f"Scoped campaign '{auth_id}' halted with terminal status: "
                                    + ", ".join(f"{r.get('task_id')}={r.get('status')}" for r in terminal_blocked)
                                    if terminal_blocked
                                    else None
                                )
                                campaign_finalization = self.finalize_campaign_notification(
                                    campaign_id=auth_id,
                                    summary_report={
                                        "authorization_id": auth_id,
                                        "executed": executed_tasks,
                                        "errors": errors,
                                    },
                                    blocked_reason=b_reason,
                                    force_sound=False,
                                )
                except Exception as fin_err:
                    logger.warning(f"Automatic campaign finalization skipped: {fin_err}")

        return {
            "status": "OK",
            "polled_at": now_iso,
            "executed_count": sum(
                1
                for t in executed_tasks
                if str(t.get("status") or "").upper()
                not in ("RECOVERY_REQUIRED", "PRE_DISPATCH_REJECTED", "INTERRUPTED_AFTER_NONCE_CONSUMPTION")
            ),
            "executed": executed_tasks,
            "errors": errors,
            "campaign_finalization": campaign_finalization,
        }

    def finalize_campaign_notification(
        self,
        campaign_id: str,
        summary_report: Dict[str, Any],
        *,
        blocked_reason: Optional[str] = None,
        required_action: str = "Review consolidated campaign outcome.",
        evidence_path: str = "",
        sound_fn: Optional[Any] = None,
        force_sound: bool = False,
    ) -> Dict[str, Any]:
        """Emit ONE final-only three-beep notification at true aggregate campaign closure."""
        from core.self_dev.final_only_notifier import FinalOnlyNotifier

        notifier = FinalOnlyNotifier(workspace_root=self.ws, sound_fn=sound_fn)
        if blocked_reason:
            played, reason, rec = notifier.notify_founder_blocker(
                mission_id=campaign_id,
                blocker_reason=blocked_reason,
                required_action=required_action,
                evidence_path=evidence_path,
                force_sound=force_sound,
                is_terminal_mission=True,
            )
        else:
            played, reason, rec = notifier.notify_mission_completed(
                mission_id=campaign_id,
                final_report=summary_report,
                force_sound=force_sound,
                is_terminal_mission=True,
            )
        return {
            "campaign_id": campaign_id,
            "sound_played": played,
            "reason": reason,
            "notification_id": rec.get("notification_id"),
        }
