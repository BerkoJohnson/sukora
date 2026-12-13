from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django_pgschemas.schema import get_current_schema

from core.support_forms import (
    TenantSupportMessageForm,
    TenantSupportTicketForm,
)
from tenancy.models import HelpArticle, SupportTicket, Tenant
from tenancy.services.tickets import (
    add_support_ticket_message,
    create_support_ticket,
)


def _current_tenant(request):
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        schema_name = getattr(get_current_schema(), "schema_name", "")
        tenant = Tenant.objects.filter(schema_name=schema_name).first()
    if tenant is None:
        raise PermissionDenied("Tenant support is unavailable.")
    return tenant


@never_cache
@login_required
def tenant_support_index(request):
    tenant = _current_tenant(request)
    username = request.user.get_username()
    tickets = SupportTicket.objects.filter(
        tenant=tenant,
        requester_username=username,
    )
    if request.method == "POST":
        form = TenantSupportTicketForm(request.POST)
        if form.is_valid():
            create_support_ticket(
                tenant,
                subject=form.cleaned_data["subject"],
                category=form.cleaned_data["category"],
                priority=form.cleaned_data["priority"],
                requester_name=form.cleaned_data["requester_name"],
                requester_email=form.cleaned_data["requester_email"],
                requester_phone=form.cleaned_data["requester_phone"],
                requester_username=username,
                operator=username,
            )
            messages.success(request, "Support request submitted.")
            return redirect("core:tenant_support")
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    else:
        form = TenantSupportTicketForm(
            initial={
                "requester_name": request.user.get_full_name() or username,
                "requester_email": request.user.email,
            }
        )

    return render(
        request,
        "core/support/index.html",
        {
            "tickets": tickets,
            "ticket_form": form,
        },
    )


@never_cache
@login_required
def tenant_support_ticket_detail(request, ticket_id):
    tenant = _current_tenant(request)
    ticket = get_object_or_404(
        SupportTicket.objects.select_related("tenant"),
        pk=ticket_id,
        tenant=tenant,
        requester_username=request.user.get_username(),
    )
    if request.method == "POST":
        form = TenantSupportMessageForm(request.POST)
        if form.is_valid():
            add_support_ticket_message(
                ticket,
                body=form.cleaned_data["body"],
                author=None,
                author_username=request.user.get_username(),
                is_internal=False,
                operator=request.user.get_username(),
            )
            messages.success(request, "Reply added.")
            return redirect(
                "core:tenant_support_ticket_detail",
                ticket_id=ticket.pk,
            )
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    else:
        form = TenantSupportMessageForm()

    return render(
        request,
        "core/support/ticket_detail.html",
        {
            "ticket": ticket,
            "messages_list": ticket.messages.filter(is_internal=False).select_related(
                "author"
            ),
            "message_form": form,
        },
    )


@never_cache
@login_required
def tenant_support_articles(request):
    articles = HelpArticle.objects.filter(is_published=True)
    return render(
        request,
        "core/support/articles.html",
        {"articles": articles},
    )


@never_cache
@login_required
def tenant_support_article_detail(request, slug):
    article = get_object_or_404(
        HelpArticle,
        slug=slug,
        is_published=True,
    )
    return render(
        request,
        "core/support/article_detail.html",
        {"article": article},
    )
