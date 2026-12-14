from pathlib import Path
from types import SimpleNamespace
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import Http404
from django.test.client import RequestFactory
from django.test import TestCase, override_settings
from django_pgschemas.schema import activate_public

from tenancy.models import (
    HelpArticle,
    SupportTicket,
    SupportTicketMessage,
    Tenant,
)
from core.support_views import tenant_support_ticket_detail

BASE_DIR = Path(__file__).resolve().parent.parent


class TenantSupportRequestMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.tenant = Tenant.objects.get(schema_name="tenant_support_school")
        request.user = SimpleNamespace(
            is_authenticated=True,
            username="school-admin",
            email="admin@example.test",
            get_username=lambda: "school-admin",
            get_full_name=lambda: "School Admin",
        )
        return self.get_response(request)


@skipUnless(
    settings.TENANCY_ENABLED,
    "Tenant support tests require schoolsystem.settings.tenancy_test.",
)
@override_settings(
    ALLOWED_HOSTS=["tenant.example.test"],
    TENANCY_ENABLED=True,
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"],
    ROOT_URLCONF="schoolsystem.urls",
    TEMPLATES=[
        {
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "DIRS": [BASE_DIR / "templates"],
            "APP_DIRS": True,
            "OPTIONS": {
                "context_processors": [
                    "django.template.context_processors.request",
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                    "platform_console.context_processors.platform_navigation",
                ],
            },
        }
    ],
    MIDDLEWARE=[
        "django.middleware.security.SecurityMiddleware",
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "core.test_tenant_support.TenantSupportRequestMiddleware",
    ],
)
class TenantSupportTests(TestCase):
    def setUp(self):
        activate_public()
        self.user = get_user_model().objects.create_user(
            username="school-admin",
            password="a-strong-test-password",
            email="admin@example.test",
        )
        self.tenant = Tenant.objects.create(
            name="Tenant Support School",
            schema_name="tenant_support_school",
            is_active=True,
        )
        activate_public()
        self.client.force_login(self.user)
        self.factory = RequestFactory()

    def test_school_user_submits_and_replies_to_own_ticket(self):
        response = self.client.post(
            "/support/",
            {
                "subject": "Cannot import students",
                "category": SupportTicket.Category.DATA,
                "priority": SupportTicket.Priority.HIGH,
                "requester_name": "School Admin",
                "requester_email": "admin@example.test",
                "requester_phone": "0200000000",
            },
            HTTP_HOST="tenant.example.test",
        )
        self.assertEqual(response.status_code, 302)
        ticket = SupportTicket.objects.get(tenant=self.tenant)
        self.assertEqual(ticket.requester_username, self.user.username)

        response = self.client.post(
            f"/support/tickets/{ticket.pk}/",
            {"body": "The CSV file is attached."},
            HTTP_HOST="tenant.example.test",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            ticket.messages.filter(is_internal=False).count(),
            1,
        )

    def test_ticket_scope_hides_other_user_and_other_school_records(self):
        own_ticket = SupportTicket.objects.create(
            tenant=self.tenant,
            subject="Own ticket",
            category=SupportTicket.Category.TECHNICAL,
            requester_name="School Admin",
            requester_username=self.user.username,
        )
        other_tenant = Tenant.objects.create(
            name="Other School",
            schema_name="other_support_school",
            is_active=True,
        )
        SupportTicket.objects.create(
            tenant=other_tenant,
            subject="Other school ticket",
            category=SupportTicket.Category.TECHNICAL,
            requester_name="School Admin",
            requester_username=self.user.username,
        )

        response = self.client.get(
            "/support/",
            HTTP_HOST="tenant.example.test",
        )
        self.assertEqual(
            response.status_code,
            200,
            response.headers.get("Location"),
        )
        self.assertContains(response, "Own ticket")
        self.assertNotContains(response, "Other school ticket")

        request = self.factory.get(f"/support/tickets/{own_ticket.pk}/")
        request.user = self.user
        request.tenant = self.tenant
        response = tenant_support_ticket_detail.__wrapped__.__wrapped__(
            request,
            own_ticket.pk,
        )
        self.assertEqual(response.status_code, 200)

        other_user = get_user_model().objects.create_user(
            username="another-admin",
            password="a-strong-test-password",
        )
        request = self.factory.get(f"/support/tickets/{own_ticket.pk}/")
        request.user = other_user
        request.tenant = self.tenant
        with self.assertRaises(Http404):
            tenant_support_ticket_detail.__wrapped__.__wrapped__(
                request,
                own_ticket.pk,
            )

    def test_tenant_ticket_hides_internal_operator_notes(self):
        ticket = SupportTicket.objects.create(
            tenant=self.tenant,
            subject="Private support request",
            category=SupportTicket.Category.ACCOUNT,
            requester_name="School Admin",
            requester_username=self.user.username,
        )
        SupportTicketMessage.objects.create(
            ticket=ticket,
            body="Internal operator diagnostic",
            is_internal=True,
        )
        SupportTicketMessage.objects.create(
            ticket=ticket,
            body="Visible support reply",
            is_internal=False,
        )

        response = self.client.get(
            f"/support/tickets/{ticket.pk}/",
            HTTP_HOST="tenant.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Visible support reply")
        self.assertNotContains(response, "Internal operator diagnostic")

    def test_only_published_help_articles_are_visible(self):
        published = HelpArticle.objects.create(
            title="Reset a staff password",
            slug="reset-staff-password",
            category="Accounts",
            summary="Reset a staff account password.",
            body="Open Configuration.",
            is_published=True,
        )
        HelpArticle.objects.create(
            title="Draft article",
            slug="draft-article",
            category="Accounts",
            summary="Not ready.",
            body="Draft.",
            is_published=False,
        )

        response = self.client.get(
            "/support/articles/",
            HTTP_HOST="tenant.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, published.title)
        self.assertNotContains(response, "Draft article")

        response = self.client.get(
            "/support/articles/draft-article/",
            HTTP_HOST="tenant.example.test",
        )
        self.assertEqual(response.status_code, 404)
