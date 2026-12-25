"""Concerns that members of the public send by scanning a student's ID card."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core.forms import MovementConcernReviewForm
from core.models import AuditEvent, MovementConcernReport, StaffRole
from core.permissions import (
    SCHOOL_WIDE_BOARDING_ROLES,
    filter_queryset_by_house,
    role_required,
)
from core.views import paginate_queryset
from tenancy.entitlements import tenant_feature_required

Status = MovementConcernReport.Status


def _concerns(user):
    return filter_queryset_by_house(
        user, MovementConcernReport.objects.all(), "student__house_id"
    )


def _render_list(request, *, failed_pk=None, failed_form=None):
    concerns = _concerns(request.user)
    show = request.GET.get("show", "")
    if show == "reviewed":
        concerns = concerns.filter(status=Status.REVIEWED)
    elif show != "all":
        show = "open"
        concerns = concerns.filter(status=Status.OPEN)
    page, pagination_query = paginate_queryset(
        concerns.select_related("student__house", "student__class_group", "exeat")
        .order_by("-created_at"),
        request,
        per_page=20,
    )
    for concern in page:
        if concern.status == Status.OPEN:
            failed = concern.pk == failed_pk
            concern.form_failed = failed
            concern.review_form = (
                failed_form
                if failed
                else MovementConcernReviewForm(auto_id=f"concern-{concern.pk}-%s")
            )
    return render(
        request,
        "core/operations/movement_concerns.html",
        {
            "concerns_page": page,
            "pagination_query": pagination_query,
            "show": show,
            "show_choices": (
                ("open", "Open"),
                ("reviewed", "Reviewed"),
                ("all", "All"),
            ),
        },
    )


@login_required
@tenant_feature_required("movement_safety")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
@require_GET
@never_cache
def movement_concerns_view(request):
    return _render_list(request)


@login_required
@tenant_feature_required("movement_safety")
@role_required(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
@require_POST
@never_cache
def movement_concern_review_view(request, concern_pk):
    get_object_or_404(_concerns(request.user), pk=concern_pk)
    form = MovementConcernReviewForm(
        request.POST, auto_id=f"concern-{concern_pk}-%s"
    )
    if not form.is_valid():
        return _render_list(request, failed_pk=concern_pk, failed_form=form)
    with transaction.atomic():
        concern = (
            MovementConcernReport.objects.select_for_update()
            .filter(pk=concern_pk)
            .first()
        )
        if concern is None:
            raise Http404("Report not found.")
        if concern.status != Status.OPEN:
            messages.info(request, "Someone has already reviewed this report.")
            return redirect("core:movement_concerns")
        user = request.user
        concern.status = Status.REVIEWED
        concern.reviewed_by = user
        concern.reviewed_by_name = user.get_full_name() or user.get_username()
        concern.reviewed_at = timezone.now()
        concern.review_note = form.cleaned_data["note"]
        concern.save()
        AuditEvent.record(
            actor=user,
            action=AuditEvent.Action.MOVEMENT_CONCERN,
            target_type="MovementConcernReport",
            target_id=concern.pk,
            summary=f"Reviewed a public concern about {concern.student.full_name}",
        )
    messages.success(request, "The report was marked as reviewed.")
    return redirect("core:movement_concerns")
