from collections import defaultdict
from decimal import Decimal

from django.shortcuts import render

from platform_console.decorators import platform_required
from tenancy.models import (
    Domain,
    InvoiceStatus,
    PlanTier,
    PlatformAuditLog,
    Tenant,
    TenantInvoice,
    TenantSubscription,
)
from website.models import DemoRequest, DemoRequestStatus


@platform_required
def dashboard_view(request):
    recent_tenants = list(Tenant.objects.order_by("-created_at")[:6])
    tenant_ids = [tenant.pk for tenant in recent_tenants]
    primary_domains = dict(
        Domain.objects.filter(
            tenant_id__in=tenant_ids, is_primary=True
        ).values_list("tenant_id", "domain")
    )
    subscriptions = dict(
        TenantSubscription.objects.filter(tenant_id__in=tenant_ids).values_list(
            "tenant_id", "plan_tier"
        )
    )
    recent_tenants = [
        {
            "tenant": tenant,
            "domain": primary_domains.get(tenant.pk),
            "plan": dict(PlanTier.choices).get(
                subscriptions.get(tenant.pk), "No subscription"
            ),
        }
        for tenant in recent_tenants
    ]
    open_invoices = TenantInvoice.objects.filter(
        status__in=(InvoiceStatus.ISSUED, InvoiceStatus.OVERDUE)
    )
    balances = defaultdict(lambda: Decimal("0.00"))
    for invoice in open_invoices.prefetch_related("payments"):
        balances[invoice.currency] += invoice.balance_due
    outstanding_amount_by_currency = [
        {"currency": currency, "total": total}
        for currency, total in sorted(balances.items())
    ]
    context = {
        "active_tenant_count": Tenant.objects.filter(is_active=True).count(),
        "inactive_tenant_count": Tenant.objects.filter(is_active=False).count(),
        "total_tenant_count": Tenant.objects.count(),
        "verified_domain_count": Domain.objects.filter(
            is_verified=True
        ).count(),
        "unverified_domain_count": Domain.objects.filter(
            is_verified=False
        ).count(),
        "paid_subscription_count": TenantSubscription.objects.exclude(
            plan_tier=PlanTier.FREE
        ).count(),
        "free_subscription_count": TenantSubscription.objects.filter(
            plan_tier=PlanTier.FREE
        ).count(),
        "open_invoice_count": open_invoices.count(),
        "outstanding_amount_total": sum(balances.values(), Decimal("0.00")),
        "outstanding_amount_by_currency": outstanding_amount_by_currency,
        "pending_demo_request_count": DemoRequest.objects.filter(
            status=DemoRequestStatus.NEW
        ).count(),
        "recent_tenants": recent_tenants,
        "recent_demo_requests": DemoRequest.objects.exclude(
            status=DemoRequestStatus.CLOSED
        )[:5],
        "recent_audit_events": PlatformAuditLog.objects.all()[:8],
        "platform_page_heading": "Overview",
        "show_console_shell": True,
    }
    return render(request, "platform_console/dashboard.html", context)
