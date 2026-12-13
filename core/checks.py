"""Deployment checks for background-job configuration.

The Render staging blueprint intentionally does not deploy a Celery worker or
Beat. That is safe only when the deployment knows which features are dormant.
These checks make the trade-off visible during ``manage.py check`` and deploys.
"""
from ipaddress import ip_address
from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error, Warning, register


@register()
def background_jobs_check(app_configs, **kwargs):
    """Warn when schedules are disabled and reject unsafe broker or SMS settings."""
    if getattr(settings, "BACKGROUND_JOBS_ENABLED", True):
        broker_url = str(getattr(settings, "CELERY_BROKER_URL", "") or "")
        try:
            hostname = urlsplit(broker_url).hostname
        except ValueError:
            hostname = None
        is_loopback = hostname == "localhost"
        if hostname:
            try:
                is_loopback = is_loopback or ip_address(hostname).is_loopback
            except ValueError:
                pass
        if not hostname or (
            is_loopback
            and not getattr(settings, "CELERY_ALLOW_LOOPBACK_BROKER", False)
        ):
            return [
                Error(
                    "Background jobs are enabled but the Celery broker URL is missing, invalid, or points to loopback.",
                    hint=(
                        "Set REDIS_URL to the reachable shared broker URL on the "
                        "web, worker, and Beat services."
                    ),
                    id="core.E006",
                )
            ]
        return []

    messages = [
        Warning(
            "Background jobs are disabled: SMS dispatch, overdue-exeat "
            "reminders, roll-call expiry, student ID export cleanup, and the "
            "SHS 3 academic-year phase-out will not run automatically. "
            "Tasks triggered by web requests may run inline when eager mode is enabled.",
            hint=(
                "Set BACKGROUND_JOBS_ENABLED=True and deploy a Celery worker "
                "and Beat, or enable CELERY_TASK_ALWAYS_EAGER for staging and "
                "run scheduled tasks manually."
            ),
            id="core.W003",
        )
    ]
    if getattr(settings, "SMS_ENABLED", False) and not getattr(
        settings, "CELERY_TASK_ALWAYS_EAGER", False
    ):
        messages.append(
            Error(
                "SMS_ENABLED=True but background jobs and eager task execution "
                "are disabled. Outbound SMS deliveries would remain queued "
                "indefinitely because no Celery worker is expected to run.",
                hint=(
                    "Disable SMS_ENABLED, enable CELERY_TASK_ALWAYS_EAGER for "
                    "staging, or enable background jobs and deploy a worker."
                ),
                id="core.E004",
            )
        )
    return messages


@register()
def tenant_database_host_check(app_configs, **kwargs):
    """Reject transaction-pooled hosts when schema-based tenancy is enabled."""
    if not getattr(settings, "TENANCY_ENABLED", False):
        return []

    database_host = str(
        settings.DATABASES.get("default", {}).get("HOST", "")
    ).lower()
    if "pooler" not in database_host:
        return []

    return [
        Error(
            "Schema-based tenancy cannot use a transaction-pooled database host.",
            hint=(
                "Set the default database HOST to the provider's direct/session "
                "endpoint before enabling TENANCY_ENABLED."
            ),
            id="core.E005",
        )
    ]
