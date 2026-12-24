from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django_pgschemas.schema import activate_public

from tenancy.models import (
    HelpArticle,
    SupportTicket,
    TenantSubscription,
)
from tenancy.testing import create_public_tenant


class PlatformRequestMarkerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_platform_console = True
        return self.get_response(request)


@override_settings(
    ALLOWED_HOSTS=["platform.example.test"],
    PLATFORM_ADMIN_DOMAIN="platform.example.test",
    ROOT_URLCONF="schoolsystem.urls_platform",
    TENANCY_ENABLED=True,
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"],
    MIDDLEWARE=[
        "django.middleware.security.SecurityMiddleware",
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "platform_console.tests.test_support.PlatformRequestMarkerMiddleware",
    ],
)
class PlatformSupportTests(TestCase):
    def setUp(self):
        activate_public()
        self.operator = get_user_model().objects.create_user(
            username="support-operator",
            password="a-strong-test-password",
        )
        self.operator.groups.add(Group.objects.create(name="platform_support"))
        self.client.force_login(self.operator)
        self.tenant = create_public_tenant(
            self,
            name="North Senior High",
            schema_name="north_senior_high",
            is_active=True,
        )
        TenantSubscription.objects.create(tenant=self.tenant)
        activate_public()

    def test_support_operator_creates_and_updates_ticket(self):
        response = self.client.post(
            "/support/",
            {
                "tenant": self.tenant.pk,
                "subject": "SMS delivery delay",
                "category": SupportTicket.Category.TECHNICAL,
                "priority": SupportTicket.Priority.HIGH,
                "requester_name": "School Admin",
                "requester_email": "admin@example.test",
                "requester_phone": "0200000000",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        ticket = SupportTicket.objects.get()
        self.assertEqual(ticket.subject, "SMS delivery delay")

        response = self.client.post(
            f"/support/tickets/{ticket.pk}/",
            {
                "action": "message",
                "body": "We are checking the provider response.",
                "is_internal": "",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        ticket.refresh_from_db()
        self.assertIsNotNone(ticket.first_response_at)
        self.assertEqual(ticket.messages.count(), 1)

        response = self.client.post(
            f"/support/tickets/{ticket.pk}/",
            {
                "action": "update",
                "status": SupportTicket.Status.IN_PROGRESS,
                "priority": SupportTicket.Priority.URGENT,
                "assigned_to": self.operator.pk,
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, SupportTicket.Status.IN_PROGRESS)
        self.assertEqual(ticket.priority, SupportTicket.Priority.URGENT)
        self.assertEqual(ticket.assigned_to, self.operator)

    def test_support_operator_generates_and_revokes_one_time_token(self):
        response = self.client.post(
            "/support/access/",
            {
                "action": "generate",
                "tenant": self.tenant.pk,
                "ttl_hours": "4",
                "reason": "Investigating SMS delivery",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)
        subscription = TenantSubscription.objects.get(tenant=self.tenant)
        token = response.context["generated_token"]["token"]
        self.assertContains(response, "Copy this token now")
        self.assertContains(response, token)
        self.assertNotEqual(subscription.support_token_hash, token)

        response = self.client.post(
            "/support/access/",
            {
                "action": "revoke",
                "tenant": self.tenant.pk,
                "reason": "Investigation complete",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertRedirects(
            response, "/support/access/", fetch_redirect_response=False
        )
        subscription.refresh_from_db()
        self.assertEqual(subscription.support_token_hash, "")

    def test_support_operator_saves_help_article(self):
        response = self.client.post(
            "/support/articles/new/",
            {
                "title": "Reset a staff password",
                "slug": "reset-staff-password",
                "category": "Accounts",
                "summary": "Reset a staff account password.",
                "body": "Open Configuration and choose Reset password.",
                "is_published": "on",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 302)
        article = HelpArticle.objects.get(slug="reset-staff-password")
        self.assertTrue(article.is_published)
        self.assertIsNotNone(article.published_at)

    def test_billing_operator_cannot_mutate_support(self):
        billing_operator = get_user_model().objects.create_user(
            username="billing-only",
            password="a-strong-test-password",
        )
        billing_operator.groups.add(Group.objects.create(name="platform_billing"))
        self.client.force_login(billing_operator)

        response = self.client.post(
            "/support/",
            {
                "tenant": self.tenant.pk,
                "subject": "Blocked",
                "category": SupportTicket.Category.TECHNICAL,
                "priority": SupportTicket.Priority.NORMAL,
                "requester_name": "Blocked",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SupportTicket.objects.exists())
