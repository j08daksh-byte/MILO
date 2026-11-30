from __future__ import annotations

import json
import threading
import pytest

from provider_quota_telemetry import (
    AggregatedTelemetrySnapshot,
    HealthStatus,
    ProviderConfig,
    ProviderHealthSnapshot,
    ProviderQuotaTelemetry,
    QuotaWindowConfig,
)


class FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def test_config_validation() -> None:
    with pytest.raises(ValueError):
        QuotaWindowConfig(window_seconds=0)
    with pytest.raises(ValueError):
        QuotaWindowConfig(requests_limit=-1)
    with pytest.raises(ValueError):
        QuotaWindowConfig(tokens_limit=-5)
    with pytest.raises(ValueError):
        ProviderConfig(provider_id="   ")
    with pytest.raises(ValueError):
        ProviderConfig(provider_id="p1", default_cooldown_seconds=100, max_cooldown_seconds=50)
    with pytest.raises(ValueError):
        ProviderConfig(provider_id="p1", degraded_error_rate_threshold=1.5)


def test_register_unregister_and_unknown_provider() -> None:
    clock = FakeClock()
    telemetry = ProviderQuotaTelemetry(clock=clock)
    cfg = ProviderConfig(provider_id="gemini-flash")
    telemetry.register_provider(cfg)

    assert telemetry.list_providers() == ["gemini-flash"]
    snap = telemetry.get_provider_snapshot("gemini-flash")
    assert snap.status == HealthStatus.UNKNOWN
    assert snap.available is True

    assert telemetry.unregister_provider("gemini-flash") is True
    assert telemetry.unregister_provider("gemini-flash") is False
    with pytest.raises(KeyError):
        telemetry.get_provider_snapshot("gemini-flash")


def test_rolling_and_weekly_quota_expiration() -> None:
    clock = FakeClock(10000.0)
    telemetry = ProviderQuotaTelemetry(clock=clock)
    telemetry.register_provider(
        ProviderConfig(
            provider_id="sonnet",
            rolling_window=QuotaWindowConfig(
                requests_limit=3, tokens_limit=1000, window_seconds=18000.0
            ),
            weekly_window=QuotaWindowConfig(
                requests_limit=5, tokens_limit=2000, window_seconds=604800.0
            ),
        )
    )

    telemetry.record_usage("sonnet", requests=2, tokens=600)
    snap = telemetry.get_provider_snapshot("sonnet")
    assert snap.rolling_quota.requests_used == 2
    assert snap.rolling_quota.requests_remaining == 1
    assert snap.rolling_quota.tokens_used == 600
    assert snap.rolling_quota.tokens_remaining == 400
    assert snap.rolling_quota.utilization_ratio == pytest.approx(2 / 3)
    assert snap.rolling_quota.exhausted is False
    assert snap.weekly_quota is not None
    assert snap.weekly_quota.requests_used == 2

    assert telemetry.is_available("sonnet", required_requests=1, required_tokens=400) is True
    assert telemetry.is_available("sonnet", required_requests=2, required_tokens=100) is False
    assert telemetry.is_available("sonnet", required_requests=1, required_tokens=401) is False

    telemetry.record_usage("sonnet", requests=1, tokens=100)
    snap = telemetry.get_provider_snapshot("sonnet")
    assert snap.status == HealthStatus.EXHAUSTED
    assert snap.available is False
    assert snap.rolling_quota.exhausted is True
    assert snap.rolling_quota.reset_in_seconds == pytest.approx(18000.0)

    # Advance past 5h rolling window, but still inside 7d weekly window
    clock.advance(18001.0)
    snap = telemetry.get_provider_snapshot("sonnet")
    assert snap.rolling_quota.requests_used == 0
    assert snap.rolling_quota.exhausted is False
    assert snap.weekly_quota is not None
    assert snap.weekly_quota.requests_used == 3
    assert snap.weekly_quota.requests_remaining == 2
    assert snap.available is True

    # Exhaust weekly quota
    telemetry.record_usage("sonnet", requests=2, tokens=100)
    snap = telemetry.get_provider_snapshot("sonnet")
    assert snap.weekly_quota is not None
    assert snap.weekly_quota.exhausted is True
    assert snap.status == HealthStatus.EXHAUSTED
    assert snap.available is False

    # Advance past weekly window
    clock.advance(604801.0)
    snap = telemetry.get_provider_snapshot("sonnet")
    assert snap.weekly_quota is not None
    assert snap.weekly_quota.requests_used == 0
    assert snap.available is True


def test_cooldown_trigger_backoff_and_clear() -> None:
    clock = FakeClock(500.0)
    telemetry = ProviderQuotaTelemetry(clock=clock)
    telemetry.register_provider(
        ProviderConfig(
            provider_id="gpt-oss",
            default_cooldown_seconds=30.0,
            max_cooldown_seconds=100.0,
        )
    )

    # First rate-limit error -> 30s cooldown
    snap = telemetry.record_outcome(
        "gpt-oss", success=False, latency_ms=120.0, error_type="rate_limit"
    )
    assert snap.status == HealthStatus.COOLDOWN
    assert snap.available is False
    assert snap.in_cooldown is True
    assert snap.cooldown_remaining_seconds == pytest.approx(30.0)
    assert snap.cooldown_reason == "rate_limit"
    assert snap.consecutive_failures == 1

    clock.advance(31.0)
    snap = telemetry.get_provider_snapshot("gpt-oss")
    assert snap.in_cooldown is False
    assert snap.available is True

    # Second consecutive rate-limit error -> 60s exponential backoff
    snap = telemetry.record_outcome(
        "gpt-oss", success=False, latency_ms=150.0, error_type="429"
    )
    assert snap.consecutive_failures == 2
    assert snap.cooldown_remaining_seconds == pytest.approx(60.0)

    # Third consecutive rate-limit error -> 120s capped at 100s
    snap = telemetry.record_outcome(
        "gpt-oss", success=False, latency_ms=150.0, error_type="429"
    )
    assert snap.consecutive_failures == 3
    assert snap.cooldown_remaining_seconds == pytest.approx(100.0)

    telemetry.clear_cooldown("gpt-oss")
    snap = telemetry.get_provider_snapshot("gpt-oss")
    assert snap.in_cooldown is False
    assert snap.cooldown_reason is None

    # Explicit retry_after_seconds overrides default
    snap = telemetry.record_outcome(
        "gpt-oss", success=False, error_type="server_busy", retry_after_seconds=45.0
    )
    assert snap.cooldown_remaining_seconds == pytest.approx(45.0)

    # Success resets consecutive failures
    telemetry.clear_cooldown("gpt-oss")
    snap = telemetry.record_outcome("gpt-oss", success=True, latency_ms=80.0)
    assert snap.consecutive_failures == 0


def test_health_degradation_and_latency_metrics() -> None:
    clock = FakeClock()
    telemetry = ProviderQuotaTelemetry(clock=clock)
    telemetry.register_provider(
        ProviderConfig(
            provider_id="opus",
            degraded_error_rate_threshold=0.25,
            degraded_latency_ms_threshold=500.0,
            min_samples_for_health=4,
        )
    )

    telemetry.record_outcome("opus", success=True, latency_ms=100.0)
    telemetry.record_outcome("opus", success=True, latency_ms=200.0)
    telemetry.record_outcome("opus", success=True, latency_ms=300.0)
    snap = telemetry.record_outcome("opus", success=True, latency_ms=400.0)

    assert snap.status == HealthStatus.HEALTHY
    assert snap.avg_latency_ms == pytest.approx(250.0)
    assert snap.p95_latency_ms == pytest.approx(400.0)
    assert snap.success_rate == pytest.approx(1.0)

    # Trigger degraded via error rate (2 failures out of 6 = 33.3% >= 25%)
    telemetry.record_outcome("opus", success=False, latency_ms=100.0, error_type="timeout")
    snap = telemetry.record_outcome("opus", success=False, latency_ms=100.0, error_type="timeout")
    assert snap.status == HealthStatus.DEGRADED
    assert snap.available is True
    assert snap.error_rate == pytest.approx(2 / 6)

    # Latency threshold degradation on another provider
    telemetry.register_provider(
        ProviderConfig(
            provider_id="slow-p",
            degraded_latency_ms_threshold=200.0,
            min_samples_for_health=2,
        )
    )
    telemetry.record_outcome("slow-p", success=True, latency_ms=250.0)
    snap_slow = telemetry.record_outcome("slow-p", success=True, latency_ms=350.0)
    assert snap_slow.status == HealthStatus.DEGRADED


def test_aggregated_snapshot_selection_and_serialization() -> None:
    clock = FakeClock(1000.0)
    telemetry = ProviderQuotaTelemetry(clock=clock)
    telemetry.register_provider(
        ProviderConfig(
            provider_id="p-healthy-busy",
            rolling_window=QuotaWindowConfig(requests_limit=10, window_seconds=3600.0),
        )
    )
    telemetry.register_provider(
        ProviderConfig(
            provider_id="p-healthy-idle",
            rolling_window=QuotaWindowConfig(requests_limit=10, window_seconds=3600.0),
        )
    )
    telemetry.register_provider(
        ProviderConfig(
            provider_id="p-degraded",
            rolling_window=QuotaWindowConfig(requests_limit=10, window_seconds=3600.0),
            min_samples_for_health=2,
            degraded_error_rate_threshold=0.5,
        )
    )
    telemetry.register_provider(
        ProviderConfig(
            provider_id="p-cooldown",
            rolling_window=QuotaWindowConfig(requests_limit=10, window_seconds=3600.0),
        )
    )

    for _ in range(5):
        telemetry.record_outcome("p-healthy-busy", success=True, latency_ms=50.0, tokens=100)
    telemetry.record_outcome("p-healthy-idle", success=True, latency_ms=80.0, tokens=50)
    telemetry.record_outcome("p-degraded", success=False, latency_ms=100.0, error_type="500")
    telemetry.record_outcome("p-degraded", success=True, latency_ms=100.0)
    telemetry.trigger_cooldown("p-cooldown", duration_seconds=60.0, reason="manual")

    agg: AggregatedTelemetrySnapshot = telemetry.get_aggregated_snapshot()
    assert agg.total_providers == 4
    assert agg.available_providers == 3
    assert agg.healthy_providers == 2
    assert agg.degraded_providers == 1
    assert agg.cooldown_providers == 1
    assert agg.exhausted_providers == 0
    assert agg.total_requests_in_rolling_window == 8
    assert agg.total_tokens_in_rolling_window == 550
    assert agg.overall_success_rate == pytest.approx(7 / 8)

    # Best provider should be p-healthy-idle (0.1 utilization vs 0.5 for p-healthy-busy)
    assert telemetry.select_best_provider() == "p-healthy-idle"
    # Restrict candidates to degraded + cooldown -> picks degraded
    assert telemetry.select_best_provider(candidate_ids=["p-cooldown", "p-degraded"]) == "p-degraded"
    # Requesting more quota than any provider has remaining -> None
    assert telemetry.select_best_provider(required_requests=15) is None

    # JSON serialization
    payload = telemetry.to_dict()
    encoded = json.dumps(payload)
    decoded = json.loads(encoded)
    assert decoded["total_providers"] == 4
    assert decoded["providers"]["p-cooldown"]["status"] == "cooldown"


def test_thread_safety_concurrent_updates() -> None:
    telemetry = ProviderQuotaTelemetry()
    telemetry.register_provider(
        ProviderConfig(
            provider_id="concurrent",
            rolling_window=QuotaWindowConfig(requests_limit=1000, window_seconds=3600.0),
            outcome_history_size=500,
        )
    )

    def worker() -> None:
        for _ in range(50):
            telemetry.record_outcome("concurrent", success=True, latency_ms=10.0, tokens=5)
            telemetry.get_aggregated_snapshot()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    snap = telemetry.get_provider_snapshot("concurrent")
    assert snap.total_requests == 200
    assert snap.rolling_quota.requests_used == 200
    assert snap.rolling_quota.tokens_used == 1000