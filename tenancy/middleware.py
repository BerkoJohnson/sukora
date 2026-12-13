"""
Tenant and platform-host routing plus CSRF middleware for the multi-tenancy
system.

VerifiedDomainRoutingMiddleware resolves the current tenant from the
request hostname or routes the reserved Platform Console host.
DynamicCsrfMiddleware extends Django's CsrfViewMiddleware to trust the
configured platform origin and verified tenant domains.
"""

import ipaddress
import logging
import time
import uuid
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import DisallowedHost, ValidationError
from django.http import Http404, JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.urls import set_urlconf
from django_pgschemas.routing.info import DomainInfo
from django_pgschemas.schema import activate, activate_public

from schoolsystem.cache import cache_set_on_commit

from .models import Domain, Tenant, normalize_domain

DOMAIN_CACHE_TTL_SECONDS = 300


def domain_cache_key(host: str) -> str:
    """Return the cross-tenant platform cache key for a verified hostname."""
    return f"platform:domain:{host}"


def _tenant_from_cache_payload(payload: dict) -> Tenant:
    tenant = Tenant(
        id=payload["id"],
        schema_name=payload["schema_name"],
        name=payload["name"],
        is_active=payload["is_active"],
        created_at=payload.get("created_at"),
    )
    tenant._state.adding = False
    tenant._state.db = "default"
    return tenant

logger = logging.getLogger(__name__)

# Liveness is answered without touching the database. Readiness is delegated to
# the URL view in the public schema so it can verify PostgreSQL before routing.
LIVENESS_PATHS = frozenset({"/live", "/live/"})
READINESS_PATHS = frozenset({"/healthz", "/healthz/"})

# The mobile API requires machine-readable tenant-resolution failures. Web
# routes keep their existing HTML 404 behaviour.
API_PATH_PREFIX = "/api/"
PUBLIC_API_PATHS = frozenset(
    {
        "/api/v1/public/schools",
        "/api/v1/public/schools/",
        "/api/v1/telemetry/client-error",
        "/api/v1/telemetry/client-error/",
    }
)


def _api_error(request, *, code, message, status):
    request_id = (request.META.get("HTTP_X_REQUEST_ID") or "").strip()[:64]
    return JsonResponse(
        {
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id or uuid.uuid4().hex,
            }
        },
        status=status,
    )


class VerifiedDomainRoutingMiddleware:
    """
    New-style middleware that resolves the current tenant from the request
    hostname against verified ``Domain`` records.

    Improvements over the legacy ``MiddlewareMixin`` version:

    * Uses ``try ... finally`` to guarantee ``activate_public()`` runs even
      when downstream views raise unhandled exceptions, preventing
      connection-pool contamination with persistent connections
      (``CONN_MAX_AGE``).
    * Bypasses tenant resolution for liveness and readiness probes so cloud
      probes can reach the service before any school domain is configured
      without a ``Domain`` record.
    * Correctly parses IPv6 bracket notation (e.g. ``[::1]:8000``)
      instead of splitting on ``:`` and producing garbage.
    * Allows a reserved ``PLATFORM_ADMIN_DOMAIN`` setting for the
      public-schema Platform Console.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    # Cache of the normalized public-website hosts, keyed on the raw settings
    # that produced it so ``override_settings`` still takes effect.
    _public_hosts_cache: tuple[str, frozenset[str]] | None = None

    def __call__(self, request):
        activate_public()
        set_urlconf(None)
        is_api = request.path.startswith(API_PATH_PREFIX)

        # Bypass tenant resolution for health-check probes.
        if request.path in LIVENESS_PATHS:
            return JsonResponse({"status": "ok"})
        if request.path in READINESS_PATHS:
            return self.get_response(request)

        try:
            host = self._extract_hostname(request)
        except (DisallowedHost, ValidationError) as error:
            if is_api:
                return _api_error(
                    request,
                    code="tenant_not_found",
                    message="No active school is configured for this hostname.",
                    status=404,
                )
            raise Http404(
                "No active school is configured for this hostname."
            ) from error

        platform_admin_domain = getattr(
            settings, "PLATFORM_ADMIN_DOMAIN", None
        )
        normalized_platform_domain = (
            platform_admin_domain.strip().lower().rstrip(".")
            if platform_admin_domain
            else None
        )
        if (
            normalized_platform_domain == host
            and host not in self._public_website_hosts()
        ):
            if is_api:
                return _api_error(
                    request,
                    code="tenant_not_found",
                    message="This hostname does not serve the school API.",
                    status=404,
                )
            if Domain.objects.filter(domain=host).exists():
                raise Http404(
                    "The platform hostname is reserved and cannot serve a school."
                )
            request.is_platform_console = True
            request.urlconf = settings.PLATFORM_CONSOLE_URLCONF
            set_urlconf(request.urlconf)
            try:
                response = self.get_response(request)
            finally:
                activate_public()
                set_urlconf(None)
            return response

        # Public marketing website host: serve the public URLconf from the
        # public schema. Marketing pages therefore cannot reach any school's
        # tables, and tenant hosts are completely unaffected.
        if host in self._public_website_hosts():
            if is_api and request.path not in PUBLIC_API_PATHS:
                return _api_error(
                    request,
                    code="tenant_not_found",
                    message=(
                        "The mobile API is served from your school's own hostname, "
                        "not the public website."
                    ),
                    status=404,
                )
            # Keep the marketing host stateless and isolated from operator
            # sessions, even though the public schema has session tables for
            # the separately routed Platform Console.
            request.COOKIES.pop(settings.SESSION_COOKIE_NAME, None)
            request.is_public_website = True
            request.urlconf = settings.PUBLIC_WEBSITE_URLCONF
            set_urlconf(request.urlconf)
            try:
                response = self.get_response(request)
            finally:
                activate_public()
                set_urlconf(None)
            return response

        cache_key = domain_cache_key(host)
        cached_payload = cache.get(cache_key)
        if isinstance(cached_payload, dict) and cached_payload.get("is_active"):
            tenant = _tenant_from_cache_payload(cached_payload)
        else:
            domain = (
                Domain.objects.select_related("tenant")
                .filter(
                    domain=host,
                    folder="",
                    is_verified=True,
                    tenant__is_active=True,
                )
                .first()
            )
            if domain is None:
                if is_api:
                    return _api_error(
                        request,
                        code="tenant_not_found",
                        message="No active school is configured for this hostname.",
                        status=404,
                    )
                raise Http404(
                    "No active school is configured for this hostname."
                )

            tenant = domain.tenant
            if isinstance(tenant, Tenant) and tenant.pk is not None:
                cache_set_on_commit(
                    cache_key,
                    {
                        "id": tenant.pk,
                        "schema_name": tenant.schema_name,
                        "name": tenant.name,
                        "is_active": tenant.is_active,
                        "created_at": tenant.created_at,
                    },
                    timeout=DOMAIN_CACHE_TTL_SECONDS,
                )
        tenant.routing = DomainInfo(domain=host)
        request.tenant = tenant
        request.urlconf = settings.TENANTS["default"]["URLCONF"]
        set_urlconf(request.urlconf)
        activate(tenant)
        try:
            response = self.get_response(request)
        finally:
            activate_public()
            set_urlconf(None)
        return response

    @classmethod
    def _public_website_hosts(cls):
        """Return the configured public marketing website hosts.

        Normalized and cached against the raw setting so that
        ``override_settings`` in tests still takes effect.
        """
        raw = " ".join(
            [
                getattr(settings, "PUBLIC_WEBSITE_DOMAIN", "") or "",
                str(getattr(settings, "PUBLIC_WEBSITE_ENABLED", True)),
            ]
        )
        cached = cls._public_hosts_cache
        if cached is not None and cached[0] == raw:
            return cached[1]

        hosts: frozenset[str] = frozenset()
        if getattr(settings, "PUBLIC_WEBSITE_ENABLED", True):
            configured = getattr(settings, "PUBLIC_WEBSITE_DOMAIN", "") or ""
            normalized = set()
            for entry in configured.split(","):
                candidate = entry.strip()
                if not candidate:
                    continue
                try:
                    normalized.add(normalize_domain(candidate))
                except ValidationError:
                    logger.warning(
                        "Ignoring invalid PUBLIC_WEBSITE_DOMAIN entry: %r",
                        candidate,
                    )
            hosts = frozenset(normalized)

        cls._public_hosts_cache = (raw, hosts)
        return hosts

    @staticmethod
    def _extract_hostname(request):
        """
        Extract and normalize the hostname from the request, correctly
        handling IPv6 bracket notation (e.g. ``[::1]:8000``).
        """
        raw_host = request.get_host()

        # IPv6 bracket notation: [::1]:8000 -> ::1
        if raw_host.startswith("["):
            bracket_end = raw_host.find("]")
            if bracket_end != -1:
                inner = raw_host[1:bracket_end]
                try:
                    ipaddress.ip_address(inner)
                    # Valid IPv6 literal -- will never match a Domain record
                    # but let the caller handle the resulting 404.
                    return inner
                except ValueError:
                    pass

        # Standard host:port split.
        host = raw_host.split(":", 1)[0]
        return normalize_domain(host)


class DynamicCsrfMiddleware(CsrfViewMiddleware):
    """
    Drop-in replacement for ``django.middleware.csrf.CsrfViewMiddleware``
    that dynamically trusts verified tenant domains.

    Django 4.0+ enforces ``Origin`` header checking on HTTPS POST requests.
    When tenants are mapped to custom domains the static
    ``CSRF_TRUSTED_ORIGINS`` setting cannot keep pace.  This middleware
    falls back to checking the ``Origin`` header against the ``Domain``
    model, using a class-level in-memory cache refreshed every five
    minutes to avoid per-request database queries.

    Place this middleware in the same position as
    ``django.middleware.csrf.CsrfViewMiddleware`` in the ``MIDDLEWARE``
    list (i.e. after ``SessionMiddleware``, before
    ``AuthenticationMiddleware``).
    """

    _domain_tenant_cache: dict[str, object] | None = None
    _cache_timestamp: float = 0.0
    _CACHE_TTL: int = 300  # seconds

    def _origin_verified(self, request):
        if super()._origin_verified(request):
            return True

        if not settings.TENANCY_ENABLED:
            return False

        request_origin = request.META.get("HTTP_ORIGIN")
        if not request_origin:
            return False

        try:
            parsed = urlparse(request_origin)
        except Exception:
            return False
        if not parsed.hostname:
            return False

        # Reject protocol-downgrade origins: an http:// origin on an
        # HTTPS request must never be trusted.
        expected_scheme = "https" if request.is_secure() else "http"
        if parsed.scheme != expected_scheme:
            return False
        if (
            parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            return False

        platform_domain = getattr(settings, "PLATFORM_ADMIN_DOMAIN", None)
        if platform_domain:
            normalized_platform_domain = (
                platform_domain.strip().lower().rstrip(".")
            )
            request_host = VerifiedDomainRoutingMiddleware._extract_hostname(
                request
            )
            if (
                request_host == normalized_platform_domain
                and parsed.hostname
                and parsed.hostname.lower().rstrip(".")
                == normalized_platform_domain
            ):
                return True

        tenant = getattr(request, "tenant", None)
        tenant_id = getattr(tenant, "pk", None)
        if tenant_id is None:
            return False
        return tenant_id == self._verified_domains_by_tenant().get(parsed.hostname)

    @classmethod
    def _verified_domains_by_tenant(cls):
        """Return a cached map of verified hostnames to their active tenant."""
        now = time.monotonic()
        if (
            cls._domain_tenant_cache is None
            or (now - cls._cache_timestamp) > cls._CACHE_TTL
        ):
            cls._domain_tenant_cache = dict(
                Domain.objects.filter(
                    is_verified=True,
                    tenant__is_active=True,
                ).values_list("domain", "tenant_id")
            )
            cls._cache_timestamp = now
        return cls._domain_tenant_cache

    @classmethod
    def invalidate_cache(cls):
        """Clear the cached domains (e.g. after adding a new domain)."""
        cls._domain_tenant_cache = None
        cls._cache_timestamp = 0.0
