import json
import os
from email.utils import parseaddr
from pathlib import Path
from celery.schedules import crontab
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

ENV_PATH = BASE_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH)


def env_int(name, default):
    """Read an integer setting, falling back to *default* when unset or blank.

    Hosting dashboards and blueprints frequently create a variable but leave it
    empty. Treating blank as "unset" keeps an image/container build (for example
    ``collectstatic``) from failing on a knob that only matters at runtime.
    """
    raw = os.getenv(name, "")
    value = raw.strip()
    if not value:
        value = str(default)
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer, got {raw!r}.") from error


def env_float(name, default):
    """Read a float setting, falling back to *default* when unset or blank."""
    raw = os.getenv(name, "")
    value = raw.strip()
    if not value:
        value = str(default)
    try:
        return float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a number, got {raw!r}.") from error


def env_bool(name, default=False):
    """Read a boolean setting, falling back to *default* when unset or blank."""
    raw = os.getenv(name, "")
    value = raw.strip().lower()
    if not value:
        return bool(default)
    return value in {"1", "true", "yes", "on"}


TENANCY_ENABLED = os.getenv("TENANCY_ENABLED", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
PLATFORM_ADMIN_DOMAIN = os.getenv("PLATFORM_ADMIN_DOMAIN", "").strip() or None

DB_NAME = os.getenv("PGDATABASE", "").strip() or "schoolsystem_db"
DB_USER = os.getenv("PGUSER", "").strip() or "postgres"
DB_PASSWORD = os.getenv("PGPASSWORD", "") or "postgres"
DB_HOST = os.getenv("PGHOST", "").strip() or "localhost"
DB_PORT = os.getenv("PGPORT", "").strip() or "5432"
DB_SSLMODE = os.getenv("PGSSLMODE", "").strip()
if not DB_SSLMODE:
    # libpq reads PGSSLMODE from the environment itself and rejects a blank
    # value, so a "PGSSLMODE=" line in .env must behave as if it were absent.
    os.environ.pop("PGSSLMODE", None)

# Application definition

TENANT_APPS = [
    "core.admin_apps.InstitutionalAdminConfig",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_htmx",
    "core",
    "finance",
    "pta",
]
PUBLIC_APPS = [
    # Operator authentication is public-schema scoped; the marketing host drops
    # session cookies and remains stateless.
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django_pgschemas",
    "django_celery_beat",
    "tenancy",
    "platform_console",
    # The public marketing website for Eden Creative Systems. It lives in the
    # public schema so its enquiry table can never be read from, or written to,
    # a school's tenant schema.
    "website",
]

TENANTS = {
    "public": {
        "APPS": PUBLIC_APPS,
        # NOTE: django-pgschemas forbids a 'URLCONF' key on the public schema
        # (see django_pgschemas.checks.ensure_public_schema). The public
        # website's URLconf is therefore declared as PUBLIC_WEBSITE_URLCONF
        # below and applied by VerifiedDomainRoutingMiddleware.
    },
    "default": {
        "TENANT_MODEL": "tenancy.Tenant",
        "DOMAIN_MODEL": "tenancy.Domain",
        "APPS": TENANT_APPS,
        "URLCONF": "schoolsystem.urls",
    },
}

if TENANCY_ENABLED:
    INSTALLED_APPS = list(dict.fromkeys(PUBLIC_APPS + TENANT_APPS))
else:
    INSTALLED_APPS = [
        "core.admin_apps.InstitutionalAdminConfig",
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "django.contrib.sessions",
        "django.contrib.messages",
        "django.contrib.staticfiles",
        "django_htmx",
        "django_celery_beat",
        "platform_console",
        "core",
        "finance",
        "pta",
        "tenancy",
        "website",
    ]

MIDDLEWARE = [
    *(
        ["tenancy.middleware.VerifiedDomainRoutingMiddleware"]
        if TENANCY_ENABLED
        else []
    ),
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    (
        "tenancy.middleware.DynamicCsrfMiddleware"
        if TENANCY_ENABLED
        else "django.middleware.csrf.CsrfViewMiddleware"
    ),
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "pta.middleware.PtaAccountMiddleware",
    "core.middleware.ActiveWorkspaceMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
]

# Silence security.W003 when DynamicCsrfMiddleware replaces CsrfViewMiddleware.
SILENCED_SYSTEM_CHECKS = ["security.W003"] if TENANCY_ENABLED else []

ROOT_URLCONF = "schoolsystem.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.header_context",
                "website.context_processors.public_site",
                "platform_console.context_processors.platform_navigation",
            ],
        },
    },
]

WSGI_APPLICATION = "schoolsystem.wsgi.application"


# Avoid running `SET search_path = ...` before every single SQL query when the
# connection is already on the active tenant schema (cuts DB round-trips by 50%).
# Safe for direct PostgreSQL (local VPS Postgres or Neon direct endpoint).
# Set PGSCHEMAS_LIMIT_SET_CALLS=False only if using transaction-mode PgBouncer.
PGSCHEMAS_LIMIT_SET_CALLS = env_bool("PGSCHEMAS_LIMIT_SET_CALLS", True)

DATABASES = {
    "default": {
        "ENGINE": (
            "django_pgschemas.postgresql"
            if TENANCY_ENABLED
            else "django.db.backends.postgresql"
        ),
        "NAME": DB_NAME,
        "USER": DB_USER,
        "PASSWORD": DB_PASSWORD,
        "HOST": DB_HOST,
        "PORT": DB_PORT,
        "CONN_MAX_AGE": env_int("DATABASE_CONN_MAX_AGE", 600),
        # Skip per-request `SELECT 1` health checks on local/direct Postgres by
        # default; set True only when an idle proxy drops connections silently.
        "CONN_HEALTH_CHECKS": env_bool("DATABASE_CONN_HEALTH_CHECKS", False),
        "OPTIONS": {
            "options": os.getenv(
                "DATABASE_CONNECTION_OPTIONS", "-c statement_timeout=30000ms"
            ).strip(),
            **({"sslmode": DB_SSLMODE} if DB_SSLMODE else {}),
        },
    }
}

if TENANCY_ENABLED:
    DATABASE_ROUTERS = ["django_pgschemas.routers.TenantAppsRouter"]


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {
            "min_length": 8,
        },
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

AUTHENTICATION_BACKENDS = [
    "core.auth_backends.PrefetchStaffAuthBackend",
]

# -----------------------------------------------------------------------------
# SESSION & SECURITY TIMEOUTS (Added for Security Audit)
# -----------------------------------------------------------------------------
SESSION_COOKIE_AGE = 1800  # 30 minutes in seconds
SESSION_SAVE_EVERY_REQUEST = True  # Refresh the 30-min window on every user action
SESSION_EXPIRE_AT_BROWSER_CLOSE = True  # Force re-login if browser is closed


# -----------------------------------------------------------------------------
# CACHE & RATE LIMITING
# -----------------------------------------------------------------------------
# The cache backs the built-in rate limits below. LocMemCache is per-process,
# so a multi-worker deployment should point CACHE_BACKEND at a shared backend
# (e.g. django.core.cache.backends.redis.RedisCache with CACHE_LOCATION set to
# the Redis URL) for accurate, cluster-wide throttling.
_cache_backend = (
    os.getenv("CACHE_BACKEND", "").strip()
    or "django.core.cache.backends.locmem.LocMemCache"
)
_cache_options = (
    {
        "db": env_int("CACHE_REDIS_DB", 1),
        "socket_connect_timeout": env_float("CACHE_REDIS_CONNECT_TIMEOUT", 2.0),
        "socket_timeout": env_float("CACHE_REDIS_SOCKET_TIMEOUT", 2.0),
        "retry_on_timeout": True,
    }
    if "redis" in _cache_backend.lower()
    else {}
)
CACHES = {
    "default": {
        "BACKEND": _cache_backend,
        "LOCATION": os.getenv("CACHE_LOCATION", "").strip() or "schoolsystem-cache",
        "KEY_FUNCTION": "schoolsystem.cache.make_tenant_cache_key",
        "OPTIONS": _cache_options,
    }
}

# Automatically keep sessions in Redis (zero DB writes per request) when a
# Redis cache backend is active, while retaining database sessions otherwise.
_default_session_engine = (
    "django.contrib.sessions.backends.cache"
    if "redis" in CACHES["default"]["BACKEND"].lower()
    else "django.contrib.sessions.backends.db"
)
SESSION_ENGINE = os.getenv("SESSION_ENGINE", "").strip() or _default_session_engine

# Login throttling within the window (seconds): max attempts for one username
# from one connection, and for everyone on that connection together. Correct
# logins count, and a school often shares one connection.
LOGIN_RATE_LIMIT = env_int("LOGIN_RATE_LIMIT", 10)
LOGIN_IP_RATE_LIMIT = env_int("LOGIN_IP_RATE_LIMIT", 200)
LOGIN_RATE_WINDOW = env_int("LOGIN_RATE_WINDOW", 300)

# Public "report a concern" throttling: max reports per client IP per window.
PUBLIC_REPORT_RATE_LIMIT = env_int("PUBLIC_REPORT_RATE_LIMIT", 5)
PUBLIC_REPORT_RATE_WINDOW = env_int("PUBLIC_REPORT_RATE_WINDOW", 3600)

# Number of trusted reverse-proxy hops in front of the app. Used to select the
# real client address from X-Forwarded-For when building rate-limit keys
# (Render terminates TLS and adds one hop, so the default of 1 is correct).
TRUSTED_PROXY_COUNT = max(0, env_int("TRUSTED_PROXY_COUNT", 1))

# Lifetime of a public student-ID QR token, in days.
STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS = env_int(
    "STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS", 180
)


# -----------------------------------------------------------------------------
# MOBILE API (v1)
# -----------------------------------------------------------------------------
# The API is mounted at /api/v1/ on every verified tenant host. Tokens are
# stored per tenant schema, so a credential issued by one school can never
# resolve against another school's data.
API_ENABLED = env_bool("API_ENABLED", True)
API_VERSION = "v1"

# Opaque bearer-token lifetime. Refresh rotates the token; logout revokes it.
API_TOKEN_TTL_DAYS = env_int("API_TOKEN_TTL_DAYS", 30)
API_TOKEN_MAX_PER_USER = env_int("API_TOKEN_MAX_PER_USER", 8)
# Throttle the last_used_at write so a busy client does not update the row on
# every single request.
API_TOKEN_TOUCH_INTERVAL = env_int("API_TOKEN_TOUCH_INTERVAL", 300)

API_LOGIN_RATE_LIMIT = env_int("API_LOGIN_RATE_LIMIT", 10)
API_LOGIN_RATE_WINDOW = env_int("API_LOGIN_RATE_WINDOW", 300)
# Checking and using a staff invite code, for everyone on one connection.
API_INVITE_RATE_LIMIT = env_int("API_INVITE_RATE_LIMIT", 60)
API_PUBLIC_RATE_LIMIT = env_int("API_PUBLIC_RATE_LIMIT", 60)
API_PUBLIC_RATE_WINDOW = env_int("API_PUBLIC_RATE_WINDOW", 60)

API_PAGE_SIZE = env_int("API_PAGE_SIZE", 25)
API_MAX_PAGE_SIZE = env_int("API_MAX_PAGE_SIZE", 100)

# Staff onboarding invites.
API_INVITE_TTL_DAYS = env_int("API_INVITE_TTL_DAYS", 7)

# Idempotency-Key replay window for state-transition endpoints.
API_IDEMPOTENCY_TTL = env_int("API_IDEMPOTENCY_TTL", 86400)

# Mobile clients below this version receive 426 Upgrade Required.
API_MIN_APP_VERSION = os.getenv("API_MIN_APP_VERSION", "").strip()

# Upload limits for student photos and roster imports.
API_MAX_UPLOAD_BYTES = env_int("API_MAX_UPLOAD_BYTES", 10 * 1024 * 1024)

# Default page size for the public onboarding directory. The old LIMIT
# environment variable remains a fallback for existing deployments.
API_SCHOOL_DIRECTORY_LIMIT = env_int("API_SCHOOL_DIRECTORY_LIMIT", 25)
API_SCHOOL_DIRECTORY_PAGE_SIZE = env_int(
    "API_SCHOOL_DIRECTORY_PAGE_SIZE", API_SCHOOL_DIRECTORY_LIMIT
)


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [
    BASE_DIR / "static",
]

MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", str(BASE_DIR / "media"))).resolve()
PRIVATE_STUDENT_PHOTO_ROOT = BASE_DIR / ".private" / "student_photos"
MEDIA_STORAGE_BACKEND = os.getenv("MEDIA_STORAGE_BACKEND", "filesystem").strip().lower()
if MEDIA_STORAGE_BACKEND not in {"filesystem", "neon_s3"}:
    raise ValueError("MEDIA_STORAGE_BACKEND must be either 'filesystem' or 'neon_s3'")


# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration

# Django 6 still selects the mail transport with EMAIL_BACKEND; there is no
# MAILERS setting, so a console backend configured under that name was silently
# ignored and mail fell back to SMTP to localhost. Default to the console
# backend (safe for staging, never sends real mail) and allow an override.
EMAIL_BACKEND = (
    os.getenv("EMAIL_BACKEND", "").strip()
    or "django.core.mail.backends.console.EmailBackend"
)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "").strip() or "no-reply@localhost"

# Standard Django SMTP transport settings. Django does not read these from the
# environment on its own, so they are mapped here: without this an SMTP
# EMAIL_BACKEND would silently fall back to localhost:25. They are ignored by
# the console and locmem backends, so leaving them blank is harmless.
EMAIL_HOST = os.getenv("EMAIL_HOST", "").strip() or "localhost"
EMAIL_PORT = env_int("EMAIL_PORT", 25)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "").strip()
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
# TLS and SSL are mutually exclusive: setting both makes Django refuse to start.
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
# Bound the SMTP conversation so an unreachable mail host cannot hold a web
# request open indefinitely (Django's default is to wait forever).
EMAIL_TIMEOUT = env_int("EMAIL_TIMEOUT", 10)
SERVER_EMAIL = os.getenv("SERVER_EMAIL", "").strip() or DEFAULT_FROM_EMAIL
PASSWORD_RESET_TIMEOUT = env_int("PASSWORD_RESET_TIMEOUT", 86400)  # 24 hours

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
# Fall back to unhashed asset URLs when an entry is missing from staticfiles.json
# rather than throwing ValueError and taking down production during deployments.
WHITENOISE_MANIFEST_STRICT = False


def _install_resilient_manifest_fallback():
    """Ensure missing manifest entries fall back to unhashed paths when strict=False.

    Django's ``ManifestFilesMixin.stored_name`` otherwise calls ``hashed_name``
    at template render time whenever a file is absent from ``staticfiles.json``,
    emitting a fingerprinted URL (e.g. ``modal_controller.<hash>.js``) that does
    not exist on disk in ``STATIC_ROOT`` and causes an HTTP 404 in Nginx/WhiteNoise.
    """
    from urllib.parse import unquote, urlsplit, urlunsplit
    from whitenoise.storage import CompressedManifestStaticFilesStorage

    if getattr(
        CompressedManifestStaticFilesStorage,
        "_resilient_stored_name_installed",
        False,
    ):
        return

    def stored_name(self, name):
        parsed_name = urlsplit(unquote(name))
        clean_name = parsed_name.path.strip()
        hash_key = self.hash_key(clean_name)
        cache_name = self.hashed_files.get(hash_key)
        if cache_name is None or (
            not self.manifest_strict and not self.exists(cache_name)
        ):
            if self.manifest_strict:
                raise ValueError(
                    "Missing staticfiles manifest entry for '%s'" % clean_name
                )
            try:
                candidate = self.clean_name(self.hashed_name(name))
            except ValueError:
                candidate = None
            if candidate and self.exists(candidate):
                cache_name = candidate
            else:
                cache_name = self.clean_name(clean_name)
        unparsed_name = list(parsed_name)
        unparsed_name[2] = cache_name
        if "?#" in name and not unparsed_name[3]:
            unparsed_name[2] += "?"
        return urlunsplit(unparsed_name)

    CompressedManifestStaticFilesStorage.stored_name = stored_name
    CompressedManifestStaticFilesStorage._resilient_stored_name_installed = True


_install_resilient_manifest_fallback()

if MEDIA_STORAGE_BACKEND == "neon_s3":
    neon_storage_environment = {
        "NEON_STORAGE_BUCKET": os.getenv("NEON_STORAGE_BUCKET", "").strip(),
        "AWS_ENDPOINT_URL_S3": os.getenv("AWS_ENDPOINT_URL_S3", "").strip(),
        "AWS_REGION": os.getenv("AWS_REGION", "").strip(),
        "AWS_ACCESS_KEY_ID": os.getenv("AWS_ACCESS_KEY_ID", "").strip(),
        "AWS_SECRET_ACCESS_KEY": os.getenv("AWS_SECRET_ACCESS_KEY", "").strip(),
    }
    missing_storage_settings = [
        name for name, value in neon_storage_environment.items() if not value
    ]
    if missing_storage_settings:
        raise ValueError(
            "MEDIA_STORAGE_BACKEND='neon_s3' requires: "
            + ", ".join(missing_storage_settings)
        )

    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": neon_storage_environment["NEON_STORAGE_BUCKET"],
            "endpoint_url": neon_storage_environment["AWS_ENDPOINT_URL_S3"],
            "region_name": neon_storage_environment["AWS_REGION"],
            "access_key": neon_storage_environment["AWS_ACCESS_KEY_ID"],
            "secret_key": neon_storage_environment["AWS_SECRET_ACCESS_KEY"],
            "addressing_style": "path",
            "signature_version": "s3v4",
            "querystring_auth": True,
        },
    }

BACKUP_OFFSITE_BUCKET = os.getenv("BACKUP_OFFSITE_BUCKET", "").strip()
BACKUP_KMS_KEY_ID = os.getenv("BACKUP_KMS_KEY_ID", "").strip()
BACKUP_S3_ENDPOINT_URL = os.getenv(
    "BACKUP_S3_ENDPOINT_URL",
    os.getenv("AWS_ENDPOINT_URL_S3", ""),
).strip()
BACKUP_S3_REGION = os.getenv(
    "BACKUP_S3_REGION",
    os.getenv("AWS_REGION", ""),
).strip()
BACKUP_S3_ACCESS_KEY_ID = os.getenv("BACKUP_S3_ACCESS_KEY_ID", "").strip()
BACKUP_S3_SECRET_ACCESS_KEY = os.getenv("BACKUP_S3_SECRET_ACCESS_KEY", "").strip()


DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Authentication Redirects
LOGIN_URL = "core:login"
LOGIN_REDIRECT_URL = "core:dashboard"
LOGOUT_REDIRECT_URL = "core:login"


# SMS Configuration (SMSOnlineGH)
SMS_ONLINE_GH_API_KEY = os.getenv("SMS_ONLINE_GH_API_KEY", "")
SMS_WEBHOOK_SECRET = os.getenv("SMS_WEBHOOK_SECRET", "").strip()
# Whitespace around a sender ID is rejected by the gateway, and it is easy to
# introduce by accident in a dashboard or .env file, so it is trimmed here.
SMS_SENDER_ID = os.getenv("SMS_SENDER_ID", "ATSEC").strip() or "ATSEC"
SMS_ENABLED = os.getenv("SMS_ENABLED", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "").strip()
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
WHATSAPP_GRAPH_API_VERSION = os.getenv("WHATSAPP_GRAPH_API_VERSION", "").strip()
WHATSAPP_TENANT_SCHEMA = os.getenv("WHATSAPP_TENANT_SCHEMA", "").strip()
_whatsapp_tenant_map_raw = os.getenv(
    "WHATSAPP_PHONE_NUMBER_TENANT_MAP",
    "",
).strip()
if _whatsapp_tenant_map_raw:
    try:
        _whatsapp_tenant_map = json.loads(_whatsapp_tenant_map_raw)
    except json.JSONDecodeError as exc:
        raise ImproperlyConfigured(
            "WHATSAPP_PHONE_NUMBER_TENANT_MAP must be a JSON object."
        ) from exc
    if not isinstance(_whatsapp_tenant_map, dict):
        raise ImproperlyConfigured(
            "WHATSAPP_PHONE_NUMBER_TENANT_MAP must be a JSON object."
        )
    WHATSAPP_PHONE_NUMBER_TENANT_MAP = {
        str(phone_number_id).strip(): str(schema_name).strip()
        for phone_number_id, schema_name in _whatsapp_tenant_map.items()
        if str(phone_number_id).strip() and str(schema_name).strip()
    }
else:
    WHATSAPP_PHONE_NUMBER_TENANT_MAP = {}
WHATSAPP_EXEAT_TEMPLATE = os.getenv(
    "WHATSAPP_EXEAT_TEMPLATE", "school_exeat_update"
).strip()
WHATSAPP_EXEAT_CONSENT_TEMPLATE = os.getenv(
    "WHATSAPP_EXEAT_CONSENT_TEMPLATE", "school_exeat_consent"
).strip()
WHATSAPP_NOTICE_TEMPLATE = os.getenv(
    "WHATSAPP_NOTICE_TEMPLATE", "school_notice"
).strip()
WHATSAPP_TEMPLATE_LANGUAGE = os.getenv(
    "WHATSAPP_TEMPLATE_LANGUAGE", "en_US"
).strip()
SMS_TIME_ZONE = os.getenv("SMS_TIME_ZONE", TIME_ZONE)
EXEAT_TIME_ZONE = os.getenv("EXEAT_TIME_ZONE", SMS_TIME_ZONE).strip() or SMS_TIME_ZONE
EXEAT_ALLOWED_START_HOUR = env_int("EXEAT_ALLOWED_START_HOUR", 5)
EXEAT_ALLOWED_END_HOUR = env_int("EXEAT_ALLOWED_END_HOUR", 18)
if not 0 <= EXEAT_ALLOWED_START_HOUR < EXEAT_ALLOWED_END_HOUR <= 24:
    raise ValueError(
        "EXEAT_ALLOWED_START_HOUR and EXEAT_ALLOWED_END_HOUR must define "
        "a non-empty window within 00:00-24:00."
    )
GATE_DEPARTURE_GRACE_MINUTES = env_int("GATE_DEPARTURE_GRACE_MINUTES", 30)
if not 0 <= GATE_DEPARTURE_GRACE_MINUTES <= 1440:
    raise ValueError(
        "GATE_DEPARTURE_GRACE_MINUTES must be between 0 and 1440 minutes."
    )
SMS_HTTP_TIMEOUT = env_float("SMS_HTTP_TIMEOUT", 10)
SMS_MAX_ATTEMPTS = env_int("SMS_MAX_ATTEMPTS", 5)
SMS_STALE_DELIVERY_HOURS = env_int("SMS_STALE_DELIVERY_HOURS", 24)

# How long an exeat decision link stays usable. A link never outlives the
# scheduled departure, so a pass leaving in an hour is not open for two days.
GUARDIAN_DECISION_TTL_HOURS = env_int("GUARDIAN_DECISION_TTL_HOURS", 48)
# Attempts per device inside the window. The token is the credential here, so
# the limit exists to slow guessing rather than to stop a determined guardian.
GUARDIAN_DECISION_RATE_LIMIT = env_int("GUARDIAN_DECISION_RATE_LIMIT", 10)
GUARDIAN_DECISION_RATE_WINDOW = env_int("GUARDIAN_DECISION_RATE_WINDOW", 600)

# Celery / Redis
#
# BACKGROUND_JOBS_ENABLED is an explicit deployment switch. The Render staging
# blueprint ships without a Celery worker or Beat and sets this to False, so the
# app does not silently imply that queued SMS or scheduled tasks are running.
# A deployment that wants background work must run both processes and set this
# to True.
BACKGROUND_JOBS_ENABLED = os.getenv(
    "BACKGROUND_JOBS_ENABLED", "false"
).strip().lower() in {"1", "true", "yes", "on"}
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_TASK_EAGER_PROPAGATES = env_bool(
    "CELERY_TASK_EAGER_PROPAGATES",
    CELERY_TASK_ALWAYS_EAGER,
)
# When running in single-VPS eager+cron mode (BACKGROUND_JOBS_ENABLED=False,
# CELERY_TASK_ALWAYS_EAGER=True), setting this to True leaves newly created
# SMSDelivery rows QUEUED for the periodic cron dispatcher instead of making
# synchronous outbound SMSOnlineGH HTTP calls inside web request workers.
SMS_DEFER_DISPATCH_IN_EAGER_MODE = env_bool(
    "SMS_DEFER_DISPATCH_IN_EAGER_MODE", False
)

CELERY_BROKER_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
CELERY_BEAT_SCHEDULER = (
    "django_celery_beat.schedulers:DatabaseScheduler"
    if BACKGROUND_JOBS_ENABLED
    else "schoolsystem.beat.DisabledScheduler"
)
CELERY_TIMEZONE = SMS_TIME_ZONE
CELERY_ENABLE_UTC = True
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_RESULT_SERIALIZER = "json"
CELERY_TASK_IGNORE_RESULT = True
CELERY_BROKER_CONNECTION_TIMEOUT = 2
PERIODIC_TASK_SCHEDULE = {
    "platform-jobs": {
        "task": "core.tasks.process_platform_jobs",
        "schedule": 60.0,
    },
    "reconcile-subscription-lifecycle": {
        "task": "core.tasks.reconcile_subscription_lifecycle",
        "schedule": 60 * 60.0,
    },
    "dispatch-queued-sms-deliveries": {
        "task": "core.tasks.dispatch_queued_sms_deliveries",
        "schedule": 60.0,
    },
    "dispatch-queued-whatsapp-deliveries": {
        "task": "core.tasks.dispatch_queued_whatsapp_deliveries",
        "schedule": 60.0,
    },
    "check-sms-quota-low": {
        "task": "core.tasks.check_sms_quota_low",
        "schedule": 60 * 60.0,
    },
    "check-overdue-exeats-for-sms": {
        "task": "core.tasks.enqueue_overdue_exeat_reminders",
        "schedule": 15 * 60.0,
    },
    "expire-unfinished-roll-calls": {
        "task": "core.tasks.expire_unfinished_roll_calls",
        "schedule": 60.0,
    },
    "cleanup-expired-student-id-exports": {
        "task": "core.tasks.cleanup_expired_student_id_exports",
        "schedule": 24 * 60 * 60.0,
    },
    "send-scheduled-report-emails": {
        "task": "core.tasks.send_scheduled_report_emails",
        "schedule": 15 * 60.0,
    },
    "phase-out-shs3-students-after-academic-year": {
        "task": "core.tasks.phase_out_shs3_students",
        "schedule": 24 * 60 * 60.0,
    },
    "send-daily-boarding-digest": {
        "task": "core.tasks.send_daily_boarding_digest",
        "schedule": crontab(hour=5, minute=30),
    },
    "backup-active-tenants": {
        "task": "core.tasks.backup_active_tenants",
        "schedule": crontab(hour=2, minute=0),
    },
}
# The database scheduler would otherwise load periodic rows left in
# django_celery_beat. The explicit switch means "do not schedule anything".
CELERY_BEAT_SCHEDULE = PERIODIC_TASK_SCHEDULE if BACKGROUND_JOBS_ENABLED else {}

ADMINS = tuple(
    (name or email, email)
    for name, email in (
        parseaddr(entry.strip())
        for entry in os.getenv("DJANGO_ADMINS", "").split(",")
    )
    if email
)
EMAIL_ADMINS_ON_DEBUG = os.getenv("EMAIL_ADMINS_ON_DEBUG", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
mail_admins_filters = [] if EMAIL_ADMINS_ON_DEBUG else ["require_debug_false"]

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
        },
    },
    "filters": {
        "require_debug_false": {
            "()": "django.utils.log.RequireDebugFalse",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
            "level": LOG_LEVEL,
        },
        "mail_admins": {
            "class": "django.utils.log.AdminEmailHandler",
            "filters": mail_admins_filters,
            "include_html": True,
            "level": "ERROR",
        },
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": True,
        },
        "django.request": {
            "handlers": ["console", "mail_admins"],
            "level": "ERROR",
            "propagate": False,
        },
        "core": {
            "handlers": ["console", "mail_admins"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "tenancy": {
            "handlers": ["console", "mail_admins"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
    },
}

# -----------------------------------------------------------------------------
# PUBLIC MARKETING WEBSITE (Eden Creative Systems / Edensys)
# -----------------------------------------------------------------------------
# The public website is served from the PostgreSQL "public" schema via a
# dedicated host, and from its own URLconf (schoolsystem.urls_public). Nothing
# in this block affects tenant routing or the authenticated school application.

# Hosts that serve the public marketing website. Comma-separated hostnames
# only — no scheme and no port (a request's port is stripped before
# comparison). Leave empty to disable the bypass entirely.
#
# List the main domain here. A school's hostname must never be listed: the
# marketing site would then shadow that school's own site, and the public site
# must not publish school addresses in any case.
# Production: "ecreativesys.com" (add "www.ecreativesys.com" only if that
# hostname is also configured in DNS; canonical links still name the main
# domain, so crawlers are not split between the two).
# Local tenancy development: "localhost,127.0.0.1"
PUBLIC_WEBSITE_DOMAIN = os.getenv("PUBLIC_WEBSITE_DOMAIN", "").strip()

# Master switch. When False the middleware behaves exactly as before and the
# public host falls through to the normal (fail-closed) tenant resolution.
PUBLIC_WEBSITE_ENABLED = os.getenv(
    "PUBLIC_WEBSITE_ENABLED", "true"
).strip().lower() in {"1", "true", "yes", "on"}

# URLconf used to serve the public website. Kept as a setting rather than a
# TENANTS['public']['URLCONF'] key because django-pgschemas rejects the latter.
PUBLIC_WEBSITE_URLCONF = os.getenv(
    "PUBLIC_WEBSITE_URLCONF", "schoolsystem.urls_public"
).strip()

# Platform Console is selected only by VerifiedDomainRoutingMiddleware for
# PLATFORM_ADMIN_DOMAIN. It remains separate from the public marketing URLconf.
PLATFORM_CONSOLE_URLCONF = os.getenv(
    "PLATFORM_CONSOLE_URLCONF", "schoolsystem.urls_platform"
).strip()

# Canonical origin used for absolute URLs, the sitemap, and Open Graph tags.
# Empty falls back to https://<EDEN_SYS_DOMAIN>, and only then to the host of
# the incoming request (local development and the /site/ preview). Never
# hardcode a production hostname in a template.
SITE_URL = os.getenv("SITE_URL", "").strip().rstrip("/")

# --- Business contact details ------------------------------------------------
# Blank values fall back to the confirmed Eden Creative Systems details below.
EDEN_SYS_COMPANY = os.getenv("EDEN_SYS_COMPANY", "Eden Creative Systems").strip()
EDEN_SYS_SHORT_NAME = os.getenv("EDEN_SYS_SHORT_NAME", "Edensys").strip()
EDEN_SYS_PRODUCT_NAME = os.getenv("EDEN_SYS_PRODUCT_NAME", "SUKORA").strip()
EDEN_SYS_PHONE = os.getenv("EDEN_SYS_PHONE", "+233 24 816 0391").strip()
EDEN_SYS_EMAIL = os.getenv("EDEN_SYS_EMAIL", "berkojohnson@gmail.com").strip()
EDEN_SYS_DOMAIN = os.getenv("EDEN_SYS_DOMAIN", "ecreativesys.com").strip()
EDEN_SYS_ATTRIBUTION = os.getenv(
    "EDEN_SYS_ATTRIBUTION",
    "Developed by Eden Creative Systems (Edensys)",
).strip()

# Where the "Login" call to action points. Each school is served from its own
# hostname, so there is no shared login URL, and the marketing site must never
# link to a school's hostname. The value is published only when it is on the
# site's own domain (SITE_URL / EDEN_SYS_DOMAIN); anything else is dropped and
# reported by the website.W001 check. Empty hides the link.
EDEN_PORTAL_LOGIN_URL = os.getenv("EDEN_PORTAL_LOGIN_URL", "").strip()

# --- Published pricing ------------------------------------------------------
# Pricing stays unpublished until the commercial terms are explicitly approved.
# While False the pricing page shows "Contact us for pricing" and no figures are
# rendered anywhere on the site.
PRICING_PUBLIC_ENABLED = os.getenv(
    "PRICING_PUBLIC_ENABLED", "false"
).strip().lower() in {"1", "true", "yes", "on"}

# --- Tax configuration -------------------------------------------------------
# Mandatory initial production default: TAXABLE = False. Tax calculation
# remains strictly inactive until both settings.TAXABLE and the platform
# TaxConfiguration toggle are explicitly authorized after GRA confirmation.
TAXABLE = os.getenv("TAXABLE", "false").strip().lower() in {"1", "true", "yes", "on"}
SMS_DEFAULT_MARKUP_PERCENT = os.getenv("SMS_DEFAULT_MARKUP_PERCENT", "30.00").strip()
WHATSAPP_DEFAULT_MARKUP_PERCENT = os.getenv(
    "WHATSAPP_DEFAULT_MARKUP_PERCENT", "30.00"
).strip()

# --- Demonstration enquiries -------------------------------------------------
# Recipients notified when a demonstration request is submitted. Falls back to
# DEFAULT_FROM_EMAIL when empty. Email delivery failures never block storage.
env_notify = os.getenv("DEMO_REQUEST_NOTIFY_EMAILS", "")
DEMO_REQUEST_NOTIFY_EMAILS = [
    address.strip() for address in env_notify.split(",") if address.strip()
]

# SMS alert for new demonstration requests. This is a platform alert to the
# business, not a message to a school, so it deliberately does NOT use the
# per-school SMS pipeline (SMSConfiguration, SMSDelivery, the monthly quota or
# the Celery worker): demonstration enquiries live in the public schema, which
# has no school tenant. It shares the SMSOnlineGH credentials above but is
# independent of SMS_ENABLED, so it can be switched on without enabling
# messaging to guardians. An empty list disables the alert.
env_demo_sms = os.getenv("DEMO_REQUEST_SMS_TO", "")
DEMO_REQUEST_SMS_TO = [
    number.strip() for number in env_demo_sms.split(",") if number.strip()
]
# Sender ID for the alert. Defaults to the already-registered school sender
# rather than inventing one, because unreviewed sender IDs are rejected by the
# gateway. Override only with a sender ID approved on your SMSOnlineGH account.
DEMO_REQUEST_SMS_SENDER = (
    os.getenv("DEMO_REQUEST_SMS_SENDER", "").strip() or SMS_SENDER_ID
)

# Demonstration-request throttling: max submissions per client IP per window.
DEMO_REQUEST_RATE_LIMIT = env_int("DEMO_REQUEST_RATE_LIMIT", 5)
DEMO_REQUEST_RATE_WINDOW = env_int("DEMO_REQUEST_RATE_WINDOW", 3600)
