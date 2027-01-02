import csv
import hmac
import json
import logging
import mimetypes
import re
import uuid
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.views.decorators.http import (
    require_GET,
    require_POST,
    require_http_methods,
)
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import (
    BooleanField,
    Count,
    F,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.core import signing
from django.contrib.auth.decorators import login_required
from django.contrib.auth import views as auth_views
from django.views.decorators.csrf import ensure_csrf_cookie
from django.contrib.auth import logout
from django.contrib import messages

logger = logging.getLogger(__name__)


@require_GET
def healthz_view(request):
    """Report readiness only after the configured PostgreSQL connection works."""
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '2s'")
                cursor.execute("SELECT 1")
                cursor.fetchone()
    except DatabaseError:
        logger.exception("Readiness check could not reach PostgreSQL")
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.utils.http import url_has_allowed_host_and_scheme
from tenancy.entitlements import (
    feature_enabled,
    feature_fits_school_level,
    feature_unavailable_message,
    school_level_required,
    tenant_feature_required,
)
from .models import (
    AdmissionApplication,
    AdmissionApplicationDocument,
    AdmissionDocumentRequirement,
    Student,
    StudentStatusRequest,
    Exeat,
    ExeatCategory,
    GateDutyAssignment,
    ExeatConfirmation,
    ExeatMovement,
    ExeatReconciliation,
    SMSConfiguration,
    SMSDelivery,
    SMSOptOut,
    WhatsAppConfiguration,
    WhatsAppConversation,
    WhatsAppDelivery,
    WhatsAppHelpTopic,
    WhatsAppMessage,
    GroupSMSCampaign,
    GateVisitorLog,
    Guardian,
    House,
    Dormitory,
    DormitoryRoom,
    AcademicPeriod,
    Programme,
    ClassGroup,
    DisciplinaryRecord,
    DisciplinaryCode,
    TeacherIncidentReport,
    AcademicYear,
    AcademicTerm,
    HouseMaster,
    StaffRole,
    UserProfile,
    get_user_profile,
    get_approvable_pending_for_user,
    senior_housemasters_for,
    get_exeat_queue_stats,
    RollCallSession,
    RollCallEntry,
    RollCallAbsenceFollowUp,
    RollCallNotification,
    RollCallCorrection,
    SickBayVisit,
    BASIC_SCHOOL_LEVELS,
    SECONDARY_ONLY_ROLES,
    SECONDARY_SCHOOL_LEVELS,
    SchoolConfiguration,
    SchoolLevel,
    Campus,
    STUDENT_ID_LAYOUT_CHOICES,
    ConfigurationAuditLog,
    StudentIDExport,
    MovementConcernReport,
    DORMITORY_GENDER_BY_STUDENT_GENDER,
    DormitoryCapacityException,
    ExeatReview,
    GateDutyAssignment,
    LateReturnIncident,
    OperationalSettings,
    StaffNotification,
    DataExportLog,
    AuditEvent,
    Department,
    DisputeCase,
    ScheduledReportEmail,
)
from .forms import (
    AdmissionApplicationForm,
    AdmissionDecisionForm,
    AdmissionDocumentRequirementForm,
    AdmissionNumberForm,
    ExeatCreateForm,
    ExeatApprovalForm,
    ExeatReconciliationForm,
    ExeatRescheduleForm,
    EmergencyOverrideForm,
    ExeatReviewDecisionForm,
    GateDutyAssignmentForm,
    LateReturnIncidentResolutionForm,
    RollCallCorrectionRequestForm,
    SickBayVisitForm,
    DormitoryCapacityExceptionForm,
    OperationalSettingsForm,
    SchoolIdentityForm,
    CampusForm,
    ExeatCategoryForm,
    AcademicYearForm,
    AcademicTermForm,
    AcademicPeriodForm,
    ProgrammeForm,
    DepartmentForm,
    HouseForm,
    DormitoryForm,
    DormitoryRoomForm,
    ClassGroupForm,
    StaffAccountForm,
    RollCallStaffAssignmentForm,
    DisputeCaseForm,
    DisputeDecisionForm,
    GroupSMSForm,
    EmergencySMSForm,
    SMSOptOutForm,
    ScheduledReportEmailForm,
    WhatsAppHelpTopicForm,
    WhatsAppStaffReplyForm,
    WhatsAppWelcomeForm,
    DisciplinaryRecordForm,
    DisciplinaryCodeForm,
    ReportFilterForm,
    REPORTS_WITH_STUDENT_SCOPE,
    StudentScopeFilterForm,
    report_uses_period_filters,
    StudentRegistrationForm,
    HouseBoardingAssignmentForm,
    BulkRoomAssignmentForm,
    StudentPromotionForm,
    StudentRosterUploadForm,
    available_dormitory_rooms,
    MovementConcernReportForm,
)
from .services.student_completeness import (
    student_information_completeness_percentage,
)
from .permissions import (
    campus_filter_q,
    has_entitled_role,
    role_required,
    can_approve_exeat_check,
    can_log_gate_check,
    ADMIN_ROLES,
    DOMESTIC_LEADERSHIP_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    NON_TEACHING_ROLES,
    ROLL_CALL_ROLES,
    GATE_ROLES,
    EXEAT_ROLES,
    EXEAT_APPROVAL_ROLES,
    EXEAT_OVERRIDE_ROLES,
    EXEAT_CREATE_ROLES,
    EXEAT_SIGN_OFF_ROLES,
    can_sign_off_exeat,
    CONDUCT_ROLES,
    CONDUCT_MANAGEMENT_ROLES,
    DISPUTE_ROLES,
    REPORT_ROLES,
    STUDENT_MANAGEMENT_ROLES,
    STUDENT_REGISTRY_ROLES,
    STUDENT_RECORD_ROLES,
    allowed_report_student_scopes,
    can_access_report_type,
    default_report_type,
    works_with_secondary_students,
    filter_queryset_by_campus,
    can_access_campus,
    filter_queryset_by_student_campus,
    form_class_ids,
    is_medical_lead,
    sick_bay_cover_gap,
    filter_whatsapp_conversations_by_campus,
    filter_queryset_by_house,
    filter_queryset_by_roll_call_dormitory,
    filter_exeats_for_user,
    exeat_requester_roles,
    teacher_sign_off_q,
    get_campus_scope,
    get_house_scope,
    get_gate_house_scope,
    get_roll_call_dormitories,
    get_available_workspaces,
    get_workspaces_for_route,
    is_active_workspace,
    can_submit_classroom_conduct,
)
from .services.school_levels import cohort_q, school_cohorts, secondary_year_q
from .services.student_progression import (
    promote_student_cohort,
    student_cohort_digest,
)
from .services.roll_call import (
    create_roll_call_session,
    validate_roll_call_start_time,
    update_entry_status,
    complete_roll_call_session,
    mark_all_present,
    resolve_absence_follow_up,
    resolve_roll_call_conductor,
    void_roll_call_session,
    reconcile_sick_bay_visit_with_roll_calls,
    reconcile_sick_bay_checkout_with_roll_calls,
    apply_roll_call_mark_with_idempotency,
)
from .services.guidance import counsellor_dashboard
from .services.guardian_decisions import (
    GUARDIAN_REJECTION_WARNING,
    LINK_ANSWERED,
    LINK_CLOSED,
    LINK_EXPIRED,
    LINK_LIVE,
    GuardianDecisionError,
    decision_link_status,
    guardian_decision_origin,
    guardian_rejected,
    has_online_consent_channel,
    issue_decision_link_for_request,
    record_guardian_decision,
    reissue_guardian_decision_link,
    resolve_decision_link,
)
from .services.headmaster import (
    HEADMASTER_ACCOUNT_MESSAGE,
    PTA_ACCOUNT_MESSAGE,
    SUPERADMIN_ACCOUNT_MESSAGE,
    can_change_account,
    can_give_second_approval,
    can_manage_headmasters,
    has_final_say,
    is_pta_login,
    lacks_final_say,
    limit_to_second_approvals,
    require_account_change,
    school_has_headmaster,
)
from .services.sms import enqueue_exeat_event_sms, normalize_phone_number
from .services.whatsapp import whatsapp_consent_guardian
from .services.group_sms import (
    count_unreachable_for_form,
    create_group_sms_campaign,
    decide_emergency_sms_review,
    decide_group_sms_campaign,
    describe_recipient_group,
    get_group_sms_recipients,
    send_emergency_sms_campaign,
    visible_group_sms_campaigns,
)
from .services.sms_optout import (
    process_inbound_sms_keyword,
    record_opt_out,
    revoke_opt_out,
)
from .services.scheduled_reports import next_report_run
from .services.student_import import (
    commit_student_roster,
    template_workbook,
    validate_student_roster,
)
from .services.student_id import make_qr_data_uri
from .services.student_contacts import (
    BLOCKED_VISITOR_MESSAGE,
    blocked_match,
    collection_rows,
    contact_list,
    handover_options,
    nobody_may_collect,
    record_approved_visit,
    resolve_handover,
)
from .services.student_status import allowed_kinds
from .services.public_student_pass import public_student_pass_state
from .services.calendar_guard import active_academic_terms, describe_terms
from .services.teacher_lookup import lookup_teacher_students, teacher_students
from .services.exeat_workflow import (
    MAX_BULK_APPROVALS,
    approve_exeat,
    approve_with_override,
    cancel_exeat,
    withdraw_exeat,
    decide_exeat_review,
    decide_exeat_confirmation,
    missing_sign_offs,
    missing_sign_offs_message,
    needs_another_approver,
    OWN_REQUEST_MESSAGE,
    other_active_pass,
    reschedule_exeat,
    reject_exeat,
)
from .services.exeat_policy import (
    active_periods,
    ensure_required_confirmations,
    evaluate_exeat_policy,
)
from .services.gate_movements import (
    HandoverRequired,
    get_gate_officer_personal_stats,
    get_student_last_exeat_summary,
    local_date_range_bounds,
    log_gate_scan,
    record_gate_departure,
    record_gate_return,
    reconcile_exeat as reconcile_exeat_service,
)
from .services.exeat_times import (
    exeat_window_label,
    gate_departure_available_at,
    gate_departure_grace_minutes,
    gate_night_window_message,
    in_allowed_exeat_window,
)
from .services.late_returns import (
    open_late_return_incident,
    resolve_late_return_incident,
)
from .services.roll_call_corrections import (
    RollCallCorrectionError,
    cancel_roll_call_correction,
    request_roll_call_correction,
    review_roll_call_correction,
)
from .services.disputes import decide_dispute, open_dispute
from .services.staff_invites import senior_housemaster_notice
from .services.admission_numbers import next_admission_number
from .services.operational import (
    active_gate_assignment,
    gate_duty_enforcement_enabled,
    get_operational_settings,
)
from .services.occupancy import (
    ACTIVE_ENROLLMENT_STATUSES,
    active_boarders,
    active_boarders_for_dormitory,
    active_boarders_for_house,
    active_students,
    format_bed_label,
)
from .context_processors import invalidate_header_context_cache
from .dialog_forms import add_form_errors, dialog_form
from .services.placement import (
    _placement_snapshot,
    allocate_room_beds,
    assign_students_to_room,
    build_room_bunk_layout,
    choose_bunk_slots_for_room,
    execute_auto_placement,
    plan_auto_placement,
    record_placement_audit,
)
from .services.report_export import _safe_csv_value
from .services.waiting_work import (
    ADMISSIONS_WAITING,
    DISPUTES_WAITING,
    count_each,
    missing_bed_q,
    waiting_work,
)
from .tasks import generate_student_id_export
from .throttling import RateLimitUnavailable, client_ip, is_rate_limited

STUDENT_ID_LAYOUTS = dict(STUDENT_ID_LAYOUT_CHOICES)


class StaffLoginView(auth_views.LoginView):
    template_name = "registration/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        username = request.POST.get("username", "").strip()
        address = client_ip(request)
        window = settings.LOGIN_RATE_WINDOW
        try:
            # A whole school often shares one connection, so the strict limit is
            # for each username and the connection gets a much higher one.
            rate_limited = is_rate_limited(
                "login",
                f"{address}:{username.lower()}",
                settings.LOGIN_RATE_LIMIT,
                window,
            ) or is_rate_limited(
                "login-connection", address, settings.LOGIN_IP_RATE_LIMIT, window
            )
        except RateLimitUnavailable:
            return HttpResponse(
                "Login is temporarily unavailable. Please try again shortly.",
                status=503,
            )
        if rate_limited:
            # An unbound form: a bound one would check the password.
            form = self.get_form_class()(request, initial={"username": username})
            response = self.render_to_response(
                self.get_context_data(form=form, rate_limited=True), status=429
            )
            response["Retry-After"] = str(window)
            return response
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        user = self.request.user
        if user.is_authenticated and not user.is_superuser:
            if not feature_enabled("academic_features"):
                profile = get_user_profile(user)
                if profile and (
                    profile.role in (
                        StaffRole.ACADEMIC_HEAD,
                        StaffRole.HOD,
                        StaffRole.FORM_MASTER,
                        StaffRole.TEACHER,
                    )
                    or getattr(profile, "is_teacher", False)
                    or profile.is_hod
                ):
                    messages.warning(
                        self.request,
                        "Academic and timetable features are currently disabled for your school. Please contact your administrator.",
                    )
        return response


def paginate_queryset(queryset, request, page_parameter="page", per_page=10):
    """Paginate a queryset while retaining the request's other query parameters."""
    page_obj = Paginator(queryset, per_page).get_page(request.GET.get(page_parameter))
    query_parameters = request.GET.copy()
    query_parameters.pop(page_parameter, None)
    return page_obj, query_parameters.urlencode()


def parse_uuid_parameter(value, label):
    """Return a parsed UUID, or a 400 response for malformed user input."""
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except (AttributeError, TypeError, ValueError):
        return HttpResponseBadRequest(f"A valid {label} is required.")


REPORT_PAGE_SIZE = 10


def _drop_pagination_params(params):
    """Remove every table page parameter from a QueryDict (in place) and return it."""
    for key in list(params):
        if key == "page" or key.endswith("_page"):
            params.pop(key, None)
    return params


def strip_pagination_params(request):
    """Return the request's query string without any table page parameters.

    Used for print/export links so a reader on page 3 still prints (or exports)
    the whole report rather than the page they happen to be looking at.
    """
    return _drop_pagination_params(request.GET.copy()).urlencode()


def paginate_report(report, request, per_page=REPORT_PAGE_SIZE):
    """Add paged views of a report's main table and its sections.

    The report dict keeps its complete ``rows`` and ``sections`` lists so print
    output and record counts are unaffected. The on-screen templates read
    ``rows_page`` and ``sections_page`` instead; each section page has its own
    parameter (``section1_page``, ``section2_page`` ...) so tables paginate
    independently.
    """
    paged = dict(report)

    rows = list(report.get("rows") or ())
    rows_page, rows_query = paginate_queryset(
        rows, request, page_parameter="page", per_page=per_page
    )
    paged["rows_page"] = rows_page
    paged["rows_pagination_query"] = rows_query

    section_pages = []
    for index, section in enumerate(report.get("sections") or (), start=1):
        parameter = f"section{index}_page"
        section_page, section_query = paginate_queryset(
            list(section.get("rows") or ()),
            request,
            page_parameter=parameter,
            per_page=per_page,
        )
        section_pages.append(
            {
                **section,
                "page": section_page,
                "pagination_query": section_query,
                "pagination_parameter": parameter,
            }
        )
    paged["sections_page"] = section_pages
    return paged


def confirmed_out_exeat_filter():
    return Q(
        movement__actual_departure__isnull=False, movement__actual_return__isnull=True
    ) | Q(
        reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
        reconciliation__actual_return__isnull=True,
    )


def _attach_gate_departure_availability(exeats):
    """Attach departure availability only where the gate action is shown."""
    grace_minutes = None
    for exeat in exeats:
        movement = getattr(exeat, "movement", None)
        if (
            exeat.status != Exeat.Status.APPROVED
            or getattr(exeat, "reconciliation", None) is not None
            or (movement and movement.actual_departure)
            or exeat.expected_departure is None
        ):
            continue
        if grace_minutes is None:
            grace_minutes = gate_departure_grace_minutes()
        exeat.gate_departure_available_at = gate_departure_available_at(
            exeat,
            grace_minutes=grace_minutes,
        )


def _academic_head_scope_roles(request):
    return (
        (StaffRole.ACADEMIC_HEAD,)
        if is_active_workspace(request, "academic_head")
        else ()
    )


def _require_academic_head_workspace(request, other_roles=()):
    profile = get_user_profile(request.user)
    if (
        profile
        and profile.has_role(StaffRole.ACADEMIC_HEAD)
        and not (other_roles and profile.has_role(*other_roles))
        and not is_active_workspace(request, "academic_head")
    ):
        raise PermissionDenied(
            "Academic Head access requires the Academic Head workspace."
        )


@login_required
def dashboard_view(request):
    """
    Render a role-specific staff workspace or the existing executive dashboard.
    """
    profile = get_user_profile(request.user)
    active_ws = request.session.get("active_workspace")
    if active_ws == "teacher":
        active_ws = "teaching"
    workspaces = get_available_workspaces(request.user)
    valid_ws = {w["key"] for w in workspaces}
    effective_ws = (
        active_ws
        if active_ws in valid_ws
        else (workspaces[0]["key"] if workspaces else None)
    )
    academic_features_enabled = feature_enabled("academic_features")
    if effective_ws:
        if effective_ws == "academic_head" and academic_features_enabled:
            return redirect("core:academic_head_dashboard")
        if effective_ws == "hod" and academic_features_enabled:
            return redirect("core:hod_dashboard")
        if effective_ws == "form_master" and academic_features_enabled:
            return redirect("core:form_master_dashboard")
        if effective_ws == "teaching" and academic_features_enabled:
            return redirect("core:teaching_hub")
        if effective_ws == "domestic_head":
            return redirect("core:domestic_head_dashboard")
        if effective_ws == "gate":
            return redirect("core:gate_dashboard")
        if effective_ws == "medical":
            return redirect("core:sick_bay_visits")
        if effective_ws == "bursar":
            return redirect("finance:fees_dashboard")

    if (
        profile
        and profile.role in SECONDARY_ONLY_ROLES
        and not request.user.is_superuser
        # Someone who also heads a department is told about paused academic
        # features further down instead.
        and (
            academic_features_enabled
            or not profile.is_hod
            or getattr(request.user, "housemaster", None)
        )
        and not feature_fits_school_level("boarding_management")
    ):
        # A house or gate account left over from when the school had SHS.
        return render(
            request,
            "core/access_pending.html",
            {
                "pending_title": "This role is not used here",
                "pending_reason": (
                    "This school has no SHS or SHTS level, so house and gate duties "
                    "are not used. Please ask your administrator to change your role."
                )
            },
        )
    if profile and profile.role == StaffRole.DOMESTIC_HEAD and not request.user.is_superuser and effective_ws not in ("teaching", "boarding"):
        return redirect("core:domestic_head_dashboard")
    if profile and profile.role == StaffRole.GATE_OFFICER:
        return redirect("core:gate_dashboard")
    if (
        profile
        and profile.role == StaffRole.MEDICAL
        and feature_fits_school_level("movement_safety")
    ):
        return redirect("core:exeat_list")
    if (
        academic_features_enabled
        and profile
        and profile.role == StaffRole.ACADEMIC_HEAD
        and not request.user.is_superuser
        and effective_ws not in ("teaching", "boarding")
    ):
        return redirect("core:academic_head_dashboard")
    if (
        academic_features_enabled
        and profile
        and profile.role == StaffRole.HOD
        and not request.user.is_superuser
        and effective_ws not in ("teaching", "boarding")
    ):
        return redirect("core:hod_dashboard")
    if (
        academic_features_enabled
        and profile
        and profile.role == StaffRole.FORM_MASTER
        and not request.user.is_superuser
        and effective_ws not in ("teaching", "boarding")
    ):
        return redirect("core:form_master_dashboard")
    if (
        profile
        and profile.role == StaffRole.COUNSELLOR
        and not request.user.is_superuser
    ):
        return render(
            request,
            "core/staff_dashboard.html",
            {
                "is_counsellor": True,
                **counsellor_dashboard(request.user),
            },
        )
    housemaster = getattr(request.user, "housemaster", None)
    has_dashboard_scope = bool(
        request.user.is_superuser
        or (profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
        or (housemaster and housemaster.house_id)
        or (profile and profile.roll_call_dormitories.exists())
    )
    if not has_dashboard_scope:
        pending_reason = None
        if not academic_features_enabled and profile and (
            profile.role in (
                StaffRole.ACADEMIC_HEAD,
                StaffRole.HOD,
                StaffRole.FORM_MASTER,
                StaffRole.TEACHER,
            )
            or getattr(profile, "is_teacher", False)
            or profile.is_hod
        ):
            pending_reason = (
                "Academic and timetable features are currently disabled for your school. "
                "Please contact your administrator."
            )
        return render(
            request,
            "core/access_pending.html",
            {"pending_reason": pending_reason},
        )
    if (
        profile
        and profile.has_role(StaffRole.HOUSE_TUTOR)
        and not profile.has_role(StaffRole.HOUSEMASTER, *SCHOOL_WIDE_BOARDING_ROLES)
        and not request.user.is_superuser
    ):
        return render(
            request,
            "core/staff_dashboard.html",
            {
                "exeat_feature_enabled": feature_enabled("exeat_gate"),
                "roll_call_feature_enabled": feature_enabled("roll_call"),
                "waiting_work": waiting_work(request),
            },
        )
    return _finish_dashboard_context(request, get_house_scope(request.user), profile)


def _approvable_pending_exeats(user):
    """Return pending exeats the user may decide, limited to their campus."""
    return filter_queryset_by_student_campus(
        user, get_approvable_pending_for_user(user), "student"
    )


def _boarding_dashboard_context(request, house_scope, profile):
    """Build shared boarding, exeat register, and conduct summary context."""
    now = timezone.now()
    active_terms = AcademicTerm.objects.filter(is_current=True).select_related(
        "academic_year"
    )

    # 1. Core Boarding & Cohort Metrics
    students = filter_queryset_by_student_campus(request.user, active_students())
    dormitories = filter_queryset_by_campus(
        request.user, Dormitory.objects.all(), "house__campus_id"
    )
    if house_scope is not None:
        students = students.filter(house_id=house_scope.pk)
        dormitories = dormitories.filter(house_id=house_scope.pk)

    student_counts = students.aggregate(
        total_boarders=Count(
            "id", filter=Q(residency=Student.ResidencyStatus.BOARDING)
        ),
        dorm_assigned_boarders=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                dormitory__isnull=False,
                dormitory__house_id=F("house_id"),
            ),
        ),
        placed_bed_boarders=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                dormitory__isnull=False,
                room__isnull=False,
                bed_number__isnull=False,
                dormitory__house_id=F("house_id"),
                room__dormitory_id=F("dormitory_id"),
            ),
        ),
        day_students_count=Count(
            "id", filter=Q(residency=Student.ResidencyStatus.DAY)
        ),
        unassigned_dorm_count=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                dormitory__isnull=True,
            ),
        ),
        unassigned_room_count=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                dormitory__isnull=False,
                room__isnull=True,
            ),
        ),
        unassigned_bed_count=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                room__isnull=False,
                bed_number__isnull=True,
            ),
        ),
    )
    total_boarders = student_counts["total_boarders"] or 0
    dorm_assigned_boarders = student_counts["dorm_assigned_boarders"] or 0
    day_students_count = student_counts["day_students_count"] or 0
    total_students = total_boarders + day_students_count

    unassigned_dorm_count = student_counts["unassigned_dorm_count"] or 0
    unassigned_room_count = student_counts["unassigned_room_count"] or 0
    unassigned_bed_count = student_counts["unassigned_bed_count"] or 0
    housed_boarders = student_counts["placed_bed_boarders"] or 0
    unassigned_placement_count = max(total_boarders - housed_boarders, 0)

    total_capacity = dormitories.aggregate(total=Sum("capacity"))["total"] or 0
    occupancy_rate = (
        round((dorm_assigned_boarders / total_capacity * 100), 1)
        if total_capacity > 0
        else 0
    )

    # 2. Exeat & Real-Time Gate Movement Metrics
    scoped_exeats = filter_queryset_by_student_campus(
        request.user, Exeat.objects.all(), "student"
    )
    if house_scope is not None:
        scoped_exeats = scoped_exeats.filter(student__house_id=house_scope.pk)
    confirmed_out_q = Q(status=Exeat.Status.APPROVED) & confirmed_out_exeat_filter()
    exeat_counts = scoped_exeats.aggregate(
        total_count=Count("id"),
        pending_exeats=Count(
            "id", filter=Q(status=Exeat.Status.PENDING), distinct=True
        ),
        active_out=Count("id", filter=confirmed_out_q, distinct=True),
        overdue_count=Count(
            "id",
            filter=confirmed_out_q & Q(expected_return__lte=now),
            distinct=True,
        ),
        medical_exeats_count=Count(
            "id",
            filter=confirmed_out_q & Q(exeat_type=Exeat.ExeatType.MEDICAL),
            distinct=True,
        ),
        town_exeats_count=Count(
            "id",
            filter=confirmed_out_q & Q(exeat_type=Exeat.ExeatType.TOWN),
            distinct=True,
        ),
        weekend_exeats_count=Count(
            "id",
            filter=confirmed_out_q & Q(exeat_type=Exeat.ExeatType.WEEKEND),
            distinct=True,
        ),
    )
    pending_exeats = exeat_counts["pending_exeats"] or 0
    active_out = exeat_counts["active_out"] or 0
    overdue_count = exeat_counts["overdue_count"] or 0
    overdue_exeats = (
        scoped_exeats.filter(confirmed_out_q, expected_return__lte=now).select_related(
            "student__house"
        )
        if overdue_count > 0
        else Exeat.objects.none()
    )

    # 3. Students out now, by exeat type
    medical_exeats_count = exeat_counts["medical_exeats_count"] or 0
    town_exeats_count = exeat_counts["town_exeats_count"] or 0
    weekend_exeats_count = exeat_counts["weekend_exeats_count"] or 0

    # 4. Conduct & Discipline
    disciplinary_records = filter_queryset_by_student_campus(
        request.user,
        DisciplinaryRecord.objects.filter(corrected_at__isnull=True),
        "student",
    )
    if house_scope is not None:
        disciplinary_records = disciplinary_records.filter(
            student__house_id=house_scope.pk
        )
    active_disciplinary_count = disciplinary_records.count()

    # 5. Master Student Exeat & Movement Register
    query = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "all").strip().lower()

    exeats_qs = scoped_exeats.select_related(
        "student",
        "student__house",
        "student__dormitory",
        "student__class_group",
        "academic_term",
        "academic_term__academic_year",
        "movement",
        "reconciliation",
        "approved_by",
    ).order_by("-created_at")

    if query:
        exeats_qs = exeats_qs.filter(
            Q(exeat_number__icontains=query)
            | Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
            | Q(student__house__name__icontains=query)
            | Q(destination__icontains=query)
        )

    if status_filter == "active":
        exeats_qs = exeats_qs.filter(status=Exeat.Status.APPROVED).filter(
            confirmed_out_exeat_filter()
        )
    elif status_filter == "rejected":
        exeats_qs = exeats_qs.filter(status=Exeat.Status.REJECTED)
    elif status_filter == "cancelled":
        exeats_qs = exeats_qs.filter(status=Exeat.Status.CANCELLED)
    elif status_filter == "pass_unused":
        exeats_qs = exeats_qs.filter(
            status=Exeat.Status.APPROVED,
            reconciliation__outcome=ExeatReconciliation.Outcome.UNUSED,
        )
    elif status_filter == "pending":
        exeats_qs = exeats_qs.filter(status=Exeat.Status.PENDING)
    elif status_filter == "overdue":
        exeats_qs = exeats_qs.filter(
            status=Exeat.Status.APPROVED,
            expected_return__lte=now,
        ).filter(confirmed_out_exeat_filter())
    elif status_filter == "unresolved":
        exeats_qs = exeats_qs.filter(
            status=Exeat.Status.APPROVED,
            expected_return__lte=now,
            movement__actual_departure__isnull=True,
            movement__actual_return__isnull=True,
            reconciliation__isnull=True,
        )
    elif status_filter == "returned":
        exeats_qs = exeats_qs.filter(
            Q(movement__actual_return__isnull=False)
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.RETURNED,
                reconciliation__actual_return__isnull=False,
            )
        )

    recent_exeats = list(exeats_qs[:5])
    _attach_gate_departure_availability(recent_exeats)
    _mark_exeat_buttons(request, recent_exeats, profile)
    if len(recent_exeats) < 5:
        total_matching_exeats = len(recent_exeats)
    elif not query and status_filter == "all":
        total_matching_exeats = exeat_counts.get("total_count", 0) or exeats_qs.count()
    else:
        total_matching_exeats = exeats_qs.count()

    return {
        "active_terms": active_terms,
        "total_boarders": total_boarders,
        "dorm_assigned_boarders": dorm_assigned_boarders,
        "housed_boarders": housed_boarders,
        "day_students_count": day_students_count,
        "total_students": total_students,
        "total_capacity": total_capacity,
        "occupancy_rate": occupancy_rate,
        "unassigned_dorm_count": unassigned_dorm_count,
        "unassigned_room_count": unassigned_room_count,
        "unassigned_bed_count": unassigned_bed_count,
        "unassigned_placement_count": unassigned_placement_count,
        "pending_exeats": pending_exeats,
        "active_out": active_out,
        "overdue_count": overdue_count,
        "overdue_students": overdue_exeats[:5],
        "medical_exeats_count": medical_exeats_count,
        "town_exeats_count": town_exeats_count,
        "weekend_exeats_count": weekend_exeats_count,
        "active_disciplinary_count": active_disciplinary_count,
        "recent_exeats": recent_exeats,
        "exeats": recent_exeats,
        "total_matching_exeats": total_matching_exeats,
        "total_count": total_matching_exeats,
        "search_query": query,
        "query": query,
        "dashboard_preview": True,
        "selected_type": "",
        "selected_status": status_filter,
        "selected_house": "",
        "user_house_scope": house_scope,
        "current_status_filter": status_filter,
        "current_time": now,
    }


def _finish_dashboard_context(request, house_scope, profile):
    now = timezone.now()
    if (
        request.htmx
        and request.GET.get("table_only")
        and not feature_fits_school_level("movement_safety")
    ):
        raise PermissionDenied(feature_unavailable_message("exeat_gate"))
    context = _boarding_dashboard_context(request, house_scope, profile)
    if request.htmx and request.GET.get("table_only"):
        return render(request, "core/partials/dashboard_table.html", context)

    context["waiting_work"] = waiting_work(request)
    is_executive_admin = bool(
        request.user.is_superuser or (profile and profile.has_role(StaffRole.ADMIN))
    )
    if is_executive_admin:
        sms_enabled = SMSConfiguration.is_enabled()
        recent_sms_failures = 0
        if sms_enabled:
            recent_sms_failures = SMSDelivery.objects.filter(
                status=SMSDelivery.Status.FAILED,
                created_at__gte=now - timezone.timedelta(hours=24),
            ).count()
        local_today = timezone.localdate()
        context.update(
            {
                "is_executive_admin": True,
                "sms_enabled": sms_enabled,
                "recent_sms_failures": recent_sms_failures,
                "academic_features_enabled": feature_enabled("academic_features"),
                **count_each(
                    {
                        "total_programmes_count": Programme.objects.all(),
                        "total_classes_count": ClassGroup.objects.all(),
                        "teaching_staff_count": UserProfile.objects.filter(
                            Q(
                                role__in=(
                                    StaffRole.ACADEMIC_HEAD,
                                    StaffRole.HOD,
                                    StaffRole.FORM_MASTER,
                                    StaffRole.TEACHER,
                                )
                            )
                            | Q(is_teacher=True),
                            user__is_active=True,
                        ),
                        "gate_movements_today_count": ExeatMovement.objects.filter(
                            Q(actual_departure__date=local_today)
                            | Q(actual_return__date=local_today)
                        ),
                        "open_sick_bay_count": SickBayVisit.objects.filter(
                            checked_out_at__isnull=True
                        ),
                        "active_staff_count": UserProfile.objects.filter(
                            user__is_active=True
                        ).exclude(role=StaffRole.UNASSIGNED),
                    }
                ),
            }
        )
        context["sick_bay_gap"] = sick_bay_cover_gap(context["open_sick_bay_count"])
        return render(request, "core/index.html", context)

    if profile and profile.role == StaffRole.SENIOR_HOUSEMASTER:
        local_today = timezone.localdate()
        today_sessions_qs = filter_queryset_by_campus(
            request.user,
            RollCallSession.objects.filter(date=local_today),
            "house__campus_id",
        )
        context.update(
            {
                "is_executive_admin": False,
                "today_roll_calls_completed": today_sessions_qs.filter(
                    status=RollCallSession.Status.COMPLETED
                ).count(),
                "today_roll_calls_open": today_sessions_qs.filter(
                    status=RollCallSession.Status.IN_PROGRESS
                ).count(),
                "pending_followups_count": filter_queryset_by_campus(
                    request.user, RollCallAbsenceFollowUp.objects.all(), "entry__session__house__campus_id"
                ).filter(
                    status=RollCallAbsenceFollowUp.Status.PENDING
                ).count(),
            }
        )
        return render(request, "core/senior_housemaster_dashboard.html", context)

    context.update({"is_executive_admin": False, "sms_enabled": False, "recent_sms_failures": 0})
    return render(request, "core/index.html", context)


@never_cache
@login_required
@school_level_required("boarding_management")
@role_required(StaffRole.DOMESTIC_HEAD, *ADMIN_ROLES)
def domestic_head_dashboard_view(request):
    """Chief Domestic & Boarding Welfare dashboard for Assistant Headmaster (Domestic)."""
    profile = get_user_profile(request.user)
    context = _boarding_dashboard_context(request, house_scope=None, profile=profile)
    if request.htmx and request.GET.get("table_only"):
        return render(request, "core/partials/dashboard_table.html", context)

    confirmed_out_q = Q(status=Exeat.Status.APPROVED) & confirmed_out_exeat_filter()
    now = context["current_time"]
    houses = list(
        filter_queryset_by_campus(
            request.user, House.objects.order_by("display_order", "name")
        )
    )
    house_students = {
        row["house_id"]: row
        for row in filter_queryset_by_student_campus(request.user, active_students())
        .filter(residency=Student.ResidencyStatus.BOARDING, house__isnull=False)
        .values("house_id")
        .annotate(
            boarders_count=Count("id"),
            unplaced_count=Count(
                "id",
                filter=Q(dormitory__isnull=True)
                | Q(room__isnull=True)
                | Q(bed_number__isnull=True),
            ),
        )
    }
    house_capacities = {
        row["house_id"]: row["dorm_capacity"] or 0
        for row in Dormitory.objects.values("house_id").annotate(
            dorm_capacity=Sum("capacity")
        )
    }
    house_exeats = {
        row["student__house_id"]: row
        for row in filter_queryset_by_student_campus(
            request.user, Exeat.objects.filter(student__house__isnull=False), "student"
        )
        .values("student__house_id")
        .annotate(
            pending_count=Count("id", filter=Q(status=Exeat.Status.PENDING), distinct=True),
            active_out_count=Count("id", filter=confirmed_out_q, distinct=True),
            overdue_count=Count(
                "id",
                filter=confirmed_out_q & Q(expected_return__lte=now),
                distinct=True,
            ),
        )
    }
    house_conduct = {
        row["student__house_id"]: row["active_conduct_count"]
        for row in filter_queryset_by_student_campus(
            request.user,
            DisciplinaryRecord.objects.filter(
                corrected_at__isnull=True, student__house__isnull=False
            ),
            "student",
        )
        .values("student__house_id")
        .annotate(active_conduct_count=Count("id"))
    }
    house_matrix = []
    for house in houses:
        s_stats = house_students.get(house.pk, {})
        e_stats = house_exeats.get(house.pk, {})
        boarders_count = s_stats.get("boarders_count", 0)
        cap = house_capacities.get(house.pk, 0)
        house_matrix.append(
            {
                "house": house,
                "boarders_count": boarders_count,
                "unplaced_count": s_stats.get("unplaced_count", 0),
                "dorm_capacity": cap,
                "occupancy_pct": round((boarders_count / cap * 100), 1) if cap > 0 else 0,
                "pending_exeats_count": e_stats.get("pending_count", 0),
                "active_out_count": e_stats.get("active_out_count", 0),
                "overdue_count": e_stats.get("overdue_count", 0),
                "active_conduct_count": house_conduct.get(house.pk, 0),
                "roster_url": reverse("core:house_roster", args=(house.pk,)),
            }
        )

    context.update(
        {
            "house_matrix": house_matrix,
            "active_capacity_exceptions_count": filter_queryset_by_campus(
                request.user, DormitoryCapacityException.objects.all(), "dormitory__house__campus_id"
            ).filter(
                cancelled_at__isnull=True,
                starts_at__lte=now,
                ends_at__gte=now,
            ).count(),
            "pending_exeat_reviews_count": filter_queryset_by_student_campus(
                request.user, ExeatReview.objects.all(), "exeat__student"
            ).filter(
                status=ExeatReview.Status.PENDING
            ).count(),
            "open_boarding_sick_bay_count": filter_queryset_by_student_campus(
                request.user, SickBayVisit.objects.all(), "student"
            ).filter(
                checked_out_at__isnull=True,
                student__residency=Student.ResidencyStatus.BOARDING,
            ).count(),
            "waiting_work": waiting_work(request, "domestic_head"),
            "pending_followups_count": filter_queryset_by_campus(
                request.user, RollCallAbsenceFollowUp.objects.all(), "entry__session__house__campus_id"
            ).filter(
                status=RollCallAbsenceFollowUp.Status.PENDING
            ).count(),
        }
    )
    return render(request, "core/domestic_head_dashboard.html", context)


@login_required
@role_required(*EXEAT_SIGN_OFF_ROLES)
@require_POST
@tenant_feature_required("exeat_gate")
def exeat_confirmation_view(request, pk):
    exeat = get_object_or_404(
        filter_queryset_by_student_campus(request.user, Exeat.objects.all(), "student"), pk=pk
    )
    confirmation_type = str(
        request.POST.get("confirmation_type") or ""
    ).strip().lower()
    status = {
        "confirmed": ExeatConfirmation.Status.CONFIRMED,
        "declined": ExeatConfirmation.Status.DECLINED,
    }.get(str(request.POST.get("status") or "").strip().lower())
    if status is None:
        messages.error(request, "Choose Confirmed or Declined.")
        return redirect("core:exeat_detail", pk=pk)
    try:
        _confirmation, _policy = decide_exeat_confirmation(
            exeat,
            confirmation_type=confirmation_type,
            status=status,
            actor=request.user,
            notes=request.POST.get("notes") or "",
        )
        messages.success(
            request,
            f"Confirmation {confirmation_type} was {status} for {exeat.exeat_number}.",
        )
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("core:exeat_detail", pk=pk)


@login_required
@role_required(*EXEAT_ROLES, StaffRole.FORM_MASTER)
@tenant_feature_required("exeat_gate")
def exeat_list_view(request):
    """Lists all exeats with multi-parameter HTMX search and filtering."""
    query = request.GET.get("q", "").strip()
    exeat_type = request.GET.get("type", "").strip()
    status_filter = request.GET.get("status", "").strip()
    if status_filter.lower() in {"rejected", "cancelled", "pass_unused"}:
        status_filter = status_filter.lower()
    house_id = parse_uuid_parameter(request.GET.get("house"), "house")
    if isinstance(house_id, HttpResponse):
        return house_id
    now = timezone.now()

    exeats = (
        Exeat.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
            "academic_term",
            "category",
            "movement",
            "reconciliation",
            "approved_by",
            "created_by",
        )
        .all()
        .order_by("-created_at")
    )
    exeats = _exeats_for_workspace(request, exeats)

    # 1. Text Search Filter
    if query:
        exeats = exeats.filter(
            Q(exeat_number__icontains=query)
            | Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
            | Q(destination__icontains=query)
        )

    # 2. Exeat Type / Category Filter
    if exeat_type:
        exeats = exeats.filter(exeat_type=exeat_type)

    # 3. House Filter
    if house_id:
        exeats = exeats.filter(student__house_id=house_id)

    # 4. Status & Real-time Movement Filter
    if status_filter == "approvals":
        # Two-step Step 2 view: PENDING requests *I* am authorised to review & approve.
        # Helper returns already-scoped PENDING qs; add select_related for card display.
        exeats = (
            _approvable_pending_exeats(request.user)
            .select_related(
                "student",
                "student__house",
                "student__dormitory",
                "student__class_group",
                "category",
                "academic_term",
                "movement",
                "reconciliation",
                "approved_by",
                "created_by",
            )
            .order_by("-created_at")
        )
    elif status_filter == "mine":
        # Two-step Step 1 view: Requests *I* drafted / submitted.
        exeats = exeats.filter(created_by=request.user)
    elif status_filter == "active_out":
        exeats = exeats.filter(status=Exeat.Status.APPROVED).filter(
            confirmed_out_exeat_filter()
        )
    elif status_filter == "overdue":
        exeats = exeats.filter(
            status=Exeat.Status.APPROVED,
            expected_return__lte=now,
        ).filter(confirmed_out_exeat_filter())
    elif status_filter == "unresolved":
        exeats = exeats.filter(
            status=Exeat.Status.APPROVED,
            expected_return__lte=now,
            movement__actual_departure__isnull=True,
            movement__actual_return__isnull=True,
            reconciliation__isnull=True,
        )
    elif status_filter == "returned":
        exeats = exeats.filter(
            Q(movement__actual_return__isnull=False)
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.RETURNED,
                reconciliation__actual_return__isnull=False,
            )
        )
    elif status_filter == "pass_unused":
        exeats = exeats.filter(
            status=Exeat.Status.APPROVED,
            reconciliation__outcome=ExeatReconciliation.Outcome.UNUSED,
        )
    elif status_filter == "rejected":
        exeats = exeats.filter(status=Exeat.Status.REJECTED)
    elif status_filter == "cancelled":
        exeats = exeats.filter(status=Exeat.Status.CANCELLED)
    elif status_filter:
        exeats = exeats.filter(status=status_filter)

    exeats = _exeats_for_workspace(request, exeats)
    is_htmx = bool(request.htmx)
    profile = get_user_profile(request.user)
    active_filters_count = sum(1 for v in [exeat_type, status_filter, house_id] if v)

    if is_htmx:
        houses = []
        count_pending_approvals = 0
        count_my_drafts = 0
        count_pending_global = 0
        count_active_out = 0
        count_overdue = 0
        count_unresolved = 0
    else:
        houses = filter_queryset_by_campus(
            request.user, House.objects.order_by("display_order", "name")
        )
        # Medical/Infirmary Leads have no house assignment by design. Their exeat
        # queryset is already limited to medical passes by filter_exeats_for_user(),
        # so do not call get_house_scope() for them.
        is_medical = bool(profile and profile.role == StaffRole.MEDICAL)
        house_scope = (
            None
            if is_medical
            else get_house_scope(
                request.user, school_wide_roles=exeat_requester_roles(request.user)
            )
        )
        if house_scope is not None:
            houses = houses.filter(pk=house_scope.pk)

        # Quick chip counts (two-step workflow chips in list header). Uses base counts
        # (before text/type/house filters apply) so chips always reflect stable totals.
        base_qs = _exeats_for_workspace(request, Exeat.objects.all())
        count_pending_approvals = _approvable_pending_exeats(request.user).count()
        confirmed_out_q = (
            Q(status=Exeat.Status.APPROVED) & confirmed_out_exeat_filter()
        )
        unresolved_q = Q(
            status=Exeat.Status.APPROVED,
            expected_return__lte=now,
            movement__actual_departure__isnull=True,
            movement__actual_return__isnull=True,
            reconciliation__isnull=True,
        )
        drafts_q = (
            Q(created_by=request.user)
            if request.user.is_authenticated
            else Q(pk__isnull=True)
        )
        chip_counts = base_qs.aggregate(
            count_my_drafts=Count("id", filter=drafts_q, distinct=True),
            count_pending_global=Count(
                "id", filter=Q(status=Exeat.Status.PENDING), distinct=True
            ),
            count_active_out=Count("id", filter=confirmed_out_q, distinct=True),
            count_overdue=Count(
                "id",
                filter=confirmed_out_q & Q(expected_return__lte=now),
                distinct=True,
            ),
            count_unresolved=Count("id", filter=unresolved_q, distinct=True),
        )
        count_my_drafts = chip_counts["count_my_drafts"] or 0
        count_pending_global = chip_counts["count_pending_global"] or 0
        count_active_out = chip_counts["count_active_out"] or 0
        count_overdue = chip_counts["count_overdue"] or 0
        count_unresolved = chip_counts["count_unresolved"] or 0

    exeats_page, pagination_query = paginate_queryset(exeats, request)
    _attach_gate_departure_availability(exeats_page)
    _mark_exeat_buttons(request, exeats_page, profile)

    context = {
        "exeats": exeats_page,
        "exeats_page": exeats_page,
        "pagination_query": pagination_query,
        "pagination_parameter": "page",
        "total_count": exeats_page.paginator.count,
        "houses": houses,
        "selected_type": exeat_type,
        "selected_status": status_filter,
        "selected_house": house_id,
        "active_filters_count": active_filters_count,
        "query": query,
        "count_pending_approvals": count_pending_approvals,
        "count_my_drafts": count_my_drafts,
        "count_pending_global": count_pending_global,
        "count_active_out": count_active_out,
        "count_overdue": count_overdue,
        "count_unresolved": count_unresolved,
        "current_time": now,
    }

    # Return partial if request is from HTMX search / filter
    if request.htmx:
        return render(request, "core/exeats/partials/exeat_table.html", context)

    return render(request, "core/exeats/list.html", context)


def _exeats_for_workspace(request, queryset):
    """Limit exeats to what the staff member may see in the current workspace."""
    if is_active_workspace(request, "teaching") or is_active_workspace(
        request, "form_master"
    ):
        # Teachers see their own requests and the passes they sign off. House staff
        # who teach may sign off students of other houses, so no house limit here.
        visible = Q(created_by=request.user) | teacher_sign_off_q(request.user)
        if is_active_workspace(request, "form_master"):
            # A Form Master also sees every exeat of their own class (D41).
            visible |= Q(student__class_group_id__in=form_class_ids(request.user))
        return filter_queryset_by_student_campus(
            request.user, queryset, "student"
        ).filter(visible)
    return filter_exeats_for_user(request.user, queryset)


@login_required
@role_required(*EXEAT_APPROVAL_ROLES)
@tenant_feature_required("exeat_gate")
@require_POST
def exeat_bulk_approve_view(request):
    """
    Handle batch approval for multiple pending exeat requests.
    Only routine (non-Emergency) requests that pass jurisdiction checks are approved.
    """
    exeat_ids = request.POST.getlist("exeat_ids")
    if len(exeat_ids) > MAX_BULK_APPROVALS:
        messages.error(
            request,
            f"Approve no more than {MAX_BULK_APPROVALS} requests at a time.",
        )
        return redirect("core:exeat_approvals")
    if not exeat_ids:
        messages.info(request, "No requests selected for bulk approval.")
        return redirect("core:exeat_approvals")

    count = 0
    errors = 0
    skipped_emergency = 0
    skipped_guardian_rejection = 0
    skipped_guardian_consent = 0
    skipped_sign_off = 0
    skipped_night_window = 0

    for exeat_id in exeat_ids:
        try:
            with transaction.atomic():
                exeat = (
                    _approvable_pending_exeats(request.user)
                    .select_for_update(of=("self",))
                    .filter(pk=exeat_id)
                    .select_related(
                        "category",
                        "student",
                        "student__house",
                        "student__guardian",
                        "student__secondary_guardian",
                        "approved_by",
                    )
                    .first()
                )
                if exeat is None:
                    continue
                if exeat.exeat_type == Exeat.ExeatType.EMERGENCY:
                    skipped_emergency += 1
                    continue
                if guardian_rejected(exeat):
                    skipped_guardian_rejection += 1
                    continue
                if evaluate_exeat_policy(exeat).get("missing_guardian_consent"):
                    skipped_guardian_consent += 1
                    continue
                if missing_sign_offs(exeat, actor=request.user):
                    skipped_sign_off += 1
                    continue
                allow_night_pending = (
                    exeat.status == Exeat.Status.PENDING
                    and (
                        exeat.exeat_type == Exeat.ExeatType.EMERGENCY
                        or (
                            getattr(exeat, "category", None)
                            and getattr(
                                exeat.category,
                                "allows_restricted_override",
                                False,
                            )
                        )
                    )
                )
                if (
                    not exeat.is_emergency_override
                    and not allow_night_pending
                    and not in_allowed_exeat_window(exeat.expected_departure)
                ):
                    skipped_night_window += 1
                    continue

                approve_exeat(exeat, actor=request.user)
                count += 1
        except (ValueError, ValidationError, IntegrityError):
            errors += 1

    msg = f"Successfully approved {count} exeat request(s)."
    if skipped_emergency:
        msg += f" {skipped_emergency} emergency request(s) were skipped (require individual review)."
    if skipped_guardian_rejection:
        msg += f" {skipped_guardian_rejection} request(s) were not approved because the guardian rejected them."
    if skipped_guardian_consent:
        msg += f" {skipped_guardian_consent} request(s) require guardian consent before approval."
    if skipped_sign_off:
        msg += f" {skipped_sign_off} request(s) need a medical or teacher sign-off before approval."
    if skipped_night_window:
        msg += (
            f" {skipped_night_window} request(s) fall outside the "
            f"{exeat_window_label()} exeat hours window and need rescheduling."
        )
    if errors:
        msg += f" {errors} request(s) could not be approved because validation failed or an active pass already exists."

    if count > 0:
        invalidate_header_context_cache(request.user, request=request)
        messages.success(request, msg)
    else:
        messages.warning(request, msg)

    return redirect("core:exeat_approvals")


@login_required
@role_required(*EXEAT_APPROVAL_ROLES)
@tenant_feature_required("exeat_gate")
def exeat_approvals_hub_view(request):
    """
    Phase 4.1: Dedicated PENDING APPROVALS HUB view (optimized workflow surface
    for Housemasters/Senior HM doing desk sign-offs, NOT a generic list).

    URL:   /exeats/pending-approvals/   (name: core:exeat_approvals)
    Roles: Admin, Senior Housemaster, Housemaster only.

    UX Differences from the generic list filter:
      - Header stat cards (queue size, oldest pending, avg age, today's throughput,
        overdue returns on the radar) — encourages SLA-aware desk work.
      - Per-house queue chips to jump between houses (useful for Senior HM who
        has school-wide authority but works one house at a time).
      - Approval-OPTIMIZED card grid, not a table: each card shows the full
        student profile inline + one-click Approve / Reject (with inline
        remarks) / Cancel — all POST, no detail-page navigation required for
        routine desk work.
      - Cards are SLA-sorted by oldest -> newest (opposite of the default
        register sort) so the approver tackles overdue queue entries first.

    Optional query params:
      - q         : free text search across student/number/destination
      - house_id  : scope view to one house (driven by per-house chip bar)
    """
    query = request.GET.get("q", "").strip()
    house_id = parse_uuid_parameter(request.GET.get("house"), "house")
    if isinstance(house_id, HttpResponse):
        return house_id
    profile = get_user_profile(request.user)
    house_scope = (
        None
        if profile and profile.role == StaffRole.MEDICAL
        else get_house_scope(request.user)
    )

    # Step 1: Start from jurisdiction-scoped PENDING queue (single source of truth)
    exeats = _approvable_pending_exeats(request.user).select_related(
        "student",
        "student__house",
        "student__dormitory",
        "student__class_group",
        "student__guardian",
        "student__secondary_guardian",
        "academic_term__academic_year",
        "category",
        "created_by",
    )
    if house_scope is not None:
        exeats = exeats.filter(student__house_id=house_scope.pk)

    # Step 2: Optional house chip filter (Senior HM often works one house at a time)
    if house_id:
        exeats = exeats.filter(student__house_id=house_id)

    # Step 3: Optional free-text search (mirrors the register)
    if query and len(query) >= 2:
        exeats = exeats.filter(
            Q(student__full_name__icontains=query)
            | Q(exeat_number__icontains=query)
            | Q(student__admission_no__icontains=query)
            | Q(student__index_number__icontains=query)
            | Q(destination__icontains=query)
        )

    # Step 4: SLA-sort — OLDEST first (opposite of the register: approvers should
    # tackle the longest-waiting queue items first.)
    exeats = exeats.order_by("created_at")

    # Header statistics cover the full filtered queue; card rendering is bounded.
    stats = get_exeat_queue_stats(exeats, request.user)
    exeats_page, pagination_query = paginate_queryset(
        exeats, request, per_page=25
    )

    now = timezone.now()
    periods = active_periods()
    for exeat in exeats_page:
        # Approvers should see at a glance that a departure is close or missed.
        if exeat.expected_departure <= now:
            exeat.departure_notice = "Departure time passed"
        elif exeat.expected_departure - now < timezone.timedelta(hours=2):
            exeat.departure_notice = "Leaving soon"
        exeat.has_placement_gap = not exeat.student.house_id or not exeat.student.dormitory_id
        exeat.policy_evaluation = evaluate_exeat_policy(exeat, periods=periods)
        if exeat.policy_evaluation.get("missing_confirmations"):
            missing = missing_sign_offs(exeat, actor=request.user)
            exeat.sign_off_message = (
                missing_sign_offs_message(missing)
                if missing
                else "Your approval will record the medical sign-off."
            )

    # Also pass current user's HM record so the "Signing off as" banner is accurate
    current_hm = getattr(request.user, "housemaster", None)
    houses = filter_queryset_by_campus(
        request.user, House.objects.order_by("display_order", "name")
    )
    if house_scope is not None:
        houses = houses.filter(pk=house_scope.pk)

    guardian_answer_opens = _opens_in_workspace(
        request, "exeat_record_guardian_decision"
    )
    for exeat in exeats_page:
        can_record, can_replace = _guardian_consent_permissions(request.user, exeat)
        exeat.user_can_record_guardian_answer = (
            guardian_answer_opens
            and can_record
            and (can_replace or not exeat.guardian_decision)
        )
    active_filters_count = sum(1 for v in [query, house_id] if v)

    context = {
        "exeats": exeats_page,
        "exeats_page": exeats_page,
        "pagination_query": pagination_query,
        "total_count": exeats_page.paginator.count,
        "query": query,
        "selected_house": house_id,
        "active_filters_count": active_filters_count,
        "stats": stats,
        "current_hm": current_hm,
        "houses": houses,
        # Breadcrumb context
        "page_subtitle": "Step 2 desk sign-offs for requests in your jurisdiction.",
    }
    return render(request, "core/exeats/approvals_hub.html", context)


@login_required
@tenant_feature_required("boarding_management")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES)
def house_list_view(request):
    """Show school-wide residential occupancy and placement oversight to boarding leadership and admins."""
    boarding = Student.ResidencyStatus.BOARDING
    now = timezone.now()
    active_statuses = ACTIVE_ENROLLMENT_STATUSES
    active_exceptions = DormitoryCapacityException.objects.filter(
        cancelled_at__isnull=True,
        starts_at__lte=now,
        ends_at__gte=now,
    )
    rooms = DormitoryRoom.objects.annotate(
        boarder_count=Count(
            "students",
            filter=Q(
                students__residency=boarding,
                students__status__in=active_statuses,
            ),
        )
    )
    house_scope = get_house_scope(request.user)
    dormitories = Dormitory.objects.annotate(
        boarder_count=Count(
            "boarders",
            filter=Q(
                boarders__residency=boarding,
                boarders__status__in=active_statuses,
            ),
        ),
        form1_count=Count(
            "boarders",
            filter=Q(
                boarders__residency=boarding,
                boarders__status__in=active_statuses,
            )
            & secondary_year_q(1, "boarders__class_group"),
        ),
        form2_count=Count(
            "boarders",
            filter=Q(
                boarders__residency=boarding,
                boarders__status__in=active_statuses,
            )
            & secondary_year_q(2, "boarders__class_group"),
        ),
        form3_count=Count(
            "boarders",
            filter=Q(
                boarders__residency=boarding,
                boarders__status__in=active_statuses,
            )
            & secondary_year_q(3, "boarders__class_group"),
        ),
        unassigned_room_boarders=Count(
            "boarders",
            filter=Q(
                boarders__residency=boarding,
                boarders__status__in=active_statuses,
                boarders__room__isnull=True,
            ),
            distinct=True,
        ),
    ).prefetch_related(
        Prefetch("rooms", queryset=rooms),
        Prefetch(
            "capacity_exceptions",
            queryset=active_exceptions,
            to_attr="active_capacity_exceptions",
        ),
    )
    houses_qs = (
        House.objects.annotate(
            boarder_count=Count(
                "students",
                filter=Q(
                    students__residency=boarding,
                    students__status__in=ACTIVE_ENROLLMENT_STATUSES,
                ),
                distinct=True,
            ),
            room_bed_placed_count=Count(
                "students",
                filter=Q(
                    students__residency=boarding,
                    students__status__in=active_statuses,
                    students__dormitory__isnull=False,
                    students__room__isnull=False,
                    students__bed_number__isnull=False,
                    students__dormitory__house_id=F("students__house_id"),
                    students__room__dormitory_id=F("students__dormitory_id"),
                ),
                distinct=True,
            ),
        )
        .prefetch_related(
            Prefetch("dormitories", queryset=dormitories),
            "housemasters",
        )
        .order_by("display_order", "name")
    )
    if house_scope is not None:
        houses_qs = houses_qs.filter(pk=house_scope.pk)
    houses_qs = filter_queryset_by_campus(request.user, houses_qs, "campus_id")
    houses = list(houses_qs)

    for house in houses:
        house_dormitories = list(house.dormitories.all())
        house_normal_capacity = sum(dorm.capacity for dorm in house_dormitories)
        house_capacity = 0
        housed_boarders = 0
        over_capacity_dormitories = []
        near_capacity_dormitories = []
        house.attention_items = []

        for dorm in house_dormitories:
            dorm.active_exception_places = sum(
                exception.additional_capacity
                for exception in dorm.active_capacity_exceptions
            )
            dorm.authorized_capacity = dorm.capacity + dorm.active_exception_places
            dorm.occupancy_rate = (
                round(dorm.boarder_count / dorm.authorized_capacity * 100, 1)
                if dorm.authorized_capacity
                else 0
            )
            dorm.remaining_capacity = max(
                dorm.authorized_capacity - dorm.boarder_count, 0
            )
            dorm.over_capacity_count = max(
                dorm.boarder_count - dorm.authorized_capacity, 0
            )
            dorm.is_over_capacity = dorm.boarder_count > dorm.authorized_capacity
            dorm.uses_capacity_exception = (
                dorm.active_exception_places > 0 and dorm.boarder_count > dorm.capacity
            )
            for room in dorm.rooms.all():
                room.occupancy_rate = (
                    round(room.boarder_count / room.capacity * 100, 1)
                    if room.capacity
                    else 0
                )
            housed_boarders += dorm.boarder_count
            house_capacity += dorm.authorized_capacity
            if dorm.uses_capacity_exception:
                house.attention_items.append(f"Using temporary capacity: {dorm.name}")
            if dorm.is_over_capacity:
                over_capacity_dormitories.append(dorm.name)
            elif dorm.authorized_capacity and dorm.occupancy_rate >= 90:
                near_capacity_dormitories.append(dorm.name)

        house.normal_capacity = house_normal_capacity
        house.capacity = house_capacity
        house.exception_capacity = house_capacity - house_normal_capacity
        house.housed_boarders = housed_boarders
        house.unplaced_boarders = max(
            house.boarder_count - house.room_bed_placed_count, 0
        )
        house.occupancy_rate = (
            round(housed_boarders / house_capacity * 100, 1) if house_capacity else 0
        )
        house.has_housemaster = bool(house.housemasters.all())

        if not house.has_housemaster:
            house.attention_items.append("No housemaster assigned")
        if not house_dormitories:
            house.attention_items.append("No dormitories configured")
        if house.unplaced_boarders:
            house.attention_items.append(
                f"{house.unplaced_boarders} boarder(s) need room / bed placement"
            )
        if over_capacity_dormitories:
            house.attention_items.append(
                f'Over capacity: {", ".join(over_capacity_dormitories)}'
            )
        if near_capacity_dormitories:
            house.attention_items.append(
                f'Near capacity: {", ".join(near_capacity_dormitories)}'
            )

        house.is_critical = bool(over_capacity_dormitories or not house.has_housemaster)
        house.health_label = (
            "Critical"
            if house.is_critical
            else "Needs attention" if house.attention_items else "Healthy"
        )

    boarders = filter_queryset_by_student_campus(request.user, active_boarders())
    if house_scope is not None:
        boarders = boarders.filter(house_id=house_scope.pk)
        unassigned_q = Q(dormitory__isnull=True) | ~Q(
            dormitory__house_id=F("house_id")
        )
    else:
        unassigned_q = (
            Q(house__isnull=True)
            | Q(dormitory__isnull=True)
            | ~Q(dormitory__house_id=F("house_id"))
        )
    boarder_totals = boarders.aggregate(
        total_boarders=Count("id"),
        unassigned_boarders=Count("id", filter=unassigned_q),
    )
    total_boarders = boarder_totals["total_boarders"] or 0
    unassigned_boarders = boarder_totals["unassigned_boarders"] or 0
    total_normal_capacity = sum(house.normal_capacity for house in houses)
    total_capacity = sum(house.capacity for house in houses)
    housed_boarders = max(total_boarders - unassigned_boarders, 0)
    overall_occupancy_rate = (
        round(housed_boarders / total_capacity * 100, 1) if total_capacity else 0
    )
    attention_houses = sum(bool(house.attention_items) for house in houses)

    context = {
        "houses": houses,
        "total_boarders": total_boarders,
        "unassigned_boarders": unassigned_boarders,
        "total_capacity": total_capacity,
        "total_normal_capacity": total_normal_capacity,
        "overall_occupancy_rate": overall_occupancy_rate,
        "attention_houses": attention_houses,
    }
    return render(request, "core/houses/list.html", context)


@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
def student_registry_view(request):
    _require_academic_head_workspace(
        request, other_roles=SCHOOL_WIDE_BOARDING_ROLES
    )
    profile = get_user_profile(request.user)
    query = request.GET.get("q", "").strip()
    filter_values = {
        name: request.GET.get(name, "").strip()
        for name in (
            "residency",
            "gender",
            "status",
            "house",
            "dormitory",
            "room",
            "programme",
            "class_group",
            "placement",
        )
    }
    student_manager = (
        Student.all_objects
        if filter_values["status"] in Student.INACTIVE_STATUSES
        else Student.objects
    )
    students = student_manager.select_related(
        "programme", "house", "dormitory", "room", "class_group", "guardian"
    )
    students = filter_queryset_by_student_campus(request.user, students)
    if query:
        if len(query) < 2:
            students = students.none()
        else:
            students = students.filter(
                Q(full_name__icontains=query)
                | Q(admission_no__icontains=query)
                | Q(index_number__icontains=query)
                | Q(programme__name__icontains=query)
                | Q(house__name__icontains=query)
                | Q(dormitory__name__icontains=query)
                | Q(room__name__icontains=query)
                | Q(class_group__name__icontains=query)
            )
    if filter_values["residency"] in Student.ResidencyStatus.values:
        students = students.filter(residency=filter_values["residency"])
    if filter_values["gender"] in Student.Gender.values:
        students = students.filter(gender=filter_values["gender"])
    if filter_values["status"] in Student.EnrollmentStatus.values:
        students = students.filter(status=filter_values["status"])
    if filter_values["placement"] == "missing_dormitory":
        students = students.filter(
            residency=Student.ResidencyStatus.BOARDING,
            status__in=ACTIVE_ENROLLMENT_STATUSES,
        ).filter(
            Q(house__isnull=True)
            | Q(dormitory__isnull=True)
            | ~Q(dormitory__house_id=F("house_id"))
        )
    elif filter_values["placement"] == "missing_room":
        students = students.filter(
            residency=Student.ResidencyStatus.BOARDING,
            status__in=ACTIVE_ENROLLMENT_STATUSES,
            room__isnull=True,
        )
    elif filter_values["placement"] == "unplaced":
        students = students.filter(
            missing_bed_q(),
            residency=Student.ResidencyStatus.BOARDING,
            status__in=ACTIVE_ENROLLMENT_STATUSES,
        )
    else:
        filter_values["placement"] = ""

    is_htmx = request.headers.get("HX-Request") == "true"
    relation_filters = {
        "house": (
            "house_id",
            filter_queryset_by_campus(request.user, House.objects.all()),
        ),
        "dormitory": (
            "dormitory_id",
            filter_queryset_by_campus(
                request.user,
                Dormitory.objects.select_related("house"),
                "house__campus_id",
            ),
        ),
        "room": (
            "room_id",
            filter_queryset_by_campus(
                request.user,
                DormitoryRoom.objects.select_related("dormitory__house"),
                "dormitory__house__campus_id",
            ),
        ),
        "programme": ("programme_id", Programme.objects.all()),
        "class_group": (
            "class_group_id",
            filter_queryset_by_campus(
                request.user, ClassGroup.objects.select_related("programme")
            ),
        ),
    }
    filter_options = {}
    for name, (field_name, options) in relation_filters.items():
        selected_value = filter_values[name]
        try:
            selected_id = uuid.UUID(selected_value)
        except ValueError:
            filter_values[name] = ""
        else:
            if options.filter(pk=selected_id).exists():
                students = students.filter(**{field_name: selected_id})
            else:
                filter_values[name] = ""
        if not is_htmx:
            filter_options[name] = options

    if not is_htmx:
        for dormitory in filter_options["dormitory"]:
            dormitory.registry_label = (
                f"{dormitory.house.name} / {dormitory.name} "
                f"({dormitory.get_gender_display()})"
            )
        for room in filter_options["room"]:
            room_name = room.name.strip().rstrip(",").strip()
            room.registry_label = (
                f"{room.dormitory.house.name} / {room.dormitory.name} "
                f"({room.dormitory.get_gender_display()}) / {room_name}"
            )

    students_page, pagination_query = paginate_queryset(
        students.order_by("full_name", "admission_no"),
        request,
    )
    uses_programmes = SchoolConfiguration.for_levels().has_secondary_levels
    for student in students_page:
        student.information_completeness_percentage = (
            student_information_completeness_percentage(
                student, uses_programmes=uses_programmes
            )
        )
    context = {
        "students_page": students_page,
        "pagination_query": pagination_query,
        "query": query,
        "filter_values": filter_values,
        "filter_options": filter_options,
        "gender_choices": Student.Gender.choices,
        "residency_choices": Student.ResidencyStatus.choices,
        "status_choices": Student.EnrollmentStatus.choices,
        "placement_choices": (
            ("missing_dormitory", "Missing house or dormitory"),
            ("missing_room", "Missing room"),
            ("unplaced", "Without a bed"),
        ),
        "search_too_short": 0 < len(query) < 2,
        "active_filters_count": sum(bool(value) for value in filter_values.values()),
        "student_id_cards_enabled": (
            feature_enabled("student_id_cards")
            and (
                request.user.is_superuser
                or bool(profile and profile.has_role(*STUDENT_MANAGEMENT_ROLES))
            )
        ),
    }
    template = (
        "core/students/partials/registry_table.html"
        if request.headers.get("HX-Request") == "true"
        else "core/students/registry.html"
    )
    return render(request, template, context)


def _resolve_house_for_roster(request, house_pk=None):
    """Resolve the House instance for roster/placement views with strict scoping."""
    profile = get_user_profile(request.user)
    is_admin = request.user.is_superuser or bool(
        profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES)
    )
    all_houses = []
    if is_admin:
        all_houses = list(
            filter_queryset_by_campus(
                request.user, House.objects.order_by("display_order", "name")
            )
        )
        target_id = house_pk or request.GET.get("house")
        house = None
        if target_id:
            try:
                parsed_id = uuid.UUID(str(target_id))
            except (ValueError, TypeError):
                if house_pk is not None:
                    raise Http404("House not found.")
            else:
                house = next((item for item in all_houses if item.pk == parsed_id), None)
                if house is None and house_pk is not None:
                    raise Http404("House not found.")
        if house is None:
            house = all_houses[0] if all_houses else None
        return house, all_houses, is_admin

    try:
        scoped_house = get_house_scope(request.user)
    except PermissionDenied:
        return None, [], False

    if scoped_house is None:
        return None, [], False

    if house_pk is not None and str(scoped_house.pk) != str(house_pk):
        raise Http404("You do not have access to another house's boarding roster.")

    requested_house = request.GET.get("house", "").strip()
    if requested_house:
        try:
            parsed_req = uuid.UUID(requested_house)
        except (ValueError, TypeError):
            pass
        else:
            if parsed_req != scoped_house.pk:
                raise Http404("You do not have access to another house's boarding roster.")

    return scoped_house, [scoped_house], False


@login_required
@tenant_feature_required("boarding_management")
@role_required(
    *SCHOOL_WIDE_BOARDING_ROLES,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
)
@require_GET
def house_student_roster_view(request, house_pk=None):
    profile = get_user_profile(request.user)
    house, all_houses, is_admin = _resolve_house_for_roster(request, house_pk=house_pk)

    if house is None:
        return redirect("core:student_registry" if is_admin else "core:dashboard")

    base_students = Student.objects.exclude(
        status=Student.EnrollmentStatus.COMPLETED
    ).filter(house_id=house.pk)

    # Advanced filter parameters (scoped to this house)
    filter_values = {
        name: request.GET.get(name, "").strip()
        for name in (
            "gender",
            "form_level",
            "dormitory",
            "room",
            "programme",
            "class_group",
        )
    }
    query = request.GET.get("q", "").strip()

    filtered_base = base_students
    if filter_values["gender"] in Student.Gender.values:
        filtered_base = filtered_base.filter(gender=filter_values["gender"])
    else:
        filter_values["gender"] = ""

    cohorts = {
        cohort.code: cohort
        for cohort in school_cohorts(SchoolConfiguration.get_solo().enabled_levels)
    }
    if filter_values["form_level"] in cohorts:
        filtered_base = filtered_base.filter(
            cohort_q(cohorts[filter_values["form_level"]])
        )
    else:
        filter_values["form_level"] = ""

    dormitories_list = list(
        Dormitory.objects.filter(house=house).order_by("name")
    )
    dormitories_by_id = {d.pk: d for d in dormitories_list}

    # Build room occupancy summary once and reuse it for room filter options.
    active_room_boarder = Q(
        students__residency=Student.ResidencyStatus.BOARDING,
        students__status__in=ACTIVE_ENROLLMENT_STATUSES,
    )
    house_rooms_summary = list(
        DormitoryRoom.objects.filter(dormitory__house=house)
        .select_related("dormitory")
        .annotate(
            occupied_count=Count("students", filter=active_room_boarder),
            needs_bed_count=Count(
                "students",
                filter=active_room_boarder & Q(students__bed_number__isnull=True),
            ),
            form3_count=Count(
                "students",
                filter=active_room_boarder
                & secondary_year_q(3, "students__class_group"),
            ),
            form2_count=Count(
                "students",
                filter=active_room_boarder
                & secondary_year_q(2, "students__class_group"),
            ),
            form1_count=Count(
                "students",
                filter=active_room_boarder
                & (
                    secondary_year_q(1, "students__class_group")
                    | Q(students__class_group__isnull=True)
                ),
            ),
            shts_count=Count(
                "students",
                filter=active_room_boarder
                & Q(students__class_group__school_level=SchoolLevel.SHTS),
            ),
        )
        .order_by("dormitory__gender", "dormitory__name", "name")
    )
    for rm in house_rooms_summary:
        rm.free_places = max(rm.capacity - rm.occupied_count, 0)
    rooms_by_id = {rm.pk: rm for rm in house_rooms_summary}
    rooms_sorted_by_dorm = sorted(
        house_rooms_summary,
        key=lambda rm: (rm.dormitory.name, rm.name),
    )

    programmes_qs = (
        Programme.objects.filter(students__house=house)
        .distinct()
        .order_by("name")
    )
    class_groups_qs = (
        ClassGroup.objects.filter(students__house=house)
        .distinct()
        .order_by("name")
    )

    filter_options = {
        "dormitory": dormitories_list,
        "room": rooms_sorted_by_dorm,
        "programme": programmes_qs,
        "class_group": class_groups_qs,
    }
    in_memory_filters = {
        "dormitory": ("dormitory_id", dormitories_by_id),
        "room": ("room_id", rooms_by_id),
    }
    for name, (field_name, lookup_map) in in_memory_filters.items():
        selected_value = filter_values[name]
        if selected_value:
            try:
                selected_id = uuid.UUID(selected_value)
            except (ValueError, TypeError):
                filter_values[name] = ""
            else:
                if selected_id in lookup_map:
                    filtered_base = filtered_base.filter(**{field_name: selected_id})
                else:
                    filter_values[name] = ""

    for name, (field_name, options) in (
        ("programme", ("programme_id", programmes_qs)),
        ("class_group", ("class_group_id", class_groups_qs)),
    ):
        selected_value = filter_values[name]
        if selected_value:
            try:
                selected_id = uuid.UUID(selected_value)
            except (ValueError, TypeError):
                filter_values[name] = ""
            else:
                if options.filter(pk=selected_id).exists():
                    filtered_base = filtered_base.filter(**{field_name: selected_id})
                else:
                    filter_values[name] = ""

    if filter_values["dormitory"]:
        filter_options["room"] = [
            rm
            for rm in rooms_sorted_by_dorm
            if str(rm.dormitory_id) == filter_values["dormitory"]
        ]

    if query:
        if len(query) < 2:
            filtered_base = filtered_base.none()
        else:
            filtered_base = filtered_base.filter(
                Q(full_name__icontains=query)
                | Q(admission_no__icontains=query)
                | Q(index_number__icontains=query)
                | Q(class_group__name__icontains=query)
                | Q(programme__name__icontains=query)
                | Q(dormitory__name__icontains=query)
                | Q(room__name__icontains=query)
            )

    tab_agg = filtered_base.aggregate(
        all_count=Count("id"),
        needs_dorm=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                dormitory__isnull=True,
            ),
        ),
        needs_room=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                dormitory__isnull=False,
                room__isnull=True,
            ),
        ),
        needs_bed=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                room__isnull=False,
                bed_number__isnull=True,
            ),
        ),
        unplaced=Count(
            "id",
            filter=Q(residency=Student.ResidencyStatus.BOARDING)
            & (
                Q(dormitory__isnull=True)
                | Q(room__isnull=True)
                | Q(bed_number__isnull=True)
            ),
        ),
        placed=Count(
            "id",
            filter=Q(
                residency=Student.ResidencyStatus.BOARDING,
                dormitory__isnull=False,
                room__isnull=False,
                bed_number__isnull=False,
            ),
        ),
        day=Count(
            "id",
            filter=Q(residency=Student.ResidencyStatus.DAY),
        ),
    )
    tab_counts = {
        "all": tab_agg["all_count"] or 0,
        "needs_dorm": tab_agg["needs_dorm"] or 0,
        "needs_room": tab_agg["needs_room"] or 0,
        "needs_bed": tab_agg["needs_bed"] or 0,
        "unplaced": tab_agg["unplaced"] or 0,
        "placed": tab_agg["placed"] or 0,
        "day": tab_agg["day"] or 0,
    }

    placement_filter = request.GET.get("placement", "all").strip().lower()
    if placement_filter not in (
        "all",
        "needs_dorm",
        "needs_room",
        "needs_bed",
        "unplaced",
        "placed",
        "day",
    ):
        placement_filter = "all"

    students = filtered_base
    if placement_filter == "needs_dorm":
        students = students.filter(
            residency=Student.ResidencyStatus.BOARDING,
            dormitory__isnull=True,
        )
    elif placement_filter == "needs_room":
        students = students.filter(
            residency=Student.ResidencyStatus.BOARDING,
            dormitory__isnull=False,
            room__isnull=True,
        )
    elif placement_filter == "needs_bed":
        students = students.filter(
            residency=Student.ResidencyStatus.BOARDING,
            room__isnull=False,
            bed_number__isnull=True,
        )
    elif placement_filter == "unplaced":
        students = students.filter(
            residency=Student.ResidencyStatus.BOARDING
        ).filter(
            Q(dormitory__isnull=True)
            | Q(room__isnull=True)
            | Q(bed_number__isnull=True)
        )
    elif placement_filter == "placed":
        students = students.filter(
            residency=Student.ResidencyStatus.BOARDING,
            dormitory__isnull=False,
            room__isnull=False,
            bed_number__isnull=False,
        )
    elif placement_filter == "day":
        students = students.filter(
            residency=Student.ResidencyStatus.DAY,
        )

    students = students.select_related(
        "house", "dormitory", "room", "class_group", "programme"
    )
    students_page, pagination_query = paginate_queryset(
        students.order_by("full_name", "admission_no"),
        request,
    )
    can_assign_boarders = bool(
        request.user.is_superuser
        or (
            profile
            and (
                profile.role == StaffRole.HOUSEMASTER
                or profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES)
            )
        )
    )

    # Preserve filter query string for tabs
    tab_query_params = request.GET.copy()
    for drop_key in ("placement", "page"):
        tab_query_params.pop(drop_key, None)
    tab_filter_query = tab_query_params.urlencode()

    breadcrumbs = []
    if is_admin:
        breadcrumbs.append({"label": "Houses & Dorms", "url": reverse("core:house_list")})
    else:
        breadcrumbs.append(
            {
                "label": "Houses & Dorms",
                "url": reverse("core:house_roster", args=[house.pk]),
            }
        )
    breadcrumbs.append(
        {
            "label": house.name,
            "url": reverse("core:house_roster", args=[house.pk]),
        }
    )
    breadcrumbs.append({"label": "Boarding Roster & Placement", "url": ""})

    context = {
        "house": house,
        "all_houses": all_houses,
        "is_admin_viewer": is_admin,
        "students_page": students_page,
        "pagination_query": pagination_query,
        "tab_filter_query": tab_filter_query,
        "query": query,
        "filter_values": filter_values,
        "filter_options": filter_options,
        "gender_choices": Student.Gender.choices,
        "form_level_choices": [
            (code, cohort.label) for code, cohort in cohorts.items()
        ],
        "active_filters_count": sum(bool(v) for v in filter_values.values()),
        "search_too_short": 0 < len(query) < 2,
        "can_assign_boarders": can_assign_boarders,
        "placement_filter": placement_filter,
        "tab_counts": tab_counts,
        "house_rooms_summary": house_rooms_summary,
        "breadcrumbs": breadcrumbs,
    }
    if request.headers.get("HX-Request") == "true" and not request.headers.get(
        "HX-Boosted"
    ):
        return render(
            request,
            "core/students/partials/house_roster_workspace.html",
            context,
        )
    return render(request, "core/students/house_roster.html", context)


@login_required
@tenant_feature_required("boarding_management")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
@require_http_methods(["GET", "POST"])
def house_student_assignment_view(request, student_pk):
    """Assign a boarder in the Housemaster's house to a dormitory, room, and bed."""
    profile = get_user_profile(request.user)
    is_admin = request.user.is_superuser or bool(
        profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES)
    )
    if is_admin:
        student = get_object_or_404(
            filter_queryset_by_student_campus(
                request.user,
                Student.objects.exclude(
                    status=Student.EnrollmentStatus.COMPLETED
                ).select_related(
                    "house", "dormitory", "room", "class_group", "programme"
                ),
            ),
            pk=student_pk,
            residency=Student.ResidencyStatus.BOARDING,
        )
        house = student.house
    else:
        house = get_house_scope(request.user)
        if house is None:
            raise PermissionDenied("Select a house before assigning a boarding student.")
        student = get_object_or_404(
            Student.objects.exclude(
                status=Student.EnrollmentStatus.COMPLETED
            ).select_related("house", "dormitory", "room", "class_group", "programme"),
            pk=student_pk,
            house_id=house.pk,
            residency=Student.ResidencyStatus.BOARDING,
        )

    initial_data = {}
    if request.method == "GET":
        if "dormitory" in request.GET:
            initial_data["dormitory"] = request.GET.get("dormitory")
        if "room" in request.GET:
            initial_data["room"] = request.GET.get("room")

    form = HouseBoardingAssignmentForm(
        request.POST or None,
        initial=initial_data if (initial_data and request.method == "GET") else None,
        instance=student,
        house=house,
    )
    is_htmx = bool(
        request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")
    )
    hx_target = request.headers.get("HX-Target", "")
    before_snapshot = _placement_snapshot(student)

    if request.method == "POST" and request.POST.get("placement_action") in ("vacate_bed", "vacate_room"):
        action = request.POST.get("placement_action")
        with transaction.atomic():
            student.bed_number = None
            if action == "vacate_room":
                student.room = None
            student.full_clean()
            student.save()
            record_placement_audit(
                student,
                actor=request.user,
                before=before_snapshot,
                summary=f"Cleared {'room and bed' if action == 'vacate_room' else 'bed'} placement for {student.full_name}",
            )
        toast_msg = (
            f"Removed {student.full_name} from room & bed."
            if action == "vacate_room"
            else f"Cleared bed assignment for {student.full_name}."
        )
        if is_htmx:
            response = HttpResponse(status=204)
            response["HX-Trigger"] = json.dumps(
                {
                    "placementSaved": {
                        "studentId": str(student.pk),
                        "houseId": str(house.pk) if house else "",
                    },
                    "showToast": {"message": toast_msg, "level": "success"},
                }
            )
            return response
        messages.success(request, toast_msg)
        return redirect("core:house_roster", house_pk=house.pk) if house else redirect("core:house_student_roster")

    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                saved_student = form.save()
                record_placement_audit(
                    saved_student,
                    actor=request.user,
                    before=before_snapshot,
                    summary=f"Assigned placement for {saved_student.full_name}",
                )
        except IntegrityError:
            form.add_error(
                "bed_number",
                "That bed was assigned to another boarder. Choose a different bed.",
            )
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
        else:
            student.refresh_from_db()
            toast_msg = f"Boarding placement updated for {student.full_name}."
            if is_htmx:
                response = HttpResponse(status=204)
                response["HX-Trigger"] = json.dumps(
                    {
                        "placementSaved": {
                            "studentId": str(student.pk),
                            "houseId": str(house.pk) if house else "",
                        },
                        "showToast": {"message": toast_msg, "level": "success"},
                    }
                )
                return response
            messages.success(request, toast_msg)
            next_url = request.POST.get("next") or request.GET.get("next")
            if next_url and next_url.startswith("/"):
                return redirect(next_url)
            return redirect("core:house_student_roster")

    context = {
        "house": house,
        "student": student,
        "form": form,
        "next_url": request.GET.get("next", ""),
        "breadcrumbs": [
            {
                "label": "Houses & Dorms",
                "url": reverse("core:house_list")
                if is_admin
                else (reverse("core:house_roster", args=[house.pk]) if house else ""),
            },
            {
                "label": house.name if house else "House",
                "url": reverse("core:house_roster", args=[house.pk]) if house else "",
            },
            {"label": f"Assign Placement · {student.full_name}", "url": ""},
        ],
    }

    if is_htmx:
        if hx_target == "placement-form-fields" or (
            request.method == "GET" and ("dormitory" in request.GET or "room" in request.GET) and request.GET.get("modal") != "1"
        ):
            return render(
                request,
                "core/students/partials/placement_form_fields.html",
                context,
            )
        return render(
            request,
            "core/students/partials/placement_modal.html",
            context,
        )

    return render(
        request,
        "core/students/house_assignment.html",
        context,
    )


def _auto_allocate_beds_for_assigned_room(
    room,
    updated_students,
    *,
    house,
    actor,
    bunk_strategy=Dormitory.BunkPairingStrategy.SEQUENTIAL,
):
    """Auto-allocate available bunk slots for recently room-assigned boarders."""
    room_boarders = list(
        active_boarders()
        .select_related("class_group")
        .filter(house=house, room=room)
        .order_by("full_name", "admission_no")
    )
    occupied_slots = {
        s.bed_number for s in room_boarders if s.bed_number is not None
    }
    updated_ids = {s.pk for s in updated_students}
    unbedded = [
        s
        for s in room_boarders
        if s.pk in updated_ids and s.bed_number is None
    ]
    if not unbedded:
        return 0
    auto_map = choose_bunk_slots_for_room(
        room.capacity,
        occupied_slots,
        unbedded,
        strategy=bunk_strategy,
    )
    if not auto_map:
        return 0
    try:
        allocate_room_beds(
            room,
            auto_map,
            house=house,
            actor=actor,
        )
        return len(auto_map)
    except ValidationError:
        return 0


def _parse_nonneg_int(raw_value, default):
    if raw_value in (None, ""):
        return default
    try:
        parsed = int(raw_value)
    except (TypeError, ValueError):
        return default
    return max(parsed, 0)


@login_required
@tenant_feature_required("boarding_management")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
@require_http_methods(["GET", "POST"])
def house_bulk_room_assignment_view(request, house_pk):
    """Modal/view to assign multiple selected boarders in a house to rooms.

    Strictly enforces gender segregation: single-gender selections filter to
    matching-gender dormitories, while mixed Male + Female selections are
    automatically split into separate Boys Dormitory/Room and Girls
    Dormitory/Room selectors so boys and girls are never mixed.
    """
    house, _, _ = _resolve_house_for_roster(request, house_pk=house_pk)
    if house is None:
        raise PermissionDenied("Select a house before assigning boarding students.")

    raw_ids = (
        request.POST.getlist("student_ids")
        if request.method == "POST"
        else request.GET.getlist("student_ids")
    )
    valid_uuids = []
    for raw in raw_ids:
        for part in str(raw).split(","):
            part = part.strip()
            if not part:
                continue
            try:
                valid_uuids.append(uuid.UUID(part))
            except (ValueError, TypeError):
                continue

    students = list(
        active_boarders()
        .select_related("dormitory", "room", "class_group", "programme")
        .filter(house=house, pk__in=valid_uuids)
        .order_by("full_name", "admission_no")
    )

    male_students = [s for s in students if s.gender == Student.Gender.MALE]
    female_students = [s for s in students if s.gender == Student.Gender.FEMALE]
    mixed_gender = bool(male_students and female_students)

    is_htmx = bool(
        request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")
    )
    bunk_strategy = (
        request.POST.get("bunk_strategy")
        or request.GET.get("bunk_strategy")
        or Dormitory.BunkPairingStrategy.SEQUENTIAL
    )
    if bunk_strategy not in Dormitory.BunkPairingStrategy.values:
        bunk_strategy = Dormitory.BunkPairingStrategy.SEQUENTIAL

    form = None
    male_form = None
    female_form = None

    if mixed_gender:
        if request.method == "POST" and "save_bulk" in request.POST:
            male_form = BulkRoomAssignmentForm(
                request.POST,
                prefix="male",
                house=house,
                students=male_students,
            )
            female_form = BulkRoomAssignmentForm(
                request.POST,
                prefix="female",
                house=house,
                students=female_students,
            )
            male_valid = male_form.is_valid()
            female_valid = female_form.is_valid()
            if male_valid and female_valid:
                male_room = male_form.cleaned_data["room"]
                female_room = female_form.cleaned_data["room"]
                auto_beds = request.POST.get("auto_allocate_beds") == "1"
                try:
                    with transaction.atomic():
                        updated_male = assign_students_to_room(
                            male_students,
                            male_room,
                            house=house,
                            actor=request.user,
                        )
                        updated_female = assign_students_to_room(
                            female_students,
                            female_room,
                            house=house,
                            actor=request.user,
                        )
                        allocated_beds = 0
                        if auto_beds:
                            allocated_beds += _auto_allocate_beds_for_assigned_room(
                                male_room,
                                updated_male,
                                house=house,
                                actor=request.user,
                                bunk_strategy=bunk_strategy,
                            )
                            allocated_beds += _auto_allocate_beds_for_assigned_room(
                                female_room,
                                updated_female,
                                house=house,
                                actor=request.user,
                                bunk_strategy=bunk_strategy,
                            )
                except ValidationError as error:
                    male_form.add_error(None, " ".join(error.messages))
                else:
                    invalidate_header_context_cache(request.user, request=request)
                    toast_msg = (
                        f"Assigned {len(updated_male)} boy(s) to {male_room.dormitory.name} · {male_room.name} "
                        f"and {len(updated_female)} girl(s) to {female_room.dormitory.name} · {female_room.name}"
                    )
                    if allocated_beds:
                        toast_msg += f" with {allocated_beds} bunk bed(s) auto-allocated."
                    else:
                        toast_msg += "."
                    if is_htmx:
                        response = HttpResponse(status=204)
                        response["HX-Trigger"] = json.dumps(
                            {
                                "placementSaved": {
                                    "houseId": str(house.pk),
                                    "count": len(updated_male) + len(updated_female),
                                },
                                "showToast": {"message": toast_msg, "level": "success"},
                            }
                        )
                        return response
                    messages.success(request, toast_msg)
                    return redirect("core:house_roster", house_pk=house.pk)
        else:
            male_initial = {}
            female_initial = {}
            if request.GET.get("male-dormitory"):
                male_initial["dormitory"] = request.GET.get("male-dormitory")
            if request.GET.get("male-room"):
                male_initial["room"] = request.GET.get("male-room")
            if request.GET.get("female-dormitory"):
                female_initial["dormitory"] = request.GET.get("female-dormitory")
            if request.GET.get("female-room"):
                female_initial["room"] = request.GET.get("female-room")
            male_form = BulkRoomAssignmentForm(
                initial=male_initial or None,
                prefix="male",
                house=house,
                students=male_students,
            )
            female_form = BulkRoomAssignmentForm(
                initial=female_initial or None,
                prefix="female",
                house=house,
                students=female_students,
            )
    else:
        initial_data = {}
        if request.method == "GET" and "dormitory" in request.GET:
            initial_data["dormitory"] = request.GET.get("dormitory")
        if request.method == "GET" and "room" in request.GET:
            initial_data["room"] = request.GET.get("room")

        form = BulkRoomAssignmentForm(
            request.POST if request.method == "POST" else None,
            initial=initial_data if initial_data else None,
            house=house,
            students=students,
        )
        if request.method == "GET" and "dormitory" in request.GET and not form.is_bound:
            form = BulkRoomAssignmentForm(
                initial={"dormitory": request.GET.get("dormitory"), "room": request.GET.get("room")},
                house=house,
                students=students,
            )

        if request.method == "POST":
            if not students:
                form.add_error(None, "Select at least one active boarder in this house.")
            else:
                if form.is_valid():
                    room = form.cleaned_data["room"]
                    try:
                        updated = assign_students_to_room(
                            students,
                            room,
                            house=house,
                            actor=request.user,
                        )
                    except ValidationError as error:
                        form.add_error(None, " ".join(error.messages))
                    else:
                        auto_allocated_count = 0
                        if request.POST.get("auto_allocate_beds") == "1":
                            auto_allocated_count = _auto_allocate_beds_for_assigned_room(
                                room,
                                updated,
                                house=house,
                                actor=request.user,
                                bunk_strategy=bunk_strategy,
                            )

                        invalidate_header_context_cache(request.user, request=request)
                        if auto_allocated_count:
                            toast_msg = (
                                f"Assigned {len(updated)} boarder(s) to {room.dormitory.name} · {room.name} "
                                f"and auto-allocated {auto_allocated_count} bunk bed(s)."
                            )
                        else:
                            toast_msg = (
                                f"Assigned {len(updated)} boarder(s) to {room.dormitory.name} · {room.name}. "
                                "You can now allocate their beds individually or dually."
                            )
                        if is_htmx:
                            response = HttpResponse(status=204)
                            response["HX-Trigger"] = json.dumps(
                                {
                                    "placementSaved": {
                                        "houseId": str(house.pk),
                                        "roomId": str(room.pk),
                                        "count": len(updated),
                                    },
                                    "showToast": {"message": toast_msg, "level": "success"},
                                }
                            )
                            return response
                        messages.success(request, toast_msg)
                        return redirect("core:house_roster", house_pk=house.pk)

    single_gender_label = ""
    if not mixed_gender and students:
        single_gender_label = (
            "Boys Dormitories Only"
            if male_students
            else "Girls Dormitories Only"
        )

    already_assigned_students = [s for s in students if s.room_id is not None]
    context = {
        "house": house,
        "students": students,
        "already_assigned_students": already_assigned_students,
        "male_students": male_students,
        "female_students": female_students,
        "student_ids_csv": ",".join(str(s.pk) for s in students),
        "form": form,
        "male_form": male_form,
        "female_form": female_form,
        "mixed_gender": mixed_gender,
        "single_gender_label": single_gender_label,
        "bunk_strategy": bunk_strategy,
        "bunk_strategy_choices": Dormitory.BunkPairingStrategy.choices,
    }
    return render(
        request,
        "core/students/partials/bulk_room_modal.html",
        context,
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
@require_http_methods(["GET", "POST"])
def house_auto_placement_view(request, house_pk):
    """Modal/view for configuring form-mix quotas and running automatic placement."""
    house, _, _ = _resolve_house_for_roster(request, house_pk=house_pk)
    if house is None:
        raise PermissionDenied("Select a house before running automatic placement.")

    dormitories = list(
        Dormitory.objects.filter(house=house).order_by("gender", "name")
    )
    params = request.POST if request.method == "POST" else request.GET

    raw_dorm_id = (params.get("dormitory") or "").strip()
    selected_dorm = None
    if raw_dorm_id:
        try:
            parsed_dorm_id = uuid.UUID(raw_dorm_id)
        except (TypeError, ValueError):
            parsed_dorm_id = None
        if parsed_dorm_id:
            selected_dorm = next(
                (d for d in dormitories if d.pk == parsed_dorm_id), None
            )

    ref_dorm = selected_dorm or (dormitories[0] if dormitories else None)
    form3_per_room = _parse_nonneg_int(
        params.get("form3_per_room"),
        ref_dorm.form3_per_room if ref_dorm else 2,
    )
    form2_per_room = _parse_nonneg_int(
        params.get("form2_per_room"),
        ref_dorm.form2_per_room if ref_dorm else 2,
    )
    form1_per_room = _parse_nonneg_int(
        params.get("form1_per_room"),
        ref_dorm.form1_per_room if ref_dorm else 4,
    )

    config_submitted = params.get("config_submitted") == "1"
    if config_submitted:
        strict_form_quota = params.get("strict_form_quota") == "1"
        auto_allocate_beds = params.get("auto_allocate_beds") == "1"
        save_config = params.get("save_config") == "1"
    else:
        strict_form_quota = ref_dorm.strict_form_quota if ref_dorm else False
        auto_allocate_beds = True
        save_config = True

    scope = (params.get("scope") or "unplaced").strip()
    if scope not in ("unplaced", "needs_room"):
        scope = "unplaced"

    bunk_strategy = (
        params.get("bunk_strategy")
        or (
            ref_dorm.bunk_pairing_strategy
            if ref_dorm
            else Dormitory.BunkPairingStrategy.SENIOR_LOWER
        )
    )
    if bunk_strategy not in Dormitory.BunkPairingStrategy.values:
        bunk_strategy = Dormitory.BunkPairingStrategy.SENIOR_LOWER

    is_htmx = bool(
        request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")
    )
    error_message = ""

    if request.method == "POST" and params.get("intent") == "execute":
        try:
            plan = execute_auto_placement(
                house,
                dormitory=selected_dorm,
                scope=scope,
                form3_per_room=form3_per_room,
                form2_per_room=form2_per_room,
                form1_per_room=form1_per_room,
                strict_form_quota=strict_form_quota,
                bunk_strategy=bunk_strategy,
                auto_allocate_beds=auto_allocate_beds,
                save_config=save_config,
                actor=request.user,
            )
        except ValidationError as exc:
            error_message = " ".join(exc.messages)
            plan = plan_auto_placement(
                house,
                dormitory=selected_dorm,
                scope=scope,
                form3_per_room=form3_per_room,
                form2_per_room=form2_per_room,
                form1_per_room=form1_per_room,
                strict_form_quota=strict_form_quota,
                bunk_strategy=bunk_strategy,
                auto_allocate_beds=auto_allocate_beds,
            )
        else:
            invalidate_header_context_cache(request.user, request=request)
            if plan["total_affected"] > 0:
                toast_msg = (
                    f"Auto-placed {plan['total_room_assignments']} boarder(s) into rooms "
                    f"({plan['male_placed_count']} Boys, {plan['female_placed_count']} Girls)"
                )
                if plan["total_bed_assignments"]:
                    toast_msg += f" and allocated {plan['total_bed_assignments']} bunk bed(s)."
                else:
                    toast_msg += "."
                toast_level = "success"
            else:
                toast_msg = (
                    "No eligible boarders could be auto-placed under the current "
                    "room capacities and form quotas."
                )
                toast_level = "warning"

            if is_htmx:
                response = HttpResponse(status=204)
                response["HX-Trigger"] = json.dumps(
                    {
                        "placementSaved": {
                            "houseId": str(house.pk),
                            "count": plan["total_affected"],
                        },
                        "showToast": {"message": toast_msg, "level": toast_level},
                    }
                )
                return response
            messages.success(request, toast_msg)
            return redirect("core:house_roster", house_pk=house.pk)
    else:
        plan = plan_auto_placement(
            house,
            dormitory=selected_dorm,
            scope=scope,
            form3_per_room=form3_per_room,
            form2_per_room=form2_per_room,
            form1_per_room=form1_per_room,
            strict_form_quota=strict_form_quota,
            bunk_strategy=bunk_strategy,
            auto_allocate_beds=auto_allocate_beds,
        )

    enabled_levels = SchoolConfiguration.get_solo().enabled_levels
    form_year_labels = {
        str(year): " / ".join(
            cohort.label
            for cohort in school_cohorts(
                SECONDARY_SCHOOL_LEVELS.intersection(enabled_levels)
                or {SchoolLevel.SHS}
            )
            if cohort.grade == year
        )
        for year in (1, 2, 3)
    }
    context = {
        "house": house,
        "dormitories": dormitories,
        "selected_dorm": selected_dorm,
        "scope": scope,
        "form3_per_room": form3_per_room,
        "form2_per_room": form2_per_room,
        "form1_per_room": form1_per_room,
        "form_year_labels": form_year_labels,
        "strict_form_quota": strict_form_quota,
        "bunk_strategy": bunk_strategy,
        "bunk_strategy_choices": Dormitory.BunkPairingStrategy.choices,
        "auto_allocate_beds": auto_allocate_beds,
        "save_config": save_config,
        "plan": plan,
        "error_message": error_message,
    }
    return render(
        request,
        "core/students/partials/auto_placement_modal.html",
        context,
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
@require_http_methods(["GET", "POST"])
def house_room_bed_allocation_view(request, house_pk, room_pk):
    """Modal/view to allocate beds individually or dually (Upper+Lower bunk) in a room."""
    house, _, _ = _resolve_house_for_roster(request, house_pk=house_pk)
    if house is None:
        raise PermissionDenied("Select a house before allocating beds.")

    room = get_object_or_404(
        DormitoryRoom.objects.select_related("dormitory", "dormitory__house"),
        pk=room_pk,
        dormitory__house=house,
    )
    is_htmx = bool(
        request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")
    )
    error_message = ""

    if request.method == "POST":
        mode = request.POST.get("mode", "individual").strip()
        room_boarders = list(
            active_boarders()
            .filter(house=house, room=room)
            .order_by("full_name", "admission_no")
        )
        try:
            if mode == "dual":
                bunk_number = int(request.POST.get("bunk_number", "0"))
                upper_student_id = request.POST.get("upper_student_id", "").strip()
                lower_student_id = request.POST.get("lower_student_id", "").strip()
                if bunk_number < 1:
                    raise ValidationError("Select a double-decker bunk unit.")
                upper_slot = (bunk_number - 1) * 2 + 1
                lower_slot = upper_slot + 1
                if lower_slot > room.capacity:
                    raise ValidationError(
                        f"Bunk {bunk_number} does not have both Upper and Lower slots within {room.name}'s capacity."
                    )
                if not upper_student_id and not lower_student_id:
                    raise ValidationError(
                        "Select at least one boarder for the Upper or Lower bunk slot."
                    )
                if upper_student_id and lower_student_id and upper_student_id == lower_student_id:
                    raise ValidationError(
                        "Choose two different boarders for the Upper and Lower bunk slots."
                    )
                dual_map = {}
                if upper_student_id:
                    dual_map[upper_student_id] = upper_slot
                if lower_student_id:
                    dual_map[lower_student_id] = lower_slot
                allocate_room_beds(room, dual_map, house=house, actor=request.user)
                toast_msg = f"Updated Bunk {bunk_number} (Upper & Lower) in {room.name}."
            elif mode == "autofill":
                occupied_slots = {
                    s.bed_number for s in room_boarders if s.bed_number is not None
                }
                free_slots = [
                    slot
                    for slot in range(1, room.capacity + 1)
                    if slot not in occupied_slots
                ]
                unbedded = [s for s in room_boarders if s.bed_number is None]
                if not unbedded:
                    raise ValidationError("All boarders in this room already have a bed assigned.")
                auto_map = {
                    str(student.pk): slot
                    for student, slot in zip(unbedded, free_slots)
                }
                allocate_room_beds(room, auto_map, house=house, actor=request.user)
                toast_msg = f"Auto-assigned {len(auto_map)} bed(s) in {room.name}."
            else:
                bed_map = {}
                for student in room_boarders:
                    field_key = f"bed_{student.pk}"
                    if field_key in request.POST:
                        bed_map[str(student.pk)] = request.POST.get(field_key)
                allocate_room_beds(room, bed_map, house=house, actor=request.user)
                toast_msg = f"Saved bed allocations for {room.name}."
        except (ValidationError, ValueError) as exc:
            error_message = (
                " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            )
        else:
            invalidate_header_context_cache(request.user, request=request)
            if is_htmx:
                response = HttpResponse(status=204)
                response["HX-Trigger"] = json.dumps(
                    {
                        "placementSaved": {
                            "houseId": str(house.pk),
                            "roomId": str(room.pk),
                        },
                        "showToast": {"message": toast_msg, "level": "success"},
                    }
                )
                return response
            messages.success(request, toast_msg)
            return redirect("core:house_roster", house_pk=house.pk)

    room_boarders = list(
        active_boarders()
        .select_related("class_group", "programme")
        .filter(house=house, room=room)
        .order_by("bed_number", "full_name", "admission_no")
    )
    unbedded_boarders = [s for s in room_boarders if s.bed_number is None]
    bunks = build_room_bunk_layout(room)
    slot_choices = [
        (
            slot,
            format_bed_label(slot, room.capacity, include_slot=True),
        )
        for slot in range(1, room.capacity + 1)
    ]

    context = {
        "house": house,
        "room": room,
        "dormitory": room.dormitory,
        "room_boarders": room_boarders,
        "unbedded_boarders": unbedded_boarders,
        "bunks": bunks,
        "slot_choices": slot_choices,
        "error_message": error_message,
    }
    return render(
        request,
        "core/students/partials/room_bed_allocation_modal.html",
        context,
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(
    *SCHOOL_WIDE_BOARDING_ROLES,
    StaffRole.HOUSEMASTER,
)
@require_http_methods(["GET", "POST"])
def house_assign_vacant_bed_view(request, house_pk, room_pk, slot_number):
    """Modal/view to assign an eligible boarder directly to a vacant bed slot in a room."""
    house, _, _ = _resolve_house_for_roster(request, house_pk=house_pk)
    if house is None:
        raise PermissionDenied("Select a house before assigning beds.")

    room = get_object_or_404(
        DormitoryRoom.objects.select_related("dormitory", "dormitory__house"),
        pk=room_pk,
        dormitory__house=house,
    )
    if slot_number < 1 or slot_number > room.capacity:
        raise Http404(f"Bed slot {slot_number} is out of bounds for {room.name}.")

    current_occupant = (
        active_boarders()
        .filter(room=room, bed_number=slot_number)
        .first()
    )

    dorm_gender = room.dormitory.gender
    expected_student_gender = (
        Student.Gender.MALE
        if dorm_gender == Dormitory.GenderBlock.MALE
        else Student.Gender.FEMALE
    )

    is_htmx = bool(
        request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")
    )
    error_message = ""

    if request.method == "POST":
        student_id = parse_uuid_parameter(
            request.POST.get("student_id", "").strip(), "student"
        )
        if isinstance(student_id, HttpResponse):
            return student_id
        if not student_id:
            error_message = "Select a student to assign to this bed slot."
        else:
            student = (
                active_boarders()
                .filter(pk=student_id, house=house, gender=expected_student_gender)
                .first()
            )
            if not student:
                error_message = "Selected student is not eligible for this dormitory room."
            elif current_occupant and current_occupant.pk != student.pk:
                error_message = f"Bed slot {slot_number} is already occupied by {current_occupant.full_name}."
            else:
                before_snapshot = _placement_snapshot(student)
                try:
                    with transaction.atomic():
                        student.dormitory = room.dormitory
                        student.room = room
                        student.bed_number = slot_number
                        student.full_clean()
                        student.save()
                        record_placement_audit(
                            student,
                            actor=request.user,
                            before=before_snapshot,
                            summary=(
                                f"Assigned {student.full_name} to {room.dormitory.name} · "
                                f"{room.name} · Bed slot {slot_number}"
                            ),
                        )
                except ValidationError as exc:
                    error_message = " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
                else:
                    invalidate_header_context_cache(request.user, request=request)
                    toast_msg = (
                        f"Assigned {student.full_name} to {room.dormitory.name} · "
                        f"{room.name} (Bed slot {slot_number})."
                    )
                    if is_htmx:
                        response = HttpResponse(status=204)
                        response["HX-Trigger"] = json.dumps(
                            {
                                "placementSaved": {
                                    "houseId": str(house.pk),
                                    "roomId": str(room.pk),
                                },
                                "showToast": {"message": toast_msg, "level": "success"},
                            }
                        )
                        return response
                    messages.success(request, toast_msg)
                    return redirect("core:house_bunk_chart", house_pk=house.pk)

    room_unbedded = list(
        active_boarders()
        .select_related("class_group", "programme")
        .filter(house=house, room=room, bed_number__isnull=True)
        .order_by("full_name")
    )
    unplaced_boarders = list(
        active_boarders()
        .select_related("class_group", "programme")
        .filter(house=house, gender=expected_student_gender, room__isnull=True)
        .order_by("full_name")
    )

    bed_label = format_bed_label(slot_number, room.capacity, include_slot=True)
    bunk_number = (slot_number - 1) // 2 + 1
    position = "Upper" if slot_number % 2 == 1 else "Lower"

    context = {
        "house": house,
        "room": room,
        "dormitory": room.dormitory,
        "slot_number": slot_number,
        "bunk_number": bunk_number,
        "position": position,
        "bed_label": bed_label,
        "current_occupant": current_occupant,
        "room_unbedded": room_unbedded,
        "unplaced_boarders": unplaced_boarders,
        "error_message": error_message,
    }
    return render(
        request,
        "core/students/partials/assign_vacant_bed_modal.html",
        context,
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(
    *SCHOOL_WIDE_BOARDING_ROLES,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
)
@require_GET
def house_bunk_chart_view(request, house_pk):
    """Printable and CSV-exportable room & double-decker bunk chart for a house."""
    house, _, is_admin = _resolve_house_for_roster(request, house_pk=house_pk)
    if house is None:
        raise PermissionDenied("Select a house to view the bunk chart.")

    dormitories = list(
        Dormitory.objects.filter(house=house)
        .prefetch_related("rooms")
        .order_by("name")
    )
    dorm_id = request.GET.get("dormitory", "").strip()
    selected_dorm = None
    if dorm_id:
        try:
            parsed_dorm = uuid.UUID(dorm_id)
        except (ValueError, TypeError):
            pass
        else:
            selected_dorm = next(
                (d for d in dormitories if d.pk == parsed_dorm), None
            )

    target_dorms = [selected_dorm] if selected_dorm else dormitories

    # Pre-fetch all boarders assigned to target rooms in a single query pass
    all_target_room_ids = [
        rm.pk for dorm in target_dorms for rm in dorm.rooms.all()
    ]
    all_room_boarders = (
        active_boarders()
        .select_related("class_group", "programme")
        .filter(house=house, room_id__in=all_target_room_ids)
        .order_by("full_name", "admission_no")
    )
    occupants_by_room = defaultdict(dict)
    unbedded_by_room = defaultdict(list)
    for s in all_room_boarders:
        if s.bed_number is not None:
            occupants_by_room[s.room_id][s.bed_number] = s
        else:
            unbedded_by_room[s.room_id].append(s)

    chart_blocks = []
    for dorm in target_dorms:
        rooms_data = []
        for rm in dorm.rooms.all().order_by("name"):
            bunks = build_room_bunk_layout(rm, occupants=occupants_by_room[rm.pk])
            unbedded = unbedded_by_room[rm.pk]
            rooms_data.append(
                {
                    "room": rm,
                    "bunks": bunks,
                    "unbedded": unbedded,
                }
            )
        chart_blocks.append({"dormitory": dorm, "rooms": rooms_data})

    if request.GET.get("format") == "csv":
        response = HttpResponse(content_type="text/csv")
        slug_name = house.name.lower().replace(" ", "_")
        response["Content-Disposition"] = (
            f'attachment; filename="{slug_name}_bunk_chart.csv"'
        )
        writer = csv.writer(response)
        writer.writerow(
            [
                "House",
                "Dormitory",
                "Room",
                "Bunk Unit",
                "Slot Number",
                "Position",
                "Student Name",
                "Admission No.",
                "Class",
                "Programme",
            ]
        )
        for block in chart_blocks:
            dorm = block["dormitory"]
            for rm_entry in block["rooms"]:
                rm = rm_entry["room"]
                for bunk in rm_entry["bunks"]:
                    for slot in (bunk["upper"], bunk["lower"]):
                        if slot is None:
                            continue
                        occ = slot["occupant"]
                        writer.writerow(
                            [
                                house.name,
                                dorm.name,
                                rm.name,
                                f"Bed {bunk['bunk_number']}",
                                slot["slot_number"],
                                slot["position"],
                                occ.full_name if occ else "VACANT",
                                occ.admission_no if occ else "",
                                str(occ.class_group) if (occ and occ.class_group) else "",
                                occ.programme.name if (occ and occ.programme) else "",
                            ]
                        )
                for unbedded_student in rm_entry["unbedded"]:
                    writer.writerow(
                        [
                            house.name,
                            dorm.name,
                            rm.name,
                            "Awaiting Bed",
                            "",
                            "",
                            unbedded_student.full_name,
                            unbedded_student.admission_no,
                            str(unbedded_student.class_group or ""),
                            unbedded_student.programme.name if unbedded_student.programme else "",
                        ]
                    )
        return response

    breadcrumbs = [
        {
            "label": "Houses & Dorms",
            "url": reverse("core:house_list")
            if is_admin
            else reverse("core:house_roster", args=[house.pk]),
        },
        {
            "label": house.name,
            "url": reverse("core:house_roster", args=[house.pk]),
        },
        {"label": "Printable Room & Bunk Chart", "url": ""},
    ]
    return render(
        request,
        "core/students/house_bunk_chart.html",
        {
            "house": house,
            "dormitories": dormitories,
            "selected_dorm": selected_dorm,
            "chart_blocks": chart_blocks,
            "can_assign_beds": has_entitled_role(
                request.user, *SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER
            ),
            "breadcrumbs": breadcrumbs,
        },
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_GET
def admission_applications_view(request):
    applications = filter_queryset_by_campus(
        request.user,
        AdmissionApplication.objects.select_related(
            "programme",
            "academic_year",
            "created_by",
            "decided_by",
            "student",
        )
        .prefetch_related("document_checklist")
        .all()
        .order_by("-created_at"),
        "campus_id",
    )
    show_waiting = request.GET.get("show") == "waiting"
    if show_waiting:
        applications = applications.filter(status__in=ADMISSIONS_WAITING)
    page = Paginator(applications, 50).get_page(request.GET.get("page"))
    for application in page.object_list:
        required_documents = [
            document
            for document in application.document_checklist.all()
            if document.is_required_snapshot
        ]
        application.required_document_count = len(required_documents)
        application.verified_required_document_count = sum(
            bool(document.verified_at) for document in required_documents
        )
    return render(
        request,
        "core/admissions/list.html",
        {"applications": page, "show_waiting": show_waiting},
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_GET
def admission_application_detail_view(request, application_pk):
    application = get_object_or_404(
        filter_queryset_by_campus(
            request.user,
            AdmissionApplication.objects.select_related(
                "programme",
                "academic_year",
                "created_by",
                "decided_by",
                "student",
                "registered_by",
            ),
            "campus_id",
        ),
        pk=application_pk,
    )
    documents = list(
        application.document_checklist.select_related(
            "requirement",
            "received_by",
            "verified_by",
        )
    )
    required_documents = [
        document for document in documents if document.is_required_snapshot
    ]
    required_documents_complete = all(
        document.verified_at for document in required_documents
    )
    verified_timestamps = [
        document.verified_at
        for document in required_documents
        if document.verified_at
    ]
    decision_complete = application.status in (
        AdmissionApplication.Status.ACCEPTED,
        AdmissionApplication.Status.DECLINED,
        AdmissionApplication.Status.REGISTERED,
    )
    timeline = [
        {
            "label": "Application received",
            "complete": True,
            "timestamp": application.created_at,
        },
        {
            "label": "Required documents verified",
            "complete": required_documents_complete,
            "timestamp": max(verified_timestamps, default=None),
        },
        {
            "label": "Admission decision",
            "complete": decision_complete,
            "timestamp": application.decided_at,
        },
        {
            "label": "Student registered",
            "complete": application.status == AdmissionApplication.Status.REGISTERED,
            "timestamp": application.registered_at,
        },
    ]
    return render(
        request,
        "core/admissions/detail.html",
        {
            "application": application,
            "documents": documents,
            "required_documents_complete": required_documents_complete,
            "required_document_count": len(required_documents),
            "verified_required_document_count": sum(
                bool(document.verified_at) for document in required_documents
            ),
            "timeline": timeline,
        },
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_http_methods(["GET", "POST"])
def admission_document_requirements_view(request):
    form = AdmissionDocumentRequirementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            requirement = form.save()
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.ADMIN_EDIT,
                summary="Admission document requirement configured.",
                target_type="AdmissionDocumentRequirement",
                target_id=requirement.pk,
                after={
                    "name": requirement.name,
                    "description": requirement.description,
                    "is_required": requirement.is_required,
                    "is_active": requirement.is_active,
                    "sort_order": requirement.sort_order,
                },
                metadata={"event": "admission_document_requirement_created"},
            )
        messages.success(request, "Document requirement added.")
        return redirect("core:admission_requirements")

    requirements = AdmissionDocumentRequirement.objects.all()
    return render(
        request,
        "core/admissions/requirements.html",
        {
            "form": form,
            "requirements": requirements,
        },
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_http_methods(["GET", "POST"])
def admission_document_requirement_edit_view(request, requirement_pk):
    requirement = get_object_or_404(
        AdmissionDocumentRequirement,
        pk=requirement_pk,
    )
    before = {
        "name": requirement.name,
        "description": requirement.description,
        "is_required": requirement.is_required,
        "is_active": requirement.is_active,
        "sort_order": requirement.sort_order,
    }
    form = AdmissionDocumentRequirementForm(
        request.POST or None,
        instance=requirement,
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            requirement = form.save()
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.ADMIN_EDIT,
                summary="Admission document requirement updated.",
                target_type="AdmissionDocumentRequirement",
                target_id=requirement.pk,
                before=before,
                after={
                    "name": requirement.name,
                    "description": requirement.description,
                    "is_required": requirement.is_required,
                    "is_active": requirement.is_active,
                    "sort_order": requirement.sort_order,
                },
                metadata={"event": "admission_document_requirement_updated"},
            )
        messages.success(request, "Document requirement updated.")
        return redirect("core:admission_requirements")

    return render(
        request,
        "core/admissions/requirements.html",
        {
            "form": form,
            "requirements": AdmissionDocumentRequirement.objects.all(),
            "editing_requirement": requirement,
        },
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_POST
def admission_application_document_update_view(
    request,
    application_pk,
    document_pk,
):
    try:
        with transaction.atomic():
            application = get_object_or_404(
                filter_queryset_by_campus(
                    request.user,
                    AdmissionApplication.objects.select_for_update(),
                    "campus_id",
                ),
                pk=application_pk,
            )
            document = get_object_or_404(
                AdmissionApplicationDocument.objects.select_for_update(),
                pk=document_pk,
                application=application,
            )
            if application.status in (
                AdmissionApplication.Status.DECLINED,
                AdmissionApplication.Status.REGISTERED,
            ):
                raise ValidationError(
                    "Documents cannot be changed after an application is declined or registered."
                )

            action = request.POST.get("action")
            if action == "received":
                changed = document.received_at is None
                document.record_received(actor=request.user)
                event = "admission_document_received"
                summary = "Admission document receipt recorded."
            elif action == "verify":
                changed = document.verified_at is None
                document.verify(actor=request.user)
                event = "admission_document_verified"
                summary = "Admission document verified."
            else:
                raise ValidationError("Choose a valid document checklist action.")

            if changed:
                AuditEvent.record(
                    actor=request.user,
                    action=AuditEvent.Action.ADMIN_EDIT,
                    summary=summary,
                    target_type="AdmissionApplicationDocument",
                    target_id=document.pk,
                    after={"name": document.name_snapshot, "action": action},
                    metadata={
                        "event": event,
                        "application_id": str(application.pk),
                    },
                )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Document checklist updated.")

    return redirect("core:admission_detail", application_pk=application_pk)


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_http_methods(["GET", "POST"])
def admission_application_create_view(request):
    form = AdmissionApplicationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            application = form.save(commit=False)
            application.created_by = request.user
            application.save()
            AdmissionApplicationDocument.objects.bulk_create(
                [
                    AdmissionApplicationDocument(
                        application=application,
                        requirement=requirement,
                        name_snapshot=requirement.name,
                        description_snapshot=requirement.description,
                        is_required_snapshot=requirement.is_required,
                        sort_order=requirement.sort_order,
                    )
                    for requirement in AdmissionDocumentRequirement.objects.filter(
                        is_active=True
                    ).order_by("sort_order", "name")
                ]
            )
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.ADMIN_EDIT,
                summary="Admission application submitted.",
                target_type="AdmissionApplication",
                target_id=application.pk,
                after={"status": application.status},
                metadata={
                    "event": "application_created",
                    "actor_display_name": (
                        request.user.get_full_name() or request.user.get_username()
                    ),
                },
            )
        messages.success(request, "Admission application recorded.")
        return redirect("core:admission_detail", application_pk=application.pk)

    return render(
        request,
        "core/admissions/form.html",
        {"form": form},
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_POST
def admission_application_decide_view(request, application_pk):
    form = AdmissionDecisionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a decision and provide its reason.")
        return redirect("core:admission_detail", application_pk=application_pk)

    try:
        with transaction.atomic():
            application = get_object_or_404(
                filter_queryset_by_campus(
                    request.user,
                    AdmissionApplication.objects.select_for_update(),
                    "campus_id",
                ),
                pk=application_pk,
            )
            if (
                form.cleaned_data["decision"]
                == AdmissionApplication.Status.ACCEPTED
                and not application.required_documents_verified()
            ):
                raise ValidationError(
                    "Verify all required documents before accepting this application."
                )
            previous_status = application.status
            application.decide(
                decision=form.cleaned_data["decision"],
                reason=form.cleaned_data["decision_reason"],
                reviewer=request.user,
            )
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.ADMIN_EDIT,
                summary="Admission application decision recorded.",
                target_type="AdmissionApplication",
                target_id=application.pk,
                before={"status": previous_status},
                after={"status": application.status},
                metadata={
                    "event": "application_decision",
                    "actor_display_name": (
                        request.user.get_full_name() or request.user.get_username()
                    ),
                },
            )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("core:admission_detail", application_pk=application_pk)

    messages.success(request, "Admission decision recorded.")
    return redirect("core:admission_detail", application_pk=application_pk)


def _student_saved_message(form, student):
    """Say the student is saved, and name the number when it had to change."""
    message = f"Student record saved for {student.full_name}."
    typed = form.data.get("admission_no", "").strip()
    if form.used_suggested_number and student.admission_no != typed:
        message += (
            f" {typed} had just been used, so the admission number is "
            f"{student.admission_no}."
        )
    return message


@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
def student_registration_view(request, student_pk=None, application_pk=None):
    profile = get_user_profile(request.user)
    _require_academic_head_workspace(
        request, other_roles=SCHOOL_WIDE_BOARDING_ROLES
    )
    if student_pk and application_pk:
        raise Http404
    if (
        student_pk is None
        and not request.user.is_superuser
        and not (profile and profile.has_role(*STUDENT_MANAGEMENT_ROLES))
    ):
        raise PermissionDenied(
            "Only school administrators can register new students; you may update existing student records."
        )
    application = None
    initial = None
    if application_pk:
        application = get_object_or_404(
            filter_queryset_by_campus(
                request.user,
                AdmissionApplication.objects.select_related("programme", "student"),
                "campus_id",
            ),
            pk=application_pk,
        )
        if (
            application.status != AdmissionApplication.Status.ACCEPTED
            or application.student_id
            or not application.required_documents_verified()
        ):
            messages.error(
                request,
                "This accepted application is not ready for student registration.",
            )
            return redirect("core:admission_detail", application_pk=application.pk)
        initial = {
            "full_name": application.applicant_full_name,
            "gender": application.applicant_gender,
            "date_of_birth": application.date_of_birth,
            "school_level": application.school_level,
            "programme": application.programme_id,
            "campus": application.campus_id,
            "guardian_name": application.guardian_full_name,
            "guardian_phone": application.guardian_phone_number,
        }
    student = (
        get_object_or_404(
            filter_queryset_by_campus(
                request.user,
                Student.objects.select_related(
                    "guardian",
                    "secondary_guardian",
                    "room",
                ),
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            ),
            pk=student_pk,
        )
        if student_pk
        else None
    )
    form = StudentRegistrationForm(
        request.POST or None,
        request.FILES or None,
        instance=student,
        initial=initial,
        actor=request.user,
    )
    campus_scope = get_campus_scope(request.user)
    if campus_scope is not None:
        # Use the assigned campus even when it is inactive: scope never widens.
        form.fields["campus"].queryset = Campus.objects.filter(pk=campus_scope.pk)
        for name, lookup in (
            ("house", "campus_id"),
            ("dormitory", "house__campus_id"),
            ("class_group", "campus_id"),
        ):
            options = form.fields[name].queryset
            scoped = campus_filter_q(campus_scope, lookup)
            current_id = getattr(student, f"{name}_id", None)
            if current_id:
                scoped |= Q(pk=current_id)
            form.fields[name].queryset = options.filter(scoped)
    if request.method == "POST" and form.is_valid():
        if application:
            try:
                with transaction.atomic():
                    application = get_object_or_404(
                        AdmissionApplication.objects.select_for_update(),
                        pk=application.pk,
                    )
                    if (
                        application.status != AdmissionApplication.Status.ACCEPTED
                        or application.student_id
                        or not application.required_documents_verified()
                    ):
                        raise ValidationError(
                            "This application has changed and is no longer ready for registration."
                        )
                    saved_student = form.save()
                    application.register_student(
                        student=saved_student,
                        actor=request.user,
                    )
                    AuditEvent.record(
                        actor=request.user,
                        action=AuditEvent.Action.ADMIN_EDIT,
                        summary="Accepted applicant registered as a student.",
                        target_type="AdmissionApplication",
                        target_id=application.pk,
                        before={"status": AdmissionApplication.Status.ACCEPTED},
                        after={
                            "status": AdmissionApplication.Status.REGISTERED,
                            "student_id": str(saved_student.pk),
                        },
                        metadata={"event": "application_registered"},
                    )
            except IntegrityError:
                form.add_error(
                    None,
                    "A student identifier was just used by another record. "
                    "Refresh the registry and check the admission and index numbers.",
                )
            except ValidationError as error:
                form.add_error(None, " ".join(error.messages))
            else:
                invalidate_header_context_cache(request.user, request=request)
                messages.success(
                    request,
                    _student_saved_message(form, saved_student),
                )
                return redirect(
                    "core:admission_detail",
                    application_pk=application.pk,
                )
        else:
            try:
                saved_student = form.save()
            except IntegrityError:
                form.add_error(
                    None,
                    "A student identifier was just used by another record. "
                    "Refresh the registry and check the admission and index numbers.",
                )
            else:
                invalidate_header_context_cache(request.user, request=request)
                messages.success(
                    request,
                    _student_saved_message(form, saved_student),
                )
                return redirect("core:student_registry")
    return render(
        request,
        "core/students/registration_form.html",
        {
            "form": form,
            "student": student,
            "admission_application": application,
        },
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
def student_promotion_view(request):
    current_year = AcademicYear.objects.filter(is_current=True).first()
    preview_token = ""
    if request.method == "POST":
        form = StudentPromotionForm(request.POST)
        if form.is_valid():
            try:
                preview = signing.loads(
                    request.POST.get("preview_token", ""),
                    salt="core.student_promotion_preview",
                    max_age=20 * 60,
                )
                expected_cohort_digest = (
                    preview.get("cohort_digest") if isinstance(preview, dict) else None
                )
                if (
                    not isinstance(preview, dict)
                    or preview.get("academic_year")
                    != str(form.cleaned_data["academic_year"].pk)
                    or preview.get("source_class")
                    != str(form.cleaned_data["source_class"].pk)
                    or preview.get("target_class")
                    != str(form.cleaned_data["target_class"].pk)
                    or preview.get("user") != str(request.user.pk)
                    or not isinstance(expected_cohort_digest, str)
                ):
                    raise ValueError(
                        "This preview is invalid or expired. Review a new preview before promoting."
                    )
                promoted_count = promote_student_cohort(
                    academic_year=form.cleaned_data["academic_year"],
                    source_class=form.cleaned_data["source_class"],
                    target_class=form.cleaned_data["target_class"],
                    actor=request.user,
                    expected_cohort_digest=expected_cohort_digest,
                )
            except signing.BadSignature:
                form.add_error(
                    None,
                    "This preview is invalid or expired. Review a new preview before promoting.",
                )
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                messages.success(
                    request,
                    f"Promoted {promoted_count} student(s) into "
                    f"{form.cleaned_data['target_class'].name} for "
                    f"{form.cleaned_data['academic_year'].name}.",
                )
                return redirect("core:student_promotion")
    else:
        form = StudentPromotionForm(
            request.GET if request.GET.get("preview") else None,
            initial={"academic_year": current_year.pk if current_year else None},
        )

    preview_students = []
    preview_ready = bool(
        request.method == "GET" and request.GET.get("preview") and form.is_valid()
    )
    if preview_ready:
        preview_students = list(
            Student.objects.filter(
                class_group=form.cleaned_data["source_class"],
                status=Student.EnrollmentStatus.ENROLLED,
            )
            .select_related("programme", "house")
            .order_by("full_name", "admission_no")
        )
        preview_token = signing.dumps(
            {
                "academic_year": str(form.cleaned_data["academic_year"].pk),
                "source_class": str(form.cleaned_data["source_class"].pk),
                "target_class": str(form.cleaned_data["target_class"].pk),
                "cohort_digest": student_cohort_digest(preview_students),
                "user": str(request.user.pk),
            },
            salt="core.student_promotion_preview",
        )
    return render(
        request,
        "core/students/promotion.html",
        {
            "form": form,
            "preview_students": preview_students,
            "preview_ready": preview_ready,
            "preview_token": preview_token,
        },
    )


@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
@require_GET
def student_registration_options_view(request):
    _require_academic_head_workspace(
        request, other_roles=SCHOOL_WIDE_BOARDING_ROLES
    )
    option_type = request.GET.get("type")
    extra = {}
    if option_type == "class_groups":
        # Keep this in step with StudentRegistrationForm: classes with no
        # programme are valid values for the model, so they must be offered
        # here as well or the dropdown and the form will disagree.
        class_filter = Q(programme__isnull=True)
        raw_programme_id = request.GET.get("programme_id", "")
        if raw_programme_id or not SchoolConfiguration.get_solo().has_basic_levels:
            try:
                programme_id = uuid.UUID(raw_programme_id)
            except (TypeError, ValueError):
                return HttpResponseBadRequest("A valid programme is required.")
            class_filter |= Q(
                programme=get_object_or_404(Programme, pk=programme_id)
            )
        options = filter_queryset_by_campus(
            request.user, ClassGroup.objects.filter(class_filter)
        ).order_by("name")
    elif (
        option_type in ("dormitories", "rooms", "beds")
        and not SchoolConfiguration.get_solo().has_secondary_levels
    ):
        # Dormitories, rooms and beds are for SHS and SHTS schools.
        return HttpResponseBadRequest("Unknown option type.")
    elif option_type == "dormitories":
        try:
            house_id = uuid.UUID(request.GET.get("house_id", ""))
        except (TypeError, ValueError):
            return HttpResponseBadRequest("A valid house is required.")
        house = get_object_or_404(
            filter_queryset_by_campus(request.user, House.objects.all()), pk=house_id
        )
        options = Dormitory.objects.filter(house=house).order_by("name")
        gender = request.GET.get("gender")
        if gender:
            dormitory_gender = DORMITORY_GENDER_BY_STUDENT_GENDER.get(gender)
            if dormitory_gender is None:
                return HttpResponseBadRequest("A valid gender is required.")
            options = options.filter(gender=dormitory_gender)
    elif option_type == "rooms":
        try:
            house_id = uuid.UUID(request.GET.get("house_id", ""))
            dormitory_id = uuid.UUID(request.GET.get("dormitory_id", ""))
        except (TypeError, ValueError):
            return HttpResponseBadRequest("A valid house and dormitory are required.")
        house = get_object_or_404(
            filter_queryset_by_campus(request.user, House.objects.all()), pk=house_id
        )
        dormitory_filters = {"pk": dormitory_id, "house": house}
        gender = request.GET.get("gender")
        if gender:
            dormitory_gender = DORMITORY_GENDER_BY_STUDENT_GENDER.get(gender)
            if dormitory_gender is None:
                return HttpResponseBadRequest("A valid gender is required.")
            dormitory_filters["gender"] = dormitory_gender
        dormitory = get_object_or_404(Dormitory, **dormitory_filters)
        include_room_id = request.GET.get("include_room_id")
        if include_room_id:
            try:
                include_room_id = uuid.UUID(include_room_id)
            except (TypeError, ValueError):
                return HttpResponseBadRequest("A valid room is required.")
            # The current room stays selectable only while the chosen dormitory
            # still owns it; a stale value from another dormitory is ignored
            # rather than trusted.
            if not DormitoryRoom.objects.filter(
                pk=include_room_id, dormitory=dormitory
            ).exists():
                include_room_id = None
        options = available_dormitory_rooms(
            dormitory.pk,
            include_room_id=include_room_id,
        )
        # The form asks boarders for a room once the dormitory has any, even
        # when all of them are full.
        extra["needs_room"] = DormitoryRoom.objects.filter(
            dormitory=dormitory
        ).exists()
    elif option_type == "beds":
        try:
            room_id = uuid.UUID(request.GET.get("room_id", ""))
        except (TypeError, ValueError):
            return HttpResponseBadRequest("A valid room is required.")
        room = get_object_or_404(
            filter_queryset_by_campus(
                request.user,
                DormitoryRoom.objects.all(),
                "dormitory__house__campus_id",
            ),
            pk=room_id,
        )
        other_boarders = Student.objects.filter(
            room=room,
            residency=Student.ResidencyStatus.BOARDING,
        ).exclude(status=Student.EnrollmentStatus.COMPLETED)
        student_id = request.GET.get("student_id")
        if student_id:
            try:
                parsed_student_id = uuid.UUID(student_id)
                other_boarders = other_boarders.exclude(pk=parsed_student_id)
            except (TypeError, ValueError):
                pass
        occupied_beds = set(
            other_boarders.exclude(bed_number__isnull=True).values_list(
                "bed_number", flat=True
            )
        )
        places_available = max(room.capacity - other_boarders.count(), 0)
        free_beds = [
            number
            for number in range(1, room.capacity + 1)
            if number not in occupied_beds
        ][:places_available]
        return JsonResponse(
            {
                "results": [
                    {
                        "id": number,
                        "name": format_bed_label(number, room.capacity, include_slot=True),
                    }
                    for number in free_beds
                ]
            }
        )
    elif option_type == "guardian_lookup":
        phone_query = (request.GET.get("phone") or "").strip()
        if not phone_query:
            return JsonResponse({"found": False})
        normalized = normalize_phone_number(phone_query)
        candidates = [phone_query]
        if normalized and normalized != phone_query:
            candidates.append(normalized)
        if phone_query.startswith("+233") and len(phone_query) == 13:
            candidates.append("0" + phone_query[4:])
        elif phone_query.startswith("0") and len(phone_query) == 10:
            candidates.append("+233" + phone_query[1:])

        matching_guardian = (
            Guardian.objects.filter(
                Q(phone_number__in=candidates) | Q(alt_phone_number__in=candidates)
            )
            .order_by("full_name")
            .first()
        )
        if not matching_guardian:
            return JsonResponse({"found": False})

        dependents = list(
            filter_queryset_by_student_campus(
                request.user,
                Student.all_objects.filter(
                    Q(guardian=matching_guardian)
                    | Q(secondary_guardian=matching_guardian)
                ),
            )
            .order_by("full_name")
            .values("full_name", "class_group__name", "status")[:4]
        )
        dependent_summaries = [
            f"{d['full_name']} ({d['class_group__name'] or 'No Class'})"
            for d in dependents
        ]
        return JsonResponse(
            {
                "found": True,
                "guardian": {
                    "id": str(matching_guardian.pk),
                    "full_name": matching_guardian.full_name,
                    "phone_number": matching_guardian.phone_number,
                    "alt_phone_number": matching_guardian.alt_phone_number or "",
                    "dependents": dependent_summaries,
                },
            }
        )
    else:
        return HttpResponseBadRequest("An option type is required.")

    return JsonResponse(
        {
            "results": [{"id": str(option.pk), "name": option.name} for option in options],
            **extra,
        }
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@tenant_feature_required("roster_import")
def student_roster_import_view(request):
    form = StudentRosterUploadForm(request.POST or None, request.FILES or None)
    errors = []
    error_count = 0
    imported_count = 0
    preview = None
    is_json_request = request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest" and "application/json" in request.headers.get("accept", "")
    auto_admission_from_index = request.POST.get("auto_admission_from_index") in {
        "on", "1", "true", "True"
    }
    if request.method == "POST" and form.is_valid():
        preview = validate_student_roster(
            form.cleaned_data["roster_file"],
            auto_admission_from_index=auto_admission_from_index,
        )
        errors = preview.errors
        if request.POST.get("intent", "import") == "import" and preview.is_valid:
            imported_count, errors = commit_student_roster(preview)
        error_count = len(errors)
        if imported_count:
            messages.success(
                request,
                f"Imported {imported_count} student record(s) successfully.",
            )
            if is_json_request:
                return JsonResponse(
                    {
                        "success": True,
                        "imported_count": imported_count,
                        "redirect_url": reverse("core:student_registry"),
                    }
                )
            return redirect("core:student_registry")
        if is_json_request:
            return JsonResponse(
                {
                    "success": False,
                    "valid": preview.is_valid and not errors,
                    "row_count": preview.row_count,
                    "headers": preview.headers,
                    "sample_rows": preview.sample_rows,
                    "errors": errors[:200],
                    "error_count": error_count,
                    "omitted_error_count": max(error_count - 200, 0),
                }
            )
    elif request.method == "POST" and is_json_request:
        errors = [
            error for field_errors in form.errors.values() for error in field_errors
        ]
        return JsonResponse(
            {
                "success": False,
                "valid": False,
                "row_count": 0,
                "headers": [],
                "sample_rows": [],
                "errors": errors,
                "error_count": len(errors),
                "omitted_error_count": 0,
            },
            status=400,
        )
    return render(
        request,
        "core/students/import.html",
        {
            "form": form,
            "errors": errors[:200],
            "error_count": error_count,
            "omitted_error_count": max(error_count - 200, 0),
            "imported_count": imported_count,
            "preview": preview,
            "auto_admission_from_index": auto_admission_from_index,
            "school_has_basic": SchoolConfiguration.for_levels().has_basic_levels,
        },
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@tenant_feature_required("roster_import")
def student_import_template_view(request):
    columns = [
        "Admission No.",
        "Index Number",
        "Full Name",
        "Gender",
        "Date of Birth",
        "Programme",
        "Class",
        "Residency",
        "House",
        "Dormitory",
        "Room",
        "Status",
        "Guardian Name",
        "Guardian Contact",
        "Guardian Alt Contact",
        "Second Parent Name",
        "Second Parent Contact",
    ]
    if not SchoolConfiguration.get_solo().has_secondary_levels:
        secondary_only = {"Programme", "Residency", "House", "Dormitory", "Room"}
        columns = [name for name in columns if name not in secondary_only]
    response = HttpResponse(
        template_workbook(columns),
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    response["Content-Disposition"] = (
        'attachment; filename="student-import-template.xlsx"'
    )
    return response


@login_required
@role_required(*STUDENT_RECORD_ROLES)
def student_record_view(request, student_pk, contact_form=None):
    from core.parent_contact_views import parent_contact_context

    _require_academic_head_workspace(
        request,
        other_roles=(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR),
    )
    profile = get_user_profile(request.user)
    students = Student.all_objects.select_related(
        "programme",
        "house",
        "dormitory",
        "room",
        "class_group",
        "guardian",
        "secondary_guardian",
    )
    students = filter_queryset_by_house(
        request.user,
        students,
        "house_id",
        school_wide_roles=_academic_head_scope_roles(request),
    )
    student = get_object_or_404(students, pk=student_pk)

    exeats = student.exeats.select_related(
        "academic_term",
        "approved_by",
        "created_by",
        "movement",
        "reconciliation",
    ).order_by("-expected_departure", "-created_at")
    disciplinary_records = student.disciplinary_records.select_related(
        "academic_term",
        "logged_by",
        "corrected_by",
        "roll_call_entry",
        "roll_call_follow_up",
    ).prefetch_related("roll_call_entry__absence_follow_ups").order_by("-created_at")
    roll_call_entries = (
        student.roll_call_entries.select_related(
            "session",
            "session__house",
            "session__dormitory",
            "session__conducted_by",
            "gate_conflict_reviewed_by",
        )
        .prefetch_related(
            "absence_follow_ups__reported_by",
            "absence_follow_ups__resolved_by",
        )
        .order_by("-session__date", "-created_at")
    )
    progression_records = student.progression_records.select_related(
        "academic_year",
        "from_class_group",
        "to_class_group",
        "actor",
    ).order_by("-effective_on", "-created_at")
    status_requests = student.status_requests.all()
    contacts = contact_list(student)

    context = {
        "student": student,
        "contacts": contacts,
        "nobody_may_collect": nobody_may_collect(contacts),
        "status_history": status_requests.filter(
            status=StudentStatusRequest.Status.COMPLETED
        ).order_by("-effective_on", "-created_at"),
        "pending_status_request": status_requests.filter(
            status=StudentStatusRequest.Status.PENDING
        ).first(),
        "status_request_kinds": allowed_kinds(student),
        "student_information_completeness_percentage": (
            student_information_completeness_percentage(
                student,
                uses_programmes=SchoolConfiguration.for_levels().has_secondary_levels,
            )
        ),
        "exeats": exeats,
        "disciplinary_records": disciplinary_records,
        "roll_call_entries": roll_call_entries,
        "progression_records": progression_records,
        "exeat_count": exeats.count(),
        "disciplinary_record_count": disciplinary_records.count(),
        "roll_call_entry_count": roll_call_entries.count(),
        "pending_absence_follow_up_count": RollCallAbsenceFollowUp.objects.filter(
            entry__student=student,
            status=RollCallAbsenceFollowUp.Status.PENDING,
        ).count(),
        "student_id_cards_enabled": (
            feature_enabled("student_id_cards")
            and (
                request.user.is_superuser
                or bool(profile and profile.has_role(*STUDENT_MANAGEMENT_ROLES))
            )
        ),
    }
    context |= parent_contact_context(request, student, contacts, contact_form)
    if feature_enabled("student_welfare"):
        from core.services.health import shared_alerts

        context["health_alerts"] = shared_alerts(request.user).filter(student=student)
    return render(request, "core/students/record.html", context)


def _student_photo_response(student, etag=None):
    response = FileResponse(
        student.photo.open("rb"),
        content_type=mimetypes.guess_type(student.photo.name)[0]
        or "application/octet-stream",
    )
    if etag:
        response["ETag"] = etag
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@never_cache
@login_required
@role_required(
    *STUDENT_RECORD_ROLES,
    StaffRole.GATE_OFFICER,
    StaffRole.TEACHER,
    StaffRole.FORM_MASTER,
    StaffRole.HOD,
)
def student_photo_view(request, student_pk):
    user_profile = get_user_profile(request.user)
    photo_fields = ("id", "photo", "updated_at", "house_id", "campus_id")
    is_boarding_or_admin = bool(
        request.user.is_superuser
        or (
            user_profile
            and user_profile.has_role(
                *SCHOOL_WIDE_BOARDING_ROLES,
                StaffRole.HOUSEMASTER,
                StaffRole.HOUSE_TUTOR,
            )
            and not is_active_workspace(request, "teaching")
            and not is_active_workspace(request, "form_master")
        )
    )
    is_acad_head_ws = bool(
        user_profile
        and user_profile.role == StaffRole.ACADEMIC_HEAD
        and feature_enabled("academic_features")
        and is_active_workspace(request, "academic_head")
    )
    if user_profile and user_profile.role == StaffRole.GATE_OFFICER and not request.user.is_superuser:
        student = get_object_or_404(
            filter_queryset_by_campus(
                request.user,
                active_students().only(*photo_fields),
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            ),
            pk=student_pk,
        )
    elif is_boarding_or_admin or is_acad_head_ws:
        student = get_object_or_404(
            filter_queryset_by_house(
                request.user,
                Student.objects.only(*photo_fields),
                "house_id",
                school_wide_roles=_academic_head_scope_roles(request),
            ),
            pk=student_pk,
        )
    elif (
        user_profile
        and user_profile.is_hod
        and feature_enabled("academic_features")
        and is_active_workspace(request, "hod")
    ):
        from core.models import Department, TeacherClassification

        headed_ids = list(
            Department.objects.filter(head=user_profile).values_list("id", flat=True)
        )
        dept_class_ids = TeacherClassification.objects.filter(
            subject__department_id__in=headed_ids
        ).values_list("class_group_id", flat=True)
        student = get_object_or_404(
            filter_queryset_by_campus(
                request.user,
                active_students()
                .filter(class_group_id__in=dept_class_ids)
                .only(*photo_fields),
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            ),
            pk=student_pk,
        )
    else:
        student = get_object_or_404(
            filter_queryset_by_campus(
                request.user,
                teacher_students(request.user).only(*photo_fields),
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            ),
            pk=student_pk,
        )
    if not student.photo:
        raise Http404("No student photo is available.")

    size = request.GET.get("size", "full")
    updated_ts = int(student.updated_at.timestamp()) if getattr(student, "updated_at", None) else 0
    etag = f'"{student_pk}-{updated_ts}-{size}"'
    if request.headers.get("If-None-Match") == etag:
        return HttpResponse(status=304)

    if size == "thumb":
        try:
            from core.services.media_optimization import render_student_photo_thumbnail

            thumb_bytes, content_type = render_student_photo_thumbnail(student)
        except Exception:
            return _student_photo_response(student, etag=etag)
        response = HttpResponse(thumb_bytes, content_type=content_type)
        response["ETag"] = etag
        response["X-Content-Type-Options"] = "nosniff"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response
    return _student_photo_response(student, etag=etag)


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@tenant_feature_required("student_id_cards")
def student_id_card_view(request, student_pk):
    school_configuration = SchoolConfiguration.get_solo()
    layout = request.GET.get(
        "layout",
        school_configuration.student_id_default_layout,
    )
    if layout not in STUDENT_ID_LAYOUTS:
        return HttpResponseBadRequest("Choose a supported student ID layout.")

    student = get_object_or_404(
        filter_queryset_by_campus(
            request.user,
            Student.objects.select_related(
                "programme", "house", "dormitory", "class_group"
            ),
            "campus_id",
            fallback_campus_lookups=("house__campus_id",),
        ),
        pk=student_pk,
    )
    public_url = request.build_absolute_uri(
        reverse("core:public_student_exeat", args=[student.public_token])
    )
    return render(
        request,
        "core/students/id_card.html",
        {
            "student": student,
            "public_url": public_url,
            "qr_code": make_qr_data_uri(public_url),
            "layouts": STUDENT_ID_LAYOUTS.items(),
            "selected_layout": layout,
            "school_configuration": school_configuration,
        },
    )


@login_required
@role_required(*STUDENT_MANAGEMENT_ROLES)
@require_POST
@tenant_feature_required("student_id_cards")
def student_rotate_public_token_view(request, student_pk):
    student = get_object_or_404(Student, pk=student_pk)
    student.public_token = uuid.uuid4()
    student.public_token_expires_at = _public_token_expiry()
    student.save(
        update_fields=["public_token", "public_token_expires_at", "updated_at"]
    )
    messages.success(
        request,
        "The student's QR link was replaced. Previously printed QR codes no longer work.",
    )
    return redirect("core:student_id_card", student_pk=student.pk)


def _public_token_expiry():
    """Return the expiry timestamp for a freshly issued public QR token.

    Returns ``None`` only when the setting is explicitly non-positive; production
    settings reject that configuration.
    """
    ttl_days = getattr(settings, "STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS", 180)
    if ttl_days and ttl_days > 0:
        return timezone.now() + timezone.timedelta(days=ttl_days)
    return None


@never_cache
@require_http_methods(["GET", "POST"])
@tenant_feature_required("student_id_cards")
def public_student_exeat_view(request, token):
    student = get_object_or_404(
        Student,
        public_token=token,
    )
    if student.public_token_expired:
        raise Http404("This student ID link has expired.")
    if not student.uses_secondary_records:
        raise Http404("This student does not use exeats.")
    pass_state = public_student_pass_state(student)
    report_form = MovementConcernReportForm()
    report_submitted = False
    if request.method == "POST":
        try:
            rate_limited = is_rate_limited(
                "public-report",
                client_ip(request),
                settings.PUBLIC_REPORT_RATE_LIMIT,
                settings.PUBLIC_REPORT_RATE_WINDOW,
            )
        except RateLimitUnavailable:
            return HttpResponse(
                "Report submission is temporarily unavailable. Please try again shortly.",
                status=503,
            )
        if rate_limited:
            return HttpResponse(
                "Too many reports submitted from this device. Please try again later.",
                status=429,
            )
        report_form = MovementConcernReportForm(request.POST)
        if report_form.is_valid():
            MovementConcernReport.objects.create(
                student=student,
                exeat=pass_state.exeat,
                details=report_form.cleaned_data["details"],
            )
            report_submitted = True
            report_form = MovementConcernReportForm()

    response = render(
        request,
        "core/students/public_exeat_check.html",
        {
            "movement_authorized": pass_state.movement_authorized,
            "approved_exeat_active": pass_state.exeat is not None,
            "departure_recorded": pass_state.departure_recorded,
            "pass_expired": pass_state.pass_expired,
            "school_configuration": SchoolConfiguration.get_solo(),
            "report_form": report_form,
            "report_submitted": report_submitted,
        },
    )
    if request.method == "POST" and not report_submitted:
        response.status_code = 400
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


GUARDIAN_LINK_MESSAGES = {
    LINK_ANSWERED: (
        "This request has already been answered from this link. "
        "If you need to change your answer, contact the Housemaster."
    ),
    LINK_CLOSED: "The school has already decided this request, so the link is closed.",
    LINK_EXPIRED: "This approval link has expired. Ask the school to send a new one.",
}


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@tenant_feature_required("exeat_gate")
def guardian_exeat_decision_view(request, token):
    """Answer a pending exeat request from the link in the guardian SMS.

    Only the submitted form records a decision. A link preview or prefetch that
    follows the GET must not spend the guardian's single answer, and the page is
    excluded from indexing because the token travels in the URL.
    """

    school_configuration = SchoolConfiguration.get_solo()

    if request.method == "POST":
        try:
            rate_limited = is_rate_limited(
                "guardian-decision",
                client_ip(request),
                settings.GUARDIAN_DECISION_RATE_LIMIT,
                settings.GUARDIAN_DECISION_RATE_WINDOW,
            )
        except RateLimitUnavailable:
            return HttpResponse(
                "Guardian decisions are temporarily unavailable. "
                "Please try again shortly.",
                status=503,
            )
        if rate_limited:
            return HttpResponse(
                "Too many attempts from this device. Please try again later.",
                status=429,
            )

    link_status = decision_link_status(token)
    if link_status != LINK_LIVE:
        return render(
            request,
            "core/exeats/guardian_decision.html",
            {
                "school_configuration": school_configuration,
                "unavailable_reason": GUARDIAN_LINK_MESSAGES.get(
                    link_status, "This approval link is not valid."
                ),
            },
            status=410
            if link_status in (LINK_ANSWERED, LINK_CLOSED, LINK_EXPIRED)
            else 404,
        )

    exeat = resolve_decision_link(token)
    context = {
        "school_configuration": school_configuration,
        "exeat": exeat,
        "guardian_name": (exeat.student.guardian.full_name if exeat.student.guardian else "Guardian"),
    }

    if request.method == "POST":
        decision = (request.POST.get("decision") or "").strip()
        if decision not in Exeat.GuardianDecision.values:
            return HttpResponseBadRequest("Choose whether you consent.")
        try:
            record_guardian_decision(exeat, decision)
        except GuardianDecisionError as error:
            context["unavailable_reason"] = str(error)
            return render(
                request,
                "core/exeats/guardian_decision.html",
                context,
                status=410,
            )
        except ValidationError:
            # Exeat.save() re-checks the operational calendar, so a term closed
            # mid-evening must explain itself rather than 500 at a guardian.
            context["unavailable_reason"] = (
                "The school calendar is closed for this term, so answers cannot "
                "be recorded right now. Please contact the school."
            )
            return render(
                request,
                "core/exeats/guardian_decision.html",
                context,
                status=409,
            )
        context["recorded_decision"] = decision

    response = render(request, "core/exeats/guardian_decision.html", context)
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def permission_denied_view(request, exception=None):
    exception_message = str(exception or "")
    if exception_message.startswith("This tenant's subscription does not include "):
        feature = exception_message.removeprefix(
            "This tenant's subscription does not include "
        ).rstrip(".")
        explanation = (
            f"This school’s current plan does not include {feature}. "
            "Please contact a school administrator to enable access."
        )
    elif "SHS" in exception_message:
        # Pages hidden by school level say so themselves.
        explanation = exception_message
    else:
        explanation = (
            "Your account is not allowed to open this page. "
            "Please contact a school administrator if you believe you need access."
        )
    return render(
        request,
        "403.html",
        {"permission_explanation": explanation},
        status=403,
    )


@login_required
def _get_conduct_filtered_queryset(request):
    """
    Builds the filtered DisciplinaryRecord queryset based on request GET parameters:
    q, severity, house, period, status, and source.
    """
    query = request.GET.get("q", "").strip()
    severity = request.GET.get("severity", "").strip()
    status = request.GET.get("status", "").strip().lower()  # all, active, corrected
    source = request.GET.get("source", "").strip().lower()  # all, roll_call, teacher, direct
    house_id = parse_uuid_parameter(request.GET.get("house"), "house")
    if isinstance(house_id, HttpResponse):
        house_id = None
    period = request.GET.get("period", "").strip()

    records_qs = (
        DisciplinaryRecord.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
            "academic_term",
            "academic_term__academic_year",
            "logged_by",
            "corrected_by",
            "roll_call_entry",
            "roll_call_entry__session",
            "roll_call_follow_up",
            "teacher_incident_report",
            "teacher_incident_report__reported_by",
        )
        .all()
        .order_by("-created_at")
    )
    records_qs = filter_queryset_by_house(
        request.user,
        records_qs,
        "student__house_id",
        school_wide_roles=_academic_head_scope_roles(request),
    )

    # 1. Text Search Filter
    if query:
        records_qs = records_qs.filter(
            Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
            | Q(offense__icontains=query)
            | Q(action_taken__icontains=query)
            | Q(description__icontains=query)
            | Q(correction_note__icontains=query)
        )

    # 2. Severity Filter
    if severity:
        records_qs = records_qs.filter(severity=severity)

    # 3. Status Filter (active vs corrected)
    if status == "active":
        records_qs = records_qs.filter(corrected_at__isnull=True)
    elif status == "corrected":
        records_qs = records_qs.filter(corrected_at__isnull=False)

    # 4. Source Filter
    if source == "roll_call":
        records_qs = records_qs.filter(
            Q(roll_call_entry__isnull=False) | Q(roll_call_follow_up__isnull=False)
        )
    elif source == "teacher":
        records_qs = records_qs.filter(teacher_incident_report__isnull=False)
    elif source == "direct":
        records_qs = records_qs.filter(
            roll_call_entry__isnull=True,
            roll_call_follow_up__isnull=True,
            teacher_incident_report__isnull=True,
        )

    # 5. House Filter
    if house_id:
        records_qs = records_qs.filter(student__house_id=house_id)

    # 6. Period Scope
    active_terms = active_academic_terms()
    period_kind = "all"
    period_terms = []
    period_year = None
    if period.startswith("term:"):
        period_term = AcademicTerm.objects.filter(pk=period[5:].strip()).first()
        if period_term is not None:
            period_terms = [period_term]
            period_kind = "term"
    elif period.startswith("year:"):
        period_year = AcademicYear.objects.filter(pk=period[5:].strip()).first()
        if period_year is not None:
            period_kind = "year"
    elif period == "current" and active_terms:
        period_terms = active_terms
        period_kind = "current"

    if period_terms:
        records_qs = records_qs.filter(academic_term__in=period_terms)
    elif period_year is not None:
        records_qs = records_qs.filter(academic_term__academic_year=period_year)

    return (
        records_qs,
        {
            "query": query,
            "severity": severity,
            "status": status,
            "source": source,
            "house_id": house_id,
            "period": period,
            "active_terms": active_terms,
            "period_kind": period_kind,
            "period_terms": period_terms,
            "period_year": period_year,
        },
    )


@tenant_feature_required("student_welfare")
@role_required(*CONDUCT_MANAGEMENT_ROLES)
def conduct_list_view(request):
    """
    Displays disciplinary records with search filtering, severity breakdowns,
    repeat-offender annotations, source tracking, and HTMX live partial reload.
    """
    house_scope = get_house_scope(
        request.user,
        school_wide_roles=_academic_head_scope_roles(request),
    )
    records_qs, filter_meta = _get_conduct_filtered_queryset(request)

    query = filter_meta["query"]
    severity = filter_meta["severity"]
    status = filter_meta["status"]
    source = filter_meta["source"]
    house_id = filter_meta["house_id"]
    period = filter_meta["period"]
    active_terms = filter_meta["active_terms"]
    period_kind = filter_meta["period_kind"]
    period_terms = filter_meta["period_terms"]
    period_year = filter_meta["period_year"]
    period_scope_active = bool(period_terms) or period_year is not None

    # Top stats aggregations (follow the same period scope and exclude corrected)
    all_records = filter_queryset_by_house(
        request.user,
        DisciplinaryRecord.objects.filter(corrected_at__isnull=True),
        "student__house_id",
        school_wide_roles=_academic_head_scope_roles(request),
    )
    if period_terms:
        all_records = all_records.filter(academic_term__in=period_terms)
    elif period_year is not None:
        all_records = all_records.filter(academic_term__academic_year=period_year)
    stat_counts = all_records.aggregate(
        total_incidents=Count("id"),
        critical_count=Count(
            "id", filter=Q(severity=DisciplinaryRecord.Severity.CRITICAL)
        ),
        major_count=Count(
            "id", filter=Q(severity=DisciplinaryRecord.Severity.MAJOR)
        ),
        minor_count=Count(
            "id", filter=Q(severity=DisciplinaryRecord.Severity.MINOR)
        ),
    )
    total_incidents = stat_counts["total_incidents"] or 0
    critical_count = stat_counts["critical_count"] or 0
    major_count = stat_counts["major_count"] or 0
    minor_count = stat_counts["minor_count"] or 0

    active_filters_count = sum(1 for v in [severity, house_id, status, source] if v)
    if period_scope_active:
        active_filters_count += 1

    active_terms_label = describe_terms(active_terms)
    if period_kind == "current":
        plural = "s" if len(active_terms) > 1 else ""
        period_label = f"Current term{plural} · {active_terms_label}"
    elif period_kind == "term":
        period_label = describe_terms(period_terms)
    elif period_kind == "year" and period_year is not None:
        period_label = period_year.name
    else:
        period_label = "All time"

    # Annotate repeat-offender count for students within the current period scope
    repeat_filter = Q(student=OuterRef("student"), corrected_at__isnull=True)
    if period_terms:
        repeat_filter &= Q(academic_term__in=period_terms)
    elif period_year is not None:
        repeat_filter &= Q(academic_term__academic_year=period_year)
    records_qs = records_qs.annotate(
        student_period_infractions=Coalesce(
            Subquery(
                DisciplinaryRecord.objects.filter(repeat_filter)
                .values("student")
                .annotate(cnt=Count("id"))
                .values("cnt")[:1]
            ),
            Value(1),
            output_field=IntegerField(),
        )
    )

    records_page, pagination_query = paginate_queryset(records_qs, request)

    is_htmx_partial = bool(request.htmx) and not getattr(request.htmx, "boosted", False)
    if is_htmx_partial:
        houses = []
        academic_years = []
        academic_terms = []
        disciplinary_codes = []
        pending_teacher_reports_count = 0
        open_late_return_count = 0
        open_dispute_count = 0
    else:
        houses = filter_queryset_by_campus(
            request.user, House.objects.order_by("display_order", "name")
        )
        if house_scope is not None:
            houses = houses.filter(pk=house_scope.pk)

        # Check for pending unreviewed Teacher Incident Reports
        profile = get_user_profile(request.user)
        is_super = request.user.is_superuser
        can_review_teacher_incidents = (
            is_super
            or (
                profile
                and profile.role
                in (*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.ACADEMIC_HEAD)
            )
            or (house_scope is not None and profile and profile.role == StaffRole.HOUSEMASTER)
        )
        pending_teacher_reports_count = 0
        if can_review_teacher_incidents:
            teacher_reports_qs = filter_queryset_by_student_campus(
                request.user,
                TeacherIncidentReport.objects.filter(
                    status=TeacherIncidentReport.Status.PENDING
                ),
                "student",
            )
            if house_scope is not None:
                teacher_reports_qs = teacher_reports_qs.filter(
                    student__house_id=house_scope.pk
                )
            pending_teacher_reports_count = teacher_reports_qs.count()

        open_late_return_count = 0
        if is_super or (
            profile
            and profile.role
            in (
                *SCHOOL_WIDE_BOARDING_ROLES,
                StaffRole.HOUSEMASTER,
            )
        ):
            open_late_return_qs = LateReturnIncident.objects.filter(
                status__in=(
                    LateReturnIncident.Status.OPEN,
                    LateReturnIncident.Status.INVESTIGATING,
                )
            )
            open_late_return_qs = filter_queryset_by_house(
                request.user,
                open_late_return_qs,
                "student__house_id",
            )
            open_late_return_count = open_late_return_qs.count()

        open_dispute_count = 0
        if is_super or (
            profile
            and profile.role in DISPUTE_ROLES
        ):
            open_dispute_qs = DisputeCase.objects.filter(
                status__in=(DisputeCase.Status.OPEN, DisputeCase.Status.UNDER_REVIEW)
            )
            open_dispute_qs = filter_queryset_by_house(
                request.user,
                open_dispute_qs,
                "student__house_id",
            )
            open_dispute_count = open_dispute_qs.count()

        academic_years = AcademicYear.objects.order_by("-start_date")
        academic_terms = AcademicTerm.objects.select_related("academic_year").order_by(
            "-start_date"
        )
        # Disciplinary codes for in-page modal
        disciplinary_codes = DisciplinaryCode.objects.filter(is_active=True).order_by(
            "severity", "name"
        )

    selected_incident_record = None
    selected_incident_prior_records = ()
    if not request.htmx:
        incident_param = (request.GET.get("incident") or "").strip()
        if incident_param:
            try:
                incident_uuid = uuid.UUID(incident_param)
            except (ValueError, TypeError):
                incident_uuid = None
            if incident_uuid is not None:
                selected_incident_record = (
                    _get_scoped_incident_detail_queryset(request)
                    .filter(pk=incident_uuid)
                    .first()
                )
                if selected_incident_record is not None:
                    selected_incident_prior_records = _get_incident_prior_records(
                        selected_incident_record
                    )

    context = {
        "records": records_page,
        "records_page": records_page,
        "pagination_query": pagination_query,
        "pagination_parameter": "page",
        "total_matching": records_page.paginator.count,
        "total_incidents": total_incidents,
        "critical_count": critical_count,
        "major_count": major_count,
        "minor_count": minor_count,
        "houses": houses,
        "selected_severity": severity,
        "selected_status": status,
        "selected_source": source,
        "selected_house": house_id,
        "active_filters_count": active_filters_count,
        "query": query,
        "academic_years": academic_years,
        "academic_terms": academic_terms,
        "active_terms": active_terms,
        "active_terms_label": active_terms_label,
        "period_kind": period_kind,
        "period_term_id": period_terms[0].pk if period_kind == "term" else None,
        "period_year_id": period_year.pk if period_year else None,
        "period_scope_active": period_scope_active,
        "period_label": period_label,
        "selected_period": period,
        "pending_teacher_reports_count": pending_teacher_reports_count,
        "open_late_return_count": open_late_return_count,
        "open_dispute_count": open_dispute_count,
        "disciplinary_codes": disciplinary_codes,
        "selected_incident_record": selected_incident_record,
        "selected_incident_prior_records": selected_incident_prior_records,
    }

    if request.htmx:
        return render(request, "core/conduct/partials/conduct_table.html", context)

    return render(request, "core/conduct/list.html", context)


def _sanitize_csv_cell(value):
    """Neutralize spreadsheet formula triggers before writing to CSV."""
    if value is None:
        return ""
    text = str(value)
    if text.startswith(("\t", "\r")):
        return f"'{text}"
    return _safe_csv_value(text)


@login_required
@tenant_feature_required("student_welfare")
@role_required(*CONDUCT_MANAGEMENT_ROLES)
def conduct_export_view(request):
    """
    Exports filtered disciplinary records to CSV, respecting active query,
    severity, status, source, house, and period filters.
    """
    records_qs, filter_meta = _get_conduct_filtered_queryset(request)
    records = list(records_qs[:5000])  # Safe bound for export

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="conduct_and_logs.csv"'

    # Basic schools have no houses or dormitories (D24).
    has_houses = SchoolConfiguration.get_solo().has_secondary_levels
    writer = csv.writer(response)
    writer.writerow([
        "Date Logged",
        "Admission No",
        "Student Name",
        "Gender",
        "Class Group",
        *(["House", "Dormitory"] if has_houses else []),
        "Offense",
        "Severity",
        "Origin / Source",
        "Action Taken / Sanction",
        "Description",
        "Logged By",
        "Term",
        "Corrected",
        "Corrected At",
        "Correction Note",
    ])

    for r in records:
        origin = "Direct Log"
        if r.roll_call_entry_id or getattr(r, "roll_call_follow_up", None):
            origin = "Roll Call Absence"
        elif getattr(r, "teacher_incident_report", None):
            origin = "Teacher Referral"

        term_display = str(r.academic_term.get_term_display()) if r.academic_term else ""
        if r.academic_term and r.academic_term.academic_year:
            term_display += f" ({r.academic_term.academic_year.name})"

        writer.writerow([
            _sanitize_csv_cell(r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else ""),
            _sanitize_csv_cell(r.student.admission_no if r.student else ""),
            _sanitize_csv_cell(r.student.full_name if r.student else ""),
            _sanitize_csv_cell(r.student.gender if r.student else ""),
            _sanitize_csv_cell(r.student.class_group.name if r.student and r.student.class_group else ""),
            *(
                [
                    _sanitize_csv_cell(r.student.house.name if r.student and r.student.house else ""),
                    _sanitize_csv_cell(r.student.dormitory.name if r.student and r.student.dormitory else "Day Student"),
                ]
                if has_houses
                else []
            ),
            _sanitize_csv_cell(r.offense),
            _sanitize_csv_cell(r.severity),
            _sanitize_csv_cell(origin),
            _sanitize_csv_cell(r.action_taken),
            _sanitize_csv_cell(r.description or ""),
            _sanitize_csv_cell(r.logged_by_display),
            _sanitize_csv_cell(term_display),
            "Yes" if r.is_corrected else "No",
            _sanitize_csv_cell(r.corrected_at.strftime("%Y-%m-%d %H:%M") if r.corrected_at else ""),
            _sanitize_csv_cell(r.correction_note or ""),
        ])

    DataExportLog.objects.create(
        actor=request.user,
        report_name="Conduct records",
        file_format="csv",
        filters={
            str(key): describe_terms(value) if isinstance(value, list) else str(value)
            for key, value in (
                filter_meta.items()
                if isinstance(filter_meta, dict)
                else []
            )
            if value
        },
        row_count=len(records),
    )
    AuditEvent.objects.create(
        actor=request.user,
        action=AuditEvent.Action.EXPORT,
        target_type="DisciplinaryRecord",
        target_id="csv",
        summary=f"Exported {len(records)} conduct record(s) to CSV.",
        metadata={
            "record_count": len(records),
            "query": filter_meta.get("query", "") if isinstance(filter_meta, dict) else "",
        },
    )

    return response


@login_required
@tenant_feature_required("student_welfare")
@role_required(*CONDUCT_MANAGEMENT_ROLES)
def incident_create_view(request):
    """
    Records a student disciplinary incident with severity level and sanction actions.
    Supports in-page HTMX modal submission and standard page response.
    """
    school_wide_roles = _academic_head_scope_roles(request)
    get_house_scope(request.user, school_wide_roles=school_wide_roles)
    is_modal = request.GET.get("modal") == "1" or request.headers.get("HX-Target") == "incident-modal-content"
    selected_student_id = request.GET.get("student_id") or request.POST.get("student")
    selected_student_id = parse_uuid_parameter(
        selected_student_id, "student"
    )
    if isinstance(selected_student_id, HttpResponse):
        return selected_student_id
    selected_student = None

    if selected_student_id:
        selected_student = (
            filter_queryset_by_house(
                request.user,
                Student.objects.exclude(
                    status=Student.EnrollmentStatus.COMPLETED
                ).select_related("house", "dormitory", "class_group", "guardian"),
                "house_id",
                school_wide_roles=school_wide_roles,
            )
            .filter(pk=selected_student_id)
            .first()
        )

    if request.method == "POST":
        form = DisciplinaryRecordForm(request.POST)
        form.fields["student"].queryset = filter_queryset_by_house(
            request.user,
            Student.objects.exclude(status=Student.EnrollmentStatus.COMPLETED),
            "house_id",
            school_wide_roles=school_wide_roles,
        )
        if form.is_valid():
            # Validating the form has already set the student's own term.
            record = form.save(commit=False)
            record.logged_by = HouseMaster.objects.filter(user=request.user).first()
            record.logged_by_user = request.user
            record.save()

            messages.success(
                request,
                f"Incident '{record.offense}' successfully recorded for {record.student.full_name}.",
            )
            if request.htmx:
                response = HttpResponse(status=204)
                response["HX-Redirect"] = reverse("core:conduct_list")
                return response
            return redirect("core:conduct_list")
        else:
            messages.error(
                request, "Please correct the errors in the incident form below."
            )
    else:
        initial_data = {}
        if selected_student:
            initial_data["student"] = selected_student.id
        form = DisciplinaryRecordForm(initial=initial_data)
        form.fields["student"].queryset = filter_queryset_by_house(
            request.user,
            form.fields["student"].queryset,
            "house_id",
            school_wide_roles=school_wide_roles,
        )

    disciplinary_codes = DisciplinaryCode.objects.filter(is_active=True).order_by(
        "severity", "name"
    )

    context = {
        "form": form,
        "selected_student": selected_student,
        "disciplinary_codes": disciplinary_codes,
        "housemasters": filter_queryset_by_house(
            request.user,
            HouseMaster.objects.select_related("house").all(),
            "house_id",
            school_wide_roles=school_wide_roles,
            campus_lookup="house__campus_id",
        ),
        "is_modal": is_modal,
    }
    if request.htmx and is_modal:
        return render(request, "core/conduct/partials/incident_modal_body.html", context)
    return render(request, "core/conduct/create.html", context)


def _get_scoped_incident_detail_queryset(request):
    """Return the house-scoped disciplinary record queryset for modal detail display."""
    return filter_queryset_by_house(
        request.user,
        DisciplinaryRecord.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
            "academic_term",
            "logged_by",
            "corrected_by",
            "roll_call_entry",
            "roll_call_entry__session",
            "roll_call_follow_up",
            "teacher_incident_report",
            "teacher_incident_report__reported_by",
        ),
        "student__house_id",
        school_wide_roles=_academic_head_scope_roles(request),
    )


def _get_incident_prior_records(record):
    """Return up to five recent prior disciplinary records for the same student."""
    return (
        DisciplinaryRecord.objects.filter(
            student=record.student,
        )
        .exclude(pk=record.pk)
        .select_related("academic_term")
        .order_by("-created_at")[:5]
    )


@login_required
@tenant_feature_required("student_welfare")
@role_required(*CONDUCT_MANAGEMENT_ROLES)
def incident_detail_view(request, pk):
    """
    Return the full detail modal partial for HTMX requests, or redirect direct
    non-HTMX navigation back to the Conduct Register with the modal pre-opened.
    """
    record = get_object_or_404(_get_scoped_incident_detail_queryset(request), pk=pk)

    if not request.htmx:
        return redirect(f"{reverse('core:conduct_list')}?incident={record.pk}")

    prior_records = _get_incident_prior_records(record)

    return render(
        request,
        "core/conduct/partials/incident_detail_drawer.html",
        {
            "record": record,
            "prior_records": prior_records,
        },
    )


def _is_gate_visitor_authorized(user) -> bool:
    """Return True when the user can manage or inspect gate visitor logs."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = get_user_profile(user)
    return bool(profile and profile.has_role(*GATE_ROLES))


def _safe_next_url(request, fallback_url: str) -> str:
    """Validate next/HTTP_REFERER targets to prevent open redirects."""
    for candidate in (request.POST.get("next"), request.META.get("HTTP_REFERER")):
        if candidate and url_has_allowed_host_and_scheme(
            candidate,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return candidate
    return fallback_url


def _can_see_guardian_phone(user) -> bool:
    """Teaching staff may request an exeat without seeing the guardian's number."""
    return has_entitled_role(user, *STUDENT_RECORD_ROLES, StaffRole.MEDICAL)


def _can_see_dormitory(user) -> bool:
    """Staff who only teach see a student's house on exeat pages, not the dormitory (D40)."""
    return has_entitled_role(
        user, *STUDENT_RECORD_ROLES, StaffRole.MEDICAL, StaffRole.GATE_OFFICER
    )


@login_required
@role_required(
    *EXEAT_ROLES, StaffRole.FORM_MASTER, *GATE_ROLES, StaffRole.ACADEMIC_HEAD
)
def student_search_view(request):
    """
    HTMX live autocomplete endpoint for student lookup.

    Exeat creation stays house-scoped and boarding-only. Gate officers use the
    same endpoint for a read-only lookup that exposes only basic school data and
    never creates or authorizes an exeat. Authorized gate/admin staff may also
    pass ``?mode=visitor`` to link a campus visitor to any active student.
    The Medical Lead may pass ``?mode=sick_bay`` to check any active student
    in to the sick bay. Conduct staff pass ``?mode=incident`` to
    find any student in their scope, day students included.
    """
    mode = request.GET.get("mode")
    is_incident_lookup = mode == "incident"
    if is_incident_lookup:
        if not feature_enabled("student_welfare"):
            raise PermissionDenied(feature_unavailable_message("student_welfare"))
        if not has_entitled_role(request.user, *CONDUCT_MANAGEMENT_ROLES):
            raise PermissionDenied("Only conduct staff can search for an incident.")
    elif not has_entitled_role(
        request.user, *EXEAT_ROLES, StaffRole.FORM_MASTER, *GATE_ROLES
    ):
        raise PermissionDenied("This student search is not part of your role.")
    elif mode == "sick_bay":
        if not feature_enabled("student_welfare"):
            raise PermissionDenied(
                "This tenant's subscription does not include student welfare."
            )
    else:
        if not feature_enabled("exeat_gate"):
            raise PermissionDenied(
                "This tenant's subscription does not include exeat gate."
            )

    query = request.GET.get("q", "").strip()
    profile = get_user_profile(request.user)
    is_gate_lookup = bool(profile and profile.role == StaffRole.GATE_OFFICER)
    is_visitor_lookup = (
        mode == "visitor"
        and _is_gate_visitor_authorized(request.user)
    )
    is_sick_bay_lookup = mode == "sick_bay"
    if is_sick_bay_lookup:
        _require_medical_lead(request)

    students = []
    if len(query) >= 2:
        name_query = Q()
        for term in query.split():
            name_query &= Q(full_name__icontains=term)

        students_qs = (
            Student.objects.exclude(status__in=Student.INACTIVE_STATUSES)
            .select_related(
                "house",
                "dormitory",
                "class_group",
                "class_group__programme",
                "programme",
                "guardian",
                "secondary_guardian",
            )
            .prefetch_related("house__housemasters")
            .filter(
                name_query
                | Q(admission_no__icontains=query)
                | Q(index_number__icontains=query)
            )
        )
        if is_visitor_lookup or is_gate_lookup:
            students = filter_queryset_by_campus(
                request.user,
                students_qs,
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            )[:8]
        elif is_sick_bay_lookup:
            students = filter_queryset_by_campus(
                request.user,
                students_qs,
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            )[:8]
        elif is_incident_lookup:
            students = filter_queryset_by_house(
                request.user,
                students_qs,
                "house_id",
                school_wide_roles=_academic_head_scope_roles(request),
            )[:8]
        else:
            students_qs = students_qs.filter(
                residency=Student.ResidencyStatus.BOARDING
            )
            students = filter_queryset_by_house(
                request.user,
                students_qs,
                "house_id",
                school_wide_roles=exeat_requester_roles(request.user),
            )[:8]

    return render(
        request,
        "core/exeats/partials/student_search_results.html",
        {
            "students": students,
            "query": query,
            "is_gate_lookup": is_gate_lookup,
            "is_visitor_lookup": is_visitor_lookup,
            "is_sick_bay_lookup": is_sick_bay_lookup,
            "is_incident_lookup": is_incident_lookup,
            "show_guardian_phone": _can_see_guardian_phone(request.user),
            "show_dormitory": _can_see_dormitory(request.user),
        },
    )


@login_required
@role_required(*EXEAT_CREATE_ROLES)
@tenant_feature_required("exeat_gate")
def exeat_create_view(request):
    """
    Issues a new official student Exeat / Leave Pass.

    Supports:
      - Interactive student lookup with live house & dormitory badges.
      - Default date intervals and leave category selection.
      - Immediate Housemaster authorization and gate log creation.
    """
    requester_roles = exeat_requester_roles(request.user)
    house_scope = get_house_scope(request.user, school_wide_roles=requester_roles)
    selected_student_id = request.GET.get("student_id") or request.POST.get("student")
    selected_student_id = parse_uuid_parameter(
        selected_student_id, "student"
    )
    if isinstance(selected_student_id, HttpResponse):
        return selected_student_id
    selected_student = None

    if selected_student_id:
        selected_student = (
            filter_queryset_by_house(
                request.user,
                Student.objects.exclude(
                    status=Student.EnrollmentStatus.COMPLETED
                )
                .filter(residency=Student.ResidencyStatus.BOARDING)
                .select_related("house", "dormitory", "class_group", "guardian"),
                "house_id",
                school_wide_roles=requester_roles,
            )
            .filter(pk=selected_student_id)
            .first()
        )

    if request.method == "POST":
        form = ExeatCreateForm(request.POST)
        form.fields["student"].queryset = filter_queryset_by_house(
            request.user,
            form.fields["student"].queryset,
            "house_id",
            school_wide_roles=requester_roles,
        )
        if form.is_valid():
            exeat = form.save(commit=False)
            # Audit trail (Phase 1): record WHO drafted / submitted this leave request.
            exeat.created_by = request.user
            exeat.save()
            ensure_required_confirmations(exeat)
            exeat.policy_evaluation = evaluate_exeat_policy(exeat)
            exeat.save(update_fields=["policy_evaluation"])
            guardian_link = issue_decision_link_for_request(exeat, request)
            wa_guardian = whatsapp_consent_guardian(exeat)
            guardian_has_phone = bool(
                (exeat.student.guardian and exeat.student.guardian.phone_number)
                or wa_guardian is not None
            )
            enqueue_exeat_event_sms(
                exeat,
                SMSDelivery.EventType.REQUESTED,
                decision_link=guardian_link.url if guardian_link else "",
            )

            # INTENTIONALLY NOT creating ExeatMovement HERE.
            # Movement is created ONLY during Step 2 (PENDING -> APPROVED transition),
            # handled inside exeat_action_view. No gate log = no valid departure.

            # Build a transparent routing note for the success flash.
            house_hm_name = None
            senior_hm_name = None
            if exeat.student and exeat.student.house_id:
                house_hm = (
                    HouseMaster.objects.filter(house_id=exeat.student.house_id)
                    .order_by("-is_senior_housemaster")
                    .first()
                )
                house_hm_name = house_hm.full_name if house_hm else None
            senior_hm_name = ", ".join(
                senior.full_name for senior in senior_housemasters_for(exeat.student)
            )
            routing_bits = []
            if exeat.student and exeat.student.house and house_hm_name:
                routing_bits.append(
                    f"{exeat.student.house.name} Housemaster ({house_hm_name})"
                )
            if senior_hm_name:
                routing_bits.append(f"Senior Housemaster ({senior_hm_name})")
            if routing_bits:
                routing_note = f" Routed to: {'; '.join(routing_bits)}. Status: PENDING. No gate log until approved."
            else:
                routing_note = " Status: PENDING Housemaster review."

            messages.success(
                request,
                f"Exeat Request {exeat.exeat_number} submitted for {exeat.student.full_name}.{routing_note}",
            )
            if has_online_consent_channel(exeat) and guardian_has_phone and guardian_link is None:
                if guardian_decision_origin(request):
                    messages.warning(
                        request,
                        "No online guardian consent link was generated because the "
                        "scheduled departure time has already passed. Contact the "
                        "guardian directly if consent is still needed.",
                    )
                else:
                    messages.warning(
                        request,
                        "No online guardian consent link could be generated. Contact "
                        "the guardian or school directly about this request; use the "
                        "verified public HTTPS school domain for future linked requests.",
                    )
            # Redirect to list so submitter sees their freshly-submitted PENDING entry,
            # alongside the rest of the register (not the dashboard).
            if request.htmx:
                if is_active_workspace(request, "form_master"):
                    redirect_url = reverse("core:form_master_dashboard")
                elif is_active_workspace(request, "teaching"):
                    redirect_url = reverse("core:teaching_hub")
                else:
                    redirect_url = reverse("core:exeat_list")
                response = HttpResponse(status=204)
                response["HX-Redirect"] = redirect_url
                return response
            return redirect("core:exeat_list")
        else:
            messages.error(
                request, "Please correct the errors in the exeat request form below."
            )
    else:
        initial_data = {}
        if selected_student:
            initial_data["student"] = selected_student.id

        form = ExeatCreateForm(initial=initial_data)
        form.fields["student"].queryset = filter_queryset_by_house(
            request.user,
            form.fields["student"].queryset,
            "house_id",
            school_wide_roles=requester_roles,
        )

    housemasters = HouseMaster.objects.select_related("house").all()
    if house_scope is not None:
        housemasters = housemasters.filter(
            Q(house_id=house_scope.pk) | Q(is_senior_housemaster=True)
        )
    campus_scope = get_campus_scope(request.user)
    if campus_scope is not None:
        housemasters = housemasters.filter(
            Q(house__campus_id=campus_scope.pk) | Q(is_senior_housemaster=True)
        )
    active_terms = AcademicTerm.objects.filter(is_current=True)

    # Step-1 routing preview (used by right-column banner 'Will be routed to …')
    routing_target = None
    if selected_student is not None and selected_student.house_id is not None:
        house_housemaster = (
            HouseMaster.objects.filter(house_id=selected_student.house_id)
            .order_by("-is_senior_housemaster", "full_name")
            .first()
        )
        senior_housemaster = senior_housemasters_for(selected_student).first()
        if house_housemaster or senior_housemaster:
            routing_target = {
                "house": selected_student.house,
                "house_housemaster": house_housemaster,
                "senior_housemaster": senior_housemaster,
            }

    context = {
        "form": form,
        "selected_student": selected_student,
        "housemasters": housemasters,
        "active_terms": active_terms,
        "workflow_mode": "request",
        "routing_target": routing_target,
        "user_house_scope": house_scope,
        "show_guardian_phone": _can_see_guardian_phone(request.user),
        "show_dormitory": _can_see_dormitory(request.user),
        "modal_mode": bool(request.htmx),
    }
    template_name = (
        "core/exeats/partials/create_form.html"
        if request.htmx
        else "core/exeats/create.html"
    )
    return render(request, template_name, context)


def _delivery_channel_label(deliveries) -> str:
    """Return a concise label describing which channels received deliveries."""
    has_sms = any(isinstance(item, SMSDelivery) for item in deliveries)
    has_whatsapp = any(isinstance(item, WhatsAppDelivery) for item in deliveries)
    if has_sms and has_whatsapp:
        return "SMS and WhatsApp"
    if has_sms:
        return "SMS"
    if has_whatsapp:
        return "WhatsApp"
    return ""


def _mark_exeat_buttons(request, exeats, profile):
    """Record which row-menu buttons work for this person where they are now."""
    can_act = _opens_in_workspace(request, "exeat_action")
    can_override = _opens_in_workspace(request, "exeat_override")
    for exeat in exeats:
        may_decide = can_approve_exeat_check(
            request.user, exeat, profile=profile
        ) and not (
            exeat.status == Exeat.Status.PENDING
            and needs_another_approver(request.user, exeat)
        )
        exeat.user_can_approve_exeat = may_decide and can_act
        exeat.user_can_override_exeat = may_decide and can_override


def _guardian_consent_permissions(user, exeat):
    """Return ``(can_manage, is_admin_or_senior)`` for guardian consent actions."""
    profile = get_user_profile(user)
    is_admin_or_senior = user.is_superuser or bool(
        profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES)
    )
    is_house_hm = False
    if profile and profile.role == StaffRole.HOUSEMASTER:
        hm = getattr(user, "housemaster", None)
        if hm and exeat.student and hm.house_id == exeat.student.house_id:
            is_house_hm = True
    return (is_admin_or_senior or is_house_hm), is_admin_or_senior


def _opens_in_workspace(request, route_name):
    """Tell whether ActiveWorkspaceMiddleware lets this person open the page now.

    Someone with two jobs keeps the authority of both, but each page opens only
    in its own workspaces. Buttons for the other job must not be offered.
    """
    if request.user.is_superuser:
        return True
    held = [workspace["key"] for workspace in get_available_workspaces(request.user)]
    allowed = set(get_workspaces_for_route(route_name)).intersection(held)
    if not allowed:
        return True
    active = request.session.get("active_workspace")
    if active == "teacher":
        active = "teaching"
    return (active if active in held else held[0]) in allowed


@login_required
@role_required(*EXEAT_ROLES, StaffRole.FORM_MASTER)
@tenant_feature_required("exeat_gate")
def exeat_detail_view(request, pk):
    """
    Renders the official details and printable exeat pass slip for a student.
    """
    exeats = _exeats_for_workspace(
        request,
        Exeat.objects.select_related(
            "category",
            "student__house",
            "student__dormitory",
            "student__class_group",
            "student__guardian",
            "student__secondary_guardian",
            "academic_term",
            "movement",
            "reconciliation",
            "approved_by",
            "approved_by_user",
            "created_by",
        ),
    )
    exeat = get_object_or_404(exeats, pk=pk)
    can_approve_exeat = can_approve_exeat_check(request.user, exeat)
    can_manage_guardian_consent, can_update_guardian_decision = (
        _guardian_consent_permissions(request.user, exeat)
    )
    can_manage_guardian_consent = can_manage_guardian_consent and (
        _opens_in_workspace(request, "exeat_reissue_guardian_link")
    )
    can_update_guardian_decision = can_update_guardian_decision and (
        _opens_in_workspace(request, "exeat_record_guardian_decision")
    )
    ensure_required_confirmations(exeat)
    policy = evaluate_exeat_policy(exeat)
    if policy != exeat.policy_evaluation:
        exeat.policy_evaluation = policy
        Exeat.objects.filter(pk=exeat.pk).update(policy_evaluation=policy)

    latest_requested_sms = (
        exeat.sms_deliveries.filter(event_type=SMSDelivery.EventType.REQUESTED)
        .select_related("fallback_for")
        .order_by("-created_at")
        .first()
    )
    sms_enabled = SMSConfiguration.is_enabled()
    whatsapp_consent_available = whatsapp_consent_guardian(exeat) is not None
    online_consent_channel_available = sms_enabled or whatsapp_consent_available
    fallback_requested_sms = (
        exeat.sms_deliveries.filter(
            event_type=SMSDelivery.EventType.REQUESTED,
            fallback_for__isnull=False,
        )
        .order_by("-created_at")
        .first()
    )
    consent_template = getattr(
        settings, "WHATSAPP_EXEAT_CONSENT_TEMPLATE", "school_exeat_consent"
    )
    latest_requested_whatsapp = (
        exeat.whatsapp_deliveries.filter(
            event_type=WhatsAppDelivery.EventType.REQUESTED,
            template_name=consent_template,
        )
        .order_by("-created_at")
        .first()
    )

    exeat_confirmations = list(exeat.confirmations.select_related("confirmed_by"))
    for confirmation in exeat_confirmations:
        confirmation.can_sign_off = (
            exeat.status == Exeat.Status.PENDING
            and can_sign_off_exeat(
                request.user, exeat, confirmation.confirmation_type
            )
        )

    return render(
        request,
        "core/exeats/detail.html",
        {
            "exeat": exeat,
            "can_approve_exeat": (
                can_approve_exeat and _opens_in_workspace(request, "exeat_action")
            ),
            "can_open_reschedule": _opens_in_workspace(request, "exeat_reschedule"),
            "can_open_override": _opens_in_workspace(request, "exeat_override"),
            "needs_another_approver": (
                can_approve_exeat and needs_another_approver(request.user, exeat)
            ),
            "can_manage_guardian_consent": can_manage_guardian_consent,
            "can_update_guardian_decision": can_update_guardian_decision,
            "show_guardian_phone": _can_see_guardian_phone(request.user),
            "show_dormitory": _can_see_dormitory(request.user),
            "current_time": timezone.now(),
            "exeat_policy": policy,
            "latest_requested_sms": latest_requested_sms,
            "fallback_requested_sms": fallback_requested_sms,
            "latest_requested_whatsapp": latest_requested_whatsapp,
            "sms_enabled": sms_enabled,
            "whatsapp_consent_available": whatsapp_consent_available,
            "online_consent_channel_available": online_consent_channel_available,
            "exeat_confirmations": exeat_confirmations,
            "can_withdraw_exeat": (
                exeat.status == Exeat.Status.PENDING
                and exeat.created_by_id == request.user.pk
            ),
        },
    )


@login_required
@role_required(*EXEAT_APPROVAL_ROLES)
@tenant_feature_required("exeat_gate")
def exeat_approval_review_view(request, pk):
    """
    Phase 4.2: Dedicated Step-2 REVIEW PAGE.

    URL:  /exeats/<uuid:pk>/review/   (name: core:exeat_review)

    This is the long-form, form-based counterpart to the quick POST-only
    approve/reject/cancel actions. Where the 3-dot menu + detail ribbon +
    hub cards only let you "fire and forget" a decision, this page surfaces
    the full ExeatApprovalForm so complex cases can have:

      * Explicit Approve vs Reject dropdown (choice is sticky on save errors)
      * Scoped `approved_by` dropdown (student's own HM + Senior HM only)
        — auto-prefilled to current user if they are a HM record with jurisdiction
      * `approval_remarks` (conditions if Approving, REQUIRED if Rejecting)
      * Full READ-ONLY request + student summary above the form so the
        approver has the full context on the same page (no tab switching)

    Access rules:
      * Only EXEAT_APPROVAL_ROLES (Admin, Senior HM, Housemaster)
      * User must pass `can_approve_exeat_check` (belongs to student's house
        OR Senior HM OR Admin)  — hard 403 if violated, regardless of decorator
      * Exeat MUST currently be status = PENDING — if already approved or
        rejected we redirect to detail with a friendly info flash.
    """
    exeat = get_object_or_404(
        filter_exeats_for_user(
            request.user,
            Exeat.objects.select_related(
                "student",
                "student__house",
                "student__dormitory",
                "student__class_group",
                "student__guardian",
                "academic_term",
                "created_by",
            ),
        ),
        pk=pk,
    )

    # 1. Double-gate jurisdiction — decorator narrows role; this guard narrows SCOPE.
    if not can_approve_exeat_check(request.user, exeat):
        house_label = (
            exeat.student.house.name
            if (exeat.student and exeat.student.house)
            else "this House"
        )
        messages.error(
            request,
            f"Review access denied. Only the Housemaster for {house_label} "
            f"or the Senior Housemaster can review this pending request.",
        )
        return redirect("core:exeat_detail", pk=pk)

    # 2. State-machine guard: only PENDING requests can enter Step-2 review.
    if exeat.status != Exeat.Status.PENDING:
        messages.info(
            request,
            f"Exeat {exeat.exeat_number} is already '{exeat.get_status_display()}'; "
            f"review page is only available for PENDING requests.",
        )
        return redirect("core:exeat_detail", pk=pk)

    if needs_another_approver(request.user, exeat):
        messages.info(request, OWN_REQUEST_MESSAGE)
        return redirect("core:exeat_detail", pk=pk)

    # General emergencies use the override page so the immediate reason and
    # independent 24-hour review are always created (D2).
    if exeat.exeat_type == Exeat.ExeatType.EMERGENCY:
        messages.info(
            request,
            "General emergency departures must be authorized through the "
            "emergency override page.",
        )
        return redirect("core:exeat_override", pk=pk)

    # A guardian "no" blocks the ordinary approval on every route into it, so the
    # only way past it is the emergency override, which records who went ahead.
    if (
        request.method == "POST"
        and request.POST.get("status") == Exeat.Status.APPROVED
        and guardian_rejected(exeat)
    ):
        messages.warning(request, GUARDIAN_REJECTION_WARNING)
        return redirect("core:exeat_detail", pk=pk)

    # 3. Bind / instantiate the Step-2 form.
    if request.method == "POST":
        form = ExeatApprovalForm(
            request.POST,
            instance=exeat,
            student=exeat.student,
            reviewing_user=request.user,
        )
        if form.is_valid():
            reviewed = form.save(commit=False)
            # Every decision keeps the authenticated actor (F-08). Medical
            # approvals are attributed by user, not by a fabricated HouseMaster.
            reviewed.approved_by_user = request.user
            if getattr(form, "medical_authorizer", False):
                reviewed.approved_by = None

            # Safety net: regardless of the dropdown values submitted, if
            # the current user is a HM with jurisdiction and no authorizer
            # was explicitly chosen, stamp them as the signatory.
            if reviewed.status == Exeat.Status.APPROVED and not reviewed.approved_by_id:
                hm = getattr(request.user, "housemaster", None)
                if hm is not None and (
                    hm.is_senior_housemaster
                    or (
                        exeat.student.house_id is not None
                        and hm.house_id == exeat.student.house_id
                    )
                ):
                    reviewed.approved_by = hm

            if reviewed.status == Exeat.Status.APPROVED:
                try:
                    reviewed, movement_created = approve_exeat(
                        exeat,
                        actor=request.user,
                        approved_by=reviewed.approved_by,
                        remarks=reviewed.approval_remarks,
                        policy_override_reason=(
                            request.POST.get("policy_override_reason") or ""
                        ),
                    )
                except ValueError as error:
                    messages.error(request, str(error))
                    return redirect("core:exeat_detail", pk=pk)
                except ValidationError as error:
                    messages.error(request, " ".join(error.messages))
                    return redirect("core:exeat_detail", pk=pk)
                except IntegrityError:
                    messages.error(
                        request,
                        "This student already has an active approved pass. "
                        "Record the return or cancel that pass before approving another.",
                    )
                    return redirect("core:exeat_detail", pk=pk)
            else:
                try:
                    reviewed = reject_exeat(
                        exeat,
                        actor=request.user,
                        remarks=reviewed.approval_remarks,
                    )
                except ValidationError as error:
                    messages.error(request, " ".join(error.messages))
                    return redirect("core:exeat_detail", pk=pk)
                except ValueError as error:
                    messages.error(request, str(error))
                    return redirect("core:exeat_detail", pk=pk)
                movement_created = False

            # Human-friendly success flash with different text per decision.
            signatory = (
                reviewed.approved_by.full_name
                if reviewed.approved_by
                else (
                    reviewed.approved_by_user.get_full_name()
                    or reviewed.approved_by_user.get_username()
                    if reviewed.approved_by_user
                    else "Named authorizer"
                )
            )
            if reviewed.status == Exeat.Status.APPROVED:
                movement_msg = (
                    " Gate movement log entry created — student may now depart through the main gate."
                    if movement_created
                    else " Gate movement log entry confirmed."
                )
                messages.success(
                    request,
                    f"Exeat {reviewed.exeat_number} APPROVED — signed off by {signatory}.{movement_msg}",
                )
            elif reviewed.status == Exeat.Status.REJECTED:
                reason_note = (
                    " (with reason recorded)" if reviewed.approval_remarks else ""
                )
                messages.success(
                    request,
                    f"Exeat {reviewed.exeat_number} REJECTED{reason_note}. Request closed and logged.",
                )

            # Redirect to detail page so the approver can review the
            # decision-stamped pass (and print if Approved).
            return redirect("core:exeat_detail", pk=pk)
        else:
            # Form-level validation errors (e.g. required remarks on Reject).
            messages.error(
                request,
                "Please correct the review-form errors below before submitting.",
            )
    else:
        form = ExeatApprovalForm(
            instance=exeat,
            student=exeat.student,
            reviewing_user=request.user,
        )

    # --- Context prep -------------------------------------------------------
    now = timezone.now()
    queue_age_hours = None
    if exeat.created_at:
        queue_age_hours = round((now - exeat.created_at).total_seconds() / 3600, 1)

    # Identify current user's HM record so "Signing off as" banner is clear.
    current_hm = getattr(request.user, "housemaster", None)

    context = {
        "exeat": exeat,
        "form": form,
        "current_hm": current_hm,
        "queue_age_hours": queue_age_hours,
        "page_subtitle": (
            "Step 2 — Review pending request. Approve (creates gate log) or "
            "Reject (reason required). All context shown above the form."
        ),
    }
    return render(request, "core/exeats/review.html", context)


@login_required
@role_required(*EXEAT_ROLES)
@require_http_methods(["GET", "POST"])
@tenant_feature_required("exeat_gate")
def exeat_reconcile_view(request, pk):
    exeat = get_object_or_404(
        filter_exeats_for_user(
            request.user,
            Exeat.objects.select_related(
                "student__house", "movement", "reconciliation"
            ),
        ),
        pk=pk,
    )
    if not can_approve_exeat_check(request.user, exeat):
        return HttpResponseForbidden(
            "Only the responsible Housemaster or Senior Housemaster can reconcile this pass."
        )
    if exeat.status != Exeat.Status.APPROVED:
        messages.error(request, "Only approved exeat passes can be reconciled.")
        return redirect("core:exeat_detail", pk=exeat.pk)
    if timezone.now() < exeat.expected_departure:
        messages.error(
            request, "A pass can only be reconciled after its scheduled departure time."
        )
        return redirect("core:exeat_detail", pk=exeat.pk)
    if ExeatReconciliation.objects.filter(exeat=exeat).exists():
        messages.error(request, "This pass has already been reconciled.")
        return redirect("core:exeat_detail", pk=exeat.pk)

    movement = ExeatMovement.objects.filter(exeat=exeat).first()
    if movement and (movement.actual_departure or movement.actual_return):
        messages.error(
            request,
            "This pass already has gate movement records and cannot be reconciled.",
        )
        return redirect("core:exeat_detail", pk=exeat.pk)

    form = ExeatReconciliationForm(request.POST or None)
    form.instance.exeat = exeat
    form.instance.reconciled_by = request.user
    if request.method == "POST" and form.is_valid():
        try:
            reconciliation = reconcile_exeat_service(
                exeat,
                outcome=form.cleaned_data["outcome"],
                actual_departure=form.cleaned_data["actual_departure"],
                actual_return=form.cleaned_data["actual_return"],
                reason=form.cleaned_data["reason"],
                actor=request.user,
            )
        except (ValueError, ValidationError) as error:
            messages.error(request, str(error))
            return render(
                request,
                "core/exeats/reconcile.html",
                {"exeat": exeat, "form": form},
            )
        messages.success(
            request, f"Movement records reconciled for {exeat.exeat_number}."
        )
        return redirect("core:exeat_detail", pk=exeat.pk)

    return render(
        request,
        "core/exeats/reconcile.html",
        {"exeat": exeat, "form": form},
    )


def _redirect_to_safe_referer(request, fallback="core:dashboard"):
    """Redirect to HTTP_REFERER only when it passes Django's same-host check."""
    referer = request.META.get("HTTP_REFERER")
    if referer and url_has_allowed_host_and_scheme(
        referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(referer)
    return redirect(fallback)


@login_required
@role_required(*EXEAT_ROLES)
@require_POST
@tenant_feature_required("exeat_gate")
def exeat_action_view(request, pk, action):
    """
    Processes quick workflow actions from the table 3-dots context menu:
      - 'departure': Log real-time exit through school gate (requires gate authority)
      - 'return': Log student return through gate (requires gate authority)
      - 'approve': Housemaster approvals (scoped to assigned House or Senior Housemaster)
      - 'reject': Reject request (scoped to assigned House or Senior Housemaster)
      - 'cancel': Void/cancel pass (scoped to assigned House or Senior Housemaster)
    """
    if action not in {"departure", "return", "approve", "reject", "cancel"}:
        messages.error(request, "Unknown exeat action.")
        return _redirect_to_safe_referer(request)

    exeat = get_object_or_404(
        filter_exeats_for_user(
            request.user,
            Exeat.objects.select_related("student__house", "movement"),
        ),
        pk=pk,
    )
    user_name = request.user.get_full_name() or request.user.username
    now = timezone.now()

    if request.method == "POST":
        # 1. Gate operations
        if action in ("departure", "return"):
            if not can_log_gate_check(request.user):
                messages.error(
                    request,
                    "Permission denied: You are not authorized to log gate checkpoint movements.",
                )
            elif action == "departure":
                departure_available_at = gate_departure_available_at(exeat)
                if exeat.status != Exeat.Status.APPROVED:
                    messages.error(
                        request, "Only approved exeats can have gate departure logged."
                    )
                elif ExeatReconciliation.objects.filter(exeat=exeat).exists():
                    messages.error(
                        request,
                        "This pass has been reconciled; a new gate departure cannot be recorded.",
                    )
                elif now < departure_available_at:
                    messages.error(
                        request,
                        f"Gate departure for {exeat.exeat_number} is available at "
                        f"{timezone.localtime(departure_available_at).strftime('%d %b %Y, %H:%M')}.",
                    )
                elif not exeat.is_emergency_override and not in_allowed_exeat_window(
                    now
                ):
                    messages.error(request, gate_night_window_message())
                else:
                    try:
                        _, recorded, reconciled_count = record_gate_departure(
                            exeat,
                            actor=request.user,
                            recorded_by=user_name,
                            at=now,
                            handover=_posted_handover(request, exeat.student),
                            require_handover=True,
                        )
                    except HandoverRequired as error:
                        messages.info(request, str(error))
                        return _gate_card_redirect(exeat)
                    except ValidationError as error:
                        messages.error(request, error.messages[0])
                        return _gate_card_redirect(exeat)
                    except ValueError as error:
                        messages.error(request, str(error))
                    else:
                        if recorded:
                            enqueue_exeat_event_sms(
                                exeat, SMSDelivery.EventType.DEPARTURE
                            )
                            message = (
                                f"Gate departure recorded for {exeat.student.full_name}."
                            )
                            if reconciled_count:
                                message += (
                                    f" {reconciled_count} unmarked roll-call entry/entries "
                                    "were automatically marked On Exeat."
                                )
                            messages.success(request, message)
                        else:
                            messages.error(
                                request,
                                f"Gate departure is already recorded for {exeat.exeat_number}.",
                            )
            elif action == "return":
                if exeat.status != Exeat.Status.APPROVED:
                    messages.error(
                        request, "Cannot record gate return for an unapproved exeat."
                    )
                elif ExeatReconciliation.objects.filter(
                    exeat=exeat, outcome=ExeatReconciliation.Outcome.UNUSED
                ).exists():
                    messages.error(
                        request, "Cannot log gate return for a pass declared unused."
                    )
                else:
                    try:
                        movement_record, recorded = record_gate_return(
                            exeat,
                            actor=request.user,
                            recorded_by=user_name,
                            at=now,
                        )
                    except ValueError as error:
                        messages.error(request, str(error))
                    else:
                        if movement_record is None:
                            messages.error(
                                request,
                                "A return cannot be recorded without a confirmed departure. "
                                "Use Reconcile Pass if the departure was missed.",
                            )
                        elif not recorded:
                            messages.error(
                                request,
                                f"Gate return is already recorded for {exeat.exeat_number}.",
                            )
                        else:
                            source = (
                                "gate reconciliation"
                                if isinstance(movement_record, ExeatReconciliation)
                                else "gate movement"
                            )
                            open_late_return_incident(
                                exeat,
                                actual_return=now,
                                source=source,
                            )
                            enqueue_exeat_event_sms(exeat, SMSDelivery.EventType.RETURN)
                            messages.success(
                                request,
                                f"Gate return recorded for {exeat.student.full_name}.",
                            )

        # 2. Authorization workflow (approve / reject / cancel)
        elif action in ("approve", "reject", "cancel"):
            # Role guard (belt + suspenders — permission decorator already gates view,
            # but we additionally narrow to EXEAT_APPROVAL_ROLES for these three actions).
            if not can_approve_exeat_check(request.user, exeat):
                house_label = (
                    exeat.student.house.name
                    if (exeat.student and exeat.student.house)
                    else "this House"
                )
                messages.error(
                    request,
                    f"Permission denied: Only the Housemaster for {house_label} "
                    f"or the Senior Housemaster can {action} this exeat.",
                )

            # STATE-MACHINE GUARD — two-step rule: Approve/Reject may only be run on PENDING requests.
            # Already-approved/rejected passes can only be Cancelled (or edited by Admin separately).
            elif (
                action in ("approve", "reject") and exeat.status != Exeat.Status.PENDING
            ):
                messages.error(
                    request,
                    f"Cannot {action} exeat {exeat.exeat_number}: its status is '{exeat.get_status_display()}'. "
                    f"Approve and Reject actions are only allowed on requests currently marked as PENDING. "
                    f"Use Cancel to withdraw an Approved pass instead.",
                )

            # REJECT — capture a one-off rejection reason from POST if provided, store in approval_remarks
            # General emergencies cannot be approved with the ordinary quick
            # action; that would bypass the mandatory reason and 24-hour review.
            elif action == "approve" and exeat.exeat_type == Exeat.ExeatType.EMERGENCY:
                messages.info(
                    request,
                    "Use the emergency authorization page to approve a general "
                    "emergency departure.",
                )
                return redirect("core:exeat_override", pk=exeat.pk)

            elif action == "reject":
                rejection_reason = (request.POST.get("approval_remarks") or "").strip()
                if not rejection_reason:
                    messages.error(
                        request,
                        "A rejection reason is required so the student and guardian "
                        "can understand the decision.",
                    )
                    return redirect("core:exeat_detail", pk=exeat.pk)
                try:
                    exeat = reject_exeat(
                        exeat,
                        actor=request.user,
                        remarks=rejection_reason,
                    )
                except (ValueError, ValidationError) as error:
                    messages.error(request, str(error))
                    return redirect("core:exeat_detail", pk=exeat.pk)
                messages.info(
                    request, f"Exeat request {exeat.exeat_number} was rejected."
                )

            elif action == "approve":
                if guardian_rejected(exeat):
                    messages.warning(request, GUARDIAN_REJECTION_WARNING)
                    return redirect("core:exeat_detail", pk=exeat.pk)

                try:
                    approved_exeat, _movement_created = approve_exeat(
                        exeat,
                        actor=request.user,
                        policy_override_reason=(
                            request.POST.get("policy_override_reason") or ""
                        ),
                    )
                except ValueError as error:
                    messages.error(request, str(error))
                except ValidationError as error:
                    messages.error(request, " ".join(error.messages))
                    return redirect("core:exeat_detail", pk=exeat.pk)
                except IntegrityError:
                    messages.error(
                        request,
                        "This student already has an active approved pass. "
                        "Record the return or cancel that pass before approving another.",
                    )
                    return redirect("core:exeat_detail", pk=exeat.pk)
                else:
                    messages.success(
                        request,
                        f"Exeat pass {approved_exeat.exeat_number} marked as Approved. "
                        "Gate movement log entry created — student may now depart through the main gate.",
                    )

            elif action == "cancel":
                try:
                    cancel_exeat(exeat, actor=request.user)
                except ValueError as error:
                    messages.error(request, str(error))
                except ValidationError as error:
                    messages.error(request, " ".join(error.messages))
                else:
                    messages.info(
                        request,
                        f"Exeat pass {exeat.exeat_number} was cancelled and voided.",
                    )

        invalidate_header_context_cache(request.user, request=request)

    return _redirect_to_safe_referer(request)


@login_required
@role_required(*EXEAT_ROLES, StaffRole.FORM_MASTER)
@require_POST
@tenant_feature_required("exeat_gate")
def exeat_withdraw_view(request, pk):
    """Take back a request the signed-in person made, before it is decided."""
    exeat = get_object_or_404(_exeats_for_workspace(request, Exeat.objects.all()), pk=pk)
    try:
        withdraw_exeat(exeat, actor=request.user)
    except (ValueError, ValidationError) as error:
        messages.error(request, " ".join(getattr(error, "messages", [str(error)])))
    else:
        invalidate_header_context_cache(request.user, request=request)
        messages.success(request, f"Request {exeat.exeat_number} was withdrawn.")
    return redirect("core:exeat_detail", pk=pk)


@require_POST
def logout_view(request):
    """Terminate the user session and clear shared-browser caches on sign-out."""
    if request.user.is_authenticated:
        username = request.user.get_full_name() or request.user.username
        logout(request)
        messages.info(
            request, f"You have been signed out successfully. Goodbye, {username}!"
        )
    response = redirect("core:login")
    response["Clear-Site-Data"] = '"cache", "storage"'
    response["Cache-Control"] = "no-store"
    return response


@never_cache
@login_required
def global_search_view(request):
    """
    Omni-search / Command Palette live endpoint.

    Accepts:
        GET parameter `q`: search query string

    Performs cross-model search across:
        - Students (full_name, admission_no, index_number)
        - Exeats (exeat_number, destination, student full_name, student admission_no)
        - Houses & Dormitories (House.name, Dormitory.name)
        - Disciplinary Records (offense, student full_name, action_taken)
        - Quick Actions (navigational shortcuts & command triggers)

    Returns:
        Rendered partial 'components/search_results.html'
    """
    query = request.GET.get("q", "").strip()
    school_uses_boarding = feature_fits_school_level("boarding_management")
    profile = get_user_profile(request.user)
    role = profile.role if profile else None
    in_classroom_workspace = (
        is_active_workspace(request, "teaching")
        or is_active_workspace(request, "form_master")
        or is_active_workspace(request, "hod")
    )
    is_boarding_leader_search = bool(
        request.user.is_superuser
        or (
            profile
            and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES)
            and not in_classroom_workspace
        )
    )
    is_academic_head_search = bool(
        role == StaffRole.ACADEMIC_HEAD
        and feature_enabled("academic_features")
        and is_active_workspace(request, "academic_head")
    )
    is_admin_search = is_boarding_leader_search or is_academic_head_search

    if len(query) < 2:
        return render(
            request,
            "components/search_results.html",
            {
                "query": query,
                "is_short": True,
                "is_admin_search": is_admin_search,
                "can_search_create_exeat": False,
                "can_search_manage_conduct": False,
                "students": [],
                "exeats": [],
                "houses": [],
                "dormitories": [],
                "conduct_records": [],
                "quick_actions": [],
                "total_results": 0,
            },
        )
    house_scope = None
    if (
        not is_admin_search
        and not in_classroom_workspace
        and role in (StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR)
    ):
        housemaster = getattr(request.user, "housemaster", None)
        if housemaster and housemaster.house_id:
            house_scope = housemaster.house
        elif profile:
            assigned_dormitory = (
                profile.roll_call_dormitories.select_related("house").first()
            )
            if assigned_dormitory:
                house_scope = assigned_dormitory.house
    teacher_results = []

    student_name_query = Q()
    exeat_student_name_query = Q()
    conduct_student_name_query = Q()
    for term in query.split():
        student_name_query &= Q(full_name__icontains=term)
        exeat_student_name_query &= Q(student__full_name__icontains=term)
        conduct_student_name_query &= Q(student__full_name__icontains=term)

    base_student_results = (
        Student.objects.filter(
            student_name_query
            | Q(admission_no__icontains=query)
            | Q(index_number__icontains=query)
        )
        .select_related("house", "dormitory", "programme", "class_group")
        .order_by("full_name", "pk")
    )

    base_student_results = filter_queryset_by_student_campus(
        request.user, base_student_results
    )

    is_classroom_searcher = bool(
        not is_admin_search
        and house_scope is None
        and (
            role in (StaffRole.TEACHER, StaffRole.FORM_MASTER, StaffRole.HOD)
            or in_classroom_workspace
        )
        and can_submit_classroom_conduct(request.user)
    )

    if is_admin_search:
        student_results = base_student_results
    elif house_scope is not None:
        student_results = base_student_results.filter(house_id=house_scope.pk)
    elif role == StaffRole.GATE_OFFICER and feature_enabled("exeat_gate"):
        student_results = base_student_results.filter(
            status=Student.EnrollmentStatus.ENROLLED
        )
    elif role == StaffRole.MEDICAL and (
        feature_enabled("student_welfare") or feature_enabled("movement_safety")
    ):
        student_results = base_student_results.filter(
            status=Student.EnrollmentStatus.ENROLLED
        )
    elif is_classroom_searcher:
        teacher_results = lookup_teacher_students(
            request.user,
            query,
            include_passes=feature_enabled("exeat_gate"),
            limit=5,
        )
        basic_ids = set(
            Student.objects.filter(
                pk__in=[row["id"] for row in teacher_results],
                class_group__school_level__in=BASIC_SCHOOL_LEVELS,
            ).values_list("pk", flat=True)
        )
        for row in teacher_results:
            row["uses_secondary_records"] = (
                school_uses_boarding and row["id"] not in basic_ids
            )
        student_results = Student.objects.none()
    else:
        student_results = Student.objects.none()
    students = list(student_results[:5])

    boarding_enabled = feature_enabled("boarding_management")
    movement_enabled = feature_enabled("movement_safety")
    welfare_enabled = feature_enabled("student_welfare")

    # 2. Search Exeat Passes (School-wide boarding leadership only)
    if is_boarding_leader_search and movement_enabled:
        exeat_results = Exeat.objects.filter(
            Q(exeat_number__icontains=query)
            | Q(destination__icontains=query)
            | exeat_student_name_query
            | Q(student__admission_no__icontains=query)
        ).select_related("student", "student__house", "movement")
        exeat_results = filter_exeats_for_user(request.user, exeat_results)
        exeats = list(exeat_results[:5])
    else:
        exeats = []
    is_super = request.user.is_superuser

    # 3. Search Houses & Dormitories (Restricted to school-wide boarding & admin roles)
    houses = []
    dormitories = []
    if is_boarding_leader_search and boarding_enabled:
        house_results = House.objects.filter(name__icontains=query)
        house_results = filter_queryset_by_house(request.user, house_results, "pk")
        houses = list(house_results[:4])
        dormitory_results = Dormitory.objects.filter(
            Q(name__icontains=query) | Q(house__name__icontains=query)
        ).select_related("house")
        dormitory_results = filter_queryset_by_house(
            request.user,
            dormitory_results,
            "house_id",
            campus_lookup="house__campus_id",
        )
        dormitories = list(dormitory_results[:4])

    # 4. Search Disciplinary Records (Restricted to conduct management roles)
    can_search_manage_conduct = welfare_enabled and bool(
        is_super
        or (
            is_boarding_leader_search
            and profile
            and profile.has_role(*CONDUCT_MANAGEMENT_ROLES)
        )
        or is_academic_head_search
    )
    can_search_create_exeat = movement_enabled and bool(
        is_boarding_leader_search
        and (is_super or (profile and profile.has_role(*EXEAT_CREATE_ROLES)))
    )
    conduct_records = []
    if can_search_manage_conduct:
        conduct_results = DisciplinaryRecord.objects.filter(
            Q(offense__icontains=query)
            | conduct_student_name_query
            | Q(action_taken__icontains=query)
        ).select_related("student", "student__house")
        conduct_results = filter_queryset_by_house(
            request.user,
            conduct_results,
            "student__house_id",
            school_wide_roles=_academic_head_scope_roles(request),
        )
        conduct_records = list(conduct_results[:5])

    # 5. Quick Actions matching (Filtered by role permissions)
    q_lower = query.lower()
    system_quick_actions = [
        {
            "title": "Executive Dashboard",
            "description": (
                "Return to the main high school management metrics and active passes"
                if school_uses_boarding
                else "Return to the main school dashboard"
            ),
            "url": reverse("core:dashboard"),
            "badge": "System",
            "badge_color": "bg-slate-100 text-slate-700 border-slate-200",
            "icon": "home",
            "keywords": [
                "dashboard",
                "home",
                "metrics",
                "stats",
                "analytics",
                "overview",
            ],
        },
    ]

    if can_search_create_exeat:
        system_quick_actions.append(
            {
                "title": "New Exeat Request",
                "description": "Issue or register a new exeat pass for a student",
                "url": reverse("core:exeat_create"),
                "badge": "Action",
                "badge_color": "bg-emerald-50 text-emerald-700 border-emerald-200",
                "icon": "ticket",
                "keywords": [
                    "exeat",
                    "leave",
                    "pass",
                    "permission",
                    "out",
                    "new",
                    "create",
                    "issue",
                ],
            }
        )

    if school_uses_boarding and (is_super or role in GATE_ROLES):
        system_quick_actions.append(
            {
                "title": "Gate Dashboard",
                "description": "Gate operations metrics, campus occupancy, and duty history",
                "url": reverse("core:gate_dashboard"),
                "badge": "Gate",
                "badge_color": "bg-sky-50 text-sky-700 border-sky-200",
                "icon": "home",
                "keywords": [
                    "gate",
                    "dashboard",
                    "operations",
                    "security",
                ],
            }
        )
        system_quick_actions.append(
            {
                "title": "Gate Security Terminal",
                "description": "Record student gate check-out departures and check-in arrivals",
                "url": reverse("core:gate_security"),
                "badge": "Gate Log",
                "badge_color": "bg-blue-50 text-blue-700 border-blue-200",
                "icon": "gate",
                "keywords": [
                    "gate",
                    "security",
                    "movement",
                    "departure",
                    "arrival",
                    "return",
                    "check",
                    "out",
                    "in",
                    "scan",
                    "qr",
                ],
            }
        )
        system_quick_actions.append(
            {
                "title": "Find Student (Gate)",
                "description": "Look up basic student details and housemaster contacts",
                "url": reverse("core:gate_find_student"),
                "badge": "Lookup",
                "badge_color": "bg-slate-100 text-slate-700 border-slate-200",
                "icon": "shield",
                "keywords": [
                    "find",
                    "student",
                    "contact",
                    "housemaster",
                    "phone",
                ],
            }
        )

    if school_uses_boarding and (
        is_super
        or role in SCHOOL_WIDE_BOARDING_ROLES
        or (house_scope is not None and role in ROLL_CALL_ROLES)
    ):
        system_quick_actions.append(
            {
                "title": "Roll Call Sessions",
                "description": "Dormitory roll call inspection register and attendance roster",
                "url": reverse("core:roll_call_sessions"),
                "badge": "Roll Call",
                "badge_color": "bg-indigo-50 text-indigo-700 border-indigo-200",
                "icon": "clipboard",
                "keywords": [
                    "roll call",
                    "muster",
                    "attendance",
                    "roster",
                    "dormitory",
                    "house",
                ],
            }
        )

    if (
        is_super
        or (
            not in_classroom_workspace
            and profile
            and profile.has_role(*CONDUCT_MANAGEMENT_ROLES)
        )
        or is_academic_head_search
    ):
        system_quick_actions.append(
            {
                "title": "Record Conduct Incident",
                "description": "Log student infraction, disciplinary offense, or warning",
                "url": reverse("core:incident_create"),
                "badge": "Conduct",
                "badge_color": "bg-amber-50 text-amber-700 border-amber-200",
                "icon": "alert",
                "keywords": [
                    "conduct",
                    "incident",
                    "discipline",
                    "offense",
                    "punish",
                    "warning",
                    "suspension",
                    "log",
                    "new",
                ],
            }
        )

    if school_uses_boarding and is_boarding_leader_search:
        system_quick_actions.append(
            {
                "title": "Houses & Dormitories Overview",
                "description": "View boarding houses, dorm capacity, and bed allocations",
                "url": reverse("core:house_list"),
                "badge": "Housing",
                "badge_color": "bg-purple-50 text-purple-700 border-purple-200",
                "icon": "building",
                "keywords": [
                    "house",
                    "dorm",
                    "dormitory",
                    "bed",
                    "capacity",
                    "occupancy",
                    "hostel",
                ],
            }
        )

    if is_super or role in REPORT_ROLES:
        system_quick_actions.append(
            {
                "title": "Reports & Stats Dashboard",
                "description": (
                    "Aggregated operational metrics and boarding analytics"
                    if school_uses_boarding
                    else "School reports and figures"
                ),
                "url": reverse("core:reports"),
                "badge": "Reports",
                "badge_color": "bg-sky-50 text-sky-700 border-sky-200",
                "icon": "chart",
                "keywords": ["reports", "stats", "analytics", "metrics", "graphs"],
            }
        )

    if is_super or role in ADMIN_ROLES:
        system_quick_actions.append(
            {
                "title": "System Configuration Hub",
                "description": "Academic terms and school operational settings",
                "url": reverse("core:configuration"),
                "badge": "Settings",
                "badge_color": "bg-amber-50 text-amber-700 border-amber-200",
                "icon": "settings",
                "keywords": ["configuration", "terms", "academic term", "settings"],
            }
        )

    if is_super:
        system_quick_actions.append(
            {
                "title": "Django Administration",
                "description": "Access core administrative models, users, and system permissions",
                "url": reverse("admin:index"),
                "badge": "Admin",
                "badge_color": "bg-rose-50 text-rose-700 border-rose-200",
                "icon": "shield",
                "keywords": [
                    "admin",
                    "django",
                    "users",
                    "superuser",
                    "settings",
                    "config",
                ],
            }
        )

    matched_quick_actions = [
        action
        for action in system_quick_actions
        if q_lower in action["title"].lower()
        or q_lower in action["description"].lower()
        or any(q_lower in kw or kw in q_lower for kw in action["keywords"])
    ][:3]

    total_results = (
        len(students)
        + len(teacher_results)
        + len(exeats)
        + len(houses)
        + len(dormitories)
        + len(conduct_records)
        + len(matched_quick_actions)
    )

    context = {
        "query": query,
        "is_short": False,
        "shows_pass_check": works_with_secondary_students(request.user),
        "is_admin_search": is_admin_search,
        "can_search_create_exeat": can_search_create_exeat,
        "can_search_manage_conduct": can_search_manage_conduct,
        "students": students,
        "teacher_students": teacher_results,
        "exeats": exeats,
        "houses": houses,
        "dormitories": dormitories,
        "conduct_records": conduct_records,
        "quick_actions": matched_quick_actions,
        "total_results": total_results,
    }
    return render(request, "components/search_results.html", context)


@login_required
@ensure_csrf_cookie
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_sessions_view(request):
    """Render roll-call sessions limited to the user's assigned dormitories."""
    available_dormitories = filter_queryset_by_roll_call_dormitory(
        request.user,
        Dormitory.objects.select_related("house").order_by("house__name", "name"),
        "pk",
    )
    houses = House.objects.filter(dormitories__in=available_dormitories).distinct()
    houses = houses.order_by("display_order", "name").prefetch_related("dormitories")

    selected_house_id = parse_uuid_parameter(request.GET.get("house"), "house")
    if isinstance(selected_house_id, HttpResponse):
        return selected_house_id
    selected_status = request.GET.get("session_status", "").strip()
    sessions_qs = (
        RollCallSession.objects.exclude(status=RollCallSession.Status.VOIDED)
        .select_related(
            "house", "dormitory", "conducted_by", "academic_term"
        )
        .annotate(
            roll_call_total_students=Count("entries"),
            roll_call_present_count=Count(
                "entries",
                filter=Q(entries__status=RollCallEntry.Status.PRESENT),
            ),
            roll_call_unmarked_count=Count(
                "entries",
                filter=Q(entries__status=RollCallEntry.Status.UNMARKED),
            ),
            roll_call_absent_count=Count(
                "entries",
                filter=Q(entries__status=RollCallEntry.Status.ABSENT),
            ),
            roll_call_on_exeat_count=Count(
                "entries",
                filter=Q(entries__status=RollCallEntry.Status.ON_EXEAT),
            ),
            roll_call_infirmary_count=Count(
                "entries",
                filter=Q(entries__status=RollCallEntry.Status.INFIRMARY),
            ),
        )
        .order_by("-date", "-created_at")
    )

    if selected_house_id:
        sessions_qs = sessions_qs.filter(house_id=selected_house_id)
    sessions_qs = filter_queryset_by_roll_call_dormitory(
        request.user, sessions_qs
    )
    if selected_status:
        sessions_qs = sessions_qs.filter(status=selected_status)

    pending_follow_ups_qs = (
        RollCallAbsenceFollowUp.objects.filter(
            status=RollCallAbsenceFollowUp.Status.PENDING
        )
        .exclude(entry__session__status=RollCallSession.Status.VOIDED)
        .select_related(
            "entry__student",
            "entry__session",
            "entry__session__house",
        )
        .order_by("created_at")
    )
    pending_follow_ups_qs = filter_queryset_by_roll_call_dormitory(
        request.user,
        pending_follow_ups_qs,
        "entry__session__dormitory_id",
    )
    if selected_house_id:
        pending_follow_ups_qs = pending_follow_ups_qs.filter(
            entry__session__house_id=selected_house_id
        )
    pending_follow_ups_page, pending_follow_up_pagination_query = paginate_queryset(
        pending_follow_ups_qs,
        request,
        page_parameter="follow_up_page",
    )
    pending_follow_up_count = pending_follow_ups_page.paginator.count

    recent_sessions = list(sessions_qs[:15])
    selected_session_id = request.GET.get("session_id")
    highlighted_follow_up_id = request.GET.get("follow_up_id", "").strip()
    highlighted_follow_up_entry_id = ""
    if highlighted_follow_up_id:
        try:
            highlighted_follow_up = pending_follow_ups_qs.filter(pk=highlighted_follow_up_id).first()
            if highlighted_follow_up:
                highlighted_follow_up_entry_id = str(highlighted_follow_up.entry_id)
        except ValidationError:
            highlighted_follow_up_entry_id = ""
    current_session = None
    session_entries = []
    session_entries_page = None

    if selected_session_id:
        current_session = (
            sessions_qs.filter(pk=selected_session_id)
            .select_related("house", "dormitory", "conducted_by")
            .first()
        )
    elif recent_sessions:
        in_progress = next(
            (
                s
                for s in recent_sessions
                if s.status == RollCallSession.Status.IN_PROGRESS
            ),
            None,
        )
        if in_progress is None and len(recent_sessions) == 15:
            in_progress = sessions_qs.filter(
                status=RollCallSession.Status.IN_PROGRESS
            ).first()
        current_session = in_progress or recent_sessions[0]

    if current_session:
        session_entries_qs = (
            current_session.entries.select_related(
                "student",
                "student__house",
                "student__dormitory",
                "student__class_group",
            )
            .prefetch_related(
                Prefetch(
                    "absence_follow_ups",
                    queryset=RollCallAbsenceFollowUp.objects.filter(
                        status=RollCallAbsenceFollowUp.Status.PENDING
                    ).order_by("-created_at"),
                    to_attr="pending_absence_follow_ups",
                ),
                Prefetch(
                    "absence_follow_ups",
                    queryset=RollCallAbsenceFollowUp.objects.order_by("-created_at")[
                        :1
                    ],
                    to_attr="latest_absence_follow_ups",
                ),
            )
            .order_by("student__full_name")
        )
        session_entries_page, pagination_query = paginate_queryset(
            session_entries_qs, request, page_parameter="entry_page"
        )
        session_entries = session_entries_page
    else:
        pagination_query = request.GET.copy()
        pagination_query.pop("entry_page", None)
        pagination_query = pagination_query.urlencode()

    profile = get_user_profile(request.user)
    is_admin = request.user.is_superuser or (
        profile is not None and profile.has_role(StaffRole.ADMIN)
    )
    can_delete_session = bool(
        current_session
        and (
            is_admin
            or current_session.created_by_id == request.user.pk
            or (
                current_session.created_by_id is None
                and current_session.conducted_by is not None
                and current_session.conducted_by.user_id == request.user.pk
            )
        )
    )
    context = {
        "houses": houses,
        "recent_sessions": recent_sessions,
        "current_session": current_session,
        "pending_absence_count": (
            current_session.entries.filter(
                absence_follow_ups__status=RollCallAbsenceFollowUp.Status.PENDING
            )
            .distinct()
            .count()
            if current_session
            and (
                pending_follow_up_count > 0
                or current_session.status == RollCallSession.Status.VOIDED
            )
            else 0
        ),
        "pending_follow_ups": pending_follow_ups_page,
        "pending_follow_up_count": pending_follow_up_count,
        "pending_follow_up_pagination_query": pending_follow_up_pagination_query,
        "session_entries": session_entries,
        "session_entries_page": session_entries_page,
        "pagination_query": pagination_query,
        "pagination_parameter": "entry_page",
        "selected_house": selected_house_id,
        "highlighted_follow_up_entry_id": highlighted_follow_up_entry_id,
        "selected_status": selected_status,
        "can_view_all_houses": get_roll_call_dormitories(request.user) is None,
        "can_delete_session": can_delete_session,
        "available_roll_call_dormitories": available_dormitories,
    }

    if request.htmx:
        return render(
            request, "core/operations/partials/roll_call_roster.html", context
        )
    return render(request, "core/operations/roll_call.html", context)


def _require_medical_lead(request):
    # role_required lets superusers through; sick bay notes are not for them.
    if not is_medical_lead(request.user):
        raise PermissionDenied("Only the Medical Lead can open the sick bay.")


@login_required
@tenant_feature_required("student_welfare")
@require_http_methods(["GET", "POST"])
@role_required(StaffRole.MEDICAL)
def sick_bay_visits_view(request):
    """Record sick-bay arrivals and show open and recent visits."""
    _require_medical_lead(request)
    form = SickBayVisitForm(
        request.POST if request.method == "POST" else None
    )
    form.fields["student"].queryset = filter_queryset_by_campus(
        request.user,
        form.fields["student"].queryset,
        "campus_id",
        fallback_campus_lookups=("house__campus_id",),
    )
    if request.method == "POST" and form.is_valid():
        student = form.cleaned_data["student"]
        visit = None
        with transaction.atomic():
            Student.objects.select_for_update().get(pk=student.pk)
            if SickBayVisit.objects.filter(
                student=student,
                checked_out_at__isnull=True,
            ).exists():
                form.add_error(
                    "student",
                    "This student already has an open sick-bay visit.",
                )
            else:
                visit = form.save(commit=False)
                visit.checked_in_by = request.user
                visit.save()
                reconcile_sick_bay_visit_with_roll_calls(visit)
                AuditEvent.record(
                    actor=request.user,
                    action=AuditEvent.Action.SICK_BAY_CHECKIN,
                    target_type="SickBayVisit",
                    target_id=visit.pk,
                    summary=f"Admitted {student.full_name} to Sick Bay",
                )

        if visit is not None:
            messages.success(
                request,
                f"{student.full_name} was checked into the sick bay.",
            )
            return redirect("core:sick_bay_visits")

    selected_student = None
    if request.method == "POST":
        student_id = parse_uuid_parameter(request.POST.get("student"), "student")
        # The form already reports an id that is not a real one.
        if isinstance(student_id, uuid.UUID):
            selected_student = (
                Student.objects.filter(pk=student_id)
                .select_related("house", "dormitory", "class_group")
                .first()
            )

    visits = filter_queryset_by_campus(
        request.user,
        SickBayVisit.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__class_group",
            "checked_in_by",
            "checked_out_by",
        ),
        "student__campus_id",
        fallback_campus_lookups=("student__house__campus_id",),
    )
    context = {
        "form": form,
        "selected_student": selected_student,
        "open_visits": visits.filter(checked_out_at__isnull=True).order_by(
            "checked_in_at"
        ),
        "recent_visits": visits.filter(checked_out_at__isnull=False)[:50],
        "waiting_work": waiting_work(request, "medical"),
    }
    return render(request, "core/operations/sick_bay.html", context)


@login_required
@tenant_feature_required("student_welfare")
@require_POST
@role_required(StaffRole.MEDICAL)
def sick_bay_visit_checkout_view(request, visit_pk):
    """Record a student's departure from the sick bay."""
    _require_medical_lead(request)
    with transaction.atomic():
        visit = get_object_or_404(
            filter_queryset_by_campus(
                request.user,
                SickBayVisit.objects.select_for_update(of=("self",)),
                "student__campus_id",
                fallback_campus_lookups=("student__house__campus_id",),
            ),
            pk=visit_pk,
            checked_out_at__isnull=True,
        )
        visit.checked_out_at = timezone.now()
        visit.checked_out_by = request.user
        visit.save(
            update_fields=["checked_out_at", "checked_out_by", "updated_at"]
        )
        reconcile_sick_bay_checkout_with_roll_calls(visit)
        AuditEvent.record(
            actor=request.user,
            action=AuditEvent.Action.SICK_BAY_CHECKOUT,
            target_type="SickBayVisit",
            target_id=visit.pk,
            summary=f"Discharged {visit.student.full_name} from Sick Bay",
        )

    messages.success(
        request,
        f"{visit.student.full_name} was checked out of the sick bay.",
    )
    return redirect("core:sick_bay_visits")


@login_required
@role_required(*GATE_ROLES)
@tenant_feature_required("exeat_gate")
def gate_dashboard_view(request):
    """
    Dedicated dashboard for Gate Security officers tracking activities across
    academic years, active movements, departures awaiting exit, and personal metrics.
    """
    house_scope = get_gate_house_scope(request.user)
    now = timezone.now()
    active_duty = active_gate_assignment(request.user, at=now)
    gate_station = (
        active_duty.gate_name if active_duty else "Main Gate (School Compound)"
    )

    academic_years = list(AcademicYear.objects.all().order_by("-start_date"))
    selected_year_id = request.GET.get("academic_year", "").strip()
    selected_academic_year = None
    if selected_year_id:
        selected_academic_year = next(
            (y for y in academic_years if str(y.pk) == selected_year_id),
            None,
        )
    if not selected_academic_year:
        selected_academic_year = next(
            (y for y in academic_years if y.is_current),
            academic_years[0] if academic_years else None,
        )

    active_departures = (
        ExeatMovement.objects.filter(
            actual_departure__isnull=False, actual_return__isnull=True
        )
        .select_related(
            "exeat",
            "exeat__student",
            "exeat__student__house",
            "exeat__student__dormitory",
        )
        .order_by("actual_departure")
    )
    active_reconciliations = (
        ExeatReconciliation.objects.filter(
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_return__isnull=True,
        )
        .select_related("exeat", "exeat__student", "exeat__student__house")
        .order_by("actual_departure")
    )
    active_departures = filter_queryset_by_student_campus(
        request.user, active_departures, "exeat__student"
    )
    active_reconciliations = filter_queryset_by_student_campus(
        request.user, active_reconciliations, "exeat__student"
    )
    if house_scope is not None:
        active_departures = active_departures.filter(
            exeat__student__house_id=house_scope.pk
        )
        active_reconciliations = active_reconciliations.filter(
            exeat__student__house_id=house_scope.pk
        )

    boarders = filter_queryset_by_student_campus(
        request.user,
        Student.objects.exclude(status=Student.EnrollmentStatus.COMPLETED).filter(
            residency=Student.ResidencyStatus.BOARDING
        ),
    )
    if house_scope is not None:
        boarders = boarders.filter(house_id=house_scope.pk)
    total_boarders = boarders.count()

    dep_stats = active_departures.aggregate(
        total=Count("id"),
        overdue=Count("id", filter=Q(exeat__expected_return__lte=now)),
    )
    recon_stats = active_reconciliations.aggregate(
        total=Count("id"),
        overdue=Count("id", filter=Q(exeat__expected_return__lte=now)),
    )
    currently_out_count = (dep_stats["total"] or 0) + (recon_stats["total"] or 0)
    overdue_count = (dep_stats["overdue"] or 0) + (recon_stats["overdue"] or 0)
    in_campus_count = max(0, total_boarders - currently_out_count)

    if currently_out_count > 0:
        movement_rows = active_departures.order_by().values(
            "exeat_id",
            "actual_departure",
            student_name=F("exeat__student__full_name"),
            student_admission=F("exeat__student__admission_no"),
            student_house=F("exeat__student__house__name"),
            exeat_number=F("exeat__exeat_number"),
            expected_return=F("exeat__expected_return"),
            reconciled=Value(False, output_field=BooleanField()),
        )
        reconciliation_rows = active_reconciliations.order_by().values(
            "exeat_id",
            "actual_departure",
            student_name=F("exeat__student__full_name"),
            student_admission=F("exeat__student__admission_no"),
            student_house=F("exeat__student__house__name"),
            exeat_number=F("exeat__exeat_number"),
            expected_return=F("exeat__expected_return"),
            reconciled=Value(True, output_field=BooleanField()),
        )
        active_out_source = movement_rows.union(reconciliation_rows).order_by(
            "actual_departure"
        )
    else:
        active_out_source = []
    active_out_page, active_out_query = paginate_queryset(
        active_out_source,
        request,
        page_parameter="out_page",
    )

    awaiting_departures = (
        Exeat.objects.filter(
            status=Exeat.Status.APPROVED,
            movement__actual_departure__isnull=True,
            reconciliation__isnull=True,
        )
        .select_related("student", "student__house", "student__dormitory", "movement")
        .order_by("-expected_departure")
    )
    awaiting_departures = filter_queryset_by_student_campus(
        request.user, awaiting_departures, "student"
    )
    if house_scope is not None:
        awaiting_departures = awaiting_departures.filter(
            student__house_id=house_scope.pk
        )
    gate_departure_window_open = in_allowed_exeat_window(now)
    departure_grace_minutes = gate_departure_grace_minutes()
    departure_cutoff = now + timezone.timedelta(minutes=departure_grace_minutes)
    ready_filter = Q(expected_departure__lte=departure_cutoff, expected_return__gt=now)
    if not gate_departure_window_open:
        ready_filter &= Q(is_emergency_override=True)
    awaiting_stats = awaiting_departures.aggregate(
        total=Count("id"),
        ready=Count("id", filter=ready_filter),
    )
    awaiting_departure_count = awaiting_stats["total"] or 0
    ready_for_exit_count = awaiting_stats["ready"] or 0
    awaiting_departures_page, awaiting_departures_query = paginate_queryset(
        awaiting_departures if awaiting_departure_count > 0 else [],
        request,
        page_parameter="awaiting_page",
    )
    for exeat in awaiting_departures_page:
        exeat.gate_departure_available_at = gate_departure_available_at(
            exeat,
            grace_minutes=departure_grace_minutes,
        )

    officer_name = request.user.get_full_name() or request.user.username
    today_start, today_end = local_date_range_bounds(timezone.localdate(now))
    today_dep_q = (
        Q(departure_recorded_by_user=request.user)
        | Q(departure_recorded_by=officer_name)
    ) & Q(actual_departure__gte=today_start, actual_departure__lt=today_end)
    today_ret_q = (
        Q(return_recorded_by_user=request.user)
        | Q(return_recorded_by=officer_name)
    ) & Q(actual_return__gte=today_start, actual_return__lt=today_end)
    today_stats = ExeatMovement.objects.filter(today_dep_q | today_ret_q).aggregate(
        departures=Count("id", filter=today_dep_q),
        returns=Count("id", filter=today_ret_q),
    )
    today_departures = today_stats["departures"] or 0
    today_returns = today_stats["returns"] or 0

    personal_stats = get_gate_officer_personal_stats(
        request.user, selected_academic_year
    )
    personal_movements_page, personal_movements_query = paginate_queryset(
        personal_stats["movements"] if personal_stats["total_movements"] > 0 else [],
        request,
        page_parameter="movement_page",
    )

    context = {
        "user_house_scope": house_scope,
        "gate_station": gate_station,
        "active_duty": active_duty,
        "academic_years": academic_years,
        "selected_academic_year": selected_academic_year,
        "in_campus_count": in_campus_count,
        "total_boarders": total_boarders,
        "currently_out_count": currently_out_count,
        "overdue_count": overdue_count,
        "ready_for_exit_count": ready_for_exit_count,
        "awaiting_departure_count": awaiting_departure_count,
        "active_out": active_out_page,
        "active_out_page": active_out_page,
        "active_out_query": active_out_query,
        "awaiting_departures": awaiting_departures_page,
        "awaiting_departures_page": awaiting_departures_page,
        "awaiting_departures_query": awaiting_departures_query,
        "personal_departures_count": personal_stats["departures_count"],
        "personal_returns_count": personal_stats["returns_count"],
        "personal_total_movements": personal_stats["total_movements"],
        "today_departures": today_departures,
        "today_returns": today_returns,
        "personal_movements": personal_movements_page,
        "personal_movements_page": personal_movements_page,
        "personal_movements_query": personal_movements_query,
        "recent_movements_page": personal_movements_page,
        "recent_movements_query": personal_movements_query,
        "gate_departure_window_open": gate_departure_window_open,
        "gate_departure_window": exeat_window_label(),
        "current_time": now,
    }
    return render(request, "core/operations/gate_dashboard.html", context)


@login_required
@role_required(*GATE_ROLES)
@tenant_feature_required("exeat_gate")
def gate_security_view(request):
    """Render school-wide gate operations without roll-call data."""
    house_scope = get_gate_house_scope(request.user)
    now = timezone.now()
    active_duty = active_gate_assignment(request.user, at=now)
    gate_station = (
        active_duty.gate_name if active_duty else "Main Gate (School Compound)"
    )

    from core.models import GateScanLog

    recent_scans = (
        GateScanLog.objects.filter(officer=request.user)
        .select_related("student", "exeat")
        .order_by("-created_at")[:8]
    )

    active_departures = (
        ExeatMovement.objects.filter(
            actual_departure__isnull=False, actual_return__isnull=True
        )
        .select_related(
            "exeat",
            "exeat__student",
            "exeat__student__house",
            "exeat__student__dormitory",
        )
        .order_by("actual_departure")
    )

    active_reconciliations = (
        ExeatReconciliation.objects.filter(
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_return__isnull=True,
        )
        .select_related("exeat", "exeat__student", "exeat__student__house")
        .order_by("actual_departure")
    )
    active_departures = filter_queryset_by_student_campus(
        request.user, active_departures, "exeat__student"
    )
    active_reconciliations = filter_queryset_by_student_campus(
        request.user, active_reconciliations, "exeat__student"
    )
    if house_scope is not None:
        active_departures = active_departures.filter(
            exeat__student__house_id=house_scope.pk
        )
        active_reconciliations = active_reconciliations.filter(
            exeat__student__house_id=house_scope.pk
        )

    boarders = filter_queryset_by_student_campus(
        request.user,
        Student.objects.exclude(status=Student.EnrollmentStatus.COMPLETED).filter(
            residency=Student.ResidencyStatus.BOARDING
        ),
    )
    if house_scope is not None:
        boarders = boarders.filter(house_id=house_scope.pk)
    total_boarders = boarders.count()

    dep_stats = active_departures.aggregate(
        total=Count("id"),
        overdue=Count("id", filter=Q(exeat__expected_return__lte=now)),
    )
    recon_stats = active_reconciliations.aggregate(
        total=Count("id"),
        overdue=Count("id", filter=Q(exeat__expected_return__lte=now)),
    )
    currently_out_count = (dep_stats["total"] or 0) + (recon_stats["total"] or 0)
    overdue_count = (dep_stats["overdue"] or 0) + (recon_stats["overdue"] or 0)

    if currently_out_count > 0:
        movement_rows = active_departures.order_by().values(
            "exeat_id",
            "actual_departure",
            student_name=F("exeat__student__full_name"),
            exeat_number=F("exeat__exeat_number"),
            expected_return=F("exeat__expected_return"),
            reconciled=Value(False, output_field=BooleanField()),
        )
        reconciliation_rows = active_reconciliations.order_by().values(
            "exeat_id",
            "actual_departure",
            student_name=F("exeat__student__full_name"),
            exeat_number=F("exeat__exeat_number"),
            expected_return=F("exeat__expected_return"),
            reconciled=Value(True, output_field=BooleanField()),
        )
        active_out_source = movement_rows.union(reconciliation_rows).order_by(
            "actual_departure"
        )
    else:
        active_out_source = []
    active_out_page, active_out_query = paginate_queryset(
        active_out_source,
        request,
        page_parameter="out_page",
    )
    in_campus_count = max(0, total_boarders - currently_out_count)

    current_academic_year = AcademicYear.objects.filter(is_current=True).first()
    academic_year_movements = ExeatMovement.objects.none()
    academic_year_departures = 0
    academic_year_returns = 0
    gate_operations_are_personal = False
    if current_academic_year:
        year_start, year_end = local_date_range_bounds(
            current_academic_year.start_date,
            current_academic_year.end_date,
        )
        dep_range_q = Q(actual_departure__gte=year_start, actual_departure__lt=year_end)
        ret_range_q = Q(actual_return__gte=year_start, actual_return__lt=year_end)
        profile = get_user_profile(request.user)
        if (
            profile
            and profile.role == StaffRole.GATE_OFFICER
            and not request.user.is_superuser
        ):
            gate_operations_are_personal = True
            officer_name = request.user.get_full_name() or request.user.username
            departure_actor = Q(departure_recorded_by_user=request.user) | Q(
                departure_recorded_by=officer_name
            )
            return_actor = Q(return_recorded_by_user=request.user) | Q(
                return_recorded_by=officer_name
            )
            dep_filter = departure_actor & dep_range_q
            ret_filter = return_actor & ret_range_q
        else:
            dep_filter = dep_range_q
            ret_filter = ret_range_q

        academic_year_movements = filter_queryset_by_student_campus(
            request.user,
            ExeatMovement.objects.filter(dep_filter | ret_filter),
            "exeat__student",
        )
        year_counts = academic_year_movements.aggregate(
            departures=Count("id", filter=dep_filter),
            returns=Count("id", filter=ret_filter),
        )
        academic_year_departures = year_counts["departures"] or 0
        academic_year_returns = year_counts["returns"] or 0

    if academic_year_departures or academic_year_returns:
        recent_movements = (
            academic_year_movements.filter(actual_departure__isnull=False)
            .select_related("exeat", "exeat__student", "exeat__student__house")
            .order_by("-updated_at")
        )
        if house_scope is not None:
            recent_movements = recent_movements.filter(
                exeat__student__house_id=house_scope.pk
            )
    else:
        recent_movements = []
    recent_movements_page, recent_movements_query = paginate_queryset(
        recent_movements, request, page_parameter="movement_page"
    )

    # Approved exeats awaiting departure
    awaiting_departures = (
        Exeat.objects.filter(
            status=Exeat.Status.APPROVED,
            movement__actual_departure__isnull=True,
            reconciliation__isnull=True,
        )
        .select_related("student", "student__house", "student__dormitory", "movement")
        .order_by("-expected_departure")
    )
    awaiting_departures = filter_queryset_by_student_campus(
        request.user, awaiting_departures, "student"
    )
    if house_scope is not None:
        awaiting_departures = awaiting_departures.filter(
            student__house_id=house_scope.pk
        )
    gate_departure_window_open = in_allowed_exeat_window(now)
    departure_cutoff = now + timezone.timedelta(
        minutes=gate_departure_grace_minutes()
    )
    ready_filter = Q(expected_departure__lte=departure_cutoff, expected_return__gt=now)
    if not gate_departure_window_open:
        ready_filter &= Q(is_emergency_override=True)
    awaiting_stats = awaiting_departures.aggregate(
        total=Count("id"),
        ready=Count("id", filter=ready_filter),
    )
    awaiting_departure_count = awaiting_stats["total"] or 0
    ready_for_exit_count = awaiting_stats["ready"] or 0
    awaiting_departures_page, awaiting_departures_query = paginate_queryset(
        awaiting_departures if awaiting_departure_count > 0 else [],
        request,
        page_parameter="awaiting_page",
    )

    context = {
        "user_house_scope": house_scope,
        "gate_station": gate_station,
        "active_duty": active_duty,
        "recent_scans": recent_scans,
        "active_out": active_out_page,
        "active_out_page": active_out_page,
        "active_out_query": active_out_query,
        "overdue_count": overdue_count,
        "currently_out_count": currently_out_count,
        "in_campus_count": in_campus_count,
        "total_boarders": total_boarders,
        "recent_movements": recent_movements_page,
        "recent_movements_page": recent_movements_page,
        "recent_movements_query": recent_movements_query,
        "awaiting_departures": awaiting_departures_page,
        "awaiting_departures_page": awaiting_departures_page,
        "awaiting_departure_count": awaiting_departure_count,
        "ready_for_exit_count": ready_for_exit_count,
        "awaiting_departures_query": awaiting_departures_query,
        "gate_departure_window_open": gate_departure_window_open,
        "gate_departure_window": exeat_window_label(),
        "current_time": now,
        "current_academic_year": current_academic_year,
        "academic_year_departures": academic_year_departures,
        "academic_year_returns": academic_year_returns,
        "gate_operations_are_personal": gate_operations_are_personal,
        "hide_global_search": True,
    }

    if request.htmx:
        return render(
            request, "core/operations/partials/gate_terminal_body.html", context
        )
    return render(request, "core/operations/gate.html", context)


@login_required
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_create_session_view(request):
    """Starts a new roll call for one authorized dormitory."""
    if request.method == "POST":
        dormitory_id = parse_uuid_parameter(
            request.POST.get("dormitory"), "dormitory"
        )
        if isinstance(dormitory_id, HttpResponse):
            return dormitory_id
        session_type = request.POST.get(
            "session_type", RollCallSession.SessionType.EVENING
        )
        notes = request.POST.get("notes", "").strip()
        dormitory = get_object_or_404(
            filter_queryset_by_roll_call_dormitory(
                request.user,
                Dormitory.objects.select_related("house"),
                "pk",
            ),
            pk=dormitory_id,
        )
        try:
            validate_roll_call_start_time(session_type)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("core:roll_call_sessions")
        house = dormitory.house

        # Determine conducting staff
        conducted_by = resolve_roll_call_conductor(request.user, house)

        try:
            session = create_roll_call_session(
                house=house,
                session_type=session_type,
                conducted_by=conducted_by,
                created_by=request.user,
                dormitory=dormitory,
                notes=notes,
            )
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("core:roll_call_sessions")

        if getattr(session, "reused_existing", False):
            messages.info(
                request,
                f"An in-progress roll call for {session.house.name} is already open; "
                "it has been reused instead of starting a duplicate.",
            )
        else:
            messages.success(
                request,
                f"Roll call started for {session.dormitory.name} "
                f"({session.house.name}): {session.total_students} boarders loaded.",
            )
        return redirect(f"{reverse('core:roll_call_sessions')}?session_id={session.id}")

    return redirect("core:roll_call_sessions")


@login_required
@require_POST
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_delete_session_view(request, session_pk):
    """Void an owned roll call, or any roll call as a system administrator."""
    profile = get_user_profile(request.user)
    is_admin = request.user.is_superuser or (
        profile is not None and profile.has_role(StaffRole.ADMIN)
    )
    sessions = RollCallSession.objects.all()
    if not is_admin:
        sessions = sessions.filter(
            Q(created_by=request.user)
            | Q(created_by__isnull=True, conducted_by__user=request.user)
        )
    sessions = filter_queryset_by_roll_call_dormitory(request.user, sessions)
    session = get_object_or_404(sessions, pk=session_pk)
    try:
        voided = void_roll_call_session(session, actor=request.user)
    except ValueError as error:
        messages.error(request, str(error))
        return redirect("core:roll_call_sessions")
    house_name = voided.house.name
    messages.success(
        request,
        f"Roll call for {house_name} was voided. "
        f"Its {voided.entries.count()} attendance records are retained for audit.",
    )
    return redirect("core:roll_call_sessions")


@login_required
@require_POST
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_notification_read_view(request, notification_pk):
    notification = get_object_or_404(
        RollCallNotification,
        pk=notification_pk,
        user=request.user,
        read_at__isnull=True,
    )
    notification.read_at = timezone.now()
    notification.save(update_fields=["read_at", "updated_at"])
    invalidate_header_context_cache(request.user, request=request)
    return redirect("core:roll_call_sessions")


@login_required
@require_POST
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_complete_session_view(request, session_pk):
    """Marks a roll call session as completed."""
    session = get_object_or_404(
        filter_queryset_by_roll_call_dormitory(
            request.user, RollCallSession.objects.all()
        ),
        pk=session_pk,
    )

    if session.status == RollCallSession.Status.COMPLETED:
        messages.info(request, "This roll call session has already been finalized.")
        return redirect(f"{reverse('core:roll_call_sessions')}?session_id={session.id}")

    try:
        complete_roll_call_session(session)
    except ValueError as error:
        messages.error(request, str(error))
        return redirect(f"{reverse('core:roll_call_sessions')}?session_id={session.id}")

    session.refresh_from_db()
    messages.success(
        request,
        f"Roll call session for {session.house.name} finalized: "
        f"{session.present_count} present, {session.absent_count} absent, "
        f"{session.on_exeat_count} on exeat, and {session.infirmary_count} in infirmary.",
    )
    return redirect(f"{reverse('core:roll_call_sessions')}?session_id={session.id}")


@login_required
@require_POST
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_mark_all_present_view(request, session_pk):
    """Bulk action marks the students not yet marked PRESENT."""
    session = get_object_or_404(
        filter_queryset_by_roll_call_dormitory(
            request.user, RollCallSession.objects.all()
        ),
        pk=session_pk,
    )

    if session.status == RollCallSession.Status.COMPLETED:
        messages.error(request, "Cannot modify a finalized roll call session.")
        return redirect(f"{reverse('core:roll_call_sessions')}?session_id={session.id}")
    try:
        count = mark_all_present(session)
    except ValueError as error:
        messages.error(request, str(error))
        return redirect(f"{reverse('core:roll_call_sessions')}?session_id={session.id}")
    messages.success(
        request,
        f"Marked {count} unmarked student(s) present. Absences, excused statuses and "
        "unresolved gate discrepancies were left unchanged.",
    )
    return redirect(f"{reverse('core:roll_call_sessions')}?session_id={session.id}")


@login_required
@require_POST
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_update_entry_view(request, entry_pk):
    """HTMX inline status update for an individual student attendance entry."""
    is_fetch_request = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
    )
    entry = get_object_or_404(
        filter_queryset_by_roll_call_dormitory(
            request.user,
            RollCallEntry.objects.select_related(
                "session", "student", "student__house", "student__dormitory"
            ).prefetch_related(
                Prefetch(
                    "absence_follow_ups",
                    queryset=RollCallAbsenceFollowUp.objects.filter(
                        status=RollCallAbsenceFollowUp.Status.PENDING
                    ).order_by("-created_at"),
                    to_attr="pending_absence_follow_ups",
                ),
                Prefetch(
                    "absence_follow_ups",
                    queryset=RollCallAbsenceFollowUp.objects.order_by("-created_at")[
                        :1
                    ],
                    to_attr="latest_absence_follow_ups",
                ),
            ),
            "session__dormitory_id",
        ),
        pk=entry_pk,
    )

    def render_update(toast_message=None, toast_level="success", status=200):
        entry.pending_absence_follow_ups = list(
            entry.absence_follow_ups.filter(
                status=RollCallAbsenceFollowUp.Status.PENDING
            ).order_by("-created_at")
        )
        entry.latest_absence_follow_ups = list(
            entry.absence_follow_ups.order_by("-created_at")[:1]
        )
        response = render(
            request,
            "core/operations/partials/roll_call_entry_update.html",
            {
                "entry": entry,
                "session": entry.session,
                "current_session": entry.session,
                "pending_absence_count": entry.session.entries.filter(
                    absence_follow_ups__status=RollCallAbsenceFollowUp.Status.PENDING
                )
                .distinct()
                .count(),
            },
            status=status,
        )
        if toast_message and request.htmx:
            response["HX-Trigger"] = json.dumps(
                {
                    "showToast": {
                        "message": toast_message,
                        "level": toast_level,
                    }
                }
            )
        return response

    if entry.session.status == RollCallSession.Status.COMPLETED:
        error_message = "Cannot modify an entry in a finalized session."
        if is_fetch_request:
            return JsonResponse({"error": error_message, "code": "conflict"}, status=409)
        if request.htmx:
            return render_update(error_message, "error", status=409)
        messages.error(request, error_message)
        return redirect(
            f"{reverse('core:roll_call_sessions')}?session_id={entry.session.id}"
        )

    new_status = request.POST.get("status")
    remarks = request.POST.get("remarks")
    if new_status not in RollCallEntry.Status.values:
        error_message = "Choose a valid roll-call status."
        if is_fetch_request:
            return JsonResponse({"error": error_message, "code": "invalid_status"}, status=400)
        if request.htmx:
            return render_update(error_message, "error", status=400)
        messages.error(request, error_message)
        return redirect(
            f"{reverse('core:roll_call_sessions')}?session_id={entry.session.id}"
        )

    try:
        previous_status = entry.status
        had_pending_follow_up = entry.absence_follow_ups.filter(
            status=RollCallAbsenceFollowUp.Status.PENDING
        ).exists()
        had_active_conduct_record = entry.disciplinary_records.filter(
            corrected_at__isnull=True
        ).exists()
        raw_mark_key = (request.META.get("HTTP_IDEMPOTENCY_KEY") or "").strip()
        entry, replayed = apply_roll_call_mark_with_idempotency(
            entry,
            new_status,
            remarks=remarks,
            updated_by=request.user,
            operation_key=raw_mark_key or None,
        )
    except ValueError as error:
        entry.refresh_from_db()
        if is_fetch_request:
            return JsonResponse(
                {"error": str(error), "code": "conflict"},
                status=409,
            )
        if request.htmx:
            return render_update(str(error), "error", status=409)
        messages.error(request, str(error))
        return redirect(
            f"{reverse('core:roll_call_sessions')}?session_id={entry.session.id}"
        )

    if replayed:
        if is_fetch_request:
            response = JsonResponse(
                {"ok": True, "replayed": True, "status": entry.status},
                status=200,
            )
            response["Idempotent-Replayed"] = "true"
            return response
        if request.htmx:
            response = render_update("This mark was already recorded.", "info")
        else:
            response = redirect(
                f"{reverse('core:roll_call_sessions')}?session_id={entry.session.id}"
            )
        response["Idempotent-Replayed"] = "true"
        return response

    toast_message = None
    toast_level = "success"
    if new_status == RollCallEntry.Status.ABSENT:
        if previous_status != RollCallEntry.Status.ABSENT:
            toast_message = (
                "Absence flagged for staff follow-up. It is not a conduct "
                "incident unless confirmed after review."
            )
        else:
            toast_message = "This absence is already recorded for follow-up."
        toast_level = "info"
    elif previous_status == RollCallEntry.Status.ABSENT and had_pending_follow_up:
        if new_status in (
            RollCallEntry.Status.ON_EXEAT,
            RollCallEntry.Status.INFIRMARY,
            RollCallEntry.Status.OFFICIAL_ACTIVITY,
        ):
            toast_message = (
                "Absence reviewed as an authorized exception and recorded for audit."
            )
        else:
            toast_message = (
                f"Attendance updated to {new_status}; the pending absence was "
                "retained as a reviewed roll-call correction."
            )
        toast_level = "info"
    elif previous_status == RollCallEntry.Status.ABSENT and had_active_conduct_record:
        toast_message = (
            f"Attendance updated to {new_status}; the confirmed conduct "
            "record was retained and marked corrected."
        )
        toast_level = "info"
    elif new_status in (
        RollCallEntry.Status.ON_EXEAT,
        RollCallEntry.Status.INFIRMARY,
        RollCallEntry.Status.OFFICIAL_ACTIVITY,
    ):
        toast_message = f"{new_status} status recorded."

    if toast_message and not request.htmx:
        messages.success(request, toast_message)
    if is_fetch_request:
        return JsonResponse(
            {"ok": True, "replayed": False, "status": entry.status},
            status=200,
        )
    if request.htmx:
        return render_update(toast_message, toast_level)
    return redirect(
        f"{reverse('core:roll_call_sessions')}?session_id={entry.session.id}"
    )


@login_required
@require_POST
@role_required(*ROLL_CALL_ROLES)
@tenant_feature_required("roll_call")
def roll_call_resolve_absence_follow_up_view(request, follow_up_pk):
    """Resolve a pending absence without treating it as misconduct by default."""
    follow_up = get_object_or_404(
        filter_queryset_by_roll_call_dormitory(
            request.user,
            RollCallAbsenceFollowUp.objects.select_related(
                "entry__session",
                "entry__student",
                "entry__session__house",
            ),
            "entry__session__dormitory_id",
        ),
        pk=follow_up_pk,
    )
    resolution = request.POST.get("resolution", "")
    resulting_status = request.POST.get("resulting_status", "")
    resolution_note = request.POST.get("resolution_note", "")
    try:
        resolve_absence_follow_up(
            follow_up,
            resolution,
            request.user,
            resolution_note,
            resulting_status,
            logged_by=getattr(request.user, "housemaster", None),
        )
    except ValueError as error:
        if request.htmx:
            entry = follow_up.entry
            entry.pending_absence_follow_ups = [follow_up]
            entry.latest_absence_follow_ups = [follow_up]
            response = render(
                request,
                "core/operations/partials/roll_call_entry_update.html",
                {
                    "entry": entry,
                    "session": entry.session,
                    "current_session": entry.session,
                    "pending_absence_count": entry.session.entries.filter(
                        absence_follow_ups__status=RollCallAbsenceFollowUp.Status.PENDING
                    )
                    .distinct()
                    .count(),
                },
            )
            response["HX-Trigger"] = json.dumps(
                {"showToast": {"message": str(error), "level": "error"}}
            )
            response.status_code = 409
            return response
        messages.error(request, str(error))
        return redirect(
            f"{reverse('core:roll_call_sessions')}?session_id={follow_up.entry.session_id}"
        )

    if resolution == RollCallAbsenceFollowUp.Status.CONFIRMED:
        message = (
            f"Unexcused absence confirmed for {follow_up.entry.student.full_name}; "
            "a conduct incident was recorded."
        )
    elif resolution == RollCallAbsenceFollowUp.Status.EXCUSED:
        message = "Absence marked authorized; no conduct incident was created."
    else:
        message = (
            "Roll-call entry corrected; the review decision was retained for audit."
        )

    if request.htmx:
        entry = follow_up.entry
        entry.refresh_from_db()
        entry.pending_absence_follow_ups = list(
            entry.absence_follow_ups.filter(
                status=RollCallAbsenceFollowUp.Status.PENDING
            ).order_by("-created_at")
        )
        entry.latest_absence_follow_ups = list(
            entry.absence_follow_ups.order_by("-created_at")[:1]
        )
        response = render(
            request,
            "core/operations/partials/roll_call_entry_update.html",
            {
                "entry": entry,
                "session": entry.session,
                "current_session": entry.session,
                "pending_absence_count": entry.session.entries.filter(
                    absence_follow_ups__status=RollCallAbsenceFollowUp.Status.PENDING
                )
                .distinct()
                .count(),
            },
        )
        response["HX-Trigger"] = json.dumps(
            {
                "showToast": {
                    "message": message,
                    "level": (
                        "success"
                        if resolution == RollCallAbsenceFollowUp.Status.CONFIRMED
                        else "info"
                    ),
                }
            }
        )
        return response

    messages.success(request, message)
    return redirect(
        f"{reverse('core:roll_call_sessions')}?session_id={follow_up.entry.session_id}"
    )


@login_required
@role_required(*GATE_ROLES)
@require_POST
@tenant_feature_required("exeat_gate")
def gate_terminal_action_view(request, exeat_pk, action):
    """
    Rapid Gate Security terminal action to record departures and returns.
    Enforces can_log_gate_check authorization.
    """
    if not can_log_gate_check(request.user):
        messages.error(
            request,
            "Permission denied: Only authorized Gate Officers and administrators "
            "can log gate movements. If gate-duty enforcement is enabled, your "
            "account needs a current shift assignment.",
        )
        return redirect("core:gate_security")

    get_gate_house_scope(request.user)
    exeat = get_object_or_404(
        filter_queryset_by_student_campus(
            request.user,
            Exeat.objects.select_related("student", "movement"),
            "student",
        ),
        pk=exeat_pk,
    )
    officer_name = request.user.get_full_name() or request.user.username
    now = timezone.now()

    if action == "departure":
        departure_available_at = gate_departure_available_at(exeat)
        if exeat.status != Exeat.Status.APPROVED:
            messages.error(
                request, "Only approved exeats can have gate departure logged."
            )
        elif ExeatReconciliation.objects.filter(exeat=exeat).exists():
            messages.error(request, "This pass has already been reconciled.")
        elif now < departure_available_at:
            messages.error(
                request,
                f"Gate departure for {exeat.exeat_number} is available at "
                f"{timezone.localtime(departure_available_at).strftime('%d %b %Y, %H:%M')}. "
                "Reschedule the pass through the exeat workflow if an earlier "
                "departure has been authorized.",
            )
        elif not exeat.is_emergency_override and not in_allowed_exeat_window(now):
            messages.error(request, gate_night_window_message())
        else:
            try:
                _, recorded, reconciled_count = record_gate_departure(
                    exeat,
                    actor=request.user,
                    recorded_by=officer_name,
                    at=now,
                    reconcile_roll_calls=True,
                    handover=_posted_handover(request, exeat.student),
                    require_handover=True,
                )
            except HandoverRequired as error:
                messages.info(request, str(error))
                return _gate_card_redirect(exeat)
            except ValidationError as error:
                messages.error(request, error.messages[0])
                return _gate_card_redirect(exeat)
            except ValueError as error:
                messages.error(request, str(error))
            else:
                if not recorded:
                    messages.error(request, "Gate departure is already recorded.")
                else:
                    enqueue_exeat_event_sms(exeat, SMSDelivery.EventType.DEPARTURE)
                    message = (
                        f"Gate EXIT logged for {exeat.student.full_name} "
                        f"({exeat.exeat_number})."
                    )
                    if reconciled_count:
                        message += (
                            f" {reconciled_count} unmarked roll-call entry/entries "
                            "were automatically marked On Exeat."
                        )
                    messages.success(request, message)
    elif action == "return":
        if exeat.status != Exeat.Status.APPROVED:
            messages.error(request, "Only approved exeats can have gate return logged.")
        elif ExeatReconciliation.objects.filter(
            exeat=exeat, outcome=ExeatReconciliation.Outcome.UNUSED
        ).exists():
            messages.error(request, "Cannot log gate return for a pass declared unused.")
        else:
            try:
                movement_record, recorded = record_gate_return(
                    exeat,
                    actor=request.user,
                    recorded_by=officer_name,
                    at=now,
                )
            except ValueError as error:
                messages.error(request, str(error))
            else:
                if movement_record is None:
                    messages.error(
                        request, "Cannot record a return without a confirmed departure."
                    )
                elif not recorded:
                    messages.error(request, "Gate return is already recorded.")
                else:
                    source = (
                        "gate reconciliation"
                        if isinstance(movement_record, ExeatReconciliation)
                        else "gate movement"
                    )
                    open_late_return_incident(
                        exeat,
                        actual_return=now,
                        source=source,
                    )
                    enqueue_exeat_event_sms(exeat, SMSDelivery.EventType.RETURN)
                    messages.success(
                        request,
                        f"Gate RETURN recorded for {exeat.student.full_name} ({exeat.exeat_number}).",
                    )

        invalidate_header_context_cache(request.user, request=request)

    referer = request.META.get("HTTP_REFERER")
    if referer and url_has_allowed_host_and_scheme(
        referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(referer)
    return redirect("core:gate_security")


def _posted_handover(request, student):
    """Who the officer said is collecting, or None when nothing was chosen."""
    choice = request.POST.get("handover", "")
    if not choice:
        return None
    return resolve_handover(
        student,
        choice,
        name=request.POST.get("collector_name", ""),
        phone=request.POST.get("collector_phone", ""),
        note=request.POST.get("handover_note", ""),
    )


def _gate_card_redirect(exeat):
    """The gate page opened on one pass, where the collector is chosen."""
    query = urlencode({"q": exeat.exeat_number})
    return redirect(f"{reverse('core:gate_security')}?{query}")


def _gate_lookup_sort_key(exeat, now):
    """Rank matching passes by immediate gate relevance.

    A student who is already out is always shown first. A pass inside its
    scheduled window comes next, followed by the soonest upcoming pass and then
    the most recently expired pass. This only orders the disambiguation list;
    it never chooses a pass for the officer.
    """
    movement = getattr(exeat, "movement", None)
    if movement and movement.actual_departure and not movement.actual_return:
        return (0, -movement.actual_departure.timestamp())
    available_at = gate_departure_available_at(exeat)
    if available_at <= now <= exeat.expected_return:
        return (1, exeat.expected_return.timestamp())
    if now < available_at:
        return (2, available_at.timestamp())
    return (3, -exeat.expected_return.timestamp())


@login_required
@role_required(*GATE_ROLES)
@tenant_feature_required("exeat_gate")
def gate_verify_pass_view(request):
    """
    Real-time lookup for Gate Officers scanning or typing student passes.

    An exact pass number is honoured so staff can see why a pending, rejected,
    or cancelled pass cannot be used. Broader admission/index/partial searches
    only return approved passes that have not already been returned, and show a
    disambiguation list when more than one pass matches.

    Tracks every scan in GateScanLog. If a student pass is scanned a second time
    after departure or return (or when no active pass is open), reveals the
    student's last exeat status.
    """
    q = request.GET.get("q", "").strip()
    exeat = None
    matches = []
    student = None
    is_last_exeat_reveal = False
    is_repeat_scan = False
    query_too_short = bool(q) and len(q) < 2
    active_duty = active_gate_assignment(request.user)
    station = active_duty.gate_name if active_duty else "Main Gate (School Compound)"

    from core.models import GateScanLog

    if q and not query_too_short:
        get_gate_house_scope(request.user)
        queryset = Exeat.objects.select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__programme",
            "student__class_group",
            "student__guardian",
            "movement",
        )
        queryset = filter_queryset_by_student_campus(request.user, queryset, "student")
        # Another campus's student must look the same as an unknown one.
        scoped_students = filter_queryset_by_student_campus(
            request.user, Student.objects.all()
        )
        exact_match = queryset.filter(exeat_number__iexact=q).first()
        if exact_match is not None:
            exeat = exact_match
            student = exeat.student
            movement = getattr(exeat, "movement", None)

            if movement and movement.actual_return:
                scan_result = GateScanLog.ScanResult.RETURNED
                is_repeat_scan = True
            elif movement and movement.actual_departure:
                scan_result = GateScanLog.ScanResult.CURRENTLY_OUT
                is_repeat_scan = True
            elif exeat.status == Exeat.Status.APPROVED:
                scan_result = GateScanLog.ScanResult.APPROVED_AWAITING_EXIT
            else:
                scan_result = GateScanLog.ScanResult.INVALID_OR_NOT_FOUND

            log_gate_scan(
                raw_query=q,
                officer=request.user,
                student=student,
                exeat=exeat,
                scan_result=scan_result,
                gate_station=station,
            )
        else:
            now = timezone.now()
            token_candidates = []
            parsed_uuid = None
            target_student = None
            for part in q.replace("/", " ").replace("?", " ").replace("=", " ").split():
                try:
                    parsed_uuid = uuid.UUID(part)
                    break
                except ValueError:
                    pass
            if parsed_uuid:
                target_student = scoped_students.filter(
                    public_token=parsed_uuid
                ).first()
                if target_student:
                    token_candidates = list(
                        queryset.filter(
                            student=target_student,
                            status=Exeat.Status.APPROVED,
                        ).exclude(movement__actual_return__isnull=False)
                    )

            candidates = token_candidates or list(
                queryset.filter(
                    Q(student__admission_no__iexact=q)
                    | Q(student__index_number__iexact=q)
                    | Q(exeat_number__icontains=q),
                    status=Exeat.Status.APPROVED,
                ).exclude(movement__actual_return__isnull=False)
            )
            candidates.sort(key=lambda candidate: _gate_lookup_sort_key(candidate, now))

            if len(candidates) == 1:
                exeat = candidates[0]
                student = exeat.student
                movement = getattr(exeat, "movement", None)
                if movement and movement.actual_departure:
                    scan_result = GateScanLog.ScanResult.CURRENTLY_OUT
                    is_repeat_scan = True
                else:
                    scan_result = GateScanLog.ScanResult.APPROVED_AWAITING_EXIT

                log_gate_scan(
                    raw_query=q,
                    officer=request.user,
                    student=student,
                    exeat=exeat,
                    scan_result=scan_result,
                    gate_station=station,
                )
            elif len(candidates) > 1:
                matches = candidates
                student = candidates[0].student if candidates else None
                log_gate_scan(
                    raw_query=q,
                    officer=request.user,
                    student=student,
                    scan_result=GateScanLog.ScanResult.MULTIPLE_MATCHES,
                    gate_station=station,
                )
            else:
                # No open approved pass found. Check if the query resolves to a student!
                if not target_student:
                    target_student = scoped_students.filter(
                        Q(admission_no__iexact=q) | Q(index_number__iexact=q)
                    ).first()

                if target_student:
                    student = target_student
                    last_exeat = get_student_last_exeat_summary(target_student)
                    if last_exeat:
                        exeat = last_exeat
                        is_last_exeat_reveal = True
                        is_repeat_scan = True
                        last_movement = getattr(last_exeat, "movement", None)
                        if last_movement and last_movement.actual_return:
                            scan_result = GateScanLog.ScanResult.RETURNED
                        elif last_movement and last_movement.actual_departure:
                            scan_result = GateScanLog.ScanResult.CURRENTLY_OUT
                        else:
                            scan_result = GateScanLog.ScanResult.INVALID_OR_NOT_FOUND

                        log_gate_scan(
                            raw_query=q,
                            officer=request.user,
                            student=target_student,
                            exeat=last_exeat,
                            scan_result=scan_result,
                            gate_station=station,
                        )
                    else:
                        log_gate_scan(
                            raw_query=q,
                            officer=request.user,
                            student=target_student,
                            scan_result=GateScanLog.ScanResult.INVALID_OR_NOT_FOUND,
                            gate_station=station,
                        )
                else:
                    log_gate_scan(
                        raw_query=q,
                        officer=request.user,
                        scan_result=GateScanLog.ScanResult.INVALID_OR_NOT_FOUND,
                        gate_station=station,
                    )

    collectors, blocked_people = (
        handover_options(exeat.student) if exeat else ([], [])
    )

    return render(
        request,
        "core/operations/partials/gate_verification_card.html",
        {
            "collectors": collectors,
            "blocked_people": blocked_people,
            "exeat": exeat,
            "matches": matches,
            "student": student,
            "is_last_exeat_reveal": is_last_exeat_reveal,
            "is_repeat_scan": is_repeat_scan,
            "query": q,
            "query_too_short": query_too_short,
            "current_time": timezone.now(),
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*GATE_ROLES)
def gate_find_student_view(request):
    """
    Dedicated read-only student directory search for Gate Officers.
    Provides basic school info (full name, house, dormitory, class, programme,
    housemaster/mistress name and contact). Strictly prohibits requesting,
    approving, or rejecting exeats, or creating conduct incidents.
    """
    query = request.GET.get("q", "").strip()
    students_with_status = []

    if len(query) >= 2:
        students_qs = (
            filter_queryset_by_student_campus(
                request.user,
                Student.objects.exclude(status__in=Student.INACTIVE_STATUSES),
            )
            .select_related(
                "house",
                "dormitory",
                "class_group",
                "programme",
                "guardian",
            )
            .prefetch_related("house__housemasters")
            .filter(
                Q(full_name__icontains=query)
                | Q(admission_no__icontains=query)
                | Q(index_number__icontains=query)
            )[:20]
        )

        student_ids = [s.pk for s in students_qs]
        currently_out_ids = set(
            ExeatMovement.objects.filter(
                exeat__student_id__in=student_ids,
                actual_departure__isnull=False,
                actual_return__isnull=True,
            ).values_list("exeat__student_id", flat=True)
        )

        for s in students_qs:
            hm = s.house.housemasters.first() if s.house else None
            is_out = s.pk in currently_out_ids
            status_label = (
                "Currently Out (On Exeat)"
                if is_out
                else (
                    "Boarder (On Campus)"
                    if s.residency == Student.ResidencyStatus.BOARDING
                    else "Day Student"
                )
            )
            students_with_status.append(
                {
                    "student": s,
                    "housemaster": hm,
                    "is_currently_out": is_out,
                    "status_label": status_label,
                }
            )

    context = {
        "query": query,
        "students": students_with_status,
        "collection_rows": collection_rows(
            item["student"] for item in students_with_status
        ),
        "query_too_short": bool(query) and len(query) < 2,
        "hide_global_search": True,
    }
    if request.htmx:
        response = render(
            request, "core/students/partials/collection_list.html", context
        )
        response.write(
            render_to_string(
                "core/operations/partials/gate_student_search_results.html",
                context,
                request,
            )
        )
        return response
    return render(request, "core/operations/gate_find_student.html", context)


# -----------------------------------------------------------------------------
# REPORTS & STATS
# -----------------------------------------------------------------------------
@login_required
@role_required(*REPORT_ROLES)
def reports_dashboard_view(request):
    """Show scoped summary metrics and a selectable detailed operational report."""
    context = _reports_context(request)
    if request.htmx:
        return render(request, "core/reports/partials/report_results.html", context)
    return render(request, "core/reports/dashboard.html", context)


@login_required
@role_required(*REPORT_ROLES)
def reports_print_view(request):
    """Render only the authorized detailed report for browser printing or PDF."""
    context = _reports_context(request, paginate=False)
    if not context["report_filters_valid"]:
        return HttpResponseBadRequest(
            "Invalid report filters. Return to Reports & Stats and correct the selected values."
        )
    return render(request, "core/reports/print.html", context)


def _reports_context(request, paginate=True):
    from core.services.reports import get_detailed_report

    house_scope = get_house_scope(request.user)
    campus_scope = get_campus_scope(request.user)
    filter_data = request.GET.copy()
    filter_data.pop("print", None)
    if not filter_data.get("report"):
        filter_data["report"] = default_report_type()
    selected_report_type = filter_data["report"]
    if not can_access_report_type(request.user, selected_report_type):
        raise PermissionDenied("This report is not available to your staff role.")
    report_filters = ReportFilterForm(
        filter_data,
        user=request.user,
        disabled_fields=(
            ()
            if report_uses_period_filters(selected_report_type)
            else ("date_from", "date_to", "term")
        ),
    )
    report_filters_valid = report_filters.is_valid()
    cleaned_data = report_filters.cleaned_data
    report_type = cleaned_data.get("report") or default_report_type()
    term = cleaned_data.get("term")
    date_from = cleaned_data.get("date_from")
    date_to = cleaned_data.get("date_to")
    allowed_scopes = allowed_report_student_scopes(request.user)
    student_scope = cleaned_data.get("student_scope") or allowed_scopes[0]
    if report_type not in REPORTS_WITH_STUDENT_SCOPE:
        student_scope = allowed_scopes[0] if len(allowed_scopes) == 1 else "all"
    if report_filters_valid:
        report = get_detailed_report(
            report_type=report_type,
            house_id=house_scope.pk if house_scope is not None else None,
            date_from=date_from,
            date_to=date_to,
            term_id=term.pk if term else None,
            student_scope=student_scope,
            campus_id=campus_scope.pk if campus_scope is not None else None,
        )
    else:
        report = {
            "title": "Correct filters to view this report",
            "headers": ("Status",),
            "rows": (("The selected report filters are invalid.",),),
            "point_in_time": False,
        }
    report["record_count"] = len(report["rows"])
    if paginate:
        report = paginate_report(report, request)
    if "attention" in report:
        report["visible_attention"] = [
            item for item in report["attention"]
            if not item.get("label", "").lower().startswith("awaiting")
        ]
    all_report_categories = (
        {
            "id": "housing",
            "name": "Housing & Beds",
            "reports": (
                ("housing", "Boarding occupancy & placement"),
                ("placement_exceptions", "Placement exception queue"),
                ("room_register", "Room bed-allocation register"),
            ),
        },
        {
            "id": "attendance",
            "name": "Roll Call & Attendance",
            "reports": (
                ("attendance", "Roll-call attendance & follow-up"),
                ("attendance_league", "House attendance league"),
                ("gate_conflicts", "Gate / roll-call conflicts"),
            ),
        },
        {
            "id": "exeats",
            "name": "Exeats & Movement",
            "reports": (
                ("exeats", "Exeat & gate compliance"),
                ("overdue_register", "Overdue & late-return register"),
                ("approval_turnaround", "Exeat approval turnaround"),
                ("exeat_analytics", "Exeat type & destination analytics"),
                ("movement_concerns", "Movement concern reports"),
            ),
        },
        {
            "id": "conduct",
            "name": "Conduct & Welfare",
            "reports": (
                ("discipline", "Disciplinary trends"),
                ("conduct_normalized", "Conduct normalized by house size"),
                ("intervention_effectiveness", "Intervention effectiveness"),
                ("welfare_infirmary", "Welfare & infirmary referrals"),
            ),
        },
        {
            "id": "hygiene",
            "name": "Staff & System Hygiene",
            "reports": (
                ("staff_activity", "Staff activity & workload"),
                ("data_completeness", "Data completeness / register hygiene"),
            ),
        },
    )
    REPORT_CATEGORIES = tuple(
        {
            "id": category["id"],
            "name": category["name"],
            "reports": tuple(
                report
                for report in category["reports"]
                if can_access_report_type(request.user, report[0])
            ),
        }
        for category in all_report_categories
        if any(
            can_access_report_type(request.user, report[0])
            for report in category["reports"]
        )
    )

    current_category_id = next(
        (cat["id"] for cat in REPORT_CATEGORIES if any(r[0] == report_type for r in cat["reports"])),
        "housing",
    )

    if not paginate or request.htmx:
        metrics = {"current_term": None, "active_terms": [], "total_boarders": 0}
    else:
        active_terms = active_academic_terms()
        total_boarders = 0
        if not report.get("point_in_time"):
            boarders_qs = Student.objects.filter(
                residency=Student.ResidencyStatus.BOARDING,
            ).exclude(status__in=Student.INACTIVE_STATUSES)
            if house_scope is not None:
                boarders_qs = boarders_qs.filter(house_id=house_scope.pk)
            boarders_qs = filter_queryset_by_campus(
                request.user,
                boarders_qs,
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            )
            total_boarders = boarders_qs.count()
        metrics = {
            "current_term": next(iter(active_terms), None),
            "active_terms": active_terms,
            "active_terms_label": describe_terms(active_terms),
            "total_boarders": total_boarders,
        }

    return {
        "report_categories": REPORT_CATEGORIES,
        "total_available_reports": sum(len(cat["reports"]) for cat in REPORT_CATEGORIES),
        "current_category_id": current_category_id,
        "metrics": metrics,
        "user_house_scope": house_scope,
        "report": report,
        "report_filters": report_filters,
        "report_filter_fields": (
            ("report", "date_from", "date_to", "term", "student_scope")
            if report_type in REPORTS_WITH_STUDENT_SCOPE
            and feature_fits_school_level("boarding_management")
            else ("report", "date_from", "date_to", "term")
        ),
        "report_filters_valid": report_filters_valid,
        "report_type": report_type,
        "selected_date_from": date_from,
        "selected_date_to": date_to,
        "selected_term": term,
        "selected_student_scope": student_scope,
        "student_scope_choices": StudentScopeFilterForm(user=request.user).fields[
            "student_scope"
        ].choices,
        "is_boarding_only_viewer": allowed_scopes == ("boarding",),
        "report_generated_at": timezone.localtime(),
        "print_query": strip_pagination_params(request),
        "active_tab": "reports",
        "school_configuration": SchoolConfiguration.get_solo(),
    }


@login_required
@role_required(*REPORT_ROLES)
def report_export_view(request):
    """Export any authorized detailed report as CSV, XLSX, or PDF (F-25/F-30)."""
    from core.services.report_export import export_report_response
    from core.services.reports import get_detailed_report

    house_scope = get_house_scope(request.user)
    campus_scope = get_campus_scope(request.user)
    filter_data = request.GET.copy()
    filter_data.pop("format", None)
    filter_data.pop("print", None)
    _drop_pagination_params(filter_data)
    if not filter_data.get("report"):
        filter_data["report"] = default_report_type()
    if not can_access_report_type(request.user, filter_data["report"]):
        raise PermissionDenied("This report is not available to your staff role.")
    report_filters = ReportFilterForm(filter_data, user=request.user)
    if not report_filters.is_valid():
        return HttpResponseBadRequest(
            "Invalid report filters. Return to Reports & Stats and correct the "
            "selected values."
        )
    cleaned_data = report_filters.cleaned_data
    term = cleaned_data.get("term")
    report_type = cleaned_data.get("report") or default_report_type()
    allowed_scopes = allowed_report_student_scopes(request.user)
    student_scope = cleaned_data.get("student_scope") or allowed_scopes[0]
    if report_type not in REPORTS_WITH_STUDENT_SCOPE:
        student_scope = allowed_scopes[0] if len(allowed_scopes) == 1 else "all"
    report = get_detailed_report(
        report_type=report_type,
        house_id=house_scope.pk if house_scope is not None else None,
        date_from=cleaned_data.get("date_from"),
        date_to=cleaned_data.get("date_to"),
        term_id=term.pk if term else None,
        student_scope=student_scope,
        campus_id=campus_scope.pk if campus_scope is not None else None,
    )
    report["record_count"] = len(report["rows"])
    try:
        return export_report_response(
            report,
            file_format=request.GET.get("format", "csv"),
            actor=request.user,
            filters={
                "report": report_type,
                "scope": house_scope.name if house_scope else "School-wide",
                "campus": campus_scope.name if campus_scope else "All campuses",
                "student_group": student_scope,
                "academic_term": str(term) if term else "All terms",
                "date_from": cleaned_data.get("date_from"),
                "date_to": cleaned_data.get("date_to"),
            },
            purpose=request.GET.get("purpose", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))


@login_required
@role_required(*REPORT_ROLES)
@tenant_feature_required("insights_reporting")
def scheduled_report_emails_view(request):
    """Manage report subscriptions delivered only to the current staff account."""
    form = ScheduledReportEmailForm(
        request.POST if request.method == "POST" else None, user=request.user
    )
    if request.method == "POST":
        action = request.POST.get("action", "subscribe")
        if action == "deactivate":
            raw_subscription_id = request.POST.get("subscription_id")
            try:
                subscription_id = int(raw_subscription_id)
            except (TypeError, ValueError):
                return HttpResponseBadRequest("Invalid subscription ID.")
            subscription = get_object_or_404(
                ScheduledReportEmail,
                pk=subscription_id,
                user=request.user,
            )
            subscription.is_active = False
            subscription.save(update_fields=("is_active", "updated_at"))
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.ADMIN_EDIT,
                summary="Scheduled report email subscription deactivated.",
                target_type="ScheduledReportEmail",
                target_id=subscription.pk,
                metadata={"report": subscription.report_type},
            )
            messages.success(request, "Scheduled report email deactivated.")
            return redirect("core:scheduled_report_emails")

        if not request.user.email:
            form.add_error(None, "Add an email address to your staff account first.")
        elif form.is_valid():
            cleaned = form.cleaned_data
            weekday = int(cleaned["weekday"])
            next_run_at = next_report_run(
                cleaned["frequency"],
                cleaned["send_at"],
                weekday,
            )
            subscription, created = ScheduledReportEmail.objects.get_or_create(
                user=request.user,
                report_type=cleaned["report_type"],
                frequency=cleaned["frequency"],
                defaults={
                    "weekday": weekday,
                    "send_at": cleaned["send_at"],
                    "file_format": cleaned["file_format"],
                    "next_run_at": next_run_at,
                },
            )
            if not created:
                subscription.weekday = weekday
                subscription.send_at = cleaned["send_at"]
                subscription.file_format = cleaned["file_format"]
                subscription.next_run_at = next_run_at
                subscription.last_error = ""
                subscription.is_active = True
                subscription.save(
                    update_fields=(
                        "weekday",
                        "send_at",
                        "file_format",
                        "next_run_at",
                        "last_error",
                        "is_active",
                        "updated_at",
                    )
                )
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.ADMIN_EDIT,
                summary=(
                    "Scheduled report email subscription created."
                    if created
                    else "Scheduled report email subscription updated."
                ),
                target_type="ScheduledReportEmail",
                target_id=subscription.pk,
                metadata={
                    "report": subscription.report_type,
                    "frequency": subscription.frequency,
                    "format": subscription.file_format,
                },
            )
            messages.success(
                request,
                "Report subscription saved. Delivery is sent only to your staff email.",
            )
            return redirect("core:scheduled_report_emails")

    context = {
        "form": form,
        "subscriptions": ScheduledReportEmail.objects.filter(user=request.user),
        "user_email": request.user.email,
        "active_tab": "reports",
        "school_configuration": SchoolConfiguration.get_solo(),
    }
    return render(request, "core/reports/scheduled_emails.html", context)


# The KPI "Academic term" choice that totals every active term.
ALL_ACTIVE_TERMS = "active"


def _kpi_report_filters(request, filter_data):
    """Return the KPI filter form and the terms it covers (none means all time).

    With no filters the pack covers whatever is active: the current term, or all
    of them when levels follow different calendars.
    """
    active_terms = active_academic_terms()
    use_active = not filter_data or filter_data.get("term") == ALL_ACTIVE_TERMS
    if use_active:
        filter_data["term"] = (
            str(active_terms[0].pk) if len(active_terms) == 1 else ""
        )
    report_filters = ReportFilterForm(filter_data, user=request.user)
    term = report_filters.cleaned_data.get("term") if report_filters.is_valid() else None
    terms = [term] if term else []
    if len(active_terms) > 1:
        term_field = report_filters.fields["term"]
        term_field.choices = [
            (ALL_ACTIVE_TERMS, "All active terms"),
            *term_field.choices,
        ]
        if use_active:
            terms = active_terms
            # The form validates real terms only, so show the choice afterwards.
            filter_data["term"] = ALL_ACTIVE_TERMS
    return report_filters, terms


@login_required
@role_required(*REPORT_ROLES)
@tenant_feature_required("insights_reporting")
def boarding_kpi_view(request):
    """Show a scoped boarding KPI pack for the selected term or date range."""
    if not can_access_report_type(request.user, "boarding_kpi"):
        raise PermissionDenied("This report is not available to your staff role.")

    from core.services.reports import get_boarding_kpi_pack

    house_scope = get_house_scope(request.user)
    campus_scope = get_campus_scope(request.user)
    filter_data = request.GET.copy()
    filter_data.pop("print", None)
    _drop_pagination_params(filter_data)
    report_filters, terms = _kpi_report_filters(request, filter_data)
    report_filters_valid = report_filters.is_valid()
    cleaned_data = report_filters.cleaned_data
    report = (
        get_boarding_kpi_pack(
            house_id=house_scope.pk if house_scope is not None else None,
            terms=terms,
            date_from=cleaned_data.get("date_from"),
            date_to=cleaned_data.get("date_to"),
            campus_id=campus_scope.pk if campus_scope is not None else None,
        )
        if report_filters_valid
        else {
            "title": "Boarding Termly KPI Pack",
            "kpi_tiles": (),
            "sections": (),
            "highlights": (),
        }
    )
    if request.GET.get("print") != "1":
        report = paginate_report(report, request)
    context = {
        "report": report,
        "report_filters": report_filters,
        "report_filter_fields": ("term", "date_from", "date_to"),
        "report_filters_valid": report_filters_valid,
        "user_house_scope": house_scope,
        "selected_term": describe_terms(terms),
        "selected_date_from": (
            cleaned_data.get("date_from") if report_filters_valid else None
        ),
        "selected_date_to": (
            cleaned_data.get("date_to") if report_filters_valid else None
        ),
        "report_filter_query": filter_data.urlencode(),
        "print_query": strip_pagination_params(request),
        "report_generated_at": timezone.localtime(),
        "active_tab": "reports",
        "school_configuration": SchoolConfiguration.get_solo(),
    }
    template = (
        "core/reports/boarding_kpi_print.html"
        if request.GET.get("print") == "1"
        else "core/reports/boarding_kpi.html"
    )
    if request.htmx and request.GET.get("print") != "1":
        return render(
            request, "core/reports/partials/boarding_kpi_results.html", context
        )
    return render(request, template, context)


@login_required
@role_required(*REPORT_ROLES)
@tenant_feature_required("insights_reporting")
def boarding_kpi_export_view(request):
    """Export the filtered boarding KPI pack as CSV, XLSX, or PDF."""
    if not can_access_report_type(request.user, "boarding_kpi"):
        raise PermissionDenied("This report is not available to your staff role.")

    from core.services.reports import get_boarding_kpi_pack

    house_scope = get_house_scope(request.user)
    campus_scope = get_campus_scope(request.user)
    filter_data = request.GET.copy()
    # These are not filters; left in, they would skip the default term.
    for parameter in ("print", "format", "purpose"):
        filter_data.pop(parameter, None)
    _drop_pagination_params(filter_data)
    report_filters, terms = _kpi_report_filters(request, filter_data)
    if not report_filters.is_valid():
        return HttpResponseBadRequest("Invalid KPI report filters.")

    cleaned_data = report_filters.cleaned_data
    report = get_boarding_kpi_pack(
        house_id=house_scope.pk if house_scope is not None else None,
        terms=terms,
        date_from=cleaned_data.get("date_from"),
        date_to=cleaned_data.get("date_to"),
        campus_id=campus_scope.pk if campus_scope is not None else None,
    )

    from core.services.report_export import export_report_response

    report["title"] = "Boarding Termly KPI Pack"
    try:
        return export_report_response(
            report,
            file_format=request.GET.get("format", "csv"),
            actor=request.user,
            filters={
                "report": "boarding_kpi",
                "scope": house_scope.name if house_scope else "School-wide",
                "campus": campus_scope.name if campus_scope else "All campuses",
                "academic_term": describe_terms(terms) or "All terms",
                "date_from": cleaned_data.get("date_from"),
                "date_to": cleaned_data.get("date_to"),
            },
            purpose=request.GET.get("purpose", ""),
        )
    except ValueError as error:
        return HttpResponseBadRequest(str(error))


@login_required
@role_required(*REPORT_ROLES)
@tenant_feature_required("insights_reporting")
def boarding_demographics_view(request):
    """Show boarding population distributions for the user's authorized scope."""
    if not can_access_report_type(request.user, "demographics"):
        raise PermissionDenied("This report is not available to your staff role.")

    from core.services.reports import get_boarding_demographics

    house_scope = get_house_scope(request.user)
    campus_scope = get_campus_scope(request.user)
    student_scope_form = StudentScopeFilterForm(request.GET, user=request.user)
    if not student_scope_form.is_valid():
        return HttpResponseBadRequest("Choose all students, boarding students, or day students.")
    allowed_scopes = allowed_report_student_scopes(request.user)
    student_scope = student_scope_form.cleaned_data.get("student_scope") or allowed_scopes[0]
    report = get_boarding_demographics(
        house_id=house_scope.pk if house_scope is not None else None,
        student_scope=student_scope,
        campus_id=campus_scope.pk if campus_scope is not None else None,
    )
    report = paginate_report(report, request)
    context = {
        "report": report,
        "user_house_scope": house_scope,
        "report_generated_at": timezone.localtime(),
        "student_scope": student_scope,
        "student_scope_form": student_scope_form,
        "active_tab": "reports",
        "school_configuration": SchoolConfiguration.get_solo(),
    }
    template = (
        "core/reports/boarding_demographics_print.html"
        if request.GET.get("print") == "1"
        else "core/reports/boarding_demographics.html"
    )
    if request.htmx and request.GET.get("print") != "1":
        return render(
            request, "core/reports/partials/boarding_demographics_results.html", context
        )
    return render(request, template, context)


@login_required
@role_required(*ADMIN_ROLES)
@tenant_feature_required("insights_reporting")
def sms_usage_view(request):
    """Show filtered SMS delivery health and the tenant-wide monthly quota."""
    from core.models import StaffNotification
    from core.services.reports import get_sms_usage_summary
    from tenancy.entitlements import quota_limit, sms_monthly_usage

    alert_key = request.GET.get("alert", "")
    if alert_key.startswith("delivery-"):
        try:
            delivery_pk = uuid.UUID(alert_key.removeprefix("delivery-"))
        except ValueError as error:
            raise Http404("SMS delivery alert not found.") from error
        delivery = _get_sms_delivery_for_user(request.user, delivery_pk)
        return redirect("core:sms_delivery_detail", delivery_pk=delivery.pk)

    house_scope = get_house_scope(request.user)
    campus_scope = get_campus_scope(request.user)
    filter_data = request.GET.copy()
    filter_data.pop("print", None)
    report_filters = ReportFilterForm(filter_data, user=request.user)
    report_filters_valid = report_filters.is_valid()
    cleaned_data = report_filters.cleaned_data
    if report_filters_valid:
        term = cleaned_data.get("term")
        report = get_sms_usage_summary(
            house_id=house_scope.pk if house_scope is not None else None,
            date_from=cleaned_data.get("date_from"),
            date_to=cleaned_data.get("date_to"),
            term_id=term.pk if term else None,
            campus_id=campus_scope.pk if campus_scope is not None else None,
        )
    else:
        used = sms_monthly_usage()
        limit = quota_limit("max_sms_monthly")
        report = {
            "title": "SMS Delivery & Usage",
            "gauge": {
                "used": used,
                "limit": limit,
                "percent": round(used * 100 / limit, 1) if limit else None,
            },
            "kpi_tiles": (),
            "sections": (),
            "highlights": (),
        }

    if request.GET.get("print") != "1":
        report = paginate_report(report, request)
    context = {
        "report": report,
        "sms_alerts": StaffNotification.objects.filter(
            user=request.user,
            kind=StaffNotification.Kind.SMS_ALERT,
            read_at__isnull=True,
        )[:5],
        "report_filters": report_filters,
        "report_filter_fields": ("date_from", "date_to", "term"),
        "report_filters_valid": report_filters_valid,
        "report_filter_query": filter_data.urlencode(),
        "print_query": strip_pagination_params(request),
        "user_house_scope": house_scope,
        "selected_term": (cleaned_data.get("term") if report_filters_valid else None),
        "selected_date_from": (
            cleaned_data.get("date_from") if report_filters_valid else None
        ),
        "selected_date_to": (
            cleaned_data.get("date_to") if report_filters_valid else None
        ),
        "report_generated_at": timezone.localtime(),
        "active_tab": "reports",
        "school_configuration": SchoolConfiguration.get_solo(),
    }
    if not report_filters_valid and request.GET.get("print") == "1":
        return HttpResponseBadRequest("Invalid SMS report filters.")
    template = (
        "core/reports/sms_usage_print.html"
        if request.GET.get("print") == "1"
        else "core/reports/sms_usage.html"
    )
    if request.htmx and request.GET.get("print") != "1":
        return render(request, "core/reports/partials/sms_usage_results.html", context)
    return render(request, template, context)


def _get_sms_delivery_for_user(user, delivery_pk):
    deliveries = SMSDelivery.objects.select_related(
        "exeat__student__house",
        "campaign__house",
    )
    house_scope = get_house_scope(user)
    if house_scope is not None:
        deliveries = deliveries.filter(
            Q(exeat__student__house_id=house_scope.pk)
            | Q(exeat__isnull=True, campaign__house_id=house_scope.pk)
        )
    return get_object_or_404(deliveries, pk=delivery_pk)


@login_required
@role_required(*ADMIN_ROLES)
@tenant_feature_required("insights_reporting")
def sms_delivery_detail_view(request, delivery_pk):
    """Show the scoped details and failure information for one SMS delivery."""
    delivery = _get_sms_delivery_for_user(request.user, delivery_pk)
    delivery_alert = (
        StaffNotification.objects.filter(
            user=request.user,
            kind=StaffNotification.Kind.SMS_ALERT,
            url__in=(
                reverse("core:sms_delivery_detail", args=(delivery.pk,)),
                f"/reports/sms-usage/?alert=delivery-{delivery.pk}",
            ),
        )
        .order_by("-created_at")
        .first()
    )
    return render(
        request,
        "core/reports/sms_delivery_detail.html",
        {
            "delivery": delivery,
            "delivery_alert": delivery_alert,
            "school_configuration": SchoolConfiguration.get_solo(),
        },
    )


def _sms_error_text(error):
    if isinstance(error, ValidationError):
        return " ".join(error.messages)
    return str(error)


@login_required
@role_required(*DOMESTIC_LEADERSHIP_ROLES)
@tenant_feature_required("sms_dispatch")
def group_sms_view(request):
    """Compose guardian group messages and review campaign approvals."""
    action = request.POST.get("action", "preview")
    # Each lane owns its own POST data. Binding both forms to every POST would
    # make an emergency broadcast light up "required" errors on the ordinary
    # campaign form it never filled in.
    form = GroupSMSForm(
        request.POST if request.method == "POST" and action in ("preview", "submit") else None,
        user=request.user,
    )
    profile = get_user_profile(request.user)
    can_send_emergency = has_final_say(request.user) or bool(
        profile and profile.is_domestic_head
    )
    if (
        request.method == "POST"
        and action == "emergency_send"
        and not can_send_emergency
    ):
        messages.error(
            request, "Only the Headmaster can send an emergency broadcast. Nothing was sent."
        )
        return redirect("core:group_sms")
    emergency_form = EmergencySMSForm(
        request.POST if request.method == "POST" and action == "emergency_send" else None,
        prefix="emergency",
        user=request.user,
    )
    estimated_recipients = None
    preview_recipients = []
    recipient_group_label = None
    unreachable_students = None
    sms_enabled = SMSConfiguration.is_enabled()
    # Pausing SMS is a deliberate stop, so the compose lanes are closed here as
    # well as hidden in the template - a hand-built POST must not restart it.
    # Approvals and reviews stay open: deciding a queued campaign sends nothing.
    if request.method == "POST" and not sms_enabled and action in (
        "preview",
        "submit",
        "emergency_send",
    ):
        messages.error(
            request,
            "SMS dispatch is paused for this school, so no new message can be "
            "queued. Re-enable it before composing again.",
        )
        return redirect("core:group_sms")
    if request.method == "POST":
        if action in ("approve", "reject"):
            campaign_id = parse_uuid_parameter(
                request.POST.get("campaign_id"), "campaign"
            )
            if isinstance(campaign_id, HttpResponse):
                return campaign_id
            campaign = get_object_or_404(
                visible_group_sms_campaigns(request.user),
                pk=campaign_id,
            )
            try:
                decide_group_sms_campaign(
                    campaign_id=campaign.pk,
                    actor=request.user,
                    approve=action == "approve",
                    decision_note=request.POST.get("decision_note", ""),
                )
            except (ValidationError, PermissionDenied) as error:
                messages.error(request, _sms_error_text(error))
            else:
                messages.success(
                    request,
                    (
                        "Campaign approved and queued."
                        if action == "approve"
                        else "Campaign rejected."
                    ),
                )
            return redirect("core:group_sms")

        if action == "review":
            campaign_id = parse_uuid_parameter(
                request.POST.get("campaign_id"), "campaign"
            )
            if isinstance(campaign_id, HttpResponse):
                return campaign_id
            campaign = get_object_or_404(
                visible_group_sms_campaigns(request.user),
                pk=campaign_id,
            )
            try:
                decide_emergency_sms_review(
                    campaign_id=campaign.pk,
                    actor=request.user,
                    outcome=request.POST.get("review_outcome", ""),
                    note=request.POST.get("review_note", ""),
                )
            except (ValidationError, PermissionDenied) as error:
                messages.error(request, _sms_error_text(error))
            else:
                messages.success(request, "Emergency broadcast reviewed.")
            return redirect("core:group_sms")

        if action == "emergency_send":
            if emergency_form.is_valid():
                cleaned = emergency_form.cleaned_data
                try:
                    campaign = send_emergency_sms_campaign(
                        actor=request.user,
                        scope=cleaned["scope"],
                        house=cleaned.get("house"),
                        message=cleaned["message"],
                        reason=cleaned["reason"],
                        form=cleaned.get("form", ""),
                        campus=cleaned["campus"],
                        every_campus=cleaned["every_campus"],
                    )
                except (ValidationError, PermissionDenied) as error:
                    emergency_form.add_error(None, _sms_error_text(error))
                else:
                    messages.success(
                        request,
                        (
                            f"Emergency broadcast sent to "
                            f"{campaign.recipient_count} guardians. A different "
                            "senior account must review it within 24 hours."
                        ),
                    )
                    return redirect("core:group_sms")

        elif form.is_valid():
            cleaned = form.cleaned_data
            scope = cleaned["scope"]
            house = cleaned.get("house")
            form_number = cleaned.get("form", "")
            campus = cleaned["campus"]
            try:
                recipients = get_group_sms_recipients(
                    scope, house, form_number, campus
                )
                estimated_recipients = len(recipients)
                recipient_group_label = describe_recipient_group(
                    scope, form_number, house, campus
                )
                if scope in (
                    GroupSMSCampaign.Scope.FORM,
                    GroupSMSCampaign.Scope.FORM_IN_HOUSE,
                ):
                    unreachable_students = count_unreachable_for_form(
                        house
                        if scope == GroupSMSCampaign.Scope.FORM_IN_HOUSE
                        else None,
                        campus,
                    )
                preview_recipients = [
                    (name, f"...{phone[-4:]}") for phone, name in recipients.items()
                ]
                if action == "submit":
                    campaign = create_group_sms_campaign(
                        actor=request.user,
                        scope=scope,
                        house=house,
                        message=cleaned["message"],
                        form=form_number,
                        campus=campus,
                    )
                    messages.success(
                        request,
                        f"Campaign submitted for approval ({campaign.recipient_count} recipients).",
                    )
                    return redirect("core:group_sms")
            except (ValidationError, PermissionDenied) as error:
                form.add_error(None, _sms_error_text(error))

    # Only messages this person may decide get the approve and reject buttons.
    decidable_campaigns = set()
    if has_final_say(request.user) or lacks_final_say(request.user):
        decidable_campaigns = set(
            limit_to_second_approvals(
                request.user,
                visible_group_sms_campaigns(request.user).filter(
                    status=GroupSMSCampaign.Status.PENDING
                ),
                "created_by",
            )
            .exclude(created_by=request.user)
            .values_list("pk", flat=True)
        )
    context = {
        "form": form,
        "emergency_form": emergency_form,
        "active_lane": "emergency" if emergency_form.is_bound else "campaign",
        "estimated_recipients": estimated_recipients,
        "preview_recipients": preview_recipients,
        "recipient_group_label": recipient_group_label,
        "unreachable_students": unreachable_students,
        "sms_enabled": sms_enabled,
        "campaigns": visible_group_sms_campaigns(request.user).select_related(
            "house", "campus", "created_by", "decided_by"
        ).exclude(
            status=GroupSMSCampaign.Status.EMERGENCY_SENT
        ).annotate(
            whatsapp_total=Count("whatsapp_deliveries"),
            whatsapp_waiting=Count(
                "whatsapp_deliveries",
                filter=Q(
                    whatsapp_deliveries__status__in=(
                        WhatsAppDelivery.Status.QUEUED,
                        WhatsAppDelivery.Status.PROCESSING,
                    )
                ),
            ),
            whatsapp_sent=Count(
                "whatsapp_deliveries",
                filter=Q(whatsapp_deliveries__status=WhatsAppDelivery.Status.SENT),
            ),
            whatsapp_delivered=Count(
                "whatsapp_deliveries",
                filter=Q(
                    whatsapp_deliveries__status__in=(
                        WhatsAppDelivery.Status.DELIVERED,
                        WhatsAppDelivery.Status.READ,
                    )
                ),
            ),
            whatsapp_failed=Count(
                "whatsapp_deliveries",
                filter=Q(whatsapp_deliveries__status=WhatsAppDelivery.Status.FAILED),
            ),
        )[:30],
        "pending_reviews": limit_to_second_approvals(
            request.user,
            visible_group_sms_campaigns(request.user).filter(
                status=GroupSMSCampaign.Status.EMERGENCY_SENT,
                reviewed_at__isnull=True,
            ),
            "created_by",
        ).select_related("created_by", "house", "campus"),
        "review_deadline": timezone.now() - timezone.timedelta(hours=24),
        "reviewed_broadcasts": visible_group_sms_campaigns(request.user).filter(
            status=GroupSMSCampaign.Status.EMERGENCY_SENT,
            reviewed_at__isnull=False,
        ).select_related("created_by", "reviewed_by", "house", "campus")[:10],
        "review_outcomes": GroupSMSCampaign.ReviewOutcome.choices,
        "can_approve_campaigns": has_final_say(request.user)
        or bool(decidable_campaigns),
        "decidable_campaigns": decidable_campaigns,
        "can_send_emergency": can_send_emergency,
        "school_configuration": SchoolConfiguration.get_solo(),
        "active_tab": "reports",
    }
    return render(request, "core/reports/group_sms.html", context)


@login_required
@tenant_feature_required("guardian_communication")
@role_required(StaffRole.ADMIN)
def sms_opt_out_view(request):
    """Keep the manual opt-out register that DECISIONS.md D6 requires."""
    form = SMSOptOutForm(request.POST or None)
    if request.method == "POST":
        action = request.POST.get("action", "record")
        if action == "revoke":
            opt_out_id = parse_uuid_parameter(
                request.POST.get("opt_out_id"), "opt-out record"
            )
            if isinstance(opt_out_id, HttpResponse):
                return opt_out_id
            entry = get_object_or_404(SMSOptOut, pk=opt_out_id)
            try:
                revoke_opt_out(phone_number=entry.phone_number, actor=request.user)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
            else:
                messages.success(
                    request,
                    f"{entry.phone_number} may be texted again.",
                )
            return redirect("core:sms_opt_out")

        if form.is_valid():
            guardian = form.cleaned_data.get("guardian")
            try:
                entry = record_opt_out(
                    guardian=guardian,
                    phone_number=form.cleaned_data.get("phone_number"),
                    reason=form.cleaned_data["reason"],
                    actor=request.user,
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(
                    request,
                    f"{entry.phone_number} added to the opt-out register.",
                )
                return redirect("core:sms_opt_out")

    context = {
        "form": form,
        "entries": SMSOptOut.objects.select_related("recorded_by", "revoked_by"),
        "active_tab": "reports",
        "school_configuration": SchoolConfiguration.get_solo(),
    }
    return render(request, "core/reports/sms_opt_out.html", context)


@login_required
@role_required(*ADMIN_ROLES)
def config_audit_view(request):
    """Show privileged configuration audit events to school administrators."""
    from core.services.reports import get_configuration_audit

    filter_data = request.GET.copy()
    for key in ("print", "report", "term"):
        filter_data.pop(key, None)
    report_filters = ReportFilterForm(filter_data, disabled_fields=("term",))
    report_filters_valid = report_filters.is_valid()
    cleaned_data = report_filters.cleaned_data if report_filters_valid else {}
    if report_filters_valid:
        report = get_configuration_audit(
            date_from=cleaned_data.get("date_from"),
            date_to=cleaned_data.get("date_to"),
        )
    else:
        report = {
            "title": "Configuration Audit Trail",
            "headers": ("When", "Actor", "Event", "Description"),
            "rows": (),
            "summary": (),
            "sections": (),
            "highlights": (),
            "point_in_time": False,
        }
    report["record_count"] = len(report["rows"])
    if request.GET.get("print") != "1":
        report = paginate_report(report, request)
    context = {
        "report": report,
        "report_filters": report_filters,
        "report_filter_fields": ("date_from", "date_to", "term"),
        "report_filters_valid": report_filters_valid,
        "report_filter_query": filter_data.urlencode(),
        "print_query": strip_pagination_params(request),
        "user_house_scope": None,
        "selected_date_from": cleaned_data.get("date_from"),
        "selected_date_to": cleaned_data.get("date_to"),
        "selected_term": None,
        "report_generated_at": timezone.localtime(),
        "active_tab": "reports",
        "school_configuration": SchoolConfiguration.get_solo(),
    }
    if not report_filters_valid and request.GET.get("print") == "1":
        return HttpResponseBadRequest("Invalid audit report filters.")
    template = (
        "core/reports/print.html"
        if request.GET.get("print") == "1"
        else "core/reports/config_audit.html"
    )
    if request.htmx and request.GET.get("print") != "1":
        return render(
            request, "core/reports/partials/config_audit_results.html", context
        )
    return render(request, template, context)


# -----------------------------------------------------------------------------
# SYSTEM CONFIGURATION
# -----------------------------------------------------------------------------
@login_required
@role_required(StaffRole.ADMIN)
def configuration_hub_view(request):
    """
    System configuration Control Center hub.
    Provides tenant configuration pages and inline academic activation controls.
    """
    if (
        request.htmx
        and request.headers.get("HX-Target")
        in {"div#structure-panel-classgroups", "structure-panel-classgroups"}
    ):
        classgroups, classgroups_query = paginate_queryset(
            ClassGroup.objects.select_related("programme").order_by("name"),
            request,
            page_parameter="classes_page",
            per_page=10,
        )
        return render(
            request,
            "core/config/partials/classgroups_panel.html",
            {
                "classgroups": classgroups,
                "classgroups_query": classgroups_query,
            },
        )

    def _bind_choices(field, objects):
        choices = []
        if getattr(field, "empty_label", None) is not None:
            choices.append(("", field.empty_label))
        choices.extend(
            (str(obj.pk), field.label_from_instance(obj)) for obj in objects
        )
        field.choices = choices

    academic_terms, _ = paginate_queryset(
        AcademicTerm.objects.select_related("academic_year").order_by(
            "-academic_year__start_date", "-term"
        ),
        request,
        page_parameter="year_terms_page",
        per_page=10,
    )
    all_academic_years = list(AcademicYear.objects.order_by("-start_date"))
    active_academic_year = next(
        (y for y in all_academic_years if y.is_current),
        None,
    )
    academic_years, _ = paginate_queryset(
        all_academic_years,
        request,
        page_parameter="years_page",
        per_page=10,
    )
    export_jobs = (
        StudentIDExport.objects.filter(requested_by=request.user).order_by(
            "-created_at"
        )[:5]
        if hasattr(request.user, "pk")
        else StudentIDExport.objects.none()
    )
    student_id_cards_enabled = feature_enabled("student_id_cards")
    sms_dispatch_enabled = feature_enabled("sms_dispatch")
    from core.services.whatsapp import (
        is_whatsapp_available_for_current_tenant,
        school_help_topics,
        whatsapp_configuration_errors,
    )

    whatsapp_available = is_whatsapp_available_for_current_tenant()
    whatsapp_errors = whatsapp_configuration_errors() if whatsapp_available else []
    whatsapp_two_way_enabled = (
        WhatsAppConfiguration.objects.filter(pk=1)
        .values_list("two_way_help_enabled", flat=True)
        .first()
        if whatsapp_available
        else False
    )
    if whatsapp_two_way_enabled is None:
        whatsapp_two_way_enabled = True
    whatsapp_help_topics = list(school_help_topics()) if whatsapp_available else []

    staff_accounts = (
        get_user_model()
        .objects.select_related("profile", "profile__department", "housemaster__house")
        .prefetch_related(
            "profile__roll_call_dormitories__house",
            "profile__headed_departments",
            "profile__managed_classes",
        )
        .filter(is_staff=True)
        .order_by("username")
    )
    all_departments = list(
        Department.objects.select_related("head", "head__user")
        .prefetch_related("programmes")
        .order_by("name")
    )
    all_houses_list = list(
        House.objects.select_related("campus").prefetch_related("dormitories").order_by(
            "display_order", "name"
        )
    )
    all_campuses = list(Campus.objects.order_by("-is_main", "name"))
    all_dormitories_raw = []
    all_houses_with_dormitories = []
    for h in all_houses_list:
        house_dorms = list(h.dormitories.all())
        for d in house_dorms:
            d.house = h
        all_dormitories_raw.extend(house_dorms)
        all_houses_with_dormitories.append(
            {
                "id": str(h.pk),
                "name": h.name,
                "dormitories": [
                    {
                        "id": str(d.pk),
                        "name": d.name,
                        "gender": d.get_gender_display(),
                    }
                    for d in house_dorms
                ],
            }
        )
    all_dormitories_for_rooms = sorted(
        all_dormitories_raw, key=lambda d: (d.house.name, d.gender, d.name)
    )
    all_dormitories_by_house = sorted(
        all_dormitories_raw, key=lambda d: (d.house.name, d.name)
    )
    room_names_by_dormitory = {}
    for dormitory_id, room_name in DormitoryRoom.objects.order_by(
        "dormitory_id", "name"
    ).values_list("dormitory_id", "name"):
        room_names_by_dormitory.setdefault(str(dormitory_id), []).append(room_name)

    academic_periods, _ = paginate_queryset(
        AcademicPeriod.objects.select_related("academic_year", "academic_term").order_by("-start_date"),
        request,
        page_parameter="periods_page",
        per_page=10,
    )
    exeat_categories, _ = paginate_queryset(
        ExeatCategory.objects.order_by("-is_active", "name"),
        request,
        page_parameter="exeat_categories_page",
        per_page=10,
    )
    gate_assignments, _ = paginate_queryset(
        GateDutyAssignment.objects.select_related("user", "approved_by").order_by("-starts_at"),
        request,
        page_parameter="gate_assignments_page",
        per_page=10,
    )
    disciplinary_codes, _ = paginate_queryset(
        DisciplinaryCode.objects.order_by("-is_active", "severity", "name"),
        request,
        page_parameter="disciplinary_codes_page",
        per_page=10,
    )
    all_programmes = list(Programme.objects.order_by("name"))
    programmes, _ = paginate_queryset(
        all_programmes,
        request,
        page_parameter="programmes_page",
        per_page=10,
    )
    houses, _ = paginate_queryset(
        all_houses_list,
        request,
        page_parameter="houses_page",
        per_page=10,
    )
    campuses, _ = paginate_queryset(
        all_campuses,
        request,
        page_parameter="campuses_page",
        per_page=10,
    )
    dormitory_house_filter = request.GET.get("dormitory_house") or ""
    dormitories_qs = (
        Dormitory.objects.select_related("house")
        .annotate(room_count=Count("rooms"))
        .order_by("house__display_order", "house__name", "name")
    )
    if dormitory_house_filter:
        dormitories_qs = dormitories_qs.filter(house_id=dormitory_house_filter)

    dormitories, dormitories_query = paginate_queryset(
        dormitories_qs,
        request,
        page_parameter="dormitories_page",
        per_page=10,
    )

    room_house_filter = request.GET.get("room_house") or ""
    room_dormitory_filter = request.GET.get("room_dormitory") or ""
    rooms_qs = DormitoryRoom.objects.select_related(
        "dormitory", "dormitory__house"
    ).order_by("dormitory__house__name", "dormitory__name", "name")
    if room_house_filter:
        rooms_qs = rooms_qs.filter(dormitory__house_id=room_house_filter)
    if room_dormitory_filter:
        rooms_qs = rooms_qs.filter(dormitory_id=room_dormitory_filter)

    rooms, rooms_query = paginate_queryset(
        rooms_qs,
        request,
        page_parameter="rooms_page",
        per_page=10,
    )
    all_classgroups = list(
        ClassGroup.objects.select_related("programme", "campus").order_by("name")
    )
    classgroups, classgroups_query = paginate_queryset(
        all_classgroups,
        request,
        page_parameter="classes_page",
        per_page=10,
    )
    staff_accounts, _ = paginate_queryset(
        staff_accounts,
        request,
        page_parameter="staff_page",
        per_page=10,
    )
    configuration_audit, _ = paginate_queryset(
        ConfigurationAuditLog.objects.select_related("actor").order_by("-created_at"),
        request,
        page_parameter="audit_page",
        per_page=10,
    )

    # The page holds every dialog at once, so each form needs its own field ids.
    # Without them a label points to the same-named field in another dialog.
    config_term_form = AcademicTermForm(auto_id="config-term-%s")
    _bind_choices(config_term_form.fields["academic_year"], all_academic_years)

    config_period_form = AcademicPeriodForm(auto_id="config-period-%s")
    _bind_choices(config_period_form.fields["academic_year"], all_academic_years)

    config_dormitory_form = DormitoryForm(auto_id="config-dormitory-%s")
    _bind_choices(config_dormitory_form.fields["house"], all_houses_list)

    config_room_form = DormitoryRoomForm(auto_id="config-room-%s")
    _bind_choices(
        config_room_form.fields["dormitory"], all_dormitories_for_rooms
    )

    config_classgroup_form = ClassGroupForm(auto_id="config-classgroup-%s")
    _bind_choices(config_classgroup_form.fields["programme"], all_programmes)

    config_capacity_exception_form = DormitoryCapacityExceptionForm(
        auto_id="config-capacity-%s"
    )
    _bind_choices(
        config_capacity_exception_form.fields["dormitory"],
        all_dormitories_by_house,
    )

    config_staff_form = StaffAccountForm(auto_id="config-staff-%s")
    can_name_headmaster = can_manage_headmasters(request.user)
    if not can_name_headmaster:
        config_staff_form.fields["role"].choices = [
            choice
            for choice in config_staff_form.fields["role"].choices
            if choice[0] != StaffRole.HEADMASTER
        ]
    _bind_choices(config_staff_form.fields["house"], all_houses_list)
    _bind_choices(config_staff_form.fields["department"], all_departments)
    _bind_choices(config_staff_form.fields["headed_departments"], all_departments)
    _bind_choices(config_staff_form.fields["form_master_classes"], all_classgroups)
    _bind_choices(
        config_staff_form.fields["roll_call_dormitories"],
        all_dormitories_by_house,
    )

    school_config = SchoolConfiguration.get_solo()
    config_department_form = DepartmentForm(auto_id="config-department-%s")
    if not school_config.has_secondary_levels:
        del config_department_form.fields["programmes"]
    if not school_config.has_subject_departments:
        del config_department_form.fields["head"]
    context = {
        "academic_terms": academic_terms,
        "academic_years": academic_years,
        "academic_periods": academic_periods,
        "exeat_categories": exeat_categories,
        "gate_assignments": gate_assignments,
        "disciplinary_codes": disciplinary_codes,
        "programmes": programmes,
        "houses": houses,
        "campuses": campuses,
        "all_campuses": all_campuses,
        "dormitories": dormitories,
        "dormitories_pagination_query": dormitories_query,
        "rooms": rooms,
        "rooms_pagination_query": rooms_query,
        "classgroups": classgroups,
        "classgroups_query": classgroups_query,
        "staff_accounts": staff_accounts,
        "config_year_form": AcademicYearForm(auto_id="config-year-%s"),
        "config_term_form": config_term_form,
        "config_period_form": config_period_form,
        "config_exeat_category_form": ExeatCategoryForm(auto_id="config-exeat_category-%s"),
        "config_gate_assignment_form": GateDutyAssignmentForm(
            auto_id="config-gate_assignment-%s"
        ),
        "config_disciplinary_code_form": DisciplinaryCodeForm(
            auto_id="config-disciplinary_code-%s"
        ),
        "config_whatsapp_help_topic_form": WhatsAppHelpTopicForm(
            auto_id="config-whatsapp_help_topic-%s"
        ),
        "config_programme_form": ProgrammeForm(auto_id="config-programme-%s"),
        "config_department_form": config_department_form,
        "config_house_form": HouseForm(auto_id="config-house-%s"),
        "config_campus_form": CampusForm(auto_id="config-campus-%s"),
        "config_dormitory_form": config_dormitory_form,
        "config_room_form": config_room_form,
        "config_classgroup_form": config_classgroup_form,
        "config_staff_form": config_staff_form,
        "can_change_headmaster": can_name_headmaster,
        "school_has_headmaster": school_has_headmaster(),
        "houses_with_dormitories": all_houses_with_dormitories,
        "all_houses": all_houses_list,
        "all_dormitories": all_dormitories_by_house,
        "room_names_by_dormitory": room_names_by_dormitory,
        "all_classgroups": all_classgroups,
        "departments": all_departments,
        "selected_dormitory_house": dormitory_house_filter,
        "selected_room_house": room_house_filter,
        "selected_room_dormitory": room_dormitory_filter,
        "config_operational_form": OperationalSettingsForm(
            instance=get_operational_settings(), auto_id="config-operational-%s"
        ),
        "config_school_identity_form": SchoolIdentityForm(
            instance=school_config, auto_id="config-identity-%s"
        ),
        "config_admission_number_form": AdmissionNumberForm(
            instance=school_config, auto_id="config-admission-%s"
        ),
        "next_admission_number": next_admission_number(school_config),
        "config_capacity_exception_form": config_capacity_exception_form,
        "school_configuration": school_config,
        "active_academic_year": active_academic_year,
        "sms_enabled": sms_dispatch_enabled and SMSConfiguration.is_enabled(),
        "sms_dispatch_enabled": sms_dispatch_enabled,
        "whatsapp_available": whatsapp_available,
        "whatsapp_enabled": WhatsAppConfiguration.is_enabled() if whatsapp_available else False,
        "whatsapp_two_way_enabled": bool(whatsapp_two_way_enabled),
        "whatsapp_ready": whatsapp_available and not whatsapp_errors,
        "whatsapp_configuration_errors": whatsapp_errors,
        "whatsapp_help_topics": whatsapp_help_topics,
        "whatsapp_welcome_form": WhatsAppWelcomeForm(
            initial={
                "welcome_message": WhatsAppConfiguration.objects.filter(pk=1)
                .values_list("welcome_message", flat=True)
                .first()
                or ""
            }
        )
        if whatsapp_available
        else None,
        "student_id_cards_enabled": student_id_cards_enabled,
        "export_jobs": export_jobs,
        "configuration_audit": configuration_audit,
        "id_export_layouts": [
            {"value": "classic", "label": "Classic"},
            {"value": "crest", "label": "Crest"},
            {"value": "modern", "label": "Modern"},
        ],
        "id_export_formats": [
            {"value": "PNG", "label": "PNG"},
            {"value": "JPEG", "label": "JPEG"},
        ],
        "active_tab": "configuration",
    }
    return render(request, "core/config/hub.html", context)


_CONFIGURATION_TABS = {"academic", "system", "structure", "people", "advanced"}
_STRUCTURE_SECTIONS = {
    "campuses",
    "houses",
    "dormitories",
    "rooms",
    "programmes",
    "classgroups",
    "departments",
}


def _configuration_return_url(request, entity=None):
    """Return to the submitted tab and infer its structure subsection when needed."""
    tab = (request.POST.get("configuration_tab") or "").strip()
    section = (request.POST.get("structure_section") or "").strip()
    if tab not in _CONFIGURATION_TABS:
        tab = ""
    if tab == "structure" and section not in _STRUCTURE_SECTIONS:
        section = {
            "campus": "campuses",
            "house": "houses",
            "dormitory": "dormitories",
            "room": "rooms",
            "programme": "programmes",
            "classgroup": "classgroups",
            "department": "departments",
        }.get(entity, "")
    query = {}
    if tab:
        query["configuration_tab"] = tab
    if tab == "structure" and section in _STRUCTURE_SECTIONS:
        query["structure_section"] = section
    url = reverse("core:configuration")
    return f"{url}?{urlencode(query)}" if query else url


def _save_staff_account(request, data, user=None):
    user_model = get_user_model()
    is_new = user is None
    if user is None:
        user = user_model(
            username=data["username"],
            first_name=data["first_name"],
            last_name=data["last_name"],
            email=data["email"],
        )
    user.username = data["username"]
    user.first_name = data["first_name"]
    user.last_name = data["last_name"]
    user.email = data["email"]
    user.is_staff = True
    user.is_active = data["is_active"]
    if data.get("password"):
        user.set_password(data["password"])
    elif user._state.adding:
        user.set_unusable_password()
    user.save()

    profile, _profile_created = UserProfile.objects.get_or_create(user=user)
    phone_changed = not is_new and (
        normalize_phone_number(profile.phone_number)
        != normalize_phone_number(data["phone_number"])
    )
    previous_whatsapp_opt_in = profile.whatsapp_opt_in
    profile.whatsapp_opt_in = (
        False if phone_changed else data.get("whatsapp_opt_in", False)
    )
    if phone_changed or profile.whatsapp_opt_in != previous_whatsapp_opt_in:
        profile.whatsapp_consent_updated_at = timezone.now()
        profile.whatsapp_consent_updated_by = request.user
    profile.save(
        update_fields=[
            "whatsapp_opt_in",
            "whatsapp_consent_updated_at",
            "whatsapp_consent_updated_by",
            "updated_at",
        ]
    )

    from core.services.staff_account import sync_staff_account_lifecycle

    dormitories = list(data.get("roll_call_dormitories") or [])
    house = data.get("house")
    if not house and dormitories:
        house = dormitories[0].house
    duties_submitted = bool(
        hasattr(request, "POST")
        and request.POST.get("academic_duties_submitted") == "1"
    )
    sync_staff_account_lifecycle(
        user,
        profile,
        role=data["role"],
        is_teacher=bool(data.get("is_teacher", False)),
        phone_number=data["phone_number"],
        department=data.get("department"),
        department_provided=("department" in data),
        campus=data.get("campus"),
        campus_provided=("campus" in getattr(request, "POST", {})),
        house=house,
        house_provided=("house" in data),
        dormitories=dormitories,
        dormitories_provided=True,
        headed_departments=(
            data.get("headed_departments")
            if ("headed_departments" in data or duties_submitted)
            else None
        ),
        form_master_classes=(
            data.get("form_master_classes")
            if ("form_master_classes" in data or duties_submitted)
            else None
        ),
        duties_submitted=duties_submitted,
        actor=request.user,
    )

    ConfigurationAuditLog.objects.create(
        actor=request.user,
        event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
        description=f"Staff account {'created' if is_new else 'updated'}: {user.get_full_name() or user.username}.",
        details={
            "user_id": str(user.pk),
            "role": data["role"],
            "is_teacher": bool(profile.is_teacher),
            "house_id": str(house.pk) if house else None,
            "roll_call_dormitory_ids": [
                str(dormitory.pk)
                for dormitory in dormitories
            ],
            "entity": "staff",
        },
    )
    return user


@login_required
@tenant_feature_required("boarding_management")
@role_required(
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
)
@require_http_methods(["GET", "POST"])
def roll_call_staff_assignments_view(request):
    """Assign roll-call dormitories to existing house staff."""
    house_scope = get_house_scope(request.user)
    staff_accounts = (
        get_user_model()
        .objects.select_related("profile", "housemaster__house")
        .prefetch_related("profile__roll_call_dormitories__house")
        .filter(
            is_staff=True,
            profile__role__in=(StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR),
            housemaster__house__isnull=False,
        )
        .order_by("username")
    )
    if house_scope is not None:
        staff_accounts = staff_accounts.filter(housemaster__house_id=house_scope.pk)
    staff_accounts = filter_queryset_by_campus(
        request.user, staff_accounts, "housemaster__house__campus_id"
    )

    edit_id = (request.GET.get("edit") or "").strip()
    if edit_id:
        if not edit_id.isdigit():
            raise Http404("Select an existing house staff account to update.")
        editing_user = get_object_or_404(staff_accounts, pk=int(edit_id))
    else:
        editing_user = None
    if request.method == "POST" and editing_user is None:
        raise Http404("Select an existing house staff account to update.")

    dormitories = filter_queryset_by_campus(
        request.user,
        Dormitory.objects.select_related("house").order_by("house__name", "name"),
        "house__campus_id",
    )
    if editing_user is not None:
        dormitories = dormitories.filter(
            house_id=editing_user.housemaster.house_id
        )
    elif house_scope is not None:
        dormitories = dormitories.filter(house_id=house_scope.pk)

    form = RollCallStaffAssignmentForm(
        request.POST if request.method == "POST" else None,
        instance=editing_user.profile if editing_user else None,
        available_dormitories=dormitories,
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            updated_profile = form.save()
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                description=(
                    "Roll-call dormitory access updated for "
                    f"{editing_user.get_full_name() or editing_user.username}."
                ),
                details={
                    "user_id": str(editing_user.pk),
                    "role": updated_profile.role,
                    "house_id": str(editing_user.housemaster.house_id),
                    "roll_call_dormitory_ids": [
                        str(dormitory.pk)
                        for dormitory in updated_profile.roll_call_dormitories.all()
                    ],
                    "entity": "staff",
                },
            )
        messages.success(request, "Roll-call access saved.")
        return redirect("core:roll_call_staff_assignments")

    return render(
        request,
        "core/config/roll_call_staff.html",
        {
            "form": form,
            "staff_accounts": staff_accounts,
            "editing_user": editing_user,
            "house_scope": house_scope,
        },
    )


def _protected_account_message(user) -> str:
    """Say why ``can_change_account`` refused this account."""
    if is_pta_login(user):
        return PTA_ACCOUNT_MESSAGE
    if user.is_superuser:
        return SUPERADMIN_ACCOUNT_MESSAGE
    return HEADMASTER_ACCOUNT_MESSAGE


@login_required
@role_required(StaffRole.ADMIN)
@require_POST
def send_staff_password_reset_view(request, user_id):
    """Trigger an email with a secure password reset link to a staff member."""
    user = get_object_or_404(get_user_model(), pk=user_id)
    if not can_change_account(request.user, user):
        messages.error(request, _protected_account_message(user))
        return redirect(_configuration_return_url(request, "staff_password_reset"))
    if not user.email:
        messages.error(
            request,
            f"Cannot send reset link: Staff member '{user.get_full_name() or user.username}' does not have an email address configured. Please edit the account to add an email address first.",
        )
        return redirect(_configuration_return_url(request, "staff_password_reset"))

    try:
        from core.services.staff_account import send_staff_password_reset_email
        send_staff_password_reset_email(request, user, actor=request.user)
        messages.success(
            request,
            f"Password reset link successfully sent to {user.get_full_name() or user.username} ({user.email}).",
        )
    except Exception as exc:
        messages.error(
            request,
            f"Failed to dispatch password reset email: {exc}",
        )
    return redirect(_configuration_return_url(request, "staff_password_reset"))


@never_cache
@sensitive_post_parameters("new_password", "confirm_password")
def staff_password_reset_confirm_view(request, uidb64, token):
    """Public token-validated password reset form for staff members."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.contrib.auth.tokens import default_token_generator
    from django.core.exceptions import ValidationError as DjangoValidationError
    from django.utils.http import urlsafe_base64_decode
    from django.utils.encoding import force_str

    try:
        if is_rate_limited(
            "staff-password-reset-confirm",
            client_ip(request),
            limit=10,
            window=300,
        ):
            return HttpResponse(
                "Too many password reset attempts. Please try again later.",
                status=429,
            )
    except RateLimitUnavailable:
        return HttpResponse("Service temporarily unavailable.", status=503)

    user_model = get_user_model()
    user = None
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = user_model.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, user_model.DoesNotExist):
        user = None

    is_valid = bool(user is not None and default_token_generator.check_token(user, token))

    school_config = SchoolConfiguration.get_solo()
    school_name = (school_config.name if school_config else "") or "Your school"

    if not is_valid:
        return render(
            request,
            "registration/password_reset_confirm.html",
            {
                "validlink": False,
                "school_name": school_name,
            },
            status=400,
        )

    errors = []
    if request.method == "POST":
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        if not new_password.strip():
            errors.append("Please enter a new password.")
        elif new_password != confirm_password:
            errors.append("Passwords do not match. Please re-enter them.")
        else:
            try:
                validate_password(new_password, user=user)
            except DjangoValidationError as error:
                errors.extend(error.messages)

        if not errors:
            user.set_password(new_password)
            user.save()
            from core.models import APIAccessToken

            APIAccessToken.objects.filter(
                user=user,
                revoked_at__isnull=True,
            ).update(revoked_at=timezone.now())
            ConfigurationAuditLog.objects.create(
                actor=user,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                description=f"Staff password reset completed for {user.get_full_name() or user.username}.",
                details={"user_id": str(user.pk), "action": "password_reset_confirmed"},
            )
            messages.success(request, "Your password has been reset successfully. Please sign in with your new credentials.")
            return redirect("core:login")

    return render(
        request,
        "registration/password_reset_confirm.html",
        {
            "validlink": True,
            "target_user": user,
            "errors": errors,
            "school_name": school_name,
        },
    )


_CONFIG_ENTITY_FEATURES = {
    "house": "boarding_management",
    "dormitory": "boarding_management",
    "room": "boarding_management",
    "exeat_category": "movement_safety",
    "gate_assignment": "movement_safety",
    "disciplinary_code": "student_welfare",
    "period": "academic_features",
}


def _require_configuration_entity_feature(entity: str) -> None:
    feature_name = _CONFIG_ENTITY_FEATURES.get(entity)
    if feature_name and not feature_enabled(feature_name):
        raise PermissionDenied(feature_unavailable_message(feature_name))
    if entity == "programme" and not SchoolConfiguration.get_solo().has_secondary_levels:
        raise PermissionDenied("Only schools with an SHS or SHTS level use programmes.")


@login_required
@role_required(StaffRole.ADMIN)
@require_POST
def delete_configuration_entity_view(request, entity, entity_id):
    """Delete an unused tenant configuration record with relationship guards."""
    _require_configuration_entity_feature(entity)
    entity_models = {
        "year": AcademicYear,
        "term": AcademicTerm,
        "period": AcademicPeriod,
        "programme": Programme,
        "department": Department,
        "campus": Campus,
        "house": House,
        "dormitory": Dormitory,
        "room": DormitoryRoom,
        "classgroup": ClassGroup,
        "exeat_category": ExeatCategory,
        "disciplinary_code": DisciplinaryCode,
        "whatsapp_help_topic": WhatsAppHelpTopic,
    }
    if entity == "whatsapp_help_topic":
        from core.services.whatsapp import is_whatsapp_available_for_current_tenant

        if not is_whatsapp_available_for_current_tenant():
            raise PermissionDenied("WhatsApp Help is not available for this school.")
    if entity == "staff":
        user_model = get_user_model()
        user = get_object_or_404(user_model, pk=entity_id)
        if user.pk == request.user.pk:
            messages.error(request, "You cannot remove your own account here.")
        elif user.is_superuser:
            messages.error(request, SUPERADMIN_ACCOUNT_MESSAGE)
        elif not can_change_account(request.user, user):
            messages.error(request, _protected_account_message(user))
        else:
            user.delete()
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                description=f"Staff account removed: {user.get_full_name() or user.username}.",
                details={"user_id": str(entity_id), "action": "remove", "entity": "staff"},
            )
            messages.success(request, "Staff account removed.")
        return redirect(_configuration_return_url(request, entity))

    if entity == "gate_assignment":
        assignment = get_object_or_404(GateDutyAssignment, pk=entity_id)
        if assignment.cancelled_at:
            messages.info(request, "This gate duty assignment is already cancelled.")
            return redirect(_configuration_return_url(request, entity))
        assignment.cancelled_at = timezone.now()
        assignment.cancelled_by = request.user
        assignment.save()
        AuditEvent.record(
            actor=request.user,
            action=AuditEvent.Action.GATE_DUTY_CHANGED,
            target_type="GateDutyAssignment",
            target_id=assignment.pk,
            summary=f"Cancelled gate duty for {assignment.user} at {assignment.gate_name}.",
        )
        messages.success(request, "Gate duty assignment cancelled.")
        return redirect(_configuration_return_url(request, entity))

    if entity not in entity_models:
        raise Http404("Unknown configuration section.")
    instance = get_object_or_404(entity_models[entity], pk=entity_id)

    blockers = []
    if entity == "campus":
        for relation, label in (
            (instance.class_groups, "class group(s)"),
            (instance.houses, "house(s)"),
            (instance.students, "student(s)"),
            (instance.admission_applications, "admission application(s)"),
            (instance.staff_profiles, "staff profile(s)"),
            (instance.sms_campaigns, "guardian SMS campaign(s)"),
            (instance.fee_payments, "fee payment(s)"),
            (instance.fee_refunds, "fee refund(s)"),
            (instance.cash_closings, "cash closing(s)"),
        ):
            count = relation.count()
            if count:
                blockers.append(f"{count} {label}")
    elif entity == "house":
        dormitory_count = instance.dormitories.count()
        student_count = instance.students.count()
        if dormitory_count:
            blockers.append(f"{dormitory_count} dormitor{'y' if dormitory_count == 1 else 'ies'}")
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "dormitory":
        room_count = instance.rooms.count()
        student_count = instance.boarders.count()
        if room_count:
            blockers.append(f"{room_count} room(s)")
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "room":
        student_count = instance.students.count()
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "programme":
        class_count = instance.classes.count()
        student_count = instance.students.count()
        if class_count:
            blockers.append(f"{class_count} class group(s)")
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "department":
        subject_count = instance.subjects.count()
        if subject_count:
            blockers.append(f"{subject_count} subject(s)")
    elif entity == "classgroup":
        student_count = instance.students.count()
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "year":
        term_count = instance.terms.count()
        period_count = instance.academic_periods.count()
        if term_count:
            blockers.append(f"{term_count} term(s)")
        if period_count:
            blockers.append(f"{period_count} calendar period(s)")
        if instance.is_current:
            blockers.append("the active academic year")
    elif entity == "term":
        period_count = instance.academic_periods.count()
        price_count = instance.fee_prices.count()
        bill_count = instance.fee_bills.count()
        if period_count:
            blockers.append(f"{period_count} calendar period(s)")
        if price_count:
            blockers.append(f"{price_count} fee price(s)")
        if bill_count:
            blockers.append(f"{bill_count} student bill(s)")
        if instance.is_current:
            blockers.append("the active term")
    elif entity == "exeat_category":
        exeat_count = instance.exeats.count()
        if exeat_count:
            blockers.append(f"{exeat_count} exeat record(s)")

    if blockers:
        messages.error(
            request,
            f"Cannot remove this {entity.replace('classgroup', 'class group')}: it is used by {' and '.join(blockers)}.",
        )
        return redirect(_configuration_return_url(request, entity))

    label = str(instance)
    instance.delete()
    ConfigurationAuditLog.objects.create(
        actor=request.user,
        event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
        description=f"{entity.replace('classgroup', 'class group').title()} removed: {label}.",
        details={"entity": entity, "entity_id": str(entity_id), "action": "remove"},
    )
    messages.success(request, f"{entity.replace('classgroup', 'class group').title()} removed.")
    return redirect(_configuration_return_url(request, entity))


@dialog_form
@login_required
@role_required(StaffRole.ADMIN)
@require_POST
def save_configuration_entity_view(request, entity, entity_id=None):
    """Create or update a tenant configuration record without Django Admin."""
    _require_configuration_entity_feature(entity)
    entity_forms = {
        "year": (AcademicYear, AcademicYearForm),
        "term": (AcademicTerm, AcademicTermForm),
        "period": (AcademicPeriod, AcademicPeriodForm),
        "programme": (Programme, ProgrammeForm),
        "department": (Department, DepartmentForm),
        "campus": (Campus, CampusForm),
        "house": (House, HouseForm),
        "dormitory": (Dormitory, DormitoryForm),
        "room": (DormitoryRoom, DormitoryRoomForm),
        "classgroup": (ClassGroup, ClassGroupForm),
        "exeat_category": (ExeatCategory, ExeatCategoryForm),
        "disciplinary_code": (DisciplinaryCode, DisciplinaryCodeForm),
        "whatsapp_help_topic": (WhatsAppHelpTopic, WhatsAppHelpTopicForm),
    }
    if entity == "whatsapp_help_topic":
        from core.services.whatsapp import is_whatsapp_available_for_current_tenant

        if not is_whatsapp_available_for_current_tenant():
            raise PermissionDenied("WhatsApp Help is not available for this school.")

    if entity == "staff":
        is_edit = bool(entity_id)
        editing_user = (
            get_object_or_404(get_user_model(), pk=entity_id) if entity_id else None
        )
        try:
            require_account_change(
                request.user, target=editing_user, new_role=request.POST.get("role")
            )
        except PermissionDenied as error:
            messages.error(request, str(error))
            return redirect(_configuration_return_url(request, entity))
        form = StaffAccountForm(
            request.POST, is_edit=is_edit, editing_user=editing_user
        )
        form.fields["house"].queryset = House.objects.all()
        # Keep a deactivated campus valid for staff who are already assigned to it.
        form.fields["campus"].queryset = Campus.objects.filter(
            Q(is_active=True) | Q(staff_profiles__user=editing_user)
            if editing_user
            else Q(is_active=True)
        ).distinct()
        form.fields["department"].queryset = Department.objects.all()
        form.fields["headed_departments"].queryset = Department.objects.all()
        form.fields["form_master_classes"].queryset = ClassGroup.objects.all()
        form.fields["roll_call_dormitories"].queryset = Dormitory.objects.all()
        if not form.is_valid():
            add_form_errors(request, form)
            return redirect(_configuration_return_url(request, entity))

        data = form.cleaned_data
        user = editing_user
        if not entity_id:
            if not data.get("password"):
                messages.error(request, "Add a starting password for the new staff account.")
                return redirect(_configuration_return_url(request, entity))
        same_login_name = get_user_model().objects.filter(username=data["username"])
        if user is not None:
            same_login_name = same_login_name.exclude(pk=user.pk)
        if same_login_name.exists():
            messages.error(
                request, "A staff account with that login name already exists."
            )
            return redirect(_configuration_return_url(request, entity))
        senior_notice = ""
        if data["role"] == StaffRole.SENIOR_HOUSEMASTER and not (
            user and HouseMaster.objects.filter(
                user=user, is_senior_housemaster=True
            ).exists()
        ):
            senior_notice = senior_housemaster_notice()
        try:
            # All or nothing, so that a corrected form can be sent again.
            with transaction.atomic():
                _save_staff_account(request, data, user=user)
        except ValidationError as error:
            for message in error.messages:
                messages.error(request, message)
            return redirect(_configuration_return_url(request, entity))
        messages.success(request, f"Staff account saved.{senior_notice}")
        return redirect(_configuration_return_url(request, entity))

    if entity == "gate_assignment":
        instance = get_object_or_404(GateDutyAssignment, pk=entity_id) if entity_id else None
        form = GateDutyAssignmentForm(request.POST, instance=instance)
        form.instance.approved_by = request.user
        if not form.is_valid():
            add_form_errors(request, form)
            return redirect(_configuration_return_url(request, entity))
        assignment = form.save(commit=False)
        assignment.approved_by = request.user
        try:
            assignment.save()
        except ValidationError as error:
            for message in error.messages:
                messages.error(request, message)
            return redirect(_configuration_return_url(request, entity))
        AuditEvent.record(
            actor=request.user,
            action=AuditEvent.Action.GATE_DUTY_CHANGED,
            target_type="GateDutyAssignment",
            target_id=assignment.pk,
            summary=f"Gate duty for {assignment.user} at {assignment.gate_name} saved.",
        )
        messages.success(request, "Gate duty assignment saved.")
        return redirect(_configuration_return_url(request, entity))

    if entity not in entity_forms:
        raise Http404("Unknown configuration section.")
    model, form_class = entity_forms[entity]
    instance = get_object_or_404(model, pk=entity_id) if entity_id else None
    form = form_class(request.POST, request.FILES, instance=instance)
    if not form.is_valid():
        add_form_errors(request, form)
        return redirect(_configuration_return_url(request, entity))

    try:
        saved = form.save()
    except ValidationError as error:
        for message in error.messages:
            messages.error(request, message)
        return redirect(_configuration_return_url(request, entity))

    ConfigurationAuditLog.objects.create(
        actor=request.user,
        event=(
            ConfigurationAuditLog.Event.ACADEMIC_TERM_CHANGED
            if entity == "term"
            else ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED
        ),
        description=f"{entity.replace('classgroup', 'class group').title()} saved: {saved}.",
        details={"entity": entity, "entity_id": str(saved.pk), "action": "update" if entity_id else "create"},
    )
    messages.success(request, f"{entity.replace('classgroup', 'class group').title()} saved.")
    return redirect(_configuration_return_url(request, entity))


@dialog_form
@login_required
@tenant_feature_required("boarding_management")
@role_required(StaffRole.ADMIN)
@require_POST
def bulk_create_configuration_rooms_view(request):
    """Create several rooms in one dormitory as a single all-or-nothing action."""
    dormitory_id = parse_uuid_parameter(request.POST.get("dormitory"), "dormitory")
    if dormitory_id is None or isinstance(dormitory_id, HttpResponse):
        messages.error(request, "Choose a dormitory for the new rooms.")
        return redirect(_configuration_return_url(request, "room"))
    dormitory = get_object_or_404(Dormitory, pk=dormitory_id)
    names = [
        line.strip()
        for line in (request.POST.get("room_names") or "").splitlines()
        if line.strip()
    ]
    try:
        capacity = int(request.POST.get("capacity", ""))
    except (TypeError, ValueError):
        messages.error(request, "Enter a valid room capacity.")
        return redirect(_configuration_return_url(request, "room"))

    if not names:
        messages.error(request, "Enter at least one room name.")
        return redirect(_configuration_return_url(request, "room"))
    if len(names) > 100:
        messages.error(request, "Create no more than 100 rooms in one batch.")
        return redirect(_configuration_return_url(request, "room"))
    if not 1 <= capacity <= 32767:
        messages.error(request, "Room capacity must be between 1 and 32767.")
        return redirect(_configuration_return_url(request, "room"))
    if any(len(name) > 100 for name in names):
        messages.error(request, "Room names must be 100 characters or fewer.")
        return redirect(_configuration_return_url(request, "room"))
    normalized_names = [name.casefold() for name in names]
    if len(set(normalized_names)) != len(normalized_names):
        messages.error(request, "Each room name in the batch must be unique.")
        return redirect(_configuration_return_url(request, "room"))

    existing_names = {
        name.casefold()
        for name in DormitoryRoom.objects.filter(dormitory=dormitory).values_list(
            "name", flat=True
        )
    }
    if existing_names.intersection(normalized_names):
        messages.error(
            request,
            "A room name in the batch already exists in this dormitory.",
        )
        return redirect(_configuration_return_url(request, "room"))

    rooms = [
        DormitoryRoom(dormitory=dormitory, name=name, capacity=capacity)
        for name in names
    ]
    try:
        for room in rooms:
            room.full_clean()
        with transaction.atomic():
            DormitoryRoom.objects.bulk_create(rooms)
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
                description=f"{len(rooms)} rooms created in {dormitory}.",
                details={
                    "entity": "room",
                    "entity_ids": [str(room.pk) for room in rooms],
                    "action": "bulk_create",
                },
            )
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
        return redirect(_configuration_return_url(request, "room"))

    messages.success(request, f"{len(rooms)} rooms created in {dormitory}.")
    return redirect(_configuration_return_url(request, "room"))


@login_required
@role_required(StaffRole.ADMIN)
@require_POST
def set_active_term_view(request, term_id):
    """
    HTMX endpoint to toggle the active academic term.
    """
    from core.services.configuration import (
        lock_academic_term_updates,
        set_active_term,
    )

    try:
        with transaction.atomic():
            lock_academic_term_updates()
            term = (
                AcademicTerm.objects.select_for_update()
                .select_related("academic_year")
                .get(pk=term_id)
            )
            previous_terms = list(
                AcademicTerm.objects.select_for_update()
                .filter(level=term.level, is_current=True)
                .select_related("academic_year")
            )
            if not term.is_current:
                set_active_term(term_id)
                ConfigurationAuditLog.objects.create(
                    actor=request.user,
                    event=ConfigurationAuditLog.Event.ACTIVE_TERM_CHANGED,
                    description=(
                        f"Active term set to {term.academic_year.name} - "
                        f"{term.get_term_display()} ({term.get_level_display()})."
                    ),
                    details={
                        "previous_terms": [
                            {
                                "id": str(previous.pk),
                                "academic_year": previous.academic_year.name,
                                "term": previous.get_term_display(),
                                "level": previous.get_level_display(),
                            }
                            for previous in previous_terms
                        ],
                        "new_term": {
                            "id": str(term.pk),
                            "academic_year": term.academic_year.name,
                            "term": term.get_term_display(),
                            "level": term.get_level_display(),
                        },
                    },
                )
        messages.success(request, "Active academic term successfully updated.")
    except AcademicTerm.DoesNotExist:
        messages.error(request, "Academic term not found.")

    response = HttpResponse(status=204)
    response["HX-Redirect"] = _configuration_return_url(request, "term")
    return response


@login_required
@role_required(StaffRole.ADMIN)
@require_POST
def set_active_year_view(request, year_id):
    """HTMX endpoint to make an academic year the operational one."""
    from core.services.configuration import (
        lock_academic_term_updates,
        set_active_year,
    )

    try:
        with transaction.atomic():
            lock_academic_term_updates()
            year = AcademicYear.objects.select_for_update().get(pk=year_id)
            previous_years = list(
                AcademicYear.objects.select_for_update()
                .filter(is_current=True)
                .exclude(pk=year_id)
            )
            if not year.is_current:
                set_active_year(year_id)
                from core.services.teaching_learning import (
                    sync_current_year_form_masters,
                )

                year.refresh_from_db()
                sync_current_year_form_masters(year)
                ConfigurationAuditLog.objects.create(
                    actor=request.user,
                    event=ConfigurationAuditLog.Event.ACTIVE_YEAR_CHANGED,
                    description=f"Active academic year set to {year.name}.",
                    details={
                        "previous_years": [
                            {
                                "id": str(previous.pk),
                                "name": previous.name,
                                "start_date": previous.start_date.isoformat(),
                                "end_date": previous.end_date.isoformat(),
                            }
                            for previous in previous_years
                        ],
                        "new_year": {
                            "id": str(year.pk),
                            "name": year.name,
                            "start_date": year.start_date.isoformat(),
                            "end_date": year.end_date.isoformat(),
                        },
                    },
                )
        messages.success(request, "Active academic year successfully updated.")
    except AcademicYear.DoesNotExist:
        messages.error(request, "Academic year not found.")

    response = HttpResponse(status=204)
    response["HX-Redirect"] = _configuration_return_url(request, "year")
    return response


@login_required
@tenant_feature_required("guardian_communication")
@role_required(StaffRole.ADMIN)
@require_POST
def set_sms_enabled_view(request):
    """Update the system-wide SMS notification switch."""
    enabled_value = request.POST.get("enabled")
    if enabled_value not in {"true", "false"}:
        messages.error(
            request, "Choose whether SMS notifications should be enabled or disabled."
        )
        return redirect(_configuration_return_url(request, "sms"))
    if enabled_value == "true" and not feature_enabled("sms_dispatch"):
        messages.error(
            request,
            "SMS notifications are not included in this school's subscription.",
        )
        return redirect(_configuration_return_url(request, "sms"))
    if (
        enabled_value == "true"
        and not settings.BACKGROUND_JOBS_ENABLED
        and not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    ):
        messages.error(
            request,
            "Cannot enable SMS while background jobs are disabled. Add a worker and Beat service first.",
        )
        return redirect(_configuration_return_url(request, "sms"))

    with transaction.atomic():
        configuration, _created = (
            SMSConfiguration.objects.select_for_update().get_or_create(pk=1)
        )
        previous_enabled = configuration.enabled
        configuration.enabled = enabled_value == "true"
        configuration.save(update_fields=["enabled", "updated_at"])
        if previous_enabled != configuration.enabled:
            state_label = "enabled" if configuration.enabled else "disabled"
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.SMS_STATE_CHANGED,
                description=f"SMS notifications {state_label}.",
                details={
                    "previous_enabled": previous_enabled,
                    "enabled": configuration.enabled,
                },
            )

    state_label = "enabled" if configuration.enabled else "disabled"
    messages.success(request, f"SMS notifications are now {state_label}.")
    return redirect(_configuration_return_url(request, "sms"))


@login_required
@tenant_feature_required("guardian_communication")
@role_required(StaffRole.ADMIN)
@require_POST
def set_whatsapp_enabled_view(request):
    enabled_value = request.POST.get("enabled")
    if enabled_value not in {"true", "false"}:
        messages.error(
            request,
            "Choose whether WhatsApp notifications should be enabled or disabled.",
        )
        return redirect(_configuration_return_url(request, "whatsapp"))
    if enabled_value == "true":
        from core.services.whatsapp import whatsapp_configuration_errors

        errors = whatsapp_configuration_errors()
        if errors:
            messages.error(
                request,
                "WhatsApp cannot be enabled: " + " ".join(errors),
            )
            return redirect(_configuration_return_url(request, "whatsapp"))
        if (
            not settings.BACKGROUND_JOBS_ENABLED
            and not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
        ):
            messages.error(
                request,
                "Cannot enable WhatsApp while background jobs are disabled. "
                "Add a worker and Beat service first.",
            )
            return redirect(_configuration_return_url(request, "whatsapp"))

    with transaction.atomic():
        configuration, _created = (
            WhatsAppConfiguration.objects.select_for_update().get_or_create(pk=1)
        )
        previous_enabled = configuration.enabled
        configuration.enabled = enabled_value == "true"
        configuration.save(update_fields=["enabled", "updated_at"])
        if previous_enabled != configuration.enabled:
            state_label = "enabled" if configuration.enabled else "disabled"
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
                description=f"WhatsApp notifications {state_label}.",
                details={
                    "entity": "whatsapp_notifications",
                    "previous_enabled": previous_enabled,
                    "enabled": configuration.enabled,
                },
            )
    state_label = "enabled" if configuration.enabled else "disabled"
    messages.success(request, f"WhatsApp notifications are now {state_label}.")
    return redirect(_configuration_return_url(request, "whatsapp"))


def _receive_whatsapp_payload(payload: dict) -> None:
    """Hand each part of a verified webhook payload to the school that owns it."""
    from core.services.whatsapp import (
        school_schema_for_phone_number_id,
        sender_phone_number_id,
        split_webhook_payload,
    )
    from core.tasks import _tenant_context, process_whatsapp_webhook_payload_task

    for phone_number_id, part in split_webhook_payload(payload):
        tenant_schema = None
        if settings.TENANCY_ENABLED:
            tenant_schema = school_schema_for_phone_number_id(phone_number_id)
            if not tenant_schema:
                logger.warning(
                    "Ignored a WhatsApp webhook for unassigned number %r",
                    phone_number_id,
                )
                continue
            try:
                _tenant_context(tenant_schema)
            except ValueError:
                logger.warning(
                    "Ignored a WhatsApp webhook for inactive school %r", tenant_schema
                )
                continue
        elif phone_number_id and phone_number_id != (
            sender_phone_number_id() or phone_number_id
        ):
            continue
        if getattr(settings, "BACKGROUND_JOBS_ENABLED", False):
            process_whatsapp_webhook_payload_task.delay(
                payload=part, tenant_schema=tenant_schema
            )
        else:
            process_whatsapp_webhook_payload_task(
                payload=part, tenant_schema=tenant_schema
            )


@csrf_exempt
@require_http_methods(["GET", "POST"])
def whatsapp_webhook_view(request):
    if request.method == "GET":
        mode = request.GET.get("hub.mode", "")
        token = request.GET.get("hub.verify_token", "")
        challenge = request.GET.get("hub.challenge", "")
        expected = (getattr(settings, "WHATSAPP_VERIFY_TOKEN", "") or "").strip()
        if (
            mode == "subscribe"
            and expected
            and hmac.compare_digest(token.encode(), expected.encode())
            and challenge
        ):
            return HttpResponse(challenge, content_type="text/plain")
        return HttpResponseForbidden("Webhook verification failed.")

    from core.services.whatsapp import verify_webhook_signature

    if not verify_webhook_signature(
        request.body,
        request.headers.get("X-Hub-Signature-256", ""),
    ):
        return HttpResponseForbidden("Invalid webhook signature.")
    try:
        payload = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponseBadRequest("Invalid JSON payload.")
    if not isinstance(payload, dict):
        return HttpResponseBadRequest("Invalid webhook payload.")
    _receive_whatsapp_payload(payload)
    return HttpResponse("EVENT_RECEIVED", content_type="text/plain")


@login_required
@tenant_feature_required("guardian_communication")
@role_required(StaffRole.ADMIN)
@require_POST
def set_whatsapp_two_way_view(request):
    """Toggle automated two-way pre-defined parent help responses."""
    from core.services.whatsapp import is_whatsapp_available_for_current_tenant

    if not is_whatsapp_available_for_current_tenant():
        raise PermissionDenied("WhatsApp is not available for this school.")

    enabled_value = request.POST.get("two_way_enabled")
    if enabled_value not in {"true", "false"}:
        messages.error(
            request,
            "Choose whether two-way WhatsApp parent help should be enabled or disabled.",
        )
        return redirect(_configuration_return_url(request, "whatsapp_two_way"))

    with transaction.atomic():
        configuration, _created = (
            WhatsAppConfiguration.objects.select_for_update().get_or_create(pk=1)
        )
        previous_value = configuration.two_way_help_enabled
        configuration.two_way_help_enabled = enabled_value == "true"
        configuration.save(update_fields=["two_way_help_enabled", "updated_at"])
        if previous_value != configuration.two_way_help_enabled:
            state_label = "enabled" if configuration.two_way_help_enabled else "disabled"
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
                description=f"Two-way WhatsApp automated help {state_label}.",
                details={
                    "entity": "whatsapp_two_way_help",
                    "previous_enabled": previous_value,
                    "enabled": configuration.two_way_help_enabled,
                },
            )
    state_label = "enabled" if configuration.two_way_help_enabled else "disabled"
    messages.success(request, f"Two-way WhatsApp parent help is now {state_label}.")
    return redirect(_configuration_return_url(request, "whatsapp_two_way"))


@login_required
@tenant_feature_required("guardian_communication")
@role_required(StaffRole.ADMIN)
@require_POST
def set_whatsapp_welcome_view(request):
    """Save the greeting shown at the top of the WhatsApp parent help menu."""
    from core.services.whatsapp import is_whatsapp_available_for_current_tenant

    if not is_whatsapp_available_for_current_tenant():
        raise PermissionDenied("WhatsApp is not available for this school.")

    form = WhatsAppWelcomeForm(request.POST)
    if not form.is_valid():
        messages.error(request, " ".join(form.errors["welcome_message"]))
        return redirect(_configuration_return_url(request, "whatsapp_welcome"))

    welcome_message = form.cleaned_data["welcome_message"]
    with transaction.atomic():
        configuration, _created = (
            WhatsAppConfiguration.objects.select_for_update().get_or_create(pk=1)
        )
        previous_message = configuration.welcome_message
        if previous_message != welcome_message:
            configuration.welcome_message = welcome_message
            configuration.save(update_fields=["welcome_message", "updated_at"])
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
                description="WhatsApp welcome message updated.",
                details={
                    "entity": "whatsapp_welcome_message",
                    "previous": previous_message,
                    "welcome_message": welcome_message,
                },
            )
    messages.success(request, "WhatsApp welcome message saved.")
    return redirect(_configuration_return_url(request, "whatsapp_welcome"))


def _whatsapp_thread_context(
    conversation: WhatsAppConversation | None, user
) -> dict:
    from core.services.whatsapp import (
        match_guardian_and_active_students,
        school_help_topics,
    )

    if conversation is None:
        return {
            "selected_conversation": None,
            "thread_messages": [],
            "linked_students": [],
            "reply_form": WhatsAppStaffReplyForm(),
            "quick_topics": [],
            "whatsapp_enabled": WhatsAppConfiguration.is_enabled(),
        }

    thread_messages = list(
        conversation.messages.select_related("sent_by").order_by("created_at", "id")
    )
    _guardian, linked_students = match_guardian_and_active_students(
        conversation.phone_number
    )
    linked_students = [
        student
        for student in linked_students
        if can_access_campus(
            user,
            student.campus_id,
            fallback_campus_id=student.house.campus_id if student.house else None,
        )
    ]
    quick_topics = list(school_help_topics().filter(is_active=True))
    return {
        "selected_conversation": conversation,
        "thread_messages": thread_messages,
        "linked_students": linked_students,
        "reply_form": WhatsAppStaffReplyForm(),
        "quick_topics": quick_topics,
        "whatsapp_enabled": WhatsAppConfiguration.is_enabled(),
    }


@login_required
@tenant_feature_required("guardian_communication")
@role_required(*DOMESTIC_LEADERSHIP_ROLES)
def whatsapp_inbox_view(request):
    """Lightweight built-in WhatsApp parent help log and staff reply inbox."""
    from core.services.whatsapp import is_whatsapp_available_for_current_tenant

    if not is_whatsapp_available_for_current_tenant():
        raise PermissionDenied("WhatsApp Help is not available for this school.")

    active_filter = (request.GET.get("filter") or "all").strip()
    search_query = (request.GET.get("q") or "").strip()
    selected_id = (request.GET.get("conversation") or "").strip()

    visible_conversations = filter_whatsapp_conversations_by_campus(
        request.user, WhatsAppConversation.objects.all()
    )
    counts = visible_conversations.aggregate(
        total=Count("id"),
        needs_reply=Count("id", filter=Q(needs_staff_reply=True, is_resolved=False)),
        verified=Count("id", filter=Q(guardian__isnull=False)),
        unrecognized=Count("id", filter=Q(guardian__isnull=True)),
        resolved=Count("id", filter=Q(is_resolved=True)),
    )

    conversations_qs = visible_conversations.select_related(
        "guardian", "resolved_by"
    )
    if active_filter == "needs_reply":
        conversations_qs = conversations_qs.filter(
            needs_staff_reply=True, is_resolved=False
        )
    elif active_filter == "verified":
        conversations_qs = conversations_qs.filter(guardian__isnull=False)
    elif active_filter == "unrecognized":
        conversations_qs = conversations_qs.filter(guardian__isnull=True)
    elif active_filter == "resolved":
        conversations_qs = conversations_qs.filter(is_resolved=True)

    if search_query:
        named_students = filter_queryset_by_student_campus(
            request.user, Student.objects.filter(full_name__icontains=search_query)
        )
        conversations_qs = conversations_qs.filter(
            Q(phone_number__icontains=search_query)
            | Q(display_name__icontains=search_query)
            | Q(guardian__full_name__icontains=search_query)
            | Q(guardian__in=named_students.values("guardian"))
            | Q(guardian__in=named_students.values("secondary_guardian"))
        )

    conversations_page, _ = paginate_queryset(
        conversations_qs.order_by("-needs_staff_reply", "-last_inbound_at", "-updated_at"),
        request,
        page_parameter="page",
        per_page=25,
    )

    selected_conversation = None
    if selected_id:
        try:
            selected_conversation = visible_conversations.select_related(
                "guardian", "resolved_by"
            ).filter(pk=selected_id).first()
        except ValidationError:
            selected_conversation = None
    if selected_conversation is None and conversations_page.object_list:
        selected_conversation = conversations_page.object_list[0]

    thread_ctx = _whatsapp_thread_context(selected_conversation, request.user)
    if (
        request.headers.get("HX-Request") == "true"
        and request.GET.get("partial") == "thread"
    ):
        return render(
            request,
            "core/whatsapp/partials/thread_detail.html",
            thread_ctx,
        )

    context = {
        "conversations": conversations_page,
        "counts": counts,
        "active_filter": active_filter,
        "search_query": search_query,
        "active_tab": "whatsapp_inbox",
        **thread_ctx,
    }
    return render(request, "core/whatsapp/inbox.html", context)


@login_required
@tenant_feature_required("guardian_communication")
@role_required(*DOMESTIC_LEADERSHIP_ROLES)
@require_POST
def whatsapp_reply_view(request, pk):
    """Send a manual staff reply to a parent inside Meta's 24-hour service window."""
    from core.services.whatsapp import (
        is_whatsapp_available_for_current_tenant,
        send_staff_whatsapp_reply,
    )

    if not is_whatsapp_available_for_current_tenant():
        raise PermissionDenied("WhatsApp Help is not available for this school.")

    conversation = get_object_or_404(
        filter_whatsapp_conversations_by_campus(
            request.user, WhatsAppConversation.objects.all()
        ),
        pk=pk,
    )
    form = WhatsAppStaffReplyForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid reply message (max 2,000 characters).")
        return redirect(f"{reverse('core:whatsapp_inbox')}?conversation={conversation.pk}")

    try:
        send_staff_whatsapp_reply(
            conversation,
            request.user,
            form.cleaned_data["message"],
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(
            request,
            f"Reply queued for {conversation.contact_label}.",
        )
    return redirect(f"{reverse('core:whatsapp_inbox')}?conversation={conversation.pk}")


@login_required
@tenant_feature_required("guardian_communication")
@role_required(*DOMESTIC_LEADERSHIP_ROLES)
@require_POST
def whatsapp_resolve_conversation_view(request, pk):
    """Mark a WhatsApp parent help conversation as resolved or reopen it."""
    from core.services.whatsapp import (
        is_whatsapp_available_for_current_tenant,
        resolve_whatsapp_conversation,
    )

    if not is_whatsapp_available_for_current_tenant():
        raise PermissionDenied("WhatsApp Help is not available for this school.")

    conversation = get_object_or_404(
        filter_whatsapp_conversations_by_campus(
            request.user, WhatsAppConversation.objects.all()
        ),
        pk=pk,
    )
    reopen = request.POST.get("action") == "reopen"
    resolve_whatsapp_conversation(conversation, request.user, reopen=reopen)
    if reopen:
        messages.info(request, f"Reopened conversation with {conversation.contact_label}.")
    else:
        messages.success(request, f"Marked conversation with {conversation.contact_label} as resolved.")
    return redirect(f"{reverse('core:whatsapp_inbox')}?conversation={conversation.pk}")


@login_required
@role_required(StaffRole.ADMIN)
@require_POST
@tenant_feature_required("student_id_cards")
def create_student_id_export_view(request):
    """Queue a background export of all enrolled students' card images."""
    school_configuration = SchoolConfiguration.get_solo()
    layout = request.POST.get(
        "layout",
        school_configuration.student_id_default_layout,
    ).strip().lower()
    image_format = request.POST.get(
        "image_format",
        school_configuration.student_id_default_format,
    ).strip().upper()

    if layout not in STUDENT_ID_LAYOUTS:
        messages.error(request, "Choose a supported student ID card layout.")
        return redirect(_configuration_return_url(request, "student_id_export"))
    if image_format not in {
        StudentIDExport.ImageFormat.PNG,
        StudentIDExport.ImageFormat.JPEG,
    }:
        messages.error(request, "Choose PNG or JPEG format for the export.")
        return redirect(_configuration_return_url(request, "student_id_export"))

    export = StudentIDExport.objects.create(
        requested_by=request.user,
        layout=layout,
        image_format=image_format,
        status=StudentIDExport.Status.QUEUED,
        expires_at=timezone.now() + timezone.timedelta(days=7),
    )

    public_origin = request.build_absolute_uri("/").rstrip("/")
    if settings.TENANCY_ENABLED:
        generate_student_id_export.delay(
            str(export.pk),
            public_origin,
            tenant_schema=request.tenant.schema_name,
        )
    else:
        generate_student_id_export.delay(str(export.pk), public_origin)
    messages.success(
        request, "Student ID export queued. It will be generated in the background."
    )
    return redirect(_configuration_return_url(request, "student_id_export"))


@login_required
@role_required(StaffRole.ADMIN)
@tenant_feature_required("student_id_cards")
def download_student_id_export_view(request, export_id):
    """Serve the generated student ID export ZIP for the admin user."""
    export = get_object_or_404(StudentIDExport, pk=export_id, requested_by=request.user)
    if timezone.now() >= export.expires_at:
        messages.error(
            request, "The selected export has expired and is no longer available."
        )
        return redirect("core:configuration")
    if export.status != StudentIDExport.Status.COMPLETED:
        messages.error(request, "The selected export is not ready for download yet.")
        return redirect("core:configuration")

    from .services.student_id_images import (
        student_id_export_name,
        student_id_export_storage,
    )

    storage = student_id_export_storage()
    archive_name = student_id_export_name(export.archive_name)
    if not storage.exists(archive_name):
        messages.error(request, "The requested export archive could not be found.")
        return redirect("core:configuration")

    response = FileResponse(storage.open(archive_name, "rb"))
    response["Content-Type"] = "application/zip"
    response["Content-Disposition"] = f'attachment; filename="{export.archive_name}"'
    return response


# ---------------------------------------------------------------------------
# Full P1 operational workflows
# ---------------------------------------------------------------------------


@login_required
@role_required(*EXEAT_APPROVAL_ROLES)
@require_http_methods(["GET", "POST"])
@tenant_feature_required("exeat_gate")
def exeat_reschedule_view(request, pk):
    """Change an approved/pending pass's travel window with an audit trail."""
    exeat = get_object_or_404(
        filter_exeats_for_user(
            request.user,
            Exeat.objects.select_related("student__house", "movement"),
        ),
        pk=pk,
    )
    if not can_approve_exeat_check(request.user, exeat):
        return HttpResponseForbidden(
            "You do not have jurisdiction to reschedule this pass."
        )
    if exeat.status not in (Exeat.Status.PENDING, Exeat.Status.APPROVED):
        messages.error(
            request,
            "Only pending or approved passes can be rescheduled.",
        )
        return redirect("core:exeat_detail", pk=exeat.pk)
    form = ExeatRescheduleForm(
        request.POST or None,
        exeat=exeat,
    )
    if request.method == "POST" and form.is_valid():
        try:
            reschedule_exeat(
                exeat,
                new_departure=form.cleaned_data["expected_departure"],
                new_return=form.cleaned_data["expected_return"],
                reason=form.cleaned_data["reason"],
                actor=request.user,
            )
        except (ValueError, ValidationError) as error:
            messages.error(request, str(error))
        else:
            exeat.refresh_from_db()
            schedule_note = ""
            if exeat.status == Exeat.Status.PENDING:
                if not exeat.guardian_decision and not exeat.guardian_decision_token_hash:
                    if guardian_decision_origin(request):
                        try:
                            _, deliveries = reissue_guardian_decision_link(
                                exeat, request, actor=request.user
                            )
                        except GuardianDecisionError:
                            pass
                        else:
                            channel_label = _delivery_channel_label(deliveries)
                            if channel_label:
                                schedule_note = (
                                    f" A new guardian consent link has been queued via {channel_label} "
                                    "for the updated schedule."
                                )
                            else:
                                schedule_note = (
                                    " A new guardian consent link was generated for the "
                                    "updated schedule."
                                )
                elif not exeat.guardian_decision and exeat.guardian_decision_token_hash:
                    schedule_note = (
                        " The existing guardian consent link expiry was updated for "
                        "the new departure window."
                    )
                elif exeat.guardian_decision:
                    messages.warning(
                        request,
                        "Note: the guardian already recorded a response under the previous "
                        "schedule. An Administrator or Senior Housemaster can update that "
                        "decision by phone if needed.",
                    )
            messages.success(
                request,
                f"Schedule updated for {exeat.exeat_number}. The previous "
                f"window is preserved in the schedule-change history.{schedule_note}",
            )
            return redirect("core:exeat_detail", pk=exeat.pk)
    return render(
        request,
        "core/exeats/reschedule.html",
        {"exeat": exeat, "form": form},
    )


@login_required
@role_required(*EXEAT_OVERRIDE_ROLES)
@require_http_methods(["GET", "POST"])
@tenant_feature_required("exeat_gate")
def exeat_override_view(request, pk):
    """Approve a pending pass through the emergency/medical override path."""
    exeat = get_object_or_404(
        filter_exeats_for_user(
            request.user,
            Exeat.objects.select_related("student__house"),
        ),
        pk=pk,
    )
    if not can_approve_exeat_check(request.user, exeat):
        return HttpResponseForbidden(
            "You do not have jurisdiction to authorize this pass."
        )
    if exeat.status != Exeat.Status.PENDING:
        messages.info(request, "Only pending passes can use an override.")
        return redirect("core:exeat_detail", pk=exeat.pk)
    active_pass, student_is_out = other_active_pass(exeat)
    form = EmergencyOverrideForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            _, review = approve_with_override(
                exeat,
                actor=request.user,
                reason=form.cleaned_data["reason"],
            )
        except (ValueError, ValidationError) as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                f"{exeat.exeat_number} was approved through the override path. "
                f"A review is due by {timezone.localtime(review.due_at):%d %b %Y, %H:%M}."
                + (
                    f" Unused pass {active_pass.exeat_number} was cancelled."
                    if active_pass
                    else ""
                ),
            )
            return redirect("core:exeat_detail", pk=exeat.pk)
    return render(
        request,
        "core/exeats/override.html",
        {
            "exeat": exeat,
            "form": form,
            "active_pass": active_pass,
            "student_is_out": student_is_out,
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*DOMESTIC_LEADERSHIP_ROLES)
def exeat_review_queue_view(request):
    """Show pending emergency/medical reviews and recent decisions."""
    reviews = filter_queryset_by_student_campus(
        request.user, ExeatReview.objects.all(), "exeat__student"
    )
    pending = (
        limit_to_second_approvals(
            request.user,
            reviews.filter(status=ExeatReview.Status.PENDING),
            "authorized_by",
        )
        .select_related(
            "exeat",
            "exeat__student",
            "exeat__student__house",
            "authorized_by",
        )
        .order_by("due_at")
    )
    recent = (
        reviews.exclude(status=ExeatReview.Status.PENDING)
        .select_related("exeat", "exeat__student", "reviewed_by")
        .order_by("-reviewed_at")[:20]
    )
    return render(
        request,
        "core/exeats/reviews.html",
        {
            "pending_reviews": pending,
            "recent_reviews": recent,
            "overdue_count": sum(review.is_overdue for review in pending),
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*DOMESTIC_LEADERSHIP_ROLES)
@require_http_methods(["GET", "POST"])
def exeat_review_decision_view(request, review_pk):
    """Record the independent post-hoc decision on an emergency/medical review."""
    review = get_object_or_404(
        filter_queryset_by_student_campus(
            request.user,
            ExeatReview.objects.select_related(
                "exeat",
                "exeat__student",
                "authorized_by",
                "reviewed_by",
            ),
            "exeat__student",
        ),
        pk=review_pk,
    )
    if lacks_final_say(request.user) and not can_give_second_approval(
        request.user, review.authorized_by
    ):
        raise PermissionDenied("Only the Headmaster can review this case.")
    form = ExeatReviewDecisionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            decide_exeat_review(
                review,
                reviewer=request.user,
                outcome=form.cleaned_data["outcome"],
                notes=form.cleaned_data["review_notes"],
            )
        except (ValueError, ValidationError) as error:
            messages.error(request, str(error))
        else:
            messages.success(request, "The exeat review has been recorded.")
            return redirect("core:exeat_review_queue")
    return render(
        request,
        "core/exeats/review_decision.html",
        {"review": review, "form": form},
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
def gate_duty_assignments_view(request):
    """Manage time-bound gate shifts and temporary cover."""
    form = GateDutyAssignmentForm(request.POST or None)
    # The model requires an approver before it can pass full_clean(), which the
    # ModelForm runs during is_valid(). Set it before validation, not after.
    form.instance.approved_by = request.user
    if request.method == "POST" and form.is_valid():
        assignment = form.save(commit=False)
        assignment.approved_by = request.user
        try:
            assignment.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.GATE_DUTY_CHANGED,
                target_type="GateDutyAssignment",
                target_id=assignment.pk,
                summary=(
                    f"Gate duty for {assignment.user} at {assignment.gate_name} "
                    f"from {assignment.starts_at} to {assignment.ends_at}"
                ),
            )
            messages.success(request, "Gate duty assignment created.")
            return redirect("core:gate_duty_assignments")
    assignments = GateDutyAssignment.objects.select_related(
        "user", "approved_by"
    ).order_by("-starts_at")[:100]
    return render(
        request,
        "core/operations/gate_duty.html",
        {
            "form": form,
            "assignments": assignments,
            "enforcement_enabled": gate_duty_enforcement_enabled(),
            "active_assignments": [
                assignment for assignment in assignments if assignment.is_active_at()
            ],
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*ADMIN_ROLES)
@require_POST
def gate_duty_cancel_view(request, assignment_pk):
    assignment = get_object_or_404(GateDutyAssignment, pk=assignment_pk)
    assignment.cancelled_at = timezone.now()
    assignment.cancelled_by = request.user
    assignment.save()
    AuditEvent.record(
        actor=request.user,
        action=AuditEvent.Action.GATE_DUTY_CHANGED,
        target_type="GateDutyAssignment",
        target_id=assignment.pk,
        summary=f"Cancelled gate duty for {assignment.user}",
    )
    messages.info(request, "Gate duty assignment cancelled.")
    return redirect("core:gate_duty_assignments")


@login_required
@tenant_feature_required("movement_safety")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
def late_return_incidents_view(request):
    """Review late-return incidents and record investigation outcomes."""
    exeat_id = request.GET.get("exeat", "").strip()
    if exeat_id:
        try:
            exeat_pk = uuid.UUID(exeat_id)
        except ValueError as error:
            raise Http404("Exeat not found.") from error
        exeat = get_object_or_404(
            filter_exeats_for_user(request.user, Exeat.objects.all()),
            pk=exeat_pk,
        )
        return redirect("core:exeat_detail", pk=exeat.pk)

    incidents = LateReturnIncident.objects.select_related(
        "student",
        "student__house",
        "exeat",
        "owner",
        "resolved_by",
    )
    incidents = filter_queryset_by_house(
        request.user,
        incidents,
        "student__house_id",
    )
    open_count = incidents.filter(
        status__in=(
            LateReturnIncident.Status.OPEN,
            LateReturnIncident.Status.INVESTIGATING,
        )
    ).count()
    status_filter = request.GET.get("status", "open").strip()
    if status_filter == "open":
        incidents = incidents.filter(
            status__in=(
                LateReturnIncident.Status.OPEN,
                LateReturnIncident.Status.INVESTIGATING,
            )
        )
    elif status_filter:
        incidents = incidents.filter(status=status_filter)
    return render(
        request,
        "core/operations/late_returns.html",
        {
            "incidents": incidents.order_by("-detected_at")[:200],
            "status_filter": status_filter,
            "open_count": open_count,
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
@require_http_methods(["GET", "POST"])
def late_return_incident_resolve_view(request, incident_pk):
    incident = get_object_or_404(
        filter_queryset_by_house(
            request.user,
            LateReturnIncident.objects.select_related("student", "exeat"),
            "student__house_id",
        ),
        pk=incident_pk,
    )
    form = LateReturnIncidentResolutionForm(
        request.POST or None,
    )
    is_htmx = bool(
        request.headers.get("HX-Request") and not request.headers.get("HX-Boosted")
    )
    if request.method == "POST" and form.is_valid():
        try:
            resolve_late_return_incident(
                incident,
                actor=request.user,
                resolution=form.cleaned_data["resolution"],
                status=form.cleaned_data["status"],
            )
        except (ValueError, ValidationError) as error:
            if is_htmx:
                form.add_error(None, str(error))
            else:
                messages.error(request, str(error))
        else:
            if is_htmx:
                response = HttpResponse(status=204)
                response["HX-Trigger"] = json.dumps(
                    {
                        "incidentSaved": True,
                        "showToast": {
                            "message": "Late-return investigation updated.",
                            "level": "success",
                        },
                    }
                )
                return response
            messages.success(request, "Late-return investigation updated.")
            return redirect("core:late_return_incidents")

    template = (
        "core/operations/partials/late_return_modal.html"
        if is_htmx or request.GET.get("modal") == "1"
        else "core/operations/late_return_resolve.html"
    )
    return render(
        request,
        template,
        {"incident": incident, "form": form, "is_modal": is_htmx or request.GET.get("modal") == "1"},
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(*ROLL_CALL_ROLES)
@require_http_methods(["GET", "POST"])
def roll_call_correction_request_view(request, entry_pk):
    entry = get_object_or_404(
        filter_queryset_by_roll_call_dormitory(
            request.user,
            RollCallEntry.objects.select_related(
                "session",
                "student",
                "student__house",
            ),
            "session__dormitory_id",
        ),
        pk=entry_pk,
    )
    if (
        entry.session.status
        not in (
            RollCallSession.Status.COMPLETED,
            RollCallSession.Status.EXPIRED,
        )
        and not entry.session.is_expired
    ):
        messages.error(
            request,
            "Use the normal attendance controls while this roll call is open.",
        )
        return redirect("core:roll_call_sessions")
    form = RollCallCorrectionRequestForm(
        request.POST or None,
        entry=entry,
    )
    if request.method == "POST" and form.is_valid():
        try:
            request_roll_call_correction(
                entry,
                requested_status=form.cleaned_data["requested_status"],
                requested_remarks=form.cleaned_data["requested_remarks"],
                reason=form.cleaned_data["reason"],
                evidence=form.cleaned_data["evidence"],
                actor=request.user,
            )
        except (ValueError, ValidationError, IntegrityError) as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                "Correction request submitted for independent approval.",
            )
            profile = get_user_profile(request.user)
            if profile and profile.role == StaffRole.HOUSE_TUTOR:
                correction = RollCallCorrection.objects.get(
                    entry=entry,
                    requested_by=request.user,
                    status=RollCallCorrection.Status.PENDING,
                )
                return redirect(
                    "core:roll_call_correction_review",
                    correction_pk=correction.pk,
                )
            return redirect("core:roll_call_corrections")
    return render(
        request,
        "core/operations/correction_request.html",
        {"entry": entry, "form": form},
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(
    *SCHOOL_WIDE_BOARDING_ROLES,
    StaffRole.HOUSEMASTER,
)
def roll_call_corrections_view(request):
    corrections = RollCallCorrection.objects.select_related(
        "entry",
        "entry__student",
        "entry__session",
        "requested_by",
        "reviewed_by",
    )
    corrections = filter_queryset_by_roll_call_dormitory(
        request.user,
        corrections,
        "entry__session__dormitory_id",
    )
    return render(
        request,
        "core/operations/corrections.html",
        {
            "pending_corrections": corrections.filter(
                status__in=(
                    RollCallCorrection.Status.PENDING,
                    RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
                )
            ),
            "recent_corrections": corrections.exclude(
                status__in=(
                    RollCallCorrection.Status.PENDING,
                    RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
                )
            )[:100],
        },
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(
    *ROLL_CALL_ROLES,
)
@require_http_methods(["GET", "POST"])
def roll_call_correction_review_view(request, correction_pk):
    corrections = RollCallCorrection.objects.select_related(
        "entry",
        "entry__student",
        "entry__session",
        "requested_by",
        "reviewed_by",
    )
    corrections = filter_queryset_by_campus(
        request.user, corrections, "entry__session__house__campus_id"
    )
    profile = get_user_profile(request.user)
    if not request.user.is_superuser and not (
        profile and profile.role in SCHOOL_WIDE_BOARDING_ROLES
    ):
        house = get_house_scope(request.user)
        if house is not None:
            corrections = corrections.filter(
                Q(entry__session__house_id=house.pk)
                | Q(entry__student__house_id=house.pk)
            )
        else:
            corrections = filter_queryset_by_roll_call_dormitory(
                request.user,
                corrections,
                "entry__session__dormitory_id",
            )
        if profile and profile.role == StaffRole.HOUSE_TUTOR:
            corrections = corrections.filter(requested_by=request.user)
    correction = get_object_or_404(corrections, pk=correction_pk)
    profile = get_user_profile(request.user)
    can_decide = bool(
        correction.status
        in (
            RollCallCorrection.Status.PENDING,
            RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
        )
        and correction.requested_by_id != request.user.pk
        and (
            request.user.is_superuser
            or (
                profile
                and (
                    profile.is_admin
                    or profile.is_domestic_head
                    or profile.is_senior_housemaster
                )
            )
        )
    )
    can_cancel = bool(
        correction.status
        in (
            RollCallCorrection.Status.PENDING,
            RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
        )
        and (
            request.user.is_superuser
            or correction.requested_by_id == request.user.pk
            or (
                profile
                and profile.role in SCHOOL_WIDE_BOARDING_ROLES
            )
        )
    )
    if request.method == "POST":
        if not can_decide:
            return HttpResponseForbidden(
                "Only a Senior Housemaster or Headmaster can decide corrections."
            )
        try:
            review_roll_call_correction(
                correction,
                reviewer=request.user,
                approve=request.POST.get("decision") == "approve",
                review_note=request.POST.get("review_note", ""),
            )
        except (ValueError, ValidationError) as error:
            messages.error(request, str(error))
        else:
            messages.success(request, "Correction decision recorded.")
            return redirect("core:roll_call_corrections")
    return render(
        request,
        "core/operations/correction_review.html",
        {
            "correction": correction,
            "can_decide": can_decide,
            "can_cancel": can_cancel,
        },
    )


@login_required
@tenant_feature_required("boarding_management")
@role_required(*ROLL_CALL_ROLES)
@require_POST
def roll_call_correction_cancel_view(request, correction_pk):
    corrections = RollCallCorrection.objects.select_related(
        "entry",
        "entry__student",
        "entry__session",
        "requested_by",
    )
    corrections = filter_queryset_by_campus(
        request.user, corrections, "entry__session__house__campus_id"
    )
    profile = get_user_profile(request.user)
    if not request.user.is_superuser and not (
        profile and profile.role in SCHOOL_WIDE_BOARDING_ROLES
    ):
        corrections = filter_queryset_by_roll_call_dormitory(
            request.user,
            corrections,
            "entry__session__dormitory_id",
        )
        if profile and profile.role == StaffRole.HOUSE_TUTOR:
            corrections = corrections.filter(requested_by=request.user)
    correction = get_object_or_404(corrections, pk=correction_pk)
    try:
        cancel_roll_call_correction(
            correction,
            actor=request.user,
            reason=request.POST.get("reason", ""),
        )
    except RollCallCorrectionError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Correction request cancelled.")
    return redirect(
        "core:roll_call_correction_review",
        correction_pk=correction.pk,
    )


@csrf_exempt
@require_POST
def sms_inbound_webhook_view(request):
    expected = (getattr(settings, "SMS_WEBHOOK_SECRET", "") or "").strip()
    if not expected:
        return HttpResponse("SMS webhook is not configured.", status=503)

    scheme, separator, supplied = request.headers.get(
        "Authorization", ""
    ).partition(" ")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not hmac.compare_digest(supplied, expected)
    ):
        return HttpResponseForbidden("Invalid webhook token.")

    try:
        payload = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponseBadRequest("Invalid JSON payload.")
    if not isinstance(payload, dict):
        return HttpResponseBadRequest("Invalid JSON payload.")

    sender_phone = payload.get("sender_phone")
    message_text = payload.get("message_text")
    if not isinstance(sender_phone, str) or not isinstance(message_text, str):
        return HttpResponseBadRequest(
            "sender_phone and message_text must be strings."
        )
    try:
        result = process_inbound_sms_keyword(
            sender_phone=sender_phone,
            message_text=message_text,
        )
    except ValidationError as error:
        return HttpResponseBadRequest(str(error))
    return JsonResponse({"status": result})


@dialog_form
@login_required
@tenant_feature_required("boarding_management")
@role_required(*DOMESTIC_LEADERSHIP_ROLES)
@require_http_methods(["GET", "POST"])
def dormitory_capacity_exceptions_view(request):
    if lacks_final_say(request.user):
        raise PermissionDenied("Only the Headmaster can approve extra beds.")
    can_configure = has_entitled_role(request.user, *ADMIN_ROLES)
    form = DormitoryCapacityExceptionForm(request.POST or None)
    form.instance.approved_by = request.user
    form.fields["dormitory"].queryset = filter_queryset_by_campus(
        request.user, form.fields["dormitory"].queryset, "house__campus_id"
    )
    if request.method == "POST" and form.is_valid():
        exception = form.save(commit=False)
        exception.approved_by = request.user
        try:
            exception.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.DORMITORY_CAPACITY_EXCEPTION,
                target_type="DormitoryCapacityException",
                target_id=exception.pk,
                summary=(
                    f"{exception.dormitory} may hold "
                    f"{exception.additional_capacity} extra boarder(s) until "
                    f"{exception.ends_at}"
                ),
            )
            messages.success(request, "Time-bound capacity exception recorded.")
            next_url = request.POST.get("next")
            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            if not can_configure:
                return redirect("core:dormitory_capacity_exceptions")
            return redirect(_configuration_return_url(request, "capacity_exception"))
    # Domestic Heads cannot open Configuration, so they stay on this page.
    if request.method == "POST" and can_configure:
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(
                    request,
                    error if field == "__all__" else f"{form.fields[field].label}: {error}",
                )
        return redirect(_configuration_return_url(request, "capacity_exception"))
    now = timezone.now()
    exceptions = filter_queryset_by_campus(
        request.user,
        DormitoryCapacityException.objects.select_related(
            "dormitory",
            "dormitory__house",
            "approved_by",
        ),
        "dormitory__house__campus_id",
    )
    return render(
        request,
        "core/operations/capacity_exceptions.html",
        {
            "form": form,
            "active_exceptions": exceptions.filter(
                cancelled_at__isnull=True,
                starts_at__lte=now,
                ends_at__gte=now,
            ),
            "upcoming_exceptions": exceptions.filter(
                cancelled_at__isnull=True,
                starts_at__gt=now,
            )[:50],
            "recent_exceptions": exceptions.order_by("-starts_at")[:50],
        },
    )


def _save_admission_number_settings(request):
    """Save how new students are numbered (D44)."""
    form = AdmissionNumberForm(request.POST, instance=SchoolConfiguration.get_solo())
    previous = {name: getattr(form.instance, name) for name in form.fields}
    if form.is_valid():
        school = form.save()
        ConfigurationAuditLog.objects.create(
            actor=request.user,
            event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
            description="Admission number settings updated.",
            details={
                "previous": previous,
                "current": {name: getattr(school, name) for name in form.fields},
            },
        )
        messages.success(request, "Admission number settings saved.")
    for field, errors in form.errors.items():
        for error in errors:
            messages.error(
                request,
                error if field == "__all__" else f"{form.fields[field].label}: {error}",
            )
    return redirect(_configuration_return_url(request, "school_identity"))


@dialog_form
@login_required
@role_required(StaffRole.ADMIN)
@require_http_methods(["GET", "POST"])
def school_identity_settings_view(request):
    if request.POST.get("settings_part") == "admission_numbers":
        return _save_admission_number_settings(request)
    school_configuration = SchoolConfiguration.get_solo()
    previous = {
        "name": school_configuration.name,
        "short_name": school_configuration.short_name,
        "address": school_configuration.address,
        "contact_number": school_configuration.contact_number,
        "legal_name": school_configuration.legal_name,
        "school_code": school_configuration.school_code,
        "ges_code": school_configuration.ges_code,
        "enabled_levels": school_configuration.enabled_levels,
        "ownership_category": school_configuration.ownership_category,
        "residency_mode": school_configuration.residency_mode,
        "timezone": school_configuration.timezone,
        "currency": school_configuration.currency,
        "language_code": school_configuration.language_code,
        "locale": school_configuration.locale,
        "exeat_allowed_start_hour": school_configuration.exeat_allowed_start_hour,
        "exeat_allowed_end_hour": school_configuration.exeat_allowed_end_hour,
        "gate_departure_grace_minutes": (
            school_configuration.gate_departure_grace_minutes
        ),
        "show_jhs_class_position": school_configuration.show_jhs_class_position,
        "logo": bool(school_configuration.logo),
    }
    form = SchoolIdentityForm(
        request.POST or None,
        request.FILES or None,
        instance=school_configuration,
    )
    if request.method == "POST" and form.is_valid():
        identity = form.save()
        changed = {
            "name": identity.name,
            "short_name": identity.short_name,
            "address": identity.address,
            "contact_number": identity.contact_number,
            "legal_name": identity.legal_name,
            "school_code": identity.school_code,
            "ges_code": identity.ges_code,
            "enabled_levels": identity.enabled_levels,
            "ownership_category": identity.ownership_category,
            "residency_mode": identity.residency_mode,
            "timezone": identity.timezone,
            "currency": identity.currency,
            "language_code": identity.language_code,
            "locale": identity.locale,
            "exeat_allowed_start_hour": identity.exeat_allowed_start_hour,
            "exeat_allowed_end_hour": identity.exeat_allowed_end_hour,
            "gate_departure_grace_minutes": identity.gate_departure_grace_minutes,
            "show_jhs_class_position": identity.show_jhs_class_position,
            "logo": bool(identity.logo),
        }
        ConfigurationAuditLog.objects.create(
            actor=request.user,
            event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
            description="School identity settings updated.",
            details={"previous": previous, "current": changed},
        )
        messages.success(request, "School identity updated.")
        return redirect(_configuration_return_url(request, "school_identity"))
    if request.method == "POST":
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(request, error if field == "__all__" else f"{form.fields[field].label}: {error}")
    return redirect(_configuration_return_url(request, "school_identity"))


@dialog_form
@login_required
@role_required(StaffRole.ADMIN)
@school_level_required("movement_safety")
@require_http_methods(["GET", "POST"])
def operational_settings_view(request):
    settings_instance = get_operational_settings()
    form = OperationalSettingsForm(
        request.POST or None,
        instance=settings_instance,
    )
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        updated.updated_by = request.user
        try:
            updated.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Operational settings updated.")
            return redirect(_configuration_return_url(request, "operational_settings"))
    if request.method == "POST":
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(
                    request,
                    error if field == "__all__" else f"{form.fields[field].label}: {error}",
                )
        return redirect(_configuration_return_url(request, "operational_settings"))
    return render(
        request,
        "core/operations/settings.html",
        {"form": form, "settings": settings_instance},
    )


@login_required
def notifications_view(request):
    notification_queryset = request.user.staff_notifications.select_related(
        "user"
    ).order_by("-created_at")
    unread = notification_queryset.filter(read_at__isnull=True)
    if request.method == "POST":
        if request.POST.get("action") == "read_all":
            unread.update(read_at=timezone.now())
            messages.success(request, "All notifications marked as read.")
        return redirect("core:notifications")
    notifications = list(notification_queryset[:200])
    late_return_exeats = {
        match.group(1)
        for notification in notifications
        if (
            notification.kind == StaffNotification.Kind.LATE_RETURN
            and notification.title == "Late-return incident opened"
            and (match := re.search(r"\((EXT-[^()]+)\)", notification.message))
        )
    }
    active_late_return_exeats = set(
        LateReturnIncident.objects.filter(
            exeat__exeat_number__in=late_return_exeats,
            status__in=(
                LateReturnIncident.Status.OPEN,
                LateReturnIncident.Status.INVESTIGATING,
            ),
        ).values_list("exeat__exeat_number", flat=True)
    )
    for notification in notifications:
        notification.can_open = bool(notification.url)
        if (
            notification.kind == StaffNotification.Kind.LATE_RETURN
            and notification.title == "Late-return incident opened"
        ):
            match = re.search(r"\((EXT-[^()]+)\)", notification.message)
            notification.can_open = bool(
                match and match.group(1) in active_late_return_exeats
            )
    return render(
        request,
        "core/notifications.html",
        {
            "notifications": notifications,
            "unread_count": unread.count(),
        },
    )


@login_required
@require_POST
def notification_read_view(request, notification_pk):
    notification = get_object_or_404(
        StaffNotification,
        pk=notification_pk,
        user=request.user,
    )
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at", "updated_at"])
        invalidate_header_context_cache(request.user, request=request)
    if (
        notification.kind == StaffNotification.Kind.LATE_RETURN
        and notification.title == "Late-return incident opened"
        and notification.url == reverse("core:late_return_incidents")
    ):
        exeat_number = re.search(r"\((EXT-[^()]+)\)", notification.message)
        if exeat_number:
            exeat = (
                filter_exeats_for_user(request.user, Exeat.objects.all())
                .filter(exeat_number=exeat_number.group(1))
                .first()
            )
            if exeat:
                incident = LateReturnIncident.objects.filter(
                    exeat_id=exeat.pk
                ).first()
                if incident:
                    return redirect(
                        "core:late_return_incident_resolve",
                        incident_pk=incident.pk,
                    )
                return redirect("core:exeat_detail", pk=exeat.pk)
    if notification.url and url_has_allowed_host_and_scheme(
        notification.url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(notification.url)
    return redirect("core:notifications")


def _dispute_case_form(request):
    form = DisputeCaseForm(request.POST or None)
    form.fields["student"].queryset = filter_queryset_by_house(
        request.user,
        Student.objects.filter(
            status__in=ACTIVE_ENROLLMENT_STATUSES,
        ),
        "house_id",
    )
    exeats = filter_exeats_for_user(
        request.user,
        Exeat.objects.select_related("student"),
    )
    roll_calls = filter_queryset_by_house(
        request.user,
        RollCallEntry.objects.select_related("student", "session"),
        "session__house_id",
        campus_lookup="session__house__campus_id",
    )
    selected_student = None
    if request.method == "POST":
        try:
            selected_student = form.fields["student"].to_python(
                request.POST.get("student")
            )
        except ValidationError:
            pass
    form.fields["exeat"].queryset = (
        exeats.filter(student=selected_student)
        if selected_student
        else exeats.none()
    )
    form.fields["exeat"].widget.attrs["data-exeats-url"] = reverse(
        "core:dispute_exeats"
    )
    form.fields["roll_call_entry"].queryset = (
        roll_calls.filter(student=selected_student)
        if selected_student
        else roll_calls.none()
    )
    form.fields["roll_call_entry"].widget.attrs["data-entries-url"] = reverse(
        "core:dispute_roll_call_entries"
    )
    return form


def _render_dispute_cases(request, *, form=None, open_modal=False):
    """Render the register and its create dialog with consistent house scope."""
    disputes = DisputeCase.objects.select_related(
        "student",
        "student__house",
        "exeat",
        "roll_call_entry",
        "raised_by",
        "assigned_to",
        "resolved_by",
    )
    disputes = filter_queryset_by_house(
        request.user,
        disputes,
        "student__house_id",
    )
    total_count = disputes.count()
    open_count = disputes.filter(status=DisputeCase.Status.OPEN).count()
    under_review_count = disputes.filter(
        status=DisputeCase.Status.UNDER_REVIEW
    ).count()
    resolved_count = disputes.filter(status=DisputeCase.Status.RESOLVED).count()

    status_filter = request.GET.get("status", "").strip()
    if status_filter == "waiting":
        disputes = disputes.filter(status__in=DISPUTES_WAITING)
    elif status_filter:
        disputes = disputes.filter(status=status_filter)
    return render(
        request,
        "core/operations/disputes.html",
        {
            "disputes": disputes[:200],
            "status_filter": status_filter,
            "total_count": total_count,
            "open_count": open_count,
            "under_review_count": under_review_count,
            "resolved_count": resolved_count,
            "form": form if form is not None else _dispute_case_form(request),
            "open_dispute_modal": open_modal,
            "include_supporting_record": (
                request.POST.get("include_supporting_record") == "1"
            ),
            "dispute_modal_action": f"{reverse('core:dispute_create')}?modal=1",
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*DISPUTE_ROLES)
def dispute_cases_view(request):
    """List formal disputes, scoped to the user's house where applicable."""
    return _render_dispute_cases(request)


@login_required
@tenant_feature_required("movement_safety")
@role_required(*DISPUTE_ROLES)
@require_http_methods(["GET", "POST"])
def dispute_create_view(request):
    form = _dispute_case_form(request)
    modal_requested = request.GET.get("modal") == "1"
    if request.method == "POST" and form.is_valid():
        try:
            dispute = open_dispute(
                student=form.cleaned_data["student"],
                category=form.cleaned_data["category"],
                details=form.cleaned_data["details"],
                actor=request.user,
                exeat=form.cleaned_data.get("exeat"),
                roll_call_entry=form.cleaned_data.get("roll_call_entry"),
            )
        except (ValidationError, ValueError) as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                f"Dispute {dispute.reference} recorded for independent review.",
            )
            return redirect("core:dispute_detail", pk=dispute.pk)
    if modal_requested:
        return _render_dispute_cases(
            request,
            form=form,
            open_modal=True,
        )
    return render(
        request,
        "core/operations/dispute_create.html",
        {
            "form": form,
            "include_supporting_record": (
                request.POST.get("include_supporting_record") == "1"
            ),
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*DISPUTE_ROLES)
@require_GET
def dispute_roll_call_entries_view(request):
    raw_student_id = request.GET.get("student")
    if not raw_student_id:
        return JsonResponse({"error": "Choose a student first."}, status=400)
    try:
        student_pk = Student._meta.pk.to_python(raw_student_id)
    except (TypeError, ValueError, ValidationError):
        return JsonResponse({"error": "Choose a valid student."}, status=400)
    student = (
        filter_queryset_by_house(
            request.user,
            Student.objects.filter(status__in=ACTIVE_ENROLLMENT_STATUSES),
            "house_id",
        )
        .filter(pk=student_pk)
        .first()
    )
    if student is None:
        return JsonResponse(
            {"error": "Student is not available for roll-call selection."},
            status=404,
        )
    entries = filter_queryset_by_house(
        request.user,
        RollCallEntry.objects.filter(student=student)
        .select_related("session")
        .prefetch_related("absence_follow_ups"),
        "session__house_id",
        campus_lookup="session__house__campus_id",
    )
    return JsonResponse(
        {
            "results": [
                {
                    "id": str(entry.pk),
                    "text": (
                        f"{entry.session.get_session_type_display()} · "
                        f"{entry.session.date:%d %b %Y} · "
                        f"{entry.status_label}"
                    ),
                }
                for entry in entries
            ]
        }
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*DISPUTE_ROLES)
@require_GET
def dispute_exeats_view(request):
    raw_student_id = request.GET.get("student")
    if not raw_student_id:
        return JsonResponse({"error": "Choose a student first."}, status=400)
    try:
        student_pk = Student._meta.pk.to_python(raw_student_id)
    except (TypeError, ValueError, ValidationError):
        return JsonResponse({"error": "Choose a valid student."}, status=400)
    student = (
        filter_queryset_by_house(
            request.user,
            Student.objects.filter(status__in=ACTIVE_ENROLLMENT_STATUSES),
            "house_id",
        )
        .filter(pk=student_pk)
        .first()
    )
    if student is None:
        return JsonResponse(
            {"error": "Student is not available for exeat selection."},
            status=404,
        )
    exeats = filter_exeats_for_user(
        request.user,
        Exeat.objects.filter(student=student),
    )
    return JsonResponse(
        {
            "results": [
                {
                    "id": str(exeat.pk),
                    "text": (
                        f"{exeat.exeat_number} · "
                        f"{exeat.get_exeat_type_display()} · "
                        f"{exeat.get_status_display()}"
                    ),
                }
                for exeat in exeats
            ]
        }
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*DISPUTE_ROLES)
@require_http_methods(["GET", "POST"])
def dispute_detail_view(request, pk):
    dispute = get_object_or_404(
        filter_queryset_by_house(
            request.user,
            DisputeCase.objects.select_related(
                "student",
                "student__house",
                "exeat",
                "roll_call_entry",
                "raised_by",
                "assigned_to",
                "resolved_by",
                "correction",
            ),
            "student__house_id",
        ),
        pk=pk,
    )
    profile = get_user_profile(request.user)
    can_decide = bool(
        request.user.is_superuser
        or (profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
    )
    form = DisputeDecisionForm(request.POST or None)
    if request.method == "POST":
        if not can_decide:
            return HttpResponseForbidden(
                "Only the Headmaster/ADMIN, Assistant Headmaster (Domestic), or a Senior Housemaster can decide a dispute."
            )
        if form.is_valid():
            try:
                decide_dispute(
                    dispute,
                    actor=request.user,
                    status=form.cleaned_data["status"],
                    outcome=form.cleaned_data["outcome"],
                    decision_notes=form.cleaned_data["decision_notes"],
                    assigned_to=form.cleaned_data.get("assigned_to"),
                )
            except (ValidationError, ValueError) as error:
                messages.error(request, str(error))
            else:
                messages.success(request, "Dispute decision recorded.")
                return redirect("core:dispute_detail", pk=dispute.pk)
    return render(
        request,
        "core/operations/dispute_detail.html",
        {
            "dispute": dispute,
            "form": form,
            "can_decide": can_decide,
        },
    )


# =============================================================================
# PILOT FEATURES & FIXES (PHONE CONSENT, PRINT SHEETS, VISITORS, PWA)
# =============================================================================


@login_required
@require_POST
@tenant_feature_required("exeat_gate")
def exeat_record_guardian_decision_view(request, pk):
    """
    Staff recording of guardian consent via phone call or direct verbal check.
    Available to Admins, Senior Housemasters, and Housemasters scoped to the student's house.
    Admins and Senior Housemasters may also supersede an already-recorded answer with notes.
    """
    exeat = get_object_or_404(
        filter_exeats_for_user(
            request.user,
            Exeat.objects.select_related(
                "student",
                "student__house",
                "student__guardian",
                "student__secondary_guardian",
            ),
        ),
        pk=pk,
    )

    can_manage, is_admin_or_senior = _guardian_consent_permissions(request.user, exeat)
    if not can_manage:
        messages.error(
            request, "You do not have permission to record guardian consent for this student."
        )
        return redirect("core:exeat_detail", pk=pk)

    decision = request.POST.get("decision", "").strip().lower()
    phone_number = (
        request.POST.get("phone_number") or request.POST.get("phone") or ""
    ).strip()
    notes = request.POST.get("notes", "").strip()

    if decision not in (Exeat.GuardianDecision.APPROVED, Exeat.GuardianDecision.REJECTED):
        messages.error(request, "Invalid decision selected. Choose Consented or Declined.")
        return redirect("core:exeat_detail", pk=pk)

    from core.services.guardian_decisions import record_guardian_phone_decision

    was_answered = bool(exeat.guardian_decision)
    try:
        exeat = record_guardian_phone_decision(
            exeat,
            decision,
            actor=request.user,
            phone_number=phone_number,
            notes=notes,
            allow_update=is_admin_or_senior,
        )
        invalidate_header_context_cache(request.user, request=request)
        decision_label = exeat.get_guardian_decision_display()
        verb = "Updated" if was_answered else "Recorded"
        messages.success(
            request,
            f"{verb} phone guardian consent for {exeat.student.full_name}: {decision_label}.",
        )
    except GuardianDecisionError as err:
        messages.error(request, str(err))

    return redirect(_safe_next_url(request, reverse("core:exeat_detail", args=[pk])))


@login_required
@require_POST
@tenant_feature_required("exeat_gate")
def exeat_reissue_guardian_link_view(request, pk):
    """Issue a fresh guardian consent link on an unanswered pending pass and queue delivery."""
    exeat = get_object_or_404(
        filter_exeats_for_user(
            request.user,
            Exeat.objects.select_related(
                "student",
                "student__house",
                "student__guardian",
                "student__secondary_guardian",
            ),
        ),
        pk=pk,
    )

    can_manage, _ = _guardian_consent_permissions(request.user, exeat)
    if not can_manage:
        messages.error(
            request,
            "You do not have permission to resend a guardian consent link for this student.",
        )
        return redirect("core:exeat_detail", pk=pk)

    if not has_online_consent_channel(exeat):
        if WhatsAppConfiguration.is_enabled():
            messages.warning(
                request,
                "SMS dispatch is disabled and no guardian has opted in to WhatsApp for this student. The guardian consent link was not sent.",
            )
        else:
            messages.warning(
                request,
                "SMS dispatch is disabled and WhatsApp is not enabled. The guardian consent link was not sent.",
            )
        return redirect("core:exeat_detail", pk=pk)

    try:
        _link, deliveries = reissue_guardian_decision_link(
            exeat,
            request,
            actor=request.user,
        )
        invalidate_header_context_cache(request.user, request=request)
        channel_label = _delivery_channel_label(deliveries)
        if channel_label:
            messages.success(
                request,
                f"New guardian consent link issued and queued via {channel_label}. Any previous link is no longer valid.",
            )
        else:
            messages.info(
                request,
                "A new guardian consent link was generated, though dispatch was skipped or blocked by quota.",
            )
    except GuardianDecisionError as err:
        messages.error(request, str(err))

    return redirect(_safe_next_url(request, reverse("core:exeat_detail", args=[pk])))


@login_required
@tenant_feature_required("roll_call")
@role_required(*ROLL_CALL_ROLES)
def roll_call_print_sheet_view(request):
    """
    Renders an A4 print-optimized muster sheet for roll call inspection.
    Includes active students grouped by Dormitory and Room, sorted by Bed/Bunk,
    with tick boxes for lights-out attendance and students on approved exeat pre-marked.
    """
    house_id = parse_uuid_parameter(request.GET.get("house"), "house")
    if isinstance(house_id, HttpResponse):
        return house_id

    house_scope = get_house_scope(request.user)
    profile = get_user_profile(request.user)
    is_school_wide = request.user.is_superuser or (
        profile
        and (
            profile.is_admin
            or profile.is_domestic_head
            or profile.is_senior_housemaster
        )
    )

    if not is_school_wide and house_scope is None:
        messages.error(request, "No boarding house or dormitory is assigned to your account.")
        return redirect("core:dashboard")

    target_house = None
    if house_id:
        target_house = get_object_or_404(
            filter_queryset_by_campus(request.user, House.objects.all()), pk=house_id
        )
        if not is_school_wide and target_house.pk != house_scope.pk:
            messages.error(request, "You can only view muster sheets for your assigned house.")
            return redirect("core:dashboard")
    elif house_scope:
        target_house = house_scope
    else:
        target_house = filter_queryset_by_campus(
            request.user, House.objects.all()
        ).first()

    if not target_house:
        messages.error(request, "No boarding houses configured.")
        return redirect("core:dashboard")

    students = (
        Student.objects.filter(
            house=target_house,
            residency=Student.ResidencyStatus.BOARDING,
            status=Student.EnrollmentStatus.ENROLLED,
        )
        .select_related("dormitory", "room", "class_group")
        .order_by("dormitory__name", "room__name", "bed_number", "full_name")
    )
    students = filter_queryset_by_roll_call_dormitory(
        request.user, students, "dormitory_id"
    )
    students = list(students)

    active_exeat_student_ids = set(
        Exeat.objects.filter(
            is_active=True,
            student_id__in=[student.pk for student in students],
        ).values_list("student_id", flat=True)
    )

    for student in students:
        student.is_on_approved_exeat = student.pk in active_exeat_student_ids

    from collections import defaultdict

    dorm_groups = defaultdict(lambda: defaultdict(list))
    for s in students:
        dorm_name = s.dormitory.name if s.dormitory else "Unassigned Dormitory"
        room_name = s.room.name if s.room else "Unassigned Room"
        dorm_groups[dorm_name][room_name].append(s)

    session_type = request.GET.get("type", "Evening Roll Call (Lights Out)")
    date_str = request.GET.get("date") or timezone.localdate().strftime("%A, %d %B %Y")

    return render(
        request,
        "core/operations/roll_call_print_sheet.html",
        {
            "house": target_house,
            "dorm_groups": {dorm: dict(rooms) for dorm, rooms in dorm_groups.items()},
            "student_count": len(students),
            "exeat_count": sum(1 for s in students if s.is_on_approved_exeat),
            "session_type": session_type,
            "date_str": date_str,
            "generated_at": timezone.now(),
            "generated_by": request.user.get_full_name() or request.user.username,
        },
    )


@login_required
@tenant_feature_required("movement_safety")
def gate_print_sheet_view(request):
    """
    Renders an A4 print-optimized daily gate movement handover sheet.
    Separates boarders physically off-campus from approved passes awaiting gate departure.
    """
    if not _is_gate_visitor_authorized(request.user):
        messages.error(request, "Permission denied.")
        return redirect("core:dashboard")

    now = timezone.now()
    today = timezone.localdate()

    departed_q = Q(
        movement__actual_departure__isnull=False,
        movement__actual_return__isnull=True,
    ) | Q(
        reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
        reconciliation__actual_return__isnull=True,
    )

    scoped_exeats = filter_queryset_by_student_campus(
        request.user, Exeat.objects.all(), "student"
    )
    currently_out_exeats = list(
        scoped_exeats.filter(status=Exeat.Status.APPROVED, is_active=True)
        .filter(departed_q)
        .select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__guardian",
            "movement",
        )
        .order_by("expected_return")
    )

    for exeat in currently_out_exeats:
        exeat.is_overdue = bool(exeat.expected_return and exeat.expected_return <= now)

    awaiting_departure_exeats = list(
        scoped_exeats.filter(
            status=Exeat.Status.APPROVED,
            is_active=True,
            movement__actual_departure__isnull=True,
            movement__actual_return__isnull=True,
            reconciliation__isnull=True,
        )
        .select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__guardian",
            "movement",
        )
        .order_by("expected_departure")
    )

    movements_today = (
        filter_queryset_by_student_campus(
            request.user,
            ExeatMovement.objects.filter(
                Q(actual_departure__date=today) | Q(actual_return__date=today)
            ),
            "exeat__student",
        )
        .select_related(
            "exeat__student",
            "exeat__student__house",
            "departure_recorded_by_user",
            "return_recorded_by_user",
        )
        .order_by("-actual_departure")
    )

    return render(
        request,
        "core/operations/gate_print_sheet.html",
        {
            "currently_out": currently_out_exeats,
            "out_count": len(currently_out_exeats),
            "awaiting_departure": awaiting_departure_exeats,
            "awaiting_departure_count": len(awaiting_departure_exeats),
            "movements_today": movements_today,
            "today_date": today,
            "now": now,
            "printed_by": request.user.get_full_name() or request.user.username,
        },
    )


@login_required
@tenant_feature_required("movement_safety")
def gate_visitors_view(request):
    """
    Gate Officer campus visitor and visiting-day entry/exit management.
    """
    if not _is_gate_visitor_authorized(request.user):
        messages.error(request, "Access restricted to gate officers and administration.")
        return redirect("core:dashboard")

    from core.models import GateVisitorLog
    from core.services.calendar_guard import resolve_operational_term

    now = timezone.now()
    today = timezone.localdate()
    blocked_visit = None

    if request.method == "POST":
        visitor_name = request.POST.get("visitor_name", "").strip()
        visitor_phone = request.POST.get("visitor_phone", "").strip()
        visitor_id_number = request.POST.get("visitor_id_number", "").strip()
        relationship = request.POST.get(
            "relationship", GateVisitorLog.Relationship.PARENT
        ).strip()
        if relationship not in dict(GateVisitorLog.Relationship.choices):
            relationship = GateVisitorLog.Relationship.PARENT
        purpose = request.POST.get("purpose", "").strip()
        host_name = request.POST.get("host_name", "").strip()
        badge_number = request.POST.get("badge_number", "").strip()
        gate_station = request.POST.get("gate_station", "Main Gate").strip() or "Main Gate"
        notes = request.POST.get("notes", "").strip()
        student_id = request.POST.get("student_id", "").strip()

        if not visitor_name or not visitor_phone or not purpose:
            messages.error(
                request, "Visitor name, phone number, and purpose of visit are required."
            )
            return redirect("core:gate_visitors")

        student = None
        if student_id:
            try:
                parsed_student_id = uuid.UUID(student_id)
            except (ValueError, TypeError):
                parsed_student_id = None
            if parsed_student_id:
                student = filter_queryset_by_campus(
                    request.user,
                    Student.objects.filter(pk=parsed_student_id),
                    "campus_id",
                    fallback_campus_lookups=("house__campus_id",),
                ).first()
                if student is None:
                    messages.error(request, "That student was not found in your campus scope.")
                    return redirect("core:gate_visitors")

        blocked = (
            blocked_match(student.pk, name=visitor_name, phones=(visitor_phone,))
            if student
            else None
        )
        if blocked and request.POST.get("office_approved") != "yes":
            blocked_visit = {
                "message": BLOCKED_VISITOR_MESSAGE,
                "student": student,
                "visitor_name": visitor_name,
                "fields": [
                    (name, value)
                    for name, value in request.POST.items()
                    if name not in ("csrfmiddlewaretoken", "office_approved")
                ],
            }

    if request.method == "POST" and not blocked_visit:
        logged_by_name = request.user.get_full_name() or request.user.username

        visitor_log = GateVisitorLog(
            student=student,
            visitor_name=visitor_name,
            visitor_phone=visitor_phone,
            visitor_id_number=visitor_id_number,
            relationship=relationship,
            purpose=purpose,
            host_name=host_name,
            badge_number=badge_number,
            gate_station=gate_station,
            notes=notes,
            logged_by=request.user,
            logged_by_name_snapshot=logged_by_name,
            checked_in_at=now,
        )
        try:
            resolve_operational_term(visitor_log, student=student)
        except Exception:
            pass
        if blocked:
            visitor_log.office_approved = True
            record_approved_visit(
                student, actor=request.user, visitor_name=visitor_name
            )
        visitor_log.save()

        messages.success(
            request,
            f"Checked in visitor: {visitor_log.visitor_name} ({visitor_log.relationship}).",
        )
        return redirect("core:gate_visitors")

    view_tab = request.GET.get("tab", "on_campus")
    search_q = request.GET.get("q", "").strip()

    def _apply_visitor_search(qs):
        if not search_q:
            return qs
        return qs.filter(
            Q(visitor_name__icontains=search_q)
            | Q(visitor_phone__icontains=search_q)
            | Q(visitor_id_number__icontains=search_q)
            | Q(badge_number__icontains=search_q)
            | Q(student__full_name__icontains=search_q)
            | Q(student__admission_no__icontains=search_q)
            | Q(purpose__icontains=search_q)
        )

    def _scoped_visitors(qs):
        campus = get_campus_scope(request.user)
        if campus is None:
            return qs
        return qs.filter(
            Q(student__campus_id=campus.pk)
            | Q(student__campus__isnull=True, student__house__campus_id=campus.pk)
            | Q(student__isnull=True, logged_by=request.user)
        )

    base_related = ("student", "student__house", "logged_by", "checked_out_by")
    if view_tab == "checked_out":
        active_qs = _apply_visitor_search(
            _scoped_visitors(
                GateVisitorLog.objects.filter(checked_out_at__date=today)
            )
            .select_related(*base_related)
            .order_by("-checked_out_at")
        )
    elif view_tab == "all_today":
        active_qs = _apply_visitor_search(
            _scoped_visitors(
                GateVisitorLog.objects.filter(checked_in_at__date=today)
            )
            .select_related(*base_related)
            .order_by("-checked_in_at")
        )
    else:
        view_tab = "on_campus"
        active_qs = _apply_visitor_search(
            _scoped_visitors(
                GateVisitorLog.objects.filter(checked_out_at__isnull=True)
            )
            .select_related(*base_related)
            .order_by("-checked_in_at")
        )

    visitors = list(active_qs)
    for visitor in visitors:
        if visitor.is_on_campus:
            local_checkin_date = timezone.localtime(visitor.checked_in_at).date()
            elapsed_seconds = max((now - visitor.checked_in_at).total_seconds(), 0)
            visitor.is_overnight = local_checkin_date < today
            visitor.duration_hours = round(elapsed_seconds / 3600, 1)
            visitor.is_overstay = bool(
                visitor.is_overnight or elapsed_seconds >= 4 * 3600
            )
        else:
            visitor.is_overnight = False
            visitor.duration_hours = 0
            visitor.is_overstay = False

    all_visitors = _scoped_visitors(GateVisitorLog.objects.all())
    on_campus_count = all_visitors.filter(checked_out_at__isnull=True).count()
    checked_out_count = all_visitors.filter(checked_out_at__date=today).count()
    total_today_count = all_visitors.filter(checked_in_at__date=today).count()
    overstay_cutoff = now - timezone.timedelta(hours=4)
    overstay_count = all_visitors.filter(
        checked_out_at__isnull=True,
        checked_in_at__lte=overstay_cutoff,
    ).count()

    relationship_choices = GateVisitorLog.Relationship.choices

    return render(
        request,
        "core/operations/gate_visitors.html",
        {
            "visitors": visitors,
            "on_campus_count": on_campus_count,
            "checked_out_count": checked_out_count,
            "total_today_count": total_today_count,
            "overstay_count": overstay_count,
            "current_tab": view_tab,
            "search_query": search_q,
            "relationships": relationship_choices,
            "today_date": today,
            "blocked_visit": blocked_visit,
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@require_POST
def gate_visitor_checkout_view(request, pk):
    """Log exit timestamp for a visitor leaving campus."""
    if not _is_gate_visitor_authorized(request.user):
        messages.error(request, "Access restricted to gate officers and administration.")
        return redirect("core:dashboard")

    from core.models import GateVisitorLog

    campus = get_campus_scope(request.user)
    visitor_qs = GateVisitorLog.objects.all()
    if campus is not None:
        visitor_qs = visitor_qs.filter(
            Q(student__campus_id=campus.pk)
            | Q(student__campus__isnull=True, student__house__campus_id=campus.pk)
            | Q(student__isnull=True, logged_by=request.user)
        )
    visitor = get_object_or_404(visitor_qs, pk=pk)
    if visitor.checked_out_at:
        messages.info(request, f"{visitor.visitor_name} was already checked out.")
    else:
        officer_name = request.user.get_full_name() or request.user.username
        visitor.checked_out_at = timezone.now()
        visitor.checked_out_by = request.user
        visitor.checked_out_by_name_snapshot = officer_name
        visitor.save(
            update_fields=[
                "checked_out_at",
                "checked_out_by",
                "checked_out_by_name_snapshot",
                "updated_at",
            ]
        )
        messages.success(request, f"Checked out visitor: {visitor.visitor_name}.")

    return redirect(_safe_next_url(request, reverse("core:gate_visitors")))


@login_required
@tenant_feature_required("movement_safety")
@require_POST
def gate_visitor_bulk_checkout_view(request):
    """Bulk check out all remaining on-campus visitors at end-of-day closure."""
    if not _is_gate_visitor_authorized(request.user):
        messages.error(request, "Access restricted to gate officers and administration.")
        return redirect("core:dashboard")

    from core.models import GateVisitorLog

    now = timezone.now()
    officer_name = request.user.get_full_name() or request.user.username
    qs = GateVisitorLog.objects.filter(checked_out_at__isnull=True)
    campus = get_campus_scope(request.user)
    if campus is not None:
        qs = qs.filter(
            Q(student__campus_id=campus.pk)
            | Q(student__campus__isnull=True, student__house__campus_id=campus.pk)
            | Q(student__isnull=True, logged_by=request.user)
        )
    if request.POST.get("only_overstay") == "1":
        qs = qs.filter(checked_in_at__lte=now - timezone.timedelta(hours=4))

    updated_count = qs.update(
        checked_out_at=now,
        checked_out_by=request.user,
        checked_out_by_name_snapshot=officer_name,
        updated_at=now,
    )
    if updated_count:
        messages.success(
            request, f"Checked out {updated_count} remaining visitor(s)."
        )
    else:
        messages.info(request, "No unchecked-out visitors remaining on campus.")

    return redirect(_safe_next_url(request, reverse("core:gate_visitors")))


@login_required
@tenant_feature_required("movement_safety")
def gate_visitors_print_view(request):
    """Printable daily visitor log sheet."""
    if not _is_gate_visitor_authorized(request.user):
        messages.error(request, "Access restricted to gate officers and administration.")
        return redirect("core:dashboard")

    from core.models import GateVisitorLog

    today = timezone.localdate()
    visitor_qs = GateVisitorLog.objects.filter(
        Q(checked_in_at__date=today) | Q(checked_out_at__isnull=True)
    )
    campus = get_campus_scope(request.user)
    if campus is not None:
        visitor_qs = visitor_qs.filter(
            Q(student__campus_id=campus.pk)
            | Q(student__campus__isnull=True, student__house__campus_id=campus.pk)
            | Q(student__isnull=True, logged_by=request.user)
        )
    visitors = (
        visitor_qs
        .select_related("student", "student__house", "logged_by", "checked_out_by")
        .order_by("checked_in_at")
    )

    return render(
        request,
        "core/operations/gate_visitors_print.html",
        {
            "visitors": visitors,
            "today_date": today,
            "printed_at": timezone.now(),
            "printed_by": request.user.get_full_name() or request.user.username,
        },
    )


def pwa_manifest_view(request):
    """Serve dynamic PWA webmanifest configured for the school tenant."""
    from django.http import JsonResponse
    from core.models import SchoolConfiguration

    config = SchoolConfiguration.get_solo()
    school_name = config.name if config and config.name else "SUKORA"
    short_name = config.short_name if config and config.short_name else "SUKORA"

    manifest = {
        "name": f"{school_name} - SUKORA" if config and config.name else "SUKORA",
        "short_name": short_name,
        "description": "School management for students, staff, results, fees and boarding.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#0b1120",
        "theme_color": "#0b1120",
        "icons": [
            {
                "src": "/static/favicons/android-chrome-192x192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/favicons/android-chrome-512x512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/favicons/apple-touch-icon.png",
                "sizes": "180x180",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": "/static/favicons/favicon-32x32.png",
                "sizes": "32x32",
                "type": "image/png",
            },
        ],
    }
    response = JsonResponse(manifest, content_type="application/manifest+json")
    response["Cache-Control"] = "private, max-age=3600"
    response["Vary"] = "Host"
    return response


@require_GET
def pwa_service_worker_view(request):
    """Serve a Service Worker that caches static assets only, never PII pages."""
    from django.templatetags.static import static

    shell_assets = []
    for asset_path in (
        "css/output.css",
        "js/htmx.min.js",
        "js/alpine.min.js",
        "js/form_drafts.js",
        "js/roll_call_offline.js",
    ):
        try:
            shell_assets.append(static(asset_path))
        except ValueError:
            shell_assets.append(f"{settings.STATIC_URL}{asset_path}")

    precache_assets_json = json.dumps(shell_assets)
    sw_script = f"""const CACHE_NAME = 'shs-boarding-static-v4';
const LEGACY_CACHE_PREFIXES = ['shs-boarding-pwa-'];
const PRECACHE_ASSETS = {precache_assets_json};

self.addEventListener('install', (event) => {{
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_ASSETS)).catch(() => {{}})
  );
  self.skipWaiting();
}});

self.addEventListener('activate', (event) => {{
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) =>
            k !== CACHE_NAME ||
            LEGACY_CACHE_PREFIXES.some((prefix) => k.startsWith(prefix))
          )
          .map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
}});

self.addEventListener('message', (event) => {{
  if (event.data && event.data.type === 'CLEAR_USER_CACHES') {{
    event.waitUntil(
      caches.keys().then((keys) =>
        Promise.all(keys.map((k) => caches.delete(k)))
      )
    );
  }}
}});

self.addEventListener('fetch', (event) => {{
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/static/')) {{
    event.respondWith(
      caches.match(event.request).then((cached) => {{
        if (cached) return cached;
        return fetch(event.request).then((response) => {{
          if (response && response.ok) {{
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
          }}
          return response;
        }});
      }})
    );
    return;
  }}
}});
"""
    response = HttpResponse(sw_script, content_type="application/javascript; charset=utf-8")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-store"
    return response
