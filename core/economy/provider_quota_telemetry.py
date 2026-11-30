from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from enum import Enum
import math
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence


class HealthStatus(str, Enum):
    """Operational health status of a model/API provider."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    COOLDOWN = "cooldown"
    EXHAUSTED = "exhausted"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class QuotaWindowConfig:
    """Configuration for a sliding quota window."""

    requests_limit: Optional[int] = None
    tokens_limit: Optional[int] = None
    window_seconds: float = 18000.0

    def __post_init__(self) -> None:
        if self.window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if self.requests_limit is not None and self.requests_limit < 0:
            raise ValueError("requests_limit must be non-negative")
        if self.tokens_limit is not None and self.tokens_limit < 0:
            raise ValueError("tokens_limit must be non-negative")


@dataclass(frozen=True)
class ProviderConfig:
    """Configuration for a monitored provider."""

    provider_id: str
    rolling_window: QuotaWindowConfig = QuotaWindowConfig()
    weekly_window: Optional[QuotaWindowConfig] = None
    default_cooldown_seconds: float = 60.0
    max_cooldown_seconds: float = 3600.0
    degraded_error_rate_threshold: float = 0.25
    degraded_latency_ms_threshold: Optional[float] = None
    min_samples_for_health: int = 3
    outcome_history_size: int = 100

    def __post_init__(self) -> None:
        if not self.provider_id or not self.provider_id.strip():
            raise ValueError("provider_id must be a non-empty string")
        if self.default_cooldown_seconds <= 0:
            raise ValueError("default_cooldown_seconds must be positive")
        if self.max_cooldown_seconds < self.default_cooldown_seconds:
            raise ValueError("max_cooldown_seconds must be >= default_cooldown_seconds")
        if not (0.0 <= self.degraded_error_rate_threshold <= 1.0):
            raise ValueError("degraded_error_rate_threshold must be between 0.0 and 1.0")
        if self.degraded_latency_ms_threshold is not None and self.degraded_latency_ms_threshold <= 0:
            raise ValueError("degraded_latency_ms_threshold must be positive")
        if self.min_samples_for_health < 1:
            raise ValueError("min_samples_for_health must be at least 1")
        if self.outcome_history_size < 1:
            raise ValueError("outcome_history_size must be at least 1")


@dataclass(frozen=True)
class UsageEvent:
    """Single quota consumption event."""

    timestamp: float
    requests: int
    tokens: int


@dataclass(frozen=True)
class OutcomeEvent:
    """Single request outcome telemetry sample."""

    timestamp: float
    success: bool
    latency_ms: float
    error_type: Optional[str] = None


@dataclass(frozen=True)
class WindowQuotaSnapshot:
    """Point-in-time quota usage snapshot for a single sliding window."""

    window_seconds: float
    requests_used: int
    requests_limit: Optional[int]
    requests_remaining: Optional[int]
    tokens_used: int
    tokens_limit: Optional[int]
    tokens_remaining: Optional[int]
    utilization_ratio: float
    exhausted: bool
    reset_in_seconds: float


@dataclass(frozen=True)
class ProviderHealthSnapshot:
    """Point-in-time health, cooldown, and quota snapshot for a provider."""

    provider_id: str
    status: HealthStatus
    available: bool
    in_cooldown: bool
    cooldown_remaining_seconds: float
    cooldown_reason: Optional[str]
    consecutive_failures: int
    total_requests: int
    total_failures: int
    success_rate: float
    error_rate: float
    avg_latency_ms: Optional[float]
    p95_latency_ms: Optional[float]
    rolling_quota: WindowQuotaSnapshot
    weekly_quota: Optional[WindowQuotaSnapshot]
    last_error: Optional[str]
    last_updated: float


@dataclass(frozen=True)
class AggregatedTelemetrySnapshot:
    """Aggregated telemetry across all registered providers."""

    timestamp: float
    total_providers: int
    available_providers: int
    healthy_providers: int
    degraded_providers: int
    cooldown_providers: int
    exhausted_providers: int
    overall_success_rate: float
    total_requests_in_rolling_window: int
    total_tokens_in_rolling_window: int
    providers: Dict[str, ProviderHealthSnapshot]


class _ProviderState:
    """Mutable internal telemetry state for a registered provider."""

    def __init__(self, config: ProviderConfig, now: float) -> None:
        self.config = config
        self.usage_events: Deque[UsageEvent] = deque()
        self.outcomes: Deque[OutcomeEvent] = deque(maxlen=config.outcome_history_size)
        self.cooldown_until: Optional[float] = None
        self.cooldown_reason: Optional[str] = None
        self.consecutive_failures: int = 0
        self.total_requests: int = 0
        self.total_failures: int = 0
        self.last_error: Optional[str] = None
        self.last_updated: float = now


_RATE_LIMIT_ERRORS = frozenset(
    {"rate_limit", "429", "too_many_requests", "resource_exhausted"}
)

_STATUS_PRIORITY = {
    HealthStatus.HEALTHY: 0,
    HealthStatus.UNKNOWN: 1,
    HealthStatus.DEGRADED: 2,
    HealthStatus.COOLDOWN: 3,
    HealthStatus.EXHAUSTED: 4,
}


class ProviderQuotaTelemetry:
    """Thread-safe aggregator for multi-provider rolling quotas, cooldowns, and health."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self._providers: Dict[str, _ProviderState] = {}

    def register_provider(self, config: ProviderConfig) -> None:
        """Register a new provider or replace an existing provider configuration."""
        with self._lock:
            now = self._clock()
            self._providers[config.provider_id] = _ProviderState(config=config, now=now)

    def unregister_provider(self, provider_id: str) -> bool:
        """Remove a provider from telemetry tracking. Returns True if it existed."""
        with self._lock:
            return self._providers.pop(provider_id, None) is not None

    def list_providers(self) -> List[str]:
        """Return registered provider IDs in registration order."""
        with self._lock:
            return list(self._providers.keys())

    def _get_state(self, provider_id: str) -> _ProviderState:
        state = self._providers.get(provider_id)
        if state is None:
            raise KeyError(f"Unknown provider: {provider_id!r}")
        return state

    @staticmethod
    def _max_window_seconds(config: ProviderConfig) -> float:
        if config.weekly_window is None:
            return config.rolling_window.window_seconds
        return max(config.rolling_window.window_seconds, config.weekly_window.window_seconds)

    def _prune_usage(self, state: _ProviderState, now: float) -> None:
        max_window = self._max_window_seconds(state.config)
        cutoff = now - max_window
        while state.usage_events and state.usage_events[0].timestamp <= cutoff:
            state.usage_events.popleft()

    @staticmethod
    def _compute_window_snapshot(
        events: Sequence[UsageEvent],
        window_config: QuotaWindowConfig,
        now: float,
    ) -> WindowQuotaSnapshot:
        cutoff = now - window_config.window_seconds
        requests_used = 0
        tokens_used = 0
        oldest_ts: Optional[float] = None

        for ev in events:
            if ev.timestamp > cutoff:
                requests_used += ev.requests
                tokens_used += ev.tokens
                if oldest_ts is None or ev.timestamp < oldest_ts:
                    oldest_ts = ev.timestamp

        req_limit = window_config.requests_limit
        tok_limit = window_config.tokens_limit

        req_remaining = None if req_limit is None else max(0, req_limit - requests_used)
        tok_remaining = None if tok_limit is None else max(0, tok_limit - tokens_used)

        ratios: List[float] = []
        if req_limit is not None:
            ratios.append(1.0 if req_limit == 0 else min(1.0, requests_used / req_limit))
        if tok_limit is not None:
            ratios.append(1.0 if tok_limit == 0 else min(1.0, tokens_used / tok_limit))

        utilization = max(ratios) if ratios else 0.0
        exhausted = (
            (req_limit is not None and requests_used >= req_limit)
            or (tok_limit is not None and tokens_used >= tok_limit)
        )
        reset_in = 0.0 if oldest_ts is None else max(0.0, (oldest_ts + window_config.window_seconds) - now)

        return WindowQuotaSnapshot(
            window_seconds=window_config.window_seconds,
            requests_used=requests_used,
            requests_limit=req_limit,
            requests_remaining=req_remaining,
            tokens_used=tokens_used,
            tokens_limit=tok_limit,
            tokens_remaining=tok_remaining,
            utilization_ratio=utilization,
            exhausted=exhausted,
            reset_in_seconds=reset_in,
        )

    def record_usage(
        self,
        provider_id: str,
        requests: int = 1,
        tokens: int = 0,
        timestamp: Optional[float] = None,
    ) -> None:
        """Record request and token consumption for a provider."""
        if requests < 0:
            raise ValueError("requests must be non-negative")
        if tokens < 0:
            raise ValueError("tokens must be non-negative")
        with self._lock:
            state = self._get_state(provider_id)
            now = self._clock() if timestamp is None else timestamp
            if requests > 0 or tokens > 0:
                state.usage_events.append(UsageEvent(timestamp=now, requests=requests, tokens=tokens))
            self._prune_usage(state, now)
            state.last_updated = now

    def trigger_cooldown(
        self,
        provider_id: str,
        duration_seconds: Optional[float] = None,
        reason: Optional[str] = None,
        timestamp: Optional[float] = None,
    ) -> float:
        """Place a provider into cooldown for the specified duration."""
        with self._lock:
            state = self._get_state(provider_id)
            now = self._clock() if timestamp is None else timestamp
            raw_duration = (
                state.config.default_cooldown_seconds
                if duration_seconds is None
                else duration_seconds
            )
            if raw_duration <= 0:
                raise ValueError("duration_seconds must be positive")
            capped = min(raw_duration, state.config.max_cooldown_seconds)
            new_until = now + capped
            if state.cooldown_until is None or new_until > state.cooldown_until:
                state.cooldown_until = new_until
            if reason is not None:
                state.cooldown_reason = reason
            state.last_updated = now
            return max(0.0, state.cooldown_until - now)

    def clear_cooldown(self, provider_id: str) -> None:
        """Clear any active cooldown on a provider."""
        with self._lock:
            state = self._get_state(provider_id)
            state.cooldown_until = None
            state.cooldown_reason = None
            state.last_updated = self._clock()

    def record_outcome(
        self,
        provider_id: str,
        success: bool,
        latency_ms: float = 0.0,
        error_type: Optional[str] = None,
        requests: int = 1,
        tokens: int = 0,
        trigger_cooldown_on_rate_limit: bool = True,
        retry_after_seconds: Optional[float] = None,
        timestamp: Optional[float] = None,
    ) -> ProviderHealthSnapshot:
        """Record a request outcome, update quota and cooldowns, and return snapshot."""
        if latency_ms < 0:
            raise ValueError("latency_ms must be non-negative")
        if requests < 0:
            raise ValueError("requests must be non-negative")
        if tokens < 0:
            raise ValueError("tokens must be non-negative")

        with self._lock:
            state = self._get_state(provider_id)
            now = self._clock() if timestamp is None else timestamp

            if requests > 0 or tokens > 0:
                state.usage_events.append(UsageEvent(timestamp=now, requests=requests, tokens=tokens))
            self._prune_usage(state, now)

            state.outcomes.append(
                OutcomeEvent(
                    timestamp=now,
                    success=success,
                    latency_ms=latency_ms,
                    error_type=error_type,
                )
            )
            state.total_requests += 1
            state.last_updated = now

            if success:
                state.consecutive_failures = 0
            else:
                state.total_failures += 1
                state.consecutive_failures += 1
                state.last_error = error_type or "unknown_error"

                if retry_after_seconds is not None and retry_after_seconds > 0:
                    self.trigger_cooldown(
                        provider_id,
                        duration_seconds=retry_after_seconds,
                        reason=state.last_error,
                        timestamp=now,
                    )
                elif (
                    trigger_cooldown_on_rate_limit
                    and error_type is not None
                    and error_type.strip().lower() in _RATE_LIMIT_ERRORS
                ):
                    exponent = max(0, state.consecutive_failures - 1)
                    backoff = state.config.default_cooldown_seconds * (2**exponent)
                    self.trigger_cooldown(
                        provider_id,
                        duration_seconds=backoff,
                        reason=error_type,
                        timestamp=now,
                    )

            return self._build_provider_snapshot(state, now)

    def _build_provider_snapshot(
        self, state: _ProviderState, now: float
    ) -> ProviderHealthSnapshot:
        self._prune_usage(state, now)
        events = list(state.usage_events)
        rolling_quota = self._compute_window_snapshot(
            events, state.config.rolling_window, now
        )
        weekly_quota = (
            self._compute_window_snapshot(events, state.config.weekly_window, now)
            if state.config.weekly_window is not None
            else None
        )

        if state.cooldown_until is not None and state.cooldown_until <= now:
            state.cooldown_until = None
            state.cooldown_reason = None

        in_cooldown = state.cooldown_until is not None and state.cooldown_until > now
        cooldown_remaining = (
            max(0.0, state.cooldown_until - now) if in_cooldown and state.cooldown_until else 0.0
        )

        outcomes = list(state.outcomes)
        sample_count = len(outcomes)
        if sample_count > 0:
            failures_in_window = sum(1 for o in outcomes if not o.success)
            error_rate = failures_in_window / sample_count
            success_rate = 1.0 - error_rate
            latencies = sorted(o.latency_ms for o in outcomes)
            avg_latency_ms: Optional[float] = sum(latencies) / sample_count
            p95_idx = max(0, min(sample_count - 1, math.ceil(0.95 * sample_count) - 1))
            p95_latency_ms: Optional[float] = latencies[p95_idx]
        else:
            error_rate = 0.0
            success_rate = 1.0
            avg_latency_ms = None
            p95_latency_ms = None

        quota_exhausted = rolling_quota.exhausted or (
            weekly_quota.exhausted if weekly_quota is not None else False
        )

        if in_cooldown:
            status = HealthStatus.COOLDOWN
        elif quota_exhausted:
            status = HealthStatus.EXHAUSTED
        elif sample_count >= state.config.min_samples_for_health and (
            error_rate >= state.config.degraded_error_rate_threshold
            or (
                state.config.degraded_latency_ms_threshold is not None
                and avg_latency_ms is not None
                and avg_latency_ms >= state.config.degraded_latency_ms_threshold
            )
        ):
            status = HealthStatus.DEGRADED
        elif sample_count == 0:
            status = HealthStatus.UNKNOWN
        else:
            status = HealthStatus.HEALTHY

        available = not in_cooldown and not quota_exhausted

        return ProviderHealthSnapshot(
            provider_id=state.config.provider_id,
            status=status,
            available=available,
            in_cooldown=in_cooldown,
            cooldown_remaining_seconds=cooldown_remaining,
            cooldown_reason=state.cooldown_reason if in_cooldown else None,
            consecutive_failures=state.consecutive_failures,
            total_requests=state.total_requests,
            total_failures=state.total_failures,
            success_rate=success_rate,
            error_rate=error_rate,
            avg_latency_ms=avg_latency_ms,
            p95_latency_ms=p95_latency_ms,
            rolling_quota=rolling_quota,
            weekly_quota=weekly_quota,
            last_error=state.last_error,
            last_updated=state.last_updated,
        )

    def get_provider_snapshot(
        self, provider_id: str, timestamp: Optional[float] = None
    ) -> ProviderHealthSnapshot:
        """Return the current health and quota snapshot for a provider."""
        with self._lock:
            state = self._get_state(provider_id)
            now = self._clock() if timestamp is None else timestamp
            return self._build_provider_snapshot(state, now)

    def is_available(
        self,
        provider_id: str,
        required_requests: int = 1,
        required_tokens: int = 0,
        timestamp: Optional[float] = None,
    ) -> bool:
        """Return True if provider is not in cooldown and has sufficient quota."""
        if required_requests < 0 or required_tokens < 0:
            raise ValueError("required_requests and required_tokens must be non-negative")
        with self._lock:
            snap = self.get_provider_snapshot(provider_id, timestamp=timestamp)
            if not snap.available:
                return False
            if not self._window_can_fit(
                snap.rolling_quota, required_requests, required_tokens
            ):
                return False
            if snap.weekly_quota is not None and not self._window_can_fit(
                snap.weekly_quota, required_requests, required_tokens
            ):
                return False
            return True

    @staticmethod
    def _window_can_fit(
        window: WindowQuotaSnapshot, required_requests: int, required_tokens: int
    ) -> bool:
        if (
            window.requests_remaining is not None
            and required_requests > window.requests_remaining
        ):
            return False
        if (
            window.tokens_remaining is not None
            and required_tokens > window.tokens_remaining
        ):
            return False
        return True

    def get_aggregated_snapshot(
        self, timestamp: Optional[float] = None
    ) -> AggregatedTelemetrySnapshot:
        """Aggregate health, cooldown, and quota snapshots across all providers."""
        with self._lock:
            now = self._clock() if timestamp is None else timestamp
            snapshots: Dict[str, ProviderHealthSnapshot] = {}
            available_count = 0
            healthy_count = 0
            degraded_count = 0
            cooldown_count = 0
            exhausted_count = 0
            total_reqs_all = 0
            total_fails_all = 0
            rolling_reqs_sum = 0
            rolling_toks_sum = 0

            for pid, state in self._providers.items():
                snap = self._build_provider_snapshot(state, now)
                snapshots[pid] = snap
                if snap.available:
                    available_count += 1
                if snap.status == HealthStatus.HEALTHY:
                    healthy_count += 1
                elif snap.status == HealthStatus.DEGRADED:
                    degraded_count += 1
                elif snap.status == HealthStatus.COOLDOWN:
                    cooldown_count += 1
                elif snap.status == HealthStatus.EXHAUSTED:
                    exhausted_count += 1
                total_reqs_all += snap.total_requests
                total_fails_all += snap.total_failures
                rolling_reqs_sum += snap.rolling_quota.requests_used
                rolling_toks_sum += snap.rolling_quota.tokens_used

            overall_success = (
                1.0
                if total_reqs_all == 0
                else (total_reqs_all - total_fails_all) / total_reqs_all
            )

            return AggregatedTelemetrySnapshot(
                timestamp=now,
                total_providers=len(snapshots),
                available_providers=available_count,
                healthy_providers=healthy_count,
                degraded_providers=degraded_count,
                cooldown_providers=cooldown_count,
                exhausted_providers=exhausted_count,
                overall_success_rate=overall_success,
                total_requests_in_rolling_window=rolling_reqs_sum,
                total_tokens_in_rolling_window=rolling_toks_sum,
                providers=snapshots,
            )

    def select_best_provider(
        self,
        candidate_ids: Optional[Sequence[str]] = None,
        required_requests: int = 1,
        required_tokens: int = 0,
        timestamp: Optional[float] = None,
    ) -> Optional[str]:
        """Select the healthiest, least-utilized available provider."""
        if required_requests < 0 or required_tokens < 0:
            raise ValueError("required_requests and required_tokens must be non-negative")
        with self._lock:
            now = self._clock() if timestamp is None else timestamp
            candidates = (
                list(self._providers.keys()) if candidate_ids is None else list(candidate_ids)
            )
            eligible: List[tuple[tuple[int, float, float, float, int], str]] = []

            for idx, pid in enumerate(candidates):
                state = self._get_state(pid)
                snap = self._build_provider_snapshot(state, now)
                if not snap.available:
                    continue
                if not self._window_can_fit(
                    snap.rolling_quota, required_requests, required_tokens
                ):
                    continue
                if snap.weekly_quota is not None and not self._window_can_fit(
                    snap.weekly_quota, required_requests, required_tokens
                ):
                    continue
                max_util = max(
                    snap.rolling_quota.utilization_ratio,
                    snap.weekly_quota.utilization_ratio if snap.weekly_quota else 0.0,
                )
                avg_lat = snap.avg_latency_ms if snap.avg_latency_ms is not None else 0.0
                score = (
                    _STATUS_PRIORITY[snap.status],
                    max_util,
                    snap.error_rate,
                    avg_lat,
                    idx,
                )
                eligible.append((score, pid))

            if not eligible:
                return None
            eligible.sort(key=lambda item: item[0])
            return eligible[0][1]

    def to_dict(self, timestamp: Optional[float] = None) -> Dict[str, Any]:
        """Serialize the aggregated telemetry snapshot into JSON-compatible primitives."""
        snapshot = self.get_aggregated_snapshot(timestamp=timestamp)
        data = asdict(snapshot)
        for pdata in data["providers"].values():
            pdata["status"] = HealthStatus(pdata["status"]).value
        return data