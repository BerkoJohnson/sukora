from datetime import date

from django.db import transaction
from django.utils import timezone

from tenancy.entitlements import effective_quota_limit
from tenancy.models import (
    CapacityWarningLog,
    Tenant,
    TenantCapacityException,
)
from tenancy.services.audit import record_platform_event


def effective_limit(key: str, *, tenant: Tenant) -> int | None:
    return effective_quota_limit(key, schema_name=tenant.schema_name)


def capacity_status(current: int, limit: int | None) -> dict:
    if limit is None:
        return {"status": "unlimited", "percent": 0}
    percent = (current * 100 // limit) if limit else 100
    if percent >= 100:
        status = "blocked"
    elif percent >= 90:
        status = "critical"
    elif percent >= 80:
        status = "warning"
    else:
        status = "ok"
    return {"status": status, "percent": percent}


def _period_key(tenant: Tenant) -> str:
    subscription = getattr(tenant, "subscription", None)
    if subscription and subscription.subscription_start and subscription.subscription_end:
        return f"{subscription.subscription_start}:{subscription.subscription_end}"
    now = timezone.localdate()
    return f"{now:%Y-%m}"


def _notify_tenant_admins_capacity(tenant: Tenant, *, dimension_label: str, percent: int, current: int, limit: int):
    try:
        from django.db import connection
        from django_pgschemas.schema import activate, activate_public
        from core.models import StaffNotification, StaffRole, UserProfile

        previous_schema = getattr(connection, "schema_name", "public")
        try:
            activate(tenant)
            admin_users = [
                p.user
                for p in UserProfile.objects.filter(
                    role__in=(StaffRole.HEADMASTER, StaffRole.ADMIN),
                    user__is_active=True,
                ).select_related("user")
            ]
            for user in admin_users:
                StaffNotification.objects.create(
                    user=user,
                    kind=StaffNotification.Kind.GENERAL,
                    title=f"{dimension_label} capacity at {percent}%",
                    message=(
                        f"Your school has used {current} of {limit} permitted "
                        f"{dimension_label.lower()} places. Visit Billing to "
                        "review capacity blocks or upgrade options."
                    ),
                )
        finally:
            if previous_schema and previous_schema != "public":
                from tenancy.models import Tenant as _Tenant

                prev = _Tenant.objects.filter(schema_name=previous_schema).first()
                if prev:
                    activate(prev)
                else:
                    activate_public()
            else:
                activate_public()
    except Exception:
        # Never block transactional operations if notification delivery fails.
        pass


def recalculate_and_notify_capacity(*, tenant: Tenant, current_students: int, current_staff: int) -> dict:
    period_key = _period_key(tenant)
    result = {}
    for key, dim, label, current in (
        ("max_students", "students", "Student", current_students),
        ("max_staff", "staff", "Staff account", current_staff),
    ):
        limit = effective_limit(key, tenant=tenant)
        state = capacity_status(current, limit)
        result[key] = {"limit": limit, "current": current, **state}
        if limit is not None:
            for threshold in (100, 90, 80):
                if state["percent"] >= threshold:
                    _, created = CapacityWarningLog.objects.get_or_create(
                        tenant=tenant,
                        dimension=dim,
                        threshold_pct=threshold,
                        subscription_period_key=period_key,
                        defaults={
                            "current_count": current,
                            "limit_count": limit,
                        },
                    )
                    if created:
                        record_platform_event(
                            action="capacity_warning",
                            tenant_schema=tenant.schema_name,
                            detail=(
                                f"{label} usage reached {threshold}% threshold "
                                f"({current}/{limit})."
                            ),
                            operator="system",
                            metadata={**result[key], "threshold_pct": threshold},
                        )
                        _notify_tenant_admins_capacity(
                            tenant,
                            dimension_label=label,
                            percent=state["percent"],
                            current=current,
                            limit=limit,
                        )
                    break
    return result


def grant_capacity_exception(
    tenant: Tenant,
    *,
    dimension: str,
    extra_allowance: int,
    ends_at: date,
    reason: str,
    approved_by: str,
    starts_at: date | None = None,
) -> TenantCapacityException:
    if extra_allowance <= 0:
        raise ValueError("extra_allowance must be greater than zero.")
    if not reason.strip():
        raise ValueError("A documented reason is required for a capacity exception.")
    start = starts_at or timezone.localdate()
    if ends_at < start:
        raise ValueError("Exception end date cannot precede start date.")

    with transaction.atomic():
        exc = TenantCapacityException.objects.create(
            tenant=tenant,
            dimension=dimension,
            extra_allowance=extra_allowance,
            starts_at=start,
            ends_at=ends_at,
            reason=reason.strip(),
            approved_by=approved_by,
        )
        record_platform_event(
            action="capacity_exception_grant",
            tenant_schema=tenant.schema_name,
            detail=(
                f"Granted +{extra_allowance} {dimension} exception until {ends_at}."
            ),
            operator=approved_by,
            metadata={
                "exception_id": exc.pk,
                "dimension": dimension,
                "extra_allowance": extra_allowance,
                "starts_at": start.isoformat(),
                "ends_at": ends_at.isoformat(),
                "reason": exc.reason,
            },
        )
        return exc


def revoke_capacity_exception(
    exception_id: int,
    *,
    tenant: Tenant,
    operator: str,
) -> TenantCapacityException:
    with transaction.atomic():
        exc = TenantCapacityException.objects.select_for_update().get(
            pk=exception_id, tenant=tenant
        )
        if exc.revoked_at is None:
            exc.revoked_at = timezone.now()
            exc.save(update_fields=["revoked_at"])
            record_platform_event(
                action="capacity_exception_revoke",
                tenant_schema=tenant.schema_name,
                detail=f"Revoked {exc.dimension} exception (#{exc.pk}).",
                operator=operator,
                metadata={"exception_id": exc.pk, "dimension": exc.dimension},
            )
        return exc
