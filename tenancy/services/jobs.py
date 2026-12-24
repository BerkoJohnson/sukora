from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from tenancy.models import (
    OnboardingSession,
    OnboardingStatus,
    PlatformJob,
    PlatformJobStatus,
    Tenant,
)
from tenancy.services.audit import record_platform_event
from tenancy.services.backups import run_tenant_backup
from tenancy.services.onboarding import provision_onboarding_session

PROVISIONING_STEP = 5
PROVISION_JOB = "onboarding.provision"
BACKUP_JOB = "tenant.backup"
JOB_LABELS = {PROVISION_JOB: "School setup", BACKUP_JOB: "Backup"}
# A provisioning run that stops reporting for this long was interrupted.
STALLED_JOB_AFTER = timedelta(minutes=15)
# A backup reports nothing until it ends, and a large school takes a while.
STALLED_BACKUP_AFTER = timedelta(hours=2)
# Jobs start every minute, so a longer wait means the job runner has stopped.
WAITING_TOO_LONG_AFTER = timedelta(minutes=5)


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
    if job is None or job.status != PlatformJobStatus.RUNNING:
        return False
    limit = STALLED_BACKUP_AFTER if job.kind == BACKUP_JOB else STALLED_JOB_AFTER
    return job.updated_at < timezone.now() - limit


def job_waits_too_long(job: PlatformJob) -> bool:
    return (
        job.status == PlatformJobStatus.QUEUED
        and job.created_at < timezone.now() - WAITING_TOO_LONG_AFTER
    )


def job_can_retry(job: PlatformJob) -> bool:
    if job.kind not in JOB_LABELS or not (
        job_is_stalled(job)
        or job.status in {PlatformJobStatus.FAILED, PlatformJobStatus.CANCELLED}
    ):
        return False
    if job.kind == BACKUP_JOB:
        return True
    # A setup that was run again belongs to the newer job.
    session = OnboardingSession.objects.filter(job=job).first()
    return session is not None and can_queue_provisioning(session)


def _fail_stalled_job(job: PlatformJob) -> None:
    job.status = PlatformJobStatus.FAILED
    job.finished_at = timezone.now()
    job.log = "Stopped before it finished. A new run replaced it."
    job.save(update_fields=["status", "finished_at", "log", "updated_at"])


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
            _fail_stalled_job(session.job)
        session.job = create_platform_job(
            kind=PROVISION_JOB,
            payload={"onboarding_session_id": session.pk},
            tenant_schema=session.step_data["schema_name"],
            operator=operator,
        )
        session.status = OnboardingStatus.PROVISIONING
        session.current_step = PROVISIONING_STEP
        session.save(update_fields=["job", "status", "current_step", "updated_at"])
    return session


def queue_tenant_backup(tenant: Tenant, *, operator: str) -> PlatformJob:
    """Queue a backup, keeping to one at a time per school."""
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        for job in PlatformJob.objects.select_for_update().filter(
            kind=BACKUP_JOB,
            tenant_schema=tenant.schema_name,
            status__in=(PlatformJobStatus.QUEUED, PlatformJobStatus.RUNNING),
        ):
            if not job_is_stalled(job):
                raise ValueError("A backup of this school is already on its way.")
            _fail_stalled_job(job)
        job = create_platform_job(
            kind=BACKUP_JOB,
            payload={},
            tenant_schema=tenant.schema_name,
            operator=operator,
        )
        record_platform_event(
            action="tenant_backup_request",
            tenant_schema=tenant.schema_name,
            detail="Asked for a backup.",
            operator=operator,
            metadata={"job": job.pk},
        )
    return job


def cancel_platform_job(job: PlatformJob, *, operator: str) -> PlatformJob:
    """Cancel a job that has not started. A running job cannot be stopped."""
    with transaction.atomic():
        job = PlatformJob.objects.select_for_update().get(pk=job.pk)
        if job.status != PlatformJobStatus.QUEUED:
            raise ValueError("Only a job that has not started can be cancelled.")
        job.status = PlatformJobStatus.CANCELLED
        job.finished_at = timezone.now()
        job.log = f"Cancelled by {operator} before it started."
        job.save(update_fields=["status", "finished_at", "log", "updated_at"])
        OnboardingSession.objects.filter(job=job).update(
            status=OnboardingStatus.CANCELLED
        )
        record_platform_event(
            action="platform_job_cancel",
            tenant_schema=job.tenant_schema or "all",
            detail=f"Cancelled job {job.pk} ({JOB_LABELS.get(job.kind, job.kind)}).",
            operator=operator,
            metadata={"job": job.pk, "kind": job.kind},
        )
    return job


def retry_platform_job(job: PlatformJob, *, operator: str) -> PlatformJob:
    """Run a failed, cancelled or interrupted job again as a new job."""
    with transaction.atomic():
        job = PlatformJob.objects.select_for_update().get(pk=job.pk)
        if not job_can_retry(job):
            raise ValueError("This job cannot be run again.")
        if job.kind == BACKUP_JOB:
            tenant = Tenant.objects.filter(schema_name=job.tenant_schema).first()
            if tenant is None:
                raise ValueError("This school no longer exists.")
            new_job = queue_tenant_backup(tenant, operator=operator)
        else:
            session = OnboardingSession.objects.get(job=job)
            new_job = queue_onboarding_provision(session, operator=operator).job
        record_platform_event(
            action="platform_job_retry",
            tenant_schema=job.tenant_schema or "all",
            detail=(
                f"Ran job {job.pk} ({JOB_LABELS[job.kind]}) again "
                f"as job {new_job.pk}."
            ),
            operator=operator,
            metadata={"job": job.pk, "new_job": new_job.pk, "kind": job.kind},
        )
    return new_job


def _failure_reason(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return " ".join(error.messages)
    return f"{type(error).__name__}: {error}"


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
            if job.kind == BACKUP_JOB:
                run_tenant_backup(job.tenant_schema, operator=job.operator)
            elif job.kind == PROVISION_JOB:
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
            job.log = f"Failed: {_failure_reason(error)}"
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
