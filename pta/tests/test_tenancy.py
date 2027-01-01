"""Two schools never see each other's PTA records."""

import unittest
from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import TransactionTestCase

from pta.models import PtaCharge, PtaDue, PtaEvent, PtaOfficer, PtaReceipt, PtaSettings
from pta.services import money

from . import CASH, PtaFixture


class PtaTenantIsolationTests(PtaFixture, TransactionTestCase):
    databases = {"default"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if connection.vendor != "postgresql" or not settings.TENANCY_ENABLED:
            raise unittest.SkipTest(
                "Run with PostgreSQL and schoolsystem.settings.tenancy_test."
            )
        from django_pgschemas.schema import activate_public

        from tenancy.models import Tenant

        suffix = uuid4().hex[:10]
        cls.tenants = []
        for letter in ("a", "b"):
            schema = f"pta_{letter}_{suffix}"
            call_command(
                "provision_school",
                f"--name=PTA Tenant {letter.upper()}",
                f"--schema={schema}",
                f"--domain=pta-{letter}-{suffix}.example.test",
                "--confirm-domain-verified",
                verbosity=0,
            )
            cls.tenants.append(Tenant.objects.get(schema_name=schema))
        activate_public()

    @classmethod
    def tearDownClass(cls):
        from django_pgschemas.schema import activate_public

        from tenancy.models import Tenant

        try:
            activate_public()
            schemas = [tenant.schema_name for tenant in cls.tenants]
            Tenant.objects.filter(schema_name__in=schemas).delete()
            with connection.cursor() as cursor:
                for schema in schemas:
                    cursor.execute(
                        f"DROP SCHEMA IF EXISTS {connection.ops.quote_name(schema)} "
                        "CASCADE"
                    )
        finally:
            super().tearDownClass()

    def _fixture_teardown(self):
        # The default flush cannot clear several schemas; tearDownClass drops them.
        from django_pgschemas.schema import activate_public

        activate_public()

    def test_pta_records_stay_in_their_own_school(self):
        first, second = self.tenants
        with first:
            self.set_up_school()
            self.open_due()
            self.assertEqual(self.pay(self.ama, "50.00").number, "PTA-000001")
        with second:
            for model in (
                PtaSettings, PtaOfficer, PtaDue, PtaCharge, PtaReceipt, PtaEvent,
            ):
                with self.subTest(model=model.__name__):
                    self.assertFalse(model.objects.exists())
            self.set_up_school()
            self.assertEqual(self.donate("10.00").number, "PTA-000001")
            self.assertEqual(money.balances()[CASH], Decimal("10.00"))
        with first:
            self.assertEqual(money.balances()[CASH], Decimal("50.00"))
            self.assertEqual(PtaOfficer.objects.count(), 3)
