"""Gate-side pass verification driven by a scanned card or typed identifier."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db.models import BooleanField, F, Q, Value
from django.utils import timezone

from core.api.base import (
    APIError,
    Conflict,
    Forbidden,
    NotFound,
    api_endpoint,
    idempotent,
    iso,
    parse_json,
    success,
)
from core.api.serializers import (
    exeat_detail,
    exeat_gate_summary,
    exeat_summary,
    gate_duty_payload,
    movement_payload,
    student_summary,
)
from core.api.views.students import _uuid_from_code
from core.models import (
    AuditEvent,
    AcademicYear,
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    SMSDelivery,
    StaffRole,
    Student,
)
from core.permissions import (
    GATE_ROLES,
    can_access_campus,
    can_log_gate_check,
    filter_queryset_by_campus,
    get_gate_house_scope,
)
from core.services.gate_movements import (
    PASS_EXPIRED_MESSAGE,
    log_gate_scan,
    record_gate_departure,
    record_gate_return,
)
from core.services.exeat_times import (
    gate_departure_available_at,
    gate_departure_grace_minutes,
)
from core.services.late_returns import open_late_return_incident
from core.services.operational import active_gate_assignment
from core.services.sms import enqueue_exeat_event_sms
from core.services.student_contacts import resolve_handover


def _exeat_queryset():
    return Exeat.objects.select_related(
        "student",
        "student__house",
        "student__dormitory",
        "movement",
        "reconciliation",
        "approved_by",
        "approved_by_user",
    )


def _reconciliation(exeat):
    return getattr(exeat, "reconciliation", None)


def _movement_state(exeat):
    if exeat is None:
        return "none"
    movement = getattr(exeat, "movement", None)
    reconciliation = _reconciliation(exeat)
    if reconciliation and reconciliation.outcome == "student_out":
        return "out"
    if movement and movement.actual_return:
        return "returned"
    if movement and movement.actual_departure:
        return "out"
    return "awaiting_departure"


def _gate_flags(exeat):
    now = timezone.now()
    movement = getattr(exeat, "movement", None)
    reconciliation = _reconciliation(exeat)
    reconciled_student_out = bool(
        reconciliation
        and reconciliation.outcome == ExeatReconciliation.Outcome.STUDENT_OUT
        and reconciliation.actual_return is None
    )
    reconciled_returned = bool(
        reconciliation
        and (
            reconciliation.outcome == ExeatReconciliation.Outcome.RETURNED
            or reconciliation.actual_return is not None
        )
    )
    departure_available_at = (
        gate_departure_available_at(exeat) if exeat else None
    )
    awaiting_departure = bool(
        exeat
        and exeat.status == Exeat.Status.APPROVED
        and not reconciliation
        and not (movement and movement.actual_departure)
    )
    expired_unused = awaiting_departure and now >= exeat.expected_return
    can_depart = bool(
        awaiting_departure
        and not expired_unused
        and departure_available_at is not None
        and now >= departure_available_at
    )
    can_return = bool(
        exeat
        and exeat.status == Exeat.Status.APPROVED
        and (
            (
                movement
                and movement.actual_departure
                and not movement.actual_return
            )
            or reconciled_student_out
        )
    )
    warnings = []
    if exeat:
        if exeat.status != Exeat.Status.APPROVED:
            warnings.append(
                f"This pass is {exeat.get_status_display().lower()} and cannot be used at the gate."
            )
        if reconciliation and not reconciled_student_out:
            warnings.append("This pass has already been reconciled.")
        elif reconciled_student_out:
            warnings.append(
                "Departure was reconciled off-scan; record the student's return now."
            )
        if (movement and movement.actual_return) or reconciled_returned:
            warnings.append("The student has already returned from this pass.")
        if not reconciliation and now < departure_available_at:
            warnings.append(
                "Departure opens at "
                + timezone.localtime(departure_available_at).strftime(
                    "%d %b %Y, %H:%M"
                )
                + "."
            )
        if expired_unused:
            warnings.append(PASS_EXPIRED_MESSAGE)
        elif (
            exeat.expected_return
            and now > exeat.expected_return
            and not (movement and movement.actual_return)
            and not reconciled_returned
        ):
            warnings.append("This pass is overdue.")
    return can_depart, can_return, warnings


def _payload_for_exeat(request, exeat, match_type):
    can_depart, can_return, warnings = _gate_flags(exeat)
    return {
        "match": match_type,
        "student": student_summary(request, exeat.student),
        "exeat": exeat_detail(exeat),
        "movement_state": _movement_state(exeat),
        "can_depart": can_depart,
        "can_return": can_return,
        "warnings": warnings,
    }


def _audit_scan(request, student, *, match_type, source):
    AuditEvent.record(
        actor=request.api_user,
        action=AuditEvent.Action.STUDENT_SCAN,
        target_type="Student",
        target_id=student.pk,
        summary=f"Scanned {student.full_name} ({student.admission_no})",
        metadata={"source": source, "match_type": match_type},
    )


def _active_exeat(student):
    now = timezone.now()
    departure_cutoff = now + timezone.timedelta(
        minutes=gate_departure_grace_minutes()
    )
    return (
        _exeat_queryset()
        .filter(student=student, status=Exeat.Status.APPROVED)
        .filter(
            Q(expected_departure__lte=departure_cutoff, expected_return__gt=now)
            | Q(movement__actual_departure__isnull=False)
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
        )
        .filter(Q(movement__isnull=True) | Q(movement__actual_return__isnull=True))
        .filter(
            Q(reconciliation__isnull=True)
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
        )
        .order_by("-expected_departure", "-created_at")
        .first()
    )


def _overview_page(request, queryset, serialize, parameter):
    try:
        page = int(request.GET.get(parameter, 1))
        page_size = int(request.GET.get("page_size", 25))
    except (TypeError, ValueError):
        raise APIError(
            "invalid_pagination",
            f"{parameter} and page_size must be positive integers.",
        )
    if page < 1 or page_size < 1 or page_size > 100:
        raise APIError(
            "invalid_pagination",
            "Page must be positive and page_size must be between 1 and 100.",
        )
    total = queryset.count()
    pages = (total + page_size - 1) // page_size if total else 0
    offset = (page - 1) * page_size
    return {
        "items": [serialize(row) for row in queryset[offset : offset + page_size]],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
            "has_next": page < pages,
            "has_previous": page > 1 and total > 0,
        },
    }


@api_endpoint(["GET"], roles=GATE_ROLES, features=("exeat_gate",))
def overview(request):
    """Return the gate-terminal's scoped presence, movement and queue summary."""
    user = request.api_user
    house_scope = get_gate_house_scope(user)
    now = timezone.now()
    profile = getattr(user, "profile", None)
    current_duty = None
    if user.is_superuser or (profile and profile.can_log_gate_movement()):
        assignment = active_gate_assignment(user, at=now)
        if assignment is not None:
            current_duty = gate_duty_payload(assignment)

    active_movements = filter_queryset_by_campus(
        user,
        ExeatMovement.objects.filter(
            actual_departure__isnull=False,
            actual_return__isnull=True,
        ).select_related("exeat", "exeat__student", "exeat__student__house"),
        "exeat__student__campus_id",
        fallback_campus_lookups=("exeat__student__house__campus_id",),
    )
    active_reconciliations = filter_queryset_by_campus(
        user,
        ExeatReconciliation.objects.filter(
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_return__isnull=True,
        ).select_related("exeat", "exeat__student", "exeat__student__house"),
        "exeat__student__campus_id",
        fallback_campus_lookups=("exeat__student__house__campus_id",),
    )
    if house_scope is not None:
        active_movements = active_movements.filter(
            exeat__student__house_id=house_scope.pk
        )
        active_reconciliations = active_reconciliations.filter(
            exeat__student__house_id=house_scope.pk
        )

    currently_out_count = active_movements.count() + active_reconciliations.count()
    overdue_count = (
        active_movements.filter(exeat__expected_return__lte=now).count()
        + active_reconciliations.filter(exeat__expected_return__lte=now).count()
    )
    boarders = filter_queryset_by_campus(
        user,
        Student.objects.exclude(
            status=Student.EnrollmentStatus.COMPLETED
        ).filter(residency=Student.ResidencyStatus.BOARDING),
        "campus_id",
        fallback_campus_lookups=("house__campus_id",),
    )
    if house_scope is not None:
        boarders = boarders.filter(house_id=house_scope.pk)
    total_boarders = boarders.count()

    active_out = (
        active_movements.order_by()
        .values(
            "exeat_id",
            "actual_departure",
            student_name=F("exeat__student__full_name"),
            exeat_number=F("exeat__exeat_number"),
            expected_return=F("exeat__expected_return"),
            reconciled=Value(False, output_field=BooleanField()),
        )
    )
    active_out_reconciliations = active_reconciliations.order_by().values(
        "exeat_id",
        "actual_departure",
        student_name=F("exeat__student__full_name"),
        exeat_number=F("exeat__exeat_number"),
        expected_return=F("exeat__expected_return"),
        reconciled=Value(True, output_field=BooleanField()),
    )
    active_out = active_out.union(active_out_reconciliations).order_by(
        "actual_departure"
    )

    current_year = AcademicYear.objects.filter(is_current=True).first()
    year_movements = ExeatMovement.objects.none()
    year_departures = 0
    year_returns = 0
    gate_operations_are_personal = False
    if current_year:
        year_range = (current_year.start_date, current_year.end_date)
        year_movements = ExeatMovement.objects.filter(
            Q(actual_departure__date__range=year_range)
            | Q(actual_return__date__range=year_range)
        )
        profile = getattr(user, "profile", None)
        if profile and profile.role == StaffRole.GATE_OFFICER:
            gate_operations_are_personal = True
            officer_name = user.get_full_name() or user.get_username()
            departure_actor = Q(departure_recorded_by_user=user) | Q(
                departure_recorded_by=officer_name
            )
            return_actor = Q(return_recorded_by_user=user) | Q(
                return_recorded_by=officer_name
            )
            year_departures = ExeatMovement.objects.filter(
                departure_actor,
                actual_departure__date__range=year_range,
            ).count()
            year_returns = ExeatMovement.objects.filter(
                return_actor,
                actual_return__date__range=year_range,
            ).count()
            year_movements = ExeatMovement.objects.filter(
                Q(departure_actor, actual_departure__date__range=year_range)
                | Q(return_actor, actual_return__date__range=year_range)
            )
        else:
            year_departures = ExeatMovement.objects.filter(
                actual_departure__date__range=year_range
            ).count()
            year_returns = ExeatMovement.objects.filter(
                actual_return__date__range=year_range
            ).count()

    recent_movements = filter_queryset_by_campus(
        user,
        year_movements.filter(
            actual_departure__isnull=False
        ).select_related("exeat", "exeat__student", "exeat__student__house"),
        "exeat__student__campus_id",
        fallback_campus_lookups=("exeat__student__house__campus_id",),
    )
    if house_scope is not None:
        recent_movements = recent_movements.filter(
            exeat__student__house_id=house_scope.pk
        )
    recent_movements = recent_movements.order_by("-updated_at")

    awaiting_departures = filter_queryset_by_campus(
        user,
        Exeat.objects.filter(
            status=Exeat.Status.APPROVED,
            movement__actual_departure__isnull=True,
            reconciliation__isnull=True,
        ).select_related("student", "student__house", "student__dormitory", "movement"),
        "student__campus_id",
        fallback_campus_lookups=("student__house__campus_id",),
    )
    if house_scope is not None:
        awaiting_departures = awaiting_departures.filter(
            student__house_id=house_scope.pk
        )
    awaiting_departures = awaiting_departures.order_by("-expected_departure")

    def movement_payload(row):
        return {
            "exeat_id": str(row["exeat_id"]),
            "exeat_number": row["exeat_number"],
            "student_name": row["student_name"],
            "actual_departure": iso(row["actual_departure"]),
            "expected_return": iso(row["expected_return"]),
            "is_overdue": bool(row["expected_return"] and row["expected_return"] <= now),
            "reconciled": row["reconciled"],
        }

    def serialize_movement(row):
        return {
            "exeat_id": str(row.exeat_id),
            "exeat_number": row.exeat.exeat_number,
            "student_name": row.exeat.student.full_name,
            "house": row.exeat.student.house.name if row.exeat.student.house_id else "",
            "actual_departure": iso(row.actual_departure),
            "actual_return": iso(row.actual_return),
            "expected_return": iso(row.exeat.expected_return),
            "is_overdue": row.is_overdue,
        }

    def serialize_awaiting(exeat):
        return {
            "id": str(exeat.pk),
            "exeat_number": exeat.exeat_number,
            "student": {
                "id": str(exeat.student_id),
                "full_name": exeat.student.full_name,
                "admission_no": exeat.student.admission_no,
                "house": exeat.student.house.name if exeat.student.house_id else "",
                "dormitory": (
                    exeat.student.dormitory.name
                    if exeat.student.dormitory_id
                    else ""
                ),
            },
            "expected_departure": iso(exeat.expected_departure),
            "expected_return": iso(exeat.expected_return),
            "destination": exeat.destination,
        }

    active_out_payload = _overview_page(
        request, active_out, movement_payload, "active_page"
    )
    # Add a discriminator to the union projection while preserving identical
    # SQL column types on both sides.
    recent_payload = _overview_page(
        request, recent_movements, serialize_movement, "movement_page"
    )
    awaiting_payload = _overview_page(
        request, awaiting_departures, serialize_awaiting, "awaiting_page"
    )
    return success(
        request,
        {
            "current_duty": current_duty,
            "summary": {
                "total_boarders": total_boarders,
                "currently_out": currently_out_count,
                "overdue": overdue_count,
                "in_campus": max(0, total_boarders - currently_out_count),
                "awaiting_departure": awaiting_departures.count(),
                "academic_year_departures": year_departures,
                "academic_year_returns": year_returns,
                "academic_year": (
                    {
                        "id": str(current_year.pk),
                        "name": current_year.name,
                        "start_date": iso(current_year.start_date),
                        "end_date": iso(current_year.end_date),
                    }
                    if current_year
                    else None
                ),
                "gate_operations_are_personal": gate_operations_are_personal,
            },
            "active_out": active_out_payload,
            "recent_movements": recent_payload,
            "awaiting_departures": awaiting_payload,
        },
    )


@api_endpoint(["POST"], roles=GATE_ROLES, features=("exeat_gate",))
def verify(request):
    payload = parse_json(request)
    code = str(payload.get("code") or "").strip()
    if not code:
        raise APIError(
            "validation_error",
            "Scan a card or enter an exeat number, admission number, or index number.",
            fields={"code": ["This field is required."]},
        )
    if len(code) < 2:
        raise APIError(
            "query_too_short",
            "Enter at least two characters.",
            status=400,
        )

    house_scope = get_gate_house_scope(request.api_user)
    student_qs = filter_queryset_by_campus(
        request.api_user,
        Student.objects.select_related(
            "programme",
            "house",
            "dormitory",
            "class_group",
        ),
        "campus_id",
        fallback_campus_lookups=("house__campus_id",),
    )
    exeat_qs = filter_queryset_by_campus(
        request.api_user,
        _exeat_queryset(),
        "student__campus_id",
        fallback_campus_lookups=("student__house__campus_id",),
    )
    if house_scope is not None:
        student_qs = student_qs.filter(house=house_scope)
        exeat_qs = exeat_qs.filter(student__house=house_scope)

    def gate_exeat_payload(exeat):
        if exeat is None:
            return None
        profile = getattr(request.api_user, "profile", None)
        if (
            not request.api_user.is_superuser
            and profile is not None
            and profile.role == StaffRole.GATE_OFFICER
        ):
            return exeat_gate_summary(exeat)
        return exeat_detail(exeat)

    # 1. Student ID QR (a UUID, optionally embedded in a public verification URL).
    token = _uuid_from_code(code)
    if token is not None:
        student = student_qs.filter(public_token=token).first()
        if student is not None:
            if student.public_token_expired:
                raise APIError(
                    "qr_expired",
                    "This student's ID QR code has expired. Ask the school office to reissue it.",
                    status=410,
                )
            exeat = _active_exeat(student)
            recent = list(
                exeat_qs.filter(student=student).order_by("-created_at")[:5]
            )
            can_depart, can_return, warnings = _gate_flags(exeat)
            log_gate_scan(
                raw_query=code,
                officer=request.api_user,
                student=student,
                exeat=exeat,
                scan_result=None,
            )
            _audit_scan(request, student, match_type="student_qr", source="api_gate_verify")
            return success(
                request,
                {
                    "match": "student",
                    "student": student_summary(request, student),
                    "exeat": gate_exeat_payload(exeat),
                    "exeats": [gate_exeat_payload(row) for row in recent],
                    "movement_state": _movement_state(exeat),
                    "can_depart": can_depart,
                    "can_return": can_return,
                    "warnings": warnings,
                },
            )

    # 2. Exact pass number, regardless of status, so the officer can see why a
    #    pending or cancelled pass cannot be used.
    exeat = exeat_qs.filter(exeat_number__iexact=code).first()
    if exeat is not None:
        log_gate_scan(
            raw_query=code,
            officer=request.api_user,
            student=exeat.student,
            exeat=exeat,
            scan_result=None,
        )
        return success(request, _payload_for_exeat(request, exeat, "exeat_number"))

    # 3. Admission or index number.
    student = student_qs.filter(
        Q(admission_no__iexact=code) | Q(index_number__iexact=code)
    ).first()
    if student is not None:
        exeat = _active_exeat(student)
        can_depart, can_return, warnings = _gate_flags(exeat)
        log_gate_scan(
            raw_query=code,
            officer=request.api_user,
            student=student,
            exeat=exeat,
            scan_result=None,
        )
        _audit_scan(
            request, student, match_type="admission_number", source="api_gate_verify"
        )
        return success(
            request,
            {
                "match": "student",
                "student": student_summary(request, student),
                "exeat": gate_exeat_payload(exeat),
                "exeats": [],
                "movement_state": _movement_state(exeat),
                "can_depart": can_depart,
                "can_return": can_return,
                "warnings": warnings,
            },
        )

    # 4. Partial pass number: return a ranked disambiguation list, never pick
    #    a pass on the officer's behalf.
    now = timezone.now()
    candidates = list(
        exeat_qs
        .filter(
            exeat_number__icontains=code,
            status=Exeat.Status.APPROVED,
        )
        .filter(Q(movement__isnull=True) | Q(movement__actual_return__isnull=True))
    )
    if candidates:
        candidates.sort(key=lambda row: _gate_sort_key(row, now))
        return success(
            request,
            {
                "match": "ambiguous",
                "student": None,
                "exeat": None,
                "candidates": [exeat_summary(row) for row in candidates[:20]],
                "warnings": [
                    "Several passes match. Scan the student card or choose the pass explicitly."
                ],
            },
        )

    return success(
        request,
        {
            "match": "none",
            "student": None,
            "exeat": None,
            "warnings": ["No student or pass matches that code."],
        },
    )


def _gate_sort_key(exeat, now):
    movement = getattr(exeat, "movement", None)
    if movement and movement.actual_departure and not movement.actual_return:
        return (0, -movement.actual_departure.timestamp())
    available_at = gate_departure_available_at(exeat)
    if available_at <= now <= exeat.expected_return:
        return (1, exeat.expected_return.timestamp())
    if now < available_at:
        return (2, available_at.timestamp())
    return (3, -exeat.expected_return.timestamp())


def _gate_exeat(payload, actor=None):
    exeat_id = payload.get("exeat_id") or payload.get("exeat")
    if not exeat_id:
        raise APIError(
            "validation_error",
            "An exeat id is required.",
            fields={"exeat_id": ["This field is required."]},
        )
    exeat = _exeat_queryset().filter(pk=exeat_id).first()
    if exeat is None:
        raise NotFound("That exeat pass was not found.")
    if actor is not None and not can_access_campus(
        actor,
        exeat.student.campus_id,
        fallback_campus_id=(
            exeat.student.house.campus_id if exeat.student.house_id else None
        ),
    ):
        raise NotFound("That exeat pass was not found.")
    return exeat


def _serialize_actor_name(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value
    return value.get_full_name() or value.get_username()


def _movement_data(movement):
    if isinstance(movement, ExeatReconciliation):
        return {
            "actual_departure": iso(movement.actual_departure),
            "actual_return": iso(movement.actual_return),
            "departure_recorded_by": _serialize_actor_name(movement.reconciled_by),
            "return_recorded_by": _serialize_actor_name(movement.return_recorded_by),
        }
    return {
        "actual_departure": iso(getattr(movement, "actual_departure", None)),
        "actual_return": iso(getattr(movement, "actual_return", None)),
        "departure_recorded_by": _serialize_actor_name(
            getattr(movement, "departure_recorded_by", "")
        ),
        "return_recorded_by": _serialize_actor_name(
            getattr(movement, "return_recorded_by", "")
        ),
        "handover": getattr(movement, "handover_kind", ""),
        "collected_by": getattr(movement, "collected_by_label", ""),
    }


def _handover(payload, student):
    """The collector the app sent. Older app versions send none."""
    if not payload.get("handover"):
        return None
    try:
        return resolve_handover(
            student,
            payload.get("handover"),
            name=payload.get("collector_name"),
            phone=payload.get("collector_phone"),
            note=payload.get("handover_note"),
        )
    except ValidationError as error:
        raise Conflict(error.messages[0], code="handover_refused")


def _require_gate_duty(actor):
    if not can_log_gate_check(actor):
        raise Forbidden(
            "An active gate-duty assignment is required to record movements.",
            code="gate_duty_required",
        )


@api_endpoint(["POST"], roles=GATE_ROLES, features=("exeat_gate",))
@idempotent
def depart(request):
    payload = parse_json(request)
    actor = request.api_user
    exeat = _gate_exeat(payload, actor=actor)
    _require_gate_duty(actor)
    recorded_by = actor.get_full_name() or actor.get_username()
    handover = _handover(payload, exeat.student)
    try:
        movement, recorded, reconciled = record_gate_departure(
            exeat, actor=actor, recorded_by=recorded_by, handover=handover
        )
    except ValueError as error:
        raise Conflict(str(error), code="gate_state_error")
    if not recorded:
        raise Conflict(
            "Gate departure is already recorded for this pass.",
            code="movement_recorded",
        )
    enqueue_exeat_event_sms(exeat, SMSDelivery.EventType.DEPARTURE)
    exeat.refresh_from_db()
    return success(
        request,
        {
            "recorded": True,
            "exeat": exeat_detail(exeat),
            "movement": _movement_data(movement),
            "roll_call_reconciled": reconciled,
        },
    )


@api_endpoint(["POST"], roles=GATE_ROLES, features=("exeat_gate",))
@idempotent
def record_return(request):
    payload = parse_json(request)
    actor = request.api_user
    exeat = _gate_exeat(payload, actor=actor)
    _require_gate_duty(actor)
    recorded_by = actor.get_full_name() or actor.get_username()
    try:
        movement, recorded = record_gate_return(
            exeat, actor=actor, recorded_by=recorded_by
        )
    except ValueError as error:
        raise Conflict(str(error), code="gate_state_error")
    if movement is None:
        raise Conflict(
            "A return cannot be recorded without a confirmed departure. "
            "Use the reconciliation workflow if the departure was missed.",
            code="return_without_departure",
        )
    if not recorded:
        raise Conflict(
            "Gate return is already recorded for this pass.",
            code="movement_recorded",
        )
    source = (
        "gate reconciliation"
        if isinstance(movement, ExeatReconciliation)
        else "gate movement"
    )
    open_late_return_incident(
        exeat, actual_return=getattr(movement, "actual_return", None), source=source
    )
    enqueue_exeat_event_sms(exeat, SMSDelivery.EventType.RETURN)
    exeat.refresh_from_db()
    return success(
        request,
        {
            "recorded": True,
            "exeat": exeat_detail(exeat),
            "movement": _movement_data(movement),
        },
    )
