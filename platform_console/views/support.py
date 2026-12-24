from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from platform_console.decorators import (
    is_platform_support,
    platform_required,
    platform_support_write_required,
)
from platform_console.forms.support import (
    HelpArticleForm,
    SupportAccessTokenForm,
    SupportTicketForm,
    SupportTicketMessageForm,
    SupportTicketUpdateForm,
)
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


@platform_support_write_required
def support_tickets(request):
    status = request.GET.get("status", "all")
    if status not in {"all", *SupportTicket.Status.values}:
        status = "all"
    tickets = SupportTicket.objects.select_related("tenant", "assigned_to")
    if status != "all":
        tickets = tickets.filter(status=status)

    if request.method == "POST":
        form = SupportTicketForm(request.POST)
        if form.is_valid():
            create_support_ticket(
                form.cleaned_data["tenant"],
                subject=form.cleaned_data["subject"],
                category=form.cleaned_data["category"],
                priority=form.cleaned_data["priority"],
                requester_name=form.cleaned_data["requester_name"],
                requester_email=form.cleaned_data["requester_email"],
                requester_phone=form.cleaned_data["requester_phone"],
                operator=request.user.get_username(),
            )
            messages.success(request, "Support ticket created.")
            return redirect("platform_console:support_tickets")
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    else:
        form = SupportTicketForm()

    context = {
        "tickets": tickets[:200],
        "ticket_form": form,
        "status_choices": SupportTicket.Status.choices,
        "selected_status": status,
        "platform_page_heading": "Support",
        "show_console_shell": True,
    }
    return render(
        request,
        "platform_console/support/tickets.html",
        context,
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
                messages.success(request, "Ticket updated.")
                return redirect(
                    "platform_console:support_ticket_detail",
                    ticket_id=ticket.pk,
                )
        elif action == "message":
            message_form = SupportTicketMessageForm(request.POST)
            if message_form.is_valid():
                add_support_ticket_message(
                    ticket,
                    body=message_form.cleaned_data["body"],
                    author=request.user,
                    is_internal=message_form.cleaned_data["is_internal"],
                    operator=request.user.get_username(),
                )
                messages.success(request, "Ticket response added.")
                return redirect(
                    "platform_console:support_ticket_detail",
                    ticket_id=ticket.pk,
                )
        else:
            messages.error(request, "Unknown support ticket action.")
        if request.POST.get("action") == "update" and not update_form.is_valid():
            for errors in update_form.errors.values():
                for error in errors:
                    messages.error(request, error)
        if request.POST.get("action") == "message" and not message_form.is_valid():
            for errors in message_form.errors.values():
                for error in errors:
                    messages.error(request, error)

    messages_list = ticket.messages.select_related("author")
    if not is_platform_support(request.user):
        messages_list = messages_list.filter(is_internal=False)

    context = {
        "ticket": ticket,
        "messages_list": messages_list,
        "update_form": update_form,
        "message_form": message_form,
        "platform_page_heading": ticket.subject,
        "show_console_shell": True,
    }
    return render(
        request,
        "platform_console/support/ticket_detail.html",
        context,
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
                result = generate_support_token(
                    form.cleaned_data["tenant"],
                    ttl_hours=form.cleaned_data["ttl_hours"],
                    reason=form.cleaned_data["reason"],
                    operator=request.user.get_username(),
                )
                generated_token = result
                messages.warning(
                    request,
                    "Copy this token now. It will not be shown again.",
                )
            else:
                for errors in form.errors.values():
                    for error in errors:
                        messages.error(request, error)
        elif action == "revoke":
            tenant = get_object_or_404(
                Tenant,
                pk=request.POST.get("tenant"),
            )
            try:
                revoke_support_token(
                    tenant,
                    reason=request.POST.get("reason", "").strip(),
                    operator=request.user.get_username(),
                )
                messages.success(request, "Support token revoked.")
            except ValueError as error:
                messages.error(request, str(error))
        else:
            messages.error(request, "Unknown support access action.")

    tenants = Tenant.objects.select_related("subscription").order_by("name")
    token_statuses = [
        {
            "tenant": tenant,
            **support_token_status(tenant),
        }
        for tenant in tenants
    ]
    context = {
        "tenants": tenants,
        "token_form": form,
        "token_statuses": token_statuses,
        "generated_token": generated_token,
        "platform_page_heading": "Support access",
        "show_console_shell": True,
    }
    return render(
        request,
        "platform_console/support/access_tokens.html",
        context,
    )


@platform_required
def support_articles(request):
    context = {
        "articles": HelpArticle.objects.all(),
        "platform_page_heading": "Help articles",
        "show_console_shell": True,
    }
    return render(
        request,
        "platform_console/support/articles.html",
        context,
    )


@platform_support_write_required
def support_article_form(request, article_id=None):
    article = (
        get_object_or_404(HelpArticle, pk=article_id)
        if article_id
        else None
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
            messages.success(request, "Help article saved.")
            return redirect(
                "platform_console:support_article_edit",
                article_id=saved.pk,
            )
    else:
        form = HelpArticleForm(instance=article)

    context = {
        "article": article,
        "article_form": form,
        "platform_page_heading": (
            "Edit help article" if article else "New help article"
        ),
        "show_console_shell": True,
    }
    return render(
        request,
        "platform_console/support/article_form.html",
        context,
    )
