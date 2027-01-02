"""The reopening-day list of boarders who have not come back (D47).

Who is expected is worked out each time from the student records, so a student
admitted or moved to day after the list was opened is counted correctly.
"""

from collections import Counter

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.models import (
    BASIC_SCHOOL_LEVELS,
    AcademicYear,
    ArrivalCheck,
    ArrivalRecord,
    AuditEvent,
    Exeat,
    SMSConfiguration,
    Student,
)
from core.permissions import filter_queryset_by_student_campus
from core.services.sms import enqueue_not_reported_sms

SMS_OFF_MESSAGE = "SMS is switched off, so no parents were messaged."
NO_OPEN_CHECK_MESSAGE = "No reopening list is open."
OUT_ON_EXEAT = "on_exeat"


def _actor_name(actor):
    return actor.get_full_name() or actor.get_username()


def _audit(actor, check, summary):
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.ARRIVAL_CHECK,
        target_type="ArrivalCheck",
        target_id=check.pk,
        summary=summary,
    )


def expected_boarders(user, house=None):
    """Current SHS and SHTS boarders ``user`` may see, in one house or all."""
    students = Student.objects.filter(
        residency=Student.ResidencyStatus.BOARDING
    ).exclude(class_group__school_level__in=BASIC_SCHOOL_LEVELS)
    if house is not None:
        students = students.filter(house=house)
    return filter_queryset_by_student_campus(user, students)


def open_check():
    return ArrivalCheck.objects.filter(is_open=True).first()


@transaction.atomic
def start_check(actor):
    """Open today's list, or return the one already open."""
    check, created = ArrivalCheck.objects.get_or_create(
        is_open=True,
        defaults={
            "academic_year": AcademicYear.objects.filter(is_current=True).first(),
            "opened_by": actor,
            "opened_by_name": _actor_name(actor),
        },
    )
    if created:
        _audit(actor, check, "Opened the reopening-day list")
    return check, created


@transaction.atomic
def close_check(actor):
    check = ArrivalCheck.objects.select_for_update().filter(is_open=True).first()
    if check is None:
        raise ValidationError(NO_OPEN_CHECK_MESSAGE)
    check.is_open = False
    check.closed_at = timezone.now()
    check.closed_by_name = _actor_name(actor)
    check.save()
    _audit(actor, check, "Closed the reopening-day list")
    return check


def _locked_open_check():
    # Locked so that a tick cannot land on a list that is closing.
    check = ArrivalCheck.objects.select_for_update().filter(is_open=True).first()
    if check is None:
        raise ValidationError(NO_OPEN_CHECK_MESSAGE)
    return check


@transaction.atomic
def mark_arrived(student, actor):
    """Tick one student off. A second tick keeps the first time and name."""
    record, _ = ArrivalRecord.objects.get_or_create(
        arrival_check=_locked_open_check(),
        student=student,
        defaults={"recorded_by": actor, "recorded_by_name": _actor_name(actor)},
    )
    return record


@transaction.atomic
def undo_arrival(student, actor):
    check = _locked_open_check()
    removed, _ = ArrivalRecord.objects.filter(
        arrival_check=check, student=student
    ).delete()
    if removed:
        _audit(actor, check, f"Removed the arrival tick for {student.full_name}")


def away_on_exeat(students):
    """``{student id: expected return}`` for those signed out and not yet due."""
    return dict(
        Exeat.objects.filter(
            student__in=students,
            status=Exeat.Status.APPROVED,
            expected_return__gt=timezone.now(),
            movement__actual_departure__isnull=False,
            movement__actual_return__isnull=True,
        ).values_list("student_id", "expected_return")
    )


def message_missing_parents(user):
    """Text the parents of boarders not yet back. Returns a count per outcome."""
    check = open_check()
    if check is None:
        raise ValidationError(NO_OPEN_CHECK_MESSAGE)
    if not SMSConfiguration.is_enabled():
        raise ValidationError(SMS_OFF_MESSAGE)
    missing = list(
        expected_boarders(user)
        .exclude(arrivals__arrival_check=check)
        .select_related("guardian")
    )
    away = away_on_exeat(missing)
    outcomes = Counter(
        OUT_ON_EXEAT
        if student.pk in away
        else enqueue_not_reported_sms(student, check_id=check.pk)
        for student in missing
    )
    _audit(
        user,
        check,
        f"Messaged parents of students not back: {outcomes['queued']} queued",
    )
    return outcomes
