"""Run one scheduled Celery task immediately in eager mode."""

import logging

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger("core.tasks")


PERIODIC_JOBS = {
    "dispatch-queued-sms-deliveries": "dispatch_queued_sms_deliveries",
    "check-sms-quota-low": "check_sms_quota_low",
    "check-overdue-exeats-for-sms": "enqueue_overdue_exeat_reminders",
    "expire-unfinished-roll-calls": "expire_unfinished_roll_calls",
    "cleanup-expired-student-id-exports": "cleanup_expired_student_id_exports",
    "send-scheduled-report-emails": "send_scheduled_report_emails",
    "phase-out-shs3-students-after-academic-year": "phase_out_shs3_students",
    "send-daily-boarding-digest": "send_daily_boarding_digest",
    "backup-active-tenants": "backup_active_tenants",
    "dispatch-queued-whatsapp-deliveries": "dispatch_queued_whatsapp_deliveries",
    "reconcile-subscription-lifecycle": "reconcile_subscription_lifecycle",
    "platform-jobs": "process_platform_jobs",
    "platform-invoices-overdue": "platform_invoices_overdue",
}


class Command(BaseCommand):
    help = "Run one scheduled task immediately when Celery eager mode is enabled."

    def add_arguments(self, parser):
        parser.add_argument("job", choices=tuple(PERIODIC_JOBS))

    def handle(self, *args, **options):
        if options["job"] == "reconcile-subscription-lifecycle":
            from tenancy.services.lifecycle import (
                reconcile_all_subscription_lifecycle,
            )

            summary = reconcile_all_subscription_lifecycle()
            self.stdout.write(
                self.style.SUCCESS(
                    f"Scheduled job 'reconcile-subscription-lifecycle' "
                    f"completed with result: {summary}"
                )
            )
            return

        if options["job"] == "platform-invoices-overdue":
            from tenancy.services.invoicing import mark_overdue_invoices

            marked = mark_overdue_invoices()
            self.stdout.write(
                self.style.SUCCESS(
                    f"Scheduled job 'platform-invoices-overdue' "
                    f"completed with result: {marked}"
                )
            )
            return

        if options["job"] == "platform-jobs":
            from tenancy.services.jobs import process_platform_jobs

            processed = process_platform_jobs()
            self.stdout.write(
                self.style.SUCCESS(
                    f"Scheduled job 'platform-jobs' completed with result: {processed}"
                )
            )
            return

        if not settings.CELERY_TASK_ALWAYS_EAGER:
            raise CommandError(
                "Set CELERY_TASK_ALWAYS_EAGER=True before running a scheduled "
                "job without a Celery worker."
            )

        from core import tasks

        job_name = options["job"]
        task = getattr(tasks, PERIODIC_JOBS[job_name])
        result = task.apply_async()
        try:
            task_result = result.get(propagate=True)
        except Exception:
            logger.exception("Scheduled periodic job '%s' failed", job_name)
            raise
        self.stdout.write(
            self.style.SUCCESS(
                f"Scheduled job '{job_name}' completed with result: {task_result}"
            )
        )
