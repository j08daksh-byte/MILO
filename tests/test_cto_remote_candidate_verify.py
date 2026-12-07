from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.self_dev.github_inbox import verify_remote_candidate
from core.self_dev.isolation import SandboxSecurityError, WinAppContainerSandbox


def _git(ws: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(ws), *args], capture_output=True, text=True, check=True)
    return res.stdout.strip()


def _setup_git_candidate(ws: Path) -> dict[str, str]:
    ws.mkdir(parents=True, exist_ok=True)
    _git(ws, "init")
    _git(ws, "config", "user.email", "test@example.com")
    _git(ws, "config", "user.name", "Test")
    (ws / "core").mkdir(parents=True, exist_ok=True)
    (ws / "tests").mkdir(parents=True, exist_ok=True)
    (ws / "core" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "core" / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    test_bytes = b"from core.mod import VALUE\n\ndef test_val():\n    assert VALUE == 2\n"
    (ws / "tests" / "test_frozen.py").write_bytes(test_bytes)
    _git(ws, "add", ".")
    _git(ws, "commit", "-m", "base")
    base_sha = _git(ws, "rev-parse", "HEAD")

    # Candidate commit on separate branch (do not leave HEAD on candidate)
    _git(ws, "checkout", "-b", "cand")
    (ws / "core" / "mod.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(ws, "add", "core/mod.py")
    _git(ws, "commit", "-m", "candidate")
    cand_sha = _git(ws, "rev-parse", "HEAD")
    tree_sha = _git(ws, "rev-parse", "HEAD^{tree}")
    _git(ws, "checkout", "-")

    blob_bytes = subprocess.run(
        ["git", "-C", str(ws), "show", f"{cand_sha}:tests/test_frozen.py"],
        capture_output=True,
        check=True,
    ).stdout
    frozen_sha256 = hashlib.sha256(blob_bytes).hexdigest()
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "remote_candidate_verify_authorization.json").write_text(
        json.dumps(
            {
                "authorization_id": "AUTH-CAND-1",
                "repository": "j08daksh-byte/MILO",
                "authorized_workspace_root": str(ws.resolve()),
                "baseline_commit_sha": base_sha,
                "candidate_commit_sha": cand_sha,
                "candidate_tree_sha": tree_sha,
                "allowed_changed_paths": ["core/mod.py"],
                "frozen_tests": [{"path": "tests/test_frozen.py", "sha256": frozen_sha256}],
                "expires_at": "2099-01-01T00:00:00+00:00",
                "max_verifications_per_candidate": 1,
            }
        ),
        encoding="utf-8",
    )
    return {"base_sha": base_sha, "cand_sha": cand_sha, "tree_sha": tree_sha}


def test_verify_remote_candidate_passes_and_dedups(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "repo"
    info = _setup_git_candidate(ws)
    head_before = _git(ws, "rev-parse", "HEAD")

    monkeypatch.setattr(WinAppContainerSandbox, "is_supported", staticmethod(lambda: True))
    seen_snapshots: list[Path] = []

    def _fake_run(self, snapshot_root: Path, py_args, **kwargs):
        seen_snapshots.append(snapshot_root)
        assert (snapshot_root / "core" / "mod.py").read_text(encoding="utf-8") == "VALUE = 2\n"
        return {"returncode": 0, "timed_out": False, "stdout": "1 passed in 0.05s\n"}

    monkeypatch.setattr(WinAppContainerSandbox, "run_python_command", _fake_run)

    env = {
        "authorization_id": "AUTH-CAND-1",
        "expected_commit_sha": info["cand_sha"],
        "expected_tree_sha": info["tree_sha"],
        "baseline_commit_sha": info["base_sha"],
        "model_calls_allowed": 0,
        "production_access": "none",
    }
    res = verify_remote_candidate(ws, envelope=env, repo="j08daksh-byte/MILO")
    assert res["status"] == "PASSED"
    assert "1 passed in 0.05s" in res["receipt"]
    assert _git(ws, "rev-parse", "HEAD") == head_before
    assert seen_snapshots and not seen_snapshots[0].exists()

    # Duplicate verification MUST be rejected
    with pytest.raises(PermissionError, match="already verified"):
        verify_remote_candidate(ws, envelope=env, repo="j08daksh-byte/MILO")


def test_verify_remote_candidate_rejects_wrong_sha_disallowed_path_and_no_appcontainer(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "repo"
    info = _setup_git_candidate(ws)

    monkeypatch.setattr(WinAppContainerSandbox, "is_supported", staticmethod(lambda: True))

    # 1. Wrong candidate SHA
    with pytest.raises(PermissionError, match="Candidate commit mismatch"):
        verify_remote_candidate(
            ws,
            envelope={
                "authorization_id": "AUTH-CAND-1",
                "expected_commit_sha": "0" * 40,
                "expected_tree_sha": info["tree_sha"],
                "model_calls_allowed": 0,
                "production_access": "none",
            },
            repo="j08daksh-byte/MILO",
        )

    # 2. Disallowed changed path
    auth_p = ws / "config" / "remote_candidate_verify_authorization.json"
    cfg = json.loads(auth_p.read_text(encoding="utf-8"))
    cfg["allowed_changed_paths"] = ["core/other.py"]
    auth_p.write_text(json.dumps(cfg), encoding="utf-8")
    with pytest.raises(PermissionError, match="outside allowlist"):
        verify_remote_candidate(
            ws,
            envelope={
                "authorization_id": "AUTH-CAND-1",
                "expected_commit_sha": info["cand_sha"],
                "expected_tree_sha": info["tree_sha"],
                "model_calls_allowed": 0,
                "production_access": "none",
            },
            repo="j08daksh-byte/MILO",
        )

    # 3. AppContainer unavailable -> fail closed, never downgrade
    cfg["allowed_changed_paths"] = ["core/mod.py"]
    auth_p.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(WinAppContainerSandbox, "is_supported", staticmethod(lambda: False))
    with pytest.raises(SandboxSecurityError, match="AppContainer"):
        verify_remote_candidate(
            ws,
            envelope={
                "authorization_id": "AUTH-CAND-1",
                "expected_commit_sha": info["cand_sha"],
                "expected_tree_sha": info["tree_sha"],
                "model_calls_allowed": 0,
                "production_access": "none",
            },
            repo="j08daksh-byte/MILO",
        )
