"""Approval-gated and emergency guardian SMS campaign API."""
from __future__ import annotations

from django.db.models import QuerySet

from core.api.base import (
    APIError,
    Conflict,
    Forbidden,
    NotFound,
    api_endpoint,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.forms import EmergencySMSForm, GroupSMSForm
from core.models import (
    GroupSMSCampaign,
    SMSConfiguration,
    StaffRole,
    get_user_profile,
)
from core.permissions import DOMESTIC_LEADERSHIP_ROLES


def _campaign_payload(campaign):
    return {
        "id": str(campaign.pk),
        "scope": campaign.scope,
        "form": campaign.form or None,
        "house": (
            {"id": str(campaign.house_id), "name": campaign.house.name}
            if campaign.house_id
            else None
        ),
        "campus": (
            {"id": str(campaign.campus_id), "name": campaign.campus.name}
            if campaign.campus_id
            else None
        ),
        "message": campaign.message,
        "status": campaign.status,
        "status_display": campaign.get_status_display(),
        "recipient_count": campaign.recipient_count,
        "decision_note": campaign.decision_note,
        "emergency_reason": campaign.emergency_reason or None,
        "review_outcome": campaign.review_outcome or None,
        "review_note": campaign.review_note or None,
        "created_by": campaign.created_by.get_full_name()
        or campaign.created_by.get_username(),
        "decided_by": (
            campaign.decided_by.get_full_name()
            or campaign.decided_by.get_username()
            if campaign.decided_by
            else None
        ),
        "reviewed_by": (
            campaign.reviewed_by.get_full_name()
            or campaign.reviewed_by.get_username()
            if campaign.reviewed_by
            else None
        ),
        "created_at": campaign.created_at.isoformat(),
        "decided_at": campaign.decided_at.isoformat()
        if campaign.decided_at
        else None,
        "reviewed_at": campaign.reviewed_at.isoformat()
        if campaign.reviewed_at
        else None,
    }


def _validated_campaign_form(payload, *, user, emergency=False):
    allowed_fields = {"scope", "house_id", "campus_id", "form", "message"}
    if emergency:
        allowed_fields.add("reason")
    unexpected = set(payload) - allowed_fields
    if unexpected:
        raise APIError(
            "validation_error",
            "Remove unsupported campaign fields.",
            fields={
                field: ["This field is not supported."]
                for field in sorted(unexpected)
            },
        )

    form_data = {
        "scope": str(payload.get("scope") or "").strip(),
        "house": str(payload.get("house_id") or "").strip(),
        "campus": str(payload.get("campus_id") or "").strip(),
        "form": str(payload.get("form") or "").strip(),
        "message": str(payload.get("message") or "").strip(),
    }
    if emergency:
        form_data["reason"] = str(payload.get("reason") or "").strip()
    form_class = EmergencySMSForm if emergency else GroupSMSForm
    form = form_class(form_data, user=user)
    if not form.is_valid():
        fields = {
            f"{field}_id" if field in ("house", "campus") else field: [
                str(error) for error in errors
            ]
            for field, errors in form.errors.items()
        }
        raise APIError(
            "validation_error",
            "Correct the guardian SMS campaign details and try again.",
            fields=fields,
        )
    return form.cleaned_data


def _campaign_with_relations(campaign_id):
    return GroupSMSCampaign.objects.select_related(
        "house", "campus", "created_by", "decided_by", "reviewed_by"
    ).get(pk=campaign_id)


@api_endpoint(
    ["GET", "POST"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("sms_dispatch",),
)
@idempotent
def campaigns(request):
    if request.method == "GET":
        from core.services.group_sms import visible_group_sms_campaigns

        queryset: QuerySet[GroupSMSCampaign] = visible_group_sms_campaigns(
            request.api_user
        ).select_related("house", "campus", "created_by", "decided_by", "reviewed_by")
        items, pagination = paginate(request, queryset, _campaign_payload)
        return success(
            request,
            {"items": items, "sms_enabled": SMSConfiguration.is_enabled()},
            pagination=pagination,
        )

    profile = get_user_profile(request.api_user)
    if not request.api_user.is_superuser and (
        not profile or not profile.has_role(*DOMESTIC_LEADERSHIP_ROLES)
    ):
        raise Forbidden(
            "Only an administrator or Assistant Headmaster (Domestic) may create a standard guardian SMS campaign.",
        )
    if not SMSConfiguration.is_enabled():
        raise Conflict(
            "SMS dispatch is disabled for this school.",
            code="sms_dispatch_disabled",
        )
    cleaned = _validated_campaign_form(parse_json(request), user=request.api_user)
    from core.services.group_sms import create_group_sms_campaign

    campaign = create_group_sms_campaign(
        actor=request.api_user,
        scope=cleaned["scope"],
        house=cleaned["house"],
        form=cleaned["form"],
        campus=cleaned["campus"],
        message=cleaned["message"],
    )
    return success(
        request,
        _campaign_payload(_campaign_with_relations(campaign.pk)),
        status=201,
    )


@api_endpoint(
    ["POST"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("sms_dispatch",),
)
def preview_campaign(request):
    if not SMSConfiguration.is_enabled():
        raise Conflict(
            "SMS dispatch is disabled for this school.",
            code="sms_dispatch_disabled",
        )
    cleaned = _validated_campaign_form(parse_json(request), user=request.api_user)
    from core.services.group_sms import (
        FORM_SCOPES,
        count_unreachable_for_form,
        describe_recipient_group,
        get_group_sms_recipients_with_holdbacks,
    )

    recipients, withheld = get_group_sms_recipients_with_holdbacks(
        cleaned["scope"], cleaned["house"], cleaned["form"], cleaned["campus"]
    )
    form_scope = cleaned["scope"] in FORM_SCOPES
    return success(
        request,
        {
            "scope": cleaned["scope"],
            "form": cleaned["form"] or None,
            "house": (
                {"id": str(cleaned["house"].pk), "name": cleaned["house"].name}
                if cleaned["house"]
                else None
            ),
            "campus": (
                {"id": str(cleaned["campus"].pk), "name": cleaned["campus"].name}
                if cleaned["campus"]
                else None
            ),
            "recipient_group": describe_recipient_group(
                cleaned["scope"],
                cleaned["form"],
                cleaned["house"],
                cleaned["campus"],
            ),
            "estimated_recipients": len(recipients),
            "withheld_opt_outs": len(withheld),
            "unreachable_students": (
                count_unreachable_for_form(cleaned["house"], cleaned["campus"])
                if form_scope
                else 0
            ),
        },
    )


@api_endpoint(
    ["POST"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("sms_dispatch",),
)
@idempotent
def send_emergency_campaign(request):
    if not SMSConfiguration.is_enabled():
        raise Conflict(
            "SMS dispatch is disabled for this school.",
            code="sms_dispatch_disabled",
        )
    cleaned = _validated_campaign_form(
        parse_json(request), user=request.api_user, emergency=True
    )
    from core.services.group_sms import send_emergency_sms_campaign

    campaign = send_emergency_sms_campaign(
        actor=request.api_user,
        scope=cleaned["scope"],
        house=cleaned["house"],
        form=cleaned["form"],
        campus=cleaned["campus"],
        every_campus=cleaned["every_campus"],
        message=cleaned["message"],
        reason=cleaned["reason"],
    )
    return success(
        request,
        _campaign_payload(_campaign_with_relations(campaign.pk)),
        status=201,
    )


@api_endpoint(
    ["POST"],
    roles=DOMESTIC_LEADERSHIP_ROLES,
    features=("sms_dispatch",),
)
@idempotent
def review_emergency_campaign(request, campaign_id):
    payload = parse_json(request)
    allowed_fields = {"outcome", "note"}
    unexpected = set(payload) - allowed_fields
    if unexpected:
        raise APIError(
            "validation_error",
            "Remove unsupported review fields.",
            fields={
                field: ["This field is not supported."]
                for field in sorted(unexpected)
            },
        )
    outcome = str(payload.get("outcome") or "").strip()
    note = str(payload.get("note") or "").strip()
    from core.services.group_sms import decide_emergency_sms_review

    from core.models import GroupSMSCampaign

    try:
        campaign = decide_emergency_sms_review(
            campaign_id=campaign_id,
            actor=request.api_user,
            outcome=outcome,
            note=note,
        )
    except GroupSMSCampaign.DoesNotExist:
        raise NotFound("Emergency SMS campaign was not found.")
    except ValueError as error:
        raise Conflict(str(error), code="campaign_state_error")
    return success(request, _campaign_payload(_campaign_with_relations(campaign.pk)))


@api_endpoint(
    ["POST"],
    roles=(StaffRole.ADMIN,),
    features=("sms_dispatch",),
)
@idempotent
def decide_campaign(request, campaign_id):
    payload = parse_json(request)
    if not isinstance(payload.get("approve"), bool):
        raise APIError(
            "validation_error",
            "approve must be a boolean.",
            fields={"approve": ["Use true or false."]},
        )
    note = str(payload.get("decision_note") or "").strip()
    from core.services.group_sms import decide_group_sms_campaign

    from core.models import GroupSMSCampaign

    try:
        campaign = decide_group_sms_campaign(
            campaign_id=campaign_id,
            actor=request.api_user,
            approve=payload["approve"],
            decision_note=note,
        )
    except GroupSMSCampaign.DoesNotExist:
        raise NotFound("Group SMS campaign was not found.")
    except ValueError as error:
        raise Conflict(str(error), code="campaign_state_error")
    return success(request, _campaign_payload(_campaign_with_relations(campaign.pk)))
