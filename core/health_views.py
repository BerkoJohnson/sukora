"""Health records for the Medical Lead, and shared alerts for care staff (D50)."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from core.models import HealthAlert, MedicineGiven, SchoolConfiguration
from core.services import health
from core.views import paginate_queryset
from tenancy.entitlements import tenant_feature_required

FEATURE = "student_welfare"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SEARCH_LIMIT = 20


INPUT_CLASS = (
    "mt-1 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 "
    "text-sm text-slate-800"
)


class StyledModelForm(forms.ModelForm):
    """Give each box a visible border; the page styles strip the browser's own."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs["class"] = INPUT_CLASS


class HealthAlertForm(StyledModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Basic schools have no houses.
        if not SchoolConfiguration.get_solo().has_secondary_levels:
            self.fields["share_with_staff"].label = "Share with the class teacher"

    class Meta:
        model = HealthAlert
        fields = ["condition", "care_note", "details", "share_with_staff"]
        labels = {
            "care_note": "What staff should do",
            "details": "Private details",
            "share_with_staff": "Share with house staff and the class teacher",
        }
        help_texts = {
            "care_note": "Short and practical. Staff see this if you share it.",
            "details": "Only the Medical Lead sees this.",
        }
        widgets = {"details": forms.Textarea(attrs={"rows": 3})}


class MedicineForm(StyledModelForm):
    class Meta:
        model = MedicineGiven
        fields = ["medicine", "dose", "note"]
        labels = {"note": "Reason or note"}


@login_required
@tenant_feature_required(FEATURE)
@require_GET
@never_cache
def health_alerts_view(request):
    """Shared alerts for the students this member of staff looks after."""
    if not health.can_view_shared(request.user):
        raise PermissionDenied("Health alerts are for house staff and class teachers.")
    page, pagination_query = paginate_queryset(
        health.shared_alerts(request.user)
        .select_related("student__house", "student__class_group")
        .order_by("student__full_name", "condition"),
        request,
        per_page=50,
    )
    return render(
        request,
        "core/health/alerts.html",
        {"alerts_page": page, "pagination_query": pagination_query},
    )


@login_required
@tenant_feature_required(FEATURE)
@require_GET
@never_cache
def health_records_view(request):
    students = health.students_for_medical_lead(request.user)
    query = request.GET.get("q", "").strip()
    matches = []
    if len(query) >= 2:
        matches = (
            students.filter(
                Q(full_name__icontains=query) | Q(admission_no__icontains=query)
            )
            .select_related("class_group", "house")
            .order_by("full_name")[:SEARCH_LIMIT]
        )
    page, pagination_query = paginate_queryset(
        HealthAlert.objects.filter(student__in=students, ended_at__isnull=True)
        .select_related("student__class_group", "student__house")
        .order_by("student__full_name", "condition"),
        request,
        per_page=30,
    )
    return render(
        request,
        "core/health/records.html",
        {
            "query": query,
            "matches": matches,
            "alerts_page": page,
            "pagination_query": pagination_query,
        },
    )


@login_required
@tenant_feature_required(FEATURE)
@require_http_methods(["GET", "HEAD", "POST"])
@never_cache
def health_student_view(request, student_pk):
    student = get_object_or_404(
        health.students_for_medical_lead(request.user).select_related(
            "class_group", "house"
        ),
        pk=student_pk,
    )
    which = request.POST.get("form", "")
    alert_form = HealthAlertForm(
        request.POST if which == "alert" else None,
        instance=HealthAlert(student=student),
    )
    medicine_form = MedicineForm(request.POST if which == "medicine" else None)
    if which == "alert" and alert_form.is_valid():
        health.save_alert(
            alert_form.save(commit=False),
            actor=request.user,
            share_with_staff=alert_form.cleaned_data["share_with_staff"],
            details=alert_form.cleaned_data["details"],
        )
        messages.success(request, "Health alert saved.")
        return redirect("core:health_student", student_pk=student.pk)
    if which == "medicine" and medicine_form.is_valid():
        health.record_medicine(
            student, actor=request.user, **medicine_form.cleaned_data
        )
        messages.success(request, "Medicine recorded.")
        return redirect("core:health_student", student_pk=student.pk)
    return render(
        request,
        "core/health/student.html",
        {
            "student": student,
            "alerts": student.health_alerts.order_by("ended_at", "-created_at"),
            "medicines": student.medicines_given.order_by("-given_at")[:50],
            "alert_form": alert_form,
            "medicine_form": medicine_form,
        },
    )


@login_required
@tenant_feature_required(FEATURE)
@require_POST
@never_cache
def health_alert_action_view(request, alert_pk, action):
    alert = get_object_or_404(
        HealthAlert.objects.select_related("student").filter(
            student__in=health.students_for_medical_lead(request.user),
            ended_at__isnull=True,
        ),
        pk=alert_pk,
    )
    if action == "end":
        health.end_alert(alert, actor=request.user)
        messages.success(request, "The alert was ended.")
    else:
        health.save_alert(
            alert,
            actor=request.user,
            share_with_staff=action == "share",
            details=alert.details,
        )
        messages.success(
            request,
            "Shared with care staff." if action == "share" else "No longer shared.",
        )
    return redirect("core:health_student", student_pk=alert.student_id)


@login_required
@tenant_feature_required(FEATURE)
@require_http_methods(["GET", "POST"])
@never_cache
def health_upload_view(request):
    health.require_medical_lead(request.user)
    errors = []
    if request.method == "POST":
        uploaded = request.FILES.get("file")
        if uploaded is None:
            errors = ["Choose a file first."]
        else:
            added, errors = health.upload_alerts(uploaded, actor=request.user)
            if not errors:
                messages.success(
                    request, f"{added} health alert{'' if added == 1 else 's'} added."
                )
                return redirect("core:health_records")
    return render(request, "core/health/upload.html", {"errors": errors[:50]})


@login_required
@tenant_feature_required(FEATURE)
@require_GET
def health_template_view(request):
    health.require_medical_lead(request.user)
    response = HttpResponse(health.template_workbook(), content_type=XLSX)
    response["Content-Disposition"] = 'attachment; filename="health-alerts.xlsx"'
    return response
