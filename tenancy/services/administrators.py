"""First sign-in for school administrators created from the Platform Console."""

import logging
from smtplib import SMTPException

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import connection
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.models import StaffRole
from tenancy.models import Domain, Tenant
from tenancy.services.audit import record_platform_event

logger = logging.getLogger(__name__)


def _tenant_is_migrated(tenant: Tenant) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = %s",
            [tenant.schema_name, "core_userprofile"],
        )
        return bool(cursor.fetchone())


def list_administrators_awaiting_sign_in(tenant: Tenant) -> list:
    """Return active administrators who have never been given a password."""

    if not _tenant_is_migrated(tenant):
        return []
    with tenant:
        administrators = get_user_model().objects.filter(
            is_active=True,
            profile__role__in=(StaffRole.HEADMASTER, StaffRole.ADMIN),
        ).order_by("username")
        return [user for user in administrators if not user.has_usable_password()]


def send_administrator_sign_in_link(
    tenant: Tenant,
    user_id,
    *,
    operator: str,
    scheme: str = "https",
    port: int | None = None,
):
    """Email a link that lets a new administrator choose their first password.

    Only accounts without a password qualify, so the console cannot be used to
    reset the password of an administrator who already signs in.
    """

    if not tenant.is_active:
        raise ValidationError("Activate the school before sending a sign-in link.")

    domain = (
        Domain.objects.filter(tenant=tenant, is_verified=True, folder="")
        .order_by("-is_primary", "domain")
        .first()
    )
    if domain is None:
        raise ValidationError(
            "Add and verify a hostname before sending a sign-in link."
        )

    user = next(
        (
            candidate
            for candidate in list_administrators_awaiting_sign_in(tenant)
            if str(candidate.pk) == str(user_id)
        ),
        None,
    )
    if user is None:
        raise ValidationError(
            "This administrator was not found or already has a password."
        )
    if not user.email:
        raise ValidationError(
            f"Administrator '{user.username}' has no email address."
        )

    path = reverse(
        "core:password_reset_confirm",
        urlconf=settings.TENANTS["default"]["URLCONF"],
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
        },
    )
    host = f"{domain.domain}:{port}" if port else domain.domain
    context = {
        "administrator_name": user.get_full_name() or user.username,
        "username": user.username,
        "school_name": tenant.name,
        "sign_in_url": f"{scheme}://{host}{path}",
        "expiry_hours": max(1, settings.PASSWORD_RESET_TIMEOUT // 3600),
    }
    message = EmailMultiAlternatives(
        subject=f"[{tenant.name}] Set your administrator password",
        body=render_to_string("emails/administrator_sign_in.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    )
    message.attach_alternative(
        render_to_string("emails/administrator_sign_in.html", context),
        "text/html",
    )
    try:
        message.send(fail_silently=False)
    except (SMTPException, OSError) as error:
        logger.exception(
            "Administrator sign-in link could not be sent for %s",
            tenant.schema_name,
        )
        raise ValidationError(
            "The email could not be sent. Check the email settings and try again."
        ) from error

    record_platform_event(
        action="administrator_sign_in_link",
        tenant_schema=tenant.schema_name,
        detail=f"Sent a sign-in link to administrator '{user.username}'.",
        operator=operator,
        metadata={"username": user.username},
    )
    return user
