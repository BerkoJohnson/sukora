from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from tenancy.models import Domain, Tenant, normalize_domain
from tenancy.services.domains import add_tenant_domain
from ._guided import launch_guided


class Command(BaseCommand):
    help = "Attach a manually verified hostname or alias to a school tenant."

    def add_arguments(self, parser):
        parser.add_argument("--schema")
        parser.add_argument("--domain")
        parser.add_argument("--primary", action="store_true")
        parser.add_argument(
            "--confirm-domain-verified",
            action="store_true",
            help="Confirm the platform operator has verified control of this hostname.",
        )
        parser.add_argument(
            "--operator",
            type=str,
            default="cli",
            help="Operator identifier for audit logging.",
        )

    def handle(self, *args, **options):
        if not options.get("schema") or not options.get("domain"):
            launch_guided(self, "domain", options=options)
            return
        if not settings.TENANCY_ENABLED:
            raise CommandError(
                "Set TENANCY_ENABLED=true before adding tenant domains."
            )
        if not options["confirm_domain_verified"]:
            raise CommandError(
                "Verify domain ownership first, then pass --confirm-domain-verified."
            )
        tenant = Tenant.objects.filter(schema_name=options["schema"]).first()
        if tenant is None:
            raise CommandError(f"Tenant schema '{options['schema']}' was not found.")
        try:
            domain = add_tenant_domain(
                tenant,
                options["domain"],
                primary=options["primary"],
                operator=options.get("operator", "cli"),
            )
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        label = "primary domain" if domain.is_primary else "domain alias"
        self.stdout.write(
            self.style.SUCCESS(
                f"Added {label} '{domain.domain}' to school '{tenant.name}'."
            )
        )
