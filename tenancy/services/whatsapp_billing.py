from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from tenancy.models import (
    FXRateRecord,
    Tenant,
    WhatsAppPlatformConfig,
    WhatsAppUsageCharge,
)

CENT = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def resolve_fx_rate(currency: str, occurred_at) -> Decimal | None:
    code = (currency or "USD").strip().upper()
    if code == "GHS":
        return Decimal("1.000000")
    fx = (
        FXRateRecord.objects.filter(
            currency=code,
            effective_at__lte=occurred_at,
        )
        .order_by("-effective_at", "-id")
        .first()
    )
    return fx.ghs_per_unit if fx is not None else None


def record_usage(
    tenant: Tenant,
    *,
    meta_message_id: str,
    category: str,
    conversation_type: str = "",
    billable: bool = True,
    meta_cost_usd: Decimal | None = None,
    provider_currency: str = "USD",
    waba_id: str = "",
    phone_number_id: str = "",
    delivery_status: str = "",
    raw_pricing_payload: dict | None = None,
    occurred_at=None,
) -> WhatsAppUsageCharge:
    """
    Idempotently record or update a Meta WhatsApp billable/non-billable message
    charge using configurable markup (default 30%), category rates, and FX rates.
    """
    ts = occurred_at or timezone.now()
    cfg = WhatsAppPlatformConfig.get_active()
    markup_pct = cfg.markup_percent or Decimal("30.00")
    multiplier = Decimal("1.0") + (markup_pct / Decimal("100"))
    cat_lower = (category or "service").lower()
    currency_code = (provider_currency or cfg.provider_rate_currency or "USD").strip().upper()

    with transaction.atomic():
        existing = (
            WhatsAppUsageCharge.objects.select_for_update()
            .filter(tenant=tenant, meta_message_id=meta_message_id)
            .first()
        )
        if existing and existing.status == "invoiced":
            # Never mutate charges that have already been locked on an invoice.
            return existing

        resolved_cost = meta_cost_usd
        if billable and resolved_cost is None:
            cat_rate = cfg.rate_for_category(cat_lower)
            if cat_rate > 0:
                resolved_cost = cat_rate
                currency_code = (cfg.provider_rate_currency or "USD").strip().upper()

        fx_rate = resolve_fx_rate(currency_code, ts) if billable else Decimal("1.000000")
        raw_cost = (
            Decimal(str(resolved_cost))
            if resolved_cost is not None
            else Decimal("0.000000")
        )
        if not billable:
            ghs_charge = Decimal("0.00")
            charge_status = "non_billable"
            effective_fx = Decimal("1.000000")
        elif resolved_cost is None or fx_rate is None:
            ghs_charge = Decimal("0.00")
            charge_status = "pending_pricing"
            effective_fx = fx_rate or Decimal("0.000000")
        else:
            effective_fx = fx_rate
            ghs_charge = _q2(raw_cost * effective_fx * multiplier)
            charge_status = "pending"

        defaults = {
            "waba_id": waba_id,
            "phone_number_id": phone_number_id,
            "category": cat_lower,
            "conversation_type": conversation_type,
            "billable": billable,
            "provider_currency": currency_code,
            "provider_cost_foreign": raw_cost if resolved_cost is not None else None,
            "meta_cost_usd": raw_cost,
            "fx_rate": effective_fx,
            "markup_percent_used": markup_pct,
            "ghs_charge": ghs_charge,
            "delivery_status": delivery_status,
            "status": charge_status,
            "raw_pricing_payload": raw_pricing_payload or {},
            "occurred_at": ts,
        }
        if existing is not None:
            for field, val in defaults.items():
                setattr(existing, field, val)
            existing.save()
            return existing

        return WhatsAppUsageCharge.objects.create(
            tenant=tenant,
            meta_message_id=meta_message_id,
            **defaults,
        )


def reconcile_pending_whatsapp_charges(tenant: Tenant | None = None) -> int:
    """Re-price pending_pricing WhatsApp charges once category rates and FX exist."""
    qs = WhatsAppUsageCharge.objects.filter(status="pending_pricing", billable=True)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    updated = 0
    for charge in qs.select_related("tenant"):
        refreshed = record_usage(
            charge.tenant,
            meta_message_id=charge.meta_message_id,
            category=charge.category,
            conversation_type=charge.conversation_type,
            billable=charge.billable,
            meta_cost_usd=charge.provider_cost_foreign,
            provider_currency=charge.provider_currency,
            waba_id=charge.waba_id,
            phone_number_id=charge.phone_number_id,
            delivery_status=charge.delivery_status,
            raw_pricing_payload=charge.raw_pricing_payload,
            occurred_at=charge.occurred_at,
        )
        if refreshed.status == "pending":
            updated += 1
    return updated
