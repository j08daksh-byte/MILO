"""Founder-frozen acceptance for deterministic free-provider quota recovery."""

from core.economy.quota_recovery_controller import QuotaRecoveryController


def test_quota_recovery_selects_first_provider_outside_persisted_cooldown(tmp_path):
    now = [1000.0]
    state = tmp_path / "quota-recovery.json"
    recovery = QuotaRecoveryController(storage_path=state, clock=lambda: now[0])
    recovery.checkpoint_on_exhaustion(
        task_id="synthetic-hydrogen-task",
        state_snapshot={"synthetic": True},
        provider="antigravity",
        model="gemini-4-hydrogen-low",
        retry_after_seconds=60,
    )

    # The depleted primary is skipped; the explicitly supplied alternate is selected.
    assert recovery.select_available_provider([
        ("antigravity", "gemini-4-hydrogen-low"),
        ("groq", "openai/gpt-oss-20b"),
    ]) == ("groq", "openai/gpt-oss-20b")

    recovery.checkpoint_on_exhaustion(
        task_id="synthetic-groq-task",
        state_snapshot={"synthetic": True},
        provider="groq",
        model="openai/gpt-oss-20b",
        retry_after_seconds=60,
    )
    assert recovery.select_available_provider([
        ("antigravity", "gemini-4-hydrogen-low"),
        ("groq", "openai/gpt-oss-20b"),
    ]) is None

    # Provider cooldowns survive restart and become eligible after the reset interval.
    reloaded = QuotaRecoveryController(storage_path=state, clock=lambda: now[0])
    now[0] += 61
    assert reloaded.select_available_provider([
        ("antigravity", "gemini-4-hydrogen-low"),
        ("groq", "openai/gpt-oss-20b"),
    ]) == ("antigravity", "gemini-4-hydrogen-low")


def test_provider_candidate_selection_fails_closed_on_malformed_pairs(tmp_path):
    recovery = QuotaRecoveryController(storage_path=tmp_path / "state.json", clock=lambda: 1000.0)
    for invalid in ([("groq", "")], [("groq", "model", "extra")], ["groq:model"]):
        try:
            recovery.select_available_provider(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(f"malformed candidate was accepted: {invalid!r}")
