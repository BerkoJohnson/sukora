"""Money rules for school fees. Every bill, payment and correction starts here.

Each change locks the student first and a ``NumberSequence`` row second, so two
people working at once cannot bill, refund or number the same thing twice.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AcademicTerm,
    AuditEvent,
    StaffNotification,
    Student,
    UserProfile,
)
from core.permissions import get_campus_scope
from core.services.headmaster import final_approver_role, require_final_say
from core.services.school_levels import class_cohort

from .models import (
    BillLine,
    CashClosing,
    FeeItem,
    FeePrice,
    FeeRequest,
    NumberSequence,
    Payment,
    PaymentMethod,
    StudentBill,
)

Kind = FeeRequest.Kind
Status = FeeRequest.Status
ZERO = Decimal("0.00")
BILL_CREDIT_KINDS = (Kind.DISCOUNT, Kind.SCHOLARSHIP)


def _display_name(user):
    return user.get_full_name() or user.get_username()


def _audit(actor, summary, *, target, **metadata):
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.FINANCE,
        target_type=type(target).__name__,
        target_id=target.pk,
        summary=summary,
        metadata={key: str(value) for key, value in metadata.items()},
    )


def _clean_amount(amount):
    amount = Decimal(amount)
    if amount != amount.quantize(Decimal("0.01"), ROUND_HALF_UP) or amount <= 0:
        raise ValidationError({"amount": "Enter an amount above zero, in cedis and pesewas."})
    return amount


def _lock_student(student_pk):
    return Student.all_objects.select_for_update().get(pk=student_pk)


def _lock_sequence(name):
    NumberSequence.objects.get_or_create(name=name)
    return NumberSequence.objects.select_for_update().get(name=name)


def _take_numbers(sequence, prefix, count=1):
    first = sequence.value + 1
    sequence.value += count
    sequence.save(update_fields=["value"])
    return [f"{prefix}-{number:06d}" for number in range(first, first + count)]


# --- Balances ---------------------------------------------------------------


@dataclass
class BillState:
    """A bill with the discounts and payments that count towards it."""

    bill: StudentBill
    charged: Decimal
    discount: Decimal = ZERO
    paid: Decimal = ZERO

    @property
    def net(self):
        return self.charged - self.discount

    @property
    def left(self):
        return self.net - self.paid

    @property
    def days_overdue(self):
        return max((timezone.localdate() - self.bill.due_on).days, 0)


@dataclass
class Account:
    """One student's money: what was billed, what came in, and what is left."""

    bills: list = field(default_factory=list)
    paid: Decimal = ZERO
    refunded: Decimal = ZERO

    @property
    def billed(self):
        return sum((state.net for state in self.bills), ZERO)

    @property
    def balance(self):
        """Positive when the student owes, negative when the school holds money."""
        return self.billed - self.paid + self.refunded

    @property
    def owing(self):
        return max(self.balance, ZERO)

    @property
    def credit(self):
        return max(-self.balance, ZERO)

    def share_payments(self):
        """Put the money received against the oldest bills first."""
        money = max(self.paid - self.refunded, ZERO)
        for state in self.bills:
            state.paid = min(money, state.net)
            money -= state.paid


def _sum_by(queryset, key):
    return {
        row[key]: row["total"]
        for row in queryset.order_by().values(key).annotate(total=Sum("amount"))
    }


def _money_rows(students):
    """Return the payments, refunds and discounts that count, for ``students``."""
    approved = FeeRequest.objects.filter(student__in=students, status=Status.APPROVED)
    return (
        Payment.objects.filter(student__in=students, reversed_at__isnull=True),
        approved.filter(kind=Kind.REFUND),
        approved.filter(kind__in=BILL_CREDIT_KINDS, bill__cancelled_at__isnull=True),
    )


def load_accounts(students):
    """Return ``{student_id: Account}`` for a queryset or list of students."""
    payments, refunds, discounts = _money_rows(students)
    accounts = defaultdict(Account)
    discount_by_bill = _sum_by(discounts, "bill_id")
    bills = (
        StudentBill.objects.filter(student__in=students, cancelled_at__isnull=True)
        .select_related("term", "term__academic_year")
        .annotate(charged=Sum("lines__amount"))
        .order_by("due_on", "created_at", "number")
    )
    for bill in bills:
        accounts[bill.student_id].bills.append(
            BillState(bill, bill.charged, discount_by_bill.get(bill.pk, ZERO))
        )
    for student_id, total in _sum_by(payments, "student_id").items():
        accounts[student_id].paid = total
    for student_id, total in _sum_by(refunds, "student_id").items():
        accounts[student_id].refunded = total
    for account in accounts.values():
        account.share_payments()
    return dict(accounts)


def account_for(student):
    return load_accounts([student]).get(student.pk) or Account()


def balances(students):
    """Return ``{student_id: balance}`` without loading each bill."""
    payments, refunds, discounts = _money_rows(students)
    charges = BillLine.objects.filter(student__in=students, cancelled=False)
    totals = defaultdict(lambda: ZERO)
    for rows, sign in ((charges, 1), (refunds, 1), (payments, -1), (discounts, -1)):
        for student_id, total in _sum_by(rows, "student_id").items():
            totals[student_id] += sign * total
    return dict(totals)


# --- Prices and billing -----------------------------------------------------


def _level_rank(level, cohort):
    """Say how closely ``level`` fits a class year, or None if it does not."""
    if level == AcademicTerm.LevelChoice.ALL:
        return 0
    if cohort is None:
        return None
    return {cohort.school_level: 1, cohort.code: 2}.get(level)


def term_covers_class(term, class_group):
    return _level_rank(term.level, class_cohort(class_group)) is not None


def prices_for(prices, cohort, residency):
    """Pick one price per fee: the closest class year, then day or boarding."""
    chosen = {}
    for price in prices:
        rank = _level_rank(price.level, cohort)
        if rank is None or price.residency not in ("", residency):
            continue
        fit = (rank, bool(price.residency))
        if price.item_id not in chosen or fit > chosen[price.item_id][0]:
            chosen[price.item_id] = (fit, price)
    return sorted(
        (price for _fit, price in chosen.values()), key=lambda price: price.item.name
    )


@transaction.atomic
def save_price(price, *, fee_name, actor):
    """Save a new or changed price, adding the fee when its name is new."""
    fee_name = " ".join(fee_name.split())
    item = FeeItem.objects.filter(name__iexact=fee_name).first()
    price.item = item or FeeItem.objects.create(name=fee_name)
    is_new = price._state.adding
    before = (
        "" if is_new else str(FeePrice.objects.values_list("amount", flat=True).get(pk=price.pk))
    )
    price.full_clean()
    price.save()
    _audit(
        actor,
        f"Fee price {'added' if is_new else 'changed'}: {price}.",
        target=price,
        before=before,
        amount=price.amount,
    )
    return price


@transaction.atomic
def delete_price(price, *, actor):
    _audit(actor, f"Fee price removed: {price}.", target=price, amount=price.amount)
    price.delete()


@dataclass
class BillPreview:
    student: Student
    prices: list
    already_billed: bool

    @property
    def total(self):
        return sum((price.amount for price in self.prices), ZERO)


def preview_bills(class_group, term, students):
    """Work out what each student would be billed, leaving out fees already billed."""
    prices = list(FeePrice.objects.filter(term=term).select_related("item"))
    billed = defaultdict(set)
    for student_id, item_id in BillLine.objects.filter(
        student__in=students, term=term, cancelled=False
    ).values_list("student_id", "item_id"):
        billed[student_id].add(item_id)
    cohort = class_cohort(class_group)
    return [
        BillPreview(
            student,
            [
                price
                for price in prices_for(prices, cohort, student.residency)
                if price.item_id not in billed[student.pk]
            ],
            bool(billed[student.pk]),
        )
        for student in students
    ]


@transaction.atomic
def bill_class(class_group, term, students, *, due_on, expected_total, actor):
    """Bill the students shown in a preview, at the total that was shown."""
    if not term_covers_class(term, class_group):
        raise ValidationError(f"{term} is not a term for {class_group.name}.")
    if due_on < timezone.localdate():
        raise ValidationError({"due_on": "Choose today or a later date."})
    locked = list(
        students.select_for_update(of=("self",)).order_by("pk")
    )
    previews = [row for row in preview_bills(class_group, term, locked) if row.prices]
    total = sum((row.total for row in previews), ZERO)
    if total != expected_total:
        raise ValidationError(
            "The prices or students changed after this preview. "
            "Check the new amounts and bill again."
        )
    if not previews:
        raise ValidationError("There is nothing new to bill for this class.")

    numbers = _take_numbers(_lock_sequence("bill"), "B", len(previews))
    name = _display_name(actor)
    today = timezone.localdate()
    bills = [
        StudentBill(
            number=number,
            student=row.student,
            term=term,
            class_name=class_group.name,
            residency=row.student.residency,
            issued_on=today,
            due_on=due_on,
            created_by=actor,
            created_by_name=name,
        )
        for number, row in zip(numbers, previews)
    ]
    StudentBill.objects.bulk_create(bills)
    BillLine.objects.bulk_create(
        [
            BillLine(
                bill=bill,
                student=row.student,
                term=term,
                item=price.item,
                amount=price.amount,
            )
            for bill, row in zip(bills, previews)
            for price in row.prices
        ]
    )
    _audit(
        actor,
        f"{len(bills)} student(s) in {class_group.name} billed for {term}.",
        target=term,
        class_group=class_group.name,
        first_bill=numbers[0],
        last_bill=numbers[-1],
        total=total,
    )
    return bills


# --- Money owed before SUKORA -----------------------------------------------

OPENING_FEE_NAME = "Balance brought forward"


@transaction.atomic
def record_opening_balance(student, amount, *, term, actor, note=""):
    """Bill what a student already owed when the school started here (D49).

    Each student has at most one, so the same list cannot be entered twice.
    """
    require_final_say(actor, "enter opening balances")
    amount = _clean_amount(amount)
    item = FeeItem.objects.filter(name__iexact=OPENING_FEE_NAME).first()
    item = item or FeeItem.objects.create(name=OPENING_FEE_NAME)
    student = _lock_student(student.pk)
    if BillLine.objects.filter(student=student, item=item, cancelled=False).exists():
        raise ValidationError(
            f"{student.full_name} already has an opening balance."
        )
    today = timezone.localdate()
    bill = StudentBill.objects.create(
        number=_take_numbers(_lock_sequence("bill"), "B")[0],
        student=student,
        term=term,
        class_name=student.class_group.name if student.class_group else "",
        residency=student.residency,
        issued_on=today,
        due_on=today,
        created_by=actor,
        created_by_name=_display_name(actor),
    )
    BillLine.objects.create(
        bill=bill, student=student, term=term, item=item, amount=amount
    )
    _audit(
        actor,
        f"Opening balance of GHS {amount} entered for {student.full_name}.",
        target=bill,
        note=note,
    )
    return bill


# --- Payments and cash ------------------------------------------------------


def _assert_cash_open(day, campus):
    if CashClosing.objects.filter(day=day, campus=campus).exists():
        raise ValidationError(
            f"Cash for {day:%d %b %Y} is already closed, so no more cash can be "
            "added to that day."
        )


def _check_reference(method, reference, field_name="reference"):
    if method != PaymentMethod.CASH and not reference:
        raise ValidationError(
            {field_name: "Enter the bank or mobile money reference."}
        )


@transaction.atomic
def record_payment(
    student,
    *,
    amount,
    method,
    paid_on,
    submission_key,
    actor,
    reference="",
    payer_name="",
):
    """Record money received. Sending the same form twice returns one payment."""
    amount = _clean_amount(amount)
    reference = " ".join((reference or "").split())
    _check_reference(method, reference)
    if paid_on > timezone.localdate():
        raise ValidationError({"paid_on": "The payment date cannot be in the future."})

    student = _lock_student(student.pk)
    existing = Payment.objects.filter(submission_key=submission_key).first()
    if existing is not None:
        if existing.student_id != student.pk:
            raise ValidationError("Open the payment form again and retry.")
        return existing
    if (
        reference
        and Payment.objects.filter(
            student=student,
            method=method,
            reference=reference,
            reversed_at__isnull=True,
        ).exists()
    ):
        raise ValidationError(
            {"reference": "This reference is already recorded for this student."}
        )
    campus = get_campus_scope(actor)
    # Closing cash takes the same lock, so a payment cannot slip past the count.
    sequence = _lock_sequence("receipt")
    if method == PaymentMethod.CASH:
        _assert_cash_open(paid_on, campus)
    payment = Payment.objects.create(
        receipt_number=_take_numbers(sequence, "R")[0],
        student=student,
        amount=amount,
        method=method,
        reference=reference,
        paid_on=paid_on,
        payer_name=(payer_name or "").strip(),
        campus=campus,
        received_by=actor,
        received_by_name=_display_name(actor),
        submission_key=submission_key,
    )
    _audit(
        actor,
        f"Fee payment {payment.receipt_number} recorded for {student.full_name}.",
        target=payment,
        amount=amount,
        method=method,
        student_id=student.pk,
    )
    return payment


ONLINE_RECEIVER = "Paid online (Paystack)"


@transaction.atomic
def record_online_payment(student, *, amount, reference, submission_key, payer_name=""):
    """Enter money Paystack has confirmed. No member of staff received it."""
    amount = _clean_amount(amount)
    student = _lock_student(student.pk)
    existing = (
        Payment.objects.filter(submission_key=submission_key).first()
        or Payment.objects.filter(
            student=student,
            method=PaymentMethod.MOBILE_MONEY,
            reference=reference,
            reversed_at__isnull=True,
        ).first()
    )
    if existing is not None:
        return existing
    sequence = _lock_sequence("receipt")
    payment = Payment.objects.create(
        receipt_number=_take_numbers(sequence, "R")[0],
        student=student,
        amount=amount,
        method=PaymentMethod.MOBILE_MONEY,
        reference=reference,
        paid_on=timezone.localdate(),
        payer_name=payer_name,
        received_by=None,
        received_by_name=ONLINE_RECEIVER,
        submission_key=submission_key,
    )
    _audit(
        None,
        f"Online fee payment {payment.receipt_number} for {student.full_name}.",
        target=payment,
        amount=amount,
        method=PaymentMethod.MOBILE_MONEY,
        student_id=student.pk,
    )
    return payment


@dataclass
class CashDay:
    received: Decimal
    refunded: Decimal
    closing: Optional[CashClosing]

    @property
    def expected(self):
        return self.received - self.refunded


def cash_day(day, campus):
    """Return one office's cash for a day, and its closing if there is one."""
    closing = CashClosing.objects.filter(day=day, campus=campus).first()
    counts = Q(reversed_at__isnull=True)
    if closing:
        # A later reversal must not change a day that was already counted.
        counts |= Q(reversed_at__gt=closing.created_at)
    received = Payment.objects.filter(
        counts, paid_on=day, campus=campus, method=PaymentMethod.CASH
    ).aggregate(total=Sum("amount"))["total"]
    refunded = FeeRequest.objects.filter(
        refunded_on=day,
        refund_campus=campus,
        refund_method=PaymentMethod.CASH,
        kind=Kind.REFUND,
        status=Status.APPROVED,
    ).aggregate(total=Sum("amount"))["total"]
    return CashDay(received or ZERO, refunded or ZERO, closing)


@transaction.atomic
def close_cash(day, *, counted, actor, note=""):
    """Record the cash counted for a day and stop more being added to it."""
    if day > timezone.localdate():
        raise ValidationError({"day": "Choose today or an earlier date."})
    if counted < 0:
        raise ValidationError({"counted": "Enter the amount counted."})
    campus = get_campus_scope(actor)
    _lock_sequence("receipt")
    _assert_cash_open(day, campus)
    expected = cash_day(day, campus).expected
    note = (note or "").strip()
    if counted != expected and not note:
        word = "short" if counted < expected else "over"
        raise ValidationError(
            {
                "note": (
                    f"The cash is GH₵{abs(counted - expected):,.2f} {word}. "
                    "Explain why before closing."
                )
            }
        )
    closing = CashClosing.objects.create(
        day=day,
        campus=campus,
        expected=expected,
        counted=counted,
        note=note,
        closed_by=actor,
        closed_by_name=_display_name(actor),
    )
    _audit(
        actor,
        f"Fees cash closed for {day:%d %b %Y}.",
        target=closing,
        expected=expected,
        counted=counted,
    )
    return closing


def payment_mode_totals(start, end, campus):
    """Return fees received and refunded by each mode of payment.

    Reversed payments are left out, so a later reversal changes earlier totals.
    ``campus`` limits the money to one office; None adds every office together.
    """
    received = Payment.objects.filter(
        reversed_at__isnull=True, paid_on__range=(start, end)
    )
    refunded = FeeRequest.objects.filter(
        kind=Kind.REFUND, status=Status.APPROVED, refunded_on__range=(start, end)
    )
    if campus:
        received = received.filter(campus=campus)
        refunded = refunded.filter(refund_campus=campus)
    received = _sum_by(received, "method")
    refunded = _sum_by(refunded, "refund_method")
    rows = [
        {
            "label": label,
            "received": received.get(method, ZERO),
            "refunded": refunded.get(method, ZERO),
            "kept": received.get(method, ZERO) - refunded.get(method, ZERO),
        }
        for method, label in PaymentMethod.choices
    ]
    total = {
        key: sum((row[key] for row in rows), ZERO)
        for key in ("received", "refunded", "kept")
    }
    return rows, total


# --- Requests for the Headmaster --------------------------------------------


def _check_request(fee_request):
    """Check a request against the account as it stands now."""
    kind = fee_request.kind
    bill, payment = fee_request.bill, fee_request.payment
    if kind in (*BILL_CREDIT_KINDS, Kind.CANCEL_BILL):
        if bill.cancelled_at:
            raise ValidationError("This bill has already been cancelled.")
    if kind == Kind.REVERSAL and payment.reversed_at:
        raise ValidationError("This payment has already been reversed.")
    if kind == Kind.REFUND:
        credit = account_for(fee_request.student).credit
        if fee_request.amount > credit:
            raise ValidationError(
                {"amount": f"Only GH₵{credit:,.2f} is held on this account."}
            )
    if kind in BILL_CREDIT_KINDS:
        state = next(
            state
            for state in account_for(fee_request.student).bills
            if state.bill.pk == bill.pk
        )
        if fee_request.amount > state.net:
            raise ValidationError(
                {"amount": f"This bill is only GH₵{state.net:,.2f}."}
            )


def _notify(users, *, actor, title, message):
    StaffNotification.objects.bulk_create(
        [
            StaffNotification(
                user=user,
                kind=StaffNotification.Kind.GENERAL,
                title=title,
                message=message,
                url=reverse("finance:fees_requests"),
            )
            for user in users
            if user is not None and user.is_active and user.pk != actor.pk
        ]
    )


@transaction.atomic
def open_request(
    student,
    *,
    kind,
    reason,
    actor,
    amount=None,
    bill=None,
    payment=None,
    refund_method="",
    refund_reference="",
):
    """Ask the Headmaster to approve a correction. No money moves yet."""
    student = _lock_student(student.pk)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give a reason."})
    if kind == Kind.REVERSAL:
        bill = None
        payment = Payment.objects.get(pk=payment.pk, student=student)
        amount = payment.amount
    elif kind == Kind.REFUND:
        bill = payment = None
        refund_reference = " ".join((refund_reference or "").split())
        if refund_method not in PaymentMethod.values:
            raise ValidationError({"refund_method": "Choose how it will be paid."})
        _check_reference(refund_method, refund_reference, "refund_reference")
    else:
        payment = None
        bill = StudentBill.objects.get(pk=bill.pk, student=student)
        if kind == Kind.CANCEL_BILL:
            amount = bill.lines.aggregate(total=Sum("amount"))["total"]

    fee_request = FeeRequest(
        kind=kind,
        student=student,
        bill=bill,
        payment=payment,
        amount=_clean_amount(amount),
        reason=reason,
        requested_by=actor,
        requested_by_name=_display_name(actor),
    )
    if kind == Kind.REFUND:
        fee_request.refund_method = refund_method
        fee_request.refund_reference = refund_reference
        fee_request.refund_campus = get_campus_scope(actor)
    _check_request(fee_request)
    if FeeRequest.objects.filter(
        student=student, kind=kind, bill=bill, payment=payment, status=Status.PENDING
    ).exists():
        raise ValidationError("The same request is already waiting for approval.")
    fee_request.save()
    label = fee_request.get_kind_display()
    _audit(
        actor,
        f"{label} requested for {student.full_name}.",
        target=fee_request,
        amount=fee_request.amount,
        student_id=student.pk,
    )
    _notify(
        [
            profile.user
            for profile in UserProfile.objects.filter(
                role=final_approver_role()
            ).select_related("user")
        ],
        actor=actor,
        title=f"{label} to approve",
        message=(
            f"{student.full_name} ({student.admission_no}), "
            f"GH₵{fee_request.amount:,.2f}."
        ),
    )
    return fee_request


def _lock_request(fee_request):
    student = _lock_student(fee_request.student_id)
    fee_request = (
        FeeRequest.objects.select_for_update(of=("self",))
        .select_related("bill", "payment", "requested_by")
        .get(pk=fee_request.pk)
    )
    if fee_request.status != Status.PENDING:
        raise ValidationError("This request has already been dealt with.")
    fee_request.student = student
    return fee_request


def _close_request(fee_request, *, status, actor, note=""):
    fee_request.status = status
    fee_request.decided_by = actor
    fee_request.decided_by_name = _display_name(actor)
    fee_request.decided_at = timezone.now()
    fee_request.decision_note = (note or "").strip()
    fee_request.self_decided = (
        status == Status.APPROVED and fee_request.requested_by_id == actor.pk
    )
    fee_request.save()
    outcome = fee_request.get_status_display().lower()
    label = fee_request.get_kind_display()
    _audit(
        actor,
        f"{label} {outcome} for {fee_request.student.full_name}.",
        target=fee_request,
        amount=fee_request.amount,
        student_id=fee_request.student_id,
        self_decided=fee_request.self_decided,
    )
    _notify(
        [fee_request.requested_by],
        actor=actor,
        title=f"{label} {outcome}",
        message=(
            f"{fee_request.student.full_name}, GH₵{fee_request.amount:,.2f}."
        ),
    )
    return fee_request


@transaction.atomic
def approve_request(fee_request, *, actor, note=""):
    """Approve a request and make its change to the student's account."""
    fee_request = _lock_request(fee_request)
    _check_request(fee_request)
    now = timezone.now()
    if fee_request.kind == Kind.REVERSAL:
        fee_request.payment.reversed_at = now
        fee_request.payment.save(update_fields=["reversed_at", "updated_at"])
    elif fee_request.kind == Kind.CANCEL_BILL:
        fee_request.bill.cancelled_at = now
        fee_request.bill.save(update_fields=["cancelled_at", "updated_at"])
        fee_request.bill.lines.update(cancelled=True)
    elif fee_request.kind == Kind.REFUND:
        fee_request.refunded_on = timezone.localdate()
        if fee_request.refund_method == PaymentMethod.CASH:
            _lock_sequence("receipt")
            _assert_cash_open(fee_request.refunded_on, fee_request.refund_campus)
    return _close_request(
        fee_request, status=Status.APPROVED, actor=actor, note=note
    )


@transaction.atomic
def reject_request(fee_request, *, actor, note):
    if not (note or "").strip():
        raise ValidationError("Give a reason for rejecting this request.")
    return _close_request(
        _lock_request(fee_request), status=Status.REJECTED, actor=actor, note=note
    )


@transaction.atomic
def cancel_request(fee_request, *, actor):
    return _close_request(
        _lock_request(fee_request), status=Status.CANCELLED, actor=actor
    )
