from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import SMSDelivery


@override_settings(TENANCY_ENABLED=False)
class RetryStuckSMSCommandTests(TestCase):
    def create_stuck_delivery(self, status=SMSDelivery.Status.QUEUED):
        delivery = SMSDelivery.objects.create(
            event_type=SMSDelivery.EventType.REQUESTED,
            phone_number="+233240000001",
            message="Test message",
            dedupe_key="retry-stuck-sms-command-test",
            status=status,
            scheduled_for=timezone.now() - timedelta(minutes=20),
        )
        SMSDelivery.objects.filter(pk=delivery.pk).update(
            created_at=timezone.now() - timedelta(minutes=20)
        )
        return delivery

    @patch("core.tasks.send_sms_delivery_task.apply_async")
    def test_command_requeues_stuck_delivery(self, apply_async):
        delivery = self.create_stuck_delivery()
        output = StringIO()

        call_command("retry_stuck_sms", stdout=output)

        apply_async.assert_called_once_with(args=[str(delivery.pk)])
        self.assertIn("1 re-queued, 0 failed", output.getvalue())

    @patch("core.tasks.send_sms_delivery_task.apply_async")
    def test_command_requeues_queue_failed_delivery(self, apply_async):
        delivery = self.create_stuck_delivery(
            status=SMSDelivery.Status.QUEUE_FAILED
        )
        delivery.last_error = "Queue dispatch failed"
        delivery.save(update_fields=["last_error", "updated_at"])
        output = StringIO()

        call_command("retry_stuck_sms", stdout=output)

        delivery.refresh_from_db()
        self.assertEqual(delivery.status, SMSDelivery.Status.QUEUED)
        self.assertEqual(delivery.last_error, "")
        apply_async.assert_called_once_with(args=[str(delivery.pk)])

    @patch("core.tasks.send_sms_delivery_task.apply_async")
    def test_dry_run_does_not_enqueue_delivery(self, apply_async):
        self.create_stuck_delivery()
        output = StringIO()

        call_command("retry_stuck_sms", dry_run=True, stdout=output)

        apply_async.assert_not_called()
        self.assertIn("Dry run", output.getvalue())

    @patch(
        "core.tasks.send_sms_delivery_task.apply_async",
        side_effect=RuntimeError("broker unavailable"),
    )
    def test_command_reports_broker_failure(self, apply_async):
        delivery = self.create_stuck_delivery()
        errors = StringIO()

        with self.assertRaisesMessage(
            CommandError,
            "1 SMS delivery(s) could not be re-queued.",
        ):
            call_command("retry_stuck_sms", stderr=errors)

        apply_async.assert_called_once()
        self.assertIn("broker unavailable", errors.getvalue())
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, SMSDelivery.Status.QUEUE_FAILED)
