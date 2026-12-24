"""Platform operators: who may use the console, and how they get a password."""

import logging
import threading
from smtplib import SMTPException

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from tenancy.models import PlatformAPIToken
from tenancy.services.audit import record_platform_event

logger = logging.getLogger(__name__)

OWNER_ROLE = "platform_owner"
ROLE_LABELS = {
    OWNER_ROLE: "Platform Owner",
    "platform_billing": "Platform Billing",
    "platform_support": "Platform Support",
}
ROLE_CHOICES = tuple(ROLE_LABELS.items())


def platform_operators():
    return (
        get_user_model()
        .objects.filter(Q(is_superuser=True) | Q(groups__name__in=ROLE_LABELS))
        .distinct()
        .order_by("-is_active", "username")
    )


def operator_role(user) -> str:
    """Return the role that gives this operator the most access."""
    if user.is_superuser:
        return OWNER_ROLE
    held = {group.name for group in user.groups.all()}
    return next((role for role in ROLE_LABELS if role in held), "")


def _owners():
    return get_user_model().objects.filter(
        Q(is_superuser=True) | Q(groups__name=OWNER_ROLE)
    )


def _lock_operator(user_id):
    """Lock every owner with the chosen operator, so two owners cannot remove
    each other at the same moment."""
    user_model = get_user_model()
    owner_ids = set(_owners().values_list("pk", flat=True))
    locked = {
        user.pk: user
        for user in user_model.objects.select_for_update()
        .filter(pk__in=owner_ids | {user_id})
        .order_by("pk")
    }
    user = locked.get(user_id)
    if user is None or not platform_operators().filter(pk=user_id).exists():
        raise ValidationError("This operator was not found.")
    return user


def _require_another_owner(user):
    remaining = (
        _owners()
        .filter(is_active=True)
        .exclude(pk=user.pk)
        .exclude(password__startswith="!")
    )
    if not remaining.exists():
        raise ValidationError(
            "This is the last owner who can sign in. Make someone else an owner first."
        )


def _is_active_owner(user) -> bool:
    return user.is_active and operator_role(user) == OWNER_ROLE


def _check_username_and_email(username, email, *, user=None):
    others = get_user_model().objects.all()
    if user is not None:
        others = others.exclude(pk=user.pk)
    if username and others.filter(username__iexact=username).exists():
        raise ValidationError({"username": "This username is already taken."})
    if others.filter(email__iexact=email).exists():
        raise ValidationError({"email": "Another account already uses this email."})


def create_operator(
    *, username: str, email: str, role: str, operator: str, full_name: str = ""
):
    """Create an operator without a password; they choose it from an email link."""
    username = username.strip()
    email = email.strip()
    if role not in ROLE_LABELS:
        raise ValidationError({"role": "Choose a valid role."})
    first_name, _, last_name = full_name.strip().partition(" ")
    with transaction.atomic():
        _check_username_and_email(username, email)
        user = get_user_model()(
            username=username,
            email=email,
            first_name=first_name,
            last_name=last_name.strip(),
            is_staff=True,
        )
        user.set_unusable_password()
        user.full_clean(exclude=["password"])
        user.save()
        user.groups.add(Group.objects.get_or_create(name=role)[0])
        record_platform_event(
            action="platform_operator_create",
            tenant_schema="all",
            detail=f"Added {username} as {ROLE_LABELS[role]}.",
            operator=operator,
            metadata={"username": username, "role": role},
        )
    return user


def update_operator(user_id: int, *, email: str, role: str, acting_user):
    """Change an operator's role or email address."""
    email = email.strip()
    if role not in ROLE_LABELS:
        raise ValidationError({"role": "Choose a valid role."})
    with transaction.atomic():
        user = _lock_operator(user_id)
        if user.is_superuser:
            raise ValidationError(
                "This account has full server access and can only be changed on the server."
            )
        old_role = operator_role(user)
        if role != old_role:
            if user.pk == acting_user.pk:
                raise ValidationError("You cannot change your own role.")
            if _is_active_owner(user):
                _require_another_owner(user)
        _check_username_and_email("", email, user=user)

        changes = {}
        if role != old_role:
            user.groups.remove(*Group.objects.filter(name__in=ROLE_LABELS))
            user.groups.add(Group.objects.get_or_create(name=role)[0])
            changes["role"] = {"old": old_role, "new": role}
        if email != user.email:
            user.email = email
            user.save(update_fields=["email"])
            changes["email"] = "changed"
        if changes:
            parts = []
            if "role" in changes:
                parts.append(f"role changed to {ROLE_LABELS[role]}")
            if "email" in changes:
                parts.append("email address changed")
            record_platform_event(
                action="platform_operator_update",
                tenant_schema="all",
                detail=f"{user.get_username()}: {' and '.join(parts)}.",
                operator=acting_user.get_username(),
                metadata={"username": user.get_username(), "changes": changes},
            )
    return user, bool(changes)


def set_operator_active(user_id: int, *, is_active: bool, acting_user):
    """Switch an operator off or on. Accounts are never deleted, so the activity
    history keeps showing who did what."""
    with transaction.atomic():
        user = _lock_operator(user_id)
        if user.is_active == is_active:
            return user
        if not is_active:
            if user.pk == acting_user.pk:
                raise ValidationError("You cannot switch off your own account.")
            if _is_active_owner(user):
                _require_another_owner(user)
        user.is_active = is_active
        user.save(update_fields=["is_active"])
        revoked = 0
        if not is_active:
            revoked = PlatformAPIToken.objects.filter(
                user=user, revoked_at__isnull=True
            ).update(revoked_at=timezone.now())
        record_platform_event(
            action=(
                "platform_operator_activate"
                if is_active
                else "platform_operator_deactivate"
            ),
            tenant_schema="all",
            detail=f"Switched {user.get_username()} {'on' if is_active else 'off'}.",
            operator=acting_user.get_username(),
            metadata={
                "username": user.get_username(),
                "api_tokens_revoked": revoked,
            },
        )
    return user


def _password_message(user, *, base_url: str) -> EmailMultiAlternatives:
    path = reverse(
        "platform_console:password_choose",
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
        },
    )
    context = {
        "operator_name": user.get_full_name().strip() or user.get_username(),
        "username": user.get_username(),
        "is_new": not user.has_usable_password(),
        "password_url": f"{base_url}{path}",
        "expiry_hours": max(1, settings.PASSWORD_RESET_TIMEOUT // 3600),
    }
    message = EmailMultiAlternatives(
        subject="[Platform Console] Choose your password",
        body=render_to_string("emails/platform_operator_password.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    )
    message.attach_alternative(
        render_to_string("emails/platform_operator_password.html", context),
        "text/html",
    )
    return message


def send_operator_password_link(user, *, base_url: str, operator: str) -> None:
    """Email an operator a link to choose a password. Nobody else sees it."""
    if not user.is_active:
        raise ValidationError("Switch this operator on before sending a link.")
    if not user.email:
        raise ValidationError("Add an email address for this operator first.")
    try:
        _password_message(user, base_url=base_url).send(fail_silently=False)
    except (SMTPException, OSError) as error:
        logger.exception("Operator password link could not be sent.")
        raise ValidationError(
            "The email could not be sent. Check the email settings and try again."
        ) from error
    record_platform_event(
        action="platform_operator_password_link",
        tenant_schema="all",
        detail=f"Emailed {user.get_username()} a link to choose a password.",
        operator=operator,
        metadata={"username": user.get_username()},
    )


def _send_quietly(messages) -> None:
    for message in messages:
        try:
            message.send(fail_silently=False)
        except (SMTPException, OSError):
            logger.exception("Operator password link could not be sent.")


def request_password_link(identity: str, *, base_url: str) -> None:
    """Handle "Forgot password" without showing whether an account exists.

    The email leaves on its own thread, so the page answers equally fast for
    known and unknown accounts.
    """
    identity = identity.strip()
    if not identity:
        return
    matches = [
        user
        for user in platform_operators().filter(
            Q(username__iexact=identity) | Q(email__iexact=identity), is_active=True
        )
        if user.email
    ]
    if not matches:
        return
    messages = [_password_message(user, base_url=base_url) for user in matches]
    for user in matches:
        record_platform_event(
            action="platform_operator_password_link",
            tenant_schema="all",
            detail=f"{user.get_username()} asked for a link to choose a password.",
            operator=user.get_username(),
            metadata={"username": user.get_username(), "source": "forgot_password"},
        )
    threading.Thread(
        target=_send_quietly,
        args=(messages,),
        name="operator-password-mail",
        daemon=True,
    ).start()


def record_password_change(user) -> None:
    record_platform_event(
        action="platform_operator_password_change",
        tenant_schema="all",
        detail=f"{user.get_username()} chose a new password.",
        operator=user.get_username(),
        metadata={"username": user.get_username()},
    )
