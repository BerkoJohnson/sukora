import json
import re
from datetime import datetime
from uuid import UUID

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.humanize.templatetags.humanize import ordinal
from django.db import models
from django.db.models import Count, F, Q
from django.utils import timezone
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from tenancy.entitlements import feature_enabled
from .models import (
    AdmissionApplication,
    AdmissionDocumentRequirement,
    DORMITORY_GENDER_BY_STUDENT_GENDER,
    DisputeCase,
    DisciplinaryCode,
    DormitoryCapacityException,
    Exeat,
    ExeatCategory,
    ExeatReconciliation,
    ExeatReview,
    GroupSMSCampaign,
    GateDutyAssignment,
    LateReturnIncident,
    OperationalSettings,
    RollCallCorrection,
    RollCallEntry,
    SickBayVisit,
    ScheduledReportEmail,
    SchoolConfiguration,
    StaffRole,
    UserProfile,
    Student,
    StudentContact,
    StudentStatusRequest,
    Programme,
    House,
    Dormitory,
    DormitoryRoom,
    ClassGroup,
    Guardian,
    HouseMaster,
    AcademicTerm,
    AcademicYear,
    Campus,
    SchoolLevel,
    SCHOOL_LEVEL_GRADE_BOUNDS,
    BASIC_SCHOOL_LEVELS,
    INDEX_NUMBER_NEEDED,
    SECONDARY_SCHOOL_LEVELS,
    AcademicPeriod,
    DisciplinaryRecord,
    TeacherIncidentReport,
    WhatsAppHelpTopic,
    Department,
    Subject,
    FormMasterAssignment,
    TimeTable,
    TimeSlot,
    Period,
    ClassYear,
    SubjectAllocation,
    ParallelSubjectGroup,
    TeacherClassification,
    TeacherPreference,
    ReservedPeriod,
    Assessment,
    ClassWork,
    Examination,
    get_user_profile,
    needs_index_number,
    senior_housemasters_for,
    staff_role_choices,
    staff_role_label,
    AuditEvent,
    ParentConversation,
)
from .permissions import (
    NON_TEACHING_ROLES,
    filter_queryset_by_campus,
    get_campus_scope,
    get_hod_eligible_profiles_queryset,
)
from .widgets import PrivateStudentPhotoInput
from .services.admission_numbers import (
    claim_admission_number,
    current_admission_year,
    is_admission_number_taken,
    next_admission_number,
)
from .services.exeat_times import (
    exeat_allowed_hours,
    exeat_timezone,
    exeat_window_label,
    validate_exeat_not_in_past,
    validate_exeat_schedule,
)
from .services.occupancy import format_bed_label
from .services.school_levels import class_cohort, secondary_year_q
from .services.sms import normalize_phone_number
from .services.sms_optout import guardian_has_active_student_link

# Report types that are point-in-time snapshots. They ignore the date range and
# term filters entirely, so those controls are rendered disabled on their filter
# bars instead of silently accepting values that have no effect.
REPORTS_WITHOUT_PERIOD_FILTERS = frozenset(
    {
        "housing",
        "placement_exceptions",
        "room_register",
        "data_completeness",
    }
)

# Controls that only carry meaning for a period-scoped report.
PERIOD_FILTER_FIELDS = ("date_from", "date_to", "term")
STUDENT_SCOPE_CHOICES = (
    ("all", "All students"),
    ("boarding", "Boarding students"),
    ("day", "Day students"),
)
REPORTS_WITH_STUDENT_SCOPE = frozenset(
    {
        "discipline",
        "welfare_infirmary",
        "data_completeness",
        "conduct_normalized",
        "intervention_effectiveness",
    }
)


def _uuid_or_none(value):
    try:
        return UUID(str(getattr(value, "pk", value)))
    except (TypeError, ValueError, AttributeError):
        return None


def available_dormitory_rooms(dormitory_id=None, include_room_id=None):
    """Return rooms that still have a free bed.

    Passing ``dormitory_id=None`` returns every available room; the create form
    uses that as a no-JavaScript fallback so the room control is never empty.
    """

    room_queryset = DormitoryRoom.objects.select_related(
        "dormitory", "dormitory__house"
    ).annotate(
        occupied=Count(
            "students",
            filter=Q(
                students__residency=Student.ResidencyStatus.BOARDING,
                students__status__in=(
                    Student.EnrollmentStatus.ENROLLED,
                    Student.EnrollmentStatus.APPROVED,
                    Student.EnrollmentStatus.IN_PROGRESS,
                ),
            ),
        )
    )
    available_rooms = Q(occupied__lt=F("capacity"))
    if include_room_id:
        available_rooms |= Q(pk=include_room_id)
    if dormitory_id:
        room_queryset = room_queryset.filter(dormitory_id=dormitory_id)
    return room_queryset.filter(available_rooms).order_by(
        "dormitory__house__display_order",
        "dormitory__house__name",
        "dormitory__name",
        "name",
    )


def report_uses_period_filters(report_type):
    """Return True when the given report type consumes the date/term filters."""
    return report_type not in REPORTS_WITHOUT_PERIOD_FILTERS


class ReportFilterForm(forms.Form):
    REPORT_CHOICES = (
        ("housing", "Boarding occupancy & placement"),
        ("attendance", "Roll-call attendance & follow-up"),
        ("exeats", "Exeat & gate compliance"),
        ("discipline", "Disciplinary trends"),
        ("placement_exceptions", "Placement exception queue"),
        ("attendance_league", "House attendance league"),
        ("overdue_register", "Overdue & late-return register"),
        ("gate_conflicts", "Gate / roll-call conflicts"),
        ("approval_turnaround", "Exeat approval turnaround"),
        ("exeat_analytics", "Exeat type & destination analytics"),
        ("room_register", "Room bed-allocation register"),
        ("staff_activity", "Staff activity & workload"),
        ("welfare_infirmary", "Welfare & infirmary referrals"),
        ("data_completeness", "Data completeness / register hygiene"),
        ("movement_concerns", "Movement concern reports"),
        ("conduct_normalized", "Conduct normalized by house size"),
        ("intervention_effectiveness", "Intervention effectiveness"),
    )

    report = forms.ChoiceField(
        choices=REPORT_CHOICES,
        required=False,
        label="Detailed report",
        widget=forms.Select(
            attrs={
                "class": "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm",
                "onchange": "this.form.submit()",
            }
        ),
    )
    date_from = forms.DateField(
        required=False,
        label="From",
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm",
            }
        ),
    )
    date_to = forms.DateField(
        required=False,
        label="To",
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm",
            }
        ),
    )
    term = forms.ModelChoiceField(
        queryset=AcademicTerm.objects.select_related("academic_year").order_by(
            "-start_date"
        ),
        required=False,
        label="Academic term",
        empty_label="All terms",
        widget=forms.Select(
            attrs={
                "class": "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            }
        ),
    )
    student_scope = forms.ChoiceField(
        choices=STUDENT_SCOPE_CHOICES,
        required=False,
        initial="all",
        label="Student group",
        widget=forms.Select(
            attrs={
                "class": "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm",
            }
        ),
    )

    def __init__(self, *args, disabled_fields=(), user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            from core.permissions import allowed_report_student_scopes, can_access_report_type

            self.fields["report"].choices = tuple(
                choice
                for choice in self.fields["report"].choices
                if can_access_report_type(user, choice[0])
            )
            allowed_scopes = allowed_report_student_scopes(user)
            self.fields["student_scope"].choices = tuple(
                choice
                for choice in STUDENT_SCOPE_CHOICES
                if choice[0] in allowed_scopes
            )
            self.fields["student_scope"].initial = (
                "all" if "all" in allowed_scopes else "boarding"
            )
        for name in disabled_fields:
            field = self.fields.get(name)
            if field is None:
                continue
            field.disabled = True
            field.widget.attrs["disabled"] = "disabled"

    def clean(self):
        cleaned_data = super().clean()
        date_from = cleaned_data.get("date_from")
        date_to = cleaned_data.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_to", "End date must be on or after the start date.")
        return cleaned_data


class StudentScopeFilterForm(forms.Form):
    student_scope = forms.ChoiceField(
        choices=STUDENT_SCOPE_CHOICES,
        required=False,
        initial="all",
        label="Student group",
        widget=forms.Select(
            attrs={
                "class": "rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm",
            }
        ),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            from core.permissions import allowed_report_student_scopes

            allowed_scopes = allowed_report_student_scopes(user)
            self.fields["student_scope"].choices = tuple(
                choice
                for choice in STUDENT_SCOPE_CHOICES
                if choice[0] in allowed_scopes
            )
            self.fields["student_scope"].initial = (
                "all" if "all" in allowed_scopes else "boarding"
            )


class MovementConcernReportForm(forms.Form):
    details = forms.CharField(
        max_length=1000,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "maxlength": 1000,
                "autocomplete": "off",
            }
        ),
        label="What concerns you about this movement?",
        help_text="Do not include sensitive personal information.",
    )


class MovementConcernReviewForm(forms.Form):
    note = forms.CharField(
        label="What did you do about it?",
        max_length=2000,
        help_text="Saved with your name. It cannot be changed later.",
        widget=forms.Textarea(attrs={"class": "student-form-control min-h-28"}),
    )


class ParentContactForm(forms.ModelForm):
    """One call, meeting, letter or visit. ``instance`` names the student."""

    class Meta:
        model = ParentConversation
        fields = (
            "guardian",
            "channel",
            "initiated_by",
            "summary",
            "notes",
            "outcome",
            "follow_up_date",
        )
        labels = {
            "guardian": "Who was it with?",
            "channel": "How?",
            "initiated_by": "Who started it?",
            "summary": "What was it about?",
            "notes": "What was said",
            "outcome": "Result",
            "follow_up_date": "Follow up on",
        }
        help_texts = {
            "summary": "",
            "notes": "Saved entries cannot be changed. To correct one, add another.",
            "follow_up_date": "Leave empty if none is planned.",
        }
        widgets = {
            "guardian": forms.Select(attrs={"class": "student-form-control"}),
            "channel": forms.Select(attrs={"class": "student-form-control"}),
            "initiated_by": forms.Select(attrs={"class": "student-form-control"}),
            "summary": forms.TextInput(attrs={"class": "student-form-control"}),
            "notes": forms.Textarea(attrs={"class": "student-form-control min-h-28"}),
            "outcome": forms.Select(attrs={"class": "student-form-control"}),
            "follow_up_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"class": "student-form-control", "type": "date"},
            ),
        }

    def __init__(self, *args, contacts=(), **kwargs):
        super().__init__(*args, **kwargs)
        # The school must not contact a blocked person, so they are not offered.
        people = {
            entry.guardian.pk: f"{entry.guardian.full_name} ({entry.role})"
            for entry in contacts
            if not entry.is_blocked
        }
        guardian = self.fields["guardian"]
        guardian.queryset = Guardian.objects.filter(pk__in=people)
        guardian.empty_label = "Someone else (say who in the notes)"
        guardian.label_from_instance = lambda person: people[person.pk]
        if not self.is_bound:
            main = next((entry for entry in contacts if entry.is_main), None)
            self.initial["guardian"] = main.guardian.pk if main else None

    def clean_follow_up_date(self):
        day = self.cleaned_data["follow_up_date"]
        if day and day < timezone.localdate():
            raise ValidationError("Choose today or a later date.")
        return day

    def clean(self):
        data = super().clean()
        needs_action = data.get("outcome") == ParentConversation.Outcome.PENDING_ACTION
        if (
            needs_action
            and not data.get("follow_up_date")
            and "follow_up_date" not in self.errors
        ):
            self.add_error("follow_up_date", "Choose when to follow this up.")
        return data


class ActivityHistoryForm(forms.Form):
    """Filters for the activity history, offering only what has been recorded."""

    action = forms.ChoiceField(
        required=False,
        label="Action",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    person = forms.ModelChoiceField(
        queryset=get_user_model().objects.none(),
        required=False,
        label="Person",
        empty_label="Everyone",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    date_from = forms.DateField(
        required=False,
        label="From",
        widget=forms.DateInput(attrs={"class": "student-form-control", "type": "date"}),
    )
    date_to = forms.DateField(
        required=False,
        label="To",
        widget=forms.DateInput(attrs={"class": "student-form-control", "type": "date"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = dict(AuditEvent.Action.choices)
        used = AuditEvent.objects.order_by().values_list("action", flat=True).distinct()
        self.fields["action"].choices = [
            ("", "All actions"),
            *sorted(
                ((value, labels.get(value, value)) for value in used),
                key=lambda choice: choice[1],
            ),
        ]
        person = self.fields["person"]
        person.queryset = (
            get_user_model()
            .objects.filter(
                models.Exists(AuditEvent.objects.filter(actor=models.OuterRef("pk")))
            )
            .order_by("first_name", "last_name", "username")
        )
        person.label_from_instance = lambda user: (
            user.get_full_name() or user.get_username()
        )

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and end < start:
            self.add_error("date_to", "Choose a date on or after the first one.")
        return data


class GradeRowForm(forms.Form):
    """One grade of a scale. An empty row is ignored."""

    grade = forms.CharField(
        max_length=8,
        required=False,
        label="Grade",
        widget=forms.TextInput(attrs={"class": "student-form-control"}),
    )
    remark = forms.CharField(
        max_length=60,
        required=False,
        label="Remark",
        widget=forms.TextInput(attrs={"class": "student-form-control"}),
    )
    minimum_score = forms.DecimalField(
        min_value=0,
        max_value=100,
        max_digits=5,
        decimal_places=2,
        required=False,
        label="Lowest score",
        widget=forms.NumberInput(attrs={"class": "student-form-control", "step": "any"}),
    )

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        has_score = data["minimum_score"] is not None
        if data["grade"] and not has_score:
            self.add_error("minimum_score", "Enter the lowest score for this grade.")
        elif not data["grade"] and (has_score or data["remark"]):
            self.add_error("grade", "Enter the grade, or empty this row.")
        return data


class BaseGradeRows(forms.BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        bands = self.bands()
        if not bands:
            raise ValidationError("Add at least one grade.")
        grades = [grade.casefold() for grade, _, _ in bands]
        scores = [score for _, _, score in bands]
        if len(set(grades)) < len(grades):
            raise ValidationError("Use each grade only once.")
        if len(set(scores)) < len(scores):
            raise ValidationError("Two grades cannot start at the same score.")
        if min(scores) != 0:
            raise ValidationError(
                "Add a lowest grade that starts at 0, so that every score has a grade."
            )

    def bands(self):
        """The filled rows as (grade, remark, lowest score), highest first."""
        rows = [form.cleaned_data for form in self.forms]
        return sorted(
            (
                (row["grade"], row["remark"], row["minimum_score"])
                for row in rows
                if row.get("grade")
            ),
            key=lambda band: band[2],
            reverse=True,
        )


class ExeatDateTimeField(forms.DateTimeField):
    def to_python(self, value):
        with timezone.override(exeat_timezone()):
            return super().to_python(value)

    def prepare_value(self, value):
        if isinstance(value, datetime) and timezone.is_aware(value):
            return timezone.localtime(value, exeat_timezone()).strftime(
                "%Y-%m-%dT%H:%M"
            )
        return super().prepare_value(value)


class ExeatRequestForm(forms.ModelForm):
    """
    STEP 1 — Draft / Request form.

    Used by House Tutors, Housemasters and Admins to SUBMIT a new leave
    request on behalf of a student. The form always saves with status=PENDING
    (the user is never offered an approval option here). All authorization
    fields are removed — they are handled separately by ExeatApprovalForm
    during Step 2 (Housemaster review).

    Role who sees this: EXEAT_CREATE_ROLES (Admin, Senior HM, Housemaster, House Tutor).
    """

    class Meta:
        model = Exeat
        fields = [
            "student",
            "exeat_type",
            "category",
            "expected_departure",
            "expected_return",
            "destination",
            "reason",
            "status",  # kept in fields but forced + disabled (Pending only)
        ]
        field_classes = {
            "expected_departure": ExeatDateTimeField,
            "expected_return": ExeatDateTimeField,
        }
        widgets = {
            "student": forms.HiddenInput(),
            "exeat_type": forms.Select(
                attrs={
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 font-medium text-slate-800 transition"
                }
            ),
            "category": forms.Select(
                attrs={
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 font-medium text-slate-800 transition"
                }
            ),
            "expected_departure": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 text-slate-800 transition",
                }
            ),
            "expected_return": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 text-slate-800 transition",
                }
            ),
            "destination": forms.TextInput(
                attrs={
                    "placeholder": "e.g. Korle-Bu Hospital, Accra / Guardian Residence, Kumasi",
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 text-slate-800 placeholder-slate-400 transition",
                }
            ),
            "reason": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Provide specific justification, clinic referral notes, or guardian authorization details...",
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 text-slate-800 placeholder-slate-400 transition",
                }
            ),
            "status": forms.Select(
                attrs={
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/60 text-slate-600 font-medium transition cursor-not-allowed",
                    "disabled": "disabled",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Backward compatibility: older clients submit exeat_type without category.
        # Resolve a matching active category so legacy and new request payloads
        # both use the same policy path.
        if self.is_bound and not self.data.get(self.add_prefix("category")):
            legacy_type = self.data.get(self.add_prefix("exeat_type"))
            if legacy_type:
                category = ExeatCategory.objects.filter(
                    is_active=True,
                    legacy_exeat_type=legacy_type,
                ).order_by("name").first()
                if category:
                    data = self.data.copy()
                    data[self.add_prefix("category")] = str(category.pk)
                    self.data = data

        self.fields["student"].queryset = Student.objects.exclude(
            status=Student.EnrollmentStatus.COMPLETED
        ).filter(residency=Student.ResidencyStatus.BOARDING)
        self.fields["category"].queryset = ExeatCategory.objects.filter(
            is_active=True
        ).order_by("name")
        self.fields["category"].required = True

        # Force status to PENDING — this form cannot approve a pass.
        # Disabled UI + backend override in clean() guarantee this.
        self.fields["status"].choices = [
            (
                Exeat.Status.PENDING,
                Exeat.Status.PENDING.label + " — Housemaster Review Required",
            )
        ]
        self.initial["status"] = Exeat.Status.PENDING
        self.fields["status"].disabled = True
        self.fields["status"].required = False  # never user-facing, value is coerced

        window_start, window_end = exeat_allowed_hours()
        window_label = exeat_window_label()
        self.fields["expected_departure"].help_text = (
            f"Departure must be within {window_label} school time (emergency and medical passes may be drafted outside this window for emergency review)."
        )
        self.fields["expected_return"].help_text = (
            "Return must be after departure and within the category's maximum duration."
        )

        # Default to a valid departure and return in the school's local time.
        # Add a 15-minute buffer so normal form entry does not push the default
        # departure into the past and skip generating the guardian consent link.
        zone = exeat_timezone()
        now = timezone.localtime(timezone.now(), zone)
        if not self.initial.get("expected_departure"):
            departure = (now + timezone.timedelta(minutes=15)).replace(
                second=0, microsecond=0
            )
            if not window_start <= departure.hour < window_end:
                if departure.hour >= window_end:
                    departure += timezone.timedelta(days=1)
                departure = departure.replace(
                    hour=window_start, minute=0, second=0, microsecond=0
                )
            self.initial["expected_departure"] = departure.strftime(
                "%Y-%m-%dT%H:%M"
            )
        if not self.initial.get("expected_return"):
            departure_value = self.initial["expected_departure"]
            if isinstance(departure_value, datetime):
                if timezone.is_naive(departure_value):
                    departure_date = departure_value.date()
                else:
                    departure_date = timezone.localtime(
                        departure_value, zone
                    ).date()
            else:
                parsed_departure = datetime.fromisoformat(departure_value)
                if timezone.is_aware(parsed_departure):
                    departure_date = timezone.localtime(
                        parsed_departure, zone
                    ).date()
                else:
                    departure_date = parsed_departure.date()
            return_hour = max(window_start, min(17, window_end - 1))
            tomorrow_evening = datetime.combine(
                departure_date + timezone.timedelta(days=1),
                datetime.min.time(),
                tzinfo=zone,
            ).replace(hour=return_hour)
            self.initial["expected_return"] = tomorrow_evening.strftime(
                "%Y-%m-%dT%H:%M"
            )

    def clean(self):
        cleaned_data = super().clean()
        student = cleaned_data.get("student")
        departure = cleaned_data.get("expected_departure")
        expected_return = cleaned_data.get("expected_return")
        category = cleaned_data.get("category")

        if category and category.legacy_exeat_type:
            cleaned_data["exeat_type"] = category.legacy_exeat_type

        if student:
            from core.services.calendar_guard import get_active_academic_term

            try:
                get_active_academic_term(student)
            except ValidationError as error:
                self.add_error(
                    "student",
                    "Set up an active academic year and term before issuing "
                    f"exeat passes. {error.messages[0]}",
                )

        # 1. Enforce student residency rule
        if student and student.residency == Student.ResidencyStatus.DAY:
            raise ValidationError(
                {
                    "student": "Day students are not boarded and do not require exeat passes."
                }
            )
        if student and student.status == Student.EnrollmentStatus.COMPLETED:
            raise ValidationError(
                {"student": "Completed students cannot request new exeat passes."}
            )

        # 2. Shared schedule validation
        if departure and expected_return:
            allow_night_pending = bool(
                cleaned_data.get("exeat_type") == Exeat.ExeatType.EMERGENCY
                or (
                    category
                    and getattr(category, "allows_restricted_override", False)
                )
            )
            try:
                validate_exeat_schedule(
                    departure,
                    expected_return,
                    category=category,
                    allow_night_pending=allow_night_pending,
                )
            except ValidationError as error:
                if hasattr(error, "message_dict"):
                    for field_name, messages in error.message_dict.items():
                        self.add_error(field_name, messages)
                else:
                    raise
            try:
                validate_exeat_not_in_past(departure, expected_return)
            except ValidationError as error:
                self.add_error(None, error)

        # 3. Backend coercion: status MUST end up PENDING regardless of any POST tampering.
        cleaned_data["status"] = Exeat.Status.PENDING

        return cleaned_data


class ExeatReconciliationForm(forms.ModelForm):
    class Meta:
        model = ExeatReconciliation
        fields = ("outcome", "actual_departure", "actual_return", "reason")
        widgets = {
            "outcome": forms.Select(
                attrs={
                    "class": "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm",
                    "x-model": "outcome",
                    "@change": "clearUnusedTimes()",
                }
            ),
            "actual_departure": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                    "class": "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm",
                    "x-ref": "departure",
                    ":disabled": "outcome === 'unused'",
                }
            ),
            "actual_return": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local",
                    "class": "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm",
                    "x-ref": "returnTime",
                    ":disabled": "outcome === 'unused'",
                }
            ),
            "reason": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": "Record what was confirmed and how it was verified.",
                    "class": "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].label = "Reconciliation notes / evidence"
        self.fields["reason"].required = True
        self.fields["actual_departure"].required = False
        self.fields["actual_return"].required = False

    def clean(self):
        cleaned_data = super().clean()
        outcome = cleaned_data.get("outcome")
        departure = cleaned_data.get("actual_departure")
        returned = cleaned_data.get("actual_return")

        if (
            outcome
            in (
                ExeatReconciliation.Outcome.STUDENT_OUT,
                ExeatReconciliation.Outcome.RETURNED,
            )
            and not departure
        ):
            self.add_error(
                "actual_departure", "Enter the confirmed or best-known departure time."
            )
        if outcome == ExeatReconciliation.Outcome.RETURNED and not returned:
            self.add_error(
                "actual_return", "Enter the confirmed or best-known return time."
            )
        if outcome == ExeatReconciliation.Outcome.UNUSED and (departure or returned):
            self.add_error(
                "actual_departure", "An unused pass cannot have travel timestamps."
            )
        if outcome != ExeatReconciliation.Outcome.RETURNED and returned:
            self.add_error(
                "actual_return",
                "A return time is only valid when the student has returned.",
            )
        if departure and returned and returned <= departure:
            self.add_error("actual_return", "Return time must be after departure time.")
        return cleaned_data


class ExeatApprovalForm(forms.ModelForm):
    """
    STEP 2 — Review form.

    Used ONLY by the student's assigned Housemaster, Senior Housemaster or an
    Admin to approve or reject a PENDING exeat request.

    Smart behaviour:
      * status choices restricted to [Approved, Rejected] only (Pending/Cancelled
        are handled elsewhere).
      * approved_by queryset is SCOPED: only the student's own Housemaster and the
        Senior Housemaster are shown as options.
      * If the current reviewing user is linked to a HouseMaster record and has
        jurisdiction, that record is auto-selected as the initial/default authorizer
        (so a Housemaster approving their own student never scrolls to pick themselves).
      * approval_remarks required on Reject, optional on Approve.
    """

    class Meta:
        model = Exeat
        fields = ["status", "approved_by", "approval_remarks"]
        widgets = {
            "status": forms.Select(
                attrs={
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 font-medium text-slate-800 transition"
                }
            ),
            "approved_by": forms.Select(
                attrs={
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 font-medium text-slate-800 transition"
                }
            ),
            "approval_remarks": forms.Textarea(
                attrs={
                    "rows": 2,
                    "placeholder": "If Approved: conditions (e.g. report back with hospital card, guardian escort required). "
                    "If Rejected: reason for refusal (required)...",
                    "class": "w-full px-3 py-2 text-xs rounded-lg border border-slate-200 bg-slate-50/80 focus:bg-white focus:outline-none focus:ring-1 focus:ring-brand-500 text-slate-800 placeholder-slate-400 transition",
                }
            ),
        }

    def __init__(self, *args, student=None, reviewing_user=None, **kwargs):
        """
        Args:
            student: the Student this Exeat belongs to (required to scope authorizer dropdown).
            reviewing_user: the Django auth User currently reviewing the form (used for auto-select).
        """
        super().__init__(*args, **kwargs)

        # 1. Status choices: only Approve / Reject during review step.
        self.fields["status"].choices = [
            (Exeat.Status.APPROVED, Exeat.Status.APPROVED.label),
            (Exeat.Status.REJECTED, Exeat.Status.REJECTED.label),
        ]

        # 2. Scope the approving Housemaster dropdown to valid signatories only:
        #    * the student's own assigned Housemaster(s) for their house
        #    * the Senior Housemasters who cover the student's campus (D42)
        eligible_qs = HouseMaster.objects.select_related(
            "house", "user__profile__campus"
        )
        if student is not None:
            allowed = models.Q(pk__in=senior_housemasters_for(student).values("pk"))
            if student.house_id:
                allowed |= models.Q(
                    house_id=student.house_id, is_senior_housemaster=False
                )
            eligible_qs = eligible_qs.filter(allowed)
        eligible_qs = eligible_qs.order_by("-is_senior_housemaster", "full_name")
        self.fields["approved_by"].queryset = eligible_qs

        # 3. Auto-select the current user as authorizer IF they are a HouseMaster
        #    record AND in the eligible list. Prevents HMs from manually hunting for
        #    their own name. (Admins and Senior HMs can still override if needed.)
        self.medical_authorizer = False
        if reviewing_user is not None:
            profile = get_user_profile(reviewing_user)
            self.medical_authorizer = bool(
                profile and profile.role == StaffRole.MEDICAL
            )
            if self.medical_authorizer:
                # The named medical lead has no HouseMaster row. Attribute the
                # decision to the authenticated user instead of inventing a
                # HouseMaster signatory, and hide the inapplicable dropdown.
                self.instance.approved_by_user = reviewing_user
                self.instance.approved_by = None
                self.fields["approved_by"].widget = forms.HiddenInput()
            hm = getattr(reviewing_user, "housemaster", None)
            if (
                hm is not None
                and not self.medical_authorizer
                and eligible_qs.filter(pk=hm.pk).exists()
            ):
                self.initial.setdefault("approved_by", hm.pk)

        # Required state enforced in clean(), not via field.required to give clear messages.
        self.fields["approved_by"].required = False
        self.fields["approval_remarks"].required = False

    def clean(self):
        cleaned_data = super().clean()
        status = cleaned_data.get("status")
        approved_by = cleaned_data.get("approved_by")
        remarks = (cleaned_data.get("approval_remarks") or "").strip()

        # 1. Approve → an authorizer is mandatory. Medical leads are attributed
        # through approved_by_user and have no HouseMaster row to select.
        if self.medical_authorizer:
            cleaned_data["approved_by"] = None
            approved_by = None
        if (
            status == Exeat.Status.APPROVED
            and not approved_by
            and not self.medical_authorizer
        ):
            raise ValidationError(
                {
                    "approved_by": "An authorizing Housemaster must be selected when approving a pass. "
                    "Pick your own record if you are the signing Housemaster."
                }
            )

        # 2. Reject → a reason MUST be captured in approval_remarks
        if status == Exeat.Status.REJECTED and not remarks:
            self.add_error(
                "approval_remarks",
                "Please explain the reason for rejection in Conditions / Special Remarks "
                "(e.g. insufficient notice, no guardian confirmation, midterm restriction).",
            )
        if status == Exeat.Status.REJECTED:
            cleaned_data["approved_by"] = None

        return cleaned_data


# Backwards compatibility alias — any existing references to ExeatCreateForm in
# templates, imports or tests continue to work and get the Step-1 request form.
ExeatCreateForm = ExeatRequestForm


class DisciplinaryRecordForm(forms.ModelForm):
    """
    Form for logging student conduct infractions and disciplinary actions.

    Includes styled Tailwind form inputs, severity controls, and validation.
    """

    class Meta:
        model = DisciplinaryRecord
        fields = [
            "student",
            "offense",
            "severity",
            "action_taken",
            "description",
        ]
        widgets = {
            "student": forms.HiddenInput(),
            "offense": forms.TextInput(
                attrs={
                    "placeholder": "e.g. Overstayed Exeat, Sneaking to Town, Missing Roll Call, Bullying",
                    "class": "w-full px-3.5 py-2.5 text-xs rounded-xl border border-slate-700/80 bg-[#0f172a]/60 focus:bg-[#0f172a] focus:outline-none focus:ring-1 focus:ring-sky-500 focus:border-sky-500 text-white placeholder-slate-500 transition",
                }
            ),
            "severity": forms.Select(
                attrs={
                    "class": "w-full px-3.5 py-2.5 text-xs rounded-xl border border-slate-700/80 bg-[#0f172a]/60 focus:bg-[#0f172a] focus:outline-none focus:ring-1 focus:ring-sky-500 focus:border-sky-500 font-medium text-white transition",
                }
            ),
            "action_taken": forms.TextInput(
                attrs={
                    "placeholder": "e.g. Gating for 1 weekend, campus grounds work, warning letter, suspension referral",
                    "class": "w-full px-3.5 py-2.5 text-xs rounded-xl border border-slate-700/80 bg-[#0f172a]/60 focus:bg-[#0f172a] focus:outline-none focus:ring-1 focus:ring-sky-500 focus:border-sky-500 text-white placeholder-slate-500 transition",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Provide specific details regarding the incident, time/location observed, and any witness statements...",
                    "class": "w-full px-3.5 py-2.5 text-xs rounded-xl border border-slate-700/80 bg-[#0f172a]/60 focus:bg-[#0f172a] focus:outline-none focus:ring-1 focus:ring-sky-500 focus:border-sky-500 text-white placeholder-slate-500 transition",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not SchoolConfiguration.get_solo().has_secondary_levels:
            self.fields["offense"].widget.attrs["placeholder"] = (
                "e.g. Bullying, Fighting, Leaving class without permission"
            )
            self.fields["action_taken"].widget.attrs["placeholder"] = (
                "e.g. Spoke with parent, warning letter, extra class duty"
            )

    def clean(self):
        cleaned_data = super().clean()
        student = cleaned_data.get("student")
        offense = cleaned_data.get("offense")

        if not student:
            raise ValidationError(
                {"student": "Please select a student for this incident record."}
            )

        if not offense or not offense.strip():
            raise ValidationError(
                {"offense": "Please state the offense or infraction title."}
            )

        return cleaned_data


class CampusFieldMixin:
    """Keep a record's campus safe on model forms that expose ``campus``.

    Only active campuses can be newly chosen, but a record already on a
    deactivated campus keeps it, and a page that does not send the field leaves
    the stored campus alone instead of clearing it.
    """

    def _setup_campus_field(self):
        choices = Q(is_active=True)
        if self.instance.campus_id:
            choices |= Q(pk=self.instance.campus_id)
        self.fields["campus"].queryset = Campus.objects.filter(choices).order_by("name")
        self.fields["campus"].required = False

    def clean_campus(self):
        if (
            not self.instance._state.adding
            and self.add_prefix("campus") not in self.data
        ):
            return self.instance.campus
        return self.cleaned_data.get("campus")


class BirthDateMixin:
    def clean_date_of_birth(self):
        born = self.cleaned_data.get("date_of_birth")
        if born and born > timezone.localdate():
            raise ValidationError("The date of birth cannot be in the future.")
        return born


class AdmissionApplicationForm(BirthDateMixin, CampusFieldMixin, forms.ModelForm):
    class Meta:
        model = AdmissionApplication
        fields = (
            "applicant_full_name",
            "applicant_gender",
            "date_of_birth",
            "school_level",
            "programme",
            "campus",
            "academic_year",
            "entry_type",
            "previous_school",
            "previous_class",
            "guardian_full_name",
            "guardian_phone_number",
        )
        widgets = {
            "applicant_full_name": forms.TextInput(
                attrs={"class": "student-form-control", "autocomplete": "name"}
            ),
            "applicant_gender": forms.Select(
                attrs={"class": "student-form-control"}
            ),
            "date_of_birth": forms.DateInput(
                attrs={"type": "date", "class": "student-form-control"}
            ),
            "school_level": forms.Select(attrs={"class": "student-form-control"}),
            "programme": forms.Select(
                attrs={"class": "student-form-control"}
            ),
            "campus": forms.Select(attrs={"class": "student-form-control"}),
            "academic_year": forms.Select(
                attrs={"class": "student-form-control"}
            ),
            "entry_type": forms.Select(attrs={"class": "student-form-control"}),
            "previous_school": forms.TextInput(
                attrs={"class": "student-form-control"}
            ),
            "previous_class": forms.TextInput(
                attrs={"class": "student-form-control", "placeholder": "e.g. JHS 2"}
            ),
            "guardian_full_name": forms.TextInput(
                attrs={"class": "student-form-control", "autocomplete": "name"}
            ),
            "guardian_phone_number": forms.TextInput(
                attrs={
                    "class": "student-form-control",
                    "type": "tel",
                    "autocomplete": "tel",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        enabled_levels = SchoolConfiguration.get_solo().enabled_levels
        self.fields["school_level"].choices = [
            choice for choice in SchoolLevel.choices if choice[0] in enabled_levels
        ]
        self.fields["programme"].queryset = Programme.objects.order_by("name")
        # Schools with one level never see the field, so an omitted level means
        # the school's default. An explicitly blank choice is still an error.
        self.default_school_level = (
            SchoolLevel.SHS
            if SchoolLevel.SHS in enabled_levels or not enabled_levels
            else enabled_levels[0]
        )
        self.show_school_level = len(self.fields["school_level"].choices) > 1
        level_omitted = (
            self.is_bound and self.add_prefix("school_level") not in self.data
        )
        if level_omitted:
            self.fields["school_level"].required = False
        if self.initial.get("school_level") not in enabled_levels:
            self.initial["school_level"] = self.default_school_level
        self.fields["school_level"].widget.attrs["data-programme-levels"] = ",".join(
            sorted(str(level.value) for level in SECONDARY_SCHOOL_LEVELS)
        )
        school_level = (
            self.data.get(self.add_prefix("school_level"), self.default_school_level)
            if self.is_bound
            else self.initial["school_level"]
        )
        self.fields["programme"].required = school_level in SECONDARY_SCHOOL_LEVELS
        self._setup_campus_field()
        self.fields["entry_type"].required = False
        self.fields["entry_type"].label = "Type of entry"
        self.fields["academic_year"].queryset = AcademicYear.objects.order_by(
            "-start_date"
        )

    def clean_school_level(self):
        return self.cleaned_data.get("school_level") or self.default_school_level

    def clean_entry_type(self):
        return (
            self.cleaned_data.get("entry_type") or AdmissionApplication.EntryType.NEW
        )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("entry_type") != AdmissionApplication.EntryType.TRANSFER:
            # The page hides these for a new student; drop anything left in them.
            cleaned_data["previous_school"] = ""
            cleaned_data["previous_class"] = ""
        return cleaned_data

    def clean_guardian_phone_number(self):
        from core.services.sms import normalize_phone_number

        phone_number = normalize_phone_number(
            self.cleaned_data["guardian_phone_number"]
        )
        if not phone_number:
            raise ValidationError("Enter a valid phone number.")
        return phone_number


class StudentContactForm(forms.Form):
    """One person the school may call about a child, or hand the child to."""

    full_name = forms.CharField(max_length=150, label="Full name")
    phone_number = forms.CharField(
        max_length=17,
        label="Phone number",
        widget=forms.TextInput(attrs={"type": "tel"}),
    )
    relationship = forms.ChoiceField(
        choices=[("", "Choose"), *StudentContact.Relationship.choices],
        label="Relationship to the child",
    )
    can_collect = forms.ChoiceField(
        choices=StudentContact.Collection.choices,
        label="May collect the child",
    )
    emergency_order = forms.TypedChoiceField(
        coerce=int,
        empty_value=None,
        required=False,
        label="Who to call in an emergency",
    )

    def __init__(self, *args, call_positions=1, edits_person=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not edits_person:
            # The main and second guardian's names are changed on Edit Student.
            del self.fields["full_name"], self.fields["phone_number"]
        self.fields["emergency_order"].choices = [
            ("", "Not set"),
            *(
                (number, f"Call {ordinal(number)}")
                for number in range(1, call_positions + 1)
            ),
        ]
        for field in self.fields.values():
            field.widget.attrs["class"] = "student-form-control"

    def clean_phone_number(self):
        phone = self.cleaned_data["phone_number"].strip()
        Guardian.phone_regex(phone)
        return phone


class BlockContactForm(forms.Form):
    """Why a person must not contact or collect a child."""

    full_name = forms.CharField(max_length=150, label="Full name")
    phone_number = forms.CharField(
        max_length=17,
        label="Phone number",
        widget=forms.TextInput(attrs={"type": "tel"}),
    )
    replacement = forms.TypedChoiceField(
        coerce=UUID,
        label="New main guardian",
        help_text="School messages about this child will go to this person.",
    )
    reason = forms.CharField(
        max_length=1000,
        label="Reason",
        help_text="Only administrators can read this.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, replacements=None, is_new_person=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not is_new_person:
            del self.fields["full_name"], self.fields["phone_number"]
        if replacements is None:
            del self.fields["replacement"]
        else:
            self.fields["replacement"].choices = [("", "Choose"), *replacements]
        for field in self.fields.values():
            field.widget.attrs["class"] = "student-form-control"

    def clean_phone_number(self):
        phone = self.cleaned_data["phone_number"].strip()
        Guardian.phone_regex(phone)
        return phone


class StudentStatusRequestForm(forms.ModelForm):
    """Ask for a student to be transferred, withdrawn or re-admitted."""

    class Meta:
        model = StudentStatusRequest
        fields = (
            "kind",
            "reason",
            "effective_on",
            "destination_school",
            "details",
        )
        labels = {
            "kind": "Type of request",
            "effective_on": "Last day at this school",
            "destination_school": "New school",
            "details": "Notes",
        }
        help_texts = {
            "effective_on": "",
            "destination_school": "Needed for a transfer.",
            "details": "Optional. Do not include medical details.",
        }
        widgets = {
            "kind": forms.Select(attrs={"class": "student-form-control"}),
            "reason": forms.Select(attrs={"class": "student-form-control"}),
            "effective_on": forms.DateInput(
                attrs={"type": "date", "class": "student-form-control"}
            ),
            "destination_school": forms.TextInput(
                attrs={"class": "student-form-control"}
            ),
            "details": forms.Textarea(
                attrs={"class": "student-form-control min-h-16", "rows": 3}
            ),
        }

    def __init__(self, *args, kinds, **kwargs):
        super().__init__(*args, **kwargs)
        kind_choices = StudentStatusRequest.Kind
        reason_choices = StudentStatusRequest.Reason
        self.fields["kind"].choices = [
            choice for choice in kind_choices.choices if choice[0] in kinds
        ]
        if kind_choices.READMISSION in kinds:
            reasons = (reason_choices.RETURNING, reason_choices.OTHER)
            self.initial.setdefault("kind", kind_choices.READMISSION)
            self.initial.setdefault("reason", reason_choices.RETURNING)
            self.fields["effective_on"].label = "First day back"
            del self.fields["destination_school"]
        else:
            reasons = [
                value
                for value in reason_choices.values
                if value != reason_choices.RETURNING
            ]
        self.fields["reason"].choices = [
            ("", "Choose a reason"),
            *(choice for choice in reason_choices.choices if choice[0] in reasons),
        ]
        if not SchoolConfiguration.get_solo().has_secondary_levels:
            self.fields["reason"].choices = [
                (value, "Change of school")
                if value == reason_choices.SCHOOL_CHANGE
                else (value, label)
                for value, label in self.fields["reason"].choices
            ]

    def clean(self):
        cleaned_data = super().clean()
        if (
            cleaned_data.get("kind") == StudentStatusRequest.Kind.TRANSFER_OUT
            and not (cleaned_data.get("destination_school") or "").strip()
        ):
            self.add_error(
                "destination_school", "Enter the school the student is moving to."
            )
        return cleaned_data


class ReadmissionPlacementForm(forms.Form):
    """Class and housing for a student who is coming back."""

    class_group = forms.ModelChoiceField(
        queryset=ClassGroup.objects.none(),
        label="Class",
        empty_label="Choose a class",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    residency = forms.ChoiceField(
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    dormitory = forms.ModelChoiceField(
        queryset=Dormitory.objects.none(),
        required=False,
        empty_label="Choose a dormitory",
        help_text="Needed for a boarder. The house follows the dormitory.",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    room = forms.ModelChoiceField(
        queryset=DormitoryRoom.objects.none(),
        required=False,
        empty_label="Choose later",
        help_text="Only rooms with a free bed are listed.",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    bed_number = forms.IntegerField(
        required=False,
        min_value=1,
        label="Bed number",
        widget=forms.NumberInput(attrs={"class": "student-form-control", "min": 1}),
    )
    note = forms.CharField(
        required=False,
        max_length=1000,
        label="Note",
        widget=forms.Textarea(attrs={"class": "student-form-control min-h-16", "rows": 2}),
    )

    def __init__(self, *args, student, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["class_group"].queryset = ClassGroup.objects.select_related(
            "programme"
        ).order_by("name")
        residency = Student.ResidencyStatus
        day_only = SchoolConfiguration.get_solo().is_day_only
        self.fields["residency"].choices = (
            [(residency.DAY.value, residency.DAY.label)]
            if day_only
            else residency.choices
        )
        self.initial.setdefault(
            "residency", residency.DAY if day_only else student.residency
        )
        gender = DORMITORY_GENDER_BY_STUDENT_GENDER.get(student.gender)
        dormitories = Dormitory.objects.select_related("house").filter(gender=gender)
        self.fields["dormitory"].queryset = dormitories.order_by(
            "house__display_order", "house__name", "name"
        )
        self.fields["dormitory"].label_from_instance = lambda dormitory: (
            f"{dormitory.house.name} / {dormitory.name}"
        )
        self.fields["room"].queryset = available_dormitory_rooms().filter(
            dormitory__gender=gender
        )
        self.fields["room"].label_from_instance = lambda room: (
            f"{room.dormitory.house.name} / {room.dormitory.name} / {room.name}"
        )
        if not SchoolConfiguration.get_solo().has_secondary_levels:
            self.fields["residency"].required = False
            self.fields["residency"].widget = forms.HiddenInput()
            for name in ("dormitory", "room", "bed_number"):
                del self.fields[name]

    def clean(self):
        cleaned_data = super().clean()
        if "dormitory" not in self.fields:
            cleaned_data["residency"] = Student.ResidencyStatus.DAY
        if cleaned_data.get("residency") != Student.ResidencyStatus.BOARDING:
            for name in ("dormitory", "room", "bed_number"):
                cleaned_data[name] = None
            return cleaned_data
        room = cleaned_data.get("room")
        if room and not cleaned_data.get("dormitory"):
            cleaned_data["dormitory"] = room.dormitory
        if not cleaned_data.get("dormitory") and "dormitory" not in self.errors:
            self.add_error("dormitory", "Choose a dormitory for a boarder.")
        return cleaned_data


class AdmissionDecisionForm(forms.Form):
    decision = forms.ChoiceField(
        choices=(
            (AdmissionApplication.Status.ACCEPTED, "Accept"),
            (AdmissionApplication.Status.DECLINED, "Decline"),
        ),
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    decision_reason = forms.CharField(
        max_length=1000,
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "class": "student-form-control",
                "autocomplete": "off",
            }
        ),
    )


class AdmissionDocumentRequirementForm(forms.ModelForm):
    sort_order = forms.IntegerField(
        min_value=1,
        initial=1,
        help_text="Use a positive number to set this item's checklist order.",
        widget=forms.NumberInput(
            attrs={"class": "student-form-control", "min": 1}
        ),
    )

    class Meta:
        model = AdmissionDocumentRequirement
        fields = ("name", "description", "is_required", "is_active", "sort_order")
        widgets = {
            "name": forms.TextInput(attrs={"class": "student-form-control"}),
            "description": forms.Textarea(
                attrs={
                    "class": "student-form-control",
                    "rows": 2,
                }
            ),
        }

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class StudentRegistrationForm(BirthDateMixin, CampusFieldMixin, forms.ModelForm):
    # A school with only basic levels never sees these (D24).
    SECONDARY_ONLY_FIELDS = (
        "programme",
        "residency",
        "house",
        "dormitory",
        "room",
        "bed_number",
    )

    existing_guardian_id = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )
    existing_secondary_guardian_id = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )
    # The number this page filled in, so that a number staff typed themselves is
    # never swapped for another one.
    suggested_admission_no = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )
    bed_number = forms.TypedChoiceField(
        choices=(),
        coerce=int,
        empty_value=None,
        required=False,
        label="Bed",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    guardian_name = forms.CharField(
        max_length=150,
        required=False,
        label="Primary parent / guardian name",
        widget=forms.TextInput(attrs={"class": "student-form-control"}),
    )
    guardian_phone = forms.CharField(
        max_length=17,
        required=False,
        label="Primary parent / guardian phone",
        widget=forms.TextInput(attrs={"class": "student-form-control"}),
    )
    guardian_alt_phone = forms.CharField(
        max_length=17,
        required=False,
        label="Alternative phone",
        widget=forms.TextInput(attrs={"class": "student-form-control"}),
    )
    guardian_whatsapp_opt_in = forms.BooleanField(
        required=False,
        label="WhatsApp consent",
        help_text="The parent or guardian agreed to receive school WhatsApp notifications at this primary number.",
        widget=forms.CheckboxInput(
            attrs={"class": "h-4 w-4 rounded border-slate-300 text-emerald-600"}
        ),
    )
    secondary_guardian_name = forms.CharField(
        max_length=150,
        required=False,
        label="Second parent / guardian name",
        widget=forms.TextInput(attrs={"class": "student-form-control"}),
    )
    secondary_guardian_phone = forms.CharField(
        max_length=17,
        required=False,
        label="Second parent / guardian phone",
        widget=forms.TextInput(attrs={"class": "student-form-control"}),
    )
    secondary_guardian_whatsapp_opt_in = forms.BooleanField(
        required=False,
        label="WhatsApp consent",
        help_text="The second parent or guardian agreed to receive school WhatsApp notifications at this number.",
        widget=forms.CheckboxInput(
            attrs={"class": "h-4 w-4 rounded border-slate-300 text-emerald-600"}
        ),
    )

    class Meta:
        model = Student
        fields = (
            "admission_no",
            "index_number",
            "full_name",
            "gender",
            "date_of_birth",
            "campus",
            "programme",
            "class_group",
            "residency",
            "house",
            "dormitory",
            "room",
            "bed_number",
            "photo",
        )
        widgets = {
            "admission_no": forms.TextInput(attrs={"class": "student-form-control"}),
            "index_number": forms.TextInput(attrs={"class": "student-form-control"}),
            "full_name": forms.TextInput(attrs={"class": "student-form-control"}),
            "gender": forms.Select(attrs={"class": "student-form-control"}),
            "date_of_birth": forms.DateInput(
                attrs={"type": "date", "class": "student-form-control"}
            ),
            "campus": forms.Select(attrs={"class": "student-form-control"}),
            "programme": forms.Select(attrs={"class": "student-form-control"}),
            "class_group": forms.Select(attrs={"class": "student-form-control"}),
            "residency": forms.Select(attrs={"class": "student-form-control"}),
            "house": forms.Select(attrs={"class": "student-form-control"}),
            "dormitory": forms.Select(attrs={"class": "student-form-control"}),
            "room": forms.Select(attrs={"class": "student-form-control"}),
            "photo": PrivateStudentPhotoInput(
                attrs={
                    "accept": "image/jpeg,image/png",
                    "class": "student-form-control",
                }
            ),
        }

    def __init__(self, *args, actor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        configuration = SchoolConfiguration.get_solo()
        self._setup_campus_field()
        self._setup_admission_number(configuration)
        if self.instance._state.adding and configuration.is_day_only:
            self.initial.setdefault("residency", Student.ResidencyStatus.DAY)
        self.fields["programme"].queryset = Programme.objects.order_by("name")
        selected_programme = (
            self.data.get("programme")
            if self.is_bound
            else self.initial.get("programme")
            or getattr(self.instance, "programme_id", None)
        )
        selected_programme = _uuid_or_none(selected_programme)
        # A brand-new, unbound form renders outside the browser's JavaScript
        # flow too. Offer everything in that case; the bound form always applies
        # the parent filters below, so server-side validation is unchanged.
        # BaseModel assigns a UUID at construction, so ``_state.adding`` is the
        # reliable way to tell a new record from one loaded from the database.
        is_new_create_form = self.instance._state.adding and not self.is_bound
        if selected_programme:
            # Mirror Student.clean(): a class is valid when it belongs to the
            # selected programme or carries no programme (ClassGroup.programme
            # is nullable and set to NULL when a programme is deleted). The
            # instance's current class is always kept so editing a student can
            # never silently clear it.
            class_group_filter = Q(programme__isnull=True) | Q(
                programme_id=selected_programme
            )
            if self.instance and self.instance.pk and self.instance.class_group_id:
                class_group_filter |= Q(pk=self.instance.class_group_id)
            self.fields["class_group"].queryset = ClassGroup.objects.filter(
                class_group_filter
            ).order_by("name")
        elif configuration.has_basic_levels:
            # Basic-level classes carry no programme, so they can be chosen
            # without picking one first.
            self.fields["class_group"].queryset = ClassGroup.objects.filter(
                programme__isnull=True
            ).order_by("name")
        else:
            self.fields["class_group"].queryset = ClassGroup.objects.none()
            if self.instance._state.adding:
                self.fields["class_group"].disabled = True

        selected_class_group = (
            self.data.get("class_group")
            if self.is_bound
            else self.initial.get("class_group")
            or getattr(self.instance, "class_group_id", None)
        )
        selected_class_group = _uuid_or_none(selected_class_group)
        selected_group = (
            ClassGroup.objects.filter(pk=selected_class_group).first()
            if selected_class_group
            else None
        )
        is_basic_class = bool(
            selected_group and selected_group.school_level in BASIC_SCHOOL_LEVELS
        )
        self.has_basic_levels = configuration.has_basic_levels
        # clean() decides once the class is known (D43).
        self.fields["index_number"].required = not self.has_basic_levels
        self.fields["index_number"].help_text = (
            "Leave empty for a KG, Primary or JHS pupil who has none."
            if self.has_basic_levels
            else ""
        )
        self.fields["programme"].required = not is_basic_class
        if self.has_basic_levels:
            self.fields["programme"].error_messages["required"] = (
                "Choose a programme, or a basic-level class group."
            )
            # The browser cannot tell which case applies, so only the server
            # enforces it.
            self.fields["programme"].widget.use_required_attribute = (
                lambda _initial: False
            )

        self.fields["house"].queryset = House.objects.order_by("display_order", "name")
        selected_dormitory = (
            self.data.get("dormitory")
            if self.is_bound
            else self.initial.get("dormitory")
            or getattr(self.instance, "dormitory_id", None)
        )
        selected_house = (
            self.data.get("house")
            if self.is_bound
            else self.initial.get("house") or getattr(self.instance, "house_id", None)
        )
        selected_gender = (
            self.data.get("gender")
            if self.is_bound
            else self.initial.get("gender") or getattr(self.instance, "gender", None)
        )
        selected_dormitory = _uuid_or_none(selected_dormitory)
        selected_house = _uuid_or_none(selected_house)
        dormitory_queryset = Dormitory.objects.select_related("house")
        if selected_house:
            dormitory_queryset = dormitory_queryset.filter(house_id=selected_house)
            dormitory_gender = DORMITORY_GENDER_BY_STUDENT_GENDER.get(selected_gender)
            if dormitory_gender:
                gender_filter = Q(gender=dormitory_gender)
                if (
                    not self.instance._state.adding
                    and self.instance.dormitory_id
                    and (not selected_house or self.instance.house_id == selected_house)
                ):
                    gender_filter |= Q(pk=self.instance.dormitory_id)
                dormitory_queryset = dormitory_queryset.filter(gender_filter)
        else:
            dormitory_queryset = dormitory_queryset.none()
            if self.instance._state.adding:
                self.fields["dormitory"].disabled = True

        self.fields["dormitory"].queryset = dormitory_queryset.order_by(
            "house__display_order", "house__name", "name"
        )
        if selected_dormitory:
            room_queryset = available_dormitory_rooms(
                selected_dormitory,
                include_room_id=(
                    self.instance.room_id
                    if self.instance and self.instance.pk
                    else None
                ),
            )
        else:
            room_queryset = DormitoryRoom.objects.none()
            if self.instance._state.adding:
                self.fields["room"].disabled = True
        self.fields["room"].queryset = room_queryset

        selected_room_id = (
            self.data.get("room")
            if self.is_bound
            else self.initial.get("room") or getattr(self.instance, "room_id", None)
        )
        selected_room_id = _uuid_or_none(selected_room_id)
        selected_room = (
            room_queryset.filter(pk=selected_room_id).first()
            if selected_room_id
            else None
        )
        bed_choices = [("", "Select a bed")]
        if selected_room is not None:
            other_boarders_qs = Student.objects.filter(
                room=selected_room,
                residency=Student.ResidencyStatus.BOARDING,
            ).exclude(status__in=Student.INACTIVE_STATUSES)
            if self.instance.pk:
                other_boarders_qs = other_boarders_qs.exclude(pk=self.instance.pk)
            boarder_bed_numbers = list(
                other_boarders_qs.values_list("bed_number", flat=True)
            )
            occupied_beds = {num for num in boarder_bed_numbers if num is not None}
            places_available = max(
                selected_room.capacity - len(boarder_bed_numbers), 0
            )
            free_beds = [
                number
                for number in range(1, selected_room.capacity + 1)
                if number not in occupied_beds
            ][:places_available]
            if (
                self.instance.pk
                and self.instance.bed_number
                and self.instance.bed_number not in free_beds
                and self.instance.room_id == selected_room.pk
            ):
                free_beds.append(self.instance.bed_number)
                free_beds.sort()
            bed_choices.extend(
                (
                    number,
                    format_bed_label(
                        number, selected_room.capacity, include_slot=True
                    ),
                )
                for number in free_beds
            )
        else:
            if self.instance._state.adding:
                self.fields["bed_number"].disabled = True
        self.fields["bed_number"].choices = bed_choices
        if self.instance and self.instance.pk and self.instance.bed_number:
            self.initial.setdefault("bed_number", self.instance.bed_number)
        self.uses_secondary_fields = configuration.has_secondary_levels
        if not self.uses_secondary_fields and self.instance._state.adding:
            self.instance.residency = Student.ResidencyStatus.DAY

        # Academic Heads can reassign existing students only when academic_features
        # is enabled on the tenant; other editors retain locked-class behavior.
        if not self.instance._state.adding:
            actor_profile = get_user_profile(self.actor) if self.actor else None
            self.fields["class_group"].disabled = not bool(
                actor_profile
                and feature_enabled("academic_features")
                and actor_profile.has_role(StaffRole.ACADEMIC_HEAD)
            )
        self.fields["class_group"].required = False
        self.fields["house"].required = False
        self.fields["dormitory"].required = False
        self.fields["room"].required = False
        self.fields["bed_number"].required = False
        if not self.uses_secondary_fields:
            for name in self.SECONDARY_ONLY_FIELDS:
                del self.fields[name]
            if self.instance._state.adding:
                self.fields["class_group"].required = True
                self.fields["class_group"].error_messages["required"] = (
                    "Choose a class."
                )

        if self.instance and self.instance.pk and self.instance.guardian_id:
            guardian = self.instance.guardian
            self.initial.update(
                {
                    "guardian_name": guardian.full_name,
                    "guardian_phone": guardian.phone_number,
                    "guardian_alt_phone": guardian.alt_phone_number or "",
                    "guardian_whatsapp_opt_in": guardian.whatsapp_opt_in,
                }
            )
        if self.instance and self.instance.pk and self.instance.secondary_guardian_id:
            secondary_guardian = self.instance.secondary_guardian
            self.initial.update(
                {
                    "secondary_guardian_name": secondary_guardian.full_name,
                    "secondary_guardian_phone": secondary_guardian.phone_number,
                    "secondary_guardian_whatsapp_opt_in": (
                        secondary_guardian.whatsapp_opt_in
                    ),
                }
            )

    def _setup_admission_number(self, configuration):
        """Fill in the next number for a new student, if the school wants that."""
        self.used_suggested_number = False
        if not (self.instance._state.adding and configuration.admission_number_auto):
            return
        number = "" if self.is_bound else next_admission_number(configuration)
        if self.is_bound or number:
            self.fields["admission_no"].help_text = (
                "Filled in for you. Change it only if the student already has a number."
            )
        if number:
            self.initial.setdefault("admission_no", number)
            self.initial.setdefault("suggested_admission_no", number)

    def _replace_used_suggestion(self, cleaned_data):
        """Move to the next number when the one filled in has since been used."""
        number = (cleaned_data.get("admission_no") or "").strip()
        suggested = (cleaned_data.get("suggested_admission_no") or "").strip()
        self.used_suggested_number = bool(
            number
            and number == suggested
            and self.instance._state.adding
            and SchoolConfiguration.get_solo().admission_number_auto
        )
        if self.used_suggested_number and is_admission_number_taken(number):
            cleaned_data["admission_no"] = next_admission_number() or number

    def _update_errors(self, errors):
        """Show a model error about a field this school does not see at the top."""
        if hasattr(errors, "error_dict"):
            moved = {}
            for name, messages in errors.error_dict.items():
                shown = name if name in self.fields else NON_FIELD_ERRORS
                moved.setdefault(shown, []).extend(messages)
            errors = ValidationError(moved)
        super()._update_errors(errors)

    def clean(self):
        cleaned_data = super().clean()
        from core.services.calendar_guard import get_active_academic_term

        try:
            get_active_academic_term()
        except ValidationError as error:
            self.add_error(
                None,
                "Set up an active academic year and term before creating or "
                f"updating student records. {error.messages[0]}",
            )

        residency = cleaned_data.get("residency")
        dormitory = cleaned_data.get("dormitory")
        room = cleaned_data.get("room")
        bed_number = cleaned_data.get("bed_number")
        if residency == Student.ResidencyStatus.DAY:
            cleaned_data["bed_number"] = None
            student_obj = getattr(self, "instance", None)
            if student_obj:
                student_obj.bed_number = None
        elif residency == Student.ResidencyStatus.BOARDING and room:
            if bed_number:
                other_boarders = Student.objects.filter(
                    room=room,
                    residency=Student.ResidencyStatus.BOARDING,
                    bed_number=bed_number,
                ).exclude(status=Student.EnrollmentStatus.COMPLETED)
                if self.instance.pk:
                    other_boarders = other_boarders.exclude(pk=self.instance.pk)
                if other_boarders.exists():
                    self.add_error(
                        "bed_number",
                        "This bed slot is already assigned to another student in this room.",
                    )
        if (
            residency == Student.ResidencyStatus.BOARDING
            and dormitory
            and DormitoryRoom.objects.filter(dormitory=dormitory).exists()
            and not room
        ):
            self.add_error(
                "room",
                "Assign this boarding student to a room in the selected dormitory.",
            )
        if (
            not cleaned_data.get("index_number")
            and "index_number" not in self.errors
            and needs_index_number(cleaned_data.get("class_group"))
        ):
            self.add_error("index_number", INDEX_NUMBER_NEEDED)
        self._replace_used_suggestion(cleaned_data)
        for field_name in ("admission_no", "index_number"):
            value = (cleaned_data.get(field_name) or "").strip()
            matches = Student.objects.filter(**{f"{field_name}__iexact": value})
            if self.instance.pk:
                matches = matches.exclude(pk=self.instance.pk)
            if value and matches.exists():
                self.add_error(
                    field_name,
                    "This identifier is already assigned to another student.",
                )
        guardian_name = (cleaned_data.get("guardian_name") or "").strip()
        guardian_phone = (cleaned_data.get("guardian_phone") or "").strip()
        guardian_alt_phone = (cleaned_data.get("guardian_alt_phone") or "").strip()
        secondary_guardian_name = (
            cleaned_data.get("secondary_guardian_name") or ""
        ).strip()
        secondary_guardian_phone = (
            cleaned_data.get("secondary_guardian_phone") or ""
        ).strip()

        if guardian_name and not guardian_phone:
            self.add_error(
                "guardian_phone", "Enter a contact number for this guardian."
            )
        if guardian_phone and not guardian_name:
            self.add_error("guardian_name", "Enter the guardian's name.")
        if guardian_alt_phone and not guardian_phone:
            self.add_error(
                "guardian_phone", "Enter the primary contact before an alternative."
            )
        if guardian_alt_phone:
            try:
                Guardian.phone_regex(guardian_alt_phone)
            except ValidationError as error:
                self.add_error("guardian_alt_phone", error)
        if secondary_guardian_name and not secondary_guardian_phone:
            self.add_error(
                "secondary_guardian_phone",
                "Enter a contact number for the second parent or guardian.",
            )
        if secondary_guardian_phone and not secondary_guardian_name:
            self.add_error(
                "secondary_guardian_name",
                "Enter the second parent's or guardian's name.",
            )
        if secondary_guardian_phone and not guardian_phone:
            self.add_error(
                "guardian_phone",
                "Enter the primary parent's phone before adding a second parent.",
            )
        existing_guardian_id = (cleaned_data.get("existing_guardian_id") or "").strip()
        existing_secondary_guardian_id = (
            cleaned_data.get("existing_secondary_guardian_id") or ""
        ).strip()
        validated_existing_guardian = None
        validated_existing_secondary_guardian = None

        if existing_guardian_id:
            try:
                validated_existing_guardian = Guardian.objects.filter(
                    pk=UUID(existing_guardian_id)
                ).first()
            except (ValueError, TypeError):
                validated_existing_guardian = None

        if existing_secondary_guardian_id:
            try:
                validated_existing_secondary_guardian = Guardian.objects.filter(
                    pk=UUID(existing_secondary_guardian_id)
                ).first()
            except (ValueError, TypeError):
                validated_existing_secondary_guardian = None

        for field_name, phone_number, full_name, current_guardian_id, selected_guardian in (
            (
                "guardian_phone",
                guardian_phone,
                guardian_name,
                self.instance.guardian_id if self.instance.pk else None,
                validated_existing_guardian,
            ),
            (
                "secondary_guardian_phone",
                secondary_guardian_phone,
                secondary_guardian_name,
                (
                    self.instance.secondary_guardian_id
                    if self.instance.pk
                    else None
                ),
                validated_existing_secondary_guardian,
            ),
        ):
            if not phone_number:
                continue
            try:
                Guardian.phone_regex(phone_number)
            except ValidationError as error:
                self.add_error(field_name, error)
                continue

            # If the user explicitly selected/confirmed an existing guardian:
            if selected_guardian is not None:
                continue

            normalized = normalize_phone_number(phone_number)
            phone_candidates = [phone_number]
            if normalized and normalized != phone_number:
                phone_candidates.append(normalized)
            if phone_number.startswith("+233") and len(phone_number) == 13:
                phone_candidates.append("0" + phone_number[4:])
            elif phone_number.startswith("0") and len(phone_number) == 10:
                phone_candidates.append("+233" + phone_number[1:])

            matching_guardians = Guardian.objects.filter(
                Q(phone_number__in=phone_candidates) | Q(alt_phone_number__in=phone_candidates)
            ).exclude(pk=current_guardian_id)

            if matching_guardians.exists() and not matching_guardians.filter(
                full_name__iexact=full_name
            ).exists():
                self.add_error(
                    field_name,
                    "This phone number is already linked to a different guardian.",
                )

        # Check collision: primary and secondary guardian cannot be the same guardian
        if validated_existing_guardian and validated_existing_secondary_guardian:
            if validated_existing_guardian.pk == validated_existing_secondary_guardian.pk:
                self.add_error(
                    "secondary_guardian_phone",
                    "The primary and second guardian cannot be the exact same person.",
                )
        elif (
            guardian_phone
            and secondary_guardian_phone
            and normalize_phone_number(guardian_phone) == normalize_phone_number(secondary_guardian_phone)
        ):
            self.add_error(
                "secondary_guardian_phone",
                "The primary and second guardian cannot have the same phone number.",
            )

        self._refuse_blocked_guardians(
            (
                "guardian_phone",
                guardian_name,
                (guardian_phone, guardian_alt_phone),
                validated_existing_guardian,
                self.instance.guardian if self.instance.guardian_id else None,
            ),
            (
                "secondary_guardian_phone",
                secondary_guardian_name,
                (secondary_guardian_phone,),
                validated_existing_secondary_guardian,
                (
                    self.instance.secondary_guardian
                    if self.instance.secondary_guardian_id
                    else None
                ),
            ),
        )
        cleaned_data["_validated_existing_guardian"] = validated_existing_guardian
        cleaned_data["_validated_existing_secondary_guardian"] = validated_existing_secondary_guardian
        return cleaned_data

    def _refuse_blocked_guardians(self, *guardians):
        """Refuse anyone who must not be contacted about this child."""
        from core.services.student_contacts import (
            BLOCKED_GUARDIAN_MESSAGE,
            blocked_match,
            refuse_blocked_numbers,
        )

        for field_name, name, phones, selected, current in guardians:
            if selected is not None:
                name = selected.full_name
                phones += (selected.phone_number, selected.alt_phone_number)
            if not any(phones):
                continue
            if not self.instance._state.adding and blocked_match(
                self.instance.pk,
                guardian_id=selected.pk if selected else None,
                name=name,
                phones=phones,
            ):
                self.add_error(field_name, BLOCKED_GUARDIAN_MESSAGE)
                continue
            person = selected or current
            if person is None:
                continue
            try:
                refuse_blocked_numbers(person, phones)
            except ValidationError as error:
                self.add_error(field_name, error)

    def save(self, commit=True):
        previous_guardians = (
            (None, None)
            if self.instance._state.adding
            else (self.instance.guardian, self.instance.secondary_guardian)
        )
        student = super().save(commit=False)
        bed_number = self.cleaned_data.get("bed_number")
        if self.cleaned_data.get("residency") == Student.ResidencyStatus.DAY:
            student.bed_number = None
        else:
            student.bed_number = bed_number
        if not commit:
            return student

        from core.services.student_contacts import keep_contacts_with_guardians

        guardian_name = self.cleaned_data.get("guardian_name", "").strip()
        guardian_phone = self.cleaned_data.get("guardian_phone", "").strip()
        guardian_alt_phone = self.cleaned_data.get("guardian_alt_phone", "").strip()
        secondary_guardian_name = self.cleaned_data.get(
            "secondary_guardian_name", ""
        ).strip()
        secondary_guardian_phone = self.cleaned_data.get(
            "secondary_guardian_phone", ""
        ).strip()
        guardian_whatsapp_opt_in = self.cleaned_data.get(
            "guardian_whatsapp_opt_in", False
        )
        secondary_guardian_whatsapp_opt_in = self.cleaned_data.get(
            "secondary_guardian_whatsapp_opt_in", False
        )
        if self.instance.pk and self.instance.guardian_id:
            if normalize_phone_number(self.instance.guardian.phone_number) != normalize_phone_number(
                guardian_phone
            ):
                guardian_whatsapp_opt_in = False
        if self.instance.pk and self.instance.secondary_guardian_id:
            if normalize_phone_number(
                self.instance.secondary_guardian.phone_number
            ) != normalize_phone_number(secondary_guardian_phone):
                secondary_guardian_whatsapp_opt_in = False
        validated_existing_guardian = self.cleaned_data.get("_validated_existing_guardian")
        validated_existing_secondary_guardian = self.cleaned_data.get(
            "_validated_existing_secondary_guardian"
        )

        def update_guardian_consent(guardian, opted_in):
            if guardian.whatsapp_opt_in == opted_in:
                return
            guardian.whatsapp_opt_in = opted_in
            guardian.whatsapp_consent_updated_at = timezone.now()
            guardian.whatsapp_consent_updated_by = self.actor
            guardian.save(
                update_fields=[
                    "whatsapp_opt_in",
                    "whatsapp_consent_updated_at",
                    "whatsapp_consent_updated_by",
                    "updated_at",
                ]
            )

        def find_or_create_guardian(
            name,
            phone,
            *,
            alt_phone=None,
            existing=None,
            whatsapp_opt_in=False,
        ):
            if existing is not None:
                if alt_phone is not None and existing.alt_phone_number != alt_phone:
                    existing.alt_phone_number = alt_phone
                    existing.save(update_fields=["alt_phone_number", "updated_at"])
                if normalize_phone_number(existing.phone_number) == normalize_phone_number(phone):
                    update_guardian_consent(existing, whatsapp_opt_in)
                return existing

            normalized = normalize_phone_number(phone)
            phone_candidates = [phone]
            if normalized and normalized != phone:
                phone_candidates.append(normalized)
            if phone.startswith("+233") and len(phone) == 13:
                phone_candidates.append("0" + phone[4:])
            elif phone.startswith("0") and len(phone) == 10:
                phone_candidates.append("+233" + phone[1:])

            guardian = Guardian.objects.filter(
                Q(phone_number__in=phone_candidates) | Q(alt_phone_number__in=phone_candidates),
                full_name__iexact=name,
            ).first()
            if guardian is None:
                guardian = Guardian.objects.create(
                    full_name=name,
                    phone_number=phone,
                    alt_phone_number=alt_phone,
                )
                if whatsapp_opt_in:
                    update_guardian_consent(guardian, True)
                return guardian
            if alt_phone is not None and guardian.alt_phone_number != alt_phone:
                guardian.alt_phone_number = alt_phone
                guardian.save(update_fields=["alt_phone_number", "updated_at"])
            if normalize_phone_number(guardian.phone_number) == normalize_phone_number(phone):
                update_guardian_consent(guardian, whatsapp_opt_in)
            return guardian

        with transaction.atomic():
            if guardian_name and guardian_phone:
                student.guardian = find_or_create_guardian(
                    guardian_name,
                    guardian_phone,
                    alt_phone=guardian_alt_phone or None,
                    existing=validated_existing_guardian,
                    whatsapp_opt_in=guardian_whatsapp_opt_in,
                )
            else:
                student.guardian = None
            if secondary_guardian_name and secondary_guardian_phone:
                student.secondary_guardian = find_or_create_guardian(
                    secondary_guardian_name,
                    secondary_guardian_phone,
                    existing=validated_existing_secondary_guardian,
                    whatsapp_opt_in=secondary_guardian_whatsapp_opt_in,
                )
            else:
                student.secondary_guardian = None
            if self.used_suggested_number:
                student.admission_no = claim_admission_number(student.admission_no)
            student.save()
            self.save_m2m()
            if previous_guardians != (None, None):
                keep_contacts_with_guardians(
                    student, previous_guardians, actor=self.actor
                )
        return student


class HouseBoardingAssignmentForm(forms.ModelForm):
    bed_number = forms.TypedChoiceField(
        choices=(),
        coerce=int,
        empty_value=None,
        required=False,
        label="Bed",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )

    class Meta:
        model = Student
        fields = ("dormitory", "room", "bed_number")
        widgets = {
            "dormitory": forms.Select(attrs={"class": "student-form-control"}),
            "room": forms.Select(attrs={"class": "student-form-control"}),
        }

    def __init__(self, *args, house, **kwargs):
        super().__init__(*args, **kwargs)
        dormitories = Dormitory.objects.filter(
            house=house,
            gender=DORMITORY_GENDER_BY_STUDENT_GENDER.get(self.instance.gender),
        ).order_by("name")
        self.fields["dormitory"].queryset = dormitories

        raw_dorm = (
            self.data.get("dormitory")
            if self.is_bound
            else (self.initial.get("dormitory") or self.instance.dormitory_id)
        )
        selected_dormitory_id = _uuid_or_none(raw_dorm)
        selected_dormitory = dormitories.filter(pk=selected_dormitory_id).first()
        if selected_dormitory is None:
            rooms = DormitoryRoom.objects.none()
        else:
            rooms = available_dormitory_rooms(
                selected_dormitory.pk,
                include_room_id=self.instance.room_id,
            )
        self.fields["room"].queryset = rooms

        if self.is_bound:
            raw_room = self.data.get("room")
        else:
            initial_room = self.initial.get("room")
            dormitory_changed = (
                selected_dormitory is not None
                and self.instance.dormitory_id
                != selected_dormitory.pk
            )
            raw_room = (
                initial_room
                if initial_room
                else (None if dormitory_changed else self.instance.room_id)
            )
        selected_room_id = _uuid_or_none(raw_room)
        selected_room = rooms.filter(pk=selected_room_id).first()
        if not self.is_bound:
            self.initial["room"] = selected_room.pk if selected_room else None
            self.initial["bed_number"] = None
        bed_choices = [("", "Select a bed")]
        if selected_room is not None:
            other_boarders_qs = Student.objects.filter(
                room=selected_room,
                residency=Student.ResidencyStatus.BOARDING,
            ).exclude(status__in=Student.INACTIVE_STATUSES)
            if self.instance.pk:
                other_boarders_qs = other_boarders_qs.exclude(pk=self.instance.pk)
            boarder_bed_numbers = list(
                other_boarders_qs.values_list("bed_number", flat=True)
            )
            occupied_beds = {num for num in boarder_bed_numbers if num is not None}
            places_available = max(
                selected_room.capacity - len(boarder_bed_numbers), 0
            )
            free_beds = [
                number
                for number in range(1, selected_room.capacity + 1)
                if number not in occupied_beds
            ][:places_available]
            if free_beds:
                bed_choices.extend(
                    (
                        number,
                        format_bed_label(
                            number, selected_room.capacity, include_slot=True
                        ),
                    )
                    for number in free_beds
                )
                self.fields["bed_number"].required = True
                # Auto-select bed: keep current bed if already in this room and available,
                # otherwise default to the first free bed.
                current_bed = (
                    self.data.get("bed_number")
                    if self.is_bound
                    else (
                        self.initial.get("bed_number")
                        or (
                            self.instance.bed_number
                            if self.instance.room_id == selected_room.pk
                            else None
                        )
                    )
                )
                try:
                    current_bed_int = int(current_bed) if current_bed else None
                except (TypeError, ValueError):
                    current_bed_int = None

                if current_bed_int and current_bed_int in free_beds:
                    self.initial["bed_number"] = current_bed_int
                else:
                    self.initial["bed_number"] = free_beds[0]
            else:
                bed_choices = [("", "No beds available in this room")]
                self.fields["bed_number"].required = True
        self.fields["bed_number"].choices = bed_choices

    def clean(self):
        cleaned_data = super().clean()
        dormitory = cleaned_data.get("dormitory")
        room = cleaned_data.get("room")
        if (
            dormitory
            and dormitory.rooms.exists()
            and not room
        ):
            self.add_error("room", "Select a room in the assigned dormitory.")
        return cleaned_data


class BulkRoomAssignmentForm(forms.Form):
    """Form for assigning multiple selected boarders in a house to a room."""

    dormitory = forms.ModelChoiceField(
        queryset=Dormitory.objects.none(),
        label="Dormitory",
        empty_label="- Select a dormitory -",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )
    room = forms.ModelChoiceField(
        queryset=DormitoryRoom.objects.none(),
        label="Room",
        empty_label="- Select a room -",
        widget=forms.Select(attrs={"class": "student-form-control"}),
    )

    def __init__(self, *args, house, students=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.house = house
        self.students = list(students)
        student_ids = [s.pk for s in self.students]
        required_count = max(len(student_ids), 1)

        dormitories = Dormitory.objects.filter(house=house).order_by("name")
        genders = {s.gender for s in self.students if s.gender}
        if len(genders) == 1:
            only_gender = next(iter(genders))
            expected_block = DORMITORY_GENDER_BY_STUDENT_GENDER.get(only_gender)
            if expected_block:
                dormitories = dormitories.filter(gender=expected_block)
        elif len(genders) > 1:
            dormitories = Dormitory.objects.none()
        self.fields["dormitory"].queryset = dormitories

        raw_dorm = (
            self.data.get(self.add_prefix("dormitory"))
            if self.is_bound
            else self.initial.get("dormitory")
        )
        selected_dormitory_id = _uuid_or_none(raw_dorm)
        if selected_dormitory_id is None and dormitories.count() == 1 and not self.is_bound:
            selected_dormitory = dormitories.first()
            self.initial["dormitory"] = selected_dormitory.pk
        else:
            selected_dormitory = dormitories.filter(pk=selected_dormitory_id).first()

        if selected_dormitory is None:
            rooms = DormitoryRoom.objects.none()
        else:
            active_boarder_filter = Q(
                students__residency=Student.ResidencyStatus.BOARDING,
                students__status__in=(
                    Student.EnrollmentStatus.ENROLLED,
                    Student.EnrollmentStatus.APPROVED,
                    Student.EnrollmentStatus.IN_PROGRESS,
                ),
            )
            rooms = (
                DormitoryRoom.objects.select_related("dormitory")
                .filter(dormitory=selected_dormitory)
                .annotate(
                    other_occupied=Count(
                        "students",
                        filter=active_boarder_filter & ~Q(students__pk__in=student_ids),
                    ),
                    form3_occupied=Count(
                        "students",
                        filter=active_boarder_filter
                        & secondary_year_q(3, "students__class_group"),
                    ),
                    form2_occupied=Count(
                        "students",
                        filter=active_boarder_filter
                        & secondary_year_q(2, "students__class_group"),
                    ),
                    form1_occupied=Count(
                        "students",
                        filter=active_boarder_filter
                        & (
                            secondary_year_q(1, "students__class_group")
                            | Q(students__class_group__isnull=True)
                        ),
                    ),
                )
                .filter(capacity__gte=F("other_occupied") + required_count)
                .order_by("name")
            )
        self.fields["room"].queryset = rooms
        self.fields["room"].label_from_instance = (
            lambda obj: (
                f"{obj.name} "
                f"({max(obj.capacity - getattr(obj, 'other_occupied', 0), 0)} of {obj.capacity} free · "
                f"F3:{getattr(obj, 'form3_occupied', 0)} "
                f"F2:{getattr(obj, 'form2_occupied', 0)} "
                f"F1:{getattr(obj, 'form1_occupied', 0)})"
            )
        )



class StudentPromotionForm(forms.Form):
    academic_year = forms.ModelChoiceField(
        queryset=AcademicYear.objects.order_by("-start_date"),
        label="Academic year students are entering",
        widget=forms.Select(
            attrs={
                "class": "min-h-11 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-base text-slate-800",
            }
        ),
    )
    source_class = forms.ModelChoiceField(
        queryset=ClassGroup.objects.order_by("name"),
        label="Current class",
        widget=forms.Select(
            attrs={
                "class": "min-h-11 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-base text-slate-800",
            }
        ),
    )
    target_class = forms.ModelChoiceField(
        queryset=ClassGroup.objects.order_by("name"),
        label="Promote to class",
        widget=forms.Select(
            attrs={
                "class": "min-h-11 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-base text-slate-800",
            }
        ),
    )

    def clean(self):
        cleaned_data = super().clean()
        source = cleaned_data.get("source_class")
        target = cleaned_data.get("target_class")
        if source and target:
            from core.services.student_progression import (
                NOT_CONSECUTIVE_MESSAGE,
                is_next_class,
            )

            if not is_next_class(source, target):
                raise ValidationError(NOT_CONSECUTIVE_MESSAGE)
            if target.programme_id and Student.objects.filter(
                class_group=source,
                status=Student.EnrollmentStatus.ENROLLED,
            ).filter(
                Q(programme_id__isnull=True)
                | ~Q(programme_id=target.programme_id)
            ).exists():
                self.add_error(
                    "target_class",
                    "The target class programme must match every enrolled student in this cohort.",
                )
            if target.campus_id and Student.objects.filter(
                class_group=source,
                status=Student.EnrollmentStatus.ENROLLED,
                campus__isnull=False,
            ).exclude(campus_id=target.campus_id).exists():
                self.add_error(
                    "target_class",
                    "The target class belongs to a different campus from this cohort.",
                )
        academic_year = cleaned_data.get("academic_year")
        if academic_year and academic_year.end_date < timezone.localdate():
            self.add_error(
                "academic_year",
                "Choose an academic year that has not ended.",
            )
        elif academic_year and academic_year.students_phased_out_at is not None:
            self.add_error(
                "academic_year",
                "This academic year has already completed its student progression.",
            )
        return cleaned_data


class StudentRosterUploadForm(forms.Form):
    roster_file = forms.FileField(
        label="Student roster file",
        widget=forms.ClearableFileInput(
            attrs={
                "accept": ".csv,.xlsx",
                "class": "student-form-control",
            }
        ),
    )

    def clean_roster_file(self):
        roster_file = self.cleaned_data["roster_file"]
        extension = roster_file.name.rsplit(".", 1)[-1].lower()
        if extension not in {"csv", "xlsx"}:
            raise ValidationError("Upload a CSV or Excel .xlsx file.")
        if roster_file.size > 10 * 1024 * 1024:
            raise ValidationError("Roster files must be 10 MB or smaller.")
        return roster_file


# ---------------------------------------------------------------------------
# Full P1 operational workflows
# ---------------------------------------------------------------------------

_INPUT_CLASS = (
    "w-full rounded-lg border border-slate-300 dark:border-slate-700 dark:bg-slate-900/60 dark:text-white px-3 py-2 text-sm "
    "focus:outline-none focus:ring-2 focus:ring-brand-500"
)
_TEXTAREA_CLASS = _INPUT_CLASS


class ExeatRescheduleForm(forms.Form):
    expected_departure = forms.DateTimeField(
        label="New departure",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local", "class": _INPUT_CLASS}
        ),
    )
    expected_return = forms.DateTimeField(
        label="New return",
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local", "class": _INPUT_CLASS}
        ),
    )
    reason = forms.CharField(
        label="Reason for the schedule change",
        max_length=2000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Explain the change and who authorized it.",
            }
        ),
    )

    def __init__(self, *args, exeat=None, **kwargs):
        self.exeat = exeat
        super().__init__(*args, **kwargs)
        if exeat is not None and not self.is_bound:
            self.initial.setdefault(
                "expected_departure",
                timezone.localtime(exeat.expected_departure).strftime("%Y-%m-%dT%H:%M"),
            )
            self.initial.setdefault(
                "expected_return",
                timezone.localtime(exeat.expected_return).strftime("%Y-%m-%dT%H:%M"),
            )

    def clean(self):
        cleaned = super().clean()
        departure = cleaned.get("expected_departure")
        returned = cleaned.get("expected_return")
        if departure and returned:
            try:
                validate_exeat_schedule(
                    departure,
                    returned,
                    category=getattr(self.exeat, "category", None),
                    is_emergency_override=bool(
                        getattr(self.exeat, "is_emergency_override", False)
                    ),
                    allow_night_pending=bool(
                        getattr(self.exeat, "status", None) == Exeat.Status.PENDING
                        and (
                            getattr(self.exeat, "exeat_type", None)
                            == Exeat.ExeatType.EMERGENCY
                            or (
                                getattr(self.exeat, "category", None)
                                and getattr(
                                    self.exeat.category,
                                    "allows_restricted_override",
                                    False,
                                )
                            )
                        )
                    ),
                )
            except ValidationError as error:
                if hasattr(error, "message_dict"):
                    for field_name, messages in error.message_dict.items():
                        self.add_error(field_name, messages)
                else:
                    raise
            try:
                validate_exeat_not_in_past(departure, returned)
            except ValidationError as error:
                self.add_error(None, error)
        return cleaned


class EmergencyOverrideForm(forms.Form):
    reason = forms.CharField(
        label="Immediate reason and authority",
        min_length=10,
        max_length=2000,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": _TEXTAREA_CLASS,
                "placeholder": (
                    "State the emergency, who authorized the movement, and why "
                    "the normal approval path could not be completed."
                ),
            }
        ),
    )


class ExeatReviewDecisionForm(forms.Form):
    outcome = forms.ChoiceField(
        choices=ExeatReview.Outcome.choices,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    review_notes = forms.CharField(
        label="Review notes",
        required=True,
        max_length=4000,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Record the evidence reviewed and any follow-up action.",
            }
        ),
    )


class GateDutyAssignmentForm(forms.ModelForm):
    class Meta:
        model = GateDutyAssignment
        fields = ("user", "gate_name", "starts_at", "ends_at", "is_temporary", "reason")
        widgets = {
            "user": forms.Select(attrs={"class": _INPUT_CLASS}),
            "gate_name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "starts_at": forms.DateTimeInput(
                attrs={"type": "datetime-local", "class": _INPUT_CLASS}
            ),
            "ends_at": forms.DateTimeInput(
                attrs={"type": "datetime-local", "class": _INPUT_CLASS}
            ),
            "is_temporary": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
            "reason": forms.Textarea(attrs={"rows": 2, "class": _TEXTAREA_CLASS}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        User = get_user_model()
        self.fields["user"].queryset = User.objects.filter(
            is_active=True,
            is_staff=True,
            profile__role__in=(
                StaffRole.HEADMASTER,
                StaffRole.ADMIN,
                StaffRole.GATE_OFFICER,
            ),
        ).order_by("first_name", "last_name", "username")
        self.fields["user"].label = "Gate officer"
        self.fields["gate_name"].label = "Gate or entrance"
        self.fields["starts_at"].label = "Starts"
        self.fields["ends_at"].label = "Ends"
        self.fields["is_temporary"].label = "Temporary duty"
        self.fields["reason"].label = "Notes"


class LateReturnIncidentResolutionForm(forms.Form):
    status = forms.ChoiceField(
        choices=[
            (LateReturnIncident.Status.INVESTIGATING, "Investigating"),
            (LateReturnIncident.Status.RESOLVED, "Resolved"),
            (LateReturnIncident.Status.CLOSED, "Closed"),
        ],
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    resolution = forms.CharField(
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Record the investigation outcome and any action taken.",
            }
        )
    )

    def clean_resolution(self):
        value = (self.cleaned_data.get("resolution") or "").strip()
        if not value:
            raise ValidationError("Record the investigation outcome.")
        return value


class SickBayVisitForm(forms.ModelForm):
    class Meta:
        model = SickBayVisit
        fields = ("student", "notes")
        widgets = {
            "student": forms.Select(attrs={"class": _INPUT_CLASS}),
            "notes": forms.Textarea(
                attrs={
                    "rows": 2,
                    "class": _TEXTAREA_CLASS,
                    "placeholder": "Optional brief note; avoid unnecessary medical details.",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student"].queryset = (
            Student.objects.exclude(
                status__in=Student.INACTIVE_STATUSES
            ).order_by("full_name")
        )
        self.fields["notes"].required = False

    def clean_student(self):
        student = self.cleaned_data["student"]
        if SickBayVisit.objects.filter(
            student=student,
            checked_out_at__isnull=True,
        ).exists():
            raise ValidationError("This student already has an open sick-bay visit.")
        return student


class RollCallCorrectionRequestForm(forms.Form):
    requested_status = forms.ChoiceField(
        choices=RollCallEntry.Status.choices,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    requested_remarks = forms.CharField(
        label="Corrected remarks",
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
    )
    reason = forms.CharField(
        label="Reason for the correction",
        max_length=2000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Explain why the original mark was wrong.",
            }
        ),
    )
    evidence = forms.CharField(
        label="Supporting evidence",
        required=False,
        max_length=4000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "class": _TEXTAREA_CLASS,
                "placeholder": (
                    "Required for Present/Absent or conduct-linked changes. "
                    "Record what was checked, not sensitive medical detail."
                ),
            }
        ),
    )

    def __init__(self, *args, entry=None, **kwargs):
        self.entry = entry
        super().__init__(*args, **kwargs)
        if entry is not None:
            self.fields["requested_status"].choices = [
                choice
                for choice in RollCallEntry.Status.choices
                if choice[0] != entry.status
            ]


class DormitoryCapacityExceptionForm(forms.ModelForm):
    class Meta:
        model = DormitoryCapacityException
        fields = (
            "dormitory",
            "starts_at",
            "ends_at",
            "additional_capacity",
            "reason",
        )
        widgets = {
            "dormitory": forms.Select(attrs={"class": _INPUT_CLASS}),
            "starts_at": forms.DateTimeInput(
                attrs={"type": "datetime-local", "class": _INPUT_CLASS}
            ),
            "ends_at": forms.DateTimeInput(
                attrs={"type": "datetime-local", "class": _INPUT_CLASS}
            ),
            "additional_capacity": forms.NumberInput(
                attrs={"min": 1, "max": 100, "class": _INPUT_CLASS}
            ),
            "reason": forms.Textarea(attrs={"rows": 3, "class": _TEXTAREA_CLASS}),
        }
        labels = {
            "dormitory": "Dormitory",
            "starts_at": "Start date and time",
            "ends_at": "End date and time",
            "additional_capacity": "Extra places",
            "reason": "Reason",
        }
        help_texts = {
            "dormitory": "Choose the dormitory that needs extra space.",
            "starts_at": "When the extra places begin.",
            "ends_at": "When the extra places end.",
            "additional_capacity": "How many extra students may be accepted.",
            "reason": "Explain why extra places are needed and how safety will be maintained.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "dormitory" in self.fields:
            self.fields["dormitory"].queryset = (
                Dormitory.objects.select_related("house").order_by("house__name", "name")
            )


class AcademicYearForm(forms.ModelForm):
    class Meta:
        model = AcademicYear
        fields = ("start_date", "end_date", "is_current")
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date", "class": _INPUT_CLASS}),
            "end_date": forms.DateInput(attrs={"type": "date", "class": _INPUT_CLASS}),
        }
        labels = {
            "start_date": "First day",
            "end_date": "Last day",
            "is_current": "Use this school year now",
        }


class AcademicTermForm(forms.ModelForm):
    class Meta:
        model = AcademicTerm
        fields = ("academic_year", "term", "level", "start_date", "end_date", "is_current")
        widgets = {
            "academic_year": forms.Select(attrs={"class": _INPUT_CLASS}),
            "term": forms.Select(attrs={"class": _INPUT_CLASS}),
            "level": forms.Select(attrs={"class": _INPUT_CLASS}),
            "start_date": forms.DateInput(attrs={"type": "date", "class": _INPUT_CLASS}),
            "end_date": forms.DateInput(attrs={"type": "date", "class": _INPUT_CLASS}),
        }
        labels = {
            "academic_year": "School year",
            "term": "Term or semester",
            "level": "School level",
            "start_date": "First day",
            "end_date": "Last day",
            "is_current": "Use this term now",
        }


class ExeatCategoryForm(forms.ModelForm):
    class Meta:
        model = ExeatCategory
        fields = (
            "code",
            "name",
            "description",
            "allows_restricted_override",
            "maximum_duration_hours",
            "guardian_consent_required",
            "is_active",
        )
        widgets = {
            "code": forms.HiddenInput(),
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "description": forms.Textarea(attrs={"rows": 3, "class": _TEXTAREA_CLASS}),
            "allows_restricted_override": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300"}),
            "maximum_duration_hours": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1, "max": 720}),
            "guardian_consent_required": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300"}),
            "is_active": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300"}),
        }
        labels = {
            "name": "Leave type",
            "description": "When to use it",
            "allows_restricted_override": "Allow a special exception",
            "maximum_duration_hours": "Longest stay (hours)",
            "guardian_consent_required": "Ask the parent or guardian first",
            "is_active": "Available for requests",
        }
        help_texts = {
            "allows_restricted_override": "Permit this leave type during a normally restricted time.",
            "maximum_duration_hours": "The longest time a student may be away.",
            "guardian_consent_required": "The parent or guardian must approve before staff approval.",
        }

    def clean_code(self):
        code = self.cleaned_data.get("code", "").strip()
        if code:
            return code
        name = self.cleaned_data.get("name", "")
        base = "-".join(name.lower().split()).replace("_", "-") or "leave-type"
        candidate = base
        index = 2
        while ExeatCategory.objects.filter(code=candidate).exclude(pk=getattr(self.instance, "pk", None)).exists():
            candidate = f"{base}-{index}"
            index += 1
        return candidate


class AcademicPeriodForm(forms.ModelForm):
    class Meta:
        model = AcademicPeriod
        fields = (
            "academic_year",
            "name",
            "period_type",
            "start_date",
            "end_date",
            "applies_to_level",
            "is_active",
            "is_current",
        )
        widgets = {
            "academic_year": forms.Select(attrs={"class": _INPUT_CLASS}),
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "period_type": forms.Select(attrs={"class": _INPUT_CLASS}),
            "start_date": forms.DateInput(attrs={"type": "date", "class": _INPUT_CLASS}),
            "end_date": forms.DateInput(attrs={"type": "date", "class": _INPUT_CLASS}),
            "applies_to_level": forms.Select(attrs={"class": _INPUT_CLASS}),
            "is_active": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300"}),
            "is_current": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300"}),
        }
        labels = {
            "academic_year": "School year",
            "academic_term": "Term or semester",
            "name": "Period name",
            "period_type": "What kind of period",
            "start_date": "First day",
            "end_date": "Last day",
            "applies_to_level": "School level",
            "is_active": "Available for use",
            "is_current": "Use this as the current term or semester",
        }


class ProgrammeForm(forms.ModelForm):
    class Meta:
        model = Programme
        fields = ("name", "code")
        widgets = {
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
        }
        labels = {"name": "Programme name", "code": "Short programme name"}


class HouseForm(CampusFieldMixin, forms.ModelForm):
    class Meta:
        model = House
        fields = ("name", "display_order", "motto", "campus")
        widgets = {
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "display_order": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 0}),
            "motto": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "campus": forms.Select(attrs={"class": _INPUT_CLASS}),
        }
        labels = {"name": "House name", "display_order": "Display order", "motto": "House motto"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_campus_field()


class CampusForm(forms.ModelForm):
    class Meta:
        model = Campus
        fields = (
            "name",
            "code",
            "address",
            "contact",
            "residency_mode",
            "is_main",
            "is_active",
        )
        widgets = {
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "address": forms.Textarea(attrs={"class": _INPUT_CLASS, "rows": 3}),
            "contact": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "residency_mode": forms.Select(attrs={"class": _INPUT_CLASS}),
            "is_main": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
            "is_active": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["residency_mode"].required = False
        if not SchoolConfiguration.get_solo().has_secondary_levels:
            self.fields["residency_mode"].widget = forms.HiddenInput()


class DormitoryForm(forms.ModelForm):
    class Meta:
        model = Dormitory
        fields = (
            "house",
            "name",
            "gender",
            "capacity",
            "form3_per_room",
            "form2_per_room",
            "form1_per_room",
            "strict_form_quota",
            "bunk_pairing_strategy",
        )
        widgets = {
            "house": forms.Select(attrs={"class": _INPUT_CLASS}),
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "gender": forms.Select(attrs={"class": _INPUT_CLASS}),
            "capacity": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1}),
            "form3_per_room": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 0}),
            "form2_per_room": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 0}),
            "form1_per_room": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 0}),
            "strict_form_quota": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
            "bunk_pairing_strategy": forms.Select(attrs={"class": _INPUT_CLASS}),
        }
        labels = {
            "house": "House",
            "name": "Dormitory name",
            "gender": "Students",
            "capacity": "Number of places",
            "form3_per_room": "Form 3 target per room",
            "form2_per_room": "Form 2 target per room",
            "form1_per_room": "Form 1 target per room",
            "strict_form_quota": "Strict form quota (do not overflow)",
            "bunk_pairing_strategy": "Auto-bunk pairing strategy",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for fname in (
            "form3_per_room",
            "form2_per_room",
            "form1_per_room",
            "strict_form_quota",
            "bunk_pairing_strategy",
        ):
            self.fields[fname].required = False

    def clean(self):
        cleaned_data = super().clean()
        defaults = {
            "form3_per_room": getattr(self.instance, "form3_per_room", 2)
            if self.instance and self.instance.pk
            else 2,
            "form2_per_room": getattr(self.instance, "form2_per_room", 2)
            if self.instance and self.instance.pk
            else 2,
            "form1_per_room": getattr(self.instance, "form1_per_room", 4)
            if self.instance and self.instance.pk
            else 4,
            "bunk_pairing_strategy": (
                getattr(
                    self.instance,
                    "bunk_pairing_strategy",
                    Dormitory.BunkPairingStrategy.SENIOR_LOWER,
                )
                if self.instance and self.instance.pk
                else Dormitory.BunkPairingStrategy.SENIOR_LOWER
            ),
        }
        for fname, fallback in defaults.items():
            if cleaned_data.get(fname) in (None, ""):
                cleaned_data[fname] = fallback
        if cleaned_data.get("strict_form_quota") is None:
            cleaned_data["strict_form_quota"] = (
                bool(self.instance.strict_form_quota)
                if self.instance and self.instance.pk
                else False
            )
        return cleaned_data


class DormitoryRoomForm(forms.ModelForm):
    class Meta:
        model = DormitoryRoom
        fields = ("dormitory", "name", "capacity")
        widgets = {
            "dormitory": forms.Select(attrs={"class": _INPUT_CLASS}),
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "capacity": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1}),
        }
        labels = {"dormitory": "Dormitory", "name": "Room name", "capacity": "Number of places"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "dormitory" in self.fields:
            self.fields["dormitory"].queryset = Dormitory.objects.select_related("house").order_by(
                "house__name", "gender", "name"
            )
            self.fields["dormitory"].label_from_instance = (
                lambda obj: f"{obj.house.name} — {obj.name} ({obj.get_gender_display()})"
            )


class ClassGroupForm(CampusFieldMixin, forms.ModelForm):
    """Structured school-level class editor which preserves legacy SHS names."""

    form_level = forms.ChoiceField(
        choices=(("1", "Form 1 (SHS 1)"), ("2", "Form 2 (SHS 2)"), ("3", "Form 3 (SHS 3)")),
        required=False,
        initial="1",
        label="Form",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    grade_number = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=6,
        label="Grade",
        widget=forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1, "max": 6}),
    )
    stream = forms.CharField(
        required=False,
        max_length=20,
        label="Stream",
        help_text="Optional stream label, such as A, B, or 1.",
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
    )
    division = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=30,
        label="Division",
        help_text="Enter 1–30 for numbered divisions (e.g., 1A3), or leave blank for a single-stream class (e.g., 2AS).",
        widget=forms.NumberInput(
            attrs={"class": _INPUT_CLASS, "min": 1, "max": 30}
        ),
        error_messages={
            "invalid": "Division must be a whole number between 1 and 30.",
            "min_value": "Division must be between 1 and 30.",
            "max_value": "Division must be between 1 and 30.",
        },
    )

    class Meta:
        model = ClassGroup
        fields = ("school_level", "grade_number", "stream", "programme", "campus")
        widgets = {
            "school_level": forms.Select(attrs={"class": _INPUT_CLASS}),
            "programme": forms.Select(attrs={"class": _INPUT_CLASS}),
            "campus": forms.Select(attrs={"class": _INPUT_CLASS}),
        }
        labels = {
            "school_level": "School level",
            "programme": "Programme",
            "campus": "Campus",
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.own_campus = get_campus_scope(user) if user is not None else None
        prog_field = self.fields["programme"]
        enabled_levels = SchoolConfiguration.get_solo().enabled_levels
        level_choices = [
            choice for choice in SchoolLevel.choices if choice[0] in enabled_levels
        ]
        if self.instance.school_level and all(
            value != self.instance.school_level for value, _label in level_choices
        ):
            level_choices.append(
                (self.instance.school_level, self.instance.get_school_level_display())
            )
        self.fields["school_level"].choices = level_choices
        prog_field.queryset = Programme.objects.order_by("name")
        prog_field.empty_label = "Select programme..."
        prog_field.label_from_instance = (
            lambda obj: f"{obj.name} ({obj.code.strip()})"
            if (obj.code or "").strip()
            else f"{obj.name} (No code set)"
        )
        self._setup_campus_field()
        self.order_fields(
            [
                "school_level",
                "grade_number",
                "form_level",
                "programme",
                "stream",
                "division",
                "campus",
            ]
        )
        if self.instance and self.instance.pk and not self.is_bound:
            inferred_level = (
                self.instance.school_level
                or (SchoolLevel.SHS if self.instance.form_level else SchoolLevel.PRIMARY)
            )
            self.initial.setdefault("school_level", inferred_level)
            self.initial.setdefault(
                "grade_number",
                self.instance.grade_number or self.instance.form_level or 1,
            )
            self.initial.setdefault(
                "stream",
                self.instance.stream
                or (
                    str(self.instance.division_number)
                    if self.instance.division_number is not None
                    else ""
                ),
            )
            if self.instance.form_level in {1, 2, 3}:
                self.initial.setdefault("form_level", str(self.instance.form_level))
            if self.instance.division_number is not None:
                self.initial.setdefault("division", self.instance.division_number)
        selected_level = (
            self.data.get("school_level")
            if self.is_bound
            else self.initial.get("school_level")
            or getattr(self.instance, "school_level", "")
        )
        prog_field.required = selected_level in SECONDARY_SCHOOL_LEVELS

    def clean_campus(self):
        # Staff assigned to a campus manage only its classes.
        return self.own_campus or super().clean_campus()

    def clean(self):
        cleaned_data = super().clean()
        if "division" in self.errors:
            # Without this, a rejected division would save as a class with none.
            return cleaned_data
        school_level = cleaned_data.get("school_level")
        grade_number = cleaned_data.get("grade_number")
        stream = (cleaned_data.get("stream") or "").strip().upper()
        programme = cleaned_data.get("programme")
        if not school_level and cleaned_data.get("form_level"):
            # A request naming only the form keeps the level the class has.
            school_level = self.instance.school_level or SchoolLevel.SHS
            grade_number = int(cleaned_data["form_level"])
            stream = stream or (
                str(cleaned_data["division"])
                if cleaned_data.get("division") is not None
                else ""
            )
            cleaned_data["school_level"] = school_level
            cleaned_data["grade_number"] = grade_number
            cleaned_data["stream"] = stream
        if school_level not in SCHOOL_LEVEL_GRADE_BOUNDS:
            self.add_error("school_level", "Choose a valid school level.")
            return cleaned_data
        minimum, maximum = SCHOOL_LEVEL_GRADE_BOUNDS[school_level]
        if grade_number is None or not minimum <= grade_number <= maximum:
            self.add_error("grade_number", "Choose a grade valid for this school level.")
            return cleaned_data
        if stream and not re.fullmatch(r"[A-Z0-9]{1,20}", stream):
            self.add_error("stream", "Use letters and digits only for a stream.")
            return cleaned_data

        programme_code = ""
        if school_level in SECONDARY_SCHOOL_LEVELS and not programme:
            self.add_error("programme", "A programme is required for SHS and SHTS.")
            return cleaned_data
        if school_level in BASIC_SCHOOL_LEVELS and programme:
            self.add_error("programme", "Basic school classes do not use programmes.")
            return cleaned_data
        if programme:
            programme_code = (programme.code or "").strip()
        if school_level in SECONDARY_SCHOOL_LEVELS and not programme_code:
            self.add_error(
                "programme",
                f"Programme '{programme.name}' has no short code configured. Set its Programme Code first.",
            )
            return cleaned_data

        prefix = {
            SchoolLevel.KG: f"KG{grade_number}",
            SchoolLevel.PRIMARY: f"P{grade_number}",
            SchoolLevel.JHS: f"JHS{grade_number}",
            SchoolLevel.SHS: f"{grade_number}{programme_code}",
            SchoolLevel.SHTS: f"SHTS{grade_number}{programme_code}",
        }[school_level]
        stream_separator = (
            "-"
            if stream and stream[0].isdigit() and school_level != SchoolLevel.SHS
            else ""
        )
        computed_name = f"{prefix}{stream_separator}{stream}"
        if len(computed_name) > 20:
            self.add_error(
                "stream",
                f"Generated class name '{computed_name}' exceeds 20 characters.",
            )
            return cleaned_data

        duplicate_qs = ClassGroup.objects.filter(name__iexact=computed_name)
        if self.instance and self.instance.pk:
            duplicate_qs = duplicate_qs.exclude(pk=self.instance.pk)
        if duplicate_qs.exists():
            self.add_error(
                "stream",
                f"Class group '{computed_name}' already exists.",
            )
            return cleaned_data

        cleaned_data["computed_name"] = computed_name
        cleaned_data["stream"] = stream
        self.instance.name = computed_name
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.name = self.cleaned_data["computed_name"]
        if commit:
            instance.save()
        return instance


class StaffAccountForm(forms.Form):
    DUAL_HAT_OFFICIAL_ROLES = frozenset(
        {
            StaffRole.ACADEMIC_HEAD,
            StaffRole.DOMESTIC_HEAD,
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.HOUSEMASTER,
            StaffRole.HOD,
            StaffRole.FORM_MASTER,
            StaffRole.HOUSE_TUTOR,
        }
    )
    BOARDING_HOUSE_ROLES = frozenset(
        {
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.HOUSEMASTER,
            StaffRole.HOUSE_TUTOR,
        }
    )

    username = forms.CharField(max_length=150, label="Login name", widget=forms.TextInput(attrs={"class": _INPUT_CLASS}))
    first_name = forms.CharField(max_length=150, label="First name", widget=forms.TextInput(attrs={"class": _INPUT_CLASS}))
    last_name = forms.CharField(max_length=150, label="Last name", widget=forms.TextInput(attrs={"class": _INPUT_CLASS}))
    email = forms.EmailField(required=False, label="Email address", widget=forms.EmailInput(attrs={"class": _INPUT_CLASS}))
    phone_number = forms.CharField(max_length=17, required=False, label="Phone number", widget=forms.TextInput(attrs={"class": _INPUT_CLASS}))
    whatsapp_opt_in = forms.BooleanField(
        required=False,
        label="WhatsApp consent",
        help_text="Staff member agreed to receive school WhatsApp notifications at this number.",
    )
    role = forms.ChoiceField(choices=StaffRole.choices, label="School role", widget=forms.Select(attrs={"class": _INPUT_CLASS}))
    is_teacher = forms.BooleanField(
        required=False,
        label="Classroom / Subject Teacher",
        help_text="Tick if this officer also teaches classroom subjects.",
    )
    department = forms.ModelChoiceField(
        queryset=Department.objects.none(),
        required=False,
        label="Academic department",
        empty_label="No department / Non-teaching...",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    campus = forms.ModelChoiceField(
        queryset=Campus.objects.none(),
        required=False,
        label="Campus",
        empty_label="No campus",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    headed_departments = forms.ModelMultipleChoiceField(
        queryset=Department.objects.none(),
        required=False,
        label="Departments headed (HOD)",
        widget=forms.CheckboxSelectMultiple,
    )
    form_master_classes = forms.ModelMultipleChoiceField(
        queryset=ClassGroup.objects.none(),
        required=False,
        label="Form Master class(es) (Optional)",
        widget=forms.CheckboxSelectMultiple,
    )
    house = forms.ModelChoiceField(
        queryset=House.objects.none(),
        required=False,
        label="Assigned house",
        empty_label="Choose an assigned house...",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    roll_call_dormitories = forms.ModelMultipleChoiceField(
        queryset=Dormitory.objects.none(),
        required=False,
        label="Roll-call access",
        help_text="Choose the dormitories this staff member may take roll call in.",
        widget=forms.SelectMultiple(attrs={"class": _INPUT_CLASS, "size": "5"}),
    )
    password = forms.CharField(
        required=False,
        label="Password",
        widget=forms.PasswordInput(attrs={"class": _INPUT_CLASS}),
        help_text="Leave blank to keep the existing password when editing.",
    )
    is_active = forms.BooleanField(required=False, initial=True, label="Account is active")

    def __init__(
        self,
        *args,
        is_edit=False,
        editing_user=None,
        roll_call_only=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.is_edit = is_edit
        self.editing_user = editing_user
        self.roll_call_only = roll_call_only
        self.fields["house"].queryset = House.objects.order_by("display_order", "name")
        campus_choices = Q(is_active=True)
        if editing_user is not None:
            campus_choices |= Q(
                pk__in=UserProfile.objects.filter(user=editing_user).values("campus_id")
            )
        self.fields["campus"].queryset = Campus.objects.filter(
            campus_choices
        ).order_by("name")
        self.fields["department"].queryset = Department.objects.order_by("name")
        self.fields["headed_departments"].queryset = Department.objects.order_by("name")
        self.fields["form_master_classes"].queryset = ClassGroup.objects.order_by("name")
        form_master = staff_role_label(StaffRole.FORM_MASTER)
        self.fields["form_master_classes"].label = f"{form_master} class(es) (Optional)"
        self.fields["role"].choices = staff_role_choices()
        self.fields["role"].error_messages["invalid_choice"] = (
            "This school does not use that role. Choose another one."
        )
        if is_edit:
            self.fields.pop("password", None)
        if roll_call_only:
            allowed_boarding_roles = {
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSEMASTER,
                StaffRole.HOUSE_TUTOR,
            }
            if editing_user is not None:
                existing_profile = get_user_profile(editing_user)
                if existing_profile and existing_profile.role:
                    allowed_boarding_roles.add(existing_profile.role)
            self.fields["role"].choices = [
                choice
                for choice in StaffRole.choices
                if choice[0] in allowed_boarding_roles
            ]
            for admin_only_field in (
                "is_teacher",
                "department",
                "headed_departments",
                "form_master_classes",
                "is_active",
            ):
                self.fields.pop(admin_only_field, None)

    def clean_password(self):
        password = self.cleaned_data.get("password") or ""
        if password:
            from django.contrib.auth.password_validation import validate_password

            validate_password(password, user=self.editing_user)
        return password

    def clean(self):
        cleaned_data = super().clean()
        role = cleaned_data.get("role")
        house = cleaned_data.get("house")
        dormitories = cleaned_data.get("roll_call_dormitories")

        if self.roll_call_only:
            existing_profile = (
                get_user_profile(self.editing_user) if self.editing_user else None
            )
            cleaned_data["is_teacher"] = (
                bool(existing_profile.is_teacher) if existing_profile else False
            )
            cleaned_data["department"] = (
                existing_profile.department if existing_profile else None
            )
            cleaned_data["is_active"] = (
                bool(self.editing_user.is_active) if self.editing_user else True
            )
        else:
            is_teacher = bool(cleaned_data.get("is_teacher"))
            headed_departments = list(cleaned_data.get("headed_departments") or [])
            form_master_classes = list(cleaned_data.get("form_master_classes") or [])

            if role == StaffRole.TEACHER:
                is_teacher = True
            elif role in NON_TEACHING_ROLES:
                if is_teacher:
                    self.add_error(
                        "is_teacher",
                        "Operational and administrative roles cannot be marked as classroom teachers.",
                    )
                is_teacher = False
                cleaned_data["department"] = None

            if headed_departments and role != StaffRole.HOD:
                self.add_error(
                    "headed_departments",
                    "Headed departments can only be assigned when the Head of Department (HOD) role is selected.",
                )

            if form_master_classes and role != StaffRole.FORM_MASTER:
                self.add_error(
                    "form_master_classes",
                    "{0} class(es) can only be selected here when the {0} role is chosen (otherwise Assistant Headmaster / Admin assigns them later).".format(
                        staff_role_label(StaffRole.FORM_MASTER)
                    ),
                )

            if role != StaffRole.HOD and not is_teacher:
                cleaned_data["department"] = None

            cleaned_data["is_teacher"] = is_teacher

        if role in {StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR}:
            if not house and dormitories:
                first_dorm = list(dormitories)[0]
                if first_dorm and first_dorm.house:
                    cleaned_data["house"] = first_dorm.house
                    house = first_dorm.house
            if not house:
                self.add_error(
                    "house",
                    "Select an assigned house for house staff.",
                )
            if not dormitories:
                self.add_error(
                    "roll_call_dormitories",
                    "Assign at least one dormitory to house staff.",
                )
            elif house:
                invalid_dorms = [d for d in dormitories if d.house_id != house.pk]
                if invalid_dorms:
                    self.add_error(
                        "roll_call_dormitories",
                        f"Selected dormitories must belong to {house.name}.",
                    )
        elif role == StaffRole.SENIOR_HOUSEMASTER and house and dormitories:
            invalid_dorms = [d for d in dormitories if d.house_id != house.pk]
            if invalid_dorms:
                self.add_error(
                    "roll_call_dormitories",
                    f"Selected dormitories must belong to {house.name}.",
                )
        elif role not in self.BOARDING_HOUSE_ROLES:
            cleaned_data["house"] = None
            cleaned_data["roll_call_dormitories"] = Dormitory.objects.none()

        return cleaned_data


class StaffInviteForm(forms.Form):
    """Collect one invitation. The rules live in ``core.services.staff_invites``."""

    ALL_CAMPUSES = "all"

    role = forms.ChoiceField(
        label="School role", widget=forms.Select(attrs={"class": _INPUT_CLASS})
    )
    house = forms.ModelChoiceField(
        queryset=House.objects.none(),
        required=False,
        label="House",
        empty_label="Choose a house...",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    campus = forms.ChoiceField(
        required=False,
        label="Campus",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    first_name = forms.CharField(
        max_length=150,
        required=False,
        label="First name",
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS, "autocomplete": "off"}),
    )
    last_name = forms.CharField(
        max_length=150,
        required=False,
        label="Last name",
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS, "autocomplete": "off"}),
    )
    phone_number = forms.CharField(
        max_length=20,
        required=False,
        label="Phone number",
        widget=forms.TextInput(
            attrs={"class": _INPUT_CLASS, "inputmode": "tel", "autocomplete": "off"}
        ),
    )
    email = forms.EmailField(
        required=False,
        label="Email address",
        widget=forms.EmailInput(attrs={"class": _INPUT_CLASS, "autocomplete": "off"}),
    )
    send_by = forms.ChoiceField(
        label="Give the code by",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )

    def __init__(self, *args, role_choices, send_by_choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [("", "Choose a role..."), *role_choices]
        self.fields["send_by"].choices = send_by_choices
        self.fields["role"].widget.attrs["x-model"] = "role"
        self.fields["send_by"].widget.attrs["x-model"] = "sendBy"
        self.fields["house"].queryset = House.objects.order_by("display_order", "name")
        self.campuses = list(Campus.objects.filter(is_active=True).order_by("name"))
        self.fields["campus"].choices = [
            ("", "Choose a campus..."),
            (self.ALL_CAMPUSES, "All campuses"),
            *((str(campus.pk), campus.name) for campus in self.campuses),
        ]

    def clean_campus(self):
        chosen = self.cleaned_data["campus"]
        self.cleaned_data["all_campuses"] = chosen == self.ALL_CAMPUSES
        return next(
            (campus for campus in self.campuses if str(campus.pk) == chosen), None
        )


class StaffInviteUploadForm(forms.Form):
    staff_file = forms.FileField(
        label="Staff list",
        widget=forms.ClearableFileInput(
            attrs={"accept": ".csv,.xlsx", "class": _INPUT_CLASS}
        ),
    )
    send_first = forms.ChoiceField(
        label="Send the codes by",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )

    def __init__(self, *args, send_first_choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["send_first"].choices = send_first_choices

    def clean_staff_file(self):
        staff_file = self.cleaned_data["staff_file"]
        if not staff_file.name.lower().endswith((".csv", ".xlsx")):
            raise ValidationError("Upload a CSV or Excel .xlsx file.")
        if staff_file.size > 2 * 1024 * 1024:
            raise ValidationError("The file must be 2 MB or smaller.")
        return staff_file


_JOIN_INPUT_CLASS = (
    "block w-full px-3 py-2.5 bg-slate-50/80 border border-slate-200 rounded-lg text-sm "
    "text-slate-900 focus:ring-2 focus:ring-sky-500/50 focus:border-sky-500 focus:bg-white "
    "transition-colors"
)


class StaffJoinForm(forms.Form):
    """What a new staff member may choose. Role, house and campus are not here."""

    first_name = forms.CharField(
        max_length=150,
        label="First name",
        widget=forms.TextInput(
            attrs={"class": _JOIN_INPUT_CLASS, "autocomplete": "given-name"}
        ),
    )
    last_name = forms.CharField(
        max_length=150,
        label="Last name",
        widget=forms.TextInput(
            attrs={"class": _JOIN_INPUT_CLASS, "autocomplete": "family-name"}
        ),
    )
    username = forms.CharField(
        max_length=150,
        label="Username",
        help_text="You will sign in with this.",
        widget=forms.TextInput(
            attrs={
                "class": _JOIN_INPUT_CLASS,
                "autocomplete": "username",
                "autocapitalize": "none",
            }
        ),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        help_text="At least 8 characters, not only numbers.",
        widget=forms.PasswordInput(
            attrs={"class": _JOIN_INPUT_CLASS, "autocomplete": "new-password"}
        ),
    )
    confirm_password = forms.CharField(
        label="Type the password again",
        strip=False,
        widget=forms.PasswordInput(
            attrs={"class": _JOIN_INPUT_CLASS, "autocomplete": "new-password"}
        ),
    )

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        if password and password != cleaned_data.get("confirm_password"):
            self.add_error("confirm_password", "The two passwords are not the same.")
        return cleaned_data


class RollCallStaffAssignmentForm(forms.ModelForm):
    roll_call_dormitories = forms.ModelMultipleChoiceField(
        queryset=Dormitory.objects.none(),
        required=True,
        label="Roll-call access",
        help_text="Choose the dormitories this existing staff member may take roll call in.",
        widget=forms.SelectMultiple(attrs={"class": _INPUT_CLASS, "size": "5"}),
    )

    class Meta:
        model = UserProfile
        fields = ("roll_call_dormitories",)

    def __init__(self, *args, available_dormitories=None, **kwargs):
        super().__init__(*args, **kwargs)
        if available_dormitories is not None:
            self.fields["roll_call_dormitories"].queryset = available_dormitories


class OperationalSettingsForm(forms.ModelForm):
    class Meta:
        model = OperationalSettings
        fields = (
            "roll_call_timeout_minutes",
            "late_return_incident_after_minutes",
            "senior_housemaster_escalation_after_minutes",
            "headmaster_escalation_after_minutes",
            "absence_follow_up_deadline_hours",
            "gate_duty_enforcement_enabled",
        )
        widgets = {
            "roll_call_timeout_minutes": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 5, "max": 240}
            ),
            "late_return_incident_after_minutes": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 15, "max": 1440}
            ),
            "senior_housemaster_escalation_after_minutes": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 15, "max": 1440}
            ),
            "headmaster_escalation_after_minutes": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 30, "max": 2880}
            ),
            "absence_follow_up_deadline_hours": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 1, "max": 168}
            ),
            "gate_duty_enforcement_enabled": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
        }
        labels = {
            "roll_call_timeout_minutes": "Close roll call after",
            "late_return_incident_after_minutes": "Flag a late return after",
            "senior_housemaster_escalation_after_minutes": "Alert the senior housemaster after",
            "headmaster_escalation_after_minutes": "Alert the headmaster after",
            "absence_follow_up_deadline_hours": "Follow up on an absence within",
            "gate_duty_enforcement_enabled": "Require a gate duty assignment",
        }
        help_texts = {
            "roll_call_timeout_minutes": "Minutes",
            "late_return_incident_after_minutes": "Minutes after the expected return time",
            "senior_housemaster_escalation_after_minutes": "Minutes after the expected return time",
            "headmaster_escalation_after_minutes": "Minutes after the expected return time",
            "absence_follow_up_deadline_hours": "Hours",
            "gate_duty_enforcement_enabled": "Gate staff can only record movement during an assigned shift.",
        }


class SchoolIdentityForm(forms.ModelForm):
    OPTIONAL_PROFILE_FIELDS = (
        "legal_name",
        "school_code",
        "ges_code",
        "enabled_levels",
        "ownership_category",
        "residency_mode",
        "timezone",
        "currency",
        "language_code",
        "locale",
        "exeat_allowed_start_hour",
        "exeat_allowed_end_hour",
        "gate_departure_grace_minutes",
        "show_jhs_class_position",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student_id_default_layout"].required = False
        self.fields["student_id_default_format"].required = False
        self.fields["enabled_levels"] = forms.MultipleChoiceField(
            choices=SchoolLevel.choices,
            required=False,
            widget=forms.SelectMultiple(attrs={"class": _INPUT_CLASS}),
        )
        for field_name in self.OPTIONAL_PROFILE_FIELDS:
            self.fields[field_name].required = False
        if not self.instance.has_secondary_levels:
            # Kept as they are, but a basic school has no use for them.
            for field_name in (
                "residency_mode",
                "exeat_allowed_start_hour",
                "exeat_allowed_end_hour",
                "gate_departure_grace_minutes",
            ):
                self.fields[field_name].widget = forms.HiddenInput()

    def clean(self):
        cleaned_data = super().clean()
        if self.is_bound:
            for field_name in self.OPTIONAL_PROFILE_FIELDS:
                if self.add_prefix(field_name) not in self.data:
                    model_field = self._meta.model._meta.get_field(field_name)
                    cleaned_data[field_name] = getattr(
                        self.instance,
                        field_name,
                        model_field.get_default(),
                    )
        return cleaned_data

    def clean_student_id_default_layout(self):
        value = self.cleaned_data.get("student_id_default_layout")
        return value or getattr(self.instance, "student_id_default_layout", "crest")

    def clean_student_id_default_format(self):
        value = self.cleaned_data.get("student_id_default_format")
        return value or getattr(self.instance, "student_id_default_format", "PNG")

    class Meta:
        model = SchoolConfiguration
        fields = (
            "name",
            "short_name",
            "logo",
            "address",
            "contact_number",
            "legal_name",
            "school_code",
            "ges_code",
            "enabled_levels",
            "ownership_category",
            "residency_mode",
            "timezone",
            "currency",
            "language_code",
            "locale",
            "exeat_allowed_start_hour",
            "exeat_allowed_end_hour",
            "gate_departure_grace_minutes",
            "show_jhs_class_position",
            "student_id_default_layout",
            "student_id_default_format",
        )
        widgets = {
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "short_name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "logo": forms.ClearableFileInput(attrs={"class": _INPUT_CLASS, "accept": "image/*"}),
            "address": forms.Textarea(attrs={"class": _INPUT_CLASS, "rows": 3}),
            "contact_number": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "legal_name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "school_code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "ges_code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "ownership_category": forms.Select(attrs={"class": _INPUT_CLASS}),
            "residency_mode": forms.Select(attrs={"class": _INPUT_CLASS}),
            "timezone": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "currency": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "language_code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "locale": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "exeat_allowed_start_hour": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 0, "max": 23}
            ),
            "exeat_allowed_end_hour": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 1, "max": 24}
            ),
            "gate_departure_grace_minutes": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 0, "max": 1440}
            ),
            # Not a checkbox: an unticked box is not sent, which this form reads
            # as "keep the current value".
            "show_jhs_class_position": forms.Select(
                attrs={"class": _INPUT_CLASS},
                choices=((True, "Show"), (False, "Hide")),
            ),
            "student_id_default_layout": forms.Select(attrs={"class": _INPUT_CLASS}),
            "student_id_default_format": forms.Select(attrs={"class": _INPUT_CLASS}),
        }
        labels = {
            "name": "School name",
            "short_name": "Short name",
            "logo": "School logo",
            "address": "Address",
            "contact_number": "Contact number",
            "legal_name": "Legal name",
            "school_code": "School code",
            "ges_code": "GES code",
            "enabled_levels": "School levels",
            "ownership_category": "Ownership",
            "residency_mode": "Residency mode",
            "timezone": "Timezone",
            "currency": "Currency",
            "language_code": "Language",
            "locale": "Locale",
            "exeat_allowed_start_hour": "Exeat allowed start hour",
            "exeat_allowed_end_hour": "Exeat allowed end hour",
            "gate_departure_grace_minutes": "Gate departure grace period (minutes)",
            "show_jhs_class_position": "Class position on JHS report cards",
            "student_id_default_layout": "Default ID card layout",
            "student_id_default_format": "Default ID card file format",
        }


class AdmissionNumberForm(forms.ModelForm):
    """How the school numbers its new students (D44)."""

    class Meta:
        model = SchoolConfiguration
        fields = (
            "admission_number_auto",
            "admission_number_prefix",
            "admission_number_use_year",
            "admission_number_digits",
            "admission_number_start",
        )
        widgets = {
            "admission_number_auto": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
            "admission_number_prefix": forms.TextInput(
                attrs={"class": _INPUT_CLASS, "placeholder": "ATS"}
            ),
            "admission_number_use_year": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
            "admission_number_digits": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 1, "max": 6}
            ),
            "admission_number_start": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 1, "max": 999999}
            ),
        }
        labels = {
            "admission_number_auto": "Fill in the number for new students",
            "admission_number_prefix": "Numbers begin with",
            "admission_number_use_year": "Include the year",
            "admission_number_digits": "Digits in the number",
            "admission_number_start": "Start from",
        }
        help_texts = {
            "admission_number_auto": "Staff can still change it.",
            "admission_number_prefix": "Usually the school's short name, such as ATS.",
            "admission_number_use_year": (
                "The year the academic year began. Counting starts again at 1 each year."
            ),
            "admission_number_digits": "3 gives 001. 4 gives 0001.",
            "admission_number_start": (
                "Numbers already used in SUKORA are skipped. Raise this only if the "
                "school has given out higher numbers on paper."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if (
            self.instance.admission_number_use_year
            and self.instance.admission_number_start_year != current_admission_year()
        ):
            # A starting number from an earlier year no longer counts.
            self.initial["admission_number_start"] = 1

    def clean(self):
        cleaned = super().clean()
        if (
            cleaned.get("admission_number_auto")
            and not cleaned.get("admission_number_prefix")
            and not cleaned.get("admission_number_use_year")
            and "admission_number_prefix" not in self.errors
        ):
            self.add_error(
                "admission_number_prefix",
                "Enter what the numbers begin with, or include the year.",
            )
        if (
            cleaned.get("admission_number_use_year")
            and (cleaned.get("admission_number_start") or 1) > 1
            and current_admission_year() is None
        ):
            self.add_error(
                "admission_number_start",
                "Set the current academic year first, or start from 1.",
            )
        return cleaned

    def save(self, commit=True):
        # The form shows 1 for an old starting number, so what is sent is for now.
        self.instance.admission_number_start_year = current_admission_year()
        return super().save(commit=commit)


class DisciplinaryCodeForm(forms.ModelForm):
    class Meta:
        model = DisciplinaryCode
        fields = ("code", "name", "severity", "default_action", "description", "is_active")
        widgets = {
            "code": forms.HiddenInput(),
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "severity": forms.Select(attrs={"class": _INPUT_CLASS}),
            "default_action": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "description": forms.Textarea(attrs={"class": _INPUT_CLASS, "rows": 3}),
            "is_active": forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300"}),
        }
        labels = {
            "name": "Offence",
            "severity": "How serious",
            "default_action": "Suggested response",
            "description": "What it means",
            "is_active": "Available for use",
        }

    def clean_code(self):
        code = self.cleaned_data.get("code", "").strip()
        if code:
            return code
        name = self.cleaned_data.get("name", "")
        base = "-".join(name.lower().split()).replace("_", "-") or "offence"
        candidate = base
        index = 2
        while DisciplinaryCode.objects.filter(code=candidate).exclude(pk=getattr(self.instance, "pk", None)).exists():
            candidate = f"{base}-{index}"
            index += 1
        return candidate


class DisputeCaseForm(forms.ModelForm):
    class Meta:
        model = DisputeCase
        fields = ("student", "category", "exeat", "roll_call_entry", "details")
        widgets = {
            "student": forms.Select(
                attrs={
                    "class": _INPUT_CLASS,
                    "data-dispute-student-select": "",
                }
            ),
            "category": forms.Select(
                attrs={
                    "class": _INPUT_CLASS,
                    "data-dispute-category-select": "",
                }
            ),
            "exeat": forms.Select(
                attrs={
                    "class": _INPUT_CLASS,
                    "data-dispute-exeat-select": "",
                }
            ),
            "roll_call_entry": forms.Select(
                attrs={
                    "class": _INPUT_CLASS,
                    "data-dispute-roll-call-select": "",
                }
            ),
            "details": forms.Textarea(
                attrs={
                    "rows": 5,
                    "class": _TEXTAREA_CLASS,
                    "placeholder": (
                        "Record exactly what is disputed, the evidence relied on, "
                        "and the outcome the student or guardian is seeking."
                    ),
                }
            ),
        }

    def clean(self):
        cleaned = super().clean()
        student = cleaned.get("student")
        exeat = cleaned.get("exeat")
        entry = cleaned.get("roll_call_entry")
        if student and exeat and exeat.student_id != student.pk:
            raise ValidationError(
                {"exeat": "This pass belongs to a different student."}
            )
        if student and entry and entry.student_id != student.pk:
            raise ValidationError(
                {
                    "roll_call_entry": "This roll-call entry belongs to a different student."
                }
            )
        return cleaned


class TeacherIncidentReportForm(forms.Form):
    student = forms.ModelChoiceField(
        queryset=Student.objects.none(),
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    code = forms.ModelChoiceField(
        queryset=DisciplinaryCode.objects.filter(is_active=True),
        label="Conduct category",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={"class": _TEXTAREA_CLASS, "rows": 4}),
    )
    immediate_action = forms.CharField(
        max_length=200, required=False,
        help_text="Describe any immediate safety action only, not a sanction.",
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
    )

    def __init__(self, *args, user=None, **kwargs):
        # The caller must supply its authorized student queryset before validation.
        super().__init__(*args, **kwargs)
        self.fields["code"].label_from_instance = lambda code: (
            f"{code.name} — {code.severity} — "
            + ((code.default_action or "").strip()
               if code.severity == DisciplinaryCode.Severity.MINOR and (code.default_action or "").strip()
               else "Leadership review")
        )


class TeacherIncidentReviewForm(forms.Form):
    decision = forms.ChoiceField(
        choices=(
            (TeacherIncidentReport.Status.RECORDED, "Record official incident"),
            (TeacherIncidentReport.Status.DISMISSED, "Dismiss report"),
        ),
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    decision_notes = forms.CharField(
        widget=forms.Textarea(attrs={"class": _TEXTAREA_CLASS, "rows": 4}),
    )
    action_taken = forms.CharField(
        max_length=200, required=False,
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
    )

    def clean(self):
        cleaned = super().clean()
        if (
            cleaned.get("decision") == TeacherIncidentReport.Status.RECORDED
            and not cleaned.get("action_taken")
        ):
            raise ValidationError({"action_taken": "Record the disciplinary action taken."})
        if cleaned.get("decision") == TeacherIncidentReport.Status.DISMISSED:
            cleaned["action_taken"] = ""
        return cleaned


class DisputeDecisionForm(forms.Form):
    status = forms.ChoiceField(
        choices=(
            (DisputeCase.Status.UNDER_REVIEW, "Under review"),
            (DisputeCase.Status.RESOLVED, "Resolved / upheld"),
            (DisputeCase.Status.REJECTED, "Not upheld"),
            (DisputeCase.Status.CLOSED, "Closed"),
        ),
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    outcome = forms.ChoiceField(
        choices=(("", "Select when deciding"),) + tuple(DisputeCase.Outcome.choices),
        required=False,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    assigned_to = forms.ModelChoiceField(
        label="Assign to",
        queryset=None,
        required=False,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    decision_notes = forms.CharField(
        label="Review notes / decision reasoning",
        required=False,
        max_length=4000,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Record what was reviewed and why the decision is fair.",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        User = get_user_model()
        self.fields["assigned_to"].queryset = User.objects.filter(
            is_active=True,
            is_staff=True,
        ).order_by("first_name", "last_name", "username")

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        if status and status != DisputeCase.Status.UNDER_REVIEW:
            if not cleaned.get("outcome"):
                raise ValidationError(
                    {"outcome": "Choose an outcome when deciding the dispute."}
                )
            if not (cleaned.get("decision_notes") or "").strip():
                raise ValidationError(
                    {"decision_notes": "Record the reasoning for the decision."}
                )
        return cleaned


def _available_form_choices():
    """The class years this school has classes for, youngest first."""
    cohorts = {
        class_cohort(class_group)
        for class_group in ClassGroup.objects.only(
            "name", "school_level", "grade_number"
        )
    }
    return [("", "Choose a class year")] + [
        (year.value, year.label) for year in ClassYear if year.cohort in cohorts
    ]


class ClassYearField(forms.ChoiceField):
    """Accepts SHS2 as well as the stored 2, like the other levels' codes."""

    def to_python(self, value):
        year = ClassYear.parse(value)
        return year.value if year else super().to_python(value)


class GroupSMSForm(forms.Form):
    # Which recipient groups can narrow with each extra field. A field the chosen
    # group cannot use is rendered disabled, so a selection left over from the
    # previous group is never silently applied.
    SCOPE_FIELDS = {
        "house": (GroupSMSCampaign.Scope.HOUSE, GroupSMSCampaign.Scope.FORM_IN_HOUSE),
        "form": (GroupSMSCampaign.Scope.FORM, GroupSMSCampaign.Scope.FORM_IN_HOUSE),
    }
    DISABLE_WHEN_UNUSED = "!JSON.parse($el.dataset.useScopes).includes(scope)"
    EVERY_CAMPUS = "all"
    # Staff assigned to a campus may widen only an emergency broadcast.
    CAMPUS_STAFF_MAY_REACH_ALL = False

    campus = forms.ChoiceField(
        label="Campus",
        required=False,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    scope = forms.ChoiceField(
        label="Recipient group",
        choices=GroupSMSCampaign.Scope.choices,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    house = forms.ModelChoiceField(
        label="House",
        queryset=House.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    form = ClassYearField(
        label="Class year",
        required=False,
        choices=[("", "Choose a class year")],
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    message = forms.CharField(
        label="Message",
        max_length=500,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Write the approved message for guardians.",
            }
        ),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        own_campus = get_campus_scope(user) if user is not None else None
        houses = House.objects.order_by("display_order", "name")
        every_campus = (self.EVERY_CAMPUS, "Every campus")
        if own_campus is not None:
            houses = houses.filter(campus=own_campus)
            self.campuses = {str(own_campus.pk): own_campus}
            campus_choices = [(str(own_campus.pk), own_campus.name)]
            if self.CAMPUS_STAFF_MAY_REACH_ALL:
                campus_choices.append(every_campus)
        else:
            self.campuses = {
                str(campus.pk): campus
                for campus in Campus.objects.filter(is_active=True)
            }
            campus_choices = [every_campus] + [
                (pk, campus.name) for pk, campus in self.campuses.items()
            ]
        self.fields["campus"].choices = campus_choices
        self.show_campus = bool(self.campuses)
        self.fields["house"].queryset = houses
        self.fields["form"].choices = _available_form_choices()
        scopes = GroupSMSCampaign.Scope
        configuration = SchoolConfiguration.get_solo()
        if not configuration.has_secondary_levels:
            offered = (scopes.FORM, scopes.ALL_STUDENTS)
        elif configuration.has_basic_levels:
            offered = scopes
        else:
            offered = [group for group in scopes if group != scopes.ALL_STUDENTS]
        self.fields["scope"].choices = [
            (group.value, group.label) for group in offered
        ]
        self.fields["scope"].widget.attrs["x-model"] = "scope"
        scope = self.initial_scope()
        for name, group_scopes in self.SCOPE_FIELDS.items():
            widget = self.fields[name].widget
            widget.attrs["class"] += " disabled:cursor-not-allowed disabled:opacity-60"
            widget.attrs["data-use-scopes"] = json.dumps(list(group_scopes))
            widget.attrs[":disabled"] = self.DISABLE_WHEN_UNUSED
            if scope not in group_scopes:
                widget.attrs["disabled"] = "disabled"

    def initial_scope(self):
        """The recipient group this rendered form starts on."""
        if self.is_bound:
            return self.data.get(self.add_prefix("scope"), "")
        return str(self.fields["scope"].choices[0][0])

    def clean(self):
        cleaned = super().clean()
        scope = cleaned.get("scope")
        house = cleaned.get("house")
        form_number = (cleaned.get("form") or "").strip()
        form_scopes = (
            GroupSMSCampaign.Scope.FORM,
            GroupSMSCampaign.Scope.FORM_IN_HOUSE,
        )
        if scope in (
            GroupSMSCampaign.Scope.HOUSE,
            GroupSMSCampaign.Scope.FORM_IN_HOUSE,
        ) and not house:
            self.add_error("house", "Choose a house for this recipient group.")
        if scope in form_scopes and not form_number:
            self.add_error("form", "Choose a class year for this recipient group.")
        # Only the fields the chosen group can use survive, so a selection left
        # over from the previous group cannot silently narrow who is messaged.
        if scope in (
            GroupSMSCampaign.Scope.ALL_BOARDERS,
            GroupSMSCampaign.Scope.ALL_STUDENTS,
        ):
            cleaned["house"] = None
            cleaned["form"] = ""
        elif scope == GroupSMSCampaign.Scope.HOUSE:
            cleaned["form"] = ""
        elif scope == GroupSMSCampaign.Scope.FORM:
            cleaned["house"] = None
        if scope in form_scopes:
            cleaned["form"] = form_number
        cleaned["message"] = (cleaned.get("message") or "").strip()
        # An omitted campus means the first choice: a campus user's own campus.
        if "campus" in cleaned:
            choice = cleaned["campus"] or self.fields["campus"].choices[0][0]
            cleaned["every_campus"] = choice == self.EVERY_CAMPUS
            cleaned["campus"] = self.campuses.get(choice)
        return cleaned


class EmergencySMSForm(GroupSMSForm):
    """The break-glass broadcast: the same group, plus a mandatory reason."""

    CAMPUS_STAFF_MAY_REACH_ALL = True

    reason = forms.CharField(
        label="Why this cannot wait for a second approver",
        max_length=240,
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "class": _TEXTAREA_CLASS,
                "placeholder": "What happened, and who told you.",
            }
        ),
    )


class SMSOptOutForm(forms.Form):
    """Records a guardian's request to stop SMS on the D6 register."""

    guardian = forms.ModelChoiceField(
        label="Guardian",
        queryset=Guardian.objects.none(),
        required=False,
        empty_label="Select a guardian",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    phone_number = forms.CharField(
        label="Phone number",
        max_length=17,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "0240000000 or +233240000000",
            }
        ),
    )
    reason = forms.CharField(
        label="Why is this number silenced?",
        max_length=240,
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["guardian"].queryset = Guardian.objects.filter(
            Q(dependents__status__in=(
                Student.EnrollmentStatus.ENROLLED,
                Student.EnrollmentStatus.APPROVED,
                Student.EnrollmentStatus.IN_PROGRESS,
            ))
            | Q(secondary_dependents__status__in=(
                Student.EnrollmentStatus.ENROLLED,
                Student.EnrollmentStatus.APPROVED,
                Student.EnrollmentStatus.IN_PROGRESS,
            ))
        ).distinct().order_by("full_name")

    def clean(self):
        cleaned = super().clean()
        guardian = cleaned.get("guardian")
        raw_phone_number = (cleaned.get("phone_number") or "").strip()

        if guardian is not None:
            if not guardian_has_active_student_link(guardian):
                self.add_error(
                    "guardian",
                    "Only guardians linked to active students can be added to the SMS opt-out register.",
                )
            cleaned["phone_number"] = normalize_phone_number(guardian.phone_number)
            return cleaned

        if not raw_phone_number:
            self.add_error(
                "guardian",
                "Select a guardian whose active student is still enrolled.",
            )
            return cleaned

        normalized = normalize_phone_number(raw_phone_number)
        if not normalized:
            self.add_error(
                "phone_number",
                "Enter a valid phone number in Ghana or international format.",
            )
            return cleaned
        linked_guardian = Guardian.objects.filter(
            Q(phone_number=normalized) | Q(alt_phone_number=normalized)
        ).first()
        if linked_guardian and not guardian_has_active_student_link(linked_guardian):
            self.add_error(
                "guardian",
                "This guardian is linked to a phased-out student and cannot be added to the SMS opt-out register.",
            )
        cleaned["phone_number"] = normalized
        return cleaned


class ScheduledReportEmailForm(forms.Form):
    report_type = forms.ChoiceField(
        label="Report",
        choices=ScheduledReportEmail.ReportType.choices,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    frequency = forms.ChoiceField(
        choices=ScheduledReportEmail.Frequency.choices,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    weekday = forms.ChoiceField(
        choices=(("", "Select a weekday"),)
        + tuple(ScheduledReportEmail.Weekday.choices),
        required=False,
        initial=ScheduledReportEmail.Weekday.MONDAY,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    send_at = forms.TimeField(
        label="Delivery time",
        initial="07:00",
        input_formats=["%H:%M"],
        widget=forms.TimeInput(
            format="%H:%M",
            attrs={"type": "time", "class": _INPUT_CLASS},
        ),
    )
    file_format = forms.ChoiceField(
        label="Attachment format",
        choices=ScheduledReportEmail.FileFormat.choices,
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            from core.permissions import can_access_report_type

            self.fields["report_type"].choices = tuple(
                choice
                for choice in self.fields["report_type"].choices
                if can_access_report_type(user, choice[0])
            )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get(
            "frequency"
        ) == ScheduledReportEmail.Frequency.WEEKLY and not cleaned.get("weekday"):
            self.add_error("weekday", "Choose a weekday for weekly delivery.")
        if cleaned.get("frequency") == ScheduledReportEmail.Frequency.DAILY:
            cleaned["weekday"] = ScheduledReportEmail.Weekday.MONDAY
        return cleaned


class WhatsAppHelpTopicForm(forms.ModelForm):
    """Configuration Hub form for school pre-defined WhatsApp help topics."""

    class Meta:
        model = WhatsAppHelpTopic
        fields = (
            "title",
            "short_description",
            "answer_text",
            "display_order",
            "requires_verified_guardian",
            "is_active",
        )
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": _INPUT_CLASS,
                    "maxlength": 24,
                    "placeholder": "e.g. Visiting Days & Hours",
                }
            ),
            "short_description": forms.TextInput(
                attrs={
                    "class": _INPUT_CLASS,
                    "maxlength": 72,
                    "placeholder": "Short subtitle shown in WhatsApp list",
                }
            ),
            "answer_text": forms.Textarea(
                attrs={
                    "class": _TEXTAREA_CLASS,
                    "rows": 4,
                    "placeholder": "Pre-defined answer sent to parents when selected.",
                }
            ),
            "display_order": forms.NumberInput(
                attrs={"class": _INPUT_CLASS, "min": 1, "max": 999}
            ),
            "requires_verified_guardian": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
            "is_active": forms.CheckboxInput(
                attrs={"class": "h-4 w-4 rounded border-slate-300"}
            ),
        }
        labels = {
            "title": "Question / menu title",
            "short_description": "Short subtitle",
            "answer_text": "Pre-defined answer",
            "display_order": "Menu order",
            "requires_verified_guardian": "Verified parents only",
            "is_active": "Active in WhatsApp menu",
        }


class WhatsAppStaffReplyForm(forms.Form):
    """Manual staff reply form used in the WhatsApp Help Inbox."""

    message = forms.CharField(
        max_length=2000,
        label="Reply message",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Type your reply to the parent or guardian...",
            }
        ),
    )


class WhatsAppWelcomeForm(forms.Form):
    """Greeting shown at the top of the WhatsApp parent help menu."""

    # Meta allows 1,024 characters in a menu; the rest is left for the notes
    # the menu adds below the greeting.
    welcome_message = forms.CharField(
        max_length=600,
        required=False,
        label="Welcome message",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "class": _TEXTAREA_CLASS,
                "placeholder": "Leave blank to use the standard greeting.",
            }
        ),
        error_messages={
            "max_length": "Keep the welcome message to 600 characters or fewer."
        },
    )


# ==============================================================================
# CURRICULUM, GOVERNANCE, TIMETABLE & TEACHING/LEARNING FORMS
# ==============================================================================


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ("name", "code", "head", "programmes", "description")
        widgets = {
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "head": forms.Select(attrs={"class": _INPUT_CLASS}),
            "programmes": forms.SelectMultiple(attrs={"class": _INPUT_CLASS, "size": "4"}),
            "description": forms.Textarea(attrs={"class": _TEXTAREA_CLASS, "rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["head"].queryset = get_hod_eligible_profiles_queryset()
        configuration = SchoolConfiguration.get_solo()
        unused = []
        if not configuration.has_secondary_levels:
            unused.append("programmes")
        if not configuration.has_subject_departments:
            unused.append("head")
        for name in unused:
            # The setup page leaves these out, so keep what is saved already.
            if self.is_bound and self.add_prefix(name) not in self.data:
                self.fields[name].disabled = True

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip().upper()
        if code:
            qs = Department.objects.filter(code__iexact=code)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError("A department with this code already exists.")
        return code


def _resolve_form_max_weekly_slots(
    *,
    max_weekly_slots=None,
    academic_year=None,
    default: int = 5,
) -> int:
    if max_weekly_slots is not None:
        return max(1, min(12, int(max_weekly_slots)))
    qs = TimeTable.objects.all()
    if academic_year is not None:
        year_pk = getattr(academic_year, "pk", academic_year)
        configured = (
            qs.filter(academic_year_id=year_pk)
            .values_list("max_weekly_slots_per_subject", flat=True)
            .first()
        )
        if configured is not None:
            return max(1, min(12, int(configured)))
    configured = (
        qs.filter(academic_year__is_current=True)
        .values_list("max_weekly_slots_per_subject", flat=True)
        .first()
    )
    if configured is not None:
        return max(1, min(12, int(configured)))
    return default


class SubjectForm(forms.ModelForm):
    default_weekly_slots = forms.IntegerField(
        min_value=1,
        max_value=12,
        widget=forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1, "max": 5}),
    )

    def __init__(self, *args, max_weekly_slots=None, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_weekly_slots = _resolve_form_max_weekly_slots(
            max_weekly_slots=max_weekly_slots,
            academic_year=academic_year,
        )
        self.fields["default_weekly_slots"].widget.attrs["max"] = self.max_weekly_slots

    def clean_default_weekly_slots(self):
        val = self.cleaned_data.get("default_weekly_slots")
        if val is not None and val > self.max_weekly_slots:
            raise ValidationError(
                f"Default weekly periods cannot exceed the configured maximum of {self.max_weekly_slots} per week."
            )
        return val

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip().upper()
        if code:
            qs = Subject.objects.filter(code__iexact=code)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError("A subject with this code already exists.")
        return code

    class Meta:
        model = Subject
        fields = (
            "name",
            "short_name",
            "code",
            "category",
            "department",
            "programmes",
            "default_weekly_slots",
            "is_double_period_preferred",
            "split_strategy",
            "alternative_group",
            "is_examinable",
        )
        widgets = {
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "short_name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "category": forms.Select(attrs={"class": _INPUT_CLASS}),
            "department": forms.Select(attrs={"class": _INPUT_CLASS}),
            "programmes": forms.SelectMultiple(attrs={"class": _INPUT_CLASS, "size": "4"}),
            "split_strategy": forms.Select(attrs={"class": _INPUT_CLASS}),
            "alternative_group": forms.TextInput(attrs={"class": _INPUT_CLASS}),
        }


class BulkClassGroupGeneratorForm(forms.Form):
    """
    Generate single-division (`2AS`, `3B`) or multi-division (`2A1`..`2A10`, `3Sc1`..`3Sc2`)
    ClassGroups for a Programme across selected form levels.
    """

    FORM_LEVEL_CHOICES = (
        ("1", "Form 1 (SHS 1)"),
        ("2", "Form 2 (SHS 2)"),
        ("3", "Form 3 (SHS 3)"),
    )

    programme = forms.ModelChoiceField(
        queryset=Programme.objects.order_by("name"),
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    form_levels = forms.MultipleChoiceField(
        choices=FORM_LEVEL_CHOICES,
        initial=["1", "2", "3"],
        widget=forms.CheckboxSelectMultiple,
    )
    divisions_count = forms.IntegerField(
        min_value=1,
        max_value=30,
        initial=1,
        widget=forms.NumberInput(attrs={"class": _INPUT_CLASS}),
        help_text="When set to 1, generates single-division names without a trailing 1 (e.g., 2AS, 3B). When > 1, generates numbered divisions (e.g., 2A1..2A10).",
    )
    short_code_override = forms.CharField(
        max_length=12,
        required=False,
        widget=forms.TextInput(attrs={"class": _INPUT_CLASS}),
        help_text="Optional short code override if different from Programme.code.",
    )

    def clean(self):
        cleaned = super().clean()
        programme = cleaned.get("programme")
        override = (cleaned.get("short_code_override") or "").strip()
        effective_code = override or (getattr(programme, "code", "") or "").strip()
        if programme and not effective_code:
            self.add_error(
                "short_code_override",
                "Enter a Short Code Override because this programme does not have a short code yet.",
            )
        return cleaned


class FormMasterAssignmentForm(forms.ModelForm):
    class Meta:
        model = FormMasterAssignment
        fields = ("academic_year", "class_group", "teacher", "is_active", "notes")
        widgets = {
            "academic_year": forms.Select(attrs={"class": _INPUT_CLASS}),
            "class_group": forms.Select(attrs={"class": _INPUT_CLASS}),
            "teacher": forms.Select(attrs={"class": _INPUT_CLASS}),
            "notes": forms.TextInput(attrs={"class": _INPUT_CLASS}),
        }


class TimeTableForm(forms.ModelForm):
    class Meta:
        model = TimeTable
        fields = (
            "academic_year",
            "academic_term",
            "title",
            "subtitle",
            "footer_note",
            "signatory_label",
            "lessons_start_time",
            "lessons_end_time",
            "period_duration_minutes",
            "max_weekly_slots_per_subject",
            "breaks_config",
            "include_bookends",
            "morning_prep_start",
            "morning_prep_label",
            "closing_duration_minutes",
            "closing_label",
            "planned_generation_date",
            "allocation_lead_days",
            "preference_window_open",
            "preference_deadline",
            "status",
        )
        widgets = {
            "academic_year": forms.Select(attrs={"class": _INPUT_CLASS}),
            "academic_term": forms.Select(attrs={"class": _INPUT_CLASS}),
            "title": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "subtitle": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "footer_note": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "signatory_label": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "lessons_start_time": forms.TimeInput(attrs={"class": _INPUT_CLASS, "type": "time"}),
            "lessons_end_time": forms.TimeInput(attrs={"class": _INPUT_CLASS, "type": "time"}),
            "period_duration_minutes": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 20, "max": 180}),
            "max_weekly_slots_per_subject": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1, "max": 12}),
            "morning_prep_start": forms.TimeInput(attrs={"class": _INPUT_CLASS, "type": "time"}),
            "morning_prep_label": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "closing_duration_minutes": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 10, "max": 180}),
            "closing_label": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "planned_generation_date": forms.DateInput(attrs={"class": _INPUT_CLASS, "type": "date"}),
            "allocation_lead_days": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1, "max": 60}),
            "preference_deadline": forms.DateInput(attrs={"class": _INPUT_CLASS, "type": "date"}),
            "status": forms.Select(attrs={"class": _INPUT_CLASS}),
        }


class TimeSlotForm(forms.ModelForm):
    class Meta:
        model = TimeSlot
        fields = ("timetable", "order", "label", "start", "end", "type")
        widgets = {
            "timetable": forms.Select(attrs={"class": _INPUT_CLASS}),
            "order": forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1}),
            "label": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "start": forms.TimeInput(attrs={"class": _INPUT_CLASS, "type": "time"}),
            "end": forms.TimeInput(attrs={"class": _INPUT_CLASS, "type": "time"}),
            "type": forms.Select(attrs={"class": _INPUT_CLASS}),
        }


class SubjectAllocationForm(forms.ModelForm):
    required_slots = forms.IntegerField(
        min_value=1,
        max_value=12,
        widget=forms.NumberInput(attrs={"class": _INPUT_CLASS, "min": 1, "max": 5}),
    )

    def __init__(self, *args, max_weekly_slots=None, **kwargs):
        super().__init__(*args, **kwargs)
        year_hint = (
            self.data.get("academic_year")
            if self.is_bound
            else (
                self.initial.get("academic_year")
                or getattr(self.instance, "academic_year_id", None)
            )
        )
        self.max_weekly_slots = _resolve_form_max_weekly_slots(
            max_weekly_slots=max_weekly_slots,
            academic_year=year_hint,
        )
        self.fields["required_slots"].widget.attrs["max"] = self.max_weekly_slots
        enabled_levels = SchoolConfiguration.get_solo().enabled_levels
        self.fields["form"].choices = [("", "---------")] + [
            (year.value, year.label)
            for year in ClassYear
            if year.cohort[0] in enabled_levels or year.value == self.instance.form
        ]

    def clean_required_slots(self):
        val = self.cleaned_data.get("required_slots")
        if val is not None and val > self.max_weekly_slots:
            raise ValidationError(
                f"Weekly subject periods cannot exceed the configured maximum of {self.max_weekly_slots} per week."
            )
        return val

    class Meta:
        model = SubjectAllocation
        fields = (
            "academic_year",
            "subject",
            "form",
            "required_slots",
            "split_strategy_override",
        )
        widgets = {
            "academic_year": forms.Select(attrs={"class": _INPUT_CLASS}),
            "subject": forms.Select(attrs={"class": _INPUT_CLASS}),
            "form": forms.Select(attrs={"class": _INPUT_CLASS}),
            "split_strategy_override": forms.Select(attrs={"class": _INPUT_CLASS}),
        }


class ParallelSubjectGroupForm(forms.ModelForm):
    class Meta:
        model = ParallelSubjectGroup
        fields = ("academic_year", "class_group", "name", "subjects")
        widgets = {
            "academic_year": forms.Select(attrs={"class": _INPUT_CLASS}),
            "class_group": forms.Select(attrs={"class": _INPUT_CLASS}),
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "subjects": forms.SelectMultiple(attrs={"class": _INPUT_CLASS, "size": "4"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["class_group"].queryset = filter_queryset_by_campus(
                user, self.fields["class_group"].queryset
            )

    def clean(self):
        cleaned_data = super().clean()
        subjects = cleaned_data.get("subjects")
        class_group = cleaned_data.get("class_group")
        if subjects is not None and subjects.count() < 2:
            self.add_error("subjects", "A parallel group must contain at least two subjects.")
        if subjects is not None and class_group and class_group.programme_id:
            incompatible = [
                subject
                for subject in subjects
                if subject.programmes.exists()
                and not subject.programmes.filter(
                    pk=class_group.programme_id
                ).exists()
            ]
            if incompatible:
                self.add_error(
                    "subjects",
                    "Every selected subject must be offered by the class group's programme.",
                )
        return cleaned_data


class OtherClassSubjectForm(forms.Form):
    """Add a subject a student takes with another class."""

    student = forms.ModelChoiceField(
        queryset=Student.objects.none(),
        empty_label="Choose a student",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )
    offer = forms.ModelChoiceField(
        label="Subject and class",
        queryset=TeacherClassification.objects.none(),
        empty_label="Choose a subject",
        widget=forms.Select(attrs={"class": _INPUT_CLASS}),
    )

    def __init__(self, *args, students=(), offers=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student"].queryset = Student.objects.filter(
            pk__in=[student.pk for student in students]
        ).order_by("full_name")
        self.fields["student"].label_from_instance = lambda student: (
            f"{student.full_name} ({student.admission_no})"
        )
        self.fields["offer"].queryset = (
            TeacherClassification.objects.filter(pk__in=[offer.pk for offer in offers])
            .select_related("subject", "class_group")
            .order_by("subject__name", "class_group__name")
        )
        self.fields["offer"].label_from_instance = lambda offer: (
            f"{offer.subject.name} with {offer.class_group.name}"
        )


class TeacherClassificationForm(forms.ModelForm):
    class Meta:
        model = TeacherClassification
        fields = (
            "academic_year",
            "teacher",
            "subject",
            "class_group",
            "joint_group",
        )
        widgets = {
            "academic_year": forms.Select(attrs={"class": _INPUT_CLASS}),
            "teacher": forms.Select(attrs={"class": _INPUT_CLASS}),
            "subject": forms.Select(attrs={"class": _INPUT_CLASS}),
            "class_group": forms.Select(attrs={"class": _INPUT_CLASS}),
            "joint_group": forms.TextInput(attrs={"class": _INPUT_CLASS}),
        }


class TeacherPreferenceForm(forms.ModelForm):
    preferred_days = forms.MultipleChoiceField(
        choices=Period.Day.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Select preferred teaching days (advisory — system makes the final scheduling decision).",
    )

    class Meta:
        model = TeacherPreference
        fields = (
            "preferred_days",
            "preferred_timeslots",
            "preferred_periods",
            "notes",
        )
        widgets = {
            "preferred_timeslots": forms.SelectMultiple(attrs={"class": _INPUT_CLASS, "size": "5"}),
            "preferred_periods": forms.SelectMultiple(attrs={"class": _INPUT_CLASS, "size": "5"}),
            "notes": forms.TextInput(attrs={"class": _INPUT_CLASS}),
        }


class ReservedPeriodForm(forms.ModelForm):
    class Meta:
        model = ReservedPeriod
        fields = (
            "timetable",
            "name",
            "short_code",
            "day",
            "timeslot",
            "applies_to_level",
            "purpose",
        )
        widgets = {
            "timetable": forms.Select(attrs={"class": _INPUT_CLASS}),
            "name": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "short_code": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "day": forms.Select(attrs={"class": _INPUT_CLASS}),
            "timeslot": forms.Select(attrs={"class": _INPUT_CLASS}),
            "applies_to_level": forms.Select(attrs={"class": _INPUT_CLASS}),
            "purpose": forms.Select(attrs={"class": _INPUT_CLASS}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        enabled_levels = SchoolConfiguration.get_solo().enabled_levels
        offered = {ReservedPeriod.LevelScope.ALL, self.instance.applies_to_level}
        offered.update(enabled_levels)
        for year in ClassYear:
            level, number = year.cohort
            if level in enabled_levels:
                offered.add(f"{'P' if level == SchoolLevel.PRIMARY else level}{number}")
        self.fields["applies_to_level"].choices = [
            choice
            for choice in ReservedPeriod.LevelScope.choices
            if choice[0] in offered
        ]


class AssessmentConfigForm(forms.ModelForm):
    class Meta:
        model = Assessment
        fields = ("classwork_percentage", "exam_percentage")
        widgets = {
            "classwork_percentage": forms.NumberInput(attrs={"class": _INPUT_CLASS, "step": "0.01"}),
            "exam_percentage": forms.NumberInput(attrs={"class": _INPUT_CLASS, "step": "0.01"}),
        }


class ClassWorkForm(forms.ModelForm):
    class Meta:
        model = ClassWork
        fields = ("title", "max_score", "date_conducted")
        widgets = {
            "title": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "max_score": forms.NumberInput(attrs={"class": _INPUT_CLASS, "step": "0.01", "min": "1"}),
            "date_conducted": forms.DateInput(attrs={"class": _INPUT_CLASS, "type": "date"}),
        }


class ExaminationConfigForm(forms.ModelForm):
    class Meta:
        model = Examination
        fields = ("title", "max_score", "date_conducted")
        widgets = {
            "title": forms.TextInput(attrs={"class": _INPUT_CLASS}),
            "max_score": forms.NumberInput(attrs={"class": _INPUT_CLASS, "step": "0.01", "min": "1"}),
            "date_conducted": forms.DateInput(attrs={"class": _INPUT_CLASS, "type": "date"}),
        }

