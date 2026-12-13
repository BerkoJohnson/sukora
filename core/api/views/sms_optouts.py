"""Admin API for the manual guardian SMS opt-out register."""
from __future__ import annotations

from django.core.exceptions import ValidationError

from core.api.base import (
    APIError,
    NotFound,
    api_endpoint,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.forms import SMSOptOutForm
from core.models import SMSOptOut, StaffRole
from core.services.sms_optout import record_opt_out, revoke_opt_out


def _staff_name(user):
    if user is None:
        return None
    return user.get_full_name() or user.get_username()


def _opt_out_payload(entry):
    return {
        "id": str(entry.pk),
        "phone_last_four": entry.phone_number[-4:],
        "reason": entry.reason,
        "active": entry.active,
        "recorded_by": _staff_name(entry.recorded_by),
        "created_at": entry.created_at.isoformat(),
        "revoked_at": entry.revoked_at.isoformat() if entry.revoked_at else None,
        "revoked_by": _staff_name(entry.revoked_by),
    }


def _form_errors(form):
    return {
        field: [str(error) for error in errors]
        for field, errors in form.errors.items()
    }


def _validation_error(error):
    raise APIError(
        "validation_error",
        "The opt-out request could not be processed.",
        fields={"non_field_errors": error.messages},
    ) from error


@api_endpoint(["GET", "POST"], roles=(StaffRole.ADMIN,), features=("guardian_communication",))
@idempotent
def sms_opt_outs(request):
    if request.method == "GET":
        queryset = SMSOptOut.objects.select_related("recorded_by", "revoked_by")
        items, pagination = paginate(request, queryset, _opt_out_payload)
        return success(request, items, pagination=pagination)

    form = SMSOptOutForm(parse_json(request))
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the opt-out details and try again.",
            fields=_form_errors(form),
        )

    try:
        entry = record_opt_out(
            phone_number=form.cleaned_data.get("phone_number"),
            guardian=form.cleaned_data.get("guardian"),
            reason=form.cleaned_data["reason"],
            actor=request.api_user,
        )
    except ValidationError as error:
        _validation_error(error)
    entry = SMSOptOut.objects.select_related("recorded_by", "revoked_by").get(
        pk=entry.pk
    )
    return success(request, _opt_out_payload(entry), status=200)


@api_endpoint(["POST"], roles=(StaffRole.ADMIN,), features=("guardian_communication",))
@idempotent
def revoke_sms_opt_out(request, opt_out_id):
    parse_json(request)
    entry = SMSOptOut.objects.filter(pk=opt_out_id).first()
    if entry is None:
        raise NotFound()
    try:
        entry = revoke_opt_out(phone_number=entry.phone_number, actor=request.api_user)
    except ValidationError as error:
        _validation_error(error)
    entry = SMSOptOut.objects.select_related("recorded_by", "revoked_by").get(
        pk=entry.pk
    )
    return success(request, _opt_out_payload(entry))
