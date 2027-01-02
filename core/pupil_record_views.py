"""Pages for the cumulative record card (D51)."""

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core.models import SchoolConfiguration, Student
from core.permissions import is_academic_head_or_admin, is_form_master_user
from core.services import pupil_record
from core.views import paginate_queryset
from tenancy.entitlements import tenant_feature_required

FEATURE = "academic_features"


def _student(request, student_pk):
    student = get_object_or_404(
        Student.all_objects.select_related("class_group", "guardian"),
        pk=student_pk,
    )
    pupil_record.require_access(request.user, student)
    return student


def _year(student, asked):
    years = pupil_record.years_for(student)
    if asked in years:
        return asked, years
    current = pupil_record.current_year_name()
    return current or (years[0] if years else ""), years


@login_required
@tenant_feature_required(FEATURE)
@require_GET
@never_cache
def pupil_records_view(request):
    """The pupils whose cards this user may open."""
    students = pupil_record.visible_students(request.user).exclude(
        status__in=Student.INACTIVE_STATUSES
    )
    if not (
        is_academic_head_or_admin(request.user)
        or is_form_master_user(request.user)
        or students.exists()
    ):
        raise PermissionDenied(
            "Record cards are for class teachers and academic leadership."
        )
    query = request.GET.get("q", "").strip()
    if query:
        students = students.filter(
            Q(full_name__icontains=query) | Q(admission_no__icontains=query)
        )
    page, pagination_query = paginate_queryset(
        students.select_related("class_group").order_by(
            "class_group__name", "full_name"
        ),
        request,
        per_page=40,
    )
    return render(
        request,
        "core/records/list.html",
        {"students_page": page, "pagination_query": pagination_query, "query": query},
    )


@login_required
@tenant_feature_required(FEATURE)
@require_GET
@never_cache
def pupil_record_view(request, student_pk):
    student = _student(request, student_pk)
    year, years = _year(student, request.GET.get("year", ""))
    return render(
        request,
        "core/records/card.html",
        {
            "student": student,
            "year": year,
            "years": years,
            "card": pupil_record.cumulative_card(student, year),
            "school_configuration": SchoolConfiguration.get_solo(),
        },
    )


@login_required
@tenant_feature_required(FEATURE)
@require_POST
@never_cache
def pupil_record_action_view(request, student_pk, action):
    student = _student(request, student_pk)
    year, _ = _year(student, request.POST.get("year", ""))
    if not year:
        messages.error(request, "Set the current academic year first.")
    elif action == "conduct":
        pupil_record.save_conduct(
            student,
            year,
            request.POST.get("conduct_comment", "")[:1000],
            actor=request.user,
        )
        messages.success(request, "Comment saved.")
    elif action == "add-activity":
        try:
            pupil_record.add_activity(
                student,
                year,
                actor=request.user,
                activity=request.POST.get("activity", ""),
                participation=request.POST.get("participation", ""),
            )
        except ValidationError:
            messages.error(
                request, "Give the activity and how the pupil took part, briefly."
            )
        else:
            messages.success(request, "Activity added.")
    elif action == "remove-activity":
        try:
            activity_id = uuid.UUID(request.POST.get("activity_id", ""))
        except ValueError:
            raise Http404("No such activity.")
        pupil_record.remove_activity(student, activity_id, actor=request.user)
        messages.success(request, "Activity removed.")
    else:
        raise Http404("Unknown action.")
    url = reverse("core:pupil_record", args=[student.pk])
    return redirect(f"{url}?{urlencode({'year': year})}")
