from __future__ import annotations

import json
import sys
from pathlib import Path

DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

from core.assistant.personal_knowledge_vault import PersonalKnowledgeVault
from core.control_room.chat_service import MiloChatService


def _make_chat(ws: Path) -> MiloChatService:
    (ws / "config").mkdir(parents=True, exist_ok=True)
    (ws / "config" / "milo_policy.json").write_text(
        json.dumps({"version": "1.0.0", "personal_timezone": "Asia/Kolkata"}),
        encoding="utf-8",
    )
    return MiloChatService(
        ws,
        state_provider=lambda: {},
        summary_provider=lambda: "",
        goal_submitter=lambda *a, **k: {},
    )


def test_memory_persistence_across_restart_dedup_and_no_invention(tmp_path: Path) -> None:
    svc1 = _make_chat(tmp_path)

    # 1. Add and complete a personal task -> auto-recorded in PersistentTaskMemory
    add_res = svc1.handle_user_message("add personal task: Finalize Q4 invoice audit due 2026-12-09T10:00+05:30", allow_ai=False)
    oid = add_res["assistant_message"]["metadata"]["objective_id"]
    comp_res = svc1.handle_user_message(f"complete personal task {oid}", allow_ai=False)
    assert comp_res["assistant_message"]["metadata"]["status"] == "completed"

    # 2. Record a decision + duplicate check
    dec1 = svc1.handle_user_message("remember decision: Keep AppContainer offline for verify_candidate", allow_ai=False)
    assert dec1["assistant_message"]["mode"] == "deterministic_decision_recorded"
    assert dec1["assistant_message"]["metadata"]["duplicate"] is False
    dec2 = svc1.handle_user_message("remember decision: Keep AppContainer offline for verify_candidate", allow_ai=False)
    assert dec2["assistant_message"]["metadata"]["duplicate"] is True

    # 3. Add synthetic project context note in PersonalKnowledgeVault
    vault = PersonalKnowledgeVault(vault_dir=tmp_path / "data" / "knowledge_vault", auto_index=True)
    vault.add_note(
        title="Remote Verification Architecture",
        content="The verify_candidate lane runs inside an offline Win32 AppContainer.",
        tags=["architecture", "sandbox"],
        persist=True,
    )

    # 4. Restart simulation: brand new MiloChatService instance retrieves across FTS5 + Vault
    svc2 = _make_chat(tmp_path)
    q_dec = svc2.handle_user_message("what did we decide about AppContainer", allow_ai=False)
    assert q_dec["assistant_message"]["metadata"]["status"] == "MATCHED"
    assert q_dec["assistant_message"]["tokens_used"] == 0
    assert any("AppContainer" in o["summary"] for o in q_dec["assistant_message"]["metadata"]["observations"])
    assert len(q_dec["assistant_message"]["metadata"]["vault_matches"]) >= 1

    q_task = svc2.handle_user_message("recall task memory invoice", allow_ai=False)
    assert q_task["assistant_message"]["metadata"]["status"] == "MATCHED"
    assert any("invoice" in o["summary"].lower() for o in q_task["assistant_message"]["metadata"]["observations"])

    # 5. Negative: unknown query does not invent memories
    q_none = svc2.handle_user_message("recall task memory nonexistent_xyz_999", allow_ai=False)
    assert q_none["assistant_message"]["metadata"]["status"] == "NO_MATCH"
    assert q_none["assistant_message"]["metadata"]["observations"] == []
    assert q_none["assistant_message"]["metadata"]["vault_matches"] == []


def test_memory_blocks_secret_leakage(tmp_path: Path) -> None:
    svc = _make_chat(tmp_path)
    res = svc.handle_user_message(
        "remember decision: store token ghp_1234567890abcdef1234567890abcdef1234",
        allow_ai=False,
    )
    assert res["assistant_message"]["mode"] == "safety_refusal"
    assert res["assistant_message"]["metadata"].get("recorded", False) is False
    assert not (tmp_path / "data" / "knowledge_vault").exists()
