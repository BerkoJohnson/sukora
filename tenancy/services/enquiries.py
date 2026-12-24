"""Demo enquiries from the public website, followed up in the console.

Contact details are business-confidential, so the activity history names only
the school and the enquiry number.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from tenancy.models import OnboardingSession
from tenancy.services.audit import record_platform_event
from website.models import DemoRequest, DemoRequestStatus

NOTE_MAX_LENGTH = 2000


def search_enquiries(*, status: str = "", query: str = ""):
    enquiries = DemoRequest.objects.all()
    if status:
        enquiries = enquiries.filter(status=status)
    query = query.strip()
    if query:
        enquiries = enquiries.filter(
            Q(school_name__icontains=query)
            | Q(contact_name__icontains=query)
            | Q(email__icontains=query)
            | Q(phone__icontains=query)
        )
    return enquiries


def enquiry_setup(enquiry: DemoRequest) -> OnboardingSession | None:
    """Return the school setup started from this enquiry, newest first."""
    return (
        OnboardingSession.objects.filter(lead=enquiry)
        .select_related("tenant")
        .order_by("-created_at", "-id")
        .first()
    )


def set_enquiry_status(
    enquiry: DemoRequest, status: str, *, operator: str
) -> DemoRequest:
    if status not in DemoRequestStatus.values:
        raise ValidationError("Choose a valid status.")
    with transaction.atomic():
        enquiry = DemoRequest.objects.select_for_update().get(pk=enquiry.pk)
        old_status = enquiry.status
        if old_status == status:
            return enquiry
        enquiry.status = status
        enquiry.save(update_fields=["status", "updated_at"])
        record_platform_event(
            action="enquiry_status",
            tenant_schema="all",
            detail=(
                f"Enquiry {enquiry.pk} ({enquiry.school_name}) marked "
                f"'{enquiry.get_status_display()}'."
            ),
            operator=operator,
            metadata={"enquiry": enquiry.pk, "old": old_status, "new": status},
        )
    return enquiry


def add_enquiry_note(
    enquiry: DemoRequest, note: str, *, operator: str
) -> DemoRequest:
    """Add a dated note. Notes are only ever added, never rewritten."""
    note = note.strip()
    if not note:
        raise ValidationError("Write a note first.")
    if len(note) > NOTE_MAX_LENGTH:
        raise ValidationError(f"Keep the note under {NOTE_MAX_LENGTH} characters.")
    stamp = timezone.localtime().strftime("%Y-%m-%d %H:%M")
    with transaction.atomic():
        enquiry = DemoRequest.objects.select_for_update().get(pk=enquiry.pk)
        enquiry.internal_notes = "\n".join(
            part
            for part in (enquiry.internal_notes, f"[{stamp}] {operator}: {note}")
            if part
        )
        enquiry.save(update_fields=["internal_notes", "updated_at"])
        record_platform_event(
            action="enquiry_note",
            tenant_schema="all",
            detail=f"Added a note to enquiry {enquiry.pk} ({enquiry.school_name}).",
            operator=operator,
            metadata={"enquiry": enquiry.pk},
        )
    return enquiry


def link_enquiry_to_setup(session: OnboardingSession, *, operator: str) -> None:
    """Move the enquiry on once its school setup has been saved."""
    if session.lead_id is None:
        return
    set_enquiry_status(
        session.lead, DemoRequestStatus.ONBOARDING, operator=operator
    )
