import json

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core.api.tests.factories import (
    auth,
    create_school,
    create_staff,
    login,
    token_from,
)
from core.models import AuditEvent, ScheduledReportEmail, StaffRole


@override_settings(TENANCY_ENABLED=False)
class ScheduledReportEmailApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.admin = create_staff("report-admin", role=StaffRole.ADMIN)
        self.admin.email = "admin@example.test"
        self.admin.save(update_fields=("email",))
        self.other_admin = create_staff("other-report-admin", role=StaffRole.ADMIN)
        self.other_admin.email = "other@example.test"
        self.other_admin.save(update_fields=("email",))
        housemaster = create_staff("report-housemaster", role=StaffRole.HOUSEMASTER)
        housemaster.email = "housemaster@example.test"
        housemaster.save(update_fields=("email",))
        create_staff("report-gate-officer", role=StaffRole.GATE_OFFICER)

    def _token(self, username):
        return token_from(login(self.client, username))

    def _post(self, username, path, payload, **headers):
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            **auth(self._token(username)),
            **headers,
        )

    def test_list_only_returns_subscriptions_owned_by_current_staff_account(self):
        own = ScheduledReportEmail.objects.create(
            user=self.admin,
            report_type=ScheduledReportEmail.ReportType.HOUSING,
            frequency=ScheduledReportEmail.Frequency.DAILY,
            next_run_at=timezone.now(),
        )
        ScheduledReportEmail.objects.create(
            user=self.other_admin,
            report_type=ScheduledReportEmail.ReportType.ATTENDANCE,
            frequency=ScheduledReportEmail.Frequency.DAILY,
            next_run_at=timezone.now(),
        )

        response = self.client.get(
            "/api/v1/reports/scheduled-emails/",
            **auth(self._token("report-admin")),
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            [item["id"] for item in response.json()["data"]],
            [str(own.pk)],
        )
        self.assertEqual(response.json()["pagination"]["total"], 1)

    def test_subscribe_is_audited_owned_and_idempotent(self):
        token = self._token("report-admin")
        payload = {
            "report_type": ScheduledReportEmail.ReportType.HOUSING,
            "frequency": ScheduledReportEmail.Frequency.WEEKLY,
            "weekday": str(ScheduledReportEmail.Weekday.WEDNESDAY),
            "send_at": "08:00",
            "file_format": ScheduledReportEmail.FileFormat.XLSX,
        }

        response = self.client.post(
            "/api/v1/reports/scheduled-emails/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="weekly-housing",
        )

        self.assertEqual(response.status_code, 201, response.content)
        subscription = ScheduledReportEmail.objects.get()
        self.assertEqual(subscription.user, self.admin)
        self.assertEqual(subscription.file_format, ScheduledReportEmail.FileFormat.XLSX)
        self.assertGreater(subscription.next_run_at, timezone.now())
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="ScheduledReportEmail",
                target_id=str(subscription.pk),
                actor=self.admin,
            ).exists()
        )

        replay = self.client.post(
            "/api/v1/reports/scheduled-emails/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="weekly-housing",
        )

        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(ScheduledReportEmail.objects.count(), 1)
        self.assertEqual(
            AuditEvent.objects.filter(target_type="ScheduledReportEmail").count(),
            1,
        )

    def test_subscribe_reactivates_and_updates_existing_schedule(self):
        subscription = ScheduledReportEmail.objects.create(
            user=self.admin,
            report_type=ScheduledReportEmail.ReportType.HOUSING,
            frequency=ScheduledReportEmail.Frequency.WEEKLY,
            weekday=ScheduledReportEmail.Weekday.MONDAY,
            send_at="07:00",
            file_format=ScheduledReportEmail.FileFormat.CSV,
            next_run_at=timezone.now(),
            is_active=False,
            last_error="Previous delivery failed.",
        )

        response = self._post(
            "report-admin",
            "/api/v1/reports/scheduled-emails/",
            {
                "report_type": ScheduledReportEmail.ReportType.HOUSING,
                "frequency": ScheduledReportEmail.Frequency.WEEKLY,
                "weekday": str(ScheduledReportEmail.Weekday.FRIDAY),
                "send_at": "09:30",
                "file_format": ScheduledReportEmail.FileFormat.XLSX,
            },
        )

        self.assertEqual(response.status_code, 200, response.content)
        subscription.refresh_from_db()
        self.assertTrue(subscription.is_active)
        self.assertEqual(subscription.weekday, ScheduledReportEmail.Weekday.FRIDAY)
        self.assertEqual(subscription.send_at.strftime("%H:%M"), "09:30")
        self.assertEqual(subscription.file_format, ScheduledReportEmail.FileFormat.XLSX)
        self.assertEqual(subscription.last_error, "")
        self.assertEqual(ScheduledReportEmail.objects.count(), 1)

    def test_weekly_subscription_requires_weekday_and_rejects_recipient_address(self):
        missing_weekday = self._post(
            "report-admin",
            "/api/v1/reports/scheduled-emails/",
            {
                "report_type": ScheduledReportEmail.ReportType.HOUSING,
                "frequency": ScheduledReportEmail.Frequency.WEEKLY,
                "send_at": "09:30",
                "file_format": ScheduledReportEmail.FileFormat.CSV,
            },
        )
        self.assertEqual(missing_weekday.status_code, 400)
        self.assertIn("weekday", missing_weekday.json()["error"]["fields"])

        external_recipient = self._post(
            "report-admin",
            "/api/v1/reports/scheduled-emails/",
            {
                "report_type": ScheduledReportEmail.ReportType.HOUSING,
                "frequency": ScheduledReportEmail.Frequency.DAILY,
                "send_at": "09:30",
                "file_format": ScheduledReportEmail.FileFormat.CSV,
                "email": "external@example.test",
            },
        )
        self.assertEqual(external_recipient.status_code, 400)
        self.assertFalse(ScheduledReportEmail.objects.exists())

    def test_subscribe_requires_staff_email_and_deactivate_is_owner_scoped(self):
        self.admin.email = ""
        self.admin.save(update_fields=("email",))
        no_email = self._post(
            "report-admin",
            "/api/v1/reports/scheduled-emails/",
            {
                "report_type": ScheduledReportEmail.ReportType.HOUSING,
                "frequency": ScheduledReportEmail.Frequency.DAILY,
                "send_at": "07:00",
                "file_format": ScheduledReportEmail.FileFormat.CSV,
            },
        )
        self.assertEqual(no_email.status_code, 400)
        self.assertIn("email", no_email.json()["error"]["fields"])

        subscription = ScheduledReportEmail.objects.create(
            user=self.other_admin,
            report_type=ScheduledReportEmail.ReportType.HOUSING,
            frequency=ScheduledReportEmail.Frequency.DAILY,
            next_run_at=timezone.now(),
        )
        path = (
            f"/api/v1/reports/scheduled-emails/{subscription.pk}/deactivate/"
        )
        forbidden_owner = self._post("report-admin", path, {})
        self.assertEqual(forbidden_owner.status_code, 404)
        subscription.refresh_from_db()
        self.assertTrue(subscription.is_active)

        deactivated = self._post("other-report-admin", path, {})
        self.assertEqual(deactivated.status_code, 200, deactivated.content)
        subscription.refresh_from_db()
        self.assertFalse(subscription.is_active)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="ScheduledReportEmail",
                target_id=str(subscription.pk),
                actor=self.other_admin,
            ).exists()
        )

    def test_report_role_can_subscribe_but_gate_officer_cannot(self):
        allowed = self._post(
            "report-housemaster",
            "/api/v1/reports/scheduled-emails/",
            {
                "report_type": ScheduledReportEmail.ReportType.HOUSING,
                "frequency": ScheduledReportEmail.Frequency.DAILY,
                "send_at": "07:00",
                "file_format": ScheduledReportEmail.FileFormat.CSV,
            },
        )
        self.assertEqual(allowed.status_code, 201, allowed.content)

        disallowed = self._post(
            "report-housemaster",
            "/api/v1/reports/scheduled-emails/",
            {
                "report_type": ScheduledReportEmail.ReportType.STAFF_ACTIVITY,
                "frequency": ScheduledReportEmail.Frequency.DAILY,
                "send_at": "07:00",
                "file_format": ScheduledReportEmail.FileFormat.CSV,
            },
        )
        self.assertEqual(disallowed.status_code, 400)
        self.assertEqual(
            disallowed.json()["error"]["code"],
            "validation_error",
        )
        self.assertIn(
            "report_type",
            disallowed.json()["error"]["fields"],
        )

        forbidden = self.client.get(
            "/api/v1/reports/scheduled-emails/",
            **auth(self._token("report-gate-officer")),
        )
        self.assertEqual(forbidden.status_code, 403)
