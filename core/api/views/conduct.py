"""Conduct records and formal dispute workflows for mobile staff."""
from __future__ import annotations

import uuid

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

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
from core.api.serializers import student_summary
from core.forms import (
    DisciplinaryRecordForm,
    DisputeCaseForm,
    DisputeDecisionForm,
)
from core.models import (
    AcademicTerm,
    AuditEvent,
    DisciplinaryRecord,
    DisputeCase,
    Exeat,
    HouseMaster,
    RollCallEntry,
    StaffRole,
    Student,
)
from core.permissions import (
    CONDUCT_MANAGEMENT_ROLES,
    DISPUTE_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    filter_exeats_for_user,
    filter_queryset_by_house,
    get_academic_school_wide_roles,
)
from core.services.disputes import decide_dispute, open_dispute
from core.services.occupancy import ACTIVE_ENROLLMENT_STATUSES


CONDUCT_ORDERING = {"created_at", "offense", "severity", "student__full_name"}
DISPUTE_ORDERING = {"created_at", "reference", "status", "category"}


def _validation_fields(error):
    if hasattr(error, "message_dict"):
        return {
            field: [str(message) for message in messages]
            for field, messages in error.message_dict.items()
        }
    return {"non_field_errors": [str(message) for message in error.messages]}


def _conduct_payload(request, record):
    return {
        "id": str(record.pk),
        "student": student_summary(request, record.student),
        "academic_term": (
            {
                "id": str(record.academic_term_id),
                "name": str(record.academic_term),
            }
            if record.academic_term_id
            else None
        ),
        "offense": record.offense,
        "description": record.description or "",
        "severity": record.severity,
        "severity_display": record.get_severity_display(),
        "action_taken": record.action_taken,
        "logged_by": record.logged_by_display,
        "roll_call_entry_id": (
            str(record.roll_call_entry_id) if record.roll_call_entry_id else None
        ),
        "corrected_at": (
            record.corrected_at.isoformat() if record.corrected_at else None
        ),
        "corrected_by": record.corrected_by_display,
        "correction_note": record.correction_note,
        "created_at": record.created_at.isoformat(),
    }


def _conduct_queryset(user):
    return filter_queryset_by_house(
        user,
        DisciplinaryRecord.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__room",
            "student__class_group",
            "student__programme",
            "academic_term",
            "logged_by",
            "corrected_by",
        ),
        "student__house_id",
        school_wide_roles=get_academic_school_wide_roles(),
    )


def _filter_uuid(request, parameter):
    value = (request.GET.get(parameter) or "").strip()
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError, AttributeError) as error:
        raise APIError(
            "invalid_filter",
            f"{parameter} must be a UUID.",
        ) from error


@api_endpoint(["GET", "POST"], roles=CONDUCT_MANAGEMENT_ROLES, features=("student_welfare",))
@idempotent
def conduct_records(request):
    if request.method == "POST":
        return _create_conduct_record(request)

    queryset = _conduct_queryset(request.api_user)
    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(
            Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
            | Q(offense__icontains=query)
            | Q(action_taken__icontains=query)
            | Q(description__icontains=query)
            | Q(correction_note__icontains=query)
        )
    severity = (request.GET.get("severity") or "").strip()
    if severity:
        if severity not in DisciplinaryRecord.Severity.values:
            raise APIError("invalid_filter", "Unknown conduct severity.")
        queryset = queryset.filter(severity=severity)
    house_id = _filter_uuid(request, "house_id")
    if house_id:
        queryset = queryset.filter(student__house_id=house_id)
    term_id = _filter_uuid(request, "academic_term_id")
    if term_id:
        queryset = queryset.filter(academic_term_id=term_id)
    corrected = (request.GET.get("corrected") or "").strip().lower()
    if corrected in {"true", "1"}:
        queryset = queryset.filter(corrected_at__isnull=False)
    elif corrected in {"false", "0"}:
        queryset = queryset.filter(corrected_at__isnull=True)
    elif corrected:
        raise APIError(
            "invalid_filter",
            "corrected must be true or false.",
        )

    queryset = apply_ordering(
        request,
        queryset,
        CONDUCT_ORDERING,
        default="-created_at",
    )
    items, pagination = paginate(
        request, queryset, lambda record: _conduct_payload(request, record)
    )
    return success(request, items, pagination=pagination)


def _create_conduct_record(request):
    payload = parse_json(request)
    form_data = dict(payload)
    if "student_id" in form_data and "student" not in form_data:
        form_data["student"] = form_data.pop("student_id")

    form = DisciplinaryRecordForm(form_data)
    form.fields["student"].queryset = filter_queryset_by_house(
        request.api_user,
        Student.objects.exclude(status=Student.EnrollmentStatus.COMPLETED),
        "house_id",
        school_wide_roles=get_academic_school_wide_roles(),
    )
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the conduct record fields and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )

    try:
        with transaction.atomic():
            record = form.save(commit=False)
            record.academic_term = AcademicTerm.objects.filter(
                is_current=True
            ).first()
            record.logged_by = HouseMaster.objects.filter(
                user=request.api_user
            ).first()
            record.save()
            AuditEvent.record(
                actor=request.api_user,
                action=AuditEvent.Action.CONDUCT,
                target_type="DisciplinaryRecord",
                target_id=record.pk,
                summary=f"Recorded conduct incident for {record.student.full_name}.",
                after={
                    "student_id": str(record.student_id),
                    "severity": record.severity,
                },
                metadata={"source": "mobile_api"},
            )
    except ValidationError as error:
        raise APIError(
            "validation_error",
            "The conduct record could not be saved.",
            fields=_validation_fields(error),
        ) from error
    record = _conduct_queryset(request.api_user).get(pk=record.pk)
    return success(request, _conduct_payload(request, record), status=201)


@api_endpoint(["GET"], roles=CONDUCT_MANAGEMENT_ROLES, features=("student_welfare",))
def conduct_detail(request, record_id):
    record = _conduct_queryset(request.api_user).filter(pk=record_id).first()
    if record is None:
        raise NotFound("That conduct record was not found.")
    return success(request, _conduct_payload(request, record))


def _dispute_queryset(user):
    return filter_queryset_by_house(
        user,
        DisputeCase.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__room",
            "student__class_group",
            "student__programme",
            "exeat",
            "roll_call_entry",
            "raised_by",
            "assigned_to",
            "resolved_by",
        ),
        "student__house_id",
    )


def _dispute_payload(request, dispute):
    return {
        "id": str(dispute.pk),
        "reference": dispute.reference,
        "student": student_summary(request, dispute.student),
        "category": dispute.category,
        "category_display": dispute.get_category_display(),
        "exeat_id": str(dispute.exeat_id) if dispute.exeat_id else None,
        "roll_call_entry_id": (
            str(dispute.roll_call_entry_id)
            if dispute.roll_call_entry_id
            else None
        ),
        "details": dispute.details,
        "status": dispute.status,
        "status_display": dispute.get_status_display(),
        "raised_by": (
            dispute.raised_by.get_full_name() or dispute.raised_by.get_username()
            if dispute.raised_by
            else None
        ),
        "assigned_to": (
            dispute.assigned_to.get_full_name()
            or dispute.assigned_to.get_username()
            if dispute.assigned_to
            else None
        ),
        "outcome": dispute.outcome,
        "outcome_display": dispute.get_outcome_display() if dispute.outcome else "",
        "decision_notes": dispute.decision_notes,
        "resolved_by": (
            dispute.resolved_by.get_full_name()
            or dispute.resolved_by.get_username()
            if dispute.resolved_by
            else None
        ),
        "resolved_at": (
            dispute.resolved_at.isoformat() if dispute.resolved_at else None
        ),
        "created_at": dispute.created_at.isoformat(),
        "updated_at": dispute.updated_at.isoformat(),
    }


@api_endpoint(["GET", "POST"], roles=DISPUTE_ROLES, features=("movement_safety",))
@idempotent
def disputes(request):
    if request.method == "POST":
        return _create_dispute(request)

    queryset = _dispute_queryset(request.api_user)
    status_value = (request.GET.get("status") or "").strip()
    if status_value:
        if status_value not in DisputeCase.Status.values:
            raise APIError("invalid_filter", "Unknown dispute status.")
        queryset = queryset.filter(status=status_value)
    category = (request.GET.get("category") or "").strip()
    if category:
        if category not in DisputeCase.Category.values:
            raise APIError("invalid_filter", "Unknown dispute category.")
        queryset = queryset.filter(category=category)
    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(
            Q(reference__icontains=query)
            | Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
            | Q(details__icontains=query)
        )
    queryset = apply_ordering(
        request,
        queryset,
        DISPUTE_ORDERING,
        default="-created_at",
    )
    items, pagination = paginate(
        request, queryset, lambda dispute: _dispute_payload(request, dispute)
    )
    return success(request, items, pagination=pagination)


def _create_dispute(request):
    form = DisputeCaseForm(parse_json(request))
    form.fields["student"].queryset = filter_queryset_by_house(
        request.api_user,
        Student.objects.filter(status__in=ACTIVE_ENROLLMENT_STATUSES),
        "house_id",
    )
    form.fields["exeat"].queryset = filter_exeats_for_user(
        request.api_user,
        Exeat.objects.select_related("student"),
    )
    form.fields["roll_call_entry"].queryset = filter_queryset_by_house(
        request.api_user,
        RollCallEntry.objects.select_related("student", "session"),
        "session__house_id",
        campus_lookup="session__house__campus_id",
    )
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the dispute fields and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    try:
        dispute = open_dispute(
            student=form.cleaned_data["student"],
            category=form.cleaned_data["category"],
            details=form.cleaned_data["details"],
            actor=request.api_user,
            exeat=form.cleaned_data.get("exeat"),
            roll_call_entry=form.cleaned_data.get("roll_call_entry"),
        )
    except (ValidationError, ValueError) as error:
        if isinstance(error, ValidationError):
            raise APIError(
                "validation_error",
                "The dispute could not be opened.",
                fields=_validation_fields(error),
            ) from error
        raise APIError("validation_error", str(error)) from error
    return success(request, _dispute_payload(request, dispute), status=201)


@api_endpoint(["GET"], roles=DISPUTE_ROLES, features=("movement_safety",))
def dispute_detail(request, dispute_id):
    dispute = _dispute_queryset(request.api_user).filter(pk=dispute_id).first()
    if dispute is None:
        raise NotFound("That dispute was not found.")
    return success(request, _dispute_payload(request, dispute))


@api_endpoint(["POST"], roles=SCHOOL_WIDE_BOARDING_ROLES, features=("movement_safety",))
@idempotent
def dispute_decision(request, dispute_id):
    dispute = _dispute_queryset(request.api_user).filter(pk=dispute_id).first()
    if dispute is None:
        raise NotFound("That dispute was not found.")

    form = DisputeDecisionForm(parse_json(request))
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the dispute decision fields and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    assigned_to = form.cleaned_data.get("assigned_to")
    if assigned_to and not assigned_to.is_staff:
        raise APIError(
            "validation_error",
            "The assigned account must be an active staff member.",
            fields={"assigned_to": ["Choose an active staff account."]},
        )
    try:
        decided = decide_dispute(
            dispute,
            actor=request.api_user,
            status=form.cleaned_data["status"],
            outcome=form.cleaned_data.get("outcome"),
            decision_notes=form.cleaned_data.get("decision_notes", ""),
            assigned_to=assigned_to,
        )
    except ValueError as error:
        message = str(error)
        if "cannot be decided by the person who raised it" in message:
            raise APIError(
                "approval_forbidden",
                message,
                status=403,
            ) from error
        raise Conflict(message, code="dispute_state_error") from error
    return success(request, _dispute_payload(request, decided))
