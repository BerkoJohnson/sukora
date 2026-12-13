import json
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse


@override_settings(
    ADMINS=[("Admin", "admin@example.com")],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class ClientTelemetryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.url = reverse("core_api:report_client_error")

    def test_report_client_error_sends_email_to_admins(self):
        payload = {
            "message": "Uncaught TypeError: Cannot read properties of undefined (reading 'foo')",
            "source": "https://example.com/static/js/app.js",
            "lineno": 42,
            "colno": 10,
            "stack": "TypeError: Cannot read properties of undefined\n    at init (https://example.com/static/js/app.js:42:10)",
            "url": "https://example.com/houses/1/roster/",
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "reported"})
        self.assertEqual(len(mail.outbox), 1)
        sent_email = mail.outbox[0]
        self.assertIn("[SHS Frontend Console Error]", sent_email.subject)
        self.assertIn("Cannot read properties of undefined", sent_email.subject)
        self.assertIn("admin@example.com", sent_email.to)
        self.assertIn("https://example.com/houses/1/roster/", sent_email.body)
        self.assertIn("Line: 42, Col: 10", sent_email.body)

    def test_duplicate_error_is_deduplicated_and_not_emailed_twice(self):
        payload = {
            "message": "Uncaught ReferenceError: bar is not defined",
            "source": "https://example.com/static/js/bundle.js",
            "lineno": 100,
        }

        # First report
        res1 = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1.json(), {"status": "reported"})
        self.assertEqual(len(mail.outbox), 1)

        # Immediate second identical report
        res2 = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json(), {"status": "rate_limited_duplicate"})
        # No extra email sent
        self.assertEqual(len(mail.outbox), 1)

    def test_empty_message_ignored_gracefully(self):
        response = self.client.post(
            self.url,
            data=json.dumps({"message": "   "}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "empty_message"})
        self.assertEqual(len(mail.outbox), 0)
