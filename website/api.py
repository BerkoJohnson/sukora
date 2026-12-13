"""Unauthenticated public API endpoints for the marketing site."""
from __future__ import annotations

import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from website.emails import notify_demo_request, notify_demo_request_sms
from website.forms import DemoRequestForm
from website.models import DemoRequest
from website.views import _hash_ip


def _error(code, message, *, status, fields=None):
    error = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return JsonResponse({"error": error}, status=status)


def _payload(request):
    if request.content_type == "application/json" or request.body.startswith(b"{"):
        try:
            data = json.loads(request.body.decode(request.encoding or "utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, _error(
                "invalid_json",
                "Request body must be valid JSON.",
                status=400,
            )
        if not isinstance(data, dict):
            return None, _error(
                "invalid_json",
                "Request body must be a JSON object.",
                status=400,
            )
        return data, None
    return request.POST, None


@csrf_exempt
@require_POST
def demo_request(request):
    """Validate and store a public demo request using the website's form rules."""
    data, error = _payload(request)
    if error is not None:
        return error

    try:
        if is_rate_limited(
            "demo-request",
            client_ip(request),
            settings.DEMO_REQUEST_RATE_LIMIT,
            settings.DEMO_REQUEST_RATE_WINDOW,
        ):
            return _error(
                "rate_limited",
                "Too many demo requests. Please try again later.",
                status=429,
            )
    except RateLimitUnavailable:
        return _error(
            "rate_limit_unavailable",
            "Requests are temporarily unavailable. Please try again later.",
            status=503,
        )

    form = DemoRequestForm(data)
    if not form.is_valid():
        return _error(
            "validation_error",
            "Correct the highlighted fields and try again.",
            status=400,
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )

    enquiry = form.save(commit=False)
    enquiry.source_ip_hash = _hash_ip(request)
    enquiry.user_agent = (request.META.get("HTTP_USER_AGENT", "") or "")[:300]
    enquiry.save()
    enquiry.notification_sent = notify_demo_request(enquiry)
    enquiry.notification_sms_sent = notify_demo_request_sms(enquiry)
    enquiry.save(
        update_fields=[
            "notification_sent",
            "notification_sms_sent",
            "updated_at",
        ]
    )
    return JsonResponse(
        {
            "data": {
                "id": enquiry.pk,
                "reference": str(enquiry.pk),
                "status": "received",
            }
        },
        status=201,
    )
