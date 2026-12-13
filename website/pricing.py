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
The approved published packages are Starter GH₵900 termly, Standard GH₵2,500
termly, and Premium GH₵4,500 termly. Monthly and annual figures are fixed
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
        "tier_note": "Core school operations for up to 500 students.",
        "base_fee": "GH₵900 per term",
        "monthly_fee": "GH₵350 per month",
        "annual_fee": "GH₵2,565 per year",
        "per_student": "500 student capacity",
        "limits": "Up to 500 students, 40 staff",
        "includes": ("Core administration", "Student and staff management", "Timetables", "Teaching and learning", "Assessments and examinations", "Ordinary attendance", "Basic reports", "Roster import"),
        "excludes": (
            "Feature add-ons are optional",
        ),
    },
    {
        "name": "Standard",
        "tier_note": "Core operations with Student Identity included.",
        "base_fee": "GH₵2,500 per term",
        "monthly_fee": "GH₵950 per month",
        "annual_fee": "GH₵7,125 per year",
        "per_student": "1,500 student capacity",
        "limits": "Up to 1,500 students, 100 staff",
        "includes": (
            "All Starter core features",
            "Student Identity",
        ),
        "excludes": ("Five feature add-ons are optional",),
    },
    {
        "name": "Premium",
        "tier_note": "All core features and all six feature groups.",
        "base_fee": "GH₵4,500 per term",
        "monthly_fee": "GH₵1,700 per month",
        "annual_fee": "GH₵12,825 per year",
        "per_student": "2,500 student capacity",
        "limits": "Up to 2,500 students, 200 staff",
        "includes": (
            "All core features",
            "Student Identity",
            "Boarding Management",
            "Movement and Safety",
            "Student Welfare",
            "Guardian Communication",
            "Insights and Reporting",
        ),
        "excludes": (),
    },
    {
        "name": "Enterprise",
        "tier_note": "For a school larger than Premium, or several at once.",
        "base_fee": "Custom agreement",
        "monthly_fee": "Custom agreement",
        "annual_fee": "Custom agreement",
        "per_student": "Custom student capacity",
        "limits": "No student cap, no staff cap, no monthly message cap",
        "includes": (
            "Custom school administration and feature entitlements",
            "Negotiated capacity and support arrangements",
        ),
        "excludes": (),
    },
)

# Shown beneath the price list once published, to explain the calculation, what
# is included, and what is billed separately.
BILLING_EXPLANATION = (
    "Starter, Standard, and Premium are available monthly, termly, or annually. "
    "Core hosting, database infrastructure, routine maintenance, and ordinary "
    "platform operation are included. SMS and WhatsApp consumption is charged "
    "separately when used. Optional feature groups are listed separately for "
    "Starter and Standard; Premium includes all feature groups. "
    "Prices exclude applicable statutory taxes unless stated otherwise on your invoice."
)

PUBLIC_DISCLAIMER = (
    "All base subscriptions include managed hosting, database infrastructure, "
    "routine backups, and core academic and administrative workflows. Final figures "
    "reflect your chosen package, billing period, and any optional modules."
)

CONTACT_FOR_PRICING_HEADLINE = "Contact us for pricing"

CONTACT_FOR_PRICING_BODY = (
    "Pricing details are not yet published on this page. Contact our team with "
    "your student capacity and optional feature needs for an exact Starter, Standard, "
    "Premium, or Enterprise quote."
)

# Facts that hold regardless of whether figures are published. Each is verified
# in the codebase; none of them discloses internal costs or margins.
COMMERCIAL_STRUCTURE = (
    {
        "title": "Four clear subscription packages",
        "body": (
            "Starter, Standard, Premium, and negotiated Enterprise tiers "
            "are available monthly, termly, or annually with an agreed annual discount."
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
        "title": "Optional feature groups & extra student blocks",
        "body": (
            "Add Boarding Management, Movement & Safety, Student Welfare, "
            "Guardian Communication, Insights & Reporting, or extra student "
            "capacity blocks as your school grows."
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
    "Will your school start on Starter, Standard, Premium, or a custom Enterprise contract?",
    "Do you prefer monthly, per-term, or annual upfront billing?",
    "Which optional feature groups (such as Boarding Management or Movement & Safety) do you need?",
    "Do you need additional student capacity blocks above your package limit?",
    "What prepaid SMS credit top-up or WhatsApp volume do you expect per term?",
)

# Stated explicitly so nobody assumes these are bundled.
NOT_INCLUDED_IN_SUBSCRIPTION = (
    "Prepaid SMS segment consumption and pay-as-you-go WhatsApp usage.",
    "Optional paid feature groups outside your package tier.",
    "Additional student capacity blocks beyond base package capacity.",
    "Separate Enterprise agreement terms and custom development.",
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
