import json
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings

from core.api.tests.factories import create_house, create_school, create_staff
from core.api.views.reports import print_report, sms_delivery_detail
from core.models import APIAccessToken, SMSDelivery, StaffRole


@override_settings(TENANCY_ENABLED=False)
class ReportsApiParityTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.house = create_house("Report House")
        self.admin = create_staff("report-admin", role=StaffRole.ADMIN)
        self.hm = create_staff(
            "report-hm", role=StaffRole.HOUSEMASTER, house=self.house
        )
        self.factory = RequestFactory()
        self.tokens = {}

    def _request(self, user, view, query="", *args):
        raw_token = self.tokens.get(user.pk)
        if raw_token is None:
            _token, raw_token = APIAccessToken.issue(user)
            self.tokens[user.pk] = raw_token
        request = self.factory.get(
            f"/api/v1/test/{query}",
            HTTP_AUTHORIZATION=f"Bearer {raw_token}",
        )
        return view(request, *args)

    def _body(self, response):
        return json.loads(response.content)

    def test_sms_delivery_detail_requires_admin_and_returns_delivery_trace(self):
        delivery = SMSDelivery.objects.create(
            event_type=SMSDelivery.EventType.GROUP,
            recipient_name="Guardian",
            phone_number="+233240000001",
            message="Boarding update",
            status=SMSDelivery.Status.FAILED,
            last_error="Gateway unavailable",
            provider_reference="provider-123",
            attempts=2,
            dedupe_key=f"test-delivery-{uuid4()}",
        )

        forbidden = self._request(
            self.hm,
            sms_delivery_detail,
            "",
            delivery.pk,
        )
        self.assertEqual(forbidden.status_code, 403, forbidden.content)

        response = self._request(
            self.admin,
            sms_delivery_detail,
            "",
            delivery.pk,
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = self._body(response)["data"]
        self.assertEqual(data["status"], SMSDelivery.Status.FAILED)
        self.assertEqual(data["provider_reference"], "provider-123")
        self.assertEqual(data["last_error"], "Gateway unavailable")
        self.assertEqual(data["attempts"], 2)

    @patch("core.api.views.reports.get_house_scope")
    def test_sms_delivery_detail_can_be_limited_to_a_house(self, house_scope):
        house_scope.return_value = self.house
        delivery = SMSDelivery.objects.create(
            event_type=SMSDelivery.EventType.GROUP,
            phone_number="+233240000001",
            message="Boarding update",
            dedupe_key=f"test-delivery-{uuid4()}",
        )
        response = self._request(self.admin, sms_delivery_detail, "", delivery.pk)
        self.assertEqual(response.status_code, 404)

    @patch("core.services.reports.get_detailed_report")
    def test_printable_json_returns_unpaginated_report_rows(self, get_report):
        get_report.return_value = {
            "title": "Housing Report",
            "headers": ("House", "Boarders"),
            "rows": [("A", 2), ("B", 3)],
            "sections": [
                {"title": "Additional", "headers": ("Name",), "rows": [("C",)]}
            ],
        }

        response = self._request(
            self.admin,
            print_report,
            "?report=housing&format=json",
        )

        self.assertEqual(response.status_code, 200, response.content)
        data = self._body(response)["data"]
        self.assertEqual(data["record_count"], 3)
        self.assertEqual(len(data["rows"]), 2)
        self.assertEqual(len(data["sections"][0]["rows"]), 1)
        get_report.assert_called_once()

    @patch("core.services.report_export.export_report_response")
    @patch("core.services.reports.get_detailed_report")
    def test_printable_pdf_uses_audited_export_service(
        self, get_report, export_response
    ):
        report = {"title": "Housing Report", "headers": ("House",), "rows": [("A",)]}
        get_report.return_value = report
        export_response.return_value = HttpResponse(
            b"%PDF-1.4", content_type="application/pdf"
        )

        response = self._request(
            self.admin,
            print_report,
            "?report=housing&format=pdf",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        export_response.assert_called_once()
        self.assertEqual(export_response.call_args.kwargs["file_format"], "pdf")
        self.assertEqual(export_response.call_args.kwargs["actor"], self.admin)
