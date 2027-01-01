"""Spending, corrections and the chairman's decisions."""

import mimetypes

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.views import paginate_queryset

from ..access import CHAIRMAN, TREASURER, officer_required
from ..forms import CorrectionForm, DecisionForm, RefundForm, SpendingForm
from ..models import (
    DecisionStatus,
    PaymentMethod,
    PtaCharge,
    PtaDue,
    PtaReceipt,
    PtaRequest,
    PtaSpending,
)
from ..services import approvals, money
from .money import form_names, save_form
from .officers import add_errors, say_errors

Kind = PtaRequest.Kind

# --- Spending ---------------------------------------------------------------


@officer_required()
@require_GET
def spending_list_view(request):
    spending = PtaSpending.objects.select_related("project")
    status = request.GET.get("status", "")
    if status in DecisionStatus.values:
        spending = spending.filter(status=status)
    page, pagination_query = paginate_queryset(spending, request, per_page=30)
    return render(
        request,
        "pta/spending_list.html",
        {
            "spending_page": page,
            "pagination_query": pagination_query,
            "status": status,
            "statuses": DecisionStatus.choices,
        },
    )


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def spending_create_view(request):
    def done(spending):
        messages.success(request, "Sent to the chairman for approval.")
        return redirect("pta:pta_spending", spending_pk=spending.pk)

    return save_form(
        request,
        SpendingForm(request.POST or None, request.FILES or None),
        lambda **data: approvals.record_spending(treasurer=request.pta_officer, **data),
        title="Record spending",
        intro="It counts only after the chairman approves it.",
        button="Send to the chairman",
        back="pta:pta_spending_list",
        done=done,
    )


@officer_required()
@require_GET
def spending_view(request, spending_pk):
    spending = get_object_or_404(
        PtaSpending.objects.select_related("project"), pk=spending_pk
    )
    return render(
        request,
        "pta/spending.html",
        {
            "spending": spending,
            "requests": spending.requests.all(),
            "held": money.balances()[spending.method],
            "form": DecisionForm(),
        },
    )


@officer_required()
@require_GET
def spending_photo_view(request, spending_pk):
    """Send the receipt photo only to a PTA officer. It has no public address."""
    spending = get_object_or_404(PtaSpending, pk=spending_pk)
    if not spending.photo:
        raise Http404("No photo was added.")
    content_type = mimetypes.guess_type(spending.photo.name)[0] or "image/jpeg"
    try:
        photo = spending.photo.open("rb")
    except FileNotFoundError as error:
        raise Http404("The photo could not be found.") from error
    response = FileResponse(photo, content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    return response


# --- Corrections ------------------------------------------------------------


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def correction_create_view(request, kind, target_pk):
    """Ask for a refund, a reversal, or for a student to be excused."""
    kind = kind.replace("-", "_")
    pages = {
        Kind.REVERSE_RECEIPT: ("receipt", PtaReceipt, "pta:pta_receipt"),
        Kind.REFUND: ("receipt", PtaReceipt, "pta:pta_receipt"),
        Kind.EXCUSE: ("charge", PtaCharge, "pta:pta_charge"),
        Kind.REVERSE_SPENDING: ("spending", PtaSpending, "pta:pta_spending"),
    }
    if kind not in pages:
        raise Http404("Unknown request.")
    name, model, back = pages[kind]
    target = get_object_or_404(model, pk=target_pk)
    if kind == Kind.REFUND:
        form = RefundForm(
            request.POST or None,
            initial={"amount": target.amount, "method": target.method},
        )
    else:
        form = CorrectionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            approvals.request_correction(
                kind, treasurer=request.pta_officer, **{name: target}, **form.cleaned_data
            )
        except ValidationError as error:
            add_errors(form, error)
        else:
            messages.success(request, "Sent to the chairman.")
            return redirect(back, target.pk)
    return render(
        request,
        "pta/correction.html",
        {
            "form": form,
            "title": Kind(kind).label,
            "kind": kind,
            name: target,
            "back": back,
            "target_pk": target.pk,
        },
    )


# --- Decisions --------------------------------------------------------------


@officer_required(CHAIRMAN, TREASURER)
@require_GET
def approvals_view(request):
    dues = list(
        PtaDue.objects.filter(status=PtaDue.Status.PENDING).select_related("project")
    )
    for due in dues:
        due.form_names = form_names(due)
        due.student_count = len(money.students_for(due.form_codes))
    held = money.balances()
    spending = list(
        PtaSpending.objects.filter(status=DecisionStatus.PENDING).select_related(
            "project"
        )
    )
    for item in spending:
        item.held = held[item.method]
        item.too_much = item.amount > item.held
    requests = PtaRequest.objects.select_related(
        "receipt__charge__due", "charge__due", "spending"
    )
    return render(
        request,
        "pta/approvals.html",
        {
            "dues": dues,
            "spending": spending,
            "requests": requests.filter(status=DecisionStatus.PENDING),
            "decided": requests.exclude(status=DecisionStatus.PENDING)[:20],
            "places": dict(PaymentMethod.choices),
        },
    )


def _decide(what, pk, officer, approve, note):
    if what == "due":
        due = get_object_or_404(PtaDue, pk=pk)
        if approve:
            return approvals.approve_due(due, chairman=officer, note=note)
        return approvals.reject_due(due, chairman=officer, note=note)
    if what == "spending":
        item, decide = get_object_or_404(PtaSpending, pk=pk), approvals.decide_spending
    elif what == "request":
        item, decide = get_object_or_404(PtaRequest, pk=pk), approvals.decide_request
    else:
        raise Http404("Unknown item.")
    return decide(item, chairman=officer, approve=approve, note=note)


@officer_required(CHAIRMAN)
@require_POST
def decide_view(request, what, pk):
    answer = request.POST.get("decision")
    form = DecisionForm(request.POST)
    if answer not in ("approve", "reject") or not form.is_valid():
        messages.error(request, "Choose Approve or Reject. Notes can have 500 letters.")
        return redirect("pta:pta_approvals")
    approve = answer == "approve"
    try:
        _decide(what, pk, request.pta_officer, approve, form.cleaned_data["note"])
    except ValidationError as error:
        say_errors(request, error)
    else:
        messages.success(request, "Approved." if approve else "Rejected.")
    return redirect("pta:pta_approvals")


@officer_required(TREASURER)
@require_POST
def withdraw_view(request, what, pk):
    models = {"spending": PtaSpending, "request": PtaRequest}
    if what not in models:
        raise Http404("Unknown item.")
    item = get_object_or_404(models[what], pk=pk)
    try:
        approvals.withdraw(item, treasurer=request.pta_officer)
    except ValidationError as error:
        say_errors(request, error)
    else:
        messages.success(request, "Withdrawn.")
    return redirect("pta:pta_approvals")
