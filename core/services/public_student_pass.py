"""Shared public-card movement status for guardian and gate QR scans."""
from typing import NamedTuple

from django.db.models import Q
from django.utils import timezone

from core.models import Exeat, ExeatMovement, ExeatReconciliation


class PublicPassState(NamedTuple):
    """What the public may learn about a student's open pass."""

    exeat: Exeat | None
    departure_recorded: bool
    pass_expired: bool

    @property
    def movement_authorized(self):
        return self.departure_recorded and not self.pass_expired


def public_student_pass_state(student):
    """Return the open approved pass, its departure, and whether it has expired.

    A pass stays open after its return time while the student is still out, so
    that concern reports attach to it, but it no longer authorizes movement.
    """
    now = timezone.now()
    active_exeat = (
        student.exeats.filter(status=Exeat.Status.APPROVED)
        .filter(
            Q(
                expected_departure__lte=now,
                expected_return__gt=now,
            )
            | Q(
                movement__actual_departure__isnull=False,
                movement__actual_return__isnull=True,
            )
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            )
        )
        .exclude(movement__actual_return__isnull=False)
        .exclude(
            reconciliation__outcome__in=(
                ExeatReconciliation.Outcome.UNUSED,
                ExeatReconciliation.Outcome.RETURNED,
            )
        )
        .order_by("-expected_departure", "-created_at", "-pk")
        .first()
    )
    departure_recorded = bool(
        (
            active_exeat
            and ExeatMovement.objects.filter(
                exeat=active_exeat,
                actual_departure__isnull=False,
            ).exists()
        )
        or (
            active_exeat
            and ExeatReconciliation.objects.filter(
                exeat=active_exeat,
                outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            ).exists()
        )
    )
    return PublicPassState(
        exeat=active_exeat,
        departure_recorded=departure_recorded,
        pass_expired=active_exeat is not None and active_exeat.expected_return <= now,
    )
