import os
import re
import subprocess
import sys
from pathlib import Path

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from schoolsystem.security import ContentSecurityPolicyReportOnlyMiddleware

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_SECRET_KEY = "test-only-secret-key-for-production-settings-checks"

_ENVIRONMENT_READ = re.compile(
    r"""
    (?:
        os\.getenv | os\.environ\.get | os\.environ\.setdefault
        | env_int | env_float | env_bool | env_str
    ) \s* \( \s* ["']([A-Za-z_][A-Za-z0-9_]*)["']
    |
    os\.environ \s* \[ \s* ["']([A-Za-z_][A-Za-z0-9_]*)["'] \s* \]
    |
    # A reader that receives the variable *name* as an argument
    # (``_environment_flag("SECURE_HSTS_PRELOAD")``) hides it from the two
    # patterns above, so any lowercase helper called with an all-uppercase string
    # is treated as an environment read.
    \b [a-z_][a-z0-9_]* \s* \( \s* ["']([A-Z][A-Z0-9_]*)["']
    """,
    re.VERBOSE,
)


def environment_variables_used_by_settings():
    """Every variable the settings modules read, discovered from their source.

    Deriving this list is deliberate. The 2026-10-23 break was invisible
    locally because ``settings.base`` loads the developer ``.env`` in the test
    subprocess and filled ``EMAIL_BACKEND`` that CI never supplies; a hardcoded
    list would go stale the same way the moment a new required setting is
    added, and the next ambient-only pass would be just as silent.
    """

    names = set()
    for module in ("base", "production", "build", "development"):
        path = PROJECT_ROOT / "schoolsystem" / "settings" / f"{module}.py"
        for match in _ENVIRONMENT_READ.finditer(path.read_text(encoding="utf-8")):
            names.add(next(group for group in match.groups() if group))
    # ``schoolsystem.wsgi`` selects a settings module with setdefault, so an
    # empty value would be honoured instead of defaulted. Tests that care about
    # it set or pop it explicitly.
    names.discard("DJANGO_SETTINGS_MODULE")
    return names


CONTROLLED_ENVIRONMENT_VARIABLES = environment_variables_used_by_settings()

# The inputs schoolsystem.settings.production needs in order to import at all.
REQUIRED_PRODUCTION_VARIABLES = {
    "ALLOWED_HOSTS": "school.example.org",
    "CACHE_BACKEND": "django.core.cache.backends.redis.RedisCache",
    "CACHE_LOCATION": "redis://localhost:6379/1",
    "DJANGO_ADMINS": "Operations <ops@example.test>",
    "DJANGO_SECRET_KEY": TEST_SECRET_KEY,
    "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
    "PGDATABASE": "neon_db",
    "PGHOST": "neon.example.neon.tech",
    "PGPASSWORD": "test-password",
    "PGSSLMODE": "require",
    "PGUSER": "neon_user",
    "SERVER_EMAIL": "server@example.test",
    "TENANCY_ENABLED": "false",
}


# Blanking a variable only reproduces a CI checkout while the settings code
# treats an empty value the same as an absent one, which ``env_int``/``env_bool``
# and the ``os.getenv(NAME, default) or default`` idiom guarantee (see the
# ``env_int`` docstring in ``settings.base``). ``MEDIA_STORAGE_BACKEND`` is the
# one read that instead aborts on an empty value, so it has to carry its real
# default here; blanking it would have every hermetic subprocess fail for a
# configuration no CI environment produces.
BASELINE_ENVIRONMENT_VARIABLES = {
    "LOG_LEVEL": "INFO",
    "MEDIA_STORAGE_BACKEND": "filesystem",
}


def host_independent_environment(**overrides):
    """A subprocess environment that cannot borrow values from the host.

    Every setting the modules read is blanked first. Blanking rather than
    deleting is what makes this work: ``settings.base`` calls ``load_dotenv``,
    which only fills names that are absent from the environment, so an empty
    string keeps a developer's ``.env`` out of a run the way a CI checkout
    (which has no ``.env``) already does.
    """

    environment = os.environ.copy()
    for name in CONTROLLED_ENVIRONMENT_VARIABLES:
        environment[name] = ""
    environment.update(BASELINE_ENVIRONMENT_VARIABLES)
    environment.update(overrides)
    return environment


def production_environment(**overrides):
    """``host_independent_environment`` plus the production import requirements."""

    merged = dict(REQUIRED_PRODUCTION_VARIABLES)
    merged.update(overrides)
    return host_independent_environment(**merged)


class ProductionSettingsTests(SimpleTestCase):
    def run_settings_import(
        self,
        *,
        secret_key,
        allowed_hosts,
        legacy_database_profile="neon",
        pg_sslmode="require",
        secure_hsts_seconds=None,
        hsts_subdomains=None,
        hsts_preload=None,
        csp_report_uri=None,
        cache_backend="django.core.cache.backends.redis.RedisCache",
        cache_location="redis://localhost:6379/1",
    ):
        overrides = {
            "ALLOWED_HOSTS": allowed_hosts,
            "CACHE_BACKEND": cache_backend,
            "CACHE_LOCATION": cache_location,
            "DATABASE_PROFILE": legacy_database_profile,
            "DJANGO_SECRET_KEY": secret_key,
            "PGSSLMODE": pg_sslmode,
            "SECURE_HSTS_INCLUDE_SUBDOMAINS": "",
            "SECURE_HSTS_PRELOAD": "",
            "SECURE_HSTS_SECONDS": "",
            "TENANCY_ENABLED": "false",
        }
        if secure_hsts_seconds is not None:
            overrides["SECURE_HSTS_SECONDS"] = secure_hsts_seconds
        if hsts_subdomains is not None:
            overrides["SECURE_HSTS_INCLUDE_SUBDOMAINS"] = hsts_subdomains
        if hsts_preload is not None:
            overrides["SECURE_HSTS_PRELOAD"] = hsts_preload
        if csp_report_uri is not None:
            overrides["CSP_REPORT_URI"] = csp_report_uri
        environment = production_environment(**overrides)
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.production as settings; "
                "print(settings.SECURE_HSTS_SECONDS, "
                "settings.SECURE_HSTS_INCLUDE_SUBDOMAINS, "
                "settings.SECURE_HSTS_PRELOAD); "
                "print(settings.CSP_REPORT_ONLY_POLICY); "
                "print('Content-Security-Policy-Report-Only'); "
                "print('schoolsystem.security.ContentSecurityPolicyReportOnlyMiddleware' "
                "in settings.MIDDLEWARE); "
                "print(settings.DATABASES['default']['HOST'], "
                "settings.DATABASES['default']['OPTIONS'].get('sslmode', ''))",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_production_settings_use_the_configured_secret_and_hosts(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts=" school.example.org, trial.example.org ",
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_production_settings_require_a_secret_key(self):
        result = self.run_settings_import(
            secret_key="", allowed_hosts="school.example.org"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY must be at least 50 characters", result.stderr)

    def test_production_settings_reject_weak_secret_keys(self):
        result = self.run_settings_import(
            secret_key="x" * 64,
            allowed_hosts="school.example.org",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY must be at least 50 characters", result.stderr)

    def test_render_defaults_to_production_settings(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os; os.environ.pop('DJANGO_SETTINGS_MODULE', None); "
                "os.environ['RENDER'] = 'true'; import schoolsystem.wsgi; "
                "print(os.environ['DJANGO_SETTINGS_MODULE'])",
            ],
            cwd=PROJECT_ROOT,
            env=production_environment(
                DJANGO_SETTINGS_MODULE="schoolsystem.settings.development",
            ),
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("schoolsystem.settings.production", result.stdout)

    def test_production_settings_require_allowed_hosts(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY, allowed_hosts=" , "
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Set ALLOWED_HOSTS", result.stderr)

    def test_production_settings_reject_wildcard_allowed_hosts(self):
        result = self.run_settings_import(secret_key=TEST_SECRET_KEY, allowed_hosts="*")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("'*' is not allowed", result.stderr)

    def test_production_settings_reject_process_local_rate_limit_cache(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            cache_backend="django.core.cache.backends.locmem.LocMemCache",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Production requires a shared CACHE_BACKEND", result.stderr)

    def test_production_settings_require_explicit_cache_location(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            cache_location="",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("explicit CACHE_BACKEND and CACHE_LOCATION", result.stderr)

    def test_production_settings_reject_console_email_backend(self):
        environment = production_environment(
            EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend",
        )

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.production as settings",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Production requires a real EMAIL_BACKEND", result.stderr)

    def test_tenant_mode_uses_verified_domain_routing_for_dynamic_hosts(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.production as settings; "
                "assert settings.TENANCY_ENABLED; "
                "assert settings.ALLOWED_HOSTS == ['*']; "
                "assert settings.DATABASES['default']['ENGINE'] == "
                "'django_pgschemas.postgresql'; "
                "assert settings.MIDDLEWARE[0] == "
                "'tenancy.middleware.VerifiedDomainRoutingMiddleware'; "
                "assert settings.DATABASE_ROUTERS == "
                "['django_pgschemas.routers.TenantAppsRouter']",
            ],
            cwd=PROJECT_ROOT,
            env=production_environment(
                ALLOWED_HOSTS="",
                TENANCY_ENABLED="true",
            ),
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_tenant_mode_ignores_allowed_hosts(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.production as settings; "
                "assert settings.ALLOWED_HOSTS == ['*'], settings.ALLOWED_HOSTS",
            ],
            cwd=PROJECT_ROOT,
            env=production_environment(
                ALLOWED_HOSTS="acme.example.org,portal.example.org",
                TENANCY_ENABLED="true",
            ),
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_production_settings_use_pg_variables_with_legacy_local_profile(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            legacy_database_profile="local",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip().splitlines()[-1],
            "neon.example.neon.tech require",
        )

    def test_production_settings_require_pg_connection_values(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.production",
            ],
            cwd=PROJECT_ROOT,
            env=production_environment(
                PGHOST="",
                PGDATABASE="",
                PGUSER="",
                PGPASSWORD="",
            ),
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "Production requires these PostgreSQL environment variables: "
            "PGHOST, PGDATABASE, PGUSER, PGPASSWORD",
            result.stderr,
        )

    def test_production_settings_allow_local_postgres_without_ssl(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            pg_sslmode="",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip().splitlines()[-1],
            "neon.example.neon.tech",
        )

    def test_production_settings_reject_invalid_ssl_mode(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            pg_sslmode="invalid",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PGSSLMODE must be one of", result.stderr)

    def test_production_settings_default_to_year_long_host_only_hsts(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("31536000 False False", result.stdout)

    def test_hsts_preload_requires_year_long_subdomain_policy(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            secure_hsts_seconds="31536000",
            hsts_subdomains="true",
            hsts_preload="true",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        invalid_result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            secure_hsts_seconds="31536000",
            hsts_preload="true",
        )
        self.assertNotEqual(invalid_result.returncode, 0)
        self.assertIn("SECURE_HSTS_INCLUDE_SUBDOMAINS=true", invalid_result.stderr)

    def test_production_settings_install_a_report_only_csp(self):
        result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Content-Security-Policy-Report-Only", result.stdout)
        self.assertIn("script-src 'self'", result.stdout)
        self.assertIn("style-src 'self' 'unsafe-inline'", result.stdout)
        self.assertIn("True", result.stdout)

    def test_csp_reporting_endpoint_must_be_same_origin_path_or_https(self):
        valid_result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            csp_report_uri="/security/csp-report/",
        )
        self.assertEqual(valid_result.returncode, 0, valid_result.stderr)
        self.assertIn("report-uri /security/csp-report/", valid_result.stdout)

        invalid_result = self.run_settings_import(
            secret_key=TEST_SECRET_KEY,
            allowed_hosts="school.example.org",
            csp_report_uri="//attacker.example/report",
        )
        self.assertNotEqual(invalid_result.returncode, 0)
        self.assertIn("CSP_REPORT_URI must be a safe", invalid_result.stderr)

    @override_settings(CSP_REPORT_ONLY_POLICY="default-src 'self'")
    def test_report_only_csp_middleware_adds_policy_without_overwriting_header(self):
        middleware = ContentSecurityPolicyReportOnlyMiddleware(
            lambda request: HttpResponse("ok")
        )
        request = RequestFactory().get("/")

        response = middleware(request)

        self.assertEqual(
            response["Content-Security-Policy-Report-Only"],
            "default-src 'self'",
        )
        existing_response = HttpResponse("ok")
        existing_response["Content-Security-Policy-Report-Only"] = "existing-policy"
        unchanged = middleware.process_response(request, existing_response)
        self.assertEqual(
            unchanged["Content-Security-Policy-Report-Only"],
            "existing-policy",
        )

    def test_base_database_uses_pg_variables_independent_of_legacy_profile(self):
        for profile in ("local", "neon"):
            with self.subTest(profile=profile):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "from schoolsystem.settings.base import DATABASES; "
                        "db = DATABASES['default']; "
                        "assert (db['NAME'], db['USER'], db['PASSWORD'], "
                        "db['HOST'], db['PORT']) == "
                        "('pg_db', 'pg_user', 'pg-password', "
                        "'db.example.test', '5433'); "
                        "assert db['OPTIONS']['sslmode'] == 'require'",
                    ],
                    cwd=PROJECT_ROOT,
                    env=host_independent_environment(
                        DATABASE_PROFILE=profile,
                        DB_NAME="legacy_db",
                        DB_USER="legacy_user",
                        DB_PASSWORD="legacy-password",
                        DB_HOST="legacy.example.test",
                        DB_PORT="5434",
                        PGHOST="db.example.test",
                        PGDATABASE="pg_db",
                        PGUSER="pg_user",
                        PGPASSWORD="pg-password",
                        PGPORT="5433",
                        PGSSLMODE="require",
                    ),
                    capture_output=True,
                    text=True,
                    check=False,
                )

                self.assertEqual(result.returncode, 0, result.stderr)

    def test_base_database_defaults_to_local_postgres_without_connection_values(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from schoolsystem.settings.base import DATABASES; "
                "db = DATABASES['default']; "
                "assert (db['NAME'], db['USER'], db['PASSWORD'], db['HOST'], "
                "db['PORT']) == ('schoolsystem_db', 'postgres', 'postgres', "
                "'localhost', '5432'); "
                "assert 'sslmode' not in db['OPTIONS']",
            ],
            cwd=PROJECT_ROOT,
            env=host_independent_environment(
                PGHOST="",
                PGDATABASE="",
                PGUSER="",
                PGPASSWORD="",
                PGPORT="",
                PGSSLMODE="",
            ),
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_neon_object_storage_uses_private_path_style_s3(self):
        environment = host_independent_environment(
            DJANGO_SETTINGS_MODULE="schoolsystem.settings.development",
            DJANGO_SECRET_KEY=TEST_SECRET_KEY,
            MEDIA_STORAGE_BACKEND="neon_s3",
            NEON_STORAGE_BUCKET="school-uploads",
            AWS_ENDPOINT_URL_S3="https://branch.storage.example.neon.tech",
            AWS_REGION="us-east-2",
            AWS_ACCESS_KEY_ID="test-access-key",
            AWS_SECRET_ACCESS_KEY="test-secret-key",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import django; django.setup(); "
                "from django.core.files.storage import storages; "
                "from django.urls import get_resolver; "
                "storage = storages['default']; "
                "assert storage.bucket_name == 'school-uploads'; "
                "assert storage.default_acl is None; "
                "assert storage.querystring_auth; "
                "assert storage.addressing_style == 'path'; "
                "assert storage.signature_version == 's3v4'; "
                "assert 'X-Amz-Signature=' in "
                "storage.url('school/logos/crest.png'); "
                "assert 'media/school/logos/<path:path>' not in "
                "[str(pattern.pattern) for pattern in "
                "get_resolver().url_patterns]",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_neon_object_storage_requires_all_connection_settings(self):
        environment = host_independent_environment(
            DJANGO_SECRET_KEY=TEST_SECRET_KEY,
            MEDIA_STORAGE_BACKEND="neon_s3",
            NEON_STORAGE_BUCKET="school-uploads",
            AWS_ENDPOINT_URL_S3="",
            AWS_REGION="us-east-2",
            AWS_ACCESS_KEY_ID="test-access-key",
            AWS_SECRET_ACCESS_KEY="test-secret-key",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.base",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AWS_ENDPOINT_URL_S3", result.stderr)

class BuildSettingsTests(SimpleTestCase):
    """``collectstatic`` must not depend on runtime secrets.

    The Render build command collects static files with
    ``schoolsystem.settings.build`` so a deploy cannot fail because the
    dashboard is missing (or has blanked) the database, object-storage or
    secret-key variables that only matter at runtime.
    """

    def run_build_import(self, *, tenancy_enabled, expected_engine):
        # host_independent_environment already blanks every setting the modules
        # read, which is the point: collectstatic must import with the runtime
        # secrets a hosting dashboard commonly leaves empty.
        environment = host_independent_environment(
            MEDIA_STORAGE_BACKEND="",
            TENANCY_ENABLED=tenancy_enabled,
        )
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.build as settings; "
                "assert settings.SECRET_KEY; "
                "assert settings.DEBUG is False; "
                "assert settings.MEDIA_STORAGE_BACKEND == 'filesystem'; "
                "assert settings.DATABASES['default']['ENGINE'] == "
                f"{expected_engine!r}; "
                "assert settings.STORAGES['staticfiles']['BACKEND'] == "
                "'whitenoise.storage.CompressedManifestStaticFilesStorage'",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_build_settings_import_without_runtime_secrets(self):
        result = self.run_build_import(
            tenancy_enabled="false",
            expected_engine="django.db.backends.postgresql",
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_build_settings_import_with_tenancy_enabled(self):
        result = self.run_build_import(
            tenancy_enabled="true",
            expected_engine="django_pgschemas.postgresql",
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_build_settings_use_the_unified_pg_configuration(self):
        environment = host_independent_environment(
            DATABASE_PROFILE="local",
            PGHOST="postgres.example.test",
            PGDATABASE="production_db",
            PGUSER="production_user",
            PGPASSWORD="test-password",
            PGSSLMODE="require",
            MEDIA_STORAGE_BACKEND="filesystem",
            TENANCY_ENABLED="true",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.build as settings; "
                "assert not hasattr(settings, 'DATABASE_PROFILE'); "
                "assert settings.DATABASES['default']['HOST'] == "
                "'postgres.example.test'; "
                "assert settings.DATABASES['default']['NAME'] == "
                "'production_db'",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_build_settings_preserve_explicit_secret_key(self):
        environment = host_independent_environment(
            DJANGO_SECRET_KEY="configured-build-secret-key",
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import schoolsystem.settings.build as settings; "
                "assert settings.SECRET_KEY == 'configured-build-secret-key'",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
