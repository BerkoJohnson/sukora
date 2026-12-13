"""School-local time window for exeat schedules and gate departures."""

from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone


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
    return (
        getattr(settings, "EXEAT_ALLOWED_START_HOUR", 5)
        <= hour
        < getattr(settings, "EXEAT_ALLOWED_END_HOUR", 18)
    )


def exeat_window_label():
    start = getattr(settings, "EXEAT_ALLOWED_START_HOUR", 5)
    end = getattr(settings, "EXEAT_ALLOWED_END_HOUR", 18)
    return f"{start:02d}:00-{end:02d}:00"


def night_window_message():
    start = getattr(settings, "EXEAT_ALLOWED_START_HOUR", 5)
    end = getattr(settings, "EXEAT_ALLOWED_END_HOUR", 18)
    return (
        "Exeat departures and returns must be scheduled at or after "
        f"{start:02d}:00 and before {end:02d}:00 school time. Reschedule this "
        "pass within those hours, or use the documented emergency override "
        "if the departure must proceed tonight."
    )


def gate_night_window_message():
    start = getattr(settings, "EXEAT_ALLOWED_START_HOUR", 5)
    end = getattr(settings, "EXEAT_ALLOWED_END_HOUR", 18)
    return (
        "Gate departures can only be logged at or after "
        f"{start:02d}:00 and before {end:02d}:00 school time. Use the documented "
        "emergency override workflow if the student must leave outside those hours."
    )


def validate_exeat_schedule(
    departure,
    expected_return,
    *,
    category=None,
    is_emergency_override=False,
    allow_night_pending=False,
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
        departure
        and expected_return
        and not is_emergency_override
        and not allow_night_pending
        and (
            not in_allowed_exeat_window(departure)
            or not in_allowed_exeat_window(expected_return)
        )
    ):
        for field_name in ("expected_departure", "expected_return"):
            value = departure if field_name == "expected_departure" else expected_return
            if value is not None and not in_allowed_exeat_window(value):
                errors[field_name] = night_window_message()

    if errors:
        raise ValidationError(errors)
