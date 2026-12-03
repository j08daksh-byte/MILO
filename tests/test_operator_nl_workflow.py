import hashlib
import json
from pathlib import Path

from core.control_room.chat_service import MiloChatService


def _make_service(ws: Path) -> MiloChatService:
    return MiloChatService(
        workspace_root=ws,
        state_provider=lambda: {
            "runner_health": {"state": "IDLE", "pid": 1},
            "runner_control": {},
            "milestones_by_state": {},
            "pending_proposals": [],
            "recent_activity": [],
            "economy_mode": "NORMAL",
        },
        summary_provider=lambda _ms=None: {},
        goal_submitter=lambda *_a, **_kw: {},
    )


def test_two_distinct_operator_briefings_and_reversible_backup(tmp_path: Path):
    (tmp_path / "core" / "alpha").mkdir(parents=True)
    (tmp_path / "core" / "alpha" / "a1.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "core" / "alpha" / "a2.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "core" / "beta").mkdir(parents=True)
    (tmp_path / "core" / "beta" / "b1.py").write_text("z = 333333\n", encoding="utf-8")

    (tmp_path / "data" / "proposals").mkdir(parents=True)
    (tmp_path / "data" / "proposals" / "PROP-ALPHA-1.json").write_text(
        json.dumps({"proposal_id": "PROP-ALPHA-1", "status": "AWAITING_APPROVAL", "title": "Alpha task", "target_files": ["core/alpha/a1.py"]}),
        encoding="utf-8",
    )

    svc = _make_service(tmp_path)

    r1 = svc.handle_user_message(
        "Inspect core/alpha, reconcile recent project tasks, and write an actionable briefing to data/briefings/alpha_briefing.md"
    )["assistant_message"]
    assert r1["mode"] == "deterministic_operator_briefing"
    assert r1["tokens_used"] == 0
    assert r1["metadata"]["task_outcome"] == "COMPLETED"
    assert r1["metadata"]["inspected_file_count"] == 2
    out1 = tmp_path / r1["metadata"]["output_path"]
    txt1 = out1.read_text(encoding="utf-8")
    assert "core/alpha/a1.py" in txt1 and "core/alpha/a2.py" in txt1
    assert "core/beta/b1.py" not in txt1
    assert "[MATCHES_FOLDER] `PROP-ALPHA-1`" in txt1
    assert hashlib.sha256(out1.read_bytes()).hexdigest() == r1["metadata"]["output_sha256"]

    r2 = svc.handle_user_message(
        "Inspect core/beta, reconcile recent project tasks, and save a summary report to data/briefings/beta_report.md"
    )["assistant_message"]
    assert r2["mode"] == "deterministic_operator_briefing"
    assert r2["metadata"]["inspected_file_count"] == 1
    out2 = tmp_path / r2["metadata"]["output_path"]
    txt2 = out2.read_text(encoding="utf-8")
    assert "core/beta/b1.py" in txt2
    assert "core/alpha/a1.py" not in txt2
    assert r1["metadata"]["output_sha256"] != r2["metadata"]["output_sha256"]

    # Re-running same output creates reversible .md.bak backup
    r1_again = svc.handle_user_message(
        "Inspect core/alpha, reconcile recent project tasks, and write an actionable briefing to data/briefings/alpha_briefing.md"
    )["assistant_message"]
    assert r1_again["metadata"]["backup_path"] == "data/briefings/alpha_briefing.md.bak"
    assert (tmp_path / "data/briefings/alpha_briefing.md.bak").is_file()


def test_operator_briefing_rejects_traversal_and_unauthorized_writes(tmp_path: Path):
    (tmp_path / "core" / "alpha").mkdir(parents=True)
    (tmp_path / "core" / "alpha" / "a1.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config" / "secret.json").write_text("{}", encoding="utf-8")

    svc = _make_service(tmp_path)

    bad_prompts = [
        "Inspect ../outside, reconcile tasks, and write a briefing to data/briefings/bad1.md",
        "Inspect config, reconcile tasks, and write a briefing to data/briefings/bad2.md",
        "Inspect core/alpha, reconcile tasks, and write a briefing to data/briefings/../../escape.md",
        "Inspect core/alpha, reconcile tasks, and write a briefing to core/alpha/evil.md",
        "Inspect core/alpha, reconcile tasks, and write a briefing to E:\\MILO\\prod.md",
    ]
    for prompt in bad_prompts:
        msg = svc.handle_user_message(prompt)["assistant_message"]
        assert msg["mode"] == "safety_refusal", f"Expected refusal for: {prompt}"

    assert not (tmp_path / "core" / "alpha" / "evil.md").exists()
    assert not (tmp_path / "escape.md").exists()
