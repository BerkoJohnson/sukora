"""The "Waiting for you" list at the top of each staff home page (D33).

Each entry counts what the page it opens will list, with the same campus and
house limits, so a count never includes work the person cannot reach.
"""

from dataclasses import dataclass, replace
from typing import Any, Callable

from django.core.exceptions import PermissionDenied
from django.db.models import Count, IntegerField, Q, Value
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicYear,
    AdmissionApplication,
    AssessmentReminder,
    ClassGroup,
    DisputeCase,
    ExeatReview,
    LateReturnIncident,
    MovementConcernReport,
    ParentConversation,
    RollCallCorrection,
    RollCallSession,
    SchoolConfiguration,
    SickBayVisit,
    StaffRole,
    StudentStatusRequest,
    TeacherIncidentReport,
    WhatsAppConversation,
    get_approvable_pending_for_user,
    get_user_profile,
)
from core.permissions import (
    exeats_awaiting_teacher_sign_off,
    filter_queryset_by_campus,
    filter_queryset_by_house,
    filter_queryset_by_roll_call_dormitory,
    filter_queryset_by_student_campus,
    filter_whatsapp_conversations_by_campus,
    resolve_active_workspace,
)
from core.services.headmaster import has_final_say, limit_to_second_approvals
from core.services.mark_approval import waiting_for_approval
from core.services.occupancy import active_boarders
from core.services.teacher_conduct import teacher_incidents_for_user
from core.services.whatsapp import is_whatsapp_available_for_current_tenant
from finance.models import FeeRequest
from tenancy.entitlements import feature_enabled

# Accepted applicants still have to be registered as students.
ADMISSIONS_WAITING = (
    AdmissionApplication.Status.PENDING,
    AdmissionApplication.Status.ACCEPTED,
)
CORRECTIONS_WAITING = (
    RollCallCorrection.Status.PENDING,
    RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
)
DISPUTES_WAITING = (DisputeCase.Status.OPEN, DisputeCase.Status.UNDER_REVIEW)


def count_each(querysets: dict) -> dict:
    """Count several querysets with one database query."""
    counts = dict.fromkeys(querysets, 0)
    keys = list(querysets)
    parts = [
        queryset.model._base_manager.filter(pk__in=queryset.order_by().values("pk"))
        .order_by()
        .annotate(part=Value(number, output_field=IntegerField()))
        .values("part")
        .annotate(total=Count("pk"))
        .values_list("part", "total")
        for number, queryset in enumerate(querysets.values())
    ]
    if parts:
        for number, total in parts[0].union(*parts[1:], all=True):
            counts[keys[number]] = total
    return counts


def missing_bed_q() -> Q:
    """Match boarders who still need a dormitory, room or bed."""
    return Q(dormitory__isnull=True) | Q(room__isnull=True) | Q(bed_number__isnull=True)


def _exeats(user):
    return filter_queryset_by_student_campus(
        user, get_approvable_pending_for_user(user), "student"
    )


def _override_reviews(user):
    return filter_queryset_by_student_campus(
        user,
        limit_to_second_approvals(
            user,
            ExeatReview.objects.filter(status=ExeatReview.Status.PENDING),
            "authorized_by",
        ),
        "exeat__student",
    )


def _transfers(user):
    return filter_queryset_by_student_campus(
        user,
        StudentStatusRequest.objects.filter(status=StudentStatusRequest.Status.PENDING),
        "student",
    )


def _admissions(user):
    return filter_queryset_by_campus(
        user,
        AdmissionApplication.objects.filter(status__in=ADMISSIONS_WAITING),
        "campus_id",
    )


def _fee_requests(user):
    return filter_queryset_by_student_campus(
        user, FeeRequest.objects.filter(status=FeeRequest.Status.PENDING), "student"
    )


def _marks(user):
    year = AcademicYear.objects.order_by("-is_current", "-start_date")[:1]
    return waiting_for_approval(
        user, year, filter_queryset_by_campus(user, ClassGroup.objects.all())
    )


def _teacher_reports(user):
    return teacher_incidents_for_user(user).filter(
        status=TeacherIncidentReport.Status.PENDING
    )


def _late_returns(user):
    status = LateReturnIncident.Status
    return filter_queryset_by_house(
        user,
        LateReturnIncident.objects.filter(status__in=(status.OPEN, status.INVESTIGATING)),
        "student__house_id",
    )


def _public_concerns(user):
    return filter_queryset_by_house(
        user,
        MovementConcernReport.objects.filter(status=MovementConcernReport.Status.OPEN),
        "student__house_id",
    )


def _parent_follow_ups(user, school_wide_roles=()):
    return filter_queryset_by_house(
        user,
        ParentConversation.objects.filter(ParentConversation.follow_up_due_q()),
        "student__house_id",
        school_wide_roles=school_wide_roles,
    )


def _school_parent_follow_ups(user):
    return _parent_follow_ups(user, (StaffRole.ACADEMIC_HEAD,))


def _disputes(user):
    return filter_queryset_by_house(
        user,
        DisputeCase.objects.filter(status__in=DISPUTES_WAITING),
        "student__house_id",
    )


def _corrections(user):
    return filter_queryset_by_roll_call_dormitory(
        user,
        RollCallCorrection.objects.filter(status__in=CORRECTIONS_WAITING),
        "entry__session__dormitory_id",
    )


def _whatsapp_replies(user):
    if not is_whatsapp_available_for_current_tenant():
        return WhatsAppConversation.objects.none()
    return filter_whatsapp_conversations_by_campus(
        user,
        WhatsAppConversation.objects.filter(needs_staff_reply=True, is_resolved=False),
    )


def _students_without_beds(user):
    return filter_queryset_by_student_campus(
        user, active_boarders().filter(missing_bed_q())
    )


def _house_students_without_beds(user):
    return filter_queryset_by_house(
        user, active_boarders().filter(missing_bed_q()), "house_id"
    )


def _open_roll_calls(user):
    return filter_queryset_by_roll_call_dormitory(
        user, RollCallSession.objects.filter(status=RollCallSession.Status.IN_PROGRESS)
    )


def _overdue_reminders(user):
    return AssessmentReminder.objects.filter(
        teacher=get_user_profile(user),
        academic_year__is_current=True,
        is_completed=False,
        due_date__lt=timezone.localdate(),
    )


def _sick_bay_visits(user):
    return filter_queryset_by_student_campus(
        user, SickBayVisit.objects.filter(checked_out_at__isnull=True), "student"
    )


@dataclass(frozen=True)
class _Work:
    find: Callable[[Any], Any]
    one: str
    many: str
    route: str
    suffix: str = ""
    features: tuple = ()


_EXEATS = _Work(
    _exeats, "exeat request to decide", "exeat requests to decide",
    "core:exeat_approvals", features=("exeat_gate",),
)
_OVERRIDES = _Work(
    _override_reviews, "emergency override to review", "emergency overrides to review",
    "core:exeat_review_queue", features=("movement_safety",),
)
_TRANSFERS = _Work(
    _transfers, "transfer or withdrawal", "transfers and withdrawals",
    "core:student_status_requests",
)
_ADMISSIONS = _Work(
    _admissions, "admission to finish", "admissions to finish",
    "core:admissions", "?show=waiting",
)
_FEES = _Work(
    _fee_requests, "fee request to approve", "fee requests to approve",
    "finance:fees_requests",
)
_REPORTS = _Work(
    _teacher_reports, "teacher report to review", "teacher reports to review",
    "core:teacher_incident_list", "?status=pending",
    ("academic_features", "student_welfare"),
)
_LATE_RETURNS = _Work(
    _late_returns, "late return to follow up", "late returns to follow up",
    "core:late_return_incidents", features=("movement_safety",),
)
_CONCERNS = _Work(
    _public_concerns, "public concern to review", "public concerns to review",
    "core:movement_concerns", features=("movement_safety",),
)
_FOLLOW_UPS = _Work(
    _parent_follow_ups, "parent follow-up due", "parent follow-ups due",
    "core:parent_follow_ups",
)
_ACADEMIC_FOLLOW_UPS = replace(_FOLLOW_UPS, find=_school_parent_follow_ups)
_DISPUTES = _Work(
    _disputes, "dispute to settle", "disputes to settle",
    "core:dispute_cases", "?status=waiting", ("movement_safety",),
)
_CORRECTIONS = _Work(
    _corrections, "roll-call correction", "roll-call corrections",
    "core:roll_call_corrections", features=("boarding_management",),
)
_WHATSAPP = _Work(
    _whatsapp_replies, "WhatsApp message to answer", "WhatsApp messages to answer",
    "core:whatsapp_inbox", "?filter=needs_reply",
)
_BEDS = _Work(
    _students_without_beds, "student without a bed", "students without a bed",
    "core:student_registry", "?placement=unplaced", ("boarding_management",),
)
_HOUSE_BEDS = _Work(
    _house_students_without_beds, "student without a bed", "students without a bed",
    "core:house_student_roster", "?placement=unplaced", ("boarding_management",),
)
_ROLL_CALLS = _Work(
    _open_roll_calls, "roll call to finish", "roll calls to finish",
    "core:roll_call_sessions", "?session_status=In+Progress", ("roll_call",),
)
_REMINDERS = _Work(
    _overdue_reminders, "overdue assessment reminder", "overdue assessment reminders",
    "core:teaching_hub", "?tab=reminders", ("academic_features",),
)
_SICK_BAY = _Work(
    _sick_bay_visits, "student in the sick bay", "students in the sick bay",
    "core:sick_bay_visits", "#open-visits", ("student_welfare",),
)


def _marks_work(route):
    return _Work(
        _marks, "set of marks to approve", "sets of marks to approve",
        route, "#marks-to-approve", ("academic_features",),
    )


def _sign_off_work(route, suffix):
    return _Work(
        exeats_awaiting_teacher_sign_off, "exeat to sign off", "exeats to sign off",
        route, suffix, ("exeat_gate",),
    )


_WORK = {
    "admin": (
        _EXEATS, _OVERRIDES, _TRANSFERS, _ADMISSIONS, _FEES,
        _marks_work("core:academic_head_dashboard"), _REPORTS, _LATE_RETURNS,
        _CONCERNS, _DISPUTES, _CORRECTIONS, _FOLLOW_UPS, _WHATSAPP,
    ),
    "domestic_head": (
        _EXEATS, _OVERRIDES, _LATE_RETURNS, _CONCERNS, _DISPUTES, _CORRECTIONS,
        _TRANSFERS, _REPORTS, _FOLLOW_UPS, _WHATSAPP, _BEDS,
    ),
    "academic_head": (
        _marks_work("core:academic_head_dashboard"), _TRANSFERS, _REPORTS,
        _ACADEMIC_FOLLOW_UPS,
    ),
    "hod": (_marks_work("core:hod_dashboard"),),
    "form_master": (
        _sign_off_work("core:form_master_dashboard", "#teacher-sign-offs-title"),
    ),
    "teaching": (_sign_off_work("core:teaching_hub", "?tab=exeats"), _REMINDERS),
    "medical": (_EXEATS, _SICK_BAY),
}
# House staff share the "boarding" workspace, so the role decides.
_BOARDING_WORK = {
    StaffRole.SENIOR_HOUSEMASTER: (
        _EXEATS, _CORRECTIONS, _LATE_RETURNS, _CONCERNS, _DISPUTES, _REPORTS,
        _TRANSFERS, _FOLLOW_UPS, _BEDS,
    ),
    StaffRole.HOUSEMASTER: (
        _EXEATS, _LATE_RETURNS, _CONCERNS, _DISPUTES, _REPORTS, _FOLLOW_UPS,
        _HOUSE_BEDS,
    ),
    StaffRole.HOUSE_TUTOR: (_ROLL_CALLS,),
}


# Work an administrator hands to the Headmaster, once the school has one (D36).
_HEADMASTER_WORK = (_TRANSFERS, _FEES)


def _work_for(user, workspace):
    if workspace == "admin" and not has_final_say(user):
        return tuple(
            work for work in _WORK["admin"] if work not in _HEADMASTER_WORK
        )
    if workspace != "boarding":
        return _WORK.get(workspace, ())
    profile = get_user_profile(user)
    for role, work in _BOARDING_WORK.items():
        if profile and profile.has_role(role):
            return work
    return ()


def waiting_work(request, home=None, *, marks=None):
    """Return the work waiting for this person, or None when there is no list.

    ``home`` names the workspace a page is the home of, so an administrator who
    opens another role's page does not see their own list there. ``marks`` is the
    page's own list of marks to approve, when it has already been read.
    """
    # Read the school's levels once instead of for every kind of work.
    with SchoolConfiguration.hold_levels(SchoolConfiguration.for_levels()):
        return _waiting_items(request, home, marks)


def _waiting_items(request, home, marks):
    workspace = resolve_active_workspace(request)
    kinds = _work_for(request.user, workspace)
    if not kinds or home not in (None, workspace):
        return None
    counts, querysets = {}, {}
    for work in kinds:
        if not all(feature_enabled(key) for key in work.features):
            continue
        try:
            if work.find is _marks:
                counts[work] = len(_marks(request.user) if marks is None else marks)
            else:
                querysets[work] = work.find(request.user)
        except PermissionDenied:
            # No house is recorded yet, and the page itself says so.
            continue
    counts.update(count_each(querysets))
    return [
        {
            "count": counts[work],
            "label": work.one if counts[work] == 1 else work.many,
            "url": reverse(work.route) + work.suffix,
        }
        for work in kinds
        if counts.get(work)
    ]
