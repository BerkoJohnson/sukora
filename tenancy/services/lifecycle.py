from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from tenancy.models import Tenant
from tenancy.services.audit import record_platform_event
from tenancy.services.invoicing import mark_overdue_invoices

DEFAULT_GRACE_DAYS = 14


def subscription_lifecycle(tenant: Tenant, *, grace_days: int = DEFAULT_GRACE_DAYS) -> dict:
    subscription = getattr(tenant, "subscription", None)
    if subscription is None:
        return {"status": "active", "mode": "full"}

    if subscription.lifecycle_status in {"trial", "pending_activation", "cancelled", "expired", "read_only"}:
        return {
            "status": subscription.lifecycle_status,
            "mode": "full" if subscription.lifecycle_status in {"trial", "pending_activation"} else "read_only",
            "subscription_end": subscription.subscription_end,
            "grace_ends_at": subscription.grace_ends_at,
        }

    today = timezone.localdate()
    end_date = subscription.subscription_end
    grace_ends_at = subscription.grace_ends_at

    if subscription.lifecycle_status == "suspended" and (end_date is None or today <= end_date):
        return {
            "status": "suspended",
            "mode": "read_only",
            "subscription_end": end_date,
            "grace_ends_at": grace_ends_at,
        }

    if end_date and (grace_ends_at is None or grace_ends_at < end_date):
        grace_ends_at = end_date + timedelta(days=grace_days)
        subscription.grace_ends_at = grace_ends_at
        subscription.save(update_fields=["grace_ends_at", "updated_at"])

    if end_date is None:
        status = "active"
    elif today <= end_date:
        status = "active"
    elif grace_ends_at and today <= grace_ends_at:
        status = "grace"
    else:
        status = "suspended"

    if status != subscription.lifecycle_status:
        subscription.lifecycle_status = status
        subscription.save(update_fields=["lifecycle_status", "updated_at"])
        record_platform_event(
            action="subscription_lifecycle",
            tenant_schema=tenant.schema_name,
            detail=f"Subscription lifecycle changed to {status}.",
            operator="system",
            metadata={"status": status, "subscription_end": str(end_date)},
        )

    return {
        "status": status,
        "mode": "read_only" if status in {"suspended", "read_only"} else "full",
        "subscription_end": end_date,
        "grace_ends_at": grace_ends_at,
    }


def reconcile_all_subscription_lifecycle() -> int:
    mark_overdue_invoices()
    reconciled = 0
    for tenant in Tenant.objects.select_related("subscription").all():
        subscription_lifecycle(tenant)
        reconciled += 1
    return reconciled
