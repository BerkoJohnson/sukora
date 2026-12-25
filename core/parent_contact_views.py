"""The log of calls, meetings, letters and visits with a student's family (D34)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core.forms import ParentContactForm
from core.models import (
    AuditEvent,
    ParentConversation,
    StaffRole,
    Student,
    get_user_profile,
)
from core.permissions import (
    PARENT_CONTACT_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    filter_queryset_by_house,
    role_required,
)
from core.services.calendar_guard import get_active_academic_term
from core.services.student_contacts import contact_list
from core.views import (
    _academic_head_scope_roles,
    _require_academic_head_workspace,
    paginate_queryset,
    student_record_view,
)

CONTACTS_SHOWN = 10


def _in_scope(request, queryset, house_lookup):
    _require_academic_head_workspace(
        request, other_roles=(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
    )
    return filter_queryset_by_house(
        request.user,
        queryset,
        house_lookup,
        school_wide_roles=_academic_head_scope_roles(request),
    )


def _blank_contact(request, student):
    return ParentConversation(student=student, recorded_by=request.user)


def parent_contact_context(request, student, contacts, form=None):
    """What the student's record shows, or nothing for staff who may not read it."""
    profile = get_user_profile(request.user)
    if not request.user.is_superuser and not (
        profile and profile.has_role(*PARENT_CONTACT_ROLES)
    ):
        return {"can_use_parent_contacts": False}
    try:
        get_active_academic_term(student)
        has_active_term = True
    except ValidationError:
        has_active_term = False
    log = student.parent_conversations.select_related("guardian", "recorded_by")
    automatic = ParentConversation.automatic_q()
    page, pagination_query = paginate_queryset(
        log.exclude(automatic).order_by("-created_at"),
        request,
        page_parameter="contacts_page",
        per_page=CONTACTS_SHOWN,
    )
    return {
        "can_use_parent_contacts": True,
        "parent_contacts_page": page,
        "parent_contacts_query": pagination_query,
        "automatic_messages": log.filter(automatic).order_by("-created_at"),
        "contact_has_active_term": has_active_term,
        "contact_form": form
        or ParentContactForm(
            instance=_blank_contact(request, student),
            contacts=contacts,
            auto_id="parent-contact-%s",
        ),
    }


@login_required
@role_required(*PARENT_CONTACT_ROLES)
@require_POST
@never_cache
def parent_contact_create_view(request, student_pk):
    student = get_object_or_404(
        _in_scope(request, Student.all_objects.all(), "house_id"), pk=student_pk
    )
    form = ParentContactForm(
        request.POST,
        instance=_blank_contact(request, student),
        contacts=contact_list(student),
        auto_id="parent-contact-%s",
    )
    if not form.is_valid():
        return student_record_view(request, student_pk, contact_form=form)
    with transaction.atomic():
        contact = form.save()
        AuditEvent.record(
            actor=request.user,
            action=AuditEvent.Action.PARENT_CONTACT,
            target_type="Student",
            target_id=student.pk,
            summary=f"Recorded a parent contact for {student.full_name}",
            metadata={"contact_id": str(contact.pk)},
        )
    messages.success(request, "The parent contact was saved.")
    return redirect("core:student_record", student_pk=student.pk)


@login_required
@role_required(*PARENT_CONTACT_ROLES)
@require_GET
@never_cache
def parent_follow_ups_view(request):
    follow_ups = _in_scope(
        request,
        ParentConversation.objects.filter(follow_up_date__isnull=False),
        "student__house_id",
    )
    show = request.GET.get("show", "")
    order = ("follow_up_date", "created_at")
    if show == "done":
        follow_ups = follow_ups.filter(follow_up_completed=True)
        order = ("-follow_up_date", "-created_at")
    elif show == "later":
        follow_ups = follow_ups.filter(
            follow_up_completed=False, follow_up_date__gt=timezone.localdate()
        )
    else:
        show = "due"
        follow_ups = follow_ups.filter(ParentConversation.follow_up_due_q())
    page, pagination_query = paginate_queryset(
        follow_ups.select_related(
            "student__class_group", "guardian", "recorded_by"
        ).order_by(*order),
        request,
        per_page=20,
    )
    return render(
        request,
        "core/operations/parent_follow_ups.html",
        {
            "follow_ups_page": page,
            "pagination_query": pagination_query,
            "show": show,
            "show_choices": (("due", "Due"), ("later", "Later"), ("done", "Done")),
        },
    )


@login_required
@role_required(*PARENT_CONTACT_ROLES)
@require_POST
@never_cache
def parent_follow_up_done_view(request, contact_pk):
    contact = get_object_or_404(
        _in_scope(
            request,
            ParentConversation.objects.filter(follow_up_date__isnull=False),
            "student__house_id",
        ).select_related("student"),
        pk=contact_pk,
    )
    with transaction.atomic():
        # Updating the open row alone keeps a double click from being recorded twice.
        marked = ParentConversation.objects.filter(
            pk=contact.pk, follow_up_completed=False
        ).update(follow_up_completed=True, updated_at=timezone.now())
        if marked:
            AuditEvent.record(
                actor=request.user,
                action=AuditEvent.Action.PARENT_CONTACT,
                target_type="Student",
                target_id=contact.student_id,
                summary=f"Finished a parent follow-up for {contact.student.full_name}",
                metadata={"contact_id": str(contact.pk)},
            )
    messages.success(request, "The follow-up is done.")
    if request.POST.get("back") == "record":
        return redirect("core:student_record", student_pk=contact.student_id)
    return redirect("core:parent_follow_ups")
