from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django_pgschemas.schema import activate_public

from platform_console.forms.billing import InvoiceGenerateForm
from tenancy.models import (
    InvoiceStatus,
    PlanTier,
    PlatformAuditLog,
    SMSPlatformPricing,
    SubscriptionPackageConfig,
    TenantInvoice,
    TenantSubscription,
)
from tenancy.services.subscriptions import get_package_price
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
        "platform_console.tests.test_billing.PlatformRequestMarkerMiddleware",
    ],
)
class PlatformBillingTests(TestCase):
    def setUp(self):
        activate_public()
        operator = get_user_model().objects.create_user(
            username="billing-owner",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_owner"))
        self.client.force_login(operator)
        self.tenant = create_public_tenant(
            self,
            name="North Senior High",
            schema_name="north_senior_high",
            is_active=True,
        )
        activate_public()

    def test_billing_register_and_invoice_detail_render(self):
        invoice = TenantInvoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-NORTH-202612-001",
            status=InvoiceStatus.ISSUED,
            billing_period_start=date(2026, 12, 1),
            billing_period_end=date(2026, 12, 31),
            due_date=date(2026, 12, 31),
            subtotal=Decimal("100.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("100.00"),
            currency="GHS",
        )

        response = self.client.get(
            "/billing/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-NORTH-202612-001")

        response = self.client.get(
            f"/billing/invoices/{invoice.invoice_number}/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Mark paid")

    def test_invoice_generate_form_rejects_reversed_period(self):
        form = InvoiceGenerateForm(
            data={
                "billing_start": "2026-12-31",
                "billing_end": "2026-12-01",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("billing_end", form.errors)

    def test_mark_paid_records_partial_payment_and_reports_remaining_balance(self):
        invoice = TenantInvoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-NORTH-202612-002",
            status=InvoiceStatus.ISSUED,
            billing_period_start=date(2026, 12, 1),
            billing_period_end=date(2026, 12, 31),
            due_date=date(2026, 12, 31),
            subtotal=Decimal("100.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("100.00"),
            currency="GHS",
        )

        response = self.client.post(
            f"/billing/invoices/{invoice.invoice_number}/paid/",
            {
                "method": "manual",
                "payment_ref": "TEST-PARTIAL-001",
                "amount": "40.00",
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertRedirects(
            response,
            f"/billing/invoices/{invoice.invoice_number}/",
            fetch_redirect_response=False,
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.ISSUED)
        self.assertEqual(invoice.balance_due, Decimal("60.00"))
        messages = list(response.wsgi_request._messages)
        self.assertTrue(
            any("60.00 remains" in message.message for message in messages)
        )

    def test_rate_cards_page_render(self):
        response = self.client.get(
            "/billing/rates/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Subscription rate cards")
        self.assertContains(response, "Plan for North Senior High")
        self.assertContains(response, 'data-modal-open="sms-pricing-dialog"')
        self.assertContains(response, 'id="sms-pricing-dialog"')
        self.assertContains(response, 'data-modal-open="whatsapp-rates-dialog"')
        self.assertContains(response, 'id="whatsapp-rates-dialog"')
        self.assertLess(
            response.content.index(b'data-modal-open="sms-pricing-dialog"'),
            response.content.index(b"Published Package Tiers"),
        )
        self.assertLess(
            response.content.index(b'data-modal-open="whatsapp-rates-dialog"'),
            response.content.index(b"Published Package Tiers"),
        )
        self.assertContains(response, '<section class="mb-6">')
        self.assertContains(
            response,
            'action="/billing/sms-pricing/"',
        )
        self.assertContains(response, 'action="/billing/fx-rate/"')
        self.assertContains(response, 'action="/billing/whatsapp-config/"')

    def test_rate_cards_plan_select_updates_subscription(self):
        response = self.client.post(
            "/billing/rates/",
            {"tenant": self.tenant.pk, "plan_tier": PlanTier.STARTER},
            HTTP_HOST="platform.example.test",
        )

        self.assertRedirects(
            response,
            "/billing/rates/",
            fetch_redirect_response=False,
        )
        subscription = TenantSubscription.objects.get(tenant=self.tenant)
        self.assertEqual(subscription.plan_tier, PlanTier.STARTER)
        self.assertEqual(subscription.base_fee, Decimal("900.00"))

    def test_rate_cards_list_growth_between_starter_and_standard(self):
        response = self.client.get("/billing/rates/", HTTP_HOST="platform.example.test")

        self.assertEqual(
            [package.plan_tier for package in response.context["packages"]],
            ["starter", "growth", "standard", "premium", "enterprise"],
        )

    def test_rate_cards_plan_history_shows_each_tier_change(self):
        for plan_tier in (PlanTier.STARTER, PlanTier.STANDARD):
            self.client.post(
                "/billing/rates/",
                {"tenant": self.tenant.pk, "plan_tier": plan_tier},
                HTTP_HOST="platform.example.test",
            )

        response = self.client.get(
            "/billing/rates/",
            HTTP_HOST="platform.example.test",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Recent school plan changes")
        self.assertContains(response, "billing-owner")
        events = PlatformAuditLog.objects.filter(
            tenant_schema=self.tenant.schema_name,
            action="subscription_update",
        ).order_by("timestamp", "id")
        self.assertEqual(events.count(), 2)
        self.assertEqual(
            events[0].metadata["changes"]["plan_tier"],
            {"old": PlanTier.FREE, "new": PlanTier.STARTER},
        )
        self.assertEqual(
            events[1].metadata["changes"]["plan_tier"],
            {"old": PlanTier.STARTER, "new": PlanTier.STANDARD},
        )

    def test_rate_cards_package_edit_updates_prices_used_for_future_invoices(self):
        package, _ = SubscriptionPackageConfig.objects.get_or_create(
            plan_tier=PlanTier.STARTER,
            defaults={
                "name": "Starter",
                "monthly_price": Decimal("350.00"),
                "termly_price": Decimal("900.00"),
                "annual_price": Decimal("2565.00"),
            },
        )
        response = self.client.post(
            "/billing/rates/",
            {
                "package_tier": PlanTier.STARTER,
                "base_student_capacity": "600",
                "base_staff_capacity": "45",
                "monthly_price": "400.00",
                "termly_price": "1000.00",
                "annual_price": "2850.00",
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertRedirects(
            response,
            "/billing/rates/",
            fetch_redirect_response=False,
        )
        package.refresh_from_db()
        self.assertEqual(package.base_student_capacity, 600)
        self.assertEqual(package.base_staff_capacity, 45)
        self.assertEqual(package.monthly_price, Decimal("400.00"))
        self.assertEqual(
            get_package_price(PlanTier.STARTER, "termly"),
            Decimal("1000.00"),
        )
        self.assertTrue(
            PlatformAuditLog.objects.filter(
                action="package_catalog_update",
                tenant_schema="all",
                metadata__plan_tier=PlanTier.STARTER,
            ).exists()
        )

    def test_sms_selling_price_is_calculated_from_cost_and_markup(self):
        response = self.client.post(
            "/billing/sms-pricing/",
            {
                "provider_unit_cost": "0.05000",
                "markup_percent": "20.00",
                "selling_price_per_segment": "9.9999",
            },
            HTTP_HOST="platform.example.test",
        )

        self.assertRedirects(
            response,
            "/billing/rates/",
            fetch_redirect_response=False,
        )
        pricing = SMSPlatformPricing.objects.get(is_active=True)
        self.assertEqual(pricing.selling_price_per_segment, Decimal("0.0600"))

    def test_rate_cards_rejects_invalid_plan(self):
        response = self.client.post(
            "/billing/rates/",
            {"tenant": self.tenant.pk, "plan_tier": "unknown"},
            HTTP_HOST="platform.example.test",
        )

        self.assertRedirects(
            response,
            "/billing/rates/",
            fetch_redirect_response=False,
        )
        self.assertFalse(TenantSubscription.objects.filter(tenant=self.tenant).exists())
        messages = list(response.wsgi_request._messages)
        self.assertTrue(
            any(
                "Select a valid subscription plan." in message.message
                for message in messages
            )
        )

    def test_billing_operator_can_read_but_cannot_change_a_plan(self):
        operator = get_user_model().objects.create_user(
            username="billing-read-only",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_billing"))
        self.client.force_login(operator)

        response = self.client.get(
            "/billing/rates/",
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 200)

        response = self.client.post(
            "/billing/rates/",
            {"tenant": self.tenant.pk, "plan_tier": PlanTier.STARTER},
            HTTP_HOST="platform.example.test",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TenantSubscription.objects.filter(tenant=self.tenant).exists())

    def test_whatsapp_config_reconcile_and_capacity_exception_revoke(self):
        from datetime import date, timedelta
        from tenancy.models import TenantCapacityException, WhatsAppPlatformConfig, WhatsAppUsageCharge
        from tenancy.services.capacity import grant_capacity_exception

        resp = self.client.post(
            "/billing/whatsapp-config/",
            {
                "markup_percent": "25.00",
                "provider_rate_currency": "USD",
                "marketing_rate": "0.0500",
                "utility_rate": "0.0200",
                "authentication_rate": "0.0250",
                "service_rate": "0.0150",
            },
            HTTP_HOST="platform.example.test",
        )
        self.assertRedirects(resp, "/billing/rates/", fetch_redirect_response=False)
        self.assertEqual(WhatsAppPlatformConfig.get_active().utility_rate, Decimal("0.0200"))

        exc = grant_capacity_exception(
            self.tenant,
            dimension=TenantCapacityException.Dimension.STUDENTS,
            extra_allowance=50,
            ends_at=date.today() + timedelta(days=5),
            reason="Platform console revoke test",
            approved_by="billing-owner",
        )
        revoke_resp = self.client.post(
            f"/schools/{self.tenant.schema_name}/capacity-exception/{exc.pk}/revoke/",
            HTTP_HOST="platform.example.test",
        )
        self.assertRedirects(
            revoke_resp,
            f"/schools/{self.tenant.schema_name}/?tab=plan",
            fetch_redirect_response=False,
        )
        exc.refresh_from_db()
        self.assertIsNotNone(exc.revoked_at)

        reconcile_resp = self.client.post(
            "/billing/whatsapp-reconcile/",
            HTTP_HOST="platform.example.test",
        )
        self.assertRedirects(reconcile_resp, "/billing/rates/", fetch_redirect_response=False)
