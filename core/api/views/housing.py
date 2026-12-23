"""School-wide dormitory occupancy and placement health."""
from __future__ import annotations

import uuid

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Prefetch, Q, Sum
from django.utils import timezone

from core.api.base import (
    APIError,
    NotFound,
    api_endpoint,
    get_bool,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.models import (
    Dormitory,
    DormitoryCapacityException,
    DormitoryRoom,
    House,
    StaffRole,
    Student,
)
from core.permissions import (
    SCHOOL_WIDE_BOARDING_ROLES,
    filter_queryset_by_campus,
    get_campus_scope,
    get_house_scope,
)
from core.services.occupancy import (
    ACTIVE_ENROLLMENT_STATUSES,
    active_boarders,
)
from core.services.placement import (
    allocate_room_beds,
    assign_students_to_room,
    choose_bunk_slots_for_room,
    execute_auto_placement,
    plan_auto_placement,
)


PLACEMENT_ROLES = (*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)


def _placement_house(request, house_id):
    scope = get_house_scope(request.api_user)
    if scope is not None:
        if str(scope.pk) != str(house_id):
            raise NotFound("House was not found in your scope.")
        return scope
    try:
        parsed_id = uuid.UUID(str(house_id))
    except (TypeError, ValueError):
        raise APIError(
            "validation_error",
            "house_id must be a valid UUID.",
            fields={"house_id": ["Provide a valid house UUID."]},
        )
    campus = get_campus_scope(request.api_user)
    house = House.objects.filter(pk=parsed_id).first()
    if house is None or (
        campus is not None and str(house.campus_id) != str(campus.pk)
    ):
        raise NotFound("House was not found in your scope.")
    return house


def _placement_uuid(value, field):
    try:
        return uuid.UUID(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        raise APIError(
            "validation_error",
            f"{field} must be a valid UUID.",
            fields={field: ["Provide a valid UUID."]},
        )


def _placement_room(house, value, field="room_id"):
    room_id = _placement_uuid(value, field)
    room = (
        DormitoryRoom.objects.select_related("dormitory")
        .filter(pk=room_id, dormitory__house=house)
        .first()
    )
    if room is None:
        raise NotFound("Room was not found in this house.")
    return room


def _placement_students(house, raw_ids):
    if not isinstance(raw_ids, list) or not raw_ids:
        raise APIError(
            "validation_error",
            "student_ids must be a non-empty array of student UUIDs.",
            fields={"student_ids": ["Select one or more students."]},
        )
    student_ids = [_placement_uuid(value, "student_ids") for value in raw_ids]
    if len(set(student_ids)) != len(student_ids):
        raise APIError(
            "validation_error",
            "student_ids must not contain duplicates.",
            fields={"student_ids": ["Remove duplicate student IDs."]},
        )
    students = list(
        active_boarders()
        .select_related("dormitory", "room", "class_group", "programme")
        .filter(house=house, pk__in=student_ids)
        .order_by("full_name", "admission_no")
    )
    if len(students) != len(student_ids):
        raise NotFound("One or more students were not found in your scope.")
    return students


def _auto_allocate_assigned_beds(room, students, *, house, actor, bunk_strategy):
    occupants = list(active_boarders().filter(room=room, house=house))
    occupied_slots = {
        student.bed_number
        for student in occupants
        if student.bed_number is not None
    }
    unbedded = [student for student in students if student.bed_number is None]
    assignments = choose_bunk_slots_for_room(
        room.capacity,
        occupied_slots,
        unbedded,
        strategy=bunk_strategy,
    )
    if assignments:
        allocate_room_beds(room, assignments, house=house, actor=actor)
    return len(assignments)


def _placement_student_payload(student):
    return {
        "id": str(student.pk),
        "full_name": student.full_name,
        "admission_no": student.admission_no,
        "dormitory_id": str(student.dormitory_id) if student.dormitory_id else None,
        "room_id": str(student.room_id) if student.room_id else None,
        "bed_number": student.bed_number,
        "bed_label": student.bed_label or None,
    }


def _auto_placement_payload(plan):
    return {
        "house_id": str(plan["house"].pk),
        "dormitory_id": str(plan["dormitory"].pk) if plan["dormitory"] else None,
        "scope": plan["scope"],
        "room_plans": [
            {
                "dormitory_id": str(room_plan["dormitory"].pk),
                "dormitory_name": room_plan["dormitory"].name,
                "room_id": str(room_plan["room"].pk),
                "room_name": room_plan["room"].name,
                "gender": room_plan["gender"],
                "gender_label": room_plan["gender_label"],
                "capacity": room_plan["capacity"],
                "bunk_strategy": room_plan["bunk_strategy"],
                "before_counts": room_plan["before_counts"],
                "added_counts": room_plan["added_counts"],
                "after_counts": room_plan["after_counts"],
                "assigned_students": [
                    {
                        "student": _placement_student_payload(row["student"]),
                        "form_key": row["form_key"],
                        "bed_number": row["bed_number"],
                        "bed_label": row["bed_label"],
                    }
                    for row in room_plan["assigned_students"]
                ],
                "bed_only_students": [
                    {
                        "student": _placement_student_payload(row["student"]),
                        "form_key": row["form_key"],
                        "bed_number": row["bed_number"],
                        "bed_label": row["bed_label"],
                    }
                    for row in room_plan["bed_only_students"]
                ],
            }
            for room_plan in plan["room_plans"]
        ],
        "unplaced_remaining": [
            {
                "student": _placement_student_payload(row["student"]),
                "form_key": row["form_key"],
                "reason": row["reason"],
            }
            for row in plan["unplaced_remaining"]
        ],
        "total_room_assignments": plan["total_room_assignments"],
        "total_bed_assignments": plan["total_bed_assignments"],
        "total_affected": plan["total_affected"],
        "male_placed_count": plan["male_placed_count"],
        "female_placed_count": plan["female_placed_count"],
        "form_breakdown": plan["form_breakdown"],
    }


@api_endpoint(["POST"], roles=PLACEMENT_ROLES, features=("boarding_management",))
@idempotent
def bulk_room_assignment(request, house_id):
    """Assign selected boarders to gender-compatible room(s) atomically."""
    payload = parse_json(request)
    house = _placement_house(request, house_id)
    students = _placement_students(house, payload.get("student_ids"))
    genders = {student.gender for student in students}
    if len(genders) > 1:
        room_specs = (
            ("male_room_id", [s for s in students if s.gender == Student.Gender.MALE]),
            ("female_room_id", [s for s in students if s.gender == Student.Gender.FEMALE]),
        )
    else:
        room_specs = (("room_id", students),)

    bunk_strategy = payload.get(
        "bunk_strategy", Dormitory.BunkPairingStrategy.SEQUENTIAL
    )
    if bunk_strategy not in Dormitory.BunkPairingStrategy.values:
        raise APIError(
            "validation_error",
            "bunk_strategy is not supported.",
            fields={"bunk_strategy": ["Choose a supported bunk strategy."]},
        )
    auto_allocate = get_bool(payload, "auto_allocate_beds", False)
    assigned = []
    allocated_beds = 0
    try:
        with transaction.atomic():
            for room_field, room_students in room_specs:
                room = _placement_room(house, payload.get(room_field), room_field)
                updated = assign_students_to_room(
                    room_students,
                    room,
                    house=house,
                    actor=request.api_user,
                )
                assigned.extend(updated)
                if auto_allocate:
                    allocated_beds += _auto_allocate_assigned_beds(
                        room,
                        updated,
                        house=house,
                        actor=request.api_user,
                        bunk_strategy=bunk_strategy,
                    )
    except ValidationError as error:
        raise APIError(
            "validation_error",
            "The room assignment could not be completed.",
            fields={"non_field_errors": error.messages},
        ) from error

    return success(
        request,
        {
            "house_id": str(house.pk),
            "assigned_count": len(assigned),
            "allocated_bed_count": allocated_beds,
            "students": [_placement_student_payload(student) for student in assigned],
        },
    )


def _auto_placement_options(payload, house):
    scope = payload.get("scope", "unplaced")
    if scope not in ("unplaced", "needs_room"):
        raise APIError(
            "validation_error",
            "scope must be 'unplaced' or 'needs_room'.",
            fields={"scope": ["Choose 'unplaced' or 'needs_room'."]},
        )

    dormitory = None
    if payload.get("dormitory_id"):
        dormitory_id = _placement_uuid(payload["dormitory_id"], "dormitory_id")
        dormitory = Dormitory.objects.filter(
            pk=dormitory_id, house=house
        ).first()
        if dormitory is None:
            raise NotFound("Dormitory was not found in this house.")

    values = {}
    for field in ("form3_per_room", "form2_per_room", "form1_per_room"):
        raw = payload.get(field)
        if raw in (None, ""):
            values[field] = None
            continue
        try:
            values[field] = int(raw)
        except (TypeError, ValueError):
            values[field] = -1
        if values[field] < 0:
            raise APIError(
                "validation_error",
                f"{field} must be a non-negative integer.",
                fields={field: ["Enter a non-negative integer."]},
            )

    bunk_strategy = payload.get("bunk_strategy")
    if bunk_strategy is not None and bunk_strategy not in Dormitory.BunkPairingStrategy.values:
        raise APIError(
            "validation_error",
            "bunk_strategy is not supported.",
            fields={"bunk_strategy": ["Choose a supported bunk strategy."]},
        )
    return {
        "dormitory": dormitory,
        "scope": scope,
        **values,
        "strict_form_quota": (
            get_bool(payload, "strict_form_quota")
            if "strict_form_quota" in payload
            else None
        ),
        "bunk_strategy": bunk_strategy,
        "auto_allocate_beds": get_bool(payload, "auto_allocate_beds", True),
    }


def _auto_placement_response(request, house_id, *, execute):
    payload = parse_json(request)
    house = _placement_house(request, house_id)
    options = _auto_placement_options(payload, house)
    try:
        if execute:
            plan = execute_auto_placement(
                house,
                **options,
                save_config=get_bool(payload, "save_config", False),
                actor=request.api_user,
            )
        else:
            plan = plan_auto_placement(house, **options)
    except ValidationError as error:
        raise APIError(
            "validation_error",
            "The automatic placement plan could not be processed.",
            fields={"non_field_errors": error.messages},
        ) from error
    return success(
        request,
        {
            "executed": execute,
            "plan": _auto_placement_payload(plan),
        },
    )


@api_endpoint(["POST"], roles=PLACEMENT_ROLES, features=("boarding_management",))
def auto_placement_plan(request, house_id):
    """Return a dry-run placement plan without changing records."""
    return _auto_placement_response(request, house_id, execute=False)


@api_endpoint(["POST"], roles=PLACEMENT_ROLES, features=("boarding_management",))
@idempotent
def auto_placement_execute(request, house_id):
    """Execute the validated automatic placement plan."""
    return _auto_placement_response(request, house_id, execute=True)


@api_endpoint(["POST"], roles=PLACEMENT_ROLES, features=("boarding_management",))
@idempotent
def room_bed_allocation(request, house_id, room_id):
    """Allocate individual or paired bunk slots in a house room."""
    payload = parse_json(request)
    house = _placement_house(request, house_id)
    room = _placement_room(house, room_id)
    mode = str(payload.get("mode", "individual")).strip().lower()
    try:
        if mode == "dual":
            try:
                bunk_number = int(payload.get("bunk_number", 0))
            except (TypeError, ValueError):
                raise ValidationError("Select a valid double-decker bunk unit.")
            upper_slot = (bunk_number - 1) * 2 + 1
            lower_slot = upper_slot + 1
            if bunk_number < 1:
                raise ValidationError("Select a double-decker bunk unit.")
            if lower_slot > room.capacity:
                raise ValidationError(
                    f"Bunk {bunk_number} does not have both Upper and Lower slots "
                    f"within {room.name}'s capacity."
                )
            upper_id = str(payload.get("upper_student_id") or "").strip()
            lower_id = str(payload.get("lower_student_id") or "").strip()
            if not upper_id and not lower_id:
                raise ValidationError(
                    "Select at least one boarder for the Upper or Lower bunk slot."
                )
            if upper_id and upper_id == lower_id:
                raise ValidationError(
                    "Choose two different boarders for the Upper and Lower bunk slots."
                )
            assignments = {}
            if upper_id:
                assignments[upper_id] = upper_slot
            if lower_id:
                assignments[lower_id] = lower_slot
        elif mode == "autofill":
            boarders = list(
                active_boarders()
                .filter(house=house, room=room)
                .order_by("full_name", "admission_no")
            )
            occupied = {
                student.bed_number
                for student in boarders
                if student.bed_number is not None
            }
            unbedded = [student for student in boarders if student.bed_number is None]
            if not unbedded:
                raise ValidationError(
                    "All boarders in this room already have a bed assigned."
                )
            assignments = choose_bunk_slots_for_room(
                room.capacity,
                occupied,
                unbedded,
                strategy=payload.get(
                    "bunk_strategy", room.dormitory.bunk_pairing_strategy
                ),
            )
            if not assignments:
                raise ValidationError("No vacant bed slots are available.")
        elif mode == "individual":
            raw_assignments = payload.get("bed_assignments")
            if not isinstance(raw_assignments, dict):
                raise ValidationError(
                    "bed_assignments must map student UUIDs to bed slot numbers."
                )
            assignments = {
                str(_placement_uuid(student_id, "bed_assignments")): bed_number
                for student_id, bed_number in raw_assignments.items()
            }
        else:
            raise ValidationError("mode must be 'individual', 'dual', or 'autofill'.")
        updated = allocate_room_beds(
            room,
            assignments,
            house=house,
            actor=request.api_user,
        )
    except ValidationError as error:
        raise APIError(
            "validation_error",
            "The bed allocation could not be completed.",
            fields={"non_field_errors": error.messages},
        ) from error

    updated_by_id = {str(student.pk): student for student in updated}
    changed_ids = set(str(student_id) for student_id in assignments)
    return success(
        request,
        {
            "room_id": str(room.pk),
            "updated_count": len(changed_ids),
            "students": [
                _placement_student_payload(updated_by_id[student_id])
                for student_id in changed_ids
                if student_id in updated_by_id
            ],
        },
    )


def _room_payload(room):
    occupancy = (
        round(room.boarder_count / room.capacity * 100, 1)
        if room.capacity
        else 0
    )
    return {
        "id": str(room.pk),
        "name": room.name,
        "capacity": room.capacity,
        "boarders": room.boarder_count,
        "remaining_capacity": max(room.capacity - room.boarder_count, 0),
        "over_capacity": max(room.boarder_count - room.capacity, 0),
        "occupancy_rate": occupancy,
    }


def _dormitory_payload(dormitory):
    exceptions = list(dormitory.active_capacity_exceptions)
    exception_capacity = sum(
        exception.additional_capacity for exception in exceptions
    )
    authorized_capacity = dormitory.capacity + exception_capacity
    occupancy = (
        round(dormitory.boarder_count / authorized_capacity * 100, 1)
        if authorized_capacity
        else 0
    )
    return {
        "id": str(dormitory.pk),
        "name": dormitory.name,
        "gender": dormitory.gender,
        "gender_display": dormitory.get_gender_display(),
        "capacity": dormitory.capacity,
        "authorized_capacity": authorized_capacity,
        "exception_capacity": exception_capacity,
        "boarders": dormitory.boarder_count,
        "unassigned_room_boarders": dormitory.unassigned_room_boarders,
        "remaining_capacity": max(authorized_capacity - dormitory.boarder_count, 0),
        "over_capacity": max(dormitory.boarder_count - authorized_capacity, 0),
        "occupancy_rate": occupancy,
        "uses_capacity_exception": (
            exception_capacity > 0 and dormitory.boarder_count > dormitory.capacity
        ),
        "active_capacity_exceptions": [
            {
                "id": str(exception.pk),
                "additional_capacity": exception.additional_capacity,
                "starts_at": exception.starts_at.isoformat(),
                "ends_at": exception.ends_at.isoformat(),
                "reason": exception.reason,
            }
            for exception in exceptions
        ],
        "rooms": [_room_payload(room) for room in dormitory.rooms.all()],
    }


def _house_payload(house):
    dormitories = list(house.dormitories.all())
    dormitory_payloads = [_dormitory_payload(row) for row in dormitories]
    normal_capacity = sum(row.capacity for row in dormitories)
    capacity = sum(row["authorized_capacity"] for row in dormitory_payloads)
    housed_boarders = sum(row["boarders"] for row in dormitory_payloads)
    unplaced_boarders = max(house.boarder_count - housed_boarders, 0)
    occupancy = (
        round(housed_boarders / capacity * 100, 1) if capacity else 0
    )
    attention = []
    over_capacity = [
        row["name"]
        for row in dormitory_payloads
        if row["over_capacity"]
    ]
    near_capacity = [
        row["name"]
        for row in dormitory_payloads
        if not row["over_capacity"]
        and row["authorized_capacity"]
        and row["occupancy_rate"] >= 90
    ]
    has_housemaster = bool(house.housemasters.all())
    if not has_housemaster:
        attention.append("No housemaster assigned")
    if not dormitories:
        attention.append("No dormitories configured")
    if unplaced_boarders:
        attention.append(
            f"{unplaced_boarders} boarder(s) without a matching dormitory placement"
        )
    if over_capacity:
        attention.append(f'Over capacity: {", ".join(over_capacity)}')
    if near_capacity:
        attention.append(f'Near capacity: {", ".join(near_capacity)}')
    critical = bool(over_capacity or not has_housemaster)
    return {
        "id": str(house.pk),
        "name": house.name,
        "display_order": house.display_order,
        "boarders": house.boarder_count,
        "housed_boarders": housed_boarders,
        "unplaced_boarders": unplaced_boarders,
        "normal_capacity": normal_capacity,
        "capacity": capacity,
        "exception_capacity": capacity - normal_capacity,
        "occupancy_rate": occupancy,
        "has_housemaster": has_housemaster,
        "is_critical": critical,
        "health": "Critical" if critical else "Needs attention" if attention else "Healthy",
        "attention_items": attention,
        "dormitories": dormitory_payloads,
    }


@api_endpoint(["GET"], roles=SCHOOL_WIDE_BOARDING_ROLES, features=("boarding_management",))
def housing_overview(request):
    now = timezone.now()
    active_exceptions = DormitoryCapacityException.objects.filter(
        cancelled_at__isnull=True,
        starts_at__lte=now,
        ends_at__gte=now,
    )
    rooms = DormitoryRoom.objects.annotate(
        boarder_count=Count(
            "students",
            filter=Q(
                students__residency=Student.ResidencyStatus.BOARDING,
                students__status__in=ACTIVE_ENROLLMENT_STATUSES,
            ),
        )
    ).order_by("name")
    dormitories = Dormitory.objects.annotate(
        boarder_count=Count(
            "boarders",
            filter=Q(
                boarders__residency=Student.ResidencyStatus.BOARDING,
                boarders__status__in=ACTIVE_ENROLLMENT_STATUSES,
            ),
        ),
        unassigned_room_boarders=Count(
            "boarders",
            filter=Q(
                boarders__residency=Student.ResidencyStatus.BOARDING,
                boarders__status__in=ACTIVE_ENROLLMENT_STATUSES,
                boarders__room__isnull=True,
            ),
            distinct=True,
        ),
    ).prefetch_related(
        Prefetch("rooms", queryset=rooms),
        Prefetch(
            "capacity_exceptions",
            queryset=active_exceptions,
            to_attr="active_capacity_exceptions",
        ),
    )
    houses = filter_queryset_by_campus(
        request.api_user,
        House.objects.annotate(
            boarder_count=Count(
                "students",
                filter=Q(
                    students__residency=Student.ResidencyStatus.BOARDING,
                    students__status__in=ACTIVE_ENROLLMENT_STATUSES,
                ),
                distinct=True,
            )
        ).prefetch_related(
            Prefetch("dormitories", queryset=dormitories),
            "housemasters",
        ).order_by("display_order", "name"),
        "campus_id",
    )
    all_houses = list(houses)
    house_payloads = [_house_payload(house) for house in all_houses]

    boarders = filter_queryset_by_campus(
        request.api_user,
        Student.objects.filter(
            residency=Student.ResidencyStatus.BOARDING,
            status__in=ACTIVE_ENROLLMENT_STATUSES,
        ),
        "campus_id",
        fallback_campus_lookups=("house__campus_id",),
    )
    total_boarders = boarders.count()
    unplaced_boarders = boarders.filter(
        Q(house__isnull=True)
        | Q(dormitory__isnull=True)
        | ~Q(dormitory__house_id=F("house_id"))
    ).count()
    scoped_dorms = filter_queryset_by_campus(
        request.api_user, Dormitory.objects.all(), "house__campus_id"
    )
    normal_capacity = scoped_dorms.aggregate(total=Sum("capacity"))["total"] or 0
    scoped_exceptions = filter_queryset_by_campus(
        request.api_user, active_exceptions, "dormitory__house__campus_id"
    )
    exception_capacity = sum(
        row.additional_capacity for row in scoped_exceptions
    )
    capacity = normal_capacity + exception_capacity
    housed_boarders = max(total_boarders - unplaced_boarders, 0)
    occupancy = round(housed_boarders / capacity * 100, 1) if capacity else 0

    def serialize_house(house):
        return house_payloads_by_id[str(house.pk)]

    house_payloads_by_id = {payload["id"]: payload for payload in house_payloads}
    items, pagination = paginate(request, houses, serialize_house)
    return success(
        request,
        {
            "summary": {
                "total_boarders": total_boarders,
                "unplaced_boarders": unplaced_boarders,
                "housed_boarders": housed_boarders,
                "normal_capacity": normal_capacity,
                "exception_capacity": exception_capacity,
                "capacity": capacity,
                "occupancy_rate": occupancy,
                "attention_houses": sum(
                    bool(payload["attention_items"]) for payload in house_payloads
                ),
            },
            "houses": items,
        },
        pagination=pagination,
    )
