"""
Teaching & Learning Services: Academic Head Oversight, Yearly Form Master
Assignments, Classroom Lesson Attendance, and Continuous Assessment (SBA + Exams).

Note: Lesson Notes / Lesson Plans are intentionally excluded per product scope.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AcademicYear,
    Assessment,
    AssessmentReminder,
    ClassAttendance,
    ClassAttendanceRecord,
    ClassGroup,
    ClassWork,
    ClassWorkMark,
    Department,
    DisciplinaryRecord,
    Examination,
    ExamMark,
    Exeat,
    ExeatMovement,
    ExeatReconciliation,
    FormMasterAssignment,
    GradeBand,
    LessonAttendance,
    LessonAttendanceRecord,
    MarkChange,
    MarkStatus,
    Period,
    RollCallEntry,
    RollCallSession,
    Schedule,
    SickBayVisit,
    SchoolConfiguration,
    SchoolLevel,
    StaffNotification,
    StaffRole,
    Student,
    StudentSubjectChoice,
    Subject,
    TeacherAttendance,
    TeacherClassification,
    TeacherIncidentReport,
    TeacherPreference,
    TimeTable,
    TotalAssessment,
    UserProfile,
    get_user_profile,
)
from core.permissions import (
    NON_TEACHING_ROLES,
    campus_filter_q,
    is_academic_head_or_admin,
    is_hod_user,
)
from core.services.school_levels import level_is_certain
from core.services.subject_choices import (
    class_work_q,
    ranked_q,
    register_changes,
    students_taking,
    taking_q,
)
from tenancy.entitlements import feature_enabled

TWOPLACES = Decimal("0.01")

REPORT_PERIOD_CHOICES = (
    ("daily", "Daily"),
    ("weekly", "Weekly"),
    ("monthly", "Monthly"),
    ("termly", "Termly"),
    ("yearly", "Yearly"),
)


def _require_academic_features_enabled() -> None:
    if not feature_enabled("academic_features"):
        raise PermissionDenied(
            "Academic and timetable features are currently disabled for this school."
        )


def resolve_reporting_period(
    period_key: Optional[str],
    academic_year: Optional[AcademicYear] = None,
    active_term: Optional[AcademicTerm] = None,
    reference_date: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Resolve a normalized reporting period (`daily`, `weekly`, `monthly`, `termly`, `yearly`)
    into inclusive `(start_date, end_date)` bounds for dashboard summaries.
    """
    ref = reference_date or timezone.localdate()
    key = (period_key or "weekly").strip().lower()
    valid_keys = {k for k, _ in REPORT_PERIOD_CHOICES}
    if key not in valid_keys:
        key = "weekly"

    if key == "daily":
        start_d, end_d = ref, ref
        label = f"Daily ({ref:%d %b %Y})"
    elif key == "weekly":
        start_d = ref - timedelta(days=ref.weekday())
        end_d = ref
        label = f"This Week ({start_d:%d %b} – {end_d:%d %b})"
    elif key == "monthly":
        start_d = ref.replace(day=1)
        end_d = ref
        label = f"This Month ({ref:%B %Y})"
    elif key == "termly":
        if active_term and active_term.start_date:
            start_d = active_term.start_date
            end_d = min(ref, active_term.end_date) if active_term.end_date else ref
            label = f"This Term ({active_term.get_term_display()})"
        elif academic_year and academic_year.start_date:
            start_d = academic_year.start_date
            end_d = min(ref, academic_year.end_date) if academic_year.end_date else ref
            label = f"This Term ({academic_year.name})"
        else:
            start_d, end_d = ref - timedelta(days=90), ref
            label = "This Term"
    else:  # yearly
        if academic_year and academic_year.start_date:
            start_d = academic_year.start_date
            end_d = academic_year.end_date or ref
            label = f"Academic Year ({academic_year.name})"
        else:
            start_d = date(ref.year, 1, 1)
            end_d = ref
            label = f"Year ({ref.year})"

    if end_d < start_d:
        start_d = end_d

    return {
        "key": key,
        "label": label,
        "start_date": start_d,
        "end_date": end_d,
        "choices": REPORT_PERIOD_CHOICES,
    }


# ==============================================================================
# 1. ACADEMIC HEAD GOVERNANCE & YEARLY FORM MASTER ASSIGNMENT
# ==============================================================================


def _require_academic_head_or_admin(
    actor: Any,
) -> Optional[UserProfile]:
    """Authorize academic governance."""
    _require_academic_features_enabled()
    if actor is None:
        raise PermissionDenied("Authentication is required.")
    if not getattr(actor, "is_authenticated", False):
        raise PermissionDenied("Authentication is required.")
    profile = get_user_profile(actor)
    if actor.is_superuser or (profile and profile.can_oversee_teaching_learning):
        return profile
    raise PermissionDenied(
        "Only the Academic Head or System Administrator may manage yearly "
        f"{SchoolConfiguration.for_levels().form_master_label} assignments and "
        "school-wide teaching oversight."
    )


@transaction.atomic
def assign_or_reassign_form_master(
    academic_year: AcademicYear,
    class_group: ClassGroup,
    teacher: UserProfile,
    actor: Any = None,
    notes: str = "",
    notify: bool = True,
) -> FormMasterAssignment:
    """
    Assign or re-assign a Form Master to oversee a `ClassGroup` for an `AcademicYear`.

    Governed by the Academic Head (or System Administrator). Automatically updates
    `ClassGroup.form_master` and sends a `StaffNotification` to the assigned teacher.
    """
    _require_academic_head_or_admin(actor)

    if teacher.role in NON_TEACHING_ROLES or not (
        teacher.role == StaffRole.FORM_MASTER or teacher.is_teaching_staff
    ):
        raise ValidationError(
            f"Only a {class_group.form_master_label} or Classroom Teacher can be "
            "assigned to oversee a class group."
        )

    now = timezone.now()
    assignment, _ = FormMasterAssignment.objects.update_or_create(
        academic_year=academic_year,
        class_group=class_group,
        defaults={
            "teacher": teacher,
            "assigned_by": (
                actor if actor and getattr(actor, "is_authenticated", False) else None
            ),
            "is_active": True,
            "notes": (notes or "").strip(),
            "notified_at": now if notify else None,
        },
    )

    if notify and teacher.user_id:
        label = class_group.form_master_label
        StaffNotification.objects.create(
            user=teacher.user,
            kind=StaffNotification.Kind.FORM_MASTER_ASSIGNMENT,
            title=f"{label} Assignment: {class_group.name} ({academic_year.name})",
            message=(
                f"You have been assigned as {label} for {class_group.name} "
                f"for the {academic_year.name} academic year to oversee the affairs of the class."
            ),
            url="/academics/form-master/",
        )

    return assignment


@transaction.atomic
def carry_over_form_masters_to_year(
    source_year: AcademicYear,
    target_year: AcademicYear,
    actor: Any = None,
    overwrite_existing: bool = False,
    notify: bool = True,
    campus_id: Any = None,
) -> Dict[str, Any]:
    """
    Bulk re-assign Form Masters from `source_year` into `target_year` so the
    Academic Head can roll over or adjust yearly Form Master assignments easily.
    ``campus_id`` limits the roll-over to one campus's classes.
    """
    _require_academic_head_or_admin(actor)

    source_queryset = FormMasterAssignment.objects.filter(
        academic_year=source_year,
        is_active=True,
    )
    if campus_id is not None:
        source_queryset = source_queryset.filter(class_group__campus_id=campus_id)
    source_assignments = list(
        source_queryset.select_related("class_group", "teacher__user")
    )

    created_or_updated: List[FormMasterAssignment] = []
    skipped_classes: List[str] = []

    for src in source_assignments:
        exists = FormMasterAssignment.objects.filter(
            academic_year=target_year,
            class_group=src.class_group,
        ).exists()
        if exists and not overwrite_existing:
            skipped_classes.append(src.class_group.name)
            continue

        assigned = assign_or_reassign_form_master(
            academic_year=target_year,
            class_group=src.class_group,
            teacher=src.teacher,
            actor=actor,
            notes=src.notes,
            notify=notify,
        )
        created_or_updated.append(assigned)

    return {
        "assigned_count": len(created_or_updated),
        "skipped_classes": skipped_classes,
        "assignments": created_or_updated,
    }


@transaction.atomic
def sync_current_year_form_masters(academic_year: AcademicYear) -> int:
    """
    Synchronize every `ClassGroup.form_master` pointer to match the active
    `FormMasterAssignment` rows for `academic_year` (clearing classes that have
    no active Form Master in `academic_year`).
    """
    _require_academic_features_enabled()
    if academic_year is None:
        return 0
    active_by_class_id = {
        a.class_group_id: a.teacher
        for a in FormMasterAssignment.objects.filter(
            academic_year=academic_year,
            is_active=True,
        ).select_related("teacher")
    }
    updated = 0
    for cg in ClassGroup.objects.all():
        target_teacher = active_by_class_id.get(cg.pk)
        target_id = target_teacher.pk if target_teacher else None
        if cg.form_master_id != target_id:
            cg.form_master = target_teacher
            cg.save(update_fields=["form_master", "updated_at"])
            updated += 1
    return updated


@transaction.atomic
def configure_form_master_assignment_for_staff(
    academic_year: AcademicYear,
    class_group: ClassGroup,
    teacher: UserProfile,
    actor: Any,
) -> FormMasterAssignment:
    """Configure a Form Master as part of staff-account lifecycle management."""
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise PermissionDenied("Authentication is required.")
    profile = get_user_profile(actor)
    if not actor.is_superuser and not (
        profile and profile.has_role(StaffRole.ADMIN)
    ):
        raise PermissionDenied(
            "Only a System Administrator may configure staff-account academic duties."
        )
    assignment, _ = FormMasterAssignment.objects.update_or_create(
        academic_year=academic_year,
        class_group=class_group,
        defaults={
            "teacher": teacher,
            "assigned_by": actor,
            "is_active": True,
            "notified_at": timezone.now(),
        },
    )
    class_group.form_master = teacher
    class_group.save(update_fields=["form_master", "updated_at"])
    return assignment


def filter_teachers_by_campus(teachers, campus, academic_year):
    """Limit ``teachers`` to those assigned to ``campus`` or teaching a class there."""
    if campus is None:
        return teachers
    return teachers.filter(
        Q(campus=campus)
        | Q(
            pk__in=TeacherClassification.objects.filter(
                academic_year=academic_year, class_group__campus=campus
            ).values("teacher_id")
        )
    )


def _on_campus(queryset, campus, lookup="class_group__campus"):
    """Limit ``queryset`` to classes on ``campus``; None keeps every campus."""
    return queryset if campus is None else queryset.filter(**{lookup: campus})


def get_academic_head_overview(
    academic_year: AcademicYear,
    target_date: Optional[date] = None,
    campus=None,
) -> Dict[str, Any]:
    """
    Return a comprehensive Teaching & Learning oversight summary for the Academic Head:
    - Department teacher allocation counts & teacher notification status
    - Pre-generation preference window status & teacher preference submission count
    - Form Master yearly assignment coverage across ClassGroups
    - School-wide Teacher Attendance & lesson delivery compliance
    - Student Class & Lesson Attendance rates per ClassGroup + SBA gradebook coverage
    - Recent classroom conduct reports

    Passing ``campus`` limits every figure to that campus's classes and students.
    """
    timetable = TimeTable.objects.filter(academic_year=academic_year).first()
    class_groups = list(
        _on_campus(ClassGroup.objects.all(), campus, "campus")
        .select_related("programme", "form_master__user")
        .order_by("name")
    )
    total_classes = len(class_groups)
    form_master_count = _on_campus(
        FormMasterAssignment.objects.filter(
            academic_year=academic_year,
            is_active=True,
        ),
        campus,
    ).count()

    classifications_qs = _on_campus(
        TeacherClassification.objects.filter(academic_year=academic_year), campus
    )
    total_allocations = classifications_qs.count()
    notified_allocations = classifications_qs.filter(
        notified_at__isnull=False
    ).count()
    assigned_teacher_ids = set(
        classifications_qs.values_list("teacher_id", flat=True).distinct()
    )
    preferences_submitted = TeacherPreference.objects.filter(
        academic_year=academic_year,
        teacher_id__in=assigned_teacher_ids,
    ).count()

    dept_alloc_counts = {
        row["subject__department_id"]: row
        for row in classifications_qs.values("subject__department_id").annotate(
            allocations_count=Count("id"),
            notified_count=Count("id", filter=Q(notified_at__isnull=False)),
        )
    }
    departments_summary: List[Dict[str, Any]] = []
    for dept in (
        Department.objects.select_related("head__user")
        .annotate(subjects_count=Count("subjects"))
        .order_by("name")
    ):
        agg = dept_alloc_counts.get(dept.pk, {})
        departments_summary.append(
            {
                "department": dept,
                "head": dept.head,
                "subjects_count": dept.subjects_count,
                "allocations_count": agg.get("allocations_count", 0),
                "notified_count": agg.get("notified_count", 0),
            }
        )

    teacher_attendance_summary = get_department_teacher_attendance_summary(
        academic_year=academic_year,
        target_date=target_date,
        campus=campus,
    )

    # School-wide student class attendance & lesson attendance aggregation
    enrolled_by_class = {
        row["class_group_id"]: row["cnt"]
        for row in Student.objects.filter(status=Student.EnrollmentStatus.ENROLLED)
        .values("class_group_id")
        .annotate(cnt=Count("id"))
    }
    class_att_agg = {
        row["attendance__class_group_id"]: row
        for row in ClassAttendanceRecord.objects.filter(
            attendance__academic_year=academic_year
        )
        .values("attendance__class_group_id")
        .annotate(
            total=Count("id"),
            attended=Count(
                "id",
                filter=Q(
                    status__in=[
                        ClassAttendanceRecord.Status.PRESENT,
                        ClassAttendanceRecord.Status.LATE,
                    ]
                ),
            ),
            absent=Count(
                "id",
                filter=Q(status=ClassAttendanceRecord.Status.ABSENT),
            ),
        )
    }
    lesson_att_agg = {
        row["attendance__class_group_id"]: row
        for row in LessonAttendanceRecord.objects.filter(
            attendance__academic_year=academic_year
        )
        .values("attendance__class_group_id")
        .annotate(
            total=Count("id"),
            attended=Count(
                "id",
                filter=Q(
                    status__in=[
                        LessonAttendanceRecord.Status.PRESENT,
                        LessonAttendanceRecord.Status.LATE,
                    ]
                ),
            ),
        )
    }
    assessments_by_class = {
        row["class_group_id"]: row["cnt"]
        for row in Assessment.objects.filter(academic_year=academic_year)
        .values("class_group_id")
        .annotate(cnt=Count("id"))
    }

    total_class_recs = 0
    total_class_attended = 0
    total_lesson_recs = 0
    total_lesson_attended = 0
    class_health_rows: List[Dict[str, Any]] = []
    for cg in class_groups:
        c_stats = class_att_agg.get(cg.pk, {})
        c_total = c_stats.get("total", 0)
        c_att = c_stats.get("attended", 0)
        total_class_recs += c_total
        total_class_attended += c_att

        l_stats = lesson_att_agg.get(cg.pk, {})
        l_total = l_stats.get("total", 0)
        l_att = l_stats.get("attended", 0)
        total_lesson_recs += l_total
        total_lesson_attended += l_att

        class_health_rows.append(
            {
                "class_group": cg,
                "enrolled_count": enrolled_by_class.get(cg.pk, 0),
                "class_attendance_rate": (
                    round((c_att / c_total) * 100.0, 1) if c_total > 0 else None
                ),
                "class_absent_count": c_stats.get("absent", 0),
                "lesson_attendance_rate": (
                    round((l_att / l_total) * 100.0, 1) if l_total > 0 else None
                ),
                "assessments_count": assessments_by_class.get(cg.pk, 0),
            }
        )

    student_class_attendance_rate = (
        round((total_class_attended / total_class_recs) * 100.0, 1)
        if total_class_recs > 0
        else 100.0
    )
    student_lesson_attendance_rate = (
        round((total_lesson_attended / total_lesson_recs) * 100.0, 1)
        if total_lesson_recs > 0
        else 100.0
    )

    year_conduct_filter = Q(academic_term__academic_year=academic_year) | Q(
        academic_term__isnull=True
    )
    conduct_reports = TeacherIncidentReport.objects.filter(year_conduct_filter)
    if campus is not None:
        conduct_reports = conduct_reports.filter(
            campus_filter_q(
                campus,
                "student__campus_id",
                fallback_campus_lookups=("student__house__campus_id",),
            )
        )
    conduct_qs = (
        conduct_reports.select_related("student", "student__class_group", "reported_by")
        .order_by("-created_at")
    )

    # Read-only Teacher Subject-Classgroup summary (single aggregated pass)
    today_date = target_date or timezone.localdate()
    today_class_sessions = {
        s.class_group_id: s
        for s in ClassAttendance.objects.filter(
            academic_year=academic_year,
            date=today_date,
        ).select_related("marked_by__user")
    }
    today_class_counts = {
        row["attendance__class_group_id"]: row
        for row in ClassAttendanceRecord.objects.filter(
            attendance__academic_year=academic_year,
            attendance__date=today_date,
        )
        .values("attendance__class_group_id")
        .annotate(
            present=Count(
                "id",
                filter=Q(
                    status__in=[
                        ClassAttendanceRecord.Status.PRESENT,
                        ClassAttendanceRecord.Status.LATE,
                    ]
                ),
            ),
            absent=Count(
                "id",
                filter=Q(status=ClassAttendanceRecord.Status.ABSENT),
            ),
            exeat=Count(
                "id",
                filter=Q(status=ClassAttendanceRecord.Status.ON_EXEAT),
            ),
            infirmary=Count(
                "id",
                filter=Q(status=ClassAttendanceRecord.Status.INFIRMARY),
            ),
        )
    }
    conduct_by_class = {
        row["student__class_group_id"]: row["cnt"]
        for row in conduct_reports.order_by()
        .values("student__class_group_id")
        .annotate(cnt=Count("id"))
    }
    for crow in class_health_rows:
        cg_id = crow["class_group"].pk
        t_counts = today_class_counts.get(cg_id, {})
        crow["today_marked"] = cg_id in today_class_sessions
        crow["today_present"] = t_counts.get("present", 0)
        crow["today_absent"] = t_counts.get("absent", 0)
        crow["today_exeat"] = t_counts.get("exeat", 0)
        crow["today_infirmary"] = t_counts.get("infirmary", 0)
        crow["conduct_count"] = conduct_by_class.get(cg_id, 0)

    tc_list = list(
        classifications_qs.select_related(
            "teacher__user", "class_group", "subject", "subject__department"
        ).order_by("class_group__name", "subject__name")
    )
    lesson_sessions_by_pair = {
        (row["teacher_id"], row["class_group_id"], row["subject_id"]): row["cnt"]
        for row in LessonAttendance.objects.filter(academic_year=academic_year)
        .values("teacher_id", "class_group_id", "subject_id")
        .annotate(cnt=Count("id"))
    }
    lesson_rates_by_pair = {
        (
            row["attendance__teacher_id"],
            row["attendance__class_group_id"],
            row["attendance__subject_id"],
        ): row
        for row in LessonAttendanceRecord.objects.filter(
            attendance__academic_year=academic_year
        )
        .values(
            "attendance__teacher_id",
            "attendance__class_group_id",
            "attendance__subject_id",
        )
        .annotate(
            total=Count("id"),
            attended=Count(
                "id",
                filter=Q(
                    status__in=[
                        LessonAttendanceRecord.Status.PRESENT,
                        LessonAttendanceRecord.Status.LATE,
                    ]
                ),
            ),
        )
    }
    sba_by_pair = {
        (row["class_group_id"], row["subject_id"]): row["cnt"]
        for row in Assessment.objects.filter(academic_year=academic_year)
        .values("class_group_id", "subject_id")
        .annotate(cnt=Count("id"))
    }
    # The latest term's gradebook for each class and subject.
    latest_gradebook = {
        (row.class_group_id, row.subject_id): row
        for row in Assessment.objects.filter(academic_year=academic_year).order_by(
            F("academic_term__start_date").asc(nulls_first=True)
        )
    }
    changes = register_changes(academic_year)
    teacher_classgroup_rows: List[Dict[str, Any]] = []
    for tc in tc_list:
        triple = (tc.teacher_id, tc.class_group_id, tc.subject_id)
        lr = lesson_rates_by_pair.get(triple, {})
        l_tot = lr.get("total", 0)
        l_att = lr.get("attended", 0)
        teacher_classgroup_rows.append(
            {
                "classification": tc,
                "teacher": tc.teacher,
                "class_group": tc.class_group,
                "subject": tc.subject,
                "enrolled_count": enrolled_by_class.get(tc.class_group_id, 0)
                + changes[(tc.class_group_id, tc.subject_id)],
                "lessons_logged": lesson_sessions_by_pair.get(triple, 0),
                "lesson_attendance_rate": (
                    round((l_att / l_tot) * 100.0, 1) if l_tot > 0 else None
                ),
                "sba_count": sba_by_pair.get((tc.class_group_id, tc.subject_id), 0),
                "assessment": latest_gradebook.get(
                    (tc.class_group_id, tc.subject_id)
                ),
            }
        )

    return {
        "academic_year": academic_year,
        "timetable": timetable,
        "preference_window_open": (
            timetable.is_preference_submission_open() if timetable else False
        ),
        "total_classes": total_classes,
        "form_masters_assigned": form_master_count,
        "unassigned_form_master_classes": max(0, total_classes - form_master_count),
        "total_teacher_allocations": total_allocations,
        "notified_teacher_allocations": notified_allocations,
        "assigned_teachers_count": len(assigned_teacher_ids),
        "preferences_submitted_count": preferences_submitted,
        "lesson_attendance_sessions": _on_campus(
            LessonAttendance.objects.filter(academic_year=academic_year), campus
        ).count(),
        "class_attendance_sessions_count": _on_campus(
            ClassAttendance.objects.filter(academic_year=academic_year), campus
        ).count(),
        "student_class_attendance_rate": student_class_attendance_rate,
        "student_lesson_attendance_rate": student_lesson_attendance_rate,
        "assessments_count": _on_campus(
            Assessment.objects.filter(academic_year=academic_year), campus
        ).count(),
        "departments": departments_summary,
        "teacher_attendance_summary": teacher_attendance_summary,
        "class_health_rows": class_health_rows,
        "teacher_classgroup_rows": teacher_classgroup_rows,
        "conduct_reports_count": conduct_qs.count(),
        "recent_conduct_reports": list(conduct_qs[:8]),
    }


# ==============================================================================
# 2. FORM MASTER CLASS AFFAIRS OVERSIGHT
# ==============================================================================


def get_form_master_class_overview(
    academic_year: AcademicYear,
    class_group: ClassGroup,
    actor: Any = None,
    target_date: Optional[date] = None,
    report_period: str = "weekly",
    active_term: Optional[AcademicTerm] = None,
) -> Dict[str, Any]:
    """
    Build the Form Master's oversight summary for `class_group` in `academic_year`:
    - Daily class attendance register with live Exeat, Infirmary & Official Activity indicators
    - Period-scoped (Daily/Weekly/Monthly/Termly/Yearly) register & lesson reports
    - Enrolled student roster
    - Assigned subject teachers (`TeacherClassification`)
    - Class & Lesson attendance breakdown per student (`Present`, `Absent`, `Late`, `Excused`)
    - Continuous Assessment (SBA + Exam) subject completion and student averages
    - Classroom conduct reports & disciplinary records for students in the class
    """
    if actor is not None and getattr(actor, "is_authenticated", False):
        from core.permissions import is_form_master_for_class

        is_assigned_fm = is_form_master_for_class(
            actor, class_group, academic_year=academic_year
        )

        if not (actor.is_superuser or is_assigned_fm):
            raise PermissionDenied(
                f"Only the assigned {class_group.form_master_label} for this class "
                f"group may access the {class_group.form_master_label} workspace."
            )

    students = list(
        Student.objects.filter(
            class_group=class_group,
            status=Student.EnrollmentStatus.ENROLLED,
        ).order_by("full_name")
    )
    classifications = list(
        TeacherClassification.objects.filter(
            academic_year=academic_year,
            class_group=class_group,
        )
        .select_related("subject", "teacher__user")
        .order_by("subject__name")
    )

    records = list(
        LessonAttendanceRecord.objects.filter(
            class_work_q(class_group, academic_year, "attendance"),
            attendance__academic_year=academic_year,
        ).select_related("student")
    )
    att_by_student: Dict[Any, Dict[str, int]] = defaultdict(
        lambda: {"Present": 0, "Absent": 0, "Late": 0, "Excused": 0, "total": 0}
    )
    for rec in records:
        bucket = att_by_student[rec.student_id]
        bucket[rec.status] = bucket.get(rec.status, 0) + 1
        bucket["total"] += 1

    class_records = list(
        ClassAttendanceRecord.objects.filter(
            attendance__academic_year=academic_year,
            attendance__class_group=class_group,
        ).select_related("student")
    )
    class_att_by_student: Dict[Any, Dict[str, int]] = defaultdict(
        lambda: {
            "Present": 0,
            "Absent": 0,
            "Late": 0,
            "Excused": 0,
            "OnExeat": 0,
            "Infirmary": 0,
            "total": 0,
        }
    )
    for crec in class_records:
        cbucket = class_att_by_student[crec.student_id]
        cbucket[crec.status] = cbucket.get(crec.status, 0) + 1
        cbucket["total"] += 1

    totals_qs = TotalAssessment.objects.filter(
        class_work_q(class_group, academic_year, "assessment"),
        assessment__academic_year=academic_year,
    )
    if active_term is not None:
        totals_qs = totals_qs.filter(
            assessment__academic_term=active_term
        )
    totals = list(
        totals_qs.select_related("assessment__subject", "student")
    )
    scores_by_student: Dict[Any, List[Decimal]] = defaultdict(list)
    for tot in totals:
        if not tot.is_excused:
            scores_by_student[tot.student_id].append(tot.total_score)

    student_summaries: List[Dict[str, Any]] = []
    for st in students:
        att = att_by_student[st.pk]
        attended = att["Present"] + att["Late"]
        att_rate = (
            round((attended / att["total"]) * 100.0, 1) if att["total"] > 0 else 100.0
        )
        catt = class_att_by_student[st.pk]
        c_attended = catt["Present"] + catt["Late"]
        c_att_rate = (
            round((c_attended / catt["total"]) * 100.0, 1) if catt["total"] > 0 else 100.0
        )
        st_scores = scores_by_student.get(st.pk, [])
        avg_score = (
            (sum(st_scores, Decimal("0.00")) / Decimal(len(st_scores))).quantize(
                TWOPLACES, rounding=ROUND_HALF_UP
            )
            if st_scores
            else Decimal("0.00")
        )
        student_summaries.append(
            {
                "student": st,
                "attendance_counts": dict(att),
                "attendance_rate": att_rate,
                "class_attendance_counts": dict(catt),
                "class_attendance_rate": c_att_rate,
                "subjects_assessed": len(st_scores),
                "average_score": avg_score,
            }
        )

    daily_sheet = get_class_attendance_sheet(
        academic_year=academic_year,
        class_group=class_group,
        target_date=target_date,
    )
    class_sessions_qs = ClassAttendance.objects.filter(
        academic_year=academic_year,
        class_group=class_group,
    ).select_related("marked_by__user")
    year_conduct_filter = Q(academic_term__academic_year=academic_year) | Q(
        academic_term__isnull=True
    )
    class_conduct_reports = list(
        TeacherIncidentReport.objects.filter(
            year_conduct_filter, student__class_group=class_group
        )
        .select_related("student", "reported_by", "reviewed_by")
        .order_by("-created_at")[:10]
    )
    class_disciplinary_records = list(
        DisciplinaryRecord.objects.filter(
            year_conduct_filter, student__class_group=class_group
        )
        .select_related("student")
        .order_by("-created_at")[:10]
    )

    period_info = resolve_reporting_period(
        report_period,
        academic_year=academic_year,
        active_term=active_term,
        reference_date=target_date,
    )
    p_start = period_info["start_date"]
    p_end = period_info["end_date"]

    p_class_sessions = ClassAttendance.objects.filter(
        academic_year=academic_year,
        class_group=class_group,
        date__range=(p_start, p_end),
    )
    p_class_agg = ClassAttendanceRecord.objects.filter(
        attendance__academic_year=academic_year,
        attendance__class_group=class_group,
        attendance__date__range=(p_start, p_end),
    ).aggregate(
        total=Count("id"),
        present=Count("id", filter=Q(status=ClassAttendanceRecord.Status.PRESENT)),
        absent=Count("id", filter=Q(status=ClassAttendanceRecord.Status.ABSENT)),
        late=Count("id", filter=Q(status=ClassAttendanceRecord.Status.LATE)),
        excused=Count("id", filter=Q(status=ClassAttendanceRecord.Status.EXCUSED)),
        exeat=Count("id", filter=Q(status=ClassAttendanceRecord.Status.ON_EXEAT)),
        infirmary=Count("id", filter=Q(status=ClassAttendanceRecord.Status.INFIRMARY)),
    )
    p_total = p_class_agg["total"] or 0
    p_attended = (p_class_agg["present"] or 0) + (p_class_agg["late"] or 0)
    p_class_rate = round((p_attended / p_total) * 100.0, 1) if p_total > 0 else None

    p_lesson_sessions = LessonAttendance.objects.filter(
        academic_year=academic_year,
        class_group=class_group,
        date__range=(p_start, p_end),
    )
    p_lesson_agg = LessonAttendanceRecord.objects.filter(
        attendance__academic_year=academic_year,
        attendance__class_group=class_group,
        attendance__date__range=(p_start, p_end),
    ).aggregate(
        total=Count("id"),
        attended=Count(
            "id",
            filter=Q(
                status__in=[
                    LessonAttendanceRecord.Status.PRESENT,
                    LessonAttendanceRecord.Status.LATE,
                ]
            ),
        ),
    )
    pl_total = p_lesson_agg["total"] or 0
    pl_att = p_lesson_agg["attended"] or 0
    p_lesson_rate = round((pl_att / pl_total) * 100.0, 1) if pl_total > 0 else None

    p_conduct_count = TeacherIncidentReport.objects.filter(
        student__class_group=class_group,
        created_at__date__range=(p_start, p_end),
    ).count()

    period_report = {
        **period_info,
        "register_sessions_count": p_class_sessions.count(),
        "total_records": p_total,
        "present_count": p_class_agg["present"] or 0,
        "absent_count": p_class_agg["absent"] or 0,
        "late_count": p_class_agg["late"] or 0,
        "excused_count": p_class_agg["excused"] or 0,
        "exeat_count": p_class_agg["exeat"] or 0,
        "infirmary_count": p_class_agg["infirmary"] or 0,
        "class_attendance_rate": p_class_rate,
        "lesson_sessions_count": p_lesson_sessions.count(),
        "lesson_attendance_rate": p_lesson_rate,
        "conduct_reports_count": p_conduct_count,
    }

    return {
        "academic_year": academic_year,
        "class_group": class_group,
        "form_master": class_group.form_master,
        "students_count": len(students),
        "subject_allocations": classifications,
        "student_summaries": student_summaries,
        "daily_sheet": daily_sheet,
        "period_report": period_report,
        "class_attendance_sessions_count": class_sessions_qs.count(),
        "recent_class_sessions": list(class_sessions_qs[:7]),
        "class_conduct_reports": class_conduct_reports,
        "class_disciplinary_records": class_disciplinary_records,
    }


# ==============================================================================
# 3. LESSON ATTENDANCE SERVICE
# ==============================================================================


@transaction.atomic
def record_lesson_attendance(
    academic_year: AcademicYear,
    class_group: ClassGroup,
    subject: Subject,
    teacher: UserProfile,
    status_by_student_id: Optional[Mapping[Any, str]] = None,
    remarks_by_student_id: Optional[Mapping[Any, str]] = None,
    attendance_date: Optional[date] = None,
    period: Optional[Period] = None,
    schedule: Optional[Schedule] = None,
    academic_term: Optional[AcademicTerm] = None,
    topic_taught: str = "",
    remarks: str = "",
) -> LessonAttendance:
    """
    Create or update a `LessonAttendance` session and record each enrolled student's
    attendance status (`Present`, `Absent`, `Late`, `Excused`).

    Any enrolled student in `class_group` not explicitly listed in `status_by_student_id`
    defaults to `Present`.
    """
    _require_academic_features_enabled()
    att_date = attendance_date or timezone.localdate()
    valid_statuses = {choice[0] for choice in LessonAttendanceRecord.Status.choices}
    status_map = {str(k): v for k, v in (status_by_student_id or {}).items()}
    remarks_map = {str(k): v for k, v in (remarks_by_student_id or {}).items()}

    for st_val in status_map.values():
        if st_val not in valid_statuses:
            raise ValidationError(
                f"Invalid lesson attendance status '{st_val}'. Valid choices: {', '.join(sorted(valid_statuses))}."
            )

    attendance, _ = LessonAttendance.objects.update_or_create(
        academic_year=academic_year,
        class_group=class_group,
        subject=subject,
        teacher=teacher,
        date=att_date,
        period=period,
        defaults={
            "academic_term": academic_term,
            "schedule": schedule,
            "topic_taught": (topic_taught or "").strip(),
            "remarks": (remarks or "").strip(),
        },
    )

    enrolled_students = list(students_taking(class_group, subject, academic_year))
    student_ids = [s.pk for s in enrolled_students]
    exceptions = get_student_live_exceptions(student_ids, target_date=att_date)
    exeat_ids = exceptions["exeat_ids"]
    infirmary_ids = exceptions["infirmary_ids"]
    activity_ids = exceptions["official_activity_ids"]

    for student in enrolled_students:
        st_key = str(student.pk)
        if student.pk in exeat_ids or student.pk in infirmary_ids or student.pk in activity_ids:
            # Active Exeat / Sick Bay / Official Activity cannot be marked Present
            chosen_status = LessonAttendanceRecord.Status.EXCUSED
        elif st_key in status_map:
            chosen_status = status_map[st_key]
        elif str(student.id) in status_map:
            chosen_status = status_map[str(student.id)]
        else:
            chosen_status = LessonAttendanceRecord.Status.PRESENT

        chosen_remark = remarks_map.get(st_key, "")
        if not chosen_remark and chosen_status == LessonAttendanceRecord.Status.EXCUSED:
            if student.pk in exeat_ids:
                chosen_remark = "On Exeat"
            elif student.pk in infirmary_ids:
                chosen_remark = "In Sick Bay"
            elif student.pk in activity_ids:
                chosen_remark = "Official Activity"

        LessonAttendanceRecord.objects.update_or_create(
            attendance=attendance,
            student=student,
            defaults={
                "status": chosen_status,
                "remarks": (chosen_remark or "").strip(),
            },
        )

    return attendance


def get_lesson_attendance_sheet(
    academic_year: Optional[AcademicYear],
    class_group: ClassGroup,
    subject: Subject,
    teacher: Optional[UserProfile],
    target_date: Optional[date] = None,
    period: Optional[Period] = None,
) -> Dict[str, Any]:
    """
    Build a pre-filled lesson attendance sheet for `(class_group, subject)` on `target_date`,
    loading any saved session records and auto-filling active Exeat, Sick Bay, and
    Official Activity exceptions as `Excused`.
    """
    day = target_date or timezone.localdate()
    students = list(students_taking(class_group, subject, academic_year))
    student_ids = [s.pk for s in students]
    exceptions = get_student_live_exceptions(student_ids, target_date=day)
    exeat_ids = exceptions["exeat_ids"]
    infirmary_ids = exceptions["infirmary_ids"]
    activity_ids = exceptions["official_activity_ids"]

    session = None
    if academic_year and teacher:
        qs = LessonAttendance.objects.filter(
            academic_year=academic_year,
            class_group=class_group,
            subject=subject,
            teacher=teacher,
            date=day,
        )
        if period is not None:
            session = qs.filter(period=period).first()
        else:
            session = qs.filter(period__isnull=True).first() or qs.order_by("-created_at").first()

    existing_by_student: Dict[Any, LessonAttendanceRecord] = {}
    if session:
        for rec in LessonAttendanceRecord.objects.filter(attendance=session):
            existing_by_student[rec.student_id] = rec

    rows: List[Dict[str, Any]] = []
    counts = {"Present": 0, "Absent": 0, "Late": 0, "Excused": 0}
    for st in students:
        existing = existing_by_student.get(st.pk)
        is_on_exeat = st.pk in exeat_ids
        is_in_infirmary = st.pk in infirmary_ids
        is_official_activity = st.pk in activity_ids
        is_historical_date = day < timezone.localdate()
        if existing and is_historical_date:
            suggested = existing.status
            remark = existing.remarks
        elif is_on_exeat:
            suggested = LessonAttendanceRecord.Status.EXCUSED
            remark = "On Exeat"
        elif is_in_infirmary:
            suggested = LessonAttendanceRecord.Status.EXCUSED
            remark = "In Sick Bay"
        elif is_official_activity:
            suggested = LessonAttendanceRecord.Status.EXCUSED
            remark = "Official Activity"
        elif existing:
            suggested = existing.status
            remark = existing.remarks
        else:
            suggested = LessonAttendanceRecord.Status.PRESENT
            remark = ""

        counts[suggested] = counts.get(suggested, 0) + 1
        rows.append(
            {
                "student": st,
                "existing": existing,
                "status": suggested,
                "remarks": remark,
                "is_on_exeat": is_on_exeat,
                "is_in_infirmary": is_in_infirmary,
                "is_official_activity": is_official_activity,
                "has_exception": is_on_exeat or is_in_infirmary or is_official_activity,
            }
        )

    return {
        "target_date": day,
        "session": session,
        "is_marked": session is not None,
        "students_count": len(students),
        "counts": counts,
        "rows": rows,
    }


# ==============================================================================
# 4. CONTINUOUS ASSESSMENT (SBA) & EXAMINATION GRADING SERVICE
# ==============================================================================


# (grade, remark, minimum score), highest first.
STANDARD_SHS_BANDS = (
    ("A1", "Excellent", Decimal("80")),
    ("B2", "Very Good", Decimal("70")),
    ("B3", "Good", Decimal("65")),
    ("C4", "Credit", Decimal("60")),
    ("C5", "Credit", Decimal("55")),
    ("C6", "Credit", Decimal("50")),
    ("D7", "Pass", Decimal("45")),
    ("E8", "Pass", Decimal("40")),
    ("F9", "Fail", Decimal("0")),
)
# The official NaCCA scale. A score between two bands, such as 67.5, stays in
# the lower one until it reaches the next minimum.
JHS_BANDS = (
    ("HP", "Highly Proficient", Decimal("80")),
    ("P", "Proficient", Decimal("68")),
    ("AP", "Approaching Proficiency", Decimal("54")),
    ("D", "Developing", Decimal("40")),
    ("E", "Emerging", Decimal("0")),
)


def jhs_grade_key() -> List[str]:
    """Explain each JHS grade, for example "P = Proficient (68–79)"."""
    key = []
    above: Optional[Decimal] = None
    for grade, remark, minimum in JHS_BANDS:
        if above is None:
            scores = f"{minimum} and above"
        elif not minimum:
            scores = f"{above - 1} and below"
        else:
            scores = f"{minimum}–{above - 1}"
        key.append(f"{grade} = {remark} ({scores})")
        above = minimum
    return key


def grading_bands(class_group: ClassGroup) -> Sequence[Tuple[str, str, Decimal]]:
    """
    Return the grades for a class, highest first, or none when it shows scores only.

    SHTS shares the SHS scale. An unlabelled class counts as SHS only in a school
    that teaches a secondary level.
    """
    level = class_group.school_level
    if level == SchoolLevel.JHS:
        return JHS_BANDS
    if level == SchoolLevel.SHTS or (not level and level_is_certain(class_group)):
        level = SchoolLevel.SHS
    bands = tuple(
        GradeBand.objects.filter(scale__school_level=level)
        .order_by("-minimum_score")
        .values_list("grade", "remark", "minimum_score")
    )
    if not bands and level == SchoolLevel.SHS:
        return STANDARD_SHS_BANDS
    return bands


def grade_for_score(
    total_score: Decimal, bands: Sequence[Tuple[str, str, Decimal]]
) -> Tuple[str, str]:
    """Return the (grade, remark) a 0–100 score earns, blank when there is none."""
    score = Decimal(str(total_score)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    for grade, remark, minimum_score in bands:
        if score >= minimum_score:
            return grade, remark
    return "", ""


MARK_WORDS = {
    "ab": MarkStatus.ABSENT,
    "abs": MarkStatus.ABSENT,
    "absent": MarkStatus.ABSENT,
    "ex": MarkStatus.EXCUSED,
    "exc": MarkStatus.EXCUSED,
    "excused": MarkStatus.EXCUSED,
}


def _read_mark(raw: Any) -> Optional[Tuple[str, Decimal]]:
    """Return (status, score) for a score, ``Absent`` or ``Excused``; None if blank."""
    text = "" if raw is None else str(raw).strip()
    if not text:
        return None
    if text.lower() in MARK_WORDS:
        return MARK_WORDS[text.lower()], Decimal("0.00")
    try:
        score = Decimal(text).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        score = None
    if score is None or not score.is_finite():
        raise ValidationError(f"'{text[:20]}' is not a score, Absent or Excused.")
    return MarkStatus.SCORED, score


def _record_marks(
    parent: Any,
    marks: Any,
    parent_field: str,
    entries: Mapping[Any, Any],
    actor: Any,
    recalculate: bool,
) -> List[Any]:
    """Save marks for one exercise or examination, and what each one was before."""
    _require_academic_features_enabled()
    assessment = Assessment.objects.select_for_update().get(pk=parent.assessment_id)
    assessment.require_open()

    actor = actor if getattr(actor, "is_authenticated", False) else None
    students_by_id = {
        str(s.pk): s
        for s in Student.objects.filter(
            taking_q(
                assessment.class_group, assessment.subject, assessment.academic_year
            )
        )
    }
    existing = {
        mark.student_id: mark for mark in marks.objects.filter(**{parent_field: parent})
    }
    saved, changes = [], []
    for raw_sid, raw_entry in entries.items():
        student = students_by_id.get(str(raw_sid))
        if not student:
            continue
        mark = existing.get(student.pk)
        old_entry = mark.entry if mark else ""
        value = _read_mark(raw_entry)
        if value is None:
            if mark is None:
                continue
            mark.delete()
            new_entry = ""
        else:
            if mark is None:
                mark = marks(student=student, **{parent_field: parent})
            mark.status, mark.score = value
            new_entry = mark.entry
            if new_entry != old_entry:
                mark.save()
            saved.append(mark)
        if new_entry != old_entry:
            changes.append(
                MarkChange(
                    assessment=assessment,
                    student=student,
                    component=parent.title,
                    old_entry=old_entry,
                    new_entry=new_entry,
                    changed_by=actor,
                )
            )
    MarkChange.objects.bulk_create(changes)
    if recalculate:
        recalculate_total_assessments(assessment)
    return saved


@transaction.atomic
def record_classwork_marks(
    classwork: ClassWork,
    scores_by_student_id: Mapping[Any, Any],
    recalculate: bool = True,
    actor: Any = None,
) -> List[ClassWorkMark]:
    """
    Upsert per-student marks for a `ClassWork` exercise and optionally recalculate
    the parent `Assessment`'s `TotalAssessment` standings.

    Each value is a score, ``Absent``, ``Excused``, or blank to remove the mark.
    """
    return _record_marks(
        classwork, ClassWorkMark, "classwork", scores_by_student_id, actor, recalculate
    )


@transaction.atomic
def record_exam_marks(
    examination: Examination,
    scores_by_student_id: Mapping[Any, Any],
    recalculate: bool = True,
    actor: Any = None,
) -> List[ExamMark]:
    """
    Upsert per-student marks for a terminal `Examination` and optionally recalculate
    the parent `Assessment`'s `TotalAssessment` standings.

    Values are read as in `record_classwork_marks`.
    """
    return _record_marks(
        examination, ExamMark, "examination", scores_by_student_id, actor, recalculate
    )


@transaction.atomic
def recalculate_total_assessments(
    assessment: Assessment,
) -> List[TotalAssessment]:
    """
    Recompute `TotalAssessment` rows for the enrolled students who take the subject with
    `assessment.class_group`:
    - Counts an absent mark as 0 and leaves out exercises a student is excused from.
    - Gives no total, grade or position to a student excused from the exam.
    - Sums raw `ClassWorkMark` scores across all `ClassWork` exercises under `assessment`
      and scales them to `assessment.classwork_percentage` (e.g. 30%).
    - Scales `ExamMark` under `assessment.examination` to `assessment.exam_percentage`
      (e.g. 70%).
    - Computes `total_score = scaled_classwork_score + scaled_exam_score`, the `grade`
      and `remarks` for the class's level, and tie-aware class `position`.

    A locked gradebook keeps its saved results, even if the grading rules change.
    """
    _require_academic_features_enabled()
    # Read the lock afresh: the caller may hold a copy from before it was set.
    if Assessment.objects.filter(pk=assessment.pk, is_locked=True).exists():
        return list(assessment.total_assessments.select_related("student"))

    classworks = list(assessment.classworks.all())
    total_cw_max = sum(
        (cw.max_score for cw in classworks), Decimal("0.00")
    )

    max_by_classwork = {cw.pk: cw.max_score for cw in classworks}
    cw_marks_by_student: Dict[Any, Decimal] = defaultdict(lambda: Decimal("0.00"))
    excused_max: Dict[Any, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for mark in ClassWorkMark.objects.filter(classwork__in=classworks):
        cw_marks_by_student[mark.student_id] += mark.score
        if mark.status == MarkStatus.EXCUSED:
            excused_max[mark.student_id] += max_by_classwork[mark.classwork_id]

    exam = getattr(assessment, "examination", None)
    exam_max = exam.max_score if exam else Decimal("100.00")
    exam_marks_by_student: Dict[Any, Decimal] = {}
    exam_status: Dict[Any, str] = {}
    if exam:
        for em in ExamMark.objects.filter(examination=exam):
            exam_marks_by_student[em.student_id] = em.score
            exam_status[em.student_id] = em.status

    assessed_student_ids = set(cw_marks_by_student.keys()) | set(
        exam_marks_by_student.keys()
    )
    if not assessed_student_ids:
        TotalAssessment.objects.filter(assessment=assessment).delete()
        return []

    TotalAssessment.objects.filter(assessment=assessment).exclude(
        student_id__in=assessed_student_ids
    ).delete()

    cw_weight = (
        Decimal("30.00")
        if assessment.classwork_percentage is None
        else assessment.classwork_percentage
    )
    exam_weight = (
        Decimal("70.00")
        if assessment.exam_percentage is None
        else assessment.exam_percentage
    )

    students = Student.objects.filter(
        ranked_q(assessment, assessed_student_ids),
        status=Student.EnrollmentStatus.ENROLLED,
    ).order_by("full_name")
    bands = grading_bands(assessment.class_group)
    upserted: List[TotalAssessment] = []
    unranked: List[TotalAssessment] = []
    for student in students:
        if student.pk not in assessed_student_ids:
            continue
        raw_cw = cw_marks_by_student.get(student.pk, Decimal("0.00"))
        cw_max = total_cw_max - excused_max[student.pk]
        # Excused from every exercise: the exam alone decides the result.
        only_exam = total_cw_max > Decimal("0.00") and cw_max <= Decimal("0.00")
        student_exam_weight = exam_weight + cw_weight if only_exam else exam_weight
        status = (
            exam_status.get(student.pk, MarkStatus.SCORED)
            if exam_weight > Decimal("0.00")
            else MarkStatus.SCORED
        )
        if only_exam and exam_weight <= Decimal("0.00"):
            status = MarkStatus.EXCUSED
        excused = status == MarkStatus.EXCUSED
        if cw_max > Decimal("0.00"):
            scaled_cw = ((raw_cw / cw_max) * cw_weight).quantize(
                TWOPLACES, rounding=ROUND_HALF_UP
            )
        else:
            scaled_cw = Decimal("0.00")

        raw_exam = exam_marks_by_student.get(student.pk, Decimal("0.00"))
        if exam and exam_max > Decimal("0.00"):
            scaled_exam = ((raw_exam / exam_max) * student_exam_weight).quantize(
                TWOPLACES, rounding=ROUND_HALF_UP
            )
        else:
            scaled_exam = Decimal("0.00")

        total_score = (scaled_cw + scaled_exam).quantize(
            TWOPLACES, rounding=ROUND_HALF_UP
        )
        grade, remark = grade_for_score(total_score, bands)
        if excused:
            total_score, grade, remark = Decimal("0.00"), "", "Excused"

        tot, _ = TotalAssessment.objects.update_or_create(
            assessment=assessment,
            student=student,
            defaults={
                "raw_classwork_score": raw_cw,
                "raw_classwork_max": cw_max,
                "scaled_classwork_score": scaled_cw,
                "raw_exam_score": raw_exam,
                "scaled_exam_score": scaled_exam,
                "total_score": total_score,
                "grade": grade,
                "remarks": remark,
                "exam_status": status,
            },
        )
        if excused:
            if tot.position is not None:
                tot.position = None
                tot.save(update_fields=["position", "updated_at"])
            unranked.append(tot)
        else:
            upserted.append(tot)

    # Compute tie-aware competition positions (1, 1, 3, ...)
    upserted.sort(key=lambda t: (-t.total_score, t.student.full_name))
    current_rank = 0
    last_score: Optional[Decimal] = None
    for idx, tot in enumerate(upserted, start=1):
        if last_score is None or tot.total_score < last_score:
            current_rank = idx
            last_score = tot.total_score
        if tot.position != current_rank:
            tot.position = current_rank
            tot.save(update_fields=["position", "updated_at"])

    TotalAssessment.objects.filter(assessment=assessment).exclude(
        student_id__in=[tot.student_id for tot in upserted]
    ).update(position=None)

    return upserted + unranked


@transaction.atomic
def update_assessment_weights(
    assessment: Assessment,
    *,
    classwork_percentage: Decimal,
    exam_percentage: Decimal,
) -> Assessment:
    """Update SBA and Exam weights on an unlocked `Assessment` and recalculate totals."""
    _require_academic_features_enabled()
    locked_assessment = Assessment.objects.select_for_update().get(pk=assessment.pk)
    locked_assessment.require_open()
    locked_assessment.classwork_percentage = classwork_percentage
    locked_assessment.exam_percentage = exam_percentage
    locked_assessment.save()
    recalculate_total_assessments(locked_assessment)
    return locked_assessment


@transaction.atomic
def create_classwork_exercise(
    assessment: Assessment,
    *,
    title: str,
    max_score: Decimal,
    date_conducted: Any,
) -> ClassWork:
    """Create a validated `ClassWork` exercise on an unlocked `Assessment`."""
    _require_academic_features_enabled()
    locked_assessment = Assessment.objects.select_for_update().get(pk=assessment.pk)
    locked_assessment.require_open()
    cw = ClassWork.objects.create(
        assessment=locked_assessment,
        title=(title or "Class Exercise").strip() or "Class Exercise",
        max_score=max_score,
        date_conducted=date_conducted or timezone.localdate(),
    )
    recalculate_total_assessments(locked_assessment)
    return cw


@transaction.atomic
def update_classwork_exercise(
    classwork: ClassWork,
    *,
    title: str,
    max_score: Decimal,
    date_conducted: Any,
) -> ClassWork:
    """Update a `ClassWork` exercise on an unlocked `Assessment`, guarding existing marks."""
    _require_academic_features_enabled()
    locked_assessment = Assessment.objects.select_for_update().get(
        pk=classwork.assessment_id
    )
    locked_assessment.require_open()
    highest_mark = (
        ClassWorkMark.objects.filter(classwork=classwork)
        .order_by("-score")
        .values_list("score", flat=True)
        .first()
    )
    if highest_mark is not None and max_score < highest_mark:
        raise ValidationError(
            f"Max score ({max_score}) cannot be lower than an already recorded student score ({highest_mark})."
        )
    classwork.title = (title or "Class Exercise").strip() or "Class Exercise"
    classwork.max_score = max_score
    if date_conducted:
        classwork.date_conducted = date_conducted
    classwork.save()
    recalculate_total_assessments(locked_assessment)
    return classwork


@transaction.atomic
def delete_classwork_exercise(classwork: ClassWork, actor: Any = None) -> None:
    """Delete a `ClassWork` exercise from an unlocked `Assessment` and recalculate totals."""
    _require_academic_features_enabled()
    locked_assessment = Assessment.objects.select_for_update().get(
        pk=classwork.assessment_id
    )
    locked_assessment.require_open()
    MarkChange.objects.bulk_create(
        MarkChange(
            assessment=locked_assessment,
            student_id=mark.student_id,
            component=classwork.title,
            old_entry=mark.entry,
            changed_by=actor if getattr(actor, "is_authenticated", False) else None,
        )
        for mark in classwork.marks.all()
    )
    classwork.delete()
    recalculate_total_assessments(locked_assessment)


@transaction.atomic
def update_examination_config(
    examination: Examination,
    *,
    title: str,
    max_score: Decimal,
    date_conducted: Any = None,
) -> Examination:
    """Update `Examination` metadata/max_score on an unlocked `Assessment`."""
    _require_academic_features_enabled()
    locked_assessment = Assessment.objects.select_for_update().get(
        pk=examination.assessment_id
    )
    locked_assessment.require_open()
    highest_mark = (
        ExamMark.objects.filter(examination=examination)
        .order_by("-score")
        .values_list("score", flat=True)
        .first()
    )
    if highest_mark is not None and max_score < highest_mark:
        raise ValidationError(
            f"Exam max score ({max_score}) cannot be lower than an already recorded student score ({highest_mark})."
        )
    examination.title = (
        (title or "End of Term Examination").strip() or "End of Term Examination"
    )
    examination.max_score = max_score
    if date_conducted:
        examination.date_conducted = date_conducted
    examination.save()
    recalculate_total_assessments(locked_assessment)
    return examination


# ==============================================================================
# 5. TEACHER ATTENDANCE TRACKING (HOD & ACADEMIC HEAD)
# ==============================================================================


@transaction.atomic
def record_teacher_attendance(
    academic_year: AcademicYear,
    teacher: UserProfile,
    status: str,
    attendance_date: Optional[date] = None,
    department: Optional[Department] = None,
    schedule: Optional[Schedule] = None,
    check_in_time: Optional[time] = None,
    recorded_by: Any = None,
    remarks: str = "",
    academic_term: Optional[AcademicTerm] = None,
) -> TeacherAttendance:
    """
    Create or update a `TeacherAttendance` record for `teacher` on `attendance_date`.

    Authorized for Academic Head / System Administrator (school-wide) or an HOD
    overseeing the teacher's home or allocated department.
    """
    _require_academic_features_enabled()

    valid_statuses = {choice[0] for choice in TeacherAttendance.Status.choices}
    if status not in valid_statuses:
        raise ValidationError(
            f"Invalid teacher attendance status '{status}'. Valid choices: {', '.join(sorted(valid_statuses))}."
        )

    if not teacher.is_teaching_staff:
        raise ValidationError(
            "Teacher attendance can only be recorded for active teaching staff."
        )

    if recorded_by is not None and getattr(recorded_by, "is_authenticated", False):
        if not (recorded_by.is_superuser or is_academic_head_or_admin(recorded_by)):
            if not is_hod_user(recorded_by):
                raise PermissionDenied(
                    "Only an HOD, Academic Head, or Administrator may record teacher attendance."
                )
            actor_profile = get_user_profile(recorded_by)
            headed_ids = set(
                Department.objects.filter(head=actor_profile).values_list("id", flat=True)
            )

            teacher_dept_ids = set(
                TeacherClassification.objects.filter(
                    academic_year=academic_year,
                    teacher=teacher,
                ).values_list("subject__department_id", flat=True)
            )
            if teacher.department_id:
                teacher_dept_ids.add(teacher.department_id)
            if department and department.pk not in headed_ids:
                raise PermissionDenied(
                    "As HOD, you can only record attendance within your department."
                )
            if not (headed_ids & teacher_dept_ids):
                raise PermissionDenied(
                    "As HOD, you can only record attendance for teachers in your department."
                )

    att_date = attendance_date or timezone.localdate()
    resolved_dept = department or teacher.department
    if resolved_dept is None:
        first_alloc = (
            TeacherClassification.objects.filter(
                academic_year=academic_year, teacher=teacher
            )
            .select_related("subject__department")
            .first()
        )
        if first_alloc and first_alloc.subject_id:
            resolved_dept = first_alloc.subject.department

    from django.db import IntegrityError

    recorder_user = (
        recorded_by
        if recorded_by is not None and getattr(recorded_by, "is_authenticated", False)
        else None
    )
    cleaned_remarks = (remarks or "").strip()

    def _apply_updates(record: TeacherAttendance) -> TeacherAttendance:
        record.academic_year = academic_year
        if academic_term is not None:
            record.academic_term = academic_term
        record.department = resolved_dept
        record.status = status
        if check_in_time is not None:
            record.check_in_time = check_in_time
        if recorder_user is not None:
            record.recorded_by = recorder_user
        record.remarks = cleaned_remarks
        record.save()
        return record

    existing = (
        TeacherAttendance.objects.select_for_update()
        .filter(
            teacher=teacher,
            date=att_date,
            schedule=schedule,
        )
        .first()
    )
    if existing:
        return _apply_updates(existing)

    try:
        with transaction.atomic():
            return TeacherAttendance.objects.create(
                academic_year=academic_year,
                academic_term=academic_term,
                teacher=teacher,
                department=resolved_dept,
                schedule=schedule,
                date=att_date,
                status=status,
                check_in_time=check_in_time,
                recorded_by=recorder_user,
                remarks=cleaned_remarks,
            )
    except IntegrityError:
        existing = (
            TeacherAttendance.objects.select_for_update()
            .filter(
                teacher=teacher,
                date=att_date,
                schedule=schedule,
            )
            .first()
        )
        if existing:
            return _apply_updates(existing)
        raise


def get_department_teacher_attendance_summary(
    academic_year: AcademicYear,
    department: Optional[Department] = None,
    target_date: Optional[date] = None,
    campus=None,
) -> Dict[str, Any]:
    """
    Build a teacher attendance and lesson-delivery summary for either a specific
    `department` (HOD view) or all teaching staff school-wide (Academic Head view).
    Passing ``campus`` keeps its teachers and counts only their work in its classes.
    """
    day = target_date or timezone.localdate()

    if department is not None:
        allocated_ids = set(
            TeacherClassification.objects.filter(
                academic_year=academic_year,
                subject__department=department,
                teacher__user__is_active=True,
            )
            .exclude(teacher__role__in=NON_TEACHING_ROLES)
            .filter(Q(teacher__role=StaffRole.TEACHER) | Q(teacher__is_teacher=True))
            .values_list("teacher_id", flat=True)
        )
        dept_member_ids = set(
            UserProfile.objects.filter(
                department=department,
                user__is_active=True,
            )
            .exclude(role__in=NON_TEACHING_ROLES)
            .filter(Q(role=StaffRole.TEACHER) | Q(is_teacher=True))
            .values_list("pk", flat=True)
        )
        teacher_ids = allocated_ids | dept_member_ids
    else:
        eligible_ids = set(
            UserProfile.objects.filter(user__is_active=True)
            .exclude(role__in=NON_TEACHING_ROLES)
            .filter(Q(role=StaffRole.TEACHER) | Q(is_teacher=True))
            .values_list("pk", flat=True)
        )
        allocated_ids = set(
            TeacherClassification.objects.filter(
                academic_year=academic_year,
                teacher__user__is_active=True,
            )
            .exclude(teacher__role__in=NON_TEACHING_ROLES)
            .filter(Q(teacher__role=StaffRole.TEACHER) | Q(teacher__is_teacher=True))
            .values_list("teacher_id", flat=True)
        )
        teacher_ids = eligible_ids | allocated_ids

    teachers = list(
        filter_teachers_by_campus(
            UserProfile.objects.filter(pk__in=teacher_ids, user__is_active=True),
            campus,
            academic_year,
        )
        .select_related("user", "department")
        .order_by("user__first_name", "user__last_name", "user__username")
    )

    today_by_teacher: Dict[Any, TeacherAttendance] = {}
    counts_by_teacher: Dict[Any, Dict[str, int]] = defaultdict(
        lambda: {"Present": 0, "Late": 0, "Absent": 0, "OfficialDuty": 0, "total": 0}
    )
    if teachers:
        att_qs = TeacherAttendance.objects.filter(
            academic_year=academic_year,
            teacher__in=teachers,
            schedule__isnull=True,
        )
        for rec in att_qs:
            bucket = counts_by_teacher[rec.teacher_id]
            bucket[rec.status] = bucket.get(rec.status, 0) + 1
            bucket["total"] += 1
            if rec.date == day:
                today_by_teacher[rec.teacher_id] = rec

    alloc_filter = Q(academic_year=academic_year)
    lesson_filter = Q(academic_year=academic_year)
    assess_filter = Q(academic_year=academic_year)
    if department is not None:
        alloc_filter &= Q(subject__department=department)
        lesson_filter &= Q(subject__department=department)
        assess_filter &= Q(subject__department=department)
    if campus is not None:
        alloc_filter &= Q(class_group__campus=campus)
        lesson_filter &= Q(class_group__campus=campus)
        assess_filter &= Q(class_group__campus=campus)

    alloc_counts = {
        row["teacher_id"]: row["cnt"]
        for row in TeacherClassification.objects.filter(alloc_filter, teacher__in=teachers)
        .values("teacher_id")
        .annotate(cnt=Count("id"))
    } if teachers else {}
    lesson_counts = {
        row["teacher_id"]: row["cnt"]
        for row in LessonAttendance.objects.filter(lesson_filter, teacher__in=teachers)
        .values("teacher_id")
        .annotate(cnt=Count("id"))
    } if teachers else {}
    assessment_counts = {
        row["teacher_id"]: row["cnt"]
        for row in Assessment.objects.filter(assess_filter, teacher__in=teachers)
        .values("teacher_id")
        .annotate(cnt=Count("id"))
    } if teachers else {}

    present_today = 0
    late_today = 0
    absent_today = 0
    duty_today = 0
    unmarked_today = 0

    rows: List[Dict[str, Any]] = []
    for t in teachers:
        today_rec = today_by_teacher.get(t.pk)
        if today_rec:
            if today_rec.status == TeacherAttendance.Status.PRESENT:
                present_today += 1
            elif today_rec.status == TeacherAttendance.Status.LATE:
                late_today += 1
            elif today_rec.status == TeacherAttendance.Status.ABSENT:
                absent_today += 1
            elif today_rec.status == TeacherAttendance.Status.OFFICIAL_DUTY:
                duty_today += 1
        else:
            unmarked_today += 1

        yr_counts = counts_by_teacher[t.pk]
        rows.append(
            {
                "teacher": t,
                "department": t.department,
                "today_record": today_rec,
                "today_status": today_rec.status if today_rec else "",
                "today_check_in_time": (
                    today_rec.check_in_time.strftime("%H:%M")
                    if (today_rec and today_rec.check_in_time)
                    else ""
                ),
                "today_remarks": today_rec.remarks if today_rec else "",
                "present_count": yr_counts["Present"],
                "late_count": yr_counts["Late"],
                "absent_count": yr_counts["Absent"],
                "duty_count": yr_counts["OfficialDuty"],
                "total_days_marked": yr_counts["total"],
                "allocated_classes_count": alloc_counts.get(t.pk, 0),
                "lessons_logged_count": lesson_counts.get(t.pk, 0),
                "sba_assessments_count": assessment_counts.get(t.pk, 0),
            }
        )

    return {
        "target_date": day,
        "total_teachers": len(rows),
        "present_today": present_today,
        "late_today": late_today,
        "absent_today": absent_today,
        "duty_today": duty_today,
        "unmarked_today": unmarked_today,
        "rows": rows,
    }


# ==============================================================================
# 6. FORM MASTER DAILY CLASS ATTENDANCE (WITH EXEAT / SICK BAY INTEGRATION)
# ==============================================================================


def _register_window(target_date: Optional[date]) -> tuple:
    """
    The span a register asks about, as (start, end, is_past_day).

    A past day is looked at as a whole. Today is looked at as it stands now, so a
    student who has come back is no longer locked.
    """
    day = target_date or timezone.localdate()
    if day >= timezone.localdate():
        now = timezone.now()
        return now, now, False
    tz = timezone.get_current_timezone()
    return (
        timezone.make_aware(timezone.datetime.combine(day, time.min), tz),
        timezone.make_aware(timezone.datetime.combine(day, time.max), tz),
        True,
    )


def _active_exeat_ids_for_students(
    student_ids: Sequence[Any], target_date: Optional[date] = None
) -> set:
    if not student_ids:
        return set()
    start, end, is_past_day = _register_window(target_date)

    movement_ids = ExeatMovement.objects.filter(
        Q(actual_return__isnull=True) | Q(actual_return__gt=start),
        exeat__student_id__in=student_ids,
        actual_departure__lte=end,
    ).values_list("exeat__student_id", flat=True)
    reconciled_ids = ExeatReconciliation.objects.filter(
        Q(actual_return__isnull=True) | Q(actual_return__gt=start),
        exeat__student_id__in=student_ids,
        outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
        actual_departure__lte=end,
    ).values_list("exeat__student_id", flat=True)
    out_ids = set(movement_ids).union(reconciled_ids)
    if not is_past_day:
        # Holding a pass is not the same as having left with it.
        return out_ids

    approved_ids = Exeat.objects.filter(
        student_id__in=student_ids,
        status=Exeat.Status.APPROVED,
        expected_departure__lte=end,
        expected_return__gte=start,
    ).exclude(
        movement__actual_return__lt=start
    ).exclude(
        reconciliation__outcome__in=(
            ExeatReconciliation.Outcome.RETURNED,
            ExeatReconciliation.Outcome.UNUSED,
        )
    ).values_list("student_id", flat=True)
    return out_ids.union(approved_ids)


def _active_infirmary_ids_for_students(
    student_ids: Sequence[Any],
    target_date: Optional[date] = None,
) -> set:
    if not student_ids:
        return set()
    start, end, _is_past_day = _register_window(target_date)
    return set(
        SickBayVisit.objects.filter(
            Q(checked_out_at__isnull=True) | Q(checked_out_at__gt=start),
            student_id__in=student_ids,
            checked_in_at__lte=end,
        ).values_list("student_id", flat=True)
    )


def _active_official_activity_ids_for_students(
    student_ids: Sequence[Any], target_date: Optional[date] = None
) -> set:
    """Return student IDs marked on Official Activity in non-voided roll call on `target_date`."""
    if not student_ids:
        return set()
    day = target_date or timezone.localdate()
    return set(
        RollCallEntry.objects.filter(
            student_id__in=student_ids,
            status=RollCallEntry.Status.OFFICIAL_ACTIVITY,
            session__date=day,
        )
        .exclude(session__status=RollCallSession.Status.VOIDED)
        .values_list("student_id", flat=True)
    )


def get_student_live_exceptions(
    student_ids: Sequence[Any], target_date: Optional[date] = None
) -> Dict[str, set]:
    """Fetch active Exeat, open Sick Bay, and Official Activity student IDs in compact queries."""
    return {
        "exeat_ids": _active_exeat_ids_for_students(student_ids, target_date=target_date),
        "infirmary_ids": _active_infirmary_ids_for_students(
            student_ids,
            target_date=target_date,
        ),
        "official_activity_ids": _active_official_activity_ids_for_students(
            student_ids, target_date=target_date
        ),
    }


def get_class_attendance_sheet(
    academic_year: AcademicYear,
    class_group: ClassGroup,
    target_date: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Build the daily classroom register for `class_group` on `target_date`, pre-flagging
    students currently out on an approved Exeat, admitted in Sick Bay, or on Official Activity.
    """
    day = target_date or timezone.localdate()
    students = list(
        Student.objects.filter(
            class_group=class_group,
            status=Student.EnrollmentStatus.ENROLLED,
        ).order_by("full_name")
    )
    student_ids = [s.pk for s in students]
    exceptions = get_student_live_exceptions(student_ids, target_date=day)
    exeat_ids = exceptions["exeat_ids"]
    infirmary_ids = exceptions["infirmary_ids"]
    activity_ids = exceptions["official_activity_ids"]

    session = ClassAttendance.objects.filter(
        class_group=class_group,
        date=day,
    ).select_related("marked_by__user").first()
    existing_by_student: Dict[Any, ClassAttendanceRecord] = {}
    if session:
        for rec in ClassAttendanceRecord.objects.filter(attendance=session):
            existing_by_student[rec.student_id] = rec

    rows: List[Dict[str, Any]] = []
    present_count = 0
    absent_count = 0
    late_count = 0
    excused_count = 0
    exeat_count = 0
    infirmary_count = 0

    for st in students:
        existing = existing_by_student.get(st.pk)
        is_on_exeat = st.pk in exeat_ids
        is_in_infirmary = st.pk in infirmary_ids
        is_official_activity = st.pk in activity_ids
        if is_on_exeat:
            suggested = ClassAttendanceRecord.Status.ON_EXEAT
            remark = "On Exeat"
        elif is_in_infirmary:
            suggested = ClassAttendanceRecord.Status.INFIRMARY
            remark = "In Sick Bay"
        elif is_official_activity:
            suggested = ClassAttendanceRecord.Status.EXCUSED
            remark = "Official Activity"
        elif existing:
            suggested = existing.status
            remark = existing.remarks
        else:
            suggested = ClassAttendanceRecord.Status.PRESENT
            remark = ""

        if suggested == ClassAttendanceRecord.Status.PRESENT:
            present_count += 1
        elif suggested == ClassAttendanceRecord.Status.ABSENT:
            absent_count += 1
        elif suggested == ClassAttendanceRecord.Status.LATE:
            late_count += 1
        elif suggested == ClassAttendanceRecord.Status.EXCUSED:
            excused_count += 1
        elif suggested == ClassAttendanceRecord.Status.ON_EXEAT:
            exeat_count += 1
        elif suggested == ClassAttendanceRecord.Status.INFIRMARY:
            infirmary_count += 1

        rows.append(
            {
                "student": st,
                "existing": existing,
                "status": suggested,
                "remarks": remark,
                "is_on_exeat": is_on_exeat,
                "is_in_infirmary": is_in_infirmary,
                "is_official_activity": is_official_activity,
                "has_exception": is_on_exeat or is_in_infirmary or is_official_activity,
            }
        )

    return {
        "target_date": day,
        "session": session,
        "is_marked": session is not None,
        "students_count": len(students),
        "present_count": present_count,
        "absent_count": absent_count,
        "late_count": late_count,
        "excused_count": excused_count,
        "exeat_count": exeat_count,
        "infirmary_count": infirmary_count,
        "rows": rows,
    }


@transaction.atomic
def record_daily_class_attendance(
    academic_year: AcademicYear,
    class_group: ClassGroup,
    actor: Any = None,
    status_by_student_id: Optional[Mapping[Any, str]] = None,
    remarks_by_student_id: Optional[Mapping[Any, str]] = None,
    attendance_date: Optional[date] = None,
    academic_term: Optional[AcademicTerm] = None,
    notes: str = "",
) -> ClassAttendance:
    """
    Create or update a Form Master's daily `ClassAttendance` register and per-student
    `ClassAttendanceRecord` rows for `class_group`.
    """
    _require_academic_features_enabled()
    actor_profile = (
        get_user_profile(actor)
        if actor is not None and getattr(actor, "is_authenticated", False)
        else None
    )
    if actor is not None and getattr(actor, "is_authenticated", False):
        from core.permissions import is_form_master_for_class

        is_assigned_fm = is_form_master_for_class(
            actor, class_group, academic_year=academic_year
        )
        if not (actor.is_superuser or is_assigned_fm):
            raise PermissionDenied(
                f"Only the assigned {class_group.form_master_label} for this class "
                "group may mark daily class attendance."
            )

    valid_statuses = {choice[0] for choice in ClassAttendanceRecord.Status.choices}
    status_map = {str(k): v for k, v in (status_by_student_id or {}).items()}
    remarks_map = {str(k): v for k, v in (remarks_by_student_id or {}).items()}

    for st_val in status_map.values():
        if st_val not in valid_statuses:
            raise ValidationError(
                f"Invalid class attendance status '{st_val}'. Valid choices: {', '.join(sorted(valid_statuses))}."
            )

    att_date = attendance_date or timezone.localdate()
    session, _ = ClassAttendance.objects.update_or_create(
        class_group=class_group,
        date=att_date,
        defaults={
            "academic_year": academic_year,
            "academic_term": academic_term,
            "marked_by": actor_profile,
            "notes": (notes or "").strip(),
        },
    )

    students = list(
        Student.objects.filter(
            class_group=class_group,
            status=Student.EnrollmentStatus.ENROLLED,
        ).order_by("full_name")
    )
    student_ids = [s.pk for s in students]
    exceptions = get_student_live_exceptions(student_ids, target_date=att_date)
    exeat_ids = exceptions["exeat_ids"]
    infirmary_ids = exceptions["infirmary_ids"]
    activity_ids = exceptions["official_activity_ids"]

    for st in students:
        st_key = str(st.pk)
        is_historical_date = att_date < timezone.localdate()
        if st.pk in exeat_ids and (not is_historical_date or st_key not in status_map):
            # Active Exeat pass cannot be overridden to Present or Absent
            chosen_status = ClassAttendanceRecord.Status.ON_EXEAT
        elif st.pk in infirmary_ids and (
            not is_historical_date or st_key not in status_map
        ):
            # Open Sick Bay visit cannot be overridden to Present or Absent
            chosen_status = ClassAttendanceRecord.Status.INFIRMARY
        elif st.pk in activity_ids:
            chosen_status = ClassAttendanceRecord.Status.EXCUSED
        elif st_key in status_map:
            chosen_status = status_map[st_key]
        else:
            chosen_status = ClassAttendanceRecord.Status.PRESENT
        chosen_remark = remarks_map.get(st_key, "")
        if not chosen_remark:
            if chosen_status == ClassAttendanceRecord.Status.ON_EXEAT:
                chosen_remark = "On Exeat"
            elif chosen_status == ClassAttendanceRecord.Status.INFIRMARY:
                chosen_remark = "In Sick Bay"
            elif st.pk in activity_ids and chosen_status == ClassAttendanceRecord.Status.EXCUSED:
                chosen_remark = "Official Activity"
        ClassAttendanceRecord.objects.update_or_create(
            attendance=session,
            student=st,
            defaults={
                "status": chosen_status,
                "remarks": (chosen_remark or "").strip(),
            },
        )

    return session


# ==============================================================================
# 7. ASSESSMENT REMINDERS & TEACHER WORKSPACE OVERVIEW
# ==============================================================================


@transaction.atomic
def create_assessment_reminder(
    academic_year: AcademicYear,
    teacher: UserProfile,
    title: str,
    due_date: date,
    actor: Any = None,
    class_group: Optional[ClassGroup] = None,
    subject: Optional[Subject] = None,
    notes: str = "",
    academic_term: Optional[AcademicTerm] = None,
) -> AssessmentReminder:
    """
    Create an `AssessmentReminder` for `teacher` (either self-scheduled or assigned
    by an HOD / Academic Head) and notify the teacher when assigned by leadership.
    """
    _require_academic_features_enabled()

    cleaned_title = (title or "").strip()
    if not cleaned_title:
        raise ValidationError({"title": "Reminder title is required."})
    if not due_date:
        raise ValidationError({"due_date": "Due date is required."})
    if teacher.role in NON_TEACHING_ROLES or not teacher.is_teaching_staff:
        raise ValidationError(
            {"teacher": "Assessment reminders can only be sent to active teaching staff."}
        )

    actor_profile = (
        get_user_profile(actor)
        if actor is not None and getattr(actor, "is_authenticated", False)
        else None
    )
    if actor is not None and getattr(actor, "is_authenticated", False):
        is_self = bool(actor_profile and actor_profile.pk == teacher.pk)
        is_senior = bool(actor.is_superuser or is_academic_head_or_admin(actor))
        if not (is_senior or is_self or is_hod_user(actor)):
            raise PermissionDenied(
                "You do not have permission to create an assessment reminder for this teacher."
            )
        if is_self and not is_senior and (subject is not None or class_group is not None):
            tc_qs = TeacherClassification.objects.filter(
                academic_year=academic_year,
                teacher=teacher,
            )
            if subject is not None:
                tc_qs = tc_qs.filter(subject=subject)
            if class_group is not None:
                tc_qs = tc_qs.filter(class_group=class_group)
            if not tc_qs.exists():
                raise PermissionDenied(
                    "You can only attach subjects or class groups assigned to you for this academic year."
                )
        if not is_senior and not is_self and is_hod_user(actor):
            headed_ids = set(
                Department.objects.filter(head=actor_profile).values_list("id", flat=True)
            )
            if subject and subject.department_id not in headed_ids:
                raise PermissionDenied(
                    "As HOD, you can only send assessment reminders for subjects in your department."
                )
            teacher_dept_ids = set(
                TeacherClassification.objects.filter(
                    academic_year=academic_year,
                    teacher=teacher,
                ).values_list("subject__department_id", flat=True)
            )
            if teacher.department_id:
                teacher_dept_ids.add(teacher.department_id)
            if not (headed_ids & teacher_dept_ids):
                raise PermissionDenied(
                    "As HOD, you can only send assessment reminders to teachers in your department."
                )

    reminder = AssessmentReminder.objects.create(
        academic_year=academic_year,
        academic_term=academic_term,
        teacher=teacher,
        created_by=(
            actor
            if actor is not None and getattr(actor, "is_authenticated", False)
            else None
        ),
        class_group=class_group,
        subject=subject,
        title=cleaned_title,
        due_date=due_date,
        notes=(notes or "").strip(),
    )

    if (
        actor is not None
        and getattr(actor, "is_authenticated", False)
        and actor_profile != teacher
        and teacher.user_id
    ):
        scope_label = ""
        if subject and class_group:
            scope_label = f" ({subject.display_label} · {class_group.name})"
        elif subject:
            scope_label = f" ({subject.display_label})"
        elif class_group:
            scope_label = f" ({class_group.name})"
        StaffNotification.objects.create(
            user=teacher.user,
            kind=StaffNotification.Kind.ASSESSMENT_REMINDER,
            title=f"Assessment Reminder: {cleaned_title}",
            message=(
                f"Assessment reminder due {due_date:%Y-%m-%d}{scope_label}. "
                f"{(notes or '').strip()}"
            ).strip(),
            url="/teaching/",
        )

    return reminder


@transaction.atomic
def toggle_assessment_reminder(
    reminder: AssessmentReminder,
    actor: Any = None,
) -> AssessmentReminder:
    """Mark an `AssessmentReminder` completed or reopen it."""
    _require_academic_features_enabled()

    if actor is not None and getattr(actor, "is_authenticated", False):
        actor_profile = get_user_profile(actor)
        is_self = bool(actor_profile and actor_profile.pk == reminder.teacher_id)
        is_senior = bool(actor.is_superuser or is_academic_head_or_admin(actor))
        if not (is_senior or is_self or is_hod_user(actor)):
            raise PermissionDenied(
                "You do not have permission to update this assessment reminder."
            )
        if not is_senior and not is_self:
            headed_ids = set(
                Department.objects.filter(head=actor_profile).values_list("id", flat=True)
            )
            reminder_subject_dept_id = (
                reminder.subject.department_id if reminder.subject_id else None
            )
            reminder_teacher_dept_id = (
                reminder.teacher.department_id if reminder.teacher_id else None
            )
            in_headed_dept = bool(
                (reminder_subject_dept_id and reminder_subject_dept_id in headed_ids)
                or (
                    reminder_subject_dept_id is None
                    and reminder_teacher_dept_id in headed_ids
                )
            )
            if not in_headed_dept:
                raise PermissionDenied(
                    "As HOD, you may only update assessment reminders within your department."
                )

    reminder.is_completed = not reminder.is_completed
    reminder.completed_at = timezone.now() if reminder.is_completed else None
    reminder.save(update_fields=["is_completed", "completed_at", "updated_at"])
    return reminder


def get_teacher_workspace_overview(
    academic_year: Optional[AcademicYear],
    active_term: Optional[AcademicTerm],
    profile: Optional[UserProfile],
    report_period: str = "weekly",
    target_date: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Compile assignment SBA/exam mark-completion progress, active & completed
    `AssessmentReminder`s, personal `TeacherAttendance` summary, and period-scoped
    (`daily`/`weekly`/`monthly`/`termly`/`yearly`) teaching reports for `profile`.
    """
    period_info = resolve_reporting_period(
        report_period,
        academic_year=academic_year,
        active_term=active_term,
        reference_date=target_date,
    )
    empty_period_report = {
        **period_info,
        "lessons_logged": 0,
        "lesson_attendance_rate": None,
        "present_count": 0,
        "absent_count": 0,
        "late_count": 0,
        "excused_count": 0,
        "total_student_marks": 0,
        "my_attendance_counts": {
            "Present": 0,
            "Late": 0,
            "Absent": 0,
            "OfficialDuty": 0,
            "total": 0,
        },
        "per_class_breakdown": [],
    }
    if not academic_year or not profile:
        return {
            "assignment_cards": [],
            "active_reminders": [],
            "completed_reminders": [],
            "overdue_reminders_count": 0,
            "my_attendance_counts": {
                "Present": 0,
                "Late": 0,
                "Absent": 0,
                "OfficialDuty": 0,
                "total": 0,
            },
            "period_report": empty_period_report,
        }

    assignments = list(
        TeacherClassification.objects.filter(
            academic_year=academic_year,
            teacher=profile,
        )
        .select_related("subject", "class_group", "subject__department")
        .order_by("class_group__name", "subject__name")
    )

    cg_ids = list({a.class_group_id for a in assignments})
    sub_ids = list({a.subject_id for a in assignments})

    enrolled_by_class = {
        row["class_group_id"]: row["cnt"]
        for row in Student.objects.filter(
            class_group_id__in=cg_ids,
            status=Student.EnrollmentStatus.ENROLLED,
        )
        .values("class_group_id")
        .annotate(cnt=Count("id"))
    } if cg_ids else {}

    lessons_by_pair = {
        (row["class_group_id"], row["subject_id"]): row["cnt"]
        for row in LessonAttendance.objects.filter(
            academic_year=academic_year,
            teacher=profile,
        )
        .values("class_group_id", "subject_id")
        .annotate(cnt=Count("id"))
    }

    assess_qs = Assessment.objects.filter(
        academic_year=academic_year,
        class_group_id__in=cg_ids,
        subject_id__in=sub_ids,
    ).select_related("examination")
    if active_term:
        assess_qs = assess_qs.filter(Q(academic_term=active_term) | Q(academic_term__isnull=True))

    assessments_by_pair: Dict[Tuple[Any, Any], Assessment] = {}
    for ass in assess_qs:
        key = (ass.class_group_id, ass.subject_id)
        if key not in assessments_by_pair or ass.academic_term_id == (
            active_term.pk if active_term else None
        ):
            assessments_by_pair[key] = ass

    assess_ids = [a.pk for a in assessments_by_pair.values()]
    cw_counts = {
        row["assessment_id"]: row["cnt"]
        for row in ClassWork.objects.filter(assessment_id__in=assess_ids)
        .values("assessment_id")
        .annotate(cnt=Count("id"))
    } if assess_ids else {}
    cw_mark_counts = {
        row["classwork__assessment_id"]: row["cnt"]
        for row in ClassWorkMark.objects.filter(classwork__assessment_id__in=assess_ids)
        .values("classwork__assessment_id")
        .annotate(cnt=Count("id"))
    } if assess_ids else {}
    exam_mark_counts = {
        row["examination__assessment_id"]: row["cnt"]
        for row in ExamMark.objects.filter(examination__assessment_id__in=assess_ids)
        .values("examination__assessment_id")
        .annotate(cnt=Count("id"))
    } if assess_ids else {}

    changes = register_changes(academic_year) if assignments else {}
    assignment_cards: List[Dict[str, Any]] = []
    for tc in assignments:
        enrolled = (
            enrolled_by_class.get(tc.class_group_id, 0)
            + changes[(tc.class_group_id, tc.subject_id)]
        )
        ass = assessments_by_pair.get((tc.class_group_id, tc.subject_id))
        exercises_count = cw_counts.get(ass.pk, 0) if ass else 0
        cw_marks = cw_mark_counts.get(ass.pk, 0) if ass else 0
        exam_marks = exam_mark_counts.get(ass.pk, 0) if ass else 0
        marks_expected = enrolled * (exercises_count + 1) if enrolled > 0 else 0
        marks_entered = cw_marks + exam_marks
        completion_pct = (
            min(100, round((marks_entered / marks_expected) * 100))
            if marks_expected > 0
            else 0
        )
        assignment_cards.append(
            {
                "classification": tc,
                "assessment": ass,
                "enrolled_count": enrolled,
                "lessons_logged": lessons_by_pair.get(
                    (tc.class_group_id, tc.subject_id), 0
                ),
                "sba_exercises_count": exercises_count,
                "cw_marks_entered": cw_marks,
                "exam_marks_entered": exam_marks,
                "marks_entered": marks_entered,
                "marks_expected": marks_expected,
                "mark_completion_pct": completion_pct,
            }
        )

    reminders = list(
        AssessmentReminder.objects.filter(
            academic_year=academic_year,
            teacher=profile,
        )
        .select_related("class_group", "subject", "created_by")
        .order_by("is_completed", "due_date", "-created_at")
    )
    active_reminders = [r for r in reminders if not r.is_completed]
    completed_reminders = [r for r in reminders if r.is_completed][:8]
    overdue_reminders_count = sum(1 for r in active_reminders if r.is_overdue)

    att_counts = {"Present": 0, "Late": 0, "Absent": 0, "OfficialDuty": 0, "total": 0}
    for row in (
        TeacherAttendance.objects.filter(
            academic_year=academic_year,
            teacher=profile,
            schedule__isnull=True,
        )
        .values("status")
        .annotate(cnt=Count("id"))
    ):
        att_counts[row["status"]] = row["cnt"]
        att_counts["total"] += row["cnt"]

    p_start = period_info["start_date"]
    p_end = period_info["end_date"]

    p_lessons_qs = LessonAttendance.objects.filter(
        academic_year=academic_year,
        teacher=profile,
        date__range=(p_start, p_end),
    )
    p_lesson_records_agg = LessonAttendanceRecord.objects.filter(
        attendance__academic_year=academic_year,
        attendance__teacher=profile,
        attendance__date__range=(p_start, p_end),
    ).aggregate(
        total=Count("id"),
        present=Count("id", filter=Q(status=LessonAttendanceRecord.Status.PRESENT)),
        absent=Count("id", filter=Q(status=LessonAttendanceRecord.Status.ABSENT)),
        late=Count("id", filter=Q(status=LessonAttendanceRecord.Status.LATE)),
        excused=Count("id", filter=Q(status=LessonAttendanceRecord.Status.EXCUSED)),
    )
    p_tot = p_lesson_records_agg["total"] or 0
    p_att = (p_lesson_records_agg["present"] or 0) + (p_lesson_records_agg["late"] or 0)
    p_rate = round((p_att / p_tot) * 100.0, 1) if p_tot > 0 else None

    p_my_att = {"Present": 0, "Late": 0, "Absent": 0, "OfficialDuty": 0, "total": 0}
    for row in (
        TeacherAttendance.objects.filter(
            academic_year=academic_year,
            teacher=profile,
            schedule__isnull=True,
            date__range=(p_start, p_end),
        )
        .values("status")
        .annotate(cnt=Count("id"))
    ):
        p_my_att[row["status"]] = row["cnt"]
        p_my_att["total"] += row["cnt"]

    p_sessions_by_pair = {
        (row["class_group_id"], row["subject_id"]): row["cnt"]
        for row in p_lessons_qs.values("class_group_id", "subject_id").annotate(
            cnt=Count("id")
        )
    }
    p_rates_by_pair = {
        (row["attendance__class_group_id"], row["attendance__subject_id"]): row
        for row in LessonAttendanceRecord.objects.filter(
            attendance__academic_year=academic_year,
            attendance__teacher=profile,
            attendance__date__range=(p_start, p_end),
        )
        .values("attendance__class_group_id", "attendance__subject_id")
        .annotate(
            total=Count("id"),
            attended=Count(
                "id",
                filter=Q(
                    status__in=[
                        LessonAttendanceRecord.Status.PRESENT,
                        LessonAttendanceRecord.Status.LATE,
                    ]
                ),
            ),
            absent=Count("id", filter=Q(status=LessonAttendanceRecord.Status.ABSENT)),
        )
    }
    latest_topic_by_pair: Dict[Tuple[Any, Any], str] = {}
    for sess in p_lessons_qs.order_by("-date", "-created_at").only(
        "class_group_id", "subject_id", "topic_taught"
    ):
        pair = (sess.class_group_id, sess.subject_id)
        if pair not in latest_topic_by_pair and sess.topic_taught:
            latest_topic_by_pair[pair] = sess.topic_taught

    per_class_breakdown: List[Dict[str, Any]] = []
    for card in assignment_cards:
        tc = card["classification"]
        pair = (tc.class_group_id, tc.subject_id)
        pr = p_rates_by_pair.get(pair, {})
        pr_tot = pr.get("total", 0)
        pr_att = pr.get("attended", 0)
        per_class_breakdown.append(
            {
                "class_group": tc.class_group,
                "subject": tc.subject,
                "lessons_logged": p_sessions_by_pair.get(pair, 0),
                "attendance_rate": (
                    round((pr_att / pr_tot) * 100.0, 1) if pr_tot > 0 else None
                ),
                "absent_count": pr.get("absent", 0),
                "latest_topic": latest_topic_by_pair.get(pair, ""),
                "sba_exercises_count": card["sba_exercises_count"],
                "mark_completion_pct": card["mark_completion_pct"],
            }
        )

    period_report = {
        **period_info,
        "lessons_logged": p_lessons_qs.count(),
        "lesson_attendance_rate": p_rate,
        "present_count": p_lesson_records_agg["present"] or 0,
        "absent_count": p_lesson_records_agg["absent"] or 0,
        "late_count": p_lesson_records_agg["late"] or 0,
        "excused_count": p_lesson_records_agg["excused"] or 0,
        "total_student_marks": p_tot,
        "my_attendance_counts": p_my_att,
        "per_class_breakdown": per_class_breakdown,
    }

    return {
        "assignment_cards": assignment_cards,
        "active_reminders": active_reminders,
        "completed_reminders": completed_reminders,
        "overdue_reminders_count": overdue_reminders_count,
        "my_attendance_counts": att_counts,
        "period_report": period_report,
    }


def get_student_terminal_report_card(
    *,
    student: Student,
    academic_year: AcademicYear,
    academic_term: Optional[AcademicTerm] = None,
) -> Dict[str, Any]:
    """Compile a student's terminal subject totals and attendance summary."""
    _require_academic_features_enabled()
    totals_qs = TotalAssessment.objects.filter(
        student=student,
        assessment__academic_year=academic_year,
    ).select_related(
        "assessment__subject",
        "assessment__class_group",
        "assessment__teacher__user",
        "assessment__academic_term",
    )
    if academic_term is not None:
        totals_qs = totals_qs.filter(
            assessment__academic_term=academic_term
        )

    # Subjects taken with another class, whose position is among that class.
    elsewhere = dict(
        StudentSubjectChoice.objects.filter(
            student=student,
            academic_year=academic_year,
            class_group__isnull=False,
        ).values_list("subject_id", "class_group_id")
    )
    subjects_rows = []
    # The class each result was earned in, which may not be the current class.
    result_class = student.class_group
    counted_scores: List[Decimal] = []
    for total in totals_qs.order_by("assessment__subject__name"):
        if not total.is_excused:
            counted_scores.append(total.total_score)
        result_class = total.assessment.class_group
        subjects_rows.append(
            {
                "subject": total.assessment.subject,
                "taken_with": (
                    total.assessment.class_group
                    if elsewhere.get(total.assessment.subject_id)
                    == total.assessment.class_group_id
                    else None
                ),
                "scaled_classwork": total.scaled_classwork_score,
                "scaled_exam": total.scaled_exam_score,
                "total_score": total.total_score,
                "grade": total.grade,
                "remarks": total.remarks,
                "position": total.position,
                "is_excused": total.is_excused,
                "is_exam_absent": total.is_exam_absent,
                "is_provisional": total.assessment.is_provisional,
                "teacher": total.assessment.teacher,
            }
        )

    attendance_qs = ClassAttendanceRecord.objects.filter(
        student=student,
        attendance__academic_year=academic_year,
    )
    if academic_term is not None:
        attendance_qs = attendance_qs.filter(
            attendance__academic_term=academic_term
        )
    attendance_total = attendance_qs.count()
    attendance_present = attendance_qs.filter(
        status__in=(
            ClassAttendanceRecord.Status.PRESENT,
            ClassAttendanceRecord.Status.LATE,
        )
    ).count()

    average_score = (
        (sum(counted_scores, Decimal("0.00")) / Decimal(len(counted_scores))).quantize(
            TWOPLACES,
            rounding=ROUND_HALF_UP,
        )
        if counted_scores
        else Decimal("0.00")
    )
    level = result_class.school_level if result_class else ""
    grades_shown = {row["grade"] for row in subjects_rows if row["grade"]}
    # An older JHS card may still show A1 to F9, which this key does not explain.
    explain_grades = (
        level == SchoolLevel.JHS
        and grades_shown
        and grades_shown <= {band[0] for band in JHS_BANDS}
    )
    return {
        "student": student,
        "academic_year": academic_year,
        "academic_term": academic_term,
        "subjects": subjects_rows,
        "show_grades": bool(grades_shown),
        "grade_key": jhs_grade_key() if explain_grades else [],
        "show_position": (
            level != SchoolLevel.JHS
            or SchoolConfiguration.get_solo().show_jhs_class_position
        ),
        "is_provisional": any(row["is_provisional"] for row in subjects_rows),
        "subject_count": len(subjects_rows),
        "subjects_assessed": len(counted_scores),
        "average_score": average_score,
        "attendance_present": attendance_present,
        "attendance_total": attendance_total,
    }


def get_class_terminal_broadsheet(
    *,
    class_group: ClassGroup,
    academic_year: AcademicYear,
    academic_term: Optional[AcademicTerm] = None,
) -> Dict[str, Any]:
    """Compile a ranked subject-by-student terminal assessment matrix."""
    _require_academic_features_enabled()
    students = list(
        Student.objects.filter(
            class_group=class_group,
            status=Student.EnrollmentStatus.ENROLLED,
        ).order_by("full_name")
    )
    totals_qs = TotalAssessment.objects.filter(
        class_work_q(class_group, academic_year, "assessment"),
        assessment__academic_year=academic_year,
        student__in=students,
    ).select_related("assessment__subject", "student")
    if academic_term is not None:
        totals_qs = totals_qs.filter(
            assessment__academic_term=academic_term
        )

    subjects_map: Dict[Any, Subject] = {}
    score_matrix: Dict[Any, Dict[Any, TotalAssessment]] = defaultdict(dict)
    provisional_ids = set()
    for total in totals_qs:
        if total.assessment.is_provisional:
            provisional_ids.add(total.assessment.subject_id)
        subjects_map[total.assessment.subject_id] = total.assessment.subject
        score_matrix[total.student_id][total.assessment.subject_id] = total

    subjects = sorted(
        subjects_map.values(),
        key=lambda subject: subject.display_label,
    )
    rows = []
    for student in students:
        student_scores = score_matrix.get(student.pk, {})
        cells = [student_scores.get(subject.pk) for subject in subjects]
        recorded = [
            cell.total_score
            for cell in cells
            if cell is not None and not cell.is_excused
        ]
        average = (
            (sum(recorded, Decimal("0.00")) / Decimal(len(recorded))).quantize(
                TWOPLACES,
                rounding=ROUND_HALF_UP,
            )
            if recorded
            else Decimal("0.00")
        )
        rows.append(
            {
                "student": student,
                "cells": cells,
                "subjects_assessed": len(recorded),
                "average_score": average,
            }
        )

    rows.sort(
        key=lambda row: (
            -row["average_score"],
            row["student"].full_name,
        )
    )
    current_rank = 0
    last_average: Optional[Decimal] = None
    for index, row in enumerate(rows, start=1):
        if row["subjects_assessed"] == 0:
            row["rank"] = None
            continue
        if last_average is None or row["average_score"] < last_average:
            current_rank = index
            last_average = row["average_score"]
        row["rank"] = current_rank

    return {
        "class_group": class_group,
        "academic_year": academic_year,
        "academic_term": academic_term,
        "subjects": subjects,
        "provisional_subjects": [s for s in subjects if s.pk in provisional_ids],
        "rows": rows,
    }

