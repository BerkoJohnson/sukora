import re
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count

from core.models import (
    AcademicTerm,
    AcademicYear,
    BASIC_SCHOOL_LEVELS,
    Campus,
    ClassGroup,
    ClassYear,
    Dormitory,
    DormitoryRoom,
    House,
    Programme,
    SchoolConfiguration,
    SchoolLevel,
    SCHOOL_LEVEL_GRADE_BOUNDS,
    SECONDARY_SCHOOL_LEVELS,
    Student,
    format_level_cohort_code,
    normalize_enabled_school_levels,
)
from core.services.calendar_guard import active_academic_terms
from core.services.student_import import (
    commit_student_roster,
    summarize_roster_validation,
    validate_student_roster,
)


# Basic classes of one year are lettered, so P4 can have classes P4A to P4T.
MAX_CLASSES_PER_YEAR = 20


def set_school_levels(*, enabled_levels, residency_mode=None) -> SchoolConfiguration:
    """Set the levels a school runs. A level that already has classes must stay."""
    levels = normalize_enabled_school_levels(enabled_levels)
    with transaction.atomic():
        configuration = SchoolConfiguration.objects.select_for_update().get(pk=1)
        used_levels = {
            # Older classes without a level are SHS classes.
            level or SchoolLevel.SHS.value
            for level in ClassGroup.objects.values_list(
                "school_level", flat=True
            ).distinct()
        }
        dropped = [
            str(SchoolLevel(level).label)
            for level in configuration.enabled_levels
            if level not in levels and level in used_levels
        ]
        if dropped:
            raise ValidationError(
                f"{' and '.join(dropped)} already has classes, so it cannot be removed."
            )
        configuration.enabled_levels = levels
        if residency_mode:
            configuration.residency_mode = residency_mode
        configuration.full_clean()
        configuration.save()
    return configuration


def count_basic_classes() -> dict[str, int]:
    """Count the classes of each basic year, keyed like ``P4``."""
    return {
        format_level_cohort_code(row["school_level"], row["grade_number"]): row["total"]
        for row in ClassGroup.objects.filter(
            school_level__in=BASIC_SCHOOL_LEVELS, grade_number__isnull=False
        )
        .order_by()
        .values("school_level", "grade_number")
        .annotate(total=Count("pk"))
    }


def create_basic_classes(counts: dict[str, int]) -> None:
    """Bring each basic year up to its number of classes, such as ``{"P4": 2}``.

    One class is named after its year (P4). Two or more are lettered (P4A, P4B).
    Existing classes are kept.
    """
    with transaction.atomic():
        for code, count in counts.items():
            year = ClassYear.parse(code)
            if year is None or year.cohort[0] not in BASIC_SCHOOL_LEVELS:
                raise ValidationError(f"'{code}' is not a KG, Primary or JHS year.")
            if not 0 <= count <= MAX_CLASSES_PER_YEAR:
                raise ValidationError(
                    f"{year.label} can have up to {MAX_CLASSES_PER_YEAR} classes."
                )
            level, grade = year.cohort
            existing = list(
                ClassGroup.objects.select_for_update().filter(
                    school_level=level, grade_number=grade
                )
            )
            if count < len(existing):
                raise ValidationError(
                    f"{year.label} already has {len(existing)} "
                    f"class{'' if len(existing) == 1 else 'es'}. Setup can add "
                    "classes but not remove them."
                )
            if count == len(existing):
                continue
            if count > 1:
                for class_group in existing:
                    if class_group.name == year.value:
                        class_group.name = f"{year.value}A"
                        class_group.stream = "A"
                        class_group.full_clean()
                        class_group.save()
            taken = {
                name.upper() for name in ClassGroup.objects.values_list("name", flat=True)
            }
            streams = [""] if count == 1 else [chr(65 + index) for index in range(26)]
            free = [
                stream for stream in streams if f"{year.value}{stream}" not in taken
            ]
            missing = count - len(existing)
            if len(free) < missing:
                raise ValidationError(
                    f"{year.label} class names are already used by other classes."
                )
            for stream in free[:missing]:
                class_group = ClassGroup(
                    name=f"{year.value}{stream}",
                    school_level=level,
                    grade_number=grade,
                    stream=stream,
                )
                class_group.full_clean()
                class_group.save()


def describe_school_setup() -> dict:
    """Summarise the current school's setup for the final check."""
    configuration = SchoolConfiguration.objects.get(pk=1)
    classes = {
        row["school_level"] or SchoolLevel.SHS.value: row["total"]
        for row in ClassGroup.objects.order_by()
        .values("school_level")
        .annotate(total=Count("pk"))
    }
    levels = [
        {"label": SchoolLevel(level).label, "classes": classes.get(level, 0)}
        for level in configuration.enabled_levels
    ]
    return {
        "levels": levels,
        "levels_without_classes": [
            level["label"] for level in levels if not level["classes"]
        ],
        "residency": (
            configuration.get_residency_mode_display()
            if configuration.has_secondary_levels
            else ""
        ),
        "terms": active_academic_terms(),
        "student_count": Student.objects.count(),
    }


def _required_name(value, label):
    name = str(value or "").strip()
    if not name:
        raise ValidationError(f"{label} cannot be empty.")
    return name


def _unique_match(queryset, *, label, name):
    matches = list(queryset.filter(name__iexact=name)[:2])
    if len(matches) > 1:
        raise ValidationError(
            f"More than one {label.lower()} is named '{name}'; "
            "rename the duplicates before onboarding."
        )
    return matches[0] if matches else None


def _generated_class_group_names(
    *,
    form_level=None,
    programme_code="",
    divisions=1,
    school_level=None,
    grade_number=None,
    stream="",
):
    if school_level:
        if school_level not in SCHOOL_LEVEL_GRADE_BOUNDS:
            raise ValidationError("Select a valid class-group school level.")
        try:
            grade_number = int(grade_number)
            count = int(divisions)
        except (TypeError, ValueError) as error:
            raise ValidationError("Enter a valid grade and division count.") from error
        minimum, maximum = SCHOOL_LEVEL_GRADE_BOUNDS[school_level]
        if not minimum <= grade_number <= maximum:
            raise ValidationError("Select a grade valid for the school level.")
        if not 1 <= count <= 20:
            raise ValidationError("Class-group divisions must be between 1 and 20.")
        code = str(programme_code or "").strip().upper()
        if school_level in SECONDARY_SCHOOL_LEVELS and not re.fullmatch(
            r"[A-Z0-9]{1,15}", code
        ):
            raise ValidationError(
                "Assign a programme code using 1-15 letters or numbers."
            )
        prefix = {
            SchoolLevel.KG: f"KG{grade_number}",
            SchoolLevel.PRIMARY: f"P{grade_number}",
            SchoolLevel.JHS: f"JHS{grade_number}",
            SchoolLevel.SHS: f"{grade_number}{code}",
            SchoolLevel.SHTS: f"SHTS{grade_number}{code}",
        }[school_level]
        stream = str(stream or "").strip().upper()
        if stream and not re.fullmatch(r"[A-Z0-9]{1,20}", stream):
            raise ValidationError("Use letters and digits only for a class stream.")
        names = []
        for index in range(1, count + 1):
            suffix = stream if count == 1 else f"{stream}{index}"
            separator = (
                "-"
                if suffix
                and suffix[0].isdigit()
                and school_level != SchoolLevel.SHS
                else ""
            )
            names.append(f"{prefix}{separator}{suffix}")
        if any(len(name) > 20 for name in names):
            raise ValidationError("Generated class group names cannot exceed 20 characters.")
        return names

    form_level = str(form_level or "").strip()
    code = str(programme_code or "").strip().upper()
    try:
        count = int(divisions)
    except (TypeError, ValueError) as error:
        raise ValidationError(
            "Enter a valid number of class-group divisions."
        ) from error
    if form_level not in {"1", "2", "3"}:
        raise ValidationError("Select a valid class-group form.")
    if not re.fullmatch(r"[A-Z0-9]{1,15}", code):
        raise ValidationError(
            "Assign a programme code using 1-15 letters or numbers."
        )
    if not 1 <= count <= 20:
        raise ValidationError(
            "Class-group divisions must be between 1 and 20."
        )

    base_name = f"{form_level}{code}"
    if count == 1:
        return [base_name]
    return [f"{base_name}{division}" for division in range(1, count + 1)]


def create_onboarding_structure(
    *,
    campuses=(),
    houses=(),
    dormitories=(),
    rooms=(),
    programmes=(),
    class_groups=(),
    basic_classes=None,
):
    with transaction.atomic():
        create_basic_classes(basic_classes or {})

        campus_by_code = {}
        for values in campuses:
            name = _required_name(values.get("name"), "Campus name")
            code = _required_name(values.get("code"), "Campus code").upper()
            if not re.fullmatch(r"[A-Z0-9_-]{1,20}", code):
                raise ValidationError("Campus codes may contain letters, digits, _ or -.")
            matches = list(Campus.objects.filter(code__iexact=code)[:2])
            if len(matches) > 1:
                raise ValidationError(f"More than one campus uses code '{code}'.")
            campus = matches[0] if matches else Campus(code=code)
            campus.name = name
            campus.address = str(values.get("address") or "").strip()
            campus.contact = str(values.get("contact") or "").strip()
            campus.residency_mode = str(values.get("residency_mode") or "")
            campus.is_main = bool(values.get("is_main", False))
            campus.is_active = bool(values.get("is_active", True))
            campus.full_clean()
            campus.save()
            campus_by_code[code] = campus

        house_by_name = {}
        for values in houses:
            name = _required_name(values.get("name"), "House name")
            house = _unique_match(House.objects.all(), label="House", name=name)
            if house is None:
                house = House(name=name)
            house.display_order = values.get("display_order") or 0
            house.motto = str(values.get("motto") or "").strip() or None
            campus_code = str(values.get("campus_code") or "").strip().upper()
            house.campus = campus_by_code.get(campus_code)
            if campus_code and house.campus is None:
                raise ValidationError(f"Campus '{campus_code}' was not found.")
            house.full_clean()
            house.save()
            house_by_name[name.casefold()] = house

        programme_by_name = {}
        for values in programmes:
            name = _required_name(values.get("name"), "Programme name")
            programme = _unique_match(
                Programme.objects.all(),
                label="Programme",
                name=name,
            )
            if programme is None:
                programme = Programme(name=name)
            programme.code = str(values.get("code") or "").strip() or None
            programme.full_clean()
            programme.save()
            programme_by_name[name.casefold()] = programme

        dormitory_by_parent = {}
        for values in dormitories:
            house_name = _required_name(values.get("house_name"), "House")
            house = house_by_name.get(house_name.casefold())
            if house is None:
                house = _unique_match(
                    House.objects.all(),
                    label="House",
                    name=house_name,
                )
            if house is None:
                raise ValidationError(
                    f"House '{house_name}' must exist before its dormitory."
                )
            name = _required_name(values.get("name"), "Dormitory name")
            gender = values.get("gender")
            if gender not in Dormitory.GenderBlock.values:
                raise ValidationError("Select a valid dormitory gender.")
            dormitory = Dormitory.objects.filter(
                house=house,
                gender=gender,
                name__iexact=name,
            ).first()
            if dormitory is None:
                dormitory = Dormitory(house=house, gender=gender, name=name)
            dormitory.capacity = values.get("capacity") or 100
            dormitory.save()
            dormitory_by_parent[
                (house.name.casefold(), gender, name.casefold())
            ] = dormitory

        for values in rooms:
            house_name = _required_name(values.get("house_name"), "House")
            dormitory_name = _required_name(
                values.get("dormitory_name"),
                "Dormitory name",
            )
            gender = values.get("dormitory_gender")
            dormitory = dormitory_by_parent.get(
                (house_name.casefold(), gender, dormitory_name.casefold())
            )
            if dormitory is None:
                house = house_by_name.get(house_name.casefold())
                if house is None:
                    house = _unique_match(
                        House.objects.all(),
                        label="House",
                        name=house_name,
                    )
                if house is None:
                    raise ValidationError(
                        f"House '{house_name}' must exist before its room."
                    )
                dormitory = Dormitory.objects.filter(
                    house=house,
                    gender=gender,
                    name__iexact=dormitory_name,
                ).first()
            if dormitory is None:
                raise ValidationError(
                    f"Dormitory '{dormitory_name}' was not found in "
                    f"house '{house_name}'."
                )
            name = _required_name(values.get("name"), "Room name")
            room = DormitoryRoom.objects.filter(
                dormitory=dormitory,
                name__iexact=name,
            ).first()
            if room is None:
                room = DormitoryRoom(dormitory=dormitory, name=name)
            room.capacity = values.get("capacity")
            room.full_clean()
            room.save()

        for values in class_groups:
            school_level = str(values.get("school_level") or "").strip().upper()
            programme_name = str(values.get("programme_name") or "").strip()
            programme = None
            if programme_name:
                programme = programme_by_name.get(programme_name.casefold())
                if programme is None:
                    programme = _unique_match(
                        Programme.objects.all(),
                        label="Programme",
                        name=programme_name,
                    )
                if programme is None:
                    raise ValidationError(
                        f"Programme '{programme_name}' must exist before its class groups."
                    )
            if not school_level:
                form_level = str(values.get("form_level") or "").strip()
                if form_level not in {"1", "2", "3"}:
                    raise ValidationError("Select a valid class-group form.")
                if programme is None:
                    raise ValidationError("Choose a programme for SHS class groups.")
                grade_number = int(form_level)
                school_level = SchoolLevel.SHS
            else:
                grade_number = values.get("grade_number") or values.get("form_level")
            names = _generated_class_group_names(
                form_level=values.get("form_level"),
                programme_code=programme.code if programme else "",
                divisions=values.get("divisions", 1),
                school_level=school_level,
                grade_number=grade_number,
                stream=values.get("stream", ""),
            )
            campus_code = str(values.get("campus_code") or "").strip().upper()
            campus = campus_by_code.get(campus_code)
            if campus_code and campus is None:
                raise ValidationError(f"Campus '{campus_code}' was not found.")
            for name in names:
                class_group = _unique_match(
                    ClassGroup.objects.all(),
                    label="Class group",
                    name=name,
                )
                if (
                    class_group is not None
                    and class_group.programme_id
                    and class_group.programme_id != programme.pk
                ):
                    raise ValidationError(
                        f"Class group '{name}' already belongs to another programme."
                    )
                if class_group is None:
                    class_group = ClassGroup(name=name)
                class_group.programme = programme
                class_group.school_level = school_level
                class_group.grade_number = grade_number
                class_group.stream = str(values.get("stream") or "").strip().upper()
                class_group.campus = campus
                class_group.full_clean()
                class_group.save()


def create_academic_year(
    *,
    start_date: date,
    end_date: date,
    is_current: bool = False,
) -> AcademicYear:
    if end_date <= start_date:
        raise ValidationError("End date must be after start date.")
    return AcademicYear.objects.create(
        start_date=start_date,
        end_date=end_date,
        is_current=is_current,
    )


def create_academic_term(
    *,
    academic_year: AcademicYear,
    term: str,
    level: str,
    start_date: date,
    end_date: date,
    is_current: bool = False,
) -> AcademicTerm:
    if end_date <= start_date:
        raise ValidationError("End date must be after start date.")
    if AcademicTerm.objects.filter(
        academic_year=academic_year,
        term=term,
        level=level,
    ).exists():
        raise ValidationError(
            f"{academic_year.name} already has that term for level {level}."
        )
    return AcademicTerm.objects.create(
        academic_year=academic_year,
        term=term,
        level=level,
        start_date=start_date,
        end_date=end_date,
        is_current=is_current,
    )


def save_onboarding_calendar(
    *,
    start_date: date,
    end_date: date,
    term: str,
    term_start: date,
    term_end: date,
    secondary_term: str = "",
    secondary_term_start: date | None = None,
    secondary_term_end: date | None = None,
) -> tuple[AcademicYear, list[AcademicTerm]]:
    """Save the current school year and its active term.

    A school with basic and SHS levels sends a second term. The first then covers
    KG, Primary and JHS, and the second covers SHS and SHTS. Saving again replaces
    the active terms, so a mistake can be corrected.
    """
    if end_date <= start_date:
        raise ValidationError("End date must be after start date.")
    calendars = [(term, term_start, term_end, [AcademicTerm.LevelChoice.ALL.value])]
    if secondary_term:
        levels = SchoolConfiguration.objects.get(pk=1).enabled_levels
        calendars = [
            (
                term,
                term_start,
                term_end,
                [level for level in levels if level in BASIC_SCHOOL_LEVELS],
            ),
            (
                secondary_term,
                secondary_term_start,
                secondary_term_end,
                [level for level in levels if level in SECONDARY_SCHOOL_LEVELS],
            ),
        ]
    for _term, starts, ends, _levels in calendars:
        if ends <= starts:
            raise ValidationError("Term end date must be after start date.")
        if starts < start_date or ends > end_date:
            raise ValidationError("Term dates must fall inside the academic year.")

    with transaction.atomic():
        # A year is named after its two calendar years, so a corrected date must
        # find the same row rather than add a second year with the same name.
        academic_year = (
            AcademicYear.objects.filter(
                start_date__year=start_date.year, end_date__year=end_date.year
            ).first()
            or AcademicYear()
        )
        academic_year.start_date = start_date
        academic_year.end_date = end_date
        academic_year.is_current = True
        academic_year.save()

        saved = []
        for term_choice, starts, ends, term_levels in calendars:
            for level in term_levels:
                academic_term = AcademicTerm.objects.filter(
                    academic_year=academic_year, term=term_choice, level=level
                ).first() or AcademicTerm(
                    academic_year=academic_year, term=term_choice, level=level
                )
                academic_term.start_date = starts
                academic_term.end_date = ends
                academic_term.is_current = True
                academic_term.save()
                saved.append(academic_term)
        AcademicTerm.objects.filter(is_current=True).exclude(
            pk__in=[academic_term.pk for academic_term in saved]
        ).update(is_current=False)
    return academic_year, saved


def preview_tenant_roster(
    uploaded_file,
    *,
    progress_callback=None,
) :
    return validate_student_roster(
        uploaded_file,
        progress_callback=progress_callback,
    )


def summarize_tenant_roster(validation):
    return summarize_roster_validation(validation)


def commit_tenant_roster(validation, *, progress_callback=None):
    return commit_student_roster(
        validation,
        progress_callback=progress_callback,
    )
