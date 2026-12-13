r"""Management command to manually retry SMS deliveries stuck in QUEUED state.

When Celery is down, SMS deliveries remain in the database as QUEUED but the
transaction.on_commit hook that triggers the actual task fails. This command
re-queues those stuck deliveries so they are sent once the broker is back online.

Usage:
    .\.venv\Scripts\python.exe .\manage.py retry_stuck_sms --settings=schoolsystem.settings.test
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone
from tenancy.models import Tenant


class Command(BaseCommand):
    help = "Re-queue SMS deliveries stuck in QUEUED state after Celery downtime"

    def add_arguments(self, parser):
        parser.add_argument(
            "--schema",
            default=None,
            help="Tenant schema name (required when TENANCY_ENABLED=True).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be retried without re-queuing.",
        )
        parser.add_argument(
            "--minutes",
            type=int,
            default=15,
            help="Age in minutes; deliveries older than this will be re-queued (default: 15).",
        )

    def handle(self, *args, **options):
        schema = options.get("schema")
        if settings.TENANCY_ENABLED and not schema:
            raise CommandError(
                "TENANCY_ENABLED is True; pass --schema to select the school."
            )
        if schema and not settings.TENANCY_ENABLED:
            raise CommandError(
                "--schema can only be used when TENANCY_ENABLED=True."
            )

        if schema:
            tenant = Tenant.objects.filter(schema_name=schema, is_active=True).first()
            if tenant is None:
                raise CommandError(f"Tenant schema '{schema}' was not found.")
            with tenant:
                self._process_stuck_sms(options, tenant_schema=schema)
        else:
            self._process_stuck_sms(options)

    def _process_stuck_sms(self, options, tenant_schema=None):
        from core.models import SMSDelivery
        from core.tasks import send_sms_delivery_task

        dry_run = options["dry_run"]
        minutes = options["minutes"]
        if minutes < 0:
            raise CommandError("--minutes must be zero or greater.")

        now = timezone.now()
        delivery_qs = SMSDelivery.objects.filter(
            status__in=(
                SMSDelivery.Status.QUEUED,
                SMSDelivery.Status.QUEUE_FAILED,
            ),
            created_at__lte=now - timedelta(minutes=minutes),
        ).filter(
            Q(scheduled_for__isnull=True) | Q(scheduled_for__lte=now)
        )

        count = delivery_qs.count()
        if count == 0:
            self.stdout.write(self.style.SUCCESS("No stuck SMS deliveries found."))
            return

        self.stdout.write(f"Found {count} stuck SMS delivery(s).")

        if dry_run:
            self.stdout.write("Dry run — no changes made.")
            return

        delivery_qs.update(
            status=SMSDelivery.Status.QUEUED,
            last_error="",
            scheduled_for=now,
            updated_at=now,
        )

        success = 0
        failed = 0
        for delivery in delivery_qs.iterator(chunk_size=100):
            try:
                if tenant_schema:
                    send_sms_delivery_task.apply_async(
                        args=[str(delivery.pk)],
                        kwargs={"tenant_schema": tenant_schema},
                    )
                else:
                    send_sms_delivery_task.apply_async(args=[str(delivery.pk)])
            except Exception as error:
                SMSDelivery.objects.filter(pk=delivery.pk).update(
                    status=SMSDelivery.Status.QUEUE_FAILED,
                    last_error=f"Broker dispatch failed: {type(error).__name__}: {str(error)[:500]}",
                    updated_at=timezone.now(),
                )
                self.stderr.write(
                    self.style.ERROR(
                        f"Failed to re-queue delivery {delivery.pk}: {error}"
                    )
                )
                failed += 1
            else:
                success += 1

        summary = f"Stuck SMS recovery complete: {success} re-queued, {failed} failed."
        if failed:
            self.stderr.write(self.style.ERROR(summary))
            raise CommandError(f"{failed} SMS delivery(s) could not be re-queued.")
        self.stdout.write(self.style.SUCCESS(summary))