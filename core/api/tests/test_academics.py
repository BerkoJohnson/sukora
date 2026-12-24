"""Mobile API tests for the timetable and class/lesson attendance endpoints."""
import json
from datetime import time, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import auth, create_staff, create_student
from core.models import (
    AcademicTerm,
    Assessment,
    ClassAttendance,
    ClassAttendanceRecord,
    Department,
    DisciplinaryCode,
    ExamMark,
    Examination,
    FormMasterAssignment,
    LessonAttendance,
    LessonAttendanceRecord,
    Period,
    Schedule,
    StaffRole,
    Student,
    Subject,
    TeacherClassification,
    TeacherIncidentReport,
    TimeSlot,
    TimeTable,
)
from core.test_campus_access_control import CampusScopeBaseTestCase, issue_token


class AcademicsApiTestCase(CampusScopeBaseTestCase):
    """Class A has two ordinary students and one (student_a) in the sick bay."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.present = cls.student_a_legacy
        cls.other = create_student(
            "CMP-A-003",
            full_name="Zara North",
            house=cls.house_a,
            dormitory=cls.dorm_a,
            room=cls.room_a,
            class_group=cls.class_a,
            programme=cls.programme,
            guardian=cls.guardian,
        )
        cls.teacher = create_staff("api_teacher", role=StaffRole.TEACHER)
        cls.other_teacher = create_staff("api_teacher_2", role=StaffRole.TEACHER)
        cls.form_master = create_staff("api_form_master", role=StaffRole.FORM_MASTER)
        cls.hod = create_staff("api_hod", role=StaffRole.HOD)
        cls.other_hod = create_staff("api_hod_2", role=StaffRole.HOD)
        cls.head = create_staff("api_head", role=StaffRole.ACADEMIC_HEAD)
        cls.head_a = create_staff("api_head_a", role=StaffRole.ACADEMIC_HEAD)
        cls.head_a.profile.campus = cls.campus_a
        cls.head_a.profile.save(update_fields=["campus"])
        cls.subject = Subject.objects.create(
            name="API Physics",
            code="APHY",
            department=Department.objects.create(
                name="API Science", code="ASCI", head=cls.hod.profile
            ),
        )
        Department.objects.create(name="API Arts", code="AART", head=cls.other_hod.profile)
        TeacherClassification.objects.create(
            academic_year=cls.year,
            teacher=cls.teacher.profile,
            class_group=cls.class_a,
            subject=cls.subject,
        )
        FormMasterAssignment.objects.create(
            academic_year=cls.year,
            class_group=cls.class_a,
            teacher=cls.form_master.profile,
        )
        cls.today = timezone.localdate()

    def setUp(self):
        cache.clear()
        self._tokens = {}

    def _auth(self, user):
        # One sign-in per user keeps the loops under the login rate limit.
        if user.pk not in self._tokens:
            self._tokens[user.pk] = issue_token(user)
        return auth(self._tokens[user.pk])

    def _class_path(self, class_group=None):
        return f"academics/classes/{(class_group or self.class_a).pk}/attendance/"

    def _lesson_path(self, class_group=None):
        class_group = class_group or self.class_a
        return f"academics/classes/{class_group.pk}/subjects/{self.subject.pk}/attendance/"

    def _get(self, path, user, **params):
        return self.client.get(f"/api/v1/{path}", params, **self._auth(user))

    def _post(self, path, user, payload):
        return self.client.post(
            f"/api/v1/{path}",
            data=json.dumps(payload),
            content_type="application/json",
            **self._auth(user),
        )

    def _full(self, present="Present", other="Absent", **extra):
        return {
            "entries": {str(self.present.pk): present, str(self.other.pk): other},
            **extra,
        }

    def _rows(self, response):
        self.assertEqual(response.status_code, 200, response.content)
        return {row["full_name"]: row for row in response.json()["data"]["rows"]}


class ClassAttendanceApiTests(AcademicsApiTestCase):
    def test_read_shows_the_register_and_summary(self):
        response = self._get(self._class_path(), self.form_master)
        rows = self._rows(response)
        self.assertEqual(rows[self.present.full_name]["status"], "Present")
        self.assertFalse(rows[self.present.full_name]["locked"])
        self.assertEqual(rows[self.student_a.full_name]["status"], "Infirmary")
        self.assertTrue(rows[self.student_a.full_name]["locked"])
        data = response.json()["data"]
        self.assertFalse(data["is_marked"])
        self.assertEqual(data["summary"]["total"], 3)
        self.assertEqual(data["summary"]["infirmary"], 1)

    def test_only_form_master_and_academic_leadership_may_read(self):
        for user, expected in (
            (self.form_master, 200),
            (self.head, 200),
            (self.admin, 200),
            (self.superuser, 200),
            (self.teacher, 403),
            (self.other_teacher, 403),
        ):
            with self.subTest(user=user.username):
                self.assertEqual(
                    self._get(self._class_path(), user).status_code, expected
                )

    def test_only_the_form_master_may_save(self):
        for user in (self.head, self.admin, self.teacher):
            with self.subTest(user=user.username):
                response = self._post(self._class_path(), user, self._full())
                self.assertEqual(response.status_code, 403)
        self.assertFalse(ClassAttendance.objects.exists())

    def test_save_matches_the_web_register(self):
        response = self._post(
            self._class_path(),
            self.form_master,
            self._full(remarks={str(self.other.pk): "No message"}, notes="Morning"),
        )
        self.assertEqual(response.status_code, 200, response.content)
        register = ClassAttendance.objects.get()
        self.assertEqual(register.marked_by, self.form_master.profile)
        self.assertEqual(register.academic_term, self.term)
        self.assertEqual(register.notes, "Morning")
        saved = {
            record.student_id: record
            for record in ClassAttendanceRecord.objects.filter(attendance=register)
        }
        self.assertEqual(saved[self.present.pk].status, "Present")
        self.assertEqual(saved[self.other.pk].status, "Absent")
        self.assertEqual(saved[self.other.pk].remarks, "No message")
        self.assertEqual(saved[self.student_a.pk].status, "Infirmary")

        rows = self._rows(self._get(self._class_path(), self.form_master))
        self.assertEqual(rows[self.other.full_name]["status"], "Absent")
        self.client.force_login(self.form_master)
        page = self.client.get(reverse("core:form_master_dashboard"))
        self.assertContains(page, "No message")

    def test_api_reads_a_register_saved_on_the_web(self):
        self.client.force_login(self.form_master)
        self.client.post(
            reverse("core:form_master_dashboard"),
            {
                "action": "save_class_attendance",
                "class_group": str(self.class_a.pk),
                "attendance_date": self.today.isoformat(),
                f"status_{self.present.pk}": "Late",
                f"status_{self.other.pk}": "Present",
            },
        )
        rows = self._rows(self._get(self._class_path(), self.form_master))
        self.assertEqual(rows[self.present.full_name]["status"], "Late")

    def test_saving_again_updates_the_same_register_and_keeps_notes(self):
        self._post(self._class_path(), self.form_master, self._full(notes="Keep me"))
        self._post(self._class_path(), self.form_master, self._full(other="Late"))
        register = ClassAttendance.objects.get()
        self.assertEqual(register.notes, "Keep me")
        self.assertEqual(
            ClassAttendanceRecord.objects.get(
                attendance=register, student=self.other
            ).status,
            "Late",
        )

    def test_invalid_saves_are_refused_and_change_nothing(self):
        only_one = {"entries": {str(self.present.pk): "Present"}}
        unknown = self._full()
        unknown["entries"][str(self.student_b.pk)] = "Present"
        for label, payload in (
            ("empty", {}),
            ("missing student", only_one),
            ("other class", unknown),
            ("malformed id", {"entries": {**self._full()["entries"], "abc": "Present"}}),
            ("bad status", self._full(other="Sleeping")),
            ("entries not a map", {"entries": ["Present"]}),
            ("remarks not a map", self._full(remarks="late")),
            ("long remark", self._full(remarks={str(self.other.pk): "x" * 201})),
            ("long notes", self._full(notes="x" * 201)),
            ("bad date", self._full(date="23/12/2026")),
            (
                "future date",
                self._full(date=(self.today + timedelta(days=1)).isoformat()),
            ),
        ):
            with self.subTest(case=label):
                response = self._post(self._class_path(), self.form_master, payload)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.json()["error"]["code"], "validation_error")
        self.assertFalse(ClassAttendance.objects.exists())

    def test_missing_student_is_named_in_the_error(self):
        response = self._post(
            self._class_path(),
            self.form_master,
            {"entries": {str(self.present.pk): "Present"}},
        )
        self.assertIn(str(self.other.pk), response.json()["error"]["fields"]["entries"][0])

    def test_save_needs_an_active_term(self):
        AcademicTerm.objects.update(is_current=False)
        response = self._post(self._class_path(), self.form_master, self._full())
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(ClassAttendance.objects.exists())

    def test_campus_limited_head_cannot_open_another_campus(self):
        self.assertEqual(self._get(self._class_path(), self.head_a).status_code, 200)
        other = self._get(self._class_path(self.class_b), self.head_a)
        self.assertEqual(other.status_code, 404)


class LessonAttendanceApiTests(AcademicsApiTestCase):
    def test_read_access(self):
        for user, expected in (
            (self.teacher, 200),
            (self.form_master, 200),
            (self.hod, 200),
            (self.head, 200),
            (self.admin, 200),
            (self.other_teacher, 403),
            (self.other_hod, 403),
        ):
            with self.subTest(user=user.username):
                self.assertEqual(
                    self._get(self._lesson_path(), user).status_code, expected
                )
        other = self._get(self._lesson_path(self.class_b), self.head_a)
        self.assertEqual(other.status_code, 404)

    def test_only_the_assigned_teacher_may_save(self):
        for user in (
            self.other_teacher,
            self.form_master,
            self.hod,
            self.head,
            self.admin,
        ):
            with self.subTest(user=user.username):
                response = self._post(self._lesson_path(), user, self._full())
                self.assertEqual(response.status_code, 403)
        self.assertFalse(LessonAttendance.objects.exists())

    def test_save_is_visible_to_leadership_and_on_the_web(self):
        response = self._post(
            self._lesson_path(), self.teacher, self._full(topic="Waves")
        )
        self.assertEqual(response.status_code, 200, response.content)
        lesson = LessonAttendance.objects.get()
        self.assertEqual(lesson.teacher, self.teacher.profile)
        self.assertEqual(lesson.academic_term, self.term)
        self.assertEqual(lesson.topic_taught, "Waves")
        self.assertEqual(
            LessonAttendanceRecord.objects.get(
                attendance=lesson, student=self.student_a
            ).status,
            "Excused",
        )
        rows = self._rows(self._get(self._lesson_path(), self.head))
        self.assertEqual(rows[self.other.full_name]["status"], "Absent")
        self.assertTrue(rows[self.student_a.full_name]["locked"])

        self.client.force_login(self.teacher)
        page = self.client.get(
            reverse("core:lesson_attendance", args=[self.class_a.pk, self.subject.pk])
        )
        self.assertContains(page, "Waves")

    def test_saving_again_keeps_details_from_the_web_register(self):
        timetable, period = _timetable_with_period(self.year)
        LessonAttendance.objects.create(
            academic_year=self.year,
            academic_term=self.term,
            class_group=self.class_a,
            subject=self.subject,
            teacher=self.teacher.profile,
            date=self.today,
            period=period,
            topic_taught="Optics",
            remarks="Lab day",
        )
        response = self._post(self._lesson_path(), self.teacher, self._full())
        self.assertEqual(response.status_code, 200, response.content)
        lesson = LessonAttendance.objects.get()
        self.assertEqual(
            (lesson.period, lesson.topic_taught, lesson.remarks),
            (period, "Optics", "Lab day"),
        )

    def test_incomplete_and_future_saves_are_refused(self):
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        for label, payload in (
            ("empty", {}),
            ("missing", {"entries": {str(self.present.pk): "Present"}}),
            ("class-only status", self._full(other="OnExeat")),
            ("long topic", self._full(topic="x" * 201)),
            ("future", self._full(date=tomorrow)),
        ):
            with self.subTest(case=label):
                response = self._post(self._lesson_path(), self.teacher, payload)
                self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(LessonAttendance.objects.exists())


def _timetable_with_period(year, day=Period.Day.MONDAY):
    timetable, _ = TimeTable.objects.get_or_create(academic_year=year)
    slot, _ = TimeSlot.objects.get_or_create(
        timetable=timetable,
        order=1,
        defaults={"label": "1ST", "start": time(8, 0), "end": time(8, 40)},
    )
    period, _ = Period.objects.get_or_create(timetable=timetable, timeslot=slot, day=day)
    return timetable, period


class GradebookLockApiTests(AcademicsApiTestCase):
    def test_the_reply_gives_the_new_lock_state(self):
        assessment = Assessment.objects.create(
            academic_year=self.year,
            academic_term=AcademicTerm.objects.get(
                academic_year=self.year, is_current=True
            ),
            class_group=self.class_a,
            subject=self.subject,
        )
        Assessment.objects.update(
            classwork_percentage=0,
            exam_percentage=100,
            submitted_at=timezone.now(),
            submitted_by=self.teacher,
        )
        exam = Examination.objects.create(assessment=assessment, title="Exam")
        for student in Student.objects.filter(class_group=self.class_a):
            ExamMark.objects.create(examination=exam, student=student, score=50)
        path = (
            f"academics/classes/{self.class_a.pk}/subjects/{self.subject.pk}"
            "/assessments/"
        )
        for locked in (True, False):
            with self.subTest(locked=locked):
                response = self._post(
                    path, self.head, {"is_locked": locked, "reason": "Recount"}
                )
                self.assertEqual(response.status_code, 200, response.content)
                assessment.refresh_from_db()
                self.assertIs(assessment.is_locked, locked)
                self.assertIs(response.json()["data"]["is_locked"], locked)


class TimetableApiTests(AcademicsApiTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Friday sorts before Monday alphabetically.
        for day, class_group, teacher in (
            (Period.Day.FRIDAY, cls.class_a, cls.teacher),
            (Period.Day.MONDAY, cls.class_a, cls.teacher),
            (Period.Day.WEDNESDAY, cls.class_b, cls.other_teacher),
        ):
            timetable, period = _timetable_with_period(cls.year, day)
            Schedule.objects.create(
                timetable=timetable,
                class_group=class_group,
                period=period,
                subject=cls.subject,
                teacher=teacher.profile,
            )

    def _slots(self, user, **params):
        response = self._get("academics/timetable/", user, **params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]["slots"]

    def test_teacher_sees_own_lessons_in_weekday_order(self):
        slots = self._slots(self.teacher)
        self.assertEqual([slot["day"] for slot in slots], ["Monday", "Friday"])
        self.assertEqual(
            (slots[0]["start_time"], slots[0]["end_time"]), ("08:00", "08:40")
        )
        self.assertEqual(slots[0]["class_group"]["name"], self.class_a.name)

    def test_leadership_is_limited_to_its_campus(self):
        days = [slot["day"] for slot in self._slots(self.head)]
        self.assertEqual(days, ["Monday", "Wednesday", "Friday"])
        self.assertEqual(
            {slot["class_group"]["name"] for slot in self._slots(self.head_a)},
            {self.class_a.name},
        )
        class_b = str(self.class_b.pk)
        self.assertEqual(self._slots(self.head_a, class_group_id=class_b), [])
        self.assertEqual(len(self._slots(self.head, class_group_id=class_b)), 1)


class IncidentReferralApiTests(AcademicsApiTestCase):
    def setUp(self):
        cache.clear()
        self.code = DisciplinaryCode.objects.create(name="API Lateness", code="ALATE")

    def _refer(self, student):
        return self.client.post(
            "/api/v1/academics/conduct/referrals/",
            data=json.dumps(
                {
                    "student_id": str(student.pk),
                    "code_id": str(self.code.pk),
                    "description": "Late to class",
                }
            ),
            content_type="application/json",
            **auth(issue_token(self.teacher)),
        )

    def test_the_lesson_register_follows_subject_choices(self):
        from core.models import StudentSubjectChoice

        StudentSubjectChoice.objects.create(
            academic_year=self.year, student=self.other, subject=self.subject
        )
        path = f"academics/classes/{self.class_a.pk}/subjects/{self.subject.pk}/attendance/"
        response = self.client.get(
            f"/api/v1/{path}", **auth(issue_token(self.teacher))
        )
        self.assertEqual(response.status_code, 200, response.content)
        names = {row["full_name"] for row in response.json()["data"]["rows"]}
        self.assertIn(self.present.full_name, names)
        self.assertNotIn(self.other.full_name, names)

    def test_referral_errors_are_reported_clearly(self):
        Student.objects.filter(pk=self.other.pk).update(
            status=Student.EnrollmentStatus.WITHDRAWN
        )
        with patch(
            "core.api.views.academics.Student.objects", Student.all_objects
        ):
            response = self._refer(self.other)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "validation_error")
        self.assertIn("student", response.json()["error"]["fields"])

        with patch(
            "core.api.views.academics.submit_teacher_incident",
            side_effect=PermissionDenied("Only active teaching staff may refer."),
        ):
            response = self._refer(self.present)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json()["error"]["message"], "Only active teaching staff may refer."
        )
        self.assertFalse(TeacherIncidentReport.objects.exists())
