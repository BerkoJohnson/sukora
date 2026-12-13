from datetime import date
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection

from tenancy.entitlements import effective_quota_limit, quota_limit
from tenancy.models import (
    PlanTier,
    SMSPlatformPricing,
    SMSTransaction,
    Tenant,
    TenantSMSWallet,
    TenantSubscription,
    WhatsAppUsageCharge,
)
from tenancy.services.audit import record_platform_event


def collect_tenant_usage(
    tenant: Tenant,
    start_date: date,
    end_date: date,
    *,
    create_missing_subscription: bool = False,
) -> dict[str, Any]:
    subscription = getattr(tenant, "subscription", None)
    if subscription is None and create_missing_subscription:
        subscription, _ = TenantSubscription.objects.get_or_create(
            tenant=tenant,
            defaults={"plan_tier": PlanTier.FREE},
        )
    if subscription is None:
        subscription = TenantSubscription(tenant=tenant, plan_tier=PlanTier.FREE)

    max_students = effective_quota_limit("max_students", schema_name=tenant.schema_name)
    max_staff = effective_quota_limit("max_staff", schema_name=tenant.schema_name)
    max_dormitories = None
    max_sms_monthly = quota_limit("max_sms_monthly", schema_name=tenant.schema_name)
    wallet = TenantSMSWallet.objects.filter(tenant=tenant).first()
    sms_pricing = SMSPlatformPricing.get_active()
    wa_pending_charges = WhatsAppUsageCharge.objects.filter(
        tenant=tenant, status__in=["pending", "pending_pricing"]
    ).count()

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            [tenant.schema_name],
        )
        schema_exists = bool(cursor.fetchone())

    if not schema_exists:
        return {
            "schema_name": tenant.schema_name,
            "school_name": tenant.name,
            "is_active": tenant.is_active,
            "plan_tier": subscription.plan_tier,
            "plan_display": subscription.get_plan_tier_display(),
            "error": "Schema not migrated in database",
        }

    with tenant:
        from core.models import (
            Dormitory,
            Exeat,
            RollCallSession,
            SMSDelivery,
            Student,
            StudentIDExport,
        )

        User = get_user_model()
        enrolled_students = Student.objects.filter(
            status=Student.EnrollmentStatus.ENROLLED
        ).count()
        total_students = Student.objects.count()
        staff_accounts = User.objects.filter(is_staff=True, is_active=True).count()
        dormitories = Dormitory.objects.count()

        sms_sent = SMSDelivery.objects.filter(
            status=SMSDelivery.Status.SENT,
            sent_at__date__range=(start_date, end_date),
        ).count()
        sms_period_qs = SMSDelivery.objects.filter(
            created_at__date__range=(start_date, end_date)
        )
        sms_failed = sms_period_qs.filter(status=SMSDelivery.Status.FAILED).count()
        sms_queued = sms_period_qs.filter(status=SMSDelivery.Status.QUEUED).count()
        exeats_count = Exeat.objects.filter(
            created_at__date__range=(start_date, end_date)
        ).count()
        id_exports_count = StudentIDExport.objects.filter(
            created_at__date__range=(start_date, end_date)
        ).count()
        roll_calls_count = RollCallSession.objects.filter(
            created_at__date__range=(start_date, end_date)
        ).count()

    sms_cost_basis = round(Decimal(sms_sent) * sms_pricing.provider_unit_cost, 2)
    sms_billed_amount = round(Decimal(sms_sent) * sms_pricing.selling_price_per_segment, 2)
    return {
        "schema_name": tenant.schema_name,
        "school_name": tenant.name,
        "is_active": tenant.is_active,
        "plan_tier": subscription.plan_tier,
        "plan_display": subscription.get_plan_tier_display(),
        "students": {
            "enrolled": enrolled_students,
            "total": total_students,
            "limit": max_students,
            "usage_ratio": (
                round(enrolled_students / max_students, 2) if max_students else None
            ),
        },
        "staff": {
            "active_accounts": staff_accounts,
            "limit": max_staff,
            "usage_ratio": round(staff_accounts / max_staff, 2) if max_staff else None,
        },
        "dormitories": {
            "configured": dormitories,
            "limit": max_dormitories,
            "usage_ratio": None,
        },
        "sms": {
            "sent": sms_sent,
            "failed": sms_failed,
            "queued": sms_queued,
            "failure_rate_pct": (
                round((sms_failed / (sms_sent + sms_failed)) * 100, 1)
                if (sms_sent + sms_failed) > 0
                else 0.0
            ),
            "monthly_limit": max_sms_monthly,
            "wallet_segments": wallet.balance_segments if wallet else 0,
            "wallet_amount": float(wallet.balance_amount) if wallet else 0.0,
            "unit_cost_basis": float(sms_pricing.provider_unit_cost),
            "margin_percent": float(sms_pricing.markup_percent),
            "unit_rate_charged": float(sms_pricing.selling_price_per_segment),
            "cost_basis_total": float(sms_cost_basis),
            "billed_total": float(sms_billed_amount),
        },
        "whatsapp": {
            "pending_count": wa_pending_charges,
        },
        "infrastructure": {
            "cost_basis_monthly": 0.0,
            "margin_percent": 0.0,
            "billed_hosting_monthly": 0.0,
        },
        "operations": {
            "exeat_requests": exeats_count,
            "id_card_exports": id_exports_count,
            "roll_calls": roll_calls_count,
        },
    }


def audit_usage_report(
    *,
    schema_name: str,
    start_date: date,
    end_date: date,
    tenant_count: int,
    operator: str,
) -> None:
    record_platform_event(
        action="tenant_usage",
        tenant_schema=schema_name,
        detail=f"Generated usage report for period {start_date} to {end_date}.",
        operator=operator,
        metadata={
            "start_date": str(start_date),
            "end_date": str(end_date),
            "tenants_count": tenant_count,
        },
    )


def require_tenancy_enabled() -> None:
    if not settings.TENANCY_ENABLED:
        raise RuntimeError(
            "Set TENANCY_ENABLED=true before using platform management services."
        )
