from datetime import date
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from tenancy.entitlements import CANONICAL_FEATURE_ALIASES, CANONICAL_FEATURE_GROUPS
from tenancy.feature_defaults import PLAN_DEFAULTS
from tenancy.models import (
    PlanTier,
    Tenant,
    TenantFeatureEntitlement,
    TenantSubscription,
)
from tenancy.services.audit import record_platform_event

CANONICAL_FEATURES = {
    "student_identity": "Student Identity (ID cards, QR code generation & verification)",
    "boarding_management": "Boarding Management (Dormitories, beds, houses & boarding roll call)",
    "movement_safety": "Movement & Safety (Exeats, gate logs, late returns & movement disputes)",
    "student_welfare": "Student Welfare (Sick bay & student conduct records)",
    "guardian_communication": "Guardian Communication (SMS, WhatsApp & guardian help inbox)",
    "insights_reporting": "Insights & Reporting (Advanced reports, scheduled emails, KPIs & Daily Digest)",
}

BOOLEAN_FEATURES = {
    **CANONICAL_FEATURES,
    "priority_support": "Priority business-hours SLA support (GH₵300/term Starter/Growth/Standard; Included Premium)",
    "roll_call": "Roll call (legacy alias -> Boarding Management)",
    "exeat_gate": "Exeat & gate logs (legacy alias -> Movement & Safety)",
    "student_id_cards": "Student ID cards (legacy alias -> Student Identity)",
    "sms_dispatch": "SMS dispatch (legacy alias -> Guardian Communication)",
    "advanced_reports": "Advanced reports (legacy alias -> Insights & Reporting)",
    "roster_import": "Initial student and staff roster import (Core)",
    "academic_features": "Timetables, teaching workspace, and assessments (Core)",
}

# Old names for a feature group are still accepted, but never shown as a separate choice.
SELECTABLE_FEATURES = {
    key: label
    for key, label in BOOLEAN_FEATURES.items()
    if key not in CANONICAL_FEATURE_ALIASES
}

LIMIT_FEATURES = {
    "max_students": "Maximum active/enrolled students (base capacity)",
    "max_staff": "Maximum active staff login accounts",
    "max_dormitories": "Dormitory fair-use soft threshold (leave blank for unrestricted)",
    "max_sms_monthly": "Legacy monthly SMS segment soft cap (prepaid wallet governs SMS)",
}


def _sync_canonical_entitlement_record(
    tenant: Tenant,
    feature_key: str,
    enabled: bool,
    *,
    source: str,
    operator: str,
    starts_at: date | None = None,
    expires_at: date | None = None,
    termly_price_override: Decimal | None = None,
    grant_reason: str = "",
) -> bool:
    canonical = CANONICAL_FEATURE_ALIASES.get(feature_key, feature_key)
    if canonical not in CANONICAL_FEATURE_GROUPS:
        return enabled
    if not getattr(tenant, "pk", None):
        return enabled
    now = timezone.now()
    today = timezone.localdate()
    effective_start = starts_at or today
    is_effective = effective_start <= today and (expires_at is None or expires_at >= today)
    existing = TenantFeatureEntitlement.objects.filter(
        tenant=tenant,
        feature_group_key=canonical,
        is_active=True,
        revoked_at__isnull=True,
    ).first()
    if enabled:
        if existing is None:
            TenantFeatureEntitlement.objects.create(
                tenant=tenant,
                feature_group_key=canonical,
                source=source,
                is_active=True,
                starts_at=effective_start,
                expires_at=expires_at,
                termly_price_override=termly_price_override,
                granted_by=operator,
                grant_reason=grant_reason,
            )
            return is_effective
        else:
            existing.source = source
            if starts_at is not None:
                existing.starts_at = starts_at
            if expires_at is not None:
                existing.expires_at = expires_at
            elif starts_at is not None:
                existing.expires_at = None
            existing.termly_price_override = termly_price_override
            existing.grant_reason = grant_reason or existing.grant_reason
            existing.save(
                update_fields=[
                    "source",
                    "starts_at",
                    "expires_at",
                    "termly_price_override",
                    "grant_reason",
                    "updated_at",
                ]
            )
            eff_start = existing.starts_at or today
            return eff_start <= today and (
                existing.expires_at is None or existing.expires_at >= today
            )
    elif existing is not None:
        existing.is_active = False
        existing.revoked_at = now
        existing.save(update_fields=["is_active", "revoked_at", "updated_at"])
    return False


def grant_feature_entitlement(
    tenant: Tenant,
    *,
    feature_group_key: str,
    source: str = TenantFeatureEntitlement.Source.PACKAGE,
    operator: str = "cli",
    starts_at: date | None = None,
    expires_at: date | None = None,
    termly_price_override: Decimal | None = None,
    grant_reason: str = "",
) -> TenantFeatureEntitlement:
    canonical = CANONICAL_FEATURE_ALIASES.get(feature_group_key, feature_group_key)
    if canonical not in CANONICAL_FEATURE_GROUPS:
        raise ValidationError(f"Unknown optional feature group: '{feature_group_key}'.")

    today = timezone.localdate()
    effective_start = starts_at or today
    is_effective = effective_start <= today and (expires_at is None or expires_at >= today)

    with transaction.atomic():
        subscription = get_tenant_subscription(tenant, create_if_missing=True)
        existing = TenantFeatureEntitlement.objects.filter(
            tenant=tenant,
            feature_group_key=canonical,
            is_active=True,
            revoked_at__isnull=True,
        ).first()
        if existing is None:
            ent = TenantFeatureEntitlement.objects.create(
                tenant=tenant,
                feature_group_key=canonical,
                source=source,
                is_active=True,
                starts_at=effective_start,
                expires_at=expires_at,
                termly_price_override=termly_price_override,
                granted_by=operator,
                grant_reason=grant_reason,
            )
        else:
            existing.source = source
            existing.starts_at = starts_at or existing.starts_at or today
            existing.expires_at = expires_at
            existing.termly_price_override = termly_price_override
            existing.grant_reason = grant_reason or existing.grant_reason
            existing.save(
                update_fields=[
                    "source",
                    "starts_at",
                    "expires_at",
                    "termly_price_override",
                    "grant_reason",
                    "updated_at",
                ]
            )
            ent = existing
        features = dict(subscription.features or {})
        features[canonical] = bool(is_effective)
        for legacy_key, mapped in CANONICAL_FEATURE_ALIASES.items():
            if mapped == canonical:
                features[legacy_key] = bool(is_effective)
        subscription.features = features
        subscription.save(update_fields=["features", "updated_at"])
        record_platform_event(
            action="feature_grant",
            tenant_schema=tenant.schema_name,
            detail=f"Granted feature group '{canonical}' ({source}).",
            operator=operator,
            metadata={
                "feature_group": canonical,
                "source": source,
                "starts_at": effective_start.isoformat(),
                "expires_at": expires_at.isoformat() if expires_at else None,
                "grant_reason": grant_reason,
            },
        )
        return ent


def revoke_feature_entitlement(
    tenant: Tenant,
    *,
    feature_group_key: str,
    operator: str = "cli",
    reason: str = "",
) -> None:
    canonical = CANONICAL_FEATURE_ALIASES.get(feature_group_key, feature_group_key)
    if canonical not in CANONICAL_FEATURE_GROUPS:
        raise ValidationError(f"Unknown optional feature group: '{feature_group_key}'.")

    with transaction.atomic():
        subscription = get_tenant_subscription(tenant, create_if_missing=True)
        _sync_canonical_entitlement_record(
            tenant,
            canonical,
            False,
            source=TenantFeatureEntitlement.Source.ADMIN_GRANT,
            operator=operator,
            grant_reason=reason,
        )
        features = dict(subscription.features or {})
        features[canonical] = False
        for legacy_key, mapped in CANONICAL_FEATURE_ALIASES.items():
            if mapped == canonical:
                features[legacy_key] = False
        subscription.features = features
        subscription.save(update_fields=["features", "updated_at"])
        record_platform_event(
            action="feature_revoke",
            tenant_schema=tenant.schema_name,
            detail=f"Revoked feature group '{canonical}'.",
            operator=operator,
            metadata={"feature_group": canonical, "reason": reason},
        )


def get_tenant_subscription(
    tenant: Tenant, *, create_if_missing: bool = False
) -> TenantSubscription | None:
    subscription = getattr(tenant, "subscription", None)
    if subscription is not None or not create_if_missing:
        return subscription
    subscription, _ = TenantSubscription.objects.get_or_create(
        tenant=tenant,
        defaults={"plan_tier": PlanTier.FREE},
    )
    return subscription


def get_feature_entitlements(
    tenant: Tenant, *, create_if_missing: bool = False
) -> dict[str, Any]:
    subscription = get_tenant_subscription(
        tenant, create_if_missing=create_if_missing
    )
    plan_tier = subscription.plan_tier if subscription else PlanTier.FREE
    features = dict(subscription.features or {}) if subscription else {}
    plan_defaults = PLAN_DEFAULTS.get(plan_tier, PLAN_DEFAULTS["free"])
    return {
        "subscription": subscription,
        "plan_tier": plan_tier,
        "features": features,
        "boolean_features": {
            key: features.get(key, plan_defaults.get(key, False))
            for key in BOOLEAN_FEATURES
        },
        "limit_features": {
            key: features.get(key, plan_defaults.get(key)) for key in LIMIT_FEATURES
        },
    }


def _merge_feature_aliases(
    values: dict[str, bool], current: dict[str, bool]
) -> dict[str, bool]:
    """Turn old feature names into their group, so each group gets one answer.

    When both names are sent, the group's own name decides. An old name may switch
    on a group that is off, but it never undoes switching that group off.
    """
    merged = {
        key: enabled
        for key, enabled in values.items()
        if key not in CANONICAL_FEATURE_ALIASES
    }
    for key, enabled in values.items():
        group_key = CANONICAL_FEATURE_ALIASES.get(key)
        if group_key is None:
            continue
        if group_key not in merged or (enabled and not current.get(group_key, False)):
            merged[group_key] = enabled
    return merged


def update_feature_entitlements(
    tenant: Tenant,
    *,
    operator: str,
    boolean_values: dict[str, bool] | None = None,
    limit_values: dict[str, int | None] | None = None,
    starts_at: date | None = None,
    expires_at: date | None = None,
    reset_to_plan: bool = False,
) -> TenantSubscription:
    invalid_boolean = set(boolean_values or {}) - set(BOOLEAN_FEATURES)
    invalid_limits = set(limit_values or {}) - set(LIMIT_FEATURES)
    if invalid_boolean:
        raise ValidationError(f"Unknown boolean features: {', '.join(sorted(invalid_boolean))}.")
    if invalid_limits:
        raise ValidationError(f"Unknown limit keys: {', '.join(sorted(invalid_limits))}.")

    with transaction.atomic():
        subscription = get_tenant_subscription(tenant, create_if_missing=True)
        original_features = dict(subscription.features or {})
        if reset_to_plan:
            plan_key = (
                subscription.plan_tier
                if subscription.plan_tier in PLAN_DEFAULTS
                else "free"
            )
            updated_features = dict(PLAN_DEFAULTS[plan_key])
            subscription.features = updated_features
            subscription.save(update_fields=["features", "updated_at"])
            for group_key in CANONICAL_FEATURE_GROUPS:
                enabled = bool(updated_features.get(group_key, False))
                source = (
                    TenantFeatureEntitlement.Source.ENTERPRISE
                    if plan_key == PlanTier.ENTERPRISE
                    else TenantFeatureEntitlement.Source.PACKAGE
                )
                _sync_canonical_entitlement_record(
                    tenant,
                    group_key,
                    enabled,
                    source=source,
                    operator=operator,
                    grant_reason=f"Reset to {plan_key} defaults",
                )
            record_platform_event(
                action="feature_reset",
                tenant_schema=tenant.schema_name,
                detail=f"All features reset to '{plan_key}' plan defaults.",
                operator=operator,
                metadata={"plan_tier": plan_key, "defaults": updated_features},
            )
            return subscription

        updated_features = dict(original_features)
        plan_defaults = PLAN_DEFAULTS.get(subscription.plan_tier, PLAN_DEFAULTS["free"])
        for key, enabled in (boolean_values or {}).items():
            if not isinstance(enabled, bool):
                raise ValidationError(f"Feature '{key}' must be enabled or disabled.")
        for key, enabled in _merge_feature_aliases(
            boolean_values or {}, {**plan_defaults, **updated_features}
        ).items():
            old_value = updated_features.get(key, plan_defaults.get(key, False))
            updated_features[key] = enabled
            canonical = key
            if canonical in CANONICAL_FEATURE_GROUPS:
                # Preserve PAID_ADDON / ENTERPRISE / existing grant metadata when staying enabled unless window supplied.
                existing_ent = TenantFeatureEntitlement.objects.filter(
                    tenant=tenant,
                    feature_group_key=canonical,
                    is_active=True,
                    revoked_at__isnull=True,
                ).first()
                if enabled and existing_ent is not None and starts_at is None and expires_at is None:
                    today = timezone.localdate()
                    eff_start = existing_ent.starts_at or today
                    effective_enabled = eff_start <= today and (
                        existing_ent.expires_at is None or existing_ent.expires_at >= today
                    )
                else:
                    grant_source = (
                        existing_ent.source
                        if enabled and existing_ent is not None
                        else TenantFeatureEntitlement.Source.ADMIN_GRANT
                    )
                    effective_enabled = _sync_canonical_entitlement_record(
                        tenant,
                        canonical,
                        enabled,
                        source=grant_source,
                        operator=operator,
                        starts_at=starts_at,
                        expires_at=expires_at,
                        termly_price_override=(
                            existing_ent.termly_price_override
                            if enabled and existing_ent is not None
                            else None
                        ),
                        grant_reason="Platform console feature entitlement update",
                    )
                updated_features[canonical] = effective_enabled
                for legacy_key, mapped in CANONICAL_FEATURE_ALIASES.items():
                    if mapped == canonical:
                        updated_features[legacy_key] = effective_enabled
            if old_value != enabled:
                record_platform_event(
                    action="feature_toggle",
                    tenant_schema=tenant.schema_name,
                    detail=f"Feature '{key}' changed from {old_value} to {enabled}.",
                    operator=operator,
                    metadata={"feature": key, "old": old_value, "new": enabled},
                )

        for key, value in (limit_values or {}).items():
            if value is not None and (not isinstance(value, int) or value < 0):
                raise ValidationError(
                    f"Limit '{key}' must be a non-negative integer or unlimited."
                )
            old_value = updated_features.get(key, plan_defaults.get(key))
            updated_features[key] = value
            if old_value != value:
                record_platform_event(
                    action="feature_set_limit",
                    tenant_schema=tenant.schema_name,
                    detail=f"Limit '{key}' changed from {old_value} to {value}.",
                    operator=operator,
                    metadata={"limit": key, "old": old_value, "new": value},
                )

        subscription.features = updated_features
        subscription.save(update_fields=["features", "updated_at"])
    return subscription
