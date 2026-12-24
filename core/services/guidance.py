"""Guidance cases: referring a student, and the Counsellor's private work (D31).

A Counsellor sees a student only through a case. What is written here is read
only by Counsellors on the student's campus, so notifications and the audit log
say that something happened, never what was written.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditEvent,
    ClassAttendanceRecord,
    GuidanceCase,
    GuidanceNote,
    GuidanceReferral,
    StaffNotification,
    StaffRole,
    Student,
    get_user_profile,
)
from core.permissions import (
    STUDENT_RECORD_ROLES,
    can_submit_classroom_conduct,
    filter_queryset_by_house,
    filter_queryset_by_student_campus,
    has_entitled_role,
)
from core.services.occupancy import active_students
from tenancy.entitlements import feature_enabled

Status = GuidanceCase.Status
Kind = GuidanceNote.Kind


def _display_name(user):
    return user.get_full_name() or user.get_username()


# Who may see what


def is_counsellor(user):
    """Whether this account may read guidance cases. Superusers may not."""
    if not user.is_authenticated or not user.is_active or user.is_superuser:
        return False
    profile = get_user_profile(user)
    return bool(profile and profile.role == StaffRole.COUNSELLOR)


def cases_for_counsellor(user):
    if not is_counsellor(user):
        return GuidanceCase.objects.none()
    return filter_queryset_by_student_campus(
        user, GuidanceCase.objects.all(), "student"
    )


def cases_for_administrator(user):
    """Cases whose existence and status an administrator may see."""
    if not (user.is_superuser or has_entitled_role(user, StaffRole.ADMIN)):
        return GuidanceCase.objects.none()
    return GuidanceCase.objects.all()


def students_for_counsellor(user):
    """Students a Counsellor may search for by name before opening a case."""
    if not is_counsellor(user):
        return Student.objects.none()
    return filter_queryset_by_student_campus(user, active_students())


def referable_students(user):
    """Current students this member of staff can already see elsewhere."""
    if not user.is_authenticated or not user.is_active or is_counsellor(user):
        return Student.objects.none()
    on_campus = filter_queryset_by_student_campus(user, active_students())
    if (
        user.is_superuser
        or has_entitled_role(
            user, StaffRole.ADMIN, StaffRole.MEDICAL, StaffRole.ACADEMIC_HEAD
        )
        or can_submit_classroom_conduct(user)
    ):
        return on_campus
    if has_entitled_role(user, *STUDENT_RECORD_ROLES):
        try:
            return filter_queryset_by_house(user, active_students(), "house_id")
        except PermissionDenied:
            pass  # House staff who have not been given a house yet.
    return Student.objects.none()


def counsellors_for(student):
    """Active Counsellors whose campus covers this student."""
    counsellors = get_user_model().objects.filter(
        is_active=True, is_superuser=False, profile__role=StaffRole.COUNSELLOR
    ).select_related("profile")
    this_student = Student.all_objects.filter(pk=student.pk)
    return [
        user
        for user in counsellors
        if filter_queryset_by_student_campus(user, this_student).exists()
    ]


# Notifications and history


def _notify(users, *, actor, title, message, url):
    recipients = {
        user.pk: user
        for user in users
        if user is not None and user.is_active and user.pk != actor.pk
    }
    StaffNotification.objects.bulk_create(
        StaffNotification(user=user, title=title, message=message, url=url)
        for user in recipients.values()
    )


def _notify_referrers(case, *, actor, message):
    _notify(
        [
            referral.referred_by
            for referral in case.referrals.filter(
                received_at__isnull=False
            ).select_related("referred_by")
        ],
        actor=actor,
        title="Your guidance referral was updated",
        message=message,
        url=reverse("core:guidance_referrals"),
    )


def _audit(case, *, actor, summary, before="", after=""):
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.GUIDANCE,
        target_type="Student",
        target_id=case.student_id,
        summary=summary,
        before={"status": before} if before else {},
        after={"status": after} if after else {},
        metadata={"case_id": str(case.pk)},
    )


# Referring


def _active_case(student):
    """Return the student's unfinished case. The caller holds the student's lock."""
    return (
        GuidanceCase.objects.select_for_update(of=("self",))
        .filter(student=student)
        .exclude(status=Status.CLOSED)
        .first()
    )


@transaction.atomic
def refer_student(student, *, actor, topic, details):
    if not referable_students(actor).filter(pk=student.pk).exists():
        raise PermissionDenied("You cannot refer this student.")
    Student.all_objects.select_for_update(of=("self",)).get(pk=student.pk)
    case = _active_case(student)
    if case is None:
        case = GuidanceCase.objects.create(student=student)
    elif case.referrals.filter(referred_by=actor, received_at__isnull=True).exists():
        raise ValidationError(
            "You already referred this student. The Counsellor has not read it yet."
        )
    referral = GuidanceReferral.objects.create(
        case=case,
        topic=topic,
        details=details,
        referred_by=actor,
        referred_by_name=_display_name(actor),
    )
    _audit(case, actor=actor, summary="Referred a student to the Counsellor")
    _notify(
        counsellors_for(student),
        actor=actor,
        title="New guidance referral",
        message="A student has been referred to you. Open the case to read more.",
        url=reverse("core:guidance_case_detail", args=[case.pk]),
    )
    return referral


def referrals_by(user):
    """This person's own referrals, each with the status they may see."""
    return GuidanceReferral.objects.filter(referred_by=user).select_related(
        "case__student__class_group"
    )


def describe_referrals(referrals):
    """Add the status and shared outcome a referrer may see to each referral.

    A referral nobody has read yet always says so, even when the student already
    had a case: the referrer must not learn that from its status.
    """
    referrals = list(referrals)
    outcomes = {}
    for note in GuidanceNote.objects.filter(
        case_id__in={referral.case_id for referral in referrals},
        kind=Kind.OUTCOME,
    ).order_by("created_at"):
        outcomes.setdefault(note.case_id, []).append(note)
    for referral in referrals:
        if referral.received_at is None:
            referral.shown_status, referral.shown_label = "new", Status.NEW.label
        elif referral.case.status == Status.CLOSED:
            referral.shown_status, referral.shown_label = "closed", Status.CLOSED.label
        else:
            referral.shown_status = "open"
            referral.shown_label = "With the Counsellor"
        shared = [
            note
            for note in outcomes.get(referral.case_id, [])
            if referral.received_at and note.created_at >= referral.received_at
        ]
        referral.shown_outcome = shared[-1] if shared else None
    return referrals


# The Counsellor's work


def _locked_case(case, actor):
    if not cases_for_counsellor(actor).filter(pk=case.pk).exists():
        raise PermissionDenied("Only the student's Counsellor can do this.")
    return GuidanceCase.objects.select_for_update(of=("self",)).get(pk=case.pk)


def _receive_referrals(case):
    return case.referrals.filter(received_at__isnull=True).update(
        received_at=timezone.now(), updated_at=timezone.now()
    )


def _mark_open(case, actor):
    case.status = Status.OPEN
    case.opened_by = actor
    case.opened_by_name = _display_name(actor)
    case.opened_at = timezone.now()


@transaction.atomic
def open_case(case, *, actor):
    """Start work on a referred student."""
    case = _locked_case(case, actor)
    if case.status != Status.NEW:
        raise ValidationError("This case has already been opened.")
    _mark_open(case, actor)
    case.save()
    _receive_referrals(case)
    _audit(
        case,
        actor=actor,
        summary="Opened a guidance case",
        before=Status.NEW,
        after=Status.OPEN,
    )
    _notify_referrers(
        case, actor=actor, message="The Counsellor has read your referral."
    )
    return case


@transaction.atomic
def start_case(student, *, actor):
    """Open a case nobody referred, or return the one already under way."""
    if not students_for_counsellor(actor).filter(pk=student.pk).exists():
        raise PermissionDenied("You cannot open a case for this student.")
    Student.all_objects.select_for_update(of=("self",)).get(pk=student.pk)
    case = _active_case(student)
    if case is not None:
        return case, False
    case = GuidanceCase(student=student)
    _mark_open(case, actor)
    case.save()
    _audit(case, actor=actor, summary="Opened a guidance case", after=Status.OPEN)
    return case, True


@transaction.atomic
def receive_referrals(case, *, actor):
    """Confirm reading referrals that arrived after the case was opened."""
    case = _locked_case(case, actor)
    if case.status != Status.OPEN:
        raise ValidationError("Open the case first.")
    waiting = list(
        case.referrals.filter(received_at__isnull=True).select_related("referred_by")
    )
    if not waiting:
        return
    _receive_referrals(case)
    _notify(
        [referral.referred_by for referral in waiting],
        actor=actor,
        title="Your guidance referral was updated",
        message="The Counsellor has read your referral.",
        url=reverse("core:guidance_referrals"),
    )


def _add_note(case, *, actor, kind=Kind.NOTE, text="", follow_up_on=None):
    return GuidanceNote.objects.create(
        case=case,
        kind=kind,
        text=text,
        follow_up_on=follow_up_on,
        author=actor,
        author_name=_display_name(actor),
    )


@transaction.atomic
def add_note(case, *, actor, text, follow_up_on=None):
    """Add a private note, and set or clear the next follow-up date."""
    case = _locked_case(case, actor)
    if case.status != Status.OPEN:
        raise ValidationError("Notes can only be added while the case is open.")
    note = _add_note(case, actor=actor, text=text, follow_up_on=follow_up_on)
    case.follow_up_on = follow_up_on
    case.save(update_fields=["follow_up_on", "updated_at"])
    _audit(case, actor=actor, summary="Added a guidance note")
    return note


@transaction.atomic
def close_case(case, *, actor, note="", outcome=""):
    case = _locked_case(case, actor)
    if case.status != Status.OPEN:
        raise ValidationError("Only an open case can be closed.")
    if case.referrals.filter(received_at__isnull=True).exists():
        raise ValidationError("Read the new referral before closing this case.")
    _add_note(case, actor=actor, kind=Kind.CLOSED, text=note)
    if outcome:
        _add_note(case, actor=actor, kind=Kind.OUTCOME, text=outcome)
    case.status = Status.CLOSED
    case.closed_at = timezone.now()
    case.follow_up_on = None
    case.save()
    _audit(
        case,
        actor=actor,
        summary="Closed a guidance case",
        before=Status.OPEN,
        after=Status.CLOSED,
    )
    _notify_referrers(
        case, actor=actor, message="The Counsellor has closed this referral."
    )
    return case


@transaction.atomic
def reopen_case(case, *, actor):
    Student.all_objects.select_for_update(of=("self",)).get(pk=case.student_id)
    case = _locked_case(case, actor)
    if case.status != Status.CLOSED:
        raise ValidationError("Only a closed case can be reopened.")
    if _active_case(case.student) is not None:
        raise ValidationError("This student already has another case under way.")
    case.status = Status.OPEN
    case.closed_at = None
    case.save()
    _add_note(case, actor=actor, kind=Kind.REOPENED)
    _audit(
        case,
        actor=actor,
        summary="Reopened a guidance case",
        before=Status.CLOSED,
        after=Status.OPEN,
    )
    return case


# What the pages show


def due_filter():
    return Q(status=Status.OPEN, follow_up_on__lte=timezone.localdate())


def counsellor_dashboard(user):
    """The Counsellor's own work list, or nothing when welfare is switched off."""
    if not feature_enabled("student_welfare") or not is_counsellor(user):
        return {}
    cases = cases_for_counsellor(user)
    waiting = Q(status=Status.NEW) | Q(
        status=Status.OPEN, referrals__received_at__isnull=True,
        referrals__isnull=False,
    )
    counts = cases.aggregate(
        new=Count("pk", filter=waiting, distinct=True),
        open=Count("pk", filter=Q(status=Status.OPEN), distinct=True),
        due=Count("pk", filter=due_filter(), distinct=True),
    )
    rows = cases.select_related("student__class_group")
    return {
        "guidance_counts": counts,
        "guidance_new_cases": rows.filter(waiting).distinct().order_by("created_at")[:5],
        "guidance_due_cases": rows.filter(due_filter()).order_by("follow_up_on")[:5],
    }


def attendance_summary(student):
    """This year's class register, without saying why a permitted absence was given.

    Exeats and sick-bay visits stay out of guidance cases, so both count simply
    as permitted absences.
    """
    marks = ClassAttendanceRecord.Status
    return ClassAttendanceRecord.objects.filter(
        student=student, attendance__academic_year__is_current=True
    ).aggregate(
        present=Count("pk", filter=Q(status=marks.PRESENT)),
        late=Count("pk", filter=Q(status=marks.LATE)),
        absent=Count("pk", filter=Q(status=marks.ABSENT)),
        permitted=Count(
            "pk",
            filter=Q(status__in=(marks.EXCUSED, marks.ON_EXEAT, marks.INFIRMARY)),
        ),
        total=Count("pk"),
    )
