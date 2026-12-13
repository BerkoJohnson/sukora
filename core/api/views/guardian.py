"""Public, single-use guardian consent endpoint for exeat requests."""
from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.views.decorators.cache import never_cache

from core.api.base import APIError, api_endpoint, parse_json, success
from core.models import Exeat
from core.services.guardian_decisions import (
    LINK_ANSWERED,
    LINK_CLOSED,
    LINK_EXPIRED,
    LINK_LIVE,
    GuardianDecisionError,
    decision_link_status,
    record_guardian_decision,
    resolve_decision_link,
)
from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from tenancy.entitlements import feature_enabled


_UNAVAILABLE_STATUS = {
    LINK_ANSWERED: 410,
    LINK_CLOSED: 410,
    LINK_EXPIRED: 410,
}


def _enforce_decision_rate_limit(request):
    try:
        rate_limited = is_rate_limited(
            "guardian-decision",
            client_ip(request),
            settings.GUARDIAN_DECISION_RATE_LIMIT,
            settings.GUARDIAN_DECISION_RATE_WINDOW,
        )
    except RateLimitUnavailable as error:
        raise APIError(
            "rate_limit_unavailable",
            "Guardian decisions are temporarily unavailable. Please try again.",
            status=503,
        ) from error
    if rate_limited:
        raise APIError(
            "rate_limited",
            "Too many attempts. Please try again later.",
            status=429,
            headers={
                "Retry-After": str(settings.GUARDIAN_DECISION_RATE_WINDOW),
            },
        )


@never_cache
@api_endpoint(["GET", "POST"], auth=False)
def guardian_decision(request, token):
    """Preview or answer a guardian link without staff authentication."""
    if not feature_enabled("exeat_gate"):
        raise APIError(
            "feature_unavailable",
            "This school's subscription does not include exeat processing.",
            status=403,
        )

    if request.method == "POST":
        _enforce_decision_rate_limit(request)
        payload = parse_json(request)
        if set(payload) != {"decision"}:
            raise APIError(
                "validation_error",
                "Provide only the guardian decision.",
                fields={"decision": ["This field is required."]},
            )
        decision = payload["decision"]
        if decision not in Exeat.GuardianDecision.values:
            raise APIError(
                "validation_error",
                "Choose whether you consent.",
                fields={
                    "decision": [
                        "Use 'approved' to consent or 'rejected' to decline consent."
                    ]
                },
            )

    link_status = decision_link_status(token)
    if link_status != LINK_LIVE:
        raise APIError(
            "guardian_link_unavailable",
            "This guardian approval link is not available.",
            status=_UNAVAILABLE_STATUS.get(link_status, 404),
        )

    exeat = resolve_decision_link(token)
    if exeat is None:
        raise APIError(
            "guardian_link_unavailable",
            "This guardian approval link is not available.",
            status=410,
        )

    if request.method == "GET":
        response = success(
            request,
            {
                "exeat_number": exeat.exeat_number,
                "student_name": exeat.student.full_name,
                "exeat_type": exeat.get_exeat_type_display(),
                "reason": exeat.reason,
                "destination": exeat.destination,
                "expected_departure": exeat.expected_departure.isoformat(),
                "expected_return": exeat.expected_return.isoformat(),
                "decision": None,
                "available_decisions": list(Exeat.GuardianDecision.values),
            },
        )
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    try:
        recorded = record_guardian_decision(exeat, decision)
    except GuardianDecisionError as error:
        raise APIError(
            "guardian_link_unavailable",
            str(error),
            status=410,
        ) from error
    except ValidationError as error:
        raise APIError(
            "calendar_closed",
            "The school calendar is closed for this term, so answers cannot be recorded.",
            status=409,
        ) from error

    response = success(
        request,
        {
            "exeat_number": recorded.exeat_number,
            "decision": recorded.guardian_decision,
            "recorded_at": recorded.guardian_decided_at.isoformat(),
            "status": recorded.status,
        },
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
