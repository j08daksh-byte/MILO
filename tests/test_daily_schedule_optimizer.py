import pytest

from daily_schedule_optimizer import (
    DailyScheduleOptimizer,
    EnergyLevel,
    EnergyWindow,
    FixedCommitment,
    ScheduleReport,
    TaskCategory,
    TimeSlot,
    WorkTask,
    hhmm_to_minutes,
    minutes_to_hhmm,
)


def test_hhmm_conversion_and_validation() -> None:
    assert hhmm_to_minutes("00:00") == 0
    assert hhmm_to_minutes("09:30") == 570
    assert hhmm_to_minutes("24:00") == 1440
    assert minutes_to_hhmm(570) == "09:30"
    assert minutes_to_hhmm(1440) == "24:00"

    with pytest.raises(ValueError):
        hhmm_to_minutes("25:00")
    with pytest.raises(ValueError):
        hhmm_to_minutes("invalid")
    with pytest.raises(ValueError):
        minutes_to_hhmm(-1)


def test_time_slot_overlap_and_validation() -> None:
    slot_a = TimeSlot.from_hhmm("09:00", "10:30")
    slot_b = TimeSlot.from_hhmm("10:00", "11:00")
    slot_c = TimeSlot.from_hhmm("10:30", "11:30")

    assert slot_a.duration_minutes == 90
    assert slot_a.to_time_str() == "09:00-10:30"
    assert slot_a.overlaps(slot_b) is True
    assert slot_a.overlaps(slot_c) is False

    with pytest.raises(ValueError):
        TimeSlot(600, 540)


def test_compute_free_windows_merges_overlapping_commitments() -> None:
    optimizer = DailyScheduleOptimizer(day_start_minute=8 * 60, day_end_minute=18 * 60)
    commitments = [
        FixedCommitment("Standup", 9 * 60, 10 * 60),
        FixedCommitment("Sync", 9 * 60 + 30, 10 * 60 + 30),
        FixedCommitment("Lunch", 13 * 60, 14 * 60),
    ]
    free = optimizer.compute_free_windows(commitments)
    assert free == [
        TimeSlot(8 * 60, 9 * 60),
        TimeSlot(10 * 60 + 30, 13 * 60),
        TimeSlot(14 * 60, 18 * 60),
    ]


def test_deep_work_and_shallow_tasks_align_with_energy_windows() -> None:
    profile = [
        EnergyWindow(9 * 60, 12 * 60, EnergyLevel.PEAK),
        EnergyWindow(12 * 60, 15 * 60, EnergyLevel.LOW),
    ]
    optimizer = DailyScheduleOptimizer(
        day_start_minute=9 * 60,
        day_end_minute=15 * 60,
        break_minutes=10,
        energy_profile=profile,
    )
    tasks = [
        WorkTask(
            task_id="t_shallow",
            title="Inbox Triage",
            duration_minutes=60,
            category=TaskCategory.SHALLOW,
            required_energy=EnergyLevel.LOW,
            priority=5,
        ),
        WorkTask(
            task_id="t_deep",
            title="System Architecture",
            duration_minutes=90,
            category=TaskCategory.DEEP_WORK,
            required_energy=EnergyLevel.PEAK,
            priority=5,
        ),
    ]

    report = optimizer.optimize([], tasks)
    assert report.unscheduled_tasks == []
    assert report.total_deep_work_minutes == 90
    assert report.energy_alignment_score == pytest.approx(1.0)

    deep_block = next(b for b in report.blocks if b.task_id == "t_deep")
    shallow_block = next(b for b in report.blocks if b.task_id == "t_shallow")
    assert deep_block.start_minute >= 9 * 60 and deep_block.end_minute <= 12 * 60
    assert shallow_block.start_minute >= 12 * 60 and shallow_block.end_minute <= 15 * 60


def test_priority_and_unscheduled_handling() -> None:
    optimizer = DailyScheduleOptimizer(
        day_start_minute=9 * 60,
        day_end_minute=10 * 60 + 30,
        break_minutes=0,
    )
    tasks = [
        WorkTask("low_p", "Low Priority Study", 60, TaskCategory.STUDY, EnergyLevel.MEDIUM, priority=1),
        WorkTask("high_p", "High Priority Deep Work", 60, TaskCategory.DEEP_WORK, EnergyLevel.HIGH, priority=10),
    ]
    report = optimizer.optimize([], tasks)
    scheduled_ids = {b.task_id for b in report.blocks if b.task_id}
    assert "high_p" in scheduled_ids
    assert [t.task_id for t in report.unscheduled_tasks] == ["low_p"]
    assert report.total_deep_work_minutes == 60
    assert report.total_study_minutes == 0


def test_splittable_task_around_commitment_with_breaks() -> None:
    optimizer = DailyScheduleOptimizer(
        day_start_minute=9 * 60,
        day_end_minute=14 * 60,
        break_minutes=15,
        max_continuous_focus_minutes=60,
    )
    commitments = [FixedCommitment("Team Review", 10 * 60 + 30, 11 * 60 + 30)]
    tasks = [
        WorkTask(
            task_id="study_1",
            title="Distributed Systems Reading",
            duration_minutes=120,
            category=TaskCategory.STUDY,
            required_energy=EnergyLevel.HIGH,
            priority=3,
            splittable=True,
            min_block_minutes=30,
        )
    ]

    report = optimizer.optimize(commitments, tasks)
    assert report.unscheduled_tasks == []
    assert report.total_study_minutes == 120
    assert report.total_commitment_minutes == 60
    assert report.total_break_minutes >= 15
    study_blocks = [b for b in report.blocks if b.task_id == "study_1"]
    assert len(study_blocks) >= 2
    for b in study_blocks:
        assert b.duration_minutes <= 60


def test_deadline_constraint_enforced() -> None:
    optimizer = DailyScheduleOptimizer(day_start_minute=9 * 60, day_end_minute=17 * 60)
    commitments = [FixedCommitment("Morning Block", 9 * 60, 12 * 60)]
    task = WorkTask(
        task_id="urgent",
        title="Pre-Noon Deliverable",
        duration_minutes=60,
        category=TaskCategory.DEEP_WORK,
        required_energy=EnergyLevel.HIGH,
        deadline_minute=12 * 60,
    )
    report = optimizer.optimize(commitments, [task])
    assert [t.task_id for t in report.unscheduled_tasks] == ["urgent"]


def test_empty_tasks_and_report_serialization() -> None:
    optimizer = DailyScheduleOptimizer(day_start_minute=9 * 60, day_end_minute=12 * 60)
    commitments = [FixedCommitment("Meeting", 10 * 60, 11 * 60)]
    report = optimizer.optimize(commitments, [])

    assert isinstance(report, ScheduleReport)
    assert report.total_commitment_minutes == 60
    assert report.energy_alignment_score == 1.0
    assert report.utilization_ratio == 0.0

    payload = report.to_dict()
    assert payload["total_commitment_minutes"] == 60
    assert "Meeting" in report.format_agenda()


def test_validation_errors() -> None:
    with pytest.raises(ValueError):
        DailyScheduleOptimizer(day_start_minute=12 * 60, day_end_minute=10 * 60)
    with pytest.raises(ValueError):
        DailyScheduleOptimizer(break_minutes=-5)
    with pytest.raises(ValueError):
        WorkTask("t1", "Bad Task", duration_minutes=0)
    with pytest.raises(ValueError):
        FixedCommitment("", 540, 600)