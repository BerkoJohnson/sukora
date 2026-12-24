from decimal import Decimal

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from platform_console.decorators import (
    is_platform_billing,
    is_platform_owner,
    opens_page,
    platform_billing_write_required,
    platform_owner_write_required,
    platform_required,
    refuse_platform_request,
)
from platform_console.forms.billing import (
    CapacityExceptionForm,
    FXRateForm,
    InvoicePaymentForm,
    ProfessionalServiceForm,
    SMSPricingForm,
    SMSWalletTopUpForm,
    SchoolInvoiceForm,
    SubscriptionPackageConfigForm,
    TaxComponentFormSet,
    TaxSettingsForm,
    WhatsAppPlatformConfigForm,
)
from platform_console.views.activity import (
    csv_download,
    date_filter,
    filter_query,
    show_first_error,
)
from platform_console.views.tenants import render_tenant, tab_url
from tenancy.models import (
    FXRateRecord,
    InvoiceStatus,
    PlanTier,
    PlatformAuditLog,
    ProfessionalServiceItem,
    SMSPlatformPricing,
    SubscriptionPackageConfig,
    TaxComponent,
    TaxConfiguration,
    Tenant,
    TenantCapacityException,
    TenantInvoice,
    TenantPayment,
    WhatsAppPlatformConfig,
    WhatsAppUsageCharge,
)
from tenancy.services.audit import record_platform_event
from tenancy.services.capacity import (
    grant_capacity_exception,
    revoke_capacity_exception,
)
from tenancy.services.invoicing import (
    cancel_invoice,
    generate_invoice,
    issue_invoice,
)
from tenancy.services.payments import record_payment
from tenancy.services.sms_billing import top_up as sms_top_up
from tenancy.services.subscriptions import (
    ADD_ON_PRICES_PER_TERM,
    PUBLISHED_PACKAGE_PRICES,
)
from tenancy.services.tax import (
    calculate_tax_breakdown,
    save_tax_settings,
    server_allows_tax,
    tax_is_enabled,
)

INVOICES_PAGE_SIZE = 50
PAYMENTS_PAGE_SIZE = 50
UNPAID = "unpaid"
UNPAID_STATUSES = (InvoiceStatus.ISSUED, InvoiceStatus.OVERDUE)


def _invoices_page(**_):
    return reverse("platform_console:billing")


def _rates_page(**_):
    return reverse("platform_console:billing_rate_cards")


def _invoice_page(invoice_number, **_):
    return reverse("platform_console:billing_invoice_detail", args=[invoice_number])


def _plan_page(schema_name, **_):
    return tab_url(schema_name, "plan")


@platform_required
def billing_invoices(request):
    return _render_invoices(request, SchoolInvoiceForm())


def _render_invoices(request, generate_form):
    status = request.GET.get("status", "")
    if status not in {UNPAID, *InvoiceStatus.values}:
        status = ""
    query = request.GET.get("q", "").strip()[:200]
    invoices = TenantInvoice.objects.select_related("tenant").prefetch_related(
        "payments"
    )
    if status == UNPAID:
        invoices = invoices.filter(status__in=UNPAID_STATUSES)
    elif status:
        invoices = invoices.filter(status=status)
    if query:
        invoices = invoices.filter(
            Q(invoice_number__icontains=query)
            | Q(tenant__name__icontains=query)
            | Q(tenant__schema_name__icontains=query)
        )
    counts = dict(
        TenantInvoice.objects.order_by().values_list("status").annotate(Count("pk"))
    )
    return render(
        request,
        "platform_console/billing/invoices.html",
        {
            "page": Paginator(invoices, INVOICES_PAGE_SIZE).get_page(
                request.GET.get("page")
            ),
            # The page may be shown at the address the new-invoice form uses.
            "list_url": _invoices_page(),
            "query": query,
            "selected_status": status,
            "filter_query": filter_query(request),
            "status_filters": [
                ("", "All", sum(counts.values())),
                (
                    UNPAID,
                    "Not paid",
                    sum(counts.get(value, 0) for value in UNPAID_STATUSES),
                ),
            ]
            + [
                (value, label, counts.get(value, 0))
                for value, label in InvoiceStatus.choices
            ],
            "generate_form": generate_form,
            "platform_page_heading": "Billing",
            "show_console_shell": True,
        },
    )


@platform_required
def billing_payments(request):
    """Payments and refunds across all schools."""
    payments = TenantPayment.objects.select_related("tenant", "invoice")
    selected = {
        name: request.GET.get(name, "").strip()[:200]
        for name in ("school", "method", "kind", "q")
    }
    if selected["school"]:
        payments = payments.filter(tenant__schema_name=selected["school"])
    if selected["method"]:
        payments = payments.filter(method=selected["method"])
    if selected["kind"] in {"payment", "refund"}:
        payments = payments.filter(is_refund=selected["kind"] == "refund")
    if selected["q"]:
        payments = payments.filter(
            Q(reference__icontains=selected["q"])
            | Q(invoice__invoice_number__icontains=selected["q"])
        )
    start, end = date_filter(request, "from"), date_filter(request, "to")
    if start:
        payments = payments.filter(recorded_at__date__gte=start)
    if end:
        payments = payments.filter(recorded_at__date__lte=end)

    if request.GET.get("format") == "csv":
        return csv_download(
            f"payments-{timezone.localdate():%Y-%m-%d}.csv",
            [
                "Date and time",
                "School",
                "Invoice",
                "Type",
                "Method",
                "Reference",
                "Status",
                "Currency",
                "Amount",
                "Recorded by",
                "Notes",
            ],
            (
                [
                    timezone.localtime(payment.recorded_at).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                    payment.tenant.name,
                    payment.invoice.invoice_number if payment.invoice else "",
                    "Refund" if payment.is_refund else "Payment",
                    payment.get_method_display(),
                    payment.reference,
                    payment.get_status_display(),
                    payment.currency,
                    -payment.amount if payment.is_refund else payment.amount,
                    payment.recorded_by,
                    payment.notes,
                ]
                for payment in payments.iterator()
            ),
        )

    # The same statuses that count towards an invoice's paid amount.
    counted = Q(
        status__in=(TenantPayment.Status.VERIFIED, TenantPayment.Status.REFUNDED)
    )
    zero = Decimal("0.00")
    totals = []
    for row in (
        payments.order_by()
        .values("currency")
        .annotate(
            received=Sum("amount", filter=counted & Q(is_refund=False)),
            refunded=Sum("amount", filter=counted & Q(is_refund=True)),
        )
        .order_by("currency")
    ):
        received, refunded = row["received"] or zero, row["refunded"] or zero
        totals.append(
            {
                "currency": row["currency"],
                "received": received,
                "refunded": refunded,
                "net": received - refunded,
            }
        )
    return render(
        request,
        "platform_console/billing/payments.html",
        {
            "page": Paginator(payments, PAYMENTS_PAGE_SIZE).get_page(
                request.GET.get("page")
            ),
            "totals": totals,
            "selected": selected,
            "start": start,
            "end": end,
            "is_filtered": bool(any(selected.values()) or start or end),
            "filter_query": filter_query(request),
            "schools": Tenant.objects.order_by("name").values_list(
                "schema_name", "name"
            ),
            "method_choices": TenantPayment.Method.choices,
            "platform_page_heading": "Payments",
            "show_console_shell": True,
        },
    )


@platform_owner_write_required
def billing_tax(request):
    """Tax switch and rates, with an example invoice before saving."""
    configuration = TaxConfiguration.get_current()
    components = TaxComponent.objects.order_by("display_order", "code")
    if request.method == "POST":
        form = TaxSettingsForm(request.POST)
        formset = TaxComponentFormSet(request.POST, queryset=components)
    else:
        form = TaxSettingsForm(
            initial={
                "is_taxable": configuration.is_taxable,
                "notes": configuration.notes,
                "example_amount": Decimal("1000.00"),
            }
        )
        formset = TaxComponentFormSet(queryset=components)

    example = None
    if request.method != "POST":
        example = _tax_example(list(components), Decimal("1000.00"))
    elif form.is_valid() and formset.is_valid():
        # Only the existing rates: a hand-written request cannot add new ones.
        edited = [item.instance for item in formset.initial_forms]
        if request.POST.get("action") == "save":
            changed = save_tax_settings(
                is_taxable=form.cleaned_data["is_taxable"],
                notes=form.cleaned_data["notes"],
                components=edited,
                operator=request.user.get_username(),
            )
            messages.success(
                request, "Tax settings saved." if changed else "Nothing was changed."
            )
            return redirect("platform_console:billing_tax")
        example = _tax_example(edited, form.cleaned_data["example_amount"])
    return render(
        request,
        "platform_console/billing/tax.html",
        {
            "configuration": configuration,
            "form": form,
            "formset": formset,
            "example": example,
            "is_preview": request.method == "POST" and example is not None,
            "server_allows_tax": server_allows_tax(),
            "tax_enabled": tax_is_enabled(),
            "platform_page_heading": "Tax",
            "show_console_shell": True,
        },
    )


def _tax_example(components, amount):
    result = calculate_tax_breakdown(
        [{"line_total": amount, "category": "base", "is_taxable": True}],
        preview_components=components,
    )
    return {
        "amount": amount,
        "lines": result["breakdown"],
        "tax": result["tax_amount"],
        "total": amount + result["tax_amount"],
    }


@platform_required
def billing_invoice_detail(request, invoice_number):
    return _render_invoice(request, invoice_number)


def _render_invoice(request, invoice_number, payment_form=None):
    invoice = get_object_or_404(
        TenantInvoice.objects.select_related("tenant").prefetch_related(
            "line_items", "payments"
        ),
        invoice_number=invoice_number,
    )
    is_owner = is_platform_owner(request.user)
    # A paid invoice can only be refunded, and refunds stay with owners.
    can_record_payment = (
        is_owner and (invoice.status != InvoiceStatus.CANCELLED or invoice.amount_paid > 0)
    ) or (
        is_platform_billing(request.user)
        and invoice.status not in {InvoiceStatus.CANCELLED, InvoiceStatus.PAID}
    )
    if payment_form is not None and not can_record_payment:
        # The window is gone, so say on the page why nothing was saved.
        for errors in payment_form.errors.values():
            messages.error(request, " ".join(errors))
    return render(
        request,
        "platform_console/billing/invoice_detail.html",
        {
            "invoice": invoice,
            "can_record_payment": can_record_payment,
            "payment_form": payment_form or InvoicePaymentForm(can_refund=is_owner),
            "platform_page_heading": invoice.invoice_number,
            "show_console_shell": True,
        },
    )


@platform_billing_write_required
@opens_page(_invoices_page)
def billing_generate(request):
    form = SchoolInvoiceForm(request.POST)
    if form.is_valid():
        try:
            invoice = generate_invoice(
                form.cleaned_data["tenant"],
                start_date=form.cleaned_data["billing_start"],
                end_date=form.cleaned_data["billing_end"],
                due_date=form.cleaned_data["due_date"],
                operator=request.user.get_username(),
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request, f"Created {invoice.invoice_number}. Issue it when it is ready."
            )
            return redirect(_invoice_page(invoice.invoice_number))
    return _render_invoices(request, show_first_error(form))


@require_POST
@platform_billing_write_required
def billing_issue(request, invoice_number):
    invoice = get_object_or_404(TenantInvoice, invoice_number=invoice_number)
    try:
        issue_invoice(invoice, operator=request.user.get_username())
        messages.success(request, f"Issued {invoice.invoice_number}.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect(
        "platform_console:billing_invoice_detail",
        invoice_number=invoice_number,
    )


@platform_billing_write_required
@opens_page(_invoice_page)
def billing_mark_paid(request, invoice_number):
    invoice = get_object_or_404(TenantInvoice, invoice_number=invoice_number)
    is_owner = is_platform_owner(request.user)
    form = InvoicePaymentForm(request.POST)
    is_valid = form.is_valid()
    is_refund = bool(form.cleaned_data.get("is_refund"))
    if is_refund and not is_owner:
        return refuse_platform_request(
            request, "Only a platform owner can record a refund."
        )
    if is_valid:
        try:
            payment = record_payment(
                invoice,
                amount=form.cleaned_data.get("amount") or invoice.balance_due,
                reference=form.cleaned_data["payment_ref"],
                method=form.cleaned_data.get("method") or "manual",
                recorded_by=request.user.get_username(),
                is_refund=is_refund,
                notes=form.cleaned_data.get("notes") or "",
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            invoice.refresh_from_db()
            messages.success(
                request,
                (
                    f"Recorded {'refund' if is_refund else 'payment'} "
                    f"against {invoice.invoice_number}; "
                    f"{invoice.currency} {invoice.balance_due} remains."
                ),
            )
            if payment.activation_error:
                messages.warning(
                    request,
                    f"{invoice.tenant.name} is still inactive. "
                    f"{payment.activation_error}",
                )
            return redirect(_invoice_page(invoice_number))
    if not is_owner:
        del form.fields["is_refund"]
    return _render_invoice(request, invoice_number, show_first_error(form))


@require_POST
@platform_owner_write_required
def billing_cancel(request, invoice_number):
    invoice = get_object_or_404(TenantInvoice, invoice_number=invoice_number)
    try:
        cancel_invoice(invoice, operator=request.user.get_username())
        messages.success(request, f"Cancelled {invoice.invoice_number}.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect(
        "platform_console:billing_invoice_detail",
        invoice_number=invoice_number,
    )


def _package_form(package, data=None, *, can_edit):
    form = SubscriptionPackageConfigForm(
        data, instance=package, auto_id=f"package-{package.pk}-%s"
    )
    for field in form.fields.values():
        field.disabled = not can_edit
        # Each row is its own form, which HTML allows only by name in a table.
        field.widget.attrs["form"] = f"package-form-{package.pk}"
        field.widget.attrs["aria-label"] = f"{package.name}: {field.label}"
    return form


@platform_owner_write_required
def billing_rate_cards(request):
    if request.method != "POST":
        return _render_rate_cards(request)

    package = get_object_or_404(
        SubscriptionPackageConfig, plan_tier=request.POST.get("package_tier")
    )
    form = _package_form(package, request.POST, can_edit=True)
    old_values = {field: getattr(package, field) for field in form.Meta.fields}
    if not form.is_valid():
        messages.error(
            request, f"The {package.name} package was not saved. Check the marked boxes."
        )
        return _render_rate_cards(request, package_form=show_first_error(form))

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
            operator=request.user.get_username(),
            metadata={
                "plan_tier": package.plan_tier,
                "changes": changes,
            },
        )
    messages.success(request, f"Saved the {package.name} package.")
    return redirect(_rates_page())


def _render_rate_cards(
    request, *, package_form=None, sms_form=None, fx_form=None, whatsapp_form=None
):
    can_edit = is_platform_owner(request.user)
    tenants = Tenant.objects.select_related("subscription", "sms_wallet").order_by(
        "name"
    )
    sms_pricing = SMSPlatformPricing.get_active()
    wa_config = WhatsAppPlatformConfig.get_active()
    tenant_names = {tenant.schema_name: tenant.name for tenant in tenants}
    plan_labels = dict(PlanTier.choices)
    plan_history = []
    for event in PlatformAuditLog.objects.filter(
        tenant_schema__in=tenant_names,
        action="subscription_update",
    ).order_by("-timestamp", "-id")[:250]:
        plan_change = (event.metadata or {}).get("changes", {}).get("plan_tier")
        if not plan_change or plan_change.get("old") == plan_change.get("new"):
            continue
        plan_history.append(
            {
                "school_name": tenant_names[event.tenant_schema],
                "from_plan": plan_labels.get(
                    plan_change.get("old"),
                    plan_change.get("old") or "—",
                ),
                "to_plan": plan_labels.get(
                    plan_change.get("new"),
                    plan_change.get("new") or "—",
                ),
                "operator": event.operator,
                "timestamp": event.timestamp,
            }
        )
        if len(plan_history) == 50:
            break
    return render(
        request,
        "platform_console/billing/rate_cards.html",
        {
            "tenants": tenants,
            "package_forms": [
                package_form
                if package_form is not None and package_form.instance.pk == package.pk
                else _package_form(package, can_edit=can_edit)
                for package in SubscriptionPackageConfig.objects.filter(
                    plan_tier__in=[
                        PlanTier.STARTER,
                        PlanTier.GROWTH,
                        PlanTier.STANDARD,
                        PlanTier.PREMIUM,
                        PlanTier.ENTERPRISE,
                    ]
                ).order_by(F("base_student_capacity").asc(nulls_last=True), "id")
            ],
            "plan_history": plan_history,
            "published_prices": PUBLISHED_PACKAGE_PRICES,
            "addon_prices": ADD_ON_PRICES_PER_TERM,
            "sms_pricing": sms_pricing,
            "wa_config": wa_config,
            "wa_config_form": whatsapp_form
            or WhatsAppPlatformConfigForm(instance=wa_config, auto_id="whatsapp-%s"),
            "wa_pending_count": WhatsAppUsageCharge.objects.filter(
                status="pending_pricing"
            ).count(),
            "latest_fx": FXRateRecord.objects.order_by("-effective_at").first(),
            "taxable_enabled": tax_is_enabled(),
            "sms_pricing_form": sms_form
            or SMSPricingForm(
                initial={
                    "provider_unit_cost": sms_pricing.provider_unit_cost,
                    "markup_percent": sms_pricing.markup_percent,
                    "selling_price_per_segment": sms_pricing.selling_price_per_segment,
                    "charge_on_provider_billed_failure": (
                        sms_pricing.charge_on_provider_billed_failure
                    ),
                },
                auto_id="sms-%s",
            ),
            "fx_form": fx_form or FXRateForm(auto_id="fx-%s"),
            "platform_page_heading": "Rate cards",
            "show_console_shell": True,
        },
    )


@platform_owner_write_required
@opens_page(_rates_page)
def billing_update_sms_pricing(request):
    form = SMSPricingForm(request.POST, auto_id="sms-%s")
    if not form.is_valid():
        return _render_rate_cards(request, sms_form=show_first_error(form))

    operator = request.user.get_username()
    with transaction.atomic():
        SMSPlatformPricing.objects.filter(is_active=True).update(is_active=False)
        pricing = SMSPlatformPricing.objects.create(
            provider_name="smsonlinegh",
            provider_unit_cost=form.cleaned_data["provider_unit_cost"],
            markup_percent=form.cleaned_data["markup_percent"],
            selling_price_per_segment=form.cleaned_data[
                "selling_price_per_segment"
            ],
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
    messages.success(request, "SMS price saved.")
    return redirect(_rates_page())


@platform_owner_write_required
@opens_page(_rates_page)
def billing_record_fx_rate(request):
    form = FXRateForm(request.POST, auto_id="fx-%s")
    if not form.is_valid():
        return _render_rate_cards(request, fx_form=show_first_error(form))

    operator = request.user.get_username()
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
    messages.success(
        request, f"Exchange rate saved: 1 {currency} = GHS {fx.ghs_per_unit}."
    )
    return redirect(_rates_page())


@platform_billing_write_required
@opens_page(_plan_page)
def tenant_sms_topup(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = SMSWalletTopUpForm(request.POST, auto_id="sms-%s")
    if form.is_valid():
        try:
            wallet = sms_top_up(
                tenant,
                segments=form.cleaned_data.get("segments") or 0,
                amount=form.cleaned_data.get("amount"),
                created_by=request.user.get_username(),
                reference=form.cleaned_data["reference"],
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Credited {tenant.name}. Its SMS balance is now "
                f"GHS {wallet.balance_amount:.2f} "
                f"({wallet.balance_segments} segments).",
            )
            return redirect(_plan_page(schema_name))
    return render_tenant(
        request, tenant, "plan", sms_topup_form=show_first_error(form)
    )


@platform_owner_write_required
@opens_page(_plan_page)
def tenant_grant_capacity_exception(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = CapacityExceptionForm(request.POST, auto_id="places-%s")
    if form.is_valid():
        try:
            grant_capacity_exception(
                tenant,
                dimension=form.cleaned_data["dimension"],
                extra_allowance=form.cleaned_data["extra_allowance"],
                ends_at=form.cleaned_data["ends_at"],
                reason=form.cleaned_data["reason"],
                approved_by=request.user.get_username(),
            )
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"{tenant.name} has the extra places until "
                f"{form.cleaned_data['ends_at']:%d %b %Y}.",
            )
            return redirect(_plan_page(schema_name))
    return render_tenant(request, tenant, "plan", capacity_form=show_first_error(form))


@platform_owner_write_required
@opens_page(_plan_page)
def tenant_add_professional_service(request, schema_name):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    form = ProfessionalServiceForm(request.POST, auto_id="service-%s")
    if not form.is_valid():
        return render_tenant(
            request, tenant, "plan", service_form=show_first_error(form)
        )
    qty = Decimal(str(form.cleaned_data["quantity"]))
    unit = Decimal(str(form.cleaned_data["unit_price"]))
    item = ProfessionalServiceItem.objects.create(
        tenant=tenant,
        service_type=form.cleaned_data["service_type"],
        description=form.cleaned_data["description"],
        quantity=qty,
        unit_price=unit,
        total_amount=(qty * unit).quantize(Decimal("0.01")),
        quote_reference=form.cleaned_data.get("quote_reference") or "",
        status=ProfessionalServiceItem.Status.APPROVED,
        created_by=request.user.get_username(),
    )
    record_platform_event(
        action="professional_service_add",
        tenant_schema=tenant.schema_name,
        detail=f"Added {item.get_service_type_display()}: GHS {item.total_amount}.",
        operator=request.user.get_username(),
    )
    messages.success(
        request, f"Added {item.description}. It goes on the school's next invoice."
    )
    return redirect(_plan_page(schema_name))


@platform_owner_write_required
@opens_page(_rates_page)
def billing_update_whatsapp_config(request):
    form = WhatsAppPlatformConfigForm(request.POST, auto_id="whatsapp-%s")
    if not form.is_valid():
        return _render_rate_cards(request, whatsapp_form=show_first_error(form))

    operator = request.user.get_username()
    with transaction.atomic():
        WhatsAppPlatformConfig.objects.filter(is_active=True).update(is_active=False)
        cfg = WhatsAppPlatformConfig.objects.create(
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
            f"Updated WhatsApp rates ({cfg.provider_rate_currency}, "
            f"markup {cfg.markup_percent}%)."
        ),
        operator=operator,
    )
    messages.success(request, "WhatsApp prices saved.")
    return redirect(_rates_page())


@require_POST
@platform_owner_write_required
def billing_reconcile_whatsapp_pending(request):
    from tenancy.services.whatsapp_billing import reconcile_pending_whatsapp_charges

    result = reconcile_pending_whatsapp_charges()
    reconciled = result.get("reconciled", 0) if isinstance(result, dict) else int(result or 0)
    record_platform_event(
        action="whatsapp_reconcile_pending",
        tenant_schema="all",
        detail=f"Reconciled {reconciled} pending WhatsApp charge(s).",
        operator=request.user.get_username(),
    )
    messages.success(
        request,
        f"Added a price to {reconciled} waiting WhatsApp "
        f"charge{'' if reconciled == 1 else 's'}.",
    )
    return redirect(_rates_page())


@require_POST
@platform_owner_write_required
def tenant_revoke_capacity_exception(request, schema_name, exception_id):
    tenant = get_object_or_404(Tenant, schema_name=schema_name)
    try:
        revoke_capacity_exception(
            exception_id,
            tenant=tenant,
            operator=request.user.get_username(),
        )
        messages.success(request, "The extra places have ended.")
    except TenantCapacityException.DoesNotExist:
        messages.error(request, "These extra places no longer exist.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect(_plan_page(schema_name))
