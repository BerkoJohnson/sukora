"""
Migrate SUKORA commercial catalog and tenant subscriptions to Option A (Decision D10).

Under Option A:
1. All six canonical software module groups (`student_identity`, `boarding_management`,
   `movement_safety`, `student_welfare`, `guardian_communication`, `insights_reporting`)
   are included (`is_included=True`, `termly_price=0.00`, `monthly_price=0.00`) across all
   tiers (`free`, `starter`, `standard`, `premium`, `pilot`, `enterprise`).
2. Paid-band default staff account caps (`base_staff_capacity`) are removed (`None`) for
   `starter`, `standard`, `premium`, and `enterprise`, while preserving `free` (`5`) and
   Founding Pilot (`40`).
3. Existing `TenantSubscription` rows have Option A module flags enabled unless the
   tenant has an explicit revocation (`is_active=False, revoked_at__isnull=False`) or an
   ineffective scheduled window, and stale default `max_staff` values (`40`/`100`/`200` on
   `starter`/`standard`/`premium` without `custom_staff_capacity`) are cleared.
4. Historical `TenantInvoice` and `TenantInvoiceLineItem` rows are untouched.
"""

from decimal import Decimal

from django.db import migrations
from django.utils import timezone


CANONICAL_GROUPS = (
    (
        "student_identity",
        "Student Identity",
        "Student ID card generation, QR code generation, and QR verification.",
        1,
    ),
    (
        "boarding_management",
        "Boarding Management",
        "Dormitory management, bed placement, house rosters, and boarding roll call.",
        2,
    ),
    (
        "movement_safety",
        "Movement & Safety",
        "Exeat management, gate logs, late-return tracking, and movement disputes.",
        3,
    ),
    (
        "student_welfare",
        "Student Welfare",
        "Sick bay management, student conduct management, and welfare records.",
        4,
    ),
    (
        "guardian_communication",
        "Guardian Communication",
        "SMS dispatch, WhatsApp messaging functionality, and guardian help inbox.",
        5,
    ),
    (
        "insights_reporting",
        "Insights & Reporting",
        "Advanced reports, scheduled report emails, KPIs, dashboards, and Daily Digest.",
        6,
    ),
)

ALL_TIERS = ("free", "starter", "standard", "premium", "pilot", "enterprise")

CANONICAL_TO_ALIASES = {
    "student_identity": ("student_id_cards",),
    "boarding_management": ("roll_call",),
    "movement_safety": ("exeat_gate",),
    "student_welfare": (),
    "guardian_communication": ("sms_dispatch",),
    "insights_reporting": ("advanced_reports",),
}

LEGACY_DEFAULT_STAFF_CAPS = {
    "starter": 40,
    "standard": 100,
    "premium": 200,
}


def migrate_to_option_a_catalog(apps, schema_editor):
    """
    Update package staff limits, module inclusion prices, and existing tenant feature maps.

    Args:
        apps: Historical model registry provided by Django migrations.
        schema_editor: Active schema editor exposing the target database alias.
    """
    db_alias = schema_editor.connection.alias
    SubscriptionPackageConfig = apps.get_model("tenancy", "SubscriptionPackageConfig")
    FeatureGroupDefinition = apps.get_model("tenancy", "FeatureGroupDefinition")
    FeatureGroupPrice = apps.get_model("tenancy", "FeatureGroupPrice")
    TenantSubscription = apps.get_model("tenancy", "TenantSubscription")
    TenantFeatureEntitlement = apps.get_model("tenancy", "TenantFeatureEntitlement")

    # 1. Remove paid-band default staff caps; preserve Free (5) and Pilot (40).
    SubscriptionPackageConfig.objects.using(db_alias).filter(
        plan_tier__in=["starter", "standard", "premium", "enterprise"]
    ).update(base_staff_capacity=None)

    # 2. Mark all canonical feature groups as included across every tier at GH₵0.00.
    for key, name, description, order in CANONICAL_GROUPS:
        fg, _ = FeatureGroupDefinition.objects.using(db_alias).get_or_create(
            key=key,
            defaults={
                "name": name,
                "description": description,
                "display_order": order,
            },
        )
        for tier in ALL_TIERS:
            FeatureGroupPrice.objects.using(db_alias).update_or_create(
                feature_group=fg,
                plan_tier=tier,
                defaults={
                    "is_included": True,
                    "termly_price": Decimal("0.00"),
                    "monthly_price": Decimal("0.00"),
                },
            )

    # 3. Backfill existing tenant subscriptions while preserving intentional opt-outs
    #    and custom staff overrides; historical invoices remain completely untouched.
    today = timezone.localdate()
    for sub in TenantSubscription.objects.using(db_alias).all():
        entitlement_rows = list(
            TenantFeatureEntitlement.objects.using(db_alias).filter(tenant_id=sub.tenant_id)
        )
        active_groups = set()
        ineffective_groups = set()
        revoked_candidates = set()
        for row in entitlement_rows:
            if row.is_active and row.revoked_at is None:
                starts_ok = row.starts_at is None or row.starts_at <= today
                ends_ok = row.expires_at is None or row.expires_at >= today
                if starts_ok and ends_ok:
                    active_groups.add(row.feature_group_key)
                else:
                    ineffective_groups.add(row.feature_group_key)
            elif not row.is_active and row.revoked_at is not None:
                revoked_candidates.add(row.feature_group_key)

        revoked_groups = revoked_candidates - active_groups - ineffective_groups
        features = dict(sub.features or {})
        changed = False

        # Enable core academic/import modules on Free sandbox or when unset on paid tiers,
        # while respecting an explicit False override already configured on paid plans.
        for core_flag in ("academic_features", "roster_import"):
            if sub.plan_tier == "free":
                if features.get(core_flag) is not True:
                    features[core_flag] = True
                    changed = True
            elif core_flag not in features or features.get(core_flag) is None:
                features[core_flag] = True
                changed = True

        for group_key, aliases in CANONICAL_TO_ALIASES.items():
            if group_key in revoked_groups or group_key in ineffective_groups:
                continue
            if features.get(group_key) is not True:
                features[group_key] = True
                changed = True
            for alias in aliases:
                if features.get(alias) is not True:
                    features[alias] = True
                    changed = True

        legacy_staff_cap = LEGACY_DEFAULT_STAFF_CAPS.get(sub.plan_tier)
        if (
            legacy_staff_cap is not None
            and sub.custom_staff_capacity is None
            and features.get("max_staff") == legacy_staff_cap
        ):
            features.pop("max_staff", None)
            changed = True

        if changed:
            sub.features = features
            sub.save(update_fields=["features", "updated_at"])


class Migration(migrations.Migration):
    """Apply Decision D10 (Option A) commercial catalog and subscription defaults."""

    dependencies = [
        ("tenancy", "0018_platform_api_token"),
    ]

    operations = [
        migrations.RunPython(migrate_to_option_a_catalog, migrations.RunPython.noop),
    ]
