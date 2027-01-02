# SUKORA — Approved Policy Decisions

**Status:** Approved  
**Approval date:** 2026-10-20  
**Approved by:** School management / project owner  
**Scope:** Full P1 roadmap and the operational rules that depend on D1–D8.

SUKORA is a complete school management system, from KG to SHS and SHTS. The first decisions were written when
it only managed boarding, so a later decision replaces an earlier one wherever they differ.

These decisions are the authoritative policy inputs. If a future change is needed, record it here with a new date and identify the approving role. Code and user instructions must not override these decisions by implication. Where code and a decision differ, the decision is right until this file is changed.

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

**Decision:** The Headmaster, the Assistant Head (Domestic) and Senior Housemasters may authorize general emergency departures. The Medical Lead may authorize medical movements only. Housemasters may initiate but not authorize; gate officers never authorize.

Every emergency movement must record:

- the reason and destination;
- the authorizing person and time;
- the student and accompanying adult, where applicable;
- immediate guardian notification; and
- a post-review within 24 hours by the Headmaster or the Assistant Head (Domestic), and never by the person who authorized it (`D36`, `D37`).

Medical staff have their own role and must not be given `ADMIN` access as a workaround.

**Implementation status:** Implemented. Updated by `D37` on 2026-12-25.

---

## D3 — Late-return escalation

**Decision:** Escalation is graduated and configurable:

| Trigger | Action |
| --- | --- |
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

- The Headmaster or the Assistant Head (Domestic) may approve a short, time-bound exception with a written reason and review date.
- One exception lasts seven days at most. Going beyond seven days in total requires the Headmaster (`D37`).
- All exceptions appear in a weekly report.
- Permanent or implicit overcapacity is not permitted.

**Implementation status:** Implemented. Updated by `D37` on 2026-12-25.

---

## D6 — SMS

**Decision:** SMS remains disabled during the pilot.

When SMS is enabled:

- Use transactional messages only: exeat approval/return and late-return escalation.
- Do not include medical or disciplinary details.
- Use one approved sender ID.
- The school's package sets the monthly limit. The bursar has no part in SMS (`D23`, `D37`).
- Group messages require the Headmaster's approval and a recipient/quota preview (`D36`).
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
Assistant Head (Domestic) account can text a guardian group immediately at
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
| --- | --- | --- | --- |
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

**Status:** Partially superseded by **D10** on 2026-12-15 (module add-on fees and paid-band staff caps retired under Option A; student-count package fees, billing cycles, SMS/WhatsApp usage separation, tax lock, and Founding Pilot flat-fee freeze remain active).

### D9 planning addendum — Option A migration (superseded by D10)

The 2026-12-07 `SUKORA_MASTER_SPEC.md` records Option A as the future product direction: software modules are included in a student-count subscription, with separately disclosed third-party usage and agreed professional services. This conflicts with the tier and optional feature-group pricing recorded in D9.

**Status:** Superseded and implemented by **D10** on 2026-12-15 after owner confirmation of Option A commercial rules (`COML-01..15`, `O-001`). Historical invoices, active pilot agreements, and `PlatformAuditLog` history are preserved without silent customer repricing.

---

## D10 — Option A student-count subscription & all-modules-included entitlement model

- **Status:** Adopted
- **Date:** 2026-12-15
- **References:** `SUKORA_MASTER_SPEC.md` §12, §15.3 `P0.3`, Decision `D-A`, `COML-01`..`COML-15`, `O-001`

**Decision:** Migrate SUKORA commercial entitlements and billing catalog to **Option A**: all software module groups are included in every student-count subscription band with zero recurring module add-on fees, paid bands impose no active-staff account cap, and billing scales cleanly by active enrolled student capacity plus disclosed third-party messaging consumption and approved one-off professional services.

### Approved commercial rules

1. **Software modules included across all tiers (`COML-01`, `COML-02`):**
   - Core academic/administrative workflows (`academic_features`, `roster_import`) and all six canonical software module groups (`student_identity`, `boarding_management`, `movement_safety`, `student_welfare`, `guardian_communication`, `insights_reporting`, together with legacy aliases `roll_call`, `exeat_gate`, `sick_bay`, `student_id_cards`, `sms_dispatch`, `advanced_reports`) are included at **GH₵0** module add-on cost across `Free` sandbox, `Starter`, `Standard`, `Premium`, `Pilot`, and `Enterprise`.
   - Individual schools (for example, pure day schools) may still opt out of unused operational workflows such as `boarding_management` through explicit per-tenant revocation (`revoke_feature_entitlement` or onboarding deselection) without changing subscription pricing.
   - `ADD_ON_PRICES_PER_TERM` and recurring software add-on billing on new draft invoices are retired (`tenancy/services/invoicing.py`, `tenancy/migrations/0019_option_a_commercial_catalog.py`).
2. **Student-count bands & package pricing (`A1`):**
   - `Starter` (`<= 500` enrolled students): `GH₵900` termly / `GH₵350` monthly / `GH₵2,565` annual (`5%` annual discount across eligible recurring charges).
   - `Standard` (`<= 1,500` enrolled students): `GH₵2,500` termly / `GH₵950` monthly / `GH₵7,125` annual.
   - `Premium` (`<= 2,500` enrolled students): `GH₵4,500` termly / `GH₵1,700` monthly / `GH₵12,825` annual (Priority Support SLA included).
   - `Enterprise`: Custom negotiated student capacity and contract pricing.
   - `Free` sandbox: All software modules enabled for evaluation, capped at `50` enrolled students, `5` active staff accounts, `0` monthly SMS, and `priority_support=False`.
3. **Active enrolled student census rule (`A3`, `COML-03`, `O-001`):**
   - Enrolled student census counts strictly `Student.status == Student.EnrollmentStatus.ENROLLED` within the tenant schema (`Student.save`, `collect_tenant_usage`, and `_enrolled_student_census_for_tenant`).
   - Day and boarding students are counted identically once; pre-enrolment `AdmissionApplication` records and non-enrolled statuses (`Approved`, `Completed`, `Graduated`, `Transferred`, `Withdrawn`, `Archived`) are excluded.
   - New invoice calculations snapshot `enrolled_student_count` into `TenantInvoice.commercial_snapshot`.
4. **Paid-band staff caps removed (`A4`, `COML-07`):**
   - `Starter`, `Standard`, `Premium`, and `Enterprise` set `max_staff = None` and `SubscriptionPackageConfig.base_staff_capacity = None` unless an explicit custom staff cap (`custom_staff_capacity` or per-tenant override) is configured.
   - `Free` retains `max_staff = 5`; `Pilot` retains `max_staff = 40` under the pilot agreement.
   - `max_dormitories = None` remains uncapped across all plans.
5. **Preserved commercial & transition commitments (`A2`, `A4`, `COML-04`..`15`):**
   - **Founding Pilot agreement:** `Pilot` tier flat-fee `GH₵2,500`/term (`4`-term freeze from 2026-11-05, `max_students=2000`, `max_staff=40`, `max_sms_monthly=10000`, `priority_support=True`) is preserved intact.
   - **Historical immutability:** Issued, paid, and overdue `TenantInvoice` and `TenantInvoiceLineItem` rows are never altered retroactively.
   - **Growth blocks & optional SLA:** `+100`-student capacity blocks (`GH₵200`/term, termly/annual) and optional Priority Support SLA (`GH₵300`/term on `Starter`/`Standard`, included on `Premium`/`Pilot`) remain supported.
   - **Usage & services separation:** Prepaid SMS wallets (`SMSOnlineGH`), pay-as-you-go WhatsApp usage (`Meta`), and approved one-off professional services remain billed separately; `TAXABLE=False` launch lock remains unchanged.
   - **Public pricing gate:** `PRICING_PUBLIC_ENABLED` remains `False` until final launch approval, while `website/pricing.py` stays aligned with Option A copy and internal pricing guards (`website.tests.test_pricing`).

---

## D11 — Configurable school profile, levels, residency, and campuses

- **Status:** Adopted
- **Date:** 2026-12-19
- **References:** `SUKORA_MASTER_SPEC.md` `SCH-01`..`SCH-10`, roadmap `P2.1`

**Decision:** Each tenant represents one school and configures its identity, enabled
educational levels, residency mode, locale, and optional campuses within that tenant.

- Use explicit school level, grade, stream, and campus fields for new class groups;
  retain legacy SHS name parsing as a fallback for existing records.
- Programmes are required for SHS/SHTS classes and students, and optional for KG,
  Primary, and JHS.
- Default enabled levels to `["SHS"]` and residency mode to `mixed` to preserve
  existing school behavior.
- Campuses are tenant-local organizational locations with server-side campus-scoped
  access control (`O-008`). `ADMIN` / superusers and staff with `campus=None` retain
  all-campus access (preserving single-campus behavior). Any non-admin assigned to a
  campus is strictly restricted to that campus across Web views, REST API endpoints,
  search, admissions, gate, sick bay, roll call, housing, and reports, with `404` on
  out-of-campus record lookups. Deactivating a campus never widens access.
- Teacher student lookup, incident reporting, and academic oversight follow the same
  rule (2026-12-23; lookup was previously school-wide). Classes a person directly
  teaches or manages stay open on any campus. Staff who work across campuses should
  have no campus assigned.
- Guardian messaging follows the same rule (2026-12-23; it was previously
  school-wide). An Assistant Headmaster (Domestic) assigned to a campus sends group
  SMS to that campus only. An **emergency broadcast** starts on their campus but may
  be widened to every campus, because a school-wide danger must not wait; the 24-hour
  review still applies. Campaigns without a campus are addressed to every campus and
  stay visible to all campuses, unless they went to a house on another campus.
- In the WhatsApp inbox, a guardian with children on two campuses is visible to both,
  each seeing only its own students. Numbers that match no guardian are visible only
  to administrators and staff without a campus.
- The academic head and HOD dashboards count a teacher on a campus when they are
  assigned to it or teach a class there.
- Teacher incident reports, their reviews, and their alerts follow the student's campus
  (2026-12-23). People keep seeing reports they wrote. If a campus has no reviewer,
  administrators are alerted.
- Timetables follow the same rule (2026-12-23). A teacher shared between campuses is
  shown with their full week so clashes are visible. The whole school shares one
  timetable per year, so generating it, the bell schedule, departments, subjects, and
  period allocations stay open to an academic head on any campus.
- Finance ledgers, guardian portal accounts, and KG/Primary report-card templates
  remain out of scope.

---

## D12 — Exeat hours apply to departures, per school

- **Status:** Implemented
- **Approved by:** School management / project owner (2026-12-23)
- **Date:** 2026-12-19
- **References:** `core/services/exeat_times.py`, `core/migrations/0103_school_configuration_exeat_hours_and_gate_grace.py`

**Old rule:** One system-wide window (`EXEAT_ALLOWED_START_HOUR` /
`EXEAT_ALLOWED_END_HOUR`) applied to both the scheduled departure and the scheduled
return, each time a pass was validated. The gate could not log a departure before the
scheduled time.

**New rule:**

- Each school sets its own hours. The environment values only seed new schools.
- Only the scheduled **departure** must fall inside the hours. A return may be scheduled
  at any time after departure, within the category's maximum duration.
- The hours are checked when a pass is created, not each time it is saved later, so
  changing a school's hours does not invalidate existing passes. The gate still checks
  the actual departure time.
- The gate may log a departure up to `gate_departure_grace_minutes` early (default 30).

---

## D13 — Exeat passes expire and cannot be backdated

- **Status:** Implemented
- **Approved by:** Project owner (backdating decided 2026-12-22; expiry and approval rules 2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/exeat_times.py`, `core/services/exeat_workflow.py`, `core/services/gate_movements.py`

**Old rule:** A pass could be created or rescheduled into the past, and an approved pass
that was never used could still be used to leave after its return time.

**New rule:**

- Nobody, including senior roles, may create or reschedule a pass into the past. The
  departure may be at most 5 minutes ago, to allow for a student who is leaving now. The
  return must be in the future.
- A request whose return time has passed cannot be approved, including by emergency
  override. It must be rescheduled, rejected, or cancelled.
- The gate refuses a departure from the expected return time onward, including for
  emergency override passes. Returns are accepted however late.

**Reason:** A backdated pass could cover an absence after the event, and an old unused
pass could still let a student leave.

---

## D14 — Required sign-offs block approval all term

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/exeat_workflow.py`, `core/permissions.py`

**Old rule:** A category's sign-offs were checked only when the pass fell in a restricted
period, such as examinations. In ordinary weeks a medical pass could be approved with no
medical sign-off, and medical staff had no way to give one.

**New rule:**

- A pass cannot be approved until every sign-off its category lists is confirmed. By
  default Medical passes need `medical` and Academic Activity passes need `teacher`.
- The medical lead gives the medical sign-off. A teacher or form master assigned to the
  student's class gives the teacher sign-off. The Headmaster/`ADMIN`, Assistant Headmaster
  (Domestic), and Senior Housemaster may give either.
- A medical lead's own approval of a medical pass records the medical sign-off. Senior
  leaders must record a sign-off before they approve.
- A declined sign-off blocks approval until someone who may give it changes it.
- Sign-offs can be given or changed only while the request is pending.
- The emergency override does not need a sign-off. It still needs a reason and creates a
  24-hour review.

**Reason:** The listed sign-offs were not protecting students outside restricted periods.

---

## D15 — Closed terms, overdue reviews, and alerts without a housemaster

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/exeat_workflow.py`, `core/services/late_returns.py`, `core/services/daily_digest.py`, `core/services/teacher_lookup.py`

**Old rule:** A pending request from a closed term could be approved but not rejected. An
overdue emergency review reminded nobody. A missed-return alert was dropped when the
student's house had no housemaster with a login. The teacher student lookup did not say
who approved a pass.

**New rule:**

- A request from a closed term cannot be approved, but it can be rejected. The emergency
  override still works. Approved passes from a closed term still cannot be cancelled.
- Each `ADMIN` and Domestic Head is alerted once when an emergency review passes its
  24-hour deadline, except the person who authorized the emergency. Their morning digest
  counts the reviews still overdue.
- When a student has no housemaster with an active login, missed-return, unrecorded
  departure, and late-return incident alerts go to the Senior Housemasters and Domestic
  Heads of the student's campus, or to `ADMIN` accounts if there are none.
- The teacher student lookup shows who approved the pass.

**Reason:** Requests must not outlive their term, safety alerts must always reach someone,
and staff must be able to check that an authorized person signed a pass.

---

## D16 — An emergency override replaces an unused pass

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/exeat_workflow.py`, `core/views.py`

**Old rule:** A student may hold one active pass. An unused approved pass blocked every
other approval, including an emergency override, until staff cancelled or reconciled it.

**New rule:**

- Approving a medical or emergency pass through the emergency override cancels the
  student's unused pass in the same step. This includes a pass for a future date, and one
  from a closed term, which staff still cannot cancel by hand (`D15`).
- A pass is unused when no departure is recorded at the gate and it is not reconciled. If
  the student is recorded as out, the override is refused until their return is recorded.
- Anyone who may authorize the override may replace the pass, whatever its type.
- Both passes name each other in their remarks and the audit log records the replacement.
  Guardians are not sent the cancellation message, which says the student remains on campus.
- Ordinary approval is unchanged: the old pass must be cancelled or reconciled first.

**Reason:** An unused pass must not delay a student who needs to leave urgently.

---

## D17 — The public QR check stops authorizing an overdue student

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/public_student_pass.py`, `templates/core/students/public_exeat_check.html`

**Old rule:** Once a departure was recorded, the public QR page and API reported
"Authorized movement" until a return was recorded, however late the student was.

**New rule:**

- From the expected return time, with no extra minutes, the page shows "Pass expired" and
  asks the reader to contact the school. The API returns `movement_authorized: false` and
  `pass_expired: true`.
- This applies whether the departure was recorded at the gate or by reconciliation.
- The pass stays open until a return is recorded, so concern reports still attach to it.
- The page still shows no name, destination, reason, or times.

**Reason:** Someone checking an ID in town must not be told that an overdue student is
authorized to be out.

---

## D18 — Promotion, year-end, and boarding follow the student's real level

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/school_levels.py`, `core/services/student_progression.py`, `core/tasks.py`, `core/services/placement.py`

**Old rule:** Promotion, year-end, and dormitory counts read the first digit of the class
name, so they worked for SHS only. The nightly completion job marked the whole year as
finished, and the rollover then refused to run for the other classes.

**New rule:**

- SHS and SHTS share the same rules, but their names, classes, and counts stay separate.
- Each class moves to the next year of its own level. KG 2 moves to Primary 1 and Primary 6
  to JHS 1 when the school runs the next level; otherwise those students are completed.
- JHS 3, SHS 3, and SHTS 3 are always completed. JHS 3 never moves into SHS automatically.
- The nightly job completes final-year students only. It no longer blocks the rollover.
- The rollover skips students already promoted into, or admitted for, the new year. It
  reports, and does not move, a student whose class level is unclear.
- A class never moves into another campus.
- SHTS boarders are placed and counted in their own year. KG, Primary, and JHS boarders
  still use the Form 1 places.

**Reason:** Schools running levels other than SHS could not promote students correctly.

---

## D19 — Guardian messages and timetables use the class's real level and year

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/models.py` (`ClassYear`), `core/services/group_sms.py`, `core/services/whatsapp.py`, `core/services/timetable.py`, `core/timetable_views.py`

**Old rule:** A "form" message went to every class whose name began with that digit. Weekly
periods and printed booklets knew only Forms 1 to 3, whatever the class's level.

**New rule:**

- SMS and WhatsApp messages go to one class year, such as Primary 4, JHS 2, or SHTS 1.
  SHS 2 and SHTS 2 are always separate groups.
- SHS keeps the values `1`, `2`, and `3` in saved records and in the API.
- The message preview also counts students whose class does not say which year it is.
- Weekly periods are set for each class year. Rows saved before this change are for SHS.
- SHTS classes use the SHS periods for the same year until they have their own. KG,
  Primary, and JHS classes use the subject's default periods until they have their own.
- Timetables are printed by class year.

**Reason:** A message for one level must not reach guardians in another, and each level
needs its own weekly periods.

---

## D20 — Grades and report cards follow the class's level

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/teaching_learning.py` (`grading_bands`), `core/models.py` (`GradingScale`, `GradeBand`, `SchoolConfiguration.show_jhs_class_position`), migration `0107`

**Old rule:** Every level was graded A1 to F9, and pages called term results "WASSCE".

**New rule:**

- JHS uses the NaCCA scale in every school: HP from 80, P from 68, AP from 54, D from 40,
  and E below 40. A score of 67.5 stays AP until it reaches 68.
- JHS report cards explain these grades under the table. Cards that still show A1 to F9
  do not carry this key.
- KG and Primary show scores only until the school adds its own grades.
- SHS and SHTS share one scale, starting with the same A1 to F9 grades as before. A
  school can change it under Configuration → Grading scales (`D34`). A1 stays at 80 until it is confirmed with WAEC.
- An unlabelled class counts as SHS only in a school that teaches SHS or SHTS.
- A school can hide class position on JHS report cards. It is shown unless switched off.
- Unlocked gradebooks get the right grades the next time their marks are saved. Locked
  gradebooks are never recalculated, including through the API.
- Pages no longer call term results "WASSCE".

**Reason:** A1 to F9 are SHS grades, and using them for younger learners is misleading.

---

## D21 — Records and totals follow every active calendar

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-23)
- **Date:** 2026-12-23
- **References:** `core/services/calendar_guard.py`, `core/services/roll_call.py`, `core/services/reports.py`, `core/services/teacher_lookup.py`

**Old rule:** When levels had different active terms or semesters, incidents, boarding
totals, and pass checks all used whichever one started last.

**New rule:**

- A new conduct incident goes under the student's own term, whether it is entered on the
  web, sent through the API, or created from a missed roll call. Older records are not
  moved.
- The Boarding KPI Pack and "Current Terms" on the conduct page cover every active term by
  default. One term can still be chosen.
- KPI exports use the same default as the page. They used to cover all time.
- A past pass check is refused only for students whose own term had not started.
- Last year's terms are ignored once the new year has an active term.
- A house roll call still stores one term, because the house may hold several levels.
  Attendance for a single term therefore counts only the roll calls stored under it.

**Reason:** Choosing one calendar hid records from the others.

---

## D22 — Students leave and return through a recorded request

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `core/services/student_status.py`, `core/student_status_views.py`, `core/models.py` (`StudentStatusRequest`), migration `0108`

**Old rule:** An administrator changed a student to Transferred or Withdrawn from a list in
Django Admin. No date, reason, or second person was recorded.

**New rule:**

- Administrators, assistant heads, and Senior Housemasters can ask for a transfer, a
  withdrawal, or a re-admission. Only an administrator can finalise or reject it.
- An administrator may finalise their own request, because some schools have only one. The
  request then shows that the same person did both.
- A request cannot be finalised before its date.
- A student cannot leave while an exeat is pending or still active, or while they are in the
  sick bay. Open late returns, disputes, and absence reviews are shown but do not stop it.
- Leaving frees the bed, stops the printed QR card, and ends the student's place in the
  enrolled count. Their class, housing, and records are kept.
- A returning student keeps the same record and gets a new class, bed, and QR card. Bed,
  capacity, and enrolment limits apply as for a new student.
- Django Admin can no longer set or undo Transferred or Withdrawn. Roster import can still
  add students who had already left. Graduated and Archived are unchanged.
- Guardians are not messaged automatically, and no official transfer letter is produced.

**Reason:** Leaving affects beds, safety records, and billing, so it needs a date, a reason,
and a named decision.

---

## D23 — School fees are recorded by hand, with an administrator approving exceptions

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `finance/`, `core/models.py` (`StaffRole.BURSAR`), migrations `core 0109` and `finance 0001`

**Old rule:** SUKORA kept no school fees. The bursar had no role of their own and was mapped
to finance and SMS reporting only.

**New rule:**

- Only an administrator sets prices. A price is for one term and can be narrowed to a school
  level, a class year, and day or boarding students. The closest match is used. Changing a
  price does not change bills already sent. Since 2027-01-01 a missing price can also be added
  on the Bill a class page, by the same people.
- The bursar has their own role, which opens the fees pages and nothing else. Administrators
  can do everything a bursar can.
- Payments are entered by hand as cash, bank, or mobile money. Bank and mobile money need a
  reference. Money clears the oldest bill first, and anything extra goes towards the next bill.
- Discounts, scholarships, payment reversals, bill cancellations, and refunds need an
  administrator's approval. An administrator may approve their own request, because some
  schools have only one. The request then shows that the same person did both.
- Bills, payments, and approvals are never edited or deleted. Mistakes are cancelled or
  reversed, and stay on the record.
- Closing a day's cash stops more cash being added to it. A difference needs a note.
- Unpaid fees show a warning when a student leaves, but do not stop them. Students who have
  left can still pay.
- Online payments, fee reminders by SMS, fees in the mobile app, prices per campus, expenses,
  budgets, suppliers, and payroll are not included.

**Reason:** Schools need bills, receipts, and a list of who owes, with a clear record of who
allowed any reduction or refund.

---

## D24 — Each school sees only what fits its level

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24; shared pages and sick bay the same day)
- **Date:** 2026-12-24
- **References:** `tenancy/entitlements.py`, `core/models.py` (`SchoolConfiguration.has_secondary_levels`), `core/permissions.py` (`works_with_secondary_students`), `core/test_school_type_views.py`

**Old rule:** Menus, forms, and roles followed the subscription and the staff role only. A primary
school saw exeats, houses, roll call, and programmes.

**New rule:**

| | KG and Primary | JHS | SHS and SHTS |
| --- | --- | --- | --- |
| Students, attendance, results, fees, messages | Yes | Yes | Yes |
| Programmes | No | No | Yes |
| Exeats, gate, houses, dormitories, roll call | No | No | Yes |
| Housemaster, house tutor, and gate roles | No | No | Yes |
| Person in charge of a class | Class Teacher | Class Teacher | Form Master |
| Heads of department | No | Yes | Yes |

- The rule covers pages, forms, student import, and the mobile API. Typing the address of a
  hidden page does not open it.
- In a school with basic and SHS levels, administrators see both. Only SHS and SHTS students can
  have a programme, house, or exeat. Teachers see exeats only if they teach or look after an SHS
  or SHTS class this year.
- Basic schools never get boarding pages, even though some private ones board.
- STEM schools use the SHS level and add their own programmes. There are no fixed subject lists.
- Old records are hidden, never deleted. A school cannot remove its SHS and SHTS levels while an
  exeat is pending or active.
- SHS-only schools are unchanged, apart from the sick bay.

**Shared pages (added 2026-12-24):**

| | Old rule | New rule |
| --- | --- | --- |
| Sick bay check-in | Boarders only | Any active student, in every school |
| Reports in a basic school | House and dormitory columns | Class column; no staff activity report |
| Fee prices in a basic school | Day or boarding choice | No choice; an older price keeps its own |
| Messages to parents | One class year in a basic school | Schools with basic levels can also choose all students |
| Parents' WhatsApp menu | Exeat status and housemaster for every parent | Only for parents with an SHS or SHTS child |
| Morning boarding digest | Every school with Insights | Schools with an SHS or SHTS level |
| Public exeat check in the mobile API | Every student | SHS and SHTS students, as on the website |

Reports in combined schools still use house and dormitory. The mobile API still returns the house and
exeat fields, empty for basic students, so that the app keeps working. The word "Day" stays on
student ID cards. Schools edit their own starting conduct categories and WhatsApp help topics.

**Reason:** Staff of basic schools were shown features that do not apply to them.

---

## D25 — SHS students can take subjects from other programmes

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `core/services/subject_choices.py`, `StudentSubjectChoice` in `core/models.py`, `core/test_subject_choices.py`

**Old rule:** Every student took every subject taught to their class, and nothing else.

**New rule:** SHS and SHTS students stay in one class, grouped by programme, and take all its
subjects until staff record a difference. KG, Primary and JHS are unchanged, and so is an SHS that
records nothing.

| | Rule |
| --- | --- |
| Who records choices | Academic Head and administrators, for the current year. Form Masters can view their class. |
| Core subjects | Cannot be left out |
| Subject from another class | The class must be in the same year and campus, with a teacher for the subject. SHS and SHTS classes can mix. |
| Subjects that share a period | One only |
| Marks already entered this term | Block the change |
| Registers and mark sheets | List only the students who take the subject with that class |
| Results | Outside subjects appear on the student's report card and on their own class's broadsheet. Position is among everyone taught together. |
| Lesson clash | Warning only |
| Fewer than 7 or more than 12 subjects | Warning only |
| More than 9 examined subjects in Form 3 | Warning only |
| Dropped subject | Earlier results stay |
| New school year | Staff can copy last year's choices. If the other class has no match, staff choose one. |

Every change is kept in the audit log with who made it and when.

**Reason:** The new curriculum lets SHS students take subjects from other learning areas.

**Sources (read 2026-12-24):** NaCCA's
[subject combination guidelines](https://nacca.gov.gh/subject-combination-guidelines-secondary-education/)
allow 7 to 9 subjects at WASSCE and let schools adapt the combinations to their resources. The
[Student Transcript Portal](https://stpshs.waecgh.org/index.html) registers 7 to 12 subjects.

**Not covered:** SUKORA does not check NaCCA's lists of allowed combinations. The timetable
generator does not avoid clashes for students who attend another class.

---

## D26 — A second person approves results

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `core/services/mark_approval.py`, `MarkStatus` and `MarkChange` in `core/models.py`, `core/test_mark_approval.py`

**Old rule:** An HOD, Academic Head or administrator could lock or unlock a gradebook at any time.
A student with no mark counted as 0. Changed marks were not recorded.

**New rule:** At every level, results are final only after someone other than the teacher approves
them.

| | Rule |
| --- | --- |
| Submit | The subject teacher, once every student has a score, Absent or Excused. If classwork counts, there must be at least one exercise. The Academic Head or an administrator can submit for a teacher who is unavailable. Marks then become read-only. |
| Approve or return | The HOD for their department's subjects, the Academic Head or an administrator. KG and Primary have no HODs. |
| Who cannot approve | Anyone who teaches that subject to that class, or who submitted the marks |
| Return or reopen | Needs a reason. The marks must be submitted and approved again. |
| Absent | Counts as 0 and shows as "Absent" |
| Excused from an exercise | The exercise is left out of that student's total. If excused from every exercise, the exam counts for the whole result. |
| Excused from the exam | No total, grade or position, and left out of the average |
| Results not approved yet | Can be printed, marked "Provisional" |
| Mark history | Each change keeps the old mark, new mark, person and time |
| Django Admin | Marks and results are view-only |

Gradebooks that were already locked count as approved. Unlocked results from earlier school years
are not marked "Provisional", because they were issued before approval existed.

**Reason:** Schools need a second check on results, a fair result for sick students, and a record of
who changed a mark.

---

## D27 — Who may collect a child, and who must not

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `core/services/student_contacts.py`, `StudentContact` in `core/models.py`, `core/test_student_contacts.py`

**Old rule:** A student had a main and a second guardian, with a name and phone numbers only. Nothing
recorded who may collect the child or who must be kept away.

**New rule:** At every level, a school can list more people for a child, say who may collect them,
and block a person from one child.

| | Rule |
| --- | --- |
| Who edits contacts | Staff who can already edit student records |
| May collect | Yes, No or Not confirmed. Everyone starts as Not confirmed, including existing guardians. |
| Nobody may collect | Allowed, but shown on the student's record, the class teacher's page and the gate search |
| Call order | Who to call first, second and so on in an emergency |
| Checked number | Staff record who checked it and when. A new number has to be checked again. |
| Who blocks and unblocks | Administrators only. A reason is required, and only administrators can read it. Others see "Must not collect. Call the office." |
| Blocking the main guardian | Another contact must become the main guardian in the same step |
| After a block | The person gets no more messages about that child. Waiting messages and open exeat links are cancelled. They cannot be made a guardian of that child again, on the web or the app. |
| Recognising a blocked person | By name or phone number |
| At the gate | A blocked visitor is stopped. The web gate page can check them in only after the officer confirms that the office approved it, and keeps the officer's name. |
| Class teachers | See names, relationships and collection for their own class, but no phone numbers |

School messages still go only to the main and second guardian. A block covers one child, so the same
person may still be a guardian of another. Group notices reach them only for that other child.

**Reason:** Schools must be able to show who was allowed to take a child, and keep out a person the
family or a court has ruled out.

---

## D28 — Console billing and setup rules

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `tenancy/services/` (`payments.py`, `invoicing.py`, `subscriptions.py`, `features.py`, `sms_billing.py`, `jobs.py`), `platform_console/tests/test_console_audit.py`

**Old rule:** Settling an invoice switched an inactive school on without any checks. A part-paid
invoice could be cancelled, which trapped the money on it. A plan change kept the old plan's limits.

**New rule:**

| | Rule |
| --- | --- |
| Paying an invoice | Renews the subscription. An inactive school switches on only if it passes the readiness checks. If not, it stays inactive and the operator sees why. |
| Cancelling an invoice | Not allowed while money is on it. Refund first, then cancel. |
| Invoices cancelled earlier with money on them | Can still be refunded, but take no new payments |
| Changing plan | The new plan's student and staff limits apply. Limits saved for the old plan are removed and kept in the audit record. |
| Changing only the billing cycle | Keeps the school's own limits |
| SMS top-up reference | Counts once per school |
| Switching a feature off | Final. Old feature names can no longer switch it back on. |
| School setup | Can be queued once. Only a failed or interrupted setup can be repeated. |

**Reason:** The platform admin must be able to trust what the console says about money, limits and
school status.

---

## D29 — School setup follows the school's levels

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `tenancy/services/onboarding.py` (`SetupProfile`), `tenancy/services/school_setup.py`, `platform_console/tests/test_onboarding_levels.py`

**Old rule:** Every school set up in the console started as an SHS. A basic school could not add its
classes or import its students, and every school got one calendar of three terms.

**New rule:**

| | KG, Primary and JHS | SHS and SHTS |
| --- | --- | --- |
| Levels | Required in step 1, before the school can be created | Same |
| Day or boarding | Not asked | Required |
| Boarding and exeat features | Not asked, but kept in the plan in case the school adds SHS | Asked. Boarding starts switched off for a day school. |
| Calendar | Terms 1 to 3 | Semesters or terms |
| Classes | A number for each year. Two or more are lettered, such as P4A and P4B. | Made from programmes, such as 1AS1. SHTS classes start with SHTS. |
| Houses and programmes | Not asked | Asked. Dormitories and rooms are left out for a day school. |

- A school with basic and SHS levels sets both calendars. Term dates must fall inside the school year.
- Levels can be corrected until setup is complete, but a level that has classes cannot be removed.
- The other answers in steps 1 to 4 are locked once the school is being created. They are changed on
  the school's own page.
- The final check warns about a level without classes, but does not stop activation.
- Schools created with the command line still start as SHS.

**Reason:** Basic schools could not be set up correctly, and staff saw the wrong pages from day one.

---

## D30 — The console covers all platform work

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `tenancy/services/` (`operators.py`, `enquiries.py`, `subscriptions.py`, `jobs.py`, `backups.py`, `domains.py`, `tax.py`), `platform_console/tests/test_console_pages.py`

**Old rule:** Only a platform owner could change anything about billing. Operators, demo enquiries,
backups, tax and most subscription details needed the command line, or could not be changed at all.

**New rule:**

| Who | May change |
| --- | --- |
| Owner | Everything. Only owners see the Operators page. |
| Billing | Create and issue invoices, record payments, add SMS top-ups. Not refunds, cancellations, plans, prices or tax. |
| Support | Support records and demo enquiries |
| Everyone | Their own password. Every role can view the other pages. |

The platform API follows the same billing rule.

| | Rule |
| --- | --- |
| Operators | Switched off, never deleted. Switching off signs them out and ends their API access. Nobody can switch off or demote themselves, and the last owner who can sign in stays. |
| Passwords | Chosen by the operator from an emailed link that works once and expires. "Forgot password" never shows whether an account exists. |
| Suspending or cancelling | Needs a reason. The school becomes read-only and optional features are switched off. A suspension lasts until an owner restarts the school or an invoice is fully paid, even after the end date passes. |
| Restarting | Needs an end date that has not passed |
| Domains | The main domain, and the last working domain of an active school, cannot be removed |
| Backups | One at a time for each school, with the same options as the automatic backup |
| Tax | Charged only when both the console switch and the server's `TAXABLE` setting are on. Invoices already created keep their tax. |

**Reason:** The platform admin must be able to run the platform without the command line, and billing
staff must be able to do their daily work without owner access.

---

## D31 — Withdrawing an exeat request, and guidance cases

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `core/services/exeat_workflow.py`, `core/services/guidance.py`, `core/test_exeat_withdrawal.py`, `core/test_guidance.py`

**Old rule:** Only an approver could cancel an exeat request, so staff could not take back their own
mistake. The Counsellor role had a dashboard but no students and no work.

**New rule for exeats:** The person who made a request may withdraw it while it is pending, without a
reason. The history records who and when, the guardian's link stops working, and the guardian gets the
usual cancelled message. This also works for a request left over from a closed term. Approved passes can
still be cancelled only by approvers.

**New rule for guidance:** A Counsellor sees a student's details only through a case.

| | Rule |
| --- | --- |
| Who may refer | Teachers, form masters, house staff, heads, medical staff and administrators, for current students they can already see |
| Starting a case | A Counsellor may also open one without a referral. Search shows only name and class. Opening a case is recorded. |
| What a case shows | Class, house (SHS and SHTS only), contacts, conduct records and class attendance. Never medical notes, fees or exeats; absences for those reasons count only as "with permission". |
| Who reads the referral and notes | Counsellors on the student's campus. The person who referred can read their own referral. |
| Administrators | See that a case exists and its status, never the referral or notes. This includes superusers. |
| What the person who referred sees | The status, and an outcome if the Counsellor shares one. They are not told that the student already had a case. |
| Correcting a note | Add a new note. Notes are never changed or deleted (`D1`). |
| Alerts and history | Say that something happened, never the student's name in an alert, and never the reason or notes |

**Known limit:** Notes are hidden by the app but not encrypted. Someone with access to the database or its
backups could read them.

**Reason:** Staff need to correct their own mistakes. Counselling needs referrals, but a student's private
matters must stay with the Counsellor.

---

## D32 — A Growth package for up to 1,000 students

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `tenancy/migrations/0020_growth_package.py`, `tenancy/services/subscriptions.py`, `website/pricing.py`

**Old rule:** After Starter (500 students, GH₵900 a term) the next package was Standard (1,500
students, GH₵2,500 a term).

**New rule:** Growth sits between them.

| | Growth |
| --- | --- |
| Students | Up to 1,000 |
| Price | GH₵1,800 a term, GH₵700 a month, GH₵5,130 a year |
| Modules and staff | Every module, with no staff limit |
| Priority support | GH₵300 a term, on termly or annual billing |

Other prices are unchanged. No school is moved to Growth automatically, and issued invoices and the
pilot agreement stay as they are. Public prices stay hidden until `PRICING_PUBLIC_ENABLED` is on.

**Reason:** A school passing 500 students saw its termly package price rise from GH₵900 to GH₵2,500.

---

## D33 — "Waiting for you", one home page per role, and a grouped Admin menu

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-24)
- **Date:** 2026-12-24
- **References:** `core/services/waiting_work.py`, `templates/components/waiting_work.html`, `templates/base.html`, `core/test_waiting_work.py`

**Old rule:** Dashboards showed totals, and some counts could not be clicked. A teacher had two
dashboards. The administrator's menu was one long list of about 28 links.

**New rule:** A home page starts with the work waiting for that person. Each count opens the list it
counted, with the same campus and house limits. Counts of zero are left out.

| Role | What it counts |
| --- | --- |
| Administrator | Exeats, override reviews, transfers, admissions, fee requests, marks, teacher reports, late returns, disputes, roll-call corrections, WhatsApp messages |
| Assistant Head (Domestic) | Exeats, override reviews, late returns, disputes, corrections, transfers, teacher reports, WhatsApp messages, students without a bed |
| Senior Housemaster | Exeats, corrections, late returns, disputes, teacher reports, transfers, students without a bed |
| Housemaster | Exeats, late returns, disputes, teacher reports and students without a bed, for their own house |
| House Tutor | Roll calls still in progress |
| Assistant Head (Academics) | Marks, transfers, teacher reports |
| Head of Department | Marks |
| Form Master | Exeats to sign off |
| Teacher | Exeats to sign off, overdue assessment reminders |
| Medical | Medical exeats, students in the sick bay |

Counsellor, Bursar and Gate pages already showed their waiting work and keep their own layout.

- "Admissions to finish" includes accepted applicants who are not registered yet.
- Roll-call corrections include those waiting for a second approval.
- Every role has one menu link called "Dashboard". A teacher's home is the teaching page.
- Only the Admin menu is grouped. The group of the open page starts open.
- A Head of Department is offered Teacher Reports only if they also teach, because that page lists
  only their own reports.

**Reason:** Staff should see what needs them first, and reach it in one click.

---

## D34 — Public concerns, parent contact log, activity history and grading scales

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-25)
- **Date:** 2026-12-25
- **References:** `core/movement_concern_views.py`, `core/parent_contact_views.py`, `core/activity_history_views.py`, `core/grading_scale_views.py`, and the test file for each

**Old rule:** These records existed, but staff could reach them only in Django Admin, a report or the
mobile app. Nothing recorded who dealt with a public concern.

**New rule:** Each has its own page.

| Page | Who | Rules |
| --- | --- | --- |
| Public concerns | Administrator, Assistant Head (Domestic), Senior Housemaster; Housemaster for their own house | SHS and SHTS only. A review needs a note, keeps the person's name and the time, and is final. |
| Parent contact log | Administrator, both Assistant Heads, Senior Housemaster; Housemaster for their own house | House Tutors and class teachers do not see it. Entries are never changed; a correction is a new entry. A contact that needs action must have a follow-up date. |
| Activity history | Administrator | Shows the short summary only, never the recorded details, which can hold private reasons. |
| Grading scales | Administrator | KG, Primary and SHS/SHTS, and only the levels the school teaches. Each change is recorded. JHS stays on the NaCCA scale. |

- Django Admin can still show public concerns and parent contacts, but no longer change them.
- A blocked person is not offered when recording a contact, because the school must not contact them.
- A new contact needs an active term, so nothing can be added during a vacation. Follow-ups can still be
  marked as done.
- Automatic exeat messages share the log's table and are listed separately on the student's record.
- "Waiting for you" (`D33`) also counts public concerns and parent follow-ups that are due.

**Reason:** Staff could not act on reports from the public, or see what a family had been told.

---

## D35 — Teacher search without dormitories, and a warning when there is no Medical Lead

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-25)
- **Date:** 2026-12-25
- **References:** `core/services/teacher_lookup.py`, `core/permissions.py` (`sick_bay_cover_gap`), `templates/core/index.html`, `core/test_teacher_workspace.py`, `core/test_sick_bay_roll_call.py`

**Old rule:** Teacher search showed a student's house and dormitory. Nothing told an administrator that
the school had no Medical Lead.

**New rule:**

- Student Lookup, the quick search box and the search on the incident form show teachers the house only.
  Housemasters and other boarding staff still see dormitories on their own pages.
- The administrator's dashboard shows a warning when the school has the sick bay feature but no active
  Medical Lead, with the number of students still checked in.
- It also shows one when a student is checked in and no Medical Lead covers that student's campus.
- Owner accounts are not counted as Medical Leads.

**Exeat pages:** Covered later by `D40`, because boarding staff use the same pages.

**Reason:** A teacher does not need to know where a student sleeps. Schools must name a Medical Lead
before the sick bay is limited to that role.

---

## D36 — The Headmaster has a separate role

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-25)
- **Date:** 2026-12-25
- **References:** `core/services/headmaster.py`, `core/test_headmaster_role.py`, migration `core/0116_headmaster_role`

**Old rule:** The Headmaster used a named `ADMIN` account, so the IT administrator could make the same
final decisions.

**New rule:** `HEADMASTER` is its own role. It can do everything `ADMIN` can, and it makes the final decisions.

| Decision | Headmaster | Administrator |
| --- | --- | --- |
| Approve refunds, discounts, reversals and cancelled bills; set fee prices | Yes | No |
| Finalise or reject transfers, withdrawals and re-admissions | Yes | No |
| Decide exeats and emergency overrides, and review overrides | Yes | No |
| Approve group SMS; send or review emergency SMS | Yes | No |
| Approve results and extra beds | Yes | No |
| Remove a block on collecting a child (either may add one) | Yes | No |

- Other roles keep the approvals they had.
- While a school has no **active** Headmaster, its administrators keep every decision above.
- An administrator can name the first Headmaster. While **any** Headmaster account exists, even one that is
  switched off, only a Headmaster can give the role or change, reset, switch off or delete that account. This
  holds on the web, in the app and in Django Admin. An administrator who is not a superuser also cannot change a
  superuser account. Nobody becomes a Headmaster by invitation (`D38`).
- A Headmaster can name another. If the only one leaves, Eden Sys names the next with
  `create_school_user --role=headmaster`.
- Nobody is the second person on their own work. An administrator may be the second person only on a group
  message, emergency message or override that a Headmaster started, so a school with one Headmaster is not stuck.
- A pass or extra-bed approval that an administrator gave earlier stays valid.
- Known limit: a superuser account bypasses these rules.
- The migration changes no accounts. Each school names its own Headmaster.

**Reason:** An IT person should not be able to approve refunds, transfers or a child leaving school.

---

## D37 — One set of rules for approvals, reviews, alerts and extra beds

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-25)
- **Date:** 2026-12-25
- **References:** `core/services/exeat_workflow.py`, `core/services/late_returns.py`, `core/models.py`
  (`must_leave_to_another_approver`, `DormitoryCapacityException`), `core/permissions.py` (`users_who_may_see`),
  `core/test_conflict_free_rules.py`

SUKORA began as a boarding app in which the Senior Housemaster stood in for the Headmaster. It is now a complete
school system, so these rules replace that idea. "Headmaster" below means whoever has the final say: the
Headmaster, or an administrator while the school has no active Headmaster (`D36`).

| Subject | Old rule | New rule |
| --- | --- | --- |
| Reviewing an emergency override | The Headmaster or a named delegate. The app also let Senior Housemasters review. | The Headmaster or the Assistant Head (Domestic). A Senior Housemaster may authorize an override but never reviews one. |
| Your own exeat request | The role table forbade it for Housemasters, but the system allowed it. | Nobody approves an ordinary request they made. The Headmaster may, and the pass says the same person did both. |
| Alerts about a student | Late returns, new overrides, disputes and roll-call corrections went to senior staff on every campus. | Staff with a campus are told only about its students (`D11`). If nobody senior covers the campus, administrators get the late-return alert. |
| Extra beds (`D5`) | The text named the Senior Housemaster. A second week could be added without the Headmaster. | The Headmaster or the Assistant Head (Domestic). More than seven days in total needs the Headmaster. |
| SMS (`D6`) | The bursar set the limit and could approve. The Senior Housemaster could send an emergency broadcast. | The package sets the limit, the Headmaster approves, and the Headmaster or the Assistant Head (Domestic) sends emergency broadcasts. |
| Which source wins | `SUKORA_MASTER_SPEC.md` put code above decisions. | Decisions win. |

- **Emergencies do not wait.** A Senior Housemaster or the Assistant Head (Domestic) may use the emergency override
  on a request they made. Someone else reviews it within 24 hours.
- A person who cannot approve their own request can still withdraw it (`D31`).
- Extra beds: exceptions for one dormitory are added together unless there is a break of seven days or more between
  them. Cancelled ones do not count.
- Passes and extra beds that were approved before this decision stay valid.

**Reason:** The old text, the website and the app gave different answers to the same question. Approvals need a
second person, and a student's name should reach only the staff who look after that student.

---

## D38 — Staff join with an invitation code

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-25)
- **Date:** 2026-12-25
- **References:** `core/services/staff_invites.py`, `core/services/staff_invite_import.py`,
  `core/staff_invite_views.py`, `core/test_staff_invites.py`, `core/test_staff_invite_sending.py`, migration
  `core/0117_staff_invite_sending`

**Old rule:** Only the mobile app could make and use invitation codes. The app could invite a Headmaster or an
administrator, a code kept working after its sender left, and it did not ask for a campus.

**New rule:** The website and the app follow the same rules.

- The Headmaster and administrators invite staff. The code gives the role, house and campus the sender chose; the
  new person chooses only their name, username and password.
- A code works once, for seven days. It stops when it is cancelled, when its sender is switched off or is no longer
  a Headmaster or administrator, and when the role, house or campus is no longer in use.
- Wrong, used, expired and cancelled codes get the same answer. The website and the app each allow 60 tries in
  five minutes from one connection.
- **Headmaster and System Administrator accounts are never given by invitation.** Older codes for them have stopped.
- In a school with campuses the sender must choose a campus or "All campuses". House staff follow their house.
  Older codes made without this choice have stopped.
- A second Senior Housemaster could not be invited. Since `D42` one can.
- Nobody can join while the subscription is read-only or the staff limit is reached.
- A code is shown on screen once, or sent by SMS or email. A sent code is made at the moment of sending, only its
  hash is kept, and the SMS history shows it hidden. "Send again" makes a new code and stops the old one.
- Invitation texts count towards the school's SMS and never go to a number on the opt-out register. They need no
  Headmaster approval, because they are not group messages.
- One spreadsheet can invite up to 100 people, on the website only. Nobody is invited unless every row is correct.
- Making, sending again, cancelling and using an invitation are all in the Activity history, without the code.

**Reason:** Typing passwords for other people means sharing them. A code lets each person set their own, and it
must never give more access than its sender meant to give.

---

## D39 — Only the Medical Lead opens the sick bay

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-25; Headmaster confirmed 2026-12-26)
- **Date:** 2026-12-26
- **References:** `core/permissions.py` (`is_medical_lead`), `core/views.py`, `core/api/views/campus_care.py`,
  `core/test_sick_bay_roll_call.py`

**Old rule:** Administrators and owner accounts could open the sick bay, read the notes and check students in or
out, as the Medical Lead can.

**New rule:** Only an active Medical Lead can, on the website and in the app.

- Administrators, the Headmaster (`D36`) and owner (superuser) accounts are refused, even an owner account that
  has the `MEDICAL` role.
- Administrators and the Headmaster still see how many students are in the sick bay, without a link, and the
  warning from `D35`.
- A Medical Lead with a campus reaches only that campus's students (`D11`).
- Roll call, class registers, student exit checks and reports are unchanged. They show that a student is in the
  sick bay, or count visits, but never show the notes.
- A school without a nurse gives its first-aid person a second account in their own name, with the `MEDICAL` role.
- **Before release:** every school that uses the sick bay needs an active Medical Lead. Without one, nobody can
  check its students out.

**Reason:** Sick bay notes are about a child's health. Running the school or the system does not require
reading them.

---

## D40 — Exeat pages hide the dormitory from staff who only teach

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-26)
- **Date:** 2026-12-26
- **References:** `core/views.py` (`_can_see_dormitory`), `templates/core/exeats/`,
  `core/test_exeat_dormitory_visibility.py`, `core/api/tests/test_exeats.py`

**Old rule:** The exeat student search, request form and detail page showed the dormitory to everyone who could
open them, teachers included.

**New rule:** Teachers, Form Masters and Heads of Department who teach see the house only.

- The Headmaster, administrators, owner accounts, both Assistant Heads, the Senior Housemaster, Housemasters, House
  Tutors, the Medical Lead and gate officers still see the dormitory.
- Someone who teaches and also holds one of those roles keeps it, in every workspace.
- Teachers cannot open the approval pages, and the mobile app's exeat data never includes the dormitory. Neither
  changed.
- Who can open which exeat is unchanged.

**Reason:** The same as `D35`: a teacher does not need to know where a student sleeps.

---

## D41 — Moving an approved pass, and the exeats a Form Master can see

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-27)
- **Date:** 2026-12-27
- **References:** `core/services/exeat_workflow.py` (`reschedule_exeat`), `core/permissions.py` (`form_class_ids`),
  `core/views.py` (`_exeats_for_workspace`), migration `core/0118_exeat_moved_message`,
  `core/test_remaining_audit_fixes.py`

### Moving an approved pass

**Old rule:** An approved pass could be moved to any dates. The exam, blocked-period and longest-stay rules were
checked only when the pass was first approved, and the guardian was not told about the new dates.

**New rule:** The new dates must pass the same rules as a new request.

- A pass cannot move into an exam or blocked period, or past the longest stay. Staff choose other dates, or cancel
  the pass and make a new request.
- A pass approved as an exception keeps it only for the periods named in that approval. It cannot move into another
  one.
- Emergency passes approved by override can still be moved.
- The guardian gets a message with the new dates, by the school's usual SMS and WhatsApp settings.

### Exeats of a Form Master's own class

**Old rule:** On the website, a Class Teacher or Form Master saw only the exeats they asked for or had to sign off.

**New rule:** In the Form Master workspace they see every exeat of the students in their own class.

- They still cannot approve, reject or override an exeat.
- Other classes stay hidden, and the Teaching workspace is unchanged.
- When someone stops being Form Master of a class, they stop seeing its exeats.

**Reason:** Moving a pass must not be a way around a rule that approval enforces, and guardians must know when a
student will be away. A Form Master answers for the whole class and needs to know who is out.

---

## D42 — A school may have several Senior Housemasters

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-28)
- **Date:** 2026-12-28
- **References:** `core/models.py` (`senior_housemasters_for`), `core/services/staff_invites.py`, migration
  `core/0120_several_senior_housemasters_optional_index`, `core/test_senior_housemasters_and_index_numbers.py`

**Old rule:** A school had one Senior Housemaster. A second account or invitation was refused.

**New rule:** There is no limit.

- Each one covers the campus on their account, or the whole school if they have none (`D11`).
- Two on the same campus share one list, and the first to decide settles the request. One may approve a request the
  other made, but never their own (`D37`).
- The approval form, the "Routed to" note and the contact parents get on WhatsApp use the Senior Housemasters who
  cover the student. Anyone whose account is switched off is left out.
- When another is added, SUKORA names those the school already has, so that one who was replaced is not left active.
- There is no split between boys and girls.
- What a Senior Housemaster may do is unchanged.

**Reason:** A school with several campuses, or with a Housemaster and a Housemistress in charge, could not record
both. One of them had to share an account or do without.

---

## D43 — KG, Primary and JHS pupils may have no index number

- **Status:** Implemented
- **Approved by:** Project owner (2026-12-28)
- **Date:** 2026-12-28
- **References:** `core/models.py` (`needs_index_number`), `core/forms.py`, `core/services/student_import.py`,
  `core/services/student_completeness.py`, migration `core/0120_several_senior_housemasters_optional_index`,
  `core/test_senior_housemasters_and_index_numbers.py`

**Old rule:** Every student needed an index number. Setup told basic schools to repeat the admission number.

**New rule:** Only SHS and SHTS students need one.

- The website, the mobile app and student lists follow the same rule. A list for a school with KG, Primary or JHS may
  leave the column out.
- A number that is given must still belong to one student only.
- Moving a JHS pupil into an SHS or SHTS class on the student's record needs the number. A re-admission does not ask
  for it, so staff must add it the next time they edit the record.
- Numbers already saved are kept, including repeated admission numbers.

**Reason:** The number comes from the BECE at the end of JHS. Younger pupils have none, and a made-up one looks real.

---

## D44 — New students get the school's next admission number

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-01)
- **Date:** 2027-01-01
- **References:** `core/services/admission_numbers.py`, `core/forms.py` (`AdmissionNumberForm`,
  `StudentRegistrationForm`), migration `core/0121_admission_numbers_and_invite_email_error`,
  `core/test_admission_numbers.py`

**Old rule:** Staff typed every admission number.

**New rule:** A school can have the next number filled in. It is off until an administrator or the Headmaster turns it
on in Configuration.

- The school chooses what the numbers begin with, whether to include the year, how many digits, and where to start.
- The next number follows the highest one already used with the same beginning. Students who have left are counted.
- The year is the one the current academic year began in. Counting starts again at 1 each year.
- Staff can change the number before saving. If the number filled in has just been used, the student gets the next free
  one and the page says so. A number that staff typed is never swapped.
- Student lists from Excel work as before, and numbers already saved do not change.

**Reason:** Staff had to look up the last number used, and two people could pick the same one.

---

## D45 — The PTA has its own portal, and fees show totals for each payment mode

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-01)
- **Date:** 2027-01-01
- **References:** `pta/`, `templates/pta/`, `pta/middleware.py`, `finance/services.py` (`payment_mode_totals`),
  migration `pta/0001_initial`, `pta/tests/`, `docs/QUICK_START_PTA.md`

**Old rule:** SUKORA had no PTA records. School fees showed a day's cash, but no totals for mobile money or the bank.

**New rule:** Every school can switch on a separate PTA portal. It starts off.

- The chairman approves, the treasurer records, and the secretary reads totals without students' names.
- The Headmaster or an administrator appoints the chairman and reads only the summaries the chairman shares. No staff
  or owner account can open the PTA's books, and no PTA account can open a school page. Staff pages and Django Admin
  cannot change a PTA login.
- Dues are for each student, never for a family. They cover every student or chosen forms. A student with no linked
  parent can pay.
- Dues are shown as voluntary. The chairman can pause collection, and refunds still work while it is paused.
- Payments are made outside SUKORA and recorded with their transaction ID. Online payment is left for later.
- The fees **Payment modes** page totals cash, bank and mobile money between two dates, for the bursar, administrators
  and the Headmaster. Staff with a campus see only their own office.

**Reason:** PTA money belongs to the parents, so it must not mix with school fees or be open to staff. In September 2026
GES put PTA dues in SHS and SHTS on hold during a court case, so a school must choose to switch this on, and must be
able to stop and refund.

---

## D46 — The school records who collects a child

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-02)
- **Date:** 2027-01-02
- **References:** `core/services/student_contacts.py` (`resolve_handover`), `core/services/gate_movements.py`, migration `core 0122`, `core/test_gate_handover.py`

**Old rule:** The gate recorded when a student left and who logged it, not who took the student.

**New rule:** A departure logged on the website says who collected the student.

| Choice | Rule |
| --- | --- |
| One of the child's contacts | Blocked people and contacts marked "May collect: No" are not offered and are refused. "Not confirmed" contacts are offered and say so. |
| Leaving on their own | Allowed |
| Someone else | Needs their name and who at the office approved it. A blocked or refused name or phone number is refused. |

- The details are copied onto the gate record, shown on the exeat, and named in the parent's departure SMS.
  The WhatsApp departure template is unchanged.
- The mobile app may send the collector. Until the app is updated it may leave it out.
- Reconciling a missed departure does not ask for a collector.

**Reason:** A school must be able to say who took a child away.

---

## D47 — A reopening-day list shows which boarders are not back

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-02)
- **Date:** 2027-01-02
- **References:** `core/services/arrival_check.py`, `core/arrival_check_views.py`, migration `core 0123`, `core/test_arrival_check.py`

**Old rule:** Nothing recorded which boarders had returned after a break.

**New rule:** SHS and SHTS schools can open one reopening-day list at a time.

| | Rule |
| --- | --- |
| Who is expected | Current boarders, worked out each time from the student records |
| Who opens it | Headmaster, administrator, Domestic Head, Senior Housemaster |
| Who closes it | The same, but only staff who are not limited to one campus |
| Who ticks arrivals | The same, plus Housemasters and House Tutors for their own house |
| Who messages parents | The Headmaster (or an administrator standing in) and the Domestic Head |
| Messages | To the main guardian, at most once a day for each child. Not to a student who is signed out on an exeat that is still running. |

Opening, closing, messaging and removing a tick are kept in the activity history.

**Reason:** Schools need to know early who has not come back, and tell their families.

---

## D48 — Students can report a worry without giving their name

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-02)
- **Date:** 2027-01-02
- **References:** `core/services/speak_up.py`, `core/speak_up_views.py`, migration `core 0124`, `core/test_speak_up.py`

**Old rule:** There was no way for a student to report a worry to the school through SUKORA.

**New rule:** A school may open one speak-up box. Students scan its poster and send a report without signing in.

| | Rule |
| --- | --- |
| What is stored | The subject, the words written, whether it is about the Headmaster, the campus if chosen, and the time. No name, phone, account or network address. |
| Who reads | Active School Counsellors and the Headmaster |
| A report about the Headmaster | Counsellors only. The Headmaster gets no alert, count or history entry for it. |
| Administrators and platform accounts | Open and close the box and print the poster. They do not read reports. |
| Opening | Needs an active School Counsellor account |
| Follow-up | Readers add notes and set the status. Notes and reports are never edited or deleted. |
| Flooding | One network may send 30 reports an hour |

The public page shows Ghana's emergency number 112, the Helpline of Hope numbers of the Ministry of
Gender, Children and Social Protection, and the school's own contact person.

**Reason:** Students may be afraid to report bullying or harm if they must give their name.

---

## D49 — A school can set itself up from one workbook

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-02)
- **Date:** 2027-01-02
- **References:** `core/services/setup_workbook.py`, `finance/services.py` (`record_opening_balance`), migration `core 0125`, `core/test_setup_workbook.py`

**Old rule:** Students and staff were imported from separate files. Subjects, classes, houses, opening
fee balances and past results were typed in one at a time or could not be entered.

**New rule:**

| | Rule |
| --- | --- |
| Who | Administrator and Headmaster |
| Saving | All sheets or nothing. "Check the file" saves nothing. |
| Already there | Programmes, subjects, classes, houses and dormitories that exist are left alone |
| Students and staff | The same checks as the existing student and staff imports. Invitations go out only when imported. |
| Opening balances | Needs the Headmaster's final say (D36). Billed once for each student as "Balance brought forward", in the current term. |
| Past results | Kept apart from marks entered in SUKORA. A different result for the same student, term and subject is refused. |

**Reason:** Setting up a new school should not take many separate imports.

---

## D50 — Health alerts and medicines

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-02)
- **Date:** 2027-01-02
- **References:** `core/services/health.py`, `core/health_views.py`, migration `core 0126`, `core/test_health_records.py`

**Old rule:** SUKORA held no health information beyond sick bay visit notes.

**New rule:**

| | Rule |
| --- | --- |
| Full records | Medical Lead only, as for the sick bay (D39). Administrators, the Headmaster and platform accounts may not open them. |
| Sharing | The Medical Lead chooses, for each alert, whether care staff see it. Off until chosen. |
| What care staff see | The condition and the "What staff should do" note. Never the private details or medicines. |
| Care staff | Housemasters and House Tutors (own house), Senior Housemaster and Domestic Head (boarders), class teachers (own class) |
| Medicines | Recorded with name and time; never edited or deleted |
| Bulk entry | The Medical Lead uploads a list from their own page. Health data is not part of the setup workbook, because administrators may not read it. |
| Activity history | Says that a record changed, never what it says |

A school without a nurse gives its health teacher a Medical Lead account in their own name (D39).
A health prefect is a student and gets no access.

**Reason:** Staff must know how to help a child in an emergency without reading the child's medical file.

---

## D51 — Each pupil has a cumulative record card

- **Status:** Implemented
- **Approved by:** Project owner (2027-01-02), from the sample card they supplied
- **Date:** 2027-01-02
- **References:** `core/services/pupil_record.py`, `core/pupil_record_views.py`, migration `core 0127`, `core/test_pupil_record.py`

**Old rule:** SUKORA printed a report card for one term. It had no record of a pupil's whole year.

**New rule:** For each academic year there is a printable card with:

| Part | Where it comes from |
| --- | --- |
| Student information | The student record |
| Terms 1, 2 and 3 for each subject | SUKORA marks; past results fill the terms SUKORA has no mark for. Excused marks are left out. |
| Final grade | The rounded average of the terms shown |
| Attendance | The class register. Late counts as present. Excused, sick and exeat days are shown on their own line and are not counted as present. |
| Conduct and behaviour | Written by the class teacher or academic leadership |
| Co-curricular activities | Added by the same people |

Class teachers open cards for their own class. The Academic Head, Headmaster and administrator open all.

**Still to confirm with a school:** that this sample is the card they use, and whether excused and sick
days should count as absent.

**Reason:** Basic schools keep this card for each pupil.

---

## D52 — Parents sign in with a code sent to their phone

- **Status:** Implemented, off until a school turns it on
- **Approved by:** Project owner asked for parent sign-in (2027-01-02); the choices below were made without them and need their check
- **Date:** 2027-01-02
- **References:** `core/services/parent_portal.py`, `core/parent_portal_views.py`, migration `core 0128`, `core/test_parent_portal.py`

**Old rule:** Parents had no way to see anything in SUKORA. They received text messages only.

**New rule:**

- A parent enters a phone number that is on a guardian record and gets a 6-digit code by text. There
  is no account and no password.
- The page shows that parent's own children only: class, house, attendance this term, fees owed and
  the last three exeats. It is read only.
- It does not show marks, health, counselling, discipline or welfare records.
- A code lasts 10 minutes, allows 5 tries and works once. One number gets 3 codes an hour. Only a
  hash of the code is stored.
- The page answers the same way for a number the school does not have.
- A person blocked for a child does not see that child.
- The school's administrator turns sign-in on. It needs text messages to be set up.

**Why no marks:** SUKORA has no step where the school releases results to parents. Showing marks
before they are checked would be wrong. A release step can be added if the owner wants it.

**Risk to accept:** whoever holds the number on a record can see that child. A school should check
numbers before turning this on, and change them when a parent changes number.

---

## D53 — Parents can pay fees by mobile money into the school's own Paystack account

- **Status:** Implemented, not switched on for any school and not yet tried against Paystack
- **Approved by:** Project owner asked for mobile money (2027-01-02); the choices below were made without them and need their check
- **Date:** 2027-01-02
- **References:** `finance/online.py`, `finance/online_views.py`, migration `finance 0002`, `finance/test_online.py`

**Old rule:** Only staff entered payments.

**New rule:**

- A signed-in parent (D52) may pay all or part of what is owed, from GH₵1, for their own child.
- Each school uses its own Paystack account. SUKORA never holds the money.
- The secret key is a server setting, not a database field: `PAYSTACK_SECRET_KEY_<SCHEMA>` with
  several schools, `PAYSTACK_SECRET_KEY` with one. There is no shared fallback between schools.
- A payment is entered in the fee accounts only after this server asks Paystack and the reference,
  currency and amount match. A webhook notice alone is never believed.
- A payment with a different amount or currency is marked **Needs checking** and is not entered.
- With a test key, payments are marked **Test only** and never entered.
- The receipt says "Paid online (Paystack)". Corrections use the existing correction and refund steps.
- Paystack is sent the amount, a random reference and a made-up email address. It is not sent the
  child's name or the parent's phone number.

**Not confirmed:** Paystack's documentation pages refused automated reading. The request and check
calls follow Paystack's published API specification; the webhook signature (HMAC-SHA512 of the body
in `X-Paystack-Signature`) comes from other sources. Make one test payment and one webhook delivery
with a test key before going live.

**Who pays Paystack's charge:** set in the school's Paystack dashboard. Either choice is accepted.

---

## Role model

The following role mapping is approved:

| Person / function | Role today | Target |
| --- | --- | --- |
| Headmaster | Own `HEADMASTER` role; makes the final decisions (`D36`) | Keep |
| System administrator | `ADMIN` role; runs the system, no final decisions once a Headmaster is named (`D36`) | Keep |
| Assistant Head (Academics) | Own `ACADEMIC_HEAD` role; timetable, teaching and marks | Keep |
| Assistant Head (Domestic) | Own `DOMESTIC_HEAD` role; boarding, override reviews, extra beds and emergency SMS (`D37`) | Keep |
| Senior Housemaster | Own `SENIOR_HOUSEMASTER` role; approves exeats and authorizes emergencies in every house they cover. A school may have several (`D42`) | Not the Headmaster's delegate; no override reviews (`D37`) |
| Medical / infirmary lead | Own `MEDICAL` role; medical passes, and the only role that opens the sick bay (`D39`) | Never `ADMIN` by default |
| Counsellor | Own `COUNSELLOR` role; guidance cases only (`D31`) | Keep |
| Bursar | Own `BURSAR` role; fees pages only (`D23`) | Keep; no price changes or approvals |
| PTA chairman, treasurer and secretary | No staff role; a `PtaOfficer` record opens the PTA portal only (`D45`) | Never a staff account |
| Housemaster | Existing `HOUSEMASTER` role | No approval of exeats they requested (`D37`) |
| House tutor | Existing `HOUSE_TUTOR` role; create/view exeats and roll call | No approval rights |
| Gate officer | Existing `GATE_OFFICER` role; verify and record movements | No authorization rights |

No shared accounts are permitted. Named accounts are required for every approval and every support session.

---

## Change control

1. Any change to these decisions must be recorded in this file.
2. State the old decision, the new decision, the reason, the approving role, and the effective date.
3. Update dependent code, tests, and user documentation in the same change where practical.
4. Do not infer a policy change from an implementation shortcut.
