"""School fees: prices, student bills, payments and the requests that correct them.

A student's balance is never stored. ``finance.services`` works it out from
these rows, so a bill or payment is kept for good and corrected by an approved
``FeeRequest`` instead of being edited or deleted.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import Lower

from core.models import AcademicTerm, BaseModel, Student


def money_field(**kwargs):
    return models.DecimalField(max_digits=10, decimal_places=2, **kwargs)


def positive_money_field(**kwargs):
    return money_field(validators=[MinValueValidator(Decimal("0.01"))], **kwargs)


def staff_field(related_name):
    """Link to the member of staff; their name is stored beside it for good."""
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name=related_name,
    )


class KeptRecord(BaseModel):
    """A money record that can be corrected but never deleted."""

    class Meta:
        abstract = True

    def delete(self, *args, **kwargs):
        raise ValidationError("Fee records cannot be deleted.")


class NumberSequence(models.Model):
    """The last number given out. Its row is locked while a number is taken."""

    name = models.CharField(max_length=20, primary_key=True)
    value = models.PositiveBigIntegerField(default=0)


class FeeItem(BaseModel):
    """Something the school charges for, such as Tuition."""

    name = models.CharField(max_length=80)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(Lower("name"), name="unique_fee_item_name")
        ]

    def __str__(self):
        return self.name


class FeePrice(BaseModel):
    """What one fee costs in a term. A blank residency means day and boarding."""

    term = models.ForeignKey(
        AcademicTerm, on_delete=models.PROTECT, related_name="fee_prices"
    )
    item = models.ForeignKey(FeeItem, on_delete=models.PROTECT, related_name="prices")
    level = models.CharField(
        max_length=10,
        choices=AcademicTerm.LevelChoice.choices,
        default=AcademicTerm.LevelChoice.ALL,
    )
    residency = models.CharField(
        max_length=10, choices=Student.ResidencyStatus.choices, blank=True, default=""
    )
    amount = positive_money_field()

    class Meta:
        ordering = ["item__name", "level", "residency"]
        constraints = [
            models.UniqueConstraint(
                fields=["term", "item", "level", "residency"],
                name="unique_fee_price",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="fee_price_positive"
            ),
        ]

    @property
    def level_label(self):
        if self.level == AcademicTerm.LevelChoice.ALL:
            return "All class years"
        return self.get_level_display()

    @property
    def residency_label(self):
        return self.get_residency_display() or "Day and boarding"

    def __str__(self):
        return f"{self.item} · {self.level_label} · {self.residency_label}"


class StudentBill(KeptRecord):
    """What a student was asked to pay, at the prices on the day it was sent."""

    number = models.CharField(max_length=20, unique=True)
    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="fee_bills"
    )
    term = models.ForeignKey(
        AcademicTerm, on_delete=models.PROTECT, related_name="fee_bills"
    )
    class_name = models.CharField(max_length=20, blank=True)
    residency = models.CharField(max_length=10)
    issued_on = models.DateField()
    due_on = models.DateField()
    created_by = staff_field("fee_bills_created")
    created_by_name = models.CharField(max_length=200)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["due_on", "created_at", "number"]

    def __str__(self):
        return self.number


class BillLine(BaseModel):
    """One fee on a bill. Student and term are repeated to stop double billing."""

    bill = models.ForeignKey(
        StudentBill, on_delete=models.PROTECT, related_name="lines"
    )
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="+")
    term = models.ForeignKey(AcademicTerm, on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey(FeeItem, on_delete=models.PROTECT, related_name="+")
    amount = positive_money_field()
    cancelled = models.BooleanField(default=False)

    class Meta:
        ordering = ["item__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "term", "item"],
                condition=models.Q(cancelled=False),
                name="unique_fee_billed_once",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="bill_line_positive"
            ),
        ]


class PaymentMethod(models.TextChoices):
    CASH = "cash", "Cash"
    BANK = "bank", "Bank"
    MOBILE_MONEY = "mobile_money", "Mobile money"


class Payment(KeptRecord):
    """Money received for a student. The receipt number is never used again."""

    receipt_number = models.CharField(max_length=20, unique=True)
    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="fee_payments"
    )
    amount = positive_money_field()
    method = models.CharField(max_length=15, choices=PaymentMethod.choices)
    reference = models.CharField(max_length=80, blank=True, default="")
    paid_on = models.DateField()
    payer_name = models.CharField(max_length=200, blank=True, default="")
    campus = models.ForeignKey(
        "core.Campus",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="fee_payments",
        help_text="The office that took the money. Blank is the main office.",
    )
    received_by = staff_field("fee_payments_received")
    received_by_name = models.CharField(max_length=200)
    submission_key = models.UUIDField(
        unique=True, help_text="Stops one form being recorded twice."
    )
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-paid_on", "-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="fee_payment_positive"
            ),
            models.UniqueConstraint(
                fields=["student", "method", "reference"],
                condition=models.Q(reversed_at__isnull=True) & ~models.Q(reference=""),
                name="unique_fee_payment_reference",
            ),
        ]

    def __str__(self):
        return self.receipt_number


class OnlinePayment(KeptRecord):
    """A mobile money payment a parent started through Paystack (D53).

    It becomes a ``Payment`` only after Paystack itself confirms the money.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting"
        PAID = "paid", "Paid"
        FAILED = "failed", "Not paid"
        TEST = "test", "Test only"
        REVIEW = "review", "Needs checking"

    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="online_payments"
    )
    phone_number = models.CharField(max_length=17)
    amount = positive_money_field()
    reference = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    provider_status = models.CharField(max_length=30, blank=True, default="")
    note = models.CharField(max_length=200, blank=True, default="")
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="online_payments",
    )
    checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.reference


class FeeRequest(KeptRecord):
    """A correction for an administrator to approve.

    An approved discount or refund is itself the money record; an approved
    reversal or cancellation marks its payment or bill.
    """

    class Kind(models.TextChoices):
        DISCOUNT = "discount", "Discount"
        SCHOLARSHIP = "scholarship", "Scholarship"
        REVERSAL = "reversal", "Payment reversal"
        CANCEL_BILL = "cancel_bill", "Bill cancellation"
        REFUND = "refund", "Refund"

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    kind = models.CharField(max_length=15, choices=Kind.choices)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="fee_requests"
    )
    bill = models.ForeignKey(
        StudentBill,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="requests",
    )
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="requests",
    )
    amount = positive_money_field()
    reason = models.CharField(max_length=500)
    refund_method = models.CharField(
        max_length=15, choices=PaymentMethod.choices, blank=True, default=""
    )
    refund_reference = models.CharField(max_length=80, blank=True, default="")
    refund_campus = models.ForeignKey(
        "core.Campus",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="fee_refunds",
        help_text="The office that pays the refund. Blank is the main office.",
    )
    refunded_on = models.DateField(null=True, blank=True)
    requested_by = staff_field("fee_requests_made")
    requested_by_name = models.CharField(max_length=200)
    decided_by = staff_field("fee_requests_decided")
    decided_by_name = models.CharField(max_length=200, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default="")
    self_decided = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="fee_request_positive"
            )
        ]

    def __str__(self):
        return f"{self.get_kind_display()} for {self.student}"


class CashClosing(KeptRecord):
    """One office's cash count for one day. Nothing is added to it afterwards."""

    day = models.DateField()
    campus = models.ForeignKey(
        "core.Campus",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cash_closings",
        help_text="Blank is the main office.",
    )
    expected = money_field()
    counted = money_field(validators=[MinValueValidator(0)])
    note = models.CharField(max_length=500, blank=True, default="")
    closed_by = staff_field("fee_cash_closings")
    closed_by_name = models.CharField(max_length=200)

    class Meta:
        ordering = ["-day"]
        constraints = [
            models.UniqueConstraint(
                fields=["day", "campus"], name="unique_cash_closing_campus"
            ),
            models.UniqueConstraint(
                fields=["day"],
                condition=models.Q(campus__isnull=True),
                name="unique_cash_closing_main",
            ),
        ]

    @property
    def difference(self):
        return self.counted - self.expected

    @property
    def shortage(self):
        return max(-self.difference, Decimal("0.00"))
