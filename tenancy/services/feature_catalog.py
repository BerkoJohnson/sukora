from django.db import transaction

from tenancy.entitlements import CANONICAL_FEATURE_GROUPS
from tenancy.models import FeatureGroupDefinition
from tenancy.services.audit import record_platform_event


CANONICAL_FEATURE_CATALOG = (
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


def ensure_canonical_feature_groups(*, operator: str) -> list[str]:
    catalog_keys = {item[0] for item in CANONICAL_FEATURE_CATALOG}
    if catalog_keys != set(CANONICAL_FEATURE_GROUPS):
        raise RuntimeError("Canonical feature catalog does not match entitlement keys.")

    created_keys = []
    with transaction.atomic():
        for key, name, description, display_order in CANONICAL_FEATURE_CATALOG:
            _, created = FeatureGroupDefinition.objects.get_or_create(
                key=key,
                defaults={
                    "name": name,
                    "description": description,
                    "display_order": display_order,
                },
            )
            if created:
                created_keys.append(key)

        if created_keys:
            record_platform_event(
                action="feature_catalog_sync",
                tenant_schema="public",
                detail=(
                    "Created canonical feature definitions: "
                    + ", ".join(created_keys)
                    + "."
                ),
                operator=operator,
                metadata={"created_feature_groups": created_keys},
            )

    return created_keys
