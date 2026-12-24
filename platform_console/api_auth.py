"""Authentication and request policy for the platform-console JSON API."""
from __future__ import annotations

from datetime import timedelta
from functools import wraps
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import (
    ObjectDoesNotExist,
    PermissionDenied,
    ValidationError,
)
from django.http import Http404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from core.api.base import (
    APIError,
    AuthenticationRequired,
    Forbidden,
    error,
)
from platform_console.decorators import (
    is_platform_billing,
    is_platform_operator,
    is_platform_owner,
    is_platform_support,
)
from tenancy.models import PlatformAPIToken


def assert_public_host(request):
    """Keep operator routes on the configured public website and public schema."""
    from django_pgschemas.schema import get_current_schema

    allowed_hosts = {
        host.strip().lower().rstrip(".")
        for host in getattr(settings, "PUBLIC_WEBSITE_DOMAIN", "").split(",")
        if host.strip()
    }
    host = (urlsplit(f"//{request.get_host()}").hostname or "").lower().rstrip(".")
    if (
        not getattr(request, "is_public_website", False)
        or get_current_schema().schema_name != "public"
        or host not in allowed_hosts
    ):
        raise APIError(
            "public_host_required",
            "The platform API is available only on the configured public host.",
            status=404,
        )


def _bearer_token(request):
    value = (request.META.get("HTTP_AUTHORIZATION") or "").strip().split(None, 1)
    if len(value) != 2 or value[0].lower() != "bearer":
        return ""
    return value[1].strip()


def _touch_token(token):
    interval = max(0, getattr(settings, "PLATFORM_API_TOKEN_TOUCH_INTERVAL", 300))
    now = timezone.now()
    if token.last_used_at is None or now - token.last_used_at >= timedelta(seconds=interval):
        PlatformAPIToken.objects.filter(pk=token.pk).update(last_used_at=now)
        token.last_used_at = now


def platform_api(methods=("GET",), *, permission="operator", auth=True):
    """Require a public-host request, bearer token, and matching platform role."""
    allowed_methods = tuple(method.upper() for method in methods)

    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                if request.method not in allowed_methods:
                    return error(
                        request,
                        "method_not_allowed",
                        f"Use one of: {', '.join(allowed_methods)}.",
                        status=405,
                        headers={"Allow": ", ".join(allowed_methods)},
                    )
                if not getattr(settings, "PLATFORM_API_ENABLED", True):
                    return error(
                        request,
                        "api_disabled",
                        "The platform API is disabled for this deployment.",
                        status=503,
                    )
                assert_public_host(request)
                if auth:
                    token = PlatformAPIToken.resolve(_bearer_token(request))
                    if token is None:
                        raise AuthenticationRequired()
                    user = token.user
                    if not is_platform_operator(user):
                        raise Forbidden(
                            "Platform operator access is required.",
                            code="role_forbidden",
                        )
                    if permission == "owner" and not is_platform_owner(user):
                        raise Forbidden(
                            "Platform owner access is required.",
                            code="role_forbidden",
                        )
                    if permission == "billing" and not is_platform_billing(user):
                        raise Forbidden(
                            "Platform billing access is required.",
                            code="role_forbidden",
                        )
                    if permission == "support" and not is_platform_support(user):
                        raise Forbidden(
                            "Platform support access is required.",
                            code="role_forbidden",
                        )
                    request.platform_api_token = token
                    request.platform_api_user = user
                    _touch_token(token)
                return view(request, *args, **kwargs)
            except APIError as exc:
                return error(
                    request,
                    exc.code,
                    exc.message,
                    status=exc.status,
                    fields=exc.fields,
                    headers=exc.headers,
                )
            except Http404:
                return error(
                    request,
                    "not_found",
                    "The requested object was not found.",
                    status=404,
                )
            except ObjectDoesNotExist:
                return error(
                    request,
                    "not_found",
                    "The requested object was not found.",
                    status=404,
                )
            except PermissionDenied as exc:
                return error(
                    request,
                    "forbidden",
                    str(exc) or "You do not have permission to perform this action.",
                    status=403,
                )
            except ValidationError as exc:
                fields = (
                    exc.message_dict
                    if hasattr(exc, "message_dict")
                    else {"non_field_errors": exc.messages}
                )
                return error(
                    request,
                    "validation_error",
                    "The request could not be processed.",
                    status=400,
                    fields=fields,
                )
            except ValueError as exc:
                return error(
                    request,
                    "validation_error",
                    str(exc) or "The request could not be processed.",
                    status=400,
                )

        return csrf_exempt(wrapped)

    return decorate


def public_api(methods=("POST",)):
    """Apply public-host/method checks without requiring an existing token."""
    return platform_api(methods, auth=False)
