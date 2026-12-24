# Monetization and Pricing Model

## 1. Current Commercial Catalog

The latest billable catalog is implemented in `tenancy/services/subscriptions.py`, seeded in `tenancy/migrations/0014_seed_commercial_catalog.py`, and mirrored by the public-pricing configuration in `website/pricing.py`.

The four standard packages support termly, monthly, and annual billing.

| Package | Termly | Monthly | Annual | Student capacity | Staff capacity |
|---|---:|---:|---:|---:|---:|
| Starter | GH₵900 | GH₵350 | GH₵2,565 | 500 | 40 |
| Growth | GH₵1,800 | GH₵700 | GH₵5,130 | 1,000 | No cap |
| Standard | GH₵2,500 | GH₵950 | GH₵7,125 | 1,500 | 100 |
| Premium | GH₵4,500 | GH₵1,700 | GH₵12,825 | 2,500 | 200 |
| Enterprise | Custom agreement | Custom agreement | Custom agreement | No cap | Negotiated |

Enterprise is not a fixed list-price package. Its base fee, billing cycle, student capacity, staff capacity, support arrangement, and contract reference are negotiated per school.

## 2. Package Entitlements

- **Starter:** core administration, student/staff management, timetables, teaching and learning, assessments/examinations, ordinary attendance, basic reports, and roster import. Student Identity and other feature groups are optional.
- **Growth:** every software module, with no staff cap (`DECISIONS.md` D32).
- **Standard:** all Starter core features plus Student Identity.
- **Premium:** all core features plus Student Identity, Boarding Management, Movement and Safety, Student Welfare, Guardian Communication, and Insights and Reporting.
- **Enterprise:** custom feature entitlements and negotiated capacity/support arrangements.

## 3. Optional Feature Groups

These add-on amounts are termly prices for Starter and Standard subscriptions:

| Feature group | Starter | Standard |
|---|---:|---:|
| Student Identity | GH₵150 | Included |
| Boarding Management | GH₵300 | GH₵300 |
| Movement and Safety | GH₵300 | GH₵300 |
| Student Welfare | GH₵200 | GH₵200 |
| Guardian Communication | GH₵300 | GH₵300 |
| Insights and Reporting | GH₵350 | GH₵350 |

Premium includes all feature groups. Enterprise terms are negotiated.

## 4. Capacity and Support Add-ons

- Each extra student capacity block is 100 students and costs GH₵200 per term.
- Priority support is GH₵300 per term for tiers that do not include it.
- Premium includes priority support.
- Additional data migrations beyond initial roster import, on-site or extra training, and hardware/network equipment are separate from the subscription.
- Taxes and professional-service charges are governed by the active commercial configuration and invoice policy.

## 5. Messaging Charges

- SMS and WhatsApp consumption are charged separately from the subscription.
- The seeded default SMS selling price is GH₵0.0400 per segment. The platform supports configurable SMS packages and provider pricing.
- WhatsApp is billed on a pay-as-you-go monthly basis with configurable markup and cadence.
- SMS/WhatsApp usage does not come from the base subscription unless a school has an explicitly negotiated or configured allowance.
- SMS is currently disabled during the pilot and in deployments until workers, scheduling, provider credentials, sender approval, and quota controls are verified.

## 6. Hosting and Infrastructure

The standard package list includes managed cloud hosting, database infrastructure, SSL/domain setup, routine backup and maintenance under the agreed service arrangement.

No separate routine hosting surcharge is part of the public package structure. Hosting, migration, training, support, and custom development for individual contracts are documented separately where applicable.

No payment is currently taken through the public website.

## 7. Pilot and Founding-Customer Terms

The pilot school is a separate contract, not a public package:

- The pilot flat platform fee is GH₵2,500 per term.
- The agreement can include flat-fee capacity and staff terms negotiated for the pilot school.
- Hosting and message costs are separate under the signed pilot terms unless the agreement says otherwise.
- The documented founding arrangement freezes the flat fee, hosting basis, and message rate for four terms from 2026-11-05.
- Conversion requires one term of written notice and moves to separately confirmed Enterprise or current commercial terms.
- The pilot arrangement is not offered to other schools as a public price.

## 8. Payment and Invoices

The system supports subscription setup, invoice generation, manual payment references, mark-paid/cancel operations, SMS wallet top-ups, taxes, and billing audit records.

No public or school-facing payment gateway is currently integrated. Payment follows an invoice and externally recorded mobile-money or bank reference.

Generated invoices and PDF delivery are operational items that should be issued and sent under the school’s billing procedure.

## 9. Public Pricing State

The public website configuration has the latest Starter, Growth, Standard, and Premium figures ready, but they are not rendered until `PRICING_PUBLIC_ENABLED=true` is set in deployment.

Until enabled, the page shows “Contact us for pricing” and collects a demonstration enquiry. Enterprise and individual pilot terms remain confidential or negotiated.

Public pricing consistency is guarded by project tests that compare the public catalog with the billing catalog and plan capacities.
