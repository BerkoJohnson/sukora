from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.core.validators import MinValueValidator
from django.forms import ModelForm

from tenancy.models import (
    BillingCycle,
    PlanTier,
    ProfessionalServiceItem,
    SubscriptionPackageConfig,
    TaxComponent,
    Tenant,
    TenantCapacityException,
    TenantPayment,
    WhatsAppPlatformConfig,
)


TEXT_CONTROL_CLASS = (
    "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 "
    "text-sm text-slate-900 shadow-sm outline-none transition "
    "focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 "
    "dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
)


class StyledBillingForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs["class"] = "h-4 w-4 rounded border-slate-300 text-violet-600"
            else:
                field.widget.attrs["class"] = TEXT_CONTROL_CLASS


class SubscriptionForm(StyledBillingForm):
    plan_tier = forms.ChoiceField(choices=PlanTier.choices)
    billing_cycle = forms.ChoiceField(choices=BillingCycle.choices, required=False)
    extra_student_blocks = forms.IntegerField(min_value=0, required=False, initial=0)
    priority_support_enabled = forms.BooleanField(required=False)
    apply_plan_defaults = forms.BooleanField(required=False)
    subscription_start = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    subscription_end = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    custom_base_price = forms.DecimalField(min_value=0, required=False)
    custom_student_capacity = forms.IntegerField(min_value=0, required=False)
    custom_staff_capacity = forms.IntegerField(min_value=0, required=False)
    enterprise_contract_ref = forms.CharField(max_length=100, required=False)
    currency = forms.CharField(max_length=3, required=False)


def _date_input():
    # Date boxes only accept this format, whatever the page language.
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class SubscriptionEditForm(StyledBillingForm):
    """One school's whole agreement. An emptied box clears the saved value."""

    plan_tier = forms.ChoiceField(choices=PlanTier.choices, label="Plan")
    billing_cycle = forms.ChoiceField(choices=BillingCycle.choices)
    subscription_start = forms.DateField(
        required=False, label="Start date", widget=_date_input()
    )
    subscription_end = forms.DateField(
        required=False,
        label="End date",
        widget=_date_input(),
        help_text="The school has 14 more days after this date.",
    )
    next_renewal_date = forms.DateField(
        required=False, label="Next renewal date", widget=_date_input()
    )
    extra_student_blocks = forms.IntegerField(
        min_value=0,
        max_value=1000,
        label="Extra student blocks",
        help_text="Each block adds 100 students. Termly or yearly billing only.",
    )
    currency = forms.RegexField(
        r"^[A-Za-z]{3}$",
        max_length=3,
        error_messages={"invalid": "Enter a 3-letter currency code, such as GHS."},
    )
    enterprise_contract_ref = forms.CharField(
        max_length=100, required=False, label="Contract reference"
    )
    custom_base_price = forms.DecimalField(
        min_value=0,
        max_digits=12,
        decimal_places=2,
        required=False,
        label="Agreed price",
        help_text="Used for Enterprise invoices. Other plans use the rate card.",
    )
    custom_student_capacity = forms.IntegerField(
        min_value=0,
        max_value=1_000_000,
        required=False,
        label="Agreed student limit",
        help_text="Leave empty to use the plan's limit.",
    )
    custom_staff_capacity = forms.IntegerField(
        min_value=0,
        max_value=1_000_000,
        required=False,
        label="Agreed staff limit",
        help_text="Leave empty to use the plan's limit.",
    )
    priority_support_enabled = forms.BooleanField(
        required=False,
        label="Priority support",
        help_text="Always included with Premium.",
    )
    apply_plan_defaults = forms.BooleanField(
        required=False,
        label="Reset optional features to the new plan's",
        help_text="Only matters when the plan changes.",
    )

    def clean_currency(self):
        return self.cleaned_data["currency"].upper()

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("subscription_start")
        end = cleaned_data.get("subscription_end")
        if start and end and start > end:
            self.add_error(
                "subscription_end", "The end date must be on or after the start date."
            )
        return cleaned_data


class SubscriptionStateForm(StyledBillingForm):
    reason = forms.CharField(max_length=300, required=False)
    end_date = forms.DateField(required=False, widget=_date_input())


class TaxSettingsForm(StyledBillingForm):
    is_taxable = forms.BooleanField(required=False, label="Charge tax on new invoices")
    notes = forms.CharField(
        max_length=1000,
        required=False,
        help_text="For example, the tax office letter these rates come from.",
    )
    example_amount = forms.DecimalField(
        min_value=Decimal("0.01"),
        max_digits=12,
        decimal_places=2,
        initial=Decimal("1000.00"),
        label="Example amount",
    )


class TaxComponentForm(forms.ModelForm):
    rate_percent = forms.DecimalField(
        min_value=0, max_value=100, max_digits=6, decimal_places=3, label="Rate (%)"
    )

    class Meta:
        model = TaxComponent
        fields = ("name", "rate_percent", "calculation_mode", "is_active")
        labels = {"calculation_mode": "Worked out on", "is_active": "In use"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["calculation_mode"].choices = [
            (TaxComponent.CalculationMode.EXCLUSIVE_SUBTOTAL, "The price"),
            (
                TaxComponent.CalculationMode.CASCADING_VAT_BASE,
                "The price plus the taxes above",
            ),
        ]
        for name, field in self.fields.items():
            field.widget.attrs["class"] = (
                "h-4 w-4 rounded border-slate-300 text-violet-600"
                if name == "is_active"
                else TEXT_CONTROL_CLASS
            )


TaxComponentFormSet = forms.modelformset_factory(
    TaxComponent, form=TaxComponentForm, extra=0
)


class InvoiceGenerateForm(StyledBillingForm):
    billing_start = forms.DateField(label="For use from", widget=_date_input())
    billing_end = forms.DateField(label="Until", widget=_date_input())
    due_date = forms.DateField(
        required=False,
        label="Pay by",
        widget=_date_input(),
        help_text="Leave empty to use the “Until” date.",
    )

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("billing_start")
        end = cleaned_data.get("billing_end")
        if start and end and start > end:
            self.add_error(
                "billing_end",
                "The end date must be on or after the start date.",
            )
        return cleaned_data


class SchoolInvoiceForm(InvoiceGenerateForm):
    """The console's own form, which also asks which school the invoice is for."""

    tenant = forms.ModelChoiceField(
        queryset=Tenant.objects.order_by("name"),
        label="School",
        empty_label="Choose a school",
        error_messages={
            "required": "Choose a school to invoice.",
            "invalid_choice": "Choose a school to invoice.",
        },
    )

    field_order = ("tenant", "due_date", "billing_start", "billing_end")


class InvoicePaymentForm(StyledBillingForm):
    method = forms.ChoiceField(
        choices=TenantPayment.Method.choices,
        initial=TenantPayment.Method.MANUAL,
        label="How it was paid",
    )
    payment_ref = forms.CharField(max_length=200, label="Payment reference")
    amount = forms.DecimalField(
        min_value=Decimal("0.01"),
        required=False,
        help_text="Leave empty to use the full balance.",
    )
    is_refund = forms.BooleanField(required=False, label="This is a refund")
    notes = forms.CharField(max_length=300, required=False)

    def __init__(self, *args, can_refund=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_refund:
            del self.fields["is_refund"]


class SMSWalletTopUpForm(StyledBillingForm):
    segments = forms.IntegerField(
        min_value=1,
        required=False,
        label="Number of segments",
        help_text="Enter this or an amount in GHS, not both.",
    )
    amount = forms.DecimalField(
        min_value=Decimal("0.01"),
        required=False,
        label="Or an amount in GHS",
        help_text="Turned into segments at today's SMS price.",
    )
    reference = forms.CharField(max_length=200, label="Payment reference")


class SMSPricingForm(StyledBillingForm):
    provider_unit_cost = forms.DecimalField(
        min_value=Decimal("0.00001"),
        max_digits=10,
        decimal_places=5,
        label="We pay for each segment (GHS)",
    )
    markup_percent = forms.DecimalField(
        min_value=Decimal("0.00"),
        max_digits=5,
        decimal_places=2,
        label="Added on top (%)",
    )
    selling_price_per_segment = forms.DecimalField(
        required=False,
        max_digits=10,
        decimal_places=4,
        label="Schools pay for each segment (GHS)",
        help_text="Worked out from the two boxes above.",
        widget=forms.NumberInput(attrs={"readonly": True}),
    )
    charge_on_provider_billed_failure = forms.BooleanField(
        required=False,
        label="Charge schools for failed messages that we have to pay for",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["provider_unit_cost"].widget.attrs["data-sms-unit-cost"] = ""
        self.fields["markup_percent"].widget.attrs["data-sms-markup"] = ""
        self.fields["selling_price_per_segment"].widget.attrs[
            "data-sms-selling-price"
        ] = ""

    def clean(self):
        cleaned_data = super().clean()
        cost = cleaned_data.get("provider_unit_cost")
        markup = cleaned_data.get("markup_percent")
        if cost is not None and markup is not None:
            cleaned_data["selling_price_per_segment"] = (
                cost * (Decimal("1") + markup / Decimal("100"))
            ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        return cleaned_data


class SubscriptionPackageConfigForm(forms.ModelForm):
    class Meta:
        model = SubscriptionPackageConfig
        fields = (
            "base_student_capacity",
            "base_staff_capacity",
            "monthly_price",
            "termly_price",
            "annual_price",
        )
        labels = {
            "base_student_capacity": "Students",
            "base_staff_capacity": "Staff",
            "monthly_price": "Monthly price",
            "termly_price": "Termly price",
            "annual_price": "Yearly price",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS
        for name in ("monthly_price", "termly_price", "annual_price"):
            self.fields[name].validators.append(MinValueValidator(0))
            self.fields[name].widget.attrs["min"] = 0


class FXRateForm(StyledBillingForm):
    currency = forms.CharField(
        max_length=3, initial="USD", help_text="A 3-letter code, such as USD."
    )
    ghs_per_unit = forms.DecimalField(
        min_value=Decimal("0.000001"), decimal_places=6, label="Worth in GHS"
    )
    source = forms.CharField(
        max_length=100, initial="Bank of Ghana", label="Where the rate comes from"
    )


class CapacityExceptionForm(StyledBillingForm):
    dimension = forms.ChoiceField(
        choices=TenantCapacityException.Dimension.choices, label="Extra places for"
    )
    extra_allowance = forms.IntegerField(min_value=1, label="How many extra")
    ends_at = forms.DateField(label="Last day", widget=_date_input())
    reason = forms.CharField(max_length=300)


class ProfessionalServiceForm(StyledBillingForm):
    service_type = forms.ChoiceField(
        choices=ProfessionalServiceItem.ServiceType.choices, label="Type of work"
    )
    description = forms.CharField(
        max_length=255, label="Description", help_text="Shown on the invoice."
    )
    quantity = forms.DecimalField(min_value=Decimal("0.01"), initial=Decimal("1.00"))
    unit_price = forms.DecimalField(
        min_value=Decimal("0.00"), label="Price for each (GHS)"
    )
    quote_reference = forms.CharField(
        max_length=100, required=False, label="Quote number"
    )

    def clean(self):
        cleaned_data = super().clean()
        # The model holds the price rules, such as the data migration minimum.
        try:
            ProfessionalServiceItem(
                service_type=cleaned_data.get("service_type") or "",
                quantity=cleaned_data.get("quantity"),
                unit_price=cleaned_data.get("unit_price"),
            ).clean()
        except forms.ValidationError as error:
            self.add_error(None, error)
        return cleaned_data


class WhatsAppPlatformConfigForm(forms.ModelForm):
    class Meta:
        model = WhatsAppPlatformConfig
        fields = (
            "markup_percent",
            "provider_rate_currency",
            "marketing_rate",
            "utility_rate",
            "authentication_rate",
            "service_rate",
        )
        labels = {
            "markup_percent": "Added on top (%)",
            "provider_rate_currency": "Currency of the prices below",
            "marketing_rate": "Marketing message",
            "utility_rate": "Notice, such as a receipt or alert",
            "authentication_rate": "Sign-in code",
            "service_rate": "Reply to a person who wrote first",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS
