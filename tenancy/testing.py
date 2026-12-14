from django.db import connection
from django_pgschemas.schema import activate_public

from tenancy.models import Tenant


def create_public_tenant(
    test_case=None,
    *,
    name: str,
    schema_name: str,
    is_active: bool = True,
    **extra_fields,
) -> Tenant:
    """Create a Tenant row with an empty pre-created PostgreSQL schema.

    For public-schema-only tests that never query tenant-schema ``core_*``
    tables, pre-creating the empty schema causes ``django-pgschemas``'s
    ``create_or_clone_schema`` (which checks ``schema_exists`` first) to
    skip replaying 100+ ``core`` migrations on every ``setUp()`` and on
    subsequent ``tenant.save()`` calls, without altering production
    ``Tenant.auto_create_schema``.
    """
    activate_public()
    quote = connection.ops.quote_name
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {quote(schema_name)}")
    tenant = Tenant.objects.create(
        name=name,
        schema_name=schema_name,
        is_active=is_active,
        **extra_fields,
    )
    if test_case is not None:

        def _drop_empty_schema():
            # Inside an atomic TestCase block (or after an aborted SQL error such
            # as an intentional IntegrityError test), PostgreSQL rolls back the
            # schema creation with the transaction; executing DROP SCHEMA here
            # would fail with TransactionManagementError / InFailedSqlTransaction.
            if connection.needs_rollback or connection.in_atomic_block:
                return
            activate_public()
            with connection.cursor() as cursor:
                cursor.execute(
                    f"DROP SCHEMA IF EXISTS {quote(schema_name)} CASCADE"
                )

        if isinstance(test_case, type):
            test_case.addClassCleanup(_drop_empty_schema)
        else:
            test_case.addCleanup(_drop_empty_schema)
    return tenant
