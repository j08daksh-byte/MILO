from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Dict, List, Optional, Sequence, Tuple


class EnergyLevel(IntEnum):
    """Cognitive energy levels used to match tasks to circadian windows."""

    LOW = 1
    MEDIUM = 2
    HIGH = 3
    PEAK = 4


class TaskCategory(str, Enum):
    """Categories for scheduled daily blocks."""

    DEEP_WORK = "deep_work"
    STUDY = "study"
    SHALLOW = "shallow"
    BREAK = "break"
    COMMITMENT = "commitment"


def hhmm_to_minutes(hhmm: str) -> int:
    """Convert an HH:MM string (00:00 to 24:00) into minutes since midnight."""
    if not isinstance(hhmm, str) or ":" not in hhmm:
        raise ValueError(f"Invalid HH:MM time string: {hhmm!r}")
    parts = hhmm.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM time string: {hhmm!r}")
    try:
        hours = int(parts[0])
        minutes = int(parts[1])
    except ValueError as exc:
        raise ValueError(f"Invalid HH:MM time string: {hhmm!r}") from exc
    if hours == 24 and minutes == 0:
        return 1440
    if not (0 <= hours < 24 and 0 <= minutes < 60):
        raise ValueError(f"Time out of range: {hhmm!r}")
    return hours * 60 + minutes


def minutes_to_hhmm(minute: int) -> str:
    """Convert minutes since midnight (0..1440) into an HH:MM string."""
    if not (0 <= minute <= 1440):
        raise ValueError(f"Minute out of range (0..1440): {minute}")
    hours, mins = divmod(minute, 60)
    return f"{hours:02d}:{mins:02d}"


@dataclass(frozen=True)
class TimeSlot:
    """Represents a half-open [start_minute, end_minute) interval within a day."""

    start_minute: int
    end_minute: int

    def __post_init__(self) -> None:
        if not (0 <= self.start_minute < self.end_minute <= 1440):
            raise ValueError(
                f"Invalid TimeSlot [{self.start_minute}, {self.end_minute}); "
                "must satisfy 0 <= start_minute < end_minute <= 1440."
            )

    @property
    def duration_minutes(self) -> int:
        return self.end_minute - self.start_minute

    def overlaps(self, other: TimeSlot) -> bool:
        return self.start_minute < other.end_minute and other.start_minute < self.end_minute

    def to_time_str(self) -> str:
        return f"{minutes_to_hhmm(self.start_minute)}-{minutes_to_hhmm(self.end_minute)}"

    @classmethod
    def from_hhmm(cls, start: str, end: str) -> TimeSlot:
        return cls(hhmm_to_minutes(start), hhmm_to_minutes(end))


@dataclass(frozen=True)
class FixedCommitment:
    """A non-negotiable calendar commitment (meeting, class, appointment)."""

    title: str
    start_minute: int
    end_minute: int
    energy_drain: int = 1

    def __post_init__(self) -> None:
        if not self.title or not self.title.strip():
            raise ValueError("Commitment title must not be empty.")
        if not (0 <= self.start_minute < self.end_minute <= 1440):
            raise ValueError(
                f"Invalid commitment range [{self.start_minute}, {self.end_minute})."
            )
        if self.energy_drain < 0:
            raise ValueError("energy_drain must be non-negative.")

    @property
    def slot(self) -> TimeSlot:
        return TimeSlot(self.start_minute, self.end_minute)

    @property
    def duration_minutes(self) -> int:
        return self.end_minute - self.start_minute


@dataclass(frozen=True)
class WorkTask:
    """A flexible deep-work, study, or shallow task to be scheduled."""

    task_id: str
    title: str
    duration_minutes: int
    category: TaskCategory = TaskCategory.DEEP_WORK
    required_energy: EnergyLevel = EnergyLevel.HIGH
    priority: int = 1
    splittable: bool = False
    min_block_minutes: int = 25
    deadline_minute: Optional[int] = None

    def __post_init__(self) -> None:
        if not self.task_id or not self.task_id.strip():
            raise ValueError("task_id must not be empty.")
        if not self.title or not self.title.strip():
            raise ValueError("title must not be empty.")
        if self.duration_minutes <= 0:
            raise ValueError("duration_minutes must be positive.")
        if self.priority < 1:
            raise ValueError("priority must be >= 1.")
        if self.min_block_minutes <= 0:
            raise ValueError("min_block_minutes must be positive.")
        if self.deadline_minute is not None and not (0 < self.deadline_minute <= 1440):
            raise ValueError("deadline_minute must be in (0, 1440].")


@dataclass(frozen=True)
class EnergyWindow:
    """Defines the expected cognitive energy level during a daily time range."""

    start_minute: int
    end_minute: int
    energy_level: EnergyLevel

    def __post_init__(self) -> None:
        if not (0 <= self.start_minute < self.end_minute <= 1440):
            raise ValueError(
                f"Invalid EnergyWindow [{self.start_minute}, {self.end_minute})."
            )


@dataclass(frozen=True)
class ScheduledBlock:
    """A concrete block placed on the daily schedule."""

    title: str
    category: TaskCategory
    start_minute: int
    end_minute: int
    task_id: Optional[str] = None
    energy_level: Optional[EnergyLevel] = None
    is_fixed: bool = False

    @property
    def duration_minutes(self) -> int:
        return self.end_minute - self.start_minute

    @property
    def time_range(self) -> str:
        return f"{minutes_to_hhmm(self.start_minute)}-{minutes_to_hhmm(self.end_minute)}"


@dataclass(frozen=True)
class ScheduleReport:
    """Complete optimized schedule and summary metrics."""

    blocks: List[ScheduledBlock]
    unscheduled_tasks: List[WorkTask]
    total_deep_work_minutes: int
    total_study_minutes: int
    total_break_minutes: int
    total_commitment_minutes: int
    energy_alignment_score: float
    utilization_ratio: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "blocks": [
                {
                    "title": b.title,
                    "category": b.category.value,
                    "start_minute": b.start_minute,
                    "end_minute": b.end_minute,
                    "time_range": b.time_range,
                    "task_id": b.task_id,
                    "energy_level": b.energy_level.name if b.energy_level else None,
                    "is_fixed": b.is_fixed,
                }
                for b in self.blocks
            ],
            "unscheduled_task_ids": [t.task_id for t in self.unscheduled_tasks],
            "total_deep_work_minutes": self.total_deep_work_minutes,
            "total_study_minutes": self.total_study_minutes,
            "total_break_minutes": self.total_break_minutes,
            "total_commitment_minutes": self.total_commitment_minutes,
            "energy_alignment_score": round(self.energy_alignment_score, 4),
            "utilization_ratio": round(self.utilization_ratio, 4),
        }

    def format_agenda(self) -> str:
        if not self.blocks:
            return "No blocks scheduled."
        lines = [
            f"{b.time_range} | {b.category.value.upper():10s} | {b.title}"
            for b in self.blocks
        ]
        return "\n".join(lines)


def _default_energy_profile() -> List[EnergyWindow]:
    return [
        EnergyWindow(8 * 60, 9 * 60, EnergyLevel.HIGH),
        EnergyWindow(9 * 60, 12 * 60, EnergyLevel.PEAK),
        EnergyWindow(12 * 60, 14 * 60, EnergyLevel.MEDIUM),
        EnergyWindow(14 * 60, 15 * 60 + 30, EnergyLevel.LOW),
        EnergyWindow(15 * 60 + 30, 18 * 60 + 30, EnergyLevel.HIGH),
        EnergyWindow(18 * 60 + 30, 21 * 60, EnergyLevel.MEDIUM),
        EnergyWindow(21 * 60, 22 * 60, EnergyLevel.LOW),
    ]


class DailyScheduleOptimizer:
    """Allocates deep-work, study, and recovery blocks around fixed commitments."""

    def __init__(
        self,
        day_start_minute: int = 8 * 60,
        day_end_minute: int = 22 * 60,
        break_minutes: int = 10,
        max_continuous_focus_minutes: int = 90,
        min_deep_work_block: int = 25,
        energy_profile: Optional[Sequence[EnergyWindow]] = None,
    ) -> None:
        if not (0 <= day_start_minute < day_end_minute <= 1440):
            raise ValueError("day_start_minute and day_end_minute must satisfy 0 <= start < end <= 1440.")
        if break_minutes < 0:
            raise ValueError("break_minutes must be non-negative.")
        if max_continuous_focus_minutes <= 0:
            raise ValueError("max_continuous_focus_minutes must be positive.")
        if min_deep_work_block <= 0:
            raise ValueError("min_deep_work_block must be positive.")

        self.day_start_minute = day_start_minute
        self.day_end_minute = day_end_minute
        self.break_minutes = break_minutes
        self.max_continuous_focus_minutes = max_continuous_focus_minutes
        self.min_deep_work_block = min_deep_work_block
        self.energy_profile: List[EnergyWindow] = (
            list(energy_profile) if energy_profile is not None else _default_energy_profile()
        )

    def get_energy_at(self, minute: int) -> EnergyLevel:
        """Return the configured EnergyLevel at a given minute of the day."""
        for window in self.energy_profile:
            if window.start_minute <= minute < window.end_minute:
                return window.energy_level
        return EnergyLevel.LOW

    def average_energy_for_range(self, start_minute: int, end_minute: int) -> float:
        """Compute duration-weighted average energy level over [start_minute, end_minute)."""
        if start_minute >= end_minute:
            return float(EnergyLevel.LOW)
        total_weight = 0.0
        covered = 0
        for window in self.energy_profile:
            ov_start = max(start_minute, window.start_minute)
            ov_end = min(end_minute, window.end_minute)
            if ov_start < ov_end:
                span = ov_end - ov_start
                total_weight += span * float(window.energy_level)
                covered += span
        total_span = end_minute - start_minute
        if covered < total_span:
            total_weight += (total_span - covered) * float(EnergyLevel.LOW)
        return total_weight / total_span

    def compute_free_windows(self, commitments: Sequence[FixedCommitment]) -> List[TimeSlot]:
        """Return sorted non-overlapping free TimeSlots within the configured day bounds."""
        clipped: List[Tuple[int, int]] = []
        for c in commitments:
            s = max(self.day_start_minute, c.start_minute)
            e = min(self.day_end_minute, c.end_minute)
            if s < e:
                clipped.append((s, e))
        clipped.sort()

        merged: List[Tuple[int, int]] = []
        for s, e in clipped:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))

        free: List[TimeSlot] = []
        cursor = self.day_start_minute
        for s, e in merged:
            if cursor < s:
                free.append(TimeSlot(cursor, s))
            cursor = max(cursor, e)
        if cursor < self.day_end_minute:
            free.append(TimeSlot(cursor, self.day_end_minute))
        return free

    def _candidate_starts(self, win_start: int, max_start: int) -> List[int]:
        starts = {win_start, max_start}
        for ew in self.energy_profile:
            if win_start < ew.start_minute <= max_start:
                starts.add(ew.start_minute)
        return sorted(starts)

    def _score_placement(
        self, start: int, duration: int, required_energy: EnergyLevel
    ) -> Tuple[int, float, float, float, int]:
        avg_e = self.average_energy_for_range(start, start + duration)
        meets_req = 1 if avg_e >= float(required_energy) else 0
        deficit = max(0.0, float(required_energy) - avg_e)
        surplus = max(0.0, avg_e - float(required_energy))
        return (meets_req, -deficit, -surplus, avg_e, -start)

    def _find_best_placement(
        self,
        windows: List[Tuple[int, int]],
        duration: int,
        required_energy: EnergyLevel,
        deadline_minute: Optional[int],
    ) -> Optional[Tuple[int, int]]:
        best_score: Optional[Tuple[int, float, float, float, int]] = None
        best_choice: Optional[Tuple[int, int]] = None

        for idx, (w_start, w_end) in enumerate(windows):
            effective_end = min(w_end, deadline_minute) if deadline_minute is not None else w_end
            if effective_end - w_start < duration:
                continue
            max_start = effective_end - duration
            for cand in self._candidate_starts(w_start, max_start):
                score = self._score_placement(cand, duration, required_energy)
                if best_score is None or score > best_score:
                    best_score = score
                    best_choice = (idx, cand)
        return best_choice

    def _consume_window(
        self,
        windows: List[Tuple[int, int]],
        win_idx: int,
        block_start: int,
        block_end: int,
        add_break: bool,
    ) -> Optional[Tuple[int, int]]:
        w_start, w_end = windows[win_idx]
        break_span: Optional[Tuple[int, int]] = None
        occupied_end = block_end

        if add_break and self.break_minutes > 0 and block_end < w_end:
            b_end = min(w_end, block_end + self.break_minutes)
            if b_end > block_end:
                break_span = (block_end, b_end)
                occupied_end = b_end

        replacement: List[Tuple[int, int]] = []
        if w_start < block_start:
            replacement.append((w_start, block_start))
        if occupied_end < w_end:
            replacement.append((occupied_end, w_end))

        windows[win_idx : win_idx + 1] = replacement
        return break_span

    def optimize(
        self,
        commitments: Sequence[FixedCommitment],
        tasks: Sequence[WorkTask],
    ) -> ScheduleReport:
        """Build an energy-aligned daily schedule around fixed commitments."""
        free_slots = self.compute_free_windows(commitments)
        total_free_minutes = sum(s.duration_minutes for s in free_slots)
        windows: List[Tuple[int, int]] = [(s.start_minute, s.end_minute) for s in free_slots]

        sorted_tasks = sorted(
            tasks,
            key=lambda t: (
                -t.priority,
                -int(t.required_energy),
                t.deadline_minute if t.deadline_minute is not None else 1440,
                -t.duration_minutes,
                t.task_id,
            ),
        )

        scheduled_blocks: List[ScheduledBlock] = []
        unscheduled: List[WorkTask] = []
        alignment_weighted_sum = 0.0
        scheduled_task_minutes = 0

        for task in sorted_tasks:
            needs_break = task.category in (TaskCategory.DEEP_WORK, TaskCategory.STUDY)
            if not task.splittable:
                placement = self._find_best_placement(
                    windows, task.duration_minutes, task.required_energy, task.deadline_minute
                )
                if placement is None:
                    unscheduled.append(task)
                    continue
                win_idx, start = placement
                end = start + task.duration_minutes
                avg_e = self.average_energy_for_range(start, end)
                scheduled_blocks.append(
                    ScheduledBlock(
                        title=task.title,
                        category=task.category,
                        start_minute=start,
                        end_minute=end,
                        task_id=task.task_id,
                        energy_level=EnergyLevel(max(1, min(4, round(avg_e)))),
                        is_fixed=False,
                    )
                )
                alignment_weighted_sum += min(1.0, avg_e / float(task.required_energy)) * task.duration_minutes
                scheduled_task_minutes += task.duration_minutes
                brk = self._consume_window(windows, win_idx, start, end, needs_break)
                if brk is not None:
                    scheduled_blocks.append(
                        ScheduledBlock(
                            title="Recovery Break",
                            category=TaskCategory.BREAK,
                            start_minute=brk[0],
                            end_minute=brk[1],
                            is_fixed=False,
                        )
                    )
            else:
                sim_windows = list(windows)
                remaining = task.duration_minutes
                pending_blocks: List[ScheduledBlock] = []
                pending_alignment = 0.0
                min_chunk = max(1, task.min_block_minutes)

                while remaining > 0:
                    chunk = min(remaining, self.max_continuous_focus_minutes)
                    if remaining - chunk > 0 and remaining - chunk < min_chunk:
                        # Keep remaining tail >= min_chunk if possible.
                        adjusted = remaining - min_chunk
                        if adjusted >= min_chunk:
                            chunk = adjusted

                    placement = self._find_best_placement(
                        sim_windows, chunk, task.required_energy, task.deadline_minute
                    )
                    if placement is None and chunk > min_chunk:
                        # Fall back to largest fitting slice >= min_chunk.
                        best_fit = 0
                        for w_s, w_e in sim_windows:
                            eff_e = min(w_e, task.deadline_minute) if task.deadline_minute is not None else w_e
                            avail = min(chunk, eff_e - w_s)
                            if avail >= min_chunk and avail > best_fit:
                                best_fit = avail
                        if best_fit >= min_chunk:
                            chunk = best_fit
                            placement = self._find_best_placement(
                                sim_windows, chunk, task.required_energy, task.deadline_minute
                            )
                    if placement is None:
                        break

                    win_idx, start = placement
                    end = start + chunk
                    avg_e = self.average_energy_for_range(start, end)
                    pending_blocks.append(
                        ScheduledBlock(
                            title=task.title,
                            category=task.category,
                            start_minute=start,
                            end_minute=end,
                            task_id=task.task_id,
                            energy_level=EnergyLevel(max(1, min(4, round(avg_e)))),
                            is_fixed=False,
                        )
                    )
                    pending_alignment += min(1.0, avg_e / float(task.required_energy)) * chunk
                    brk = self._consume_window(sim_windows, win_idx, start, end, needs_break)
                    if brk is not None:
                        pending_blocks.append(
                            ScheduledBlock(
                                title="Recovery Break",
                                category=TaskCategory.BREAK,
                                start_minute=brk[0],
                                end_minute=brk[1],
                                is_fixed=False,
                            )
                        )
                    remaining -= chunk

                if remaining == 0:
                    windows = sim_windows
                    scheduled_blocks.extend(pending_blocks)
                    alignment_weighted_sum += pending_alignment
                    scheduled_task_minutes += task.duration_minutes
                else:
                    unscheduled.append(task)

        for c in commitments:
            scheduled_blocks.append(
                ScheduledBlock(
                    title=c.title,
                    category=TaskCategory.COMMITMENT,
                    start_minute=c.start_minute,
                    end_minute=c.end_minute,
                    is_fixed=True,
                )
            )

        scheduled_blocks.sort(key=lambda b: (b.start_minute, b.end_minute, b.title))

        total_deep = sum(
            b.duration_minutes for b in scheduled_blocks if b.category == TaskCategory.DEEP_WORK
        )
        total_study = sum(
            b.duration_minutes for b in scheduled_blocks if b.category == TaskCategory.STUDY
        )
        total_break = sum(
            b.duration_minutes for b in scheduled_blocks if b.category == TaskCategory.BREAK
        )
        total_commit = sum(
            b.duration_minutes for b in scheduled_blocks if b.category == TaskCategory.COMMITMENT
        )

        alignment_score = (
            alignment_weighted_sum / scheduled_task_minutes if scheduled_task_minutes > 0 else 1.0
        )
        utilization = (
            min(1.0, scheduled_task_minutes / total_free_minutes) if total_free_minutes > 0 else 0.0
        )

        return ScheduleReport(
            blocks=scheduled_blocks,
            unscheduled_tasks=unscheduled,
            total_deep_work_minutes=total_deep,
            total_study_minutes=total_study,
            total_break_minutes=total_break,
            total_commitment_minutes=total_commit,
            energy_alignment_score=alignment_score,
            utilization_ratio=utilization,
        )