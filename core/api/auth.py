"""Bearer-token authentication and capability reporting for the mobile API."""
from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from core.models import APIAccessToken, StaffRole, get_user_profile
from core.permissions import (
    ADMIN_ROLES,
    CONDUCT_MANAGEMENT_ROLES,
    EXEAT_APPROVAL_ROLES,
    EXEAT_CREATE_ROLES,
    EXEAT_ROLES,
    GATE_ROLES,
    REPORT_ROLES,
    ROLL_CALL_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    STUDENT_MANAGEMENT_ROLES,
    STUDENT_RECORD_ROLES,
    STUDENT_REGISTRY_ROLES,
    has_entitled_role,
    works_with_secondary_students,
)
from core.services.headmaster import has_final_say, is_headmaster

FEATURE_KEYS = (
    "roll_call",
    "exeat_gate",
    "student_id_cards",
    "sms_dispatch",
    "roster_import",
    "advanced_reports",
    "priority_support",
    "academic_features",
    "student_identity",
    "boarding_management",
    "movement_safety",
    "student_welfare",
    "guardian_communication",
    "insights_reporting",
)


def _bearer_value(request):
    header = (request.META.get("HTTP_AUTHORIZATION") or "").strip()
    if not header:
        return ""
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def authenticate_bearer(request):
    """Resolve the bearer token, or ``None`` when it is missing or unusable.

    Session cookies are deliberately ignored: a logged-in browser must not be
    able to call the API without a token, which keeps CSRF out of the API
    threat model entirely.
    """
    raw_key = _bearer_value(request)
    if not raw_key:
        return None
    token = APIAccessToken.resolve(raw_key)
    if token is None:
        return None

    interval = getattr(settings, "API_TOKEN_TOUCH_INTERVAL", 300)
    now = timezone.now()
    if token.last_used_at is None or (now - token.last_used_at) >= timedelta(
        seconds=max(0, interval)
    ):
        APIAccessToken.objects.filter(pk=token.pk).update(last_used_at=now)
        token.last_used_at = now
    return token


def user_has_any_role(user, roles):
    return has_entitled_role(user, *roles)


def role_value(user):
    if user.is_superuser:
        return StaffRole.ADMIN
    profile = get_user_profile(user)
    return profile.role if profile else StaffRole.UNASSIGNED


def house_for_user(user):
    """Return the user's assigned house, or ``None`` for school-wide staff."""
    housemaster = getattr(user, "housemaster", None)
    return getattr(housemaster, "house", None)


def campus_for_user(user):
    """Return the user's assigned campus for non-admin accounts, or ``None``."""
    from core.permissions import get_campus_scope

    return get_campus_scope(user)


def scope_campus_id(user):
    """Return the campus UUID a non-admin user is restricted to, or ``None``."""
    campus = campus_for_user(user)
    return campus.pk if campus else None


def capabilities(user):
    """Return the role- and entitlement-derived permission map for mobile clients."""
    profile = get_user_profile(user)
    role = role_value(user)
    is_admin = bool(user.is_superuser or (profile and profile.is_admin))
    final_say = has_final_say(user)
    house = house_for_user(user)
    campus = campus_for_user(user)
    flags = feature_flags()
    boarding_enabled = flags.get("boarding_management", True)
    movement_enabled = flags.get("movement_safety", True)
    welfare_enabled = flags.get("student_welfare", True)
    exeats_enabled = movement_enabled and works_with_secondary_students(user)

    return {
        "role": role,
        "is_admin": is_admin,
        "is_headmaster": is_headmaster(user),
        "final_approvals": final_say,
        "is_domestic_head": bool(boarding_enabled and profile and profile.is_domestic_head),
        "is_academic_head": has_entitled_role(user, StaffRole.ACADEMIC_HEAD),
        "is_senior_housemaster": bool(boarding_enabled and profile and profile.is_senior_housemaster),
        "is_housemaster": bool(boarding_enabled and profile and profile.is_housemaster),
        "is_teacher": has_entitled_role(user, StaffRole.TEACHER),
        "is_gate_officer": bool(movement_enabled and profile and profile.is_gate_officer),
        "is_medical": bool(welfare_enabled and profile and profile.is_medical),
        "house_id": str(house.pk) if house else None,
        "house_name": house.name if house else None,
        "campus_id": str(campus.pk) if campus else None,
        "campus_name": campus.name if campus else None,
        "students_view": is_admin or has_entitled_role(user, *STUDENT_RECORD_ROLES),
        "students_edit": is_admin or has_entitled_role(user, *STUDENT_REGISTRY_ROLES),
        "students_manage": is_admin or has_entitled_role(user, *STUDENT_MANAGEMENT_ROLES),
        "exeats_view": exeats_enabled and (is_admin or has_entitled_role(user, *EXEAT_ROLES, StaffRole.FORM_MASTER)),
        "exeats_create": exeats_enabled and (is_admin or has_entitled_role(user, *EXEAT_CREATE_ROLES)),
        "exeats_approve": exeats_enabled
        and (final_say or (not is_admin and has_entitled_role(user, *EXEAT_APPROVAL_ROLES))),
        "gate_operate": movement_enabled and (is_admin or has_entitled_role(user, *GATE_ROLES)),
        "roll_call": boarding_enabled and (is_admin or has_entitled_role(user, *ROLL_CALL_ROLES)),
        "conduct": welfare_enabled and (is_admin or has_entitled_role(user, *CONDUCT_MANAGEMENT_ROLES)),
        "reports": is_admin or has_entitled_role(user, *REPORT_ROLES),
        "configuration": is_admin,
        "roll_call_dormitory_ids": (
            None
            if user.is_superuser or has_entitled_role(user, *SCHOOL_WIDE_BOARDING_ROLES)
            else (
                [
                    str(dormitory_id)
                    for dormitory_id in profile.roll_call_dormitories.values_list(
                        "pk", flat=True
                    )
                ]
                if profile
                else []
            )
        ),
        "public_directory": True,
    }


def feature_flags():
    try:
        from tenancy.entitlements import feature_enabled
    except Exception:  # pragma: no cover - tenancy always importable
        return {key: True for key in FEATURE_KEYS}
    return {key: bool(feature_enabled(key)) for key in FEATURE_KEYS}


def scope_house_id(user):
    """Return the house UUID a non-privileged user is limited to.

    ``None`` means "no house filter". A ``PermissionDenied`` for a staff member
    with no assigned house is surfaced to the caller so the endpoint can return
    a clear ``403`` instead of silently returning school-wide data.
    """
    try:
        from core.permissions import get_house_scope

        house = get_house_scope(user)
    except PermissionDenied:
        raise
    return house.pk if house else None


def enforce_token_limit(user, *, keep=None, max_tokens=None):
    """Revoke oldest tokens so a user stays within the device limit."""
    max_tokens = max_tokens or getattr(settings, "API_TOKEN_MAX_PER_USER", 8)
    if not max_tokens or max_tokens < 1:
        return 0
    active = APIAccessToken.objects.filter(
        user=user,
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).order_by("-created_at")
    if keep is not None:
        active = active.exclude(pk=keep.pk)
    # ``keep`` is not part of ``active``, so allow one fewer other session.
    others_allowed = max(0, max_tokens - (1 if keep is not None else 0))
    stale = list(active.values_list("pk", flat=True)[others_allowed:])
    if not stale:
        return 0
    return APIAccessToken.objects.filter(pk__in=stale).update(
        revoked_at=timezone.now(),
        revoked_reason="device_limit",
    )
