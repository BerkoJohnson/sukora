"""
Manage time-bound support access tokens.

Tokens are bcrypt-hashed and never stored in plaintext.
"""

import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tenancy.models import Tenant
from tenancy.services.support_access import (
    generate_support_token,
    revoke_support_token,
    support_token_status,
    verify_support_token,
)
from ._guided import launch_guided


class Command(BaseCommand):
    help = (
        "Generate, verify, inspect, or revoke time-bound support access tokens "
        "for troubleshooting a tenant schema."
    )

    def add_arguments(self, parser):
        parser.add_argument("--schema", type=str)
        parser.add_argument("--generate", action="store_true")
        parser.add_argument("--ttl-hours", type=int, default=4)
        parser.add_argument("--verify", type=str)
        parser.add_argument("--revoke", action="store_true")
        parser.add_argument("--status", action="store_true")
        parser.add_argument("--reason", type=str, default="")
        parser.add_argument("--operator", type=str, default="cli")
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        if not options.get("schema"):
            launch_guided(self, "support", options=options)
            return
        if not settings.TENANCY_ENABLED:
            raise CommandError(
                "Set TENANCY_ENABLED=true before using platform management commands."
            )

        tenant = Tenant.objects.filter(schema_name=options["schema"]).first()
        if tenant is None:
            raise CommandError(
                f"Tenant schema '{options['schema']}' was not found."
            )

        if options.get("generate"):
            self._generate(tenant, options)
        elif options.get("verify"):
            self._verify(tenant, options)
        elif options.get("revoke"):
            self._revoke(tenant, options)
        else:
            self._status(tenant, options)

    def _generate(self, tenant, options):
        try:
            result = generate_support_token(
                tenant,
                ttl_hours=options["ttl_hours"],
                reason=options["reason"].strip(),
                operator=options["operator"],
            )
        except ValueError as error:
            raise CommandError(str(error)) from error

        if options["json"]:
            self.stdout.write(
                json.dumps(
                    {
                        **result,
                        "expires_at": result["expires_at"].isoformat(),
                    },
                    indent=2,
                )
            )
            return

        if not options["reason"].strip():
            self.stderr.write(
                self.style.WARNING(
                    "Notice: Consider specifying --reason for compliance audit."
                )
            )
        divider = "=" * 70
        self.stdout.write(self.style.NOTICE("+" + divider + "+"))
        self.stdout.write(
            self.style.NOTICE("|  ")
            + self.style.SUCCESS(
                f"SUPPORT ACCESS TOKEN GENERATED: {tenant.schema_name}"
            )
        )
        self.stdout.write(self.style.NOTICE("+" + divider + "+"))
        self.stdout.write("")
        self.stdout.write(
            self.style.WARNING("  +------------------------------------------------------+")
        )
        self.stdout.write(
            f"  |  Token:  {self.style.SUCCESS(result['token'])}  |"
        )
        self.stdout.write(
            self.style.WARNING(
                "  |  COPY THIS TOKEN NOW -- it will NEVER be shown again! |"
            )
        )
        self.stdout.write(
            self.style.WARNING("  +------------------------------------------------------+")
        )
        self.stdout.write("")
        self.stdout.write(f"  Granted by:  {result['granted_by']}")
        self.stdout.write(f"  TTL:         {result['ttl_hours']} hours")
        self.stdout.write(
            f"  Expires:     {result['expires_at']:%Y-%m-%d %H:%M:%S UTC}"
        )
        if result["reason"]:
            self.stdout.write(f"  Reason:      {result['reason']}")

    def _verify(self, tenant, options):
        try:
            result = verify_support_token(
                tenant,
                options["verify"],
                operator=options["operator"],
            )
        except ValueError as error:
            if options["json"]:
                self.stdout.write(json.dumps({"verified": False, "error": str(error)}))
            else:
                self.stdout.write(
                    self.style.ERROR(
                        f"\n[INVALID] Support token verification failed for "
                        f"'{tenant.schema_name}': {error}\n"
                    )
                )
            return

        if options["json"]:
            self.stdout.write(
                json.dumps(
                    {
                        **result,
                        "expires_at": result["expires_at"].isoformat(),
                    },
                    indent=2,
                )
            )
            return

        hours, remainder = divmod(result["remaining_seconds"], 3600)
        minutes, _ = divmod(remainder, 60)
        self.stdout.write(
            self.style.SUCCESS(
                f"\n[VALID] Support access token for '{tenant.schema_name}' is VALID.\n"
                f"  Granted by:  {result['granted_by']}\n"
                f"  Expires in:  {hours}h {minutes}m "
                f"({result['expires_at']:%Y-%m-%d %H:%M:%S UTC})\n"
            )
        )

    def _revoke(self, tenant, options):
        try:
            revoke_support_token(
                tenant,
                reason=options["reason"].strip(),
                operator=options["operator"],
            )
        except ValueError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(
            self.style.SUCCESS(
                f"[REVOKED] Support access token for '{tenant.schema_name}' "
                "has been revoked."
            )
        )

    def _status(self, tenant, options):
        status = support_token_status(tenant)
        if options["json"]:
            self.stdout.write(
                json.dumps(
                    {
                        "tenant": status["tenant"],
                        "is_token_active": status["is_token_active"],
                        "expires_at": (
                            status["expires_at"].isoformat()
                            if status["expires_at"]
                            else None
                        ),
                        "granted_by": status["granted_by"],
                        "audit_logs": [
                            {
                                "timestamp": log.timestamp.isoformat(),
                                "action": log.action,
                                "operator": log.operator,
                                "detail": log.detail,
                            }
                            for log in status["audit_logs"]
                        ],
                    },
                    indent=2,
                )
            )
            return

        self.stdout.write(
            self.style.NOTICE(
                f"Support access status for '{tenant.schema_name}': "
                f"{'[ACTIVE]' if status['is_token_active'] else '[NO ACTIVE TOKEN]'}"
            )
        )
