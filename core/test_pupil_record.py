"""Tests for the cumulative record card (D51)."""

from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import create_school, create_staff, create_student
from core.models import (
    AcademicTerm,
    AcademicYear,
    Assessment,
    ClassAttendance,
    ClassAttendanceRecord,
    ClassGroup,
    CocurricularActivity,
    Department,
    PastResult,
    PupilYearNote,
    StaffRole,
    Student,
    Subject,
    TotalAssessment,
    get_user_profile,
)
from core.services import pupil_record


class PupilRecordTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_school()
        cls.year = AcademicYear.objects.get(is_current=True)
        cls.term = AcademicTerm.objects.get(is_current=True)
        cls.admin = create_staff("pr-admin", role=StaffRole.ADMIN)
        cls.teacher = create_staff("pr-class", role=StaffRole.FORM_MASTER)
        cls.stranger = create_staff("pr-other", role=StaffRole.TEACHER)
        cls.classroom = ClassGroup.objects.create(
            name="P4", form_master=get_user_profile(cls.teacher)
        )
        cls.pupil = create_student("PR-1", full_name="Adwoa Nyarko")
        Student.objects.filter(pk=cls.pupil.pk).update(class_group=cls.classroom)
        cls.pupil.refresh_from_db()
        department = Department.objects.create(name="General", code="GEN")
        cls.maths = Subject.objects.create(
            name="Mathematics", code="MATH", department=department
        )

    def setUp(self):
        cache.clear()

    def mark(self, score, term=None):
        assessment = Assessment.objects.create(
            academic_year=self.year,
            academic_term=term or self.term,
            class_group=self.classroom,
            subject=self.maths,
        )
        return TotalAssessment.objects.create(
            assessment=assessment, student=self.pupil, total_score=Decimal(score)
        )

    def past(self, term, score, subject="Mathematics", year=None):
        return PastResult.objects.create(
            student=self.pupil,
            academic_year=year or pupil_record.year_label(self.year.name),
            term=term,
            subject_name=subject,
            score=Decimal(score),
        )

    def card(self, year=None):
        label = pupil_record.year_label(self.year.name)
        return pupil_record.cumulative_card(self.pupil, year or label)

    def attend(self, days_ago, status):
        attendance = ClassAttendance.objects.create(
            class_group=self.classroom,
            academic_year=self.year,
            academic_term=self.term,
            date=timezone.localdate() - timedelta(days=days_ago),
        )
        ClassAttendanceRecord.objects.create(
            attendance=attendance, student=self.pupil, status=status
        )


class CardTests(PupilRecordTestCase):
    def test_the_final_grade_is_the_rounded_average_of_the_terms(self):
        self.mark("70")
        self.past(2, "75")
        self.past(3, "78")

        row = self.card()["subjects"][0]

        self.assertEqual(row["subject"], "Mathematics")
        self.assertEqual(row["terms"], [Decimal("70"), Decimal("75"), Decimal("78")])
        self.assertEqual(row["final"], 74)

    def test_a_mark_entered_here_wins_over_a_typed_one(self):
        self.past(1, "40", subject="mathematics")
        self.mark("65")

        rows = self.card()["subjects"]

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["terms"][0], Decimal("65"))

    def test_attendance_is_counted_from_the_class_register(self):
        statuses = ClassAttendanceRecord.Status
        for days_ago, status in enumerate(
            [statuses.PRESENT, statuses.LATE, statuses.ABSENT, statuses.EXCUSED]
        ):
            self.attend(days_ago, status)

        attendance = self.card()["attendance"]

        self.assertEqual(
            attendance,
            {"total": 4, "present": 2, "absent": 1, "other": 1, "percentage": 50},
        )

    def test_every_year_with_something_to_show_is_listed(self):
        self.past(1, "60", year="2024/2025")

        self.assertEqual(
            pupil_record.years_for(self.pupil),
            [pupil_record.year_label(self.year.name), "2024/2025"],
        )
        self.assertEqual(self.card("2024/2025")["subjects"][0]["final"], 60)


class PageTests(PupilRecordTestCase):
    def open(self, user, name="pupil_record", **query):
        self.client.force_login(user)
        return self.client.get(
            reverse(f"core:{name}", args=[self.pupil.pk]), query
        )

    def post(self, user, action, **data):
        self.client.force_login(user)
        return self.client.post(
            reverse("core:pupil_record_action", args=[self.pupil.pk, action]),
            {"year": pupil_record.year_label(self.year.name), **data},
        )

    def test_the_class_teacher_and_the_administrator_open_the_card(self):
        self.mark("81")
        for user in (self.teacher, self.admin):
            with self.subTest(user.username):
                response = self.open(user)
                self.assertContains(response, "Cumulative record card")
                self.assertContains(response, "Adwoa Nyarko")
                self.assertContains(response, "Mathematics")

    def test_another_teacher_cannot(self):
        self.assertEqual(self.open(self.stranger).status_code, 403)
        self.assertEqual(
            self.post(self.stranger, "conduct", conduct_comment="x").status_code, 403
        )
        self.assertFalse(PupilYearNote.objects.exists())

    def test_the_teacher_writes_a_conduct_comment(self):
        self.post(self.teacher, "conduct", conduct_comment="Helps others.")
        self.post(self.teacher, "conduct", conduct_comment="Very helpful.")

        note = PupilYearNote.objects.get()
        self.assertEqual(note.conduct_comment, "Very helpful.")
        self.assertContains(self.open(self.teacher), "Very helpful.")

    def test_activities_can_be_added_and_removed(self):
        self.post(
            self.teacher, "add-activity", activity="Football", participation="Captain"
        )
        activity = CocurricularActivity.objects.get()
        self.assertContains(self.open(self.teacher), "Captain")

        self.post(self.teacher, "remove-activity", activity_id=str(activity.pk))

        self.assertFalse(CocurricularActivity.objects.exists())

    def test_a_year_that_is_not_a_year_falls_back_to_the_current_one(self):
        response = self.open(self.teacher, year="<script>")

        self.assertEqual(
            response.context["year"], pupil_record.year_label(self.year.name)
        )

    def test_the_list_shows_a_teacher_their_own_class_only(self):
        create_student("PR-2", full_name="Yaw Elsewhere")
        self.client.force_login(self.teacher)

        response = self.client.get(reverse("core:pupil_records"))

        self.assertContains(response, "Adwoa Nyarko")
        self.assertNotContains(response, "Yaw Elsewhere")

    def test_a_class_teacher_with_no_class_yet_sees_an_empty_list(self):
        self.client.force_login(
            create_staff("pr-unplaced", role=StaffRole.FORM_MASTER)
        )

        response = self.client.get(reverse("core:pupil_records"))

        self.assertContains(response, "No pupils to show.")

    def test_a_teacher_with_no_class_has_no_list(self):
        self.client.force_login(self.stranger)

        self.assertEqual(
            self.client.get(reverse("core:pupil_records")).status_code, 403
        )
