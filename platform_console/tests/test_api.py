import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django_pgschemas.schema import activate_public

from tenancy.models import (
    Domain,
    HelpArticle,
    PlanTier,
    PlatformAPIToken,
    SupportTicket,
    TenantInvoice,
    TenantSubscription,
)
from tenancy.testing import create_public_tenant


class PublicPlatformAPIMarkerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_public_website = True
        return self.get_response(request)


@override_settings(
    ALLOWED_HOSTS=["public.example.test", "other.example.test"],
    PUBLIC_WEBSITE_DOMAIN="public.example.test",
    ROOT_URLCONF="schoolsystem.urls_public",
    TENANCY_ENABLED=True,
    AUTHENTICATION_BACKENDS=["django.contrib.auth.backends.ModelBackend"],
    MIDDLEWARE=[
        "platform_console.tests.test_api.PublicPlatformAPIMarkerMiddleware",
    ],
)
class PlatformConsoleAPITests(TestCase):
    host = "public.example.test"
    api_root = "/platform-api/v1/"
    password = "a-strong-test-password"

    def setUp(self):
        activate_public()
        self.owner = self._operator("api-owner", "platform_owner")
        self.support = self._operator("api-support", "platform_support")
        self.billing = self._operator("api-billing", "platform_billing")
        self.tenant = create_public_tenant(
            self,
            name="North Senior High",
            schema_name="north_senior_high",
            is_active=True,
        )
        TenantSubscription.objects.create(
            tenant=self.tenant,
            plan_tier=PlanTier.STANDARD,
            features={"max_students": 500},
        )
        activate_public()

    def _operator(self, username, role):
        user = get_user_model().objects.create_user(
            username=username,
            password=self.password,
        )
        user.groups.add(Group.objects.get_or_create(name=role)[0])
        return user

    def _json_request(self, path, payload=None, *, method="post", token=None, host=None):
        headers = {"HTTP_HOST": host or self.host}
        if token:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        request_fn = getattr(self.client, method)
        if method.lower() == "get":
            kwargs = {"data": payload} if payload is not None else {}
            return request_fn(f"{self.api_root}{path}", **kwargs, **headers)
        return request_fn(
            f"{self.api_root}{path}",
            data=json.dumps(payload or {}),
            content_type="application/json",
            **headers,
        )

    def _token(self, user, *, host=None):
        response = self._json_request(
            "auth/token/",
            {"username": user.get_username(), "password": self.password},
            host=host,
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["data"]["access_token"]

    def test_password_login_issues_only_hashed_operator_token(self):
        response = self._json_request(
            "auth/token/",
            {"username": self.owner.username, "password": self.password},
        )
        self.assertEqual(response.status_code, 201)
        raw = response.json()["data"]["access_token"]
        token = PlatformAPIToken.objects.get(user=self.owner)
        self.assertNotEqual(token.token_hash, raw)
        self.assertEqual(token.token_hash, PlatformAPIToken.hash_token(raw))

        listing = self._json_request("schools/", method="get", token=raw)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(
            listing.json()["data"]["tenants"][0]["schema_name"],
            self.tenant.schema_name,
        )

    def test_authentication_and_public_host_are_enforced(self):
        missing = self._json_request("schools/", method="get")
        self.assertEqual(missing.status_code, 401)

        wrong_host = self._json_request(
            "auth/token/",
            {"username": self.owner.username, "password": self.password},
            host="other.example.test",
        )
        self.assertEqual(wrong_host.status_code, 404)

        non_operator = get_user_model().objects.create_user(
            username="regular-user",
            password=self.password,
        )
        denied = self._json_request(
            "auth/token/",
            {"username": non_operator.username, "password": self.password},
        )
        self.assertEqual(denied.status_code, 401)

    def test_tenant_mutations_reuse_domain_and_feature_services(self):
        token = self._token(self.owner)
        added = self._json_request(
            f"schools/{self.tenant.schema_name}/domains/add/",
            {"domain": "North.Example.Test", "primary": True, "confirmed": True},
            token=token,
        )
        self.assertEqual(added.status_code, 201, added.content)
        domain = Domain.objects.get(tenant=self.tenant)
        self.assertEqual(domain.domain, "north.example.test")
        self.assertTrue(domain.is_verified)

        feature_update = self._json_request(
            f"schools/{self.tenant.schema_name}/features/",
            {"max_students": 1200},
            method="patch",
            token=token,
        )
        self.assertEqual(feature_update.status_code, 200, feature_update.content)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.subscription.features["max_students"], 1200)

        status_update = self._json_request(
            f"schools/{self.tenant.schema_name}/status/",
            {"is_active": False},
            method="patch",
            token=token,
        )
        self.assertEqual(status_update.status_code, 200, status_update.content)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.is_active)

    def test_owner_write_gate_and_invoice_cancellation(self):
        billing_token = self._token(self.billing)
        denied = self._json_request(
            f"schools/{self.tenant.schema_name}/status/",
            {"is_active": False},
            method="patch",
            token=billing_token,
        )
        self.assertEqual(denied.status_code, 403)

        owner_token = self._token(self.owner)
        invoice = TenantInvoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-NORTH-202612-001",
            billing_period_start=date(2026, 12, 1),
            billing_period_end=date(2026, 12, 31),
            subtotal=Decimal("100.00"),
            total_amount=Decimal("100.00"),
        )
        rates = self._json_request("billing/rates/", method="get", token=owner_token)
        self.assertEqual(rates.status_code, 200, rates.content)
        cancelled = self._json_request(
            f"billing/invoices/{invoice.invoice_number}/cancel/",
            token=owner_token,
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "cancelled")

    def test_support_operator_can_manage_tickets_messages_and_articles(self):
        token = self._token(self.support)
        created = self._json_request(
            "support/tickets/",
            {
                "tenant": self.tenant.pk,
                "subject": "SMS delivery delay",
                "category": SupportTicket.Category.TECHNICAL,
                "priority": SupportTicket.Priority.HIGH,
                "requester_name": "School Admin",
                "requester_email": "admin@example.test",
                "requester_phone": "",
            },
            token=token,
        )
        self.assertEqual(created.status_code, 201, created.content)
        ticket = SupportTicket.objects.get()
        message = self._json_request(
            f"support/tickets/{ticket.pk}/",
            {"action": "message", "body": "We are investigating.", "is_internal": False},
            token=token,
        )
        self.assertEqual(message.status_code, 201, message.content)
        ticket.refresh_from_db()
        self.assertIsNotNone(ticket.first_response_at)

        article = self._json_request(
            "support/articles/",
            {
                "title": "Reset a staff password",
                "slug": "reset-staff-password",
                "category": "Accounts",
                "summary": "Reset a staff account password.",
                "body": "Open Configuration and choose Reset password.",
                "is_published": True,
            },
            token=token,
        )
        self.assertEqual(article.status_code, 201, article.content)
        self.assertTrue(HelpArticle.objects.filter(slug="reset-staff-password").exists())

        billing_token = self._token(self.billing)
        forbidden = self._json_request(
            "support/tickets/",
            {
                "tenant": self.tenant.pk,
                "subject": "Denied",
                "category": SupportTicket.Category.TECHNICAL,
                "requester_name": "Blocked",
            },
            token=billing_token,
        )
        self.assertEqual(forbidden.status_code, 403)
