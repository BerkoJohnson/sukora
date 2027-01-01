"""Everything the chairman decides: dues, spending, corrections and pausing."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import (
    DecisionStatus,
    PtaDue,
    PtaProject,
    PtaRequest,
    PtaSpending,
)
from .money import (
    ZERO,
    cedis,
    charge_students,
    clean_amount,
    clean_past_date,
    open_books,
    require_chairman,
    require_funds,
    require_treasurer,
    squeeze,
)
from .officers import display_name, record_event

Kind = PtaRequest.Kind


def _not_own_request(chairman, item):
    """A treasurer who becomes chairman cannot approve what they asked for."""
    if item.requested_by_id and item.requested_by_id == chairman.user_id:
        raise ValidationError(
            "You made this request yourself, so you cannot approve it. Reject it and "
            "ask the treasurer to send it again."
        )


def _require_note(note):
    note = squeeze(note)
    if not note:
        raise ValidationError({"note": "Say why you are rejecting this."})
    return note


def _close(item, *, status, actor, note=""):
    item.status = status
    item.decided_by = actor
    item.decided_by_name = display_name(actor)
    item.decided_at = timezone.now()
    item.decision_note = note
    item.save(
        update_fields=[
            "status",
            "decided_by",
            "decided_by_name",
            "decided_at",
            "decision_note",
            "updated_at",
        ]
    )
    return item


def _pending(model, pk):
    """Read a waiting item again, now that the books are locked."""
    item = model.objects.select_for_update().get(pk=pk)
    if item.status != "pending":
        raise ValidationError("This has already been decided.")
    return item


def waiting_count():
    return (
        PtaDue.objects.filter(status=PtaDue.Status.PENDING).count()
        + PtaSpending.objects.filter(status=DecisionStatus.PENDING).count()
        + PtaRequest.objects.filter(status=DecisionStatus.PENDING).count()
    )


# --- Dues -------------------------------------------------------------------


@transaction.atomic
def propose_due(*, treasurer, title, amount, agreed_on, form_codes=(), project=None,
                agreement_note=""):
    require_treasurer(treasurer)
    open_books()
    amount = clean_amount(amount)
    clean_past_date(agreed_on, "agreed_on")
    due = PtaDue.objects.create(
        title=squeeze(title),
        amount=amount,
        agreed_on=agreed_on,
        form_codes=list(form_codes),
        project=project,
        agreement_note=squeeze(agreement_note),
        requested_by=treasurer.user,
        requested_by_name=display_name(treasurer.user),
    )
    record_event(
        treasurer.user,
        f"{due.title} ({cedis(amount)} for each student) sent to the chairman.",
    )
    return due


@transaction.atomic
def approve_due(due, *, chairman, note=""):
    """Open the due and ask every student it covers."""
    require_chairman(chairman)
    open_books()
    due = _pending(PtaDue, due.pk)
    _not_own_request(chairman, due)
    _close(due, status=PtaDue.Status.OPEN, actor=chairman.user, note=squeeze(note))
    count = charge_students(due)
    if not count:
        raise ValidationError("No enrolled student is in the chosen forms.")
    record_event(
        chairman.user,
        f"{due.title} approved: {cedis(due.amount)} for each of {count} "
        f"student{'' if count == 1 else 's'}.",
    )
    return due


@transaction.atomic
def reject_due(due, *, chairman, note):
    require_chairman(chairman)
    open_books()
    note = _require_note(note)
    due = _close(
        _pending(PtaDue, due.pk),
        status=PtaDue.Status.REJECTED,
        actor=chairman.user,
        note=note,
    )
    record_event(chairman.user, f"{due.title} rejected.")
    return due


@transaction.atomic
def set_due_open(due, is_open, *, chairman):
    """Close a finished due, or open it again."""
    require_chairman(chairman)
    open_books()
    due = PtaDue.objects.select_for_update().get(pk=due.pk)
    wanted = PtaDue.Status.OPEN if is_open else PtaDue.Status.CLOSED
    allowed = PtaDue.Status.CLOSED if is_open else PtaDue.Status.OPEN
    if due.status == wanted:
        return due
    if due.status != allowed:
        raise ValidationError("This due has not been approved.")
    due.status = wanted
    due.save(update_fields=["status", "updated_at"])
    record_event(
        chairman.user, f"{due.title} {'opened again' if is_open else 'closed'}."
    )
    return due


@transaction.atomic
def pause_collection(*, chairman, reason):
    """Stop all dues from today, for example while a court case is decided."""
    require_chairman(chairman)
    books = open_books()
    reason = squeeze(reason)
    if not reason:
        raise ValidationError({"reason": "Say why collection is stopping."})
    if books.paused_on:
        raise ValidationError("Collection is already paused.")
    books.paused_on = timezone.localdate()
    books.pause_reason = reason
    books.save(update_fields=["paused_on", "pause_reason"])
    record_event(chairman.user, f"Dues collection paused: {reason}")
    return books


@transaction.atomic
def resume_collection(*, chairman):
    require_chairman(chairman)
    books = open_books()
    if not books.paused_on:
        return books
    books.paused_on = None
    books.pause_reason = ""
    books.save(update_fields=["paused_on", "pause_reason"])
    record_event(chairman.user, "Dues collection started again.")
    return books


PAYMENT_DETAIL_FIELDS = (
    "momo_network",
    "momo_number",
    "momo_name",
    "bank_name",
    "bank_branch",
    "bank_account_name",
    "bank_account_number",
)


@transaction.atomic
def save_payment_details(*, chairman, name, **details):
    """Change where parents are told to pay. The history shows the new numbers."""
    require_chairman(chairman)
    books = open_books()
    changed = {
        field: squeeze(details.get(field))
        for field in PAYMENT_DETAIL_FIELDS
        if squeeze(details.get(field)) != getattr(books, field)
    }
    name = squeeze(name)
    if not changed and name == books.name:
        return books
    for field, value in changed.items():
        setattr(books, field, value)
    books.name = name
    books.save(update_fields=["name", *changed])
    if changed:
        summary = (
            f"How to pay changed. Mobile money: {books.momo_number or 'none'}. "
            f"Bank account: {books.bank_account_number or 'none'}."
        )
    else:
        summary = "The PTA's name was changed."
    record_event(chairman.user, summary)
    return books


@transaction.atomic
def save_project(project, *, chairman, name, description="", budget=None,
                 is_finished=False):
    require_chairman(chairman)
    open_books()
    name = squeeze(name)
    same_name = PtaProject.objects.filter(name__iexact=name)
    if project:
        same_name = same_name.exclude(pk=project.pk)
    if same_name.exists():
        raise ValidationError({"name": "There is already a project with this name."})
    is_new = project is None
    project = project or PtaProject()
    project.name = name
    project.description = squeeze(description)
    project.budget = budget
    if not is_finished:
        project.finished_on = None
    elif not project.finished_on:
        project.finished_on = timezone.localdate()
    project.save()
    record_event(
        chairman.user,
        f"Project {name} {'added' if is_new else 'changed'}. "
        f"Budget: {cedis(budget) if budget else 'not set'}."
        f"{' Finished.' if is_finished else ''}",
    )
    return project


# --- Spending ---------------------------------------------------------------


@transaction.atomic
def record_spending(*, treasurer, purpose, paid_to, amount, method, spent_on,
                    submission_key, project=None, reference="", photo=None):
    require_treasurer(treasurer)
    books = open_books()
    existing = PtaSpending.objects.filter(submission_key=submission_key).first()
    if existing:
        return existing
    amount = clean_amount(amount)
    clean_past_date(spent_on, "spent_on")
    books.last_voucher += 1
    books.save(update_fields=["last_voucher"])
    spending = PtaSpending.objects.create(
        number=f"SP-{books.last_voucher:06d}",
        purpose=squeeze(purpose),
        paid_to=squeeze(paid_to),
        amount=amount,
        method=method,
        reference=squeeze(reference),
        spent_on=spent_on,
        project=project,
        photo=photo or "",
        submission_key=submission_key,
        requested_by=treasurer.user,
        requested_by_name=display_name(treasurer.user),
    )
    record_event(
        treasurer.user,
        f"Spending {spending.number} sent to the chairman: {cedis(amount)} for "
        f"{spending.purpose}.",
    )
    return spending


@transaction.atomic
def decide_spending(spending, *, chairman, approve, note=""):
    require_chairman(chairman)
    open_books()
    spending = _pending(PtaSpending, spending.pk)
    if approve:
        _not_own_request(chairman, spending)
        require_funds(spending.method, spending.amount)
        note, status = squeeze(note), DecisionStatus.APPROVED
    else:
        note, status = _require_note(note), DecisionStatus.REJECTED
    _close(spending, status=status, actor=chairman.user, note=note)
    record_event(
        chairman.user,
        f"Spending {spending.number} {status.label.lower()}: "
        f"{cedis(spending.amount)}.",
    )
    return spending


@transaction.atomic
def withdraw(item, *, treasurer):
    """Take back spending or a request the chairman has not decided."""
    require_treasurer(treasurer)
    open_books()
    item = _close(
        _pending(type(item), item.pk),
        status=DecisionStatus.CANCELLED,
        actor=treasurer.user,
    )
    what = (
        f"Spending {item.number}"
        if isinstance(item, PtaSpending)
        else item.get_kind_display()
    )
    record_event(treasurer.user, f"{what} withdrawn by the treasurer.")
    return item


# --- Corrections ------------------------------------------------------------


def _waiting_for(**target):
    return PtaRequest.objects.filter(status=DecisionStatus.PENDING, **target)


def _check_request(request):
    """Check a correction against the records as they stand now."""
    receipt, charge, spending = request.receipt, request.charge, request.spending
    others = PtaRequest.objects.exclude(pk=request.pk)
    if request.kind in (Kind.REVERSE_RECEIPT, Kind.REFUND):
        if receipt.reversed_at:
            raise ValidationError("This receipt has already been reversed.")
        refunds = others.filter(
            receipt=receipt,
            kind=Kind.REFUND,
            status__in=(DecisionStatus.PENDING, DecisionStatus.APPROVED),
        )
        returned = sum(refunds.values_list("amount", flat=True), ZERO)
        if request.kind == Kind.REVERSE_RECEIPT and returned:
            raise ValidationError(
                "Part of this receipt has been refunded, so it cannot be reversed."
            )
        if request.kind == Kind.REFUND and request.amount > receipt.amount - returned:
            raise ValidationError(
                {
                    "amount": (
                        f"Only {cedis(receipt.amount - returned)} of this receipt can "
                        "be refunded."
                    )
                }
            )
    elif request.kind == Kind.EXCUSE:
        if charge.excused_at:
            raise ValidationError("This student is already excused.")
    elif not spending.counts:
        raise ValidationError("This spending is not counted, so it cannot be reversed.")


@transaction.atomic
def request_correction(kind, *, treasurer, reason, receipt=None, charge=None,
                       spending=None, amount=None, method=""):
    """Ask the chairman to put something right."""
    require_treasurer(treasurer)
    open_books()
    reason = squeeze(reason)
    if not reason:
        raise ValidationError({"reason": "Give the reason."})
    target = {"receipt": receipt, "charge": charge, "spending": spending}
    target = {
        name: type(item).objects.get(pk=item.pk) for name, item in target.items() if item
    }
    if kind != Kind.REFUND:
        amount, method = next(iter(target.values())).amount, ""
        if _waiting_for(**target).exists():
            raise ValidationError("A request about this is already waiting.")
    elif _waiting_for(kind=Kind.REVERSE_RECEIPT, **target).exists():
        raise ValidationError("A request to reverse this receipt is already waiting.")
    request = PtaRequest(
        kind=kind,
        amount=clean_amount(amount),
        method=method,
        reason=reason,
        requested_by=treasurer.user,
        requested_by_name=display_name(treasurer.user),
        **target,
    )
    _check_request(request)
    request.save()
    record_event(
        treasurer.user, f"{_describe(request)} sent to the chairman."
    )
    return request


def _describe(request):
    if request.kind == Kind.REFUND:
        return f"Refund of {cedis(request.amount)} on {request.receipt.number}"
    if request.kind == Kind.REVERSE_RECEIPT:
        return f"Reversal of receipt {request.receipt.number}"
    if request.kind == Kind.REVERSE_SPENDING:
        return f"Reversal of spending {request.spending.number}"
    return f"Excusing one student from {request.charge.due.title}"


def _mark(item, field):
    setattr(item, field, timezone.now())
    item.save(update_fields=[field, "updated_at"])


@transaction.atomic
def decide_request(request, *, chairman, approve, note=""):
    require_chairman(chairman)
    open_books()
    request = _pending(PtaRequest, request.pk)
    if not approve:
        note = _require_note(note)
        _close(
            request, status=DecisionStatus.REJECTED, actor=chairman.user, note=note
        )
        record_event(chairman.user, f"{_describe(request)} rejected.")
        return request
    _not_own_request(chairman, request)
    _check_request(request)
    if request.kind == Kind.REFUND:
        require_funds(request.method, request.amount)
        request.refunded_on = timezone.localdate()
        request.save(update_fields=["refunded_on", "updated_at"])
    elif request.kind == Kind.REVERSE_RECEIPT:
        _mark(request.receipt, "reversed_at")
    elif request.kind == Kind.REVERSE_SPENDING:
        _mark(request.spending, "reversed_at")
    else:
        _mark(request.charge, "excused_at")
    _close(
        request,
        status=DecisionStatus.APPROVED,
        actor=chairman.user,
        note=squeeze(note),
    )
    record_event(chairman.user, f"{_describe(request)} approved.")
    return request
