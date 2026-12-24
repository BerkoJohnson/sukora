import os
import subprocess
import sys
from unittest.mock import patch

from django.conf import settings
from django.core.checks import run_checks
from django.db import OperationalError
from django.test import SimpleTestCase, TestCase, override_settings

from core.checks import tenant_database_host_check


class TenantDatabaseHostCheckTests(SimpleTestCase):
    def test_rejects_pooler_host_when_schema_tenancy_is_enabled(self):
        with (
            override_settings(TENANCY_ENABLED=True),
            patch.dict(
                settings.DATABASES["default"],
                {"HOST": "ep-example-pooler.neon.tech"},
            ),
        ):
            errors = [error for error in run_checks() if error.id == "core.E005"]

        self.assertEqual([error.id for error in errors], ["core.E005"])

    def test_allows_pooler_host_when_schema_tenancy_is_disabled(self):
        with (
            override_settings(TENANCY_ENABLED=False),
            patch.dict(
                settings.DATABASES["default"],
                {"HOST": "ep-example-pooler.neon.tech"},
            ),
        ):
            errors = tenant_database_host_check(None)

        self.assertEqual(errors, [])


class BlankSslModeTests(SimpleTestCase):
    def _ssl_mode_after_loading_settings(self, value):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os; from schoolsystem.settings import base; "
                "print(repr(os.environ.get('PGSSLMODE')), "
                "base.DATABASES['default']['OPTIONS'].get('sslmode'))",
            ],
            cwd=settings.BASE_DIR,
            env={**os.environ, "PGSSLMODE": value},
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    def test_blank_value_is_hidden_from_libpq(self):
        self.assertEqual(self._ssl_mode_after_loading_settings(""), "None None")

    def test_configured_value_is_kept(self):
        self.assertEqual(
            self._ssl_mode_after_loading_settings("require"), "'require' require"
        )


class BackgroundJobsCheckTests(SimpleTestCase):
    def test_rejects_loopback_broker_when_jobs_are_enabled_outside_development(self):
        from core.checks import background_jobs_check

        with override_settings(
            BACKGROUND_JOBS_ENABLED=True,
            CELERY_BROKER_URL="redis://127.0.0.1:6379/0",
            CELERY_ALLOW_LOOPBACK_BROKER=False,
        ):
            errors = background_jobs_check(None)

        self.assertEqual([error.id for error in errors], ["core.E006"])

    def test_accepts_loopback_broker_when_jobs_are_enabled_in_development(self):
        from core.checks import background_jobs_check

        with override_settings(
            BACKGROUND_JOBS_ENABLED=True,
            CELERY_BROKER_URL="redis://127.0.0.1:6379/0",
            CELERY_ALLOW_LOOPBACK_BROKER=True,
        ):
            errors = background_jobs_check(None)

        self.assertEqual(errors, [])

    def test_accepts_remote_broker_when_jobs_are_enabled(self):
        from core.checks import background_jobs_check

        with override_settings(
            BACKGROUND_JOBS_ENABLED=True,
            CELERY_BROKER_URL="rediss://redis.example.invalid:6380/0",
        ):
            errors = background_jobs_check(None)

        self.assertEqual(errors, [])

    def test_allows_sms_without_worker_when_eager_tasks_are_enabled(self):
        from core.checks import background_jobs_check

        with override_settings(
            BACKGROUND_JOBS_ENABLED=False,
            CELERY_TASK_ALWAYS_EAGER=True,
            SMS_ENABLED=True,
        ):
            messages = background_jobs_check(None)

        self.assertEqual([message.id for message in messages], ["core.W003"])

    @override_settings(
        BACKGROUND_JOBS_ENABLED=False,
        CELERY_TASK_ALWAYS_EAGER=True,
        TENANCY_ENABLED=False,
    )
    @patch("core.tasks._check_sms_quota_low_for_current_tenant", return_value=True)
    def test_eager_task_runs_without_sending_to_a_broker(self, check_quota):
        from core.tasks import check_sms_quota_low

        with patch.object(check_sms_quota_low.app, "send_task") as send_task:
            result = check_sms_quota_low.delay()

        self.assertTrue(result.get(propagate=True))
        check_quota.assert_called_once_with()
        send_task.assert_not_called()

    def test_rejects_localhost_broker_when_jobs_are_enabled(self):
        from core.checks import background_jobs_check

        with override_settings(
            BACKGROUND_JOBS_ENABLED=True,
            CELERY_BROKER_URL="redis://localhost:6379/0",
            CELERY_ALLOW_LOOPBACK_BROKER=False,
        ):
            errors = background_jobs_check(None)

        self.assertEqual([error.id for error in errors], ["core.E006"])

    def test_allows_direct_host_when_schema_tenancy_is_enabled(self):
        with (
            override_settings(TENANCY_ENABLED=True),
            patch.dict(
                settings.DATABASES["default"],
                {"HOST": "ep-example.neon.tech"},
            ),
        ):
            errors = tenant_database_host_check(None)

        self.assertEqual(errors, [])


class CeleryQueueIsolationTests(SimpleTestCase):
    def _default_queue(self, settings_name, tenancy_enabled):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from schoolsystem.celery import app; "
                "print(app.conf.task_default_queue)",
            ],
            cwd=settings.BASE_DIR,
            env={
                **os.environ,
                "DJANGO_SETTINGS_MODULE": f"schoolsystem.settings.{settings_name}",
                "TENANCY_ENABLED": tenancy_enabled,
            },
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    def test_development_modes_use_separate_queues(self):
        self.assertEqual(self._default_queue("development", "true"), "celery")
        self.assertEqual(
            self._default_queue("development", "false"), "celery-single-school"
        )

    def test_test_settings_never_use_a_development_queue(self):
        self.assertEqual(self._default_queue("test", "true"), "sukora-tests")
        self.assertEqual(self._default_queue("tenancy_test", "false"), "sukora-tests")


class ReadinessViewTests(TestCase):
    def test_healthz_returns_ready_after_a_successful_database_query(self):
        response = self.client.get("/healthz")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_healthz_returns_unavailable_when_the_database_fails(self):
        with (
            patch(
                "core.views.connection.cursor",
                side_effect=OperationalError("database unavailable"),
            ),
            self.assertLogs("core.views", level="ERROR"),
        ):
            response = self.client.get("/healthz")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})
