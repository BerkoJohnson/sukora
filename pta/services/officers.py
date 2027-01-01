"""Switching the portal on, and who holds each PTA position."""

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.models import AuditEvent, StaffRole, UserProfile
from core.services.guardian_decisions import guardian_decision_origin

from ..models import PtaEvent, PtaOfficer, PtaSettings

Position = PtaOfficer.Position


def display_name(user):
    return user.get_full_name() or user.get_username()


def record_event(user, summary):
    """Add to the PTA's own history. Keep students' names out of ``summary``."""
    return PtaEvent.objects.create(
        actor=user, actor_name=display_name(user), summary=summary[:500]
    )


def get_settings():
    return PtaSettings.objects.get_or_create(pk=PtaSettings.SOLO_PK)[0]


def lock_settings():
    """Hold the PTA's books until the transaction ends."""
    get_settings()
    return PtaSettings.objects.select_for_update().get(pk=PtaSettings.SOLO_PK)


def active_officers():
    return {
        officer.position: officer
        for officer in PtaOfficer.objects.filter(ended_on__isnull=True).select_related(
            "user"
        )
    }


def _school_event(user, summary):
    """Show a school decision in both the school's history and the PTA's."""
    record_event(user, summary)
    AuditEvent.record(
        actor=user,
        action=AuditEvent.Action.ADMIN_EDIT,
        target_type="PtaSettings",
        target_id=PtaSettings.SOLO_PK,
        summary=summary,
    )


@transaction.atomic
def set_enabled(enabled, *, actor):
    books = lock_settings()
    if books.enabled == enabled:
        return books
    books.enabled = enabled
    books.save(update_fields=["enabled"])
    _school_event(actor, f"The PTA portal was switched {'on' if enabled else 'off'}.")
    return books


def _account_for_term(username, first_name, last_name, email):
    """Make a login, or bring back one that only ever belonged to the PTA."""
    user_model = get_user_model()
    user = user_model.objects.filter(username__iexact=username).first()
    if user is None:
        user = user_model(username=username)
    else:
        profile = UserProfile.objects.filter(user=user).first()
        past_officer = PtaOfficer.objects.filter(user=user).exists()
        serving = PtaOfficer.objects.filter(user=user, ended_on__isnull=True).exists()
        is_staff = user.is_staff or user.is_superuser or (
            profile is not None and profile.role != StaffRole.UNASSIGNED
        )
        if is_staff or serving or not past_officer:
            raise ValidationError(
                {"username": "This username is already used. Choose another one."}
            )
    user.first_name = first_name
    user.last_name = last_name
    user.email = email
    user.is_active = True
    user.is_staff = False
    # Signs the person out everywhere; they choose a password with the link.
    user.set_unusable_password()
    user.save()
    UserProfile.objects.get_or_create(
        user=user, defaults={"role": StaffRole.UNASSIGNED}
    )
    return user


def _appoint(position, *, actor, username, first_name, last_name, email):
    lock_settings()
    if PtaOfficer.objects.filter(position=position, ended_on__isnull=True).exists():
        label = Position(position).label.lower()
        raise ValidationError(f"End the current {label}'s term first.")
    try:
        with transaction.atomic():
            user = _account_for_term(
                username.strip(), first_name.strip(), last_name.strip(), email.strip()
            )
    except IntegrityError as error:
        raise ValidationError(
            {"username": "This username is already used. Choose another one."}
        ) from error
    return PtaOfficer.objects.create(
        user=user,
        position=position,
        full_name=display_name(user),
        started_on=timezone.localdate(),
        appointed_by=actor,
        appointed_by_name=display_name(actor),
    )


def _end_term(officer, *, actor):
    lock_settings()
    officer = PtaOfficer.objects.select_for_update().get(pk=officer.pk)
    if officer.ended_on:
        raise ValidationError("This term has already ended.")
    officer.ended_on = timezone.localdate()
    officer.save(update_fields=["ended_on", "updated_at"])
    user = officer.user
    user.is_active = False
    user.set_unusable_password()
    user.save(update_fields=["is_active", "password"])
    return officer


@transaction.atomic
def appoint_chairman(*, actor, **details):
    """Done by the school. Everyone in the PTA can see it in the history."""
    officer = _appoint(Position.CHAIRMAN, actor=actor, **details)
    _school_event(actor, f"{officer.full_name} was made PTA chairman.")
    return officer


@transaction.atomic
def end_chairman(officer, *, actor):
    if not officer.is_chairman:
        raise ValidationError("Only the chairman ends another officer's term.")
    officer = _end_term(officer, actor=actor)
    _school_event(actor, f"{officer.full_name}'s term as PTA chairman was ended.")
    return officer


def _require_chairman(chairman):
    if not chairman.is_chairman or chairman.ended_on:
        raise ValidationError("Only the chairman can do this.")


@transaction.atomic
def appoint_officer(position, *, chairman, **details):
    _require_chairman(chairman)
    if position not in (Position.TREASURER, Position.SECRETARY):
        raise ValidationError("The school appoints the chairman.")
    officer = _appoint(position, actor=chairman.user, **details)
    record_event(
        chairman.user,
        f"{officer.full_name} was made {officer.get_position_display().lower()}.",
    )
    return officer


@transaction.atomic
def end_officer(officer, *, chairman):
    _require_chairman(chairman)
    if officer.is_chairman:
        raise ValidationError("The school ends the chairman's term.")
    officer = _end_term(officer, actor=chairman.user)
    record_event(
        chairman.user,
        f"{officer.full_name}'s term as "
        f"{officer.get_position_display().lower()} was ended.",
    )
    return officer


@transaction.atomic
def new_password_link(officer, request):
    """Return a link that works once, for choosing a password.

    The old password stops working, so nobody can use this quietly to share an
    officer's login.
    """
    if officer.ended_on:
        raise ValidationError("This term has ended.")
    user = officer.user
    user.set_unusable_password()
    user.save(update_fields=["password"])
    record_event(
        request.user,
        f"A new password link was made for {officer.full_name} "
        f"({officer.get_position_display().lower()}).",
    )
    path = reverse(
        "core:password_reset_confirm",
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
        },
    )
    origin = guardian_decision_origin(request) or request.build_absolute_uri("/")
    return origin.rstrip("/") + path
