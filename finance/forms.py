from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django import forms
from django.utils import timezone

from core.models import AcademicTerm, ClassGroup, SchoolConfiguration, Student
from core.services.school_levels import class_cohort, school_cohorts

from .models import CashClosing, FeePrice, FeeRequest, Payment, PaymentMethod
from .services import term_covers_class

Kind = FeeRequest.Kind
CONTROL = {"class": "student-form-control"}


def _date_input():
    return forms.DateInput(
        format="%Y-%m-%d", attrs={"type": "date", "class": "student-form-control"}
    )


def _money_input():
    return forms.NumberInput(attrs={**CONTROL, "min": "0.01", "step": "0.01"})


def _reason_input():
    return forms.Textarea(attrs={"class": "student-form-control min-h-16", "rows": 2})


def term_choices():
    return AcademicTerm.objects.select_related("academic_year").order_by("-start_date")


def _level_choices():
    """All class years, then each level the school runs with its class years."""
    levels = SchoolConfiguration.get_solo().enabled_levels
    labels = dict(AcademicTerm.LevelChoice.choices)
    choices = [(AcademicTerm.LevelChoice.ALL.value, "All class years")]
    seen = set()
    for cohort in school_cohorts(levels):
        if cohort.school_level not in seen:
            seen.add(cohort.school_level)
            choices.append(
                (cohort.school_level, f"All {labels[cohort.school_level]}")
            )
        choices.append((cohort.code, cohort.label))
    return choices


class FeePriceForm(forms.ModelForm):
    fee_name = forms.CharField(
        max_length=80,
        label="Fee",
        help_text="Choose a fee you already use, or type a new one.",
        widget=forms.TextInput(attrs={**CONTROL, "list": "fee-names"}),
    )

    class Meta:
        model = FeePrice
        fields = ("term", "level", "residency", "amount")
        labels = {
            "level": "Class year",
            "residency": "Day or boarding",
            "amount": "Amount (GH₵)",
        }
        help_texts = {
            "level": (
                "A price for one class year is used instead of the price for all "
                "class years."
            ),
        }
        widgets = {
            "term": forms.Select(attrs=CONTROL),
            "level": forms.Select(attrs=CONTROL),
            "residency": forms.Select(attrs=CONTROL),
            "amount": _money_input(),
        }

    field_order = ("term", "fee_name", "level", "residency", "amount")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance._state.adding:
            self.initial.setdefault("fee_name", self.instance.item.name)
        self.fields["term"].queryset = term_choices()
        self.fields["term"].empty_label = "Choose a term"
        choices = _level_choices()
        current = self.instance.level
        if current not in dict(choices):
            choices.append((current, self.instance.get_level_display()))
        self.fields["level"].choices = choices
        self.fields["residency"].choices = [
            ("", "Day and boarding"),
            *Student.ResidencyStatus.choices,
        ]
        if not SchoolConfiguration.for_levels().has_secondary_levels:
            # Basic schools bill everyone alike; an older price keeps its choice.
            self.fields["residency"].widget = forms.HiddenInput()
            self.fields["residency"].disabled = True

    def clean(self):
        cleaned = super().clean()
        term, level = cleaned.get("term"), cleaned.get("level")
        name = " ".join((cleaned.get("fee_name") or "").split())
        everyone = AcademicTerm.LevelChoice.ALL
        if term and level and term.level not in (everyone, level):
            in_term = {cohort.code for cohort in school_cohorts([term.level])}
            if level != everyone and level not in in_term:
                self.add_error("level", "This term does not cover that class year.")
        if (
            term
            and level
            and name
            and FeePrice.objects.filter(
                term=term,
                item__name__iexact=name,
                level=level,
                residency=cleaned.get("residency") or "",
            )
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            self.add_error("fee_name", "This fee already has a price for these students.")
        return cleaned


class ClassPriceForm(FeePriceForm):
    """Add a price while billing, for the term and class on the screen."""

    field_order = ("term", "fee_name", "amount", "level", "residency")

    def __init__(self, *args, term, class_group, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["term"] = term.pk
        self.fields["term"].disabled = True
        self.fields["term"].widget = forms.HiddenInput()
        everyone = AcademicTerm.LevelChoice.ALL.value
        cohort = class_cohort(class_group)
        fits = (cohort.code, cohort.school_level, everyone) if cohort else (everyone,)
        labels = dict(self.fields["level"].choices)
        self.fields["level"].choices = [
            (level, labels[level]) for level in fits if level in labels
        ]
        self.initial["level"] = self.fields["level"].choices[0][0]
        self.fields["level"].help_text = (
            "The price is for every class in the year you choose, not only "
            f"{class_group.name}."
        )


class BillRunForm(forms.Form):
    term = forms.ModelChoiceField(
        queryset=AcademicTerm.objects.none(),
        empty_label="Choose a term",
        widget=forms.Select(attrs=CONTROL),
    )
    class_group = forms.ModelChoiceField(
        queryset=ClassGroup.objects.none(),
        label="Class",
        empty_label="Choose a class",
        widget=forms.Select(attrs=CONTROL),
    )
    due_on = forms.DateField(label="Pay by", widget=_date_input())

    def __init__(self, *args, classes, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["term"].queryset = term_choices()
        self.fields["class_group"].queryset = classes
        current = term_choices().filter(is_current=True).first()
        self.initial.setdefault("term", current.pk if current else None)
        self.initial.setdefault("due_on", timezone.localdate() + timedelta(days=30))

    def clean_due_on(self):
        due_on = self.cleaned_data["due_on"]
        if due_on < timezone.localdate():
            raise forms.ValidationError("Choose today or a later date.")
        return due_on

    def clean(self):
        cleaned = super().clean()
        term, class_group = cleaned.get("term"), cleaned.get("class_group")
        if term and class_group and not term_covers_class(term, class_group):
            self.add_error("term", f"This is not a term for {class_group.name}.")
        return cleaned


class PaymentForm(forms.ModelForm):
    submission_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)

    class Meta:
        model = Payment
        fields = ("amount", "method", "reference", "paid_on", "payer_name")
        labels = {
            "amount": "Amount (GH₵)",
            "method": "Paid by",
            "paid_on": "Date paid",
            "payer_name": "Name of the person paying",
        }
        help_texts = {
            "reference": "Needed for bank and mobile money. Check it against your statement.",
        }
        widgets = {
            "amount": _money_input(),
            "method": forms.Select(attrs=CONTROL),
            "reference": forms.TextInput(attrs=CONTROL),
            "paid_on": _date_input(),
            "payer_name": forms.TextInput(attrs=CONTROL),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("method", PaymentMethod.CASH)
        self.initial.setdefault("paid_on", timezone.localdate())


class FeeRequestForm(forms.Form):
    """The fields one kind of request needs."""

    kind = forms.ChoiceField(
        choices=[
            (Kind.DISCOUNT.value, Kind.DISCOUNT.label),
            (Kind.SCHOLARSHIP.value, Kind.SCHOLARSHIP.label),
        ],
        label="Type",
        widget=forms.Select(attrs=CONTROL),
    )
    amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        label="Amount (GH₵)",
        widget=_money_input(),
    )
    refund_method = forms.ChoiceField(
        choices=PaymentMethod.choices,
        label="Refund by",
        widget=forms.Select(attrs=CONTROL),
    )
    refund_reference = forms.CharField(
        required=False,
        max_length=80,
        label="Reference",
        help_text="Needed for bank and mobile money.",
        widget=forms.TextInput(attrs=CONTROL),
    )
    reason = forms.CharField(max_length=500, widget=_reason_input())

    def __init__(self, *args, kind, **kwargs):
        super().__init__(*args, **kwargs)
        unused = {
            Kind.DISCOUNT: ("refund_method", "refund_reference"),
            Kind.REFUND: ("kind",),
        }.get(kind, ("kind", "amount", "refund_method", "refund_reference"))
        for name in unused:
            del self.fields[name]


class PaymentModesForm(forms.Form):
    """Choose the days to add up."""

    date_from = forms.DateField(label="From", widget=_date_input())
    date_to = forms.DateField(label="To", widget=_date_input())

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "Choose a date after the start date.")
        return data


class CashClosingForm(forms.ModelForm):
    class Meta:
        model = CashClosing
        fields = ("counted", "note")
        labels = {"counted": "Cash counted (GH₵)", "note": "Note"}
        help_texts = {"note": "Needed when the cash is short or over."}
        widgets = {
            "counted": forms.NumberInput(attrs={**CONTROL, "min": "0", "step": "0.01"}),
            "note": _reason_input(),
        }
