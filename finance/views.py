"""School fees pages for the bursar, administrators and the Headmaster."""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from core.models import AcademicTerm, ClassGroup, Student
from core.permissions import (
    ADMIN_ROLES,
    FINANCE_ROLES,
    filter_queryset_by_campus,
    filter_queryset_by_student_campus,
    get_campus_scope,
    role_required,
)
from core.services.headmaster import (
    final_approver_name,
    has_final_say,
    require_final_say,
)
from core.views import paginate_queryset

from . import services
from .forms import (
    BillRunForm,
    CashClosingForm,
    ClassPriceForm,
    FeePriceForm,
    FeeRequestForm,
    PaymentForm,
    PaymentModesForm,
    term_choices,
)
from .models import CashClosing, FeeItem, FeePrice, FeeRequest, Payment, StudentBill

Kind = FeeRequest.Kind
Status = FeeRequest.Status
SEARCH_LIMIT = 25


def _students(user):
    """Every student the user may handle, including those who have left."""
    return filter_queryset_by_student_campus(
        user, Student.all_objects.select_related("class_group")
    )


def _enrolled(user):
    return _students(user).filter(status=Student.EnrollmentStatus.ENROLLED)


def _for_user(user, queryset):
    return filter_queryset_by_student_campus(
        user, queryset.select_related("student", "student__class_group"), "student"
    )


def _add_errors(form, error):
    """Show a money rule's error beside the field it is about."""
    if not hasattr(error, "message_dict"):
        form.add_error(None, error.messages)
        return
    for name, field_messages in error.message_dict.items():
        form.add_error(name if name in form.fields else None, field_messages)


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
def dashboard_view(request):
    query = request.GET.get("q", "").strip()
    students = _students(request.user)
    results = []
    if len(query) >= 2:
        results = list(
            students.filter(
                Q(full_name__icontains=query) | Q(admission_no__icontains=query)
            ).order_by("full_name")[: SEARCH_LIMIT + 1]
        )
        found = services.balances(results)
        for student in results:
            balance = found.get(student.pk, services.ZERO)
            student.fees_owing = max(balance, services.ZERO)
            student.fees_credit = max(-balance, services.ZERO)
    totals = services.balances(students).values()
    today = timezone.localdate()
    received_today = (
        _for_user(request.user, Payment.objects.all())
        .filter(paid_on=today, reversed_at__isnull=True)
        .aggregate(total=Sum("amount"))["total"]
    )
    return render(
        request,
        "finance/dashboard.html",
        {
            "query": query,
            "results": results[:SEARCH_LIMIT],
            "has_more": len(results) > SEARCH_LIMIT,
            "received_today": received_today or services.ZERO,
            "total_owing": sum((t for t in totals if t > 0), services.ZERO),
            "total_credit": -sum((t for t in totals if t < 0), services.ZERO),
            "waiting_count": _for_user(request.user, FeeRequest.objects.all())
            .filter(status=Status.PENDING)
            .count(),
        },
    )


# --- Prices -----------------------------------------------------------------


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
def prices_view(request):
    terms = list(term_choices())
    term_pk = request.GET.get("term", "")
    term = next((t for t in terms if str(t.pk) == term_pk), None) or next(
        (t for t in terms if t.is_current), terms[0] if terms else None
    )
    return render(
        request,
        "finance/prices.html",
        {
            "terms": terms,
            "term": term,
            "prices": FeePrice.objects.filter(term=term).select_related("item"),
            "can_edit": has_final_say(request.user),
        },
    )


def _save_price(request, form):
    """Save the price typed in ``form``. Return it, or None after an error."""
    if not form.is_valid():
        return None
    try:
        price = services.save_price(
            form.instance, fee_name=form.cleaned_data["fee_name"], actor=request.user
        )
    except ValidationError as error:
        _add_errors(form, error)
        return None
    messages.success(request, "Price saved. Bills already sent stay the same.")
    return price


def _prices_url(term_pk):
    return f"{reverse('finance:fees_prices')}?term={term_pk}"


@login_required
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
def price_form_view(request, price_pk=None):
    require_final_say(request.user, "set fee prices")
    price = (
        get_object_or_404(FeePrice.objects.select_related("item"), pk=price_pk)
        if price_pk
        else None
    )
    initial = {}
    if price is None:
        requested = request.GET.get("term")
        term = AcademicTerm.objects.filter(is_current=True).order_by("-start_date")
        initial["term"] = requested or term.values_list("pk", flat=True).first()
    form = FeePriceForm(request.POST or None, instance=price, initial=initial)
    if request.method == "POST" and (saved := _save_price(request, form)):
        return redirect(_prices_url(saved.term_id))
    return render(
        request,
        "finance/price_form.html",
        {"form": form, "price": price, "fee_names": FeeItem.objects.all()},
    )


@login_required
@role_required(*ADMIN_ROLES)
@require_POST
def price_delete_view(request, price_pk):
    require_final_say(request.user, "set fee prices")
    price = get_object_or_404(FeePrice.objects.select_related("item"), pk=price_pk)
    term_pk = price.term_id
    services.delete_price(price, actor=request.user)
    messages.success(request, "Price removed. Bills already sent stay the same.")
    return redirect(_prices_url(term_pk))


# --- Billing ----------------------------------------------------------------


@login_required
@role_required(*FINANCE_ROLES)
@require_http_methods(["GET", "POST"])
def bill_run_view(request):
    """Preview a class from the address, then bill it from the preview.

    A missing price can be added here too. That form keeps the class and term in
    the address, so the preview opens again with the new price.
    """
    adding_price = request.POST.get("action") == "add_price"
    if adding_price:
        require_final_say(request.user, "set fee prices")
    classes = (
        ClassGroup.objects.filter(
            pk__in=_enrolled(request.user).values("class_group_id")
        )
        .select_related("programme")
        .order_by("name")
    )
    billing = request.method == "POST" and not adding_price
    data = request.POST if billing else request.GET
    form = BillRunForm(data if "class_group" in data else None, classes=classes)
    context = {"form": form}
    if form.is_bound and form.is_valid():
        term = form.cleaned_data["term"]
        class_group = form.cleaned_data["class_group"]
        students = (
            _enrolled(request.user)
            .filter(class_group=class_group)
            .order_by("full_name")
        )
        if has_final_say(request.user):
            price_form = ClassPriceForm(
                request.POST if adding_price else None,
                term=term,
                class_group=class_group,
                auto_id="price-%s",
            )
            if adding_price and _save_price(request, price_form):
                return redirect(request.get_full_path())
            context.update({"price_form": price_form, "fee_names": FeeItem.objects.all()})
        if billing:
            try:
                expected = Decimal(request.POST.get("expected_total", ""))
            except InvalidOperation:
                expected = Decimal("-1")
            try:
                bills = services.bill_class(
                    class_group,
                    term,
                    students,
                    due_on=form.cleaned_data["due_on"],
                    expected_total=expected,
                    actor=request.user,
                )
            except ValidationError as error:
                _add_errors(form, error)
            else:
                count = len(bills)
                messages.success(
                    request,
                    f"{count} student{'' if count == 1 else 's'} in "
                    f"{class_group.name} billed.",
                )
                return redirect("finance:fees_bill_run")
        previews = services.preview_bills(class_group, term, list(students))
        context.update(
            {
                "previews": previews,
                "class_group": class_group,
                "new_count": sum(1 for row in previews if row.prices),
                "total": sum((row.total for row in previews), services.ZERO),
                "no_price": any(
                    not row.prices and not row.already_billed for row in previews
                ),
                "price_setter": final_approver_name(),
            }
        )
    return render(request, "finance/bill_run.html", context)


# --- One student ------------------------------------------------------------


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
def student_account_view(request, student_pk):
    student = get_object_or_404(_students(request.user), pk=student_pk)
    account = services.account_for(student)
    for state in account.bills:
        state.lines = list(state.bill.lines.select_related("item"))
    return render(
        request,
        "finance/student_account.html",
        {
            "student": student,
            "account": account,
            "today": timezone.localdate(),
            "payments": student.fee_payments.all(),
            "cancelled_bills": student.fee_bills.filter(cancelled_at__isnull=False),
            "fee_requests": student.fee_requests.select_related("bill", "payment"),
        },
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_http_methods(["GET", "POST"])
def payment_create_view(request, student_pk):
    student = get_object_or_404(_students(request.user), pk=student_pk)
    form = PaymentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            payment = services.record_payment(
                student, actor=request.user, **form.cleaned_data
            )
        except ValidationError as error:
            _add_errors(form, error)
        else:
            messages.success(request, f"Payment recorded. Receipt {payment}.")
            return redirect("finance:fees_receipt", payment_pk=payment.pk)
    return render(
        request,
        "finance/payment_form.html",
        {
            "form": form,
            "student": student,
            "account": services.account_for(student),
        },
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
def receipt_view(request, payment_pk):
    payment = get_object_or_404(
        _for_user(request.user, Payment.objects.all()), pk=payment_pk
    )
    return render(
        request,
        "finance/receipt.html",
        {"payment": payment, "account": services.account_for(payment.student)},
    )


# --- Requests ---------------------------------------------------------------


def _record_of(student, model, pk):
    try:
        return get_object_or_404(model, pk=pk, student=student)
    except ValidationError:
        raise Http404("Unknown record.") from None


@login_required
@role_required(*FINANCE_ROLES)
@require_http_methods(["GET", "POST"])
def request_create_view(request, student_pk, kind):
    """Ask for a discount, refund, reversal or cancellation."""
    student = get_object_or_404(_students(request.user), pk=student_pk)
    if kind not in Kind.values or kind == Kind.SCHOLARSHIP:
        raise Http404("Unknown request.")
    target = {}
    if kind in (Kind.DISCOUNT, Kind.CANCEL_BILL):
        target["bill"] = _record_of(student, StudentBill, request.GET.get("bill"))
    elif kind == Kind.REVERSAL:
        target["payment"] = _record_of(student, Payment, request.GET.get("payment"))
    account = services.account_for(student)
    initial = {"amount": account.credit} if kind == Kind.REFUND else {}
    form = FeeRequestForm(request.POST or None, kind=kind, initial=initial)
    if request.method == "POST" and form.is_valid():
        values = {"kind": kind, **form.cleaned_data}
        try:
            services.open_request(student, actor=request.user, **target, **values)
        except ValidationError as error:
            _add_errors(form, error)
        else:
            messages.success(request, "Request sent for approval.")
            return redirect("finance:fees_student_account", student_pk=student.pk)
    return render(
        request,
        "finance/request_form.html",
        {
            "form": form,
            "student": student,
            "account": account,
            "title": {
                Kind.DISCOUNT: "Discount or scholarship",
                Kind.CANCEL_BILL: "Cancel a bill",
                Kind.REVERSAL: "Reverse a payment",
                Kind.REFUND: "Refund",
            }[kind],
            "kind": kind,
            **target,
        },
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
def requests_view(request):
    show_all = request.GET.get("show") == "all"
    fee_requests = _for_user(
        request.user, FeeRequest.objects.select_related("bill", "payment")
    )
    if not show_all:
        fee_requests = fee_requests.filter(status=Status.PENDING)
    page, pagination_query = paginate_queryset(
        fee_requests.order_by("-created_at"), request, per_page=20
    )
    return render(
        request,
        "finance/requests.html",
        {
            "requests_page": page,
            "pagination_query": pagination_query,
            "show_all": show_all,
            "can_approve": has_final_say(request.user),
        },
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_POST
def request_decide_view(request, request_pk):
    fee_request = get_object_or_404(
        _for_user(request.user, FeeRequest.objects.all()), pk=request_pk
    )
    action = request.POST.get("action")
    note = request.POST.get("note", "")[:500]
    if not (action == "cancel" and fee_request.requested_by_id == request.user.pk):
        require_final_say(request.user, "decide this request")
    try:
        if action == "approve":
            services.approve_request(fee_request, actor=request.user, note=note)
            messages.success(request, "Request approved.")
        elif action == "reject":
            services.reject_request(fee_request, actor=request.user, note=note)
            messages.success(request, "Request rejected.")
        elif action == "cancel":
            services.cancel_request(fee_request, actor=request.user)
            messages.success(request, "Request cancelled.")
        else:
            messages.error(request, "Choose what to do with this request.")
    except ValidationError as error:
        for message in error.messages:
            messages.error(request, message)
    return redirect("finance:fees_requests")


# --- Reports ----------------------------------------------------------------


def _owing_rows(students):
    """Describe each student who owes, with the most owed first."""
    owing = {
        student_id
        for student_id, balance in services.balances(students).items()
        if balance > 0
    }
    accounts = services.load_accounts(list(owing))
    rows = []
    for student in Student.all_objects.filter(pk__in=owing).select_related("class_group"):
        account = accounts[student.pk]
        unpaid = [state for state in account.bills if state.left > 0]
        rows.append(
            {
                "student": student,
                "owing": account.owing,
                "overdue": sum(
                    (state.left for state in unpaid if state.days_overdue),
                    services.ZERO,
                ),
                "days_overdue": max(
                    (state.days_overdue for state in unpaid), default=0
                ),
                "unpaid": unpaid,
            }
        )
    return sorted(rows, key=lambda row: (-row["owing"], row["student"].full_name))


def _age_bands(rows):
    bands = [
        ["Not yet due", services.ZERO],
        ["1 to 30 days late", services.ZERO],
        ["31 to 60 days late", services.ZERO],
        ["More than 60 days late", services.ZERO],
    ]
    for row in rows:
        # Money owed beyond the bills, such as a payment reversed after a refund,
        # has no due date and counts as not yet due.
        bands[0][1] += row["owing"] - sum(
            (state.left for state in row["unpaid"]), services.ZERO
        )
        for state in row["unpaid"]:
            days = state.days_overdue
            band = 0 if not days else 1 if days <= 30 else 2 if days <= 60 else 3
            bands[band][1] += state.left
    return [{"label": label, "total": total} for label, total in bands]


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
def owing_view(request):
    students = _students(request.user)
    classes = ClassGroup.objects.filter(
        pk__in=students.values("class_group_id")
    ).order_by("name")
    class_pk = request.GET.get("class", "")
    class_group = next((c for c in classes if str(c.pk) == class_pk), None)
    if class_group:
        students = students.filter(class_group=class_group)
    rows = _owing_rows(students)
    parameters = request.GET.copy()
    parameters.pop("page", None)
    return render(
        request,
        "finance/owing.html",
        {
            "rows_page": Paginator(rows, 50).get_page(request.GET.get("page")),
            "pagination_query": parameters.urlencode(),
            "classes": classes,
            "class_group": class_group,
            "bands": _age_bands(rows),
            "total": sum((row["owing"] for row in rows), services.ZERO),
        },
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_http_methods(["GET", "POST"])
def cash_closing_view(request):
    today = timezone.localdate()
    try:
        day = parse_date(request.GET.get("day", "")) or today
    except ValueError:
        day = today
    day = min(day, today)
    campus = get_campus_scope(request.user)
    form = CashClosingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.close_cash(day, actor=request.user, **form.cleaned_data)
        except ValidationError as error:
            _add_errors(form, error)
        else:
            messages.success(request, f"Cash closed for {day:%d %b %Y}.")
            return redirect(f"{request.path}?day={day.isoformat()}")
    closings = filter_queryset_by_campus(
        request.user, CashClosing.objects.select_related("campus")
    )
    page, pagination_query = paginate_queryset(closings, request, per_page=20)
    return render(
        request,
        "finance/cash_closing.html",
        {
            "day": day,
            "today": today,
            "cash": services.cash_day(day, campus),
            "office": campus.name if campus else "Main office",
            "form": form,
            "closings_page": page,
            "pagination_query": pagination_query,
        },
    )


@login_required
@role_required(*FINANCE_ROLES)
@require_GET
def payment_modes_view(request):
    """Totals for cash, bank and mobile money, this month unless dates are chosen."""
    today = timezone.localdate()
    dates = {"date_from": today.replace(day=1), "date_to": today}
    is_chosen = "date_from" in request.GET or "date_to" in request.GET
    form = PaymentModesForm(request.GET if is_chosen else None, initial=dates)
    if form.is_valid():
        dates = form.cleaned_data
    campus = get_campus_scope(request.user)
    rows, total = services.payment_mode_totals(
        dates["date_from"], dates["date_to"], campus
    )
    return render(
        request,
        "finance/payment_modes.html",
        {
            "form": form,
            "dates": dates,
            "rows": rows,
            "total": total,
            "office": campus.name if campus else "Whole school",
        },
    )
