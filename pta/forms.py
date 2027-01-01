from decimal import Decimal
from uuid import uuid4

from django import forms
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from core.models import SchoolConfiguration
from core.services.school_levels import school_cohorts

from .models import Network, PaymentMethod, PtaProject, PtaReceipt

MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTO_PIXELS = 25_000_000
# Many phones save a JPEG that Pillow calls MPO.
PHOTO_FORMATS = {"JPEG": "jpg", "MPO": "jpg", "PNG": "png"}
PHONE_HELP = "For example 024 123 4567."


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class PtaForm(forms.Form):
    """Give every control the school's usual look."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
                continue
            widget.attrs.setdefault("class", "student-form-control")
            if isinstance(widget, forms.Textarea):
                widget.attrs.update(rows=3)
            if isinstance(field, forms.DecimalField):
                widget.attrs.setdefault("step", "0.01")


def amount_field(label="Amount (GH₵)", **kwargs):
    return forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        label=label,
        **kwargs,
    )


def method_field(label="Paid by", **kwargs):
    return forms.ChoiceField(
        choices=PaymentMethod.choices, initial=PaymentMethod.CASH, label=label, **kwargs
    )


def date_field(label, **kwargs):
    return forms.DateField(
        label=label, widget=DateInput(), initial=timezone.localdate, **kwargs
    )


def key_field():
    return forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)


def note_field(label="Reason", **kwargs):
    return forms.CharField(
        label=label, max_length=500, widget=forms.Textarea(), **kwargs
    )


class ProjectField(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        super().__init__(
            queryset=PtaProject.objects.filter(finished_on__isnull=True),
            required=False,
            empty_label="No project (general use)",
            label="Project",
            **kwargs,
        )


# --- People and settings ----------------------------------------------------


class OfficerForm(PtaForm):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    username = forms.CharField(
        max_length=150,
        validators=[UnicodeUsernameValidator()],
        help_text=(
            "They sign in with this. Someone who held a PTA position before can use "
            "the same username again."
        ),
    )
    email = forms.EmailField(required=False, label="Email (if they have one)")


class PaymentDetailsForm(PtaForm):
    name = forms.CharField(
        max_length=150,
        required=False,
        label="Name of the PTA",
        help_text="Printed at the top of receipts and reports.",
    )
    momo_network = forms.ChoiceField(
        choices=[("", "Not used"), *Network.choices],
        required=False,
        label="Mobile money network",
    )
    momo_number = forms.CharField(
        max_length=20, required=False, label="Mobile money number", help_text=PHONE_HELP
    )
    momo_name = forms.CharField(
        max_length=150, required=False, label="Name on the mobile money account"
    )
    bank_name = forms.CharField(max_length=100, required=False, label="Bank")
    bank_branch = forms.CharField(max_length=100, required=False, label="Branch")
    bank_account_name = forms.CharField(
        max_length=150, required=False, label="Name on the bank account"
    )
    bank_account_number = forms.CharField(
        max_length=40, required=False, label="Bank account number"
    )

    def clean(self):
        data = super().clean()
        for number, others in (
            ("momo_number", ("momo_network", "momo_name")),
            ("bank_account_number", ("bank_name", "bank_account_name")),
        ):
            fields = (number, *others)
            if any(data.get(field) for field in fields):
                for field in fields:
                    if not data.get(field) and field not in self.errors:
                        self.add_error(field, "Fill this in too, or clear the others.")
        return data


class PauseForm(PtaForm):
    reason = forms.CharField(
        max_length=300,
        label="Why is collection stopping?",
        help_text="The treasurer and secretary will see this.",
    )


# --- Dues and money in ------------------------------------------------------


class ProjectForm(PtaForm):
    name = forms.CharField(max_length=150, label="Project name")
    description = forms.CharField(
        max_length=500, required=False, widget=forms.Textarea(), label="What it is for"
    )
    budget = amount_field("Budget (GH₵), if agreed", required=False)
    is_finished = forms.BooleanField(required=False, label="This project is finished")


class DueForm(PtaForm):
    title = forms.CharField(
        max_length=120, label="Name of the due", help_text="For example Borehole 2027."
    )
    amount = amount_field("Amount for each student (GH₵)")
    everyone = forms.TypedChoiceField(
        label="Who is asked to pay",
        choices=[("yes", "Every student"), ("no", "Only the forms I choose")],
        coerce=lambda value: value == "yes",
        initial="yes",
        widget=forms.RadioSelect,
    )
    form_codes = forms.MultipleChoiceField(
        required=False, label="Forms", widget=forms.CheckboxSelectMultiple
    )
    project = ProjectField()
    agreed_on = date_field("Date of the meeting that agreed it")
    agreement_note = note_field(
        "What was agreed",
        required=False,
        help_text="For example the minutes reference, or any GES approval.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        levels = SchoolConfiguration.get_solo().enabled_levels
        self.fields["form_codes"].choices = [
            (cohort.code, cohort.label) for cohort in school_cohorts(levels)
        ]
        self.fields["everyone"].widget.attrs.pop("class", None)

    def clean(self):
        data = super().clean()
        everyone = data.pop("everyone", None)
        if everyone:
            data["form_codes"] = []
        elif everyone is False and not data.get("form_codes"):
            if "form_codes" not in self.errors:
                self.add_error("form_codes", "Choose at least one form.")
        return data


class PaymentDetailsMixin(PtaForm):
    """How money came in, for dues and donations."""

    network = forms.ChoiceField(
        choices=[("", "Choose the network"), *Network.choices],
        required=False,
        label="Network",
        help_text="Mobile money only.",
    )
    payer_phone = forms.CharField(
        max_length=20,
        required=False,
        label="Number that paid",
        help_text="Mobile money only.",
    )
    reference = forms.CharField(
        max_length=80,
        required=False,
        label="Transaction ID",
        help_text="Needed for mobile money and bank. Check it against the statement.",
    )
    reference_checked = forms.BooleanField(
        required=False,
        label="One transfer paid for several students. I have checked it.",
    )


class DuesPaymentForm(PaymentDetailsMixin):
    amount = amount_field()
    paid_on = date_field("Date paid")
    payer_type = forms.ChoiceField(
        choices=PtaReceipt.Payer.choices,
        label="Who paid",
        help_text="Choose The student if the student supports themselves.",
    )
    payer_name = forms.CharField(
        max_length=200,
        required=False,
        label="Name of the person paying",
        help_text="Leave blank if the student paid.",
    )
    method = method_field()
    submission_key = key_field()
    field_order = [
        "amount", "paid_on", "payer_type", "payer_name", "method", "network",
        "payer_phone", "reference", "reference_checked",
    ]


class DonationForm(PaymentDetailsMixin):
    payer_name = forms.CharField(max_length=200, label="Who gave it")
    amount = amount_field()
    paid_on = date_field("Date received")
    project = ProjectField()
    method = method_field()
    submission_key = key_field()
    field_order = [
        "payer_name", "amount", "paid_on", "project", "method", "network",
        "payer_phone", "reference", "reference_checked",
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields[
            "reference_checked"
        ].label = "One transfer covered several receipts. I have checked it."


class OpeningBalanceForm(PtaForm):
    method = method_field("Where the money is")
    amount = amount_field()
    paid_on = date_field("Date you counted it")
    submission_key = key_field()


class TransferForm(PtaForm):
    from_method = method_field("From")
    to_method = method_field("To")
    amount = amount_field()
    moved_on = date_field("Date")
    reference = forms.CharField(
        max_length=80, required=False, label="Deposit slip or transaction ID"
    )
    submission_key = key_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["to_method"].initial = PaymentMethod.BANK


class CheckForm(PtaForm):
    method = method_field("What you checked")
    checked_on = date_field("Date of the count or statement")
    counted = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0"),
        label="Amount you found (GH₵)",
    )
    note = note_field(
        "Note", required=False, help_text="Needed if it does not match the books."
    )


# --- Spending and corrections -----------------------------------------------


class SpendingForm(PtaForm):
    purpose = forms.CharField(max_length=300, label="What it was for")
    paid_to = forms.CharField(max_length=200, label="Who was paid")
    amount = amount_field()
    spent_on = date_field("Date paid")
    method = method_field()
    reference = forms.CharField(
        max_length=80, required=False, label="Transaction ID or cheque number"
    )
    project = ProjectField()
    photo = forms.ImageField(
        required=False,
        label="Photo of the receipt",
        help_text="JPEG or PNG, up to 5 MB.",
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png"}),
    )
    submission_key = key_field()

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if not photo:
            return None
        if photo.size > MAX_PHOTO_BYTES:
            raise ValidationError("The photo must be 5 MB or smaller.")
        try:
            photo.seek(0)
            with Image.open(photo) as image:
                extension = PHOTO_FORMATS.get(image.format)
                pixels = image.width * image.height
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
            raise ValidationError("Choose a JPEG or PNG photo.") from error
        finally:
            photo.seek(0)
        if not extension:
            raise ValidationError("Choose a JPEG or PNG photo.")
        if pixels > MAX_PHOTO_PIXELS:
            raise ValidationError("The photo must be 25 megapixels or smaller.")
        # The stored ending comes from what the file is, not what it was called.
        photo.name = f"receipt.{extension}"
        return photo


class CorrectionForm(PtaForm):
    reason = note_field()


class RefundForm(PtaForm):
    amount = amount_field("Amount to give back (GH₵)")
    method = method_field("Give it back by")
    reason = note_field()


class DecisionForm(PtaForm):
    note = note_field("Note", required=False)


# --- Reports ----------------------------------------------------------------


class PeriodForm(PtaForm):
    date_from = forms.DateField(label="From", widget=DateInput())
    date_to = forms.DateField(label="To", widget=DateInput())

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "Choose a date after the start date.")
        return data


class ShareForm(PeriodForm):
    title = forms.CharField(
        max_length=150, label="Title", help_text="For example First term summary."
    )
    message = forms.CharField(
        max_length=1000,
        required=False,
        label="Message to the school",
        widget=forms.Textarea(),
    )
    field_order = ["title", "date_from", "date_to", "message"]


class EnableForm(PtaForm):
    understood = forms.BooleanField(
        label=(
            "I understand that PTA dues are voluntary, that no student may lose any "
            "school service for not paying, and that the school must follow the "
            "current instructions of GES and the courts."
        )
    )
