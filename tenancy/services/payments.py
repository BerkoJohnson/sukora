from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from tenancy.models import InvoiceStatus, TenantInvoice, TenantPayment
from tenancy.services.audit import record_platform_event
from tenancy.services.status import set_tenant_status


def _activate_subscription_for_invoice(invoice: TenantInvoice, *, operator: str) -> str:
    """Renew the subscription when an invoice settles.

    An inactive school is switched on only when it passes the readiness checks.
    Returns the reason it stayed inactive, or an empty string.
    """
    subscription = getattr(invoice.tenant, "subscription", None)
    if subscription is None:
        return ""

    updated_fields: list[str] = []
    if (
        not subscription.subscription_start
        or invoice.billing_period_start < subscription.subscription_start
    ):
        subscription.subscription_start = invoice.billing_period_start
        updated_fields.append("subscription_start")

    if (
        not subscription.subscription_end
        or invoice.billing_period_end > subscription.subscription_end
    ):
        subscription.subscription_end = invoice.billing_period_end
        subscription.next_renewal_date = invoice.billing_period_end + timedelta(days=1)
        updated_fields.extend(["subscription_end", "next_renewal_date"])

    if subscription.lifecycle_status != "active":
        subscription.lifecycle_status = "active"
        subscription.grace_ends_at = None
        updated_fields.extend(["lifecycle_status", "grace_ends_at"])

    if updated_fields:
        updated_fields.append("updated_at")
        subscription.save(update_fields=list(dict.fromkeys(updated_fields)))

    activation_error = ""
    if not invoice.tenant.is_active:
        try:
            invoice.tenant = set_tenant_status(
                invoice.tenant, is_active=True, operator=operator
            )
        except ValidationError as error:
            activation_error = " ".join(error.messages)
    if updated_fields or activation_error:
        record_platform_event(
            action="subscription_activate",
            tenant_schema=invoice.tenant.schema_name,
            detail=(
                f"Renewed subscription via settled invoice {invoice.invoice_number}."
                + (
                    f" The school stays inactive: {activation_error}"
                    if activation_error
                    else ""
                )
            ),
            operator=operator,
            metadata={
                "invoice": invoice.invoice_number,
                "subscription_end": str(subscription.subscription_end),
                "activation_error": activation_error,
            },
        )
    return activation_error


def record_payment(
    invoice: TenantInvoice,
    *,
    amount: Decimal,
    reference: str,
    method: str = TenantPayment.Method.MANUAL,
    recorded_by: str = "cli",
    notes: str = "",
    is_refund: bool = False,
    auto_activate: bool = True,
) -> TenantPayment:
    ref_clean = (reference or "").strip()
    if not ref_clean:
        raise ValueError("A payment reference is required.")
    amt = Decimal(str(amount))
    if amt <= 0:
        raise ValueError("Payment amount must be positive.")

    activation_error = ""
    with transaction.atomic():
        locked_invoice = (
            TenantInvoice.objects.select_for_update()
            .select_related("tenant")
            .get(pk=invoice.pk)
        )
        if locked_invoice.status == InvoiceStatus.CANCELLED and not is_refund:
            raise ValueError("Cannot record a payment against a cancelled invoice.")
        if TenantPayment.objects.filter(method=method, reference=ref_clean).exists():
            raise ValueError(
                f"Payment reference '{ref_clean}' has already been recorded for method '{method}'."
            )

        if is_refund:
            already_paid = locked_invoice.amount_paid
            if amt > already_paid:
                raise ValueError(
                    f"Refund amount {amt} exceeds net paid amount {already_paid}."
                )

        overpayment = Decimal("0.00")
        if not is_refund and amt > locked_invoice.balance_due:
            overpayment = amt - locked_invoice.balance_due

        payment = TenantPayment.objects.create(
            tenant=locked_invoice.tenant,
            invoice=locked_invoice,
            amount=amt,
            currency=locked_invoice.currency,
            method=method,
            status=(
                TenantPayment.Status.REFUNDED
                if is_refund
                else TenantPayment.Status.VERIFIED
            ),
            reference=ref_clean,
            is_refund=is_refund,
            verified_by=recorded_by,
            verified_at=timezone.now(),
            recorded_by=recorded_by,
            notes=(
                f"{notes} [Overpayment: {locked_invoice.currency} {overpayment:.2f}]".strip()
                if overpayment > 0
                else notes
            ),
        )

        # Refresh relations to compute accurate net paid balance
        net_paid = locked_invoice.amount_paid
        if (
            not is_refund
            and net_paid >= locked_invoice.total_amount
            and locked_invoice.total_amount > 0
        ):
            locked_invoice.status = InvoiceStatus.PAID
            locked_invoice.paid_at = timezone.now()
            locked_invoice.payment_reference = ref_clean
            locked_invoice.save(
                update_fields=["status", "paid_at", "payment_reference", "updated_at"]
            )
            from tenancy.services.sms_billing import top_up as sms_top_up

            for line in locked_invoice.line_items.filter(category="sms"):
                if (line.metadata or {}).get("sms_topup") and line.line_total > 0:
                    sms_top_up(
                        locked_invoice.tenant,
                        amount=line.line_total,
                        created_by=recorded_by,
                        reference=f"{locked_invoice.invoice_number}:{ref_clean}",
                        idempotency_key=f"invoice-sms-topup:{locked_invoice.pk}:{line.pk}",
                    )
            if auto_activate:
                activation_error = _activate_subscription_for_invoice(
                    locked_invoice, operator=recorded_by
                )
        elif not is_refund and net_paid > 0 and locked_invoice.status == InvoiceStatus.DRAFT:
            locked_invoice.status = InvoiceStatus.ISSUED
            locked_invoice.save(update_fields=["status", "updated_at"])
        elif locked_invoice.status == InvoiceStatus.PAID and net_paid < locked_invoice.total_amount:
            today = timezone.localdate()
            locked_invoice.status = (
                InvoiceStatus.OVERDUE
                if locked_invoice.due_date and locked_invoice.due_date < today
                else InvoiceStatus.ISSUED
            )
            locked_invoice.paid_at = None
            locked_invoice.save(update_fields=["status", "paid_at", "updated_at"])

    record_platform_event(
        action="invoice_refund" if is_refund else "invoice_payment",
        tenant_schema=locked_invoice.tenant.schema_name,
        detail=(
            f"Recorded {'refund' if is_refund else 'payment'} of "
            f"{locked_invoice.currency} {amt:.2f} against {locked_invoice.invoice_number}."
        ),
        operator=recorded_by,
        metadata={
            "invoice": locked_invoice.invoice_number,
            "reference": ref_clean,
            "method": method,
            "is_refund": is_refund,
            "overpayment": str(overpayment),
            "balance_due": str(locked_invoice.balance_due),
        },
    )
    payment.activation_error = activation_error
    return payment
