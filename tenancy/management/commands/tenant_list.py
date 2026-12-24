"""
Management command to list and inspect school tenants on the Eden Platform.

Provides inventory visibility across all tenants, with status filtering,
plan tier display, primary domain routing resolution, and student headcounts.

Usage:
    python manage.py tenant_list
    python manage.py tenant_list --all
    python manage.py tenant_list --active
    python manage.py tenant_list --inactive
    python manage.py tenant_list --plan=standard
    python manage.py tenant_list --json
"""

import json
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from tenancy.models import PlanTier, Tenant
from tenancy.services.tenants import (
    get_tenant_directory,
    get_tenant_student_count,
)


class Command(BaseCommand):
    """List and inspect all registered school tenants on the platform."""

    help = (
        "List and inspect school tenants registered on the Eden Platform, "
        "with filters for status (--active, --inactive), plan tier (--plan), "
        "and machine-readable JSON output (--json)."
    )

    def add_arguments(self, parser):
        """Register CLI options and filters for tenant listing."""
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            "--all",
            action="store_true",
            default=True,
            help="List all registered tenants (default).",
        )
        group.add_argument(
            "--active",
            action="store_true",
            help="Filter to active tenants only.",
        )
        group.add_argument(
            "--inactive",
            action="store_true",
            help="Filter to inactive tenants only.",
        )
        parser.add_argument(
            "--plan",
            type=str,
            choices=[choice.value for choice in PlanTier],
            help="Filter by subscription plan tier (free, starter, growth, standard, premium, pilot, enterprise).",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="Output data as structured JSON instead of formatted text.",
        )
        parser.add_argument(
            "--operator",
            type=str,
            default="cli",
            help="Identifier of the operator running the command (recorded in audit log).",
        )

    def handle(self, *args, **options):
        """Execute tenant inventory query and render output."""
        try:
            result = get_tenant_directory(
                status=(
                    "active"
                    if options.get("active")
                    else "inactive"
                    if options.get("inactive")
                    else "all"
                ),
                plan=options.get("plan"),
                operator=options.get("operator", "cli"),
            )
        except RuntimeError as error:
            raise CommandError(str(error)) from error

        tenants_data = [
            {
                key: row[key]
                for key in (
                    "schema_name",
                    "name",
                    "primary_domain",
                    "plan_tier",
                    "plan_display",
                    "is_active",
                    "enrolled_students",
                    "created_at",
                )
            }
            for row in result["tenants"]
        ]

        # 4. Output either JSON or Rich Text
        if options.get("json"):
            payload = {
                "filter": result["filter"],
                "total_tenants": result["total_tenants"],
                "active_tenants": result["active_tenants"],
                "inactive_tenants": result["inactive_tenants"],
                "pilot_tenants": result["pilot_tenants"],
                "total_enrolled_students": result["total_enrolled_students"],
                "tenants": tenants_data,
                "generated_at": timezone.now().isoformat(),
            }
            self.stdout.write(json.dumps(payload, indent=2))
        else:
            self._print_rich_table(
                tenants_data=tenants_data,
                filter_label=result["filter"],
                active_count=result["active_tenants"],
                inactive_count=result["inactive_tenants"],
                pilot_count=result["pilot_tenants"],
                total_enrolled=result["total_enrolled_students"],
            )

    def _get_student_count(self, tenant: Tenant) -> Optional[int]:
        """
        Safely count enrolled students in the tenant's schema.

        Args:
            tenant: Tenant instance whose PostgreSQL schema is queried.

        Returns:
            int: Number of enrolled students, or None if the schema has not been migrated.
        """
        return get_tenant_student_count(tenant)

    def _print_rich_table(
        self,
        *,
        tenants_data: List[Dict[str, Any]],
        filter_label: str,
        active_count: int,
        inactive_count: int,
        pilot_count: int,
        total_enrolled: int,
    ):
        """Render colorized table to stdout with safe Windows-compatible characters."""
        header_line = "=" * 105
        sep_line = "-" * 105

        self.stdout.write(self.style.NOTICE("+" + header_line + "+"))
        self.stdout.write(
            self.style.NOTICE("|  ")
            + self.style.SUCCESS("EDEN SYS -- REGISTERED SCHOOL TENANTS")
            + self.style.NOTICE(f"{' ':>68}|")
        )
        platform_status = self.style.SUCCESS("Active")
        filter_str = f"|  Filter: {filter_label:<32} | Platform: "
        self.stdout.write(
            self.style.NOTICE(filter_str)
            + platform_status
            + self.style.NOTICE(f"{' ':>51}|")
        )
        self.stdout.write(self.style.NOTICE("+" + header_line + "+"))
        self.stdout.write("")

        col_fmt = "{:<16} {:<26} {:<28} {:<11} {:<10} {:<10}"
        self.stdout.write(
            self.style.SQL_FIELD(
                col_fmt.format(
                    "Schema", "School Name", "Primary Domain", "Plan", "Students", "Status"
                )
            )
        )
        self.stdout.write(sep_line)

        if not tenants_data:
            self.stdout.write(
                self.style.WARNING("No school tenants match the specified criteria.")
            )
        else:
            for item in tenants_data:
                schema_name = item["schema_name"]
                name = item["name"][:25]
                domain = item["primary_domain"][:27]
                plan = item["plan_tier"]

                students_val = (
                    f"{item['enrolled_students']:,}"
                    if item["enrolled_students"] is not None
                    else "-"
                )

                if item["is_active"]:
                    status_str = self.style.SUCCESS("[ACTIVE]")
                else:
                    status_str = self.style.ERROR("[INACTIVE]")

                if plan == "pilot":
                    plan_str = self.style.NOTICE("pilot")
                elif plan in ("premium", "enterprise"):
                    plan_str = self.style.SQL_KEYWORD(plan)
                else:
                    plan_str = plan

                row = f"{schema_name:<16} {name:<26} {domain:<28} {plan_str:<20} {students_val:<10} {status_str}"
                self.stdout.write(row)

        self.stdout.write(sep_line)

        totals_row = f"TOTALS          {len(tenants_data)} registered schools"
        self.stdout.write(
            f"{totals_row:<81} {self.style.SUCCESS(f'{total_enrolled:,} students')}"
        )
        self.stdout.write("")
        self.stdout.write(
            f"Platform Summary: {self.style.SUCCESS(f'{active_count} active')}  |  "
            f"{self.style.ERROR(f'{inactive_count} inactive')}  |  "
            f"{self.style.NOTICE(f'{pilot_count} pilot agreement(s)')}"
        )
        self.stdout.write(
            f"Generated: {timezone.now():%Y-%m-%d %H:%M:%S UTC}\n"
        )
