import json
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core.api.tests.factories import (
    create_guardian,
    create_house,
    create_school,
    create_student,
)
from core.models import Exeat
from core.services.guardian_decisions import issue_decision_link
from core.testing import ensure_active_calendar


@override_settings(TENANCY_ENABLED=False)
class GuardianDecisionApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        _, self.term = ensure_active_calendar()
        house = create_house("Guardian API House")
        guardian = create_guardian(phone_number="+233200000222")
        student = create_student(
            "GD-API-001",
            full_name="Akosua Danso",
            house=house,
            guardian=guardian,
        )
        now = timezone.now()
        self.exeat = Exeat.objects.create(
            student=student,
            academic_term=self.term,
            exeat_type=Exeat.ExeatType.TOWN,
            reason="Dental appointment",
            destination="Cape Coast",
            expected_departure=now + timedelta(hours=2),
            expected_return=now + timedelta(hours=6),
            status=Exeat.Status.PENDING,
        )
        link = issue_decision_link(self.exeat, origin="http://testserver")
        self.path = f"/api/v1/public/guardian-decisions/{link.token}/"

    def _post(self, payload):
        return self.client.post(
            self.path,
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_preview_does_not_consume_token_or_expose_secrets(self):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()["data"]
        self.assertEqual(body["student_name"], "Akosua Danso")
        self.assertEqual(body["reason"], "Dental appointment")
        self.assertNotIn("phone_number", body)
        self.assertNotIn("token", body)
        self.assertNotIn("GD-API-001", response.content.decode())
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.guardian_decision, "")

    def test_answer_records_consent_and_replay_is_rejected(self):
        response = self._post({"decision": Exeat.GuardianDecision.APPROVED})

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            response.json()["data"]["decision"],
            Exeat.GuardianDecision.APPROVED,
        )
        self.exeat.refresh_from_db()
        self.assertEqual(self.exeat.status, Exeat.Status.PENDING)
        self.assertEqual(
            self.exeat.guardian_decision,
            Exeat.GuardianDecision.APPROVED,
        )

        replay = self._post({"decision": Exeat.GuardianDecision.REJECTED})
        self.assertEqual(replay.status_code, 410)

    def test_invalid_decision_and_unknown_token_use_json_errors(self):
        invalid = self._post({"decision": "maybe"})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("decision", invalid.json()["error"]["fields"])

        unknown = self.client.get("/api/v1/public/guardian-decisions/not-a-token/")
        self.assertEqual(unknown.status_code, 404)
        self.assertIn("error", unknown.json())

    @patch("core.api.views.guardian.feature_enabled", return_value=False)
    def test_feature_disabled_link_cannot_be_previewed_or_used(self, _feature_enabled):
        response = self.client.get(self.path)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "feature_unavailable")

    @override_settings(GUARDIAN_DECISION_RATE_LIMIT=1)
    @patch("core.api.views.guardian.is_rate_limited", side_effect=[False, True])
    def test_decision_posts_are_rate_limited(self, _rate_limited):
        accepted = self._post({"decision": Exeat.GuardianDecision.APPROVED})
        self.assertEqual(accepted.status_code, 200, accepted.content)

        limited = self._post({"decision": Exeat.GuardianDecision.REJECTED})
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited["Retry-After"], "600")
