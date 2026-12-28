"""Guardian web consent for a pending exeat request.

The REQUESTED SMS carries a single-use link so a guardian can answer without an
inbound-SMS gateway. Only the digest of the token is stored, which keeps a leaked
database from being used to answer on a guardian's behalf, and the digest is
cleared the moment the link is used so a forwarded link cannot be replayed.

Answering records consent. It never changes ``Exeat.status``: the pass stays
Pending until a Housemaster decides through the normal approval route.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import secrets
from collections import namedtuple
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AuditEvent,
    Exeat,
    SMSConfiguration,
    SMSDelivery,
    StaffNotification,
    UserProfile,
    WhatsAppConfiguration,
    WhatsAppDelivery,
    get_user_profile,
)
from core.services.sms import enqueue_exeat_event_sms, normalize_phone_number
from core.services.whatsapp import whatsapp_consent_guardian

logger = logging.getLogger(__name__)

# Referenced by the URLconf so the link shape has a single source of truth.
DECISION_PATH_PREFIX = "gd"

TOKEN_BYTES = 16

# States a decision link can be in when someone opens it. The page needs to say
# why a link no longer works, and a bare 404 tells a guardian nothing.
LINK_LIVE = "live"
LINK_ANSWERED = "answered"
LINK_CLOSED = "closed"
LINK_EXPIRED = "expired"
LINK_UNKNOWN = "unknown"

GuardianDecisionLink = namedtuple("GuardianDecisionLink", ["token", "url"])


class GuardianDecisionError(Exception):
    """Raised when a decision link is used outside its single-use window."""


GUARDIAN_REJECTION_WARNING = (
    "The guardian rejected this request, so it cannot be approved as it stands. "
    "Clear it with the guardian, or use the emergency override to record why the "
    "departure still has to go ahead."
)


def guardian_rejected(exeat) -> bool:
    """True when the guardian answered "no", which blocks the ordinary approval."""

    return exeat.guardian_decision == Exeat.GuardianDecision.REJECTED


def _digest(raw_token):
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _guardian_phone(exeat):
    guardian = getattr(exeat.student, "guardian", None) if exeat.student_id else None
    return normalize_phone_number(getattr(guardian, "phone_number", ""))


def guardian_consent_channels(exeat) -> dict:
    """Return available online guardian consent delivery channels for ``exeat``."""
    sms_enabled = SMSConfiguration.is_enabled()
    wa_guardian = whatsapp_consent_guardian(exeat)
    return {
        "sms": sms_enabled,
        "whatsapp": wa_guardian is not None,
        "whatsapp_guardian": wa_guardian,
    }


def has_online_consent_channel(exeat) -> bool:
    """True when SMS or an opted-in WhatsApp channel can deliver consent links."""
    channels = guardian_consent_channels(exeat)
    return bool(channels["sms"] or channels["whatsapp"])


def _consent_guardian_phone(exeat) -> str:
    """Return the guardian phone targeted by an online consent link."""
    primary_phone = _guardian_phone(exeat)
    wa_guardian = whatsapp_consent_guardian(exeat)
    wa_phone = (
        normalize_phone_number(wa_guardian.phone_number) if wa_guardian else ""
    )
    if SMSConfiguration.is_enabled():
        return primary_phone or wa_phone
    return wa_phone or primary_phone


def _is_public_hostname(hostname):
    normalized = (hostname or "").strip().rstrip(".").lower()
    if (
        not normalized
        or "." not in normalized
        or normalized in {"localhost", "testserver"}
        or normalized.endswith((".localhost", ".local", ".test", ".invalid"))
    ):
        return False
    try:
        ipaddress.ip_address(normalized)
    except ValueError:
        return True
    return False


def guardian_decision_origin(request):
    """Return the verified public HTTPS origin for guardian decision links, or ``""``."""
    if getattr(settings, "TENANCY_ENABLED", False):
        tenant_id = getattr(getattr(request, "tenant", None), "pk", None)
        if tenant_id is None:
            return ""

        from tenancy.models import Domain

        domains = Domain.objects.filter(
            tenant_id=tenant_id,
            tenant__is_active=True,
            is_verified=True,
            folder="",
        ).order_by("-is_primary", "domain")
        for hostname in domains.values_list("domain", flat=True):
            if _is_public_hostname(hostname):
                return f"https://{hostname}"
        return ""

    if not request.is_secure():
        return ""
    hostname = urlsplit(f"//{request.get_host()}").hostname
    return f"https://{hostname}" if _is_public_hostname(hostname) else ""


_guardian_decision_origin = guardian_decision_origin


def issue_decision_link(exeat, *, origin, ttl_hours=None):
    """Store a fresh single-use token for ``exeat`` and return its public link.

    Returns ``None`` when the request has already departed, because a link that
    expires before it can be used only confuses the guardian.
    """

    now = timezone.now()
    if ttl_hours is None:
        ttl_hours = getattr(settings, "GUARDIAN_DECISION_TTL_HOURS", 48)
    expires_at = min(now + timedelta(hours=ttl_hours), exeat.expected_departure)
    if expires_at <= now:
        return None

    raw_token = secrets.token_urlsafe(TOKEN_BYTES)
    exeat.guardian_decision_token_hash = _digest(raw_token)
    exeat.guardian_decision_expires_at = expires_at
    exeat.guardian_decision_phone = _consent_guardian_phone(exeat)
    exeat.save(
        update_fields=[
            "guardian_decision_token_hash",
            "guardian_decision_expires_at",
            "guardian_decision_phone",
            "updated_at",
        ]
    )
    return GuardianDecisionLink(
        token=raw_token,
        url=f"{origin.rstrip('/')}/{DECISION_PATH_PREFIX}/{raw_token}/",
    )


def issue_decision_link_for_request(exeat, request):
    """Issue the link on the verified public school host.

    A guardian cannot follow a localhost or private development URL. In tenant
    mode, use a verified school domain rather than trusting the incoming host;
    outside tenant mode, only use a non-local DNS hostname. Never fall back to
    the marketing domain.
    """

    if not has_online_consent_channel(exeat):
        return None
    if not _consent_guardian_phone(exeat):
        return None
    origin = _guardian_decision_origin(request)
    if not origin:
        logger.warning(
            "Guardian consent link was not issued for exeat %s because no "
            "verified public school domain is available",
            exeat.pk,
        )
        return None
    return issue_decision_link(exeat, origin=origin)


def resolve_decision_link(raw_token):
    """Return the exeat a live token belongs to, or ``None``."""

    if not raw_token:
        return None
    return (
        Exeat.objects.filter(
            guardian_decision_token_hash=_digest(raw_token),
            guardian_decision_expires_at__gt=timezone.now(),
            status=Exeat.Status.PENDING,
            guardian_decision="",
        )
        .first()
    )


def decision_link_status(raw_token):
    """Classify a token so the page can explain itself instead of 404ing."""

    exeat = (
        Exeat.objects.filter(guardian_decision_token_hash=_digest(raw_token)).first()
    )
    if exeat is None:
        return LINK_UNKNOWN
    if exeat.guardian_decision:
        return LINK_ANSWERED
    if exeat.status != Exeat.Status.PENDING:
        return LINK_CLOSED
    if (
        exeat.guardian_decision_expires_at
        and timezone.now() >= exeat.guardian_decision_expires_at
    ):
        return LINK_EXPIRED
    return LINK_LIVE


@transaction.atomic
def record_guardian_decision(exeat, decision, *, phone_number=None):
    """Store the guardian's answer and close the link."""

    if decision not in Exeat.GuardianDecision.values:
        raise GuardianDecisionError("Choose consent or decline consent.")
    exeat = Exeat.objects.select_for_update().get(pk=exeat.pk)
    if exeat.status != Exeat.Status.PENDING:
        raise GuardianDecisionError(
            "This request has already been decided by the school."
        )
    if not exeat.guardian_decision_token_hash:
        raise GuardianDecisionError("This approval link is no longer valid.")
    if exeat.guardian_decision:
        raise GuardianDecisionError("This request has already been answered.")
    if exeat.guardian_decision_expires_at and (
        timezone.now() >= exeat.guardian_decision_expires_at
    ):
        raise GuardianDecisionError("This approval link has expired.")

    exeat.guardian_decision = decision
    exeat.guardian_decided_at = timezone.now()
    exeat.guardian_decision_channel = Exeat.GuardianDecisionChannel.LINK
    if phone_number:
        exeat.guardian_decision_phone = phone_number
    exeat.guardian_decision_expires_at = None
    exeat.save(
        update_fields=[
            "guardian_decision",
            "guardian_decided_at",
            "guardian_decision_channel",
            "guardian_decision_phone",
            "guardian_decision_expires_at",
            "updated_at",
        ]
    )
    _notify_staff_of_guardian_decision(exeat, decision)
    return exeat


@transaction.atomic
def record_guardian_phone_decision(
    exeat,
    decision,
    *,
    actor,
    phone_number="",
    notes="",
    allow_update=False,
):
    """
    Store guardian consent received verbally by phone call.
    Staff member (Housemaster/Admin) records this directly from the approvals or detail view.
    When ``allow_update=True``, Administrators and Senior Housemasters may revise an
    already-recorded decision on a still-pending request with mandatory call notes.
    """
    if decision not in Exeat.GuardianDecision.values:
        raise GuardianDecisionError("Choose consent or decline consent.")
    exeat = Exeat.objects.select_for_update().get(pk=exeat.pk)
    if exeat.status != Exeat.Status.PENDING:
        raise GuardianDecisionError(
            "This request has already been decided by the school."
        )

    cleaned_notes = (notes or "").strip()
    is_update = bool(exeat.guardian_decision)
    previous_snapshot = {}
    if is_update:
        if not allow_update:
            raise GuardianDecisionError("This request has already been answered.")
        actor_profile = get_user_profile(actor) if actor else None
        can_override_answer = bool(
            actor
            and (
                getattr(actor, "is_superuser", False)
                or (
                    actor_profile
                    and (
                        actor_profile.is_admin
                        or actor_profile.is_domestic_head
                        or actor_profile.is_senior_housemaster
                    )
                )
            )
        )
        if not can_override_answer:
            raise GuardianDecisionError(
                "Only an Administrator, Assistant Headmaster (Domestic), or Senior Housemaster can update an existing guardian decision."
            )
        if not cleaned_notes:
            raise GuardianDecisionError(
                "Provide call notes explaining why the previous guardian answer is being updated."
            )
        previous_snapshot = {
            "decision": exeat.guardian_decision,
            "channel": exeat.guardian_decision_channel or None,
            "decided_at": (
                exeat.guardian_decided_at.isoformat()
                if exeat.guardian_decided_at
                else None
            ),
            "phone": exeat.guardian_decision_phone or "",
            "notes": exeat.guardian_decision_notes or "",
            "recorded_by": exeat.guardian_decision_recorded_by_name_snapshot or "",
        }

    now = timezone.now()
    actor_name = ""
    if actor:
        actor_name = actor.get_full_name() or actor.username

    resolved_phone = phone_number.strip() or _guardian_phone(exeat)

    exeat.guardian_decision = decision
    exeat.guardian_decided_at = now
    exeat.guardian_decision_channel = Exeat.GuardianDecisionChannel.PHONE_CALL
    exeat.guardian_decision_recorded_by = actor
    exeat.guardian_decision_recorded_by_name_snapshot = actor_name
    exeat.guardian_decision_phone = resolved_phone
    exeat.guardian_decision_notes = cleaned_notes
    # Invalidate any live online decision token so old SMS links cannot overwrite this decision
    exeat.guardian_decision_token_hash = ""
    exeat.guardian_decision_expires_at = None
    exeat.save(
        update_fields=[
            "guardian_decision",
            "guardian_decided_at",
            "guardian_decision_channel",
            "guardian_decision_recorded_by",
            "guardian_decision_recorded_by_name_snapshot",
            "guardian_decision_phone",
            "guardian_decision_notes",
            "guardian_decision_token_hash",
            "guardian_decision_expires_at",
            "updated_at",
        ]
    )

    decision_label = exeat.get_guardian_decision_display()
    action_verb = "updated" if is_update else "recorded"
    summary = (
        f"Guardian decision {action_verb} by staff via phone call: {decision_label}."
    )

    AuditEvent.record(
        action=AuditEvent.Action.GUARDIAN_DECISION_RECORDED,
        actor=actor,
        target_type="Exeat",
        target_id=str(exeat.pk),
        summary=summary,
        before=previous_snapshot if is_update else None,
        after={
            "channel": "phone_call",
            "decision": decision,
            "phone": resolved_phone,
            "notes": cleaned_notes,
        },
        metadata={
            "channel": "phone_call",
            "decision": decision,
            "phone": resolved_phone,
            "notes": cleaned_notes,
            "actor_name": actor_name,
            "updated_existing": is_update,
            **(
                {
                    "previous_decision": previous_snapshot["decision"],
                    "previous_channel": previous_snapshot["channel"],
                }
                if is_update
                else {}
            ),
        },
    )

    _notify_staff_of_guardian_decision(exeat, decision)
    return exeat


@transaction.atomic
def reissue_guardian_decision_link(exeat, request, *, actor=None):
    """Issue a new guardian consent link on a pending pass and queue delivery."""
    exeat = (
        Exeat.objects.select_for_update(of=("self",))
        .select_related(
            "student",
            "student__guardian",
            "student__secondary_guardian",
            "student__house",
        )
        .get(pk=exeat.pk)
    )
    if not has_online_consent_channel(exeat):
        if WhatsAppConfiguration.is_enabled():
            raise GuardianDecisionError(
                "SMS dispatch is disabled and no guardian has opted in to WhatsApp for this student; no guardian consent link was sent."
            )
        raise GuardianDecisionError(
            "SMS dispatch is disabled and WhatsApp is not enabled; no guardian consent link was sent."
        )
    if exeat.status != Exeat.Status.PENDING:
        raise GuardianDecisionError(
            "Only pending requests can receive a new guardian consent link."
        )
    if exeat.guardian_decision:
        raise GuardianDecisionError("This request has already been answered.")
    if not _consent_guardian_phone(exeat):
        raise GuardianDecisionError(
            "Record a primary or secondary guardian phone number before sending a consent link."
        )
    if exeat.expected_departure <= timezone.now():
        raise GuardianDecisionError(
            "Expected departure has passed; reschedule the departure time or record verbal phone consent."
        )
    origin = _guardian_decision_origin(request)
    if not origin:
        raise GuardianDecisionError(
            "A verified public school domain is required to send a guardian consent link."
        )

    had_previous_token = bool(exeat.guardian_decision_token_hash)
    previous_expires_at = exeat.guardian_decision_expires_at
    link = issue_decision_link(exeat, origin=origin)
    if link is None:
        raise GuardianDecisionError(
            "Could not generate an active guardian consent link for this departure window."
        )

    # Pass a token-derived occurrence_key so SMSDelivery/WhatsAppDelivery dedupe_key allows resending.
    occurrence_key = f"reissue:{exeat.guardian_decision_token_hash[:12]}"
    sms_deliveries = enqueue_exeat_event_sms(
        exeat,
        SMSDelivery.EventType.REQUESTED,
        occurrence_key=occurrence_key,
        decision_link=link.url,
    )
    whatsapp_deliveries = list(
        WhatsAppDelivery.objects.filter(
            exeat=exeat,
            event_type=WhatsAppDelivery.EventType.REQUESTED,
            dedupe_key__endswith=f":{occurrence_key}",
        )
    )
    deliveries = [*sms_deliveries, *whatsapp_deliveries]
    AuditEvent.record(
        action=AuditEvent.Action.ADMIN_EDIT,
        actor=actor,
        target_type="Exeat",
        target_id=str(exeat.pk),
        summary=f"Guardian consent link reissued for {exeat.exeat_number}.",
        before={
            "had_active_token": had_previous_token,
            "guardian_decision_expires_at": (
                previous_expires_at.isoformat() if previous_expires_at else None
            ),
        },
        after={
            "guardian_decision_expires_at": (
                exeat.guardian_decision_expires_at.isoformat()
                if exeat.guardian_decision_expires_at
                else None
            ),
            "sms_queued": len(sms_deliveries),
            "whatsapp_queued": len(whatsapp_deliveries),
        },
        metadata={
            "event": "guardian_link_reissued",
            "had_previous_token": had_previous_token,
            "sms_delivery_ids": [str(delivery.pk) for delivery in sms_deliveries],
            "whatsapp_delivery_ids": [
                str(delivery.pk) for delivery in whatsapp_deliveries
            ],
        },
    )
    return link, deliveries


def cancel_decision_links(student, phones):
    """Close this student's open consent links that were sent to ``phones``.

    Returns ``(links closed, pending requests already answered from phones)``.
    """
    phones = {phone for phone in map(normalize_phone_number, phones) if phone}
    if not phones:
        return 0, 0
    pending = Exeat.objects.select_for_update(of=("self",)).filter(
        student=student, status=Exeat.Status.PENDING
    )
    sent_to_phones = (
        Q(guardian_decision_phone__in=phones)
        | Q(
            pk__in=SMSDelivery.objects.filter(
                exeat__student=student,
                event_type=SMSDelivery.EventType.REQUESTED,
                phone_number__in=phones,
            ).values("exeat")
        )
        | Q(
            pk__in=WhatsAppDelivery.objects.filter(
                exeat__student=student,
                event_type=WhatsAppDelivery.EventType.REQUESTED,
                phone_number__in=phones,
            ).values("exeat")
        )
    )
    closed = (
        pending.filter(sent_to_phones, guardian_decision="")
        .exclude(guardian_decision_token_hash="")
        .update(
            guardian_decision_token_hash="",
            guardian_decision_expires_at=None,
            updated_at=timezone.now(),
        )
    )
    answered = (
        pending.filter(guardian_decision_phone__in=phones)
        .exclude(guardian_decision="")
        .count()
    )
    return closed, answered


def _notify_staff_of_guardian_decision(exeat, decision):
    """Alert house staff that a guardian has answered a pending exeat.

    Best-effort on purpose: the guardian's answer is the record that matters, and
    it arrives over a link they can only use once. A broken bell is logged, never
    allowed to fail the answer itself.
    """
    try:
        decision_word = {
            Exeat.GuardianDecision.APPROVED: "consented",
            Exeat.GuardianDecision.REJECTED: "declined consent",
        }.get(decision, "answered")

        house_id = exeat.student.house_id if exeat.student_id else None

        # Housemasters of the student's house are the primary audience;
        # admins and senior housemasters always see it too.
        profiles = UserProfile.objects.filter(user__is_active=True).select_related(
            "user", "user__housemaster"
        )

        # De-duplicate while preserving order.
        seen = set()
        unique_users = []
        for profile in profiles:
            housemaster = getattr(profile.user, "housemaster", None)
            is_house_hm = bool(house_id and housemaster and housemaster.house_id == house_id)
            if not (
                profile.is_admin
                or profile.is_domestic_head
                or profile.is_senior_housemaster
                or is_house_hm
            ):
                continue
            user = profile.user
            if user.pk not in seen:
                seen.add(user.pk)
                unique_users.append(user)

        from core.permissions import users_who_may_see

        unique_users = users_who_may_see(unique_users, exeat.student)
        if not unique_users:
            return

        url = reverse("core:exeat_detail", args=[exeat.pk])
        StaffNotification.objects.bulk_create(
            [
                StaffNotification(
                    user=user,
                    kind=StaffNotification.Kind.GUARDIAN_DECISION,
                    title=f"Guardian {decision_word} — {exeat.exeat_number}",
                    message=(
                        f"The guardian of {exeat.student.full_name} {decision_word} "
                        f"exeat {exeat.exeat_number} ({exeat.reason}). "
                        f"Departure: {exeat.expected_departure:%d %b %H:%M}."
                    ),
                    url=url,
                )
                for user in unique_users
            ]
        )
        from core.context_processors import invalidate_header_context_cache

        for user in unique_users:
            invalidate_header_context_cache(user.pk)
    except Exception:
        logger.warning(
            "Could not notify staff about the guardian decision on exeat %s",
            exeat.pk,
            exc_info=True,
        )
