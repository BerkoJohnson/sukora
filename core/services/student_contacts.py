"""Who the school may call and hand a child to, and who it must not.

A student's main and second guardian stay on ``Student`` and are the only
people the school's messages go to. ``StudentContact`` adds what is known about
each person for one child, and holds the other contacts. A blocked person is
taken off ``Student`` and kept off it, which is what stops messages about that
child reaching them.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from core.models import (
    AuditEvent,
    ExeatMovement,
    Guardian,
    ParentConversation,
    SMSDelivery,
    Student,
    StudentContact,
    WhatsAppDelivery,
)
from core.services.sms import normalize_phone_number

COLLECTION = StudentContact.Collection
HISTORY_PREFIX = "student_contact_"

BLOCKED_NOTICE = "Must not collect. Call the office."
BLOCKED_VISITOR_MESSAGE = (
    "This person must not visit or collect this child. Call the office."
)
BLOCKED_GUARDIAN_MESSAGE = (
    "This person must not be contacted about this child. Ask an administrator."
)
DIFFERENT_NAME_MESSAGE = "This phone number is already linked to a different person."
BLOCKED_COLLECTOR_MESSAGE = (
    "This person must not collect this child. Call the office."
)
REFUSED_COLLECTOR_MESSAGE = (
    "This person is recorded as not allowed to collect this child. Call the office."
)

HANDOVER_ALONE = "alone"
HANDOVER_OTHER = "other"
HANDOVER_CONTACT_PREFIX = "contact:"


@dataclass(frozen=True)
class ContactEntry:
    """One person shown for one child, with or without a saved row."""

    guardian: Guardian
    row: StudentContact | None
    is_main: bool = False
    is_second: bool = False

    @property
    def is_extra(self):
        return not (self.is_main or self.is_second)

    @property
    def role(self):
        if self.is_main:
            return "Main guardian"
        return "Second guardian" if self.is_second else "Other contact"

    @property
    def relationship(self):
        label = self.row.get_relationship_display() if self.row else ""
        return label or "Not recorded"

    @property
    def is_blocked(self):
        return bool(self.row and self.row.is_blocked)

    @property
    def can_collect(self):
        return self.row.can_collect if self.row else COLLECTION.UNCONFIRMED

    @property
    def collection_label(self):
        if self.is_blocked:
            return BLOCKED_NOTICE
        return {
            COLLECTION.YES: "May collect",
            COLLECTION.NO: "May not collect",
        }.get(self.can_collect, "Not confirmed")

    @property
    def emergency_order(self):
        return self.row.emergency_order if self.row else None

    @property
    def phone_is_checked(self):
        return bool(self.row and self.row.phone_is_checked)


def _same_name(first, second):
    return " ".join((first or "").split()).casefold() == " ".join(
        (second or "").split()
    ).casefold()


def _numbers(phones):
    return {number for number in map(normalize_phone_number, phones) if number}


def _guardian_numbers(guardian):
    return _numbers((guardian.phone_number, guardian.alt_phone_number))


def _is_same_person(guardian, *, guardian_id=None, name="", phones=()):
    return bool(
        (guardian_id and guardian.pk == guardian_id)
        or (name and _same_name(guardian.full_name, name))
        or _guardian_numbers(guardian) & _numbers(phones)
    )


def _match(rows, **person):
    return next((row for row in rows if _is_same_person(row.guardian, **person)), None)


def _blocked_rows(student_id):
    return StudentContact.objects.filter(
        student_id=student_id, is_blocked=True
    ).select_related("guardian")


def blocked_match(student_id, *, guardian_id=None, name="", phones=()):
    """The blocked person these details belong to, or ``None``.

    A name or a phone number is enough: a blocked person may come back with a
    new number, or under another name on a number the school knows.
    """
    return _match(
        _blocked_rows(student_id), guardian_id=guardian_id, name=name, phones=phones
    )


def refuse_blocked_numbers(guardian, phones):
    """Refuse a number for a guardian when it is blocked for one of their children."""
    rows = StudentContact.objects.filter(
        Q(student__guardian=guardian) | Q(student__secondary_guardian=guardian),
        is_blocked=True,
    ).select_related("guardian")
    if _match(rows, phones=phones):
        raise ValidationError(
            "This number belongs to someone who must not be contacted about "
            "this guardian's child."
        )


def _entries(main_id, second_id, guardians, rows):
    by_person = {row.guardian_id: row for row in rows}
    entries = []
    for guardian_id, role in ((main_id, "is_main"), (second_id, "is_second")):
        if guardian_id and guardian_id in guardians:
            entries.append(
                ContactEntry(
                    guardians[guardian_id],
                    by_person.pop(guardian_id, None),
                    **{role: True},
                )
            )
    entries += [ContactEntry(row.guardian, row) for row in by_person.values()]
    # Python keeps equal items in order, so people without a call order stay
    # main guardian first.
    return sorted(
        entries,
        key=lambda entry: (
            entry.is_blocked,
            entry.emergency_order is None,
            entry.emergency_order or 0,
        ),
    )


def contacts_for(students):
    """Return ``{student id: [ContactEntry, ...]}`` in two queries."""
    students = list(students)
    guardians = Guardian.objects.in_bulk(
        {
            guardian_id
            for student in students
            for guardian_id in (student.guardian_id, student.secondary_guardian_id)
            if guardian_id
        }
    )
    rows = {}
    for row in StudentContact.objects.filter(
        student__in=[student.pk for student in students]
    ).select_related("guardian"):
        rows.setdefault(row.student_id, []).append(row)
    return {
        student.pk: _entries(
            student.guardian_id,
            student.secondary_guardian_id,
            guardians,
            rows.get(student.pk, ()),
        )
        for student in students
    }


def contact_list(student):
    return contacts_for([student])[student.pk]


def nobody_may_collect(entries):
    return not any(entry.can_collect == COLLECTION.YES for entry in entries)


def collection_rows(students):
    """Each student with their contacts, for the class and gate lists."""
    students = list(students)
    contacts = contacts_for(students)
    return [
        {
            "student": student,
            "contacts": contacts[student.pk],
            "nobody_may_collect": nobody_may_collect(contacts[student.pk]),
        }
        for student in students
    ]


@dataclass(frozen=True)
class Handover:
    """Who a child left school with."""

    kind: str
    name: str = ""
    relationship: str = ""
    phone: str = ""
    note: str = ""


def handover_options(student):
    """``(who may be offered at the gate, who is blocked)`` for one child."""
    entries = contact_list(student)
    allowed = [
        entry
        for entry in entries
        if not entry.is_blocked and entry.can_collect != COLLECTION.NO
    ]
    return allowed, [entry for entry in entries if entry.is_blocked]


def _refuse_collector(student_id, **person):
    """A block, or a recorded "No", follows the person's name and numbers."""
    if blocked_match(student_id, **person):
        raise ValidationError(BLOCKED_COLLECTOR_MESSAGE)
    refused = StudentContact.objects.filter(
        student_id=student_id, can_collect=COLLECTION.NO
    ).select_related("guardian")
    if _match(refused, **person):
        raise ValidationError(REFUSED_COLLECTOR_MESSAGE)


def _contact_handover(student, guardian_id):
    entry = next(
        (
            entry
            for entry in contact_list(student)
            if str(entry.guardian.pk) == guardian_id
        ),
        None,
    )
    if entry is None:
        raise ValidationError("Choose a person from this child's contacts.")
    guardian = entry.guardian
    _refuse_collector(
        student.pk,
        guardian_id=guardian.pk,
        name=guardian.full_name,
        phones=(guardian.phone_number, guardian.alt_phone_number),
    )
    row = entry.row
    return Handover(
        ExeatMovement.Handover.CONTACT,
        name=guardian.full_name,
        relationship=row.get_relationship_display() if row else "",
        phone=guardian.phone_number or "",
    )


def resolve_handover(student, choice, *, name="", phone="", note=""):
    """Turn what was chosen at the gate into the record of who took the child."""
    choice = str(choice or "").strip()
    if choice == HANDOVER_ALONE:
        return Handover(ExeatMovement.Handover.ALONE)
    if choice.startswith(HANDOVER_CONTACT_PREFIX):
        return _contact_handover(student, choice[len(HANDOVER_CONTACT_PREFIX) :])
    if choice != HANDOVER_OTHER:
        raise ValidationError("Say who is collecting the child.")
    name = " ".join(str(name or "").split())[:200]
    phone = str(phone or "").strip()[:30]
    note = " ".join(str(note or "").split())[:255]
    if not name or not note:
        raise ValidationError(
            "Give the person's name and who at the office approved it."
        )
    _refuse_collector(student.pk, name=name, phones=(phone,))
    return Handover(ExeatMovement.Handover.OTHER, name=name, phone=phone, note=note)


def contact_history(student):
    """Every recorded change to this child's contacts, newest first."""
    return (
        AuditEvent.objects.filter(
            target_type="Student",
            target_id=str(student.pk),
            metadata__event__startswith=HISTORY_PREFIX,
        )
        .select_related("actor")
        # Changes saved together can share a time, so their number decides.
        .order_by("-created_at", F("metadata__number").desc(nulls_last=True))
    )


def _actor_name(actor):
    return (actor.get_full_name() or actor.get_username()) if actor else ""


def _set_guardians(student, main, second):
    """Change the guardians alone, whatever else is out of date on the record."""
    student.guardian = main
    student.secondary_guardian = second
    Student.all_objects.filter(pk=student.pk).update(
        guardian=main, secondary_guardian=second, updated_at=timezone.now()
    )


def _snapshot(row):
    return {
        "name": row.guardian.full_name,
        "phone": row.guardian.phone_number,
        "relationship": row.relationship,
        "can_collect": row.can_collect,
        "emergency_order": row.emergency_order,
        "phone_checked": row.phone_is_checked,
        "blocked": row.is_blocked,
        "blocked_reason": row.blocked_reason,
    }


def _record(student, actor, event, summary, before=None, after=None, **metadata):
    AuditEvent.record(
        actor=actor,
        action=AuditEvent.Action.ADMIN_EDIT,
        summary=summary,
        target_type="Student",
        target_id=student.pk,
        before=before,
        after=after,
        metadata={
            "event": f"{HISTORY_PREFIX}{event}",
            "number": contact_history(student).count() + 1,
            **metadata,
        },
    )


def _lock(student):
    locked = Student.all_objects.select_for_update().get(pk=student.pk)
    if locked.has_left:
        raise ValidationError("This student has left the school.")
    return locked


def _entry(student, guardian_id):
    for entry in contact_list(student):
        if entry.guardian.pk == guardian_id:
            return entry
    raise ValidationError("This person is no longer one of the child's contacts.")


def _row_for(student, entry):
    return entry.row or StudentContact(student=student, guardian=entry.guardian)


def _find_or_create_person(name, phone):
    """Reuse the person who has this name and number, as student forms do."""
    name = " ".join((name or "").split())
    number = normalize_phone_number(phone)
    if not name:
        raise ValidationError({"full_name": "Enter the person's name."})
    if not number:
        raise ValidationError({"phone_number": "Enter a valid phone number."})
    same_number = [
        guardian
        for guardian in Guardian.objects.filter(
            Q(phone_number=number) | Q(alt_phone_number=number)
        )
    ]
    for guardian in same_number:
        if _same_name(guardian.full_name, name):
            return guardian
    if same_number:
        raise ValidationError({"phone_number": DIFFERENT_NAME_MESSAGE})
    guardian = Guardian(full_name=name, phone_number=number)
    guardian.full_clean()
    guardian.save()
    return guardian


def _refuse_blocked(student, guardian):
    if blocked_match(
        student.pk,
        guardian_id=guardian.pk,
        name=guardian.full_name,
        phones=_guardian_numbers(guardian),
    ):
        raise ValidationError(BLOCKED_GUARDIAN_MESSAGE)


def _set_call_order(student, row, position):
    """Put one person at ``position`` and close any gaps in the order."""
    others = list(
        StudentContact.objects.filter(
            student=student, emergency_order__isnull=False, is_blocked=False
        )
        .exclude(pk=row.pk)
        .order_by("emergency_order", "created_at")
    )
    if position:
        others.insert(max(position, 1) - 1, row)
    else:
        row.emergency_order = None
    for number, contact in enumerate(others, start=1):
        if contact.emergency_order != number:
            contact.emergency_order = number
            if contact is not row:
                contact.save(update_fields=["emergency_order", "updated_at"])


@transaction.atomic
def add_contact(
    student, *, actor, name, phone, relationship, can_collect, emergency_order=None
):
    student = _lock(student)
    guardian = _find_or_create_person(name, phone)
    _refuse_blocked(student, guardian)
    if any(entry.guardian.pk == guardian.pk for entry in contact_list(student)):
        raise ValidationError("This person is already one of the child's contacts.")
    row = StudentContact(
        student=student,
        guardian=guardian,
        relationship=relationship,
        can_collect=can_collect,
    )
    _set_call_order(student, row, emergency_order)
    row.save()
    _record(
        student,
        actor,
        "added",
        f"Added {guardian.full_name} as a contact.",
        after=_snapshot(row),
    )
    return row


def _is_shared(guardian, student):
    """Whether other children, or past conversations, use this person's record."""
    return (
        guardian.dependents(manager="all_objects").exists()
        or guardian.secondary_dependents(manager="all_objects").exists()
        or guardian.student_contacts.exclude(student=student).exists()
        or ParentConversation.objects.filter(guardian=guardian).exists()
    )


def _change_person(student, row, name, phone):
    """Correct an extra contact's name or number without touching other children."""
    guardian = row.guardian
    name = " ".join((name or "").split())
    number = normalize_phone_number(phone)
    if guardian.full_name == name and guardian.phone_number == number:
        return
    if _is_shared(guardian, student) or Guardian.objects.filter(
        Q(phone_number=number) | Q(alt_phone_number=number)
    ).exclude(pk=guardian.pk).exists():
        replacement = _find_or_create_person(name, phone)
        if replacement.pk != guardian.pk and any(
            entry.guardian.pk == replacement.pk for entry in contact_list(student)
        ):
            raise ValidationError("This person is already one of the child's contacts.")
        row.guardian = replacement
    else:
        guardian.full_name = name
        guardian.phone_number = number
        guardian.full_clean()
        guardian.save()
    _refuse_blocked(student, row.guardian)


@transaction.atomic
def update_contact(
    student,
    guardian_id,
    *,
    actor,
    relationship,
    can_collect,
    emergency_order=None,
    name=None,
    phone=None,
):
    """Save what the school knows about one person for this child.

    Names and numbers of the main and second guardian change on the student
    form, so they are ignored here.
    """
    student = _lock(student)
    entry = _entry(student, guardian_id)
    if entry.is_blocked:
        raise ValidationError(
            "An administrator must unblock this person before their details change."
        )
    row = _row_for(student, entry)
    before = _snapshot(row)
    if entry.is_extra and name is not None:
        _change_person(student, row, name, phone)
    row.relationship = relationship
    row.can_collect = can_collect
    _set_call_order(student, row, emergency_order)
    row.save()
    after = _snapshot(row)
    if after != before:
        _record(
            student,
            actor,
            "changed",
            f"Changed contact details for {row.guardian.full_name}.",
            before=before,
            after=after,
        )
    return row


@transaction.atomic
def confirm_phone(student, guardian_id, *, actor):
    """Record that staff reached this person on their current number."""
    student = _lock(student)
    entry = _entry(student, guardian_id)
    if entry.is_blocked:
        raise ValidationError(BLOCKED_GUARDIAN_MESSAGE)
    row = _row_for(student, entry)
    before = _snapshot(row)
    row.phone_checked_number = row.guardian.phone_number
    row.phone_checked_at = timezone.now()
    row.phone_checked_by_name = _actor_name(actor)
    row.save()
    _record(
        student,
        actor,
        "phone_checked",
        f"Checked the phone number for {row.guardian.full_name}.",
        before=before,
        after=_snapshot(row),
    )
    return row


@transaction.atomic
def remove_contact(student, guardian_id, *, actor):
    student = _lock(student)
    entry = _entry(student, guardian_id)
    if entry.is_blocked:
        raise ValidationError(
            "A blocked person stays on the record. An administrator can unblock them."
        )
    if not entry.is_extra:
        raise ValidationError("Change the main or second guardian on Edit Student.")
    before = _snapshot(entry.row)
    _set_call_order(student, entry.row, None)
    entry.row.delete()
    _record(
        student,
        actor,
        "removed",
        f"Removed {entry.guardian.full_name} from the contacts.",
        before=before,
    )


def _stop_waiting_messages(student, phones):
    """Cancel messages about this child still waiting to go to ``phones``."""
    now = timezone.now()
    error = "Not sent: this person must not be contacted about this student."
    stopped = (
        SMSDelivery.objects.filter(
            Q(exeat__student=student) | Q(conversation__student=student),
            phone_number__in=phones,
            status__in=(SMSDelivery.Status.QUEUED, SMSDelivery.Status.QUEUE_FAILED),
        )
        .order_by()
        .update(status=SMSDelivery.Status.FAILED, last_error=error, updated_at=now)
    )
    stopped += WhatsAppDelivery.objects.filter(
        exeat__student=student,
        phone_number__in=phones,
        status=WhatsAppDelivery.Status.QUEUED,
    ).update(status=WhatsAppDelivery.Status.FAILED, last_error=error, updated_at=now)
    return stopped


def _block(student, guardian, row, *, actor, reason, before=None):
    from core.services.guardian_decisions import cancel_decision_links

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give the reason."})
    phones = _guardian_numbers(guardian)
    remaining = Guardian.objects.filter(
        pk__in=[
            pk
            for pk in (student.guardian_id, student.secondary_guardian_id)
            if pk and pk != guardian.pk
        ]
    )
    for other in remaining:
        if _is_same_person(other, name=guardian.full_name, phones=phones):
            raise ValidationError(
                f"{other.full_name} is still a guardian of this child with the same "
                "name or phone number. Change that on Edit Student first."
            )
    if student.secondary_guardian_id == guardian.pk:
        _set_guardians(student, student.guardian, None)

    _set_call_order(student, row, None)
    row.is_blocked = True
    row.can_collect = COLLECTION.NO
    row.blocked_reason = reason
    row.blocked_at = timezone.now()
    row.blocked_by_name = _actor_name(actor)
    row.save()
    links, answered = cancel_decision_links(student, phones)
    stopped = _stop_waiting_messages(student, phones)
    _record(
        student,
        actor,
        "blocked",
        f"Blocked {guardian.full_name} from contacting or collecting this child.",
        before=before,
        after=_snapshot(row),
        exeat_links_cancelled=links,
        messages_stopped=stopped,
    )
    return {"row": row, "links_cancelled": links, "requests_answered": answered}


@transaction.atomic
def block_contact(student, guardian_id, *, actor, reason, replacement_id=None):
    """Stop one of the child's contacts from being contacted or collecting.

    The main guardian needs ``replacement_id``, another contact who takes over.
    """
    student = _lock(student)
    entry = _entry(student, guardian_id)
    if entry.is_blocked:
        raise ValidationError("This person is already blocked for this child.")
    row = _row_for(student, entry)
    before = _snapshot(row)
    if entry.is_main:
        if not replacement_id:
            raise ValidationError(
                {"replacement": "Choose who becomes the main guardian."}
            )
        replacement = _entry(student, replacement_id)
        if replacement.is_blocked or replacement.is_main:
            raise ValidationError(
                {"replacement": "Choose another contact who is not blocked."}
            )
        _set_guardians(
            student,
            replacement.guardian,
            None if replacement.is_second else student.secondary_guardian,
        )
        _record(
            student,
            actor,
            "guardian_changed",
            f"{replacement.guardian.full_name} replaced "
            f"{entry.guardian.full_name} as main guardian.",
            before={"main_guardian": entry.guardian.full_name},
            after={"main_guardian": replacement.guardian.full_name},
        )
    return _block(
        student, entry.guardian, row, actor=actor, reason=reason, before=before
    )


@transaction.atomic
def block_new_person(student, *, actor, name, phone, reason):
    """Block someone who is not one of the child's contacts."""
    student = _lock(student)
    guardian = _find_or_create_person(name, phone)
    if any(entry.guardian.pk == guardian.pk for entry in contact_list(student)):
        raise ValidationError(
            "This person is already on the list. Block them from their own entry."
        )
    row = StudentContact(student=student, guardian=guardian)
    return _block(student, guardian, row, actor=actor, reason=reason)


@transaction.atomic
def unblock_contact(student, guardian_id, *, actor):
    """Lift a block. The person stays a contact who is not confirmed to collect."""
    student = _lock(student)
    entry = _entry(student, guardian_id)
    if not entry.is_blocked:
        raise ValidationError("This person is not blocked for this child.")
    row = entry.row
    before = _snapshot(row)
    row.is_blocked = False
    row.can_collect = COLLECTION.UNCONFIRMED
    row.blocked_reason = ""
    row.blocked_at = None
    row.blocked_by_name = ""
    row.save()
    _record(
        student,
        actor,
        "unblocked",
        f"Unblocked {entry.guardian.full_name}.",
        before=before,
        after=_snapshot(row),
    )
    return row


def record_approved_visit(student, *, actor, visitor_name):
    """Keep who let a blocked person in after the office approved the visit."""
    _record(
        student,
        actor,
        "visit_approved",
        f"Let {visitor_name} in at the gate after the office approved the visit.",
    )


def keep_contacts_with_guardians(student, previous, *, actor):
    """Follow a change of main or second guardian made on the student form.

    ``previous`` is ``(main, second)`` before the change. A guardian saved with a
    new number becomes a new ``Guardian``, so their details move with them.
    Someone who was replaced stays a contact only if they already had details,
    and has to be confirmed again before collecting the child.
    """
    current = (student.guardian, student.secondary_guardian)
    current_ids = {guardian.pk for guardian in current if guardian}
    for label, old, new in zip(("main", "second"), previous, current):
        if (old and old.pk) == (new and new.pk):
            continue
        _record(
            student,
            actor,
            "guardian_changed",
            f"Changed the {label} guardian.",
            before={"name": old.full_name, "phone": old.phone_number} if old else None,
            after={"name": new.full_name, "phone": new.phone_number} if new else None,
        )
        if old is None or old.pk in current_ids:
            continue
        row = StudentContact.objects.filter(student=student, guardian=old).first()
        if row is None:
            continue
        before = _snapshot(row)
        if new and _same_name(old.full_name, new.full_name):
            if StudentContact.objects.filter(student=student, guardian=new).exists():
                _set_call_order(student, row, None)
                row.delete()
                _record(
                    student,
                    actor,
                    "removed",
                    f"Removed the old number of {old.full_name}.",
                    before=before,
                )
                continue
            row.guardian = new
        elif row.can_collect == COLLECTION.YES:
            row.can_collect = COLLECTION.UNCONFIRMED
        else:
            continue
        row.save()
        _record(
            student,
            actor,
            "changed",
            f"Updated contact details for {row.guardian.full_name}.",
            before=before,
            after=_snapshot(row),
        )
