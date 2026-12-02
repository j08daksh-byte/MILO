"""Independent frozen acceptance for the one synthetic free-provider proposal."""

from core.economy.groq_scoped_fixture import choose_available


def test_synthetic_provider_fixture_skips_cooling_candidates_in_order():
    assert choose_available(
        [("antigravity", "hydrogen-low"), ("groq", "gpt-oss-20b")],
        {("antigravity", "hydrogen-low"): 250.0},
        now=100.0,
    ) == ("groq", "gpt-oss-20b")


def test_synthetic_provider_fixture_returns_none_if_all_candidates_cool():
    assert choose_available(
        [("groq", "gpt-oss-20b")],
        {("groq", "gpt-oss-20b"): 250.0},
        now=100.0,
    ) is None
