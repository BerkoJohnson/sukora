"""Mobile API endpoints for academic timetables and assessment workflows."""
from __future__ import annotations

import uuid
from datetime import datetime

from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from core.api.base import (
    APIError,
    Conflict,
    Forbidden,
    NotFound,
    api_endpoint,
    idempotent,
    parse_json,
    success,
)
from core.models import (
    AcademicTerm,
    AcademicYear,
    Assessment,
    ClassGroup,
    ClassWork,
    Examination,
    DisciplinaryCode,
    Period,
    Schedule,
    StaffRole,
    Student,
    Subject,
    TeacherClassification,
    TimeTable,
    TotalAssessment,
)
from core.permissions import (
    TIMETABLE_MANAGEMENT_ROLES,
    can_access_class_group,
    filter_queryset_by_student_campus,
    get_campus_scope,
    get_user_profile,
    is_academic_head_or_admin,
    is_form_master_for_class,
    can_lock_subject_assessment,
)
from core.services.teacher_conduct import submit_teacher_incident
from core.services.mark_approval import approve_marks, return_marks
from core.services.teaching_learning import (
    get_class_attendance_sheet,
    get_lesson_attendance_sheet,
    record_daily_class_attendance,
    record_lesson_attendance,
    record_classwork_marks,
    record_exam_marks,
)
from core.teacher_views import (
    _can_teach_or_oversee,
    _resolve_active_year_and_term,
    _validate_operational_window,
)


ACADEMIC_READER_ROLES = (
    StaffRole.ADMIN,
    StaffRole.ACADEMIC_HEAD,
    StaffRole.HOD,
    StaffRole.FORM_MASTER,
    StaffRole.TEACHER,
)

# Column sizes shared by the class and lesson attendance models.
ATTENDANCE_TEXT_LIMIT = 200


def _profile(user):
    profile = get_user_profile(user)
    if profile is None:
        raise Forbidden("No staff profile is associated with this account.")
    return profile


def _uuid(value, field_name):
    try:
        return uuid.UUID(str(value or "").strip())
    except (TypeError, ValueError):
        raise APIError(
            "validation_error",
            f"{field_name} must be a valid UUID.",
            fields={field_name: ["Must be a valid UUID."]},
        )


def _date(value):
    if not value:
        return timezone.localdate()
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except ValueError:
        raise APIError(
            "validation_error",
            "Date must use YYYY-MM-DD format.",
            fields={"date": ["Use YYYY-MM-DD format."]},
        )


def _attendance_text(value, field_name):
    text = str(value or "").strip()
    if len(text) > ATTENDANCE_TEXT_LIMIT:
        raise APIError(
            "validation_error",
            f"{field_name} is too long.",
            fields={field_name: [f"Use at most {ATTENDANCE_TEXT_LIMIT} characters."]},
        )
    return text


def _student_map(payload, field_name):
    """Read an object keyed by student ID, with the IDs normalized."""
    raw = payload.get(field_name)
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise APIError(
            "validation_error",
            f"{field_name} must be an object.",
            fields={field_name: ["Expected an object map."]},
        )
    values = {}
    for key, value in raw.items():
        try:
            key = str(uuid.UUID(str(key).strip()))
        except ValueError:
            pass  # Reported below as an unknown student.
        values[key] = value
    return values


def _register_entries(payload, sheet):
    """Return the submitted statuses and remarks for a complete register.

    The attendance services mark every omitted student Present, so an incomplete
    save is refused instead of silently changing those records. Students out on an
    exeat, in the sick bay, or at an official activity may be omitted.
    """
    entries = _student_map(payload, "entries")
    remarks = _student_map(payload, "remarks")
    enrolled = {str(row["student"].pk) for row in sheet["rows"]}
    required = {
        str(row["student"].pk) for row in sheet["rows"] if not row["has_exception"]
    }
    errors = {}
    for field_name, values in (("entries", entries), ("remarks", remarks)):
        unknown = sorted(set(values) - enrolled)
        if unknown:
            errors.setdefault(field_name, []).append(
                f"Not enrolled in this class: {', '.join(unknown)}."
            )
    missing = sorted(required - set(entries))
    if missing:
        errors.setdefault("entries", []).append(
            f"Add a status for every student. Missing: {', '.join(missing)}."
        )
    if errors:
        raise APIError(
            "validation_error", "The register is incomplete or invalid.", fields=errors
        )
    return (
        {key: str(value) for key, value in entries.items()},
        {key: _attendance_text(value, "remarks") for key, value in remarks.items()},
    )


@api_endpoint(
    ["GET"],
    roles=ACADEMIC_READER_ROLES,
    features=("academic_features",),
)
def my_timetable(request):
    profile = _profile(request.api_user)
    year = AcademicYear.objects.filter(is_current=True).first()
    if year is None:
        return success(request, {"academic_year": None, "slots": []})
    timetable = (
        TimeTable.objects.filter(academic_year=year)
        .order_by("-created_at")
        .first()
    )
    if timetable is None:
        return success(request, {"academic_year": year.name, "slots": []})

    qs = Schedule.objects.filter(timetable=timetable).select_related(
        "class_group",
        "period__timeslot",
        "subject",
        "teacher__user",
    ).order_by(
        Case(
            *(
                When(period__day=day, then=Value(position))
                for day, position in Period.DAY_ORDER.items()
            ),
            output_field=IntegerField(),
        ),
        "period__timeslot__order",
        "class_group__name",
    )

    class_group_id = str(request.GET.get("class_group_id") or "").strip()
    if class_group_id:
        qs = qs.filter(class_group_id=_uuid(class_group_id, "class_group_id"))
    elif not (
        request.api_user.is_superuser
        or is_academic_head_or_admin(request.api_user)
    ):
        qs = qs.filter(teacher=profile)
    campus = get_campus_scope(request.api_user)
    if campus is not None:
        # The caller's own lessons and managed classes stay visible on any campus.
        qs = qs.filter(
            Q(class_group__campus_id=campus.pk)
            | Q(teacher=profile)
            | Q(class_group__form_master=profile)
        )

    slots = []
    for slot in qs:
        slots.append(
            {
                "id": str(slot.pk),
                "day": slot.period.get_day_display(),
                "start_time": slot.period.timeslot.start.strftime("%H:%M"),
                "end_time": slot.period.timeslot.end.strftime("%H:%M"),
                "class_group": {
                    "id": str(slot.class_group_id),
                    "name": slot.class_group.name,
                },
                "subject": (
                    {
                        "id": str(slot.subject_id),
                        "name": slot.subject.display_label,
                    }
                    if slot.subject_id
                    else None
                ),
                "teacher_name": str(slot.teacher) if slot.teacher_id else "",
                "reserved_label": slot.reserved_label or "",
            }
        )
    return success(request, {"academic_year": year.name, "slots": slots})


@api_endpoint(
    ["GET", "POST"],
    roles=(StaffRole.ADMIN, StaffRole.ACADEMIC_HEAD, StaffRole.FORM_MASTER, StaffRole.TEACHER),
    features=("academic_features",),
)
@idempotent
def class_attendance(request, class_group_id):
    _profile(request.api_user)
    cg = ClassGroup.objects.filter(pk=_uuid(class_group_id, "class_group_id")).first()
    if cg is None:
        raise NotFound("Class group not found.")
    year = AcademicYear.objects.filter(is_current=True).first()
    if year is None:
        raise Conflict("Configure an active Academic Year before recording attendance.")
    if not can_access_class_group(request.api_user, cg, academic_year=year):
        raise NotFound("Class group not found.")
    is_form_master = request.api_user.is_superuser or is_form_master_for_class(
        request.api_user, cg, academic_year=year
    )
    if not (is_form_master or is_academic_head_or_admin(request.api_user)):
        raise Forbidden("You do not have permission to view this class register.")

    if request.method == "GET":
        target_date = _date(request.GET.get("date"))
        sheet = get_class_attendance_sheet(
            academic_year=year, class_group=cg, target_date=target_date
        )
        return success(
            request,
            {
                "class_group": {"id": str(cg.pk), "name": cg.name},
                "date": target_date.isoformat(),
                "is_marked": sheet["is_marked"],
                "summary": {
                    "total": sheet["students_count"],
                    "present": sheet["present_count"],
                    "absent": sheet["absent_count"],
                    "late": sheet["late_count"],
                    "excused": sheet["excused_count"],
                    "on_exeat": sheet["exeat_count"],
                    "infirmary": sheet["infirmary_count"],
                },
                "rows": [
                    {
                        "student_id": str(row["student"].pk),
                        "full_name": row["student"].full_name,
                        "admission_no": row["student"].admission_no,
                        "status": row["status"],
                        "remarks": row["remarks"],
                        "locked": row["has_exception"],
                    }
                    for row in sheet["rows"]
                ],
            },
        )

    if not is_form_master:
        raise Forbidden(
            f"Only the assigned {cg.form_master_label} may mark this class register."
        )
    payload = parse_json(request)
    target_date = _date(payload.get("date"))
    _, term = _resolve_active_year_and_term(request, class_group=cg)
    term = _validate_operational_window(year, term, attendance_date=target_date)
    sheet = get_class_attendance_sheet(
        academic_year=year, class_group=cg, target_date=target_date
    )
    statuses, remarks = _register_entries(payload, sheet)
    saved = sheet["session"]
    session = record_daily_class_attendance(
        academic_year=year,
        academic_term=term,
        class_group=cg,
        actor=request.api_user,
        status_by_student_id=statuses,
        remarks_by_student_id=remarks,
        attendance_date=target_date,
        notes=(
            _attendance_text(payload["notes"], "notes")
            if "notes" in payload
            else (saved.notes if saved else "")
        ),
    )
    return success(
        request,
        {"session_id": str(session.pk), "date": target_date.isoformat()},
    )


@api_endpoint(
    ["GET", "POST"],
    roles=ACADEMIC_READER_ROLES,
    features=("academic_features",),
)
@idempotent
def lesson_attendance(request, class_group_id, subject_id):
    profile = _profile(request.api_user)
    cg = ClassGroup.objects.filter(pk=_uuid(class_group_id, "class_group_id")).first()
    subject = Subject.objects.filter(pk=_uuid(subject_id, "subject_id")).first()
    if cg is None or subject is None:
        raise NotFound("Class group or subject not found.")
    year = AcademicYear.objects.filter(is_current=True).first()
    if year is None:
        raise Conflict("Configure an active Academic Year before recording lessons.")
    if not can_access_class_group(request.api_user, cg, academic_year=year):
        raise NotFound("Class group or subject not found.")
    is_assigned_teacher = _can_teach_or_oversee(
        request.api_user, profile, cg, subject, academic_year=year
    )
    if not (
        is_assigned_teacher
        or is_form_master_for_class(request.api_user, cg, academic_year=year)
        or can_lock_subject_assessment(request.api_user, subject)
    ):
        raise Forbidden("You do not have permission to view this lesson register.")

    if request.method == "GET":
        target_date = _date(request.GET.get("date"))
        teacher = profile
        if not is_assigned_teacher:
            # Leadership and Form Masters read the assigned teacher's register.
            assignment = (
                TeacherClassification.objects.filter(
                    academic_year=year, class_group=cg, subject=subject
                )
                .select_related("teacher")
                .first()
            )
            teacher = assignment.teacher if assignment else None
        sheet = get_lesson_attendance_sheet(
            academic_year=year,
            class_group=cg,
            subject=subject,
            teacher=teacher,
            target_date=target_date,
        )
        return success(
            request,
            {
                "class_group": cg.name,
                "subject": subject.display_label,
                "date": target_date.isoformat(),
                "is_marked": sheet["is_marked"],
                "rows": [
                    {
                        "student_id": str(row["student"].pk),
                        "full_name": row["student"].full_name,
                        "status": row["status"],
                        "remarks": row["remarks"],
                        "locked": row["has_exception"],
                    }
                    for row in sheet["rows"]
                ],
            },
        )

    if not is_assigned_teacher:
        raise Forbidden("Only the assigned teacher may mark this lesson register.")
    payload = parse_json(request)
    target_date = _date(payload.get("date"))
    _, term = _resolve_active_year_and_term(request, class_group=cg)
    term = _validate_operational_window(year, term, attendance_date=target_date)
    sheet = get_lesson_attendance_sheet(
        academic_year=year,
        class_group=cg,
        subject=subject,
        teacher=profile,
        target_date=target_date,
    )
    statuses, remarks = _register_entries(payload, sheet)
    # Save to the register the GET shows, keeping details only the web form sets.
    saved = sheet["session"]
    lesson = record_lesson_attendance(
        academic_year=year,
        academic_term=term,
        class_group=cg,
        subject=subject,
        teacher=profile,
        status_by_student_id=statuses,
        remarks_by_student_id=remarks,
        attendance_date=target_date,
        period=saved.period if saved else None,
        schedule=saved.schedule if saved else None,
        topic_taught=(
            _attendance_text(payload["topic"], "topic")
            if "topic" in payload
            else (saved.topic_taught if saved else "")
        ),
        remarks=saved.remarks if saved else "",
    )
    return success(
        request,
        {"lesson_attendance_id": str(lesson.pk), "date": target_date.isoformat()},
    )


@api_endpoint(
    ["GET", "POST"],
    roles=ACADEMIC_READER_ROLES,
    features=("academic_features",),
)
def subject_assessment_summary(request, class_group_id, subject_id):
    profile = _profile(request.api_user)
    cg = ClassGroup.objects.filter(pk=_uuid(class_group_id, "class_group_id")).first()
    subject = Subject.objects.select_related("department").filter(
        pk=_uuid(subject_id, "subject_id")
    ).first()
    if cg is None or subject is None:
        raise NotFound("Class group or subject not found.")
    year = AcademicYear.objects.filter(is_current=True).first()
    if year is None:
        raise Conflict("Configure an active Academic Year first.")
    if not can_access_class_group(request.api_user, cg, academic_year=year):
        raise NotFound("Class group or subject not found.")
    term = AcademicTerm.objects.filter(
        academic_year=year,
        is_current=True,
    ).first()

    is_teacher = TeacherClassification.objects.filter(
        academic_year=year,
        teacher=profile,
        class_group=cg,
        subject=subject,
    ).exists()
    is_leadership = is_academic_head_or_admin(request.api_user)
    can_lock = bool(
        request.api_user.is_superuser
        or is_academic_head_or_admin(request.api_user)
        or can_lock_subject_assessment(request.api_user, subject)
    )
    is_form_master = is_form_master_for_class(
        request.api_user,
        cg,
        academic_year=year,
    )
    if not (is_teacher or is_leadership or is_form_master or request.api_user.is_superuser):
        raise Forbidden("You do not have permission to view this gradebook.")

    assessment = Assessment.objects.filter(
        academic_year=year,
        academic_term=term,
        class_group=cg,
        subject=subject,
    ).first()
    if request.method == "POST":
        payload = parse_json(request)
        if not is_teacher and not is_leadership and not is_form_master and not request.api_user.is_superuser:
            raise Forbidden("You do not have permission to modify this gradebook.")
        if not is_leadership and not request.api_user.is_superuser and not is_teacher:
            raise Forbidden("Only assigned teachers may enter marks.")
        if "is_locked" in payload:
            if not can_lock:
                raise Forbidden("Only HOD, Academic Head, or Admin may lock gradebooks.")
            if assessment is None:
                raise NotFound("No assessment gradebook exists for this term.")
            if not isinstance(payload.get("is_locked"), bool):
                raise APIError(
                    "validation_error",
                    "is_locked must be boolean.",
                    fields={"is_locked": ["Provide true or false."]},
                )
            if payload["is_locked"]:
                assessment = approve_marks(assessment, request.api_user)
            else:
                assessment = return_marks(
                    assessment, request.api_user, str(payload.get("reason") or "")
                )
            return success(
                request,
                {
                    "id": str(assessment.pk),
                    "is_locked": assessment.is_locked,
                    "approval_state": assessment.approval_state,
                },
            )
        if assessment is None:
            raise NotFound("No assessment gradebook exists for this term.")
        marks = payload.get("marks") or {}
        if not isinstance(marks, dict):
            raise APIError(
                "validation_error",
                "marks must be an object.",
                fields={"marks": ["Expected an object map."]},
            )
        component = str(payload.get("component") or "").strip().lower()
        if component == "classwork":
            exercise_id = payload.get("classwork_id")
            exercise = (
                ClassWork.objects.filter(
                    pk=_uuid(exercise_id, "classwork_id"),
                    assessment=assessment,
                ).first()
                if exercise_id
                else None
            )
            if exercise is None:
                raise NotFound("Classwork exercise not found.")
            record_classwork_marks(exercise, marks, actor=request.api_user)
        elif component == "exam":
            examination = getattr(assessment, "examination", None)
            if examination is None:
                raise NotFound("Terminal examination not found.")
            record_exam_marks(examination, marks, actor=request.api_user)
        else:
            raise APIError(
                "validation_error",
                "component must be classwork or exam.",
                fields={"component": ["Use classwork or exam."]},
            )
        return success(
            request,
            {
                "assessment_id": str(assessment.pk),
                "component": component,
                "saved": len(marks),
            },
        )

    totals = (
        TotalAssessment.objects.filter(assessment=assessment)
        .select_related("student")
        .order_by("-total_score", "student__full_name")
        if assessment is not None
        else TotalAssessment.objects.none()
    )
    return success(
        request,
        {
            "assessment_id": str(assessment.pk) if assessment else None,
            "is_locked": bool(assessment and assessment.is_locked),
            "approval_state": assessment.approval_state if assessment else "open",
            "return_reason": assessment.return_reason if assessment else "",
            "results": [
                {
                    "student_id": str(row.student_id),
                    "student_name": row.student.full_name,
                    "admission_no": row.student.admission_no,
                    "scaled_classwork": str(row.scaled_classwork_score),
                    "scaled_exam": str(row.scaled_exam_score),
                    "total_score": str(row.total_score),
                    "grade": row.grade,
                    "remarks": row.remarks,
                    "position": row.position,
                    "exam_status": row.exam_status,
                }
                for row in totals
            ],
        },
    )


@api_endpoint(
    ["POST"],
    roles=(StaffRole.TEACHER, StaffRole.FORM_MASTER),
    features=("academic_features", "student_welfare"),
)
@idempotent
def submit_incident_referral(request):
    payload = parse_json(request)
    description = str(payload.get("description") or "").strip()
    if not description:
        raise APIError(
            "validation_error",
            "description is required.",
            fields={"description": ["This field is required."]},
        )
    try:
        student_id = uuid.UUID(str(payload.get("student_id") or "").strip())
    except (TypeError, ValueError):
        raise APIError(
            "validation_error",
            "student_id must be a valid UUID.",
            fields={"student_id": ["Provide a valid student UUID."]},
        )
    code_id = payload.get("code_id") or payload.get("offense_code_id")
    try:
        code_uuid = uuid.UUID(str(code_id or "").strip())
    except (TypeError, ValueError):
        raise APIError(
            "validation_error",
            "code_id must be a valid UUID.",
            fields={"code_id": ["Provide a valid conduct code UUID."]},
        )
    student = filter_queryset_by_student_campus(
        request.api_user, Student.objects.filter(pk=student_id)
    ).first()
    code = DisciplinaryCode.objects.filter(pk=code_uuid, is_active=True).first()
    if student is None:
        raise NotFound("Student not found.")
    if code is None:
        raise NotFound("Conduct code not found.")
    # api_endpoint reports a refusal as 403 and invalid details as 400.
    report = submit_teacher_incident(
        actor=request.api_user,
        student=student,
        code=code,
        description=description,
        immediate_action=str(payload.get("immediate_action") or "").strip(),
    )
    return success(
        request,
        {
            "id": str(report.pk),
            "status": report.status,
            "student_id": str(report.student_id),
            "offense": report.offense,
        },
        status=201,
    )
