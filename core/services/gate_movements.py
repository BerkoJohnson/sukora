"""Serialized gate movement recording for approved exeat passes."""

from datetime import datetime, time as dt_time, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from core.models import Exeat, ExeatMovement, ExeatReconciliation, SMSDelivery
from core.services.exeat_times import (
    gate_departure_available_at,
    gate_night_window_message,
    in_allowed_exeat_window,
)


def log_gate_scan(
    *,
    raw_query,
    officer=None,
    student=None,
    exeat=None,
    scan_result=None,
    gate_station="Main Gate",
):
    """
    Persist an entry in GateScanLog for auditing and repeat-scan detection.
    """
    from core.models import GateScanLog

    if not raw_query:
        return None
    if scan_result is None:
        scan_result = GateScanLog.ScanResult.INVALID_OR_NOT_FOUND
    actor = (
        officer
        if (officer and getattr(officer, "is_authenticated", False))
        else None
    )
    return GateScanLog.objects.create(
        officer=actor,
        student=student,
        exeat=exeat,
        raw_query=str(raw_query).strip()[:255],
        scan_result=scan_result,
        gate_station=gate_station or "Main Gate",
    )


def get_student_last_exeat_summary(student):
    """
    Return the most recent Exeat pass and movement status for a student.
    Useful when a repeat scan occurs and there is no active pass awaiting departure.
    """
    if student is None:
        return None
    return (
        Exeat.objects.filter(
            student=student,
            status=Exeat.Status.APPROVED,
        )
        .select_related(
            "student",
            "student__house",
            "student__dormitory",
            "student__programme",
            "student__class_group",
            "student__guardian",
            "movement",
        )
        .order_by("-expected_departure", "-created_at")
        .first()
    )


def local_date_range_bounds(start_date, end_date=None):
    """Return inclusive-start, exclusive-end timestamps for local date filtering."""
    end_date = end_date or start_date
    start_dt = datetime.combine(start_date, dt_time.min)
    end_dt = datetime.combine(end_date + timedelta(days=1), dt_time.min)
    if timezone.is_naive(start_dt) and settings.USE_TZ:
        tz = timezone.get_current_timezone()
        start_dt = timezone.make_aware(start_dt, tz)
        end_dt = timezone.make_aware(end_dt, tz)
    return start_dt, end_dt


def get_gate_officer_personal_stats(officer, academic_year=None):
    """
    Retrieve personal metrics for a gate officer over the given academic year
    (or overall if no year specified).
    """
    officer_name = officer.get_full_name() or officer.username
    departure_q = Q(departure_recorded_by_user=officer) | Q(
        departure_recorded_by=officer_name
    )
    return_q = Q(return_recorded_by_user=officer) | Q(
        return_recorded_by=officer_name
    )

    if academic_year:
        start_dt, end_dt = local_date_range_bounds(
            academic_year.start_date, academic_year.end_date
        )
        dep_filter = departure_q & Q(
            actual_departure__gte=start_dt, actual_departure__lt=end_dt
        )
        ret_filter = return_q & Q(
            actual_return__gte=start_dt, actual_return__lt=end_dt
        )
    else:
        dep_filter = departure_q & Q(actual_departure__isnull=False)
        ret_filter = return_q & Q(actual_return__isnull=False)

    scoped_movements = ExeatMovement.objects.filter(dep_filter | ret_filter)
    counts = scoped_movements.aggregate(
        departures_count=Count("id", filter=dep_filter),
        returns_count=Count("id", filter=ret_filter),
        total_movements=Count("id"),
    )
    movements = scoped_movements.select_related(
        "exeat", "exeat__student", "exeat__student__house"
    ).order_by("-updated_at")

    return {
        "departures_count": counts["departures_count"] or 0,
        "returns_count": counts["returns_count"] or 0,
        "total_movements": counts["total_movements"] or 0,
        "movements": movements,
    }


PASS_EXPIRED_MESSAGE = "Pass expired. Ask the housemaster to reschedule it."


class HandoverRequired(ValueError):
    """The departure can be recorded once someone says who is collecting."""


@transaction.atomic
def record_gate_departure(
    exeat,
    *,
    actor,
    recorded_by,
    at=None,
    reconcile_roll_calls=True,
    handover=None,
    require_handover=False,
):
    """Record one departure without allowing a concurrent request to replace it.

    ``handover`` says who took the child (D46). The website requires it; the
    mobile app may still leave it out.
    """
    at = at or timezone.now()
    locked_exeat = Exeat.objects.select_for_update().get(pk=exeat.pk)
    if locked_exeat.status != Exeat.Status.APPROVED:
        raise ValueError("Only approved exeats can have gate departure logged.")
    if ExeatReconciliation.objects.filter(exeat=locked_exeat).exists():
        raise ValueError("This pass has already been reconciled.")
    if at < gate_departure_available_at(locked_exeat):
        raise ValueError(
            "Gate departure cannot be logged before the scheduled departure time "
            "minus the allowed grace period."
        )
    if not locked_exeat.is_emergency_override and not in_allowed_exeat_window(at):
        raise ValueError(gate_night_window_message())

    movement, _ = ExeatMovement.objects.get_or_create(exeat=locked_exeat)
    movement = ExeatMovement.objects.select_for_update().get(pk=movement.pk)
    if movement.actual_departure is not None:
        return movement, False, 0
    # Checked after an existing departure so a student who is already out is
    # reported as departed. An emergency override does not extend the pass.
    if at >= locked_exeat.expected_return:
        raise ValueError(PASS_EXPIRED_MESSAGE)
    # Asked last, so a pass that cannot be used says why instead.
    if require_handover and handover is None:
        raise HandoverRequired(
            f"Say who is collecting {locked_exeat.student.full_name}."
        )

    if handover is not None:
        movement.handover_kind = handover.kind
        movement.collector_name = handover.name
        movement.collector_relationship = handover.relationship
        movement.collector_phone = handover.phone
        movement.handover_note = handover.note
    movement.actual_departure = at
    movement.departure_recorded_by = recorded_by
    movement.departure_recorded_by_user = actor
    movement.save()

    reconciled_count = 0
    if reconcile_roll_calls:
        from core.services.roll_call import reconcile_gate_departure_with_roll_calls

        reconciled_count = reconcile_gate_departure_with_roll_calls(
            locked_exeat,
            movement,
        )
    return movement, True, reconciled_count


@transaction.atomic
def reconcile_exeat(
    exeat,
    *,
    outcome,
    actual_departure=None,
    actual_return=None,
    reason,
    actor,
):
    """Reconcile a missed movement while serializing against gate actions."""
    locked_exeat = Exeat.objects.select_for_update(of=("self",)).get(pk=exeat.pk)
    if locked_exeat.status != Exeat.Status.APPROVED:
        raise ValueError("Only approved exeat passes can be reconciled.")
    if timezone.now() < locked_exeat.expected_departure:
        raise ValueError(
            "A pass can only be reconciled after its scheduled departure time."
        )
    if ExeatReconciliation.objects.filter(exeat=locked_exeat).exists():
        raise ValueError("This pass has already been reconciled.")

    movement = ExeatMovement.objects.filter(exeat=locked_exeat).first()
    if movement and (movement.actual_departure or movement.actual_return):
        raise ValueError(
            "This pass already has gate movement records and cannot be reconciled."
        )

    reconciliation = ExeatReconciliation(
        exeat=locked_exeat,
        outcome=outcome,
        actual_departure=actual_departure,
        actual_return=actual_return,
        reason=reason,
        reconciled_by=actor,
    )
    reconciliation.save()

    from core.services.late_returns import open_late_return_incident
    from core.services.sms import enqueue_exeat_event_sms

    if outcome == ExeatReconciliation.Outcome.STUDENT_OUT:
        from core.services.roll_call import reconcile_gate_departure_with_roll_calls

        reconcile_gate_departure_with_roll_calls(
            locked_exeat,
            departed_at=reconciliation.actual_departure or timezone.now(),
            source_label="Exeat reconciliation (Student Out)",
        )
        open_late_return_incident(
            locked_exeat, detected_at=timezone.now(), source="reconciliation"
        )
        enqueue_exeat_event_sms(
            locked_exeat, SMSDelivery.EventType.DEPARTURE
        )
    elif outcome == ExeatReconciliation.Outcome.RETURNED:
        open_late_return_incident(
            locked_exeat,
            actual_return=reconciliation.actual_return,
            source="reconciliation",
        )
        enqueue_exeat_event_sms(locked_exeat, SMSDelivery.EventType.RETURN)
    return reconciliation


@transaction.atomic
def record_gate_return(exeat, *, actor, recorded_by, at=None):
    """Record one return, serializing both movement and reconciliation records."""
    at = at or timezone.now()
    locked_exeat = Exeat.objects.select_for_update().get(pk=exeat.pk)
    if locked_exeat.status != Exeat.Status.APPROVED:
        raise ValueError("Only approved exeats can have gate return logged.")

    if ExeatReconciliation.objects.filter(
        exeat=locked_exeat,
        outcome=ExeatReconciliation.Outcome.UNUSED,
    ).exists():
        raise ValueError("Cannot log return for a pass declared unused.")

    reconciliation = (
        ExeatReconciliation.objects.select_for_update()
        .filter(
            exeat=locked_exeat,
            outcome__in=(
                ExeatReconciliation.Outcome.STUDENT_OUT,
                ExeatReconciliation.Outcome.RETURNED,
            ),
        )
        .first()
    )
    if reconciliation is not None:
        if reconciliation.actual_return is not None:
            return reconciliation, False
        reconciliation.actual_return = at
        reconciliation.outcome = ExeatReconciliation.Outcome.RETURNED
        reconciliation.return_recorded_by = actor
        reconciliation.save()
        from core.services.roll_call import reconcile_exeat_return_with_roll_calls

        reconcile_exeat_return_with_roll_calls(locked_exeat, returned_at=at)
        return reconciliation, True

    movement = (
        ExeatMovement.objects.select_for_update()
        .filter(exeat=locked_exeat)
        .first()
    )
    if movement is None or movement.actual_departure is None:
        return None, False
    if movement.actual_return is not None:
        return movement, False

    movement.actual_return = at
    movement.return_recorded_by = recorded_by
    movement.return_recorded_by_user = actor
    movement.save()
    from core.services.roll_call import reconcile_exeat_return_with_roll_calls

    reconcile_exeat_return_with_roll_calls(locked_exeat, returned_at=at)
    return movement, True
