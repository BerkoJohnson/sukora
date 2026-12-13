import os
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

from .base import *

required_pg_settings = ("PGHOST", "PGDATABASE", "PGUSER", "PGPASSWORD")
missing_pg_settings = [
    name for name in required_pg_settings if not os.getenv(name, "").strip()
]
if missing_pg_settings:
    raise ImproperlyConfigured(
        "Production requires these PostgreSQL environment variables: "
        + ", ".join(missing_pg_settings)
    )

ssl_mode = os.getenv("PGSSLMODE", "").strip().lower()
if ssl_mode and ssl_mode not in {
    "disable",
    "allow",
    "prefer",
    "require",
    "verify-ca",
    "verify-full",
}:
    raise ImproperlyConfigured(
        "PGSSLMODE must be one of: disable, allow, prefer, require, "
        "verify-ca, verify-full."
    )

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "").strip()
if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5:
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be at least 50 characters and contain at least "
        "five unique characters."
    )

if STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS <= 0:
    raise ImproperlyConfigured(
        "Production requires STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS to be a positive "
        "number of days."
    )

DEBUG = False

cache_backend = CACHES["default"]["BACKEND"].lower()
if "locmem" in cache_backend:
    raise ImproperlyConfigured(
        "Production requires a shared CACHE_BACKEND for rate limiting; "
        "LocMemCache is process-local."
    )
if (
    not os.getenv("CACHE_BACKEND", "").strip()
    or not os.getenv("CACHE_LOCATION", "").strip()
):
    raise ImproperlyConfigured(
        "Production requires explicit CACHE_BACKEND and CACHE_LOCATION settings."
    )

ALLOWED_HOSTS = [
    host.strip() for host in os.getenv("ALLOWED_HOSTS", "").split(",") if host.strip()
]
if not ALLOWED_HOSTS and not TENANCY_ENABLED:
    raise ImproperlyConfigured(
        "Set ALLOWED_HOSTS to the production hostnames, separated by commas."
    )
if "*" in ALLOWED_HOSTS and not TENANCY_ENABLED:
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS must list explicit production hostnames; '*' is not allowed."
    )
if TENANCY_ENABLED:
    # Tenant hostnames are dynamic and cannot be enumerated ahead of time.
    # VerifiedDomainRoutingMiddleware validates every request's host against
    # the Domain table, so '*' is safe here and ALLOWED_HOSTS is intentionally
    # ignored in tenancy mode.
    ALLOWED_HOSTS = ["*"]

# Static origins from the environment. Dynamic tenant domains are handled
# by tenancy.middleware.DynamicCsrfMiddleware when TENANCY_ENABLED is True.
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# --- SECURITY HARDENING ---
MIDDLEWARE.insert(
    1,
    "schoolsystem.security.ContentSecurityPolicyReportOnlyMiddleware",
)
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

email_backend = os.getenv("EMAIL_BACKEND", "").strip()
if (
    not email_backend
    or email_backend == "django.core.mail.backends.console.EmailBackend"
):
    raise ImproperlyConfigured(
        "Production requires a real EMAIL_BACKEND; the console backend is only "
        "safe for local or staging testing and must not be left active."
    )
if not ADMINS:
    raise ImproperlyConfigured(
        "Production requires DJANGO_ADMINS so request errors have an alert recipient."
    )
if not os.getenv("SERVER_EMAIL", "").strip():
    raise ImproperlyConfigured(
        "Production requires an explicit SERVER_EMAIL address."
    )

CSP_ENFORCE = os.getenv("CSP_ENFORCE", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}
CSP_REPORT_ONLY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'nonce-{nonce}'; "
    "style-src 'self' 'nonce-{nonce}'; "
    "img-src 'self' data: https:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'self'; "
    "form-action 'self'"
)
csp_report_uri = os.getenv("CSP_REPORT_URI", "").strip()
if csp_report_uri:
    parsed_report_uri = urlsplit(csp_report_uri)
    relative_report_uri = (
        csp_report_uri.startswith("/")
        and not csp_report_uri.startswith("//")
        and not parsed_report_uri.scheme
        and not parsed_report_uri.netloc
        and "\\" not in csp_report_uri
    )
    absolute_report_uri = (
        parsed_report_uri.scheme == "https"
        and bool(parsed_report_uri.hostname)
        and parsed_report_uri.username is None
        and parsed_report_uri.password is None
    )
    if any(character.isspace() for character in csp_report_uri) or not (
        relative_report_uri or absolute_report_uri
    ):
        raise ImproperlyConfigured(
            "CSP_REPORT_URI must be a safe relative or HTTPS URL."
        )
    CSP_REPORT_ONLY_POLICY += f"; report-uri {csp_report_uri}"


def _environment_flag(name, default="false"):
    value = os.getenv(name, "").strip().lower() or str(default).strip().lower()
    if value not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ImproperlyConfigured(f"{name} must be a boolean value.")
    return value in {"1", "true", "yes", "on"}


try:
    # Default to one year of HSTS so production is not silently downgradeable.
    # Subdomain/preload directives stay opt-in (see the guards below).
    SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 31536000)
except ValueError as error:
    raise ImproperlyConfigured(
        "SECURE_HSTS_SECONDS must be a non-negative integer."
    ) from error
if SECURE_HSTS_SECONDS < 0:
    raise ImproperlyConfigured("SECURE_HSTS_SECONDS must be a non-negative integer.")
SECURE_HSTS_INCLUDE_SUBDOMAINS = _environment_flag("SECURE_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = _environment_flag("SECURE_HSTS_PRELOAD")
if SECURE_HSTS_INCLUDE_SUBDOMAINS or SECURE_HSTS_PRELOAD:
    if SECURE_HSTS_SECONDS == 0:
        raise ImproperlyConfigured(
            "Enable HSTS before enabling subdomain or preload directives."
        )
if SECURE_HSTS_PRELOAD and (
    SECURE_HSTS_SECONDS < 31536000 or not SECURE_HSTS_INCLUDE_SUBDOMAINS
):
    raise ImproperlyConfigured(
        "HSTS preload requires at least one year of HSTS and "
        "SECURE_HSTS_INCLUDE_SUBDOMAINS=true."
    )

SECURE_CONTENT_TYPE_NOSNIFF = True
TAXABLE = _environment_flag("TAXABLE", default="false")
