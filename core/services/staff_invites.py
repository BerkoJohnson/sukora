"""Staff invitations: one set of rules for the website and the app (D38).

A code is only ever shown once or sent once. The database keeps its hash, and
the SMS history keeps a hidden version of the same length.
"""

import logging
import smtplib
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django_pgschemas.schema import get_current_schema

from core.models import (
    AuditEvent,
    Campus,
    Dormitory,
    House,
    HouseMaster,
    SchoolConfiguration,
    SMSConfiguration,
    SMSDelivery,
    StaffInvite,
    StaffRole,
    UserProfile,
    staff_role_choices,
    staff_role_label,
)
from core.permissions import ADMIN_ROLES
from core.services.guardian_decisions import guardian_decision_origin
from core.services.sms import (
    enqueue_sms_delivery_task,
    normalize_phone_number,
    sms_segment_count,
)
from core.services.sms_optout import opted_out_numbers
from core.services.staff_account import sync_staff_account_lifecycle
from tenancy.entitlements import sms_quota_allows

logger = logging.getLogger(__name__)
User = get_user_model()
SendBy = StaffInvite.SendBy
EmailStatus = StaffInvite.EmailStatus

HOUSE_ROLES = (StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR)
PHONE_ROLES = (*HOUSE_ROLES, StaffRole.SENIOR_HOUSEMASTER)
# These accounts are only made by a signed-in Headmaster or administrator.
NEVER_INVITED = frozenset(
    {StaffRole.UNASSIGNED, StaffRole.HEADMASTER, StaffRole.ADMIN}
)
HIDDEN_CODE = "EDEN-****-****"
EMAIL_STUCK_AFTER = timedelta(minutes=10)
EMAIL_ERRORS = {
    "sign_in": (
        "The mail service refused SUKORA's sign-in. Ask whoever looks after the "
        "system to check the email password."
    ),
    "connection": (
        "The mail service could not be reached or cut the connection. Check the "
        "internet and the email settings, then send again."
    ),
    "address": (
        "The mail service refused this address. Cancel this invitation and make "
        "one with the right address."
    ),
}
NOT_SENT_MESSAGE = (
    "It was not sent. Send again, or cancel it and make one with the code shown "
    "on screen."
)

INVALID_CODE_MESSAGE = "That invite code is invalid, expired, or already used."
NOT_INVITED_MESSAGE = (
    "Headmaster and System Administrator accounts are not given by invitation. "
    "Create them under Staff Accounts."
)
STAFF_LIMIT_MESSAGE = (
    "This school has reached its staff limit. Ask the school office for help."
)


class InvalidCode(Exception):
    """The code is wrong, used, expired or cancelled. Never say which."""


@dataclass
class InviteDetails:
    role: str = ""
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone_number: str = ""
    house: House | None = None
    campus: Campus | None = None
    all_campuses: bool = False
    staff_id: str = ""
    note: str = ""
    send_by: str = SendBy.CODE

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()


# ---------------------------------------------------------------------------
# What this school can choose
# ---------------------------------------------------------------------------
def invite_role_choices():
    return [
        (value, label)
        for value, label in staff_role_choices()
        if value not in NEVER_INVITED
    ]


def school_has_campuses():
    return Campus.objects.filter(is_active=True).exists()


def email_is_available():
    """Email only works once the school's server has a real mail service."""
    backend = settings.EMAIL_BACKEND
    if backend.endswith((".console.EmailBackend", ".dummy.EmailBackend")):
        return False
    return not backend.endswith(".smtp.EmailBackend") or (
        settings.EMAIL_HOST != "localhost"
    )


def send_by_choices():
    choices = [(SendBy.CODE.value, SendBy.CODE.label)]
    if SMSConfiguration.is_enabled():
        choices.append((SendBy.SMS.value, SendBy.SMS.label))
    if email_is_available():
        choices.append((SendBy.EMAIL.value, SendBy.EMAIL.label))
    return choices


def clean_phone(value):
    """Return the number in full, or "" when it cannot be a real number."""
    phone = normalize_phone_number(value)
    if phone.startswith("+233") and len(phone) != 13:
        return ""
    return phone


def join_address(request):
    """The school's own page where a code is typed in."""
    origin = guardian_decision_origin(request) or request.build_absolute_uri("/")
    return origin.rstrip("/") + reverse("core:staff_join")


# ---------------------------------------------------------------------------
# Which codes still work
# ---------------------------------------------------------------------------
def open_invites():
    """Invitations whose code still works. Every check of a code starts here."""
    invites = StaffInvite.objects.filter(
        accepted_at=None,
        revoked_at=None,
        expires_at__gt=timezone.now(),
        role__in=[value for value, _ in invite_role_choices()],
        created_by__is_active=True,
    ).filter(
        Q(created_by__is_superuser=True) | Q(created_by__profile__role__in=ADMIN_ROLES),
        Q(campus=None) | Q(campus__is_active=True),
        ~Q(role__in=HOUSE_ROLES) | Q(house__isnull=False),
    )
    if school_has_campuses():
        # Without this, a code made before the campus rule would open them all.
        invites = invites.filter(
            Q(role__in=HOUSE_ROLES) | Q(all_campuses=True) | Q(campus__isnull=False)
        )
    return invites


def invites_with_status(status):
    """Filter by open, accepted, expired or revoked (cancelled or stopped)."""
    invites = StaffInvite.objects.all()
    now = timezone.now()
    if status == "open":
        return open_invites()
    if status == "accepted":
        return invites.filter(accepted_at__isnull=False)
    if status == "expired":
        return invites.filter(accepted_at=None, revoked_at=None, expires_at__lte=now)
    if status == "revoked":
        return invites.filter(accepted_at=None).filter(
            Q(revoked_at__isnull=False)
            | (Q(expires_at__gt=now) & ~Q(pk__in=open_invites().values("pk")))
        )
    return invites


def attach_status(invites):
    """Give each invitation in a page its ``status`` and ``sending``."""
    invites = list(invites)
    working = set(
        open_invites()
        .filter(pk__in=[invite.pk for invite in invites])
        .values_list("pk", flat=True)
    )
    now = timezone.now()
    for invite in invites:
        if invite.accepted_at:
            invite.status = "accepted"
        elif invite.revoked_at:
            invite.status = "revoked"
        elif invite.expires_at <= now:
            invite.status = "expired"
        else:
            invite.status = "open" if invite.pk in working else "revoked"
        # A code can stop without anybody cancelling it, for example when the
        # sender is no longer an administrator.
        invite.stopped = invite.status == "revoked" and not invite.revoked_at
        invite.sending = sending_state(invite)
        invite.not_sent_reason = (
            EMAIL_ERRORS.get(invite.email_error, NOT_SENT_MESSAGE)
            if invite.sending == "failed"
            else ""
        )
        invite.can_send_again = (
            invite.send_by != SendBy.CODE
            and not invite.accepted_at
            and not invite.revoked_at
            and invite.sending != "waiting"
        )
    return invites


def sending_state(invite):
    """Return shown, waiting, sent, failed or unsure."""
    if invite.send_by == SendBy.CODE:
        return "shown"
    if invite.send_by == SendBy.EMAIL:
        if invite.email_status == EmailStatus.SENDING:
            stuck = timezone.now() - EMAIL_STUCK_AFTER
            return "waiting" if invite.email_attempted_at > stuck else "unsure"
        return invite.email_status or "failed"
    delivery = invite.sms_delivery
    if delivery is None:
        return "failed"
    return {
        SMSDelivery.Status.QUEUED: "waiting",
        SMSDelivery.Status.PROCESSING: "waiting",
        SMSDelivery.Status.SENT: "sent",
        SMSDelivery.Status.AMBIGUOUS: "unsure",
    }.get(delivery.status, "failed")


# ---------------------------------------------------------------------------
# Making an invitation
# ---------------------------------------------------------------------------
def senior_housemaster_notice():
    """Name today's Senior Housemasters, so one who was replaced is not forgotten."""
    names = list(
        HouseMaster.objects.filter(is_senior_housemaster=True)
        .exclude(user__is_active=False)
        .values_list("full_name", flat=True)
    )
    if not names:
        return ""
    return (
        f" This school already has a Senior Housemaster ({', '.join(names)}). If "
        "the new one takes over from someone, change that person's role in Staff "
        "Accounts."
    )


def check_details(details):
    """Tidy the details in place and raise every problem, named by field."""
    errors = {}
    for name, longest in (
        ("first_name", 150), ("last_name", 150), ("staff_id", 30), ("note", 200)
    ):
        value = " ".join((getattr(details, name) or "").split())
        setattr(details, name, value)
        if len(value) > longest:
            errors[name] = f"Use {longest} characters or fewer."

    if details.role in NEVER_INVITED - {StaffRole.UNASSIGNED}:
        errors["role"] = NOT_INVITED_MESSAGE
    elif details.role not in dict(invite_role_choices()):
        errors["role"] = "Choose a valid staff role."

    if details.role in HOUSE_ROLES:
        # House staff follow the campus of their house.
        details.campus, details.all_campuses = None, False
        if details.house is None:
            errors["house"] = "Choose a house for a Housemaster or House Tutor."
    else:
        details.house = None
        if not school_has_campuses():
            details.campus, details.all_campuses = None, False
        elif details.campus is not None:
            details.all_campuses = False
            if not details.campus.is_active:
                errors["campus"] = "That campus is no longer in use."
        elif not details.all_campuses:
            errors["campus"] = "Choose a campus, or choose All campuses."

    typed_phone = (details.phone_number or "").strip()
    details.phone_number = clean_phone(typed_phone)
    if typed_phone and not details.phone_number:
        errors["phone_number"] = "Enter a full phone number, such as 0244123456."
    elif details.role in PHONE_ROLES and not details.phone_number:
        errors["phone_number"] = "A phone number is required for house staff."

    details.email = (details.email or "").strip()
    if details.email:
        try:
            validate_email(details.email)
        except ValidationError:
            errors["email"] = "Enter a full email address."

    if details.send_by not in dict(send_by_choices()):
        errors["send_by"] = {
            SendBy.SMS: "Text messages are not switched on for this school.",
            SendBy.EMAIL: "Email is not set up for this school yet.",
        }.get(details.send_by, "Choose how to send the code.")
    elif details.send_by == SendBy.SMS and "phone_number" not in errors:
        if not details.phone_number:
            errors["phone_number"] = "Enter the phone number to send the code to."
        elif opted_out_numbers([details.phone_number]):
            errors["phone_number"] = (
                "This number asked for no text messages. Send the code another way."
            )
    elif details.send_by == SendBy.EMAIL and not details.email:
        errors["email"] = "Enter the email address to send the code to."

    if errors:
        raise ValidationError(errors)
    return details


@transaction.atomic
def create_invite(details, *, actor, join_url):
    """Return the invitation, and its code only when it is shown on screen."""
    check_details(details)
    invite, raw_code = StaffInvite.issue(
        role=details.role,
        created_by=actor,
        house=details.house,
        campus=details.campus,
        all_campuses=details.all_campuses,
        first_name=details.first_name,
        last_name=details.last_name,
        email=details.email,
        phone_number=details.phone_number,
        staff_id=details.staff_id,
        note=details.note,
        send_by=details.send_by,
        join_url=join_url,
    )
    _record(
        actor,
        AuditEvent.Action.STAFF_INVITE_CREATED,
        invite,
        f"Invited {_who(invite)}",
    )
    if invite.send_by == SendBy.CODE:
        return invite, raw_code
    if invite.send_by == SendBy.SMS:
        require_sms_allowance(sms_segment_count(invite_text(invite)))
    _queue(invite)
    return invite, None


def _details_of(invite):
    return InviteDetails(
        **{
            name: getattr(invite, name)
            for name in InviteDetails.__dataclass_fields__
        }
    )


def _lock(invite):
    return StaffInvite.objects.select_for_update().get(pk=invite.pk)


@transaction.atomic
def send_again(invite, *, actor, join_url):
    """Send a new code. The old one stops, even if the message never arrived."""
    invite = _lock(invite)
    if invite.accepted_at:
        raise ValidationError("This invitation has already been used.")
    if invite.revoked_at:
        raise ValidationError("This invitation was cancelled. Make a new one.")
    if invite.send_by == SendBy.CODE:
        raise ValidationError("This code was shown on screen. Make a new invitation.")
    if sending_state(invite) == "waiting":
        raise ValidationError("This invitation is already waiting to be sent.")
    try:
        check_details(_details_of(invite))
    except ValidationError as error:
        raise ValidationError(error.messages) from error
    if invite.send_by == SendBy.SMS:
        require_sms_allowance(sms_segment_count(invite_text(invite)))
    invite.set_new_code()
    # Whoever sends it again now stands behind it.
    invite.created_by = actor
    invite.join_url = join_url
    invite.save()
    _record(
        actor,
        AuditEvent.Action.STAFF_INVITE_CREATED,
        invite,
        f"Sent a new code to {_who(invite)}",
    )
    _queue(invite)
    return invite


@transaction.atomic
def cancel_invite(invite, *, actor):
    invite = _lock(invite)
    if invite.accepted_at:
        raise ValidationError("An accepted invite cannot be revoked.")
    if invite.revoked_at:
        return invite
    invite.revoked_at = timezone.now()
    invite.save(update_fields=["revoked_at"])
    if invite.sms_delivery_id:
        SMSDelivery.objects.filter(
            pk=invite.sms_delivery_id,
            status__in=(SMSDelivery.Status.QUEUED, SMSDelivery.Status.QUEUE_FAILED),
        ).update(
            status=SMSDelivery.Status.FAILED,
            last_error="The invitation was cancelled before the text was sent.",
            updated_at=timezone.now(),
        )
    _record(
        actor,
        AuditEvent.Action.STAFF_INVITE_CANCELLED,
        invite,
        f"Cancelled the invitation for {_who(invite)}",
    )
    return invite


def _who(invite):
    name = f"{invite.first_name} {invite.last_name}".strip() or "a staff member"
    return f"{name} as {staff_role_label(invite.role)}"


def _record(actor, action, invite, summary):
    AuditEvent.record(
        actor=actor,
        action=action,
        target_type="StaffInvite",
        target_id=invite.pk,
        summary=summary,
        after={
            "role": invite.role,
            "house_id": str(invite.house_id or ""),
            "campus_id": str(invite.campus_id or ""),
            "all_campuses": invite.all_campuses,
            "send_by": invite.send_by,
        },
    )


# ---------------------------------------------------------------------------
# Sending the code
# ---------------------------------------------------------------------------
def invite_text(invite, code=HIDDEN_CODE):
    """The SMS. A hidden code counts the same number of SMS as a real one."""
    school = SchoolConfiguration.get_solo()
    school_name = (school.short_name or school.name or "Your school").strip()
    first_name = f"{invite.first_name[:30]}, " if invite.first_name else ""
    return (
        f"{school_name}: {first_name}you are invited to join "
        f"{settings.EDEN_SYS_PRODUCT_NAME} as {staff_role_label(invite.role)}. "
        f"Open {invite.join_url} and enter code {code} within "
        f"{StaffInvite.lifetime_days()} days. Do not share this code."
    )


def usual_sms_count(join_url):
    """How many SMS one ordinary invitation uses, to show before sending."""
    return sms_segment_count(
        invite_text(
            StaffInvite(first_name="Kwabena", role=StaffRole.TEACHER, join_url=join_url)
        )
    )


def require_sms_allowance(sms_count):
    if not sms_quota_allows(sms_count):
        raise ValidationError(
            {"send_by": "The school has no text messages left this month."}
        )


def _queue(invite):
    """Leave the message for the background job, which makes the real code."""
    if invite.send_by == SendBy.EMAIL:
        invite.email_status = EmailStatus.WAITING
        invite.email_error = ""
        invite.save(update_fields=["email_status", "email_error"])
        transaction.on_commit(lambda: _enqueue_email(invite.pk))
        return
    delivery = SMSDelivery.objects.create(
        event_type=SMSDelivery.EventType.STAFF_INVITE,
        recipient_name=f"{invite.first_name} {invite.last_name}".strip()[:150],
        phone_number=invite.phone_number,
        message=invite_text(invite),
        dedupe_key=f"staff-invite:{uuid.uuid4()}",
    )
    invite.sms_delivery = delivery
    invite.save(update_fields=["sms_delivery"])
    transaction.on_commit(lambda: enqueue_sms_delivery_task(str(delivery.pk)))


def _enqueue_email(invite_id):
    """Start the email job, or leave the email for the two-minute SMS job."""
    eager = getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    if not getattr(settings, "BACKGROUND_JOBS_ENABLED", False) and (
        not eager or getattr(settings, "SMS_DEFER_DISPATCH_IN_EAGER_MODE", False)
    ):
        return
    from core.tasks import send_staff_invite_email_task

    schema = get_current_schema() if settings.TENANCY_ENABLED else None
    try:
        send_staff_invite_email_task.delay(
            str(invite_id), tenant_schema=getattr(schema, "schema_name", None)
        )
    except Exception:
        logger.exception("Could not start the email for staff invite %s", invite_id)


def sms_with_new_code(delivery):
    """Make the real code for a waiting text. Return (message, reason not to)."""
    with transaction.atomic():
        invite = (
            open_invites()
            .select_for_update(of=("self",))
            .filter(sms_delivery=delivery, send_by=SendBy.SMS)
            .first()
        )
        if invite is None:
            return None, "The invitation was no longer open."
        if opted_out_numbers([delivery.phone_number]):
            return None, "This number asked for no text messages."
        raw_code = invite.set_new_code()
        invite.save(update_fields=["code_hash", "code_prefix", "expires_at"])
    return delivery.message.replace(HIDDEN_CODE, raw_code), ""


def _email_error(error):
    """Name the kind of failure, for EMAIL_ERRORS. Never keep the raw message."""
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return "sign_in"
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        # Codes below 500 are temporary, such as a full mailbox.
        refused_for_good = all(code >= 500 for code, _ in error.recipients.values())
        return "address" if refused_for_good else "other"
    if isinstance(error, (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError)):
        return "connection"
    # Other mail errors are also OSErrors, but the service did answer.
    if isinstance(error, OSError) and not isinstance(error, smtplib.SMTPException):
        return "connection"
    return "other"


def send_invite_email(invite_id):
    """Send one waiting email. Return whether it went out."""
    with transaction.atomic():
        invite = (
            open_invites()
            .select_for_update(of=("self",))
            .filter(
                pk=invite_id,
                send_by=SendBy.EMAIL,
                email_status=EmailStatus.WAITING,
            )
            .first()
        )
        if invite is None:
            return False
        raw_code = invite.set_new_code()
        invite.email_status = EmailStatus.SENDING
        invite.email_attempted_at = timezone.now()
        invite.save()

    school_name = SchoolConfiguration.get_solo().name or "Your school"
    context = {
        "invite": invite,
        "code": raw_code,
        "days": StaffInvite.lifetime_days(),
        "role": staff_role_label(invite.role),
        "school_name": school_name,
        "product_name": settings.EDEN_SYS_PRODUCT_NAME,
    }
    message = EmailMultiAlternatives(
        subject=f"{school_name}: your staff invitation",
        body=render_to_string("emails/staff_invite.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[invite.email],
    )
    message.attach_alternative(
        render_to_string("emails/staff_invite.html", context), "text/html"
    )
    try:
        message.send(fail_silently=False)
    except Exception as error:
        # No traceback: error reports can hold local values, such as the code.
        logger.error("Staff invite %s was not emailed: %s", invite.pk, error)
        outcome, reason = EmailStatus.FAILED, _email_error(error)
    else:
        outcome, reason = EmailStatus.SENT, ""
    StaffInvite.objects.filter(
        pk=invite.pk, code_hash=invite.code_hash, email_status=EmailStatus.SENDING
    ).update(email_status=outcome, email_error=reason)
    return outcome == EmailStatus.SENT


def send_waiting_emails(limit=100):
    """Send emails the web page left waiting, oldest first."""
    if not email_is_available():
        return 0
    waiting = (
        open_invites()
        .filter(send_by=SendBy.EMAIL, email_status=EmailStatus.WAITING)
        .order_by("created_at")
        .values_list("pk", flat=True)[:limit]
    )
    return sum(send_invite_email(invite_id) for invite_id in list(waiting))


# ---------------------------------------------------------------------------
# Joining with a code
# ---------------------------------------------------------------------------
def find_open_invite(raw_code):
    if not (raw_code or "").strip():
        return None
    return (
        open_invites()
        .select_related("house", "campus")
        .filter(code_hash=StaffInvite.hash_code(raw_code))
        .first()
    )


@transaction.atomic
def join_school(
    raw_code,
    *,
    username,
    password,
    first_name="",
    last_name="",
    phone_number="",
    email="",
):
    """Create the account a code promised. Role, house and campus are fixed."""
    invite = (
        open_invites()
        .select_for_update(of=("self",))
        .filter(code_hash=StaffInvite.hash_code(raw_code))
        .first()
    )
    if invite is None:
        raise InvalidCode

    username = (username or "").strip()
    first_name = (first_name or invite.first_name).strip()
    last_name = (last_name or invite.last_name).strip()
    email = (email or invite.email).strip()
    typed_phone = (phone_number or invite.phone_number).strip()
    phone_number = clean_phone(typed_phone)

    errors = {}
    user = User(
        username=username,
        first_name=first_name,
        last_name=last_name,
        email=email,
        # The User signal checks the staff limit for staff accounts.
        is_staff=True,
    )
    try:
        user.clean_fields(exclude=["password"])
    except ValidationError as error:
        errors.update(error.message_dict)
    if username and User.objects.filter(username__iexact=username).exists():
        errors["username"] = ["That username is already taken."]
    if not password:
        errors["password"] = ["This field is required."]
    else:
        try:
            validate_password(password, user=user)
        except ValidationError as error:
            errors["password"] = error.messages
    if typed_phone and not phone_number:
        errors["phone_number"] = ["Enter a full phone number, such as 0244123456."]
    elif invite.role in PHONE_ROLES and not phone_number:
        errors["phone_number"] = ["A phone number is required for house staff."]
    if errors:
        raise ValidationError(errors)

    senior = invite.role == StaffRole.SENIOR_HOUSEMASTER

    user.set_password(password)
    try:
        user.save()
    except ValidationError as error:
        raise ValidationError(STAFF_LIMIT_MESSAGE) from error
    profile, _ = UserProfile.objects.get_or_create(user=user)
    house = invite.house if invite.role in HOUSE_ROLES else None
    if invite.role in PHONE_ROLES:
        staff_id = invite.staff_id
        if not staff_id or HouseMaster.objects.filter(staff_id__iexact=staff_id).exists():
            staff_id = f"STF-{uuid.uuid4().hex[:8].upper()}"
        HouseMaster.objects.create(
            user=user,
            full_name=(user.get_full_name() or username)[:150],
            staff_id=staff_id,
            phone_number=phone_number,
            house=house,
            is_senior_housemaster=senior,
        )
    dormitories = list(Dormitory.objects.filter(house=house)) if house else []
    sync_staff_account_lifecycle(
        user,
        profile,
        role=invite.role,
        phone_number=phone_number,
        campus=house.campus if house else invite.campus,
        campus_provided=True,
        house=house,
        house_provided=True,
        dormitories=dormitories,
        dormitories_provided=bool(dormitories),
        actor=user,
    )
    invite.accept(user)
    AuditEvent.record(
        actor=user,
        action=AuditEvent.Action.STAFF_INVITE_REDEEMED,
        target_type="StaffInvite",
        target_id=invite.pk,
        summary=f"{username} joined as {staff_role_label(invite.role)} with an invitation",
    )
    return user
