"""Students leaving the school and coming back.

Staff record a request, and the Headmaster finalises it. A student's status
becomes Transferred or Withdrawn, or returns to Enrolled, only through here, so
every change keeps its date, reason and people.
"""

import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.models import (
    BASIC_SCHOOL_LEVELS,
    AuditEvent,
    DisputeCase,
    Exeat,
    FormMasterAssignment,
    HouseMaster,
    LateReturnIncident,
    RollCallAbsenceFollowUp,
    SickBayVisit,
    StaffNotification,
    Student,
    StudentStatusRequest,
    UserProfile,
)
from core.services.headmaster import final_approver_role

Kind = StudentStatusRequest.Kind
Status = StudentStatusRequest.Status

EXIT_STATUS = {
    Kind.TRANSFER_OUT: Student.EnrollmentStatus.TRANSFERRED,
    Kind.WITHDRAWAL: Student.EnrollmentStatus.WITHDRAWN,
}


def _display_name(user):
    return user.get_full_name() or user.get_username()


def allowed_kinds(student):
    """Return the request kinds that make sense for the student's status."""
    if student.status in Student.LEAVER_STATUSES:
        return (Kind.READMISSION,)
    if student.has_left:
        return ()
    return (Kind.TRANSFER_OUT, Kind.WITHDRAWAL)


def exit_blockers(student):
    """List what must be settled before the student can be recorded as gone."""
    blockers = []
    if Exeat.objects.filter(student=student, status=Exeat.Status.PENDING).exists():
        blockers.append(
            "An exeat request is waiting for a decision. Reject or cancel it first."
        )
    active_exeat = (
        Exeat.objects.filter(student=student, is_active=True)
        .select_related("movement", "reconciliation")
        .first()
    )
    if active_exeat is not None:
        movement = getattr(active_exeat, "movement", None)
        is_out = bool(movement and movement.actual_departure) or hasattr(
            active_exeat, "reconciliation"
        )
        blockers.append(
            f"The student is out on exeat {active_exeat.exeat_number}. "
            "Record the return first."
            if is_out
            else f"Exeat {active_exeat.exeat_number} is approved but not used. "
            "Cancel it, or reconcile it as unused, first."
        )
    if SickBayVisit.objects.filter(
        student=student, checked_out_at__isnull=True
    ).exists():
        blockers.append("The student is in the sick bay. Check them out first.")
    return blockers


def exit_warnings(student):
    """List open matters that do not stop the student from leaving."""
    warnings = []
    for count, singular, plural in (
        (
            LateReturnIncident.objects.filter(
                student=student,
                status__in=(
                    LateReturnIncident.Status.OPEN,
                    LateReturnIncident.Status.INVESTIGATING,
                ),
            ).count(),
            "late-return case is",
            "late-return cases are",
        ),
        (
            DisputeCase.objects.filter(
                student=student,
                status__in=(DisputeCase.Status.OPEN, DisputeCase.Status.UNDER_REVIEW),
            ).count(),
            "dispute is",
            "disputes are",
        ),
        (
            RollCallAbsenceFollowUp.objects.filter(
                entry__student=student,
                status=RollCallAbsenceFollowUp.Status.PENDING,
            ).count(),
            "roll-call absence review is",
            "roll-call absence reviews are",
        ),
    ):
        if count:
            warnings.append(f"{count} {singular if count == 1 else plural} still open.")

    # Imported here because finance is built on core.
    from finance.services import account_for

    account = account_for(student)
    if account.owing:
        warnings.append(f"School fees of GH₵{account.owing:,.2f} are unpaid.")
    if account.credit:
        warnings.append(
            f"GH₵{account.credit:,.2f} is held on the student's fees account."
        )
    return warnings


def _placement(student):
    """Describe the student's class and housing in words that will not change."""
    names = {
        "class_group": student.class_group,
        "programme": student.programme,
        "house": student.house,
        "dormitory": student.dormitory,
        "room": student.room,
    }
    placement = {key: value.name for key, value in names.items() if value}
    placement["residency"] = student.residency
    if student.bed_number:
        placement["bed_number"] = student.bed_number
    return placement


def _check_effective_date(student, effective_on):
    latest = (
        student.status_requests.filter(status=Status.COMPLETED)
        .order_by("-effective_on")
        .values_list("effective_on", flat=True)
        .first()
    )
    if latest and effective_on < latest:
        raise ValidationError(
            {
                "effective_on": (
                    "This date is before the student's last recorded change on "
                    f"{latest:%d %b %Y}."
                )
            }
        )


def _notify(users, *, actor, title, message, url):
    recipients = {
        user.pk: user
        for user in users
        if user is not None and user.is_active and user.pk != actor.pk
    }
    StaffNotification.objects.bulk_create(
        [
            StaffNotification(
                user=user,
                kind=StaffNotification.Kind.GENERAL,
                title=title,
                message=message,
                url=url,
            )
            for user in recipients.values()
        ]
    )


def _audit(status_request, *, actor, summary, before, after, **metadata):
    # The reason and notes stay on the request itself; the audit log is read
    # more widely.
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.STUDENT_STATUS,
        target_type="Student",
        target_id=status_request.student_id,
        summary=summary,
        before=before,
        after=after,
        metadata={
            "request_id": str(status_request.pk),
            "kind": status_request.kind,
            "effective_on": status_request.effective_on.isoformat(),
            **metadata,
        },
    )


@transaction.atomic
def open_status_request(
    student,
    *,
    kind,
    reason,
    effective_on,
    actor,
    details="",
    destination_school="",
):
    """Record a request for an administrator to finalise."""
    student = Student.all_objects.select_for_update().get(pk=student.pk)
    if kind not in allowed_kinds(student):
        raise ValidationError(
            f"This request does not apply to a student who is "
            f"{student.get_status_display()}."
        )
    if student.status_requests.filter(status=Status.PENDING).exists():
        raise ValidationError(
            "This student already has a request waiting for approval."
        )
    destination_school = (destination_school or "").strip()
    if kind == Kind.TRANSFER_OUT and not destination_school:
        raise ValidationError(
            {"destination_school": "Enter the school the student is moving to."}
        )
    _check_effective_date(student, effective_on)

    status_request = StudentStatusRequest.objects.create(
        student=student,
        kind=kind,
        reason=reason,
        details=(details or "").strip(),
        effective_on=effective_on,
        destination_school=destination_school if kind == Kind.TRANSFER_OUT else "",
        requested_by=actor,
        requested_by_name=_display_name(actor),
    )
    label = status_request.get_kind_display()
    _audit(
        status_request,
        actor=actor,
        summary=f"{label} requested for {student.full_name}.",
        before={"status": student.status},
        after={"request_status": Status.PENDING},
    )
    _notify(
        [
            profile.user
            for profile in UserProfile.objects.filter(
                role=final_approver_role()
            ).select_related("user")
        ],
        actor=actor,
        title=f"{label} to finalise",
        message=(
            f"{student.full_name} ({student.admission_no}), "
            f"effective {effective_on:%d %b %Y}."
        ),
        url=reverse("core:student_status_request_detail", args=[status_request.pk]),
    )
    return status_request


def _lock(status_request):
    """Lock the student, then the request, in the order requests are opened."""
    student = Student.all_objects.select_for_update().get(
        pk=status_request.student_id
    )
    status_request = StudentStatusRequest.objects.select_for_update().get(
        pk=status_request.pk
    )
    if status_request.status != Status.PENDING:
        raise ValidationError("This request has already been dealt with.")
    status_request.student = student
    return status_request, student


def _close(status_request, *, status, actor, note):
    status_request.status = status
    status_request.decided_by = actor
    status_request.decided_by_name = _display_name(actor)
    status_request.decided_at = timezone.now()
    status_request.decision_note = (note or "").strip()
    status_request.self_decided = (
        status == Status.COMPLETED and status_request.requested_by_id == actor.pk
    )
    status_request.save()


def _assert_date_reached(status_request):
    if status_request.effective_on > timezone.localdate():
        raise ValidationError(
            "This request can be finalised on or after "
            f"{status_request.effective_on:%d %b %Y}."
        )


def _responsible_staff(student):
    """Return the housemasters and form master who look after the student."""
    users = []
    if student.house_id:
        users.extend(
            master.user
            for master in HouseMaster.objects.filter(
                house_id=student.house_id, user__isnull=False
            ).select_related("user")
        )
    if student.class_group_id:
        users.extend(
            assignment.teacher.user
            for assignment in FormMasterAssignment.objects.filter(
                class_group_id=student.class_group_id,
                academic_year__is_current=True,
                is_active=True,
            ).select_related("teacher__user")
        )
    return users


def _finish(status_request, student, *, previous_status, actor, note):
    status_request.previous_status = previous_status
    status_request.placement = _placement(student)
    _close(status_request, status=Status.COMPLETED, actor=actor, note=note)
    label = status_request.get_kind_display()
    _audit(
        status_request,
        actor=actor,
        summary=f"{label} completed for {student.full_name}.",
        before={"status": previous_status},
        after={"status": student.status, "placement": status_request.placement},
        self_decided=status_request.self_decided,
    )
    _notify(
        _responsible_staff(student),
        actor=actor,
        title=f"{label}: {student.full_name}",
        message=(
            f"{student.full_name} ({student.admission_no}) is now "
            f"{student.get_status_display()}, effective "
            f"{status_request.effective_on:%d %b %Y}."
        ),
        url=reverse("core:student_record", args=[student.pk]),
    )
    return status_request


@transaction.atomic
def finalise_exit(status_request, *, actor, note=""):
    """Mark the student as gone. Their class, bed and history stay on record.

    An inactive student no longer occupies a bed or counts as enrolled, so the
    placement does not need to be cleared.
    """
    status_request, student = _lock(status_request)
    if status_request.is_readmission:
        raise ValidationError("Choose the student's class to complete a re-admission.")
    if status_request.kind not in allowed_kinds(student):
        raise ValidationError(
            f"This student is already {student.get_status_display()}."
        )
    _assert_date_reached(status_request)
    # The gate and the approval pages lock the same rows, so a pass cannot be
    # approved or used between this check and the save below.
    list(
        Exeat.objects.select_for_update(of=("self",)).filter(
            Q(is_active=True) | Q(status=Exeat.Status.PENDING), student=student
        )
    )
    blockers = exit_blockers(student)
    if blockers:
        raise ValidationError(blockers)

    previous_status = student.status
    student.status = EXIT_STATUS[status_request.kind]
    # A card printed before the student left must not work again if they return.
    student.public_token = uuid.uuid4()
    student.save()
    return _finish(
        status_request,
        student,
        previous_status=previous_status,
        actor=actor,
        note=note,
    )


@transaction.atomic
def finalise_readmission(
    status_request,
    *,
    actor,
    class_group,
    residency,
    dormitory=None,
    room=None,
    bed_number=None,
    note="",
):
    """Enrol a former student again on the same record.

    ``Student.save`` applies the same class, bed, capacity and enrolment-limit
    rules as a new registration.
    """
    status_request, student = _lock(status_request)
    if not status_request.is_readmission:
        raise ValidationError("This request is not a re-admission.")
    if status_request.kind not in allowed_kinds(student):
        raise ValidationError(
            f"This student is already {student.get_status_display()}."
        )
    _assert_date_reached(status_request)

    previous_status = student.status
    student.status = Student.EnrollmentStatus.ENROLLED
    student.class_group = class_group
    if class_group.programme_id:
        student.programme = class_group.programme
    elif student.school_level in BASIC_SCHOOL_LEVELS:
        student.programme = None

    student.residency = residency
    if residency == Student.ResidencyStatus.BOARDING:
        student.dormitory = dormitory
        student.house = dormitory.house if dormitory else None
        student.room = room
        student.bed_number = bed_number
    else:
        student.dormitory = None
        student.room = None
        student.bed_number = None

    house_campus = student.house.campus if student.house_id else None
    student.campus = (
        class_group.campus
        or (house_campus if student.dormitory_id else None)
        or student.campus
    )
    if (
        residency == Student.ResidencyStatus.DAY
        and house_campus
        and student.campus_id != house_campus.pk
    ):
        student.house = None

    # Left over from before the student went; saving works it out again.
    student.expected_completion_year = None
    student.public_token = uuid.uuid4()
    ttl_days = getattr(settings, "STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS", 180)
    student.public_token_expires_at = (
        timezone.now() + timedelta(days=ttl_days) if ttl_days > 0 else None
    )
    student.save()
    return _finish(
        status_request,
        student,
        previous_status=previous_status,
        actor=actor,
        note=note,
    )


@transaction.atomic
def reject_status_request(status_request, *, actor, note):
    """Turn a request down, leaving the student as they are."""
    if not (note or "").strip():
        raise ValidationError("Give a reason for rejecting this request.")
    status_request, student = _lock(status_request)
    _close(status_request, status=Status.REJECTED, actor=actor, note=note)
    label = status_request.get_kind_display()
    _audit(
        status_request,
        actor=actor,
        summary=f"{label} rejected for {student.full_name}.",
        before={"request_status": Status.PENDING},
        after={"request_status": Status.REJECTED},
    )
    _notify(
        [status_request.requested_by],
        actor=actor,
        title=f"{label} rejected",
        message=f"The request for {student.full_name} was rejected.",
        url=reverse("core:student_status_request_detail", args=[status_request.pk]),
    )
    return status_request


@transaction.atomic
def cancel_status_request(status_request, *, actor):
    """Withdraw a request that is no longer needed."""
    status_request, student = _lock(status_request)
    _close(status_request, status=Status.CANCELLED, actor=actor, note="")
    _audit(
        status_request,
        actor=actor,
        summary=(
            f"{status_request.get_kind_display()} request cancelled for "
            f"{student.full_name}."
        ),
        before={"request_status": Status.PENDING},
        after={"request_status": Status.CANCELLED},
    )
    return status_request
