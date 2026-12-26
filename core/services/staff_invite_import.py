"""Invite many people from one spreadsheet (D38). Nothing is sent unless every row is right."""

import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice
from zipfile import BadZipFile

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils.exceptions import InvalidFileException

from core.models import Campus, House, StaffInvite, StaffRole, UserProfile
from core.services.sms import sms_segment_count
from core.services.sms_optout import opted_out_numbers
from core.services.staff_invites import (
    HOUSE_ROLES,
    InviteDetails,
    check_details,
    clean_phone,
    create_invite,
    invite_role_choices,
    invite_text,
    open_invites,
    require_sms_allowance,
    school_has_campuses,
    send_by_choices,
)
from core.services.student_import import _normalized_header, _text
from tenancy.entitlements import effective_quota_limit, quota_guard

SendBy = StaffInvite.SendBy
MOST_PEOPLE = 100
ALL_CAMPUSES = "All campuses"
COLUMNS = {
    "name": "name",
    "fullname": "name",
    "staffname": "name",
    "role": "role",
    "schoolrole": "role",
    "phone": "phone",
    "phonenumber": "phone",
    "mobile": "phone",
    "email": "email",
    "emailaddress": "email",
    "house": "house",
    "campus": "campus",
}


@dataclass
class CheckedRow:
    raw: dict
    details: InviteDetails | None = None
    problems: list = field(default_factory=list)


@dataclass
class CheckedFile:
    rows: list
    problems: list = field(default_factory=list)
    sms_count: int = 0
    text_people: int = 0
    email_people: int = 0

    @property
    def ready(self):
        return bool(self.rows) and not self.problems and not self.rows_with_problems

    @property
    def rows_with_problems(self):
        return sum(bool(row.problems) for row in self.rows)


# ---------------------------------------------------------------------------
# The file itself
# ---------------------------------------------------------------------------
def template_headers():
    headers = ["Name", "Role", "Phone", "Email"]
    roles = dict(invite_role_choices())
    if any(role in roles for role in HOUSE_ROLES):
        headers.append("House")
    if school_has_campuses():
        headers.append("Campus")
    return headers


def template_workbook():
    """A blank list to fill in, with this school's own choices on sheet two."""
    workbook = Workbook()
    people = workbook.active
    people.title = "Staff"
    headers = template_headers()
    people.append(headers)
    phone_column = headers.index("Phone") + 1
    for row in range(2, MOST_PEOPLE + 2):
        # Written as text, so Excel keeps the 0 at the start of a number.
        people.cell(row=row, column=phone_column).number_format = "@"

    choices = workbook.create_sheet("Choices")
    columns = {"Role": [label for _, label in invite_role_choices()]}
    if "House" in headers:
        columns["House (house staff only)"] = list(
            House.objects.values_list("name", flat=True)
        )
    if "Campus" in headers:
        columns["Campus (leave empty for house staff)"] = [
            ALL_CAMPUSES,
            *Campus.objects.filter(is_active=True).values_list("name", flat=True),
        ]
    for column, (title, values) in enumerate(columns.items(), 1):
        for row, value in enumerate([title, *values], 1):
            choices.cell(row=row, column=column, value=value)
    for sheet in workbook.worksheets:
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            sheet.column_dimensions[cell.column_letter].width = 34
    data = io.BytesIO()
    workbook.save(data)
    return data.getvalue()


def read_rows(uploaded):
    """Return the filled rows of a CSV or Excel file as plain text."""
    data = uploaded.read()
    if uploaded.name.lower().endswith(".csv"):
        table = _csv_table(data)
    else:
        table = _excel_table(data)
    if not table or not any(_text(value) for value in table[0]):
        raise ValidationError("The file is empty.")

    columns = {}
    for index, header in enumerate(table[0]):
        name = COLUMNS.get(_normalized_header(header))
        if name in columns:
            raise ValidationError(f"The file has two {name} columns. Keep one.")
        if name:
            columns[name] = index
    missing = [name.title() for name in ("name", "role") if name not in columns]
    if missing:
        raise ValidationError(
            f"The file needs a {' and a '.join(missing)} column. Use our blank list."
        )
    rows = [
        {
            "row": number,
            **{
                name: _text(values[index])[:200] if index < len(values) else ""
                for name, index in columns.items()
            },
        }
        for number, values in enumerate(table[1:], 2)
        if any(_text(value) for value in values)
    ]
    if not rows:
        raise ValidationError("The file has no people in it.")
    if len(rows) > MOST_PEOPLE:
        raise ValidationError(f"Invite up to {MOST_PEOPLE} people at a time.")
    return rows


def _csv_table(data):
    try:
        return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))
    except (UnicodeDecodeError, csv.Error) as error:
        raise ValidationError("This CSV file could not be read.") from error


def _excel_table(data):
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (InvalidFileException, BadZipFile, KeyError, OSError, ValueError) as error:
        raise ValidationError("This Excel file could not be read.") from error
    try:
        # Blank rows are allowed for, but an endless sheet is not read.
        sheet = workbook.worksheets[0]
        rows = sheet.iter_rows(values_only=True, max_col=50)
        return list(islice(rows, 0, MOST_PEOPLE * 10))
    finally:
        workbook.close()


# ---------------------------------------------------------------------------
# Checking every row
# ---------------------------------------------------------------------------
def send_first_choices():
    """The order to try: a text, then an email, or the other way round."""
    available = dict(send_by_choices())
    if SendBy.SMS in available and SendBy.EMAIL in available:
        return [
            (SendBy.SMS.value, "Text message, or email when there is no phone number"),
            (SendBy.EMAIL.value, "Email, or text message when there is no email"),
        ]
    return [
        (value, label) for value, label in available.items() if value != SendBy.CODE
    ]


def check_rows(rows, send_first, join_url):
    channels = [value for value, _ in send_first_choices()]
    channels.sort(key=lambda channel: channel != send_first)
    roles = _role_names()
    houses = _by_name(House.objects.all())
    campuses = _by_name(Campus.objects.filter(is_active=True))
    checked = CheckedFile(rows=[CheckedRow(raw=row) for row in rows])
    if not channels:
        checked.problems.append(
            "Turn on text messages or email before inviting many people."
        )

    phones = [_import_phone(row.get("phone", "")) for row in rows]
    silent = opted_out_numbers([phone for phone in phones if phone])
    for row, phone in zip(checked.rows, phones, strict=True):
        _check_row(row, phone, silent, channels, roles, houses, campuses)
    _check_repeats(checked.rows)
    _check_staff_limit(checked)

    for row in checked.rows:
        if row.problems:
            continue
        if row.details.send_by == SendBy.SMS:
            checked.text_people += 1
            checked.sms_count += sms_segment_count(
                invite_text(
                    StaffInvite(
                        first_name=row.details.first_name,
                        role=row.details.role,
                        join_url=join_url,
                    )
                )
            )
        else:
            checked.email_people += 1
    return checked


def _check_row(row, phone, silent, channels, roles, houses, campuses):
    raw, problems = row.raw, row.problems
    first_name, _, last_name = raw["name"].rpartition(" ")
    if not raw["name"]:
        problems.append("Write the person's name.")
    elif not first_name:
        first_name, last_name = last_name, ""
        problems.append("Write a first name and a last name.")

    role = roles.get(_key(raw["role"]))
    if role is None:
        problems.append(
            f"“{raw['role']}” is not a role you can invite."
            if raw["role"]
            else "Write a role."
        )
    house = _find(raw.get("house", ""), houses, "house", problems)
    campus_name = raw.get("campus", "")
    all_campuses = _key(campus_name) == _key(ALL_CAMPUSES)
    campus = (
        None if all_campuses else _find(campus_name, campuses, "campus", problems)
    )
    if role and house and role not in HOUSE_ROLES:
        problems.append("Leave the house empty. It is only for house staff.")
    if role in HOUSE_ROLES and campus and house and campus.pk != house.campus_id:
        problems.append("House staff follow their house, so leave the campus empty.")

    contacts = {
        SendBy.SMS: phone if phone not in silent else "",
        SendBy.EMAIL: raw.get("email", ""),
    }
    send_by = next((channel for channel in channels if contacts[channel]), None)
    typed_wrong = bool(raw.get("phone")) and not phone
    if send_by is None and channels and not typed_wrong:
        needed = " or ".join(
            {SendBy.SMS: "a phone number", SendBy.EMAIL: "an email address"}[channel]
            for channel in channels
        )
        problems.append(
            f"This number asked for no text messages. Add {needed}."
            if phone and phone in silent
            else f"Add {needed} so the code can be sent."
        )

    row.details = InviteDetails(
        role=role or "",
        first_name=first_name,
        last_name=last_name,
        email=raw.get("email", ""),
        phone_number=phone or raw.get("phone", ""),
        house=house,
        campus=campus,
        all_campuses=all_campuses,
        send_by=send_by or SendBy.CODE,
    )
    if role is None:
        return
    try:
        check_details(row.details)
    except ValidationError as error:
        for name, messages in error.message_dict.items():
            # An unknown house or campus has already been named above.
            if name in ("house", "campus") and raw.get(name):
                continue
            problems.extend(messages)


def _check_repeats(rows):
    """No one may appear twice, already work here, or already hold an open code."""
    staff_phones = {
        clean_phone(phone)
        for phone in UserProfile.objects.filter(user__is_active=True)
        .exclude(phone_number="")
        .values_list("phone_number", flat=True)
        if phone
    }
    staff_emails = {
        email.lower()
        for email in get_user_model()
        .objects.filter(is_active=True)
        .exclude(email="")
        .values_list("email", flat=True)
    }
    invited_phones, invited_emails = set(), set()
    for phone, email in open_invites().values_list("phone_number", "email"):
        invited_phones.add(clean_phone(phone))
        invited_emails.add(email.lower())

    for name, label, staff, invited in (
        ("phone_number", "phone number", staff_phones, invited_phones),
        ("email", "email address", staff_emails, invited_emails),
    ):
        values = [getattr(row.details, name).lower() for row in rows]
        counts = Counter(values)
        for row, value in zip(rows, values, strict=True):
            if not value:
                continue
            if counts[value] > 1:
                row.problems.append(f"This {label} is in the file more than once.")
            if value in staff:
                row.problems.append(f"A staff member already uses this {label}.")
            elif value in invited:
                row.problems.append(f"This {label} already has an open invitation.")
    seniors = [
        row for row in rows if row.details.role == StaffRole.SENIOR_HOUSEMASTER
    ]
    for row in seniors[1:]:
        row.problems.append("A school has only one Senior Housemaster.")


def _check_staff_limit(checked):
    limit = effective_quota_limit("max_staff")
    if limit is None:
        return
    active = get_user_model().objects.filter(is_staff=True, is_active=True).count()
    waiting = open_invites().count()
    if active + waiting + len(checked.rows) > limit:
        checked.problems.append(
            f"Your plan allows {limit} staff. You have {active} staff, {waiting} open "
            f"invitations and {len(checked.rows)} people in this file."
        )


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------
def invite_everyone(rows, send_first, *, actor, join_url):
    """Check again and invite everyone, or no one. Return the checked file."""
    with transaction.atomic(), quota_guard("max_staff"):
        checked = check_rows(rows, send_first, join_url)
        if not checked.ready:
            return checked
        try:
            if checked.sms_count:
                require_sms_allowance(checked.sms_count)
        except ValidationError as error:
            checked.problems.extend(error.messages)
            return checked
        for row in checked.rows:
            create_invite(row.details, actor=actor, join_url=join_url)
    return checked


def _key(value):
    return _normalized_header(value)


def _by_name(records):
    found = {}
    for record in records:
        found.setdefault(_key(record.name), []).append(record)
    return found


def _find(value, records, label, problems):
    if not value:
        return None
    matches = records.get(_key(value), [])
    if len(matches) == 1:
        return matches[0]
    problems.append(
        f"This school has more than one {label} called “{value}”."
        if matches
        else f"This school has no {label} called “{value}”."
    )
    return None


def _role_names():
    """Accept the full label, or one half of "Housemaster / Housemistress"."""
    names = {}
    for value, label in invite_role_choices():
        for name in (label, value, *label.split(" / ")):
            names.setdefault(_key(name), value)
    return names


def _import_phone(value):
    """Excel often drops the 0 at the start of a number, so put it back."""
    digits = "".join(character for character in value if character.isdigit())
    if len(digits) == 9 and not digits.startswith("0"):
        digits = f"0{digits}"
    return clean_phone(digits)
