"""Web integration for teacher-owned reports and house-scoped review."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import DisciplinaryCode, DisciplinaryRecord, House, HouseMaster, Programme, StaffRole, Student, UserProfile
from core.testing import create_active_calendar


class TeacherReportWebTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_active_calendar()
        cls.teacher = cls.user("report-teacher", StaffRole.TEACHER)
        cls.other_teacher = cls.user("other-report-teacher", StaffRole.TEACHER)
        cls.housemaster_user = cls.user("report-housemaster", StaffRole.HOUSEMASTER)
        cls.other_housemaster = cls.user("other-report-housemaster", StaffRole.HOUSEMASTER)
        cls.senior = cls.user("report-senior", StaffRole.SENIOR_HOUSEMASTER)
        cls.house = House.objects.create(name="Report House")
        other_house = House.objects.create(name="Other Report House")
        for user, house, staff_id in ((cls.housemaster_user, cls.house, "REPORT-HM"), (cls.other_housemaster, other_house, "OTHER-REPORT-HM")):
            HouseMaster.objects.create(user=user, full_name=user.username, staff_id=staff_id, house=house, phone_number="+233201234567")
        cls.student = Student.objects.create(
            full_name="Report Student", admission_no="REP-001", index_number="REP-IDX-001",
            gender=Student.Gender.MALE, residency=Student.ResidencyStatus.DAY,
            programme=Programme.objects.create(name="Report Science", code="RSCI"), house=cls.house,
        )
        cls.minor = DisciplinaryCode.objects.create(code="T-MINOR", name="Class lateness", severity="Minor", default_action="Verbal warning")
        cls.major = DisciplinaryCode.objects.create(code="T-MAJOR", name="Serious classroom incident", severity="Major", default_action="Leadership review")

    @classmethod
    def user(cls, username, role):
        user = get_user_model().objects.create_user(username, password="test-password")
        UserProfile.objects.update_or_create(user=user, defaults={"role": role})
        return user

    def setUp(self):
        self.client.force_login(self.teacher)

    def submit(self, *, actor=None, code=None):
        from core.services.teacher_conduct import submit_teacher_incident
        return submit_teacher_incident(actor=actor or self.teacher, student=self.student,
                                       code=code or self.major, description="Observed during afternoon class.")

    def test_teacher_dashboard_links_to_lookup_and_own_reports(self):
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/teacher/students/"')
        self.assertContains(response, 'href="/teacher/incidents/"')
        self.assertNotContains(response, 'href="/conduct/"')
        self.assertNotContains(response, "Student records, new exeat requests, and conduct entry are not enabled")
        self.assertEqual(response.context["user_role_display"], "Teacher")
        self.assertContains(response, "Teacher Dashboard | SUKORA")

    def test_create_page_supports_student_preselection(self):
        response = self.client.get("/teacher/incidents/new/", {"student_id": self.student.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, 'name="code"')
        self.assertContains(response, 'name="description"')
        self.assertNotContains(response, 'name="severity"')
        self.assertNotContains(response, 'name="action_taken"')

    def test_category_choices_explain_severity_and_configured_action(self):
        response = self.client.get("/teacher/incidents/new/", {"student_id": self.student.pk})
        self.assertContains(response, "Class lateness — Minor — Verbal warning")
        self.assertContains(response, "Serious classroom incident — Major — Leadership review")

    def test_dashboard_counts_only_own_reports_and_navigation_stays_scoped(self):
        self.submit()
        self.submit(code=self.minor)
        self.submit(actor=self.other_teacher)
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.context["teacher_report_count"], 2)
        self.assertEqual(response.context["teacher_pending_report_count"], 1)
        self.assertEqual(response.context["teacher_recorded_report_count"], 1)
        self.assertTrue(response.context["can_submit_teacher_incident"])
        self.assertFalse(response.context["can_review_teacher_incidents"])
        self.assertFalse(response.context["can_view_conduct"])
        self.client.force_login(self.housemaster_user)
        response = self.client.get("/teacher/incidents/")
        self.assertTrue(response.context["can_review_teacher_incidents"])
        self.assertFalse(response.context["can_submit_teacher_incident"])
        self.assertNotContains(response, 'href="/teacher/incidents/new/"')

    def test_minor_post_uses_configured_action_and_authenticated_author(self):
        response = self.client.post("/teacher/incidents/new/", {
            "student": self.student.pk, "code": self.minor.pk,
            "description": "Late to class", "severity": "Critical",
            "action_taken": "UNAUTHORIZED_SANCTION", "reported_by": self.other_teacher.pk,
        })
        self.assertEqual(response.status_code, 302)
        from core.models import TeacherIncidentReport
        report = TeacherIncidentReport.objects.get()
        self.assertEqual(report.reported_by, self.teacher)
        self.assertEqual(report.severity, "Minor")
        self.assertEqual(report.status, "recorded")
        self.assertEqual(report.disciplinary_record.action_taken, "Verbal warning")

    def test_major_post_awaits_review_without_official_discipline(self):
        response = self.client.post("/teacher/incidents/new/", {
            "student": self.student.pk, "code": self.major.pk, "description": "Serious incident observed",
            "severity": "Minor", "status": "recorded",
        })
        self.assertEqual(response.status_code, 302)
        from core.models import TeacherIncidentReport
        self.assertEqual(TeacherIncidentReport.objects.get().status, "pending")
        self.assertEqual(DisciplinaryRecord.objects.count(), 0)

    def test_invalid_post_preserves_student_and_description(self):
        response = self.client.post("/teacher/incidents/new/", {
            "student": self.student.pk, "description": "Keep my account of the incident", "code": "not-a-code",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, "Keep my account of the incident")
        self.assertTrue(response.context["form"].errors)
        self.assertContains(response, 'id="id_code_error"')

    def test_review_validation_errors_are_associated_with_fields(self):
        report = self.submit()
        self.client.force_login(self.housemaster_user)
        response = self.client.post(reverse("core:teacher_incident_detail", args=[report.pk]), {
            "decision": "recorded", "decision_notes": "", "action_taken": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-describedby="id_decision_notes_error"')
        self.assertContains(response, 'id="id_decision_notes_error"')
        self.assertContains(response, 'id="id_action_taken_error"')

    def test_inactive_and_malformed_student_ids_do_not_create_records(self):
        Student.objects.filter(pk=self.student.pk).update(status=Student.EnrollmentStatus.COMPLETED)
        for student_id in (str(self.student.pk), "not-a-uuid"):
            response = self.client.post("/teacher/incidents/new/", {
                "student": student_id, "code": self.minor.pk, "description": "Should not be saved",
            })
            self.assertIn(response.status_code, (200, 400, 404))
            self.assertTrue(response.status_code != 200 or response.context["form"].errors)
        from core.models import TeacherIncidentReport
        self.assertFalse(TeacherIncidentReport.objects.exists())

    def test_teacher_cannot_open_or_review_another_teachers_report(self):
        own = self.submit()
        other = self.submit(actor=self.other_teacher)
        response = self.client.get("/teacher/incidents/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, str(own.pk))
        self.assertNotContains(response, str(other.pk))
        self.assertEqual(self.client.get(reverse("core:teacher_incident_detail", args=[other.pk])).status_code, 404)
        response = self.client.post(reverse("core:teacher_incident_detail", args=[own.pk]), {
            "decision": "recorded", "decision_notes": "Self decision", "action_taken": "Suspension",
        })
        self.assertEqual(response.status_code, 403)
        own.refresh_from_db()
        self.assertEqual(own.status, "pending")
        self.assertFalse(DisciplinaryRecord.objects.exists())

    def test_housemaster_reviews_only_own_house_and_decision_reaches_teacher(self):
        report = self.submit()
        url = reverse("core:teacher_incident_detail", args=[report.pk])
        self.client.force_login(self.other_housemaster)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {"decision": "dismissed", "decision_notes": "Wrong house"}).status_code, 404)
        self.client.force_login(self.housemaster_user)
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, {"decision": "recorded", "decision_notes": "Reviewed with witnesses", "action_taken": "Written warning"})
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, "recorded")
        self.client.force_login(self.teacher)
        detail = self.client.get(url)
        self.assertContains(detail, "Written warning")
        self.assertContains(detail, "Reviewed with witnesses")
        self.assertNotContains(detail, 'name="decision"')

    def test_dismissal_and_duplicate_review_do_not_create_discipline(self):
        report = self.submit()
        self.client.force_login(self.senior)
        url = reverse("core:teacher_incident_detail", args=[report.pk])
        self.assertEqual(self.client.post(url, {"decision": "dismissed", "decision_notes": "Report not substantiated"}).status_code, 302)
        response = self.client.post(url, {"decision": "recorded", "decision_notes": "Duplicate review", "action_taken": "Detention"})
        self.assertIn(response.status_code, (200, 400, 409))
        self.assertFalse(DisciplinaryRecord.objects.exists())

    def test_report_pagination_and_filters_remain_teacher_scoped(self):
        own_ids = {self.submit().pk for _ in range(22)}
        other = self.submit(actor=self.other_teacher)
        parameters = {"q": "Report Student", "status": "pending"}
        first = self.client.get("/teacher/incidents/", parameters)
        second = self.client.get("/teacher/incidents/", {**parameters, "page": 2})
        self.assertEqual(first.context["reports_page"].paginator.count, 22)
        self.assertEqual(len(first.context["reports_page"]), 20)
        self.assertEqual(len(second.context["reports_page"]), 2)
        shown = {report.pk for response in (first, second) for report in response.context["reports_page"]}
        self.assertEqual(shown, own_ids)
        self.assertNotIn(other.pk, shown)
        from html import unescape
        self.assertIn('href="?q=Report+Student&status=pending&page=2"', unescape(first.content.decode()))
        self.assertIn("no-store", first["Cache-Control"])
        self.assertEqual(len(self.client.get("/teacher/incidents/", {"status": "recorded"}).context["reports_page"]), 0)

    def test_report_pages_reject_unassigned_role_and_require_csrf(self):
        report = self.submit()
        from django.test import Client
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.teacher)
        self.assertEqual(csrf_client.post("/teacher/incidents/new/", {}).status_code, 403)
        self.client.force_login(self.user("unassigned-reporter", StaffRole.UNASSIGNED))
        for path in ("/teacher/incidents/", "/teacher/incidents/new/", reverse("core:teacher_incident_detail", args=[report.pk])):
            self.assertEqual(self.client.get(path).status_code, 302)
