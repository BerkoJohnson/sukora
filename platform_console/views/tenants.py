from datetime import timedelta
from urllib.parse import urlsplit

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from platform_console.decorators import (
    is_platform_owner,
    opens_page,
    platform_owner_write_required,
    platform_required,
)
from platform_console.forms.billing import (
    CapacityExceptionForm,
    ProfessionalServiceForm,
    SMSWalletTopUpForm,
    SubscriptionEditForm,
    SubscriptionStateForm,
)
from platform_console.forms.tenants import (
    LIMIT_LABELS,
    TenantDomainForm,
    TenantFeatureForm,
)
from platform_console.views.activity import (
    action_label,
    filter_query,
    show_first_error,
)
from platform_console.views.jobs import describe_jobs
from tenancy.models import (
    Domain,
    PlanTier,
    PlatformAuditLog,
    PlatformJob,
    PlatformJobStatus,
    ProfessionalServiceItem,
    Tenant,
    TenantCapacityException,
    TenantSMSWallet,
    TenantSubscription,
)
from tenancy.services.administrators import (
    list_administrators_awaiting_sign_in,
    send_administrator_sign_in_link,
)
from tenancy.services.backups import list_tenant_backups
from tenancy.services.domains import (
    add_tenant_domain,
    removal_blocked_reason,
    remove_tenant_domain,
    set_primary_domain,
)
from tenancy.services.features import (
    SELECTABLE_FEATURES,
    get_feature_entitlements,
    update_feature_entitlements,
)
from tenancy.services.jobs import BACKUP_JOB, job_is_stalled, queue_tenant_backup
from tenancy.services.status import set_tenant_status
from tenancy.services.subscriptions import (
    EDITABLE_FIELDS,
    allowed_state_changes,
    change_subscription_state,
    edit_subscription,
)
from tenancy.services.tenants import get_tenant_directory
from tenancy.services.onboarding import tenant_level_labels
from tenancy.services.usage import (
    audit_usage_report,
    collect_tenant_usage,
)


SCHOOLS_PAGE_SIZE = 50
PAID_PLANS = "paid"
TABS = ("overview", "domains", "plan", "features", "usage", "backups", "audit")


@platform_required
def tenant_list_view(request):
    status = request.GET.get("status", "all")
    if status not in {"all", "active", "inactive"}:
        status = "all"
    plan = request.GET.get("plan", "")
    if plan not in {PAID_PLANS, *PlanTier.values}:
        plan = ""
    query = request.GET.get("q", "").strip()[:200]
    result = get_tenant_directory(
        status=status,
        plan=plan if plan != PAID_PLANS else None,
        query=query,
    )
    schools = result["tenants"]
    if plan == PAID_PLANS:
        schools = [row for row in schools if row["plan_tier"] != PlanTier.FREE]
    context = {
        "page": Paginator(schools, SCHOOLS_PAGE_SIZE).get_page(
            request.GET.get("page")
        ),
        "total_count": len(schools),
        "registered_count": Tenant.objects.count(),
        "is_filtered": bool(status != "all" or plan or query),
        "filter_query": filter_query(request),
        "selected_status": status,
        "selected_plan": plan,
        "search_query": query,
        "plan_choices": [(PAID_PLANS, "All paid plans"), *PlanTier.choices],
        "platform_page_heading": "Schools",
        "show_console_shell": True,
    }
    return render(request, "platform_console/tenants/list.html", context)


def tab_url(schema_name, tab):
    return f"{reverse('platform_console:tenant_detail', args=[schema_name])}?tab={tab}"


def _tab_page(tab):
    return lambda schema_name, **_: tab_url(schema_name, tab)


def _subscription_form(tenant, data=None):
    subscription = getattr(tenant, "subscription", None) or TenantSubscription(
        tenant=tenant
    )
    return SubscriptionEditForm(
        data,
        initial={field: getattr(subscription, field) for field in EDITABLE_FIELDS},
    )


@platform_required
def tenant_detail_view(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    tab = request.GET.get("tab", "overview")
    if tab not in TABS:
        tab = "overview"
    return render_tenant(request, tenant, tab)


def _failed_window(name, error, **typed):
    """Open this window again with its message and what was typed in it."""
    return {"name": name, "error": error, "typed": typed}


def render_tenant(request, tenant, tab, *, failed_window=None, **forms):
    """Show one tab. ``forms`` holds a form to show again with its mistakes."""
    subscription = getattr(tenant, "subscription", None)
    domains = list(
        Domain.objects.filter(tenant=tenant)
        .select_related("tenant")
        .order_by("-is_primary", "domain")
    )
    for domain in domains:
        domain.removal_blocked_reason = (
            removal_blocked_reason(domain) if tab == "domains" else ""
        )
    backup_jobs = (
        describe_jobs(
            PlatformJob.objects.filter(
                kind=BACKUP_JOB, tenant_schema=tenant.schema_name
            )[:5]
        )
        if tab == "backups"
        else []
    )
    entitlements = get_feature_entitlements(tenant)
    audit_events = list(
        PlatformAuditLog.objects.filter(tenant_schema=tenant.schema_name)[:50]
        if tab == "audit"
        else []
    )
    for event in audit_events:
        event.action_label = action_label(event.action)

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
        "backup_jobs": backup_jobs,
        "backup_in_progress": any(
            job.status in {PlatformJobStatus.QUEUED, PlatformJobStatus.RUNNING}
            and not job_is_stalled(job)
            for job in backup_jobs
        ),
        "subscription_form": forms.get("subscription_form")
        or _subscription_form(tenant),
        # Also opened by the "Change plan" links on the rate cards.
        "edit_subscription": "subscription_form" in forms
        or request.GET.get("edit") == "1",
        "failed_window": failed_window,
        "state_changes": allowed_state_changes(subscription),
        "restart_end_date": (
            subscription.subscription_end
            if subscription
            and subscription.subscription_end
            and subscription.subscription_end >= end_date
            else None
        ),
        "audit_events": audit_events,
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
        "domain_form": forms.get("domain_form") or TenantDomainForm(auto_id="domain-%s"),
        "feature_form": forms.get("feature_form")
        or TenantFeatureForm(
            plan_tier=subscription.plan_tier if subscription else "free",
            entitlements=entitlements,
        ),
        "feature_list": [
            (name, entitlements["boolean_features"].get(key))
            for key, name in SELECTABLE_FEATURES.items()
        ],
        "limit_list": [
            (LIMIT_LABELS[key][0] if key in LIMIT_LABELS else key, value)
            for key, value in entitlements["limit_features"].items()
        ],
        "sms_wallet": TenantSMSWallet.objects.filter(tenant=tenant).first(),
        "capacity_exceptions": TenantCapacityException.objects.filter(
            tenant=tenant, revoked_at__isnull=True, ends_at__gte=end_date
        )[:10],
        "professional_services": ProfessionalServiceItem.objects.filter(
            tenant=tenant
        )[:15],
        "sms_topup_form": forms.get("sms_topup_form")
        or SMSWalletTopUpForm(auto_id="sms-%s"),
        "capacity_form": forms.get("capacity_form")
        or CapacityExceptionForm(auto_id="places-%s"),
        "service_form": forms.get("service_form")
        or ProfessionalServiceForm(auto_id="service-%s"),
        "platform_page_heading": tenant.name,
        "show_console_shell": True,
    }
    return render(request, "platform_console/tenants/detail.html", context)


@platform_owner_write_required
@opens_page(_tab_page("domains"))
def tenant_add_domain(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = TenantDomainForm(request.POST, auto_id="domain-%s")
    if form.is_valid():
        try:
            add_tenant_domain(
                tenant,
                form.cleaned_data["domain"],
                primary=form.cleaned_data["primary"],
                operator=request.user.get_username(),
            )
        except ValidationError as error:
            form.add_error("domain", error.messages)
        else:
            messages.success(request, f"Added {form.cleaned_data['domain']}.")
            return redirect(tab_url(tenant.schema_name, "domains"))
    return render_tenant(
        request, tenant, "domains", domain_form=show_first_error(form)
    )


@require_POST
@platform_owner_write_required
def tenant_set_primary(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    try:
        domain = set_primary_domain(
            tenant,
            int(request.POST.get("domain_id", 0)),
            operator=request.user.get_username(),
        )
        messages.success(request, f"{domain.domain} is now the main domain.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    except ValueError:
        messages.error(request, "That domain was not found.")
    return redirect(tab_url(tenant.schema_name, "domains"))


@platform_owner_write_required
@opens_page(_tab_page("overview"))
def tenant_set_status(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    is_active = request.POST.get("is_active") == "true"
    typed = request.POST.get("schema_confirmation", "").strip()
    error = ""
    if is_active and typed != tenant.schema_name:
        error = f"Type {tenant.schema_name} exactly as shown."
    else:
        try:
            set_tenant_status(
                tenant,
                is_active=is_active,
                operator=request.user.get_username(),
            )
        except ValidationError as problem:
            error = " ".join(problem.messages)
            tenant.refresh_from_db()
    if error:
        return render_tenant(
            request,
            tenant,
            "overview",
            failed_window=_failed_window("status", error, confirmation=typed),
        )
    messages.success(
        request,
        f"{tenant.name} is now {'active' if is_active else 'inactive'}.",
    )
    return redirect(tab_url(tenant.schema_name, "overview"))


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
    return redirect(tab_url(tenant.schema_name, "overview"))


@platform_owner_write_required
@opens_page(_tab_page("features"))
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
    reset_to_plan = request.POST.get("reset_to_plan") == "true"
    if not form.is_valid():
        return render_tenant(
            request, tenant, "features", feature_form=show_first_error(form)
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
            reset_to_plan=reset_to_plan,
        )
    except ValidationError as error:
        form.add_error(None, error.messages)
        return render_tenant(request, tenant, "features", feature_form=form)
    messages.success(
        request,
        "The features are back to what the plan includes."
        if reset_to_plan
        else "Features and limits saved.",
    )
    return redirect(tab_url(tenant.schema_name, "features"))


@platform_owner_write_required
@opens_page(_tab_page("plan"))
def tenant_edit_subscription(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = _subscription_form(tenant, request.POST)
    if form.is_valid():
        values = dict(form.cleaned_data)
        apply_plan_defaults = values.pop("apply_plan_defaults")
        try:
            changed = edit_subscription(
                tenant,
                operator=request.user.get_username(),
                values=values,
                apply_plan_defaults=apply_plan_defaults,
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request, "Subscription saved." if changed else "Nothing was changed."
            )
            return redirect(tab_url(tenant.schema_name, "plan"))
    # Show the page again with what was typed, not the half-changed record.
    tenant = Tenant.objects.get(pk=tenant.pk)
    return render_tenant(
        request, tenant, "plan", subscription_form=show_first_error(form)
    )


@platform_owner_write_required
@opens_page(_tab_page("plan"))
def tenant_subscription_state(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    change = request.POST.get("change", "")
    form = SubscriptionStateForm(request.POST)
    if form.is_valid():
        try:
            subscription = change_subscription_state(
                tenant,
                change,
                operator=request.user.get_username(),
                **form.cleaned_data,
            )
        except ValueError as problem:
            error = str(problem)
        else:
            messages.success(
                request,
                "The subscription is now "
                f"'{subscription.get_lifecycle_status_display()}'.",
            )
            return redirect(tab_url(tenant.schema_name, "plan"))
    else:
        error = " ".join(text for errors in form.errors.values() for text in errors)
    # Read the school again, as the refused change may be half made here.
    tenant = Tenant.objects.get(pk=tenant.pk)
    if change not in allowed_state_changes(getattr(tenant, "subscription", None)):
        messages.error(request, error)
        return redirect(tab_url(tenant.schema_name, "plan"))
    return render_tenant(
        request,
        tenant,
        "plan",
        failed_window=_failed_window(
            change,
            error,
            reason=request.POST.get("reason", ""),
            end_date=request.POST.get("end_date", ""),
        ),
    )


@platform_owner_write_required
@opens_page(_tab_page("domains"))
def tenant_remove_domain(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    domain_id = request.POST.get("domain_id", "")
    typed = request.POST.get("confirmation", "")
    domain = (
        Domain.objects.filter(tenant=tenant, pk=domain_id).first()
        if domain_id.isdecimal()
        else None
    )
    try:
        name = remove_tenant_domain(
            tenant,
            int(domain_id) if domain_id.isdecimal() else 0,
            confirmation=typed,
            operator=request.user.get_username(),
        )
        messages.success(request, f"Removed {name}.")
    except ValidationError as error:
        text = " ".join(error.messages)
        if domain is not None and not removal_blocked_reason(domain):
            return render_tenant(
                request,
                tenant,
                "domains",
                failed_window=_failed_window(
                    "remove_domain", text, confirmation=typed, domain=domain
                ),
            )
        messages.error(request, text)
    return redirect(tab_url(tenant.schema_name, "domains"))


@require_POST
@platform_owner_write_required
def tenant_backup_now(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    try:
        queue_tenant_backup(tenant, operator=request.user.get_username())
        messages.success(request, "The backup will start within a minute or so.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect(tab_url(tenant.schema_name, "backups"))
