"""WhatsApp inbox and configuration API parity."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from core.api.base import (
    APIError,
    Forbidden,
    NotFound,
    api_endpoint,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.models import (
    ConfigurationAuditLog,
    StaffRole,
    WhatsAppConfiguration,
    WhatsAppConversation,
)
from core.services.whatsapp import (
    is_whatsapp_available_for_current_tenant,
    resolve_whatsapp_conversation,
    send_staff_whatsapp_reply,
)
from core.permissions import (
    DOMESTIC_LEADERSHIP_ROLES,
    filter_whatsapp_conversations_by_campus,
)
from tenancy.entitlements import feature_enabled


def _conversation_payload(conversation):
    return {
        "id": str(conversation.pk),
        "phone_number": conversation.phone_number,
        "display_name": conversation.display_name,
        "contact_label": conversation.contact_label,
        "guardian_id": str(conversation.guardian_id) if conversation.guardian_id else None,
        "last_inbound_at": conversation.last_inbound_at.isoformat() if conversation.last_inbound_at else None,
        "last_outbound_at": conversation.last_outbound_at.isoformat() if conversation.last_outbound_at else None,
        "last_message_preview": conversation.last_message_preview,
        "needs_staff_reply": conversation.needs_staff_reply,
        "is_resolved": conversation.is_resolved,
        "is_reply_window_open": conversation.is_reply_window_open,
        "resolved_at": conversation.resolved_at.isoformat() if conversation.resolved_at else None,
        "updated_at": conversation.updated_at.isoformat(),
    }


def _ensure_available():
    if not is_whatsapp_available_for_current_tenant():
        raise Forbidden("WhatsApp Help is not available for this school.")


def _visible_conversations(request):
    return filter_whatsapp_conversations_by_campus(
        request.api_user, WhatsAppConversation.objects.all()
    )


@api_endpoint(
    ["GET"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("guardian_communication",),
)
def whatsapp_inbox(request):
    _ensure_available()
    qs = _visible_conversations(request).select_related("guardian", "resolved_by")
    active_filter = (request.GET.get("filter") or "all").strip()
    if active_filter == "needs_reply":
        qs = qs.filter(needs_staff_reply=True, is_resolved=False)
    elif active_filter == "resolved":
        qs = qs.filter(is_resolved=True)
    elif active_filter == "verified":
        qs = qs.filter(guardian__isnull=False)
    elif active_filter == "unrecognized":
        qs = qs.filter(guardian__isnull=True)
    search = (request.GET.get("q") or "").strip()
    if search:
        qs = qs.filter(phone_number__icontains=search) | qs.filter(display_name__icontains=search)
    items, pagination = paginate(request, qs, _conversation_payload)
    return success(request, items, pagination=pagination)


@api_endpoint(
    ["GET"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("guardian_communication",),
)
def whatsapp_detail(request, conversation_id):
    _ensure_available()
    conversation = _visible_conversations(request).filter(pk=conversation_id).first()
    if conversation is None:
        raise NotFound("WhatsApp conversation not found.")
    payload = _conversation_payload(conversation)
    payload["messages"] = [
        {
            "id": str(message.pk),
            "direction": message.direction,
            "sender_type": message.sender_type,
            "body": message.body,
            "delivery_status": message.delivery_status,
            "sent_by_id": str(message.sent_by_id) if message.sent_by_id else None,
            "created_at": message.created_at.isoformat(),
        }
        for message in conversation.messages.select_related("sent_by").order_by("created_at", "id")
    ]
    return success(request, payload)


@api_endpoint(
    ["POST"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("guardian_communication",),
)
@idempotent
def whatsapp_reply(request, conversation_id):
    _ensure_available()
    conversation = _visible_conversations(request).filter(pk=conversation_id).first()
    if conversation is None:
        raise NotFound("WhatsApp conversation not found.")
    body = str(parse_json(request).get("body") or parse_json(request).get("message") or "").strip()
    if not body:
        raise APIError("validation_error", "body is required.", fields={"body": ["This field is required."]})
    try:
        message = send_staff_whatsapp_reply(conversation, request.api_user, body)
    except ValidationError as error:
        raise APIError("validation_error", " ".join(error.messages), fields=error.message_dict if hasattr(error, "message_dict") else None)
    return success(
        request,
        {
            "id": str(message.pk),
            "conversation_id": str(conversation.pk),
            "delivery_status": message.delivery_status,
            "body": message.body,
            "created_at": message.created_at.isoformat(),
        },
        status=201,
    )


@api_endpoint(
    ["POST"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("guardian_communication",),
)
@idempotent
def whatsapp_resolve(request, conversation_id):
    _ensure_available()
    conversation = _visible_conversations(request).filter(pk=conversation_id).first()
    if conversation is None:
        raise NotFound("WhatsApp conversation not found.")
    payload = parse_json(request)
    reopen = bool(payload.get("reopen", False) or payload.get("action") == "reopen")
    conversation = resolve_whatsapp_conversation(conversation, request.api_user, reopen=reopen)
    return success(request, _conversation_payload(conversation))


@api_endpoint(["GET", "PUT", "PATCH"], roles=(StaffRole.ADMIN,))
@idempotent
def whatsapp_configuration(request):
    if not feature_enabled("guardian_communication"):
        raise Forbidden("Guardian communication is not included in this school's subscription.")
    configuration, _created = WhatsAppConfiguration.objects.get_or_create(pk=1)
    if request.method != "GET":
        payload = parse_json(request)
        if "enabled" not in payload and "two_way_help_enabled" not in payload and "welcome_message" not in payload:
            raise APIError("validation_error", "Provide at least one WhatsApp configuration field.")
        with transaction.atomic():
            configuration = WhatsAppConfiguration.objects.select_for_update().get(pk=1)
            previous = {
                "enabled": configuration.enabled,
                "two_way_help_enabled": configuration.two_way_help_enabled,
                "welcome_message": configuration.welcome_message,
            }
            for field in ("enabled", "two_way_help_enabled"):
                if field in payload:
                    if not isinstance(payload[field], bool):
                        raise APIError("validation_error", f"{field} must be a boolean.", fields={field: ["Use true or false."]})
                    setattr(configuration, field, payload[field])
            if "welcome_message" in payload:
                if not isinstance(payload["welcome_message"], str):
                    raise APIError("validation_error", "welcome_message must be a string.")
                configuration.welcome_message = payload["welcome_message"].strip()[:1000]
            configuration.save()
            if previous != {
                "enabled": configuration.enabled,
                "two_way_help_enabled": configuration.two_way_help_enabled,
                "welcome_message": configuration.welcome_message,
            }:
                ConfigurationAuditLog.objects.create(
                    actor=request.api_user,
                    event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
                    description="WhatsApp configuration updated.",
                    details={
                        "entity": "whatsapp",
                        "previous": previous,
                        "enabled": configuration.enabled,
                        "two_way_help_enabled": configuration.two_way_help_enabled,
                    },
                )
    return success(
        request,
        {
            "enabled": configuration.enabled,
            "two_way_help_enabled": configuration.two_way_help_enabled,
            "welcome_message": configuration.welcome_message,
            "available": is_whatsapp_available_for_current_tenant(),
        },
    )
