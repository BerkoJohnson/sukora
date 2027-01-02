"""The school's side: switch the portal on, name the chairman, read summaries.

Nothing here shows the PTA's books. Figures reach the school only through a
summary the chairman has shared.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.permissions import ADMIN_ROLES, role_required

from ..forms import EnableForm, OfficerForm
from ..models import PtaOfficer, PtaSharedSummary
from ..services import officers, reports
from .officers import add_errors, say_errors

Position = PtaOfficer.Position


def _shared():
    return PtaSharedSummary.objects.filter(withdrawn_at__isnull=True)


def _chairman_or_404(officer_pk):
    return get_object_or_404(
        PtaOfficer, pk=officer_pk, position=Position.CHAIRMAN, ended_on__isnull=True
    )


@login_required
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
def school_view(request):
    books = officers.get_settings()
    # Each button says what it wants, so an old page cannot do the opposite.
    switch = request.POST.get("switch")
    form = EnableForm(request.POST if switch == "on" else None)
    if request.method == "POST":
        if switch == "off":
            officers.set_enabled(False, actor=request.user)
            messages.success(request, "The PTA portal is off.")
            return redirect("pta:pta_school")
        if form.is_valid():
            officers.set_enabled(True, actor=request.user)
            messages.success(request, "The PTA portal is on.")
            return redirect("pta:pta_school")
    active = officers.active_officers()
    return render(
        request,
        "pta/school.html",
        {
            "books": books,
            "form": form,
            "chairman": active.get(Position.CHAIRMAN.value),
            "other_officers": [
                active[position.value]
                for position in (Position.TREASURER, Position.SECRETARY)
                if position.value in active
            ],
            "shared_summaries": _shared(),
        },
    )


@login_required
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
def school_chairman_create_view(request):
    form = OfficerForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            officer = officers.appoint_chairman(actor=request.user, **form.cleaned_data)
        except ValidationError as error:
            add_errors(form, error)
        else:
            return _show_link(request, officer)
    return render(request, "pta/school_chairman.html", {"form": form})


def _show_link(request, officer):
    return render(
        request,
        "pta/school_link.html",
        {"officer": officer, "link": officers.new_password_link(officer, request)},
    )


@login_required
@role_required(*ADMIN_ROLES)
@require_POST
@never_cache
def school_chairman_link_view(request, officer_pk):
    return _show_link(request, _chairman_or_404(officer_pk))


@login_required
@role_required(*ADMIN_ROLES)
@require_POST
def school_chairman_end_view(request, officer_pk):
    officer = _chairman_or_404(officer_pk)
    try:
        officers.end_chairman(officer, actor=request.user)
    except ValidationError as error:
        say_errors(request, error)
    else:
        messages.success(
            request, f"{officer.full_name}'s term has ended. Their login is closed."
        )
    return redirect("pta:pta_school")


@login_required
@role_required(*ADMIN_ROLES)
@require_GET
@never_cache
def school_summary_view(request, summary_pk):
    shared = get_object_or_404(_shared(), pk=summary_pk)
    return render(
        request,
        "pta/school_summary.html",
        {"shared": shared, "summary": reports.shared_figures(shared)},
    )
