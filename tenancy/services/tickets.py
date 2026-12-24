from typing import Any

from django.db import transaction
from django.utils import timezone
from django_pgschemas.schema import get_current_schema

from tenancy.models import (
    HelpArticle,
    SupportTicket,
    SupportTicketMessage,
    Tenant,
)
from tenancy.services.audit import record_platform_event


def create_support_ticket(
    tenant: Tenant,
    *,
    subject: str,
    category: str,
    priority: str,
    requester_name: str,
    requester_email: str,
    requester_phone: str,
    requester_username: str = "",
    operator: str,
) -> SupportTicket:
    ticket = SupportTicket.objects.create(
        tenant=tenant,
        subject=subject.strip(),
        category=category,
        priority=priority,
        requester_name=requester_name.strip(),
        requester_email=requester_email.strip(),
        requester_phone=requester_phone.strip(),
        requester_username=requester_username.strip(),
    )
    record_platform_event(
        action="support_ticket_create",
        tenant_schema=tenant.schema_name,
        detail=f"Created support ticket '{ticket.subject}'.",
        operator=operator,
        metadata={"ticket_id": ticket.pk, "priority": ticket.priority},
    )
    return ticket


def update_support_ticket(
    ticket: SupportTicket,
    *,
    status: str,
    priority: str,
    assigned_to: Any | None,
    operator: str,
) -> SupportTicket:
    now = timezone.now()
    changed = {}
    if ticket.status != status:
        changed["status"] = {"old": ticket.status, "new": status}
        ticket.status = status
        if status == SupportTicket.Status.RESOLVED:
            ticket.resolved_at = now
            ticket.closed_at = None
        elif status == SupportTicket.Status.CLOSED:
            ticket.closed_at = now
        else:
            # Reopened: the old dates no longer describe this ticket.
            ticket.resolved_at = None
            ticket.closed_at = None
    if ticket.priority != priority:
        changed["priority"] = {"old": ticket.priority, "new": priority}
        ticket.priority = priority
    if ticket.assigned_to_id != getattr(assigned_to, "pk", None):
        changed["assigned_to"] = {
            "old": ticket.assigned_to_id,
            "new": getattr(assigned_to, "pk", None),
        }
        ticket.assigned_to = assigned_to
    if changed:
        ticket.save()
        record_platform_event(
            action="support_ticket_update",
            tenant_schema=ticket.tenant.schema_name,
            detail=f"Updated support ticket '{ticket.subject}'.",
            operator=operator,
            metadata={"ticket_id": ticket.pk, "changes": changed},
        )
    return ticket


def add_support_ticket_message(
    ticket: SupportTicket,
    *,
    body: str,
    author: Any | None,
    author_username: str = "",
    is_internal: bool,
    operator: str,
) -> SupportTicketMessage:
    resolved_username = (
        author.get_username() if author is not None else author_username.strip()
    )
    if not resolved_username:
        raise ValueError("A support ticket message requires an author.")
    # School accounts live in the school's own schema, so their ids must not be
    # stored as platform accounts. The username still records who wrote it.
    from_platform = (
        author is not None and get_current_schema().schema_name == "public"
    )
    with transaction.atomic():
        message = SupportTicketMessage.objects.create(
            ticket=ticket,
            author=author if from_platform else None,
            author_username=resolved_username,
            body=body.strip(),
            is_internal=is_internal,
        )
        if from_platform and ticket.first_response_at is None and not is_internal:
            ticket.first_response_at = timezone.now()
            ticket.save(update_fields=["first_response_at", "updated_at"])
        record_platform_event(
            action="support_ticket_message",
            tenant_schema=ticket.tenant.schema_name,
            detail=f"Added {'internal note' if is_internal else 'reply'} to support ticket '{ticket.subject}'.",
            operator=operator,
            metadata={"ticket_id": ticket.pk, "message_id": message.pk},
        )
    return message


def save_help_article(
    article: HelpArticle | None,
    *,
    title: str,
    slug: str,
    category: str,
    summary: str,
    body: str,
    is_published: bool,
    author,
    operator: str,
) -> HelpArticle:
    if article is None:
        article = HelpArticle(author=author)
    article.title = title.strip()
    article.slug = slug.strip()
    article.category = category.strip()
    article.summary = summary.strip()
    article.body = body.strip()
    article.is_published = is_published
    if is_published and article.published_at is None:
        article.published_at = timezone.now()
    if not is_published:
        article.published_at = None
    article.save()
    record_platform_event(
        action="help_article_save",
        tenant_schema="all",
        detail=f"{'Published' if is_published else 'Saved'} help article '{article.title}'.",
        operator=operator,
        metadata={"article_id": article.pk, "slug": article.slug},
    )
    return article
