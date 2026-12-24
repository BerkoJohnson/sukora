from django.conf import settings
from django.contrib import messages
from django.contrib.messages import get_messages

from platform_console.decorators import PLATFORM_ROLES
from tenancy.models import InvoiceStatus, SupportTicket, TenantInvoice


def _message_groups(request):
    """Problems stay on the page; good news may pass by in a corner."""

    def select(keep):
        return [item for item in get_messages(request) if keep(item.level)]

    # Read only when a page shows them, so nothing is lost elsewhere.
    return {
        "platform_problems": lambda: select(lambda level: level >= messages.WARNING),
        "platform_toasts": lambda: select(lambda level: level < messages.WARNING),
    }


def platform_navigation(request):
    if not getattr(request, "is_platform_console", False):
        return {}

    context = {
        **_message_groups(request),
        "platform_section": None,
        "platform_environment": (
            "Development" if settings.DEBUG else "Production"
        ),
        "platform_navigation": [],
        "platform_overdue_invoice_count": 0,
        "platform_open_ticket_count": 0,
        "platform_can_manage_support": False,
        "platform_can_manage_billing": False,
        "platform_is_owner": False,
    }
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return context

    operator_roles = set(
        user.groups.filter(name__in=PLATFORM_ROLES).values_list(
            "name", flat=True
        )
    )
    is_operator = user.is_superuser or bool(operator_roles)
    if not is_operator:
        return context

    is_owner = user.is_superuser or "platform_owner" in operator_roles
    route_name = getattr(
        getattr(request, "resolver_match", None), "url_name", None
    )
    context.update(
        {
            "platform_navigation": [
                {
                    "label": "Overview",
                    "icon": "overview",
                    "url": "platform_console:dashboard",
                    "active": route_name == "dashboard",
                },
                {
                    "label": "Schools",
                    "icon": "schools",
                    "url": "platform_console:tenant_list",
                    "active": route_name in {
                        "tenant_list",
                        "tenant_detail",
                        "tenant_edit_subscription",
                    },
                },
                {
                    "label": "Enquiries",
                    "icon": "enquiries",
                    "url": "platform_console:enquiry_list",
                    "active": route_name in {
                        "enquiry_list",
                        "enquiry_detail",
                    },
                },
                {
                    "label": "School setup",
                    "icon": "onboarding",
                    "url": "platform_console:onboarding_pipeline",
                    "active": route_name in {
                        "onboarding_pipeline",
                        "onboarding_new",
                        "onboarding_wizard",
                        "onboarding_start_provision",
                        "onboarding_job_progress",
                    },
                },
                {
                    "label": "Billing",
                    "icon": "billing",
                    "url": "platform_console:billing",
                    "active": route_name in {
                        "billing",
                        "billing_payments",
                        "billing_rate_cards",
                        "billing_tax",
                        "billing_generate",
                        "billing_invoice_detail",
                        "billing_issue",
                        "billing_mark_paid",
                        "billing_cancel",
                        "invoice_detail",
                    },
                },
                {
                    "label": "Support",
                    "icon": "support",
                    "url": "platform_console:support_tickets",
                    "active": route_name in {
                        "support_tickets",
                        "support_ticket_detail",
                        "support_access_tokens",
                        "support_articles",
                        "support_article_new",
                        "support_article_edit",
                    },
                },
                {
                    "label": "Features",
                    "icon": "platform",
                    "url": "platform_console:feature_catalog",
                    "active": route_name in {
                        "feature_catalog",
                        "feature_catalog_sync",
                    },
                },
                {
                    "label": "Activity",
                    "icon": "activity",
                    "url": "platform_console:activity",
                    "active": route_name in {
                        "activity",
                    },
                },
                {
                    "label": "Jobs",
                    "icon": "jobs",
                    "url": "platform_console:job_list",
                    "active": route_name in {
                        "job_list",
                    },
                },
            ]
            + (
                [
                    {
                        "label": "Operators",
                        "icon": "operators",
                        "url": "platform_console:operator_list",
                        "active": route_name in {
                            "operator_list",
                            "operator_new",
                            "operator_detail",
                        },
                    }
                ]
                if is_owner
                else []
            ),
            "platform_overdue_invoice_count": TenantInvoice.objects.filter(
                status=InvoiceStatus.OVERDUE
            ).count(),
            "platform_open_ticket_count": SupportTicket.objects.exclude(
                status__in={
                    SupportTicket.Status.RESOLVED,
                    SupportTicket.Status.CLOSED,
                }
            ).count(),
            "platform_can_manage_support": (
                user.is_superuser
                or bool(operator_roles & {"platform_owner", "platform_support"})
            ),
            "platform_can_manage_billing": (
                is_owner or "platform_billing" in operator_roles
            ),
            "platform_is_owner": is_owner,
        }
    )

    context["platform_section"] = next(
        (item for item in context["platform_navigation"] if item["active"]), None
    )

    role_labels = {
        "platform_owner": "Platform Owner",
        "platform_billing": "Platform Billing",
        "platform_support": "Platform Support",
    }
    operator_role = next(
        (role for role in PLATFORM_ROLES if role in operator_roles), None
    )
    operator_name = user.get_full_name().strip() or user.get_username()
    name_parts = operator_name.split()
    initials = (
        "".join(part[0] for part in name_parts[:2]).upper()
        if name_parts
        else user.get_username()[:2].upper()
    )
    context.update(
        {
            "platform_operator_name": operator_name,
            "platform_operator_initials": initials or "OP",
            "platform_operator_role": (
                "Superuser"
                if user.is_superuser
                else role_labels.get(operator_role, "Platform Operator")
            ),
        }
    )
    return context
