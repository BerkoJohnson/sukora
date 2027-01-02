"""The speak-up box: the public report page and the staff pages (D48)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from core.models import SchoolConfiguration, SpeakUpBox
from core.permissions import role_required
from core.services import speak_up
from core.services.student_id import make_qr_data_uri
from core.speak_up_forms import SpeakUpForm, SpeakUpNoteForm
from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from core.views import paginate_queryset
from tenancy.entitlements import feature_enabled, tenant_feature_required

FEATURE = "student_welfare"
# Many students can share one school network, so this only stops flooding.
RATE_LIMIT = 30
RATE_WINDOW = 3600


def _refusal(request):
    """Why this network may not send another report yet, or None."""
    try:
        limited = is_rate_limited(
            "speak-up", client_ip(request), RATE_LIMIT, RATE_WINDOW
        )
    except RateLimitUnavailable:
        return HttpResponse(
            "Reports cannot be sent just now. Please try again shortly, or talk "
            "to an adult you trust.",
            status=503,
        )
    if limited:
        return HttpResponse(
            "Too many reports have been sent from this network. Try again in an "
            "hour, or talk to an adult you trust.",
            status=429,
        )
    return None


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def public_speak_up_view(request, token):
    box = get_object_or_404(SpeakUpBox, token=token)
    if not feature_enabled(FEATURE):
        raise Http404("This school does not use the speak-up box.")
    sent = request.method != "POST" and request.GET.get("sent") == "1"
    form = SpeakUpForm()
    if request.method == "POST" and box.is_open:
        form = SpeakUpForm(request.POST)
        if form.is_valid():
            refused = _refusal(request)
            if refused:
                return refused
            speak_up.submit(**form.cleaned_data)
            return redirect(f"{request.path}?sent=1")
    response = render(
        request,
        "core/speak_up/public.html",
        {
            "school_configuration": SchoolConfiguration.get_solo(),
            "box": box,
            "form": form,
            "sent": sent,
        },
        status=400 if form.is_bound and form.errors else 200,
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@login_required
@tenant_feature_required(FEATURE)
@role_required(*speak_up.MANAGER_ROLES)
@require_GET
@never_cache
def speak_up_reports_view(request):
    can_read = speak_up.can_read(request.user)
    show = request.GET.get("show", "")
    reports = speak_up.reports_for(request.user)
    if show != "all":
        show = "waiting"
        reports = reports.exclude(status="closed")
    page, pagination_query = paginate_queryset(
        reports.select_related("campus").order_by("-created_at"), request, per_page=20
    )
    return render(
        request,
        "core/speak_up/reports.html",
        {
            "box": speak_up.get_box(),
            "can_read": can_read,
            "has_counsellor": speak_up.has_active_counsellor(),
            "reports_page": page,
            "pagination_query": pagination_query,
            "show": show,
        },
    )


@login_required
@tenant_feature_required(FEATURE)
@role_required(*speak_up.MANAGER_ROLES)
@require_POST
@never_cache
def speak_up_box_view(request, action):
    user = request.user
    try:
        if action == "open":
            speak_up.open_box(user)
            messages.success(request, "The speak-up box is open.")
        elif action == "close":
            speak_up.close_box(user)
            messages.success(request, "The speak-up box is closed.")
        elif action == "new-link":
            speak_up.new_link(user)
            messages.success(
                request, "New link made. Print the poster again; old ones stop now."
            )
        elif action == "contact":
            speak_up.set_school_contact(user, request.POST.get("school_contact", ""))
            messages.success(request, "Saved.")
        else:
            raise Http404("Unknown action.")
    except ValidationError as error:
        messages.error(request, error.messages[0])
    return redirect("core:speak_up_reports")


@login_required
@tenant_feature_required(FEATURE)
@role_required(*speak_up.MANAGER_ROLES)
@require_http_methods(["GET", "HEAD", "POST"])
@never_cache
def speak_up_report_view(request, report_pk):
    report = get_object_or_404(
        speak_up.reports_for(request.user).select_related("campus"), pk=report_pk
    )
    form = SpeakUpNoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        speak_up.add_note(report, request.user, **form.cleaned_data)
        messages.success(request, "Saved.")
        return redirect("core:speak_up_report", report_pk=report.pk)
    return render(
        request,
        "core/speak_up/report.html",
        {"report": report, "notes": report.notes.order_by("created_at"), "form": form},
    )


@login_required
@tenant_feature_required(FEATURE)
@role_required(*speak_up.MANAGER_ROLES)
@require_GET
@never_cache
def speak_up_poster_view(request):
    box = speak_up.get_box()
    link = request.build_absolute_uri(
        reverse("core:speak_up_public", args=[box.token])
    )
    return render(
        request,
        "core/speak_up/poster.html",
        {
            "school_configuration": SchoolConfiguration.get_solo(),
            "box": box,
            "link": link,
            "qr": make_qr_data_uri(link),
        },
    )
