"""Teacher workspace, student lookup, conduct reports, and Teaching & Learning views."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Optional
import uuid

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.forms import (
    OtherClassSubjectForm,
    TeacherIncidentReportForm,
    TeacherIncidentReviewForm,
)
from core.models import (
    AcademicTerm,
    AcademicYear,
    Assessment,
    AssessmentReminder,
    BASIC_SCHOOL_LEVELS,
    ClassAttendanceRecord,
    ClassGroup,
    ClassWork,
    ClassWorkMark,
    Department,
    DisciplinaryCode,
    Examination,
    ExamMark,
    Exeat,
    FormMasterAssignment,
    LessonAttendance,
    LessonAttendanceRecord,
    Period,
    SchoolConfiguration,
    StaffRole,
    Student,
    Subject,
    TeacherAttendance,
    TeacherClassification,
    TeacherIncidentReport,
    TeacherPreference,
    TimeSlot,
    TimeTable,
    TotalAssessment,
    UserProfile,
    get_user_profile,
    staff_role_label,
)
from core.permissions import (
    ADMIN_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    can_access_class_group,
    can_access_teaching_workspace,
    can_lock_subject_assessment,
    can_submit_classroom_conduct,
    filter_queryset_by_campus,
    filter_queryset_by_student_campus,
    get_available_workspaces,
    works_with_secondary_students,
    get_campus_scope,
    get_form_master_eligible_profiles_queryset,
    get_teaching_eligible_profiles_queryset,
    is_academic_head_or_admin,
    is_active_workspace,
    is_form_master_for_class,
    is_form_master_user,
    resolve_active_workspace,
    role_required,
)
from core.services.subject_choices import (
    MAXIMUM_EXAMINED,
    MAXIMUM_SUBJECTS,
    MINIMUM_SUBJECTS,
    ClassChoices,
    copy_last_years_choices,
    last_years_choices,
    leave_other_class,
    save_class_choices,
    students_taking,
    take_in_other_class,
)
from core.services.teacher_conduct import (
    review_teacher_incident,
    submit_teacher_incident,
    teacher_incidents_for_user,
)
from core.services.teacher_lookup import (
    lookup_teacher_students,
    teacher_students,
    validate_lookup_at,
)
from core.services.teaching_learning import (
    REPORT_PERIOD_CHOICES,
    assign_or_reassign_form_master,
    carry_over_form_masters_to_year,
    create_assessment_reminder,
    create_classwork_exercise,
    delete_classwork_exercise,
    filter_teachers_by_campus,
    get_academic_head_overview,
    get_class_attendance_sheet,
    get_department_teacher_attendance_summary,
    get_form_master_class_overview,
    get_lesson_attendance_sheet,
    get_teacher_workspace_overview,
    recalculate_total_assessments,
    record_classwork_marks,
    record_daily_class_attendance,
    record_exam_marks,
    record_lesson_attendance,
    record_teacher_attendance,
    set_assessment_lock_state,
    toggle_assessment_reminder,
    update_assessment_weights,
    update_classwork_exercise,
    update_examination_config,
)
from core.services.timetable import (
    assign_teacher_to_subject_class,
    build_classroom_timetable_matrix,
    build_teacher_timetable_matrix,
    configure_yearly_bell_schedule,
    notify_assigned_teachers_for_year,
    submit_teacher_slot_preferences,
)
from tenancy.entitlements import feature_enabled, tenant_feature_required


def _class_uses_secondary(class_group):
    """Whether exeats and boarding apply to this class."""
    return (
        SchoolConfiguration.get_solo().has_secondary_levels
        and class_group.school_level not in BASIC_SCHOOL_LEVELS
    )


def _attendance_choices(class_group):
    """The marks for a class register: only SHS students go on exeat."""
    statuses = ClassAttendanceRecord.Status
    if class_group is not None and _class_uses_secondary(class_group):
        return statuses.choices
    return [choice for choice in statuses.choices if choice[0] != statuses.ON_EXEAT]


def _mark_secondary_students(rows):
    """Tell the results page which students have a programme, house and passes."""
    if SchoolConfiguration.get_solo().has_secondary_levels:
        basic = set(
            Student.objects.filter(
                pk__in=[row["id"] for row in rows],
                class_group__school_level__in=BASIC_SCHOOL_LEVELS,
            ).values_list("pk", flat=True)
        )
    else:
        basic = {row["id"] for row in rows}
    for row in rows:
        row["uses_secondary_records"] = row["id"] not in basic
        row["no_pass"] = row["id"] in basic or row["pass_status"]["state"] == "none"
    return rows


def _requester_exeats_context(user):
    enabled = feature_enabled("exeat_gate") and works_with_secondary_students(user)
    requests = (
        list(
            Exeat.objects.filter(created_by=user)
            .select_related("student", "category")
            .order_by("-created_at")[:5]
        )
        if enabled
        else []
    )
    return {
        "show_exeat_requests": enabled,
        "my_exeat_requests": requests,
    }


TEACHER_REPORT_ROLES = (
    *SCHOOL_WIDE_BOARDING_ROLES,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
    StaffRole.ACADEMIC_HEAD,
    StaffRole.HOD,
    StaffRole.FORM_MASTER,
    StaffRole.TEACHER,
)


def _bind_service_errors(form, error):
    if hasattr(error, "message_dict"):
        for field, errors in error.message_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, error)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_GET
def student_lookup(request):
    if not can_submit_classroom_conduct(request.user):
        messages.error(request, "Access denied: You do not have permission to access this area.")
        return redirect("core:dashboard")
    query = request.GET.get("q", "").strip()
    at_str = request.GET.get("at", "").strip()
    at_dt = None
    at_error = None
    if at_str:
        try:
            at_dt = validate_lookup_at(at_str)
        except ValidationError as error:
            at_error = error.message if hasattr(error, "message") else str(error)

    students = []
    if not at_error and query and len(query) >= 2:
        try:
            students = _mark_secondary_students(
                lookup_teacher_students(
                    request.user,
                    query,
                    include_passes=feature_enabled("exeat_gate")
                    and works_with_secondary_students(request.user),
                    at=at_dt,
                )
            )
        except ValidationError as error:
            at_error = error.message if hasattr(error, "message") else str(error)
            students = []

    context = {
        "query": query,
        "query_too_short": bool(query) and len(query) < 2,
        "at_value": at_str,
        "checked_at": at_dt,
        "at_error": at_error,
        "students": students,
        "hide_global_search": True,
    }
    template = "core/teachers/partials/student_results.html" if request.htmx else "core/teachers/student_lookup.html"
    return render(request, template, context)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@tenant_feature_required("student_welfare")
@role_required(*TEACHER_REPORT_ROLES)
@require_GET
def incident_list(request):
    reports = teacher_incidents_for_user(request.user).select_related(
        "student", "student__house", "reported_by", "reviewed_by",
    ).order_by("-created_at", "-pk")
    profile = get_user_profile(request.user)
    if (
        profile
        and profile.role == StaffRole.ACADEMIC_HEAD
        and not request.user.is_superuser
        and not is_active_workspace(request, "academic_head")
    ):
        if not can_submit_classroom_conduct(request.user):
            raise PermissionDenied(
                "Teacher reports require the Academic Head workspace."
            )
        reports = reports.filter(reported_by=request.user)
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if query:
        reports = reports.filter(Q(student__full_name__icontains=query) | Q(student__admission_no__icontains=query) | Q(offense__icontains=query))
    if status in TeacherIncidentReport.Status.values:
        reports = reports.filter(status=status)
    else:
        status = ""
    page = Paginator(reports, 20).get_page(request.GET.get("page"))
    pagination_query = request.GET.copy()
    pagination_query.pop("page", None)
    return render(request, "core/teachers/incident_list.html", {
        "reports_page": page, "query": query, "status": status,
        "status_choices": TeacherIncidentReport.Status.choices,
        "pagination_query": pagination_query.urlencode(),
    })


@never_cache
@login_required
@tenant_feature_required("academic_features")
@tenant_feature_required("student_welfare")
@require_http_methods(["GET", "POST"])
def incident_create(request):
    if not can_submit_classroom_conduct(request.user):
        messages.error(request, "Access denied: You do not have permission to access this area.")
        return redirect("core:dashboard")
    selected_id = request.POST.get("student") if request.method == "POST" else request.GET.get("student_id")
    category = request.GET.get("category")
    initial = {"student": selected_id}
    if request.method == "GET" and category:
        code_obj = None
        if category == "absent":
            code_obj = DisciplinaryCode.objects.filter(is_active=True).filter(
                Q(code="absent") | Q(name__iexact="Absent from class")
            ).first()
        else:
            code_obj = DisciplinaryCode.objects.filter(is_active=True).filter(
                Q(code=category) | Q(name__iexact=category)
            ).first()
        if code_obj:
            initial["code"] = code_obj.pk

    form = TeacherIncidentReportForm(
        request.POST if request.method == "POST" else None,
        initial=initial, user=request.user,
    )
    form.fields["student"].queryset = teacher_students(request.user)
    form.fields["student"].widget = forms.HiddenInput()
    try:
        selected_student = form.fields["student"].clean(selected_id) if selected_id else None
    except ValidationError:
        selected_student = None
    if request.method == "POST" and form.is_valid():
        try:
            report = submit_teacher_incident(actor=request.user, **form.cleaned_data)
        except ValidationError as error:
            _bind_service_errors(form, error)
        else:
            messages.success(request, "Incident recorded." if report.status == TeacherIncidentReport.Status.RECORDED else "Report submitted for leadership review.")
            if request.htmx:
                return HttpResponse(
                    status=204,
                    headers={
                        "HX-Redirect": reverse(
                            "core:teacher_incident_detail", args=(report.pk,),
                        ),
                    },
                )
            return redirect("core:teacher_incident_detail", pk=report.pk)
    query = request.GET.get("q", "").strip()
    context = {
        "form": form, "selected_student": selected_student, "query": query,
        "query_too_short": bool(query) and len(query) < 2,
        "students": [] if selected_student else _mark_secondary_students(
            lookup_teacher_students(request.user, query, include_passes=False)
        ),
        "select_student": True,
    }
    template = (
        "core/teachers/partials/incident_create_modal.html"
        if request.htmx
        else "core/teachers/incident_create.html"
    )
    return render(request, template, context)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@tenant_feature_required("student_welfare")
@role_required(*TEACHER_REPORT_ROLES)
@require_http_methods(["GET", "POST"])
def incident_detail(request, pk):
    reports = teacher_incidents_for_user(request.user)
    profile = get_user_profile(request.user)
    academic_head_workspace = is_active_workspace(request, "academic_head")
    if (
        profile
        and profile.role == StaffRole.ACADEMIC_HEAD
        and not request.user.is_superuser
        and not academic_head_workspace
    ):
        if not can_submit_classroom_conduct(request.user):
            raise PermissionDenied(
                "Teacher reports require the Academic Head workspace."
            )
        reports = reports.filter(reported_by=request.user)
    report = get_object_or_404(reports.select_related(
        "student", "student__house", "academic_term", "reported_by", "reviewed_by",
    ), pk=pk)
    is_reviewer = bool(
        request.user.is_superuser
        or (
            profile
            and (
                profile.role in (*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
                or (
                    profile.role == StaffRole.ACADEMIC_HEAD
                    and academic_head_workspace
                )
            )
        )
    ) and report.reported_by_id != request.user.pk
    form = TeacherIncidentReviewForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not is_reviewer:
            raise PermissionDenied("Only independent leadership may decide this report.")
        if form.is_valid():
            try:
                review_teacher_incident(report, actor=request.user, **form.cleaned_data)
            except ValidationError as error:
                _bind_service_errors(form, error)
            else:
                messages.success(request, "Review decision saved.")
                return redirect("core:teacher_incident_detail", pk=report.pk)
    return render(request, "core/teachers/incident_detail.html", {
        "report": report, "form": form,
        "can_review_report": is_reviewer and report.status == TeacherIncidentReport.Status.PENDING,
    })


# ==============================================================================
# TEACHING & LEARNING, ACADEMIC HEAD, HOD, FORM MASTER & ASSESSMENT WORKSPACES
# ==============================================================================


def _uuid_or_none(value):
    raw = (str(value) if value is not None else "").strip()
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError, AttributeError):
        return None


def _redirect_with_year(request, route_name, selected_year, extra_params=None, **kwargs):
    from urllib.parse import urlencode

    url = reverse(route_name, kwargs=kwargs) if kwargs else reverse(route_name)
    params = {}
    explicit_year = (request.GET.get("year") or request.POST.get("year") or "").strip()
    if explicit_year and selected_year:
        params["year"] = str(selected_year.pk)
    if extra_params:
        for k, v in extra_params.items():
            if v:
                params[k] = str(v)
    if params:
        return redirect(f"{url}?{urlencode(params)}")
    return redirect(url)


def _resolve_active_year_and_term(request, class_group=None):
    year_uid = _uuid_or_none(request.GET.get("year") or request.POST.get("year"))
    if year_uid:
        selected_year = AcademicYear.objects.filter(pk=year_uid).first()
    else:
        selected_year = None
    if not selected_year:
        selected_year = (
            AcademicYear.objects.filter(is_current=True).first()
            or AcademicYear.objects.order_by("-start_date").first()
        )
    active_term = None
    if selected_year:
        term_qs = AcademicTerm.objects.filter(academic_year=selected_year)
        if class_group is not None and getattr(class_group, "level_choice", None):
            school_level = class_group.school_level or (
                "SHS" if class_group.form_level else ""
            )
            active_term = (
                term_qs.filter(
                    is_current=True, level=class_group.level_choice
                )
                .order_by("start_date")
                .first()
                or (
                    term_qs.filter(is_current=True, level=school_level)
                    .order_by("start_date")
                    .first()
                    if school_level
                    else None
                )
                or term_qs.filter(
                    is_current=True, level=AcademicTerm.LevelChoice.ALL
                )
                .order_by("start_date")
                .first()
            )
        if active_term is None:
            active_term = (
                term_qs.filter(is_current=True).order_by("start_date").first()
                or term_qs.order_by("start_date").first()
            )
    return selected_year, active_term


def _can_teach_or_oversee(user, profile, class_group, subject, academic_year=None) -> bool:
    if not can_access_teaching_workspace(user) or not profile or academic_year is None:
        return False
    return TeacherClassification.objects.filter(
        academic_year=academic_year,
        teacher=profile,
        class_group=class_group,
        subject=subject,
    ).exists()


def _parse_iso_date(raw_value, fallback=None):
    cleaned = (raw_value or "").strip()
    if not cleaned:
        return fallback or timezone.localdate()
    try:
        return datetime.strptime(cleaned, "%Y-%m-%d").date()
    except ValueError:
        return fallback or timezone.localdate()


def _parse_optional_time(raw_value):
    cleaned = (raw_value or "").strip()
    if not cleaned:
        return None
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(cleaned, fmt).time()
        except ValueError:
            continue
    raise ValidationError("Enter a valid check-in time (HH:MM).")


def _validate_operational_window(
    selected_year: Optional[AcademicYear],
    active_term: Optional[AcademicTerm],
    *,
    attendance_date=None,
) -> AcademicTerm:
    from core.services.calendar_guard import assert_active_term, get_active_academic_term

    if not selected_year or not selected_year.is_current:
        raise ValidationError(
            "Operational Lock: Attendance and gradebook records can only be recorded in the currently active Academic Year."
        )
    if active_term is not None and active_term.is_current and active_term.academic_year_id == selected_year.pk:
        resolved_term = assert_active_term(active_term)
    else:
        resolved_term = get_active_academic_term()
    if attendance_date is not None and attendance_date > timezone.localdate():
        raise ValidationError("Attendance cannot be recorded for a future date.")
    return resolved_term


@login_required
@require_POST
def switch_workspace_view(request):
    """Switch the authenticated user's active session workspace without logging out."""
    workspace = (request.POST.get("workspace") or "").strip()
    workspaces_by_key = {w["key"]: w for w in get_available_workspaces(request.user)}
    if workspace == "teacher" and "teaching" in workspaces_by_key:
        workspace = "teaching"
    matched = workspaces_by_key.get(workspace)
    if not matched:
        messages.error(request, "Selected workspace is not available for your account.")
        return redirect("core:dashboard")

    request.session["active_workspace"] = workspace
    messages.success(request, f"Switched to {matched['label']}.")
    return redirect(reverse(matched["url_name"]))


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def teaching_hub_view(request):
    """Unified Teaching & Learning hub for assigned classes, preferences, reminders, and Form Master duties."""
    if not can_access_teaching_workspace(request.user):
        messages.error(request, "Access denied: Teaching workspace permission required.")
        return redirect("core:dashboard")

    profile = get_user_profile(request.user)
    selected_year, active_term = _resolve_active_year_and_term(request)

    if request.method == "POST" and selected_year and profile:
        action = (request.POST.get("action") or "").strip()
        if action == "add_reminder":
            title = request.POST.get("title", "")
            due_date = _parse_iso_date(request.POST.get("due_date"))
            cg_uid = _uuid_or_none(request.POST.get("class_group"))
            sub_uid = _uuid_or_none(request.POST.get("subject"))
            cg = ClassGroup.objects.filter(pk=cg_uid).first() if cg_uid else None
            subj = Subject.objects.filter(pk=sub_uid).first() if sub_uid else None
            notes = request.POST.get("notes", "")
            try:
                create_assessment_reminder(
                    academic_year=selected_year,
                    academic_term=active_term,
                    teacher=profile,
                    title=title,
                    due_date=due_date,
                    actor=request.user,
                    class_group=cg,
                    subject=subj,
                    notes=notes,
                )
                messages.success(request, "Assessment reminder saved.")
            except (ValidationError, PermissionDenied) as err:
                messages.error(
                    request,
                    err.message if hasattr(err, "message") else str(err),
                )
            return _redirect_with_year(
                request,
                "core:teaching_hub",
                selected_year,
                extra_params={"tab": (request.POST.get("tab") or "reminders").strip()},
            )

        elif action == "toggle_reminder":
            rem_uid = _uuid_or_none(request.POST.get("reminder_id"))
            reminder = (
                AssessmentReminder.objects.filter(pk=rem_uid, teacher=profile).first()
                if rem_uid
                else None
            )
            if reminder:
                toggle_assessment_reminder(reminder, actor=request.user)
                messages.success(
                    request,
                    f"Marked reminder '{reminder.title}' as "
                    + ("completed." if reminder.is_completed else "active."),
                )
            return _redirect_with_year(
                request,
                "core:teaching_hub",
                selected_year,
                extra_params={"tab": (request.POST.get("tab") or "reminders").strip()},
            )

    timetable = (
        TimeTable.objects.filter(academic_year=selected_year).first()
        if selected_year
        else None
    )

    my_assignments = (
        list(
            TeacherClassification.objects.filter(
                academic_year=selected_year, teacher=profile
            )
            .select_related("subject", "class_group", "subject__department")
            .order_by("class_group__name", "subject__name")
        )
        if (selected_year and profile)
        else []
    )
    my_form_classes = (
        list(
            FormMasterAssignment.objects.filter(
                academic_year=selected_year, teacher=profile, is_active=True
            )
            .select_related("class_group", "class_group__programme")
            .order_by("class_group__name")
        )
        if (selected_year and profile)
        else []
    )
    my_preference = (
        TeacherPreference.objects.filter(
            academic_year=selected_year, teacher=profile
        )
        .prefetch_related("preferred_timeslots")
        .first()
        if (selected_year and profile)
        else None
    )
    teacher_matrix = (
        build_teacher_timetable_matrix(timetable, profile)
        if (timetable and profile)
        else None
    )
    report_period = (request.GET.get("period") or "weekly").strip().lower()
    teacher_overview = get_teacher_workspace_overview(
        selected_year, active_term, profile, report_period=report_period
    )
    can_submit_conduct = can_submit_classroom_conduct(request.user)
    my_incident_count = (
        teacher_incidents_for_user(request.user)
        .filter(reported_by=request.user)
        .count()
        if can_submit_conduct
        else 0
    )

    assigned_class_groups = list(
        {tc.class_group_id: tc.class_group for tc in my_assignments}.values()
    )
    assigned_subjects = sorted(
        {tc.subject_id: tc.subject for tc in my_assignments}.values(),
        key=lambda s: s.name,
    )

    return render(
        request,
        "core/teachers/teaching_hub.html",
        {
            "selected_year": selected_year,
            "active_term": active_term,
            "timetable": timetable,
            "profile": profile,
            "my_assignments": my_assignments,
            "assigned_class_groups": assigned_class_groups,
            "assigned_subjects": assigned_subjects,
            "my_form_classes": my_form_classes,
            "my_preference": my_preference,
            "teacher_matrix": teacher_matrix,
            "teacher_overview": teacher_overview,
            "report_period": teacher_overview["period_report"]["key"],
            "report_period_choices": REPORT_PERIOD_CHOICES,
            "can_submit_conduct": can_submit_conduct,
            "my_incident_count": my_incident_count,
            **_requester_exeats_context(request.user),
            "today_iso": timezone.localdate().isoformat(),
            "is_preference_window_open": (
                timetable.is_preference_submission_open() if timetable else False
            ),
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def teacher_preferences_view(request):
    """Allow notified/assigned teachers to issue advisory day and timeslot preferences."""
    if not can_access_teaching_workspace(request.user):
        messages.error(request, "Access denied: Teaching workspace permission required.")
        return redirect("core:dashboard")

    profile = get_user_profile(request.user)
    selected_year, _ = _resolve_active_year_and_term(request)
    if not selected_year or not profile:
        messages.error(request, "An active Academic Year and staff profile are required.")
        return redirect("core:teaching_hub")

    timetable, created = TimeTable.objects.get_or_create(academic_year=selected_year)
    if created or not timetable.timeslots.exists():
        configure_yearly_bell_schedule(timetable)

    my_assignments = list(
        TeacherClassification.objects.filter(
            academic_year=selected_year, teacher=profile
        )
        .select_related("subject", "class_group")
        .order_by("class_group__name", "subject__name")
    )
    lesson_timeslots = list(
        TimeSlot.objects.filter(
            timetable=timetable, type=TimeSlot.SlotType.LESSON
        ).order_by("order", "start")
    )

    if request.method == "POST":
        preferred_days = request.POST.getlist("preferred_days")
        timeslot_ids = request.POST.getlist("preferred_timeslots")
        selected_slots = TimeSlot.objects.filter(
            timetable=timetable,
            pk__in=timeslot_ids,
            type=TimeSlot.SlotType.LESSON,
        )
        notes = request.POST.get("notes", "")
        try:
            submit_teacher_slot_preferences(
                academic_year=selected_year,
                teacher=profile,
                preferred_days=preferred_days,
                preferred_timeslots=selected_slots,
                notes=notes,
                enforce_window=True,
            )
            messages.success(
                request,
                "Your advisory teaching slot preferences have been saved. "
                "The timetable generator will evaluate them when building the school timetable.",
            )
            return _redirect_with_year(request, "core:teacher_preferences", selected_year)
        except ValidationError as err:
            messages.error(
                request,
                err.message if hasattr(err, "message") else "; ".join(err.messages),
            )

    existing_pref = (
        TeacherPreference.objects.filter(
            academic_year=selected_year, teacher=profile
        )
        .prefetch_related("preferred_timeslots")
        .first()
    )
    selected_day_set = set(existing_pref.preferred_days if existing_pref else [])
    selected_slot_ids = (
        {ts.pk for ts in existing_pref.preferred_timeslots.all()}
        if existing_pref
        else set()
    )

    return render(
        request,
        "core/teachers/preferences.html",
        {
            "selected_year": selected_year,
            "timetable": timetable,
            "my_assignments": my_assignments,
            "lesson_timeslots": lesson_timeslots,
            "day_choices": Period.Day.choices,
            "selected_day_set": selected_day_set,
            "selected_slot_ids": selected_slot_ids,
            "existing_pref": existing_pref,
            "is_preference_window_open": timetable.is_preference_submission_open(),
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def hod_dashboard_view(request):
    """HOD workspace to allocate department teachers, track teacher attendance, and send reminders."""
    profile = get_user_profile(request.user)
    is_admin = bool(request.user.is_superuser or (profile and profile.is_admin))
    if not (is_admin or (profile and profile.is_hod)):
        messages.error(request, "Access denied: HOD or Administrator role required.")
        return redirect("core:dashboard")

    campus_scope = get_campus_scope(request.user)
    scoped_class_groups = filter_queryset_by_campus(
        request.user, ClassGroup.objects.all()
    )
    selected_year, active_term = _resolve_active_year_and_term(request)
    scoped_teachers = filter_teachers_by_campus(
        UserProfile.objects.all(), campus_scope, selected_year
    )

    if is_admin:
        scoped_departments = list(Department.objects.order_by("name"))
    else:
        scoped_departments = list(
            Department.objects.filter(head=profile).order_by("name")
        )

    scoped_reminders = AssessmentReminder.objects.all()
    if campus_scope is not None:
        scoped_reminders = scoped_reminders.filter(
            Q(class_group__campus=campus_scope)
            | Q(class_group__isnull=True, teacher__in=scoped_teachers)
        )

    dept_id = (request.GET.get("department") or request.POST.get("department") or "").strip()
    dept_uid = _uuid_or_none(dept_id)
    if is_admin:
        active_department = (
            next((d for d in scoped_departments if dept_uid and d.pk == dept_uid), None)
        )
    else:
        active_department = (
            next((d for d in scoped_departments if dept_uid and d.pk == dept_uid), None)
            or (scoped_departments[0] if scoped_departments else None)
        )
    if not is_admin and dept_uid and (not active_department or active_department.pk != dept_uid):
        raise PermissionDenied("As HOD, you may only access departments you head.")
    target_date = _parse_iso_date(
        request.GET.get("attendance_date") or request.POST.get("attendance_date")
    )
    redirect_params = {}
    if dept_uid:
        redirect_params["department"] = str(dept_uid)
    if request.GET.get("attendance_date") or request.POST.get("attendance_date"):
        redirect_params["attendance_date"] = target_date.isoformat()
    requested_tab = (request.GET.get("tab") or request.POST.get("tab") or "").strip()
    if requested_tab in ("allocations", "attendance", "reminders"):
        redirect_params["tab"] = requested_tab
    redirect_params = redirect_params or None

    timetable = (
        TimeTable.objects.filter(academic_year=selected_year).first()
        if selected_year
        else None
    )
    dept_teacher_attendance = (
        get_department_teacher_attendance_summary(
            academic_year=selected_year,
            department=active_department,
            target_date=target_date,
            campus=campus_scope,
        )
        if selected_year and (is_admin or active_department is not None)
        else None
    )

    if request.method == "POST" and selected_year:
        action = request.POST.get("action", "")

        if action == "assign_teacher":
            subject_uid = _uuid_or_none(request.POST.get("subject"))
            class_uid = _uuid_or_none(request.POST.get("class_group"))
            teacher_uid = _uuid_or_none(request.POST.get("teacher"))
            subject = Subject.objects.filter(pk=subject_uid).first() if subject_uid else None
            class_group = scoped_class_groups.filter(pk=class_uid).first() if class_uid else None
            teacher = scoped_teachers.filter(pk=teacher_uid).select_related("user").first() if teacher_uid else None
            if not (subject and class_group and teacher):
                messages.error(request, "Please select a valid subject, class group, and teacher.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            joint_group = request.POST.get("joint_group", "")
            notify_now = bool(request.POST.get("notify_now"))
            try:
                assign_teacher_to_subject_class(
                    academic_year=selected_year,
                    teacher=teacher,
                    subject=subject,
                    class_group=class_group,
                    assigned_by=request.user,
                    joint_group=joint_group,
                    notify=notify_now,
                )
                messages.success(
                    request,
                    f"Assigned {teacher.user.get_full_name() or teacher.user.username} to teach "
                    f"{subject.display_label} in {class_group.name}"
                    + (" and notified teacher." if notify_now else "."),
                )
            except (PermissionDenied, ValidationError) as err:
                err_msg = (
                    "; ".join(err.messages)
                    if hasattr(err, "messages")
                    else str(err)
                )
                messages.error(request, err_msg)
            return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)

        elif action == "remove_assignment":
            tc_uid = _uuid_or_none(request.POST.get("classification_id"))
            tc = (
                filter_queryset_by_campus(
                    request.user,
                    TeacherClassification.objects.filter(
                        pk=tc_uid,
                        academic_year=selected_year,
                    ),
                    "class_group__campus_id",
                )
                .select_related("subject")
                .first()
                if tc_uid
                else None
            )
            if not tc:
                messages.error(request, "Allocation record not found.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            allowed_dept_ids = {d.pk for d in scoped_departments}
            if is_admin or tc.subject.department_id in allowed_dept_ids:
                tc.delete()
                messages.success(request, "Subject-class teacher assignment removed.")
            else:
                messages.error(request, "You may only remove assignments in your department.")
            return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)

        elif action == "notify_department":
            target_dept = active_department if not is_admin else (
                Department.objects.filter(pk=dept_uid).first() if dept_uid else None
            )
            if not is_admin and target_dept is None:
                messages.error(request, "No department is currently assigned to your HOD account.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            outcome = notify_assigned_teachers_for_year(
                academic_year=selected_year,
                department=target_dept,
                actor=request.user,
                campus=campus_scope,
            )
            if campus_scope is not None and not outcome["assignments_notified"]:
                messages.info(request, "No teachers are assigned to classes on your campus yet.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            messages.success(
                request,
                f"Notified {outcome['teachers_notified']} assigned teacher(s) across "
                f"{outcome['assignments_notified']} allocation(s).",
            )
            return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)

        elif action == "toggle_assessment_lock":
            cg_uid = _uuid_or_none(request.POST.get("class_group_id"))
            sub_uid = _uuid_or_none(request.POST.get("subject_id"))
            cg_obj = scoped_class_groups.filter(pk=cg_uid).first() if cg_uid else None
            sub_obj = (
                Subject.objects.select_related("department").filter(pk=sub_uid).first()
                if sub_uid
                else None
            )
            if not (cg_obj and sub_obj):
                messages.error(request, "Invalid class group or subject for gradebook lock.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            allowed_dept_ids = {d.pk for d in scoped_departments}
            if not (is_admin or sub_obj.department_id in allowed_dept_ids):
                messages.error(request, "You may only lock or unlock assessments in your department.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            tc_match = (
                TeacherClassification.objects.filter(
                    academic_year=selected_year,
                    class_group=cg_obj,
                    subject=sub_obj,
                )
                .select_related("teacher")
                .first()
            )
            target_assessment, _ = Assessment.objects.get_or_create(
                academic_year=selected_year,
                academic_term=active_term,
                class_group=cg_obj,
                subject=sub_obj,
                defaults={"teacher": tc_match.teacher if tc_match else profile},
            )
            desired_raw = (request.POST.get("locked") or "").strip().lower()
            desired_locked = (
                desired_raw in {"1", "true", "yes"}
                if desired_raw
                else (not target_assessment.is_locked)
            )
            try:
                set_assessment_lock_state(
                    target_assessment, locked=desired_locked, actor=request.user
                )
                state_word = "locked" if desired_locked else "unlocked"
                messages.success(
                    request,
                    f"Gradebook for {cg_obj.name} — {sub_obj.display_label} is now {state_word}.",
                )
            except PermissionDenied as err:
                messages.error(request, str(err))
            return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)

        elif action == "record_teacher_attendance":
            single_teacher_uid = _uuid_or_none(request.POST.get("teacher"))
            saved_count = 0
            try:
                resolved_term = _validate_operational_window(
                    selected_year,
                    active_term,
                    attendance_date=target_date,
                )
                with transaction.atomic():
                    if single_teacher_uid:
                        t_prof = scoped_teachers.filter(pk=single_teacher_uid).first()
                        st_val = (request.POST.get("status") or "").strip()
                        if t_prof and st_val:
                            record_teacher_attendance(
                                academic_year=selected_year,
                                academic_term=resolved_term,
                                teacher=t_prof,
                                status=st_val,
                                attendance_date=target_date,
                                department=active_department,
                                check_in_time=_parse_optional_time(
                                    request.POST.get("check_in_time")
                                ),
                                recorded_by=request.user,
                                remarks=request.POST.get("remarks", ""),
                            )
                            saved_count = 1
                    elif dept_teacher_attendance:
                        for row in dept_teacher_attendance["rows"]:
                            t_prof = row["teacher"]
                            st_val = (request.POST.get(f"status_{t_prof.pk}") or "").strip()
                            if not st_val:
                                continue
                            rem_val = request.POST.get(f"remarks_{t_prof.pk}", "")
                            chk_val = _parse_optional_time(
                                request.POST.get(f"check_in_time_{t_prof.pk}")
                            )
                            record_teacher_attendance(
                                academic_year=selected_year,
                                academic_term=resolved_term,
                                teacher=t_prof,
                                status=st_val,
                                attendance_date=target_date,
                                department=active_department,
                                check_in_time=chk_val,
                                recorded_by=request.user,
                                remarks=rem_val,
                            )
                            saved_count += 1
                if saved_count:
                    messages.success(
                        request,
                        f"Saved teacher attendance for {saved_count} staff member(s) on {target_date:%d %b %Y}.",
                    )
                else:
                    messages.info(request, "Select a teacher attendance status to save.")
            except (ValidationError, PermissionDenied) as err:
                err_msg = "; ".join(err.messages) if hasattr(err, "messages") else str(err)
                messages.error(request, err_msg)
            return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)

        elif action == "send_assessment_reminder":
            t_uid = _uuid_or_none(request.POST.get("teacher"))
            sub_uid = _uuid_or_none(request.POST.get("subject"))
            cg_uid = _uuid_or_none(request.POST.get("class_group"))
            reminder_class = scoped_class_groups.filter(pk=cg_uid).first() if cg_uid else None
            if cg_uid and reminder_class is None:
                messages.error(request, "Select a valid class group for the assessment reminder.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            t_prof = scoped_teachers.filter(pk=t_uid).select_related("user").first() if t_uid else None
            if not t_prof:
                messages.error(request, "Select a valid teacher for the assessment reminder.")
                return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)
            due_date = _parse_iso_date(request.POST.get("due_date"))
            try:
                create_assessment_reminder(
                    academic_year=selected_year,
                    academic_term=active_term,
                    teacher=t_prof,
                    title=request.POST.get("title", ""),
                    due_date=due_date,
                    actor=request.user,
                    class_group=reminder_class,
                    subject=Subject.objects.filter(pk=sub_uid).first() if sub_uid else None,
                    notes=request.POST.get("notes", ""),
                )
                messages.success(
                    request,
                    f"Sent assessment reminder to {t_prof.user.get_full_name() or t_prof.user.username}.",
                )
            except (ValidationError, PermissionDenied) as err:
                messages.error(request, err.message if hasattr(err, "message") else str(err))
            return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)

        elif action == "toggle_reminder":
            rem_uid = _uuid_or_none(request.POST.get("reminder_id"))
            reminder = (
                scoped_reminders.select_related("subject", "teacher")
                .filter(pk=rem_uid)
                .first()
                if rem_uid
                else None
            )
            if reminder:
                try:
                    toggle_assessment_reminder(reminder, actor=request.user)
                    messages.success(
                        request,
                        f"Marked reminder '{reminder.title}' as "
                        + ("completed." if reminder.is_completed else "active."),
                    )
                except PermissionDenied as err:
                    messages.error(request, str(err))
            return _redirect_with_year(request, "core:hod_dashboard", selected_year, extra_params=redirect_params)

    allowed_dept_ids = [d.pk for d in scoped_departments]
    if not allowed_dept_ids:
        subjects = []
    elif (active_department and not is_admin) or (is_admin and active_department and dept_id):
        subjects = list(
            Subject.objects.filter(department=active_department)
            .select_related("department")
            .order_by("name")
        )
    else:
        subjects = list(
            Subject.objects.filter(department_id__in=allowed_dept_ids)
            .select_related("department")
            .order_by("name")
        )

    dept_ids_for_query = (
        [active_department.pk] if (active_department and (dept_id or not is_admin)) else allowed_dept_ids
    )
    allocations = (
        list(
            filter_queryset_by_campus(
                request.user,
                TeacherClassification.objects.filter(
                    academic_year=selected_year,
                    subject__department_id__in=dept_ids_for_query,
                ),
                "class_group__campus_id",
            )
            .select_related("teacher__user", "subject", "subject__department", "class_group")
            .order_by("class_group__name", "subject__name")
        )
        if (selected_year and dept_ids_for_query)
        else []
    )
    department_reminders = (
        list(
            scoped_reminders.filter(academic_year=selected_year)
            .filter(
                Q(subject__department_id__in=dept_ids_for_query)
                | Q(teacher__department_id__in=dept_ids_for_query)
            )
            .select_related("teacher__user", "subject", "class_group")
            .order_by("is_completed", "due_date")[:12]
        )
        if (selected_year and dept_ids_for_query)
        else []
    )

    days_to_generation = None
    if timetable and timetable.planned_generation_date:
        days_to_generation = (timetable.planned_generation_date - timezone.localdate()).days

    locked_pairs = (
        set(
            Assessment.objects.filter(
                academic_year=selected_year,
                academic_term=active_term,
                is_locked=True,
            ).values_list("class_group_id", "subject_id")
        )
        if selected_year
        else set()
    )
    for tc in allocations:
        tc.assessment_is_locked = (tc.class_group_id, tc.subject_id) in locked_pairs

    eligible_teachers_qs = filter_teachers_by_campus(
        get_teaching_eligible_profiles_queryset(), campus_scope, selected_year
    )
    if is_admin:
        department_teachers = eligible_teachers_qs
    elif dept_ids_for_query:
        dept_filter = Q(department_id__in=dept_ids_for_query)
        if selected_year:
            dept_filter |= Q(
                teaching_classifications__academic_year=selected_year,
                teaching_classifications__subject__department_id__in=dept_ids_for_query,
            )
        department_teachers = eligible_teachers_qs.filter(dept_filter).distinct()
    else:
        department_teachers = eligible_teachers_qs.none()

    return render(
        request,
        "core/teachers/hod_dashboard.html",
        {
            "selected_year": selected_year,
            "timetable": timetable,
            "days_to_generation": days_to_generation,
            "scoped_departments": scoped_departments,
            "active_department": active_department,
            "subjects": subjects,
            "class_groups": scoped_class_groups.order_by("name"),
            "teachers": eligible_teachers_qs,
            "department_teachers": department_teachers,
            "allocations": allocations,
            "pending_notify_count": sum(1 for a in allocations if not a.notified_at),
            "dept_teacher_attendance": dept_teacher_attendance,
            "teacher_attendance_statuses": TeacherAttendance.Status.choices,
            "attendance_date_iso": target_date.isoformat(),
            "department_reminders": department_reminders,
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def academic_head_dashboard_view(request):
    """Academic Head oversight of the school, or of the campus they are assigned to: teacher/student attendance, SBA, conduct & Form Masters."""
    if not is_academic_head_or_admin(request.user):
        messages.error(request, "Access denied: Academic Head or Administrator role required.")
        return redirect("core:dashboard")

    campus_scope = get_campus_scope(request.user)
    scoped_class_groups = filter_queryset_by_campus(
        request.user, ClassGroup.objects.all()
    )
    selected_year, active_term = _resolve_active_year_and_term(request)
    if not selected_year:
        messages.error(request, "Create an Academic Year first.")
        return redirect("core:timetable_curriculum")
    scoped_teachers = filter_teachers_by_campus(
        UserProfile.objects.all(), campus_scope, selected_year
    )

    target_date = _parse_iso_date(
        request.GET.get("attendance_date") or request.POST.get("attendance_date")
    )
    dept_uid = _uuid_or_none(request.GET.get("department") or request.POST.get("department"))
    selected_department = Department.objects.filter(pk=dept_uid).first() if dept_uid else None
    redirect_params = {}
    if selected_department:
        redirect_params["department"] = str(selected_department.pk)
    if request.GET.get("attendance_date") or request.POST.get("attendance_date"):
        redirect_params["attendance_date"] = target_date.isoformat()
    requested_tab = (request.GET.get("tab") or request.POST.get("tab") or "").strip()
    if requested_tab in ("overview", "attendance", "form_masters"):
        redirect_params["tab"] = requested_tab
    redirect_params = redirect_params or None

    teacher_attendance = get_department_teacher_attendance_summary(
        academic_year=selected_year,
        department=selected_department,
        target_date=target_date,
        campus=campus_scope,
    )

    if request.method == "POST":
        action = request.POST.get("action", "")

        if action == "assign_form_master":
            class_uid = _uuid_or_none(request.POST.get("class_group"))
            teacher_uid = _uuid_or_none(request.POST.get("teacher"))
            class_group = scoped_class_groups.filter(pk=class_uid).first() if class_uid else None
            teacher = scoped_teachers.filter(pk=teacher_uid).select_related("user").first() if teacher_uid else None
            if not (class_group and teacher):
                messages.error(request, "Please select both a valid Class Group and Teacher.")
                return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)
            notes = request.POST.get("notes", "")
            try:
                assign_or_reassign_form_master(
                    academic_year=selected_year,
                    class_group=class_group,
                    teacher=teacher,
                    actor=request.user,
                    notes=notes,
                    notify=True,
                )
                messages.success(
                    request,
                    f"Assigned {teacher.user.get_full_name() or teacher.user.username} as {staff_role_label(StaffRole.FORM_MASTER)} for "
                    f"{class_group.name} ({selected_year.name}).",
                )
            except (ValidationError, PermissionDenied) as err:
                err_msg = "; ".join(err.messages) if hasattr(err, "messages") else str(err)
                messages.error(request, err_msg)
            return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)

        elif action == "rollover_form_masters":
            source_uid = _uuid_or_none(request.POST.get("source_year"))
            source_year = AcademicYear.objects.filter(pk=source_uid).first() if source_uid else None
            if not source_year:
                messages.error(request, "Please select a valid source Academic Year to carry over.")
                return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)
            overwrite = bool(request.POST.get("overwrite"))
            outcome = carry_over_form_masters_to_year(
                source_year=source_year,
                target_year=selected_year,
                actor=request.user,
                overwrite_existing=overwrite,
                notify=True,
                campus_id=campus_scope.pk if campus_scope is not None else None,
            )
            messages.success(
                request,
                f"Assigned {outcome['assigned_count']} {staff_role_label(StaffRole.FORM_MASTER)}(s) from {source_year.name} to {selected_year.name}.",
            )
            return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)

        elif action == "toggle_assessment_lock":
            cg_uid = _uuid_or_none(request.POST.get("class_group_id"))
            sub_uid = _uuid_or_none(request.POST.get("subject_id"))
            cg_obj = scoped_class_groups.filter(pk=cg_uid).first() if cg_uid else None
            sub_obj = (
                Subject.objects.select_related("department").filter(pk=sub_uid).first()
                if sub_uid
                else None
            )
            if not (cg_obj and sub_obj):
                messages.error(request, "Invalid class group or subject for gradebook lock.")
                return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)
            tc_match = (
                TeacherClassification.objects.filter(
                    academic_year=selected_year,
                    class_group=cg_obj,
                    subject=sub_obj,
                )
                .select_related("teacher")
                .first()
            )
            target_assessment, _ = Assessment.objects.get_or_create(
                academic_year=selected_year,
                academic_term=active_term,
                class_group=cg_obj,
                subject=sub_obj,
                defaults={"teacher": tc_match.teacher if tc_match else None},
            )
            desired_raw = (request.POST.get("locked") or "").strip().lower()
            desired_locked = (
                desired_raw in {"1", "true", "yes"}
                if desired_raw
                else (not target_assessment.is_locked)
            )
            try:
                set_assessment_lock_state(
                    target_assessment, locked=desired_locked, actor=request.user
                )
                state_word = "locked" if desired_locked else "unlocked"
                messages.success(
                    request,
                    f"Gradebook for {cg_obj.name} — {sub_obj.display_label} is now {state_word}.",
                )
            except PermissionDenied as err:
                messages.error(request, str(err))
            return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)

        elif action == "record_teacher_attendance":
            single_teacher_uid = _uuid_or_none(request.POST.get("teacher"))
            saved_count = 0
            try:
                resolved_term = _validate_operational_window(
                    selected_year,
                    active_term,
                    attendance_date=target_date,
                )
                with transaction.atomic():
                    if single_teacher_uid:
                        t_prof = scoped_teachers.filter(pk=single_teacher_uid).first()
                        st_val = (request.POST.get("status") or "").strip()
                        if t_prof and st_val:
                            record_teacher_attendance(
                                academic_year=selected_year,
                                academic_term=resolved_term,
                                teacher=t_prof,
                                status=st_val,
                                attendance_date=target_date,
                                department=selected_department,
                                check_in_time=_parse_optional_time(
                                    request.POST.get("check_in_time")
                                ),
                                recorded_by=request.user,
                                remarks=request.POST.get("remarks", ""),
                            )
                            saved_count = 1
                    else:
                        for row in teacher_attendance["rows"]:
                            t_prof = row["teacher"]
                            st_val = (request.POST.get(f"status_{t_prof.pk}") or "").strip()
                            if not st_val:
                                continue
                            rem_val = request.POST.get(f"remarks_{t_prof.pk}", "")
                            chk_val = _parse_optional_time(
                                request.POST.get(f"check_in_time_{t_prof.pk}")
                            )
                            record_teacher_attendance(
                                academic_year=selected_year,
                                academic_term=resolved_term,
                                teacher=t_prof,
                                status=st_val,
                                attendance_date=target_date,
                                department=selected_department or t_prof.department,
                                check_in_time=chk_val,
                                recorded_by=request.user,
                                remarks=rem_val,
                            )
                            saved_count += 1
                if saved_count:
                    messages.success(
                        request,
                        f"Saved attendance for {saved_count} teacher(s) on {target_date:%d %b %Y}.",
                    )
                else:
                    messages.info(request, "Select a teacher attendance status to save.")
            except (ValidationError, PermissionDenied) as err:
                err_msg = "; ".join(err.messages) if hasattr(err, "messages") else str(err)
                messages.error(request, err_msg)
            return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)

        elif action == "create_assessment_reminder":
            t_uid = _uuid_or_none(request.POST.get("teacher"))
            t_prof = scoped_teachers.filter(pk=t_uid).select_related("user").first() if t_uid else None
            if not t_prof:
                messages.error(request, "Select a valid teacher for the assessment reminder.")
                return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)
            sub_uid = _uuid_or_none(request.POST.get("subject"))
            cg_uid = _uuid_or_none(request.POST.get("class_group"))
            reminder_class = scoped_class_groups.filter(pk=cg_uid).first() if cg_uid else None
            if cg_uid and reminder_class is None:
                messages.error(request, "Select a valid class group for the assessment reminder.")
                return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)
            due_date = _parse_iso_date(request.POST.get("due_date"))
            try:
                create_assessment_reminder(
                    academic_year=selected_year,
                    academic_term=active_term,
                    teacher=t_prof,
                    title=request.POST.get("title", ""),
                    due_date=due_date,
                    actor=request.user,
                    class_group=reminder_class,
                    subject=Subject.objects.filter(pk=sub_uid).first() if sub_uid else None,
                    notes=request.POST.get("notes", ""),
                )
                messages.success(request, "Assessment reminder dispatched.")
            except (ValidationError, PermissionDenied) as err:
                messages.error(request, err.message if hasattr(err, "message") else str(err))
            return _redirect_with_year(request, "core:academic_head_dashboard", selected_year, extra_params=redirect_params)

    overview = get_academic_head_overview(
        selected_year, target_date=target_date, campus=campus_scope
    )
    class_groups = list(
        scoped_class_groups.select_related("programme", "form_master__user").order_by("name")
    )
    assignments_by_class = {
        a.class_group_id: a
        for a in FormMasterAssignment.objects.filter(
            academic_year=selected_year
        ).select_related("teacher__user", "class_group")
    }
    class_rows = [
        {
            "class_group": cg,
            "assignment": assignments_by_class.get(cg.pk),
        }
        for cg in class_groups
    ]
    other_years = list(
        AcademicYear.objects.exclude(pk=selected_year.pk).order_by("-start_date")
    )

    return render(
        request,
        "core/teachers/academic_head_dashboard.html",
        {
            "selected_year": selected_year,
            "overview": overview,
            "class_rows": class_rows,
            "teachers": filter_teachers_by_campus(
                get_teaching_eligible_profiles_queryset(), campus_scope, selected_year
            ),
            "form_master_candidates": filter_teachers_by_campus(
                get_form_master_eligible_profiles_queryset(), campus_scope, selected_year
            ),
            "other_years": other_years,
            "teacher_attendance": teacher_attendance,
            "teacher_attendance_statuses": TeacherAttendance.Status.choices,
            "attendance_date_iso": target_date.isoformat(),
            "departments": list(Department.objects.order_by("name")),
            "selected_department": selected_department,
            "subjects": list(Subject.objects.order_by("name")),
            "class_groups": class_groups,
        },
    )


def _handle_form_master_workspace(
    request,
    *,
    class_group: Optional[ClassGroup] = None,
    template_name: str = "core/teachers/form_master_dashboard.html",
    route_name: str = "core:form_master_dashboard",
    route_kwargs: Optional[dict] = None,
):
    if not is_form_master_user(request.user):
        messages.error(request, f"Access denied: Assigned {staff_role_label(StaffRole.FORM_MASTER)} role required.")
        return redirect("core:dashboard")

    profile = get_user_profile(request.user)
    selected_year, active_term = _resolve_active_year_and_term(request)
    if not selected_year:
        messages.error(request, "No active Academic Year found.")
        return redirect("core:dashboard")

    assigned_ids = set(
        FormMasterAssignment.objects.filter(
            academic_year=selected_year,
            teacher=profile,
            is_active=True,
        ).values_list("class_group_id", flat=True)
    )
    is_live_year = selected_year.is_current or not AcademicYear.objects.filter(
        is_current=True
    ).exists()
    if is_live_year:
        taken_in_year_ids = set(
            FormMasterAssignment.objects.filter(
                academic_year=selected_year,
                is_active=True,
            ).values_list("class_group_id", flat=True)
        )
        direct_ids = set(
            ClassGroup.objects.filter(form_master=profile)
            .exclude(pk__in=taken_in_year_ids)
            .values_list("pk", flat=True)
        )
    else:
        direct_ids = set()
    managed_classes = list(
        ClassGroup.objects.filter(pk__in=(assigned_ids | direct_ids))
        .select_related("programme", "form_master__user")
        .order_by("name")
    )

    if class_group is not None:
        if all(c.pk != class_group.pk for c in managed_classes):
            raise PermissionDenied(
                "You may only access class groups assigned to you as "
                f"{staff_role_label(StaffRole.FORM_MASTER)}."
            )
    else:
        cg_uid = _uuid_or_none(
            request.GET.get("class_group") or request.POST.get("class_group")
        )
        if cg_uid:
            class_group = next((c for c in managed_classes if c.pk == cg_uid), None)
            if class_group is None:
                raise PermissionDenied(
                    "You may only access class groups assigned to you as "
                    f"{staff_role_label(StaffRole.FORM_MASTER)}."
                )
        if class_group is None and managed_classes:
            class_group = managed_classes[0]

    target_date = _parse_iso_date(
        request.GET.get("attendance_date") or request.POST.get("attendance_date")
    )

    if class_group is None:
        return render(
            request,
            template_name,
            {
                "selected_year": selected_year,
                "active_term": active_term,
                "class_group": None,
                "managed_classes": managed_classes,
                "overview": None,
                "daily_sheet": None,
                "class_attendance_statuses": ClassAttendanceRecord.Status.choices,
                "attendance_date_iso": target_date.isoformat(),
                "disciplinary_codes": [],
                "class_matrix": None,
                "can_report_conduct": can_submit_classroom_conduct(request.user),
                **_requester_exeats_context(request.user),
            },
        )

    redirect_extra = {"attendance_date": target_date.isoformat()}
    if route_name == "core:form_master_dashboard":
        redirect_extra["class_group"] = str(class_group.pk)
    period_param = (request.GET.get("period") or request.POST.get("period") or "").strip()
    if period_param:
        redirect_extra["period"] = period_param

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        if action == "save_class_attendance":
            enrolled = list(
                Student.objects.filter(
                    class_group=class_group,
                    status=Student.EnrollmentStatus.ENROLLED,
                ).order_by("full_name")
            )
            status_map = {}
            remarks_map = {}
            for st in enrolled:
                st_val = (request.POST.get(f"status_{st.pk}") or "").strip()
                if st_val:
                    status_map[st.pk] = st_val
                remarks_map[st.pk] = request.POST.get(f"remarks_{st.pk}", "")
            try:
                resolved_term = _validate_operational_window(
                    selected_year,
                    active_term,
                    attendance_date=target_date,
                )
                record_daily_class_attendance(
                    academic_year=selected_year,
                    academic_term=resolved_term,
                    class_group=class_group,
                    actor=request.user,
                    status_by_student_id=status_map,
                    remarks_by_student_id=remarks_map,
                    attendance_date=target_date,
                    notes=request.POST.get("notes", ""),
                )
                messages.success(
                    request,
                    f"Daily class attendance saved for {class_group.name} ({target_date:%d %b %Y}).",
                )
            except (ValidationError, PermissionDenied) as err:
                err_msg = "; ".join(err.messages) if hasattr(err, "messages") else str(err)
                messages.error(request, err_msg)
            return _redirect_with_year(
                request,
                route_name,
                selected_year,
                extra_params=redirect_extra,
                **(route_kwargs or {}),
            )

        elif action == "report_student_conduct":
            student_uid = _uuid_or_none(request.POST.get("student"))
            code_uid = _uuid_or_none(request.POST.get("code"))
            student = (
                Student.objects.filter(
                    pk=student_uid,
                    class_group=class_group,
                    status=Student.EnrollmentStatus.ENROLLED,
                ).first()
                if student_uid
                else None
            )
            code = (
                DisciplinaryCode.objects.filter(pk=code_uid, is_active=True).first()
                if code_uid
                else None
            )
            if not (student and code):
                messages.error(
                    request,
                    "Please choose an enrolled student in this class and an active conduct category.",
                )
                return _redirect_with_year(
                    request,
                    route_name,
                    selected_year,
                    extra_params=redirect_extra,
                    **(route_kwargs or {}),
                )
            try:
                report = submit_teacher_incident(
                    actor=request.user,
                    student=student,
                    code=code,
                    description=request.POST.get("description", ""),
                    immediate_action=request.POST.get("immediate_action", ""),
                )
                messages.success(
                    request,
                    f"Conduct report for {student.full_name} "
                    + (
                        "recorded."
                        if report.status == TeacherIncidentReport.Status.RECORDED
                        else "submitted for leadership review."
                    ),
                )
            except (ValidationError, PermissionDenied) as err:
                if hasattr(err, "message_dict"):
                    err_text = "; ".join(
                        f"{k}: {', '.join(v)}" for k, v in err.message_dict.items()
                    )
                else:
                    err_text = err.message if hasattr(err, "message") else str(err)
                messages.error(request, err_text)
            return _redirect_with_year(
                request,
                route_name,
                selected_year,
                extra_params=redirect_extra,
                **(route_kwargs or {}),
            )

    report_period = (request.GET.get("period") or "weekly").strip().lower()
    try:
        overview = get_form_master_class_overview(
            academic_year=selected_year,
            class_group=class_group,
            actor=request.user,
            target_date=target_date,
            report_period=report_period,
            active_term=active_term,
        )
    except PermissionDenied as err:
        messages.error(request, str(err))
        return redirect("core:dashboard")

    timetable = TimeTable.objects.filter(academic_year=selected_year).first()
    class_matrix = (
        build_classroom_timetable_matrix(timetable, class_group)
        if timetable
        else None
    )

    return render(
        request,
        template_name,
        {
            "selected_year": selected_year,
            "active_term": active_term,
            "overview": overview,
            "daily_sheet": overview["daily_sheet"],
            "report_period": overview["period_report"]["key"],
            "report_period_choices": REPORT_PERIOD_CHOICES,
            "class_group": class_group,
            "class_uses_secondary": _class_uses_secondary(class_group),
            "managed_classes": managed_classes,
            "class_attendance_statuses": _attendance_choices(class_group),
            "attendance_date_iso": target_date.isoformat(),
            "disciplinary_codes": list(
                DisciplinaryCode.objects.filter(is_active=True).order_by("severity", "name")
            ),
            "class_matrix": class_matrix,
            "can_report_conduct": can_submit_classroom_conduct(request.user),
            **_requester_exeats_context(request.user),
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def form_master_dashboard_view(request):
    """Dedicated Form Master workspace: daily class attendance, conduct reporting & academic oversight."""
    return _handle_form_master_workspace(
        request,
        template_name="core/teachers/form_master_dashboard.html",
        route_name="core:form_master_dashboard",
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def form_master_detail_view(request, class_pk):
    """Form Master class affairs oversight view (daily register, conduct, lesson attendance, SBA, timetable)."""
    class_group = get_object_or_404(
        ClassGroup.objects.select_related("programme", "form_master__user"), pk=class_pk
    )
    return _handle_form_master_workspace(
        request,
        class_group=class_group,
        template_name="core/teachers/form_master_detail.html",
        route_name="core:form_master_detail",
        route_kwargs={"class_pk": class_group.pk},
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def lesson_attendance_view(request, class_pk, subject_pk):
    """Record per-student lesson attendance for a (ClassGroup, Subject)."""
    if not can_access_teaching_workspace(request.user):
        messages.error(request, "Access denied: Teaching workspace permission required.")
        return redirect("core:dashboard")

    profile = get_user_profile(request.user)
    class_group = get_object_or_404(ClassGroup, pk=class_pk)
    subject = get_object_or_404(Subject.objects.select_related("department"), pk=subject_pk)
    selected_year, active_term = _resolve_active_year_and_term(
        request, class_group=class_group
    )

    if not _can_teach_or_oversee(
        request.user, profile, class_group, subject, academic_year=selected_year
    ):
        raise PermissionDenied("You are not assigned to record attendance for this class and subject.")

    students = list(students_taking(class_group, subject, selected_year))

    target_date = _parse_iso_date(
        request.GET.get("attendance_date") or request.POST.get("attendance_date")
    )
    selected_period_uid = _uuid_or_none(
        request.GET.get("period_id") or request.POST.get("period_id")
    )
    selected_period = (
        Period.objects.filter(
            pk=selected_period_uid,
            timetable__academic_year=selected_year,
            timeslot__type=TimeSlot.SlotType.LESSON,
        )
        .select_related("timeslot")
        .first()
        if (selected_period_uid and selected_year)
        else None
    )

    if request.method == "POST" and selected_year:
        topic_taught = request.POST.get("topic_taught", "")
        session_remarks = request.POST.get("remarks", "")

        status_map = {}
        remarks_map = {}
        for st in students:
            st_val = (request.POST.get(f"status_{st.pk}") or "").strip()
            if st_val:
                status_map[st.pk] = st_val
            remarks_map[st.pk] = request.POST.get(f"remarks_{st.pk}", "")

        try:
            resolved_term = _validate_operational_window(
                selected_year,
                active_term,
                attendance_date=target_date,
            )
            record_lesson_attendance(
                academic_year=selected_year,
                academic_term=resolved_term,
                class_group=class_group,
                subject=subject,
                teacher=profile,
                status_by_student_id=status_map,
                remarks_by_student_id=remarks_map,
                attendance_date=target_date,
                period=selected_period,
                topic_taught=topic_taught,
                remarks=session_remarks,
            )
            messages.success(
                request,
                f"Lesson attendance saved for {class_group.name} — {subject.display_label} ({target_date}).",
            )
        except (ValidationError, PermissionDenied) as err:
            err_msg = "; ".join(err.messages) if hasattr(err, "messages") else str(err)
            messages.error(request, err_msg)
        extra_params = {"attendance_date": target_date.isoformat()}
        if selected_period:
            extra_params["period_id"] = str(selected_period.pk)
        return _redirect_with_year(
            request,
            "core:lesson_attendance",
            selected_year,
            extra_params=extra_params,
            class_pk=class_group.pk,
            subject_pk=subject.pk,
        )

    lesson_sheet = get_lesson_attendance_sheet(
        academic_year=selected_year,
        class_group=class_group,
        subject=subject,
        teacher=profile,
        target_date=target_date,
        period=selected_period,
    )
    if selected_period is None and lesson_sheet.get("session") and lesson_sheet["session"].period_id:
        selected_period = lesson_sheet["session"].period

    recent_sessions = (
        list(
            LessonAttendance.objects.filter(
                academic_year=selected_year,
                class_group=class_group,
                subject=subject,
            )
            .prefetch_related("records")
            .order_by("-date", "-created_at")[:10]
        )
        if selected_year
        else []
    )

    timetable = (
        TimeTable.objects.filter(academic_year=selected_year).first()
        if selected_year
        else None
    )
    periods = (
        list(
            Period.objects.filter(
                timetable=timetable, timeslot__type=TimeSlot.SlotType.LESSON
            )
            .select_related("timeslot")
            .order_by("day", "timeslot__order")
        )
        if timetable
        else []
    )

    return render(
        request,
        "core/teachers/mark_attendance.html",
        {
            "selected_year": selected_year,
            "active_term": active_term,
            "class_group": class_group,
            "subject": subject,
            "class_uses_secondary": _class_uses_secondary(class_group),
            "students": students,
            "lesson_sheet": lesson_sheet,
            "status_choices": LessonAttendanceRecord.Status.choices,
            "recent_sessions": recent_sessions,
            "periods": periods,
            "selected_period": selected_period,
            "today_iso": target_date.isoformat(),
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def subject_assessment_view(request, class_pk, subject_pk):
    """Manage SBA ClassWork exercises, Terminal Exam marks, and grading."""
    profile = get_user_profile(request.user)
    class_group = get_object_or_404(ClassGroup, pk=class_pk)
    subject = get_object_or_404(
        Subject.objects.select_related("department"), pk=subject_pk
    )
    selected_year, active_term = _resolve_active_year_and_term(
        request, class_group=class_group
    )
    if not can_access_class_group(
        request.user, class_group, academic_year=selected_year
    ):
        raise Http404("No class group matches the given query.")

    is_assigned_teacher = bool(
        request.user.is_superuser
        or (
            selected_year
            and profile
            and TeacherClassification.objects.filter(
                academic_year=selected_year,
                teacher=profile,
                class_group=class_group,
                subject=subject,
            ).exists()
        )
    )
    can_lock = can_lock_subject_assessment(request.user, subject)
    is_class_form_master = bool(
        selected_year
        and profile
        and (
            FormMasterAssignment.objects.filter(
                academic_year=selected_year,
                class_group=class_group,
                teacher=profile,
                is_active=True,
            ).exists()
            or class_group.form_master_id == profile.pk
        )
    )
    has_gradebook_view_access = (
        is_assigned_teacher or can_lock or is_class_form_master
    )
    if not (
        can_access_teaching_workspace(request.user) or can_lock
    ):
        messages.error(
            request,
            "Access denied: Teaching or Academic Leadership permission required.",
        )
        return redirect("core:dashboard")

    if not has_gradebook_view_access:
        raise PermissionDenied(
            "You are not assigned to view or manage assessments for this class and subject."
        )

    if not selected_year:
        messages.error(
            request, "Create an Academic Year before entering assessment marks."
        )
        return redirect("core:teaching_hub")

    assigned_tc = (
        TeacherClassification.objects.filter(
            academic_year=selected_year,
            class_group=class_group,
            subject=subject,
        )
        .select_related("teacher")
        .first()
    )
    default_teacher = (
        profile
        if is_assigned_teacher and profile is not None
        else (assigned_tc.teacher if assigned_tc else profile)
    )

    assessment, _ = Assessment.objects.get_or_create(
        academic_year=selected_year,
        academic_term=active_term,
        class_group=class_group,
        subject=subject,
        defaults={"teacher": default_teacher},
    )
    examination, _ = Examination.objects.get_or_create(
        assessment=assessment,
        defaults={
            "title": "End of Term Examination",
            "max_score": Decimal("100.00"),
        },
    )

    students = list(students_taking(class_group, subject, selected_year))
    classworks = list(assessment.classworks.order_by("date_conducted", "created_at"))

    if request.method == "POST":
        action = request.POST.get("action", "")

        if action == "toggle_lock":
            if not can_lock:
                raise PermissionDenied(
                    "Only the HOD for this department, Academic Head, or Admin may lock or unlock assessments."
                )
            desired_raw = (request.POST.get("locked") or "").strip().lower()
            desired_locked = (
                desired_raw in {"1", "true", "yes"}
                if desired_raw
                else (not assessment.is_locked)
            )
            set_assessment_lock_state(
                assessment, locked=desired_locked, actor=request.user
            )
            state_word = "locked" if desired_locked else "unlocked"
            messages.success(
                request,
                f"Gradebook for {class_group.name} — {subject.display_label} is now {state_word}.",
            )
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        if not is_assigned_teacher:
            raise PermissionDenied(
                "Only the assigned Subject Teacher may enter or modify SBA and examination marks."
            )

        try:
            _validate_operational_window(selected_year, active_term)
        except ValidationError as err:
            err_msg = "; ".join(err.messages) if hasattr(err, "messages") else str(err)
            messages.error(request, err_msg)
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        if action == "update_weights":
            try:
                cw_pct = Decimal(request.POST.get("classwork_percentage", "30.00"))
                ex_pct = Decimal(request.POST.get("exam_percentage", "70.00"))
                update_assessment_weights(
                    assessment,
                    classwork_percentage=cw_pct,
                    exam_percentage=ex_pct,
                )
                messages.success(
                    request,
                    "Assessment weight configuration updated and totals recalculated.",
                )
            except (InvalidOperation, ValidationError) as err:
                messages.error(request, f"Could not update assessment weights: {err}")
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        elif action == "add_classwork":
            title = (request.POST.get("title") or "Class Exercise").strip()
            try:
                max_score = Decimal(request.POST.get("max_score", "20.00"))
                date_raw = (request.POST.get("date_conducted") or "").strip()
                conducted = (
                    datetime.strptime(date_raw, "%Y-%m-%d").date()
                    if date_raw
                    else timezone.localdate()
                )
                cw = create_classwork_exercise(
                    assessment,
                    title=title,
                    max_score=max_score,
                    date_conducted=conducted,
                )
                messages.success(
                    request, f"Added SBA exercise '{cw.title}' (/{cw.max_score})."
                )
            except (InvalidOperation, ValueError, ValidationError) as err:
                messages.error(request, f"Could not create classwork exercise: {err}")
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        elif action == "edit_classwork":
            cw_uid = _uuid_or_none(request.POST.get("classwork_id"))
            cw_obj = (
                ClassWork.objects.filter(pk=cw_uid, assessment=assessment).first()
                if cw_uid
                else None
            )
            if not cw_obj:
                messages.error(request, "ClassWork exercise not found.")
            else:
                try:
                    title = (request.POST.get("title") or cw_obj.title).strip()
                    max_score = Decimal(
                        request.POST.get("max_score", str(cw_obj.max_score))
                    )
                    date_raw = (request.POST.get("date_conducted") or "").strip()
                    conducted = (
                        datetime.strptime(date_raw, "%Y-%m-%d").date()
                        if date_raw
                        else cw_obj.date_conducted
                    )
                    updated_cw = update_classwork_exercise(
                        cw_obj,
                        title=title,
                        max_score=max_score,
                        date_conducted=conducted,
                    )
                    messages.success(
                        request,
                        f"Updated SBA exercise '{updated_cw.title}' (/{updated_cw.max_score}).",
                    )
                except (InvalidOperation, ValueError, ValidationError) as err:
                    messages.error(
                        request, f"Could not update classwork exercise: {err}"
                    )
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        elif action == "delete_classwork":
            cw_uid = _uuid_or_none(request.POST.get("classwork_id"))
            cw_obj = (
                ClassWork.objects.filter(pk=cw_uid, assessment=assessment).first()
                if cw_uid
                else None
            )
            if not cw_obj:
                messages.error(request, "ClassWork exercise not found.")
            else:
                try:
                    cw_title = cw_obj.title
                    delete_classwork_exercise(cw_obj)
                    messages.success(
                        request, f"Deleted SBA exercise '{cw_title}' and recalculated totals."
                    )
                except ValidationError as err:
                    messages.error(
                        request, f"Could not delete classwork exercise: {err}"
                    )
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        elif action == "update_examination":
            try:
                exam_title = (
                    request.POST.get("title") or examination.title
                ).strip()
                exam_max = Decimal(
                    request.POST.get("max_score", str(examination.max_score))
                )
                date_raw = (request.POST.get("date_conducted") or "").strip()
                conducted = (
                    datetime.strptime(date_raw, "%Y-%m-%d").date()
                    if date_raw
                    else examination.date_conducted
                )
                updated_exam = update_examination_config(
                    examination,
                    title=exam_title,
                    max_score=exam_max,
                    date_conducted=conducted,
                )
                messages.success(
                    request,
                    f"Updated examination '{updated_exam.title}' (/{updated_exam.max_score}).",
                )
            except (InvalidOperation, ValueError, ValidationError) as err:
                messages.error(request, f"Could not update examination: {err}")
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        elif action == "save_marks":
            try:
                if assessment.is_locked:
                    raise ValidationError(
                        "This assessment is locked and cannot be modified."
                    )
                existing_cw_pairs = set(
                    ClassWorkMark.objects.filter(classwork__in=classworks).values_list(
                        "classwork_id", "student_id"
                    )
                )
                existing_exam_student_ids = set(
                    ExamMark.objects.filter(examination=examination).values_list(
                        "student_id", flat=True
                    )
                )
                with transaction.atomic():
                    for cw in classworks:
                        cw_scores = {}
                        for st in students:
                            field_key = f"cw_{cw.pk}_{st.pk}"
                            raw_val = (request.POST.get(field_key) or "").strip()
                            if raw_val != "":
                                cw_scores[st.pk] = Decimal(raw_val)
                            elif (
                                field_key in request.POST
                                and (cw.pk, st.pk) in existing_cw_pairs
                            ):
                                cw_scores[st.pk] = None
                        if cw_scores:
                            record_classwork_marks(
                                cw, cw_scores, recalculate=False
                            )

                    exam_scores = {}
                    for st in students:
                        exam_key = f"exam_{st.pk}"
                        raw_exam = (request.POST.get(exam_key) or "").strip()
                        if raw_exam != "":
                            exam_scores[st.pk] = Decimal(raw_exam)
                        elif (
                            exam_key in request.POST
                            and st.pk in existing_exam_student_ids
                        ):
                            exam_scores[st.pk] = None
                    if exam_scores:
                        record_exam_marks(
                            examination, exam_scores, recalculate=False
                        )

                    recalculate_total_assessments(assessment)
                messages.success(
                    request,
                    "Saved marks and recalculated results and class positions.",
                )
            except (InvalidOperation, ValidationError) as err:
                messages.error(request, f"Error saving marks: {err}")
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

    cw_marks_lookup = {
        (m.classwork_id, m.student_id): m.score
        for m in ClassWorkMark.objects.filter(classwork__in=classworks)
    }
    exam_marks_lookup = {
        em.student_id: em.score
        for em in ExamMark.objects.filter(examination=examination)
    }
    totals_lookup = {
        t.student_id: t
        for t in TotalAssessment.objects.filter(assessment=assessment)
    }

    student_rows = []
    for st in students:
        cw_cells = [
            {
                "classwork": cw,
                "score": cw_marks_lookup.get((cw.pk, st.pk), ""),
            }
            for cw in classworks
        ]
        student_rows.append(
            {
                "student": st,
                "cw_cells": cw_cells,
                "exam_score": exam_marks_lookup.get(st.pk, ""),
                "total": totals_lookup.get(st.pk),
            }
        )

    can_edit_gradebook = bool(is_assigned_teacher and not assessment.is_locked)
    back_url = reverse("core:teaching_hub")
    back_label = "Teaching Hub"

    return render(
        request,
        "core/teachers/subject_assessment.html",
        {
            "selected_year": selected_year,
            "active_term": active_term,
            "class_group": class_group,
            "subject": subject,
            "assessment": assessment,
            "examination": examination,
            "classworks": classworks,
            "student_rows": student_rows,
            "today_iso": timezone.localdate().isoformat(),
            "can_edit_gradebook": can_edit_gradebook,
            "is_assigned_teacher": is_assigned_teacher,
            "can_lock_assessment": can_lock,
            "back_url": back_url,
            "back_label": back_label,
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_GET
def class_broadsheet_view(request, class_pk):
    """Display a termly broadsheet for a class."""
    from core.services.teaching_learning import get_class_terminal_broadsheet

    class_group = get_object_or_404(ClassGroup, pk=class_pk)
    selected_year, active_term = _resolve_active_year_and_term(
        request,
        class_group=class_group,
    )
    if not can_access_class_group(
        request.user, class_group, academic_year=selected_year
    ):
        raise Http404("No class group matches the given query.")
    profile = get_user_profile(request.user)
    is_form_master = bool(
        profile
        and (
            class_group.form_master_id == profile.pk
            or (
                selected_year
                and FormMasterAssignment.objects.filter(
                    academic_year=selected_year,
                    class_group=class_group,
                    teacher=profile,
                    is_active=True,
                ).exists()
            )
        )
    )
    if not (
        request.user.is_superuser
        or is_academic_head_or_admin(request.user)
        or is_form_master
    ):
        raise PermissionDenied(
            f"Only {staff_role_label(StaffRole.FORM_MASTER)}s and Academic Leadership may view class broadsheets."
        )
    if selected_year is None:
        messages.error(
            request,
            "Configure an active Academic Year before opening broadsheets.",
        )
        return redirect("core:teaching_hub")

    broadsheet = get_class_terminal_broadsheet(
        class_group=class_group,
        academic_year=selected_year,
        academic_term=active_term,
    )
    if request.GET.get("format") == "pdf":
        from io import BytesIO
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        buffer = BytesIO()
        document = SimpleDocTemplate(
            buffer,
            pagesize=landscape(A4),
            leftMargin=10 * mm,
            rightMargin=10 * mm,
            topMargin=10 * mm,
            bottomMargin=10 * mm,
            title="Terminal Assessment Broadsheet",
        )
        styles = getSampleStyleSheet()
        story = [
            Paragraph("Terminal Assessment Broadsheet", styles["Title"]),
            Paragraph(
                f"{class_group.name} - {selected_year.name}"
                f"{' - ' + active_term.get_term_display() if active_term else ''}",
                styles["Normal"],
            ),
            Spacer(1, 5 * mm),
        ]
        headers = ["Rank", "Student"] + [
            subject.display_label for subject in broadsheet["subjects"]
        ] + ["Average"]
        rows = [[
            str(row["rank"] or "-"),
            f"{row['student'].full_name} ({row['student'].admission_no})",
            *[
                (
                    "-"
                    if cell is None
                    else f"{cell.total_score} ({cell.grade})"
                    if cell.grade
                    else str(cell.total_score)
                )
                for cell in row["cells"]
            ],
            f"{row['average_score']}%",
        ] for row in broadsheet["rows"]]
        table = Table([headers, *rows], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
        ]))
        story.append(table)
        document.build(story)
        response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="broadsheet-{class_group.pk}.pdf"'
        )
        return response
    return render(
        request,
        "core/teachers/class_broadsheet.html",
        {
            "class_group": class_group,
            "selected_year": selected_year,
            "active_term": active_term,
            "broadsheet": broadsheet,
        },
    )


def _subject_choice_target(choices, raw_value):
    """Read the ``student:subject`` value sent by a row's button."""
    student_id, _, subject_id = (raw_value or "").partition(":")
    student_id = _uuid_or_none(student_id)
    student = next((s for s in choices.students if s.pk == student_id), None)
    subject = Subject.objects.filter(pk=_uuid_or_none(subject_id)).first()
    if student is None or subject is None:
        raise ValidationError("Choose an enrolled student in this class and a subject.")
    return student, subject


def _save_subject_choices(request, choices):
    """Apply one change from the subject choices page and report the outcome."""
    action = request.POST.get("action", "")
    if action == "save":
        taken = {
            pk: set()
            for pk in map(_uuid_or_none, request.POST.getlist("student"))
            if pk
        }
        for value in request.POST.getlist("take"):
            student_id, _, subject_id = value.partition(":")
            taken.get(_uuid_or_none(student_id), set()).add(_uuid_or_none(subject_id))
        shown = set(map(_uuid_or_none, request.POST.getlist("subject")))
        changed, problems = save_class_choices(choices, taken, shown, request.user)
        done = f"Saved subject choices for {changed} student(s)." if changed else ""
    elif action == "copy":
        changed, problems = copy_last_years_choices(choices, request.user)
        done = f"Copied {changed} choice(s) from last year." if changed else ""
    elif action == "add":
        form = OtherClassSubjectForm(
            request.POST, students=choices.students, offers=choices.offers()
        )
        if not form.is_valid():
            raise ValidationError("Choose a student, and a subject with its class.")
        student, offer = form.cleaned_data["student"], form.cleaned_data["offer"]
        take_in_other_class(
            choices, student, offer.class_group, offer.subject, request.user
        )
        problems = choices.clashes().get(student.pk, [])
        done = (
            f"{student.full_name} now takes {offer.subject.name} with "
            f"{offer.class_group.name}."
        )
    elif action == "leave":
        student, subject = _subject_choice_target(choices, request.POST.get("choice"))
        leave_other_class(choices, student, subject, request.user)
        problems = []
        done = f"{student.full_name} no longer takes {subject.name} with another class."
    else:
        raise ValidationError("Choose what to change.")
    if done:
        messages.success(request, done)
    elif not problems:
        messages.info(request, "Nothing was changed.")
    for problem in problems:
        messages.warning(request, problem)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_http_methods(["GET", "POST"])
def subject_choices_view(request, class_pk):
    """Which subjects each student in an SHS or SHTS class takes."""
    class_group = get_object_or_404(
        ClassGroup.objects.select_related("programme", "campus"), pk=class_pk
    )
    selected_year, _term = _resolve_active_year_and_term(
        request, class_group=class_group
    )
    if not class_group.uses_secondary_records or not can_access_class_group(
        request.user, class_group, academic_year=selected_year
    ):
        raise Http404("No class group matches the given query.")
    can_edit = request.user.is_superuser or is_academic_head_or_admin(request.user)
    if not (
        can_edit
        or is_form_master_for_class(
            request.user, class_group, academic_year=selected_year
        )
    ):
        raise PermissionDenied(
            f"Only {staff_role_label(StaffRole.FORM_MASTER)}s and Academic Leadership may view subject choices."
        )
    if selected_year is None:
        messages.error(request, "Set up an active Academic Year first.")
        return redirect("core:teaching_hub")

    choices = ClassChoices(class_group, selected_year)
    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied(
                "Only the Academic Head or an administrator may change subject choices."
            )
        try:
            _save_subject_choices(request, choices)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        return _redirect_with_year(
            request, "core:subject_choices", selected_year, class_pk=class_group.pk
        )

    can_edit = can_edit and selected_year.is_current
    clashes = choices.clashes()
    rows = []
    for student in choices.students:
        recorded = choices.choices.get(student.pk, {})
        total, examined = choices.counts(student)
        cells = []
        for subject in choices.electives:
            choice = recorded.get(subject.pk)
            cells.append(
                {
                    "subject": subject,
                    "taken": choice is None,
                    "elsewhere": choice.class_group if choice else None,
                }
            )
        rows.append(
            {
                "student": student,
                "cells": cells,
                "elsewhere": choices.taken_elsewhere(student),
                "total": total,
                "examined": examined,
                "warnings": choices.warnings(student) + clashes.get(student.pk, []),
            }
        )
    ready, unplaced = last_years_choices(choices) if can_edit else ([], [])
    return render(
        request,
        "core/teachers/subject_choices.html",
        {
            "class_group": class_group,
            "selected_year": selected_year,
            "can_edit": can_edit,
            "choices": choices,
            "rows": rows,
            "to_check": sum(1 for row in rows if row["warnings"]),
            "form": (
                OtherClassSubjectForm(
                    students=choices.students, offers=choices.offers()
                )
                if can_edit
                else None
            ),
            "last_year_ready": len(ready),
            "last_year_unplaced": unplaced,
            "minimum_subjects": MINIMUM_SUBJECTS,
            "maximum_subjects": MAXIMUM_SUBJECTS,
            "maximum_examined": MAXIMUM_EXAMINED,
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_GET
def student_report_card_view(request, student_pk):
    """Render a printable termly student report card."""
    from core.services.teaching_learning import get_student_terminal_report_card

    student = get_object_or_404(
        Student.objects.select_related(
            "class_group",
            "house",
            "programme",
        ),
        pk=student_pk,
    )
    selected_year, active_term = _resolve_active_year_and_term(
        request,
        class_group=student.class_group,
    )
    profile = get_user_profile(request.user)
    is_form_master = bool(
        profile
        and student.class_group_id
        and (
            student.class_group.form_master_id == profile.pk
            or (
                selected_year
                and FormMasterAssignment.objects.filter(
                    academic_year=selected_year,
                    class_group=student.class_group,
                    teacher=profile,
                    is_active=True,
                ).exists()
            )
        )
    )
    if not is_form_master and not filter_queryset_by_student_campus(
        request.user, Student.objects.filter(pk=student.pk)
    ).exists():
        raise Http404("No student matches the given query.")
    if not (
        request.user.is_superuser
        or is_academic_head_or_admin(request.user)
        or is_form_master
    ):
        raise PermissionDenied(
            f"Only {staff_role_label(StaffRole.FORM_MASTER)}s and Academic Leadership may open student report cards."
        )
    if selected_year is None:
        messages.error(
            request,
            "Configure an active Academic Year before viewing report cards.",
        )
        return redirect("core:teaching_hub")

    report_card = get_student_terminal_report_card(
        student=student,
        academic_year=selected_year,
        academic_term=active_term,
    )
    if request.GET.get("format") == "pdf":
        from io import BytesIO
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        buffer = BytesIO()
        document = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            leftMargin=12 * mm,
            rightMargin=12 * mm,
            topMargin=12 * mm,
            bottomMargin=12 * mm,
            title="Student Terminal Report Card",
        )
        styles = getSampleStyleSheet()
        story = [
            Paragraph("Terminal Report Card", styles["Title"]),
            Paragraph(student.full_name, styles["Heading2"]),
            Paragraph(
                f"{selected_year.name}"
                f"{' - ' + active_term.get_term_display() if active_term else ''}",
                styles["Normal"],
            ),
            Paragraph(
                f"Admission: {student.admission_no} | "
                f"Class: {student.class_group.name if student.class_group else '-'} | "
                f"Average: {report_card['average_score']}%",
                styles["Normal"],
            ),
            Spacer(1, 5 * mm),
        ]
        headers = ["Subject", "Classwork", "Exam", "Total"]
        if report_card["show_grades"]:
            headers.append("Grade")
        if report_card["show_position"]:
            headers.append("Position")
        rows = []
        for row in report_card["subjects"]:
            cells = [
                row["subject"].display_label
                + (f" (with {row['taken_with'].name})" if row["taken_with"] else ""),
                str(row["scaled_classwork"]),
                str(row["scaled_exam"]),
                str(row["total_score"]),
            ]
            if report_card["show_grades"]:
                cells.append(row["grade"] or "-")
            if report_card["show_position"]:
                cells.append(str(row["position"] or "-"))
            rows.append(cells)
        table = Table([headers, *rows], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
        ]))
        story.extend([table, Spacer(1, 4 * mm)])
        if report_card["grade_key"]:
            story.append(
                Paragraph(
                    "<b>Grades:</b> " + ", ".join(report_card["grade_key"]) + ".",
                    styles["Normal"],
                )
            )
        document.build(story)
        response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="report-card-{student.admission_no}.pdf"'
        )
        return response
    return render(
        request,
        "core/teachers/student_report_card.html",
        {
            "student": student,
            "selected_year": selected_year,
            "active_term": active_term,
            "report_card": report_card,
        },
    )
