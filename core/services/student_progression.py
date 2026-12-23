import hashlib
from collections import defaultdict
from typing import Any, Optional, Sequence

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from core.models import (
    SCHOOL_LEVEL_ORDER,
    SECONDARY_SCHOOL_LEVELS,
    AcademicYear,
    ClassGroup,
    SchoolConfiguration,
    Student,
    StudentProgressionRecord,
)
from core.services.school_levels import (
    Cohort,
    class_cohort,
    level_is_certain,
    next_cohort,
    promoted_class_name,
    school_cohorts,
)

NOT_CONSECUTIVE_MESSAGE = (
    "Choose consecutive classes, such as SHS 1 to SHS 2 or Primary 4 to Primary 5."
)


def is_next_class(source_class: ClassGroup, target_class: ClassGroup) -> bool:
    """True when ``target_class`` is exactly one year above ``source_class``."""
    source = class_cohort(source_class)
    return (
        source is not None
        and level_is_certain(source_class)
        and class_cohort(target_class) == next_cohort(source)
    )


def student_cohort_digest(students: Sequence[Student]) -> str:
    student_ids = sorted(str(student.pk) for student in students)
    return hashlib.sha256("\n".join(student_ids).encode("utf-8")).hexdigest()


def promote_student_cohort(
    academic_year: AcademicYear,
    source_class: ClassGroup,
    target_class: ClassGroup,
    actor: Any = None,
    expected_cohort_digest: Optional[str] = None,
) -> int:
    from core.services.calendar_guard import get_active_academic_term

    try:
        get_active_academic_term()
    except ValidationError as error:
        raise ValueError(
            "Set up an active academic year and term before progressing students. "
            f"{error.messages[0]}"
        ) from error

    if not is_next_class(source_class, target_class):
        raise ValueError(NOT_CONSECUTIVE_MESSAGE)
    if academic_year.end_date < timezone.localdate():
        raise ValueError(
            "Students cannot be promoted into an academic year that has ended."
        )
    if academic_year.students_phased_out_at is not None:
        raise ValueError(
            "This academic year has already completed its student progression."
        )

    with transaction.atomic():
        year = AcademicYear.objects.select_for_update().get(pk=academic_year.pk)
        if year.students_phased_out_at is not None:
            raise ValueError(
                "This academic year has already completed its student progression."
            )
        students = list(
            Student.objects.select_for_update()
            .filter(
                class_group=source_class,
                status=Student.EnrollmentStatus.ENROLLED,
            )
            .order_by("pk")
        )
        if (
            expected_cohort_digest is not None
            and student_cohort_digest(students) != expected_cohort_digest
        ):
            raise ValueError(
                "The enrolled cohort changed after the preview. Review a new preview before promoting."
            )
        if not students:
            raise ValueError("There are no enrolled students in the selected class.")
        if target_class.programme_id and any(
            student.programme_id != target_class.programme_id for student in students
        ):
            raise ValueError(
                "The target class programme does not match every student in this cohort."
            )
        if target_class.campus_id and any(
            student.campus_id and student.campus_id != target_class.campus_id
            for student in students
        ):
            raise ValueError(
                "The target class belongs to a different campus from this cohort."
            )
        completes = next_cohort(class_cohort(target_class)) is None

        for student in students:
            StudentProgressionRecord.objects.create(
                student=student,
                academic_year=year,
                event=StudentProgressionRecord.Event.PROMOTED,
                from_class_group=source_class,
                to_class_group=target_class,
                effective_on=year.start_date,
                actor=actor,
            )
            student.class_group = target_class
            student.expected_completion_year = year if completes else None
            student.save(
                update_fields=[
                    "class_group",
                    "expected_completion_year",
                    "updated_at",
                ]
            )

    return len(students)


def _target_class_for(
    source_class: ClassGroup,
    source: Cohort,
    target: Cohort,
    report: dict[str, Any],
) -> Optional[ClassGroup]:
    """Return the class one year above ``source_class``.

    Only the year changes: ``1AS1`` becomes ``2AS1``, ``P4A`` becomes ``P5A``
    and ``P6A`` becomes ``JHS1A``. Existing target classes are reused; a
    missing one is created with the source class's programme, stream and campus.
    """

    not_moved = f"{source_class.name} students were not moved."
    target_name = promoted_class_name(source_class.name, source, target)
    if target_name is None:
        report["errors"].append(
            f"Class '{source_class.name}' does not start with its year "
            f"({source.code}), so its next class cannot be named; {not_moved}"
        )
        return None
    if len(target_name) > ClassGroup._meta.get_field("name").max_length:
        report["errors"].append(
            f"The next class name '{target_name}' is too long; {not_moved}"
        )
        return None

    target_class = ClassGroup.objects.filter(name=target_name).first()
    if target_class is None:
        # Classes for a level the school has not enabled stay unlabelled, as
        # the original class was, rather than claiming a level it cannot use.
        enabled = target.school_level in SchoolConfiguration.get_solo().enabled_levels
        target_class = ClassGroup.objects.create(
            name=target_name,
            programme=(
                source_class.programme
                if target.school_level in SECONDARY_SCHOOL_LEVELS
                else None
            ),
            school_level=target.school_level if enabled else "",
            grade_number=target.grade if enabled else None,
            stream=source_class.stream or str(source_class.division_number or ""),
            campus=source_class.campus,
        )
        report["classes_created"].append(target_name)
        return target_class

    if class_cohort(target_class) != target:
        report["errors"].append(
            f"Class '{target_name}' already exists but is not set up as "
            f"{target.label}; {not_moved}"
        )
        return None
    if (
        source_class.campus_id
        and target_class.campus_id
        and source_class.campus_id != target_class.campus_id
    ):
        report["errors"].append(
            f"Class '{target_name}' belongs to a different campus "
            f"({target_class.campus}); {not_moved}"
        )
        return None
    if (
        source_class.programme_id
        and target_class.programme_id != source_class.programme_id
    ):
        if target_class.programme_id is None:
            target_class.programme = source_class.programme
            target_class.save(update_fields=["programme"])
        else:
            report["errors"].append(
                f"Class '{target_name}' already exists under a different "
                f"programme ({target_class.programme}); {not_moved}"
            )
            return None
    return target_class


def execute_academic_year_rollover(
    current_year: AcademicYear,
    next_year: AcademicYear,
    actor: Any = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Progress every enrolled student into the next academic year.

    The rules are deliberately deterministic and require no manual class
    selection:

    * Each class moves up one year within its level.
    * KG 2 continues to Primary 1, and Primary 6 to JHS 1, when the school runs
      the next level.
    * Everyone else in a final year (JHS 3, SHS 3 and SHTS 3 always) is marked
      ``COMPLETED``.

    Students already placed for ``next_year``, by an earlier promotion or as
    its new admissions, are left where they are.

    ``dry_run`` executes the same code path inside a transaction that is
    always rolled back, so validation and class-creation behaviour match a
    real run without leaving any records behind.
    """

    if current_year.pk == next_year.pk:
        raise ValueError("The current and target academic years must be different.")
    if next_year.start_date <= current_year.start_date:
        raise ValueError(
            "The target academic year must start after the current academic year."
        )

    report: dict[str, Any] = {
        "completed": {},
        "promoted": {},
        "already_placed": 0,
        "classes_created": [],
        "errors": [],
        "unmatched_enrolled": 0,
    }

    with transaction.atomic():
        locked_current = AcademicYear.objects.select_for_update().get(
            pk=current_year.pk
        )
        locked_next = AcademicYear.objects.select_for_update().get(pk=next_year.pk)

        if locked_current.students_phased_out_at is not None:
            raise ValueError(
                "This academic year has already completed its student progression."
            )

        already_placed = set(
            StudentProgressionRecord.objects.filter(
                academic_year=locked_next,
                event=StudentProgressionRecord.Event.PROMOTED,
            ).values_list("student_id", flat=True)
        ) | set(
            Student.objects.filter(
                admission_application__academic_year=locked_next
            ).values_list("pk", flat=True)
        )

        # Every class is read once, before anyone moves, so a student promoted
        # below can never be picked up a second time in the same run.
        classes: dict[Any, ClassGroup] = {}
        members: dict[Any, list[Student]] = defaultdict(list)
        for student in (
            Student.objects.select_for_update(of=("self",))
            .select_related("class_group__programme", "class_group__campus")
            .filter(status=Student.EnrollmentStatus.ENROLLED)
            .order_by("pk")
        ):
            if student.pk in already_placed:
                report["already_placed"] += 1
            elif student.class_group_id is None:
                report["unmatched_enrolled"] += 1
            else:
                classes[student.class_group_id] = student.class_group
                members[student.class_group_id].append(student)

        for class_pk, source_class in sorted(
            classes.items(), key=lambda item: item[1].name
        ):
            students = members[class_pk]
            source = class_cohort(source_class)
            if source is None or not level_is_certain(source_class):
                report["unmatched_enrolled"] += len(students)
                continue

            target = next_cohort(source)
            if target is None:
                for student in students:
                    complete_student(student, locked_current, actor=actor)
                report["completed"][source.label] = (
                    report["completed"].get(source.label, 0) + len(students)
                )
                continue

            target_class = _target_class_for(source_class, source, target, report)
            if target_class is None:
                continue
            completes = next_cohort(target) is None
            for student in students:
                StudentProgressionRecord.objects.create(
                    student=student,
                    academic_year=locked_next,
                    event=StudentProgressionRecord.Event.PROMOTED,
                    from_class_group=source_class,
                    to_class_group=target_class,
                    effective_on=locked_next.start_date,
                    actor=actor,
                )
                student.class_group = target_class
                student.expected_completion_year = locked_next if completes else None
                student.save(
                    update_fields=[
                        "class_group",
                        "expected_completion_year",
                        "updated_at",
                    ]
                )
            step = f"{source.label} to {target.label}"
            report["promoted"][step] = (
                report["promoted"].get(step, 0) + len(students)
            )

        if not dry_run:
            locked_current.students_phased_out_at = timezone.now()
            locked_current.save(
                update_fields=["students_phased_out_at", "updated_at"]
            )
            if locked_next.is_current:
                from core.services.teaching_learning import (
                    sync_current_year_form_masters,
                )

                sync_current_year_form_masters(locked_next)
        else:
            transaction.set_rollback(True)

    return report


def complete_student(
    student: Student, academic_year: AcademicYear, actor: Any = None
) -> None:
    """Mark a final-year student completed, keeping their last class on record."""

    StudentProgressionRecord.objects.get_or_create(
        student=student,
        academic_year=academic_year,
        event=StudentProgressionRecord.Event.PHASED_OUT,
        defaults={
            "from_class_group": student.class_group,
            "effective_on": academic_year.end_date,
            "actor": actor,
        },
    )
    student.status = Student.EnrollmentStatus.COMPLETED
    student.completed_on = academic_year.end_date
    student.completion_academic_year = academic_year
    student.save(
        update_fields=[
            "status",
            "completed_on",
            "completion_academic_year",
            "updated_at",
        ]
    )


def enrolled_headcounts() -> dict[str, int]:
    """Enrolled students per cohort label, youngest first, for rollover reports."""

    counts: dict[Cohort, int] = defaultdict(int)
    for class_group in ClassGroup.objects.annotate(
        enrolled_total=Count(
            "students",
            filter=Q(students__status=Student.EnrollmentStatus.ENROLLED),
        )
    ).filter(enrolled_total__gt=0):
        cohort = class_cohort(class_group)
        if cohort is not None and level_is_certain(class_group):
            counts[cohort] += class_group.enrolled_total
    return {
        cohort.label: counts[cohort]
        for cohort in school_cohorts(SCHOOL_LEVEL_ORDER)
        if cohort in counts
    }
