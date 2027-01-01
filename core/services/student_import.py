import csv
import io
import random
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zipfile import BadZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils.exceptions import InvalidFileException

from core.models import (
    AcademicTerm,
    AcademicYear,
    ClassGroup,
    Dormitory,
    DormitoryCapacityException,
    DormitoryRoom,
    Guardian,
    House,
    Programme,
    SchoolConfiguration,
    BASIC_SCHOOL_LEVELS,
    SECONDARY_SCHOOL_LEVELS,
    Student,
)
from core.services.roster import normalize_roster_house_name
from core.services.sms import normalize_phone_number

MAX_ROSTER_ROWS = 2000
REQUIRED_COLUMNS = {
    "admission_no",
    "index_number",
    "full_name",
    "gender",
}
COLUMN_ALIASES = {
    "admissionno": "admission_no",
    "admissionnumber": "admission_no",
    "indexno": "index_number",
    "indexnumber": "index_number",
    "fullname": "full_name",
    "studentname": "full_name",
    "name": "full_name",
    "gender": "gender",
    "dateofbirth": "date_of_birth",
    "dob": "date_of_birth",
    "programme": "programme",
    "program": "programme",
    "course": "programme",
    "courseofstudy": "programme",
    "class": "class_group",
    "classgroup": "class_group",
    "form": "class_group",
    "track": "class_group",
    "trackname": "class_group",
    "residency": "residency",
    "residencystatus": "residency",
    "boardingstatus": "residency",
    "boardingstatuscssps": "residency",
    "placementstatus": "residency",
    "boarderday": "residency",
    "house": "house",
    "boardinghouse": "house",
    "dormitory": "dormitory",
    "dorm": "dormitory",
    "block": "dormitory",
    "room": "room",
    "roomname": "room",
    "status": "status",
    "enrollmentstatus": "status",
    "beceindexno": "index_number",
    "beceindexnumber": "index_number",
    "beceindex": "index_number",
    "jhsindexno": "index_number",
    "jhsindexnumber": "index_number",
    "candidatename": "full_name",
    "candidatesname": "full_name",
    "student": "full_name",
    "sex": "gender",
    "guardianname": "guardian_name",
    "parentname": "guardian_name",
    "guardianphone": "guardian_phone",
    "guardiancontact": "guardian_phone",
    "parentphone": "guardian_phone",
    "parentcontact": "guardian_phone",
    "guardianaltphone": "guardian_alt_phone",
    "parentaltcontact": "guardian_alt_phone",
    "secondaryguardianname": "secondary_guardian_name",
    "secondguardianname": "secondary_guardian_name",
    "secondparentname": "secondary_guardian_name",
    "guardian2name": "secondary_guardian_name",
    "secondaryguardianphone": "secondary_guardian_phone",
    "secondaryguardiancontact": "secondary_guardian_phone",
    "secondguardianphone": "secondary_guardian_phone",
    "secondparentphone": "secondary_guardian_phone",
    "secondparentcontact": "secondary_guardian_phone",
    "guardian2phone": "secondary_guardian_phone",
}


@dataclass
class StagedStudent:
    student: Student
    guardian_name: str
    guardian_phone: str
    guardian_alt_phone: str
    secondary_guardian_name: str
    secondary_guardian_phone: str
    location: str


@dataclass
class RosterValidation:
    row_count: int = 0
    headers: list[dict] = field(default_factory=list)
    sample_rows: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    staged: list[StagedStudent] = field(default_factory=list, repr=False)
    guardians_by_phone: dict = field(default_factory=dict, repr=False)

    @property
    def is_valid(self):
        return not self.errors and bool(self.staged)


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _cell_text(value):
    """Return a cell as text, writing a real Excel date the way we read one."""
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    return _text(value)


def _normalized_header(value):
    return re.sub(r"[^a-z0-9]", "", _text(value).lower())


def _row_values(headers, values, sheet_name, row_number, errors):
    values = list(values)
    if not any(_text(value) for value in values):
        return None
    if len(values) > len(headers) and any(
        _text(value) for value in values[len(headers) :]
    ):
        errors.append(
            f"{sheet_name}, row {row_number}: data exists beyond the last header."
        )
    mapped = {}
    for index, raw_header in enumerate(headers):
        canonical = COLUMN_ALIASES.get(_normalized_header(raw_header))
        if not canonical:
            continue
        if canonical in mapped:
            errors.append(
                f"{sheet_name}, row {row_number}: column '{raw_header}' duplicates "
                f"the {canonical.replace('_', ' ')} column."
            )
            continue
        mapped[canonical] = _cell_text(values[index] if index < len(values) else "")
    return mapped


def _read_csv(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("CSV files must use UTF-8 encoding.") from error
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        headers = next(reader)
        return [("CSV", headers, 1, None)] + [
            ("CSV", headers, row_number, row)
            for row_number, row in enumerate(reader, 2)
        ]
    except StopIteration:
        raise ValueError("The uploaded CSV file is empty.") from None
    except csv.Error as error:
        raise ValueError(
            "This CSV file could not be read. Open it in Excel, save it again and "
            "upload the new copy."
        ) from error


def _read_xlsx(data):
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (InvalidFileException, BadZipFile, OSError, ValueError) as error:
        raise ValueError(
            "The uploaded file is not a readable Excel .xlsx workbook."
        ) from error

    rows = []
    try:
        for sheet in workbook.worksheets:
            iterator = sheet.iter_rows(values_only=True)
            headers = next(iterator, None)
            if not headers or not any(_text(value) for value in headers):
                continue
            rows.append((sheet.title, headers, 1, None))
            for row_number, row in enumerate(iterator, 2):
                rows.append((sheet.title, headers, row_number, row))
                if len(rows) > MAX_ROSTER_ROWS + len(workbook.worksheets):
                    raise ValueError(
                        f"Roster files cannot contain more than {MAX_ROSTER_ROWS} student rows."
                    )
    finally:
        workbook.close()
    if not rows:
        raise ValueError("The Excel workbook has no student rows.")
    return rows


def template_workbook(columns):
    """Return a blank student list whose format protects what people type."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Students"
    sheet.append(columns)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        column = sheet.column_dimensions[cell.column_letter]
        column.width = 22
        if cell.value == "Date of Birth":
            column.number_format = "dd/mm/yyyy"
        elif cell.value.endswith("Contact") or cell.value in {
            "Admission No.",
            "Index Number",
        }:
            # Text, so Excel keeps the 0 at the start of a number.
            column.number_format = "@"
    data = io.BytesIO()
    workbook.save(data)
    return data.getvalue()


def _reference_index(objects, attribute):
    index = {}
    for obj in objects:
        key = _text(getattr(obj, attribute)).casefold()
        index.setdefault(key, []).append(obj)
    return index


def _reference(value, index, field, location, errors):
    if not value:
        return None
    matches = index.get(value.casefold(), [])
    if len(matches) == 1:
        return matches[0]
    if not matches:
        errors.append(f"{location}: unknown {field} '{value}'.")
    else:
        errors.append(f"{location}: {field} '{value}' is ambiguous.")
    return None


def _parse_date(value, location, errors):
    if value in (None, ""):
        return None
    born = None
    if isinstance(value, datetime):
        born = value.date()
    elif isinstance(value, date):
        born = value
    else:
        for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                born = datetime.strptime(_text(value), date_format).date()
                break
            except ValueError:
                continue
    if born is None:
        errors.append(f"{location}: date of birth must be YYYY-MM-DD or DD/MM/YYYY.")
    elif born > timezone.localdate():
        errors.append(f"{location}: date of birth cannot be in the future.")
        return None
    return born


def _choice_value(value, choices, field, location, errors, default=""):
    if not value:
        return default
    normalized = value.casefold().strip()
    # Normalize common abbreviations from GES / CSSPS placement lists
    if field == "gender":
        if normalized in {"m", "male", "boy"}:
            return Student.Gender.MALE
        if normalized in {"f", "female", "girl"}:
            return Student.Gender.FEMALE
    elif field == "residency":
        if normalized in {"b", "boarder", "boarding", "boarding student"}:
            return Student.ResidencyStatus.BOARDING
        if normalized in {"d", "day", "day student"}:
            return Student.ResidencyStatus.DAY

    for choice_value, label in choices:
        if normalized in {str(choice_value).casefold(), str(label).casefold()}:
            return choice_value
    errors.append(f"{location}: invalid {field} '{value}'.")
    return default


def _balanced_dormitory(dormitories, occupancy, limits):
    available = [
        dormitory
        for dormitory in dormitories
        if occupancy.get(dormitory.pk, 0) < limits[dormitory.pk]
    ]
    candidates = available or dormitories
    if not candidates:
        return None
    least_occupied = min(occupancy.get(dormitory.pk, 0) for dormitory in candidates)
    tied = [
        dormitory
        for dormitory in candidates
        if occupancy.get(dormitory.pk, 0) == least_occupied
    ]
    return tied[0] if len(tied) == 1 else random.choice(tied)


def validate_student_roster(
    uploaded_file, progress_callback=None, auto_admission_from_index=False
):
    """Validate a complete CSV/XLSX roster without creating records."""
    from tenancy.entitlements import feature_enabled

    if not feature_enabled("roster_import"):
        return RosterValidation(
            errors=["This tenant's subscription does not include roster import."]
        )
    school_configuration = SchoolConfiguration.get_solo()

    extension = Path(uploaded_file.name).suffix.lower()
    if extension not in {".csv", ".xlsx"}:
        return RosterValidation(errors=["Upload a CSV or Excel .xlsx file."])
    if uploaded_file.size > 10 * 1024 * 1024:
        return RosterValidation(errors=["Roster files must be 10 MB or smaller."])

    if progress_callback:
        progress_callback("Reading roster", 0, 1)
    data = uploaded_file.read()
    try:
        raw_rows = _read_csv(data) if extension == ".csv" else _read_xlsx(data)
    except ValueError as error:
        return RosterValidation(errors=[str(error)])
    if progress_callback:
        progress_callback("Reading roster", 1, 1)

    errors = []
    parsed_rows = []
    headers_by_sheet = {}
    sample_rows = []
    data_row_count = 0
    checked_sheets = set()
    for sheet_name, headers, row_number, row in raw_rows:
        if sheet_name not in checked_sheets:
            checked_sheets.add(sheet_name)
            mapped_headers = [
                {
                    "source": _text(header),
                    "field": COLUMN_ALIASES.get(_normalized_header(header)),
                }
                for header in headers
            ]
            headers_by_sheet[sheet_name] = mapped_headers
            available = {
                COLUMN_ALIASES.get(_normalized_header(header)) for header in headers
            }
            required_cols = (
                REQUIRED_COLUMNS - {"admission_no"}
                if auto_admission_from_index
                else REQUIRED_COLUMNS
            )
            if school_configuration.has_basic_levels and not auto_admission_from_index:
                required_cols = required_cols - {"index_number"}
            if set(school_configuration.enabled_levels or ()) & SECONDARY_SCHOOL_LEVELS:
                required_cols = required_cols | {"programme"}
            missing = required_cols - available
            if missing:
                errors.append(
                    f"{sheet_name}: missing required columns: "
                    f"{', '.join(sorted(name.replace('_', ' ') for name in missing))}."
                )
                continue
        if row is None:
            continue
        mapped = _row_values(headers, row, sheet_name, row_number, errors)
        if mapped is not None:
            data_row_count += 1
            parsed_rows.append((sheet_name, row_number, mapped))
            if len(sample_rows) < 10:
                sample_rows.append(
                    {"sheet": sheet_name, "row": row_number, "values": mapped}
                )
    if data_row_count > MAX_ROSTER_ROWS:
        errors.append(
            f"Roster files cannot contain more than {MAX_ROSTER_ROWS} student rows."
        )
    if not parsed_rows and not errors:
        errors.append("The roster file contains no student rows.")
    if errors:
        return RosterValidation(
            row_count=data_row_count,
            headers=[
                {"sheet": sheet, "columns": columns}
                for sheet, columns in headers_by_sheet.items()
            ],
            sample_rows=sample_rows,
            errors=errors,
        )

    if progress_callback:
        progress_callback("Validating rows", 0, len(parsed_rows))
    programmes = list(Programme.objects.all())
    programme_index = _reference_index(programmes, "name")
    for programme in programmes:
        if programme.code:
            code_matches = programme_index.setdefault(programme.code.casefold(), [])
            if all(match.pk != programme.pk for match in code_matches):
                code_matches.append(programme)
    class_index = _reference_index(
        ClassGroup.objects.select_related("programme", "campus"), "name"
    )
    house_index = _reference_index(House.objects.all(), "name")
    dormitories = list(Dormitory.objects.select_related("house").all())
    dormitory_occupancy = {
        dormitory_id: occupied
        for dormitory_id, occupied in Student.objects.filter(
            residency=Student.ResidencyStatus.BOARDING
        )
        .exclude(status=Student.EnrollmentStatus.COMPLETED)
        .values("dormitory_id")
        .annotate(occupied=Count("pk"))
        .values_list("dormitory_id", "occupied")
    }
    now = timezone.now()
    exception_capacity = dict(
        DormitoryCapacityException.objects.filter(
            dormitory_id__in=[dormitory.pk for dormitory in dormitories],
            cancelled_at__isnull=True,
            starts_at__lte=now,
            ends_at__gte=now,
        )
        .values("dormitory_id")
        .annotate(additional_capacity=Sum("additional_capacity"))
        .values_list("dormitory_id", "additional_capacity")
    )
    dormitory_limits = {
        dormitory.pk: dormitory.capacity
        + (exception_capacity.get(dormitory.pk) or 0)
        for dormitory in dormitories
    }
    rooms = list(
        DormitoryRoom.objects.select_related("dormitory").annotate(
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
    )
    dormitory_index = {}
    for dormitory in dormitories:
        dormitory_index.setdefault(
            (dormitory.house_id, dormitory.name.casefold()), []
        ).append(dormitory)
    boarding_dormitories = {}
    for dormitory in dormitories:
        boarding_dormitories.setdefault(
            (dormitory.house_id, dormitory.gender), []
        ).append(dormitory)
    rooms_by_dormitory = {}
    room_index = {}
    room_occupancy = {}
    for room in rooms:
        rooms_by_dormitory.setdefault(room.dormitory_id, []).append(room)
        room_index.setdefault((room.dormitory_id, room.name.casefold()), []).append(
            room
        )
        room_occupancy[room.pk] = room.occupied

    existing_admission_numbers = {
        value.casefold()
        for value in Student.all_objects.values_list("admission_no", flat=True)
        if value
    }
    existing_index_numbers = {
        value.casefold()
        for value in Student.all_objects.values_list("index_number", flat=True)
        if value
    }
    seen_admission_numbers = set()
    seen_index_numbers = set()
    roster_guardian_phones = {
        normalize_phone_number(row.get(field, "").strip())
        or row.get(field, "").strip()
        for _, _, row in parsed_rows
        for field in ("guardian_phone", "secondary_guardian_phone")
        if row.get(field, "").strip()
    }
    guardians_by_phone = {}
    for guardian in Guardian.objects.filter(
        phone_number__in=roster_guardian_phones
    ).only("id", "full_name", "phone_number", "alt_phone_number"):
        normalized_phone = (
            normalize_phone_number(guardian.phone_number)
            or guardian.phone_number
        )
        guardians_by_phone.setdefault(normalized_phone, []).append(guardian)

    staged = []
    staged_guardian_names = {}
    for row_index, (sheet_name, row_number, row) in enumerate(parsed_rows, 1):
        if progress_callback and (
            row_index == 1 or row_index % 25 == 0 or row_index == len(parsed_rows)
        ):
            progress_callback("Validating rows", row_index, len(parsed_rows))
        location = f"{sheet_name}, row {row_number}"
        row_error_count = len(errors)
        admission_no = row.get("admission_no", "").strip()
        index_number = row.get("index_number", "").strip()
        if not admission_no and auto_admission_from_index and index_number:
            admission_no = index_number
            row["admission_no"] = admission_no
        for value, seen, existing, label in (
            (
                admission_no,
                seen_admission_numbers,
                existing_admission_numbers,
                "admission number",
            ),
            (
                index_number,
                seen_index_numbers,
                existing_index_numbers,
                "index number",
            ),
        ):
            normalized_value = value.casefold()
            if value and (normalized_value in seen or normalized_value in existing):
                errors.append(f"{location}: duplicate {label} '{value}'.")
            seen.add(normalized_value)

        gender = _choice_value(
            row.get("gender", ""),
            Student.Gender.choices,
            "gender",
            location,
            errors,
        )
        residency = _choice_value(
            row.get("residency", ""),
            Student.ResidencyStatus.choices,
            "residency",
            location,
            errors,
            (
                Student.ResidencyStatus.DAY
                if school_configuration.is_day_only
                else Student.ResidencyStatus.BOARDING
            ),
        )
        status = _choice_value(
            row.get("status", ""),
            Student.EnrollmentStatus.choices,
            "enrollment status",
            location,
            errors,
            Student.EnrollmentStatus.ENROLLED,
        )
        programme_value = row.get("programme", "").strip()
        programme = _reference(
            programme_value, programme_index, "programme", location, errors
        )
        class_value = row.get("class_group", "").strip()
        if class_value.casefold() == "unallocated":
            class_value = ""
        class_group = (
            _reference(class_value, class_index, "class", location, errors)
            if class_value
            else None
        )
        if (
            not row.get("residency", "").strip()
            and class_group
            and class_group.campus_id
            and class_group.campus.residency_mode == "day"
        ):
            residency = Student.ResidencyStatus.DAY
        if not programme and class_group and class_group.programme_id:
            programme = class_group.programme
        school_level = (
            class_group.school_level
            if class_group and class_group.school_level
            else "SHS"
            if class_group and class_group.form_level
            else None
        )
        if (
            school_level in SECONDARY_SCHOOL_LEVELS
            and not programme
        ):
            errors.append(
                f"{location}: a programme is required for SHS and SHTS students."
            )
        is_basic = (
            school_level in BASIC_SCHOOL_LEVELS
            or not school_configuration.has_secondary_levels
        )
        if is_basic and not row.get("residency", "").strip():
            residency = Student.ResidencyStatus.DAY
        if is_basic and programme:
            errors.append(
                f"{location}: basic school students cannot be assigned a programme."
            )
        if (
            is_basic
            and status not in Student.INACTIVE_STATUSES
            and (
                residency == Student.ResidencyStatus.BOARDING
                or row.get("house", "").strip()
            )
        ):
            errors.append(
                f"{location}: basic school students cannot be boarders or have a house."
            )
        residency_mode = (
            class_group.campus.residency_mode
            if class_group and class_group.campus_id and class_group.campus.residency_mode
            else school_configuration.residency_mode
        )
        if (
            status not in Student.INACTIVE_STATUSES
            and residency_mode == "day"
            and residency != Student.ResidencyStatus.DAY
        ):
            errors.append(f"{location}: this school or campus only supports day students.")
        if (
            status not in Student.INACTIVE_STATUSES
            and residency_mode == "boarding"
            and residency != Student.ResidencyStatus.BOARDING
            and not is_basic
        ):
            errors.append(
                f"{location}: this school or campus only supports boarding students."
            )
        house_value = row.get("house", "").strip()
        house = (
            _reference(
                normalize_roster_house_name(house_value),
                house_index,
                "house",
                location,
                errors,
            )
            if house_value
            else None
        )
        dormitory_value = row.get("dormitory", "").strip()
        dormitory = None
        if dormitory_value:
            possible_dormitories = (
                dormitory_index.get((house.pk, dormitory_value.casefold()), [])
                if house
                else []
            )
            if len(possible_dormitories) == 1:
                dormitory = possible_dormitories[0]
            elif not house:
                errors.append(
                    f"{location}: select a house before specifying a dormitory."
                )
            elif not possible_dormitories:
                errors.append(
                    f"{location}: unknown dormitory '{dormitory_value}' in {house.name}."
                )
            else:
                errors.append(
                    f"{location}: dormitory '{dormitory_value}' is ambiguous in {house.name}."
                )
        elif residency == Student.ResidencyStatus.BOARDING and house:
            gender_block = None
            if gender == Student.Gender.MALE:
                gender_block = Dormitory.GenderBlock.MALE
            elif gender == Student.Gender.FEMALE:
                gender_block = Dormitory.GenderBlock.FEMALE
            possible_dormitories = (
                boarding_dormitories.get((house.pk, gender_block), [])
                if gender_block
                else []
            )
            if possible_dormitories:
                dormitory = _balanced_dormitory(
                    possible_dormitories,
                    dormitory_occupancy,
                    dormitory_limits,
                )
                if dormitory is not None:
                    row["dormitory"] = dormitory.name
            else:
                errors.append(
                    f"{location}: no {gender or 'gender-compatible'} dormitory "
                    f"is configured in {house.name}."
                )
            if possible_dormitories and dormitory is None:
                errors.append(
                    f"{location}: no gender-compatible dormitory is available."
                )

        room_value = row.get("room", "").strip()
        room = None
        if room_value:
            possible_rooms = (
                room_index.get((dormitory.pk, room_value.casefold()), [])
                if dormitory
                else []
            )
            if len(possible_rooms) == 1:
                room = possible_rooms[0]
            elif not dormitory:
                errors.append(
                    f"{location}: select a dormitory before specifying a room."
                )
            elif not possible_rooms:
                errors.append(
                    f"{location}: unknown room '{room_value}' in {dormitory.name}."
                )
            else:
                errors.append(
                    f"{location}: room '{room_value}' is ambiguous in {dormitory.name}."
                )
        elif dormitory:
            possible_rooms = rooms_by_dormitory.get(dormitory.pk, [])
            if len(possible_rooms) == 1:
                room = possible_rooms[0]

        if (
            room
            and residency == Student.ResidencyStatus.BOARDING
            and status not in Student.INACTIVE_STATUSES
        ):
            occupied = room_occupancy.get(room.pk, 0)
            if occupied >= room.capacity:
                errors.append(
                    f"{location}: room '{room.name}' is at its capacity of "
                    f"{room.capacity}."
                )
        if (
            dormitory
            and residency == Student.ResidencyStatus.BOARDING
            and status not in Student.INACTIVE_STATUSES
        ):
            occupied = dormitory_occupancy.get(dormitory.pk, 0)
            limit = dormitory_limits[dormitory.pk]
            if occupied >= limit:
                errors.append(
                    f"{location}: dormitory '{dormitory.name}' is at its capacity "
                    f"of {limit}."
                )

        dob = _parse_date(row.get("date_of_birth"), location, errors)
        guardian_name = row.get("guardian_name", "").strip()
        guardian_phone = (
            normalize_phone_number(row.get("guardian_phone", "").strip())
            or row.get("guardian_phone", "").strip()
        )
        guardian_alt_phone = (
            normalize_phone_number(row.get("guardian_alt_phone", "").strip())
            or row.get("guardian_alt_phone", "").strip()
        )
        secondary_guardian_name = row.get("secondary_guardian_name", "").strip()
        secondary_guardian_phone = (
            normalize_phone_number(row.get("secondary_guardian_phone", "").strip())
            or row.get("secondary_guardian_phone", "").strip()
        )
        if secondary_guardian_phone and not guardian_phone:
            errors.append(
                f"{location}: provide the primary guardian before adding a second parent."
            )
        if guardian_alt_phone and not guardian_phone:
            errors.append(
                f"{location}: provide the guardian primary phone before an alternative phone."
            )
        guardian = None
        secondary_guardian = None
        for label, name, phone, alt_phone in (
            ("guardian", guardian_name, guardian_phone, guardian_alt_phone),
            (
                "second parent/guardian",
                secondary_guardian_name,
                secondary_guardian_phone,
                "",
            ),
        ):
            if bool(name) != bool(phone):
                errors.append(
                    f"{location}: {label} name and phone must be provided together."
                )
            for number in (phone, alt_phone):
                if number.startswith("+233") and len(number) != 13:
                    errors.append(
                        f"{location}: {label} phone '{number}' is not a complete "
                        "Ghana number."
                    )
            if not phone:
                continue
            try:
                candidate = Guardian(
                    full_name=name,
                    phone_number=phone,
                    alt_phone_number=alt_phone or None,
                )
                candidate.clean_fields()
            except ValidationError as error:
                errors.extend(
                    f"{location}: {label} {field}: {message}"
                    for field, messages in error.message_dict.items()
                    for message in messages
                )
            matching_guardians = [
                item
                for item in guardians_by_phone.get(phone, [])
                if item.full_name.casefold() == name.casefold()
            ]
            if matching_guardians:
                resolved_guardian = matching_guardians[0]
            elif guardians_by_phone.get(phone):
                errors.append(
                    f"{location}: {label} phone is already linked to another name."
                )
                resolved_guardian = None
            else:
                staged_guardian_name = staged_guardian_names.get(phone)
                if (
                    staged_guardian_name
                    and staged_guardian_name.casefold() != name.casefold()
                ):
                    errors.append(
                        f"{location}: {label} phone is used with different names in the file."
                    )
                else:
                    staged_guardian_names[phone] = name
                resolved_guardian = None

            if label == "guardian":
                guardian = resolved_guardian
            else:
                secondary_guardian = resolved_guardian

        student = Student(
            admission_no=admission_no,
            index_number=index_number,
            full_name=row.get("full_name", "").strip(),
            gender=gender,
            date_of_birth=dob,
            programme=programme,
            house=house,
            dormitory=dormitory,
            room=room,
            class_group=class_group,
            campus=(
                class_group.campus
                if class_group and class_group.campus_id
                else house.campus
                if house and house.campus_id
                else None
            ),
            guardian=guardian,
            secondary_guardian=secondary_guardian,
            residency=residency,
            status=status,
        )
        try:
            # Uniqueness and placement checks are performed in batches above.
            # Model.full_clean() would repeat database lookups for unique
            # identifiers and capacity checks for every row, making large
            # uploads exceed the web worker timeout.
            student.clean_fields(
                exclude=(
                    "programme",
                    "house",
                    "dormitory",
                    "room",
                    "class_group",
                    "guardian",
                )
            )
        except ValidationError as error:
            errors.extend(
                f"{location}: {field}: {message}"
                for field, messages in error.message_dict.items()
                for message in messages
            )
        if status == Student.EnrollmentStatus.COMPLETED:
            errors.append(
                f"{location}: completed students must be processed through "
                "the audited phase-out workflow."
            )
        if residency == Student.ResidencyStatus.DAY and dormitory:
            errors.append(f"{location}: day students cannot be assigned a dormitory.")
        if residency == Student.ResidencyStatus.DAY and room:
            errors.append(f"{location}: day students cannot be assigned a room.")
        if residency == Student.ResidencyStatus.BOARDING and not house:
            errors.append(f"{location}: boarding students must be assigned a house.")
        if residency == Student.ResidencyStatus.BOARDING and not dormitory:
            errors.append(
                f"{location}: boarding students must be assigned a dormitory."
            )
        if (
            dormitory
            and gender
            and dormitory.gender
            != (
                Dormitory.GenderBlock.MALE
                if gender == Student.Gender.MALE
                else Dormitory.GenderBlock.FEMALE
            )
        ):
            errors.append(
                f"{location}: gender mismatch; {dormitory.name} is not compatible "
                "with this student's gender."
            )
        if (
            class_group
            and class_group.programme_id
            and programme
            and programme.pk != class_group.programme_id
        ):
            errors.append(
                f"{location}: class belongs to a different programme."
            )
        if (
            room
            and residency == Student.ResidencyStatus.BOARDING
            and status not in Student.INACTIVE_STATUSES
            and len(errors) == row_error_count
        ):
            room_occupancy[room.pk] += 1
        if (
            dormitory
            and residency == Student.ResidencyStatus.BOARDING
            and status not in Student.INACTIVE_STATUSES
            and len(errors) == row_error_count
        ):
            dormitory_occupancy[dormitory.pk] = (
                dormitory_occupancy.get(dormitory.pk, 0) + 1
            )
        staged.append(
            StagedStudent(
                student=student,
                guardian_name=guardian_name,
                guardian_phone=guardian_phone,
                guardian_alt_phone=guardian_alt_phone,
                secondary_guardian_name=secondary_guardian_name,
                secondary_guardian_phone=secondary_guardian_phone,
                location=location,
            )
        )

    return RosterValidation(
        row_count=data_row_count,
        headers=[
            {"sheet": sheet, "columns": columns}
            for sheet, columns in headers_by_sheet.items()
        ],
        sample_rows=sample_rows,
        errors=errors,
        staged=staged,
        guardians_by_phone=guardians_by_phone,
    )


def _validate_staged_placements(staged):
    room_ids = {item.student.room_id for item in staged if item.student.room_id}
    dormitory_ids = {
        item.student.dormitory_id
        for item in staged
        if item.student.dormitory_id
    }
    rooms = {
        room.pk: room
        for room in DormitoryRoom.objects
        .select_related("dormitory")
        .select_for_update(of=("self",))
        .filter(pk__in=room_ids)
        .order_by("pk")
    }
    dormitories = {
        dormitory.pk: dormitory
        for dormitory in Dormitory.objects
        .select_related("house")
        .select_for_update(of=("self",))
        .filter(pk__in=dormitory_ids)
        .order_by("pk")
    }
    programmes = Programme.objects.in_bulk(
        {item.student.programme_id for item in staged if item.student.programme_id}
    )
    houses = House.objects.in_bulk(
        {item.student.house_id for item in staged if item.student.house_id}
    )
    class_groups = ClassGroup.objects.select_related("programme").in_bulk(
        {
            item.student.class_group_id
            for item in staged
            if item.student.class_group_id
        }
    )

    placement_errors = []
    for item in staged:
        student = item.student
        if student.programme_id and student.programme_id not in programmes:
            placement_errors.append(
                f"{item.location}: the selected programme changed or no longer exists."
            )
            continue
        if student.programme_id:
            student.programme = programmes[student.programme_id]
        if student.house_id:
            house = houses.get(student.house_id)
            if house is None:
                placement_errors.append(
                    f"{item.location}: the selected house changed or no longer exists."
                )
                continue
            student.house = house
        if student.dormitory_id:
            dormitory = dormitories.get(student.dormitory_id)
            if dormitory is None:
                placement_errors.append(
                    f"{item.location}: the selected dormitory changed or no longer exists."
                )
                continue
            student.dormitory = dormitory
        if student.room_id:
            room = rooms.get(student.room_id)
            if room is None:
                placement_errors.append(
                    f"{item.location}: the selected room changed or no longer exists."
                )
                continue
            student.room = room
        if student.class_group_id:
            class_group = class_groups.get(student.class_group_id)
            if class_group is None:
                placement_errors.append(
                    f"{item.location}: the selected class changed or no longer exists."
                )
                continue
            student.class_group = class_group

        if student.status == Student.EnrollmentStatus.COMPLETED:
            placement_errors.append(
                f"{item.location}: completed students must be processed through "
                "the audited phase-out workflow."
            )
        if student.residency == Student.ResidencyStatus.DAY:
            if student.dormitory_id:
                placement_errors.append(
                    f"{item.location}: day students cannot be assigned a dormitory."
                )
            if student.room_id:
                placement_errors.append(
                    f"{item.location}: day students cannot be assigned a room."
                )
        if (
            student.residency == Student.ResidencyStatus.BOARDING
            and not student.house_id
        ):
            placement_errors.append(
                f"{item.location}: boarding students must be assigned a house."
            )
        if (
            student.residency == Student.ResidencyStatus.BOARDING
            and not student.dormitory_id
        ):
            placement_errors.append(
                f"{item.location}: boarding students must be assigned a dormitory."
            )
        if (
            student.house_id
            and student.dormitory_id
            and student.dormitory.house.pk != student.house_id
        ):
            placement_errors.append(
                f"{item.location}: the selected dormitory is no longer in the "
                "selected house."
            )
        expected_gender = {
            Student.Gender.MALE: Dormitory.GenderBlock.MALE,
            Student.Gender.FEMALE: Dormitory.GenderBlock.FEMALE,
        }.get(student.gender)
        if (
            student.dormitory_id
            and student.dormitory.gender != expected_gender
        ):
            placement_errors.append(
                f"{item.location}: gender mismatch; {student.dormitory.name} is "
                "not compatible with this student's gender."
            )
        if (
            student.room_id
            and student.room.dormitory.pk != student.dormitory_id
        ):
            placement_errors.append(
                f"{item.location}: the selected room is no longer in the "
                "selected dormitory."
            )
        class_programme = (
            student.class_group.programme
            if student.class_group_id
            else None
        )
        if class_programme and student.programme_id != class_programme.pk:
            placement_errors.append(
                f"{item.location}: the selected class now belongs to a different "
                "programme."
            )

    if placement_errors:
        return placement_errors

    now = timezone.now()
    capacity_exceptions = (
        DormitoryCapacityException.objects.select_for_update()
        .filter(
            dormitory_id__in=dormitory_ids,
            cancelled_at__isnull=True,
            starts_at__lte=now,
            ends_at__gte=now,
        )
        .values_list("dormitory_id", "additional_capacity")
        .order_by("pk")
    )
    extra_capacity = {}
    for dormitory_id, additional_capacity in capacity_exceptions:
        extra_capacity[dormitory_id] = (
            extra_capacity.get(dormitory_id, 0) + additional_capacity
        )
    dormitory_limits = {
        dormitory_id: dormitories[dormitory_id].capacity
        + extra_capacity.get(dormitory_id, 0)
        for dormitory_id in dormitory_ids
    }
    room_occupancy = dict(
        Student.objects.filter(room_id__in=room_ids)
        .exclude(status=Student.EnrollmentStatus.COMPLETED)
        .filter(residency=Student.ResidencyStatus.BOARDING)
        .values("room_id")
        .annotate(occupied=Count("pk"))
        .values_list("room_id", "occupied")
    )
    dormitory_occupancy = dict(
        Student.objects.filter(dormitory_id__in=dormitory_ids)
        .exclude(status=Student.EnrollmentStatus.COMPLETED)
        .filter(residency=Student.ResidencyStatus.BOARDING)
        .values("dormitory_id")
        .annotate(occupied=Count("pk"))
        .values_list("dormitory_id", "occupied")
    )
    capacity_errors = []
    for item in staged:
        student = item.student
        if (
            student.residency != Student.ResidencyStatus.BOARDING
            or student.status in Student.INACTIVE_STATUSES
        ):
            continue
        if student.room_id:
            room = rooms[student.room_id]
            room_occupancy[room.pk] = room_occupancy.get(room.pk, 0) + 1
            if room_occupancy[room.pk] > room.capacity:
                capacity_errors.append(
                    f"{item.location}: room '{room.name}' is at its capacity of "
                    f"{room.capacity}."
                )
        if student.dormitory_id:
            dormitory = dormitories[student.dormitory_id]
            dormitory_occupancy[dormitory.pk] = (
                dormitory_occupancy.get(dormitory.pk, 0) + 1
            )
            if dormitory_occupancy[dormitory.pk] > dormitory_limits[dormitory.pk]:
                capacity_errors.append(
                    f"{item.location}: dormitory '{dormitory.name}' is at its "
                    f"capacity of {dormitory_limits[dormitory.pk]}."
                )
    return capacity_errors


def commit_student_roster(validation, progress_callback=None):
    """Atomically create students from a successful validation report."""
    if validation.errors:
        return 0, validation.errors
    if not validation.staged:
        return 0, ["The roster file contains no student rows."]
    from core.services.calendar_guard import get_active_academic_term

    try:
        get_active_academic_term()
    except ValidationError as error:
        return 0, [
            "Set up an active academic year and term before importing student "
            f"records. {error.messages[0]}"
        ]

    staged = validation.staged
    guardians_by_phone = validation.guardians_by_phone
    enrolled_to_import = sum(
        item.student.status == Student.EnrollmentStatus.ENROLLED for item in staged
    )
    try:
        with transaction.atomic():
            from tenancy.entitlements import (
                ensure_quota_available,
                quota_guard,
            )

            placement_errors = _validate_staged_placements(staged)
            if placement_errors:
                return 0, [
                    "The roster could not be imported because placements changed "
                    "or reached capacity during validation. No students were "
                    f"imported:\n{chr(10).join(placement_errors)}"
                ]

            # Match Student.save's placement-before-quota lock order, and hold
            # the tenant quota lock across the cap check and the bulk insert.
            with quota_guard("max_students"):
                if enrolled_to_import:
                    try:
                        ensure_quota_available(
                            "max_students",
                            Student.objects.filter(
                                status=Student.EnrollmentStatus.ENROLLED
                            ).count(),
                            enrolled_to_import,
                        )
                    except ValidationError as error:
                        return 0, error.messages

                known_guardians = {
                    (
                        phone,
                        guardian.full_name.casefold(),
                    ): guardian
                    for phone, matching_guardians in guardians_by_phone.items()
                    for guardian in matching_guardians
                }
                created_guardians = {}

                def get_or_create_guardian(name, phone, alt_phone=None):
                    if not phone:
                        return None
                    guardian_key = (phone, name.casefold())
                    guardian = known_guardians.get(guardian_key)
                    if guardian is None:
                        guardian = created_guardians.get(guardian_key)
                    if guardian is None:
                        guardian = Guardian(
                            full_name=name,
                            phone_number=phone,
                            alt_phone_number=alt_phone or None,
                        )
                        created_guardians[guardian_key] = guardian
                    return guardian

                for item in staged:
                    item.student.guardian = get_or_create_guardian(
                        item.guardian_name,
                        item.guardian_phone,
                        item.guardian_alt_phone,
                    )
                    item.student.secondary_guardian = get_or_create_guardian(
                        item.secondary_guardian_name,
                        item.secondary_guardian_phone,
                    )

                new_guardians = list(created_guardians.values())
                if new_guardians:
                    Guardian.objects.bulk_create(new_guardians, batch_size=500)

                students = [item.student for item in staged]
                ttl_days = getattr(
                    settings,
                    "STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS",
                    180,
                )
                token_expiry = (
                    timezone.now() + timezone.timedelta(days=ttl_days)
                    if ttl_days and ttl_days > 0
                    else None
                )
                for student in students:
                    if not student.public_token_expires_at:
                        student.public_token_expires_at = token_expiry
                students_needing_completion_year = [
                    student
                    for student in students
                    if (
                        not student.expected_completion_year_id
                        and student.status == Student.EnrollmentStatus.ENROLLED
                        and student.is_terminal_cohort
                    )
                ]
                if students_needing_completion_year:
                    current_year = AcademicYear.objects.filter(
                        is_current=True
                    ).first()
                    if current_year:
                        for student in students_needing_completion_year:
                            student.expected_completion_year = current_year

                # The shared validation and locked batch checks replace the
                # per-row full_clean, quota, and capacity queries in Student.save.
                for offset in range(0, len(students), 500):
                    batch = students[offset : offset + 500]
                    Student.all_objects.bulk_create(batch, batch_size=500)
                    if progress_callback:
                        for row_index in range(offset + 1, offset + len(batch) + 1):
                            progress_callback(
                                "Importing students", row_index, len(staged)
                            )
                if settings.TENANCY_ENABLED and enrolled_to_import:
                    def _notify_bulk_student_capacity():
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

                    transaction.on_commit(_notify_bulk_student_capacity)
    except IntegrityError:
        return 0, [
            "The roster could not be imported because a record conflicted with "
            "database data that changed during validation. No students were "
            "imported; please review the roster and try again."
        ]
    except ValidationError as error:
        return 0, [
            "The roster could not be imported because a student placement became "
            f"invalid during saving. No students were imported: {' '.join(error.messages)}"
        ]
    return len(staged), []


def import_student_roster(
    uploaded_file, progress_callback=None, auto_admission_from_index=False
):
    """Validate a complete roster, then create it atomically."""
    validation = validate_student_roster(
        uploaded_file,
        progress_callback=progress_callback,
        auto_admission_from_index=auto_admission_from_index,
    )
    if validation.errors:
        return 0, validation.errors
    return commit_student_roster(validation, progress_callback=progress_callback)


_ROW_ERROR_LOCATION = re.compile(r"^(?P<location>.+?, row \d+): (?P<message>.*)$")
_CONFLICT_MARKERS = (
    "unknown",
    "ambiguous",
    "not compatible",
    "mismatch",
    "at its capacity",
    "different programme",
    "must be assigned",
    "cannot be assigned",
    "no longer exists",
    "changed",
    "already linked",
    "different names",
    "no gender-compatible dormitory",
    "select a house",
    "select a dormitory",
    "data exists beyond",
)


def summarize_roster_validation(validation):
    """Return review counts for a roster validation report.

    The importer validates the whole file before writing, so these counts
    describe what would be imported and why a batch is blocked.  They are
    derived from the existing error messages to keep validation and preview
    using exactly the same rules.
    """

    row_errors = {}
    global_errors = []
    for error in validation.errors:
        match = _ROW_ERROR_LOCATION.match(error)
        if match is None:
            global_errors.append(error)
            continue
        row_errors.setdefault(match.group("location"), []).append(
            match.group("message").casefold()
        )

    invalid_rows = len(row_errors)
    duplicate_rows = sum(
        any(
            "duplicate admission number" in message
            or "duplicate index number" in message
            for message in messages
        )
        for messages in row_errors.values()
    )
    conflict_rows = sum(
        any(
            any(marker in message for marker in _CONFLICT_MARKERS)
            for message in messages
        )
        for messages in row_errors.values()
    )
    if global_errors:
        valid_rows = 0
        invalid_rows = max(invalid_rows, validation.row_count)
    else:
        valid_rows = max(validation.row_count - invalid_rows, 0)

    return {
        "total_rows": validation.row_count,
        "valid_rows": valid_rows,
        "invalid_rows": invalid_rows,
        "duplicate_rows": duplicate_rows,
        "conflict_rows": conflict_rows,
        "global_errors": len(global_errors),
        "errors": len(validation.errors),
    }
