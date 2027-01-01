from datetime import timedelta
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from django_pgschemas.schema import activate_public

from core.tasks import process_platform_jobs as process_platform_jobs_task
from tenancy.models import (
    OnboardingSession,
    OnboardingStatus,
    PlatformJob,
    PlatformJobStatus,
    Tenant,
    TenantSubscription,
)
from tenancy.services.jobs import process_platform_jobs


class PlatformJobTests(TestCase):
    def test_queued_job_is_processed_and_marked_succeeded(self):
        session = OnboardingSession.objects.create(operator="platform-owner")
        job = PlatformJob.objects.create(
            kind="onboarding.provision",
            tenant_schema="north_senior_high",
            payload={"onboarding_session_id": session.pk},
            operator="platform-owner",
        )
        session.job = job
        session.save(update_fields=["job"])

        with patch(
            "tenancy.services.jobs.provision_onboarding_session"
        ) as provision:
            processed = process_platform_jobs(limit=10)

        provision.assert_called_once()
        job.refresh_from_db()
        session.refresh_from_db()
        self.assertEqual(processed, 1)
        self.assertEqual(job.status, PlatformJobStatus.SUCCEEDED)
        self.assertEqual(job.progress, 100)
        self.assertEqual(session.status, OnboardingStatus.IN_PROGRESS)
        self.assertEqual(session.completed_step, 5)
        self.assertEqual(session.current_step, 6)

    def test_celery_task_processes_queued_jobs(self):
        job = PlatformJob.objects.create(kind="unknown.kind")

        self.assertEqual(process_platform_jobs_task(), 1)

        job.refresh_from_db()
        self.assertEqual(job.status, PlatformJobStatus.FAILED)
        self.assertIn("Unknown platform job kind", job.log)


class SubscriptionLifecycleJobTests(TestCase):
    def test_job_moves_an_ended_subscription_into_its_grace_period(self):
        # Building the school's schema leaves it active for the tests that follow.
        self.addCleanup(activate_public)
        tenant = Tenant.objects.create(
            name="Ended Subscription School",
            schema_name="ended_subscription_school",
        )
        subscription = TenantSubscription.objects.create(
            tenant=tenant,
            subscription_end=timezone.localdate() - timedelta(days=1),
        )

        call_command("run_periodic_job", "reconcile-subscription-lifecycle", verbosity=0)

        subscription.refresh_from_db()
        self.assertEqual(subscription.lifecycle_status, "grace")
