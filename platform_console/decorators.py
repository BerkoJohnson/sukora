from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseForbidden
from django.urls import reverse
from django_pgschemas.schema import get_current_schema

PLATFORM_ROLES = (
    "platform_owner",
    "platform_billing",
    "platform_support",
)


def _assert_public_platform_request(request):
    if (
        getattr(request, "tenant", None) is not None
        or getattr(request, "is_public_website", False)
        or get_current_schema().schema_name != "public"
    ):
        raise PermissionDenied


def _is_platform_operator(user):
    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(name__in=PLATFORM_ROLES).exists()
        )
    )


def _is_platform_owner(user):
    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(name="platform_owner").exists()
        )
    )


def _is_platform_support(user):
    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(name__in={"platform_owner", "platform_support"}).exists()
        )
    )


def _is_platform_billing(user):
    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(name__in={"platform_owner", "platform_billing"}).exists()
        )
    )


def platform_required(view_func):
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        _assert_public_platform_request(request)
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return redirect_to_login(
                request.get_full_path(), reverse("platform_console:login")
            )
        if not _is_platform_operator(user):
            return HttpResponseForbidden("Platform operator access required.")
        return view_func(request, *args, **kwargs)

    return wrapped


def platform_owner_write_required(view_func):
    @wraps(view_func)
    def owner_write(request, *args, **kwargs):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _is_platform_owner(
            request.user
        ):
            return HttpResponseForbidden("Platform owner access required.")
        return view_func(request, *args, **kwargs)

    return platform_required(owner_write)


def platform_support_write_required(view_func):
    @wraps(view_func)
    def support_write(request, *args, **kwargs):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _is_platform_support(
            request.user
        ):
            return HttpResponseForbidden("Platform support access required.")
        return view_func(request, *args, **kwargs)

    return platform_required(support_write)


def platform_billing_write_required(view_func):
    """Routine billing work: invoices, payments and SMS top-ups."""

    @wraps(view_func)
    def billing_write(request, *args, **kwargs):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _is_platform_billing(
            request.user
        ):
            return HttpResponseForbidden("Platform billing access required.")
        return view_func(request, *args, **kwargs)

    return platform_required(billing_write)


def platform_owner_required(view_func):
    """Pages that only an owner may open or change."""

    @wraps(view_func)
    def owner_only(request, *args, **kwargs):
        if not _is_platform_owner(request.user):
            return HttpResponseForbidden("Platform owner access required.")
        return view_func(request, *args, **kwargs)

    return platform_required(owner_only)


def is_platform_operator(user):
    return _is_platform_operator(user)


def is_platform_owner(user):
    return _is_platform_owner(user)


def is_platform_billing(user):
    return _is_platform_billing(user)


def is_platform_support(user):
    return _is_platform_support(user)
