"""The page that sets a school up from one workbook (D49)."""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from core.permissions import ADMIN_ROLES, role_required
from core.services import setup_workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@login_required
@role_required(*ADMIN_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
def setup_workbook_view(request):
    result, missing_file = None, False
    if request.method == "POST":
        uploaded = request.FILES.get("file")
        if uploaded is None:
            missing_file = True
        else:
            result = setup_workbook.run_workbook(
                uploaded,
                actor=request.user,
                join_url=request.build_absolute_uri(reverse("core:staff_join")),
                save=request.POST.get("action") == "import",
            )
    return render(
        request,
        "core/setup/workbook.html",
        {"result": result, "missing_file": missing_file},
    )


@login_required
@role_required(*ADMIN_ROLES)
@require_GET
def setup_workbook_template_view(request):
    response = HttpResponse(setup_workbook.template_workbook(), content_type=XLSX)
    response["Content-Disposition"] = 'attachment; filename="sukora-setup.xlsx"'
    return response
