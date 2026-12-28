"""Daily morning boarding digest for housemasters and school administration.

Aggregates overnight and campus-wide boarding status:
- Active students currently out on approved exeat passes
- Overdue returns requiring attention
- Unresolved evening roll-call absences
- Boarders awaiting bed/room placement
- Emergency exeat reviews past their deadline (reviewers only)

Dispatches idempotent in-app StaffNotification entries so staff start each morning
with a clear operational summary.
"""

from __future__ import annotations

import logging
from datetime import date

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Exeat,
    ExeatReconciliation,
    ExeatReview,
    HouseMaster,
    RollCallAbsenceFollowUp,
    StaffNotification,
    StaffRole,
    Student,
    UserProfile,
)
from core.permissions import DOMESTIC_LEADERSHIP_ROLES, filter_queryset_by_student_campus

logger = logging.getLogger(__name__)


def generate_daily_boarding_digest() -> int:
    """
    Generate and dispatch daily morning boarding digest notifications.

    Returns the number of staff notifications created.
    """
    from tenancy.entitlements import feature_enabled, feature_fits_school_level

    if not feature_enabled("insights_reporting"):
        return 0
    if not feature_fits_school_level("boarding_management"):
        return 0
    today = timezone.localdate() if hasattr(timezone, "localdate") else date.today()
    now = timezone.now()

    departed_q = Q(
        movement__actual_departure__isnull=False,
        movement__actual_return__isnull=True,
    ) | Q(
        reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
        reconciliation__actual_return__isnull=True,
    )

    # Base querysets: only passes where the student has physically departed are "out"
    active_exeats = (
        Exeat.objects.filter(status=Exeat.Status.APPROVED, is_active=True)
        .filter(departed_q)
        .select_related("student", "student__house")
    )
    overdue_exeats = active_exeats.filter(expected_return__lte=now)
    awaiting_departure_exeats = Exeat.objects.filter(
        status=Exeat.Status.APPROVED,
        is_active=True,
        movement__actual_departure__isnull=True,
        movement__actual_return__isnull=True,
        reconciliation__isnull=True,
    ).select_related("student", "student__house")
    unresolved_followups = RollCallAbsenceFollowUp.objects.filter(
        resolved_at__isnull=True
    ).select_related("entry__student", "entry__student__house")
    unplaced_boarders = Student.objects.filter(
        residency=Student.ResidencyStatus.BOARDING,
        status=Student.EnrollmentStatus.ENROLLED,
    ).filter(Q(bed_number__isnull=True) | Q(dormitory__isnull=True))

    overdue_reviews = (
        ExeatReview.objects.filter(
            status=ExeatReview.Status.PENDING, due_at__lte=now
        )
        if feature_enabled("movement_safety")
        else ExeatReview.objects.none()
    )

    # Check which users already received today's digest to ensure idempotency
    already_notified_user_ids = set(
        StaffNotification.objects.filter(
            kind=StaffNotification.Kind.DAILY_DIGEST,
            created_at__date=today,
        ).values_list("user_id", flat=True)
    )

    notifications_to_create: list[StaffNotification] = []
    dashboard_url = reverse("core:dashboard")
    reports_url = reverse("core:reports")

    # 1. Housemasters (House-scoped digest)
    housemasters = (
        HouseMaster.objects.filter(user__isnull=False, user__is_active=True)
        .select_related("user", "house")
    )
    for hm in housemasters:
        user = hm.user
        if not user or user.pk in already_notified_user_ids:
            continue

        if hm.is_senior_housemaster or not hm.house_id:
            # Senior Housemaster receives campus-wide digest (handled below)
            continue

        house = hm.house
        house_id = hm.house_id

        house_out = active_exeats.filter(student__house_id=house_id).count()
        house_overdue = overdue_exeats.filter(student__house_id=house_id).count()
        house_awaiting = awaiting_departure_exeats.filter(
            student__house_id=house_id
        ).count()
        house_unresolved = unresolved_followups.filter(
            entry__student__house_id=house_id
        ).count()
        house_unplaced = unplaced_boarders.filter(house_id=house_id).count()

        awaiting_note = (
            f"{house_awaiting} approved pass(es) awaiting departure. "
            if house_awaiting
            else ""
        )
        title = f"Morning Digest — {house.name}"
        message = (
            f"{house.name}: {house_out} student(s) currently out ({house_overdue} overdue). "
            f"{awaiting_note}"
            f"{house_unresolved} roll-call absence(s) pending follow-up. "
            f"{house_unplaced} boarder(s) awaiting placement."
        )

        notifications_to_create.append(
            StaffNotification(
                user=user,
                kind=StaffNotification.Kind.DAILY_DIGEST,
                title=title,
                message=message,
                url=dashboard_url,
            )
        )
        already_notified_user_ids.add(user.pk)

    # 2. Senior Housemaster, Domestic Head & Administrators. Someone assigned to
    # a campus counts only that campus; everyone else counts the whole school.
    leadership_profiles = (
        UserProfile.objects.filter(
            user__is_active=True,
            role__in=[
                StaffRole.HEADMASTER,
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
            ],
        )
        .select_related("user")
    )
    for profile in leadership_profiles:
        user = profile.user
        if user.pk in already_notified_user_ids:
            continue

        total_out, total_overdue, total_awaiting, total_unresolved, total_unplaced = (
            filter_queryset_by_student_campus(user, queryset, student_path).count()
            for queryset, student_path in (
                (active_exeats, "student"),
                (overdue_exeats, "student"),
                (awaiting_departure_exeats, "student"),
                (unresolved_followups, "entry__student"),
                (unplaced_boarders, ""),
            )
        )
        campus_awaiting_note = (
            f"{total_awaiting} approved pass(es) awaiting departure. "
            if total_awaiting
            else ""
        )
        review_count = (
            filter_queryset_by_student_campus(
                user, overdue_reviews, "exeat__student"
            ).count()
            if profile.role in DOMESTIC_LEADERSHIP_ROLES
            else 0
        )
        review_note = (
            f" {review_count} emergency review(s) overdue." if review_count else ""
        )
        title = f"Campus Boarding Digest — {today:%d %b %Y}"
        message = (
            f"Campus status: {total_out} boarders out ({total_overdue} overdue). "
            f"{campus_awaiting_note}"
            f"{total_unresolved} absence follow-ups pending. "
            f"{total_unplaced} boarders awaiting bed/room placement."
            f"{review_note}"
        )

        notifications_to_create.append(
            StaffNotification(
                user=user,
                kind=StaffNotification.Kind.DAILY_DIGEST,
                title=title,
                message=message,
                url=reports_url,
            )
        )
        already_notified_user_ids.add(user.pk)

    if notifications_to_create:
        StaffNotification.objects.bulk_create(notifications_to_create)
        logger.info(
            "Created %d daily boarding digest notifications for %s",
            len(notifications_to_create),
            today,
        )

    return len(notifications_to_create)
