from django.apps import AppConfig
from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.models import StaffRole, UserProfile
from tenancy.models import Domain, Tenant
from tenancy.services.status import set_tenant_status
from ._guided import launch_guided


def _pending_tenant_migrations(tenant):
    with tenant:
        executor = MigrationExecutor(connection)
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


def _require_active_calendar(tenant):
    from core.services.calendar_guard import get_active_academic_term

    try:
        with tenant:
            get_active_academic_term()
    except ValidationError as error:
        raise CommandError(
            "Set up an active academic year and term before activating "
            f"this school. {error.messages[0]}"
        ) from error


def _require_active_administrator(tenant):
    User = get_user_model()
    with tenant:
        has_profile_admin = UserProfile.objects.filter(
            user__is_active=True,
            role__in=(StaffRole.HEADMASTER, StaffRole.ADMIN),
        ).exists()
        has_django_admin = User.objects.filter(
            is_active=True,
            is_staff=True,
            is_superuser=True,
        ).exists()
    if not (has_profile_admin or has_django_admin):
        raise CommandError(
            "Create an active school administrator before activating this "
            "school. Use 'runschema createsuperuser' or assign an active "
            "ADMIN staff profile."
        )


class Command(BaseCommand):
    help = "Activate or deactivate an existing school tenant."

    def add_arguments(self, parser):
        parser.add_argument("--schema")
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--activate", action="store_true")
        action.add_argument("--deactivate", action="store_true")

    def handle(self, *args, **options):
        if not options.get("schema") or not (
            options.get("activate") or options.get("deactivate")
        ):
            launch_guided(self, "status", options=options)
            return
        if not settings.TENANCY_ENABLED:
            raise CommandError(
                "Set TENANCY_ENABLED=true before managing tenant status."
            )

        tenant = Tenant.objects.filter(schema_name=options["schema"]).first()
        if tenant is None:
            raise CommandError(f"Tenant schema '{options['schema']}' was not found.")

        def activation_validator(target):
            if not Domain.objects.filter(
                tenant=target,
                is_verified=True,
                folder="",
            ).exists():
                raise ValidationError(
                    "Add and verify at least one hostname before activating "
                    "the school."
                )
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM information_schema.schemata "
                    "WHERE schema_name = %s",
                    [target.schema_name],
                )
                if not cursor.fetchone():
                    raise ValidationError(
                        f"PostgreSQL schema '{target.schema_name}' does not "
                        "exist. Run 'provision_school' or create the schema "
                        "before activating."
                    )
                cursor.execute(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = %s AND table_name = %s",
                    [target.schema_name, "core_schoolconfiguration"],
                )
                if not cursor.fetchone():
                    raise ValidationError(
                        f"Schema '{target.schema_name}' has not been migrated. "
                        "Run migrations before activating."
                    )
            pending = _pending_tenant_migrations(target)
            if pending:
                migration_list = ", ".join(pending)
                raise ValidationError(
                    f"Schema '{target.schema_name}' has unapplied tenant "
                    f"migrations: {migration_list}. Run 'migrate "
                    f"--schema={target.schema_name}' before activating."
                )
            _require_active_calendar(target)
            _require_active_administrator(target)

        try:
            tenant = set_tenant_status(
                tenant,
                is_active=bool(options["activate"]),
                operator="cli",
                activation_validator=activation_validator,
            )
        except ValidationError as error:
            raise CommandError(error.messages[0]) from error
        state = "active" if tenant.is_active else "inactive"
        self.stdout.write(self.style.SUCCESS(f"School '{tenant.name}' is now {state}."))
