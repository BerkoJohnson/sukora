# SHS Boarding & Dorm Management — Approved Policy Decisions

**Status:** Approved  
**Approval date:** 2026-10-20  
**Approved by:** School management / project owner  
**Scope:** Full P1 roadmap and the operational rules that depend on D1–D8.

These decisions are the authoritative policy inputs for the Full P1 implementation. If a future change is needed, record it here with a new date and identify the approving role. Code and user instructions must not override these decisions by implication.

---

## D1 — Retention and disposal

**Decision:** Retain all current records and backups. Do not delete student, attendance, medical, disciplinary, exeat, gate, audit, SMS, or backup records until a written retention schedule is approved.

- Start with a read-only archive if storage becomes a constraint.
- Include database backups and exported files in the retention schedule.
- Apply legal holds before any disposal.
- No automated disposal is permitted until the schedule and disposal procedure are approved.

**Implementation status:** Policy recorded. Retention automation is not enabled.

---

## D2 — Emergency authorization

**Decision:** The Headmaster and Senior Housemaster may authorize general emergency departures. A named medical/infirmary lead may authorize medical movements once a scoped medical permission exists. Housemasters may initiate but not authorize; gate officers never authorize.

Every emergency movement must record:

- the reason and destination;
- the authorizing person and time;
- the student and accompanying adult, where applicable;
- immediate guardian notification; and
- a post-review within 24 hours by the Headmaster or a named delegate.

Until a scoped medical permission is implemented, medical emergencies are authorized by the Headmaster or Senior Housemaster by telephone and recorded by the gate officer. Medical staff must not be given `ADMIN` access as a workaround.

**Implementation status:** Policy recorded; workflow implementation in progress.

---

## D3 — Late-return escalation

**Decision:** Escalation is graduated and configurable:

| Trigger | Action |
|---|---|
| Expected return time passes | Notify guardian and housemaster. |
| +2 hours | Notify Senior Housemaster and create a written incident. |
| +6 hours | Notify Headmaster. |
| After +6 hours | Headmaster decides whether to involve the police or guardian according to school policy. |

- Thresholds must be configurable rather than hard-coded.
- The incident record must include the pass, student, expected return time, escalation times, notifications, and decisions.
- No automatic police contact is permitted.

**Implementation status:** Policy recorded; workflow implementation in progress.

---

## D4 — Attendance corrections

**Decision:** Post-closure attendance corrections require a reason and an append-only history.

- **ABSENT ↔ PRESENT** and conduct-linked changes require supporting evidence and a second approval.
- The Senior Housemaster normally approves. If the Senior Housemaster made the change, the Headmaster approves.
- Only the Senior Housemaster or Headmaster may correct a completed roll-call session.
- Corrections must not delete the original entry or its audit trail.
- Expired roll-call sessions may be corrected only through this workflow.

**Implementation status:** Policy recorded; workflow implementation in progress.

---

## D5 — Dormitory overcapacity

**Decision:** Dormitory capacity is enforced by default.

- The Headmaster or Senior Housemaster may approve a short, time-bound exception with a written reason and review date.
- The initial maximum is seven days. Renewal beyond seven days requires the Headmaster.
- All exceptions appear in a weekly report.
- Permanent or implicit overcapacity is not permitted.

**Implementation status:** Policy recorded; workflow implementation in progress.

---

## D6 — SMS

**Decision:** SMS remains disabled during the pilot.

When SMS is enabled:

- Use transactional messages only: exeat approval/return and late-return escalation.
- Do not include medical or disciplinary details.
- Use one approved sender ID.
- The bursar sets and reviews a monthly cap.
- Group messages require Headmaster or bursar approval and a recipient/quota preview.
- Maintain a manual opt-out register until inbound opt-out handling is available.
- Do not enable SMS until a worker and scheduler exist and the delivery queue has been tested.

**Implementation status:** SMS is disabled in deployment. Workflow implementation is gated on worker/scheduler availability and D6 activation.

The manual opt-out register exists as of 2026-11-05: `core.models.SMSOptOut` (one
entry per phone number, with reason, who recorded it, and who restored consent),
maintained at `/reports/sms-opt-out/` by the Headmaster role, and consulted by
every outbound path — group campaigns resolve their recipients through it, and an
exeat event is never queued to a listed number. Suppression is per number, not per
guardian, so an alternate number keeps receiving messages until it is listed too.

The break-glass emergency broadcast lane exists as of 2026-11-05: one Headmaster or
Senior Housemaster account can text a guardian group immediately at
`/reports/sms-group/` with a mandatory reason and no second approver. This is the D2
emergency-authorization shape applied to SMS — the reason is stored on the campaign,
written to the audit trail as an emergency override, and sent to every senior account
as a staff notification the moment it goes out. What it does *not* skip: numbers on
the opt-out register are still withheld and counted, the monthly quota still has to
cover the send, a paused SMS configuration still blocks it, and a senior Housemaster
acting alone is still refused from the ordinary campaign queue. A *different* senior
account must record an outcome (upheld, escalated, or not justified) within 24 hours;
the sender can never clear their own broadcast, unreviewed sends stay in an "Awaiting
24-hour review" table until someone does, and reviewed ones stay listed on the page
with who authorized them.
It covers the transactional pass updates as well: the staff copy to the
housemaster still fires, and the outbox shows no guardian row rather than a
silently failed one. When inbound STOP handling arrives, this register becomes
its store instead of a second source of truth.

---

## D7 — Recovery objectives

**Decision:** The provisional internal objectives are:

- **RTO:** 24 hours.
- **RPO:** 24 hours or better; use point-in-time recovery where available.

These are internal targets, not a contractual service-level agreement, until a timed staging restore proves them.

- Take daily encrypted backups and store them offsite.
- Test a restore at least quarterly.
- A restore requires approval from the Headmaster and the ICT administrator.
- Eden Sys executes the restore.
- Planned downtime is scheduled outside academic hours where possible; emergency downtime is agreed case by case.
- Record the achieved RTO/RPO after every drill.

**Implementation status:** Policy recorded; backup encryption, offsite storage, scheduling, and staging restore drill remain open.

---

## D8 — Data ownership and remote support

**Decision:** The school owns its data. Eden Sys is a data processor.

- Use split key custody: the school and Eden Sys each hold a share; a restore requires both.
- Restores require written authorization from the school.
- Remote support requires approval from the Headmaster and ICT administrator.
- Support access must be time-limited, scoped to the approved task, logged, and revocable.
- Shared accounts are prohibited.
- Provide audit extracts monthly or on request.
- Do not use production data for demonstrations, documentation, or testing.

**Implementation status:** Policy recorded; support-access and audit controls are being implemented.

---

## D9 — Published pricing and the founding school

**Decision:** Publish the termly model that `tenant_invoice` already bills, and hold the pilot school at its agreed flat fee for four more terms before converting it.

Published tiers (per academic term, three months):

| Tier | Term subscription | Per student, per month | Published ceiling |
|---|---|---|---|
| Starter | GH₵500 | GH₵0.50 | 500 students |
| Standard | GH₵1,000 | GH₵0.65 | 1,500 students |
| Premium | GH₵2,000 | GH₵0.80 | 2,500 students |
| Enterprise | GH₵3,000 | GH₵0.60 | no cap |

- The annual model (GH₵1,200 / GH₵2,400 / GH₵6,000 plus GH₵1.50 / 2.00 / 2.50 per student) is **rejected**, not deferred: `BillingCycle` supports only `termly` and `monthly`, so publishing it would advertise a period nothing invoices.
- Rates are published; cost bases and margins are not. `website/pricing.py` holds the list, `website.tests.test_pricing` keeps internal commercial data off public pages, and `PublishedPriceListConsistencyTests` fails if the published figures drift from `TIER_RATE_DEFAULTS` or the plan quotas in `tenancy/feature_defaults.py`.
- Guardian text messages stay a separate, per-message charge, and hosting is itemised or absorbed per agreement. No payment is taken through the website.
- The pilot school is a **founding customer**: its flat term fee, hosting basis and message rate are frozen for four terms from 2026-11-05, then it moves to Enterprise rates with one term's written notice. In exchange it provides a named reference, permission to use its name, and termly feedback on the workflows it uses. Its terms are not published and not offered to other schools as a price list.
- Above roughly 1,667 enrolled students, Enterprise costs less than Premium because of the per-student rates. Schools that size are quoted Enterprise, and quoting Premium to them is treated as an error.

**Implementation status:** Price list and consistency tests recorded on 2026-11-05. `PRICING_PUBLIC_ENABLED` is still unset in the deployment environment, so the pricing page continues to show "Contact us for pricing" until the owner switches it on. Invoice mechanics exist (`tenant_invoice`, `tenant_subscription`); no payment gateway does.

### D9 planning addendum — Option A migration (not effective)

The 2026-12-07 `SUKORA_MASTER_SPEC.md` records Option A as the future product direction: software modules are included in a student-count subscription, with separately disclosed third-party usage and agreed professional services. This conflicts with the tier and optional feature-group pricing recorded in D9.

This addendum records the migration requirement only. It does not supersede D9, approve new rates, change the public price list, or alter any subscription, invoice, or signed customer agreement. D9 and existing executed agreements remain the operative commercial baseline until an authorized superseding decision records its approver, effective date, student-count rules, rates, and transition terms.

Before implementation, prepare and approve a versioned migration plan covering existing contracts and grandfathering, student census and capacity rules, feature entitlements, invoice history, public pricing, tax and provider charges, tests/catalog data, and rollback. Preserve historical invoices and audit records; do not silently migrate or reprice active customers.

**Status:** Option A migration is planned but blocked on the approvals and commercial terms above. No billing or entitlement behavior changes are authorized by this addendum.

---

## Role model

The following role mapping is approved:

| Person / function | Pilot mapping | Target |
|---|---|---|
| Headmaster | Named `ADMIN` account | Dedicated `HEADMASTER` role before scale-up |
| Assistant head | `SENIOR_HOUSEMASTER` for boarding operations | Confirm whether school-wide `ADMIN` is also required |
| Medical / infirmary lead | No system access until a scoped medical permission exists | Scoped medical role; never `ADMIN` by default |
| Bursar | Finance and SMS reporting only | Dedicated finance/reporting permission |
| Housemaster | Existing `HOUSEMASTER` role | No approval of their own exeats |
| House tutor | Existing `HOUSE_TUTOR` role; create/view exeats and roll call | No approval rights |
| Gate officer | Existing `GATE_OFFICER` role; verify and record movements | No authorization rights |

No shared accounts are permitted. Named accounts are required for every approval and every support session.

---

## Change control

1. Any change to these decisions must be recorded in this file.
2. State the old decision, the new decision, the reason, the approving role, and the effective date.
3. Update dependent code, tests, and user documentation in the same change where practical.
4. Do not infer a policy change from an implementation shortcut.
