import hashlib
from typing import Any, Optional, Sequence

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.models import (
    AcademicYear,
    ClassGroup,
    Student,
    StudentProgressionRecord,
)


def class_group_level(class_group: Optional[ClassGroup]) -> Optional[int]:
    """Extract integer level (1, 2, or 3) from the leading digit of class name."""
    if not class_group:
        return None
    name = (class_group.name or "").strip()
    if name and name[0] in {"1", "2", "3"}:
        return int(name[0])
    return None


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

    source_level = class_group_level(source_class)
    target_level = class_group_level(target_class)
    if source_level not in {1, 2} or target_level != source_level + 1:
        raise ValueError("Choose consecutive SHS classes, such as SHS 1 to SHS 2.")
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
            student.expected_completion_year = year if target_level == 3 else None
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
    next_form: str,
    report: dict[str, Any],
) -> Optional[ClassGroup]:
    """Return the class one form above ``source_class``.

    The form prefix is the only thing that changes: ``1AS1`` becomes ``2AS1``
    and ``2 Green`` becomes ``3 Green``. Existing target classes are reused;
    a missing target is created under the source class's programme.
    """

    source_name = (source_class.name or "").strip()
    target_name = f"{next_form}{source_name[1:]}"
    target_class, created = ClassGroup.objects.get_or_create(
        name=target_name,
        defaults={"programme": source_class.programme},
    )
    if created:
        report["classes_created"].append(target_name)
    elif (
        source_class.programme_id
        and target_class.programme_id != source_class.programme_id
    ):
        if target_class.programme_id is None:
            target_class.programme = source_class.programme
            target_class.save(update_fields=["programme"])
        else:
            report["errors"].append(
                f"Class '{target_name}' already exists under a different "
                f"programme ({target_class.programme}); {source_class.name} "
                "students were not moved."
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

    * Form 3 students are phased out and marked ``COMPLETED``.
    * Form 2 students move to the matching Form 3 class.
    * Form 1 students move to the matching Form 2 class.

    Target classes are resolved by swapping the leading form number while
    preserving the rest of the class name. A missing target class is created
    under the same programme as its source class.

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
        "phased_out": 0,
        "promoted_form_2_to_3": 0,
        "promoted_form_1_to_2": 0,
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

        # Step 1: Form 3 students leave the school, retaining their final class
        # for historical reporting and transcript purposes.
        form_3_students = list(
            Student.objects.select_for_update()
            .select_related("class_group")
            .filter(
                status=Student.EnrollmentStatus.ENROLLED,
                class_group__name__startswith="3",
            )
            .order_by("pk")
        )
        for student in form_3_students:
            StudentProgressionRecord.objects.get_or_create(
                student=student,
                academic_year=locked_current,
                event=StudentProgressionRecord.Event.PHASED_OUT,
                defaults={
                    "from_class_group": student.class_group,
                    "effective_on": locked_current.end_date,
                    "actor": actor,
                },
            )
            student.status = Student.EnrollmentStatus.COMPLETED
            student.completed_on = locked_current.end_date
            student.completion_academic_year = locked_current
            student.save(
                update_fields=[
                    "status",
                    "completed_on",
                    "completion_academic_year",
                    "updated_at",
                ]
            )
            report["phased_out"] += 1

        # Step 2: Promote Form 2 -> Form 3, then Form 1 -> Form 2. Processing
        # oldest cohorts first prevents a freshly promoted Form 2 student from
        # being picked up again in the same pass.
        for current_form, next_form, count_key in (
            ("2", "3", "promoted_form_2_to_3"),
            ("1", "2", "promoted_form_1_to_2"),
        ):
            cohort = list(
                Student.objects.select_for_update()
                .select_related("class_group")
                .filter(
                    status=Student.EnrollmentStatus.ENROLLED,
                    class_group__name__startswith=current_form,
                )
                .order_by("pk")
            )
            classes = {}
            for student in cohort:
                if student.class_group_id is not None:
                    classes.setdefault(student.class_group_id, student.class_group)

            for source_class in classes.values():
                target_class = _target_class_for(source_class, next_form, report)
                if target_class is None:
                    continue

                students_in_class = [
                    student
                    for student in cohort
                    if student.class_group_id == source_class.pk
                ]
                for student in students_in_class:
                    StudentProgressionRecord.objects.get_or_create(
                        student=student,
                        academic_year=locked_next,
                        event=StudentProgressionRecord.Event.PROMOTED,
                        defaults={
                            "from_class_group": source_class,
                            "to_class_group": target_class,
                            "effective_on": locked_next.start_date,
                            "actor": actor,
                        },
                    )
                    student.class_group = target_class
                    student.expected_completion_year = (
                        locked_next if next_form == "3" else None
                    )
                    student.save(
                        update_fields=[
                            "class_group",
                            "expected_completion_year",
                            "updated_at",
                        ]
                    )
                    report[count_key] += 1

        # Track any enrolled students who were not in Form 1, 2, or 3 classes
        # so administrators are alerted to unassigned or custom-group students.
        unmatched_students = (
            Student.objects.filter(status=Student.EnrollmentStatus.ENROLLED)
            .exclude(class_group__name__regex=r"^[123]")
            .count()
        )
        report["unmatched_enrolled"] = unmatched_students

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
