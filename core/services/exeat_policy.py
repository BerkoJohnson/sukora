"""Policy evaluation for academic-period restrictions on exeat requests."""

from django.utils import timezone

from core.models import AcademicPeriod, Exeat, ExeatConfirmation
from core.services.guardian_decisions import has_online_consent_channel


def ensure_required_confirmations(exeat):
    """Create pending records for category-required confirmation roles."""
    category = resolve_category(exeat)
    if category is None or not exeat.pk:
        return []

    confirmations = []
    for confirmation_type in category.required_confirmation_roles:
        confirmation_type = str(confirmation_type or "").strip().lower()
        if not confirmation_type:
            continue
        confirmation, _created = exeat.confirmations.get_or_create(
            confirmation_type=confirmation_type,
            defaults={"requested_role": confirmation_type},
        )
        confirmations.append(confirmation)
    return confirmations


def _legacy_category_code(exeat_type):
    mapping = {
        "Medical": "medical",
        "Town": "town",
        "Weekend": "weekend",
        "Emergency": "emergency",
        "Vacation": "vacation",
    }
    return mapping.get(exeat_type, "other")


def resolve_category(exeat):
    if exeat.category_id:
        return exeat.category

    from core.models import ExeatCategory

    code = _legacy_category_code(exeat.exeat_type)
    category = ExeatCategory.objects.filter(code=code, is_active=True).first()
    if category is None:
        category = ExeatCategory.objects.filter(
            legacy_exeat_type=exeat.exeat_type,
            is_active=True,
        ).first()
    return category


def active_periods():
    """Return the current year's calendar periods, in the order they are shown."""
    return list(
        AcademicPeriod.objects.filter(
            is_active=True, academic_year__is_current=True
        ).order_by("start_date", "name")
    )


def _period_applies(period, exeat, *, departure_date, return_date, level):
    if period.start_date > return_date or period.end_date < departure_date:
        return False
    if (
        exeat.academic_term_id
        and period.academic_term_id
        # A request that was just made may still hold its term as text.
        and str(period.academic_term_id) != str(exeat.academic_term_id)
    ):
        return False
    return not level or period.applies_to_level in ("ALL", level)


def evaluate_exeat_policy(exeat, *, periods=None):
    """Return a structured policy result for one exeat request.

    Pass ``active_periods()`` as ``periods`` when checking several requests, so
    the calendar is read once.
    """
    category = resolve_category(exeat)
    departure = exeat.expected_departure
    expected_return = exeat.expected_return

    if departure is None or expected_return is None:
        return {
            "allowed": False,
            "status": "pending_schedule",
            "reason": "Departure and return times are required.",
            "conflicts": [],
            "required_confirmations": [],
            "category": category.code if category else None,
        }

    zone = timezone.get_current_timezone()
    departure_local = (
        timezone.make_aware(departure, zone)
        if timezone.is_naive(departure)
        else timezone.localtime(departure, zone)
    )
    return_local = (
        timezone.make_aware(expected_return, zone)
        if timezone.is_naive(expected_return)
        else timezone.localtime(expected_return, zone)
    )
    departure_date = departure_local.date()
    return_date = return_local.date()
    student_level = getattr(getattr(exeat, "student", None), "level", None)
    if periods is None:
        periods = active_periods()

    conflicts = []
    has_restricted_conflict = False
    for period in periods:
        if not _period_applies(
            period,
            exeat,
            departure_date=departure_date,
            return_date=return_date,
            level=student_level,
        ):
            continue
        if period.period_type in {
            AcademicPeriod.PeriodType.TERM,
            AcademicPeriod.PeriodType.SEMESTER,
        }:
            continue
        conflicts.append(
            {
                "id": str(period.pk),
                "name": period.name,
                "period_type": period.period_type,
                "period_type_display": period.get_period_type_display(),
                "start_date": period.start_date.isoformat(),
                "end_date": period.end_date.isoformat(),
            }
        )
        if period.period_type != AcademicPeriod.PeriodType.MID_TERM_BREAK:
            has_restricted_conflict = True

    required_confirmations = (
        list(category.required_confirmation_roles) if category else []
    )
    if category and category.maximum_duration_hours:
        duration_hours = (expected_return - departure).total_seconds() / 3600
        if duration_hours > category.maximum_duration_hours:
            return {
                "allowed": False,
                "status": "blocked",
                "reason": (
                    f"This category allows a maximum duration of "
                    f"{category.maximum_duration_hours} hours."
                ),
                "conflicts": conflicts,
                "required_confirmations": required_confirmations,
                "category": category.code,
            }

    if not has_restricted_conflict:
        status = "allowed"
        allowed = True
        reason = (
            "The schedule does not conflict with a restricted academic period."
        )
        if any(
            conflict["period_type"] == AcademicPeriod.PeriodType.MID_TERM_BREAK
            for conflict in conflicts
        ):
            reason = "The schedule falls within an official mid-term break."
    elif category and category.allows_restricted_override:
        status = "exception_required"
        allowed = False
        reason = "The schedule conflicts with a restricted period and needs an authorized exception."
    else:
        status = "blocked"
        allowed = False
        reason = "This exeat category is blocked during the conflicting restricted period."

    missing_confirmations = []
    for confirmation_type in required_confirmations:
        is_confirmed = exeat.confirmations.filter(
            confirmation_type=confirmation_type,
            status=ExeatConfirmation.Status.CONFIRMED,
        ).exists() if exeat.pk else False
        if not is_confirmed:
            missing_confirmations.append(confirmation_type)
    if status == "exception_required" and missing_confirmations:
        status = "exception_required"
        reason += " Required confirmations are still pending."

    if (
        status == "exception_required"
        and (exeat.policy_override_reason or "").strip()
        and not missing_confirmations
    ):
        status = "allowed_with_override"
        allowed = True
        reason = "The restricted-period exception is authorized with a recorded reason."

    guardian_consent_required = bool(category and category.guardian_consent_required)
    online_consent_available = (
        has_online_consent_channel(exeat) if guardian_consent_required else False
    )
    missing_guardian_consent = bool(
        guardian_consent_required
        and online_consent_available
        and exeat.guardian_decision != Exeat.GuardianDecision.APPROVED
    )
    guardian_consent_waived_channels_disabled = bool(
        guardian_consent_required
        and not online_consent_available
        and not exeat.guardian_decision
    )

    result = {
        "allowed": allowed,
        "status": status,
        "reason": reason,
        "conflicts": conflicts,
        "required_confirmations": required_confirmations,
        "missing_confirmations": missing_confirmations,
        "category": category.code if category else None,
        "guardian_consent_required": guardian_consent_required,
        "online_consent_channel_available": online_consent_available,
        "missing_guardian_consent": missing_guardian_consent,
        "guardian_consent_waived_channels_disabled": guardian_consent_waived_channels_disabled,
    }
    return result
