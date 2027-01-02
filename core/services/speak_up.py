"""The speak-up box: unsigned reports from students (D48).

A report is read by Counsellors and the Headmaster. One marked as being about
the Headmaster is read by Counsellors only, so nothing here may tell the
Headmaster that it exists: no alert, no count and no activity-history entry.
"""

import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse

from core.models import (
    AuditEvent,
    SpeakUpBox,
    SpeakUpNote,
    SpeakUpReport,
    StaffNotification,
    StaffRole,
    UserProfile,
)
from core.permissions import get_campus_scope, has_entitled_role
from core.services.guidance import is_counsellor
from core.services.headmaster import is_headmaster

MANAGER_ROLES = (StaffRole.ADMIN, StaffRole.HEADMASTER, StaffRole.COUNSELLOR)
NO_COUNSELLOR_MESSAGE = (
    "Add a School Counsellor account first. Reports must have someone to read them."
)


def get_box():
    box, _ = SpeakUpBox.objects.get_or_create(only=True)
    return box


def has_active_counsellor():
    return UserProfile.objects.filter(
        role=StaffRole.COUNSELLOR, user__is_active=True
    ).exists()


def can_manage(user):
    """Who may open the box, print its poster and replace its link."""
    return user.is_superuser or has_entitled_role(user, *MANAGER_ROLES)


def _reads_as_headmaster(user):
    return user.is_active and not user.is_superuser and is_headmaster(user)


def can_read(user):
    return is_counsellor(user) or _reads_as_headmaster(user)


def reports_for(user):
    reports = SpeakUpReport.objects.all()
    if is_counsellor(user):
        campus = get_campus_scope(user)
        if campus is None:
            return reports
        return reports.filter(Q(campus=None) | Q(campus=campus))
    if _reads_as_headmaster(user):
        return reports.filter(about_headmaster=False)
    return reports.none()


def _readers(report):
    wanted = Q(role=StaffRole.COUNSELLOR)
    if not report.about_headmaster:
        wanted |= Q(role=StaffRole.HEADMASTER)
    profiles = UserProfile.objects.filter(wanted, user__is_active=True).select_related(
        "user"
    )
    return [
        profile.user
        for profile in profiles
        if profile.role != StaffRole.COUNSELLOR
        or report.campus_id is None
        or profile.campus_id in (None, report.campus_id)
    ]


@transaction.atomic
def submit(*, category, details, about_headmaster=False, campus=None):
    """Keep one report. Nothing about who sent it is taken or stored."""
    report = SpeakUpReport.objects.create(
        category=category,
        details=details,
        about_headmaster=about_headmaster,
        campus=campus,
    )
    url = reverse("core:speak_up_report", args=[report.pk])
    StaffNotification.objects.bulk_create(
        StaffNotification(
            user=user,
            title="New speak-up report",
            message="Someone has sent a report. Open it to read it.",
            url=url,
        )
        for user in _readers(report)
    )
    return report


def add_note(report, user, *, text, status):
    if not reports_for(user).filter(pk=report.pk).exists():
        raise PermissionDenied("You cannot read this report.")
    with transaction.atomic():
        note = SpeakUpNote.objects.create(
            report=report,
            status=status,
            text=text,
            author=user,
            author_name=user.get_full_name() or user.get_username(),
        )
        report.status = status
        report.save(update_fields=["status", "updated_at"])
    return note


def _change_box(user, summary, **fields):
    if not can_manage(user):
        raise PermissionDenied("You cannot change the speak-up box.")
    with transaction.atomic():
        box = SpeakUpBox.objects.select_for_update().get(pk=get_box().pk)
        for name, value in fields.items():
            setattr(box, name, value)
        box.save()
        AuditEvent.record(
            actor=user,
            action=AuditEvent.Action.SPEAK_UP_BOX,
            target_type="SpeakUpBox",
            target_id=box.pk,
            summary=summary,
        )
    return box


def open_box(user):
    if not has_active_counsellor():
        raise ValidationError(NO_COUNSELLOR_MESSAGE)
    return _change_box(user, "Opened the speak-up box", is_open=True)


def close_box(user):
    return _change_box(user, "Closed the speak-up box", is_open=False)


def new_link(user):
    return _change_box(
        user, "Replaced the speak-up box link and poster", token=uuid.uuid4()
    )


def set_school_contact(user, contact):
    return _change_box(
        user,
        "Changed who students are told to see at school",
        school_contact=" ".join(contact.split())[:200],
    )
