"""Progress every student into the next academic year.

This command wraps :func:`core.services.student_progression.execute_academic_year_rollover`
with tenant selection, validation, a safe dry-run, and an optional activation
of the target academic year.
"""

from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import AcademicYear, Student
from core.services.student_progression import (
    enrolled_headcounts,
    execute_academic_year_rollover,
)
from tenancy.management.commands._school_setup import (
    format_validation_error,
    tenant_context,
    validate_tenant_mode,
)


def _uuid_or_none(value):
    try:
        return UUID(str(value))
    except (AttributeError, TypeError, ValueError):
        return None


def _resolve_year(value, label):
    text = str(value or "").strip()
    if not text:
        raise CommandError(f"{label} is required.")

    year_id = _uuid_or_none(text)
    if year_id is not None:
        year = AcademicYear.objects.filter(pk=year_id).first()
        if year is not None:
            return year

    matches = list(AcademicYear.objects.filter(name__iexact=text)[:2])
    if not matches:
        matches = list(AcademicYear.objects.filter(name__istartswith=text)[:2])
    if not matches and "/" in text:
        try:
            start_year, end_year = (int(part) for part in text.split("/", 1))
        except (TypeError, ValueError):
            pass
        else:
            matches = list(
                AcademicYear.objects.filter(
                    start_date__year=start_year,
                    end_date__year=end_year,
                )[:2]
            )
    if not matches:
        raise CommandError(f"{label} '{text}' was not found in this school.")
    if len(matches) > 1:
        raise CommandError(
            f"More than one academic year matches '{text}'; use the year ID."
        )
    return matches[0]


def _activate_year(year):
    """Make ``year`` current, demoting every other year in one transaction."""

    with transaction.atomic():
        AcademicYear.objects.select_for_update().order_by("pk").values_list(
            "pk", flat=True
        )
        for other in AcademicYear.objects.filter(is_current=True).exclude(pk=year.pk):
            other.is_current = False
            other.save(update_fields=["is_current", "updated_at"])
        if not year.is_current:
            year.is_current = True
            year.save(update_fields=["is_current", "updated_at"])


class Command(BaseCommand):
    help = (
        "Promote every class one year, complete final-year students, and "
        "optionally roll the active academic year forward."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--schema",
            help="Tenant schema name (required when TENANCY_ENABLED=True).",
        )
        parser.add_argument(
            "--current-year",
            help=(
                "Academic year to roll over (name or ID). Defaults to the "
                "currently active academic year."
            ),
        )
        parser.add_argument(
            "--target-year",
            help=(
                "Destination academic year (name or ID). Defaults to the next "
                "year by start date."
            ),
        )
        parser.add_argument(
            "--actor",
            help="Username of the staff member performing the rollover (audit only).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Run the full simulation and roll everything back.",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Persist the progression and mark the current year as completed.",
        )
        parser.add_argument(
            "--keep-current-year",
            action="store_true",
            help="Do not make the target academic year current after a commit.",
        )

    def handle(self, *args, **options):
        if options["dry_run"] and options["commit"]:
            raise CommandError("Choose either --dry-run or --commit, not both.")

        schema = validate_tenant_mode(options.get("schema"))
        dry_run = not options["commit"]

        with tenant_context(schema):
            current_year = (
                _resolve_year(options["current_year"], "Academic year")
                if options.get("current_year")
                else AcademicYear.objects.filter(is_current=True).first()
            )
            if current_year is None:
                raise CommandError(
                    "No academic year is currently active. Pass --current-year."
                )

            target_year = (
                _resolve_year(options["target_year"], "Target academic year")
                if options.get("target_year")
                else AcademicYear.objects.filter(
                    start_date__gt=current_year.start_date
                )
                .order_by("start_date")
                .first()
            )
            if target_year is None:
                raise CommandError(
                    "No later academic year exists. Create the target year or "
                    "pass --target-year."
                )
            if target_year.pk == current_year.pk:
                raise CommandError(
                    "The target academic year must be different from the current one."
                )

            actor = None
            if options.get("actor"):
                from django.contrib.auth import get_user_model

                actor = get_user_model().objects.filter(
                    username=options["actor"]
                ).first()
                if actor is None:
                    raise CommandError(
                        f"Staff user '{options['actor']}' was not found."
                    )

            self.stdout.write("")
            self.stdout.write(
                self.style.HTTP_INFO(
                    f"Academic year rollover: {current_year.name} -> {target_year.name}"
                )
            )
            self._write_headcounts(current_year)

            try:
                report = execute_academic_year_rollover(
                    current_year=current_year,
                    next_year=target_year,
                    actor=actor,
                    dry_run=dry_run,
                )
            except (ValidationError, ValueError) as error:
                raise CommandError(format_validation_error(error)) from error

            if not dry_run and not options["keep_current_year"]:
                _activate_year(target_year)

        self.stdout.write("")
        for label, count in report["completed"].items():
            self.stdout.write(f"{label} completed: {count}")
        for step, count in report["promoted"].items():
            self.stdout.write(f"{step} promoted: {count}")
        if not report["completed"] and not report["promoted"]:
            self.stdout.write("No students were promoted or completed.")
        if report["already_placed"]:
            self.stdout.write(
                f"Already placed for {target_year.name}: {report['already_placed']}"
            )
        if report["unmatched_enrolled"]:
            self.stdout.write(
                self.style.WARNING(
                    f"{report['unmatched_enrolled']} enrolled student(s) were not "
                    "moved because their class or its level is not set."
                )
            )
        if report["classes_created"]:
            self.stdout.write(
                "Classes created: " + ", ".join(report["classes_created"])
            )
        if report["errors"]:
            for error in report["errors"]:
                self.stdout.write(self.style.ERROR(f"Warning: {error}"))

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    "\nDry run complete. No records were changed. "
                    "Re-run with --commit to apply the rollover."
                )
            )
        else:
            activation = (
                " The target academic year is now current."
                if not options["keep_current_year"]
                else ""
            )
            self.stdout.write(
                self.style.SUCCESS(f"\nRollover committed.{activation}")
            )

    def _write_headcounts(self, current_year):
        enrolled = Student.objects.filter(
            status=Student.EnrollmentStatus.ENROLLED
        )
        unassigned = enrolled.filter(class_group__isnull=True).count()
        counts = enrolled_headcounts()
        self.stdout.write(
            "Enrolled headcount: "
            + (", ".join(f"{label}={n}" for label, n in counts.items()) or "none")
        )
        if unassigned:
            self.stdout.write(
                self.style.WARNING(
                    f"{unassigned} enrolled student(s) have no class group and "
                    "will not be progressed."
                )
            )
        if current_year.students_phased_out_at:
            self.stdout.write(
                self.style.WARNING(
                    "This academic year has already completed a rollover. "
                    "The command will refuse to run it again."
                )
            )
