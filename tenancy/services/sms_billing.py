from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from django.db import transaction

from tenancy.models import (
    SMSPlatformPricing,
    SMSTransaction,
    Tenant,
    TenantSMSWallet,
)
from tenancy.services.audit import record_platform_event

CENT = Decimal("0.01")


class InsufficientSMSBalanceError(ValueError):
    """Raised when a school's prepaid SMS wallet lacks sufficient funds/credits."""


def _q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def active_sms_pricing() -> SMSPlatformPricing:
    return SMSPlatformPricing.get_active()


def check_wallet_can_afford(tenant: Tenant, segments: int) -> None:
    """Verify prepaid wallet covers `segments` upfront without mutating balances."""
    if segments <= 0:
        return
    pricing = active_sms_pricing()
    unit_price = pricing.selling_price_per_segment or Decimal("0.0400")
    required_amount = _q2(Decimal(segments) * unit_price)
    wallet = TenantSMSWallet.objects.filter(tenant=tenant).first()
    avail_segments = wallet.balance_segments if wallet else 0
    avail_amount = wallet.balance_amount if wallet else Decimal("0.00")
    if avail_segments < segments or avail_amount < required_amount:
        raise InsufficientSMSBalanceError(
            f"Insufficient prepaid SMS balance: GHS {avail_amount:.2f} "
            f"({avail_segments} segments) available; GHS {required_amount:.2f} "
            f"({segments} segments) required."
        )


def top_up(
    tenant: Tenant,
    segments: int = 0,
    *,
    amount: Decimal | None = None,
    created_by: str = "cli",
    reference: str = "",
    idempotency_key: str | None = None,
) -> TenantSMSWallet:
    """
    Credit a school's prepaid SMS wallet by explicit segments or GHS amount.
    Updates both `balance_segments` and monetary `balance_amount` atomically.
    """
    pricing = active_sms_pricing()
    unit_price = pricing.selling_price_per_segment or Decimal("0.0400")

    if amount is not None:
        credit_amount = _q2(Decimal(str(amount)))
        if credit_amount <= 0:
            raise ValueError("SMS top-up amount must be positive.")
        if segments <= 0 and unit_price > 0:
            segments = int(credit_amount // unit_price)
    else:
        if segments <= 0:
            raise ValueError("SMS top-up segments must be positive.")
        credit_amount = _q2(Decimal(segments) * unit_price)

    tx_key = idempotency_key or None
    reference = (reference or "").strip()

    with transaction.atomic():
        if tx_key and SMSTransaction.objects.filter(idempotency_key=tx_key).exists():
            return TenantSMSWallet.objects.get(tenant=tenant)

        wallet, _ = TenantSMSWallet.objects.select_for_update().get_or_create(
            tenant=tenant
        )
        if (
            not tx_key
            and reference
            and SMSTransaction.objects.filter(
                tenant=tenant,
                tx_type=SMSTransaction.TransactionType.TOPUP,
                provider_reference__iexact=reference,
            ).exists()
        ):
            raise ValueError(
                f"Top-up reference '{reference}' has already been credited to this school."
            )
        amt_before = wallet.balance_amount
        wallet.balance_amount = _q2(amt_before + credit_amount)
        if amount is not None and unit_price > 0:
            wallet.balance_segments = int(wallet.balance_amount // unit_price)
        else:
            wallet.balance_segments += int(segments)
        wallet.save(update_fields=["balance_segments", "balance_amount", "updated_at"])

        if not tx_key:
            tx_key = f"topup:{tenant.pk}:{uuid4().hex}"

        SMSTransaction.objects.create(
            tenant=tenant,
            tx_type=SMSTransaction.TransactionType.TOPUP,
            status=SMSTransaction.Status.POSTED,
            segments=int(segments),
            balance_after=wallet.balance_segments,
            amount=credit_amount,
            balance_amount_before=amt_before,
            balance_amount_after=wallet.balance_amount,
            unit_price_charged=unit_price,
            provider_unit_cost=pricing.provider_unit_cost,
            idempotency_key=tx_key,
            provider_reference=reference,
            created_by=created_by,
        )

    record_platform_event(
        action="sms_wallet_topup",
        tenant_schema=tenant.schema_name,
        detail=(
            f"Credited SMS wallet +{credit_amount} {wallet.currency} "
            f"(+{segments} segments)."
        ),
        operator=created_by,
        metadata={
            "segments": segments,
            "amount": str(credit_amount),
            "reference": reference,
            "balance_amount_after": str(wallet.balance_amount),
        },
    )
    return wallet


def reserve(
    tenant: Tenant,
    segments: int,
    *,
    recipient_count: int = 1,
    segments_per_recipient: int | None = None,
    encoding: str = "GSM-7",
    message_length: int = 0,
    delivery_ids=None,
    idempotency_key: str,
    created_by: str = "system",
) -> TenantSMSWallet:
    """
    Atomically reserve prepaid SMS funds/segments using row locking (`select_for_update`).
    Prevents negative balances and duplicate deductions via unique `idempotency_key`.
    """
    if segments <= 0:
        raise ValueError("SMS reservation segments must be positive.")

    pricing = active_sms_pricing()
    unit_price = pricing.selling_price_per_segment or Decimal("0.0400")
    unit_cost = pricing.provider_unit_cost or Decimal("0.00000")
    charge_amount = _q2(Decimal(segments) * unit_price)
    total_provider_cost = (Decimal(segments) * unit_cost).quantize(Decimal("0.0001"))

    with transaction.atomic():
        if SMSTransaction.objects.filter(idempotency_key=idempotency_key).exists():
            return TenantSMSWallet.objects.get(tenant=tenant)

        wallet, _ = TenantSMSWallet.objects.select_for_update().get_or_create(
            tenant=tenant
        )
        if wallet.balance_segments < segments or wallet.balance_amount < charge_amount:
            raise InsufficientSMSBalanceError(
                f"Insufficient prepaid SMS balance: GHS {wallet.balance_amount:.2f} "
                f"({wallet.balance_segments} segments) available; GHS {charge_amount:.2f} "
                f"({segments} segments) required."
            )

        amt_before = wallet.balance_amount
        wallet.balance_segments -= segments
        wallet.balance_amount = _q2(amt_before - charge_amount)
        wallet.save(update_fields=["balance_segments", "balance_amount", "updated_at"])

        SMSTransaction.objects.create(
            tenant=tenant,
            tx_type=SMSTransaction.TransactionType.RESERVE,
            status=SMSTransaction.Status.RESERVED,
            segments=-segments,
            balance_after=wallet.balance_segments,
            amount=-charge_amount,
            balance_amount_before=amt_before,
            balance_amount_after=wallet.balance_amount,
            recipient_count=recipient_count,
            segments_per_recipient=segments_per_recipient or segments,
            encoding=encoding,
            message_length=message_length,
            unit_price_charged=unit_price,
            provider_unit_cost=unit_cost,
            total_provider_cost=total_provider_cost,
            idempotency_key=idempotency_key,
            delivery_ids=delivery_ids or [],
            created_by=created_by,
        )
    return wallet


def finalize(
    tenant: Tenant,
    segments: int,
    *,
    idempotency_key: str,
    provider_reference: str = "",
    reserve_key: str | None = None,
) -> TenantSMSWallet:
    """Finalize a reserved SMS charge after SMSOnlineGH accepts the message."""
    with transaction.atomic():
        if SMSTransaction.objects.filter(idempotency_key=idempotency_key).exists():
            return TenantSMSWallet.objects.filter(tenant=tenant).first()

        wallet, _ = TenantSMSWallet.objects.select_for_update().get_or_create(
            tenant=tenant
        )
        reserved_tx = (
            SMSTransaction.objects.filter(tenant=tenant, idempotency_key=reserve_key).first()
            if reserve_key
            else None
        )
        if reserved_tx and reserved_tx.status == SMSTransaction.Status.RESERVED:
            reserved_tx.status = SMSTransaction.Status.POSTED
            reserved_tx.provider_reference = provider_reference or reserved_tx.provider_reference
            reserved_tx.save(update_fields=["status", "provider_reference"])

        SMSTransaction.objects.create(
            tenant=tenant,
            tx_type=SMSTransaction.TransactionType.FINALIZE,
            status=SMSTransaction.Status.POSTED,
            segments=0,
            balance_after=wallet.balance_segments,
            amount=Decimal("0.00"),
            balance_amount_before=wallet.balance_amount,
            balance_amount_after=wallet.balance_amount,
            unit_price_charged=(
                reserved_tx.unit_price_charged if reserved_tx else Decimal("0.0000")
            ),
            provider_unit_cost=(
                reserved_tx.provider_unit_cost if reserved_tx else Decimal("0.00000")
            ),
            idempotency_key=idempotency_key,
            provider_reference=provider_reference,
            related_transaction=reserved_tx,
        )
    return wallet


def refund(
    tenant: Tenant,
    segments: int,
    *,
    idempotency_key: str,
    provider_reference: str = "",
    reserve_key: str | None = None,
    provider_billed_on_failure: bool = False,
    reason: str = "",
    created_by: str = "system",
) -> TenantSMSWallet:
    """
    Reverse or refund an SMS charge without deleting historical rows.
    Honors provider_billed_on_failure policy unless an admin explicitly overrides.
    """
    if segments <= 0:
        raise ValueError("SMS refund segments must be positive.")

    pricing = active_sms_pricing()

    with transaction.atomic():
        if SMSTransaction.objects.filter(idempotency_key=idempotency_key).exists():
            return TenantSMSWallet.objects.get(tenant=tenant)

        wallet, _ = TenantSMSWallet.objects.select_for_update().get_or_create(
            tenant=tenant
        )
        reserved_tx = (
            SMSTransaction.objects.filter(tenant=tenant, idempotency_key=reserve_key).first()
            if reserve_key
            else None
        )

        if provider_billed_on_failure and pricing.charge_on_provider_billed_failure:
            # Provider charged SUKORA despite carrier failure: record failed outcome, no credit back.
            if reserved_tx:
                reserved_tx.status = SMSTransaction.Status.POSTED
                reserved_tx.save(update_fields=["status"])
            SMSTransaction.objects.create(
                tenant=tenant,
                tx_type=SMSTransaction.TransactionType.FINALIZE,
                status=SMSTransaction.Status.FAILED,
                segments=0,
                balance_after=wallet.balance_segments,
                amount=Decimal("0.00"),
                balance_amount_before=wallet.balance_amount,
                balance_amount_after=wallet.balance_amount,
                idempotency_key=idempotency_key,
                provider_reference=provider_reference,
                related_transaction=reserved_tx,
                notes=reason or "Provider billed despite carrier delivery failure.",
                created_by=created_by,
            )
            return wallet

        unit_price = (
            reserved_tx.unit_price_charged
            if reserved_tx and reserved_tx.unit_price_charged > 0
            else (pricing.selling_price_per_segment or Decimal("0.0400"))
        )
        refund_amount = (
            abs(reserved_tx.amount)
            if reserved_tx and reserved_tx.amount < 0 and abs(reserved_tx.segments) == segments
            else _q2(Decimal(segments) * unit_price)
        )

        amt_before = wallet.balance_amount
        wallet.balance_segments += segments
        wallet.balance_amount = _q2(amt_before + refund_amount)
        wallet.save(update_fields=["balance_segments", "balance_amount", "updated_at"])

        if reserved_tx and reserved_tx.status == SMSTransaction.Status.RESERVED:
            reserved_tx.status = SMSTransaction.Status.REVERSED
            reserved_tx.save(update_fields=["status"])

        SMSTransaction.objects.create(
            tenant=tenant,
            tx_type=(
                SMSTransaction.TransactionType.REVERSAL
                if reserved_tx
                else SMSTransaction.TransactionType.REFUND
            ),
            status=SMSTransaction.Status.POSTED,
            segments=segments,
            balance_after=wallet.balance_segments,
            amount=refund_amount,
            balance_amount_before=amt_before,
            balance_amount_after=wallet.balance_amount,
            unit_price_charged=unit_price,
            idempotency_key=idempotency_key,
            provider_reference=provider_reference,
            related_transaction=reserved_tx,
            notes=reason,
            created_by=created_by,
        )
    return wallet
