"""Approval and dispatch workflow for guardian group SMS campaigns."""

import hashlib
import logging

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django_pgschemas.schema import get_current_schema

from core.models import (
    AuditEvent,
    ClassGroup,
    ClassYear,
    GroupSMSCampaign,
    SchoolConfiguration,
    SMSConfiguration,
    SMSDelivery,
    StaffNotification,
    Student,
    UserProfile,
    get_user_profile,
)
from core.permissions import (
    DOMESTIC_LEADERSHIP_ROLES,
    campus_filter_q,
    get_campus_scope,
)
from core.services.headmaster import can_give_second_approval, has_final_say
from core.services.school_levels import Cohort, class_cohort, cohort_q
from core.services.sms import (
    enqueue_sms_delivery_task,
    normalize_phone_number,
    sms_segment_count,
)
from core.services.sms_optout import opted_out_numbers
from tenancy.entitlements import quota_guard, sms_quota_allows

logger = logging.getLogger(__name__)
IDEMPOTENCY_WINDOW_SECONDS = 120


def _reserve_campaign_submission(
    *,
    actor,
    scope,
    house,
    message,
    form,
    campus=None,
    emergency_reason="",
):
    fingerprint = "\0".join(
        (
            str(actor.pk),
            str(scope),
            str(getattr(house, "pk", "")),
            str(getattr(campus, "pk", "")),
            (form or "").strip(),
            message,
            (emergency_reason or "").strip(),
        )
    )
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
    key = f"sms-send:{digest}"
    marker = f"pending:{actor.pk}"
    if cache.add(key, marker, timeout=IDEMPOTENCY_WINDOW_SECONDS):
        return key, None

    value = cache.get(key)
    if value and not str(value).startswith("pending:"):
        campaign = GroupSMSCampaign.objects.filter(pk=value).first()
        if campaign is not None:
            return key, campaign
    raise ValidationError(
        "An identical SMS submission is already being processed. "
        "Wait briefly before trying again."
    )


def _remember_campaign_submission(key, campaign):
    cache.set(key, str(campaign.pk), timeout=IDEMPOTENCY_WINDOW_SECONDS)


def _require_campaign_approver(actor, campaign):
    if not can_give_second_approval(actor, campaign.created_by):
        raise PermissionDenied(
            "Only the Headmaster may approve or reject group SMS campaigns."
        )


def _require_campaign_composer(actor):
    profile = get_user_profile(actor)
    if not actor.is_superuser and (
        not profile or not profile.has_role(*DOMESTIC_LEADERSHIP_ROLES)
    ):
        raise PermissionDenied(
            "Only an administrator or Assistant Headmaster (Domestic) may compose group SMS campaigns."
        )


FORM_SCOPES = (GroupSMSCampaign.Scope.FORM, GroupSMSCampaign.Scope.FORM_IN_HOUSE)


def visible_group_sms_campaigns(user, queryset=None):
    """Campaigns ``user`` may see: their own campus's and those for every campus.

    A campaign without a campus is addressed to the whole school, so campus staff
    see it too, unless it went to a house that is not on their campus.
    """
    if queryset is None:
        queryset = GroupSMSCampaign.objects.all()
    campus = get_campus_scope(user)
    if campus is None:
        return queryset
    return queryset.filter(
        Q(campus=campus)
        | Q(campus__isnull=True, house__isnull=True)
        | Q(campus__isnull=True, house__campus=campus)
    )


def _resolve_campaign_campus(actor, campus, house, *, every_campus=False):
    """Return the campus a send is limited to, or None for every campus.

    Staff assigned to a campus always send to it. Only an emergency broadcast may
    pass ``every_campus`` to go wider.
    """
    own_campus = get_campus_scope(actor)
    if own_campus is not None:
        if campus is not None and campus.pk != own_campus.pk:
            raise PermissionDenied("You may only message guardians on your own campus.")
        if house is not None and house.campus_id != own_campus.pk:
            raise ValidationError("Choose a house on your own campus.")
        return None if every_campus else own_campus
    if every_campus:
        return None
    if (
        campus is not None
        and house is not None
        and house.campus_id
        and house.campus_id != campus.pk
    ):
        raise ValidationError("The chosen house is not on the chosen campus.")
    return campus


def _filter_students_by_campus(students, campus):
    if campus is None:
        return students
    return students.filter(
        campus_filter_q(campus, fallback_campus_lookups=("house__campus_id",))
    )


def _clean_class_year(scope, form):
    """The stored class year for ``scope``, or blank when it does not use one."""
    if scope not in FORM_SCOPES:
        return ""
    year = ClassYear.parse(form)
    if year is None:
        raise ValidationError("Choose a class year for this recipient group.")
    return year.value


def describe_recipient_group(scope, form="", house=None, campus=None):
    """Name the recipient group the way a guardian would expect to read it."""
    label = _describe_scope(scope, form, house)
    return f"{label}, {campus.name}" if campus is not None else label


def _describe_scope(scope, form, house):
    year = ClassYear.parse(form)
    year_name = year.label if year else "One class year"
    house_name = getattr(house, "name", None)
    if scope == GroupSMSCampaign.Scope.ALL_STUDENTS:
        return "All students"
    if scope == GroupSMSCampaign.Scope.FORM:
        if not SchoolConfiguration.for_levels().has_secondary_levels:
            return year_name
        return f"{year_name} (all houses)"
    if scope == GroupSMSCampaign.Scope.FORM_IN_HOUSE:
        return f"{year_name}, {house_name or 'one house'}"
    if scope == GroupSMSCampaign.Scope.HOUSE:
        return f"{house_name or 'One house'} boarders"
    return "All boarders"


def get_group_sms_recipients_with_holdbacks(
    scope, house=None, form=None, campus=None
):
    """Return (recipients, numbers withheld by the opt-out register).

    An emergency broadcast has to state how many guardians it did not reach, so
    the school knows whom to phone instead.
    """
    if scope not in GroupSMSCampaign.Scope.values:
        raise ValidationError("Choose a valid recipient group.")
    form = _clean_class_year(scope, form)
    students = Student.objects.filter(
        status__in=(
            Student.EnrollmentStatus.ENROLLED,
            Student.EnrollmentStatus.APPROVED,
            Student.EnrollmentStatus.IN_PROGRESS,
        ),
        guardian__isnull=False,
    ).select_related("guardian")
    if scope in FORM_SCOPES:
        # A class year is a teaching group, so it reaches day guardians as well
        # as boarding ones.
        students = students.filter(cohort_q(Cohort(*ClassYear(form).cohort)))
    elif scope != GroupSMSCampaign.Scope.ALL_STUDENTS:
        students = students.filter(residency=Student.ResidencyStatus.BOARDING)
    if scope in (GroupSMSCampaign.Scope.HOUSE, GroupSMSCampaign.Scope.FORM_IN_HOUSE):
        if not house:
            raise ValidationError("Choose a house for this recipient group.")
        students = students.filter(house=house)
    students = _filter_students_by_campus(students, campus)

    recipients = {}
    for student in students.order_by("full_name"):
        guardian = student.guardian
        for phone in (guardian.phone_number, guardian.alt_phone_number):
            normalized = normalize_phone_number(phone)
            if normalized:
                recipients.setdefault(
                    normalized,
                    guardian.full_name or f"Guardian of {student.full_name}",
                )
    if not recipients:
        raise ValidationError(
            "This recipient group has no valid guardian phone numbers."
        )
    withheld = opted_out_numbers(recipients)
    recipients = {
        phone: name for phone, name in recipients.items() if phone not in withheld
    }
    if not recipients:
        raise ValidationError(
            "Every guardian in this recipient group has opted out of SMS."
        )
    return recipients, withheld


def get_group_sms_recipients(scope, house=None, form=None, campus=None):
    return get_group_sms_recipients_with_holdbacks(scope, house, form, campus)[0]


def count_unreachable_for_form(house=None, campus=None):
    """Active students with a guardian whom no class year send can reach.

    They have no class, or their class does not say which year it is. A notice
    looks complete once it reports a guardian count, so the preview has to name
    who is missing from it.
    """
    unclear_classes = [
        class_group.pk
        for class_group in ClassGroup.objects.only(
            "name", "school_level", "grade_number"
        )
        if class_cohort(class_group) is None
    ]
    students = Student.objects.filter(
        status__in=(
            Student.EnrollmentStatus.ENROLLED,
            Student.EnrollmentStatus.APPROVED,
            Student.EnrollmentStatus.IN_PROGRESS,
        ),
        guardian__isnull=False,
    ).filter(Q(class_group__isnull=True) | Q(class_group__in=unclear_classes))
    if house:
        students = students.filter(house=house)
    return _filter_students_by_campus(students, campus).count()


@transaction.atomic
def create_group_sms_campaign(
    *, actor, scope, house, message, form="", campus=None
):
    _require_campaign_composer(actor)
    campus = _resolve_campaign_campus(actor, campus, house)
    form = _clean_class_year(scope, form)
    recipients = get_group_sms_recipients(scope, house, form, campus)
    idempotency_key, existing = _reserve_campaign_submission(
        actor=actor,
        scope=scope,
        house=house,
        message=message,
        form=form,
        campus=campus,
    )
    if existing is not None:
        return existing
    campaign = GroupSMSCampaign.objects.create(
        scope=scope,
        house=house,
        campus=campus,
        form=form,
        message=message,
        recipient_count=len(recipients),
        created_by=actor,
    )
    _remember_campaign_submission(idempotency_key, campaign)
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.ADMIN_EDIT,
        summary=(
            f"Created guardian SMS campaign for {scope} "
            f"({campaign.recipient_count} recipients)."
        ),
        target_type="GroupSMSCampaign",
        target_id=campaign.pk,
        after={
            "status": campaign.status,
            "scope": campaign.scope,
            "recipient_count": campaign.recipient_count,
            "house_id": str(campaign.house_id) if campaign.house_id else None,
            "campus_id": str(campaign.campus_id) if campaign.campus_id else None,
            "form": campaign.form or None,
        },
        metadata={"source": "group_sms_campaign"},
    )
    return campaign


@transaction.atomic
def decide_group_sms_campaign(*, campaign_id, actor, approve, decision_note=""):
    campaign = GroupSMSCampaign.objects.select_for_update().get(pk=campaign_id)
    _require_campaign_approver(actor, campaign)
    if campaign.status != GroupSMSCampaign.Status.PENDING:
        raise ValidationError("This campaign has already been decided.")
    if campaign.created_by_id == actor.pk:
        raise ValidationError("A different person must decide this campaign.")
    if not approve and not decision_note.strip():
        raise ValidationError("Record a reason when rejecting this campaign.")

    campaign.decided_by = actor
    campaign.decided_at = timezone.now()
    campaign.decision_note = decision_note.strip()[:240]
    if not approve:
        campaign.status = GroupSMSCampaign.Status.REJECTED
        campaign.save(
            update_fields=(
                "status",
                "decided_by",
                "decided_at",
                "decision_note",
                "updated_at",
            )
        )
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.ADMIN_EDIT,
            summary="Rejected a guardian SMS campaign.",
            target_type="GroupSMSCampaign",
            target_id=campaign.pk,
            before={"status": GroupSMSCampaign.Status.PENDING},
            after={"status": campaign.status},
            metadata={"source": "group_sms_campaign"},
        )
        return campaign

    if not SMSConfiguration.is_enabled():
        raise ValidationError("SMS dispatch is disabled for this school.")

    recipients = get_group_sms_recipients(
        campaign.scope, campaign.house, campaign.form, campaign.campus
    )
    schema = get_current_schema()
    tenant_schema = getattr(schema, "schema_name", None) if schema else None
    if settings.TENANCY_ENABLED and (not tenant_schema or tenant_schema == "public"):
        raise ValidationError("Group SMS must be approved inside a school tenant.")

    with quota_guard("max_sms_monthly", schema_name=tenant_schema):
        msg_len = len(campaign.message)
        reserved_segments = len(recipients) * sms_segment_count(campaign.message)
        if not sms_quota_allows(reserved_segments, schema_name=tenant_schema):
            raise ValidationError(
                "The current monthly SMS quota cannot cover this recipient group."
            )
        if settings.TENANCY_ENABLED and tenant_schema:
            from tenancy.models import Tenant
            from tenancy.services.sms_billing import (
                InsufficientSMSBalanceError,
                check_wallet_can_afford,
            )

            tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
            if tenant is not None and reserved_segments > 0:
                try:
                    check_wallet_can_afford(tenant, reserved_segments)
                except InsufficientSMSBalanceError as exc:
                    raise ValidationError(str(exc)) from exc
        deliveries = [
            SMSDelivery(
                campaign=campaign,
                event_type=SMSDelivery.EventType.GROUP,
                recipient_name=name,
                phone_number=phone,
                message=campaign.message,
                message_length=msg_len,
                dedupe_key=f"group:{campaign.pk}:{phone}",
            )
            for phone, name in recipients.items()
        ]
        SMSDelivery.objects.bulk_create(deliveries)
        campaign.status = GroupSMSCampaign.Status.APPROVED
        campaign.recipient_count = len(deliveries)
        campaign.save(
            update_fields=(
                "status",
                "recipient_count",
                "decided_by",
                "decided_at",
                "decision_note",
                "updated_at",
            )
        )
        from core.services.whatsapp import enqueue_group_campaign_whatsapp

        enqueue_group_campaign_whatsapp(campaign)
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.ADMIN_EDIT,
            summary="Approved a guardian SMS campaign for dispatch.",
            target_type="GroupSMSCampaign",
            target_id=campaign.pk,
            before={"status": GroupSMSCampaign.Status.PENDING},
            after={
                "status": campaign.status,
                "recipient_count": campaign.recipient_count,
            },
            metadata={"source": "group_sms_campaign"},
        )

    for delivery in deliveries:
        transaction.on_commit(
            lambda delivery_id=delivery.pk, schema_name=tenant_schema: enqueue_sms_delivery_task(
                delivery_id, tenant_schema=schema_name
            )
        )
    return campaign


def _require_emergency_authority(actor):
    """The break-glass lane is for the Headmaster and Assistant Headmaster (Domestic)."""
    profile = get_user_profile(actor)
    if has_final_say(actor) or (profile and profile.is_domestic_head):
        return
    raise PermissionDenied(
        "Only the Headmaster or Assistant Headmaster (Domestic) may send or review "
        "an emergency guardian broadcast."
    )


def _notify_senior_staff(campaign, *, actor, withheld_count):
    """An emergency send is only safe while senior domestic leadership can see it instantly."""
    try:
        seen = set()
        recipients = []
        for profile in UserProfile.objects.filter(
            user__is_active=True
        ).select_related("user"):
            if not (profile.is_admin or profile.is_domestic_head):
                continue
            if profile.user_id in seen:
                continue
            if not visible_group_sms_campaigns(
                profile.user, GroupSMSCampaign.objects.filter(pk=campaign.pk)
            ).exists():
                continue
            seen.add(profile.user_id)
            recipients.append(profile.user)

        if not recipients:
            return

        withheld_note = (
            f" ({withheld_count} guardians are on the opt-out register and were "
            "not sent)"
            if withheld_count
            else ""
        )
        campus_note = f" on {campaign.campus.name}" if campaign.campus_id else ""
        sender_name = actor.get_full_name() or actor.get_username()
        StaffNotification.objects.bulk_create(
            [
                StaffNotification(
                    user=user,
                    kind=StaffNotification.Kind.EMERGENCY_BROADCAST,
                    title=(
                        f"Emergency broadcast sent - {campaign.recipient_count} guardians"
                    ),
                    message=(
                        f"{sender_name} sent an emergency guardian broadcast to "
                        f"{campaign.recipient_count} guardians{campus_note}{withheld_note}. "
                        f"Reason: {campaign.emergency_reason}. A second senior "
                        "account must review it within 24 hours."
                    ),
                    url=reverse("core:group_sms"),
                )
                for user in recipients
            ]
        )
    except Exception:
        logger.exception(
            "Could not notify senior staff about emergency SMS campaign %s",
            campaign.pk,
        )


@transaction.atomic
def send_emergency_sms_campaign(
    *,
    actor,
    scope,
    house,
    message,
    reason,
    form="",
    campus=None,
    every_campus=False,
):
    """Send to guardians now and be reviewed within 24 hours.

    This is the break-glass route for an incident that cannot wait for a second
    approver. It still resolves recipients through the opt-out register and still
    spends from the monthly quota; what it skips is the second-person approval,
    which is replaced by a mandatory reason and a review by a different senior
    account. Staff assigned to a campus reach that campus unless they pass
    ``every_campus``, because a school-wide danger must not wait for someone else.
    """
    _require_emergency_authority(actor)
    campus = _resolve_campaign_campus(
        actor, campus, house, every_campus=every_campus
    )
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError(
            "Record the emergency reason this broadcast could not wait for."
        )
    if not SMSConfiguration.is_enabled():
        raise ValidationError("SMS dispatch is disabled for this school.")

    form = _clean_class_year(scope, form)
    recipients, withheld = get_group_sms_recipients_with_holdbacks(
        scope, house, form, campus
    )

    schema = get_current_schema()
    tenant_schema = getattr(schema, "schema_name", None) if schema else None
    if settings.TENANCY_ENABLED and (not tenant_schema or tenant_schema == "public"):
        raise ValidationError(
            "Emergency broadcasts must be sent inside a school tenant."
        )

    idempotency_key, existing = _reserve_campaign_submission(
        actor=actor,
        scope=scope,
        house=house,
        message=message,
        form=form,
        campus=campus,
        emergency_reason=reason,
    )
    if existing is not None:
        return existing

    campaign = None
    with quota_guard("max_sms_monthly", schema_name=tenant_schema):
        msg_len = len(message)
        reserved_segments = len(recipients) * sms_segment_count(message)
        if not sms_quota_allows(reserved_segments, schema_name=tenant_schema):
            cache.delete(idempotency_key)
            raise ValidationError(
                "The current monthly SMS quota cannot cover this recipient group."
            )
        if settings.TENANCY_ENABLED and tenant_schema:
            from tenancy.models import Tenant
            from tenancy.services.sms_billing import (
                InsufficientSMSBalanceError,
                check_wallet_can_afford,
            )

            tenant = Tenant.objects.filter(schema_name=tenant_schema).first()
            if tenant is not None and reserved_segments > 0:
                try:
                    check_wallet_can_afford(tenant, reserved_segments)
                except InsufficientSMSBalanceError as exc:
                    cache.delete(idempotency_key)
                    raise ValidationError(str(exc)) from exc
        campaign = GroupSMSCampaign.objects.create(
            scope=scope,
            house=house,
            campus=campus,
            form=form,
            message=message,
            status=GroupSMSCampaign.Status.EMERGENCY_SENT,
            emergency_reason=reason[:240],
            recipient_count=len(recipients),
            created_by=actor,
        )
        deliveries = [
            SMSDelivery(
                campaign=campaign,
                event_type=SMSDelivery.EventType.GROUP,
                recipient_name=name,
                phone_number=phone,
                message=message,
                message_length=msg_len,
                dedupe_key=f"group:{campaign.pk}:{phone}",
            )
            for phone, name in recipients.items()
        ]
        SMSDelivery.objects.bulk_create(deliveries)
        _remember_campaign_submission(idempotency_key, campaign)

    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.EMERGENCY_OVERRIDE,
        summary=(
            f"Sent an emergency guardian broadcast to {campaign.recipient_count} "
            "guardians."
        ),
        target_type="GroupSMSCampaign",
        target_id=campaign.pk,
        after={
            "status": campaign.status,
            "scope": campaign.scope,
            "campus_id": str(campaign.campus_id) if campaign.campus_id else None,
            "recipient_count": campaign.recipient_count,
            "opted_out_withheld": len(withheld),
            "reason": campaign.emergency_reason,
        },
        metadata={"source": "emergency_sms_broadcast"},
    )
    _notify_senior_staff(campaign, actor=actor, withheld_count=len(withheld))

    for delivery in deliveries:
        transaction.on_commit(
            lambda did=delivery.pk, schema_name=tenant_schema: enqueue_sms_delivery_task(
                did, tenant_schema=schema_name
            )
        )
    return campaign


@transaction.atomic
def decide_emergency_sms_review(*, campaign_id, actor, outcome, note=""):
    """Record the second-person verdict on a break-glass broadcast."""
    campaign = visible_group_sms_campaigns(
        actor, GroupSMSCampaign.objects.select_for_update(of=("self",))
    ).get(pk=campaign_id)
    if not can_give_second_approval(actor, campaign.created_by):
        _require_emergency_authority(actor)
    if campaign.status != GroupSMSCampaign.Status.EMERGENCY_SENT:
        raise ValidationError("Only an emergency broadcast is reviewed here.")
    # The date outlives the reviewer's account, so it is what marks a review as done.
    if campaign.reviewed_at is not None:
        raise ValidationError("This broadcast has already been reviewed.")
    if campaign.created_by_id == actor.pk:
        raise ValidationError(
            "A different senior account must review this emergency broadcast."
        )
    if outcome not in GroupSMSCampaign.ReviewOutcome.values:
        raise ValidationError("Choose an outcome for this review.")
    note = (note or "").strip()
    if outcome != GroupSMSCampaign.ReviewOutcome.UPHELD and not note:
        raise ValidationError(
            "Record the reason for escalating or rejecting this broadcast."
        )

    campaign.reviewed_by = actor
    campaign.reviewed_at = timezone.now()
    campaign.review_outcome = outcome
    campaign.review_note = note[:240]
    campaign.save(
        update_fields=(
            "reviewed_by",
            "reviewed_at",
            "review_outcome",
            "review_note",
            "updated_at",
        )
    )
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.ADMIN_EDIT,
        summary=(
            "Reviewed an emergency guardian broadcast: "
            f"{campaign.get_review_outcome_display()}."
        ),
        target_type="GroupSMSCampaign",
        target_id=campaign.pk,
        before={"reviewed_by": None},
        after={
            "reviewed_by": actor.pk,
            "review_outcome": campaign.review_outcome,
        },
        metadata={"source": "emergency_sms_review"},
    )
    return campaign
