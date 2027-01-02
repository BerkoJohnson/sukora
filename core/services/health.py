"""Health alerts and medicines (D50).

The full record is the Medical Lead's alone, like the sick bay (D39). Care staff
see only the condition and the "what to do" note of alerts the Medical Lead has
chosen to share, for the students in their care.

The activity history says that a record changed, never what it says.
"""

import io
import re
from zipfile import BadZipFile

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils.exceptions import InvalidFileException

from core.models import (
    AuditEvent,
    HealthAlert,
    MedicineGiven,
    StaffRole,
    Student,
    get_user_profile,
)
from core.permissions import (
    filter_queryset_by_student_campus,
    get_house_scope,
    has_entitled_role,
    is_medical_lead,
)

HOUSE_ROLES = (StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR)
BOARDING_LEADERS = (StaffRole.SENIOR_HOUSEMASTER, StaffRole.DOMESTIC_HEAD)
UPLOAD_COLUMNS = ("Admission No.", "Condition", "What to do", "Details", "Share")
MAX_UPLOAD_ROWS = 2000
MAX_BYTES = 5 * 1024 * 1024


def _name(user):
    return user.get_full_name() or user.get_username()


def require_medical_lead(user):
    if not is_medical_lead(user):
        raise PermissionDenied("Only the Medical Lead can open health records.")


def _own_house(user, profile):
    if not profile.has_role(*HOUSE_ROLES):
        return None
    try:
        return get_house_scope(user)
    except PermissionDenied:
        return None


def _care_filter(user):
    """Which students' shared alerts this member of staff may see, or None."""
    if not user.is_authenticated or not user.is_active or user.is_superuser:
        return None
    profile = get_user_profile(user)
    if profile is None:
        return None
    wanted = Q(student__class_group__form_master=profile)
    if has_entitled_role(user, *BOARDING_LEADERS):
        wanted |= Q(student__residency=Student.ResidencyStatus.BOARDING)
    house = _own_house(user, profile)
    if house is not None:
        wanted |= Q(student__house=house)
    return wanted


def can_view_shared(user):
    profile = get_user_profile(user)
    return bool(
        profile
        and not user.is_superuser
        and (
            profile.has_role(*HOUSE_ROLES, *BOARDING_LEADERS, StaffRole.FORM_MASTER)
            or profile.managed_classes.exists()
        )
    )


def shared_alerts(user):
    """Alerts shared with care staff, for students in this user's care."""
    wanted = _care_filter(user)
    if wanted is None:
        return HealthAlert.objects.none()
    alerts = HealthAlert.objects.filter(
        wanted, share_with_staff=True, ended_at__isnull=True
    ).exclude(student__status__in=Student.INACTIVE_STATUSES)
    return filter_queryset_by_student_campus(user, alerts, "student")


def students_for_medical_lead(user):
    require_medical_lead(user)
    return filter_queryset_by_student_campus(user, Student.objects.all())


def _audit(actor, student, what):
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.HEALTH_RECORD,
        target_type="Student",
        target_id=student.pk,
        summary=f"{what} for {student.full_name}",
    )


@transaction.atomic
def save_alert(alert, *, actor, share_with_staff, details=""):
    require_medical_lead(actor)
    alert.share_with_staff = bool(share_with_staff)
    alert.details = details.strip()
    alert.recorded_by = actor
    alert.recorded_by_name = _name(actor)
    alert.full_clean()
    alert.save()
    _audit(actor, alert.student, "Updated a health record")
    return alert


@transaction.atomic
def end_alert(alert, *, actor):
    require_medical_lead(actor)
    alert.ended_at = timezone.now()
    alert.save(update_fields=["ended_at", "updated_at"])
    _audit(actor, alert.student, "Ended a health alert")
    return alert


@transaction.atomic
def record_medicine(student, *, actor, medicine, dose="", note=""):
    require_medical_lead(actor)
    given = MedicineGiven(
        student=student,
        medicine=medicine,
        dose=dose,
        note=note,
        given_by=actor,
        given_by_name=_name(actor),
    )
    given.full_clean()
    given.save()
    _audit(actor, student, "Recorded a medicine given")
    return given


# ---------------------------------------------------------------------------
# Uploading a list
# ---------------------------------------------------------------------------


def _key(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def template_workbook():
    book = Workbook()
    sheet = book.active
    sheet.title = "Health alerts"
    sheet.append(list(UPLOAD_COLUMNS))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = 28
    sheet.column_dimensions["A"].number_format = "@"
    choices = book.create_sheet("Choices")
    choices.append(["Condition"])
    for _, label in HealthAlert.Condition.choices:
        choices.append([label])
    choices.column_dimensions["A"].width = 28
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def _upload_rows(uploaded):
    if uploaded.size > MAX_BYTES:
        raise ValidationError("The file must be 5 MB or smaller.")
    try:
        book = load_workbook(
            io.BytesIO(uploaded.read()), read_only=True, data_only=True
        )
    except (InvalidFileException, BadZipFile, KeyError, OSError, ValueError) as error:
        raise ValidationError("This Excel file could not be read.") from error
    try:
        rows = []
        for row in book.worksheets[0].iter_rows(values_only=True, max_col=10):
            rows.append([" ".join(str(v).split()) if v is not None else "" for v in row])
            if len(rows) > MAX_UPLOAD_ROWS + 1:
                raise ValidationError(
                    f"Upload up to {MAX_UPLOAD_ROWS} rows at a time."
                )
    finally:
        book.close()
    if not rows:
        raise ValidationError("The file is empty.")
    headers = [_key(value) for value in rows[0]]
    missing = [name for name in UPLOAD_COLUMNS if _key(name) not in headers]
    if missing:
        raise ValidationError(f"Missing columns: {', '.join(missing)}.")
    columns = {name: headers.index(_key(name)) for name in UPLOAD_COLUMNS}
    return [
        (number, {name: row[index] for name, index in columns.items()})
        for number, row in enumerate(rows[1:], 2)
        if any(row)
    ]


def _condition(value):
    for code, label in HealthAlert.Condition.choices:
        if _key(value) in (_key(code), _key(label)):
            return code
    raise ValidationError(f"{value or 'A blank'} is not a listed condition.")


def _share(value):
    answer = _key(value)
    if answer in ("yes", "y"):
        return True
    if answer in ("no", "n", ""):
        return False
    raise ValidationError("Share must be Yes or No.")


def upload_alerts(uploaded, *, actor):
    """Add every alert in the file, or none. Return ``(added, errors)``."""
    require_medical_lead(actor)
    try:
        rows = _upload_rows(uploaded)
    except ValidationError as error:
        return 0, list(error.messages)
    students = students_for_medical_lead(actor)
    added, errors = 0, []
    with transaction.atomic():
        for number, row in rows:
            admission_no = row["Admission No."]
            try:
                student = students.filter(admission_no__iexact=admission_no).first()
                if student is None:
                    raise ValidationError(
                        f"No student has admission number {admission_no or '(blank)'}."
                    )
                condition = _condition(row["Condition"])
                share = _share(row["Share"])
                if HealthAlert.objects.filter(
                    student=student,
                    condition=condition,
                    care_note=row["What to do"],
                    ended_at__isnull=True,
                ).exists():
                    continue
                save_alert(
                    HealthAlert(
                        student=student,
                        condition=condition,
                        care_note=row["What to do"],
                    ),
                    actor=actor,
                    share_with_staff=share,
                    details=row["Details"],
                )
                added += 1
            except ValidationError as error:
                errors.append(f"Row {number}: {' '.join(error.messages)}")
        if errors:
            transaction.set_rollback(True)
            added = 0
    return added, errors
