from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from platform_console.decorators import (
    is_platform_owner,
    opens_page,
    platform_required,
    platform_support_write_required,
)
from platform_console.forms.enquiries import EnquiryNoteForm, EnquiryStatusForm
from platform_console.views.activity import filter_query, show_first_error
from tenancy.services.enquiries import (
    add_enquiry_note,
    enquiry_setup,
    search_enquiries,
    set_enquiry_status,
)
from website.models import DemoRequest, DemoRequestStatus

PAGE_SIZE = 25


@platform_required
def enquiry_list(request):
    status = request.GET.get("status", "")
    if status not in DemoRequestStatus.values:
        status = ""
    query = request.GET.get("q", "").strip()[:200]
    counts = dict(
        DemoRequest.objects.order_by()
        .values_list("status")
        .annotate(total=Count("pk"))
    )
    page = Paginator(search_enquiries(status=status, query=query), PAGE_SIZE).get_page(
        request.GET.get("page")
    )
    return render(
        request,
        "platform_console/enquiries/list.html",
        {
            "page": page,
            "list_url": reverse("platform_console:enquiry_list"),
            "query": query,
            "selected_status": status,
            "filter_query": filter_query(request),
            "status_filters": [("", "All", sum(counts.values()))]
            + [
                (value, label, counts.get(value, 0))
                for value, label in DemoRequestStatus.choices
            ],
            "platform_page_heading": "Enquiries",
            "show_console_shell": True,
        },
    )


@platform_required
def enquiry_detail(request, enquiry_id):
    return _render_enquiry(
        request, get_object_or_404(DemoRequest, pk=enquiry_id), EnquiryNoteForm()
    )


def _enquiry_page(enquiry_id):
    return reverse("platform_console:enquiry_detail", args=[enquiry_id])


def _render_enquiry(request, enquiry, note_form):
    return render(
        request,
        "platform_console/enquiries/detail.html",
        {
            "enquiry": enquiry,
            "setup": enquiry_setup(enquiry),
            "status_form": EnquiryStatusForm(initial={"status": enquiry.status}),
            "note_form": note_form,
            "can_start_setup": is_platform_owner(request.user),
            "platform_page_heading": enquiry.school_name,
            "show_console_shell": True,
        },
    )


@require_POST
@platform_support_write_required
def enquiry_status(request, enquiry_id):
    enquiry = get_object_or_404(DemoRequest, pk=enquiry_id)
    try:
        enquiry = set_enquiry_status(
            enquiry,
            request.POST.get("status", ""),
            operator=request.user.get_username(),
        )
        messages.success(request, f"Marked '{enquiry.get_status_display()}'.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect("platform_console:enquiry_detail", enquiry_id=enquiry_id)


@platform_support_write_required
@opens_page(_enquiry_page)
def enquiry_note(request, enquiry_id):
    enquiry = get_object_or_404(DemoRequest, pk=enquiry_id)
    form = EnquiryNoteForm(request.POST)
    if not form.is_valid():
        return _render_enquiry(request, enquiry, show_first_error(form))
    add_enquiry_note(
        enquiry,
        form.cleaned_data["note"],
        operator=request.user.get_username(),
    )
    messages.success(request, "Note added.")
    return redirect(_enquiry_page(enquiry_id))
