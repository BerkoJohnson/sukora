from django.apps import AppConfig
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.models import StaffRole, UserProfile
from tenancy.models import Domain, Tenant
from tenancy.services.audit import record_platform_event


def pending_tenant_migrations(
    tenant: Tenant, *, executor_class=MigrationExecutor
) -> list[str]:
    with tenant:
        executor = executor_class(connection)
        tenant_app_labels = {
            AppConfig.create(app_config).label
            for app_config in settings.TENANTS["default"]["APPS"]
        }
        targets = [
            target
            for app_label in tenant_app_labels
            for target in executor.loader.graph.leaf_nodes(app_label)
        ]
        return [
            f"{migration.app_label}.{migration.name}"
            for migration, backwards in executor.migration_plan(targets)
            if not backwards and migration.app_label in tenant_app_labels
        ]


def require_active_calendar(tenant: Tenant) -> None:
    from core.services.calendar_guard import get_active_academic_term

    try:
        with tenant:
            get_active_academic_term()
    except ValidationError as error:
        raise ValidationError(
            "Set up an active academic year and term before activating "
            f"this school. {error.messages[0]}"
        ) from error


def require_active_administrator(
    tenant: Tenant,
    *,
    user_model=None,
    user_profile_model=UserProfile,
) -> None:
    User = user_model or get_user_model()
    with tenant:
        has_profile_admin = user_profile_model.objects.filter(
            user__is_active=True,
            role__in=(StaffRole.HEADMASTER, StaffRole.ADMIN),
        ).exists()
        has_django_admin = User.objects.filter(
            is_active=True,
            is_staff=True,
            is_superuser=True,
        ).exists()
    if not (has_profile_admin or has_django_admin):
        raise ValidationError(
            "Create an active school administrator before activating this "
            "school. Use 'runschema createsuperuser' or assign an active "
            "ADMIN staff profile."
        )


def validate_tenant_activation(
    tenant: Tenant,
    *,
    migration_checker=pending_tenant_migrations,
    calendar_checker=require_active_calendar,
    administrator_checker=require_active_administrator,
) -> None:
    if not Domain.objects.filter(
        tenant=tenant, is_verified=True, folder=""
    ).exists():
        raise ValidationError(
            "Add and verify at least one hostname before activating the school."
        )

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            [tenant.schema_name],
        )
        schema_exists = bool(cursor.fetchone())
        if not schema_exists:
            raise ValidationError(
                f"PostgreSQL schema '{tenant.schema_name}' does not exist. "
                "Run 'provision_school' or create the schema before activating."
            )
        cursor.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = %s",
            [tenant.schema_name, "core_schoolconfiguration"],
        )
        if not cursor.fetchone():
            raise ValidationError(
                f"Schema '{tenant.schema_name}' has not been migrated. "
                "Run migrations before activating."
            )

    pending = migration_checker(tenant)
    if pending:
        migration_list = ", ".join(pending)
        raise ValidationError(
            f"Schema '{tenant.schema_name}' has unapplied tenant migrations: "
            f"{migration_list}. Run 'migrate --schema={tenant.schema_name}' "
            "before activating."
        )
    calendar_checker(tenant)
    administrator_checker(tenant)


def set_tenant_status(
    tenant: Tenant,
    *,
    is_active: bool,
    operator: str,
    activation_validator=validate_tenant_activation,
) -> Tenant:
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        if is_active:
            activation_validator(tenant)
        changed = tenant.is_active != is_active
        tenant.is_active = is_active
        tenant.save(update_fields=["is_active"])
        if changed:
            state = "activate" if is_active else "deactivate"
            record_platform_event(
                action=f"tenant_{state}",
                tenant_schema=tenant.schema_name,
                detail=f"School '{tenant.name}' was {state}d.",
                operator=operator,
                metadata={"is_active": is_active},
            )
    return tenant
