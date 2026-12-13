"""Staff-owned scheduled report email subscriptions."""
from __future__ import annotations

from core.api.base import (
    APIError,
    NotFound,
    api_endpoint,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.forms import ScheduledReportEmailForm
from core.models import AuditEvent, ScheduledReportEmail
from core.permissions import REPORT_ROLES
from core.services.scheduled_reports import next_report_run


def _subscription_payload(subscription):
    return {
        "id": str(subscription.pk),
        "report_type": subscription.report_type,
        "report_type_display": subscription.get_report_type_display(),
        "frequency": subscription.frequency,
        "frequency_display": subscription.get_frequency_display(),
        "weekday": subscription.weekday,
        "weekday_display": subscription.get_weekday_display(),
        "send_at": subscription.send_at.strftime("%H:%M"),
        "file_format": subscription.file_format,
        "next_run_at": subscription.next_run_at.isoformat(),
        "last_sent_at": (
            subscription.last_sent_at.isoformat()
            if subscription.last_sent_at
            else None
        ),
        "last_error": subscription.last_error,
        "is_active": subscription.is_active,
        "created_at": subscription.created_at.isoformat(),
        "updated_at": subscription.updated_at.isoformat(),
    }


def _form_errors(form):
    return {
        field: [str(error) for error in errors]
        for field, errors in form.errors.items()
    }


@api_endpoint(
    ["GET", "POST"],
    roles=REPORT_ROLES,
    features=("insights_reporting",),
)
@idempotent
def scheduled_report_emails(request):
    if request.method == "GET":
        queryset = ScheduledReportEmail.objects.filter(user=request.api_user)
        items, pagination = paginate(request, queryset, _subscription_payload)
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    if "email" in payload:
        raise APIError(
            "validation_error",
            "Scheduled reports can only be sent to your staff account email.",
            fields={"email": ["A recipient address cannot be supplied."]},
        )
    if not request.api_user.email:
        raise APIError(
            "validation_error",
            "Add an email address to your staff account first.",
            fields={"email": ["A staff account email address is required."]},
        )

    form = ScheduledReportEmailForm(payload, user=request.api_user)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the scheduled report settings and try again.",
            fields=_form_errors(form),
        )

    cleaned = form.cleaned_data
    weekday = int(cleaned["weekday"])
    next_run_at = next_report_run(
        cleaned["frequency"],
        cleaned["send_at"],
        weekday,
    )
    subscription, created = ScheduledReportEmail.objects.get_or_create(
        user=request.api_user,
        report_type=cleaned["report_type"],
        frequency=cleaned["frequency"],
        defaults={
            "weekday": weekday,
            "send_at": cleaned["send_at"],
            "file_format": cleaned["file_format"],
            "next_run_at": next_run_at,
        },
    )
    if not created:
        subscription.weekday = weekday
        subscription.send_at = cleaned["send_at"]
        subscription.file_format = cleaned["file_format"]
        subscription.next_run_at = next_run_at
        subscription.last_error = ""
        subscription.is_active = True
        subscription.save(
            update_fields=(
                "weekday",
                "send_at",
                "file_format",
                "next_run_at",
                "last_error",
                "is_active",
                "updated_at",
            )
        )

    AuditEvent.record(
        actor=request.api_user,
        action=AuditEvent.Action.ADMIN_EDIT,
        summary=(
            "Scheduled report email subscription created."
            if created
            else "Scheduled report email subscription updated."
        ),
        target_type="ScheduledReportEmail",
        target_id=subscription.pk,
        metadata={
            "report": subscription.report_type,
            "frequency": subscription.frequency,
            "format": subscription.file_format,
        },
    )
    return success(
        request,
        _subscription_payload(subscription),
        status=201 if created else 200,
    )


@api_endpoint(
    ["POST"],
    roles=REPORT_ROLES,
    features=("insights_reporting",),
)
@idempotent
def deactivate_scheduled_report_email(request, subscription_id):
    subscription = ScheduledReportEmail.objects.filter(
        pk=subscription_id,
        user=request.api_user,
    ).first()
    if subscription is None:
        raise NotFound()

    subscription.is_active = False
    subscription.save(update_fields=("is_active", "updated_at"))
    AuditEvent.record(
        actor=request.api_user,
        action=AuditEvent.Action.ADMIN_EDIT,
        summary="Scheduled report email subscription deactivated.",
        target_type="ScheduledReportEmail",
        target_id=subscription.pk,
        metadata={"report": subscription.report_type},
    )
    return success(request, _subscription_payload(subscription))
