from decimal import Decimal

from django.db import migrations


def seed_commercial_catalog(apps, schema_editor):
    SubscriptionPackageConfig = apps.get_model("tenancy", "SubscriptionPackageConfig")
    FeatureGroupDefinition = apps.get_model("tenancy", "FeatureGroupDefinition")
    FeatureGroupPrice = apps.get_model("tenancy", "FeatureGroupPrice")
    SMSPlatformPricing = apps.get_model("tenancy", "SMSPlatformPricing")
    WhatsAppPlatformConfig = apps.get_model("tenancy", "WhatsAppPlatformConfig")
    TaxConfiguration = apps.get_model("tenancy", "TaxConfiguration")
    TaxComponent = apps.get_model("tenancy", "TaxComponent")

    packages = [
        {
            "plan_tier": "starter",
            "name": "Starter",
            "base_student_capacity": 500,
            "base_staff_capacity": 40,
            "monthly_price": Decimal("350.00"),
            "termly_price": Decimal("900.00"),
            "annual_price": Decimal("2565.00"),
            "priority_support_included": False,
            "priority_support_termly_price": Decimal("300.00"),
        },
        {
            "plan_tier": "standard",
            "name": "Standard",
            "base_student_capacity": 1500,
            "base_staff_capacity": 100,
            "monthly_price": Decimal("950.00"),
            "termly_price": Decimal("2500.00"),
            "annual_price": Decimal("7125.00"),
            "priority_support_included": False,
            "priority_support_termly_price": Decimal("300.00"),
        },
        {
            "plan_tier": "premium",
            "name": "Premium",
            "base_student_capacity": 2500,
            "base_staff_capacity": 200,
            "monthly_price": Decimal("1700.00"),
            "termly_price": Decimal("4500.00"),
            "annual_price": Decimal("12825.00"),
            "priority_support_included": True,
            "priority_support_termly_price": Decimal("0.00"),
        },
        {
            "plan_tier": "enterprise",
            "name": "Enterprise",
            "base_student_capacity": None,
            "base_staff_capacity": None,
            "monthly_price": None,
            "termly_price": None,
            "annual_price": None,
            "priority_support_included": False,
            "priority_support_termly_price": Decimal("0.00"),
        },
        {
            "plan_tier": "pilot",
            "name": "Pilot Agreement",
            "base_student_capacity": 2000,
            "base_staff_capacity": 40,
            "monthly_price": None,
            "termly_price": Decimal("2500.00"),
            "annual_price": None,
            "priority_support_included": True,
            "priority_support_termly_price": Decimal("0.00"),
        },
        {
            "plan_tier": "free",
            "name": "Sandbox / Trial",
            "base_student_capacity": 50,
            "base_staff_capacity": 5,
            "monthly_price": Decimal("0.00"),
            "termly_price": Decimal("0.00"),
            "annual_price": Decimal("0.00"),
            "priority_support_included": False,
            "priority_support_termly_price": Decimal("0.00"),
        },
    ]
    for pkg in packages:
        plan_tier = pkg.pop("plan_tier")
        SubscriptionPackageConfig.objects.get_or_create(
            plan_tier=plan_tier,
            defaults=pkg,
        )

    groups = [
        (
            "student_identity",
            "Student Identity",
            "Student ID card generation, QR code generation, and QR verification.",
            1,
            Decimal("150.00"),
            None,  # Included in Standard & Premium
        ),
        (
            "boarding_management",
            "Boarding Management",
            "Dormitory management, bed placement, house rosters, and boarding roll call.",
            2,
            Decimal("300.00"),
            Decimal("300.00"),
        ),
        (
            "movement_safety",
            "Movement & Safety",
            "Exeat management, gate logs, late-return tracking, and movement disputes.",
            3,
            Decimal("300.00"),
            Decimal("300.00"),
        ),
        (
            "student_welfare",
            "Student Welfare",
            "Sick bay management, student conduct management, and welfare records.",
            4,
            Decimal("200.00"),
            Decimal("200.00"),
        ),
        (
            "guardian_communication",
            "Guardian Communication",
            "SMS dispatch, WhatsApp messaging functionality, and guardian help inbox.",
            5,
            Decimal("300.00"),
            Decimal("300.00"),
        ),
        (
            "insights_reporting",
            "Insights & Reporting",
            "Advanced reports, scheduled report emails, KPIs, dashboards, and Daily Digest.",
            6,
            Decimal("350.00"),
            Decimal("350.00"),
        ),
    ]
    for key, name, desc, order, starter_price, standard_price in groups:
        fg, _ = FeatureGroupDefinition.objects.get_or_create(
            key=key,
            defaults={"name": name, "description": desc, "display_order": order},
        )
        FeatureGroupPrice.objects.get_or_create(
            feature_group=fg,
            plan_tier="starter",
            defaults={"is_included": False, "termly_price": starter_price},
        )
        FeatureGroupPrice.objects.get_or_create(
            feature_group=fg,
            plan_tier="standard",
            defaults={
                "is_included": standard_price is None,
                "termly_price": standard_price or Decimal("0.00"),
            },
        )
        FeatureGroupPrice.objects.get_or_create(
            feature_group=fg,
            plan_tier="premium",
            defaults={"is_included": True, "termly_price": Decimal("0.00")},
        )

    if not SMSPlatformPricing.objects.exists():
        SMSPlatformPricing.objects.create(
            provider_name="smsonlinegh",
            provider_unit_cost=Decimal("0.03080"),
            markup_percent=Decimal("30.00"),
            selling_price_per_segment=Decimal("0.0400"),
            charge_on_provider_billed_failure=False,
            is_active=True,
            updated_by="system_seed",
        )

    if not WhatsAppPlatformConfig.objects.exists():
        WhatsAppPlatformConfig.objects.create(
            provider_name="meta_cloud_api",
            markup_percent=Decimal("30.00"),
            billing_currency="GHS",
            billing_cadence="monthly",
            is_active=True,
            updated_by="system_seed",
        )

    if not TaxConfiguration.objects.exists():
        TaxConfiguration.objects.create(
            is_taxable=False,
            updated_by="system_seed",
            notes="Initial mandatory setting: TAXABLE=False pending GRA confirmation.",
        )

    components = [
        ("NHIL", "National Health Insurance Levy", Decimal("2.500"), "exclusive_on_subtotal", 1),
        ("GETFUND", "GETFund Levy", Decimal("2.500"), "exclusive_on_subtotal", 2),
        ("VAT", "Value Added Tax", Decimal("15.000"), "exclusive_on_subtotal", 3),
    ]
    for code, name, rate, mode, order in components:
        TaxComponent.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "rate_percent": rate,
                "calculation_mode": mode,
                "display_order": order,
                "is_active": True,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("tenancy", "0013_capacitywarninglog_featuregroupdefinition_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_commercial_catalog, migrations.RunPython.noop),
    ]
