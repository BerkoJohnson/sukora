from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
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


def refuse_platform_request(request, message):
    """Say who can do this and offer a way back, instead of a bare message."""
    return render(
        request,
        "platform_console/denied.html",
        {
            "message": message,
            "platform_page_heading": "Not allowed",
            "show_console_shell": _is_platform_operator(request.user),
        },
        status=403,
    )


OWNERS_ONLY = "Only a platform owner can do this."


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
            return refuse_platform_request(
                request, "This account has not been given access to the console."
            )
        return view_func(request, *args, **kwargs)

    return wrapped


def platform_owner_write_required(view_func):
    @wraps(view_func)
    def owner_write(request, *args, **kwargs):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _is_platform_owner(
            request.user
        ):
            return refuse_platform_request(request, OWNERS_ONLY)
        return view_func(request, *args, **kwargs)

    return platform_required(owner_write)


def platform_support_write_required(view_func):
    @wraps(view_func)
    def support_write(request, *args, **kwargs):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _is_platform_support(
            request.user
        ):
            return refuse_platform_request(
                request, "Only a platform owner or the support team can do this."
            )
        return view_func(request, *args, **kwargs)

    return platform_required(support_write)


def platform_billing_write_required(view_func):
    """Routine billing work: invoices, payments and SMS top-ups."""

    @wraps(view_func)
    def billing_write(request, *args, **kwargs):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _is_platform_billing(
            request.user
        ):
            return refuse_platform_request(
                request, "Only a platform owner or the billing team can do this."
            )
        return view_func(request, *args, **kwargs)

    return platform_required(billing_write)


def platform_owner_required(view_func):
    """Pages that only an owner may open or change."""

    @wraps(view_func)
    def owner_only(request, *args, **kwargs):
        if not _is_platform_owner(request.user):
            return refuse_platform_request(request, OWNERS_ONLY)
        return view_func(request, *args, **kwargs)

    return platform_required(owner_only)


def opens_page(page_url):
    """For addresses that only receive a form.

    A form with a mistake is shown again at the address it was sent to, so
    opening that address must lead somewhere: ``page_url`` gives the page.
    """

    def decorate(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if request.method in {"GET", "HEAD"}:
                return redirect(page_url(**kwargs))
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorate


def is_platform_operator(user):
    return _is_platform_operator(user)


def is_platform_owner(user):
    return _is_platform_owner(user)


def is_platform_billing(user):
    return _is_platform_billing(user)


def is_platform_support(user):
    return _is_platform_support(user)
