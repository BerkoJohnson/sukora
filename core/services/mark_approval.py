"""Results are final only after a second person approves them (D26).

A subject teacher submits a gradebook, and an approver approves or returns it.
Approved gradebooks are locked. Reopening one needs a reason.
"""

from __future__ import annotations

from typing import Any, Iterable, List, Tuple

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Assessment,
    AuditEvent,
    ClassWorkMark,
    ExamMark,
    StaffNotification,
    StaffRole,
    TeacherClassification,
    get_user_profile,
)
from core.permissions import (
    can_access_class_group,
    can_lock_subject_assessment,
    is_academic_head_or_admin,
)
from core.services.subject_choices import students_taking
from core.services.teaching_learning import recalculate_total_assessments

REASON_LENGTH = 255
NAMES_SHOWN = 5


def _teaches(user: Any, assessment: Assessment) -> bool:
    profile = get_user_profile(user)
    return bool(profile) and TeacherClassification.objects.filter(
        academic_year=assessment.academic_year_id,
        class_group=assessment.class_group_id,
        subject=assessment.subject_id,
        teacher=profile,
    ).exists()


def can_submit(user: Any, assessment: Assessment) -> bool:
    """The subject teacher, or academic leadership when the teacher cannot."""
    return is_academic_head_or_admin(user) or _teaches(user, assessment)


def can_approve(user: Any, assessment: Assessment) -> bool:
    """An approver who neither teaches the subject nor submitted the marks."""
    return (
        can_lock_subject_assessment(user, assessment.subject)
        and assessment.submitted_by_id != user.pk
        and not _teaches(user, assessment)
    )


def missing_marks(assessment: Assessment) -> List[Tuple[str, str]]:
    """Each (student, exercise) that still has no score, Absent or Excused."""
    students = list(
        students_taking(
            assessment.class_group, assessment.subject, assessment.academic_year
        )
    )
    columns = []
    if assessment.classwork_percentage:
        for classwork in assessment.classworks.order_by("date_conducted", "created_at"):
            columns.append(
                (classwork.title, ClassWorkMark.objects.filter(classwork=classwork))
            )
    if assessment.exam_percentage:
        exam = getattr(assessment, "examination", None)
        columns.append(
            (
                exam.title if exam else "Examination",
                ExamMark.objects.filter(examination=exam) if exam else ExamMark.objects.none(),
            )
        )
    missing = []
    for title, marks in columns:
        marked = set(marks.values_list("student_id", flat=True))
        missing += [(s.full_name, title) for s in students if s.pk not in marked]
    return missing


def _require_complete(assessment: Assessment) -> None:
    if assessment.classwork_percentage and not assessment.classworks.exists():
        raise ValidationError(
            f"Classwork counts for {assessment.classwork_percentage}% but there is no "
            "exercise. Add one, or set classwork to 0%."
        )
    missing = missing_marks(assessment)
    if missing:
        shown = ", ".join(f"{name} ({title})" for name, title in missing[:NAMES_SHOWN])
        more = len(missing) - NAMES_SHOWN
        raise ValidationError(
            "Every student needs a score, Absent or Excused first. Missing: "
            f"{shown}{f' and {more} more' if more > 0 else ''}."
        )


def _locked(assessment: Assessment) -> Assessment:
    return Assessment.objects.select_for_update().get(pk=assessment.pk)


def _reason(text: str) -> str:
    reason = " ".join((text or "").split())
    if not reason:
        raise ValidationError("Give a reason.")
    if len(reason) > REASON_LENGTH:
        raise ValidationError(f"Keep the reason under {REASON_LENGTH} characters.")
    return reason


def _name(assessment: Assessment) -> str:
    return f"{assessment.class_group.name} {assessment.subject.name}"


def _record_step(
    assessment: Assessment, actor: Any, step: str, before: str, reason: str = ""
) -> None:
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.ADMIN_EDIT,
        target_type="Assessment",
        target_id=assessment.pk,
        summary=f"Marks {step.lower()}: {_name(assessment)}",
        before={"state": before},
        after={"state": assessment.approval_state},
        metadata={"step": step, "reason": reason},
    )


def _notify(users: Iterable[Any], assessment: Assessment, title: str, message: str):
    link = reverse(
        "core:subject_assessment",
        args=[assessment.class_group_id, assessment.subject_id],
    )
    StaffNotification.objects.bulk_create(
        StaffNotification(
            user=user,
            kind=StaffNotification.Kind.ASSESSMENT_REMINDER,
            title=title[:150],
            message=message,
            url=f"{link}?year={assessment.academic_year_id}",
        )
        for user in users
    )


def _approvers(assessment: Assessment) -> List[Any]:
    """The Head of Department if they may approve, otherwise the Academic Heads."""
    users = get_user_model().objects.filter(is_active=True)
    department = assessment.subject.department
    head = department.head if department else None
    heads = users.filter(pk=head.user_id) if head else users.none()
    for candidates in (heads, users.filter(profile__role=StaffRole.ACADEMIC_HEAD)):
        found = [
            user
            for user in candidates
            if can_approve(user, assessment)
            and can_access_class_group(
                user, assessment.class_group, academic_year=assessment.academic_year
            )
        ]
        if found:
            return found
    return []


def _notify_teachers(assessment: Assessment, actor: Any, title: str, message: str):
    users = get_user_model().objects.filter(
        Q(
            profile__teaching_classifications__academic_year=assessment.academic_year_id,
            profile__teaching_classifications__class_group=assessment.class_group_id,
            profile__teaching_classifications__subject=assessment.subject_id,
        )
        | Q(pk=assessment.submitted_by_id),
        is_active=True,
    ).exclude(pk=actor.pk)
    _notify(users.distinct(), assessment, title, message)


@transaction.atomic
def submit_marks(assessment: Assessment, actor: Any) -> Assessment:
    """Send a complete gradebook to the approver and close it to changes."""
    assessment = _locked(assessment)
    if not can_submit(actor, assessment):
        raise PermissionDenied(
            "Only the subject teacher or academic leadership may submit these marks."
        )
    assessment.require_open()
    if not students_taking(
        assessment.class_group, assessment.subject, assessment.academic_year
    ).exists():
        raise ValidationError("No enrolled students take this subject.")
    _require_complete(assessment)
    before = assessment.approval_state
    recalculate_total_assessments(assessment)
    assessment.submitted_at = timezone.now()
    assessment.submitted_by = actor
    assessment.return_reason = ""
    assessment.save()
    _record_step(assessment, actor, "Submitted", before)
    _notify(
        _approvers(assessment),
        assessment,
        f"Marks to approve: {_name(assessment)}",
        f"{actor.get_full_name() or actor.username} submitted {_name(assessment)} marks "
        "for approval.",
    )
    return assessment


def _require_approver(assessment: Assessment, actor: Any) -> None:
    if not can_lock_subject_assessment(actor, assessment.subject):
        raise PermissionDenied(
            "Only the Head of Department, Academic Head or an administrator may do this."
        )
    if not can_approve(actor, assessment):
        raise PermissionDenied(
            "You teach this subject or submitted these marks, so someone else must "
            "approve them."
        )


@transaction.atomic
def approve_marks(assessment: Assessment, actor: Any) -> Assessment:
    """Make submitted results final and lock the gradebook."""
    assessment = _locked(assessment)
    _require_approver(assessment, actor)
    if assessment.is_locked:
        return assessment
    if not assessment.submitted_at:
        raise ValidationError("These marks have not been submitted for approval.")
    # Students may have joined or left the class since the marks were submitted.
    _require_complete(assessment)
    recalculate_total_assessments(assessment)
    before = assessment.approval_state
    assessment.is_locked = True
    assessment.approved_at = timezone.now()
    assessment.approved_by = actor
    assessment.save()
    _record_step(assessment, actor, "Approved", before)
    _notify_teachers(
        assessment,
        actor,
        f"Marks approved: {_name(assessment)}",
        f"Your {_name(assessment)} marks were approved.",
    )
    return assessment


@transaction.atomic
def return_marks(assessment: Assessment, actor: Any, reason: str) -> Assessment:
    """Give submitted or approved marks back to the teacher, saying why."""
    assessment = _locked(assessment)
    _require_approver(assessment, actor)
    if not assessment.is_locked and not assessment.submitted_at:
        raise ValidationError("The teacher already has these marks.")
    reason = _reason(reason)
    before = assessment.approval_state
    step = "Reopened" if assessment.is_locked else "Returned"
    _notify_teachers(
        assessment,
        actor,
        f"Marks {step.lower()}: {_name(assessment)}",
        f"Your {_name(assessment)} marks were {step.lower()}. Reason: {reason}",
    )
    assessment.is_locked = False
    assessment.submitted_at = assessment.submitted_by = None
    assessment.approved_at = assessment.approved_by = None
    assessment.return_reason = reason
    assessment.needs_approval = True
    assessment.save()
    _record_step(assessment, actor, step, before, reason)
    return assessment


def approval_steps(assessment: Assessment):
    """Every submission, approval and return, latest first."""
    return AuditEvent.objects.filter(
        target_type="Assessment", target_id=str(assessment.pk)
    ).select_related("actor")


def waiting_for_approval(user: Any, academic_year: Any, class_groups: Any) -> List[Assessment]:
    """Submitted gradebooks in ``class_groups`` that ``user`` may approve."""
    if academic_year is None:
        return []
    waiting = (
        Assessment.objects.filter(
            academic_year=academic_year,
            class_group__in=class_groups,
            submitted_at__isnull=False,
            is_locked=False,
        )
        .select_related("class_group", "subject", "submitted_by", "academic_term")
        .order_by("submitted_at")
    )
    return [assessment for assessment in waiting if can_approve(user, assessment)]
