from io import StringIO
from unittest.mock import Mock, patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils.module_loading import import_string

from core.management.commands.run_periodic_job import PERIODIC_JOBS


class RunPeriodicJobCommandTests(SimpleTestCase):
    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_requires_eager_mode(self):
        with self.assertRaisesMessage(CommandError, "CELERY_TASK_ALWAYS_EAGER=True"):
            call_command("run_periodic_job", "expire-unfinished-roll-calls")

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    @patch("core.tasks.expire_unfinished_roll_calls.apply_async")
    def test_runs_only_the_selected_job_and_reports_its_result(self, apply_async):
        task_result = Mock()
        task_result.get.return_value = 3
        apply_async.return_value = task_result
        output = StringIO()

        call_command(
            "run_periodic_job",
            "expire-unfinished-roll-calls",
            stdout=output,
        )

        apply_async.assert_called_once_with()
        task_result.get.assert_called_once_with(propagate=True)
        self.assertIn("completed with result: 3", output.getvalue())

class PeriodicTaskScheduleTests(SimpleTestCase):
    def test_every_scheduled_task_exists_and_can_be_run_by_hand(self):
        for job_name, entry in settings.PERIODIC_TASK_SCHEDULE.items():
            with self.subTest(job=job_name):
                self.assertTrue(callable(import_string(entry["task"])))
                self.assertIn(job_name, PERIODIC_JOBS)

    def test_platform_jobs_and_subscriptions_are_scheduled(self):
        self.assertIn("platform-jobs", settings.PERIODIC_TASK_SCHEDULE)
        self.assertIn(
            "reconcile-subscription-lifecycle", settings.PERIODIC_TASK_SCHEDULE
        )


class PlatformPeriodicJobTests(TestCase):
    def test_platform_wide_jobs_run_without_mocks(self):
        for job_name in (
            "reconcile-subscription-lifecycle",
            "platform-jobs",
            "platform-invoices-overdue",
        ):
            with self.subTest(job=job_name):
                output = StringIO()
                call_command("run_periodic_job", job_name, stdout=output)
                self.assertIn("completed with result: 0", output.getvalue())
