import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from platform_console.decorators import (
    _assert_public_platform_request,
    is_platform_operator,
    platform_required,
)

logger = logging.getLogger(__name__)


@never_cache
@require_http_methods(["GET", "POST"])
def login_view(request):
    _assert_public_platform_request(request)
    user = getattr(request, "user", None)
    if user and is_platform_operator(user):
        return redirect("platform_console:dashboard")

    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        try:
            limited = is_rate_limited(
                "platform-login",
                f"{client_ip(request)}:{username.lower()}",
                getattr(settings, "LOGIN_RATE_LIMIT", 10),
                getattr(settings, "LOGIN_RATE_WINDOW", 300),
            )
        except RateLimitUnavailable:
            logger.exception("Platform operator login throttling is unavailable.")
            return HttpResponse(
                "Login is temporarily unavailable. Please try again.",
                status=503,
            )
        if limited:
            return HttpResponse(
                "Too many login attempts. Please try again later.",
                status=429,
            )

        authenticated_user = authenticate(
            request, username=username, password=password
        )
        if authenticated_user and is_platform_operator(authenticated_user):
            login(request, authenticated_user)
            return redirect("platform_console:dashboard")
        messages.error(request, "Invalid platform operator credentials.")

    return render(
        request,
        "platform_console/auth/login.html",
        {"show_console_shell": False},
    )


@require_POST
@platform_required
def logout_view(request):
    logout(request)
    return redirect("platform_console:login")
