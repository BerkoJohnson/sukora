from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.db import connections
from django.test import TestCase

from tenancy.models import (
    BillingCycle,
    InvoiceStatus,
    PlanTier,
    SubscriptionPackageConfig,
    TenantInvoice,
    TenantSubscription,
)
from tenancy.services.invoicing import (
    calculate_three_pillar_charges,
    cancel_invoice,
    generate_invoice,
    generate_invoice_number,
    issue_invoice,
    mark_overdue_invoices,
)
from tenancy.testing import create_public_tenant


class InvoiceServiceTests(TestCase):
    def setUp(self):
        self.tenant = create_public_tenant(
            self,
            name="Billing Test School",
            schema_name="billing_test_school",
            is_active=True,
        )
        TenantSubscription.objects.create(
            tenant=self.tenant,
            plan_tier=PlanTier.PILOT,
        )

    def test_invoice_number_is_sequence_based(self):
        TenantInvoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-BILLING_TEST_SCHOOL-202612-001",
            status=InvoiceStatus.DRAFT,
            billing_period_start=date(2026, 12, 1),
            billing_period_end=date(2026, 12, 31),
            due_date=date(2026, 12, 31),
            total_amount=Decimal("1.00"),
        )
        number = generate_invoice_number(
            "billing_test_school",
            date(2026, 12, 1),
        )
        self.assertEqual(number, "INV-BILLING_TEST_SCHOOL-202612-002")

    def test_generate_invoice_rejects_a_reversed_period(self):
        with self.assertRaisesMessage(
            ValueError,
            "Billing start date must be before or equal to end date.",
        ):
            generate_invoice(
                self.tenant,
                start_date=date(2026, 12, 31),
                end_date=date(2026, 12, 1),
            )

    def test_annual_invoice_uses_the_configured_annual_package_price(self):
        subscription = TenantSubscription.objects.get(tenant=self.tenant)
        subscription.plan_tier = PlanTier.STARTER
        subscription.billing_cycle = BillingCycle.ANNUALLY
        subscription.save(update_fields=["plan_tier", "billing_cycle"])
        SubscriptionPackageConfig.objects.update_or_create(
            plan_tier=PlanTier.STARTER,
            defaults={
                "name": "Starter",
                "monthly_price": Decimal("350.00"),
                "termly_price": Decimal("900.00"),
                "annual_price": Decimal("2500.00"),
            },
        )

        schema_cursor = MagicMock()
        schema_cursor.__enter__.return_value.fetchone.return_value = (1,)
        db_connection = connections["default"]
        real_cursor = db_connection.cursor
        cursor_calls = 0

        def cursor_side_effect(*args, **kwargs):
            nonlocal cursor_calls
            cursor_calls += 1
            if cursor_calls == 1:
                return schema_cursor
            return real_cursor(*args, **kwargs)

        with (
            patch.object(db_connection, "cursor", side_effect=cursor_side_effect),
            patch(
                "tenancy.services.invoicing.effective_quota_limit",
                return_value=None,
            ),
        ):
            calculation = calculate_three_pillar_charges(
                self.tenant,
                subscription,
                date(2026, 12, 1),
                date(2027, 11, 30),
                include_whatsapp=False,
                include_services=False,
            )

        base_line = next(
            item for item in calculation["line_items"] if item["category"] == "base"
        )
        self.assertEqual(base_line["unit_price"], Decimal("2500.00"))
        self.assertEqual(base_line["line_total"], Decimal("2500.00"))
        self.assertEqual(base_line["quantity"], Decimal("1.00"))
        self.assertEqual(calculation["discount_amount"], Decimal("0.00"))
        self.assertIsNone(calculation["commercial_snapshot"]["enrolled_student_count"])

    def test_enrolled_student_census_counts_only_enrolled_status_in_snapshot(self):
        subscription = TenantSubscription.objects.get(tenant=self.tenant)
        subscription.plan_tier = PlanTier.STARTER
        subscription.billing_cycle = BillingCycle.TERMLY
        subscription.save(update_fields=["plan_tier", "billing_cycle"])

        db_connection = connections["default"]
        real_cursor = db_connection.cursor

        class CensusTableCursorProxy:
            def __init__(self, inner):
                self._inner = inner
                self._force_table_present = False

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, exc_type, exc, tb):
                return self._inner.__exit__(exc_type, exc, tb)

            def execute(self, sql, params=None):
                sql_str = str(sql)
                self._force_table_present = "information_schema.tables" in sql_str
                if self._force_table_present:
                    return None
                return self._inner.execute(sql, params)

            def fetchone(self):
                if self._force_table_present:
                    return (1,)
                return self._inner.fetchone()

            def __getattr__(self, name):
                return getattr(self._inner, name)

        def cursor_side_effect(*args, **kwargs):
            return CensusTableCursorProxy(real_cursor(*args, **kwargs))

        mock_qs = MagicMock()
        mock_qs.count.return_value = 42

        with (
            patch.object(db_connection, "cursor", side_effect=cursor_side_effect),
            patch("core.models.Student") as mock_student_model,
            patch("tenancy.services.invoicing.effective_quota_limit", return_value=500),
        ):
            mock_student_model.EnrollmentStatus.ENROLLED = "Enrolled"
            mock_student_model.objects.filter.return_value = mock_qs
            calculation = calculate_three_pillar_charges(
                self.tenant,
                subscription,
                date(2026, 9, 1),
                date(2026, 11, 30),
                include_whatsapp=False,
                include_services=False,
            )

        mock_student_model.objects.filter.assert_called_once_with(status="Enrolled")
        self.assertEqual(calculation["commercial_snapshot"]["enrolled_student_count"], 42)

    @patch("tenancy.services.invoicing.calculate_three_pillar_charges")
    def test_generation_rechecks_for_a_concurrent_invoice(self, calculate):
        def create_racing_invoice(*args, **kwargs):
            TenantInvoice.objects.create(
                tenant=self.tenant,
                invoice_number="INV-BILLING_TEST_SCHOOL-202609-001",
                status=InvoiceStatus.DRAFT,
                billing_period_start=date(2026, 9, 1),
                billing_period_end=date(2026, 9, 30),
                total_amount=Decimal("100.00"),
            )
            return {
                "subtotal_before_discount": Decimal("100.00"),
                "discount_amount": Decimal("0.00"),
                "subtotal": Decimal("100.00"),
                "tax": Decimal("0.00"),
                "total": Decimal("100.00"),
                "taxable": False,
                "tax_breakdown": [],
                "commercial_snapshot": {},
                "line_items": [],
                "service_items": [],
            }

        calculate.side_effect = create_racing_invoice
        with self.assertRaisesMessage(ValueError, "Active invoice already exists"):
            generate_invoice(
                self.tenant,
                start_date=date(2026, 9, 1),
                end_date=date(2026, 9, 30),
            )

        self.assertEqual(
            TenantInvoice.objects.filter(
                tenant=self.tenant,
                billing_period_start=date(2026, 9, 1),
                billing_period_end=date(2026, 9, 30),
            ).count(),
            1,
        )

    def test_cancel_rechecks_status_after_loading_stale_invoice(self):
        invoice = TenantInvoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-BILLING_TEST_SCHOOL-202611-001",
            status=InvoiceStatus.ISSUED,
            billing_period_start=date(2026, 11, 1),
            billing_period_end=date(2026, 11, 30),
            total_amount=Decimal("100.00"),
        )
        TenantInvoice.objects.filter(pk=invoice.pk).update(status=InvoiceStatus.PAID)

        with self.assertRaisesMessage(
            ValueError,
            "Cannot cancel an invoice that has already been paid.",
        ):
            cancel_invoice(invoice, operator="test")

    def test_issue_rechecks_status_after_loading_stale_invoice(self):
        invoice = TenantInvoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-BILLING_TEST_SCHOOL-202610-001",
            status=InvoiceStatus.ISSUED,
            billing_period_start=date(2026, 10, 1),
            billing_period_end=date(2026, 10, 31),
            total_amount=Decimal("100.00"),
        )
        TenantInvoice.objects.filter(pk=invoice.pk).update(
            status=InvoiceStatus.CANCELLED
        )

        with self.assertRaisesMessage(
            ValueError,
            "A cancelled invoice cannot be issued.",
        ):
            issue_invoice(invoice, operator="test")

    def test_a_school_is_not_billed_twice_for_the_same_days(self):
        first = generate_invoice(
            self.tenant, start_date=date(2027, 1, 1), end_date=date(2027, 4, 30)
        )
        for start, end in (
            (date(2027, 4, 30), date(2027, 8, 31)),
            (date(2026, 9, 1), date(2027, 1, 1)),
            (date(2027, 2, 1), date(2027, 2, 28)),
            (date(2026, 12, 1), date(2027, 5, 31)),
        ):
            with self.subTest(start=start), self.assertRaisesMessage(
                ValueError, "2027-01-01 to 2027-04-30"
            ):
                generate_invoice(self.tenant, start_date=start, end_date=end)
        generate_invoice(
            self.tenant, start_date=date(2027, 5, 1), end_date=date(2027, 8, 31)
        )
        cancel_invoice(first, operator="test")
        generate_invoice(
            self.tenant, start_date=date(2027, 2, 1), end_date=date(2027, 2, 28)
        )

    def test_an_invoice_with_nothing_to_pay_is_settled_when_issued(self):
        TenantSubscription.objects.filter(tenant=self.tenant).delete()
        subscription = TenantSubscription.objects.create(
            tenant=self.tenant, plan_tier=PlanTier.FREE
        )
        self.tenant.refresh_from_db()
        invoice = generate_invoice(
            self.tenant, start_date=date(2027, 1, 1), end_date=date(2027, 4, 30)
        )
        self.assertEqual(invoice.total_amount, 0)
        issue_invoice(invoice, operator="test")
        invoice.refresh_from_db()
        subscription.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.PAID)
        self.assertIsNotNone(invoice.paid_at)
        self.assertEqual(subscription.subscription_end, date(2027, 4, 30))
        mark_overdue_invoices(date(2027, 12, 1))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, InvoiceStatus.PAID)

    def test_issued_invoice_past_due_date_is_marked_overdue(self):
        invoice = TenantInvoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-BILLING_TEST_SCHOOL-202611-001",
            status=InvoiceStatus.ISSUED,
            billing_period_start=date(2026, 11, 1),
            billing_period_end=date(2026, 11, 30),
            due_date=date(2026, 11, 30),
            total_amount=Decimal("100.00"),
        )
        marked = mark_overdue_invoices(as_of=date(2026, 12, 1))
        invoice.refresh_from_db()
        self.assertEqual(marked, 1)
        self.assertEqual(invoice.status, InvoiceStatus.OVERDUE)
