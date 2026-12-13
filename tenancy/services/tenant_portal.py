from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.utils import timezone

from tenancy.entitlements import (
    CANONICAL_FEATURE_GROUPS,
    effective_quota_limit,
    feature_enabled,
    quota_limit,
)
from tenancy.models import (
    InvoiceStatus,
    PlanTier,
    SMSPlatformPricing,
    SMSTransaction,
    TenantCapacityException,
    TenantFeatureEntitlement,
    TenantSMSWallet,
    WhatsAppUsageCharge,
)
from tenancy.services.capacity import capacity_status

_GROUP_METADATA = (
    ("student_identity", "Student Identity", "core:student_registry"),
    ("boarding_management", "Boarding Management", "core:house_list"),
    ("movement_safety", "Movement & Safety", "core:exeat_list"),
    ("student_welfare", "Student Welfare", "core:conduct_list"),
    ("guardian_communication", "Guardian Communication", "core:configuration"),
    ("insights_reporting", "Insights & Reporting", "core:reports"),
)


def _local_configuration_status(group_key: str) -> tuple[bool, str]:
    try:
        from core.models import Dormitory, SMSConfiguration, WhatsAppConfiguration, ScheduledReportEmail

        if group_key == "student_identity":
            return True, "Ready (ID & QR verification active)"
        if group_key == "boarding_management":
            configured = Dormitory.objects.exists()
            return configured, "Dormitories configured" if configured else "Add houses/dormitories in Setup"
        if group_key == "movement_safety":
            return True, "Exeat & gate logs ready"
        if group_key == "student_welfare":
            return True, "Sick bay & conduct ready"
        if group_key == "guardian_communication":
            sms_cfg = SMSConfiguration.get_solo()
            wa_cfg = WhatsAppConfiguration.get_solo()
            configured = bool((sms_cfg and sms_cfg.enabled) or (wa_cfg and wa_cfg.enabled))
            parts = []
            if sms_cfg and sms_cfg.enabled:
                parts.append("SMS on")
            if wa_cfg and wa_cfg.enabled:
                parts.append("WhatsApp on")
            return configured, (", ".join(parts) if parts else "Messaging disabled in settings")
        if group_key == "insights_reporting":
            has_sched = ScheduledReportEmail.objects.filter(is_active=True).exists()
            return has_sched, "Scheduled reports active" if has_sched else "No scheduled emails configured"
    except Exception:
        pass
    return False, "Setup pending"


def _tenant_schema_metrics(tenant) -> tuple[int, int, dict[str, tuple[bool, str]]]:
    """Read student/staff counts and local config flags inside tenant schema safely."""
    from django.db import DatabaseError, connection
    from core.models import Student

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            [tenant.schema_name],
        )
        if not cursor.fetchone():
            return 0, 0, {k: (False, "Schema pending") for k, _, _ in _GROUP_METADATA}

    try:
        with tenant:
            User = get_user_model()
            active_students = Student.objects.filter(
                status=Student.EnrollmentStatus.ENROLLED
            ).count()
            active_staff = User.objects.filter(is_staff=True, is_active=True).count()
            configs = {
                key: _local_configuration_status(key)
                for key, _, _ in _GROUP_METADATA
            }
            return active_students, active_staff, configs
    except DatabaseError:
        return 0, 0, {k: (False, "Setup pending") for k, _, _ in _GROUP_METADATA}


def tenant_billing_snapshot(tenant) -> dict:
    """
    Build a strictly tenant-scoped commercial & usage snapshot for school admins.
    Never exposes platform cost bases, markups, or other schools' financial data.
    """
    subscription = getattr(tenant, "subscription", None)
    wallet = TenantSMSWallet.objects.filter(tenant=tenant).first()
    sms_pricing = SMSPlatformPricing.get_active()

    # Sanitized SMS ledger rows (omit provider_unit_cost / total_provider_cost)
    sms_transactions = [
        {
            "created_at": tx.created_at,
            "tx_type": tx.get_tx_type_display(),
            "status": tx.get_status_display(),
            "segments": tx.segments,
            "amount": tx.amount,
            "balance_after": tx.balance_after,
            "balance_amount_after": tx.balance_amount_after,
            "encoding": tx.encoding,
            "recipient_count": tx.recipient_count,
            "provider_reference": tx.provider_reference,
        }
        for tx in SMSTransaction.objects.filter(tenant=tenant).order_by("-created_at")[:25]
    ]
    sms_total_purchased = (
        SMSTransaction.objects.filter(
            tenant=tenant, tx_type=SMSTransaction.TransactionType.TOPUP
        ).aggregate(total=Sum("segments"))["total"]
        or 0
    )
    sms_total_used = abs(
        SMSTransaction.objects.filter(
            tenant=tenant,
            tx_type__in=[
                SMSTransaction.TransactionType.RESERVE,
                SMSTransaction.TransactionType.DEBIT,
            ],
            status=SMSTransaction.Status.POSTED,
        ).aggregate(total=Sum("segments"))["total"]
        or 0
    )

    # Sanitized WhatsApp usage (omit meta_cost_usd / markup / fx internals)
    wa_pending_qs = WhatsAppUsageCharge.objects.filter(
        tenant=tenant, status="pending", billable=True
    ).order_by("-occurred_at")
    wa_pending_total = (
        wa_pending_qs.aggregate(total=Sum("ghs_charge"))["total"] or Decimal("0.00")
    )
    wa_by_category = list(
        WhatsAppUsageCharge.objects.filter(tenant=tenant)
        .values("category", "status")
        .annotate(
            total_charge=Sum("ghs_charge"),
            message_count=Count("id"),
        )
        .order_by("category", "status")
    )
    wa_recent = [
        {
            "occurred_at": ch.occurred_at,
            "category": ch.category.title(),
            "status": ch.get_status_display(),
            "ghs_charge": ch.ghs_charge,
            "billable": ch.billable,
            "delivery_status": ch.delivery_status,
        }
        for ch in WhatsAppUsageCharge.objects.filter(tenant=tenant).order_by("-occurred_at")[:20]
    ]

    # Capacity summary (queried safely inside tenant schema)
    active_students, active_staff, local_configs = _tenant_schema_metrics(tenant)
    student_base = quota_limit("max_students", schema_name=tenant.schema_name)
    staff_base = quota_limit("max_staff", schema_name=tenant.schema_name)
    student_limit = effective_quota_limit("max_students", schema_name=tenant.schema_name)
    staff_limit = effective_quota_limit("max_staff", schema_name=tenant.schema_name)
    student_status = capacity_status(active_students, student_limit)
    staff_status = capacity_status(active_staff, staff_limit)
    extra_blocks = subscription.extra_student_blocks if subscription else 0

    active_exceptions = list(
        TenantCapacityException.objects.filter(
            tenant=tenant, revoked_at__isnull=True
        ).order_by("-ends_at")[:10]
    )

    # Entitlement vs Configuration Matrix
    today = timezone.localdate()
    entitlement_rows = {
        row.feature_group_key: row
        for row in TenantFeatureEntitlement.objects.filter(
            tenant=tenant, is_active=True, revoked_at__isnull=True
        ).filter(
            Q(starts_at__isnull=True) | Q(starts_at__lte=today),
            Q(expires_at__isnull=True) | Q(expires_at__gte=today),
        )
    }
    feature_matrix = []
    for key, label, url_name in _GROUP_METADATA:
        entitled = feature_enabled(key, schema_name=tenant.schema_name)
        ent_row = entitlement_rows.get(key)
        configured, config_note = local_configs.get(key, (False, "Setup pending"))
        if not entitled:
            source_label = "Not purchased"
        elif ent_row:
            source_label = ent_row.get_source_display()
        elif subscription and subscription.plan_tier == PlanTier.ENTERPRISE:
            source_label = "Enterprise agreement"
        else:
            source_label = "Included in package"
        feature_matrix.append(
            {
                "key": key,
                "name": label,
                "entitled": entitled,
                "source_label": source_label,
                "configured": configured,
                "config_note": config_note,
                "url_name": url_name,
            }
        )

    invoices = list(
        tenant.invoices.exclude(status=InvoiceStatus.DRAFT)
        .prefetch_related("line_items", "payments")
        .order_by("-billing_period_start", "-created_at")
    )
    outstanding_balance = sum(
        (
            inv.balance_due
            for inv in invoices
            if inv.status in {InvoiceStatus.ISSUED, InvoiceStatus.OVERDUE}
        ),
        Decimal("0.00"),
    )
    payment_history = sorted(
        (
            {
                "recorded_at": p.recorded_at,
                "invoice_number": inv.invoice_number,
                "method": p.get_method_display(),
                "reference": p.reference,
                "amount": p.amount,
                "is_refund": p.is_refund,
                "status": p.get_status_display(),
            }
            for inv in invoices
            for p in inv.payments.all()
        ),
        key=lambda row: row["recorded_at"],
        reverse=True,
    )[:25]

    return {
        "subscription": subscription,
        "student_capacity": {
            "base": student_base,
            "additional": int(extra_blocks or 0) * 100,
            "current": active_students,
            "limit": student_limit,
            "remaining": (max(0, student_limit - active_students) if student_limit is not None else None),
            "extra_blocks": extra_blocks,
            **student_status,
        },
        "staff_capacity": {
            "base": staff_base,
            "current": active_staff,
            "limit": staff_limit,
            "remaining": (max(0, staff_limit - active_staff) if staff_limit is not None else None),
            **staff_status,
        },
        "capacity_exceptions": [exc for exc in active_exceptions if exc.is_currently_active()],
        "feature_matrix": feature_matrix,
        "core_included": [
            "School administration & configuration",
            "Student & staff management + initial roster import",
            "Academic calendar, timetable studio & teaching workspace",
            "Assessments, examinations, ordinary & lesson attendance",
            "Basic school reports",
        ],
        "sms_balance": wallet.balance_segments if wallet else 0,
        "sms_balance_amount": wallet.balance_amount if wallet else Decimal("0.00"),
        "sms_unit_price": sms_pricing.selling_price_per_segment,
        "sms_total_purchased": sms_total_purchased,
        "sms_total_used": sms_total_used,
        "sms_transactions": sms_transactions,
        "whatsapp_pending": wa_recent,
        "whatsapp_pending_total": wa_pending_total,
        "whatsapp_by_category": wa_by_category,
        "whatsapp_configured": local_configs.get("guardian_communication", (False, ""))[1],
        "invoices": invoices,
        "outstanding_balance": outstanding_balance,
        "payment_history": payment_history,
    }
