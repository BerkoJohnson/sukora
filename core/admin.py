from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as AuthUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.core.exceptions import ValidationError
from django import forms
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from tenancy.models import PlatformAuditLog, SMSTransaction, Tenant, TenantSMSWallet
from .models import (
    Student,
    StudentContact,
    StudentProgressionRecord,
    StudentStatusRequest,
    Programme,
    House,
    Dormitory,
    DormitoryRoom,
    ClassGroup,
    Guardian,
    AcademicYear,
    AcademicTerm,
    AcademicPeriod,
    Exeat,
    ExeatCategory,
    ExeatConfirmation,
    ExeatMovement,
    GateScanLog,
    GateVisitorLog,
    ExeatReconciliation,
    SMSConfiguration,
    SchoolConfiguration,
    Campus,
    ConfigurationAuditLog,
    SMSDelivery,
    ParentConversation,
    HouseMaster,
    DisciplinaryRecord,
    UserProfile,
    StaffRole,
    get_user_profile,
    RollCallSession,
    RollCallEntry,
    RollCallAbsenceFollowUp,
    RollCallCorrection,
    MovementConcernReport,
    OperationalSettings,
    AuditEvent,
    DataExportLog,
    ExeatReview,
    ExeatScheduleChange,
    GateDutyAssignment,
    LateReturnIncident,
    StaffNotification,
    DormitoryCapacityException,
    DisputeCase,
    Department,
    Subject,
    FormMasterAssignment,
    TimeTable,
    TimeSlot,
    Period,
    SubjectAllocation,
    ParallelSubjectGroup,
    TeacherClassification,
    StudentSubjectChoice,
    TeacherPreference,
    ReservedPeriod,
    Schedule,
    TimetableGenerationReport,
    LessonAttendance,
    LessonAttendanceRecord,
    MarkChange,
    Assessment,
    ClassWork,
    ClassWorkMark,
    Examination,
    ExamMark,
    GradeBand,
    GradingScale,
    TotalAssessment,
    TeacherAttendance,
    ClassAttendance,
    ClassAttendanceRecord,
    AssessmentReminder,
)
from .services.headmaster import can_change_account, require_account_change
from .widgets import PrivateStudentPhotoInput


class _ReadOnlyAdmin(admin.ModelAdmin):
    """View-only mirror for records that must change through audited workflows."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class TenantStaffQuotaFormMixin:
    def _check_active_staff_quota(self, is_staff_val: bool, is_active_val: bool):
        if not (is_staff_val and is_active_val and settings.TENANCY_ENABLED):
            return
        was_counted = bool(
            self.instance.pk and self.instance.is_staff and self.instance.is_active
        )
        if was_counted:
            return
        from tenancy.entitlements import ensure_quota_available, quota_guard

        user_model = get_user_model()
        try:
            with quota_guard("max_staff"):
                ensure_quota_available(
                    "max_staff",
                    user_model.objects.filter(is_staff=True, is_active=True).count(),
                )
        except ValidationError as error:
            raise forms.ValidationError(error.messages) from error

    def clean(self):
        cleaned = super().clean()
        is_staff_val = cleaned.get("is_staff", getattr(self.instance, "is_staff", False))
        is_active_val = cleaned.get("is_active", getattr(self.instance, "is_active", True))
        self._check_active_staff_quota(bool(is_staff_val), bool(is_active_val))
        return cleaned


class TenantUserChangeForm(TenantStaffQuotaFormMixin, UserChangeForm):
    pass


class TenantUserCreationForm(TenantStaffQuotaFormMixin, UserCreationForm):
    pass


class TenantUserAdmin(AuthUserAdmin):
    form = TenantUserChangeForm
    add_form = TenantUserCreationForm

    # The password page and bulk delete ask these about each account too.
    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and (
            obj is None or can_change_account(request.user, obj)
        )

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and (
            obj is None or can_change_account(request.user, obj)
        )


user_model = get_user_model()
if admin.site.is_registered(user_model):
    admin.site.unregister(user_model)
admin.site.register(user_model, TenantUserAdmin)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "role",
        "is_teacher",
        "department",
        "campus",
        "phone_number",
        "created_at",
    )
    list_filter = ("role", "is_teacher", "roll_call_dormitories")
    filter_horizontal = ("roll_call_dormitories",)
    search_fields = (
        "user__username",
        "user__first_name",
        "user__last_name",
        "user__email",
        "phone_number",
    )

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and (
            obj is None or can_change_account(request.user, obj.user)
        )

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and (
            obj is None or can_change_account(request.user, obj.user)
        )

    def save_model(self, request, obj, form, change):
        require_account_change(request.user, target=obj.user, new_role=obj.role)
        previous_role = None
        if change:
            previous_role = UserProfile.objects.get(pk=obj.pk).role
        super().save_model(request, obj, form, change)
        from core.services.staff_account import sync_staff_account_lifecycle

        existing_hm = getattr(obj.user, "housemaster", None)
        sync_staff_account_lifecycle(
            obj.user,
            obj,
            role=obj.role,
            is_teacher=obj.is_teacher,
            phone_number=obj.phone_number,
            department=obj.department,
            department_provided=True,
            house=existing_hm.house if existing_hm else None,
            house_provided=False,
            dormitories=obj.roll_call_dormitories.all(),
            dormitories_provided=False,
            duties_submitted=(previous_role != obj.role),
            actor=request.user,
        )
        if previous_role != obj.role:
            previous_label = (
                UserProfile(role=previous_role).get_role_display()
                if previous_role
                else "No role"
            )
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                description=(
                    f"{obj.user.get_username()}: {previous_label} to "
                    f"{obj.get_role_display()}."
                ),
                details={
                    "username": obj.user.get_username(),
                    "previous_role": previous_role,
                    "role": obj.role,
                },
            )


@admin.register(HouseMaster)
class HouseMasterAdmin(admin.ModelAdmin):
    list_display = (
        "staff_id",
        "full_name",
        "user",
        "house",
        "assigned_dormitory",
        "is_senior_housemaster",
    )
    list_filter = ("is_senior_housemaster", "house")
    search_fields = ("staff_id", "full_name", "user__username", "phone_number")

    def save_model(self, request, obj, form, change):
        tracked_fields = (
            "user_id",
            "house_id",
            "assigned_dormitory_id",
            "is_senior_housemaster",
        )
        previous = HouseMaster.objects.get(pk=obj.pk) if change else None
        changes = {}
        for field_name in tracked_fields:
            old_value = getattr(previous, field_name) if previous else None
            new_value = getattr(obj, field_name)
            if old_value != new_value:
                changes[field_name] = {
                    "from": str(old_value) if old_value is not None else None,
                    "to": str(new_value) if new_value is not None else None,
                }

        super().save_model(request, obj, form, change)
        if changes:
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.HOUSEMASTER_ASSIGNMENT_CHANGED,
                description=f"Housemaster assignment updated for {obj.full_name}.",
                details=changes,
            )


@admin.register(House)
class HouseAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order", "motto", "campus")
    search_fields = ("name", "motto")
    ordering = ("display_order", "name")


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    class StudentForm(forms.ModelForm):
        class Meta:
            model = Student
            fields = "__all__"
            widgets = {"photo": PrivateStudentPhotoInput}

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            # These statuses change only through their own recorded workflows.
            workflow_statuses = (
                Student.EnrollmentStatus.COMPLETED,
                *Student.LEAVER_STATUSES,
            )
            status_field = self.fields.get("status")
            if status_field is None:
                # The page shows the status as read-only text instead.
                return
            if self.instance.status in workflow_statuses:
                status_field.disabled = True
            else:
                status_field.choices = [
                    choice
                    for choice in status_field.choices
                    if choice[0] not in workflow_statuses
                ]

        def clean(self):
            cleaned_data = super().clean()
            from core.services.calendar_guard import get_active_academic_term

            try:
                get_active_academic_term()
            except ValidationError as error:
                raise ValidationError(
                    "Set up an active academic year and term before creating or "
                    f"updating student records. {error.messages[0]}"
                ) from error
            return cleaned_data

    form = StudentForm
    list_display = (
        "admission_no",
        "full_name",
        "gender",
        "residency",
        "status",
        "house",
        "dormitory",
        "room",
        "class_group",
    )
    list_filter = (
        "residency",
        "status",
        "gender",
        "house",
        "dormitory",
        "room",
        "programme",
        "class_group",
    )
    search_fields = (
        "admission_no",
        "full_name",
        "index_number",
        "programme__name",
        "class_group__name",
        "house__name",
        "dormitory__name",
        "room__name",
    )
    list_per_page = 50

    def get_queryset(self, request):
        return self.model.all_objects.get_queryset()

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = list(super().get_readonly_fields(request, obj))
        readonly_fields.extend(("completed_on", "completion_academic_year"))
        if obj is not None and "class_group" not in readonly_fields:
            readonly_fields.append("class_group")
        if (
            obj is not None
            and obj.status
            in (Student.EnrollmentStatus.COMPLETED, *Student.LEAVER_STATUSES)
            and "status" not in readonly_fields
        ):
            readonly_fields.append("status")
        return readonly_fields


@admin.register(StudentStatusRequest)
class StudentStatusRequestAdmin(admin.ModelAdmin):
    list_display = (
        "student",
        "kind",
        "status",
        "effective_on",
        "requested_by_name",
        "decided_by_name",
    )
    list_filter = ("kind", "status")
    search_fields = ("student__full_name", "student__admission_no")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StudentContact)
class StudentContactAdmin(admin.ModelAdmin):
    """Read only: changes go through the contacts page, which keeps the history."""

    list_display = (
        "student",
        "guardian",
        "relationship",
        "can_collect",
        "emergency_order",
        "is_blocked",
    )
    list_filter = ("can_collect", "is_blocked", "relationship")
    search_fields = (
        "student__full_name",
        "student__admission_no",
        "guardian__full_name",
    )
    # Only administrators may read the reason, on the contacts page.
    exclude = ("blocked_reason",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StudentProgressionRecord)
class StudentProgressionRecordAdmin(admin.ModelAdmin):
    list_display = (
        "student",
        "event",
        "academic_year",
        "from_class_group",
        "to_class_group",
        "effective_on",
        "actor",
    )
    list_filter = ("event", "academic_year")
    search_fields = ("student__full_name", "student__admission_no")
    readonly_fields = (
        "student",
        "academic_year",
        "event",
        "from_class_group",
        "to_class_group",
        "effective_on",
        "actor",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Exeat)
class ExeatAdmin(admin.ModelAdmin):
    """Read-only mirror. Decisions must use the audited workflow pages."""

    list_display = (
        "exeat_number",
        "student",
        "exeat_type",
        "expected_departure",
        "expected_return",
        "status",
        "approved_by",
        "approved_by_user",
    )
    list_filter = ("status", "exeat_type", "student__house")
    search_fields = ("exeat_number", "student__full_name", "student__admission_no")
    readonly_fields = tuple(field.name for field in Exeat._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ExeatMovement)
class ExeatMovementAdmin(admin.ModelAdmin):
    """Read-only gate evidence. Movement is recorded by the gate terminal."""

    list_display = (
        "exeat",
        "actual_departure",
        "actual_return",
        "departure_recorded_by",
        "return_recorded_by",
    )
    readonly_fields = tuple(field.name for field in ExeatMovement._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(GateScanLog)
class GateScanLogAdmin(admin.ModelAdmin):
    """Read-only gate scan history."""

    list_display = (
        "created_at",
        "raw_query",
        "scan_result",
        "officer",
        "student",
        "exeat",
        "gate_station",
    )
    list_filter = ("scan_result", "gate_station", "created_at")
    search_fields = (
        "raw_query",
        "student__full_name",
        "student__admission_no",
        "exeat__exeat_number",
        "officer__username",
    )
    readonly_fields = tuple(field.name for field in GateScanLog._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(GateVisitorLog)
class GateVisitorLogAdmin(admin.ModelAdmin):
    list_display = (
        "checked_in_at",
        "visitor_name",
        "visitor_phone",
        "relationship",
        "student",
        "purpose",
        "checked_out_at",
        "gate_station",
    )
    list_filter = ("relationship", "gate_station", "checked_in_at", "checked_out_at")
    search_fields = (
        "visitor_name",
        "visitor_phone",
        "visitor_id_number",
        "student__full_name",
        "student__admission_no",
        "purpose",
        "host_name",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
        "logged_by_name_snapshot",
        "checked_out_by_name_snapshot",
    )

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MovementConcernReport)
class MovementConcernReportAdmin(_ReadOnlyAdmin):
    """Read-only mirror. Staff review reports on the Public concerns page."""

    list_display = ("created_at", "student", "exeat", "status")
    list_filter = ("status", "created_at")
    search_fields = (
        "student__full_name",
        "student__admission_no",
        "details",
    )


@admin.register(ExeatReconciliation)
class ExeatReconciliationAdmin(_ReadOnlyAdmin):
    """Read-only mirror. Reconciliation changes go through the gate workflow."""

    list_display = (
        "exeat",
        "outcome",
        "actual_departure",
        "actual_return",
        "reconciled_by",
        "created_at",
    )
    list_filter = ("outcome", "created_at")
    search_fields = ("exeat__exeat_number", "exeat__student__full_name", "reason")
    readonly_fields = tuple(
        field.name for field in ExeatReconciliation._meta.fields
    )


@admin.register(ParentConversation)
class ParentConversationAdmin(_ReadOnlyAdmin):
    """Read-only mirror. Staff add entries on the student's record."""

    list_display = (
        "student",
        "guardian",
        "academic_term",
        "channel",
        "outcome",
        "follow_up_date",
        "follow_up_completed",
        "recorded_by",
        "created_at",
    )
    list_filter = (
        "channel",
        "initiated_by",
        "outcome",
        "follow_up_completed",
        "academic_term",
    )
    search_fields = (
        "student__full_name",
        "student__admission_no",
        "guardian__full_name",
        "summary",
        "notes",
    )


@admin.register(SMSDelivery)
class SMSDeliveryAdmin(admin.ModelAdmin):
    actions = ("resolve_delivered", "resolve_rejected")
    list_display = (
        "event_type",
        "recipient_name",
        "phone_number",
        "status",
        "provider_reference",
        "attempts",
        "created_at",
    )
    list_filter = ("event_type", "status", "created_at")
    search_fields = (
        "recipient_name",
        "phone_number",
        "exeat__exeat_number",
        "exeat__student__full_name",
    )
    readonly_fields = (
        "exeat",
        "event_type",
        "recipient_name",
        "phone_number",
        "message",
        "status",
        "provider_reference",
        "attempts",
        "last_attempted_at",
        "sent_at",
        "last_error",
        "dedupe_key",
        "scheduled_for",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Resolve selected as provider delivered")
    def resolve_delivered(self, request, queryset):
        from core.services.sms import sms_segment_count
        from tenancy.services.sms_billing import finalize

        resolved = 0
        for delivery in queryset.filter(status=SMSDelivery.Status.AMBIGUOUS):
            if not delivery.provider_reference:
                continue
            with transaction.atomic():
                schema_name = "public"
                delivery.status = SMSDelivery.Status.SENT
                delivery.sent_at = delivery.sent_at or timezone.now()
                delivery.last_error = ""
                delivery.save(update_fields=["status", "sent_at", "last_error", "updated_at"])
                if settings.TENANCY_ENABLED:
                    from django_pgschemas.schema import get_current_schema

                    current = get_current_schema()
                    schema_name = getattr(current, "schema_name", None) if current else None
                    tenant = Tenant.objects.filter(schema_name=schema_name).first()
                    if tenant:
                        finalize(
                            tenant,
                            sms_segment_count(delivery.message),
                            idempotency_key=f"sms-finalize:{delivery.pk}",
                            reserve_key=f"sms-reserve:{delivery.pk}",
                            provider_reference=delivery.provider_reference,
                        )
                PlatformAuditLog.objects.create(
                    action="sms_delivery_manual_resolution",
                    tenant_schema=schema_name or "public",
                    detail=f"SMS delivery {delivery.pk} manually resolved as delivered.",
                    operator=request.user.username,
                    metadata={"resolution": "delivered", "provider_reference": delivery.provider_reference},
                )
                resolved += 1
        self.message_user(request, f"{resolved} ambiguous SMS delivery(s) resolved as delivered.")

    @admin.action(description="Resolve selected as provider rejected")
    def resolve_rejected(self, request, queryset):
        from core.services.sms import sms_segment_count
        from tenancy.services.sms_billing import refund

        resolved = 0
        for delivery in queryset.filter(status=SMSDelivery.Status.AMBIGUOUS):
            with transaction.atomic():
                schema_name = "public"
                delivery.status = SMSDelivery.Status.FAILED
                delivery.last_error = "Provider rejection confirmed by an administrator."
                delivery.save(update_fields=["status", "last_error", "updated_at"])
                if settings.TENANCY_ENABLED:
                    from django_pgschemas.schema import get_current_schema

                    current = get_current_schema()
                    schema_name = getattr(current, "schema_name", None) if current else None
                    tenant = Tenant.objects.filter(schema_name=schema_name).first()
                    if tenant:
                        refund(
                            tenant,
                            sms_segment_count(delivery.message),
                            idempotency_key=f"sms-refund:{delivery.pk}",
                            reserve_key=f"sms-reserve:{delivery.pk}",
                            provider_reference=delivery.provider_reference,
                            reason="Confirmed provider rejection by administrator.",
                            created_by=request.user.username,
                        )
                PlatformAuditLog.objects.create(
                    action="sms_delivery_manual_resolution",
                    tenant_schema=schema_name or "public",
                    detail=f"SMS delivery {delivery.pk} manually resolved as rejected.",
                    operator=request.user.username,
                    metadata={"resolution": "rejected", "provider_reference": delivery.provider_reference},
                )
                resolved += 1
        self.message_user(request, f"{resolved} ambiguous SMS delivery(s) resolved as rejected.")


@admin.register(TenantSMSWallet)
class TenantSMSWalletAdmin(admin.ModelAdmin):
    list_display = ("tenant", "balance_segments", "balance_amount", "currency", "updated_at")
    search_fields = ("tenant__schema_name", "tenant__name")
    readonly_fields = (
        "tenant",
        "balance_segments",
        "balance_amount",
        "currency",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SMSTransaction)
class SMSTransactionAdmin(admin.ModelAdmin):
    list_display = (
        "tenant",
        "tx_type",
        "status",
        "segments",
        "amount",
        "provider_reference",
        "created_at",
    )
    list_filter = ("tx_type", "status", "tenant")
    search_fields = (
        "tenant__schema_name",
        "tenant__name",
        "provider_reference",
        "idempotency_key",
    )
    readonly_fields = tuple(field.name for field in SMSTransaction._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SMSConfiguration)
class SMSConfigurationAdmin(admin.ModelAdmin):
    list_display = ("enabled", "updated_at")
    fields = ("enabled", "updated_at")
    readonly_fields = ("enabled", "updated_at")

    def has_add_permission(self, request):
        return not SMSConfiguration.objects.filter(pk=1).exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        if SMSConfiguration.objects.filter(pk=1).exists():
            from django.shortcuts import redirect
            from django.urls import reverse

            return redirect(reverse("admin:core_smsconfiguration_change", args=[1]))
        return super().changelist_view(request, extra_context)


@admin.register(AcademicPeriod)
class AcademicPeriodAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "period_type",
        "start_date",
        "end_date",
        "applies_to_level",
        "is_active",
    )
    list_filter = ("period_type", "applies_to_level", "is_active")
    search_fields = ("name",)


@admin.register(ExeatCategory)
class ExeatCategoryAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "allows_restricted_override",
        "maximum_duration_hours",
        "is_active",
    )
    list_filter = ("allows_restricted_override", "is_active")
    search_fields = ("name", "code", "legacy_exeat_type")


@admin.register(ExeatConfirmation)
class ExeatConfirmationAdmin(_ReadOnlyAdmin):
    list_display = ("exeat", "confirmation_type", "status", "requested_role", "confirmed_at")
    list_filter = ("status", "requested_role")
    search_fields = ("exeat__exeat_number", "confirmation_type")


@admin.register(AcademicTerm)
class AcademicTermAdmin(admin.ModelAdmin):
    list_display = (
        "academic_year",
        "term",
        "level",
        "start_date",
        "end_date",
        "is_current",
    )
    list_filter = ("academic_year", "term", "level", "is_current")

    def save_model(self, request, obj, form, change):
        tracked_fields = (
            "academic_year_id",
            "term",
            "level",
            "start_date",
            "end_date",
            "is_current",
        )
        previous = (
            AcademicTerm.objects.select_related("academic_year").get(pk=obj.pk)
            if change
            else None
        )
        old_values = {
            field_name: (
                getattr(previous, field_name).isoformat()
                if previous and field_name in {"start_date", "end_date"}
                else (
                    str(getattr(previous, field_name))
                    if previous and field_name.endswith("_id")
                    else getattr(previous, field_name) if previous else None
                )
            )
            for field_name in tracked_fields
        }
        replaced_active_terms = list(
            AcademicTerm.objects.filter(level=obj.level, is_current=True)
            .exclude(pk=obj.pk)
            .values_list("pk", flat=True)
        )

        super().save_model(request, obj, form, change)
        new_values = {
            field_name: (
                getattr(obj, field_name).isoformat()
                if field_name in {"start_date", "end_date"}
                else (
                    str(getattr(obj, field_name))
                    if field_name.endswith("_id")
                    else getattr(obj, field_name)
                )
            )
            for field_name in tracked_fields
        }
        if old_values != new_values:
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.ACADEMIC_TERM_CHANGED,
                description=f"Academic term {obj} saved in Django Admin.",
                details={
                    "from": old_values,
                    "to": new_values,
                    "replaced_active_terms": [
                        str(term_id) for term_id in replaced_active_terms
                    ],
                },
            )


@admin.register(SchoolConfiguration)
class SchoolConfigurationAdmin(admin.ModelAdmin):
    fields = (
        "name",
        "short_name",
        "logo",
        "address",
        "contact_number",
        "legal_name",
        "school_code",
        "ges_code",
        "enabled_levels",
        "ownership_category",
        "residency_mode",
        "timezone",
        "currency",
        "language_code",
        "locale",
        "exeat_allowed_start_hour",
        "exeat_allowed_end_hour",
        "gate_departure_grace_minutes",
        "show_jhs_class_position",
        "updated_at",
    )
    readonly_fields = ("updated_at",)

    def has_add_permission(self, request):
        return not SchoolConfiguration.objects.filter(pk=1).exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        if SchoolConfiguration.objects.filter(pk=1).exists():
            from django.shortcuts import redirect
            from django.urls import reverse

            return redirect(reverse("admin:core_schoolconfiguration_change", args=[1]))
        return super().changelist_view(request, extra_context)

    def save_model(self, request, obj, form, change):
        tracked_fields = (
            "name",
            "short_name",
            "logo",
            "address",
            "contact_number",
            "legal_name",
            "school_code",
            "ges_code",
            "enabled_levels",
            "ownership_category",
            "residency_mode",
            "timezone",
            "currency",
            "language_code",
            "locale",
            "exeat_allowed_start_hour",
            "exeat_allowed_end_hour",
            "gate_departure_grace_minutes",
            "show_jhs_class_position",
        )
        previous = SchoolConfiguration.objects.get(pk=obj.pk) if change else None
        changes = {}
        for field_name in tracked_fields:
            old_value = (
                getattr(previous, field_name).name
                if (previous and field_name == "logo")
                else getattr(previous, field_name) if previous else None
            )
            new_value = (
                getattr(obj, field_name).name
                if field_name == "logo"
                else getattr(obj, field_name)
            )
            if old_value != new_value:
                changes[field_name] = {"from": old_value, "to": new_value}

        super().save_model(request, obj, form, change)
        if changes:
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
                description="School identity settings updated.",
                details=changes,
            )


@admin.register(ConfigurationAuditLog)
class ConfigurationAuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "event", "description")
    list_filter = ("event", "created_at")
    search_fields = ("description", "actor__username")
    readonly_fields = ("actor", "event", "description", "details", "created_at")
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        profile = get_user_profile(request.user)
        return bool(
            request.user.is_active
            and request.user.is_staff
            and (
                request.user.is_superuser
                or (profile and profile.has_role(StaffRole.ADMIN))
            )
        )


@admin.register(DisciplinaryRecord)
class DisciplinaryRecordAdmin(admin.ModelAdmin):
    list_display = (
        "student",
        "offense",
        "severity",
        "is_corrected",
        "action_taken",
        "logged_by",
        "corrected_by",
        "corrected_at",
        "created_at",
    )
    readonly_fields = (
        "roll_call_entry",
        "roll_call_follow_up",
        "corrected_by",
        "corrected_at",
        "correction_note",
    )


@admin.register(RollCallSession)
class RollCallSessionAdmin(_ReadOnlyAdmin):
    list_display = (
        "house",
        "dormitory",
        "session_type",
        "date",
        "conducted_by",
        "status",
    )
    list_filter = ("session_type", "status", "house", "date")
    search_fields = ("house__name", "dormitory__name", "conducted_by__full_name")


@admin.register(RollCallEntry)
class RollCallEntryAdmin(_ReadOnlyAdmin):
    list_display = (
        "session",
        "student",
        "status",
        "status_source",
        "remarks",
        "gate_conflict_at",
    )
    list_filter = ("status", "session__house", "session__date")
    search_fields = ("student__full_name", "student__admission_no", "remarks")


@admin.register(RollCallAbsenceFollowUp)
class RollCallAbsenceFollowUpAdmin(_ReadOnlyAdmin):
    list_display = ("entry", "status", "reported_by", "resolved_by", "resolved_at")
    list_filter = ("status", "entry__session__house", "entry__session__date")
    search_fields = (
        "entry__student__full_name",
        "entry__student__admission_no",
        "resolution_note",
    )
    readonly_fields = (
        "entry",
        "status",
        "reported_by",
        "resolved_by",
        "resolved_at",
        "resolution_note",
        "resulting_status",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


admin.site.register(
    [
        Programme,
        Dormitory,
        DormitoryRoom,
        Guardian,
    ]
)


@admin.register(Campus)
class CampusAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "residency_mode", "is_main", "is_active")
    list_filter = ("is_active", "residency_mode", "is_main")
    search_fields = ("name", "code", "address", "contact")


@admin.register(ClassGroup)
class ClassGroupAdmin(admin.ModelAdmin):
    list_display = ("name", "school_level", "grade_number", "stream", "programme", "campus")
    list_filter = ("school_level", "campus")
    search_fields = ("name", "programme__name")


@admin.register(AcademicYear)
class AcademicYearAdmin(admin.ModelAdmin):
    list_display = ("name", "start_date", "end_date", "is_current")
    readonly_fields = ("students_phased_out_at",)


@admin.register(OperationalSettings)
class OperationalSettingsAdmin(admin.ModelAdmin):
    list_display = (
        "roll_call_timeout_minutes",
        "late_return_incident_after_minutes",
        "senior_housemaster_escalation_after_minutes",
        "headmaster_escalation_after_minutes",
        "gate_duty_enforcement_enabled",
        "updated_at",
    )

    def has_add_permission(self, request):
        return OperationalSettings.objects.filter(pk=1).exists() is False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(GateDutyAssignment)
class GateDutyAssignmentAdmin(_ReadOnlyAdmin):
    list_display = (
        "user",
        "gate_name",
        "starts_at",
        "ends_at",
        "is_temporary",
        "approved_by",
        "cancelled_at",
    )
    list_filter = ("gate_name", "is_temporary", "cancelled_at")
    search_fields = ("user__username", "user__first_name", "user__last_name")


@admin.register(DormitoryCapacityException)
class DormitoryCapacityExceptionAdmin(_ReadOnlyAdmin):
    list_display = (
        "dormitory",
        "additional_capacity",
        "starts_at",
        "ends_at",
        "approved_by",
        "cancelled_at",
    )
    list_filter = ("dormitory__house", "cancelled_at")
    search_fields = ("dormitory__name", "reason")


@admin.register(ExeatReview)
class ExeatReviewAdmin(_ReadOnlyAdmin):
    list_display = (
        "exeat",
        "review_type",
        "status",
        "authorized_by",
        "due_at",
        "reviewed_by",
        "reviewed_at",
    )
    list_filter = ("review_type", "status")
    search_fields = ("exeat__exeat_number", "exeat__student__full_name")


@admin.register(ExeatScheduleChange)
class ExeatScheduleChangeAdmin(_ReadOnlyAdmin):
    list_display = (
        "exeat",
        "change_type",
        "previous_departure",
        "new_departure",
        "changed_by",
        "created_at",
    )
    list_filter = ("change_type",)
    search_fields = ("exeat__exeat_number", "exeat__student__full_name", "reason")


@admin.register(LateReturnIncident)
class LateReturnIncidentAdmin(_ReadOnlyAdmin):
    list_display = (
        "student",
        "exeat",
        "expected_return",
        "actual_return",
        "escalation_level",
        "status",
        "owner",
    )
    list_filter = ("status", "escalation_level")
    search_fields = ("student__full_name", "student__admission_no", "exeat__exeat_number")


@admin.register(RollCallCorrection)
class RollCallCorrectionAdmin(_ReadOnlyAdmin):
    list_display = (
        "entry",
        "previous_status",
        "requested_status",
        "requires_second_approval",
        "status",
        "requested_by",
        "reviewed_by",
        "created_at",
    )
    list_filter = ("status", "requires_second_approval")
    search_fields = (
        "entry__student__full_name",
        "entry__student__admission_no",
        "reason",
    )


@admin.register(StaffNotification)
class StaffNotificationAdmin(_ReadOnlyAdmin):
    list_display = ("user", "kind", "title", "read_at", "created_at")
    list_filter = ("kind", "read_at")
    search_fields = ("user__username", "title", "message")


@admin.register(AuditEvent)
class AuditEventAdmin(_ReadOnlyAdmin):
    list_display = ("created_at", "actor", "action", "target_type", "summary")
    list_filter = ("action", "created_at")
    search_fields = ("summary", "target_type", "target_id", "actor__username")


@admin.register(DataExportLog)
class DataExportLogAdmin(_ReadOnlyAdmin):
    list_display = (
        "created_at",
        "actor",
        "report_name",
        "file_format",
        "row_count",
        "purpose",
    )
    list_filter = ("file_format", "created_at")
    search_fields = ("report_name", "purpose", "actor__username")


@admin.register(DisputeCase)
class DisputeCaseAdmin(_ReadOnlyAdmin):
    list_display = (
        "reference",
        "student",
        "category",
        "status",
        "outcome",
        "assigned_to",
        "raised_by",
        "created_at",
    )
    list_filter = ("category", "status", "outcome")
    search_fields = (
        "reference",
        "student__full_name",
        "student__admission_no",
        "details",
    )


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "head", "created_at")
    search_fields = ("name", "code", "head__user__username")
    filter_horizontal = ("programmes",)


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "short_name",
        "code",
        "category",
        "department",
        "default_weekly_slots",
        "split_strategy",
        "is_examinable",
    )
    list_filter = ("category", "department", "split_strategy", "is_examinable")
    search_fields = ("name", "short_name", "code")
    filter_horizontal = ("programmes",)


@admin.register(FormMasterAssignment)
class FormMasterAssignmentAdmin(admin.ModelAdmin):
    list_display = (
        "academic_year",
        "class_group",
        "teacher",
        "is_active",
        "notified_at",
        "assigned_by",
    )
    list_filter = ("academic_year", "is_active")
    search_fields = ("class_group__name", "teacher__user__username", "teacher__user__first_name", "teacher__user__last_name")


@admin.register(TimeTable)
class TimeTableAdmin(admin.ModelAdmin):
    list_display = (
        "academic_year",
        "title",
        "status",
        "planned_generation_date",
        "preference_window_open",
        "preference_deadline",
        "last_generated_at",
    )
    list_filter = ("status", "preference_window_open")


@admin.register(TimeSlot)
class TimeSlotAdmin(admin.ModelAdmin):
    list_display = ("timetable", "order", "label", "start", "end", "type")
    list_filter = ("timetable", "type")
    ordering = ("timetable", "order")


@admin.register(Period)
class PeriodAdmin(admin.ModelAdmin):
    list_display = ("timetable", "day", "timeslot")
    list_filter = ("timetable", "day")


@admin.register(SubjectAllocation)
class SubjectAllocationAdmin(admin.ModelAdmin):
    list_display = ("academic_year", "form", "subject", "required_slots", "split_strategy_override")
    list_filter = ("academic_year", "form")
    search_fields = ("subject__name", "subject__code")


@admin.register(ParallelSubjectGroup)
class ParallelSubjectGroupAdmin(admin.ModelAdmin):
    list_display = ("academic_year", "class_group", "name")
    list_filter = ("academic_year",)
    filter_horizontal = ("subjects",)


@admin.register(StudentSubjectChoice)
class StudentSubjectChoiceAdmin(admin.ModelAdmin):
    """Read-only: the subject choices page applies the rules and keeps the history."""

    list_display = ("academic_year", "student", "subject", "class_group", "recorded_by")
    list_filter = ("academic_year", "subject")
    list_select_related = ("academic_year", "student", "subject", "class_group", "recorded_by")
    search_fields = ("student__full_name", "student__admission_no", "subject__name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(TeacherClassification)
class TeacherClassificationAdmin(admin.ModelAdmin):
    list_display = (
        "academic_year",
        "class_group",
        "subject",
        "teacher",
        "joint_group",
        "notified_at",
    )
    list_filter = ("academic_year", "subject__department")
    search_fields = (
        "class_group__name",
        "subject__name",
        "subject__code",
        "teacher__user__username",
        "joint_group",
    )


@admin.register(TeacherPreference)
class TeacherPreferenceAdmin(admin.ModelAdmin):
    list_display = ("academic_year", "teacher", "preferred_days", "updated_at")
    list_filter = ("academic_year",)
    filter_horizontal = ("preferred_timeslots", "preferred_periods")


@admin.register(ReservedPeriod)
class ReservedPeriodAdmin(admin.ModelAdmin):
    list_display = ("timetable", "name", "short_code", "day", "timeslot", "applies_to_level")
    list_filter = ("timetable", "day", "applies_to_level")


@admin.register(Schedule)
class ScheduleAdmin(admin.ModelAdmin):
    list_display = (
        "timetable",
        "class_group",
        "period",
        "subject",
        "teacher",
        "reserved_label",
        "is_parallel",
        "joint_group",
    )
    list_filter = ("timetable", "period__day", "is_parallel")
    search_fields = ("class_group__name", "subject__name", "teacher__user__username", "reserved_label")


@admin.register(TimetableGenerationReport)
class TimetableGenerationReportAdmin(_ReadOnlyAdmin):
    list_display = (
        "academic_year",
        "status",
        "fitness_score",
        "critical_conflicts",
        "high_severity_issues",
        "preferences_satisfied",
        "preferences_overridden",
        "created_at",
    )
    list_filter = ("status", "academic_year")


@admin.register(LessonAttendance)
class LessonAttendanceAdmin(admin.ModelAdmin):
    list_display = ("date", "class_group", "subject", "teacher", "period", "topic_taught")
    list_filter = ("academic_year", "date", "class_group")
    search_fields = ("class_group__name", "subject__name", "topic_taught")


@admin.register(LessonAttendanceRecord)
class LessonAttendanceRecordAdmin(admin.ModelAdmin):
    list_display = ("attendance", "student", "status")
    list_filter = ("status",)
    search_fields = ("student__full_name", "student__admission_no")


class ViewOnlyMarksAdmin(admin.ModelAdmin):
    """Marks change only in the gradebook, which checks approval and keeps history."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MarkChange)
class MarkChangeAdmin(ViewOnlyMarksAdmin):
    list_display = (
        "created_at", "assessment", "student", "component", "old_entry", "new_entry",
        "changed_by",
    )
    list_select_related = (
        "assessment__class_group", "assessment__subject", "student", "changed_by",
    )
    search_fields = ("student__full_name", "student__admission_no", "component")
    date_hierarchy = "created_at"


@admin.register(Assessment)
class AssessmentAdmin(ViewOnlyMarksAdmin):
    list_display = (
        "academic_year",
        "academic_term",
        "class_group",
        "subject",
        "teacher",
        "classwork_percentage",
        "exam_percentage",
        "is_locked",
    )
    list_filter = ("academic_year", "academic_term", "is_locked")


@admin.register(ClassWork)
class ClassWorkAdmin(ViewOnlyMarksAdmin):
    list_display = ("title", "assessment", "max_score", "date_conducted")


@admin.register(ClassWorkMark)
class ClassWorkMarkAdmin(ViewOnlyMarksAdmin):
    list_display = ("classwork", "student", "score", "status")


@admin.register(Examination)
class ExaminationAdmin(ViewOnlyMarksAdmin):
    list_display = ("title", "assessment", "max_score", "date_conducted")


@admin.register(ExamMark)
class ExamMarkAdmin(ViewOnlyMarksAdmin):
    list_display = ("examination", "student", "score", "status")


class GradeBandFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        minimums = [
            form.cleaned_data["minimum_score"]
            for form in self.forms
            if form.cleaned_data and not form.cleaned_data.get("DELETE")
        ]
        if min(minimums, default=None) != 0:
            raise ValidationError(
                "Add a lowest grade that starts at 0, so that every score has a grade."
            )


class GradeBandInline(admin.TabularInline):
    model = GradeBand
    formset = GradeBandFormSet
    fields = ("grade", "remark", "minimum_score")
    extra = 1


@admin.register(GradingScale)
class GradingScaleAdmin(admin.ModelAdmin):
    list_display = ("school_level", "updated_at")
    inlines = (GradeBandInline,)


@admin.register(TotalAssessment)
class TotalAssessmentAdmin(ViewOnlyMarksAdmin):
    list_display = (
        "assessment",
        "student",
        "scaled_classwork_score",
        "scaled_exam_score",
        "total_score",
        "grade",
        "position",
    )
    list_filter = ("grade",)
    search_fields = ("student__full_name", "student__admission_no")


@admin.register(TeacherAttendance)
class TeacherAttendanceAdmin(admin.ModelAdmin):
    list_display = ("date", "teacher", "department", "status", "check_in_time", "recorded_by")
    list_filter = ("academic_year", "status", "date", "department")
    search_fields = ("teacher__user__username", "teacher__user__first_name", "teacher__user__last_name")


@admin.register(ClassAttendance)
class ClassAttendanceAdmin(admin.ModelAdmin):
    list_display = ("date", "class_group", "academic_year", "marked_by")
    list_filter = ("academic_year", "date", "class_group")


@admin.register(ClassAttendanceRecord)
class ClassAttendanceRecordAdmin(admin.ModelAdmin):
    list_display = ("attendance", "student", "status")
    list_filter = ("status",)
    search_fields = ("student__full_name", "student__admission_no")


@admin.register(AssessmentReminder)
class AssessmentReminderAdmin(admin.ModelAdmin):
    list_display = ("title", "teacher", "class_group", "subject", "due_date", "is_completed")
    list_filter = ("academic_year", "is_completed", "due_date")
    search_fields = ("title", "teacher__user__username", "class_group__name", "subject__name")


