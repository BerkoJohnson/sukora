from __future__ import annotations

import logging
import re
from typing import Sequence
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django_pgschemas.schema import get_current_schema

from core.models import (
    Exeat,
    ExeatMovement,
    HouseMaster,
    ParentConversation,
    SMSConfiguration,
    SMSDelivery,
    SchoolConfiguration,
)
from core.services.sms_optout import (
    guardian_has_active_student_link,
    opted_out_numbers,
)
from tenancy.entitlements import quota_guard, sms_quota_allows

logger = logging.getLogger(__name__)
GUARDIAN_AUDIENCE = "guardian"
HOUSEMASTER_AUDIENCE = "housemaster"
GSM_03_38_BASIC = (
    "@\u00a3$\u00a5\u00e8\u00e9\u00f9\u00ec\u00f2\u00c7\n\u00d8\u00f8\r"
    "\u00c5\u00e5\u0394_\u03a6\u0393\u039b\u03a9\u03a0\u03a8\u03a3\u0398\u039e"
    "\u00c6\u00e6\u00df\u00c9 !\"#\u00a4%&'()*+,-./0123456789:;<=>?"
    "\u00a1ABCDEFGHIJKLMNOPQRSTUVWXYZ\u00c4\u00d6\u00d1\u00dc\u00a7\u00bf"
    "abcdefghijklmnopqrstuvwxyz\u00e4\u00f6\u00f1\u00fc\u00e0"
)
GSM_03_38_EXTENDED = "\f^{}\\[~]|\u20ac"


def detect_sms_encoding(message: str) -> str:
    """Return 'GSM-7' when every character belongs to the GSM alphabet, else 'UCS-2'."""
    if all(character in GSM_03_38_BASIC for character in message):
        return "GSM-7"
    return "UCS-2"


def sms_segment_count(message: str) -> int:
    """Return the standard GSM-7 or UCS-2 segment count for a message."""
    if detect_sms_encoding(message) == "GSM-7":
        septets = sum(
            2 if character in GSM_03_38_EXTENDED else 1 for character in message
        )
        return 1 if septets <= 160 else (septets + 152) // 153

    code_units = len(message.encode("utf-16-be")) // 2
    return 1 if code_units <= 70 else (code_units + 66) // 67


def _school_short_name() -> str:
    """Return the school's short display name for SMS message text."""
    configuration = SchoolConfiguration.get_solo()
    raw = (configuration.short_name or configuration.name or "ATSEC").strip()
    # Keep the message prefix short and safe for the GSM 03.38 alphabet.
    sanitized = re.sub(r"[^A-Za-z0-9]", "", raw)[:11]
    return sanitized.upper() if sanitized else "EDENSYS"


def _sms_sender_id() -> str:
    """Resolve the approved SMS sender ID.

    The deployment-level ``SMS_SENDER_ID`` is the approved value maintained by
    Eden Sys. The school short name is only a fallback when no sender has been
    configured. Both paths are normalised to the GSM 03.38 alphanumeric sender
    format (maximum 11 characters).
    """
    configured = (getattr(settings, "SMS_SENDER_ID", "") or "").strip()
    if not configured:
        configuration = SchoolConfiguration.get_solo()
        configured = (configuration.short_name or configuration.name or "ATSEC").strip()

    sanitized = re.sub(r"[^A-Za-z0-9]", "", configured)[:11].upper()
    sender = sanitized or "EDENSYS"
    if configured.upper() != sender:
        logger.warning(
            "SMS sender ID %r was normalised to %r",
            configured,
            sender,
        )
    return sender


def normalize_phone_number(value: str | None) -> str:
    """Return the number in full international form, or "" when it cannot be one.

    Excel drops the 0 at the start of a number, so nine digits that could be a
    Ghana number are read as one.
    """
    if not value:
        return ""

    digits = "".join(
        character for character in str(value).strip() if character.isdigit()
    )
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = f"233{digits[1:]}"
    elif digits.startswith("2330") and len(digits) == 13:
        digits = f"233{digits[4:]}"
    elif len(digits) == 9 and digits[0] in "235":
        digits = f"233{digits}"
    if not 9 <= len(digits) <= 15:
        return ""
    return f"+{digits}"


def _housemaster_recipients(exeat: Exeat) -> list[tuple[str, str, str]]:
    if not exeat.student_id or not exeat.student.house_id:
        return []

    housemasters = HouseMaster.objects.filter(
        house_id=exeat.student.house_id,
        is_senior_housemaster=False,
    ).order_by("full_name")
    recipients = []
    for housemaster in housemasters:
        phone = normalize_phone_number(housemaster.phone_number)
        if phone:
            recipients.append((housemaster.full_name, phone, HOUSEMASTER_AUDIENCE))
    return recipients


def _guardian_recipients(exeat: Exeat) -> list[tuple[str, str, str]]:
    if not exeat.student_id or not exeat.student.guardian_id:
        return []

    guardian = exeat.student.guardian
    if not guardian_has_active_student_link(guardian):
        return []

    recipients = []
    for label, number in (
        ("Guardian", guardian.phone_number),
        ("Guardian alternate", guardian.alt_phone_number),
    ):
        normalized = normalize_phone_number(number)
        if normalized:
            recipients.append(
                (f"{guardian.full_name} ({label})", normalized, GUARDIAN_AUDIENCE)
            )
    return recipients


def _conversation_for_exeat(
    exeat: Exeat,
    *,
    guardian=None,
) -> ParentConversation | None:
    """Return the guardian SMS thread for an exeat, creating it when needed.

    All guardian messages about one exeat share a single conversation, while
    housemaster alert copies remain outside the parent thread. If the calendar
    is unavailable the SMS is still queued; the missing audit link is logged
    rather than blocking an operational notification.
    """

    guardian = guardian or (exeat.student.guardian if exeat.student_id else None)
    if guardian is None:
        return None

    from core.services.calendar_guard import (
        assert_active_term,
        get_active_academic_term,
    )
    from django.core.exceptions import ValidationError

    try:
        term = (
            assert_active_term(exeat.academic_term)
            if exeat.academic_term_id
            else get_active_academic_term(exeat.student)
        )
        conversation, _ = ParentConversation.objects.get_or_create(
            student=exeat.student,
            guardian=guardian,
            academic_term=term,
            channel=ParentConversation.Channel.SMS,
            summary=f"Exeat {exeat.exeat_number}",
            defaults={
                "recorded_by": exeat.created_by,
                "contact_phone": guardian.phone_number,
                "notes": (
                    f"Automated SMS thread for exeat {exeat.exeat_number} "
                    f"({exeat.get_exeat_type_display()})."
                ),
            },
        )
    except ValidationError:
        logger.warning(
            "SMS for exeat %s will not be linked to a parent conversation "
            "because no active academic term is available",
            exeat.pk,
        )
        return None
    return conversation


def _left_with(exeat: Exeat) -> str:
    """The words after "has left school", from the gate record (D46)."""
    movement = ExeatMovement.objects.filter(exeat_id=exeat.pk).first()
    if movement is None or not movement.handover_kind:
        return ""
    if movement.handover_kind == ExeatMovement.Handover.ALONE:
        return " on their own"
    return f" with {movement.collector_name}"


def build_exeat_event_message(
    exeat: Exeat,
    event_type: str,
    *,
    audience: str = GUARDIAN_AUDIENCE,
    decision_link: str = "",
) -> str:
    if audience == GUARDIAN_AUDIENCE:
        guardian_name = (
            exeat.student.guardian.full_name or "Guardian"
        ).strip() or "Guardian"
        student_name = exeat.student.full_name
        short_name = _school_short_name()
        school_zone = ZoneInfo(getattr(settings, "SMS_TIME_ZONE", settings.TIME_ZONE))
        return_by = timezone.localtime(
            exeat.expected_return, school_zone
        ).strftime("%d %b %Y %H:%M")
        guardian_messages = {
            SMSDelivery.EventType.REQUESTED: (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' is awaiting school approval."
            ),
            SMSDelivery.EventType.APPROVED: (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' leave is approved. Return by {return_by}."
            ),
            SMSDelivery.EventType.REJECTED: (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' leave request was not approved."
            ),
            SMSDelivery.EventType.DEPARTURE: (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' has left school"
                f"{_left_with(exeat)}. Return by {return_by}."
            ),
            SMSDelivery.EventType.RETURN: (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' has returned to school."
            ),
            SMSDelivery.EventType.OVERDUE: (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' has not returned on time. "
                "Please contact the school."
            ),
            SMSDelivery.EventType.CANCELLED: (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' leave pass was cancelled. "
                "Student remains on campus."
            ),
        }
        if event_type == SMSDelivery.EventType.RESCHEDULED:
            leaves_at = timezone.localtime(
                exeat.expected_departure, school_zone
            ).strftime("%d %b %Y %H:%M")
            record = (
                "leave request"
                if exeat.status == Exeat.Status.PENDING
                else "approved leave"
            )
            guardian_messages[event_type] = (
                f"{short_name}: Dear {guardian_name}, Your ward '{student_name}' {record} "
                f"has new dates. Leaves {leaves_at}. Return by {return_by}."
            )
        try:
            message = guardian_messages[event_type]
        except KeyError as error:
            raise ValueError(f"Unsupported exeat SMS event: {event_type}") from error
        if event_type == SMSDelivery.EventType.REJECTED:
            rejection_reason = (exeat.approval_remarks or "").strip()
            if rejection_reason:
                message = f"{message} Reason: {rejection_reason}"
            else:
                message = f"{message} Please contact the school."
        # Only the primary guardian's request copy carries the consent link.
        if event_type == SMSDelivery.EventType.REQUESTED:
            if decision_link:
                message = f"{message}\nConsent or decline consent: {decision_link}"
            else:
                message = (
                    f"{message}\nPlease ask the primary guardian or contact the "
                    "school to respond."
                )
        return message

    event_messages = {
        SMSDelivery.EventType.REQUESTED: "Exeat request submitted",
        SMSDelivery.EventType.APPROVED: "Exeat approved",
        SMSDelivery.EventType.REJECTED: "Exeat request rejected",
        SMSDelivery.EventType.DEPARTURE: "Student departed campus",
        SMSDelivery.EventType.RETURN: "Student returned to campus",
        SMSDelivery.EventType.OVERDUE: "Exeat overdue: student has not returned",
        SMSDelivery.EventType.CANCELLED: "Exeat cancelled: student remains on campus",
        SMSDelivery.EventType.RESCHEDULED: "Exeat moved to new dates",
    }
    try:
        prefix = event_messages[event_type]
    except KeyError as error:
        raise ValueError(f"Unsupported exeat SMS event: {event_type}") from error

    sms_timezone = ZoneInfo(getattr(settings, "SMS_TIME_ZONE", settings.TIME_ZONE))
    local_time = timezone.localtime(timezone.now(), sms_timezone)
    return (
        f"{prefix}: {exeat.student.full_name} (ref {exeat.exeat_number}). "
        f"{local_time:%d %b %Y %H:%M}."
    )


def get_exeat_sms_targets(
    exeat: Exeat,
    event_type: str,
) -> list[tuple[str, str, str]]:
    if event_type not in SMSDelivery.EventType.values:
        raise ValueError(f"Unsupported exeat SMS event: {event_type}")

    recipients = _guardian_recipients(exeat)
    recipients.extend(_housemaster_recipients(exeat))

    withheld = opted_out_numbers(
        phone_number for _name, phone_number, _audience in recipients
    )

    deduped: list[tuple[str, str, str]] = []
    seen_numbers = set()
    for name, number, audience in recipients:
        if number in withheld:
            continue
        if number not in seen_numbers:
            seen_numbers.add(number)
            deduped.append((name, number, audience))
    return deduped


def enqueue_exeat_event_sms(
    exeat: Exeat,
    event_type: str,
    *,
    occurrence_key: str = "",
    decision_link: str = "",
) -> list[SMSDelivery]:
    from core.services.whatsapp import enqueue_exeat_event_whatsapp

    enqueue_exeat_event_whatsapp(
        exeat,
        event_type,
        occurrence_key=occurrence_key,
        decision_link=decision_link,
    )
    if not SMSConfiguration.is_enabled():
        return []

    recipients = get_exeat_sms_targets(exeat, event_type)
    deliveries = []
    tenant_schema = None
    if settings.TENANCY_ENABLED:
        schema = get_current_schema()
        tenant_schema = getattr(schema, "schema_name", None) if schema else None
        if not tenant_schema or tenant_schema == "public":
            raise RuntimeError("SMS deliveries must be queued inside a school tenant.")
    conversation = _conversation_for_exeat(exeat)
    primary_guardian_phone = normalize_phone_number(
        exeat.student.guardian.phone_number
        if exeat.student_id and exeat.student.guardian_id
        else ""
    )
    for recipient_name, phone_number, audience in recipients:
        dedupe_key = f"{event_type}:{exeat.pk}:{phone_number}:{occurrence_key}"
        existing = SMSDelivery.objects.filter(dedupe_key=dedupe_key).first()
        if existing is not None:
            if (
                audience == GUARDIAN_AUDIENCE
                and conversation is not None
                and existing.conversation_id is None
            ):
                existing.conversation = conversation
                existing.save(update_fields=["conversation", "updated_at"])
            deliveries.append(existing)
            continue
        recipient_decision_link = (
            decision_link
            if audience == GUARDIAN_AUDIENCE
            and phone_number == primary_guardian_phone
            else ""
        )
        message = build_exeat_event_message(
            exeat,
            event_type,
            audience=audience,
            decision_link=recipient_decision_link,
        )
        quota_exhausted = False
        delivery = None
        created = False
        with transaction.atomic():
            # Serialize the monthly-SMS check with the row that consumes budget.
            with quota_guard("max_sms_monthly", schema_name=tenant_schema):
                if not sms_quota_allows(
                    sms_segment_count(message),
                    schema_name=tenant_schema,
                ):
                    logger.warning(
                        "SMS delivery for exeat %s was not queued because the "
                        "tenant monthly SMS limit was reached",
                        exeat.pk,
                    )
                    quota_exhausted = True
                else:
                    delivery, created = SMSDelivery.objects.get_or_create(
                        dedupe_key=dedupe_key,
                        defaults={
                            "exeat": exeat,
                            "conversation": (
                                conversation
                                if audience == GUARDIAN_AUDIENCE
                                else None
                            ),
                            "event_type": event_type,
                            "recipient_name": recipient_name,
                            "phone_number": phone_number,
                            "message": message,
                            "message_length": len(message),
                            "status": SMSDelivery.Status.QUEUED,
                        },
                    )
        if quota_exhausted:
            from core.services.sms_alerts import notify_sms_quota_exhausted

            notify_sms_quota_exhausted()
            continue
        deliveries.append(delivery)
        if created:
            transaction.on_commit(
                lambda delivery_id=delivery.pk, schema=tenant_schema: enqueue_sms_delivery_task(
                    delivery_id, tenant_schema=schema
                )
            )
    return deliveries


def enqueue_not_reported_sms(student, *, check_id) -> str:
    """Tell the main guardian their boarder is not back, once a day (D47).

    Returns what happened: ``queued``, ``already``, ``no_number``, ``opted_out``
    or ``quota``.
    """
    guardian = student.guardian
    phone = normalize_phone_number(guardian.phone_number if guardian else "")
    if not phone:
        return "no_number"
    if phone in opted_out_numbers([phone]):
        return "opted_out"
    tenant_schema = None
    if settings.TENANCY_ENABLED:
        schema = get_current_schema()
        tenant_schema = getattr(schema, "schema_name", None) if schema else None
        if not tenant_schema or tenant_schema == "public":
            raise RuntimeError("SMS deliveries must be queued inside a school tenant.")

    dedupe_key = (
        f"arrival:{check_id}:{student.pk}:{phone}:{timezone.localdate():%Y%m%d}"
    )
    if SMSDelivery.objects.filter(dedupe_key=dedupe_key).exists():
        return "already"
    guardian_name = (guardian.full_name or "").strip() or "Guardian"
    message = (
        f"{_school_short_name()}: Dear {guardian_name}, Your ward "
        f"'{student.full_name}' has not yet reported back to school. "
        "Please contact the school."
    )
    with transaction.atomic():
        with quota_guard("max_sms_monthly", schema_name=tenant_schema):
            if not sms_quota_allows(
                sms_segment_count(message), schema_name=tenant_schema
            ):
                return "quota"
            delivery, created = SMSDelivery.objects.get_or_create(
                dedupe_key=dedupe_key,
                defaults={
                    "event_type": SMSDelivery.EventType.NOT_REPORTED,
                    "recipient_name": guardian_name,
                    "phone_number": phone,
                    "message": message,
                    "message_length": len(message),
                    "status": SMSDelivery.Status.QUEUED,
                },
            )
    if not created:
        return "already"
    transaction.on_commit(
        lambda delivery_id=delivery.pk, schema=tenant_schema: enqueue_sms_delivery_task(
            delivery_id, tenant_schema=schema
        )
    )
    return "queued"


def enqueue_secondary_guardian_fallback(delivery: SMSDelivery) -> SMSDelivery | None:
    """Queue the second parent's exeat notice after primary delivery fails."""

    if delivery.fallback_for_id or not delivery.exeat_id:
        return None
    if delivery.event_type not in SMSDelivery.EventType.values:
        return None

    exeat = (
        Exeat.objects.select_related(
            "student__guardian",
            "student__secondary_guardian",
        )
        .filter(pk=delivery.exeat_id)
        .first()
    )
    if exeat is None:
        return None

    primary = exeat.student.guardian
    secondary = exeat.student.secondary_guardian
    if primary is None or secondary is None:
        return None
    if not guardian_has_active_student_link(primary) or not guardian_has_active_student_link(secondary):
        return None
    primary_phone = normalize_phone_number(primary.phone_number)
    secondary_phone = normalize_phone_number(secondary.phone_number)
    if (
        not primary_phone
        or not secondary_phone
        or delivery.phone_number != primary_phone
        or secondary_phone == primary_phone
    ):
        return None
    if secondary_phone in opted_out_numbers([secondary_phone]):
        logger.info(
            "SMS fallback for exeat %s was suppressed because the second parent "
            "has opted out",
            exeat.pk,
        )
        return None
    if not SMSConfiguration.is_enabled():
        return None

    existing = SMSDelivery.objects.filter(fallback_for=delivery).first()
    if existing is not None:
        return existing if existing.status != SMSDelivery.Status.FAILED else None

    primary_name = (primary.full_name or "Guardian").strip() or "Guardian"
    secondary_name = (secondary.full_name or "Guardian").strip() or "Guardian"
    message = delivery.message.replace(
        f"Dear {primary_name},",
        f"Dear {secondary_name},",
        1,
    )
    if delivery.event_type == SMSDelivery.EventType.REQUESTED:
        is_pending_unanswered = (
            exeat.status == Exeat.Status.PENDING
            and not exeat.guardian_decision
            and bool(
                exeat.guardian_decision_expires_at
                and exeat.guardian_decision_expires_at > timezone.now()
            )
        )
        if not is_pending_unanswered:
            message = "\n".join(
                line
                for line in message.splitlines()
                if not line.startswith(
                    ("Consent or decline consent:", "Please ask the primary guardian")
                )
            )
            message += (
                "\nPlease ask the primary guardian or contact the school to respond."
            )
    conversation = _conversation_for_exeat(exeat, guardian=secondary)
    tenant_schema = None
    if settings.TENANCY_ENABLED:
        schema = get_current_schema()
        tenant_schema = getattr(schema, "schema_name", None) if schema else None
        if not tenant_schema or tenant_schema == "public":
            raise RuntimeError("SMS fallbacks must be queued inside a school tenant.")

    dedupe_key = f"fallback:{delivery.pk}"
    with transaction.atomic():
        with quota_guard("max_sms_monthly", schema_name=tenant_schema):
            if not sms_quota_allows(
                sms_segment_count(message),
                schema_name=tenant_schema,
            ):
                logger.warning(
                    "SMS fallback for exeat %s was not queued because the tenant "
                    "monthly SMS limit was reached",
                    exeat.pk,
                )
                return None
            fallback, created = SMSDelivery.objects.get_or_create(
                dedupe_key=dedupe_key,
                defaults={
                    "exeat": exeat,
                    "conversation": conversation,
                    "fallback_for": delivery,
                    "event_type": delivery.event_type,
                    "recipient_name": f"{secondary.full_name} (Second parent)",
                    "phone_number": secondary_phone,
                    "message": message,
                    "message_length": len(message),
                    "status": SMSDelivery.Status.QUEUED,
                },
            )
    if created:
        transaction.on_commit(
            lambda delivery_id=fallback.pk, schema=tenant_schema: enqueue_sms_delivery_task(
                delivery_id,
                tenant_schema=schema,
            )
        )
    return fallback


def enqueue_sms_delivery_task(
    delivery_id: str,
    *,
    tenant_schema=None,
    force_immediate: bool = False,
) -> bool:
    from core.tasks import send_sms_delivery_task

    if settings.TENANCY_ENABLED:
        if not tenant_schema:
            schema = get_current_schema()
            tenant_schema = getattr(schema, "schema_name", None) if schema else None
        if not tenant_schema or tenant_schema == "public":
            raise RuntimeError(
                "SMS delivery tasks must be queued with a school tenant."
            )

    if (
        not force_immediate
        and getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
        and not getattr(settings, "BACKGROUND_JOBS_ENABLED", False)
        and getattr(settings, "SMS_DEFER_DISPATCH_IN_EAGER_MODE", False)
    ):
        logger.debug(
            "Deferred SMS delivery %s to periodic cron outbox dispatcher",
            delivery_id,
        )
        return True

    if (
        not force_immediate
        and not getattr(settings, "BACKGROUND_JOBS_ENABLED", False)
        and not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    ):
        SMSDelivery.objects.filter(pk=delivery_id).update(
            status=SMSDelivery.Status.QUEUE_FAILED,
            last_error="Queue dispatch unavailable: no background worker is configured.",
            updated_at=timezone.now(),
        )
        logger.error(
            "SMS delivery %s was not queued because background jobs are disabled",
            delivery_id,
        )
        return False

    try:
        if settings.TENANCY_ENABLED:
            send_sms_delivery_task.delay(
                str(delivery_id),
                tenant_schema=tenant_schema,
            )
        else:
            send_sms_delivery_task.delay(str(delivery_id))
        return True
    except Exception as error:
        logger.exception(
            "Could not queue SMS delivery %s; it remains in the outbox", delivery_id
        )
        SMSDelivery.objects.filter(pk=delivery_id).update(
            status=SMSDelivery.Status.QUEUE_FAILED,
            last_error=f"Queue dispatch failed: {error}",
            updated_at=timezone.now(),
        )
        return False


def send_bulk_sms(
    phone_numbers: Sequence[str],
    message: str,
    *,
    delivery_id: str | None = None,
) -> bool:
    def mark_delivery(delivery_id, status, last_error, provider_reference=""):
        if not delivery_id:
            return
        SMSDelivery.objects.filter(pk=delivery_id).update(
            status=status,
            last_error=last_error,
            provider_reference=provider_reference[:200],
            updated_at=timezone.now(),
        )

    cleaned_numbers = [
        normalized
        for number in phone_numbers
        if (normalized := normalize_phone_number(number))
    ]
    if not cleaned_numbers:
        logger.warning(
            "SMS was not sent because the recipient list contains no valid numbers"
        )
        return False
    if not SMSConfiguration.is_enabled():
        logger.warning("SMS was not sent because SMS dispatch is disabled")
        return False
    if not sms_quota_allows(
        len(cleaned_numbers) * sms_segment_count(message),
        exclude_delivery_id=delivery_id,
    ):
        logger.warning(
            "SMS was not sent because the tenant monthly SMS limit was reached"
        )
        return False

    api_key = getattr(settings, "SMS_ONLINE_GH_API_KEY", "")
    if not api_key:
        logger.error("SMS_ONLINE_GH_API_KEY is not configured; SMS was not sent")
        return False

    sender = _sms_sender_id()
    logger.info("Sending SMS with resolved sender ID %s", sender)
    payload = {
        "key": api_key,
        "text": message,
        "type": 0,
        "sender": sender,
        "to": ",".join(cleaned_numbers),
    }
    try:
        response = requests.post(
            "https://api.smsonlinegh.com/v5/message/sms/send",
            data=payload,
            headers={"Accept": "application/json"},
            timeout=getattr(settings, "SMS_HTTP_TIMEOUT", 10),
        )
        response.raise_for_status()
        data = response.json()
    except (requests.Timeout, requests.ConnectionError):
        logger.exception("SMSOnlineGH request failed")
        mark_delivery(
            delivery_id,
            SMSDelivery.Status.AMBIGUOUS,
            "AMBIGUOUS: network timeout or connection failure before provider acceptance was confirmed.",
        )
        return False
    except requests.RequestException as error:
        logger.exception("SMSOnlineGH request failed")
        status_code = getattr(getattr(error, "response", None), "status_code", None)
        if status_code is not None and 400 <= status_code < 500:
            mark_delivery(
                delivery_id,
                SMSDelivery.Status.FAILED,
                f"Provider rejected the request with HTTP {status_code}.",
            )
        else:
            mark_delivery(
                delivery_id,
                SMSDelivery.Status.AMBIGUOUS,
                "AMBIGUOUS: provider HTTP response was not confirmed.",
            )
        return False
    except ValueError:
        logger.exception("SMSOnlineGH returned invalid JSON")
        mark_delivery(
            delivery_id,
            SMSDelivery.Status.AMBIGUOUS,
            "AMBIGUOUS: provider response was invalid or could not be parsed.",
        )
        return False

    if not isinstance(data, dict):
        mark_delivery(
            delivery_id,
            SMSDelivery.Status.AMBIGUOUS,
            "AMBIGUOUS: provider response was not a JSON object.",
        )
        return False

    handshake = data.get("handshake")
    if not isinstance(handshake, dict):
        mark_delivery(
            delivery_id,
            SMSDelivery.Status.AMBIGUOUS,
            "AMBIGUOUS: provider response omitted a valid handshake object.",
        )
        return False

    if handshake.get("label") == "HSHK_OK":
        provider_ref = ""
        payload_data = data.get("data")
        if isinstance(payload_data, dict):
            batch_ref = payload_data.get("batch")
            if batch_ref is not None:
                provider_ref = str(batch_ref).strip()
            if not provider_ref:
                destinations = payload_data.get("destinations")
                if isinstance(destinations, list) and destinations:
                    first_destination = destinations[0]
                    if isinstance(first_destination, dict):
                        destination_ref = first_destination.get("id")
                        if destination_ref is not None:
                            provider_ref = str(destination_ref).strip()
        if not provider_ref:
            handshake_ref = handshake.get("id")
            if handshake_ref is not None:
                handshake_ref = str(handshake_ref).strip()
                if handshake_ref and handshake_ref != "0":
                    provider_ref = handshake_ref
        if delivery_id:
            SMSDelivery.objects.filter(pk=delivery_id).update(
                provider_reference=provider_ref[:200],
                last_error=(
                    ""
                    if provider_ref
                    else "AMBIGUOUS: provider accepted the request without a reference."
                ),
                status=(
                    SMSDelivery.Status.PROCESSING
                    if provider_ref
                    else SMSDelivery.Status.AMBIGUOUS
                ),
                updated_at=timezone.now(),
            )
        if delivery_id and not provider_ref:
            return False
        return True

    label = str(handshake.get("label") or "").strip()
    # Known provider acceptance is handled above. Rejection labels are not
    # established by repository evidence, so unexpected/missing labels remain
    # ambiguous until provider reconciliation can confirm them.
    if label and label.upper() in {"HSHK_AUTH_FAILED", "HSHK_BAD_REQUEST", "HSHK_INVALID"}:
        mark_delivery(
            delivery_id,
            SMSDelivery.Status.FAILED,
            f"Provider rejected the request: {label}",
        )
    else:
        mark_delivery(
            delivery_id,
            SMSDelivery.Status.AMBIGUOUS,
            f"AMBIGUOUS: provider returned an unrecognised handshake label: {label or 'missing'}.",
        )
    logger.error(
        "SMSOnlineGH rejected the request: %s %s",
        handshake.get("label"),
        data.get("error"),
    )
    return False


def send_sms(
    to_phone_number: str,
    message: str,
    *,
    delivery_id: str | None = None,
) -> bool:
    return send_bulk_sms(
        [to_phone_number],
        message,
        delivery_id=delivery_id,
    )
