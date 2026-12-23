"""PostgreSQL integration coverage for tenant provisioning and migrations."""

from datetime import date
from io import StringIO
import re
import uuid
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import Client, TransactionTestCase
from django_pgschemas.schema import activate_public

from core.models import AcademicYear, StaffRole
from tenancy.models import OnboardingSession, PlatformJobStatus, Tenant
from tenancy.services.administrators import (
    list_administrators_awaiting_sign_in,
    send_administrator_sign_in_link,
)
from tenancy.services.jobs import create_platform_job
from tenancy.services.onboarding import apply_onboarding_step


class TenantProvisioningMigrationTests(TransactionTestCase):
    """Verify the real provisioning command installs tenant application tables."""

    databases = {"default"}

    def setUp(self):
        super().setUp()
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL is required for this integration test.")
        if not settings.TENANCY_ENABLED:
            self.skipTest("TENANCY_ENABLED must be true for this integration test.")
        self.schema_name = None

    def test_provisioning_creates_core_tables_and_supports_orm_queries(self):
        self.schema_name = f"it_{uuid.uuid4().hex[:12]}"
        domain_name = f"it-{uuid.uuid4().hex[:12]}.example.test"

        call_command(
            "provision_school",
            "--name=Tenant Migration Integration Test",
            f"--schema={self.schema_name}",
            f"--domain={domain_name}",
            "--confirm-domain-verified",
            verbosity=0,
        )

        tenant = Tenant.objects.get(schema_name=self.schema_name)
        with tenant:
            tables = set(connection.introspection.table_names())
            expected_tables = {"core_academicyear", "core_house", "auth_user"}
            missing_tables = expected_tables - tables
            self.assertFalse(
                missing_tables,
                f"Expected tenant tables are missing: {missing_tables}",
            )

            academic_year = AcademicYear.objects.create(
                start_date=date(2026, 1, 1),
                end_date=date(2027, 1, 1),
            )
            self.assertTrue(
                AcademicYear.objects.filter(pk=academic_year.pk).exists()
            )

        call_command(
            "create_school_user",
            f"--schema={self.schema_name}",
            "--username=tenant-gate-officer",
            "--role=gate-officer",
            "--unusable-password",
            verbosity=0,
        )
        with tenant:
            user = get_user_model().objects.get(username="tenant-gate-officer")
            self.assertEqual(user.profile.role, StaffRole.GATE_OFFICER)
            self.assertFalse(user.has_usable_password())

        with (
            patch("tenancy.management.commands.tenant_wizard.sys.stdin") as stdin,
            patch(
                "builtins.input",
                side_effect=[
                    "1",
                    "1",
                    "6",
                    "guided-tenant-gate",
                    "",
                    "",
                    "",
                    "11",
                    "1",
                    "1",
                    "12",
                ],
            ),
            patch(
                "tenancy.management.commands.create_school_user.getpass",
                side_effect=["StrongPassw0rd!2026", "StrongPassw0rd!2026"],
            ),
        ):
            stdin.isatty.return_value = True
            output = StringIO()
            call_command("tenant_wizard", stdout=output, verbosity=0)

        with tenant:
            guided_user = get_user_model().objects.get(username="guided-tenant-gate")
            self.assertEqual(guided_user.profile.role, StaffRole.GATE_OFFICER)
            self.assertTrue(guided_user.check_password("StrongPassw0rd!2026"))
        self.assertIn(tenant.name, output.getvalue())

    def _sign_in(self, host, username, password):
        client = Client(HTTP_HOST=host)
        client.post("/login/", {"username": username, "password": password})
        return client.get("/")

    def test_documented_commands_take_a_school_to_its_first_sign_in(self):
        """Follow README section 10.8 on a school that is not active yet."""
        self.schema_name = f"it_{uuid.uuid4().hex[:12]}"
        host = f"it-{uuid.uuid4().hex[:12]}.example.test"
        password = "StrongPassw0rd!2026"

        call_command(
            "provision_school",
            "--name=Runbook School",
            f"--schema={self.schema_name}",
            f"--domain={host}",
            "--confirm-domain-verified",
            verbosity=0,
        )
        call_command(
            "create_academic_year",
            f"--schema={self.schema_name}",
            "--start-date=2026-09-01",
            "--end-date=2027-08-31",
            "--current",
            stdout=StringIO(),
        )
        call_command(
            "create_academic_term",
            f"--schema={self.schema_name}",
            "--academic-year=2026/2027 Academic Year",
            "--term=1",
            "--level=ALL",
            "--start-date=2026-09-01",
            "--end-date=2026-12-20",
            "--current",
            stdout=StringIO(),
        )
        tenant = Tenant.objects.get(schema_name=self.schema_name)
        self.assertFalse(tenant.is_active)
        with (
            tenant,
            patch.dict("os.environ", {"DJANGO_SUPERUSER_PASSWORD": password}),
        ):
            call_command(
                "createsuperuser",
                "--username=head",
                "--email=head@example.test",
                interactive=False,
                verbosity=0,
            )
        call_command(
            "tenant_subscription",
            f"--schema={self.schema_name}",
            "--set-plan=standard",
            "--apply-plan-defaults",
            stdout=StringIO(),
        )
        call_command(
            "set_school_status",
            f"--schema={self.schema_name}",
            "--activate",
            stdout=StringIO(),
        )

        response = self._sign_in(host, "head", password)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["user"].get_username(), "head")

    def test_console_school_reaches_its_first_sign_in(self):
        """A queued console school is provisioned by the scheduled job."""
        self.schema_name = f"it_{uuid.uuid4().hex[:12]}"
        host = f"it-{uuid.uuid4().hex[:12]}.example.test"
        password = "StrongPassw0rd!2026"
        session = OnboardingSession.objects.create(
            operator="owner",
            current_step=5,
            completed_step=4,
            step_data={
                "school_name": "Console School",
                "schema_name": self.schema_name,
                "domain": host,
                "plan_tier": "standard",
            },
        )
        session.job = create_platform_job(
            kind="onboarding.provision",
            payload={"onboarding_session_id": session.pk},
            tenant_schema=self.schema_name,
            operator="owner",
        )
        session.save(update_fields=["job"])

        call_command("run_periodic_job", "platform-jobs", stdout=StringIO())

        session.refresh_from_db()
        self.assertEqual(session.job.status, PlatformJobStatus.SUCCEEDED)
        for step, values in (
            (
                6,
                {
                    "create_admin": True,
                    "username": "console-head",
                    "email": "console-head@example.test",
                },
            ),
            (
                7,
                {
                    "academic_year_start": "2026-09-01",
                    "academic_year_end": "2027-08-31",
                    "term": "1",
                    "term_start": "2026-09-01",
                    "term_end": "2026-12-20",
                },
            ),
            (10, {"activate_after_ready": True}),
        ):
            apply_onboarding_step(session, step=step, values=values, operator="owner")

        tenant = Tenant.objects.get(schema_name=self.schema_name)
        self.assertTrue(tenant.is_active)
        [administrator] = list_administrators_awaiting_sign_in(tenant)
        send_administrator_sign_in_link(tenant, administrator.pk, operator="owner")

        link = re.search(r"https://\S+", mail.outbox[-1].body).group()
        self.assertTrue(link.startswith(f"https://{host}/"))
        path = urlsplit(link).path
        client = Client(HTTP_HOST=host)
        response = client.post(
            path, {"new_password": password, "confirm_password": password}
        )
        self.assertEqual(response.status_code, 302)

        response = self._sign_in(host, "console-head", password)
        self.assertEqual(response.context["user"].get_username(), "console-head")
        self.assertEqual(client.get(path).status_code, 400)
        self.assertEqual(list_administrators_awaiting_sign_in(tenant), [])
        with self.assertRaisesMessage(ValidationError, "already has a password"):
            send_administrator_sign_in_link(
                tenant, administrator.pk, operator="owner"
            )

    def tearDown(self):
        if self.schema_name is not None:
            self._cleanup_tenant(self.schema_name)
        super().tearDown()

    @staticmethod
    def _cleanup_tenant(schema_name):
        activate_public()
        Tenant.objects.filter(schema_name=schema_name).delete()
        quote = connection.ops.quote_name
        with connection.cursor() as cursor:
            cursor.execute(
                f"DROP SCHEMA IF EXISTS {quote(schema_name)} CASCADE"
            )
