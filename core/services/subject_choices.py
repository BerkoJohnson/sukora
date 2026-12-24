"""Which subjects each SHS or SHTS student takes (D25).

A student takes every subject taught to their class unless a
``StudentSubjectChoice`` says otherwise. Only differences are stored, so a
school that records none has whole-class registers and results. Read registers
through :func:`students_taking`, never through ``class_group`` alone.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q

from core.models import (
    AcademicYear,
    AuditEvent,
    ClassGroup,
    ClassWorkMark,
    ExamMark,
    ParallelSubjectGroup,
    Period,
    Schedule,
    Student,
    StudentSubjectChoice,
    Subject,
    TeacherClassification,
)
from core.services.school_levels import Cohort, class_cohort, promoted_class_name

# The Student Transcript Portal registers 7 to 12 subjects, and NaCCA allows no
# more than 9 of them at WASSCE. Schools adapt the rules, so these only warn.
MINIMUM_SUBJECTS = 7
MAXIMUM_SUBJECTS = 12
MAXIMUM_EXAMINED = 9
FINAL_GRADE = 3


# --- Reading registers and results --------------------------------------------


def taking_q(
    class_group: ClassGroup, subject: Subject, academic_year: Optional[AcademicYear]
) -> Q:
    """Match the students who take ``subject`` with ``class_group``."""
    if academic_year is None:
        return Q(class_group=class_group)
    choices = StudentSubjectChoice.objects.filter(
        academic_year=academic_year, subject=subject
    )
    return Q(pk__in=choices.filter(class_group=class_group).values("student_id")) | (
        Q(class_group=class_group) & ~Q(pk__in=choices.values("student_id"))
    )


def students_taking(
    class_group: ClassGroup, subject: Subject, academic_year: Optional[AcademicYear]
):
    """The enrolled students on one subject's register, by name."""
    return (
        Student.objects.filter(
            taking_q(class_group, subject, academic_year),
            status=Student.EnrollmentStatus.ENROLLED,
        )
        .select_related("class_group")
        .order_by("full_name")
    )


def ranked_q(assessment, assessed_student_ids: Iterable[Any]) -> Q:
    """Match the students a gradebook ranks.

    Someone who has since dropped the subject keeps the result they earned.
    """
    choices = StudentSubjectChoice.objects.filter(
        academic_year=assessment.academic_year_id, subject=assessment.subject_id
    )
    return taking_q(
        assessment.class_group, assessment.subject, assessment.academic_year
    ) | (
        Q(pk__in=list(assessed_student_ids))
        & (
            Q(class_group=assessment.class_group_id)
            | Q(pk__in=choices.values("student_id"))
        )
    )


def class_work_q(
    class_group: ClassGroup, academic_year: AcademicYear, parent: str
) -> Q:
    """Match a class's own work and what its students did in other classes.

    ``parent`` is the record holding the class and subject, such as
    ``"assessment"``. The filtered model must have a ``student``.
    """
    choices = StudentSubjectChoice.objects.filter(
        academic_year=academic_year,
        student=OuterRef("student"),
        subject=OuterRef(f"{parent}__subject"),
    )
    return Q(**{f"{parent}__class_group": class_group}) | (
        Q(student__class_group=class_group) & Q(Exists(choices))
    )


def register_changes(academic_year: AcademicYear) -> Counter:
    """How many students each (class, subject) register gains or loses."""
    changes: Counter = Counter()
    for taught_in, subject_id, own_class in StudentSubjectChoice.objects.filter(
        academic_year=academic_year,
        student__status=Student.EnrollmentStatus.ENROLLED,
    ).values_list("class_group_id", "subject_id", "student__class_group_id"):
        if taught_in == own_class:
            continue
        changes[(own_class, subject_id)] -= 1
        if taught_in is not None:
            changes[(taught_in, subject_id)] += 1
    return changes


# --- One class's choices -------------------------------------------------------


class ClassChoices:
    """One class's subjects, students and recorded choices for a year."""

    def __init__(self, class_group: ClassGroup, academic_year: AcademicYear):
        self.class_group = class_group
        self.academic_year = academic_year
        self.cohort = class_cohort(class_group)
        self.subjects: List[Subject] = [
            row.subject
            for row in TeacherClassification.objects.filter(
                academic_year=academic_year, class_group=class_group
            )
            .select_related("subject")
            .order_by("subject__name")
        ]
        self.subject_ids = {subject.pk for subject in self.subjects}
        self.electives = [s for s in self.subjects if s.is_elective]
        self.required = [s for s in self.subjects if not s.is_elective]
        self.pairs: List[List[Subject]] = []
        for group in ParallelSubjectGroup.objects.filter(
            academic_year=academic_year, class_group=class_group
        ).prefetch_related("subjects"):
            taught = [s for s in group.subjects.all() if s.pk in self.subject_ids]
            if len(taught) > 1:
                self.pairs.append(sorted(taught, key=lambda s: s.name))
        self.students = list(
            Student.objects.filter(
                class_group=class_group, status=Student.EnrollmentStatus.ENROLLED
            ).order_by("full_name")
        )
        self.choices: Dict[Any, Dict[Any, StudentSubjectChoice]] = defaultdict(dict)
        for choice in StudentSubjectChoice.objects.filter(
            academic_year=academic_year, student__in=self.students
        ).select_related("subject", "class_group"):
            self.choices[choice.student_id][choice.subject_id] = choice

    def taken_here(self, student: Student) -> List[Subject]:
        chosen = self.choices.get(student.pk, {})
        return [s for s in self.subjects if s.pk not in chosen]

    def taken_elsewhere(self, student: Student) -> List[StudentSubjectChoice]:
        return sorted(
            (c for c in self.choices.get(student.pk, {}).values() if c.class_group_id),
            key=lambda c: c.subject.name,
        )

    def undecided(self, student: Student) -> List[List[Subject]]:
        """Subjects that share a period, where the student still has several."""
        here = {s.pk for s in self.taken_here(student)}
        left = ([s for s in pair if s.pk in here] for pair in self.pairs)
        return [subjects for subjects in left if len(subjects) > 1]

    def counts(self, student: Student) -> Tuple[int, int]:
        """The student's subjects, and how many of them are examined."""

        def count(examined_only: bool) -> int:
            def included(subject: Subject) -> bool:
                return subject.category != Subject.Category.ACTIVITY and (
                    subject.is_examinable or not examined_only
                )

            taken = [
                *self.taken_here(student),
                *(choice.subject for choice in self.taken_elsewhere(student)),
            ]
            extra = 0
            for subjects in self.undecided(student):
                extra += max(0, sum(map(included, subjects)) - 1)
            return sum(map(included, taken)) - extra

        return count(False), count(True)

    def warnings(self, student: Student) -> List[str]:
        total, examined = self.counts(student)
        found = [
            f"Choose {' or '.join(s.name for s in subjects)}"
            for subjects in self.undecided(student)
        ]
        if total < MINIMUM_SUBJECTS:
            found.append(f"Below {MINIMUM_SUBJECTS} subjects")
        elif total > MAXIMUM_SUBJECTS:
            found.append(f"Above {MAXIMUM_SUBJECTS} subjects")
        if (
            self.cohort
            and self.cohort.grade == FINAL_GRADE
            and examined > MAXIMUM_EXAMINED
        ):
            found.append(f"{examined} examined subjects; WASSCE allows {MAXIMUM_EXAMINED}")
        return found

    def described(self, student: Student) -> Dict[str, str]:
        """The student's recorded choices in words, for the audit log."""
        return {
            choice.subject.name: (
                choice.class_group.name if choice.class_group_id else "Not taken"
            )
            for choice in self.choices.get(student.pk, {}).values()
        }

    def offers(self) -> List[TeacherClassification]:
        """Subjects with a teacher in other classes of the same year and campus."""
        if self.cohort is None:
            return []
        rows = (
            TeacherClassification.objects.filter(
                academic_year=self.academic_year,
                class_group__campus=self.class_group.campus_id,
            )
            .exclude(class_group=self.class_group)
            .exclude(subject__category=Subject.Category.ACTIVITY)
            .select_related("subject", "class_group")
            .order_by("subject__name", "class_group__name")
        )
        return [
            row
            for row in rows
            if row.class_group.uses_secondary_records
            and (cohort := class_cohort(row.class_group)) is not None
            and cohort.grade == self.cohort.grade
        ]

    def clashes(self) -> Dict[Any, List[str]]:
        """Lessons in other classes that overlap a student's other lessons."""
        away = {
            student.pk: self.taken_elsewhere(student)
            for student in self.students
            if self.taken_elsewhere(student)
        }
        if not away:
            return {}
        class_ids = {c.class_group_id for choices in away.values() for c in choices}
        lessons = defaultdict(list)
        for lesson in Schedule.objects.filter(
            timetable__academic_year=self.academic_year,
            class_group_id__in=class_ids | {self.class_group.pk},
        ).select_related("subject", "period__timeslot"):
            lessons[lesson.class_group_id].append(lesson)

        found: Dict[Any, List[str]] = {}
        for student in self.students:
            if student.pk not in away:
                continue
            here = {s.pk for s in self.taken_here(student)}
            own = [
                lesson
                for lesson in lessons[self.class_group.pk]
                if lesson.subject_id in here
                or (lesson.subject_id is None and lesson.reserved_label)
            ]
            messages: Dict[Tuple[str, str], str] = {}
            for choice in away[student.pk]:
                theirs = [
                    lesson
                    for lesson in lessons[choice.class_group_id]
                    if lesson.subject_id == choice.subject_id
                ]
                for lesson in theirs:
                    for other in own:
                        if _overlap(lesson.period, other.period):
                            start = lesson.period.timeslot.start
                            title = (
                                other.subject.name
                                if other.subject
                                else other.reserved_label
                            )
                            messages.setdefault(
                                (choice.subject.name, title),
                                f"{choice.subject.name} clashes with {title} on "
                                f"{lesson.period.get_day_display()} at {start:%H:%M}",
                            )
                own = own + theirs
            if messages:
                found[student.pk] = list(messages.values())
        return found


def _overlap(first: Period, second: Period) -> bool:
    return (
        first.day == second.day
        and first.timeslot.start < second.timeslot.end
        and second.timeslot.start < first.timeslot.end
    )


# --- Recording choices ---------------------------------------------------------


def _check_open(choices: ClassChoices) -> None:
    if not choices.class_group.uses_secondary_records:
        raise ValidationError("Subject choices are for SHS and SHTS classes.")
    if not choices.academic_year.is_current:
        raise ValidationError(
            "Subject choices can only be changed in the current academic year."
        )


def _check_no_marks(student: Student, subject: Subject, year: AcademicYear) -> None:
    """Marks entered this term must not be left behind in a gradebook."""

    def this_term(path: str) -> Q:
        return Q(**{f"{path}__academic_term__is_current": True}) | Q(
            **{f"{path}__academic_term__isnull": True}
        )

    if (
        ClassWorkMark.objects.filter(
            this_term("classwork__assessment"),
            student=student,
            classwork__assessment__subject=subject,
            classwork__assessment__academic_year=year,
        ).exists()
        or ExamMark.objects.filter(
            this_term("examination__assessment"),
            student=student,
            examination__assessment__subject=subject,
            examination__assessment__academic_year=year,
        ).exists()
    ):
        raise ValidationError(
            f"{student.full_name} already has {subject.name} marks this term. "
            "Clear those marks first, or make the change next term."
        )


def _record(
    choices: ClassChoices, student: Student, subject: Subject, class_group, actor
) -> None:
    choice, _ = StudentSubjectChoice.objects.update_or_create(
        academic_year=choices.academic_year,
        student=student,
        subject=subject,
        defaults={
            "class_group": class_group,
            "recorded_by": actor if getattr(actor, "is_authenticated", False) else None,
        },
    )
    choices.choices[student.pk][subject.pk] = choice


def _clear(choices: ClassChoices, student: Student, subject: Subject) -> None:
    choice = choices.choices[student.pk].pop(subject.pk, None)
    if choice is not None:
        StudentSubjectChoice.objects.filter(pk=choice.pk).delete()


def _audit(choices: ClassChoices, student: Student, before: Dict, actor) -> None:
    after = choices.described(student)
    if after != before:
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.ADMIN_EDIT,
            target_type="StudentSubjectChoice",
            target_id=student.pk,
            summary=(
                f"Subject choices changed for {student.full_name} "
                f"({choices.class_group.name}, {choices.academic_year.name})"
            ),
            before=before,
            after=after,
        )


def _student_in(choices: ClassChoices, student: Student) -> Student:
    for member in choices.students:
        if member.pk == student.pk:
            return member
    raise ValidationError("Choose an enrolled student in this class.")


def save_class_choices(
    choices: ClassChoices,
    taken: Dict[Any, Set[Any]],
    shown_subject_ids: Set[Any],
    actor: Any,
) -> Tuple[int, List[str]]:
    """Save the ticked electives of each student in ``taken``.

    Each student is saved separately. Returns how many changed, and why any
    others could not.
    """
    _check_open(choices)
    changed, problems = 0, []
    shown = [s for s in choices.electives if s.pk in shown_subject_ids]
    for student in choices.students:
        if student.pk not in taken:
            continue
        recorded = choices.choices[student.pk]
        wanted = taken[student.pk]
        moves = []
        for subject in shown:
            choice = recorded.get(subject.pk)
            if choice is not None and choice.class_group_id:
                continue  # Taken in another class; removed there, not here.
            if (choice is None) != (subject.pk in wanted):
                moves.append(subject)
        if not moves:
            continue
        try:
            _save_moves(choices, student, moves, wanted, actor)
        except ValidationError as error:
            problems.extend(error.messages)
        else:
            changed += 1
    return changed, problems


def _save_moves(choices, student, moves, wanted, actor) -> None:
    moved_ids = {subject.pk for subject in moves}
    here = {s.pk for s in choices.taken_here(student)}
    after = (here - moved_ids) | (moved_ids & wanted)
    for pair in choices.pairs:
        if moved_ids.intersection(s.pk for s in pair):
            left = [s for s in pair if s.pk in after]
            if len(left) > 1:
                raise ValidationError(
                    f"{student.full_name}: choose only one of "
                    f"{', '.join(s.name for s in left)}. They are taught at the same time."
                )
    for subject in moves:
        if subject.pk not in wanted:
            _check_no_marks(student, subject, choices.academic_year)
    before = choices.described(student)
    with transaction.atomic():
        for subject in moves:
            if subject.pk in wanted:
                _clear(choices, student, subject)
            else:
                _record(choices, student, subject, None, actor)
        _audit(choices, student, before, actor)


@transaction.atomic
def take_in_other_class(
    choices: ClassChoices,
    student: Student,
    class_group: ClassGroup,
    subject: Subject,
    actor: Any,
) -> None:
    """Put a student on another class's register for one subject."""
    _check_open(choices)
    student = _student_in(choices, student)
    if not any(
        offer.class_group_id == class_group.pk and offer.subject_id == subject.pk
        for offer in choices.offers()
    ):
        raise ValidationError(
            f"{subject.name} is not taught in {class_group.name}, or that class is in "
            "another year or campus."
        )
    current = choices.choices[student.pk].get(subject.pk)
    if current is not None and current.class_group_id == class_group.pk:
        raise ValidationError(
            f"{student.full_name} already takes {subject.name} with {class_group.name}."
        )
    _check_no_marks(student, subject, choices.academic_year)
    before = choices.described(student)
    _record(choices, student, subject, class_group, actor)
    _audit(choices, student, before, actor)


@transaction.atomic
def leave_other_class(
    choices: ClassChoices, student: Student, subject: Subject, actor: Any
) -> None:
    """Take a student off another class's register for one subject.

    They rejoin their own class for it if their class is taught it. Otherwise
    the subject is kept as not taken, so earlier results stay in place and last
    year's choice is not offered again.
    """
    _check_open(choices)
    student = _student_in(choices, student)
    current = choices.choices[student.pk].get(subject.pk)
    if current is not None and not current.class_group_id:
        raise ValidationError(f"{student.full_name} does not take {subject.name}.")
    if current is None and subject.pk in choices.subject_ids:
        raise ValidationError(
            f"{student.full_name} takes {subject.name} with their own class."
        )
    _check_no_marks(student, subject, choices.academic_year)
    before = choices.described(student)
    if subject.pk in choices.subject_ids:
        _clear(choices, student, subject)
    else:
        _record(choices, student, subject, None, actor)
    _audit(choices, student, before, actor)


# --- Starting from last year ---------------------------------------------------


def last_years_choices(choices: ClassChoices) -> Tuple[List[Dict], List[Dict]]:
    """Last year's choices not yet settled this year.

    Returns those that can be copied, and subjects taken with another class
    whose class for this year could not be found.
    """
    previous = (
        AcademicYear.objects.filter(start_date__lt=choices.academic_year.start_date)
        .order_by("-start_date")
        .first()
    )
    if previous is None or choices.cohort is None or not choices.students:
        return [], []
    rows = list(
        StudentSubjectChoice.objects.filter(
            academic_year=previous, student__in=choices.students
        )
        .select_related("student", "subject", "class_group")
        .order_by("student__full_name", "subject__name")
    )
    if not rows:
        return [], []
    elective_ids = {s.pk for s in choices.electives}
    offers = {
        (offer.class_group.name, offer.subject_id): offer.class_group
        for offer in choices.offers()
    }
    ready, unplaced = [], []
    for row in rows:
        if row.subject_id in choices.choices.get(row.student_id, {}):
            continue
        item = {
            "student": row.student,
            "subject": row.subject,
            "last_class": row.class_group,
            "class_group": None,
        }
        if row.class_group is None:
            if row.subject_id in elective_ids:
                ready.append(item)
            continue
        name = _class_name_this_year(row.class_group, choices.cohort)
        item["class_group"] = offers.get((name, row.subject_id))
        if item["class_group"] is not None:
            ready.append(item)
        elif row.subject_id not in choices.subject_ids:
            unplaced.append(item)
    return ready, unplaced


def _class_name_this_year(last_class: ClassGroup, cohort: Cohort) -> Optional[str]:
    """``1A1`` last year is ``2A1`` for students who are now in SHS 2."""
    before = class_cohort(last_class)
    if before is None:
        return None
    if before.grade == cohort.grade:
        return last_class.name
    return promoted_class_name(
        last_class.name, before, Cohort(before.school_level, cohort.grade)
    )


def copy_last_years_choices(choices: ClassChoices, actor: Any) -> Tuple[int, List[str]]:
    """Record last year's choices for this year. Nothing already set is changed."""
    _check_open(choices)
    ready, _ = last_years_choices(choices)
    copied, problems = 0, []
    for item in ready:
        student, subject = item["student"], item["subject"]
        before = choices.described(student)
        try:
            _check_no_marks(student, subject, choices.academic_year)
        except ValidationError as error:
            problems.extend(error.messages)
            continue
        with transaction.atomic():
            _record(choices, student, subject, item["class_group"], actor)
            _audit(choices, student, before, actor)
        copied += 1
    return copied, problems
