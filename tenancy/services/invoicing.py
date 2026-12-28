from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from django.db import connection, transaction
from django.utils import timezone

from tenancy.entitlements import effective_quota_limit
from tenancy.models import (
    BillingCycle,
    InvoiceStatus,
    PlanTier,
    ProfessionalServiceItem,
    SMSPlatformPricing,
    Tenant,
    TenantInvoice,
    TenantInvoiceLineItem,
    TenantSubscription,
    WhatsAppPlatformConfig,
    WhatsAppUsageCharge,
)
from tenancy.services.audit import record_platform_event
from tenancy.services.subscriptions import (
    EXTRA_STUDENT_BLOCK_SIZE,
    EXTRA_STUDENT_BLOCK_TERMLY_PRICE,
    PRIORITY_SUPPORT_TERMLY_PRICE,
    get_addon_termly_price,
    get_or_create_subscription,
    get_package_price,
)
from tenancy.services.tax import calculate_tax_breakdown

CENT = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def generate_invoice_number(schema_name: str, start_date: date) -> str:
    prefix = f"INV-{schema_name.upper()}-{start_date:%Y%m}"
    last = (
        TenantInvoice.objects.filter(invoice_number__startswith=prefix)
        .order_by("-invoice_number")
        .first()
    )
    if last:
        try:
            sequence = int(last.invoice_number.rsplit("-", 1)[1]) + 1
        except (IndexError, ValueError):
            sequence = 1
    else:
        sequence = 1
    return f"{prefix}-{sequence:03d}"


def _active_paid_addons_for_tenant(
    tenant: Tenant, subscription: TenantSubscription
) -> list[tuple[str, Decimal | None]]:
    """
    Return billable recurring software module add-on items for new draft invoices.

    Under Option A (Decision D10), all six canonical software module groups are
    included in every student-count subscription band at GH₵0 module add-on cost,
    so new invoices never add recurring software module fees (while historical
    issued/paid/overdue invoices preserve their saved line items untouched).
    """
    return []


def _enrolled_student_census_for_tenant(tenant: Tenant) -> int | None:
    """
    Count active enrolled students (`Student.status == ENROLLED`) in `tenant`.

    Matches `Student.save()` quota checks and `collect_tenant_usage()` so Day
    and Boarding students are counted once and pre-enrolment `AdmissionApplication`
    records plus non-enrolled statuses (`Approved`, `Completed`, `Graduated`,
    `Transferred`, `Withdrawn`, `Archived`) are excluded. Returns ``None`` when
    the tenant schema is an unmigrated stub without a `core_student` table.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = %s AND table_name = 'core_student'
            LIMIT 1
            """,
            [tenant.schema_name],
        )
        if not cursor.fetchone():
            return None

    from core.models import Student

    with tenant:
        return Student.objects.filter(
            status=Student.EnrollmentStatus.ENROLLED
        ).count()


def recurring_line_items(
    tenant: Tenant, subscription: TenantSubscription
) -> tuple[list[dict[str, Any]], Decimal]:
    """Return the plan's own invoice lines and the annual discount in them.

    The quote for a new school uses this too, so both always show one price.
    """
    line_items: list[dict[str, Any]] = []
    is_annual = subscription.billing_cycle == BillingCycle.ANNUALLY
    is_monthly = subscription.billing_cycle == BillingCycle.MONTHLY
    term_multiplier = Decimal("3") if is_annual else Decimal("1")

    from tenancy.models import SubscriptionPackageConfig

    pkg_cfg = SubscriptionPackageConfig.objects.filter(
        plan_tier=subscription.plan_tier, is_active=True
    ).first()
    block_size = int(
        (pkg_cfg.extra_student_block_size if pkg_cfg else None) or EXTRA_STUDENT_BLOCK_SIZE
    )
    block_price = _q2(
        pkg_cfg.extra_student_block_termly_price
        if pkg_cfg and pkg_cfg.extra_student_block_termly_price is not None
        else EXTRA_STUDENT_BLOCK_TERMLY_PRICE
    )
    support_price = _q2(
        pkg_cfg.priority_support_termly_price
        if pkg_cfg and pkg_cfg.priority_support_termly_price is not None
        else PRIORITY_SUPPORT_TERMLY_PRICE
    )
    discount_pct = subscription.custom_annual_discount_pct or Decimal("5.00")

    # 1. Base package charge (hosting & infrastructure bundled — never itemized)
    if subscription.is_pilot_flat_fee:
        pilot_fee = _q2(subscription.pilot_flat_amount)
        line_items.append(
            {
                "description": f"Pilot Agreement Flat Subscription ({tenant.name})",
                "quantity": Decimal("1.00"),
                "unit_price": pilot_fee,
                "line_total": pilot_fee,
                "category": "base",
                "is_discount_eligible": False,
                "is_taxable": True,
                "metadata": {"plan_tier": subscription.plan_tier, "pilot": True},
            }
        )
    elif subscription.plan_tier == PlanTier.ENTERPRISE:
        ent_base = (
            subscription.custom_base_price
            if subscription.custom_base_price is not None
            else subscription.base_fee
        )
        if not ent_base or ent_base <= 0:
            raise ValueError(
                "Enterprise subscriptions require a negotiated custom_base_price or base_fee before generating an invoice."
            )
        gross_base = _q2(ent_base * term_multiplier) if is_annual else _q2(ent_base)
        line_items.append(
            {
                "description": (
                    f"Enterprise Agreement ({subscription.get_billing_cycle_display()})"
                ),
                "quantity": term_multiplier if is_annual else Decimal("1.00"),
                "unit_price": _q2(ent_base),
                "line_total": gross_base,
                "category": "base",
                "is_discount_eligible": is_annual,
                "is_taxable": True,
                "metadata": {
                    "plan_tier": PlanTier.ENTERPRISE,
                    "contract_ref": subscription.enterprise_contract_ref,
                },
            }
        )
    else:
        termly_base = get_package_price(subscription.plan_tier, BillingCycle.TERMLY)
        annual_package_price = (
            get_package_price(subscription.plan_tier, BillingCycle.ANNUALLY)
            if is_annual
            else None
        )
        if is_annual:
            expected_net_annual = (
                _q2(
                    termly_base
                    * Decimal("3")
                    * (Decimal("1.00") - (discount_pct / Decimal("100")))
                )
                if termly_base is not None
                else None
            )
            use_custom_annual_price = (
                annual_package_price is not None
                and expected_net_annual is not None
                and _q2(annual_package_price) != expected_net_annual
            ) or (annual_package_price is not None and termly_base is None)
            if use_custom_annual_price:
                gross_base = _q2(annual_package_price)
                unit_base = gross_base
                qty = Decimal("1.00")
                base_discount_eligible = False
            else:
                effective_termly = termly_base if termly_base is not None else subscription.base_fee
                gross_base = _q2(effective_termly * Decimal("3"))
                unit_base = _q2(effective_termly)
                qty = Decimal("3.00")
                base_discount_eligible = True
        else:
            unit_base = get_package_price(subscription.plan_tier, subscription.billing_cycle)
            if unit_base is None:
                unit_base = subscription.base_fee
            unit_base = _q2(unit_base)
            gross_base = unit_base
            qty = Decimal("1.00")
            base_discount_eligible = False

        line_items.append(
            {
                "description": (
                    f"{subscription.get_plan_tier_display()} subscription "
                    f"({subscription.billing_cycle} billing — hosting included)"
                ),
                "quantity": qty,
                "unit_price": unit_base,
                "line_total": gross_base,
                "category": "base",
                "is_discount_eligible": base_discount_eligible,
                "is_taxable": True,
                "metadata": {
                    "plan_tier": subscription.plan_tier,
                    "billing_cycle": subscription.billing_cycle,
                },
            }
        )

    if not subscription.is_pilot_flat_fee:
        # 2. Optional feature groups
        paid_addons = _active_paid_addons_for_tenant(tenant, subscription)
        if paid_addons and is_monthly:
            raise ValueError(
                "Optional paid feature groups are termly or annual only until monthly pricing is approved."
            )
        for group_key, override_price in paid_addons:
            termly_addon_price = (
                _q2(override_price)
                if override_price is not None
                else get_addon_termly_price(group_key, subscription.plan_tier)
            )
            if termly_addon_price is None:
                continue
            gross_addon = _q2(termly_addon_price * term_multiplier)
            line_items.append(
                {
                    "description": group_key.replace("_", " ").title() + " add-on",
                    "quantity": Decimal("3.00") if is_annual else Decimal("1.00"),
                    "unit_price": _q2(termly_addon_price),
                    "line_total": gross_addon,
                    "category": "addon",
                    "is_discount_eligible": is_annual,
                    "is_taxable": True,
                    "metadata": {"feature_group": group_key},
                }
            )

        # 3. Additional student capacity blocks (+100 @ GH₵200/term)
        extra_blocks = int(subscription.extra_student_blocks or 0)
        if extra_blocks > 0:
            if is_monthly:
                raise ValueError(
                    "Additional student capacity blocks are termly or annual only until monthly pricing is approved."
                )
            gross_capacity = _q2(block_price * Decimal(extra_blocks) * term_multiplier)
            line_items.append(
                {
                    "description": (
                        f"Additional student capacity ({extra_blocks} x {block_size} places)"
                    ),
                    "quantity": Decimal(extra_blocks) * term_multiplier,
                    "unit_price": block_price,
                    "line_total": gross_capacity,
                    "category": "capacity",
                    "is_discount_eligible": is_annual,
                    "is_taxable": True,
                    "metadata": {"extra_blocks": extra_blocks},
                }
            )

        # 4. Priority Support (GH₵300/term on Starter/Growth/Standard; Included on Premium)
        support_active = bool(
            subscription.priority_support_enabled
            or (subscription.features or {}).get("priority_support")
        )
        if support_active and subscription.plan_tier in {PlanTier.STARTER, PlanTier.GROWTH, PlanTier.STANDARD}:
            if is_monthly:
                raise ValueError(
                    "Recurring priority support is billed termly or annually."
                )
            gross_support = _q2(support_price * term_multiplier)
            line_items.append(
                {
                    "description": "Priority Support SLA",
                    "quantity": Decimal("3.00") if is_annual else Decimal("1.00"),
                    "unit_price": support_price,
                    "line_total": gross_support,
                    "category": "priority_support",
                    "is_discount_eligible": is_annual,
                    "is_taxable": True,
                    "metadata": {"priority_support": True},
                }
            )

    # 5. Apply the annual discount to recurring charges not already using an annual catalog price.
    eligible_gross = sum(
        (item["line_total"] for item in line_items if item.get("is_discount_eligible")),
        Decimal("0.00"),
    )
    discount_amount = Decimal("0.00")
    if is_annual and eligible_gross > 0:
        discount_pct = subscription.custom_annual_discount_pct or Decimal("5.00")
        discount_amount = _q2(eligible_gross * (discount_pct / Decimal("100")))
        line_items.append(
            {
                "description": f"Annual upfront discount ({discount_pct}% on recurring charges)",
                "quantity": Decimal("1.00"),
                "unit_price": -discount_amount,
                "line_total": -discount_amount,
                "category": "annual_discount",
                "is_discount_eligible": False,
                "is_taxable": True,
                "metadata": {"discount_percent": str(discount_pct)},
            }
        )

    return line_items, discount_amount


def calculate_three_pillar_charges(
    tenant: Tenant,
    subscription: TenantSubscription,
    start_date: date,
    end_date: date,
    *,
    include_whatsapp: bool = True,
    include_services: bool = True,
    sms_topup_amount: Decimal | None = None,
) -> dict[str, Any]:
    """
    Calculate all invoice components cleanly:
    base package, recurring add-ons, extra student capacity blocks,
    recurring priority support, 5% annual discount across all eligible recurring lines,
    pay-as-you-go WhatsApp usage, approved professional services, SMS top-up, and tax.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            [tenant.schema_name],
        )
        if not cursor.fetchone():
            raise ValueError(
                f"Tenant schema '{tenant.schema_name}' does not exist; "
                "invoice metrics cannot be calculated."
            )

    line_items, discount_amount = recurring_line_items(tenant, subscription)

    # 6. WhatsApp usage (grouped by Meta category, excluded from annual discount)
    whatsapp_charges: list[WhatsAppUsageCharge] = []
    if include_whatsapp:
        whatsapp_charges = list(
            WhatsAppUsageCharge.objects.filter(
                tenant=tenant,
                status="pending",
                billable=True,
                occurred_at__date__range=(start_date, end_date),
            ).order_by("occurred_at", "id")
        )
        grouped_wa: dict[str, list[WhatsAppUsageCharge]] = {}
        for ch in whatsapp_charges:
            grouped_wa.setdefault((ch.category or "service").lower(), []).append(ch)
        for cat_key, cat_charges in grouped_wa.items():
            cat_total = _q2(
                sum((c.ghs_charge for c in cat_charges), Decimal("0.00"))
            )
            if cat_total > 0:
                line_items.append(
                    {
                        "description": (
                            f"WhatsApp {cat_key.title()} usage ({len(cat_charges)} billable message(s))"
                        ),
                        "quantity": Decimal(len(cat_charges)),
                        "unit_price": _q2(cat_total / Decimal(len(cat_charges))),
                        "line_total": cat_total,
                        "category": "whatsapp",
                        "is_discount_eligible": False,
                        "is_taxable": True,
                        "metadata": {
                            "category": cat_key,
                            "whatsapp_charge_ids": [c.pk for c in cat_charges],
                        },
                    }
                )

    # 7. Approved one-off professional services (excluded from annual discount)
    service_items: list[ProfessionalServiceItem] = []
    if include_services:
        service_items = list(
            ProfessionalServiceItem.objects.filter(
                tenant=tenant,
                status=ProfessionalServiceItem.Status.APPROVED,
                invoice__isnull=True,
            ).order_by("created_at", "id")
        )
        for svc in service_items:
            line_items.append(
                {
                    "description": f"{svc.get_service_type_display()}: {svc.description}",
                    "quantity": svc.quantity,
                    "unit_price": _q2(svc.unit_price),
                    "line_total": _q2(svc.total_amount),
                    "category": "professional_service",
                    "is_discount_eligible": False,
                    "is_taxable": True,
                    "metadata": {"service_item_id": svc.pk},
                }
            )

    # 8. Optional prepaid SMS top-up line item (excluded from annual discount)
    if sms_topup_amount is not None and sms_topup_amount > 0:
        topup_dec = _q2(Decimal(str(sms_topup_amount)))
        line_items.append(
            {
                "description": "Prepaid SMS credit wallet top-up",
                "quantity": Decimal("1.00"),
                "unit_price": topup_dec,
                "line_total": topup_dec,
                "category": "sms",
                "is_discount_eligible": False,
                "is_taxable": True,
                "metadata": {"sms_topup": True},
            }
        )

    subtotal_before_discount = _q2(
        sum(
            (item["line_total"] for item in line_items if item["line_total"] > 0),
            Decimal("0.00"),
        )
    )
    subtotal = _q2(
        sum((item["line_total"] for item in line_items), Decimal("0.00"))
    )

    tax_info = calculate_tax_breakdown(line_items)
    tax = tax_info["tax_amount"]
    total = _q2(subtotal + tax)

    sms_pricing = SMSPlatformPricing.get_active()
    wa_config = WhatsAppPlatformConfig.get_active()
    snapshot = {
        "schema_name": tenant.schema_name,
        "school_name": tenant.name,
        "plan_tier": subscription.plan_tier,
        "billing_cycle": subscription.billing_cycle,
        "billing_period_start": start_date.isoformat(),
        "billing_period_end": end_date.isoformat(),
        "enrolled_student_count": _enrolled_student_census_for_tenant(tenant),
        "extra_student_blocks": int(subscription.extra_student_blocks or 0),
        "permitted_student_capacity": effective_quota_limit(
            "max_students", schema_name=tenant.schema_name
        ),
        "permitted_staff_capacity": effective_quota_limit(
            "max_staff", schema_name=tenant.schema_name
        ),
        "priority_support_enabled": bool(subscription.priority_support_enabled),
        "sms_selling_price_per_segment": str(sms_pricing.selling_price_per_segment),
        "whatsapp_markup_percent": str(wa_config.markup_percent),
        "taxable": tax_info["taxable"],
    }

    return {
        "line_items": line_items,
        "subtotal_before_discount": subtotal_before_discount,
        "discount_amount": discount_amount,
        "subtotal": subtotal,
        "tax": tax,
        "taxable": tax_info["taxable"],
        "tax_breakdown": tax_info["breakdown"],
        "line_taxes": tax_info.get("line_taxes", []),
        "total": total,
        "commercial_snapshot": snapshot,
        "whatsapp_charges": whatsapp_charges,
        "service_items": service_items,
    }


calculate_subscription_charges = calculate_three_pillar_charges


def _refuse_overlapping_invoice(tenant: Tenant, start_date: date, end_date: date):
    """A school is billed once for any day."""
    existing = (
        TenantInvoice.objects.filter(
            tenant=tenant,
            billing_period_start__lte=end_date,
            billing_period_end__gte=start_date,
        )
        .exclude(status=InvoiceStatus.CANCELLED)
        .order_by("billing_period_start")
        .first()
    )
    if existing:
        raise ValueError(
            f"Active invoice already exists for period "
            f"{existing.billing_period_start} to {existing.billing_period_end}: "
            f"'{existing.invoice_number}'."
        )


def generate_invoice(
    tenant: Tenant,
    *,
    start_date: date,
    end_date: date,
    due_date: date | None = None,
    operator: str = "cli",
    sms_topup_amount: Decimal | None = None,
) -> TenantInvoice:
    if start_date > end_date:
        raise ValueError("Billing start date must be before or equal to end date.")

    _refuse_overlapping_invoice(tenant, start_date, end_date)

    subscription = get_or_create_subscription(tenant)
    calculation = calculate_three_pillar_charges(
        tenant,
        subscription,
        start_date,
        end_date,
        sms_topup_amount=sms_topup_amount,
    )
    with transaction.atomic():
        locked_tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        _refuse_overlapping_invoice(locked_tenant, start_date, end_date)
        invoice_number = generate_invoice_number(
            locked_tenant.schema_name,
            start_date,
        )
        invoice = TenantInvoice.objects.create(
            tenant=locked_tenant,
            invoice_number=invoice_number,
            status=InvoiceStatus.DRAFT,
            billing_period_start=start_date,
            billing_period_end=end_date,
            due_date=due_date or end_date,
            subtotal_before_discount=calculation["subtotal_before_discount"],
            discount_amount=calculation["discount_amount"],
            subtotal=calculation["subtotal"],
            tax_amount=calculation["tax"],
            total_amount=calculation["total"],
            currency=subscription.currency or "GHS",
            plan_tier_snapshot=subscription.plan_tier,
            taxable_snapshot=calculation["taxable"],
            tax_breakdown_snapshot=calculation["tax_breakdown"],
            commercial_snapshot=calculation["commercial_snapshot"],
        )
        line_taxes = calculation.get("line_taxes") or []
        for idx, item in enumerate(calculation["line_items"]):
            ltax = line_taxes[idx] if idx < len(line_taxes) else {}
            line_obj = TenantInvoiceLineItem.objects.create(
                invoice=invoice,
                description=item["description"],
                quantity=item["quantity"],
                unit_price=item["unit_price"],
                line_total=item["line_total"],
                category=item["category"],
                is_discount_eligible=item.get("is_discount_eligible", False),
                is_taxable=item.get("is_taxable", True),
                tax_rate_snapshot=ltax.get("tax_rate_snapshot"),
                tax_amount=ltax.get("tax_amount", Decimal("0.00")),
                metadata=item.get("metadata", {}),
            )
            wa_ids = (item.get("metadata") or {}).get("whatsapp_charge_ids")
            if wa_ids:
                WhatsAppUsageCharge.objects.filter(
                    pk__in=wa_ids, status="pending"
                ).update(status="invoiced", invoice_line=line_obj)

        service_ids = [svc.pk for svc in calculation["service_items"]]
        if service_ids:
            ProfessionalServiceItem.objects.filter(pk__in=service_ids).update(
                status=ProfessionalServiceItem.Status.INVOICED,
                invoice=invoice,
            )

    record_platform_event(
        action="invoice_generate",
        tenant_schema=tenant.schema_name,
        detail=(
            f"Generated invoice {invoice_number} for period "
            f"{start_date} to {end_date}. Total: "
            f"{invoice.currency} {invoice.total_amount:,.2f}."
        ),
        operator=operator,
        metadata={
            "invoice_number": invoice_number,
            "subtotal": str(invoice.subtotal),
            "discount": str(invoice.discount_amount),
            "tax": str(invoice.tax_amount),
            "total": str(invoice.total_amount),
            "plan_tier": subscription.plan_tier,
        },
    )
    return invoice


def mark_invoice_paid(
    invoice: TenantInvoice,
    *,
    payment_ref: str,
    operator: str,
) -> TenantInvoice:
    if invoice.status == InvoiceStatus.PAID:
        raise ValueError(f"Invoice '{invoice.invoice_number}' is already paid.")
    from tenancy.services.payments import record_payment

    record_payment(
        invoice,
        amount=invoice.balance_due,
        reference=payment_ref,
        recorded_by=operator,
    )
    invoice.refresh_from_db()
    record_platform_event(
        action="invoice_mark_paid",
        tenant_schema=invoice.tenant.schema_name,
        detail=(
            f"Invoice {invoice.invoice_number} marked as PAID. "
            f"Reference: '{payment_ref}'."
        ),
        operator=operator,
        metadata={
            "invoice_number": invoice.invoice_number,
            "total_amount": str(invoice.total_amount),
            "payment_ref": payment_ref,
        },
    )
    return invoice


def issue_invoice(
    invoice: TenantInvoice,
    *,
    operator: str,
) -> TenantInvoice:
    with transaction.atomic():
        invoice = (
            TenantInvoice.objects.select_for_update()
            .select_related("tenant")
            .get(pk=invoice.pk)
        )
        if invoice.status == InvoiceStatus.PAID:
            raise ValueError("A paid invoice cannot be issued again.")
        if invoice.status == InvoiceStatus.CANCELLED:
            raise ValueError("A cancelled invoice cannot be issued.")
        if invoice.status in {InvoiceStatus.ISSUED, InvoiceStatus.OVERDUE}:
            raise ValueError("Invoice is already issued.")
        nothing_to_pay = invoice.total_amount <= 0
        if nothing_to_pay:
            invoice.status = InvoiceStatus.PAID
            invoice.paid_at = timezone.now()
            invoice.save(update_fields=["status", "paid_at", "updated_at"])
        else:
            invoice.status = InvoiceStatus.ISSUED
            invoice.save(update_fields=["status", "updated_at"])
    record_platform_event(
        action="invoice_issue",
        tenant_schema=invoice.tenant.schema_name,
        detail=(
            f"Invoice {invoice.invoice_number} issued"
            f"{' and settled, with nothing to pay' if nothing_to_pay else ''}."
        ),
        operator=operator,
        metadata={"invoice_number": invoice.invoice_number},
    )
    if nothing_to_pay:
        from tenancy.services.payments import _activate_subscription_for_invoice

        _activate_subscription_for_invoice(invoice, operator=operator)
    return invoice


def cancel_invoice(
    invoice: TenantInvoice,
    *,
    operator: str,
) -> TenantInvoice:
    with transaction.atomic():
        invoice = (
            TenantInvoice.objects.select_for_update()
            .select_related("tenant")
            .get(pk=invoice.pk)
        )
        if invoice.status == InvoiceStatus.PAID:
            raise ValueError("Cannot cancel an invoice that has already been paid.")
        amount_paid = invoice.amount_paid
        if amount_paid > 0:
            raise ValueError(
                f"{invoice.currency} {amount_paid:,.2f} has been paid on this invoice. "
                "Record a refund before cancelling it."
            )
        invoice.status = InvoiceStatus.CANCELLED
        invoice.save(update_fields=["status", "updated_at"])
        # Release any unbilled WhatsApp/Service links back to pending/approved
        WhatsAppUsageCharge.objects.filter(invoice_line__invoice=invoice).update(
            status="pending", invoice_line=None
        )
        ProfessionalServiceItem.objects.filter(invoice=invoice).update(
            status=ProfessionalServiceItem.Status.APPROVED, invoice=None
        )
    record_platform_event(
        action="invoice_cancel",
        tenant_schema=invoice.tenant.schema_name,
        detail=f"Invoice {invoice.invoice_number} cancelled.",
        operator=operator,
        metadata={"invoice_number": invoice.invoice_number},
    )
    return invoice


def mark_overdue_invoices(as_of: date | None = None) -> int:
    as_of = as_of or timezone.now().date()
    return TenantInvoice.objects.filter(
        status=InvoiceStatus.ISSUED,
        due_date__lt=as_of,
    ).update(status=InvoiceStatus.OVERDUE)
