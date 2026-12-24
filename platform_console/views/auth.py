import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import (
    authenticate,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.views import PasswordResetConfirmView
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve, reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from platform_console.decorators import (
    _assert_public_platform_request,
    is_platform_operator,
    platform_required,
)
from platform_console.forms.operators import (
    ConsolePasswordChangeForm,
    ConsoleSetPasswordForm,
    ForgotPasswordForm,
)
from tenancy.services.operators import record_password_change, request_password_link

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
    "billing_payments",
    "billing_tax",
    "enquiry_list",
    "enquiry_detail",
    "operator_list",
    "operator_new",
    "operator_detail",
    "activity",
    "job_list",
    "password_change",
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


def console_base_url(request):
    return f"{request.scheme}://{request.get_host()}"


@never_cache
@require_http_methods(["GET", "POST"])
def forgot_password_view(request):
    """Email a password link. The answer never shows whether the account exists."""
    _assert_public_platform_request(request)
    form = ForgotPasswordForm(request.POST or None)
    sent = False
    if request.method == "POST" and form.is_valid():
        window = getattr(settings, "LOGIN_RATE_WINDOW", 300)
        limit = getattr(settings, "LOGIN_RATE_LIMIT", 10)
        identity = form.cleaned_data["identity"].strip()
        try:
            limited = is_rate_limited(
                "platform-forgot-password", client_ip(request), limit, window
            )
            # A second, tighter limit keeps one mailbox from being flooded. It
            # counts unknown accounts too, and the page gives the same answer.
            repeated = is_rate_limited(
                "platform-forgot-password-account", identity.lower(), 3, 3600
            )
        except RateLimitUnavailable:
            logger.exception("Password link throttling is unavailable.")
            return HttpResponse(
                "This is temporarily unavailable. Please try again.", status=503
            )
        if limited:
            return HttpResponse(
                "Too many attempts. Please try again later.", status=429
            )
        if not repeated:
            request_password_link(identity, base_url=console_base_url(request))
        sent = True
    return render(
        request,
        "platform_console/auth/forgot_password.html",
        {"form": form, "sent": sent, "show_console_shell": False},
    )


class ChoosePasswordView(PasswordResetConfirmView):
    """Opened from an emailed link. The link works once and then expires."""

    form_class = ConsoleSetPasswordForm
    template_name = "platform_console/auth/choose_password.html"
    success_url = reverse_lazy("platform_console:login")
    extra_context = {"show_console_shell": False}

    def dispatch(self, request, *args, **kwargs):
        _assert_public_platform_request(request)
        return super().dispatch(request, *args, **kwargs)

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        if user is None or not user.is_active or not is_platform_operator(user):
            return None
        return user

    def form_valid(self, form):
        response = super().form_valid(form)
        record_password_change(self.user)
        messages.success(self.request, "Your password is set. Sign in to continue.")
        return response


@never_cache
@platform_required
@require_http_methods(["GET", "POST"])
def password_change_view(request):
    form = ConsolePasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        # Other signed-in devices are signed out; this one stays.
        update_session_auth_hash(request, user)
        record_password_change(user)
        messages.success(request, "Your password was changed.")
        return redirect("platform_console:dashboard")
    return render(
        request,
        "platform_console/auth/change_password.html",
        {
            "form": form,
            "platform_page_heading": "Change password",
            "show_console_shell": True,
        },
    )


@require_POST
@platform_required
def logout_view(request):
    logout(request)
    return redirect("platform_console:login")
