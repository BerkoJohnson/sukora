"""JSON API endpoints for the public-schema Platform Console."""
from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone

from core.api.base import APIError, Forbidden, error, parse_json, success
from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from platform_console.api_auth import platform_api, public_api
from platform_console.decorators import (
    is_platform_operator,
    is_platform_owner,
    is_platform_support,
)
from platform_console.forms.billing import (
    CapacityExceptionForm,
    FXRateForm,
    InvoiceGenerateForm,
    InvoicePaymentForm,
    ProfessionalServiceForm,
    SMSPricingForm,
    SMSWalletTopUpForm,
    SubscriptionPackageConfigForm,
    WhatsAppPlatformConfigForm,
)
from platform_console.forms.support import (
    HelpArticleForm,
    SupportAccessTokenForm,
    SupportTicketForm,
    SupportTicketMessageForm,
    SupportTicketUpdateForm,
)
from platform_console.forms.tenants import (
    TenantDomainForm,
    TenantFeatureForm,
    TenantStatusForm,
)
from tenancy.models import (
    BillingCycle,
    Domain,
    FXRateRecord,
    HelpArticle,
    InvoiceStatus,
    OnboardingSession,
    PlanTier,
    PlatformAPIToken,
    PlatformAuditLog,
    ProfessionalServiceItem,
    SMSPlatformPricing,
    SubscriptionPackageConfig,
    TaxComponent,
    Tenant,
    TenantCapacityException,
    TenantInvoice,
    TenantPayment,
    TenantSMSWallet,
    WhatsAppPlatformConfig,
    WhatsAppUsageCharge,
    SupportTicket,
)
from tenancy.services.audit import record_platform_event
from tenancy.services.capacity import grant_capacity_exception, revoke_capacity_exception
from tenancy.services.domains import add_tenant_domain, set_primary_domain
from tenancy.services.features import (
    get_feature_entitlements,
    update_feature_entitlements,
)
from tenancy.services.invoicing import cancel_invoice, generate_invoice, issue_invoice
from tenancy.services.jobs import PROVISIONING_STEP, queue_onboarding_provision
from tenancy.services.onboarding import missing_setup_fields
from tenancy.services.payments import record_payment
from tenancy.services.sms_billing import top_up as sms_top_up
from tenancy.services.status import set_tenant_status
from tenancy.services.subscriptions import (
    ADD_ON_PRICES_PER_TERM,
    PUBLISHED_PACKAGE_PRICES,
    update_subscription,
)
from tenancy.services.support_access import (
    generate_support_token,
    revoke_support_token,
    support_token_status,
)
from tenancy.services.tenants import get_tenant_directory
from tenancy.services.tickets import (
    add_support_ticket_message,
    create_support_ticket,
    save_help_article,
    update_support_ticket,
)
from tenancy.services.tax import tax_is_enabled


def _payload(request):
    return parse_json(request)


def _form_error(request, form):
    return error(
        request,
        "validation_error",
        "The request could not be processed.",
        status=400,
        fields={
            field: [item["message"] for item in messages]
            for field, messages in form.errors.get_json_data().items()
        },
    )


def _date(value):
    return value.isoformat() if value is not None else None


def _tenant_data(tenant):
    subscription = getattr(tenant, "subscription", None)
    wallet = TenantSMSWallet.objects.filter(tenant=tenant).first()
    return {
        "id": tenant.pk,
        "schema_name": tenant.schema_name,
        "name": tenant.name,
        "is_active": tenant.is_active,
        "created_at": tenant.created_at.isoformat() if tenant.created_at else None,
        "subscription": _subscription_data(subscription) if subscription else None,
        "sms_wallet": _wallet_data(wallet) if wallet else None,
    }


def _subscription_data(subscription):
    return {
        "plan_tier": subscription.plan_tier,
        "billing_cycle": subscription.billing_cycle,
        "currency": subscription.currency,
        "lifecycle_status": subscription.lifecycle_status,
        "subscription_start": _date(subscription.subscription_start),
        "subscription_end": _date(subscription.subscription_end),
        "next_renewal_date": _date(subscription.next_renewal_date),
        "features": subscription.features or {},
        "extra_student_blocks": subscription.extra_student_blocks,
        "priority_support_enabled": subscription.priority_support_enabled,
        "custom_base_price": (
            str(subscription.custom_base_price)
            if subscription.custom_base_price is not None
            else None
        ),
    }


def _wallet_data(wallet):
    return {
        "balance_segments": wallet.balance_segments,
        "balance_amount": str(wallet.balance_amount),
        "currency": wallet.currency,
        "updated_at": wallet.updated_at.isoformat(),
    }


def _invoice_data(invoice, *, details=False):
    data = {
        "id": invoice.pk,
        "invoice_number": invoice.invoice_number,
        "tenant": {
            "schema_name": invoice.tenant.schema_name,
            "name": invoice.tenant.name,
        },
        "status": invoice.status,
        "billing_period_start": _date(invoice.billing_period_start),
        "billing_period_end": _date(invoice.billing_period_end),
        "due_date": _date(invoice.due_date),
        "subtotal": str(invoice.subtotal),
        "tax_amount": str(invoice.tax_amount),
        "total_amount": str(invoice.total_amount),
        "amount_paid": str(invoice.amount_paid),
        "balance_due": str(invoice.balance_due),
        "currency": invoice.currency,
        "created_at": invoice.created_at.isoformat(),
    }
    if details:
        data["line_items"] = [
            {
                "id": item.pk,
                "description": item.description,
                "quantity": str(item.quantity),
                "unit_price": str(item.unit_price),
                "line_total": str(item.line_total),
                "category": item.category,
                "metadata": item.metadata or {},
            }
            for item in invoice.line_items.all()
        ]
        data["payments"] = [
            {
                "id": payment.pk,
                "amount": str(payment.amount),
                "currency": payment.currency,
                "method": payment.method,
                "status": payment.status,
                "reference": payment.reference,
                "is_refund": payment.is_refund,
                "recorded_at": payment.recorded_at.isoformat(),
            }
            for payment in invoice.payments.all()
        ]
    return data


def _ticket_data(ticket, *, include_messages=False, include_internal=True):
    data = {
        "id": ticket.pk,
        "tenant": {
            "id": ticket.tenant_id,
            "schema_name": ticket.tenant.schema_name,
            "name": ticket.tenant.name,
        },
        "subject": ticket.subject,
        "category": ticket.category,
        "priority": ticket.priority,
        "status": ticket.status,
        "requester_name": ticket.requester_name,
        "requester_email": ticket.requester_email,
        "requester_phone": ticket.requester_phone,
        "requester_username": ticket.requester_username,
        "assigned_to": ticket.assigned_to.get_username() if ticket.assigned_to else None,
        "first_response_at": (
            ticket.first_response_at.isoformat() if ticket.first_response_at else None
        ),
        "resolved_at": ticket.resolved_at.isoformat() if ticket.resolved_at else None,
        "closed_at": ticket.closed_at.isoformat() if ticket.closed_at else None,
        "created_at": ticket.created_at.isoformat(),
        "updated_at": ticket.updated_at.isoformat(),
    }
    if include_messages:
        messages = ticket.messages.select_related("author").all()
        if not include_internal:
            messages = messages.filter(is_internal=False)
        data["messages"] = [
            {
                "id": message.pk,
                "author": (
                    message.author.get_username()
                    if message.author
                    else message.author_username
                ),
                "body": message.body,
                "is_internal": message.is_internal,
                "created_at": message.created_at.isoformat(),
            }
            for message in messages
        ]
    return data


def _article_data(article):
    return {
        "id": article.pk,
        "title": article.title,
        "slug": article.slug,
        "category": article.category,
        "summary": article.summary,
        "body": article.body,
        "is_published": article.is_published,
        "author": article.author.get_username() if article.author else None,
        "published_at": article.published_at.isoformat() if article.published_at else None,
        "created_at": article.created_at.isoformat(),
        "updated_at": article.updated_at.isoformat(),
    }


def _require_support_write(request):
    if not is_platform_support(request.platform_api_user):
        raise Forbidden("Platform support access is required.", code="role_forbidden")


@public_api(("POST",))
def token_create(request):
    payload = _payload(request)
    username = str(payload.get("username") or "").strip()
    password = payload.get("password") or ""
    if not username or not password:
        return error(
            request,
            "validation_error",
            "Username and password are required.",
            status=400,
            fields={"username": ["This field is required."], "password": ["This field is required."]},
        )
    try:
        limited = is_rate_limited(
            "platform-login",
            f"{client_ip(request)}:{username.lower()}",
            getattr(settings, "LOGIN_RATE_LIMIT", 10),
            getattr(settings, "LOGIN_RATE_WINDOW", 300),
        )
    except RateLimitUnavailable:
        return error(
            request,
            "rate_limit_unavailable",
            "Login is temporarily unavailable. Please try again.",
            status=503,
        )
    if limited:
        return error(
            request,
            "rate_limited",
            "Too many login attempts. Please try again later.",
            status=429,
        )
    user = authenticate(request, username=username, password=password)
    if user is None or not is_platform_operator(user):
        raise APIError(
            "authentication_required",
            "Invalid platform operator credentials.",
            status=401,
            headers={"WWW-Authenticate": 'Bearer realm="platform-api"'},
        )
    token, raw_token = PlatformAPIToken.issue(
        user,
        name=str(payload.get("name") or "")[:100],
    )
    return success(
        request,
        {
            "access_token": raw_token,
            "token_type": "Bearer",
            "expires_at": token.expires_at.isoformat(),
            "user": {
                "id": user.pk,
                "username": user.get_username(),
            },
        },
        status=201,
    )


@platform_api(("POST",))
def token_revoke(request):
    token = request.platform_api_token
    token.revoked_at = timezone.now()
    token.save(update_fields=["revoked_at"])
    return success(request, {"revoked": True})


@platform_api(("GET",))
def tenant_list(request):
    status_filter = request.GET.get("status", "all")
    if status_filter not in {"all", "active", "inactive"}:
        status_filter = "all"
    plan = request.GET.get("plan") or None
    if plan and plan not in PlanTier.values:
        raise APIError("invalid_plan", "plan must be a supported plan tier.")
    result = get_tenant_directory(
        status=status_filter,
        plan=plan,
        query=(request.GET.get("q") or "").strip(),
    )
    return success(
        request,
        {
            "tenants": [
                {
                    "schema_name": row["schema_name"],
                    "name": row["name"],
                    "primary_domain": row["primary_domain"],
                    "plan_tier": row["plan_tier"],
                    "is_active": row["is_active"],
                    "enrolled_students": row["enrolled_students"],
                    "created_at": row["created_at"],
                }
                for row in result["tenants"]
            ],
            "total_count": result["total_tenants"],
            "active_count": result["active_tenants"],
            "inactive_count": result["inactive_tenants"],
        },
    )


@platform_api(("GET",))
def tenant_detail(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    entitlements = get_feature_entitlements(tenant)
    subscription = entitlements["subscription"]
    domains = Domain.objects.filter(tenant=tenant).order_by("-is_primary", "domain")
    wallet = TenantSMSWallet.objects.filter(tenant=tenant).first()
    exceptions = TenantCapacityException.objects.filter(
        tenant=tenant, revoked_at__isnull=True
    )
    services = ProfessionalServiceItem.objects.filter(tenant=tenant)[:50]
    audit = PlatformAuditLog.objects.filter(tenant_schema=tenant.schema_name)[:50]
    return success(
        request,
        {
            "tenant": _tenant_data(tenant),
            "domains": [
                {
                    "id": domain.pk,
                    "domain": domain.domain,
                    "folder": domain.folder,
                    "is_primary": domain.is_primary,
                    "is_verified": domain.is_verified,
                    "verified_at": (
                        domain.verified_at.isoformat() if domain.verified_at else None
                    ),
                }
                for domain in domains
            ],
            "entitlements": {
                "plan_tier": entitlements["plan_tier"],
                "boolean_features": entitlements["boolean_features"],
                "limit_features": entitlements["limit_features"],
            },
            "subscription": _subscription_data(subscription) if subscription else None,
            "sms_wallet": _wallet_data(wallet) if wallet else None,
            "capacity_exceptions": [
                {
                    "id": row.pk,
                    "dimension": row.dimension,
                    "extra_allowance": row.extra_allowance,
                    "starts_at": _date(row.starts_at),
                    "ends_at": _date(row.ends_at),
                    "reason": row.reason,
                    "approved_by": row.approved_by,
                }
                for row in exceptions
            ],
            "professional_services": [
                {
                    "id": row.pk,
                    "service_type": row.service_type,
                    "description": row.description,
                    "quantity": str(row.quantity),
                    "unit_price": str(row.unit_price),
                    "total_amount": str(row.total_amount),
                    "status": row.status,
                }
                for row in services
            ],
            "audit_events": [
                {
                    "id": row.pk,
                    "action": row.action,
                    "detail": row.detail,
                    "operator": row.operator,
                    "timestamp": row.timestamp.isoformat(),
                    "metadata": row.metadata or {},
                }
                for row in audit
            ],
        },
    )


@platform_api(("POST",), permission="owner")
def tenant_domain_add(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    payload = _payload(request)
    form = TenantDomainForm(payload)
    if not form.is_valid():
        return _form_error(request, form)
    domain = add_tenant_domain(
        tenant,
        form.cleaned_data["domain"],
        primary=form.cleaned_data["primary"],
        operator=request.platform_api_user.get_username(),
    )
    return success(
        request,
        {
            "id": domain.pk,
            "domain": domain.domain,
            "is_primary": domain.is_primary,
            "is_verified": domain.is_verified,
        },
        status=201,
    )


@platform_api(("POST",), permission="owner")
def tenant_domain_primary(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    payload = _payload(request)
    try:
        domain_id = int(payload.get("domain_id"))
    except (TypeError, ValueError):
        raise APIError("validation_error", "domain_id must be an integer.")
    domain = set_primary_domain(
        tenant,
        domain_id,
        operator=request.platform_api_user.get_username(),
    )
    return success(
        request,
        {"id": domain.pk, "domain": domain.domain, "is_primary": domain.is_primary},
    )


@platform_api(("PATCH", "POST"), permission="owner")
def tenant_status(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    payload = _payload(request)
    if "is_active" not in payload:
        raise APIError("validation_error", "is_active is required.")
    form = TenantStatusForm(payload)
    if not form.is_valid():
        return _form_error(request, form)
    is_active = form.cleaned_data["is_active"]
    if is_active and form.cleaned_data.get("schema_confirmation", "").strip() != tenant.schema_name:
        return error(
            request,
            "validation_error",
            "Type the exact schema name to activate this school.",
            status=400,
            fields={"schema_confirmation": ["Must exactly match the school schema name."]},
        )
    tenant = set_tenant_status(
        tenant,
        is_active=is_active,
        operator=request.platform_api_user.get_username(),
    )
    return success(request, {"schema_name": tenant.schema_name, "is_active": tenant.is_active})


@platform_api(("PUT", "PATCH", "POST"), permission="owner")
def tenant_features(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    entitlements = get_feature_entitlements(tenant)
    payload = _payload(request)
    form = TenantFeatureForm(
        payload,
        plan_tier=entitlements["plan_tier"],
        entitlements=entitlements,
        accept_old_names=True,
    )
    if not form.is_valid():
        return _form_error(request, form)
    selected = set(form.cleaned_data["boolean_features"])
    boolean_values = (
        {key: key in selected for key in entitlements["boolean_features"]}
        if "boolean_features" in payload
        else {}
    )
    limit_values = {
        key: form.cleaned_data.get(key)
        for key in entitlements["limit_features"]
        if key in payload
    }
    subscription = update_feature_entitlements(
        tenant,
        operator=request.platform_api_user.get_username(),
        boolean_values=boolean_values,
        limit_values=limit_values,
        starts_at=form.cleaned_data.get("starts_at"),
        expires_at=form.cleaned_data.get("expires_at"),
        reset_to_plan=payload.get("reset_to_plan") is True,
    )
    return success(
        request,
        {
            "schema_name": tenant.schema_name,
            "features": subscription.features or {},
        },
    )


@platform_api(("GET",))
def onboarding_pipeline(request):
    sessions = OnboardingSession.objects.select_related("tenant", "job")[:100]
    return success(
        request,
        {
            "sessions": [
                {
                    "id": session.pk,
                    "school_name": (session.step_data or {}).get("school_name", ""),
                    "schema_name": (session.step_data or {}).get("schema_name", ""),
                    "tenant_schema": session.tenant.schema_name if session.tenant else None,
                    "current_step": session.current_step,
                    "completed_step": session.completed_step,
                    "enabled_levels": (session.step_data or {}).get("enabled_levels") or [],
                    "status": session.status,
                    "job_id": session.job_id,
                    "updated_at": session.updated_at.isoformat(),
                }
                for session in sessions
            ]
        },
    )


@platform_api(("POST",), permission="owner")
def onboarding_start(request, session_id):
    session = get_object_or_404(OnboardingSession, pk=session_id)
    if session.completed_step < 4:
        raise APIError("onboarding_incomplete", "Complete steps 1-4 before queuing provisioning.")
    missing = missing_setup_fields(session)
    if missing and session.completed_step < PROVISIONING_STEP:
        raise APIError(
            "onboarding_incomplete",
            "Missing required setup fields: " + ", ".join(missing),
        )
    try:
        session = queue_onboarding_provision(
            session, operator=request.platform_api_user.get_username()
        )
    except ValueError as exc:
        raise APIError("conflict", str(exc), status=409) from exc
    job = session.job
    return success(request, {"session_id": session.pk, "job_id": job.pk, "status": job.status}, status=202)


@platform_api(("GET",))
def onboarding_progress(request, session_id):
    session = get_object_or_404(
        OnboardingSession.objects.select_related("job", "tenant"),
        pk=session_id,
    )
    job = session.job
    return success(
        request,
        {
            "session_id": session.pk,
            "status": session.status,
            "current_step": session.current_step,
            "completed_step": session.completed_step,
            "job": (
                {
                    "id": job.pk,
                    "kind": job.kind,
                    "status": job.status,
                    "progress": job.progress,
                    "tenant_schema": job.tenant_schema,
                    "started_at": job.started_at.isoformat() if job.started_at else None,
                    "finished_at": job.finished_at.isoformat() if job.finished_at else None,
                    "updated_at": job.updated_at.isoformat(),
                }
                if job
                else None
            ),
        },
    )


@platform_api(("GET",))
def billing_invoices(request):
    invoices = TenantInvoice.objects.select_related("tenant").all()
    status_filter = request.GET.get("status", "all")
    if status_filter in InvoiceStatus.values:
        invoices = invoices.filter(status=status_filter)
    return success(
        request,
        {"invoices": [_invoice_data(invoice) for invoice in invoices[:200]]},
    )


@platform_api(("GET",))
def billing_invoice_detail(request, invoice_number):
    invoice = get_object_or_404(
        TenantInvoice.objects.select_related("tenant").prefetch_related(
            "line_items", "payments"
        ),
        invoice_number=invoice_number,
    )
    return success(request, _invoice_data(invoice, details=True))


@platform_api(("GET",), permission="owner")
def billing_rates(request):
    sms = SMSPlatformPricing.get_active()
    whatsapp = WhatsAppPlatformConfig.get_active()
    fx = FXRateRecord.objects.first()
    packages = SubscriptionPackageConfig.objects.filter(
        plan_tier__in=[
            PlanTier.STARTER,
            PlanTier.GROWTH,
            PlanTier.STANDARD,
            PlanTier.PREMIUM,
            PlanTier.ENTERPRISE,
        ]
    ).order_by(F("base_student_capacity").asc(nulls_last=True), "id")
    tenants = Tenant.objects.select_related("subscription").order_by("name")
    return success(
        request,
        {
            "packages": [
                {
                    "plan_tier": package.plan_tier,
                    "name": package.name,
                    "base_student_capacity": package.base_student_capacity,
                    "base_staff_capacity": package.base_staff_capacity,
                    "monthly_price": str(package.monthly_price) if package.monthly_price is not None else None,
                    "termly_price": str(package.termly_price) if package.termly_price is not None else None,
                    "annual_price": str(package.annual_price) if package.annual_price is not None else None,
                    "is_active": package.is_active,
                }
                for package in packages
            ],
            "sms_pricing": {
                "provider_name": sms.provider_name,
                "provider_unit_cost": str(sms.provider_unit_cost),
                "markup_percent": str(sms.markup_percent),
                "selling_price_per_segment": str(sms.selling_price_per_segment),
                "charge_on_provider_billed_failure": sms.charge_on_provider_billed_failure,
            },
            "whatsapp_config": {
                "markup_percent": str(whatsapp.markup_percent),
                "provider_rate_currency": whatsapp.provider_rate_currency,
                "marketing_rate": str(whatsapp.marketing_rate),
                "utility_rate": str(whatsapp.utility_rate),
                "authentication_rate": str(whatsapp.authentication_rate),
                "service_rate": str(whatsapp.service_rate),
            },
            "latest_fx_rate": (
                {
                    "currency": fx.currency,
                    "ghs_per_unit": str(fx.ghs_per_unit),
                    "effective_at": fx.effective_at.isoformat(),
                    "source": fx.source,
                }
                if fx
                else None
            ),
            "tenants": [
                {
                    "schema_name": tenant.schema_name,
                    "name": tenant.name,
                    "plan_tier": (
                        tenant.subscription.plan_tier
                        if hasattr(tenant, "subscription")
                        else PlanTier.FREE
                    ),
                    "billing_cycle": (
                        tenant.subscription.billing_cycle
                        if hasattr(tenant, "subscription")
                        else BillingCycle.TERMLY
                    ),
                }
                for tenant in tenants
            ],
            "published_prices": {
                str(key): {str(cycle): str(value) for cycle, value in prices.items()}
                for key, prices in PUBLISHED_PACKAGE_PRICES.items()
            },
            "addon_prices_per_term": {
                str(key): str(value) for key, value in ADD_ON_PRICES_PER_TERM.items()
            },
            "whatsapp_pending_count": WhatsAppUsageCharge.objects.filter(
                status="pending_pricing"
            ).count(),
            "taxable_enabled": tax_is_enabled(),
            "tax_components": [
                {
                    "code": component.code,
                    "name": component.name,
                    "rate_percent": str(component.rate_percent),
                    "is_active": component.is_active,
                }
                for component in TaxComponent.objects.all()
            ],
        },
    )


@platform_api(("PATCH", "PUT", "POST"), permission="owner")
def billing_package_update(request, plan_tier):
    package = get_object_or_404(SubscriptionPackageConfig, plan_tier=plan_tier)
    form = SubscriptionPackageConfigForm(_payload(request), instance=package)
    if not form.is_valid():
        return _form_error(request, form)
    old_values = {field: getattr(package, field) for field in form.Meta.fields}
    with transaction.atomic():
        package = form.save()
        changes = {
            field: {
                "old": str(old_values[field]),
                "new": str(getattr(package, field)),
            }
            for field in form.Meta.fields
            if old_values[field] != getattr(package, field)
        }
        record_platform_event(
            action="package_catalog_update",
            tenant_schema="all",
            detail=f"Updated the {package.name} package catalog.",
            operator=request.platform_api_user.get_username(),
            metadata={"plan_tier": package.plan_tier, "changes": changes},
        )
    return success(request, {"plan_tier": package.plan_tier, "changes": changes})


@platform_api(("PATCH", "PUT", "POST"), permission="owner")
def billing_subscription_update(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    payload = _payload(request)
    plan_tier = payload.get("plan_tier")
    billing_cycle = payload.get("billing_cycle") or None
    if plan_tier not in PlanTier.values:
        raise APIError("validation_error", "Select a valid subscription plan.")
    if billing_cycle is not None and billing_cycle not in BillingCycle.values:
        raise APIError("validation_error", "Select a valid billing cycle.")
    subscription = update_subscription(
        tenant,
        operator=request.platform_api_user.get_username(),
        plan_tier=plan_tier,
        billing_cycle=billing_cycle,
    )
    return success(request, _subscription_data(subscription))


@platform_api(("POST",), permission="owner")
def billing_sms_pricing_update(request):
    form = SMSPricingForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    operator = request.platform_api_user.get_username()
    with transaction.atomic():
        SMSPlatformPricing.objects.filter(is_active=True).update(is_active=False)
        pricing = SMSPlatformPricing.objects.create(
            provider_name="smsonlinegh",
            provider_unit_cost=form.cleaned_data["provider_unit_cost"],
            markup_percent=form.cleaned_data["markup_percent"],
            selling_price_per_segment=form.cleaned_data["selling_price_per_segment"],
            charge_on_provider_billed_failure=bool(
                form.cleaned_data.get("charge_on_provider_billed_failure")
            ),
            is_active=True,
            updated_by=operator,
        )
    record_platform_event(
        action="sms_pricing_update",
        tenant_schema="all",
        detail=(
            f"Updated SMS pricing to GH₵{pricing.selling_price_per_segment}/segment "
            f"(provider cost {pricing.provider_unit_cost}, markup {pricing.markup_percent}%)."
        ),
        operator=operator,
    )
    return success(
        request,
        {
            "provider_unit_cost": str(pricing.provider_unit_cost),
            "markup_percent": str(pricing.markup_percent),
            "selling_price_per_segment": str(pricing.selling_price_per_segment),
        },
        status=201,
    )


@platform_api(("POST",), permission="owner")
def billing_fx_rate_record(request):
    form = FXRateForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    operator = request.platform_api_user.get_username()
    currency = form.cleaned_data["currency"].strip().upper()
    fx = FXRateRecord.objects.create(
        currency=currency,
        ghs_per_unit=form.cleaned_data["ghs_per_unit"],
        effective_at=timezone.now(),
        source=form.cleaned_data["source"],
        recorded_by=operator,
    )
    record_platform_event(
        action="fx_rate_record",
        tenant_schema="all",
        detail=f"Recorded FX rate 1 {currency} = GHS {fx.ghs_per_unit} ({fx.source}).",
        operator=operator,
    )
    return success(
        request,
        {
            "currency": fx.currency,
            "ghs_per_unit": str(fx.ghs_per_unit),
            "effective_at": fx.effective_at.isoformat(),
            "source": fx.source,
        },
        status=201,
    )


@platform_api(("POST",), permission="owner")
def billing_whatsapp_config_update(request):
    form = WhatsAppPlatformConfigForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    operator = request.platform_api_user.get_username()
    with transaction.atomic():
        WhatsAppPlatformConfig.objects.filter(is_active=True).update(is_active=False)
        config = WhatsAppPlatformConfig.objects.create(
            markup_percent=form.cleaned_data["markup_percent"],
            provider_rate_currency=form.cleaned_data["provider_rate_currency"],
            marketing_rate=form.cleaned_data["marketing_rate"],
            utility_rate=form.cleaned_data["utility_rate"],
            authentication_rate=form.cleaned_data["authentication_rate"],
            service_rate=form.cleaned_data["service_rate"],
            is_active=True,
            updated_by=operator,
        )
    record_platform_event(
        action="whatsapp_config_update",
        tenant_schema="all",
        detail=(
            f"Updated WhatsApp rates ({config.provider_rate_currency}, "
            f"markup {config.markup_percent}%)."
        ),
        operator=operator,
    )
    return success(
        request,
        {
            "markup_percent": str(config.markup_percent),
            "provider_rate_currency": config.provider_rate_currency,
            "marketing_rate": str(config.marketing_rate),
            "utility_rate": str(config.utility_rate),
            "authentication_rate": str(config.authentication_rate),
            "service_rate": str(config.service_rate),
        },
        status=201,
    )


@platform_api(("POST",), permission="owner")
def billing_whatsapp_reconcile(request):
    from tenancy.services.whatsapp_billing import reconcile_pending_whatsapp_charges

    result = reconcile_pending_whatsapp_charges()
    count = result.get("reconciled", 0) if isinstance(result, dict) else int(result or 0)
    operator = request.platform_api_user.get_username()
    record_platform_event(
        action="whatsapp_reconcile_pending",
        tenant_schema="all",
        detail=f"Reconciled {count} pending WhatsApp charge(s).",
        operator=operator,
    )
    return success(request, {"reconciled": count})


@platform_api(("POST",), permission="billing")
def billing_invoice_generate(request):
    payload = _payload(request)
    form = InvoiceGenerateForm(payload)
    if not form.is_valid():
        return _form_error(request, form)
    tenant = get_object_or_404(Tenant, pk=payload.get("tenant"))
    invoice = generate_invoice(
        tenant,
        start_date=form.cleaned_data["billing_start"],
        end_date=form.cleaned_data["billing_end"],
        due_date=form.cleaned_data["due_date"],
        operator=request.platform_api_user.get_username(),
    )
    return success(request, _invoice_data(invoice), status=201)


@platform_api(("POST",), permission="billing")
def billing_invoice_issue(request, invoice_number):
    invoice = get_object_or_404(TenantInvoice, invoice_number=invoice_number)
    issue_invoice(invoice, operator=request.platform_api_user.get_username())
    invoice.refresh_from_db()
    return success(request, _invoice_data(invoice))


@platform_api(("POST",), permission="billing")
def billing_invoice_paid(request, invoice_number):
    invoice = get_object_or_404(TenantInvoice, invoice_number=invoice_number)
    form = InvoicePaymentForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    is_refund = bool(form.cleaned_data.get("is_refund"))
    if is_refund and not is_platform_owner(request.platform_api_user):
        raise Forbidden(
            "Only a platform owner can record a refund.", code="role_forbidden"
        )
    payment = record_payment(
        invoice,
        amount=form.cleaned_data.get("amount") or invoice.balance_due,
        reference=form.cleaned_data["payment_ref"],
        method=form.cleaned_data.get("method") or TenantPayment.Method.MANUAL,
        recorded_by=request.platform_api_user.get_username(),
        is_refund=is_refund,
        notes=form.cleaned_data.get("notes") or "",
    )
    invoice.refresh_from_db()
    return success(
        request,
        {**_invoice_data(invoice), "activation_error": payment.activation_error},
    )


@platform_api(("POST",), permission="owner")
def billing_invoice_cancel(request, invoice_number):
    invoice = get_object_or_404(TenantInvoice, invoice_number=invoice_number)
    cancel_invoice(invoice, operator=request.platform_api_user.get_username())
    invoice.refresh_from_db()
    return success(request, _invoice_data(invoice))


@platform_api(("POST",), permission="billing")
def tenant_sms_topup(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = SMSWalletTopUpForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    wallet = sms_top_up(
        tenant,
        segments=form.cleaned_data.get("segments") or 0,
        amount=form.cleaned_data.get("amount"),
        created_by=request.platform_api_user.get_username(),
        reference=form.cleaned_data["reference"],
    )
    return success(request, _wallet_data(wallet))


@platform_api(("POST",), permission="owner")
def tenant_capacity_grant(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = CapacityExceptionForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    exception = grant_capacity_exception(
        tenant,
        dimension=form.cleaned_data["dimension"],
        extra_allowance=form.cleaned_data["extra_allowance"],
        ends_at=form.cleaned_data["ends_at"],
        reason=form.cleaned_data["reason"],
        approved_by=request.platform_api_user.get_username(),
    )
    return success(
        request,
        {
            "id": exception.pk,
            "dimension": exception.dimension,
            "extra_allowance": exception.extra_allowance,
            "starts_at": _date(exception.starts_at),
            "ends_at": _date(exception.ends_at),
            "reason": exception.reason,
        },
        status=201,
    )


@platform_api(("POST",), permission="owner")
def tenant_capacity_revoke(request, schema_name, exception_id):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    exception = revoke_capacity_exception(
        exception_id,
        tenant=tenant,
        operator=request.platform_api_user.get_username(),
    )
    return success(
        request,
        {"id": exception.pk, "revoked_at": exception.revoked_at.isoformat()},
    )


@platform_api(("POST",), permission="owner")
def tenant_professional_service(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = ProfessionalServiceForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    quantity = Decimal(str(form.cleaned_data["quantity"]))
    unit_price = Decimal(str(form.cleaned_data["unit_price"]))
    item = ProfessionalServiceItem.objects.create(
        tenant=tenant,
        service_type=form.cleaned_data["service_type"],
        description=form.cleaned_data["description"],
        quantity=quantity,
        unit_price=unit_price,
        total_amount=(quantity * unit_price).quantize(Decimal("0.01")),
        quote_reference=form.cleaned_data.get("quote_reference") or "",
        status=ProfessionalServiceItem.Status.APPROVED,
        created_by=request.platform_api_user.get_username(),
    )
    record_platform_event(
        action="professional_service_add",
        tenant_schema=tenant.schema_name,
        detail=f"Added {item.get_service_type_display()}: GHS {item.total_amount}.",
        operator=request.platform_api_user.get_username(),
    )
    return success(
        request,
        {
            "id": item.pk,
            "service_type": item.service_type,
            "description": item.description,
            "quantity": str(item.quantity),
            "unit_price": str(item.unit_price),
            "total_amount": str(item.total_amount),
            "status": item.status,
        },
        status=201,
    )


@platform_api(("GET", "POST"))
def support_tickets(request):
    if request.method == "GET":
        status_filter = request.GET.get("status", "all")
        tickets = SupportTicket.objects.select_related("tenant", "assigned_to")
        if status_filter in SupportTicket.Status.values:
            tickets = tickets.filter(status=status_filter)
        return success(request, {"tickets": [_ticket_data(ticket) for ticket in tickets[:200]]})
    _require_support_write(request)
    form = SupportTicketForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    ticket = create_support_ticket(
        form.cleaned_data["tenant"],
        subject=form.cleaned_data["subject"],
        category=form.cleaned_data["category"],
        priority=form.cleaned_data["priority"],
        requester_name=form.cleaned_data["requester_name"],
        requester_email=form.cleaned_data["requester_email"],
        requester_phone=form.cleaned_data["requester_phone"],
        operator=request.platform_api_user.get_username(),
    )
    return success(request, _ticket_data(ticket), status=201)


@platform_api(("GET", "PATCH", "POST"))
def support_ticket_detail(request, ticket_id):
    ticket = get_object_or_404(
        SupportTicket.objects.select_related("tenant", "assigned_to"),
        pk=ticket_id,
    )
    if request.method == "GET":
        return success(
            request,
            _ticket_data(
                ticket,
                include_messages=True,
                include_internal=is_platform_support(request.platform_api_user),
            ),
        )
    _require_support_write(request)
    payload = _payload(request)
    action = payload.get("action")
    if action == "message":
        form = SupportTicketMessageForm(payload)
        if not form.is_valid():
            return _form_error(request, form)
        message = add_support_ticket_message(
            ticket,
            body=form.cleaned_data["body"],
            author=request.platform_api_user,
            is_internal=form.cleaned_data["is_internal"],
            operator=request.platform_api_user.get_username(),
        )
        return success(
            request,
            {
                "id": message.pk,
                "ticket_id": ticket.pk,
                "body": message.body,
                "is_internal": message.is_internal,
                "created_at": message.created_at.isoformat(),
            },
            status=201,
        )
    if action == "update":
        form = SupportTicketUpdateForm(payload)
        if not form.is_valid():
            return _form_error(request, form)
        ticket = update_support_ticket(
            ticket,
            status=form.cleaned_data["status"],
            priority=form.cleaned_data["priority"],
            assigned_to=form.cleaned_data["assigned_to"],
            operator=request.platform_api_user.get_username(),
        )
        return success(request, _ticket_data(ticket))
    raise APIError("validation_error", "action must be 'message' or 'update'.")


@platform_api(("GET", "POST"))
def support_access(request):
    if request.method == "GET":
        statuses = []
        for tenant in Tenant.objects.order_by("name"):
            result = support_token_status(tenant)
            statuses.append(
                {
                    "tenant": tenant.schema_name,
                    "is_token_active": result["is_token_active"],
                    "expires_at": (
                        result["expires_at"].isoformat() if result["expires_at"] else None
                    ),
                    "granted_by": result["granted_by"],
                    "audit_logs": [
                        {
                            "action": row.action,
                            "detail": row.detail,
                            "timestamp": row.timestamp.isoformat(),
                        }
                        for row in result["audit_logs"]
                    ],
                }
            )
        return success(request, {"tenants": statuses})
    _require_support_write(request)
    payload = _payload(request)
    action = payload.get("action")
    if action == "generate":
        form = SupportAccessTokenForm(payload)
        if not form.is_valid():
            return _form_error(request, form)
        token = generate_support_token(
            form.cleaned_data["tenant"],
            ttl_hours=form.cleaned_data["ttl_hours"],
            reason=form.cleaned_data["reason"],
            operator=request.platform_api_user.get_username(),
        )
        token["expires_at"] = token["expires_at"].isoformat()
        return success(request, token, status=201)
    if action == "revoke":
        tenant = get_object_or_404(Tenant, pk=payload.get("tenant"))
        reason = str(payload.get("reason") or "").strip()
        revoke_support_token(
            tenant,
            reason=reason,
            operator=request.platform_api_user.get_username(),
        )
        return success(request, {"tenant": tenant.schema_name, "revoked": True})
    raise APIError("validation_error", "action must be 'generate' or 'revoke'.")


@platform_api(("GET", "POST"))
def support_articles(request):
    if request.method == "GET":
        return success(
            request,
            {"articles": [_article_data(article) for article in HelpArticle.objects.all()]},
        )
    _require_support_write(request)
    form = HelpArticleForm(_payload(request))
    if not form.is_valid():
        return _form_error(request, form)
    article = save_help_article(
        None,
        title=form.cleaned_data["title"],
        slug=form.cleaned_data["slug"],
        category=form.cleaned_data["category"],
        summary=form.cleaned_data["summary"],
        body=form.cleaned_data["body"],
        is_published=form.cleaned_data["is_published"],
        author=request.platform_api_user,
        operator=request.platform_api_user.get_username(),
    )
    return success(request, _article_data(article), status=201)


@platform_api(("GET", "PATCH", "PUT", "POST"))
def support_article_detail(request, article_id):
    article = get_object_or_404(HelpArticle, pk=article_id)
    if request.method == "GET":
        return success(request, _article_data(article))
    _require_support_write(request)
    form = HelpArticleForm(_payload(request), instance=article)
    if not form.is_valid():
        return _form_error(request, form)
    article = save_help_article(
        article,
        title=form.cleaned_data["title"],
        slug=form.cleaned_data["slug"],
        category=form.cleaned_data["category"],
        summary=form.cleaned_data["summary"],
        body=form.cleaned_data["body"],
        is_published=form.cleaned_data["is_published"],
        author=request.platform_api_user,
        operator=request.platform_api_user.get_username(),
    )
    return success(request, _article_data(article))
