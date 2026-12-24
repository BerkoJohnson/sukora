from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from platform_console.decorators import platform_owner_required
from platform_console.forms.operators import OperatorCreateForm, OperatorEditForm
from platform_console.views.activity import show_first_error
from platform_console.views.auth import console_base_url
from tenancy.services.operators import (
    ROLE_LABELS,
    create_operator,
    operator_role,
    platform_operators,
    send_operator_password_link,
    set_operator_active,
    update_operator,
)


def _operator_or_404(user_id):
    user = platform_operators().filter(pk=user_id).first()
    if user is None:
        raise Http404
    return user


def _add_service_errors(form, error):
    """Put the service's message beside the box it is about."""
    if hasattr(error, "error_dict"):
        for field, errors in error.error_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, error)


@platform_owner_required
def operator_list(request):
    operators = [
        {
            "user": user,
            "role": (
                "Superuser"
                if user.is_superuser
                else ROLE_LABELS.get(operator_role(user), "")
            ),
            "waiting": user.is_active and not user.has_usable_password(),
        }
        for user in platform_operators().prefetch_related("groups")
    ]
    return render(
        request,
        "platform_console/operators/list.html",
        {
            "operators": operators,
            "platform_page_heading": "Operators",
            "show_console_shell": True,
        },
    )


@platform_owner_required
def operator_new(request):
    form = OperatorCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        operator = request.user.get_username()
        try:
            user = create_operator(**form.cleaned_data, operator=operator)
        except ValidationError as error:
            _add_service_errors(form, error)
        else:
            try:
                send_operator_password_link(
                    user, base_url=console_base_url(request), operator=operator
                )
                messages.success(
                    request,
                    f"Added {user.get_username()} and emailed a link to {user.email}.",
                )
            except ValidationError as error:
                messages.warning(
                    request,
                    f"Added {user.get_username()}, but the link was not sent. "
                    + " ".join(error.messages),
                )
            return redirect("platform_console:operator_detail", user_id=user.pk)
    return render(
        request,
        "platform_console/operators/form.html",
        {
            "form": show_first_error(form),
            "platform_page_heading": "Add operator",
            "show_console_shell": True,
        },
    )


@platform_owner_required
def operator_detail(request, user_id):
    user = _operator_or_404(user_id)
    form = OperatorEditForm(
        request.POST or None,
        initial={"email": user.email, "role": operator_role(user)},
    )
    if request.method == "POST" and form.is_valid():
        try:
            _, changed = update_operator(
                user.pk, **form.cleaned_data, acting_user=request.user
            )
        except ValidationError as error:
            _add_service_errors(form, error)
        else:
            messages.success(
                request, "Changes saved." if changed else "Nothing was changed."
            )
            return redirect("platform_console:operator_detail", user_id=user.pk)
    return render(
        request,
        "platform_console/operators/detail.html",
        {
            "account": user,
            "account_role": (
                "Superuser"
                if user.is_superuser
                else ROLE_LABELS.get(operator_role(user), "")
            ),
            "is_self": user.pk == request.user.pk,
            "has_password": user.has_usable_password(),
            "form": show_first_error(form),
            "platform_page_heading": user.get_full_name() or user.get_username(),
            "show_console_shell": True,
        },
    )


@require_POST
@platform_owner_required
def operator_status(request, user_id):
    user = _operator_or_404(user_id)
    is_active = request.POST.get("is_active") == "true"
    try:
        set_operator_active(user.pk, is_active=is_active, acting_user=request.user)
        messages.success(
            request,
            f"{user.get_username()} is switched {'on' if is_active else 'off'}.",
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect("platform_console:operator_detail", user_id=user.pk)


@require_POST
@platform_owner_required
def operator_password_link(request, user_id):
    user = _operator_or_404(user_id)
    try:
        send_operator_password_link(
            user,
            base_url=console_base_url(request),
            operator=request.user.get_username(),
        )
        messages.success(request, f"Emailed a link to {user.email}.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect("platform_console:operator_detail", user_id=user.pk)
