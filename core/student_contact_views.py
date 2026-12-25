"""The page for a child's contacts, who may collect them and who must not."""

from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from core.forms import BlockContactForm, StudentContactForm
from core.models import StaffRole, Student, get_user_profile
from core.permissions import (
    SCHOOL_WIDE_BOARDING_ROLES,
    STUDENT_REGISTRY_ROLES,
    filter_queryset_by_student_campus,
    role_required,
)
from core.services.headmaster import has_final_say
from core.services.student_contacts import (
    BLOCKED_NOTICE,
    add_contact,
    block_contact,
    block_new_person,
    confirm_phone,
    contact_history,
    contact_list,
    nobody_may_collect,
    remove_contact,
    unblock_contact,
    update_contact,
)
from core.student_status_views import _add_errors, _show_errors
from core.views import _require_academic_head_workspace

HISTORY_SHOWN = 50
BLOCKING_ACTIONS = {"block", "block_new", "unblock"}


def _can_block(user):
    profile = get_user_profile(user)
    return user.is_superuser or bool(profile and profile.has_role(StaffRole.ADMIN))


def _guardian_id(request):
    try:
        return UUID(request.POST.get("guardian", ""))
    except ValueError:
        return None


class _Page:
    """The contacts page with whichever form was just sent."""

    def __init__(self, request, student, entries, can_block):
        self.student = student
        self.can_block = can_block
        self.action = request.POST.get("action", "")
        self.guardian_id = _guardian_id(request)
        self.data = request.POST if request.method == "POST" else None
        active = [entry for entry in entries if not entry.is_blocked]
        self.cards = [self._card(entry, active) for entry in active]
        self.blocked = [entry for entry in entries if entry.is_blocked]
        self.add_form = StudentContactForm(
            self._sent("add"),
            call_positions=len(active) + 1,
            auto_id="add-contact-%s",
        )
        self.block_new_form = BlockContactForm(
            self._sent("block_new"), is_new_person=True, auto_id="block-new-%s"
        )

    def _sent(self, action, guardian_id=None):
        if self.action == action and self.guardian_id == guardian_id:
            return self.data
        return None

    def _card(self, entry, active):
        guardian = entry.guardian
        others = [
            (other.guardian.pk, other.guardian.full_name)
            for other in active
            if other is not entry
        ]
        return {
            "entry": entry,
            "form": StudentContactForm(
                self._sent("save", guardian.pk),
                initial={
                    "full_name": guardian.full_name,
                    "phone_number": guardian.phone_number,
                    "relationship": entry.row.relationship if entry.row else "",
                    "can_collect": entry.can_collect,
                    "emergency_order": entry.emergency_order,
                },
                call_positions=len(active),
                edits_person=entry.is_extra,
                auto_id=f"contact-{guardian.pk}-%s",
            ),
            "block_form": BlockContactForm(
                self._sent("block", guardian.pk),
                replacements=others if entry.is_main else None,
                auto_id=f"block-{guardian.pk}-%s",
            ),
            "needs_replacement": entry.is_main and not others,
        }

    def sent_form(self):
        if self.action == "add":
            return self.add_form
        if self.action == "block_new":
            return self.block_new_form
        name = {"save": "form", "block": "block_form"}.get(self.action)
        for card in self.cards:
            if name and card["entry"].guardian.pk == self.guardian_id:
                return card[name]
        return None


def _block_message(name, result):
    parts = [f"{name} is blocked for this child."]
    if result["links_cancelled"]:
        parts.append("Their open exeat link was cancelled.")
    if result["requests_answered"]:
        parts.append(
            "They already answered an exeat request that is still waiting. "
            "Check it before approving."
        )
    return " ".join(parts)


def _save(page, actor, form):
    """Carry out the form that was sent and return what to tell the user."""
    student, data = page.student, form.cleaned_data
    if page.action in {"add", "save"}:
        details = {
            "actor": actor,
            "relationship": data["relationship"],
            "can_collect": data["can_collect"],
            "emergency_order": data["emergency_order"],
        }
        if page.action == "add":
            add_contact(
                student,
                name=data["full_name"],
                phone=data["phone_number"],
                **details,
            )
            return f"{data['full_name']} was added."
        row = update_contact(
            student,
            page.guardian_id,
            name=data.get("full_name"),
            phone=data.get("phone_number"),
            **details,
        )
        return f"Details saved for {row.guardian.full_name}."
    if page.action == "block_new":
        result = block_new_person(
            student,
            actor=actor,
            name=data["full_name"],
            phone=data["phone_number"],
            reason=data["reason"],
        )
    else:
        result = block_contact(
            student,
            page.guardian_id,
            actor=actor,
            reason=data["reason"],
            replacement_id=data.get("replacement"),
        )
    return _block_message(result["row"].guardian.full_name, result)


def _press(page, actor):
    """Carry out a button that has no form fields."""
    if page.action == "confirm_phone":
        row = confirm_phone(page.student, page.guardian_id, actor=actor)
        return f"Phone number checked for {row.guardian.full_name}."
    if page.action == "remove":
        remove_contact(page.student, page.guardian_id, actor=actor)
        return "Contact removed."
    if page.action == "unblock":
        row = unblock_contact(page.student, page.guardian_id, actor=actor)
        return (
            f"{row.guardian.full_name} is no longer blocked. "
            "Confirm whether they may collect the child."
        )
    raise ValidationError("That contact has changed. Check the list and try again.")


@never_cache
@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
@require_http_methods(["GET", "POST"])
def student_contacts_view(request, student_pk):
    _require_academic_head_workspace(request, other_roles=SCHOOL_WIDE_BOARDING_ROLES)
    student = get_object_or_404(
        filter_queryset_by_student_campus(
            request.user, Student.all_objects.select_related("class_group")
        ),
        pk=student_pk,
    )
    can_block = _can_block(request.user)
    entries = contact_list(student)
    page = _Page(request, student, entries, can_block)

    if request.method == "POST":
        if page.action in BLOCKING_ACTIONS and not can_block:
            raise PermissionDenied("Only an administrator can block or unblock.")
        if page.action == "unblock" and not has_final_say(request.user):
            messages.error(request, "Only the Headmaster can remove a block.")
            return redirect("core:student_contacts", student_pk=student.pk)
        form = page.sent_form()
        try:
            if form is None:
                messages.success(request, _press(page, request.user))
                return redirect("core:student_contacts", student_pk=student.pk)
            if form.is_valid():
                messages.success(request, _save(page, request.user, form))
                return redirect("core:student_contacts", student_pk=student.pk)
        except ValidationError as error:
            if form is None:
                _show_errors(request, error)
                return redirect("core:student_contacts", student_pk=student.pk)
            _add_errors(form, error)

    history = contact_history(student)
    return render(
        request,
        "core/students/contacts.html",
        {
            "student": student,
            "page": page,
            "blocked_notice": BLOCKED_NOTICE,
            "can_block": can_block,
            "can_unblock": can_block and has_final_say(request.user),
            "nobody_may_collect": nobody_may_collect(entries),
            "history": history[:HISTORY_SHOWN],
        },
    )
