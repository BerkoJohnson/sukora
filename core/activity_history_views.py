"""Who did what and when, for administrators (D34).

Only the short summary is shown. The recorded details can hold private reasons,
so the page never offers them; the mobile app leaves them out too.
"""

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from core.forms import ActivityHistoryForm
from core.models import AuditEvent
from core.permissions import ADMIN_ROLES, role_required
from core.views import paginate_queryset


@login_required
@role_required(*ADMIN_ROLES)
@require_GET
@never_cache
def activity_history_view(request):
    form = ActivityHistoryForm(request.GET)
    events = AuditEvent.objects.select_related("actor").only(
        "action",
        "summary",
        "created_at",
        "actor__first_name",
        "actor__last_name",
        "actor__username",
    )
    if form.is_valid():
        filters = {
            "action": form.cleaned_data["action"],
            "actor": form.cleaned_data["person"],
            "created_at__date__gte": form.cleaned_data["date_from"],
            "created_at__date__lte": form.cleaned_data["date_to"],
        }
        events = events.filter(**{key: value for key, value in filters.items() if value})
    else:
        # A wrong filter must not look like a complete list.
        events = events.none()
    page, pagination_query = paginate_queryset(
        events.order_by("-created_at", "-pk"), request, per_page=25
    )
    return render(
        request,
        "core/reports/activity_history.html",
        {
            "form": form,
            "events_page": page,
            "pagination_query": pagination_query,
            "active_tab": "reports",
        },
    )
