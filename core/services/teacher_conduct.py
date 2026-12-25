"""Teacher incident intake and separately authorized leadership decisions."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditEvent,
    DisciplinaryCode,
    DisciplinaryRecord,
    HouseMaster,
    StaffNotification,
    StaffRole,
    Student,
    TeacherIncidentReport,
)
from core.permissions import (
    can_access_campus,
    can_submit_classroom_conduct,
    filter_queryset_by_student_campus,
)
from core.services.calendar_guard import get_active_academic_term
from core.services.occupancy import ACTIVE_ENROLLMENT_STATUSES


def _active_actor(user):
    """Reload account and role; neither stale objects nor legacy HM flags grant access."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_active:
        return None
    return get_user_model().objects.filter(pk=user.pk, is_active=True).select_related(
        "profile"
    ).first()


def _role(actor):
    return getattr(getattr(actor, "profile", None), "role", None)


def _pin_role(user):
    """Make campus checks use the loaded role.

    ``get_user_profile`` would otherwise rewrite it from the legacy HouseMaster flag.
    """
    profile = getattr(user, "profile", None)
    if profile is not None:
        user._cached_user_profile = profile
    return user


def _on_campus(queryset, actor):
    return filter_queryset_by_student_campus(_pin_role(actor), queryset, "student")


def _review_queryset(queryset, actor):
    if actor.is_superuser or _role(actor) in (
        StaffRole.HEADMASTER,
        StaffRole.ADMIN,
        StaffRole.DOMESTIC_HEAD,
        StaffRole.SENIOR_HOUSEMASTER,
        StaffRole.ACADEMIC_HEAD,
    ):
        return _on_campus(queryset, actor)
    if _role(actor) == StaffRole.HOUSEMASTER:
        houses = HouseMaster.objects.filter(user=actor, house__isnull=False).values("house_id")
        return queryset.filter(student__house_id__in=houses)
    return queryset.none()


def teacher_incidents_for_user(user):
    """Teachers see their own reports; leadership roles see their review scope plus own reports."""
    queryset = TeacherIncidentReport.objects.all()
    actor = _active_actor(user)
    if actor is None:
        return queryset.none()
    if actor.is_superuser or _role(actor) in (
        StaffRole.HEADMASTER,
        StaffRole.ADMIN,
        StaffRole.DOMESTIC_HEAD,
        StaffRole.SENIOR_HOUSEMASTER,
        StaffRole.ACADEMIC_HEAD,
    ):
        return queryset.filter(
            Q(pk__in=_on_campus(queryset, actor).values("pk")) | Q(reported_by=actor)
        )
    if _role(actor) == StaffRole.HOUSEMASTER:
        houses = HouseMaster.objects.filter(user=actor, house__isnull=False).values("house_id")
        if can_submit_classroom_conduct(actor):
            return queryset.filter(Q(student__house_id__in=houses) | Q(reported_by=actor))
        return queryset.filter(student__house_id__in=houses)
    if can_submit_classroom_conduct(actor):
        from core.models import ClassGroup, FormMasterAssignment

        profile = getattr(actor, "profile", None)
        own_or_form = Q(reported_by=actor)
        if profile is not None:
            fm_class_ids = set(
                ClassGroup.objects.filter(form_master=profile).values_list("id", flat=True)
            )
            fm_class_ids.update(
                FormMasterAssignment.objects.filter(
                    teacher=profile,
                    is_active=True,
                ).values_list("class_group_id", flat=True)
            )
            if fm_class_ids:
                own_or_form = own_or_form | Q(student__class_group_id__in=fm_class_ids)
        return queryset.filter(own_or_form)
    return queryset.none()


def _notify_pending(report):
    recipients = get_user_model().objects.filter(is_active=True).filter(
        Q(profile__role__in=(StaffRole.SENIOR_HOUSEMASTER, StaffRole.DOMESTIC_HEAD))
        | Q(
            profile__role=StaffRole.HOUSEMASTER,
            housemaster__house_id=report.student.house_id,
            housemaster__house__isnull=False,
        )
    ).select_related("profile").distinct()
    student = report.student
    house_campus_id = student.house.campus_id if student.house_id else None
    # Housemasters are already matched by house; other leaders follow the campus.
    recipients = [
        user
        for user in recipients
        if _role(user) == StaffRole.HOUSEMASTER
        or can_access_campus(
            _pin_role(user), student.campus_id, fallback_campus_id=house_campus_id
        )
    ]
    if not recipients:
        recipients = get_user_model().objects.filter(is_active=True).filter(
            Q(profile__role__in=(StaffRole.HEADMASTER, StaffRole.ADMIN))
            | Q(is_superuser=True)
        ).distinct()
    url = reverse("core:teacher_incident_detail", args=[report.pk])
    StaffNotification.objects.bulk_create([
        StaffNotification(
            user=user,
            kind=StaffNotification.Kind.GENERAL,
            title="Teacher incident needs review",
            message=(f"{report.student.full_name}: {report.offense} ({report.severity}). "
                     "Review the observations and record a decision."),
            url=url,
        )
        for user in recipients
    ])


def _notify_reporter(report):
    if report.reported_by_id:
        StaffNotification.objects.create(
            user_id=report.reported_by_id,
            kind=StaffNotification.Kind.GENERAL,
            title="Teacher incident decision",
            message=(f"{report.student.full_name}: {report.offense} — "
                     f"{report.get_status_display()}. "
                     f"{report.decision_notes or report.action_taken}"),
            url=reverse("core:teacher_incident_detail", args=[report.pk]),
        )


def _record_official_incident(report):
    record = DisciplinaryRecord(
        student=report.student,
        academic_term=report.academic_term,
        offense=report.offense,
        severity=report.severity,
        description=report.description,
        action_taken=report.action_taken,
        logged_by_user_id=report.reported_by_id,
        logged_by_name_snapshot=report.reported_by_name_snapshot,
        logged_by_role_snapshot=report.reported_by_role_snapshot,
    )
    # This is the outcome of an already term-bound report, not new intake.
    # Validate fields/constraints but do not rerun save()/clean()'s active-term
    # intake guard: leadership may decide the report after that term has closed.
    # Attribution is copied explicitly so later role/name changes cannot restamp it.
    record.clean_fields()
    record.validate_unique()
    record.validate_constraints()
    DisciplinaryRecord.objects.bulk_create([record])
    report.disciplinary_record = record


def _audit(report, *, actor, before=None):
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.CONDUCT,
        target_type="TeacherIncidentReport",
        target_id=report.pk,
        summary=f"Teacher incident: {report.offense} — {report.get_status_display()}",
        before=before,
        after={
            "status": report.status,
            "student_id": str(report.student_id),
            "academic_term_id": str(report.academic_term_id),
            "severity": report.severity,
            "reported_by_id": str(report.reported_by_id or ""),
            "reviewed_by_id": str(report.reviewed_by_id or ""),
            "reviewed_by_role_snapshot": report.reviewed_by_role_snapshot,
            "disciplinary_record_id": str(report.disciplinary_record_id or ""),
            "decision_notes": report.decision_notes,
            "action_taken": report.action_taken,
        },
    )


@transaction.atomic
def submit_teacher_incident(*, actor, student, code, description, immediate_action=""):
    from tenancy.entitlements import feature_enabled

    if not feature_enabled("student_welfare"):
        raise PermissionDenied("Student welfare is not enabled for this school.")
    actor = _active_actor(actor)
    if actor is None or not can_submit_classroom_conduct(actor):
        raise PermissionDenied("Only active teaching staff may submit teacher incident reports.")
    student = Student.all_objects.select_for_update().filter(
        pk=getattr(student, "pk", None), status__in=ACTIVE_ENROLLMENT_STATUSES,
    ).first()
    if student is None:
        raise ValidationError({"student": "Choose an active student."})
    code = DisciplinaryCode.objects.select_for_update().filter(
        pk=getattr(code, "pk", None), is_active=True,
    ).first()
    if code is None:
        raise ValidationError({"code": "Choose an active conduct category."})
    description = (description or "").strip()
    if not description:
        raise ValidationError({"description": "Describe the observed incident."})
    report = TeacherIncidentReport(
        student=student,
        academic_term=get_active_academic_term(student),
        code=code,
        offense=code.name,
        severity=code.severity,
        description=description,
        immediate_action=(immediate_action or "").strip(),
        reported_by=actor,
        reported_by_role_snapshot=_role(actor),
        action_taken=(code.default_action or "").strip()
        if code.severity == DisciplinaryCode.Severity.MINOR else "",
    )
    report.save()
    if report.severity == DisciplinaryCode.Severity.MINOR and report.action_taken:
        _record_official_incident(report)
        report.status = TeacherIncidentReport.Status.RECORDED
        report.save()
        _notify_reporter(report)
    else:
        _notify_pending(report)
    _audit(report, actor=actor)
    return report


@transaction.atomic
def review_teacher_incident(report, *, actor, decision, decision_notes, action_taken=""):
    from tenancy.entitlements import feature_enabled

    if not feature_enabled("student_welfare"):
        raise PermissionDenied("Student welfare is not enabled for this school.")
    actor = _active_actor(actor)
    if actor is None:
        raise PermissionDenied("An active leadership account is required.")
    locked = TeacherIncidentReport.objects.select_for_update().get(pk=report.pk)
    if locked.reported_by_id == actor.pk or not _review_queryset(
        TeacherIncidentReport.objects.filter(pk=locked.pk), actor
    ).exists():
        raise PermissionDenied("Only independent leadership in this house may review the report.")
    if locked.status != TeacherIncidentReport.Status.PENDING:
        raise ValidationError("This report has already been finalized.")
    if decision not in (TeacherIncidentReport.Status.RECORDED, TeacherIncidentReport.Status.DISMISSED):
        raise ValidationError({"decision": "Choose recorded or dismissed."})
    decision_notes = (decision_notes or "").strip()
    if not decision_notes:
        raise ValidationError({"decision_notes": "Record the reasoning for the decision."})
    action_taken = (action_taken or "").strip()
    if decision == TeacherIncidentReport.Status.RECORDED and not action_taken:
        raise ValidationError({"action_taken": "Record the disciplinary action taken."})
    locked.decision_notes = decision_notes
    locked.action_taken = action_taken if decision == TeacherIncidentReport.Status.RECORDED else ""
    locked.reviewed_by = actor
    locked.reviewed_by_role_snapshot = _role(actor) or ("SUPERUSER" if actor.is_superuser else "")
    locked.reviewed_at = timezone.now()
    locked.status = decision
    if decision == TeacherIncidentReport.Status.RECORDED:
        _record_official_incident(locked)
    locked.save()
    _notify_reporter(locked)
    _audit(locked, actor=actor, before={"status": TeacherIncidentReport.Status.PENDING})
    return locked
