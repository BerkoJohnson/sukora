"""Exeat lifecycle endpoints: request, review, reschedule, cancel, reconcile."""
from __future__ import annotations

import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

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
    exeat_detail,
    exeat_summary,
    review_payload,
    schedule_change_payload,
)
from core.models import (
    AcademicTerm,
    Exeat,
    ExeatCategory,
    ExeatConfirmation,
    ExeatReconciliation,
    ExeatReview,
    ExeatScheduleChange,
    SMSDelivery,
    StaffRole,
    Student,
    get_approvable_pending_for_user,
    get_user_profile,
)
from core.permissions import (
    DOMESTIC_LEADERSHIP_ROLES,
    EXEAT_APPROVAL_ROLES,
    EXEAT_CREATE_ROLES,
    EXEAT_ROLES,
    EXEAT_REVIEW_ROLES,
    EXEAT_OVERRIDE_ROLES,
    EXEAT_SIGN_OFF_ROLES,
    can_approve_exeat_check,
    filter_exeats_for_user,
    filter_queryset_by_house,
    filter_queryset_by_student_campus,
)
from core.services.exeat_workflow import (
    OWN_REQUEST_MESSAGE,
    MAX_BULK_APPROVALS,
    approve_exeat as approve_exeat_service,
    approve_with_override,
    cancel_exeat,
    decide_exeat_confirmation,
    missing_sign_offs,
    missing_sign_offs_message,
    needs_another_approver,
    decide_exeat_review,
    reschedule_exeat,
    reject_exeat as reject_exeat_service,
    withdraw_exeat,
)
from core.services.guardian_decisions import (
    GUARDIAN_REJECTION_WARNING,
    GuardianDecisionError,
    guardian_decision_origin,
    guardian_rejected,
    issue_decision_link_for_request,
    reissue_guardian_decision_link,
)
from core.services.exeat_policy import ensure_required_confirmations, evaluate_exeat_policy
from core.services.exeat_times import (
    in_allowed_exeat_window,
    validate_exeat_not_in_past,
)
from core.services.headmaster import lacks_final_say, limit_to_second_approvals
from core.services.sms import enqueue_exeat_event_sms
from core.services.gate_movements import reconcile_exeat as reconcile_exeat_service

ORDERING_FIELDS = {
    "created_at",
    "expected_departure",
    "expected_return",
    "status",
    "exeat_type",
    "student__full_name",
}

EXEAT_QUERYSET = (
    "student__house",
    "student__dormitory",
    "student__class_group",
    "student__guardian",
    "category",
    "academic_term",
    "approved_by",
    "approved_by_user",
    "movement",
    "reconciliation",
)


def _base_queryset():
    return Exeat.objects.select_related(*EXEAT_QUERYSET)


def _scoped_exeats(user):
    return filter_exeats_for_user(user, _base_queryset())


def _get_exeat(user, exeat_id):
    exeat = _scoped_exeats(user).filter(pk=exeat_id).first()
    if exeat is None:
        raise NotFound("That exeat pass was not found.")
    return exeat


def _parse_datetime(payload, key, *, required=False):
    raw = payload.get(key)
    if raw in (None, ""):
        if required:
            raise APIError(
                "validation_error",
                f"{key} is required.",
                fields={key: ["This field is required."]},
            )
        return None
    parsed = parse_datetime(str(raw).strip())
    if parsed is None:
        raise APIError(
            "validation_error",
            f"{key} must be an ISO 8601 date-time.",
            fields={key: ["Use an ISO 8601 date-time, e.g. 2026-10-24T08:00:00Z."]},
        )
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _apply_filters(request, queryset):
    status = (request.GET.get("status") or "").strip()
    if status:
        if status not in Exeat.Status.values:
            raise APIError("invalid_filter", "Unknown exeat status.")
        queryset = queryset.filter(status=status)

    exeat_type = (request.GET.get("exeat_type") or "").strip()
    if exeat_type:
        if exeat_type not in Exeat.ExeatType.values:
            raise APIError("invalid_filter", "Unknown exeat type.")
        queryset = queryset.filter(exeat_type=exeat_type)

    for param, field in (
        ("student_id", "student_id"),
        ("house_id", "student__house_id"),
        ("academic_term_id", "academic_term_id"),
    ):
        raw = (request.GET.get(param) or "").strip()
        if not raw:
            continue
        try:
            uuid.UUID(raw)
        except ValueError:
            raise APIError("invalid_filter", f"{param} must be a UUID.")
        queryset = queryset.filter(**{field: raw})

    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(
            Q(exeat_number__icontains=query)
            | Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
        )

    active = (request.GET.get("active") or "").strip().lower()
    if active in {"1", "true", "yes"}:
        queryset = queryset.filter(is_active=True)
    elif active in {"0", "false", "no"}:
        queryset = queryset.filter(is_active=False)

    start = _parse_datetime(request.GET, "from")
    end = _parse_datetime(request.GET, "to")
    if start:
        queryset = queryset.filter(expected_departure__gte=start)
    if end:
        queryset = queryset.filter(expected_departure__lte=end)

    bucket = (request.GET.get("bucket") or "").strip()
    if bucket == "pending_approvals":
        queryset = get_approvable_pending_for_user(request.api_user).filter(
            pk__in=queryset.values("pk")
        )
    elif bucket == "pending_confirmations":
        profile = get_user_profile(request.api_user)
        if profile is None or not (
            profile.is_teaching_staff or profile.has_role(StaffRole.FORM_MASTER)
        ):
            raise APIError(
                "invalid_filter",
                "pending_confirmations is available to Teachers and Form Masters only.",
            )
        from core.permissions import _teacher_class_ids_for_profile

        class_ids = _teacher_class_ids_for_profile(profile)
        queryset = queryset.filter(
            confirmations__confirmation_type="teacher",
            confirmations__status=ExeatConfirmation.Status.PENDING,
            student__class_group_id__in=class_ids,
        ).distinct()
    elif bucket == "active":
        queryset = queryset.filter(is_active=True)
    elif bucket == "overdue":
        now = timezone.now()
        queryset = queryset.filter(
            status=Exeat.Status.APPROVED,
            expected_return__lt=now,
            is_active=True,
        )
    elif bucket:
        raise APIError("invalid_filter", "Unknown exeat bucket.")
    return queryset


def _detail_payload(exeat):
    reviews = request_reviews(exeat)
    changes = list(
        ExeatScheduleChange.objects.filter(exeat=exeat).order_by("-created_at")[:20]
    )
    data = exeat_detail(exeat)
    data["reviews"] = [review_payload(review) for review in reviews]
    data["schedule_changes"] = [
        schedule_change_payload(change) for change in changes
    ]
    data["is_overdue"] = bool(
        exeat.status == Exeat.Status.APPROVED
        and exeat.is_active
        and exeat.expected_return
        and timezone.now() > exeat.expected_return
    )
    return data


def request_reviews(exeat):
    return list(
        ExeatReview.objects.filter(exeat=exeat)
        .select_related("authorized_by", "reviewed_by")
        .order_by("-created_at")
    )


def _review_api_payload(review):
    return {
        **review_payload(review),
        "exeat": exeat_summary(review.exeat),
        "authorized_by": (
            review.authorized_by.get_full_name()
            or review.authorized_by.get_username()
            if review.authorized_by
            else None
        ),
        "reviewed_by": (
            review.reviewed_by.get_full_name()
            or review.reviewed_by.get_username()
            if review.reviewed_by
            else None
        ),
    }


@api_endpoint(
    ["GET", "POST"],
    roles=(*EXEAT_ROLES, StaffRole.FORM_MASTER),
    features=("exeat_gate",),
)
def exeats(request):
    if request.method == "POST":
        # Creation is restricted to EXEAT_CREATE_ROLES; the list is readable by
        # the wider EXEAT_ROLES group (including MEDICAL).
        if not request.api_user.is_superuser:
            profile = get_user_profile(request.api_user)
            if profile is None or profile.role not in EXEAT_CREATE_ROLES:
                raise Forbidden(
                    "Your staff role cannot create exeat requests.",
                    code="role_forbidden",
                )
        return _create_exeat(request)

    queryset = _apply_filters(request, _scoped_exeats(request.api_user))
    queryset = apply_ordering(
        request, queryset, ORDERING_FIELDS, default="-created_at"
    )
    items, pagination = paginate(request, queryset, exeat_summary)
    return success(request, items, pagination=pagination)


@api_endpoint(
    ["POST"],
    roles=EXEAT_APPROVAL_ROLES,
    features=("exeat_gate",),
)
@idempotent
def bulk_approve_exeats(request):
    payload = parse_json(request)
    exeat_ids = payload.get("exeat_ids")
    if not isinstance(exeat_ids, list):
        raise APIError(
            "validation_error",
            "exeat_ids must be an array of pass identifiers.",
            fields={"exeat_ids": ["Submit an array of exeat UUIDs."]},
        )
    if len(exeat_ids) > MAX_BULK_APPROVALS:
        raise APIError(
            "validation_error",
            f"Approve no more than {MAX_BULK_APPROVALS} requests at a time.",
            fields={
                "exeat_ids": [
                    f"The maximum batch size is {MAX_BULK_APPROVALS}."
                ]
            },
        )
    normalized_ids = []
    for index, value in enumerate(exeat_ids):
        try:
            normalized_ids.append(str(uuid.UUID(str(value))))
        except (TypeError, ValueError, AttributeError):
            raise APIError(
                "validation_error",
                "Every exeat id must be a UUID.",
                fields={"exeat_ids": [f"Item {index} is not a valid UUID."]},
            )

    results = []
    counts = {
        "approved": 0,
        "not_approvable": 0,
        "emergency_requires_individual_review": 0,
        "guardian_rejected": 0,
        "missing_guardian_consent": 0,
        "missing_confirmations": 0,
        "outside_allowed_window": 0,
        "validation_failed": 0,
    }
    for exeat_id in dict.fromkeys(normalized_ids):
        try:
            with transaction.atomic():
                exeat = (
                    get_approvable_pending_for_user(request.api_user)
                    .select_for_update(of=("self",))
                    .select_related(
                        "category",
                        "student",
                        "student__house",
                        "student__guardian",
                        "student__secondary_guardian",
                        "approved_by",
                    )
                    .filter(pk=exeat_id)
                    .first()
                )
                allow_night_pending = bool(
                    exeat is not None
                    and exeat.status == Exeat.Status.PENDING
                    and (
                        exeat.exeat_type == Exeat.ExeatType.EMERGENCY
                        or (
                            getattr(exeat, "category", None)
                            and getattr(
                                exeat.category,
                                "allows_restricted_override",
                                False,
                            )
                        )
                    )
                )
                if exeat is None:
                    result = {"exeat_id": exeat_id, "result": "not_approvable"}
                elif exeat.exeat_type == Exeat.ExeatType.EMERGENCY:
                    result = {
                        "exeat_id": exeat_id,
                        "result": "emergency_requires_individual_review",
                    }
                elif guardian_rejected(exeat):
                    result = {"exeat_id": exeat_id, "result": "guardian_rejected"}
                elif evaluate_exeat_policy(exeat).get("missing_guardian_consent"):
                    result = {
                        "exeat_id": exeat_id,
                        "result": "missing_guardian_consent",
                    }
                elif missing_sign_offs(exeat, actor=request.api_user):
                    result = {
                        "exeat_id": exeat_id,
                        "result": "missing_confirmations",
                    }
                elif (
                    not exeat.is_emergency_override
                    and not allow_night_pending
                    and not in_allowed_exeat_window(exeat.expected_departure)
                ):
                    result = {
                        "exeat_id": exeat_id,
                        "result": "outside_allowed_window",
                    }
                else:
                    approved, _movement_created = approve_exeat_service(
                        exeat,
                        actor=request.api_user,
                    )
                    result = {
                        "exeat_id": exeat_id,
                        "result": "approved",
                        "exeat": exeat_summary(approved),
                    }
        except (ValueError, DjangoValidationError, IntegrityError):
            result = {"exeat_id": exeat_id, "result": "validation_failed"}
        counts[result["result"]] += 1
        results.append(result)

    return success(
        request,
        {
            "counts": counts,
            "requested": len(normalized_ids),
            "results": results,
        },
    )


@api_endpoint(
    ["GET"],
    roles=EXEAT_REVIEW_ROLES,
    features=("exeat_gate",),
)
def exeat_review_queue(request):
    status_filter = (request.GET.get("status") or "pending").strip().lower()
    reviews = filter_queryset_by_student_campus(
        request.api_user, ExeatReview.objects.all(), "exeat__student"
    )
    # An administrator is offered only the reviews they may decide (D36).
    pending = limit_to_second_approvals(
        request.api_user,
        reviews.filter(status=ExeatReview.Status.PENDING),
        "authorized_by",
    )
    if lacks_final_say(request.api_user):
        reviews = reviews.filter(
            ~Q(status=ExeatReview.Status.PENDING) | Q(pk__in=pending.values("pk"))
        )
    queryset = reviews.select_related(
        "exeat__student",
        "exeat__student__house",
        "authorized_by",
        "reviewed_by",
    )
    if status_filter == "pending":
        queryset = queryset.filter(status=ExeatReview.Status.PENDING)
    elif status_filter == "reviewed":
        queryset = queryset.exclude(status=ExeatReview.Status.PENDING)
    elif status_filter != "all":
        raise APIError(
            "invalid_filter",
            "status must be pending, reviewed, or all.",
        )
    queryset = queryset.order_by(
        "due_at" if status_filter == "pending" else "-created_at"
    )
    items, pagination = paginate(request, queryset, _review_api_payload)
    pending = pending.filter(due_at__lte=timezone.now())
    return success(
        request,
        {
            "items": items,
            "overdue_count": sum(review.is_overdue for review in pending),
        },
        pagination=pagination,
    )


@api_endpoint(
    ["POST"],
    roles=EXEAT_REVIEW_ROLES,
    features=("exeat_gate",),
)
@idempotent
def decide_review_by_id(request, review_id):
    review = (
        filter_queryset_by_student_campus(
            request.api_user, ExeatReview.objects.all(), "exeat__student"
        )
        .select_related(
            "exeat__student",
            "authorized_by",
            "reviewed_by",
        )
        .filter(pk=review_id)
        .first()
    )
    if review is None:
        raise NotFound("That exeat review was not found.")
    payload = parse_json(request)
    outcome = str(payload.get("outcome") or "").strip()
    notes = str(payload.get("notes") or "").strip()
    try:
        review = decide_exeat_review(
            review,
            reviewer=request.api_user,
            outcome=outcome,
            notes=notes,
        )
    except ValueError as error:
        raise APIError(
            "validation_error",
            str(error),
            fields={"outcome": [str(error)]},
        ) from error
    review = ExeatReview.objects.select_related(
        "exeat__student", "exeat__student__house", "authorized_by", "reviewed_by"
    ).get(pk=review.pk)
    return success(request, _review_api_payload(review))


@api_endpoint(
    ["GET"],
    roles=(*EXEAT_ROLES, StaffRole.FORM_MASTER),
    features=("exeat_gate",),
)
def exeat_detail_view(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    data = _detail_payload(exeat)
    data["can_withdraw"] = (
        exeat.status == Exeat.Status.PENDING
        and exeat.created_by_id == request.api_user.pk
    )
    return success(request, data)


@idempotent
def _create_exeat(request):
    payload = parse_json(request)
    student_id = payload.get("student_id") or payload.get("student")
    if not student_id:
        raise APIError(
            "validation_error",
            "Choose a student for this exeat.",
            fields={"student_id": ["This field is required."]},
        )
    try:
        uuid.UUID(str(student_id))
    except ValueError:
        raise APIError(
            "validation_error",
            "student_id must be a UUID.",
            fields={"student_id": ["Enter a valid student id."]},
        )

    student = (
        filter_queryset_by_house(
            request.api_user,
            Student.objects.select_related("house", "dormitory", "guardian"),
            "house_id",
        )
        .filter(pk=student_id)
        .first()
    )
    if student is None:
        raise NotFound("That student was not found.")

    exeat_type = str(payload.get("exeat_type") or "").strip()
    if exeat_type not in Exeat.ExeatType.values:
        raise APIError(
            "validation_error",
            "Choose a valid exeat type.",
            fields={"exeat_type": ["Choose a valid exeat type."]},
        )

    departure = _parse_datetime(payload, "expected_departure", required=True)
    return_at = _parse_datetime(payload, "expected_return", required=True)

    destination = str(payload.get("destination") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    field_errors = {}
    if not destination:
        field_errors["destination"] = ["This field is required."]
    if not reason:
        field_errors["reason"] = ["This field is required."]
    if field_errors:
        raise APIError(
            "validation_error",
            "The request could not be processed.",
            fields=field_errors,
        )

    category = None
    category_id = payload.get("category_id")
    category_code = str(payload.get("category") or "").strip()
    if category_id or category_code:
        category_queryset = ExeatCategory.objects.filter(is_active=True)
        category = (
            category_queryset.filter(pk=category_id).first()
            if category_id
            else category_queryset.filter(code=category_code).first()
        )
        if category is None:
            raise APIError(
                "validation_error",
                "Choose a valid exeat category.",
                fields={"category": ["Unknown or inactive exeat category."]},
            )
        category_exeat_type = (
            Exeat.ExeatType.MEDICAL
            if category.code.lower() == "medical"
            else category.legacy_exeat_type
        )
        if category_exeat_type and category_exeat_type != exeat_type:
            raise APIError(
                "validation_error",
                "The exeat type does not match the selected category.",
                fields={
                    "exeat_type": ["Choose the type associated with this category."],
                    "category": ["Choose a category matching the exeat type."],
                },
            )

    term = None
    term_id = payload.get("academic_term_id")
    if term_id:
        term = AcademicTerm.objects.filter(pk=term_id).first()
        if term is None:
            raise APIError(
                "validation_error",
                "The selected academic term was not found.",
                fields={"academic_term_id": ["Unknown academic term."]},
            )

    exeat = Exeat(
        student=student,
        exeat_type=exeat_type,
        category=category,
        expected_departure=departure,
        expected_return=return_at,
        destination=destination,
        reason=reason,
        academic_term=term,
        status=Exeat.Status.PENDING,
        created_by=request.api_user,
    )
    try:
        validate_exeat_not_in_past(departure, return_at)
        exeat.full_clean()
        exeat.save()
    except DjangoValidationError:
        raise
    ensure_required_confirmations(exeat)
    exeat.policy_evaluation = evaluate_exeat_policy(exeat)
    exeat.save(update_fields=["policy_evaluation"])
    guardian_link = issue_decision_link_for_request(exeat, request)
    enqueue_exeat_event_sms(
        exeat,
        SMSDelivery.EventType.REQUESTED,
        decision_link=guardian_link.url if guardian_link else "",
    )
    return success(request, _detail_payload(exeat), status=201)


@api_endpoint(["POST"], roles=EXEAT_APPROVAL_ROLES, features=("exeat_gate",))
@idempotent
def approve_exeat(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    payload = parse_json(request)
    if exeat.status != Exeat.Status.PENDING:
        raise Conflict(
            f"Only pending requests can be approved; this pass is "
            f"{exeat.get_status_display().lower()}."
        )
    if exeat.exeat_type == Exeat.ExeatType.EMERGENCY:
        raise Conflict(
            "General emergency passes must be approved through the emergency "
            "override endpoint so the 24-hour review is recorded.",
            code="override_required",
        )
    if not can_approve_exeat_check(request.api_user, exeat):
        raise Forbidden(
            "Only the student's Housemaster, the Senior Housemaster, or an "
            "administrator can approve this pass.",
            code="approval_forbidden",
        )
    if needs_another_approver(request.api_user, exeat):
        raise Forbidden(OWN_REQUEST_MESSAGE, code="own_request")
    if guardian_rejected(exeat):
        raise Conflict(
            GUARDIAN_REJECTION_WARNING,
            code="guardian_rejected",
        )
    if evaluate_exeat_policy(exeat).get("missing_guardian_consent"):
        raise Conflict(
            "Guardian consent is required for this exeat category before ordinary approval.",
            code="missing_guardian_consent",
        )
    missing = missing_sign_offs(exeat, actor=request.api_user)
    if missing:
        raise Conflict(
            missing_sign_offs_message(missing), code="missing_confirmations"
        )

    remarks = str(payload.get("approval_remarks") or "").strip()
    policy_override_reason = str(payload.get("policy_override_reason") or "").strip()
    try:
        exeat, _movement_created = approve_exeat_service(
            exeat,
            actor=request.api_user,
            remarks=remarks,
            policy_override_reason=policy_override_reason,
        )
    except ValueError as error:
        raise Conflict(str(error), code="approval_conflict")
    except DjangoValidationError as error:
        raise APIError(
            "validation_error",
            " ".join(error.messages),
            fields=getattr(error, "message_dict", None),
            status=400,
        )
    except IntegrityError:
        raise Conflict(
            "This student already has an active approved pass. Record the "
            "return or cancel that pass before approving another.",
            code="active_pass_exists",
        )

    return success(request, _detail_payload(exeat))


@api_endpoint(
    ["POST"],
    roles=EXEAT_SIGN_OFF_ROLES,
    features=("exeat_gate",),
)
@idempotent
def confirm_exeat(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    payload = parse_json(request)
    confirmation_type = str(payload.get("confirmation_type") or "").strip().lower()
    requested_status = str(payload.get("status") or "").strip().lower()
    status = {
        "confirmed": ExeatConfirmation.Status.CONFIRMED,
        "declined": ExeatConfirmation.Status.DECLINED,
    }.get(requested_status)
    if not confirmation_type:
        raise APIError(
            "validation_error",
            "A confirmation type is required.",
            fields={"confirmation_type": ["This field is required."]},
        )
    if status is None:
        raise APIError(
            "validation_error",
            "Status must be confirmed or declined.",
            fields={"status": ["Choose confirmed or declined."]},
        )
    try:
        confirmation, policy = decide_exeat_confirmation(
            exeat,
            confirmation_type=confirmation_type,
            status=status,
            actor=request.api_user,
            notes=str(payload.get("notes") or ""),
        )
    except ValueError as error:
        raise Conflict(str(error), code="confirmation_conflict")
    data = _detail_payload(exeat)
    data["confirmation"] = {
        "id": str(confirmation.pk),
        "confirmation_type": confirmation.confirmation_type,
        "status": confirmation.status,
        "confirmed_at": (
            confirmation.confirmed_at.isoformat()
            if confirmation.confirmed_at else None
        ),
        "notes": confirmation.notes,
    }
    data["policy"] = policy
    return success(request, data)


@api_endpoint(["POST"], roles=EXEAT_APPROVAL_ROLES, features=("exeat_gate",))
@idempotent
def reject_exeat(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    payload = parse_json(request)
    if exeat.status != Exeat.Status.PENDING:
        raise Conflict(
            f"Only pending requests can be rejected; this pass is "
            f"{exeat.get_status_display().lower()}."
        )
    if not can_approve_exeat_check(request.api_user, exeat):
        raise Forbidden(
            "Only the student's Housemaster, the Senior Housemaster, or an "
            "administrator can reject this pass.",
            code="approval_forbidden",
        )
    remarks = str(
        payload.get("approval_remarks") or payload.get("reason") or ""
    ).strip()
    if not remarks:
        raise APIError(
            "validation_error",
            "A rejection reason is required so the student and guardian "
            "understand the decision.",
            fields={"approval_remarks": ["This field is required."]},
        )
    try:
        exeat = reject_exeat_service(exeat, actor=request.api_user, remarks=remarks)
    except ValueError as error:
        raise Conflict(str(error), code="rejection_conflict") from error
    return success(request, _detail_payload(exeat))


@api_endpoint(["POST"], roles=EXEAT_OVERRIDE_ROLES, features=("exeat_gate",))
@idempotent
def override_exeat(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    payload = parse_json(request)
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise APIError(
            "validation_error",
            "An immediate reason is required for an emergency override.",
            fields={"reason": ["This field is required."]},
        )
    try:
        exeat, review = approve_with_override(
            exeat, actor=request.api_user, reason=reason
        )
    except ValueError as error:
        raise Conflict(str(error), code="override_rejected")
    data = _detail_payload(exeat)
    data["review"] = review_payload(review)
    return success(request, data)


@api_endpoint(["POST"], roles=EXEAT_APPROVAL_ROLES, features=("exeat_gate",))
@idempotent
def cancel_exeat_view(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    if not can_approve_exeat_check(request.api_user, exeat):
        raise Forbidden(
            "Only the student's Housemaster, the Senior Housemaster, or an "
            "administrator can cancel this pass.",
            code="approval_forbidden",
        )
    try:
        exeat = cancel_exeat(exeat, actor=request.api_user)
    except ValueError as error:
        raise Conflict(str(error), code="invalid_state")
    return success(request, _detail_payload(exeat))


@api_endpoint(
    ["POST"], roles=(*EXEAT_ROLES, StaffRole.FORM_MASTER), features=("exeat_gate",)
)
@idempotent
def withdraw_exeat_view(request, exeat_id):
    """Take back a request the signed-in person made, before it is decided (D31)."""
    user = request.api_user
    # House staff who teach may have asked for a student of another house.
    exeat = filter_queryset_by_student_campus(
        user, _base_queryset().filter(created_by=user), "student"
    ).filter(pk=exeat_id).first() or _get_exeat(user, exeat_id)
    try:
        exeat = withdraw_exeat(exeat, actor=user)
    except ValueError as error:
        raise Conflict(str(error), code="invalid_state")
    return success(request, _detail_payload(exeat))


@api_endpoint(["POST"], roles=EXEAT_APPROVAL_ROLES, features=("exeat_gate",))
@idempotent
def reschedule_exeat_view(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    if not can_approve_exeat_check(request.api_user, exeat):
        raise Forbidden(
            "Only the student's Housemaster, the Senior Housemaster, or an "
            "administrator can reschedule this pass.",
            code="approval_forbidden",
        )
    payload = parse_json(request)
    departure = _parse_datetime(payload, "expected_departure", required=True)
    return_at = _parse_datetime(payload, "expected_return", required=True)
    reason = str(payload.get("reason") or "").strip()
    try:
        reschedule_exeat(
            exeat,
            new_departure=departure,
            new_return=return_at,
            reason=reason,
            actor=request.api_user,
        )
    except ValueError as error:
        raise Conflict(str(error), code="invalid_state")
    exeat.refresh_from_db()
    if (
        exeat.status == Exeat.Status.PENDING
        and not exeat.guardian_decision
        and not exeat.guardian_decision_token_hash
        and guardian_decision_origin(request)
    ):
        try:
            reissue_guardian_decision_link(exeat, request, actor=request.api_user)
        except GuardianDecisionError:
            pass
        else:
            exeat.refresh_from_db()
    return success(request, _detail_payload(exeat))


@api_endpoint(["POST"], roles=EXEAT_APPROVAL_ROLES, features=("exeat_gate",))
@idempotent
def reconcile_exeat(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    if not can_approve_exeat_check(request.api_user, exeat):
        raise Forbidden(
            "Only the responsible Housemaster or Senior Housemaster can "
            "reconcile this pass.",
            code="approval_forbidden",
        )
    payload = parse_json(request)
    outcome = str(payload.get("outcome") or "").strip()
    if outcome not in ExeatReconciliation.Outcome.values:
        raise APIError(
            "validation_error",
            "Choose a valid reconciliation outcome.",
            fields={"outcome": ["Choose a valid outcome."]},
        )
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise APIError(
            "validation_error",
            "Record the evidence or explanation for this reconciliation.",
            fields={"reason": ["This field is required."]},
        )
    actual_departure = _parse_datetime(payload, "actual_departure")
    actual_return = _parse_datetime(payload, "actual_return")

    try:
        reconciliation = reconcile_exeat_service(
            exeat,
            outcome=outcome,
            actual_departure=actual_departure,
            actual_return=actual_return,
            reason=reason,
            actor=request.api_user,
        )
    except ValueError as error:
        raise Conflict(str(error), code="invalid_state") from error
    except DjangoValidationError:
        raise
    exeat.refresh_from_db()
    return success(request, _detail_payload(exeat))


@api_endpoint(
    ["POST"],
    roles=EXEAT_REVIEW_ROLES,
    features=("exeat_gate",),
)
@idempotent
def decide_review(request, exeat_id):
    exeat = _get_exeat(request.api_user, exeat_id)
    review = (
        ExeatReview.objects.filter(
            exeat=exeat, status=ExeatReview.Status.PENDING
        )
        .order_by("-created_at")
        .first()
    )
    if review is None:
        raise NotFound("This pass has no pending post-hoc review.")
    payload = parse_json(request)
    outcome = str(payload.get("outcome") or "").strip()
    notes = str(payload.get("notes") or "").strip()
    try:
        review = decide_exeat_review(
            review, reviewer=request.api_user, outcome=outcome, notes=notes
        )
    except ValueError as error:
        raise APIError(
            "validation_error",
            str(error),
            fields={"outcome": [str(error)]},
        )
    return success(request, review_payload(review))
