"""Minimal, tenant-local student information for the teacher workspace.

Return explicit display dictionaries, never unrestricted student/pass objects.
Movement evidence and permission to leave are separate facts.
"""
from collections import defaultdict
import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from core.models import Exeat, ExeatReconciliation, HouseMaster, StaffRole
from core.permissions import (
    can_submit_classroom_conduct,
    filter_queryset_by_student_campus,
)
from core.services.calendar_guard import active_academic_terms, term_for_student
from core.services.occupancy import active_students


def teacher_students(user):
    if not user.is_authenticated or not user.is_active or not (
        user.is_superuser or can_submit_classroom_conduct(user)
    ):
        raise PermissionDenied("Teacher student lookup is not available to this account.")
    # Lookup spans every house, but staff assigned to a campus see only that campus.
    return filter_queryset_by_student_campus(user, active_students())


def _term_start(term):
    return timezone.make_aware(
        datetime.datetime.combine(term.start_date, datetime.time.min),
        timezone.get_current_timezone(),
    )


def validate_lookup_at(at, now=None):
    """Validate that 'at' falls within the last 7 days and is not in the future.

    It must also follow the start of at least one active term. Each student's own
    term is checked in ``lookup_teacher_students``.
    """
    if at is None:
        return None
    if now is None:
        now = timezone.now()
    if isinstance(at, str):
        at_str = at.strip()
        if not at_str:
            return None
        parsed = parse_datetime(at_str)
        if not parsed:
            parsed_date = parse_date(at_str)
            if parsed_date:
                parsed = datetime.datetime.combine(parsed_date, datetime.time.min)
            else:
                raise ValidationError("Enter a valid date and time.")
        at = parsed
    elif isinstance(at, datetime.date) and not isinstance(at, datetime.datetime):
        at = datetime.datetime.combine(at, datetime.time.min)

    if timezone.is_naive(at):
        at = timezone.make_aware(at, timezone.get_current_timezone())

    if at > now:
        raise ValidationError("Future times cannot be checked.")
    if at < now - datetime.timedelta(days=7):
        raise ValidationError("Pass checks are limited to the last 7 days.")

    terms = active_academic_terms()
    if terms and at < min(_term_start(term) for term in terms):
        raise ValidationError("Cannot check a time before the current term started.")
    return at


def _pass_status(exeats, check_time, *, is_historical=False):
    candidates = []
    for exeat in exeats:
        movement = getattr(exeat, "movement", None)
        reconciliation = getattr(exeat, "reconciliation", None)
        if reconciliation and reconciliation.outcome == ExeatReconciliation.Outcome.UNUSED:
            continue
        evidence = reconciliation or movement
        departure = evidence.actual_departure if evidence else None
        returned = evidence.actual_return if evidence else None
        if is_historical:
            if returned and returned <= check_time:
                state, label, priority = "returned", "Return recorded", 4
            elif departure and departure <= check_time:
                overdue = exeat.expected_return <= check_time
                state = "overdue" if overdue else "out"
                label = "Overdue return" if overdue else "Out on exeat"
                priority = 0
            elif exeat.expected_return <= check_time:
                state, label, priority = "unverified", "Movement unverified", 2
            elif exeat.expected_departure <= check_time:
                state, label, priority = "awaiting_exit", "Approved · awaiting exit", 1
            else:
                state, label, priority = "scheduled", "Approved · future departure", 3
        else:
            if returned:
                state, label, priority = "returned", "Return recorded", 4
            elif departure:
                overdue = exeat.expected_return <= check_time
                state = "overdue" if overdue else "out"
                label = "Overdue return" if overdue else "Out on exeat"
                priority = 0
            elif exeat.expected_return <= check_time:
                state, label, priority = "unverified", "Movement unverified", 2
            elif exeat.expected_departure <= check_time:
                state, label, priority = "awaiting_exit", "Approved · awaiting exit", 1
            else:
                state, label, priority = "scheduled", "Approved · future departure", 3
        candidates.append((priority, exeat, {
            "state": state,
            "label": label,
            "category": exeat.get_exeat_type_display(),
            "expected_departure": exeat.expected_departure,
            "expected_return": exeat.expected_return,
            "actual_departure": departure,
            "actual_return": returned,
            "approved_by": exeat.approver_display,
        }))
    if not candidates:
        return {"state": "none", "label": "No pass" if is_historical else "No current pass"}
    # Passes are already newest-first. Never let a future pass hide a recorded exit.
    return min(candidates, key=lambda candidate: candidate[0])[2]


def lookup_teacher_students(user, query, *, include_passes=True, limit=20, at=None):
    queryset = teacher_students(user)
    query = (query or "").strip()
    if len(query) < 2:
        return []
    at_validated = validate_lookup_at(at) if at is not None else None
    housemasters = HouseMaster.objects.filter(
        user__is_active=True, user__profile__role=StaffRole.HOUSEMASTER,
    ).order_by("full_name", "pk")
    students = list(
        queryset.filter(
            Q(full_name__icontains=query) | Q(admission_no__icontains=query) | Q(index_number__icontains=query)
        ).select_related("house", "dormitory", "class_group", "programme")
        .prefetch_related(Prefetch("house__housemasters", queryset=housemasters, to_attr="lookup_housemasters"))
        .order_by("full_name", "pk")[:min(max(limit, 1), 20)]
    )
    passes = defaultdict(list)
    now = timezone.now()
    check_time = at_validated or now
    is_historical = at_validated is not None
    if include_passes and students:
        if is_historical:
            relevant_passes = Exeat.objects.filter(
                student_id__in=[student.pk for student in students],
                status=Exeat.Status.APPROVED,
                expected_departure__lte=check_time,
                expected_return__gte=check_time,
            ).exclude(reconciliation__outcome=ExeatReconciliation.Outcome.UNUSED)
        else:
            # Completed passes are relevant only while their authorization window is
            # current. Keep unresolved movement evidence even after the deadline.
            relevant_passes = Exeat.objects.filter(
                student_id__in=[student.pk for student in students], status=Exeat.Status.APPROVED,
            ).exclude(reconciliation__outcome=ExeatReconciliation.Outcome.UNUSED).filter(
                Q(expected_return__gt=now)
                | Q(movement__actual_return__isnull=True, reconciliation__actual_return__isnull=True)
            )
        for exeat in relevant_passes.select_related(
            "movement", "reconciliation", "approved_by", "approved_by_user"
        ).order_by("-expected_departure", "-created_at", "-pk"):
            passes[exeat.student_id].append(exeat)
    terms = active_academic_terms() if is_historical and include_passes else []
    results = []
    for student in students:
        own_term = term_for_student(student, terms)
        if not include_passes:
            pass_status = {
                "state": "unavailable", "label": "Pass verification unavailable",
            }
        elif own_term and check_time < _term_start(own_term):
            pass_status = {
                "state": "unavailable", "label": "Before this student's term started",
            }
        else:
            pass_status = _pass_status(
                passes[student.pk], check_time, is_historical=is_historical
            )
        staff = student.house.lookup_housemasters if student.house else []
        housemaster = staff[0] if staff else None
        results.append({
            "id": student.pk,
            "full_name": student.full_name,
            "admission_no": student.admission_no,
            "index_number": student.index_number,
            "photo_url": reverse("core:student_photo", args=[student.pk]) if student.photo else "",
            "residency": student.get_residency_display(),
            "house": student.house.name if student.house else "Unassigned",
            "dormitory": student.dormitory.name if student.dormitory else "Unassigned",
            "class_group": student.class_group.name if student.class_group else "Unassigned",
            "programme": student.programme.name if student.programme else "Unassigned",
            "housemaster_name": housemaster.full_name if housemaster else "",
            "housemaster_phone": housemaster.phone_number if housemaster else "",
            "pass_status": pass_status,
        })
    return results
