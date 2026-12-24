from collections import defaultdict
from decimal import Decimal

from django.shortcuts import render
from django.urls import reverse

from platform_console.decorators import platform_required
from platform_console.views.support import FINISHED_STATUSES, UNFINISHED
from tenancy.models import (
    Domain,
    InvoiceStatus,
    OnboardingSession,
    OnboardingStatus,
    PlanTier,
    PlatformAuditLog,
    PlatformJob,
    PlatformJobStatus,
    SupportTicket,
    Tenant,
    TenantInvoice,
    TenantSubscription,
)
from website.models import DemoRequest, DemoRequestStatus


def _needs_attention():
    """What is waiting for someone, each with the list that shows it."""
    counts = [
        (
            TenantInvoice.objects.filter(status=InvoiceStatus.OVERDUE).count(),
            ("overdue invoice", "overdue invoices"),
            "billing",
            InvoiceStatus.OVERDUE,
        ),
        (
            PlatformJob.objects.filter(status=PlatformJobStatus.FAILED).count(),
            ("failed job", "failed jobs"),
            "job_list",
            PlatformJobStatus.FAILED,
        ),
        (
            SupportTicket.objects.exclude(status__in=FINISHED_STATUSES).count(),
            ("open ticket", "open tickets"),
            "support_tickets",
            UNFINISHED,
        ),
        (
            DemoRequest.objects.filter(status=DemoRequestStatus.NEW).count(),
            ("new enquiry", "new enquiries"),
            "enquiry_list",
            DemoRequestStatus.NEW,
        ),
    ]
    return [
        {
            "count": count,
            "label": labels[count != 1],
            "url": f"{reverse(f'platform_console:{page}')}?status={status}",
        }
        for count, labels, page, status in counts
        if count
    ]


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
        "needs_attention": _needs_attention(),
        "active_tenant_count": Tenant.objects.filter(is_active=True).count(),
        "inactive_tenant_count": Tenant.objects.filter(is_active=False).count(),
        "total_tenant_count": Tenant.objects.count(),
        "unfinished_setup_count": OnboardingSession.objects.exclude(
            status=OnboardingStatus.COMPLETED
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
