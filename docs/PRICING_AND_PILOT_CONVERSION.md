# Pricing and pilot conversion

**Status:** decided 2026-11-05 (see `DECISIONS.md` D9). Figures below are read
from the code that bills them, not from a spreadsheet: tier rates from
`tenancy/management/commands/tenant_subscription.py` (`TIER_RATE_DEFAULTS`),
quotas from `tenancy/feature_defaults.py`, invoice maths from
`tenancy/management/commands/tenant_invoice.py`.

## What a 2,000-student school costs

A term is three months (`months_per_term`). Hosting is the shared allocation
(GH₵150.00/month basis) plus the 15% service margin, itemised on the invoice.
Messages are extra and are billed on what is actually sent.

| | Subscription | Hosting | Per term | Per year (3 terms) |
|---|---|---|---|---|
| **Pilot flat (current pilot)** | GH₵2,500.00 | GH₵517.50 | **GH₵3,017.50** | GH₵9,052.50 |
| Premium formula | 2,000 + 2,000 × 0.80 × 3 = GH₵6,800.00 | GH₵517.50 | GH₵7,317.50 | GH₵21,952.50 |
| Enterprise formula | 3,000 + 2,000 × 0.60 × 3 = GH₵6,600.00 | GH₵517.50 | **GH₵7,117.50** | GH₵21,352.50 |

Messages on top: GH₵0.0301 each (15% margin on the GH₵0.02620 basis from the
GH₵500 credit package). 5,000 messages a month is GH₵451.50 a term.

Two consequences worth knowing before quoting anyone:

- **The tier ladder inverts at 1,667 students.** Premium charges GH₵0.80 per
  student per month, Enterprise GH₵0.60, so above roughly 1,667 enrolled
  students Enterprise is both cheaper and less capped. A 2,000-student school
  is an Enterprise quote, never a Premium one.
- **Converting the pilot to list price is a 2.36× bill** (GH₵3,017.50 →
  GH₵7,117.50 a term). The jump, not the absolute number, is what decides
  whether a pilot school stays.

## The founding-school offer

The pilot school keeps its agreed terms for **four more terms**, then converts.

| Term | What it pays |
|---|---|
| Freeze terms 1–4 | Pilot flat GH₵2,500.00 + hosting GH₵517.50 + messages sent = **GH₵3,017.50 + messages** |
| Conversion term (5th) | Enterprise formula: **GH₵7,117.50 + messages**, after one term's written notice |

The freeze is on three numbers: the flat term fee, the hosting basis and margin,
and the per-message rate. Growing into a second house or more students does not
move them during the freeze, because the fee is flat.

In exchange, the school provides:

- a named contact who answers within the term, not in an emergency;
- permission to use its name (and logo, if it has one) as a reference;
- one written reference or a phone introduction for a prospective school;
- termly feedback on the workflows it actually runs, so roadmap work is
  ordered by what a real housemaster uses.

If any of those lapse for two consecutive terms, the freeze is reviewed at the
next term rather than the fifth.

## Freezing it in the platform

The freeze is a contract, and the platform already enforces the money side of
it through the subscription row. Confirm the tenant's schema name first
(`tenant_list --plan=pilot`), then:

```
python manage.py tenant_subscription --schema=<schema> --show
python manage.py tenant_subscription --schema=<schema> --set-plan=pilot \
    --apply-plan-defaults --operator=<your name>
```

`--set-plan=pilot` sets `is_pilot_flat_fee=True` and `pilot_flat_amount=2500`,
which is what `tenant_invoice` reads; `--apply-plan-defaults` resets the feature
flags and quotas to the pilot plan (2,000 students, 40 staff, 10,000 messages a
month). Record the four-term end date in the agreement, not in the database —
there is no expiry field on `TenantSubscription`.

Raising the bill, per term:

```
python manage.py tenant_invoice --schema=<schema> \
    --billing-start=<YYYY-MM-01> --billing-end=<YYYY-MM-last> --generate-pdf
python manage.py tenant_invoice --schema=<schema> --list
python manage.py tenant_invoice --schema=<schema> --mark-paid=<INV-...> \
    --payment-ref="<mobile money or bank reference>"
```

PDFs land in `.private/invoices/`, which is not served by the app. Send the file
yourself; there is no payment link and the website takes no card details.

## Gaps, stated plainly

- **`tenant_invoice` cannot issue an invoice.** It creates `draft`, and the only
  transitions it implements are `mark-paid` and `cancel`. `InvoiceStatus.ISSUED`
  exists in `tenancy/models.py` and nothing ever writes it, so the PDF the
  school receives is stamped DRAFT. Either add an `--issue` action or set the
  status in Django admin before sending.
- **Nothing expires.** Four terms is a number in a document. The platform will
  happily keep billing the flat fee into a fifth term, so conversion needs a
  diary entry, not a setting.
- **The hosting basis is an allocation, not an invoice.** GH₵150/month is a
  per-tenant share of a roughly GH₵430/month platform (Render + Neon). Confirm
  against the actual Render and Neon bills before the conversion term, or the
  margin is guessed.
- **Messages are only billed if they are sent.** D6 keeps SMS disabled during
  the pilot; while it is off, the message line on every invoice is GH₵0.00 and
  the school should see that stated, not a rate they are never charged.
- **The public price list is written but not published.** `website/pricing.py`
  now carries the four tiers and a test pins them to the billing rates; the site
  still shows "Contact us for pricing" until `PRICING_PUBLIC_ENABLED=true` is
  set in the deployment environment.

## Option A migration plan — planning only

**Status:** The 2026-12-07 `SUKORA_MASTER_SPEC.md` identifies Option A as the
future product direction: all software modules are included in a
student-count subscription. The existing D9 tiers, feature add-ons, and the
founding-school terms remain the current baseline until an authorized,
dated decision approves a transition. This plan does not change prices,
contracts, entitlements, subscriptions, invoices, or public website behavior.

### Migration sequence

1. **Approve the commercial rules.** Record the approving role and effective
   date in `DECISIONS.md`. Define the enrolled-student census date, treatment of
   joiners/leavers and active statuses, price bands/rates, billing cycles,
   capacity limits, tax treatment, hosting, and separately charged provider
   usage. These details are not settled by the module-inclusion decision.
2. **Inventory obligations.** Map each tenant's plan, paid/admin-granted
   entitlements, capacity overrides, open invoices, and signed agreement.
   Record grandfathering, renewal, notice, and pilot conversion treatment.
   Do not infer contract changes from the product direction.
3. **Design the entitlement transition.** Separate included software access
   from student/staff capacity and operational permissions. Define how legacy
   package and paid add-on grants map to the approved model, including
   exceptions and tenants with custom terms.
4. **Preserve billing history.** Keep issued and historical invoice snapshots
   unchanged. Specify how future invoices use approved student counts and
   rates, and how third-party messaging/payment usage and any agreed services
   remain distinct.
5. **Update the product surfaces together.** Once approved, align the
   subscription catalog, onboarding and admin controls, invoice generation,
   feature-entitlement checks, public pricing copy, and consistency tests.
   Keep the public pricing gate closed until the approved list and customer
   terms agree.
6. **Dry-run and release safely.** Produce an auditable per-tenant before/after
   preview, test representative legacy and pilot accounts, verify invoice and
   entitlement behavior, document rollback, and obtain release approval before
   applying any tenant changes.

### Future implementation map

The later code change will need a fresh repository check and exact-file plan.
Likely areas to assess include `tenancy/models.py`,
`tenancy/feature_defaults.py`, `tenancy/entitlements.py`,
`tenancy/services/subscriptions.py`, `tenancy/services/features.py`,
`tenancy/services/invoicing.py`, `tenancy/services/onboarding.py`,
`tenancy/management/commands/tenant_subscription.py`,
`tenancy/management/commands/tenant_invoice.py`, the Platform Console billing
and onboarding surfaces, `website/pricing.py`, and their entitlement, billing,
onboarding, and public-pricing tests. This is an impact inventory, not approval
to modify those files.

**Go/no-go gate:** Do not change billing or entitlement code until the
superseding decision, rates/census rules, contract treatment, and rollback plan
are approved. Payment-provider selection and any gateway integration remain a
separate workstream.

## Draft note to the pilot school

Not sent. Adjust, then send from your own channel — this project takes no
payment and messages nothing on your behalf.

> Subject: Your termly fees for the next four terms
>
> Dear Headmaster,
>
> Thank you for running the system with us this term. Because Atebubu SHS was
> the first school to use it in anger, we are treating it as a founding school
> and want to put the money side in writing rather than leave it implicit.
>
> For the next four terms your charge stays exactly where it is now: GH₵2,500 a
> term for the platform, GH₵517.50 a term for hosting and database, plus the
> cost of the text messages actually sent to guardians. Growth in student
> numbers does not change that during those four terms.
>
> From the fifth term the school moves onto our published Enterprise rate, which
> for a school of your size comes to about GH₵7,117.50 a term plus messages. We
> will confirm that in writing one full term before it begins, so no invoice
> ever arrives at a price you have not seen coming.
>
> In return we would like to use your school's name as a reference, and to speak
> with the housemasters once a term about what the system gets wrong. If that is
> acceptable, reply yes and we will raise the current term's invoice and attach
> it.
