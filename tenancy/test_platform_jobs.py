from unittest.mock import patch

from django.test import TestCase

from tenancy.models import (
    OnboardingSession,
    OnboardingStatus,
    PlatformJob,
    PlatformJobStatus,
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
