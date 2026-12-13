from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from tenancy.models import (
    OnboardingSession,
    OnboardingStatus,
    PlatformJob,
    PlatformJobStatus,
)
from tenancy.services.onboarding import provision_onboarding_session


def create_platform_job(
    *,
    kind: str,
    payload: dict,
    tenant_schema: str = "",
    operator: str = "cli",
) -> PlatformJob:
    return PlatformJob.objects.create(
        kind=kind,
        tenant_schema=tenant_schema,
        payload=payload,
        operator=operator,
    )


def process_platform_jobs(limit: int = 10) -> int:
    processed = 0
    jobs = list(
        PlatformJob.objects.filter(status=PlatformJobStatus.QUEUED).order_by(
            "created_at", "id"
        )[:limit]
    )
    for job in jobs:
        with transaction.atomic():
            job = PlatformJob.objects.select_for_update().get(pk=job.pk)
            if job.status != PlatformJobStatus.QUEUED:
                continue
            job.status = PlatformJobStatus.RUNNING
            job.started_at = timezone.now()
            job.progress = 5
            job.log = "Starting platform job."
            job.save(update_fields=["status", "started_at", "progress", "log", "updated_at"])

        try:
            if job.kind == "onboarding.provision":
                session_id = job.payload.get("onboarding_session_id")
                session = OnboardingSession.objects.select_related("tenant").get(
                    pk=session_id
                )
                provision_onboarding_session(session, operator=job.operator)
                session.status = OnboardingStatus.IN_PROGRESS
                session.current_step = 6
                session.completed_step = max(session.completed_step, 5)
                session.save(
                    update_fields=[
                        "status",
                        "current_step",
                        "completed_step",
                        "updated_at",
                    ]
                )
            else:
                raise ValidationError(f"Unknown platform job kind: {job.kind}")
        except Exception as error:
            job.status = PlatformJobStatus.FAILED
            job.progress = 100
            job.finished_at = timezone.now()
            job.log = f"Failed: {type(error).__name__}: {error}"
            job.save(
                update_fields=[
                    "status",
                    "progress",
                    "finished_at",
                    "log",
                    "updated_at",
                ]
            )
            OnboardingSession.objects.filter(job=job).update(
                status=OnboardingStatus.CANCELLED
            )
        else:
            job.status = PlatformJobStatus.SUCCEEDED
            job.progress = 100
            job.finished_at = timezone.now()
            job.log = "Platform job completed successfully."
            job.save(
                update_fields=[
                    "status",
                    "progress",
                    "finished_at",
                    "log",
                    "updated_at",
                ]
            )
        processed += 1
    return processed
