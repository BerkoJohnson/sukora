"""The PTA's reports. None of these functions returns a student's name."""

from dataclasses import dataclass
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import AcademicYear

from ..models import (
    DecisionStatus,
    PaymentMethod,
    PtaCheck,
    PtaDue,
    PtaProject,
    PtaReceipt,
    PtaRequest,
    PtaSharedSummary,
    PtaTransfer,
)
from .money import (
    ZERO,
    balances,
    in_period,
    live_receipts,
    live_refunds,
    live_spending,
    open_books,
    require_chairman,
    squeeze,
    total,
    with_payments,
)
from .officers import display_name, record_event

Kind = PtaReceipt.Kind


@dataclass(frozen=True)
class Period:
    start: date
    end: date


def default_period():
    """The current school year so far, or this calendar year without one."""
    today = timezone.localdate()
    year = AcademicYear.objects.filter(is_current=True).first()
    start = year.start_date if year and year.start_date <= today else None
    return Period(start or today.replace(month=1, day=1), today)


def _count(rows):
    """Add up a group of charges that ``with_payments`` has been through."""
    counts = {"paid": 0, "part": 0, "none": 0, "excused": 0}
    asked = collected = ZERO
    for charge in rows:
        collected += charge.paid
        # An excused student is no longer expected to pay anything more.
        asked += charge.paid if charge.is_excused else charge.amount
        if charge.is_excused:
            counts["excused"] += 1
        elif not charge.left:
            counts["paid"] += 1
        elif charge.paid > 0:
            counts["part"] += 1
        else:
            counts["none"] += 1
    return {
        "asked": asked,
        "collected": collected,
        "left": asked - collected,
        "percent": int(collected * 100 / asked) if asked else 0,
        "students": len(rows),
        **counts,
    }


def due_progress(due, until=None):
    charges = due.charges.only("amount", "excused_at")
    if until:
        charges = charges.filter(created_at__date__lte=until)
    return _count(with_payments(charges, until))


def class_progress(due):
    """Return one row for each class, and one total for each form."""
    classes, forms = {}, {}
    for charge in with_payments(due.charges.all()):
        form = charge.form_name or "No form"
        classes.setdefault((form, charge.class_name or "No class"), []).append(charge)
        forms.setdefault(form, []).append(charge)
    return {
        "classes": [
            {"form": form, "name": name, **_count(rows)}
            for (form, name), rows in sorted(classes.items())
        ],
        "forms": [{"name": name, **_count(rows)} for name, rows in sorted(forms.items())],
    }


def project_progress(until=None):
    """What each project raised and spent, from the start until a day."""
    rows = []
    for project in PtaProject.objects.all():
        raised = total(
            in_period(live_receipts(), "paid_on", end=until).filter(project=project)
        ) - total(
            in_period(live_refunds(), "refunded_on", end=until).filter(
                receipt__project=project
            )
        )
        spent = total(
            in_period(live_spending(), "spent_on", end=until).filter(project=project)
        )
        rows.append(
            {
                "id": project.pk,
                "name": project.name,
                "description": project.description,
                "finished": bool(project.finished_on),
                "budget": project.budget,
                "raised": raised,
                "spent": spent,
                "left": raised - spent,
                "over_budget": bool(project.budget and spent > project.budget),
                "percent": (
                    min(int(raised * 100 / project.budget), 100)
                    if project.budget and raised > 0
                    else 0
                ),
            }
        )
    return rows


def mode_totals(period):
    """Money in and out for cash, mobile money and the bank."""
    dates = {"start": period.start, "end": period.end}
    held = balances(until=period.end)
    before = balances(until=period.start - timedelta(days=1))
    rows = []
    for method, label in PaymentMethod.choices:
        received = in_period(live_receipts(), "paid_on", **dates).filter(method=method)
        moved = in_period(PtaTransfer.objects.all(), "moved_on", **dates)
        rows.append(
            {
                "method": label,
                "dues": total(received.filter(kind=Kind.DUES)),
                "donations": total(received.filter(kind=Kind.DONATION)),
                "opening": before[method]
                + total(received.filter(kind=Kind.OPENING)),
                "refunds": total(
                    in_period(live_refunds(), "refunded_on", **dates).filter(
                        method=method
                    )
                ),
                "spending": total(
                    in_period(live_spending(), "spent_on", **dates).filter(method=method)
                ),
                "moved_in": total(moved.filter(to_method=method)),
                "moved_out": total(moved.filter(from_method=method)),
                "held": held[method],
            }
        )
    return rows


def summary(period):
    """Everything on the meeting summary, and on the page shared with the school."""
    dates = {"start": period.start, "end": period.end}
    received = in_period(live_receipts(), "paid_on", **dates)
    refunds = total(in_period(live_refunds(), "refunded_on", **dates))
    spending = in_period(live_spending(), "spent_on", **dates)
    money_in = total(received)
    money_out = total(spending)
    # Money brought forward was already there, so it is not income.
    opening = total(received.filter(kind=Kind.OPENING))
    before = (
        total(live_receipts().filter(paid_on__lt=period.start))
        - total(live_refunds().filter(refunded_on__lt=period.start))
        - total(live_spending().filter(spent_on__lt=period.start))
    )
    # A closed due stays on the report while money came in for it, so old dues do
    # not pile up on every report.
    paid_dues = received.filter(kind=Kind.DUES).order_by().values("charge__due")
    dues = PtaDue.objects.filter(
        Q(status=PtaDue.Status.OPEN)
        | Q(status=PtaDue.Status.CLOSED, pk__in=paid_dues),
        decided_at__date__lte=period.end,
    )
    return {
        "opening": before + opening,
        "dues": total(received.filter(kind=Kind.DUES)),
        "donations": total(received.filter(kind=Kind.DONATION)),
        "refunds": refunds,
        "spending": money_out,
        "closing": before + money_in - refunds - money_out,
        "places": [
            {"name": PaymentMethod(method).label, "amount": amount}
            for method, amount in balances(until=period.end).items()
        ],
        "dues_progress": [
            {"title": due.title, "amount": due.amount, **due_progress(due, period.end)}
            for due in dues
        ],
        "projects": [
            {key: value for key, value in row.items() if key != "id"}
            for row in project_progress(period.end)
        ],
        "spending_list": [
            {
                "number": item.number,
                "day": item.spent_on,
                "purpose": item.purpose,
                "amount": item.amount,
            }
            for item in spending.order_by("spent_on", "created_at")
        ],
    }


def year_records(period):
    """The full lists an auditor needs beside the summary."""
    dates = {"start": period.start, "end": period.end}
    return {
        "receipts": in_period(
            PtaReceipt.objects.select_related("charge__due", "project"),
            "paid_on",
            **dates,
        ).order_by("paid_on", "number"),
        "spending": in_period(live_spending(), "spent_on", **dates)
        .select_related("project")
        .order_by("spent_on", "number"),
        "corrections": PtaRequest.objects.filter(
            status=DecisionStatus.APPROVED,
            decided_at__date__range=(period.start, period.end),
        )
        .select_related("receipt", "spending", "charge__due")
        .order_by("decided_at"),
        "transfers": in_period(PtaTransfer.objects.all(), "moved_on", **dates).order_by(
            "moved_on"
        ),
        "checks": in_period(PtaCheck.objects.all(), "checked_on", **dates).order_by(
            "checked_on"
        ),
    }


# --- Sharing with the school ------------------------------------------------


@transaction.atomic
def share_summary(period, *, chairman, title, message=""):
    """Save today's figures for the school. Later changes do not reach them."""
    require_chairman(chairman)
    open_books()
    if period.start > period.end:
        raise ValidationError({"date_to": "Choose an end date after the start date."})
    shared = PtaSharedSummary.objects.create(
        title=squeeze(title),
        date_from=period.start,
        date_to=period.end,
        message=(message or "").strip(),
        figures=summary(period),
        shared_by=chairman.user,
        shared_by_name=display_name(chairman.user),
    )
    record_event(chairman.user, f"{shared.title} was shared with the school.")
    return shared


def shared_figures(shared):
    """Return saved figures, with the dates turned back into dates."""
    return {
        **shared.figures,
        "spending_list": [
            {**item, "day": date.fromisoformat(item["day"])}
            for item in shared.figures["spending_list"]
        ],
    }


@transaction.atomic
def withdraw_summary(shared, *, chairman):
    require_chairman(chairman)
    shared = PtaSharedSummary.objects.select_for_update().get(pk=shared.pk)
    if not shared.withdrawn_at:
        shared.withdrawn_at = timezone.now()
        shared.save(update_fields=["withdrawn_at", "updated_at"])
        record_event(
            chairman.user, f"{shared.title} is no longer shared with the school."
        )
    return shared
