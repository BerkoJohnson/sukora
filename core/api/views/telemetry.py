"""Client-side telemetry and browser error reporting endpoint.

Receives unhandled JavaScript exceptions, console error reports, and HTMX network
failures captured in the user's browser, applies rate-limiting and deduplication,
and dispatches formatted alert notifications to system administrators.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.core.mail import mail_admins
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

logger = logging.getLogger("core.telemetry")

# Maximum distinct client error emails sent per 1-hour window globally
MAX_CLIENT_ERRORS_PER_HOUR = 20
# Deduplication window for identical error signatures (seconds)
ERROR_DEDUP_WINDOW_SECONDS = 900  # 15 minutes


def _dispatch_admin_email(subject: str, body: str) -> None:
    """Dispatch client telemetry error mail off-thread for network SMTP backends."""

    def _send():
        try:
            mail_admins(subject=subject, message=body, fail_silently=True)
        except Exception as exc:
            logger.warning("Failed to dispatch client error email: %s", exc)

    backend = (getattr(settings, "EMAIL_BACKEND", "") or "").lower()
    if any(token in backend for token in ("locmem", "console", "dummy", "filebased")):
        _send()
        return
    threading.Thread(target=_send, name="client-telemetry-mail", daemon=True).start()


def _get_client_ip(request: HttpRequest) -> str:
    """Extract client IP using trusted right-side proxy hop counting."""
    from core.throttling import client_ip

    return client_ip(request)


@csrf_exempt
@require_POST
def report_client_error(request: HttpRequest) -> JsonResponse:
    """Ingest a browser-side JavaScript error and alert administrators via email.

    Designed to handle payloads from ``navigator.sendBeacon`` or ``fetch`` without
    blocking page teardown or throwing client-visible errors.
    """
    try:
        if request.content_type == "application/json" or request.body.startswith(b"{"):
            data = json.loads(request.body.decode("utf-8", errors="replace"))
        else:
            data = request.POST.dict()
    except Exception:
        return JsonResponse({"status": "invalid_payload"}, status=400)

    message = str(data.get("message", "")).strip()
    if not message:
        return JsonResponse({"status": "empty_message"}, status=200)

    # Sanitize and truncate inputs
    source = str(data.get("source", "unknown"))[:500]
    lineno = str(data.get("lineno") or 0)[:20]
    colno = str(data.get("colno") or 0)[:20]
    page_url = str(data.get("url", request.build_absolute_uri()))[:1000]
    stack = str(data.get("stack", "No stack trace provided"))[:6000]
    user_agent = request.META.get("HTTP_USER_AGENT", data.get("user_agent", "unknown"))[:500]
    client_ip = _get_client_ip(request)

    # Resolve active user & tenant
    user_desc = "Anonymous"
    if request.user.is_authenticated:
        user_desc = f"{request.user.get_username()} (ID: {request.user.pk})"

    tenant = getattr(request, "tenant", None)
    schema = getattr(tenant, "schema_name", "public") if tenant else "public"
    tenant_desc = f"{tenant.name} [{schema}]" if tenant else "Public / Main"

    # Deduplication and rate-limiting
    sig = hashlib.sha256(f"{message}:{source}:{lineno}".encode("utf-8", errors="ignore")).hexdigest()[:16]
    dedup_key = f"client_err_dedup_{sig}"
    ip_rate_key = f"client_err_ip:{schema}:{client_ip}"
    hourly_rate_key = f"client_err_hourly:{schema}"

    # If this specific error was seen within the window, skip sending another email
    if cache.get(dedup_key):
        return JsonResponse({"status": "rate_limited_duplicate"}, status=200)

    # Check global hourly cap
    current_ip = cache.get(ip_rate_key) or 0
    if current_ip >= 5:
        return JsonResponse({"status": "ip_cap_reached"}, status=200)
    current_hourly = cache.get(hourly_rate_key) or 0
    if current_hourly >= MAX_CLIENT_ERRORS_PER_HOUR:
        return JsonResponse({"status": "tenant_hourly_cap_reached"}, status=200)

    # Mark keys in cache
    cache.set(dedup_key, True, timeout=ERROR_DEDUP_WINDOW_SECONDS)
    try:
        cache.incr(ip_rate_key)
    except ValueError:
        cache.set(ip_rate_key, 1, timeout=3600)
    try:
        cache.incr(hourly_rate_key)
    except ValueError:
        cache.set(hourly_rate_key, 1, timeout=3600)

    # Construct alert email
    subject = f"[SHS Frontend Console Error] {message[:60]}"
    body = (
        f"A browser JavaScript or console error occurred in SUKORA.\n\n"
        f"Error Message:\n  {message}\n\n"
        f"Location:\n  {source} (Line: {lineno}, Col: {colno})\n\n"
        f"Page URL:\n  {page_url}\n\n"
        f"User:\n  {user_desc}\n\n"
        f"Tenant / School:\n  {tenant_desc}\n\n"
        f"Client IP:\n  {client_ip}\n\n"
        f"User Agent:\n  {user_agent}\n\n"
        f"Stack Trace:\n{stack}\n"
    )

    _dispatch_admin_email(subject=subject, body=body)

    return JsonResponse({"status": "reported"}, status=200)
