"""Mobile money fee payments through a school's own Paystack account (D53).

Each school's secret key is a server setting, never stored in the database:
``PAYSTACK_SECRET_KEY_<SCHEMA>`` with several schools, ``PAYSTACK_SECRET_KEY``
with one. A payment is entered in the fee ledger only after this server has
asked Paystack about it and the amount matches.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlsplit

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from .models import OnlinePayment
from .services import account_for, record_online_payment

logger = logging.getLogger(__name__)

API_URL = "https://api.paystack.co"
TIMEOUT_SECONDS = 15
SMALLEST_AMOUNT = Decimal("1.00")
STARTS_PER_HOUR = 5
Status = OnlinePayment.Status
FINAL = (Status.PAID, Status.TEST)


class ProviderUnavailable(Exception):
    """Paystack could not be asked, or did not give a usable answer."""


def env_name():
    """The server setting that holds this school's secret key."""
    if not getattr(settings, "TENANCY_ENABLED", False):
        return "PAYSTACK_SECRET_KEY"
    schema = getattr(connection, "schema_name", "") or ""
    return "PAYSTACK_SECRET_KEY_" + re.sub(r"[^A-Z0-9]", "_", schema.upper())


def secret_key():
    # No shared fallback with several schools: money must reach the right one.
    return os.getenv(env_name(), "").strip()


def is_configured():
    return bool(secret_key())


def is_test_key():
    return secret_key().startswith("sk_test_")


def _call(method, path, **kwargs):
    key = secret_key()
    if not key:
        raise ProviderUnavailable("No Paystack key is set.")
    try:
        response = requests.request(
            method,
            f"{API_URL}{path}",
            headers={"Authorization": f"Bearer {key}"},
            timeout=TIMEOUT_SECONDS,
            **kwargs,
        )
        body = response.json()
    except (requests.RequestException, ValueError) as error:
        logger.warning("Paystack did not answer: %s", type(error).__name__)
        raise ProviderUnavailable("Paystack did not answer.") from error
    data = body.get("data") if isinstance(body, dict) else None
    if not response.ok or not body.get("status") or not isinstance(data, dict):
        logger.warning("Paystack refused a request with code %s", response.status_code)
        raise ProviderUnavailable("Paystack refused the request.")
    return data


def _pesewas(amount):
    return int(amount * 100)


def _checkout_url(url):
    parts = urlsplit(url or "")
    host = parts.hostname or ""
    if parts.scheme == "https" and (
        host == "paystack.com" or host.endswith(".paystack.com")
    ):
        return url
    raise ProviderUnavailable("Paystack sent an unexpected address.")


def _amount(raw, owing):
    try:
        amount = Decimal(str(raw).strip())
        valid = amount.is_finite() and amount == amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        valid = False
    if not valid or amount < SMALLEST_AMOUNT:
        raise ValidationError("Enter an amount of at least GH₵1.")
    if amount > owing:
        raise ValidationError(f"You can pay up to GH₵{owing:,.2f}, the amount owed.")
    return amount


def start(student, raw_amount, *, phone, host, callback_url):
    """Open a Paystack checkout. Return ``(online_payment, checkout_url)``."""
    if not is_configured():
        raise ValidationError("This school does not take payments online.")
    owing = account_for(student).owing
    if owing <= 0:
        raise ValidationError("Nothing is owed for this child.")
    amount = _amount(raw_amount, owing)
    hour_ago = timezone.now() - timedelta(hours=1)
    if (
        OnlinePayment.objects.filter(student=student, created_at__gte=hour_ago).count()
        >= STARTS_PER_HOUR
    ):
        raise ValidationError("Too many payments started. Try again in an hour.")

    reference = f"SKR-{uuid.uuid4().hex}"
    online = OnlinePayment.objects.create(
        student=student, phone_number=phone, amount=amount, reference=reference
    )
    # Paystack needs an email address; parents have none on record.
    domain = host.split(":")[0]
    if "." not in domain:
        domain = "example.com"
    try:
        data = _call(
            "POST",
            "/transaction/initialize",
            json={
                "email": f"fees.{reference.lower()}@{domain}",
                "amount": _pesewas(amount),
                "currency": "GHS",
                "channels": ["mobile_money"],
                "reference": reference,
                "callback_url": callback_url,
            },
        )
        url = _checkout_url(data.get("authorization_url"))
    except ProviderUnavailable:
        online.status = Status.FAILED
        online.note = "The checkout could not be opened."
        online.save(update_fields=["status", "note", "updated_at"])
        raise ValidationError(
            "Paystack could not be reached. No money was taken. Please try again."
        )
    return online, url


def _matches(online, data):
    """Whether Paystack's confirmed payment is the one we asked for."""
    expected = _pesewas(online.amount)
    # Some accounts add Paystack's fee to what the parent pays.
    asked = data.get("requested_amount") or data.get("amount")
    paid = data.get("amount")
    return (
        data.get("reference") == online.reference
        and data.get("currency") == "GHS"
        and asked == expected
        and isinstance(paid, int)
        and paid >= expected
    )


def confirm(online):
    """Ask Paystack about one payment and record it if the money arrived."""
    if online.status in FINAL:
        return online
    data = _call("GET", f"/transaction/verify/{quote(online.reference, safe='')}")
    provider_status = str(data.get("status", ""))[:30]
    with transaction.atomic():
        row = OnlinePayment.objects.select_for_update().get(pk=online.pk)
        if row.status in FINAL:
            return row
        row.provider_status = provider_status
        row.checked_at = timezone.now()
        row.note = ""
        if provider_status != "success":
            row.status = (
                Status.FAILED
                if provider_status in ("failed", "reversed")
                else Status.PENDING
            )
        elif not _matches(row, data):
            row.status = Status.REVIEW
            row.note = "Paystack's amount or currency differs. Check the dashboard."
        elif data.get("domain") == "test" or is_test_key():
            # Test money must never reach the school's books.
            row.status = Status.TEST
        else:
            row.payment = record_online_payment(
                row.student,
                amount=row.amount,
                reference=row.reference,
                submission_key=row.pk,
                payer_name="Parent",
            )
            row.status = Status.PAID
        row.save(
            update_fields=[
                "status",
                "provider_status",
                "note",
                "payment",
                "checked_at",
                "updated_at",
            ]
        )
    return row


def signature_is_valid(body, signature):
    key = secret_key()
    if not key or not signature:
        return False
    expected = hmac.new(key.encode(), body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def handle_notice(body, signature):
    """Act on a webhook from Paystack. Return the HTTP status to answer with."""
    if not is_configured():
        return 404
    if not signature_is_valid(body, signature):
        return 401
    try:
        notice = json.loads(body)
        event = notice.get("event")
        reference = str((notice.get("data") or {}).get("reference", ""))
    except (ValueError, AttributeError):
        return 400
    if event != "charge.success":
        return 200
    online = OnlinePayment.objects.filter(reference=reference[:64]).first()
    if online is None:
        return 200
    try:
        # The notice only says where to look; confirm() asks Paystack itself.
        confirm(online)
    except ProviderUnavailable:
        return 503
    return 200
