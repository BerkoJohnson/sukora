"""The reopening-day page: tick boarders back in and see who is missing (D47)."""

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core.models import ArrivalCheck, ArrivalRecord, House
from core.permissions import (
    ARRIVAL_CHECK_MANAGER_ROLES,
    ARRIVAL_CHECK_ROLES,
    can_message_missing_parents,
    get_campus_scope,
    get_house_scope,
    has_entitled_role,
    role_required,
)
from core.services import arrival_check as service
from core.views import paginate_queryset
from tenancy.entitlements import tenant_feature_required

FEATURE = "boarding_management"
PAGE_SIZE = 50

# What each outcome of messaging is called on screen.
OUTCOME_WORDS = (
    ("already", "already messaged today"),
    ("no_number", "with no usable number"),
    ("opted_out", "opted out of SMS"),
    (service.OUT_ON_EXEAT, "still out on an exeat"),
    ("quota", "not sent because this month's SMS limit is used up"),
)


def _chosen_house(request, own_house):
    if own_house is not None:
        return own_house
    try:
        house_id = uuid.UUID(request.GET.get("house", ""))
    except ValueError:
        return None
    return House.objects.filter(pk=house_id).first()


def _back_to_list(request):
    """Return to the list as it was: same house, search and page."""
    query = QueryDict(request.POST.get("query", "")).urlencode()
    url = reverse("core:arrival_check")
    return redirect(f"{url}?{query}" if query else url)


def _may_manage(user):
    return user.is_superuser or has_entitled_role(user, *ARRIVAL_CHECK_MANAGER_ROLES)


@login_required
@tenant_feature_required(FEATURE)
@role_required(*ARRIVAL_CHECK_ROLES)
@require_GET
@never_cache
def arrival_check_view(request):
    own_house = get_house_scope(request.user)
    context = {
        "check": service.open_check(),
        "last_closed": ArrivalCheck.objects.filter(is_open=False).first(),
        "own_house": own_house,
        "can_manage": _may_manage(request.user),
        "can_close": _may_manage(request.user)
        and get_campus_scope(request.user) is None,
        "can_message": can_message_missing_parents(request.user),
    }
    check = context["check"]
    if check is None:
        return render(request, "core/operations/arrival_check.html", context)

    house = _chosen_house(request, own_house)
    expected = service.expected_boarders(request.user, house)
    arrived = expected.filter(arrivals__arrival_check=check)
    show = "arrived" if request.GET.get("show") == "arrived" else "missing"
    students = arrived if show == "arrived" else expected.exclude(
        arrivals__arrival_check=check
    )
    search = request.GET.get("q", "").strip()
    if search:
        students = students.filter(
            Q(full_name__icontains=search) | Q(admission_no__icontains=search)
        )
    page, pagination_query = paginate_queryset(
        students.select_related("house", "class_group", "guardian").order_by(
            "house__name", "full_name"
        ),
        request,
        per_page=PAGE_SIZE,
    )
    records = {
        record.student_id: record
        for record in ArrivalRecord.objects.filter(
            arrival_check=check, student__in=[student.pk for student in page]
        )
    }
    away = service.away_on_exeat(list(page))
    expected_total = expected.count()
    arrived_total = arrived.count()
    context.update(
        rows=[
            {
                "student": student,
                "record": records.get(student.pk),
                "away_until": away.get(student.pk),
            }
            for student in page
        ],
        page=page,
        pagination_query=pagination_query,
        current_query=request.GET.urlencode(),
        show=show,
        search=search,
        house=house,
        houses=House.objects.order_by("name") if own_house is None else [],
        expected=expected_total,
        arrived=arrived_total,
        missing=expected_total - arrived_total,
    )
    return render(request, "core/operations/arrival_check.html", context)


@login_required
@tenant_feature_required(FEATURE)
@role_required(*ARRIVAL_CHECK_MANAGER_ROLES)
@require_POST
def arrival_check_open_view(request):
    _, created = service.start_check(request.user)
    if created:
        messages.success(request, "The reopening-day list is open.")
    else:
        messages.info(request, "A reopening-day list is already open.")
    return redirect("core:arrival_check")


@login_required
@tenant_feature_required(FEATURE)
@role_required(*ARRIVAL_CHECK_MANAGER_ROLES)
@require_POST
def arrival_check_close_view(request):
    if get_campus_scope(request.user) is not None:
        messages.error(
            request, "Only staff who cover the whole school can close this list."
        )
        return redirect("core:arrival_check")
    try:
        service.close_check(request.user)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "The reopening-day list is closed.")
    return redirect("core:arrival_check")


def _scoped_student(request, student_pk):
    """One expected boarder this user may tick; anyone else is not found."""
    return get_object_or_404(
        service.expected_boarders(request.user, get_house_scope(request.user)),
        pk=student_pk,
    )


@login_required
@tenant_feature_required(FEATURE)
@role_required(*ARRIVAL_CHECK_ROLES)
@require_POST
def arrival_check_arrive_view(request, student_pk):
    student = _scoped_student(request, student_pk)
    try:
        service.mark_arrived(student, request.user)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, f"{student.full_name} is back.")
    return _back_to_list(request)


@login_required
@tenant_feature_required(FEATURE)
@role_required(*ARRIVAL_CHECK_ROLES)
@require_POST
def arrival_check_undo_view(request, student_pk):
    student = _scoped_student(request, student_pk)
    try:
        service.undo_arrival(student, request.user)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, f"{student.full_name} is marked as not back.")
    return _back_to_list(request)


@login_required
@tenant_feature_required(FEATURE)
@role_required(*ARRIVAL_CHECK_MANAGER_ROLES)
@require_POST
def arrival_check_message_view(request):
    if not can_message_missing_parents(request.user):
        messages.error(
            request, "Only the Headmaster or the Domestic Head can message parents."
        )
        return redirect("core:arrival_check")
    try:
        outcomes = service.message_missing_parents(request.user)
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect("core:arrival_check")
    queued = outcomes["queued"]
    parts = [f"Texts queued for {queued} parent{'' if queued == 1 else 's'}."]
    parts += [
        f"{outcomes[key]} {words}." for key, words in OUTCOME_WORDS if outcomes[key]
    ]
    messages.success(request, " ".join(parts))
    return redirect("core:arrival_check")
