"""Authentication, onboarding invites, and device sessions."""
from __future__ import annotations

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from core.api.auth import (
    enforce_token_limit,
    feature_flags,
    role_value,
)
from core.api.base import (
    APIError,
    Conflict,
    Forbidden,
    NotFound,
    api_endpoint,
    error,
    no_content,
    parse_json,
    success,
)
from core.api.serializers import school_payload, staff_payload, user_payload
from core.models import (
    APIAccessToken,
    AuditEvent,
    Campus,
    House,
    PushDevice,
    StaffInvite,
    StaffRole,
    get_user_profile,
    staff_role_label,
)
from core.services.headmaster import is_headmaster
from core.services.staff_invites import (
    INVALID_CODE_MESSAGE,
    InvalidCode,
    InviteDetails,
    attach_status,
    cancel_invite,
    create_invite,
    find_open_invite,
    invites_with_status,
    join_address,
    join_school,
)
from core.throttling import client_ip, is_rate_limited
from tenancy.entitlements import is_subscription_read_only


# Invitations name their fields the way the forms do; the app adds "_id".
INVITE_FIELD_NAMES = {"house": "house_id", "campus": "campus_id"}


def _device_metadata(payload):
    device = payload.get("device") or {}
    if not isinstance(device, dict):
        raise APIError("invalid_device", "device must be an object.")
    platform = (device.get("platform") or "other").strip().lower()
    valid = {choice for choice, _ in APIAccessToken.Platform.choices}
    if platform not in valid:
        platform = APIAccessToken.Platform.OTHER
    return {
        "device_id": str(device.get("device_id") or "")[:128],
        "device_name": str(device.get("device_name") or "")[:150],
        "platform": platform,
        "app_version": str(device.get("app_version") or "")[:30],
    }


def _session_payload(request, token, raw_key, user):
    return {
        "token": raw_key,
        "token_type": "Bearer",
        "expires_at": token.expires_at.isoformat(),
        "canonical_origin": request.build_absolute_uri("/")[:-1],
        "user": user_payload(user),
        "school": school_payload(),
        "features": feature_flags(),
    }


def _unread_counts(user):
    from core.models import RollCallNotification, StaffNotification

    return {
        "notifications": StaffNotification.objects.filter(
            user=user, read_at__isnull=True
        ).count(),
        "roll_call_notifications": RollCallNotification.objects.filter(
            user=user, read_at__isnull=True
        ).count(),
    }


@api_endpoint(["POST"], auth=False)
def login(request):
    payload = parse_json(request)
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    if not username or not password:
        raise APIError(
            "validation_error",
            "Username and password are required.",
            fields={
                "username": ["This field is required."] if not username else [],
                "password": ["This field is required."] if not password else [],
            },
        )

    identity = f"{client_ip(request)}:{username.lower()}"
    window = getattr(settings, "API_LOGIN_RATE_WINDOW", 300)
    from core.throttling import RateLimitUnavailable

    try:
        limited = is_rate_limited(
            "api-login",
            identity,
            getattr(settings, "API_LOGIN_RATE_LIMIT", 10),
            window,
        )
    except RateLimitUnavailable:
        raise APIError(
            "rate_limit_unavailable",
            "Authentication throttling is temporarily unavailable. Try again shortly.",
            status=503,
            headers={"Retry-After": "60"},
        )
    if limited:
        raise APIError(
            "rate_limited",
            "Too many sign-in attempts. Try again later.",
            status=429,
            headers={"Retry-After": str(window)},
        )

    user = authenticate(request, username=username, password=password)
    if user is None:
        raise APIError(
            "invalid_credentials",
            "Invalid username or password.",
            status=401,
        )
    if not user.is_active:
        raise APIError(
            "account_inactive",
            "This staff account is inactive. Contact your school administrator.",
            status=403,
        )

    profile = get_user_profile(user)
    if profile is None or profile.role == StaffRole.UNASSIGNED:
        raise Forbidden(
            "This account has not been assigned a staff role yet. "
            "Contact your school administrator.",
            code="account_not_ready",
        )

    requested_role = (payload.get("role") or "").strip().upper()
    # An app installed before the Headmaster role existed signs in as ADMIN.
    if (
        requested_role
        and requested_role != role_value(user)
        and not (requested_role == StaffRole.ADMIN and is_headmaster(user))
    ):
        raise Forbidden(
            f"This account is registered as {profile.get_role_display()}, "
            f"not {dict(StaffRole.choices).get(requested_role, requested_role)}.",
            code="role_mismatch",
        )

    metadata = _device_metadata(payload)
    if metadata["device_id"]:
        APIAccessToken.objects.filter(
            user=user,
            device_id=metadata["device_id"],
            revoked_at__isnull=True,
        ).update(revoked_at=timezone.now(), revoked_reason="device_replaced")

    token, raw_key = APIAccessToken.issue(user, **metadata)
    enforce_token_limit(user, keep=token)
    return success(request, _session_payload(request, token, raw_key, user))


@api_endpoint(["POST"])
def refresh(request):
    old_token = request.api_token
    user = request.api_user

    profile = get_user_profile(user)
    if profile is None or profile.role == StaffRole.UNASSIGNED:
        raise Forbidden(
            "This account no longer has a staff role.",
            code="account_not_ready",
        )

    old_token.revoke("refreshed")
    token, raw_key = APIAccessToken.issue(
        user,
        device_id=old_token.device_id,
        device_name=old_token.device_name,
        platform=old_token.platform,
        app_version=old_token.app_version,
    )
    enforce_token_limit(user, keep=token)
    return success(request, _session_payload(request, token, raw_key, user))


@api_endpoint(["POST"])
def logout(request):
    request.api_token.revoke("logout")
    PushDevice.objects.filter(
        user=request.api_user,
        device_id=request.api_token.device_id or "__none__",
    ).update(is_active=False)
    return no_content(request)


@api_endpoint(["POST"])
def logout_all(request):
    revoked = APIAccessToken.objects.filter(
        user=request.api_user, revoked_at__isnull=True
    ).update(revoked_at=timezone.now(), revoked_reason="logout_all")
    PushDevice.objects.filter(user=request.api_user).update(is_active=False)
    return success(request, {"revoked_tokens": revoked})


@api_endpoint(["GET"])
def me(request):
    user = request.api_user
    return success(
        request,
        {
            "user": user_payload(user),
            "school": school_payload(),
            "features": feature_flags(),
            "unread": _unread_counts(user),
        },
    )


@api_endpoint(["POST"])
def change_password(request):
    payload = parse_json(request)
    current_password = str(payload.get("current_password") or "")
    new_password = str(payload.get("new_password") or "")
    user = request.api_user

    if not user.check_password(current_password):
        raise APIError(
            "invalid_password",
            "The current password is incorrect.",
            status=400,
            fields={"current_password": ["The current password is incorrect."]},
        )
    if not new_password:
        raise APIError(
            "validation_error",
            "A new password is required.",
            fields={"new_password": ["This field is required."]},
        )
    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise APIError(
            "validation_error",
            "The new password does not meet the school's password policy.",
            fields={"new_password": list(exc.messages)},
        )
    user.set_password(new_password)
    user.save(update_fields=["password"])

    revoked = (
        APIAccessToken.objects.filter(user=user, revoked_at__isnull=True)
        .exclude(pk=request.api_token.pk)
        .update(revoked_at=timezone.now(), revoked_reason="password_changed")
    )
    return success(request, {"revoked_tokens": revoked})


@api_endpoint(["GET"])
def devices(request):
    tokens = APIAccessToken.objects.filter(
        user=request.api_user,
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).order_by("-created_at")
    current = request.api_token.pk
    data = [
        {
            "id": str(token.pk),
            "prefix": token.key_prefix,
            "device_id": token.device_id,
            "device_name": token.device_name,
            "platform": token.platform,
            "app_version": token.app_version,
            "created_at": token.created_at.isoformat(),
            "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
            "expires_at": token.expires_at.isoformat(),
            "current": token.pk == current,
        }
        for token in tokens
    ]
    return success(request, data)


@api_endpoint(["DELETE"])
def revoke_device(request, token_id):
    try:
        token = APIAccessToken.objects.get(
            pk=token_id,
            user=request.api_user,
            revoked_at__isnull=True,
        )
    except (APIAccessToken.DoesNotExist, ValueError, DjangoValidationError):
        raise NotFound("That device session was not found.")
    token.revoke("revoked_by_user")
    AuditEvent.record(
        actor=request.api_user,
        action=AuditEvent.Action.API_TOKEN_REVOKED,
        target_type="APIAccessToken",
        target_id=token.pk,
        summary=f"Revoked API session {token.key_prefix}…",
    )
    return no_content(request)


# ---------------------------------------------------------------------------
# Onboarding: public invite validation and redemption
# ---------------------------------------------------------------------------
def _enforce_invite_rate_limit(request):
    """Throttle invite probing before touching the invite table."""
    window = getattr(settings, "API_LOGIN_RATE_WINDOW", 300)
    from core.throttling import RateLimitUnavailable

    try:
        limited = is_rate_limited(
            "api-invite",
            client_ip(request),
            getattr(settings, "API_INVITE_RATE_LIMIT", 60),
            window,
        )
    except RateLimitUnavailable:
        raise APIError(
            "rate_limit_unavailable",
            "Invite verification throttling is temporarily unavailable. Try again shortly.",
            status=503,
            headers={"Retry-After": "60"},
        )
    if limited:
        raise APIError(
            "rate_limited",
            "Too many attempts. Try again later.",
            status=429,
            headers={"Retry-After": str(window)},
        )


def _refuse_when_read_only():
    """Signed-in requests are checked in the API base; joining is not signed in."""
    if is_subscription_read_only():
        raise Forbidden(
            "This school's subscription is currently read-only. "
            "Ask the school office for help.",
            code="subscription_read_only",
        )


def _invalid_invite():
    return APIError("invalid_invite", INVALID_CODE_MESSAGE, status=404)


@api_endpoint(["POST"], auth=False)
@sensitive_variables()
def validate_invite(request):
    _enforce_invite_rate_limit(request)
    _refuse_when_read_only()
    payload = parse_json(request)
    invite = find_open_invite(str(payload.get("code") or ""))
    if invite is None:
        raise _invalid_invite()
    return success(
        request,
        {
            "role": invite.role,
            "role_display": staff_role_label(invite.role),
            "first_name": invite.first_name,
            "last_name": invite.last_name,
            "email": invite.email,
            "house": _named(invite.house),
            "campus": _named(invite.campus),
            "expires_at": invite.expires_at.isoformat(),
            "school": school_payload(),
        },
    )


@api_endpoint(["POST"], auth=False)
@sensitive_variables()
def redeem_invite(request):
    _enforce_invite_rate_limit(request)
    _refuse_when_read_only()
    payload = parse_json(request)
    metadata = _device_metadata(payload)
    try:
        with transaction.atomic():
            user = join_school(
                str(payload.get("code") or ""),
                username=str(payload.get("username") or ""),
                password=str(payload.get("password") or ""),
                first_name=str(payload.get("first_name") or ""),
                last_name=str(payload.get("last_name") or ""),
                phone_number=str(payload.get("phone_number") or ""),
                email=str(payload.get("email") or ""),
            )
            token, raw_key = APIAccessToken.issue(user, **metadata)
            enforce_token_limit(user, keep=token)
    except InvalidCode:
        raise _invalid_invite()

    return success(
        request,
        _session_payload(request, token, raw_key, user),
        status=201,
    )


# ---------------------------------------------------------------------------
# Admin: invite management
# ---------------------------------------------------------------------------
def _named(record):
    return {"id": str(record.pk), "name": record.name} if record else None


def _invite_payload(invite):
    return {
        "id": str(invite.pk),
        "code_prefix": invite.code_prefix,
        "role": invite.role,
        "role_display": staff_role_label(invite.role),
        "first_name": invite.first_name,
        "last_name": invite.last_name,
        "email": invite.email,
        "phone_number": invite.phone_number,
        "staff_id": invite.staff_id,
        "house": _named(invite.house),
        "campus": _named(invite.campus),
        "all_campuses": invite.all_campuses,
        "note": invite.note,
        "send_by": invite.send_by,
        "sending": invite.sending,
        "status": invite.status,
        "created_at": invite.created_at.isoformat(),
        "expires_at": invite.expires_at.isoformat(),
        "accepted_at": invite.accepted_at.isoformat() if invite.accepted_at else None,
        "accepted_by": (
            staff_payload(invite.accepted_by) if invite.accepted_by_id else None
        ),
    }


def _invite_choice(model, value, field):
    """Find the house or campus the app named, or say it was not found."""
    if not value:
        return None
    try:
        record = model.objects.filter(pk=value).first()
    except (ValueError, DjangoValidationError):
        record = None
    if record is None:
        message = f"The selected {field.removesuffix('_id')} was not found."
        raise APIError("validation_error", message, fields={field: [message]})
    return record


@api_endpoint(["GET", "POST"], roles=(StaffRole.ADMIN,))
@sensitive_variables()
def staff_invites(request):
    if request.method == "GET":
        from core.api.base import paginate

        queryset = (
            invites_with_status((request.GET.get("status") or "").strip())
            .select_related("house", "campus", "accepted_by", "sms_delivery")
            .order_by("-created_at")
        )
        invites, pagination = paginate(request, queryset, lambda invite: invite)
        return success(
            request,
            [_invite_payload(invite) for invite in attach_status(invites)],
            pagination=pagination,
        )

    payload = parse_json(request)
    details = InviteDetails(
        role=str(payload.get("role") or "").strip().upper(),
        first_name=str(payload.get("first_name") or ""),
        last_name=str(payload.get("last_name") or ""),
        email=str(payload.get("email") or ""),
        phone_number=str(payload.get("phone_number") or ""),
        house=_invite_choice(House, payload.get("house_id"), "house_id"),
        campus=_invite_choice(Campus, payload.get("campus_id"), "campus_id"),
        all_campuses=payload.get("all_campuses") is True,
        staff_id=str(payload.get("staff_id") or ""),
        note=str(payload.get("note") or ""),
        send_by=str(payload.get("send_by") or StaffInvite.SendBy.CODE).strip().lower(),
    )
    try:
        invite, raw_code = create_invite(
            details, actor=request.api_user, join_url=join_address(request)
        )
    except DjangoValidationError as exc:
        fields = {
            INVITE_FIELD_NAMES.get(name, name): messages
            for name, messages in exc.message_dict.items()
        }
        raise APIError(
            "validation_error",
            next(iter(fields.values()))[0],
            fields=fields,
        )
    data = _invite_payload(attach_status([invite])[0])
    # Only a code to be shown on screen is returned, and only this once.
    if raw_code:
        data["code"] = raw_code
    return success(request, data, status=201)


@api_endpoint(["DELETE"], roles=(StaffRole.ADMIN,))
def revoke_invite(request, invite_id):
    try:
        invite = StaffInvite.objects.get(pk=invite_id)
    except (StaffInvite.DoesNotExist, ValueError, DjangoValidationError):
        raise NotFound("That invite was not found.")
    try:
        cancel_invite(invite, actor=request.api_user)
    except DjangoValidationError as exc:
        raise Conflict(exc.messages[0])
    return no_content(request)
