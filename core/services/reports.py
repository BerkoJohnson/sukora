"""
Service layer for reporting and statistics aggregation.
"""

from django.contrib.auth import get_user_model
from django.db.models import Count, F, Max, Q, Sum
from django.utils import timezone
from core.models import (
    Student,
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    LateReturnIncident,
    DisciplinaryRecord,
    RollCallSession,
    RollCallEntry,
    RollCallAbsenceFollowUp,
    SickBayVisit,
    AcademicTerm,
    House,
    HouseMaster,
    Dormitory,
    DormitoryCapacityException,
    DormitoryRoom,
    SMSDelivery,
    MovementConcernReport,
    ConfigurationAuditLog,
    SchoolConfiguration,
)

_DORMITORY_GENDER_LABELS = {"M": "Boys Dormitory", "F": "Girls Dormitory"}
_ROLL_CALL_TYPE_LABELS = {
    "Evening": "Evening Roll Call (Lights Out)",
    "Morning": "Morning Roll Call & Inspection",
    "Special": "Emergency / Special Muster",
}
_ROLL_CALL_STATUS_LABELS = {
    "In Progress": "In Progress",
    "Completed": "Completed",
    "Expired": "Expired (Unfinished)",
}
_EXEAT_STATUS_LABELS = {
    "Pending": "Pending Approval",
    "Approved": "Approved (Pass Issued)",
    "Rejected": "Rejected",
    "Cancelled": "Cancelled",
}
_EXEAT_TYPE_LABELS = {
    "Medical": "Medical Exeat",
    "Town": "Town Day Exeat",
    "Weekend": "Weekend Exeat",
    "Emergency": "Emergency / Personal Exeat",
    "Vacation": "End of Term / Vacation Exeat",
}
_SEVERITY_LABELS = {
    "Minor": "Minor Offense",
    "Major": "Major Offense",
    "Critical": "Critical Infraction",
}
_ROLL_CALL_ENTRY_STATUS_LABELS = {
    choice.value: choice.label for choice in RollCallEntry.Status
}

# Placement vocabulary for the boarding occupancy report. Beds are read as a
# fixed set of states so a cell can be counted and sorted, not just described.
_PLACEMENT_STATES = {
    "good": "Room to spare",
    "watch": "Nearly full",
    "empty": "Empty",
    "full": "Full",
    "over": "Over capacity",
    "unrecorded": "Beds unrecorded",
    "unconfigured": "No beds configured",
}

# Beds are not interchangeable across gender, so the report groups by cohort
# rather than by house. Ordering here drives the order of the table.
_COHORT_META = {
    "F": {"label": "Girls", "order": 0},
    "M": {"label": "Boys", "order": 1},
}
_UNSPECIFIED_COHORT = {"label": "Unspecified", "order": 2}


def _plural(count, singular, plural=None):
    """Render a count with a correctly pluralised noun."""
    if count == 1:
        return f"{count} {singular}"
    return f"{count} {plural or singular + 's'}"


def _groups_by_class():
    """Schools with only basic levels have classes instead of houses (D24)."""
    return not SchoolConfiguration.for_levels().has_secondary_levels


def _place(row, by_class, prefix="student__"):
    """Where a student belongs: the class, or the house and dormitory."""
    if by_class:
        return (row[f"{prefix}class_group__name"] or "No class",)
    return (
        row[f"{prefix}house__name"] or "Unassigned",
        row[f"{prefix}dormitory__name"] or "Unassigned",
    )


def _place_headers(by_class):
    return ("Class",) if by_class else ("House", "Dormitory")


def _apply_campus_filter(queryset, campus_id, primary_lookup, *, fallback_lookups=()):
    """Restrict a report queryset to ``campus_id`` with optional legacy fallbacks."""
    if campus_id is None:
        return queryset
    condition = Q(**{primary_lookup: campus_id})
    if fallback_lookups:
        null_primary = Q(**{f"{primary_lookup}__isnull": True})
        for fallback in fallback_lookups:
            condition |= null_primary & Q(**{fallback: campus_id})
    return queryset.filter(condition)


def _filter_student_scope(queryset, student_scope, lookup="student__residency"):
    residency = {
        "boarding": Student.ResidencyStatus.BOARDING,
        "day": Student.ResidencyStatus.DAY,
    }.get(student_scope)
    if student_scope == "all":
        return queryset
    if residency is None:
        raise ValueError("Choose all students, boarding students, or day students.")
    return queryset.filter(**{lookup: residency})


def _placement_state(capacity, occupied):
    """
    Classify a bed space into the fixed placement vocabulary.

    Returns a (label, tone) pair so the wording and the styling both stay
    derived from the numbers instead of hand-written status sentences.
    """
    if capacity <= 0:
        if occupied:
            return _PLACEMENT_STATES["unrecorded"], "bad"
        return _PLACEMENT_STATES["unconfigured"], "neutral"
    if occupied > capacity:
        return _PLACEMENT_STATES["over"], "bad"
    if occupied == capacity:
        return _PLACEMENT_STATES["full"], "neutral"
    if occupied == 0:
        return _PLACEMENT_STATES["empty"], "watch"
    if occupied * 100 / capacity >= 85:
        return _PLACEMENT_STATES["watch"], "watch"
    return _PLACEMENT_STATES["good"], "good"


def _cohort_bucket(cohorts, gender):
    """Return the cohort bucket for a dormitory, creating it on first sight."""
    key = gender or "U"
    if key not in cohorts:
        meta = _COHORT_META.get(key, _UNSPECIFIED_COHORT)
        cohorts[key] = {
            "key": key,
            "label": meta["label"],
            "order": meta["order"],
            "rows": [],
        }
    return cohorts[key]


def get_dashboard_metrics(house_id=None, campus_id=None):
    """
    Aggregates high-level metrics, optionally scoped to one house or campus.
    """
    now = timezone.now()
    current_term = AcademicTerm.objects.filter(is_current=True).first()

    # 1. Total Boarders
    boarders = Student.objects.exclude(
        status=Student.EnrollmentStatus.COMPLETED
    ).filter(residency=Student.ResidencyStatus.BOARDING)
    if house_id is not None:
        boarders = boarders.filter(house_id=house_id)
    boarders = _apply_campus_filter(
        boarders, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
    )
    total_boarders = boarders.count()

    # 2. Active Exeats & Overdue
    active_exeat_qs = Exeat.objects.filter(
        status=Exeat.Status.APPROVED,
    ).filter(
        Q(
            movement__actual_departure__isnull=False,
            movement__actual_return__isnull=True,
        )
        | Q(
            reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            reconciliation__actual_return__isnull=True,
        )
    )
    if house_id is not None:
        active_exeat_qs = active_exeat_qs.filter(student__house_id=house_id)
    active_exeat_qs = _apply_campus_filter(
        active_exeat_qs,
        campus_id,
        "student__campus_id",
        fallback_lookups=("student__house__campus_id",),
    )
    active_exeats = active_exeat_qs.count()
    overdue_exeats = active_exeat_qs.filter(expected_return__lte=now).count()

    # 3. Disciplinary Stats (Current Term)
    if current_term:
        term_infractions = DisciplinaryRecord.objects.filter(
            academic_term=current_term,
            corrected_at__isnull=True,
        )
        if house_id is not None:
            term_infractions = term_infractions.filter(student__house_id=house_id)
        term_infractions = _apply_campus_filter(
            term_infractions,
            campus_id,
            "student__campus_id",
            fallback_lookups=("student__house__campus_id",),
        )
        total_infractions = term_infractions.count()

        # Breakdown by House
        houses = House.objects.all()
        if house_id is not None:
            houses = houses.filter(pk=house_id)
        houses = _apply_campus_filter(houses, campus_id, "campus_id")
        house_breakdown = houses.annotate(
            infraction_count=Count(
                "students__disciplinary_records",
                filter=Q(
                    students__disciplinary_records__academic_term=current_term,
                    students__disciplinary_records__corrected_at__isnull=True,
                ),
            )
        ).order_by("-infraction_count")[:5]
    else:
        total_infractions = 0
        house_breakdown = []

    # 4. Roll Call Average (Last 7 Days)
    seven_days_ago = now.date() - timezone.timedelta(days=7)
    recent_sessions = RollCallSession.objects.filter(
        date__gte=seven_days_ago, status=RollCallSession.Status.COMPLETED
    )
    if house_id is not None:
        recent_sessions = recent_sessions.filter(house_id=house_id)
    recent_sessions = _apply_campus_filter(recent_sessions, campus_id, "house__campus_id")

    attendance_totals = recent_sessions.aggregate(
        total_expected=Count("entries"),
        total_present=Count(
            "entries",
            filter=Q(entries__status=RollCallEntry.Status.PRESENT),
        ),
    )
    total_expected = attendance_totals["total_expected"]
    total_present = attendance_totals["total_present"]
    avg_attendance = (
        round((total_present / total_expected * 100), 1) if total_expected > 0 else 0
    )

    return {
        "total_boarders": total_boarders,
        "active_exeats": active_exeats,
        "overdue_exeats": overdue_exeats,
        "total_infractions": total_infractions,
        "house_breakdown": house_breakdown,
        "avg_attendance": avg_attendance,
        "current_term": current_term,
    }


def get_detailed_report(
    report_type,
    house_id=None,
    date_from=None,
    date_to=None,
    term_id=None,
    student_scope="all",
    campus_id=None,
):
    """Build a scoped, printable detail report as column labels and row values."""
    if student_scope not in {"all", "boarding", "day"}:
        raise ValueError("Choose all students, boarding students, or day students.")
    if report_type == "placement_exceptions":
        return _placement_exception_report(house_id=house_id, campus_id=campus_id)
    if report_type == "attendance_league":
        return _attendance_league_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            campus_id=campus_id,
        )
    if report_type == "overdue_register":
        return _overdue_register_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            campus_id=campus_id,
        )
    if report_type == "gate_conflicts":
        return _gate_conflict_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            campus_id=campus_id,
        )
    if report_type == "approval_turnaround":
        return _approval_turnaround_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            campus_id=campus_id,
        )
    if report_type == "exeat_analytics":
        return _exeat_analytics_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            campus_id=campus_id,
        )
    if report_type == "room_register":
        return _room_register_report(house_id=house_id, campus_id=campus_id)
    if report_type == "staff_activity":
        return _staff_activity_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            campus_id=campus_id,
        )
    if report_type == "welfare_infirmary":
        return _welfare_infirmary_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            student_scope=student_scope,
            campus_id=campus_id,
        )
    if report_type == "data_completeness":
        return _data_completeness_report(
            house_id=house_id,
            student_scope=student_scope,
            campus_id=campus_id,
        )
    if report_type == "movement_concerns":
        return _movement_concern_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            campus_id=campus_id,
        )
    if report_type == "conduct_normalized":
        conduct_scope = student_scope if student_scope != "all" else "boarding"
        return _conduct_normalized_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            student_scope=conduct_scope,
            campus_id=campus_id,
        )
    if report_type == "intervention_effectiveness":
        return _intervention_effectiveness_report(
            house_id=house_id,
            date_from=date_from,
            date_to=date_to,
            term_id=term_id,
            student_scope=student_scope,
            campus_id=campus_id,
        )

    if report_type == "housing":
        houses = House.objects.all().order_by("display_order", "name")
        if house_id is not None:
            houses = houses.filter(pk=house_id)
        houses = _apply_campus_filter(houses, campus_id, "campus_id")
        houses = houses.annotate(
            boarder_count=Count(
                "students",
                distinct=True,
                filter=Q(
                    students__residency=Student.ResidencyStatus.BOARDING,
                    students__status__in=(
                        Student.EnrollmentStatus.ENROLLED,
                        Student.EnrollmentStatus.APPROVED,
                        Student.EnrollmentStatus.IN_PROGRESS,
                    ),
                ),
            ),
            assigned_boarder_count=Count(
                "students",
                distinct=True,
                filter=Q(
                    students__residency=Student.ResidencyStatus.BOARDING,
                    students__status__in=(
                        Student.EnrollmentStatus.ENROLLED,
                        Student.EnrollmentStatus.APPROVED,
                        Student.EnrollmentStatus.IN_PROGRESS,
                    ),
                    students__dormitory__isnull=False,
                ),
            ),
            unassigned_count=Count(
                "students",
                distinct=True,
                filter=Q(
                    students__residency=Student.ResidencyStatus.BOARDING,
                    students__status__in=(
                        Student.EnrollmentStatus.ENROLLED,
                        Student.EnrollmentStatus.APPROVED,
                        Student.EnrollmentStatus.IN_PROGRESS,
                    ),
                    students__dormitory__isnull=True,
                ),
            ),
            room_unassigned_count=Count(
                "students",
                distinct=True,
                filter=Q(
                    students__residency=Student.ResidencyStatus.BOARDING,
                    students__status__in=(
                        Student.EnrollmentStatus.ENROLLED,
                        Student.EnrollmentStatus.APPROVED,
                        Student.EnrollmentStatus.IN_PROGRESS,
                    ),
                    students__dormitory__isnull=False,
                    students__room__isnull=True,
                ),
            ),
            bed_unassigned_count=Count(
                "students",
                distinct=True,
                filter=Q(
                    students__residency=Student.ResidencyStatus.BOARDING,
                    students__status__in=(
                        Student.EnrollmentStatus.ENROLLED,
                        Student.EnrollmentStatus.APPROVED,
                        Student.EnrollmentStatus.IN_PROGRESS,
                    ),
                    students__dormitory__isnull=False,
                    students__room__isnull=False,
                    students__bed_number__isnull=True,
                ),
            ),
        ).values(
            "id",
            "name",
            "unassigned_count",
            "boarder_count",
            "assigned_boarder_count",
            "room_unassigned_count",
            "bed_unassigned_count",
        )
        dormitories = (
            Dormitory.objects.all()
            .annotate(
                occupied=Count(
                    "boarders",
                    filter=Q(
                        boarders__residency=Student.ResidencyStatus.BOARDING,
                        boarders__status__in=(
                            Student.EnrollmentStatus.ENROLLED,
                            Student.EnrollmentStatus.APPROVED,
                            Student.EnrollmentStatus.IN_PROGRESS,
                        ),
                    ),
                )
            )
            .values(
                "id",
                "house_id",
                "house__name",
                "name",
                "gender",
                "capacity",
                "occupied",
            )
            .order_by("house__display_order", "house__name", "gender", "name")
        )
        if house_id is not None:
            dormitories = dormitories.filter(house_id=house_id)
        dormitories = _apply_campus_filter(dormitories, campus_id, "house__campus_id")
        dormitories_by_house = {}
        for dormitory in dormitories:
            dormitories_by_house.setdefault(dormitory["house_id"], []).append(dormitory)

        rooms = (
            DormitoryRoom.objects.select_related("dormitory", "dormitory__house")
            .annotate(
                occupied=Count(
                    "students",
                    filter=Q(
                        students__residency=Student.ResidencyStatus.BOARDING,
                        students__status__in=(
                            Student.EnrollmentStatus.ENROLLED,
                            Student.EnrollmentStatus.APPROVED,
                            Student.EnrollmentStatus.IN_PROGRESS,
                        ),
                    ),
                )
            )
            .order_by(
                "dormitory__house__display_order",
                "dormitory__house__name",
                "dormitory__name",
                "name",
            )
        )
        if house_id is not None:
            rooms = rooms.filter(dormitory__house_id=house_id)
        rooms = _apply_campus_filter(rooms, campus_id, "dormitory__house__campus_id")
        rooms_by_dormitory = {}
        total_room_capacity = 0
        total_room_occupied = 0
        for room in rooms:
            rooms_by_dormitory.setdefault(room.dormitory_id, []).append(room)
            total_room_capacity += room.capacity
            total_room_occupied += room.occupied

        rows = []
        total_boarders = 0
        total_assigned = 0
        total_unassigned = 0
        total_capacity = 0
        over_capacity_dormitories = 0
        total_room_unassigned = 0
        total_bed_unassigned = 0
        cohorts = {}
        over_capacity = []
        unrecorded_beds = []
        houses_without_beds = []
        for house in houses:
            boarder_count = house["boarder_count"]
            assigned_count = house["assigned_boarder_count"]
            unassigned_count = house["unassigned_count"]
            room_unassigned_count = house["room_unassigned_count"]
            bed_unassigned_count = house["bed_unassigned_count"]
            house_dormitories = dormitories_by_house.get(house["id"], [])
            house_capacity = sum(
                dormitory["capacity"] for dormitory in house_dormitories
            )
            total_boarders += boarder_count
            total_assigned += assigned_count
            total_unassigned += unassigned_count
            total_room_unassigned += room_unassigned_count
            total_bed_unassigned += bed_unassigned_count
            total_capacity += house_capacity
            house_occupancy = (
                round(assigned_count * 100 / house_capacity, 1) if house_capacity else 0
            )
            rows.append(
                (
                    house["name"],
                    "House total",
                    "—",
                    house_capacity,
                    assigned_count,
                    house_capacity - assigned_count,
                    f"{house_occupancy}%",
                    f"{boarder_count} boarders; {unassigned_count} without dormitory",
                )
            )
            if not house_dormitories:
                if boarder_count:
                    houses_without_beds.append(
                        {
                            "house": house["name"],
                            "boarders": boarder_count,
                        }
                    )
                    rows.append(
                        (
                            house["name"],
                            "No dormitories configured",
                            "—",
                            0,
                            boarder_count,
                            -boarder_count,
                            "0%",
                            _PLACEMENT_STATES["unrecorded"],
                        )
                    )
                else:
                    rows.append(
                        (
                            house["name"],
                            "No dormitories configured",
                            "—",
                            0,
                            0,
                            0,
                            "0%",
                            _PLACEMENT_STATES["unconfigured"],
                        )
                    )
            for dormitory in house_dormitories:
                occupied = dormitory["occupied"]
                capacity = dormitory["capacity"]
                occupancy = round(occupied * 100 / capacity, 1) if capacity else 0
                excess = max(0, occupied - capacity)
                state, tone = _placement_state(capacity, occupied)
                if capacity > 0 and excess:
                    over_capacity_dormitories += 1
                    over_capacity.append(
                        {
                            "house": dormitory["house__name"],
                            "dormitory": dormitory["name"],
                            "excess": excess,
                        }
                    )
                elif capacity <= 0 and occupied:
                    unrecorded_beds.append(
                        f"{dormitory['house__name']} · {dormitory['name']}: "
                        f"{_plural(occupied, 'boarder')} with 0 beds configured"
                    )
                cohort = _cohort_bucket(cohorts, dormitory["gender"])
                cohort_row = {
                    "house": dormitory["house__name"],
                    "dormitory": dormitory["name"],
                    "gender_label": _DORMITORY_GENDER_LABELS.get(
                        dormitory["gender"], "—"
                    ),
                    "capacity": capacity,
                    "placed": occupied,
                    "free": capacity - occupied,
                    "occupancy": occupancy,
                    "occupancy_display": f"{occupancy}%",
                    "state": state,
                    "tone": tone,
                    "rooms": [],
                }
                cohort["rows"].append(cohort_row)
                rows.append(
                    (
                        dormitory["house__name"],
                        dormitory["name"],
                        _DORMITORY_GENDER_LABELS.get(dormitory["gender"], "—"),
                        capacity,
                        occupied,
                        capacity - occupied,
                        f"{occupancy}%",
                        state,
                    )
                )
                for room in rooms_by_dormitory.get(dormitory["id"], []):
                    room_occupancy = (
                        round(room.occupied * 100 / room.capacity, 1)
                        if room.capacity
                        else 0
                    )
                    room_state, _room_tone = _placement_state(
                        room.capacity, room.occupied
                    )
                    cohort_row["rooms"].append(
                        {
                            "name": room.name,
                            "capacity": room.capacity,
                            "placed": room.occupied,
                            "free": room.capacity - room.occupied,
                            "occupancy_display": f"{room_occupancy}%",
                            "state": room_state,
                        }
                    )
                    rows.append(
                        (
                            room.dormitory.house.name,
                            room.dormitory.name,
                            room.name,
                            room.capacity,
                            room.occupied,
                            room.capacity - room.occupied,
                            f"{room_occupancy}%",
                            room_state,
                        )
                    )
                cohort_row["room_placed"] = sum(
                    room["placed"] for room in cohort_row["rooms"]
                )
            if unassigned_count:
                rows.append(
                    (
                        house["name"],
                        "Unassigned dormitory",
                        "—",
                        "—",
                        unassigned_count,
                        "—",
                        "—",
                        "Placement required",
                    )
                )
        occupancy = (
            round(total_assigned * 100 / total_capacity, 1) if total_capacity else 0
        )
        total_free = total_capacity - total_assigned

        cohort_groups = []
        for bucket in sorted(
            cohorts.values(), key=lambda item: (item["order"], item["label"])
        ):
            group_capacity = sum(row["capacity"] for row in bucket["rows"])
            group_placed = sum(row["placed"] for row in bucket["rows"])
            group_occupancy = (
                round(group_placed * 100 / group_capacity, 1) if group_capacity else 0
            )
            cohort_groups.append(
                {
                    "key": bucket["key"],
                    "label": bucket["label"],
                    "rows": bucket["rows"],
                    "subtotal": {
                        "capacity": group_capacity,
                        "placed": group_placed,
                        "free": group_capacity - group_placed,
                        "occupancy": group_occupancy,
                        "occupancy_display": f"{group_occupancy}%",
                    },
                    "rooms_recorded": sum(
                        room["placed"]
                        for row in bucket["rows"]
                        for room in row["rooms"]
                    ),
                }
            )

        # The verdict states the answer this report exists to give, before anyone
        # has to subtract a column or total a house by hand.
        free_parts = [
            f"{group['subtotal']['free']} {group['label'].lower()}'"
            for group in cohort_groups
            if group["rows"]
        ]
        headline = f"{total_free} free beds"
        if free_parts:
            headline += " — " + ", ".join(free_parts)
        headline += f" ({occupancy}% full)"
        notes = []
        if over_capacity_dormitories:
            notes.append(
                f"{_plural(over_capacity_dormitories, 'dormitory', 'dormitories')} over capacity"
            )
        else:
            notes.append("Nothing over capacity")
        if total_unassigned:
            notes.append(
                f"{_plural(total_unassigned, 'boarder')} waiting for a dormitory"
            )
        else:
            notes.append("Nobody waiting for a dormitory")
        if total_room_unassigned:
            notes.append(
                f"{_plural(total_room_unassigned, 'boarder')} in a dormitory without a room"
            )
        if total_bed_unassigned:
            notes.append(
                f"{_plural(total_bed_unassigned, 'boarder')} in a room without a bed"
            )

        awaiting_boarders = Student.objects.exclude(
            status=Student.EnrollmentStatus.COMPLETED
        ).filter(
            residency=Student.ResidencyStatus.BOARDING,
            dormitory__isnull=True,
        )
        if house_id is not None:
            awaiting_boarders = awaiting_boarders.filter(house_id=house_id)
        awaiting_boarders = _apply_campus_filter(
            awaiting_boarders, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
        )
        awaiting_students = [
            {
                "name": student.full_name,
                "house": student.house.name if student.house else "—",
                "admission_no": student.admission_no,
                "pk": str(student.pk),
            }
            for student in awaiting_boarders.select_related("house").order_by(
                "house__name", "full_name"
            )[:50]
        ]

        room_unassigned_boarders = Student.objects.exclude(
            status=Student.EnrollmentStatus.COMPLETED
        ).filter(
            residency=Student.ResidencyStatus.BOARDING,
            dormitory__isnull=False,
            room__isnull=True,
        )
        if house_id is not None:
            room_unassigned_boarders = room_unassigned_boarders.filter(house_id=house_id)
        room_unassigned_boarders = _apply_campus_filter(
            room_unassigned_boarders, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
        )
        room_unassigned_students = [
            {
                "name": student.full_name,
                "house": student.house.name if student.house else "—",
                "dormitory": student.dormitory.name if student.dormitory else "—",
                "admission_no": student.admission_no,
                "pk": str(student.pk),
            }
            for student in room_unassigned_boarders.select_related("house", "dormitory").order_by(
                "house__name", "full_name"
            )[:50]
        ]

        bed_unassigned_boarders = Student.objects.exclude(
            status=Student.EnrollmentStatus.COMPLETED
        ).filter(
            residency=Student.ResidencyStatus.BOARDING,
            dormitory__isnull=False,
            room__isnull=False,
            bed_number__isnull=True,
        )
        if house_id is not None:
            bed_unassigned_boarders = bed_unassigned_boarders.filter(house_id=house_id)
        bed_unassigned_boarders = _apply_campus_filter(
            bed_unassigned_boarders, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
        )
        bed_unassigned_students = [
            {
                "name": student.full_name,
                "house": student.house.name if student.house else "—",
                "dormitory": student.dormitory.name if student.dormitory else "—",
                "room": student.room.name if student.room else "—",
                "admission_no": student.admission_no,
                "pk": str(student.pk),
            }
            for student in bed_unassigned_boarders.select_related("house", "dormitory", "room").order_by(
                "house__name", "full_name"
            )[:50]
        ]

        attention = []
        if awaiting_students:
            attention.append(
                {
                    "label": "Awaiting a dormitory",
                    "tone": "bad",
                    "detail": f"{_plural(len(awaiting_students), 'boarder')} placed in a house with no dormitory",
                    "students": awaiting_students,
                }
            )
        if over_capacity:
            attention.append(
                {
                    "label": "Over capacity",
                    "tone": "bad",
                    "detail": "; ".join(
                        f"{item['house']} · {item['dormitory']} over capacity by {item['excess']}"
                        for item in over_capacity
                    ),
                    "students": [],
                }
            )
        if houses_without_beds:
            unrecorded_beds.extend(
                f"{item['house']}: {_plural(item['boarders'], 'boarder')} with no dormitory blocks configured"
                for item in houses_without_beds
            )
        if unrecorded_beds:
            attention.append(
                {
                    "label": "Beds unrecorded",
                    "tone": "bad",
                    "detail": "; ".join(unrecorded_beds),
                    "students": [],
                }
            )
        if total_room_unassigned:
            attention.append(
                {
                    "label": "Awaiting a room",
                    "tone": "watch",
                    "detail": f"{_plural(total_room_unassigned, 'boarder')} in a dormitory but not assigned to a room",
                    "students": room_unassigned_students,
                }
            )
        if total_bed_unassigned:
            attention.append(
                {
                    "label": "Awaiting a bed",
                    "tone": "watch",
                    "detail": f"{_plural(total_bed_unassigned, 'boarder')} in a room but not assigned to a bed",
                    "students": bed_unassigned_students,
                }
            )

        return {
            "title": "Boarding Occupancy & Placement",
            "ges_purpose": (
                "Macro-level GES boarding capacity ledger comparing approved dormitory "
                "block beds against placed boarders by gender cohort (Girls vs. Boys) "
                "to determine CSSPS intake ceilings and block-level congestion."
            ),
            "ges_audience": "Headmaster, Domestic Bursar & Senior Housemaster",
            "headers": (
                "House",
                "Dormitory",
                "Gender Block",
                "Beds",
                "Placed",
                "Free",
                "Fill",
                "State",
            ),
            "rows": [
                row
                for row in rows
                if row[2] in ("—", "Boys Dormitory", "Girls Dormitory")
            ],
            "cohort_groups": cohort_groups,
            "totals": {
                "capacity": total_capacity,
                "placed": total_assigned,
                "free": total_free,
                "occupancy": occupancy,
                "occupancy_display": f"{occupancy}%",
            },
            "verdict": {"headline": headline, "notes": notes},
            "attention": attention,
            "record_label": (
                f"{_plural(sum(len(group['rows']) for group in cohort_groups), 'dormitory', 'dormitories')}"
                f" · {_plural(total_boarders, 'boarder')}"
            ),
            "summary": (
                ("Boarders", total_boarders),
                ("Configured beds", total_capacity),
                ("Placed boarders", total_assigned),
                ("Awaiting dorm placement", total_unassigned),
                ("Awaiting room placement", total_room_unassigned),
                ("Awaiting bed assignment", total_bed_unassigned),
                ("Occupied capacity", f"{occupancy}%"),
                ("Free beds", total_free),
                ("Over-capacity dormitories", over_capacity_dormitories),
            ),
            "highlights": (
                "Capacity is based on configured dormitory block capacity and cannot include beds not recorded in the system.",
                "Gender cohorts (Girls vs. Boys blocks) are totaled separately because boarding beds are not interchangeable across gender.",
                "For room-level bunk slot vacancies use the Room Bed-Allocation Register; for student placement anomalies use the Placement Exception Queue.",
            ),
            "point_in_time": True,
        }

    if report_type == "attendance":
        sessions = RollCallSession.objects.exclude(
            status=RollCallSession.Status.VOIDED
        ).order_by("-date", "-created_at")
        if house_id is not None:
            sessions = sessions.filter(house_id=house_id)
        sessions = _apply_campus_filter(sessions, campus_id, "house__campus_id")
        if date_from:
            sessions = sessions.filter(date__gte=date_from)
        if date_to:
            sessions = sessions.filter(date__lte=date_to)
        if term_id:
            sessions = sessions.filter(academic_term_id=term_id)
        session_rows = sessions.values(
            "date",
            "house__name",
            "dormitory__name",
            "session_type",
            "status",
            "conducted_by__full_name",
        ).annotate(
            report_student_count=Count("entries"),
            report_present_count=Count(
                "entries", filter=Q(entries__status=RollCallEntry.Status.PRESENT)
            ),
            report_absent_count=Count(
                "entries", filter=Q(entries__status=RollCallEntry.Status.ABSENT)
            ),
            report_on_exeat_count=Count(
                "entries", filter=Q(entries__status=RollCallEntry.Status.ON_EXEAT)
            ),
            report_infirmary_count=Count(
                "entries", filter=Q(entries__status=RollCallEntry.Status.INFIRMARY)
            ),
            report_unmarked_count=Count(
                "entries", filter=Q(entries__status=RollCallEntry.Status.UNMARKED)
            ),
        )
        rows = []
        for session in session_rows:
            student_count = session["report_student_count"]
            present_count = session["report_present_count"]
            accounted_count = (
                present_count
                + session["report_on_exeat_count"]
                + session["report_infirmary_count"]
            )
            presence_rate = (
                round(present_count * 100 / student_count, 1)
                if student_count
                else 0
            )
            accounted_rate = (
                round(accounted_count * 100 / student_count, 1)
                if student_count
                else 0
            )
            status_label = _ROLL_CALL_STATUS_LABELS.get(
                session["status"],
                session["status"],
            )
            rows.append(
                (
                    session["date"],
                    session["house__name"],
                    session["dormitory__name"] or "All dormitories",
                    _ROLL_CALL_TYPE_LABELS.get(
                        session["session_type"], session["session_type"]
                    ),
                    status_label,
                    student_count,
                    present_count,
                    session["report_absent_count"],
                    session["report_on_exeat_count"],
                    session["report_infirmary_count"],
                    session["report_unmarked_count"],
                    f"{presence_rate}% present ({accounted_rate}% accounted)",
                    session["conducted_by__full_name"] or "—",
                )
            )
        absent_entries = RollCallEntry.objects.filter(
            status=RollCallEntry.Status.ABSENT,
        ).exclude(session__status=RollCallSession.Status.VOIDED)
        if house_id is not None:
            absent_entries = absent_entries.filter(session__house_id=house_id)
        absent_entries = _apply_campus_filter(
            absent_entries, campus_id, "session__house__campus_id"
        )
        if date_from:
            absent_entries = absent_entries.filter(session__date__gte=date_from)
        if date_to:
            absent_entries = absent_entries.filter(session__date__lte=date_to)
        if term_id:
            absent_entries = absent_entries.filter(session__academic_term_id=term_id)
        repeat_absence_rows = list(
            absent_entries.values(
                "student__full_name",
                "student__house__name",
                "student__dormitory__name",
            )
            .annotate(
                absence_count=Count("id", distinct=True),
                sessions_count=Count("session_id", distinct=True),
                confirmed_count=Count(
                    "id",
                    distinct=True,
                    filter=Q(
                        absence_follow_ups__status=RollCallAbsenceFollowUp.Status.CONFIRMED
                    ),
                ),
                pending_count=Count(
                    "id",
                    distinct=True,
                    filter=Q(absence_follow_ups__isnull=True)
                    | Q(
                        absence_follow_ups__status=RollCallAbsenceFollowUp.Status.PENDING
                    ),
                ),
            )
            .filter(absence_count__gte=2)
            .order_by("-absence_count", "student__full_name")
            .values_list(
                "student__full_name",
                "student__house__name",
                "student__dormitory__name",
                "absence_count",
                "sessions_count",
                "confirmed_count",
                "pending_count",
            )
        )
        incomplete_sessions = sum(
            1
            for row in rows
            if row[4] in {"In Progress", "Expired (Unfinished)"}
        )
        total_absent_marks = sum(row[7] for row in rows)
        return {
            "title": "Roll-call Attendance & Follow-up",
            "ges_purpose": (
                "Chronological dormitory muster execution register (Morning Inspection, "
                "Evening Lights-Out, and Special Musters) paired with the repeat-absence "
                "verification and truancy follow-up queue."
            ),
            "ges_audience": "Housemasters & Roll-Call Duty Tutors",
            "headers": (
                "Date",
                "House",
                "Dormitory",
                "Session",
                "Status",
                "Expected",
                "Present",
                "Absent",
                "On Exeat",
                "Infirmary",
                "Unmarked",
                "Attendance",
                "Conducted By",
            ),
            "rows": rows,
            "verdict": {
                "headline": (
                    f"{len(rows)} roll-call session(s) logged — {total_absent_marks} absence mark(s) across {len(repeat_absence_rows)} repeat-absence student(s)"
                    if rows
                    else "No roll-call sessions recorded in selected period"
                ),
                "notes": [
                    f"{incomplete_sessions} incomplete session(s) awaiting finalization",
                    f"{sum(row[10] for row in rows)} unmarked student entry(s)",
                    f"{len(repeat_absence_rows)} student(s) with 2+ absences requiring follow-up",
                ],
            },
            "summary": (
                ("Sessions", len(rows)),
                ("Incomplete sessions", incomplete_sessions),
                ("Sessions with absences", sum(1 for row in rows if row[7])),
                ("Students marked absent", total_absent_marks),
                ("Students not yet marked", sum(row[10] for row in rows)),
                ("Students with 2+ absences", len(repeat_absence_rows)),
            ),
            "sections": (
                {
                    "title": "Students with repeated roll-call absences",
                    "headers": (
                        "Student",
                        "House",
                        "Dormitory",
                        "Absences",
                        "Sessions",
                        "Confirmed Truancy",
                        "Pending Follow-up",
                    ),
                    "rows": repeat_absence_rows,
                },
            ),
            "highlights": (
                "Use sessions with absences as a follow-up queue; attendance records do not by themselves establish why a student was absent.",
                "Repeated absence means at least two entries marked Absent in the selected period; On Exeat and Infirmary statuses are not counted as absences.",
            ),
            "point_in_time": False,
        }

    if report_type == "exeats":
        exeats = Exeat.objects.all().order_by("-expected_departure")
        if house_id is not None:
            exeats = exeats.filter(student__house_id=house_id)
        exeats = _apply_campus_filter(
            exeats, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
        )
        if date_from:
            exeats = exeats.filter(expected_departure__date__gte=date_from)
        if date_to:
            exeats = exeats.filter(expected_departure__date__lte=date_to)
        if term_id:
            exeats = exeats.filter(academic_term_id=term_id)
        exeat_rows = exeats.values(
            "exeat_number",
            "student__full_name",
            "student__house__name",
            "exeat_type",
            "expected_departure",
            "expected_return",
            "status",
            actual_departure=F("movement__actual_departure"),
            actual_return=F("movement__actual_return"),
            reconciled_departure=F("reconciliation__actual_departure"),
            reconciled_return=F("reconciliation__actual_return"),
            reconciliation_outcome=F("reconciliation__outcome"),
        )
        rows = []
        house_compliance = {}
        now = timezone.now()
        for exeat in exeat_rows:
            actual_departure = (
                exeat["actual_departure"] or exeat["reconciled_departure"]
            )
            actual_return = exeat["actual_return"] or exeat["reconciled_return"]
            if exeat["status"] != Exeat.Status.APPROVED:
                state = _EXEAT_STATUS_LABELS.get(exeat["status"], exeat["status"])
            elif exeat["reconciliation_outcome"] == ExeatReconciliation.Outcome.UNUSED:
                state = "Pass Unused"
            elif actual_return:
                state = (
                    "Returned (Reconciled)"
                    if exeat["reconciliation_outcome"]
                    == ExeatReconciliation.Outcome.RETURNED
                    else "Returned"
                )
            elif (
                exeat["reconciliation_outcome"]
                == ExeatReconciliation.Outcome.STUDENT_OUT
            ):
                state = (
                    "OVERDUE (Reconciled)"
                    if now >= exeat["expected_return"]
                    else "Student Out (Reconciled)"
                )
            elif actual_departure:
                state = (
                    "OVERDUE (Student Out)"
                    if now >= exeat["expected_return"]
                    else "Active (Student Out)"
                )
            elif now >= exeat["expected_return"]:
                state = "Pass Unresolved"
            elif now >= exeat["expected_departure"]:
                state = "Departure Not Recorded"
            else:
                state = "Awaiting Departure"
            house_name = exeat["student__house__name"] or "Unassigned"
            rows.append(
                (
                    exeat["exeat_number"],
                    exeat["student__full_name"],
                    house_name,
                    _EXEAT_TYPE_LABELS.get(exeat["exeat_type"], exeat["exeat_type"]),
                    exeat["expected_departure"],
                    actual_departure or "Not logged",
                    exeat["expected_return"],
                    actual_return or "Not logged",
                    state,
                )
            )
            bucket = house_compliance.setdefault(
                house_name,
                {
                    "total": 0,
                    "departed": 0,
                    "returned": 0,
                    "unused": 0,
                    "unresolved": 0,
                },
            )
            bucket["total"] += 1
            if actual_departure:
                bucket["departed"] += 1
            if actual_return:
                bucket["returned"] += 1
            if state == "Pass Unused":
                bucket["unused"] += 1
            if state in {"Pass Unresolved", "Departure Not Recorded"}:
                bucket["unresolved"] += 1

        house_compliance_rows = [
            (
                h_name,
                stats["total"],
                stats["departed"],
                stats["returned"],
                stats["unused"],
                stats["unresolved"],
            )
            for h_name, stats in sorted(house_compliance.items())
        ]
        unresolved_count = sum(
            1
            for row in rows
            if row[8] in {"Pass Unresolved", "Departure Not Recorded"}
        )
        return {
            "title": "Exeat & Gate Compliance",
            "ges_purpose": (
                "Perimeter gate scan compliance and pass lifecycle ledger auditing "
                "whether approved exeat passes were physically scanned at the security "
                "gate on departure and return or required manual housemaster reconciliation."
            ),
            "ges_audience": "Security Gate Command & Housemasters",
            "headers": (
                "Pass",
                "Student",
                "House",
                "Type",
                "Scheduled Departure",
                "Recorded Departure",
                "Expected Return",
                "Recorded Return",
                "State",
            ),
            "rows": rows,
            "verdict": {
                "headline": (
                    f"{len(rows)} pass(es) audited — {unresolved_count} with unrecorded gate movement"
                    if rows
                    else "No exeat passes scheduled in selected period"
                ),
                "notes": [
                    f"{sum(1 for row in rows if row[5] != 'Not logged')} departure(s) logged at gate",
                    f"{sum(1 for row in rows if row[7] != 'Not logged')} return(s) logged at gate",
                    f"{unresolved_count} pass(es) awaiting gate reconciliation",
                ],
            },
            "summary": (
                ("Passes in period", len(rows)),
                (
                    "Movement not recorded",
                    sum(1 for row in rows if row[5] == "Not logged"),
                ),
                (
                    "Return not recorded",
                    sum(1 for row in rows if row[7] == "Not logged"),
                ),
                (
                    "Overdue",
                    sum(1 for row in rows if str(row[8]).startswith("OVERDUE")),
                ),
                ("Unresolved departure/return", unresolved_count),
            ),
            "sections": (
                {
                    "title": "Gate scan & reconciliation compliance by house",
                    "headers": (
                        "House",
                        "Passes",
                        "Departures Logged",
                        "Returns Logged",
                        "Marked Unused",
                        "Unresolved Scan",
                    ),
                    "rows": house_compliance_rows,
                },
            ),
            "highlights": (
                "Audits physical security gate checkout/check-in scan compliance against scheduled pass windows.",
                "Passes where a student did not travel should be reconciled as 'Pass Unused' so they do not remain unresolved.",
            ),
            "point_in_time": False,
        }

    incidents = _filter_student_scope(
        DisciplinaryRecord.objects.all(),
        student_scope,
    ).order_by("-created_at")
    if house_id is not None:
        incidents = incidents.filter(student__house_id=house_id)
    incidents = _apply_campus_filter(
        incidents, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if date_from:
        incidents = incidents.filter(created_at__date__gte=date_from)
    if date_to:
        incidents = incidents.filter(created_at__date__lte=date_to)
    if term_id:
        incidents = incidents.filter(academic_term_id=term_id)
    by_class = _groups_by_class()
    active_incidents = incidents.filter(corrected_at__isnull=True)
    incident_rows = incidents.values(
        "created_at",
        "student__full_name",
        "student__house__name",
        "student__dormitory__name",
        "student__class_group__name",
        "offense",
        "severity",
        "action_taken",
        "logged_by__full_name",
        "logged_by_name_snapshot",
        "corrected_at",
        "correction_note",
    )
    severity_breakdown = (
        active_incidents.values("severity")
        .annotate(incident_count=Count("id"))
        .order_by("severity")
    )
    offense_breakdown = (
        active_incidents.values("offense")
        .annotate(incident_count=Count("id"))
        .order_by("-incident_count", "offense")[:10]
    )
    repeat_students = (
        active_incidents.values(
            "student_id",
            "student__full_name",
            "student__house__name",
            "student__dormitory__name",
            "student__class_group__name",
        )
        .annotate(incident_count=Count("id"))
        .filter(incident_count__gte=2)
        .order_by("-incident_count", "student__full_name")
    )
    repeat_student_rows = [
        (
            student["student__full_name"],
            *_place(student, by_class),
            student["incident_count"],
        )
        for student in repeat_students
    ]
    severity_counts = {
        _SEVERITY_LABELS.get(item["severity"], item["severity"]): item["incident_count"]
        for item in severity_breakdown
    }
    offense_rows = [
        (item["offense"], item["incident_count"]) for item in offense_breakdown
    ]
    monthly_trend_rows = [
        (
            f'{item["created_at__year"]}-{item["created_at__month"]:02d}',
            item["incident_count"],
            item["student_count"],
            item["major_count"],
            item["critical_count"],
        )
        for item in active_incidents.values(
            "created_at__year",
            "created_at__month",
        )
        .annotate(
            incident_count=Count("id"),
            student_count=Count("student_id", distinct=True),
            major_count=Count(
                "id", filter=Q(severity=DisciplinaryRecord.Severity.MAJOR)
            ),
            critical_count=Count(
                "id", filter=Q(severity=DisciplinaryRecord.Severity.CRITICAL)
            ),
        )
        .order_by("created_at__year", "created_at__month")
    ]
    incident_count = incidents.count()
    active_incident_total = active_incidents.count()
    distinct_student_count = incidents.values("student_id").distinct().count()
    repeated_student_count = repeat_students.count()
    rows = [
        (
            incident["created_at"],
            incident["student__full_name"],
            *_place(incident, by_class),
            incident["offense"],
            _SEVERITY_LABELS.get(incident["severity"], incident["severity"]),
            incident["action_taken"],
            incident["logged_by__full_name"]
            or incident["logged_by_name_snapshot"]
            or "—",
            (
                f"Corrected {incident['corrected_at']}: {incident['correction_note']}"
                if incident["corrected_at"]
                else "Active"
            ),
        )
        for incident in incident_rows
    ]
    return {
        "title": "Disciplinary Trends & Committee Review",
        "ges_purpose": (
            "Official GES School Disciplinary Committee case docket and chronological "
            "infraction register tracking offense categories, severity tiers (Minor, "
            "Major, Critical), sanctions applied, and repeat-offender caseloads."
        ),
        "ges_audience": (
            "GES Disciplinary Committee and Guidance & Counselling"
            if by_class
            else "GES Disciplinary Committee, Guidance & Counselling & Senior Housemaster"
        ),
        "headers": (
            "Logged",
            "Student",
            *_place_headers(by_class),
            "Incident",
            "Severity",
            "Action Taken",
            "Reported By",
            "Record Status",
        ),
        "rows": rows,
        "verdict": {
            "headline": (
                f"{active_incident_total} active disciplinary case(s) across {distinct_student_count} student(s)"
                if incident_count > 0
                else "Zero disciplinary infractions recorded in selected period"
            ),
            "notes": [
                f"{severity_counts.get('Critical Infraction', 0)} Critical, {severity_counts.get('Major Offense', 0)} Major, {severity_counts.get('Minor Offense', 0)} Minor",
                f"{repeated_student_count} repeat offender(s) (2+ active incidents)",
                f"{incident_count - active_incident_total} corrected/expunged record(s)",
            ],
        },
        "summary": (
            ("Recorded incidents", incident_count),
            ("Active incidents", active_incident_total),
            ("Corrected records", incident_count - active_incident_total),
            ("Students with incidents", distinct_student_count),
            ("Students with 2+ recorded incidents", repeated_student_count),
            ("Minor", severity_counts.get("Minor Offense", 0)),
            ("Major", severity_counts.get("Major Offense", 0)),
            ("Critical", severity_counts.get("Critical Infraction", 0)),
        ),
        "sections": (
            {
                "title": "Incidents by month",
                "headers": (
                    "Month",
                    "Recorded incidents",
                    "Students",
                    "Major",
                    "Critical",
                ),
                "rows": monthly_trend_rows,
            },
            {
                "title": "Students with multiple recorded incidents",
                "headers": ("Student", *_place_headers(by_class), "Recorded incidents"),
                "rows": repeat_student_rows,
            },
            {
                "title": "Most frequently recorded incident descriptions",
                "headers": ("Incident description", "Recorded cases"),
                "rows": offense_rows,
            },
        ),
        "highlights": (
            "Repeated incidents are students with at least two records in the selected period.",
            "The system records actions taken but not intervention outcomes, so these figures cannot show whether an intervention was effective.",
            "Incident descriptions are free text; similar cases may use different wording.",
        ),
        "point_in_time": False,
    }


def _resolve_report_period(terms=(), date_from=None, date_to=None):
    start = min((term.start_date for term in terms), default=date_from)
    end = max((term.end_date for term in terms), default=date_to)
    if date_from is not None and (start is None or date_from > start):
        start = date_from
    if date_to is not None and (end is None or date_to < end):
        end = date_to
    return start, end


def get_boarding_kpi_pack(
    house_id=None, term=None, date_from=None, date_to=None, campus_id=None, terms=()
):
    """Build a scoped boarding and student-welfare KPI pack.

    Pass ``terms`` instead of ``term`` to total several calendars together.
    """
    now = timezone.now()
    if term is not None:
        terms = (term,)
    start, end = _resolve_report_period(terms, date_from, date_to)

    student_scope_qs = Student.objects.exclude(
        status=Student.EnrollmentStatus.COMPLETED
    )
    if house_id is not None:
        student_scope_qs = student_scope_qs.filter(house_id=house_id)
    student_scope_qs = _apply_campus_filter(
        student_scope_qs, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
    )

    boarding_q = Q(residency=Student.ResidencyStatus.BOARDING)
    student_counts = student_scope_qs.aggregate(
        total_boarders=Count("id", filter=boarding_q),
        placed_boarders=Count("id", filter=boarding_q & Q(dormitory__isnull=False)),
        awaiting_dorm=Count("id", filter=boarding_q & Q(dormitory__isnull=True)),
        awaiting_room=Count(
            "id",
            filter=boarding_q & Q(dormitory__isnull=False, room__isnull=True),
        ),
        awaiting_bed=Count(
            "id",
            filter=boarding_q
            & Q(dormitory__isnull=False, room__isnull=False, bed_number__isnull=True),
        ),
        day_student_count=Count("id", filter=Q(residency=Student.ResidencyStatus.DAY)),
    )
    total_boarders = student_counts["total_boarders"] or 0
    placed_boarders = student_counts["placed_boarders"] or 0
    awaiting_dorm = student_counts["awaiting_dorm"] or 0
    awaiting_room = student_counts["awaiting_room"] or 0
    awaiting_bed = student_counts["awaiting_bed"] or 0
    day_student_count = student_counts["day_student_count"] or 0

    dormitories = Dormitory.objects.all()
    if house_id is not None:
        dormitories = dormitories.filter(house_id=house_id)
    dormitories = _apply_campus_filter(dormitories, campus_id, "house__campus_id")
    dorm_rows = list(
        dormitories.annotate(
            occupied=Count(
                "boarders",
                filter=Q(
                    boarders__residency=Student.ResidencyStatus.BOARDING,
                    boarders__status__in=(
                        Student.EnrollmentStatus.ENROLLED,
                        Student.EnrollmentStatus.APPROVED,
                        Student.EnrollmentStatus.IN_PROGRESS,
                    ),
                ),
            )
        ).values("capacity", "occupied")
    )
    configured_beds = sum(row["capacity"] for row in dorm_rows)
    over_capacity_dorms = sum(
        1 for row in dorm_rows if row["occupied"] > row["capacity"]
    )
    occupancy = (
        round(placed_boarders * 100 / configured_beds, 1) if configured_beds else 0
    )

    exeats = Exeat.objects.all()
    if house_id is not None:
        exeats = exeats.filter(student__house_id=house_id)
    exeats = _apply_campus_filter(
        exeats, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if terms:
        exeats = exeats.filter(academic_term__in=terms)
    if start is not None:
        exeats = exeats.filter(expected_departure__date__gte=start)
    if end is not None:
        exeats = exeats.filter(expected_departure__date__lte=end)
    exeat_type_agg = list(
        exeats.values("exeat_type")
        .annotate(
            count=Count("id"),
            pending=Count("id", filter=Q(status=Exeat.Status.PENDING)),
            approved=Count("id", filter=Q(status=Exeat.Status.APPROVED)),
            rejected=Count("id", filter=Q(status=Exeat.Status.REJECTED)),
        )
        .order_by("-count", "exeat_type")
    )
    exeat_total = sum(row["count"] for row in exeat_type_agg)
    exeat_pending = sum(row["pending"] for row in exeat_type_agg)
    exeat_approved = sum(row["approved"] for row in exeat_type_agg)
    exeat_rejected = sum(row["rejected"] for row in exeat_type_agg)
    exeat_type_rows = [
        (
            _EXEAT_TYPE_LABELS.get(row["exeat_type"], row["exeat_type"]),
            row["count"],
        )
        for row in exeat_type_agg
    ]

    active_qs = Exeat.objects.filter(status=Exeat.Status.APPROVED).filter(
        Q(
            movement__actual_departure__isnull=False,
            movement__actual_return__isnull=True,
        )
        | Q(
            reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            reconciliation__actual_return__isnull=True,
        )
    )
    if house_id is not None:
        active_qs = active_qs.filter(student__house_id=house_id)
    active_qs = _apply_campus_filter(
        active_qs, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    active_counts = active_qs.aggregate(
        active_out=Count("id", distinct=True),
        overdue=Count("id", filter=Q(expected_return__lte=now), distinct=True),
    )
    active_out = active_counts["active_out"] or 0
    overdue = active_counts["overdue"] or 0

    sessions = RollCallSession.objects.filter(status=RollCallSession.Status.COMPLETED)
    if house_id is not None:
        sessions = sessions.filter(house_id=house_id)
    sessions = _apply_campus_filter(sessions, campus_id, "house__campus_id")
    if terms:
        sessions = sessions.filter(academic_term__in=terms)
    if start is not None:
        sessions = sessions.filter(date__gte=start)
    if end is not None:
        sessions = sessions.filter(date__lte=end)

    incidents = DisciplinaryRecord.objects.all()
    if house_id is not None:
        incidents = incidents.filter(student__house_id=house_id)
    incidents = _apply_campus_filter(
        incidents, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if terms:
        incidents = incidents.filter(academic_term__in=terms)
    if start is not None:
        incidents = incidents.filter(created_at__date__gte=start)
    if end is not None:
        incidents = incidents.filter(created_at__date__lte=end)
    active_incidents = incidents.filter(corrected_at__isnull=True)
    severity_agg = list(
        active_incidents.values("severity")
        .annotate(count=Count("id"))
        .order_by("severity")
    )
    active_incident_count = sum(row["count"] for row in severity_agg)
    severity_rows = [
        (
            _SEVERITY_LABELS.get(row["severity"], row["severity"]),
            row["count"],
        )
        for row in severity_agg
    ]
    if active_incident_count > 0:
        student_incident_counts = list(
            active_incidents.values("student_id").annotate(incident_count=Count("id"))
        )
        students_with_incidents = len(student_incident_counts)
        repeat_students = sum(
            1 for row in student_incident_counts if row["incident_count"] >= 2
        )
    else:
        students_with_incidents = 0
        repeat_students = 0

    attendance_by_house = list(
        sessions.values("house__name")
        .annotate(
            expected=Count("entries"),
            present=Count(
                "entries", filter=Q(entries__status=RollCallEntry.Status.PRESENT)
            ),
        )
        .order_by("house__name")
    )
    expected_marks = sum(row["expected"] for row in attendance_by_house)
    present_marks = sum(row["present"] for row in attendance_by_house)
    attendance_rate = (
        round(present_marks * 100 / expected_marks, 1) if expected_marks else 0
    )
    attendance_rows = [
        (
            row["house__name"],
            row["expected"],
            row["present"],
            f'{round(row["present"] * 100 / row["expected"], 1) if row["expected"] else 0}%',
        )
        for row in attendance_by_house
    ]

    capacity_exceptions = DormitoryCapacityException.objects.select_related(
        "dormitory__house", "approved_by"
    ).filter(cancelled_at__isnull=True)
    if house_id is not None:
        capacity_exceptions = capacity_exceptions.filter(dormitory__house_id=house_id)
    capacity_exceptions = _apply_campus_filter(
        capacity_exceptions, campus_id, "dormitory__house__campus_id"
    )
    if start is not None:
        capacity_exceptions = capacity_exceptions.filter(ends_at__date__gte=start)
    if end is not None:
        capacity_exceptions = capacity_exceptions.filter(starts_at__date__lte=end)
    exception_list = list(capacity_exceptions.order_by("-starts_at")[:101])
    if len(exception_list) <= 100:
        active_exception_count = sum(
            1 for exc in exception_list if exc.starts_at <= now <= exc.ends_at
        )
    else:
        active_exception_count = capacity_exceptions.filter(
            starts_at__lte=now, ends_at__gte=now
        ).count()
    capacity_exception_rows = [
        (
            exception.dormitory.house.name,
            exception.dormitory.name,
            f"+{exception.additional_capacity}",
            timezone.localtime(exception.starts_at).strftime("%d %b %Y %H:%M"),
            timezone.localtime(exception.ends_at).strftime("%d %b %Y %H:%M"),
            (
                (
                    exception.approved_by.get_full_name()
                    or exception.approved_by.get_username()
                )
                if exception.approved_by
                else "—"
            ),
            exception.reason,
        )
        for exception in exception_list[:100]
    ]

    return {
        "title": "Boarding Termly KPI Pack",
        "ges_purpose": (
            "Executive termly boarding governance briefing for the Headmaster, "
            "Board of Governors, GES Directorate, and PTA summarizing school-wide "
            "capacity, attendance, leave volume, discipline, and capacity exceptions."
        ),
        "ges_audience": "Headmaster, Board of Governors, GES Directorate & PTA Executive",
        "layout": "boarding_kpi",
        "point_in_time": False,
        "kpi_tiles": (
            ("Boarders", total_boarders, "indigo"),
            ("Day students", day_student_count, "indigo"),
            ("Configured beds", configured_beds, "sky"),
            ("Occupancy", f"{occupancy}%", "emerald"),
            ("Awaiting dorm placement", awaiting_dorm, "amber"),
            ("Awaiting room placement", awaiting_room, "amber"),
            ("Awaiting bed assignment", awaiting_bed, "amber"),
            ("Over-capacity dormitories", over_capacity_dorms, "rose"),
            ("Active capacity exceptions", active_exception_count, "amber"),
            ("Currently out", active_out, "sky"),
            ("Overdue returns", overdue, "rose"),
            ("Exeats in period", exeat_total, "violet"),
            ("Attendance", f"{attendance_rate}%", "emerald"),
            ("Active incidents", active_incident_count, "rose"),
            ("Students with incidents", students_with_incidents, "violet"),
            ("Repeat students (2+)", repeat_students, "amber"),
        ),
        "sections": (
            {
                "title": "Exeats by type",
                "headers": ("Exeat type", "Passes"),
                "rows": exeat_type_rows,
            },
            {
                "title": "Attendance by house",
                "headers": ("House", "Marks expected", "Present", "Attendance"),
                "rows": attendance_rows,
            },
            {
                "title": "Active conduct by severity",
                "headers": ("Severity", "Active cases"),
                "rows": severity_rows,
            },
            {
                "title": "Dormitory capacity exceptions (weekly review)",
                "headers": (
                    "House",
                    "Dormitory",
                    "Extra places",
                    "Starts",
                    "Ends",
                    "Approved by",
                    "Reason",
                ),
                "rows": capacity_exception_rows,
            },
        ),
        "highlights": (
            f"Exeats: {exeat_pending} pending, {exeat_approved} approved, "
            f"{exeat_rejected} rejected in the selected period.",
            "Occupancy compares placed boarders against configured dormitory capacity.",
            "Attendance counts completed roll calls only; Present ÷ Expected marks.",
            (
                f"{active_exception_count} time-bound dormitory capacity exception(s) "
                "are active now. Review exceptions weekly and do not make them permanent."
            ),
        ),
        "record_count": total_boarders,
    }


def _student_cohort_meta(student):
    level = getattr(student.level, "label", str(student.level or "—"))
    gender = student.get_gender_display() if hasattr(student, "get_gender_display") else student.gender
    return f"{student.admission_no} · {level} · {gender}"


def _placement_exception_report(house_id=None, campus_id=None):
    boarders = Student.objects.exclude(
        status=Student.EnrollmentStatus.COMPLETED
    ).filter(residency=Student.ResidencyStatus.BOARDING)
    if house_id is not None:
        boarders = boarders.filter(house_id=house_id)
    boarders = _apply_campus_filter(
        boarders, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
    )

    rows = []
    house_anomalies = {}

    def _bump_house(house_name, key):
        bucket = house_anomalies.setdefault(
            house_name,
            {"no_dorm": 0, "no_room": 0, "no_bed": 0, "other": 0},
        )
        bucket[key] += 1

    unplaced = boarders.filter(dormitory__isnull=True).select_related(
        "house", "class_group"
    )
    for student in unplaced:
        h_name = student.house.name if student.house else "Unassigned"
        _bump_house(h_name, "no_dorm")
        rows.append(
            (
                "Unplaced boarder",
                h_name,
                "No dormitory",
                student.full_name,
                _student_cohort_meta(student),
                "Assign dormitory, room & bed",
            )
        )

    roomless = boarders.filter(
        dormitory__isnull=False, room__isnull=True
    ).select_related("house", "dormitory", "class_group")
    for student in roomless:
        h_name = student.house.name if student.house else "Unassigned"
        _bump_house(h_name, "no_room")
        rows.append(
            (
                "Room not assigned",
                h_name,
                student.dormitory.name,
                student.full_name,
                _student_cohort_meta(student),
                "Assign room & bed slot in block",
            )
        )

    bedless = boarders.filter(
        dormitory__isnull=False, room__isnull=False, bed_number__isnull=True
    ).select_related("house", "dormitory", "room", "class_group")
    for student in bedless:
        h_name = student.house.name if student.house else "Unassigned"
        _bump_house(h_name, "no_bed")
        rows.append(
            (
                "Bed not assigned",
                h_name,
                f"{student.dormitory.name} / {student.room.name}",
                student.full_name,
                _student_cohort_meta(student),
                "Assign specific bunk slot number",
            )
        )

    mismatches = (
        boarders.filter(dormitory__isnull=False)
        .filter(Q(house__isnull=True) | ~Q(house_id=F("dormitory__house_id")))
        .select_related("house", "dormitory", "dormitory__house", "class_group")
    )
    for student in mismatches:
        h_name = student.house.name if student.house else "Unassigned"
        _bump_house(h_name, "other")
        rows.append(
            (
                "House/dormitory mismatch",
                h_name,
                f"{student.dormitory.name} ({student.dormitory.house.name})",
                student.full_name,
                _student_cohort_meta(student),
                "Realign student house or dormitory block",
            )
        )

    day_misassigned = (
        Student.objects.exclude(status=Student.EnrollmentStatus.COMPLETED)
        .filter(
            residency=Student.ResidencyStatus.DAY,
        )
        .exclude(dormitory__isnull=True)
        .select_related("house", "dormitory", "class_group")
    )
    if house_id is not None:
        day_misassigned = day_misassigned.filter(house_id=house_id)
    day_misassigned = _apply_campus_filter(
        day_misassigned, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
    )
    for student in day_misassigned:
        h_name = student.house.name if student.house else "Unassigned"
        _bump_house(h_name, "other")
        rows.append(
            (
                "Day student in dormitory",
                h_name,
                student.dormitory.name,
                student.full_name,
                _student_cohort_meta(student),
                "Clear boarding placement or switch to Boarder",
            )
        )

    dormitories = Dormitory.objects.select_related("house").annotate(
        occupied=Count(
            "boarders",
            filter=Q(
                boarders__residency=Student.ResidencyStatus.BOARDING,
                boarders__status__in=(
                    Student.EnrollmentStatus.ENROLLED,
                    Student.EnrollmentStatus.APPROVED,
                    Student.EnrollmentStatus.IN_PROGRESS,
                ),
            ),
        )
    )
    if house_id is not None:
        dormitories = dormitories.filter(house_id=house_id)
    dormitories = _apply_campus_filter(dormitories, campus_id, "house__campus_id")
    over_dorms = dormitories.filter(occupied__gt=F("capacity"))
    for dormitory in over_dorms:
        _bump_house(dormitory.house.name, "other")
        rows.append(
            (
                "Over-capacity dormitory",
                dormitory.house.name,
                dormitory.name,
                f"{dormitory.occupied}/{dormitory.capacity}",
                f"+{dormitory.occupied - dormitory.capacity} over ceiling",
                "Rebalance boarders or log capacity exception",
            )
        )

    rooms = DormitoryRoom.objects.select_related(
        "dormitory", "dormitory__house"
    ).annotate(
        occupied=Count(
            "students",
            filter=Q(
                students__residency=Student.ResidencyStatus.BOARDING,
                students__status__in=(
                    Student.EnrollmentStatus.ENROLLED,
                    Student.EnrollmentStatus.APPROVED,
                    Student.EnrollmentStatus.IN_PROGRESS,
                ),
            ),
        )
    )
    if house_id is not None:
        rooms = rooms.filter(dormitory__house_id=house_id)
    rooms = _apply_campus_filter(rooms, campus_id, "dormitory__house__campus_id")
    over_rooms = rooms.filter(occupied__gt=F("capacity"))
    for room in over_rooms:
        _bump_house(room.dormitory.house.name, "other")
        rows.append(
            (
                "Over-capacity room",
                room.dormitory.house.name,
                f"{room.dormitory.name} / {room.name}",
                f"{room.occupied}/{room.capacity}",
                f"+{room.occupied - room.capacity} over room beds",
                "Move excess occupants to vacant rooms",
            )
        )

    house_anomaly_rows = [
        (
            h_name,
            counts["no_dorm"],
            counts["no_room"],
            counts["no_bed"],
            counts["other"],
            counts["no_dorm"]
            + counts["no_room"]
            + counts["no_bed"]
            + counts["other"],
        )
        for h_name, counts in sorted(house_anomalies.items())
    ]

    return {
        "title": "Placement Exception Queue",
        "ges_purpose": (
            "Actionable student-level boarding placement anomaly queue identifying "
            "boarders missing a dormitory, room, or bunk slot, cross-house dormitory "
            "mismatches, and day students erroneously occupying boarding beds."
        ),
        "ges_audience": "Senior Housemaster & Housemasters",
        "headers": (
            "Exception",
            "House",
            "Location",
            "Detail",
            "Cohort / Metric",
            "Required Action",
        ),
        "rows": rows,
        "summary": (
            ("Unplaced boarders", unplaced.count()),
            ("Rooms not assigned", roomless.count()),
            ("Beds not assigned", bedless.count()),
            ("House/dormitory mismatches", mismatches.count()),
            ("Day students in dormitory", day_misassigned.count()),
            ("Over-capacity dormitories", over_dorms.count()),
            ("Over-capacity rooms", over_rooms.count()),
            ("Total exceptions", len(rows)),
        ),
        "verdict": {
            "headline": (
                f"{len(rows)} placement exception(s) requiring attention"
                if rows
                else "All boarders placed with valid room and bed assignments"
            ),
            "notes": (
                [
                    f"{unplaced.count()} without dormitory",
                    f"{roomless.count()} without room",
                    f"{bedless.count()} without bed",
                    f"{over_dorms.count()} over-capacity dorms",
                ]
                if rows
                else ["All dormitories and rooms within capacity."]
            ),
        },
        "sections": (
            {
                "title": "Placement anomalies by house & category",
                "headers": (
                    "House",
                    "No Dormitory",
                    "No Room",
                    "No Bed Slot",
                    "Mismatches / Over-Cap",
                    "Total Anomalies",
                ),
                "rows": house_anomaly_rows,
            },
        ),
        "highlights": (
            "Each row is one action item; resolve by editing placement on the student record or House Roster workspace.",
            "Over-capacity counts students beyond a dormitory or room's configured capacity.",
        ),
        "point_in_time": True,
    }


def _attendance_league_report(
    house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None
):
    all_sessions = RollCallSession.objects.exclude(
        status=RollCallSession.Status.VOIDED
    )
    if house_id is not None:
        all_sessions = all_sessions.filter(house_id=house_id)
    all_sessions = _apply_campus_filter(all_sessions, campus_id, "house__campus_id")
    if date_from:
        all_sessions = all_sessions.filter(date__gte=date_from)
    if date_to:
        all_sessions = all_sessions.filter(date__lte=date_to)
    if term_id:
        all_sessions = all_sessions.filter(academic_term_id=term_id)

    sessions = all_sessions.filter(status=RollCallSession.Status.COMPLETED)
    incomplete_by_house = dict(
        all_sessions.filter(status=RollCallSession.Status.IN_PROGRESS)
        .values("house__name")
        .annotate(count=Count("id", distinct=True))
        .values_list("house__name", "count")
    )

    aggregates = sessions.values("house__name").annotate(
        session_count=Count("id", distinct=True),
        expected=Count("entries"),
        present=Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.PRESENT)
        ),
        absent=Count("entries", filter=Q(entries__status=RollCallEntry.Status.ABSENT)),
        on_exeat=Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.ON_EXEAT)
        ),
        infirmary=Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.INFIRMARY)
        ),
        activity=Count(
            "entries",
            filter=Q(entries__status=RollCallEntry.Status.OFFICIAL_ACTIVITY),
        ),
        unmarked=Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.UNMARKED)
        ),
    )
    ranked = []
    for row in aggregates:
        expected = row["expected"] or 0
        rate = round(row["present"] * 100 / expected, 1) if expected else 0
        ranked.append((row, rate))
    ranked.sort(key=lambda item: (-item[1], item[0]["house__name"] or ""))

    rows = [
        (
            rank,
            row["house__name"] or "Unassigned",
            row["session_count"],
            row["expected"],
            row["present"],
            row["absent"],
            row["on_exeat"],
            row["infirmary"],
            row["activity"],
            row["unmarked"],
            f"{rate}%",
        )
        for rank, (row, rate) in enumerate(ranked, start=1)
    ]
    governance_rows = []
    for row, _rate in ranked:
        h_name = row["house__name"] or "Unassigned"
        completed_c = row["session_count"]
        incomplete_c = incomplete_by_house.get(row["house__name"], 0)
        total_s = completed_c + incomplete_c
        comp_rate = round(completed_c * 100 / total_s, 1) if total_s else 0
        expected = row["expected"] or 0
        absent_rate = round(row["absent"] * 100 / expected, 1) if expected else 0
        excused_c = row["on_exeat"] + row["infirmary"] + row["activity"]
        excused_rate = round(excused_c * 100 / expected, 1) if expected else 0
        governance_rows.append(
            (
                h_name,
                completed_c,
                incomplete_c,
                f"{comp_rate}%",
                f"{excused_rate}%",
                f"{absent_rate}%",
            )
        )

    total_expected = sum(row[3] for row in rows)
    total_present = sum(row[4] for row in rows)
    overall = round(total_present * 100 / total_expected, 1) if total_expected else 0

    return {
        "title": "House Attendance League",
        "ges_purpose": (
            "Inter-house roll-call governance benchmark ranking boarding houses "
            "by muster attendance rate, session completion reliability, authorized "
            "leave share, and unexcused absence rate."
        ),
        "ges_audience": "Headmaster & Senior Housemaster",
        "headers": (
            "Rank",
            "House",
            "Sessions",
            "Expected",
            "Present",
            "Absent",
            "On Exeat",
            "Infirmary",
            "Activity",
            "Unmarked",
            "Attendance",
        ),
        "rows": rows,
        "summary": (
            ("Houses ranked", len(rows)),
            ("Completed sessions", sum(row[2] for row in rows)),
            ("Attendance overall", f"{overall}%"),
            ("Highest", f"{rows[0][1]} ({rows[0][10]})" if rows else "—"),
            ("Lowest", f"{rows[-1][1]} ({rows[-1][10]})" if rows else "—"),
        ),
        "verdict": {
            "headline": (
                f"Overall attendance {overall}% across {len(rows)} houses"
                if rows
                else "No completed roll-call sessions recorded"
            ),
            "notes": (
                [
                    f"Highest: {rows[0][1]} ({rows[0][10]})",
                    f"Lowest: {rows[-1][1]} ({rows[-1][10]})",
                    f"{sum(row[2] for row in rows)} completed sessions",
                ]
                if rows
                else ["Complete roll-call sessions to rank houses."]
            ),
        },
        "sections": (
            {
                "title": "Roll-call session completion & absence ratio by house",
                "headers": (
                    "House",
                    "Completed Sessions",
                    "Incomplete Sessions",
                    "Session Completion",
                    "Authorized Leave Share",
                    "Unexcused Absence Rate",
                ),
                "rows": governance_rows,
            },
        ),
        "highlights": (
            "Attendance = Present marks / Expected marks across completed roll calls only.",
            "Houses with no completed roll-call records in the period are not ranked.",
        ),
        "point_in_time": False,
    }


def _overdue_register_report(house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None):
    now = timezone.now()
    exeats = Exeat.objects.filter(status=Exeat.Status.APPROVED)
    if house_id is not None:
        exeats = exeats.filter(student__house_id=house_id)
    exeats = _apply_campus_filter(
        exeats, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if term_id:
        exeats = exeats.filter(academic_term_id=term_id)

    if date_from or date_to:
        in_period = Q()
        if date_from:
            in_period &= Q(expected_return__date__gte=date_from)
        if date_to:
            in_period &= Q(expected_return__date__lte=date_to)
        still_out = (
            Q(
                movement__actual_departure__isnull=False,
                movement__actual_return__isnull=True,
            )
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
        ) & Q(expected_return__lte=now)
        exeats = exeats.filter(in_period | still_out)

    incident_status_labels = dict(LateReturnIncident.Status.choices)
    records = exeats.values(
        "exeat_number",
        "student__full_name",
        "student__house__name",
        "student__guardian__phone_number",
        "exeat_type",
        "expected_return",
        actual_departure=F("movement__actual_departure"),
        actual_return=F("movement__actual_return"),
        reconciled_departure=F("reconciliation__actual_departure"),
        reconciled_return=F("reconciliation__actual_return"),
        reconciliation_outcome=F("reconciliation__outcome"),
        incident_status=F("late_return_incident__status"),
    )
    rows = []
    house_breaches = {}
    overdue_now = 0
    late_returned = 0
    max_late = 0.0
    for exeat in records:
        expected_return = exeat["expected_return"]
        actual_return = exeat["actual_return"] or exeat["reconciled_return"]
        departed = exeat["actual_departure"] or exeat["reconciled_departure"]
        is_out = (departed is not None and actual_return is None) or (
            exeat["reconciliation_outcome"] == ExeatReconciliation.Outcome.STUDENT_OUT
            and actual_return is None
        )

        if is_out and expected_return and now >= expected_return:
            hours_late = round((now - expected_return).total_seconds() / 3600, 1)
            state = "OVERDUE - still out"
            overdue_now += 1
        elif (
            departed is not None
            and actual_return
            and expected_return
            and actual_return > expected_return
        ):
            hours_late = round(
                (actual_return - expected_return).total_seconds() / 3600, 1
            )
            state = "Returned late"
            late_returned += 1
        else:
            continue

        max_late = max(max_late, hours_late)
        house_name = exeat["student__house__name"] or "Unassigned"
        raw_inc_status = exeat["incident_status"]
        inc_label = (
            incident_status_labels.get(raw_inc_status, raw_inc_status)
            if raw_inc_status
            else "No incident logged"
        )
        guardian_phone = exeat["student__guardian__phone_number"] or "No phone on file"
        row = (
            exeat["exeat_number"],
            exeat["student__full_name"],
            house_name,
            _EXEAT_TYPE_LABELS.get(exeat["exeat_type"], exeat["exeat_type"]),
            expected_return,
            actual_return or "Still out",
            f"{hours_late}h",
            state,
            inc_label,
            guardian_phone,
        )
        rows.append(row)
        bucket = house_breaches.setdefault(
            house_name,
            {"overdue": 0, "late": 0, "max_delay": 0.0, "open_incidents": 0},
        )
        if state.startswith("OVERDUE"):
            bucket["overdue"] += 1
        else:
            bucket["late"] += 1
        bucket["max_delay"] = max(bucket["max_delay"], hours_late)
        if raw_inc_status in (
            LateReturnIncident.Status.OPEN,
            LateReturnIncident.Status.INVESTIGATING,
        ):
            bucket["open_incidents"] += 1

    rows.sort(key=lambda row: row[4])
    house_breach_rows = [
        (
            h_name,
            stats["overdue"],
            stats["late"],
            stats["overdue"] + stats["late"],
            f"{stats['max_delay']}h",
            stats["open_incidents"],
        )
        for h_name, stats in sorted(house_breaches.items())
    ]

    return {
        "title": "Overdue & Late-Return Register",
        "ges_purpose": (
            "High-priority AWOL safeguarding and late-return escalation register "
            "tracking boarders currently overdue off-campus and completed late returns "
            "alongside formal Late-Return Incident investigation status and guardian contact."
        ),
        "ges_audience": "Senior Housemaster, Housemasters & Disciplinary Committee",
        "headers": (
            "Pass",
            "Student",
            "House",
            "Type",
            "Expected Return",
            "Recorded Return",
            "Delay",
            "State",
            "Incident Case",
            "Guardian Contact",
        ),
        "rows": rows,
        "summary": (
            ("Currently overdue (still out)", overdue_now),
            ("Returned late in period", late_returned),
            ("Total exceptions", len(rows)),
            ("Maximum delay", f"{max_late}h" if rows else "—"),
        ),
        "verdict": {
            "headline": (
                f"{overdue_now} student(s) currently overdue off campus"
                if overdue_now > 0
                else (
                    f"{late_returned} late return(s) recorded in period"
                    if late_returned > 0
                    else "Zero overdue passes or late returns recorded"
                )
            ),
            "notes": (
                [
                    f"{overdue_now} currently overdue",
                    f"{late_returned} returned late in period",
                    f"Maximum delay: {max_late}h" if rows else "No delays recorded",
                ]
                if rows
                else ["All active exeat movements returned on schedule."]
            ),
        },
        "sections": (
            {
                "title": "Overdue & late-return breach summary by house",
                "headers": (
                    "House",
                    "Currently Overdue (AWOL)",
                    "Returned Late",
                    "Total Breaches",
                    "Max Delay",
                    "Open / Investigating Cases",
                ),
                "rows": house_breach_rows,
            },
        ),
        "highlights": (
            "The register tracks both passes still out beyond expected return (AWOL) and passes that returned late, with zero duplicate row tables.",
            "A pass without a confirmed departure is not counted as overdue; use the reconciliation workflow to resolve missing gate events.",
            "Departed/returned timestamps come from the gate log, falling back to reconciled records.",
        ),
        "point_in_time": False,
    }


def _gate_conflict_report(house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None):
    """Report roll-call marks that conflicted with logged gate departures."""
    entries = RollCallEntry.objects.filter(
        gate_conflict_at__isnull=False,
    ).exclude(session__status=RollCallSession.Status.VOIDED)
    if house_id is not None:
        entries = entries.filter(session__house_id=house_id)
    entries = _apply_campus_filter(entries, campus_id, "session__house__campus_id")
    if date_from:
        entries = entries.filter(session__date__gte=date_from)
    if date_to:
        entries = entries.filter(session__date__lte=date_to)
    if term_id:
        entries = entries.filter(session__academic_term_id=term_id)

    data = entries.values(
        "session__date",
        "session__session_type",
        "session__house__name",
        "student__full_name",
        "student__house__name",
        "student__dormitory__name",
        "status",
        "gate_conflict_at",
        "gate_conflict_note",
        "gate_conflict_reviewed_at",
        "gate_conflict_reviewed_by__username",
    ).order_by("-gate_conflict_at")
    headers = (
        "Session Date",
        "Session",
        "House",
        "Student",
        "Student House",
        "Dormitory",
        "Roll-call status",
        "Conflict logged",
        "Note",
        "Review",
    )
    rows = []
    house_conflicts = {}
    pending_count = 0
    present_count = 0
    absent_count = 0
    for entry in data:
        reviewed_at = entry["gate_conflict_reviewed_at"]
        review_state = (
            f"Reviewed {timezone.localtime(reviewed_at):%Y-%m-%d %H:%M}"
            if reviewed_at
            else "Pending review"
        )
        status_label = _ROLL_CALL_ENTRY_STATUS_LABELS.get(
            entry["status"], entry["status"]
        )
        house_name = entry["session__house__name"] or "Unassigned"
        row = (
            entry["session__date"],
            _ROLL_CALL_TYPE_LABELS.get(
                entry["session__session_type"],
                entry["session__session_type"],
            ),
            house_name,
            entry["student__full_name"],
            entry["student__house__name"] or "Unassigned",
            entry["student__dormitory__name"] or "Unassigned",
            status_label,
            timezone.localtime(entry["gate_conflict_at"]),
            entry["gate_conflict_note"] or "—",
            review_state,
        )
        rows.append(row)
        bucket = house_conflicts.setdefault(
            house_name,
            {"total": 0, "present_out": 0, "absent_in": 0, "pending": 0, "reviewed": 0},
        )
        bucket["total"] += 1
        if not reviewed_at:
            pending_count += 1
            bucket["pending"] += 1
        else:
            bucket["reviewed"] += 1
        if entry["status"] == RollCallEntry.Status.PRESENT:
            present_count += 1
            bucket["present_out"] += 1
        if entry["status"] == RollCallEntry.Status.ABSENT:
            absent_count += 1
            bucket["absent_in"] += 1

    house_conflict_rows = [
        (
            h_name,
            stats["total"],
            stats["present_out"],
            stats["absent_in"],
            stats["pending"],
            stats["reviewed"],
        )
        for h_name, stats in sorted(house_conflicts.items())
    ]

    return {
        "title": "Gate / Roll-call Conflict Report",
        "ges_purpose": (
            "Safeguarding and perimeter discrepancy audit cross-checking security "
            "gate departure/return scans against dormitory roll-call marks to detect "
            "boarders marked Present while off-campus or Absent after returning."
        ),
        "ges_audience": "Senior Housemaster, Security Coordinator & Housemasters",
        "headers": headers,
        "rows": rows,
        "summary": (
            ("Conflicts", len(rows)),
            ("Pending review", pending_count),
            ("Reviewed", len(rows) - pending_count),
            ("Still marked Present", present_count),
            ("Marked Absent", absent_count),
        ),
        "verdict": {
            "headline": (
                f"{pending_count} conflict(s) pending housemaster review"
                if pending_count
                else (
                    f"{len(rows)} conflict(s) recorded (all reviewed)"
                    if rows
                    else "Zero gate/roll-call conflicts detected"
                )
            ),
            "notes": (
                [
                    f"{pending_count} pending review",
                    f"{present_count} marked present while off campus",
                    f"{absent_count} marked absent despite gate scan",
                ]
                if rows
                else ["Gate scans align with roll-call logs."]
            ),
        },
        "sections": (
            {
                "title": "Discrepancy breakdown by house & conflict direction",
                "headers": (
                    "House",
                    "Total Conflicts",
                    "Marked Present While Out",
                    "Marked Absent After Return",
                    "Pending Review",
                    "Reviewed",
                ),
                "rows": house_conflict_rows,
            },
        ),
        "highlights": (
            "A gate conflict means the roll-call mark disagreed with the gate log when the departure was reconciled.",
            "Pending-review rows have not yet been acknowledged by a housemaster.",
        ),
        "point_in_time": False,
    }


def _approval_turnaround_report(
    house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None
):
    """Summarize decision volume, guardian consent channels, and immutable approval turnaround."""
    exeats = Exeat.objects.exclude(status=Exeat.Status.PENDING)
    if house_id is not None:
        exeats = exeats.filter(student__house_id=house_id)
    exeats = _apply_campus_filter(
        exeats, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if date_from:
        exeats = exeats.filter(created_at__date__gte=date_from)
    if date_to:
        exeats = exeats.filter(created_at__date__lte=date_to)
    if term_id:
        exeats = exeats.filter(academic_term_id=term_id)

    data = exeats.values(
        "exeat_number",
        "student__full_name",
        "student__house__name",
        "exeat_type",
        "status",
        "created_at",
        "decided_at",
        "expected_departure",
        "approved_by__full_name",
        "approved_by_user__first_name",
        "approved_by_user__last_name",
        "approved_by_user__username",
        "guardian_decision",
        "guardian_decision_channel",
        "is_emergency_override",
    ).order_by("-created_at")
    rows = []
    turnarounds = []
    approver_totals = {}
    consent_channel_totals = {}
    approved = rejected = cancelled = 0
    for exeat in data:
        submitted = exeat["created_at"]
        decided = exeat["decided_at"]
        # Turnaround is a performance measure for positive/negative decisions.
        # A cancelled request is not an approval decision and must not distort it.
        turnaround = None
        if (
            exeat["status"] in (Exeat.Status.APPROVED, Exeat.Status.REJECTED)
            and submitted
            and decided
        ):
            turnaround = round((decided - submitted).total_seconds() / 3600, 1)
        lead_time = (
            round(
                (exeat["expected_departure"] - submitted).total_seconds() / 3600,
                1,
            )
            if submitted and exeat["expected_departure"]
            else None
        )
        if turnaround is not None:
            turnarounds.append(turnaround)

        if exeat["status"] == Exeat.Status.APPROVED:
            approved += 1
        elif exeat["status"] == Exeat.Status.REJECTED:
            rejected += 1
        elif exeat["status"] == Exeat.Status.CANCELLED:
            cancelled += 1

        if exeat["is_emergency_override"]:
            consent_label = "Emergency Override"
        elif exeat["guardian_decision"] == Exeat.GuardianDecision.REJECTED:
            consent_label = "Guardian Rejected"
        elif exeat["guardian_decision"] == Exeat.GuardianDecision.APPROVED:
            if (
                exeat["guardian_decision_channel"]
                == Exeat.GuardianDecisionChannel.PHONE_CALL
            ):
                consent_label = "Phone-Call Consent"
            else:
                consent_label = "Online SMS Link Consent"
        else:
            consent_label = "Standard / No Prior Link"

        type_label = _EXEAT_TYPE_LABELS.get(exeat["exeat_type"], exeat["exeat_type"])
        approver_name = (
            exeat["approved_by__full_name"]
            or " ".join(
                part
                for part in (
                    exeat["approved_by_user__first_name"],
                    exeat["approved_by_user__last_name"],
                )
                if part
            ).strip()
            or exeat["approved_by_user__username"]
            or "Unassigned"
        )
        rows.append(
            (
                exeat["exeat_number"],
                exeat["student__full_name"],
                exeat["student__house__name"] or "Unassigned",
                type_label,
                timezone.localtime(submitted) if submitted else "—",
                _EXEAT_STATUS_LABELS.get(exeat["status"], exeat["status"]),
                timezone.localtime(decided) if decided else "—",
                f"{turnaround}h" if turnaround is not None else "—",
                (
                    timezone.localtime(exeat["expected_departure"])
                    if exeat["expected_departure"]
                    else "—"
                ),
                f"{lead_time}h" if lead_time is not None else "—",
                approver_name,
                consent_label,
            )
        )

        if exeat["status"] != Exeat.Status.CANCELLED:
            totals = approver_totals.setdefault(
                approver_name, {"decisions": 0, "hours": 0.0, "measured": 0}
            )
            totals["decisions"] += 1
            if turnaround is not None:
                totals["hours"] += turnaround
                totals["measured"] += 1
            consent_channel_totals[consent_label] = (
                consent_channel_totals.get(consent_label, 0) + 1
            )

    approver_rows = [
        (
            name,
            totals["decisions"],
            (
                f"{round(totals['hours'] / totals['measured'], 1)}h"
                if totals["measured"]
                else "—"
            ),
        )
        for name, totals in sorted(
            approver_totals.items(),
            key=lambda item: (-item[1]["decisions"], item[0]),
        )
    ]
    total_decisions = approved + rejected
    consent_rows = [
        (
            channel,
            count,
            f"{round(count * 100 / total_decisions, 1) if total_decisions else 0}%",
        )
        for channel, count in sorted(
            consent_channel_totals.items(), key=lambda item: (-item[1], item[0])
        )
    ]
    average = round(sum(turnarounds) / len(turnarounds), 1) if turnarounds else None

    return {
        "title": "Exeat Approval Turnaround & Rejection",
        "ges_purpose": (
            "Exeat decision SLA and guardian consent governance audit measuring "
            "officer approval speed, rejection ratios, guardian consent verification "
            "channels (Online SMS Link vs. Verbal Phone Call), and emergency overrides."
        ),
        "ges_audience": "Headmaster & Senior Housemaster",
        "headers": (
            "Pass",
            "Student",
            "House",
            "Type",
            "Submitted",
            "Decision",
            "Decided",
            "Turnaround",
            "Expected Departure",
            "Lead Time",
            "Approver",
            "Consent / Override",
        ),
        "rows": rows,
        "summary": (
            ("Decided passes", approved + rejected),
            ("Approved", approved),
            ("Rejected", rejected),
            ("Cancelled (excluded from turnaround)", cancelled),
            ("Avg turnaround", f"{average}h" if average is not None else "—"),
            ("Fastest", f"{min(turnarounds)}h" if turnarounds else "—"),
            ("Slowest", f"{max(turnarounds)}h" if turnarounds else "—"),
        ),
        "verdict": {
            "headline": (
                f"Average approval turnaround {average}h across {approved + rejected} decisions"
                if (approved + rejected) > 0
                else "No exeat approvals or rejections in period"
            ),
            "notes": (
                [
                    f"{approved} approved, {rejected} rejected",
                    f"Fastest: {min(turnarounds)}h" if turnarounds else "—",
                    f"Slowest: {max(turnarounds)}h" if turnarounds else "—",
                ]
                if (approved + rejected) > 0
                else ["Turnaround metrics calculate once requests are approved or rejected."]
            ),
        },
        "sections": (
            {
                "title": "Turnaround by approver",
                "headers": ("Approver", "Decisions", "Avg turnaround"),
                "rows": approver_rows,
            },
            {
                "title": "Guardian consent & override verification breakdown",
                "headers": ("Verification channel", "Decisions", "Share"),
                "rows": consent_rows,
            },
        ),
        "highlights": (
            "Turnaround uses the immutable decision timestamp recorded when the request was approved or rejected.",
            "Cancelled requests are reported separately and excluded from turnaround and approver averages.",
            "Lead time is scheduled departure minus request creation (how much notice was given).",
        ),
        "point_in_time": False,
    }


def _exeat_analytics_report(house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None):
    """Analyze exeat types, cohort mobility by SHS form level, free-text destinations, and scheduled durations."""
    exeats = Exeat.objects.select_related("student", "student__class_group")
    if house_id is not None:
        exeats = exeats.filter(student__house_id=house_id)
    exeats = _apply_campus_filter(
        exeats, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if date_from:
        exeats = exeats.filter(expected_departure__date__gte=date_from)
    if date_to:
        exeats = exeats.filter(expected_departure__date__lte=date_to)
    if term_id:
        exeats = exeats.filter(academic_term_id=term_id)

    total = 0
    type_totals = {}
    destination_totals = {}
    level_totals = {}
    duration_buckets = {
        "Under 6 hours": 0,
        "6–24 hours": 0,
        "1–3 days": 0,
        "3–7 days": 0,
        "Over 7 days": 0,
    }
    durations = []
    for exeat_obj in exeats:
        total += 1
        departure = exeat_obj.expected_departure
        expected_return = exeat_obj.expected_return
        hours = (
            (expected_return - departure).total_seconds() / 3600
            if departure and expected_return
            else None
        )
        if hours is not None and hours >= 0:
            durations.append(hours)

        type_label = _EXEAT_TYPE_LABELS.get(exeat_obj.exeat_type, exeat_obj.exeat_type)
        totals = type_totals.setdefault(
            type_label, {"count": 0, "hours": 0.0, "measured": 0}
        )
        totals["count"] += 1
        if hours is not None and hours >= 0:
            totals["hours"] += hours
            totals["measured"] += 1

        destination = (exeat_obj.destination or "").strip() or "Not stated"
        destination_totals[destination] = destination_totals.get(destination, 0) + 1

        level = getattr(exeat_obj.student.level, "label", str(exeat_obj.student.level or "Unassigned"))
        lvl_bucket = level_totals.setdefault(level, {"passes": 0, "students": set()})
        lvl_bucket["passes"] += 1
        lvl_bucket["students"].add(exeat_obj.student_id)

        if hours is not None and hours >= 0:
            if hours < 6:
                duration_buckets["Under 6 hours"] += 1
            elif hours < 24:
                duration_buckets["6–24 hours"] += 1
            elif hours < 72:
                duration_buckets["1–3 days"] += 1
            elif hours < 168:
                duration_buckets["3–7 days"] += 1
            else:
                duration_buckets["Over 7 days"] += 1

    type_rows = [
        (
            label,
            totals["count"],
            f"{round(totals['count'] * 100 / total, 1) if total else 0}%",
            (
                f"{round(totals['hours'] / totals['measured'], 1)}h"
                if totals["measured"]
                else "—"
            ),
        )
        for label, totals in sorted(
            type_totals.items(), key=lambda item: (-item[1]["count"], item[0])
        )
    ]
    destination_rows = [
        (destination, count)
        for destination, count in sorted(
            destination_totals.items(), key=lambda item: (-item[1], item[0])
        )[:15]
    ]
    level_rows = [
        (
            lvl,
            stats["passes"],
            len(stats["students"]),
            f"{round(stats['passes'] * 100 / total, 1) if total else 0}%",
        )
        for lvl, stats in sorted(level_totals.items())
    ]
    average = round(sum(durations) / len(durations), 1) if durations else None

    return {
        "title": "Exeat Type, Destination & Duration Analytics",
        "ges_purpose": (
            "Student leave demand, SHS form-level mobility, and off-campus destination "
            "hotspot analysis identifying why, where, and for how long boarders leave campus."
        ),
        "ges_audience": "Senior Housemaster, School Nurse & Security Coordinator",
        "headers": ("Exeat type", "Passes", "Share", "Avg duration"),
        "rows": type_rows,
        "summary": (
            ("Passes in period", total),
            ("Avg duration", f"{average}h" if average is not None else "—"),
            ("Longest", f"{round(max(durations), 1)}h" if durations else "—"),
            ("Shortest", f"{round(min(durations), 1)}h" if durations else "—"),
            ("Distinct destinations", len(destination_totals)),
        ),
        "verdict": {
            "headline": (
                f"{total} exeat passes across {len(destination_totals)} destinations"
                if total > 0
                else "No exeat passes recorded in period"
            ),
            "notes": (
                [
                    f"Avg duration: {average}h" if average is not None else "Avg duration: —",
                    f"Top destination: {destination_rows[0][0]} ({destination_rows[0][1]} passes)" if destination_rows else "No destinations recorded",
                    f"Duration range: {round(min(durations), 1)}h - {round(max(durations), 1)}h" if durations else "No durations recorded",
                ]
                if total > 0
                else ["Analytics generate once student exeat passes are recorded."]
            ),
        },
        "sections": (
            {
                "title": "Top destinations",
                "headers": ("Destination", "Passes"),
                "rows": destination_rows,
            },
            {
                "title": "Duration distribution",
                "headers": ("Duration band", "Passes"),
                "rows": list(duration_buckets.items()),
            },
            {
                "title": "Leave demand by SHS form level",
                "headers": ("Form level", "Passes", "Distinct students", "Share"),
                "rows": level_rows,
            },
        ),
        "highlights": (
            "Destinations are free text, so similar entries may appear separately.",
            "Duration uses scheduled departure and return; actual gate times are covered by the exeat compliance report.",
        ),
        "point_in_time": False,
    }


def _room_register_report(house_id=None, campus_id=None):
    """Summarize room capacity, boarding occupancy, exact vacant bed slots, and block rollups."""
    active_boarder_q = Q(
        students__residency=Student.ResidencyStatus.BOARDING,
        students__status__in=(
            Student.EnrollmentStatus.ENROLLED,
            Student.EnrollmentStatus.APPROVED,
            Student.EnrollmentStatus.IN_PROGRESS,
        ),
    )
    rooms = DormitoryRoom.objects.select_related(
        "dormitory", "dormitory__house"
    ).annotate(
        occupied=Count("students", filter=active_boarder_q)
    )
    if house_id is not None:
        rooms = rooms.filter(dormitory__house_id=house_id)
    rooms = _apply_campus_filter(rooms, campus_id, "dormitory__house__campus_id")
    rooms = list(
        rooms.order_by(
            "dormitory__house__display_order",
            "dormitory__house__name",
            "dormitory__name",
            "name",
        )
    )

    room_ids = [r.pk for r in rooms]
    occupied_beds_by_room = {}
    if room_ids:
        for r_id, bed_no in (
            Student.objects.filter(
                room_id__in=room_ids,
                residency=Student.ResidencyStatus.BOARDING,
                status__in=(
                    Student.EnrollmentStatus.ENROLLED,
                    Student.EnrollmentStatus.APPROVED,
                    Student.EnrollmentStatus.IN_PROGRESS,
                ),
                bed_number__isnull=False,
            )
            .values_list("room_id", "bed_number")
        ):
            occupied_beds_by_room.setdefault(r_id, set()).add(bed_no)

    headers = (
        "House",
        "Dormitory",
        "Room",
        "Gender",
        "Capacity",
        "Occupied",
        "Vacant",
        "Occupancy",
        "Status",
        "Vacant Bed Slots",
    )
    rows = []
    block_rollups = {}
    over_capacity_count = 0
    empty_room_count = 0
    total_capacity = 0
    total_occupied = 0
    for room in rooms:
        capacity = room.capacity
        occupied = room.occupied
        vacant = capacity - occupied
        occupancy = round(occupied * 100 / capacity, 1) if capacity else 0
        if occupied > capacity:
            status = f"Over capacity by {occupied - capacity}"
            over_capacity_count += 1
        elif vacant == 0:
            status = "At capacity"
        elif occupied == 0:
            status = "Empty"
            empty_room_count += 1
        else:
            status = f"{vacant} spaces available"

        taken_beds = occupied_beds_by_room.get(room.pk, set())
        if capacity <= 0 or occupied >= capacity:
            free_slots_label = "None"
        elif occupied == 0:
            free_slots_label = f"All beds (#1–#{capacity})" if capacity > 1 else "Bed #1"
        else:
            free_slots = [
                f"#{slot}"
                for slot in range(1, capacity + 1)
                if slot not in taken_beds
            ]
            if len(free_slots) > 6:
                free_slots_label = ", ".join(free_slots[:6]) + f" (+{len(free_slots) - 6} more)"
            else:
                free_slots_label = ", ".join(free_slots) if free_slots else "Unslotted occupants"

        row = (
            room.dormitory.house.name,
            room.dormitory.name,
            room.name,
            _DORMITORY_GENDER_LABELS.get(room.dormitory.gender, "—"),
            capacity,
            occupied,
            max(0, vacant),
            f"{occupancy}%",
            status,
            free_slots_label,
        )
        rows.append(row)
        total_capacity += capacity
        total_occupied += occupied

        block_key = (room.dormitory.house.name, room.dormitory.name)
        b_stats = block_rollups.setdefault(
            block_key,
            {"rooms": 0, "capacity": 0, "occupied": 0, "empty": 0, "over": 0},
        )
        b_stats["rooms"] += 1
        b_stats["capacity"] += capacity
        b_stats["occupied"] += occupied
        if occupied == 0:
            b_stats["empty"] += 1
        if occupied > capacity:
            b_stats["over"] += 1

    block_rollup_rows = [
        (
            h_name,
            d_name,
            stats["rooms"],
            stats["capacity"],
            stats["occupied"],
            max(0, stats["capacity"] - stats["occupied"]),
            stats["empty"],
            stats["over"],
        )
        for (h_name, d_name), stats in block_rollups.items()
    ]

    total_occupancy = (
        round(total_occupied * 100 / total_capacity, 1) if total_capacity else 0
    )
    return {
        "title": "Room Bed-Allocation & Vacancy Register",
        "ges_purpose": (
            "Micro-level dormitory room and bunk-slot inventory detailing per-room "
            "capacity, occupied bunks, and exact vacant bed slot numbers for direct "
            "boarder placement by Housemasters and House Tutors."
        ),
        "ges_audience": "Housemasters & House Tutors",
        "headers": headers,
        "rows": rows,
        "summary": (
            ("Rooms", len(rows)),
            ("Total room capacity", total_capacity),
            ("Boarders in rooms", total_occupied),
            ("Vacant beds", max(0, total_capacity - total_occupied)),
            ("Room occupancy", f"{total_occupancy}%"),
            ("Over-capacity rooms", over_capacity_count),
            ("Empty rooms", empty_room_count),
        ),
        "verdict": {
            "headline": (
                f"{total_occupied}/{total_capacity} beds occupied ({total_occupancy}% full) — {max(0, total_capacity - total_occupied)} vacant beds"
                if total_capacity > 0
                else "No dormitory rooms configured"
            ),
            "notes": (
                [
                    f"{over_capacity_count} room(s) over configured capacity" if over_capacity_count else "No rooms over capacity",
                    f"{empty_room_count} empty room(s) available for allocation",
                ]
            ),
        },
        "sections": (
            {
                "title": "Dormitory block room & bunk rollup",
                "headers": (
                    "House",
                    "Dormitory",
                    "Rooms",
                    "Room Capacity",
                    "Occupied",
                    "Vacant Beds",
                    "Empty Rooms",
                    "Over-Capacity Rooms",
                ),
                "rows": block_rollup_rows,
            },
        ),
        "highlights": (
            "Vacancy is room capacity minus boarders currently assigned to that room.",
            "Vacant Bed Slots lists specific free bunk numbers (e.g., #2, #4) so house staff can place students directly.",
        ),
        "point_in_time": True,
    }


def get_boarding_demographics(house_id=None, student_scope="all", campus_id=None):
    """Summarize active students by residency, programme, house, gender, and level."""
    if student_scope not in {"all", "boarding", "day"}:
        raise ValueError("Choose all students, boarding students, or day students.")
    students = Student.objects.exclude(
        status=Student.EnrollmentStatus.COMPLETED
    )
    if house_id is not None:
        students = students.filter(house_id=house_id)
    students = _apply_campus_filter(
        students, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
    )
    students = _filter_student_scope(students, student_scope, lookup="residency")

    total = students.count()
    boarder_count = students.filter(
        residency=Student.ResidencyStatus.BOARDING
    ).count()
    day_student_count = students.filter(
        residency=Student.ResidencyStatus.DAY
    ).count()
    gender_rows = [
        ("Male", students.filter(gender=Student.Gender.MALE).count()),
        ("Female", students.filter(gender=Student.Gender.FEMALE).count()),
    ]
    programme_rows = [
        (
            row["programme__name"] or "Unassigned",
            row["total"],
            row["male"],
            row["female"],
        )
        for row in students.values("programme__name")
        .annotate(
            total=Count("id"),
            male=Count("id", filter=Q(gender=Student.Gender.MALE)),
            female=Count("id", filter=Q(gender=Student.Gender.FEMALE)),
        )
        .order_by("-total", "programme__name")
    ]
    house_rows = [
        (
            row["house__name"] or "Unassigned",
            row["total"],
            row["male"],
            row["female"],
        )
        for row in students.values("house__name")
        .annotate(
            total=Count("id"),
            male=Count("id", filter=Q(gender=Student.Gender.MALE)),
            female=Count("id", filter=Q(gender=Student.Gender.FEMALE)),
        )
        .order_by("house__name")
    ]
    level_totals = {}
    for student in students.select_related("class_group"):
        level = student.level
        label = getattr(level, "label", str(level))
        level_totals[label] = level_totals.get(label, 0) + 1
    level_rows = sorted(level_totals.items())
    residency_rows = [
        ("Boarders", boarder_count),
        ("Day students", day_student_count),
    ]

    return {
        "title": "Student Demographics & Programme Distribution",
        "ges_purpose": (
            "GES EMIS enrollment census and academic track distribution across "
            "SHS 1/2/3 Form Levels, GES Academic Programmes, Gender parity, and "
            "Boarding vs. Day residency."
        ),
        "ges_audience": "Headmaster, Academic Head, EMIS Officer & Senior Housemaster",
        "layout": "distribution",
        "point_in_time": True,
        "distribution": (
            {"title": "By gender", "rows": gender_rows},
            {"title": "By residency", "rows": residency_rows},
            {
                "title": "By programme",
                "rows": [(row[0], row[1]) for row in programme_rows],
            },
            {"title": "By form level", "rows": level_rows},
        ),
        "summary": (
            ("Students", total),
            ("Boarders", boarder_count),
            ("Day students", day_student_count),
            ("Houses", len(house_rows)),
            ("Programmes", len(programme_rows)),
            ("Male", gender_rows[0][1]),
            ("Female", gender_rows[1][1]),
        ),
        "sections": (
            {
                "title": "Programme by house composition",
                "headers": ("Programme", "Students", "Male", "Female"),
                "rows": programme_rows,
            },
            {
                "title": "House by gender composition",
                "headers": ("House", "Students", "Male", "Female"),
                "rows": house_rows,
            },
        ),
        "record_count": total,
    }


def get_sms_usage_summary(house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None):
    """Summarize delivery health and tenant-level monthly SMS quota usage."""
    from tenancy.entitlements import quota_limit, sms_monthly_usage

    deliveries = SMSDelivery.objects.all()
    if date_from:
        deliveries = deliveries.filter(created_at__date__gte=date_from)
    if date_to:
        deliveries = deliveries.filter(created_at__date__lte=date_to)
    if term_id:
        deliveries = deliveries.filter(exeat__academic_term_id=term_id)
    if house_id is not None:
        deliveries = deliveries.filter(exeat__student__house_id=house_id)
    deliveries = _apply_campus_filter(
        deliveries,
        campus_id,
        "exeat__student__campus_id",
        fallback_lookups=("exeat__student__house__campus_id",),
    )

    total = deliveries.count()
    by_status = {
        row["status"]: row["count"]
        for row in deliveries.values("status").annotate(count=Count("id"))
    }
    sent = by_status.get(SMSDelivery.Status.SENT, 0)
    queued = by_status.get(SMSDelivery.Status.QUEUED, 0)
    processing = by_status.get(SMSDelivery.Status.PROCESSING, 0)
    failed = by_status.get(SMSDelivery.Status.FAILED, 0)
    attempted = sent + failed
    success_rate = round(sent * 100 / attempted, 1) if attempted else 0

    event_rows = [
        (
            dict(SMSDelivery.EventType.choices).get(
                row["event_type"], row["event_type"]
            ),
            row["count"],
        )
        for row in deliveries.values("event_type")
        .annotate(count=Count("id"))
        .order_by("-count", "event_type")
    ]
    failure_rows = [
        (row["last_error"] or "No error text", row["count"])
        for row in deliveries.filter(status=SMSDelivery.Status.FAILED)
        .values("last_error")
        .annotate(count=Count("id"))
        .order_by("-count", "last_error")[:10]
    ]
    used = sms_monthly_usage()
    limit = quota_limit("max_sms_monthly")
    percent = round(used * 100 / limit, 1) if limit else None

    return {
        "title": "SMS Delivery & Usage",
        "ges_purpose": (
            "Parent communication telemetry auditing monthly SMS segment quota "
            "consumption, automated guardian notification delivery rates, and "
            "carrier/provider failure diagnostics."
        ),
        "ges_audience": (
            "School Administrator & ICT Officer"
            if _groups_by_class()
            else "School Administrator, ICT Officer & Senior Housemaster"
        ),
        "layout": "sms_usage",
        "point_in_time": False,
        "gauge": {"used": used, "limit": limit, "percent": percent},
        "kpi_tiles": (
            ("Sent", sent, "emerald"),
            ("Queued", queued, "amber"),
            ("Processing", processing, "sky"),
            ("Failed", failed, "rose"),
            ("Success rate", f"{success_rate}%", "violet"),
            ("Deliveries in period", total, "indigo"),
        ),
        "summary": (
            ("Sent", sent),
            ("Queued", queued),
            ("Processing", processing),
            ("Failed", failed),
            ("Success rate", f"{success_rate}%"),
            ("This month (segments)", f"{used}" + (f" / {limit}" if limit else "")),
        ),
        "sections": (
            {
                "title": "Deliveries by event",
                "headers": ("Event", "Messages"),
                "rows": event_rows,
            },
            {
                "title": "Failure reasons",
                "headers": ("Error", "Messages"),
                "rows": failure_rows,
            },
        ),
        "highlights": (
            "This-month usage counts SMS segments from sent deliveries plus recent queued/processing reservations, matching the platform quota calculation.",
            "The monthly quota is tenant-wide; the other delivery figures follow the selected filters.",
            "A null monthly limit means the plan has no SMS cap configured.",
        ),
        "record_count": total,
    }


def _staff_activity_report(house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None):
    """Summarize attributed staff actions and records without a named officer."""
    house_masters = HouseMaster.objects.select_related("house").order_by("full_name")
    if house_id is not None:
        house_masters = house_masters.filter(house_id=house_id)
    house_masters = _apply_campus_filter(house_masters, campus_id, "house__campus_id")

    roll_calls = RollCallSession.objects.exclude(
        status=RollCallSession.Status.VOIDED
    )
    approvals = Exeat.objects.exclude(status=Exeat.Status.PENDING).filter(
        decided_at__isnull=False
    )
    phone_consents = Exeat.objects.filter(
        guardian_decision_channel=Exeat.GuardianDecisionChannel.PHONE_CALL,
        guardian_decision_recorded_by__isnull=False,
    )
    incidents = DisciplinaryRecord.objects.all()
    resolutions = RollCallAbsenceFollowUp.objects.filter(
        resolved_at__isnull=False,
        resolved_by__isnull=False,
    )
    gate_movements = ExeatMovement.objects.filter(
        Q(departure_recorded_by_user__isnull=False)
        | Q(return_recorded_by_user__isnull=False)
    )
    if house_id is not None:
        roll_calls = roll_calls.filter(house_id=house_id)
        approvals = approvals.filter(student__house_id=house_id)
        phone_consents = phone_consents.filter(student__house_id=house_id)
        incidents = incidents.filter(student__house_id=house_id)
        resolutions = resolutions.filter(entry__session__house_id=house_id)
        gate_movements = gate_movements.filter(exeat__student__house_id=house_id)
    if campus_id is not None:
        roll_calls = _apply_campus_filter(roll_calls, campus_id, "house__campus_id")
        approvals = _apply_campus_filter(
            approvals, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
        )
        phone_consents = _apply_campus_filter(
            phone_consents, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
        )
        incidents = _apply_campus_filter(
            incidents, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
        )
        resolutions = _apply_campus_filter(
            resolutions, campus_id, "entry__session__house__campus_id"
        )
        gate_movements = _apply_campus_filter(
            gate_movements,
            campus_id,
            "exeat__student__campus_id",
            fallback_lookups=("exeat__student__house__campus_id",),
        )
    if date_from:
        roll_calls = roll_calls.filter(date__gte=date_from)
        approvals = approvals.filter(decided_at__date__gte=date_from)
        phone_consents = phone_consents.filter(guardian_decided_at__date__gte=date_from)
        incidents = incidents.filter(created_at__date__gte=date_from)
        resolutions = resolutions.filter(resolved_at__date__gte=date_from)
    if date_to:
        roll_calls = roll_calls.filter(date__lte=date_to)
        approvals = approvals.filter(decided_at__date__lte=date_to)
        phone_consents = phone_consents.filter(guardian_decided_at__date__lte=date_to)
        incidents = incidents.filter(created_at__date__lte=date_to)
        resolutions = resolutions.filter(resolved_at__date__lte=date_to)
    if term_id:
        roll_calls = roll_calls.filter(academic_term_id=term_id)
        approvals = approvals.filter(academic_term_id=term_id)
        phone_consents = phone_consents.filter(academic_term_id=term_id)
        incidents = incidents.filter(academic_term_id=term_id)
        resolutions = resolutions.filter(entry__session__academic_term_id=term_id)
        gate_movements = gate_movements.filter(exeat__academic_term_id=term_id)

    departures = gate_movements.filter(departure_recorded_by_user__isnull=False)
    returns = gate_movements.filter(return_recorded_by_user__isnull=False)
    if date_from:
        departures = departures.filter(actual_departure__date__gte=date_from)
        returns = returns.filter(actual_return__date__gte=date_from)
    if date_to:
        departures = departures.filter(actual_departure__date__lte=date_to)
        returns = returns.filter(actual_return__date__lte=date_to)
    gate_counts = {}
    for field, actions in (
        ("departure_recorded_by_user_id", departures),
        ("return_recorded_by_user_id", returns),
    ):
        for user_id, count in (
            actions.exclude(**{f"{field}__isnull": True})
            .values(field)
            .annotate(count=Count("id"))
            .values_list(field, "count")
        ):
            gate_counts[user_id] = gate_counts.get(user_id, 0) + count

    roll_call_counts = dict(
        roll_calls.values("conducted_by_id")
        .annotate(count=Count("id"))
        .values_list("conducted_by_id", "count")
    )
    incident_counts = dict(
        incidents.values("logged_by_id")
        .annotate(count=Count("id"))
        .values_list("logged_by_id", "count")
    )
    resolution_counts = dict(
        resolutions.values("resolved_by_id")
        .annotate(count=Count("id"))
        .values_list("resolved_by_id", "count")
    )

    rows = []
    matched_approval_ids = set()
    for housemaster in house_masters:
        roll_call_count = roll_call_counts.get(housemaster.pk, 0)
        # Prefer the authenticated actor. Legacy rows without an actor fall
        # back to the HouseMaster attribution, so a normal approval recorded in
        # both places is counted once (F-08/F-21).
        if housemaster.user_id:
            actor_filter = Q(approved_by_user_id=housemaster.user_id) | Q(
                approved_by_user__isnull=True,
                approved_by_id=housemaster.pk,
            )
        else:
            actor_filter = Q(
                approved_by_user__isnull=True,
                approved_by_id=housemaster.pk,
            )
        approval_ids = set(approvals.filter(actor_filter).values_list("pk", flat=True))
        matched_approval_ids.update(approval_ids)
        approval_count = len(approval_ids)
        incident_count = incident_counts.get(housemaster.pk, 0)
        resolution_count = (
            resolution_counts.get(housemaster.user_id, 0) if housemaster.user_id else 0
        )
        gate_count = (
            gate_counts.get(housemaster.user_id, 0) if housemaster.user_id else 0
        )
        rows.append(
            (
                housemaster.full_name,
                housemaster.house.name if housemaster.house else "School-wide",
                roll_call_count,
                approval_count,
                incident_count,
                resolution_count,
                gate_count,
                roll_call_count
                + approval_count
                + incident_count
                + resolution_count
                + gate_count,
            )
        )

    linked_user_ids = {
        housemaster.user_id
        for housemaster in house_masters
        if housemaster.user_id is not None
    }
    unlogged_roll_calls = roll_calls.filter(conducted_by__isnull=True)
    unlogged_incidents = incidents.filter(logged_by__isnull=True)
    other_approval_rows = list(
        approvals.exclude(pk__in=matched_approval_ids)
        .filter(approved_by_user__isnull=False)
        .values("approved_by_user_id")
        .annotate(count=Count("id"))
    )
    approval_counts_by_user = {
        row["approved_by_user_id"]: row["count"] for row in other_approval_rows
    }
    extra_user_ids = set(approval_counts_by_user) | (set(gate_counts) - linked_user_ids)
    extra_user_ids.discard(None)
    users = get_user_model().objects.in_bulk(extra_user_ids)
    for user_id in extra_user_ids:
        user = users.get(user_id)
        if user is None:
            continue
        approval_count = approval_counts_by_user.get(user_id, 0)
        gate_count = gate_counts.get(user_id, 0)
        rows.append(
            (
                user.get_full_name().strip() or user.get_username(),
                "School-wide",
                0,
                approval_count,
                0,
                0,
                gate_count,
                approval_count + gate_count,
            )
        )
    rows.sort(key=lambda row: (-row[7], row[0].casefold()))
    total_actions = sum(row[7] for row in rows)
    unlogged_rc_count = unlogged_roll_calls.count()
    unlogged_inc_count = unlogged_incidents.count()

    phone_consent_rows = [
        (
            row["guardian_decision_recorded_by_name_snapshot"]
            or row["guardian_decision_recorded_by__username"]
            or "Staff Officer",
            row["count"],
        )
        for row in phone_consents.values(
            "guardian_decision_recorded_by_name_snapshot",
            "guardian_decision_recorded_by__username",
        )
        .annotate(count=Count("id"))
        .order_by("-count")
    ]
    sections = [
        {
            "title": "Unattributed records (no officer named)",
            "headers": ("Record type", "Count"),
            "rows": (
                ("Roll calls without a conductor", unlogged_rc_count),
                ("Incidents without a logger", unlogged_inc_count),
            ),
        },
    ]
    if phone_consent_rows:
        sections.append(
            {
                "title": "Guardian phone-call consents logged by officer",
                "headers": ("Recording Officer", "Phone Consents Logged"),
                "rows": phone_consent_rows,
            }
        )

    return {
        "title": "Staff Activity & Workload",
        "ges_purpose": (
            "Boarding staff and security gate officer duty execution matrix auditing "
            "roll calls conducted, exeat decisions made, conduct records filed, "
            "absence follow-ups resolved, gate movements scanned, and unattributed logs."
        ),
        "ges_audience": "Headmaster & Senior Housemaster",
        "headers": (
            "Staff member",
            "Scope",
            "Roll calls",
            "Passes approved",
            "Incidents logged",
            "Absences resolved",
            "Gate movements",
            "Total actions",
        ),
        "rows": rows,
        "verdict": {
            "headline": (
                f"{total_actions} attributed staff action(s) across {len(rows)} officer(s)"
                if rows
                else "No staff operational actions recorded in period"
            ),
            "notes": [
                f"Most active: {rows[0][0]} ({rows[0][7]} actions)" if rows else "No active staff rows",
                f"{unlogged_rc_count + unlogged_inc_count} unattributed record(s) without named officer",
            ],
        },
        "summary": (
            ("Staff listed", len(rows)),
            ("Total actions", total_actions),
            ("Most active", rows[0][0] if rows else "—"),
            ("Roll calls conducted", sum(row[2] for row in rows)),
            ("Incidents logged", sum(row[4] for row in rows)),
        ),
        "sections": tuple(sections),
        "highlights": (
            "Approvals use the immutable decision timestamp and the authenticated authorizer account where one is recorded.",
            "Administrators, medical leads, and gate officers appear as staff rows when they act in the selected period.",
            "Absence resolutions are matched to a housemaster through their linked login account; gate movements count departures and returns separately.",
        ),
        "point_in_time": False,
    }


def _sick_bay_visits_report(visits):
    """The welfare report of a basic school, which has only sick bay visits."""
    student_rows = (
        visits.exclude(student__status=Student.EnrollmentStatus.COMPLETED)
        .values("student_id", "student__full_name", "student__class_group__name")
        .annotate(visit_count=Count("id"), last_visit=Max("checked_in_at"))
        .order_by("-visit_count", "student__full_name")
    )
    rows = []
    classes = {}
    for student in student_rows:
        class_name = student["student__class_group__name"] or "No class"
        count = student["visit_count"]
        rows.append(
            (
                student["student__full_name"],
                class_name,
                count,
                timezone.localtime(student["last_visit"]).date(),
            )
        )
        totals = classes.setdefault(class_name, [0, 0, 0])
        totals[0] += 1
        totals[1] += count
        totals[2] += count >= 2
    total_visits = sum(row[2] for row in rows)
    repeat_count = sum(1 for row in rows if row[2] >= 2)
    return {
        "title": "Welfare & Sick Bay Visits",
        "ges_purpose": (
            "Register of students seen in the school sick bay, showing who has "
            "visited more than once."
        ),
        "ges_audience": "Headteacher & School Nurse",
        "headers": ("Student", "Class", "Sick-bay visits", "Last visit"),
        "rows": rows,
        "verdict": {
            "headline": (
                f"{len(rows)} student(s) seen in the sick bay — {repeat_count} more than once"
                if rows
                else "No sick-bay visits in this period"
            ),
            "notes": [f"{total_visits} sick-bay visit(s)"],
        },
        "summary": (
            ("Students seen", len(rows)),
            ("Sick-bay visits", total_visits),
            ("Students with 2+ visits", repeat_count),
        ),
        "sections": (
            {
                "title": "Sick-bay visits by class",
                "headers": (
                    "Class",
                    "Students seen",
                    "Sick-Bay Visits",
                    "Students with 2+ visits",
                ),
                "rows": [(name, *totals) for name, totals in sorted(classes.items())],
            },
        ),
        "highlights": (
            "Visit notes are kept out of this report.",
        ),
        "point_in_time": False,
    }


def _welfare_infirmary_report(
    house_id=None, date_from=None, date_to=None, term_id=None, student_scope="all", campus_id=None
):
    """Summarize students with infirmary roll-call marks, medical exeats, or sick-bay admissions."""
    infirmary = RollCallEntry.objects.filter(
        status=RollCallEntry.Status.INFIRMARY,
    ).exclude(session__status=RollCallSession.Status.VOIDED)
    medical = Exeat.objects.filter(exeat_type=Exeat.ExeatType.MEDICAL)
    sick_bay = SickBayVisit.objects.all()
    infirmary = _filter_student_scope(infirmary, student_scope)
    medical = _filter_student_scope(medical, student_scope)
    sick_bay = _filter_student_scope(sick_bay, student_scope)
    if house_id is not None:
        infirmary = infirmary.filter(
            session__house_id=house_id,
            student__house_id=house_id,
        )
        medical = medical.filter(student__house_id=house_id)
        sick_bay = sick_bay.filter(student__house_id=house_id)
    if campus_id is not None:
        infirmary = _apply_campus_filter(
            infirmary, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
        )
        medical = _apply_campus_filter(
            medical, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
        )
        sick_bay = _apply_campus_filter(
            sick_bay, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
        )
    if date_from:
        infirmary = infirmary.filter(session__date__gte=date_from)
        medical = medical.filter(expected_departure__date__gte=date_from)
        sick_bay = sick_bay.filter(checked_in_at__date__gte=date_from)
    if date_to:
        infirmary = infirmary.filter(session__date__lte=date_to)
        medical = medical.filter(expected_departure__date__lte=date_to)
        sick_bay = sick_bay.filter(checked_in_at__date__lte=date_to)
    if term_id:
        infirmary = infirmary.filter(session__academic_term_id=term_id)
        medical = medical.filter(academic_term_id=term_id)
        term_obj = AcademicTerm.objects.filter(pk=term_id).first()
        if term_obj:
            sick_bay = sick_bay.filter(
                checked_in_at__date__gte=term_obj.start_date,
                checked_in_at__date__lte=term_obj.end_date,
            )
    if _groups_by_class():
        return _sick_bay_visits_report(sick_bay)

    infirmary_rows = infirmary.values("student_id").annotate(
        count=Count("id"),
        last=Max("session__date"),
    )
    medical_rows = medical.values("student_id").annotate(count=Count("id"))
    sick_bay_rows = sick_bay.values("student_id").annotate(count=Count("id"))
    infirmary_by_student = {
        row["student_id"]: (row["count"], row["last"]) for row in infirmary_rows
    }
    medical_by_student = {row["student_id"]: row["count"] for row in medical_rows}
    sick_bay_by_student = {row["student_id"]: row["count"] for row in sick_bay_rows}
    student_ids = (
        set(infirmary_by_student) | set(medical_by_student) | set(sick_bay_by_student)
    )
    students = (
        Student.objects.filter(pk__in=student_ids)
        .exclude(status=Student.EnrollmentStatus.COMPLETED)
        .values(
            "id",
            "full_name",
            "house__name",
            "dormitory__name",
        )
    )
    student_info = {student["id"]: student for student in students}
    # Do not let a completed/left student remain on a current welfare
    # watchlist merely because an old term record still exists (F-24).
    student_ids = set(student_info)

    rows = []
    house_health = {}
    for student_id in student_ids:
        student = student_info[student_id]
        infirmary_count, last_infirmary = infirmary_by_student.get(
            student_id, (0, None)
        )
        medical_count = medical_by_student.get(student_id, 0)
        sb_count = sick_bay_by_student.get(student_id, 0)
        total_ref = infirmary_count + medical_count + sb_count
        h_name = student["house__name"] or "Unassigned"
        is_watchlist = (
            infirmary_count >= 2 or medical_count >= 2 or sb_count >= 2
        )
        rows.append(
            (
                student["full_name"],
                h_name,
                student["dormitory__name"] or "Unassigned",
                infirmary_count,
                medical_count,
                total_ref,
                last_infirmary or "—",
                sb_count,
            )
        )
        bucket = house_health.setdefault(
            h_name,
            {"students": 0, "infirmary": 0, "medical": 0, "sick_bay": 0, "watchlist": 0},
        )
        bucket["students"] += 1
        bucket["infirmary"] += infirmary_count
        bucket["medical"] += medical_count
        bucket["sick_bay"] += sb_count
        if is_watchlist:
            bucket["watchlist"] += 1

    rows.sort(key=lambda row: (-row[5], row[0].casefold()))
    watchlist_count = sum(
        1 for row in rows if row[3] >= 2 or row[4] >= 2 or row[7] >= 2
    )
    house_health_rows = [
        (
            h_name,
            stats["students"],
            stats["infirmary"],
            stats["medical"],
            stats["sick_bay"],
            stats["watchlist"],
        )
        for h_name, stats in sorted(house_health.items())
    ]
    headers = (
        "Student",
        "House",
        "Dormitory",
        "Infirmary marks",
        "Medical exeats",
        "Total referrals",
        "Last infirmary",
        "Sick-bay visits",
    )
    total_infirmary = sum(row[3] for row in rows)
    total_medical = sum(row[4] for row in rows)
    total_sb = sum(row[7] for row in rows)
    return {
        "title": "Welfare & Infirmary Referrals",
        "ges_purpose": (
            "Integrated student health surveillance and medical referral register "
            "combining on-campus Sick-Bay clinic admissions, dormitory roll-call "
            "Infirmary marks, and external hospital Medical Exeats."
        ),
        "ges_audience": "School Nurse / Medical Officer, Senior Housemaster & Housemasters",
        "headers": headers,
        "rows": rows,
        "verdict": {
            "headline": (
                f"{len(rows)} student(s) with health referrals — {watchlist_count} on repeat welfare watchlist"
                if rows
                else "Zero infirmary marks, sick-bay admissions, or medical exeats in period"
            ),
            "notes": [
                f"{total_infirmary} roll-call infirmary mark(s)",
                f"{total_medical} external medical exeat(s)",
                f"{total_sb} sick-bay clinic visit(s)",
            ],
        },
        "summary": (
            ("Students referred", len(rows)),
            ("Infirmary marks", total_infirmary),
            ("Medical exeats", total_medical),
            ("Sick-bay visits", total_sb),
            ("Students on watchlist (2+)", watchlist_count),
        ),
        "sections": (
            {
                "title": "Health & medical referral channels by house",
                "headers": (
                    "House",
                    "Students Referred",
                    "Roll-Call Infirmary",
                    "Medical Exeats",
                    "Sick-Bay Visits",
                    "Watchlist Students (2+)",
                ),
                "rows": house_health_rows,
            },
        ),
        "highlights": (
            "Combines roll-call 'Infirmary' marks, on-campus Sick-Bay visits, and 'Medical' exeats for the same student without exposing confidential clinical notes.",
            "A watchlist student has at least two infirmary marks, two sick-bay visits, or two medical exeats in the selected period.",
        ),
        "point_in_time": False,
    }


def _data_completeness_report(house_id=None, student_scope="all", campus_id=None):
    """List student register records with missing guardian, identity, or placement data."""
    students = (
        Student.objects.exclude(status=Student.EnrollmentStatus.COMPLETED)
        .select_related("house", "dormitory", "class_group")
        .order_by("full_name")
    )
    by_class = _groups_by_class()
    students = _filter_student_scope(students, student_scope, lookup="residency")
    if house_id is not None:
        students = students.filter(house_id=house_id)
    students = _apply_campus_filter(
        students, campus_id, "campus_id", fallback_lookups=("house__campus_id",)
    )

    counters = {"guardian": 0, "dob": 0, "photo": 0, "dorm": 0, "room": 0}
    house_hygiene = {}
    rows = []
    complete = 0
    total = 0
    for student in students:
        total += 1
        if by_class:
            h_name = student.class_group.name if student.class_group else "No class"
        else:
            h_name = student.house.name if student.house else "Unassigned"
        h_bucket = house_hygiene.setdefault(
            h_name,
            {"total": 0, "complete": 0, "no_guardian": 0, "no_photo": 0, "no_dob": 0},
        )
        h_bucket["total"] += 1
        gaps = []
        if not student.guardian_id:
            gaps.append("No guardian")
            counters["guardian"] += 1
            h_bucket["no_guardian"] += 1
        if not student.date_of_birth:
            gaps.append("No date of birth")
            counters["dob"] += 1
            h_bucket["no_dob"] += 1
        if not student.photo:
            gaps.append("No photo")
            counters["photo"] += 1
            h_bucket["no_photo"] += 1
        if not by_class and student.residency == Student.ResidencyStatus.BOARDING:
            if not student.dormitory_id:
                gaps.append("No dormitory")
                counters["dorm"] += 1
            if not student.room_id:
                gaps.append("No room")
                counters["room"] += 1
        if gaps:
            rows.append(
                (
                    student.full_name,
                    student.admission_no,
                    h_name,
                    *(() if by_class else (student.get_residency_display(),)),
                    len(gaps),
                    ", ".join(gaps),
                )
            )
        else:
            complete += 1
            h_bucket["complete"] += 1

    rows.sort(key=lambda row: (-row[-2], row[0].casefold()))
    completion_rate = round(complete * 100 / total, 1) if total else 0
    house_hygiene_rows = [
        (
            h_name,
            stats["total"],
            stats["complete"],
            stats["total"] - stats["complete"],
            stats["no_guardian"],
            stats["no_photo"],
            f"{round(stats['complete'] * 100 / stats['total'], 1) if stats['total'] else 0}%",
        )
        for h_name, stats in sorted(house_hygiene.items())
    ]
    return {
        "title": "Data Completeness / Register Hygiene",
        "ges_purpose": (
            "Student records with missing guardian contacts, dates of birth, or "
            "passport photographs."
            if by_class
            else "GES student registry, CSSPS/WAEC bio-data, and parent communication "
            "readiness audit identifying missing guardian contacts, dates of birth, "
            "passport photographs, and boarding placement records."
        ),
        "ges_audience": (
            "School Administrator & Academic/EMIS Officer"
            if by_class
            else "School Administrator, Academic/EMIS Officer & Senior Housemaster"
        ),
        "headers": (
            "Student",
            "Admission No",
            *(("Class",) if by_class else ("House", "Residency")),
            "Missing fields",
            "Missing",
        ),
        "rows": rows,
        "verdict": {
            "headline": (
                f"{completion_rate}% registry completeness — {total - complete} student record(s) with data gaps"
                if total > 0
                else "No active students in selected scope"
            ),
            "notes": [
                f"{counters['guardian']} missing guardian contact (blocks SMS alerts)",
                f"{counters['photo']} missing passport photo (blocks ID card export)",
                f"{counters['dob']} missing date of birth",
            ],
        },
        "summary": (
            ("Students", total),
            ("Fully complete", complete),
            ("With gaps", total - complete),
            ("Completion", f"{completion_rate}%"),
            ("No guardian", counters["guardian"]),
            ("No photo", counters["photo"]),
            *(() if by_class else (("No dormitory", counters["dorm"]),)),
        ),
        "sections": (
            {
                "title": "Gap checklist",
                "headers": ("Field", "Students missing"),
                "rows": (
                    ("No guardian contact", counters["guardian"]),
                    ("No date of birth", counters["dob"]),
                    ("No photo", counters["photo"]),
                    *(
                        ()
                        if by_class
                        else (
                            ("Boarders without dormitory", counters["dorm"]),
                            ("Boarders without room", counters["room"]),
                        )
                    ),
                ),
            },
            {
                "title": f"Registry completeness by {'class' if by_class else 'house'}",
                "headers": (
                    "Class" if by_class else "House",
                    "Active Students",
                    "Fully Complete",
                    "With Gaps",
                    "Missing Guardian",
                    "Missing Photo",
                    "Completeness Rate",
                ),
                "rows": house_hygiene_rows,
            },
        ),
        "highlights": (
            *(
                ()
                if by_class
                else (
                    "Day students are not expected to have a dormitory or room, so those fields are not counted against them.",
                )
            ),
            "Missing guardian contacts block SMS notifications; missing photos block ID card printing.",
        ),
        "point_in_time": True,
    }


def _movement_concern_report(house_id=None, date_from=None, date_to=None, term_id=None, campus_id=None):
    """Report public QR-scan concerns raised about student movements."""
    concerns = MovementConcernReport.objects.select_related(
        "student",
        "student__house",
        "exeat",
    )
    if house_id is not None:
        concerns = concerns.filter(student__house_id=house_id)
    concerns = _apply_campus_filter(
        concerns, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if date_from:
        concerns = concerns.filter(created_at__date__gte=date_from)
    if date_to:
        concerns = concerns.filter(created_at__date__lte=date_to)
    if term_id:
        concerns = concerns.filter(exeat__academic_term_id=term_id)

    headers = ("Raised", "Student", "House", "Pass", "Status", "Details")
    rows = []
    house_concerns = {}
    open_count = 0
    for concern in concerns.order_by("-created_at", "-pk"):
        details = (concern.details or "").strip()
        if len(details) > 90:
            details = details[:87] + "..."
        h_name = concern.student.house.name if concern.student.house else "Unassigned"
        row = (
            timezone.localtime(concern.created_at),
            concern.student.full_name,
            h_name,
            concern.exeat.exeat_number if concern.exeat else "—",
            concern.get_status_display(),
            details or "—",
        )
        rows.append(row)
        bucket = house_concerns.setdefault(
            h_name,
            {"total": 0, "open": 0, "reviewed": 0, "with_pass": 0, "no_pass": 0},
        )
        bucket["total"] += 1
        if concern.status == MovementConcernReport.Status.OPEN:
            open_count += 1
            bucket["open"] += 1
        else:
            bucket["reviewed"] += 1
        if concern.exeat_id:
            bucket["with_pass"] += 1
        else:
            bucket["no_pass"] += 1

    house_concern_rows = [
        (
            h_name,
            stats["total"],
            stats["open"],
            stats["reviewed"],
            stats["with_pass"],
            stats["no_pass"],
        )
        for h_name, stats in sorted(house_concerns.items())
    ]

    return {
        "title": "Movement Concern Reports",
        "ges_purpose": (
            "Public QR-pass verification and community safeguarding alert register "
            "tracking external or checkpoint scans of student ID cards that flagged "
            "an unauthorized or concerning off-campus presence."
        ),
        "ges_audience": "Security Coordinator, Senior Housemaster & Housemasters",
        "headers": headers,
        "rows": rows,
        "verdict": {
            "headline": (
                f"{open_count} open movement concern(s) awaiting review"
                if open_count
                else (
                    f"{len(rows)} movement concern(s) recorded (all reviewed)"
                    if rows
                    else "Zero QR movement concerns raised in period"
                )
            ),
            "notes": [
                f"{open_count} open concern(s)",
                f"{len(rows) - open_count} reviewed concern(s)",
            ],
        },
        "summary": (
            ("Concerns raised", len(rows)),
            ("Open", open_count),
            ("Reviewed", len(rows) - open_count),
        ),
        "sections": (
            {
                "title": "Safeguarding concerns by house & resolution status",
                "headers": (
                    "House",
                    "Concerns Raised",
                    "Open",
                    "Reviewed",
                    "Linked to Pass",
                    "No Active Pass",
                ),
                "rows": house_concern_rows,
            },
        ),
        "highlights": (
            "Concerns are raised by scanning a student ID QR code; details are optional and free text.",
            "Concerns without a linked exeat pass indicate a student scanned off-campus without an active authorized pass.",
        ),
        "point_in_time": False,
    }


def _conduct_normalized_report(
    house_id=None,
    date_from=None,
    date_to=None,
    term_id=None,
    student_scope="all",
    campus_id=None,
):
    """Compare active disciplinary records per 100 students in the selected scope."""
    houses = House.objects.all().order_by("display_order", "name")
    if house_id is not None:
        houses = houses.filter(pk=house_id)
    houses = _apply_campus_filter(houses, campus_id, "campus_id")
    active_students_filter = Q(
        students__status__in=(
            Student.EnrollmentStatus.ENROLLED,
            Student.EnrollmentStatus.APPROVED,
            Student.EnrollmentStatus.IN_PROGRESS,
        )
    )
    residency = {
        "boarding": Student.ResidencyStatus.BOARDING,
        "day": Student.ResidencyStatus.DAY,
    }.get(student_scope)
    if residency:
        active_students_filter &= Q(students__residency=residency)
    student_counts = dict(
        houses.annotate(
            count=Count(
                "students",
                filter=active_students_filter,
                distinct=True,
            )
        ).values_list("pk", "count")
    )
    active_records = DisciplinaryRecord.objects.filter(
        corrected_at__isnull=True,
        student__status__in=(
            Student.EnrollmentStatus.ENROLLED,
            Student.EnrollmentStatus.APPROVED,
            Student.EnrollmentStatus.IN_PROGRESS,
        ),
    )
    active_records = _filter_student_scope(active_records, student_scope)
    if house_id is not None:
        active_records = active_records.filter(student__house_id=house_id)
    active_records = _apply_campus_filter(
        active_records,
        campus_id,
        "student__campus_id",
        fallback_lookups=("student__house__campus_id",),
    )
    if date_from:
        active_records = active_records.filter(created_at__date__gte=date_from)
    if date_to:
        active_records = active_records.filter(created_at__date__lte=date_to)
    if term_id:
        active_records = active_records.filter(academic_term_id=term_id)
    incident_counts = {
        row["student__house_id"]: row
        for row in active_records.values("student__house_id").annotate(
            count=Count("id"),
            distinct_students=Count("student_id", distinct=True),
            minor=Count(
                "id",
                filter=Q(severity=DisciplinaryRecord.Severity.MINOR),
            ),
            major=Count(
                "id",
                filter=Q(severity=DisciplinaryRecord.Severity.MAJOR),
            ),
            critical=Count(
                "id",
                filter=Q(severity=DisciplinaryRecord.Severity.CRITICAL),
            ),
        )
    }
    rows = []
    clean_conduct_rows = []
    for house in houses:
        incident = incident_counts.get(house.pk, {})
        student_count = student_counts[house.pk]
        incident_count = incident.get("count", 0)
        offending_students = incident.get("distinct_students", 0)
        clean_students = max(0, student_count - offending_students)
        clean_rate = (
            round(clean_students * 100 / student_count, 1) if student_count else 100.0
        )
        rate = round(incident_count * 100 / student_count, 1) if student_count else 0
        rows.append(
            (
                house.name,
                student_count,
                incident_count,
                rate,
                incident.get("major", 0),
                incident.get("critical", 0),
            )
        )
        clean_conduct_rows.append(
            (
                house.name,
                student_count,
                clean_students,
                f"{clean_rate}%",
                offending_students,
                incident.get("minor", 0),
            )
        )
    rows.sort(key=lambda row: (-row[3], row[0].casefold()))
    clean_conduct_rows.sort(key=lambda row: (row[0].casefold(),))
    total_incidents = sum(row[2] for row in rows)
    total_students = sum(row[1] for row in rows)
    overall_rate = (
        round(total_incidents * 100 / total_students, 1) if total_students else 0
    )
    population_label = {
        "boarding": "Boarders",
        "day": "Day students",
        "all": "Students",
    }[student_scope]
    rate_label = f"Per 100 {population_label.lower()}"
    return {
        "title": "Conduct Normalized by House Size",
        "ges_purpose": (
            "Inter-house behavioural index normalizing active disciplinary infractions "
            "per 100 students and measuring each house's clean-conduct population "
            "percentage for fair house governance comparison."
        ),
        "ges_audience": "Headmaster, Senior Housemaster & Housemasters",
        "headers": (
            "House",
            population_label,
            "Active incidents",
            rate_label,
            "Major",
            "Critical",
        ),
        "rows": rows,
        "verdict": {
            "headline": (
                f"{overall_rate} active incidents {rate_label.lower()} across {len(rows)} house(s)"
                if rows
                else "No houses configured in scope"
            ),
            "notes": [
                f"Highest rate: {rows[0][0]} ({rows[0][3]})" if rows else "—",
                f"Lowest rate: {rows[-1][0]} ({rows[-1][3]})" if rows else "—",
            ],
        },
        "summary": (
            ("Active incidents", total_incidents),
            (population_label, total_students),
            (rate_label, overall_rate),
            ("Highest rate", f"{rows[0][0]} ({rows[0][3]})" if rows else "—"),
            ("Lowest rate", f"{rows[-1][0]} ({rows[-1][3]})" if rows else "—"),
        ),
        "sections": (
            {
                "title": "House clean-conduct rate & offender concentration",
                "headers": (
                    "House",
                    population_label,
                    "Clean Record Students",
                    "Clean Conduct Rate",
                    "Students with Incidents",
                    "Minor Infractions",
                ),
                "rows": clean_conduct_rows,
            },
        ),
        "highlights": (
            f"The '{rate_label.lower()}' rate compares houses using the current student population in this scope.",
            "Only active (uncorrected) records created within the selected period and term for current students are counted.",
            f"Houses with zero current {population_label.lower()} show a zero rate rather than an undefined ratio.",
        ),
        "point_in_time": False,
    }


def _intervention_effectiveness_report(
    house_id=None,
    date_from=None,
    date_to=None,
    term_id=None,
    student_scope="all",
    campus_id=None,
):
    """Summarize corrections, time to correction, and recurrence by student."""
    records = DisciplinaryRecord.objects.all()
    records = _filter_student_scope(records, student_scope)
    if house_id is not None:
        records = records.filter(student__house_id=house_id)
    records = _apply_campus_filter(
        records, campus_id, "student__campus_id", fallback_lookups=("student__house__campus_id",)
    )
    if date_from:
        records = records.filter(created_at__date__gte=date_from)
    if date_to:
        records = records.filter(created_at__date__lte=date_to)
    if term_id:
        records = records.filter(academic_term_id=term_id)

    by_class = _groups_by_class()
    group_field = "student__class_group__name" if by_class else "student__house__name"
    group_label = "Class" if by_class else "House"
    student_records = {}
    for record in records.values(
        "student_id",
        "student__full_name",
        group_field,
        "created_at",
        "corrected_at",
    ).order_by("student_id", "created_at"):
        entry = student_records.setdefault(
            record["student_id"],
            {
                "name": record["student__full_name"],
                "house": record[group_field]
                or ("No class" if by_class else "Unassigned"),
                "total": 0,
                "corrected": 0,
                "active": 0,
                "durations": [],
                "corrected_times": [],
                "active_times": [],
            },
        )
        entry["total"] += 1
        corrected_at = record["corrected_at"]
        if corrected_at:
            entry["corrected"] += 1
            duration = (corrected_at - record["created_at"]).total_seconds()
            if duration >= 0:
                entry["durations"].append(duration / 3600)
            entry["corrected_times"].append(corrected_at)
        else:
            entry["active"] += 1
            entry["active_times"].append(record["created_at"])

    rows = []
    house_rehab = {}
    recurrence_count = 0
    for entry in student_records.values():
        durations = entry["durations"]
        average_days = (
            round(sum(durations) / len(durations) / 24, 1) if durations else None
        )
        recurrent = bool(
            entry["corrected_times"]
            and entry["active_times"]
            and max(entry["active_times"]) > min(entry["corrected_times"])
        )
        recurrence_count += int(recurrent)
        row = (
            entry["name"],
            entry["house"],
            entry["total"],
            entry["corrected"],
            entry["active"],
            f"{average_days}d" if average_days is not None else "—",
            "Yes" if recurrent else "No",
        )
        rows.append(row)
        bucket = house_rehab.setdefault(
            entry["house"],
            {
                "students": 0,
                "records": 0,
                "corrected": 0,
                "rehabilitated": 0,
                "recurrent": 0,
            },
        )
        bucket["students"] += 1
        bucket["records"] += entry["total"]
        bucket["corrected"] += entry["corrected"]
        if recurrent:
            bucket["recurrent"] += 1
        elif entry["corrected"] > 0:
            bucket["rehabilitated"] += 1

    rows.sort(key=lambda row: (-row[2], row[0].casefold()))
    house_rehab_rows = [
        (
            h_name,
            stats["students"],
            stats["records"],
            stats["corrected"],
            stats["rehabilitated"],
            stats["recurrent"],
        )
        for h_name, stats in sorted(house_rehab.items())
    ]
    corrected_total = sum(row[3] for row in rows)
    active_total = sum(row[4] for row in rows)
    total_records = corrected_total + active_total
    correction_rate = (
        round(corrected_total * 100 / total_records, 1) if total_records else 0
    )
    headers = (
        "Student",
        group_label,
        "Records",
        "Corrected",
        "Active",
        "Avg time to correct",
        "Recurrence after correction",
    )
    return {
        "title": "Intervention / Correction Effectiveness",
        "ges_purpose": (
            "Guidance & Counselling rehabilitation and sanction effectiveness tracker "
            "measuring disciplinary record correction turnaround and post-intervention "
            "student recidivism."
        ),
        "ges_audience": (
            "Guidance & Counselling Coordinator & Disciplinary Committee"
            if by_class
            else "Guidance & Counselling Coordinator, Disciplinary Committee & Housemasters"
        ),
        "headers": headers,
        "rows": rows,
        "verdict": {
            "headline": (
                f"{correction_rate}% record correction rate — {recurrence_count} student(s) re-offended after correction"
                if total_records > 0
                else "No disciplinary records in selected period"
            ),
            "notes": [
                f"{corrected_total} corrected record(s), {active_total} active record(s)",
                f"{recurrence_count} recurring student(s) post-correction",
            ],
        },
        "summary": (
            ("Students", len(rows)),
            ("Records", total_records),
            ("Corrected", corrected_total),
            ("Active", active_total),
            ("Correction rate", f"{correction_rate}%"),
            ("Recurring students", recurrence_count),
        ),
        "sections": (
            {
                "title": f"Rehabilitation & recidivism summary by {group_label.lower()}",
                "headers": (
                    group_label,
                    "Students with Records",
                    "Total Records",
                    "Corrected Records",
                    "Rehabilitated (No Recurrence)",
                    "Re-offended After Correction",
                ),
                "rows": house_rehab_rows,
            },
        ),
        "highlights": (
            "The system records actions taken but not intervention outcomes, so effectiveness is inferred from correction and recurrence, not measured results.",
            "Recurrence means an active record was created after an earlier record for the same student was corrected.",
        ),
        "point_in_time": False,
    }


def get_configuration_audit(date_from=None, date_to=None):
    """Return a date-filtered audit of privileged school configuration changes."""
    events = ConfigurationAuditLog.objects.select_related("actor")
    if date_from:
        events = events.filter(created_at__date__gte=date_from)
    if date_to:
        events = events.filter(created_at__date__lte=date_to)
    events = events.order_by("-created_at", "-pk")

    labels = dict(ConfigurationAuditLog.Event.choices)
    rows = []
    actor_names = set()
    for event in events:
        actor = (
            (event.actor.get_full_name() or "").strip() or event.actor.username
            if event.actor
            else "System"
        )
        actor_names.add(actor)
        rows.append(
            (
                timezone.localtime(event.created_at),
                actor,
                labels.get(event.event, event.event),
                event.description,
            )
        )

    type_rows = [
        (
            labels.get(row["event"], row["event"]),
            row["count"],
        )
        for row in events.values("event")
        .annotate(count=Count("id"))
        .order_by("-count", "event")
    ]
    return {
        "title": "Configuration Audit Trail",
        "ges_purpose": (
            "Immutable institutional governance audit trail logging privileged "
            "administrative changes to school identity, academic terms, SMS state, "
            "and operational settings."
        ),
        "ges_audience": "Headmaster & School System Administrator",
        "headers": ("When", "Actor", "Event", "Description"),
        "rows": rows,
        "summary": (
            ("Events", len(rows)),
            ("Distinct actors", len(actor_names)),
            ("First", rows[-1][0] if rows else "—"),
            ("Latest", rows[0][0] if rows else "—"),
        ),
        "sections": (
            {
                "title": "Events by type",
                "headers": ("Event", "Count"),
                "rows": type_rows,
            },
        ),
        "highlights": (
            "This log is append-only and school-wide; it is not scoped to a single house.",
        ),
        "point_in_time": False,
        "record_count": len(rows),
    }
