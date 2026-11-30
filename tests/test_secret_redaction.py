"""
Tests for Output Redaction and Anti-Secret Governance (P0.1).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.antigravity import sanitize_text as agy_sanitize
from core.self_dev.github_inbox import sanitize_text as gh_sanitize


def test_sanitize_redacts_github_tokens():
    raw = "Pushing commit with ghp_1234567890abcdef1234567890abcdef and github_pat_11AAAAAAA0123456789_abcdefghijklmnopqrstuvwxyz"
    s1 = gh_sanitize(raw)
    assert "ghp_" not in s1
    assert "github_pat_" not in s1
    assert "[REDACTED_GH_TOKEN]" in s1

    s2 = agy_sanitize(raw)
    assert "ghp_" not in s2
    assert "github_pat_" not in s2


def test_sanitize_redacts_control_room_bootstrap_urls():
    test_token = "K8s9D_fake_test_token_1234567890abcdef"
    raw_url = f"http://127.0.0.1:8766/?bootstrap={test_token}#home"
    s = gh_sanitize(raw_url)
    assert test_token not in s
    assert "bootstrap=[REDACTED]" in s


def test_sanitize_redacts_auth_headers_and_cookies():
    test_token = "K8s9D_fake_test_token_1234567890abcdef"
    raw = f"Header X-MILO-Token: {test_token} and Cookie milo_cr_session={test_token}"
    s = gh_sanitize(raw)
    assert test_token not in s
    assert "X-MILO-Token: [REDACTED]" in s
    assert "milo_cr_session=[REDACTED]" in s


def test_sanitize_redacts_json_token_fields():
    raw = json.dumps({"token": "super_secret_session_token_12345", "host": "127.0.0.1"})
    s = gh_sanitize(raw)
    assert "super_secret_session_token_12345" not in s
    assert '"token": "[REDACTED]"' in s


def test_control_room_token_invalidation_lifecycle(tmp_path: Path):
    """Verify that an invalidated session token returns 403 Forbidden on unlock."""
    from fastapi.testclient import TestClient
    from core.control_room.server import create_app

    token_v1 = "initial_valid_session_token_111111111111"
    token_v2 = "rotated_valid_session_token_222222222222"

    # Server running with rotated token_v2
    app = create_app(workspace_root=tmp_path, session_token=token_v2)
    client = TestClient(app, base_url="http://127.0.0.1:8766")

    # Old token_v1 must be rejected with 403 Forbidden
    res_old = client.post("/api/auth/unlock", json={"token": token_v1})
    assert res_old.status_code == 403
    assert res_old.json().get("detail") == "Invalid session token"

    # New token_v2 must be accepted with 200 OK
    res_new = client.post("/api/auth/unlock", json={"token": token_v2})
    assert res_new.status_code == 200
    assert res_new.json().get("authenticated") is True
