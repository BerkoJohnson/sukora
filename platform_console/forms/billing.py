from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.forms import ModelForm

from tenancy.models import (
    BillingCycle,
    PlanTier,
    ProfessionalServiceItem,
    SubscriptionPackageConfig,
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


class InvoiceGenerateForm(StyledBillingForm):
    billing_start = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    billing_end = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    due_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("billing_start")
        end = cleaned_data.get("billing_end")
        if start and end and start > end:
            self.add_error(
                "billing_end",
                "Billing end date must be on or after the start date.",
            )
        return cleaned_data


class InvoicePaymentForm(StyledBillingForm):
    method = forms.ChoiceField(
        choices=TenantPayment.Method.choices,
        initial=TenantPayment.Method.MANUAL,
    )
    payment_ref = forms.CharField(max_length=200, label="Payment reference")
    amount = forms.DecimalField(
        min_value=Decimal("0.01"),
        required=False,
        help_text="Leave blank to pay the full outstanding balance.",
    )
    is_refund = forms.BooleanField(required=False, label="Record as refund")
    notes = forms.CharField(max_length=300, required=False)


class SMSWalletTopUpForm(StyledBillingForm):
    segments = forms.IntegerField(
        min_value=1,
        required=False,
        help_text="Credit exact segments (or specify GHS amount below).",
    )
    amount = forms.DecimalField(
        min_value=Decimal("0.01"),
        required=False,
        help_text="Credit by GHS amount converted at active selling price.",
    )
    reference = forms.CharField(max_length=200)


class SMSPricingForm(StyledBillingForm):
    provider_unit_cost = forms.DecimalField(
        min_value=Decimal("0.00001"),
        max_digits=10,
        decimal_places=5,
    )
    markup_percent = forms.DecimalField(
        min_value=Decimal("0.00"),
        max_digits=5,
        decimal_places=2,
    )
    selling_price_per_segment = forms.DecimalField(
        required=False,
        max_digits=10,
        decimal_places=4,
        widget=forms.NumberInput(attrs={"readonly": True}),
    )
    charge_on_provider_billed_failure = forms.BooleanField(required=False)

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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS


class FXRateForm(StyledBillingForm):
    currency = forms.CharField(max_length=3, initial="USD")
    ghs_per_unit = forms.DecimalField(min_value=Decimal("0.000001"), decimal_places=6)
    source = forms.CharField(max_length=100, initial="Bank of Ghana")


class CapacityExceptionForm(StyledBillingForm):
    dimension = forms.ChoiceField(choices=TenantCapacityException.Dimension.choices)
    extra_allowance = forms.IntegerField(min_value=1)
    ends_at = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    reason = forms.CharField(max_length=300)


class ProfessionalServiceForm(StyledBillingForm):
    service_type = forms.ChoiceField(choices=ProfessionalServiceItem.ServiceType.choices)
    description = forms.CharField(max_length=255)
    quantity = forms.DecimalField(min_value=Decimal("0.01"), initial=Decimal("1.00"))
    unit_price = forms.DecimalField(min_value=Decimal("0.00"))
    quote_reference = forms.CharField(max_length=100, required=False)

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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = TEXT_CONTROL_CLASS
