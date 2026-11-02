"""
Unit Tests for MILO Memory Loading & Identity Invariants.
"""

import sys
from pathlib import Path
import pytest

# Add workspace root to sys.path
WORKSPACE_ROOT = Path(r"E:\MILO").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from core.coordinator import MiloCoordinator


def test_soul_file_exists_and_defines_principles():
    soul_file = WORKSPACE_ROOT / "memory" / "SOUL.md"
    assert soul_file.exists(), "SOUL.md must exist in E:\\MILO\\memory"
    content = soul_file.read_text(encoding="utf-8")
    assert "MILO" in content
    assert "Free-First" in content
    assert "Anti-Reset Guarantee" in content
    assert "git reset --hard" in content


def test_user_file_contains_verified_identity_daksh():
    user_file = WORKSPACE_ROOT / "memory" / "USER.md"
    assert user_file.exists(), "USER.md must exist in E:\\MILO\\memory"
    content = user_file.read_text(encoding="utf-8")
    assert "Daksh" in content, "USER.md must identify user as Daksh"
    assert "E:\\MILO" in content, "USER.md must specify E:\\MILO as workspace"
    # Ensure no invented personal details like fake phone or address
    assert "phone" not in content.lower()
    assert "address" not in content.lower()


def test_coordinator_loads_memory_accurately(tmp_path):
    # Test loading memory from actual memory directory
    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
    )
    mem = coord.load_memory()
    assert "soul" in mem
    assert "user" in mem
    assert "MILO" in mem["soul"]
    assert "Daksh" in mem["user"]


def test_prompt_framing_includes_memory(tmp_path):
    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
    )
    prompt = "Analyze cash flow statements"
    framed = coord.build_task_prompt(prompt, include_memory=True)
    assert "<milo_context>" in framed
    assert "Daksh" in framed
    assert "<user_task>" in framed
    assert "Analyze cash flow statements" in framed


def test_prompt_framing_can_omit_memory_when_requested(tmp_path):
    coord = MiloCoordinator(
        workspace_root=str(WORKSPACE_ROOT),
        task_store_dir=str(tmp_path / "tasks"),
    )
    prompt = "Raw test prompt"
    framed = coord.build_task_prompt(prompt, include_memory=False)
    assert framed == "Raw test prompt"
    assert "<milo_context>" not in framed

