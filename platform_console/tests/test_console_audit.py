"""Regression tests for the Platform Console audit (D28)."""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone
from django_pgschemas.schema import activate_public

from platform_console.forms.tenants import TenantFeatureForm
from tenancy.entitlements import feature_enabled, quota_limit
from tenancy.models import (
    InvoiceStatus,
    OnboardingSession,
    OnboardingStatus,
    PlanTier,
    PlatformAuditLog,
    PlatformJob,
    PlatformJobStatus,
    ProfessionalServiceItem,
    SupportTicket,
    SupportTicketMessage,
    Tenant,
    TenantCapacityException,
    TenantFeatureEntitlement,
    TenantInvoice,
    TenantPayment,
    TenantSMSWallet,
    TenantSubscription,
    WhatsAppUsageCharge,
)
from tenancy.services.features import SELECTABLE_FEATURES, update_feature_entitlements
from tenancy.services.payments import record_payment
from tenancy.services.sms_billing import top_up
from tenancy.services.subscriptions import update_subscription
from tenancy.services.tickets import add_support_ticket_message
from tenancy.testing import create_public_tenant

HOST = "platform.example.test"
SCHEMA = "audit_school"
SCHOOL_URL = f"/schools/{SCHEMA}/"


@override_settings(
    ALLOWED_HOSTS=[HOST],
    PLATFORM_ADMIN_DOMAIN=HOST,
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
        "platform_console.tests.test_tenants.PlatformRequestMarkerMiddleware",
    ],
)
class ConsoleAuditTestCase(TestCase):
    password = "a-strong-test-password"

    def setUp(self):
        cache.clear()
        activate_public()
        self.tenant = create_public_tenant(
            self, name="Audit School", schema_name=SCHEMA, is_active=False
        )
        TenantSubscription.objects.create(
            tenant=self.tenant, plan_tier=PlanTier.STARTER
        )
        self.owner = get_user_model().objects.create_user(
            username="audit-owner", password=self.password
        )
        self.owner.groups.add(Group.objects.create(name="platform_owner"))
        self.client.force_login(self.owner)

    def get(self, url):
        return self.client.get(url, HTTP_HOST=HOST)

    def post(self, url, **data):
        return self.client.post(url, data, HTTP_HOST=HOST)

    def messages_from(self, response):
        return " ".join(str(item) for item in get_messages(response.wsgi_request))

    def invoice(self, **values):
        defaults = {
            "tenant": self.tenant,
            "invoice_number": "INV-AUDIT-1",
            "status": InvoiceStatus.ISSUED,
            "billing_period_start": date(2026, 9, 1),
            "billing_period_end": date(2026, 12, 20),
            "due_date": date(2027, 1, 30),
            "subtotal": Decimal("1000.00"),
            "total_amount": Decimal("1000.00"),
        }
        return TenantInvoice.objects.create(**{**defaults, **values})


class PlanAndFeatureTests(ConsoleAuditTestCase):
    def test_unticked_feature_is_switched_off(self):
        update_subscription(
            self.tenant,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
        )
        keep = [key for key in SELECTABLE_FEATURES if key != "student_identity"]

        self.post(f"{SCHOOL_URL}features/", boolean_features=keep)

        features = TenantSubscription.objects.get(tenant=self.tenant).features
        self.assertFalse(features["student_identity"])
        self.assertFalse(features["student_id_cards"])
        self.assertTrue(features["movement_safety"])
        self.assertFalse(
            TenantFeatureEntitlement.objects.filter(
                tenant=self.tenant,
                feature_group_key="student_identity",
                is_active=True,
            ).exists()
        )
        cache.clear()
        self.assertFalse(feature_enabled("student_identity", schema_name=SCHEMA))

    def test_old_feature_names_are_not_shown_twice(self):
        choices = [key for key, _ in TenantFeatureForm().fields["boolean_features"].choices]

        self.assertIn("student_identity", choices)
        self.assertNotIn("student_id_cards", choices)

    def test_old_feature_name_can_switch_a_group_on_but_not_undo_switching_it_off(self):
        update_feature_entitlements(
            self.tenant,
            operator="test",
            boolean_values={"boarding_management": False, "roll_call": True},
        )
        self.tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertFalse(self.tenant.subscription.features["boarding_management"])

        update_feature_entitlements(
            self.tenant,
            operator="test",
            boolean_values={"boarding_management": False, "roll_call": True},
        )
        self.assertTrue(self.tenant.subscription.features["boarding_management"])

    def test_plan_change_uses_the_new_plan_limits(self):
        update_subscription(
            self.tenant,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
        )
        self.assertEqual(quota_limit("max_students", schema_name=SCHEMA), 500)

        page = self.get(f"{SCHOOL_URL}?tab=plan").context["subscription_form"]
        values = {name: page[name].value() for name in page.fields}
        self.post(
            f"{SCHOOL_URL}subscription/",
            **{name: value for name, value in values.items() if value is not None}
            | {"plan_tier": "premium"},
        )

        cache.clear()
        self.assertEqual(quota_limit("max_students", schema_name=SCHEMA), 2500)
        event = PlatformAuditLog.objects.filter(action="subscription_update").first()
        self.assertEqual(
            event.metadata["changes"]["limits_replaced"]["max_students"], 500
        )

    def test_leaving_enterprise_clears_its_agreed_capacity(self):
        update_subscription(
            self.tenant,
            operator="test",
            plan_tier=PlanTier.ENTERPRISE,
            custom_student_capacity=9000,
        )
        update_subscription(self.tenant, operator="test", plan_tier=PlanTier.STANDARD)

        cache.clear()
        self.assertEqual(quota_limit("max_students", schema_name=SCHEMA), 1500)

    def test_saving_the_same_plan_keeps_a_school_specific_limit(self):
        update_subscription(
            self.tenant,
            operator="test",
            feature_overrides={"max_students": 650},
        )
        update_subscription(self.tenant, operator="test", plan_tier=PlanTier.STARTER)

        cache.clear()
        self.assertEqual(quota_limit("max_students", schema_name=SCHEMA), 650)


class BillingTests(ConsoleAuditTestCase):
    def pay(self, invoice, **values):
        data = {"method": "cash", "payment_ref": "REF-1", "amount": "1000", **values}
        return self.post(f"/billing/invoices/{invoice.invoice_number}/paid/", **data)

    def test_payment_renews_but_does_not_activate_a_school_that_is_not_ready(self):
        response = self.pay(self.invoice())

        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.is_active)
        self.assertIn("is still inactive", self.messages_from(response))
        subscription = TenantSubscription.objects.get(tenant=self.tenant)
        self.assertEqual(subscription.subscription_end, date(2026, 12, 20))
        event = PlatformAuditLog.objects.get(action="subscription_activate")
        self.assertIn("stays inactive", event.detail)

    def test_payment_activates_a_school_that_passes_the_checks(self):
        with patch("tenancy.services.payments.set_tenant_status") as set_status:
            self.pay(self.invoice())

        self.assertEqual(set_status.call_args.args[0].pk, self.tenant.pk)
        self.assertTrue(set_status.call_args.kwargs["is_active"])

    def test_part_paid_invoice_must_be_refunded_before_it_is_cancelled(self):
        invoice = self.invoice()
        self.pay(invoice, amount="400")
        url = f"/billing/invoices/{invoice.invoice_number}/"

        page = self.get(url)
        self.assertNotContains(page, f'action="{url}cancel/"')
        self.assertContains(page, "first refund the GHS 400.00")
        response = self.post(f"{url}cancel/")
        self.assertIn("Record a refund", self.messages_from(response))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.ISSUED)

        self.pay(invoice, amount="400", payment_ref="REFUND-1", is_refund="on")
        self.post(f"{url}cancel/")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.CANCELLED)

    def test_money_left_on_a_cancelled_invoice_can_be_refunded(self):
        invoice = self.invoice()
        self.pay(invoice, amount="400")
        TenantInvoice.objects.filter(pk=invoice.pk).update(
            status=InvoiceStatus.CANCELLED
        )
        self.assertContains(
            self.get(f"/billing/invoices/{invoice.invoice_number}/"), "Record refund"
        )

        self.pay(invoice, amount="400", payment_ref="REFUND-1", is_refund="on")
        self.pay(invoice, amount="50", payment_ref="LATE-1")

        invoice = TenantInvoice.objects.get(pk=invoice.pk)
        self.assertEqual(invoice.status, InvoiceStatus.CANCELLED)
        self.assertEqual(invoice.amount_paid, Decimal("0.00"))
        self.assertEqual(TenantPayment.objects.count(), 2)

    def test_refunding_an_overpayment_does_not_settle_the_invoice_again(self):
        invoice = self.invoice()
        self.pay(invoice, amount="1100")
        invoice.refresh_from_db()
        paid_at = invoice.paid_at

        with patch("tenancy.services.payments.set_tenant_status") as set_status:
            self.pay(invoice, amount="100", payment_ref="REFUND-1", is_refund="on")

        set_status.assert_not_called()
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.PAID)
        self.assertEqual(invoice.paid_at, paid_at)

    def test_same_top_up_reference_is_credited_once(self):
        first = self.post(f"{SCHOOL_URL}sms-topup/", amount="50", reference="MOMO-1")
        second = self.post(f"{SCHOOL_URL}sms-topup/", amount="50", reference=" momo-1 ")

        self.assertIn("Credited", self.messages_from(first))
        self.assertContains(second, "already been credited")
        wallet = TenantSMSWallet.objects.get(tenant=self.tenant)
        self.assertEqual(wallet.balance_amount, Decimal("50.00"))

    def test_top_ups_without_a_reference_are_kept_apart(self):
        top_up(self.tenant, amount=Decimal("10"))
        wallet = top_up(self.tenant, amount=Decimal("10"))

        self.assertEqual(wallet.balance_amount, Decimal("20.00"))

    def test_dashboard_counts_only_what_is_still_owed(self):
        record_payment(self.invoice(), amount=Decimal("400"), reference="P-1")
        self.invoice(
            invoice_number="INV-AUDIT-2",
            billing_period_start=date(2027, 1, 1),
            billing_period_end=date(2027, 4, 1),
            currency="USD",
            total_amount=Decimal("70.00"),
        )

        response = self.get("/")

        self.assertContains(response, "GHS 600.00 outstanding")
        self.assertContains(response, "USD 70.00 outstanding")

    def test_data_migration_minimum_price_is_enforced(self):
        url = f"{SCHOOL_URL}services/add/"
        service = {
            "service_type": "additional_migration",
            "description": "Old records",
            "quantity": "1",
        }

        response = self.post(url, unit_price="299.99", **service)
        self.assertContains(response, "starts from GH₵300.00")
        self.assertFalse(ProfessionalServiceItem.objects.exists())

        self.post(url, unit_price="300", **service)
        self.assertEqual(
            ProfessionalServiceItem.objects.get().total_amount, Decimal("300.00")
        )

    def test_invoice_without_a_school_is_explained(self):
        response = self.post(
            "/billing/generate/",
            tenant="",
            billing_start="2026-09-01",
            billing_end="2026-12-20",
        )

        self.assertContains(response, "Choose a school to invoice.")
        self.assertContains(response, 'value="2026-12-20"')

    def test_missing_capacity_exception_is_explained(self):
        response = self.post(f"{SCHOOL_URL}capacity-exception/9999/revoke/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("no longer exist", self.messages_from(response))

    def test_print_button_works_with_the_content_security_policy(self):
        page = self.get(f"/billing/invoices/{self.invoice().invoice_number}/")

        self.assertNotContains(page, "onclick=")
        self.assertContains(page, "data-print-page")


class OnboardingFlowTests(ConsoleAuditTestCase):
    def session(self, **values):
        defaults = {
            "operator": "audit-owner",
            "status": OnboardingStatus.READY,
            "current_step": 5,
            "completed_step": 4,
            "step_data": {
                "school_name": "Queue High",
                "schema_name": "queue_high",
                "domain": "queue.example.test",
                "enabled_levels": ["SHS"],
                "residency_mode": "mixed",
            },
        }
        return OnboardingSession.objects.create(**{**defaults, **values})

    def test_opening_a_new_setup_saves_nothing_until_the_first_step(self):
        self.get("/onboarding/new/")
        self.assertEqual(OnboardingSession.objects.count(), 0)

        self.assertEqual(self.post("/onboarding/new/", step="1").status_code, 200)
        self.assertEqual(OnboardingSession.objects.count(), 0)

        response = self.post("/onboarding/new/", step="4")
        self.assertRedirects(
            response, "/onboarding/new/", fetch_redirect_response=False
        )

    def test_first_step_creates_one_draft(self):
        response = self.post(
            "/onboarding/new/",
            step="1",
            school_name="New High",
            schema_name="new_high",
            domain="new-high.example.test",
            enabled_levels=["SHS"],
            residency_mode="mixed",
            confirmed="on",
        )

        session = OnboardingSession.objects.get()
        self.assertRedirects(
            response, f"/onboarding/{session.pk}/", fetch_redirect_response=False
        )
        self.assertEqual(session.completed_step, 1)
        self.assertEqual(session.step_data["school_name"], "New High")

    def test_setup_is_queued_once(self):
        session = self.session()
        self.post(f"/onboarding/{session.pk}/provision/")
        response = self.post(f"/onboarding/{session.pk}/provision/")

        self.assertEqual(PlatformJob.objects.count(), 1)
        self.assertIn("already been queued", self.messages_from(response))

    def test_a_finished_setup_is_never_sent_back(self):
        session = self.session(
            status=OnboardingStatus.IN_PROGRESS, current_step=9, completed_step=8
        )

        self.post(f"/onboarding/{session.pk}/provision/")

        session.refresh_from_db()
        self.assertEqual(session.current_step, 9)
        self.assertEqual(session.status, OnboardingStatus.IN_PROGRESS)
        self.assertFalse(PlatformJob.objects.exists())

    def test_failed_setup_is_on_the_board_and_can_be_repeated(self):
        job = PlatformJob.objects.create(
            kind="onboarding.provision", status=PlatformJobStatus.FAILED
        )
        session = self.session(status=OnboardingStatus.CANCELLED, job=job)

        page = self.get("/onboarding/")
        self.assertContains(page, "Setup failed")
        self.assertContains(page, "Queue High")

        self.post(f"/onboarding/{session.pk}/provision/")
        session.refresh_from_db()
        self.assertEqual(session.status, OnboardingStatus.PROVISIONING)
        self.assertNotEqual(session.job_id, job.pk)
        self.assertNotContains(self.get("/onboarding/"), "Setup failed")

    def test_interrupted_run_is_closed_when_a_new_one_replaces_it(self):
        job = PlatformJob.objects.create(
            kind="onboarding.provision", status=PlatformJobStatus.RUNNING
        )
        PlatformJob.objects.filter(pk=job.pk).update(
            updated_at=timezone.now() - timedelta(hours=1)
        )
        session = self.session(status=OnboardingStatus.PROVISIONING, job=job)

        self.post(f"/onboarding/{session.pk}/provision/")

        job.refresh_from_db()
        self.assertEqual(job.status, PlatformJobStatus.FAILED)
        self.assertEqual(PlatformJob.objects.count(), 2)


class SchoolPageTests(ConsoleAuditTestCase):
    counts = {
        "enrolled_students": 120,
        "total_students": 130,
        "staff_accounts": 9,
        "dormitories": 0,
        "sms_sent": 0,
        "sms_failed": 0,
        "sms_queued": 0,
        "exeats_count": 0,
        "id_exports_count": 0,
        "roll_calls_count": 0,
    }

    def test_half_finished_school_still_opens(self):
        for tab in ("overview", "domains", "plan", "features", "usage", "backups", "audit"):
            with self.subTest(tab=tab):
                self.assertEqual(self.get(f"{SCHOOL_URL}?tab={tab}").status_code, 200)

        self.assertContains(
            self.get(f"{SCHOOL_URL}?tab=usage"), "is not fully set up yet"
        )

    def test_usage_shows_real_limits_and_balances(self):
        TenantCapacityException.objects.create(
            tenant=self.tenant,
            dimension="students",
            extra_allowance=50,
            starts_at=timezone.localdate(),
            ends_at=timezone.localdate() + timedelta(days=5),
            reason="Late batch",
        )
        top_up(self.tenant, amount=Decimal("75"), reference="WALLET-1")
        for number, status in enumerate(("pending", "pending_pricing")):
            WhatsAppUsageCharge.objects.create(
                tenant=self.tenant,
                meta_message_id=f"wamid.audit.{number}",
                category="utility",
                billable=True,
                status=status,
                meta_cost_usd=Decimal("0.01"),
                fx_rate=Decimal("15"),
                ghs_charge=Decimal("4.20"),
                occurred_at=timezone.now(),
            )
        cache.clear()

        with patch("tenancy.services.usage._school_counts", return_value=self.counts):
            usage = self.get(f"{SCHOOL_URL}?tab=usage")
            plan = self.get(f"{SCHOOL_URL}?tab=plan")

        self.assertContains(usage, "of 550 (500 in the plan + 50 extra)")
        self.assertContains(usage, "GHS 75.00")
        self.assertContains(usage, "GHS 4.20")
        self.assertContains(usage, "1 waiting for a price")
        self.assertContains(plan, "550 (500 in the plan + 50 extra)")

    def test_only_current_capacity_exceptions_are_listed_as_active(self):
        today = timezone.localdate()
        for reason, ends_at in (
            ("Old batch", today - timedelta(days=1)),
            ("Current batch", today),
        ):
            TenantCapacityException.objects.create(
                tenant=self.tenant,
                dimension="students",
                extra_allowance=10,
                starts_at=today - timedelta(days=30),
                ends_at=ends_at,
                reason=reason,
            )

        page = self.get(f"{SCHOOL_URL}?tab=plan")

        self.assertContains(page, "Current batch")
        self.assertNotContains(page, "Old batch")

    def test_filtered_list_still_shows_how_many_schools_are_registered(self):
        self.assertContains(self.get("/schools/"), "1 registered school")
        self.assertContains(
            self.get("/schools/?q=nothing"), "Showing 0 of 1 registered school"
        )


class SupportTests(ConsoleAuditTestCase):
    def setUp(self):
        super().setUp()
        self.ticket = SupportTicket.objects.create(
            tenant=self.tenant, subject="Help", requester_name="Head"
        )

    def test_school_reply_shows_its_author_and_is_not_our_first_response(self):
        add_support_ticket_message(
            self.ticket,
            body="Any news?",
            author=None,
            author_username="school-head",
            is_internal=False,
            operator="school-head",
        )

        page = self.get(f"/support/tickets/{self.ticket.pk}/")
        self.assertContains(page, "school-head")
        self.assertNotContains(page, "System</p>")
        self.assertIsNone(self.ticket.first_response_at)

        self.post(
            f"/support/tickets/{self.ticket.pk}/", action="message", body="On it."
        )
        self.ticket.refresh_from_db()
        self.assertIsNotNone(self.ticket.first_response_at)
        self.assertEqual(SupportTicketMessage.objects.last().author, self.owner)

    def test_school_account_is_never_stored_as_a_platform_account(self):
        # A school's user can have the same id as a platform operator.
        with patch("tenancy.services.tickets.get_current_schema") as current_schema:
            current_schema.return_value.schema_name = SCHEMA
            message = add_support_ticket_message(
                self.ticket,
                body="Hello",
                author=self.owner,
                is_internal=False,
                operator="school-head",
            )

        self.assertIsNone(message.author)
        self.assertEqual(message.author_username, "audit-owner")
        self.assertIsNone(self.ticket.first_response_at)

    def test_reopened_ticket_loses_its_old_dates(self):
        url = f"/support/tickets/{self.ticket.pk}/"
        for status in ("resolved", "closed"):
            self.post(url, action="update", status=status, priority="normal")
        self.ticket.refresh_from_db()
        self.assertIsNotNone(self.ticket.resolved_at)
        self.assertIsNotNone(self.ticket.closed_at)

        self.post(url, action="update", status="open", priority="normal")

        self.ticket.refresh_from_db()
        self.assertIsNone(self.ticket.resolved_at)
        self.assertIsNone(self.ticket.closed_at)

    def test_opening_support_access_changes_nothing(self):
        create_public_tenant(self, name="No Plan", schema_name="no_plan_school")

        self.assertContains(self.get("/support/access/"), "No Plan")

        self.assertEqual(TenantSubscription.objects.count(), 1)


class SignInTests(ConsoleAuditTestCase):
    def sign_in(self, target):
        self.client.logout()
        return self.client.post(
            "/login/",
            {"username": "audit-owner", "password": self.password},
            query_params={"next": target},
            HTTP_HOST=HOST,
        )["Location"]

    def test_operator_returns_to_the_page_they_asked_for(self):
        self.client.logout()
        self.assertEqual(
            self.get("/billing/?status=overdue")["Location"],
            "/login/?next=/billing/%3Fstatus%3Doverdue",
        )
        self.assertEqual(
            self.sign_in("/billing/?status=overdue"), "/billing/?status=overdue"
        )

    def test_unsafe_or_form_addresses_open_the_overview(self):
        for target in (
            "",
            "https://evil.example/",
            "//evil.example/billing/",
            "/\\evil.example",
            "javascript:alert(1)",
            "/billing/generate/",
            "/logout/",
            "/not-a-page/",
        ):
            with self.subTest(target=target):
                self.assertEqual(self.sign_in(target), "/")


class ActivationRuleTests(ConsoleAuditTestCase):
    def test_validation_reason_is_returned_to_the_caller(self):
        with patch(
            "tenancy.services.payments.set_tenant_status",
            side_effect=ValidationError("Set up a calendar first."),
        ):
            payment = record_payment(
                self.invoice(), amount=Decimal("1000"), reference="FULL-1"
            )

        self.assertEqual(payment.activation_error, "Set up a calendar first.")
