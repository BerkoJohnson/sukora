"""Gate-duty and late-return operational workflows."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.api.base import (
    APIError,
    Conflict,
    Forbidden,
    NotFound,
    api_endpoint,
    apply_ordering,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.api.serializers import (
    exeat_summary,
    gate_duty_payload,
    student_summary,
)
from core.forms import (
    DormitoryCapacityExceptionForm,
    GateDutyAssignmentForm,
    LateReturnIncidentResolutionForm,
)
from core.models import (
    AuditEvent,
    DormitoryCapacityException,
    GateDutyAssignment,
    LateReturnIncident,
)
from core.permissions import (
    ADMIN_ROLES,
    DOMESTIC_LEADERSHIP_ROLES,
    LATE_RETURN_ROLES,
    filter_queryset_by_campus,
    filter_queryset_by_house,
)
from core.services.headmaster import lacks_final_say
from core.services.late_returns import resolve_late_return_incident

GATE_DUTY_ORDERING = {"starts_at", "ends_at", "gate_name"}
LATE_RETURN_ORDERING = {"detected_at", "expected_return", "status"}
CAPACITY_EXCEPTION_ORDERING = {"starts_at", "ends_at", "additional_capacity"}


def _capacity_exception_payload(exception):
    return {
        "id": str(exception.pk),
        "dormitory": {
            "id": str(exception.dormitory_id),
            "name": exception.dormitory.name,
            "house": {
                "id": str(exception.dormitory.house_id),
                "name": exception.dormitory.house.name,
            },
        },
        "starts_at": exception.starts_at.isoformat(),
        "ends_at": exception.ends_at.isoformat(),
        "additional_capacity": exception.additional_capacity,
        "reason": exception.reason,
        "is_active": exception.is_active_at(),
        "approved_by": (
            {
                "id": str(exception.approved_by_id),
                "full_name": (
                    exception.approved_by.get_full_name()
                    or exception.approved_by.get_username()
                ),
            }
            if exception.approved_by_id
            else None
        ),
        "created_at": exception.created_at.isoformat(),
    }


def _late_return_payload(request, incident):
    return {
        "id": str(incident.pk),
        "exeat": exeat_summary(incident.exeat),
        "student": student_summary(request, incident.student),
        "expected_return": incident.expected_return.isoformat(),
        "detected_at": incident.detected_at.isoformat(),
        "actual_return": (
            incident.actual_return.isoformat() if incident.actual_return else None
        ),
        "delay_hours": incident.delay_hours,
        "escalation_level": incident.escalation_level,
        "escalation_display": incident.get_escalation_level_display(),
        "owner": incident.owner_display,
        "status": incident.status,
        "summary": incident.summary,
        "resolution": incident.resolution,
        "resolved_by": incident.resolved_by_display,
        "resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None,
    }


def _late_return_queryset(user):
    return filter_queryset_by_house(
        user,
        LateReturnIncident.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__room",
            "student__class_group",
            "student__programme",
            "exeat",
            "exeat__student",
            "exeat__student__house",
            "exeat__movement",
            "owner",
            "resolved_by",
        ),
        "student__house_id",
    )


def _form_errors(form):
    return {
        field: [str(error) for error in errors]
        for field, errors in form.errors.items()
    }


@api_endpoint(["GET", "POST"], roles=ADMIN_ROLES, features=("exeat_gate",))
@idempotent
def gate_duty_assignments(request):
    if request.method == "POST":
        payload = parse_json(request)
        form = GateDutyAssignmentForm(payload)
        form.instance.approved_by = request.api_user
        if not form.is_valid():
            raise APIError(
                "validation_error",
                "Correct the gate-duty assignment fields and try again.",
                fields=_form_errors(form),
            )
        try:
            with transaction.atomic():
                assignment = form.save()
                AuditEvent.record(
                    actor=request.api_user,
                    action=AuditEvent.Action.GATE_DUTY_CHANGED,
                    target_type="GateDutyAssignment",
                    target_id=assignment.pk,
                    summary=(
                        f"Gate duty for {assignment.user} at {assignment.gate_name} "
                        f"from {assignment.starts_at} to {assignment.ends_at}"
                    ),
                    after={
                        "user_id": str(assignment.user_id),
                        "gate_name": assignment.gate_name,
                        "starts_at": assignment.starts_at.isoformat(),
                        "ends_at": assignment.ends_at.isoformat(),
                        "is_temporary": assignment.is_temporary,
                    },
                    metadata={"source": "mobile_api"},
                )
        except ValidationError as error:
            fields = (
                error.message_dict
                if hasattr(error, "message_dict")
                else {"non_field_errors": error.messages}
            )
            raise APIError(
                "validation_error",
                "The gate-duty assignment could not be saved.",
                fields=fields,
            ) from error
        return success(request, gate_duty_payload(assignment), status=201)

    queryset = GateDutyAssignment.objects.select_related(
        "user", "approved_by", "cancelled_by"
    )
    active = (request.GET.get("active") or "").strip().lower()
    if active in {"true", "1", "yes"}:
        now = timezone.now()
        queryset = queryset.filter(
            cancelled_at__isnull=True,
            starts_at__lte=now,
            ends_at__gte=now,
        )
    elif active in {"false", "0", "no"}:
        now = timezone.now()
        queryset = queryset.filter(
            Q(cancelled_at__isnull=False)
            | Q(starts_at__gt=now)
            | Q(ends_at__lt=now)
        )
    elif active:
        raise APIError("invalid_filter", "active must be true or false.")
    queryset = apply_ordering(
        request,
        queryset,
        GATE_DUTY_ORDERING,
        default="-starts_at",
    )
    items, pagination = paginate(request, queryset, gate_duty_payload)
    return success(request, items, pagination=pagination)


@api_endpoint(
    ["POST"],
    roles=ADMIN_ROLES,
    features=("exeat_gate",),
)
@idempotent
def cancel_gate_duty_assignment(request, assignment_id):
    assignment = (
        GateDutyAssignment.objects.select_related("user", "approved_by", "cancelled_by")
        .filter(pk=assignment_id)
        .first()
    )
    if assignment is None:
        raise NotFound("That gate-duty assignment was not found.")
    if assignment.cancelled_at is not None:
        raise Conflict(
            "This gate-duty assignment has already been cancelled.",
            code="gate_duty_already_cancelled",
        )

    with transaction.atomic():
        assignment = GateDutyAssignment.objects.select_for_update().get(
            pk=assignment_id
        )
        if assignment.cancelled_at is not None:
            raise Conflict(
                "This gate-duty assignment has already been cancelled.",
                code="gate_duty_already_cancelled",
            )
        assignment.cancelled_at = timezone.now()
        assignment.cancelled_by = request.api_user
        assignment.save()
        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.GATE_DUTY_CHANGED,
            target_type="GateDutyAssignment",
            target_id=assignment.pk,
            summary=f"Cancelled gate duty for {assignment.user}",
            before={"cancelled_at": None},
            after={
                "cancelled_at": assignment.cancelled_at.isoformat(),
                "cancelled_by": str(request.api_user.pk),
            },
            metadata={"source": "mobile_api"},
        )
    assignment = GateDutyAssignment.objects.select_related(
        "user", "approved_by", "cancelled_by"
    ).get(pk=assignment.pk)
    return success(request, gate_duty_payload(assignment))


@api_endpoint(["GET", "POST"], roles=DOMESTIC_LEADERSHIP_ROLES, features=("boarding_management",))
@idempotent
def dormitory_capacity_exceptions(request):
    if request.method == "POST":
        if lacks_final_say(request.api_user):
            raise Forbidden("Only the Headmaster can approve extra beds.")
        form = DormitoryCapacityExceptionForm(parse_json(request))
        form.instance.approved_by = request.api_user
        form.fields["dormitory"].queryset = filter_queryset_by_campus(
            request.api_user,
            form.fields["dormitory"].queryset,
            "house__campus_id",
        )
        if not form.is_valid():
            raise APIError(
                "validation_error",
                "Correct the capacity-exception fields and try again.",
                fields=_form_errors(form),
            )
        try:
            with transaction.atomic():
                exception = form.save()
                AuditEvent.record(
                    actor=request.api_user,
                    action=AuditEvent.Action.DORMITORY_CAPACITY_EXCEPTION,
                    target_type="DormitoryCapacityException",
                    target_id=exception.pk,
                    summary=(
                        f"{exception.dormitory} may hold "
                        f"{exception.additional_capacity} extra boarder(s) until "
                        f"{exception.ends_at}"
                    ),
                    after={
                        "dormitory_id": str(exception.dormitory_id),
                        "starts_at": exception.starts_at.isoformat(),
                        "ends_at": exception.ends_at.isoformat(),
                        "additional_capacity": exception.additional_capacity,
                        "reason": exception.reason,
                    },
                    metadata={"source": "mobile_api"},
                )
        except ValidationError as error:
            fields = (
                error.message_dict
                if hasattr(error, "message_dict")
                else {"non_field_errors": error.messages}
            )
            raise APIError(
                "validation_error",
                "The capacity exception could not be saved.",
                fields=fields,
            ) from error
        exception = DormitoryCapacityException.objects.select_related(
            "dormitory", "dormitory__house", "approved_by"
        ).get(pk=exception.pk)
        return success(request, _capacity_exception_payload(exception), status=201)

    queryset = filter_queryset_by_campus(
        request.api_user,
        DormitoryCapacityException.objects.select_related(
            "dormitory", "dormitory__house", "approved_by"
        ),
        "dormitory__house__campus_id",
    )
    status_filter = (request.GET.get("status") or "active").strip().lower()
    now = timezone.now()
    if status_filter == "active":
        queryset = queryset.filter(
            cancelled_at__isnull=True,
            starts_at__lte=now,
            ends_at__gte=now,
        )
    elif status_filter == "upcoming":
        queryset = queryset.filter(
            cancelled_at__isnull=True,
            starts_at__gt=now,
        )
    elif status_filter == "expired":
        queryset = queryset.filter(
            cancelled_at__isnull=True,
            ends_at__lt=now,
        )
    elif status_filter == "all":
        pass
    else:
        raise APIError(
            "invalid_filter",
            "status must be active, upcoming, expired, or all.",
        )
    queryset = apply_ordering(
        request,
        queryset,
        CAPACITY_EXCEPTION_ORDERING,
        default="-starts_at",
    )
    items, pagination = paginate(
        request,
        queryset,
        _capacity_exception_payload,
    )
    return success(request, items, pagination=pagination)


@api_endpoint(
    ["GET"],
    roles=LATE_RETURN_ROLES,
    features=("exeat_gate",),
)
def late_return_incidents(request):
    queryset = _late_return_queryset(request.api_user)
    status_filter = (request.GET.get("status") or "open").strip().lower()
    if status_filter == "open":
        queryset = queryset.filter(
            status__in=(
                LateReturnIncident.Status.OPEN,
                LateReturnIncident.Status.INVESTIGATING,
            )
        )
    elif status_filter == "all":
        pass
    elif status_filter in LateReturnIncident.Status.values:
        queryset = queryset.filter(status=status_filter)
    else:
        raise APIError(
            "invalid_filter",
            "status must be open, all, or a supported incident status.",
        )
    queryset = apply_ordering(
        request,
        queryset,
        LATE_RETURN_ORDERING,
        default="-detected_at",
    )
    items, pagination = paginate(
        request,
        queryset,
        lambda incident: _late_return_payload(request, incident),
    )
    return success(request, items, pagination=pagination)


@api_endpoint(
    ["GET"],
    roles=LATE_RETURN_ROLES,
    features=("exeat_gate",),
)
def late_return_detail(request, incident_id):
    incident = _late_return_queryset(request.api_user).filter(pk=incident_id).first()
    if incident is None:
        raise NotFound("That late-return incident was not found.")
    return success(request, _late_return_payload(request, incident))


@api_endpoint(
    ["POST"],
    roles=LATE_RETURN_ROLES,
    features=("exeat_gate",),
)
@idempotent
def resolve_late_return(request, incident_id):
    incident = _late_return_queryset(request.api_user).filter(pk=incident_id).first()
    if incident is None:
        raise NotFound("That late-return incident was not found.")
    payload = parse_json(request)
    form = LateReturnIncidentResolutionForm(payload)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the late-return resolution fields and try again.",
            fields=_form_errors(form),
        )
    try:
        incident = resolve_late_return_incident(
            incident,
            actor=request.api_user,
            resolution=form.cleaned_data["resolution"],
            status=form.cleaned_data["status"],
        )
    except (ValueError, ValidationError) as error:
        raise Conflict(str(error), code="late_return_state_error") from error
    incident = _late_return_queryset(request.api_user).get(pk=incident.pk)
    return success(request, _late_return_payload(request, incident))
