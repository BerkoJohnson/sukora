from django import forms
from django.forms import BaseFormSet, formset_factory

from core.models import Dormitory
from tenancy.feature_defaults import PLAN_DEFAULTS
from tenancy.models import BillingCycle, PlanTier, normalize_domain


TEXT_CONTROL_CLASS = (
    "mt-2 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 "
    "text-sm text-slate-900 shadow-sm outline-none transition "
    "placeholder:text-slate-400 focus:border-violet-500 focus:ring-2 "
    "focus:ring-violet-500/20 disabled:cursor-not-allowed disabled:bg-slate-100 "
    "disabled:text-slate-400 dark:border-slate-600 dark:bg-slate-900 "
    "dark:text-slate-100 dark:placeholder:text-slate-500"
)
CHECKBOX_CLASS = (
    "h-4 w-4 rounded border-slate-300 text-violet-600 "
    "focus:ring-2 focus:ring-violet-500/30 dark:border-slate-600"
)
FILE_CONTROL_CLASS = (
    "mt-2 block w-full rounded-lg border border-slate-300 bg-white text-sm "
    "text-slate-700 file:mr-3 file:min-h-11 file:border-0 file:bg-violet-50 "
    "file:px-4 file:text-sm file:font-semibold file:text-violet-700 "
    "dark:border-slate-600 dark:bg-slate-900 dark:text-slate-200 "
    "dark:file:bg-violet-500/10 dark:file:text-violet-300"
)


class StyledOnboardingForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            widget = field.widget
            widget_type = getattr(widget, "input_type", None)
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.update({
                    "class": CHECKBOX_CLASS,
                    "style": "accent-color: #7c3aed",
                })
            elif isinstance(widget, forms.FileInput):
                widget.attrs.update({"class": FILE_CONTROL_CLASS})
            else:
                widget.attrs.update({"class": TEXT_CONTROL_CLASS})
            if field_name in {"school_name", "username", "first_name", "last_name"}:
                widget.attrs.setdefault("autocomplete", "name")
            if field_name == "email":
                widget.attrs.setdefault("autocomplete", "email")
            if field_name in {"schema_name", "domain"}:
                widget.attrs.setdefault("autocapitalize", "none")
                widget.attrs.setdefault("autocorrect", "off")
                widget.attrs.setdefault("spellcheck", "false")
            if widget_type in {"date", "text", "number", "select"}:
                widget.attrs.setdefault("enterkeyhint", "next")


class OnboardingIdentityForm(StyledOnboardingForm):
    school_name = forms.CharField(max_length=150)
    schema_name = forms.SlugField(max_length=63)
    domain = forms.CharField(max_length=253)
    confirmed = forms.BooleanField(required=True)

    def clean_domain(self):
        return normalize_domain(self.cleaned_data["domain"])


class OnboardingDomainForm(StyledOnboardingForm):
    domain = forms.CharField(max_length=253)
    confirmed = forms.BooleanField(required=True)

    def clean_domain(self):
        return normalize_domain(self.cleaned_data["domain"])


class OnboardingPlanForm(StyledOnboardingForm):
    plan_tier = forms.ChoiceField(choices=PlanTier.choices)
    billing_cycle = forms.ChoiceField(choices=BillingCycle.choices)
    currency = forms.CharField(max_length=3, initial="GHS")
    subscription_start = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    subscription_end = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    extra_student_blocks = forms.IntegerField(
        min_value=0,
        required=False,
        initial=0,
        help_text="Extra +100 student blocks @ GH₵200/term (Termly or Annual only).",
    )
    priority_support_enabled = forms.BooleanField(
        required=False,
        help_text="GH₵300/term on Starter/Growth/Standard; Included on Premium.",
    )

    def clean(self):
        cleaned = super().clean()
        cycle = cleaned.get("billing_cycle")
        blocks = cleaned.get("extra_student_blocks") or 0
        tier = cleaned.get("plan_tier")
        support = cleaned.get("priority_support_enabled")
        start = cleaned.get("subscription_start")
        end = cleaned.get("subscription_end")
        if start and end and end < start:
            self.add_error("subscription_end", "Subscription end date cannot precede start date.")
        if cycle == BillingCycle.MONTHLY:
            if blocks > 0:
                self.add_error(
                    "extra_student_blocks",
                    "Additional student capacity blocks are termly or annual only.",
                )
            if support and tier in {PlanTier.STARTER, PlanTier.GROWTH, PlanTier.STANDARD}:
                self.add_error(
                    "priority_support_enabled",
                    "Recurring priority support is billed termly or annually.",
                )
        return cleaned


class OnboardingFeaturesForm(StyledOnboardingForm):
    ADDON_CHOICES = (
        ("student_identity", "Student Identity (Included in all plans)"),
        ("boarding_management", "Boarding Management (Included — uncheck for pure day schools)"),
        ("movement_safety", "Movement & Safety (Included in all plans)"),
        ("student_welfare", "Student Welfare / Sick Bay (Included in all plans)"),
        ("guardian_communication", "Guardian Communication (Included; SMS/WhatsApp usage billed separately)"),
        ("insights_reporting", "Insights & Reporting incl. Daily Digest (Included in all plans)"),
    )
    addon_features = forms.MultipleChoiceField(
        choices=ADDON_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Enabled software module groups (all included)",
        help_text="All module groups are included in every subscription band at no extra software fee. Uncheck any workflow this school does not operate.",
    )
    max_students = forms.IntegerField(min_value=0, required=False)
    max_staff = forms.IntegerField(min_value=0, required=False)
    custom_base_price = forms.DecimalField(
        min_value=0,
        required=False,
        label="Enterprise custom fee (if negotiated)",
    )
    custom_student_capacity = forms.IntegerField(
        min_value=0,
        required=False,
        label="Enterprise custom student capacity",
    )
    custom_staff_capacity = forms.IntegerField(
        min_value=0,
        required=False,
        label="Enterprise custom active staff capacity",
    )
    enterprise_contract_ref = forms.CharField(
        max_length=100,
        required=False,
        label="Enterprise contract reference",
    )

    def __init__(self, *args, plan_tier="free", billing_cycle="termly", **kwargs):
        super().__init__(*args, **kwargs)
        self.plan_tier = plan_tier
        self.billing_cycle = billing_cycle
        defaults = PLAN_DEFAULTS.get(plan_tier, PLAN_DEFAULTS["free"])
        for key in ("max_students", "max_staff"):
            self.fields[key].initial = defaults.get(key)
        if not self.initial.get("addon_features"):
            self.initial["addon_features"] = [
                key
                for key, _ in self.ADDON_CHOICES
                if defaults.get(key) is True
            ]

    def clean(self):
        return super().clean()


class OnboardingAdminForm(StyledOnboardingForm):
    username = forms.CharField(max_length=150, required=False)
    email = forms.EmailField(required=False)
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    create_admin = forms.BooleanField(required=False, initial=True)

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("create_admin") and not cleaned_data.get("username"):
            self.add_error("username", "Enter a username for the administrator.")
        if (
            cleaned_data.get("create_admin")
            and not cleaned_data.get("email")
            and "email" not in self.errors
        ):
            self.add_error(
                "email",
                "Enter an email address so the administrator can receive a sign-in link.",
            )
        return cleaned_data


class OnboardingCalendarForm(StyledOnboardingForm):
    academic_year_start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    academic_year_end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    term = forms.ChoiceField(choices=(("1", "Term 1"), ("2", "Term 2"), ("3", "Term 3")))
    term_start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    term_end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))


class OnboardingStructureForm(StyledOnboardingForm):
    create_houses = forms.BooleanField(required=False)
    create_dormitories = forms.BooleanField(required=False)
    create_rooms = forms.BooleanField(required=False)
    create_programmes = forms.BooleanField(required=False)
    create_class_groups = forms.BooleanField(required=False)
    skip_structure = forms.BooleanField(required=False)

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("skip_structure") and any(
            cleaned_data.get(key)
            for key in (
                "create_houses",
                "create_dormitories",
                "create_rooms",
                "create_programmes",
                "create_class_groups",
            )
        ):
            raise forms.ValidationError(
                "Choose either Skip structure or one or more structure types."
            )
        if not cleaned_data.get("skip_structure") and not any(
            cleaned_data.get(key)
            for key in (
                "create_houses",
                "create_dormitories",
                "create_rooms",
                "create_programmes",
                "create_class_groups",
            )
        ):
            raise forms.ValidationError(
                "Select at least one structure type or choose Skip structure."
            )
        return cleaned_data


class OnboardingRosterForm(StyledOnboardingForm):
    roster_file = forms.FileField(
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,.xlsx"}),
    )
    skip_roster = forms.BooleanField(required=False)

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("skip_roster") and cleaned_data.get("roster_file"):
            raise forms.ValidationError(
                "Choose either a roster file or Skip roster, not both."
            )
        return cleaned_data


class OnboardingReadinessForm(StyledOnboardingForm):
    activate_after_ready = forms.BooleanField(required=False)


class InlineStructureForm(StyledOnboardingForm):
    field_widths = {}
    # Dropdowns without a blank choice. Browsers submit their first option even
    # for an untouched row, so they never count as something the user entered.
    preselected_fields = ()
    # The page hides a section, and any errors in it, until this field has at
    # least one parent record to choose from.
    parent_field = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if field_name == "DELETE":
                continue
            attrs = field.widget.attrs
            width = self.field_widths.get(field_name, "w-32")
            width_classes = (
                f" {width}" if width.startswith("w-") else f" w-auto {width}"
            )
            attrs["class"] = attrs["class"].replace(" mt-2", "").replace(
                " w-full",
                width_classes,
            )

    def has_changed(self):
        if self._is_hidden_without_parent():
            return False
        return any(name not in self.preselected_fields for name in self.changed_data)

    def _is_hidden_without_parent(self):
        if self.parent_field is None:
            return False
        has_choices = any(
            value for value, _ in self.fields[self.parent_field].choices
        )
        return not has_choices and not self[self.parent_field].data


class OnboardingHouseEntryForm(InlineStructureForm):
    field_widths = {
        "name": "w-40",
        "display_order": "w-16",
        "motto": "w-40",
    }

    name = forms.CharField(max_length=50)
    display_order = forms.IntegerField(
        min_value=0,
        required=False,
        widget=forms.NumberInput(attrs={"size": 2, "inputmode": "numeric"}),
    )
    motto = forms.CharField(max_length=150, required=False)

class OnboardingDormitoryEntryForm(InlineStructureForm):
    field_widths = {
        "house_name": "w-40",
        "name": "w-40",
        "gender": "w-40",
        "capacity": "w-20",
    }
    preselected_fields = ("gender",)
    parent_field = "house_name"

    house_name = forms.ChoiceField()
    name = forms.CharField(max_length=100)
    gender = forms.ChoiceField(choices=Dormitory.GenderBlock.choices)
    capacity = forms.IntegerField(min_value=1, required=False)

    def __init__(self, *args, house_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["house_name"].choices = [("", "Choose a house"), *house_choices]


class OnboardingRoomEntryForm(InlineStructureForm):
    field_widths = {
        "house_name": "w-40",
        "dormitory_name": "w-40",
        "dormitory_gender": "w-40",
        "name": "w-40",
        "capacity": "w-20",
    }
    preselected_fields = ("dormitory_gender",)
    parent_field = "dormitory_name"

    house_name = forms.ChoiceField()
    dormitory_name = forms.ChoiceField()
    dormitory_gender = forms.ChoiceField(choices=Dormitory.GenderBlock.choices)
    name = forms.CharField(max_length=100)
    capacity = forms.IntegerField(min_value=1)

    def __init__(
        self,
        *args,
        house_choices=(),
        dormitory_choices=(),
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.fields["house_name"].choices = [("", "Choose a house"), *house_choices]
        self.fields["dormitory_name"].choices = [
            ("", "Choose a dormitory"),
            *dormitory_choices,
        ]


class OnboardingProgrammeEntryForm(InlineStructureForm):
    field_widths = {"name": "w-48", "code": "w-20"}

    name = forms.ChoiceField()
    code = forms.RegexField(
        regex=r"^[A-Za-z0-9]{1,15}$",
        error_messages={"invalid": "Use 1-15 letters or numbers for the code."},
    )

    def __init__(self, *args, programme_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].choices = [("", "Choose a programme"), *programme_choices]


SHS_PROGRAMME_PRESETS = (
    "Agricultural Science",
    "Business",
    "General Arts",
    "General Science",
    "Home Economics",
    "Technical Studies",
    "Visual Arts",
)


class OnboardingClassGroupEntryForm(InlineStructureForm):
    field_widths = {
        "form_level": "w-28",
        "programme_name": "w-48",
        "divisions": "w-20",
    }
    preselected_fields = ("form_level",)
    parent_field = "programme_name"

    form_level = forms.ChoiceField(
        choices=(("1", "Form 1"), ("2", "Form 2"), ("3", "Form 3"))
    )
    programme_name = forms.ChoiceField()
    divisions = forms.IntegerField(
        min_value=1,
        max_value=20,
        required=False,
        widget=forms.NumberInput(attrs={"placeholder": "1", "inputmode": "numeric"}),
    )

    def __init__(self, *args, programme_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["programme_name"].choices = [
            ("", "Choose a programme"),
            *programme_choices,
        ]

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("programme_name") and not cleaned_data.get("divisions"):
            self.add_error("divisions", "Enter at least one division.")
        return cleaned_data


def _normalized_duplicate_key(*values):
    normalized = tuple(str(value or "").strip().casefold() for value in values)
    return normalized if all(normalized) else None


class DuplicateCheckingStructureFormSet(BaseFormSet):
    duplicate_messages = {}

    def duplicate_signatures(self, cleaned_data):
        return ()

    def clean(self):
        super().clean()
        occurrences = {}
        for index, form in enumerate(self.forms):
            if form.errors:
                continue
            cleaned_data = form.cleaned_data
            if not cleaned_data or cleaned_data.get("DELETE"):
                continue
            for field_name, signature in self.duplicate_signatures(cleaned_data):
                if signature:
                    occurrences.setdefault((field_name, signature), []).append(index)

        for (field_name, _), indices in occurrences.items():
            if len(indices) > 1:
                for index in indices:
                    self.forms[index].add_error(
                        field_name,
                        self.duplicate_messages[field_name],
                    )


class HouseEntryFormSet(DuplicateCheckingStructureFormSet):
    duplicate_messages = {
        "name": "This house name is duplicated in the submitted entries.",
    }

    def duplicate_signatures(self, cleaned_data):
        return (
            ("name", _normalized_duplicate_key(cleaned_data.get("name"))),
        )


class DormitoryEntryFormSet(DuplicateCheckingStructureFormSet):
    duplicate_messages = {
        "name": (
            "This dormitory is duplicated for the same house and gender."
        ),
    }

    def duplicate_signatures(self, cleaned_data):
        return (
            (
                "name",
                _normalized_duplicate_key(
                    cleaned_data.get("house_name"),
                    cleaned_data.get("gender"),
                    cleaned_data.get("name"),
                ),
            ),
        )


class RoomEntryFormSet(DuplicateCheckingStructureFormSet):
    duplicate_messages = {
        "name": "This room is duplicated within the same dormitory.",
    }

    def duplicate_signatures(self, cleaned_data):
        return (
            (
                "name",
                _normalized_duplicate_key(
                    cleaned_data.get("house_name"),
                    cleaned_data.get("dormitory_gender"),
                    cleaned_data.get("dormitory_name"),
                    cleaned_data.get("name"),
                ),
            ),
        )


class ProgrammeEntryFormSet(DuplicateCheckingStructureFormSet):
    duplicate_messages = {
        "name": "This programme name is duplicated in the submitted entries.",
        "code": "This programme code is duplicated in the submitted entries.",
    }

    def duplicate_signatures(self, cleaned_data):
        return (
            ("name", _normalized_duplicate_key(cleaned_data.get("name"))),
            ("code", _normalized_duplicate_key(cleaned_data.get("code"))),
        )


class ClassGroupEntryFormSet(DuplicateCheckingStructureFormSet):
    duplicate_messages = {
        "programme_name": (
            "This form and programme already appear in another class-group row."
        ),
    }

    def duplicate_signatures(self, cleaned_data):
        return (
            (
                "programme_name",
                _normalized_duplicate_key(
                    cleaned_data.get("form_level"),
                    cleaned_data.get("programme_name"),
                ),
            ),
        )


ONBOARDING_STRUCTURE_FORMSETS = {
    "houses": formset_factory(
        OnboardingHouseEntryForm,
        formset=HouseEntryFormSet,
        extra=1,
        max_num=20,
        validate_max=True,
        can_delete=True,
    ),
    "dormitories": formset_factory(
        OnboardingDormitoryEntryForm,
        formset=DormitoryEntryFormSet,
        extra=1,
        max_num=20,
        validate_max=True,
        can_delete=True,
    ),
    "rooms": formset_factory(
        OnboardingRoomEntryForm,
        formset=RoomEntryFormSet,
        extra=1,
        max_num=20,
        validate_max=True,
        can_delete=True,
    ),
    "programmes": formset_factory(
        OnboardingProgrammeEntryForm,
        formset=ProgrammeEntryFormSet,
        extra=1,
        max_num=20,
        validate_max=True,
        can_delete=True,
    ),
    "class_groups": formset_factory(
        OnboardingClassGroupEntryForm,
        formset=ClassGroupEntryFormSet,
        extra=1,
        max_num=20,
        validate_max=True,
        can_delete=True,
    ),
}


def build_onboarding_structure_formsets(
    *,
    data=None,
    initial=None,
    house_choices=(),
    dormitory_choices=(),
    programme_choices=(),
    class_programme_choices=(),
):
    initial = initial or {}
    form_kwargs = {
        "houses": {},
        "dormitories": {"house_choices": house_choices},
        "rooms": {
            "house_choices": house_choices,
            "dormitory_choices": dormitory_choices,
        },
        "programmes": {"programme_choices": programme_choices},
        "class_groups": {"programme_choices": class_programme_choices},
    }
    return {
        key: formset_class(
            data=data,
            prefix=key,
            initial=initial.get(key, []),
            form_kwargs=form_kwargs[key],
        )
        for key, formset_class in ONBOARDING_STRUCTURE_FORMSETS.items()
    }
