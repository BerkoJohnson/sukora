from datetime import date
from decimal import Decimal
from unittest import mock, skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings

from tenancy.models import (
    Domain,
    InvoiceStatus,
    PlanTier,
    PlatformAuditLog,
    Tenant,
    TenantInvoice,
    TenantSubscription,
)
from tenancy.testing import create_public_tenant
from website.models import DemoRequest, DemoRequestStatus, GhanaRegion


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
    MIDDLEWARE=[
        "platform_console.tests.test_dashboard.PlatformRequestMarkerMiddleware",
        *settings.MIDDLEWARE,
    ],
)
class PlatformDashboardTests(TestCase):
    def setUp(self):
        # Tests that build a real school can leave its row behind. These count rows.
        Tenant.objects.all().delete()
        operator = get_user_model().objects.create_user(
            username="platform-owner",
            password="a-strong-test-password",
        )
        operator.groups.add(Group.objects.create(name="platform_owner"))
        self.client.force_login(operator)

    def test_dashboard_shows_shell_metrics_school_snapshot_and_audit_feed(self):
        PlatformAuditLog.objects.create(
            action="tenant_provision",
            tenant_schema="active_school",
            detail="School provisioned.",
            operator="platform-owner",
        )

        with mock.patch(
            "platform_console.views.dashboard.Tenant.objects.filter",
            side_effect=[
                mock.Mock(count=mock.Mock(return_value=1)),
                mock.Mock(count=mock.Mock(return_value=1)),
            ],
        ):
            response = self.client.get("/", HTTP_HOST="platform.example.test")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="main-navigation"')
        self.assertContains(response, 'id="main-content"')
        self.assertContains(response, "mobileNavOpen")
        self.assertContains(response, "sidebarCollapsed")
        self.assertContains(response, "Light")
        self.assertContains(response, "Dark")
        self.assertContains(response, "System")
        self.assertContains(response, "Schools")
        self.assertContains(response, "Needs attention")
        self.assertContains(response, "Nothing is waiting for you.")
        self.assertContains(response, "Paid plans")
        self.assertContains(response, "Unpaid invoices")
        self.assertContains(response, "Newest schools")
        self.assertContains(response, "No schools yet")
        self.assertContains(response, "Latest activity")
        self.assertNotContains(response, "tenant_provision")
        self.assertEqual(response.context["active_tenant_count"], 1)
        self.assertEqual(response.context["inactive_tenant_count"], 1)
        self.assertEqual(response.context["total_tenant_count"], 0)
        self.assertEqual(response.context["unfinished_setup_count"], 0)
        self.assertEqual(response.context["paid_subscription_count"], 0)
        self.assertEqual(response.context["open_invoice_count"], 0)
        self.assertEqual(response.context["outstanding_amount_total"], 0)
        self.assertEqual(response.context["pending_demo_request_count"], 0)

    @skipUnless(settings.TENANCY_ENABLED, "Requires tenancy-enabled settings")
    def test_dashboard_renders_fleet_billing_and_demo_metrics(self):
        tenant = create_public_tenant(
            self,
            name="North Senior High",
            schema_name="north_senior_high",
            is_active=True,
        )
        Domain.objects.create(
            tenant=tenant,
            domain="north.example.test",
            is_verified=True,
        )
        Domain.objects.create(
            tenant=tenant,
            domain="north-alias.example.test",
            is_primary=False,
            is_verified=False,
        )
        TenantSubscription.objects.create(
            tenant=tenant,
            plan_tier=PlanTier.STANDARD,
        )
        TenantInvoice.objects.create(
            tenant=tenant,
            invoice_number="INV-NORTH-202612-001",
            status=InvoiceStatus.OVERDUE,
            billing_period_start=date(2026, 12, 1),
            billing_period_end=date(2026, 12, 31),
            total_amount=Decimal("125.00"),
            currency="GHS",
        )
        DemoRequest.objects.create(
            school_name="North Academy",
            contact_name="Platform Test",
            role="Headmaster",
            phone="+233200000000",
            email="headmaster@example.test",
            region=GhanaRegion.choices[0][0],
            status=DemoRequestStatus.NEW,
        )

        response = self.client.get("/", HTTP_HOST="platform.example.test")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "North Senior High")
        self.assertContains(response, "north.example.test")
        self.assertContains(response, "North Academy")
        self.assertEqual(response.context["total_tenant_count"], 1)
        self.assertContains(response, "overdue invoice")
        self.assertContains(response, "new enquiry")
        self.assertEqual(response.context["paid_subscription_count"], 1)
        self.assertEqual(response.context["open_invoice_count"], 1)
        self.assertEqual(response.context["outstanding_amount_total"], Decimal("125.00"))
        self.assertEqual(response.context["pending_demo_request_count"], 1)
