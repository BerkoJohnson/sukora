"""Pages for referring students to the Counsellor and for the Counsellor's cases."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from core.guidance_forms import CloseCaseForm, NoteForm, ReferralForm
from core.models import GuidanceCase, StaffRole
from core.permissions import GUIDANCE_REFERRER_ROLES, role_required
from core.services import guidance
from core.services.student_contacts import BLOCKED_GUARDIAN_MESSAGE, contact_list
from core.views import paginate_queryset
from tenancy.entitlements import tenant_feature_required

Status = GuidanceCase.Status
SEARCH_LIMIT = 20


def _require_counsellor(request):
    # role_required lets superusers through; case notes are not for them.
    if not guidance.is_counsellor(request.user):
        raise PermissionDenied("Only the student's Counsellor can open this page.")


def _show_errors(request, error):
    for message in error.messages:
        messages.error(request, message)


def _matching(students, query):
    if len(query) < 2:
        return students.none()
    return (
        students.filter(
            Q(full_name__icontains=query) | Q(admission_no__icontains=query)
        )
        .select_related("class_group")
        .order_by("full_name", "pk")[:SEARCH_LIMIT]
    )


@login_required
@tenant_feature_required("student_welfare")
@role_required(StaffRole.ADMIN, StaffRole.COUNSELLOR)
@require_GET
@never_cache
def guidance_cases_view(request):
    """The Counsellor's cases. Administrators see only that each exists."""
    reads_cases = guidance.is_counsellor(request.user)
    cases = (
        guidance.cases_for_counsellor(request.user)
        if reads_cases
        else guidance.cases_for_administrator(request.user)
    )
    show = request.GET.get("show", "")
    query = request.GET.get("q", "").strip()
    if show in Status.values:
        cases = cases.filter(status=show)
    elif show == "due" and reads_cases:
        cases = cases.filter(guidance.due_filter())
    elif show != "all":
        show = "active"
        cases = cases.exclude(status=Status.CLOSED)
    if query:
        cases = cases.filter(
            Q(student__full_name__icontains=query)
            | Q(student__admission_no__icontains=query)
        )
    if reads_cases:
        cases = cases.annotate(
            unread_referrals=Count(
                "referrals", filter=Q(referrals__received_at__isnull=True)
            )
        )
    page, pagination_query = paginate_queryset(
        cases.select_related("student__class_group").order_by(
            F("follow_up_on").asc(nulls_last=True), "-created_at"
        )
        if reads_cases
        else cases.select_related("student__class_group").order_by("-created_at"),
        request,
        per_page=20,
    )
    choices = [("active", "New and open"), ("new", "New")]
    if reads_cases:
        choices.append(("due", "Follow-up due"))
    choices += [("open", "Open"), ("closed", "Closed"), ("all", "All cases")]
    return render(
        request,
        "core/guidance/case_list.html",
        {
            "cases_page": page,
            "pagination_query": pagination_query,
            "query": query,
            "show": show,
            "show_choices": choices,
            "reads_cases": reads_cases,
        },
    )


@login_required
@tenant_feature_required("student_welfare")
@role_required(*GUIDANCE_REFERRER_ROLES)
@require_GET
@never_cache
def guidance_referrals_view(request):
    """The signed-in person's own referrals."""
    page, pagination_query = paginate_queryset(
        guidance.referrals_by(request.user), request, per_page=20
    )
    page.object_list = guidance.describe_referrals(page.object_list)
    return render(
        request,
        "core/guidance/case_list.html",
        {
            "is_referral_list": True,
            "cases_page": page,
            "pagination_query": pagination_query,
        },
    )


@login_required
@tenant_feature_required("student_welfare")
@role_required(*GUIDANCE_REFERRER_ROLES, StaffRole.COUNSELLOR)
@require_GET
@never_cache
def guidance_refer_search_view(request):
    """Find a student to refer or, for a Counsellor, to open a case for."""
    opens_cases = guidance.is_counsellor(request.user)
    students = (
        guidance.students_for_counsellor(request.user)
        if opens_cases
        else guidance.referable_students(request.user)
    )
    query = request.GET.get("q", "").strip()
    return render(
        request,
        "core/guidance/refer.html",
        {
            "query": query,
            "query_too_short": bool(query) and len(query) < 2,
            "students": _matching(students, query),
            "search_limit": SEARCH_LIMIT,
            "opens_cases": opens_cases,
        },
    )


@login_required
@tenant_feature_required("student_welfare")
@role_required(*GUIDANCE_REFERRER_ROLES)
@require_http_methods(["GET", "POST"])
@never_cache
def guidance_refer_view(request, student_pk):
    student = get_object_or_404(
        guidance.referable_students(request.user).select_related("class_group"),
        pk=student_pk,
    )
    form = ReferralForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            guidance.refer_student(student, actor=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "The student was referred to the Counsellor.")
            return redirect("core:guidance_referrals")
    return render(
        request,
        "core/guidance/refer.html",
        {
            "form": form,
            "student": student,
            "has_counsellor": bool(guidance.counsellors_for(student)),
        },
    )


@login_required
@tenant_feature_required("student_welfare")
@role_required(StaffRole.COUNSELLOR)
@require_POST
def guidance_case_open_view(request, student_pk):
    """Open a case for a student nobody referred."""
    _require_counsellor(request)
    student = get_object_or_404(
        guidance.students_for_counsellor(request.user), pk=student_pk
    )
    case, created = guidance.start_case(student, actor=request.user)
    if created:
        messages.success(request, "Case opened.")
    else:
        messages.info(request, "This student already has a case.")
    return redirect("core:guidance_case_detail", case_pk=case.pk)


def _own_case(request, case_pk):
    _require_counsellor(request)
    return get_object_or_404(
        guidance.cases_for_counsellor(request.user).select_related(
            "student__class_group", "student__house"
        ),
        pk=case_pk,
    )


def _render_case(request, case, *, note_form=None, close_form=None):
    context = {
        "case": case,
        "student": case.student,
        "referrals": case.referrals.all(),
        "has_unread_referral": any(
            referral.received_at is None for referral in case.referrals.all()
        ),
    }
    # A referred student's own details stay closed until the case is opened.
    if case.status != Status.NEW:
        context |= {
            "notes": case.notes.all(),
            "contacts": contact_list(case.student),
            "blocked_message": BLOCKED_GUARDIAN_MESSAGE,
            "conduct_records": case.student.disciplinary_records.filter(
                corrected_at__isnull=True
            ).order_by("-created_at")[:20],
            "attendance": guidance.attendance_summary(case.student),
        }
    if case.status == Status.OPEN:
        # Writing a note is the follow-up, so a date that has come is not offered
        # again.
        planned = case.follow_up_on
        if planned and planned <= timezone.localdate():
            planned = None
        context |= {
            "note_form": note_form or NoteForm(initial={"follow_up_on": planned}),
            "close_form": close_form or CloseCaseForm(),
        }
    return render(request, "core/guidance/case_detail.html", context)


@login_required
@tenant_feature_required("student_welfare")
@role_required(StaffRole.COUNSELLOR)
@require_GET
@never_cache
def guidance_case_detail_view(request, case_pk):
    return _render_case(request, _own_case(request, case_pk))


@login_required
@tenant_feature_required("student_welfare")
@role_required(StaffRole.COUNSELLOR)
@require_POST
@never_cache
def guidance_case_action_view(request, case_pk, action):
    case = _own_case(request, case_pk)
    forms = {}
    try:
        if action == "open":
            guidance.open_case(case, actor=request.user)
            done = "Case opened."
        elif action == "read":
            guidance.receive_referrals(case, actor=request.user)
            done = "Referral marked as read."
        elif action == "reopen":
            guidance.reopen_case(case, actor=request.user)
            done = "Case reopened."
        elif action == "note":
            form = NoteForm(request.POST)
            forms = {"note_form": form}
            if not form.is_valid():
                return _render_case(request, case, **forms)
            guidance.add_note(case, actor=request.user, **form.cleaned_data)
            done = "Note saved."
        elif action == "close":
            form = CloseCaseForm(request.POST)
            forms = {"close_form": form}
            if not form.is_valid():
                return _render_case(request, case, **forms)
            guidance.close_case(case, actor=request.user, **form.cleaned_data)
            done = "Case closed."
        else:
            raise Http404("Unknown action.")
    except ValidationError as error:
        _show_errors(request, error)
        if forms:
            # Keep what was typed: a note is too long to write twice.
            case.refresh_from_db()
            return _render_case(request, case, **forms)
    else:
        messages.success(request, done)
    return redirect("core:guidance_case_detail", case_pk=case.pk)
