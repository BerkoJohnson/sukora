from django.urls import path
from . import billing_views, support_views, teacher_views, timetable_views, views
from .services.guardian_decisions import DECISION_PATH_PREFIX

app_name = "core"

urlpatterns = [
    path("login/", views.StaffLoginView.as_view(), name="login"),
    path("billing/", billing_views.tenant_billing_view, name="tenant_billing"),
    path("support/", support_views.tenant_support_index, name="tenant_support"),
    path(
        "support/tickets/<int:ticket_id>/",
        support_views.tenant_support_ticket_detail,
        name="tenant_support_ticket_detail",
    ),
    path(
        "support/articles/",
        support_views.tenant_support_articles,
        name="tenant_support_articles",
    ),
    path(
        "support/articles/<slug:slug>/",
        support_views.tenant_support_article_detail,
        name="tenant_support_article_detail",
    ),
    path("webhooks/whatsapp/", views.whatsapp_webhook_view, name="whatsapp_webhook"),
    path(
        "webhooks/sms/inbound/",
        views.sms_inbound_webhook_view,
        name="sms_inbound_webhook",
    ),
    path("", views.dashboard_view, name="dashboard"),
    path("domestic/", views.domestic_head_dashboard_view, name="domestic_head_dashboard"),
    path("workspace/switch/", teacher_views.switch_workspace_view, name="switch_workspace"),
    path("teacher/students/", teacher_views.student_lookup, name="teacher_student_lookup"),
    path("teacher/incidents/", teacher_views.incident_list, name="teacher_incident_list"),
    path("teacher/incidents/new/", teacher_views.incident_create, name="teacher_incident_create"),
    path("teacher/incidents/<uuid:pk>/", teacher_views.incident_detail, name="teacher_incident_detail"),
    # Timetable Studio & Print Views
    path("timetable/", timetable_views.timetable_dashboard_view, name="timetable_dashboard"),
    path("timetable/curriculum/", timetable_views.curriculum_setup_view, name="timetable_curriculum"),
    path("timetable/settings/", timetable_views.timetable_settings_view, name="timetable_settings"),
    path("timetable/generate/", timetable_views.timetable_generate_view, name="timetable_generate"),
    path("timetable/generate/status/", timetable_views.timetable_generation_status_view, name="timetable_generate_status"),
    path("timetable/notify-teachers/", timetable_views.timetable_notify_teachers_view, name="timetable_notify_teachers"),
    path("timetable/class/<uuid:class_pk>/", timetable_views.classroom_timetable_view, name="classroom_timetable"),
    path("timetable/class/<uuid:class_pk>/slot/", timetable_views.timetable_update_slot_view, name="timetable_update_slot"),
    path("timetable/teacher/<uuid:teacher_pk>/", timetable_views.teacher_timetable_view, name="teacher_timetable"),
    path("timetable/print/class/<uuid:class_pk>/", timetable_views.print_classroom_timetable_view, name="print_classroom_timetable"),
    path("timetable/print/teacher/<uuid:teacher_pk>/", timetable_views.print_teacher_timetable_view, name="print_teacher_timetable"),
    path("timetable/print/all/", timetable_views.print_all_timetables_view, name="print_all_timetables"),
    # Teaching & Learning / Governance Workspaces
    path("teaching/", teacher_views.teaching_hub_view, name="teaching_hub"),
    path("teachers/dashboard/", teacher_views.teaching_hub_view, name="teachers_dashboard_alias"),
    path("teaching/preferences/", teacher_views.teacher_preferences_view, name="teacher_preferences"),
    path("teaching/hod/", teacher_views.hod_dashboard_view, name="hod_dashboard"),
    path("teaching/academic-head/", teacher_views.academic_head_dashboard_view, name="academic_head_dashboard"),
    path("academics/form-master/", teacher_views.form_master_dashboard_view, name="form_master_dashboard"),
    path("teaching/form-master/<uuid:class_pk>/", teacher_views.form_master_detail_view, name="form_master_detail"),
    path("teaching/class/<uuid:class_pk>/subject/<uuid:subject_pk>/attendance/", teacher_views.lesson_attendance_view, name="lesson_attendance"),
    path("teaching/class/<uuid:class_pk>/subject/<uuid:subject_pk>/assessment/", teacher_views.subject_assessment_view, name="subject_assessment"),
    path("exeats/", views.exeat_list_view, name="exeat_list"),
    path(
        "exeats/pending-approvals/",
        views.exeat_approvals_hub_view,
        name="exeat_approvals",
    ),
    path("exeats/new/", views.exeat_create_view, name="exeat_create"),
    path("exeats/<uuid:pk>/", views.exeat_detail_view, name="exeat_detail"),
    path(
        "exeats/<uuid:pk>/review/",
        views.exeat_approval_review_view,
        name="exeat_review",
    ),
    path(
        "exeats/bulk-approve/",
        views.exeat_bulk_approve_view,
        name="exeat_bulk_approve",
    ),
    path(
        "exeats/<uuid:pk>/action/<str:action>/",
        views.exeat_action_view,
        name="exeat_action",
    ),
    path(
        "exeats/<uuid:pk>/guardian-decision/",
        views.exeat_record_guardian_decision_view,
        name="exeat_record_guardian_decision",
    ),
    path(
        "exeats/<uuid:pk>/reissue-guardian-link/",
        views.exeat_reissue_guardian_link_view,
        name="exeat_reissue_guardian_link",
    ),
    path(
        "exeats/<uuid:pk>/confirmation/",
        views.exeat_confirmation_view,
        name="exeat_confirmation",
    ),
    path(
        "exeats/<uuid:pk>/reconcile/",
        views.exeat_reconcile_view,
        name="exeat_reconcile",
    ),
    path(
        "exeats/<uuid:pk>/reschedule/",
        views.exeat_reschedule_view,
        name="exeat_reschedule",
    ),
    path(
        "exeats/<uuid:pk>/override/",
        views.exeat_override_view,
        name="exeat_override",
    ),
    path(
        "exeats/reviews/",
        views.exeat_review_queue_view,
        name="exeat_review_queue",
    ),
    path(
        "exeats/reviews/<uuid:review_pk>/",
        views.exeat_review_decision_view,
        name="exeat_review_decision",
    ),
    path("exeats/search-students/", views.student_search_view, name="student_search"),
    path("houses/", views.house_list_view, name="house_list"),
    path(
        "houses/<uuid:house_pk>/roster/",
        views.house_student_roster_view,
        name="house_roster",
    ),
    path(
        "houses/<uuid:house_pk>/roster/bulk-room/",
        views.house_bulk_room_assignment_view,
        name="house_bulk_room_assignment",
    ),
    path(
        "houses/<uuid:house_pk>/roster/auto-place/",
        views.house_auto_placement_view,
        name="house_auto_placement",
    ),
    path(
        "houses/<uuid:house_pk>/rooms/<uuid:room_pk>/beds/",
        views.house_room_bed_allocation_view,
        name="house_room_bed_allocation",
    ),
    path(
        "houses/<uuid:house_pk>/rooms/<uuid:room_pk>/beds/<int:slot_number>/assign/",
        views.house_assign_vacant_bed_view,
        name="house_assign_vacant_bed",
    ),
    path(
        "houses/<uuid:house_pk>/bunk-chart/",
        views.house_bunk_chart_view,
        name="house_bunk_chart",
    ),
    path("students/", views.student_registry_view, name="student_registry"),
    path(
        "students/house/",
        views.house_student_roster_view,
        name="house_student_roster",
    ),
    path(
        "students/house/<uuid:student_pk>/placement/",
        views.house_student_assignment_view,
        name="house_student_assignment",
    ),
    path("admissions/", views.admission_applications_view, name="admissions"),
    path(
        "admissions/new/",
        views.admission_application_create_view,
        name="admission_create",
    ),
    path(
        "admissions/requirements/",
        views.admission_document_requirements_view,
        name="admission_requirements",
    ),
    path(
        "admissions/requirements/<uuid:requirement_pk>/edit/",
        views.admission_document_requirement_edit_view,
        name="admission_requirement_edit",
    ),
    path(
        "admissions/<uuid:application_pk>/",
        views.admission_application_detail_view,
        name="admission_detail",
    ),
    path(
        "admissions/<uuid:application_pk>/documents/<uuid:document_pk>/",
        views.admission_application_document_update_view,
        name="admission_document_update",
    ),
    path(
        "admissions/<uuid:application_pk>/register/",
        views.student_registration_view,
        name="admission_register",
    ),
    path(
        "admissions/<uuid:application_pk>/decide/",
        views.admission_application_decide_view,
        name="admission_decide",
    ),
    path("students/new/", views.student_registration_view, name="student_create"),
    path("students/promotion/", views.student_promotion_view, name="student_promotion"),
    path(
        "students/registration-options/",
        views.student_registration_options_view,
        name="student_registration_options",
    ),
    path("students/import/", views.student_roster_import_view, name="student_import"),
    path(
        "students/import/template.csv",
        views.student_import_template_view,
        name="student_import_template",
    ),
    path(
        "verify/student/<uuid:token>/",
        views.public_student_exeat_view,
        name="public_student_exeat",
    ),
    path(
        f"{DECISION_PATH_PREFIX}/<str:token>/",
        views.guardian_exeat_decision_view,
        name="guardian_exeat_decision",
    ),
    path(
        "students/<uuid:student_pk>/photo/",
        views.student_photo_view,
        name="student_photo",
    ),
    path(
        "students/<uuid:student_pk>/", views.student_record_view, name="student_record"
    ),
    path(
        "students/<uuid:student_pk>/id-card/",
        views.student_id_card_view,
        name="student_id_card",
    ),
    path(
        "students/<uuid:student_pk>/id-card/replace-qr/",
        views.student_rotate_public_token_view,
        name="student_rotate_public_token",
    ),
    path(
        "students/<uuid:student_pk>/edit/",
        views.student_registration_view,
        name="student_edit",
    ),
    path("conduct/", views.conduct_list_view, name="conduct_list"),
    path("conduct/export/", views.conduct_export_view, name="conduct_export"),
    path("conduct/new/", views.incident_create_view, name="incident_create"),
    path(
        "conduct/<uuid:pk>/detail/", views.incident_detail_view, name="incident_detail"
    ),
    path(
        "operations/roll-call/",
        views.roll_call_sessions_view,
        name="roll_call_sessions",
    ),
    path(
        "operations/sick-bay/",
        views.sick_bay_visits_view,
        name="sick_bay_visits",
    ),
    path(
        "operations/sick-bay/<uuid:visit_pk>/check-out/",
        views.sick_bay_visit_checkout_view,
        name="sick_bay_visit_checkout",
    ),
    path("operations/gate/", views.gate_security_view, name="gate_security"),
    path(
        "operations/gate/dashboard/",
        views.gate_dashboard_view,
        name="gate_dashboard",
    ),
    path(
        "operations/gate/students/",
        views.gate_find_student_view,
        name="gate_find_student",
    ),
    path(
        "operations/roll-call/new/",
        views.roll_call_create_session_view,
        name="roll_call_create",
    ),
    path(
        "operations/roll-call/print-sheet/",
        views.roll_call_print_sheet_view,
        name="roll_call_print_sheet",
    ),
    path(
        "operations/roll-call/<uuid:session_pk>/complete/",
        views.roll_call_complete_session_view,
        name="roll_call_complete",
    ),
    path(
        "operations/roll-call/<uuid:session_pk>/delete/",
        views.roll_call_delete_session_view,
        name="roll_call_delete",
    ),
    path(
        "operations/roll-call/notifications/<uuid:notification_pk>/read/",
        views.roll_call_notification_read_view,
        name="roll_call_notification_read",
    ),
    path(
        "operations/roll-call/<uuid:session_pk>/mark-all-present/",
        views.roll_call_mark_all_present_view,
        name="roll_call_mark_all_present",
    ),
    path(
        "operations/roll-call/entry/<uuid:entry_pk>/",
        views.roll_call_update_entry_view,
        name="roll_call_update_entry",
    ),
    path(
        "operations/roll-call/absence-follow-up/<uuid:follow_up_pk>/",
        views.roll_call_resolve_absence_follow_up_view,
        name="roll_call_resolve_absence_follow_up",
    ),
    path(
        "operations/gate/<uuid:exeat_pk>/<str:action>/",
        views.gate_terminal_action_view,
        name="gate_terminal_action",
    ),
    path(
        "operations/gate/print-sheet/",
        views.gate_print_sheet_view,
        name="gate_print_sheet",
    ),
    path(
        "operations/gate/visitors/",
        views.gate_visitors_view,
        name="gate_visitors",
    ),
    path(
        "operations/gate/visitors/bulk-checkout/",
        views.gate_visitor_bulk_checkout_view,
        name="gate_visitor_bulk_checkout",
    ),
    path(
        "operations/gate/visitors/<uuid:pk>/checkout/",
        views.gate_visitor_checkout_view,
        name="gate_visitor_checkout",
    ),
    path(
        "operations/gate/visitors/print/",
        views.gate_visitors_print_view,
        name="gate_visitors_print",
    ),
    path(
        "operations/gate/verify/", views.gate_verify_pass_view, name="gate_verify_pass"
    ),
    path(
        "operations/gate-duty/",
        views.gate_duty_assignments_view,
        name="gate_duty_assignments",
    ),
    path(
        "operations/gate-duty/<uuid:assignment_pk>/cancel/",
        views.gate_duty_cancel_view,
        name="gate_duty_cancel",
    ),
    path(
        "operations/late-returns/",
        views.late_return_incidents_view,
        name="late_return_incidents",
    ),
    path(
        "operations/late-returns/<uuid:incident_pk>/",
        views.late_return_incident_resolve_view,
        name="late_return_incident_resolve",
    ),
    path(
        "operations/roll-call/corrections/",
        views.roll_call_corrections_view,
        name="roll_call_corrections",
    ),
    path(
        "operations/roll-call/entry/<uuid:entry_pk>/correction/",
        views.roll_call_correction_request_view,
        name="roll_call_correction_request",
    ),
    path(
        "operations/roll-call/corrections/<uuid:correction_pk>/",
        views.roll_call_correction_review_view,
        name="roll_call_correction_review",
    ),
    path(
        "operations/roll-call/corrections/<uuid:correction_pk>/cancel/",
        views.roll_call_correction_cancel_view,
        name="roll_call_correction_cancel",
    ),
    path(
        "operations/capacity-exceptions/",
        views.dormitory_capacity_exceptions_view,
        name="dormitory_capacity_exceptions",
    ),
    path(
        "operations/settings/",
        views.operational_settings_view,
        name="operational_settings",
    ),
    path(
        "configuration/school-identity/",
        views.school_identity_settings_view,
        name="school_identity_settings",
    ),
    path("notifications/", views.notifications_view, name="notifications"),
    path(
        "notifications/<uuid:notification_pk>/read/",
        views.notification_read_view,
        name="notification_read",
    ),
    path("disputes/", views.dispute_cases_view, name="dispute_cases"),
    path("disputes/new/", views.dispute_create_view, name="dispute_create"),
    path(
        "disputes/roll-call-entries/",
        views.dispute_roll_call_entries_view,
        name="dispute_roll_call_entries",
    ),
    path("disputes/exeats/", views.dispute_exeats_view, name="dispute_exeats"),
    path("disputes/<uuid:pk>/", views.dispute_detail_view, name="dispute_detail"),
    path("search/", views.global_search_view, name="global_search"),
    path("reports/", views.reports_dashboard_view, name="reports"),
    path("reports/print/", views.reports_print_view, name="reports_print"),
    path("reports/export/", views.report_export_view, name="report_export"),
    path(
        "reports/scheduled-email/",
        views.scheduled_report_emails_view,
        name="scheduled_report_emails",
    ),
    path("reports/boarding-kpi/", views.boarding_kpi_view, name="boarding_kpi"),
    path(
        "reports/boarding-kpi/export/",
        views.boarding_kpi_export_view,
        name="boarding_kpi_export",
    ),
    path(
        "reports/demographics/",
        views.boarding_demographics_view,
        name="boarding_demographics",
    ),
    path("reports/sms-usage/", views.sms_usage_view, name="sms_usage"),
    path(
        "reports/sms-delivery/<uuid:delivery_pk>/",
        views.sms_delivery_detail_view,
        name="sms_delivery_detail",
    ),
    path("reports/sms-group/", views.group_sms_view, name="group_sms"),
    path("reports/sms-opt-out/", views.sms_opt_out_view, name="sms_opt_out"),
    path("reports/config-audit/", views.config_audit_view, name="config_audit"),
    path("configuration/", views.configuration_hub_view, name="configuration"),
    path(
        "configuration/people/roll-call-access/",
        views.roll_call_staff_assignments_view,
        name="roll_call_staff_assignments",
    ),
    path(
        "configuration/staff/<int:user_id>/send-password-reset/",
        views.send_staff_password_reset_view,
        name="send_staff_password_reset",
    ),
    path(
        "auth/password-reset/confirm/<str:uidb64>/<str:token>/",
        views.staff_password_reset_confirm_view,
        name="password_reset_confirm",
    ),
    path(
        "configuration/save/<str:entity>/",
        views.save_configuration_entity_view,
        name="configuration_entity_create",
    ),
    path(
        "configuration/save/<str:entity>/<str:entity_id>/",
        views.save_configuration_entity_view,
        name="configuration_entity_update",
    ),
    path(
        "configuration/rooms/bulk-create/",
        views.bulk_create_configuration_rooms_view,
        name="configuration_rooms_bulk_create",
    ),
    path(
        "configuration/delete/<str:entity>/<str:entity_id>/",
        views.delete_configuration_entity_view,
        name="configuration_entity_delete",
    ),
    path(
        "configuration/term/<uuid:term_id>/set-active/",
        views.set_active_term_view,
        name="set_active_term",
    ),
    path(
        "configuration/year/<uuid:year_id>/set-active/",
        views.set_active_year_view,
        name="set_active_year",
    ),
    path(
        "configuration/sms/set-enabled/",
        views.set_sms_enabled_view,
        name="set_sms_enabled",
    ),
    path(
        "configuration/whatsapp/set-enabled/",
        views.set_whatsapp_enabled_view,
        name="set_whatsapp_enabled",
    ),
    path(
        "configuration/whatsapp/set-two-way/",
        views.set_whatsapp_two_way_view,
        name="set_whatsapp_two_way",
    ),
    path("whatsapp/inbox/", views.whatsapp_inbox_view, name="whatsapp_inbox"),
    path(
        "whatsapp/inbox/<uuid:pk>/reply/",
        views.whatsapp_reply_view,
        name="whatsapp_reply",
    ),
    path(
        "whatsapp/inbox/<uuid:pk>/resolve/",
        views.whatsapp_resolve_conversation_view,
        name="whatsapp_resolve_conversation",
    ),
    path(
        "configuration/student-id/export/",
        views.create_student_id_export_view,
        name="student_id_export_create",
    ),
    path(
        "configuration/student-id/export/<uuid:export_id>/download/",
        views.download_student_id_export_view,
        name="student_id_export_download",
    ),
    path(
        "teaching/classes/<uuid:class_pk>/broadsheet/",
        teacher_views.class_broadsheet_view,
        name="class_broadsheet",
    ),
    path(
        "teaching/students/<uuid:student_pk>/report-card/",
        teacher_views.student_report_card_view,
        name="student_report_card",
    ),
    path("logout/", views.logout_view, name="logout"),
    path("manifest.webmanifest", views.pwa_manifest_view, name="pwa_manifest"),
    path("sw.js", views.pwa_service_worker_view, name="pwa_service_worker"),
]
