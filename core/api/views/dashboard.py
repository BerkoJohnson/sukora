"""Role-aware home summary for the staff app."""
from __future__ import annotations

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.utils import timezone

from core.api.base import api_endpoint, iso, success
from core.api.serializers import (
    campus_payload,
    exeat_summary,
    house_payload,
    roll_call_session_payload,
    user_payload,
)
from core.api.views.notifications import recent_notifications, unread_counts
from core.models import (
    Exeat,
    ExeatMovement,
    RollCallEntry,
    RollCallSession,
    Student,
    get_approvable_pending_for_user,
    get_user_profile,
)
from core.permissions import (
    EXEAT_APPROVAL_ROLES,
    EXEAT_ROLES,
    GATE_ROLES,
    ROLL_CALL_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    STUDENT_RECORD_ROLES,
    filter_exeats_for_user,
    filter_queryset_by_campus,
    get_campus_scope,
    get_house_scope,
)
from tenancy.entitlements import feature_enabled


def _exeat_scope(user, role):
    if user.is_superuser or role in GATE_ROLES:
        return filter_queryset_by_campus(
            user,
            Exeat.objects.all(),
            "student__campus_id",
            fallback_campus_lookups=("student__house__campus_id",),
        )
    if role in EXEAT_ROLES:
        try:
            return filter_exeats_for_user(user, Exeat.objects.all())
        except DjangoPermissionDenied:
            return None
    return None


@api_endpoint(["GET"])
def dashboard(request):
    user = request.api_user
    profile = get_user_profile(user)
    role = profile.role if profile else ""
    now = timezone.now()
    today = timezone.localdate()

    data = {
        "generated_at": iso(now),
        "user": user_payload(user),
        "notifications": {
            "unread": unread_counts(user),
            "recent": recent_notifications(user, limit=5),
        },
    }

    # House scope is only meaningful for roles that operate on a single house.
    from core.permissions import get_academic_school_wide_roles, has_entitled_role

    scoped_roles = set(STUDENT_RECORD_ROLES) | set(ROLL_CALL_ROLES)
    is_school_wide_boarding = has_entitled_role(user, *SCHOOL_WIDE_BOARDING_ROLES)
    is_school_wide = is_school_wide_boarding or has_entitled_role(
        user, *get_academic_school_wide_roles()
    )
    house = None
    if not is_school_wide and has_entitled_role(user, *scoped_roles):
        try:
            house = get_house_scope(user)
        except DjangoPermissionDenied:
            house = None
    campus = get_campus_scope(user)
    data["scope"] = {
        "school_wide": is_school_wide and campus is None,
        "house": house_payload(house) if house else None,
        "campus": campus_payload(campus) if campus else None,
    }

    exeats = _exeat_scope(user, role)
    if exeats is not None and feature_enabled("exeat_gate"):
        out_on_pass = ExeatMovement.objects.filter(
            exeat__in=exeats,
            actual_departure__isnull=False,
            actual_return__isnull=True,
        )
        from core.models import ExeatReconciliation

        reconciled_out = ExeatReconciliation.objects.filter(
            exeat__in=exeats,
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_return__isnull=True,
        )
        on_pass_count = out_on_pass.count() + reconciled_out.count()
        overdue_count = (
            out_on_pass.filter(exeat__expected_return__lt=now).count()
            + reconciled_out.filter(exeat__expected_return__lt=now).count()
        )
        data["exeats"] = {
            "active": exeats.filter(is_active=True).count(),
            "on_pass": on_pass_count,
            "overdue": overdue_count,
            "today_departures": exeats.filter(
                expected_departure__date=today
            ).count(),
            "today_returns": exeats.filter(expected_return__date=today).count(),
            "upcoming": exeats.filter(
                status=Exeat.Status.APPROVED, expected_departure__gte=now
            ).count(),
        }
        if has_entitled_role(user, *EXEAT_APPROVAL_ROLES):
            pending = filter_queryset_by_campus(
                user,
                get_approvable_pending_for_user(user).select_related(
                    "student",
                    "student__house",
                    "student__dormitory",
                    "student__class_group",
                    "category",
                    "movement",
                    "reconciliation",
                ),
                "student__campus_id",
                fallback_campus_lookups=("student__house__campus_id",),
            )
            data["exeats"]["pending_approvals"] = pending.count()
            data["exeats"]["latest_pending"] = [
                exeat_summary(row) for row in pending[:5]
            ]
        if has_entitled_role(user, *GATE_ROLES):
            data["gate"] = {
                "on_pass": on_pass_count,
                "overdue": overdue_count,
            }

    if (is_school_wide or house is not None) and has_entitled_role(
        user, *STUDENT_RECORD_ROLES
    ):
        students = filter_queryset_by_campus(
            user,
            Student.objects.all(),
            "campus_id",
            fallback_campus_lookups=("house__campus_id",),
        )
        if house is not None:
            students = students.filter(house=house)
        data["students"] = {
            "total": students.count(),
            "enrolled": students.filter(
                status=Student.EnrollmentStatus.ENROLLED
            ).count(),
            "boarding": students.filter(
                residency=Student.ResidencyStatus.BOARDING
            ).exclude(status=Student.EnrollmentStatus.COMPLETED).count(),
            "on_exeat": students.filter(exeats__is_active=True)
            .distinct()
            .count(),
        }

    if (
        (is_school_wide_boarding or house is not None)
        and has_entitled_role(user, *ROLL_CALL_ROLES)
        and feature_enabled("roll_call")
    ):
        sessions = RollCallSession.objects.exclude(
            status=RollCallSession.Status.VOIDED
        )
        from core.permissions import filter_queryset_by_roll_call_dormitory

        sessions = filter_queryset_by_roll_call_dormitory(
            user,
            sessions,
            "dormitory_id",
        )
        if house is not None and not is_school_wide_boarding:
            sessions = sessions.filter(house=house)
        in_progress = sessions.filter(status=RollCallSession.Status.IN_PROGRESS)
        latest = sessions.order_by("-date", "-created_at").first()
        data["roll_call"] = {
            "in_progress": in_progress.count(),
            "unmarked": RollCallEntry.objects.filter(
                session__in=in_progress,
                status=RollCallEntry.Status.UNMARKED,
            ).count(),
            "latest_session": (
                roll_call_session_payload(latest) if latest else None
            ),
        }

    return success(request, data)
