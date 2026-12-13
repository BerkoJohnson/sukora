"""Tenant-aware cache key generation and transaction-safe cache helpers."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.db import transaction


def get_active_schema_name() -> str:
    """Return the active PostgreSQL schema name, or ``'public'`` outside a tenant."""
    if not getattr(settings, "TENANCY_ENABLED", False):
        return "public"
    try:
        from django_pgschemas.schema import get_current_schema

        current = get_current_schema()
        schema_name = getattr(current, "schema_name", None)
        if schema_name:
            return schema_name
    except Exception:
        pass
    return "public"


def make_tenant_cache_key(key: str, key_prefix: str, version: int) -> str:
    """Scope cache keys to the active tenant schema unless prefixed with ``platform:``.

    Cross-tenant platform records (verified domain routing, tenant subscriptions)
    must use the ``platform:`` prefix so invalidation from the ``public`` schema
    clears the exact key read during request routing and entitlement checks.
    """
    if isinstance(key, str) and key.startswith("platform:"):
        return f"{key_prefix}:{version}:{key}"
    return f"{get_active_schema_name()}:{key_prefix}:{version}:{key}"


def cache_set_on_commit(key: str, value, timeout: int = 300) -> None:
    """Write *value* to the default cache only after the current transaction commits.

    Prevents uncommitted writes inside ``transaction.atomic()`` blocks (including
    Django ``TestCase`` rollbacks) from leaking stale entries into shared caches.
    """
    transaction.on_commit(lambda: cache.set(key, value, timeout=timeout))


def cache_delete_now_and_on_commit(*keys: str) -> None:
    """Evict *keys* immediately for the current request and again upon commit."""
    valid_keys = [key for key in keys if key]
    if not valid_keys:
        return
    for key in valid_keys:
        cache.delete(key)
    transaction.on_commit(lambda: [cache.delete(key) for key in valid_keys])
