"""Central pricing configuration for the public website.

Rules this module exists to enforce
-----------------------------------
1. **Pricing is unpublished until explicitly approved.** Nothing renders a
   figure unless ``settings.PRICING_PUBLIC_ENABLED`` is true *and* an approved
   price list exists below. Default behaviour is "Contact us for pricing".
2. **One source of truth.** Templates never contain a price. They render what
   this module returns.
3. **Internal commercial data never appears publicly.** Per-school contract
   terms, hosting cost bases and margins, and SMS cost bases and margins live
   in ``tenancy.TenantSubscription`` and are *not* read here. See
   ``website.tests.test_pricing`` for the guard tests that enforce this.

Why these figures
-----------------
Under Decision D10 (Option A), all SUKORA software modules are included in every
student-count subscription band (`Starter` GH₵900 termly for up to 500 enrolled
students, `Growth` GH₵1,800 termly for up to 1,000 enrolled students,
`Standard` GH₵2,500 termly for up to 1,500 enrolled students, and
`Premium` GH₵4,500 termly for up to 2,500 enrolled students, with uncapped
active staff accounts on paid tiers). Monthly and annual figures are fixed
alternatives. Enterprise is negotiated and is not published as a list price.

``APPROVED_PRICE_LIST`` is the public source of truth, while
``PUBLISHED_PACKAGE_PRICES`` in tenancy subscription services contains the
billable values. Their consistency is enforced by pricing tests.

Approving pricing
-----------------
1. Decide the approved model and confirm it with the finance owner.
2. Populate ``APPROVED_PRICE_LIST`` and ``BILLING_EXPLANATION`` below (done).
3. Set ``PRICING_PUBLIC_ENABLED=true`` in the environment.
4. Run ``python manage.py test website`` and confirm the guard tests still
   pass.

Until step 3 happens the pricing page shows "Contact us for pricing" with the
Request a Demo call to action, and no figure is rendered anywhere on the site.
The guard tests pin that fallback state explicitly, so switching the flag on in
``.env`` publishes the site without breaking the suite.
"""
from __future__ import annotations

from django.conf import settings

# Publish gate. The single switch that decides whether any figure is shown.
# This is intentionally the *only* thing that turns pricing on: an approved
# price list is necessary but not sufficient.
PRICING_STATUS_AWAITING_APPROVAL = "awaiting_approval"

# --- Approved price list ----------------------------------------------------
APPROVED_PRICE_LIST: tuple[dict, ...] = (
    {
        "name": "Starter",
        "tier_note": "Full school platform for up to 500 enrolled students.",
        "base_fee": "GH₵900 per term",
        "monthly_fee": "GH₵350 per month",
        "annual_fee": "GH₵2,565 per year",
        "per_student": "500 enrolled student capacity",
        "limits": "Up to 500 enrolled students, no staff account cap",
        "includes": (
            "Core administration, timetables, teaching, and assessments",
            "Student Identity and roster import",
            "Boarding Management (optional for day schools)",
            "Movement and Safety",
            "Student Welfare",
            "Guardian Communication",
            "Insights and Reporting",
        ),
        "excludes": (
            "Prepaid SMS and pay-as-you-go WhatsApp consumption",
        ),
    },
    {
        "name": "Growth",
        "tier_note": "Full school platform for up to 1,000 enrolled students.",
        "base_fee": "GH₵1,800 per term",
        "monthly_fee": "GH₵700 per month",
        "annual_fee": "GH₵5,130 per year",
        "per_student": "1,000 enrolled student capacity",
        "limits": "Up to 1,000 enrolled students, no staff account cap",
        "includes": (
            "All core academic and administrative workflows",
            "All six operational, welfare, boarding, and reporting module groups",
            "Uncapped active staff accounts",
        ),
        "excludes": (
            "Prepaid SMS and pay-as-you-go WhatsApp consumption",
        ),
    },
    {
        "name": "Standard",
        "tier_note": "Full school platform for growing schools up to 1,500 enrolled students.",
        "base_fee": "GH₵2,500 per term",
        "monthly_fee": "GH₵950 per month",
        "annual_fee": "GH₵7,125 per year",
        "per_student": "1,500 enrolled student capacity",
        "limits": "Up to 1,500 enrolled students, no staff account cap",
        "includes": (
            "All core academic and administrative workflows",
            "All six operational, welfare, boarding, and reporting module groups",
            "Uncapped active staff accounts",
        ),
        "excludes": (
            "Prepaid SMS and pay-as-you-go WhatsApp consumption",
        ),
    },
    {
        "name": "Premium",
        "tier_note": "Full school platform with Priority Support for up to 2,500 enrolled students.",
        "base_fee": "GH₵4,500 per term",
        "monthly_fee": "GH₵1,700 per month",
        "annual_fee": "GH₵12,825 per year",
        "per_student": "2,500 enrolled student capacity",
        "limits": "Up to 2,500 enrolled students, no staff account cap",
        "includes": (
            "All core academic and administrative workflows",
            "All six operational, welfare, boarding, and reporting module groups",
            "Priority Support SLA included",
            "Uncapped active staff accounts",
        ),
        "excludes": (
            "Prepaid SMS and pay-as-you-go WhatsApp consumption",
        ),
    },
    {
        "name": "Enterprise",
        "tier_note": "For larger schools, multi-campus institutions, or school groups.",
        "base_fee": "Custom agreement",
        "monthly_fee": "Custom agreement",
        "annual_fee": "Custom agreement",
        "per_student": "Custom enrolled student capacity",
        "limits": "No student cap, no staff cap, no monthly message cap",
        "includes": (
            "All software module groups and custom workflow entitlements",
            "Negotiated enrolled student capacity and dedicated support arrangements",
        ),
        "excludes": (),
    },
)

# Shown beneath the price list once published, to explain the calculation, what
# is included, and what is billed separately.
BILLING_EXPLANATION = (
    "Starter, Growth, Standard, and Premium are available monthly, termly, or annually and "
    "include all SUKORA software modules with no per-module software fees or staff "
    "account caps. Core hosting, database infrastructure, routine maintenance, and "
    "ordinary platform operation are included. Extra student capacity blocks, optional "
    "Priority Support on Starter, Growth, or Standard, SMS/WhatsApp message consumption, and "
    "agreed onboarding services are billed separately when used. "
    "Prices exclude applicable statutory taxes unless stated otherwise on your invoice."
)

PUBLIC_DISCLAIMER = (
    "All base subscriptions include managed hosting, database infrastructure, "
    "routine backups, and all SUKORA academic, boarding, welfare, movement, "
    "communication, and reporting software workflows. Final figures reflect your "
    "enrolled student capacity band, billing period, and any optional capacity "
    "blocks or support SLA."
)

CONTACT_FOR_PRICING_HEADLINE = "Contact us for pricing"

CONTACT_FOR_PRICING_BODY = (
    "Pricing details are not yet published on this page. Contact our team with "
    "your enrolled student capacity and billing cycle preference for an exact "
    "Starter, Growth, Standard, Premium, or Enterprise quote."
)

# Facts that hold regardless of whether figures are published. Each is verified
# in the codebase; none of them discloses internal costs or margins.
COMMERCIAL_STRUCTURE = (
    {
        "title": "Five clear enrolled-student packages",
        "body": (
            "Starter, Growth, Standard, Premium, and negotiated Enterprise tiers scale by "
            "enrolled student capacity and are available monthly, termly, or annually "
            "with an agreed annual discount."
        ),
    },
    {
        "title": "All software modules included",
        "body": (
            "Core academics, Student Identity, Boarding Management, Movement & Safety, "
            "Student Welfare, Guardian Communication, and Insights & Reporting are "
            "included in every band with no per-module software surcharge or staff cap."
        ),
    },
    {
        "title": "Hosting and infrastructure included",
        "body": (
            "Managed cloud hosting, database infrastructure, SSL/domain setup, "
            "and routine backups and maintenance are included with no separate "
            "routine hosting surcharge."
        ),
    },
    {
        "title": "Prepaid SMS & pay-as-you-go WhatsApp",
        "body": (
            "SMS and WhatsApp message consumption are billed separately from "
            "the subscription package based on actual segments and usage."
        ),
    },
    {
        "title": "Extra student capacity blocks & SLA options",
        "body": (
            "Add extra student capacity blocks as enrolment grows, or opt into "
            "Priority Support SLA on Starter, Growth, or Standard."
        ),
    },
    {
        "title": "No payment is taken through this website",
        "body": (
            "This website collects enquiries only. It does not process "
            "payments and holds no card details."
        ),
    },
    {
        "title": "SMS capability can be switched off",
        "body": (
            "If a school prefers not to use text messaging, it can leave SMS "
            "disabled and incur no message charges."
        ),
    },
    {
        "title": "Pilot school agreements",
        "body": (
            "Schools participating in early pilot deployments operate under "
            "separate, individually agreed terms not listed publicly."
        ),
    },
)

BILLING_QUESTIONS = (
    "Will your school start on Starter, Growth, Standard, Premium, or a custom Enterprise contract based on enrolled student count?",
    "Do you prefer monthly, per-term, or annual upfront billing?",
    "Which included workflows (such as Boarding Management or Movement & Safety) will your school actively operate?",
    "Do you need additional student capacity blocks above your package threshold?",
    "What prepaid SMS credit top-up or WhatsApp volume do you expect per term?",
)

# Stated explicitly so nobody assumes these are bundled.
NOT_INCLUDED_IN_SUBSCRIPTION = (
    "Prepaid SMS segment consumption and pay-as-you-go WhatsApp usage.",
    "Additional student capacity blocks beyond base package capacity.",
    "Optional Priority Support SLA upgrades (included in Premium) and custom Enterprise terms.",
    "Additional data migrations beyond initial roster import, remote/on-site extra training, or hardware/network equipment at the school.",
)


def pricing_is_published() -> bool:
    """Return ``True`` only when pricing has been approved for publication."""
    if not getattr(settings, "PRICING_PUBLIC_ENABLED", False):
        return False
    return bool(APPROVED_PRICE_LIST)


def get_pricing_context() -> dict:
    """Build the context the pricing page renders.

    The template decides what to display from ``published``; it never holds a
    figure of its own.
    """
    published = pricing_is_published()
    return {
        "published": published,
        "status": "published" if published else PRICING_STATUS_AWAITING_APPROVAL,
        "plans": list(APPROVED_PRICE_LIST) if published else [],
        "billing_explanation": BILLING_EXPLANATION if published else "",
        "disclaimer": PUBLIC_DISCLAIMER,
        "headline": CONTACT_FOR_PRICING_HEADLINE,
        "body": CONTACT_FOR_PRICING_BODY,
        "structure": COMMERCIAL_STRUCTURE,
        "billing_questions": BILLING_QUESTIONS,
        "not_included": NOT_INCLUDED_IN_SUBSCRIPTION,
    }
