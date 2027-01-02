import hashlib
import posixpath
import secrets
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, time as datetime_time, timedelta
from decimal import Decimal
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import (
    FileExtensionValidator,
    MaxLengthValidator,
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
)
from django.utils import timezone
from django.utils.functional import cached_property
from django.conf import settings
from django.core.cache import cache
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver
from PIL import Image, UnidentifiedImageError
from django_pgschemas.schema import get_current_schema
from schoolsystem.cache import (
    cache_delete_now_and_on_commit,
    cache_set_on_commit,
    get_active_schema_name,
)
from .storage import PrivateStudentPhotoStorage

MAX_STUDENT_PHOTO_SIZE = 5 * 1024 * 1024
MAX_STUDENT_PHOTO_PIXELS = 25_000_000
ROLL_CALL_SESSION_TIMEOUT = timedelta(hours=1)

REFERENCE_ATTEMPTS = 8

STUDENT_ID_LAYOUT_CHOICES = (
    ("classic", "Classic"),
    ("crest", "Crest"),
    ("modern", "Modern"),
    ("heritage", "Heritage"),
    ("ocean", "Ocean"),
)

class SchoolLevel(models.TextChoices):
    KG = "KG", "Kindergarten"
    PRIMARY = "PRIMARY", "Primary"
    JHS = "JHS", "Junior High School"
    SHS = "SHS", "Senior High School"
    SHTS = "SHTS", "Senior High Technical School"


SCHOOL_LEVEL_GRADE_BOUNDS = {
    SchoolLevel.KG: (1, 2),
    SchoolLevel.PRIMARY: (1, 6),
    SchoolLevel.JHS: (1, 3),
    SchoolLevel.SHS: (1, 3),
    SchoolLevel.SHTS: (1, 3),
}
BASIC_SCHOOL_LEVELS = frozenset({SchoolLevel.KG, SchoolLevel.PRIMARY, SchoolLevel.JHS})
SECONDARY_SCHOOL_LEVELS = frozenset({SchoolLevel.SHS, SchoolLevel.SHTS})
INDEX_NUMBER_NEEDED = "SHS and SHTS students need an index number."
SCHOOL_RESIDENCY_MODES = (
    ("day", "Day"),
    ("boarding", "Boarding"),
    ("mixed", "Mixed"),
)
SCHOOL_LEVEL_ORDER = tuple(SchoolLevel.values)


class ClassYear(models.TextChoices):
    """One year of one school level, as stored on messages and weekly periods.

    SHS keeps 1, 2 and 3, which saved rows and API clients already use.
    """

    KG_1 = "KG1", "KG 1"
    KG_2 = "KG2", "KG 2"
    PRIMARY_1 = "P1", "Primary 1"
    PRIMARY_2 = "P2", "Primary 2"
    PRIMARY_3 = "P3", "Primary 3"
    PRIMARY_4 = "P4", "Primary 4"
    PRIMARY_5 = "P5", "Primary 5"
    PRIMARY_6 = "P6", "Primary 6"
    JHS_1 = "JHS1", "JHS 1"
    JHS_2 = "JHS2", "JHS 2"
    JHS_3 = "JHS3", "JHS 3"
    SHS_1 = "1", "SHS 1"
    SHS_2 = "2", "SHS 2"
    SHS_3 = "3", "SHS 3"
    SHTS_1 = "SHTS1", "SHTS 1"
    SHTS_2 = "SHTS2", "SHTS 2"
    SHTS_3 = "SHTS3", "SHTS 3"

    @classmethod
    def parse(cls, value):
        """Return the year for a stored value or a cohort code such as SHS2."""
        value = str(value or "").strip().upper()
        if value in {"SHS1", "SHS2", "SHS3"}:
            value = value[-1]
        return cls(value) if value in cls.values else None

    @property
    def cohort(self):
        """The matching (school level, grade number)."""
        level = {"": "SHS", "P": "PRIMARY"}.get(self.value[:-1], self.value[:-1])
        return level, int(self.value[-1])


def default_enabled_school_levels():
    return [SchoolLevel.SHS]


def default_exeat_allowed_start_hour():
    return getattr(settings, "EXEAT_ALLOWED_START_HOUR", 5)


def default_exeat_allowed_end_hour():
    return getattr(settings, "EXEAT_ALLOWED_END_HOUR", 18)


def default_gate_departure_grace_minutes():
    return getattr(settings, "GATE_DEPARTURE_GRACE_MINUTES", 30)


def normalize_enabled_school_levels(levels):
    if not isinstance(levels, (list, tuple)):
        raise ValidationError({"enabled_levels": "Choose one or more valid school levels."})
    normalized = []
    for level in levels:
        value = str(level).strip().upper()
        if value not in SchoolLevel.values:
            raise ValidationError({"enabled_levels": f"Unknown school level: {level}."})
        if value not in normalized:
            normalized.append(value)
    if not normalized:
        raise ValidationError({"enabled_levels": "Choose at least one school level."})
    return [level for level in SCHOOL_LEVEL_ORDER if level in normalized]


def format_level_cohort_code(school_level, grade_number=None):
    if school_level not in SchoolLevel.values:
        return ""
    if grade_number is None:
        return school_level
    bounds = SCHOOL_LEVEL_GRADE_BOUNDS.get(school_level)
    if bounds is None or not bounds[0] <= grade_number <= bounds[1]:
        return ""
    prefix = {
        SchoolLevel.KG: "KG",
        SchoolLevel.PRIMARY: "P",
        SchoolLevel.JHS: "JHS",
        SchoolLevel.SHS: "SHS",
        SchoolLevel.SHTS: "SHTS",
    }[school_level]
    return f"{prefix}{grade_number}"


def _invalidate_header_alerts_version():
    schema = get_active_schema_name()
    version_key = f"header_alerts_ver:{schema}"
    try:
        cache.incr(version_key)
    except ValueError:
        cache.set(version_key, 1, timeout=None)


def _reference_token():
    """Random tail for generated institutional references (48 bits of entropy)."""
    return secrets.token_hex(6).upper()


def _unique_reference(model, field_name, prefix):
    """Return a dated reference that no existing row already holds."""
    date_str = timezone.now().strftime("%Y%m%d")
    for _ in range(REFERENCE_ATTEMPTS):
        candidate = f"{prefix}-{date_str}-{_reference_token()}"
        if not model.objects.filter(**{field_name: candidate}).exists():
            return candidate
    raise ValidationError(
        {field_name: "Could not generate a unique reference. Please retry."}
    )


def _actor_name(actor):
    if actor is None:
        return ""
    full_name = (getattr(actor, "full_name", "") or "").strip()
    if full_name:
        return full_name
    first_name = (getattr(actor, "first_name", "") or "").strip()
    last_name = (getattr(actor, "last_name", "") or "").strip()
    return " ".join(part for part in (first_name, last_name) if part) or getattr(
        actor, "username", ""
    )


def _actor_display(actor, name_snapshot):
    return _actor_name(actor) or name_snapshot or "—"


def _stamp_actor_name(instance, actor_field, snapshot_field, kwargs, *, refresh=False):
    if not getattr(instance, f"{actor_field}_id"):
        return
    if not refresh and getattr(instance, snapshot_field):
        return
    name = _actor_name(getattr(instance, actor_field))
    if not name:
        return
    setattr(instance, snapshot_field, name)
    if kwargs.get("update_fields") is not None:
        kwargs["update_fields"] = {*kwargs["update_fields"], snapshot_field}


def tenant_upload_path(directory, filename):
    if settings.TENANCY_ENABLED:
        schema = get_current_schema()
        schema_name = getattr(schema, "schema_name", None) if schema else None
        if schema_name and schema_name != "public":
            directory = posixpath.join("tenants", schema_name, directory)
    return posixpath.join(directory, filename)


def student_photo_upload_to(instance, filename):
    directory = timezone.now().strftime("students/photos/%Y/%m")
    return tenant_upload_path(directory, filename)


def parent_conversation_attachment_upload_to(instance, filename):
    directory = timezone.now().strftime("parent_conversations/%Y/%m")
    return tenant_upload_path(directory, filename)


def school_logo_upload_to(instance, filename):
    return tenant_upload_path("school/logos", filename)


def validate_student_photo(photo):
    if getattr(photo, "_is_photo_validated", False):
        return
    if photo.size > MAX_STUDENT_PHOTO_SIZE:
        raise ValidationError("Student photos must be 5 MB or smaller.")
    try:
        with Image.open(photo) as image:
            image_format = image.format
            if image.width * image.height > MAX_STUDENT_PHOTO_PIXELS:
                raise ValidationError(
                    "Student photos must be 25 megapixels or smaller."
                )
            image.verify()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:
        raise ValidationError("Upload a valid JPEG or PNG image.") from error
    finally:
        photo.seek(0)
    if image_format not in {"JPEG", "PNG"}:
        raise ValidationError("Student photos must be JPEG or PNG images.")
    try:
        setattr(photo, "_is_photo_validated", True)
    except Exception:
        pass


class BaseModel(models.Model):
    """Abstract base model providing UUID primary keys and timestamp fields."""

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        help_text="Unique identifier generated automatically.",
    )
    created_at = models.DateTimeField(
        auto_now_add=True, help_text="Timestamp when this record was created."
    )
    updated_at = models.DateTimeField(
        auto_now=True, help_text="Timestamp when this record was last modified."
    )

    class Meta:
        abstract = True


class AcademicYear(BaseModel):
    """
    Academic Year tracking (e.g., 2025/2026 Academic Year).
    The 'name' field is automatically generated from start_date.year and end_date.year.
    """

    name = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        editable=False,
        help_text="Auto-generated from start and end years.",
    )
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(
        default=False, help_text="Set as active academic year."
    )
    students_phased_out_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the year-end rollover ran for this academic year.",
    )

    class Meta:
        ordering = ["-start_date"]
        verbose_name = "Academic Year"
        verbose_name_plural = "Academic Years"
        constraints = [
            models.UniqueConstraint(
                fields=["is_current"],
                condition=models.Q(is_current=True),
                name="unique_current_academic_year",
            )
        ]

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({"end_date": "End date must be after start date."})

    def save(self, *args, **kwargs):
        # Auto-generate name from start_date and end_date years
        if self.start_date and self.end_date:
            start_year = self.start_date.year
            end_year = self.end_date.year

            if start_year == end_year:
                self.name = f"{start_year} Academic Year"
            else:
                self.name = f"{start_year}/{end_year} Academic Year"

        # Serialize activation when an existing current year can be locked;
        # the conditional database constraint also covers the no-current race.
        if self.is_current:
            with transaction.atomic():
                AcademicYear.objects.select_for_update().filter(
                    is_current=True
                ).exclude(pk=self.pk).update(is_current=False)
                self.full_clean()
                super().save(*args, **kwargs)
            return

        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name or "New Academic Year"


class AcademicTerm(BaseModel):
    """Academic Term / Semester tracking supporting Double Track and Single Track schedules."""

    class TermChoice(models.TextChoices):
        # Standard Trimester Terms
        TERM_1 = "1", "Term 1"
        TERM_2 = "2", "Term 2"
        TERM_3 = "3", "Term 3"
        # GES Double Track / Transitional Semesters
        SEM_1 = "SEM1", "Semester 1"
        SEM_2 = "SEM2", "Semester 2"

    class LevelChoice(models.TextChoices):
        ALL = "ALL", "All Forms (Single Track)"
        KG = "KG", "Kindergarten"
        KG_1 = "KG1", "KG 1"
        KG_2 = "KG2", "KG 2"
        PRIMARY = "PRIMARY", "Primary"
        PRIMARY_1 = "P1", "Primary 1"
        PRIMARY_2 = "P2", "Primary 2"
        PRIMARY_3 = "P3", "Primary 3"
        PRIMARY_4 = "P4", "Primary 4"
        PRIMARY_5 = "P5", "Primary 5"
        PRIMARY_6 = "P6", "Primary 6"
        JHS = "JHS", "Junior High School"
        JHS_1 = "JHS1", "JHS 1"
        JHS_2 = "JHS2", "JHS 2"
        JHS_3 = "JHS3", "JHS 3"
        SHS = "SHS", "Senior High School"
        SHS_1 = "SHS1", "SHS 1"
        SHS_2 = "SHS2", "SHS 2"
        SHS_3 = "SHS3", "SHS 3"
        SHTS = "SHTS", "Senior High Technical School"
        SHTS_1 = "SHTS1", "SHTS 1"
        SHTS_2 = "SHTS2", "SHTS 2"
        SHTS_3 = "SHTS3", "SHTS 3"

    academic_year = models.ForeignKey(
        AcademicYear, on_delete=models.CASCADE, related_name="terms"
    )
    term = models.CharField(max_length=10, choices=TermChoice.choices)
    level = models.CharField(
        max_length=10,
        choices=LevelChoice.choices,
        default=LevelChoice.ALL,
        help_text="Target form/cohort for Double Track schedules.",
    )
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(
        default=False, help_text="Designates active term/semester for this level."
    )

    class Meta:
        ordering = ["-start_date"]
        unique_together = ("academic_year", "term", "level")
        constraints = [
            models.UniqueConstraint(
                fields=["level"],
                condition=models.Q(is_current=True),
                name="unique_current_academic_term_per_level",
            )
        ]
        verbose_name = "Academic Term / Semester"
        verbose_name_plural = "Academic Terms / Semesters"

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError(
                {"end_date": "Term end date must be after start date."}
            )

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.is_current:
                from core.services.configuration import lock_academic_term_updates

                lock_academic_term_updates()
                list(
                    AcademicTerm.objects.select_for_update()
                    .filter(level=self.level)
                    .order_by("pk")
                    .values_list("pk", flat=True)
                )
                AcademicTerm.objects.filter(
                    is_current=True,
                    level=self.level,
                ).exclude(
                    pk=self.pk
                ).update(is_current=False)

            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        level_str = (
            f" [{self.get_level_display()}]"
            if self.level != self.LevelChoice.ALL
            else ""
        )
        return f"{self.academic_year.name} - {self.get_term_display()}{level_str}"


class AcademicPeriod(BaseModel):
    """Unified school calendar periods, including terms and semesters."""

    class PeriodType(models.TextChoices):
        TERM = "term", "Term"
        SEMESTER = "semester", "Semester"
        MID_TERM_BREAK = "mid_term_break", "Mid-Term Break"
        INSTRUCTIONAL = "instructional", "Instructional / Class Period"
        EXAMINATION = "examination", "Examination Period"
        HOLIDAY = "holiday", "School Holiday"
        OTHER_RESTRICTION = "other_restriction", "Other Restricted Period"

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="academic_periods",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="academic_periods",
        help_text="Leave blank when the period applies to the whole year.",
    )
    name = models.CharField(max_length=100)
    period_type = models.CharField(
        max_length=20,
        choices=PeriodType.choices,
    )
    start_date = models.DateField()
    end_date = models.DateField()
    applies_to_level = models.CharField(
        max_length=10,
        choices=AcademicTerm.LevelChoice.choices,
        default=AcademicTerm.LevelChoice.ALL,
    )
    is_active = models.BooleanField(default=True, db_index=True)
    is_current = models.BooleanField(
        default=False,
        help_text="Use this period as the current term or semester.",
    )

    class Meta:
        ordering = ["start_date", "name"]
        verbose_name = "Academic Period"
        verbose_name_plural = "Academic Periods"
        indexes = [
            models.Index(fields=["period_type", "start_date", "end_date"]),
        ]

    def clean(self):
        super().clean()
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": "Period end date must be on or after its start date."}
            )
        if self.academic_year_id and self.start_date and self.end_date:
            year = self.academic_year
            if self.start_date < year.start_date or self.end_date > year.end_date:
                raise ValidationError(
                    "Period dates must fall within the selected academic year."
                )
        if (
            self.pk is None
            and self.period_type in {self.PeriodType.TERM, self.PeriodType.SEMESTER}
            and AcademicPeriod.objects.filter(
                academic_year=self.academic_year,
                period_type=self.period_type,
                name__iexact=self.name,
                applies_to_level=self.applies_to_level,
            ).exists()
        ):
            raise ValidationError(
                {"name": "A period with this name and type already exists for this year and level."}
            )
        if (
            self.period_type in {self.PeriodType.TERM, self.PeriodType.SEMESTER}
            and self.is_current
            and AcademicPeriod.objects.filter(
                applies_to_level=self.applies_to_level,
                period_type__in=[self.PeriodType.TERM, self.PeriodType.SEMESTER],
                is_current=True,
            ).exclude(pk=self.pk).exists()
        ):
            raise ValidationError(
                {"is_current": "Another term or semester is already current for this school level."}
            )

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if (
                self.period_type in {self.PeriodType.TERM, self.PeriodType.SEMESTER}
                and self.is_current
            ):
                AcademicPeriod.objects.select_for_update().filter(
                    applies_to_level=self.applies_to_level,
                    period_type__in=[self.PeriodType.TERM, self.PeriodType.SEMESTER],
                    is_current=True,
                ).exclude(pk=self.pk).update(is_current=False)
            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.get_period_type_display()})"


class ExeatCategory(BaseModel):
    """Configurable exeat category and restricted-period policy."""

    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    legacy_exeat_type = models.CharField(
        max_length=20,
        blank=True,
        help_text="Optional legacy Exeat.exeat_type value to map to this category.",
    )
    allows_restricted_override = models.BooleanField(
        default=False,
        help_text="If enabled, the category may use an authorized exception.",
    )
    required_confirmation_roles = models.JSONField(
        default=list,
        blank=True,
        help_text="Configured staff confirmation roles or labels required for exceptions.",
    )
    maximum_duration_hours = models.PositiveIntegerField(
        default=72,
        help_text="Maximum requested duration for this category.",
    )
    guardian_consent_required = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Exeat Category"
        verbose_name_plural = "Exeat Categories"

    def __str__(self):
        return self.name


class Programme(BaseModel):
    """Academic programmes offered in the Senior High School."""

    name = models.CharField(
        max_length=50,
        unique=True,
        help_text="Official programme name (e.g., AGRIC, GENERAL ARTS, GENERAL SCIENCE).",
    )
    code = models.CharField(
        max_length=15,
        unique=True,
        blank=True,
        null=True,
        help_text="Optional short code for reporting (e.g., GART, GSCI).",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class House(BaseModel):
    """A school-defined boarding house."""

    name = models.CharField(
        max_length=50, help_text="House name (e.g., Red House, Blue House)."
    )
    display_order = models.PositiveSmallIntegerField(
        default=0,
        help_text="Optional ordering for house lists. Houses with the same value are sorted by name.",
    )
    motto = models.CharField(max_length=150, blank=True, null=True)
    campus = models.ForeignKey(
        "Campus",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="houses",
    )

    class Meta:
        ordering = ["display_order", "name"]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        cache_delete_now_and_on_commit(f"sidebar_houses:{get_active_schema_name()}")

    def __str__(self):
        return self.name


class Dormitory(BaseModel):
    """Physical Boarding Block/Dormitory structures strictly linked to a House."""

    class GenderBlock(models.TextChoices):
        MALE = "M", "Boys Dormitory"
        FEMALE = "F", "Girls Dormitory"

    class BunkPairingStrategy(models.TextChoices):
        SENIOR_LOWER = "senior_lower", "Senior (Form 3/2) Lower · Junior (Form 1) Upper"
        SEQUENTIAL = "sequential", "Sequential (Slot 1, Slot 2, ...)"

    house = models.ForeignKey(
        House, on_delete=models.CASCADE, related_name="dormitories"
    )
    name = models.CharField(
        max_length=100, help_text="Block name (e.g., House 1 Boys Block)."
    )
    gender = models.CharField(max_length=1, choices=GenderBlock.choices)
    capacity = models.PositiveIntegerField(default=100)
    form3_per_room = models.PositiveSmallIntegerField(
        default=2,
        help_text="Target number of Form 3 (SHS 3) boarders per room.",
    )
    form2_per_room = models.PositiveSmallIntegerField(
        default=2,
        help_text="Target number of Form 2 (SHS 2) boarders per room.",
    )
    form1_per_room = models.PositiveSmallIntegerField(
        default=4,
        help_text="Target number of Form 1 (SHS 1) boarders per room.",
    )
    strict_form_quota = models.BooleanField(
        default=False,
        help_text="When enabled, rooms will not exceed per-form quotas even if vacant beds remain.",
    )
    bunk_pairing_strategy = models.CharField(
        max_length=20,
        choices=BunkPairingStrategy.choices,
        default=BunkPairingStrategy.SENIOR_LOWER,
        help_text="Default bunk slot assignment strategy during automatic placement.",
    )

    class Meta:
        ordering = ["house", "gender", "name"]
        unique_together = ("house", "gender", "name")

    def clean(self):
        super().clean()
        if self.pk:
            occupied = (
                Student.objects.exclude(status__in=Student.INACTIVE_STATUSES)
                .filter(
                    dormitory_id=self.pk,
                    residency=Student.ResidencyStatus.BOARDING,
                )
                .count()
            )
            now = timezone.now()
            exception_places = sum(
                DormitoryCapacityException.objects.filter(
                    dormitory_id=self.pk,
                    cancelled_at__isnull=True,
                    starts_at__lte=now,
                    ends_at__gte=now,
                ).values_list("additional_capacity", flat=True)
            )
            # A blank capacity is reported by the field itself.
            if (
                self.capacity is not None
                and occupied > self.capacity + exception_places
            ):
                raise ValidationError(
                    {
                        "capacity": (
                            f"Capacity cannot be lower than the {occupied} active "
                            "boarding student(s) currently assigned to this "
                            "dormitory, less any approved capacity exception."
                        )
                    }
                )

    def __str__(self):
        return f"{self.house.name} - {self.name} ({self.get_gender_display()})"

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.full_clean()
            return super().save(*args, **kwargs)
        with transaction.atomic():
            # Serialize capacity reductions with placements.  Calling full_clean
            # here is essential: admin forms already validate, but direct model
            # saves must not be able to hide active boarders by lowering capacity.
            type(self).objects.select_for_update().filter(pk=self.pk).exists()
            self.full_clean()
            return super().save(*args, **kwargs)


class DormitoryRoom(BaseModel):
    """A room inside a dormitory block with a hard boarder capacity."""

    dormitory = models.ForeignKey(
        Dormitory, on_delete=models.CASCADE, related_name="rooms"
    )
    name = models.CharField(max_length=100)
    capacity = models.PositiveSmallIntegerField(
        help_text="Maximum number of boarding students assigned to this room."
    )

    class Meta:
        ordering = ["dormitory__house", "dormitory", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["dormitory", "name"],
                name="unique_room_name_per_dormitory",
            ),
            models.CheckConstraint(
                condition=models.Q(capacity__gt=0),
                name="dormitory_room_capacity_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.pk:
            previous = (
                type(self).objects.filter(pk=self.pk).values("dormitory_id").first()
            )
            occupied = (
                Student.objects.exclude(status__in=Student.INACTIVE_STATUSES)
                .filter(
                    room_id=self.pk,
                    residency=Student.ResidencyStatus.BOARDING,
                )
                .count()
            )
            if occupied and previous and previous["dormitory_id"] != self.dormitory_id:
                raise ValidationError(
                    {
                        "dormitory": (
                            "A room with assigned boarding students cannot be "
                            "moved to another dormitory."
                        )
                    }
                )
            if self.capacity is not None and occupied > self.capacity:
                raise ValidationError(
                    {
                        "capacity": (
                            f"Capacity cannot be lower than the {occupied} "
                            "boarding student(s) currently assigned to this room."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.pk:
                # Serialize room-capacity changes with student placements.
                type(self).objects.select_for_update().filter(pk=self.pk).exists()
            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.dormitory} - {self.name}"


class DormitoryCapacityException(BaseModel):
    """Time-bound senior approval to exceed a dormitory's normal capacity."""

    dormitory = models.ForeignKey(
        Dormitory,
        on_delete=models.CASCADE,
        related_name="capacity_exceptions",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_dormitory_capacity_exceptions",
    )
    reason = models.TextField(
        help_text="Why the normal capacity cannot be maintained and what mitigation is in place."
    )
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField()
    additional_capacity = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Number of additional boarders permitted during this exception.",
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cancelled_dormitory_capacity_exceptions",
    )

    class Meta:
        ordering = ["-starts_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(additional_capacity__gt=0),
                name="dormitory_capacity_exception_positive",
            )
        ]
        verbose_name = "Dormitory Capacity Exception"
        verbose_name_plural = "Dormitory Capacity Exceptions"

    def clean(self):
        super().clean()
        if not (self.reason or "").strip():
            raise ValidationError(
                {"reason": "Record the reason for the capacity exception."}
            )
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError(
                {"ends_at": "The exception must end after it starts."}
            )
        if self.starts_at and self.ends_at:
            if self.ends_at - self.starts_at > timedelta(days=7):
                raise ValidationError(
                    {
                        "ends_at": (
                            "A single capacity exception cannot exceed seven days. "
                            "Create a new, reviewed exception for a longer period."
                        )
                    }
                )
        if (
            self.dormitory_id
            and self.starts_at
            and self.ends_at
            and not self.cancelled_at
        ):
            overlapping = DormitoryCapacityException.objects.filter(
                dormitory_id=self.dormitory_id,
                cancelled_at__isnull=True,
                starts_at__lt=self.ends_at,
                ends_at__gt=self.starts_at,
            )
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError(
                    {
                        "starts_at": (
                            "This dormitory already has an overlapping capacity "
                            "exception. Cancel it or wait for it to expire before "
                            "creating another."
                        )
                    }
                )
        if not self.approved_by_id and not self.cancelled_at:
            raise ValidationError(
                {
                    "approved_by": "A senior approver is required for a capacity exception."
                }
            )
        if self.approved_by_id and not self.cancelled_at:
            profile = get_user_profile(self.approved_by)
            # One an administrator approved before the school named a Headmaster
            # stays valid, so only a new one is held to the current rule (D36).
            if profile is None or not (
                (profile.has_final_say if self._state.adding else profile.is_admin)
                or profile.is_domestic_head
            ):
                raise ValidationError(
                    {
                        "approved_by": (
                            "Only the Headmaster or Assistant Headmaster (Domestic) may "
                            "approve a dormitory capacity exception."
                        )
                    }
                )
            if (
                self._state.adding
                and not profile.has_final_say
                and self.starts_at
                and self.ends_at
                and self._run_length() > timedelta(days=7)
            ):
                from core.services.headmaster import final_approver_name

                raise ValidationError(
                    {
                        "ends_at": (
                            "This would keep extra beds in this dormitory for more "
                            "than seven days in total. Only "
                            f"{final_approver_name()} can approve that."
                        )
                    }
                )

    def _run_length(self):
        """Total time this and the exceptions around it allow extra beds (D37).

        A break of seven days or more ends the run, so a shorter one cannot be
        used to start the count again.
        """
        week = timedelta(days=7)
        others = DormitoryCapacityException.objects.filter(
            dormitory_id=self.dormitory_id, cancelled_at__isnull=True
        ).exclude(pk=self.pk)
        total = self.ends_at - self.starts_at
        start, end = self.starts_at, self.ends_at
        for starts_at, ends_at in (
            others.filter(ends_at__lte=self.starts_at)
            .order_by("-ends_at")
            .values_list("starts_at", "ends_at")
        ):
            if start - ends_at >= week:
                break
            total += ends_at - starts_at
            start = starts_at
        for starts_at, ends_at in (
            others.filter(starts_at__gte=self.ends_at)
            .order_by("starts_at")
            .values_list("starts_at", "ends_at")
        ):
            if starts_at - end >= week:
                break
            total += ends_at - starts_at
            end = ends_at
        return total

    def save(self, *args, **kwargs):
        # Serialize capacity-exception changes with student placements and other
        # exception changes for the same dormitory. This is the lock that makes
        # the overlap and occupancy checks reliable under contention.
        with transaction.atomic():
            Dormitory.objects.select_for_update().filter(pk=self.dormitory_id).exists()
            self.full_clean()
            super().save(*args, **kwargs)

    def is_active_at(self, when=None):
        when = when or timezone.now()
        return bool(
            self.cancelled_at is None and self.starts_at <= when <= self.ends_at
        )

    @property
    def is_active(self):
        return self.is_active_at()

    def __str__(self):
        return f"{self.dormitory} +{self.additional_capacity} until {self.ends_at:%Y-%m-%d %H:%M}"


class StaffRole(models.TextChoices):
    """The staff roles a school can give to its users."""

    UNASSIGNED = "UNASSIGNED", "Unassigned"
    HEADMASTER = "HEADMASTER", "Headmaster"
    ADMIN = "ADMIN", "System Administrator"
    ACADEMIC_HEAD = "ACADEMIC_HEAD", "Assistant Headmaster (Academics)"
    DOMESTIC_HEAD = "DOMESTIC_HEAD", "Assistant Headmaster (Domestic)"
    HOD = "HOD", "Head of Department"
    FORM_MASTER = "FORM_MASTER", "Form Master"
    TEACHER = "TEACHER", "Teacher"
    SENIOR_HOUSEMASTER = "SENIOR_HOUSEMASTER", "Senior Housemaster"
    HOUSEMASTER = "HOUSEMASTER", "Housemaster / Housemistress"
    HOUSE_TUTOR = "HOUSE_TUTOR", "House Tutor"
    GATE_OFFICER = "GATE_OFFICER", "Security / Gate Officer"
    MEDICAL = "MEDICAL", "Medical / Infirmary Lead"
    COUNSELLOR = "COUNSELLOR", "School Counsellor"
    BURSAR = "BURSAR", "Bursar"


# Roles that only exist where there is an SHS or SHTS level (D24).
SECONDARY_ONLY_ROLES = frozenset(
    {
        StaffRole.DOMESTIC_HEAD,
        StaffRole.SENIOR_HOUSEMASTER,
        StaffRole.HOUSEMASTER,
        StaffRole.HOUSE_TUTOR,
        StaffRole.GATE_OFFICER,
    }
)


def staff_role_label(role) -> str:
    """Name a role the way this school does, such as Class Teacher in a primary."""
    if role == StaffRole.FORM_MASTER:
        return SchoolConfiguration.for_levels().form_master_label
    return str(dict(StaffRole.choices).get(role, role))


def staff_role_choices():
    """List the roles this school can give to its staff."""
    configuration = SchoolConfiguration.for_levels()
    hidden = set()
    if not configuration.has_secondary_levels:
        hidden |= SECONDARY_ONLY_ROLES
    if not configuration.has_subject_departments:
        hidden.add(StaffRole.HOD)
    return [
        (value, staff_role_label(value))
        for value in StaffRole.values
        if value not in hidden
    ]


_NON_TEACHING_ROLE_VALUES = frozenset(
    {
        StaffRole.UNASSIGNED,
        StaffRole.HEADMASTER,
        StaffRole.ADMIN,
        StaffRole.GATE_OFFICER,
        StaffRole.MEDICAL,
        StaffRole.COUNSELLOR,
        StaffRole.BURSAR,
    }
)


class UserProfile(BaseModel):
    """
    Profile extension linking auth.User to their institutional role
    and operational boundaries in the school.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
        help_text="Underlying authentication user account.",
    )
    role = models.CharField(
        max_length=30,
        choices=StaffRole.choices,
        default=StaffRole.UNASSIGNED,
        help_text="Primary institutional operational role governing permissions.",
    )
    is_teacher = models.BooleanField(
        default=False,
        help_text="Whether this staff member is also an active classroom/subject teacher.",
    )
    department = models.ForeignKey(
        "Department",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_members",
        help_text="Academic department this staff member belongs to.",
    )
    campus = models.ForeignKey(
        "Campus",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_profiles",
    )
    roll_call_dormitories = models.ManyToManyField(
        "Dormitory",
        blank=True,
        related_name="roll_call_staff",
        help_text="Dormitories this account may access for roll call.",
    )
    phone_number = models.CharField(max_length=17, blank=True)
    whatsapp_opt_in = models.BooleanField(default=False)
    whatsapp_consent_updated_at = models.DateTimeField(null=True, blank=True)
    whatsapp_consent_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="whatsapp_staff_consent_updates",
    )

    class Meta:
        ordering = ["user__username"]
        verbose_name = "Staff Profile"
        verbose_name_plural = "Staff Profiles"

    def _clear_user_cache(self):
        cached_user = UserProfile.user.field.get_cached_value(self, default=None)
        if cached_user is not None:
            if hasattr(cached_user, "_cached_user_profile"):
                delattr(cached_user, "_cached_user_profile")
            cached_user._state.fields_cache.pop("profile", None)

    def save(self, *args, **kwargs):
        self.__dict__.pop("has_final_say", None)
        if self.role == StaffRole.TEACHER:
            self.is_teacher = True
        elif self.role in _NON_TEACHING_ROLE_VALUES:
            self.is_teacher = False
        if kwargs.get("update_fields") is not None:
            fields_to_update = set(kwargs["update_fields"])
            if "role" in fields_to_update:
                fields_to_update.add("is_teacher")
            kwargs["update_fields"] = list(fields_to_update)
        super().save(*args, **kwargs)
        self._clear_user_cache()

    def delete(self, *args, **kwargs):
        self._clear_user_cache()
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.get_role_display()})"

    def get_role_display(self):
        """Name the role the way this school does."""
        return staff_role_label(self.role)

    def _compute_roles(
        self,
        *,
        include_hod: bool = True,
        include_house: bool = True,
        include_form_master: bool = False,
    ) -> set:
        roles = {self.role} if self.role else set()
        if self.role == StaffRole.HEADMASTER:
            # A Headmaster can do everything an administrator can (D36).
            roles.add(StaffRole.ADMIN)
        if (
            self.role not in _NON_TEACHING_ROLE_VALUES
            and (self.is_teacher or self.role == StaffRole.TEACHER)
        ):
            roles.add(StaffRole.TEACHER)
        if (
            include_hod
            and self.pk
            and self.role not in _NON_TEACHING_ROLE_VALUES
            and hasattr(self, "headed_departments")
        ):
            cache_dict = getattr(self, "_prefetched_objects_cache", None) or {}
            if "headed_departments" in cache_dict:
                if cache_dict["headed_departments"]:
                    roles.add(StaffRole.HOD)
            elif self.headed_departments.exists():
                roles.add(StaffRole.HOD)
        if (
            include_form_master
            and self.pk
            and (self.role == StaffRole.FORM_MASTER or self.is_teaching_staff)
        ):
            if self._has_active_form_master_assignment():
                roles.add(StaffRole.FORM_MASTER)
        if include_house and self.role in {
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.HOUSEMASTER,
            StaffRole.HOUSE_TUTOR,
        }:
            housemaster = getattr(self.user, "housemaster", None)
            if housemaster is not None:
                if housemaster.is_senior_housemaster:
                    roles.add(StaffRole.SENIOR_HOUSEMASTER)
                elif self.role == StaffRole.HOUSE_TUTOR or StaffRole.HOUSE_TUTOR in roles:
                    roles.add(StaffRole.HOUSE_TUTOR)
                else:
                    roles.add(StaffRole.HOUSEMASTER)
        return roles

    @property
    def effective_roles(self) -> set:
        return self._compute_roles(
            include_hod=True, include_house=True, include_form_master=True
        )

    def has_role(self, *target_roles) -> bool:
        if not target_roles:
            return False
        target_set = set(target_roles)
        include_hod = StaffRole.HOD in target_set
        include_form_master = StaffRole.FORM_MASTER in target_set
        include_house = bool(
            target_set
            & {
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSEMASTER,
                StaffRole.HOUSE_TUTOR,
            }
        )
        return bool(
            self._compute_roles(
                include_hod=include_hod,
                include_house=include_house,
                include_form_master=include_form_master,
            )
            & target_set
        )

    @property
    def additional_role_labels(self) -> list:
        if (
            self.is_teacher
            and self.role != StaffRole.TEACHER
            and self.role not in _NON_TEACHING_ROLE_VALUES
        ):
            return ["Teacher"]
        return []

    @property
    def secondary_role_labels(self) -> list:
        return self.additional_role_labels

    @property
    def is_admin(self) -> bool:
        return self.user.is_superuser or self.has_role(StaffRole.ADMIN)

    @cached_property
    def has_final_say(self) -> bool:
        """The Headmaster, or an administrator where the school has none (D36)."""
        if self.user.is_superuser or self.role == StaffRole.HEADMASTER:
            return True
        if self.role != StaffRole.ADMIN:
            return False
        from core.services.headmaster import school_has_headmaster

        return not school_has_headmaster()

    @property
    def is_senior_housemaster(self) -> bool:
        return self.has_role(StaffRole.SENIOR_HOUSEMASTER)

    @property
    def is_housemaster(self) -> bool:
        return self.has_role(StaffRole.HOUSEMASTER, StaffRole.SENIOR_HOUSEMASTER)

    @property
    def is_gate_officer(self) -> bool:
        return self.has_role(StaffRole.GATE_OFFICER) or self.is_admin

    @property
    def is_medical(self) -> bool:
        return self.has_role(StaffRole.MEDICAL)

    @property
    def is_academic_head(self) -> bool:
        return self.role == StaffRole.ACADEMIC_HEAD

    @property
    def is_domestic_head(self) -> bool:
        return self.role == StaffRole.DOMESTIC_HEAD

    @property
    def is_hod(self) -> bool:
        return StaffRole.HOD in self._compute_roles(include_hod=True, include_house=False)

    @property
    def can_oversee_teaching_learning(self) -> bool:
        return self.is_admin or self.is_academic_head

    @property
    def is_counsellor(self) -> bool:
        return self.role == StaffRole.COUNSELLOR

    @property
    def is_teaching_staff(self) -> bool:
        if self.role in _NON_TEACHING_ROLE_VALUES:
            return False
        return bool(self.role == StaffRole.TEACHER or self.is_teacher)

    def _has_active_form_master_assignment(self) -> bool:
        """Return True if this profile currently manages a class in the active academic year."""
        if not self.pk or self.role in _NON_TEACHING_ROLE_VALUES:
            return False
        cache_dict = getattr(self, "_prefetched_objects_cache", None) or {}
        if "managed_classes" in cache_dict:
            if cache_dict["managed_classes"]:
                return True
        elif self.managed_classes.exists():
            return True
        active_qs = self.form_master_assignments.filter(is_active=True)
        if AcademicYear.objects.filter(is_current=True).exists():
            return active_qs.filter(academic_year__is_current=True).exists()
        return active_qs.exists()

    @property
    def is_form_master(self) -> bool:
        if self.role == StaffRole.FORM_MASTER:
            return True
        if not self.is_teaching_staff or not self.pk:
            return False
        return self._has_active_form_master_assignment()

    def can_approve_exeat(self, exeat) -> bool:
        """
        Determines whether this user has authorization to approve or reject
        a student's exeat leave request.

        Medical leads are deliberately scoped to medical passes; they must never
        inherit the broad house-management permissions by being assigned an
        ADMIN or HOUSEMASTER role as a workaround. General emergency departures
        remain with the Headmaster, Assistant Headmaster (Domestic), and Senior Housemaster (D2).
        An administrator decides only where the school has no Headmaster (D36).
        """
        if self.has_final_say or self.is_domestic_head or self.is_senior_housemaster:
            return True
        if self.role == StaffRole.ADMIN:
            return False
        if self.role == StaffRole.MEDICAL:
            return exeat.exeat_type == Exeat.ExeatType.MEDICAL
        housemaster = getattr(self.user, "housemaster", None)
        if housemaster is not None:
            if housemaster.is_senior_housemaster:
                return True
            if housemaster.house and exeat.student and exeat.student.house_id == housemaster.house_id:
                return True
        return False

    def must_leave_to_another_approver(self, exeat) -> bool:
        """Whether this person made the request and so cannot approve it (D37).

        Whoever has the final say may approve their own, because some schools have
        only one such person. A general emergency is authorized through the
        override, where a second person reviews it within 24 hours.
        """
        return (
            exeat.created_by_id is not None
            and exeat.created_by_id == self.user_id
            and exeat.exeat_type != Exeat.ExeatType.EMERGENCY
            and not self.has_final_say
        )

    def can_manage_conduct(self, student=None) -> bool:
        """
        Determines if user can record disciplinary infractions.
        Admins, Senior Housemasters, Housemasters, and Tutors can all record incidents.
        """
        if (
            self.is_admin
            or self.is_domestic_head
            or self.is_senior_housemaster
            or self.has_role(StaffRole.HOUSE_TUTOR, StaffRole.HOUSEMASTER)
        ):
            return True
        if getattr(self.user, "housemaster", None) is not None:
            return True
        return False

    def can_log_gate_movement(self) -> bool:
        """
        System administrators and staff holding the Gate Officer role can log
        gate movements. Shift/duty assignment enforcement is applied separately
        by ``core.permissions.can_log_gate_check`` when the school enables it.
        """
        return self.is_admin or self.role == StaffRole.GATE_OFFICER


class HouseMaster(BaseModel):
    """Housemasters / Housemistresses supervising houses or dormitory blocks."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="housemaster",
        help_text="Login user account associated with this housemaster profile.",
    )
    full_name = models.CharField(max_length=150)
    staff_id = models.CharField(max_length=30, unique=True)
    phone_number = models.CharField(max_length=17)

    house = models.ForeignKey(
        House,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="housemasters",
        help_text="House assigned to this master. A Senior Housemaster can be left blank to oversee every house on their campus.",
    )
    assigned_dormitory = models.ForeignKey(
        Dormitory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="Optional specific dormitory block assigned to this housemaster.",
    )
    is_senior_housemaster = models.BooleanField(
        default=False,
        help_text="Designates a Senior Housemaster. A school may have more than one (D42).",
    )

    class Meta:
        ordering = ["full_name"]

    def clean(self):
        super().clean()
        # 1. Enforce that regular Housemasters MUST be assigned to a House
        if not self.is_senior_housemaster and self.house is None:
            raise ValidationError(
                {"house": "Regular Housemasters must be assigned to a specific House."}
            )

        # 2. Ensure assigned dormitory belongs to the selected House (if both are selected)
        if (
            self.assigned_dormitory
            and self.house
            and self.assigned_dormitory.house_id != self.house_id
        ):
            raise ValidationError(
                {
                    "assigned_dormitory": f"Dormitory '{self.assigned_dormitory.name}' does not belong to {self.house.name}."
                }
            )

    def _clear_user_cache(self):
        cached_user = HouseMaster.user.field.get_cached_value(self, default=None)
        if cached_user is not None:
            if hasattr(cached_user, "_cached_user_profile"):
                delattr(cached_user, "_cached_user_profile")
            cached_user._state.fields_cache.pop("profile", None)
            cached_user._state.fields_cache.pop("housemaster", None)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        if self.user:
            profile, _ = UserProfile.objects.get_or_create(user=self.user)
            target_role = (
                StaffRole.SENIOR_HOUSEMASTER
                if self.is_senior_housemaster
                else StaffRole.HOUSEMASTER
            )
            if (
                profile.role
                in (
                    StaffRole.UNASSIGNED,
                    StaffRole.HOUSEMASTER,
                    StaffRole.SENIOR_HOUSEMASTER,
                )
                and profile.role != target_role
            ):
                profile.role = target_role
                profile.save(update_fields=["role"])
        self._clear_user_cache()

    def delete(self, *args, **kwargs):
        self._clear_user_cache()
        return super().delete(*args, **kwargs)

    def __str__(self):
        if self.is_senior_housemaster:
            profile = get_user_profile(self.user) if self.user_id else None
            campus = profile.campus if profile and profile.campus_id else None
            covers = self.house or campus
            covers_label = covers.name if covers else "School-Wide"
            return f"{self.full_name} - Senior Housemaster ({covers_label})"
        return f"{self.full_name} ({self.house.name if self.house else 'Unassigned'})"


def senior_housemasters_for(student):
    """Senior Housemasters who cover this student, their own campus first (D42).

    Someone with no campus covers the whole school. Anyone whose login is switched
    off is left out, because they have probably left.
    """
    campus_id = student.campus_id or (
        student.house.campus_id if student.house_id else None
    )
    covers = Q(user__isnull=True) | Q(user__profile__campus__isnull=True)
    if campus_id:
        covers |= Q(user__profile__campus_id=campus_id)
    return (
        HouseMaster.objects.filter(covers, is_senior_housemaster=True)
        .exclude(user__is_active=False)
        .select_related("user__profile")
        .order_by(
            models.F("user__profile__campus_id").asc(nulls_last=True), "full_name"
        )
    )


def needs_index_number(class_group):
    """Whether a student in this class must have an index number (D43).

    The number comes from the BECE, so KG, Primary and JHS pupils may have none.
    """
    if class_group and class_group.school_level:
        return class_group.school_level in SECONDARY_SCHOOL_LEVELS
    if class_group and class_group.form_level:
        return True
    return SchoolConfiguration.for_levels().has_secondary_levels


class ClassGroup(BaseModel):
    """Student Form and Class allocation (e.g., 1AS1, 2AS, 1B1, 1A3)."""

    name = models.CharField(max_length=20, unique=True)
    programme = models.ForeignKey(
        Programme,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="classes",
    )
    form_master = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="managed_classes",
        help_text="Teacher currently assigned as Form Master for this class group.",
    )
    school_level = models.CharField(
        max_length=10,
        choices=SchoolLevel.choices,
        blank=True,
        default="",
    )
    grade_number = models.PositiveSmallIntegerField(null=True, blank=True)
    stream = models.CharField(max_length=20, blank=True, default="")
    campus = models.ForeignKey(
        "Campus",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="class_groups",
    )

    class Meta:
        ordering = ["name"]

    def clean(self):
        super().clean()
        if self.school_level:
            bounds = SCHOOL_LEVEL_GRADE_BOUNDS.get(self.school_level)
            if bounds is None:
                return
            if self.school_level not in SchoolConfiguration.get_solo().enabled_levels:
                raise ValidationError(
                    {"school_level": "This school level is not enabled in the school profile."}
                )
            if self.grade_number is None or not bounds[0] <= self.grade_number <= bounds[1]:
                raise ValidationError(
                    {"grade_number": "Choose a grade valid for the selected school level."}
                )
            if self.school_level in SECONDARY_SCHOOL_LEVELS and not self.programme_id:
                raise ValidationError(
                    {"programme": "A programme is required for SHS and SHTS classes."}
                )
            if self.school_level in BASIC_SCHOOL_LEVELS and self.programme_id:
                raise ValidationError(
                    {"programme": "Basic school classes do not use programmes."}
                )

    @property
    def form_level(self):
        if self.school_level in SECONDARY_SCHOOL_LEVELS and self.grade_number:
            return self.grade_number
        cleaned = (self.name or "").strip()
        if cleaned and cleaned[0] in {"1", "2", "3"}:
            return int(cleaned[0])
        return None

    @property
    def division_number(self):
        """Extract the numeric stream/division suffix (e.g., 3 from '1A3', None from '2AS')."""
        if self.stream:
            return int(self.stream) if self.stream.isdigit() else None
        cleaned = (self.name or "").strip()
        if not cleaned or cleaned[0] not in {"1", "2", "3"}:
            return None
        remainder = cleaned[1:].strip()
        prog_code = (
            (self.programme.code or "").strip()
            if self.programme_id and self.programme
            else ""
        )
        if prog_code and remainder.lower().startswith(prog_code.lower()):
            suffix = remainder[len(prog_code):].strip()
            if suffix.isdigit() and int(suffix) >= 1:
                return int(suffix)
            return None
        idx = len(remainder)
        while idx > 0 and remainder[idx - 1].isdigit():
            idx -= 1
        if 0 < idx < len(remainder):
            val = int(remainder[idx:])
            if val >= 1:
                return val
        return None

    @property
    def level_choice(self) -> str:
        if self.school_level:
            return format_level_cohort_code(self.school_level, self.grade_number)
        lvl = self.form_level
        if lvl in {1, 2, 3}:
            return f"SHS{lvl}"
        return ""

    @property
    def uses_secondary_records(self):
        """Whether programmes, houses, residency and exeats apply to this class."""
        return (
            self.school_level not in BASIC_SCHOOL_LEVELS
            and SchoolConfiguration.for_levels().has_secondary_levels
        )

    @property
    def form_master_label(self):
        """What this class calls the teacher in charge of it."""
        return "Form Master" if self.uses_secondary_records else "Class Teacher"

    def __str__(self):
        return self.name


class Guardian(BaseModel):
    """Parent or Guardian contact details."""

    phone_regex = RegexValidator(
        regex=r"^\+?[0-9]{9,15}$",
        message="Enter a valid phone number (digits only or international format e.g. +233240000000).",
    )

    full_name = models.CharField(max_length=150)
    phone_number = models.CharField(
        validators=[phone_regex], max_length=17, db_index=True
    )
    alt_phone_number = models.CharField(
        validators=[phone_regex], max_length=17, blank=True, null=True, db_index=True
    )
    whatsapp_opt_in = models.BooleanField(default=False)
    whatsapp_consent_updated_at = models.DateTimeField(null=True, blank=True)
    whatsapp_consent_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="whatsapp_guardian_consent_updates",
    )

    class Meta:
        ordering = ["full_name"]

    def clean(self):
        super().clean()
        from core.services.sms import normalize_phone_number

        if self.phone_number:
            self.phone_number = normalize_phone_number(self.phone_number)
        if self.alt_phone_number:
            self.alt_phone_number = normalize_phone_number(self.alt_phone_number)
        if not self._state.adding:
            from core.services.student_contacts import refuse_blocked_numbers

            refuse_blocked_numbers(self, (self.phone_number, self.alt_phone_number))

    def save(self, *args, **kwargs):
        from core.services.sms import normalize_phone_number

        if self.phone_number:
            self.phone_number = normalize_phone_number(self.phone_number)
        if self.alt_phone_number:
            self.alt_phone_number = normalize_phone_number(self.alt_phone_number)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.full_name} ({self.phone_number})"


class StudentQuerySet(models.QuerySet):
    """Domain queryset for Student records."""

    def active(self):
        """Active students who have not completed school."""
        return self.exclude(status=self.model.EnrollmentStatus.COMPLETED)

    def completed(self):
        """Completed students who phased out or graduated."""
        return self.filter(status=self.model.EnrollmentStatus.COMPLETED)


class ActiveStudentManager(models.Manager.from_queryset(StudentQuerySet)):
    """Default manager for Student: excludes completed students system-wide.

    Operational workflows (exeat issuance, roll-call sessions, gate passes,
    student lists, and parent communication) deal strictly with currently
    enrolled students. Completed students are automatically excluded unless
    code explicitly queries ``Student.all_objects`` (e.g. for transcripts,
    cumulative historical records, or administrative reporting).
    """

    def get_queryset(self):
        return super().get_queryset().exclude(
            status__in=self.model.INACTIVE_STATUSES
        )

    def all_with_completed(self):
        """Return an unfiltered queryset containing all students including completed."""
        return self.model.all_objects.all()


class Student(BaseModel):
    """Primary Student Record."""

    objects = ActiveStudentManager()
    all_objects = models.Manager.from_queryset(StudentQuerySet)()

    class Gender(models.TextChoices):
        MALE = "male", "Male"
        FEMALE = "female", "Female"

    class ResidencyStatus(models.TextChoices):
        BOARDING = "Boarding", "Boarding"
        DAY = "Day", "Day"

    class EnrollmentStatus(models.TextChoices):
        ENROLLED = "Enrolled", "Enrolled"
        APPROVED = "Approved", "Approved"
        IN_PROGRESS = "Forms In Progress", "Forms In Progress"
        COMPLETED = "Completed", "Completed"
        GRADUATED = "Graduated", "Graduated"
        TRANSFERRED = "Transferred", "Transferred"
        WITHDRAWN = "Withdrawn", "Withdrawn"
        ARCHIVED = "Archived", "Archived"

    INACTIVE_STATUSES = (
        EnrollmentStatus.COMPLETED,
        EnrollmentStatus.GRADUATED,
        EnrollmentStatus.TRANSFERRED,
        EnrollmentStatus.WITHDRAWN,
        EnrollmentStatus.ARCHIVED,
    )
    # Set only by a finalised StudentStatusRequest, and undone by re-admission.
    LEAVER_STATUSES = (
        EnrollmentStatus.TRANSFERRED,
        EnrollmentStatus.WITHDRAWN,
    )

    admission_no = models.CharField(max_length=30, unique=True, db_index=True)
    index_number = models.CharField(
        max_length=20,
        blank=True,
        db_index=True,
        help_text="Needed for SHS and SHTS students only (D43).",
    )
    public_token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text="Opaque identifier used only for the public student ID QR check.",
    )
    public_token_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "The public QR link stops working at this time. New tokens use the "
            "configured finite lifetime."
        ),
    )
    full_name = models.CharField(max_length=200)
    gender = models.CharField(max_length=10, choices=Gender.choices)
    date_of_birth = models.DateField(null=True, blank=True)
    photo = models.ImageField(
        storage=PrivateStudentPhotoStorage(),
        upload_to=student_photo_upload_to,
        blank=True,
        validators=[
            FileExtensionValidator(allowed_extensions=["jpg", "jpeg", "png"]),
            validate_student_photo,
        ],
        help_text=(
            "Optional portrait photo. JPEG or PNG, maximum 5 MB and 25 megapixels."
        ),
    )

    programme = models.ForeignKey(
        Programme,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="students",
    )
    campus = models.ForeignKey(
        "Campus",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="students",
    )
    house = models.ForeignKey(
        House, on_delete=models.SET_NULL, null=True, blank=True, related_name="students"
    )
    dormitory = models.ForeignKey(
        Dormitory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="boarders",
    )
    room = models.ForeignKey(
        DormitoryRoom,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="students",
    )
    bed_number = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Bed number within the assigned room.",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="students",
    )
    guardian = models.ForeignKey(
        Guardian,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dependents",
    )
    secondary_guardian = models.ForeignKey(
        Guardian,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="secondary_dependents",
        help_text="Optional second parent or guardian contacted if the primary cannot be reached.",
    )

    residency = models.CharField(
        max_length=10, choices=ResidencyStatus.choices, default=ResidencyStatus.BOARDING
    )
    status = models.CharField(
        max_length=20,
        choices=EnrollmentStatus.choices,
        default=EnrollmentStatus.ENROLLED,
    )
    completed_on = models.DateField(null=True, blank=True)
    completion_academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="completed_students",
    )
    expected_completion_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="students_expected_to_complete",
    )

    class Meta:
        ordering = ["full_name"]
        base_manager_name = "all_objects"
        default_manager_name = "objects"
        indexes = [
            models.Index(
                fields=["residency", "status"],
                name="core_student_residency_status",
            ),
            models.Index(
                fields=["house", "residency", "status"],
                name="core_student_house_res_status",
            ),
            models.Index(
                fields=["full_name"],
                name="core_student_full_name",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(bed_number__isnull=True)
                | models.Q(bed_number__gt=0),
                name="student_bed_number_positive",
            ),
            models.UniqueConstraint(
                fields=("room", "bed_number"),
                condition=models.Q(
                    residency="Boarding",
                    status__in=(
                        "Enrolled",
                        "Approved",
                        "Forms In Progress",
                    ),
                    bed_number__isnull=False,
                ),
                name="unique_active_boarder_bed",
            ),
            models.UniqueConstraint(
                fields=("index_number",),
                condition=~models.Q(index_number=""),
                name="unique_student_index_number",
                violation_error_message="Another student already has this index number.",
            ),
        ]

    def clean_fields(self, exclude=None):
        errors = {}
        try:
            super().clean_fields(exclude=exclude)
        except ValidationError as error:
            errors = error.update_error_dict(errors)
        # Only for a new student (D43). The student form asks on every edit, and
        # other changes, such as a re-admission, must not be stopped by this.
        if (
            self._state.adding
            and "index_number" not in (exclude or ())
            and not self.index_number
            and needs_index_number(self.class_group if self.class_group_id else None)
        ):
            errors["index_number"] = [INDEX_NUMBER_NEEDED]
        if errors:
            raise ValidationError(errors)

    def _refuse_blocked_guardians(self):
        """Keep a person blocked for this child from becoming their guardian."""
        guardian_ids = [
            pk for pk in (self.guardian_id, self.secondary_guardian_id) if pk
        ]
        if (
            guardian_ids
            and not self._state.adding
            and StudentContact.objects.filter(
                student_id=self.pk, guardian_id__in=guardian_ids, is_blocked=True
            ).exists()
        ):
            raise ValidationError(
                "This person must not be contacted about this child. "
                "Ask an administrator."
            )

    def clean(self):
        super().clean()
        self._refuse_blocked_guardians()
        school_configuration = SchoolConfiguration.get_solo()
        if self.class_group_id and self.class_group and self.class_group.school_level:
            if self.programme_id and self.class_group.school_level in BASIC_SCHOOL_LEVELS:
                raise ValidationError(
                    {"programme": "Basic school classes do not use programmes."}
                )
            if (
                self.class_group.school_level in SECONDARY_SCHOOL_LEVELS
                and not self.programme_id
            ):
                raise ValidationError(
                    {"programme": "A programme is required for SHS and SHTS students."}
                )
        elif self.school_level in SECONDARY_SCHOOL_LEVELS and not self.programme_id:
            raise ValidationError(
                {"programme": "A programme is required for SHS and SHTS students."}
            )
        residency_mode = (
            self.campus.residency_mode
            if self.campus_id and self.campus.residency_mode
            else school_configuration.residency_mode
        )
        if (
            self.status not in self.INACTIVE_STATUSES
            and residency_mode == "day"
            and self.residency != self.ResidencyStatus.DAY
        ):
            raise ValidationError({"residency": "This school only supports day students."})
        if (
            self.status not in self.INACTIVE_STATUSES
            and residency_mode == "boarding"
            and self.residency != self.ResidencyStatus.BOARDING
            and school_configuration.has_secondary_levels
            and self.school_level not in BASIC_SCHOOL_LEVELS
        ):
            raise ValidationError({"residency": "This school only supports boarding students."})
        self._refuse_boarding_for_basic_levels()
        for related_campus, field_name in (
            (self.class_group.campus if self.class_group_id else None, "class_group"),
            (self.house.campus if self.house_id else None, "house"),
        ):
            if (
                self.campus_id
                and related_campus
                and related_campus.pk != self.campus_id
            ):
                raise ValidationError(
                    {field_name: "The selected record belongs to a different campus."}
                )
        if self.status == self.EnrollmentStatus.COMPLETED and (
            not self.completed_on or not self.completion_academic_year_id
        ):
            raise ValidationError(
                "Completed students must have a completion date and academic year."
            )
        if self.status == self.EnrollmentStatus.COMPLETED and (
            not self.pk
            or not self.progression_records.filter(
                event=StudentProgressionRecord.Event.PHASED_OUT,
                academic_year_id=self.completion_academic_year_id,
            ).exists()
        ):
            raise ValidationError(
                "Students can only be completed through the audited phase-out process."
            )
        if self.residency == self.ResidencyStatus.DAY and self.dormitory is not None:
            raise ValidationError(
                {"dormitory": "Day students cannot be assigned to a dormitory block."}
            )
        if self.residency == self.ResidencyStatus.DAY and self.room is not None:
            raise ValidationError(
                {"room": "Day students cannot be assigned to a dormitory room."}
            )
        if self.residency == self.ResidencyStatus.DAY and self.bed_number is not None:
            raise ValidationError(
                {"bed_number": "Day students cannot be assigned to a dormitory bed."}
            )
        # A student who has left no longer needs a bed, so a boarder with an
        # incomplete placement can still be recorded as leaving.
        needs_housing = (
            self.residency == self.ResidencyStatus.BOARDING
            and self.status not in self.INACTIVE_STATUSES
        )
        if needs_housing and self.house is None:
            raise ValidationError(
                {"house": "Boarding students must be assigned to a House."}
            )
        if needs_housing and self.dormitory is None:
            raise ValidationError(
                {
                    "dormitory": "Boarding students must be assigned to a dormitory block."
                }
            )
        if self.dormitory and self.house and self.dormitory.house_id != self.house_id:
            raise ValidationError(
                {
                    "dormitory": f"House & Dormitory Mismatch! Dormitory '{self.dormitory.name}' belongs to "
                    f"'{self.dormitory.house.name}', but student is assigned to '{self.house.name}'."
                }
            )
        if self.room and self.room.dormitory_id != self.dormitory_id:
            raise ValidationError(
                {"room": "The selected room must belong to the assigned dormitory."}
            )
        if self.bed_number is not None:
            if self.room is None:
                raise ValidationError(
                    {"bed_number": "Select a room before assigning a bed."}
                )
            if self.bed_number > self.room.capacity:
                raise ValidationError(
                    {
                        "bed_number": (
                            f"Choose a bed numbered 1 to {self.room.capacity} "
                            "in the selected room."
                        )
                    }
                )
            if (
                self.residency == self.ResidencyStatus.BOARDING
                and self.status not in self.INACTIVE_STATUSES
            ):
                occupied_bed = Student.objects.filter(
                    room_id=self.room_id,
                    bed_number=self.bed_number,
                    residency=self.ResidencyStatus.BOARDING,
                ).exclude(status__in=self.INACTIVE_STATUSES)
                if self.pk:
                    occupied_bed = occupied_bed.exclude(pk=self.pk)
                if occupied_bed.exists():
                    raise ValidationError(
                        {"bed_number": "That bed is already assigned to another boarder."}
                    )
        if self.room and self.status not in self.INACTIVE_STATUSES:
            room_occupancy = Student.objects.exclude(
                status__in=self.INACTIVE_STATUSES
            ).filter(
                room_id=self.room_id,
                residency=self.ResidencyStatus.BOARDING,
            )
            if self.pk:
                room_occupancy = room_occupancy.exclude(pk=self.pk)
            if room_occupancy.count() >= self.room.capacity:
                raise ValidationError(
                    {"room": f"{self.room} is at its capacity of {self.room.capacity}."}
                )
        if self.dormitory and self.status not in self.INACTIVE_STATUSES:
            # Dormitory capacity is the safety limit; room capacity alone is
            # not enough (F-13). A current senior exception may add a strictly
            # time-bound number of extra places.
            dormitory_occupancy = Student.objects.exclude(
                status__in=self.INACTIVE_STATUSES
            ).filter(
                dormitory_id=self.dormitory_id,
                residency=self.ResidencyStatus.BOARDING,
            )
            if self.pk:
                dormitory_occupancy = dormitory_occupancy.exclude(pk=self.pk)
            now = timezone.now()
            exception_places = sum(
                DormitoryCapacityException.objects.filter(
                    dormitory_id=self.dormitory_id,
                    cancelled_at__isnull=True,
                    starts_at__lte=now,
                    ends_at__gte=now,
                ).values_list("additional_capacity", flat=True)
            )
            allowed = self.dormitory.capacity + exception_places
            if dormitory_occupancy.count() >= allowed:
                raise ValidationError(
                    {
                        "dormitory": (
                            f"{self.dormitory} is at its capacity of "
                            f"{self.dormitory.capacity}. A time-bound senior "
                            "capacity exception is required before placing "
                            "another boarder."
                        )
                    }
                )
        if (
            self.class_group
            and self.class_group.programme_id
            and self.programme_id != self.class_group.programme_id
        ):
            raise ValidationError(
                {"class_group": "The selected class belongs to a different programme."}
            )
        if self.dormitory:
            if self.dormitory.gender != DORMITORY_GENDER_BY_STUDENT_GENDER.get(
                self.gender
            ):
                raise ValidationError(
                    {
                        "dormitory": f"Gender Mismatch! Cannot place a {self.get_gender_display()} student in a "
                        f"{self.dormitory.get_gender_display()}."
                    }
                )

    def save(self, *args, **kwargs):
        with transaction.atomic():
            was_adding = self._state.adding
            if was_adding and not self.public_token_expires_at:
                ttl_days = getattr(
                    settings,
                    "STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS",
                    180,
                )
                if ttl_days and ttl_days > 0:
                    self.public_token_expires_at = (
                        timezone.now() + timezone.timedelta(days=ttl_days)
                    )
            placement_fields = (
                "house_id",
                "dormitory_id",
                "room_id",
                "bed_number",
                "residency",
                "status",
            )
            previous_placement = None
            if not self._state.adding:
                previous_placement = (
                    Student.all_objects.filter(pk=self.pk)
                    .values(*placement_fields)
                    .first()
                )
            if (
                not self.expected_completion_year_id
                and self.status == self.EnrollmentStatus.ENROLLED
                and self.is_terminal_cohort
            ):
                self.expected_completion_year = AcademicYear.objects.filter(
                    is_current=True
                ).first()
            if self.room_id:
                # Lock the target room so concurrent saves cannot overfill it.
                DormitoryRoom.objects.select_for_update().filter(
                    pk=self.room_id
                ).exists()
            if self.dormitory_id:
                # Serialize dormitory-capacity checks with other placements and
                # with creation/cancellation of senior capacity exceptions.
                Dormitory.objects.select_for_update().filter(
                    pk=self.dormitory_id
                ).exists()
                DormitoryCapacityException.objects.select_for_update().filter(
                    dormitory_id=self.dormitory_id,
                    cancelled_at__isnull=True,
                    starts_at__lte=timezone.now(),
                    ends_at__gte=timezone.now(),
                ).exists()
            previous_status = None
            if not self._state.adding:
                previous_status = (
                    Student.objects.filter(pk=self.pk)
                    .values_list("status", flat=True)
                    .first()
                )
            if (
                self.status == self.EnrollmentStatus.ENROLLED
                and previous_status != self.EnrollmentStatus.ENROLLED
            ):
                from tenancy.entitlements import ensure_quota_available, quota_guard

                # Take the tenant quota lock for the surrounding transaction so
                # this check and the insert below cannot race another enrollment.
                with quota_guard("max_students"):
                    ensure_quota_available(
                        "max_students",
                        Student.objects.filter(
                            status=self.EnrollmentStatus.ENROLLED
                        ).count(),
                    )
                if settings.TENANCY_ENABLED:
                    def _notify_student_capacity():
                        from django.contrib.auth import get_user_model
                        from django_pgschemas.schema import get_current_schema
                        from tenancy.models import Tenant
                        from tenancy.services.capacity import recalculate_and_notify_capacity

                        schema = get_current_schema()
                        schema_name = getattr(schema, "schema_name", None)
                        if not schema_name or schema_name == "public":
                            return
                        tenant = Tenant.objects.filter(schema_name=schema_name).first()
                        if tenant is None:
                            return
                        user_model = get_user_model()
                        recalculate_and_notify_capacity(
                            tenant=tenant,
                            current_students=Student.objects.filter(
                                status=Student.EnrollmentStatus.ENROLLED
                            ).count(),
                            current_staff=user_model.objects.filter(
                                is_staff=True, is_active=True
                            ).count(),
                        )

                    transaction.on_commit(_notify_student_capacity)
            self.full_clean()
            if self.photo and not getattr(self.photo, "_committed", True):
                from core.services.media_optimization import optimize_student_photo

                optimize_student_photo(self.photo)
            super().save(*args, **kwargs)
            if (
                was_adding
                or (
                    previous_placement is not None
                    and any(
                        getattr(self, field) != previous_placement[field]
                        for field in placement_fields
                    )
                )
            ):
                cache_delete_now_and_on_commit(
                    f"sidebar_houses:{get_active_schema_name()}"
                )

    def delete(self, *args, **kwargs):
        cache_delete_now_and_on_commit(
            f"sidebar_houses:{get_active_schema_name()}"
        )
        return super().delete(*args, **kwargs)

    @property
    def has_left(self):
        """True for past students, who can no longer be edited or issued a card."""
        return self.status in self.INACTIVE_STATUSES

    @property
    def bed_label(self):
        """Human-friendly double-bed assignment label, e.g. 'Bed 1 · Upper'."""
        if not self.bed_number:
            return ""
        from core.services.occupancy import format_bed_label

        capacity = self.room.capacity if self.room else None
        return format_bed_label(self.bed_number, capacity)

    @property
    def public_token_expired(self):
        """True when the public QR link has an expiry that has already passed."""
        return bool(
            self.public_token_expires_at
            and timezone.now() >= self.public_token_expires_at
        )

    @property
    def level(self):
        """Return the explicit or legacy class-group cohort code."""
        if self.class_group and self.class_group.name:
            return self.class_group.level_choice or AcademicTerm.LevelChoice.ALL
        return AcademicTerm.LevelChoice.ALL

    def _refuse_boarding_for_basic_levels(self):
        """Basic pupils have no house or bed (D24). Older placements are kept."""
        boards = self.residency == self.ResidencyStatus.BOARDING
        if (
            not (boards or self.house_id)
            or self.status in self.INACTIVE_STATUSES
            or self.school_level not in BASIC_SCHOOL_LEVELS
        ):
            return
        before = (
            None
            if self._state.adding
            else Student.all_objects.filter(pk=self.pk)
            .values("residency", "house_id")
            .first()
        ) or {"residency": self.ResidencyStatus.DAY, "house_id": None}
        if boards and before["residency"] != self.residency:
            raise ValidationError(
                {"residency": "Only SHS and SHTS students can be boarders."}
            )
        if self.house_id and before["house_id"] != self.house_id:
            raise ValidationError(
                {"house": "Only SHS and SHTS students can have a house."}
            )

    @property
    def school_level(self):
        if self.class_group_id and self.class_group:
            if self.class_group.school_level:
                return self.class_group.school_level
            if self.class_group.form_level:
                return SchoolLevel.SHS
        return ""

    @property
    def uses_secondary_records(self):
        """Whether a programme, house, residency and exeats apply to this student."""
        return (
            SchoolConfiguration.for_levels().has_secondary_levels
            and self.school_level not in BASIC_SCHOOL_LEVELS
        )

    @property
    def is_terminal_cohort(self):
        """True in the last year this school teaches the student.

        Primary 6 is not terminal in a school that also runs JHS.
        """
        from core.services.school_levels import (
            class_cohort,
            level_is_certain,
            next_cohort,
        )

        cohort = class_cohort(self.class_group)
        return (
            cohort is not None
            and next_cohort(cohort) is None
            and level_is_certain(self.class_group)
        )

    def __str__(self):
        return f"{self.full_name} ({self.admission_no})"


class StudentContact(BaseModel):
    """What the school has recorded about one person for one child.

    The main and second guardian stay on ``Student``; this row adds their
    relationship, call order and collection permission, and lists anyone else.
    A blocked person is never the child's main or second guardian, so messages
    about the child cannot reach them. The rules live in
    ``core.services.student_contacts``.
    """

    class Relationship(models.TextChoices):
        PARENT = "parent", "Parent"
        LEGAL_GUARDIAN = "legal_guardian", "Legal guardian"
        CAREGIVER = "caregiver", "Caregiver"
        RELATIVE = "relative", "Relative"
        SPONSOR = "sponsor", "Sponsor"
        DRIVER = "driver", "Driver"
        OTHER = "other", "Other"

    class Collection(models.TextChoices):
        UNCONFIRMED = "unconfirmed", "Not confirmed"
        YES = "yes", "Yes"
        NO = "no", "No"

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="contacts",
    )
    guardian = models.ForeignKey(
        Guardian,
        on_delete=models.PROTECT,
        related_name="student_contacts",
    )
    relationship = models.CharField(
        max_length=20, choices=Relationship.choices, blank=True, default=""
    )
    can_collect = models.CharField(
        max_length=12,
        choices=Collection.choices,
        default=Collection.UNCONFIRMED,
    )
    emergency_order = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="1 is the first person to call in an emergency.",
    )
    phone_checked_number = models.CharField(
        max_length=17,
        blank=True,
        default="",
        help_text="The number that was checked. A different number needs a new check.",
    )
    phone_checked_at = models.DateTimeField(null=True, blank=True)
    phone_checked_by_name = models.CharField(max_length=255, blank=True, default="")
    is_blocked = models.BooleanField(default=False)
    blocked_reason = models.TextField(blank=True, default="")
    blocked_at = models.DateTimeField(null=True, blank=True)
    blocked_by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["emergency_order", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "guardian"],
                name="one_contact_row_per_person",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(is_blocked=False)
                    | (models.Q(can_collect="no") & ~models.Q(blocked_reason=""))
                ),
                name="blocked_contact_cannot_collect",
            ),
        ]

    @property
    def phone_is_checked(self):
        return bool(
            self.phone_checked_number
            and self.phone_checked_number == self.guardian.phone_number
        )

    def __str__(self):
        return f"{self.guardian.full_name} for {self.student}"


class AdmissionApplication(BaseModel):
    """Staff-recorded applicant awaiting a school admission decision."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        REGISTERED = "registered", "Registered"

    class EntryType(models.TextChoices):
        NEW = "new", "New student"
        TRANSFER = "transfer", "Transfer from another school"

    applicant_full_name = models.CharField(max_length=200)
    applicant_gender = models.CharField(
        max_length=10,
        choices=Student.Gender.choices,
    )
    date_of_birth = models.DateField(null=True, blank=True)
    programme = models.ForeignKey(
        Programme,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="admission_applications",
    )
    school_level = models.CharField(
        max_length=10,
        choices=SchoolLevel.choices,
        default=SchoolLevel.SHS,
    )
    campus = models.ForeignKey(
        "Campus",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="admission_applications",
    )
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="admission_applications",
    )
    entry_type = models.CharField(
        max_length=10,
        choices=EntryType.choices,
        default=EntryType.NEW,
    )
    previous_school = models.CharField(max_length=200, blank=True, default="")
    previous_class = models.CharField(max_length=80, blank=True, default="")
    guardian_full_name = models.CharField(max_length=150)
    guardian_phone_number = models.CharField(
        max_length=17,
        validators=[Guardian.phone_regex],
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    decision_reason = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_admission_applications",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="decided_admission_applications",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    student = models.OneToOneField(
        Student,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="admission_application",
    )
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registered_admission_applications",
    )
    registered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["status", "created_at"],
                name="admission_status_created_idx",
            ),
            models.Index(
                fields=["academic_year", "status"],
                name="admission_year_status_idx",
            ),
        ]

    def clean(self):
        super().clean()
        if self.school_level not in SchoolConfiguration.get_solo().enabled_levels:
            raise ValidationError(
                {"school_level": "This school level is not enabled in the school profile."}
            )
        if self.school_level in SECONDARY_SCHOOL_LEVELS and not self.programme_id:
            raise ValidationError(
                {"programme": "A programme is required for SHS and SHTS applicants."}
            )
        if self.school_level in BASIC_SCHOOL_LEVELS and self.programme_id:
            raise ValidationError(
                {"programme": "Basic school applicants do not use programmes."}
            )
        if (
            self.entry_type == self.EntryType.TRANSFER
            and not self.previous_school.strip()
        ):
            raise ValidationError(
                {"previous_school": "Enter the school the applicant is coming from."}
            )
        has_registration_details = bool(
            self.student_id or self.registered_by_id or self.registered_at
        )
        if self.status == self.Status.PENDING:
            if (
                self.decided_by_id
                or self.decided_at
                or self.decision_reason.strip()
                or has_registration_details
            ):
                raise ValidationError(
                    "Pending applications cannot contain decision or registration details."
                )
        else:
            if (
                not self.decided_by_id
                or not self.decided_at
                or not self.decision_reason.strip()
            ):
                raise ValidationError(
                    "A final admission decision requires a reviewer, time, and reason."
                )
            if self.status == self.Status.REGISTERED:
                if not self.student_id or not self.registered_by_id or not self.registered_at:
                    raise ValidationError(
                        "A registered application requires a linked student, actor, and time."
                    )
            elif has_registration_details:
                raise ValidationError(
                    "Only registered applications can contain registration details."
                )

    def decide(self, *, decision, reason, reviewer):
        if self.status != self.Status.PENDING:
            raise ValidationError("Only pending applications can be decided.")
        if decision not in (self.Status.ACCEPTED, self.Status.DECLINED):
            raise ValidationError("Choose an accepted or declined decision.")
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError("A decision reason is required.")

        self.status = decision
        self.decision_reason = reason
        self.decided_by = reviewer
        self.decided_at = timezone.now()
        self.full_clean()
        self.save(
            update_fields=(
                "status",
                "decision_reason",
                "decided_by",
                "decided_at",
                "updated_at",
            )
        )

    def required_documents_verified(self):
        return not self.document_checklist.filter(
            is_required_snapshot=True,
            verified_at__isnull=True,
        ).exists()

    def register_student(self, *, student, actor):
        if self.status != self.Status.ACCEPTED:
            raise ValidationError("Only accepted applications can be registered.")
        if self.student_id:
            raise ValidationError("This application is already linked to a student.")
        if not self.required_documents_verified():
            raise ValidationError(
                "Verify all required documents before registering this student."
            )

        self.status = self.Status.REGISTERED
        self.student = student
        self.registered_by = actor
        self.registered_at = timezone.now()
        self.full_clean()
        self.save(
            update_fields=(
                "status",
                "student",
                "registered_by",
                "registered_at",
                "updated_at",
            )
        )

    def __str__(self):
        return f"{self.applicant_full_name} - {self.get_status_display()}"


class AdmissionDocumentRequirement(BaseModel):
    """A school-configured document requirement copied onto new applications."""

    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True, default="")
    is_required = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )

    class Meta:
        ordering = ["sort_order", "name"]

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        if not self.name:
            raise ValidationError({"name": "Enter a document name."})

    def __str__(self):
        return self.name


class AdmissionApplicationDocument(BaseModel):
    """Receipt and verification state for one application checklist item."""

    application = models.ForeignKey(
        AdmissionApplication,
        on_delete=models.CASCADE,
        related_name="document_checklist",
    )
    requirement = models.ForeignKey(
        AdmissionDocumentRequirement,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="application_checklist_items",
    )
    name_snapshot = models.CharField(max_length=150)
    description_snapshot = models.TextField(blank=True, default="")
    is_required_snapshot = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    received_at = models.DateTimeField(null=True, blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="received_admission_documents",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verified_admission_documents",
    )

    class Meta:
        ordering = ["sort_order", "name_snapshot"]
        constraints = [
            models.UniqueConstraint(
                fields=("application", "requirement"),
                name="admission_app_document_req_unique",
            ),
        ]

    def clean(self):
        super().clean()
        if bool(self.received_at) != bool(self.received_by_id):
            raise ValidationError(
                "Document receipt requires both an actor and a time."
            )
        if bool(self.verified_at) != bool(self.verified_by_id):
            raise ValidationError(
                "Document verification requires both an actor and a time."
            )
        if self.verified_at and not self.received_at:
            raise ValidationError("A document must be received before it is verified.")

    def record_received(self, *, actor):
        if self.received_at:
            return
        self.received_at = timezone.now()
        self.received_by = actor
        self.full_clean()
        self.save(update_fields=("received_at", "received_by", "updated_at"))

    def verify(self, *, actor):
        if not self.received_at:
            raise ValidationError("Record receipt before verifying this document.")
        if self.verified_at:
            return
        self.verified_at = timezone.now()
        self.verified_by = actor
        self.full_clean()
        self.save(update_fields=("verified_at", "verified_by", "updated_at"))

    def __str__(self):
        return f"{self.name_snapshot} — {self.application}"


class StudentProgressionRecord(BaseModel):
    """Auditable class promotion or end-of-school completion event."""

    class Event(models.TextChoices):
        PROMOTED = "promoted", "Promoted"
        PHASED_OUT = "phased_out", "Completed final year"

    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="progression_records",
    )
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="student_progression_records",
    )
    event = models.CharField(max_length=20, choices=Event.choices)
    from_class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="progressions_from",
    )
    to_class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="progressions_to",
    )
    effective_on = models.DateField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_progression_actions",
    )

    class Meta:
        ordering = ["-effective_on", "student__full_name"]
        indexes = [models.Index(fields=["student", "academic_year"])]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "academic_year", "event"],
                name="unique_student_progression_event_per_year",
            )
        ]

    def __str__(self):
        return f"{self.student} - {self.get_event_display()} ({self.academic_year})"


class StudentStatusRequest(BaseModel):
    """A student leaving the school or coming back, from request to outcome.

    Completed rows are the dated history of a student's exits and returns. The
    rules live in ``core.services.student_status``.
    """

    class Kind(models.TextChoices):
        TRANSFER_OUT = "transfer_out", "Transfer to another school"
        WITHDRAWAL = "withdrawal", "Withdrawal"
        READMISSION = "readmission", "Re-admission"

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for approval"
        COMPLETED = "completed", "Completed"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    class Reason(models.TextChoices):
        RELOCATION = "relocation", "Family moved"
        SCHOOL_CHANGE = "school_change", "Change of school or programme"
        FINANCIAL = "financial", "Financial reasons"
        PERSONAL = "personal", "Family or personal reasons"
        SCHOOL_DECISION = "school_decision", "Decision by the school"
        RETURNING = "returning", "Returning to this school"
        OTHER = "other", "Other"

    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="status_requests",
    )
    kind = models.CharField(max_length=15, choices=Kind.choices)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reason = models.CharField(max_length=20, choices=Reason.choices)
    details = models.TextField(blank=True, default="")
    effective_on = models.DateField(
        help_text="Last day at the school, or the first day back.",
    )
    destination_school = models.CharField(max_length=200, blank=True, default="")
    previous_status = models.CharField(
        max_length=20,
        choices=Student.EnrollmentStatus.choices,
        blank=True,
        default="",
        help_text="The student's status just before this request was completed.",
    )
    placement = models.JSONField(
        default=dict,
        blank=True,
        help_text="Class and housing left on exit, or given on re-admission.",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_status_requests",
    )
    requested_by_name = models.CharField(max_length=255, blank=True, default="")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="decided_student_status_requests",
    )
    decided_by_name = models.CharField(max_length=255, blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")
    self_decided = models.BooleanField(
        default=False,
        help_text="True when the person who made the request also finalised it.",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["status", "-created_at"],
                name="student_status_req_queue_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["student"],
                condition=models.Q(status="pending"),
                name="one_pending_status_request",
            ),
        ]

    @property
    def is_readmission(self):
        return self.kind == self.Kind.READMISSION

    def __str__(self):
        return f"{self.student} - {self.get_kind_display()} ({self.get_status_display()})"


class GuidanceCase(BaseModel):
    """A student the Counsellor is asked to help, from referral to closing (D31).

    Only Counsellors on the student's campus may read a case. The rules live in
    ``core.services.guidance``. These models are deliberately not in Django admin.
    """

    class Status(models.TextChoices):
        NEW = "new", "Waiting for the Counsellor"
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="guidance_cases",
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.NEW
    )
    follow_up_on = models.DateField(null=True, blank=True)
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="opened_guidance_cases",
    )
    opened_by_name = models.CharField(max_length=255, blank=True, default="")
    opened_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["status", "follow_up_on"], name="guidance_case_queue_idx"
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["student"],
                condition=~models.Q(status="closed"),
                name="one_active_guidance_case",
            ),
        ]

    def __str__(self):
        return f"Guidance case ({self.get_status_display()})"


class GuidanceReferral(BaseModel):
    """One member of staff asking the Counsellor to see a student."""

    class Topic(models.TextChoices):
        LEARNING = "learning", "Learning or grades"
        BEHAVIOUR = "behaviour", "Behaviour"
        ATTENDANCE = "attendance", "Attendance"
        FAMILY = "family", "Family or home"
        FRIENDS = "friends", "Friends or bullying"
        WELLBEING = "wellbeing", "Feelings or wellbeing"
        SAFETY = "safety", "Safety"
        FUTURE = "future", "Career or next school"
        OTHER = "other", "Something else"

    case = models.ForeignKey(
        GuidanceCase,
        on_delete=models.PROTECT,
        related_name="referrals",
    )
    topic = models.CharField(max_length=20, choices=Topic.choices)
    details = models.TextField()
    referred_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="guidance_referrals",
    )
    referred_by_name = models.CharField(max_length=255, blank=True, default="")
    received_at = models.DateTimeField(
        null=True, blank=True, help_text="When a Counsellor confirmed reading it."
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return "Guidance referral"


class GuidanceNote(BaseModel):
    """A Counsellor's dated entry on a case. Entries are never changed (D31)."""

    class Kind(models.TextChoices):
        NOTE = "note", "Private note"
        OUTCOME = "outcome", "Outcome shared with referrers"
        CLOSED = "closed", "Case closed"
        REOPENED = "reopened", "Case reopened"

    case = models.ForeignKey(
        GuidanceCase,
        on_delete=models.PROTECT,
        related_name="notes",
    )
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.NOTE)
    text = models.TextField(blank=True, default="")
    follow_up_on = models.DateField(null=True, blank=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="guidance_notes",
    )
    author_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Guidance notes cannot be changed. Add a new note.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Guidance notes cannot be deleted.")

    def __str__(self):
        return "Guidance note"


class ParentConversation(BaseModel):
    """Auditable record of a school-to-family or family-to-school conversation."""

    class Channel(models.TextChoices):
        PHONE_CALL = "phone", "Phone Call"
        IN_PERSON = "in_person", "In-Person Meeting"
        SMS = "sms", "SMS Exchange"
        OFFICIAL_LETTER = "letter", "Official Letter / Notice"
        HOME_VISIT = "home_visit", "Home Visit"
        OTHER = "other", "Other"

    class Initiator(models.TextChoices):
        SCHOOL = "school", "Initiated by School"
        PARENT = "parent", "Initiated by Parent/Guardian"

    class Outcome(models.TextChoices):
        RESOLVED = "resolved", "Resolved / Agreed"
        PENDING_ACTION = "pending_action", "Action Required"
        ESCALATED = "escalated", "Escalated to Administration"
        UNREACHABLE = "unreachable", "Unreachable / No Answer"

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="parent_conversations",
    )
    guardian = models.ForeignKey(
        Guardian,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversations",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.PROTECT,
        related_name="parent_conversations",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="logged_parent_conversations",
    )
    channel = models.CharField(
        max_length=20,
        choices=Channel.choices,
        default=Channel.PHONE_CALL,
    )
    initiated_by = models.CharField(
        max_length=10,
        choices=Initiator.choices,
        default=Initiator.SCHOOL,
    )
    contact_phone = models.CharField(
        max_length=17,
        blank=True,
        help_text="Phone number dialed or messaged.",
    )
    summary = models.CharField(
        max_length=255,
        help_text="Brief subject or reason for the conversation.",
    )
    notes = models.TextField(help_text="Detailed notes and discussion points.")
    outcome = models.CharField(
        max_length=20,
        choices=Outcome.choices,
        default=Outcome.RESOLVED,
    )
    follow_up_date = models.DateField(null=True, blank=True)
    follow_up_completed = models.BooleanField(default=False)
    attachment = models.FileField(
        upload_to=parent_conversation_attachment_upload_to,
        null=True,
        blank=True,
    )

    # How the notes of a thread that the school's exeat messages start begin.
    AUTOMATIC_NOTES = "Automated SMS thread for exeat"

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Parent Conversation"
        verbose_name_plural = "Parent Conversations"
        indexes = [
            models.Index(fields=["student", "academic_term"]),
            models.Index(fields=["follow_up_date", "follow_up_completed"]),
        ]

    def clean(self):
        super().clean()
        if not self.student_id:
            return

        if self._state.adding:
            from core.services.calendar_guard import resolve_operational_term

            resolve_operational_term(self, student=self.student)

    def save(self, *args, **kwargs):
        # The term is a required field, so bind it before full_clean() performs
        # field validation. clean() then validates that the bound term is
        # still the school's active calendar.
        if not self.academic_term_id and self.student_id:
            from core.services.calendar_guard import get_active_academic_term

            self.academic_term = get_active_academic_term(self.student)
        self.full_clean()
        super().save(*args, **kwargs)

    @classmethod
    def automatic_q(cls):
        return models.Q(
            channel=cls.Channel.SMS, notes__startswith=cls.AUTOMATIC_NOTES
        )

    @staticmethod
    def follow_up_due_q():
        return models.Q(
            follow_up_date__lte=timezone.localdate(), follow_up_completed=False
        )

    def __str__(self):
        return f"{self.student} - {self.summary} ({self.get_channel_display()})"


# Single source of truth for matching a student's gender to a dormitory block.
# Student.clean(), the registration form, and the dependent-options view all use
# this so the offered choices and the validation can never disagree.
DORMITORY_GENDER_BY_STUDENT_GENDER = {
    Student.Gender.MALE: Dormitory.GenderBlock.MALE,
    Student.Gender.FEMALE: Dormitory.GenderBlock.FEMALE,
}


class Exeat(BaseModel):
    """Core Exeat request and approval lifecycle (Housemaster & Student Workflow)."""

    class ExeatType(models.TextChoices):
        MEDICAL = "Medical", "Medical Exeat"
        TOWN = "Town", "Town Day Exeat"
        WEEKEND = "Weekend", "Weekend Exeat"
        EMERGENCY = "Emergency", "Emergency / Personal Exeat"
        VACATION = "Vacation", "End of Term / Vacation Exeat"

    class Status(models.TextChoices):
        PENDING = "Pending", "Pending Approval"
        APPROVED = "Approved", "Approved (Pass Issued)"
        REJECTED = "Rejected", "Rejected"
        CANCELLED = "Cancelled", "Cancelled"

    class GuardianDecision(models.TextChoices):
        APPROVED = "approved", "Guardian consented"
        REJECTED = "rejected", "Guardian declined consent"

    exeat_number = models.CharField(
        max_length=30,
        unique=True,
        editable=False,
        help_text="Auto-generated exeat reference number e.g. EXT-20261004-A1B2",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="exeats",
        help_text="Student requesting leave.",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exeats",
    )
    exeat_type = models.CharField(
        max_length=20, choices=ExeatType.choices, default=ExeatType.MEDICAL
    )
    category = models.ForeignKey(
        "ExeatCategory",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exeats",
        help_text="Optional configurable category. Legacy exeat_type remains for compatibility.",
    )
    reason = models.TextField(help_text="Detailed reason for leave request.")
    destination = models.CharField(
        max_length=200, help_text="Destination address or town during leave."
    )

    # Scheduled Travel Timestamps
    expected_departure = models.DateTimeField(
        help_text="Scheduled departure date & time."
    )
    expected_return = models.DateTimeField(help_text="Scheduled return date & time.")

    # Status & Approvals
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    approved_by = models.ForeignKey(
        HouseMaster,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_exeats",
        help_text="Housemaster / Senior Housemaster who signed off this pass (Approved only).",
    )
    approved_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_exeats_by_user",
        help_text=(
            "Authenticated authorizer for medical or emergency overrides where "
            "the approver does not hold a HouseMaster profile."
        ),
    )
    approver_name_snapshot = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )
    decision_actor_name_snapshot = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )
    decided_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Immutable timestamp when the request was approved, rejected, or cancelled.",
    )
    is_emergency_override = models.BooleanField(
        default=False,
        help_text="True when approval used the documented emergency-override path.",
    )
    policy_override_reason = models.TextField(
        blank=True,
        help_text="Required explanation when an authorized exception overrides a restricted period.",
    )
    policy_evaluation = models.JSONField(
        default=dict,
        blank=True,
        help_text="Last evaluated category and academic-period restriction result.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="drafted_exeats",
        help_text="Staff member who originally drafted / submitted this leave request (audit trail).",
    )
    approval_remarks = models.TextField(
        blank=True, null=True, help_text="Housemaster's notes or conditions."
    )
    guardian_decision = models.CharField(
        max_length=10,
        choices=GuardianDecision.choices,
        default="",
        blank=True,
        help_text=(
            "The guardian's answer to this pending request. Consent only — it "
            "does not approve or reject the pass itself."
        ),
    )
    guardian_decided_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the guardian answered the decision link.",
    )
    guardian_decision_phone = models.CharField(
        max_length=17,
        blank=True,
        default="",
        help_text="Guardian number the decision link was addressed to.",
    )
    guardian_decision_token_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        help_text=(
            "SHA-256 of the one-time decision link token. Retained after an "
            "answer so the used-link page can report that it was already answered; "
            "guardian_decision blocks replay. Reissued links replace the hash."
        ),
    )
    guardian_decision_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="The decision link stops working at this time.",
    )
    class GuardianDecisionChannel(models.TextChoices):
        LINK = "link", "Online SMS link"
        PHONE_CALL = "phone_call", "Staff phone call"

    guardian_decision_channel = models.CharField(
        max_length=20,
        choices=GuardianDecisionChannel.choices,
        blank=True,
        default="",
        help_text="Channel through which guardian consent was recorded.",
    )
    guardian_decision_recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="recorded_guardian_decisions",
        help_text="Staff member who recorded guardian phone consent.",
    )
    guardian_decision_recorded_by_name_snapshot = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Historical display name of staff member who recorded phone consent.",
    )
    guardian_decision_notes = models.CharField(
        max_length=280,
        blank=True,
        default="",
        help_text="Optional staff call notes when recording verbal guardian consent.",
    )
    is_active = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "True while this Approved pass has no recorded return. "
            "Enforced by a per-student partial unique constraint."
        ),
    )

    class Meta:
        ordering = ["-expected_departure"]
        verbose_name = "Exeat / Leave Pass"
        verbose_name_plural = "Exeats / Leave Passes"
        indexes = [
            models.Index(fields=["exeat_number"]),
            models.Index(fields=["status", "expected_return"]),
            models.Index(fields=["-created_at"], name="core_exeat_created_at_desc"),
            models.Index(fields=["student", "status"], name="core_exeat_student_status"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["student"],
                condition=models.Q(is_active=True),
                name="unique_active_exeat_per_student",
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(status="Approved", guardian_decision="rejected")
                    | models.Q(is_emergency_override=True)
                ),
                name="approved_exeat_guardian_rejection_override",
            ),
        ]

    def clean(self):
        super().clean()
        category = getattr(self, "category", None)
        if category:
            category_exeat_type = (
                self.ExeatType.MEDICAL
                if getattr(category, "code", "").lower() == "medical"
                else category.legacy_exeat_type
            )
            if category_exeat_type:
                self.exeat_type = category_exeat_type

        if self.expected_departure and self.expected_return:
            from core.services.exeat_times import validate_exeat_schedule

            allow_night_pending = (
                self.status == self.Status.PENDING
                and (
                    self.exeat_type == self.ExeatType.EMERGENCY
                    or (
                        getattr(self, "category", None)
                        and getattr(
                            self.category,
                            "allows_restricted_override",
                            False,
                        )
                    )
                )
            )
            validate_exeat_schedule(
                self.expected_departure,
                self.expected_return,
                category=getattr(self, "category", None),
                is_emergency_override=self.is_emergency_override,
                allow_night_pending=allow_night_pending,
                enforce_window=self._state.adding,
            )

        if self._state.adding:
            if self.student_id:
                from core.services.calendar_guard import resolve_operational_term

                resolve_operational_term(self, student=self.student)

            from tenancy.entitlements import (
                feature_enabled,
                feature_fits_school_level,
                feature_unavailable_message,
            )

            # feature_enabled checks the school's levels too.
            if not feature_enabled("exeat_gate"):
                if not feature_fits_school_level("exeat_gate"):
                    raise ValidationError(feature_unavailable_message("exeat_gate"))
                raise ValidationError(
                    "This tenant's subscription does not include exeat management."
                )
            if self.student_id and self.student.school_level in BASIC_SCHOOL_LEVELS:
                raise ValidationError(
                    {"student": "Exeats are only for SHS and SHTS students."}
                )
            if (
                self.student_id
                and getattr(self, "student", None)
                and self.student.residency == Student.ResidencyStatus.DAY
            ):
                raise ValidationError(
                    {
                        "student": "Day students do not require boarding exeat passes."
                    }
                )
            if (
                self.student_id
                and getattr(self, "student", None)
                and self.student.status == Student.EnrollmentStatus.COMPLETED
            ):
                raise ValidationError(
                    {"student": "Completed students cannot receive new exeat passes."}
                )

        if (
            self.status == self.Status.APPROVED
            and self.guardian_decision == self.GuardianDecision.REJECTED
            and not self.is_emergency_override
        ):
            raise ValidationError(
                {
                    "guardian_decision": (
                        "A guardian rejection blocks ordinary approval. Use the "
                        "documented emergency override if the departure must proceed."
                    )
                }
            )
        if self.status == self.Status.REJECTED:
            self.approved_by = None

        # 3. Require an authorizer when status is Approved. A HouseMaster
        # profile is preferred for ordinary leave; a named user is allowed for
        # medical/emergency override paths where the authorizer has no
        # HouseMaster record.
        if self.status == self.Status.APPROVED and not (
            self.approved_by_id or self.approved_by_user_id
        ):
            raise ValidationError(
                {
                    "approved_by": (
                        "An approving Housemaster or named authorizer must be "
                        "specified when issuing an exeat pass."
                    )
                }
            )

        # 3b. General emergency passes must use the documented override path so
        # the immediate reason and the 24-hour post-hoc review always exist (D2).
        if (
            self.status == self.Status.APPROVED
            and self.exeat_type == self.ExeatType.EMERGENCY
            and not self.is_emergency_override
        ):
            raise ValidationError(
                {
                    "is_emergency_override": (
                        "A general emergency pass must be approved through the "
                        "emergency override workflow so the reason and 24-hour "
                        "review are recorded."
                    )
                }
            )

        # 4. Jurisdiction guard: the signatory Housemaster must actually have authority over this student's house.
        if (
            self.status == self.Status.APPROVED
            and self.approved_by_id
            and self.student_id
        ):
            hm = self.approved_by
            if not hm.is_senior_housemaster:
                student_house_id = (
                    self.student.house_id
                    if getattr(self.student, "house_id", None)
                    else None
                )
                if hm.house_id is None:
                    # Non-senior Housemaster with no assigned house cannot approve anything
                    raise ValidationError(
                        {
                            "approved_by": f"{hm.full_name} is not assigned to a House and is not the Senior Housemaster. "
                            f"Only the student's Housemaster or the Senior Housemaster can approve this pass."
                        }
                    )
                if student_house_id is not None and hm.house_id != student_house_id:
                    raise ValidationError(
                        {
                            "approved_by": f"Jurisdiction error: {hm.full_name} is the Housemaster for {hm.house.name}, "
                            f"but this student belongs to {self.student.house.name if self.student.house else 'an unassigned House'}. "
                            f"Approval is restricted to the student's own Housemaster or the Senior Housemaster."
                        }
                    )

        # 4b. Named-user authorizers are checked against their scoped role.
        if (
            self.status == self.Status.APPROVED
            and self.approved_by_user_id
            and not self.approved_by_id
            and self.student_id
        ):
            profile = get_user_profile(self.approved_by_user)
            # An administrator's earlier approval stays valid after the school
            # names a Headmaster. The approval services apply the current rule.
            if profile is None or not (
                profile.is_admin or profile.can_approve_exeat(self)
            ):
                raise ValidationError(
                    {
                        "approved_by_user": (
                            "This user is not authorized to approve this exeat. "
                            "Medical leads may approve medical passes only; ordinary "
                            "and general emergency passes require the student's "
                            "Housemaster, the Senior Housemaster, or an administrator."
                        )
                    }
                )

        # 5. One active (Approved and unreturned) pass per student (F-02).
        # The database partial unique constraint is the final guard for
        # concurrent approvals; this check provides a clear, actionable error.
        if self.status == self.Status.APPROVED and self.student_id:
            conflicting = Exeat.objects.filter(
                student_id=self.student_id,
                is_active=True,
            )
            if self.pk:
                conflicting = conflicting.exclude(pk=self.pk)
            conflict = conflicting.order_by("expected_departure").first()
            if conflict is not None:
                raise ValidationError(
                    {
                        "status": (
                            "This student already has an active approved pass "
                            f"({conflict.exeat_number}). Record the return or "
                            "cancel that pass before approving another."
                        )
                    }
                )

    def _compute_is_active(self):
        """Return whether this pass is Approved with no recorded return."""
        if self.status != self.Status.APPROVED or not self.pk:
            return False

        reconciliation = (
            ExeatReconciliation.objects.filter(exeat_id=self.pk)
            .only("outcome", "actual_return")
            .first()
        )
        if reconciliation is not None:
            return bool(
                reconciliation.outcome == ExeatReconciliation.Outcome.STUDENT_OUT
                and reconciliation.actual_return is None
            )

        movement = (
            ExeatMovement.objects.filter(exeat_id=self.pk).only("actual_return").first()
        )
        return not (movement is not None and movement.actual_return is not None)

    @classmethod
    def refresh_active_state(cls, exeat_id):
        """Recompute and persist one pass's active flag after a movement change."""
        if not exeat_id:
            return None
        exeat = cls.objects.filter(pk=exeat_id).first()
        if exeat is None:
            return None
        expected_state = exeat._compute_is_active()
        if exeat.is_active != expected_state:
            cls.objects.filter(pk=exeat_id).update(
                is_active=expected_state,
                updated_at=timezone.now(),
            )
            exeat.is_active = expected_state
        return exeat

    def save(self, *args, **kwargs):
        # 1. Auto-generate unique Exeat Pass Number on creation
        if not self.exeat_number:
            self.exeat_number = _unique_reference(Exeat, "exeat_number", "EXT")

        if self.status == self.Status.APPROVED and not self.approver_name_snapshot:
            if self.approved_by_id:
                self.approver_name_snapshot = self.approved_by.full_name
            elif self.approved_by_user_id:
                self.approver_name_snapshot = self._user_display_name(
                    self.approved_by_user
                )
        elif (
            self.status in (self.Status.REJECTED, self.Status.CANCELLED)
            and not self.decision_actor_name_snapshot
            and self.approved_by_user_id
        ):
            self.decision_actor_name_snapshot = self._user_display_name(
                self.approved_by_user
            )

        # 2. Record the decision time once. Reports must not use updated_at,
        # which moves whenever an unrelated field is edited later (F-20).
        if (
            self.status
            in (self.Status.APPROVED, self.Status.REJECTED, self.Status.CANCELLED)
            and self.decided_at is None
        ):
            self.decided_at = timezone.now()

        # Keep the database guard in sync with the request state before the
        # model constraint validation runs. Exeat.clean() also binds and
        # validates the operational academic term.
        self.is_active = self._compute_is_active()
        self.full_clean()
        if kwargs.get("update_fields") is not None:
            update_fields = set(kwargs["update_fields"])
            if self.status == self.Status.REJECTED:
                update_fields.add("approved_by")
            if self.status == self.Status.APPROVED:
                update_fields.add("approver_name_snapshot")
            if self.status in (self.Status.REJECTED, self.Status.CANCELLED):
                update_fields.add("decision_actor_name_snapshot")
            kwargs["update_fields"] = update_fields
        super().save(*args, **kwargs)

    @staticmethod
    def _user_display_name(user):
        return user.get_full_name() or user.get_username()

    @property
    def approver_display(self):
        """Return the authorizer for display, supporting both approval paths."""
        if self.approved_by_id:
            return self.approved_by.full_name
        if self.approver_name_snapshot:
            return self.approver_name_snapshot
        if self.approved_by_user_id:
            return self._user_display_name(self.approved_by_user)
        return "—"

    @property
    def decision_actor_display(self):
        if self.decision_actor_name_snapshot:
            return self.decision_actor_name_snapshot
        if self.approved_by_user_id:
            return self._user_display_name(self.approved_by_user)
        return "—"

    @property
    def is_approved(self):
        return self.status == self.Status.APPROVED

    @property
    def wait_hours(self):
        """Hours elapsed since this exeat request was created."""
        if not self.created_at:
            return 0
        delta = timezone.now() - self.created_at
        return max(0, delta.total_seconds() / 3600)

    @property
    def current_state(self):
        """Dynamic helper combining request status and gate movement state safely."""
        if self.status != self.Status.APPROVED:
            return self.get_status_display()
        try:
            return self.reconciliation.state_display
        except ObjectDoesNotExist:
            pass
        try:
            return self.movement.state_display
        except ObjectDoesNotExist:
            return self._scheduled_movement_state()

    def _scheduled_movement_state(self, now=None):
        now = now or timezone.now()
        if now >= self.expected_return:
            return "Pass Unresolved"
        if now >= self.expected_departure:
            return "Departure Not Recorded"
        return "Awaiting Departure"

    def __str__(self):
        return f"{self.exeat_number} - {self.student.full_name} ({self.get_exeat_type_display()})"


class ExeatMovement(BaseModel):
    """Gate control log tracking real-time departures and arrivals (Security/Gate Workflow)."""

    class Handover(models.TextChoices):
        CONTACT = "contact", "One of the child's contacts"
        ALONE = "alone", "Left on their own"
        OTHER = "other", "Someone else, approved by the office"

    exeat = models.OneToOneField(
        Exeat,
        on_delete=models.CASCADE,
        related_name="movement",
        help_text="Associated approved exeat pass.",
    )
    actual_departure = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when student exited the school gate.",
    )
    actual_return = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when student returned through the gate.",
    )
    departure_recorded_by = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Gate officer or master name/ID snapshot for display.",
    )
    return_recorded_by = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Gate officer or master name/ID snapshot for display.",
    )
    departure_recorded_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exeat_departures_recorded",
        help_text="Authenticated staff account that recorded the departure.",
    )
    return_recorded_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exeat_returns_recorded",
        help_text="Authenticated staff account that recorded the return.",
    )
    # Who took the child at departure (D46). The details are copied, so the
    # record still reads the same after a contact is changed.
    handover_kind = models.CharField(
        max_length=10, choices=Handover.choices, blank=True, default=""
    )
    collector_name = models.CharField(max_length=200, blank=True, default="")
    collector_relationship = models.CharField(max_length=40, blank=True, default="")
    collector_phone = models.CharField(max_length=30, blank=True, default="")
    handover_note = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Who at the office approved a person who is not a contact.",
    )

    class Meta:
        verbose_name = "Exeat Gate Log"
        verbose_name_plural = "Exeat Gate Logs"
        indexes = [
            models.Index(
                fields=["exeat"],
                condition=models.Q(
                    actual_departure__isnull=False,
                    actual_return__isnull=True,
                ),
                name="core_exeatmov_currently_out",
            ),
        ]

    @property
    def collected_by_label(self):
        """Who the child left with, or "" when it was not recorded."""
        if self.handover_kind == self.Handover.ALONE:
            return self.Handover.ALONE.label
        if not self.collector_relationship:
            return self.collector_name
        return f"{self.collector_name} ({self.collector_relationship})"

    def clean(self):
        super().clean()
        # 1. Gate movement can only be created for APPROVED exeats
        if self.exeat_id and self.exeat.status != Exeat.Status.APPROVED:
            raise ValidationError(
                {
                    "exeat": f"Cannot record gate movements for exeat pass '{self.exeat.exeat_number}' because it is {self.exeat.get_status_display()}."
                }
            )

        # 2. Return timestamp must be after departure timestamp
        if self.actual_departure and self.actual_return:
            if self.actual_return <= self.actual_departure:
                raise ValidationError(
                    {
                        "actual_return": "Actual return time must be after actual departure time."
                    }
                )

        # 3. Cannot log return before departure is logged
        if self.actual_return and not self.actual_departure:
            raise ValidationError(
                {
                    "actual_return": "Cannot log return timestamp before actual departure has been logged."
                }
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        # A recorded return releases the student's single active pass.
        Exeat.refresh_active_state(self.exeat_id)

    @property
    def is_currently_out(self):
        """Returns True if student has departed but not yet returned."""
        return self.actual_departure is not None and self.actual_return is None

    @property
    def is_overdue(self):
        """Returns True if student is currently out past their expected return datetime."""
        if self.is_currently_out and self.exeat.expected_return:
            return timezone.now() >= self.exeat.expected_return
        return False

    @property
    def state_display(self):
        """Returns readable state badge string for frontend rendering."""
        if self.actual_return:
            return "Returned"
        if self.is_overdue:
            return "OVERDUE (Student Out)"
        if self.is_currently_out:
            return "Active (Student Out)"
        if self.exeat.status == Exeat.Status.APPROVED:
            return self.exeat._scheduled_movement_state()
        return "Pending Departure"

    def __str__(self):
        return f"Gate Log: {self.exeat.exeat_number} - {self.state_display}"


class GateScanLog(BaseModel):
    """
    Audit log of QR and barcode scans performed at the gate terminal.
    Tracks repetitive scans and facilitates revealing the last exeat status.
    """

    class ScanResult(models.TextChoices):
        APPROVED_AWAITING_EXIT = "awaiting_exit", "Approved Pass (Awaiting Exit)"
        CURRENTLY_OUT = "currently_out", "Student Currently Out (Awaiting Return)"
        RETURNED = "returned", "Pass Completed / Returned"
        INVALID_OR_NOT_FOUND = "not_found", "No Pass / Not Found"
        MULTIPLE_MATCHES = "multiple_matches", "Multiple Matches"

    officer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gate_scans",
        help_text="Gate officer or user who scanned the pass or student card.",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="gate_scans",
        help_text="Student identified by the scan, if resolved.",
    )
    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gate_scans",
        help_text="Exeat pass verified during the scan, if resolved.",
    )
    raw_query = models.CharField(
        max_length=255,
        help_text="Raw scanned text, QR payload, exeat code, or admission number.",
    )
    scan_result = models.CharField(
        max_length=30,
        choices=ScanResult.choices,
        default=ScanResult.INVALID_OR_NOT_FOUND,
    )
    gate_station = models.CharField(
        max_length=100,
        default="Main Gate",
        help_text="Checkpoint or gate where the scan occurred.",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Gate Scan Log"
        verbose_name_plural = "Gate Scan Logs"
        indexes = [
            models.Index(fields=["raw_query", "-created_at"]),
            models.Index(fields=["student", "-created_at"]),
            models.Index(fields=["officer", "-created_at"]),
        ]

    def __str__(self):
        return f"Scan: {self.raw_query} ({self.get_scan_result_display()}) at {self.created_at:%Y-%m-%d %H:%M}"


class GateVisitorLog(BaseModel):
    """
    Campus visitor and visiting-day entry/exit tracking at the gate.
    Logged by Gate Officers with optional student linkage and sign-out timestamps.
    """

    class Relationship(models.TextChoices):
        PARENT = "Parent/Guardian", "Parent / Guardian"
        RELATIVE = "Relative", "Relative / Family"
        OFFICIAL = "Official/GES", "Official / GES / Inspectorate"
        VENDOR = "Vendor/Contractor", "Vendor / Contractor / Supplier"
        ALUMNI = "Old Student/Alumni", "Old Student / Alumni"
        OTHER = "Other", "Other"

    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="gate_visitors",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gate_visitors",
        help_text="Student being visited, if applicable.",
    )
    visitor_name = models.CharField(max_length=150, help_text="Full name of visitor.")
    visitor_phone = models.CharField(max_length=30, help_text="Contact phone number.")
    visitor_id_number = models.CharField(
        max_length=50, blank=True, default="", help_text="Ghana Card, Voter ID, etc."
    )
    relationship = models.CharField(
        max_length=50, choices=Relationship.choices, default=Relationship.PARENT
    )
    purpose = models.CharField(max_length=255, help_text="Reason for campus visit.")
    host_name = models.CharField(
        max_length=150, blank=True, default="", help_text="Staff or department hosting the visitor."
    )
    badge_number = models.CharField(
        max_length=30, blank=True, default="", help_text="Visitor pass or badge number issued."
    )
    checked_in_at = models.DateTimeField(default=timezone.now)
    checked_out_at = models.DateTimeField(null=True, blank=True)
    logged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="logged_gate_visitors",
    )
    logged_by_name_snapshot = models.CharField(max_length=255, blank=True, default="")
    checked_out_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checked_out_gate_visitors",
    )
    checked_out_by_name_snapshot = models.CharField(max_length=255, blank=True, default="")
    gate_station = models.CharField(max_length=100, default="Main Gate")
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-checked_in_at"]
        verbose_name = "Gate Visitor Log"
        verbose_name_plural = "Gate Visitor Logs"
        indexes = [
            models.Index(fields=["-checked_in_at"]),
            models.Index(fields=["student", "-checked_in_at"]),
            models.Index(fields=["checked_out_at"]),
        ]

    # Set by the gate page once the school office has approved a blocked visitor.
    office_approved = False

    def _refuse_blocked_visitor(self):
        from core.services.student_contacts import (
            BLOCKED_VISITOR_MESSAGE,
            blocked_match,
        )

        if (
            self._state.adding
            and self.student_id
            and not self.office_approved
            and blocked_match(
                self.student_id, name=self.visitor_name, phones=(self.visitor_phone,)
            )
        ):
            raise ValidationError(BLOCKED_VISITOR_MESSAGE)

    def clean(self):
        super().clean()
        self._refuse_blocked_visitor()

    def save(self, *args, **kwargs):
        self._refuse_blocked_visitor()
        super().save(*args, **kwargs)

    def __str__(self):
        status = "On Campus" if not self.checked_out_at else "Departed"
        return f"Visitor: {self.visitor_name} ({self.relationship}) - {status}"

    @property
    def is_on_campus(self):
        return self.checked_out_at is None


class MovementConcernReport(BaseModel):
    """A public QR-scan report for school staff to review."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        REVIEWED = "reviewed", "Reviewed"

    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="movement_concern_reports",
    )
    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="movement_concern_reports",
    )
    details = models.TextField(
        validators=[MaxLengthValidator(1000)],
        help_text="Optional details supplied by the person scanning the QR code.",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.OPEN,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_movement_concerns",
    )
    reviewed_by_name = models.CharField(max_length=255, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(
        blank=True, default="", help_text="What staff did about the report."
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Public Movement Concern Report"
        verbose_name_plural = "Public Movement Concern Reports"

    def __str__(self):
        return f"Movement concern for {self.student} ({self.get_status_display()})"


class ExeatReconciliation(BaseModel):
    """Audited staff resolution for an approved pass with missing gate records."""

    class Outcome(models.TextChoices):
        UNUSED = "unused", "Pass not used"
        STUDENT_OUT = "student_out", "Student travelled and is still out"
        RETURNED = "returned", "Student travelled and has returned"

    exeat = models.OneToOneField(
        Exeat,
        on_delete=models.CASCADE,
        related_name="reconciliation",
    )
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    actual_departure = models.DateTimeField(null=True, blank=True)
    actual_return = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(
        help_text="Evidence or explanation for reconciling missing gate records."
    )
    reconciled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reconciled_exeats",
    )
    return_recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reconciled_exeat_returns",
    )

    class Meta:
        verbose_name = "Exeat Movement Reconciliation"
        verbose_name_plural = "Exeat Movement Reconciliations"
        indexes = [
            models.Index(
                fields=["exeat"],
                condition=models.Q(outcome="student_out", actual_return__isnull=True),
                name="core_exeatrecon_currently_out",
            ),
        ]

    def clean(self):
        super().clean()
        if self.exeat_id and self.exeat.status != Exeat.Status.APPROVED:
            raise ValidationError({"exeat": "Only approved exeats can be reconciled."})

        movement = (
            ExeatMovement.objects.filter(exeat_id=self.exeat_id).first()
            if self.exeat_id
            else None
        )
        if movement and (movement.actual_departure or movement.actual_return):
            raise ValidationError(
                {"exeat": "A pass with recorded gate movement cannot be reconciled."}
            )

        if self.outcome == self.Outcome.UNUSED:
            if self.actual_departure or self.actual_return:
                raise ValidationError(
                    {"outcome": "An unused pass cannot have travel timestamps."}
                )
        elif self.outcome == self.Outcome.STUDENT_OUT:
            if not self.actual_departure:
                raise ValidationError(
                    {
                        "actual_departure": "Record the confirmed or best-known departure time."
                    }
                )
            if self.actual_return:
                raise ValidationError(
                    {"actual_return": "A student still out cannot have a return time."}
                )
        elif self.outcome == self.Outcome.RETURNED:
            if not self.actual_departure:
                raise ValidationError(
                    {
                        "actual_departure": "Record the confirmed or best-known departure time."
                    }
                )
            if not self.actual_return:
                raise ValidationError(
                    {"actual_return": "Record the confirmed or best-known return time."}
                )

        if (
            self.actual_departure
            and self.actual_return
            and self.actual_return <= self.actual_departure
        ):
            raise ValidationError(
                {"actual_return": "Actual return must be after actual departure."}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        # UNUSED/RETURNED reconciliations release the student; STUDENT_OUT
        # keeps the pass active until a return is recorded.
        Exeat.refresh_active_state(self.exeat_id)

    @property
    def state_display(self):
        if self.outcome == self.Outcome.UNUSED:
            return "Pass Unused"
        if self.outcome == self.Outcome.RETURNED:
            return "Returned (Reconciled)"
        if timezone.now() >= self.exeat.expected_return:
            return "OVERDUE (Reconciled)"
        return "Student Out (Reconciled)"

    def __str__(self):
        return (
            f"Reconciliation: {self.exeat.exeat_number} ({self.get_outcome_display()})"
        )


class ExeatScheduleChange(BaseModel):
    """Append-only record of a formal change to an exeat's travel window."""

    class ChangeType(models.TextChoices):
        RESCHEDULE = "reschedule", "Rescheduled by authorized staff"
        EARLY_DEPARTURE = "early_departure", "Approved early departure"

    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.CASCADE,
        related_name="schedule_changes",
    )
    change_type = models.CharField(
        max_length=20,
        choices=ChangeType.choices,
        default=ChangeType.RESCHEDULE,
    )
    previous_departure = models.DateTimeField()
    previous_return = models.DateTimeField()
    new_departure = models.DateTimeField()
    new_return = models.DateTimeField()
    reason = models.TextField()
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exeat_schedule_changes",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Exeat Schedule Change"
        verbose_name_plural = "Exeat Schedule Changes"

    def clean(self):
        super().clean()
        if not (self.reason or "").strip():
            raise ValidationError({"reason": "Record why the schedule changed."})
        if self.new_departure and self.new_return:
            if self.new_return <= self.new_departure:
                raise ValidationError(
                    {"new_return": "The new return time must be after departure."}
                )
        if self.previous_departure and self.previous_return:
            if self.previous_return <= self.previous_departure:
                raise ValidationError(
                    {"previous_return": "The previous schedule is invalid."}
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.exeat.exeat_number}: {self.previous_departure} → {self.new_departure}"


class ExeatConfirmation(BaseModel):
    """A category-required confirmation attached to an exeat request."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"
        NOT_REQUIRED = "not_required", "Not Required"

    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.CASCADE,
        related_name="confirmations",
    )
    confirmation_type = models.CharField(max_length=40)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )
    requested_role = models.CharField(max_length=30, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exeat_confirmations",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["exeat", "confirmation_type"],
                name="unique_exeat_confirmation_type",
            )
        ]

    def clean(self):
        super().clean()
        if self.status == self.Status.CONFIRMED and self.confirmed_by_id is None:
            raise ValidationError(
                {"confirmed_by": "Confirmed confirmations must record the confirmer."}
            )

    def __str__(self):
        return f"{self.exeat.exeat_number}: {self.confirmation_type} ({self.status})"


class ExeatReview(BaseModel):
    """Post-hoc review item for an emergency override or after-hours medical approval."""

    class ReviewType(models.TextChoices):
        EMERGENCY_OVERRIDE = "emergency_override", "Emergency override"
        MEDICAL_AFTER_HOURS = "medical_after_hours", "After-hours medical approval"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        REVIEWED = "reviewed", "Reviewed"
        ESCALATED = "escalated", "Escalated"

    class Outcome(models.TextChoices):
        UPHELD = "upheld", "Upheld - the emergency action was justified"
        ESCALATED = "escalated", "Escalated for further action"
        REJECTED = "rejected", "Not justified - follow-up required"

    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    review_type = models.CharField(max_length=30, choices=ReviewType.choices)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reason = models.TextField(
        help_text="Immediate reason recorded by the authorizing staff member."
    )
    authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="authorized_exeat_reviews",
    )
    authorized_at = models.DateTimeField(default=timezone.now)
    due_at = models.DateTimeField()
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_exeat_reviews",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=12, choices=Outcome.choices, blank=True)
    review_notes = models.TextField(blank=True)

    class Meta:
        ordering = ["due_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["exeat", "review_type"],
                name="unique_exeat_review_type",
            )
        ]
        verbose_name = "Exeat Review"
        verbose_name_plural = "Exeat Reviews"

    def clean(self):
        super().clean()
        if not (self.reason or "").strip():
            raise ValidationError(
                {
                    "reason": "A reason is required for every emergency or after-hours approval."
                }
            )
        if self.authorized_at and self.due_at and self.due_at <= self.authorized_at:
            raise ValidationError(
                {"due_at": "The review deadline must be in the future."}
            )
        if self.status != self.Status.PENDING:
            if not self.reviewed_by_id or not self.reviewed_at or not self.outcome:
                raise ValidationError(
                    {
                        "status": (
                            "A completed review requires a reviewer, review time, "
                            "and outcome."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        if not self.authorized_at:
            self.authorized_at = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def is_overdue(self):
        return self.status == self.Status.PENDING and timezone.now() >= self.due_at

    def __str__(self):
        return f"{self.exeat.exeat_number} - {self.get_review_type_display()}"


class GateDutyAssignment(BaseModel):
    """Time-bound gate shift or temporary cover assignment."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="gate_duty_assignments",
    )
    gate_name = models.CharField(max_length=100, default="Main Gate")
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField()
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_gate_duty_assignments",
    )
    reason = models.TextField(
        blank=True,
        help_text="Optional note, especially for temporary cover.",
    )
    is_temporary = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cancelled_gate_duty_assignments",
    )

    class Meta:
        ordering = ["-starts_at", "user__username"]
        verbose_name = "Gate Duty Assignment"
        verbose_name_plural = "Gate Duty Assignments"
        indexes = [
            models.Index(
                fields=["user", "cancelled_at", "starts_at", "ends_at"],
                name="core_gateduty_user_active",
            ),
        ]

    def clean(self):
        super().clean()
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "The shift must end after it starts."})
        if not self.approved_by_id and not self.cancelled_at:
            raise ValidationError(
                {"approved_by": "A duty assignment requires an approving officer."}
            )
        if self.user_id and not self.cancelled_at:
            profile = get_user_profile(self.user)
            if profile is None or not profile.can_log_gate_movement():
                raise ValidationError(
                    {
                        "user": (
                            "Only a Gate Officer or administrator can hold a gate "
                            "duty assignment."
                        )
                    }
                )
        if self.approved_by_id and not self.cancelled_at:
            approver_profile = get_user_profile(self.approved_by)
            if approver_profile is None or not approver_profile.is_admin:
                raise ValidationError(
                    {
                        "approved_by": (
                            "Only the Headmaster/ADMIN may "
                            "approve gate duty."
                        )
                    }
                )
        if self.user_id and self.starts_at and self.ends_at and not self.cancelled_at:
            overlapping = GateDutyAssignment.objects.filter(
                user_id=self.user_id,
                cancelled_at__isnull=True,
                starts_at__lt=self.ends_at,
                ends_at__gt=self.starts_at,
            )
            if self.pk:
                overlapping = overlapping.exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError(
                    {
                        "starts_at": (
                            "This staff member already has an overlapping gate "
                            "assignment."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def is_active_at(self, when=None):
        when = when or timezone.now()
        return bool(
            self.cancelled_at is None and self.starts_at <= when <= self.ends_at
        )

    @property
    def is_active(self):
        return self.is_active_at()

    def __str__(self):
        return f"{self.user} at {self.gate_name} ({self.starts_at:%Y-%m-%d %H:%M})"


class LateReturnIncident(BaseModel):
    """Investigation trail for a student who returned after the expected time."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        INVESTIGATING = "investigating", "Investigating"
        RESOLVED = "resolved", "Resolved"
        CLOSED = "closed", "Closed"

    class Escalation(models.IntegerChoices):
        HOUSEMASTER = 1, "Housemaster"
        SENIOR_HOUSEMASTER = 2, "Senior Housemaster"
        HEADMASTER = 3, "Headmaster"

    exeat = models.OneToOneField(
        Exeat,
        on_delete=models.CASCADE,
        related_name="late_return_incident",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="late_return_incidents",
    )
    expected_return = models.DateTimeField()
    detected_at = models.DateTimeField(default=timezone.now)
    actual_return = models.DateTimeField(null=True, blank=True)
    escalation_level = models.PositiveSmallIntegerField(
        choices=Escalation.choices,
        default=Escalation.HOUSEMASTER,
    )
    owner = models.ForeignKey(
        HouseMaster,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="late_return_incidents",
    )
    owner_name_snapshot = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.OPEN,
    )
    summary = models.TextField(blank=True)
    resolution = models.TextField(blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_late_return_incidents",
    )
    resolved_by_name_snapshot = models.CharField(
        max_length=255, blank=True, default=""
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    last_notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-detected_at"]
        verbose_name = "Late Return Incident"
        verbose_name_plural = "Late Return Incidents"

    def clean(self):
        super().clean()
        if self.status in (self.Status.RESOLVED, self.Status.CLOSED):
            if not (self.resolution or "").strip():
                raise ValidationError(
                    {"resolution": "Record the investigation outcome before closing."}
                )
            if not self.resolved_by_id or not self.resolved_at:
                raise ValidationError(
                    {"status": "A closed incident requires a resolver and timestamp."}
                )

    def save(self, *args, **kwargs):
        _stamp_actor_name(
            self, "owner", "owner_name_snapshot", kwargs, refresh=True
        )
        _stamp_actor_name(self, "resolved_by", "resolved_by_name_snapshot", kwargs)
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def owner_display(self):
        owner = self.owner if self.owner_id else None
        return _actor_display(owner, self.owner_name_snapshot)

    @property
    def resolved_by_display(self):
        resolver = self.resolved_by if self.resolved_by_id else None
        return _actor_display(resolver, self.resolved_by_name_snapshot)

    @property
    def delay_hours(self):
        if not self.expected_return:
            return 0
        end = self.actual_return or timezone.now()
        return round(max(0, (end - self.expected_return).total_seconds() / 3600), 1)

    def __str__(self):
        return f"Late return: {self.student.full_name} ({self.exeat.exeat_number})"


class StaffNotification(BaseModel):
    """Small in-app notification for operational escalations and review queues."""

    class Kind(models.TextChoices):
        LATE_RETURN = "late_return", "Late return"
        EXEAT_REVIEW = "exeat_review", "Exeat review"
        GUARDIAN_DECISION = "guardian_decision", "Guardian decision"
        ROLL_CALL_CORRECTION = "roll_call_correction", "Roll-call correction"
        DISPUTE = "dispute", "Dispute"
        SMS_ALERT = "sms_alert", "SMS delivery alert"
        EMERGENCY_BROADCAST = "emergency_broadcast", "Emergency guardian broadcast"
        DAILY_DIGEST = "daily_digest", "Daily boarding digest"
        SYSTEM_ALERT = "system_alert", "System alert"
        TEACHING_ASSIGNMENT = "teaching_assignment", "Teaching assignment"
        FORM_MASTER_ASSIGNMENT = "form_master_assignment", "Form master assignment"
        ASSESSMENT_REMINDER = "assessment_reminder", "Assessment reminder"
        GENERAL = "general", "General"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_notifications",
    )
    kind = models.CharField(max_length=30, choices=Kind.choices, default=Kind.GENERAL)
    title = models.CharField(max_length=150)
    message = models.TextField()
    url = models.CharField(max_length=500, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "read_at"])]
        verbose_name = "Staff Notification"
        verbose_name_plural = "Staff Notifications"

    def __str__(self):
        return f"{self.title} for {self.user}"


class SMSOptOut(BaseModel):
    """A phone number the school must not text.

    DECISIONS.md D6 requires this register before SMS may be sent. Inbound STOP
    handling is not implemented, so a guardian's request is recorded by whichever
    member of staff received it; withdrawing it later keeps the row for audit.
    """

    phone_number = models.CharField(max_length=17, unique=True)
    reason = models.CharField(max_length=240)
    active = models.BooleanField(default=True, db_index=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_sms_opt_outs",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="revoked_sms_opt_outs",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "SMS Opt-Out"
        verbose_name_plural = "SMS Opt-Outs"

    def __str__(self):
        state = "opted out" if self.active else "consent restored"
        return f"{self.phone_number} ({state})"


class GroupSMSCampaign(BaseModel):
    """Audited approval record for a guardian group message."""

    class Scope(models.TextChoices):
        ALL_BOARDERS = "all_boarders", "All active boarders"
        HOUSE = "house", "Boarders in one house"
        FORM = "form", "All students in one class year"
        FORM_IN_HOUSE = "form_house", "One class year in one house"
        ALL_STUDENTS = "all_students", "All students"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending approval"
        APPROVED = "approved", "Approved and queued"
        REJECTED = "rejected", "Rejected"
        EMERGENCY_SENT = "emergency_sent", "Sent under emergency authorization"

    class ReviewOutcome(models.TextChoices):
        UPHELD = "upheld", "Upheld - the broadcast was justified"
        ESCALATED = "escalated", "Escalated for further action"
        REJECTED = "rejected", "Not justified - follow-up required"

    scope = models.CharField(max_length=20, choices=Scope.choices)
    house = models.ForeignKey(
        House,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="sms_campaigns",
    )
    campus = models.ForeignKey(
        "Campus",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="sms_campaigns",
        help_text="Limits the recipients to one campus. Empty means every campus.",
    )
    form = models.CharField(
        "class year",
        max_length=5,
        choices=ClassYear.choices,
        blank=True,
    )
    message = models.CharField(max_length=500)
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    recipient_count = models.PositiveIntegerField(default=0)
    decision_note = models.CharField(max_length=240, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    emergency_reason = models.CharField(
        max_length=240,
        blank=True,
        help_text="Why an emergency broadcast could not wait for a second approver.",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_sms_campaigns",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_outcome = models.CharField(
        max_length=20, choices=ReviewOutcome.choices, blank=True
    )
    review_note = models.CharField(max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_sms_campaigns",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="decided_sms_campaigns",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Group SMS Campaign"
        verbose_name_plural = "Group SMS Campaigns"

    def __str__(self):
        return f"SMS campaign {self.pk} ({self.get_status_display()})"


class SMSDelivery(BaseModel):
    """Durable per-recipient record for an outbound SMS notification."""

    class EventType(models.TextChoices):
        REQUESTED = "requested", "Exeat request submitted"
        APPROVED = "approved", "Exeat approved"
        REJECTED = "rejected", "Exeat rejected"
        DEPARTURE = "departure", "Student departed campus"
        RETURN = "return", "Student returned to campus"
        OVERDUE = "overdue", "Exeat overdue"
        CANCELLED = "cancelled", "Exeat cancelled"
        RESCHEDULED = "rescheduled", "Exeat moved to new dates"
        GROUP = "group", "Approved group message"
        STAFF_INVITE = "staff_invite", "Staff invitation"
        PARENT_SIGN_IN = "parent_sign_in", "Parent sign-in code"
        NOT_REPORTED = "not_reported", "Student not back after reopening"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        AMBIGUOUS = "ambiguous", "Provider outcome uncertain"
        QUEUE_FAILED = "queue_failed", "Queue dispatch failed"

    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="sms_deliveries",
    )
    campaign = models.ForeignKey(
        GroupSMSCampaign,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deliveries",
    )
    conversation = models.ForeignKey(
        "ParentConversation",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sms_messages",
        help_text="Parent conversation thread this SMS belongs to.",
    )
    fallback_for = models.OneToOneField(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fallback_delivery",
        help_text="Original delivery that failed before this guardian fallback was sent.",
    )
    event_type = models.CharField(max_length=30, choices=EventType.choices)
    recipient_name = models.CharField(max_length=150, blank=True)
    phone_number = models.CharField(max_length=17, db_index=True)
    message = models.TextField()
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    provider_reference = models.CharField(max_length=200, blank=True)
    segment_count = models.PositiveSmallIntegerField(default=0)
    encoding = models.CharField(max_length=10, blank=True, default="")
    message_length = models.PositiveIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    last_attempted_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    dedupe_key = models.CharField(max_length=200, unique=True, db_index=True)
    scheduled_for = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "SMS Delivery"
        verbose_name_plural = "SMS Deliveries"
        indexes = [
            models.Index(
                fields=["status", "created_at"],
                name="core_smsdeliv_status_created",
            ),
        ]

    def __str__(self):
        return (
            f"{self.get_event_type_display()} to {self.phone_number} "
            f"({self.get_status_display()})"
        )


WHATSAPP_CONFIGURATION_CACHE_KEY = "whatsapp_configuration:local_enabled"
WHATSAPP_TWO_WAY_CACHE_KEY = "whatsapp_configuration:two_way_enabled"
SMS_CONFIGURATION_CACHE_KEY = "sms_configuration:local_enabled"
SCHOOL_CONFIGURATION_CACHE_KEY = "school_configuration:solo"
SCHOOL_LEVELS_CACHE_KEY = "school_configuration:levels"
OPERATIONAL_SETTINGS_CACHE_KEY = "operational_settings:solo"
CONFIGURATION_CACHE_TTL_SECONDS = 300
_MISSING_SINGLETON = "__missing__"
_held_school_levels = ContextVar("held_school_levels", default=None)


def _invalidate_whatsapp_configuration_cache() -> None:
    cache_delete_now_and_on_commit(WHATSAPP_CONFIGURATION_CACHE_KEY)
    cache_delete_now_and_on_commit(WHATSAPP_TWO_WAY_CACHE_KEY)


class _WhatsAppConfigurationQuerySet(models.QuerySet):
    def update(self, **kwargs):
        rows = super().update(**kwargs)
        _invalidate_whatsapp_configuration_cache()
        return rows

    def delete(self):
        result = super().delete()
        _invalidate_whatsapp_configuration_cache()
        return result


class WhatsAppConfiguration(models.Model):
    """Per-school switch for WhatsApp Cloud API notifications and two-way help."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    two_way_help_enabled = models.BooleanField(
        default=True,
        help_text="Automatically reply to parent WhatsApp messages with the school's pre-defined help menu.",
    )
    welcome_message = models.TextField(
        blank=True,
        default="",
        help_text="Optional custom greeting shown at the top of the WhatsApp help menu.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager.from_queryset(_WhatsAppConfigurationQuerySet)()

    class Meta:
        verbose_name = "WhatsApp Configuration"
        verbose_name_plural = "WhatsApp Configuration"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        _invalidate_whatsapp_configuration_cache()

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        _invalidate_whatsapp_configuration_cache()
        return result

    @classmethod
    def _is_pilot_tenant(cls) -> bool:
        if not settings.TENANCY_ENABLED:
            return True
        schema = get_current_schema()
        schema_name = getattr(schema, "schema_name", None) if schema else None
        return bool(
            schema_name
            and schema_name != "public"
            and schema_name == getattr(settings, "WHATSAPP_TENANT_SCHEMA", "")
        )

    @classmethod
    def is_enabled(cls) -> bool:
        try:
            from tenancy.entitlements import feature_enabled

            if not feature_enabled("guardian_communication"):
                return False
        except Exception:
            return False
        cached = cache.get(WHATSAPP_CONFIGURATION_CACHE_KEY)
        if cached == _MISSING_SINGLETON:
            return False
        if isinstance(cached, bool):
            return cached
        configuration = cls.objects.filter(pk=1).only("enabled").first()
        if configuration is None:
            cache_set_on_commit(
                WHATSAPP_CONFIGURATION_CACHE_KEY,
                _MISSING_SINGLETON,
                timeout=CONFIGURATION_CACHE_TTL_SECONDS,
            )
            return False
        local_enabled = bool(configuration.enabled)
        cache_set_on_commit(
            WHATSAPP_CONFIGURATION_CACHE_KEY,
            local_enabled,
            timeout=CONFIGURATION_CACHE_TTL_SECONDS,
        )
        return local_enabled

    @classmethod
    def is_two_way_enabled(cls) -> bool:
        if not cls.is_enabled():
            return False
        cached = cache.get(WHATSAPP_TWO_WAY_CACHE_KEY)
        if cached == _MISSING_SINGLETON:
            return False
        if isinstance(cached, bool):
            return cached
        configuration = (
            cls.objects.filter(pk=1).only("enabled", "two_way_help_enabled").first()
        )
        if configuration is None:
            cache_set_on_commit(
                WHATSAPP_TWO_WAY_CACHE_KEY,
                _MISSING_SINGLETON,
                timeout=CONFIGURATION_CACHE_TTL_SECONDS,
            )
            return False
        two_way = bool(configuration.enabled and configuration.two_way_help_enabled)
        cache_set_on_commit(
            WHATSAPP_TWO_WAY_CACHE_KEY,
            two_way,
            timeout=CONFIGURATION_CACHE_TTL_SECONDS,
        )
        return two_way

    def __str__(self):
        return "WhatsApp Notifications"


class WhatsAppHelpTopic(BaseModel):
    """School-configured pre-defined question and answer for the WhatsApp help menu."""

    title = models.CharField(
        max_length=24,
        help_text="Short question/topic title shown in the WhatsApp menu (max 24 chars for Meta list rows).",
    )
    short_description = models.CharField(
        max_length=72,
        blank=True,
        default="",
        help_text="Optional subtitle shown under the menu item (max 72 chars for Meta list rows).",
    )
    answer_text = models.TextField(
        help_text="Pre-defined answer sent to parents when they select this topic.",
    )
    display_order = models.PositiveSmallIntegerField(default=10)
    is_active = models.BooleanField(default=True)
    requires_verified_guardian = models.BooleanField(
        default=False,
        help_text="If checked, only guardians matched to an active student can view this topic.",
    )

    class Meta:
        ordering = ["display_order", "title"]
        verbose_name = "WhatsApp Help Topic"
        verbose_name_plural = "WhatsApp Help Topics"

    def __str__(self):
        return self.title


class WhatsAppConversation(BaseModel):
    """Parent/guardian two-way WhatsApp help thread tracked inside the school tenant."""

    phone_number = models.CharField(max_length=17, unique=True, db_index=True)
    guardian = models.ForeignKey(
        Guardian,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="whatsapp_conversations",
    )
    display_name = models.CharField(max_length=150, blank=True, default="")
    last_inbound_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_outbound_at = models.DateTimeField(null=True, blank=True)
    last_message_preview = models.CharField(max_length=200, blank=True, default="")
    needs_staff_reply = models.BooleanField(default=False, db_index=True)
    is_resolved = models.BooleanField(default=False)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_whatsapp_conversations",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-needs_staff_reply", "-last_inbound_at", "-updated_at"]
        verbose_name = "WhatsApp Conversation"
        verbose_name_plural = "WhatsApp Conversations"

    @property
    def is_reply_window_open(self) -> bool:
        """Return True while Meta's 24-hour customer service reply window is active."""
        if not self.last_inbound_at:
            return False
        return timezone.now() - self.last_inbound_at < timedelta(hours=24)

    @property
    def reply_window_expires_at(self):
        if not self.last_inbound_at:
            return None
        return self.last_inbound_at + timedelta(hours=24)

    @property
    def contact_label(self) -> str:
        if self.guardian_id and self.guardian:
            return self.guardian.full_name
        return self.display_name or self.phone_number

    def __str__(self):
        return f"{self.contact_label} ({self.phone_number})"


class WhatsAppMessage(BaseModel):
    """Inbound or outbound message within a WhatsAppConversation."""

    class Direction(models.TextChoices):
        INBOUND = "inbound", "Inbound"
        OUTBOUND = "outbound", "Outbound"

    class SenderType(models.TextChoices):
        PARENT = "parent", "Parent / Guardian"
        BOT = "bot", "Automated Help"
        STAFF = "staff", "School Staff"

    class MessageType(models.TextChoices):
        TEXT = "text", "Text"
        INTERACTIVE = "interactive", "Interactive menu"

    class DeliveryStatus(models.TextChoices):
        RECEIVED = "received", "Received"
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        DELIVERED = "delivered", "Delivered"
        READ = "read", "Read"
        FAILED = "failed", "Failed"

    conversation = models.ForeignKey(
        WhatsAppConversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    direction = models.CharField(max_length=10, choices=Direction.choices)
    sender_type = models.CharField(max_length=10, choices=SenderType.choices)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_whatsapp_messages",
    )
    message_type = models.CharField(
        max_length=20,
        choices=MessageType.choices,
        default=MessageType.TEXT,
    )
    body = models.TextField()
    interactive_payload = models.JSONField(default=dict, blank=True)
    selected_key = models.CharField(max_length=64, blank=True, default="")
    provider_message_id = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
    )
    delivery_status = models.CharField(
        max_length=15,
        choices=DeliveryStatus.choices,
        default=DeliveryStatus.RECEIVED,
    )
    last_error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["created_at", "id"]
        verbose_name = "WhatsApp Message"
        verbose_name_plural = "WhatsApp Messages"
        indexes = [
            models.Index(
                fields=["conversation", "created_at"],
                name="core_wamsg_conv_created",
            ),
        ]

    def __str__(self):
        return f"{self.get_direction_display()} ({self.get_sender_type_display()}) - {self.conversation.phone_number}"


class WhatsAppDelivery(BaseModel):
    """Durable per-recipient record for an outbound WhatsApp template message."""

    class EventType(models.TextChoices):
        REQUESTED = "requested", "Exeat request submitted"
        APPROVED = "approved", "Exeat approved"
        REJECTED = "rejected", "Exeat rejected"
        DEPARTURE = "departure", "Student departed campus"
        RETURN = "return", "Student returned to campus"
        OVERDUE = "overdue", "Exeat overdue"
        CANCELLED = "cancelled", "Exeat cancelled"
        RESCHEDULED = "rescheduled", "Exeat moved to new dates"
        GROUP = "group", "Approved group message"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        SENT = "sent", "Sent"
        DELIVERED = "delivered", "Delivered"
        READ = "read", "Read"
        FAILED = "failed", "Failed"

    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="whatsapp_deliveries",
    )
    campaign = models.ForeignKey(
        GroupSMSCampaign,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="whatsapp_deliveries",
    )
    event_type = models.CharField(max_length=30, choices=EventType.choices)
    recipient_name = models.CharField(max_length=150, blank=True)
    phone_number = models.CharField(max_length=17, db_index=True)
    template_name = models.CharField(max_length=512)
    language_code = models.CharField(max_length=20)
    template_parameters = models.JSONField(default=list)
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    provider_reference = models.CharField(max_length=200, blank=True, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    last_attempted_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    dedupe_key = models.CharField(max_length=200, unique=True, db_index=True)
    scheduled_for = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "WhatsApp Delivery"
        verbose_name_plural = "WhatsApp Deliveries"

    def __str__(self):
        return (
            f"{self.get_event_type_display()} to {self.phone_number} "
            f"({self.get_status_display()})"
        )


class _SMSConfigurationQuerySet(models.QuerySet):
    def update(self, **kwargs):
        rows = super().update(**kwargs)
        cache_delete_now_and_on_commit(SMS_CONFIGURATION_CACHE_KEY)
        return rows

    def delete(self):
        result = super().delete()
        cache_delete_now_and_on_commit(SMS_CONFIGURATION_CACHE_KEY)
        return result


class SMSConfiguration(models.Model):
    """Singleton admin configuration for enabling or pausing SMS notifications."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(
        default=False,
        help_text="When disabled, no new SMS notifications will be sent.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager.from_queryset(_SMSConfigurationQuerySet)()

    class Meta:
        verbose_name = "SMS Configuration"
        verbose_name_plural = "SMS Configuration"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        cache_delete_now_and_on_commit(SMS_CONFIGURATION_CACHE_KEY)

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        cache_delete_now_and_on_commit(SMS_CONFIGURATION_CACHE_KEY)
        return result

    @classmethod
    def is_enabled(cls) -> bool:
        cached = cache.get(SMS_CONFIGURATION_CACHE_KEY)
        if cached == _MISSING_SINGLETON:
            local_enabled = getattr(settings, "SMS_ENABLED", False)
        elif isinstance(cached, bool):
            local_enabled = cached
        else:
            configuration = cls.objects.filter(pk=1).only("enabled").first()
            if configuration is None:
                cache_set_on_commit(
                    SMS_CONFIGURATION_CACHE_KEY,
                    _MISSING_SINGLETON,
                    timeout=CONFIGURATION_CACHE_TTL_SECONDS,
                )
                local_enabled = getattr(settings, "SMS_ENABLED", False)
            else:
                local_enabled = bool(configuration.enabled)
                cache_set_on_commit(
                    SMS_CONFIGURATION_CACHE_KEY,
                    local_enabled,
                    timeout=CONFIGURATION_CACHE_TTL_SECONDS,
                )
        if not local_enabled:
            return False
        if settings.TENANCY_ENABLED:
            from tenancy.entitlements import feature_enabled

            return feature_enabled("sms_dispatch")
        return True

    def __str__(self):
        return "SMS Notifications"


class _SchoolConfigurationQuerySet(models.QuerySet):
    def update(self, **kwargs):
        rows = super().update(**kwargs)
        cache_delete_now_and_on_commit(
            SCHOOL_CONFIGURATION_CACHE_KEY, SCHOOL_LEVELS_CACHE_KEY
        )
        return rows

    def delete(self):
        result = super().delete()
        cache_delete_now_and_on_commit(
            SCHOOL_CONFIGURATION_CACHE_KEY, SCHOOL_LEVELS_CACHE_KEY
        )
        return result


class SchoolConfiguration(models.Model):
    """Singleton public-facing identity and contact details for the school."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    name = models.CharField(max_length=150, default="ATEBUBU SENIOR HIGH SCHOOL")
    short_name = models.CharField(
        max_length=50,
        default="ATSEC",
        blank=True,
        help_text="Short school name used in SMS notifications.",
    )
    logo = models.ImageField(upload_to=school_logo_upload_to, blank=True)
    address = models.TextField(blank=True)
    contact_number = models.CharField(max_length=30, blank=True)
    legal_name = models.CharField(max_length=150, blank=True, default="")
    school_code = models.CharField(max_length=30, blank=True, default="")
    ges_code = models.CharField(max_length=30, blank=True, default="")
    enabled_levels = models.JSONField(default=default_enabled_school_levels)
    ownership_category = models.CharField(
        max_length=20,
        choices=(
            ("public", "Public"),
            ("private", "Private"),
            ("mission", "Mission"),
            ("other", "Other"),
        ),
        blank=True,
        default="",
    )
    residency_mode = models.CharField(
        max_length=10,
        choices=SCHOOL_RESIDENCY_MODES,
        default="mixed",
    )
    timezone = models.CharField(max_length=64, default="Africa/Accra")
    currency = models.CharField(max_length=3, default="GHS")
    language_code = models.CharField(max_length=20, default="en")
    locale = models.CharField(max_length=20, default="en_GH")
    exeat_allowed_start_hour = models.PositiveSmallIntegerField(
        default=default_exeat_allowed_start_hour,
        validators=[MaxValueValidator(23)],
        help_text="First local hour when exeats may depart (0-23).",
    )
    exeat_allowed_end_hour = models.PositiveSmallIntegerField(
        default=default_exeat_allowed_end_hour,
        validators=[MinValueValidator(1), MaxValueValidator(24)],
        help_text="Exclusive local hour by which exeats must depart (1-24).",
    )
    gate_departure_grace_minutes = models.PositiveSmallIntegerField(
        default=default_gate_departure_grace_minutes,
        validators=[MaxValueValidator(1440)],
        help_text="Minutes before scheduled departure that gate departure may be logged.",
    )
    show_jhs_class_position = models.BooleanField(
        default=True,
        help_text="Show each subject's class position on JHS report cards.",
    )
    student_id_default_layout = models.CharField(
        max_length=10,
        default="crest",
        choices=STUDENT_ID_LAYOUT_CHOICES,
    )
    student_id_default_format = models.CharField(
        max_length=4,
        default="PNG",
        choices=(("PNG", "PNG"), ("JPEG", "JPEG")),
    )
    admission_number_auto = models.BooleanField(
        default=False,
        help_text="Fill in the next admission number for each new student (D44).",
    )
    admission_number_prefix = models.CharField(
        max_length=12,
        blank=True,
        default="",
        validators=[
            RegexValidator(
                r"^[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*$",
                "Use letters and numbers, such as ATS.",
            )
        ],
    )
    admission_number_use_year = models.BooleanField(default=True)
    admission_number_digits = models.PositiveSmallIntegerField(
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(6)],
    )
    admission_number_start = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(999999)],
    )
    parent_sign_in_enabled = models.BooleanField(
        default=False,
        help_text="Let parents sign in with a code sent to their phone (D52).",
    )
    admission_number_start_year = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        editable=False,
        help_text="The academic year the starting number was chosen for.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager.from_queryset(_SchoolConfigurationQuerySet)()

    class Meta:
        verbose_name = "School Configuration"
        verbose_name_plural = "School Configuration"

    def clean(self):
        super().clean()
        self.enabled_levels = normalize_enabled_school_levels(self.enabled_levels)
        errors = {}
        start = self.exeat_allowed_start_hour
        end = self.exeat_allowed_end_hour
        if start is not None and not 0 <= start <= 23:
            errors["exeat_allowed_start_hour"] = "Choose an hour between 0 and 23."
        if end is not None and not 1 <= end <= 24:
            errors["exeat_allowed_end_hour"] = "Choose an hour between 1 and 24."
        if (
            start is not None
            and end is not None
            and 0 <= start <= 23
            and 1 <= end <= 24
            and start >= end
        ):
            errors["exeat_allowed_end_hour"] = (
                "Exeat allowed end hour must be later than the start hour."
            )
        grace = self.gate_departure_grace_minutes
        if grace is not None and not 0 <= grace <= 1440:
            errors["gate_departure_grace_minutes"] = (
                "Grace period must be between 0 and 1440 minutes."
            )
        saved = (
            None
            if self.has_secondary_levels
            else SchoolConfiguration.objects.filter(pk=self.pk).first()
        )
        if (
            saved
            and saved.has_secondary_levels
            and Exeat.objects.filter(
                models.Q(status=Exeat.Status.PENDING) | models.Q(is_active=True)
            ).exists()
        ):
            errors["enabled_levels"] = (
                "Settle the open exeats before removing SHS and SHTS. "
                "Exeat pages are hidden without them."
            )
        if errors:
            raise ValidationError(errors)

    @property
    def is_day_only(self):
        """Basic schools never use boarding pages, so they count as day schools."""
        return self.residency_mode == "day" or not self.has_secondary_levels

    @property
    def has_secondary_levels(self):
        """Whether the school runs SHS or SHTS, which use programmes and boarding."""
        return not self.enabled_levels or bool(
            set(self.enabled_levels) & SECONDARY_SCHOOL_LEVELS
        )

    @property
    def has_subject_departments(self):
        """KG and Primary have class teachers, so they need no department heads."""
        return self.has_secondary_levels or SchoolLevel.JHS in self.enabled_levels

    @property
    def form_master_label(self):
        """What this school calls the teacher in charge of a class."""
        if not self.has_secondary_levels:
            return "Class Teacher"
        if self.has_basic_levels:
            return "Form Master / Class Teacher"
        return "Form Master"

    @property
    def has_basic_levels(self):
        return bool(set(self.enabled_levels or ()) & BASIC_SCHOOL_LEVELS)

    @property
    def highest_enabled_level(self):
        enabled = set(self.enabled_levels or ())
        return next(
            (level for level in reversed(SCHOOL_LEVEL_ORDER) if level in enabled),
            None,
        )

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        cache_delete_now_and_on_commit(
            SCHOOL_CONFIGURATION_CACHE_KEY, SCHOOL_LEVELS_CACHE_KEY
        )

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        cache_delete_now_and_on_commit(
            SCHOOL_CONFIGURATION_CACHE_KEY, SCHOOL_LEVELS_CACHE_KEY
        )
        return result

    @classmethod
    def for_levels(cls):
        """Return the school's levels only, for the level checks on every page.

        Nothing but ``enabled_levels`` is filled in, so partial pages need not
        load the rest of the school's settings.
        """
        held = _held_school_levels.get()
        if held is not None:
            return held
        levels = cache.get(SCHOOL_LEVELS_CACHE_KEY)
        if levels is None:
            levels = (
                cls.objects.filter(pk=1).values_list("enabled_levels", flat=True).first()
            )
            if levels is None:
                return cls()
            cache_set_on_commit(
                SCHOOL_LEVELS_CACHE_KEY,
                levels,
                timeout=CONFIGURATION_CACHE_TTL_SECONDS,
            )
        return cls(enabled_levels=levels)

    @staticmethod
    @contextmanager
    def hold_levels(configuration):
        """Answer level checks from ``configuration`` while one page is prepared."""
        token = _held_school_levels.set(configuration)
        try:
            yield configuration
        finally:
            _held_school_levels.reset(token)

    @classmethod
    def get_solo(cls):
        cached = cache.get(SCHOOL_CONFIGURATION_CACHE_KEY)
        if cached == _MISSING_SINGLETON:
            return cls()
        if isinstance(cached, dict):
            instance = cls(**cached)
            instance._state.adding = False
            instance._state.db = "default"
            return instance
        configuration = cls.objects.filter(pk=1).first()
        if configuration is None:
            cache_set_on_commit(
                SCHOOL_CONFIGURATION_CACHE_KEY,
                _MISSING_SINGLETON,
                timeout=CONFIGURATION_CACHE_TTL_SECONDS,
            )
            return cls()
        cache_set_on_commit(
            SCHOOL_CONFIGURATION_CACHE_KEY,
            {
                "id": configuration.id,
                "name": configuration.name,
                "short_name": configuration.short_name,
                "logo": configuration.logo.name if configuration.logo else "",
                "address": configuration.address,
                "contact_number": configuration.contact_number,
                "legal_name": configuration.legal_name,
                "school_code": configuration.school_code,
                "ges_code": configuration.ges_code,
                "enabled_levels": configuration.enabled_levels,
                "ownership_category": configuration.ownership_category,
                "residency_mode": configuration.residency_mode,
                "timezone": configuration.timezone,
                "currency": configuration.currency,
                "language_code": configuration.language_code,
                "locale": configuration.locale,
                "exeat_allowed_start_hour": configuration.exeat_allowed_start_hour,
                "exeat_allowed_end_hour": configuration.exeat_allowed_end_hour,
                "gate_departure_grace_minutes": (
                    configuration.gate_departure_grace_minutes
                ),
                "show_jhs_class_position": configuration.show_jhs_class_position,
                "student_id_default_layout": configuration.student_id_default_layout,
                "student_id_default_format": configuration.student_id_default_format,
                "parent_sign_in_enabled": configuration.parent_sign_in_enabled,
                "admission_number_auto": configuration.admission_number_auto,
                "admission_number_prefix": configuration.admission_number_prefix,
                "admission_number_use_year": configuration.admission_number_use_year,
                "admission_number_digits": configuration.admission_number_digits,
                "admission_number_start": configuration.admission_number_start,
                "admission_number_start_year": (
                    configuration.admission_number_start_year
                ),
                "updated_at": configuration.updated_at,
            },
            timeout=CONFIGURATION_CACHE_TTL_SECONDS,
        )
        return configuration

    def __str__(self):
        return self.name


class Campus(BaseModel):
    """A campus within the current school's tenant."""

    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, unique=True)
    address = models.TextField(blank=True, default="")
    contact = models.CharField(max_length=30, blank=True, default="")
    residency_mode = models.CharField(
        max_length=10,
        choices=SCHOOL_RESIDENCY_MODES,
        blank=True,
        default="",
    )
    is_main = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=("is_main",),
                condition=models.Q(is_main=True),
                name="unique_main_campus",
            )
        ]

    def clean(self):
        super().clean()
        if self.residency_mode and self.residency_mode not in dict(SCHOOL_RESIDENCY_MODES):
            raise ValidationError({"residency_mode": "Choose a valid residency mode."})

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.is_main:
                type(self).objects.exclude(pk=self.pk).filter(is_main=True).update(
                    is_main=False
                )
            self.full_clean()
            return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ConfigurationAuditLog(models.Model):
    """Append-only record of privileged changes to system configuration."""

    class Event(models.TextChoices):
        ACTIVE_TERM_CHANGED = "active_term_changed", "Active academic term changed"
        ACTIVE_YEAR_CHANGED = "active_year_changed", "Active academic year changed"
        ACADEMIC_TERM_CHANGED = "academic_term_changed", "Academic term updated"
        CONFIGURATION_ENTITY_CHANGED = (
            "configuration_entity_changed",
            "Configuration record changed",
        )
        SMS_STATE_CHANGED = "sms_state_changed", "SMS notification state changed"
        SCHOOL_IDENTITY_CHANGED = "school_identity_changed", "School identity changed"
        STAFF_ROLE_CHANGED = "staff_role_changed", "Staff role changed"
        HOUSEMASTER_ASSIGNMENT_CHANGED = (
            "housemaster_assignment_changed",
            "Housemaster assignment changed",
        )
        OPERATIONAL_SETTINGS_CHANGED = (
            "operational_settings_changed",
            "Operational escalation settings changed",
        )

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="configuration_audit_events",
    )
    event = models.CharField(max_length=40, choices=Event.choices)
    description = models.CharField(max_length=255)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Configuration Audit Event"
        verbose_name_plural = "Configuration Audit Events"

    def __str__(self):
        return f"{self.get_event_display()} - {self.created_at:%Y-%m-%d %H:%M}"


class _OperationalSettingsQuerySet(models.QuerySet):
    def update(self, **kwargs):
        rows = super().update(**kwargs)
        cache_delete_now_and_on_commit(OPERATIONAL_SETTINGS_CACHE_KEY)
        return rows

    def delete(self):
        result = super().delete()
        cache_delete_now_and_on_commit(OPERATIONAL_SETTINGS_CACHE_KEY)
        return result


class OperationalSettings(models.Model):
    """Tenant-level operational timing and escalation settings with safe defaults."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    roll_call_timeout_minutes = models.PositiveIntegerField(
        default=60,
        validators=[MinValueValidator(5), MaxValueValidator(240)],
        help_text="Minutes after a muster starts before it is marked expired.",
    )
    late_return_incident_after_minutes = models.PositiveIntegerField(
        default=120,
        validators=[MinValueValidator(15), MaxValueValidator(1440)],
        help_text="Minutes after expected return before a late-return incident opens.",
    )
    senior_housemaster_escalation_after_minutes = models.PositiveIntegerField(
        default=120,
        validators=[MinValueValidator(15), MaxValueValidator(1440)],
        help_text="Minutes after expected return before the Senior Housemaster is notified.",
    )
    headmaster_escalation_after_minutes = models.PositiveIntegerField(
        default=360,
        validators=[MinValueValidator(30), MaxValueValidator(2880)],
        help_text="Minutes after expected return before the Headmaster is notified.",
    )
    absence_follow_up_deadline_hours = models.PositiveIntegerField(
        default=24,
        validators=[MinValueValidator(1), MaxValueValidator(168)],
        help_text="Target time to review an unresolved absence.",
    )
    gate_duty_enforcement_enabled = models.BooleanField(
        default=False,
        help_text=(
            "When enabled, Gate Officers must have an active GateDutyAssignment "
            "to record movements. Keep disabled until the roster is populated."
        ),
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_operational_settings",
    )
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager.from_queryset(_OperationalSettingsQuerySet)()

    class Meta:
        verbose_name = "Operational Settings"
        verbose_name_plural = "Operational Settings"

    def clean(self):
        super().clean()
        if (
            self.senior_housemaster_escalation_after_minutes
            < self.late_return_incident_after_minutes
        ):
            raise ValidationError(
                {
                    "senior_housemaster_escalation_after_minutes": (
                        "The Senior Housemaster escalation cannot occur before "
                        "the late-return incident threshold."
                    )
                }
            )
        if (
            self.headmaster_escalation_after_minutes
            <= self.senior_housemaster_escalation_after_minutes
        ):
            raise ValidationError(
                {
                    "headmaster_escalation_after_minutes": (
                        "The Headmaster escalation must be later than the Senior "
                        "Housemaster escalation."
                    )
                }
            )

    def save(self, *args, **kwargs):
        self.pk = 1
        previous = (
            type(self)
            .objects.filter(pk=1)
            .values(
                "roll_call_timeout_minutes",
                "late_return_incident_after_minutes",
                "senior_housemaster_escalation_after_minutes",
                "headmaster_escalation_after_minutes",
                "absence_follow_up_deadline_hours",
                "gate_duty_enforcement_enabled",
            )
            .first()
        )
        self.full_clean()
        super().save(*args, **kwargs)
        cache_delete_now_and_on_commit(OPERATIONAL_SETTINGS_CACHE_KEY)
        current = {
            "roll_call_timeout_minutes": self.roll_call_timeout_minutes,
            "late_return_incident_after_minutes": self.late_return_incident_after_minutes,
            "senior_housemaster_escalation_after_minutes": (
                self.senior_housemaster_escalation_after_minutes
            ),
            "headmaster_escalation_after_minutes": (
                self.headmaster_escalation_after_minutes
            ),
            "absence_follow_up_deadline_hours": self.absence_follow_up_deadline_hours,
            "gate_duty_enforcement_enabled": self.gate_duty_enforcement_enabled,
        }
        if previous is None:
            details = {"created": current}
        elif previous != current:
            details = {
                "before": {key: str(value) for key, value in previous.items()},
                "after": {key: str(value) for key, value in current.items()},
            }
        else:
            return
        ConfigurationAuditLog.objects.create(
            actor=self.updated_by,
            event=ConfigurationAuditLog.Event.OPERATIONAL_SETTINGS_CHANGED,
            description="Operational escalation settings updated",
            details=details,
        )

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        cache_delete_now_and_on_commit(OPERATIONAL_SETTINGS_CACHE_KEY)
        return result

    @classmethod
    def get_solo(cls):
        cached = cache.get(OPERATIONAL_SETTINGS_CACHE_KEY)
        if cached == _MISSING_SINGLETON:
            return cls()
        if isinstance(cached, dict):
            instance = cls(**cached)
            instance._state.adding = False
            instance._state.db = "default"
            return instance
        settings_row = cls.objects.filter(pk=1).first()
        if settings_row is None:
            cache_set_on_commit(
                OPERATIONAL_SETTINGS_CACHE_KEY,
                _MISSING_SINGLETON,
                timeout=CONFIGURATION_CACHE_TTL_SECONDS,
            )
            return cls()
        cache_set_on_commit(
            OPERATIONAL_SETTINGS_CACHE_KEY,
            {
                "id": settings_row.id,
                "roll_call_timeout_minutes": settings_row.roll_call_timeout_minutes,
                "late_return_incident_after_minutes": settings_row.late_return_incident_after_minutes,
                "senior_housemaster_escalation_after_minutes": (
                    settings_row.senior_housemaster_escalation_after_minutes
                ),
                "headmaster_escalation_after_minutes": (
                    settings_row.headmaster_escalation_after_minutes
                ),
                "absence_follow_up_deadline_hours": settings_row.absence_follow_up_deadline_hours,
                "gate_duty_enforcement_enabled": settings_row.gate_duty_enforcement_enabled,
                "updated_by_id": settings_row.updated_by_id,
                "updated_at": settings_row.updated_at,
            },
            timeout=CONFIGURATION_CACHE_TTL_SECONDS,
        )
        return settings_row

    def __str__(self):
        return "Operational Settings"


class AuditEvent(models.Model):
    """Append-only audit event for sensitive operational actions."""

    class Action(models.TextChoices):
        EXEAT_CANCELLED = "exeat_cancelled", "Exeat cancelled"
        EXEAT_REJECTED = "exeat_rejected", "Exeat rejected"
        EXEAT_RESCHEDULED = "exeat_rescheduled", "Exeat rescheduled"
        EXEAT_POLICY_EVALUATED = "exeat_policy_evaluated", "Exeat policy evaluated"
        EXEAT_POLICY_OVERRIDE = "exeat_policy_override", "Exeat policy override granted"
        EMERGENCY_OVERRIDE = "emergency_override", "Emergency override used"
        GUARDIAN_DECISION_RECORDED = (
            "guardian_decision_recorded",
            "Guardian decision recorded by staff",
        )
        EXEAT_REVIEW_DECIDED = "exeat_review_decided", "Exeat review decided"
        GATE_DUTY_CHANGED = "gate_duty_changed", "Gate duty assignment changed"
        LATE_RETURN_OPENED = "late_return_opened", "Late-return incident opened"
        LATE_RETURN_UPDATED = "late_return_updated", "Late-return incident updated"
        ROLL_CALL_CORRECTION_REQUESTED = (
            "roll_call_correction_requested",
            "Roll-call correction requested",
        )
        ROLL_CALL_CORRECTION_DECIDED = (
            "roll_call_correction_decided",
            "Roll-call correction decided",
        )
        ROLL_CALL_CORRECTION_CANCELLED = (
            "roll_call_correction_cancelled",
            "Roll-call correction cancelled",
        )
        SICK_BAY_CHECKIN = "sick_bay_checkin", "Sick-bay check-in"
        SICK_BAY_CHECKOUT = "sick_bay_checkout", "Sick-bay check-out"
        SMS_OPT_OUT = "sms_opt_out", "SMS opt-out recorded"
        SMS_OPT_IN = "sms_opt_in", "SMS opt-out revoked"
        ROLL_CALL_SESSION_VOIDED = (
            "roll_call_session_voided",
            "Roll-call session voided",
        )
        DORMITORY_CAPACITY_EXCEPTION = (
            "dormitory_capacity_exception",
            "Dormitory capacity exception",
        )
        EXPORT = "export", "Sensitive report export"
        ADMIN_EDIT = "admin_edit", "Administrative edit"
        DISPUTE = "dispute", "Dispute case changed"
        CONDUCT = "conduct", "Conduct record created"
        STAFF_INVITE_CREATED = "staff_invite_created", "Staff invite created"
        STAFF_INVITE_REDEEMED = "staff_invite_redeemed", "Staff invite redeemed"
        STAFF_INVITE_CANCELLED = "staff_invite_cancelled", "Staff invite cancelled"
        API_TOKEN_REVOKED = "api_token_revoked", "API token revoked"
        STUDENT_SCAN = "student_scan", "Student record scanned"
        STUDENT_STATUS = "student_status", "Student transfer, withdrawal or return"
        GUIDANCE = "guidance", "Guidance case"
        FINANCE = "finance", "School fees"
        MOVEMENT_CONCERN = "movement_concern", "Public concern reviewed"
        PARENT_CONTACT = "parent_contact", "Parent contact"
        GRADING_SCALE = "grading_scale", "Grading scale changed"
        ARRIVAL_CHECK = "arrival_check", "Reopening-day list"
        SPEAK_UP_BOX = "speak_up_box", "Speak-up box"
        HEALTH_RECORD = "health_record", "Health record changed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    action = models.CharField(max_length=40, choices=Action.choices)
    target_type = models.CharField(max_length=80, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(max_length=255)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Audit Event"
        verbose_name_plural = "Audit Events"
        indexes = [
            models.Index(fields=["action", "created_at"]),
            models.Index(fields=["target_type", "target_id"]),
        ]

    @classmethod
    def record(
        cls,
        *,
        actor,
        action,
        summary,
        target_type="",
        target_id="",
        before=None,
        after=None,
        metadata=None,
    ):
        return cls.objects.create(
            actor=actor if getattr(actor, "is_authenticated", False) else None,
            action=action,
            target_type=target_type,
            target_id=str(target_id or "")[:64],
            summary=summary[:255],
            before=before or {},
            after=after or {},
            metadata=metadata or {},
        )

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("Audit events are append-only and cannot be edited.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit events cannot be deleted.")

    def __str__(self):
        return f"{self.get_action_display()} - {self.created_at:%Y-%m-%d %H:%M}"


class DataExportLog(models.Model):
    """Audit record for a report or bulk-data export."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="data_export_logs",
    )
    report_name = models.CharField(max_length=150)
    file_format = models.CharField(max_length=10)
    filters = models.JSONField(default=dict, blank=True)
    row_count = models.PositiveIntegerField(default=0)
    purpose = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Data Export Log"
        verbose_name_plural = "Data Export Logs"

    def __str__(self):
        return f"{self.report_name} ({self.file_format}) by {self.actor}"


class ScheduledReportEmail(models.Model):
    """An opt-in report delivery to the subscribing staff member's own email."""

    class ReportType(models.TextChoices):
        HOUSING = "housing", "Boarding occupancy & placement"
        ATTENDANCE = "attendance", "Roll-call attendance & follow-up"
        EXEATS = "exeats", "Exeat & gate compliance"
        DISCIPLINE = "discipline", "Disciplinary trends"
        PLACEMENT_EXCEPTIONS = "placement_exceptions", "Placement exception queue"
        ATTENDANCE_LEAGUE = "attendance_league", "House attendance league"
        OVERDUE_REGISTER = "overdue_register", "Overdue & late-return register"
        GATE_CONFLICTS = "gate_conflicts", "Gate / roll-call conflicts"
        APPROVAL_TURNAROUND = "approval_turnaround", "Exeat approval turnaround"
        EXEAT_ANALYTICS = "exeat_analytics", "Exeat type & destination analytics"
        ROOM_REGISTER = "room_register", "Room bed-allocation register"
        STAFF_ACTIVITY = "staff_activity", "Staff activity & workload"
        WELFARE_INFIRMARY = "welfare_infirmary", "Welfare & infirmary referrals"
        DATA_COMPLETENESS = "data_completeness", "Data completeness / register hygiene"
        MOVEMENT_CONCERNS = "movement_concerns", "Movement concern reports"
        CONDUCT_NORMALIZED = "conduct_normalized", "Conduct normalized by house size"
        INTERVENTION_EFFECTIVENESS = (
            "intervention_effectiveness",
            "Intervention effectiveness",
        )

    class Frequency(models.TextChoices):
        DAILY = "daily", "Daily"
        WEEKLY = "weekly", "Weekly"

    class FileFormat(models.TextChoices):
        CSV = "csv", "CSV"
        XLSX = "xlsx", "Excel workbook"

    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="scheduled_report_emails",
    )
    report_type = models.CharField(max_length=40, choices=ReportType.choices)
    frequency = models.CharField(max_length=10, choices=Frequency.choices)
    weekday = models.PositiveSmallIntegerField(
        choices=Weekday.choices,
        default=Weekday.MONDAY,
    )
    send_at = models.TimeField(default=datetime_time(7, 0))
    file_format = models.CharField(
        max_length=4,
        choices=FileFormat.choices,
        default=FileFormat.CSV,
    )
    next_run_at = models.DateTimeField(db_index=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["send_at", "report_type"]
        constraints = [
            models.UniqueConstraint(
                fields=("user", "report_type", "frequency"),
                name="unique_user_scheduled_report_frequency",
            )
        ]

    def __str__(self):
        return f"{self.get_report_type_display()} ({self.get_frequency_display()}) for {self.user}"


class StudentIDExport(BaseModel):
    """Tracked background export of active students' ID card images."""

    class Status(models.TextChoices):
        QUEUED = "Queued", "Queued"
        PROCESSING = "Processing", "Processing"
        COMPLETED = "Completed", "Completed"
        FAILED = "Failed", "Failed"

    class ImageFormat(models.TextChoices):
        PNG = "PNG", "PNG"
        JPEG = "JPEG", "JPEG"

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_id_exports",
    )
    layout = models.CharField(max_length=10)
    image_format = models.CharField(max_length=4, choices=ImageFormat.choices)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    total_students = models.PositiveIntegerField(default=0)
    processed_students = models.PositiveIntegerField(default=0)
    archive_name = models.CharField(max_length=64, blank=True)
    error_message = models.TextField(blank=True)
    worker_id = models.CharField(max_length=64, blank=True, default="")
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Student ID image export"
        verbose_name_plural = "Student ID image exports"

    def save(self, *args, **kwargs):
        if self._state.adding:
            from tenancy.entitlements import feature_enabled

            if not feature_enabled("student_id_cards"):
                raise ValidationError(
                    "This tenant's subscription does not include student ID cards."
                )
        if not self.archive_name:
            timestamp = timezone.now().strftime("%Y%m%d-%H%M%S")
            self.archive_name = (
                f"student-id-export-{timestamp}-{uuid.uuid4().hex[:8]}.zip"
            )
        if not self.expires_at:
            self.expires_at = timezone.now() + timezone.timedelta(days=7)
        super().save(*args, **kwargs)


class DisciplinaryCode(BaseModel):
    """Tenant-configurable conduct category and suggested response."""

    class Severity(models.TextChoices):
        MINOR = "Minor", "Minor"
        MAJOR = "Major", "Major"
        CRITICAL = "Critical", "Critical"

    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    severity = models.CharField(
        max_length=15,
        choices=Severity.choices,
        default=Severity.MINOR,
    )
    default_action = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["severity", "name"]
        verbose_name = "Disciplinary code"
        verbose_name_plural = "Disciplinary codes"

    def __str__(self):
        return self.name


class DisciplinaryRecord(BaseModel):
    """Conduct and disciplinary log for students."""

    class Severity(models.TextChoices):
        MINOR = "Minor", "Minor Offense"
        MAJOR = "Major", "Major Offense"
        CRITICAL = "Critical", "Critical Infraction"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="disciplinary_records"
    )
    academic_term = models.ForeignKey(
        AcademicTerm, on_delete=models.SET_NULL, null=True, blank=True
    )
    offense = models.CharField(
        max_length=200, help_text="e.g. Overstayed exeat, lateness, missing roll call."
    )
    description = models.TextField(blank=True, null=True)
    severity = models.CharField(
        max_length=15, choices=Severity.choices, default=Severity.MINOR
    )
    action_taken = models.CharField(
        max_length=200, help_text="e.g. Internal suspension, gating, warning letter."
    )
    logged_by = models.ForeignKey(
        HouseMaster, on_delete=models.SET_NULL, null=True, blank=True
    )
    logged_by_name_snapshot = models.CharField(max_length=255, blank=True, default="")
    logged_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="logged_disciplinary_records",
    )
    logged_by_role_snapshot = models.CharField(max_length=30, blank=True, default="")
    roll_call_entry = models.ForeignKey(
        "RollCallEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="disciplinary_records",
        help_text="Roll-call entry that generated this conduct record, if applicable.",
    )
    roll_call_follow_up = models.OneToOneField(
        "RollCallAbsenceFollowUp",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="disciplinary_record",
        help_text="Confirmed absence follow-up that generated this conduct record.",
    )
    corrected_at = models.DateTimeField(null=True, blank=True)
    corrected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corrected_disciplinary_records",
    )
    corrected_by_name_snapshot = models.CharField(
        max_length=255, blank=True, default=""
    )
    correction_note = models.TextField(blank=True)

    @property
    def is_corrected(self):
        return self.corrected_at is not None

    @property
    def logged_by_display(self):
        logger = self.logged_by if self.logged_by_id else None
        if logger:
            # A backfilled auth link must not change the same actor's legacy display.
            if self.logged_by_user_id and logger.user_id != self.logged_by_user_id:
                logger = self.logged_by_user
            return _actor_display(logger, self.logged_by_name_snapshot)
        logger = self.logged_by_user if self.logged_by_user_id else None
        return self.logged_by_name_snapshot or _actor_display(logger, "")

    @property
    def corrected_by_display(self):
        corrector = self.corrected_by if self.corrected_by_id else None
        return _actor_display(corrector, self.corrected_by_name_snapshot)

    def clean(self):
        super().clean()
        if self.student_id and self._state.adding:
            from core.services.calendar_guard import resolve_operational_term

            resolve_operational_term(self, student=self.student)

    def save(self, *args, **kwargs):
        logger_field = "logged_by"
        if self.logged_by_user_id and (
            not self.logged_by_id or self.logged_by.user_id != self.logged_by_user_id
        ):
            logger_field = "logged_by_user"
        _stamp_actor_name(self, logger_field, "logged_by_name_snapshot", kwargs)
        if self.logged_by_user_id and not self.logged_by_role_snapshot:
            self.logged_by_role_snapshot = UserProfile.objects.filter(
                user_id=self.logged_by_user_id
            ).values_list("role", flat=True).first() or ""
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "logged_by_role_snapshot"}
        _stamp_actor_name(self, "corrected_by", "corrected_by_name_snapshot", kwargs)
        self.full_clean()
        super().save(*args, **kwargs)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Disciplinary Record"
        verbose_name_plural = "Disciplinary Records"
        indexes = [
            models.Index(
                fields=["severity", "corrected_at", "-created_at"],
                name="core_disc_sev_corr_created",
            ),
        ]

    def __str__(self):
        return f"{self.student.full_name} - {self.offense} ({self.severity})"


class TeacherIncidentReport(BaseModel):
    """Teacher observations, separate from the school's official conduct register."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        RECORDED = "recorded", "Recorded"
        DISMISSED = "dismissed", "Dismissed"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="teacher_incident_reports"
    )
    academic_term = models.ForeignKey(
        AcademicTerm, on_delete=models.PROTECT, related_name="teacher_incident_reports"
    )
    code = models.ForeignKey(
        DisciplinaryCode, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="teacher_incident_reports",
    )
    offense = models.CharField(max_length=200)
    severity = models.CharField(max_length=15, choices=DisciplinaryCode.Severity.choices)
    description = models.TextField()
    immediate_action = models.CharField(
        max_length=200, blank=True,
        help_text="Factual immediate safety action, not a disciplinary sanction.",
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="teacher_incident_reports",
    )
    reported_by_name_snapshot = models.CharField(max_length=255, blank=True, default="")
    reported_by_role_snapshot = models.CharField(max_length=30, blank=True, default="")
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    disciplinary_record = models.OneToOneField(
        DisciplinaryRecord, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="teacher_incident_report",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="reviewed_teacher_incident_reports",
    )
    reviewed_by_name_snapshot = models.CharField(max_length=255, blank=True, default="")
    reviewed_by_role_snapshot = models.CharField(max_length=30, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    decision_notes = models.TextField(blank=True)
    action_taken = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def reported_by_display(self):
        reporter = self.reported_by if self.reported_by_id else None
        return _actor_display(reporter, self.reported_by_name_snapshot)

    @property
    def reviewed_by_display(self):
        reviewer = self.reviewed_by if self.reviewed_by_id else None
        return _actor_display(reviewer, self.reviewed_by_name_snapshot)

    def clean(self):
        super().clean()
        if self.student_id and self._state.adding:
            from core.services.calendar_guard import resolve_operational_term

            resolve_operational_term(self, student=self.student)

    def save(self, *args, **kwargs):
        _stamp_actor_name(self, "reported_by", "reported_by_name_snapshot", kwargs)
        _stamp_actor_name(self, "reviewed_by", "reviewed_by_name_snapshot", kwargs)
        if self.reported_by_id and not self.reported_by_role_snapshot:
            self.reported_by_role_snapshot = UserProfile.objects.filter(
                user_id=self.reported_by_id
            ).values_list("role", flat=True).first() or ""
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "reported_by_role_snapshot"}
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student.full_name} - {self.offense} ({self.get_status_display()})"


class RollCallSession(BaseModel):
    """
    Boarding House roll call inspection session conducted by Housemasters / Tutors.
    Tracks muster attendance per house or dormitory block for a specific date and time slot.
    """

    class SessionType(models.TextChoices):
        EVENING = "Evening", "Evening Roll Call (Lights Out)"
        MORNING = "Morning", "Morning Roll Call & Inspection"
        SPECIAL = "Special", "Emergency / Special Muster"

    class Status(models.TextChoices):
        IN_PROGRESS = "In Progress", "In Progress"
        COMPLETED = "Completed", "Completed"
        EXPIRED = "Expired", "Expired - unfinished (records retained)"
        VOIDED = "Voided", "Voided - withdrawn (attendance records retained)"

    house = models.ForeignKey(
        House,
        on_delete=models.CASCADE,
        related_name="roll_call_sessions",
        help_text="House being inspected.",
    )
    dormitory = models.ForeignKey(
        Dormitory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="roll_call_sessions",
        help_text="Dormitory block covered by this session; blank is retained for legacy records.",
    )
    gender = models.CharField(
        max_length=1,
        choices=Dormitory.GenderBlock.choices,
        null=True,
        blank=True,
        help_text="Dormitory gender snapshot; blank on legacy sessions.",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="roll_call_sessions",
    )
    session_type = models.CharField(
        max_length=20, choices=SessionType.choices, default=SessionType.EVENING
    )
    date = models.DateField(default=date.today)
    conducted_by = models.ForeignKey(
        HouseMaster,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conducted_roll_calls",
        help_text="Staff member conducting this roll call muster.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_roll_call_sessions",
        help_text="User who started this roll call session.",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.IN_PROGRESS
    )
    notes = models.TextField(
        blank=True, null=True, help_text="General inspection notes or observations."
    )

    class Meta:
        ordering = ["-date", "-created_at"]
        verbose_name = "Roll Call Session"
        verbose_name_plural = "Roll Call Sessions"
        indexes = [
            models.Index(
                fields=["status", "-date", "-created_at"],
                name="core_rcsess_status_date",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["house", "dormitory", "session_type", "date"],
                condition=models.Q(
                    status="In Progress",
                    dormitory__isnull=False,
                ),
                name="unique_in_progress_roll_call_dormitory",
            ),
            models.UniqueConstraint(
                fields=["house", "session_type", "date", "gender"],
                condition=models.Q(
                    status="In Progress",
                    dormitory__isnull=True,
                    gender__isnull=False,
                ),
                name="unique_in_progress_roll_call_gender_house",
            ),
            models.UniqueConstraint(
                fields=["house", "session_type", "date"],
                condition=models.Q(
                    status="In Progress",
                    dormitory__isnull=True,
                    gender__isnull=True,
                ),
                name="unique_in_progress_roll_call_legacy_house",
            ),
        ]

    def clean(self):
        super().clean()
        from core.services.calendar_guard import resolve_operational_term

        resolve_operational_term(self)
        if self.gender and self.dormitory_id:
            if self.dormitory.gender != self.gender:
                raise ValidationError(
                    {"gender": "The selected dormitory belongs to a different gender."}
                )
        if self._state.adding:
            from tenancy.entitlements import feature_enabled

            if not feature_enabled("roll_call"):
                raise ValidationError(
                    "This tenant's subscription does not include roll call."
                )

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        block = f" - {self.dormitory.name}" if self.dormitory else ""
        return f"{self.house.name}{block} ({self.get_session_type_display()} - {self.date})"

    @property
    def total_students(self):
        if hasattr(self, "roll_call_total_students"):
            return self.roll_call_total_students
        return self.entries.count()

    @property
    def present_count(self):
        if hasattr(self, "roll_call_present_count"):
            return self.roll_call_present_count
        return self.entries.filter(status=RollCallEntry.Status.PRESENT).count()

    @property
    def unmarked_count(self):
        if hasattr(self, "roll_call_unmarked_count"):
            return self.roll_call_unmarked_count
        return self.entries.filter(status=RollCallEntry.Status.UNMARKED).count()

    @property
    def accounted_count(self):
        return self.total_students - self.unmarked_count

    @property
    def absent_count(self):
        if hasattr(self, "roll_call_absent_count"):
            return self.roll_call_absent_count
        return self.entries.filter(status=RollCallEntry.Status.ABSENT).count()

    @property
    def on_exeat_count(self):
        if hasattr(self, "roll_call_on_exeat_count"):
            return self.roll_call_on_exeat_count
        return self.entries.filter(status=RollCallEntry.Status.ON_EXEAT).count()

    @property
    def infirmary_count(self):
        if hasattr(self, "roll_call_infirmary_count"):
            return self.roll_call_infirmary_count
        return self.entries.filter(status=RollCallEntry.Status.INFIRMARY).count()

    @property
    def attendance_rate(self):
        total = self.total_students
        if not total:
            return 0
        present = self.present_count
        return round((present / total) * 100, 1)

    @property
    def expires_at(self):
        if not self.created_at:
            return None
        configuration = OperationalSettings.get_solo()
        timeout_minutes = getattr(
            configuration,
            "roll_call_timeout_minutes",
            int(ROLL_CALL_SESSION_TIMEOUT.total_seconds() // 60),
        )
        return self.created_at + timedelta(minutes=timeout_minutes)

    @property
    def is_expired(self):
        if self.status == self.Status.EXPIRED:
            return True
        return (
            self.status == self.Status.IN_PROGRESS
            and self.expires_at is not None
            and timezone.now() >= self.expires_at
        )


class RollCallNotification(BaseModel):
    """Persistent in-app notification for an expired roll call session."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="roll_call_notifications",
    )
    title = models.CharField(max_length=150)
    message = models.TextField()
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["user", "read_at"],
                name="core_rcnotif_user_read",
            ),
        ]

    def __str__(self):
        return f"{self.title} for {self.user}"


class SickBayVisit(BaseModel):
    """A student's check-in period in the school sick bay."""

    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="sick_bay_visits",
    )
    checked_in_at = models.DateTimeField(default=timezone.now, db_index=True)
    checked_out_at = models.DateTimeField(null=True, blank=True, db_index=True)
    checked_in_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sick_bay_check_ins",
    )
    checked_out_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sick_bay_check_outs",
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-checked_in_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student"],
                condition=models.Q(checked_out_at__isnull=True),
                name="one_open_sick_bay_visit_per_student",
            )
        ]

    def __str__(self):
        state = "in sick bay" if self.checked_out_at is None else "visit complete"
        return f"{self.student.full_name} - {state}"


class ArrivalCheck(BaseModel):
    """One reopening day, on which boarders are ticked off as they come back (D47)."""

    academic_year = models.ForeignKey(
        "AcademicYear",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="arrival_checks",
    )
    date = models.DateField(default=timezone.localdate)
    is_open = models.BooleanField(default=True)
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="arrival_checks_opened",
    )
    opened_by_name = models.CharField(max_length=255, blank=True, default="")
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_open"],
                condition=models.Q(is_open=True),
                name="one_open_arrival_check",
            )
        ]

    def __str__(self):
        return f"Reopening list of {self.date}"


class ArrivalRecord(BaseModel):
    """A boarder who has come back."""

    arrival_check = models.ForeignKey(
        ArrivalCheck,
        on_delete=models.CASCADE,
        related_name="arrivals",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="arrivals",
    )
    arrived_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="arrivals_recorded",
    )
    recorded_by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-arrived_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["arrival_check", "student"],
                name="one_arrival_per_student_per_check",
            )
        ]

    def __str__(self):
        return f"{self.student.full_name} arrived"


class SpeakUpBox(BaseModel):
    """The school's one page for unsigned reports from students (D48)."""

    only = models.BooleanField(default=True, unique=True, editable=False)
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    is_open = models.BooleanField(default=False)
    school_contact = models.CharField(max_length=200, blank=True, default="")

    def __str__(self):
        return "Speak-up box"


class SpeakUpReport(BaseModel):
    """One unsigned report. Nothing about who sent it is kept (D48).

    These models are deliberately not in Django admin. The rules for who reads
    a report live in ``core.services.speak_up``.
    """

    class Category(models.TextChoices):
        BULLYING = "bullying", "Someone is bullying me or another student"
        HARM = "harm", "Someone is hurting or touching a student"
        STAFF = "staff", "A worry about a member of staff"
        HOME = "home", "A problem at home"
        OTHER = "other", "Something else"

    class Status(models.TextChoices):
        NEW = "new", "New"
        IN_HAND = "in_hand", "Being looked into"
        CLOSED = "closed", "Closed"

    category = models.CharField(max_length=20, choices=Category.choices)
    details = models.TextField()
    about_headmaster = models.BooleanField(default=False)
    campus = models.ForeignKey(
        "Campus",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="speak_up_reports",
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.NEW
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return "Speak-up report"


class SpeakUpNote(BaseModel):
    """What a reader did about a report. Entries are never changed."""

    report = models.ForeignKey(
        SpeakUpReport, on_delete=models.PROTECT, related_name="notes"
    )
    status = models.CharField(max_length=10, choices=SpeakUpReport.Status.choices)
    text = models.TextField()
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="speak_up_notes",
    )
    author_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Speak-up notes cannot be changed. Add a new note.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Speak-up notes cannot be deleted.")

    def __str__(self):
        return "Speak-up note"


class PastResult(BaseModel):
    """A term result from before the school used SUKORA, typed or imported (D49).

    It is kept apart from marks entered here, which go through approval.
    """

    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="past_results"
    )
    academic_year = models.CharField(max_length=9)
    term = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(3)]
    )
    subject_name = models.CharField(max_length=120)
    score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    grade = models.CharField(max_length=10, blank=True, default="")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="past_results_recorded",
    )

    class Meta:
        ordering = ["academic_year", "term", "subject_name"]
        constraints = [
            models.UniqueConstraint(
                "student",
                "academic_year",
                "term",
                Lower("subject_name"),
                name="one_past_result_per_subject_and_term",
            )
        ]

    def __str__(self):
        return f"{self.subject_name}, term {self.term} {self.academic_year}"


class HealthAlert(BaseModel):
    """Something about a student's health that staff may need to act on (D50).

    Only the Medical Lead reads ``details``. These models are deliberately not
    in Django admin; the rules live in ``core.services.health``.
    """

    class Condition(models.TextChoices):
        ASTHMA = "asthma", "Asthma"
        ALLERGY = "allergy", "Allergy"
        SICKLE_CELL = "sickle_cell", "Sickle cell"
        EPILEPSY = "epilepsy", "Epilepsy"
        DIABETES = "diabetes", "Diabetes"
        HEART = "heart", "Heart condition"
        OTHER = "other", "Other"

    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="health_alerts"
    )
    condition = models.CharField(max_length=20, choices=Condition.choices)
    care_note = models.CharField(max_length=300, blank=True, default="")
    details = models.TextField(blank=True, default="")
    share_with_staff = models.BooleanField(default=False)
    ended_at = models.DateTimeField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="health_alerts_recorded",
    )
    recorded_by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return "Health alert"


class MedicineGiven(BaseModel):
    """A medicine given to a student. Entries are never changed."""

    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="medicines_given"
    )
    medicine = models.CharField(max_length=120)
    dose = models.CharField(max_length=60, blank=True, default="")
    note = models.CharField(max_length=255, blank=True, default="")
    given_at = models.DateTimeField(default=timezone.now)
    given_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="medicines_given",
    )
    given_by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-given_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("A medicine record cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A medicine record cannot be deleted.")

    def __str__(self):
        return "Medicine given"


class ParentSignInCode(BaseModel):
    """A short-lived code texted to a parent's phone (D52). Only its hash is kept."""

    phone_number = models.CharField(max_length=17, db_index=True)
    code_hash = models.CharField(max_length=64, blank=True, default="")
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    sms_delivery = models.ForeignKey(
        "SMSDelivery",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="parent_codes",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Parent sign-in code, {self.created_at:%d %b %H:%M}"


class PupilYearNote(BaseModel):
    """The conduct comment on a pupil's record card for one year (D51)."""

    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="year_notes"
    )
    academic_year = models.CharField(max_length=9)
    conduct_comment = models.TextField(blank=True, default="")
    updated_by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["student", "academic_year"],
                name="one_year_note_per_pupil",
            )
        ]

    def __str__(self):
        return f"Record note, {self.academic_year}"


class CocurricularActivity(BaseModel):
    """An activity a pupil took part in, shown on the record card (D51)."""

    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="activities"
    )
    academic_year = models.CharField(max_length=9)
    activity = models.CharField(max_length=120)
    participation = models.CharField(max_length=120)

    class Meta:
        ordering = ["activity"]

    def __str__(self):
        return f"{self.activity}, {self.academic_year}"


class RollCallEntry(BaseModel):
    """
    Individual student attendance record within a RollCallSession.
    """

    class Status(models.TextChoices):
        UNMARKED = "Unmarked", "Not yet verified"
        PRESENT = "Present", "Present"
        ABSENT = "Absent", "Absent - review required"
        ON_EXEAT = "On Exeat", "On Exeat (Excused Leave)"
        INFIRMARY = "Infirmary", "Sick Bay / Infirmary"
        OFFICIAL_ACTIVITY = "Activity", "Official Activity"

    class StatusSource(models.TextChoices):
        STAFF = "staff", "Verified by staff"
        GATE = "gate", "Reconciled from gate log"
        SICK_BAY = "sick_bay", "Sick-bay register"

    session = models.ForeignKey(
        RollCallSession, on_delete=models.CASCADE, related_name="entries"
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="roll_call_entries"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.UNMARKED
    )
    status_source = models.CharField(
        max_length=10,
        choices=StatusSource.choices,
        default=StatusSource.STAFF,
    )
    remarks = models.CharField(max_length=200, blank=True, null=True)
    gate_conflict_at = models.DateTimeField(null=True, blank=True)
    gate_conflict_note = models.TextField(blank=True)
    gate_conflict_reviewed_at = models.DateTimeField(null=True, blank=True)
    gate_conflict_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_roll_call_gate_conflicts",
    )

    class Meta:
        ordering = ["student__full_name"]
        unique_together = ("session", "student")
        verbose_name = "Roll Call Entry"
        verbose_name_plural = "Roll Call Entries"
        indexes = [
            models.Index(
                fields=["session", "status"],
                name="core_rcentry_session_status",
            ),
        ]

    def __str__(self):
        return f"{self.student.full_name}: {self.get_status_display()}"

    @property
    def status_label(self) -> str:
        """The mark in words; an absence asks for review only while one is waiting.

        Prefetch ``absence_follow_ups`` when showing this for many entries.
        """
        if self.status == self.Status.ABSENT and not any(
            follow_up.status == RollCallAbsenceFollowUp.Status.PENDING
            for follow_up in self.absence_follow_ups.all()
        ):
            return "Absent"
        return self.get_status_display()

    def clean(self):
        """Prevents modification of entries belonging to a closed session."""
        super().clean()
        # Allow initial creation (no pk yet) but block updates on completed
        # or expired sessions. Expired sessions retain their evidence and are
        # immutable until an audited correction workflow exists (F-12).
        if self.pk:
            from django.core.exceptions import ValidationError

            if self.session.status == RollCallSession.Status.COMPLETED:
                raise ValidationError(
                    "Cannot modify attendance records in a finalized roll call session. "
                    "Records are locked for audit integrity."
                )
            if self.session.is_expired:
                raise ValidationError(
                    "Cannot modify attendance records in an expired roll call session. "
                    "Records are locked for audit integrity."
                )

    def save(self, *args, **kwargs):
        """Enforces clean() validation before every save to prevent silent bypasses."""
        # Skip validation during bulk_create (initial roster population) — entries won't have a pk yet
        if self.pk:
            self.clean()
        super().save(*args, **kwargs)


class RollCallMarkIdempotency(BaseModel):
    """Durable replay record for a roll-call attendance mark."""

    entry = models.ForeignKey(
        RollCallEntry,
        on_delete=models.CASCADE,
        related_name="mark_idempotency_records",
    )
    operation_key = models.CharField(
        max_length=64,
        help_text="SHA-256 digest of the client operation key.",
    )
    status = models.CharField(max_length=20, choices=RollCallEntry.Status.choices)
    remarks = models.CharField(max_length=200, blank=True, default="")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="roll_call_mark_idempotency_records",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["entry", "operation_key"],
                name="unique_roll_call_mark_operation",
            ),
        ]


class RollCallAbsenceFollowUp(BaseModel):
    """Review trail for an absence before it is treated as a conduct incident."""

    class Status(models.TextChoices):
        PENDING = "Pending", "Pending review"
        CONFIRMED = "Confirmed", "Confirmed unexcused"
        EXCUSED = "Excused", "Authorized absence"
        CORRECTED = "Corrected", "Roll-call entry corrected"

    entry = models.ForeignKey(
        RollCallEntry,
        on_delete=models.CASCADE,
        related_name="absence_follow_ups",
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reported_roll_call_absences",
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_roll_call_absences",
    )
    resolved_by_name_snapshot = models.CharField(
        max_length=255, blank=True, default=""
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.TextField(blank=True)
    resulting_status = models.CharField(
        max_length=20,
        choices=RollCallEntry.Status.choices,
        blank=True,
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["entry"],
                condition=models.Q(status="Pending"),
                name="one_pending_absence_follow_up_per_entry",
            )
        ]
        verbose_name = "Roll Call Absence Follow-Up"
        verbose_name_plural = "Roll Call Absence Follow-Ups"

    def save(self, *args, **kwargs):
        _stamp_actor_name(self, "resolved_by", "resolved_by_name_snapshot", kwargs)
        super().save(*args, **kwargs)

    @property
    def resolved_by_display(self):
        resolver = self.resolved_by if self.resolved_by_id else None
        return _actor_display(resolver, self.resolved_by_name_snapshot)

    def __str__(self):
        return f"{self.entry.student.full_name} - {self.get_status_display()}"


class RollCallCorrection(BaseModel):
    """Authorized, audited correction to a closed or expired roll-call entry."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending approval"
        AWAITING_SECOND_APPROVAL = "awaiting_second", "Awaiting second approval"
        APPROVED = "approved", "Approved and applied"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    entry = models.ForeignKey(
        RollCallEntry,
        on_delete=models.CASCADE,
        related_name="corrections",
    )
    previous_status = models.CharField(
        max_length=20, choices=RollCallEntry.Status.choices
    )
    requested_status = models.CharField(
        max_length=20, choices=RollCallEntry.Status.choices
    )
    previous_remarks = models.CharField(max_length=200, blank=True)
    requested_remarks = models.CharField(max_length=200, blank=True)
    reason = models.TextField(help_text="Why the original attendance mark was wrong.")
    evidence = models.TextField(
        blank=True,
        help_text="Supporting evidence or verification for a sensitive correction.",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="requested_roll_call_corrections",
    )
    requested_by_name_snapshot = models.CharField(
        max_length=255, blank=True, default=""
    )
    requires_second_approval = models.BooleanField(default=False)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_roll_call_corrections",
    )
    reviewed_by_name_snapshot = models.CharField(
        max_length=255, blank=True, default=""
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    second_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="second_reviewed_roll_call_corrections",
    )
    second_reviewed_by_name_snapshot = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )
    second_reviewed_at = models.DateTimeField(null=True, blank=True)
    second_review_note = models.TextField(blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["entry"],
                condition=models.Q(
                    status__in=("pending", "awaiting_second")
                ),
                name="one_pending_roll_call_correction_per_entry",
            )
        ]
        verbose_name = "Roll Call Correction"
        verbose_name_plural = "Roll Call Corrections"

    def clean(self):
        super().clean()
        if self.previous_status == self.requested_status:
            raise ValidationError(
                {"requested_status": "Choose a different attendance status."}
            )
        if not (self.reason or "").strip():
            raise ValidationError({"reason": "Record the reason for the correction."})
        if self.requires_second_approval and not (self.evidence or "").strip():
            raise ValidationError(
                {
                    "evidence": (
                        "A sensitive correction (Present/Absent or conduct-linked) "
                        "requires supporting evidence."
                    )
                }
            )
        if self.status == self.Status.APPROVED and not self.applied_at:
            raise ValidationError(
                {"status": "An approved correction must record when it was applied."}
            )
        if self.status in (self.Status.APPROVED, self.Status.REJECTED):
            if not self.reviewed_by_id or not self.reviewed_at:
                raise ValidationError(
                    {"status": "A decided correction requires a reviewer and time."}
                )

    def save(self, *args, **kwargs):
        _stamp_actor_name(self, "requested_by", "requested_by_name_snapshot", kwargs)
        _stamp_actor_name(self, "reviewed_by", "reviewed_by_name_snapshot", kwargs)
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def requested_by_display(self):
        requester = self.requested_by if self.requested_by_id else None
        return _actor_display(requester, self.requested_by_name_snapshot)

    @property
    def reviewed_by_display(self):
        reviewer = self.reviewed_by if self.reviewed_by_id else None
        return _actor_display(reviewer, self.reviewed_by_name_snapshot)

    def __str__(self):
        return f"{self.entry.student.full_name}: {self.previous_status} → {self.requested_status}"


class DisputeCase(BaseModel):
    """Formal review of an exeat, gate, or attendance decision (F-30)."""

    class Category(models.TextChoices):
        EXEAT = "exeat", "Exeat or gate decision"
        ATTENDANCE = "attendance", "Roll-call / attendance"
        OTHER = "other", "Other boarding record"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        UNDER_REVIEW = "under_review", "Under review"
        RESOLVED = "resolved", "Resolved"
        REJECTED = "rejected", "Not upheld"
        CLOSED = "closed", "Closed"

    class Outcome(models.TextChoices):
        UPHELD = "upheld", "Upheld"
        PARTIALLY_UPHELD = "partially_upheld", "Partially upheld"
        NOT_UPHELD = "not_upheld", "Not upheld"
        CORRECTED = "corrected", "Record corrected"

    reference = models.CharField(max_length=30, unique=True, editable=False, blank=True)
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="dispute_cases",
    )
    category = models.CharField(max_length=20, choices=Category.choices)
    exeat = models.ForeignKey(
        Exeat,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dispute_cases",
    )
    roll_call_entry = models.ForeignKey(
        RollCallEntry,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dispute_cases",
    )
    raised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="raised_dispute_cases",
    )
    details = models.TextField(
        help_text="What is disputed and what outcome the student/guardian is seeking."
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_dispute_cases",
    )
    outcome = models.CharField(max_length=20, choices=Outcome.choices, blank=True)
    decision_notes = models.TextField(blank=True)
    correction = models.ForeignKey(
        RollCallCorrection,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dispute_cases",
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_dispute_cases",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Dispute Case"
        verbose_name_plural = "Dispute Cases"

    def clean(self):
        super().clean()
        if not (self.details or "").strip():
            raise ValidationError({"details": "Record what is being disputed."})
        if self.category == self.Category.ATTENDANCE and not self.roll_call_entry_id:
            raise ValidationError(
                {
                    "roll_call_entry": "Attendance disputes must link to the roll-call entry."
                }
            )
        if self.category == self.Category.EXEAT and not self.exeat_id:
            raise ValidationError(
                {"exeat": "Exeat disputes must link to the relevant pass."}
            )
        if (
            self.exeat_id
            and self.student_id
            and self.exeat.student_id != self.student_id
        ):
            raise ValidationError(
                {"exeat": "The exeat must belong to the selected student."}
            )
        if (
            self.roll_call_entry_id
            and self.student_id
            and self.roll_call_entry.student_id != self.student_id
        ):
            raise ValidationError(
                {
                    "roll_call_entry": "The roll-call entry must belong to the selected student."
                }
            )
        if self.status in (
            self.Status.RESOLVED,
            self.Status.REJECTED,
            self.Status.CLOSED,
        ):
            if not self.outcome:
                raise ValidationError({"outcome": "Record the review outcome."})
            if not (self.decision_notes or "").strip():
                raise ValidationError(
                    {"decision_notes": "Record the decision reasoning."}
                )
            if not self.resolved_by_id or not self.resolved_at:
                raise ValidationError(
                    {
                        "status": "A decided dispute requires a reviewer and decision time."
                    }
                )

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = _unique_reference(DisputeCase, "reference", "DSP")
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.reference} - {self.student.full_name}"


class APIAccessToken(models.Model):
    """Opaque bearer token for the mobile API, stored per tenant schema.

    The raw token is shown to the client exactly once. Only a SHA-256 hash and a
    short display prefix are persisted, so a database read cannot recover a
    usable credential.
    """

    class Platform(models.TextChoices):
        ANDROID = "android", "Android"
        IOS = "ios", "iOS"
        OTHER = "other", "Other"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="api_tokens",
    )
    key_hash = models.CharField(max_length=64, unique=True, db_index=True)
    key_prefix = models.CharField(max_length=12)
    device_id = models.CharField(max_length=128, blank=True)
    device_name = models.CharField(max_length=150, blank=True)
    platform = models.CharField(
        max_length=10, choices=Platform.choices, default=Platform.OTHER
    )
    app_version = models.CharField(max_length=30, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "API Access Token"
        verbose_name_plural = "API Access Tokens"
        indexes = [
            models.Index(
                fields=["user", "revoked_at"], name="api_token_user_revoked_idx"
            ),
            models.Index(fields=["expires_at"], name="api_token_expires_idx"),
        ]

    def __str__(self):
        return f"{self.key_prefix}… for {self.user}"

    @staticmethod
    def hash_key(raw_key):
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    @classmethod
    def issue(
        cls,
        user,
        *,
        device_id="",
        device_name="",
        platform=None,
        app_version="",
        ttl_days=None,
    ):
        """Create a token and return ``(token, raw_key)``."""
        raw_key = secrets.token_urlsafe(32)
        if ttl_days is None:
            ttl_days = getattr(settings, "API_TOKEN_TTL_DAYS", 30)
        ttl_days = max(1, int(ttl_days))
        token = cls.objects.create(
            user=user,
            key_hash=cls.hash_key(raw_key),
            key_prefix=raw_key[:10],
            device_id=(device_id or "")[:128],
            device_name=(device_name or "")[:150],
            platform=platform or cls.Platform.OTHER,
            app_version=(app_version or "")[:30],
            expires_at=timezone.now() + timedelta(days=ttl_days),
        )
        return token, raw_key

    @classmethod
    def resolve(cls, raw_key):
        """Return the matching token, or ``None`` when it is unusable."""
        if not raw_key:
            return None
        token = (
            cls.objects.select_related("user")
            .filter(key_hash=cls.hash_key(raw_key))
            .first()
        )
        if token is None or not token.is_valid:
            return None
        return token

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    @property
    def is_valid(self):
        return (
            self.revoked_at is None
            and not self.is_expired
            and bool(self.user and self.user.is_active)
        )

    def revoke(self, reason=""):
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.revoked_reason = (reason or "")[:100]
            self.save(update_fields=["revoked_at", "revoked_reason"])
        return self


class StaffInvite(models.Model):
    """One-time onboarding invite issued by a Headmaster or administrator (D38).

    The code is stored as a hash so a leaked database snapshot cannot be used
    to create staff accounts. The raw code is shown to the sender once, or
    made at the moment a text message or email goes out.

    Whether a code still works is decided in ``core.services.staff_invites``.
    """

    CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

    class SendBy(models.TextChoices):
        CODE = "code", "Code shown on screen"
        SMS = "sms", "Text message (SMS)"
        EMAIL = "email", "Email"

    class EmailStatus(models.TextChoices):
        WAITING = "waiting", "Waiting"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Not sent"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code_hash = models.CharField(max_length=64, unique=True, db_index=True)
    code_prefix = models.CharField(max_length=16)
    role = models.CharField(max_length=30, choices=StaffRole.choices)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    phone_number = models.CharField(max_length=17, blank=True)
    staff_id = models.CharField(
        max_length=30,
        blank=True,
        help_text="Staff identifier to copy onto the HouseMaster record, when applicable.",
    )
    house = models.ForeignKey(
        House,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_invites",
        help_text="Required for Housemaster and House Tutor invites.",
    )
    campus = models.ForeignKey(
        Campus,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_invites",
    )
    all_campuses = models.BooleanField(
        default=False,
        help_text="The sender chose all campuses on purpose, rather than leaving the campus out.",
    )
    note = models.CharField(max_length=200, blank=True)
    send_by = models.CharField(
        max_length=10, choices=SendBy.choices, default=SendBy.CODE
    )
    join_url = models.CharField(max_length=300, blank=True)
    sms_delivery = models.ForeignKey(
        SMSDelivery,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_invites",
    )
    email_status = models.CharField(
        max_length=10, choices=EmailStatus.choices, blank=True, default=""
    )
    email_attempted_at = models.DateTimeField(null=True, blank=True)
    email_error = models.CharField(
        max_length=10,
        blank=True,
        default="",
        help_text="Why the email was not sent. See EMAIL_ERRORS in staff_invites.py.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_staff_invites",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accepted_staff_invites",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Staff Invite"
        verbose_name_plural = "Staff Invites"

    def __str__(self):
        return f"{self.code_prefix}… ({self.get_role_display()})"

    @staticmethod
    def hash_code(raw_code):
        normalized = (raw_code or "").strip().upper().replace(" ", "")
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    @classmethod
    def _generate_code(cls):
        groups = [
            "".join(secrets.choice(cls.CODE_ALPHABET) for _ in range(4))
            for _ in range(2)
        ]
        return "EDEN-" + "-".join(groups)

    @staticmethod
    def lifetime_days():
        return max(1, int(getattr(settings, "API_INVITE_TTL_DAYS", 7)))

    def set_new_code(self):
        """Replace the code and start its days again. The old code stops working."""
        for _ in range(5):
            raw_code = self._generate_code()
            code_hash = self.hash_code(raw_code)
            if not type(self).objects.filter(code_hash=code_hash).exists():
                break
        else:  # pragma: no cover - astronomically unlikely
            raise RuntimeError("Could not generate a unique staff invite code.")
        self.code_hash = code_hash
        self.code_prefix = raw_code[:9]
        self.expires_at = timezone.now() + timedelta(days=self.lifetime_days())
        return raw_code

    @classmethod
    def issue(cls, *, role, created_by=None, house=None, **fields):
        invite = cls(role=role, house=house, created_by=created_by, **fields)
        raw_code = invite.set_new_code()
        invite.save()
        return invite, raw_code

    def accept(self, user):
        self.accepted_at = timezone.now()
        self.accepted_by = user
        self.save(update_fields=["accepted_at", "accepted_by"])


class PushDevice(BaseModel):
    """A mobile device registered to receive push notifications."""

    class Platform(models.TextChoices):
        ANDROID = "android", "Android"
        IOS = "ios", "iOS"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_devices",
    )
    token = models.CharField(max_length=255, unique=True)
    platform = models.CharField(max_length=10, choices=Platform.choices)
    device_id = models.CharField(max_length=128, blank=True)
    app_version = models.CharField(max_length=30, blank=True)
    is_active = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-last_seen_at"]
        verbose_name = "Push Device"
        verbose_name_plural = "Push Devices"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "device_id"],
                condition=~models.Q(device_id=""),
                name="unique_push_device_per_user",
            )
        ]

    def __str__(self):
        return f"{self.get_platform_display()} device for {self.user}"


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def ensure_user_profile(sender, instance, created, **kwargs):
    """Automatically provisions a UserProfile whenever a new User is registered."""
    if not created:
        return
    if settings.TENANCY_ENABLED and get_current_schema().schema_name == "public":
        return
    role = StaffRole.ADMIN if instance.is_superuser else StaffRole.UNASSIGNED
    UserProfile.objects.get_or_create(user=instance, defaults={"role": role})


@receiver(post_save, sender=Exeat)
@receiver(post_save, sender=ExeatMovement)
@receiver(post_save, sender=ExeatReconciliation)
@receiver(post_save, sender=DisciplinaryRecord)
@receiver(post_save, sender=Student)
@receiver(post_delete, sender=Exeat)
@receiver(post_delete, sender=ExeatMovement)
@receiver(post_delete, sender=ExeatReconciliation)
@receiver(post_delete, sender=DisciplinaryRecord)
@receiver(post_delete, sender=Student)
def invalidate_header_alert_cache(sender, instance, **kwargs):
    _invalidate_header_alerts_version()


@receiver(pre_save, sender=settings.AUTH_USER_MODEL)
def enforce_staff_account_quota(sender, instance, **kwargs):
    # Fixture loading (loaddata) and other raw saves must not be quota-checked.
    if kwargs.get("raw"):
        return
    if not instance.is_staff or not instance.is_active or not settings.TENANCY_ENABLED:
        return
    existing = sender.objects.filter(pk=instance.pk).first() if instance.pk else None
    if existing and existing.is_staff and existing.is_active:
        return
    from tenancy.entitlements import ensure_quota_available, quota_guard

    # Defence in depth: CoreConfig also wraps User.save so this check and the
    # insert share one transaction-scoped advisory lock. Re-acquiring the same
    # transaction-level lock is re-entrant and therefore safe.
    with quota_guard("max_staff"):
        ensure_quota_available(
            "max_staff",
            sender.objects.filter(is_staff=True, is_active=True).count(),
        )
    if settings.TENANCY_ENABLED:
        def _notify_staff_capacity():
            from django_pgschemas.schema import get_current_schema
            from tenancy.models import Tenant
            from tenancy.services.capacity import recalculate_and_notify_capacity

            schema = get_current_schema()
            schema_name = getattr(schema, "schema_name", None)
            if not schema_name or schema_name == "public":
                return
            tenant = Tenant.objects.filter(schema_name=schema_name).first()
            if tenant is None:
                return
            recalculate_and_notify_capacity(
                tenant=tenant,
                current_students=Student.objects.filter(
                    status=Student.EnrollmentStatus.ENROLLED
                ).count(),
                current_staff=sender.objects.filter(
                    is_staff=True, is_active=True
                ).count(),
            )

        transaction.on_commit(_notify_staff_capacity)


@receiver(post_delete, sender=HouseMaster)
def demote_profile_on_housemaster_delete(sender, instance, **kwargs):
    """Reset a retained housemaster role when its HouseMaster record is removed.

    ``HouseMaster.save`` keeps the linked ``UserProfile.role`` in sync, but a
    deleted HouseMaster previously left the elevated role behind.  Since
    ``SENIOR_HOUSEMASTER`` holds school-wide boarding scope, a departed or
    reassigned senior housemaster could keep broad access indefinitely.
    Clearing the role here closes that gap.
    """
    if not instance.user_id:
        return
    UserProfile.objects.filter(
        user_id=instance.user_id,
        role__in=(StaffRole.HOUSEMASTER, StaffRole.SENIOR_HOUSEMASTER),
    ).update(role=StaffRole.UNASSIGNED)


def get_user_profile(user):
    """Safely retrieves or provisions a UserProfile for any authenticated user."""
    if not user or not user.is_authenticated:
        return None
    cached_profile = getattr(user, "_cached_user_profile", None)
    if cached_profile is not None:
        return cached_profile
    cached_rel_profile = user._state.fields_cache.get("profile")
    if cached_rel_profile is not None:
        profile = cached_rel_profile
    else:
        try:
            profile = UserProfile.objects.get(user=user)
        except UserProfile.DoesNotExist:
            role = StaffRole.ADMIN if user.is_superuser else StaffRole.UNASSIGNED
            profile, _ = UserProfile.objects.get_or_create(
                user=user, defaults={"role": role}
            )

    # Keep role in sync if linked to a HouseMaster
    hm = getattr(user, "housemaster", None)
    if hm and profile.role in (
        StaffRole.UNASSIGNED,
        StaffRole.HOUSEMASTER,
        StaffRole.SENIOR_HOUSEMASTER,
    ):
        target_role = (
            StaffRole.SENIOR_HOUSEMASTER
            if hm.is_senior_housemaster
            else StaffRole.HOUSEMASTER
        )
        if profile.role != target_role:
            profile.role = target_role
            profile.save(update_fields=["role"])

    profile.user = user
    user._cached_user_profile = profile
    return profile


def get_approvable_pending_for_user(user):
    """
    Returns a QuerySet of PENDING exeat requests that the given user is
    jurisdictionally authorized to approve or reject.

    Single source of truth used by: context-processor notification badges,
    the Pending Approvals hub, the Exeats list 'My Approvals' filter, and
    any view that needs to scope the approval queue to the current user.

    Approval rules (mirrors can_approve_exeat jurisdiction):
      * Superusers / the Headmaster -> ALL pending exeats
      * System Administrators -> ALL, only where the school has no Headmaster
      * Senior Housemaster -> ALL pending exeats (school-wide oversight)
      * Regular Housemaster -> pending exeats for students in their assigned House only
      * Medical/Infirmary Lead -> Medical passes only
      * Nobody without the final say -> their own ordinary requests (D37)
      * Tutors / Gate Officers / any other role -> empty QuerySet

    Args:
        user: A Django auth User instance (typically request.user).

    Returns:
        QuerySet[Exeat]: scoped, select_related for list rendering.
    """
    base_qs = (
        Exeat.objects.filter(status=Exeat.Status.PENDING)
        .select_related(
            "student",
            "student__house",
            "student__dormitory",
            "academic_term",
            "created_by",
        )
        .order_by("-created_at")
    )

    if not user or not user.is_authenticated:
        return base_qs.none()

    # Superuser shortcut: full institutional authority
    if user.is_superuser:
        return base_qs

    profile = get_user_profile(user)

    # Role guard — only Admin / Senior HM / Housemaster can approve anything.
    # A Medical/Infirmary Lead is a scoped approver for medical passes.
    if not profile or (
        profile.role == StaffRole.ADMIN and not profile.has_final_say
    ):
        return base_qs.none()
    if profile.role not in (
        StaffRole.HEADMASTER,
        StaffRole.ADMIN,
        StaffRole.DOMESTIC_HEAD,
        StaffRole.SENIOR_HOUSEMASTER,
        StaffRole.HOUSEMASTER,
        StaffRole.MEDICAL,
    ):
        return base_qs.none()

    if not profile.has_final_say:
        # Mirrors UserProfile.must_leave_to_another_approver.
        base_qs = base_qs.exclude(
            Q(created_by=user) & ~Q(exeat_type=Exeat.ExeatType.EMERGENCY)
        )

    # A Medical/Infirmary Lead sees only medical requests. General emergency
    # departures stay with the Headmaster/ADMIN, Domestic Head, and Senior Housemaster.
    if profile.role == StaffRole.MEDICAL:
        return base_qs.filter(exeat_type=Exeat.ExeatType.MEDICAL)

    # ADMIN, DOMESTIC_HEAD, and SENIOR_HOUSEMASTER: school-wide
    if profile.role in (
        StaffRole.HEADMASTER,
        StaffRole.ADMIN,
        StaffRole.DOMESTIC_HEAD,
        StaffRole.SENIOR_HOUSEMASTER,
    ):
        return base_qs

    # HOUSEMASTER: only their directly assigned house
    hm = getattr(user, "housemaster", None)

    if hm:
        # Senior flag could be set on the HouseMaster row even if role on profile drifted
        if hm.is_senior_housemaster:
            return base_qs
        if hm.house_id is not None:
            return base_qs.filter(student__house_id=hm.house_id)

    return base_qs.none()


def get_exeat_queue_stats(scoped_pending_qs, user):
    """
    Quick aggregations for the dedicated Pending Approvals Hub header stat cards
    and per-house queue chips.

    Returns a dict with keys:
      total_pending, oldest_pending_hours, avg_queue_age_hours,
      approved_today, rejected_today, overdue_returns, per_house (list of dicts).

    Args:
        scoped_pending_qs: an already-jurisdiction-scoped PENDING Exeat queryset
            (e.g. the output of get_approvable_pending_for_user(request.user)).
        user: the currently-logged-in Django User instance (used to attribute
            'Approved Today' to the current signatory, for SLA-awareness).
    """
    from django.db.models import Min, Count, F, Q as _Q
    from django.utils import timezone

    now = timezone.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    stats = {
        "total_pending": scoped_pending_qs.count(),
        "oldest_pending_hours": 0,
        "avg_queue_age_hours": 0,
        "approved_today": 0,
        "rejected_today": 0,
        "overdue_returns": 0,
        "per_house": [],
    }

    # --- Oldest + average age (in hours) for the SLA gauges ---
    # PostgreSQL has no AVG(timestamptz); averaging in Python keeps this
    # compatible with PostgreSQL 14 and avoids a fragile database-specific
    # epoch conversion. Pending queues are small by design.
    pending_timestamps = list(
        scoped_pending_qs.order_by().values_list("created_at", flat=True)
    )
    if pending_timestamps:
        oldest = min(pending_timestamps)
        stats["oldest_pending_hours"] = round((now - oldest).total_seconds() / 3600, 1)
        total_age_seconds = sum(
            (now - created_at).total_seconds() for created_at in pending_timestamps
        )
        stats["avg_queue_age_hours"] = round(
            total_age_seconds / len(pending_timestamps) / 3600, 1
        )

    # --- Today's throughput for the current approver (SLA context) ---
    # Use the immutable decision timestamp and the named decision-maker, so a
    # Senior Housemaster without a HouseMaster profile still gets desk stats.
    today_by_me = (
        Exeat.objects.filter(
            decided_at__gte=today_start,
        ).filter(_Q(approved_by_user=user) | _Q(approved_by__user=user))
        if user.is_authenticated
        else Exeat.objects.none()
    )
    stats["approved_today"] = today_by_me.filter(status=Exeat.Status.APPROVED).count()
    stats["rejected_today"] = today_by_me.filter(status=Exeat.Status.REJECTED).count()

    # --- Overdue currently-out (cross queue context for approvers) ---
    overdue_returns_qs = (
        Exeat.objects.filter(
            status=Exeat.Status.APPROVED,
            expected_return__lte=now,
        )
        .filter(
            _Q(
                movement__actual_departure__isnull=False,
                movement__actual_return__isnull=True,
            )
            | _Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
        )
    )
    from core.permissions import filter_queryset_by_student_campus

    overdue_returns_qs = filter_queryset_by_student_campus(
        user, overdue_returns_qs, "student"
    )
    # For regular Housemasters scope overdue to their own house, not global
    if not (
        user.is_superuser
        or (
            getattr(get_user_profile(user), "role", None)
            in (
                StaffRole.HEADMASTER,
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
            )
        )
    ):
        overdue_returns_qs = overdue_returns_qs.filter(
            student__house_id__in=list(
                set(
                    e.student.house_id
                    for e in scoped_pending_qs.select_related("student__house")
                    if e.student and e.student.house_id
                )
            )
        )
    stats["overdue_returns"] = overdue_returns_qs.count()

    # --- Per-house breakdown (for the queue-jump chip bar) ---
    house_totals = list(
        scoped_pending_qs.values(
            house_id=F("student__house_id"),
            house_name=F("student__house__name"),
            house_order=F("student__house__display_order"),
        )
        .annotate(pending=Count("id"))
        .order_by("house_order", "house_name")
    )
    stats["per_house"] = [
        {
            "id": row["house_id"],
            "name": row["house_name"] or "Unassigned",
            "pending": row["pending"],
        }
        for row in house_totals
        if row["house_id"] is not None
    ]
    # Also carry an "All houses" chip with total count
    if stats["per_house"]:
        stats["per_house"].insert(
            0, {"id": None, "name": "All Queues", "pending": stats["total_pending"]}
        )

    return stats


# ==============================================================================
# CURRICULUM, ACADEMIC GOVERNANCE, TIMETABLE & TEACHING/LEARNING MODELS
# ==============================================================================


class Department(BaseModel):
    """Academic department (e.g., Mathematics, Science, Languages, Visual Arts)."""

    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=24, unique=True)
    head = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="headed_departments",
        help_text="Head of Department (HOD) responsible for teacher subject and class allocations.",
    )
    programmes = models.ManyToManyField(
        Programme,
        blank=True,
        related_name="departments",
        help_text="Programmes served by this academic department.",
    )
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Academic Department"
        verbose_name_plural = "Academic Departments"

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)
        if self.head_id:
            if self.head.department_id != self.pk:
                self.head.department = self
                self.head.save(update_fields=["department", "updated_at"])
            else:
                self.head._clear_user_cache()

    def __str__(self):
        return f"{self.name} ({self.code})"


class Subject(BaseModel):
    """Curriculum subject taught across one or more programmes and forms."""

    class Category(models.TextChoices):
        CORE = "CORE", "Core Subject"
        ELECTIVE = "ELECTIVE", "Elective Subject"
        ACTIVITY = "ACTIVITY", "Non-Examinable / Co-Curricular"

    class SplitStrategy(models.TextChoices):
        AUTO = "AUTO", "Automatic (5->[2,2,1]/[2,1,1,1]*, 4->[2,2]/[2,1,1]*, 3->[2,1]*, 2->[2], 1->[1])"
        TWO_TWO_ONE = "2+2+1", "Two Doubles + One Single (5 slots, randomized*)"
        TWO_ONE_ONE_ONE = "2+1+1+1", "One Double + Three Singles (5 slots, randomized*)"
        TWO_TWO = "2+2", "Two Doubles (4 slots)"
        TWO_ONE_ONE = "2+1+1", "One Double + Two Singles (4 slots, randomized*)"
        TWO_ONE = "2+1", "One Double + One Single (3 slots, randomized*)"
        DOUBLE_ONLY = "2", "Single Double Period (2 slots)"
        ONE_ONE = "1+1", "Two Single Periods (2 slots)"
        SINGLE_ONLY = "SINGLE_ONLY", "Single Periods Only"

    name = models.CharField(max_length=120)
    short_name = models.CharField(
        max_length=30,
        blank=True,
        help_text="Compact code displayed on timetable cells (e.g., C-MATHS, E-MATHS, BIO, GKA).",
    )
    code = models.CharField(max_length=24, unique=True)
    category = models.CharField(
        max_length=16,
        choices=Category.choices,
        default=Category.ELECTIVE,
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name="subjects",
    )
    programmes = models.ManyToManyField(
        Programme,
        blank=True,
        related_name="subjects",
    )
    default_weekly_slots = models.PositiveSmallIntegerField(
        default=4,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text="Default weekly periods when no form-specific SubjectAllocation override exists.",
    )
    is_double_period_preferred = models.BooleanField(default=True)
    split_strategy = models.CharField(
        max_length=20,
        choices=SplitStrategy.choices,
        default=SplitStrategy.AUTO,
    )
    alternative_group = models.CharField(
        max_length=50,
        blank=True,
        help_text="Optional group tag for subjects that may be co-scheduled as parallel electives.",
    )
    is_examinable = models.BooleanField(default=True)

    class Meta:
        ordering = ["category", "name"]
        verbose_name = "Subject"
        verbose_name_plural = "Subjects"

    @property
    def display_label(self) -> str:
        return (self.short_name or self.code or self.name).strip()

    @property
    def is_core(self) -> bool:
        return self.category == self.Category.CORE

    @property
    def is_elective(self) -> bool:
        return self.category == self.Category.ELECTIVE

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        if not self.short_name:
            self.short_name = self.code
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.display_label})"


class FormMasterAssignment(BaseModel):
    """Yearly assignment of a Form Master to a ClassGroup by the Academic Head."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="form_master_assignments",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name="form_master_assignments",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name="form_master_assignments",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_form_master_assignments",
    )
    notified_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["academic_year", "class_group__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "class_group"],
                name="unique_form_master_per_year_class",
            )
        ]
        verbose_name = "Form Master Assignment"
        verbose_name_plural = "Form Master Assignments"

    def _should_sync_live_class_group(self) -> bool:
        if not self.academic_year_id:
            return False
        if self.academic_year.is_current:
            return True
        return not AcademicYear.objects.filter(is_current=True).exists()

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self._should_sync_live_class_group():
            target_master = self.teacher if self.is_active else None
            if self.class_group.form_master_id != (
                target_master.pk if target_master else None
            ):
                self.class_group.form_master = target_master
                self.class_group.save(update_fields=["form_master", "updated_at"])

    def delete(self, *args, **kwargs):
        should_clear = (
            self._should_sync_live_class_group()
            and self.class_group_id
            and self.class_group.form_master_id == self.teacher_id
        )
        class_group = self.class_group if should_clear else None
        result = super().delete(*args, **kwargs)
        if class_group is not None:
            fallback = (
                FormMasterAssignment.objects.filter(
                    class_group=class_group,
                    is_active=True,
                )
                .exclude(academic_year__is_current=False)
                .select_related("teacher")
                .first()
            )
            class_group.form_master = fallback.teacher if fallback else None
            class_group.save(update_fields=["form_master", "updated_at"])
        return result

    def __str__(self):
        return f"{self.class_group.name} -> {self.teacher} ({self.academic_year.name})"


class TimeTable(BaseModel):
    """Master timetable configuration and pre-generation governance window for an AcademicYear."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft / Allocation Open"
        GENERATING = "GENERATING", "Generating"
        PUBLISHED = "PUBLISHED", "Published"
        ARCHIVED = "ARCHIVED", "Archived"

    academic_year = models.OneToOneField(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="timetable",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="timetables",
    )
    title = models.CharField(
        max_length=150,
        default="Provisional Teaching Timetable",
    )
    subtitle = models.CharField(
        max_length=150,
        blank=True,
        help_text="Optional print subtitle (e.g., Semester/Term or Form header).",
    )
    footer_note = models.CharField(
        max_length=255,
        blank=True,
        help_text="Optional footer announcement printed on timetable sheets (e.g., intervention credit hours notice).",
    )
    signatory_label = models.CharField(
        max_length=120,
        default="Timetable Committee",
        help_text="Signatory/committee label printed on timetable sheets.",
    )
    lessons_start_time = models.TimeField(
        default=datetime_time(7, 0),
        help_text="Daily start time of the first teaching period for this academic year (e.g., 07:00).",
    )
    lessons_end_time = models.TimeField(
        default=datetime_time(16, 0),
        help_text="Daily closing time of the last teaching period for this academic year (e.g., 15:00 last year vs 16:00 this year).",
    )
    period_duration_minutes = models.PositiveSmallIntegerField(
        default=60,
        validators=[MinValueValidator(20), MaxValueValidator(180)],
        help_text="Duration in minutes of a single teaching period for this academic year (e.g., 60, 50, or 45).",
    )
    max_weekly_slots_per_subject = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text="Maximum weekly lesson periods allowed for a single subject (configured by Admin / Academic Head).",
    )
    breaks_config = models.JSONField(
        default=list,
        blank=True,
        help_text="Configurable break windows for this academic year, e.g. [{'label': 'BREAK FAST', 'start': '09:00', 'end': '09:30'}, {'label': 'LUNCH', 'start': '12:30', 'end': '13:00'}].",
    )
    include_bookends = models.BooleanField(
        default=False,
        help_text="Include morning prep before lessons_start_time and closing activity after lessons_end_time.",
    )
    morning_prep_start = models.TimeField(
        default=datetime_time(6, 0),
        help_text="Start time for morning prep / cleaning bookend slot when bookends are enabled.",
    )
    morning_prep_label = models.CharField(
        max_length=40,
        default="CLEANING/MORNING PREP",
    )
    closing_duration_minutes = models.PositiveSmallIntegerField(
        default=60,
        validators=[MinValueValidator(10), MaxValueValidator(180)],
        help_text="Duration in minutes for the closing bookend column after lessons_end_time.",
    )
    closing_label = models.CharField(
        max_length=40,
        default="CLOSING",
    )
    planned_generation_date = models.DateField(
        null=True,
        blank=True,
        help_text="Target date when the admin/academic head will generate the timetable (HOD allocations open ~14 days prior).",
    )
    allocation_lead_days = models.PositiveSmallIntegerField(
        default=14,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
        help_text="Number of days before timetable generation when HODs allocate classes and teachers are notified (default 14 days / 2 weeks).",
    )
    preference_window_open = models.BooleanField(
        default=True,
        help_text="Whether assigned teachers can currently submit advisory day/period preferences.",
    )
    preference_deadline = models.DateField(
        null=True,
        blank=True,
        help_text="Deadline for teachers to submit advisory teaching slot preferences before generation.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    last_generated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-academic_year__start_date"]
        verbose_name = "Timetable"
        verbose_name_plural = "Timetables"

    @property
    def recommended_allocation_open_date(self):
        if self.planned_generation_date:
            return self.planned_generation_date - timedelta(
                days=int(self.allocation_lead_days or 14)
            )
        return None

    def is_preference_submission_open(self, on_date=None) -> bool:
        if not self.preference_window_open:
            return False
        if self.status == self.Status.ARCHIVED:
            return False
        check_date = on_date or timezone.localdate()
        if self.preference_deadline and check_date > self.preference_deadline:
            return False
        return True

    def __str__(self):
        return f"{self.title} ({self.academic_year.name})"


class TimeSlot(BaseModel):
    """Bell schedule time column (Lesson, Vertical Break Barrier, or Non-Teaching Bookend)."""

    class SlotType(models.TextChoices):
        LESSON = "LessonTime", "Lesson Period"
        BREAK = "BreakTime", "Break Period (Vertical Barrier)"
        PREP = "PrepTime", "Bookend / Non-Teaching Activity (Prep / Closing)"

    timetable = models.ForeignKey(
        TimeTable,
        on_delete=models.CASCADE,
        related_name="timeslots",
    )
    order = models.PositiveSmallIntegerField()
    label = models.CharField(
        max_length=40,
        blank=True,
        help_text="Column header label (e.g., 1ST, 2ND, BREAK FAST, LUNCH, CLEANING/MORNING PREP, CLOSING).",
    )
    start = models.TimeField()
    end = models.TimeField()
    type = models.CharField(
        max_length=20,
        choices=SlotType.choices,
        default=SlotType.LESSON,
    )
    can_be_double_with = models.OneToOneField(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="double_previous_slot",
    )

    class Meta:
        ordering = ["order", "start"]
        constraints = [
            models.UniqueConstraint(
                fields=["timetable", "order"],
                name="unique_timeslot_order_per_timetable",
            )
        ]
        verbose_name = "Time Slot"
        verbose_name_plural = "Time Slots"

    def clean(self):
        super().clean()
        if self.start and self.end and self.end <= self.start:
            raise ValidationError(
                {"end": "Time slot end time must be after start time."}
            )

    @property
    def duration_minutes(self) -> int:
        if not (self.start and self.end):
            return 0
        dt_start = datetime.combine(date.today(), self.start)
        dt_end = datetime.combine(date.today(), self.end)
        return max(0, int((dt_end - dt_start).total_seconds() // 60))

    @property
    def duration_hours(self) -> float:
        return round(self.duration_minutes / 60.0, 2)

    @property
    def time_range_label(self) -> str:
        if not (self.start and self.end):
            return ""
        return f"{self.start.strftime('%H:%M')} - {self.end.strftime('%H:%M')}"

    def __str__(self):
        title = self.label or f"Slot {self.order}"
        return f"{title} ({self.time_range_label})"


class Period(BaseModel):
    """Concrete weekday + time-slot cell in a school's weekly timetable."""

    class Day(models.TextChoices):
        MONDAY = "Mon", "Monday"
        TUESDAY = "Tue", "Tuesday"
        WEDNESDAY = "Wed", "Wednesday"
        THURSDAY = "Thu", "Thursday"
        FRIDAY = "Fri", "Friday"

    DAY_ORDER = {
        "Mon": 1,
        "Tue": 2,
        "Wed": 3,
        "Thu": 4,
        "Fri": 5,
    }

    timetable = models.ForeignKey(
        TimeTable,
        on_delete=models.CASCADE,
        related_name="periods",
    )
    timeslot = models.ForeignKey(
        TimeSlot,
        on_delete=models.CASCADE,
        related_name="periods",
    )
    day = models.CharField(max_length=10, choices=Day.choices)

    class Meta:
        ordering = ["day", "timeslot__order"]
        constraints = [
            models.UniqueConstraint(
                fields=["timetable", "day", "timeslot"],
                name="unique_period_per_timetable_day_slot",
            )
        ]
        verbose_name = "Timetable Period"
        verbose_name_plural = "Timetable Periods"

    def __str__(self):
        return f"{self.get_day_display()} - {self.timeslot}"


class SubjectAllocation(BaseModel):
    """Weekly periods for a Subject in one class year of an AcademicYear.

    SHTS classes use the SHS row for the same year until they have their own.
    """

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="subject_allocations",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="form_allocations",
    )
    form = models.CharField("class year", max_length=5, choices=ClassYear.choices)
    required_slots = models.PositiveSmallIntegerField(
        default=4,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text="Required weekly periods for this subject in this form (e.g., 4 in Form 2, 5 in Form 3 with intervention credit hour).",
    )
    split_strategy_override = models.CharField(
        max_length=20,
        choices=Subject.SplitStrategy.choices,
        blank=True,
        help_text="Optional form-specific block split override (e.g., 2+2+1 for 5 slots in Form 3).",
    )

    class Meta:
        ordering = ["form", "subject__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "subject", "form"],
                name="unique_subject_allocation_per_year_form",
            )
        ]
        verbose_name = "Subject Allocation"
        verbose_name_plural = "Subject Allocations"

    @property
    def effective_split_strategy(self) -> str:
        return self.split_strategy_override or self.subject.split_strategy

    def __str__(self):
        return (
            f"{self.get_form_display()} - {self.subject.display_label}: "
            f"{self.required_slots} slots"
        )


class ParallelSubjectGroup(BaseModel):
    """Intra-class alternative electives taught concurrently in the same period (1/2 split cell)."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="parallel_subject_groups",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name="parallel_subject_groups",
    )
    name = models.CharField(
        max_length=80,
        help_text="Label for the parallel elective group (e.g., Elective Option A: French / History).",
    )
    subjects = models.ManyToManyField(
        Subject,
        related_name="parallel_groups",
    )

    class Meta:
        ordering = ["class_group__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "class_group", "name"],
                name="unique_parallel_group_per_class_year",
            )
        ]
        verbose_name = "Parallel Subject Group"
        verbose_name_plural = "Parallel Subject Groups"

    def __str__(self):
        return f"{self.class_group.name} - {self.name}"


class TeacherClassification(BaseModel):
    """HOD assignment of a teacher to a (Subject, ClassGroup) for an AcademicYear."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="teacher_classifications",
    )
    timetable = models.ForeignKey(
        TimeTable,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="teacher_classifications",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name="teaching_classifications",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="teacher_classifications",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name="teacher_classifications",
    )
    joint_group = models.CharField(
        max_length=60,
        blank=True,
        db_index=True,
        help_text="Optional tag for combined/joint multi-class sessions taught together in the same period (e.g., 'ICT-3B-3A3').",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_teacher_classifications",
    )
    notified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when the teacher was notified of this assignment for the academic year.",
    )

    class Meta:
        ordering = ["class_group__name", "subject__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "subject", "class_group"],
                name="unique_subject_teacher_per_class_year",
            )
        ]
        verbose_name = "Teacher Classification"
        verbose_name_plural = "Teacher Classifications"

    def save(self, *args, **kwargs):
        if self.timetable_id is None and self.academic_year_id:
            tt = TimeTable.objects.filter(academic_year_id=self.academic_year_id).first()
            if tt:
                self.timetable = tt
        self.joint_group = (self.joint_group or "").strip()
        super().save(*args, **kwargs)

    def __str__(self):
        joint_suffix = f" [Joint: {self.joint_group}]" if self.joint_group else ""
        return f"{self.teacher} -> {self.subject.display_label} ({self.class_group.name}){joint_suffix}"


class StudentSubjectChoice(BaseModel):
    """Where a student's subject differs from their class's (D25).

    With no row, a student takes the subject with their own class.
    """

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="student_subject_choices",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="subject_choices",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="student_choices",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="student_subject_choices",
        help_text="The other class the student joins. Blank means not taken.",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_subject_choices",
    )

    class Meta:
        ordering = ["student__full_name", "subject__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "student", "subject"],
                name="unique_subject_choice_per_student_year",
            )
        ]
        verbose_name = "Student Subject Choice"
        verbose_name_plural = "Student Subject Choices"

    def __str__(self):
        where = f"with {self.class_group.name}" if self.class_group_id else "not taken"
        return f"{self.student.full_name} - {self.subject.display_label}: {where}"


class TeacherPreference(BaseModel):
    """Advisory teaching slot preferences submitted by an assigned teacher before timetable generation."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="teacher_preferences",
    )
    timetable = models.ForeignKey(
        TimeTable,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="teacher_preferences",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name="slot_preferences",
    )
    preferred_days = models.JSONField(
        default=list,
        blank=True,
        help_text="List of preferred teaching day codes (e.g., ['Mon', 'Tue', 'Thu']). Evaluated as an advisory soft constraint.",
    )
    preferred_timeslots = models.ManyToManyField(
        TimeSlot,
        blank=True,
        related_name="preferred_by_teachers",
        help_text="Preferred teaching time slots. Evaluated as an advisory soft constraint by the generator.",
    )
    preferred_periods = models.ManyToManyField(
        Period,
        blank=True,
        related_name="preferred_by_teachers",
        help_text="Optional specific day+slot periods preferred by the teacher. Evaluated as an advisory soft constraint.",
    )
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["academic_year", "teacher__user__username"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "teacher"],
                name="unique_teacher_preference_per_year",
            )
        ]
        verbose_name = "Teacher Slot Preference"
        verbose_name_plural = "Teacher Slot Preferences"

    def clean(self):
        super().clean()
        valid_days = {choice[0] for choice in Period.Day.choices}
        if self.preferred_days:
            if not isinstance(self.preferred_days, list) or any(
                d not in valid_days for d in self.preferred_days
            ):
                raise ValidationError(
                    {
                        "preferred_days": f"Preferred days must be a list of valid day codes ({', '.join(sorted(valid_days))})."
                    }
                )

    def save(self, *args, **kwargs):
        if self.timetable_id is None and self.academic_year_id:
            tt = TimeTable.objects.filter(academic_year_id=self.academic_year_id).first()
            if tt:
                self.timetable = tt
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Preferences for {self.teacher} ({self.academic_year.name})"


class ReservedPeriod(BaseModel):
    """Fixed school-wide or form-scoped non-lesson event (e.g., WORSHIP, PLC/VLC, Form 3 RESEARCH)."""

    class LevelScope(models.TextChoices):
        ALL = "ALL", "All Forms (School-Wide)"
        KG = "KG", "Kindergarten"
        KG1 = "KG1", "KG 1"
        KG2 = "KG2", "KG 2"
        PRIMARY = "PRIMARY", "Primary"
        P1 = "P1", "Primary 1"
        P2 = "P2", "Primary 2"
        P3 = "P3", "Primary 3"
        P4 = "P4", "Primary 4"
        P5 = "P5", "Primary 5"
        P6 = "P6", "Primary 6"
        JHS = "JHS", "Junior High School"
        JHS1 = "JHS1", "JHS 1"
        JHS2 = "JHS2", "JHS 2"
        JHS3 = "JHS3", "JHS 3"
        SHS = "SHS", "Senior High School"
        SHS1 = "SHS1", "SHS 1 (Form 1 Only)"
        SHS2 = "SHS2", "SHS 2 (Form 2 Only)"
        SHS3 = "SHS3", "SHS 3 (Form 3 Only)"
        SHTS = "SHTS", "Senior High Technical School"
        SHTS1 = "SHTS1", "SHTS 1"
        SHTS2 = "SHTS2", "SHTS 2"
        SHTS3 = "SHTS3", "SHTS 3"

    timetable = models.ForeignKey(
        TimeTable,
        on_delete=models.CASCADE,
        related_name="reserved_periods",
    )
    name = models.CharField(
        max_length=80,
        help_text="Reserved event name (e.g., WORSHIP, PLC/VLC, RESEARCH).",
    )
    short_code = models.CharField(
        max_length=20,
        blank=True,
        help_text="Compact code displayed on timetable cells (e.g., WORSHIP, PLC/VLC, R).",
    )
    day = models.CharField(max_length=10, choices=Period.Day.choices)
    timeslot = models.ForeignKey(
        TimeSlot,
        on_delete=models.CASCADE,
        related_name="reserved_periods",
    )
    applies_to_level = models.CharField(
        max_length=10,
        choices=LevelScope.choices,
        default=LevelScope.ALL,
        help_text="Whether this reserved period applies school-wide (ALL) or to a specific cohort (e.g., SHS3 for Form 3 Research).",
    )
    purpose = models.ForeignKey(
        Subject,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reserved_periods",
    )

    class Meta:
        ordering = ["day", "timeslot__order", "applies_to_level"]
        constraints = [
            models.UniqueConstraint(
                fields=["timetable", "day", "timeslot", "applies_to_level"],
                name="unique_reserved_period_slot_level",
            )
        ]
        verbose_name = "Reserved Period"
        verbose_name_plural = "Reserved Periods"

    @property
    def display_label(self) -> str:
        return (self.short_code or self.name).strip()

    def matches_class_group(self, class_group: ClassGroup) -> bool:
        if self.applies_to_level == self.LevelScope.ALL:
            return True
        return (
            class_group.level_choice == self.applies_to_level
            or class_group.school_level == self.applies_to_level
        )

    def clean(self):
        super().clean()
        if self.timetable_id and self.timeslot_id:
            if self.timeslot.timetable_id != self.timetable_id:
                raise ValidationError(
                    {"timeslot": "Reserved period time slot must belong to the same timetable."}
                )
            if self.timeslot.type != TimeSlot.SlotType.LESSON:
                raise ValidationError(
                    {"timeslot": "Reserved events can only be placed on Lesson time slots."}
                )

    def save(self, *args, **kwargs):
        if not self.short_code:
            self.short_code = self.name[:20]
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.get_day_display()} - {self.timeslot} [{self.applies_to_level}])"


class Schedule(BaseModel):
    """Scheduled lesson or reserved event in a (TimeTable, ClassGroup, Period) slot."""

    timetable = models.ForeignKey(
        TimeTable,
        on_delete=models.CASCADE,
        related_name="schedules",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name="schedules",
    )
    period = models.ForeignKey(
        Period,
        on_delete=models.CASCADE,
        related_name="schedules",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="schedules",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="schedules",
    )
    reserved_label = models.CharField(
        max_length=80,
        blank=True,
        help_text="Populated when a period is reserved by a school/form event (e.g., WORSHIP, PLC/VLC, RESEARCH).",
    )
    block_id = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
        help_text="Shared identifier linking consecutive periods of a double-period block or parallel/joint block.",
    )
    is_parallel = models.BooleanField(default=False)
    joint_group = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["period__day", "period__timeslot__order", "class_group__name"]
        indexes = [
            models.Index(
                fields=["timetable", "class_group", "period"],
                name="idx_sched_tt_class_period",
            ),
            models.Index(
                fields=["timetable", "teacher", "period"],
                name="idx_sched_tt_teacher_period",
            ),
        ]
        verbose_name = "Schedule Slot"
        verbose_name_plural = "Schedule Slots"

    @property
    def display_title(self) -> str:
        if self.reserved_label:
            return self.reserved_label
        if self.subject:
            return self.subject.display_label
        return ""

    def __str__(self):
        label = self.display_title or "Free"
        return f"{self.class_group.name} | {self.period} | {label}"


class TimetableGenerationReport(BaseModel):
    """Audit and diagnostic report for a timetable generation run, including advisory preference metrics."""

    class Status(models.TextChoices):
        SUCCESS = "success", "Success"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="timetable_reports",
    )
    timetable = models.ForeignKey(
        TimeTable,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="generation_reports",
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="triggered_timetable_reports",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SUCCESS,
    )
    fitness_score = models.FloatField(default=0.0)
    critical_conflicts = models.PositiveIntegerField(default=0)
    high_severity_issues = models.PositiveIntegerField(default=0)
    repairs_applied = models.PositiveIntegerField(default=0)
    generations_run = models.PositiveIntegerField(default=0)
    preferences_evaluated = models.PositiveIntegerField(default=0)
    preferences_satisfied = models.PositiveIntegerField(default=0)
    preferences_overridden = models.PositiveIntegerField(default=0)
    summary_json = models.JSONField(default=dict, blank=True)
    conflicts_json = models.JSONField(default=list, blank=True)
    preference_report_json = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Timetable Generation Report"
        verbose_name_plural = "Timetable Generation Reports"

    def __str__(self):
        return f"Timetable Report ({self.academic_year.name}) - {self.status} ({self.fitness_score:.1f})"


class LessonAttendance(BaseModel):
    """Classroom lesson attendance session recorded by a subject teacher."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="lesson_attendances",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lesson_attendances",
    )
    schedule = models.ForeignKey(
        Schedule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lesson_attendances",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name="lesson_attendances",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="lesson_attendances",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name="lesson_attendances",
    )
    period = models.ForeignKey(
        Period,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lesson_attendances",
    )
    date = models.DateField(default=timezone.localdate)
    topic_taught = models.CharField(max_length=200, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "class_group", "subject", "teacher", "date", "period"],
                condition=models.Q(period__isnull=False),
                name="unique_lesson_attendance_with_period",
            ),
            models.UniqueConstraint(
                fields=["academic_year", "class_group", "subject", "teacher", "date"],
                condition=models.Q(period__isnull=True),
                name="unique_lesson_attendance_without_period",
            ),
        ]
        verbose_name = "Lesson Attendance"
        verbose_name_plural = "Lesson Attendances"

    def __str__(self):
        return f"{self.class_group.name} - {self.subject.display_label} ({self.date})"


class LessonAttendanceRecord(BaseModel):
    """Per-student attendance mark within a LessonAttendance session."""

    class Status(models.TextChoices):
        PRESENT = "Present", "Present"
        ABSENT = "Absent", "Absent"
        LATE = "Late", "Late"
        EXCUSED = "Excused", "Excused"

    attendance = models.ForeignKey(
        LessonAttendance,
        on_delete=models.CASCADE,
        related_name="records",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="lesson_attendance_records",
    )
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.PRESENT,
    )
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["student__full_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["attendance", "student"],
                name="unique_student_per_lesson_attendance",
            )
        ]
        verbose_name = "Lesson Attendance Record"
        verbose_name_plural = "Lesson Attendance Records"

    def __str__(self):
        return f"{self.student.full_name}: {self.status} ({self.attendance})"


class MarkStatus(models.TextChoices):
    """What a mark means when a student has no score."""

    SCORED = "scored", "Scored"
    ABSENT = "absent", "Absent"
    EXCUSED = "excused", "Excused"


class Assessment(BaseModel):
    """Continuous Assessment (SBA) and Terminal Examination configuration for a class and subject."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="assessments",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assessments",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name="assessments",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="assessments",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assessments",
    )
    classwork_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("30.00"),
        help_text="Continuous Assessment (SBA) percentage weight (e.g., 30%).",
    )
    exam_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("70.00"),
        help_text="Terminal Examination percentage weight (e.g., 70%).",
    )
    is_locked = models.BooleanField(
        default=False, help_text="Approved results. Only reopening allows a change."
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submitted_assessments",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_assessments",
    )
    return_reason = models.CharField(
        max_length=255,
        blank=True,
        help_text="Why the marks were last returned or reopened.",
    )
    needs_approval = models.BooleanField(
        default=True,
        editable=False,
        help_text="Off for past years' results, issued before approval existed.",
    )

    class Meta:
        ordering = ["class_group__name", "subject__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "academic_term", "class_group", "subject"],
                name="unique_assessment_per_term_class_subject",
            ),
            models.UniqueConstraint(
                fields=["academic_year", "class_group", "subject"],
                condition=models.Q(academic_term__isnull=True),
                name="unique_assessment_null_term_class_subject",
            ),
        ]
        verbose_name = "Subject Assessment"
        verbose_name_plural = "Subject Assessments"

    @property
    def approval_state(self):
        """``approved``, ``submitted``, ``returned`` or ``open``."""
        if self.is_locked:
            return "approved"
        if self.submitted_at:
            return "submitted"
        return "returned" if self.return_reason else "open"

    @property
    def approval_label(self):
        return {
            "approved": "Approved",
            "submitted": "Waiting for approval",
            "returned": "Returned",
            "open": "Open",
        }[self.approval_state]

    @property
    def is_provisional(self):
        """Whether its results still have to say that nobody has approved them."""
        return self.needs_approval and not self.is_locked

    def require_open(self):
        """Refuse any change to marks that are approved or with the approver."""
        if self.is_locked:
            raise ValidationError("This assessment is locked and cannot be modified.")
        if self.submitted_at:
            raise ValidationError(
                "These marks are waiting for approval. Ask the approver to return them "
                "before changing anything."
            )

    def clean(self):
        super().clean()
        cw = (
            Decimal("0.00")
            if self.classwork_percentage is None
            else self.classwork_percentage
        )
        ex = (
            Decimal("0.00")
            if self.exam_percentage is None
            else self.exam_percentage
        )
        if cw < Decimal("0.00") or ex < Decimal("0.00"):
            raise ValidationError("Assessment percentage weights cannot be negative.")
        if cw + ex != Decimal("100.00"):
            raise ValidationError(
                "Classwork percentage and Examination percentage must sum to 100%."
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.class_group.name} - {self.subject.display_label} ({self.academic_year.name})"


class ClassWork(BaseModel):
    """Individual SBA / Continuous Assessment exercise, quiz, project, or mid-term test."""

    assessment = models.ForeignKey(
        Assessment,
        on_delete=models.CASCADE,
        related_name="classworks",
    )
    title = models.CharField(max_length=120, default="Class Exercise")
    max_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("20.00"),
        validators=[MinValueValidator(Decimal("1.00"))],
    )
    date_conducted = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["date_conducted", "created_at"]
        verbose_name = "ClassWork Exercise"
        verbose_name_plural = "ClassWork Exercises"

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.title} (/{self.max_score}) - {self.assessment}"


class StudentMark(BaseModel):
    """What classwork and examination marks have in common."""

    status = models.CharField(
        max_length=10, choices=MarkStatus.choices, default=MarkStatus.SCORED
    )

    class Meta:
        abstract = True

    @property
    def entry(self):
        """The score, or ``Absent`` or ``Excused`` in its place."""
        if self.status == MarkStatus.SCORED:
            return str(self.score)
        return self.get_status_display()


class ClassWorkMark(StudentMark):
    """Per-student mark on a ClassWork exercise."""

    classwork = models.ForeignKey(
        ClassWork,
        on_delete=models.CASCADE,
        related_name="marks",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="classwork_marks",
    )
    score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    remarks = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["student__full_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["classwork", "student"],
                name="unique_student_per_classwork",
            )
        ]
        verbose_name = "ClassWork Mark"
        verbose_name_plural = "ClassWork Marks"

    def clean(self):
        super().clean()
        if self.score is not None:
            if self.score < Decimal("0.00"):
                raise ValidationError({"score": "Score cannot be negative."})
            if self.classwork_id and self.score > self.classwork.max_score:
                raise ValidationError(
                    {
                        "score": f"Score ({self.score}) cannot exceed maximum score ({self.classwork.max_score})."
                    }
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student.full_name}: {self.score}/{self.classwork.max_score}"


class Examination(BaseModel):
    """Terminal examination component for an Assessment."""

    assessment = models.OneToOneField(
        Assessment,
        on_delete=models.CASCADE,
        related_name="examination",
    )
    title = models.CharField(max_length=120, default="End of Term Examination")
    max_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("100.00"),
        validators=[MinValueValidator(Decimal("1.00"))],
    )
    date_conducted = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["-date_conducted"]
        verbose_name = "Examination"
        verbose_name_plural = "Examinations"

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.title} (/{self.max_score}) - {self.assessment}"


class ExamMark(StudentMark):
    """Per-student terminal examination mark."""

    examination = models.ForeignKey(
        Examination,
        on_delete=models.CASCADE,
        related_name="marks",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="exam_marks",
    )
    score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    remarks = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["student__full_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["examination", "student"],
                name="unique_student_per_examination",
            )
        ]
        verbose_name = "Examination Mark"
        verbose_name_plural = "Examination Marks"

    def clean(self):
        super().clean()
        if self.score is not None:
            if self.score < Decimal("0.00"):
                raise ValidationError({"score": "Score cannot be negative."})
            if self.examination_id and self.score > self.examination.max_score:
                raise ValidationError(
                    {
                        "score": f"Score ({self.score}) cannot exceed maximum score ({self.examination.max_score})."
                    }
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student.full_name}: {self.score}/{self.examination.max_score}"


class GradingScale(BaseModel):
    """A school's own grades for one level.

    JHS is absent because every school uses the official NaCCA scale. KG and
    Primary show scores only until the school adds a scale.
    """

    class Level(models.TextChoices):
        KG = SchoolLevel.KG.value, "Kindergarten"
        PRIMARY = SchoolLevel.PRIMARY.value, "Primary"
        SHS = SchoolLevel.SHS.value, "SHS and SHTS"

    school_level = models.CharField(
        max_length=10,
        choices=Level.choices,
        unique=True,
        help_text=(
            "Changes apply the next time marks are saved. Locked gradebooks keep "
            "their grades."
        ),
    )

    class Meta:
        ordering = ["school_level"]
        verbose_name = "Grading Scale"
        verbose_name_plural = "Grading Scales"

    def __str__(self):
        return self.get_school_level_display()


class GradeBand(BaseModel):
    """One grade in a scale, given from its minimum score up to the next grade."""

    scale = models.ForeignKey(
        GradingScale, on_delete=models.CASCADE, related_name="bands"
    )
    grade = models.CharField(max_length=8)
    remark = models.CharField(max_length=60, blank=True)
    minimum_score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )

    class Meta:
        ordering = ["-minimum_score"]
        constraints = [
            models.UniqueConstraint(
                fields=["scale", "grade"], name="unique_grade_per_scale"
            ),
            models.UniqueConstraint(
                fields=["scale", "minimum_score"],
                name="unique_minimum_score_per_scale",
            ),
        ]
        verbose_name = "Grade"
        verbose_name_plural = "Grades"

    def __str__(self):
        return f"{self.grade} from {self.minimum_score}%"


class TotalAssessment(BaseModel):
    """Computed SBA + Examination weighted total, grade, and rank for a student in a subject."""

    assessment = models.ForeignKey(
        Assessment,
        on_delete=models.CASCADE,
        related_name="total_assessments",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="total_assessments",
    )
    raw_classwork_score = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    raw_classwork_max = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    scaled_classwork_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    raw_exam_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    scaled_exam_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    total_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    grade = models.CharField(max_length=8, blank=True)
    remarks = models.CharField(max_length=60, blank=True)
    position = models.PositiveSmallIntegerField(null=True, blank=True)
    exam_status = models.CharField(
        max_length=10, choices=MarkStatus.choices, default=MarkStatus.SCORED
    )

    class Meta:
        ordering = ["-total_score", "student__full_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["assessment", "student"],
                name="unique_student_per_total_assessment",
            )
        ]
        verbose_name = "Total Assessment"
        verbose_name_plural = "Total Assessments"

    @property
    def is_excused(self):
        """Excused from the exam, so there is no total, grade or position."""
        return self.exam_status == MarkStatus.EXCUSED

    @property
    def is_exam_absent(self):
        return self.exam_status == MarkStatus.ABSENT

    def __str__(self):
        return f"{self.student.full_name} - {self.assessment.subject.display_label}: {self.total_score}% ({self.grade})"


class MarkChange(BaseModel):
    """One mark entered, changed or removed. Never edited or deleted by staff."""

    assessment = models.ForeignKey(
        Assessment,
        on_delete=models.CASCADE,
        related_name="mark_changes",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="mark_changes",
    )
    component = models.CharField(
        max_length=120, help_text="The exercise or examination title."
    )
    old_entry = models.CharField(max_length=20, blank=True)
    new_entry = models.CharField(max_length=20, blank=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mark_changes",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["assessment", "created_at"])]
        verbose_name = "Mark Change"
        verbose_name_plural = "Mark Changes"

    def __str__(self):
        return (
            f"{self.student.full_name}, {self.component}: "
            f"{self.old_entry or 'blank'} to {self.new_entry or 'blank'}"
        )


class TeacherAttendance(BaseModel):
    """Daily or scheduled-period teacher attendance record tracked by HODs and the Academic Head."""

    class Status(models.TextChoices):
        PRESENT = "Present", "Present"
        LATE = "Late", "Late"
        ABSENT = "Absent", "Absent"
        OFFICIAL_DUTY = "OfficialDuty", "On Official Duty / Excused"

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="teacher_attendances",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="teacher_attendances",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name="teacher_attendances",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="teacher_attendances",
    )
    schedule = models.ForeignKey(
        Schedule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="teacher_attendances",
    )
    date = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PRESENT,
    )
    check_in_time = models.TimeField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_teacher_attendances",
    )
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-date", "teacher__user__first_name", "teacher__user__username"]
        constraints = [
            models.UniqueConstraint(
                fields=["teacher", "date"],
                condition=models.Q(schedule__isnull=True),
                name="unique_daily_teacher_attendance",
            ),
            models.UniqueConstraint(
                fields=["teacher", "date", "schedule"],
                condition=models.Q(schedule__isnull=False),
                name="unique_schedule_teacher_attendance",
            ),
        ]
        verbose_name = "Teacher Attendance"
        verbose_name_plural = "Teacher Attendances"

    def __str__(self):
        return f"{self.teacher} — {self.get_status_display()} ({self.date})"


class ClassAttendance(BaseModel):
    """Form Master daily classroom attendance register for a ClassGroup."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="class_attendances",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="class_attendances",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        related_name="class_attendances",
    )
    date = models.DateField(default=timezone.localdate)
    marked_by = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="marked_class_attendances",
    )
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-date", "class_group__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["class_group", "date"],
                name="unique_class_attendance_per_day",
            )
        ]
        verbose_name = "Class Attendance Session"
        verbose_name_plural = "Class Attendance Sessions"

    def __str__(self):
        return f"{self.class_group.name} Class Register ({self.date})"


class ClassAttendanceRecord(BaseModel):
    """Per-student daily classroom attendance mark recorded by a Form Master."""

    class Status(models.TextChoices):
        PRESENT = "Present", "Present"
        ABSENT = "Absent", "Absent"
        LATE = "Late", "Late"
        EXCUSED = "Excused", "Excused"
        ON_EXEAT = "OnExeat", "On Exeat"
        INFIRMARY = "Infirmary", "Infirmary / Sick Bay"

    attendance = models.ForeignKey(
        ClassAttendance,
        on_delete=models.CASCADE,
        related_name="records",
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="class_attendance_records",
    )
    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.PRESENT,
    )
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["student__full_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["attendance", "student"],
                name="unique_student_per_class_attendance",
            )
        ]
        verbose_name = "Class Attendance Record"
        verbose_name_plural = "Class Attendance Records"

    def __str__(self):
        return f"{self.student.full_name}: {self.status} ({self.attendance.date})"


class AssessmentReminder(BaseModel):
    """Assessment or mark-entry reminder created by a Teacher, HOD, or Academic Head."""

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="assessment_reminders",
    )
    academic_term = models.ForeignKey(
        AcademicTerm,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assessment_reminders",
    )
    teacher = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name="assessment_reminders",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_assessment_reminders",
    )
    class_group = models.ForeignKey(
        ClassGroup,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="assessment_reminders",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="assessment_reminders",
    )
    title = models.CharField(max_length=140)
    due_date = models.DateField()
    notes = models.CharField(max_length=255, blank=True)
    is_completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["is_completed", "due_date", "-created_at"]
        verbose_name = "Assessment Reminder"
        verbose_name_plural = "Assessment Reminders"

    @property
    def is_overdue(self) -> bool:
        return (not self.is_completed) and bool(
            self.due_date and self.due_date < timezone.localdate()
        )

    def __str__(self):
        return f"{self.title} ({self.teacher} · due {self.due_date})"


