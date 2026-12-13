"""Tenant billing and support endpoints for the mobile API."""
from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django_pgschemas.schema import get_current_schema

from core.api.base import (
    APIError,
    Forbidden,
    NotFound,
    api_endpoint,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.models import StaffRole
from tenancy.models import HelpArticle, SupportTicket, Tenant
from tenancy.services.tenant_portal import tenant_billing_snapshot
from tenancy.services.tickets import (
    add_support_ticket_message,
    create_support_ticket,
    save_help_article,
    update_support_ticket,
)


def _current_tenant(request):
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        schema_name = getattr(get_current_schema(), "schema_name", "")
        tenant = Tenant.objects.filter(schema_name=schema_name).first()
    if tenant is None:
        raise Forbidden("Tenant billing and support are unavailable.")
    return tenant


@api_endpoint(["GET"], roles=(StaffRole.ADMIN,))
def tenant_billing(request):
    if not getattr(settings, "TENANCY_ENABLED", False):
        return success(request, {"single_school_mode": True, "billing": None})
    tenant = _current_tenant(request)
    return success(
        request,
        {"single_school_mode": False, "billing": tenant_billing_snapshot(tenant)},
    )


def _ticket_payload(ticket):
    return {
        "id": ticket.pk,
        "subject": ticket.subject,
        "category": ticket.category,
        "category_display": ticket.get_category_display(),
        "priority": ticket.priority,
        "priority_display": ticket.get_priority_display(),
        "status": ticket.status,
        "status_display": ticket.get_status_display(),
        "requester_name": ticket.requester_name,
        "requester_email": ticket.requester_email,
        "requester_phone": ticket.requester_phone,
        "assigned_to_id": ticket.assigned_to_id,
        "created_at": ticket.created_at.isoformat(),
        "updated_at": ticket.updated_at.isoformat(),
        "resolved_at": ticket.resolved_at.isoformat() if ticket.resolved_at else None,
    }


def _ticket_detail_payload(ticket):
    payload = _ticket_payload(ticket)
    payload["messages"] = [
        {
            "id": message.pk,
            "body": message.body,
            "author_username": message.author_username,
            "is_internal": message.is_internal,
            "created_at": message.created_at.isoformat(),
        }
        for message in ticket.messages.all()
    ]
    return payload


@api_endpoint(["GET", "POST"])
@idempotent
def support_tickets(request):
    tenant = _current_tenant(request)
    profile_role = getattr(getattr(request.api_user, "profile", None), "role", None)
    is_admin = request.api_user.is_superuser or profile_role == StaffRole.ADMIN
    if request.method == "GET":
        qs = SupportTicket.objects.filter(tenant=tenant)
        if not is_admin:
            qs = qs.filter(requester_username=request.api_user.get_username())
        status = (request.GET.get("status") or "").strip()
        if status:
            qs = qs.filter(status=status)
        items, pagination = paginate(request, qs.select_related("assigned_to"), _ticket_payload)
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    subject = str(payload.get("subject") or "").strip()
    category = str(payload.get("category") or SupportTicket.Category.TECHNICAL).strip()
    priority = str(payload.get("priority") or SupportTicket.Priority.NORMAL).strip()
    if not subject:
        raise APIError("validation_error", "subject is required.", fields={"subject": ["This field is required."]})
    if category not in {choice for choice, _label in SupportTicket.Category.choices}:
        raise APIError("validation_error", "Invalid support category.", fields={"category": ["Invalid category."]})
    if priority not in {choice for choice, _label in SupportTicket.Priority.choices}:
        raise APIError("validation_error", "Invalid support priority.", fields={"priority": ["Invalid priority."]})
    ticket = create_support_ticket(
        tenant,
        subject=subject,
        category=category,
        priority=priority,
        requester_name=str(payload.get("requester_name") or request.api_user.get_full_name() or request.api_user.get_username()).strip(),
        requester_email=str(payload.get("requester_email") or request.api_user.email).strip(),
        requester_phone=str(payload.get("requester_phone") or "").strip(),
        requester_username=request.api_user.get_username(),
        operator=request.api_user.get_username(),
    )
    return success(request, _ticket_detail_payload(ticket), status=201)


@api_endpoint(["GET", "PATCH"])
def support_ticket_detail(request, ticket_id):
    tenant = _current_tenant(request)
    ticket = SupportTicket.objects.filter(pk=ticket_id, tenant=tenant).first()
    if ticket is None:
        raise NotFound("Support ticket not found.")
    profile_role = getattr(getattr(request.api_user, "profile", None), "role", None)
    is_admin = request.api_user.is_superuser or profile_role == StaffRole.ADMIN
    if not is_admin and ticket.requester_username != request.api_user.get_username():
        raise NotFound("Support ticket not found.")
    if request.method == "GET":
        return success(request, _ticket_detail_payload(ticket))

    if not is_admin:
        raise Forbidden("Only school administrators can update support tickets.")
    payload = parse_json(request)
    status = str(payload.get("status") or ticket.status).strip()
    priority = str(payload.get("priority") or ticket.priority).strip()
    if status not in {choice for choice, _label in SupportTicket.Status.choices}:
        raise APIError("validation_error", "Invalid support status.", fields={"status": ["Invalid status."]})
    if priority not in {choice for choice, _label in SupportTicket.Priority.choices}:
        raise APIError("validation_error", "Invalid support priority.", fields={"priority": ["Invalid priority."]})
    assigned_to = ticket.assigned_to
    if "assigned_to_id" in payload:
        assigned_to_id = payload.get("assigned_to_id")
        if assigned_to_id:
            from django.contrib.auth import get_user_model
            assigned_to = get_user_model().objects.filter(pk=assigned_to_id, is_staff=True).first()
            if assigned_to is None:
                raise NotFound("Assigned staff account not found.")
        else:
            assigned_to = None
    ticket = update_support_ticket(
        ticket,
        status=status,
        priority=priority,
        assigned_to=assigned_to,
        operator=request.api_user.get_username(),
    )
    return success(request, _ticket_detail_payload(ticket))


@api_endpoint(["POST"])
@idempotent
def support_ticket_message(request, ticket_id):
    tenant = _current_tenant(request)
    ticket = SupportTicket.objects.filter(pk=ticket_id, tenant=tenant).first()
    if ticket is None:
        raise NotFound("Support ticket not found.")
    profile_role = getattr(getattr(request.api_user, "profile", None), "role", None)
    is_admin = request.api_user.is_superuser or profile_role == StaffRole.ADMIN
    if not is_admin and ticket.requester_username != request.api_user.get_username():
        raise NotFound("Support ticket not found.")
    payload = parse_json(request)
    body = str(payload.get("body") or "").strip()
    if not body:
        raise APIError("validation_error", "body is required.", fields={"body": ["This field is required."]})
    message = add_support_ticket_message(
        ticket,
        body=body,
        author=request.api_user,
        is_internal=bool(payload.get("is_internal") is True and is_admin),
        operator=request.api_user.get_username(),
    )
    return success(
        request,
        {
            "id": message.pk,
            "body": message.body,
            "author_username": message.author_username,
            "is_internal": message.is_internal,
            "created_at": message.created_at.isoformat(),
        },
        status=201,
    )


def _article_payload(article):
    return {
        "id": article.pk,
        "title": article.title,
        "slug": article.slug,
        "category": article.category,
        "summary": article.summary,
        "body": article.body,
        "is_published": article.is_published,
        "published_at": article.published_at.isoformat() if article.published_at else None,
        "created_at": article.created_at.isoformat(),
        "updated_at": article.updated_at.isoformat(),
    }


@api_endpoint(["GET", "POST"], roles=None)
@idempotent
def support_articles(request):
    if request.method == "GET":
        qs = HelpArticle.objects.filter(is_published=True)
        items, pagination = paginate(request, qs, _article_payload)
        return success(request, items, pagination=pagination)
    profile_role = getattr(getattr(request.api_user, "profile", None), "role", None)
    if not (request.api_user.is_superuser or profile_role == StaffRole.ADMIN):
        raise Forbidden("Only school administrators can create help articles.")
    payload = parse_json(request)
    title = str(payload.get("title") or "").strip()
    slug = str(payload.get("slug") or "").strip()
    body = str(payload.get("body") or "").strip()
    if not title or not slug or not body:
        raise APIError(
            "validation_error",
            "title, slug, and body are required.",
            fields={
                field: ["This field is required."]
                for field in ("title", "slug", "body")
                if not str(payload.get(field) or "").strip()
            },
        )
    try:
        article = save_help_article(
            None,
            title=title,
            slug=slug,
            category=str(payload.get("category") or "").strip(),
            summary=str(payload.get("summary") or "").strip(),
            body=body,
            is_published=bool(payload.get("is_published", True)),
            author=request.api_user,
            operator=request.api_user.get_username(),
        )
    except ValidationError as error:
        raise APIError("validation_error", "The help article is invalid.", fields=error.message_dict if hasattr(error, "message_dict") else None)
    return success(request, _article_payload(article), status=201)


@api_endpoint(["GET"])
def support_article_detail(request, slug):
    article = HelpArticle.objects.filter(slug=slug, is_published=True).first()
    if article is None:
        raise NotFound("Help article not found.")
    return success(request, _article_payload(article))
