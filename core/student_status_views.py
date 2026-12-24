"""Pages for students leaving the school and coming back."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from core.forms import ReadmissionPlacementForm, StudentStatusRequestForm
from core.models import Student, StudentStatusRequest, get_user_profile
from core.permissions import (
    SCHOOL_WIDE_BOARDING_ROLES,
    STUDENT_MANAGEMENT_ROLES,
    STUDENT_REGISTRY_ROLES,
    filter_queryset_by_student_campus,
    role_required,
)
from core.services.student_status import (
    allowed_kinds,
    cancel_status_request,
    exit_blockers,
    exit_warnings,
    finalise_exit,
    finalise_readmission,
    open_status_request,
    reject_status_request,
)
from core.views import _require_academic_head_workspace, paginate_queryset


def _can_finalise(user):
    profile = get_user_profile(user)
    return user.is_superuser or bool(
        profile and profile.has_role(*STUDENT_MANAGEMENT_ROLES)
    )


def _visible_requests(user):
    return filter_queryset_by_student_campus(
        user,
        StudentStatusRequest.objects.select_related(
            "student", "student__class_group", "student__house"
        ),
        "student",
    )


def _add_errors(form, error, field_names=None):
    """Show a service or model error beside the field it is about."""
    field_names = field_names or {}
    if not hasattr(error, "message_dict"):
        form.add_error(None, error.messages)
        return
    for name, field_messages in error.message_dict.items():
        name = field_names.get(name, name)
        form.add_error(name if name in form.fields else None, field_messages)


def _show_errors(request, error):
    for message in error.messages:
        messages.error(request, message)


@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
@require_GET
def student_status_requests_view(request):
    _require_academic_head_workspace(request, other_roles=SCHOOL_WIDE_BOARDING_ROLES)
    query = request.GET.get("q", "").strip()
    show_all = request.GET.get("show") == "all"
    status_requests = _visible_requests(request.user)
    if not show_all:
        status_requests = status_requests.filter(
            status=StudentStatusRequest.Status.PENDING
        )
    if query:
        status_requests = status_requests.filter(
            Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
        )
    page, pagination_query = paginate_queryset(
        status_requests.order_by("-created_at"), request, per_page=20
    )
    return render(
        request,
        "core/students/status_requests.html",
        {
            "requests_page": page,
            "pagination_query": pagination_query,
            "query": query,
            "show_all": show_all,
        },
    )


@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
@require_http_methods(["GET", "POST"])
def student_status_request_create_view(request, student_pk):
    _require_academic_head_workspace(request, other_roles=SCHOOL_WIDE_BOARDING_ROLES)
    student = get_object_or_404(
        filter_queryset_by_student_campus(
            request.user,
            Student.all_objects.select_related("class_group", "house", "dormitory"),
        ),
        pk=student_pk,
    )
    pending = student.status_requests.filter(
        status=StudentStatusRequest.Status.PENDING
    ).first()
    if pending:
        messages.info(request, "This student already has a request waiting.")
        return redirect("core:student_status_request_detail", request_pk=pending.pk)
    kinds = allowed_kinds(student)
    if not kinds:
        messages.error(
            request,
            f"A student who is {student.get_status_display()} cannot be "
            "transferred, withdrawn or re-admitted.",
        )
        return redirect("core:student_record", student_pk=student.pk)

    form = StudentStatusRequestForm(request.POST or None, kinds=kinds)
    if request.method == "POST" and form.is_valid():
        try:
            status_request = open_status_request(
                student,
                kind=form.cleaned_data["kind"],
                reason=form.cleaned_data["reason"],
                effective_on=form.cleaned_data["effective_on"],
                destination_school=form.cleaned_data.get("destination_school", ""),
                details=form.cleaned_data["details"],
                actor=request.user,
            )
        except ValidationError as error:
            _add_errors(form, error)
        else:
            messages.success(
                request, "Request recorded. An administrator can now finalise it."
            )
            return redirect(
                "core:student_status_request_detail", request_pk=status_request.pk
            )
    is_readmission = StudentStatusRequest.Kind.READMISSION in kinds
    return render(
        request,
        "core/students/status_request_form.html",
        {
            "form": form,
            "student": student,
            "is_readmission": is_readmission,
            "blockers": [] if is_readmission else exit_blockers(student),
            "warnings": [] if is_readmission else exit_warnings(student),
        },
    )


def _render_detail(request, status_request, *, placement_form=None):
    student = status_request.student
    is_pending = status_request.status == StudentStatusRequest.Status.PENDING
    can_finalise = is_pending and _can_finalise(request.user)
    is_exit = not status_request.is_readmission
    if can_finalise and not is_exit and placement_form is None:
        placement_form = ReadmissionPlacementForm(student=student)
    return render(
        request,
        "core/students/status_request_detail.html",
        {
            "status_request": status_request,
            "student": student,
            "is_pending": is_pending,
            "can_finalise": can_finalise,
            "can_cancel": is_pending
            and (can_finalise or status_request.requested_by_id == request.user.pk),
            "blockers": exit_blockers(student) if is_pending and is_exit else [],
            "warnings": exit_warnings(student) if is_pending and is_exit else [],
            "placement_form": placement_form,
        },
    )


@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
@require_GET
def student_status_request_detail_view(request, request_pk):
    _require_academic_head_workspace(request, other_roles=SCHOOL_WIDE_BOARDING_ROLES)
    return _render_detail(
        request, get_object_or_404(_visible_requests(request.user), pk=request_pk)
    )


@login_required
@role_required(*STUDENT_REGISTRY_ROLES)
@require_POST
def student_status_request_decide_view(request, request_pk):
    """Finalise, reject or cancel one waiting request."""
    _require_academic_head_workspace(request, other_roles=SCHOOL_WIDE_BOARDING_ROLES)
    status_request = get_object_or_404(_visible_requests(request.user), pk=request_pk)
    action = request.POST.get("action")
    can_finalise = _can_finalise(request.user)
    if not can_finalise and not (
        action == "cancel" and status_request.requested_by_id == request.user.pk
    ):
        raise PermissionDenied("Only an administrator can decide this request.")

    student_name = status_request.student.full_name
    note = request.POST.get("note", "")[:1000]
    if action == "finalise" and status_request.is_readmission:
        form = ReadmissionPlacementForm(request.POST, student=status_request.student)
        if form.is_valid():
            try:
                finalise_readmission(
                    status_request, actor=request.user, **form.cleaned_data
                )
            except ValidationError as error:
                _add_errors(
                    form, error, {"house": "dormitory", "programme": "class_group"}
                )
        if form.errors:
            return _render_detail(request, status_request, placement_form=form)
        messages.success(request, f"{student_name} is enrolled again.")
        return redirect("core:student_record", student_pk=status_request.student_id)

    try:
        if action == "finalise":
            finalise_exit(status_request, actor=request.user, note=note)
            messages.success(request, f"{student_name} has been recorded as leaving.")
        elif action == "reject":
            reject_status_request(status_request, actor=request.user, note=note)
            messages.success(request, "Request rejected.")
        elif action == "cancel":
            cancel_status_request(status_request, actor=request.user)
            messages.success(request, "Request cancelled.")
        else:
            messages.error(request, "Choose what to do with this request.")
    except ValidationError as error:
        _show_errors(request, error)
    return redirect("core:student_status_request_detail", request_pk=request_pk)
