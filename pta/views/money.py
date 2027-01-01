"""Projects, dues, receipts, donations and where the money is."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.views import paginate_queryset

from ..access import CHAIRMAN, TREASURER, officer_required
from ..forms import (
    CheckForm,
    DonationForm,
    DueForm,
    DuesPaymentForm,
    OpeningBalanceForm,
    ProjectForm,
    TransferForm,
)
from ..models import (
    PaymentMethod,
    PtaCharge,
    PtaCheck,
    PtaDue,
    PtaProject,
    PtaReceipt,
    PtaRequest,
    PtaTransfer,
)
from ..services import approvals, money, reports
from .officers import add_errors, say_errors

STUDENT_FILTERS = (
    ("", "Everyone"),
    ("none", "Not paid"),
    ("part", "Part paid"),
    ("paid", "Paid in full"),
    ("excused", "Excused"),
    ("no_parent", "No parent linked"),
)


def save_form(request, form, save, *, title, button, back, done, intro=""):
    """Run one form page: check it, save it, then go to what was saved."""
    if request.method == "POST" and form.is_valid():
        try:
            saved = save(**form.cleaned_data)
        except ValidationError as error:
            add_errors(form, error)
        else:
            return done(saved)
    return render(
        request,
        "pta/form.html",
        {
            "form": form, "title": title, "button": button, "back": back,
            "intro": intro,
        },
    )


# --- Projects ---------------------------------------------------------------


@officer_required()
@require_GET
def projects_view(request):
    return render(request, "pta/projects.html", {"projects": reports.project_progress()})


@officer_required(CHAIRMAN)
@require_http_methods(["GET", "POST"])
def project_form_view(request, project_pk=None):
    project = get_object_or_404(PtaProject, pk=project_pk) if project_pk else None
    initial = (
        {
            "name": project.name,
            "description": project.description,
            "budget": project.budget,
            "is_finished": bool(project.finished_on),
        }
        if project
        else None
    )
    form = ProjectForm(request.POST or None, initial=initial)
    if not project:
        del form.fields["is_finished"]

    def done(saved):
        messages.success(request, f"{saved.name} saved.")
        return redirect("pta:pta_projects")

    return save_form(
        request,
        form,
        lambda **data: approvals.save_project(
            project, chairman=request.pta_officer, **data
        ),
        title="Change project" if project else "New project",
        button="Save",
        back="pta:pta_projects",
        done=done,
    )


# --- Dues -------------------------------------------------------------------


@officer_required()
@require_GET
def dues_view(request):
    dues = list(PtaDue.objects.select_related("project"))
    for due in dues:
        if due.status in (PtaDue.Status.OPEN, PtaDue.Status.CLOSED):
            due.progress = reports.due_progress(due)
    return render(request, "pta/dues.html", {"dues": dues})


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def due_create_view(request):
    def done(due):
        messages.success(request, "Sent to the chairman for approval.")
        return redirect("pta:pta_due", due_pk=due.pk)

    return save_form(
        request,
        DueForm(request.POST or None),
        lambda **data: approvals.propose_due(treasurer=request.pta_officer, **data),
        title="New due",
        intro="Dues are for each student and are voluntary. The chairman approves it "
        "before anyone is asked to pay.",
        button="Send to the chairman",
        back="pta:pta_dues",
        done=done,
    )


def form_names(due):
    """Name the forms a due covers, using the school's own choices."""
    if not due.form_codes:
        return "Every student"
    labels = dict(DueForm().fields["form_codes"].choices)
    return ", ".join(labels.get(code, code) for code in due.form_codes)


@officer_required()
@require_GET
def due_view(request, due_pk):
    due = get_object_or_404(PtaDue.objects.select_related("project"), pk=due_pk)
    is_live = due.status in (PtaDue.Status.OPEN, PtaDue.Status.CLOSED)
    context = {"due": due, "form_names": form_names(due), "is_live": is_live}
    if is_live:
        context.update(progress=reports.due_progress(due), **reports.class_progress(due))
    if due.status == PtaDue.Status.OPEN and request.pta_officer.is_treasurer:
        context["missing_count"] = len(money.missing_students(due))
    if due.status == PtaDue.Status.PENDING:
        context["student_count"] = len(money.students_for(due.form_codes))
    return render(request, "pta/due.html", context)


def _matches(charge, wanted):
    if wanted == "excused":
        return bool(charge.excused_at)
    if wanted == "no_parent":
        return not charge.parent_name
    if charge.excused_at:
        return False
    if wanted == "paid":
        return not charge.left
    if wanted == "part":
        return charge.left > 0 and charge.paid > 0
    return charge.paid <= 0


@officer_required(CHAIRMAN, TREASURER)
@require_GET
def due_students_view(request, due_pk):
    """Who has paid. The secretary never opens this page."""
    due = get_object_or_404(PtaDue, pk=due_pk)
    charges = due.charges.select_related("student__guardian")
    query = request.GET.get("q", "").strip()
    class_name = request.GET.get("class", "")
    wanted = request.GET.get("show", "")
    classes = sorted(set(due.charges.order_by().values_list("class_name", flat=True)))
    if query:
        charges = charges.filter(
            Q(student_name__icontains=query) | Q(admission_no__icontains=query)
        )
    if class_name:
        charges = charges.filter(class_name=class_name)
    rows = money.with_payments(charges)
    for charge in rows:
        guardian = charge.student.guardian if charge.student else None
        charge.parent_name = guardian.full_name if guardian else ""
    if wanted in dict(STUDENT_FILTERS) and wanted:
        rows = [charge for charge in rows if _matches(charge, wanted)]
    parameters = request.GET.copy()
    parameters.pop("page", None)
    return render(
        request,
        "pta/due_students.html",
        {
            "due": due,
            "charges_page": Paginator(rows, 50).get_page(request.GET.get("page")),
            "pagination_query": parameters.urlencode(),
            "left": sum((charge.left for charge in rows), money.ZERO),
            "query": query,
            "class_name": class_name,
            "classes": [name for name in classes if name],
            "wanted": wanted,
            "filters": STUDENT_FILTERS,
        },
    )


@officer_required(TREASURER)
@require_POST
def due_add_students_view(request, due_pk):
    due = get_object_or_404(PtaDue, pk=due_pk)
    try:
        count = money.add_new_students(due, treasurer=request.pta_officer)
    except ValidationError as error:
        say_errors(request, error)
    else:
        messages.success(
            request, f"{count} student{'' if count == 1 else 's'} added."
        )
    return redirect("pta:pta_due", due_pk=due.pk)


@officer_required(CHAIRMAN)
@require_POST
def due_open_view(request, due_pk):
    """Close a due that is finished, or open it again."""
    due = get_object_or_404(PtaDue, pk=due_pk)
    try:
        approvals.set_due_open(
            due, request.POST.get("open") == "yes", chairman=request.pta_officer
        )
    except ValidationError as error:
        say_errors(request, error)
    return redirect("pta:pta_due", due_pk=due.pk)


# --- One student's due ------------------------------------------------------


def _charge(charge_pk):
    charge = get_object_or_404(
        PtaCharge.objects.select_related("due", "student__guardian"), pk=charge_pk
    )
    return money.with_payments([charge])[0]


@officer_required(CHAIRMAN, TREASURER)
@require_GET
def charge_view(request, charge_pk):
    charge = _charge(charge_pk)
    return render(
        request,
        "pta/charge.html",
        {
            "charge": charge,
            "receipts": charge.receipts.all(),
            "requests": PtaRequest.objects.filter(
                Q(charge=charge) | Q(receipt__charge=charge)
            ).select_related("receipt"),
            "other_charges": money.with_payments(
                PtaCharge.objects.filter(student=charge.student)
                .exclude(pk=charge.pk)
                .select_related("due")
                if charge.student_id
                else []
            ),
        },
    )


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def dues_payment_view(request, charge_pk):
    charge = _charge(charge_pk)
    guardian = charge.student.guardian if charge.student else None
    payer = PtaReceipt.Payer
    form = DuesPaymentForm(
        request.POST or None,
        initial={
            "amount": charge.left or None,
            "payer_type": payer.PARENT if guardian else payer.STUDENT,
            "payer_name": guardian.full_name if guardian else "",
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            receipt = money.record_dues_payment(
                charge, treasurer=request.pta_officer, **form.cleaned_data
            )
        except ValidationError as error:
            add_errors(form, error)
        else:
            messages.success(request, f"Payment recorded. Receipt {receipt}.")
            return redirect("pta:pta_receipt", receipt_pk=receipt.pk)
    return render(
        request,
        "pta/dues_payment.html",
        {"form": form, "charge": charge, "guardian": guardian},
    )


# --- Receipts ---------------------------------------------------------------


@officer_required(CHAIRMAN, TREASURER)
@require_GET
def receipts_view(request):
    receipts = PtaReceipt.objects.select_related("charge__due", "project")
    query = request.GET.get("q", "").strip()
    kind = request.GET.get("kind", "")
    if query:
        receipts = receipts.filter(
            Q(number__icontains=query)
            | Q(reference__icontains=query)
            | Q(payer_name__icontains=query)
            | Q(charge__student_name__icontains=query)
        )
    if kind in PtaReceipt.Kind.values:
        receipts = receipts.filter(kind=kind)
    page, pagination_query = paginate_queryset(receipts, request, per_page=30)
    return render(
        request,
        "pta/receipts.html",
        {
            "receipts_page": page,
            "pagination_query": pagination_query,
            "query": query,
            "kind": kind,
            "kinds": PtaReceipt.Kind.choices,
        },
    )


@officer_required(CHAIRMAN, TREASURER)
@require_GET
def receipt_view(request, receipt_pk):
    receipt = get_object_or_404(
        PtaReceipt.objects.select_related("charge__due", "project"), pk=receipt_pk
    )
    return render(
        request,
        "pta/receipt.html",
        {
            "receipt": receipt,
            "charge": _charge(receipt.charge_id) if receipt.charge_id else None,
            "requests": receipt.requests.all(),
        },
    )


def _to_receipt(request):
    def done(receipt):
        messages.success(request, f"Recorded. Receipt {receipt}.")
        return redirect("pta:pta_receipt", receipt_pk=receipt.pk)

    return done


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def donation_create_view(request):
    return save_form(
        request,
        DonationForm(request.POST or None),
        lambda **data: money.record_donation(treasurer=request.pta_officer, **data),
        title="Record a donation",
        intro="For gifts and fundraising. Student dues are recorded on the student.",
        button="Save and get the receipt",
        back="pta:pta_receipts",
        done=_to_receipt(request),
    )


# --- Where the money is -----------------------------------------------------


@officer_required()
@require_GET
def accounts_view(request):
    held = money.balances()
    checks = PtaCheck.objects.all()
    latest = {check.method: check for check in reversed(list(checks[:60]))}
    return render(
        request,
        "pta/accounts.html",
        {
            "places": [
                {"label": label, "amount": held[method], "check": latest.get(method)}
                for method, label in PaymentMethod.choices
            ],
            "total": sum(held.values(), money.ZERO),
            "transfers": PtaTransfer.objects.all()[:20],
            "checks": checks[:20],
        },
    )


def _to_accounts(request, text):
    def done(_saved):
        messages.success(request, text)
        return redirect("pta:pta_accounts")

    return done


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def opening_create_view(request):
    return save_form(
        request,
        OpeningBalanceForm(request.POST or None),
        lambda **data: money.record_opening_balance(
            treasurer=request.pta_officer, **data
        ),
        title="Money brought forward",
        intro="Money the PTA already had before it started using SUKORA. Record it "
        "once for each place.",
        button="Save",
        back="pta:pta_accounts",
        done=_to_accounts(request, "Money brought forward recorded."),
    )


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def transfer_create_view(request):
    return save_form(
        request,
        TransferForm(request.POST or None),
        lambda **data: money.record_transfer(treasurer=request.pta_officer, **data),
        title="Move money",
        intro="For example, when you take cash to the bank. To undo a mistake, move "
        "the same amount back.",
        button="Save",
        back="pta:pta_accounts",
        done=_to_accounts(request, "Saved."),
    )


@officer_required(TREASURER)
@require_http_methods(["GET", "POST"])
def check_create_view(request):
    return save_form(
        request,
        CheckForm(request.POST or None),
        lambda **data: money.record_check(treasurer=request.pta_officer, **data),
        title="Check the money",
        intro="Count the cash, or read the balance on the statement. SUKORA compares "
        "it with the books.",
        button="Save the check",
        back="pta:pta_accounts",
        done=_to_accounts(request, "Check saved."),
    )
