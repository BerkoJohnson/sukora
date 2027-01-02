"""Parent sign-in with a code sent by text, and what a parent then sees (D52).

A parent has no account. A phone number on a guardian record, plus a short code
sent to that number, opens a read-only page about that parent's own children.
The children are worked out again on every request, so removing or blocking a
number ends access at once.
"""

import logging
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from core.models import (
    ClassAttendanceRecord,
    Exeat,
    Guardian,
    ParentSignInCode,
    SchoolConfiguration,
    SMSConfiguration,
    SMSDelivery,
    Student,
)
from core.services.sms import enqueue_sms_delivery_task, normalize_phone_number
from core.services.sms_optout import opted_out_numbers
from core.services.staff_invites import sms_quota_allows
from core.services.student_contacts import blocked_match
from finance.services import load_accounts
from tenancy.entitlements import feature_enabled

logger = logging.getLogger(__name__)

HIDDEN_CODE = "******"
CODE_MINUTES = 10
MAX_ATTEMPTS = 5
CODES_PER_HOUR = 3


def is_open():
    """Whether parents may sign in at this school now."""
    return (
        SchoolConfiguration.get_solo().parent_sign_in_enabled
        and SMSConfiguration.is_enabled()
    )


def children_for(phone):
    """The children this phone number may see."""
    if not phone:
        return []
    guardians = Guardian.objects.filter(
        Q(phone_number=phone) | Q(alt_phone_number=phone)
    )
    students = (
        Student.all_objects.filter(
            Q(guardian__in=guardians) | Q(secondary_guardian__in=guardians)
        )
        .exclude(status__in=Student.INACTIVE_STATUSES)
        .select_related("class_group", "house")
        .order_by("full_name")
    )
    return [
        student
        for student in students
        if blocked_match(student.pk, phones=[phone]) is None
    ]


def _hash(phone, code):
    return salted_hmac(
        "core.parent-sign-in", f"{phone}:{code}", algorithm="sha256"
    ).hexdigest()


def request_code(raw_phone):
    """Text a code to a number on the records.

    Returns nothing either way, so the page cannot be used to find out whose
    numbers the school holds.
    """
    phone = normalize_phone_number(raw_phone)
    if not is_open() or not children_for(phone):
        return
    now = timezone.now()
    recent = ParentSignInCode.objects.filter(
        phone_number=phone, created_at__gte=now - timedelta(hours=1)
    ).count()
    if recent >= CODES_PER_HOUR:
        return
    if opted_out_numbers([phone]) or not sms_quota_allows(1):
        logger.warning("A parent sign-in code was not sent: opted out or no texts left")
        return
    school = SchoolConfiguration.get_solo()
    name = school.short_name or school.name
    with transaction.atomic():
        delivery = SMSDelivery.objects.create(
            event_type=SMSDelivery.EventType.PARENT_SIGN_IN,
            recipient_name="Parent",
            phone_number=phone,
            message=(
                f"{name}: your parent sign-in code is {HIDDEN_CODE}. It works for "
                f"{CODE_MINUTES} minutes. Do not share it."
            ),
            dedupe_key=f"parent-sign-in:{secrets.token_hex(16)}",
        )
        ParentSignInCode.objects.create(
            phone_number=phone,
            expires_at=now + timedelta(minutes=CODE_MINUTES),
            sms_delivery=delivery,
        )
        transaction.on_commit(lambda: enqueue_sms_delivery_task(str(delivery.pk)))


@transaction.atomic
def sms_with_new_code(delivery):
    """Make the real code for a waiting text. Return (message, reason not to).

    Only the hash is kept, so nobody reading the text log learns the code.
    """
    record = (
        ParentSignInCode.objects.select_for_update()
        .filter(sms_delivery=delivery, used_at__isnull=True)
        .first()
    )
    if record is None or record.expires_at <= timezone.now():
        return None, "The sign-in code was no longer wanted."
    code = f"{secrets.randbelow(1_000_000):06d}"
    record.code_hash = _hash(record.phone_number, code)
    record.save(update_fields=["code_hash", "updated_at"])
    return delivery.message.replace(HIDDEN_CODE, code), ""


@transaction.atomic
def check_code(raw_phone, code):
    """Return the phone number when the newest code matches, else ``None``."""
    phone = normalize_phone_number(raw_phone)
    if not is_open() or not phone:
        return None
    record = (
        ParentSignInCode.objects.select_for_update()
        .filter(phone_number=phone, expires_at__gt=timezone.now())
        .exclude(code_hash="")
        .order_by("-created_at")
        .first()
    )
    if record is None or record.used_at or record.attempts >= MAX_ATTEMPTS:
        return None
    record.attempts += 1
    matched = constant_time_compare(record.code_hash, _hash(phone, code.strip()))
    if matched:
        record.used_at = timezone.now()
    record.save(update_fields=["attempts", "used_at", "updated_at"])
    return phone if matched else None


def _attendance(student):
    counts = ClassAttendanceRecord.objects.filter(
        student=student, attendance__academic_term__is_current=True
    ).aggregate(
        total=Count("pk"),
        present=Count(
            "pk",
            filter=Q(
                status__in=(
                    ClassAttendanceRecord.Status.PRESENT,
                    ClassAttendanceRecord.Status.LATE,
                )
            ),
        ),
        absent=Count("pk", filter=Q(status=ClassAttendanceRecord.Status.ABSENT)),
    )
    return counts if counts["total"] else None


def child_summaries(phone):
    """What the parent's page shows for each child. No marks, health or welfare."""
    students = children_for(phone)
    show_exeats = feature_enabled("boarding_management")
    accounts = load_accounts(students) if students else {}
    summaries = []
    for student in students:
        account = accounts.get(student.pk)
        summaries.append(
            {
                "student": student,
                "attendance": _attendance(student),
                # None when the school has never billed or been paid for them.
                "account": account,
                "exeats": list(
                    Exeat.objects.filter(student=student).order_by(
                        "-expected_departure"
                    )[:3]
                )
                if show_exeats
                else [],
            }
        )
    return summaries
