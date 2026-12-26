"""URL map for the versioned mobile API (mounted at ``/api/v1/``)."""
from django.urls import path, re_path

from core.api.views import (
    auth,
    academics,
    conduct,
    configuration,
    configuration_entities,
    dashboard,
    devices,
    exeats,
    gate,
    guardian,
    housing,
    meta,
    notifications,
    operations,
    public_students,
    reports,
    roll_call,
    scheduled_reports,
    search,
    student_status,
    sms,
    sms_optouts,
    campus_care,
    students,
    telemetry,
    whatsapp,
)

app_name = "core_api"

urlpatterns = [
    # Telemetry and client error reporting
    path("telemetry/client-error/", telemetry.report_client_error, name="report_client_error"),

    # Authentication and session lifecycle
    path("auth/login/", auth.login, name="login"),
    path("auth/refresh/", auth.refresh, name="refresh"),
    path("auth/logout/", auth.logout, name="logout"),
    path("auth/logout-all/", auth.logout_all, name="logout_all"),
    path("auth/me/", auth.me, name="me"),
    path("auth/password/", auth.change_password, name="change_password"),
    path("auth/devices/", auth.devices, name="devices"),
    path(
        "auth/devices/<uuid:token_id>/",
        auth.revoke_device,
        name="revoke_device",
    ),
    # Staff onboarding
    path("auth/invites/validate/", auth.validate_invite, name="validate_invite"),
    path("auth/invites/redeem/", auth.redeem_invite, name="redeem_invite"),
    path("staff/invites/", auth.staff_invites, name="staff_invites"),
    path(
        "staff/invites/<uuid:invite_id>/",
        auth.revoke_invite,
        name="revoke_invite",
    ),
    # Bootstrap, reference data, and public guardian consent
    path("meta/", meta.meta, name="meta"),
    path("meta/capabilities/", meta.meta_capabilities, name="meta_capabilities"),
    path("reference/", meta.reference, name="reference"),
    path(
        "public/guardian-decisions/<str:token>/",
        guardian.guardian_decision,
        name="public_guardian_decision",
    ),
    path(
        "public/students/<uuid:token>/pass/",
        public_students.public_student_pass,
        name="public_student_pass",
    ),
    path(
        "configuration/operational-settings/",
        configuration.operational_settings,
        name="operational_settings",
    ),
    path(
        "configuration/sms/",
        configuration.sms_configuration,
        name="sms_configuration",
    ),
    path(
        "configuration/school-identity/",
        configuration.school_identity,
        name="school_identity",
    ),
    path(
        "configuration/staff/",
        configuration.staff_accounts,
        name="staff_accounts",
    ),
    path(
        "configuration/staff/<int:staff_id>/",
        configuration.staff_account_detail,
        name="staff_account_detail",
    ),
    path(
        "configuration/years/<uuid:year_id>/activate/",
        configuration.activate_academic_year,
        name="activate_academic_year",
    ),
    path(
        "configuration/terms/<uuid:term_id>/activate/",
        configuration.activate_academic_term,
        name="activate_academic_term",
    ),
    path(
        "configuration/entities/<str:entity>/",
        configuration_entities.configuration_entities,
        name="configuration_entities",
    ),
    path(
        "configuration/entities/<str:entity>/<uuid:entity_id>/",
        configuration_entities.update_configuration_entity,
        name="configuration_entity_update",
    ),
    path(
        "configuration/entities/<str:entity>/<uuid:entity_id>/delete/",
        configuration_entities.delete_configuration_entity,
        name="configuration_entity_delete",
    ),
    # Students
    path("houses/occupancy/", housing.housing_overview, name="housing_overview"),
    path("students/", students.students, name="students"),
    path("students/register/", students.register_student, name="student_register"),
    path(
        "students/import/preview/",
        students.preview_student_import,
        name="student_import_preview",
    ),
    path(
        "students/import/commit/",
        students.commit_student_import,
        name="student_import_commit",
    ),
    path(
        "students/import/template/",
        students.student_import_template,
        name="student_import_template",
    ),
    path(
        "students/progression/preview/",
        students.preview_student_progression,
        name="student_progression_preview",
    ),
    path(
        "students/progression/confirm/",
        students.confirm_student_progression,
        name="student_progression_confirm",
    ),
    path(
        "students/<uuid:student_id>/allocation/",
        students.update_allocation,
        name="student_allocation",
    ),
    path(
        "students/<uuid:student_id>/edit/",
        students.update_student,
        name="student_edit",
    ),
    path("students/former/", student_status.former_students, name="former_students"),
    path(
        "students/status-requests/",
        student_status.status_requests,
        name="student_status_requests",
    ),
    path(
        "students/status-requests/<uuid:request_id>/",
        student_status.status_request_detail,
        name="student_status_request_detail",
    ),
    path(
        "students/status-requests/<uuid:request_id>/decision/",
        student_status.decide_status_request,
        name="student_status_request_decide",
    ),
    path(
        "students/<uuid:student_id>/status-requests/",
        student_status.student_status_requests,
        name="student_status_request_create",
    ),
    path("students/search/", students.student_search, name="student_search"),
    path("students/lookup/", students.student_lookup, name="student_lookup"),
    path("students/options/", students.student_options, name="student_options"),
    path(
        "students/registration-options/",
        students.student_registration_options,
        name="student_registration_options",
    ),
    path(
        "students/allocation-options/",
        students.allocation_options,
        name="student_allocation_options",
    ),
    path(
        "students/<uuid:student_id>/",
        students.student_detail_view,
        name="student_detail",
    ),
    path(
        "students/<uuid:student_id>/photo/",
        students.student_photo,
        name="student_photo",
    ),
    path(
        "students/<uuid:student_id>/id-card/",
        students.student_id_card,
        name="student_id_card",
    ),
    path(
        "students/id-card-exports/",
        students.create_student_id_export,
        name="student_id_export_create",
    ),
    path(
        "students/id-card-exports/<uuid:export_id>/",
        students.student_id_export_status,
        name="student_id_export_status",
    ),
    path(
        "students/id-card-exports/<uuid:export_id>/download/",
        students.download_student_id_export,
        name="student_id_export_download",
    ),
    path(
        "students/<uuid:student_id>/rotate-public-token/",
        students.rotate_public_token,
        name="rotate_public_token",
    ),
    # Conduct and formal disputes
    path("conduct/", conduct.conduct_records, name="conduct_records"),
    path(
        "conduct/<uuid:record_id>/",
        conduct.conduct_detail,
        name="conduct_detail",
    ),
    path("disputes/", conduct.disputes, name="disputes"),
    path(
        "disputes/<uuid:dispute_id>/",
        conduct.dispute_detail,
        name="dispute_detail",
    ),
    path(
        "disputes/<uuid:dispute_id>/decision/",
        conduct.dispute_decision,
        name="dispute_decision",
    ),
    # Gate operations
    path("gate/overview/", gate.overview, name="gate_overview"),
    path("gate/verify/", gate.verify, name="gate_verify"),
    path("gate/depart/", gate.depart, name="gate_depart"),
    path("gate/return/", gate.record_return, name="gate_return"),
    path(
        "gate/duty-assignments/",
        operations.gate_duty_assignments,
        name="gate_duty_assignments",
    ),
    path(
        "gate/duty-assignments/<uuid:assignment_id>/cancel/",
        operations.cancel_gate_duty_assignment,
        name="gate_duty_assignment_cancel",
    ),
    path(
        "operations/capacity-exceptions/",
        operations.dormitory_capacity_exceptions,
        name="capacity_exceptions",
    ),
    # Late-return investigation and follow-up
    path(
        "late-returns/",
        operations.late_return_incidents,
        name="late_return_incidents",
    ),
    path(
        "late-returns/<uuid:incident_id>/",
        operations.late_return_detail,
        name="late_return_detail",
    ),
    path(
        "late-returns/<uuid:incident_id>/resolve/",
        operations.resolve_late_return,
        name="late_return_resolve",
    ),
    # Exeats
    path("exeats/", exeats.exeats, name="exeats"),
    path(
        "exeats/bulk-approve/",
        exeats.bulk_approve_exeats,
        name="exeat_bulk_approve",
    ),
    path(
        "exeats/reviews/",
        exeats.exeat_review_queue,
        name="exeat_review_queue",
    ),
    path(
        "exeats/reviews/<uuid:review_id>/decision/",
        exeats.decide_review_by_id,
        name="exeat_review_decision",
    ),
    path(
        "exeats/<uuid:exeat_id>/",
        exeats.exeat_detail_view,
        name="exeat_detail",
    ),
    path(
        "exeats/<uuid:exeat_id>/approve/",
        exeats.approve_exeat,
        name="exeat_approve",
    ),
    path(
        "exeats/<uuid:exeat_id>/reject/",
        exeats.reject_exeat,
        name="exeat_reject",
    ),
    path(
        "exeats/<uuid:exeat_id>/confirm/",
        exeats.confirm_exeat,
        name="exeat_confirm",
    ),
    path(
        "exeats/<uuid:exeat_id>/override/",
        exeats.override_exeat,
        name="exeat_override",
    ),
    path(
        "exeats/<uuid:exeat_id>/cancel/",
        exeats.cancel_exeat_view,
        name="exeat_cancel",
    ),
    path(
        "exeats/<uuid:exeat_id>/withdraw/",
        exeats.withdraw_exeat_view,
        name="exeat_withdraw",
    ),
    path(
        "exeats/<uuid:exeat_id>/reschedule/",
        exeats.reschedule_exeat_view,
        name="exeat_reschedule",
    ),
    path(
        "exeats/<uuid:exeat_id>/reconcile/",
        exeats.reconcile_exeat,
        name="exeat_reconcile",
    ),
    path(
        "exeats/<uuid:exeat_id>/review/",
        exeats.decide_review,
        name="exeat_review_decide",
    ),
    # Push devices
    path("devices/", devices.devices, name="push_devices"),
    path("devices/<uuid:device_id>/", devices.device_detail, name="push_device"),
    # Roll call
    path("roll-call/sessions/", roll_call.sessions, name="roll_call_sessions"),
    path(
        "roll-call/sessions/<uuid:session_id>/",
        roll_call.session_detail,
        name="roll_call_session",
    ),
    path(
        "roll-call/sessions/<uuid:session_id>/entries/<uuid:entry_id>/",
        roll_call.update_entry,
        name="roll_call_entry",
    ),
    path(
        "roll-call/sessions/<uuid:session_id>/mark-all-present/",
        roll_call.mark_session_present,
        name="roll_call_mark_all_present",
    ),
    path(
        "roll-call/sessions/<uuid:session_id>/complete/",
        roll_call.complete_session,
        name="roll_call_complete",
    ),
    path(
        "roll-call/sessions/<uuid:session_id>/void/",
        roll_call.void_session,
        name="roll_call_void",
    ),
    path(
        "roll-call/absence-follow-ups/<uuid:follow_up_id>/resolve/",
        roll_call.resolve_absence_follow_up_view,
        name="roll_call_absence_follow_up_resolve",
    ),
    path(
        "roll-call/sessions/<uuid:session_id>/entries/<uuid:entry_id>/corrections/",
        roll_call.request_correction,
        name="roll_call_correction_request",
    ),
    path(
        "roll-call/corrections/",
        roll_call.corrections,
        name="roll_call_corrections",
    ),
    path(
        "roll-call/corrections/<uuid:correction_id>/",
        roll_call.correction_detail,
        name="roll_call_correction",
    ),
    path(
        "roll-call/corrections/<uuid:correction_id>/decision/",
        roll_call.decide_correction,
        name="roll_call_correction_decision",
    ),
    path(
        "roll-call/corrections/<uuid:correction_id>/cancel/",
        roll_call.cancel_correction,
        name="roll_call_correction_cancel",
    ),
    # Notifications
    path("notifications/", notifications.notifications, name="notifications"),
    path(
        "notifications/read-all/",
        notifications.mark_all_read,
        name="notifications_read_all",
    ),
    path(
        "notifications/<str:notification_id>/read/",
        notifications.mark_read,
        name="notification_read",
    ),
    # Reporting, audit history, and guardian SMS campaigns
    path("reports/", reports.reports, name="reports"),
    path(
        "reports/boarding-kpi/",
        reports.boarding_kpi,
        name="boarding_kpi",
    ),
    path(
        "reports/boarding-kpi/export/",
        reports.export_boarding_kpi,
        name="boarding_kpi_export",
    ),
    path(
        "reports/demographics/",
        reports.boarding_demographics,
        name="boarding_demographics",
    ),
    path("reports/sms-usage/", reports.sms_usage, name="sms_usage"),
    path(
        "reports/config-audit/",
        reports.configuration_audit,
        name="configuration_audit",
    ),
    path("reports/export/", reports.export_report, name="report_export"),
    path(
        "reports/scheduled-emails/",
        scheduled_reports.scheduled_report_emails,
        name="scheduled_report_emails",
    ),
    path(
        "reports/scheduled-emails/<int:subscription_id>/deactivate/",
        scheduled_reports.deactivate_scheduled_report_email,
        name="scheduled_report_email_deactivate",
    ),
    path("audit/events/", reports.audit_events, name="audit_events"),
    path(
        "sms/campaigns/preview/",
        sms.preview_campaign,
        name="sms_campaign_preview",
    ),
    path(
        "sms/campaigns/emergency/",
        sms.send_emergency_campaign,
        name="sms_campaign_emergency",
    ),
    path("sms/campaigns/", sms.campaigns, name="sms_campaigns"),
    path(
        "sms/campaigns/<uuid:campaign_id>/emergency-review/",
        sms.review_emergency_campaign,
        name="sms_campaign_emergency_review",
    ),
    path(
        "sms/campaigns/<uuid:campaign_id>/decision/",
        sms.decide_campaign,
        name="sms_campaign_decision",
    ),
    path("sms/opt-outs/", sms_optouts.sms_opt_outs, name="sms_opt_outs"),
    path(
        "sms/opt-outs/<uuid:opt_out_id>/revoke/",
        sms_optouts.revoke_sms_opt_out,
        name="sms_opt_out_revoke",
    ),
    # Home summary
    path("dashboard/", dashboard.dashboard, name="dashboard"),
    path("academics/timetable/", academics.my_timetable, name="academics_timetable"),
    path(
        "academics/classes/<uuid:class_group_id>/attendance/",
        academics.class_attendance,
        name="academics_class_attendance",
    ),
    path(
        "academics/classes/<uuid:class_group_id>/subjects/<uuid:subject_id>/attendance/",
        academics.lesson_attendance,
        name="academics_lesson_attendance",
    ),
    path(
        "academics/classes/<uuid:class_group_id>/subjects/<uuid:subject_id>/assessments/",
        academics.subject_assessment_summary,
        name="academics_subject_assessments",
    ),
    path(
        "academics/conduct/referrals/",
        academics.submit_incident_referral,
        name="academics_incident_referral",
    ),
    path("sick-bay/", campus_care.sick_bay_visits, name="sick_bay_visits"),
    path(
        "sick-bay/<uuid:visit_id>/checkout/",
        campus_care.sick_bay_checkout,
        name="sick_bay_checkout",
    ),
    path("gate/visitors/", campus_care.gate_visitors, name="gate_visitors"),
    path(
        "gate/visitors/bulk-checkout/",
        campus_care.gate_visitors_bulk_checkout,
        name="gate_visitors_bulk_checkout",
    ),
    path(
        "gate/visitors/<uuid:visitor_id>/checkout/",
        campus_care.gate_visitor_checkout,
        name="gate_visitor_checkout",
    ),
    path(
        "whatsapp/conversations/",
        whatsapp.whatsapp_inbox,
        name="whatsapp_conversations",
    ),
    path(
        "whatsapp/conversations/<uuid:conversation_id>/",
        whatsapp.whatsapp_detail,
        name="whatsapp_conversation_detail",
    ),
    path(
        "whatsapp/conversations/<uuid:conversation_id>/reply/",
        whatsapp.whatsapp_reply,
        name="whatsapp_conversation_reply",
    ),
    path(
        "whatsapp/conversations/<uuid:conversation_id>/resolve/",
        whatsapp.whatsapp_resolve,
        name="whatsapp_conversation_resolve",
    ),
    path("search/", search.global_search, name="global_search"),
    # Public (unauthenticated)
    path("public/school/", meta.public_school, name="public_school"),
    path("public/schools/", meta.public_schools, name="public_schools"),
    # Unknown API routes must return JSON, never the web HTML 404 page.
    re_path(r"^.*$", meta.not_found, name="not_found"),
]
