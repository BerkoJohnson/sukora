"""Set a school up from one Excel workbook, all or nothing (D49).

Every sheet is saved inside one transaction, in an order where later sheets can
use what earlier ones added. If any sheet has a mistake, or the user only asked
for a check, the whole transaction is rolled back. Invitations are sent after a
save, so a rolled-back run sends nothing.
"""

import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from zipfile import BadZipFile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils.exceptions import InvalidFileException

from core.models import (
    ClassGroup,
    Department,
    Dormitory,
    House,
    PastResult,
    Programme,
    SchoolConfiguration,
    SchoolLevel,
    Student,
    Subject,
)
from core.services import staff_invite_import
from core.services.calendar_guard import get_active_academic_term
from core.services.headmaster import has_final_say
from core.services.student_import import (
    commit_student_roster,
    validate_student_roster,
)
from finance.services import record_opening_balance

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 2000
MAX_ERRORS_SHOWN = 50

PROGRAMMES = "Programmes"
SUBJECTS = "Subjects"
CLASSES = "Classes"
HOUSES = "Houses"
STAFF = "Staff"
STUDENTS = "Students"
FEES = "Fee balances"
RESULTS = "Past results"

STUDENT_COLUMNS = (
    "Admission No.",
    "Index Number",
    "Full Name",
    "Gender",
    "Date of Birth",
    "Programme",
    "Class",
    "Residency",
    "House",
    "Dormitory",
    "Room",
    "Status",
    "Guardian Name",
    "Guardian Contact",
    "Guardian Alt Contact",
    "Second Parent Name",
    "Second Parent Contact",
)
SECONDARY_STUDENT_COLUMNS = {"Programme", "Residency", "House", "Dormitory", "Room"}
TEXT_COLUMNS = {"Admission No.", "Index Number", "Phone", "Academic Year"}


@dataclass
class SheetResult:
    name: str
    added: int = 0
    already: int = 0
    errors: list = field(default_factory=list)

    def fail(self, row, message):
        self.errors.append(f"Row {row}: {message}" if row else message)


@dataclass
class WorkbookResult:
    sheets: list = field(default_factory=list)
    problem: str = ""
    saved: bool = False

    @property
    def ok(self):
        return not self.problem and not any(sheet.errors for sheet in self.sheets)


class _Rollback(Exception):
    """Raised on purpose to undo a check, or a run that found mistakes."""


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------


def _key(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def _read(uploaded):
    """``{sheet name: every row as a list}`` for the sheets that have data."""
    if uploaded.size > MAX_BYTES:
        raise ValidationError("The file must be 10 MB or smaller.")
    wanted = {
        _key(name): name
        for name in (
            PROGRAMMES,
            SUBJECTS,
            CLASSES,
            HOUSES,
            STAFF,
            STUDENTS,
            FEES,
            RESULTS,
        )
    }
    try:
        book = load_workbook(
            io.BytesIO(uploaded.read()), read_only=True, data_only=True
        )
    except (InvalidFileException, BadZipFile, KeyError, OSError, ValueError) as error:
        raise ValidationError("This Excel file could not be read.") from error
    sheets = {}
    try:
        for sheet in book.worksheets:
            name = wanted.get(_key(sheet.title))
            if not name:
                continue
            rows = []
            for row in sheet.iter_rows(values_only=True, max_col=30):
                rows.append(list(row))
                if len(rows) > MAX_ROWS * 2:
                    break
            while rows and not any(_text(value) for value in rows[-1]):
                rows.pop()
            filled = sum(any(_text(value) for value in row) for row in rows[1:])
            if filled > MAX_ROWS:
                raise ValidationError(
                    f"The {name} sheet has more than {MAX_ROWS} rows. Split it."
                )
            if filled:
                sheets[name] = rows
    finally:
        book.close()
    return sheets


def _records(rows, result, required):
    """Yield ``(row number, {column key: text})``, skipping blank rows."""
    headers = [_key(value) for value in rows[0]]
    missing = [column for column in required if _key(column) not in headers]
    if missing:
        result.fail(None, f"Missing columns: {', '.join(missing)}.")
        return
    for number, row in enumerate(rows[1:], 2):
        if any(_text(value) for value in row):
            yield number, {
                header: _text(value)
                for header, value in zip(headers, row)
                if header
            }


def _one_sheet_file(title, rows):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return SimpleUploadedFile(f"{_key(title)}.xlsx", data.getvalue())


def _messages(error):
    return " ".join(getattr(error, "messages", [str(error)]))


def _save_row(result, number, save):
    """Run one row's writes on their own, so a bad row does not stop the check."""
    try:
        with transaction.atomic():
            added = save()
    except ValidationError as error:
        result.fail(number, _messages(error))
    except IntegrityError:
        result.fail(number, "This clashes with something already saved.")
    else:
        if added:
            result.added += 1
        else:
            result.already += 1


def _new(model, **fields):
    record = model(**fields)
    record.full_clean()
    record.save()
    return record


def _unused_code(model, name):
    base = re.sub(r"[^A-Z0-9]", "", name.upper())[:18] or "CODE"
    code, suffix = base, 1
    while model.objects.filter(code__iexact=code).exists():
        suffix += 1
        code = f"{base}{suffix}"
    return code


# ---------------------------------------------------------------------------
# One function per sheet
# ---------------------------------------------------------------------------


def _programmes(rows, result, **_):
    for number, record in _records(rows, result, ["Programme"]):

        def save(record=record):
            name = record.get("programme", "")
            if not name:
                raise ValidationError("Give the programme's name.")
            if Programme.objects.filter(name__iexact=name).exists():
                return False
            _new(Programme, name=name)
            return True

        _save_row(result, number, save)


def _subjects(rows, result, **_):
    for number, record in _records(rows, result, ["Subject", "Department"]):

        def save(record=record):
            name = record.get("subject", "")
            department_name = record.get("department", "")
            code = record.get("code", "")
            if not name or not department_name:
                raise ValidationError("Give the subject and its department.")
            existing = Subject.objects.filter(name__iexact=name)
            if code:
                existing = existing | Subject.objects.filter(code__iexact=code)
            if existing.exists():
                return False
            kind = (record.get("type") or "Elective").upper()
            if kind not in Subject.Category.values:
                raise ValidationError("Type must be Core, Elective or Activity.")
            department = Department.objects.filter(
                name__iexact=department_name
            ).first() or _new(
                Department,
                name=department_name,
                code=_unused_code(Department, department_name),
            )
            _new(
                Subject,
                name=name,
                code=code or _unused_code(Subject, name),
                category=kind,
                department=department,
            )
            return True

        _save_row(result, number, save)


def _school_level(value):
    for level in SchoolLevel:
        if _key(value) in (_key(level.value), _key(level.label)):
            return level.value
    raise ValidationError(
        f"{value or 'A blank'} is not a level. Use KG, Primary, JHS, SHS or SHTS."
    )


def _classes(rows, result, **_):
    for number, record in _records(rows, result, ["Class", "Level", "Year"]):

        def save(record=record):
            name = record.get("class", "")
            if not name:
                raise ValidationError("Give the class name.")
            level = _school_level(record.get("level", ""))
            year = record.get("year", "")
            if not year.isdigit():
                raise ValidationError("Year must be a number, such as 1.")
            existing = ClassGroup.objects.filter(name__iexact=name).first()
            if existing:
                if (existing.school_level, existing.grade_number) != (level, int(year)):
                    raise ValidationError(
                        f"{existing.name} already exists as another level or year."
                    )
                return False
            programme = None
            programme_name = record.get("programme", "")
            if programme_name:
                programme = Programme.objects.filter(
                    name__iexact=programme_name
                ).first()
                if programme is None:
                    raise ValidationError(f"No programme called {programme_name}.")
            _new(
                ClassGroup,
                name=name,
                school_level=level,
                grade_number=int(year),
                programme=programme,
            )
            return True

        _save_row(result, number, save)


def _houses(rows, result, **_):
    genders = {"boys": "M", "male": "M", "m": "M", "girls": "F", "female": "F", "f": "F"}
    for number, record in _records(rows, result, ["House"]):

        def save(record=record):
            house_name = record.get("house", "")
            if not house_name:
                raise ValidationError("Give the house name.")
            house = House.objects.filter(name__iexact=house_name).first()
            created = house is None
            house = house or _new(House, name=house_name)
            block = record.get("dormitory", "")
            if not block:
                return created
            if Dormitory.objects.filter(house=house, name__iexact=block).exists():
                return created
            gender = genders.get(_key(record.get("for", "")))
            if not gender:
                raise ValidationError("Say who the dormitory is for: Boys or Girls.")
            beds = record.get("beds", "")
            if not beds.isdigit() or not int(beds):
                raise ValidationError("Give the number of beds.")
            _new(Dormitory, house=house, name=block, gender=gender, capacity=int(beds))
            return True

        _save_row(result, number, save)


def _staff(rows, result, *, actor, join_url, **_):
    try:
        people = staff_invite_import.read_rows(_one_sheet_file(STAFF, rows))
        channels = staff_invite_import.send_first_choices()
        checked = staff_invite_import.invite_everyone(
            people,
            channels[0][0] if channels else "",
            actor=actor,
            join_url=join_url,
        )
    except ValidationError as error:
        result.fail(None, _messages(error))
        return
    for problem in checked.problems:
        result.fail(None, problem)
    for row in checked.rows:
        for problem in row.problems:
            result.fail(row.raw["row"], problem)
    if checked.ready:
        result.added = len(checked.rows)


def _students(rows, result, **_):
    validation = validate_student_roster(_one_sheet_file(STUDENTS, rows))
    if validation.errors:
        result.errors.extend(validation.errors)
        return
    count, errors = commit_student_roster(validation)
    result.errors.extend(errors)
    result.added = count


def _student(admission_no):
    if not admission_no:
        raise ValidationError("Give the admission number.")
    student = (
        Student.all_objects.select_related("class_group")
        .filter(admission_no__iexact=admission_no)
        .first()
    )
    if student is None:
        raise ValidationError(f"No student has admission number {admission_no}.")
    return student


def _amount(value):
    try:
        amount = Decimal(value.replace(",", ""))
    except InvalidOperation:
        raise ValidationError(f"{value or 'A blank'} is not an amount.")
    if not amount.is_finite() or amount >= Decimal("100000000"):
        raise ValidationError(f"{value} is not an amount.")
    return amount


def _fees(rows, result, *, actor, **_):
    if not has_final_say(actor):
        result.fail(
            None,
            "Only the Headmaster can enter opening balances. Ask them to import "
            "this sheet.",
        )
        return
    required = ["Admission No.", "Amount owed (GHS)"]
    for number, record in _records(rows, result, required):

        def save(record=record):
            student = _student(record.get("admissionno", ""))
            record_opening_balance(
                student,
                _amount(record.get("amountowedghs", "")),
                term=get_active_academic_term(student),
                actor=actor,
                note=record.get("note", ""),
            )
            return True

        _save_row(result, number, save)


def _past_result_fields(record):
    """The row as ``PastResult`` fields, reporting every mistake in it at once."""
    problems = []
    year = record.get("academicyear", "")
    match = re.fullmatch(r"(\d{4})(?:\s*/\s*(\d{4}))?", year)
    if not match or (match[2] and int(match[2]) != int(match[1]) + 1):
        problems.append("Write the academic year like 2025/2026.")
    term = record.get("term", "")
    if term not in {"1", "2", "3"}:
        problems.append("Term must be 1, 2 or 3.")
    subject = record.get("subject", "")
    if not subject:
        problems.append("Give the subject.")
    grade = record.get("grade", "")[:10]
    score = None
    if record.get("score", ""):
        try:
            score = _amount(record["score"])
        except ValidationError:
            score = None
        if score is None or not 0 <= score <= 100:
            problems.append("A score must be from 0 to 100.")
        else:
            score = score.quantize(Decimal("0.01"))
    elif not grade:
        problems.append("Give a score or a grade.")
    if problems:
        raise ValidationError(problems)
    return {
        "academic_year": f"{match[1]}/{match[2]}" if match[2] else match[1],
        "term": int(term),
        "subject_name": subject[:120],
        "score": score,
        "grade": grade,
    }


def _results(rows, result, *, actor, **_):
    required = ["Admission No.", "Academic Year", "Term", "Subject"]
    for number, record in _records(rows, result, required):

        def save(record=record):
            fields = _past_result_fields(record)
            student = _student(record.get("admissionno", ""))
            existing = PastResult.objects.filter(
                student=student,
                academic_year=fields["academic_year"],
                term=fields["term"],
                subject_name__iexact=fields["subject_name"],
            ).first()
            if existing:
                if (existing.score, existing.grade) != (
                    fields["score"],
                    fields["grade"],
                ):
                    raise ValidationError(
                        f"A different {existing.subject_name} result is already "
                        "saved for that term."
                    )
                return False
            _new(PastResult, student=student, recorded_by=actor, **fields)
            return True

        _save_row(result, number, save)


STEPS = (
    (PROGRAMMES, _programmes),
    (SUBJECTS, _subjects),
    (CLASSES, _classes),
    (HOUSES, _houses),
    (STAFF, _staff),
    (STUDENTS, _students),
    (FEES, _fees),
    (RESULTS, _results),
)


def run_workbook(uploaded, *, actor, join_url, save):
    """Check every sheet, and keep the changes only if ``save`` and all pass."""
    result = WorkbookResult()
    try:
        sheets = _read(uploaded)
    except ValidationError as error:
        result.problem = _messages(error)
        return result
    if not sheets:
        result.problem = "There is nothing to import. Fill in at least one sheet."
        return result
    try:
        with transaction.atomic():
            for name, step in STEPS:
                if name in sheets:
                    sheet = SheetResult(name)
                    result.sheets.append(sheet)
                    step(sheets[name], sheet, actor=actor, join_url=join_url)
            if not save or not result.ok:
                raise _Rollback
    except _Rollback:
        pass
    else:
        result.saved = True
    for sheet in result.sheets:
        extra = len(sheet.errors) - MAX_ERRORS_SHOWN
        if extra > 0:
            sheet.errors[MAX_ERRORS_SHOWN:] = [f"And {extra} more."]
    return result


# ---------------------------------------------------------------------------
# The blank workbook
# ---------------------------------------------------------------------------


def template_workbook():
    """A blank workbook holding only the sheets this school can use."""
    configuration = SchoolConfiguration.get_solo()
    secondary = configuration.has_secondary_levels
    student_columns = [
        name
        for name in STUDENT_COLUMNS
        if secondary or name not in SECONDARY_STUDENT_COLUMNS
    ]
    class_columns = ["Class", "Level", "Year"] + (["Programme"] if secondary else [])
    sheets = [
        (SUBJECTS, ["Subject", "Code", "Department", "Type"]),
        (CLASSES, class_columns),
        (STAFF, staff_invite_import.template_headers()),
        (STUDENTS, student_columns),
        (FEES, ["Admission No.", "Amount owed (GHS)", "Note"]),
        (
            RESULTS,
            ["Admission No.", "Academic Year", "Term", "Subject", "Score", "Grade"],
        ),
    ]
    if secondary:
        sheets.insert(0, (PROGRAMMES, ["Programme"]))
        sheets.insert(3, (HOUSES, ["House", "Dormitory", "For", "Beds"]))

    book = Workbook()
    readme = book.active
    readme.title = "Read me"
    for line in (
        "Fill in the sheets you need and leave the others empty.",
        "Keep the first row of each sheet as it is.",
        "Nothing is saved unless every sheet is correct.",
        "Level: KG, Primary, JHS, SHS or SHTS. Year: 1, 2, 3 and so on.",
        "Subject type: Core, Elective or Activity."
        + (" Dormitory for: Boys or Girls." if secondary else ""),
        "Staff rows send each person an invitation when you import.",
        "Fee balances are what a student already owed before using SUKORA.",
        "Past results: academic year like 2025/2026, term 1, 2 or 3.",
    ):
        readme.append([line])
    readme.column_dimensions["A"].width = 90
    for title, columns in sheets:
        sheet = book.create_sheet(title)
        sheet.append(columns)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            column = sheet.column_dimensions[cell.column_letter]
            column.width = 22
            if cell.value == "Date of Birth":
                column.number_format = "dd/mm/yyyy"
            elif cell.value in TEXT_COLUMNS or str(cell.value).endswith("Contact"):
                # Text, so Excel keeps the 0 at the start of a number.
                column.number_format = "@"
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()
