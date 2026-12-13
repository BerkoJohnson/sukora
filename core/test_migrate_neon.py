import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings


class MigrateNeonCommandTests(SimpleTestCase):
    def test_manage_py_defaults_migrate_neon_to_production_settings(self):
        environment = os.environ.copy()
        environment["DJANGO_SETTINGS_MODULE"] = "schoolsystem.settings.development"
        environment["PGSSLMODE"] = "invalid"
        manage_py = Path(__file__).resolve().parents[1] / "manage.py"
        result = subprocess.run(
            [sys.executable, str(manage_py), "migrate_neon", "--help"],
            cwd=manage_py.parent,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PGSSLMODE must be one of", result.stderr)

    def test_manage_py_respects_explicit_settings_option(self):
        environment = os.environ.copy()
        environment["DJANGO_SETTINGS_MODULE"] = "schoolsystem.settings.production"
        environment["PGSSLMODE"] = "invalid"
        manage_py = Path(__file__).resolve().parents[1] / "manage.py"
        result = subprocess.run(
            [
                sys.executable,
                str(manage_py),
                "migrate_neon",
                "--settings=schoolsystem.settings.development",
                "--help",
            ],
            cwd=manage_py.parent,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_manage_py_keeps_selected_settings_for_other_commands(self):
        environment = os.environ.copy()
        environment["DJANGO_SETTINGS_MODULE"] = "schoolsystem.settings.development"
        environment["PGSSLMODE"] = "invalid"
        manage_py = Path(__file__).resolve().parents[1] / "manage.py"
        result = subprocess.run(
            [sys.executable, str(manage_py), "check", "--help"],
            cwd=manage_py.parent,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_migrate_neon_does_not_require_a_celery_broker(self):
        environment = os.environ.copy()
        environment.update(
            {
                "DJANGO_SETTINGS_MODULE": "schoolsystem.settings.test",
                "BACKGROUND_JOBS_ENABLED": "true",
                "REDIS_URL": "not-a-valid-broker-url",
                "SMS_ENABLED": "false",
            }
        )
        manage_py = Path(__file__).resolve().parents[1] / "manage.py"
        result = subprocess.run(
            [
                sys.executable,
                str(manage_py),
                "migrate_neon",
                "--settings=schoolsystem.settings.test",
            ],
            cwd=manage_py.parent,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "Run this command with --settings=schoolsystem.settings.production.",
            result.stderr,
        )
        self.assertNotIn("core.E006", result.stderr)

    def test_other_commands_still_validate_the_celery_broker(self):
        environment = os.environ.copy()
        environment.update(
            {
                "DJANGO_SETTINGS_MODULE": "schoolsystem.settings.test",
                "BACKGROUND_JOBS_ENABLED": "true",
                "REDIS_URL": "not-a-valid-broker-url",
                "SMS_ENABLED": "false",
            }
        )
        manage_py = Path(__file__).resolve().parents[1] / "manage.py"
        result = subprocess.run(
            [
                sys.executable,
                str(manage_py),
                "check",
                "--settings=schoolsystem.settings.test",
            ],
            cwd=manage_py.parent,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("core.E006", result.stderr)

    def test_refuses_non_production_settings(self):
        with (
            patch.dict(
                os.environ,
                {"DJANGO_SETTINGS_MODULE": "schoolsystem.settings.development"},
            ),
        ):
            with self.assertRaisesMessage(
                CommandError, "--settings=schoolsystem.settings.production"
            ):
                call_command("migrate_neon")

    def test_refuses_neon_pooler_host(self):
        with (
            patch.dict(
                os.environ,
                {"DJANGO_SETTINGS_MODULE": "schoolsystem.settings.production"},
            ),
            patch.dict(
                settings.DATABASES["default"],
                {"HOST": "ep-example-pooler.neon.tech"},
            ),
            patch("core.management.commands.migrate_neon.call_command") as migrate,
        ):
            with self.assertRaisesMessage(CommandError, "direct PostgreSQL endpoint"):
                call_command("migrate_neon")

        migrate.assert_not_called()

    def test_migrates_public_and_dynamic_schemas_in_tenancy_mode(self):
        with (
            patch.dict(
                os.environ,
                {"DJANGO_SETTINGS_MODULE": "schoolsystem.settings.production"},
            ),
            override_settings(TENANCY_ENABLED=True),
            patch("core.management.commands.migrate_neon.call_command") as migrate,
        ):
            call_command("migrate_neon")

        self.assertEqual(
            migrate.call_args_list,
            [
                (("migrate",), {"schemas": ["public"]}),
                (("migrate",), {"dynamic_schemas": True}),
            ],
        )

    def test_uses_standard_migrate_without_tenancy(self):
        with (
            patch.dict(
                os.environ,
                {"DJANGO_SETTINGS_MODULE": "schoolsystem.settings.production"},
            ),
            override_settings(TENANCY_ENABLED=False),
            patch("core.management.commands.migrate_neon.call_command") as migrate,
        ):
            call_command("migrate_neon")

        migrate.assert_called_once_with("migrate")
