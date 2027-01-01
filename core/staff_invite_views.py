"""Staff invitations and the public "Join with a code" page (D38)."""

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import (
    sensitive_post_parameters,
    sensitive_variables,
)
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from core.forms import StaffInviteForm, StaffInviteUploadForm, StaffJoinForm
from core.models import StaffInvite, StaffRole, staff_role_label
from core.permissions import ADMIN_ROLES, role_required
from core.services.staff_invite_import import (
    MOST_PEOPLE,
    check_rows,
    invite_everyone,
    read_rows,
    send_first_choices,
    template_workbook,
)
from core.services.staff_invites import (
    HOUSE_ROLES,
    INVALID_CODE_MESSAGE,
    InvalidCode,
    InviteDetails,
    attach_status,
    cancel_invite,
    create_invite,
    find_open_invite,
    invite_role_choices,
    invites_with_status,
    join_address,
    join_school,
    school_has_campuses,
    send_again,
    send_by_choices,
    senior_housemaster_notice,
    usual_sms_count,
)
from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited
from core.views import paginate_queryset
from tenancy.entitlements import is_subscription_read_only

UPLOAD_SESSION_KEY = "staff_invite_upload"
STATUS_CHOICES = (
    ("", "All"),
    ("open", "Open"),
    ("accepted", "Used"),
    ("expired", "Expired"),
    ("revoked", "Cancelled"),
)
JOIN_TRIES = 60
JOIN_WINDOW_SECONDS = 300


# ---------------------------------------------------------------------------
# Headmaster and administrators
# ---------------------------------------------------------------------------
@login_required
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
@sensitive_variables()
def staff_invites_view(request):
    roles = invite_role_choices()
    join_url = join_address(request)
    form_options = {"role_choices": roles, "send_by_choices": send_by_choices()}
    form = StaffInviteForm(request.POST or None, **form_options)
    new_invite = new_code = None
    senior_notice = ""
    if request.method == "POST" and form.is_valid():
        # Every field of the form is also a field of the invitation.
        details = InviteDetails(**form.cleaned_data)
        try:
            invite, new_code = create_invite(
                details, actor=request.user, join_url=join_url
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            if invite.role == StaffRole.SENIOR_HOUSEMASTER:
                senior_notice = senior_housemaster_notice()
            if new_code is None:
                messages.success(
                    request,
                    f"The invitation is on its way to {_sent_to(invite)}.{senior_notice}",
                )
                return redirect("core:staff_invites")
            # The code is not saved anywhere, so it is shown in this one answer.
            if senior_notice:
                messages.info(request, senior_notice.strip())
            new_invite = attach_status([invite])[0]
            form = StaffInviteForm(**form_options)

    status = request.GET.get("status", "")
    page, pagination_query = paginate_queryset(
        invites_with_status(status)
        .select_related("house", "campus", "created_by", "accepted_by", "sms_delivery")
        .order_by("-created_at"),
        request,
        per_page=20,
    )
    invites = attach_status(page.object_list)
    for invite in invites:
        invite.role_label = staff_role_label(invite.role)
    return render(
        request,
        "core/config/staff_invites.html",
        {
            "form": form,
            "house_roles": [role for role, _ in roles if role in HOUSE_ROLES],
            "has_campuses": school_has_campuses(),
            "usual_sms_count": usual_sms_count(join_url),
            "days": StaffInvite.lifetime_days(),
            "join_url": join_url,
            "new_invite": new_invite,
            "new_role": staff_role_label(new_invite.role) if new_invite else "",
            "new_code": new_code,
            "can_upload": bool(send_first_choices()),
            "status": status,
            "status_choices": STATUS_CHOICES,
            "invites": invites,
            "invites_page": page,
            "pagination_query": pagination_query,
            "active_tab": "configuration",
        },
    )


def _sent_to(invite):
    if invite.send_by == StaffInvite.SendBy.EMAIL:
        return invite.email
    return invite.phone_number


@login_required
@role_required(*ADMIN_ROLES)
@require_POST
def staff_invite_cancel_view(request, invite_id):
    invite = get_object_or_404(StaffInvite, pk=invite_id)
    try:
        cancel_invite(invite, actor=request.user)
    except ValidationError:
        messages.error(request, "This invitation has already been used.")
    else:
        messages.success(request, "The invitation is cancelled. Its code no longer works.")
    return redirect("core:staff_invites")


@login_required
@role_required(*ADMIN_ROLES)
@require_POST
def staff_invite_send_again_view(request, invite_id):
    invite = get_object_or_404(StaffInvite, pk=invite_id)
    try:
        invite = send_again(
            invite, actor=request.user, join_url=join_address(request)
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(
            request,
            f"A new code is on its way to {_sent_to(invite)}. The old one has stopped.",
        )
    return redirect("core:staff_invites")


@login_required
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
def staff_invites_upload_view(request):
    """Check a list of people, show it back, then invite everyone or no one."""
    choices = send_first_choices()
    if not choices:
        messages.error(
            request, "Turn on text messages or email before inviting many people."
        )
        return redirect("core:staff_invites")

    join_url = join_address(request)
    checked = send_first = None
    action = request.POST.get("action", "")
    form = StaffInviteUploadForm(
        request.POST if action == "check" else None,
        request.FILES if action == "check" else None,
        send_first_choices=choices,
    )
    if action == "send":
        waiting = request.session.pop(UPLOAD_SESSION_KEY, None)
        if waiting is None:
            messages.error(request, "Upload the list again. It is no longer waiting.")
            return redirect("core:staff_invites_upload")
        send_first = waiting["send_first"]
        checked = invite_everyone(
            waiting["rows"], send_first, actor=request.user, join_url=join_url
        )
        if checked.ready:
            invites_senior = any(
                row.details.role == StaffRole.SENIOR_HOUSEMASTER for row in checked.rows
            )
            messages.success(
                request,
                f"{len(checked.rows)} invitations are on their way."
                f"{senior_housemaster_notice() if invites_senior else ''}",
            )
            return redirect("core:staff_invites")
    elif action == "check":
        request.session.pop(UPLOAD_SESSION_KEY, None)
        if form.is_valid():
            send_first = form.cleaned_data["send_first"]
            try:
                rows = read_rows(form.cleaned_data["staff_file"])
            except ValidationError as error:
                form.add_error("staff_file", error)
            else:
                checked = check_rows(rows, send_first, join_url)
                if checked.ready:
                    # The list waits in the sender's own session until they agree.
                    request.session[UPLOAD_SESSION_KEY] = {
                        "rows": rows,
                        "send_first": send_first,
                    }
    if checked:
        for row in checked.rows:
            row.role_label = (
                staff_role_label(row.details.role)
                if row.details.role
                else row.raw["role"]
            )
    return render(
        request,
        "core/config/staff_invites_upload.html",
        {
            "form": form,
            "checked": checked,
            "most_people": MOST_PEOPLE,
            "active_tab": "configuration",
        },
    )


@login_required
@role_required(*ADMIN_ROLES)
@require_GET
def staff_invites_template_view(request):
    response = HttpResponse(
        template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="staff-invitations.xlsx"'
    return response


# ---------------------------------------------------------------------------
# New staff
# ---------------------------------------------------------------------------
@never_cache
@sensitive_post_parameters("code", "password", "confirm_password")
@require_http_methods(["GET", "POST"])
@sensitive_variables()
def staff_join_view(request):
    """Let a new staff member turn a code into their own account."""
    if request.user.is_authenticated:
        messages.info(request, "You are signed in. Sign out before joining with a code.")
        return redirect("core:dashboard")
    if is_subscription_read_only():
        return render(request, "registration/join.html", {"closed": True}, status=403)
    if request.method == "GET":
        return render(request, "registration/join.html")

    try:
        limited = is_rate_limited(
            "staff-join", client_ip(request), JOIN_TRIES, JOIN_WINDOW_SECONDS
        )
    except RateLimitUnavailable:
        return HttpResponse("Service temporarily unavailable.", status=503)
    if limited:
        response = render(
            request,
            "registration/join.html",
            {"code_error": "Too many tries. Wait five minutes, then try again."},
            status=429,
        )
        response["Retry-After"] = str(JOIN_WINDOW_SECONDS)
        return response

    code = request.POST.get("code", "")
    invite = find_open_invite(code)
    if invite is None:
        return _wrong_code(request)

    if request.POST.get("step") == "account":
        form = StaffJoinForm(request.POST)
        if form.is_valid():
            try:
                user = join_school(
                    code,
                    username=form.cleaned_data["username"],
                    password=form.cleaned_data["password"],
                    first_name=form.cleaned_data["first_name"],
                    last_name=form.cleaned_data["last_name"],
                )
            except InvalidCode:
                return _wrong_code(request)
            except ValidationError as error:
                _show_errors(form, error)
            else:
                login(request, user)
                messages.success(request, "Welcome. Your account is ready.")
                return redirect("core:dashboard")
    else:
        form = StaffJoinForm(
            initial={"first_name": invite.first_name, "last_name": invite.last_name}
        )
    return render(
        request,
        "registration/join.html",
        {
            "invite": invite,
            "role_label": staff_role_label(invite.role),
            "code": code,
            "form": form,
        },
    )


def _wrong_code(request):
    return render(
        request,
        "registration/join.html",
        {"code_error": INVALID_CODE_MESSAGE},
        status=400,
    )


def _show_errors(form, error):
    """Put each problem beside its field, or on top when the page has no such field."""
    if not hasattr(error, "error_dict"):
        form.add_error(None, error)
        return
    for name, problems in error.error_dict.items():
        form.add_error(name if name in form.fields else None, problems)
