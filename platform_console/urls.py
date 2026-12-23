from django.urls import path

from platform_console.views.auth import login_view, logout_view
from platform_console.views.dashboard import dashboard_view
from platform_console.views.features import feature_catalog, feature_catalog_sync
from platform_console.views.tenants import (
    tenant_add_domain,
    tenant_detail_view,
    tenant_edit_features,
    tenant_list_view,
    tenant_send_sign_in_link,
    tenant_set_primary,
    tenant_set_status,
)
from platform_console.views.onboarding import (
    onboarding_job_progress,
    onboarding_pipeline,
    onboarding_start_provision,
    onboarding_wizard,
)
from platform_console.views.billing import (
    billing_cancel,
    billing_generate,
    billing_invoice_detail,
    billing_invoices,
    billing_issue,
    billing_mark_paid,
    billing_rate_cards,
    billing_reconcile_whatsapp_pending,
    billing_record_fx_rate,
    billing_update_sms_pricing,
    billing_update_whatsapp_config,
    tenant_add_professional_service,
    tenant_grant_capacity_exception,
    tenant_revoke_capacity_exception,
    tenant_sms_topup,
)
from platform_console.views.support import (
    support_access_tokens,
    support_article_form,
    support_articles,
    support_ticket_detail,
    support_tickets,
)

app_name = "platform_console"

urlpatterns = [
    path("login/", login_view, name="login"),
    path("logout/", logout_view, name="logout"),
    path("", dashboard_view, name="dashboard"),
    path("features/", feature_catalog, name="feature_catalog"),
    path("features/sync/", feature_catalog_sync, name="feature_catalog_sync"),
    path("schools/", tenant_list_view, name="tenant_list"),
    path("schools/<str:schema_name>/", tenant_detail_view, name="tenant_detail"),
    path(
        "schools/<str:schema_name>/domains/add/",
        tenant_add_domain,
        name="tenant_add_domain",
    ),
    path(
        "schools/<str:schema_name>/domains/primary/",
        tenant_set_primary,
        name="tenant_set_primary",
    ),
    path(
        "schools/<str:schema_name>/status/",
        tenant_set_status,
        name="tenant_set_status",
    ),
    path(
        "schools/<str:schema_name>/administrators/sign-in-link/",
        tenant_send_sign_in_link,
        name="tenant_send_sign_in_link",
    ),
    path(
        "schools/<str:schema_name>/features/",
        tenant_edit_features,
        name="tenant_edit_features",
    ),
    path("onboarding/", onboarding_pipeline, name="onboarding_pipeline"),
    path("onboarding/new/", onboarding_wizard, name="onboarding_new"),
    path(
        "onboarding/<int:session_id>/",
        onboarding_wizard,
        name="onboarding_wizard",
    ),
    path(
        "onboarding/<int:session_id>/provision/",
        onboarding_start_provision,
        name="onboarding_start_provision",
    ),
    path(
        "onboarding/<int:session_id>/progress/",
        onboarding_job_progress,
        name="onboarding_job_progress",
    ),
    path("billing/", billing_invoices, name="billing"),
    path("billing/rates/", billing_rate_cards, name="billing_rate_cards"),
    path("billing/sms-pricing/", billing_update_sms_pricing, name="billing_update_sms_pricing"),
    path("billing/fx-rate/", billing_record_fx_rate, name="billing_record_fx_rate"),
    path("billing/whatsapp-config/", billing_update_whatsapp_config, name="billing_update_whatsapp_config"),
    path("billing/whatsapp-reconcile/", billing_reconcile_whatsapp_pending, name="billing_reconcile_whatsapp_pending"),
    path("billing/generate/", billing_generate, name="billing_generate"),
    path(
        "schools/<str:schema_name>/sms-topup/",
        tenant_sms_topup,
        name="tenant_sms_topup",
    ),
    path(
        "schools/<str:schema_name>/capacity-exception/",
        tenant_grant_capacity_exception,
        name="tenant_grant_capacity_exception",
    ),
    path(
        "schools/<str:schema_name>/capacity-exception/<int:exception_id>/revoke/",
        tenant_revoke_capacity_exception,
        name="tenant_revoke_capacity_exception",
    ),
    path(
        "schools/<str:schema_name>/services/add/",
        tenant_add_professional_service,
        name="tenant_add_professional_service",
    ),
    path(
        "billing/invoices/<str:invoice_number>/",
        billing_invoice_detail,
        name="billing_invoice_detail",
    ),
    path(
        "billing/invoices/<str:invoice_number>/issue/",
        billing_issue,
        name="billing_issue",
    ),
    path(
        "billing/invoices/<str:invoice_number>/paid/",
        billing_mark_paid,
        name="billing_mark_paid",
    ),
    path(
        "billing/invoices/<str:invoice_number>/cancel/",
        billing_cancel,
        name="billing_cancel",
    ),
    path("support/", support_tickets, name="support_tickets"),
    path(
        "support/tickets/<int:ticket_id>/",
        support_ticket_detail,
        name="support_ticket_detail",
    ),
    path(
        "support/access/",
        support_access_tokens,
        name="support_access_tokens",
    ),
    path("support/articles/", support_articles, name="support_articles"),
    path(
        "support/articles/new/",
        support_article_form,
        name="support_article_new",
    ),
    path(
        "support/articles/<int:article_id>/edit/",
        support_article_form,
        name="support_article_edit",
    ),
]
