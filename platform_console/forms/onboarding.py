from django import forms
from django.forms import BaseFormSet, formset_factory

from core.models import (
    SCHOOL_RESIDENCY_MODES,
    SECONDARY_SCHOOL_LEVELS,
    AcademicTerm,
    Dormitory,
    SchoolLevel,
)
from core.services.school_levels import school_cohorts
from tenancy.entitlements import SECONDARY_ONLY_FEATURES
from tenancy.feature_defaults import PLAN_DEFAULTS
from tenancy.models import BillingCycle, PlanTier, normalize_domain
from tenancy.services.onboarding import SetupProfile
from tenancy.services.school_setup import MAX_CLASSES_PER_YEAR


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


DOMAIN_HELP = "The web address people will use, such as school.example.org."
DOMAIN_CHECKED = "I have checked that the school or Eden owns this domain"
DOMAIN_CHECKED_ERRORS = {
    "required": "Check who owns the domain, then tick this box."
}


class StyledOnboardingForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            widget = field.widget
            widget_type = getattr(widget, "input_type", None)
            if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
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


class OnboardingLevelsForm(StyledOnboardingForm):
    """The levels a school runs. They decide what every later step asks for."""

    enabled_levels = forms.MultipleChoiceField(
        choices=SchoolLevel.choices,
        widget=forms.CheckboxSelectMultiple,
        label="School levels",
        error_messages={"required": "Choose at least one school level."},
    )
    residency_mode = forms.ChoiceField(
        choices=(
            ("", "Choose one"),
            *(
                (value, "Day and boarding" if value == "mixed" else label)
                for value, label in SCHOOL_RESIDENCY_MODES
            ),
        ),
        required=False,
        label="Day or boarding",
        help_text="For SHS and SHTS students.",
    )

    def clean(self):
        cleaned_data = super().clean()
        levels = cleaned_data.get("enabled_levels") or []
        if not SECONDARY_SCHOOL_LEVELS.intersection(levels):
            cleaned_data["residency_mode"] = ""
        elif not cleaned_data.get("residency_mode"):
            self.add_error(
                "residency_mode", "Choose whether SHS or SHTS students board."
            )
        return cleaned_data


class OnboardingIdentityForm(OnboardingLevelsForm):
    school_name = forms.CharField(max_length=150)
    schema_name = forms.SlugField(
        max_length=63,
        label="School ID",
        help_text="A short name in small letters, such as north_senior. "
        "It cannot change later.",
    )
    domain = forms.CharField(max_length=253, help_text=DOMAIN_HELP)
    confirmed = forms.BooleanField(
        required=True, label=DOMAIN_CHECKED, error_messages=DOMAIN_CHECKED_ERRORS
    )

    field_order = (
        "school_name",
        "schema_name",
        "domain",
        "enabled_levels",
        "residency_mode",
        "confirmed",
    )

    def clean_domain(self):
        return normalize_domain(self.cleaned_data["domain"])


class OnboardingDomainForm(StyledOnboardingForm):
    domain = forms.CharField(max_length=253, help_text=DOMAIN_HELP)
    confirmed = forms.BooleanField(
        required=True, label=DOMAIN_CHECKED, error_messages=DOMAIN_CHECKED_ERRORS
    )

    def clean_domain(self):
        return normalize_domain(self.cleaned_data["domain"])


class OnboardingPlanForm(StyledOnboardingForm):
    plan_tier = forms.ChoiceField(choices=PlanTier.choices, label="Plan")
    billing_cycle = forms.ChoiceField(choices=BillingCycle.choices, label="Pays")
    currency = forms.CharField(max_length=3, initial="GHS")
    subscription_start = forms.DateField(
        required=False,
        label="First day",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    subscription_end = forms.DateField(
        required=False,
        label="Last day",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    extra_student_blocks = forms.IntegerField(
        min_value=0,
        required=False,
        initial=0,
        help_text="Each adds 100 students for GHS 200 a term. "
        "Not for schools that pay monthly.",
    )
    priority_support_enabled = forms.BooleanField(
        required=False,
        label="Priority support",
        help_text="GHS 300 a term on Starter, Growth and Standard. Included in Premium.",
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
            self.add_error("subscription_end", "The last day must be on or after the first day.")
        if cycle == BillingCycle.MONTHLY:
            if blocks > 0:
                self.add_error(
                    "extra_student_blocks",
                    "Extra student blocks are for schools that pay by term or year.",
                )
            if support and tier in {PlanTier.STARTER, PlanTier.GROWTH, PlanTier.STANDARD}:
                self.add_error(
                    "priority_support_enabled",
                    "Priority support is for schools that pay by term or year.",
                )
        return cleaned


class OnboardingFeaturesForm(StyledOnboardingForm):
    ADDON_CHOICES = (
        ("student_identity", "Student ID cards and QR codes"),
        ("boarding_management", "Boarding (untick for a day school)"),
        ("movement_safety", "Exeats and gate records"),
        ("student_welfare", "Sick bay, conduct and welfare"),
        ("guardian_communication", "SMS, WhatsApp and guardian help"),
        ("insights_reporting", "Reports and the daily digest"),
    )
    addon_features = forms.MultipleChoiceField(
        choices=ADDON_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Features this school will use",
        help_text="All of these are in every plan. Untick what the school does not need.",
    )
    max_students = forms.IntegerField(
        min_value=0,
        required=False,
        label="Most students allowed",
        help_text="Leave empty to use the plan's limit.",
    )
    max_staff = forms.IntegerField(
        min_value=0,
        required=False,
        label="Most staff who can sign in",
        help_text="Leave empty to use the plan's limit.",
    )
    custom_base_price = forms.DecimalField(
        min_value=0,
        required=False,
        label="Agreed price (GHS)",
        help_text="Enterprise plan only.",
    )
    custom_student_capacity = forms.IntegerField(
        min_value=0,
        required=False,
        label="Agreed number of students",
        help_text="Enterprise plan only.",
    )
    custom_staff_capacity = forms.IntegerField(
        min_value=0,
        required=False,
        label="Agreed number of staff",
        help_text="Enterprise plan only.",
    )
    enterprise_contract_ref = forms.CharField(
        max_length=100,
        required=False,
        label="Contract number",
        help_text="Enterprise plan only.",
    )

    def __init__(
        self,
        *args,
        plan_tier="free",
        billing_cycle="termly",
        profile=SetupProfile(),
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.profile = profile
        if not profile.has_secondary:
            self.fields["addon_features"].choices = [
                choice
                for choice in self.ADDON_CHOICES
                if choice[0] not in SECONDARY_ONLY_FEATURES
            ]
        self.plan_tier = plan_tier
        self.billing_cycle = billing_cycle
        defaults = PLAN_DEFAULTS.get(plan_tier, PLAN_DEFAULTS["free"])
        for key in ("max_students", "max_staff"):
            self.fields[key].initial = defaults.get(key)
        if not self.initial.get("addon_features"):
            self.initial["addon_features"] = [
                key
                for key, _ in self.fields["addon_features"].choices
                if defaults.get(key) is True
                and not (key == "boarding_management" and profile.is_day_only)
            ]

    def clean_addon_features(self):
        selected = self.cleaned_data["addon_features"]
        if not self.profile.has_secondary:
            # Not shown to a basic school, but kept in its plan in case it adds SHS.
            selected = [*selected, *sorted(SECONDARY_ONLY_FEATURES)]
        return selected


class OnboardingAdminForm(StyledOnboardingForm):
    username = forms.CharField(max_length=150, required=False)
    email = forms.EmailField(
        required=False, help_text="The sign-in link is sent here."
    )
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    create_admin = forms.BooleanField(
        required=False,
        initial=True,
        label="Add this administrator now",
        help_text="A school cannot open until it has an administrator.",
    )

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


BASIC_TERM_CHOICES = tuple(
    choice for choice in AcademicTerm.TermChoice.choices if choice[0].isdigit()
)
# SHS and SHTS run semesters, but a school may still use terms.
SECONDARY_TERM_CHOICES = (
    *(choice for choice in AcademicTerm.TermChoice.choices if not choice[0].isdigit()),
    *BASIC_TERM_CHOICES,
)


class OnboardingCalendarForm(StyledOnboardingForm):
    academic_year_start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    academic_year_end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    term = forms.ChoiceField(choices=BASIC_TERM_CHOICES, label="Current term")
    term_start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    term_end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    secondary_term = forms.ChoiceField(
        choices=SECONDARY_TERM_CHOICES, label="Current semester or term"
    )
    secondary_term_start = forms.DateField(
        label="Start date", widget=forms.DateInput(attrs={"type": "date"})
    )
    secondary_term_end = forms.DateField(
        label="End date", widget=forms.DateInput(attrs={"type": "date"})
    )

    def __init__(self, *args, profile=SetupProfile(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["term_start"].label = "Start date"
        self.fields["term_end"].label = "End date"
        self.profile = profile
        if not profile.has_basic:
            self.fields["term"].choices = SECONDARY_TERM_CHOICES
            self.fields["term"].label = "Current semester or term"
        if not profile.is_combined:
            for name in ("secondary_term", "secondary_term_start", "secondary_term_end"):
                del self.fields[name]

    @property
    def calendars(self):
        """The academic year, then one group of term fields for each calendar."""
        groups = [("Current term", "term")]
        if self.profile.is_combined:
            groups = [("KG, Primary and JHS", "term"), ("SHS and SHTS", "secondary_term")]
        return [
            {
                "heading": "Academic year",
                "fields": [self["academic_year_start"], self["academic_year_end"]],
            },
            *(
                {
                    "heading": heading,
                    "fields": [self[name], self[f"{name}_start"], self[f"{name}_end"]],
                }
                for heading, name in groups
            ),
        ]

    def clean(self):
        cleaned_data = super().clean()
        year_start = cleaned_data.get("academic_year_start")
        year_end = cleaned_data.get("academic_year_end")
        if year_start and year_end and year_end <= year_start:
            self.add_error("academic_year_end", "End date must be after the start date.")
            return cleaned_data
        for name in ("term", "secondary_term"):
            start = cleaned_data.get(f"{name}_start")
            end = cleaned_data.get(f"{name}_end")
            if start and end and end <= start:
                self.add_error(f"{name}_end", "End date must be after the start date.")
            for field, value in ((f"{name}_start", start), (f"{name}_end", end)):
                if (
                    value
                    and year_start
                    and year_end
                    and not year_start <= value <= year_end
                ):
                    self.add_error(field, "This date is outside the academic year.")
        return cleaned_data


def structure_sections(profile):
    """The kinds of record a school may enter, by its levels and boarding."""
    if not profile.has_secondary:
        return ()
    if profile.is_day_only:
        return ("houses", "programmes", "class_groups")
    return ("houses", "dormitories", "rooms", "programmes", "class_groups")


class OnboardingStructureForm(StyledOnboardingForm):
    create_houses = forms.BooleanField(required=False)
    create_dormitories = forms.BooleanField(required=False)
    create_rooms = forms.BooleanField(required=False)
    create_programmes = forms.BooleanField(required=False)
    create_class_groups = forms.BooleanField(required=False)
    skip_structure = forms.BooleanField(required=False)

    CLASS_COUNT_PREFIX = "classes_"

    def __init__(self, *args, profile=SetupProfile(), class_counts=None, **kwargs):
        super().__init__(*args, **kwargs)
        sections = structure_sections(profile)
        self.flags = [f"create_{key}" for key in sections]
        for name in list(self.fields):
            if name.startswith("create_") and name not in self.flags:
                del self.fields[name]
        self.class_count_names = []
        for cohort in school_cohorts(profile.levels):
            if cohort.school_level in SECONDARY_SCHOOL_LEVELS:
                continue
            name = f"{self.CLASS_COUNT_PREFIX}{cohort.code}"
            self.fields[name] = forms.IntegerField(
                label=cohort.label,
                min_value=0,
                max_value=MAX_CLASSES_PER_YEAR,
                required=False,
                initial=(class_counts or {}).get(cohort.code),
                widget=forms.NumberInput(
                    attrs={
                        "class": TEXT_CONTROL_CLASS,
                        "inputmode": "numeric",
                        "data-class-year": cohort.code,
                    }
                ),
            )
            self.class_count_names.append(name)

    @property
    def class_count_fields(self):
        return [self[name] for name in self.class_count_names]

    def class_counts(self):
        """The number of classes entered for each basic year, such as P4."""
        return {
            name.removeprefix(self.CLASS_COUNT_PREFIX): self.cleaned_data[name]
            for name in self.class_count_names
            if self.cleaned_data.get(name) is not None
        }

    def clean(self):
        cleaned_data = super().clean()
        chosen = any(cleaned_data.get(name) for name in self.flags)
        if cleaned_data.get("skip_structure"):
            # Counts already saved are filled in, so only a new number conflicts.
            if chosen or set(self.changed_data).intersection(self.class_count_names):
                raise forms.ValidationError(
                    "Choose either Skip structure or one or more structure types."
                    if self.flags
                    else "Either enter the number of classes or choose Skip structure."
                )
        elif not chosen and not any(
            cleaned_data.get(name) for name in self.class_count_names
        ):
            if not any(name in self.errors for name in self.class_count_names):
                raise forms.ValidationError(
                    "Select at least one structure type or choose Skip structure."
                    if self.flags
                    else "Enter the number of classes or choose Skip structure."
                )
        return cleaned_data


class OnboardingRosterForm(StyledOnboardingForm):
    roster_file = forms.FileField(
        required=False,
        label="Student list file",
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,.xlsx"}),
    )
    skip_roster = forms.BooleanField(
        required=False, label="Skip this, the school will add students later"
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("skip_roster") and cleaned_data.get("roster_file"):
            raise forms.ValidationError(
                "Choose a file or skip this step, not both."
            )
        return cleaned_data


class OnboardingReadinessForm(StyledOnboardingForm):
    activate_after_ready = forms.BooleanField(
        required=False, label="Open the school as soon as setup is complete"
    )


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
        "school_level": "w-24",
        "form_level": "w-28",
        "programme_name": "w-48",
        "divisions": "w-20",
    }
    preselected_fields = ("school_level", "form_level")
    parent_field = "programme_name"

    school_level = forms.ChoiceField(
        choices=[
            (level.value, level.value)
            for level in SchoolLevel
            if level in SECONDARY_SCHOOL_LEVELS
        ],
        label="Level",
    )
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

    def __init__(self, *args, programme_choices=(), class_levels=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["programme_name"].choices = [
            ("", "Choose a programme"),
            *programme_choices,
        ]
        # Only a school with both SHS and SHTS has to say which one a class is in.
        self.only_level = None
        if len(class_levels) < 2:
            del self.fields["school_level"]
            self.only_level = next(iter(class_levels), None)

    def clean(self):
        cleaned_data = super().clean()
        if self.only_level == SchoolLevel.SHTS:
            cleaned_data["school_level"] = SchoolLevel.SHTS.value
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
                    cleaned_data.get("school_level") or SchoolLevel.SHS,
                    cleaned_data.get("form_level"),
                    cleaned_data.get("programme_name"),
                ),
            ),
        )


MAX_CLASS_GROUP_ROWS = 60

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
        # Seven programmes in three forms, for both SHS and SHTS, need 42 rows.
        max_num=MAX_CLASS_GROUP_ROWS,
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
    class_levels=(),
    sections=tuple(ONBOARDING_STRUCTURE_FORMSETS),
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
        "class_groups": {
            "programme_choices": class_programme_choices,
            "class_levels": class_levels,
        },
    }
    return {
        key: formset_class(
            data=data,
            prefix=key,
            initial=initial.get(key, []),
            form_kwargs=form_kwargs[key],
        )
        for key, formset_class in ONBOARDING_STRUCTURE_FORMSETS.items()
        if key in sections
    }
