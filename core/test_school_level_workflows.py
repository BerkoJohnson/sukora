"""Promotion, year-end and boarding rules for every school level."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.forms import BulkRoomAssignmentForm, ClassGroupForm, StudentPromotionForm
from core.models import (
    AcademicTerm,
    AcademicYear,
    AdmissionApplication,
    Campus,
    ClassGroup,
    Dormitory,
    House,
    Programme,
    SchoolConfiguration,
    SchoolLevel,
    StaffRole,
    Student,
    StudentProgressionRecord,
    UserProfile,
)
from core.services.placement import student_form_key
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
