import json

from django.core.cache import cache
from django.test import TestCase, override_settings

from core.api.tests.factories import (
    auth,
    create_guardian,
    create_house,
    create_school,
    create_staff,
    create_student,
    login,
    token_from,
)
from core.models import SMSOptOut, StaffRole


@override_settings(TENANCY_ENABLED=False)
class SMSOptOutApiTests(TestCase):
    def setUp(self):
        cache.clear()
        create_school()
        self.admin = create_staff("optout-admin", role=StaffRole.ADMIN)
        self.senior = create_staff(
            "optout-senior",
            role=StaffRole.SENIOR_HOUSEMASTER,
            senior=True,
        )
        self.guardian = create_guardian(
            full_name="Opt-out Guardian",
            phone_number="0240000000",
        )
        create_student(
            "OPTOUT-001",
            guardian=self.guardian,
            house=create_house("Opt-out House"),
        )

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

    def test_recording_is_admin_only_audited_by_actor_and_idempotent(self):
        token = self._token("optout-admin")
        payload = {
            "phone_number": "024 000 0000",
            "reason": "Guardian asked us to stop texting.",
        }

        response = self.client.post(
            "/api/v1/sms/opt-outs/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="record-guardian-opt-out",
        )

        self.assertEqual(response.status_code, 200, response.content)
        entry = SMSOptOut.objects.get()
        self.assertEqual(entry.phone_number, "+233240000000")
        self.assertEqual(entry.recorded_by, self.admin)
        self.assertEqual(response.json()["data"]["phone_last_four"], "0000")
        self.assertNotIn(entry.phone_number, response.content.decode())

        replay = self.client.post(
            "/api/v1/sms/opt-outs/",
            data=json.dumps(payload),
            content_type="application/json",
            **auth(token),
            HTTP_IDEMPOTENCY_KEY="record-guardian-opt-out",
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay["Idempotent-Replayed"], "true")
        self.assertEqual(SMSOptOut.objects.count(), 1)

        forbidden = self.client.get(
            "/api/v1/sms/opt-outs/",
            **auth(self._token("optout-senior")),
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_guardian_recording_uses_form_eligibility_and_hides_number_in_list(self):
        response = self._post(
            "optout-admin",
            "/api/v1/sms/opt-outs/",
            {
                "guardian": str(self.guardian.pk),
                "reason": "Guardian requested no SMS.",
            },
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(SMSOptOut.objects.get().phone_number, "+233240000000")
        listing = self.client.get(
            "/api/v1/sms/opt-outs/",
            **auth(self._token("optout-admin")),
        )
        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertNotIn("+233240000000", listing.content.decode())
        self.assertEqual(listing.json()["data"][0]["phone_last_four"], "0000")

    def test_invalid_number_and_blank_reason_are_rejected(self):
        response = self._post(
            "optout-admin",
            "/api/v1/sms/opt-outs/",
            {"phone_number": "not-a-phone", "reason": "Request received."},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("phone_number", response.json()["error"]["fields"])

        response = self._post(
            "optout-admin",
            "/api/v1/sms/opt-outs/",
            {"phone_number": "0240000000", "reason": "  "},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("reason", response.json()["error"]["fields"])
        self.assertFalse(SMSOptOut.objects.exists())

    def test_revocation_preserves_history_and_never_returns_phone_number(self):
        entry = SMSOptOut.objects.create(
            phone_number="+233240000000",
            reason="Guardian asked us to stop texting.",
            recorded_by=self.admin,
        )
        path = f"/api/v1/sms/opt-outs/{entry.pk}/revoke/"

        response = self._post("optout-admin", path, {})

        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["data"]["active"])
        self.assertEqual(response.json()["data"]["phone_last_four"], "0000")
        self.assertNotIn(entry.phone_number, response.content.decode())
        entry.refresh_from_db()
        self.assertFalse(entry.active)
        self.assertEqual(entry.revoked_by, self.admin)
        self.assertIsNotNone(entry.revoked_at)
        self.assertEqual(SMSOptOut.objects.count(), 1)
