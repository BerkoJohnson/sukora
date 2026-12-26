"""Students leaving the school and coming back (D22), for the mobile app.

The rules live in ``core.services.student_status`` and the checks on what was
typed in ``core.forms``, so the app and the website always agree.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db.models import Q

from core.api.base import (
    APIError,
    Conflict,
    NotFound,
    api_endpoint,
    idempotent,
    iso,
    paginate,
    parse_json,
    success,
)
from core.forms import ReadmissionPlacementForm, StudentStatusRequestForm
from core.models import Student, StudentStatusRequest
from core.permissions import STUDENT_REGISTRY_ROLES, filter_queryset_by_student_campus
from core.services.headmaster import (
    final_approver_name,
    has_final_say,
    require_final_say,
)
from core.services.student_status import (
    allowed_kinds,
    cancel_status_request,
    exit_blockers,
    exit_warnings,
    finalise_exit,
    finalise_readmission,
    open_status_request,
    reject_status_request,
)

Status = StudentStatusRequest.Status

# The app sends ``class_group_id``; the shared form calls it ``class_group``.
PLACEMENT_FIELDS = {
    "class_group": "class_group_id",
    "dormitory": "dormitory_id",
    "room": "room_id",
    "residency": "residency",
    "bed_number": "bed_number",
    "note": "note",
}


def _visible_requests(user):
    return filter_queryset_by_student_campus(
        user,
        StudentStatusRequest.objects.select_related("student__class_group"),
        "student",
    )


def _get_request(user, request_id):
    status_request = _visible_requests(user).filter(pk=request_id).first()
    if status_request is None:
        raise NotFound("That request was not found.")
    return status_request


def _visible_students(user):
    return filter_queryset_by_student_campus(
        user, Student.all_objects.select_related("class_group")
    )


def _get_student(user, student_id):
    student = _visible_students(user).filter(pk=student_id).first()
    if student is None:
        raise NotFound("That student was not found.")
    return student


def _match_student(queryset, query, prefix=""):
    if not query:
        return queryset
    return queryset.filter(
        Q(**{f"{prefix}full_name__icontains": query})
        | Q(**{f"{prefix}admission_no__icontains": query})
    )


def _student_payload(student):
    return {
        "id": str(student.pk),
        "admission_no": student.admission_no,
        "full_name": student.full_name,
        "status": student.status,
        "status_display": student.get_status_display(),
        "class_group": (
            {"id": str(student.class_group_id), "name": student.class_group.name}
            if student.class_group_id
            else None
        ),
    }


def _request_payload(status_request):
    return {
        "id": str(status_request.pk),
        "student": _student_payload(status_request.student),
        "kind": status_request.kind,
        "kind_display": status_request.get_kind_display(),
        "status": status_request.status,
        "status_display": status_request.get_status_display(),
        "reason": status_request.reason,
        "reason_display": status_request.get_reason_display(),
        "details": status_request.details,
        "effective_on": iso(status_request.effective_on),
        "destination_school": status_request.destination_school,
        "requested_by_name": status_request.requested_by_name,
        "created_at": iso(status_request.created_at),
        "decided_by_name": status_request.decided_by_name,
        "decided_at": iso(status_request.decided_at),
        "decision_note": status_request.decision_note,
        "self_decided": status_request.self_decided,
    }


def _choices(field):
    return [
        {"value": str(value), "label": str(label)}
        for value, label in field.choices
        if value
    ]


def _placement_options(student):
    """List the classes and housing a returning student can be given."""
    fields = ReadmissionPlacementForm(student=student).fields
    options = {
        "class_groups": [
            {"id": str(group.pk), "name": group.name}
            for group in fields["class_group"].queryset
        ],
        "residency": _choices(fields["residency"]),
        "dormitories": [],
        "rooms": [],
    }
    if "dormitory" in fields:
        options["dormitories"] = [
            {
                "id": str(dormitory.pk),
                "name": dormitory.name,
                "house_name": dormitory.house.name,
            }
            for dormitory in fields["dormitory"].queryset
        ]
        options["rooms"] = [
            {
                "id": str(room.pk),
                "name": room.name,
                "dormitory_id": str(room.dormitory_id),
            }
            for room in fields["room"].queryset
        ]
    return options


def _detail_payload(status_request, user):
    student = status_request.student
    is_pending = status_request.status == Status.PENDING
    is_exit = not status_request.is_readmission
    can_finalise = is_pending and has_final_say(user)
    return {
        **_request_payload(status_request),
        "can_finalise": can_finalise,
        "can_cancel": is_pending
        and (can_finalise or status_request.requested_by_id == user.pk),
        "final_approver": final_approver_name(),
        "blockers": exit_blockers(student) if is_pending and is_exit else [],
        "warnings": exit_warnings(student) if is_pending and is_exit else [],
        "placement_options": (
            _placement_options(student) if can_finalise and not is_exit else None
        ),
    }


def _field_error(errors, names=None):
    names = {"__all__": "non_field_errors", **(names or {})}
    return APIError(
        "validation_error",
        "Correct the highlighted fields and try again.",
        fields={
            names.get(field, field): [str(message) for message in messages]
            for field, messages in errors.items()
        },
    )


def _readmit(status_request, payload, *, actor):
    form = ReadmissionPlacementForm(
        {field: payload.get(name) for field, name in PLACEMENT_FIELDS.items()},
        student=status_request.student,
    )
    if not form.is_valid():
        raise _field_error(form.errors, PLACEMENT_FIELDS)
    try:
        finalise_readmission(status_request, actor=actor, **form.cleaned_data)
    except ValidationError as error:
        if not hasattr(error, "message_dict"):
            raise
        raise _field_error(
            error.message_dict,
            {
                **PLACEMENT_FIELDS,
                "house": "dormitory_id",
                "programme": "class_group_id",
            },
        ) from error


@api_endpoint(["GET"], roles=STUDENT_REGISTRY_ROLES)
def former_students(request):
    """Find students who left, so that one can be re-admitted."""
    students = _match_student(
        _visible_students(request.api_user).filter(
            status__in=Student.LEAVER_STATUSES
        ),
        (request.GET.get("q") or "").strip(),
    ).order_by("full_name", "pk")
    data, pagination = paginate(request, students, _student_payload)
    return success(request, data, pagination=pagination)


@api_endpoint(["GET"], roles=STUDENT_REGISTRY_ROLES)
def status_requests(request):
    """List waiting requests, or every request with ``status=all``."""
    status = (request.GET.get("status") or Status.PENDING).strip()
    if status != "all" and status not in Status.values:
        raise APIError(
            "invalid_filter",
            f"status must be one of: all, {', '.join(Status.values)}.",
        )
    requests = _visible_requests(request.api_user)
    if status != "all":
        requests = requests.filter(status=status)
    requests = _match_student(
        requests, (request.GET.get("q") or "").strip(), "student__"
    ).order_by("-created_at", "pk")
    data, pagination = paginate(request, requests, _request_payload)
    return success(request, data, pagination=pagination)


@api_endpoint(["GET"], roles=STUDENT_REGISTRY_ROLES)
def status_request_detail(request, request_id):
    user = request.api_user
    return success(request, _detail_payload(_get_request(user, request_id), user))


@api_endpoint(["GET", "POST"], roles=STUDENT_REGISTRY_ROLES)
@idempotent
def student_status_requests(request, student_id):
    """Show what can be asked for one student, or ask for it."""
    user = request.api_user
    student = _get_student(user, student_id)
    kinds = allowed_kinds(student)
    if request.method == "GET":
        fields = StudentStatusRequestForm(kinds=kinds).fields
        is_exit = StudentStatusRequest.Kind.TRANSFER_OUT in kinds
        history = student.status_requests.select_related(
            "student__class_group"
        ).order_by("-created_at")
        return success(
            request,
            {
                "student": _student_payload(student),
                "kinds": _choices(fields["kind"]),
                "reasons": _choices(fields["reason"]) if kinds else [],
                "blockers": exit_blockers(student) if is_exit else [],
                "warnings": exit_warnings(student) if is_exit else [],
                "final_approver": final_approver_name(),
                "requests": [_request_payload(item) for item in history],
            },
        )

    if not kinds:
        raise Conflict(
            f"A student who is {student.get_status_display()} cannot be "
            "transferred, withdrawn or re-admitted.",
            code="invalid_state",
        )
    if student.status_requests.filter(status=Status.PENDING).exists():
        raise Conflict(
            "This student already has a request waiting for approval.",
            code="request_pending",
        )
    form = StudentStatusRequestForm(parse_json(request), kinds=kinds)
    if not form.is_valid():
        raise _field_error(form.errors)
    status_request = open_status_request(
        student,
        kind=form.cleaned_data["kind"],
        reason=form.cleaned_data["reason"],
        effective_on=form.cleaned_data["effective_on"],
        destination_school=form.cleaned_data.get("destination_school", ""),
        details=form.cleaned_data["details"],
        actor=user,
    )
    return success(
        request,
        _detail_payload(_get_request(user, status_request.pk), user),
        status=201,
    )


@api_endpoint(["POST"], roles=STUDENT_REGISTRY_ROLES)
@idempotent
def decide_status_request(request, request_id):
    """Finalise, reject or cancel one waiting request."""
    user = request.api_user
    status_request = _get_request(user, request_id)
    payload = parse_json(request)
    action = payload.get("action")
    if action not in ("finalise", "reject", "cancel"):
        raise APIError(
            "validation_error",
            "Choose what to do with this request.",
            fields={"action": ["Use finalise, reject or cancel."]},
        )
    if not (action == "cancel" and status_request.requested_by_id == user.pk):
        require_final_say(user, "decide this request")
    if status_request.status != Status.PENDING:
        raise Conflict(
            "This request has already been dealt with.", code="invalid_state"
        )

    note = str(payload.get("note") or "")[:1000]
    if action == "cancel":
        cancel_status_request(status_request, actor=user)
    elif action == "reject":
        reject_status_request(status_request, actor=user, note=note)
    elif status_request.is_readmission:
        _readmit(status_request, payload, actor=user)
    else:
        finalise_exit(status_request, actor=user, note=note)
    return success(request, _detail_payload(_get_request(user, request_id), user))
