import hashlib
from contextlib import contextmanager
from datetime import timedelta
from functools import wraps
from types import SimpleNamespace

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from django_pgschemas.schema import get_current_schema

from schoolsystem.cache import cache_set_on_commit
from tenancy.feature_defaults import PLAN_DEFAULTS
from tenancy.models import TenantSubscription

SUBSCRIPTION_CACHE_TTL_SECONDS = 300
_SUBSCRIPTION_NONE = "__none__"

CANONICAL_FEATURE_GROUPS = (
    "student_identity",
    "boarding_management",
    "movement_safety",
    "student_welfare",
    "guardian_communication",
    "insights_reporting",
)

# Map legacy feature keys in core/views and core/api/views onto the 6 canonical
# optional feature groups so every route enforces the approved tier matrix.
CANONICAL_FEATURE_ALIASES = {
    "student_id_cards": "student_identity",
    "roll_call": "boarding_management",
    "exeat_gate": "movement_safety",
    "sick_bay": "student_welfare",
    "sms_dispatch": "guardian_communication",
    "advanced_reports": "insights_reporting",
}

CORE_INCLUDED_FEATURES = frozenset({"academic_features", "roster_import"})

# Exeats, gate, houses and roll call belong to SHS and SHTS. A school without
# those levels never sees them, whatever its subscription includes (D24).
SECONDARY_ONLY_FEATURES = frozenset({"boarding_management", "movement_safety"})


def subscription_cache_key(schema_name: str) -> str:
    """Return the cross-tenant platform cache key for a tenant subscription."""
    return f"platform:subscription:{schema_name}"


def _current_schema_name():
    schema = get_current_schema()
    schema_name = getattr(schema, "schema_name", None) if schema else None
    return schema_name if schema_name and schema_name != "public" else None


def _entitlement_state(tenant_id: int) -> tuple[dict[str, bool], set[str]]:
    """Return active effective grants and currently ineffective (expired/future) group keys."""
    from tenancy.models import TenantFeatureEntitlement

    today = timezone.localdate()
    active_grants: dict[str, bool] = {}
    ineffective_groups: set[str] = set()
    rows = TenantFeatureEntitlement.objects.filter(
        tenant_id=tenant_id,
        is_active=True,
        revoked_at__isnull=True,
    ).only("feature_group_key", "starts_at", "expires_at")
    for row in rows:
        starts_ok = row.starts_at is None or row.starts_at <= today
        ends_ok = row.expires_at is None or row.expires_at >= today
        if starts_ok and ends_ok:
            active_grants[row.feature_group_key] = True
        else:
            ineffective_groups.add(row.feature_group_key)
    for active_key in active_grants:
        ineffective_groups.discard(active_key)
    return active_grants, ineffective_groups


def _package_capacities(plan_tier: str) -> tuple[int | None, int | None, int]:
    from tenancy.models import SubscriptionPackageConfig

    pkg = (
        SubscriptionPackageConfig.objects.filter(plan_tier=plan_tier, is_active=True)
        .only("base_student_capacity", "base_staff_capacity", "extra_student_block_size")
        .first()
    )
    if pkg is None:
        return None, None, 100
    return (
        pkg.base_student_capacity,
        pkg.base_staff_capacity,
        int(pkg.extra_student_block_size or 100),
    )


def _subscription(schema_name=None):
    if not settings.TENANCY_ENABLED:
        return None
    schema_name = schema_name or _current_schema_name()
    if not schema_name:
        return None
    cache_key = subscription_cache_key(schema_name)
    cached = cache.get(cache_key)
    if cached == _SUBSCRIPTION_NONE:
        return None
    if isinstance(cached, dict):
        return SimpleNamespace(
            tenant_id=cached.get("tenant_id"),
            plan_tier=cached["plan_tier"],
            features=dict(cached["features"]),
            active_grants=dict(cached.get("active_grants", {})),
            ineffective_groups=set(cached.get("ineffective_groups", ())),
            pkg_student_cap=cached.get("pkg_student_cap"),
            pkg_staff_cap=cached.get("pkg_staff_cap"),
            extra_block_size=cached.get("extra_block_size", 100),
            extra_student_blocks=cached.get("extra_student_blocks", 0),
            custom_student_capacity=cached.get("custom_student_capacity"),
            custom_staff_capacity=cached.get("custom_staff_capacity"),
            lifecycle_status=cached.get("lifecycle_status", "active"),
            subscription_end=cached.get("subscription_end"),
            grace_ends_at=cached.get("grace_ends_at"),
        )
    sub = (
        TenantSubscription.objects.filter(tenant__schema_name=schema_name)
        .only(
            "tenant_id",
            "features",
            "plan_tier",
            "extra_student_blocks",
            "custom_student_capacity",
            "custom_staff_capacity",
            "lifecycle_status",
            "subscription_end",
            "grace_ends_at",
        )
        .first()
    )
    if sub is None:
        cache_set_on_commit(cache_key, _SUBSCRIPTION_NONE, timeout=SUBSCRIPTION_CACHE_TTL_SECONDS)
        return None
    grants, ineffective_groups = _entitlement_state(sub.tenant_id)
    pkg_student_cap, pkg_staff_cap, extra_block_size = _package_capacities(sub.plan_tier)
    cache_set_on_commit(
        cache_key,
        {
            "tenant_id": sub.tenant_id,
            "plan_tier": sub.plan_tier,
            "features": dict(sub.features or {}),
            "active_grants": grants,
            "ineffective_groups": sorted(ineffective_groups),
            "pkg_student_cap": pkg_student_cap,
            "pkg_staff_cap": pkg_staff_cap,
            "extra_block_size": extra_block_size,
            "extra_student_blocks": sub.extra_student_blocks,
            "custom_student_capacity": sub.custom_student_capacity,
            "custom_staff_capacity": sub.custom_staff_capacity,
            "lifecycle_status": sub.lifecycle_status,
            "subscription_end": sub.subscription_end.isoformat() if sub.subscription_end else None,
            "grace_ends_at": sub.grace_ends_at.isoformat() if sub.grace_ends_at else None,
        },
        timeout=SUBSCRIPTION_CACHE_TTL_SECONDS,
    )
    sub.active_grants = grants
    sub.ineffective_groups = ineffective_groups
    sub.pkg_student_cap = pkg_student_cap
    sub.pkg_staff_cap = pkg_staff_cap
    sub.extra_block_size = extra_block_size
    return sub


def entitlement_value(key, *, schema_name=None):
    """Read a tenant entitlement across grants, overrides, canonical groups, and defaults."""
    subscription = _subscription(schema_name)
    if subscription is None:
        if settings.TENANCY_ENABLED and (schema_name or _current_schema_name()):
            return PLAN_DEFAULTS["free"].get(key)
        return None

    # Enterprise / subscription-level capacity overrides take precedence.
    if key == "max_students" and getattr(subscription, "custom_student_capacity", None) is not None:
        return int(subscription.custom_student_capacity)
    if key == "max_staff" and getattr(subscription, "custom_staff_capacity", None) is not None:
        return int(subscription.custom_staff_capacity)

    features = subscription.features or {}
    grants = getattr(subscription, "active_grants", {}) or {}
    ineffective_groups = getattr(subscription, "ineffective_groups", set()) or set()
    canonical = CANONICAL_FEATURE_ALIASES.get(key, key)
    plan_defaults = PLAN_DEFAULTS.get(subscription.plan_tier, {})

    if canonical in CANONICAL_FEATURE_GROUPS:
        if canonical in grants:
            return True
        if canonical in ineffective_groups:
            # Explicit expired or future-dated grant rows must fail closed even
            # when plan defaults include the module group under Option A.
            return False

    if key in features:
        val = features[key]
        if key == "max_students" and val == plan_defaults.get("max_students") and getattr(subscription, "pkg_student_cap", None) is not None:
            return int(subscription.pkg_student_cap)
        if key == "max_staff" and val == plan_defaults.get("max_staff") and getattr(subscription, "pkg_staff_cap", None) is not None:
            return int(subscription.pkg_staff_cap)
        return val
    if canonical != key and canonical in features:
        return features[canonical]
    # Reverse alias check: if a legacy flag is stored without canonical key.
    for legacy_key, target_group in CANONICAL_FEATURE_ALIASES.items():
        if target_group == canonical and legacy_key in features:
            return features[legacy_key]

    if key == "max_students" and getattr(subscription, "pkg_student_cap", None) is not None:
        return int(subscription.pkg_student_cap)
    if key == "max_staff" and getattr(subscription, "pkg_staff_cap", None) is not None:
        return int(subscription.pkg_staff_cap)
    if key in plan_defaults:
        return plan_defaults[key]
    if canonical in plan_defaults:
        return plan_defaults[canonical]
    return None


def feature_fits_school_level(key) -> bool:
    """Return False for an SHS-only feature in a school with only basic levels."""
    if CANONICAL_FEATURE_ALIASES.get(key, key) not in SECONDARY_ONLY_FEATURES:
        return True
    from core.models import SchoolConfiguration

    return SchoolConfiguration.for_levels().has_secondary_levels


def feature_fits_staff(key, user) -> bool:
    """Keep teachers of basic classes only out of a combined school's SHS pages."""
    if CANONICAL_FEATURE_ALIASES.get(key, key) not in SECONDARY_ONLY_FEATURES:
        return True
    from core.permissions import works_with_secondary_students

    return works_with_secondary_students(user)


def feature_unavailable_message(key) -> str:
    """Say why the current school cannot use a feature."""
    name = key.replace("_", " ")
    if not feature_fits_school_level(key):
        return f"This school has no SHS or SHTS level, so it does not use {name}."
    return f"This tenant's subscription does not include {name}."


def feature_enabled(key, *, schema_name=None):
    """Return whether the school may use a feature.

    With ``schema_name`` this answers only for that school's subscription. Without
    it, the current school's levels are checked as well.
    """
    if not _subscription_enables(key, schema_name=schema_name):
        return False
    return schema_name is not None or feature_fits_school_level(key)


def _subscription_enables(key, *, schema_name=None):
    if not settings.TENANCY_ENABLED:
        return True
    if not (schema_name or _current_schema_name()):
        return False
    subscription = _subscription(schema_name)
    if subscription is not None and getattr(subscription, "lifecycle_status", "active") in {
        "suspended",
        "cancelled",
        "expired",
    }:
        if key not in CORE_INCLUDED_FEATURES:
            return False
    return bool(entitlement_value(key, schema_name=schema_name))


def is_subscription_read_only(*, schema_name=None) -> bool:
    """Return True only when subscription has left active/grace status."""
    if not settings.TENANCY_ENABLED:
        return False
    subscription = _subscription(schema_name)
    if subscription is None:
        return False
    return getattr(subscription, "lifecycle_status", "active") in {
        "read_only",
        "suspended",
        "cancelled",
        "expired",
    }


def _active_capacity_exception_allowance(tenant_id: int, dimension: str) -> int:
    from tenancy.models import TenantCapacityException

    today = timezone.localdate()
    total = 0
    for exc in TenantCapacityException.objects.filter(
        tenant_id=tenant_id,
        dimension=dimension,
        revoked_at__isnull=True,
        starts_at__lte=today,
        ends_at__gte=today,
    ).only("extra_allowance"):
        total += int(exc.extra_allowance or 0)
    return total


def quota_limit(key, *, schema_name=None):
    if not settings.TENANCY_ENABLED:
        return None
    value = entitlement_value(key, schema_name=schema_name)
    if value is None:
        return None
    return int(value)


def effective_quota_limit(key, *, schema_name=None):
    """Return total permitted capacity including purchased +100 blocks & active exceptions."""
    limit = quota_limit(key, schema_name=schema_name)
    if limit is None:
        return None
    subscription = _subscription(schema_name)
    if subscription is None:
        return limit
    if key == "max_students":
        block_size = int(getattr(subscription, "extra_block_size", 100) or 100)
        limit += int(getattr(subscription, "extra_student_blocks", 0) or 0) * block_size
        tenant_id = getattr(subscription, "tenant_id", None)
        if tenant_id:
            limit += _active_capacity_exception_allowance(tenant_id, "students")
    elif key == "max_staff":
        tenant_id = getattr(subscription, "tenant_id", None)
        if tenant_id:
            limit += _active_capacity_exception_allowance(tenant_id, "staff")
    return limit


def ensure_quota_available(key, current, additional=1, *, schema_name=None):
    limit = effective_quota_limit(key, schema_name=schema_name)
    if limit is not None and current + additional > limit:
        label = key.removeprefix("max_").replace("_", " ")
        raise ValidationError(f"The tenant {label} limit of {limit} has been reached.")


def quota_lock_key(schema_name, key):
    """Derive a stable signed 64-bit advisory-lock key from schema + quota type.

    PostgreSQL advisory locks take a single ``bigint``. Hashing ``schema:key``
    keeps distinct tenant/quota pairs on distinct locks without exceeding the
    signed 64-bit range.
    """
    digest = hashlib.sha256(f"{schema_name}:{key}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@contextmanager
def quota_guard(key, *, schema_name=None):
    """Serialize a quota check with its write under a transaction-scoped lock.

    Opens a transaction, takes a PostgreSQL ``pg_advisory_xact_lock`` keyed by
    the tenant schema and quota type, then yields. The lock is held until the
    surrounding transaction commits or rolls back, so the limit check and the
    row write it guards cannot interleave with another writer for the same
    tenant/quota pair (closing the check-then-write race).

    On non-PostgreSQL backends, or when tenancy is disabled, this degrades to a
    plain atomic block because there are no cross-tenant quotas to protect.
    """
    with transaction.atomic():
        if settings.TENANCY_ENABLED and connection.vendor == "postgresql":
            target_schema = schema_name or _current_schema_name() or "public"
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(%s)",
                    [quota_lock_key(target_schema, key)],
                )
        yield


@contextmanager
def reserve_quota(key, current, additional=1, *, schema_name=None):
    """Guard a quota check and the write it authorizes.

    ``current`` may be a callable so the live count is taken *inside* the lock
    (avoiding a stale count). Wrap the write in the same ``with`` block::

        with reserve_quota("max_dormitories", Dormitory.objects.count):
            super().save(*args, **kwargs)
    """
    with quota_guard(key, schema_name=schema_name):
        current_value = current() if callable(current) else current
        ensure_quota_available(
            key,
            current_value,
            additional=additional,
            schema_name=schema_name,
        )
        yield


def tenant_feature_required(feature):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not feature_enabled(feature):
                raise PermissionDenied(feature_unavailable_message(feature))
            if not feature_fits_staff(feature, getattr(request, "user", None)):
                raise PermissionDenied(
                    "This page is only for staff of SHS and SHTS classes."
                )
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def school_level_required(feature):
    """Refuse a page that is about ``feature`` in a school without that level."""

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not feature_fits_school_level(feature):
                raise PermissionDenied(feature_unavailable_message(feature))
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def current_month_start():
    now = timezone.localtime()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def sms_monthly_usage(*, schema_name=None, exclude_delivery_id=None):
    from core.models import SMSDelivery
    from core.services.sms import sms_segment_count

    month_start = current_month_start()
    reservation_cutoff = timezone.now() - timedelta(
        hours=max(1, int(getattr(settings, "SMS_STALE_DELIVERY_HOURS", 24)))
    )
    deliveries = SMSDelivery.objects.filter(
        Q(status=SMSDelivery.Status.SENT, sent_at__gte=month_start)
        | Q(
            status__in=(SMSDelivery.Status.QUEUED, SMSDelivery.Status.PROCESSING),
            created_at__gte=reservation_cutoff,
        )
    )
    if exclude_delivery_id is not None:
        deliveries = deliveries.exclude(pk=exclude_delivery_id)
    return sum(
        sms_segment_count(message)
        for message in deliveries.values_list("message", flat=True)
    )


def sms_quota_allows(additional=1, *, schema_name=None, exclude_delivery_id=None):
    limit = quota_limit("max_sms_monthly", schema_name=schema_name)
    if limit is None:
        return True
    current = sms_monthly_usage(
        schema_name=schema_name,
        exclude_delivery_id=exclude_delivery_id,
    )
    return current + additional <= limit
