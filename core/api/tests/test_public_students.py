import json
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
)
from core.models import (
    AcademicTerm,
    Exeat,
    ExeatMovement,
    HouseMaster,
    MovementConcernReport,
    SchoolConfiguration,
    StaffRole,
)


@override_settings(TENANCY_ENABLED=False)
class PublicStudentPassApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        guardian = create_guardian()
        self.house = create_house()
        self.student = create_student(
            "PUBLIC-API-001",
            full_name="Private Student Name",
            guardian=guardian,
            house=self.house,
        )
        self.admin = create_staff(
            "public-pass-admin",
            role=StaffRole.ADMIN,
            senior=True,
        )
        self.approver = HouseMaster.objects.get(user=self.admin)
        self.path = f"/api/v1/public/students/{self.student.public_token}/pass/"

    def _post(self, payload):
        return self.client.post(
            self.path,
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_public_status_does_not_expose_student_or_exeat_identity(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            response.json()["data"],
            {
                "movement_authorized": False,
                "approved_exeat_active": False,
                "departure_recorded": False,
                "pass_expired": False,
            },
        )
        self.assertNotIn("Private Student Name", response.content.decode())
        self.assertNotIn("PUBLIC-API-001", response.content.decode())
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        self.assertIn("no-store", response["Cache-Control"])

    def test_status_uses_shared_active_pass_and_departure_logic(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=AcademicTerm.objects.get(is_current=True),
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Family visit",
            destination="Accra",
            expected_departure=now - timedelta(minutes=5),
            expected_return=now + timedelta(hours=2),
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )

        before_departure = self.client.get(self.path).json()["data"]
        self.assertEqual(
            before_departure,
            {
                "movement_authorized": False,
                "approved_exeat_active": True,
                "departure_recorded": False,
                "pass_expired": False,
            },
        )

        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now,
            departure_recorded_by="Gate Officer",
        )
        after_departure = self.client.get(self.path).json()["data"]
        self.assertEqual(
            after_departure,
            {
                "movement_authorized": True,
                "approved_exeat_active": True,
                "departure_recorded": True,
                "pass_expired": False,
            },
        )

    def test_overdue_pass_is_expired_but_reports_still_attach_to_it(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=AcademicTerm.objects.get(is_current=True),
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Family visit",
            destination="Accra",
            expected_departure=now - timedelta(hours=5),
            expected_return=now - timedelta(hours=1),
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )
        ExeatMovement.objects.create(
            exeat=exeat,
            actual_departure=now - timedelta(hours=4),
            departure_recorded_by="Gate Officer",
        )

        response = self.client.get(self.path)

        self.assertEqual(
            response.json()["data"],
            {
                "movement_authorized": False,
                "approved_exeat_active": True,
                "departure_recorded": True,
                "pass_expired": True,
            },
        )
        self.assertNotIn("Private Student Name", response.content.decode())
        self._post({"details": "Seen in town after the pass ended."})
        self.assertEqual(MovementConcernReport.objects.get().exeat, exeat)

    def test_public_report_uses_existing_form_and_attaches_active_exeat(self):
        now = timezone.now()
        exeat = Exeat.objects.create(
            student=self.student,
            academic_term=AcademicTerm.objects.get(is_current=True),
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Family visit",
            destination="Accra",
            expected_departure=now - timedelta(minutes=5),
            expected_return=now + timedelta(hours=2),
            status=Exeat.Status.APPROVED,
            approved_by=self.approver,
        )

        response = self._post({"details": "No departure was observed."})

        self.assertEqual(response.status_code, 201, response.content)
        report = MovementConcernReport.objects.get()
        self.assertEqual(report.student, self.student)
        self.assertEqual(report.exeat, exeat)
        self.assertEqual(report.details, "No departure was observed.")
        self.assertEqual(report.status, MovementConcernReport.Status.OPEN)
        self.assertNotIn("Private Student Name", response.content.decode())

    def test_public_report_validates_payload_and_rate_limits_posts(self):
        invalid = self._post({"details": ""})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("details", invalid.json()["error"]["fields"])

        unexpected = self._post({"details": "Concern", "student_id": "forged"})
        self.assertEqual(unexpected.status_code, 400)
        self.assertIn("student_id", unexpected.json()["error"]["fields"])

    @override_settings(PUBLIC_REPORT_RATE_LIMIT=1)
    @patch("core.api.views.public_students.is_rate_limited", side_effect=[False, True])
    def test_public_report_is_rate_limited(self, _rate_limited):
        first = self._post({"details": "First concern."})
        self.assertEqual(first.status_code, 201, first.content)

        limited = self._post({"details": "Second concern."})
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(
            limited["Retry-After"],
            str(settings.PUBLIC_REPORT_RATE_WINDOW),
        )

    def test_feature_disabled_public_pass_returns_json_forbidden(self):
        with override_settings(TENANCY_ENABLED=True), patch(
            "core.api.views.public_students.feature_enabled",
            return_value=False,
        ):
            response = self.client.get(self.path)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "feature_unavailable")

    def test_a_basic_pupil_has_no_public_pass(self):
        school = SchoolConfiguration.get_solo()
        school.enabled_levels = ["PRIMARY"]
        school.save()

        self.assertEqual(self.client.get(self.path).status_code, 404)
        self.assertEqual(self._post({"details": "Seen outside."}).status_code, 404)
        self.assertFalse(MovementConcernReport.objects.exists())

    def test_expired_or_unknown_public_tokens_are_not_found(self):
        self.student.public_token_expires_at = timezone.now() - timedelta(seconds=1)
        self.student.save(update_fields=["public_token_expires_at"])

        expired = self.client.get(self.path)
        unknown = self.client.get(
            "/api/v1/public/students/00000000-0000-0000-0000-000000000001/pass/"
        )

        self.assertEqual(expired.status_code, 404)
        self.assertEqual(unknown.status_code, 404)
        self.assertIn("error", expired.json())
