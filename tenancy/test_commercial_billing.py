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
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.GROWTH][BillingCycle.MONTHLY], Decimal("700.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.GROWTH][BillingCycle.TERMLY], Decimal("1800.00"))
        self.assertEqual(PUBLISHED_PACKAGE_PRICES[PlanTier.GROWTH][BillingCycle.ANNUALLY], Decimal("5130.00"))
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

    def test_all_tiers_include_canonical_modules_and_paid_tiers_remove_staff_caps(self):
        # Free sandbox includes all software modules, capped at 50 students / 5 staff / 0 SMS.
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.FREE,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.TERMLY,
        )
        for group_key in (
            "student_identity",
            "boarding_management",
            "movement_safety",
            "student_welfare",
            "guardian_communication",
            "insights_reporting",
            "academic_features",
            "roster_import",
            "roll_call",
            "exeat_gate",
            "sick_bay",
            "student_id_cards",
            "sms_dispatch",
            "advanced_reports",
        ):
            self.assertTrue(
                feature_enabled(group_key, schema_name=self.tenant_a.schema_name),
                f"{group_key} should be included on Free sandbox under Option A",
            )
        self.assertFalse(feature_enabled("priority_support", schema_name=self.tenant_a.schema_name))
        self.assertEqual(effective_quota_limit("max_students", schema_name=self.tenant_a.schema_name), 50)
        self.assertEqual(effective_quota_limit("max_staff", schema_name=self.tenant_a.schema_name), 5)
        self.assertEqual(effective_quota_limit("max_sms_monthly", schema_name=self.tenant_a.schema_name), 0)

        # Starter & Standard include all 6 canonical groups at GH₵0 add-on cost and remove max_staff cap.
        for tier, expected_students in (
            (PlanTier.STARTER, 500),
            (PlanTier.GROWTH, 1000),
            (PlanTier.STANDARD, 1500),
        ):
            update_subscription(
                self.tenant_a,
                operator="test",
                plan_tier=tier,
                apply_plan_defaults=True,
                billing_cycle=BillingCycle.TERMLY,
            )
            for grp in (
                "student_identity",
                "boarding_management",
                "movement_safety",
                "student_welfare",
                "guardian_communication",
                "insights_reporting",
                "academic_features",
                "roster_import",
            ):
                self.assertTrue(
                    feature_enabled(grp, schema_name=self.tenant_a.schema_name),
                    f"{grp} should default True on {tier}",
                )
            self.assertFalse(feature_enabled("priority_support", schema_name=self.tenant_a.schema_name))
            self.assertEqual(
                effective_quota_limit("max_students", schema_name=self.tenant_a.schema_name),
                expected_students,
            )
            self.assertIsNone(effective_quota_limit("max_staff", schema_name=self.tenant_a.schema_name))

        # Premium includes Priority Support SLA and removes max_staff cap; Pilot preserves 2,000 / 40 caps.
        update_subscription(
            self.tenant_b,
            operator="test",
            plan_tier=PlanTier.PREMIUM,
            apply_plan_defaults=True,
        )
        self.assertTrue(feature_enabled("priority_support", schema_name=self.tenant_b.schema_name))
        self.assertEqual(effective_quota_limit("max_students", schema_name=self.tenant_b.schema_name), 2500)
        self.assertIsNone(effective_quota_limit("max_staff", schema_name=self.tenant_b.schema_name))

        update_subscription(
            self.tenant_b,
            operator="test",
            plan_tier=PlanTier.PILOT,
            apply_plan_defaults=True,
        )
        self.assertTrue(feature_enabled("priority_support", schema_name=self.tenant_b.schema_name))
        self.assertEqual(effective_quota_limit("max_students", schema_name=self.tenant_b.schema_name), 2000)
        self.assertEqual(effective_quota_limit("max_staff", schema_name=self.tenant_b.schema_name), 40)
        self.assertEqual(effective_quota_limit("max_sms_monthly", schema_name=self.tenant_b.schema_name), 10000)

        # Enterprise removes default student and staff caps.
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.ENTERPRISE,
            apply_plan_defaults=True,
        )
        self.assertIsNone(effective_quota_limit("max_students", schema_name=self.tenant_a.schema_name))
        self.assertIsNone(effective_quota_limit("max_staff", schema_name=self.tenant_a.schema_name))

    def test_day_school_opt_out_revocation_and_regrant(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
        )
        self.assertTrue(feature_enabled("boarding_management", schema_name=self.tenant_a.schema_name))
        self.assertTrue(feature_enabled("roll_call", schema_name=self.tenant_a.schema_name))

        # Day schools can revoke boarding_management without changing subscription fee
        revoke_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            operator="test",
            reason="Day school opt-out",
        )
        self.assertFalse(feature_enabled("boarding_management", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("roll_call", schema_name=self.tenant_a.schema_name))

        calc = calculate_three_pillar_charges(
            self.tenant_a,
            self.tenant_a.subscription,
            date(2026, 9, 1),
            date(2026, 11, 30),
        )
        self.assertEqual(calc["subtotal"], Decimal("900.00"))

        # Re-enabling a previously revoked module incurs zero add-on fee
        grant_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            operator="test",
            grant_reason="Opened boarding wing",
        )
        self.assertTrue(feature_enabled("boarding_management", schema_name=self.tenant_a.schema_name))
        self.assertTrue(feature_enabled("roll_call", schema_name=self.tenant_a.schema_name))
        calc_after = calculate_three_pillar_charges(
            self.tenant_a,
            self.tenant_a.subscription,
            date(2026, 9, 1),
            date(2026, 11, 30),
        )
        self.assertEqual(calc_after["subtotal"], Decimal("900.00"))

    def test_expired_future_and_legacy_addon_entitlements_do_not_bypass_window_or_add_fees(self):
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
        TenantFeatureEntitlement.objects.update_or_create(
            tenant=self.tenant_a,
            feature_group_key="movement_safety",
            defaults={
                "source": TenantFeatureEntitlement.Source.PAID_ADDON,
                "is_active": True,
                "revoked_at": None,
            },
        )

        # Future and expired windows must fail closed even when PLAN_DEFAULTS enables modules
        self.assertFalse(feature_enabled("boarding_management", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("roll_call", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("student_welfare", schema_name=self.tenant_a.schema_name))
        self.assertFalse(feature_enabled("sick_bay", schema_name=self.tenant_a.schema_name))

        calc = calculate_three_pillar_charges(
            self.tenant_a,
            self.tenant_a.subscription,
            date(2026, 9, 1),
            date(2026, 11, 30),
        )
        self.assertEqual(calc["subtotal"], Decimal("900.00"))
        self.assertFalse(any(item["category"] == "addon" for item in calc["line_items"]))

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
        # Even if legacy PAID_ADDON rows exist, Option A bills GH₵0 for software modules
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
        # Recurring gross for 3 terms under Option A:
        # Starter (900*3 = 2700) + 2 Extra capacity blocks (2*200*3 = 1200) + Priority support (300*3 = 900)
        # Total recurring gross = 4800.00 -> 5% discount = 240.00 -> net recurring = 4560.00
        # + WhatsApp (0.01 * 15 * 1.30 = 0.20) + Service (500.00) + SMS top-up (100.00) -> 5160.20
        invoice = generate_invoice(
            self.tenant_a,
            start_date=date.today() - timedelta(days=1),
            end_date=date.today() + timedelta(days=364),
            operator="test",
            sms_topup_amount=Decimal("100.00"),
        )
        self.assertEqual(invoice.line_items.filter(category="addon").count(), 0)
        self.assertEqual(invoice.discount_amount, Decimal("240.00"))
        self.assertEqual(invoice.subtotal, Decimal("5160.20"))
        self.assertEqual(invoice.tax_amount, Decimal("0.00"))
        self.assertEqual(invoice.total_amount, Decimal("5160.20"))

        # Historical snapshot preserves terms if package price changes later
        issue_invoice(invoice, operator="test")
        old_total = invoice.total_amount
        invoice.refresh_from_db()
        self.assertEqual(invoice.total_amount, old_total)
        self.assertEqual(invoice.commercial_snapshot["plan_tier"], PlanTier.STARTER)

    def test_growth_package_is_seeded_and_bills_each_cycle(self):
        from tenancy.models import FeatureGroupPrice, SubscriptionPackageConfig

        package = SubscriptionPackageConfig.objects.get(plan_tier=PlanTier.GROWTH)
        self.assertEqual(package.base_student_capacity, 1000)
        self.assertIsNone(package.base_staff_capacity)
        self.assertEqual(
            FeatureGroupPrice.objects.filter(
                plan_tier=PlanTier.GROWTH, is_included=True, termly_price=0
            ).count(),
            6,
        )

        for cycle, expected in (
            (BillingCycle.MONTHLY, "700.00"),
            (BillingCycle.TERMLY, "1800.00"),
            (BillingCycle.ANNUALLY, "5130.00"),
        ):
            with self.subTest(cycle=cycle):
                update_subscription(
                    self.tenant_a,
                    operator="test",
                    plan_tier=PlanTier.GROWTH,
                    apply_plan_defaults=True,
                    billing_cycle=cycle,
                )
                invoice = generate_invoice(
                    self.tenant_a,
                    start_date=date(2026, 9, 1),
                    end_date=date(2026, 11, 30),
                    operator="test",
                )
                self.assertEqual(invoice.total_amount, Decimal(expected))
                invoice.delete()

    def test_growth_priority_support_is_billed_termly_but_not_monthly(self):
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.GROWTH,
            apply_plan_defaults=True,
            billing_cycle=BillingCycle.TERMLY,
            priority_support_enabled=True,
        )
        calc = calculate_three_pillar_charges(
            self.tenant_a,
            self.tenant_a.subscription,
            date(2026, 9, 1),
            date(2026, 11, 30),
        )
        self.assertEqual(calc["subtotal"], Decimal("2100.00"))
        with self.assertRaisesMessage(ValueError, "termly or annual only"):
            update_subscription(
                self.tenant_a, operator="test", billing_cycle=BillingCycle.MONTHLY
            )

    def test_monthly_allows_included_modules_while_rejecting_extra_blocks_and_support(self):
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
        with self.assertRaises(ValueError):
            update_subscription(
                self.tenant_a,
                operator="test",
                priority_support_enabled=True,
            )
        grant_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            source=TenantFeatureEntitlement.Source.PACKAGE,
            operator="test",
        )
        calc = calculate_three_pillar_charges(
            self.tenant_a,
            self.tenant_a.subscription,
            date(2026, 9, 1),
            date(2026, 9, 30),
        )
        self.assertEqual(calc["subtotal"], Decimal("350.00"))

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
            current_staff=36,      # uncapped on Starter under Option A
        )
        self.assertEqual(res["max_students"]["status"], "warning")
        self.assertEqual(res["max_staff"]["status"], "unlimited")
        self.assertEqual(CapacityWarningLog.objects.filter(tenant=self.tenant_a).count(), 1)

        # Repeated run in same period does NOT create duplicate warning rows
        recalculate_and_notify_capacity(
            tenant=self.tenant_a,
            current_students=410,
            current_staff=36,
        )
        self.assertEqual(CapacityWarningLog.objects.filter(tenant=self.tenant_a).count(), 1)

        # Explicitly capped Pilot tier still tracks staff capacity warnings without duplication
        update_subscription(
            self.tenant_b,
            operator="test",
            plan_tier=PlanTier.PILOT,
            apply_plan_defaults=True,
        )
        pilot_res = recalculate_and_notify_capacity(
            tenant=self.tenant_b,
            current_students=500,
            current_staff=36,      # 90% of 40
        )
        self.assertEqual(pilot_res["max_staff"]["status"], "critical")
        self.assertEqual(CapacityWarningLog.objects.filter(tenant=self.tenant_b).count(), 1)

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

    def test_migration_0019_applies_option_a_while_preserving_revocations_and_invoices(self):
        from importlib import import_module
        from django.apps import apps as django_apps
        from django.db import connection
        from tenancy.models import FeatureGroupPrice, SubscriptionPackageConfig

        # Catalog rows seeded/migrated by 0019 remove paid-band staff caps and module add-on prices.
        self.assertIsNone(
            SubscriptionPackageConfig.objects.get(plan_tier=PlanTier.STARTER).base_staff_capacity
        )
        self.assertIsNone(
            SubscriptionPackageConfig.objects.get(plan_tier=PlanTier.STANDARD).base_staff_capacity
        )
        self.assertIsNone(
            SubscriptionPackageConfig.objects.get(plan_tier=PlanTier.PREMIUM).base_staff_capacity
        )
        self.assertIsNone(
            SubscriptionPackageConfig.objects.get(plan_tier=PlanTier.ENTERPRISE).base_staff_capacity
        )
        self.assertEqual(
            SubscriptionPackageConfig.objects.get(plan_tier=PlanTier.FREE).base_staff_capacity,
            5,
        )
        self.assertEqual(
            SubscriptionPackageConfig.objects.get(plan_tier=PlanTier.PILOT).base_staff_capacity,
            40,
        )
        self.assertEqual(
            FeatureGroupPrice.objects.filter(is_included=False).count(),
            0,
        )
        self.assertEqual(
            FeatureGroupPrice.objects.filter(termly_price__gt=Decimal("0.00")).count(),
            0,
        )

        # Simulate a legacy Starter subscription with a day-school boarding revocation and issued invoice.
        update_subscription(
            self.tenant_a,
            operator="test",
            plan_tier=PlanTier.STARTER,
            apply_plan_defaults=True,
        )
        revoke_feature_entitlement(
            self.tenant_a,
            feature_group_key="boarding_management",
            operator="test",
            reason="Day school opt-out before Option A migration",
        )
        TenantSubscription.objects.filter(tenant=self.tenant_a).update(
            features={
                "student_identity": False,
                "boarding_management": False,
                "roll_call": False,
                "movement_safety": False,
                "max_students": 500,
                "max_staff": 40,
            }
        )
        issued = TenantInvoice.objects.create(
            tenant=self.tenant_a,
            invoice_number="INV-ALPHA-LEGACY-001",
            status=InvoiceStatus.ISSUED,
            billing_period_start=date(2026, 1, 1),
            billing_period_end=date(2026, 3, 31),
            subtotal=Decimal("1200.00"),
            total_amount=Decimal("1200.00"),
        )

        migration = import_module("tenancy.migrations.0019_option_a_commercial_catalog")
        schema_editor = type("SchemaEditor", (), {"connection": connection})()
        migration.migrate_to_option_a_catalog(django_apps, schema_editor)

        sub = TenantSubscription.objects.get(tenant=self.tenant_a)
        self.assertTrue(sub.features["student_identity"])
        self.assertTrue(sub.features["movement_safety"])
        self.assertFalse(sub.features["boarding_management"])
        self.assertFalse(sub.features["roll_call"])
        self.assertNotIn("max_staff", sub.features)
        issued.refresh_from_db()
        self.assertEqual(issued.total_amount, Decimal("1200.00"))
