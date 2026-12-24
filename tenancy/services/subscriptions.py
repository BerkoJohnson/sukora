from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from tenancy.feature_defaults import PLAN_DEFAULTS
from tenancy.models import (
    BillingCycle,
    PlanTier,
    Tenant,
    TenantFeatureEntitlement,
    TenantSubscription,
)
from tenancy.services.audit import record_platform_event


SMS_PACKAGES = {
    10: (307, Decimal("0.03257")),
    20: (649, Decimal("0.03082")),
    50: (1694, Decimal("0.02952")),
    100: (3508, Decimal("0.02851")),
    200: (7246, Decimal("0.02760")),
    500: (19083, Decimal("0.02620")),
    1000: (39062, Decimal("0.02560")),
    2000: (81300, Decimal("0.02460")),
    3000: (125000, Decimal("0.02400")),
    5000: (208333, Decimal("0.02400")),
}

PRIORITY_SUPPORT_TERMLY_PRICE = Decimal("300.00")
EXTRA_STUDENT_BLOCK_TERMLY_PRICE = Decimal("200.00")
EXTRA_STUDENT_BLOCK_SIZE = 100
ANNUAL_DISCOUNT_RATE = Decimal("0.05")

TIER_RATE_DEFAULTS = {
    PlanTier.FREE: {
        "base_fee": Decimal("0.00"),
        "rate_per_student_month": Decimal("0.00"),
        "is_pilot_flat_fee": False,
        "pilot_flat_amount": Decimal("0.00"),
        "include_hosting_fee": False,
        "sms_cost_basis": Decimal("0.00000"),
        "sms_margin_percent": Decimal("30.00"),
        "rate_per_sms": Decimal("0.0000"),
    },
    PlanTier.STARTER: {
        "base_fee": Decimal("900.00"),
        "rate_per_student_month": Decimal("0.00"),
        "is_pilot_flat_fee": False,
        "pilot_flat_amount": Decimal("0.00"),
        "include_hosting_fee": False,
        "sms_cost_basis": Decimal("0.03080"),
        "sms_margin_percent": Decimal("30.00"),
        "rate_per_sms": Decimal("0.0400"),
    },
    PlanTier.GROWTH: {
        "base_fee": Decimal("1800.00"),
        "rate_per_student_month": Decimal("0.00"),
        "is_pilot_flat_fee": False,
        "pilot_flat_amount": Decimal("0.00"),
        "include_hosting_fee": False,
        "sms_cost_basis": Decimal("0.03080"),
        "sms_margin_percent": Decimal("30.00"),
        "rate_per_sms": Decimal("0.0400"),
    },
    PlanTier.STANDARD: {
        "base_fee": Decimal("2500.00"),
        "rate_per_student_month": Decimal("0.00"),
        "is_pilot_flat_fee": False,
        "pilot_flat_amount": Decimal("0.00"),
        "include_hosting_fee": False,
        "sms_cost_basis": Decimal("0.03080"),
        "sms_margin_percent": Decimal("30.00"),
        "rate_per_sms": Decimal("0.0400"),
    },
    PlanTier.PREMIUM: {
        "base_fee": Decimal("4500.00"),
        "rate_per_student_month": Decimal("0.00"),
        "is_pilot_flat_fee": False,
        "pilot_flat_amount": Decimal("0.00"),
        "include_hosting_fee": False,
        "sms_cost_basis": Decimal("0.03080"),
        "sms_margin_percent": Decimal("30.00"),
        "rate_per_sms": Decimal("0.0400"),
    },
    PlanTier.PILOT: {
        "base_fee": Decimal("2500.00"),
        "rate_per_student_month": Decimal("0.00"),
        "is_pilot_flat_fee": True,
        "pilot_flat_amount": Decimal("2500.00"),
        "include_hosting_fee": False,
        "sms_cost_basis": Decimal("0.03080"),
        "sms_margin_percent": Decimal("30.00"),
        "rate_per_sms": Decimal("0.0400"),
    },
    PlanTier.ENTERPRISE: {
        "base_fee": Decimal("0.00"),
        "rate_per_student_month": Decimal("0.00"),
        "is_pilot_flat_fee": False,
        "pilot_flat_amount": Decimal("0.00"),
        "include_hosting_fee": False,
        "sms_cost_basis": Decimal("0.03080"),
        "sms_margin_percent": Decimal("30.00"),
        "rate_per_sms": Decimal("0.0400"),
    },
}


PUBLISHED_PACKAGE_PRICES = {
    PlanTier.STARTER: {
        BillingCycle.TERMLY: Decimal("900.00"),
        BillingCycle.MONTHLY: Decimal("350.00"),
        BillingCycle.ANNUALLY: Decimal("2565.00"),
    },
    PlanTier.GROWTH: {
        BillingCycle.TERMLY: Decimal("1800.00"),
        BillingCycle.MONTHLY: Decimal("700.00"),
        BillingCycle.ANNUALLY: Decimal("5130.00"),
    },
    PlanTier.STANDARD: {
        BillingCycle.TERMLY: Decimal("2500.00"),
        BillingCycle.MONTHLY: Decimal("950.00"),
        BillingCycle.ANNUALLY: Decimal("7125.00"),
    },
    PlanTier.PREMIUM: {
        BillingCycle.TERMLY: Decimal("4500.00"),
        BillingCycle.MONTHLY: Decimal("1700.00"),
        BillingCycle.ANNUALLY: Decimal("12825.00"),
    },
}


# Under Decision D10 (Option A), all canonical software module groups are included
# in every subscription band at GH₵0 recurring module add-on cost. Keep the empty
# map exported so billing views and platform API callers remain compatible.
ADD_ON_PRICES_PER_TERM: dict[str, dict[str, Decimal]] = {}


def get_package_price(plan_tier: str, billing_cycle: str) -> Decimal | None:
    """Resolve package price from SubscriptionPackageConfig or fallback catalog."""
    from tenancy.models import SubscriptionPackageConfig

    pkg = SubscriptionPackageConfig.objects.filter(
        plan_tier=plan_tier, is_active=True
    ).first()
    if pkg is not None:
        if billing_cycle == BillingCycle.MONTHLY:
            return pkg.monthly_price
        if billing_cycle == BillingCycle.TERMLY:
            return pkg.termly_price
        if billing_cycle == BillingCycle.ANNUALLY:
            return pkg.annual_price
    return PUBLISHED_PACKAGE_PRICES.get(plan_tier, {}).get(billing_cycle)


def get_addon_termly_price(feature_key: str, plan_tier: str) -> Decimal | None:
    """
    Resolve termly software module add-on price.

    Under Option A (Decision D10), canonical module groups are included at GH₵0.00
    across all tiers, returning ``None`` so no module add-on line item is billed.
    """
    from tenancy.models import FeatureGroupPrice

    row = (
        FeatureGroupPrice.objects.select_related("feature_group")
        .filter(feature_group__key=feature_key, plan_tier=plan_tier)
        .first()
    )
    if row is not None:
        if row.is_included or not row.termly_price or row.termly_price <= 0:
            return None
        return row.termly_price
    return ADD_ON_PRICES_PER_TERM.get(feature_key, {}).get(plan_tier)


def get_or_create_subscription(tenant: Tenant) -> TenantSubscription:
    subscription = getattr(tenant, "subscription", None)
    if subscription is None:
        subscription, _ = TenantSubscription.objects.get_or_create(
            tenant=tenant,
            defaults={"plan_tier": PlanTier.FREE},
        )
    return subscription


PLAN_LIMIT_KEYS = ("max_students", "max_staff", "max_dormitories", "max_sms_monthly")
CUSTOM_CAPACITY_FIELDS = ("custom_student_capacity", "custom_staff_capacity")
CLEARABLE_FIELDS = (
    *CUSTOM_CAPACITY_FIELDS,
    "custom_base_price",
    "subscription_start",
    "subscription_end",
    "next_renewal_date",
)
EDITABLE_FIELDS = (
    "plan_tier",
    "billing_cycle",
    "extra_student_blocks",
    "priority_support_enabled",
    "enterprise_contract_ref",
    "currency",
    *CLEARABLE_FIELDS,
)


def _use_new_plan_limits(subscription: TenantSubscription, changes: dict) -> None:
    """Drop limits saved for the old plan, so the new plan's limits apply."""
    features = dict(subscription.features or {})
    replaced = {key: features.pop(key) for key in PLAN_LIMIT_KEYS if key in features}
    if replaced:
        subscription.features = features
        changes["limits_replaced"] = replaced
    for field in CUSTOM_CAPACITY_FIELDS:
        old_value = getattr(subscription, field, None)
        if old_value is not None:
            setattr(subscription, field, None)
            changes[field] = {"old": old_value, "new": None}


def update_subscription(
    tenant: Tenant,
    *,
    operator: str,
    plan_tier: str | None = None,
    apply_plan_defaults: bool = False,
    billing_cycle: str | None = None,
    feature_overrides: dict[str, int | bool | None] | None = None,
    base_fee: Decimal | None = None,
    rate_per_student_month: Decimal | None = None,
    infra_cost_basis_monthly: Decimal | None = None,
    infra_margin_percent: Decimal | None = None,
    include_hosting_fee: bool | None = None,
    sms_package: int | None = None,
    sms_cost_basis: Decimal | None = None,
    sms_margin_percent: Decimal | None = None,
    rate_per_sms: Decimal | None = None,
    currency: str | None = None,
    extra_student_blocks: int | None = None,
    priority_support_enabled: bool | None = None,
    subscription_start: date | None = None,
    subscription_end: date | None = None,
    next_renewal_date: date | None = None,
    custom_base_price: Decimal | None = None,
    custom_student_capacity: int | None = None,
    custom_staff_capacity: int | None = None,
    enterprise_contract_ref: str | None = None,
    clear_fields: Iterable[str] = (),
) -> TenantSubscription:
    """Change the given values. ``None`` leaves a value alone; name a field in
    ``clear_fields`` to empty it."""
    subscription = get_or_create_subscription(tenant)
    changes = {}

    if plan_tier:
        old_plan = subscription.plan_tier
        subscription.plan_tier = plan_tier
        changes["plan_tier"] = {"old": old_plan, "new": plan_tier}
        if plan_tier in TIER_RATE_DEFAULTS:
            defaults = TIER_RATE_DEFAULTS[plan_tier]
            for field, value in defaults.items():
                setattr(subscription, field, value)
        if plan_tier == PlanTier.PREMIUM:
            subscription.priority_support_enabled = True
            subscription.features = {
                **(subscription.features or {}),
                "priority_support": True,
            }
        elif old_plan == PlanTier.PREMIUM and priority_support_enabled is None:
            subscription.priority_support_enabled = False
            features = dict(subscription.features or {})
            features["priority_support"] = False
            subscription.features = features
        if plan_tier != old_plan:
            _use_new_plan_limits(subscription, changes)
        if apply_plan_defaults:
            plan_key = plan_tier if plan_tier in PLAN_DEFAULTS else "free"
            subscription.features = dict(PLAN_DEFAULTS[plan_key])
            changes["features_reset"] = plan_key
            from tenancy.services.features import _sync_canonical_entitlement_record
            from tenancy.entitlements import CANONICAL_FEATURE_GROUPS

            for group_key in CANONICAL_FEATURE_GROUPS:
                _sync_canonical_entitlement_record(
                    tenant,
                    group_key,
                    bool(subscription.features.get(group_key, False)),
                    source=(
                        TenantFeatureEntitlement.Source.ENTERPRISE
                        if plan_tier == PlanTier.ENTERPRISE
                        else TenantFeatureEntitlement.Source.PACKAGE
                    ),
                    operator=operator,
                    grant_reason=f"Plan tier defaults ({plan_tier})",
                )

    if billing_cycle is not None:
        if billing_cycle not in BillingCycle.values:
            raise ValueError(f"Unsupported billing cycle: {billing_cycle}")
        if subscription.billing_cycle != billing_cycle:
            changes["billing_cycle"] = {
                "old": subscription.billing_cycle,
                "new": billing_cycle,
            }
            subscription.billing_cycle = billing_cycle

    if extra_student_blocks is not None:
        if extra_student_blocks < 0:
            raise ValueError("extra_student_blocks cannot be negative.")
        effective_cycle = subscription.billing_cycle
        if extra_student_blocks and effective_cycle == BillingCycle.MONTHLY:
            raise ValueError(
                "Additional student capacity blocks are termly or annual only."
            )
        changes["extra_student_blocks"] = {
            "old": subscription.extra_student_blocks,
            "new": extra_student_blocks,
        }
        subscription.extra_student_blocks = extra_student_blocks

    if priority_support_enabled is not None:
        effective_support = (
            True
            if subscription.plan_tier == PlanTier.PREMIUM
            else bool(priority_support_enabled)
        )
        if (
            effective_support
            and subscription.plan_tier in {PlanTier.STARTER, PlanTier.GROWTH, PlanTier.STANDARD}
            and subscription.billing_cycle == BillingCycle.MONTHLY
        ):
            raise ValueError("Recurring priority support is termly or annual only.")
        if subscription.priority_support_enabled != effective_support:
            changes["priority_support_enabled"] = {
                "old": subscription.priority_support_enabled,
                "new": effective_support,
            }
            subscription.priority_support_enabled = effective_support
        features = dict(subscription.features or {})
        features["priority_support"] = effective_support
        subscription.features = features

    if subscription_start is not None:
        subscription.subscription_start = subscription_start
        changes["subscription_start"] = subscription_start.isoformat()
    if subscription_end is not None:
        subscription.subscription_end = subscription_end
        changes["subscription_end"] = subscription_end.isoformat()
    if next_renewal_date is not None:
        subscription.next_renewal_date = next_renewal_date
        changes["next_renewal_date"] = next_renewal_date.isoformat()
    if custom_base_price is not None:
        if custom_base_price < 0:
            raise ValueError("custom_base_price cannot be negative.")
        subscription.custom_base_price = custom_base_price
        changes["custom_base_price"] = str(custom_base_price)
    if custom_student_capacity is not None:
        if custom_student_capacity < 0:
            raise ValueError("custom_student_capacity cannot be negative.")
        subscription.custom_student_capacity = custom_student_capacity
        changes["custom_student_capacity"] = custom_student_capacity
    if custom_staff_capacity is not None:
        if custom_staff_capacity < 0:
            raise ValueError("custom_staff_capacity cannot be negative.")
        subscription.custom_staff_capacity = custom_staff_capacity
        changes["custom_staff_capacity"] = custom_staff_capacity
    if enterprise_contract_ref is not None:
        subscription.enterprise_contract_ref = enterprise_contract_ref.strip()
        changes["enterprise_contract_ref"] = subscription.enterprise_contract_ref
    for field in clear_fields:
        if field not in CLEARABLE_FIELDS:
            raise ValueError(f"{field} cannot be cleared.")
        old_value = getattr(subscription, field)
        if old_value is not None:
            setattr(subscription, field, None)
            changes[field] = {"old": str(old_value), "new": None}

    if getattr(subscription, "billing_cycle", BillingCycle.TERMLY) == BillingCycle.MONTHLY:
        if (getattr(subscription, "extra_student_blocks", 0) or 0) > 0:
            raise ValueError(
                "Additional student capacity blocks are termly or annual only."
            )
        if (
            getattr(subscription, "priority_support_enabled", False)
            and subscription.plan_tier in {PlanTier.STARTER, PlanTier.GROWTH, PlanTier.STANDARD}
        ):
            raise ValueError("Recurring priority support is termly or annual only.")

    if feature_overrides:
        allowed_features = set(PLAN_DEFAULTS["free"])
        unknown_features = set(feature_overrides) - allowed_features
        if unknown_features:
            raise ValueError(
                "Unsupported subscription feature override(s): "
                + ", ".join(sorted(unknown_features))
            )
        features = dict(subscription.features or {})
        applied_overrides = {}
        for key, value in feature_overrides.items():
            if value is None:
                continue
            if key.startswith("max_") and int(value) < 0:
                raise ValueError(f"{key} cannot be negative.")
            if features.get(key) != value:
                features[key] = value
                applied_overrides[key] = value
        if applied_overrides:
            subscription.features = features
            changes["feature_overrides"] = applied_overrides

    decimal_updates = (
        ("base_fee", base_fee),
        ("rate_per_student_month", rate_per_student_month),
        ("infra_cost_basis_monthly", infra_cost_basis_monthly),
        ("infra_margin_percent", infra_margin_percent),
        ("sms_cost_basis", sms_cost_basis),
        ("sms_margin_percent", sms_margin_percent),
        ("rate_per_sms", rate_per_sms),
    )
    for field, value in decimal_updates:
        if value is not None:
            if value < 0:
                raise ValueError(f"{field} cannot be negative.")
            changes[field] = {"old": str(getattr(subscription, field)), "new": str(value)}
            setattr(subscription, field, value)

    if include_hosting_fee is not None:
        subscription.include_hosting_fee = include_hosting_fee
        changes["include_hosting_fee"] = include_hosting_fee

    if sms_package is not None:
        credits, unit_cost = SMS_PACKAGES[sms_package]
        subscription.sms_cost_basis = unit_cost
        subscription.rate_per_sms = round(
            unit_cost * (Decimal("1.0") + subscription.sms_margin_percent / Decimal("100")),
            4,
        )
        changes["sms_package"] = {
            "package_price": sms_package,
            "credits": credits,
            "unit_cost": str(unit_cost),
        }

    if sms_margin_percent is not None:
        subscription.rate_per_sms = round(
            subscription.sms_cost_basis
            * (Decimal("1.0") + subscription.sms_margin_percent / Decimal("100")),
            4,
        )

    if currency is not None:
        currency = currency.strip().upper()
        if len(currency) != 3:
            raise ValueError("Currency must be a 3-letter ISO 4217 code.")
        subscription.currency = currency
        changes["currency"] = currency

    if changes:
        subscription.save()
        record_platform_event(
            action="subscription_update",
            tenant_schema=tenant.schema_name,
            detail=f"Subscription updated for '{tenant.schema_name}'.",
            operator=operator,
            metadata={"changes": changes},
        )
    return subscription


def _lock_subscription(tenant: Tenant) -> TenantSubscription:
    """Lock the school's subscription and use the locked copy from here on."""
    subscription = TenantSubscription.objects.select_for_update().get(
        pk=get_or_create_subscription(tenant).pk
    )
    tenant.subscription = subscription
    return subscription


def _check_dates(subscription: TenantSubscription) -> None:
    start, end = subscription.subscription_start, subscription.subscription_end
    if start and end and start > end:
        raise ValueError("The end date must be on or after the start date.")


def _grace_end_while_suspended(end_date: date | None) -> date | None:
    """Leave no grace period, so the hourly check keeps the school suspended
    after its end date passes."""
    if end_date is None:
        return None
    return max(end_date, timezone.localdate() - timedelta(days=1))


def edit_subscription(
    tenant: Tenant, *, operator: str, values: dict, apply_plan_defaults: bool = False
) -> bool:
    """Save the console's subscription form. Returns whether anything changed.

    Only values that differ are passed on: naming the plan again would reset its
    rates, and ``None`` here means the operator emptied the box.
    """
    with transaction.atomic():
        subscription = _lock_subscription(tenant)
        changed = {
            field: values[field]
            for field in EDITABLE_FIELDS
            if field in values and values[field] != getattr(subscription, field)
        }
        if not changed:
            return False
        update_subscription(
            tenant,
            operator=operator,
            apply_plan_defaults=apply_plan_defaults and "plan_tier" in changed,
            clear_fields=[field for field, value in changed.items() if value is None],
            **{field: value for field, value in changed.items() if value is not None},
        )
        _check_dates(subscription)
        if "subscription_end" in changed:
            # The old grace period belonged to the old end date.
            subscription.grace_ends_at = (
                _grace_end_while_suspended(subscription.subscription_end)
                if subscription.lifecycle_status == "suspended"
                else None
            )
            subscription.save(update_fields=["grace_ends_at", "updated_at"])
            if subscription.lifecycle_status in {"active", "grace"}:
                # Show the right status now instead of after the hourly check.
                from tenancy.services.lifecycle import subscription_lifecycle

                subscription_lifecycle(tenant)
    return True


STATE_CHANGES = {
    "suspend": "suspended",
    "cancel": "cancelled",
    "restart": "active",
}


def allowed_state_changes(subscription: TenantSubscription | None) -> tuple[str, ...]:
    if subscription is None:
        return ()
    status = subscription.lifecycle_status
    allowed = []
    if status in {"trial", "pending_activation", "active", "grace", "read_only"}:
        allowed.append("suspend")
    if status != "cancelled":
        allowed.append("cancel")
    if status != "active":
        allowed.append("restart")
    return tuple(allowed)


def change_subscription_state(
    tenant: Tenant,
    change: str,
    *,
    operator: str,
    reason: str = "",
    end_date: date | None = None,
) -> TenantSubscription:
    """Suspend, cancel or restart a school's subscription."""
    reason = reason.strip()
    with transaction.atomic():
        subscription = _lock_subscription(tenant)
        if change not in allowed_state_changes(subscription):
            raise ValueError(
                "This is not possible while the subscription is "
                f"'{subscription.get_lifecycle_status_display()}'."
            )
        old_status = subscription.lifecycle_status
        if change == "restart":
            new_end = end_date or subscription.subscription_end
            if new_end is None or new_end < timezone.localdate():
                raise ValueError(
                    "Enter an end date that has not passed to restart this subscription."
                )
            if new_end != subscription.subscription_end:
                subscription.subscription_end = new_end
                subscription.next_renewal_date = new_end + timedelta(days=1)
            _check_dates(subscription)
            subscription.grace_ends_at = None
        else:
            if not reason:
                raise ValueError("Enter a reason. It is kept in the activity history.")
            if change == "suspend":
                subscription.grace_ends_at = _grace_end_while_suspended(
                    subscription.subscription_end
                )
        subscription.lifecycle_status = STATE_CHANGES[change]
        subscription.save()
        record_platform_event(
            action=f"subscription_{change}",
            tenant_schema=tenant.schema_name,
            detail=(
                f"Subscription changed to '{subscription.get_lifecycle_status_display()}'."
                + (f" Reason: {reason}" if reason else "")
            ),
            operator=operator,
            metadata={
                "old": old_status,
                "new": subscription.lifecycle_status,
                "reason": reason,
                "subscription_end": str(subscription.subscription_end or ""),
            },
        )
    return subscription
