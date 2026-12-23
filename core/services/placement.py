"""Boarding room and bunk-bed placement services.

Encapsulates transactional bulk room assignment and room bunk-bed allocation
while enforcing house jurisdiction, dormitory gender alignment, dormitory/room
capacity limits, and double-decker bunk slot uniqueness.
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Dict, Iterable, List, Optional, Set, Tuple

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import (
    DORMITORY_GENDER_BY_STUDENT_GENDER,
    SECONDARY_SCHOOL_LEVELS,
    AuditEvent,
    Dormitory,
    DormitoryCapacityException,
    DormitoryRoom,
    House,
    Student,
)
from core.services.occupancy import (
    ACTIVE_ENROLLMENT_STATUSES,
    active_boarders,
    format_bed_label,
)
from core.services.school_levels import class_cohort


def _placement_snapshot(student: Student) -> Dict[str, object]:
    return {
        "house": student.house.name if student.house_id and student.house else None,
        "dormitory": (
            student.dormitory.name
            if student.dormitory_id and student.dormitory
            else None
        ),
        "room": student.room.name if student.room_id and student.room else None,
        "bed_number": student.bed_number,
        "bed_label": student.bed_label or None,
    }


def record_placement_audit(
    student: Student,
    *,
    actor=None,
    before: Dict[str, object],
    summary: str,
) -> Optional[AuditEvent]:
    """Record a boarding placement change in ``AuditEvent`` without schema changes."""
    after = _placement_snapshot(student)
    if before == after:
        return None
    return AuditEvent.objects.create(
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        action=AuditEvent.Action.ADMIN_EDIT,
        target_type="StudentPlacement",
        target_id=str(student.pk),
        summary=summary[:255],
        before=before,
        after=after,
    )


def _authorized_dormitory_capacity(dormitory: Dormitory) -> int:
    """Return normal dormitory capacity plus any active time-bound exceptions."""
    now = timezone.now()
    exception_places = sum(
        DormitoryCapacityException.objects.filter(
            dormitory_id=dormitory.pk,
            cancelled_at__isnull=True,
            starts_at__lte=now,
            ends_at__gte=now,
        ).values_list("additional_capacity", flat=True)
    )
    return dormitory.capacity + exception_places


def student_form_key(student: Student) -> str:
    """Return the form bucket ('form3', 'form2', or 'form1') for placement.

    SHS and SHTS students share a bucket by year. Everyone else uses form 1.
    """
    cohort = class_cohort(student.class_group)
    if cohort is not None and cohort.school_level in SECONDARY_SCHOOL_LEVELS:
        return f"form{cohort.grade}"
    return "form1"


def get_room_form_counts(
    room: DormitoryRoom,
    *,
    exclude_student_ids: Iterable[object] = (),
) -> Dict[str, int]:
    """Return current active boarder counts in ``room`` grouped by Form level."""
    counts = {"form3": 0, "form2": 0, "form1": 0, "total": 0}
    qs = active_boarders().select_related("class_group").filter(room_id=room.pk)
    excluded = list(exclude_student_ids)
    if excluded:
        qs = qs.exclude(pk__in=excluded)
    for occupant in qs:
        key = student_form_key(occupant)
        counts[key] += 1
        counts["total"] += 1
    return counts


def _interleave_by_programme(students: List[Student]) -> List[Student]:
    """Order students round-robin across programmes so rooms remain academically mixed."""
    if len(students) <= 1:
        return list(students)
    buckets: Dict[str, deque] = defaultdict(deque)
    for s in sorted(
        students,
        key=lambda item: (
            item.programme.name if item.programme_id and item.programme else "",
            item.full_name or "",
            item.admission_no or "",
        ),
    ):
        prog_key = str(s.programme_id or "none")
        buckets[prog_key].append(s)

    ordered: List[Student] = []
    keys = list(buckets.keys())
    while keys:
        next_keys: List[str] = []
        for k in keys:
            q = buckets[k]
            if q:
                ordered.append(q.popleft())
                if q:
                    next_keys.append(k)
        keys = next_keys
    return ordered


def _effective_room_targets(
    q3: int, q2: int, q1: int, room_capacity: int
) -> Tuple[int, int, int]:
    """Return per-form room targets, proportionally scaled if room_capacity < q3+q2+q1."""
    q3 = max(int(q3 or 0), 0)
    q2 = max(int(q2 or 0), 0)
    q1 = max(int(q1 or 0), 0)
    cap = max(int(room_capacity or 0), 0)
    total_q = q3 + q2 + q1
    if cap == 0 or total_q == 0:
        return (0, 0, 0)
    if total_q <= cap:
        return (q3, q2, q1)

    raw = [(q3 * cap) / total_q, (q2 * cap) / total_q, (q1 * cap) / total_q]
    floors = [int(x) for x in raw]
    remainder = cap - sum(floors)
    remainders = sorted(
        range(3),
        key=lambda idx: (raw[idx] - floors[idx], [q3, q2, q1][idx]),
        reverse=True,
    )
    for idx in remainders[:remainder]:
        floors[idx] += 1
    return (floors[0], floors[1], floors[2])


def choose_bunk_slots_for_room(
    room_capacity: int,
    occupied_slots: Set[int],
    students_to_bed: List[Student],
    *,
    strategy: str = Dormitory.BunkPairingStrategy.SENIOR_LOWER,
) -> Dict[str, int]:
    """Choose vacant 1-based bed slot numbers for ``students_to_bed``.

    When ``strategy == SENIOR_LOWER``, Form 3/Form 2 seniors are placed onto
    Lower bunk slots (even numbers + odd single boundary slot) first, while
    Form 1 juniors are placed onto Upper bunk slots (odd numbers) first.
    Otherwise slots are assigned sequentially.
    """
    capacity = max(int(room_capacity or 0), 0)
    free_slots = [
        slot for slot in range(1, capacity + 1) if slot not in occupied_slots
    ]
    if not students_to_bed or not free_slots:
        return {}

    if strategy == Dormitory.BunkPairingStrategy.SEQUENTIAL:
        return {
            str(student.pk): slot
            for student, slot in zip(students_to_bed, free_slots)
        }

    lower_slots = deque(
        s
        for s in free_slots
        if (s % 2 == 0) or (capacity % 2 != 0 and s == capacity)
    )
    upper_slots = deque(s for s in free_slots if s not in set(lower_slots))

    seniors = [
        s for s in students_to_bed if student_form_key(s) in ("form3", "form2")
    ]
    seniors.sort(
        key=lambda s: (
            0 if student_form_key(s) == "form3" else 1,
            s.full_name or "",
            s.admission_no or "",
        )
    )
    juniors = [s for s in students_to_bed if student_form_key(s) == "form1"]

    assignments: Dict[str, int] = {}
    unassigned_seniors: List[Student] = []
    for s in seniors:
        if lower_slots:
            assignments[str(s.pk)] = lower_slots.popleft()
        else:
            unassigned_seniors.append(s)

    unassigned_juniors: List[Student] = []
    for s in juniors:
        if upper_slots:
            assignments[str(s.pk)] = upper_slots.popleft()
        else:
            unassigned_juniors.append(s)

    remaining_slots = sorted(list(lower_slots) + list(upper_slots))
    for s, slot in zip(unassigned_seniors + unassigned_juniors, remaining_slots):
        assignments[str(s.pk)] = slot

    return assignments


def assign_students_to_room(
    students: Iterable[Student],
    room: DormitoryRoom,
    *,
    house: Optional[House] = None,
    clear_existing_beds: bool = True,
    enforce_form_quotas: bool = False,
    actor=None,
) -> List[Student]:
    """Assign multiple boarding students in the same house to a dormitory room.

    Args:
        students: Iterable of Student instances to place in ``room``.
        room: Target ``DormitoryRoom`` instance.
        house: Expected ``House`` jurisdiction. Defaults to ``room.dormitory.house``.
        clear_existing_beds: When moving to a different room, clears ``bed_number``
            so beds can be allocated individually or dually afterward. Students
            already in ``room`` retain their current ``bed_number`` unless
            ``clear_existing_beds`` is True and they are being reset.

    Returns:
        List of updated ``Student`` records.

    Raises:
        ValidationError: If any student is ineligible, genders mismatch, or
            dormitory/room capacity would be exceeded. All-or-nothing.
    """
    student_list = list(students)
    if not student_list:
        raise ValidationError("Select at least one boarding student to assign to a room.")

    if room is None or room.dormitory_id is None:
        raise ValidationError("Select a valid dormitory room.")

    target_house = house or room.dormitory.house
    if room.dormitory.house_id != target_house.pk:
        raise ValidationError(
            f"Room '{room.name}' does not belong to {target_house.name}."
        )

    with transaction.atomic():
        locked_room = (
            DormitoryRoom.objects.select_for_update()
            .select_related("dormitory", "dormitory__house")
            .get(pk=room.pk)
        )
        locked_dormitory = Dormitory.objects.select_for_update().get(
            pk=locked_room.dormitory_id
        )
        now = timezone.now()
        list(
            DormitoryCapacityException.objects.select_for_update().filter(
                dormitory_id=locked_dormitory.pk,
                cancelled_at__isnull=True,
                starts_at__lte=now,
                ends_at__gte=now,
            )
        )

        student_ids = [s.pk for s in student_list]
        locked_students = list(
            Student.objects.select_for_update(of=("self",))
            .select_related("house", "dormitory", "room", "class_group")
            .filter(pk__in=student_ids)
            .order_by("full_name", "admission_no")
        )
        if len(locked_students) != len(set(student_ids)):
            raise ValidationError("One or more selected students could not be found.")

        invalid_names: List[str] = []
        gender_mismatch_names: List[str] = []
        for student in locked_students:
            if (
                student.residency != Student.ResidencyStatus.BOARDING
                or student.status not in ACTIVE_ENROLLMENT_STATUSES
                or student.house_id != target_house.pk
            ):
                invalid_names.append(student.full_name)
                continue
            expected_dorm_gender = DORMITORY_GENDER_BY_STUDENT_GENDER.get(student.gender)
            if locked_dormitory.gender != expected_dorm_gender:
                gender_mismatch_names.append(
                    f"{student.full_name} ({student.get_gender_display()})"
                )

        if invalid_names:
            raise ValidationError(
                "Only active boarding students in this house can be assigned: "
                + ", ".join(invalid_names)
                + "."
            )
        if gender_mismatch_names:
            raise ValidationError(
                f"Gender mismatch for {locked_dormitory.name} "
                f"({locked_dormitory.get_gender_display()}): "
                + ", ".join(gender_mismatch_names)
                + "."
            )

        # Check room capacity excluding students already in this room
        existing_in_room = (
            active_boarders()
            .filter(room_id=locked_room.pk)
            .exclude(pk__in=student_ids)
            .count()
        )
        available_room_places = max(locked_room.capacity - existing_in_room, 0)
        if len(locked_students) > available_room_places:
            raise ValidationError(
                f"{locked_room.name} has {available_room_places} free place(s) "
                f"(capacity {locked_room.capacity}), but {len(locked_students)} "
                f"student(s) were selected."
            )

        # Check dormitory capacity excluding students already in this dormitory
        existing_in_dorm = (
            active_boarders()
            .filter(dormitory_id=locked_dormitory.pk)
            .exclude(pk__in=student_ids)
            .count()
        )
        authorized_dorm_capacity = _authorized_dormitory_capacity(locked_dormitory)
        available_dorm_places = max(authorized_dorm_capacity - existing_in_dorm, 0)
        if len(locked_students) > available_dorm_places:
            raise ValidationError(
                f"{locked_dormitory.name} has {available_dorm_places} free dormitory "
                f"place(s) remaining, but {len(locked_students)} student(s) were selected."
            )

        if enforce_form_quotas:
            existing_counts = get_room_form_counts(
                locked_room, exclude_student_ids=student_ids
            )
            batch_counts = {"form3": 0, "form2": 0, "form1": 0}
            for student in locked_students:
                batch_counts[student_form_key(student)] += 1
            t3, t2, t1 = _effective_room_targets(
                locked_dormitory.form3_per_room,
                locked_dormitory.form2_per_room,
                locked_dormitory.form1_per_room,
                locked_room.capacity,
            )
            quota_limits = (
                ("form3", "Form 3", t3),
                ("form2", "Form 2", t2),
                ("form1", "Form 1", t1),
            )
            for key, label, limit in quota_limits:
                projected = existing_counts[key] + batch_counts[key]
                if projected > limit:
                    raise ValidationError(
                        f"{locked_room.name} allows up to {limit} {label} student(s) "
                        f"under its form-mix quota, which would be exceeded ({projected})."
                    )

        for student in locked_students:
            before = _placement_snapshot(student)
            moving_room = student.room_id != locked_room.pk
            student.dormitory = locked_dormitory
            student.room = locked_room
            if moving_room or clear_existing_beds:
                if moving_room:
                    student.bed_number = None
            student.full_clean()
            student.save()
            record_placement_audit(
                student,
                actor=actor,
                before=before,
                summary=f"Bulk room assignment for {student.full_name} to {locked_dormitory.name} / {locked_room.name}",
            )

        return locked_students


def allocate_room_beds(
    room: DormitoryRoom,
    bed_assignments: Dict[str, Optional[int]],
    *,
    house: Optional[House] = None,
    actor=None,
) -> List[Student]:
    """Allocate or update bunk bed slot numbers for boarders in ``room``.

    Supports individual bed assignment, dual bunk pairing (Upper + Lower slots of
    the same double-decker bed), and clearing a bed slot (``None``).

    Args:
        room: Target ``DormitoryRoom``.
        bed_assignments: Mapping of ``student_pk`` (str or UUID) to 1-based
            ``bed_number`` (or ``None`` to leave awaiting bed).
        house: Optional house scope check.

    Returns:
        List of updated ``Student`` instances.

    Raises:
        ValidationError: On out-of-range bed numbers, duplicate bed assignments,
            or collisions with existing room occupants.
    """
    if room is None:
        raise ValidationError("Select a valid room.")

    target_house = house or room.dormitory.house
    if room.dormitory.house_id != target_house.pk:
        raise ValidationError(
            f"Room '{room.name}' does not belong to {target_house.name}."
        )

    normalized: Dict[str, Optional[int]] = {}
    for raw_student_id, raw_bed in (bed_assignments or {}).items():
        key = str(raw_student_id).strip()
        if not key:
            continue
        if raw_bed in (None, "", 0, "0"):
            normalized[key] = None
        else:
            try:
                bed_num = int(raw_bed)
            except (TypeError, ValueError):
                raise ValidationError(f"Invalid bed number '{raw_bed}'.")
            if bed_num < 1 or bed_num > room.capacity:
                raise ValidationError(
                    f"Bed slot {bed_num} is outside {room.name}'s capacity (1–{room.capacity})."
                )
            normalized[key] = bed_num

    if not normalized:
        raise ValidationError("No bed assignments were provided.")

    # Check duplicates within the submitted batch
    chosen_beds: Dict[int, str] = {}
    for student_key, bed_num in normalized.items():
        if bed_num is None:
            continue
        if bed_num in chosen_beds:
            label = format_bed_label(bed_num, room.capacity, include_slot=True)
            raise ValidationError(
                f"{label} was selected for more than one student in the same submission."
            )
        chosen_beds[bed_num] = student_key

    with transaction.atomic():
        locked_room = (
            DormitoryRoom.objects.select_for_update()
            .select_related("dormitory", "dormitory__house")
            .get(pk=room.pk)
        )
        room_boarders = list(
            active_boarders()
            .select_for_update(of=("self",))
            .select_related("house", "dormitory", "room")
            .filter(room_id=locked_room.pk, house_id=target_house.pk)
            .order_by("full_name", "admission_no")
        )
        boarder_by_id = {str(s.pk): s for s in room_boarders}

        unknown_ids = [sid for sid in normalized if sid not in boarder_by_id]
        if unknown_ids:
            raise ValidationError(
                "All students being allocated a bed must already be assigned to this room."
            )

        # Check collisions against room boarders not in normalized dict
        untouched_occupied = {
            s.bed_number: s
            for s in room_boarders
            if str(s.pk) not in normalized and s.bed_number is not None
        }
        for student_key, bed_num in normalized.items():
            if bed_num is not None and bed_num in untouched_occupied:
                occupant = untouched_occupied[bed_num]
                label = format_bed_label(bed_num, locked_room.capacity, include_slot=True)
                raise ValidationError(
                    f"{label} is already occupied by {occupant.full_name}."
                )

        # Two-phase update: clear beds first for any students changing slots so
        # swapping bunks between two students in the same room never hits the
        # unique_active_boarder_bed constraint mid-loop.
        to_update: List[Student] = []
        for student_key, new_bed in normalized.items():
            student = boarder_by_id[student_key]
            if student.bed_number != new_bed:
                to_update.append(student)

        if not to_update:
            return room_boarders

        before_by_id = {
            str(student.pk): _placement_snapshot(student) for student in to_update
        }
        try:
            for student in to_update:
                if student.bed_number is not None:
                    Student.objects.filter(pk=student.pk).update(bed_number=None)
                    student.bed_number = None

            for student in to_update:
                student.bed_number = normalized[str(student.pk)]
                student.full_clean()
                student.save()
                record_placement_audit(
                    student,
                    actor=actor,
                    before=before_by_id[str(student.pk)],
                    summary=(
                        f"Bed allocation for {student.full_name} in {locked_room.name}: "
                        f"{student.bed_label or 'unassigned'}"
                    ),
                )
        except IntegrityError as exc:
            raise ValidationError(
                "One of the selected beds was just assigned to another boarder. Please review and try again."
            ) from exc

        return room_boarders


def build_room_bunk_layout(
    room: DormitoryRoom,
    occupants: Optional[Dict[int, Student]] = None,
) -> List[Dict[str, object]]:
    """Build a structured list of double-decker bunks for ``room``.

    Each bunk item represents a physical bed unit (Bed 1, Bed 2, ...) with its
    ``upper`` slot (odd number) and ``lower`` slot (even number, or ``None`` when
    the room capacity is odd and the final unit is a single bed).
    """
    if occupants is None:
        occupants = {
            s.bed_number: s
            for s in active_boarders()
            .select_related("class_group", "programme")
            .filter(room=room, bed_number__isnull=False)
        }
    bunks: List[Dict[str, object]] = []
    capacity = room.capacity or 0
    for start_slot in range(1, capacity + 1, 2):
        bunk_number = (start_slot + 1) // 2
        is_single = capacity % 2 != 0 and start_slot == capacity
        upper_slot = {
            "slot_number": start_slot,
            "position": "Single" if is_single else "Upper",
            "label": format_bed_label(start_slot, capacity, include_slot=True),
            "short_label": format_bed_label(start_slot, capacity, include_slot=False),
            "occupant": occupants.get(start_slot),
        }
        lower_slot = None
        if not is_single and (start_slot + 1) <= capacity:
            even_slot = start_slot + 1
            lower_slot = {
                "slot_number": even_slot,
                "position": "Lower",
                "label": format_bed_label(even_slot, capacity, include_slot=True),
                "short_label": format_bed_label(even_slot, capacity, include_slot=False),
                "occupant": occupants.get(even_slot),
            }
        bunks.append(
            {
                "bunk_number": bunk_number,
                "is_single": is_single,
                "upper": upper_slot,
                "lower": lower_slot,
                "both_free": (
                    upper_slot["occupant"] is None
                    and lower_slot is not None
                    and lower_slot["occupant"] is None
                ),
            }
        )
    return bunks


def _build_dorm_form_queues(
    candidates: List[Student],
    dorm: Dormitory,
) -> Dict[str, deque]:
    """Build per-form student queues prioritizing students already assigned to ``dorm``."""
    queues: Dict[str, deque] = {
        "form3": deque(),
        "form2": deque(),
        "form1": deque(),
    }
    by_form: Dict[str, Tuple[List[Student], List[Student]]] = {
        "form3": ([], []),
        "form2": ([], []),
        "form1": ([], []),
    }
    for s in candidates:
        fkey = student_form_key(s)
        if s.dormitory_id == dorm.pk:
            by_form[fkey][0].append(s)
        else:
            by_form[fkey][1].append(s)

    for fkey in ("form3", "form2", "form1"):
        in_dorm, no_dorm = by_form[fkey]
        for s in _interleave_by_programme(in_dorm) + _interleave_by_programme(no_dorm):
            queues[fkey].append(s)
    return queues


def plan_auto_placement(
    house: House,
    *,
    dormitory: Optional[Dormitory] = None,
    scope: str = "unplaced",
    form3_per_room: Optional[int] = None,
    form2_per_room: Optional[int] = None,
    form1_per_room: Optional[int] = None,
    strict_form_quota: Optional[bool] = None,
    bunk_strategy: Optional[str] = None,
    auto_allocate_beds: bool = True,
) -> Dict[str, object]:
    """Compute a deterministic, gender-segregated, form-balanced auto-placement plan.

    Never mutates the database. Returns room-by-room placement details, counts,
    and any students who could not be placed with human-readable reasons.
    """
    if dormitory is not None and dormitory.house_id != house.pk:
        raise ValidationError(
            f"Dormitory '{dormitory.name}' does not belong to {house.name}."
        )

    all_house_dorms = list(
        Dormitory.objects.filter(house=house)
        .prefetch_related("rooms")
        .order_by("gender", "name")
    )
    target_dorms = (
        [d for d in all_house_dorms if d.pk == dormitory.pk]
        if dormitory is not None
        else all_house_dorms
    )

    all_house_boarders = list(
        active_boarders()
        .select_related("dormitory", "room", "class_group", "programme")
        .filter(house_id=house.pk)
        .order_by("full_name", "admission_no")
    )

    valid_dorm_ids_by_gender: Dict[str, Set[object]] = {
        Dormitory.GenderBlock.MALE: {
            d.pk for d in all_house_dorms if d.gender == Dormitory.GenderBlock.MALE
        },
        Dormitory.GenderBlock.FEMALE: {
            d.pk for d in all_house_dorms if d.gender == Dormitory.GenderBlock.FEMALE
        },
    }

    boarders_by_room: Dict[object, List[Student]] = defaultdict(list)
    dorm_boarder_count: Dict[object, int] = defaultdict(int)
    for b in all_house_boarders:
        if b.room_id:
            boarders_by_room[b.room_id].append(b)
        if b.dormitory_id:
            dorm_boarder_count[b.dormitory_id] += 1

    room_plans: List[Dict[str, object]] = []
    unplaced_remaining: List[Dict[str, object]] = []
    placed_room_ids: Set[object] = set()
    placed_bed_ids: Set[object] = set()
    male_placed_count = 0
    female_placed_count = 0
    form_breakdown = {"form3": 0, "form2": 0, "form1": 0}

    gender_pairs = (
        (Dormitory.GenderBlock.MALE, Student.Gender.MALE),
        (Dormitory.GenderBlock.FEMALE, Student.Gender.FEMALE),
    )

    for dorm_gender, student_gender in gender_pairs:
        dorms_of_gender = [d for d in target_dorms if d.gender == dorm_gender]
        if dormitory is not None and not dorms_of_gender:
            continue

        valid_same_gender_dorms = valid_dorm_ids_by_gender[dorm_gender]

        # Candidates needing a room assignment (room is None) of this gender
        room_candidates = [
            s
            for s in all_house_boarders
            if s.gender == student_gender
            and s.room_id is None
            and (
                dormitory is None
                or s.dormitory_id is None
                or s.dormitory_id == dormitory.pk
                or s.dormitory_id not in valid_same_gender_dorms
            )
        ]
        remaining_by_id: Dict[object, Student] = {s.pk: s for s in room_candidates}

        for dorm in dorms_of_gender:
            q3 = (
                max(int(form3_per_room), 0)
                if form3_per_room is not None
                else dorm.form3_per_room
            )
            q2 = (
                max(int(form2_per_room), 0)
                if form2_per_room is not None
                else dorm.form2_per_room
            )
            q1 = (
                max(int(form1_per_room), 0)
                if form1_per_room is not None
                else dorm.form1_per_room
            )
            is_strict = (
                bool(strict_form_quota)
                if strict_form_quota is not None
                else dorm.strict_form_quota
            )
            eff_bunk_strategy = (
                bunk_strategy
                if bunk_strategy in Dormitory.BunkPairingStrategy.values
                else dorm.bunk_pairing_strategy
            )

            auth_dorm_cap = _authorized_dormitory_capacity(dorm)
            dorm_used = dorm_boarder_count.get(dorm.pk, 0)

            eligible_for_dorm = [
                s
                for s in remaining_by_id.values()
                if s.dormitory_id == dorm.pk
                or s.dormitory_id is None
                or s.dormitory_id not in valid_same_gender_dorms
            ]
            queues = _build_dorm_form_queues(eligible_for_dorm, dorm)

            rooms = list(dorm.rooms.all().order_by("name"))
            room_states = []
            for rm in rooms:
                existing = list(boarders_by_room.get(rm.pk, ()))
                before_counts = {"form3": 0, "form2": 0, "form1": 0, "total": len(existing)}
                occupied_slots: Set[int] = set()
                unbedded_existing: List[Student] = []
                for occ in existing:
                    before_counts[student_form_key(occ)] += 1
                    if occ.bed_number is not None:
                        occupied_slots.add(occ.bed_number)
                    else:
                        unbedded_existing.append(occ)

                room_states.append(
                    {
                        "room": rm,
                        "before_counts": dict(before_counts),
                        "current_counts": dict(before_counts),
                        "occupied_slots": occupied_slots,
                        "unbedded_existing": unbedded_existing,
                        "newly_assigned": [],
                        "free_places": max((rm.capacity or 0) - len(existing), 0),
                    }
                )

            def _try_pull_student(fkey: str) -> Optional[Student]:
                nonlocal dorm_used
                skipped: List[Student] = []
                chosen: Optional[Student] = None
                while queues[fkey]:
                    cand = queues[fkey].popleft()
                    if cand.pk not in remaining_by_id:
                        continue
                    needs_dorm_slot = cand.dormitory_id != dorm.pk
                    if needs_dorm_slot and dorm_used >= auth_dorm_cap:
                        skipped.append(cand)
                        continue
                    if not needs_dorm_slot and dorm_used > auth_dorm_cap:
                        skipped.append(cand)
                        continue
                    chosen = cand
                    if needs_dorm_slot:
                        dorm_used += 1
                    del remaining_by_id[cand.pk]
                    break
                # Put back any skipped students at the front in original order
                for item in reversed(skipped):
                    queues[fkey].appendleft(item)
                return chosen

            # Pass 1: Fill each room according to configured Form 3 / Form 2 / Form 1 quotas
            for state in room_states:
                rm = state["room"]
                if state["free_places"] <= 0:
                    continue
                t3, t2, t1 = _effective_room_targets(q3, q2, q1, rm.capacity)
                for fkey, target in (("form3", t3), ("form2", t2), ("form1", t1)):
                    needed = max(target - state["current_counts"][fkey], 0)
                    while needed > 0 and state["free_places"] > 0:
                        student = _try_pull_student(fkey)
                        if student is None:
                            break
                        state["newly_assigned"].append(student)
                        state["current_counts"][fkey] += 1
                        state["current_counts"]["total"] += 1
                        state["free_places"] -= 1
                        needed -= 1

            # Pass 2: Flexible overflow fill when strict_form_quota is disabled
            if not is_strict:
                for state in room_states:
                    while state["free_places"] > 0:
                        pulled_any = False
                        for fkey in ("form3", "form2", "form1"):
                            if state["free_places"] <= 0:
                                break
                            student = _try_pull_student(fkey)
                            if student is not None:
                                state["newly_assigned"].append(student)
                                state["current_counts"][fkey] += 1
                                state["current_counts"]["total"] += 1
                                state["free_places"] -= 1
                                pulled_any = True
                        if not pulled_any:
                            break

            # Pass 3: Allocate double-decker bunk slots and build room plan entries
            for state in room_states:
                rm = state["room"]
                newly_assigned = state["newly_assigned"]
                bed_only_existing = (
                    state["unbedded_existing"]
                    if (scope == "unplaced" and auto_allocate_beds)
                    else []
                )
                if not newly_assigned and not bed_only_existing:
                    continue

                bed_map: Dict[str, int] = {}
                if auto_allocate_beds:
                    bed_map = choose_bunk_slots_for_room(
                        rm.capacity,
                        state["occupied_slots"],
                        bed_only_existing + newly_assigned,
                        strategy=eff_bunk_strategy,
                    )

                assigned_entries = []
                added_counts = {"form3": 0, "form2": 0, "form1": 0}
                for s in newly_assigned:
                    fkey = student_form_key(s)
                    added_counts[fkey] += 1
                    form_breakdown[fkey] += 1
                    placed_room_ids.add(s.pk)
                    if student_gender == Student.Gender.MALE:
                        male_placed_count += 1
                    else:
                        female_placed_count += 1
                    slot = bed_map.get(str(s.pk))
                    if slot is not None:
                        placed_bed_ids.add(s.pk)
                    assigned_entries.append(
                        {
                            "student": s,
                            "form_key": fkey,
                            "bed_number": slot,
                            "bed_label": (
                                format_bed_label(slot, rm.capacity)
                                if slot is not None
                                else ""
                            ),
                        }
                    )

                bed_only_entries = []
                for s in bed_only_existing:
                    slot = bed_map.get(str(s.pk))
                    if slot is not None:
                        placed_bed_ids.add(s.pk)
                        bed_only_entries.append(
                            {
                                "student": s,
                                "form_key": student_form_key(s),
                                "bed_number": slot,
                                "bed_label": format_bed_label(slot, rm.capacity),
                            }
                        )

                if not assigned_entries and not bed_only_entries:
                    continue

                room_plans.append(
                    {
                        "dormitory": dorm,
                        "room": rm,
                        "gender": dorm_gender,
                        "gender_label": dorm.get_gender_display(),
                        "capacity": rm.capacity,
                        "bunk_strategy": eff_bunk_strategy,
                        "before_counts": state["before_counts"],
                        "added_counts": added_counts,
                        "after_counts": state["current_counts"],
                        "assigned_students": assigned_entries,
                        "bed_only_students": bed_only_entries,
                    }
                )

        # Record any candidates of this gender who could not be placed
        for s in remaining_by_id.values():
            if not dorms_of_gender:
                reason = f"No {Student.Gender(student_gender).label.lower()} dormitory configured in {house.name}."
            elif not any(d.rooms.exists() for d in dorms_of_gender):
                reason = "No rooms configured in matching dormitory."
            else:
                # Check if any room still has free space (implies strict form quota or dorm cap)
                eff_strict = (
                    bool(strict_form_quota)
                    if strict_form_quota is not None
                    else any(d.strict_form_quota for d in dorms_of_gender)
                )
                reason = (
                    "Strict form quota reached or dormitory/room capacity full."
                    if eff_strict
                    else "Dormitory or room capacity full."
                )
            unplaced_remaining.append(
                {
                    "student": s,
                    "form_key": student_form_key(s),
                    "reason": reason,
                }
            )

    return {
        "house": house,
        "dormitory": dormitory,
        "scope": scope,
        "room_plans": room_plans,
        "unplaced_remaining": unplaced_remaining,
        "total_room_assignments": len(placed_room_ids),
        "total_bed_assignments": len(placed_bed_ids),
        "total_affected": len(placed_room_ids | placed_bed_ids),
        "male_placed_count": male_placed_count,
        "female_placed_count": female_placed_count,
        "form_breakdown": form_breakdown,
    }


def execute_auto_placement(
    house: House,
    *,
    dormitory: Optional[Dormitory] = None,
    scope: str = "unplaced",
    form3_per_room: Optional[int] = None,
    form2_per_room: Optional[int] = None,
    form1_per_room: Optional[int] = None,
    strict_form_quota: Optional[bool] = None,
    bunk_strategy: Optional[str] = None,
    auto_allocate_beds: bool = True,
    save_config: bool = False,
    actor=None,
) -> Dict[str, object]:
    """Execute an automatic boarding placement plan inside an atomic transaction.

    Locks target dormitories, rooms, capacity exceptions, and active boarders,
    recomputes the placement plan inside the lock to prevent race conditions,
    persists updates with full validation, and logs ``AuditEvent`` snapshots.
    """
    with transaction.atomic():
        dorms_qs = Dormitory.objects.select_for_update().filter(house=house)
        if dormitory is not None:
            dorms_qs = dorms_qs.filter(pk=dormitory.pk)
        locked_dorms = list(dorms_qs.order_by("gender", "name"))
        if dormitory is not None and not locked_dorms:
            raise ValidationError(
                f"Dormitory '{dormitory.name}' does not belong to {house.name}."
            )

        if save_config and locked_dorms:
            for dorm in locked_dorms:
                changed = False
                if form3_per_room is not None and dorm.form3_per_room != max(int(form3_per_room), 0):
                    dorm.form3_per_room = max(int(form3_per_room), 0)
                    changed = True
                if form2_per_room is not None and dorm.form2_per_room != max(int(form2_per_room), 0):
                    dorm.form2_per_room = max(int(form2_per_room), 0)
                    changed = True
                if form1_per_room is not None and dorm.form1_per_room != max(int(form1_per_room), 0):
                    dorm.form1_per_room = max(int(form1_per_room), 0)
                    changed = True
                if strict_form_quota is not None and dorm.strict_form_quota != bool(strict_form_quota):
                    dorm.strict_form_quota = bool(strict_form_quota)
                    changed = True
                if (
                    bunk_strategy in Dormitory.BunkPairingStrategy.values
                    and dorm.bunk_pairing_strategy != bunk_strategy
                ):
                    dorm.bunk_pairing_strategy = bunk_strategy
                    changed = True
                if changed:
                    dorm.save()

        list(
            DormitoryRoom.objects.select_for_update().filter(
                dormitory__in=locked_dorms
            )
        )
        now = timezone.now()
        list(
            DormitoryCapacityException.objects.select_for_update().filter(
                dormitory__in=locked_dorms,
                cancelled_at__isnull=True,
                starts_at__lte=now,
                ends_at__gte=now,
            )
        )
        locked_boarders = {
            s.pk: s
            for s in active_boarders()
            .select_for_update(of=("self",))
            .select_related("house", "dormitory", "room", "class_group")
            .filter(house=house)
        }

        plan = plan_auto_placement(
            house,
            dormitory=dormitory,
            scope=scope,
            form3_per_room=form3_per_room,
            form2_per_room=form2_per_room,
            form1_per_room=form1_per_room,
            strict_form_quota=strict_form_quota,
            bunk_strategy=bunk_strategy,
            auto_allocate_beds=auto_allocate_beds,
        )

        for room_plan in plan["room_plans"]:
            dorm = room_plan["dormitory"]
            rm = room_plan["room"]
            for entry in room_plan["assigned_students"]:
                student = locked_boarders[entry["student"].pk]
                before = _placement_snapshot(student)
                student.dormitory = dorm
                student.room = rm
                student.bed_number = entry["bed_number"]
                student.full_clean()
                student.save()
                record_placement_audit(
                    student,
                    actor=actor,
                    before=before,
                    summary=f"Auto-placement for {student.full_name} to {dorm.name} / {rm.name}",
                )

            for entry in room_plan["bed_only_students"]:
                student = locked_boarders[entry["student"].pk]
                before = _placement_snapshot(student)
                student.bed_number = entry["bed_number"]
                student.full_clean()
                student.save()
                record_placement_audit(
                    student,
                    actor=actor,
                    before=before,
                    summary=f"Auto-bunk allocation for {student.full_name} in {dorm.name} / {rm.name}",
                )

        return plan
