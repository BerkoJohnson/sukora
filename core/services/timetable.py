"""
Timetable Generation (V2), Yearly Dynamic Bell-Schedule Builder, Pre-Generation
Governance & Curriculum Services.

Key Capabilities:
1. Single-division (`2AS`, `3B`) vs. multi-division (`2A1`..`2A10`, `3Sc1`..`3Sc2`)
   `ClassGroup` naming and form-level extraction (`1`, `2`, `3`).
2. Yearly Dynamic Bell-Schedule Builder (`configure_yearly_bell_schedule`):
   - Schools can change lesson start/closing times from year to year (e.g. `07:00-15:00`
     last year vs. `07:00-16:00` this year), period duration (`60`, `50`, `45` mins),
     break windows (`BREAK FAST`, `LUNCH`), and bookends (`CLEANING/MORNING PREP`, `CLOSING`)
     without affecting historical timetables.
   - Automatically numbers teaching periods (`1ST`..`7TH` for 3:00 PM close; `1ST`..`8TH`
     for 4:00 PM close), links `can_be_double_with` across adjacent lesson periods without
     crossing breaks, and validates curriculum credit-hour capacity (`validate_timetable_capacity`).
3. Randomized Block-Splitting Rules (`resolve_block_durations`):
   - `4` slots/week -> `[2, 2]` or `[2, 1, 1]*` (randomized choice and block order)
   - `3` slots/week -> `[2, 1]*` (randomized order `[2, 1]` or `[1, 2]`)
   - `2` slots/week -> `[2]`
   - `1` slot/week  -> `[1]`
4. High-Speed, High-Accuracy Hybrid Solver (`GeneticTimetableGeneratorV2`):
   - O(1) incremental domain & teacher daily workload tracking + DSATUR/MRV ordering.
   - 3-Tier bottleneck repair with full trace logging (`resolution_log`):
     (a) Advisory teacher preference override when hard constraints require it,
     (b) Block-atomic Kempe-chain relocation of blocking lessons, and
     (c) Adaptive `4: [2, 2] -> [2, 1, 1]*` double-to-single morphing when isolated
         single slots remain in tightly packed schedules.
"""

from __future__ import annotations

import copy
import logging
import random
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    ClassYear,
    Department,
    ParallelSubjectGroup,
    Period,
    Programme,
    ReservedPeriod,
    Schedule,
    SchoolLevel,
    StaffNotification,
    StaffRole,
    Subject,
    SubjectAllocation,
    TeacherClassification,
    TeacherPreference,
    TimeSlot,
    TimeTable,
    TimetableGenerationReport,
    UserProfile,
    get_user_profile,
)
from core.services.school_levels import class_cohort
from tenancy.entitlements import feature_enabled

logger = logging.getLogger(__name__)

ORDINAL_LABELS = (
    "1ST",
    "2ND",
    "3RD",
    "4TH",
    "5TH",
    "6TH",
    "7TH",
    "8TH",
    "9TH",
    "10TH",
    "11TH",
    "12TH",
)


class TimetableConflict(Exception):
    """Raised when an unresolvable hard timetable constraint conflict occurs."""


# ==============================================================================
# 1. CLASS GROUP NAMING & FORM-LEVEL HELPERS (SINGLE vs. MULTI-DIVISION)
# ==============================================================================


def weekly_period_years(class_group: Optional[ClassGroup]) -> Tuple[str, ...]:
    """
    Return the `SubjectAllocation.form` values that apply to a class, best first.

    SHTS classes fall back to the SHS periods for the same year. A class whose
    year is unknown has none, so its subjects keep their default periods.
    """
    cohort = class_cohort(class_group)
    if cohort is None:
        return ()
    own = ClassYear.parse(cohort.code).value
    if cohort.school_level == SchoolLevel.SHTS:
        return own, ClassYear.parse(f"SHS{cohort.grade}").value
    return (own,)


def build_class_group_names_for_programme(
    programme_code: str,
    form_level: int,
    divisions_count: int = 1,
    separator: str = "",
) -> List[str]:
    """
    Generate standard ClassGroup names for a programme in a given form level.

    Rule:
    - When `divisions_count == 1` (single-stream programme such as Agriculture or
      Business in a given form), omit the trailing `1`: e.g., `2AS`, `3AS`, `2B`, `3B`.
    - When `divisions_count > 1` (multi-stream programme such as General Arts or
      Science), append the stream index `1..N`: e.g., `2A1`..`2A10`, `3Sc1`..`3Sc2`.
    """
    if form_level not in {1, 2, 3}:
        raise ValueError("Form level must be 1, 2, or 3.")
    if divisions_count < 1 or divisions_count > 30:
        raise ValueError("Divisions count must be between 1 and 30.")

    code = (programme_code or "").strip()
    if not code:
        raise ValueError("Programme code cannot be empty.")

    if divisions_count == 1:
        return [f"{form_level}{separator}{code}"]

    return [
        f"{form_level}{separator}{code}{idx}"
        for idx in range(1, divisions_count + 1)
    ]


@transaction.atomic
def generate_programme_class_groups(
    programme: Programme,
    form_levels: Sequence[int] = (1, 2, 3),
    divisions_count: int = 1,
    separator: str = "",
    short_code_override: str = "",
    campus: Any = None,
) -> List[ClassGroup]:
    """
    Create or retrieve ClassGroups for a Programme across one or more form levels.

    ``campus`` is set on new classes; a name already used off that campus is refused.
    """
    _require_academic_features_enabled()
    if not programme.pk:
        raise ValidationError("Save the programme before generating class groups.")
    if isinstance(form_levels, (str, bytes)):
        raise ValidationError("Form levels must be provided as a list.")
    try:
        levels = [int(form_level) for form_level in form_levels]
        divisions_count = int(divisions_count)
    except (TypeError, ValueError):
        raise ValidationError("Form levels and division count must be valid integers.")
    if not levels or any(level not in {1, 2, 3} for level in levels):
        raise ValidationError("Select one or more valid form levels (1, 2, or 3).")
    if len(set(levels)) != len(levels):
        raise ValidationError("Form levels cannot be repeated.")
    if not 1 <= divisions_count <= 30:
        raise ValidationError("Divisions count must be between 1 and 30.")

    code = (short_code_override or programme.code or "").strip().upper()
    if not code:
        raise ValidationError("Programme code cannot be empty.")

    names_to_create: List[str] = []
    for form_level in levels:
        try:
            names_to_create.extend(
                build_class_group_names_for_programme(
                    programme_code=code,
                    form_level=form_level,
                    divisions_count=divisions_count,
                    separator=separator,
                )
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
    if any(len(name) > 20 for name in names_to_create):
        raise ValidationError("Generated class group names cannot exceed 20 characters.")

    existing_programmes = dict(
        ClassGroup.objects.filter(name__in=names_to_create)
        .exclude(programme__isnull=True)
        .values_list("name", "programme_id")
    )
    conflicts = [
        name
        for name, existing_programme_id in existing_programmes.items()
        if existing_programme_id != programme.pk
    ]
    if conflicts:
        raise ValidationError(
            "These class group names already belong to another programme: "
            + ", ".join(sorted(conflicts))
        )

    if campus is not None:
        elsewhere = [
            name
            for name, campus_id in ClassGroup.objects.filter(
                name__in=names_to_create
            ).values_list("name", "campus_id")
            if campus_id != campus.pk
        ]
        if elsewhere:
            raise ValidationError(
                "These class group names are already used outside your campus: "
                + ", ".join(sorted(elsewhere))
            )

    created_or_found: List[ClassGroup] = []

    for name in names_to_create:
        cg, _ = ClassGroup.objects.get_or_create(
            name=name,
            defaults={"programme": programme, "campus": campus},
        )
        if cg.programme_id is None:
            cg.programme = programme
            cg.save(update_fields=["programme", "updated_at"])
        created_or_found.append(cg)

    return created_or_found


# ==============================================================================
# 2. YEARLY DYNAMIC BELL SCHEDULE & PERIOD SYNCHRONIZATION
# ==============================================================================


def default_breaks_config() -> List[Dict[str, str]]:
    """Default two-break daily structure (Breakfast 09:00-09:30, Lunch 12:30-13:00)."""
    return [
        {"label": "BREAK FAST", "start": "09:00", "end": "09:30"},
        {"label": "LUNCH", "start": "12:30", "end": "13:00"},
    ]


def _parse_time_value(value: Any) -> time:
    if isinstance(value, time):
        if value.tzinfo is not None:
            raise ValueError("Time values must not include a timezone.")
        return value
    if isinstance(value, str):
        parts = value.strip().split(":")
        if len(parts) not in {2, 3}:
            raise ValueError(f"Invalid time value: {value!r}")
        try:
            return time(*(int(part) for part in parts))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid time value: {value!r}") from exc
    raise ValueError(f"Unsupported time value: {value!r}")


@transaction.atomic
def sync_timetable_periods(
    timetable: TimeTable,
    days: Optional[Sequence[str]] = None,
) -> List[Period]:
    """
    Synchronize `TimeSlot.can_be_double_with` links and weekly `Period` cells
    for a `TimeTable`.

    A slot `s1` can form a double period with `s2` if and only if:
    - Both `s1` and `s2` are `LessonTime` slots,
    - `s2.order - s1.order == 1` (no intermediate `BreakTime` or `PrepTime` slot), and
    - `s1.end == s2.start`.
    """
    _require_academic_features_enabled()
    slots = list(TimeSlot.objects.filter(timetable=timetable).order_by("order", "start"))

    TimeSlot.objects.filter(timetable=timetable).update(can_be_double_with=None)

    for idx in range(len(slots) - 1):
        current_slot = slots[idx]
        next_slot = slots[idx + 1]
        if (
            current_slot.type == TimeSlot.SlotType.LESSON
            and next_slot.type == TimeSlot.SlotType.LESSON
            and next_slot.order - current_slot.order == 1
            and current_slot.end == next_slot.start
        ):
            current_slot.can_be_double_with = next_slot
            current_slot.save(update_fields=["can_be_double_with", "updated_at"])

    active_days = list(days) if days else [choice[0] for choice in Period.Day.choices]
    existing_periods = {
        (p.day, p.timeslot_id): p
        for p in Period.objects.filter(timetable=timetable).select_related("timeslot")
    }

    to_create: List[Period] = []
    for day_code in active_days:
        for slot in slots:
            if (day_code, slot.pk) not in existing_periods:
                to_create.append(
                    Period(
                        timetable=timetable,
                        timeslot=slot,
                        day=day_code,
                    )
                )

    if to_create:
        Period.objects.bulk_create(to_create)

    return list(
        Period.objects.filter(timetable=timetable)
        .select_related("timeslot")
        .order_by("day", "timeslot__order")
    )


@transaction.atomic
def configure_yearly_bell_schedule(
    timetable: TimeTable,
    lessons_start_time: Optional[time] = None,
    lessons_end_time: Optional[time] = None,
    period_duration_minutes: Optional[int] = None,
    breaks: Optional[Sequence[Dict[str, Any]]] = None,
    include_bookends: Optional[bool] = None,
    morning_prep_start: Optional[time] = None,
    morning_prep_label: Optional[str] = None,
    closing_duration_minutes: Optional[int] = None,
    closing_label: Optional[str] = None,
) -> List[TimeSlot]:
    """
    Dynamically build and synchronize the daily bell schedule (`TimeSlot`s and
    `Period`s) for a specific `TimeTable` (per `AcademicYear`).

    Supports schools that adjust lesson start/closing times from year to year:
    - e.g., Last year: `lessons_start_time=07:00`, `lessons_end_time=15:00` (3:00 PM)
      -> generates 7 lesson periods/day (`1ST`..`7TH` = 35 periods/week), with
         `CLOSING` bookend at `15:00-16:00`.
    - e.g., This year: `lessons_start_time=07:00`, `lessons_end_time=16:00` (4:00 PM)
      -> generates 8 lesson periods/day (`1ST`..`8TH` = 40 periods/week), with
         `CLOSING` bookend automatically shifted to `16:00-17:00`.
    """
    _require_academic_features_enabled()
    try:
        start_time = _parse_time_value(
            lessons_start_time
            if lessons_start_time is not None
            else timetable.lessons_start_time
        )
        end_time = _parse_time_value(
            lessons_end_time if lessons_end_time is not None else timetable.lessons_end_time
        )
        period_minutes = int(
            period_duration_minutes
            if period_duration_minutes is not None
            else timetable.period_duration_minutes
        )
        close_minutes = int(
            closing_duration_minutes
            if closing_duration_minutes is not None
            else timetable.closing_duration_minutes
        )
        prep_start = (
            _parse_time_value(morning_prep_start)
            if morning_prep_start is not None
            else (
                _parse_time_value(timetable.morning_prep_start)
                if timetable.morning_prep_start
                else None
            )
        )
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid bell schedule value: {exc}") from exc

    if start_time >= end_time:
        raise ValidationError("Lessons end time must be after lessons start time.")
    if not 20 <= period_minutes <= 180:
        raise ValidationError("Period duration must be between 20 and 180 minutes.")
    if not 10 <= close_minutes <= 180:
        raise ValidationError("Closing duration must be between 10 and 180 minutes.")
    include_prep = (
        bool(include_bookends)
        if include_bookends is not None
        else bool(timetable.include_bookends)
    )
    if include_prep and prep_start is not None and prep_start >= start_time:
        raise ValidationError("Morning prep must start before the first lesson.")

    requested_breaks = (
        breaks
        if breaks is not None
        else (timetable.breaks_config or default_breaks_config())
    )
    if isinstance(requested_breaks, (str, bytes)) or not isinstance(
        requested_breaks, Sequence
    ):
        raise ValidationError("Breaks must be provided as a list of time ranges.")
    normalized_breaks: List[Dict[str, str]] = []
    parsed_breaks: List[Tuple[time, time, str]] = []
    for index, break_config in enumerate(requested_breaks, start=1):
        if not isinstance(break_config, dict):
            raise ValidationError(f"Break {index} must contain a start and end time.")
        try:
            break_start = _parse_time_value(break_config["start"])
            break_end = _parse_time_value(break_config["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(
                f"Break {index} must contain valid start and end times."
            ) from exc
        label = str(break_config.get("label") or "BREAK").strip() or "BREAK"
        if not start_time <= break_start < break_end <= end_time:
            raise ValidationError(
                f"Break '{label}' must be within lesson hours and end after it starts."
            )
        parsed_breaks.append((break_start, break_end, label))
        normalized_breaks.append(
            {
                "label": label,
                "start": break_start.strftime("%H:%M"),
                "end": break_end.strftime("%H:%M"),
            }
        )
    parsed_breaks.sort(key=lambda item: item[0])
    for previous, current in zip(parsed_breaks, parsed_breaks[1:]):
        if current[0] < previous[1]:
            raise ValidationError(
                f"Break '{current[2]}' overlaps another configured break."
            )

    if include_prep:
        closing_end = datetime.combine(date.today(), end_time) + timedelta(
            minutes=close_minutes
        )
        if closing_end.date() != date.today():
            raise ValidationError("Closing bookend must end before midnight.")

    prev_lessons_start = (
        _parse_time_value(timetable.lessons_start_time)
        if timetable.lessons_start_time
        else None
    )
    prev_lessons_end = (
        _parse_time_value(timetable.lessons_end_time)
        if timetable.lessons_end_time
        else None
    )

    timetable.lessons_start_time = start_time
    timetable.lessons_end_time = end_time
    timetable.period_duration_minutes = period_minutes
    timetable.breaks_config = normalized_breaks
    if include_bookends is not None:
        timetable.include_bookends = bool(include_bookends)
    if prep_start is not None:
        timetable.morning_prep_start = prep_start
    if morning_prep_label is not None:
        timetable.morning_prep_label = morning_prep_label.strip()
    timetable.closing_duration_minutes = close_minutes
    if closing_label is not None:
        timetable.closing_label = closing_label.strip()

    timetable.save()

    ref_date = date.today()
    start_dt = datetime.combine(ref_date, timetable.lessons_start_time)
    end_dt = datetime.combine(ref_date, timetable.lessons_end_time)

    slot_delta = timedelta(minutes=int(timetable.period_duration_minutes or 60))

    parsed_breaks = [
        (datetime.combine(ref_date, break_start), datetime.combine(ref_date, break_end), label)
        for break_start, break_end, label in parsed_breaks
    ]

    raw_definitions: List[Tuple[str, time, time, str]] = []

    # Optional morning prep bookend before first lesson
    if timetable.include_bookends and timetable.morning_prep_start:
        prep_start_dt = datetime.combine(ref_date, timetable.morning_prep_start)
        if prep_start_dt < start_dt:
            raw_definitions.append(
                (
                    timetable.morning_prep_label or "CLEANING/MORNING PREP",
                    prep_start_dt.time(),
                    start_dt.time(),
                    TimeSlot.SlotType.PREP,
                )
            )

    current_dt = start_dt
    lesson_counter = 0

    while current_dt < end_dt:
        active_break = next(
            (b for b in parsed_breaks if b[0] == current_dt), None
        )
        if active_break:
            raw_definitions.append(
                (
                    active_break[2],
                    active_break[0].time(),
                    active_break[1].time(),
                    TimeSlot.SlotType.BREAK,
                )
            )
            current_dt = active_break[1]
            continue

        next_dt = current_dt + slot_delta
        for b_start, _, _ in parsed_breaks:
            if current_dt < b_start < next_dt:
                next_dt = b_start
                break
        if next_dt > end_dt:
            next_dt = end_dt

        lesson_label = (
            ORDINAL_LABELS[lesson_counter]
            if lesson_counter < len(ORDINAL_LABELS)
            else f"{lesson_counter + 1}TH"
        )
        lesson_counter += 1
        raw_definitions.append(
            (
                lesson_label,
                current_dt.time(),
                next_dt.time(),
                TimeSlot.SlotType.LESSON,
            )
        )
        current_dt = next_dt

    # Optional closing bookend after last lesson
    if timetable.include_bookends and (timetable.closing_duration_minutes or 0) > 0:
        close_end_dt = end_dt + timedelta(
            minutes=int(timetable.closing_duration_minutes)
        )
        raw_definitions.append(
            (
                timetable.closing_label or "CLOSING",
                end_dt.time(),
                close_end_dt.time(),
                TimeSlot.SlotType.PREP,
            )
        )

    # Reconcile TimeSlot rows in place so surviving slots retain their PKs and
    # keep attached ReservedPeriods, Periods, Schedules, and TeacherPreferences.
    existing_slots = list(
        TimeSlot.objects.filter(timetable=timetable).order_by("order", "start")
    )
    TimeSlot.objects.filter(timetable=timetable).update(can_be_double_with=None)

    matched_by_def_idx: Dict[int, TimeSlot] = {}
    matched_slot_ids: Set[Any] = set()

    # Pass 1: exact normalized (SlotType, label) match
    for def_idx, (label, _start_t, _end_t, slot_type) in enumerate(raw_definitions):
        norm_label = (label or "").strip().upper()
        for slot in existing_slots:
            if slot.pk in matched_slot_ids or slot.type != slot_type:
                continue
            if (slot.label or "").strip().upper() == norm_label:
                matched_by_def_idx[def_idx] = slot
                matched_slot_ids.add(slot.pk)
                break

    # Pass 2: positional/role fallback within the same SlotType
    for def_idx, (_label, start_t, end_t, slot_type) in enumerate(raw_definitions):
        if def_idx in matched_by_def_idx:
            continue
        if slot_type in (TimeSlot.SlotType.LESSON, TimeSlot.SlotType.BREAK):
            for slot in existing_slots:
                if slot.pk in matched_slot_ids or slot.type != slot_type:
                    continue
                matched_by_def_idx[def_idx] = slot
                matched_slot_ids.add(slot.pk)
                break
        elif slot_type == TimeSlot.SlotType.PREP:
            is_morning_def = end_t <= timetable.lessons_start_time
            for slot in existing_slots:
                if slot.pk in matched_slot_ids or slot.type != TimeSlot.SlotType.PREP:
                    continue
                role_matches = (
                    (prev_lessons_start is not None and slot.end <= prev_lessons_start)
                    if is_morning_def
                    else (prev_lessons_end is not None and slot.start >= prev_lessons_end)
                )
                if role_matches:
                    matched_by_def_idx[def_idx] = slot
                    matched_slot_ids.add(slot.pk)
                    break

    obsolete_ids = [s.pk for s in existing_slots if s.pk not in matched_slot_ids]
    if obsolete_ids:
        TimeSlot.objects.filter(timetable=timetable, pk__in=obsolete_ids).delete()

    # Shift surviving slot order values out of 1..N before re-indexing so
    # unique_timeslot_order_per_timetable never collides when bookends/breaks shift order.
    if matched_slot_ids:
        max_existing_order = max(
            (s.order for s in existing_slots if s.pk in matched_slot_ids),
            default=0,
        )
        offset = max(max_existing_order, len(raw_definitions)) + 100
        TimeSlot.objects.filter(timetable=timetable).update(order=F("order") + offset)

    for def_idx, (label, start_t, end_t, slot_type) in enumerate(raw_definitions):
        idx = def_idx + 1
        matched_slot = matched_by_def_idx.get(def_idx)
        if matched_slot is not None:
            matched_slot.order = idx
            matched_slot.label = label
            matched_slot.start = start_t
            matched_slot.end = end_t
            matched_slot.type = slot_type
            matched_slot.can_be_double_with = None
            matched_slot.save(
                update_fields=[
                    "order",
                    "label",
                    "start",
                    "end",
                    "type",
                    "can_be_double_with",
                    "updated_at",
                ]
            )
        else:
            TimeSlot.objects.create(
                timetable=timetable,
                order=idx,
                label=label,
                start=start_t,
                end=end_t,
                type=slot_type,
            )

    sync_timetable_periods(timetable)
    revalidate_scheduled_double_blocks(timetable)
    return list(TimeSlot.objects.filter(timetable=timetable).order_by("order"))


def revalidate_scheduled_double_blocks(timetable: TimeTable) -> int:
    """
    Validate existing `Schedule` rows after a bell-schedule rebuild:
    - Removes any `Schedule` rows stranded on non-`LESSON` slots.
    - Detaches `block_id` on double-period blocks whose two periods are no longer
      contiguous lesson slots (e.g., split by a shifted break or shortened day).
    - Reverts `PUBLISHED` -> `DRAFT` if any existing scheduled lesson block was invalidated.
    """
    _require_academic_features_enabled()
    removed_non_lesson, _ = Schedule.objects.filter(timetable=timetable).exclude(
        period__timeslot__type=TimeSlot.SlotType.LESSON
    ).delete()

    block_rows = list(
        Schedule.objects.filter(timetable=timetable)
        .exclude(block_id="")
        .select_related("period__timeslot")
    )
    by_class_block: Dict[Tuple[Any, str], List[Schedule]] = defaultdict(list)
    for row in block_rows:
        by_class_block[(row.class_group_id, row.block_id)].append(row)

    broken_row_ids: List[Any] = []
    invalidated_blocks = 0
    for (_cg_id, _blk_id), members in by_class_block.items():
        periods_by_id = {m.period_id: m.period for m in members if m.period_id}
        distinct_periods = list(periods_by_id.values())
        if len(distinct_periods) == 2:
            p1, p2 = distinct_periods[0], distinct_periods[1]
            still_contiguous = (
                p1.day == p2.day
                and p1.timeslot.type == TimeSlot.SlotType.LESSON
                and p2.timeslot.type == TimeSlot.SlotType.LESSON
                and abs(p2.timeslot.order - p1.timeslot.order) == 1
                and (
                    p1.timeslot.end == p2.timeslot.start
                    or p2.timeslot.end == p1.timeslot.start
                )
            )
            if not still_contiguous:
                invalidated_blocks += 1
                broken_row_ids.extend(m.pk for m in members)
        elif len(distinct_periods) > 2:
            invalidated_blocks += 1
            broken_row_ids.extend(m.pk for m in members)

    if broken_row_ids:
        Schedule.objects.filter(pk__in=broken_row_ids).update(block_id="")

    total_invalidated = invalidated_blocks + (1 if removed_non_lesson else 0)
    timetable._invalidated_double_blocks = total_invalidated
    if total_invalidated > 0 and timetable.status == TimeTable.Status.PUBLISHED:
        timetable.status = TimeTable.Status.DRAFT
        timetable.save(update_fields=["status", "updated_at"])
        timetable._reverted_to_draft = True
    else:
        timetable._reverted_to_draft = False
    return total_invalidated


@transaction.atomic
def initialize_standard_bell_schedule(
    timetable: TimeTable,
    include_bookends: bool = False,
    lessons_start_time: Optional[time] = None,
    lessons_end_time: Optional[time] = None,
    period_duration_minutes: Optional[int] = None,
) -> List[TimeSlot]:
    """
    Convenience wrapper around `configure_yearly_bell_schedule` preserving
    existing callers while supporting custom yearly start/end times.
    """
    _require_academic_features_enabled()
    return configure_yearly_bell_schedule(
        timetable=timetable,
        lessons_start_time=lessons_start_time,
        lessons_end_time=lessons_end_time,
        period_duration_minutes=period_duration_minutes,
        include_bookends=include_bookends,
    )


def validate_timetable_capacity(
    timetable: TimeTable, campus: Any = None
) -> Dict[str, Any]:
    """
    Audit whether the timetable's yearly bell schedule (e.g. 35 weekly periods for
    3:00 PM closing vs. 40 weekly periods for 4:00 PM closing) provides sufficient
    lesson slots for every active ClassGroup's allocated subjects. Passing ``campus``
    audits only that campus's classes.
    """
    lesson_periods = list(
        Period.objects.filter(
            timetable=timetable,
            timeslot__type=TimeSlot.SlotType.LESSON,
        ).select_related("timeslot")
    )
    total_weekly_lesson_periods = len(lesson_periods)
    reserved_rows = list(ReservedPeriod.objects.filter(timetable=timetable))
    period_lookup = {(p.day, p.timeslot_id): p.pk for p in lesson_periods}

    allocations_map = {
        (str(a.subject_id), str(a.form)): a.required_slots
        for a in SubjectAllocation.objects.filter(
            academic_year=timetable.academic_year
        )
    }

    classifications_by_class: Dict[ClassGroup, List[TeacherClassification]] = defaultdict(list)
    classifications = TeacherClassification.objects.filter(
        academic_year=timetable.academic_year
    )
    if campus is not None:
        classifications = classifications.filter(class_group__campus=campus)
    for tc in classifications.select_related("class_group", "subject"):
        classifications_by_class[tc.class_group].append(tc)

    parallel_by_class: Dict[Any, List[ParallelSubjectGroup]] = defaultdict(list)
    for pg in ParallelSubjectGroup.objects.filter(
        academic_year=timetable.academic_year
    ).prefetch_related("subjects"):
        parallel_by_class[pg.class_group_id].append(pg)

    class_reports: Dict[str, Dict[str, Any]] = {}
    over_allocated_classes: List[str] = []
    invalid_subject_loads: List[Dict[str, Any]] = []
    configuration_issues: List[Dict[str, Any]] = []
    max_weekly_slots = max(
        1,
        min(12, int(getattr(timetable, "max_weekly_slots_per_subject", None) or 5)),
    )

    for cg, tcs in sorted(classifications_by_class.items(), key=lambda x: x[0].name):
        reserved_pids = {
            period_lookup[(rp.day, rp.timeslot_id)]
            for rp in reserved_rows
            if rp.matches_class_group(cg)
            and (rp.day, rp.timeslot_id) in period_lookup
        }
        net_available = total_weekly_lesson_periods - len(reserved_pids)

        period_years = weekly_period_years(cg)
        subject_slots: Dict[Any, int] = {}
        tc_by_subject: Dict[Any, TeacherClassification] = {}
        class_issues: List[Dict[str, Any]] = []
        for tc in tcs:
            req = next(
                (
                    allocations_map[(str(tc.subject_id), year)]
                    for year in period_years
                    if (str(tc.subject_id), year) in allocations_map
                ),
                tc.subject.default_weekly_slots,
            )
            subject_slots[tc.subject_id] = req
            tc_by_subject[tc.subject_id] = tc
            if not 1 <= req <= max_weekly_slots:
                issue = {
                    "class_group": cg.name,
                    "subject": tc.subject.display_label,
                    "required_slots": req,
                    "message": (
                        f"A subject must be allocated between 1 and {max_weekly_slots} periods per week."
                    ),
                }
                invalid_subject_loads.append(issue)
                class_issues.append(issue)

        # Account for intra-class parallel subject groups sharing the same periods
        parallel_covered: Set[Any] = set()
        required_total = 0
        for pg in parallel_by_class.get(cg.pk, []):
            pg_sub_ids = [s.pk for s in pg.subjects.all() if s.pk in subject_slots]
            if len(pg_sub_ids) >= 2:
                overlap = parallel_covered.intersection(pg_sub_ids)
                if overlap:
                    issue = {
                        "class_group": cg.name,
                        "group": pg.name,
                        "message": "A subject cannot belong to multiple parallel groups in the same class and year.",
                    }
                    configuration_issues.append(issue)
                    class_issues.append(issue)
                    for sid in pg_sub_ids:
                        if sid not in parallel_covered:
                            required_total += subject_slots[sid]
                            parallel_covered.add(sid)
                    continue
                loads = {subject_slots[sid] for sid in pg_sub_ids}
                if len(loads) != 1:
                    issue = {
                        "class_group": cg.name,
                        "group": pg.name,
                        "message": "Parallel subjects must have equal weekly loads.",
                    }
                    configuration_issues.append(issue)
                    class_issues.append(issue)
                teachers = [tc_by_subject[sid].teacher_id for sid in pg_sub_ids]
                if len(set(teachers)) != len(teachers):
                    issue = {
                        "class_group": cg.name,
                        "group": pg.name,
                        "message": "A teacher cannot teach multiple subjects in the same parallel group.",
                    }
                    configuration_issues.append(issue)
                    class_issues.append(issue)
                required_total += max(subject_slots[sid] for sid in pg_sub_ids)
                parallel_covered.update(pg_sub_ids)

        alternative_groups: Dict[str, List[Any]] = defaultdict(list)
        for tc in tcs:
            if tc.subject_id not in parallel_covered and tc.subject.alternative_group:
                alternative_groups[tc.subject.alternative_group].append(tc.subject_id)
        for group_name, subject_ids in alternative_groups.items():
            if len(subject_ids) < 2:
                continue
            loads = {subject_slots[sid] for sid in subject_ids}
            if len(loads) != 1:
                issue = {
                    "class_group": cg.name,
                    "group": group_name,
                    "message": "Alternative subjects must have equal weekly loads.",
                }
                configuration_issues.append(issue)
                class_issues.append(issue)
            teachers = [tc_by_subject[sid].teacher_id for sid in subject_ids]
            if len(set(teachers)) != len(teachers):
                issue = {
                    "class_group": cg.name,
                    "group": group_name,
                    "message": "A teacher cannot teach multiple alternative subjects at the same time.",
                }
                configuration_issues.append(issue)
                class_issues.append(issue)
            required_total += max(subject_slots[sid] for sid in subject_ids)
            parallel_covered.update(subject_ids)

        for sid, slots_count in subject_slots.items():
            if sid not in parallel_covered:
                required_total += slots_count

        is_over = required_total > net_available
        if is_over:
            over_allocated_classes.append(cg.name)
        if class_issues:
            configuration_issues.extend(
                issue for issue in class_issues if issue not in configuration_issues
            )

        class_reports[cg.name] = {
            "total_weekly_lesson_periods": total_weekly_lesson_periods,
            "reserved_periods": len(reserved_pids),
            "net_available_periods": net_available,
            "allocated_subject_periods": required_total,
            "free_periods": max(0, net_available - required_total),
            "deficit_periods": max(0, required_total - net_available),
            "is_over_allocated": is_over,
            "is_valid": not is_over and not class_issues,
            "configuration_issues": class_issues,
        }

    return {
        "lessons_start_time": timetable.lessons_start_time.strftime("%H:%M"),
        "lessons_end_time": timetable.lessons_end_time.strftime("%H:%M"),
        "daily_lesson_periods": total_weekly_lesson_periods // 5 if total_weekly_lesson_periods else 0,
        "total_weekly_lesson_periods": total_weekly_lesson_periods,
        "max_weekly_slots_per_subject": max_weekly_slots,
        "is_valid": not over_allocated_classes
        and not invalid_subject_loads
        and not configuration_issues,
        "over_allocated_classes": over_allocated_classes,
        "invalid_subject_loads": invalid_subject_loads,
        "configuration_issues": configuration_issues,
        "classes": class_reports,
    }


# ==============================================================================
# 3. HOD PRE-GENERATION TEACHER ALLOCATION, NOTIFICATION & PREFERENCES
# ==============================================================================


def _require_academic_features_enabled() -> None:
    if not feature_enabled("academic_features"):
        raise PermissionDenied(
            "Academic and timetable features are currently disabled for this school."
        )


@transaction.atomic
def assign_teacher_to_subject_class(
    academic_year: AcademicYear,
    teacher: UserProfile,
    subject: Subject,
    class_group: ClassGroup,
    assigned_by: Any = None,
    joint_group: str = "",
    notify: bool = False,
) -> TeacherClassification:
    """
    Assign or re-assign a teacher to a (Subject, ClassGroup) for an AcademicYear.
    """
    _require_academic_features_enabled()

    if not all(
        getattr(instance, "pk", None)
        for instance in (academic_year, teacher, subject, class_group)
    ):
        raise ValidationError(
            "Academic year, teacher, subject, and class group must be saved before assignment."
        )
    if teacher.role in {
        StaffRole.UNASSIGNED,
        StaffRole.HEADMASTER,
        StaffRole.ADMIN,
        StaffRole.GATE_OFFICER,
        StaffRole.MEDICAL,
        StaffRole.COUNSELLOR,
        StaffRole.BURSAR,
    } or not teacher.is_teaching_staff:
        raise ValidationError(
            "Only staff members marked as a Classroom / Subject Teacher can be assigned to teach a subject."
        )
    if teacher.user_id and not teacher.user.is_active:
        raise ValidationError("Inactive staff members cannot be assigned to teach.")

    if class_group.programme_id and subject.programmes.exists():
        if not subject.programmes.filter(pk=class_group.programme_id).exists():
            raise ValidationError(
                f"{subject.display_label} is not offered by the {class_group.programme.name} programme."
            )

    timetable, _ = TimeTable.objects.get_or_create(academic_year=academic_year)
    max_weekly_slots = max(
        1,
        min(12, int(getattr(timetable, "max_weekly_slots_per_subject", None) or 5)),
    )

    period_years = weekly_period_years(class_group)
    slots_by_year = dict(
        SubjectAllocation.objects.filter(
            academic_year=academic_year,
            subject=subject,
            form__in=period_years,
        ).values_list("form", "required_slots")
    )
    allocated_slots = next(
        (slots_by_year[year] for year in period_years if year in slots_by_year), None
    )
    required_slots = (
        subject.default_weekly_slots if allocated_slots is None else allocated_slots
    )
    if required_slots > max_weekly_slots:
        raise ValidationError(
            f"{subject.display_label} cannot be allocated more than {max_weekly_slots} periods per week."
        )
    if len((joint_group or "").strip()) > 60:
        raise ValidationError("Joint group labels cannot exceed 60 characters.")

    if assigned_by is not None and getattr(assigned_by, "is_authenticated", False):
        actor_profile = get_user_profile(assigned_by)
        if not (
            assigned_by.is_superuser
            or (actor_profile and actor_profile.can_oversee_teaching_learning)
        ):
            if not actor_profile or not actor_profile.is_hod:
                raise PermissionDenied(
                    "Only an HOD, Academic Head, or System Administrator may assign teachers to subjects and class groups."
                )
            headed_ids = set(
                Department.objects.filter(head=actor_profile).values_list("id", flat=True)
            )
            if subject.department_id not in headed_ids:
                raise PermissionDenied(
                    f"As HOD, you can only assign subjects within your department ({subject.department.name})."
                )

    existing_tc = TeacherClassification.objects.filter(
        academic_year=academic_year,
        subject=subject,
        class_group=class_group,
    ).first()
    defaults: Dict[str, Any] = {
        "timetable": timetable,
        "teacher": teacher,
        "joint_group": (joint_group or "").strip(),
        "assigned_by": (
            assigned_by
            if assigned_by and getattr(assigned_by, "is_authenticated", False)
            else None
        ),
    }
    if existing_tc and existing_tc.teacher_id != teacher.pk and not notify:
        defaults["notified_at"] = None

    classification, _ = TeacherClassification.objects.update_or_create(
        academic_year=academic_year,
        subject=subject,
        class_group=class_group,
        defaults=defaults,
    )

    if notify:
        notify_assigned_teachers_for_year(
            academic_year=academic_year,
            department=subject.department,
            actor=assigned_by,
            teacher_filter=[teacher],
        )
        classification.refresh_from_db()

    return classification


@transaction.atomic
def notify_assigned_teachers_for_year(
    academic_year: AcademicYear,
    department: Optional[Department] = None,
    actor: Any = None,
    only_unnotified: bool = False,
    teacher_filter: Optional[Sequence[UserProfile]] = None,
    campus: Any = None,
) -> Dict[str, Any]:
    """
    Notify all currently assigned teachers of their subject & class-group allocations
    for the academic year (~2 weeks before timetable generation) so they can submit
    advisory teaching slot preferences. Passing ``campus`` covers only its classes.
    """
    _require_academic_features_enabled()
    qs = TeacherClassification.objects.filter(
        academic_year=academic_year
    ).select_related("teacher__user", "subject", "class_group", "timetable")

    if department is not None:
        qs = qs.filter(subject__department=department)
    if campus is not None:
        qs = qs.filter(class_group__campus=campus)
    if only_unnotified:
        qs = qs.filter(notified_at__isnull=True)
    if teacher_filter:
        qs = qs.filter(teacher__in=teacher_filter)

    classifications = list(qs.order_by("class_group__name", "subject__name"))
    if not classifications:
        return {"teachers_notified": 0, "assignments_notified": 0, "notifications": []}

    timetable = TimeTable.objects.filter(academic_year=academic_year).first()
    deadline_note = ""
    if timetable and timetable.preference_deadline:
        deadline_note = f" Submit your preferred teaching days/periods by {timetable.preference_deadline:%Y-%m-%d}."
    elif timetable and timetable.planned_generation_date:
        deadline_note = f" New timetable generation is scheduled for {timetable.planned_generation_date:%Y-%m-%d}."

    by_teacher: Dict[UserProfile, List[TeacherClassification]] = defaultdict(list)
    for item in classifications:
        by_teacher[item.teacher].append(item)

    now = timezone.now()
    created_notifications: List[StaffNotification] = []

    for teacher_profile, items in by_teacher.items():
        if not teacher_profile.user_id:
            continue
        summary_parts = [
            f"{c.subject.display_label} ({c.class_group.name})"
            for c in items
        ]
        summary_str = ", ".join(summary_parts)
        message = (
            f"You have been assigned to teach {summary_str} for the {academic_year.name} academic year."
            f"{deadline_note} You may now issue your preferred teaching days and periods "
            f"(the timetable engine will evaluate preferences and decide whether to satisfy them completely or not)."
        )
        notif = StaffNotification.objects.create(
            user=teacher_profile.user,
            kind=StaffNotification.Kind.TEACHING_ASSIGNMENT,
            title=f"Teaching Assignments for {academic_year.name}",
            message=message,
            url="/teaching/",
        )
        created_notifications.append(notif)

    classification_ids = [c.pk for c in classifications]
    TeacherClassification.objects.filter(pk__in=classification_ids).update(
        notified_at=now
    )

    return {
        "teachers_notified": len(created_notifications),
        "assignments_notified": len(classification_ids),
        "notifications": created_notifications,
    }


@transaction.atomic
def submit_teacher_slot_preferences(
    academic_year: AcademicYear,
    teacher: UserProfile,
    preferred_days: Optional[Sequence[str]] = None,
    preferred_timeslots: Optional[Sequence[TimeSlot]] = None,
    preferred_periods: Optional[Sequence[Period]] = None,
    notes: str = "",
    enforce_window: bool = True,
) -> TeacherPreference:
    """
    Record or update a teacher's advisory slot preferences for an AcademicYear.
    """
    _require_academic_features_enabled()
    has_assignment = TeacherClassification.objects.filter(
        academic_year=academic_year,
        teacher=teacher,
    ).exists()
    if not has_assignment:
        raise ValidationError(
            "You can only submit teaching slot preferences after being assigned to at least one class group for the academic year."
        )

    timetable, _ = TimeTable.objects.get_or_create(academic_year=academic_year)
    if enforce_window and not timetable.is_preference_submission_open():
        raise ValidationError(
            "The teaching slot preference submission window for this timetable is currently closed."
        )

    normalized_days = list(dict.fromkeys(preferred_days or []))
    preference, _ = TeacherPreference.objects.update_or_create(
        academic_year=academic_year,
        teacher=teacher,
        defaults={
            "timetable": timetable,
            "preferred_days": normalized_days,
            "notes": (notes or "").strip(),
        },
    )

    if preferred_timeslots is not None:
        preference.preferred_timeslots.set(preferred_timeslots)
    if preferred_periods is not None:
        preference.preferred_periods.set(preferred_periods)

    return preference


# ==============================================================================
# 4. RANDOMIZED BLOCK SPLITTING STRATEGY RESOLVER
# ==============================================================================


def resolve_block_durations(
    required_slots: int,
    strategy: str = Subject.SplitStrategy.AUTO,
    prefer_double: bool = True,
    rng: Optional[random.Random] = None,
    max_weekly_slots: int = 12,
) -> List[int]:
    """
    Split a weekly credit-hour count (`required_slots`) into contiguous lesson
    block durations (`2` for a double period, `1` for a single period).

    Rules:
    - `5 = [2, 2, 1] or [2, 1, 1, 1]*` (`*` = randomized selection & block permutation)
    - `4 = [2, 2] or [2, 1, 1]*`
    - `3 = [2, 1]*`
    - `2 = [2]`
    - `1 = [1]`
    """
    rand = rng if rng is not None else random
    try:
        slots = int(required_slots)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Weekly subject load must be an integer.") from exc
    cap = max(1, min(12, int(max_weekly_slots or 12)))
    if slots < 0 or slots > cap:
        raise ValidationError(f"Weekly subject load cannot exceed {cap} periods.")
    if slots == 0:
        return []

    if strategy == Subject.SplitStrategy.SINGLE_ONLY or not prefer_double:
        return [1] * slots

    if strategy == Subject.SplitStrategy.TWO_TWO_ONE and slots == 5:
        pattern = [2, 2, 1]
        rand.shuffle(pattern)
        return pattern

    if strategy == Subject.SplitStrategy.TWO_ONE_ONE_ONE and slots == 5:
        pattern = [2, 1, 1, 1]
        rand.shuffle(pattern)
        return pattern

    if strategy == Subject.SplitStrategy.TWO_TWO and slots == 4:
        return [2, 2]

    if strategy == Subject.SplitStrategy.TWO_ONE_ONE and slots == 4:
        pattern = [2, 1, 1]
        rand.shuffle(pattern)
        return pattern

    if strategy == Subject.SplitStrategy.TWO_ONE and slots == 3:
        pattern = [2, 1]
        rand.shuffle(pattern)
        return pattern

    if strategy == Subject.SplitStrategy.DOUBLE_ONLY and slots == 2:
        return [2]

    if strategy == Subject.SplitStrategy.ONE_ONE and slots == 2:
        return [1, 1]

    # AUTO strategy:
    # 5 -> [2, 2, 1]* or [2, 1, 1, 1]*
    # 4 -> [2, 2] or [2, 1, 1]*
    # 3 -> [2, 1]*
    # 2 -> [2]
    # 1 -> [1]
    if slots == 5:
        pattern = [2, 2, 1] if rand.random() < 0.6 else [2, 1, 1, 1]
        rand.shuffle(pattern)
        return pattern
    if slots == 4:
        if rand.random() < 0.5:
            return [2, 2]
        pattern = [2, 1, 1]
        rand.shuffle(pattern)
        return pattern

    if slots == 3:
        pattern = [2, 1]
        rand.shuffle(pattern)
        return pattern

    if slots == 2:
        return [2]

    if slots == 1:
        return [1]

    # General fallback for any non-standard count
    durations: List[int] = []
    remaining = slots
    while remaining >= 2:
        durations.append(2)
        remaining -= 2
    while remaining > 0:
        durations.append(1)
        remaining -= 1
    rand.shuffle(durations)
    return durations


# ==============================================================================
# 5. UPGRADED TIMETABLE ENGINE V2 (DSATUR/MRV + KEMPE REPAIR + ADAPTIVE MORPHING)
# ==============================================================================


class Chromosome:
    """
    In-memory candidate timetable solution with conflict & resolution trace log.
    """

    def __init__(self, class_groups: List[ClassGroup], periods: List[Period]):
        self.class_groups = class_groups
        self.periods = periods
        self.genes: Dict[str, Dict[str, List[Dict[str, Any]]]] = defaultdict(dict)
        self.blocks: Dict[str, Dict[str, Any]] = {}
        self.resolution_log: List[Dict[str, Any]] = []
        self.fitness: float = 0.0

    def copy(self) -> "Chromosome":
        cloned = Chromosome(self.class_groups, self.periods)
        cloned.genes = copy.deepcopy(self.genes)
        cloned.blocks = copy.deepcopy(self.blocks)
        cloned.resolution_log = copy.deepcopy(self.resolution_log)
        cloned.fitness = self.fitness
        return cloned


class GeneticTimetableGeneratorV2:
    """
    High-Speed Hybrid DSATUR/MRV + Block-Aware Genetic Algorithm Timetable Solver (V2).

    Key algorithmic improvements:
    1. O(1) Incremental Domain & Workload Tracking (`global_teacher_busy`,
       `teacher_day_load`, `class_subject_days`).
    2. DSATUR + MRV Heuristic: schedules joint/parallel and high-saturation double
       periods first.
    3. 3-Tier Bottleneck Resolution with Full Trace Logging (`resolution_log`):
       - Tier 1: Advisory teacher preference evaluation & autonomous override when
         preferred slots conflict with hard constraints.
       - Tier 2: Block-atomic Kempe-chain relocation of blocking lessons.
       - Tier 3: Adaptive `4: [2, 2] -> [2, 1, 1]*` double-to-single morphing when
         isolated single periods remain in tightly packed classes.
    4. Multi-Objective Soft Optimization: optimizes both teacher slot preferences
       and teacher daily workload balance.
    """

    def __init__(
        self,
        academic_year: AcademicYear,
        population_size: int = 24,
        generations: int = 50,
        crossover_rate: float = 0.85,
        mutation_rate: float = 0.35,
        elite_size: int = 4,
        max_repair_iterations: int = 120,
        random_seed: Optional[int] = None,
    ):
        self.rng = random.Random(random_seed)
        self.academic_year = academic_year
        self.population_size = max(4, int(population_size))
        self.generations = max(1, int(generations))
        self.crossover_rate = crossover_rate
        self.mutation_rate = mutation_rate
        self.elite_size = max(1, min(int(elite_size), self.population_size // 2))
        self.max_repair_iterations = max(10, int(max_repair_iterations))

        self.timetable, _ = TimeTable.objects.get_or_create(academic_year=academic_year)
        self.timeslots: List[TimeSlot] = list(
            TimeSlot.objects.filter(timetable=self.timetable).order_by("order", "start")
        )
        self.periods: List[Period] = list(
            Period.objects.filter(timetable=self.timetable)
            .select_related("timeslot")
            .order_by("day", "timeslot__order")
        )
        if not self.periods and self.timeslots:
            self.periods = sync_timetable_periods(self.timetable)

        classified_class_ids = set(
            TeacherClassification.objects.filter(academic_year=academic_year).values_list(
                "class_group_id", flat=True
            )
        )
        if classified_class_ids:
            self.class_groups: List[ClassGroup] = list(
                ClassGroup.objects.filter(pk__in=classified_class_ids)
                .select_related("programme")
                .order_by("name")
            )
        else:
            self.class_groups = list(
                ClassGroup.objects.select_related("programme").order_by("name")
            )

        self._class_by_id: Dict[str, ClassGroup] = {
            str(cg.pk): cg for cg in self.class_groups
        }
        self._period_by_id: Dict[str, Period] = {
            str(p.pk): p for p in self.periods
        }

        self._classifications_by_class: Dict[str, List[TeacherClassification]] = defaultdict(list)
        self._all_classifications: List[TeacherClassification] = []
        self._allocations_cache: Dict[Tuple[str, str], SubjectAllocation] = {}
        self._parallel_groups_by_class: Dict[str, List[ParallelSubjectGroup]] = defaultdict(list)
        self._teacher_total_load: Dict[Any, int] = defaultdict(int)
        self._configuration_errors: List[str] = []
        self._preload_curriculum_requirements()

        self.reserved_by_class: Dict[str, Dict[str, ReservedPeriod]] = (
            self._load_reserved_periods_by_class()
        )
        self.teacher_preferred_periods: Dict[Any, Set[str]] = (
            self._load_advisory_teacher_preferences()
        )
        self._lesson_periods_by_day: Dict[str, List[Period]] = (
            self._group_lesson_periods_by_day()
        )
        self._double_period_pairs_by_day: Dict[str, List[Tuple[Period, Period]]] = (
            self._build_double_period_cache()
        )

    # --------------------------------------------------------------------------
    # Initialization & Preloading
    # --------------------------------------------------------------------------

    def _next_uid(self) -> str:
        """Return a deterministic block identifier derived from ``self.rng``."""
        return f"{self.rng.getrandbits(64):016x}"

    def _preload_curriculum_requirements(self) -> None:
        self._all_classifications = list(
            TeacherClassification.objects.filter(academic_year=self.academic_year)
            .select_related("subject", "teacher__user", "class_group")
            .order_by("class_group__name", "subject__name")
        )
        for tc in self._all_classifications:
            self._classifications_by_class[str(tc.class_group_id)].append(tc)

        allocations = SubjectAllocation.objects.filter(
            academic_year=self.academic_year
        ).select_related("subject")
        for alloc in allocations:
            self._allocations_cache[(str(alloc.subject_id), str(alloc.form))] = alloc

        parallel_groups = (
            ParallelSubjectGroup.objects.filter(academic_year=self.academic_year)
            .prefetch_related("subjects")
            .order_by("name", "pk")
        )
        for pg in parallel_groups:
            self._parallel_groups_by_class[str(pg.class_group_id)].append(pg)

        # Compute each teacher's total weekly load for DSATUR saturation tie-breaking
        seen_joint: Set[Tuple[Any, Any, str]] = set()
        for tc in self._all_classifications:
            if tc.joint_group:
                jkey = (tc.teacher_id, tc.subject_id, tc.joint_group)
                if jkey in seen_joint:
                    continue
                seen_joint.add(jkey)
            slots, _ = self._get_allocation_for(tc.subject, tc.class_group)
            self._teacher_total_load[tc.teacher_id] += slots

        self._validate_group_configurations()

    def _validate_group_configurations(self) -> None:
        if not self._all_classifications:
            self._configuration_errors.append(
                "No teacher subject-class allocations exist for this academic year. "
                "Assign teachers to subjects and classes before generating a timetable."
            )
            return

        max_weekly_slots = max(
            1,
            min(
                12,
                int(
                    getattr(self.timetable, "max_weekly_slots_per_subject", None)
                    or 5
                ),
            ),
        )
        for tc in self._all_classifications:
            required, _ = self._get_allocation_for(tc.subject, tc.class_group)
            if not 1 <= required <= max_weekly_slots:
                self._configuration_errors.append(
                    f"{tc.subject.display_label} in {tc.class_group.name} must have "
                    f"between 1 and {max_weekly_slots} periods per week."
                )

        for class_pk, class_tcs in self._classifications_by_class.items():
            tc_by_subject = {tc.subject_id: tc for tc in class_tcs}
            joint_subject_ids = {
                tc.subject_id for tc in class_tcs if (tc.joint_group or "").strip()
            }
            grouped_subject_ids: Set[Any] = set()

            for group in self._parallel_groups_by_class.get(class_pk, []):
                subjects = sorted(
                    (
                        subject
                        for subject in group.subjects.all()
                        if subject.pk in tc_by_subject
                    ),
                    key=lambda subject: (subject.name, str(subject.pk)),
                )
                if len(subjects) < 2:
                    continue
                subject_ids = {subject.pk for subject in subjects}
                if joint_subject_ids.intersection(subject_ids):
                    self._configuration_errors.append(
                        f"Parallel group '{group.name}' for {self._class_by_id[class_pk].name} "
                        "cannot include a subject also scheduled in a joint group."
                    )
                if grouped_subject_ids.intersection(subject_ids):
                    self._configuration_errors.append(
                        f"Parallel groups for {self._class_by_id[class_pk].name} overlap subjects."
                    )
                grouped_subject_ids.update(subject_ids)
                slots = {
                    self._get_allocation_for(
                        subject, self._class_by_id[class_pk]
                    )[0]
                    for subject in subjects
                }
                if len(slots) != 1:
                    self._configuration_errors.append(
                        f"Parallel group '{group.name}' for {self._class_by_id[class_pk].name} "
                        "must have equal weekly subject loads."
                    )
                strategies = {
                    self._get_allocation_for(
                        subject, self._class_by_id[class_pk]
                    )[1]
                    for subject in subjects
                }
                double_preferences = {
                    subject.is_double_period_preferred for subject in subjects
                }
                if len(strategies) != 1 or len(double_preferences) != 1:
                    self._configuration_errors.append(
                        f"Parallel group '{group.name}' for {self._class_by_id[class_pk].name} "
                        "must use compatible block-splitting settings."
                    )
                teachers = [tc_by_subject[subject.pk].teacher_id for subject in subjects]
                if len(set(teachers)) != len(teachers):
                    self._configuration_errors.append(
                        f"Parallel group '{group.name}' for {self._class_by_id[class_pk].name} "
                        "assigns one teacher to multiple simultaneous subjects."
                    )

            alternative_groups: Dict[str, List[TeacherClassification]] = defaultdict(list)
            for tc in class_tcs:
                if (
                    tc.subject_id not in grouped_subject_ids
                    and tc.subject.alternative_group
                ):
                    alternative_groups[tc.subject.alternative_group].append(tc)
            for group_name, members in alternative_groups.items():
                if len(members) < 2:
                    continue
                if any((member.joint_group or "").strip() for member in members):
                    self._configuration_errors.append(
                        f"Alternative group '{group_name}' for "
                        f"{self._class_by_id[class_pk].name} cannot include a subject "
                        "also scheduled in a joint group."
                    )
                loads = {
                    self._get_allocation_for(member.subject, member.class_group)[0]
                    for member in members
                }
                if len(loads) != 1:
                    self._configuration_errors.append(
                        f"Alternative group '{group_name}' for "
                        f"{self._class_by_id[class_pk].name} must have equal weekly subject loads."
                    )
                strategies = {
                    self._get_allocation_for(member.subject, member.class_group)[1]
                    for member in members
                }
                double_preferences = {
                    member.subject.is_double_period_preferred for member in members
                }
                if len(strategies) != 1 or len(double_preferences) != 1:
                    self._configuration_errors.append(
                        f"Alternative group '{group_name}' for "
                        f"{self._class_by_id[class_pk].name} must use compatible "
                        "block-splitting settings."
                    )
                if len({member.teacher_id for member in members}) != len(members):
                    self._configuration_errors.append(
                        f"Alternative group '{group_name}' for "
                        f"{self._class_by_id[class_pk].name} assigns one teacher to "
                        "multiple simultaneous subjects."
                    )

        joint_groups_by_tag: Dict[str, List[TeacherClassification]] = defaultdict(list)
        for tc in self._all_classifications:
            tag = (tc.joint_group or "").strip()
            if tag:
                joint_groups_by_tag[tag].append(tc)
        for group_name, members in joint_groups_by_tag.items():
            if len(members) < 2:
                self._configuration_errors.append(
                    f"Joint group '{group_name}' must include at least two class groups."
                )
                continue
            if len({m.class_group_id for m in members}) != len(members):
                self._configuration_errors.append(
                    f"Joint group '{group_name}' contains duplicate class groups."
                )
            if len({m.subject_id for m in members}) != 1:
                self._configuration_errors.append(
                    f"Joint group '{group_name}' must assign the same subject across all participating classes."
                )
            if len({m.teacher_id for m in members}) != 1:
                self._configuration_errors.append(
                    f"Joint group '{group_name}' must assign the same teacher across all participating classes."
                )
            loads = {
                self._get_allocation_for(member.subject, member.class_group)[0]
                for member in members
            }
            if len(loads) != 1:
                self._configuration_errors.append(
                    f"Joint group '{group_name}' must have equal weekly subject loads in every class."
                )
            strategies = {
                self._get_allocation_for(member.subject, member.class_group)[1]
                for member in members
            }
            if len(strategies) != 1:
                self._configuration_errors.append(
                    f"Joint group '{group_name}' must use the same block-splitting strategy in every class."
                )

    def _load_reserved_periods_by_class(self) -> Dict[str, Dict[str, ReservedPeriod]]:
        reserved_map: Dict[str, Dict[str, ReservedPeriod]] = defaultdict(dict)
        reserved_rows = list(
            ReservedPeriod.objects.filter(timetable=self.timetable)
            .select_related("timeslot", "purpose")
            .order_by("applies_to_level")
        )
        period_lookup = {(p.day, p.timeslot_id): str(p.pk) for p in self.periods}

        for cg in self.class_groups:
            c_pk = str(cg.pk)
            for rp in reserved_rows:
                if rp.matches_class_group(cg):
                    pid = period_lookup.get((rp.day, rp.timeslot_id))
                    if pid:
                        reserved_map[c_pk][pid] = rp
        return reserved_map

    def _load_advisory_teacher_preferences(self) -> Dict[Any, Set[str]]:
        preferred_map: Dict[Any, Set[str]] = {}
        prefs = (
            TeacherPreference.objects.filter(academic_year=self.academic_year)
            .prefetch_related("preferred_timeslots", "preferred_periods")
        )
        lesson_periods = [
            p for p in self.periods if p.timeslot.type == TimeSlot.SlotType.LESSON
        ]

        for pref in prefs:
            explicit_pids = {str(p.pk) for p in pref.preferred_periods.all()}
            day_set = set(pref.preferred_days or [])
            slot_ids = {ts.pk for ts in pref.preferred_timeslots.all()}

            matched: Set[str] = set(explicit_pids)
            if day_set or slot_ids:
                for p in lesson_periods:
                    day_ok = (not day_set) or (p.day in day_set)
                    slot_ok = (not slot_ids) or (p.timeslot_id in slot_ids)
                    if day_ok and slot_ok:
                        matched.add(str(p.pk))

            if matched:
                preferred_map[pref.teacher_id] = matched

        return preferred_map

    def _group_lesson_periods_by_day(self) -> Dict[str, List[Period]]:
        by_day: Dict[str, List[Period]] = defaultdict(list)
        for p in self.periods:
            if p.timeslot.type == TimeSlot.SlotType.LESSON:
                by_day[p.day].append(p)
        for day_list in by_day.values():
            day_list.sort(key=lambda x: x.timeslot.order)
        return by_day

    def _build_double_period_cache(self) -> Dict[str, List[Tuple[Period, Period]]]:
        cache: Dict[str, List[Tuple[Period, Period]]] = {}
        for day, periods in self._lesson_periods_by_day.items():
            pairs: List[Tuple[Period, Period]] = []
            for idx in range(len(periods) - 1):
                p1, p2 = periods[idx], periods[idx + 1]
                if (
                    p2.timeslot.order - p1.timeslot.order == 1
                    and p1.timeslot.end == p2.timeslot.start
                ):
                    pairs.append((p1, p2))
            cache[day] = pairs
        return cache

    # --------------------------------------------------------------------------
    # Curriculum Requirement & Randomized Block Construction
    # --------------------------------------------------------------------------

    def _get_allocation_for(
        self, subject: Subject, class_group: ClassGroup
    ) -> Tuple[int, str]:
        for year in weekly_period_years(class_group):
            alloc = self._allocations_cache.get((str(subject.pk), year))
            if alloc:
                return alloc.required_slots, alloc.effective_split_strategy
        return subject.default_weekly_slots, subject.split_strategy

    def _teacher_saturation_for_block(self, teachers: Sequence[UserProfile]) -> int:
        return sum(self._teacher_total_load.get(t.pk, 0) for t in teachers if t)

    def _build_all_scheduling_blocks(self) -> List[Dict[str, Any]]:
        """
        Construct all scheduling blocks across active ClassGroups using the
        randomized block-splitting rule (`4 = [2, 2] or [2, 1, 1]*`, `3 = [2, 1]*`,
        `2 = [2]`, `1 = [1]`).
        """
        blocks: List[Dict[str, Any]] = []
        processed_classifications: Set[Any] = set()

        # 1. Inter-Class Combined / Joint Sessions
        joint_buckets: Dict[Tuple[Any, Any, str], List[TeacherClassification]] = defaultdict(list)
        for tc in self._all_classifications:
            if tc.joint_group:
                key = (tc.teacher_id, tc.subject_id, tc.joint_group)
                joint_buckets[key].append(tc)

        for (teacher_id, subject_id, joint_tag), members in joint_buckets.items():
            if len(members) < 2:
                continue
            for tc in members:
                processed_classifications.add(tc.pk)

            primary_tc = members[0]
            subject = primary_tc.subject
            teacher = primary_tc.teacher
            class_pks = [str(m.class_group_id) for m in members]
            slots_needed, strategy = self._get_allocation_for(
                subject, primary_tc.class_group
            )
            durations = resolve_block_durations(
                slots_needed,
                strategy,
                subject.is_double_period_preferred,
                rng=self.rng,
            )
            can_morph = (
                slots_needed == 4
                and durations == [2, 2]
                and strategy in (Subject.SplitStrategy.AUTO, Subject.SplitStrategy.TWO_ONE_ONE)
            )
            morph_group_uid = self._next_uid() if can_morph else ""
            for duration in durations:
                blocks.append(
                    {
                        "block_uid": self._next_uid(),
                        "type": "joint",
                        "class_pks": class_pks,
                        "subjects": [subject],
                        "teachers": [teacher],
                        "duration": duration,
                        "total_subject_slots": slots_needed,
                        "can_morph_to_singles": can_morph,
                        "morph_group_uid": morph_group_uid,
                        "joint_group": joint_tag,
                        "is_parallel": False,
                        "teacher_saturation": self._teacher_saturation_for_block([teacher]),
                    }
                )

        # 2. Intra-Class Parallel Electives & Standard Single-Class Subjects
        for cg in self.class_groups:
            c_pk = str(cg.pk)
            class_tcs = [
                tc
                for tc in self._classifications_by_class.get(c_pk, [])
                if tc.pk not in processed_classifications
            ]
            if not class_tcs:
                continue

            tc_by_subject: Dict[Any, TeacherClassification] = {
                tc.subject_id: tc for tc in class_tcs
            }
            used_subject_ids: Set[Any] = set()

            # 2a. Explicit ParallelSubjectGroups for this class
            for pg in self._parallel_groups_by_class.get(c_pk, []):
                pg_subjects = sorted(
                    (
                        s
                        for s in pg.subjects.all()
                        if s.pk in tc_by_subject and s.pk not in used_subject_ids
                    ),
                    key=lambda s: (s.name, str(s.pk)),
                )
                if len(pg_subjects) < 2:
                    continue
                for s in pg_subjects:
                    used_subject_ids.add(s.pk)
                    processed_classifications.add(tc_by_subject[s.pk].pk)

                alloc_tuples = [
                    self._get_allocation_for(s, cg) for s in pg_subjects
                ]
                max_slots = max(a[0] for a in alloc_tuples)
                strategy = alloc_tuples[0][1]
                durations = resolve_block_durations(
                    max_slots,
                    strategy,
                    all(s.is_double_period_preferred for s in pg_subjects),
                    rng=self.rng,
                )
                can_morph = (
                    max_slots == 4
                    and durations == [2, 2]
                    and strategy in (Subject.SplitStrategy.AUTO, Subject.SplitStrategy.TWO_ONE_ONE)
                )
                morph_group_uid = self._next_uid() if can_morph else ""
                pg_teachers = [tc_by_subject[s.pk].teacher for s in pg_subjects]
                for duration in durations:
                    blocks.append(
                        {
                            "block_uid": self._next_uid(),
                            "type": "parallel",
                            "class_pks": [c_pk],
                            "subjects": pg_subjects,
                            "teachers": pg_teachers,
                            "duration": duration,
                            "total_subject_slots": max_slots,
                            "can_morph_to_singles": can_morph,
                            "morph_group_uid": morph_group_uid,
                            "joint_group": "",
                            "is_parallel": True,
                            "teacher_saturation": self._teacher_saturation_for_block(pg_teachers),
                        }
                    )

            # 2b. Subject.alternative_group fallback within the class
            alt_buckets: Dict[str, List[TeacherClassification]] = defaultdict(list)
            for tc in class_tcs:
                if tc.subject_id in used_subject_ids:
                    continue
                if tc.subject.alternative_group:
                    alt_buckets[tc.subject.alternative_group].append(tc)

            for alt_name, alt_members in alt_buckets.items():
                if len(alt_members) < 2:
                    continue
                alt_subjects = [m.subject for m in alt_members]
                alt_teachers = [m.teacher for m in alt_members]
                for m in alt_members:
                    used_subject_ids.add(m.subject_id)
                    processed_classifications.add(m.pk)

                alloc_tuples = [
                    self._get_allocation_for(s, cg) for s in alt_subjects
                ]
                max_slots = max(a[0] for a in alloc_tuples)
                strategy = alloc_tuples[0][1]
                durations = resolve_block_durations(
                    max_slots,
                    strategy,
                    all(s.is_double_period_preferred for s in alt_subjects),
                    rng=self.rng,
                )
                can_morph = (
                    max_slots == 4
                    and durations == [2, 2]
                    and strategy in (Subject.SplitStrategy.AUTO, Subject.SplitStrategy.TWO_ONE_ONE)
                )
                morph_group_uid = self._next_uid() if can_morph else ""
                for duration in durations:
                    blocks.append(
                        {
                            "block_uid": self._next_uid(),
                            "type": "parallel",
                            "class_pks": [c_pk],
                            "subjects": alt_subjects,
                            "teachers": alt_teachers,
                            "duration": duration,
                            "total_subject_slots": max_slots,
                            "can_morph_to_singles": can_morph,
                            "morph_group_uid": morph_group_uid,
                            "joint_group": "",
                            "is_parallel": True,
                            "teacher_saturation": self._teacher_saturation_for_block(alt_teachers),
                        }
                    )

            # 2c. Remaining standard single-subject blocks
            for tc in class_tcs:
                if tc.subject_id in used_subject_ids:
                    continue
                used_subject_ids.add(tc.subject_id)
                processed_classifications.add(tc.pk)

                slots_needed, strategy = self._get_allocation_for(tc.subject, cg)
                durations = resolve_block_durations(
                    slots_needed,
                    strategy,
                    tc.subject.is_double_period_preferred,
                    rng=self.rng,
                )
                can_morph = (
                    slots_needed == 4
                    and durations == [2, 2]
                    and strategy in (Subject.SplitStrategy.AUTO, Subject.SplitStrategy.TWO_ONE_ONE)
                )
                morph_group_uid = self._next_uid() if can_morph else ""
                for duration in durations:
                    blocks.append(
                        {
                            "block_uid": self._next_uid(),
                            "type": "single",
                            "class_pks": [c_pk],
                            "subjects": [tc.subject],
                            "teachers": [tc.teacher],
                            "duration": duration,
                            "total_subject_slots": slots_needed,
                            "can_morph_to_singles": can_morph,
                            "morph_group_uid": morph_group_uid,
                            "joint_group": "",
                            "is_parallel": False,
                            "teacher_saturation": self._teacher_saturation_for_block([tc.teacher]),
                        }
                    )

        return blocks

    # --------------------------------------------------------------------------
    # O(1) Constraint & Multi-Objective Soft Scoring Helpers
    # --------------------------------------------------------------------------

    def _is_period_available_for_block(
        self,
        block: Dict[str, Any],
        period_ids: Sequence[str],
        day: str,
        chrom: Chromosome,
        global_teacher_busy: Dict[str, Set[Any]],
        class_subject_days: Dict[str, Dict[Any, Set[str]]],
        enforce_daily_subject_limit: bool = True,
    ) -> bool:
        class_pks: List[str] = block["class_pks"]
        teachers: List[UserProfile] = [t for t in block["teachers"] if t]
        subjects: List[Subject] = [s for s in block["subjects"] if s]

        if enforce_daily_subject_limit:
            for c_pk in class_pks:
                for sub in subjects:
                    if day in class_subject_days[c_pk][sub.pk]:
                        return False

        if block.get("is_parallel") and len({t.pk for t in teachers}) != len(teachers):
            return False

        for pid in period_ids:
            for c_pk in class_pks:
                if pid in self.reserved_by_class.get(c_pk, {}):
                    return False
                if pid in chrom.genes.get(c_pk, {}):
                    return False

            busy_teachers = global_teacher_busy.get(pid, set())
            for teacher in teachers:
                if teacher.pk in busy_teachers:
                    return False

        return True

    def _soft_score_for_candidate(
        self,
        block: Dict[str, Any],
        day: str,
        period_ids: Sequence[str],
        teacher_day_load: Dict[Any, Dict[str, int]],
    ) -> float:
        """
        Multi-objective soft score for placing `block` at `(day, period_ids)`:
        1. Advisory Teacher Preference Bonus: `+12` per period matching `preferred_periods`,
           `-6` per period outside a teacher's registered preferences.
        2. Teacher Daily Workload Balance: `-1.5 * current_day_load` so a teacher's
           lessons spread evenly across Mon–Fri instead of bunching on one day.
        """
        score = 0.0
        for teacher in block["teachers"]:
            if not teacher:
                continue
            preferred_set = self.teacher_preferred_periods.get(teacher.pk)
            if preferred_set:
                for pid in period_ids:
                    if pid in preferred_set:
                        score += 12.0
                    else:
                        score -= 6.0
            current_load = teacher_day_load[teacher.pk].get(day, 0)
            score -= current_load * 1.5
        return score

    def _candidate_placements_for_block(
        self,
        block: Dict[str, Any],
        chrom: Chromosome,
        global_teacher_busy: Dict[str, Set[Any]],
        class_subject_days: Dict[str, Dict[Any, Set[str]]],
        teacher_day_load: Dict[Any, Dict[str, int]],
        enforce_daily_subject_limit: bool = True,
    ) -> List[Tuple[float, str, List[str]]]:
        duration = block["duration"]
        candidates: List[Tuple[float, float, str, List[str]]] = []

        if duration == 2:
            for day, pairs in self._double_period_pairs_by_day.items():
                for p1, p2 in pairs:
                    pids = [str(p1.pk), str(p2.pk)]
                    if self._is_period_available_for_block(
                        block,
                        pids,
                        day,
                        chrom,
                        global_teacher_busy,
                        class_subject_days,
                        enforce_daily_subject_limit=enforce_daily_subject_limit,
                    ):
                        soft_score = self._soft_score_for_candidate(
                            block, day, pids, teacher_day_load
                        )
                        candidates.append((soft_score, self.rng.random(), day, pids))
        else:
            for day, periods in self._lesson_periods_by_day.items():
                for p in periods:
                    pids = [str(p.pk)]
                    if self._is_period_available_for_block(
                        block,
                        pids,
                        day,
                        chrom,
                        global_teacher_busy,
                        class_subject_days,
                        enforce_daily_subject_limit=enforce_daily_subject_limit,
                    ):
                        soft_score = self._soft_score_for_candidate(
                            block, day, pids, teacher_day_load
                        )
                        candidates.append((soft_score, self.rng.random(), day, pids))

        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [(c[0], c[2], c[3]) for c in candidates]

    def _commit_block_to_chromosome(
        self,
        chrom: Chromosome,
        block: Dict[str, Any],
        day: str,
        period_ids: List[str],
        global_teacher_busy: Dict[str, Set[Any]],
        class_subject_days: Dict[str, Dict[Any, Set[str]]],
        teacher_day_load: Dict[Any, Dict[str, int]],
    ) -> None:
        block_uid = block["block_uid"]
        subjects: List[Subject] = block["subjects"]
        teachers: List[UserProfile] = block["teachers"]
        is_parallel: bool = block["is_parallel"]
        joint_group: str = block["joint_group"]
        duration: int = block["duration"]

        chrom.blocks[block_uid] = {
            "block": block,
            "day": day,
            "period_ids": list(period_ids),
        }

        for c_pk in block["class_pks"]:
            for pid in period_ids:
                entries: List[Dict[str, Any]] = []
                for idx, sub in enumerate(subjects):
                    t = teachers[idx] if idx < len(teachers) else None
                    entries.append(
                        {
                            "subject": sub,
                            "teacher": t,
                            "block_id": block_uid,
                            "duration": duration,
                            "partner_pids": list(period_ids),
                            "is_parallel": is_parallel,
                            "joint_group": joint_group,
                            "reserved_label": "",
                            "is_fixed": False,
                        }
                    )
                chrom.genes[c_pk][pid] = entries

            for sub in subjects:
                class_subject_days[c_pk][sub.pk].add(day)

        for pid in period_ids:
            for t in teachers:
                if t:
                    global_teacher_busy[pid].add(t.pk)
        for t in teachers:
            if t:
                teacher_day_load[t.pk][day] = (
                    teacher_day_load[t.pk].get(day, 0) + len(period_ids)
                )

    def _remove_block_from_chromosome(
        self,
        chrom: Chromosome,
        block_uid: str,
        global_teacher_busy: Dict[str, Set[Any]],
        class_subject_days: Dict[str, Dict[Any, Set[str]]],
        teacher_day_load: Dict[Any, Dict[str, int]],
    ) -> Optional[Dict[str, Any]]:
        placed_info = chrom.blocks.pop(block_uid, None)
        if not placed_info:
            return None

        block = placed_info["block"]
        day = placed_info["day"]
        period_ids = placed_info["period_ids"]

        for c_pk in block["class_pks"]:
            for pid in period_ids:
                chrom.genes[c_pk].pop(pid, None)

            for sub in block["subjects"]:
                still_on_day = False
                for p in self._lesson_periods_by_day.get(day, []):
                    other_entries = chrom.genes[c_pk].get(str(p.pk), [])
                    if any(
                        e.get("subject") and e["subject"].pk == sub.pk
                        for e in other_entries
                    ):
                        still_on_day = True
                        break
                if not still_on_day:
                    class_subject_days[c_pk][sub.pk].discard(day)

        for pid in period_ids:
            for t in block["teachers"]:
                if t:
                    global_teacher_busy[pid].discard(t.pk)
        for t in block["teachers"]:
            if t:
                teacher_day_load[t.pk][day] = max(
                    0, teacher_day_load[t.pk].get(day, 0) - len(period_ids)
                )

        return placed_info

    def _describe_periods(self, period_ids: Sequence[str]) -> str:
        periods = [self._period_by_id[pid] for pid in period_ids if pid in self._period_by_id]
        if not periods:
            return ""
        day = periods[0].day
        labels = "+".join(p.timeslot.label or str(p.timeslot.order) for p in periods)
        return f"{day} ({labels})"

    def _describe_block(self, block: Dict[str, Any]) -> str:
        class_names = "/".join(
            self._class_by_id[cpk].name
            for cpk in block["class_pks"]
            if cpk in self._class_by_id
        )
        sub_names = "/".join(s.display_label for s in block["subjects"] if s)
        return f"{class_names} {sub_names} ({block['duration']}p)"

    # --------------------------------------------------------------------------
    # Chromosome Construction (DSATUR/MRV + 3-Tier Bottleneck Resolution)
    # --------------------------------------------------------------------------

    def _create_random_chromosome(self) -> Chromosome:
        chrom = Chromosome(self.class_groups, self.periods)
        global_teacher_busy: Dict[str, Set[Any]] = defaultdict(set)
        class_subject_days: Dict[str, Dict[Any, Set[str]]] = defaultdict(
            lambda: defaultdict(set)
        )
        teacher_day_load: Dict[Any, Dict[str, int]] = defaultdict(
            lambda: defaultdict(int)
        )

        # 1. Pre-fill level-scoped ReservedPeriods (`WORSHIP`, `PLC/VLC`, Form 3 `RESEARCH`)
        for cg in self.class_groups:
            c_pk = str(cg.pk)
            for pid, rp in self.reserved_by_class.get(c_pk, {}).items():
                chrom.genes[c_pk][pid] = [
                    {
                        "subject": rp.purpose,
                        "teacher": None,
                        "block_id": "",
                        "duration": 1,
                        "partner_pids": [pid],
                        "is_parallel": False,
                        "joint_group": "",
                        "reserved_label": rp.display_label,
                        "is_fixed": True,
                    }
                ]

        # 2. Build all blocks and schedule with DSATUR + MRV heuristic
        unplaced_blocks = self._build_all_scheduling_blocks()
        self.rng.shuffle(unplaced_blocks)
        morph_attempts: Dict[str, Dict[str, Any]] = {}

        while unplaced_blocks:
            scored: List[
                Tuple[Tuple[int, int, int, int, float], int, List[Tuple[float, str, List[str]]]]
            ] = []
            for idx, blk in enumerate(unplaced_blocks):
                cands = self._candidate_placements_for_block(
                    blk,
                    chrom,
                    global_teacher_busy,
                    class_subject_days,
                    teacher_day_load,
                    enforce_daily_subject_limit=True,
                )
                type_rank = 0 if blk["type"] in ("joint", "parallel") else 1
                dur_rank = 0 if blk["duration"] == 2 else 1
                sat_rank = -blk.get("teacher_saturation", 0)
                scored.append(
                    (
                        (type_rank, dur_rank, len(cands), sat_rank, self.rng.random()),
                        idx,
                        cands,
                    )
                )

            scored.sort(key=lambda item: item[0])
            _, chosen_idx, top_candidates = scored[0]
            block = unplaced_blocks.pop(chosen_idx)

            # Tier 1: Direct conflict-free placement (ranked by advisory preferences & workload balance)
            if top_candidates:
                best_score = top_candidates[0][0]
                best_tier = [
                    c for c in top_candidates if abs(c[0] - best_score) <= 1.5
                ]
                _, chosen_day, chosen_pids = self.rng.choice(best_tier)

                # Log if an advisory teacher preference had to be overridden for this block
                for t in block["teachers"]:
                    if not t:
                        continue
                    pref_set = self.teacher_preferred_periods.get(t.pk)
                    if pref_set and not all(pid in pref_set for pid in chosen_pids):
                        chrom.resolution_log.append(
                            {
                                "action": "advisory_preference_override",
                                "block": self._describe_block(block),
                                "teacher": str(t),
                                "assigned_slot": self._describe_periods(chosen_pids),
                                "reason": "Preferred slot(s) already occupied or would violate 1-session-per-day / break barriers.",
                            }
                        )

                self._commit_block_to_chromosome(
                    chrom,
                    block,
                    chosen_day,
                    chosen_pids,
                    global_teacher_busy,
                    class_subject_days,
                    teacher_day_load,
                )
                continue

            # Tier 2: Kempe-Chain / Block Ejection Relocation
            if self._try_place_block_with_relocation(
                block,
                chrom,
                global_teacher_busy,
                class_subject_days,
                teacher_day_load,
            ):
                continue

            # Tier 3: Adaptive `4: [2, 2] -> [2, 1, 1]*` Double-to-Single Morphing
            morph_group_uid = block.get("morph_group_uid")
            if (
                block["duration"] == 2
                and block.get("can_morph_to_singles")
                and morph_group_uid
                and morph_group_uid not in morph_attempts
            ):
                single_a = copy.copy(block)
                single_a["block_uid"] = self._next_uid()
                single_a["duration"] = 1
                single_a["can_morph_to_singles"] = False

                single_b = copy.copy(block)
                single_b["block_uid"] = self._next_uid()
                single_b["duration"] = 1
                single_b["can_morph_to_singles"] = False

                unplaced_blocks.insert(0, single_b)
                unplaced_blocks.insert(0, single_a)
                morph_attempts[morph_group_uid] = {
                    "block": self._describe_block(block),
                    "reason": (
                        "A four-period subject's [2, 2] pattern was split into "
                        "one double and two singles for placement."
                    ),
                }
                continue

            logger.debug(
                "Could not place block %s (type=%s, duration=%s) in initial chromosome.",
                block["block_uid"],
                block["type"],
                block["duration"],
            )

        for morph_group_uid, attempt in morph_attempts.items():
            group_blocks = [
                info["block"]
                for info in chrom.blocks.values()
                if info["block"].get("morph_group_uid") == morph_group_uid
            ]
            if sorted(block_info["duration"] for block_info in group_blocks) == [1, 1, 2]:
                chrom.resolution_log.append(
                    {
                        "action": "double_to_single_morph",
                        **attempt,
                        "result": "applied",
                    }
                )

        return chrom

    def _try_place_block_with_relocation(
        self,
        block: Dict[str, Any],
        chrom: Chromosome,
        global_teacher_busy: Dict[str, Set[Any]],
        class_subject_days: Dict[str, Dict[Any, Set[str]]],
        teacher_day_load: Dict[Any, Dict[str, int]],
    ) -> bool:
        """
        Relocate blocking non-fixed block(s) in the target class to open a valid
        slot for `block` while strictly preserving double-period contiguity (`block_id`)
        and the 1-session-per-subject-per-day constraint.
        """
        class_pks: List[str] = block["class_pks"]
        teachers: List[UserProfile] = [t for t in block["teachers"] if t]
        subjects: List[Subject] = [s for s in block["subjects"] if s]
        duration: int = block["duration"]

        days = list(self._lesson_periods_by_day.keys())
        self.rng.shuffle(days)

        for day in days:
            if any(
                day in class_subject_days[c_pk][sub.pk]
                for c_pk in class_pks
                for sub in subjects
            ):
                continue

            slot_sequences: List[List[str]] = []
            if duration == 2:
                for p1, p2 in self._double_period_pairs_by_day.get(day, []):
                    slot_sequences.append([str(p1.pk), str(p2.pk)])
            else:
                for p in self._lesson_periods_by_day.get(day, []):
                    slot_sequences.append([str(p.pk)])

            self.rng.shuffle(slot_sequences)

            for pids in slot_sequences:
                impossible = False
                for pid in pids:
                    for c_pk in class_pks:
                        if pid in self.reserved_by_class.get(c_pk, {}):
                            impossible = True
                            break
                    if impossible:
                        break
                    for t in teachers:
                        if t.pk in global_teacher_busy.get(pid, set()):
                            impossible = True
                            break
                    if impossible:
                        break
                if impossible:
                    continue

                blocker_uids: List[str] = []
                for c_pk in class_pks:
                    for pid in pids:
                        entries = chrom.genes.get(c_pk, {}).get(pid, [])
                        for e in entries:
                            if e.get("is_fixed") or not e.get("block_id"):
                                impossible = True
                                break
                            if e["block_id"] not in blocker_uids:
                                blocker_uids.append(e["block_id"])
                        if impossible:
                            break
                    if impossible:
                        break
                if impossible or not blocker_uids:
                    continue

                removed_snapshots: List[Dict[str, Any]] = []
                for b_uid in blocker_uids:
                    snap = self._remove_block_from_chromosome(
                        chrom,
                        b_uid,
                        global_teacher_busy,
                        class_subject_days,
                        teacher_day_load,
                    )
                    if snap:
                        removed_snapshots.append(snap)

                if not self._is_period_available_for_block(
                    block,
                    pids,
                    day,
                    chrom,
                    global_teacher_busy,
                    class_subject_days,
                    enforce_daily_subject_limit=True,
                ):
                    for snap in removed_snapshots:
                        self._commit_block_to_chromosome(
                            chrom,
                            snap["block"],
                            snap["day"],
                            snap["period_ids"],
                            global_teacher_busy,
                            class_subject_days,
                            teacher_day_load,
                        )
                    continue

                self._commit_block_to_chromosome(
                    chrom,
                    block,
                    day,
                    pids,
                    global_teacher_busy,
                    class_subject_days,
                    teacher_day_load,
                )

                relocated_uids: List[str] = []
                relocation_details: List[str] = []
                all_relocated = True
                for snap in removed_snapshots:
                    blocker_block = snap["block"]
                    cands = self._candidate_placements_for_block(
                        blocker_block,
                        chrom,
                        global_teacher_busy,
                        class_subject_days,
                        teacher_day_load,
                        enforce_daily_subject_limit=True,
                    )
                    if cands:
                        _, new_day, new_pids = cands[0]
                        self._commit_block_to_chromosome(
                            chrom,
                            blocker_block,
                            new_day,
                            new_pids,
                            global_teacher_busy,
                            class_subject_days,
                            teacher_day_load,
                        )
                        relocated_uids.append(blocker_block["block_uid"])
                        relocation_details.append(
                            f"Moved {self._describe_block(blocker_block)} from {self._describe_periods(snap['period_ids'])} -> {self._describe_periods(new_pids)}"
                        )
                    else:
                        all_relocated = False
                        break

                if all_relocated:
                    chrom.resolution_log.append(
                        {
                            "action": "block_relocation_repair",
                            "block": self._describe_block(block),
                            "placed_at": self._describe_periods(pids),
                            "details": "; ".join(relocation_details),
                        }
                    )
                    return True

                for r_uid in relocated_uids:
                    self._remove_block_from_chromosome(
                        chrom,
                        r_uid,
                        global_teacher_busy,
                        class_subject_days,
                        teacher_day_load,
                    )
                self._remove_block_from_chromosome(
                    chrom,
                    block["block_uid"],
                    global_teacher_busy,
                    class_subject_days,
                    teacher_day_load,
                )
                for snap in removed_snapshots:
                    self._commit_block_to_chromosome(
                        chrom,
                        snap["block"],
                        snap["day"],
                        snap["period_ids"],
                        global_teacher_busy,
                        class_subject_days,
                        teacher_day_load,
                    )

        return False

    # --------------------------------------------------------------------------
    # Conflict Detection, Advisory Preference Audit & Fitness Calculation
    # --------------------------------------------------------------------------

    def _find_all_conflicts(self, chrom: Chromosome) -> List[Dict[str, Any]]:
        conflicts: List[Dict[str, Any]] = []
        teacher_period_usages: Dict[Tuple[Any, str], List[Tuple[str, Dict[str, Any]]]] = (
            defaultdict(list)
        )
        class_subject_counts: Dict[str, Dict[Any, int]] = defaultdict(
            lambda: defaultdict(int)
        )
        class_subject_day_blocks: Dict[str, Dict[Tuple[Any, str], Set[str]]] = (
            defaultdict(lambda: defaultdict(set))
        )

        for c_pk, period_map in chrom.genes.items():
            for pid, entries in period_map.items():
                if not entries:
                    continue
                period = self._period_by_id.get(pid)
                if not period:
                    continue

                if len(entries) > 1:
                    block_ids = {e.get("block_id") for e in entries}
                    if len(block_ids) > 1 or not all(
                        e.get("is_parallel") for e in entries
                    ):
                        conflicts.append(
                            {
                                "type": "classroom_conflict",
                                "classroom_pk": c_pk,
                                "period_id": pid,
                                "severity": "critical",
                            }
                        )

                for entry in entries:
                    if entry.get("is_fixed"):
                        continue
                    sub = entry.get("subject")
                    teacher = entry.get("teacher")
                    block_id = entry.get("block_id") or pid

                    if teacher:
                        teacher_period_usages[(teacher.pk, pid)].append((c_pk, entry))
                    if sub:
                        class_subject_counts[c_pk][sub.pk] += 1
                        class_subject_day_blocks[c_pk][(sub.pk, period.day)].add(
                            block_id
                        )

        for (t_pk, pid), usages in teacher_period_usages.items():
            if len(usages) <= 1:
                continue
            distinct_blocks = {
                u[1].get("block_id")
                if u[1].get("joint_group")
                else f"{u[0]}:{u[1].get('block_id')}:{getattr(u[1].get('subject'), 'pk', '')}"
                for u in usages
            }
            if len(distinct_blocks) > 1:
                conflicts.append(
                    {
                        "type": "teacher_conflict",
                        "teacher_pk": str(t_pk),
                        "period_id": pid,
                        "locations": [u[0] for u in usages],
                        "severity": "critical",
                    }
                )

        for c_pk, sub_day_map in class_subject_day_blocks.items():
            for (sub_pk, day), block_ids in sub_day_map.items():
                if len(block_ids) > 1:
                    conflicts.append(
                        {
                            "type": "subject_per_day",
                            "classroom_pk": c_pk,
                            "subject_pk": str(sub_pk),
                            "day": day,
                            "sessions": len(block_ids),
                            "severity": "critical",
                        }
                    )

        for b_uid, info in chrom.blocks.items():
            blk = info["block"]
            pids = info["period_ids"]
            if blk["duration"] == 2:
                if len(pids) != 2:
                    conflicts.append(
                        {
                            "type": "broken_double_period",
                            "block_id": b_uid,
                            "severity": "critical",
                        }
                    )
                else:
                    p1 = self._period_by_id.get(pids[0])
                    p2 = self._period_by_id.get(pids[1])
                    if not (
                        p1
                        and p2
                        and p1.day == p2.day
                        and abs(p2.timeslot.order - p1.timeslot.order) == 1
                        and (
                            p1.timeslot.end == p2.timeslot.start
                            or p2.timeslot.end == p1.timeslot.start
                        )
                    ):
                        conflicts.append(
                            {
                                "type": "break_crossing_double",
                                "block_id": b_uid,
                                "severity": "critical",
                            }
                        )

        for cg in self.class_groups:
            c_pk = str(cg.pk)
            seen_subjects: Set[Any] = set()
            for tc in self._classifications_by_class.get(c_pk, []):
                if tc.subject_id in seen_subjects:
                    continue
                seen_subjects.add(tc.subject_id)
                required, _ = self._get_allocation_for(tc.subject, cg)
                actual = class_subject_counts[c_pk].get(tc.subject_id, 0)
                if actual < required:
                    conflicts.append(
                        {
                            "type": "missing_slots",
                            "classroom_pk": c_pk,
                            "subject_pk": str(tc.subject_id),
                            "subject_name": tc.subject.display_label,
                            "required": required,
                            "actual": actual,
                            "severity": "high",
                        }
                    )
                elif actual > required:
                    conflicts.append(
                        {
                            "type": "over_scheduled",
                            "classroom_pk": c_pk,
                            "subject_pk": str(tc.subject_id),
                            "subject_name": tc.subject.display_label,
                            "required": required,
                            "actual": actual,
                            "severity": "critical",
                        }
                    )

        return conflicts

    def _evaluate_preference_satisfaction(
        self, chrom: Chromosome
    ) -> Dict[str, Any]:
        total_evaluated = 0
        total_satisfied = 0
        total_overridden = 0
        per_teacher: Dict[str, Dict[str, Any]] = {}

        teacher_assigned_periods: Dict[Any, Set[str]] = defaultdict(set)
        teacher_names: Dict[Any, str] = {}

        for c_pk, period_map in chrom.genes.items():
            for pid, entries in period_map.items():
                for entry in entries:
                    if entry.get("is_fixed"):
                        continue
                    teacher = entry.get("teacher")
                    if teacher:
                        teacher_assigned_periods[teacher.pk].add(pid)
                        teacher_names[teacher.pk] = str(teacher)

        for teacher_pk, preferred_pids in self.teacher_preferred_periods.items():
            assigned_pids = teacher_assigned_periods.get(teacher_pk, set())
            if not assigned_pids:
                continue
            satisfied = len(assigned_pids & preferred_pids)
            overridden = len(assigned_pids - preferred_pids)
            evaluated = len(assigned_pids)

            total_evaluated += evaluated
            total_satisfied += satisfied
            total_overridden += overridden

            decision = (
                "COMPLETELY_SATISFIED"
                if overridden == 0
                else ("PARTIALLY_SATISFIED" if satisfied > 0 else "OVERRIDDEN_BY_CONSTRAINTS")
            )
            per_teacher[str(teacher_pk)] = {
                "teacher": teacher_names.get(teacher_pk, str(teacher_pk)),
                "assigned_slots": evaluated,
                "satisfied_slots": satisfied,
                "overridden_slots": overridden,
                "satisfaction_rate": round((satisfied / evaluated) * 100, 1) if evaluated else 100.0,
                "system_decision": decision,
            }

        return {
            "preferences_evaluated": total_evaluated,
            "preferences_satisfied": total_satisfied,
            "preferences_overridden": total_overridden,
            "teachers": per_teacher,
        }

    def _calculate_fitness(self, chrom: Chromosome) -> float:
        score = 10000.0
        conflicts = self._find_all_conflicts(chrom)

        for conflict in conflicts:
            ctype = conflict["type"]
            if ctype in (
                "teacher_conflict",
                "classroom_conflict",
                "broken_double_period",
                "break_crossing_double",
            ):
                score -= 3000.0
            elif ctype == "subject_per_day":
                score -= 2000.0
            elif ctype in ("missing_slots", "over_scheduled"):
                diff = abs(conflict.get("required", 1) - conflict.get("actual", 0))
                score -= diff * 600.0

        pref_stats = self._evaluate_preference_satisfaction(chrom)
        satisfied = pref_stats["preferences_satisfied"]
        overridden = pref_stats["preferences_overridden"]
        pref_delta = max(-400.0, min(500.0, (satisfied * 15.0) - (overridden * 10.0)))
        score += pref_delta

        return max(0.0, score)

    # --------------------------------------------------------------------------
    # Block-Aware Mutation & Local Search Optimization
    # --------------------------------------------------------------------------

    def _attempt_block_swap_in_class(
        self, chrom: Chromosome, c_pk: str
    ) -> bool:
        class_blocks = [
            info
            for info in chrom.blocks.values()
            if info["block"]["class_pks"] == [c_pk]
            and info["block"]["type"] == "single"
        ]
        if len(class_blocks) < 2:
            return False

        b1_info, b2_info = self.rng.sample(class_blocks, 2)
        b1, b2 = b1_info["block"], b2_info["block"]
        if b1["duration"] != b2["duration"]:
            return False
        if b1_info["day"] == b2_info["day"]:
            return False
        if b1["subjects"][0].pk == b2["subjects"][0].pk:
            return False

        day1, pids1 = b1_info["day"], list(b1_info["period_ids"])
        day2, pids2 = b2_info["day"], list(b2_info["period_ids"])
        sub1, sub2 = b1["subjects"][0], b2["subjects"][0]
        t1 = b1["teachers"][0] if b1["teachers"] else None
        t2 = b2["teachers"][0] if b2["teachers"] else None

        for p in self._lesson_periods_by_day.get(day2, []):
            pid = str(p.pk)
            if pid in pids2:
                continue
            if any(
                e.get("subject") and e["subject"].pk == sub1.pk
                for e in chrom.genes[c_pk].get(pid, [])
            ):
                return False

        for p in self._lesson_periods_by_day.get(day1, []):
            pid = str(p.pk)
            if pid in pids1:
                continue
            if any(
                e.get("subject") and e["subject"].pk == sub2.pk
                for e in chrom.genes[c_pk].get(pid, [])
            ):
                return False

        for other_cpk, period_map in chrom.genes.items():
            if other_cpk == c_pk:
                continue
            if t1:
                for pid in pids2:
                    if any(
                        e.get("teacher") and e["teacher"].pk == t1.pk
                        for e in period_map.get(pid, [])
                    ):
                        return False
            if t2:
                for pid in pids1:
                    if any(
                        e.get("teacher") and e["teacher"].pk == t2.pk
                        for e in period_map.get(pid, [])
                    ):
                        return False

        for pid in pids1:
            chrom.genes[c_pk].pop(pid, None)
        for pid in pids2:
            chrom.genes[c_pk].pop(pid, None)

        b1_info["day"], b1_info["period_ids"] = day2, pids2
        b2_info["day"], b2_info["period_ids"] = day1, pids1

        for pid in pids2:
            chrom.genes[c_pk][pid] = [
                {
                    "subject": sub1,
                    "teacher": t1,
                    "block_id": b1["block_uid"],
                    "duration": b1["duration"],
                    "partner_pids": pids2,
                    "is_parallel": False,
                    "joint_group": "",
                    "reserved_label": "",
                    "is_fixed": False,
                }
            ]
        for pid in pids1:
            chrom.genes[c_pk][pid] = [
                {
                    "subject": sub2,
                    "teacher": t2,
                    "block_id": b2["block_uid"],
                    "duration": b2["duration"],
                    "partner_pids": pids1,
                    "is_parallel": False,
                    "joint_group": "",
                    "reserved_label": "",
                    "is_fixed": False,
                }
            ]
        return True

    def _attempt_block_move_to_free_slot(
        self, chrom: Chromosome, class_pk: Optional[str] = None
    ) -> bool:
        candidate_uids = [
            uid
            for uid, info in chrom.blocks.items()
            if class_pk is None or class_pk in info["block"]["class_pks"]
        ]
        self.rng.shuffle(candidate_uids)

        for block_uid in candidate_uids:
            trial = chrom.copy()
            placed_info = trial.blocks.get(block_uid)
            if not placed_info:
                continue

            global_teacher_busy: Dict[str, Set[Any]] = defaultdict(set)
            class_subject_days: Dict[str, Dict[Any, Set[str]]] = defaultdict(
                lambda: defaultdict(set)
            )
            teacher_day_load: Dict[Any, Dict[str, int]] = defaultdict(
                lambda: defaultdict(int)
            )
            for c_pk, period_map in trial.genes.items():
                for pid, entries in period_map.items():
                    period = self._period_by_id.get(pid)
                    if period is None:
                        continue
                    for entry in entries:
                        if entry.get("is_fixed"):
                            continue
                        teacher = entry.get("teacher")
                        subject = entry.get("subject")
                        if teacher:
                            global_teacher_busy[pid].add(teacher.pk)
                        if subject:
                            class_subject_days[c_pk][subject.pk].add(period.day)
            for info in trial.blocks.values():
                for teacher in info["block"]["teachers"]:
                    if teacher:
                        teacher_day_load[teacher.pk][info["day"]] += len(
                            info["period_ids"]
                        )

            old_day = placed_info["day"]
            old_period_ids = list(placed_info["period_ids"])
            removed = self._remove_block_from_chromosome(
                trial,
                block_uid,
                global_teacher_busy,
                class_subject_days,
                teacher_day_load,
            )
            if not removed:
                continue

            block = removed["block"]
            candidates = self._candidate_placements_for_block(
                block,
                trial,
                global_teacher_busy,
                class_subject_days,
                teacher_day_load,
            )
            destination = next(
                (
                    (day, period_ids)
                    for _, day, period_ids in candidates
                    if day != old_day or period_ids != old_period_ids
                ),
                None,
            )
            if destination is None:
                continue

            new_day, new_period_ids = destination
            self._commit_block_to_chromosome(
                trial,
                block,
                new_day,
                new_period_ids,
                global_teacher_busy,
                class_subject_days,
                teacher_day_load,
            )
            trial.resolution_log.append(
                {
                    "action": "free_slot_relocation",
                    "block": self._describe_block(block),
                    "from": self._describe_periods(old_period_ids),
                    "to": self._describe_periods(new_period_ids),
                }
            )
            chrom.genes = trial.genes
            chrom.blocks = trial.blocks
            chrom.resolution_log = trial.resolution_log
            return True

        return False

    def _mutate(self, chrom: Chromosome) -> Chromosome:
        if self.rng.random() > self.mutation_rate or not self.class_groups:
            return chrom
        mutated = chrom.copy()
        cg = self.rng.choice(self.class_groups)
        if self.rng.random() < 0.5:
            self._attempt_block_move_to_free_slot(mutated, str(cg.pk))
        else:
            self._attempt_block_swap_in_class(mutated, str(cg.pk))
        return mutated

    def _local_search_preference_optimization(
        self, chrom: Chromosome, iterations: int = 40
    ) -> Chromosome:
        best = chrom.copy()
        best.fitness = self._calculate_fitness(best)

        if not self.class_groups:
            return best

        for _ in range(iterations):
            trial = best.copy()
            cg = self.rng.choice(self.class_groups)
            if self.rng.random() < 0.5:
                changed = self._attempt_block_move_to_free_slot(
                    trial, str(cg.pk)
                )
            else:
                changed = self._attempt_block_swap_in_class(trial, str(cg.pk))
            if changed:
                trial.fitness = self._calculate_fitness(trial)
                if trial.fitness > best.fitness:
                    best = trial

        return best

    # --------------------------------------------------------------------------
    # Main Generation Entry Point
    # --------------------------------------------------------------------------

    def generate(
        self,
        triggered_by: Any = None,
        progress_callback: Optional[Callable[..., None]] = None,
    ) -> Dict[str, Any]:
        _require_academic_features_enabled()
        if self._configuration_errors:
            raise ValidationError(self._configuration_errors)
        if self.timetable.status == TimeTable.Status.ARCHIVED:
            raise ValidationError("Archived timetables cannot be regenerated.")

        with transaction.atomic():
            locked_timetable = TimeTable.objects.select_for_update().get(
                pk=self.timetable.pk
            )
            if locked_timetable.status == TimeTable.Status.GENERATING:
                raise ValidationError("Timetable generation is already in progress.")
            if locked_timetable.status == TimeTable.Status.ARCHIVED:
                raise ValidationError("Archived timetables cannot be regenerated.")
            previous_status = locked_timetable.status
            locked_timetable.status = TimeTable.Status.GENERATING
            locked_timetable.save(update_fields=["status", "updated_at"])
            self.timetable = locked_timetable

        try:
            return self._generate_claimed(
                triggered_by=triggered_by,
                progress_callback=progress_callback,
            )
        finally:
            TimeTable.objects.filter(
                pk=self.timetable.pk,
                status=TimeTable.Status.GENERATING,
            ).update(status=previous_status, updated_at=timezone.now())

    def _generate_claimed(
        self,
        triggered_by: Any = None,
        progress_callback: Optional[Callable[..., None]] = None,
    ) -> Dict[str, Any]:
        start_time = timezone.now()

        if not self.periods:
            if not self.timeslots:
                configure_yearly_bell_schedule(self.timetable)
            else:
                sync_timetable_periods(self.timetable)
            self.timeslots = list(
                TimeSlot.objects.filter(timetable=self.timetable).order_by("order", "start")
            )
            self.periods = list(
                Period.objects.filter(timetable=self.timetable)
                .select_related("timeslot")
                .order_by("day", "timeslot__order")
            )
            self._period_by_id = {str(p.pk): p for p in self.periods}
            self._lesson_periods_by_day = self._group_lesson_periods_by_day()
            self._double_period_pairs_by_day = self._build_double_period_cache()
            self.reserved_by_class = self._load_reserved_periods_by_class()
            self.teacher_preferred_periods = self._load_advisory_teacher_preferences()

        population: List[Chromosome] = []
        for idx in range(self.population_size):
            if progress_callback:
                progress_callback(
                    int(((idx + 1) / self.population_size) * 25),
                    f"Creating initial schedule candidate {idx + 1}/{self.population_size}",
                )
            chrom = self._create_random_chromosome()
            chrom.fitness = self._calculate_fitness(chrom)
            population.append(chrom)
            if (
                not self._find_all_conflicts(chrom)
                and self._evaluate_preference_satisfaction(chrom)["preferences_overridden"] == 0
            ):
                break

        population.sort(key=lambda c: c.fitness, reverse=True)
        best_ever = population[0].copy()

        generations_executed = 0
        for gen in range(self.generations):
            generations_executed = gen + 1
            if progress_callback:
                progress_callback(
                    25 + int(((gen + 1) / self.generations) * 55),
                    f"Optimizing schedule & teacher preferences (Gen {gen + 1}/{self.generations})",
                )

            conflicts_now = self._find_all_conflicts(best_ever)
            pref_now = self._evaluate_preference_satisfaction(best_ever)
            if not conflicts_now and pref_now["preferences_overridden"] == 0:
                break

            next_gen: List[Chromosome] = [
                c.copy() for c in population[: self.elite_size]
            ]
            while len(next_gen) < len(population):
                sample_k = min(3, len(population))
                parent = max(
                    self.rng.sample(population, sample_k), key=lambda c: c.fitness
                )
                child = self._mutate(parent)
                child.fitness = self._calculate_fitness(child)
                next_gen.append(child)

            population = sorted(next_gen, key=lambda c: c.fitness, reverse=True)[
                : len(population)
            ]
            if population[0].fitness > best_ever.fitness:
                best_ever = population[0].copy()

        best_ever = self._local_search_preference_optimization(best_ever)
        best_ever.fitness = self._calculate_fitness(best_ever)

        with transaction.atomic():
            Schedule.objects.filter(timetable=self.timetable).delete()
            schedules_to_create: List[Schedule] = []

            for c_pk, period_map in best_ever.genes.items():
                for pid, entries in period_map.items():
                    for entry in entries:
                        schedules_to_create.append(
                            Schedule(
                                timetable=self.timetable,
                                class_group_id=c_pk,
                                period_id=pid,
                                subject=entry.get("subject"),
                                teacher=entry.get("teacher"),
                                reserved_label=entry.get("reserved_label", ""),
                                block_id=entry.get("block_id", ""),
                                is_parallel=bool(entry.get("is_parallel", False)),
                                joint_group=entry.get("joint_group", ""),
                            )
                        )

            if schedules_to_create:
                Schedule.objects.bulk_create(schedules_to_create)

        final_conflicts = self._find_all_conflicts(best_ever)
        critical_conflicts = [
            c for c in final_conflicts if c.get("severity") == "critical"
        ]
        high_conflicts = [
            c for c in final_conflicts if c.get("severity") == "high"
        ]
        pref_report = self._evaluate_preference_satisfaction(best_ever)
        summary = self._build_satisfaction_summary(best_ever)
        summary["resolution_log"] = best_ever.resolution_log

        is_success = len(critical_conflicts) == 0 and len(high_conflicts) == 0
        report_status = (
            TimetableGenerationReport.Status.SUCCESS
            if is_success
            else (
                TimetableGenerationReport.Status.PARTIAL
                if len(critical_conflicts) == 0
                else TimetableGenerationReport.Status.FAILED
            )
        )

        end_time = timezone.now()
        duration_secs = max(0, int((end_time - start_time).total_seconds()))

        repairs_count = sum(
            1
            for item in best_ever.resolution_log
            if item.get("action")
            in (
                "block_relocation_repair",
                "double_to_single_morph",
                "free_slot_relocation",
            )
        )

        report = TimetableGenerationReport.objects.create(
            academic_year=self.academic_year,
            timetable=self.timetable,
            triggered_by=(
                triggered_by
                if triggered_by and getattr(triggered_by, "is_authenticated", False)
                else None
            ),
            status=report_status,
            fitness_score=best_ever.fitness,
            critical_conflicts=len(critical_conflicts),
            high_severity_issues=len(high_conflicts),
            repairs_applied=repairs_count,
            generations_run=generations_executed,
            preferences_evaluated=pref_report["preferences_evaluated"],
            preferences_satisfied=pref_report["preferences_satisfied"],
            preferences_overridden=pref_report["preferences_overridden"],
            summary_json=summary,
            conflicts_json=final_conflicts,
            preference_report_json=pref_report,
            started_at=start_time,
            completed_at=end_time,
            duration_seconds=duration_secs,
        )

        self.timetable.status = (
            TimeTable.Status.PUBLISHED if is_success else TimeTable.Status.DRAFT
        )
        self.timetable.last_generated_at = end_time
        self.timetable.save(
            update_fields=["status", "last_generated_at", "updated_at"]
        )

        return {
            "success": is_success,
            "report_id": str(report.pk),
            "status": report_status,
            "summary": summary,
            "preferences": pref_report,
            "resolution_log": best_ever.resolution_log,
            "conflicts": final_conflicts,
            "stats": {
                "fitness": best_ever.fitness,
                "generations": generations_executed,
                "repairs_applied": repairs_count,
                "remaining_conflicts": len(critical_conflicts),
                "high_severity_issues": len(high_conflicts),
                "preferences_evaluated": pref_report["preferences_evaluated"],
                "preferences_satisfied": pref_report["preferences_satisfied"],
                "preferences_overridden": pref_report["preferences_overridden"],
            },
        }

    def _build_satisfaction_summary(self, chrom: Chromosome) -> Dict[str, Any]:
        summary: Dict[str, Any] = {}
        for cg in self.class_groups:
            c_pk = str(cg.pk)
            counts: Dict[str, int] = defaultdict(int)
            block_patterns: Dict[str, List[int]] = defaultdict(list)

            for entries in chrom.genes.get(c_pk, {}).values():
                for e in entries:
                    if not e.get("is_fixed") and e.get("subject"):
                        counts[e["subject"].display_label] += 1

            for info in chrom.blocks.values():
                blk = info["block"]
                if c_pk in blk["class_pks"]:
                    for sub in blk["subjects"]:
                        block_patterns[sub.display_label].append(blk["duration"])

            subjects_summary: Dict[str, Dict[str, Any]] = {}
            for tc in self._classifications_by_class.get(c_pk, []):
                label = tc.subject.display_label
                req, _ = self._get_allocation_for(tc.subject, cg)
                subjects_summary[label] = {
                    "req": req,
                    "got": counts.get(label, 0),
                    "blocks": block_patterns.get(label, []),
                }
            summary[cg.name] = {"subjects": subjects_summary}
        return summary


TimetableGenerator = GeneticTimetableGeneratorV2


# ==============================================================================
# 6. MATRIX BUILDERS FOR CLASS & TEACHER TIMETABLE VIEWS / PRINT LAYOUTS
# ==============================================================================


def build_classroom_timetable_matrix(
    timetable: TimeTable,
    class_group: ClassGroup,
    *,
    timeslots: Optional[Sequence[TimeSlot]] = None,
    schedules: Optional[Sequence[Schedule]] = None,
) -> Dict[str, Any]:
    timeslots = (
        list(timeslots)
        if timeslots is not None
        else list(TimeSlot.objects.filter(timetable=timetable).order_by("order", "start"))
    )
    schedules = (
        list(schedules)
        if schedules is not None
        else list(
            Schedule.objects.filter(timetable=timetable, class_group=class_group)
            .select_related("period", "period__timeslot", "subject", "teacher__user")
            .order_by("period__day", "period__timeslot__order", "subject__name")
        )
    )

    by_day_slot: Dict[Tuple[str, Any], List[Schedule]] = defaultdict(list)
    for sch in schedules:
        by_day_slot[(sch.period.day, sch.period.timeslot_id)].append(sch)

    days = [choice for choice in Period.Day.choices]
    rows: List[Dict[str, Any]] = []

    for day_code, day_label in days:
        cells: List[Dict[str, Any]] = []
        idx = 0
        while idx < len(timeslots):
            slot = timeslots[idx]
            if slot.type == TimeSlot.SlotType.BREAK:
                cells.append(
                    {
                        "type": "break",
                        "label": slot.label or "BREAK",
                        "timeslot": slot,
                        "colspan": 1,
                        "entries": [],
                    }
                )
                idx += 1
                continue

            if slot.type == TimeSlot.SlotType.PREP:
                cells.append(
                    {
                        "type": "prep",
                        "label": slot.label or "PREP",
                        "timeslot": slot,
                        "colspan": 1,
                        "entries": [],
                    }
                )
                idx += 1
                continue

            entries = by_day_slot.get((day_code, slot.pk), [])
            colspan = 1

            if entries and idx + 1 < len(timeslots):
                next_slot = timeslots[idx + 1]
                if next_slot.type == TimeSlot.SlotType.LESSON:
                    next_entries = by_day_slot.get((day_code, next_slot.pk), [])
                    curr_blocks = {e.block_id for e in entries if e.block_id}
                    next_blocks = {e.block_id for e in next_entries if e.block_id}
                    same_reserved = (
                        len(entries) == 1
                        and len(next_entries) == 1
                        and entries[0].reserved_label
                        and entries[0].reserved_label == next_entries[0].reserved_label
                    )
                    if (curr_blocks and curr_blocks == next_blocks) or same_reserved:
                        colspan = 2

            cells.append(
                {
                    "type": "lesson",
                    "timeslot": slot,
                    "colspan": colspan,
                    "is_parallel": len(entries) > 1 or any(e.is_parallel for e in entries),
                    "is_reserved": any(bool(e.reserved_label) for e in entries),
                    "entries": entries,
                }
            )
            idx += colspan

        rows.append(
            {
                "day_code": day_code,
                "day_label": day_label,
                "cells": cells,
            }
        )

    return {
        "timetable": timetable,
        "class_group": class_group,
        "timeslots": timeslots,
        "rows": rows,
    }


def build_teacher_timetable_matrix(
    timetable: TimeTable,
    teacher: UserProfile,
    *,
    timeslots: Optional[Sequence[TimeSlot]] = None,
    schedules: Optional[Sequence[Schedule]] = None,
) -> Dict[str, Any]:
    timeslots = (
        list(timeslots)
        if timeslots is not None
        else list(TimeSlot.objects.filter(timetable=timetable).order_by("order", "start"))
    )
    schedules = (
        list(schedules)
        if schedules is not None
        else list(
            Schedule.objects.filter(timetable=timetable, teacher=teacher)
            .select_related("period", "period__timeslot", "subject", "class_group")
            .order_by("period__day", "period__timeslot__order", "class_group__name")
        )
    )

    by_day_slot: Dict[Tuple[str, Any], List[Schedule]] = defaultdict(list)
    for sch in schedules:
        by_day_slot[(sch.period.day, sch.period.timeslot_id)].append(sch)

    days = [choice for choice in Period.Day.choices]
    rows: List[Dict[str, Any]] = []

    for day_code, day_label in days:
        cells: List[Dict[str, Any]] = []
        idx = 0
        while idx < len(timeslots):
            slot = timeslots[idx]
            if slot.type in (TimeSlot.SlotType.BREAK, TimeSlot.SlotType.PREP):
                cells.append(
                    {
                        "type": "break" if slot.type == TimeSlot.SlotType.BREAK else "prep",
                        "label": slot.label,
                        "timeslot": slot,
                        "colspan": 1,
                        "class_label": "",
                        "subject_label": "",
                        "entries": [],
                    }
                )
                idx += 1
                continue

            entries = by_day_slot.get((day_code, slot.pk), [])
            colspan = 1
            if entries and idx + 1 < len(timeslots):
                next_slot = timeslots[idx + 1]
                if next_slot.type == TimeSlot.SlotType.LESSON:
                    next_entries = by_day_slot.get((day_code, next_slot.pk), [])
                    curr_blocks = {e.block_id for e in entries if e.block_id}
                    next_blocks = {e.block_id for e in next_entries if e.block_id}
                    if curr_blocks and curr_blocks == next_blocks:
                        colspan = 2

            class_names = list(
                dict.fromkeys(e.class_group.name for e in entries if e.class_group)
            )
            subject_names = list(
                dict.fromkeys(
                    e.subject.display_label for e in entries if e.subject
                )
            )

            cells.append(
                {
                    "type": "lesson",
                    "timeslot": slot,
                    "colspan": colspan,
                    "class_label": "/".join(class_names),
                    "subject_label": "/".join(subject_names),
                    "is_joint": len(class_names) > 1,
                    "entries": entries,
                }
            )
            idx += colspan

        rows.append(
            {
                "day_code": day_code,
                "day_label": day_label,
                "cells": cells,
            }
        )

    return {
        "timetable": timetable,
        "teacher": teacher,
        "timeslots": timeslots,
        "rows": rows,
    }


def update_timetable_slot(
    timetable: Optional[TimeTable],
    class_group: ClassGroup,
    period: Optional[Period],
    *,
    clear: bool = False,
    subject: Optional[Subject] = None,
    teacher: Optional[UserProfile] = None,
) -> Dict[str, str]:
    """
    Validate and apply a manual slot assignment or clear operation on a classroom timetable.

    Enforces:
    - Rejects `ARCHIVED` and in-flight `GENERATING` timetables.
    - Restricts edits strictly to `TimeSlot.SlotType.LESSON` periods (never `BREAK` or `PREP`).
    - Protects `ReservedPeriod` cells (Worship, Assembly, PLC) from accidental overwrite/deletion.
    - Validates `teacher` against `get_teaching_eligible_profiles_queryset()` and `subject`
      against `class_group.programme` when programme restrictions are configured.
    - Allows teacher co-scheduling across classes only when an active `joint_group` links them.
    - Detaches `block_id` on double-period partner cells so clearing/replacing one half never
      leaves an orphaned half-double block.
    """
    _require_academic_features_enabled()
    if not timetable:
        return {
            "level": "error",
            "message": "No active timetable found for the selected academic year.",
        }
    if timetable.status == TimeTable.Status.ARCHIVED:
        return {
            "level": "error",
            "message": "Archived timetables are read-only and cannot be modified.",
        }
    if timetable.status == TimeTable.Status.GENERATING:
        return {
            "level": "error",
            "message": "Timetable generation is currently in progress. Wait for it to finish before editing slots.",
        }
    if not period or period.timetable_id != timetable.pk:
        return {
            "level": "error",
            "message": "Please select a valid timetable period.",
        }
    if period.timeslot.type != TimeSlot.SlotType.LESSON:
        return {
            "level": "error",
            "message": f"Lessons cannot be placed or cleared on {period.timeslot.get_type_display()} slots.",
        }

    matching_reserved = [
        rp
        for rp in ReservedPeriod.objects.filter(
            timetable=timetable,
            day=period.day,
            timeslot_id=period.timeslot_id,
        )
        if rp.matches_class_group(class_group)
    ]
    if matching_reserved:
        rp_name = matching_reserved[0].name
        return {
            "level": "error",
            "message": (
                f"{period.get_day_display()} {period.timeslot.label} is reserved for '{rp_name}'. "
                "Update Bell Schedule & Reserved Periods to change reserved events."
            ),
        }

    def _clear_existing_cell_entries() -> None:
        existing_entries = list(
            Schedule.objects.select_for_update().filter(
                timetable=timetable,
                class_group=class_group,
                period=period,
            )
        )
        block_ids = {entry.block_id for entry in existing_entries if entry.block_id}
        if block_ids:
            Schedule.objects.filter(
                timetable=timetable,
                class_group=class_group,
                block_id__in=block_ids,
            ).exclude(period=period).update(block_id="")
        if existing_entries:
            Schedule.objects.filter(
                pk__in=[entry.pk for entry in existing_entries]
            ).delete()

    if clear:
        with transaction.atomic():
            _clear_existing_cell_entries()
        return {
            "level": "success",
            "message": f"Cleared {period.get_day_display()} {period.timeslot.label}.",
        }

    if not subject:
        return {
            "level": "error",
            "message": "Please select a subject to assign, or click Clear.",
        }

    if (
        class_group.programme_id
        and subject.programmes.exists()
        and not subject.programmes.filter(pk=class_group.programme_id).exists()
    ):
        return {
            "level": "error",
            "message": (
                f"Subject '{subject.display_label}' is not offered under "
                f"{class_group.programme.name}."
            ),
        }

    joint_tag = ""
    if teacher is not None:
        from core.permissions import get_teaching_eligible_profiles_queryset

        if not get_teaching_eligible_profiles_queryset().filter(pk=teacher.pk).exists():
            return {
                "level": "error",
                "message": "Selected staff member is not an active classroom teacher.",
            }
        own_tc = TeacherClassification.objects.filter(
            academic_year=timetable.academic_year,
            class_group=class_group,
            subject=subject,
            teacher=teacher,
        ).first()
        joint_tag = (own_tc.joint_group or "").strip() if own_tc else ""

        other_schedules = list(
            Schedule.objects.filter(
                timetable=timetable,
                period=period,
                teacher=teacher,
            )
            .exclude(class_group=class_group)
            .select_related("class_group", "subject")
        )
        if other_schedules:
            allowed_joint = False
            if joint_tag:
                partner_class_ids = {s.class_group_id for s in other_schedules}
                same_subject = all(s.subject_id == subject.pk for s in other_schedules)
                matching_partner_count = TeacherClassification.objects.filter(
                    academic_year=timetable.academic_year,
                    class_group_id__in=partner_class_ids,
                    subject=subject,
                    teacher=teacher,
                    joint_group=joint_tag,
                ).count()
                allowed_joint = same_subject and matching_partner_count == len(
                    partner_class_ids
                )
            if not allowed_joint:
                conflict_cls = other_schedules[0]
                return {
                    "level": "error",
                    "message": (
                        f"Teacher clash: {teacher} is already teaching "
                        f"{conflict_cls.class_group.name} in that period."
                    ),
                }

    with transaction.atomic():
        _clear_existing_cell_entries()
        Schedule.objects.create(
            timetable=timetable,
            class_group=class_group,
            period=period,
            subject=subject,
            teacher=teacher,
            joint_group=joint_tag,
        )

    return {
        "level": "success",
        "message": (
            f"Assigned {subject.display_label} to {class_group.name} "
            f"({period.get_day_display()} {period.timeslot.label})."
        ),
    }
