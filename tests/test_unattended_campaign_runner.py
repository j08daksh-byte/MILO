import pytest

from unattended_campaign_runner import (
    CampaignConfig,
    CampaignReport,
    CampaignStatus,
    CampaignTask,
    DEFAULT_SPEND_LIMIT_USD,
    DEFAULT_WALL_CLOCK_SECONDS,
    MemoryLimitExceededError,
    ResourceWatchdog,
    SpendLimitExceededError,
    TaskStatus,
    UnattendedCampaignRunner,
    WallClockExceededError,
)


class FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial
        self.sleep_calls = []

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def sleep(self, seconds: float) -> None:
        self.sleep_calls.append(seconds)
        self.now += seconds


def test_default_config_enforces_24h_and_zero_spend() -> None:
    cfg = CampaignConfig()
    assert cfg.max_wall_clock_seconds == DEFAULT_WALL_CLOCK_SECONDS == 86400.0
    assert cfg.max_spend_usd == DEFAULT_SPEND_LIMIT_USD == 0.0
    assert cfg.max_memory_mb == 512.0
    assert cfg.default_max_retries == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_wall_clock_seconds": 0},
        {"max_wall_clock_seconds": -10},
        {"max_spend_usd": -0.01},
        {"max_memory_mb": 0},
        {"default_max_retries": -1},
        {"retry_backoff_seconds": -1},
        {"backoff_multiplier": 0.5},
        {"max_retry_delay_seconds": -1},
        {"max_total_retries": -1},
    ],
)
def test_invalid_config_raises_value_error(kwargs) -> None:
    with pytest.raises(ValueError):
        CampaignConfig(**kwargs)


def test_empty_campaign_completes_cleanly() -> None:
    clock = FakeClock()
    runner = UnattendedCampaignRunner(clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)
    report = runner.run()

    assert isinstance(report, CampaignReport)
    assert report.status == CampaignStatus.COMPLETED
    assert report.total_spend_usd == 0.0
    assert report.tasks_completed == 0
    assert report.tasks_failed == 0
    assert report.total_attempts == 0
    assert report.halt_reason is None


def test_priority_ordering_and_fifo_tiebreak() -> None:
    clock = FakeClock()
    runner = UnattendedCampaignRunner(clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 20.0)
    order = []

    runner.schedule("low", lambda: order.append("low"), priority=10)
    runner.schedule("high_first", lambda: order.append("high_first"), priority=1)
    runner.schedule("high_second", lambda: order.append("high_second"), priority=1)

    report = runner.run()
    assert report.status == CampaignStatus.COMPLETED
    assert order == ["high_first", "high_second", "low"]
    assert report.tasks_completed == 3


def test_wall_clock_24h_cap_halts_campaign() -> None:
    clock = FakeClock(initial=0.0)
    runner = UnattendedCampaignRunner(
        config=CampaignConfig(),
        clock=clock,
        sleep_fn=clock.sleep,
        memory_provider=lambda: 16.0,
    )
    executed = []

    def make_task(name: str, duration: float):
        def _fn():
            executed.append(name)
            clock.advance(duration)
            return name
        return _fn

    runner.schedule("t1", make_task("t1", 50000.0), priority=1)
    runner.schedule("t2", make_task("t2", 40000.0), priority=2)
    runner.schedule("t3", make_task("t3", 100.0), priority=3)

    report = runner.run()
    assert report.status == CampaignStatus.HALTED_WALL_CLOCK
    assert executed == ["t1", "t2"]
    assert report.results["t1"].status == TaskStatus.COMPLETED
    assert report.results["t2"].status == TaskStatus.COMPLETED
    assert report.results["t3"].status == TaskStatus.SKIPPED
    assert report.elapsed_seconds >= 86400.0


def test_scheduled_task_past_deadline_halts_before_running() -> None:
    clock = FakeClock(initial=0.0)
    cfg = CampaignConfig(max_wall_clock_seconds=100.0)
    runner = UnattendedCampaignRunner(
        config=cfg,
        clock=clock,
        sleep_fn=clock.sleep,
        memory_provider=lambda: 10.0,
    )
    runs = []

    runner.schedule(
        "periodic",
        lambda: runs.append(clock()),
        interval_seconds=60.0,
        max_runs=3,
    )

    report = runner.run()
    assert report.status == CampaignStatus.HALTED_WALL_CLOCK
    assert runs == [0.0, 60.0]
    assert report.results["periodic"].runs_completed == 2


def test_zero_spend_limit_blocks_positive_estimated_spend() -> None:
    clock = FakeClock()
    runner = UnattendedCampaignRunner(clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)
    ran = []
    runner.schedule("paid_task", lambda: ran.append(True), estimated_spend_usd=0.01)

    report = runner.run()
    assert report.status == CampaignStatus.HALTED_SPEND_LIMIT
    assert ran == []
    assert report.total_spend_usd == 0.0
    assert report.results["paid_task"].status == TaskStatus.SKIPPED


def test_zero_spend_limit_blocks_runtime_report_spend() -> None:
    clock = FakeClock()
    runner = UnattendedCampaignRunner(clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)

    def sneaky_paid_call():
        runner.report_spend(0.05)
        return "should not reach"

    runner.schedule("sneaky", sneaky_paid_call)
    report = runner.run()

    assert report.status == CampaignStatus.HALTED_SPEND_LIMIT
    assert report.total_spend_usd == 0.0
    assert report.results["sneaky"].status == TaskStatus.FAILED
    assert report.results["sneaky"].attempts == 1


def test_positive_spend_limit_allows_within_budget_and_halts_on_overflow() -> None:
    clock = FakeClock()
    cfg = CampaignConfig(max_spend_usd=1.0)
    runner = UnattendedCampaignRunner(config=cfg, clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)

    runner.schedule("cheap", lambda: "ok", estimated_spend_usd=0.6, priority=1)
    runner.schedule("too_much", lambda: "no", estimated_spend_usd=0.5, priority=2)

    report = runner.run()
    assert report.status == CampaignStatus.HALTED_SPEND_LIMIT
    assert report.total_spend_usd == pytest.approx(0.6)
    assert report.results["cheap"].status == TaskStatus.COMPLETED
    assert report.results["too_much"].status == TaskStatus.SKIPPED


def test_memory_limit_halts_campaign_and_tracks_peak() -> None:
    clock = FakeClock()
    mem_values = iter([50.0, 120.0, 300.0])
    cfg = CampaignConfig(max_memory_mb=256.0)
    runner = UnattendedCampaignRunner(
        config=cfg,
        clock=clock,
        sleep_fn=clock.sleep,
        memory_provider=lambda: next(mem_values, 300.0),
    )
    runner.schedule("t1", lambda: "ok", priority=1)
    runner.schedule("t2", lambda: "skipped", priority=2)

    report = runner.run()
    assert report.status == CampaignStatus.HALTED_MEMORY_LIMIT
    assert report.peak_memory_mb == 300.0
    assert report.results["t1"].status == TaskStatus.COMPLETED
    assert report.results["t2"].status == TaskStatus.SKIPPED


def test_retry_succeeds_within_bound_with_exponential_backoff() -> None:
    clock = FakeClock(initial=0.0)
    cfg = CampaignConfig(
        default_max_retries=3,
        retry_backoff_seconds=2.0,
        backoff_multiplier=2.0,
        max_retry_delay_seconds=5.0,
    )
    runner = UnattendedCampaignRunner(config=cfg, clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)

    attempts = {"count": 0}

    def flaky():
        attempts["count"] += 1
        if attempts["count"] < 4:
            raise RuntimeError("transient error")
        return "recovered"

    runner.schedule("flaky", flaky)
    report = runner.run()

    assert report.status == CampaignStatus.COMPLETED
    assert report.total_attempts == 4
    assert report.total_retries == 3
    assert report.results["flaky"].status == TaskStatus.COMPLETED
    assert report.results["flaky"].output == "recovered"
    assert clock.sleep_calls == [2.0, 4.0, 5.0]


def test_retry_exhaustion_with_halt_on_failure() -> None:
    clock = FakeClock()
    cfg = CampaignConfig(default_max_retries=2, halt_on_task_failure=True)
    runner = UnattendedCampaignRunner(config=cfg, clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)

    def always_fails():
        raise ValueError("permanent")

    runner.schedule("broken", always_fails, priority=1)
    runner.schedule("after", lambda: "never", priority=2)

    report = runner.run()
    assert report.status == CampaignStatus.HALTED_RETRY_EXHAUSTED
    assert report.results["broken"].status == TaskStatus.FAILED
    assert report.results["broken"].attempts == 3
    assert report.results["after"].status == TaskStatus.SKIPPED
    assert report.tasks_failed == 1


def test_retry_exhaustion_without_halt_continues_to_next_task() -> None:
    clock = FakeClock()
    cfg = CampaignConfig(default_max_retries=1, halt_on_task_failure=False)
    runner = UnattendedCampaignRunner(config=cfg, clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)

    runner.schedule("broken", lambda: (_ for _ in ()).throw(RuntimeError("boom")), priority=1)
    runner.schedule("healthy", lambda: "done", priority=2)

    report = runner.run()
    assert report.status == CampaignStatus.COMPLETED
    assert report.results["broken"].status == TaskStatus.FAILED
    assert report.results["healthy"].status == TaskStatus.COMPLETED
    assert report.tasks_failed == 1
    assert report.tasks_completed == 1


def test_max_total_retries_halts_campaign() -> None:
    clock = FakeClock()
    cfg = CampaignConfig(default_max_retries=2, max_total_retries=2, halt_on_task_failure=False)
    runner = UnattendedCampaignRunner(config=cfg, clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)

    def fail():
        raise RuntimeError("fail")

    runner.schedule("t1", fail, priority=1)
    runner.schedule("t2", fail, priority=2)

    report = runner.run()
    assert report.status == CampaignStatus.HALTED_RETRY_EXHAUSTED
    assert report.total_retries == 2
    assert report.results["t1"].attempts == 3
    assert report.results["t2"].attempts == 1
    assert report.results["t2"].status == TaskStatus.FAILED


def test_recurring_task_runs_multiple_times_until_max_runs() -> None:
    clock = FakeClock(initial=0.0)
    runner = UnattendedCampaignRunner(clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)
    timestamps = []

    runner.schedule(
        "heartbeat",
        lambda: timestamps.append(clock()),
        interval_seconds=15.0,
        max_runs=3,
    )

    report = runner.run()
    assert report.status == CampaignStatus.COMPLETED
    assert timestamps == [0.0, 15.0, 30.0]
    assert report.results["heartbeat"].runs_completed == 3


def test_request_stop_halts_campaign() -> None:
    clock = FakeClock()
    runner = UnattendedCampaignRunner(clock=clock, sleep_fn=clock.sleep, memory_provider=lambda: 10.0)

    def stop_self():
        runner.request_stop()
        return "stopped"

    runner.schedule("t1", stop_self, priority=1)
    runner.schedule("t2", lambda: "unreached", priority=2)

    report = runner.run()
    assert report.status == CampaignStatus.STOPPED
    assert report.results["t1"].status == TaskStatus.COMPLETED
    assert report.results["t2"].status == TaskStatus.SKIPPED


def test_duplicate_task_id_and_negative_spend_validation() -> None:
    runner = UnattendedCampaignRunner()
    runner.schedule("dup", lambda: None)
    with pytest.raises(ValueError):
        runner.schedule("dup", lambda: None)
    with pytest.raises(ValueError):
        CampaignTask(task_id="bad", fn=lambda: None, estimated_spend_usd=-1.0)


def test_watchdog_unit_checks() -> None:
    clock = FakeClock(initial=0.0)
    mem = {"mb": 10.0}
    cfg = CampaignConfig(max_wall_clock_seconds=10.0, max_spend_usd=0.0, max_memory_mb=50.0)
    wd = ResourceWatchdog(cfg, clock=clock, memory_provider=lambda: mem["mb"])

    wd.check_all(0.0)
    assert wd.remaining_seconds() == 10.0

    with pytest.raises(SpendLimitExceededError):
        wd.record_spend(0.01)

    mem["mb"] = 51.0
    with pytest.raises(MemoryLimitExceededError):
        wd.check_memory()

    clock.advance(10.0)
    with pytest.raises(WallClockExceededError):
        wd.check_wall_clock()