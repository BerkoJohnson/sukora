from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from platform_console.decorators import platform_owner_required, platform_required
from platform_console.views.activity import filter_query
from tenancy.models import PlatformJob, PlatformJobStatus, Tenant
from tenancy.services.jobs import (
    JOB_LABELS,
    cancel_platform_job,
    job_can_retry,
    job_is_stalled,
    job_waits_too_long,
    retry_platform_job,
)

PAGE_SIZE = 25


def describe_jobs(jobs):
    """Add what a page needs to know to show each job and its buttons."""
    jobs = list(jobs)
    schools = dict(
        Tenant.objects.filter(
            schema_name__in={job.tenant_schema for job in jobs}
        ).values_list("schema_name", "name")
    )
    for job in jobs:
        job.label = JOB_LABELS.get(job.kind, job.kind)
        job.school_name = schools.get(job.tenant_schema, "")
        job.is_stalled = job_is_stalled(job)
        job.waits_too_long = job_waits_too_long(job)
        job.can_cancel = job.status == PlatformJobStatus.QUEUED
        job.can_retry = job_can_retry(job)
    return jobs


@platform_required
def job_list(request):
    status = request.GET.get("status", "")
    if status not in PlatformJobStatus.values:
        status = ""
    counts = dict(
        PlatformJob.objects.order_by().values_list("status").annotate(Count("pk"))
    )
    jobs = PlatformJob.objects.all()
    if status:
        jobs = jobs.filter(status=status)
    page = Paginator(jobs, PAGE_SIZE).get_page(request.GET.get("page"))
    oldest_waiting = (
        PlatformJob.objects.filter(status=PlatformJobStatus.QUEUED)
        .order_by("created_at")
        .first()
    )
    return render(
        request,
        "platform_console/jobs/list.html",
        {
            "page": page,
            "list_url": reverse("platform_console:job_list"),
            "jobs": describe_jobs(page.object_list),
            "selected_status": status,
            "filter_query": filter_query(request),
            "status_filters": [("", "All", sum(counts.values()))]
            + [
                (value, label, counts.get(value, 0))
                for value, label in PlatformJobStatus.choices
            ],
            "runner_looks_stopped": bool(
                oldest_waiting
                and job_waits_too_long(oldest_waiting)
                and not PlatformJob.objects.filter(
                    status=PlatformJobStatus.RUNNING
                ).exists()
            ),
            "jobs_are_moving": bool(
                counts.get(PlatformJobStatus.QUEUED)
                or counts.get(PlatformJobStatus.RUNNING)
            ),
            "platform_page_heading": "Jobs",
            "show_console_shell": True,
        },
    )


def _back(request):
    """Return to the page the button was on."""
    target = request.POST.get("next") or ""
    if target.startswith("/") and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(target)
    return redirect(reverse("platform_console:job_list"))


@require_POST
@platform_owner_required
def job_cancel(request, job_id):
    job = get_object_or_404(PlatformJob, pk=job_id)
    try:
        cancel_platform_job(job, operator=request.user.get_username())
        messages.success(request, "Job cancelled.")
    except ValueError as error:
        messages.error(request, str(error))
    return _back(request)


@require_POST
@platform_owner_required
def job_retry(request, job_id):
    job = get_object_or_404(PlatformJob, pk=job_id)
    try:
        retry_platform_job(job, operator=request.user.get_username())
        messages.success(request, "The job will run again within a minute or so.")
    except ValueError as error:
        messages.error(request, str(error))
    return _back(request)
