from django.urls import path

from .views import approvals, money, officers, reports, school

app_name = "pta"

# Names start with "pta_" because core.permissions maps routes to workspaces by
# name alone, across apps. Names with "pta_school" are the school's own pages;
# PTA accounts cannot open them, and school staff cannot open the others.
urlpatterns = [
    path("", officers.home_view, name="pta_home"),
    path("history/", officers.history_view, name="pta_history"),
    path("officers/", officers.officers_view, name="pta_officers"),
    path(
        "officers/new/<slug:position>/",
        officers.officer_create_view,
        name="pta_officer_create",
    ),
    path(
        "officers/<uuid:officer_pk>/link/",
        officers.officer_link_view,
        name="pta_officer_link",
    ),
    path(
        "officers/<uuid:officer_pk>/end/",
        officers.officer_end_view,
        name="pta_officer_end",
    ),
    path("how-to-pay/", officers.payment_details_view, name="pta_payment_details"),
    path("collection/", officers.collection_view, name="pta_collection"),
    # Projects and dues
    path("projects/", money.projects_view, name="pta_projects"),
    path("projects/new/", money.project_form_view, name="pta_project_create"),
    path(
        "projects/<uuid:project_pk>/", money.project_form_view, name="pta_project_edit"
    ),
    path("dues/", money.dues_view, name="pta_dues"),
    path("dues/new/", money.due_create_view, name="pta_due_create"),
    path("dues/<uuid:due_pk>/", money.due_view, name="pta_due"),
    path(
        "dues/<uuid:due_pk>/students/",
        money.due_students_view,
        name="pta_due_students",
    ),
    path(
        "dues/<uuid:due_pk>/students/add/",
        money.due_add_students_view,
        name="pta_due_add_students",
    ),
    path("dues/<uuid:due_pk>/open/", money.due_open_view, name="pta_due_open"),
    path("students/<uuid:charge_pk>/", money.charge_view, name="pta_charge"),
    path(
        "students/<uuid:charge_pk>/pay/",
        money.dues_payment_view,
        name="pta_dues_payment",
    ),
    # Money in and where it is
    path("receipts/", money.receipts_view, name="pta_receipts"),
    path("receipts/<uuid:receipt_pk>/", money.receipt_view, name="pta_receipt"),
    path("donations/new/", money.donation_create_view, name="pta_donation_create"),
    path("accounts/", money.accounts_view, name="pta_accounts"),
    path(
        "accounts/brought-forward/", money.opening_create_view, name="pta_opening_create"
    ),
    path("accounts/move/", money.transfer_create_view, name="pta_transfer_create"),
    path("accounts/check/", money.check_create_view, name="pta_check_create"),
    # Spending and approvals
    path("spending/", approvals.spending_list_view, name="pta_spending_list"),
    path("spending/new/", approvals.spending_create_view, name="pta_spending_create"),
    path("spending/<uuid:spending_pk>/", approvals.spending_view, name="pta_spending"),
    path(
        "spending/<uuid:spending_pk>/photo/",
        approvals.spending_photo_view,
        name="pta_spending_photo",
    ),
    path(
        "corrections/<slug:kind>/<uuid:target_pk>/",
        approvals.correction_create_view,
        name="pta_correction_create",
    ),
    path("approvals/", approvals.approvals_view, name="pta_approvals"),
    path(
        "approvals/<slug:what>/<uuid:pk>/", approvals.decide_view, name="pta_decide"
    ),
    path(
        "withdraw/<slug:what>/<uuid:pk>/", approvals.withdraw_view, name="pta_withdraw"
    ),
    # Reports
    path("reports/", reports.summary_view, name="pta_report_summary"),
    path("reports/modes/", reports.modes_view, name="pta_report_modes"),
    path("reports/classes/", reports.classes_view, name="pta_report_classes"),
    path("reports/year/", reports.year_view, name="pta_report_year"),
    path("reports/share/", reports.share_view, name="pta_share"),
    path(
        "reports/share/<uuid:summary_pk>/",
        reports.shared_summary_view,
        name="pta_shared_summary",
    ),
    path(
        "reports/share/<uuid:summary_pk>/withdraw/",
        reports.share_withdraw_view,
        name="pta_share_withdraw",
    ),
    # The school's side
    path("school/", school.school_view, name="pta_school"),
    path(
        "school/chairman/new/",
        school.school_chairman_create_view,
        name="pta_school_chairman_create",
    ),
    path(
        "school/chairman/<uuid:officer_pk>/link/",
        school.school_chairman_link_view,
        name="pta_school_chairman_link",
    ),
    path(
        "school/chairman/<uuid:officer_pk>/end/",
        school.school_chairman_end_view,
        name="pta_school_chairman_end",
    ),
    path(
        "school/summaries/<uuid:summary_pk>/",
        school.school_summary_view,
        name="pta_school_summary",
    ),
]
