from django import forms

from tenancy.feature_defaults import PLAN_DEFAULTS
from tenancy.models import normalize_domain
from tenancy.services.features import (
    BOOLEAN_FEATURES,
    LIMIT_FEATURES,
    SELECTABLE_FEATURES,
)


TEXT_CONTROL_CLASS = (
    "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 "
    "text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-white"
)
CHECKBOX_CLASS = "h-4 w-4 rounded border-slate-300 text-violet-600"


LIMIT_LABELS = {
    "max_students": ("Students", "Leave empty for no limit."),
    "max_staff": ("Staff who can sign in", "Leave empty for no limit."),
    "max_dormitories": ("Dormitories", "Leave empty for no limit."),
    "max_sms_monthly": (
        "SMS segments a month",
        "An older limit. The prepaid SMS balance decides what can be sent.",
    ),
}


class TenantDomainForm(forms.Form):
    domain = forms.CharField(
        max_length=253,
        widget=forms.TextInput(
            attrs={
                "class": TEXT_CONTROL_CLASS,
                "placeholder": "school.example.org",
                "autocapitalize": "none",
                "autocomplete": "off",
                "spellcheck": "false",
            }
        ),
    )
    primary = forms.BooleanField(
        required=False,
        label="Make this the main domain",
        help_text="Links in emails and messages use the main domain.",
        widget=forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
    )
    confirmed = forms.BooleanField(
        required=True,
        label="I have checked that the school or Eden owns this domain",
        widget=forms.CheckboxInput(attrs={"class": CHECKBOX_CLASS}),
        error_messages={"required": "Check who owns the domain, then tick this box."},
    )

    def clean_domain(self):
        return normalize_domain(self.cleaned_data["domain"])


class TenantStatusForm(forms.Form):
    is_active = forms.BooleanField(required=False)
    schema_confirmation = forms.CharField(required=False)


class TenantFeatureForm(forms.Form):
    boolean_features = forms.MultipleChoiceField(
        choices=list(SELECTABLE_FEATURES.items()),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    starts_at = forms.DateField(
        required=False,
        label="From",
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-white",
            }
        ),
    )
    expires_at = forms.DateField(
        required=False,
        label="Until",
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-white",
            }
        ),
    )

    def clean(self):
        cleaned = super().clean()
        starts_at = cleaned.get("starts_at")
        expires_at = cleaned.get("expires_at")
        if starts_at and expires_at and starts_at > expires_at:
            self.add_error(
                "expires_at",
                "The last day must be on or after the first day.",
            )
        return cleaned

    def __init__(
        self,
        *args,
        plan_tier="free",
        entitlements=None,
        accept_old_names=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if accept_old_names:
            self.fields["boolean_features"].choices = list(BOOLEAN_FEATURES.items())
        entitlements = entitlements or {}
        boolean_values = entitlements.get("boolean_features", {})
        limit_values = entitlements.get("limit_features", {})
        plan_defaults = PLAN_DEFAULTS.get(plan_tier, PLAN_DEFAULTS["free"])
        for key, name in LIMIT_FEATURES.items():
            label, help_text = LIMIT_LABELS.get(
                key, (name, "Leave empty for no limit.")
            )
            initial = limit_values.get(key, plan_defaults.get(key))
            self.fields[key] = forms.IntegerField(
                label=label,
                required=False,
                min_value=0,
                initial=initial,
                help_text=help_text,
                widget=forms.NumberInput(
                    attrs={
                        "class": "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-white"
                    }
                ),
            )
        self.initial["boolean_features"] = [
            key for key, enabled in boolean_values.items() if enabled
        ]
