"""Public parent sign-in pages, and the school's switch for them (D52)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import connection
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from core.models import SchoolConfiguration, SMSConfiguration
from core.permissions import ADMIN_ROLES, role_required
from core.services import parent_portal
from core.services.student_id import make_qr_data_uri
from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from finance import online
from finance.models import OnlinePayment

# One connection may be a whole community's phones, so these only stop flooding.
REQUEST_LIMIT = 20
CHECK_LIMIT = 40
WINDOW = 3600

PHONE_KEY = "parent_portal_phone"
PENDING_KEY = "parent_portal_pending"


def _schema():
    return getattr(connection, "schema_name", "") or ""


def _signed_in_phone(request):
    stored = request.session.get(PHONE_KEY)
    # A session never carries from one school to another.
    if not stored or stored.get("schema") != _schema():
        return None
    return stored.get("phone")


def _limited(request, scope, limit):
    try:
        return is_rate_limited(scope, client_ip(request), limit, WINDOW)
    except RateLimitUnavailable:
        return True


def _page(request, template, context=None, *, status=200):
    response = render(
        request,
        template,
        {"school_configuration": SchoolConfiguration.get_solo(), **(context or {})},
        status=status,
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@never_cache
@require_POST
def parent_pay_view(request, student_pk):
    phone = _signed_in_phone(request)
    if not phone or not parent_portal.is_open():
        return redirect("core:parent_sign_in")
    student = next(
        (
            child
            for child in parent_portal.children_for(phone)
            if child.pk == student_pk
        ),
        None,
    )
    if student is None:
        raise Http404("No such child.")
    try:
        payment, checkout_url = online.start(
            student,
            request.POST.get("amount", "")[:20],
            phone=phone,
            host=request.get_host(),
            callback_url=request.build_absolute_uri(reverse("core:parent_pay_done")),
        )
    except ValidationError as error:
        return _page(
            request,
            "core/parents/pay.html",
            {"error": " ".join(error.messages)},
            status=400,
        )
    # A link, not a redirect: the site's form-action policy stays 'self'.
    return _page(
        request,
        "core/parents/pay.html",
        {
            "payment": payment,
            "student": student,
            "checkout_url": checkout_url,
            "test_mode": online.is_test_key(),
        },
    )


@never_cache
@require_http_methods(["GET", "HEAD"])
def parent_pay_done_view(request):
    """Where Paystack sends the parent back. It names no child."""
    if _limited(request, "parent-pay-done", CHECK_LIMIT):
        return _page(
            request, "core/parents/pay_done.html", {"unchecked": True}, status=429
        )
    payment = get_object_or_404(
        OnlinePayment, reference=request.GET.get("reference", "")[:64]
    )
    unchecked = False
    try:
        payment = online.confirm(payment)
    except online.ProviderUnavailable:
        unchecked = True
    return _page(
        request,
        "core/parents/pay_done.html",
        {"payment": payment, "unchecked": unchecked},
    )


TOO_MANY = "Too many tries from this connection. Please try again in an hour."


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def parent_sign_in_view(request):
    is_open = parent_portal.is_open()
    if is_open and _signed_in_phone(request):
        return redirect("core:parent_home")
    if request.method == "POST" and is_open:
        if _limited(request, "parent-code", REQUEST_LIMIT):
            return _page(
                request,
                "core/parents/sign_in.html",
                {"is_open": True, "error": TOO_MANY},
                status=429,
            )
        phone = request.POST.get("phone", "").strip()[:20]
        parent_portal.request_code(phone)
        request.session[PENDING_KEY] = phone
        return redirect("core:parent_code")
    return _page(request, "core/parents/sign_in.html", {"is_open": is_open})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def parent_code_view(request):
    pending = request.session.get(PENDING_KEY)
    if not pending or not parent_portal.is_open():
        return redirect("core:parent_sign_in")
    error, status = "", 200
    if request.method == "POST":
        if _limited(request, "parent-check", CHECK_LIMIT):
            error, status = TOO_MANY, 429
        else:
            phone = parent_portal.check_code(pending, request.POST.get("code", "")[:12])
            if phone:
                request.session.cycle_key()
                del request.session[PENDING_KEY]
                request.session[PHONE_KEY] = {"phone": phone, "schema": _schema()}
                return redirect("core:parent_home")
            error, status = "That code did not work. Check it or ask for a new one.", 400
    return _page(
        request, "core/parents/code.html", {"error": error}, status=status
    )


@never_cache
@require_http_methods(["GET", "HEAD"])
def parent_home_view(request):
    phone = _signed_in_phone(request)
    if not phone or not parent_portal.is_open():
        return redirect("core:parent_sign_in")
    children = parent_portal.child_summaries(phone)
    if not children:
        request.session.pop(PHONE_KEY, None)
        return redirect("core:parent_sign_in")
    return _page(
        request,
        "core/parents/home.html",
        {"children": children, "can_pay": online.is_configured()},
    )


@never_cache
@require_POST
def parent_sign_out_view(request):
    request.session.pop(PHONE_KEY, None)
    request.session.pop(PENDING_KEY, None)
    return redirect("core:parent_sign_in")


@login_required
@role_required(*ADMIN_ROLES)
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def parent_portal_settings_view(request):
    school = SchoolConfiguration.get_solo()
    if request.method == "POST":
        school.parent_sign_in_enabled = request.POST.get("enabled") == "on"
        school.save(update_fields=["parent_sign_in_enabled", "updated_at"])
        messages.success(
            request,
            "Parents can now sign in."
            if school.parent_sign_in_enabled
            else "Parent sign-in is off.",
        )
        return redirect("core:parent_portal_settings")
    link = request.build_absolute_uri(reverse("core:parent_sign_in"))
    return render(
        request,
        "core/parents/settings.html",
        {
            "school_configuration": school,
            "link": link,
            "qr": make_qr_data_uri(link),
            "sms_on": SMSConfiguration.is_enabled(),
        },
    )
