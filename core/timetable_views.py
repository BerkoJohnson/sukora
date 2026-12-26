"""
Timetable Studio, Yearly Bell-Schedule Settings, Curriculum Setup, and Print Views.

Note: Lesson Notes / Lesson Plans are intentionally excluded from this module.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from tenancy.entitlements import tenant_feature_required

from core.forms import (
    BulkClassGroupGeneratorForm,
    ClassGroupForm,
    DepartmentForm,
    ParallelSubjectGroupForm,
    ReservedPeriodForm,
    SubjectAllocationForm,
    SubjectForm,
)
from core.models import (
    AcademicYear,
    Assessment,
    ClassGroup,
    Department,
    LessonAttendance,
    ParallelSubjectGroup,
    Period,
    Programme,
    ReservedPeriod,
    Schedule,
    Subject,
    ClassYear,
    SubjectAllocation,
    TeacherClassification,
    TeacherPreference,
    TimeSlot,
    TimeTable,
    TimetableGenerationReport,
    UserProfile,
    get_user_profile,
)
from core.permissions import (
    TIMETABLE_MANAGEMENT_ROLES,
    can_access_campus,
    can_access_class_group,
    can_access_teaching_workspace,
    can_manage_timetable,
    filter_queryset_by_campus,
    get_campus_scope,
    get_hod_eligible_profiles_queryset,
    get_teaching_eligible_profiles_queryset,
    is_academic_head_or_admin,
    is_active_workspace,
    is_form_master_for_class,
    is_hod_user,
    is_subject_teacher_user,
    role_required,
)
from core.services.teaching_learning import filter_teachers_by_campus
from core.services.school_levels import class_cohort
from core.services.timetable import (
    GeneticTimetableGeneratorV2,
    build_classroom_timetable_matrix,
    build_teacher_timetable_matrix,
    configure_yearly_bell_schedule,
    default_breaks_config,
    generate_programme_class_groups,
    notify_assigned_teachers_for_year,
    sync_timetable_periods,
    validate_timetable_capacity,
)


def _uuid_or_none(value: Any) -> Optional[uuid.UUID]:
    raw = (str(value) if value is not None else "").strip()
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError, AttributeError):
        return None


def _redirect_with_year(
    request,
    route_name: str,
    selected_year: Optional[AcademicYear],
    **kwargs,
):
    url = reverse(route_name, kwargs=kwargs) if kwargs else reverse(route_name)
    explicit_year = (request.GET.get("year") or request.POST.get("year") or "").strip()
    explicit_alloc_year = (request.POST.get("academic_year") or "").strip()
    if selected_year and (
        explicit_year or (explicit_alloc_year and not selected_year.is_current)
    ):
        return redirect(f"{url}?year={selected_year.pk}")
    return redirect(url)


def _natural_class_sort_key(class_group: ClassGroup) -> Tuple[Any, ...]:
    parts = re.split(r"(\d+)", (class_group.name or "").strip().upper())
    return tuple(int(p) if p.isdigit() else p for p in parts)


def _resolve_selected_year(request) -> Optional[AcademicYear]:
    year_uid = _uuid_or_none(request.GET.get("year") or request.POST.get("year"))
    if year_uid:
        found = AcademicYear.objects.filter(pk=year_uid).first()
        if found:
            return found
    return (
        AcademicYear.objects.filter(is_current=True).first()
        or AcademicYear.objects.order_by("-start_date").first()
    )


def _get_or_init_timetable(academic_year: Optional[AcademicYear]) -> Optional[TimeTable]:
    if not academic_year:
        return None
    timetable, created = TimeTable.objects.get_or_create(academic_year=academic_year)
    if created or not timetable.timeslots.exists():
        configure_yearly_bell_schedule(timetable)
    return timetable


def _flash_form_errors(request, form) -> None:
    """Push form validation errors into Django messages for floating toast display."""
    for error in form.non_field_errors():
        messages.error(request, str(error))
    for field, errors in form.errors.items():
        if field == "__all__":
            continue
        label = field.replace("_", " ").title()
        for error in errors:
            messages.error(request, f"{label}: {error}")


def _campus_classes(user):
    """Classes on the user's campus, or every class for staff without one."""
    return filter_queryset_by_campus(user, ClassGroup.objects.all())


def _campus_teachers(user, academic_year, queryset=None):
    """Staff assigned to the user's campus or teaching a class there."""
    if queryset is None:
        queryset = UserProfile.objects.all()
    return filter_teachers_by_campus(queryset, get_campus_scope(user), academic_year)


def _get_viewable_class(request, class_pk, academic_year) -> ClassGroup:
    class_group = get_object_or_404(
        ClassGroup.objects.select_related("programme", "form_master__user"), pk=class_pk
    )
    if not can_access_class_group(request.user, class_group, academic_year):
        raise Http404("Class group not found.")
    return class_group


def _get_viewable_teacher(request, teacher_pk) -> UserProfile:
    """A teacher shared between campuses is shown with their full week."""
    teacher = get_object_or_404(
        UserProfile.objects.select_related("user", "department"), pk=teacher_pk
    )
    if teacher.user_id != request.user.pk and not _campus_teachers(
        request.user, _resolve_selected_year(request)
    ).filter(pk=teacher.pk).exists():
        raise Http404("Teacher not found.")
    return teacher


def _build_classroom_grid_context(
    timetable: Optional[TimeTable],
    class_group: ClassGroup,
    can_edit: bool = False,
    *,
    user,
) -> Dict[str, Any]:
    teachers = _campus_teachers(
        user,
        timetable.academic_year if timetable else None,
        get_teaching_eligible_profiles_queryset(),
    )
    if not timetable:
        return {
            "timetable": None,
            "class_group": class_group,
            "matrix": {"timeslots": [], "rows": []},
            "can_edit_slots": False,
            "lesson_periods": [],
            "periods_by_day_slot": {},
            "subjects": Subject.objects.order_by("name"),
            "teachers": teachers,
        }
    matrix = build_classroom_timetable_matrix(timetable, class_group)
    lesson_periods = list(
        Period.objects.filter(
            timetable=timetable,
            timeslot__type=TimeSlot.SlotType.LESSON,
        )
        .select_related("timeslot")
        .order_by("day", "timeslot__order")
    )
    periods_by_day_slot = {
        f"{p.day}_{p.timeslot_id}": str(p.pk)
        for p in lesson_periods
    }
    return {
        "timetable": timetable,
        "class_group": class_group,
        "matrix": matrix,
        "can_edit_slots": can_edit,
        "lesson_periods": lesson_periods,
        "periods_by_day_slot": periods_by_day_slot,
        "subjects": Subject.objects.order_by("name"),
        "teachers": teachers,
    }


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_GET
def timetable_dashboard_view(request):
    """Master Timetable Studio overview, capacity audit, and generation history."""
    academic_years = list(AcademicYear.objects.order_by("-start_date"))
    selected_year = _resolve_selected_year(request)
    timetable = _get_or_init_timetable(selected_year)

    campus = get_campus_scope(request.user)
    capacity = (
        validate_timetable_capacity(timetable, campus)
        if timetable
        else {
            "is_valid": True,
            "total_weekly_lesson_periods": 0,
            "daily_lesson_periods": 0,
            "over_allocated_classes": [],
            "classes": {},
        }
    )

    latest_report = (
        TimetableGenerationReport.objects.filter(academic_year=selected_year).first()
        if selected_year
        else None
    )
    class_groups = sorted(
        _campus_classes(request.user).select_related("programme", "form_master__user"),
        key=_natural_class_sort_key,
    )

    cohorts = {class_cohort(class_group) for class_group in class_groups}
    print_years = [year for year in ClassYear if year.cohort in cohorts]

    classifications_qs = (
        TeacherClassification.objects.filter(academic_year=selected_year)
        if selected_year
        else TeacherClassification.objects.none()
    )
    if campus is not None:
        classifications_qs = classifications_qs.filter(class_group__campus=campus)
    allocation_count = classifications_qs.count()
    notified_count = classifications_qs.filter(notified_at__isnull=False).count()
    unnotified_count = max(0, allocation_count - notified_count)

    # People who moved to another job or left keep their subjects until someone
    # else is given them, so those subjects are listed apart from the timetables.
    current_teachers = get_teaching_eligible_profiles_queryset().order_by()
    subjects_without_teacher = list(
        classifications_qs.exclude(teacher__in=current_teachers.values("pk"))
        .select_related("teacher__user", "subject", "class_group")
        .order_by("class_group__name", "subject__name")
    )
    assigned_teachers = list(
        _campus_teachers(
            request.user,
            selected_year,
            current_teachers.filter(
                teaching_classifications__academic_year=selected_year
            ),
        )
        .distinct()
        .select_related("user", "department")
        .order_by("user__first_name", "user__last_name")
        if selected_year
        else UserProfile.objects.none()
    )
    preference_count = (
        TeacherPreference.objects.filter(
            academic_year=selected_year,
            teacher__in=_campus_teachers(request.user, selected_year),
        ).count()
        if selected_year
        else 0
    )
    departments_count = Department.objects.count()
    subjects_count = Subject.objects.count()
    reserved_periods_count = (
        ReservedPeriod.objects.filter(timetable=timetable).count()
        if timetable
        else 0
    )

    resolution_log = []
    preference_summary = {}
    if latest_report:
        summary_json = latest_report.summary_json or {}
        resolution_log = summary_json.get("resolution_log", [])
        if campus is not None and resolution_log:
            # Entries name classes from every campus and carry no campus of their own.
            resolution_log = [
                {
                    "action": "Repairs made",
                    "block": "Whole school",
                    "reason": "The details cover every campus, so only staff "
                    "without a campus can see them.",
                }
            ]
        preference_summary = latest_report.preference_report_json or {}

    return render(
        request,
        "core/timetable/dashboard.html",
        {
            "academic_years": academic_years,
            "selected_year": selected_year,
            "timetable": timetable,
            "capacity": capacity,
            "latest_report": latest_report,
            "resolution_log": resolution_log,
            "preference_summary": preference_summary,
            "class_groups": class_groups,
            "print_years": print_years,
            "assigned_teachers": assigned_teachers,
            "subjects_without_teacher": subjects_without_teacher,
            "allocation_count": allocation_count,
            "notified_count": notified_count,
            "unnotified_count": unnotified_count,
            "preference_count": preference_count,
            "departments_count": departments_count,
            "subjects_count": subjects_count,
            "reserved_periods_count": reserved_periods_count,
            "is_preference_window_open": (
                timetable.is_preference_submission_open() if timetable else False
            ),
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_POST
def timetable_generate_view(request):
    """Queue or synchronously execute timetable generation."""
    selected_year = _resolve_selected_year(request)
    if not selected_year:
        messages.error(request, "Create an active Academic Year before generating a timetable.")
        return redirect("core:timetable_dashboard")

    timetable = _get_or_init_timetable(selected_year)
    if not timetable.timeslots.filter(type=TimeSlot.SlotType.LESSON).exists():
        configure_yearly_bell_schedule(timetable)

    if getattr(settings, "BACKGROUND_JOBS_ENABLED", False):
        from django.core.cache import cache
        from schoolsystem.cache import get_active_schema_name
        from core.tasks import generate_timetable_async_task

        schema_name = get_active_schema_name()
        progress_key = f"timetable_gen:{schema_name}:{selected_year.pk}"
        cache.set(
            progress_key,
            {"state": "queued", "percent": 1, "stage": "Queued for worker execution"},
            timeout=3600,
        )
        generate_timetable_async_task.delay(
            tenant_schema=schema_name,
            academic_year_id=str(selected_year.pk),
            triggered_by_id=request.user.pk,
        )
        messages.info(
            request,
            f"Timetable generation for {selected_year.name} has been queued.",
        )
        return _redirect_with_year(
            request,
            "core:timetable_dashboard",
            selected_year,
        )
    messages.error(
        request,
        "Timetable generation requires the configured background worker. "
        "Ask your administrator to enable background jobs.",
    )
    return _redirect_with_year(request, "core:timetable_dashboard", selected_year)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
def timetable_generation_status_view(request):
    """Return cached timetable generation progress as JSON."""
    from django.core.cache import cache
    from django.http import JsonResponse
    from schoolsystem.cache import get_active_schema_name

    selected_year = _resolve_selected_year(request)
    if not selected_year:
        return JsonResponse(
            {"state": "idle", "percent": 0, "stage": "No year selected"}
        )
    progress_key = (
        f"timetable_gen:{get_active_schema_name()}:{selected_year.pk}"
    )
    return JsonResponse(
        cache.get(progress_key)
        or {"state": "idle", "percent": 0, "stage": "Idle"}
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_POST
def timetable_notify_teachers_view(request):
    """Send in-app assignment notifications to the year's assigned teachers on the user's campus."""
    selected_year = _resolve_selected_year(request)
    if not selected_year:
        messages.error(request, "No Academic Year selected.")
        return redirect("core:timetable_dashboard")

    outcome = notify_assigned_teachers_for_year(
        academic_year=selected_year,
        actor=request.user,
        campus=get_campus_scope(request.user),
    )
    if outcome["teachers_notified"] > 0:
        messages.success(
            request,
            f"Notified {outcome['teachers_notified']} assigned teacher(s) across "
            f"{outcome['assignments_notified']} subject-class assignment(s) for {selected_year.name}.",
        )
    else:
        messages.info(
            request,
            f"No assigned teacher classifications found to notify for {selected_year.name}.",
        )
    return _redirect_with_year(request, "core:timetable_dashboard", selected_year)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_http_methods(["GET", "POST"])
def curriculum_setup_view(request):
    """
    Manage Class Divisions (Single vs. Multi-Stream), Academic Departments & HODs,
    Subjects, Form-level Subject Allocations, and Parallel Subject Groups via modals.
    """
    selected_year = _resolve_selected_year(request)
    timetable_for_caps = (
        TimeTable.objects.filter(academic_year=selected_year).first()
        if selected_year
        else None
    )
    max_weekly_slots = (
        max(1, min(12, int(timetable_for_caps.max_weekly_slots_per_subject or 5)))
        if timetable_for_caps
        else 5
    )
    # These forms share one page, so each needs its own ids for its labels.
    class_group_form = ClassGroupForm(user=request.user, auto_id="id_class_%s")
    dept_form = DepartmentForm(auto_id="id_department_%s")
    dept_form.fields["head"].queryset = get_hod_eligible_profiles_queryset()
    subject_form = SubjectForm(
        initial={"is_double_period_preferred": True, "is_examinable": True},
        max_weekly_slots=max_weekly_slots,
        academic_year=selected_year,
        auto_id="id_subject_%s",
    )
    bulk_class_form = BulkClassGroupGeneratorForm(auto_id="id_bulk_%s")
    allocation_form = SubjectAllocationForm(
        initial={"academic_year": selected_year.pk if selected_year else None},
        max_weekly_slots=max_weekly_slots,
        auto_id="id_allocation_%s",
    )
    parallel_form = ParallelSubjectGroupForm(
        initial={"academic_year": selected_year.pk if selected_year else None},
        user=request.user,
        auto_id="id_parallel_%s",
    )

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        record_uid = _uuid_or_none(
            request.POST.get("record_id") or request.POST.get("group_id")
        )

        if action == "bulk_generate_classes":
            bulk_class_form = BulkClassGroupGeneratorForm(request.POST)
            if bulk_class_form.is_valid():
                cleaned = bulk_class_form.cleaned_data
                levels = [int(lvl) for lvl in cleaned["form_levels"]]
                try:
                    generated = generate_programme_class_groups(
                        programme=cleaned["programme"],
                        form_levels=levels,
                        divisions_count=cleaned["divisions_count"],
                        short_code_override=cleaned.get("short_code_override", ""),
                        campus=get_campus_scope(request.user),
                    )
                    names_preview = ", ".join(cg.name for cg in generated)
                    messages.success(
                        request,
                        f"Ensured {len(generated)} class group(s): {names_preview}.",
                    )
                except (ValueError, ValidationError) as err:
                    messages.error(request, str(err))
            else:
                _flash_form_errors(request, bulk_class_form)
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action == "save_class_group":
            instance = (
                get_object_or_404(_campus_classes(request.user), pk=record_uid)
                if record_uid
                else None
            )
            class_group_form = ClassGroupForm(
                request.POST, instance=instance, user=request.user
            )
            if class_group_form.is_valid():
                cg = class_group_form.save()
                messages.success(request, f"Class group '{cg.name}' saved.")
            else:
                _flash_form_errors(request, class_group_form)
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action == "delete_class_group":
            if record_uid:
                cg = _campus_classes(request.user).filter(pk=record_uid).first()
                if cg:
                    student_count = cg.students.count()
                    if student_count > 0:
                        messages.error(
                            request,
                            f"Cannot delete class '{cg.name}' because {student_count} student(s) are assigned to it.",
                        )
                    else:
                        try:
                            cg_name = cg.name
                            cg.delete()
                            messages.success(request, f"Class group '{cg_name}' deleted.")
                        except ProtectedError:
                            messages.error(
                                request,
                                f"Cannot delete class '{cg.name}' because linked records still depend on it.",
                            )
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action in ("save_department", "create_department"):
            instance = get_object_or_404(Department, pk=record_uid) if record_uid else None
            dept_form = DepartmentForm(request.POST, instance=instance)
            dept_form.fields["head"].queryset = get_hod_eligible_profiles_queryset()
            if dept_form.is_valid():
                if "programmes" in request.POST or request.POST.get("programmes_submitted"):
                    dept = dept_form.save()
                else:
                    dept = dept_form.save(commit=False)
                    dept.save()
                messages.success(request, f"Department '{dept.name}' saved.")
            else:
                _flash_form_errors(request, dept_form)
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action == "delete_department":
            if record_uid:
                dept = Department.objects.filter(pk=record_uid).first()
                if dept:
                    sub_count = dept.subjects.count()
                    if sub_count > 0:
                        messages.error(
                            request,
                            f"Cannot delete department '{dept.name}' because {sub_count} subject(s) belong to it. "
                            "Reassign or remove its subjects first.",
                        )
                    else:
                        try:
                            dept_name = dept.name
                            dept.delete()
                            messages.success(request, f"Department '{dept_name}' deleted.")
                        except ProtectedError:
                            messages.error(
                                request,
                                f"Cannot delete department '{dept.name}' because linked records still depend on it.",
                            )
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action in ("save_subject", "create_subject"):
            instance = get_object_or_404(Subject, pk=record_uid) if record_uid else None
            subject_form = SubjectForm(
                request.POST,
                instance=instance,
                max_weekly_slots=max_weekly_slots,
                academic_year=selected_year,
            )
            if subject_form.is_valid():
                if "programmes" in request.POST or request.POST.get("programmes_submitted"):
                    sub = subject_form.save()
                else:
                    sub = subject_form.save(commit=False)
                    sub.save()
                messages.success(request, f"Subject '{sub.name}' saved.")
            else:
                _flash_form_errors(request, subject_form)
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action == "delete_subject":
            if record_uid:
                sub = Subject.objects.filter(pk=record_uid).first()
                if sub:
                    has_records = (
                        Assessment.objects.filter(subject=sub).exists()
                        or LessonAttendance.objects.filter(subject=sub).exists()
                    )
                    if has_records:
                        messages.error(
                            request,
                            f"Cannot delete subject '{sub.name}' because attendance or assessment records exist for it.",
                        )
                    else:
                        try:
                            sub_name = sub.name
                            sub.delete()
                            messages.success(request, f"Subject '{sub_name}' deleted.")
                        except ProtectedError:
                            messages.error(
                                request,
                                f"Cannot delete subject '{sub.name}' because linked records still depend on it.",
                            )
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action == "save_allocation":
            post_data = request.POST.copy()
            if selected_year and not post_data.get("academic_year"):
                post_data["academic_year"] = str(selected_year.pk)
            if record_uid:
                alloc_lookup = {"pk": record_uid}
                if selected_year:
                    alloc_lookup["academic_year"] = selected_year
                existing_alloc = get_object_or_404(SubjectAllocation, **alloc_lookup)
            else:
                alloc_year_uid = _uuid_or_none(post_data.get("academic_year"))
                alloc_sub_uid = _uuid_or_none(post_data.get("subject"))
                alloc_form_val = (post_data.get("form") or "").strip()
                existing_alloc = (
                    SubjectAllocation.objects.filter(
                        academic_year_id=alloc_year_uid,
                        subject_id=alloc_sub_uid,
                        form=alloc_form_val,
                    ).first()
                    if (alloc_year_uid and alloc_sub_uid and alloc_form_val)
                    else None
                )
            allocation_form = SubjectAllocationForm(
                post_data,
                instance=existing_alloc,
                max_weekly_slots=max_weekly_slots,
            )
            if allocation_form.is_valid():
                saved_alloc = allocation_form.save()
                messages.success(
                    request,
                    f"Saved {saved_alloc.get_form_display()} weekly periods for {saved_alloc.subject.display_label} ({saved_alloc.required_slots} periods/week).",
                )
            else:
                _flash_form_errors(request, allocation_form)
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action == "delete_allocation":
            if record_uid:
                qs = SubjectAllocation.objects.filter(pk=record_uid)
                if selected_year:
                    qs = qs.filter(academic_year=selected_year)
                qs.delete()
                messages.success(request, "Credit-hour allocation removed.")
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action in ("save_parallel_group", "create_parallel_group"):
            post_data = request.POST.copy()
            if selected_year and not post_data.get("academic_year"):
                post_data["academic_year"] = str(selected_year.pk)
            if record_uid:
                pg_lookup = {"pk": record_uid}
                if selected_year:
                    pg_lookup["academic_year"] = selected_year
                instance = get_object_or_404(
                    filter_queryset_by_campus(
                        request.user,
                        ParallelSubjectGroup.objects.all(),
                        "class_group__campus_id",
                    ),
                    **pg_lookup,
                )
            else:
                instance = None
            parallel_form = ParallelSubjectGroupForm(
                post_data, instance=instance, user=request.user
            )
            if parallel_form.is_valid():
                pg = parallel_form.save()
                messages.success(
                    request,
                    f"Parallel elective group '{pg.name}' saved for {pg.class_group.name}.",
                )
            else:
                _flash_form_errors(request, parallel_form)
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

        elif action == "delete_parallel_group":
            if record_uid:
                qs = filter_queryset_by_campus(
                    request.user,
                    ParallelSubjectGroup.objects.filter(pk=record_uid),
                    "class_group__campus_id",
                )
                if selected_year:
                    qs = qs.filter(academic_year=selected_year)
                qs.delete()
                messages.success(request, "Parallel elective group removed.")
            return _redirect_with_year(request, "core:timetable_curriculum", selected_year)

    departments = list(
        Department.objects.select_related("head__user")
        .prefetch_related("programmes")
        .annotate(subjects_count=Count("subjects"))
        .order_by("name")
    )
    subjects = list(
        Subject.objects.select_related("department")
        .prefetch_related("programmes")
        .order_by("category", "name")
    )
    class_groups = sorted(
        _campus_classes(request.user).select_related("programme", "form_master__user").annotate(
            students_count=Count("students")
        ),
        key=_natural_class_sort_key,
    )
    allocations = (
        sorted(
            SubjectAllocation.objects.filter(academic_year=selected_year)
            .select_related("subject")
            .order_by("subject__name"),
            key=lambda allocation: ClassYear.values.index(allocation.form),
        )
        if selected_year
        else []
    )
    parallel_groups = (
        list(
            filter_queryset_by_campus(
                request.user,
                ParallelSubjectGroup.objects.filter(academic_year=selected_year),
                "class_group__campus_id",
            )
            .select_related("class_group")
            .prefetch_related("subjects")
            .order_by("class_group__name", "name")
        )
        if selected_year
        else []
    )

    programmes = list(Programme.objects.order_by("name"))
    programme_codes_json = {
        str(p.pk): (p.code or "").strip() for p in programmes
    }

    return render(
        request,
        "core/timetable/curriculum_setup.html",
        {
            "selected_year": selected_year,
            "class_group_form": class_group_form,
            "dept_form": dept_form,
            "subject_form": subject_form,
            "bulk_class_form": bulk_class_form,
            "allocation_form": allocation_form,
            "parallel_form": parallel_form,
            "departments": departments,
            "subjects": subjects,
            "class_groups": class_groups,
            "allocations": allocations,
            "parallel_groups": parallel_groups,
            "programmes": programmes,
            "programme_codes_json": programme_codes_json,
            "max_weekly_slots": max_weekly_slots,
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_http_methods(["GET", "POST"])
def timetable_settings_view(request):
    """
    Configure yearly bell schedule (e.g., 07:00-15:00 vs 07:00-16:00 closing),
    breaks, bookends, 2-week pre-generation window, print labels, and
    level-scoped ReservedPeriods (`ALL`, `SHS1`, `SHS2`, `SHS3`).
    """
    selected_year = _resolve_selected_year(request)
    timetable = _get_or_init_timetable(selected_year)
    reserved_form = ReservedPeriodForm(
        initial={"timetable": timetable.pk if timetable else None}
    )
    if timetable:
        reserved_form.fields["timeslot"].queryset = TimeSlot.objects.filter(
            timetable=timetable,
            type=TimeSlot.SlotType.LESSON,
        ).order_by("order")

    if request.method == "POST" and timetable:
        action = request.POST.get("action", "")

        if action == "save_timetable_settings":
            try:
                timetable.title = (
                    request.POST.get("title") or timetable.title
                ).strip()
                if "subtitle" in request.POST:
                    timetable.subtitle = (request.POST.get("subtitle") or "").strip()
                timetable.footer_note = (request.POST.get("footer_note") or "").strip()
                timetable.signatory_label = (
                    request.POST.get("signatory_label") or "Timetable Committee"
                ).strip()

                max_slots_raw = (
                    request.POST.get("max_weekly_slots_per_subject") or ""
                ).strip()
                if max_slots_raw:
                    max_slots_val = int(max_slots_raw)
                    if not 1 <= max_slots_val <= 12:
                        raise ValidationError(
                            "Max weekly lessons per subject must be between 1 and 12."
                        )
                    timetable.max_weekly_slots_per_subject = max_slots_val

                planned_gen_raw = (
                    request.POST.get("planned_generation_date") or ""
                ).strip()
                timetable.planned_generation_date = (
                    datetime.strptime(planned_gen_raw, "%Y-%m-%d").date()
                    if planned_gen_raw
                    else None
                )
                lead_days_raw = request.POST.get("allocation_lead_days")
                if lead_days_raw:
                    timetable.allocation_lead_days = max(
                        1, min(60, int(lead_days_raw))
                    )
                timetable.preference_window_open = bool(
                    request.POST.get("preference_window_open")
                )
                pref_deadline_raw = (
                    request.POST.get("preference_deadline") or ""
                ).strip()
                timetable.preference_deadline = (
                    datetime.strptime(pref_deadline_raw, "%Y-%m-%d").date()
                    if pref_deadline_raw
                    else None
                )

                breaks = []
                bf_start = (request.POST.get("breakfast_start") or "").strip()
                bf_end = (request.POST.get("breakfast_end") or "").strip()
                if bool(bf_start) != bool(bf_end):
                    raise ValidationError(
                        "Breakfast break must include both a start and end time."
                    )
                if bf_start and bf_end:
                    breaks.append(
                        {
                            "label": (
                                request.POST.get("breakfast_label") or "BREAK FAST"
                            ).strip(),
                            "start": bf_start,
                            "end": bf_end,
                        }
                    )
                lu_start = (request.POST.get("lunch_start") or "").strip()
                lu_end = (request.POST.get("lunch_end") or "").strip()
                if bool(lu_start) != bool(lu_end):
                    raise ValidationError(
                        "Lunch break must include both a start and end time."
                    )
                if lu_start and lu_end:
                    breaks.append(
                        {
                            "label": (
                                request.POST.get("lunch_label") or "LUNCH"
                            ).strip(),
                            "start": lu_start,
                            "end": lu_end,
                        }
                    )
                breaks_submitted = bool(request.POST.get("breaks_submitted"))
                if (
                    not breaks
                    and not (bf_start or bf_end or lu_start or lu_end)
                    and not breaks_submitted
                ):
                    breaks = timetable.breaks_config or default_breaks_config()

                prior_reserved = [
                    (
                        rp.pk,
                        f"{rp.display_label} ({rp.get_day_display()} {rp.timeslot.label})",
                    )
                    for rp in ReservedPeriod.objects.filter(timetable=timetable)
                    .select_related("timeslot")
                    .order_by("day", "timeslot__order", "applies_to_level")
                ]

                configure_yearly_bell_schedule(
                    timetable=timetable,
                    lessons_start_time=(
                        request.POST.get("lessons_start_time")
                        or timetable.lessons_start_time
                    ),
                    lessons_end_time=(
                        request.POST.get("lessons_end_time")
                        or timetable.lessons_end_time
                    ),
                    period_duration_minutes=int(
                        request.POST.get("period_duration_minutes")
                        or timetable.period_duration_minutes
                        or 60
                    ),
                    breaks=breaks,
                    include_bookends=bool(request.POST.get("include_bookends")),
                    morning_prep_start=(
                        request.POST.get("morning_prep_start")
                        or timetable.morning_prep_start
                    ),
                    morning_prep_label=(
                        request.POST.get("morning_prep_label")
                        or timetable.morning_prep_label
                    ),
                    closing_duration_minutes=int(
                        request.POST.get("closing_duration_minutes")
                        or timetable.closing_duration_minutes
                        or 60
                    ),
                    closing_label=(
                        request.POST.get("closing_label") or timetable.closing_label
                    ),
                )
                if prior_reserved:
                    remaining_rp_ids = set(
                        ReservedPeriod.objects.filter(timetable=timetable).values_list(
                            "pk", flat=True
                        )
                    )
                    removed_labels = [
                        desc
                        for rp_pk, desc in prior_reserved
                        if rp_pk not in remaining_rp_ids
                    ]
                    if removed_labels:
                        messages.warning(
                            request,
                            f"Cleared {len(removed_labels)} reserved event(s) on removed lesson slot(s): "
                            + ", ".join(removed_labels)
                            + ".",
                        )
                if getattr(timetable, "_reverted_to_draft", False):
                    messages.warning(
                        request,
                        "Timetable status reverted to Draft because the rebuilt bell schedule invalidated one or more scheduled lesson blocks.",
                    )
                messages.success(
                    request,
                    f"Bell schedule rebuilt for {selected_year.name} "
                    f"({timetable.lessons_start_time.strftime('%H:%M')} - {timetable.lessons_end_time.strftime('%H:%M')}).",
                )
                return _redirect_with_year(request, "core:timetable_settings", selected_year)
            except (ValueError, ValidationError) as err:
                messages.error(request, f"Could not update bell schedule: {err}")
                return _redirect_with_year(request, "core:timetable_settings", selected_year)

        elif action == "add_reserved_period":
            post_data = request.POST.copy()
            post_data["timetable"] = str(timetable.pk)
            rp_slot_uid = _uuid_or_none(post_data.get("timeslot"))
            existing_rp = None
            if post_data.get("day") and rp_slot_uid and post_data.get("applies_to_level"):
                existing_rp = ReservedPeriod.objects.filter(
                    timetable=timetable,
                    day=post_data.get("day"),
                    timeslot_id=rp_slot_uid,
                    applies_to_level=post_data.get("applies_to_level"),
                ).first()
            reserved_form = ReservedPeriodForm(post_data, instance=existing_rp)
            reserved_form.fields["timeslot"].queryset = TimeSlot.objects.filter(
                timetable=timetable,
                type=TimeSlot.SlotType.LESSON,
            ).order_by("order")
            if reserved_form.is_valid():
                rp = reserved_form.save(commit=False)
                rp.short_code = (rp.short_code or rp.name)[:20]
                rp.save()
                messages.success(request, f"Reserved period '{rp.name}' saved.")
            else:
                _flash_form_errors(request, reserved_form)
            return _redirect_with_year(request, "core:timetable_settings", selected_year)

        elif action == "delete_reserved_period":
            rp_uid = _uuid_or_none(request.POST.get("reserved_id"))
            if rp_uid:
                ReservedPeriod.objects.filter(pk=rp_uid, timetable=timetable).delete()
                messages.success(request, "Reserved period deleted.")
            return _redirect_with_year(request, "core:timetable_settings", selected_year)

    timeslots = (
        list(TimeSlot.objects.filter(timetable=timetable).order_by("order", "start"))
        if timetable
        else []
    )
    reserved_periods = (
        list(
            ReservedPeriod.objects.filter(timetable=timetable)
            .select_related("timeslot", "purpose")
            .order_by("day", "timeslot__order", "applies_to_level")
        )
        if timetable
        else []
    )
    capacity = (
        validate_timetable_capacity(timetable, get_campus_scope(request.user))
        if timetable
        else {}
    )

    has_saved_breaks_state = bool(
        timetable and (timetable.breaks_config is not None and timeslots)
    )
    configured_breaks = (
        list(timetable.breaks_config)
        if has_saved_breaks_state
        else default_breaks_config()
    )
    breakfast_slot = (
        configured_breaks[0]
        if len(configured_breaks) >= 1
        else {"label": "BREAK FAST", "start": "", "end": ""}
    )
    lunch_slot = (
        configured_breaks[1]
        if len(configured_breaks) >= 2
        else {"label": "LUNCH", "start": "", "end": ""}
    )

    return render(
        request,
        "core/timetable/settings.html",
        {
            "selected_year": selected_year,
            "academic_years": list(AcademicYear.objects.order_by("-start_date")),
            "timetable": timetable,
            "timeslots": timeslots,
            "reserved_periods": reserved_periods,
            "reserved_form": reserved_form,
            "capacity": capacity,
            "breakfast_slot": breakfast_slot,
            "lunch_slot": lunch_slot,
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_GET
def classroom_timetable_view(request, class_pk):
    """Display interactive weekly timetable grid for a ClassGroup."""
    selected_year = _resolve_selected_year(request)
    timetable = _get_or_init_timetable(selected_year)
    class_group = _get_viewable_class(request, class_pk, selected_year)

    is_broad_viewer = (
        can_manage_timetable(request.user)
        or is_hod_user(request.user)
        or is_subject_teacher_user(request.user)
    )
    if not (
        is_broad_viewer
        or is_form_master_for_class(request.user, class_group, academic_year=selected_year)
    ):
        raise PermissionDenied("You do not have permission to view class timetables.")

    can_edit = bool(
        can_manage_timetable(request.user)
        and can_access_campus(request.user, class_group.campus_id)
        and timetable
        and (
            request.user.is_superuser
            or is_active_workspace(request, "admin")
            or is_active_workspace(request, "academic_head")
        )
    )
    ctx = _build_classroom_grid_context(
        timetable, class_group, can_edit=can_edit, user=request.user
    )
    ctx["selected_year"] = selected_year
    if is_broad_viewer:
        classes = ClassGroup.objects.all()
        if get_campus_scope(request.user) is not None:
            profile = get_user_profile(request.user)
            classes = classes.filter(
                Q(pk__in=_campus_classes(request.user).values("pk"))
                | Q(pk=class_group.pk)
                | Q(form_master=profile)
                | Q(
                    pk__in=TeacherClassification.objects.filter(
                        teacher=profile, academic_year=selected_year
                    ).values("class_group_id")
                )
            )
        ctx["all_classes"] = sorted(
            classes.order_by("name"), key=_natural_class_sort_key
        )
    else:
        profile = get_user_profile(request.user)
        from core.models import FormMasterAssignment

        fm_ids = (
            set(
                FormMasterAssignment.objects.filter(
                    academic_year=selected_year,
                    teacher=profile,
                    is_active=True,
                ).values_list("class_group_id", flat=True)
            )
            | set(
                ClassGroup.objects.filter(form_master=profile).values_list("pk", flat=True)
            )
            if (profile and selected_year)
            else {class_group.pk}
        )
        ctx["all_classes"] = sorted(
            ClassGroup.objects.filter(pk__in=fm_ids).order_by("name"),
            key=_natural_class_sort_key,
        )

    if request.htmx:
        return render(request, "core/timetable/partials/timetable_grid.html", ctx)
    return render(request, "core/timetable/classroom_timetable.html", ctx)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_POST
def timetable_update_slot_view(request, class_pk):
    """Manually assign or clear a `(class_group, period)` timetable slot."""
    from core.services.timetable import update_timetable_slot

    selected_year = _resolve_selected_year(request)
    timetable = _get_or_init_timetable(selected_year)
    class_group = get_object_or_404(
        _campus_classes(request.user).select_related("programme"), pk=class_pk
    )

    period_uid = _uuid_or_none(request.POST.get("period_id"))
    period = (
        Period.objects.filter(pk=period_uid, timetable=timetable)
        .select_related("timeslot")
        .first()
        if (timetable and period_uid)
        else None
    )

    clear_flag = bool(request.POST.get("clear"))
    subject_uid = _uuid_or_none(request.POST.get("subject_id"))
    teacher_uid = _uuid_or_none(request.POST.get("teacher_id"))
    subject = Subject.objects.filter(pk=subject_uid).first() if subject_uid else None
    teacher = (
        _campus_teachers(request.user, selected_year)
        .filter(pk=teacher_uid)
        .select_related("user")
        .first()
        if teacher_uid
        else None
    )

    if teacher_uid and teacher is None and not clear_flag:
        # Never save the lesson without the teacher that was asked for.
        slot_feedback = {
            "level": "error",
            "message": "The selected teacher is not available on your campus.",
        }
    else:
        slot_feedback = update_timetable_slot(
            timetable,
            class_group,
            period,
            clear=clear_flag,
            subject=subject,
            teacher=teacher,
        )

    if request.htmx:
        ctx = _build_classroom_grid_context(
            timetable,
            class_group,
            can_edit=bool(timetable),
            user=request.user,
        )
        response = render(request, "core/timetable/partials/timetable_grid.html", ctx)
        if slot_feedback:
            response["HX-Trigger"] = json.dumps(
                {
                    "showToast": {
                        "message": slot_feedback["message"],
                        "level": slot_feedback["level"],
                    }
                }
            )
        return response

    if slot_feedback:
        if slot_feedback["level"] == "error":
            messages.error(request, slot_feedback["message"])
        else:
            messages.success(request, slot_feedback["message"])
    return _redirect_with_year(
        request, "core:classroom_timetable", selected_year, class_pk=class_group.pk
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_GET
def teacher_timetable_view(request, teacher_pk):
    """Display weekly teaching timetable for a classroom teacher."""
    target_teacher = _get_viewable_teacher(request, teacher_pk)
    if not target_teacher.is_teaching_staff:
        raise PermissionDenied("The selected staff member is not a classroom teacher.")

    requester_profile = get_user_profile(request.user)
    selected_year = _resolve_selected_year(request)
    is_mgr = can_manage_timetable(request.user)
    is_hod = is_hod_user(request.user)
    is_own_timetable = bool(
        requester_profile
        and requester_profile.pk == target_teacher.pk
        and is_subject_teacher_user(request.user)
    )

    if not (is_mgr or is_hod or is_own_timetable):
        raise PermissionDenied("You may only view your own teaching timetable.")

    headed_ids = set()
    if is_hod and not is_mgr and not is_own_timetable:
        headed_ids = set(
            Department.objects.filter(head=requester_profile).values_list("id", flat=True)
        )
        in_headed_dept = bool(
            target_teacher.department_id in headed_ids
            or (
                selected_year
                and TeacherClassification.objects.filter(
                    academic_year=selected_year,
                    teacher=target_teacher,
                    subject__department_id__in=headed_ids,
                ).exists()
            )
        )
        if not in_headed_dept:
            raise PermissionDenied(
                "As HOD, you may only view teaching timetables within your department."
            )

    timetable = _get_or_init_timetable(selected_year)
    matrix = (
        build_teacher_timetable_matrix(timetable, target_teacher)
        if timetable
        else {"timeslots": [], "rows": []}
    )
    if selected_year and (is_mgr or is_hod):
        teacher_qs = _campus_teachers(
            request.user,
            selected_year,
            UserProfile.objects.filter(
                teaching_classifications__academic_year=selected_year,
                user__is_active=True,
            ),
        ).filter(Q(role="TEACHER") | Q(is_teacher=True))
        if is_hod and not is_mgr:
            teacher_qs = teacher_qs.filter(
                Q(department_id__in=headed_ids)
                | Q(teaching_classifications__subject__department_id__in=headed_ids)
            )
        all_teachers = (
            teacher_qs.distinct()
            .select_related("user")
            .order_by("user__first_name", "user__last_name")
        )
    else:
        all_teachers = []

    return render(
        request,
        "core/timetable/teacher_timetable.html",
        {
            "selected_year": selected_year,
            "timetable": timetable,
            "teacher_profile": target_teacher,
            "matrix": matrix,
            "all_teachers": all_teachers,
            "can_switch_teachers": is_mgr or is_hod,
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_GET
def print_classroom_timetable_view(request, class_pk):
    """Printable aSc-style A4 landscape timetable sheet for one ClassGroup."""
    selected_year = _resolve_selected_year(request)
    timetable = _get_or_init_timetable(selected_year)
    class_group = _get_viewable_class(request, class_pk, selected_year)
    if not (
        can_manage_timetable(request.user)
        or is_hod_user(request.user)
        or is_subject_teacher_user(request.user)
        or is_form_master_for_class(request.user, class_group, academic_year=selected_year)
    ):
        raise PermissionDenied("You do not have permission to print class timetables.")

    matrix = (
        build_classroom_timetable_matrix(timetable, class_group)
        if timetable
        else {"timeslots": [], "rows": []}
    )

    return render(
        request,
        "core/timetable/print_timetable.html",
        {
            "mode": "class",
            "selected_year": selected_year,
            "timetable": timetable,
            "entity_title": class_group.name,
            "entity_subtitle": (
                f"{class_group.form_master_label}: {class_group.form_master.user.get_full_name() or class_group.form_master.user.username}"
                if class_group.form_master_id
                else (class_group.programme.name if class_group.programme_id else "")
            ),
            "matrix": matrix,
            "generated_at": timezone.localtime(),
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@require_GET
def print_teacher_timetable_view(request, teacher_pk):
    """Printable aSc-style A4 landscape timetable sheet for one Teacher."""
    target_teacher = _get_viewable_teacher(request, teacher_pk)
    if not target_teacher.is_teaching_staff:
        raise PermissionDenied("The selected staff member is not a classroom teacher.")

    requester_profile = get_user_profile(request.user)
    selected_year = _resolve_selected_year(request)
    is_mgr = can_manage_timetable(request.user)
    is_hod = is_hod_user(request.user)
    is_own_timetable = bool(
        requester_profile
        and requester_profile.pk == target_teacher.pk
        and is_subject_teacher_user(request.user)
    )
    if not (is_mgr or is_hod or is_own_timetable):
        raise PermissionDenied("You may only print your own teaching timetable.")

    if is_hod and not is_mgr and not is_own_timetable:
        headed_ids = set(
            Department.objects.filter(head=requester_profile).values_list("id", flat=True)
        )
        in_headed_dept = bool(
            target_teacher.department_id in headed_ids
            or (
                selected_year
                and TeacherClassification.objects.filter(
                    academic_year=selected_year,
                    teacher=target_teacher,
                    subject__department_id__in=headed_ids,
                ).exists()
            )
        )
        if not in_headed_dept:
            raise PermissionDenied(
                "As HOD, you may only print teaching timetables within your department."
            )

    timetable = _get_or_init_timetable(selected_year)
    matrix = (
        build_teacher_timetable_matrix(timetable, target_teacher)
        if timetable
        else {"timeslots": [], "rows": []}
    )
    teacher_name = target_teacher.user.get_full_name() or target_teacher.user.username

    return render(
        request,
        "core/timetable/print_timetable.html",
        {
            "mode": "teacher",
            "selected_year": selected_year,
            "timetable": timetable,
            "entity_title": f"Teacher {teacher_name}",
            "entity_subtitle": (
                target_teacher.department.name if target_teacher.department_id else ""
            ),
            "matrix": matrix,
            "generated_at": timezone.localtime(),
        },
    )


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_GET
def print_all_timetables_view(request):
    """Batch A4 landscape printable booklet across classes and/or teachers."""
    selected_year = _resolve_selected_year(request)
    timetable = _get_or_init_timetable(selected_year)
    scope = (request.GET.get("scope") or "all").strip().lower()
    print_year = ClassYear.parse(request.GET.get("level"))

    sheets: List[Dict[str, Any]] = []
    preloaded_slots: List[TimeSlot] = []
    schedules_by_class: Dict[Any, List[Schedule]] = defaultdict(list)
    schedules_by_teacher: Dict[Any, List[Schedule]] = defaultdict(list)

    if timetable:
        preloaded_slots = list(
            TimeSlot.objects.filter(timetable=timetable).order_by("order", "start")
        )
        all_schedules = list(
            Schedule.objects.filter(timetable=timetable)
            .select_related(
                "period",
                "period__timeslot",
                "subject",
                "class_group",
                "teacher__user",
            )
            .order_by(
                "period__day",
                "period__timeslot__order",
                "class_group__name",
                "subject__name",
            )
        )
        for sch in all_schedules:
            if sch.class_group_id:
                schedules_by_class[sch.class_group_id].append(sch)
            if sch.teacher_id:
                schedules_by_teacher[sch.teacher_id].append(sch)

    if timetable and scope in ("all", "classes"):
        for cg in sorted(
            _campus_classes(request.user).select_related("programme", "form_master__user"),
            key=_natural_class_sort_key,
        ):
            if print_year and class_cohort(cg) != print_year.cohort:
                continue
            sheets.append(
                {
                    "mode": "class",
                    "entity_title": cg.name,
                    "entity_subtitle": cg.programme.name if cg.programme_id else "",
                    "matrix": build_classroom_timetable_matrix(
                        timetable,
                        cg,
                        timeslots=preloaded_slots,
                        schedules=schedules_by_class.get(cg.pk, []),
                    ),
                }
            )

    if timetable and scope in ("all", "teachers") and selected_year:
        teachers = (
            _campus_teachers(
                request.user,
                selected_year,
                UserProfile.objects.filter(
                    teaching_classifications__academic_year=selected_year
                ),
            )
            .distinct()
            .select_related("user", "department")
            .order_by("user__first_name", "user__last_name")
        )
        for tr in teachers:
            tr_name = tr.user.get_full_name() or tr.user.username
            sheets.append(
                {
                    "mode": "teacher",
                    "entity_title": f"Teacher {tr_name}",
                    "entity_subtitle": tr.department.name if tr.department_id else "",
                    "matrix": build_teacher_timetable_matrix(
                        timetable,
                        tr,
                        timeslots=preloaded_slots,
                        schedules=schedules_by_teacher.get(tr.pk, []),
                    ),
                }
            )

    return render(
        request,
        "core/timetable/print_all_timetables.html",
        {
            "selected_year": selected_year,
            "timetable": timetable,
            "scope": scope,
            "level_filter": print_year.label if print_year else "",
            "sheets": sheets,
            "generated_at": timezone.localtime(),
        },
    )
