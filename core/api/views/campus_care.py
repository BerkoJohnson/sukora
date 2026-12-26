"""Mobile API endpoints for sick-bay visits and gate visitor logs."""
from __future__ import annotations

import uuid
from functools import wraps

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.api.base import (
    APIError,
    Conflict,
    Forbidden,
    NotFound,
    api_endpoint,
    idempotent,
    iso,
    get_bool,
    paginate,
    parse_json,
    success,
)
from core.models import (
    AuditEvent,
    GateVisitorLog,
    SickBayVisit,
    StaffRole,
    Student,
)
from core.permissions import (
    GATE_ROLES,
    filter_queryset_by_campus,
    filter_queryset_by_house,
    get_campus_scope,
    is_medical_lead,
)
from core.services.roll_call import (
    reconcile_sick_bay_checkout_with_roll_calls,
    reconcile_sick_bay_visit_with_roll_calls,
)


MEDICAL_ROLES = (StaffRole.MEDICAL,)


def _medical_lead_only(view):
    """Refuse superusers too, whom the endpoint's role check lets through."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_medical_lead(request.api_user):
            raise Forbidden(
                "Only the Medical Lead can open the sick bay.", code="role_forbidden"
            )
        return view(request, *args, **kwargs)

    return wrapper


def _scoped_visitors(user, queryset=None):
    qs = GateVisitorLog.objects.all() if queryset is None else queryset
    campus = get_campus_scope(user)
    if campus is None:
        return qs
    return qs.filter(
        Q(student__campus_id=campus.pk)
        | Q(student__campus__isnull=True, student__house__campus_id=campus.pk)
        | Q(student__isnull=True, logged_by=user)
    )


def _sick_bay_payload(visit):
    return {
        "id": str(visit.pk),
        "student": {
            "id": str(visit.student_id),
            "full_name": visit.student.full_name,
            "admission_no": visit.student.admission_no,
            "house_name": visit.student.house.name if visit.student.house_id else "",
        },
        "checked_in_at": iso(visit.checked_in_at),
        "checked_out_at": iso(visit.checked_out_at),
        "is_open": visit.checked_out_at is None,
        "notes": visit.notes,
    }


def _visitor_payload(log):
    return {
        "id": str(log.pk),
        "visitor_name": log.visitor_name,
        "visitor_phone": log.visitor_phone,
        "relationship": log.relationship,
        "purpose": log.purpose,
        "host_name": log.host_name,
        "badge_number": log.badge_number,
        "gate_station": log.gate_station,
        "student_id": str(log.student_id) if log.student_id else None,
        "student_name": log.student.full_name if log.student_id else "",
        "checked_in_at": iso(log.checked_in_at),
        "checked_out_at": iso(log.checked_out_at),
        "is_on_campus": log.checked_out_at is None,
    }


@api_endpoint(["GET", "POST"], roles=MEDICAL_ROLES, features=("student_welfare",))
@_medical_lead_only
@idempotent
def sick_bay_visits(request):
    if request.method == "GET":
        qs = SickBayVisit.objects.select_related(
            "student",
            "student__house",
        ).order_by("-checked_in_at")
        qs = filter_queryset_by_house(
            request.api_user,
            qs,
            "student__house_id",
            school_wide_roles=MEDICAL_ROLES,
        )
        if (request.GET.get("status") or "").strip().lower() == "open":
            qs = qs.filter(checked_out_at__isnull=True)
        items, pagination = paginate(request, qs, _sick_bay_payload)
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    clinical_fields = [
        field for field in ("diagnosis", "medication") if field in payload
    ]
    if clinical_fields:
        raise APIError(
            "clinical_fields_unavailable",
            "Diagnosis and medication fields are unavailable pending school medical policy approval.",
            fields={
                field: ["This field is not available."]
                for field in clinical_fields
            },
        )
    try:
        student_id = uuid.UUID(str(payload.get("student_id") or "").strip())
    except (ValueError, TypeError):
        raise APIError(
            "validation_error",
            "student_id must be a valid UUID.",
            fields={"student_id": ["Provide a valid student UUID."]},
        )
    student = filter_queryset_by_house(
        request.api_user,
        Student.objects.select_related("house").filter(pk=student_id),
        "house_id",
        school_wide_roles=MEDICAL_ROLES,
    ).first()
    if student is None:
        raise NotFound("Student was not found in your scope.")

    with transaction.atomic():
        if SickBayVisit.objects.select_for_update().filter(
            student=student,
            checked_out_at__isnull=True,
        ).exists():
            raise Conflict(
                f"{student.full_name} is already checked into Sick Bay.",
                code="already_in_sick_bay",
            )
        visit = SickBayVisit.objects.create(
            student=student,
            checked_in_by=request.api_user,
            notes=str(payload.get("notes") or "").strip(),
        )
        reconcile_sick_bay_visit_with_roll_calls(visit)
        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.SICK_BAY_CHECKIN,
            target_type="SickBayVisit",
            target_id=visit.pk,
            summary=f"Admitted {student.full_name} to Sick Bay via mobile API",
        )
    return success(request, _sick_bay_payload(visit), status=201)


@api_endpoint(["POST"], roles=MEDICAL_ROLES, features=("student_welfare",))
@_medical_lead_only
@idempotent
def sick_bay_checkout(request, visit_id):
    with transaction.atomic():
        visit = (
            filter_queryset_by_house(
                request.api_user,
                SickBayVisit.objects.select_for_update(of=("self",)).select_related(
                    "student", "student__house"
                ),
                "student__house_id",
                school_wide_roles=MEDICAL_ROLES,
            )
            .filter(pk=visit_id)
            .first()
        )
        if visit is None:
            raise NotFound("Sick Bay visit record not found.")
        if visit.checked_out_at is not None:
            raise Conflict("This student has already been discharged.")
        visit.checked_out_at = timezone.now()
        visit.checked_out_by = request.api_user
        visit.save(
            update_fields=["checked_out_at", "checked_out_by", "updated_at"]
        )
        reconcile_sick_bay_checkout_with_roll_calls(visit)
        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.SICK_BAY_CHECKOUT,
            target_type="SickBayVisit",
            target_id=visit.pk,
            summary=f"Discharged {visit.student.full_name} from Sick Bay via mobile API",
        )
    return success(request, _sick_bay_payload(visit))


@api_endpoint(["GET", "POST"], roles=GATE_ROLES, features=("exeat_gate",))
@idempotent
def gate_visitors(request):
    if request.method == "GET":
        qs = _scoped_visitors(
            request.api_user,
            GateVisitorLog.objects.select_related("student").order_by(
                "-checked_in_at"
            ),
        )
        if (request.GET.get("active") or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }:
            qs = qs.filter(checked_out_at__isnull=True)
        q = (request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(visitor_name__icontains=q)
                | Q(visitor_phone__icontains=q)
                | Q(badge_number__icontains=q)
            )
        items, pagination = paginate(request, qs, _visitor_payload)
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    visitor_name = str(payload.get("visitor_name") or "").strip()
    visitor_phone = str(payload.get("visitor_phone") or "").strip()
    purpose = str(payload.get("purpose") or "").strip()
    if not visitor_name or not visitor_phone or not purpose:
        raise APIError(
            "validation_error",
            "visitor_name, visitor_phone, and purpose are required.",
        )

    student = None
    raw_student_id = str(payload.get("student_id") or "").strip()
    if raw_student_id:
        try:
            student_uuid = uuid.UUID(raw_student_id)
        except (ValueError, TypeError):
            raise APIError(
                "validation_error",
                "student_id must be a valid UUID.",
            )
        student = (
            filter_queryset_by_campus(
                request.api_user,
                Student.objects.filter(pk=student_uuid),
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            ).first()
        )
        if student is None:
            raise NotFound("Visited student was not found.")

    relationship = str(
        payload.get("relationship")
        or GateVisitorLog.Relationship.PARENT
    ).strip()
    if relationship not in GateVisitorLog.Relationship.values:
        relationship = GateVisitorLog.Relationship.OTHER

    actor_name = request.api_user.get_full_name() or request.api_user.get_username()
    log = GateVisitorLog.objects.create(
        student=student,
        visitor_name=visitor_name[:150],
        visitor_phone=visitor_phone[:30],
        visitor_id_number=str(payload.get("visitor_id_number") or "").strip()[:50],
        relationship=relationship,
        purpose=purpose[:255],
        host_name=str(payload.get("host_name") or "").strip()[:150],
        badge_number=str(payload.get("badge_number") or "").strip()[:30],
        gate_station=str(payload.get("gate_station") or "Main Gate").strip()[:100],
        notes=str(payload.get("notes") or "").strip(),
        logged_by=request.api_user,
        logged_by_name_snapshot=actor_name[:255],
    )
    return success(request, _visitor_payload(log), status=201)


@api_endpoint(["POST"], roles=GATE_ROLES, features=("exeat_gate",))
@idempotent
def gate_visitor_checkout(request, visitor_id):
    with transaction.atomic():
        log = (
            _scoped_visitors(
                request.api_user,
                GateVisitorLog.objects.select_for_update(of=("self",)).select_related(
                    "student"
                ),
            )
            .filter(pk=visitor_id)
            .first()
        )
        if log is None:
            raise NotFound("Visitor log entry was not found.")
        if log.checked_out_at is not None:
            raise Conflict("This visitor has already signed out.")
        actor_name = (
            request.api_user.get_full_name()
            or request.api_user.get_username()
        )
        log.checked_out_at = timezone.now()
        log.checked_out_by = request.api_user
        log.checked_out_by_name_snapshot = actor_name[:255]
        log.save(
            update_fields=[
                "checked_out_at",
                "checked_out_by",
                "checked_out_by_name_snapshot",
                "updated_at",
            ]
        )
    return success(request, _visitor_payload(log))


@api_endpoint(["POST"], roles=GATE_ROLES, features=("exeat_gate",))
@idempotent
def gate_visitors_bulk_checkout(request):
    """Sign out all current visitors, optionally limiting checkout to overstays."""
    payload = parse_json(request)
    now = timezone.now()
    visitors = _scoped_visitors(
        request.api_user,
        GateVisitorLog.objects.select_for_update(of=("self",)).filter(
            checked_out_at__isnull=True
        ),
    )
    if get_bool(payload, "only_overstay", False):
        visitors = visitors.filter(checked_in_at__lte=now - timezone.timedelta(hours=4))

    with transaction.atomic():
        visitor_ids = list(visitors.values_list("pk", flat=True))
        if visitor_ids:
            GateVisitorLog.objects.filter(pk__in=visitor_ids).update(
                checked_out_at=now,
                checked_out_by=request.api_user,
                checked_out_by_name_snapshot=(
                    request.api_user.get_full_name()
                    or request.api_user.get_username()
                )[:255],
                updated_at=now,
            )
    return success(
        request,
        {
            "checked_out_count": len(visitor_ids),
            "checked_out_at": iso(now) if visitor_ids else None,
            "visitor_ids": [str(visitor_id) for visitor_id in visitor_ids],
        },
    )


bulk_gate_visitor_checkout = gate_visitors_bulk_checkout
