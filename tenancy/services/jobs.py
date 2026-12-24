from datetime import timedelta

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

PROVISIONING_STEP = 5
# A provisioning run that stops reporting for this long was interrupted.
STALLED_JOB_AFTER = timedelta(minutes=15)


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


def job_is_stalled(job: PlatformJob | None) -> bool:
    return (
        job is not None
        and job.status == PlatformJobStatus.RUNNING
        and job.updated_at < timezone.now() - STALLED_JOB_AFTER
    )


def can_queue_provisioning(session: OnboardingSession) -> bool:
    """A school may be set up once; only a failed or interrupted run may repeat."""
    if session.completed_step >= PROVISIONING_STEP:
        return False
    job = session.job
    return (
        job is None
        or job_is_stalled(job)
        or job.status in {PlatformJobStatus.FAILED, PlatformJobStatus.CANCELLED}
    )


def queue_onboarding_provision(
    session: OnboardingSession, *, operator: str
) -> OnboardingSession:
    """Queue the school's setup, refusing a second run of the same setup."""
    with transaction.atomic():
        session = OnboardingSession.objects.select_for_update().get(pk=session.pk)
        if not can_queue_provisioning(session):
            raise ValueError("This school's setup has already been queued.")
        if job_is_stalled(session.job):
            session.job.status = PlatformJobStatus.FAILED
            session.job.finished_at = timezone.now()
            session.job.log = "Stopped before it finished. A new run replaced it."
            session.job.save(
                update_fields=["status", "finished_at", "log", "updated_at"]
            )
        session.job = create_platform_job(
            kind="onboarding.provision",
            payload={"onboarding_session_id": session.pk},
            tenant_schema=session.step_data["schema_name"],
            operator=operator,
        )
        session.status = OnboardingStatus.PROVISIONING
        session.current_step = PROVISIONING_STEP
        session.save(update_fields=["job", "status", "current_step", "updated_at"])
    return session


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
