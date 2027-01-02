from __future__ import annotations

import logging
import tempfile
import uuid
from contextlib import nullcontext
from datetime import timedelta
from functools import wraps
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from celery import shared_task
from django.conf import settings
from django.core.files import File
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

logger = logging.getLogger(__name__)


def _as_uuid(value):
    """Return ``value`` as a UUID instance, or ``None`` when it is not valid.

    Task arguments arrive from the broker as plain strings, so a value that is
    not a well-formed UUID would otherwise raise a ``ValidationError`` deep in
    the queryset and fail the task instead of being reported clearly.
    """
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (AttributeError, TypeError, ValueError):
        return None


def _tenant_context(tenant_schema):
    if not settings.TENANCY_ENABLED:
        return nullcontext()
    if not tenant_schema:
        raise ValueError("Tenant-scoped tasks require a tenant schema name.")
    from tenancy.models import Tenant

    tenant = Tenant.objects.filter(
        schema_name=tenant_schema,
        is_active=True,
    ).first()
    if tenant is None:
        raise ValueError(f"Active tenant schema '{tenant_schema}' was not found.")
    return tenant


def _with_tenant_schema(task_function):
    @wraps(task_function)
    def wrapped(*args, tenant_schema=None, **kwargs):
        with _tenant_context(tenant_schema):
            return task_function(*args, tenant_schema=tenant_schema, **kwargs)

    return wrapped


def _run_for_each_tenant(task, tenant_schema, operation):
    if not settings.TENANCY_ENABLED:
        return operation()
    if tenant_schema:
        with _tenant_context(tenant_schema):
            return operation()

    from tenancy.models import Tenant

    schemas = list(
        Tenant.objects.filter(is_active=True).values_list("schema_name", flat=True)
    )
    for schema_name in schemas:
        task.apply_async(kwargs={"tenant_schema": schema_name})
    return len(schemas)


@sensitive_variables()
def _send_privately(send, *args, **kwargs):
    """Keep codes, private links and the provider key out of error emails."""
    return send(*args, **kwargs)


@shared_task(bind=True, max_retries=4)
@_with_tenant_schema
def send_sms_delivery_task(
    self,
    delivery_id: str,
    tenant_schema: str | None = None,
) -> bool:
    from core.models import SMSConfiguration, SMSDelivery
    from core.services.sms import (
        detect_sms_encoding,
        enqueue_secondary_guardian_fallback,
        send_sms,
        sms_segment_count,
    )

    delivery_pk = _as_uuid(delivery_id)
    if delivery_pk is None:
        logger.error("SMS delivery %r has an invalid identifier", delivery_id)
        return False
    delivery = (
        SMSDelivery.objects.filter(pk=delivery_pk)
        .select_related(
            "exeat",
            "exeat__student",
            "exeat__created_by",
            "campaign",
            "campaign__created_by",
        )
        .first()
    )
    if delivery is None:
        logger.error("SMS delivery %s does not exist", delivery_id)
        return False
    if delivery.status == SMSDelivery.Status.SENT:
        return True
    if delivery.status == SMSDelivery.Status.PROCESSING:
        if not delivery.provider_reference:
            delivery.status = SMSDelivery.Status.AMBIGUOUS
            delivery.last_error = (
                "AMBIGUOUS: delivery was processing without a provider reference."
            )
            delivery.save(
                update_fields=["status", "last_error", "updated_at"]
            )
            logger.warning(
                "SMS delivery %s was marked ambiguous without a provider reference",
                delivery_id,
            )
            return False

        segments = sms_segment_count(delivery.message)
        reserve_key = f"sms-reserve:{delivery.pk}"
        if settings.TENANCY_ENABLED:
            from tenancy.models import Tenant
            from tenancy.services.sms_billing import finalize

            tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
            if tenant:
                finalize(
                    tenant,
                    segments,
                    idempotency_key=f"sms-finalize:{delivery.pk}",
                    reserve_key=reserve_key,
                    provider_reference=delivery.provider_reference,
                )
        delivery.status = SMSDelivery.Status.SENT
        delivery.sent_at = delivery.sent_at or timezone.now()
        delivery.last_error = ""
        delivery.save(
            update_fields=["status", "sent_at", "last_error", "updated_at"]
        )
        return True
    if not SMSConfiguration.is_enabled():
        logger.warning(
            "SMS delivery %s remains queued because SMS is disabled", delivery_id
        )
        return False
    if delivery.status != SMSDelivery.Status.QUEUED:
        return False
    segments = sms_segment_count(delivery.message)
    encoding = detect_sms_encoding(delivery.message)
    message_length = len(delivery.message)
    if (
        delivery.segment_count != segments
        or delivery.encoding != encoding
        or delivery.message_length != message_length
    ):
        delivery.segment_count = segments
        delivery.encoding = encoding
        delivery.message_length = message_length
        delivery.save(
            update_fields=["segment_count", "encoding", "message_length", "updated_at"]
        )

    from tenancy.entitlements import quota_guard, sms_quota_allows

    attempted_at = timezone.now()
    with transaction.atomic():
        # Check the monthly quota and claim the delivery while holding the
        # same tenant/quota lock, before reserving prepaid segments.
        with quota_guard("max_sms_monthly", schema_name=tenant_schema):
            if not sms_quota_allows(
                segments,
                exclude_delivery_id=delivery.pk,
                schema_name=tenant_schema,
            ):
                logger.warning(
                    "SMS delivery %s remains queued because the monthly SMS limit was reached",
                    delivery_id,
                )
                return False
            claimed = SMSDelivery.objects.filter(
                pk=delivery.pk,
                status=SMSDelivery.Status.QUEUED,
            ).update(
                status=SMSDelivery.Status.PROCESSING,
                attempts=F("attempts") + 1,
                last_attempted_at=attempted_at,
                updated_at=attempted_at,
            )
    if not claimed:
        return False

    delivery.status = SMSDelivery.Status.PROCESSING
    delivery.attempts += 1
    delivery.last_attempted_at = attempted_at

    message = delivery.message
    if delivery.event_type == SMSDelivery.EventType.STAFF_INVITE:
        # The saved message hides the code. The real one is made here and only
        # its hash is kept (D38).
        from core.services.staff_invites import sms_with_new_code

        message, problem = sms_with_new_code(delivery)
        if message is None:
            delivery.status = SMSDelivery.Status.FAILED
            delivery.last_error = problem
            delivery.save(update_fields=["status", "last_error", "updated_at"])
            return False

    elif delivery.event_type == SMSDelivery.EventType.PARENT_SIGN_IN:
        # As above: the code is made now and only its hash is kept (D52).
        from core.services.parent_portal import sms_with_new_code as parent_code

        message, problem = parent_code(delivery)
        if message is None:
            delivery.status = SMSDelivery.Status.FAILED
            delivery.last_error = problem
            delivery.save(update_fields=["status", "last_error", "updated_at"])
            return False

    initiator = (
        delivery.campaign.created_by
        if delivery.campaign_id and delivery.campaign.created_by_id
        else (
            delivery.exeat.created_by
            if delivery.exeat_id and delivery.exeat.created_by_id
            else None
        )
    )
    created_by_label = getattr(initiator, "username", "") or "system"
    reserve_key = f"sms-reserve:{delivery.pk}"
    if settings.TENANCY_ENABLED:
        from tenancy.models import SMSTransaction, Tenant
        from tenancy.services.sms_billing import reserve

        tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
        if tenant:
            if not SMSTransaction.objects.filter(
                idempotency_key=reserve_key
            ).exists():
                try:
                    reserve(
                        tenant,
                        segments,
                        recipient_count=1,
                        segments_per_recipient=segments,
                        encoding=encoding,
                        message_length=len(delivery.message),
                        delivery_ids=[str(delivery.pk)],
                        idempotency_key=reserve_key,
                        created_by=created_by_label,
                    )
                except ValueError as exc:
                    delivery.status = SMSDelivery.Status.FAILED
                    delivery.last_error = str(exc)
                    delivery.save(
                        update_fields=["status", "last_error", "updated_at"]
                    )
                    return False

    if _send_privately(
        send_sms,
        delivery.phone_number,
        message,
        delivery_id=str(delivery.pk),
    ):
        delivery.refresh_from_db(fields=["provider_reference"])
        if not delivery.provider_reference:
            delivery.status = SMSDelivery.Status.AMBIGUOUS
            delivery.last_error = (
                "AMBIGUOUS: provider accepted the request without a usable reference."
            )
            delivery.save(
                update_fields=["status", "last_error", "updated_at"]
            )
            return False
        if settings.TENANCY_ENABLED:
            from tenancy.models import Tenant
            from tenancy.services.sms_billing import finalize

            tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
            if tenant:
                finalize(
                    tenant,
                    segments,
                    idempotency_key=f"sms-finalize:{delivery.pk}",
                    reserve_key=reserve_key,
                    provider_reference=delivery.provider_reference,
                )
        delivery.status = SMSDelivery.Status.SENT
        delivery.sent_at = timezone.now()
        delivery.last_error = ""
        delivery.save(update_fields=["status", "sent_at", "last_error", "updated_at"])
        return True

    delivery.refresh_from_db(fields=["status", "last_error"])
    if delivery.status == SMSDelivery.Status.AMBIGUOUS:
        logger.warning(
            "SMS delivery %s has an ambiguous provider outcome; no retry or refund",
            delivery_id,
        )
        return False
    if delivery.status == SMSDelivery.Status.FAILED:
        if settings.TENANCY_ENABLED:
            from tenancy.models import Tenant
            from tenancy.services.sms_billing import refund

            tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
            if tenant:
                refund(
                    tenant,
                    segments,
                    idempotency_key=f"sms-refund:{delivery.pk}",
                    reserve_key=reserve_key,
                    provider_reference=delivery.provider_reference,
                    reason="SMS provider rejected the delivery.",
                    created_by=created_by_label,
                )
        fallback = enqueue_secondary_guardian_fallback(delivery)
        if fallback is None:
            from core.services.sms_alerts import notify_sms_delivery_failed
            notify_sms_delivery_failed(delivery)
        return False

    delivery.status = SMSDelivery.Status.AMBIGUOUS
    delivery.last_error = (
        "AMBIGUOUS: provider acceptance was not confirmed; manual reconciliation required."
    )
    delivery.save(
        update_fields=["status", "last_error", "updated_at"]
    )
    from core.services.sms_alerts import notify_sms_delivery_failed
    notify_sms_delivery_failed(
        delivery,
        failure_reason=(
            f"Delivery {delivery.pk} to {delivery.recipient_name or 'a recipient'} "
            "is provider-outcome uncertain. It will not be resent or refunded until "
            "manual reconciliation."
        ),
    )
    logger.warning(
        "SMS delivery %s ended with an uncertain outcome; no retry or refund",
        delivery_id,
    )
    return False


@shared_task
def dispatch_queued_sms_deliveries(tenant_schema: str | None = None) -> int:
    return _run_for_each_tenant(
        dispatch_queued_sms_deliveries,
        tenant_schema,
        _dispatch_queued_sms_deliveries_for_current_tenant,
    )


@shared_task
def check_sms_quota_low(tenant_schema: str | None = None) -> int | bool:
    return _run_for_each_tenant(
        check_sms_quota_low,
        tenant_schema,
        _check_sms_quota_low_for_current_tenant,
    )


@shared_task
def reconcile_subscription_lifecycle(tenant_schema: str | None = None) -> int:
    if tenant_schema:
        from tenancy.models import Tenant
        from tenancy.services.lifecycle import subscription_lifecycle

        tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
        return 1 if tenant and subscription_lifecycle(tenant) else 0

    from tenancy.services.lifecycle import reconcile_all_subscription_lifecycle

    return reconcile_all_subscription_lifecycle()


@shared_task
def process_platform_jobs() -> int:
    """Run queued Platform Console jobs, such as provisioning a new school."""
    from tenancy.services.jobs import process_platform_jobs as process_queued_jobs

    return process_queued_jobs()


def _check_sms_quota_low_for_current_tenant() -> bool:
    from core.models import SMSConfiguration
    from core.services.sms_alerts import notify_sms_quota_low

    if not SMSConfiguration.is_enabled():
        return False
    return notify_sms_quota_low()


@shared_task
def send_scheduled_report_emails(
    tenant_schema: str | None = None,
) -> int | dict[str, int]:
    from core.services.scheduled_reports import dispatch_due_report_emails

    return _run_for_each_tenant(
        send_scheduled_report_emails,
        tenant_schema,
        dispatch_due_report_emails,
    )


@shared_task
@_with_tenant_schema
def send_staff_invite_email_task(
    invite_id: str,
    tenant_schema: str | None = None,
) -> bool:
    from core.services.staff_invites import send_invite_email

    return send_invite_email(invite_id)


def _dispatch_queued_sms_deliveries_for_current_tenant() -> int:
    from core.models import SMSConfiguration, SMSDelivery
    from core.services.sms import enqueue_sms_delivery_task
    from core.services.sms_alerts import notify_sms_delivery_failed
    from core.services.staff_invites import send_waiting_emails

    # Staff invitation emails share this job, so schools need no new schedule.
    try:
        send_waiting_emails()
    except Exception:
        logger.exception("Waiting staff invitation emails could not be sent")

    tenant_schema = None
    if settings.TENANCY_ENABLED:
        from django_pgschemas.schema import get_current_schema

        schema = get_current_schema()
        tenant_schema = getattr(schema, "schema_name", None) if schema else None

    now = timezone.now()
    stale_hours = max(1, int(getattr(settings, "SMS_STALE_DELIVERY_HOURS", 24)))
    stale_cutoff = now - timedelta(hours=stale_hours)
    stale_deliveries = list(
        SMSDelivery.objects.filter(
            status__in=(SMSDelivery.Status.QUEUED, SMSDelivery.Status.PROCESSING),
            created_at__lt=stale_cutoff,
        ).order_by("updated_at")[:500]
    )
    for delivery in stale_deliveries:
        if delivery.status == SMSDelivery.Status.PROCESSING:
            SMSDelivery.objects.filter(pk=delivery.pk).update(
                status=SMSDelivery.Status.AMBIGUOUS,
                last_error=(
                    "AMBIGUOUS: stale processing delivery requires manual provider reconciliation."
                ),
                updated_at=now,
            )
            continue
        claimed = SMSDelivery.objects.filter(
            pk=delivery.pk,
            status__in=(SMSDelivery.Status.QUEUED, SMSDelivery.Status.PROCESSING),
            created_at__lt=stale_cutoff,
        ).update(
            status=SMSDelivery.Status.FAILED,
            last_error=(
                f"Expired from outbox after {stale_hours} hours without sending."
            ),
            updated_at=now,
        )
        if claimed:
            if settings.TENANCY_ENABLED and tenant_schema and tenant_schema != "public":
                from core.services.sms import sms_segment_count
                from tenancy.models import SMSTransaction, Tenant
                from tenancy.services.sms_billing import refund

                reserve_key = f"sms-reserve:{delivery.pk}"
                if SMSTransaction.objects.filter(idempotency_key=reserve_key).exists():
                    tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
                    if tenant:
                        refund_segments = (
                            delivery.segment_count or sms_segment_count(delivery.message)
                        )
                        refund(
                            tenant,
                            refund_segments,
                            idempotency_key=f"sms-refund:{delivery.pk}",
                            reserve_key=reserve_key,
                            provider_reference=delivery.provider_reference,
                            reason=(
                                f"Expired from outbox after {stale_hours} hours without sending."
                            ),
                        )
            delivery.status = SMSDelivery.Status.FAILED
            delivery.last_error = (
                f"Expired from outbox after {stale_hours} hours without sending."
            )
            notify_sms_delivery_failed(
                delivery,
                failure_reason=(
                    f"Delivery {delivery.pk} expired from the outbox after "
                    f"{stale_hours} hours without sending."
                ),
            )

    if not SMSConfiguration.is_enabled():
        return 0

    queued_ids = list(
        SMSDelivery.objects.filter(
            status=SMSDelivery.Status.QUEUED,
            scheduled_for__lte=now,
        )
        .order_by("created_at")
        .values_list("pk", flat=True)[:100]
    )
    for delivery_id in queued_ids:
        enqueue_sms_delivery_task(
            delivery_id,
            tenant_schema=tenant_schema,
            force_immediate=True,
        )
    return len(queued_ids)


@shared_task(bind=True, max_retries=4)
@_with_tenant_schema
def send_whatsapp_delivery_task(
    self,
    delivery_id: str,
    tenant_schema: str | None = None,
) -> bool:
    from core.models import WhatsAppConfiguration, WhatsAppDelivery
    from core.services.whatsapp import WhatsAppAPIError, send_whatsapp_template

    delivery_pk = _as_uuid(delivery_id)
    if delivery_pk is None:
        logger.error("WhatsApp delivery %r has an invalid identifier", delivery_id)
        return False
    delivery = WhatsAppDelivery.objects.filter(pk=delivery_pk).first()
    if delivery is None:
        logger.error("WhatsApp delivery %s does not exist", delivery_id)
        return False
    if delivery.status in (
        WhatsAppDelivery.Status.SENT,
        WhatsAppDelivery.Status.DELIVERED,
        WhatsAppDelivery.Status.READ,
    ):
        return True
    if not WhatsAppConfiguration.is_enabled():
        logger.warning(
            "WhatsApp delivery %s remains queued because WhatsApp is disabled",
            delivery_id,
        )
        return False
    if delivery.status != WhatsAppDelivery.Status.QUEUED:
        return False

    attempted_at = timezone.now()
    claimed = WhatsAppDelivery.objects.filter(
        pk=delivery.pk,
        status=WhatsAppDelivery.Status.QUEUED,
    ).update(
        status=WhatsAppDelivery.Status.PROCESSING,
        attempts=F("attempts") + 1,
        last_attempted_at=attempted_at,
        updated_at=attempted_at,
    )
    if not claimed:
        return False
    delivery.status = WhatsAppDelivery.Status.PROCESSING
    delivery.attempts += 1
    delivery.last_attempted_at = attempted_at

    try:
        provider_reference = send_whatsapp_template(delivery)
    except WhatsAppAPIError as error:
        delivery.last_error = str(error)[:4000]
        if error.retryable and self.request.retries < self.max_retries:
            delay = min(2 ** (self.request.retries + 1), 300)
            delivery.status = WhatsAppDelivery.Status.QUEUED
            delivery.scheduled_for = timezone.now() + timedelta(seconds=delay)
            delivery.save(
                update_fields=[
                    "status",
                    "last_error",
                    "scheduled_for",
                    "updated_at",
                ]
            )
            raise self.retry(exc=error, countdown=delay)
        delivery.status = WhatsAppDelivery.Status.FAILED
        delivery.save(
            update_fields=["status", "last_error", "updated_at"]
        )
        logger.error(
            "WhatsApp delivery %s failed after %s attempts: %s",
            delivery_id,
            delivery.attempts,
            error,
        )
        return False

    delivery.status = WhatsAppDelivery.Status.SENT
    delivery.provider_reference = provider_reference
    delivery.sent_at = timezone.now()
    delivery.last_error = ""
    delivery.save(
        update_fields=[
            "status",
            "provider_reference",
            "sent_at",
            "last_error",
            "updated_at",
        ]
    )
    return True


@shared_task(bind=True, max_retries=3)
@_with_tenant_schema
def send_whatsapp_session_message_task(
    self,
    message_id: str,
    tenant_schema: str | None = None,
) -> bool:
    """Dispatch a queued two-way bot or staff WhatsApp reply inside the 24h window."""
    from django.core.cache import cache

    message_pk = _as_uuid(message_id)
    if message_pk is None:
        logger.error("WhatsApp session message %r has an invalid identifier", message_id)
        return False
    # The periodic dispatch may queue a reply that is already being sent.
    sending_key = f"whatsapp:sending:{message_pk}"
    if not cache.add(sending_key, True, timeout=120):
        return False
    try:
        return _send_whatsapp_session_message(self, message_pk)
    finally:
        cache.delete(sending_key)


def _send_whatsapp_session_message(task, message_pk) -> bool:
    from django.conf import settings as django_settings
    from core.models import WhatsAppConfiguration, WhatsAppMessage
    from core.services.whatsapp import WhatsAppAPIError, dispatch_whatsapp_message

    message_id = str(message_pk)
    message = (
        WhatsAppMessage.objects.select_related("conversation")
        .filter(pk=message_pk)
        .first()
    )
    if message is None:
        logger.error("WhatsApp session message %s does not exist", message_id)
        return False
    if message.delivery_status in (
        WhatsAppMessage.DeliveryStatus.SENT,
        WhatsAppMessage.DeliveryStatus.DELIVERED,
        WhatsAppMessage.DeliveryStatus.READ,
    ):
        return True
    if not WhatsAppConfiguration.is_enabled():
        logger.warning(
            "WhatsApp session message %s skipped because WhatsApp is disabled",
            message_id,
        )
        return False
    if message.delivery_status != WhatsAppMessage.DeliveryStatus.QUEUED:
        return False

    try:
        provider_reference = dispatch_whatsapp_message(message)
    except WhatsAppAPIError as error:
        message.last_error = str(error)[:4000]
        is_eager = bool(getattr(django_settings, "CELERY_TASK_ALWAYS_EAGER", False))
        called_directly = bool(getattr(task.request, "called_directly", False))
        if (
            error.retryable
            and not is_eager
            and not called_directly
            and task.request.retries < task.max_retries
        ):
            delay = min(2 ** (task.request.retries + 1), 60)
            message.save(update_fields=["last_error", "updated_at"])
            raise task.retry(exc=error, countdown=delay)
        message.delivery_status = WhatsAppMessage.DeliveryStatus.FAILED
        message.save(update_fields=["delivery_status", "last_error", "updated_at"])
        logger.error(
            "WhatsApp session message %s failed: %s",
            message_id,
            error,
        )
        return False

    now = timezone.now()
    message.delivery_status = WhatsAppMessage.DeliveryStatus.SENT
    message.provider_message_id = provider_reference
    message.last_error = ""
    message.save(
        update_fields=[
            "delivery_status",
            "provider_message_id",
            "last_error",
            "updated_at",
        ]
    )
    message.conversation.last_outbound_at = now
    message.conversation.save(update_fields=["last_outbound_at", "updated_at"])
    return True


@shared_task
def dispatch_queued_whatsapp_deliveries(
    tenant_schema: str | None = None,
) -> int:
    return _run_for_each_tenant(
        dispatch_queued_whatsapp_deliveries,
        tenant_schema,
        _dispatch_queued_whatsapp_deliveries_for_current_tenant,
    )


def _requeue_stranded_whatsapp_replies(tenant_schema: str | None) -> int:
    """Resend replies that never left, or fail them once Meta's window has closed."""
    from core.models import WhatsAppMessage

    now = timezone.now()
    window_start = now - timedelta(hours=24)
    stranded = WhatsAppMessage.objects.filter(
        direction=WhatsAppMessage.Direction.OUTBOUND,
        delivery_status=WhatsAppMessage.DeliveryStatus.QUEUED,
        # Longer than every retry of the first attempt takes.
        updated_at__lt=now - timedelta(minutes=5),
    )
    stranded.exclude(conversation__last_inbound_at__gt=window_start).update(
        delivery_status=WhatsAppMessage.DeliveryStatus.FAILED,
        last_error="Not sent: the 24-hour reply window closed first.",
        updated_at=now,
    )
    message_ids = list(
        stranded.filter(conversation__last_inbound_at__gt=window_start)
        .order_by("created_at")
        .values_list("pk", flat=True)[:100]
    )
    for message_id in message_ids:
        send_whatsapp_session_message_task.apply_async(
            args=[str(message_id)],
            kwargs={"tenant_schema": tenant_schema},
        )
    return len(message_ids)


def _dispatch_queued_whatsapp_deliveries_for_current_tenant() -> int:
    from core.models import WhatsAppConfiguration, WhatsAppDelivery
    from core.services.whatsapp import is_whatsapp_available_for_current_tenant

    if (
        not WhatsAppConfiguration.is_enabled()
        or not is_whatsapp_available_for_current_tenant()
    ):
        return 0
    now = timezone.now()
    WhatsAppDelivery.objects.filter(
        status=WhatsAppDelivery.Status.PROCESSING,
        last_attempted_at__lt=now - timedelta(minutes=5),
    ).update(
        status=WhatsAppDelivery.Status.QUEUED,
        scheduled_for=now,
        last_error="Recovered stale processing delivery",
        updated_at=now,
    )
    queued_ids = list(
        WhatsAppDelivery.objects.filter(
            status=WhatsAppDelivery.Status.QUEUED,
            scheduled_for__lte=now,
        )
        .order_by("created_at")
        .values_list("pk", flat=True)[:100]
    )
    from core.services.whatsapp import _pilot_tenant_schema

    schema_name = _pilot_tenant_schema()
    for delivery_id in queued_ids:
        send_whatsapp_delivery_task.apply_async(
            args=[str(delivery_id)],
            kwargs={"tenant_schema": schema_name},
        )
    return len(queued_ids) + _requeue_stranded_whatsapp_replies(schema_name)


@shared_task
def enqueue_overdue_exeat_reminders(tenant_schema: str | None = None) -> int:
    return _run_for_each_tenant(
        enqueue_overdue_exeat_reminders,
        tenant_schema,
        _enqueue_overdue_exeat_reminders_for_current_tenant,
    )


def _enqueue_overdue_exeat_reminders_for_current_tenant() -> int:
    from core.models import (
        Exeat,
        ExeatReconciliation,
        SMSConfiguration,
        SMSDelivery,
        WhatsAppConfiguration,
        WhatsAppDelivery,
    )
    from core.services.late_returns import (
        notify_missed_return,
        notify_unconfirmed_departure,
        open_late_return_incident,
    )
    from core.services.exeat_workflow import notify_overdue_reviews
    from core.services.sms import enqueue_exeat_event_sms
    from tenancy.entitlements import feature_enabled

    # Incidents and in-app escalation notifications run independently of either
    # messaging channel; reminders are queued by the channels enabled per school.
    messaging_enabled = (
        SMSConfiguration.is_enabled() or WhatsAppConfiguration.is_enabled()
    )
    now = timezone.now()
    active_exeats = (
        Exeat.objects.filter(status=Exeat.Status.APPROVED)
        .filter(
            Q(
                movement__actual_departure__isnull=False,
                movement__actual_return__isnull=True,
            )
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
        )
        .select_related("student", "student__guardian", "student__house")
    )
    unresolved_exeats = (
        Exeat.objects.filter(
            status=Exeat.Status.APPROVED,
            expected_return__lte=now,
            movement__actual_departure__isnull=True,
            reconciliation__isnull=True,
        )
        .select_related("student", "student__house")
    )

    # Schools without this feature cannot open the review page.
    if feature_enabled("movement_safety"):
        notify_overdue_reviews(now=now)

    count = 0
    for exeat in unresolved_exeats:
        notify_unconfirmed_departure(exeat, detected_at=now)

    for exeat in active_exeats:
        if not exeat.expected_return or now < exeat.expected_return:
            continue

        # D3 first stage: alert the Housemaster as soon as the return is missed,
        # before the incident threshold opens a formal investigation.
        notify_missed_return(exeat, detected_at=now)

        # Create or escalate the written late-return incident.  This is
        # idempotent: repeated task runs only notify when the escalation level
        # changes.
        open_late_return_incident(exeat, detected_at=now, source="scheduled task")

        if not messaging_enabled:
            continue

        reminder_number = int(
            (now - exeat.expected_return).total_seconds()
            // timedelta(days=1).total_seconds()
        )
        # Within the first 24 hours the first-stage warning is the guardian
        # message. Daily reminders begin on day one so the guardian is not sent
        # two duplicate transactional messages in the same run.
        occurrence_key = "first" if reminder_number == 0 else str(reminder_number)
        existing_key_prefix = f"{SMSDelivery.EventType.OVERDUE}:{exeat.pk}:"
        if SMSDelivery.objects.filter(
            exeat=exeat,
            event_type=SMSDelivery.EventType.OVERDUE,
            dedupe_key__startswith=existing_key_prefix,
            dedupe_key__endswith=f":{occurrence_key}",
        ).exists():
            continue

        whatsapp_deliveries = []
        if WhatsAppConfiguration.is_enabled():
            from core.services.whatsapp import enqueue_exeat_event_whatsapp

            whatsapp_deliveries = enqueue_exeat_event_whatsapp(
                exeat,
                WhatsAppDelivery.EventType.OVERDUE,
                occurrence_key=occurrence_key,
            )
        sms_deliveries = (
            enqueue_exeat_event_sms(
                exeat,
                SMSDelivery.EventType.OVERDUE,
                occurrence_key=occurrence_key,
            )
            if SMSConfiguration.is_enabled()
            else []
        )
        count += len(whatsapp_deliveries) + len(sms_deliveries)
    return count


@shared_task
def expire_unfinished_roll_calls(tenant_schema: str | None = None) -> int:
    return _run_for_each_tenant(
        expire_unfinished_roll_calls,
        tenant_schema,
        _expire_unfinished_roll_calls_for_current_tenant,
    )


def _expire_unfinished_roll_calls_for_current_tenant() -> int:
    from core.models import RollCallNotification, RollCallSession
    from core.services.operational import get_operational_settings, roll_call_timeout

    now = timezone.now()
    timeout = roll_call_timeout()
    configured_minutes = get_operational_settings().roll_call_timeout_minutes
    expired_ids = RollCallSession.objects.filter(
        status=RollCallSession.Status.IN_PROGRESS,
        created_at__lte=now - timeout,
    ).values_list("pk", flat=True)[:100]

    expired_count = 0
    for session_id in expired_ids:
        with transaction.atomic():
            session = (
                RollCallSession.objects.select_for_update(of=("self",))
                .select_related("created_by", "conducted_by__user", "house")
                .filter(
                    pk=session_id,
                    status=RollCallSession.Status.IN_PROGRESS,
                    created_at__lte=now - timeout,
                )
                .first()
            )
            if session is None:
                continue

            owner = session.created_by
            if owner is None and session.conducted_by_id:
                owner = session.conducted_by.user
            if owner is not None:
                RollCallNotification.objects.create(
                    user=owner,
                    title="Unfinished roll call expired",
                    message=(
                        f"The {session.get_session_type_display()} for "
                        f"{session.house.name} expired because it was not "
                        f"completed within {configured_minutes} minutes. Its "
                        "attendance records were preserved for review."
                    ),
                )
            else:
                logger.warning(
                    "Expired roll call %s has no creator to notify",
                    session.pk,
                )
            session.status = RollCallSession.Status.EXPIRED
            note = (
                "Expired automatically after the configured "
                f"{configured_minutes}-minute completion window; attendance "
                "records retained for review."
            )
            session.notes = (
                f"{session.notes.rstrip()}\n{note}" if session.notes else note
            )
            session.save(update_fields=["status", "notes", "updated_at"])
            expired_count += 1
    return expired_count


@shared_task
def phase_out_shs3_students(tenant_schema: str | None = None) -> int:
    return _run_for_each_tenant(
        phase_out_shs3_students,
        tenant_schema,
        _phase_out_shs3_students_for_current_year,
    )


def _phase_out_shs3_students_for_current_year() -> int:
    """Complete final-year students, at any level, once their year has ended.

    ``AcademicYear.students_phased_out_at`` is left alone: it records the whole
    rollover, and setting it here would stop the other classes being promoted.
    """
    from core.models import Student, StudentProgressionRecord
    from core.services.student_progression import complete_student

    completed = 0
    with transaction.atomic():
        students = (
            Student.objects.select_for_update(of=("self",))
            .filter(
                status=Student.EnrollmentStatus.ENROLLED,
                expected_completion_year__end_date__lte=timezone.localdate(),
                # Someone enrolled after the year ended belongs to the next one.
                created_at__date__lte=F("expected_completion_year__end_date"),
            )
            # A student put back on the roll after completing that year was
            # returned on purpose.
            .exclude(
                Exists(
                    StudentProgressionRecord.objects.filter(
                        student=OuterRef("pk"),
                        event=StudentProgressionRecord.Event.PHASED_OUT,
                        academic_year=OuterRef("expected_completion_year"),
                    )
                )
            )
            .select_related("class_group", "expected_completion_year")
            .order_by("pk")
        )
        for student in students:
            if student.is_terminal_cohort:
                complete_student(student, student.expected_completion_year)
                completed += 1
    return completed


@shared_task
def cleanup_expired_student_id_exports(tenant_schema: str | None = None) -> int:
    return _run_for_each_tenant(
        cleanup_expired_student_id_exports,
        tenant_schema,
        _cleanup_expired_student_id_exports_for_current_tenant,
    )


def _cleanup_expired_student_id_exports_for_current_tenant() -> int:
    from core.models import StudentIDExport
    from core.services.student_id_images import (
        student_id_export_name,
        student_id_export_storage,
    )

    storage = student_id_export_storage()
    StudentIDExport.objects.filter(
        Q(status=StudentIDExport.Status.PROCESSING)
        & (
            Q(lease_expires_at__isnull=True)
            | Q(lease_expires_at__lte=timezone.now())
        ),
    ).update(
        status=StudentIDExport.Status.QUEUED,
        error_message="Recovered after an interrupted export worker.",
        worker_id="",
        lease_expires_at=None,
        updated_at=timezone.now(),
    )
    expired_exports = StudentIDExport.objects.filter(
        expires_at__lte=timezone.now(),
        status__in=(
            StudentIDExport.Status.COMPLETED,
            StudentIDExport.Status.FAILED,
        ),
    )
    deleted_count = 0
    for export in expired_exports.iterator():
        name = student_id_export_name(export.archive_name)
        try:
            storage.delete(name)
        except OSError:
            logger.exception(
                "Could not delete expired student ID export archive %s",
                export.archive_name,
            )
            continue
        export.delete()
        deleted_count += 1
    return deleted_count


@shared_task
def send_daily_boarding_digest(tenant_schema: str | None = None) -> int:
    """Generate daily morning boarding digest for staff."""
    return _run_for_each_tenant(
        send_daily_boarding_digest,
        tenant_schema,
        _send_daily_boarding_digest_for_current_tenant,
    )


def _send_daily_boarding_digest_for_current_tenant() -> int:
    from core.services.daily_digest import generate_daily_boarding_digest

    return generate_daily_boarding_digest()


@shared_task
def backup_active_tenants() -> dict:
    """Run scheduled database backups for active tenant or public schema."""
    from django.core.management import call_command
    from core.models import StaffNotification, UserProfile, StaffRole

    errors = []
    backed_up = 0

    def _notify_admins(scope_label: str, err_msg: str) -> None:
        admin_profiles = UserProfile.objects.filter(
            user__is_active=True,
            role__in=(StaffRole.HEADMASTER, StaffRole.ADMIN),
        ).select_related("user")
        for profile in admin_profiles:
            StaffNotification.objects.create(
                user=profile.user,
                kind=StaffNotification.Kind.SYSTEM_ALERT,
                title="Scheduled Backup Alert",
                message=f"Backup failed for {scope_label}: {err_msg[:400]}",
            )

    if getattr(settings, "TENANCY_ENABLED", False):
        from tenancy.models import Tenant

        tenants = list(Tenant.objects.filter(is_active=True))
        for tenant in tenants:
            try:
                result = call_command(
                    "tenant_backup",
                    schema=tenant.schema_name,
                    include_media=True,
                    allow_empty_media=True,
                    verify=True,
                    offsite=bool(
                        getattr(settings, "BACKUP_OFFSITE_BUCKET", "")
                        and getattr(settings, "BACKUP_KMS_KEY_ID", "")
                    ),
                    verbosity=0,
                )
                if isinstance(result, dict) and result.get("status") != "success":
                    raise RuntimeError(result.get("error") or "Tenant backup failed.")
                backed_up += 1
            except Exception as e:
                logger.exception(
                    "Scheduled backup failed for tenant %s", tenant.schema_name
                )
                errors.append((tenant, f"{tenant.name} ({tenant.schema_name}): {e}"))
        for tenant, err_msg in errors:
            try:
                with tenant:
                    _notify_admins(tenant.name, err_msg)
            except Exception:
                logger.exception(
                    "Failed notifying admins for backup failure in %s",
                    tenant.schema_name,
                )
    else:
        try:
            result = call_command(
                "tenant_backup",
                schema="public",
                include_media=True,
                allow_empty_media=True,
                verify=True,
                offsite=bool(
                    getattr(settings, "BACKUP_OFFSITE_BUCKET", "")
                    and getattr(settings, "BACKUP_KMS_KEY_ID", "")
                ),
                verbosity=0,
            )
            if isinstance(result, dict) and result.get("status") != "success":
                raise RuntimeError(result.get("error") or "Tenant backup failed.")
            backed_up += 1
        except Exception as e:
            logger.exception("Scheduled backup failed for single-school public schema")
            errors.append((None, str(e)))
            try:
                _notify_admins("default schema", str(e))
            except Exception:
                logger.exception(
                    "Failed notifying single-school admins of backup failure"
                )

    return {"backed_up": backed_up, "errors": len(errors)}


@shared_task(bind=True, max_retries=3, default_retry_delay=15)
@_with_tenant_schema
def process_whatsapp_webhook_payload_task(
    self,
    *,
    payload: dict,
    tenant_schema: str | None = None,
) -> dict:
    """Process WhatsApp webhook payloads off the HTTP request thread."""
    from core.services.whatsapp import (
        process_webhook_messages,
        process_webhook_statuses,
    )

    statuses = process_webhook_statuses(payload)
    replies = process_webhook_messages(payload)
    return {"statuses": statuses, "replies": replies}


@shared_task(bind=True, max_retries=0)
@_with_tenant_schema
def generate_timetable_async_task(
    self,
    *,
    academic_year_id: str,
    triggered_by_id: int | None = None,
    tenant_schema: str | None = None,
) -> dict:
    """Generate a timetable in a Celery worker and cache progress."""
    from django.contrib.auth import get_user_model
    from django.core.cache import cache

    from core.models import AcademicYear
    from core.services.timetable import GeneticTimetableGeneratorV2

    year_pk = _as_uuid(academic_year_id)
    if year_pk is None:
        raise ValueError("A valid academic year ID is required.")

    progress_key = (
        f"timetable_gen:{tenant_schema or 'public'}:{academic_year_id}"
    )
    cache.set(
        progress_key,
        {"state": "running", "percent": 5, "stage": "Initializing solver"},
        timeout=3600,
    )

    def _on_progress(percent: int, stage: str):
        cache.set(
            progress_key,
            {
                "state": "running",
                "percent": int(percent),
                "stage": str(stage),
            },
            timeout=3600,
        )

    actor = None
    if triggered_by_id:
        actor = get_user_model().objects.filter(pk=triggered_by_id).first()
    academic_year = AcademicYear.objects.filter(pk=year_pk).first()
    if academic_year is None:
        cache.set(
            progress_key,
            {"state": "failed", "percent": 100, "stage": "Academic year not found"},
            timeout=3600,
        )
        raise ValueError("Academic year not found.")

    try:
        generator = GeneticTimetableGeneratorV2(academic_year=academic_year)
        result = generator.generate(
            triggered_by=actor,
            progress_callback=_on_progress,
        )
        stats = result.get("stats", {})
        cache.set(
            progress_key,
            {
                "state": "completed",
                "percent": 100,
                "stage": "Completed",
                "success": bool(result.get("success")),
                "stats": stats,
            },
            timeout=3600,
        )
        return {"success": bool(result.get("success")), "stats": stats}
    except Exception as exc:
        logger.exception("Async timetable generation failed for %s", academic_year_id)
        cache.set(
            progress_key,
            {"state": "failed", "percent": 100, "stage": str(exc)},
            timeout=3600,
        )
        raise


@shared_task
@_with_tenant_schema
def generate_student_id_export(
    export_id: str,
    public_origin: str,
    tenant_schema: str | None = None,
) -> bool:
    from core.models import SchoolConfiguration, Student, StudentIDExport
    from core.services.student_id_images import (
        render_student_card_side,
        safe_student_folder_name,
        student_id_export_name,
        student_id_export_storage,
    )

    export_pk = _as_uuid(export_id)
    if export_pk is None:
        logger.error("Student ID export %r has an invalid identifier", export_id)
        return False
    export = StudentIDExport.objects.filter(pk=export_pk).first()
    if export is None:
        logger.error("Student ID export %s does not exist", export_id)
        return False
    from tenancy.entitlements import feature_enabled

    if not feature_enabled("student_id_cards"):
        export.status = StudentIDExport.Status.FAILED
        export.error_message = (
            "This tenant's subscription does not include student ID cards."
        )
        export.finished_at = timezone.now()
        export.save(
            update_fields=["status", "error_message", "finished_at", "updated_at"]
        )
        return False
    if export.status != StudentIDExport.Status.QUEUED:
        logger.warning(
            "Student ID export %s was not queued (status: %s)",
            export_id,
            export.status,
        )
        return False

    worker_id = uuid.uuid4().hex
    claimed = StudentIDExport.objects.filter(
        pk=export.pk,
        status=StudentIDExport.Status.QUEUED,
    ).update(
        status=StudentIDExport.Status.PROCESSING,
        total_students=0,
        processed_students=0,
        worker_id=worker_id,
        lease_expires_at=timezone.now() + timedelta(hours=1),
        updated_at=timezone.now(),
    )
    if claimed != 1:
        logger.warning(
            "Student ID export %s was claimed by another worker",
            export_id,
        )
        return False

    students = (
        Student.objects.filter(status=Student.EnrollmentStatus.ENROLLED)
        .select_related("programme", "house", "class_group")
        .order_by("full_name", "admission_no")
    )
    school_configuration = SchoolConfiguration.get_solo()
    total_students = students.count()
    if not total_students:
        StudentIDExport.objects.filter(
            pk=export.pk,
            worker_id=worker_id,
            status=StudentIDExport.Status.PROCESSING,
            lease_expires_at__gt=timezone.now(),
        ).update(
            status=StudentIDExport.Status.FAILED,
            error_message="There are no enrolled students to export.",
            finished_at=timezone.now(),
            worker_id="",
            lease_expires_at=None,
            updated_at=timezone.now(),
        )
        return False

    StudentIDExport.objects.filter(
        pk=export.pk,
        worker_id=worker_id,
        status=StudentIDExport.Status.PROCESSING,
        lease_expires_at__gt=timezone.now(),
    ).update(
        total_students=total_students,
        lease_expires_at=timezone.now() + timedelta(hours=1),
        updated_at=timezone.now(),
    )

    storage = student_id_export_storage()
    attempt_name = f"{Path(export.archive_name).stem}-{worker_id}.zip"
    archive_name = student_id_export_name(attempt_name)
    extension = (
        "png" if export.image_format == StudentIDExport.ImageFormat.PNG else "jpg"
    )
    temporary_path = None
    try:
        # Build the archive on local scratch space, then upload the finished ZIP
        # to the shared private storage. This keeps the worker's temp files off
        # shared storage and means the web service can read the archive back
        # even when the two run on separate machines.
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as handle:
            temporary_path = Path(handle.name)
        with ZipFile(temporary_path, "w", compression=ZIP_DEFLATED) as archive:
            for processed, student in enumerate(
                students.iterator(chunk_size=100), start=1
            ):
                if not StudentIDExport.objects.filter(
                    pk=export.pk,
                    worker_id=worker_id,
                    status=StudentIDExport.Status.PROCESSING,
                    lease_expires_at__gt=timezone.now(),
                ).exists():
                    logger.warning(
                        "Student ID export %s lost or expired its worker lease",
                        export_id,
                    )
                    return False
                folder_name = safe_student_folder_name(student)
                public_url = (
                    f"{public_origin.rstrip('/')}"
                    f"{reverse('core:public_student_exeat', args=[student.public_token])}"
                )
                for side in ("front", "back"):
                    image_bytes = render_student_card_side(
                        student=student,
                        school_configuration=school_configuration,
                        public_url=public_url,
                        layout=export.layout,
                        side=side,
                        image_format=export.image_format,
                    )
                    archive.writestr(
                        f"{folder_name}/{side}.{extension}",
                        image_bytes,
                    )
                renewed = StudentIDExport.objects.filter(
                    pk=export.pk,
                    worker_id=worker_id,
                    status=StudentIDExport.Status.PROCESSING,
                    lease_expires_at__gt=timezone.now(),
                ).update(
                    processed_students=processed,
                    lease_expires_at=timezone.now() + timedelta(hours=1),
                    updated_at=timezone.now(),
                )
                if renewed != 1:
                    logger.warning(
                        "Student ID export %s lost or expired its worker lease during progress",
                        export_id,
                    )
                    return False

        with temporary_path.open("rb") as source:
            saved_name = storage.save(archive_name, File(source))
        if saved_name != archive_name:
            raise RuntimeError(
                f"Export archive was stored as {saved_name!r} instead of "
                f"{archive_name!r}."
            )

        completed = StudentIDExport.objects.filter(
            pk=export.pk,
            worker_id=worker_id,
            status=StudentIDExport.Status.PROCESSING,
            lease_expires_at__gt=timezone.now(),
        ).update(
            status=StudentIDExport.Status.COMPLETED,
            archive_name=attempt_name,
            processed_students=total_students,
            finished_at=timezone.now(),
            error_message="",
            worker_id="",
            lease_expires_at=None,
            updated_at=timezone.now(),
        )
        if completed != 1:
            logger.warning(
                "Student ID export %s lost its worker lease before completion",
                export_id,
            )
            return False
        return True
    except Exception as error:
        owns_export = StudentIDExport.objects.filter(
            pk=export.pk,
            worker_id=worker_id,
            status=StudentIDExport.Status.PROCESSING,
            lease_expires_at__gt=timezone.now(),
        ).exists()
        if not owns_export:
            logger.warning(
                "Stale worker for student ID export %s ignored an old failure",
                export_id,
            )
            return False
        try:
            storage.delete(archive_name)
        except Exception:  # noqa: BLE001 - never mask the original failure
            logger.exception(
                "Could not remove partial student ID export archive %s",
                archive_name,
            )
        StudentIDExport.objects.filter(
            pk=export.pk,
            worker_id=worker_id,
            status=StudentIDExport.Status.PROCESSING,
        ).update(
            status=StudentIDExport.Status.FAILED,
            error_message=str(error),
            finished_at=timezone.now(),
            worker_id="",
            lease_expires_at=None,
            updated_at=timezone.now(),
        )
        logger.exception("Student ID export %s failed", export_id)
        raise
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
