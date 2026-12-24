import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from platform_console.decorators import (
    _assert_public_platform_request,
    is_platform_operator,
    platform_required,
)

logger = logging.getLogger(__name__)

# Pages an operator may land on after signing in. Form addresses are left out
# because opening one directly only shows an error.
_LANDING_PAGES = {
    "dashboard",
    "feature_catalog",
    "tenant_list",
    "tenant_detail",
    "onboarding_pipeline",
    "onboarding_new",
    "onboarding_wizard",
    "billing",
    "billing_rate_cards",
    "billing_invoice_detail",
    "support_tickets",
    "support_ticket_detail",
    "support_access_tokens",
    "support_articles",
    "support_article_new",
    "support_article_edit",
}


def _page_after_sign_in(request):
    """Return the page the operator asked for, or the overview."""
    dashboard = reverse("platform_console:dashboard")
    target = request.GET.get("next") or ""
    if not target.startswith("/") or not url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return dashboard
    try:
        match = resolve(target.split("?", 1)[0].split("#", 1)[0])
    except Resolver404:
        return dashboard
    if match.app_name != "platform_console" or match.url_name not in _LANDING_PAGES:
        return dashboard
    return target


@never_cache
@require_http_methods(["GET", "POST"])
def login_view(request):
    _assert_public_platform_request(request)
    user = getattr(request, "user", None)
    if user and is_platform_operator(user):
        return redirect(_page_after_sign_in(request))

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
            return redirect(_page_after_sign_in(request))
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
