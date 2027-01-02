from django.urls import path

from . import online_views, views

app_name = "finance"

# Names start with "fees_" because core.permissions maps routes to workspaces by
# name alone, across apps.
urlpatterns = [
    path("", views.dashboard_view, name="fees_dashboard"),
    path("online/", online_views.online_payments_view, name="fees_online"),
    path(
        "online/<uuid:payment_pk>/check/",
        online_views.online_payment_check_view,
        name="fees_online_check",
    ),
    path("prices/", views.prices_view, name="fees_prices"),
    path("prices/new/", views.price_form_view, name="fees_price_create"),
    path("prices/<uuid:price_pk>/", views.price_form_view, name="fees_price_edit"),
    path(
        "prices/<uuid:price_pk>/delete/",
        views.price_delete_view,
        name="fees_price_delete",
    ),
    path("billing/", views.bill_run_view, name="fees_bill_run"),
    path(
        "students/<uuid:student_pk>/",
        views.student_account_view,
        name="fees_student_account",
    ),
    path(
        "students/<uuid:student_pk>/payment/",
        views.payment_create_view,
        name="fees_payment_create",
    ),
    path(
        "students/<uuid:student_pk>/request/<slug:kind>/",
        views.request_create_view,
        name="fees_request_create",
    ),
    path("receipts/<uuid:payment_pk>/", views.receipt_view, name="fees_receipt"),
    path("requests/", views.requests_view, name="fees_requests"),
    path(
        "requests/<uuid:request_pk>/decide/",
        views.request_decide_view,
        name="fees_request_decide",
    ),
    path("owing/", views.owing_view, name="fees_owing"),
    path("cash/", views.cash_closing_view, name="fees_cash_closing"),
    path("payment-modes/", views.payment_modes_view, name="fees_payment_modes"),
]
