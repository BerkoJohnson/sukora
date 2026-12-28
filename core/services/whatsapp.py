from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from datetime import datetime

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django_pgschemas.schema import get_current_schema

from core.models import (
    ClassYear,
    AuditEvent,
    Exeat,
    ExeatReconciliation,
    GroupSMSCampaign,
    Guardian,
    HouseMaster,
    SchoolConfiguration,
    SickBayVisit,
    Student,
    UserProfile,
    WhatsAppConfiguration,
    WhatsAppConversation,
    WhatsAppDelivery,
    WhatsAppHelpTopic,
    WhatsAppMessage,
)
from core.permissions import campus_filter_q
from core.services.school_levels import Cohort, cohort_q
from core.services.sms import normalize_phone_number
from schoolsystem.cache import cache_delete_now_and_on_commit

logger = logging.getLogger(__name__)

ACTIVE_STUDENT_STATUSES = (
    Student.EnrollmentStatus.ENROLLED,
    Student.EnrollmentStatus.APPROVED,
    Student.EnrollmentStatus.IN_PROGRESS,
)
_GREETING_OR_MENU_COMMANDS = frozenset(
    {
        "menu",
        "help",
        "hi",
        "hello",
        "hey",
        "start",
        "good morning",
        "good afternoon",
        "good evening",
        "options",
        "info",
    }
)
_OPT_OUT_COMMANDS = frozenset({"stop", "unsubscribe", "optout", "opt out", "cancel"})
_STAFF_ESCALATION_COMMANDS = frozenset({"0", "staff", "office", "human", "support"})
_MAX_INTERACTIVE_LIST_ROWS = 10

_EXEAT_EVENT_LABELS = {
    WhatsAppDelivery.EventType.REQUESTED: "awaiting approval",
    WhatsAppDelivery.EventType.APPROVED: "approved",
    WhatsAppDelivery.EventType.REJECTED: "not approved",
    WhatsAppDelivery.EventType.DEPARTURE: "departed school",
    WhatsAppDelivery.EventType.RETURN: "returned to school",
    WhatsAppDelivery.EventType.OVERDUE: "overdue",
    WhatsAppDelivery.EventType.CANCELLED: "cancelled",
    WhatsAppDelivery.EventType.RESCHEDULED: "moved to new dates",
}
_META_STATUS_MAP = {
    "sent": WhatsAppDelivery.Status.SENT,
    "delivered": WhatsAppDelivery.Status.DELIVERED,
    "read": WhatsAppDelivery.Status.READ,
    "failed": WhatsAppDelivery.Status.FAILED,
}
_DELIVERY_STATUS_ORDER = {
    WhatsAppDelivery.Status.QUEUED: 0,
    WhatsAppDelivery.Status.PROCESSING: 1,
    WhatsAppDelivery.Status.SENT: 2,
    WhatsAppDelivery.Status.FAILED: 2,
    WhatsAppDelivery.Status.DELIVERED: 3,
    WhatsAppDelivery.Status.READ: 4,
}


# Meta error codes for throttling and outages. Everything else in the 4xx range,
# such as a missing template or a rejected number, fails the same way every time.
_TRANSIENT_META_ERROR_CODES = frozenset(
    {1, 2, 4, 80007, 130429, 131000, 131016, 131048, 131056, 131057, 133004}
)


class WhatsAppAPIError(RuntimeError):
    """A sanitized error returned while sending a Cloud API message."""

    def __init__(self, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


WHATSAPP_NEEDS_REPLY_CACHE_KEY = "whatsapp_inbox:needs_reply_count"


def invalidate_whatsapp_needs_reply_cache() -> None:
    """Clear the cached sidebar badge count for pending parent WhatsApp messages."""
    cache_delete_now_and_on_commit(WHATSAPP_NEEDS_REPLY_CACHE_KEY)


def _active_school_schema() -> str:
    """Return the active school's schema name, or blank outside a school."""
    schema = get_current_schema()
    schema_name = getattr(schema, "schema_name", None) if schema else None
    return schema_name if schema_name and schema_name != "public" else ""


def school_schema_for_phone_number_id(phone_number_id: str) -> str:
    """Return the schema of the school that owns a Cloud API number, or blank."""
    phone_number_id = (phone_number_id or "").strip()
    if not phone_number_id:
        return ""
    tenant_map = getattr(settings, "WHATSAPP_PHONE_NUMBER_TENANT_MAP", {}) or {}
    if phone_number_id in tenant_map:
        return str(tenant_map[phone_number_id]).strip()
    if phone_number_id == (getattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "") or "").strip():
        return (getattr(settings, "WHATSAPP_TENANT_SCHEMA", "") or "").strip()
    return ""


def sender_phone_number_id() -> str:
    """Return the Cloud API number the active school sends from, or blank.

    Schools never share a number: a parent's reply goes to the school that owns
    the number, so sending from another school's number would expose the reply.
    """
    default_id = (getattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "") or "").strip()
    if not settings.TENANCY_ENABLED:
        return default_id
    schema_name = _active_school_schema()
    if not schema_name:
        return ""
    tenant_map = getattr(settings, "WHATSAPP_PHONE_NUMBER_TENANT_MAP", {}) or {}
    for phone_number_id, mapped_schema in tenant_map.items():
        if str(mapped_schema).strip() == schema_name:
            return str(phone_number_id).strip()
    if school_schema_for_phone_number_id(default_id) == schema_name:
        return default_id
    return ""


def is_whatsapp_available_for_current_tenant() -> bool:
    """Return True if the active school is entitled to WhatsApp and has a number."""
    if not settings.TENANCY_ENABLED:
        return True
    from tenancy.entitlements import feature_enabled

    schema_name = _active_school_schema()
    return bool(
        schema_name
        and sender_phone_number_id()
        and feature_enabled("guardian_communication", schema_name=schema_name)
    )


def whatsapp_configuration_errors() -> list[str]:
    required_settings = (
        "WHATSAPP_ACCESS_TOKEN",
        "WHATSAPP_APP_SECRET",
        "WHATSAPP_VERIFY_TOKEN",
        "WHATSAPP_GRAPH_API_VERSION",
        "WHATSAPP_EXEAT_TEMPLATE",
        "WHATSAPP_EXEAT_CONSENT_TEMPLATE",
        "WHATSAPP_NOTICE_TEMPLATE",
        "WHATSAPP_TEMPLATE_LANGUAGE",
    )
    errors = [
        f"Set {setting_name} in the server environment."
        for setting_name in required_settings
        if not (getattr(settings, setting_name, "") or "").strip()
    ]
    version = (getattr(settings, "WHATSAPP_GRAPH_API_VERSION", "") or "").strip()
    if version and not re.fullmatch(r"v\d+\.\d+", version):
        errors.append("WHATSAPP_GRAPH_API_VERSION must look like vNN.N.")
    if settings.TENANCY_ENABLED:
        from tenancy.entitlements import feature_enabled

        current_schema = _active_school_schema()
        if not current_schema:
            errors.append("WhatsApp must be configured within an active school tenant.")
        else:
            if not feature_enabled(
                "guardian_communication", schema_name=current_schema
            ):
                errors.append(
                    "WhatsApp requires the Guardian Communication entitlement."
                )
            if not sender_phone_number_id():
                errors.append("No WhatsApp number is assigned to this school.")
    elif not sender_phone_number_id():
        errors.append("Set WHATSAPP_PHONE_NUMBER_ID in the server environment.")
    return errors


def _pilot_tenant_schema() -> str | None:
    if not settings.TENANCY_ENABLED:
        return None
    from tenancy.entitlements import feature_enabled

    schema_name = _active_school_schema()
    if not schema_name:
        raise RuntimeError("WhatsApp deliveries must be queued inside a school tenant.")
    if not feature_enabled("guardian_communication", schema_name=schema_name):
        raise RuntimeError("WhatsApp requires the Guardian Communication entitlement.")
    return schema_name


def _enqueue_delivery(
    *,
    exeat: Exeat | None = None,
    campaign: GroupSMSCampaign | None = None,
    event_type: str,
    recipient_name: str,
    phone_number: str,
    template_name: str,
    parameters: list[str],
    dedupe_key: str,
) -> tuple[WhatsAppDelivery, bool]:
    delivery, created = WhatsAppDelivery.objects.get_or_create(
        dedupe_key=dedupe_key,
        defaults={
            "exeat": exeat,
            "campaign": campaign,
            "event_type": event_type,
            "recipient_name": recipient_name,
            "phone_number": phone_number,
            "template_name": template_name,
            "language_code": getattr(
                settings, "WHATSAPP_TEMPLATE_LANGUAGE", "en_US"
            ),
            "template_parameters": parameters,
        },
    )
    if created:
        defer_in_eager = (
            getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
            and not getattr(settings, "BACKGROUND_JOBS_ENABLED", False)
            and getattr(settings, "SMS_DEFER_DISPATCH_IN_EAGER_MODE", False)
        )
        if not defer_in_eager:
            from core.tasks import send_whatsapp_delivery_task

            schema_name = _pilot_tenant_schema()
            transaction.on_commit(
                lambda delivery_id=str(delivery.pk), schema=schema_name: (
                    send_whatsapp_delivery_task.apply_async(
                        args=[delivery_id],
                        kwargs={"tenant_schema": schema},
                    )
                ),
                # A broker outage must not undo the exeat or notice being saved.
                # The delivery stays queued for the periodic dispatch.
                robust=True,
            )
    return delivery, created


def _exeat_parameters(exeat: Exeat, name: str, event_type: str) -> list[str]:
    return [
        (name or "Parent").strip() or "Parent",
        exeat.student.full_name,
        _EXEAT_EVENT_LABELS[event_type],
        exeat.exeat_number,
        timezone.localtime(exeat.expected_return).strftime("%d %b %Y %H:%M"),
    ]


def _exeat_consent_parameters(
    exeat: Exeat,
    name: str,
    event_type: str,
    decision_link: str,
) -> list[str]:
    return [*_exeat_parameters(exeat, name, event_type), decision_link]


def whatsapp_consent_guardian(exeat: Exeat) -> Guardian | None:
    """Return the opted-in guardian eligible to receive a WhatsApp consent link."""
    if (
        not WhatsAppConfiguration.is_enabled()
        or not is_whatsapp_available_for_current_tenant()
    ):
        return None
    if not getattr(exeat, "student_id", None):
        return None
    student = exeat.student
    if student is None:
        return None
    for guardian in (student.guardian, student.secondary_guardian):
        if (
            guardian is not None
            and guardian.whatsapp_opt_in
            and normalize_phone_number(guardian.phone_number)
        ):
            return guardian
    return None


def enqueue_exeat_event_whatsapp(
    exeat: Exeat,
    event_type: str,
    *,
    occurrence_key: str = "",
    decision_link: str = "",
) -> list[WhatsAppDelivery]:
    if event_type not in _EXEAT_EVENT_LABELS:
        raise ValueError(f"Unsupported WhatsApp exeat event: {event_type}")
    if (
        not WhatsAppConfiguration.is_enabled()
        or not is_whatsapp_available_for_current_tenant()
    ):
        return []

    recipients: dict[str, str] = {}
    consent_phone = ""
    if exeat.student_id:
        student = (
            Student.objects.select_related(
                "guardian",
                "secondary_guardian",
            )
            .filter(pk=exeat.student_id)
            .first()
        )
        if student is not None:
            for guardian in (student.guardian, student.secondary_guardian):
                if guardian is None or not guardian.whatsapp_opt_in:
                    continue
                phone = normalize_phone_number(guardian.phone_number)
                if phone:
                    recipients.setdefault(phone, guardian.full_name)
                    if (
                        not consent_phone
                        and event_type == WhatsAppDelivery.EventType.REQUESTED
                        and decision_link
                    ):
                        consent_phone = phone
            if student.house_id:
                housemasters = HouseMaster.objects.filter(
                    house_id=student.house_id,
                    is_senior_housemaster=False,
                    user__profile__whatsapp_opt_in=True,
                ).select_related("user__profile")
                for housemaster in housemasters:
                    profile = housemaster.user.profile
                    phone = normalize_phone_number(profile.phone_number)
                    if phone:
                        recipients.setdefault(
                            phone,
                            housemaster.full_name
                            or housemaster.user.get_full_name()
                            or housemaster.user.get_username(),
                        )

    deliveries = []
    update_template = getattr(
        settings, "WHATSAPP_EXEAT_TEMPLATE", "school_exeat_update"
    )
    consent_template = getattr(
        settings, "WHATSAPP_EXEAT_CONSENT_TEMPLATE", "school_exeat_consent"
    )
    for phone, name in recipients.items():
        if consent_phone and phone == consent_phone:
            template_name = consent_template
            parameters = _exeat_consent_parameters(
                exeat, name, event_type, decision_link
            )
        else:
            template_name = update_template
            parameters = _exeat_parameters(exeat, name, event_type)
        delivery, _created = _enqueue_delivery(
            exeat=exeat,
            event_type=event_type,
            recipient_name=name,
            phone_number=phone,
            template_name=template_name,
            parameters=parameters,
            dedupe_key=(
                f"whatsapp:exeat:{event_type}:{exeat.pk}:{phone}:{occurrence_key}"
            ),
        )
        deliveries.append(delivery)
    return deliveries


def _group_campaign_students(campaign: GroupSMSCampaign):
    students = Student.objects.filter(
        status__in=(
            Student.EnrollmentStatus.ENROLLED,
            Student.EnrollmentStatus.APPROVED,
            Student.EnrollmentStatus.IN_PROGRESS,
        ),
    ).filter(
        Q(guardian__whatsapp_opt_in=True)
        | Q(secondary_guardian__whatsapp_opt_in=True)
    ).select_related("guardian", "secondary_guardian")
    if campaign.scope in (
        GroupSMSCampaign.Scope.HOUSE,
        GroupSMSCampaign.Scope.FORM_IN_HOUSE,
    ):
        students = students.filter(house=campaign.house)
    if campaign.scope in (
        GroupSMSCampaign.Scope.FORM,
        GroupSMSCampaign.Scope.FORM_IN_HOUSE,
    ):
        year = ClassYear.parse(campaign.form)
        if year is None:
            return students.none()
        students = students.filter(cohort_q(Cohort(*year.cohort)))
    elif campaign.scope != GroupSMSCampaign.Scope.ALL_STUDENTS:
        students = students.filter(residency=Student.ResidencyStatus.BOARDING)
    if campaign.campus_id:
        students = students.filter(
            campus_filter_q(
                campaign.campus, fallback_campus_lookups=("house__campus_id",)
            )
        )
    return students.order_by("full_name")


def enqueue_group_campaign_whatsapp(
    campaign: GroupSMSCampaign,
) -> list[WhatsAppDelivery]:
    if (
        campaign.status != GroupSMSCampaign.Status.APPROVED
        or not WhatsAppConfiguration.is_enabled()
        or not is_whatsapp_available_for_current_tenant()
    ):
        return []

    recipients: dict[str, str] = {}
    for student in _group_campaign_students(campaign):
        for guardian in (student.guardian, student.secondary_guardian):
            if guardian is None or not guardian.whatsapp_opt_in:
                continue
            phone = normalize_phone_number(guardian.phone_number)
            if phone:
                recipients.setdefault(
                    phone,
                    guardian.full_name or f"Guardian of {student.full_name}",
                )

    deliveries = []
    template_name = getattr(settings, "WHATSAPP_NOTICE_TEMPLATE", "school_notice")
    for phone, name in recipients.items():
        delivery, _created = _enqueue_delivery(
            campaign=campaign,
            event_type=WhatsAppDelivery.EventType.GROUP,
            recipient_name=name,
            phone_number=phone,
            template_name=template_name,
            parameters=[name, campaign.message],
            dedupe_key=f"whatsapp:group:{campaign.pk}:{phone}",
        )
        deliveries.append(delivery)
    return deliveries


def _template_text(value) -> str:
    """Put a template parameter on one line; Meta rejects line breaks and tabs."""
    return " ".join(str(value).split())


def _template_payload(delivery: WhatsAppDelivery) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": delivery.phone_number.lstrip("+"),
        "type": "template",
        "template": {
            "name": delivery.template_name,
            "language": {"code": delivery.language_code},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": _template_text(value)}
                        for value in delivery.template_parameters
                    ],
                }
            ],
        },
    }


def _post_whatsapp_payload(payload: dict) -> str:
    """Send a validated Cloud API JSON payload and return Meta's message ID."""
    errors = whatsapp_configuration_errors()
    if errors:
        raise WhatsAppAPIError("; ".join(errors))
    version = settings.WHATSAPP_GRAPH_API_VERSION.strip()
    phone_number_id = sender_phone_number_id()
    url = f"https://graph.facebook.com/{version}/{phone_number_id}/messages"
    try:
        response = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=15,
        )
    except requests.RequestException as error:
        raise WhatsAppAPIError("The WhatsApp Cloud API request failed.") from error
    if not response.ok:
        detail = ""
        try:
            response_payload = response.json()
        except ValueError:
            response_payload = None
        error_payload = (
            response_payload.get("error")
            if isinstance(response_payload, dict)
            else None
        )
        if isinstance(error_payload, dict) and error_payload.get("message"):
            detail = f" {str(error_payload['message'])[:500]}"
        error_code = (
            error_payload.get("code") if isinstance(error_payload, dict) else None
        )
        raise WhatsAppAPIError(
            f"WhatsApp Cloud API returned HTTP {response.status_code}.{detail}",
            retryable=(
                response.status_code >= 500
                or response.status_code in (408, 429)
                or error_code in _TRANSIENT_META_ERROR_CODES
            ),
        )
    try:
        response_data = response.json()
    except ValueError as error:
        raise WhatsAppAPIError("WhatsApp Cloud API returned invalid JSON.") from error
    messages = response_data.get("messages") if isinstance(response_data, dict) else None
    message_id = (
        messages[0].get("id")
        if isinstance(messages, list)
        and messages
        and isinstance(messages[0], dict)
        else None
    )
    if not message_id:
        raise WhatsAppAPIError(
            "WhatsApp Cloud API response did not contain a message identifier."
        )
    return str(message_id)


def send_whatsapp_template(delivery: WhatsAppDelivery) -> str:
    return _post_whatsapp_payload(_template_payload(delivery))


def send_whatsapp_text(phone_number: str, body: str) -> str:
    """Send a free-form text reply within Meta's 24-hour customer service window."""
    return _post_whatsapp_payload(
        {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": phone_number.lstrip("+"),
            "type": "text",
            "text": {
                "preview_url": False,
                "body": (body or "").strip()[:4096],
            },
        }
    )


def send_whatsapp_interactive_list(phone_number: str, interactive_payload: dict) -> str:
    """Send a Meta interactive list menu within Meta's 24-hour service window."""
    return _post_whatsapp_payload(
        {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": phone_number.lstrip("+"),
            "type": "interactive",
            "interactive": interactive_payload,
        }
    )


def dispatch_whatsapp_message(message: WhatsAppMessage) -> str:
    """Send a queued outbound WhatsAppMessage (text or interactive menu)."""
    phone_number = message.conversation.phone_number
    if (
        message.message_type == WhatsAppMessage.MessageType.INTERACTIVE
        and isinstance(message.interactive_payload, dict)
        and message.interactive_payload
    ):
        return send_whatsapp_interactive_list(
            phone_number,
            message.interactive_payload,
        )
    return send_whatsapp_text(phone_number, message.body)


def verify_webhook_signature(raw_body: bytes, signature_header: str) -> bool:
    secret = (getattr(settings, "WHATSAPP_APP_SECRET", "") or "").encode()
    if not secret or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def _should_skip_status_transition(current_status: str, new_status: str) -> bool:
    return (
        current_status in (
            WhatsAppDelivery.Status.DELIVERED,
            WhatsAppDelivery.Status.READ,
        )
        and new_status == WhatsAppDelivery.Status.FAILED
    ) or (
        current_status == WhatsAppDelivery.Status.FAILED
        and new_status != WhatsAppDelivery.Status.FAILED
    ) or (
        new_status != WhatsAppDelivery.Status.FAILED
        and _DELIVERY_STATUS_ORDER.get(new_status, 0)
        < _DELIVERY_STATUS_ORDER.get(current_status, 0)
    )


def split_webhook_payload(payload: dict) -> list[tuple[str, dict]]:
    """Split a webhook payload into one payload per sending number.

    Meta may batch several numbers, and so several schools, into one request.
    Malformed parts are dropped rather than failing the whole request.
    """
    parts: dict[str, dict] = {}
    entries = payload.get("entry")
    for entry in entries if isinstance(entries, list) else []:
        changes = entry.get("changes") if isinstance(entry, dict) else None
        for change in changes if isinstance(changes, list) else []:
            value = change.get("value") if isinstance(change, dict) else None
            if not isinstance(value, dict):
                continue
            metadata = value.get("metadata")
            phone_number_id = (
                str(metadata.get("phone_number_id") or "").strip()
                if isinstance(metadata, dict)
                else ""
            )
            part = parts.setdefault(phone_number_id, {**payload, "entry": []})
            part["entry"].append({**entry, "changes": [change]})
    return list(parts.items())


def process_webhook_statuses(payload: dict) -> int:
    updated = 0
    entries = payload.get("entry", [])
    if not isinstance(entries, list):
        return updated
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        changes = entry.get("changes", [])
        if not isinstance(changes, list):
            continue
        for change in changes:
            value = change.get("value", {}) if isinstance(change, dict) else {}
            statuses = value.get("statuses", []) if isinstance(value, dict) else []
            if not isinstance(statuses, list):
                continue
            for status_data in statuses:
                if not isinstance(status_data, dict):
                    continue
                provider_reference = status_data.get("id")
                status = _META_STATUS_MAP.get(status_data.get("status"))
                if not provider_reference or status is None:
                    continue
                pricing = status_data.get("pricing")
                conversation = status_data.get("conversation") or {}
                metadata = value.get("metadata") or {}
                updated_at = timezone.now()
                timestamp = status_data.get("timestamp")
                try:
                    occurred_at = datetime.fromtimestamp(
                        int(timestamp), tz=timezone.get_current_timezone()
                    )
                except (TypeError, ValueError, OverflowError):
                    occurred_at = updated_at
                if isinstance(pricing, dict):
                    try:
                        from decimal import Decimal
                        from django_pgschemas.schema import get_current_schema
                        from tenancy.models import Tenant
                        from tenancy.services.whatsapp_billing import record_usage

                        schema = get_current_schema()
                        tenant = Tenant.objects.filter(
                            schema_name=getattr(schema, "schema_name", "")
                        ).first()
                        if tenant:
                            billable_flag = bool(pricing.get("billable", True))
                            raw_amt = pricing.get("billable_amount")
                            meta_cost = (
                                Decimal(str(raw_amt))
                                if raw_amt not in (None, "")
                                else None
                            )
                            conv_type = ""
                            if isinstance(conversation, dict):
                                origin = conversation.get("origin") or {}
                                if isinstance(origin, dict):
                                    conv_type = str(origin.get("type") or "")
                            if not conv_type:
                                conv_type = str(pricing.get("conversation") or "")

                            record_usage(
                                tenant,
                                meta_message_id=provider_reference,
                                category=str(pricing.get("category") or "service"),
                                conversation_type=conv_type,
                                billable=billable_flag,
                                meta_cost_usd=meta_cost,
                                provider_currency=str(pricing.get("currency") or "USD"),
                                waba_id=str(entry.get("id") or ""),
                                phone_number_id=str(metadata.get("phone_number_id") or ""),
                                delivery_status=str(status_data.get("status") or ""),
                                raw_pricing_payload=pricing,
                                occurred_at=occurred_at,
                            )
                    except Exception as exc:
                        logger.warning(
                            "Could not record WhatsApp usage for %s: %s",
                            provider_reference,
                            exc,
                        )
                delivery = WhatsAppDelivery.objects.filter(
                    provider_reference=provider_reference
                ).first()
                if delivery is None:
                    chat_message = WhatsAppMessage.objects.filter(
                        provider_message_id=provider_reference
                    ).first()
                    if chat_message is None:
                        logger.info(
                            "WhatsApp webhook referenced an unknown message ID %s",
                            provider_reference,
                        )
                        continue
                    if _should_skip_status_transition(
                        chat_message.delivery_status,
                        status,
                    ):
                        continue
                    chat_message.delivery_status = status
                    fields = ["delivery_status", "updated_at"]
                    if status == WhatsAppMessage.DeliveryStatus.FAILED:
                        chat_message.last_error = json.dumps(
                            status_data.get("errors", [])
                        )[:4000]
                        fields.append("last_error")
                    chat_message.save(update_fields=fields)
                    updated += 1
                    continue
                if _should_skip_status_transition(delivery.status, status):
                    continue
                delivery.status = status
                delivery.provider_reference = provider_reference
                fields = ["status", "updated_at"]
                if status in (
                    WhatsAppDelivery.Status.SENT,
                    WhatsAppDelivery.Status.DELIVERED,
                    WhatsAppDelivery.Status.READ,
                ):
                    delivery.sent_at = max(
                        filter(None, (delivery.sent_at, occurred_at))
                    )
                    fields.append("sent_at")
                if status in (
                    WhatsAppDelivery.Status.DELIVERED,
                    WhatsAppDelivery.Status.READ,
                ):
                    delivery.delivered_at = max(
                        filter(None, (delivery.delivered_at, occurred_at))
                    )
                    fields.append("delivered_at")
                if status == WhatsAppDelivery.Status.READ:
                    delivery.read_at = max(
                        filter(None, (delivery.read_at, occurred_at))
                    )
                    fields.append("read_at")
                if status == WhatsAppDelivery.Status.FAILED:
                    delivery.last_error = json.dumps(status_data.get("errors", []))[:4000]
                    fields.append("last_error")
                delivery.save(update_fields=fields)
                updated += 1
    return updated


def _phone_lookup_variants(phone_number: str) -> list[str]:
    """Return raw DB storage variants for an E.164 phone number."""
    normalized = normalize_phone_number(phone_number)
    if not normalized:
        return []
    digits = normalized.lstrip("+")
    variants = [normalized, digits]
    if digits.startswith("233") and len(digits) == 12:
        variants.append("0" + digits[3:])
    return list(dict.fromkeys(variants))


def match_guardian_and_active_students(
    phone_number: str,
) -> tuple[Guardian | None, list[Student]]:
    """Find a guardian matching ``phone_number`` and their active enrolled students.

    Primary phone matches and guardians with currently enrolled students take
    precedence. Completed/phased-out students are excluded so private status
    lookups are never exposed for former students.
    """
    normalized = normalize_phone_number(phone_number)
    if not normalized:
        return None, []
    variants = _phone_lookup_variants(normalized)
    digits = normalized.lstrip("+")
    tail = digits[-9:] if len(digits) >= 9 else digits

    candidates = list(
        Guardian.objects.filter(
            Q(phone_number__in=variants)
            | Q(alt_phone_number__in=variants)
            | Q(phone_number__endswith=tail)
            | Q(alt_phone_number__endswith=tail)
        )
    )
    primary_ids = []
    secondary_ids = []
    by_id: dict = {}
    for candidate in candidates:
        if normalize_phone_number(candidate.phone_number) == normalized:
            primary_ids.append(candidate.pk)
            by_id[candidate.pk] = candidate
        elif normalize_phone_number(candidate.alt_phone_number) == normalized:
            secondary_ids.append(candidate.pk)
            by_id[candidate.pk] = candidate

    matched_ids = primary_ids + [pk for pk in secondary_ids if pk not in primary_ids]
    if not matched_ids:
        return None, []

    active_students = list(
        Student.objects.filter(status__in=ACTIVE_STUDENT_STATUSES)
        .filter(Q(guardian_id__in=matched_ids) | Q(secondary_guardian_id__in=matched_ids))
        .select_related("house", "dormitory", "class_group", "guardian", "secondary_guardian")
        .order_by("full_name")
    )
    if not active_students:
        return by_id[matched_ids[0]], []

    for guardian_id in matched_ids:
        owned = [
            student
            for student in active_students
            if student.guardian_id == guardian_id
            or student.secondary_guardian_id == guardian_id
        ]
        if owned:
            return by_id[guardian_id], owned
    return by_id[matched_ids[0]], active_students


def school_help_topics():
    """The help questions that suit this school.

    Every school starts with one about exeats, which only SHS and SHTS use (D24).
    """
    topics = WhatsAppHelpTopic.objects.order_by("display_order", "title")
    if not SchoolConfiguration.get_solo().has_secondary_levels:
        topics = topics.exclude(title="Exeat Policy & Hours")
    return topics


def _visible_help_topics(
    is_verified: bool, *, shows_pass_options: bool
) -> list[WhatsAppHelpTopic]:
    qs = school_help_topics().filter(is_active=True)
    if not is_verified:
        qs = qs.filter(requires_verified_guardian=False)
    reserved_rows = 3 if shows_pass_options else 1
    max_topics = max(0, _MAX_INTERACTIVE_LIST_ROWS - reserved_rows)
    return list(qs[:max_topics])


def _build_menu_message(
    *,
    school_name: str,
    welcome_message: str,
    shows_pass_options: bool,
    explains_registration: bool,
    topics: list[WhatsAppHelpTopic],
    header_note: str = "",
) -> tuple[str, dict]:
    """Build both a readable numbered text fallback and a Meta interactive list.

    ``shows_pass_options`` adds the exeat and housemaster lookups, which only
    parents with an SHS or SHTS child use.
    """
    rows = []
    menu_lines = []
    option_number = 1

    if shows_pass_options:
        rows.append(
            {
                "id": "status",
                "title": "Child Exeat Status",
                "description": "Live campus & pass status",
            }
        )
        menu_lines.append(f"{option_number}. Child Campus & Exeat Status")
        option_number += 1
        rows.append(
            {
                "id": "housemaster",
                "title": "Housemaster Contact",
                "description": "House, dorm & staff phone",
            }
        )
        menu_lines.append(f"{option_number}. House & Housemaster Contact")
        option_number += 1

    for topic in topics:
        rows.append(
            {
                "id": f"topic:{topic.pk}",
                "title": topic.title[:24],
                "description": (topic.short_description or "View school answer")[:72],
            }
        )
        menu_lines.append(f"{option_number}. {topic.title}")
        option_number += 1

    rows.append(
        {
            "id": "staff",
            "title": "Talk to School Staff",
            "description": "Leave a message for admin",
        }
    )
    menu_lines.append("0. Talk to School Staff")

    greeting = (welcome_message or "").strip() or (
        f"Hello! Welcome to {school_name} Parent Help."
    )
    parts = [greeting]
    if header_note:
        parts.append(header_note)
    if explains_registration:
        parts.append(
            "Note: Live student lookups are available only from a parent/guardian number registered with the school."
        )
    parts.append("Choose an option from the menu or reply with its number:")
    parts.append("\n".join(menu_lines))
    plain_body = "\n\n".join(parts)

    body_text = greeting
    if header_note:
        body_text = f"{greeting}\n{header_note}"
    if explains_registration:
        body_text += "\n(Register your number with the school for live student lookups.)"
    interactive_payload = {
        "type": "list",
        "header": {"type": "text", "text": school_name[:60]},
        "body": {"text": body_text[:1024]},
        "footer": {"text": "Tap below or reply with a number (0-9)."},
        "action": {
            "button": "View Help Menu",
            "sections": [
                {
                    "title": "School Help Options",
                    "rows": rows[:_MAX_INTERACTIVE_LIST_ROWS],
                }
            ],
        },
    }
    return plain_body, interactive_payload


def _build_student_status_reply(students: list[Student]) -> str:
    """Format verified live boarding/exeat/sick-bay status for linked active students."""
    student_ids = [student.pk for student in students]
    recent_exeats_by_student: dict = {}
    for exeat in (
        Exeat.objects.filter(
            student_id__in=student_ids,
            status__in=(Exeat.Status.PENDING, Exeat.Status.APPROVED),
        )
        .select_related("movement", "reconciliation")
        .order_by("-created_at")
    ):
        recent_exeats_by_student.setdefault(exeat.student_id, []).append(exeat)

    open_sick_bay_ids = set(
        SickBayVisit.objects.filter(
            student_id__in=student_ids,
            checked_out_at__isnull=True,
        ).values_list("student_id", flat=True)
    )

    def _is_currently_departed(item: Exeat) -> bool:
        if item.status != Exeat.Status.APPROVED:
            return False
        movement = getattr(item, "movement", None)
        if movement is not None and movement.actual_departure is not None:
            return movement.actual_return is None
        reconciliation = getattr(item, "reconciliation", None)
        if (
            reconciliation is not None
            and reconciliation.outcome == ExeatReconciliation.Outcome.STUDENT_OUT
        ):
            return reconciliation.actual_return is None
        return False

    def _is_awaiting_departure(item: Exeat) -> bool:
        if item.status != Exeat.Status.APPROVED:
            return False
        if getattr(item, "reconciliation", None) is not None:
            return False
        movement = getattr(item, "movement", None)
        return movement is None or movement.actual_departure is None

    lines = ["*Student Campus & Exeat Status*"]
    for student in students:
        house_label = student.house.name if student.house_id else student.get_residency_display()
        exeats = recent_exeats_by_student.get(student.pk, [])
        departed_exeat = next(
            (item for item in exeats if _is_currently_departed(item)),
            None,
        )
        approved_waiting = next(
            (item for item in exeats if _is_awaiting_departure(item)),
            None,
        )
        pending_exeat = next(
            (item for item in exeats if item.status == Exeat.Status.PENDING),
            None,
        )

        if departed_exeat is not None:
            ret_str = timezone.localtime(departed_exeat.expected_return).strftime("%d %b %Y %H:%M")
            status_text = (
                f"Out on Exeat ({departed_exeat.exeat_number}) — "
                f"Expected return: {ret_str}"
            )
        elif student.pk in open_sick_bay_ids:
            status_text = "On Campus — Currently in School Sick Bay"
        elif approved_waiting is not None:
            dep_str = timezone.localtime(approved_waiting.expected_departure).strftime("%d %b %Y %H:%M")
            status_text = (
                f"On Campus — Approved Exeat ({approved_waiting.exeat_number}) "
                f"awaiting gate departure ({dep_str})"
            )
        elif pending_exeat is not None:
            consent = (
                pending_exeat.get_guardian_decision_display()
                if pending_exeat.guardian_decision
                else "Awaiting guardian consent/approval"
            )
            status_text = (
                f"On Campus — Pending Exeat ({pending_exeat.exeat_number}: {consent})"
            )
        else:
            status_text = "On Campus (No active exeat)"

        lines.append(f"- {student.full_name} ({house_label}): {status_text}")

    lines.append("Reply MENU for more options or 0 to contact school staff.")
    return "\n\n".join(lines)


def _build_housemaster_contact_reply(students: list[Student]) -> str:
    """Format each linked student's House, Dormitory, and Housemaster contact."""
    house_ids = {student.house_id for student in students if student.house_id}
    housemasters_by_house: dict = {}
    for hm in (
        HouseMaster.objects.filter(house_id__in=house_ids, is_senior_housemaster=False)
        .select_related("user__profile")
        .order_by("full_name")
    ):
        housemasters_by_house.setdefault(hm.house_id, []).append(hm)

    senior_hm = (
        HouseMaster.objects.filter(is_senior_housemaster=True)
        .select_related("user__profile")
        .first()
    )
    school_config = SchoolConfiguration.get_solo()
    school_phone = (school_config.contact_number or "").strip()

    lines = ["*House & Housemaster Contacts*"]
    for student in students:
        house_name = student.house.name if student.house_id else "Not assigned"
        dorm_name = student.dormitory.name if student.dormitory_id else "Not assigned"
        hms = housemasters_by_house.get(student.house_id, []) if student.house_id else []
        contact_lines = []
        for hm in hms:
            phone = (hm.phone_number or "").strip()
            if not phone and hm.user_id and getattr(hm.user, "profile", None):
                phone = (hm.user.profile.phone_number or "").strip()
            contact_lines.append(
                f"{hm.full_name}" + (f" ({phone})" if phone else "")
            )
        if not contact_lines and senior_hm:
            phone = (senior_hm.phone_number or "").strip()
            contact_lines.append(
                f"Senior Housemaster {senior_hm.full_name}" + (f" ({phone})" if phone else "")
            )
        if not contact_lines:
            contact_lines.append(
                f"School Office ({school_phone})" if school_phone else "Contact School Office"
            )
        lines.append(
            f"- {student.full_name}\n"
            f"  House: {house_name} · Dormitory: {dorm_name}\n"
            f"  Housemaster: {', '.join(contact_lines)}"
        )

    lines.append("Reply MENU for more options or 0 to message school staff.")
    return "\n\n".join(lines)


def _extract_inbound_message_content(msg: dict) -> tuple[str, str, str]:
    """Extract (message_type, readable_body, selected_key) from a Meta webhook item."""
    msg_type = (msg.get("type") or "").strip().lower()
    if msg_type == "text":
        text_obj = msg.get("text")
        body = str(text_obj.get("body", "")).strip() if isinstance(text_obj, dict) else ""
        return WhatsAppMessage.MessageType.TEXT, body or "[empty text]", ""

    if msg_type == "interactive":
        interactive = msg.get("interactive")
        if isinstance(interactive, dict):
            reply = interactive.get("list_reply") or interactive.get("button_reply")
            if isinstance(reply, dict):
                selected_key = str(reply.get("id", "")).strip()
                title = str(reply.get("title", "")).strip()
                return (
                    WhatsAppMessage.MessageType.INTERACTIVE,
                    title or selected_key or "[menu selection]",
                    selected_key,
                )

    if msg_type == "button":
        button = msg.get("button")
        if isinstance(button, dict):
            selected_key = str(button.get("payload", "")).strip()
            text = str(button.get("text", "")).strip()
            return (
                WhatsAppMessage.MessageType.INTERACTIVE,
                text or selected_key or "[button tap]",
                selected_key,
            )

    return WhatsAppMessage.MessageType.TEXT, f"[{msg_type or 'unsupported'} message]", ""


def _is_opt_out(raw_text: str, selected_key: str) -> bool:
    return (selected_key or raw_text or "").strip().lower() in _OPT_OUT_COMMANDS


def _opt_out_number(sender_phone: str, guardian: Guardian | None) -> None:
    """Stop WhatsApp messages to everyone on this number, parent or staff."""
    now = timezone.now()
    variants: set[str] = set()
    for value in (
        sender_phone,
        getattr(guardian, "phone_number", None),
        getattr(guardian, "alt_phone_number", None),
    ):
        if value:
            variants.add(value)
            variants.update(_phone_lookup_variants(value))
    if not variants:
        return
    guardians = Guardian.objects.filter(
        Q(phone_number__in=variants) | Q(alt_phone_number__in=variants)
    )
    staff = UserProfile.objects.filter(phone_number__in=variants)
    opted_out_phones = {
        normalize_phone_number(phone)
        for phone in (
            sender_phone,
            *guardians.values_list("phone_number", flat=True),
            *staff.values_list("phone_number", flat=True),
        )
    } - {None, ""}
    guardians.filter(whatsapp_opt_in=True).update(
        whatsapp_opt_in=False, whatsapp_consent_updated_at=now, updated_at=now
    )
    staff.filter(whatsapp_opt_in=True).update(
        whatsapp_opt_in=False, whatsapp_consent_updated_at=now, updated_at=now
    )
    WhatsAppDelivery.objects.filter(
        phone_number__in=opted_out_phones,
        status=WhatsAppDelivery.Status.QUEUED,
    ).update(
        status=WhatsAppDelivery.Status.FAILED,
        last_error="Not sent: this contact opted out of WhatsApp messages.",
        updated_at=now,
    )


def _record_reaction(phone_number: str, msg: dict, provider_message_id) -> bool:
    """Add an emoji reaction to an existing thread without replying to it."""
    conversation = WhatsAppConversation.objects.filter(
        phone_number=phone_number
    ).first()
    if conversation is None:
        return False
    reaction = msg.get("reaction")
    emoji = str(reaction.get("emoji") or "") if isinstance(reaction, dict) else ""
    WhatsAppMessage.objects.create(
        conversation=conversation,
        direction=WhatsAppMessage.Direction.INBOUND,
        sender_type=WhatsAppMessage.SenderType.PARENT,
        body=f"Reacted {emoji}" if emoji else "Removed a reaction",
        provider_message_id=provider_message_id,
        delivery_status=WhatsAppMessage.DeliveryStatus.RECEIVED,
    )
    return True


def _route_inbound_message(
    *,
    raw_text: str,
    selected_key: str,
    is_first_inbound: bool,
    guardian: Guardian | None,
    students: list[Student],
    sender_phone: str,
) -> tuple[str, str, dict, bool]:
    """Determine the automated bot reply for an inbound parent message.

    Returns ``(message_type, body, interactive_payload, needs_staff_reply)``.
    """
    school_config = SchoolConfiguration.get_solo()
    school_name = (
        (school_config.short_name or school_config.name or "School").strip()
    )
    wa_config = WhatsAppConfiguration.objects.filter(pk=1).only("welcome_message").first()
    welcome_message = wa_config.welcome_message if wa_config else ""

    is_verified = bool(students)
    # Basic pupils have no exeats or houses to look up (D24).
    pass_students = [
        student for student in students if student.uses_secondary_records
    ]
    menu_options = {
        "school_name": school_name,
        "welcome_message": welcome_message,
        "shows_pass_options": bool(pass_students),
        "explains_registration": not is_verified
        and school_config.has_secondary_levels,
    }
    topics = _visible_help_topics(
        is_verified, shows_pass_options=menu_options["shows_pass_options"]
    )
    normalized_cmd = (selected_key or raw_text or "").strip().lower()

    if _is_opt_out(raw_text, selected_key):
        _opt_out_number(sender_phone, guardian)
        return (
            WhatsAppMessage.MessageType.TEXT,
            (
                f"You have been opted out of automated {school_name} WhatsApp notifications. "
                "Contact the school office anytime if you want to opt back in."
            ),
            {},
            False,
        )

    if normalized_cmd in _GREETING_OR_MENU_COMMANDS:
        body, interactive_payload = _build_menu_message(
            **menu_options, topics=topics
        )
        return WhatsAppMessage.MessageType.INTERACTIVE, body, interactive_payload, False

    if normalized_cmd in _STAFF_ESCALATION_COMMANDS:
        return (
            WhatsAppMessage.MessageType.TEXT,
            (
                f"Thank you. Your message has been flagged for {school_name} staff. "
                "Please type your question below and an administrator will reply here."
            ),
            {},
            True,
        )

    # Numbered or explicit ID routing
    topic_by_id = {str(topic.pk): topic for topic in topics}
    if normalized_cmd.startswith("topic:"):
        topic_id = normalized_cmd.split(":", 1)[1].strip()
        topic = topic_by_id.get(topic_id)
        if topic is not None:
            return (
                WhatsAppMessage.MessageType.TEXT,
                f"*{topic.title}*\n\n{topic.answer_text}\n\nReply MENU for more options.",
                {},
                False,
            )

    # Map numeric shortcuts dynamically so verified vs unverified lists align cleanly
    numeric_map: dict[str, str] = {}
    next_index = 1
    if pass_students:
        numeric_map[str(next_index)] = "status"
        next_index += 1
        numeric_map[str(next_index)] = "housemaster"
        next_index += 1
    for topic in topics:
        numeric_map[str(next_index)] = f"topic:{topic.pk}"
        next_index += 1

    resolved_action = numeric_map.get(normalized_cmd, normalized_cmd)
    if resolved_action in ("status", "housemaster") and (
        pass_students or menu_options["explains_registration"]
    ):
        if not is_verified:
            body, interactive_payload = _build_menu_message(
                **menu_options,
                topics=topics,
                header_note=(
                    "We could not match this phone number to an enrolled student's guardian record."
                ),
            )
            return WhatsAppMessage.MessageType.INTERACTIVE, body, interactive_payload, False
        build_reply = (
            _build_student_status_reply
            if resolved_action == "status"
            else _build_housemaster_contact_reply
        )
        return WhatsAppMessage.MessageType.TEXT, build_reply(pass_students), {}, False

    if resolved_action.startswith("topic:"):
        topic = topic_by_id.get(resolved_action.split(":", 1)[1].strip())
        if topic is not None:
            return (
                WhatsAppMessage.MessageType.TEXT,
                f"*{topic.title}*\n\n{topic.answer_text}\n\nReply MENU for more options.",
                {},
                False,
            )

    # Free-form parent question: flag for staff inbox so nothing falls through the cracks
    if is_first_inbound:
        body, interactive_payload = _build_menu_message(
            **menu_options,
            topics=topics,
            header_note="Your message has been logged for school staff. You can also pick a quick topic below:",
        )
        return WhatsAppMessage.MessageType.INTERACTIVE, body, interactive_payload, True

    return (
        WhatsAppMessage.MessageType.TEXT,
        (
            f"Thank you for your message. {school_name} staff have received it and will reply here shortly. "
            "Reply MENU anytime for instant self-service help."
        ),
        {},
        True,
    )


def _schedule_session_message_dispatch(message_id: str) -> None:
    from core.tasks import send_whatsapp_session_message_task

    schema_name = _pilot_tenant_schema()
    transaction.on_commit(
        lambda msg_id=message_id, schema=schema_name: (
            send_whatsapp_session_message_task.apply_async(
                args=[msg_id],
                kwargs={"tenant_schema": schema},
            )
        ),
        # If the broker is down the reply stays queued for the periodic dispatch.
        robust=True,
    )


def process_webhook_messages(payload: dict) -> int:
    """Ingest inbound parent WhatsApp messages, deduplicate by wamid, and enqueue help replies.

    STOP is always obeyed, even while the school has WhatsApp or its automatic
    replies switched off, so nothing is sent if they are switched on again.
    """
    if not is_whatsapp_available_for_current_tenant():
        return 0
    notifications_on = WhatsAppConfiguration.is_enabled()

    processed = 0
    entries = payload.get("entry", [])
    if not isinstance(entries, list):
        return processed

    two_way_enabled = WhatsAppConfiguration.is_two_way_enabled()

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        changes = entry.get("changes", [])
        if not isinstance(changes, list):
            continue
        for change in changes:
            value = change.get("value", {}) if isinstance(change, dict) else {}
            if not isinstance(value, dict):
                continue
            contact_names: dict[str, str] = {}
            for contact in value.get("contacts", []) or []:
                if not isinstance(contact, dict):
                    continue
                wa_id = normalize_phone_number(contact.get("wa_id"))
                profile = contact.get("profile")
                name = str(profile.get("name", "")).strip() if isinstance(profile, dict) else ""
                if wa_id and name:
                    contact_names[wa_id] = name[:150]

            messages = value.get("messages", []) or []
            if not isinstance(messages, list):
                continue
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                provider_message_id = (str(msg.get("id") or "").strip()) or None
                phone_number = normalize_phone_number(msg.get("from"))
                if not phone_number:
                    continue
                if not notifications_on:
                    _type, text, key = _extract_inbound_message_content(msg)
                    if _is_opt_out(text, key):
                        _opt_out_number(phone_number, None)
                    continue

                if provider_message_id and WhatsAppMessage.objects.filter(
                    provider_message_id=provider_message_id
                ).exists():
                    continue

                if msg.get("type") == "reaction":
                    try:
                        with transaction.atomic():
                            recorded = _record_reaction(
                                phone_number, msg, provider_message_id
                            )
                    except IntegrityError:
                        recorded = False
                    processed += int(recorded)
                    continue

                msg_type, body, selected_key = _extract_inbound_message_content(msg)
                timestamp = msg.get("timestamp")
                try:
                    occurred_at = datetime.fromtimestamp(
                        int(timestamp), tz=timezone.get_current_timezone()
                    )
                except (TypeError, ValueError, OverflowError):
                    occurred_at = timezone.now()

                guardian, students = match_guardian_and_active_students(phone_number)
                display_name = contact_names.get(phone_number, "")

                try:
                    with transaction.atomic():
                        conversation, created = WhatsAppConversation.objects.select_for_update().get_or_create(
                            phone_number=phone_number,
                            defaults={
                                "guardian": guardian,
                                "display_name": display_name,
                                "last_inbound_at": occurred_at,
                                "last_message_preview": body[:200],
                                "needs_staff_reply": not two_way_enabled,
                                "is_resolved": False,
                            },
                        )
                        is_first_inbound = created or conversation.last_inbound_at is None
                        if provider_message_id and WhatsAppMessage.objects.filter(
                            provider_message_id=provider_message_id
                        ).exists():
                            continue

                        WhatsAppMessage.objects.create(
                            conversation=conversation,
                            direction=WhatsAppMessage.Direction.INBOUND,
                            sender_type=WhatsAppMessage.SenderType.PARENT,
                            message_type=msg_type,
                            body=body,
                            selected_key=selected_key[:64],
                            provider_message_id=provider_message_id,
                            delivery_status=WhatsAppMessage.DeliveryStatus.RECEIVED,
                        )

                        conversation.guardian = guardian
                        if display_name:
                            conversation.display_name = display_name
                        conversation.last_inbound_at = max(
                            filter(None, (conversation.last_inbound_at, occurred_at))
                        )
                        conversation.last_message_preview = body[:200]
                        conversation.is_resolved = False
                        conversation.resolved_at = None
                        conversation.resolved_by = None

                        if two_way_enabled:
                            reply_type, reply_body, interactive_payload, needs_staff = (
                                _route_inbound_message(
                                    raw_text=body,
                                    selected_key=selected_key,
                                    is_first_inbound=is_first_inbound,
                                    guardian=guardian,
                                    students=students,
                                    sender_phone=phone_number,
                                )
                            )
                            if needs_staff:
                                conversation.needs_staff_reply = True
                            reply_msg = WhatsAppMessage.objects.create(
                                conversation=conversation,
                                direction=WhatsAppMessage.Direction.OUTBOUND,
                                sender_type=WhatsAppMessage.SenderType.BOT,
                                message_type=reply_type,
                                body=reply_body,
                                interactive_payload=interactive_payload,
                                delivery_status=WhatsAppMessage.DeliveryStatus.QUEUED,
                            )
                            conversation.last_outbound_at = timezone.now()
                            _schedule_session_message_dispatch(str(reply_msg.pk))
                        else:
                            if _is_opt_out(body, selected_key):
                                _opt_out_number(phone_number, guardian)
                            conversation.needs_staff_reply = True

                        conversation.save()
                        invalidate_whatsapp_needs_reply_cache()
                        processed += 1
                except IntegrityError:
                    logger.info(
                        "Skipped duplicate inbound WhatsApp message %s",
                        provider_message_id,
                    )
                    continue
    return processed


def send_staff_whatsapp_reply(
    conversation: WhatsAppConversation,
    actor,
    body: str,
) -> WhatsAppMessage:
    """Queue a manual staff reply to a parent within Meta's 24-hour customer service window."""
    if not is_whatsapp_available_for_current_tenant():
        raise ValidationError("WhatsApp is not enabled for this school.")
    if not WhatsAppConfiguration.is_enabled():
        raise ValidationError("Enable WhatsApp notifications before sending replies.")
    clean_body = (body or "").strip()
    if not clean_body:
        raise ValidationError("Enter a reply message before sending.")

    with transaction.atomic():
        locked = WhatsAppConversation.objects.select_for_update().get(pk=conversation.pk)
        if not locked.is_reply_window_open:
            raise ValidationError(
                "Meta's 24-hour customer service reply window has expired for this parent. "
                "Wait until the parent messages again before replying here."
            )
        outbound = WhatsAppMessage.objects.create(
            conversation=locked,
            direction=WhatsAppMessage.Direction.OUTBOUND,
            sender_type=WhatsAppMessage.SenderType.STAFF,
            sent_by=actor,
            message_type=WhatsAppMessage.MessageType.TEXT,
            body=clean_body[:4096],
            delivery_status=WhatsAppMessage.DeliveryStatus.QUEUED,
        )
        locked.last_outbound_at = timezone.now()
        locked.last_message_preview = clean_body[:200]
        locked.needs_staff_reply = False
        locked.is_resolved = False
        locked.resolved_by = None
        locked.resolved_at = None
        locked.save(
            update_fields=[
                "last_outbound_at",
                "last_message_preview",
                "needs_staff_reply",
                "is_resolved",
                "resolved_by",
                "resolved_at",
                "updated_at",
            ]
        )
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.ADMIN_EDIT,
            target_type="WhatsAppConversation",
            target_id=locked.pk,
            summary=f"Sent WhatsApp reply to {locked.contact_label}.",
        )
        invalidate_whatsapp_needs_reply_cache()
        _schedule_session_message_dispatch(str(outbound.pk))
    return outbound


def resolve_whatsapp_conversation(
    conversation: WhatsAppConversation,
    actor,
    *,
    reopen: bool = False,
) -> WhatsAppConversation:
    """Mark a WhatsApp parent conversation as resolved or reopen it."""
    with transaction.atomic():
        locked = WhatsAppConversation.objects.select_for_update().get(pk=conversation.pk)
        if reopen:
            locked.is_resolved = False
            locked.resolved_by = None
            locked.resolved_at = None
            locked.needs_staff_reply = True
        else:
            locked.is_resolved = True
            locked.needs_staff_reply = False
            locked.resolved_by = actor
            locked.resolved_at = timezone.now()
        locked.save(
            update_fields=[
                "is_resolved",
                "needs_staff_reply",
                "resolved_by",
                "resolved_at",
                "updated_at",
            ]
        )
        invalidate_whatsapp_needs_reply_cache()
    return locked
