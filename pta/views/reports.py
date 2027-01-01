"""PTA reports, and what the chairman shares with the school."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from ..access import CHAIRMAN, officer_required
from ..forms import PeriodForm, ShareForm
from ..models import PtaDue, PtaSharedSummary
from ..services import reports
from ..services.reports import Period
from .officers import add_errors, say_errors


def read_period(request):
    """Return the chosen dates and their form; wrong dates fall back to this year."""
    period = reports.default_period()
    initial = {"date_from": period.start, "date_to": period.end}
    if "date_from" not in request.GET and "date_to" not in request.GET:
        return period, PeriodForm(initial=initial)
    form = PeriodForm(request.GET)
    if form.is_valid():
        period = Period(form.cleaned_data["date_from"], form.cleaned_data["date_to"])
    return period, form


@officer_required()
@require_GET
def summary_view(request):
    """One page to read out at a PTA meeting."""
    period, form = read_period(request)
    return render(
        request,
        "pta/report_summary.html",
        {
            "period": period,
            "period_form": form,
            "summary": reports.summary(period),
            "report": "summary",
        },
    )


@officer_required()
@require_GET
def modes_view(request):
    period, form = read_period(request)
    return render(
        request,
        "pta/report_modes.html",
        {
            "period": period,
            "period_form": form,
            "rows": reports.mode_totals(period),
            "report": "modes",
        },
    )


@officer_required()
@require_GET
def classes_view(request):
    dues = list(
        PtaDue.objects.filter(status__in=(PtaDue.Status.OPEN, PtaDue.Status.CLOSED))
    )
    wanted = request.GET.get("due", "")
    due = next((item for item in dues if str(item.pk) == wanted), dues[0] if dues else None)
    context = {"dues": dues, "due": due, "report": "classes"}
    if due:
        context.update(progress=reports.due_progress(due), **reports.class_progress(due))
    return render(request, "pta/report_classes.html", context)


@officer_required()
@require_GET
def year_view(request):
    """The full report for the auditor. The secretary's copy has no receipts list."""
    period, form = read_period(request)
    records = reports.year_records(period)
    if not request.pta_officer.sees_names:
        del records["receipts"]
    return render(
        request,
        "pta/report_year.html",
        {
            "period": period,
            "period_form": form,
            "summary": reports.summary(period),
            "modes": reports.mode_totals(period),
            "records": records,
            "report": "year",
        },
    )


@officer_required(CHAIRMAN)
@require_http_methods(["GET", "POST"])
def share_view(request):
    period = reports.default_period()
    form = ShareForm(
        request.POST or None,
        initial={"date_from": period.start, "date_to": period.end},
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            shared = reports.share_summary(
                Period(data["date_from"], data["date_to"]),
                chairman=request.pta_officer,
                title=data["title"],
                message=data["message"],
            )
        except ValidationError as error:
            add_errors(form, error)
        else:
            messages.success(request, "The school can now read this summary.")
            return redirect("pta:pta_shared_summary", summary_pk=shared.pk)
    return render(
        request,
        "pta/share.html",
        {
            "form": form,
            "shared_summaries": PtaSharedSummary.objects.all(),
            "report": "share",
        },
    )


@officer_required()
@require_GET
def shared_summary_view(request, summary_pk):
    shared = get_object_or_404(PtaSharedSummary, pk=summary_pk)
    return render(
        request,
        "pta/shared_summary.html",
        {"shared": shared, "summary": reports.shared_figures(shared), "report": "share"},
    )


@officer_required(CHAIRMAN)
@require_POST
def share_withdraw_view(request, summary_pk):
    shared = get_object_or_404(PtaSharedSummary, pk=summary_pk)
    try:
        reports.withdraw_summary(shared, chairman=request.pta_officer)
    except ValidationError as error:
        say_errors(request, error)
    else:
        messages.success(request, "The school can no longer read this summary.")
    return redirect("pta:pta_share")
