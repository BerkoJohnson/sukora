"""The manual SMS opt-out register that DECISIONS.md D6 requires."""

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from core.models import Guardian, SMSOptOut, Student


ACTIVE_STUDENT_STATUSES = {
    Student.EnrollmentStatus.ENROLLED,
    Student.EnrollmentStatus.APPROVED,
    Student.EnrollmentStatus.IN_PROGRESS,
}


def _normalize(phone_number):
    # Imported here because core.services.sms imports this module.
    from core.services.sms import normalize_phone_number

    return normalize_phone_number(phone_number)


def guardian_has_active_student_link(guardian):
    """A guardian can only be silenced while they still have active students."""
    if guardian is None:
        return False
    return (
        guardian.dependents.filter(status__in=ACTIVE_STUDENT_STATUSES).exists()
        or guardian.secondary_dependents.filter(
            status__in=ACTIVE_STUDENT_STATUSES
        ).exists()
    )


def _resolve_guardian(phone_number):
    normalized = _normalize(phone_number)
    if not normalized:
        return None
    return (
        Guardian.objects.filter(Q(phone_number=normalized) | Q(alt_phone_number=normalized))
        .order_by("full_name")
        .first()
    )


def record_opt_out(*, phone_number=None, guardian=None, reason, actor):
    """Silence one number, keeping a single register entry per number."""
    if guardian is not None:
        if not guardian_has_active_student_link(guardian):
            raise ValidationError(
                "This guardian is linked to a phased-out student and cannot be added to the SMS opt-out register."
            )
        normalized = _normalize(guardian.phone_number)
        if not normalized:
            raise ValidationError(
                "The selected guardian does not have a valid primary phone number."
            )
    else:
        normalized = _normalize(phone_number)
        if not normalized:
            raise ValidationError(
                "Enter a valid phone number in Ghana or international format."
            )
        linked_guardian = _resolve_guardian(normalized)
        if linked_guardian and not guardian_has_active_student_link(linked_guardian):
            raise ValidationError(
                "This guardian is linked to a phased-out student and cannot be added to the SMS opt-out register."
            )

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Record why the guardian asked to stop SMS.")

    return SMSOptOut.objects.update_or_create(
        phone_number=normalized,
        defaults={
            "reason": reason[:240],
            "active": True,
            "recorded_by": actor,
            "revoked_at": None,
            "revoked_by": None,
        },
    )[0]


def revoke_opt_out(*, phone_number=None, guardian=None, actor):
    """Restore consent, leaving the register entry as history."""
    if guardian is not None:
        normalized = _normalize(guardian.phone_number)
    else:
        normalized = _normalize(phone_number)
    if not normalized:
        raise ValidationError(
            "Enter a valid phone number in Ghana or international format."
        )

    entry = SMSOptOut.objects.filter(phone_number=normalized, active=True).first()
    if entry is None:
        raise ValidationError(f"{normalized} is not on the opt-out register.")

    entry.active = False
    entry.revoked_at = timezone.now()
    entry.revoked_by = actor
    entry.save(update_fields=("active", "revoked_at", "revoked_by", "updated_at"))
    return entry


def is_opted_out(phone_number):
    normalized = _normalize(phone_number)
    if not normalized:
        return False
    return SMSOptOut.objects.filter(phone_number=normalized, active=True).exists()


def opted_out_numbers(phone_numbers):
    """Return the opted-out subset of an iterable of raw phone numbers."""
    normalized = {
        number
        for number in (_normalize(phone) for phone in phone_numbers)
        if number
    }
    if not normalized:
        return set()
    return set(
        SMSOptOut.objects.filter(
            phone_number__in=normalized, active=True
        ).values_list("phone_number", flat=True)
    )
