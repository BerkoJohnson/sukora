import re
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    Dormitory,
    DormitoryRoom,
    House,
    Programme,
)
from core.services.student_import import (
    commit_student_roster,
    summarize_roster_validation,
    validate_student_roster,
)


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


def _generated_class_group_names(*, form_level, programme_code, divisions):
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
    houses=(),
    dormitories=(),
    rooms=(),
    programmes=(),
    class_groups=(),
):
    with transaction.atomic():
        house_by_name = {}
        for values in houses:
            name = _required_name(values.get("name"), "House name")
            house = _unique_match(House.objects.all(), label="House", name=name)
            if house is None:
                house = House(name=name)
            house.display_order = values.get("display_order") or 0
            house.motto = str(values.get("motto") or "").strip() or None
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
            form_level = str(values.get("form_level") or "").strip()
            if form_level not in {"1", "2", "3"}:
                raise ValidationError("Select a valid class-group form.")
            programme_name = _required_name(
                values.get("programme_name"),
                "Programme",
            )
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
            names = _generated_class_group_names(
                form_level=form_level,
                programme_code=programme.code,
                divisions=values.get("divisions", 1),
            )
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
) -> tuple[AcademicYear, AcademicTerm]:
    if end_date <= start_date:
        raise ValidationError("End date must be after start date.")
    if term_end <= term_start:
        raise ValidationError("Term end date must be after start date.")

    academic_year = AcademicYear.objects.filter(
        start_date=start_date,
        end_date=end_date,
    ).first()
    if academic_year is None:
        academic_year = AcademicYear(start_date=start_date, end_date=end_date)
    academic_year.is_current = True
    academic_year.save()

    academic_term = AcademicTerm.objects.filter(
        academic_year=academic_year,
        term=term,
        level="ALL",
    ).first()
    if academic_term is None:
        academic_term = AcademicTerm(
            academic_year=academic_year,
            term=term,
            level="ALL",
        )
    academic_term.start_date = term_start
    academic_term.end_date = term_end
    academic_term.is_current = True
    academic_term.save()
    return academic_year, academic_term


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
