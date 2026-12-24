import csv

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date

from platform_console.decorators import platform_required
from tenancy.models import PlatformAuditLog, Tenant

PAGE_SIZE = 50
EXPORT_LIMIT = 50_000
PLATFORM_WIDE = "all"


def csv_download(filename, header, rows):
    """Build a CSV that a spreadsheet opens as plain text, never as formulas."""

    def plain(value):
        if isinstance(value, str) and value[:1] in "=+-@\t\r" and value:
            return f"'{value}"
        return value

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    # Excel needs this mark to read names with accents correctly.
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow([plain(value) for value in row])
    return response


def date_filter(request, name):
    """Return the date in the address, ignoring anything that is not a date."""
    try:
        return parse_date(request.GET.get(name, ""))
    except ValueError:
        return None


def filter_query(request):
    """The current filters, without the page number, for links on the page."""
    query = request.GET.copy()
    query.pop("page", None)
    query.pop("format", None)
    return query.urlencode()


def show_first_error(form):
    """Put the cursor in the first wrong box, which also scrolls to it."""
    for name in form.fields:
        if name in form.errors:
            form.fields[name].widget.attrs["autofocus"] = True
            break
    return form


def action_label(action):
    return action.replace("_", " ").capitalize()


@platform_required
def activity_log(request):
    events = PlatformAuditLog.objects.all()
    selected = {
        name: request.GET.get(name, "").strip()[:200]
        for name in ("school", "operator", "action", "q")
    }
    if selected["school"]:
        events = events.filter(tenant_schema=selected["school"])
    if selected["operator"]:
        events = events.filter(operator=selected["operator"])
    if selected["action"]:
        events = events.filter(action=selected["action"])
    if selected["q"]:
        events = events.filter(detail__icontains=selected["q"])
    start, end = date_filter(request, "from"), date_filter(request, "to")
    if start:
        events = events.filter(timestamp__date__gte=start)
    if end:
        events = events.filter(timestamp__date__lte=end)

    schools = dict(Tenant.objects.values_list("schema_name", "name"))

    def school_name(schema):
        return "Platform" if schema == PLATFORM_WIDE else schools.get(schema, schema)

    if request.GET.get("format") == "csv":
        if events.count() > EXPORT_LIMIT:
            messages.error(
                request,
                f"Choose fewer days. A download holds up to {EXPORT_LIMIT:,} entries.",
            )
            return redirect(f"{request.path}?{filter_query(request)}")
        return csv_download(
            f"activity-{timezone.localdate():%Y-%m-%d}.csv",
            ["Date and time", "School", "Action", "Details", "By"],
            (
                [
                    timezone.localtime(event.timestamp).strftime("%Y-%m-%d %H:%M:%S"),
                    school_name(event.tenant_schema),
                    action_label(event.action),
                    event.detail,
                    event.operator,
                ]
                for event in events.iterator()
            ),
        )

    page = Paginator(events, PAGE_SIZE).get_page(request.GET.get("page"))
    for event in page.object_list:
        event.school_name = school_name(event.tenant_schema)
        event.has_school_page = event.tenant_schema in schools
        event.action_label = action_label(event.action)
    everything = PlatformAuditLog.objects.order_by()
    return render(
        request,
        "platform_console/activity/list.html",
        {
            "page": page,
            "selected": selected,
            "start": start,
            "end": end,
            "is_filtered": bool(any(selected.values()) or start or end),
            "filter_query": filter_query(request),
            "schools": sorted(schools.items(), key=lambda item: item[1].lower()),
            "operators": sorted(
                everything.values_list("operator", flat=True).distinct(),
                key=str.lower,
            ),
            "actions": sorted(
                (action, action_label(action))
                for action in everything.values_list("action", flat=True).distinct()
            ),
            "platform_page_heading": "Activity",
            "show_console_shell": True,
        },
    )
