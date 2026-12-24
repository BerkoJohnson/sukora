"""Promotion, year-end and boarding rules for every school level."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.http import HttpResponse
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import auth
from core.forms import (
    BulkRoomAssignmentForm,
    ClassGroupForm,
    GroupSMSForm,
    StudentPromotionForm,
    SubjectAllocationForm,
)
from core.models import (
    AcademicTerm,
    AcademicYear,
    AdmissionApplication,
    Assessment,
    Campus,
    ClassGroup,
    ClassYear,
    Department,
    DisciplinaryRecord,
    Dormitory,
    Examination,
    Exeat,
    GradeBand,
    GradingScale,
    GroupSMSCampaign,
    Guardian,
    House,
    Programme,
    RollCallAbsenceFollowUp,
    RollCallEntry,
    RollCallSession,
    SchoolConfiguration,
    SchoolLevel,
    StaffRole,
    Student,
    StudentProgressionRecord,
    Subject,
    SubjectAllocation,
    TeacherClassification,
    TimeTable,
    TotalAssessment,
    UserProfile,
)
from core.services.calendar_guard import (
    active_academic_terms,
    describe_terms,
    get_active_academic_term,
)
from core.services.group_sms import (
    count_unreachable_for_form,
    create_group_sms_campaign,
    describe_recipient_group,
    get_group_sms_recipients,
)
from core.services.placement import student_form_key
from core.services.roll_call import convert_absence_to_disciplinary_record
from core.services.school_levels import (
    Cohort,
    class_cohort,
    cohort_q,
    level_is_certain,
    next_cohort,
    promoted_class_name,
    school_cohorts,
)
from core.services.student_progression import (
    execute_academic_year_rollover,
    promote_student_cohort,
)
from core.services.teacher_lookup import lookup_teacher_students, validate_lookup_at
from core.services.teaching_learning import (
    get_student_terminal_report_card,
    grade_for_score,
    grading_bands,
    recalculate_total_assessments,
    record_exam_marks,
    set_assessment_lock_state,
)
from core.services.timetable import (
    GeneticTimetableGeneratorV2,
    configure_yearly_bell_schedule,
    validate_timetable_capacity,
    weekly_period_years,
)
from core.services.whatsapp import _group_campaign_students
from core.tasks import _phase_out_shs3_students_for_current_year


class PromotedClassNameTests(SimpleTestCase):
    def test_only_the_year_changes(self):
        for name, source, target, expected in (
            ("KG1A", ("KG", 1), ("KG", 2), "KG2A"),
            ("KG2", ("KG", 2), ("PRIMARY", 1), "P1"),
            ("P4-1", ("PRIMARY", 4), ("PRIMARY", 5), "P5-1"),
            ("P6A", ("PRIMARY", 6), ("JHS", 1), "JHS1A"),
            ("JHS 2 Gold", ("JHS", 2), ("JHS", 3), "JHS 3 Gold"),
            ("4 Gold", ("PRIMARY", 4), ("PRIMARY", 5), "5 Gold"),
            ("1AS1", ("SHS", 1), ("SHS", 2), "2AS1"),
            ("SHTS2AT-1", ("SHTS", 2), ("SHTS", 3), "SHTS3AT-1"),
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    promoted_class_name(name, Cohort(*source), Cohort(*target)),
                    expected,
                )

    def test_a_name_without_its_year_is_not_guessed(self):
        self.assertIsNone(
            promoted_class_name("Amber", Cohort("PRIMARY", 4), Cohort("PRIMARY", 5))
        )
        # "6 Gold" must not become "1 Gold", which says nothing about JHS.
        self.assertIsNone(
            promoted_class_name("6 Gold", Cohort("PRIMARY", 6), Cohort("JHS", 1))
        )


@override_settings(TENANCY_ENABLED=False)
class SchoolLevelFixture(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set_levels(*SchoolLevel.values)
        today = timezone.localdate()
        self.year = AcademicYear.objects.create(
            start_date=today - timedelta(days=200),
            end_date=today + timedelta(days=100),
            is_current=True,
        )
        AcademicTerm.objects.create(
            academic_year=self.year,
            term=AcademicTerm.TermChoice.TERM_1,
            start_date=self.year.start_date,
            end_date=self.year.end_date,
            is_current=True,
        )
        self.next_year = AcademicYear.objects.create(
            start_date=today + timedelta(days=130),
            end_date=today + timedelta(days=430),
        )
        self.programme = Programme.objects.create(name="Applied Technology", code="AT")
        self.admin = get_user_model().objects.create_user(
            username="levels-admin", password="password123"
        )
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={"role": StaffRole.ADMIN}
        )

    def set_levels(self, *levels):
        school, _created = SchoolConfiguration.objects.get_or_create(
            pk=1, defaults={"name": "Level Test School"}
        )
        school.enabled_levels = list(levels)
        school.save()
        cache.clear()

    def make_class(self, name, level="", grade=None, **extra):
        if level in {"SHS", "SHTS", ""}:
            extra.setdefault("programme", self.programme)
        return ClassGroup.objects.create(
            name=name, school_level=level, grade_number=grade, **extra
        )

    def make_student(self, class_group, **extra):
        number = Student.all_objects.count() + 1
        values = {
            "admission_no": f"LEVEL-{number:03d}",
            "index_number": f"LEVEL-IDX-{number:03d}",
            "full_name": f"Level Student {number:03d}",
            "gender": Student.Gender.MALE,
            "class_group": class_group,
            "programme": class_group.programme if class_group else None,
            "residency": Student.ResidencyStatus.DAY,
        }
        values.update(extra)
        return Student.objects.create(**values)


class CohortTests(SchoolLevelFixture):
    def test_every_level_runs_to_its_last_year(self):
        finals = [
            cohort.code
            for cohort in school_cohorts(SchoolLevel.values)
            if next_cohort(cohort) is None
        ]
        self.assertEqual(finals, ["JHS3", "SHS3", "SHTS3"])

    def test_a_primary_only_school_ends_at_primary_six(self):
        self.set_levels("PRIMARY")
        self.assertIsNone(next_cohort(Cohort("PRIMARY", 6)))
        self.assertEqual(next_cohort(Cohort("PRIMARY", 5)), Cohort("PRIMARY", 6))

    def test_an_unlabelled_class_is_shs_only_where_secondary_is_taught(self):
        old_class = self.make_class("3 Gold", programme=None)
        self.assertEqual(class_cohort(old_class), Cohort("SHS", 3))
        self.assertTrue(level_is_certain(old_class))
        self.set_levels("PRIMARY")
        self.assertFalse(level_is_certain(old_class))
        self.assertFalse(self.make_student(self.make_class("3 Blue")).is_terminal_cohort)

    def test_the_database_filter_agrees_with_the_class_rule(self):
        for name, level, grade in (
            ("1AT1", "SHS", 1),
            ("1OLD", "", None),
            ("SHTS1AT", "SHTS", 1),
            ("P1A", "PRIMARY", 1),
            ("JHS1A", "JHS", 1),
            ("KG1A", "KG", 1),
        ):
            self.make_class(name, level, grade)
        for class_group in ClassGroup.objects.all():
            self.make_student(class_group)
        for cohort in school_cohorts(SchoolLevel.values):
            with self.subTest(cohort=cohort.code):
                matched = set(
                    Student.objects.filter(cohort_q(cohort)).values_list(
                        "class_group__name", flat=True
                    )
                )
                expected = {
                    class_group.name
                    for class_group in ClassGroup.objects.all()
                    if class_cohort(class_group) == cohort
                }
                self.assertEqual(matched, expected)


class RolloverTests(SchoolLevelFixture):
    def rollover(self, **options):
        return execute_academic_year_rollover(self.year, self.next_year, **options)

    def test_every_level_moves_up_one_year(self):
        students = {
            name: self.make_student(self.make_class(name, level, grade, stream=stream))
            for name, level, grade, stream in (
                ("KG1A", "KG", 1, "A"),
                ("KG2A", "KG", 2, "A"),
                ("P4A", "PRIMARY", 4, "A"),
                ("P6A", "PRIMARY", 6, "A"),
                ("JHS2A", "JHS", 2, "A"),
                ("JHS3A", "JHS", 3, "A"),
                ("1AT1", "SHS", 1, "1"),
                ("2AT1", "SHS", 2, "1"),
                ("3AT1", "SHS", 3, "1"),
                ("SHTS1AT-1", "SHTS", 1, "1"),
                ("SHTS3AT-1", "SHTS", 3, "1"),
            )
        }

        report = self.rollover()

        self.assertEqual(report["errors"], [])
        self.assertEqual(report["unmatched_enrolled"], 0)
        self.assertEqual(
            report["completed"], {"JHS 3": 1, "SHS 3": 1, "SHTS 3": 1}
        )
        self.assertEqual(sum(report["promoted"].values()), 8)
        self.assertEqual(report["promoted"]["Primary 6 to JHS 1"], 1)
        for old, new, level, grade, final in (
            ("KG1A", "KG2A", "KG", 2, False),
            ("KG2A", "P1A", "PRIMARY", 1, False),
            ("P4A", "P5A", "PRIMARY", 5, False),
            ("P6A", "JHS1A", "JHS", 1, False),
            ("JHS2A", "JHS3A", "JHS", 3, True),
            ("1AT1", "2AT1", "SHS", 2, False),
            ("2AT1", "3AT1", "SHS", 3, True),
            ("SHTS1AT-1", "SHTS2AT-1", "SHTS", 2, False),
        ):
            with self.subTest(old=old):
                student = students[old]
                student.refresh_from_db()
                self.assertEqual(student.class_group.name, new)
                self.assertEqual(student.class_group.school_level, level)
                self.assertEqual(student.class_group.grade_number, grade)
                self.assertEqual(student.status, Student.EnrollmentStatus.ENROLLED)
                self.assertEqual(
                    student.expected_completion_year,
                    self.next_year if final else None,
                )
        for name in ("JHS3A", "3AT1", "SHTS3AT-1"):
            students[name].refresh_from_db()
            self.assertEqual(
                students[name].status, Student.EnrollmentStatus.COMPLETED
            )
            self.assertEqual(students[name].class_group.name, name)

    def test_a_created_class_keeps_the_stream_programme_and_campus(self):
        campus = Campus.objects.create(name="North", code="NTH")
        source = self.make_class("SHTS1AT-2", "SHTS", 1, stream="2", campus=campus)
        self.make_student(source, campus=campus)

        self.rollover()

        created = ClassGroup.objects.get(name="SHTS2AT-2")
        self.assertEqual(created.stream, "2")
        self.assertEqual(created.programme, self.programme)
        self.assertEqual(created.campus, campus)
        created.full_clean()

    def test_primary_six_completes_when_the_school_has_no_jhs(self):
        self.set_levels("KG", "PRIMARY")
        student = self.make_student(self.make_class("P6A", "PRIMARY", 6))
        self.assertEqual(student.expected_completion_year, self.year)

        report = self.rollover()

        student.refresh_from_db()
        self.assertEqual(report["completed"], {"Primary 6": 1})
        self.assertEqual(student.status, Student.EnrollmentStatus.COMPLETED)

    def test_students_are_not_moved_into_another_campus(self):
        north = Campus.objects.create(name="North", code="NTH")
        south = Campus.objects.create(name="South", code="STH")
        source = self.make_class("P6A", "PRIMARY", 6, campus=north)
        self.make_class("JHS1A", "JHS", 1, campus=south)
        student = self.make_student(source, campus=north)

        report = self.rollover()

        student.refresh_from_db()
        self.assertEqual(student.class_group, source)
        self.assertIn("different campus", report["errors"][0])

    def test_a_class_with_the_right_name_but_wrong_year_is_not_used(self):
        source = self.make_class("P4A", "PRIMARY", 4)
        self.make_class("P5A", "PRIMARY", 3)
        student = self.make_student(source)

        report = self.rollover()

        student.refresh_from_db()
        self.assertEqual(student.class_group, source)
        self.assertIn("not set up as Primary 5", report["errors"][0])

    def test_unclear_classes_are_reported_and_left_alone(self):
        self.set_levels("PRIMARY")
        unlabelled = self.make_student(self.make_class("3 Gold"))
        unassigned = self.make_student(None)

        report = self.rollover()

        self.assertEqual(report["unmatched_enrolled"], 2)
        self.assertEqual(report["completed"], {})
        for student in (unlabelled, unassigned):
            student.refresh_from_db()
            self.assertEqual(student.status, Student.EnrollmentStatus.ENROLLED)

    def test_students_already_placed_for_the_new_year_do_not_move_twice(self):
        first = self.make_class("JHS1A", "JHS", 1)
        second = self.make_class("JHS2A", "JHS", 2)
        third = self.make_class("JHS3A", "JHS", 3)
        early = self.make_student(first)
        promote_student_cohort(self.next_year, first, second, self.admin)
        early_final = self.make_student(second)
        StudentProgressionRecord.objects.create(
            student=early_final,
            academic_year=self.next_year,
            event=StudentProgressionRecord.Event.PROMOTED,
            from_class_group=second,
            to_class_group=third,
            effective_on=self.next_year.start_date,
        )
        Student.objects.filter(pk=early_final.pk).update(class_group=third)
        newcomer = self.make_student(self.make_class("P1A", "PRIMARY", 1))
        now = timezone.now()
        AdmissionApplication.objects.create(
            applicant_full_name=newcomer.full_name,
            applicant_gender=newcomer.gender,
            school_level="PRIMARY",
            academic_year=self.next_year,
            guardian_full_name="Guardian",
            guardian_phone_number="+233200000001",
            status=AdmissionApplication.Status.REGISTERED,
            decision_reason="Accepted",
            decided_by=self.admin,
            decided_at=now,
            student=newcomer,
            registered_by=self.admin,
            registered_at=now,
        )

        report = self.rollover()

        self.assertEqual(report["already_placed"], 3)
        self.assertEqual(report["promoted"], {})
        self.assertEqual(report["completed"], {})
        for student, class_name in (
            (early, "JHS2A"),
            (early_final, "JHS3A"),
            (newcomer, "P1A"),
        ):
            student.refresh_from_db()
            self.assertEqual(student.class_group.name, class_name)
            self.assertEqual(student.status, Student.EnrollmentStatus.ENROLLED)

    def test_dry_run_changes_nothing(self):
        source = self.make_class("P6A", "PRIMARY", 6)
        student = self.make_student(source)

        report = self.rollover(dry_run=True)

        student.refresh_from_db()
        self.year.refresh_from_db()
        self.assertEqual(report["classes_created"], ["JHS1A"])
        self.assertEqual(student.class_group, source)
        self.assertFalse(ClassGroup.objects.filter(name="JHS1A").exists())
        self.assertIsNone(self.year.students_phased_out_at)

    def test_the_command_reports_each_level(self):
        self.make_student(self.make_class("P4A", "PRIMARY", 4))
        self.make_student(self.make_class("SHTS3AT", "SHTS", 3))
        output = StringIO()

        call_command("progress_academic_year", "--dry-run", stdout=output)

        text = output.getvalue()
        self.assertIn("Enrolled headcount: Primary 4=1, SHTS 3=1", text)
        self.assertIn("SHTS 3 completed: 1", text)
        self.assertIn("Primary 4 to Primary 5 promoted: 1", text)


class NightlyCompletionTests(SchoolLevelFixture):
    def run_after_year_end(self):
        with patch(
            "core.tasks.timezone.localdate",
            return_value=self.year.end_date + timedelta(days=1),
        ):
            return _phase_out_shs3_students_for_current_year()

    def test_final_years_complete_and_the_rollover_still_runs(self):
        leavers = [
            self.make_student(self.make_class("JHS3A", "JHS", 3)),
            self.make_student(self.make_class("3AT", "SHS", 3)),
            self.make_student(self.make_class("SHTS3AT", "SHTS", 3)),
        ]
        continuing = self.make_student(self.make_class("P6A", "PRIMARY", 6))

        self.assertEqual(self.run_after_year_end(), 3)
        self.assertEqual(self.run_after_year_end(), 0)

        for student in leavers:
            student.refresh_from_db()
            self.assertEqual(student.status, Student.EnrollmentStatus.COMPLETED)
        self.year.refresh_from_db()
        self.assertIsNone(self.year.students_phased_out_at)

        report = execute_academic_year_rollover(self.year, self.next_year)
        continuing.refresh_from_db()
        self.assertEqual(report["completed"], {})
        self.assertEqual(continuing.class_group.name, "JHS1A")

    def test_a_student_enrolled_after_the_year_ended_is_kept(self):
        student = self.make_student(self.make_class("JHS3A", "JHS", 3))
        Student.objects.filter(pk=student.pk).update(
            created_at=timezone.now() + timedelta(days=105)
        )
        self.assertEqual(self.run_after_year_end(), 0)

    def test_a_student_returned_to_the_roll_is_not_completed_again(self):
        student = self.make_student(self.make_class("3AT", "SHS", 3))
        self.assertEqual(self.run_after_year_end(), 1)
        Student.objects.filter(pk=student.pk).update(
            status=Student.EnrollmentStatus.ENROLLED
        )
        self.assertEqual(self.run_after_year_end(), 0)


class PromotionFormTests(SchoolLevelFixture):
    def form(self, source, target):
        return StudentPromotionForm(
            {
                "academic_year": self.next_year.pk,
                "source_class": source.pk,
                "target_class": target.pk,
            }
        )

    def test_only_the_next_year_is_accepted(self):
        classes = {
            cohort.code: self.make_class(
                f"{cohort.code}X", cohort.school_level, cohort.grade
            )
            for cohort in school_cohorts(SchoolLevel.values)
        }
        allowed = {
            (source, target)
            for source in classes
            for target in classes
            if self.form(classes[source], classes[target]).is_valid()
        }
        self.assertEqual(
            allowed,
            {
                ("KG1", "KG2"),
                ("KG2", "P1"),
                ("P1", "P2"),
                ("P2", "P3"),
                ("P3", "P4"),
                ("P4", "P5"),
                ("P5", "P6"),
                ("P6", "JHS1"),
                ("JHS1", "JHS2"),
                ("JHS2", "JHS3"),
                ("SHS1", "SHS2"),
                ("SHS2", "SHS3"),
                ("SHTS1", "SHTS2"),
                ("SHTS2", "SHTS3"),
            },
        )

    def test_another_campus_is_refused(self):
        north = Campus.objects.create(name="North", code="NTH")
        south = Campus.objects.create(name="South", code="STH")
        source = self.make_class("P4A", "PRIMARY", 4, campus=north)
        target = self.make_class("P5A", "PRIMARY", 5, campus=south)
        self.make_student(source, campus=north)

        form = self.form(source, target)

        self.assertFalse(form.is_valid())
        self.assertIn("different campus", str(form.errors["target_class"]))
        with self.assertRaisesMessage(ValueError, "different campus"):
            promote_student_cohort(self.next_year, source, target, self.admin)


class ShtsBoardingTests(SchoolLevelFixture):
    def setUp(self):
        super().setUp()
        self.house = House.objects.create(name="Level House")
        self.dormitory = Dormitory.objects.create(
            house=self.house,
            name="Level Block",
            gender=Dormitory.GenderBlock.MALE,
            capacity=20,
        )
        self.room = self.dormitory.rooms.create(name="Room 1", capacity=8)
        self.boarders = {
            name: self.make_student(
                self.make_class(name, level, grade),
                residency=Student.ResidencyStatus.BOARDING,
                house=self.house,
                dormitory=self.dormitory,
                room=self.room,
            )
            for name, level, grade in (
                ("SHTS3AT", "SHTS", 3),
                ("SHTS2AT", "SHTS", 2),
                ("3AT", "SHS", 3),
                ("2OLD", "", None),
            )
        }

    def test_shts_boarders_are_placed_by_their_own_year(self):
        self.assertEqual(
            {name: student_form_key(s) for name, s in self.boarders.items()},
            {
                "SHTS3AT": "form3",
                "SHTS2AT": "form2",
                "3AT": "form3",
                "2OLD": "form2",
            },
        )

    def test_the_roster_counts_and_filters_shts_separately(self):
        self.client.force_login(self.admin)
        url = reverse("core:house_roster", args=[self.house.pk])

        page = self.client.get(url)
        room = page.context["house_rooms_summary"][0]
        self.assertEqual(
            (room.form3_count, room.form2_count, room.form1_count), (2, 2, 0)
        )
        self.assertContains(page, "(SHTS: 2)")

        for code, shown, hidden in (
            ("SHTS3", "SHTS3AT", "3AT"),
            ("SHS3", "3AT", "SHTS3AT"),
            ("SHS2", "2OLD", "SHTS2AT"),
        ):
            with self.subTest(code=code):
                filtered = self.client.get(url, {"form_level": code})
                self.assertContains(filtered, self.boarders[shown].full_name)
                self.assertNotContains(filtered, self.boarders[hidden].full_name)

    def test_the_house_list_counts_shts_boarders(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("core:house_list"))
        self.assertContains(page, "F3: 2")
        self.assertContains(page, "F2: 2")

    def test_the_room_picker_counts_shts_boarders(self):
        newcomer = self.make_student(
            self.make_class("1AT", "SHS", 1),
            residency=Student.ResidencyStatus.BOARDING,
            house=self.house,
            dormitory=self.dormitory,
        )
        form = BulkRoomAssignmentForm(
            {"dormitory": str(self.dormitory.pk)},
            house=self.house,
            students=[newcomer],
        )
        labels = [label for _value, label in form.fields["room"].choices]
        self.assertTrue(any("F3:2 F2:2 F1:0" in label for label in labels), labels)


class ClassEditorTests(SchoolLevelFixture):
    def test_editing_an_shts_class_keeps_it_shts(self):
        class_group = self.make_class("SHTS1AT", "SHTS", 1)
        self.client.force_login(self.admin)
        url = reverse("core:timetable_curriculum")

        page = self.client.get(url)
        self.assertContains(
            page, 'data-school_level="SHTS" data-grade_number="1"'
        )

        self.client.post(
            url,
            {
                "action": "save_class_group",
                "record_id": str(class_group.pk),
                "school_level": "SHTS",
                "grade_number": "2",
                "programme": str(self.programme.pk),
                "stream": "A",
                "campus": "",
            },
        )
        class_group.refresh_from_db()
        self.assertEqual(class_group.name, "SHTS2ATA")
        self.assertEqual(class_group.school_level, "SHTS")

    def test_a_request_without_a_level_does_not_turn_shts_into_shs(self):
        class_group = self.make_class("SHTS1AT", "SHTS", 1)
        form = ClassGroupForm(
            {"form_level": "2", "programme": self.programme.pk},
            instance=class_group,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().school_level, "SHTS")
        self.assertEqual(class_group.name, "SHTS2AT")


class ClassYearTests(SimpleTestCase):
    def test_every_level_and_year_has_exactly_one_stored_value(self):
        self.assertEqual(
            [year.cohort for year in ClassYear],
            [tuple(cohort) for cohort in school_cohorts(SchoolLevel.values)],
        )
        for cohort in school_cohorts(SchoolLevel.values):
            with self.subTest(cohort=cohort.code):
                year = ClassYear.parse(cohort.code)
                self.assertEqual(year.cohort, cohort)
                self.assertEqual(year.label, cohort.label)

    def test_shs_keeps_the_values_already_saved(self):
        self.assertEqual(ClassYear.parse("2"), ClassYear.SHS_2)
        self.assertEqual(ClassYear.parse("shs2").value, "2")

    def test_anything_else_is_refused(self):
        for value in (None, "", "4", "SHS", "P7", "SHS4", "JHS"):
            with self.subTest(value=value):
                self.assertIsNone(ClassYear.parse(value))


class ClassYearMessageTests(SchoolLevelFixture):
    """One guardian per class, in classes that all share a leading digit."""

    def setUp(self):
        super().setUp()
        self.phones = {}
        for number, (name, level, grade) in enumerate(
            (
                ("2AT1", "SHS", 2),
                ("2OLD", "", None),
                ("2AT-T", "SHTS", 2),
                ("2 Gold", "PRIMARY", 2),
                ("P4A", "PRIMARY", 4),
                ("JHS2A", "JHS", 2),
                ("KG2A", "KG", 2),
                ("Amber", "", None),
            )
        ):
            phone = f"+23324100010{number}"
            guardian = Guardian.objects.create(
                full_name=f"Guardian {name}",
                phone_number=phone,
                whatsapp_opt_in=True,
            )
            self.make_student(self.make_class(name, level, grade), guardian=guardian)
            self.phones[name] = phone

    def test_each_year_reaches_only_its_own_guardians(self):
        for form, names in (
            ("2", {"2AT1", "2OLD"}),
            ("SHS2", {"2AT1", "2OLD"}),
            ("SHTS2", {"2AT-T"}),
            ("P2", {"2 Gold"}),
            ("P4", {"P4A"}),
            ("JHS2", {"JHS2A"}),
            ("KG2", {"KG2A"}),
        ):
            with self.subTest(form=form):
                expected = {self.phones[name] for name in names}
                self.assertEqual(
                    set(
                        get_group_sms_recipients(
                            GroupSMSCampaign.Scope.FORM, form=form
                        )
                    ),
                    expected,
                )
                campaign = GroupSMSCampaign(
                    scope=GroupSMSCampaign.Scope.FORM,
                    form=ClassYear.parse(form).value,
                )
                self.assertEqual(
                    {
                        student.guardian.phone_number
                        for student in _group_campaign_students(campaign)
                    },
                    expected,
                )

    def test_a_year_that_does_not_exist_reaches_nobody(self):
        for form in ("", "4", "P7"):
            with self.subTest(form=form):
                with self.assertRaisesMessage(ValidationError, "Choose a class year"):
                    get_group_sms_recipients(GroupSMSCampaign.Scope.FORM, form=form)
                campaign = GroupSMSCampaign(
                    scope=GroupSMSCampaign.Scope.FORM, form=form
                )
                self.assertFalse(_group_campaign_students(campaign).exists())

    def test_the_form_offers_the_years_that_have_classes(self):
        self.assertEqual(
            list(GroupSMSForm().fields["form"].choices),
            [
                ("", "Choose a class year"),
                ("KG2", "KG 2"),
                ("P2", "Primary 2"),
                ("P4", "Primary 4"),
                ("JHS2", "JHS 2"),
                ("2", "SHS 2"),
                ("SHTS2", "SHTS 2"),
            ],
        )

    def test_the_form_accepts_both_ways_of_writing_an_shs_year(self):
        for value in ("2", "SHS2"):
            with self.subTest(value=value):
                form = GroupSMSForm(
                    {"scope": "form", "form": value, "message": "Hello"}
                )
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["form"], "2")

    def test_a_campaign_stores_and_names_its_year(self):
        campaign = create_group_sms_campaign(
            actor=self.admin,
            scope=GroupSMSCampaign.Scope.FORM,
            house=None,
            message="School closes on Friday.",
            form="SHTS2",
        )
        self.assertEqual(campaign.form, "SHTS2")
        self.assertEqual(campaign.recipient_count, 1)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("core:group_sms")), "SHTS 2")
        self.assertEqual(
            describe_recipient_group(GroupSMSCampaign.Scope.FORM, "P4"),
            "Primary 4 (all houses)",
        )

    def test_a_class_with_no_clear_year_is_counted_as_unreachable(self):
        self.assertEqual(count_unreachable_for_form(), 1)


class WeeklyPeriodTests(SchoolLevelFixture):
    def setUp(self):
        super().setUp()
        self.subject = Subject.objects.create(
            department=Department.objects.create(name="Mathematics", code="MTH"),
            name="Mathematics",
            code="MTH",
            default_weekly_slots=2,
        )

    def set_periods(self, form, slots):
        SubjectAllocation.objects.create(
            academic_year=self.year,
            subject=self.subject,
            form=form,
            required_slots=slots,
        )

    def periods(self, *class_groups):
        """What the capacity check and the generator each use for a class."""
        timetable, _created = TimeTable.objects.get_or_create(academic_year=self.year)
        if not timetable.timeslots.exists():
            configure_yearly_bell_schedule(timetable)
        TeacherClassification.objects.all().delete()
        teacher = get_user_model().objects.create_user(
            username=f"teacher-{get_user_model().objects.count()}",
            password="password123",
        )
        profile, _created = UserProfile.objects.update_or_create(
            user=teacher,
            defaults={"role": StaffRole.TEACHER},
        )
        for class_group in class_groups:
            TeacherClassification.objects.create(
                timetable=timetable,
                academic_year=self.year,
                teacher=profile,
                subject=self.subject,
                class_group=class_group,
            )
        classes = validate_timetable_capacity(timetable)["classes"]
        generator = GeneticTimetableGeneratorV2(self.year)
        found = {}
        for class_group in class_groups:
            slots, _strategy = generator._get_allocation_for(
                self.subject, class_group
            )
            self.assertEqual(classes[class_group.name]["allocated_subject_periods"], slots)
            found[class_group.name] = slots
        return found

    def test_each_year_uses_its_own_periods(self):
        classes = [
            self.make_class("2AT1", "SHS", 2),
            self.make_class("2OLD"),
            self.make_class("SHTS2AT", "SHTS", 2),
            self.make_class("P2A", "PRIMARY", 2),
            self.make_class("JHS2A", "JHS", 2),
        ]
        self.set_periods("2", 4)
        self.set_periods("P2", 5)
        self.assertEqual(
            self.periods(*classes),
            {"2AT1": 4, "2OLD": 4, "SHTS2AT": 4, "P2A": 5, "JHS2A": 2},
        )
        self.set_periods("SHTS2", 3)
        self.assertEqual(self.periods(*classes)["SHTS2AT"], 3)
        self.assertEqual(self.periods(*classes)["2AT1"], 4)

    def test_a_class_with_no_clear_year_uses_the_subject_default(self):
        self.set_periods("1", 4)
        self.assertEqual(weekly_period_years(self.make_class("Amber")), ())

    def test_the_form_offers_only_levels_the_school_runs(self):
        self.set_levels("JHS", "SHTS")
        offered = [value for value, _ in SubjectAllocationForm().fields["form"].choices]
        self.assertEqual(
            offered, ["", "JHS1", "JHS2", "JHS3", "SHTS1", "SHTS2", "SHTS3"]
        )

    def test_an_old_row_can_still_be_edited_after_its_level_is_switched_off(self):
        self.set_periods("2", 4)
        self.set_levels("SHTS")
        form = SubjectAllocationForm(
            {
                "academic_year": self.year.pk,
                "subject": self.subject.pk,
                "form": "2",
                "required_slots": 3,
            },
            instance=SubjectAllocation.objects.get(),
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_the_curriculum_page_saves_and_names_a_basic_year(self):
        self.client.force_login(self.admin)
        page = self.client.post(
            reverse("core:timetable_curriculum"),
            {
                "action": "save_allocation",
                "academic_year": str(self.year.pk),
                "subject": str(self.subject.pk),
                "form": "P4",
                "required_slots": "5",
            },
            follow=True,
        )
        self.assertContains(page, "Saved Primary 4 weekly periods for")
        self.assertEqual(SubjectAllocation.objects.get().form, "P4")


class TimetablePrintTests(SchoolLevelFixture):
    def setUp(self):
        super().setUp()
        for name, level, grade in (
            ("2AT1", "SHS", 2),
            ("SHTS2AT", "SHTS", 2),
            ("P2A", "PRIMARY", 2),
            ("P4A", "PRIMARY", 4),
        ):
            self.make_class(name, level, grade)
        self.client.force_login(self.admin)

    def printed(self, level):
        page = self.client.get(
            reverse("core:print_all_timetables"),
            {"scope": "classes", "level": level},
        )
        return [sheet["entity_title"] for sheet in page.context["sheets"]]

    def test_a_booklet_holds_one_level_and_year(self):
        for level, names in (
            ("2", ["2AT1"]),
            ("SHTS2", ["SHTS2AT"]),
            ("P2", ["P2A"]),
            ("P4", ["P4A"]),
            ("", ["2AT1", "P2A", "P4A", "SHTS2AT"]),
        ):
            with self.subTest(level=level):
                self.assertEqual(self.printed(level), names)

    def test_the_booklet_names_the_class_year(self):
        for level, label in (
            ("2", "SHS 2"),
            ("SHTS2", "SHTS 2"),
            ("P4", "Primary 4"),
        ):
            with self.subTest(level=level):
                page = self.client.get(
                    reverse("core:print_all_timetables"),
                    {"scope": "classes", "level": level},
                )
                self.assertContains(page, f"Scope: Classes · {label}</p>")
        page = self.client.get(
            reverse("core:print_all_timetables"), {"scope": "classes"}
        )
        self.assertContains(page, "Scope: Classes</p>")

    def test_the_dashboard_links_to_the_years_that_have_classes(self):
        page = self.client.get(reverse("core:timetable_dashboard"))
        self.assertEqual(
            [year.label for year in page.context["print_years"]],
            ["Primary 2", "Primary 4", "SHS 2", "SHTS 2"],
        )
        self.assertContains(page, "level=SHTS2")


class GradingTests(SchoolLevelFixture):
    SHS_CASES = (
        ("100", "A1"),
        ("80", "A1"),
        ("79.99", "B2"),
        ("70", "B2"),
        ("65", "B3"),
        ("60", "C4"),
        ("55", "C5"),
        ("50", "C6"),
        ("45", "D7"),
        ("40", "E8"),
        ("39.99", "F9"),
        ("0", "F9"),
    )

    def setUp(self):
        super().setUp()
        department = Department.objects.create(name="Mathematics", code="MATH")
        self.subject = Subject.objects.create(
            department=department, name="Mathematics", code="MATH"
        )
        self.client.force_login(self.admin)

    def grades(self, class_group, *scores):
        bands = grading_bands(class_group)
        return [grade_for_score(Decimal(score), bands)[0] for score in scores]

    def exam(self, class_group):
        assessment = Assessment.objects.create(
            academic_year=self.year,
            academic_term=AcademicTerm.objects.get(),
            class_group=class_group,
            subject=self.subject,
            classwork_percentage=Decimal("0"),
            exam_percentage=Decimal("100"),
        )
        return Examination.objects.create(assessment=assessment)

    def result(self, name, level, grade, score):
        """One student's saved result for a new class."""
        student = self.make_student(self.make_class(name, level, grade))
        exam = self.exam(student.class_group)
        record_exam_marks(exam, {student.pk: Decimal(score)})
        return TotalAssessment.objects.get(student=student)

    def add_scale(self, level, *bands):
        scale = GradingScale.objects.create(school_level=level)
        for grade, minimum in bands:
            GradeBand.objects.create(scale=scale, grade=grade, minimum_score=minimum)
        return scale

    def test_shs_results_are_unchanged(self):
        scores, expected = zip(*self.SHS_CASES)
        for name, level, grade in (
            ("1AT1", "SHS", 1),
            ("SHTS1AT", "SHTS", 1),
            ("2AT", "", None),
        ):
            class_group = self.make_class(name, level, grade)
            with self.subTest(name=name):
                self.assertEqual(self.grades(class_group, *scores), list(expected))
        # The same grades apply if a school deletes its scale.
        GradingScale.objects.all().delete()
        self.assertEqual(self.grades(class_group, *scores), list(expected))

    def test_a_school_can_change_the_shs_grades(self):
        GradeBand.objects.filter(grade="A1").update(minimum_score=75)
        for name, level in (("1AT1", "SHS"), ("SHTS1AT", "SHTS")):
            with self.subTest(level=level):
                self.assertEqual(
                    self.grades(self.make_class(name, level, 1), "75", "74.99"),
                    ["A1", "B2"],
                )
        self.assertEqual(
            self.grades(self.make_class("JHS1A", "JHS", 1), "75"), ["P"]
        )

    def test_jhs_uses_the_official_scale(self):
        self.assertEqual(
            self.grades(
                self.make_class("JHS1A", "JHS", 1),
                "80", "79.99", "68", "67.5", "54", "53.99", "40", "39.99", "0",
            ),
            ["HP", "P", "P", "AP", "AP", "D", "D", "E", "E"],
        )
        self.assertNotIn("JHS", GradingScale.Level.values)

    def test_kg_and_primary_show_scores_until_the_school_adds_grades(self):
        total = self.result("P4A", "PRIMARY", 4, "85")
        self.assertEqual((total.grade, total.remarks), ("", ""))
        self.assertEqual(total.total_score, Decimal("85.00"))
        self.assertEqual(self.grades(self.make_class("KG1A", "KG", 1), "85"), [""])

        page = self.client.get(
            reverse("core:student_report_card", args=[total.student_id])
        )
        self.assertContains(page, "85.00")
        self.assertNotContains(page, ">Grade</th>")
        sheet = self.client.get(
            reverse("core:class_broadsheet", args=[total.student.class_group_id])
        )
        self.assertContains(sheet, "85.00")
        self.assertNotContains(sheet, "85.00 (")

        self.add_scale("PRIMARY", ("Gold", 70), ("Silver", 0))
        recalculate_total_assessments(total.assessment)
        total.refresh_from_db()
        self.assertEqual(total.grade, "Gold")
        self.assertEqual(self.grades(self.make_class("KG2A", "KG", 2), "85"), [""])

    def test_an_unlabelled_class_has_no_grades_in_a_primary_school(self):
        class_group = self.make_class("3 Gold", programme=None)
        self.set_levels("PRIMARY")
        self.assertEqual(self.grades(class_group, "85"), [""])

    def test_old_jhs_grades_are_corrected_unless_the_gradebook_is_locked(self):
        get_user_model().objects.filter(pk=self.admin.pk).update(is_superuser=True)
        self.admin.refresh_from_db()
        for name, locked, expected in (("JHS1A", False, "P"), ("JHS1B", True, "B2")):
            total = self.result(name, "JHS", 1, "75")
            TotalAssessment.objects.filter(pk=total.pk).update(grade="B2")
            # The caller's copy still says unlocked, as in the API lock switch.
            assessment = total.assessment
            set_assessment_lock_state(assessment, locked=locked, actor=self.admin)
            recalculate_total_assessments(assessment)
            total.refresh_from_db()
            with self.subTest(locked=locked):
                self.assertEqual(total.grade, expected)

    def test_only_jhs_report_cards_can_hide_the_class_position(self):
        results = {
            level: self.result(name, level, 1, "75")
            for name, level in (
                ("JHS1A", "JHS"),
                ("P1A", "PRIMARY"),
                ("1AT1", "SHS"),
            )
        }
        for allowed in (True, False):
            school = SchoolConfiguration.objects.get(pk=1)
            school.show_jhs_class_position = allowed
            school.save()
            cache.clear()
            for level, total in results.items():
                with self.subTest(allowed=allowed, level=level):
                    url = reverse("core:student_report_card", args=[total.student_id])
                    page = self.client.get(url)
                    shown = ">Position</th>" in page.content.decode()
                    self.assertEqual(shown, allowed or level != "JHS")
                    pdf = self.client.get(url, {"format": "pdf"})
                    self.assertEqual(pdf["Content-Type"], "application/pdf")

    def test_only_jhs_report_cards_explain_their_grades(self):
        # SHS schools choose their own letters, which may match the JHS ones.
        GradeBand.objects.filter(grade="B2").update(grade="P")
        for name, level, explained in (
            ("JHS1A", "JHS", True),
            ("1AT1", "SHS", False),
            ("P1A", "PRIMARY", False),
        ):
            total = self.result(name, level, 1, "75")
            page = self.client.get(
                reverse("core:student_report_card", args=[total.student_id])
            )
            with self.subTest(level=level):
                self.assertEqual("Grades:" in page.content.decode(), explained)
                if explained:
                    self.assertContains(
                        page,
                        "HP = Highly Proficient (80 and above), "
                        "P = Proficient (68–79), "
                        "AP = Approaching Proficiency (54–67), "
                        "D = Developing (40–53), "
                        "E = Emerging (39 and below).",
                    )

    def test_an_older_jhs_card_has_no_key_for_its_shs_grades(self):
        total = self.result("JHS1A", "JHS", 1, "75")
        TotalAssessment.objects.filter(pk=total.pk).update(grade="B2")
        card = get_student_terminal_report_card(
            student=total.student, academic_year=self.year
        )
        self.assertTrue(card["show_grades"])
        self.assertEqual(card["grade_key"], [])

    def test_a_card_follows_the_class_the_marks_were_earned_in(self):
        total = self.result("JHS3A", "JHS", 3, "75")
        SchoolConfiguration.objects.update(show_jhs_class_position=False)
        cache.clear()
        student = total.student
        student.class_group = self.make_class("1AT1", "SHS", 1)
        student.programme = self.programme
        student.save()
        card = get_student_terminal_report_card(
            student=student, academic_year=self.year
        )
        self.assertFalse(card["show_position"])

    def test_a_scale_must_cover_every_score(self):
        get_user_model().objects.filter(pk=self.admin.pk).update(
            is_superuser=True, is_staff=True
        )
        self.client.force_login(
            get_user_model().objects.get(pk=self.admin.pk)
        )

        def add(*bands):
            data = {
                "school_level": "KG",
                "bands-TOTAL_FORMS": len(bands),
                "bands-INITIAL_FORMS": 0,
            }
            for index, (grade, minimum) in enumerate(bands):
                data[f"bands-{index}-grade"] = grade
                data[f"bands-{index}-minimum_score"] = minimum
            return self.client.post(reverse("admin:core_gradingscale_add"), data)

        self.assertContains(add(("Good", 50)), "Add a lowest grade that starts at 0")
        self.assertContains(add(), "Add a lowest grade that starts at 0")
        self.assertFalse(GradingScale.objects.filter(school_level="KG").exists())
        self.assertEqual(add(("Good", 50), ("Fair", 0)).status_code, 302)
        self.assertEqual(
            self.grades(self.make_class("KG1A", "KG", 1), "50", "49"), ["Good", "Fair"]
        )


class MixedCalendarTests(SchoolLevelFixture):
    """Primary follows terms while SHS 1 follows semesters, both active."""

    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        AcademicTerm.objects.all().delete()
        self.primary_term = self.make_term("1", "PRIMARY", self.year, days_ago=100)
        self.semester = self.make_term("SEM1", "SHS1", self.year, days_ago=2)
        self.house = House.objects.create(name="Mixed House")
        dormitory = Dormitory.objects.create(
            house=self.house, name="Mixed Block", gender="M", capacity=10
        )
        placed = {"residency": "Boarding", "house": self.house, "dormitory": dormitory}
        # Basic pupils cannot board (D24), so this is a placement from before that rule.
        self.pupil = self.make_student(self.make_class("P4A", "PRIMARY", 4))
        Student.objects.filter(pk=self.pupil.pk).update(**placed)
        self.pupil.refresh_from_db()
        self.senior = self.make_student(self.make_class("1AT1", "SHS", 1), **placed)
        self.expected = {
            self.pupil: self.primary_term,
            self.senior: self.semester,
        }
        self.client.force_login(self.admin)

    def make_term(self, term, level, year, days_ago):
        return AcademicTerm.objects.create(
            academic_year=year,
            term=term,
            level=level,
            start_date=self.today - timedelta(days=days_ago),
            end_date=self.today + timedelta(days=60),
            is_current=True,
        )

    def add_last_year(self):
        """An older term that was never switched off, with one incident."""
        old_year = AcademicYear.objects.create(
            start_date=self.today - timedelta(days=700),
            end_date=self.today - timedelta(days=400),
        )
        old_term = self.make_term("1", "JHS", old_year, days_ago=600)
        record = DisciplinaryRecord.objects.create(
            student=self.pupil, offense="Old incident", action_taken="Warning"
        )
        DisciplinaryRecord.objects.filter(pk=record.pk).update(academic_term=old_term)
        return old_term

    def add_incidents(self):
        for student in self.expected:
            DisciplinaryRecord.objects.create(
                student=student, offense="Lateness", action_taken="Warning"
            )

    def tiles(self, report):
        return {label: value for label, value, _tone in report["kpi_tiles"]}

    def test_each_web_incident_uses_the_students_own_term(self):
        for student, term in self.expected.items():
            with self.subTest(student=student.class_group.name):
                response = self.client.post(
                    reverse("core:incident_create"),
                    {
                        "student": str(student.pk),
                        "offense": "Lateness",
                        "severity": "Minor",
                        "action_taken": "Warning",
                    },
                )
                self.assertRedirects(response, reverse("core:conduct_list"))
                self.assertEqual(
                    DisciplinaryRecord.objects.get(student=student).academic_term, term
                )

    def test_a_web_incident_needs_an_active_term(self):
        AcademicTerm.objects.update(is_current=False)
        response = self.client.post(
            reverse("core:incident_create"),
            {
                "student": str(self.pupil.pk),
                "offense": "Lateness",
                "severity": "Minor",
                "action_taken": "Warning",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(DisciplinaryRecord.objects.exists())

    def api_headers(self):
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "levels-admin", "password": "password123"},
            content_type="application/json",
        )
        return auth(response.json()["data"]["token"])

    def test_each_mobile_incident_uses_the_students_own_term(self):
        headers = self.api_headers()
        for student, term in self.expected.items():
            with self.subTest(student=student.class_group.name):
                response = self.client.post(
                    "/api/v1/conduct/",
                    {
                        "student_id": str(student.pk),
                        "offense": "Lateness",
                        "severity": "Minor",
                        "action_taken": "Warning",
                    },
                    content_type="application/json",
                    HTTP_IDEMPOTENCY_KEY=f"mixed-{student.pk}",
                    **headers,
                )
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(
                    response.json()["data"]["academic_term"]["id"], str(term.pk)
                )

    def confirmed_absence(self, session, student):
        entry = RollCallEntry.objects.create(
            session=session, student=student, status=RollCallEntry.Status.ABSENT
        )
        follow_up = RollCallAbsenceFollowUp.objects.create(entry=entry)
        RollCallAbsenceFollowUp.objects.filter(pk=follow_up.pk).update(
            status=RollCallAbsenceFollowUp.Status.CONFIRMED,
            resolution_note="Checked",
        )
        return entry

    def test_a_missed_roll_call_uses_the_students_own_term(self):
        session = RollCallSession.objects.create(house=self.house, date=self.today)
        entries = {
            student: self.confirmed_absence(session, student)
            for student in self.expected
        }
        for student, term in self.expected.items():
            with self.subTest(student=student.class_group.name):
                record, created = convert_absence_to_disciplinary_record(
                    entries[student]
                )
                self.assertTrue(created)
                self.assertEqual(record.academic_term, term)

    def test_a_roll_call_from_a_closed_term_is_still_refused(self):
        session = RollCallSession.objects.create(house=self.house, date=self.today)
        entry = self.confirmed_absence(session, self.pupil)
        AcademicTerm.objects.filter(pk=session.academic_term_id).update(
            is_current=False
        )
        entry = RollCallEntry.objects.get(pk=entry.pk)
        with self.assertRaises(ValidationError):
            convert_absence_to_disciplinary_record(entry)
        self.assertFalse(DisciplinaryRecord.objects.exists())

    def test_the_conduct_page_counts_every_active_term(self):
        self.add_incidents()
        old_term = self.add_last_year()
        page = self.client.get(reverse("core:conduct_list"), {"period": "current"})
        self.assertEqual(page.context["total_incidents"], 2)
        self.assertEqual(page.context["total_matching"], 2)
        self.assertContains(page, "Current Terms (")
        self.assertContains(page, "Semester 1 [SHS 1], Term 1 [Primary]")

        for term in self.expected.values():
            page = self.client.get(
                reverse("core:conduct_list"), {"period": f"term:{term.pk}"}
            )
            self.assertEqual(page.context["total_matching"], 1)
            self.assertEqual(page.context["period_term_id"], term.pk)
        page = self.client.get(
            reverse("core:conduct_list"), {"period": f"term:{old_term.pk}"}
        )
        self.assertEqual(page.context["total_matching"], 1)

    def test_boarding_totals_cover_every_active_term(self):
        self.add_incidents()
        self.add_last_year()
        url = reverse("core:boarding_kpi")
        for params, incidents, selected in (
            ({}, 2, "active"),
            ({"section1_page": "1"}, 2, "active"),
            ({"term": "active", "date_from": "", "date_to": ""}, 2, "active"),
            ({"term": "active", "date_from": str(self.today + timedelta(1))}, 0, "active"),
            ({"term": str(self.semester.pk)}, 1, str(self.semester.pk)),
            ({"term": ""}, 3, ""),
        ):
            with self.subTest(params=params):
                page = self.client.get(url, params)
                self.assertEqual(
                    self.tiles(page.context["report"])["Active incidents"], incidents
                )
                self.assertEqual(
                    page.context["report_filters"]["term"].value(), selected
                )
                self.assertContains(page, "All active terms")
        printed = self.client.get(url, {"print": "1"})
        self.assertContains(printed, "Semester 1 [SHS 1], Term 1 [Primary]")

    def test_the_boarding_export_covers_every_active_term(self):
        self.add_incidents()
        for params in ({"format": "csv"}, {"format": "csv", "term": "active"}):
            with patch(
                "core.services.report_export.export_report_response"
            ) as export:
                export.return_value = HttpResponse("ok")
                self.client.get(reverse("core:boarding_kpi_export"), params)
            report = export.call_args.args[0]
            with self.subTest(params=params):
                self.assertEqual(self.tiles(report)["Active incidents"], 2)
                self.assertIn(
                    "Semester 1 [SHS 1]",
                    export.call_args.kwargs["filters"]["academic_term"],
                )

    def test_mobile_boarding_totals_cover_every_active_term(self):
        self.add_incidents()
        self.add_last_year()
        headers = self.api_headers()
        for params, incidents in (({}, 2), ({"term": str(self.semester.pk)}, 1)):
            response = self.client.get(
                "/api/v1/reports/boarding-kpi/", params, **headers
            )
            self.assertEqual(response.status_code, 200, response.content)
            with self.subTest(params=params):
                self.assertEqual(
                    self.tiles(response.json()["data"])["Active incidents"], incidents
                )

    def test_a_single_calendar_school_sees_no_new_choice(self):
        self.semester.delete()
        for params in ({}, {"term": "active"}):
            page = self.client.get(reverse("core:boarding_kpi"), params)
            with self.subTest(params=params):
                self.assertEqual(
                    page.context["report_filters"]["term"].value(),
                    str(self.primary_term.pk),
                )
                self.assertNotContains(page, "All active terms")
        page = self.client.get(reverse("core:conduct_list"))
        self.assertContains(page, "Current Term (")

    def test_the_reports_page_names_every_active_term(self):
        page = self.client.get(reverse("core:reports"))
        self.assertContains(page, "Active Terms:")
        self.assertContains(page, "Semester 1 [SHS 1], Term 1 [Primary]")

    def test_last_years_terms_count_only_when_this_year_has_none(self):
        old_term = self.add_last_year()
        self.assertEqual(
            active_academic_terms(), [self.semester, self.primary_term]
        )
        AcademicTerm.objects.exclude(pk=old_term.pk).delete()
        self.assertEqual(active_academic_terms(), [old_term])
        with self.assertRaises(ValidationError):
            get_active_academic_term(self.pupil)
        self.assertEqual(describe_terms([]), "")

    def test_a_past_pass_check_uses_each_students_own_term(self):
        at = timezone.now() - timedelta(days=4)
        for student, term in self.expected.items():
            exeat = Exeat.objects.create(
                student=self.senior,
                exeat_type=Exeat.ExeatType.TOWN,
                reason="Errand",
                destination="Town",
                expected_departure=timezone.now() + timedelta(hours=1),
                expected_return=timezone.now() + timedelta(hours=3),
            )
            # A Primary pass can only be one left from before the level rule.
            Exeat.objects.filter(pk=exeat.pk).update(
                student=student,
                academic_term=term,
                status=Exeat.Status.APPROVED,
                expected_departure=at - timedelta(hours=1),
                expected_return=at + timedelta(hours=1),
            )
        # SHS 1 began two days ago, but Primary was already in session.
        states = {
            row["id"]: row["pass_status"]["state"]
            for row in lookup_teacher_students(self.superuser(), "Level", at=at)
        }
        self.assertEqual(
            states, {self.pupil.pk: "awaiting_exit", self.senior.pk: "unavailable"}
        )
        AcademicTerm.objects.update(start_date=self.today - timedelta(days=2))
        with self.assertRaises(ValidationError):
            validate_lookup_at(at)

    def superuser(self):
        return get_user_model().objects.create_superuser(
            username="mixed-super", password="password123"
        )
