"""The cumulative record card: one pupil, one academic year (D51).

It follows the Ghana Education Service sample card: marks for three terms with
a rounded average, class attendance, a conduct comment and co-curricular
activities. Marks entered in SUKORA win over results typed or imported for the
same subject and term.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q

from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassAttendanceRecord,
    CocurricularActivity,
    MarkStatus,
    PastResult,
    PupilYearNote,
    Student,
    TotalAssessment,
    get_user_profile,
)
from core.permissions import (
    filter_queryset_by_student_campus,
    is_academic_head_or_admin,
)

# Semesters sit in the same two columns as the first two terms.
TERM_COLUMNS = {
    AcademicTerm.TermChoice.TERM_1: 1,
    AcademicTerm.TermChoice.TERM_2: 2,
    AcademicTerm.TermChoice.TERM_3: 3,
    AcademicTerm.TermChoice.SEM_1: 1,
    AcademicTerm.TermChoice.SEM_2: 2,
}


def visible_students(user):
    """Pupils whose card this user may open."""
    students = Student.all_objects.all()
    if is_academic_head_or_admin(user):
        return filter_queryset_by_student_campus(user, students)
    profile = get_user_profile(user)
    if profile is None:
        return students.none()
    return students.filter(
        Q(class_group__form_master=profile)
        | Q(
            class_group__form_master_assignments__teacher=profile,
            class_group__form_master_assignments__is_active=True,
            class_group__form_master_assignments__academic_year__is_current=True,
        )
    ).distinct()


def require_access(user, student):
    if not visible_students(user).filter(pk=student.pk).exists():
        raise PermissionDenied(
            "Only the class teacher and academic leadership open record cards."
        )


YEAR_SUFFIX = " Academic Year"


def year_label(name):
    """``2026/2027 Academic Year`` is shown and stored on the card as ``2026/2027``."""
    return name.removesuffix(YEAR_SUFFIX).strip()


def _calendar_names(label):
    return [label, f"{label}{YEAR_SUFFIX}"]


def current_year_name():
    year = AcademicYear.objects.filter(is_current=True).first()
    return year_label(year.name) if year else ""


def years_for(student):
    """Academic years with something to show, newest first."""
    names = {
        year_label(name)
        for name in TotalAssessment.objects.filter(student=student).values_list(
            "assessment__academic_year__name", flat=True
        )
    }
    for model in (PastResult, PupilYearNote, CocurricularActivity):
        names.update(
            model.objects.filter(student=student).values_list(
                "academic_year", flat=True
            )
        )
    current = current_year_name()
    if current:
        names.add(current)
    return sorted(names, reverse=True)


def _subject_rows(student, year_name):
    """``[{subject, terms: [t1, t2, t3], final}]`` for one year."""
    rows = {}

    def row_for(subject):
        return rows.setdefault(
            subject.casefold(), {"subject": subject, "scores": {}}
        )

    for result in PastResult.objects.filter(
        student=student, academic_year=year_name
    ):
        shown = result.score if result.score is not None else result.grade
        row_for(result.subject_name)["scores"][result.term] = shown

    totals = (
        TotalAssessment.objects.filter(
            student=student,
            assessment__academic_year__name__in=_calendar_names(year_name),
        )
        .exclude(exam_status=MarkStatus.EXCUSED)
        .select_related("assessment__subject", "assessment__academic_term")
    )
    for total in totals:
        term = total.assessment.academic_term
        column = TERM_COLUMNS.get(term.term) if term else None
        if column:
            row = row_for(total.assessment.subject.name)
            row["subject"] = total.assessment.subject.name
            row["scores"][column] = total.total_score

    result_rows = []
    for row in sorted(rows.values(), key=lambda item: item["subject"].casefold()):
        terms = [row["scores"].get(column) for column in (1, 2, 3)]
        numbers = [score for score in terms if isinstance(score, Decimal)]
        final = None
        if numbers:
            average = sum(numbers) / Decimal(len(numbers))
            final = int(average.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        result_rows.append(
            {"subject": row["subject"], "terms": terms, "final": final}
        )
    return result_rows


def _attendance(student, year_name):
    records = ClassAttendanceRecord.objects.filter(
        student=student,
        attendance__academic_year__name__in=_calendar_names(year_name),
    )
    total = records.count()
    statuses = ClassAttendanceRecord.Status
    present = records.filter(status__in=(statuses.PRESENT, statuses.LATE)).count()
    absent = records.filter(status=statuses.ABSENT).count()
    return {
        "total": total,
        "present": present,
        "absent": absent,
        # Excused, sick bay or out on an exeat.
        "other": total - present - absent,
        "percentage": round(present * 100 / total) if total else None,
    }


def _class_name(student, year_name):
    total = (
        TotalAssessment.objects.filter(
            student=student,
            assessment__academic_year__name__in=_calendar_names(year_name),
        )
        .select_related("assessment__class_group")
        .first()
    )
    if total:
        return total.assessment.class_group.name
    if year_name == current_year_name() and student.class_group:
        return student.class_group.name
    return ""


def cumulative_card(student, year_name):
    note = PupilYearNote.objects.filter(
        student=student, academic_year=year_name
    ).first()
    return {
        "class_name": _class_name(student, year_name),
        "subjects": _subject_rows(student, year_name),
        "attendance": _attendance(student, year_name),
        "note": note,
        "activities": list(
            CocurricularActivity.objects.filter(
                student=student, academic_year=year_name
            )
        ),
    }


@transaction.atomic
def save_conduct(student, year_name, comment, *, actor):
    require_access(actor, student)
    note, _ = PupilYearNote.objects.update_or_create(
        student=student,
        academic_year=year_name,
        defaults={
            "conduct_comment": comment.strip(),
            "updated_by_name": actor.get_full_name() or actor.get_username(),
        },
    )
    return note


def add_activity(student, year_name, *, actor, activity, participation):
    require_access(actor, student)
    record = CocurricularActivity(
        student=student,
        academic_year=year_name,
        activity=" ".join(activity.split()),
        participation=" ".join(participation.split()),
    )
    record.full_clean()
    record.save()
    return record


def remove_activity(student, activity_id, *, actor):
    require_access(actor, student)
    CocurricularActivity.objects.filter(student=student, pk=activity_id).delete()
