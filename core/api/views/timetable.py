"""Mobile API parity for timetable management and printable timetable data."""
from __future__ import annotations

from datetime import datetime
from io import BytesIO

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import HttpResponse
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
    AcademicYear,
    ClassGroup,
    Period,
    Schedule,
    Subject,
    TimeSlot,
    TimeTable,
    TimetableGenerationReport,
    UserProfile,
)
from core.permissions import (
    TIMETABLE_MANAGEMENT_ROLES,
    can_manage_timetable,
    filter_queryset_by_campus,
    get_campus_scope,
    is_hod_user,
)
from core.services.teaching_learning import filter_teachers_by_campus
from core.services.timetable import (
    build_classroom_timetable_matrix,
    build_teacher_timetable_matrix,
    configure_yearly_bell_schedule,
    notify_assigned_teachers_for_year,
    update_timetable_slot,
)
from schoolsystem.cache import get_active_schema_name


def _selected_year(request):
    raw = (request.GET.get("year") or request.POST.get("year") or "").strip()
    if raw:
        try:
            year = AcademicYear.objects.filter(pk=raw).first()
        except (TypeError, ValueError):
            year = None
        if year:
            return year
    return AcademicYear.objects.filter(is_current=True).first() or AcademicYear.objects.order_by("-start_date").first()


def _timetable(request):
    year = _selected_year(request)
    if year is None:
        raise Conflict("Configure an academic year before using timetables.")
    timetable, created = TimeTable.objects.get_or_create(academic_year=year)
    if created or not timetable.timeslots.exists():
        configure_yearly_bell_schedule(timetable)
    return year, timetable


def _campus_classes(request):
    return filter_queryset_by_campus(request.api_user, ClassGroup.objects.all())


def _campus_teachers(request, year):
    return filter_teachers_by_campus(
        UserProfile.objects.all(), get_campus_scope(request.api_user), year
    )


def _matrix_payload(matrix):
    rows = []
    for row in matrix.get("rows", []):
        entries = []
        for cell in row.get("cells", []):
            if isinstance(cell, dict):
                entries.append(cell)
            elif cell:
                entries.append({"label": str(cell)})
            else:
                entries.append(None)
        rows.append({"day": row.get("day"), "cells": entries})
    return {
        "timeslots": [
            {
                "id": str(slot.pk),
                "label": slot.label,
                "start": slot.start.strftime("%H:%M"),
                "end": slot.end.strftime("%H:%M"),
                "type": slot.type,
            }
            for slot in matrix.get("timeslots", [])
        ],
        "rows": rows,
    }


@api_endpoint(["GET"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
def timetable_dashboard(request):
    year, timetable = _timetable(request)
    latest = TimetableGenerationReport.objects.filter(academic_year=year).first()
    return success(
        request,
        {
            "academic_year": {"id": str(year.pk), "name": year.name, "is_current": year.is_current},
            "timetable": {
                "id": str(timetable.pk),
                "status": timetable.status,
                "title": timetable.title,
                "subtitle": timetable.subtitle,
                "planned_generation_date": timetable.planned_generation_date.isoformat() if timetable.planned_generation_date else None,
            },
            "class_count": _campus_classes(request).count(),
            "generation_report": (
                {
                    "id": str(latest.pk),
                    "status": latest.status,
                    "fitness_score": latest.fitness_score,
                    "critical_conflicts": latest.critical_conflicts,
                    "completed_at": latest.completed_at.isoformat() if latest.completed_at else None,
                }
                if latest
                else None
            ),
        },
    )


@api_endpoint(["GET", "PUT", "PATCH"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
@idempotent
def timetable_settings(request):
    year, timetable = _timetable(request)
    if request.method == "GET":
        payload = {
            "id": str(timetable.pk),
            "title": timetable.title,
            "subtitle": timetable.subtitle,
            "footer_note": timetable.footer_note,
            "signatory_label": timetable.signatory_label,
            "lessons_start_time": timetable.lessons_start_time.strftime("%H:%M") if timetable.lessons_start_time else None,
            "lessons_end_time": timetable.lessons_end_time.strftime("%H:%M") if timetable.lessons_end_time else None,
            "period_duration_minutes": timetable.period_duration_minutes,
            "max_weekly_slots_per_subject": timetable.max_weekly_slots_per_subject,
            "planned_generation_date": timetable.planned_generation_date.isoformat() if timetable.planned_generation_date else None,
            "allocation_lead_days": timetable.allocation_lead_days,
            "preference_window_open": timetable.preference_window_open,
            "preference_deadline": timetable.preference_deadline.isoformat() if timetable.preference_deadline else None,
            "breaks_config": timetable.breaks_config,
        }
        return success(request, payload)

    payload = parse_json(request)
    allowed = {
        "title", "subtitle", "footer_note", "signatory_label",
        "lessons_start_time", "lessons_end_time", "period_duration_minutes",
        "max_weekly_slots_per_subject", "planned_generation_date",
        "allocation_lead_days", "preference_window_open", "preference_deadline",
        "include_bookends", "morning_prep_start", "morning_prep_label",
        "closing_duration_minutes", "closing_label", "breaks",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise APIError("validation_error", "Remove unsupported timetable settings.", fields={field: ["Unsupported setting."] for field in sorted(unknown)})
    try:
        for field in ("title", "subtitle", "footer_note", "signatory_label"):
            if field in payload:
                setattr(timetable, field, str(payload[field] or "").strip())
        for field in ("period_duration_minutes", "closing_duration_minutes", "max_weekly_slots_per_subject", "allocation_lead_days"):
            if field in payload:
                setattr(timetable, field, int(payload[field]))
        for field in ("planned_generation_date", "preference_deadline"):
            if field in payload:
                raw = str(payload[field] or "").strip()
                setattr(timetable, field, datetime.strptime(raw, "%Y-%m-%d").date() if raw else None)
        for field in ("preference_window_open", "include_bookends"):
            if field in payload:
                if not isinstance(payload[field], bool):
                    raise APIError("validation_error", f"{field} must be boolean.", fields={field: ["Use true or false."]})
                setattr(timetable, field, payload[field])
        timetable.full_clean()
        timetable.save()
        bell_kwargs = {}
        for key in ("lessons_start_time", "lessons_end_time", "period_duration_minutes", "include_bookends", "morning_prep_start", "morning_prep_label", "closing_duration_minutes", "closing_label", "breaks"):
            if key in payload:
                bell_kwargs["breaks" if key == "breaks" else key] = payload[key]
        if bell_kwargs:
            configure_yearly_bell_schedule(timetable, breaks=payload.get("breaks"), **{k: v for k, v in bell_kwargs.items() if k != "breaks"})
    except (ValidationError, ValueError) as error:
        if hasattr(error, "message_dict"):
            raise APIError("validation_error", "Correct the timetable settings.", fields=error.message_dict)
        raise APIError("validation_error", str(error))
    return success(request, {"id": str(timetable.pk), "academic_year": year.name})


@api_endpoint(["POST"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
@idempotent
def timetable_generate(request):
    year, timetable = _timetable(request)
    if not getattr(settings, "BACKGROUND_JOBS_ENABLED", False):
        raise Conflict("Timetable generation requires background jobs to be enabled.")
    progress_key = f"timetable_gen:{get_active_schema_name()}:{year.pk}"
    cache.set(progress_key, {"state": "queued", "percent": 1, "stage": "Queued for worker execution"}, timeout=3600)
    from core.tasks import generate_timetable_async_task
    generate_timetable_async_task.delay(
        tenant_schema=get_active_schema_name(),
        academic_year_id=str(year.pk),
        triggered_by_id=request.api_user.pk,
    )
    return success(request, {"academic_year": str(year.pk), "state": "queued"}, status=202)


@api_endpoint(["GET"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
def timetable_generation_status(request):
    year = _selected_year(request)
    if year is None:
        return success(request, {"state": "idle", "percent": 0, "stage": "No year selected"})
    progress_key = f"timetable_gen:{get_active_schema_name()}:{year.pk}"
    return success(request, cache.get(progress_key) or {"state": "idle", "percent": 0, "stage": "Idle"})


@api_endpoint(["POST"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
@idempotent
def timetable_notify(request):
    year = _selected_year(request)
    if year is None:
        raise Conflict("No academic year selected.")
    outcome = notify_assigned_teachers_for_year(
        academic_year=year,
        actor=request.api_user,
        campus=get_campus_scope(request.api_user),
    )
    return success(request, outcome)


@api_endpoint(["GET", "PATCH"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
@idempotent
def timetable_class_slot(request, class_id, period_id=None):
    year, timetable = _timetable(request)
    class_group = _campus_classes(request).filter(pk=class_id).first()
    if class_group is None:
        raise NotFound("Class group not found.")
    if request.method == "GET":
        matrix = build_classroom_timetable_matrix(timetable, class_group)
        return success(request, {"academic_year": year.name, "class_group": {"id": str(class_group.pk), "name": class_group.name}, "matrix": _matrix_payload(matrix)})
    if period_id is None:
        payload = parse_json(request)
        period_id = payload.get("period_id")
    period = Period.objects.filter(pk=period_id, timetable=timetable).first() if period_id else None
    payload = parse_json(request)
    clear = bool(payload.get("clear", False))
    subject = None
    teacher = None
    if payload.get("subject_id"):
        subject = Subject.objects.filter(pk=payload["subject_id"]).first()
        if subject is None:
            raise NotFound("Subject not found.")
    if payload.get("teacher_id"):
        teacher = _campus_teachers(request, year).filter(pk=payload["teacher_id"], user__is_active=True).first()
        if teacher is None:
            raise NotFound("Teacher not found.")
    outcome = update_timetable_slot(timetable, class_group, period, clear=clear, subject=subject, teacher=teacher)
    if outcome["level"] == "error":
        raise APIError("timetable_slot_error", outcome["message"], status=409)
    return success(request, outcome)


def _pdf_response(title, entity_title, matrix):
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError:
        raise APIError("pdf_unavailable", "PDF generation dependencies are unavailable.", status=503)
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm, topMargin=8 * mm, bottomMargin=8 * mm)
    styles = getSampleStyleSheet()
    story = [Paragraph(title, styles["Title"]), Paragraph(entity_title, styles["Heading2"]), Spacer(1, 4 * mm)]
    timeslots = matrix.get("timeslots", [])
    headers = ["Day"] + [str(slot.label) for slot in timeslots]
    table_rows = [headers]
    for row in matrix.get("rows", []):
        values = [str(row.get("day") or "")]
        for cell in row.get("cells", []):
            if isinstance(cell, dict):
                values.append(str(cell.get("label") or cell.get("subject") or ""))
            else:
                values.append(str(cell or ""))
        table_rows.append(values)
    table = Table(table_rows, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(table)
    document.build(story)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{title.lower().replace(" ", "-")}.pdf"'
    return response


@api_endpoint(["GET"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
def timetable_class_print(request, class_id):
    year, timetable = _timetable(request)
    class_group = _campus_classes(request).filter(pk=class_id).first()
    if class_group is None:
        raise NotFound("Class group not found.")
    matrix = build_classroom_timetable_matrix(timetable, class_group)
    if (request.GET.get("format") or "").strip().lower() == "pdf":
        return _pdf_response("Class Timetable", class_group.name, matrix)
    return success(request, {
        "academic_year": {"id": str(year.pk), "name": year.name},
        "mode": "class",
        "entity": {"id": str(class_group.pk), "name": class_group.name},
        "matrix": _matrix_payload(matrix),
    })


@api_endpoint(["GET"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
def timetable_teacher_print(request, teacher_id):
    year, timetable = _timetable(request)
    teacher = _campus_teachers(request, year).select_related("user", "department").filter(pk=teacher_id).first()
    if teacher is None:
        raise NotFound("Teacher not found.")
    matrix = build_teacher_timetable_matrix(timetable, teacher)
    name = teacher.user.get_full_name() or teacher.user.username
    if (request.GET.get("format") or "").strip().lower() == "pdf":
        return _pdf_response("Teacher Timetable", name, matrix)
    return success(request, {
        "academic_year": {"id": str(year.pk), "name": year.name},
        "mode": "teacher",
        "entity": {"id": str(teacher.pk), "name": name},
        "matrix": _matrix_payload(matrix),
    })


@api_endpoint(["GET"], roles=TIMETABLE_MANAGEMENT_ROLES, features=("academic_features",))
def timetable_all_print(request):
    year, timetable = _timetable(request)
    scope = (request.GET.get("scope") or "all").strip().lower()
    sheets = []
    if scope in {"all", "classes"}:
        for class_group in _campus_classes(request).order_by("name"):
            matrix = build_classroom_timetable_matrix(timetable, class_group)
            sheets.append({
                "mode": "class",
                "entity": {"id": str(class_group.pk), "name": class_group.name},
                "matrix": _matrix_payload(matrix),
            })
    if scope in {"all", "teachers"}:
        teachers = _campus_teachers(request, year).filter(
            teaching_classifications__academic_year=year
        ).distinct().select_related("user", "department").order_by("user__first_name", "user__last_name")
        for teacher in teachers:
            matrix = build_teacher_timetable_matrix(timetable, teacher)
            sheets.append({
                "mode": "teacher",
                "entity": {
                    "id": str(teacher.pk),
                    "name": teacher.user.get_full_name() or teacher.user.username,
                },
                "matrix": _matrix_payload(matrix),
            })
    if (request.GET.get("format") or "").strip().lower() == "pdf":
        for sheet in sheets:
            sheet["pdf_ready"] = True
        return _pdf_response("All Timetables", f"{year.name} - {scope}", {"timeslots": [], "rows": []})
    return success(request, {"academic_year": {"id": str(year.pk), "name": year.name}, "scope": scope, "sheets": sheets})
