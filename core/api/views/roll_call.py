"""Roll-call muster endpoints for house staff."""
from __future__ import annotations

import uuid
from datetime import date

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import Count, Prefetch, Q

from core.api.base import (
    APIError,
    Conflict,
    NotFound,
    api_endpoint,
    apply_ordering,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.api.serializers import (
    roll_call_correction_detail,
    roll_call_correction_summary,
    roll_call_entry_payload,
    roll_call_session_payload,
)
from core.models import (
    Dormitory,
    Exeat,
    RollCallAbsenceFollowUp,
    RollCallCorrection,
    RollCallEntry,
    RollCallSession,
    StaffRole,
)
from core.permissions import (
    ROLL_CALL_CORRECTION_ROLES,
    ROLL_CALL_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    filter_queryset_by_roll_call_dormitory,
)
from core.services.roll_call import (
    complete_roll_call_session,
    create_roll_call_session,
    validate_roll_call_start_time,
    mark_all_present,
    resolve_absence_follow_up,
    resolve_roll_call_conductor,
    update_entry_status,
    apply_roll_call_mark_with_idempotency,
    void_roll_call_session,
)
from core.services.roll_call_corrections import (
    RollCallCorrectionError,
    cancel_roll_call_correction,
    request_roll_call_correction,
    review_roll_call_correction,
)

ORDERING_FIELDS = {
    "date",
    "created_at",
    "updated_at",
    "status",
    "session_type",
    "house__name",
}


def _parse_date(value):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise APIError(
            "validation_error",
            "inspection_date must be an ISO date (YYYY-MM-DD).",
            fields={"inspection_date": ["Use YYYY-MM-DD."]},
        )


def _count_annotations():
    return {
        "roll_call_total_students": Count("entries"),
        "roll_call_present_count": Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.PRESENT)
        ),
        "roll_call_absent_count": Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.ABSENT)
        ),
        "roll_call_on_exeat_count": Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.ON_EXEAT)
        ),
        "roll_call_infirmary_count": Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.INFIRMARY)
        ),
        "roll_call_unmarked_count": Count(
            "entries", filter=Q(entries__status=RollCallEntry.Status.UNMARKED)
        ),
    }


def _session_queryset():
    return (
        RollCallSession.objects.exclude(status=RollCallSession.Status.VOIDED)
        .select_related(
            "house",
            "dormitory",
            "academic_term",
            "academic_term__academic_year",
            "conducted_by",
            "conducted_by__user",
            "created_by",
        )
        .annotate(**_count_annotations())
        .all()
    )


def _apply_dormitory_scope(user, queryset, lookup="dormitory_id"):
    return filter_queryset_by_roll_call_dormitory(
        user, queryset, lookup
    )


def _get_session(user, session_id):
    session = _apply_dormitory_scope(
        user,
        _session_queryset(),
    ).filter(pk=session_id).first()
    if session is None:
        raise NotFound("That roll-call session was not found.")
    return session


def _entries_for(session):
    entries = list(
        session.entries.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
        )
        .prefetch_related(
            Prefetch(
                "absence_follow_ups",
                queryset=RollCallAbsenceFollowUp.objects.order_by("-created_at"),
                to_attr="_api_absence_follow_ups",
            )
        )
        .order_by("student__full_name")
    )
    student_ids = [entry.student_id for entry in entries]
    active_ids = set(
        Exeat.objects.filter(student_id__in=student_ids, is_active=True).values_list(
            "student_id", flat=True
        )
    )
    for entry in entries:
        entry.student._has_active_exeat = entry.student_id in active_ids
        entry._api_latest_absence_follow_up = (
            entry._api_absence_follow_ups[0]
            if entry._api_absence_follow_ups
            else None
        )
    return entries


def _detail_payload(request, session):
    payload = roll_call_session_payload(session)
    payload["entries"] = [
        roll_call_entry_payload(request, entry) for entry in _entries_for(session)
    ]
    return payload


def _validate_session_type(value):
    if value in (None, ""):
        return RollCallSession.SessionType.EVENING
    if value not in RollCallSession.SessionType.values:
        raise APIError(
            "validation_error",
            "Unknown roll-call session type.",
            fields={
                "session_type": [
                    f"Use one of: {', '.join(RollCallSession.SessionType.values)}."
                ]
            },
        )
    return value


@api_endpoint(
    ["GET", "POST"], roles=ROLL_CALL_ROLES, features=("roll_call",)
)
@idempotent
def sessions(request):
    user = request.api_user
    if request.method == "POST":
        return _start_session(request)

    queryset = _session_queryset()
    queryset = _apply_dormitory_scope(user, queryset)

    status = (request.GET.get("status") or "").strip()
    if status:
        if status not in RollCallSession.Status.values:
            raise APIError(
                "validation_error",
                "Unknown roll-call status.",
                fields={
                    "status": [
                        f"Use one of: {', '.join(RollCallSession.Status.values)}."
                    ]
                },
            )
        queryset = queryset.filter(status=status)

    session_type = (request.GET.get("session_type") or "").strip()
    if session_type:
        if session_type not in RollCallSession.SessionType.values:
            raise APIError(
                "validation_error",
                "Unknown roll-call session type.",
                fields={
                    "session_type": [
                        f"Use one of: {', '.join(RollCallSession.SessionType.values)}."
                    ]
                },
            )
        queryset = queryset.filter(session_type=session_type)

    inspection_date = _parse_date(request.GET.get("date"))
    if inspection_date is not None:
        queryset = queryset.filter(date=inspection_date)

    house_id = (request.GET.get("house_id") or "").strip()
    if house_id:
        try:
            house_uuid = uuid.UUID(house_id)
        except (ValueError, AttributeError):
            raise APIError(
                "invalid_filter",
                "house_id must be a valid UUID.",
                fields={"house_id": ["Must be a valid UUID."]},
            )
        queryset = queryset.filter(house_id=house_uuid)

    queryset = apply_ordering(
        request, queryset, ORDERING_FIELDS, default="-date,-created_at"
    )
    items, pagination = paginate(request, queryset, roll_call_session_payload)
    return success(request, items, pagination=pagination)


def _start_session(request):
    user = request.api_user
    payload = parse_json(request)
    allowed = {
        "dormitory_id",
        "house_id",
        "session_type",
        "inspection_date",
        "notes",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise APIError(
            "validation_error",
            "Remove unsupported roll-call session fields.",
            fields={
                field: ["This field is not accepted."]
                for field in sorted(unknown)
            },
        )
    session_type = _validate_session_type(payload.get("session_type"))
    dormitory_id = payload.get("dormitory_id")
    if not dormitory_id:
        raise APIError(
            "validation_error",
            "Select a dormitory before starting roll call.",
            fields={"dormitory_id": ["This field is required."]},
        )
    try:
        dormitory_id = uuid.UUID(str(dormitory_id))
    except (TypeError, ValueError, AttributeError):
        raise APIError(
            "validation_error",
            "dormitory_id must be a UUID.",
            fields={"dormitory_id": ["Use a valid UUID."]},
        )
    dormitory = _apply_dormitory_scope(
        user,
        Dormitory.objects.select_related("house"),
        "pk",
    ).filter(pk=dormitory_id).first()
    if dormitory is None:
        raise APIError(
            "validation_error",
            "Select an assigned dormitory.",
            fields={
                "dormitory_id": [
                    "This dormitory is not available to this account."
                ]
            },
        )
    requested_house_id = payload.get("house_id")
    if requested_house_id and str(dormitory.house_id) != str(requested_house_id):
        raise APIError(
            "validation_error",
            "The selected dormitory does not belong to house_id.",
            fields={"house_id": ["Use the house that contains dormitory_id."]},
        )
    inspection_date = _parse_date(payload.get("inspection_date"))
    notes = str(payload.get("notes") or "").strip()
    house = dormitory.house

    conducted_by = resolve_roll_call_conductor(user, house)

    try:
        validate_roll_call_start_time(session_type)
    except DjangoValidationError as error:
        raise APIError(
            "validation_error",
            " ".join(error.messages),
            fields={"session_type": error.messages},
        ) from error

    session = create_roll_call_session(
        house=house,
        session_type=session_type,
        inspection_date=inspection_date,
        conducted_by=conducted_by,
        created_by=user,
        dormitory=dormitory,
        notes=notes,
    )
    reused = bool(getattr(session, "reused_existing", False))
    session = _get_session(user, session.pk)
    return success(
        request,
        _detail_payload(request, session),
        status=200 if reused else 201,
        meta={"reused_existing": reused},
    )


@api_endpoint(["GET"], roles=ROLL_CALL_ROLES, features=("roll_call",))
def session_detail(request, session_id):
    session = _get_session(request.api_user, session_id)
    return success(request, _detail_payload(request, session))


@api_endpoint(
    ["POST"], roles=ROLL_CALL_ROLES, features=("roll_call",)
)
@idempotent
def update_entry(request, session_id, entry_id):
    session = _get_session(request.api_user, session_id)
    entry = (
        RollCallEntry.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
            "session",
        )
        .filter(pk=entry_id, session=session)
        .first()
    )
    if entry is None:
        raise NotFound("That roll-call entry was not found in this session.")

    payload = parse_json(request)
    status = payload.get("status")
    if status not in RollCallEntry.Status.values:
        raise APIError(
            "validation_error",
            "Unknown attendance status.",
            fields={
                "status": [
                    f"Use one of: {', '.join(RollCallEntry.Status.values)}."
                ]
            },
        )
    remarks = str(payload.get("remarks") or "").strip()
    if len(remarks) > 200:
        raise APIError(
            "validation_error",
            "Remarks must be 200 characters or fewer.",
            fields={"remarks": ["Keep remarks under 200 characters."]},
        )

    try:
        raw_mark_key = (
            request.META.get("HTTP_IDEMPOTENCY_KEY") or ""
        ).strip()
        entry, replayed = apply_roll_call_mark_with_idempotency(
            entry,
            status,
            remarks=remarks,
            updated_by=request.api_user,
            operation_key=raw_mark_key or None,
        )
    except ValueError as error:
        raise Conflict(str(error), code="roll_call_state_error")

    session = _get_session(request.api_user, session_id)
    entry = (
        RollCallEntry.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
        )
        .filter(pk=entry.pk)
        .first()
    )
    active = Exeat.objects.filter(
        student_id=entry.student_id, is_active=True
    ).exists()
    entry.student._has_active_exeat = active
    response = success(
        request,
        {
            "entry": roll_call_entry_payload(request, entry),
            "session": roll_call_session_payload(session),
        },
    )
    if replayed:
        response["Idempotent-Replayed"] = "true"
    return response


@api_endpoint(
    ["POST"], roles=ROLL_CALL_ROLES, features=("roll_call",)
)
@idempotent
def mark_session_present(request, session_id):
    session = _get_session(request.api_user, session_id)
    try:
        updated = mark_all_present(session, corrected_by=request.api_user)
    except ValueError as error:
        raise Conflict(str(error), code="roll_call_state_error")
    session = _get_session(request.api_user, session_id)
    return success(
        request,
        {
            "updated": updated,
            "session": roll_call_session_payload(session),
        },
    )


@api_endpoint(
    ["POST"], roles=ROLL_CALL_ROLES, features=("roll_call",)
)
@idempotent
def complete_session(request, session_id):
    session = _get_session(request.api_user, session_id)
    already_completed = session.status == RollCallSession.Status.COMPLETED
    try:
        complete_roll_call_session(session)
    except ValueError as error:
        raise Conflict(str(error), code="roll_call_state_error")
    session = _get_session(request.api_user, session_id)
    return success(
        request,
        {
            "completed": True,
            "already_completed": already_completed,
            "session": roll_call_session_payload(session),
        },
    )


@api_endpoint(["POST"], roles=ROLL_CALL_ROLES, features=("roll_call",))
@idempotent
def void_session(request, session_id):
    user = request.api_user
    is_admin = user.is_superuser or (
        getattr(getattr(user, "profile", None), "role", None)
        in (StaffRole.HEADMASTER, StaffRole.ADMIN)
    )
    queryset = RollCallSession.objects.select_related("house", "conducted_by__user")
    if not is_admin:
        queryset = queryset.filter(
            Q(created_by=user)
            | Q(created_by__isnull=True, conducted_by__user=user)
        )
    queryset = _apply_dormitory_scope(user, queryset)
    session = queryset.filter(pk=session_id).first()
    if session is None:
        raise NotFound("That roll-call session was not found.")
    voided = void_roll_call_session(session, actor=user)
    return success(
        request,
        {
            "voided": True,
            "session": roll_call_session_payload(voided),
        },
    )


def _absence_follow_up_payload(follow_up):
    return {
        "id": str(follow_up.pk),
        "entry_id": str(follow_up.entry_id),
        "session_id": str(follow_up.entry.session_id),
        "status": follow_up.status,
        "status_display": follow_up.get_status_display(),
        "resolution_note": follow_up.resolution_note,
        "resulting_status": follow_up.resulting_status,
        "resolved_at": (
            follow_up.resolved_at.isoformat() if follow_up.resolved_at else None
        ),
        "resolved_by": follow_up.resolved_by_display,
    }


@api_endpoint(["POST"], roles=ROLL_CALL_ROLES, features=("roll_call",))
@idempotent
def resolve_absence_follow_up_view(request, follow_up_id):
    queryset = RollCallAbsenceFollowUp.objects.select_related(
        "entry__session__house",
        "entry__student",
        "entry__student__house",
        "entry__student__dormitory",
        "entry__student__class_group",
        "resolved_by",
    )
    queryset = _apply_dormitory_scope(
        request.api_user, queryset, "entry__session__dormitory_id"
    )
    follow_up = queryset.filter(pk=follow_up_id).first()
    if follow_up is None:
        raise NotFound("That absence follow-up was not found.")

    payload = parse_json(request)
    allowed = {"resolution", "resulting_status", "resolution_note"}
    unknown = set(payload) - allowed
    if unknown:
        raise APIError(
            "validation_error",
            "Remove unsupported absence follow-up fields.",
            fields={
                field: ["This field cannot be changed here."]
                for field in sorted(unknown)
            },
        )
    resolution = payload.get("resolution")
    resolution_note = payload.get("resolution_note")
    if not isinstance(resolution_note, str) or not resolution_note.strip():
        raise APIError(
            "validation_error",
            "A resolution note is required.",
            fields={"resolution_note": ["Enter a brief review note."]},
        )
    if len(resolution_note) > 1000:
        raise APIError(
            "validation_error",
            "The resolution note is too long.",
            fields={"resolution_note": ["Use no more than 1000 characters."]},
        )
    resulting_status = payload.get("resulting_status", "")
    try:
        conduct_record = resolve_absence_follow_up(
            follow_up,
            resolution,
            request.api_user,
            resolution_note,
            resulting_status,
            logged_by=getattr(request.api_user, "housemaster", None),
        )
    except ValueError as error:
        raise Conflict(str(error), code="roll_call_state_error") from error

    follow_up.refresh_from_db()
    entry = follow_up.entry
    entry.refresh_from_db()
    entry._api_latest_absence_follow_up = follow_up
    return success(
        request,
        {
            "follow_up": _absence_follow_up_payload(follow_up),
            "entry": roll_call_entry_payload(request, entry),
            "conduct_record_id": (
                str(conduct_record.pk) if conduct_record is not None else None
            ),
        },
    )


# ---------------------------------------------------------------------------
# Post-closure corrections
# ---------------------------------------------------------------------------
CORRECTION_ORDERING_FIELDS = {"created_at", "reviewed_at", "status"}


def _correction_queryset():
    return RollCallCorrection.objects.select_related(
        "entry",
        "entry__student",
        "entry__student__house",
        "entry__session",
        "entry__session__house",
        "requested_by",
        "requested_by__profile",
        "requested_by__housemaster__house",
        "reviewed_by",
        "reviewed_by__profile",
        "reviewed_by__housemaster__house",
    )


def _scoped_corrections(user):
    return filter_queryset_by_roll_call_dormitory(
        user,
        _correction_queryset(),
        "entry__session__dormitory_id",
    )


def _get_correction(user, correction_id):
    correction = _scoped_corrections(user).filter(pk=correction_id).first()
    if correction is None:
        raise NotFound("That roll-call correction was not found.")
    return correction


def _uuid_filter(request, name):
    raw = (request.GET.get(name) or "").strip()
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError):
        raise APIError("invalid_filter", f"{name} must be a UUID.")


def _raise_correction_error(error):
    status = 400
    if error.code in {"approval_forbidden", "cancellation_forbidden"}:
        status = 403
    elif error.code != "validation_error":
        status = 409
    raise APIError(
        error.code,
        str(error),
        status=status,
        fields=error.fields or None,
    )


def _validate_correction_request(entry, payload):
    requested_status = str(payload.get("requested_status") or "").strip()
    requested_remarks = str(payload.get("requested_remarks") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    evidence = str(payload.get("evidence") or "").strip()

    fields = {}
    if requested_status not in RollCallEntry.Status.values:
        fields["requested_status"] = [
            f"Use one of: {', '.join(RollCallEntry.Status.values)}."
        ]
    elif requested_status == entry.status:
        fields["requested_status"] = ["The requested status is already recorded."]
    if len(requested_remarks) > 200:
        fields["requested_remarks"] = ["Keep remarks under 200 characters."]
    if not reason:
        fields["reason"] = ["This field is required."]
    elif len(reason) > 2000:
        fields["reason"] = ["Keep the reason under 2000 characters."]
    if len(evidence) > 4000:
        fields["evidence"] = ["Keep evidence under 4000 characters."]
    if fields:
        raise APIError(
            "validation_error",
            "The request could not be processed.",
            fields=fields,
        )
    return requested_status, requested_remarks, reason, evidence


@api_endpoint(
    ["GET"], roles=ROLL_CALL_CORRECTION_ROLES, features=("roll_call",)
)
def corrections(request):
    queryset = _scoped_corrections(request.api_user)

    status = (request.GET.get("status") or "").strip()
    if status:
        if status not in RollCallCorrection.Status.values:
            raise APIError(
                "invalid_filter",
                "Unknown correction status.",
                fields={
                    "status": [
                        f"Use one of: {', '.join(RollCallCorrection.Status.values)}."
                    ]
                },
            )
        queryset = queryset.filter(status=status)

    session_id = _uuid_filter(request, "session_id")
    if session_id is not None:
        queryset = queryset.filter(entry__session_id=session_id)

    student_id = _uuid_filter(request, "student_id")
    if student_id is not None:
        queryset = queryset.filter(entry__student_id=student_id)

    queryset = apply_ordering(
        request,
        queryset,
        CORRECTION_ORDERING_FIELDS,
        default="-created_at",
    )
    items, pagination = paginate(request, queryset, roll_call_correction_summary)
    return success(request, items, pagination=pagination)


@api_endpoint(
    ["GET"], roles=ROLL_CALL_CORRECTION_ROLES, features=("roll_call",)
)
def correction_detail(request, correction_id):
    correction = _get_correction(request.api_user, correction_id)
    return success(request, roll_call_correction_detail(request, correction))


@api_endpoint(["POST"], roles=ROLL_CALL_ROLES, features=("roll_call",))
@idempotent
def request_correction(request, session_id, entry_id):
    session = _get_session(request.api_user, session_id)
    entry = (
        RollCallEntry.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
            "session",
        )
        .filter(pk=entry_id, session=session)
        .first()
    )
    if entry is None:
        raise NotFound("That roll-call entry was not found in this session.")

    payload = parse_json(request)
    (
        requested_status,
        requested_remarks,
        reason,
        evidence,
    ) = _validate_correction_request(entry, payload)

    try:
        correction = request_roll_call_correction(
            entry,
            requested_status=requested_status,
            requested_remarks=requested_remarks,
            reason=reason,
            evidence=evidence,
            actor=request.api_user,
        )
    except RollCallCorrectionError as error:
        _raise_correction_error(error)
    except IntegrityError:
        raise Conflict(
            "This entry already has a pending correction request.",
            code="correction_pending",
        )
    except DjangoValidationError as error:
        if "one_pending_roll_call_correction_per_entry" in str(error):
            raise Conflict(
                "This entry already has a pending correction request.",
                code="correction_pending",
            )
        raise

    correction = _get_correction(request.api_user, correction.pk)
    return success(
        request,
        roll_call_correction_detail(request, correction),
        status=201,
    )


@api_endpoint(["POST"], roles=SCHOOL_WIDE_BOARDING_ROLES, features=("roll_call",))
@idempotent
def decide_correction(request, correction_id):
    correction = _get_correction(request.api_user, correction_id)
    payload = parse_json(request)

    decision = str(payload.get("decision") or "").strip().lower()
    if decision not in {"approve", "reject"}:
        raise APIError(
            "validation_error",
            "decision must be approve or reject.",
            fields={"decision": ["Use approve or reject."]},
        )
    review_note = str(payload.get("review_note") or "").strip()
    if len(review_note) > 2000:
        raise APIError(
            "validation_error",
            "Keep the review note under 2000 characters.",
            fields={"review_note": ["Keep the review note under 2000 characters."]},
        )

    try:
        correction = review_roll_call_correction(
            correction,
            reviewer=request.api_user,
            approve=decision == "approve",
            review_note=review_note,
        )
    except RollCallCorrectionError as error:
        _raise_correction_error(error)

    correction = _get_correction(request.api_user, correction.pk)
    return success(request, roll_call_correction_detail(request, correction))


@api_endpoint(["POST"], roles=ROLL_CALL_ROLES, features=("roll_call",))
@idempotent
def cancel_correction(request, correction_id):
    correction = _get_correction(request.api_user, correction_id)
    payload = parse_json(request)
    reason = str(payload.get("reason") or "").strip()
    if len(reason) > 2000:
        raise APIError(
            "validation_error",
            "Keep the cancellation reason under 2000 characters.",
            fields={"reason": ["Keep the reason under 2000 characters."]},
        )

    try:
        correction = cancel_roll_call_correction(
            correction,
            actor=request.api_user,
            reason=reason,
        )
    except RollCallCorrectionError as error:
        _raise_correction_error(error)

    correction = _get_correction(request.api_user, correction.pk)
    return success(request, roll_call_correction_detail(request, correction))
