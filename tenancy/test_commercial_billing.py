from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.client import RequestFactory
from django.utils import timezone
from django_pgschemas.schema import activate, activate_public

from tenancy.entitlements import (
    effective_quota_limit,
    ensure_quota_available,
    feature_enabled,
)
from tenancy.models import (
    BillingCycle,
    CapacityWarningLog,
    FXRateRecord,
    InvoiceStatus,
    PlanTier,
    ProfessionalServiceItem,
    SMSPlatformPricing,
    SMSTransaction,
    TaxComponent,
    TaxConfiguration,
    Tenant,
    TenantCapacityException,
    TenantFeatureEntitlement,
    TenantInvoice,
    TenantPayment,
    TenantSMSWallet,
    TenantSubscription,
    WhatsAppPlatformConfig,
    WhatsAppUsageCharge,
)
from tenancy.services.capacity import (
    capacity_status,
    grant_capacity_exception,
    recalculate_and_notify_capacity,
)
from tenancy.services.features import (
    grant_feature_entitlement,
    revoke_feature_entitlement,
)
from tenancy.services.invoicing import (
    calculate_three_pillar_charges,
    generate_invoice,
    issue_invoice,
)
from tenancy.services.lifecycle import subscription_lifecycle
from tenancy.services.payments import record_payment
from tenancy.services.sms_billing import (
    InsufficientSMSBalanceError,
    refund as sms_refund,
    reserve as sms_reserve,
    top_up as sms_top_up,
)
from tenancy.services.subscriptions import (
    PUBLISHED_PACKAGE_PRICES,
    update_subscription,
)
from tenancy.services.tax import calculate_tax, calculate_tax_breakdown
from tenancy.services.tenant_portal import tenant_billing_snapshot
from tenancy.services.whatsapp_billing import record_usage as record_whatsapp_usage


class CommercialPricingUnitTests(SimpleTestCase):
    def test_tax_is_locked_off_at_launch(self):
        with override_settings(TAXABLE=False):
            self.assertEqual(calculate_tax(Decimal("1000.00")), Decimal("0.00"))

    def test_capacity_warning_and_block_thresholds(self):
        self.assertEqual(capacity_status(79, 100)["status"], "ok")
        self.assertEqual(capacity_status(80, 100)["status"], "warning")
        self.assertEqual(capacity_status(90, 100)["status"], "critical")
        self.assertEqual(capacity_status(100, 100)["status"], "blocked")

    def test_published_package_and_cycles_match_agreed_figures(self):
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.STARTER][BillingCycle.MONTHLY], Decimal("350.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.STARTER][BillingCycle.TERMLY], Decimal("900.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.STARTER][BillingCycle.ANNUALLY], Decimal("2565.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.STANDARD][BillingCycle.MONTHLY], Decimal("950.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.STANDARD][BillingCycle.TERMLY], Decimal("2500.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.STANDARD][BillingCycle.ANNUALLY], Decimal("7125.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.PREMIUM][BillingCycle.MONTHLY], Decimal("1700.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.PREMIUM][BillingCycle.TERMLY], Decimal("4500.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.PREMIUM][BillingCycle.ANNUALLY], Decimal("12825.00"))


class MultiTenantCommercialSystemTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        activate_public()
        cls.tenant_a = Tenant.objects.create(
            name="Alpha Senior High",
            schema_name="alpha_billing_test",
            is_active=True,
        )
        cls.tenant_b = Tenant.objects.create(
            name="Beta Senior High",
            schema_name="beta_billing_test",
            is_active=True,
        )
        activate_public()

    def setUp(self):
        activate_public()

    def test_starter_core_features_enabled_and_paid_addons_excluded(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.TERMLY,
        )
        self.assertTrue(feature_enabled("academic_features", schema_name=self.tenant_a.schema_name))
        self.assertTrue(feature_enabled("roster_import", schema_name=self.tenant_a.schema_name))
        for paid_group in (
            "student_identity",
            "boarding_management",
            "movement_safety",
            "student_welfare",
            "guardian_communication",
            "insights_reporting",
        ):
            self.assertFalse(
                feature_enabled(paid_group, schema_name=self.tenant_a.schema_name),
                f"{paid_group} should default False on Starter",
            )
        # Legacy aliases resolve cleanly onto canonical groups
        self.assertFalse(feature_enabled("roll_call", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("exeat_gate", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("sick_bay", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("sms_dispatch", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("advanced_reports", schema_name=self.tenant_a.schema_name))

    def test_standard_includes_only_student_identity_and_premium_includes_all(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STANDARD,
            apply_plan_defaults=True,
        )
        self.assertTrue(feature_enabled("student_identity", schema_name=self.tenant_a.schema_name))
        self.assertTrue(feature_enabled("student_id_cards", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("boarding_management", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("movement_safety", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("guardian_communication", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("priority_support", schema_name=self.tenant_a.schema_name))

        update_subscription(
            self.tenant_b,
            operator="test",
            plan_tier=PlanTier.PREMIUM,
            apply_plan_defaults=True,
        )
        for grp in (
            "student_identity",
            "boarding_management",
            "movement_safety",
            "student_welfare",
            "guardian_communication",
            "insights_reporting",
            "priority_support",
        ):
            self.assertTrue(feature_enabled(grp, schema_name=self.tenant_b.schema_name))

    def test_admin_grant_and_expiry_and_revocation(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
        )
        grant_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            source=TenantFeatureEntitlement.Source.ADMIN_GRANT,
            operator="test",
            grant_reason="Trial house setup",
        )
        self.assertTrue(feature_enabled("boarding_management", schema_name=self.tenant_a.schema_name))
        self.assertTrue(feature_enabled("roll_call", schema_name=self.tenant_a.schema_name))

        # Admin-granted entitlements do NOT generate paid add-on charges
        calc = calculate_three_pillar_charges(
            self.tenant_a,
            self.tenant_a.subscription,
            date(2026, 9, 1),
            date(2026, 11, 30),
        )
        self.assertEqual(calc["subtotal"], Decimal("900.00"))

        revoke_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            operator="test",
            reason="Trial ended",
        )
        self.assertFalse(feature_enabled("boarding_management", schema_name=self.tenant_a.schema_name))

    def test_expired_or_future_paid_addons_are_not_added_to_invoices(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.TERMLY,
        )
        today = timezone.localdate()
        TenantFeatureEntitlement.objects.update_or_create(
            tenant=self.tenant_a,
            feature_group_key="boarding_management",
            defaults={
                "source": TenantFeatureEntitlement.Source.PAID_ADDON,
                "is_active": True,
                "revoked_at": None,
                "starts_at": today + timedelta(days=30),
            },
        )
        TenantFeatureEntitlement.objects.update_or_create(
            tenant=self.tenant_a,
            feature_group_key="student_welfare",
            defaults={
                "source": TenantFeatureEntitlement.Source.PAID_ADDON,
                "is_active": True,
                "revoked_at": None,
                "expires_at": today - timedelta(days=1),
            },
        )

        calc = calculate_three_pillar_charges(
            self.tenant_a,
            self.tenant_a.subscription,
            date(2026, 9, 1),
            date(2026, 11, 30),
        )
        self.assertEqual(calc["subtotal"], Decimal("900.00"))

    def test_annual_5_percent_discount_across_all_recurring_and_excludes_non_recurring(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.ANNUALLY,
            extra_student_blocks=2,
            priority_support_enabled=True,
        )
        grant_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            source=TenantFeatureEntitlement.Source.PAID_ADDON,
            operator="test",
        )
        grant_feature_entitlement(
            self.tenant_a,
            feature_group_key="student_welfare",
            source=TenantFeatureEntitlement.Source.PAID_ADDON,
            operator="test",
        )
        ProfessionalServiceItem.objects.create(
            tenant=self.tenant_a,
            service_type=ProfessionalServiceItem.ServiceType.REMOTE_TRAINING,
            description="Staff training session",
            quantity=Decimal("1.00"),
            unit_price=Decimal("500.00"),
            total_amount=Decimal("500.00"),
            status=ProfessionalServiceItem.Status.APPROVED,
            created_by="test",
        )
        FXRateRecord.objects.create(
            currency="USD",
            ghs_per_unit=Decimal("15.000000"),
            effective_at=timezone.now() - timedelta(hours=1),
            source="Bank of Ghana",
        )
        record_whatsapp_usage(
            self.tenant_a,
            meta_message_id="wamid.annual.1",
            category="utility",
            billable=True,
            meta_cost_usd=Decimal("0.010000"),
            occurred_at=timezone.now(),
        )
        # Recurring gross for 3 terms:
        # Starter (900*3 = 2700) + Boarding (300*3 = 900) + Welfare (200*3 = 600)
        # + 2 Extra capacity blocks (2*200*3 = 1200) + Priority support (300*3 = 900)
        # Total recurring gross = 6300.00 -> 5% discount = 315.00 -> net recurring = 5985.00
        # + WhatsApp (0.01 * 15 * 1.30 = 0.20) + Service (500.00) -> 6485.20
        invoice = generate_invoice(
            self.tenant_a,
            start_date=date.today() - timedelta(days=1),
            end_date=date.today() + timedelta(days=364),
            operator="test",
            sms_topup_amount=Decimal("100.00"),
        )
        self.assertEqual(invoice.discount_amount, Decimal("315.00"))
        self.assertEqual(invoice.subtotal, Decimal("6585.20"))
        self.assertEqual(invoice.tax_amount, Decimal("0.00"))
        self.assertEqual(invoice.total_amount, Decimal("6585.20"))

        # Historical snapshot preserves terms if package price changes later
        issue_invoice(invoice, operator="test")
        old_total = invoice.total_amount
        invoice.refresh_from_db()
        self.assertEqual(invoice.total_amount, old_total)
        self.assertEqual(invoice.commercial_snapshot["plan_tier"], PlanTier.STARTER)

    def test_monthly_rejects_extra_capacity_and_paid_addons(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.MONTHLY,
        )
        with self.assertRaises(ValueError):
            update_subscription(
                self.tenant_a,
                operator="test",
                extra_student_blocks=1,
            )
        grant_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            source=TenantFeatureEntitlement.Source.PAID_ADDON,
            operator="test",
        )
        with self.assertRaises(ValueError):
            calculate_three_pillar_charges(
                self.tenant_a,
                self.tenant_a.subscription,
                date(2026, 9, 1),
                date(2026, 9, 30),
            )

    def test_tax_configuration_disabled_vs_enabled_components(self):
        update_subscription(
            self.tenant_b,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.TERMLY,
        )
        TaxConfiguration.objects.update_or_create(id=1, defaults={"is_taxable": False})
        with override_settings(TAXABLE=True):
            # DB TaxConfiguration still False -> zero tax
            self.assertEqual(calculate_tax(Decimal("900.00")), Decimal("0.00"))

        TaxConfiguration.objects.update(is_taxable=True)
        with override_settings(TAXABLE=False):
            # settings.TAXABLE False overrides DB -> zero tax
            self.assertEqual(calculate_tax(Decimal("900.00")), Decimal("0.00"))

        with override_settings(TAXABLE=True):
            # NHIL 2.5% + GETFund 2.5% + VAT 15% = 20% on 900.00 = 180.00
            info = calculate_tax_breakdown(
                [{"line_total": Decimal("900.00"), "category": "base", "is_taxable": True}]
            )
            self.assertTrue(info["taxable"])
            self.assertEqual(info["tax_amount"], Decimal("180.00"))

            TaxComponent.objects.filter(code="VAT").update(
                calculation_mode=TaxComponent.CalculationMode.CASCADING_VAT_BASE
            )
            cascading = calculate_tax_breakdown(
                [{"line_total": Decimal("900.00"), "category": "base", "is_taxable": True}]
            )
            self.assertEqual(cascading["tax_amount"], Decimal("186.75"))

    def test_prepaid_sms_wallet_no_negative_and_idempotency_and_refund(self):
        SMSPlatformPricing.objects.create(
            provider_name="smsonlinegh",
            provider_unit_cost=Decimal("0.03080"),
            markup_percent=Decimal("30.00"),
            selling_price_per_segment=Decimal("0.0400"),
            is_active=True,
        )
        wallet = sms_top_up(
            self.tenant_a,
            amount=Decimal("0.40"),
            reference="MOMO-001",
            created_by="finance",
        )
        self.assertEqual(wallet.balance_segments, 10)
        self.assertEqual(wallet.balance_amount, Decimal("0.40"))

        # Reserve 6 segments (cost GH₵0.24)
        wallet = sms_reserve(
            self.tenant_a,
            6,
            recipient_count=2,
            segments_per_recipient=3,
            encoding="GSM-7",
            message_length=320,
            idempotency_key="msg-1",
        )
        self.assertEqual(wallet.balance_segments, 4)
        self.assertEqual(wallet.balance_amount, Decimal("0.16"))

        # Duplicate idempotency key does NOT deduct again
        wallet_dup = sms_reserve(
            self.tenant_a,
            6,
            idempotency_key="msg-1",
        )
        self.assertEqual(wallet_dup.balance_segments, 4)
        self.assertEqual(wallet_dup.balance_amount, Decimal("0.16"))

        # Insufficient balance raises error and leaves balance intact
        with self.assertRaises(InsufficientSMSBalanceError):
            sms_reserve(self.tenant_a, 5, idempotency_key="msg-2")
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance_amount, Decimal("0.16"))

        # Pre-send failure refund restores balance cleanly
        wallet = sms_refund(
            self.tenant_a,
            6,
            idempotency_key="msg-1-refund",
            reserve_key="msg-1",
            reason="Gateway unreachable",
        )
        self.assertEqual(wallet.balance_segments, 10)
        self.assertEqual(wallet.balance_amount, Decimal("0.40"))

    def test_whatsapp_categories_fx_markup_and_idempotency(self):
        FXRateRecord.objects.create(
            currency="USD",
            ghs_per_unit=Decimal("15.000000"),
            effective_at=timezone.now() - timedelta(minutes=10),
            source="Bank of Ghana",
        )
        # Marketing charge: 0.05 USD * 15 * 1.30 = 0.975 -> 0.98
        ch = record_whatsapp_usage(
            self.tenant_a,
            meta_message_id="wamid.mkt.1",
            category="marketing",
            billable=True,
            meta_cost_usd=Decimal("0.050000"),
        )
        self.assertEqual(ch.ghs_charge, Decimal("0.98"))
        # Delayed pricing / duplicate webhook keeps single row
        ch2 = record_whatsapp_usage(
            self.tenant_a,
            meta_message_id="wamid.mkt.1",
            category="marketing",
            billable=True,
            meta_cost_usd=Decimal("0.050000"),
        )
        self.assertEqual(ch.pk, ch2.pk)
        # Non-billable service window
        free_ch = record_whatsapp_usage(
            self.tenant_a,
            meta_message_id="wamid.svc.1",
            category="service",
            billable=False,
        )
        self.assertEqual(free_ch.ghs_charge, Decimal("0.00"))
        self.assertEqual(free_ch.status, "non_billable")

    def test_capacity_warnings_deduplicated_and_exceptions_and_lifecycle_payments(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.TERMLY,
            subscription_start=date.today() - timedelta(days=10),
            subscription_end=date.today() + timedelta(days=80),
        )
        res = recalculate_and_notify_capacity(
            tenant=self.tenant_a,
            current_students=405,  # 81% of 500
            current_staff=36,      # 90% of 40
        )
        self.assertEqual(res["max_students"]["status"], "warning")
        self.assertEqual(res["max_staff"]["status"], "critical")
        self.assertEqual(CapacityWarningLog.objects.filter(tenant=self.tenant_a).count(), 2)

        # Repeated run in same period does NOT create duplicate warning rows
        recalculate_and_notify_capacity(
            tenant=self.tenant_a,
            current_students=410,
            current_staff=36,
        )
        self.assertEqual(CapacityWarningLog.objects.filter(tenant=self.tenant_a).count(), 2)

        # Grant capacity exception increases effective_quota_limit
        grant_capacity_exception(
            self.tenant_a,
            dimension="students",
            extra_allowance=50,
            ends_at=date.today() + timedelta(days=30),
            reason="CSSPS late batch",
            approved_by="ops",
        )
        self.assertEqual(
            effective_quota_limit("max_students", schema_name=self.tenant_a.schema_name),
            550,
        )

        # Payments & lifecycle activation
        inv = generate_invoice(
            self.tenant_a,
            start_date=date.today(),
            end_date=date.today() + timedelta(days=90),
            operator="ops",
        )
        issue_invoice(inv, operator="ops")
        record_payment(
            inv,
            amount=Decimal("400.00"),
            reference="MOMO-PART-1",
            method=TenantPayment.Method.MOBILE_MONEY,
        )
        inv.refresh_from_db()
        self.assertEqual(inv.status, InvoiceStatus.ISSUED)
        self.assertEqual(inv.balance_due, Decimal("500.00"))

        # Duplicate payment reference rejected
        with self.assertRaises(ValueError):
            record_payment(
                inv,
                amount=Decimal("500.00"),
                reference="MOMO-PART-1",
                method=TenantPayment.Method.MOBILE_MONEY,
            )

        record_payment(
            inv,
            amount=Decimal("500.00"),
            reference="BANK-PART-2",
            method=TenantPayment.Method.BANK_TRANSFER,
        )
        inv.refresh_from_db()
        self.assertEqual(inv.status, InvoiceStatus.PAID)
        self.assertEqual(inv.balance_due, Decimal("0.00"))

        # Grace period check after end_date
        TenantSubscription.objects.filter(tenant=self.tenant_a).update(
            subscription_end=date.today() - timedelta(days=3),
            grace_ends_at=date.today() + timedelta(days=11),
        )
        self.tenant_a.refresh_from_db()
        state = subscription_lifecycle(self.tenant_a)
        self.assertEqual(state["status"], "grace")
        self.assertEqual(state["mode"], "full")

    def test_audit_remediation_guards_and_reconciliation(self):
        from django.core.exceptions import ValidationError
        from django.utils import timezone
        from django_pgschemas.schema import activate_public
        from tenancy.entitlements import feature_enabled
        from tenancy.models import (
            TenantCapacityException,
            TenantFeatureEntitlement,
            TenantInvoice,
            TenantInvoiceLineItem,
            TenantSMSWallet,
            WhatsAppPlatformConfig,
        )
        from tenancy.services.capacity import grant_capacity_exception, revoke_capacity_exception
        from tenancy.services.features import grant_feature_entitlement
        from tenancy.services.invoicing import generate_invoice, issue_invoice
        from tenancy.services.payments import record_payment
        from tenancy.services.whatsapp_billing import reconcile_pending_whatsapp_charges, record_usage

        activate_public()
        # 1. Invoice snapshot immutability & verified-only amount_paid
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            billing_cycle=BillingCycle.TERMLY,
        )
        inv = generate_invoice(
            self.tenant_a,
            start_date=date(2026, 9, 1),
            end_date=date(2026, 11, 30),
        )
        issue_invoice(inv, operator="test")
        inv.total_amount = Decimal("1.00")
        with self.assertRaises(ValidationError):
            inv.save()
        inv.refresh_from_db()
        first_line = inv.line_items.first()
        first_line.line_total = Decimal("1.00")
        with self.assertRaises(ValidationError):
            first_line.save()
        # Pending payment does not count toward paid balance
        TenantPayment.objects.create(
            invoice=inv,
            tenant=self.tenant_a,
            amount=Decimal("500.00"),
            reference="PENDING-REF-1",
            status=TenantPayment.Status.PENDING,
        )
        self.assertEqual(inv.amount_paid, Decimal("0.00"))

        # 2. SMS topup line item auto-credits wallet on full payment
        topup_inv = TenantInvoice.objects.create(
            tenant=self.tenant_a,
            invoice_number="INV-TOPUP-AUDIT-1",
            status=InvoiceStatus.DRAFT,
            billing_period_start=date(2026, 12, 1),
            billing_period_end=date(2026, 12, 31),
            due_date=date(2026, 12, 31),
            subtotal=Decimal("50.00"),
            total_amount=Decimal("50.00"),
            currency="GHS",
            commercial_snapshot={},
        )
        TenantInvoiceLineItem.objects.create(
            invoice=topup_inv,
            description="Prepaid SMS bundle",
            quantity=Decimal("1"),
            unit_price=Decimal("50.00"),
            line_total=Decimal("50.00"),
            category="sms",
            metadata={"sms_topup": True},
        )
        issue_invoice(topup_inv, operator="test")
        record_payment(topup_inv, amount=Decimal("50.00"), reference="PAY-TOPUP-1")
        wallet = TenantSMSWallet.objects.get(tenant=self.tenant_a)
        self.assertGreater(wallet.balance_amount, Decimal("0.00"))

        # 3. WhatsApp pending_pricing & reconciliation
        FXRateRecord.objects.all().delete()
        WhatsAppPlatformConfig.objects.all().delete()
        charge = record_usage(
            self.tenant_a,
            meta_message_id="wamid.audit.pending.1",
            category="utility",
            billable=True,
            meta_cost_usd=None,
        )
        self.assertEqual(charge.status, "pending_pricing")
        FXRateRecord.objects.create(
            currency="USD",
            ghs_per_unit=Decimal("15.00"),
            effective_at=charge.occurred_at - timedelta(minutes=1),
        )
        WhatsAppPlatformConfig.objects.create(
            markup_percent=Decimal("30.00"),
            provider_rate_currency="USD",
            utility_rate=Decimal("0.0200"),
            is_active=True,
        )
        summary = reconcile_pending_whatsapp_charges()
        self.assertEqual(summary, 1)
        charge.refresh_from_db()
        self.assertEqual(charge.status, "pending")
        self.assertGreater(charge.ghs_charge, Decimal("0.00"))

        # 4. Expired & future entitlements cannot grant access
        grant_feature_entitlement(
            self.tenant_b,
            feature_group_key="student_welfare",
            source=TenantFeatureEntitlement.Source.ADMIN_GRANT,
            starts_at=date.today() + timedelta(days=5),
        )
        self.assertFalse(feature_enabled("student_welfare", schema_name=self.tenant_b.schema_name))

        # 5. Capacity exception revocation
        exc = grant_capacity_exception(
            self.tenant_a,
            dimension=TenantCapacityException.Dimension.STUDENTS,
            extra_allowance=25,
            ends_at=date.today() + timedelta(days=7),
            reason="Audit test",
            approved_by="owner",
        )
        revoke_capacity_exception(exc.pk, tenant=self.tenant_a, operator="owner")
        exc.refresh_from_db()
        self.assertIsNotNone(exc.revoked_at)

    def test_cross_tenant_billing_snapshot_isolation_and_secret_redaction(self):
        sms_top_up(self.tenant_a, amount=Decimal("20.00"), reference="T-A-1")
        snap_b = tenant_billing_snapshot(self.tenant_b)
        self.assertEqual(snap_b["sms_balance_amount"], Decimal("0.00"))
        self.assertEqual(snap_b["sms_transactions"], [])
        self.assertEqual(snap_b["invoices"], [])
        snap_a = tenant_billing_snapshot(self.tenant_a)
        self.assertEqual(snap_a["sms_balance_amount"], Decimal("20.00"))
        for tx in snap_a["sms_transactions"]:
            self.assertNotIn("provider_unit_cost", tx)
            self.assertNotIn("total_provider_cost", tx)
