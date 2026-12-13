from io import StringIO
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings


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
