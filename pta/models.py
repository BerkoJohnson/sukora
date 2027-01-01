"""The PTA's own books: officers, dues, money in, money out and approvals.

These records are kept apart from School Fees. Nobody can delete them; a mistake
is put right by a ``PtaRequest`` that the chairman approves. Balances are never
stored: ``pta.services.money`` works them out from these rows.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from core.models import BaseModel, Student, tenant_upload_path


def money_field(**kwargs):
    return models.DecimalField(max_digits=12, decimal_places=2, **kwargs)


def positive_money_field(**kwargs):
    return money_field(validators=[MinValueValidator(Decimal("0.01"))], **kwargs)


def user_field(related_name):
    """Link to the person; their name is stored beside it for good."""
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name=related_name,
    )


def spending_photo_upload_to(instance, filename):
    """Use a random name, so the file never shows what the person called it."""
    extension = "png" if filename.lower().endswith(".png") else "jpg"
    directory = timezone.now().strftime("pta/receipts/%Y/%m")
    return tenant_upload_path(directory, f"{uuid.uuid4().hex}.{extension}")


def positive_amount(name):
    return models.CheckConstraint(condition=Q(amount__gt=0), name=name)


class KeptRecord(BaseModel):
    """A PTA record that can be corrected but never deleted."""

    class Meta:
        abstract = True

    def delete(self, *args, **kwargs):
        raise ValidationError("PTA records cannot be deleted.")


class PaymentMethod(models.TextChoices):
    """How money moved, and so also the place where it is kept."""

    CASH = "cash", "Cash"
    MOBILE_MONEY = "mobile_money", "Mobile money"
    BANK = "bank", "Bank"


class Network(models.TextChoices):
    MTN = "mtn", "MTN MoMo"
    TELECEL = "telecel", "Telecel Cash"
    AT = "at", "AT Money"


class DecisionStatus(models.TextChoices):
    PENDING = "pending", "Waiting"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Withdrawn"


class PtaSettings(models.Model):
    """One row per school. Every money change locks it, so changes take turns."""

    SOLO_PK = 1

    enabled = models.BooleanField(default=False)
    name = models.CharField(max_length=150, blank=True, default="")
    # Money dated on or after this day is refused until collection starts again.
    paused_on = models.DateField(null=True, blank=True)
    pause_reason = models.CharField(max_length=300, blank=True, default="")
    momo_network = models.CharField(
        max_length=10, choices=Network.choices, blank=True, default=""
    )
    momo_number = models.CharField(max_length=20, blank=True, default="")
    momo_name = models.CharField(max_length=150, blank=True, default="")
    bank_name = models.CharField(max_length=100, blank=True, default="")
    bank_branch = models.CharField(max_length=100, blank=True, default="")
    bank_account_name = models.CharField(max_length=150, blank=True, default="")
    bank_account_number = models.CharField(max_length=40, blank=True, default="")
    last_receipt = models.PositiveBigIntegerField(default=0)
    last_voucher = models.PositiveBigIntegerField(default=0)

    def save(self, *args, **kwargs):
        self.pk = self.SOLO_PK
        super().save(*args, **kwargs)

    @property
    def title(self):
        return self.name or "Parent Teacher Association"

    @property
    def has_payment_details(self):
        return bool(self.momo_number or self.bank_account_number)

    def __str__(self):
        return self.title


class PtaOfficer(KeptRecord):
    """One person's term in a PTA position. A new term is a new row."""

    class Position(models.TextChoices):
        CHAIRMAN = "chairman", "Chairman"
        TREASURER = "treasurer", "Treasurer"
        SECRETARY = "secretary", "Secretary"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="pta_terms"
    )
    position = models.CharField(max_length=10, choices=Position.choices)
    full_name = models.CharField(max_length=200)
    started_on = models.DateField()
    ended_on = models.DateField(null=True, blank=True)
    appointed_by = user_field("pta_officers_appointed")
    appointed_by_name = models.CharField(max_length=200)

    class Meta:
        ordering = ["-started_on", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["position"],
                condition=Q(ended_on__isnull=True),
                name="one_active_pta_officer_per_position",
            ),
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(ended_on__isnull=True),
                name="one_active_pta_term_per_user",
            ),
        ]

    @property
    def is_chairman(self):
        return self.position == self.Position.CHAIRMAN

    @property
    def is_treasurer(self):
        return self.position == self.Position.TREASURER

    @property
    def sees_names(self):
        """The secretary sees totals only, never which students have not paid."""
        return self.position != self.Position.SECRETARY

    def __str__(self):
        return f"{self.full_name} ({self.get_position_display()})"


class PtaEvent(models.Model):
    """The PTA's own history. Never put a student's name in ``summary``."""

    actor = user_field("pta_events")
    actor_name = models.CharField(max_length=200)
    summary = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def delete(self, *args, **kwargs):
        raise ValidationError("PTA history cannot be deleted.")

    def __str__(self):
        return self.summary


class PtaProject(KeptRecord):
    """Something the PTA raises money for, such as a borehole."""

    name = models.CharField(max_length=150, unique=True)
    description = models.CharField(max_length=500, blank=True, default="")
    budget = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    finished_on = models.DateField(null=True, blank=True)

    class Meta:
        ordering = [F("finished_on").asc(nulls_first=True), "name"]

    def __str__(self):
        return self.name


class PtaDue(KeptRecord):
    """An amount the PTA meeting agreed each student should be asked for."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for the chairman"
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"
        REJECTED = "rejected", "Rejected"

    title = models.CharField(max_length=120)
    amount = positive_money_field()
    project = models.ForeignKey(
        PtaProject,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="dues",
    )
    form_codes = models.JSONField(
        default=list, blank=True, help_text="Forms asked to pay. Empty means everyone."
    )
    agreed_on = models.DateField()
    agreement_note = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    requested_by = user_field("pta_dues_requested")
    requested_by_name = models.CharField(max_length=200)
    decided_by = user_field("pta_dues_decided")
    decided_by_name = models.CharField(max_length=200, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        constraints = [positive_amount("pta_due_positive")]

    def __str__(self):
        return self.title


class PtaCharge(KeptRecord):
    """One student's share of a due. The name and class are kept as they were."""

    due = models.ForeignKey(PtaDue, on_delete=models.PROTECT, related_name="charges")
    student = models.ForeignKey(
        Student,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pta_charges",
    )
    student_name = models.CharField(max_length=200)
    admission_no = models.CharField(max_length=50, blank=True, default="")
    class_name = models.CharField(max_length=50, blank=True, default="")
    form_name = models.CharField(max_length=50, blank=True, default="")
    amount = positive_money_field()
    excused_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["class_name", "student_name", "admission_no"]
        constraints = [
            positive_amount("pta_charge_positive"),
            models.UniqueConstraint(
                fields=["due", "student"], name="one_pta_charge_per_student"
            ),
        ]

    def __str__(self):
        return f"{self.student_name} · {self.due}"


class PtaReceipt(KeptRecord):
    """Money the PTA received. Its number is never used again."""

    class Kind(models.TextChoices):
        DUES = "dues", "Dues"
        DONATION = "donation", "Donation"
        OPENING = "opening", "Money brought forward"

    class Payer(models.TextChoices):
        PARENT = "parent", "Parent or guardian"
        STUDENT = "student", "The student"
        OTHER = "other", "Someone else"

    number = models.CharField(max_length=20, unique=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    charge = models.ForeignKey(
        PtaCharge,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="receipts",
    )
    project = models.ForeignKey(
        PtaProject,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="receipts",
    )
    amount = positive_money_field()
    method = models.CharField(max_length=15, choices=PaymentMethod.choices)
    network = models.CharField(
        max_length=10, choices=Network.choices, blank=True, default=""
    )
    payer_phone = models.CharField(max_length=20, blank=True, default="")
    reference = models.CharField(max_length=80, blank=True, default="")
    paid_on = models.DateField()
    payer_type = models.CharField(
        max_length=10, choices=Payer.choices, blank=True, default=""
    )
    payer_name = models.CharField(max_length=200, blank=True, default="")
    recorded_by = user_field("pta_receipts_recorded")
    recorded_by_name = models.CharField(max_length=200)
    submission_key = models.UUIDField(
        unique=True, help_text="Stops one form being recorded twice."
    )
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-paid_on", "-created_at"]
        constraints = [
            positive_amount("pta_receipt_positive"),
            models.CheckConstraint(
                condition=Q(kind="dues", charge__isnull=False)
                | (~Q(kind="dues") & Q(charge__isnull=True)),
                name="pta_dues_receipt_has_charge",
            ),
            models.UniqueConstraint(
                fields=["method"],
                condition=Q(kind="opening", reversed_at__isnull=True),
                name="one_pta_opening_balance_per_place",
            ),
        ]

    def __str__(self):
        return self.number


class PtaSpending(KeptRecord):
    """Money the PTA paid out. It counts only once the chairman approves it."""

    number = models.CharField(max_length=20, unique=True)
    project = models.ForeignKey(
        PtaProject,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="spending",
    )
    purpose = models.CharField(max_length=300)
    paid_to = models.CharField(max_length=200)
    amount = positive_money_field()
    method = models.CharField(max_length=15, choices=PaymentMethod.choices)
    reference = models.CharField(max_length=80, blank=True, default="")
    spent_on = models.DateField()
    photo = models.ImageField(upload_to=spending_photo_upload_to, blank=True)
    status = models.CharField(
        max_length=10, choices=DecisionStatus.choices, default=DecisionStatus.PENDING
    )
    requested_by = user_field("pta_spending_requested")
    requested_by_name = models.CharField(max_length=200)
    decided_by = user_field("pta_spending_decided")
    decided_by_name = models.CharField(max_length=200, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default="")
    submission_key = models.UUIDField(unique=True)
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-spent_on", "-created_at"]
        constraints = [positive_amount("pta_spending_positive")]

    @property
    def counts(self):
        return self.status == DecisionStatus.APPROVED and not self.reversed_at

    def __str__(self):
        return self.number


class PtaRequest(KeptRecord):
    """A correction for the chairman. An approved refund is itself the money record."""

    class Kind(models.TextChoices):
        REVERSE_RECEIPT = "reverse_receipt", "Reverse a receipt"
        REFUND = "refund", "Refund"
        EXCUSE = "excuse", "Excuse a student"
        REVERSE_SPENDING = "reverse_spending", "Reverse spending"

    kind = models.CharField(max_length=20, choices=Kind.choices)
    status = models.CharField(
        max_length=10, choices=DecisionStatus.choices, default=DecisionStatus.PENDING
    )
    receipt = models.ForeignKey(
        PtaReceipt,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="requests",
    )
    charge = models.ForeignKey(
        PtaCharge,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="requests",
    )
    spending = models.ForeignKey(
        PtaSpending,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="requests",
    )
    amount = positive_money_field()
    method = models.CharField(
        max_length=15, choices=PaymentMethod.choices, blank=True, default=""
    )
    refunded_on = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=500)
    requested_by = user_field("pta_requests_made")
    requested_by_name = models.CharField(max_length=200)
    decided_by = user_field("pta_requests_decided")
    decided_by_name = models.CharField(max_length=200, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        constraints = [positive_amount("pta_request_positive")]

    def __str__(self):
        return self.get_kind_display()


class PtaTransfer(KeptRecord):
    """PTA money moved between places, such as cash taken to the bank."""

    from_method = models.CharField(max_length=15, choices=PaymentMethod.choices)
    to_method = models.CharField(max_length=15, choices=PaymentMethod.choices)
    amount = positive_money_field()
    moved_on = models.DateField()
    reference = models.CharField(max_length=80, blank=True, default="")
    recorded_by = user_field("pta_transfers_recorded")
    recorded_by_name = models.CharField(max_length=200)
    submission_key = models.UUIDField(unique=True)

    class Meta:
        ordering = ["-moved_on", "-created_at"]
        constraints = [
            positive_amount("pta_transfer_positive"),
            models.CheckConstraint(
                condition=~Q(from_method=F("to_method")),
                name="pta_transfer_between_places",
            ),
        ]


class PtaCheck(KeptRecord):
    """Cash counted, or a statement read, against what the books say."""

    method = models.CharField(max_length=15, choices=PaymentMethod.choices)
    checked_on = models.DateField()
    expected = money_field()
    counted = money_field(validators=[MinValueValidator(0)])
    note = models.CharField(max_length=500, blank=True, default="")
    recorded_by = user_field("pta_checks_recorded")
    recorded_by_name = models.CharField(max_length=200)

    class Meta:
        ordering = ["-checked_on", "-created_at"]

    @property
    def difference(self):
        return self.counted - self.expected

    @property
    def shortage(self):
        return max(-self.difference, Decimal("0.00"))


class PtaSharedSummary(KeptRecord):
    """What the chairman chose to show the school. The figures never change."""

    title = models.CharField(max_length=150)
    date_from = models.DateField()
    date_to = models.DateField()
    message = models.CharField(max_length=1000, blank=True, default="")
    figures = models.JSONField(encoder=DjangoJSONEncoder)
    shared_by = user_field("pta_summaries_shared")
    shared_by_name = models.CharField(max_length=200)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title
