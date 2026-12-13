from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django_pgschemas.utils import check_schema_name_not_reserved

from tenancy.models import Domain, Tenant, normalize_domain
from tenancy.services.provisioning import provision_tenant
from ._guided import launch_guided


class Command(BaseCommand):
    help = "Create a school schema and attach a manually verified hostname."

    def add_arguments(self, parser):
        parser.add_argument("--name")
        parser.add_argument("--schema")
        parser.add_argument("--domain")
        parser.add_argument(
            "--confirm-domain-verified",
            action="store_true",
            help="Confirm the platform operator has verified control of this hostname.",
        )
        parser.add_argument("--operator", default="cli")

    def handle(self, *args, **options):
        if not all(options.get(key) for key in ("name", "schema", "domain")):
            launch_guided(self, "provision", options=options)
            return
        if not settings.TENANCY_ENABLED:
            raise CommandError(
                "Set TENANCY_ENABLED=true before provisioning a tenant schema."
            )
        if not options["confirm_domain_verified"]:
            raise CommandError(
                "Verify domain ownership first, then pass --confirm-domain-verified."
            )

        try:
            tenant = provision_tenant(
                name=options["name"],
                schema_name=options["schema"],
                domain_name=options["domain"],
                operator=options.get("operator", "cli"),
            )
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error

        self.stdout.write(
            self.style.SUCCESS(
                f"Created school '{tenant.name}' with schema "
                f"'{tenant.schema_name}' at https://{normalize_domain(options['domain'])}/."
                " The tenant remains inactive until explicitly activated."
            )
        )
