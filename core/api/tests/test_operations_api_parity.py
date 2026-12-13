import json
from datetime import timedelta

from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from core.api.tests.factories import create_school, create_staff
from core.api.views.campus_care import gate_visitors_bulk_checkout
from core.models import APIAccessToken, GateVisitorLog, StaffRole


@override_settings(TENANCY_ENABLED=False)
class OperationsApiParityTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.gate = create_staff("bulk-gate", role=StaffRole.GATE_OFFICER)
        self.factory = RequestFactory()
        _token, self.raw_token = APIAccessToken.issue(self.gate)

    def _post(self, payload, **headers):
        request = self.factory.post(
            "/api/v1/gate/visitors/bulk-checkout/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.raw_token}",
            **headers,
        )
        return gate_visitors_bulk_checkout(request)

    def _body(self, response):
        return json.loads(response.content)

    def _visitor(self, name, checked_in_at, *, checked_out_at=None):
        return GateVisitorLog.objects.create(
            visitor_name=name,
            visitor_phone="+233200000001",
            purpose="Visiting",
            checked_in_at=checked_in_at,
            checked_out_at=checked_out_at,
        )

    def test_bulk_checkout_can_limit_to_overstays_and_records_officer(self):
        now = timezone.now()
        overstay = self._visitor("Overstay", now - timedelta(hours=5))
        recent = self._visitor("Recent", now - timedelta(hours=2))
        already_out = self._visitor(
            "Departed",
            now - timedelta(hours=6),
            checked_out_at=now - timedelta(hours=1),
        )

        response = self._post({"only_overstay": True})

        self.assertEqual(response.status_code, 200, response.content)
        data = self._body(response)["data"]
        self.assertEqual(data["checked_out_count"], 1)
        self.assertEqual(data["visitor_ids"], [str(overstay.pk)])
        overstay.refresh_from_db()
        recent.refresh_from_db()
        already_out.refresh_from_db()
        self.assertIsNotNone(overstay.checked_out_at)
        self.assertEqual(overstay.checked_out_by, self.gate)
        self.assertEqual(overstay.checked_out_by_name_snapshot, "bulk-gate")
        self.assertIsNone(recent.checked_out_at)
        self.assertIsNotNone(already_out.checked_out_at)

    def test_bulk_checkout_is_idempotent_when_client_retries(self):
        visitor = self._visitor("Retry Visitor", timezone.now())
        key = "gate-close-2026-12-12"

        first = self._post(
            {},
            HTTP_IDEMPOTENCY_KEY=key,
        )
        replay = self._post(
            {},
            HTTP_IDEMPOTENCY_KEY=key,
        )

        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(
            self._body(first)["data"]["visitor_ids"], [str(visitor.pk)]
        )
        self.assertEqual(GateVisitorLog.objects.filter(checked_out_by=self.gate).count(), 1)
