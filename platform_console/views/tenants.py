from datetime import timedelta
from urllib.parse import urlsplit

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from platform_console.decorators import (
    is_platform_owner,
    platform_owner_write_required,
    platform_required,
)
from platform_console.forms.billing import (
    CapacityExceptionForm,
    ProfessionalServiceForm,
    SMSWalletTopUpForm,
)
from platform_console.forms.tenants import (
    TenantDomainForm,
    TenantFeatureForm,
)
from tenancy.models import (
    Domain,
    PlanTier,
    PlatformAuditLog,
    ProfessionalServiceItem,
    Tenant,
    TenantCapacityException,
    TenantSMSWallet,
)
from tenancy.services.administrators import (
    list_administrators_awaiting_sign_in,
    send_administrator_sign_in_link,
)
from tenancy.services.backups import list_tenant_backups
from tenancy.services.domains import add_tenant_domain, set_primary_domain
from tenancy.services.features import (
    SELECTABLE_FEATURES,
    get_feature_entitlements,
    update_feature_entitlements,
)
from tenancy.services.status import set_tenant_status
from tenancy.services.tenants import get_tenant_directory
from tenancy.services.onboarding import tenant_level_labels
from tenancy.services.usage import (
    audit_usage_report,
    collect_tenant_usage,
)


@platform_required
def tenant_list_view(request):
    status = request.GET.get("status", "all")
    if status not in {"all", "active", "inactive"}:
        status = "all"
    plan = request.GET.get("plan") or None
    query = (request.GET.get("q") or "").strip()
    result = get_tenant_directory(
        status=status,
        plan=plan,
        query=query,
    )
    context = {
        "tenants": result["tenants"],
        "active_count": result["active_tenants"],
        "inactive_count": result["inactive_tenants"],
        "total_count": result["total_tenants"],
        "registered_count": Tenant.objects.count(),
        "is_filtered": bool(status != "all" or plan or query),
        "selected_status": status,
        "selected_plan": plan or "",
        "search_query": query,
        "plan_choices": PlanTier.choices,
        "platform_page_heading": "Schools",
        "show_console_shell": True,
    }
    return render(request, "platform_console/tenants/list.html", context)


@platform_required
def tenant_detail_view(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    tab = request.GET.get("tab", "overview")
    if tab not in {"overview", "domains", "plan", "features", "usage", "backups", "audit"}:
        tab = "overview"

    subscription = getattr(tenant, "subscription", None)
    domains = Domain.objects.filter(tenant=tenant).order_by("-is_primary", "domain")
    entitlements = get_feature_entitlements(tenant)

    end_date = timezone.localdate()
    start_date = end_date - timedelta(days=30)
    usage = collect_tenant_usage(
        tenant,
        start_date,
        end_date,
    )

    context = {
        "tenant": tenant,
        "subscription": subscription,
        "domains": domains,
        "entitlements": entitlements,
        "usage": usage,
        "usage_start": start_date,
        "usage_end": end_date,
        "backups": list_tenant_backups(tenant),
        "audit_events": PlatformAuditLog.objects.filter(
            tenant_schema=tenant.schema_name
        )[:50],
        "active_tab": tab,
        "awaiting_administrators": (
            list_administrators_awaiting_sign_in(tenant)
            if tab == "overview" and not usage.get("error")
            else []
        ),
        "school_levels": (
            tenant_level_labels(tenant)
            if tab == "overview" and not usage.get("error")
            else []
        ),
        "can_send_sign_in_link": is_platform_owner(request.user),
        "domain_form": TenantDomainForm(),
        "feature_form": TenantFeatureForm(
            plan_tier=subscription.plan_tier if subscription else "free",
            entitlements=entitlements,
        ),
        "sms_wallet": TenantSMSWallet.objects.filter(tenant=tenant).first(),
        "capacity_exceptions": TenantCapacityException.objects.filter(
            tenant=tenant, revoked_at__isnull=True, ends_at__gte=end_date
        )[:10],
        "professional_services": ProfessionalServiceItem.objects.filter(
            tenant=tenant
        )[:15],
        "sms_topup_form": SMSWalletTopUpForm(),
        "capacity_form": CapacityExceptionForm(),
        "service_form": ProfessionalServiceForm(),
        "platform_page_heading": tenant.name,
        "show_console_shell": True,
    }
    return render(request, "platform_console/tenants/detail.html", context)


@require_POST
@platform_owner_write_required
def tenant_add_domain(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = TenantDomainForm(request.POST)
    if not form.is_valid():
        for error in form.errors.values():
            messages.error(request, " ".join(error))
        return redirect(
            f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=domains"
        )
    try:
        add_tenant_domain(
            tenant,
            form.cleaned_data["domain"],
            primary=form.cleaned_data["primary"],
            operator=request.user.get_username(),
        )
        messages.success(request, "Domain added and marked verified.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect(
        f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=domains"
    )


@require_POST
@platform_owner_write_required
def tenant_set_primary(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    try:
        set_primary_domain(
            tenant,
            int(request.POST.get("domain_id", 0)),
            operator=request.user.get_username(),
        )
        messages.success(request, "Primary domain updated.")
    except (ValidationError, ValueError, TypeError) as error:
        messages.error(request, str(error))
    return redirect(
        f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=domains"
    )


@require_POST
@platform_owner_write_required
def tenant_set_status(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    is_active = request.POST.get("is_active") == "true"
    if is_active and request.POST.get("schema_confirmation", "").strip() != tenant.schema_name:
        messages.error(request, "Type the exact schema name to activate this school.")
        return redirect(
            f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=overview"
        )
    try:
        set_tenant_status(
            tenant,
            is_active=is_active,
            operator=request.user.get_username(),
        )
        messages.success(request, "School status updated.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect(
        f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=overview"
    )


@require_POST
@platform_owner_write_required
def tenant_send_sign_in_link(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    # The console and the school hosts share one server, so a non-standard port
    # (local development) applies to the school's address as well.
    port = urlsplit(f"//{request.get_host()}").port
    try:
        administrator = send_administrator_sign_in_link(
            tenant,
            request.POST.get("user_id"),
            operator=request.user.get_username(),
            scheme=request.scheme,
            port=port,
        )
        messages.success(
            request,
            f"Sign-in link sent to {administrator.email}.",
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect(
        f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=overview"
    )


@require_POST
@platform_owner_write_required
def tenant_edit_features(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    entitlements = get_feature_entitlements(tenant)
    form = TenantFeatureForm(
        request.POST,
        plan_tier=(
            entitlements["subscription"].plan_tier
            if entitlements["subscription"]
            else "free"
        ),
        entitlements=entitlements,
    )
    if not form.is_valid():
        for error in form.errors.values():
            messages.error(request, " ".join(error))
        return redirect(
            f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=features"
        )

    selected = set(form.cleaned_data["boolean_features"])
    boolean_values = {
        key: key in selected
        for key in SELECTABLE_FEATURES
    }
    limit_values = {
        key: form.cleaned_data.get(key)
        for key in entitlements["limit_features"]
    }
    try:
        update_feature_entitlements(
            tenant,
            operator=request.user.get_username(),
            boolean_values=boolean_values,
            limit_values=limit_values,
            starts_at=form.cleaned_data.get("starts_at"),
            expires_at=form.cleaned_data.get("expires_at"),
            reset_to_plan=request.POST.get("reset_to_plan") == "true",
        )
        messages.success(request, "Feature entitlements updated.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect(
        f"{reverse('platform_console:tenant_detail', args=[tenant.schema_name])}?tab=features"
    )
