"""Versioned route table for the Platform Console API."""
from django.urls import path

from platform_console import api

app_name = "platform_console_api"

urlpatterns = [
    path("auth/token/", api.token_create, name="token_create"),
    path("auth/revoke/", api.token_revoke, name="token_revoke"),
    path("schools/", api.tenant_list, name="tenant_list"),
    path("schools/<str:schema_name>/", api.tenant_detail, name="tenant_detail"),
    path(
        "schools/<str:schema_name>/domains/add/",
        api.tenant_domain_add,
        name="tenant_domain_add",
    ),
    path(
        "schools/<str:schema_name>/domains/primary/",
        api.tenant_domain_primary,
        name="tenant_domain_primary",
    ),
    path("schools/<str:schema_name>/status/", api.tenant_status, name="tenant_status"),
    path(
        "schools/<str:schema_name>/features/",
        api.tenant_features,
        name="tenant_features",
    ),
    path("onboarding/", api.onboarding_pipeline, name="onboarding_pipeline"),
    path(
        "onboarding/<int:session_id>/start/",
        api.onboarding_start,
        name="onboarding_start",
    ),
    path(
        "onboarding/<int:session_id>/progress/",
        api.onboarding_progress,
        name="onboarding_progress",
    ),
    path("billing/invoices/", api.billing_invoices, name="billing_invoices"),
    path(
        "billing/invoices/generate/",
        api.billing_invoice_generate,
        name="billing_invoice_generate",
    ),
    path(
        "billing/invoices/<str:invoice_number>/",
        api.billing_invoice_detail,
        name="billing_invoice_detail",
    ),
    path(
        "billing/invoices/<str:invoice_number>/issue/",
        api.billing_invoice_issue,
        name="billing_invoice_issue",
    ),
    path(
        "billing/invoices/<str:invoice_number>/paid/",
        api.billing_invoice_paid,
        name="billing_invoice_paid",
    ),
    path(
        "billing/invoices/<str:invoice_number>/cancel/",
        api.billing_invoice_cancel,
        name="billing_invoice_cancel",
    ),
    path("billing/rates/", api.billing_rates, name="billing_rates"),
    path(
        "billing/rates/packages/<str:plan_tier>/",
        api.billing_package_update,
        name="billing_package_update",
    ),
    path(
        "billing/rates/subscriptions/<str:schema_name>/",
        api.billing_subscription_update,
        name="billing_subscription_update",
    ),
    path(
        "billing/rates/sms-pricing/",
        api.billing_sms_pricing_update,
        name="billing_sms_pricing_update",
    ),
    path(
        "billing/rates/fx-rate/",
        api.billing_fx_rate_record,
        name="billing_fx_rate_record",
    ),
    path(
        "billing/rates/whatsapp-config/",
        api.billing_whatsapp_config_update,
        name="billing_whatsapp_config_update",
    ),
    path(
        "billing/rates/whatsapp-reconcile/",
        api.billing_whatsapp_reconcile,
        name="billing_whatsapp_reconcile",
    ),
    path(
        "schools/<str:schema_name>/sms-topup/",
        api.tenant_sms_topup,
        name="tenant_sms_topup",
    ),
    path(
        "schools/<str:schema_name>/capacity-exceptions/",
        api.tenant_capacity_grant,
        name="tenant_capacity_grant",
    ),
    path(
        "schools/<str:schema_name>/capacity-exceptions/<int:exception_id>/revoke/",
        api.tenant_capacity_revoke,
        name="tenant_capacity_revoke",
    ),
    path(
        "schools/<str:schema_name>/professional-services/",
        api.tenant_professional_service,
        name="tenant_professional_service",
    ),
    path("support/tickets/", api.support_tickets, name="support_tickets"),
    path(
        "support/tickets/<int:ticket_id>/",
        api.support_ticket_detail,
        name="support_ticket_detail",
    ),
    path("support/access/", api.support_access, name="support_access"),
    path("support/articles/", api.support_articles, name="support_articles"),
    path(
        "support/articles/<int:article_id>/",
        api.support_article_detail,
        name="support_article_detail",
    ),
]
