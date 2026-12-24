"""Which subjects each SHS student takes, and what follows from it (DECISIONS D25)."""

from datetime import date, time
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.api.tests.factories import create_staff
from core.models import (
    AcademicTerm,
    AcademicYear,
    Assessment,
    AuditEvent,
    Campus,
    ClassGroup,
    ClassWork,
    Department,
    Examination,
    FormMasterAssignment,
    ParallelSubjectGroup,
    Period,
    Programme,
    Schedule,
    StaffRole,
    Student,
    StudentSubjectChoice,
    Subject,
    TeacherClassification,
    TimeSlot,
    TimeTable,
    TotalAssessment,
)
from core.services.subject_choices import (
    ClassChoices,
    copy_last_years_choices,
    last_years_choices,
    leave_other_class,
    save_class_choices,
    students_taking,
    take_in_other_class,
)
from core.services.teaching_learning import (
    get_academic_head_overview,
    get_class_terminal_broadsheet,
    get_form_master_class_overview,
    get_lesson_attendance_sheet,
    get_student_terminal_report_card,
    get_teacher_workspace_overview,
    recalculate_total_assessments,
    record_classwork_marks,
    record_exam_marks,
    record_lesson_attendance,
)
from core.test_school_type_views import SchoolTypeFixture


class SubjectChoiceFixture(SchoolTypeFixture):
    """A Science class and an Arts class in SHS 1."""

    levels = ("SHS",)

    def setUp(self):
        super().setUp()
        self.term = AcademicTerm.objects.filter(is_current=True).first()
        science = Programme.objects.create(name="General Science", code="S")
        self.arts = self.classes["SHS"]
        self.science = ClassGroup.objects.create(
            name="1S1", school_level="SHS", grade_number=1, programme=science
        )
        self.department = Department.objects.create(name="All", code="ALL")
        self.english = self.subject("English Language", Subject.Category.CORE)
        self.physics = self.subject("Physics")
        self.biology = self.subject("Biology")
        self.ict = self.subject("Elective ICT")
        self.economics = self.subject("Economics")
        self.teacher = create_staff("tr", role=StaffRole.TEACHER)
        self.head = create_staff("head", role=StaffRole.ACADEMIC_HEAD)
        for subject in (self.english, self.physics, self.biology, self.ict):
            self.assign(subject, self.science)
        for subject in (self.english, self.economics):
            self.assign(subject, self.arts)
        self.ama = self.pupil("Ama", self.science)
        self.esi = self.pupil("Esi", self.science)
        self.kojo = self.pupil("Kojo", self.arts)

    def subject(self, name, category=Subject.Category.ELECTIVE, **extra):
        code = f"T{Subject.objects.count()}"
        return Subject.objects.create(
            name=name, short_name=name, code=code, category=category,
            department=self.department, **extra,
        )

    def assign(self, subject, class_group, year=None):
        return TeacherClassification.objects.create(
            teacher=self.teacher.profile, academic_year=year or self.year,
            subject=subject, class_group=class_group,
        )

    def pupil(self, name, class_group):
        return Student.objects.create(
            admission_no=f"AD-{name}", index_number=f"IX-{name}", full_name=name,
            gender=Student.Gender.FEMALE, residency=Student.ResidencyStatus.DAY,
            class_group=class_group, programme=class_group.programme,
        )

    def choices(self, class_group=None, year=None):
        return ClassChoices(class_group or self.science, year or self.year)

    def drop(self, student, *subjects):
        choices = self.choices(student.class_group)
        kept = {s.pk for s in choices.electives} - {s.pk for s in subjects}
        return save_class_choices(
            choices, {student.pk: kept}, {s.pk for s in choices.electives}, self.head
        )

    def add(self, student, subject, class_group):
        take_in_other_class(
            self.choices(student.class_group), student, class_group, subject, self.head
        )

    def register(self, class_group, subject):
        return [s.full_name for s in students_taking(class_group, subject, self.year)]

    def gradebook(self, class_group, subject, term=None):
        assessment = Assessment.objects.create(
            academic_year=self.year, academic_term=term or self.term,
            class_group=class_group, subject=subject, teacher=self.teacher.profile,
        )
        exam = Examination.objects.create(
            assessment=assessment, title="Exam", max_score=Decimal("100"),
            date_conducted=self.year.start_date,
        )
        return assessment, exam

    def positions(self, assessment):
        return dict(
            TotalAssessment.objects.filter(assessment=assessment).values_list(
                "student__full_name", "position"
            )
        )


class RegisterTests(SubjectChoiceFixture):
    def test_with_no_choices_everyone_takes_everything_their_class_does(self):
        for class_group, names in ((self.science, ["Ama", "Esi"]), (self.arts, ["Kojo"])):
            for row in TeacherClassification.objects.filter(class_group=class_group):
                self.assertEqual(self.register(class_group, row.subject), names)
        assessment, exam = self.gradebook(self.science, self.physics)
        record_exam_marks(exam, {self.ama.pk: 60, self.esi.pk: 70, self.kojo.pk: 90})
        self.assertEqual(self.positions(assessment), {"Esi": 1, "Ama": 2})
        self.assertEqual(self.positions(self.gradebook(self.arts, self.english)[0]), {})

    def test_a_student_who_moved_class_keeps_an_unranked_result(self):
        """As before: only a recorded choice keeps someone in the ranking."""
        assessment, exam = self.gradebook(self.science, self.physics)
        record_exam_marks(exam, {self.ama.pk: 60, self.esi.pk: 70})
        Student.objects.filter(pk=self.esi.pk).update(class_group=self.arts)
        recalculate_total_assessments(assessment)
        self.assertEqual(self.positions(assessment), {"Ama": 1, "Esi": None})

    def test_choices_move_students_between_registers(self):
        self.drop(self.ama, self.ict)
        self.add(self.ama, self.economics, self.arts)
        self.assertEqual(self.register(self.science, self.ict), ["Esi"])
        self.assertEqual(self.register(self.arts, self.economics), ["Ama", "Kojo"])
        self.assertEqual(self.register(self.arts, self.english), ["Kojo"])

        sheet = get_lesson_attendance_sheet(
            academic_year=self.year, class_group=self.arts, subject=self.economics,
            teacher=self.teacher.profile,
        )
        self.assertEqual(sheet["students_count"], 2)

    def test_the_lesson_register_saves_the_guest_and_not_the_absentee(self):
        self.drop(self.ama, self.ict)
        self.add(self.ama, self.economics, self.arts)
        for class_group, subject, names in (
            (self.arts, self.economics, {"Ama", "Kojo"}),
            (self.science, self.ict, {"Esi"}),
        ):
            attendance = record_lesson_attendance(
                academic_year=self.year, class_group=class_group, subject=subject,
                teacher=self.teacher.profile, academic_term=self.term,
            )
            self.assertEqual(
                set(attendance.records.values_list("student__full_name", flat=True)),
                names,
            )

    def test_a_student_moved_into_the_other_class_stays_on_its_register_once(self):
        self.add(self.ama, self.economics, self.arts)
        Student.objects.filter(pk=self.ama.pk).update(class_group=self.arts)
        self.assertEqual(self.register(self.arts, self.economics), ["Ama", "Kojo"])
        self.assertEqual(self.register(self.arts, self.english), ["Ama", "Kojo"])

    def test_taking_an_own_class_subject_with_another_class(self):
        self.assign(self.physics, self.arts)
        self.add(self.ama, self.physics, self.arts)
        self.assertEqual(self.register(self.science, self.physics), ["Esi"])
        self.assertEqual(self.register(self.arts, self.physics), ["Ama", "Kojo"])

    def test_workspace_counts_follow_the_register(self):
        self.drop(self.ama, self.ict)
        self.add(self.ama, self.economics, self.arts)
        expected = {("1S1", "Elective ICT"): 1, ("1A1", "Economics"): 2, ("1S1", "Physics"): 2}
        cards = get_teacher_workspace_overview(
            self.year, self.term, self.teacher.profile
        )["assignment_cards"]
        found = {
            (c["classification"].class_group.name, c["classification"].subject.name):
            c["enrolled_count"] for c in cards
        }
        rows = get_academic_head_overview(self.year)["teacher_classgroup_rows"]
        counted = {
            (r["class_group"].name, r["subject"].name): r["enrolled_count"] for r in rows
        }
        for key, count in expected.items():
            self.assertEqual(found[key], count)
            self.assertEqual(counted[key], count)


class ResultTests(SubjectChoiceFixture):
    def test_a_guest_is_ranked_with_the_class_that_teaches_them(self):
        self.add(self.ama, self.economics, self.arts)
        assessment, exam = self.gradebook(self.arts, self.economics)
        work = ClassWork.objects.create(
            assessment=assessment, title="Test 1", max_score=Decimal("10"),
            date_conducted=self.year.start_date,
        )
        record_classwork_marks(work, {self.ama.pk: 9, self.kojo.pk: 5, self.esi.pk: 10})
        record_exam_marks(exam, {self.ama.pk: 80, self.kojo.pk: 60, self.esi.pk: 99})
        self.assertEqual(self.positions(assessment), {"Ama": 1, "Kojo": 2})

        card = get_student_terminal_report_card(
            student=self.ama, academic_year=self.year, academic_term=self.term
        )
        [row] = card["subjects"]
        self.assertEqual((row["subject"], row["taken_with"]), (self.economics, self.arts))

        mine = get_class_terminal_broadsheet(
            class_group=self.science, academic_year=self.year, academic_term=self.term
        )
        self.assertEqual(mine["subjects"], [self.economics])
        self.assertEqual(
            {r["student"].full_name: r["subjects_assessed"] for r in mine["rows"]},
            {"Ama": 1, "Esi": 0},
        )
        theirs = get_class_terminal_broadsheet(
            class_group=self.arts, academic_year=self.year, academic_term=self.term
        )
        self.assertEqual([r["student"].full_name for r in theirs["rows"]], ["Kojo"])

        overview = get_form_master_class_overview(self.year, self.science)
        averages = {
            s["student"].full_name: s["average_score"]
            for s in overview["student_summaries"]
        }
        self.assertEqual(averages["Ama"], row["total_score"])

    def test_a_subject_dropped_later_keeps_its_earlier_result(self):
        old_term = AcademicTerm.objects.exclude(pk=self.term.pk).filter(
            academic_year=self.year
        ).first() or AcademicTerm.objects.create(
            academic_year=self.year, term=AcademicTerm.TermChoice.SEM_2,
            level=AcademicTerm.LevelChoice.ALL, start_date=self.year.start_date,
            end_date=self.year.end_date, is_current=False,
        )
        assessment, exam = self.gradebook(self.science, self.ict, old_term)
        record_exam_marks(exam, {self.ama.pk: 90, self.esi.pk: 50})
        self.assertEqual(self.drop(self.ama, self.ict), (1, []))
        recalculate_total_assessments(assessment)
        self.assertEqual(self.positions(assessment), {"Ama": 1, "Esi": 2})
        self.assertEqual(self.register(self.science, self.ict), ["Esi"])


class RuleTests(SubjectChoiceFixture):
    def test_core_subjects_stay(self):
        choices = self.choices()
        self.assertEqual(choices.required, [self.english])
        save_class_choices(
            choices, {self.ama.pk: set()}, {s.pk for s in choices.subjects}, self.head
        )
        self.assertEqual(self.register(self.science, self.english), ["Ama", "Esi"])
        self.assertEqual(self.register(self.science, self.physics), ["Esi"])

    def test_marks_this_term_block_a_change(self):
        _, exam = self.gradebook(self.science, self.ict)
        record_exam_marks(exam, {self.ama.pk: 0})
        changed, problems = self.drop(self.ama, self.ict)
        self.assertEqual(changed, 0)
        self.assertIn("already has Elective ICT marks", problems[0])
        self.assertEqual(self.drop(self.esi, self.ict), (1, []))

        self.add(self.ama, self.economics, self.arts)
        _, exam = self.gradebook(self.arts, self.economics)
        record_exam_marks(exam, {self.ama.pk: 70})
        with self.assertRaises(ValidationError):
            leave_other_class(self.choices(), self.ama, self.economics, self.head)

    def test_only_one_subject_from_a_shared_period(self):
        pair = ParallelSubjectGroup.objects.create(
            academic_year=self.year, class_group=self.science
        )
        pair.subjects.set([self.biology, self.ict])
        choices = self.choices()
        self.assertIn("Choose Biology or Elective ICT", choices.warnings(self.ama))
        self.assertEqual(choices.counts(self.ama), (3, 3))
        self.assertEqual(self.drop(self.ama, self.physics), (1, []))
        self.assertEqual(self.drop(self.ama, self.physics, self.ict), (1, []))
        self.assertEqual(self.choices().counts(self.ama), (2, 2))
        changed, problems = self.drop(self.ama, self.physics)
        self.assertEqual(changed, 0)
        self.assertIn("choose only one", problems[0])

    def test_the_other_class_must_fit(self):
        def new_class(name, grade, level="SHS", campus=None):
            class_group = ClassGroup.objects.create(
                name=name, school_level=level, grade_number=grade, campus=campus
            )
            self.assign(self.economics, class_group)
            return class_group

        second_year = new_class("2A1", 2)
        far = new_class("1A9", 1, campus=Campus.objects.create(name="Far", code="FAR"))
        for class_group, subject in (
            (second_year, self.economics), (far, self.economics),
            (self.arts, self.biology), (self.science, self.physics),
        ):
            with self.assertRaises(ValidationError):
                self.add(self.ama, subject, class_group)
        with self.assertRaises(ValidationError):
            take_in_other_class(
                self.choices(), self.kojo, self.arts, self.economics, self.head
            )
        self.set_levels("SHS", "SHTS")
        technical = new_class("1T1", 1, level="SHTS")
        self.add(self.ama, self.economics, technical)
        self.assertEqual(self.register(technical, self.economics), ["Ama"])

    def test_past_years_and_basic_classes_are_closed(self):
        past = AcademicYear.objects.create(
            start_date=date(2001, 9, 1), end_date=date(2002, 7, 31)
        )
        with self.assertRaises(ValidationError):
            save_class_choices(self.choices(year=past), {}, set(), self.head)
        self.set_levels("JHS", "SHS")
        basic = ClassGroup.objects.create(name="JHS1A", school_level="JHS", grade_number=1)
        with self.assertRaises(ValidationError):
            save_class_choices(self.choices(basic), {}, set(), self.head)

    def test_subject_counts_warn_without_blocking(self):
        self.assertIn("Below 7 subjects", self.choices().warnings(self.ama))
        for number in range(9):
            self.assign(self.subject(f"Extra{number}"), self.science)
        self.assertIn("Above 12 subjects", self.choices().warnings(self.ama))
        self.subject("Unused")
        ClassGroup.objects.filter(pk=self.science.pk).update(grade_number=3)
        final = ClassGroup.objects.get(pk=self.science.pk)
        self.assertIn(
            "13 examined subjects; WASSCE allows 9", self.choices(final).warnings(self.ama)
        )

    def test_a_lesson_clash_is_reported(self):
        table = TimeTable.objects.create(academic_year=self.year)
        slots = [
            TimeSlot.objects.create(
                timetable=table, order=n, start=time(7 + n), end=time(8 + n)
            )
            for n in (1, 2)
        ]
        first, second = (
            Period.objects.create(timetable=table, day=Period.Day.MONDAY, timeslot=slot)
            for slot in slots
        )

        def lesson(class_group, subject, period, teacher):
            return Schedule.objects.create(
                timetable=table, class_group=class_group, subject=subject,
                period=period, teacher=teacher.profile,
            )

        taught = lesson(self.arts, self.economics, first, self.teacher)
        lesson(self.science, self.physics, second, self.teacher)
        self.add(self.ama, self.economics, self.arts)
        self.assertEqual(self.choices().clashes(), {})
        taught.delete()
        lesson(self.arts, self.economics, second, self.head)
        [message] = self.choices().clashes()[self.ama.pk]
        self.assertEqual(message, "Economics clashes with Physics on Monday at 09:00")
        self.drop(self.ama, self.physics)
        self.assertEqual(self.choices().clashes(), {})

    def test_each_change_is_recorded(self):
        self.drop(self.ama, self.ict)
        self.add(self.ama, self.economics, self.arts)
        leave_other_class(self.choices(), self.ama, self.economics, self.head)
        events = AuditEvent.objects.filter(
            target_type="StudentSubjectChoice", target_id=str(self.ama.pk), actor=self.head
        ).order_by("created_at")
        self.assertEqual(
            [event.after for event in events],
            [
                {"Elective ICT": "Not taken"},
                {"Elective ICT": "Not taken", "Economics": "1A1"},
                {"Elective ICT": "Not taken", "Economics": "Not taken"},
            ],
        )
        self.drop(self.ama, self.ict)
        self.assertEqual(events.count(), 3)


class NextYearTests(SubjectChoiceFixture):
    def setUp(self):
        super().setUp()
        self.drop(self.ama, self.ict)
        self.add(self.ama, self.economics, self.arts)
        AcademicYear.objects.filter(pk=self.year.pk).update(is_current=False)
        start = self.year.start_date.replace(year=self.year.start_date.year + 1)
        self.next_year = AcademicYear.objects.create(
            start_date=start, end_date=start.replace(year=start.year + 1, month=7, day=31),
            is_current=True,
        )
        self.science2 = ClassGroup.objects.create(
            name="2S1", school_level="SHS", grade_number=2
        )
        self.arts2 = ClassGroup.objects.create(
            name="2A1", school_level="SHS", grade_number=2
        )
        for subject in (self.english, self.physics, self.biology, self.ict):
            self.assign(subject, self.science2, self.next_year)
        Student.objects.filter(class_group=self.science).update(class_group=self.science2)

    def this_year(self):
        return ClassChoices(self.science2, self.next_year)

    def test_choices_carry_over_to_the_matching_class(self):
        self.assign(self.economics, self.arts2, self.next_year)
        self.assertEqual(copy_last_years_choices(self.this_year(), self.head), (2, []))
        self.assertEqual(
            [s.full_name for s in students_taking(self.arts2, self.economics, self.next_year)],
            ["Ama"],
        )
        self.assertEqual(
            [s.full_name for s in students_taking(self.science2, self.ict, self.next_year)],
            ["Esi"],
        )
        self.assertEqual(last_years_choices(self.this_year()), ([], []))
        self.assertEqual(copy_last_years_choices(self.this_year(), self.head), (0, []))
        self.assertEqual(self.register(self.science, self.ict), [])

    def test_staff_are_asked_when_no_class_matches(self):
        copied, _ = copy_last_years_choices(self.this_year(), self.head)
        self.assertEqual(copied, 1)
        _, [item] = last_years_choices(self.this_year())
        self.assertEqual((item["student"], item["subject"]), (self.ama, self.economics))
        leave_other_class(self.this_year(), self.ama, self.economics, self.head)
        self.assertEqual(last_years_choices(self.this_year()), ([], []))


class PageTests(SubjectChoiceFixture):
    def setUp(self):
        super().setUp()
        self.address = reverse("core:subject_choices", args=[self.science.pk])
        self.form_master = create_staff("fm", role=StaffRole.FORM_MASTER)
        FormMasterAssignment.objects.create(
            academic_year=self.year, class_group=self.science,
            teacher=self.form_master.profile,
        )

    def test_the_academic_head_records_choices(self):
        client = self.client_for(self.head)
        self.assertContains(
            client.get(reverse("core:academic_head_dashboard")), self.address
        )
        self.assertContains(client.get(self.address), "Add a subject from another class")
        electives = (self.physics, self.biology, self.ict)
        response = client.post(self.address, {
            "action": "save",
            "student": [self.ama.pk, self.esi.pk],
            "subject": [s.pk for s in electives],
            "take": [f"{self.ama.pk}:{self.physics.pk}", f"{self.ama.pk}:{self.biology.pk}"]
            + [f"{self.esi.pk}:{s.pk}" for s in electives],
        }, follow=True)
        self.assertContains(response, "Saved subject choices for 1 student(s).")
        self.assertEqual(self.register(self.science, self.ict), ["Esi"])

        offer = TeacherClassification.objects.get(
            class_group=self.arts, subject=self.economics
        )
        response = client.post(
            self.address,
            {"action": "add", "student": self.ama.pk, "offer": offer.pk}, follow=True,
        )
        self.assertContains(response, "Ama now takes Economics with 1A1.")
        response = client.post(
            self.address,
            {"action": "leave", "choice": f"{self.ama.pk}:{self.economics.pk}"},
            follow=True,
        )
        self.assertContains(response, "Ama no longer takes Economics")
        self.assertEqual(self.register(self.arts, self.economics), ["Kojo"])

    def test_bad_requests_change_nothing(self):
        client = self.client_for(self.head)
        for data in (
            {}, {"action": "leave", "choice": "x:y"}, {"action": "leave"},
            {"action": "add", "student": self.kojo.pk, "offer": "x"},
            {"action": "save", "student": ["x", self.kojo.pk], "take": ["x", ":"]},
        ):
            with self.subTest(data=data):
                response = client.post(self.address, data)
                self.assertRedirects(
                    response, self.address, fetch_redirect_response=False
                )
        self.assertFalse(StudentSubjectChoice.objects.exists())

    def test_a_form_master_may_look_but_not_change(self):
        client = self.client_for(self.form_master)
        page = client.get(self.address)
        self.assertContains(page, "Ama")
        self.assertNotContains(page, "Save choices")
        self.assertEqual(client.post(self.address, {"action": "copy"}).status_code, 403)
        other = reverse("core:subject_choices", args=[self.arts.pk])
        self.assertEqual(client.get(other).status_code, 403)
        self.assertEqual(self.client_for(self.teacher).get(self.address).status_code, 403)
        detail = client.get(reverse("core:form_master_detail", args=[self.science.pk]))
        self.assertContains(detail, self.address)

    def test_guests_are_shown_with_their_class(self):
        self.add(self.ama, self.economics, self.arts)
        client = self.client_for(self.teacher)
        for page in ("lesson_attendance", "subject_assessment"):
            response = client.get(
                reverse(
                    f"core:{page}",
                    kwargs={"class_pk": self.arts.pk, "subject_pk": self.economics.pk},
                )
            )
            self.assertContains(response, "Ama")
            self.assertContains(response, "1S1")
