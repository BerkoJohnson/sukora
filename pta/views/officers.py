"""PTA home, history and the people who run it."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.views import paginate_queryset

from ..access import CHAIRMAN, officer_required
from ..forms import OfficerForm, PauseForm, PaymentDetailsForm
from ..models import PtaEvent, PtaOfficer
from ..services import approvals, officers, reports
from ..services.approvals import PAYMENT_DETAIL_FIELDS

Position = PtaOfficer.Position


def add_errors(form, error):
    """Show a rule's message beside the field it is about."""
    if not hasattr(error, "message_dict"):
        form.add_error(None, error.messages)
        return
    for name, field_messages in error.message_dict.items():
        form.add_error(name if name in form.fields else None, field_messages)


def say_errors(request, error):
    for message in error.messages:
        messages.error(request, message)


@officer_required()
@require_GET
def home_view(request):
    period = reports.default_period()
    return render(
        request,
        "pta/home.html",
        {
            "period": period,
            "summary": reports.summary(period),
            "waiting": approvals.waiting_count(),
            "events": PtaEvent.objects.all()[:6],
            "positions_empty": [
                Position(position).label.lower()
                for position in (Position.TREASURER, Position.SECRETARY)
                if position not in officers.active_officers()
            ],
        },
    )


@officer_required()
@require_GET
def history_view(request):
    page, query = paginate_queryset(PtaEvent.objects.all(), request, per_page=30)
    return render(
        request, "pta/history.html", {"events_page": page, "pagination_query": query}
    )


@officer_required()
@require_GET
def officers_view(request):
    active = officers.active_officers()
    return render(
        request,
        "pta/officers.html",
        {
            "positions": [
                {
                    "value": position.value,
                    "label": position.label,
                    "officer": active.get(position.value),
                    "managed": request.pta_officer.is_chairman
                    and position != Position.CHAIRMAN,
                }
                for position in Position
            ],
            "past": PtaOfficer.objects.filter(ended_on__isnull=False),
        },
    )


@officer_required(CHAIRMAN)
@require_http_methods(["GET", "POST"])
def officer_create_view(request, position):
    if position not in (Position.TREASURER, Position.SECRETARY):
        raise Http404("Unknown position.")
    form = OfficerForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            officer = officers.appoint_officer(
                position, chairman=request.pta_officer, **form.cleaned_data
            )
        except ValidationError as error:
            add_errors(form, error)
        else:
            return _show_link(request, officer, "pta/officer_link.html")
    return render(
        request,
        "pta/form.html",
        {
            "form": form,
            "title": f"New {Position(position).label.lower()}",
            "intro": "They choose their own password with a link you give them next.",
            "button": "Add and make the link",
            "back": "pta:pta_officers",
        },
    )


def _show_link(request, officer, template):
    """Show the link in this one answer. It is not saved anywhere."""
    return render(
        request,
        template,
        {"officer": officer, "link": officers.new_password_link(officer, request)},
    )


@officer_required(CHAIRMAN)
@require_POST
def officer_link_view(request, officer_pk):
    officer = get_object_or_404(
        PtaOfficer.objects.exclude(position=Position.CHAIRMAN),
        pk=officer_pk,
        ended_on__isnull=True,
    )
    return _show_link(request, officer, "pta/officer_link.html")


@officer_required(CHAIRMAN)
@require_POST
def officer_end_view(request, officer_pk):
    officer = get_object_or_404(PtaOfficer, pk=officer_pk)
    try:
        officers.end_officer(officer, chairman=request.pta_officer)
    except ValidationError as error:
        say_errors(request, error)
    else:
        messages.success(
            request, f"{officer.full_name}'s term has ended. Their login is closed."
        )
    return redirect("pta:pta_officers")


@officer_required()
@require_http_methods(["GET", "POST"])
def payment_details_view(request):
    """Where parents are told to pay. Only the chairman may change it."""
    books = request.pta_books
    form = None
    if request.pta_officer.is_chairman:
        initial = {name: getattr(books, name) for name in PAYMENT_DETAIL_FIELDS}
        form = PaymentDetailsForm(
            request.POST or None, initial={"name": books.name, **initial}
        )
        if request.method == "POST" and form.is_valid():
            try:
                approvals.save_payment_details(
                    chairman=request.pta_officer, **form.cleaned_data
                )
            except ValidationError as error:
                add_errors(form, error)
            else:
                messages.success(request, "Saved.")
                return redirect("pta:pta_payment_details")
    return render(request, "pta/payment_details.html", {"form": form})


@officer_required(CHAIRMAN)
@require_http_methods(["GET", "POST"])
def collection_view(request):
    """Pause or restart all dues collection."""
    # The button says what it wants, so an old page cannot do the opposite.
    change = request.POST.get("change")
    form = PauseForm(request.POST if change == "pause" else None)
    if request.method == "POST":
        try:
            if change == "resume":
                approvals.resume_collection(chairman=request.pta_officer)
                messages.success(request, "Collection has started again.")
                return redirect("pta:pta_dues")
            if form.is_valid():
                approvals.pause_collection(
                    chairman=request.pta_officer, **form.cleaned_data
                )
                messages.success(request, "Collection is paused.")
                return redirect("pta:pta_dues")
        except ValidationError as error:
            if change == "resume":
                say_errors(request, error)
                return redirect("pta:pta_collection")
            add_errors(form, error)
    return render(request, "pta/collection.html", {"form": form})
