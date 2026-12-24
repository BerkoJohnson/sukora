"""Public student-card pass status and movement-concern reporting."""
from __future__ import annotations

from django.conf import settings
from django.views.decorators.cache import never_cache

from core.api.base import APIError, api_endpoint, parse_json, success
from core.forms import MovementConcernReportForm
from core.models import MovementConcernReport, Student
from core.services.public_student_pass import public_student_pass_state
from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from tenancy.entitlements import feature_enabled


def _enforce_report_rate_limit(request):
    try:
        rate_limited = is_rate_limited(
            "public-report",
            client_ip(request),
            settings.PUBLIC_REPORT_RATE_LIMIT,
            settings.PUBLIC_REPORT_RATE_WINDOW,
        )
    except RateLimitUnavailable as error:
        raise APIError(
            "rate_limit_unavailable",
            "Report submission is temporarily unavailable. Please try again.",
            status=503,
        ) from error
    if rate_limited:
        raise APIError(
            "rate_limited",
            "Too many reports submitted from this device. Please try again later.",
            status=429,
            headers={"Retry-After": str(settings.PUBLIC_REPORT_RATE_WINDOW)},
        )


@never_cache
@api_endpoint(
    ["GET", "POST"],
    auth=False,
)
def public_student_pass(request, token):
    if not feature_enabled("student_id_cards"):
        raise APIError(
            "feature_unavailable",
            "This school's subscription does not include student ID cards.",
            status=403,
        )

    student = Student.objects.filter(public_token=token).first()
    if (
        student is None
        or student.public_token_expired
        or not student.uses_secondary_records
    ):
        raise APIError(
            "not_found",
            "This student pass is not available.",
            status=404,
        )
    pass_state = public_student_pass_state(student)

    if request.method == "GET":
        response = success(
            request,
            {
                "movement_authorized": pass_state.movement_authorized,
                "approved_exeat_active": pass_state.exeat is not None,
                "departure_recorded": pass_state.departure_recorded,
                "pass_expired": pass_state.pass_expired,
            },
        )
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    _enforce_report_rate_limit(request)
    payload = parse_json(request)
    unexpected = set(payload) - {"details"}
    if unexpected:
        raise APIError(
            "validation_error",
            "Only the report details may be submitted.",
            fields={
                field: ["This field is not accepted."]
                for field in sorted(unexpected)
            },
        )
    form = MovementConcernReportForm(payload)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the movement concern report and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    report = MovementConcernReport.objects.create(
        student=student,
        exeat=pass_state.exeat,
        details=form.cleaned_data["details"],
    )
    response = success(
        request,
        {
            "submitted": True,
            "status": report.status,
        },
        status=201,
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
