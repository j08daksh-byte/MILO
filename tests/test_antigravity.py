"""
Unit Tests for Antigravity Adapter, Sanitization, JSON Parsing, and Timeouts.
"""

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

WORKSPACE_ROOT = Path(r"E:\MILO").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from core.antigravity import AntigravityAdapter, AntigravityResult, sanitize_text


def test_credential_sanitization():
    raw = "My key is sk-1234567890abcdef1234567890 and token=ghp_abcdef1234567890abcdef and AIzaSyD9ABC123456789012345678901234567"
    cleaned = sanitize_text(raw)
    assert "sk-1234567890abcdef1234567890" not in cleaned
    assert "ghp_abcdef1234567890abcdef" not in cleaned
    assert "AIzaSyD9ABC123456789012345678901234567" not in cleaned
    assert "[REDACTED" in cleaned


def test_parse_json_payload_clean():
    valid = '{"status": "SUCCESS", "conversation_id": "abc-123", "response": "Hello"}'
    parsed = AntigravityAdapter._parse_json_payload(valid)
    assert parsed is not None
    assert parsed["status"] == "SUCCESS"
    assert parsed["conversation_id"] == "abc-123"


def test_parse_json_payload_with_surrounding_noise():
    noisy = """
    Random debug text from CLI wrapper
    {"status": "SUCCESS", "conversation_id": "xyz-789", "response": "Result text"}
    Trailing newline or warning
    """
    parsed = AntigravityAdapter._parse_json_payload(noisy)
    assert parsed is not None
    assert parsed["conversation_id"] == "xyz-789"


def test_parse_json_payload_malformed_returns_none():
    broken = "This is not json at all { unclosed object"
    parsed = AntigravityAdapter._parse_json_payload(broken)
    assert parsed is None


def test_execute_prompt_handles_malformed_json():
    adapter = AntigravityAdapter(cli_path="dummy_agy.exe")
    with patch("subprocess.Popen") as mock_popen:
        mock_proc = MagicMock()
        mock_proc.communicate.return_value = ("Not a valid json response", "")
        mock_proc.returncode = 0
        mock_popen.return_value = mock_proc

        result = adapter.execute_prompt("Test prompt", timeout=10.0)
        assert result.status == "FAILED"
        assert "Malformed JSON" in (result.error or "")


def test_execute_prompt_handles_cli_exit_code_failure():
    adapter = AntigravityAdapter(cli_path="dummy_agy.exe")
    with patch("subprocess.Popen") as mock_popen:
        mock_proc = MagicMock()
        mock_proc.communicate.return_value = ("", "Fatal error: failed to initialize")
        mock_proc.returncode = 1
        mock_popen.return_value = mock_proc

        result = adapter.execute_prompt("Failing prompt", timeout=10.0)
        assert result.status == "FAILED"
        assert result.exit_code == 1
        assert "non-zero code 1" in (result.error or "")


def test_execute_prompt_handles_timeout():
    adapter = AntigravityAdapter(cli_path="dummy_agy.exe")
    with patch("subprocess.Popen") as mock_popen:
        mock_proc = MagicMock()
        mock_proc.communicate.side_effect = subprocess.TimeoutExpired(cmd=["dummy"], timeout=5.0)
        mock_popen.return_value = mock_proc

        result = adapter.execute_prompt("Hanging prompt", timeout=5.0)
        assert result.status == "TIMEOUT"
        assert result.exit_code == -2
        assert "timed out after 5.0 seconds" in (result.error or "")
        mock_proc.kill.assert_called_once()

