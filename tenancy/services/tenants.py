from typing import Any

from django.conf import settings
from django.db import DatabaseError, connection
from django.db.models import Q

from tenancy.models import Domain, PlanTier, Tenant, TenantSubscription
from tenancy.services.audit import record_platform_event


def get_tenant_student_count(tenant: Tenant) -> int | None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = 'core_student'",
            [tenant.schema_name],
        )
        if not cursor.fetchone():
            return None

    try:
        with tenant:
            from core.models import Student

            enrolled_status = getattr(
                getattr(Student, "EnrollmentStatus", None), "ENROLLED", "Enrolled"
            )
            return Student.objects.filter(status=enrolled_status).count()
    except DatabaseError:
        return None


def get_tenant_directory(
    *,
    status: str = "all",
    plan: str | None = None,
    query: str = "",
    operator: str | None = None,
) -> dict[str, Any]:
    if not settings.TENANCY_ENABLED:
        raise RuntimeError(
            "Set TENANCY_ENABLED=true before using platform management services."
        )

    tenants = Tenant.objects.all().order_by("name")
    if status == "active":
        tenants = tenants.filter(is_active=True)
    elif status == "inactive":
        tenants = tenants.filter(is_active=False)
    if plan:
        tenants = tenants.filter(subscription__plan_tier=plan)
    if query:
        tenants = tenants.filter(
            Q(name__icontains=query)
            | Q(schema_name__icontains=query)
            | Q(domains__domain__icontains=query)
        ).distinct()

    filter_label = {
        "active": "Active tenants only",
        "inactive": "Inactive tenants only",
    }.get(status, "All tenants")
    if plan:
        filter_label += f" [Plan: {plan}]"

    tenant_rows = []
    active_count = 0
    inactive_count = 0
    pilot_count = 0
    total_enrolled = 0

    for tenant in tenants:
        active_count += int(tenant.is_active)
        inactive_count += int(not tenant.is_active)

        domains = Domain.objects.filter(tenant=tenant)
        primary_domain = (
            domains.filter(is_primary=True).first()
            or domains.filter(is_verified=True).first()
            or domains.first()
        )
        subscription = getattr(tenant, "subscription", None)
        if subscription is None:
            subscription = TenantSubscription.objects.filter(tenant=tenant).first()

        plan_tier = subscription.plan_tier if subscription else PlanTier.FREE
        enrolled_count = get_tenant_student_count(tenant)
        if enrolled_count is not None:
            total_enrolled += enrolled_count
        pilot_count += int(plan_tier == PlanTier.PILOT)
        tenant_rows.append(
            {
                "schema_name": tenant.schema_name,
                "name": tenant.name,
                "primary_domain": primary_domain.domain if primary_domain else "—",
                "plan_tier": plan_tier,
                "plan_display": (
                    subscription.get_plan_tier_display()
                    if subscription
                    else "Free / Trial"
                ),
                "is_active": tenant.is_active,
                "enrolled_students": enrolled_count,
                "created_at": (
                    tenant.created_at.isoformat() if tenant.created_at else None
                ),
                "tenant": tenant,
                "subscription": subscription,
                "domain": primary_domain,
            }
        )

    if operator is not None:
        record_platform_event(
            action="tenant_list",
            tenant_schema="all",
            detail=(
                f"Listed tenants with filter '{filter_label}' "
                f"(found {len(tenant_rows)} tenants)."
            ),
            operator=operator,
            metadata={
                "filter": filter_label,
                "count": len(tenant_rows),
                "plan_filter": plan,
            },
        )

    return {
        "filter": filter_label,
        "tenants": tenant_rows,
        "total_tenants": len(tenant_rows),
        "active_tenants": active_count,
        "inactive_tenants": inactive_count,
        "pilot_tenants": pilot_count,
        "total_enrolled_students": total_enrolled,
    }


def get_tenant_by_schema(schema_name: str) -> Tenant:
    return Tenant.objects.get(schema_name=schema_name)
