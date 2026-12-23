"""School-local time window for exeat schedules and gate departures."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.utils import timezone


# Lets staff enter a student who is leaving now while they fill in the request.
PAST_DEPARTURE_ALLOWANCE = timedelta(minutes=5)


def _school_configuration():
    try:
        from core.models import SchoolConfiguration

        return (
            SchoolConfiguration.objects.only(
                "exeat_allowed_start_hour",
                "exeat_allowed_end_hour",
                "gate_departure_grace_minutes",
            )
            .filter(pk=1)
            .first()
        )
    except (AssertionError, DatabaseError, RuntimeError):
        return None


def exeat_allowed_hours():
    configuration = _school_configuration()
    if configuration is not None:
        return (
            int(configuration.exeat_allowed_start_hour),
            int(configuration.exeat_allowed_end_hour),
        )
    return (
        int(getattr(settings, "EXEAT_ALLOWED_START_HOUR", 5)),
        int(getattr(settings, "EXEAT_ALLOWED_END_HOUR", 18)),
    )


def exeat_allowed_start_hour():
    return exeat_allowed_hours()[0]


def exeat_allowed_end_hour():
    return exeat_allowed_hours()[1]


def gate_departure_grace_minutes():
    configuration = _school_configuration()
    if configuration is not None:
        return int(configuration.gate_departure_grace_minutes)
    return int(getattr(settings, "GATE_DEPARTURE_GRACE_MINUTES", 30))


def gate_departure_available_at(exeat_or_departure, *, grace_minutes=None):
    """Return when gate departure logging opens for a scheduled pass."""
    departure = getattr(exeat_or_departure, "expected_departure", exeat_or_departure)
    if departure is None:
        return None
    if grace_minutes is None:
        grace_minutes = gate_departure_grace_minutes()
    return departure - timedelta(minutes=grace_minutes)


def exeat_timezone():
    return ZoneInfo(getattr(settings, "EXEAT_TIME_ZONE", settings.TIME_ZONE))


def in_allowed_exeat_window(value):
    """Return whether a datetime falls within the configured local-hour window."""
    if value is None:
        return False
    zone = exeat_timezone()
    if timezone.is_naive(value):
        value = timezone.make_aware(value, zone)
    hour = timezone.localtime(value, zone).hour
    start, end = exeat_allowed_hours()
    return start <= hour < end


def exeat_window_label():
    start, end = exeat_allowed_hours()
    return f"{start:02d}:00-{end:02d}:00"


def night_window_message():
    start, end = exeat_allowed_hours()
    return (
        "Exeat departures must be scheduled at or after "
        f"{start:02d}:00 and before {end:02d}:00 school time. Reschedule this "
        "pass within those hours, or use the documented emergency override "
        "if the departure must proceed tonight."
    )


def gate_night_window_message():
    start, end = exeat_allowed_hours()
    return (
        "Gate departures can only be logged at or after "
        f"{start:02d}:00 and before {end:02d}:00 school time. Use the documented "
        "emergency override workflow if the student must leave outside those hours."
    )


def validate_exeat_not_in_past(departure, expected_return):
    """Refuse a new or changed schedule in the past, whoever enters it (D13).

    Called only where a schedule is entered, never when a pass is saved, so
    existing passes stay usable after their dates have gone by.
    """
    now = timezone.now()
    errors = {}
    if departure and departure < now - PAST_DEPARTURE_ALLOWANCE:
        errors["expected_departure"] = "Departure time cannot be in the past."
    if expected_return and expected_return <= now:
        errors["expected_return"] = "Return time must be in the future."
    if errors:
        raise ValidationError(errors)


def validate_exeat_schedule(
    departure,
    expected_return,
    *,
    category=None,
    is_emergency_override=False,
    allow_night_pending=False,
    enforce_window=True,
):
    """Validate an exeat travel window consistently across forms, models, and APIs."""
    errors = {}
    if departure and expected_return and expected_return <= departure:
        errors["expected_return"] = (
            "Expected return time must be after expected departure time."
        )

    duration_errors = {}
    if departure and expected_return and category is not None:
        maximum_hours = getattr(category, "maximum_duration_hours", None)
        if maximum_hours:
            duration_hours = (expected_return - departure).total_seconds() / 3600
            if duration_hours > maximum_hours:
                duration_errors["expected_return"] = (
                    f"This category allows a maximum duration of {maximum_hours} hours."
                )

    if duration_errors:
        errors.update(duration_errors)

    if (
        enforce_window
        and departure
        and expected_return
        and not is_emergency_override
        and not allow_night_pending
        and not in_allowed_exeat_window(departure)
    ):
        errors["expected_departure"] = night_window_message()

    if errors:
        raise ValidationError(errors)
