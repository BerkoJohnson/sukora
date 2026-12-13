from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from core.throttling import RateLimitUnavailable
from website.models import DemoRequest


VALID_PAYLOAD = {
    "school_name": "Test Senior High School",
    "contact_name": "Ama Mensah",
    "role": "Assistant Headmaster",
    "phone": "024 000 0000",
    "email": "Ama.Mensah@Example.test",
    "region": "ashanti",
    "boarding_population": 850,
    "preferred_demo_method": "video_call",
    "message": "Two boarding houses.",
    "consent": True,
}


@override_settings(
    ROOT_URLCONF="schoolsystem.urls_public",
    TENANCY_ENABLED=False,
    DEMO_REQUEST_RATE_LIMIT=5,
    DEMO_REQUEST_RATE_WINDOW=3600,
)
class DemoRequestApiTests(TestCase):
    def setUp(self):
        cache.clear()

    @property
    def url(self):
        return reverse("public_demo_request")

    @patch("website.api.notify_demo_request_sms", return_value=True)
    @patch("website.api.notify_demo_request", return_value=True)
    def test_valid_json_submission_reuses_form_validation_and_stores_privately(
        self, notify_email, notify_sms
    ):
        response = self.client.post(
            self.url,
            data=VALID_PAYLOAD,
            content_type="application/json",
            HTTP_USER_AGENT="API test client",
        )

        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body["data"]["status"], "received")
        self.assertNotIn("email", body["data"])
        enquiry = DemoRequest.objects.get()
        self.assertEqual(enquiry.phone, "+233240000000")
        self.assertEqual(enquiry.email, "ama.mensah@example.test")
        self.assertTrue(enquiry.source_ip_hash)
        self.assertNotIn("127.0.0.1", enquiry.source_ip_hash)
        self.assertEqual(enquiry.user_agent, "API test client")
        self.assertTrue(enquiry.notification_sent)
        self.assertTrue(enquiry.notification_sms_sent)
        notify_email.assert_called_once_with(enquiry)
        notify_sms.assert_called_once_with(enquiry)

    def test_invalid_and_honeypot_submissions_return_form_errors_without_saving(self):
        invalid = self.client.post(
            self.url,
            data={"school_name": "x", "consent": True},
            content_type="application/json",
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(
            invalid.json()["error"]["code"],
            "validation_error",
        )
        self.assertIn("email", invalid.json()["error"]["fields"])

        spam = dict(VALID_PAYLOAD, website="https://spam.example")
        honeypot = self.client.post(
            self.url,
            data=spam,
            content_type="application/json",
        )
        self.assertEqual(honeypot.status_code, 400)
        self.assertIn(
            "__all__",
            honeypot.json()["error"]["fields"],
        )
        self.assertEqual(DemoRequest.objects.count(), 0)

    @override_settings(DEMO_REQUEST_RATE_LIMIT=1)
    @patch("website.api.notify_demo_request_sms", return_value=False)
    @patch("website.api.notify_demo_request", return_value=False)
    def test_rate_limit_is_shared_and_enforced_for_api_submissions(
        self, _notify_email, _notify_sms
    ):
        first = self.client.post(
            self.url,
            data=VALID_PAYLOAD,
            content_type="application/json",
        )
        second = self.client.post(
            self.url,
            data=VALID_PAYLOAD,
            content_type="application/json",
        )

        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 429, second.content)
        self.assertEqual(second.json()["error"]["code"], "rate_limited")
        self.assertEqual(DemoRequest.objects.count(), 1)

    @patch("website.api.is_rate_limited", side_effect=RateLimitUnavailable())
    def test_rate_limit_backend_failure_fails_closed(self, _rate_limiter):
        response = self.client.post(
            self.url,
            data=VALID_PAYLOAD,
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "rate_limit_unavailable")
        self.assertEqual(DemoRequest.objects.count(), 0)
