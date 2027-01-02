"""Money coming in, moving between places and being checked.

Every change starts with ``open_books``, which locks the one settings row. That
keeps receipt numbers in order and stops two people spending the same money.
"""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import QuerySet, Sum
from django.utils import timezone

from core.models import AcademicYear, Student
from core.services.school_levels import class_cohort

from ..models import (
    DecisionStatus,
    PaymentMethod,
    PtaCharge,
    PtaCheck,
    PtaDue,
    PtaReceipt,
    PtaRequest,
    PtaSpending,
    PtaTransfer,
)
from .officers import display_name, lock_settings, record_event

ZERO = Decimal("0.00")
Kind = PtaReceipt.Kind


def cedis(amount):
    return f"GH₵{amount:,.2f}"


def open_books():
    """Lock the books for a change, or say why they cannot be changed."""
    books = lock_settings()
    if not books.enabled:
        raise ValidationError(
            "The school has switched the PTA portal off. You can read the records, "
            "but not add to them."
        )
    return books


def require_treasurer(officer):
    if not officer.is_treasurer or officer.ended_on:
        raise ValidationError("Only the treasurer can do this.")


def require_chairman(officer):
    if not officer.is_chairman or officer.ended_on:
        raise ValidationError("Only the chairman can do this.")


def clean_amount(amount):
    amount = Decimal(amount)
    if amount <= 0 or amount != amount.quantize(Decimal("0.01"), ROUND_HALF_UP):
        raise ValidationError(
            {"amount": "Enter an amount above zero, in cedis and pesewas."}
        )
    return amount


def clean_past_date(day, field):
    if day > timezone.localdate():
        raise ValidationError({field: "The date cannot be in the future."})
    return day


def squeeze(text):
    return " ".join((text or "").split())


def total(queryset):
    return queryset.aggregate(total=Sum("amount"))["total"] or ZERO


# --- What the PTA holds -----------------------------------------------------


def live_receipts():
    return PtaReceipt.objects.filter(reversed_at__isnull=True)


def live_spending():
    return PtaSpending.objects.filter(
        status=DecisionStatus.APPROVED, reversed_at__isnull=True
    )


def live_refunds():
    return PtaRequest.objects.filter(
        kind=PtaRequest.Kind.REFUND, status=DecisionStatus.APPROVED
    )


def in_period(queryset, field, start=None, end=None):
    if start:
        queryset = queryset.filter(**{f"{field}__gte": start})
    if end:
        queryset = queryset.filter(**{f"{field}__lte": end})
    return queryset


def balances(until=None):
    """Return what should be in cash, mobile money and the bank on a day."""
    totals = defaultdict(lambda: ZERO)
    rows = (
        (live_receipts(), "method", "paid_on", 1),
        (live_refunds(), "method", "refunded_on", -1),
        (live_spending(), "method", "spent_on", -1),
        (PtaTransfer.objects.all(), "to_method", "moved_on", 1),
        (PtaTransfer.objects.all(), "from_method", "moved_on", -1),
    )
    for queryset, place, day, sign in rows:
        found = (
            in_period(queryset, day, end=until)
            .order_by()
            .values_list(place)
            .annotate(total=Sum("amount"))
        )
        for method, amount in found:
            totals[method] += sign * amount
    return {method: totals[method] for method in PaymentMethod.values}


def require_funds(method, amount):
    held = balances()[method]
    if amount > held:
        place = PaymentMethod(method).label.lower()
        raise ValidationError(
            f"The books show only {cedis(held)} in {place}. Record the missing "
            "money or move it there first."
        )


# --- Who is asked to pay ----------------------------------------------------


def students_for(form_codes):
    """Return the enrolled students a due covers, each with their form."""
    chosen = set(form_codes)
    found = []
    students = Student.objects.filter(
        status=Student.EnrollmentStatus.ENROLLED
    ).select_related("class_group")
    for student in students:
        cohort = class_cohort(student.class_group)
        if chosen and (cohort is None or cohort.code not in chosen):
            continue
        found.append((student, cohort))
    return found


def _is_for_an_earlier_year(due):
    """True when students have moved up since a due for chosen forms was approved."""
    if not due.form_codes or not due.decided_at:
        return False
    year = AcademicYear.objects.filter(is_current=True).first()
    return bool(year) and timezone.localdate(due.decided_at) < year.start_date


def missing_students(due):
    """Students the due covers who have not been added to it yet."""
    if _is_for_an_earlier_year(due):
        return []
    added = set(due.charges.values_list("student_id", flat=True))
    return [row for row in students_for(due.form_codes) if row[0].pk not in added]


def charge_students(due):
    rows = [
        PtaCharge(
            due=due,
            student=student,
            student_name=student.full_name,
            admission_no=student.admission_no or "",
            class_name=student.class_group.name if student.class_group else "",
            form_name=cohort.label if cohort else "",
            amount=due.amount,
        )
        for student, cohort in missing_students(due)
    ]
    PtaCharge.objects.bulk_create(rows, batch_size=500)
    return len(rows)


@transaction.atomic
def add_new_students(due, *, treasurer):
    require_treasurer(treasurer)
    open_books()
    due = PtaDue.objects.get(pk=due.pk)
    if due.status != PtaDue.Status.OPEN:
        raise ValidationError("This due is not open.")
    count = charge_students(due)
    if count:
        record_event(
            treasurer.user,
            f"{count} new student{'' if count == 1 else 's'} added to {due.title}.",
        )
    return count


def with_payments(charges, until=None):
    """Attach ``paid``, ``refunded``, ``left`` and ``is_excused`` to each charge.

    With ``until``, everything is as it stood at the end of that day.
    """
    if isinstance(charges, QuerySet):
        keys = charges.order_by().values("pk")
    else:
        keys = [charge.pk for charge in charges]
    paid = dict(
        in_period(live_receipts(), "paid_on", end=until)
        .filter(charge__in=keys)
        .order_by()
        .values_list("charge")
        .annotate(total=Sum("amount"))
    )
    refunded = dict(
        in_period(live_refunds(), "refunded_on", end=until)
        .filter(receipt__charge__in=keys, receipt__reversed_at__isnull=True)
        .order_by()
        .values_list("receipt__charge")
        .annotate(total=Sum("amount"))
    )
    charges = list(charges)
    for charge in charges:
        charge.is_excused = bool(charge.excused_at) and (
            until is None or timezone.localdate(charge.excused_at) <= until
        )
        charge.refunded = refunded.get(charge.pk, ZERO)
        charge.paid = paid.get(charge.pk, ZERO) - charge.refunded
        charge.left = (
            ZERO if charge.is_excused else max(charge.amount - charge.paid, ZERO)
        )
    return charges


# --- Receipts ---------------------------------------------------------------


def same_reference(method, reference):
    """Earlier live receipts with this transaction ID."""
    if not reference or method == PaymentMethod.CASH:
        return PtaReceipt.objects.none()
    return live_receipts().filter(method=method, reference__iexact=reference)


def _check_method(values):
    """Return the payment details with the ones that do not apply left out."""
    method = values["method"]
    errors = {}
    reference = squeeze(values.get("reference"))
    network = values.get("network") or ""
    phone = squeeze(values.get("payer_phone"))
    if method == PaymentMethod.CASH:
        return {"reference": "", "network": "", "payer_phone": ""}
    if not reference:
        errors["reference"] = "Enter the transaction ID."
    if method == PaymentMethod.MOBILE_MONEY:
        if not network:
            errors["network"] = "Choose the network."
        if not phone:
            errors["payer_phone"] = "Enter the number that paid."
    else:
        network = phone = ""
    if errors:
        raise ValidationError(errors)
    return {"reference": reference, "network": network, "payer_phone": phone}


def _create_receipt(books, *, treasurer, amount, method, paid_on, **values):
    books.last_receipt += 1
    books.save(update_fields=["last_receipt"])
    receipt = PtaReceipt.objects.create(
        number=f"PTA-{books.last_receipt:06d}",
        amount=amount,
        method=method,
        paid_on=paid_on,
        recorded_by=treasurer.user,
        recorded_by_name=display_name(treasurer.user),
        **values,
    )
    record_event(
        treasurer.user,
        f"Receipt {receipt.number} recorded: {cedis(amount)} "
        f"{receipt.get_kind_display().lower()}, {receipt.get_method_display().lower()}.",
    )
    return receipt


def _already_recorded(submission_key, **expected):
    """Return the receipt when the same form is sent twice."""
    receipt = PtaReceipt.objects.filter(submission_key=submission_key).first()
    if receipt and any(getattr(receipt, key) != val for key, val in expected.items()):
        raise ValidationError("Open the form again and retry.")
    return receipt


@transaction.atomic
def record_dues_payment(
    charge, *, treasurer, amount, method, paid_on, submission_key, payer_type,
    payer_name="", reference_checked=False, **details,
):
    """Record money received for one student and give it a receipt number."""
    require_treasurer(treasurer)
    books = open_books()
    existing = _already_recorded(submission_key, charge_id=charge.pk)
    if existing:
        return existing
    amount = clean_amount(amount)
    clean_past_date(paid_on, "paid_on")
    if books.paused_on and paid_on >= books.paused_on:
        raise ValidationError(
            f"The chairman paused collection on {books.paused_on:%d %b %Y}. Only "
            "money received before that day can be recorded."
        )
    charge = PtaCharge.objects.select_related("due", "student").get(pk=charge.pk)
    if charge.due.status != PtaDue.Status.OPEN:
        raise ValidationError("This due is not open.")
    if charge.excused_at:
        raise ValidationError("This student has been excused from this due.")
    left = with_payments([charge])[0].left
    if amount > left:
        raise ValidationError(
            {
                "amount": (
                    f"Only {cedis(left)} is left to pay. Record anything extra as a "
                    "donation."
                )
            }
        )
    checked = _check_method({"method": method, **details})
    _check_reference_use(method, checked["reference"], reference_checked)
    payer_name = squeeze(payer_name)
    if payer_type == PtaReceipt.Payer.STUDENT:
        payer_name = charge.student_name
    elif not payer_name:
        raise ValidationError({"payer_name": "Enter the name of the person paying."})
    return _create_receipt(
        books,
        treasurer=treasurer,
        amount=amount,
        method=method,
        paid_on=paid_on,
        kind=Kind.DUES,
        charge=charge,
        project=charge.due.project,
        payer_type=payer_type,
        payer_name=payer_name,
        submission_key=submission_key,
        **checked,
    )


def _check_reference_use(method, reference, reference_checked):
    """One transfer may cover several children, so a repeat is only a warning."""
    used = list(same_reference(method, reference).values_list("number", flat=True)[:5])
    if used and not reference_checked:
        raise ValidationError(
            {
                "reference": (
                    f"This transaction ID is already on {', '.join(used)}. If one "
                    "transfer paid for several students, tick the box below and save "
                    "again."
                )
            }
        )


@transaction.atomic
def record_donation(
    *, treasurer, amount, method, paid_on, submission_key, payer_name, project=None,
    reference_checked=False, **details,
):
    require_treasurer(treasurer)
    books = open_books()
    existing = _already_recorded(submission_key, kind=Kind.DONATION)
    if existing:
        return existing
    amount = clean_amount(amount)
    clean_past_date(paid_on, "paid_on")
    checked = _check_method({"method": method, **details})
    _check_reference_use(method, checked["reference"], reference_checked)
    return _create_receipt(
        books,
        treasurer=treasurer,
        amount=amount,
        method=method,
        paid_on=paid_on,
        kind=Kind.DONATION,
        project=project,
        payer_type=PtaReceipt.Payer.OTHER,
        payer_name=squeeze(payer_name),
        submission_key=submission_key,
        **checked,
    )


@transaction.atomic
def record_opening_balance(*, treasurer, amount, method, paid_on, submission_key):
    """Record money the PTA already had before it started using SUKORA."""
    require_treasurer(treasurer)
    books = open_books()
    existing = _already_recorded(submission_key, kind=Kind.OPENING)
    if existing:
        return existing
    amount = clean_amount(amount)
    clean_past_date(paid_on, "paid_on")
    if live_receipts().filter(kind=Kind.OPENING, method=method).exists():
        raise ValidationError(
            {"method": "Money brought forward is already recorded for this place."}
        )
    return _create_receipt(
        books,
        treasurer=treasurer,
        amount=amount,
        method=method,
        paid_on=paid_on,
        kind=Kind.OPENING,
        submission_key=submission_key,
    )


# --- Moving and checking money ----------------------------------------------


@transaction.atomic
def record_transfer(
    *, treasurer, from_method, to_method, amount, moved_on, submission_key, reference=""
):
    require_treasurer(treasurer)
    open_books()
    existing = PtaTransfer.objects.filter(submission_key=submission_key).first()
    if existing:
        return existing
    if from_method == to_method:
        raise ValidationError({"to_method": "Choose a different place."})
    amount = clean_amount(amount)
    clean_past_date(moved_on, "moved_on")
    require_funds(from_method, amount)
    transfer = PtaTransfer.objects.create(
        from_method=from_method,
        to_method=to_method,
        amount=amount,
        moved_on=moved_on,
        reference=squeeze(reference),
        submission_key=submission_key,
        recorded_by=treasurer.user,
        recorded_by_name=display_name(treasurer.user),
    )
    record_event(
        treasurer.user,
        f"{cedis(amount)} moved from {transfer.get_from_method_display().lower()} "
        f"to {transfer.get_to_method_display().lower()}.",
    )
    return transfer


@transaction.atomic
def record_check(*, treasurer, method, checked_on, counted, note=""):
    """Compare money counted, or a statement, with the books on that day."""
    require_treasurer(treasurer)
    open_books()
    clean_past_date(checked_on, "checked_on")
    expected = balances(until=checked_on)[method]
    note = squeeze(note)
    if counted != expected and not note:
        word = "less" if counted < expected else "more"
        raise ValidationError(
            {
                "note": (
                    f"This is {cedis(abs(counted - expected))} {word} than the books "
                    "show. Explain why before saving."
                )
            }
        )
    check = PtaCheck.objects.create(
        method=method,
        checked_on=checked_on,
        expected=expected,
        counted=counted,
        note=note,
        recorded_by=treasurer.user,
        recorded_by_name=display_name(treasurer.user),
    )
    record_event(
        treasurer.user,
        f"{check.get_method_display()} checked for {checked_on:%d %b %Y}: "
        f"{cedis(counted)} found, {cedis(expected)} expected.",
    )
    return check
