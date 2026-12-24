from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from platform_console.decorators import (
    is_platform_support,
    platform_required,
    platform_support_write_required,
    refuse_platform_request,
)
from platform_console.forms.support import (
    HelpArticleForm,
    SupportAccessTokenForm,
    SupportTicketForm,
    SupportTicketMessageForm,
    SupportTicketUpdateForm,
)
from platform_console.views.activity import filter_query, show_first_error
from tenancy.models import (
    HelpArticle,
    SupportTicket,
    Tenant,
)
from tenancy.services.support_access import (
    generate_support_token,
    revoke_support_token,
    support_token_status,
)
from tenancy.services.tickets import (
    add_support_ticket_message,
    create_support_ticket,
    save_help_article,
    update_support_ticket,
)


TICKETS_PAGE_SIZE = 50
TOKENS_PAGE_SIZE = 50
UNFINISHED = "unfinished"
FINISHED_STATUSES = (SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED)


@platform_support_write_required
def support_tickets(request):
    form = SupportTicketForm()
    if request.method == "POST":
        form = SupportTicketForm(request.POST)
        if form.is_valid():
            ticket = create_support_ticket(
                form.cleaned_data["tenant"],
                subject=form.cleaned_data["subject"],
                category=form.cleaned_data["category"],
                priority=form.cleaned_data["priority"],
                requester_name=form.cleaned_data["requester_name"],
                requester_email=form.cleaned_data["requester_email"],
                requester_phone=form.cleaned_data["requester_phone"],
                operator=request.user.get_username(),
            )
            messages.success(request, "Ticket created.")
            return redirect(
                "platform_console:support_ticket_detail", ticket_id=ticket.pk
            )
        show_first_error(form)

    status = request.GET.get("status", "")
    if status not in {UNFINISHED, *SupportTicket.Status.values}:
        status = ""
    query = request.GET.get("q", "").strip()[:200]
    tickets = SupportTicket.objects.select_related("tenant", "assigned_to")
    if status == UNFINISHED:
        tickets = tickets.exclude(status__in=FINISHED_STATUSES)
    elif status:
        tickets = tickets.filter(status=status)
    if query:
        tickets = tickets.filter(
            Q(subject__icontains=query)
            | Q(tenant__name__icontains=query)
            | Q(requester_name__icontains=query)
            | Q(requester_email__icontains=query)
        )
    counts = dict(
        SupportTicket.objects.order_by().values_list("status").annotate(Count("pk"))
    )
    total = sum(counts.values())
    return render(
        request,
        "platform_console/support/tickets.html",
        {
            "page": Paginator(tickets, TICKETS_PAGE_SIZE).get_page(
                request.GET.get("page")
            ),
            "ticket_form": form,
            "query": query,
            "selected_status": status,
            "filter_query": filter_query(request),
            "status_filters": [
                ("", "All", total),
                (
                    UNFINISHED,
                    "Not finished",
                    total - sum(counts.get(value, 0) for value in FINISHED_STATUSES),
                ),
            ]
            + [
                (value, label, counts.get(value, 0))
                for value, label in SupportTicket.Status.choices
            ],
            "platform_page_heading": "Support",
            "show_console_shell": True,
        },
    )


@platform_support_write_required
def support_ticket_detail(request, ticket_id):
    ticket = get_object_or_404(
        SupportTicket.objects.select_related("tenant", "assigned_to"),
        pk=ticket_id,
    )
    update_form = SupportTicketUpdateForm(
        initial={
            "status": ticket.status,
            "priority": ticket.priority,
            "assigned_to": ticket.assigned_to,
        }
    )
    message_form = SupportTicketMessageForm()
    if request.method == "POST":
        action = request.POST.get("action")
        saved = ""
        if action == "update":
            update_form = SupportTicketUpdateForm(request.POST)
            if update_form.is_valid():
                update_support_ticket(
                    ticket,
                    status=update_form.cleaned_data["status"],
                    priority=update_form.cleaned_data["priority"],
                    assigned_to=update_form.cleaned_data["assigned_to"],
                    operator=request.user.get_username(),
                )
                saved = "Ticket saved."
            else:
                show_first_error(update_form)
        elif action == "message":
            message_form = SupportTicketMessageForm(request.POST)
            if message_form.is_valid():
                is_private = message_form.cleaned_data["is_internal"]
                add_support_ticket_message(
                    ticket,
                    body=message_form.cleaned_data["body"],
                    author=request.user,
                    is_internal=is_private,
                    operator=request.user.get_username(),
                )
                saved = "Private note added." if is_private else "Reply added."
            else:
                show_first_error(message_form)
        else:
            messages.error(request, "That button is not known. Try again.")
        if saved:
            messages.success(request, saved)
            return redirect(
                "platform_console:support_ticket_detail", ticket_id=ticket.pk
            )

    messages_list = ticket.messages.select_related("author")
    if not is_platform_support(request.user):
        messages_list = messages_list.filter(is_internal=False)

    return render(
        request,
        "platform_console/support/ticket_detail.html",
        {
            "ticket": ticket,
            "messages_list": messages_list,
            "update_form": update_form,
            "message_form": message_form,
            "platform_page_heading": ticket.subject,
            "show_console_shell": True,
        },
    )


@platform_support_write_required
def support_access_tokens(request):
    generated_token = None
    form = SupportAccessTokenForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "generate":
            form = SupportAccessTokenForm(request.POST)
            if form.is_valid():
                tenant = form.cleaned_data["tenant"]
                generated_token = {
                    **generate_support_token(
                        tenant,
                        ttl_hours=form.cleaned_data["ttl_hours"],
                        reason=form.cleaned_data["reason"],
                        operator=request.user.get_username(),
                    ),
                    "school_name": tenant.name,
                }
                form = SupportAccessTokenForm()
            else:
                show_first_error(form)
        elif action == "revoke":
            tenant_id = request.POST.get("tenant", "")
            reason = request.POST.get("reason", "").strip()[:300]
            tenant = (
                Tenant.objects.filter(pk=tenant_id).first()
                if tenant_id.isdecimal()
                else None
            )
            if tenant is None:
                messages.error(request, "That school was not found.")
            elif not reason:
                messages.error(request, "Enter a reason for revoking the token.")
            else:
                try:
                    revoke_support_token(
                        tenant, reason=reason, operator=request.user.get_username()
                    )
                    messages.success(request, f"Revoked the token for {tenant.name}.")
                except ValueError:
                    messages.error(
                        request, f"{tenant.name} has no token to revoke."
                    )
            return redirect("platform_console:support_access_tokens")
        else:
            messages.error(request, "That button is not known. Try again.")

    # Schools whose token runs longest come first.
    page = Paginator(
        Tenant.objects.select_related("subscription").order_by(
            F("subscription__support_token_expires_at").desc(nulls_last=True), "name"
        ),
        TOKENS_PAGE_SIZE,
    ).get_page(request.GET.get("page"))
    return render(
        request,
        "platform_console/support/access_tokens.html",
        {
            "page": page,
            "token_form": form,
            # The status names its school by schema, so the school goes in last.
            "token_statuses": [
                {**support_token_status(tenant), "tenant": tenant} for tenant in page
            ],
            "generated_token": generated_token,
            "platform_page_heading": "Support access",
            "show_console_shell": True,
        },
    )


@platform_required
def support_articles(request):
    return render(
        request,
        "platform_console/support/articles.html",
        {
            "articles": HelpArticle.objects.all(),
            "platform_page_heading": "Help articles",
            "show_console_shell": True,
        },
    )


@platform_support_write_required
def support_article_form(request, article_id=None):
    article = get_object_or_404(HelpArticle, pk=article_id) if article_id else None
    can_edit = is_platform_support(request.user)
    if article is None and not can_edit:
        return refuse_platform_request(
            request, "Only a platform owner or the support team can do this."
        )
    if request.method == "POST":
        form = HelpArticleForm(request.POST, instance=article)
        if form.is_valid():
            saved = save_help_article(
                article,
                title=form.cleaned_data["title"],
                slug=form.cleaned_data["slug"],
                category=form.cleaned_data["category"],
                summary=form.cleaned_data["summary"],
                body=form.cleaned_data["body"],
                is_published=form.cleaned_data["is_published"],
                author=request.user,
                operator=request.user.get_username(),
            )
            messages.success(
                request,
                "Article saved. Schools can read it."
                if saved.is_published
                else "Article saved as a draft.",
            )
            return redirect(
                "platform_console:support_article_edit",
                article_id=saved.pk,
            )
        show_first_error(form)
        # Checking the form also fills in the article; show the saved title.
        if article is not None:
            article.refresh_from_db()
    else:
        form = HelpArticleForm(instance=article)

    if article is None:
        heading = "New article"
    else:
        heading = "Edit article" if can_edit else article.title
    return render(
        request,
        "platform_console/support/article_form.html",
        {
            "article": article,
            "article_form": form,
            "platform_parents": [
                ("Help articles", reverse("platform_console:support_articles"))
            ],
            "platform_page_heading": heading,
            "show_console_shell": True,
        },
    )
