# Project context

Persistent orientation for future coding sessions. Keep this concise and factual:
record durable project conventions, file ownership/behavior, decisions, and verified
commands. Before exploring a related task, check this file and `git status`; reread
only where the code changed, an anchor is stale, or the task needs new evidence.
Do not use this as a second task plan or copy unrelated task details into it.

**Last updated:** 2026-12-26

## Option A Commercial & Entitlement Baseline — Decision D10 / P0.3 (2026-12-15)
- **All Software Modules Included (`DECISIONS.md` `D10`, `tenancy/feature_defaults.py`, `tenancy/migrations/0019_option_a_commercial_catalog.py`):** Core workflows (`academic_features`, `roster_import`) and all six canonical software module groups (`student_identity`, `boarding_management`, `movement_safety`, `student_welfare`, `guardian_communication`, `insights_reporting`, plus legacy aliases) default to `True` at GH₵0 module add-on cost across every tier (`Free`, `Starter`, `Standard`, `Premium`, `Pilot`, `Enterprise`). Individual schools (e.g. pure day schools) may still opt out of unused modules via `revoke_feature_entitlement` or Step 4 onboarding deselection without changing billing rates.
- **Student-Count Bands & Uncapped Paid-Band Staff:** Package thresholds remain `Free <= 50` (5 staff, 0 monthly SMS), `Starter <= 500` (`GH₵900`/term), `Growth <= 1,000` (`GH₵1,800`/term, `D32`), `Standard <= 1,500` (`GH₵2,500`/term), `Premium <= 2,500` (`GH₵4,500`/term + Priority Support SLA), and `Enterprise` custom. Paid bands (`Starter`, `Growth`, `Standard`, `Premium`, `Enterprise`) set `max_staff = None` and `SubscriptionPackageConfig.base_staff_capacity = None` (`max_dormitories = None` everywhere). Founding Pilot (`GH₵2,500`/term flat fee, 4-term freeze, `2,000` students, `40` staff, `10,000` monthly SMS) and historical issued invoices remain untouched.
- **Billing, Census & Ineffective Grant Windows (`tenancy/entitlements.py`, `tenancy/services/{invoicing,subscriptions,features,onboarding}.py`, `website/pricing.py`):**
  - `ADD_ON_PRICES_PER_TERM` is `{}` and `_active_paid_addons_for_tenant()` returns `[]` so new draft invoices never bill recurring module add-ons (while still billing extra `+100` student blocks, optional Priority Support on Starter/Growth/Standard, prepaid SMS, WhatsApp usage, and approved one-off services).
  - `_enrolled_student_census_for_tenant()` counts strictly `Student.status == Student.EnrollmentStatus.ENROLLED` (excluding pre-enrolment `AdmissionApplication` records and non-enrolled statuses) and snapshots `enrolled_student_count` into `TenantInvoice.commercial_snapshot`.
  - `entitlement_value()` explicitly returns `False` for `ineffective_groups` (active `TenantFeatureEntitlement` rows outside `[starts_at, expires_at]`) so expired/future windows fail closed under Option A defaults.
  - `website/pricing.py` copy reflects Option A with `PRICING_PUBLIC_ENABLED = False` (`website.tests.test_pricing` guards intact).

## School Setup and First Administrator Sign-in (2026-12-23)
- `tenancy/management/commands/_school_setup.py`: the `create_*` setup commands use `setup_tenant_context`, which accepts a school that is not active yet because activation requires a calendar. Roster import and year progression keep `tenant_context`/`get_active_tenant`, which are active-only.
- `schoolsystem/settings/base.py`: declare scheduled tasks in `PERIODIC_TASK_SCHEDULE`; `CELERY_BEAT_SCHEDULE` is that mapping only when `BACKGROUND_JOBS_ENABLED` is on. Each key must also exist in `run_periodic_job.PERIODIC_JOBS` (tested) and in the README 10.5 cron list. A blank `PGSSLMODE` is removed from the environment because libpq rejects it.
- `tenancy/services/administrators.py`: a console-created administrator has no password. A platform owner emails a single-use link from the school's Overview tab; it works only for active schools and accounts without a password, and is audited as `administrator_sign_in_link`.
- `sukora-main` (remote `sukora`) shares no history with `staging/render-preview` (remote `origin`). README 10.7 has the one-time server move.

## Student Transfers, Withdrawals and Returns — `D22` (2026-12-24)
- `core/services/student_status.py` is the only place that sets `Transferred` or `Withdrawn` on an existing student, or enrols a leaver again. Completed `StudentStatusRequest` rows are the dated history; `placement` holds names, not links. Pages: `core/student_status_views.py`.
- A leaver keeps their class and bed fields. `INACTIVE_STATUSES` already excludes them from beds, capacity, and the enrolled count, so do not clear them.
- `Student.objects` hides every past student. Use `Student.all_objects` for history, and `student.has_left` to hide actions that only work for current students.
- `Student.clean` requires a house and dormitory only for current boarders.
- Web only: the mobile API has no transfer, withdrawal, or re-admission endpoints.
- `AdmissionApplication.entry_type`, `previous_school`, and `previous_class` record a transfer in. Tests: `core.test_student_status`.

## School Fees — `D23` (2026-12-24)
- The `finance` app is a tenant app. Pages are under `/fees/`; URL names start with `fees_` because `core.permissions._WORKSPACE_URL_ROUTE_MAP` matches on the name alone. `core.middleware.SCHOOL_NAMESPACES` applies the workspace check and read-only lock to `finance`, so add any new school app there.
- `finance/services.py` is the only place that writes money records. Balances are never stored: `account_for` (one student) and `balances` (many) both work them out, and a test checks that they agree.
- Lock order: student rows first, then the `NumberSequence` row. Closing cash and cash refunds also take the `receipt` lock.
- `finance` models refuse `delete()`. `core/views.py` blocks deleting a term or campus that has fee records. The mobile API's `_delete_blockers` does not list fee records yet, so that request fails with a server error; the records stay protected.
- Prices are not per campus. Fees are not in Django Admin or the mobile API.
- Tests: `finance.tests`. `FinanceTenantIsolationTests` needs `schoolsystem.settings.tenancy_test`. `core.api.tests.factories.create_student` turns a boarder without a house into a day student.

## PTA Portal and Payment Modes — `D45` (2027-01-01)
- The `pta` app is a tenant app under `/pta/`. URL names start with `pta_`; the `pta_school*` pages belong to the school, the rest to PTA officers.
- A PTA account is a user with `is_staff=False`, the `UNASSIGNED` role and a `PtaOfficer` row. `pta.middleware.PtaAccountMiddleware` sends it back to the portal from every other page, so a new public page that parents use must be added to `OPEN_ROUTES`. `pta.access.officer_required` refuses staff and superusers.
- `pta/services/` is the only place that writes PTA records. Each change calls `open_books()`, which locks the one `PtaSettings` row, so there is no other lock order to follow. Balances are never stored.
- Never put a student's name in `record_event()`: the secretary reads the history. `pta/services/reports.py` returns no names except in `year_records`, whose receipts the view removes for the secretary.
- Receipt photos are only served by `pta_spending_photo`.
- Tests: `pta.tests`. `PtaTenantIsolationTests` needs `schoolsystem.settings.tenancy_test`.

## What Each School Type Sees — `D24` (2026-12-24)
- `SchoolConfiguration.has_secondary_levels`, `has_subject_departments`, and `form_master_label` are the only level checks. `tenancy.entitlements.feature_enabled` applies them to `SECONDARY_ONLY_FEATURES` for the current school; with `schema_name` it answers for the subscription alone. For a page tied to no feature, use `school_level_required`.
- Read levels with `SchoolConfiguration.for_levels()`, not `get_solo()`: it fills in `enabled_levels` only and has its own cache key. `header_context` holds one copy per page with `hold_levels`, because the page tests cap the number of queries.
- Combined schools: `core.permissions.works_with_secondary_students(user)` decides for teachers, and `Student.uses_secondary_records` for a student.
- Templates must use `school_has_secondary`, `school_has_departments`, `staff_sees_secondary`, and `form_master_label` from the context processor. HTMX partial requests get a blank `SchoolConfiguration`, which looks like an SHS.
- A form that hides an SHS-only field must keep the saved value (see `DepartmentForm`), so old records survive.
- Roles come from `staff_role_choices()` and labels from `staff_role_label()`. An older housemaster or gate account in a basic school gets a "This role is not used here" page.
- `ClassGroup.uses_secondary_records` and `ClassGroup.form_master_label` answer for one class, `SchoolConfiguration` for the school. In `core/services/reports.py`, `_groups_by_class()` swaps house and dormitory columns for the class, and a basic school's welfare report is `_sick_bay_visits_report`. Combined schools keep the house columns.
- WhatsApp: only parents with an SHS or SHTS child get the exeat and housemaster options; menu numbers shift to match. `GroupSMSCampaign.Scope.ALL_STUDENTS` is offered only to schools with basic levels.
- Left as it is on purpose: house and exeat fields in mobile API responses, "Day" on ID cards, and seeded conduct categories and WhatsApp help topics that mention house staff or exeats, which schools can edit.
- Tests: `core.test_school_type_views` opens every page as each role and scans the words on it. Run it on a fresh database: `--keepdb` can lose the seeded categories.

## SHS Subject Choices — `D25` (2026-12-24)
- `StudentSubjectChoice` stores only differences from the class. No row means the student takes the subject with their own class, a blank `class_group` means not taken, and a set one means taken with that class.
- Never build a subject register from `class_group` alone. Use `students_taking` or `taking_q` in `core/services/subject_choices.py`. `class_work_q` finds a class's results and lesson records, including subjects its students take elsewhere. `register_changes` corrects per-class counts.
- `ranked_q` decides who has a position. A student who dropped a subject keeps the position they earned; one who only moved class still loses it, as before.
- Write choices only through `core/services/subject_choices.py`, which applies the rules and writes the audit event. Django Admin is read-only.
- Daily class attendance still lists the whole class. The timetable generator does not know about choices.
- Tests: `core.test_subject_choices`.

## Marks Approval — `D26` (2026-12-24)
- `Assessment.is_locked` now means approved. Never set it directly: use `submit_marks`, `approve_marks` and `return_marks` in `core/services/mark_approval.py`. `approval_state` is `open`, `submitted`, `approved` or `returned`.
- Anything that changes marks, exercises or weights must call `Assessment.require_open()` on the locked row first.
- Save marks only through `record_classwork_marks` and `record_exam_marks`, passing `actor`, or the change is missing from `MarkChange`. Values are a score, `Absent`, `Excused` or blank.
- A blank mark still counts as 0 in the running total, but it blocks submission.
- `TotalAssessment.is_excused` rows hold a total of 0. Leave them out of any average or ranking.
- `is_provisional` drives the "Provisional" label. `needs_approval` is off only for results from school years before this change, set by migration `0112`; reopening one turns it on.
- Tests: `core.test_mark_approval`.

## Guardian Contacts And Collection — `D27` (2026-12-24)
- `Student.guardian` and `secondary_guardian` are still the only people messages go to. `StudentContact` adds the relationship, collection permission, call order and phone check for one person and one child, and lists everyone else. A guardian without a row shows as "Not confirmed".
- A blocked person is never on those two fields. That alone keeps them out of SMS, WhatsApp and exeat links, so any new way to set a guardian must refuse them with `blocked_match` in `core/services/student_contacts.py`. `Student.clean()` refuses the same `Guardian` record as a last check, but not a new record with the same name or number.
- Roster import only creates new students, so nobody can be blocked for them yet. If it ever updates students, add the check.
- Write contacts only through `core/services/student_contacts.py`, which records history as `AuditEvent` rows whose `metadata.event` starts with `student_contact_`. Django Admin is read-only.
- Never show `blocked_reason` to anyone but administrators. Class teacher and gate lists must not show the other contacts' phone numbers.
- `GateVisitorLog.save()` refuses a blocked visitor unless `office_approved` is set, which also covers the mobile app.
- Tests: `core.test_student_contacts`.

## Platform Console Audit, Stage 1 — `D28` (2026-12-24)

- Stage 1 fixed console bugs only. Stage 2, onboarding by school level, is `D29`. Stage 3, the missing pages, is `D30`. Stage 4, the UI pass, has its own section below.
- `queue_onboarding_provision` in `tenancy/services/jobs.py` is the only way to queue a school's setup; the console and the platform API both use it. A failed job still marks its session `CANCELLED`, which the board shows as "Setup failed".
- `record_payment` returns the payment with `activation_error`: why an inactive school stayed inactive, or an empty string.
- `SELECTABLE_FEATURES` is what the console shows. `BOOLEAN_FEATURES` also accepts the old names, for the CLI and API.
- `collect_tenant_usage` returns `error` for a school whose database is not fully set up. Only `students` and `staff` limits are filled in then.
- `add_support_ticket_message` stores `author` only for messages written in the public schema. School user ids are not platform user ids.
- A new console page must be added to `_LANDING_PAGES` in `platform_console/views/auth.py`, or signing in will open the overview instead of it.
- Regression tests: `platform_console/tests/test_console_audit.py` (tenancy settings).

## School Setup By Level — `D29` (2026-12-24)

- Setup screens decide what to show from `SetupProfile` (`tenancy/services/onboarding.py`). `onboarding_profile(session)` reads the levels from the school once it exists, and from `step_data` before that. A setup with no levels counts as SHS.
- `set_school_levels` in `tenancy/services/school_setup.py` is how setup writes `enabled_levels`. It refuses to drop a level that has classes. The school's own settings page does not use it.
- `structure_sections(profile)` lists the record types step 8 accepts. Anything else that is posted is ignored.
- `create_basic_classes` only adds classes. Going from one class to more renames `P4` to `P4A`, so its students stay in it.
- `save_onboarding_calendar` saves one `ALL` term, or one term per level when a combined school sends `secondary_term`. It replaces the active terms.
- `missing_setup_fields` guards the console and the platform API. The job itself does not check, so a setup queued without levels becomes an SHS.
- Index numbers are optional below SHS (`D43`), so step 9 accepts a list without that column for basic and combined schools.
- `platform_console/tests/test_onboarding_levels.py` takes five kinds of school from step 1 to activation in one real schema (tenancy settings).

## Platform Console Pages — `D30` (2026-12-24)

- Decorators: `platform_billing_write_required` for routine billing, `platform_owner_required` for owner-only pages. The API uses `permission="billing"`. Refunds are checked again inside the payment views, because they share an address with payments.
- Templates use `platform_is_owner`, `platform_can_manage_billing` and `platform_can_manage_support` to hide buttons. The decorators do the real check.
- `edit_subscription` is what the console form saves with. It passes on only the values that changed, because naming the plan again resets its rates. In `update_subscription`, `None` means unchanged; use `clear_fields` to empty a value.
- `subscription_lifecycle` starts a grace period when a suspended school's end date passes. `change_subscription_state` prevents that by setting `grace_ends_at` when it suspends (`_grace_end_while_suspended`), and `edit_subscription` does the same when the end date changes. Suspend a school through it, not by writing `lifecycle_status`.
- `process_platform_jobs` handles `onboarding.provision` and `tenant.backup`. A backup counts as interrupted after two hours, a setup after 15 minutes. The Backups tab lists files on the web server only, so it stays empty when jobs run on another machine.
- `tenancy/services/operators.py` treats a superuser as an owner, but the console cannot change one.
- "Forgot password" emails leave on a separate thread, so the reply takes equally long for unknown accounts.
- The activity history names the enquiry and school, never contact details, and says an email address changed without showing it.
- `csv_download` in `platform_console/views/activity.py` is for every console download. It stops spreadsheet formulas.

## Platform Console UI, Stage 4 (2026-12-24)

- `platform_console/tests/test_console_ui.py` opens every page and presses every button as each role. A new page fails it if it shows a button that role cannot use, or lacks a heading or form labels.
- A refused page goes through `refuse_platform_request` in `decorators.py` and shows `denied.html`, which says who can do it. `opens_page` sends a visit to a form-only address back to the page that holds the form.
- A failed form is drawn again with what was typed, not redirected. A form inside a dialog reopens it (`failed_window` in `render_tenant`, `data-modal-auto-open`). Errors go beside the field through `partials/form_errors.html`, not in a toast.
- Every POST form has `data-lock-submit`, the double-click guard in `static/js/action_feedback.js`.
- Lists use `stack-table` with a `data-label` on each cell. Below 1100px each row becomes a card. The styles are in the console's `base.html`.
- `static/src/input.css` forces a faint grey on dark pages. The console's `base.html` has a stronger rule that lightens it; keep both in mind when changing grey text.
- Rate cards only show a school's plan. The plan is changed on the school's Plan tab. Plan prices below zero are refused.

## Staff Role Flows, Stage 1 (2026-12-24)

- `core/test_role_flows.py` checks that what each role's screens offer opens and works.
- `student_search_view` has one lookup per job. Conduct forms use `?mode=incident` (day students included, no exeat feature needed); the plain lookup is for exeats and finds boarders only.
- `_exeats_for_workspace` in `core/views.py` decides which exeats the list and detail pages show. In the teaching and class workspaces that is the person's own requests plus passes needing their teacher sign-off (`teacher_sign_off_q`), in any house.
- `exeat_requester_roles` lets an HOD or Academic Head who teaches request exeats as a teacher does. Do not widen `get_house_scope` for this: records and boarding pages use it too.
- Header alerts are cached per user, then given `switch_workspace` per request when their page belongs to another of the person's workspaces. A new alert category needs its workspaces in `_alert_workspace_keys`.
- An Academic Head who teaches can have `can_create_exeat` and `can_view_exeats` while in the Academic Head workspace, where exeat pages do not open. Check the role or workspace before linking to them.

## Withdrawing Exeats and Guidance Cases — `D31` (2026-12-24)

- `withdraw_exeat` in `core/services/exeat_workflow.py` is for the requester; `cancel_exeat` is for approvers. The web page uses its own `exeat_withdraw` address. The mobile API has no withdraw yet.
- `core/services/guidance.py` holds every guidance rule: who may refer whom (`referable_students`), who may read (`is_counsellor`, `cases_for_counsellor`), and what a referrer is shown (`describe_referrals`).
- `role_required` lets superusers through, so each case view also calls `_require_counsellor`. Do not register the guidance models in Django admin, and never put a reason or note in a notification, the audit log or an export.
- A student has at most one unfinished case (`one_active_guidance_case`). A later referral joins it and stays "Waiting for the Counsellor" to the person who sent it until the Counsellor marks it read.

## Sick Bay Access — `D39` (2026-12-26)

- `core/permissions.py:is_medical_lead` is the only rule for opening the sick bay. `role_required` and `api_endpoint` let superusers through, so the web views also call `_require_medical_lead` and the API views use `_medical_lead_only`.
- Never link to `core:sick_bay_visits` from a page for other roles, and never show visit notes outside the register.

## Roll Call, Registers and Conduct Records (2026-12-26)

- **Closed roll call:** `resolve_absence_follow_up` still accepts `Confirmed` on a completed or
  expired session, because that changes no mark. Every other answer needs a roll-call correction,
  so the closed page offers only "Confirm absence" and "Request correction".
- **On Exeat:** `update_entry_status` and absence reviews refuse On Exeat unless the student is out,
  or holds an approved, unused pass that covers the present time. A correction request does not
  check for a pass, because a second person reviews its evidence.
- **Class and lesson registers:** today's register locks a student only while they are out through
  the gate or in the sick bay. A pass not yet used locks nobody. Past days still look at the whole
  day.
- **Who recorded it:** the web conduct form, the conduct API and confirmed absences save
  `logged_by_user`, so staff without a `HouseMaster` record are named.
- Focused tests: `core.test_form_faults`.

## Dormitories on Exeat Pages — `D40` (2026-12-26)

- `core/views.py:_can_see_dormitory` decides, by account and not by workspace. It is passed as `show_dormitory` to the exeat search, request form and detail page. `student_search_results.html` is shared with the gate, sick bay and incident forms, so any view that renders it must pass `show_dormitory`, or the dormitory disappears.
- `exeat_summary` and `exeat_detail` in `core/api/serializers.py` send only `house_id`. Do not add the dormitory: teachers read the same data.
- Tests: `core.test_exeat_dormitory_visibility`, `core.api.tests.test_exeats`.

## Teacher Search and the Medical Lead Warning — `D35` (2026-12-25)

- `lookup_teacher_students` rows have no `dormitory` key. Do not add it back: Student Lookup, quick search and the incident form all use these rows.
- `core/permissions.py:sick_bay_cover_gap` decides whether the administrator's dashboard warns about a missing Medical Lead, for the school or for one student's campus.
- Tests: `core.test_teacher_workspace`, `core.test_sick_bay_roll_call.MedicalLeadWarningTests`.

## Public Concerns, Parent Contacts, Activity History and Grading Scales — `D34` (2026-12-25)

- Each page has its own module in `core/` (`movement_concern_views.py`, `parent_contact_views.py`, `activity_history_views.py`, `grading_scale_views.py`) and a test file named after it.
- `PARENT_CONTACT_ROLES` decides who uses the parent contact log. `student_record_view` shows it through `parent_contact_context`; a form with mistakes is shown again on the same record page.
- `ParentConversation.automatic_q` finds the threads that `core/services/sms.py` starts, by how their notes begin. Keep `AUTOMATIC_NOTES` the same as that text.
- The activity history must never show `before`, `after` or `metadata`: they can hold private reasons.
- Saving a grading scale replaces all its `GradeBand` rows, so two grades can swap scores. Every school starts with the standard SHS scale already saved (by a migration).

## Platform Feature Catalog
- The six consolidated feature keys are defined by `tenancy.entitlements.CANONICAL_FEATURE_GROUPS`; `tenancy.services.feature_catalog` supplies their catalog metadata and an owner-triggered, idempotent creator for missing `FeatureGroupDefinition` rows.
- The Platform Console exposes this catalog at `/features/`; syncing creates only missing canonical definitions and records `feature_catalog_sync` in `PlatformAuditLog`. It does not change tenant entitlements or billing.

## Whole-School Wording (2026-12-25)
- Public copy, legal pages and in-app labels describe SUKORA as a complete school management system, KG to SHS and SHTS (`SUKORA_MASTER_SPEC.md` §13.4). Houses, exeats, roll call and gate are labelled as SHS and SHTS only (`D24`).
- `website/content.py` `FEATURES` and `NOT_INCLUDED` must change with the system. When a capability is added or removed, or a role gains or loses access to records, update them and `PRIVACY_SECTIONS` in `website/legal.py` in the same change.
- The demo form's `boarding_population` column now holds the estimated number of all students. Enquiries sent before 2026-12-25 hold boarders only.
- `website.tests.test_content_rendering.WholeSchoolWordingTests` stops the old product name and the false "no grading" limit from returning.

## SUKORA Product Branding & Guardian Gate Logo (2026-12-07)
- **Product vs. Company Separation (`schoolsystem/settings/base.py`, `static/img/sukora/`, `static/favicons/`):** `EDEN_SYS_PRODUCT_NAME` defaults to `"SUKORA"`, while parent company identity (`EDEN_SYS_COMPANY = "Eden Creative Systems"`, `EDEN_SYS_SHORT_NAME = "Edensys"`, `EDEN_SYS_DOMAIN = "ecreativesys.com"`, `EDEN_SYS_ATTRIBUTION = "Developed by Eden Creative Systems (Edensys)"`, `static/img/eden-creative-systems-mark.png`, `static/img/eden/*`, `website/templates/website/partials/_footer.html`, and `platform_console/`) remains intact.
- **SUKORA Assets & UI Integration (`website/`, `templates/`, `core/views.py`, `core/api/views/telemetry.py`):** Sample 09 (Guardian Gate & Check) lives in `static/img/sukora/sukora-mark.svg`, `sukora-mark.png`, `sukora-lockup-light.svg`, `sukora-lockup-dark.svg`, and the regenerated application favicons in `static/favicons/*`. Public header (`_header.html`), public page titles/metadata/legal copy, app `<title>` tags (`| SUKORA`), sidebar/login fallback emblems (when `school_configuration.logo` is unset), and `pwa_manifest_view` use **SUKORA**, while `templates/registration/login.html` retains `"Powered by Eden Creative Systems"` with `eden-creative-systems-mark.png`.

## Admissions-to-Student Lifecycle (2026-12-14)
- `core.models.AdmissionApplication` is a tenant-schema pre-enrolment record. `AdmissionDocumentRequirement` stores each school's active checklist; new applications receive a snapshot in `AdmissionApplicationDocument`, which tracks receipt and verification without storing files. Requirement edits therefore affect future applications only.
- Staff-only `/admissions/` list/detail flows show application, required-document, decision and registration progress. `admission_application_decide_view` requires all required documents to be verified before acceptance. The accepted-applicant registration route reuses `StudentRegistrationForm`, prefills applicant/guardian data, and atomically links the newly created `Student` and marks the application `REGISTERED`; ordinary Student Registry creation/edit behavior remains unchanged.
- Checklist, decision and final registration changes use the existing append-only `AuditEvent` path. Public submissions and document-file uploads are not part of this staff-managed workflow.
- Shared `.student-form-control` styles live in `templates/base.html`, so admissions forms and the Student Registration wizard use the same controls without duplicate inline CSS.
- The new-application page is a three-step applicant/entry/guardian wizard. `static/js/form_drafts.js` saves and restores explicitly saved drafts in browser-local storage, excludes CSRF tokens, and supports a three-choice exit prompt when opted into by the form. Drafts are not server-side or shared across devices.
- Admission document requirement sort order starts at 1 and rejects zero in model/form validation. Migration `0100_admission_document_sort_order_minimum` normalizes existing zero values before applying the new validator.
- **Verification (2026-12-14):** `core.test_admissions.AdmissionApplicationWorkflowTests` passed (9 tests) on an isolated PostgreSQL test DB; `AdmissionApplicationTenantIsolationTests` passed (1 test) with isolated tenancy settings. `manage.py check`, `makemigrations --check --dry-run core`, `npm run test:js` (60 tests), and Tailwind compilation to a temporary output passed.

## Phase 0 Traceability Audit & Milestone 1 Baseline Repair (2026-12-14)
- `docs/PHASE0_TRACEABILITY_AUDIT.md` maps the master specification to code evidence and gaps: 344 requirement rows across SCH, ADM, SIS, GUA, HR, ACA, TIM, ATT, ASM, FIN, PAY, COM, BRD, EXE, ROL, DIS, WEL, OPT, DOC, RPT, WEB, PLAT, TEN, API, OFF, SEC, OPS and COML.
- **Baseline verified green (P0.1 / P0.2, 2026-12-14):**
  - Isolated single-school (`core website schoolsystem tenancy.test_create_school_user tenancy.test_roster_import_command tenancy.test_school_setup_commands tenancy.test_tenant_wizard` inheriting `schoolsystem.settings.test`): **1,622 tests in 609.845s, 0 failures, 0 errors, 5 skipped** (`4` in `core.test_tenant_support.TenantSupportTests` and `1` in `core.test_admissions.AdmissionApplicationTenantIsolationTests` requiring `tenancy_test`).
  - Isolated multi-tenant (`tenancy platform_console core.test_tenant_support` inheriting `schoolsystem.settings.tenancy_test`): **273 tests in 935.688s, 0 failures, 0 errors, 27 skipped** (single-school CLI/schema tests covered by the single-school suite).
  - System checks (`manage.py check --settings=schoolsystem.settings.test` and `tenancy_test`: 0 issues), `makemigrations --check --dry-run` (No changes detected), `npm run test:js` (**61/61** pass), and `npm run build` / `npm run build:site` pass (`static/css/site.css` diff empty).
  - Historical red baseline before P0.1/P0.2 fixes: 1,736 core tests (33 failures, 49 errors, 54 skipped, 6,748s) and 185 tenancy tests (4 failures, 48 errors, 27 skipped, 2,792s).
- **Real `Student.save` bug resolved:** `core/models.py` `UnboundLocalError` when saving `Enrolled` students with a preset token expiry was resolved and covered by `core.test_public_token_expiry.test_creating_or_updating_student_to_enrolled_with_preset_token_expiry_succeeds`.
- **Durable Test & Auth Invariants:**
  - `schoolsystem/settings/test.py` and `schoolsystem/settings/tenancy_test.py` use `MD5PasswordHasher`, per-profile `LocMemCache` (`sukora-core-test-cache` / `sukora-tenancy-test-cache`), and `SESSION_ENGINE = "django.contrib.sessions.backends.db"` for fast execution and process isolation from dev Redis/sessions. To isolate scratch runs without touching `test_schoolsystem_core` or `test_schoolsystem_tenancy`, inherit from `test`/`tenancy_test` via `$env:PYTHONPATH` + `$env:DJANGO_SETTINGS_MODULE` with a unique `DATABASES["default"]["TEST"]["NAME"]`.
  - `PrefetchStaffAuthBackend.get_user` (`core/auth_backends.py`) short-circuits `public`-schema requests in `TENANCY_ENABLED` mode to `super().get_user()` without adding `transaction.atomic()`, preserving `assertNumQueries(1)` budgets in `TransactionTestCase` suites.
  - `tenancy/testing.py` (`create_public_tenant`) pre-creates empty PostgreSQL schemas for public-schema tests (avoiding replaying 100+ `core` migrations per fixture setup) and skips `DROP SCHEMA` cleanup when `connection.needs_rollback or connection.in_atomic_block`; `TransactionTestCase` classes overriding schemas (`_DisposableTenantSchemaTestCase`) must `activate_public()` and delete `Tenant` rows before `super().tearDown()`.
  - `.github/workflows/tenant-postgres-integration.yml` splits CI into `tenant-provisioning` (`TENANCY_ENABLED=true`), `core-regression` (`TENANCY_ENABLED=false` + production deploy check), and `frontend`.
- **Option A Commercial Alignment (`D10` / `P0.3` complete 2026-12-15):** Option A transition implemented via `DECISIONS.md` (`D10`), `tenancy/feature_defaults.py`, migration `0019_option_a_commercial_catalog`, commercial services, platform console UI, and `website/pricing.py`; `PRICING_PUBLIC_ENABLED` stays `False` until final field cost/pricing sign-off (`COML-07`).

## Boarding-Pilot Stabilization — Stage 2 (2026-12-15)
- Roll-call corrections support requester/boarding-leadership cancellation while pending or awaiting second approval; Web and idempotent REST paths retain append-only audit history. Focused API/Web permission coverage includes roll-call, boarding, exeat, gate, corrections, and sick bay.
- Sick-bay API access is limited to the Medical Lead (`D39`); diagnosis and medication API fields remain rejected pending school policy. Web/API check-in/out and reconciliation share audit behavior.
- Inbound SMS STOP/UNSUBSCRIBE and START/UNSTOP are handled by an authenticated webhook with idempotent opt-out state/audit transitions. `SMS_WEBHOOK_SECRET` is environment-backed; the webhook is exempted from read-only middleware so opt-out requests can be processed.
- `core/migrations/0101_alter_auditevent_action.py` adds named audit action choices only; it does not add or alter physical database columns.
- **Verification (2026-12-15):** 88 focused Django tests passed; `manage.py check` passed under `schoolsystem.settings.test` and `schoolsystem.settings.tenancy_test`; migration consistency reported no changes; `npm run test:js` passed (61 tests). App/site CSS builds matched tracked assets.
- A disposable PostgreSQL 18.3 backup/restore including a student photo and student-ID export succeeded; source/target row counts and restored file hashes matched. Measured restore command wall time was 12.08 s. A controlled post-backup marker written 23 min 33.698 s after backup creation was absent from the restored target; see `RESTORE_RUNBOOK.md` section 9.2. These are local drill measurements, not production RTO/RPO guarantees.

## Configurable School Profile, Levels & Campuses — Stage 3 (2026-12-19)
- `SchoolConfiguration` stores enabled levels, residency mode, ownership, school identifiers, language, timezone, currency, and locale; defaults remain `["SHS"]` and `mixed`. `ClassGroup` stores explicit level/grade/stream/campus while legacy SHS name parsing remains a fallback.
- Migration `core/migrations/0102_school_profile_levels_and_campuses.py` adds tenant-local campuses and optional assignments for classes, houses, students, admissions, and staff; its backfill batches legacy SHS class-group grade/stream values.
- Programmes remain required for SHS/SHTS and optional for KG/Primary/JHS. Student completion-year logic recognizes each school's terminal grade. Basic-level report-card templates remain out of scope.
- **Campus-Scoped Access Control (`O-008` / `D11`, 2026-12-21):** `core/permissions.py` exposes `get_campus_scope`, `campus_filter_q`, `filter_queryset_by_campus`, and `can_access_campus` (integrated into `filter_queryset_by_house`, `filter_queryset_by_roll_call_dormitory`, `filter_exeats_for_user`, and `can_approve_exeat_check`). `ADMIN`/superusers and staff with `profile.campus_id = None` keep all-campus access; assigned non-admin staff are strictly scoped across Web views, REST API endpoints, search, admissions, gate/visitors (unlinked visitors scoped to `logged_by`), sick bay, roll call, housing, and reports (`campus_id` passed into `core/services/reports.py` and mobile report cache key). Deactivating a campus never widens access.
- **Campus scoping rules for new code (2026-12-23):** Use `filter_queryset_by_student_campus(user, qs, "<path to student>")` for anything reached through a student; it falls back to the house's campus when the student has none. Web code reads the approval queue through `core/views.py:_approvable_pending_exeats`, because `get_approvable_pending_for_user` itself is not campus-scoped. Lock joined rows with `select_for_update(of=("self",))`; PostgreSQL rejects a plain lock across the nullable campus joins. Forms with a `campus` field use `CampusFieldMixin`, which keeps a deactivated or unsent campus instead of clearing it.
- **Campus access to classes (2026-12-23):** `core/permissions.py:can_access_class_group` is the campus check for class pages and academics endpoints; it allows classes the user directly teaches or manages, and callers still apply their own role checks. `core/services/teacher_lookup.py:teacher_students` is campus-scoped.
- **Campus-scoped messaging and dashboards (2026-12-23):** `GroupSMSCampaign.campus` (migration `0104`; empty means every campus) is resolved from the sender in `core/services/group_sms.py:_resolve_campaign_campus` and reused at approval and for WhatsApp copies. Only `send_emergency_sms_campaign(every_campus=True)` lets campus staff go wider. List campaigns through `visible_group_sms_campaigns(user)` and conversations through `core/permissions.py:filter_whatsapp_conversations_by_campus`. The unread badge caches one dict of counts per campus under a single key. `get_academic_head_overview` and `get_department_teacher_attendance_summary` take `campus=`; pick teachers through `filter_teachers_by_campus`. Tests: `core.test_campus_access_control`.
- **Campus-scoped teacher reports and timetables (2026-12-23):** `core/services/teacher_conduct.py` limits the list, reviews and alerts by the student's campus. `core/timetable_views.py` reads classes through `_campus_classes`/`_get_viewable_class` and staff through `_campus_teachers`/`_get_viewable_teacher`. `validate_timetable_capacity`, `notify_assigned_teachers_for_year` and `generate_programme_class_groups` take `campus=`; `ClassGroupForm` and `ParallelSubjectGroupForm` take `user=`. The solver's repair log covers every campus, so campus staff see only that repairs were made. Generation, bell schedule, departments, subjects and allocations stay school-wide (`D11`).
- **School level rules (`D18`, 2026-12-23):** read a class's year through `core/services/school_levels.py` (`class_cohort`, `next_cohort`, `cohort_q`, `secondary_year_q`), never from the class name. Before moving or completing students, also check `level_is_certain`; it reads school settings, so keep it out of per-student loops. The nightly job no longer sets `AcademicYear.students_phased_out_at`; only the rollover does. Tests: `core.test_school_level_workflows`.
- **Class years (`D19`, 2026-12-23):** `core/models.py:ClassYear` holds the values stored in `GroupSMSCampaign.form` and `SubjectAllocation.form` (migration `0106`, no data change). SHS is `1`/`2`/`3`; every other level uses its cohort code (`P4`, `SHTS1`). Read input with `ClassYear.parse` and match classes with `cohort_q(Cohort(*year.cohort))`. `core/services/timetable.py:weekly_period_years` decides which weekly-period rows apply to a class, including the SHTS fallback to SHS.
- **Grades by level (`D20`, 2026-12-23):** `core/services/teaching_learning.py:grading_bands` gives a class its grades: fixed `JHS_BANDS`; `GradingScale`/`GradeBand` rows for KG, Primary, and SHS (shared with SHTS), edited in Django Admin and started by migration `0107`; no rows for KG or Primary means scores only and a blank `TotalAssessment.grade`. `recalculate_total_assessments` leaves locked gradebooks alone. Report cards read `show_grades` and `show_position` from `get_student_terminal_report_card`.
- **Several active calendars (`D21`, 2026-12-23):** never use `AcademicTerm.objects.filter(is_current=True).first()`. In `core/services/calendar_guard.py`, use `get_active_academic_term(student)` for one student's record, `active_academic_terms()` for school-wide totals, `term_for_student(student, terms)` inside loops, and `describe_terms(terms)` for labels. Activating a new year leaves old terms marked current, so filter by the current year. `RollCallSession` still stores one term.
- **Views without a route (2026-12-23):** the timetable management API (`core/api/views/timetable.py`) and `whatsapp_configuration` are not in `core/api/urls.py`. Check that the timetable responses serialize before adding routes.
- **Academics API (2026-12-23):** timetable and class/lesson attendance in `core/api/views/academics.py` use the same services, term, and date checks as `core/teacher_views.py`. Only the class's form master saves a class register and only the assigned teacher saves a lesson register. The attendance services mark omitted students Present, so the API refuses incomplete registers (`_register_entries`). Tests: `core.api.tests.test_academics`.
- **Exeat hours and gate grace (`D12`):** Migration `core/migrations/0103_school_configuration_exeat_hours_and_gate_grace.py` adds per-school `exeat_allowed_start_hour`, `exeat_allowed_end_hour`, and `gate_departure_grace_minutes` to `SchoolConfiguration`, seeded from the environment.
- **Whole exeat journey (2026-12-23):** `core/test_exeat_journey.py` follows one medical pass through the web pages, on time and overdue: request, texted guardian link, sign-off, approval, gate, roll call, public QR page, alert job, return. It moves time by patching `django.utils.timezone.now` and pins the 05:00-18:00 window; model fields declared `default=timezone.now` still use real time. Run it after changing any of those steps.
- **Public QR check for overdue students (`D17`, 2026-12-23):** `core/services/public_student_pass.py:public_student_pass_state` returns a `PublicPassState` shared by the web page and API. Use its `movement_authorized`; an open pass (`exeat` set) may already be expired. Tests: `core.test_student_active_exeat`, `core.api.tests.test_public_students`.
- **Override replaces an unused pass (`D16`, 2026-12-23):** `approve_with_override` calls `core/services/exeat_workflow.py:_replace_unused_pass`, not `cancel_exeat`, because `cancel_exeat` refuses closed terms and tells guardians the student remains on campus.
- **Closed terms, overdue reviews, alert fallback (`D15`, 2026-12-23):** `approve_exeat` checks the request's term; `reject_exeat` deliberately does not, so old requests can be cleared. `core/services/exeat_workflow.py:notify_overdue_reviews` runs inside the 15-minute `enqueue_overdue_exeat_reminders` job, not a job of its own, and only where `movement_safety` is enabled. `core/services/late_returns.py:_fallback_users` picks the recipients when no housemaster has an active login.
- **Required sign-offs (`D14`, 2026-12-23):** `core/services/exeat_workflow.py:missing_sign_offs` is the one check used by `approve_exeat`, web and API bulk approval, and the approvals hub. Pass `actor` so a medical lead's own approval is not reported as missing a medical sign-off. `core/permissions.py:can_sign_off_exeat` decides who may give each one. Tests that approve a `medical` category pass as a housemaster or senior leader must call `decide_exeat_confirmation` first.
- **No backdated passes (`D13`, 2026-12-23):** `core/services/exeat_times.py:validate_exeat_not_in_past` runs only where a schedule is entered (`ExeatRequestForm`, `ExeatRescheduleForm`, `reschedule_exeat`, API create). It is not in `Exeat.clean`, so old passes can still be saved, and tests can create past passes with `Exeat.objects.create`. `approve_exeat` and `approve_with_override` refuse a request whose return time has passed, so approval tests need future dates.
- **Expired passes at the gate (2026-12-23):** `core/services/gate_movements.py:record_gate_departure` refuses a departure from `expected_return` onward (`PASS_EXPIRED_MESSAGE`), including emergency overrides. The check runs after the already-departed check, and returns are never blocked. Unused expired passes are not closed automatically; the overdue job asks the housemaster to resolve them.
- `SchoolConfiguration.has_basic_levels` opens registration to classes without a programme. SHS-only schools keep the programme-first order. Regression tests: `core.test_campus_access_control`, `core.test_school_levels_and_campuses`.
- School term lookup order is exact cohort, school level, `ALL`, then any active term in both operational and teacher flows.

## Commercial, Entitlements, Messaging & Tax Remediation (2026-12-07)
- **Catalog & Pricing Invariants (`tenancy/feature_defaults.py`, `tenancy/entitlements.py`, `tenancy/services/`):** Core hosting/DB/SSL (`billed_hosting_monthly = 0.00`) and dormitories (`max_dormitories = None`) are included across all plans. Active/expired/future `TenantFeatureEntitlement` windows override `TenantSubscription.features` inside `entitlement_value()`/`feature_enabled()`. `grace` retains full read/write mode; `read_only`, `suspended`, `cancelled`, and `expired` enforce soft read-only mode across `core/middleware.py` (`ActiveWorkspaceMiddleware`) and `core/api/base.py` (`api_endpoint`).
- **Invoicing, Payments, Tax & Lifecycle (`tenancy/models.py`, `tenancy/services/{invoicing,payments,tax,sms_billing,whatsapp_billing,onboarding,tenant_portal}.py`):** `TAXABLE` defaults to `False` (`schoolsystem/settings/production.py`, `.env.example`, `render.yaml`) and fails closed. Issued/paid/overdue invoice snapshots and line items are immutable; `amount_paid` sums `VERIFIED` and `REFUNDED` payments only. Full invoice settlement auto-credits `sms_topup` wallet lines; `SMSWallet.top_up(amount=...)` recalculates `balance_segments` from integer balance division; `WhatsAppUsageCharge` stores `pending_pricing=True` until category rates/FX exist and reconciles via `reconcile_pending_whatsapp_charges()`.
- **Basic vs Insights Reports & Core Bypasses (`core/permissions.py`, `core/views.py`, `core/api/`, `core/teacher_views.py`):** Basic operational reports + `config_audit` remain enabled on Starter/Standard; `INSIGHTS_ONLY_REPORT_TYPES`, scheduled reports, and daily digest require `insights_reporting`. `Student.INACTIVE_STATUSES` (`COMPLETED`, `GRADUATED`, `TRANSFERRED`, `WITHDRAWN`, `ARCHIVED`) are excluded from active capacity and room/dorm occupancy.
- **SMS/WhatsApp Delivery & UI/CLI (`core/tasks.py`, `core/services/group_sms.py`, `core/services/whatsapp.py`, `platform_console/`, `tenancy/management/commands/tenant_*.py`, `website/pricing.py`):** Outbox expiry refunds reserved SMS wallet segments idempotently (`sms-refund:<delivery_pk>`); `group_sms.py` checks `check_wallet_can_afford()` upfront; `whatsapp_webhook_view` resolves/activates tenant schema in both sync and async paths; `reconcile-subscription-lifecycle` is registered on `run_periodic_job`.

## Billing Rate Cards (2026-12-03)
- `platform_console/templates/platform_console/billing/rate_cards.html` edits package capacities/prices and derives the SMS selling price in the browser; `platform_console/forms/billing.py` recalculates SMS price server-side, while `platform_console/views/billing.py` saves/audits catalog edits and shows plan changes already recorded by `update_subscription()`.
- Package catalog changes affect future invoices for schools on that tier; issued invoices remain unchanged. Focused coverage lives in `platform_console/tests/test_billing.py`.

## Live Exeat QA Follow-up — Category Labels and Student Search (2026-12-01)
- Exeat register, approval cards, and detail pages display the configured category name, falling back to the legacy exeat type only when no category is assigned. Register and approval querysets eager-load categories.
- Student autocomplete matches each token in a multi-word name query against the full name, while retaining admission/index-number matching and existing house/boarding scope filters.
- **Verification:** Two focused `ExeatCreateViewTests` passed with isolated `shs_scratch7_settings`; `manage.py check` passed; `npm run build` completed (Browserslist data update notice only); `npm run test:js` passed (50 tests); `git diff --check` passed.

## Roll-call Staff Assignment under People (2026-12-01)
- Create and edit staff accounts through Configuration → People; its general staff form already owns role and roll-call dormitory settings. The separate `/configuration/people/roll-call-access/` page only assigns dormitories to existing Housemaster/House Tutor accounts and cannot create accounts or change credentials/roles.
- Housemasters can assign accounts and dormitories only within their assigned house. Admin, Domestic Head, and Senior Housemaster can assign school-wide. Links are in the People panel/sidebar, not the Roll Call Sessions page or Senior Housemaster dashboard.
- **Verification:** `core.test_roll_call_dormitory_scope` and `core.test_domestic_and_senior_housemaster_separation` passed (9 tests) with isolated `shs_scratch7_settings`; `manage.py check` passed; `npm run build` completed (Browserslist data update notice only); `npm run test:js` passed (50 tests); `git diff --check` passed.

## Global Search Multi-Word Student Names (2026-12-01)
- Global search matches all whitespace-separated query tokens against student full names, in any order, in direct student results and linked Exeat/conduct results. Admission/index queries and other result-field matching remain unchanged.
- **Verification:** Five focused `GlobalSearchTests` passed with isolated `shs_scratch7_settings`; `manage.py check` and `git diff --check` passed. The full `GlobalSearchTests` class has one unrelated failure: its admin quick-action test expects “Django Administration” while the rendered label is “Platform Administration”.

## Admin Browser QA Follow-up — Housing Placement and Registry Filters (2026-11-30)
- Dashboard capacity occupancy counts active boarders assigned to a matching dormitory; completed bed placement separately requires matching dormitory, room, and bed assignments. House cards expose both dorm-assigned boarders and room/bed placement gaps.
- The dashboard's Town/day, Weekend and medical leave figures count only students who are out now, by the same rule as "Currently out" (`confirmed_out_exeat_filter`). They are not totals of past requests.
- `core/config/hub.html` holds every dialog at once, so each form built in the configuration view needs its own `auto_id` (`config-<dialog>-%s`). Test: `core.test_sms.SMSConfigurationViewTests`.
- Student Registry filter labels include house, dormitory, and dormitory gender; room labels trim trailing commas for display. Exeat destinations remain free text; no validation rule is defined.
- **Verification:** `core.test_house_roster_placement core.test_student_registry` passed (77 tests) using the isolated `shs_scratch7_settings`; `manage.py check` passed during the run; `npm run test:js` passed (50 tests); Tailwind compiled successfully to a temporary output file.

## Backend Audit Remediation — Batch 2: Medium & Low Fixes (2026-11-28)
- **Dynamic Weekly Subject Load Cap (`core/models.py`, `core/migrations/0088_*`, `core/forms.py`, `core/services/timetable.py`, `core/timetable_views.py`, `templates/core/timetable/settings.html`):**
  - Added `TimeTable.max_weekly_slots_per_subject` (`1–12`, default `5`), replacing hardcoded `4`-slot caps across `SubjectForm`, `SubjectAllocationForm`, `validate_timetable_capacity`, `assign_teacher_to_subject_class`, `resolve_block_durations` (supporting `5 -> [2, 2, 1]*` / `[2, 1, 1, 1]*` plus `2+2+1` and `2+1+1+1` strategies), and `GeneticTimetableGeneratorV2`.
  - Hardened `GeneticTimetableGeneratorV2` to fail on `0` teacher allocations, validate `joint_group` tags by tag string first (`>= 2` classes, matching subject/teacher/load/strategy), and reject subjects placed in both a `joint_group` and a `ParallelSubjectGroup` / `alternative_group`.
  - Updated `timetable_settings_view` & `settings.html` to preserve `subtitle`, honor `breaks_submitted=1` when clearing all breaks, expose bookend labels & lead-window days, and revert `PUBLISHED` -> `DRAFT` via `revalidate_scheduled_double_blocks()` when a bell rebuild invalidates scheduled double-period blocks.
- **Workspace Route Maps, Boarding Leadership `/houses/` Access & Gate/Search Boundaries (`core/permissions.py`, `core/context_processors.py`, `core/views.py`, `core/api/views/exeats.py`, `templates/base.html`, `templates/components/search_results.html`):**
  - Expanded `_WORKSPACE_URL_ROUTE_MAP` for `form_master`, `hod`, `admin`, `exeat_record_guardian_decision`, and `exeat_confirmation`; exposed Admin sidebar links for Academic Oversight & Timetable Studio and Domestic Head top-bar "New Exeat" button.
  - Opened `house_list_view` (`/houses/`) and `can_view_house_overview` to `SCHOOL_WIDE_BOARDING_ROLES` (`ADMIN`, `DOMESTIC_HEAD`, `SENIOR_HOUSEMASTER`); restricted `_is_gate_visitor_authorized` strictly to `GATE_ROLES`; admitted `FORM_MASTER` to `student_search_view`, `student_photo_view` (`+ HOD`), and `/api/v1/exeats/` (own-created scope); and gated `global_search_view` conduct/exeat actions by domain and active workspace.
- **Operational Calendar Locks, Horizontal Scoping & Query Optimizations (`core/teacher_views.py`, `core/services/teaching_learning.py`, `core/timetable_views.py`, `templates/core/timetable/*`, `templates/core/teachers/*`):**
  - Added `@tenant_feature_required("academic_features")` to `incident_list`, `incident_create`, and `incident_detail`.
  - Enforced `_validate_operational_window()` (active `AcademicYear`, active `AcademicTerm`, and `attendance_date <= localdate()`) on attendance and SBA POST mutations; wired optional `check_in_time` and savepoint `IntegrityError` handling in `record_teacher_attendance`.
  - Enforced department ownership in `toggle_assessment_reminder`, teacher assignment verification on self-reminders, `selected_year` + `LESSON` scoping on `lesson_attendance_view` `period_id`, and `selected_year` scoping on curriculum `record_uid` edits; rendered `programmes` M2M in Department & Subject modals; fixed `school_configuration.name` on print sheets; preloaded `TimeSlot`s/`Schedule`s in `print_all_timetables_view`, annotated department counts in `get_academic_head_overview`, and used `s.records.all|length` in `mark_attendance.html`.

## Backend Audit Remediation — Batch 1: Critical & High Fixes (2026-11-28)
- **Domestic Head Service & API Parity (`core/services/exeat_workflow.py`, `core/services/roll_call_corrections.py`, `core/services/disputes.py`, `core/services/guardian_decisions.py`, `core/views.py`, `core/api/views/`):**
  - `approve_with_override`, `decide_exeat_review`, `review_roll_call_correction`, `decide_dispute`, `decide_exeat_confirmation`, `record_guardian_phone_decision`, and `_notify_staff_of_guardian_decision` now honor `DOMESTIC_HEAD` (and dual-hat `profile.is_teaching_staff` on `"teacher"` confirmations).
  - `/api/v1/reference/` returns school-wide reference collections and student counts for `DOMESTIC_HEAD` (and academic counts for `ACADEMIC_HEAD`); `/api/v1/late-returns/*` enforces `LATE_RETURN_ROLES` (excluding `HOUSE_TUTOR` and `ACADEMIC_HEAD`); `/api/v1/students/<id>/allocation/` and `allocation-options/` enforce `ROOM_ALLOCATION_ROLES` and auto-assign/validate `bed_number` on room changes; `/api/v1/configuration/entities/classgroup/` supports non-`Meta.fields` (`form_level`, `division`) on `POST` and `PATCH`.
- **`academic_features` API Gate & Staff Lifecycle Sync (`core/permissions.py`, `core/api/auth.py`, `core/forms.py`, `core/services/staff_account.py`, `core/api/views/configuration.py`):**
  - `has_entitled_role()` and `get_academic_school_wide_roles()` enforce `feature_enabled("academic_features")` across `/api/v1/` (`user_has_any_role`, `capabilities`, `students`, `conduct`, `search`, `dashboard`) and `StudentRegistrationForm.class_group`.
  - `sync_staff_account_lifecycle()` synchronizes `HouseMaster` (including `SENIOR_HOUSEMASTER` with `house=None` without role reversion), `Department.head`, and `FormMasterAssignment`/`ClassGroup.form_master` across Web Configuration Hub, Roll-Call Staff (`roll_call_only` preserves `is_teacher` & `department`), and `/api/v1/configuration/staff/`.
- **Academic Year Form Master Isolation, Gradebook Lifecycle & Timetable Constraints (`core/models.py`, `core/migrations/0087_*`, `tenancy/migrations/0007_*`, `core/services/teaching_learning.py`, `core/services/timetable.py`, `core/teacher_views.py`, `core/timetable_views.py`):**
  - `FormMasterAssignment.save()` syncs live `ClassGroup.form_master` only for the active `AcademicYear`; `sync_current_year_form_masters()` updates pointers on active-year switches and rollovers.
  - Fixed falsy `Decimal("0.00")` weight fallback in `recalculate_total_assessments` and `Assessment.clean`, added `unique_assessment_null_term_class_subject` and `ClassWork`/`Examination` `full_clean()`, wired blank-mark clearing, `ClassWork`/`Examination` CRUD, and restricted `Assessment.is_locked` lock/unlock strictly to `HOD` (headed department), `ACADEMIC_HEAD`, and `ADMIN` via `hod_dashboard` / `academic_head_dashboard`.
  - Removed duplicate `remarks_<student_pk>` input in `form_master_dashboard.html`; reloaded `reserved_by_class` and `teacher_preferred_periods` after lazy period sync in `GeneticTimetableGeneratorV2`; added `update_timetable_slot()` guarding `LESSON` slots, `ReservedPeriod`s, teaching eligibility, programme compatibility, and double-period `block_id` detachment.
- **Isolated Test Runner Note:** Passing `--settings=<custom>` via `manage.py` pre-imports `schoolsystem.settings.development` (`TENANCY_ENABLED=True`) before `execute_from_command_line`; invoke isolated test suites with `$env:DJANGO_SETTINGS_MODULE="<scratch_settings>"` and `python -u -c "from django.core.management import execute_from_command_line; execute_from_command_line(['manage.py', 'test', ...])"`.

## Domestic Head, Senior Housemaster & Executive Admin Separation (2026-11-27)
- **Four-Tier Role & Workspace Hierarchy:** `ADMIN_ROLES = (StaffRole.ADMIN,)` owns whole-school configuration, Gate Duty shift scheduling, SMS Opt-Outs, Config Audit, SMS Usage report, and student registration/import/promotion/ID cards (`STUDENT_MANAGEMENT_ROLES = (StaffRole.ADMIN,)`). `DOMESTIC_LEADERSHIP_ROLES = (StaffRole.ADMIN, StaffRole.DOMESTIC_HEAD)` adds `StaffRole.DOMESTIC_HEAD` (*Assistant Headmaster, Domestic*; workspace `domestic_head` -> `/domestic/`) as chief of housing & domestic welfare (Dormitory Capacity Exceptions, Exeat Post-Hoc Override Review Queue, Guardian Group SMS compose/emergency send, WhatsApp Parent Help Inbox, House-by-House Occupancy Matrix). `SCHOOL_WIDE_BOARDING_ROLES = (StaffRole.ADMIN, StaffRole.DOMESTIC_HEAD, StaffRole.SENIOR_HOUSEMASTER)` scopes school-wide dormitory rosters/placements, Roll-Call sessions/corrections/staff accounts, Exeat approvals/overrides, Late Returns, Disputes, and Conduct. `HOUSEMASTER` remains scoped to their assigned house.
- **Three Distinct Dashboards:** `ADMIN` renders `templates/core/index.html` with Whole-School Executive Overview (`is_executive_admin=True`: Programmes, Classes, Teachers, Gate Movements today, Open Sick Bay visits, Active Staff, and boarding KPIs); `DOMESTIC_HEAD` renders `templates/core/domestic_head_dashboard.html` with `house_matrix` and domestic governance metrics; `SENIOR_HOUSEMASTER` renders `templates/core/senior_housemaster_dashboard.html` for daily dormitory muster, roll-call follow-ups/corrections, bed gaps, and escalated exeats/disputes.
- **Student Registry Update-Only Rule:** Neither `DOMESTIC_HEAD` nor `SENIOR_HOUSEMASTER` can create, CSV-import, promote, or issue/rotate ID cards for students. Both are in `STUDENT_REGISTRY_ROLES` to view and edit existing students via Web & `/api/v1/students/<id>/edit/` with `class_group` disabled/locked.
- **4-Tier Report & `student_scope` Matrix:** `ADMIN` accesses all 21 reports and `"all" | "boarding" | "day"` `student_scope`. `DOMESTIC_HEAD` accesses 16 boarding reports (`SENIOR_HOUSEMASTER_ALLOWED_REPORT_TYPES` + `boarding_kpi`, `demographics`, `approval_turnaround`, `exeat_analytics`, `conduct_normalized`, `welfare_infirmary`); `SENIOR_HOUSEMASTER` (school-wide) and `HOUSEMASTER` (single-house) access 10 core housing operational registers only; all non-Admin roles are locked to `student_scope="boarding"` across Web and REST API.
- **Verification:** `manage.py check` (0 issues); `makemigrations --check --dry-run core` (No changes detected); `npm run test:js` (49/49); Tailwind build check to `%TEMP%`; focused Django + API separation suites pass under `--settings=schoolsystem.settings.test --keepdb`.

## Academic Features & Timetable Tenant Entitlement (2026-11-27)
- `academic_features` is registered as a boolean tenant feature flag in `tenancy/feature_defaults.py:PLAN_DEFAULTS` (`False` on Free/Starter, `True` on Standard/Premium/Pilot/Enterprise) and `tenancy/management/commands/tenant_features.py:BOOLEAN_FEATURES`, automatically exposing toggle actions to `tenant_wizard` and `tenant_features --enable=academic_features` / `--disable=academic_features`.
- **View & Endpoint Access:** All Timetable views (`core/timetable_views.py`) and Teaching/Learning views (`core/teacher_views.py`, including `form_master_dashboard_view`) enforce `@tenant_feature_required("academic_features")`. Requests while disabled raise HTTP 403 `PermissionDenied`.
- **Workspaces & Permissions:** `core/permissions.py` (`can_manage_timetable`, `can_access_teaching_workspace`, `is_hod_user`, `is_form_master_user`, `is_subject_teacher_user`, `can_submit_classroom_conduct`) and `get_available_workspaces` evaluate `feature_enabled("academic_features")`, omitting academic workspaces (`"academic_head"`, `"hod"`, `"form_master"`, `"teaching"`) when disabled.
- **Login Notice & Safe Landing:** `StaffLoginView.form_valid` checks if `academic_features` is disabled for the school; if the authenticating staff member holds an academic role (`ACADEMIC_HEAD`, `HOD`, `FORM_MASTER`, `TEACHER`, or `is_teacher=True`), it dispatches a `messages.warning` alert instructing them to contact their administrator. `dashboard_view` avoids redirects into disabled dashboards; pure academic staff land on `templates/core/access_pending.html` with an explanatory message, while dual-role staff smoothly fall back to non-academic workspaces (e.g. `boarding`).
- **UI & Navigation:** `core/context_processors.py` exposes `academic_features_enabled`, and `templates/base.html` suppresses Timetable Studio, Teaching Hub, HOD, Form Master, and Academic Head links when disabled.
- **Verification:** System check passed (`manage.py check` 0 issues); `npm run test:js` passed 49/49; focused suite `core.test_academic_feature_entitlement` passed (15/15 OK); `tenancy.test_entitlements` passed (8/8 OK).

## Academic Feature Entitlement Follow-up (2026-11-30)
- Disabled-feature login and access-pending notices include department-derived HODs (`UserProfile.is_hod`), not only profiles whose primary role is `HOD`.
- Academic form-master assignment/rollover, teacher attendance, assessment reminders, and timetable teacher-assignment service operations enforce `academic_features` themselves. The staff-account lifecycle sync explicitly preserves administrator setup of Form Master assignments while the feature is disabled.
- **Verification:** `manage.py check` passed; `core.test_academic_feature_entitlement` and four focused timetable/teaching-learning service regressions passed (22 tests total) on a uniquely named scratch test database. Follow the isolated database guidance in `task_plan.md` §6–7.

## Teacher/Form Master Exeat Requests
- Teachers and Form Masters can create Exeats from a dashboard modal that reuses `templates/core/exeats/partials/create_form.html`; the full-page route still renders through `templates/core/exeats/create.html`. `templates/core/exeats/partials/requester_dashboard.html` shows each user's recent requests and own history link.
- In the active Teaching/Form Master workspace, Exeat list and detail queries are limited to requests created by the signed-in user. Form Master is allowed explicitly on list/detail, not added to broad `EXEAT_ROLES`; approval and gate roles remain unchanged. Teacher/Form Master workspaces no longer show the school-wide Exeats & Movement sidebar link or header create shortcut.
- **Verification:** isolated `core.test_teacher_workspace`, `core.test_role_authorization.TeachingRoleExeatActionAuthorizationTests`, and three existing `ExeatCreateViewTests` passed (36 tests); `manage.py check` passed; `npm run test:js` passed 49/49; Tailwind built to a temporary output file. A broader `ExeatCreateViewTests` run still has one unrelated failure in `test_reconciled_student_out_can_be_logged_back_in_without_fake_departure` (expected “Staff-reported” text absent).

## Shared Client-Side Record-Table Pagination
- `static/js/table_pagination.js` registers the shared Alpine `tablePagination(rowCount, pageSize=10)` component; `templates/core/partials/client_table_pagination.html` supplies accessible range/page status and previous/next controls. Interactive variable-length record tables use `data-table-pagination-index` plus `rowIsVisible(index)`. Print, fixed-layout, summary, and dry-run preview tables remain unchanged.
- Form tables keep every row/control in the POST form while hiding off-page rows. If native validation targets a hidden-page control, pagination switches to that page and reports the control's validity.
- **Verification:** Form Master pagination regression passed (1/1); cross-template page-render tests for group SMS, SMS opt-out, gate visitors, room allocation, and scheduled reports passed (14/14); `npm run test:js` passed 47/47; `manage.py check` passed; Tailwind compiled to a temporary output file. The broader teaching/dashboard module reported 2 already-documented unrelated failures: missing `SCI` fixture and HOD workflow 403.
- **Local preview:** `collectstatic` copied the new JS into this repo's `STATIC_ROOT`, but the browser preview at `atebubushs.localhost:9001` still returns 404 for it and Alpine reports the paginator undefined. No local listener or matching server process was exposed to this shell, so it could not be restarted; the preview's static root appears separate or stale.

## Role Dashboard Navigation
- Academic Head, HOD, and Teacher dashboards group their existing content into role-specific tab panels. `static/js/dashboard_tabs.js` enhances the templates' anchor navigation into accessible tabs with arrow-key, Home, and End navigation; without JavaScript, the links still navigate to visible panel content.
- **Waiting for you (`D33`, 2026-12-24):** `core/services/waiting_work.py` builds the list at the top of each home page; `templates/components/waiting_work.html` shows it. To add a kind of work, add a query and an entry there, and link to a page that lists the same rows. `core/test_waiting_work.py` compares every count with the page it opens. `count_each` reads all the counts in one query; `core/test_performance_optimizations.py` limits the Admin dashboard to 30 queries.
- A list appears only on the home page of the person's active workspace, so an administrator opening another role's page does not see their own list there.
- A teacher's home is `core:teaching_hub`; `staff_dashboard.html` no longer has a teacher section. `templates/base.html` has one Dashboard link for every role and groups only the Admin menu (`nav-group-*`).
- Dashboard actions and filters remain unchanged except for the HOD role boundary documented below. The Academic Head read-only HOD-work summary uses the shared client-side paginator.
- **Verification:** The focused Academic Head/HOD and Teacher dashboard workflows passed (2 tests), `manage.py check` passed, `npm run test:js` passed 49/49, and Tailwind built successfully to a temporary CSS output.

## Active Workspace Enforcement (2026-11-25)
- `core/permissions.py` maps named core routes and their action endpoints to the workspace(s) that may use them. `core.middleware.ActiveWorkspaceMiddleware` checks the selected session workspace on every mapped request, including POSTs; when there is no valid selection, the user's primary workspace is the default. Existing role checks still decide whether the account has the underlying permission; superusers retain their established bypass.
- `templates/base.html` shows role-specific navigation and Exeat actions only for the active workspace. A user with multiple workspaces must switch before opening another workspace's mapped pages, including through a direct URL.
- **Verification:** active-workspace authorization, admin configuration, sidebar, and teaching-workspace regressions passed (10 distinct focused tests); `manage.py check` reported no issues, `npm run test:js` passed 47/47, and Tailwind compiled to a temporary output file. A separate broader multi-role dashboard test still encounters the previously documented HOD 403 before reaching its workspace-switch assertions.

## HOD Operational Dashboard Boundary
- `hod_dashboard_view` requires `UserProfile.is_hod` or an administrator/superuser; Academic Head oversight alone does not grant HOD operational access. Non-admin HODs remain scoped to departments they head, including users who also hold the Academic Head role. Dual-role staff must select the HOD workspace before using its mapped route.
- The Academic Head dashboard exposes department allocation and notification counts as a read-only HOD work summary and does not link to HOD operational actions.
- **Verification:** Django system checks passed; `npm run test:js` passed 49/49; `npm run build -- --output <temporary-file>` compiled successfully; Python test-source syntax and Academic Head template compilation passed. The focused Django regression did not complete: the isolated test command remained silent for over 15 minutes and was stopped, and VS Code test discovery did not register this module.

## Academic Head Operational Separation (2026-11-26)
- The Academic Head workspace can manage student conduct, review/decide Teacher Reports, and edit existing student records—including class reassignment—but cannot register, import, promote, or remove students. `STUDENT_MANAGEMENT_ROLES` remains unchanged; existing admin and house-management permissions are preserved.
- `core/permissions.py` maps registry, conduct, and report-review routes to the Academic Head workspace. `core/views.py` and `core/teacher_views.py` additionally enforce active-workspace checks and grant school-wide Academic Head scope only while that workspace is active. Teacher Report submission remains unavailable to Academic Heads.
- Executive Admin and Assistant Headmaster (Academics) are distinct positions. Only actual Academic Heads receive the Academic Head workspace; Administrators retain their elevated permissions within the Executive Admin workspace. The responsive switcher is a POST-backed workspace popover, not a modal or a ranking of roles.
- `core/forms.py` enables class reassignment for Academic Head edits while preserving the existing disabled class field for other editors. `templates/base.html`, `templates/core/students/registry.html`, and `templates/core/students/record.html` expose the edit-only registry and approved review workflows, hide student-creation actions and ID-card actions, and label Academic Head, HOD, Form Master, and Teaching landing links as “Dashboard”.
- **Verification:** `manage.py check` reported no issues; `npm run test:js` passed 49/49; Tailwind built successfully to a temporary output file; changed templates compiled. Three focused Django regressions passed in an isolated test database, covering the Admin/Academic Head workspace separation, active-workspace enforcement, and multi-role switching. The earlier, broader operational-separation test batch remained silent and was stopped.

## Role-Aware Global Search & Form Master Responsive UI (2026-11-25)
- **Global search** (`core/views.py`, `templates/components/global_search.html`, `templates/components/search_results.html`): Authenticated staff can find basic student details by name, admission number, or index number. Teacher matches remain limited to the active students available through `lookup_teacher_students(..., include_passes=False)`; Housemasters and House Tutors remain house-scoped. Only administrator search roles receive privileged student details and Exeat, conduct, or management results/actions; other roles get read-only basic student information and no Exeat results. The search input has a persistent accessible label and uses a search landmark rather than mismatched combobox semantics.
- **Form Master dashboard** (`templates/core/teachers/form_master_dashboard.html`): Multiple assigned classes are selected through a labeled native `<select>` and submit button. The attendance table sits in a keyboard-focusable, named horizontal-scroll region on small screens, with a caption and scoped column headers.
- **Attendance marking** (`templates/core/teachers/form_master_dashboard.html`, `templates/core/operations/partials/entry_row.html`): The Form Master register uses accessible native radio groups for all six class statuses and describes the neutral live status as “No active exception” (no active Exeat or open Sick Bay visit). Roll-call rows provide direct labeled SVG buttons for all six statuses while preserving the existing POST and HTMX update behavior.
- **Phone layouts:** on phones the roll-call figures sit in two short rows and the absence follow-up queue moves below the roster, so the first student shows without scrolling. All six status buttons stay visible. Void Roll Call is drawn twice in `roll_call_roster.html`: beside the actions from `sm` up, and below the roster on phones, so an administrator at 375 x 812 still sees the first student's buttons. The exeat list hides the top bar's New Exeat button because the page has its own. In `core/exeats/partials/exeat_table.html` (exeat register and dashboard preview) each row becomes a card below `md`; it is the same markup restyled, so do not add a second phone-only copy of the row or its actions menu. Never use `before:` or `after:` with a `text-slate-*` class: the dark-mode groups in `static/src/input.css` then add an empty item before all grey text and shift layouts.
- **Readable text:** in the sidebar, top bar, search and exeat templates, words are at least 12px (`text-xs`) and number-only count badges 11px. Grey words on light backgrounds use `text-slate-500`, or `text-slate-600` on grey chips; `text-slate-400` is for icons there. Always-dark panels (sidebar, shared confirm dialog) keep `text-slate-400`, because `text-slate-500` is too dark on them.
- **Configuration colours and dates:** Configuration buttons, tabs and focus rings use the `brand` blue; green there is only for status badges (Active, Current, Available, Enabled) and success messages. Configuration, roll call, gate and sick bay dates put the day first, using `d M Y, H:i` or a shorter form of it.
- **Form Master register and picker** (`templates/core/teachers/form_master_dashboard.html`): The daily register shows 10 rows per client-side page while keeping all attendance controls in the same POST form. The conduct picker shows five full suggestions in a scrollable window; keyboard highlighting scrolls the active option into view.
- **Pagination/picker verification:** `core.test_timetable_teaching_learning.TimetableAndTeachingViewsTests.test_form_master_dashboard_tabs_and_conduct_dialog` passed. `manage.py check` and `npm run test:js` passed; a live browser check on a 41-student class confirmed pages 1-5, a one-row final page, five visible picker suggestions, keyboard scrolling, and all 41 status and remarks fields remaining in the form on the last page. Tailwind compiled to a temporary output file to avoid overwriting the already-modified generated CSS.
- **Verification:** Focused search regressions and the Form Master selector workflow passed in isolated scratch test settings; `manage.py check` reported no issues, `npm run test:js` passed 44/44, and `npm run build` regenerated `static/css/output.css`. The broader four-module Django run also surfaced an unrelated missing `SCI` department fixture and a 403 in an HOD workflow; keep those separate from these changes unless independently reproduced.

## Academic Dashboards, Single-Teacher Dual-Hat Model & View Isolation — Phase 3 (2026-11-25)
- **Roles, Single Teacher Checkbox & View Isolation (`core/models.py`, `core/migrations/0085_userprofile_is_teacher_and_form_master_role.py`, `core/permissions.py`, `core/forms.py`, `core/views.py`, `templates/core/config/hub.html`):**
  - Staff accounts use **one primary official role (`role`)** plus a **single `is_teacher` checkbox** (`UserProfile.is_teacher`, replacing `secondary_roles`) for classroom/subject teaching across eligible dual-hat positions: `ACADEMIC_HEAD` ("Assistant Headmaster (Academics)"), `SENIOR_HOUSEMASTER`, `HOUSEMASTER`, `HOD`, `FORM_MASTER` (newly added choice), and `HOUSE_TUTOR`.
  - Operational/admin roles (`NON_TEACHING_ROLES`: `ADMIN`, `GATE_OFFICER`, `MEDICAL`, `COUNSELLOR`, `UNASSIGNED`) force `is_teacher=False`; `StaffRole.TEACHER` forces `is_teacher=True`.
  - In `#config-modal-staff`, `Form Master Class(es) (Optional)` is shown **only** when `role == "FORM_MASTER"` (optional so the Assistant Headmaster (Academics) or Admin can assign classes later via `/teaching/academic-head/`); field spacing uses `flex flex-col gap-5` and `grid gap-4` with hidden inputs placed outside layout gaps.
  - **Strict Non-Teacher & Horizontal View Isolation (`core/permissions.py`, `core/teacher_views.py`, `core/timetable_views.py`):**
    - `can_access_teaching_workspace` / `is_subject_teacher_user` and `get_teaching_eligible_profiles_queryset()` require `role == TEACHER` or `is_teacher=True`; non-teacher `ADMIN`, `ACADEMIC_HEAD`, `HOD`, `FORM_MASTER`, `HOUSEMASTER`, `SENIOR_HOUSEMASTER`, `HOUSE_TUTOR`, `GATE_OFFICER`, `MEDICAL`, and `COUNSELLOR` accounts cannot access `/teaching/*`, `/teaching/preferences/`, lesson attendance, or SBA grading, and do not receive a `"teaching"` workspace switcher option.
    - `form_master_detail_view` / `_handle_form_master_workspace` enforce per-class ownership (`class_group` in assigned `managed_classes` unless Academic Head/Admin); `hod_dashboard_view` and HOD timetable/attendance/reminder actions scope strictly to `Department.objects.filter(head=profile)`; `lesson_attendance_view` and `subject_assessment_view` require an active `TeacherClassification` for `(academic_year, profile, class_group, subject)`; `classroom_timetable_view` and `teacher_timetable_view` deny unauthorized roles and cross-department lookups.
- **Role Dashboards & Models (`core/models.py`, `core/services/teaching_learning.py`, `core/teacher_views.py`, `templates/core/teachers/`):**
  - **Academic Head (`/teaching/academic-head/`, `academic_head_dashboard_view`):** School-wide `TeacherAttendance` register (`TeacherAttendance`), student daily class & lesson attendance rates (`ClassAttendance` / `LessonAttendance`), SBA count per class, recent classroom conduct reports, and yearly Form Master assignment/carry-over across `get_form_master_eligible_profiles_queryset()`.
  - **HOD (`/teaching/hod/`, `hod_dashboard_view`):** Department subject-class allocations across `get_teaching_eligible_profiles_queryset()`, department `TeacherAttendance` & lesson-log compliance (`get_department_teacher_attendance_summary`), and `AssessmentReminder` dispatch (`StaffNotification.Kind.ASSESSMENT_REMINDER`).
  - **Form Master (`/academics/form-master/`, `form_master_dashboard_view` & `/teaching/form-master/<uuid:class_pk>/`, `form_master_detail_view`):** Daily `ClassAttendance` / `ClassAttendanceRecord` register (`get_class_attendance_sheet`, `record_daily_class_attendance`) auto-flagging active unreturned gate departures (`On Exeat`) and open `SickBayVisit` admissions (`checked_out_at__isnull=True` -> `Infirmary`), plus inline student conduct reporting (`TeacherIncidentReport`).
  - **Teacher (`/teaching/`, `teaching_hub_view`):** Teaching slot preferences, lesson attendance, personal/HOD `AssessmentReminder` management (`create_assessment_reminder`, `toggle_assessment_reminder`), SBA/Exam marking progress (`get_teacher_workspace_overview`), and personal Exeat request creation/tracking in the fourth Teaching Hub tab.
- **Bell Schedule Rebuild Preservation (`core/services/timetable.py`, `core/timetable_views.py`):**
  - `configure_yearly_bell_schedule` reconciles surviving `TimeSlot` rows in place (using temporary order offsets to avoid `unique_timeslot_order_per_timetable` collisions) so `"Save & Rebuild Bell Schedule"` preserves `ReservedPeriod` events on matching lesson slots and warns when shortened hours remove a reserved slot.
- **Structured Class Group Naming (`core/models.py`, `core/forms.py`, `core/timetable_views.py`, `templates/core/timetable/curriculum_setup.html`, `templates/core/config/hub.html`, `templates/core/config/partials/classgroups_panel.html`):**
  - `ClassGroupForm` replaces raw class name entry with validated `form_level` (`1`/`2`/`3`), required `programme` (requiring non-empty `programme.code`), and optional `division` (`1–30`, blank for single-stream classes), computing `ClassGroup.name = f"{form_level}{programme.code}{division}"` server-side with case-insensitive duplicate checking and live read-only modal preview; `ClassGroup.division_number` parses existing suffixes for edit modal prefill.
- **Verification:** `core.test_timetable_teaching_learning` (**13/13 OK**) + focused post-ClassGroup-update run (`test_curriculum_modals_crud_and_timetable_hub_links` & `test_configuration_hub_avoids_house_n_plus_1_and_htmx_classgroups_short_circuits`, **2/2 OK** in `9.6s`), `core.test_teacher_conduct core.test_teacher_report_views core.test_teacher_workspace core.test_staff_management` (**90/90 OK**), `.\.venv\Scripts\python.exe manage.py check` (0 issues), `.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run core` (no changes), `npm run build` + `npm run test:js` (**44/44 OK**).

## Timetable Studio, Academic Governance & Teaching/Learning UI — Phase 2 (2026-11-24)
- **Context & Routing:** `core/context_processors.py` (`can_manage_timetable`, `is_academic_head_or_admin`, `is_hod_user`, `can_access_teaching_workspace` in `_guest_context`/`header_context`); `core/views.py` (`dashboard_view` redirects `ACADEMIC_HEAD` -> `core:academic_head_dashboard` and `HOD` -> `core:hod_dashboard`, passing `teaching_assignments_count`/`managed_classes_count` for `TEACHER`).
- **URLs & Views:** `core/urls.py` registers 11 timetable URLs (`core/timetable_views.py`: `timetable_dashboard_view`, `timetable_generate_view`, `timetable_notify_teachers_view`, `curriculum_setup_view`, `timetable_settings_view`, `classroom_timetable_view`, `timetable_update_slot_view`, `teacher_timetable_view`, `print_classroom_timetable_view`, `print_teacher_timetable_view`, `print_all_timetables_view`) and 8 teaching/learning URLs (`core/teacher_views.py`: `teaching_hub_view`, `teacher_preferences_view`, `hod_dashboard_view`, `academic_head_dashboard_view`, `form_master_detail_view`, `lesson_attendance_view`, `subject_assessment_view`).
- **Templates & Navigation:** `templates/core/timetable/` (`dashboard.html` central hub with year switcher, scheduling links & print booklets; modal-driven `<dialog>` Add/Edit/Delete CRUD lists in `curriculum_setup.html` via `ModalController`; `settings.html`, `classroom_timetable.html`, `teacher_timetable.html`, `partials/timetable_grid.html`, standalone CSP-nonce `print_timetable.html` & `print_all_timetables.html` without `htmx.min.js`); `templates/core/teachers/` (`teaching_hub.html`, `preferences.html`, `hod_dashboard.html`, `academic_head_dashboard.html`, `form_master_detail.html`, `mark_attendance.html`, `subject_assessment.html`); sidebar navigation in `templates/base.html` and teacher quick-action cards in `templates/core/staff_dashboard.html`; natural alphanumeric sorting (`_natural_class_sort_key`) across `ClassGroup` lists; all validation & HTMX slot feedback routes through `components/toasts.html` (`_flash_form_errors` -> `django.contrib.messages` and `HX-Trigger: showToast`).
- **Verification:** `python -u manage.py test core.test_timetable_teaching_learning --settings=schoolsystem.settings.test --noinput -v 2` (11/11 passed: 7 backend + 4 view workflow/regression tests), `python manage.py check` (0 issues), `npm run build`, `npm run test:js` (41/41 passed).

## Timetable Generation (V2), Academic Governance & Teaching/Learning Backend — Phase 1 (2026-11-23)

- **Branch:** `feature/timetable-teaching-learning`
- **Roles & Academic Governance (`core/models.py`, `core/permissions.py`, `core/services/teaching_learning.py`):**
  - Added `StaffRole.ACADEMIC_HEAD` ("Academic Head") and `StaffRole.HOD` ("Head of Department"), plus `StaffNotification.Kind.TEACHING_ASSIGNMENT` and `FORM_MASTER_ASSIGNMENT`.
  - **Academic Head Oversight:** Oversees school-wide teaching/learning (`get_academic_head_overview`), timetable generation windows, and assigns or re-assigns **Form Masters** yearly per `(academic_year, class_group)` via `FormMasterAssignment` (`assign_or_reassign_form_master`, `carry_over_form_masters_to_year`), automatically syncing `ClassGroup.form_master` and sending `StaffNotification`.
  - **HOD 2-Week Pre-Generation Allocation & Notification (`core/services/timetable.py`):** HODs assign department teachers to `(subject, class_group)` (`TeacherClassification` with optional `joint_group`) via `assign_teacher_to_subject_class`. `notify_assigned_teachers_for_year` notifies assigned teachers (~14 days before `TimeTable.planned_generation_date`) and stamps `notified_at`.
  - **Teacher Advisory Slot Preferences (`TeacherPreference`, `submit_teacher_slot_preferences`):** Once assigned and notified, teachers can submit preferred teaching days/timeslots/periods while `TimeTable.is_preference_submission_open()` is active.
- **Single-Division vs. Multi-Division ClassGroup Naming (`core/services/timetable.py`):**
  - `build_class_group_names_for_programme` and `generate_programme_class_groups` omit the trailing `1` when `divisions_count == 1` (e.g., `2AS`, `3AS`, `2B`, `3B`) and append `1..N` when `divisions_count > 1` (e.g., `2A1`..`2A10`, `3Sc1`..`3Sc2`).
- **Upgraded Timetable Engine (`GeneticTimetableGeneratorV2` in `core/services/timetable.py`):**
  - Enforces hard constraints aligned with real SHS timetables: form-specific weekly credit hours (`SubjectAllocation`, supporting Form 3 +1 intervention credit hour), deterministic/configurable block splitting (`resolve_block_durations`: `5 -> 2+2+1`, `4 -> 2+2` or `2+1+1`, `3 -> 2+1`, `2 -> 2`, `1 -> 1`), strict double-period block integrity (`block_id`) across mutation/local-search/relocation, vertical break barriers (`BreakTime` / `PrepTime`), at most 1 contiguous session per subject per day, level-scoped reserved periods (`ReservedPeriod.applies_to_level`: `ALL`, `SHS1`, `SHS2`, `SHS3`), intra-class parallel electives (`ParallelSubjectGroup`), and inter-class combined/joint sessions (`TeacherClassification.joint_group`, e.g., `3B/3A3`).
  - Evaluates `TeacherPreference` as **advisory soft constraints**: satisfies teacher preferences whenever feasible and overrides them when required by hard constraints, recording satisfaction breakdowns in `TimetableGenerationReport`.
- **Teaching & Learning Execution (`core/services/teaching_learning.py` — No Lesson Notes):**
  - `LessonAttendance` & `LessonAttendanceRecord` (`record_lesson_attendance`), Continuous Assessment (`Assessment`, `ClassWork`, `ClassWorkMark`, `Examination`, `ExamMark`, `TotalAssessment` via `recalculate_total_assessments` with grades by school level, `D20`), and Form Master class oversight (`get_form_master_class_overview`).
- **Verification:** `python manage.py check` (0 issues), `python manage.py makemigrations --check --dry-run core` (no changes), `python manage.py test core.test_timetable_teaching_learning --settings=schoolsystem.settings.test -v 2` (6/6 passed).

## Performance Optimization Batch 6 (2026-11-23)

- **Tenant & DB round-trip elimination (`schoolsystem/settings/base.py`, `core/auth_backends.py`, `core/models.py`):**
  - Enabled `PGSCHEMAS_LIMIT_SET_CALLS=True` by default (env-overridable; set `False` ONLY behind PgBouncer transaction pooling), cutting per-query `SET search_path` overhead by 50% on direct local PostgreSQL / Neon direct endpoints. Made `CONN_MAX_AGE` (default `600`) and `CONN_HEALTH_CHECKS` (default `False`) env-configurable, and added Redis cache `socket_connect_timeout=2.0`, `socket_timeout=2.0`, and `retry_on_timeout=True`.
  - Switched `AUTHENTICATION_BACKENDS` to `core.auth_backends.PrefetchStaffAuthBackend`, preloading `User` + `profile` + `housemaster` + `house` + `assigned_dormitory` in 1 query (`get_user_profile` reuses `user._state.fields_cache["profile"]`, and `_clear_user_cache()` evicts `"profile"` / `"housemaster"` on save/delete).
  - Added transaction-safe `cache` caching and QuerySet/save/delete invalidation for `OperationalSettings.get_solo()` and `WhatsAppConfiguration.is_enabled()` (with schema guard running before Redis/DB on non-pilot tenants).
  - Added 6 composite/partial indexes in `core/migrations/0080_performance_indexes_batch6.py` (`core_exeatrecon_currently_out`, `core_gateduty_user_active`, `core_smsdeliv_status_created`, `core_rcsess_status_date`, `core_rcnotif_user_read`, `core_rcentry_session_status`).
- **View, service & blocking-I/O optimizations:**
  - `core/services/whatsapp.py`: `_enqueue_delivery()` defers dispatch under `CELERY_TASK_ALWAYS_EAGER=True` when `BACKGROUND_JOBS_ENABLED=False` and `SMS_DEFER_DISPATCH_IN_EAGER_MODE=True` (cron `dispatch-queued-whatsapp-deliveries`).
  - `core/api/views/telemetry.py`: `_dispatch_admin_email()` dispatches SMTP alerts in a daemon thread while remaining synchronous for `locmem`/`console`/`dummy`/`filebased` email backends.
  - `core/services/reports.py` (`get_boarding_kpi_pack`), `core/services/gate_movements.py` (`local_date_range_bounds`, `get_gate_officer_personal_stats`), `core/context_processors.py`, `core/forms.py` (`DormitoryCapacityExceptionForm`), and `core/views.py` (dashboard, houses/rosters, `student_photo_view` `.only(...)` preserving `@never_cache`, conduct HTMX skip, exeat detail unchanged-policy guard, roll-call pagination reuse, sick-bay `select_related`, gate dashboard/security `aggregate()` + sargable date bounds, `_reports_context`, `boarding_kpi_view`, `configuration_hub_view` `#structure-panel-classgroups` HTMX early-return + shared choices binding eliminating N+1 `core_house` & cursors, and cached `pwa_manifest_view`).
- **Verified SQL round-trips on local `atebubu_shs` (`atebubushs.localhost`, warm):**
  - `/` (`kb`): **24 → 7** (`dan`: **6**; cold `kb`: **48 → 20**, `SET search_path`: `24 → 2`/`0`); `/configuration/`: **92 → 26** (`0` cursors, `0` N+1 `core_house`); `/reports/boarding-kpi/`: **57 → 10**; `/operations/gate/dashboard/` (`gate`): **48 → 9** (`kb`: **44 → 11**); `/operations/gate/` (`gate`): **38 → 9**; `/reports/?report=housing`: **33 → 9**; `/conduct/`: **30 → 10**; `/operations/roll-call/`: **30 → 10**; `/houses/<id>/roster/`: **26 → 9**; `/houses/`: **24 → 7**; `/students/`: **20 → 8**; `/exeats/`: **22 → 9**.
- **Verification:** `manage.py check` (0 issues), `makemigrations --check --dry-run core` (no changes), isolated `tenancy.test_tenants tenancy.test_cache_performance tenancy.test_api_isolation tenancy.test_schema_isolation` (**41/41 OK** under `perf_b6_tenancy`), `core.test_performance_optimizations core.test_advanced_reports` (**76/76 OK** under `perf_b6_core`), `core.test_gate_operations` (**11/11 OK**; earlier 12-module run had 180/182 with a UTC-midnight fixture shift in `test_gate_operations` that passed on re-run and pre-existing `test_exeat_action_rejects_external_referer_redirects` in untouched `exeat_action_view`).

## GES Reports & Analytics De-Duplication & Operational Deepening (2026-11-22)

- Every report in `core/services/reports.py` (`get_detailed_report`, `get_boarding_kpi_pack`, `get_boarding_demographics`, `get_sms_usage_summary`, `get_configuration_audit`) carries a unique `ges_purpose` and `ges_audience` rendered in `templates/core/reports/partials/report_results.html` and `templates/core/reports/print.html`.
- Removed the 4 static global KPI cards (`Total Boarders`, `Avg. Attendance (7d)`, `Active Exeats`, `Term Infractions`) from the `report.summary` grid and the 2 unfiltered bottom conduct widgets from `templates/core/reports/dashboard.html` (and `_reports_context` in `core/views.py`) so each report displays strictly its own summary cards and filtered data.
- Eliminated all duplicate sub-tables (`sections`) that repeated rows from `rows` (`overdue_register`, `room_register`, `gate_conflicts`, `movement_concerns`, `welfare_infirmary`, `intervention_effectiveness`, `approval_turnaround`), replacing each with a non-duplicating analytical breakdown (e.g., per-house breach summary, block bunk rollup with exact vacant bed slot numbers, conflict direction breakdown, guardian consent channel audit, SHS form-level leave mobility, integrated `SickBayVisit` admissions, and house clean-conduct/recidivism summaries).
- Removed inline room sub-rows from `housing` (`Boarding Occupancy & Placement`) so room-level inventory lives exclusively in `room_register` (`Room Bed-Allocation & Vacancy Register`), while retaining `Awaiting room placement` and `Awaiting bed assignment` in `housing["summary"]`.
- Verified with `manage.py check` (0 issues), `npm run build`, `npm run test:js` (40/40 passed), and 86 focused report tests across `core.test_advanced_reports`, `core.test_room_allocation`, `core.tests.HouseScopedAccessTests`, `core.test_actor_name_snapshots`, and `core.test_roll_call_session_void` (`Ran 86 tests in 198.051s — OK`).

## Repository

- Django school management system for KG to SHS and SHTS. PostgreSQL is required;
  schools may be isolated in separate tenant schemas.
- Main application code is in `core/`; tenancy and platform code in `tenancy/`;
  Django settings in `schoolsystem/`; server-rendered UI in `templates/`; frontend
  assets in `static/`.
- UI uses Django templates, Tailwind CSS, HTMX and Alpine.js where already present.
- Read `README.md` for developer setup and the project map. `task_plan.md` currently
  tracks Guardian SMS work; keep unrelated task notes out of it.
- The public Eden Creative Systems site is the separate `website` app, rendered by
  `website/views.py` and `website/templates/website/`; it must not read school
  tenant records. Public copy and application-screen metadata live
  in `website/content.py`; captures are in `static/img/eden/screens/`. They are real
  app screens filled with made-up people from a private test school (2026-12-26;
  before that, real screens with details blurred). Never photograph a real school's
  records, and do not reintroduce drawn mock-ups of the app. Build its Tailwind stylesheet with
  `npm run build:site`; run its tests with
  `python manage.py test website --settings=schoolsystem.settings.test`.
- **htmx 4 / older iOS invariant:** `static/js/htmx.min.js` is htmx 4.0.0, whose constructor
  injects indicator CSS via `new CSSStyleSheet()` + `adoptedStyleSheets` — this throws on
  iOS WebKit < 16.4 (iPhone 7/7 Plus max iOS 15.8; Chrome/Firefox on iOS are WebKit) and kills
  all `hx-*` behaviour, including global search. Every template loading htmx must include
  `<meta name="htmx-config" content='{"includeIndicatorCSS": false}'>` before the script
  (`base.html`, `registration/login.html`); `base.html` supplies its own `.htmx-indicator` CSS.
  Guarded by `static/js/htmx_ios_compat.test.mjs` (`npm run test:js`).

## Sick-bay visits and roll call (2026-11-20)

- `core.models.SickBayVisit` records check-in/check-out, staff actors, and optional notes;
  a database constraint permits only one open visit per student.
- The Sick Bay Register is open to the Medical Lead only (`D39`). Keep visit notes on that
  restricted page; roll-call entries expose only the Infirmary status and its source.
- Sick Bay student check-in uses a dark-navy modal dialog (`#sick-bay-checkin-dialog`) with
  HTMX autocomplete (`/exeats/search-students/?mode=sick_bay`) and an Alpine.js snapshot
  selection card. The Medical Lead finds any active student, day or boarding, for sick bay
  admissions without house-level restriction.
- `core.services.roll_call.create_roll_call_session` premarks active, unreturned gate
  departures as On Exeat and open sick-bay visits as Infirmary. Approved-but-unused
  exeats remain eligible for ordinary attendance.
- `update_entry_status` and `mark_all_present` do not permit an active gate departure
  or open sick-bay visit to be marked Present. Closing a visit removes this restriction.
- Focused regression tests: `core.test_sick_bay_roll_call`, using the isolated test
  database settings described in `task_plan.md`.

## Production UX Refinements & Roster/Incident Enhancements (2026-11-19)

- **Dormitories & Rooms Configuration Hub Hierarchy & Filtering (2026-11-19):**
  - **Dormitory Block Affiliation & Metrics:** In `templates/core/config/hub.html` (`structure-panel-dormitories`), each dormitory row now explicitly displays its parent House badge (`item.house.name`), gender badge (`Boys Dormitory` sky-blue / `Girls Dormitory` rose-pink), and real-time room count (`item.room_count`). Added a clean House filter bar (`All Houses` and per-house pill buttons) to isolate blocks by house.
  - **Rooms Hierarchical Breadcrumbs & 2-Tier Filtering:** In `templates/core/config/hub.html` (`structure-panel-rooms`), replaced the flat list with a 2-tier breadcrumb trail (`House Name › Dormitory Name`) and gender badge on each room item. Added a dynamic cascading filter bar (House select $\rightarrow$ Dormitory select) synchronized with `houses-dormitories-data`.
  - **Modal Form Selection Clarity:** In `core/forms.py:DormitoryRoomForm`, formatted dormitory select options as `f"{obj.house.name} — {obj.name} ({obj.get_gender_display()})"` and pre-selects the active filtered dormitory when opening the Add Room modal.
  - **Optimized Backend Queries:** In `core/views.py:configuration_hub_view`, added `.annotate(room_count=Count("rooms"))` to `Dormitory` query with zero N+1 database queries, supported `dormitory_house`, `room_house`, and `room_dormitory` GET query filters, and updated `structurePaginationTabs` in JS to auto-activate the appropriate structure sub-tabs upon filtering or pagination.
  - **Verification:** Verified with `python manage.py check` (0 issues), `npm run test:js` (31/31 passed), and `python manage.py test core.test_staff_management --settings=schoolsystem.settings.test` (5/5 passed).

- **Staff Account Management & Password Reset Architecture:**
  - **Decoupled Account Updates:** Removed the password field from the Edit Staff modal (`core/forms.py:StaffAccountForm(is_edit=True)`). Editing an account updates identity and role assignments without modifying or wiping existing passwords.
  - **Dependent House $\rightarrow$ Dormitory Hierarchy:** Replaced raw school-wide dormitory multi-select with a dynamic 2-tier selector in `templates/core/config/hub.html`. When role is Housemaster or House Tutor, selecting a House dynamically loads only that house's dormitories as checkable cards. For non-house roles (Admin, Teacher, Gate, Medical), the section is hidden with clear informational notices.
  - **HouseMaster Synchronization & Lockout Prevention:** Updated `core/views.py:_save_staff_account` to automatically synchronize `HouseMaster` database records (`user.housemaster.house = house`) whenever a staff member is created or edited as a house role. Added resilient scoping fallbacks in `core/views.py:has_dashboard_scope` and `core/permissions.py:get_house_scope` to resolve the assigned house and auto-heal missing `HouseMaster` links from `profile.roll_call_dormitories.first().house`, eliminating the `access_pending.html` lockout.
  - **Admin-Initiated Single-Use Password Reset Emails:** Implemented `core/services/staff_account.py:send_staff_password_reset_email` using Django's cryptographically signed `default_token_generator` with a 24-hour expiration (`PASSWORD_RESET_TIMEOUT = 86400`). Generates branded HTML and plain-text emails (`templates/emails/staff_password_reset.html`), logs audit records in `ConfigurationAuditLog`, and renders a dark navy reset confirmation page (`templates/registration/password_reset_confirm.html`).
  - **Dark Navy Modal Standardization:** Hand-crafted `#config-modal-staff` in `templates/core/config/hub.html` to adhere to the `#131b2e` dark navy design system (`rounded-2xl`, inputs `bg-[#0f172a]/60 text-white border-slate-700/80`, custom action footer with reset email trigger).
  - **Verification:** `python manage.py check` confirmed 0 issues; `npm run build` compiled Tailwind CSS bundle cleanly; all 30 JS unit tests in `npm run test:js` passed; all 5 tests in `core.test_staff_management` passed (`Ran 5 tests in 13.275s - OK`).

- **Phase 4: Real-time Error Forwarding & Browser Console Telemetry:**
  - **SMTP Transport Hardening:** Configured `EMAIL_PORT=465` and `EMAIL_USE_SSL=True` (with `EMAIL_USE_TLS=False`), resolving ISP/firewall packet resets on port 587 and verifying reliable Google SMTP authentication.
  - **Comprehensive Backend Logging:** Expanded `LOGGING` in `schoolsystem/settings/base.py` to route `ERROR` and `CRITICAL` records from `core`, `tenancy`, and root loggers to `mail_admins` (`AdminEmailHandler`) with HTML tracebacks. Added exception logging in `run_periodic_job.py` so background cron job crashes trigger administrator email alerts to `eden26807@gmail.com`.
  - **House Roster Alpine Component Extraction:** Extracted the 70-line inline `x-data` object from `templates/core/students/house_roster.html` into a dedicated `window.houseRosterManager(config)` in a `<script nonce="...">` tag, resolving HTML attribute quote collisions that leaked raw JS text onto the page and caused `SyntaxError: Unexpected token '}'` and `ReferenceError: toggleAllOnPage is not defined`. Unit tested via `static/js/house_roster.test.mjs`.
  - **WhiteNoise Manifest Resilience:** Added `WHITENOISE_MANIFEST_STRICT = False` in `schoolsystem/settings/base.py` to gracefully fall back to unhashed static assets if a newly introduced file is referenced before `collectstatic` is run, preventing `ValueError: Missing staticfiles manifest entry` 500 errors on production.
  - **Browser Console & JS Telemetry:** Created `static/js/client_telemetry.js` capturing unhandled JS runtime errors (`window.onerror`), unhandled Promise rejections, and `htmx:responseError`. Uses in-memory and `sessionStorage` deduplication with `navigator.sendBeacon` non-blocking transmission.
  - **Telemetry API:** Mounted `@csrf_exempt` endpoint `/api/v1/telemetry/client-error/` in `core/api/urls.py` and `schoolsystem/urls_public.py` with cache rate-limiting and deduplication, formatting and dispatching alert emails via `mail_admins`. Tested with `core.api.tests.test_telemetry` (3/3 passed) and `static/js/client_telemetry.test.mjs` (4/4 passed).

- **Phase 1: CSP & Console Error Resolution:**
  - Added `'unsafe-eval'` to `script-src` and `'unsafe-inline'` to `style-src` in `schoolsystem/settings/production.py:CSP_REPORT_ONLY_POLICY` to resolve production console CSP violations without breaking Alpine / HTMX.
  - Replaced legacy inline `onclick` / `onchange` handlers across templates (`base.html`, `header_notifications.html`, `house_roster.html`, `gate_dashboard.html`, `roll_call.html`, `house_bunk_chart.html`) with Alpine `@click` / `@change`.
- **Phase 2: Room & Bed Assignment Workflow Enhancements:**
  - `core/forms.py:HouseBoardingAssignmentForm`: Auto-selects the first available free bed slot (`free_beds[0]`) when a room is selected and the student has no bed assigned yet, while preserving an existing valid bed assignment.
  - `templates/core/students/partials/placement_form_fields.html`: Added `@change="$el.blur()"` on dormitory and room `<select>` dropdowns to automatically close native select dropdowns upon selection.
  - `templates/core/students/partials/bulk_room_modal.html` & `house_roster.html`: Added remove ("x") chip button (`removeSelectedStudent(id)`), warning banner with re-placement badge for students already assigned, and dynamic action button label (`Change Placement &rarr;` vs `Assign Placement &rarr;`).
  - Direct Vacant Bed Assignment: Created `templates/core/students/partials/assign_vacant_bed_modal.html` and `house_assign_vacant_bed_view` (`houses/<uuid:house_pk>/rooms/<uuid:room_pk>/beds/<int:slot_number>/assign/`) allowing housemasters to directly assign unplaced house boarders to vacant bed slots from the bunk chart or room allocation modal.
- **Phase 3: Incident Modal & Dispute Filter Harmonization:**
  - `templates/core/operations/late_returns.html` & `late_return_resolve.html`: Integrated dark navy modal partial (`templates/core/operations/partials/late_return_modal.html`) with HTMX trigger `incidentSaved`.
  - `templates/core/operations/disputes.html`: Replaced static badge with interactive filter pills (`All`, `Open`, `Under review`, `Resolved`) with status counts.
  - `core/views.py:roll_call_correction_review_view`: Updated scoping logic so Housemasters with a house scope (`get_house_scope`) can view roll-call corrections for students in their house without requiring individual roll_call_dormitories.

## Production VPS Deployment & Operations (2026-11-18)

- **Architecture:** Self-contained Ubuntu 24.04 LTS KVM VPS deployment (`75.127.4.42`).
  - **Web & WSGI:** Nginx 1.24 reverse proxy with HTTP/2 and Let's Encrypt SSL (`certbot`) proxying to Gunicorn 23.0 (3 workers on unix socket `/run/schoolsystem.sock`, managed by systemd as `schoolsystem.service`).
  - **Database:** Local PostgreSQL 16 on `127.0.0.1:5432` with 256 MB shared buffers and 8 MB work memory, providing <1 ms query latency. Data migrated cleanly from Neon PostgreSQL 18 via schema-aware `psycopg` stream-copying without version mismatches.
  - **Cache & Sessions:** Local Redis 7 (`redis-server` on `127.0.0.1:6379/1`) providing rate-limiting, CSRF token caching, and badge count caching.
  - **Package Management:** `uv` by Astral for fast virtualenv creation and locked dependency installation (`~/.local/bin/uv`).
- **Zero-Celery Background Task Execution:**
  - Configured with `BACKGROUND_JOBS_ENABLED=False`, `CELERY_TASK_ALWAYS_EAGER=True`, and `CELERY_ALLOW_LOOPBACK_BROKER=True` in `.env`.
  - All 12 background tasks execute via Linux Cron (`/etc/cron.d/schoolsystem-tasks`) using `manage.py run_periodic_job <job-id>`:
    1. `dispatch-queued-sms-deliveries` (every 2 mins)
    2. `expire-unfinished-roll-calls` (every 5 mins)
    3. `check-overdue-exeats-for-sms` (every 15 mins)
    4. `send-scheduled-report-emails` (every 15 mins)
    5. `check-sms-quota-low` (hourly)
    6. `send-daily-boarding-digest` (daily at 05:30)
    7. `backup-to-gdrive.sh` (daily at 02:00)
    8. `cleanup-expired-student-id-exports` (daily at 03:00)
    9. `phase-out-shs3-students-after-academic-year` (daily at 04:00; completes the final year of every level)
    10. `dispatch-queued-whatsapp-deliveries` (every 2 mins)
    11. `platform-jobs` (every minute; provisions console-created schools)
    12. `reconcile-subscription-lifecycle` (hourly; also marks invoices overdue)
- **Offsite Backups to Google Drive:**
  - Automated bash runner `/usr/local/bin/backup-to-gdrive.sh` combines schema-isolated dumps (`tenant_backup --all --include-media --allow-empty-media --verify`), full cluster `pg_dump -Fc`, 14-day local retention pruning, and offsite sync via `rclone copy` to a connected 2 TB Google Drive (`SHS_Database_Backups`).
- **Comprehensive Documentation:**
  - Added **Section 10: Deploying & Operating on a Production VPS (Ubuntu 24.04)** to `README.md`, including step-by-step provisioning, GitHub SSH deploy key cloning, production `.env` template, Gunicorn/Nginx setup, all 9 cron tasks, Google Drive `rclone` setup, routine GitHub sync workflow, new school tenant onboarding runbook, SSL expansion, and live monitoring commands.

- **Unified Dark Navy Modal & Dialog Standardization (2026-11-19):**
  - **Standard Design System:** Restyled all modals, slide-overs, and native `<dialog>` elements across the platform to match the reference dark navy (`#131b2e` / `bg-[#131b2e]`) layout:
    - Containers: `rounded-2xl`, subtle dark slate borders (`border-slate-700/80`), deep drop shadows (`shadow-2xl`), and dark blurred backdrops (`bg-slate-950/70 backdrop-blur-xs` / `dialog::backdrop` with `rgba(2, 6, 23, 0.7)` and `backdrop-filter: blur(4px)`).
    - Headers: Crisp white titles (`text-white font-bold text-base tracking-tight`), slate-400 subtitles (`text-xs text-slate-400 mt-0.5`), minimalist close X icons (`text-slate-400 hover:text-white rounded-lg transition`), and dark dividers (`border-b border-slate-800 pb-3`).
    - Inputs & Controls: Dark navy fields (`bg-[#0f172a]/60 text-white placeholder-slate-500 border border-slate-700/80 rounded-xl px-3.5 py-2.5 text-xs focus:ring-1 focus:ring-sky-500 focus:border-sky-500 transition`), dark selection pills, and uppercase subheadings (`text-[10px] font-semibold text-slate-400 uppercase tracking-wider`).
    - Footers: Horizontal dividers (`border-t border-slate-800 pt-4 mt-2`), secondary/cancel pill buttons (`bg-slate-800/60 border-slate-700/80 text-slate-300 hover:text-white rounded-xl px-4 py-2 text-xs font-medium transition`), and primary pill buttons (`bg-[#0f172a] hover:bg-slate-800 text-white rounded-xl px-4 py-2 text-xs font-semibold border border-slate-700/80 inline-flex items-center gap-1.5 shadow-sm transition`).
  - **Unified Modals:**
    - Conduct: `templates/core/conduct/list.html`, `templates/core/conduct/partials/incident_modal_body.html`, and `core/forms.py:DisciplinaryRecordForm`.
    - Operations: `templates/core/operations/roll_call.html` (Roll Call session modal), `templates/core/operations/gate_visitors.html` (Gate Visitor Check-In modal), `templates/core/operations/disputes.html` & `templates/core/operations/partials/dispute_form.html` (Dispute creation modal).
    - Exeats: `templates/core/exeats/detail.html` (Guardian Phone Consent modal).
    - Housing & Placement: `templates/core/students/house_roster.html`, `templates/core/students/partials/placement_modal.html`, `templates/core/students/partials/placement_form_fields.html`, `templates/core/students/partials/bulk_room_modal.html`, `templates/core/students/partials/auto_placement_modal.html`, and `templates/core/students/partials/room_bed_allocation_modal.html`.
    - Configuration: All 15 `<dialog>` elements in `templates/core/config/hub.html` (School years, periods, houses, dormitories, rooms, programmes, class groups, staff, conduct categories, response timings, capacity exceptions, school identity, exeat categories, gate duties, delete confirmation).
  - **Verification:** `manage.py check` confirmed 0 issues; `npm run build` compiled Tailwind CSS cleanly; all 25 JS unit tests in `npm run test:js` passed; Django test suite passed (`Ran 7 tests in 8.959s - OK`).

- **Student Registry Standard Visual & Typographic Alignment (2026-11-19):**
  - **Standard Design Tokens (from `registry.html` & `registry_table.html`):**
    - Page Header Card: `flex flex-col gap-3 p-4 bg-white border shadow-xs rounded-xl border-slate-200 sm:flex-row sm:items-center sm:justify-between dark:border-slate-700/80 dark:bg-[#131b2e]`
    - Header Title: `text-base font-bold text-slate-900 dark:text-white`
    - Header Subtitle: `mt-1 text-xs text-slate-500 dark:text-slate-400`
    - Secondary Button: `px-3 py-2 text-xs font-semibold border rounded-lg border-slate-300 text-slate-700 hover:bg-slate-50 dark:border-slate-700/80 dark:bg-slate-800/60 dark:text-slate-200 dark:hover:bg-slate-700/60 transition`
    - Primary Button: `px-3 py-2 text-xs font-semibold text-white rounded-lg bg-slate-900 hover:bg-slate-800 dark:bg-[#0f172a] dark:border dark:border-slate-700/80 shadow-xs transition`
    - Filter Container: `p-3 space-y-3 border-b border-slate-200 bg-slate-50/60 dark:border-slate-800 dark:bg-[#0f172a]/50 rounded-xl`
    - Inputs & Selects: `px-3 py-2 text-xs bg-white border rounded-lg border-slate-300 text-slate-800 placeholder-slate-400 focus:border-brand-500 dark:bg-[#0f172a]/60 dark:border-slate-700/80 dark:text-white dark:placeholder-slate-500`
    - Table thead: `border-b border-slate-200 bg-slate-50 text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:bg-[#0f172a]/60 dark:text-slate-400` with `px-4 py-3 font-semibold`
    - Table tbody: `divide-y divide-slate-100 text-xs dark:divide-slate-800` with row hover `transition hover:bg-slate-50/70 dark:hover:bg-slate-800/40`
  - **Aligned Templates:**
    1. House Roster & Workspace (`templates/core/students/house_roster.html` & `templates/core/students/partials/house_roster_workspace.html`)
    2. House Bunk Chart (`templates/core/students/house_bunk_chart.html`)
    3. Gate Visitors Log & Nav (`templates/core/operations/gate_visitors.html` & `templates/core/operations/partials/gate_header_nav.html`)
    4. Gate Verification & Dashboard (`templates/core/operations/gate_dashboard.html`)
    5. Roll Call / Dorm Attendance (`templates/core/operations/roll_call.html` & `templates/core/operations/partials/roll_call_roster.html`)
    6. Dispute Cases (`templates/core/operations/disputes.html`)
    7. Late-Return Incidents (`templates/core/operations/late_returns.html` & `templates/core/operations/late_return_resolve.html`)
    8. Houses & Dorms Overview (`templates/core/houses/list.html`)
    9. Exeat Approvals & List (`templates/core/exeats/approvals_hub.html`, `templates/core/exeats/list.html`, `templates/core/exeats/partials/exeat_table.html`)
    10. Housing Placement Modals (`templates/core/students/partials/room_bed_allocation_modal.html`, `bulk_room_modal.html`, `placement_modal.html`)
  - **Django Template Invariant (Formatter Tag Splitting & Operator Spacing):**
    - HTML code formatters (Prettier, Beautify, etc.) that wrap long lines can split `{% ... %}` block tags and `{{ ... }}` variables across newlines or collapse spaces around comparison operators (`==`, `!=`, `<=`, `>=`).
    - Django's default `tag_re` regex compiles per line without `re.DOTALL`, causing `TemplateSyntaxError` whenever a tag has a newline inside it, or when operators lack spaces (e.g., `h.pk==house.pk` fails with `Could not parse remainder`).
    - Every template tag must remain single-line with explicit whitespace around operators.
  - **Verification:** `manage.py check` (0 issues); `npm run build` (compiled clean CSS output); `npm run test:js` (25/25 passed); `manage.py test core.test_house_roster_placement --settings=schoolsystem.settings.test --noinput` (16/16 passed in 16.9s); `manage.py test core.test_exeat_approvals_hub_roles --settings=schoolsystem.settings.test --noinput` (26/26 passed in 49.6s).

- **Performance & Latency Optimization — Batch 5 (>10s Latency & Worker Starvation Resolution) (2026-11-19):**
  - **Unified PostgreSQL Configuration (`schoolsystem/settings/base.py`):** Local PC, VPS, and hosted PostgreSQL connections use the same `PG*` environment variables; `DATABASE_PROFILE` no longer selects between separate `DB_*` and `PG_*` configurations. `PGSSLMODE` is optional for local connections and can be set for hosted endpoints.
  - **Header Context Query Collapse & TTL Extension (`core/context_processors.py`):** Combined separate overdue and unresolved exeat `.count()` queries into a single SQL `aggregate()` pass. Sliced notifications before counting to eliminate duplicate database count queries on unread items. Extended alert cache timeout from 30s to 120s with invalidation on updates.
  - **Student Avatar Conditional ETag Caching (`core/views.py:student_photo_view`):** Attached `ETag` and conditional `304 Not Modified` checking for student photos/thumbnails, preventing 25-50 concurrent thumbnail requests from saturating Gunicorn workers on list/roster views while preserving privacy headers.
  - **Sequential Query Elimination in Housing Views (`core/views.py`, `core/services/placement.py`):**
    - `house_student_roster_view`: Collapsed 7 separate sequential `.count()` queries for tab pills into a single `filtered_base.aggregate()` query pass.
    - `house_bunk_chart_view`: Batch-prefetched all room boarders in target dormitories in a single query pass (passing `occupants_by_room` to `build_room_bunk_layout`), reducing query volume from ~120 sequential SQL queries to 1 query.
    - `dashboard_view`: Avoided firing full-table `exeats_qs.count()` on unfiltered preview views.
  - **Verification:** Verified with `python manage.py check` (0 issues), `npm run test:js` (31/31 passed), `core.test_performance_optimizations` (17/17 passed), `core.test_house_roster_placement` (16/16 passed), and `core.test_student_registry` (57/57 passed in 87.9s).

- **Performance & Low-Bandwidth Optimizations — Batches 1–4 (2026-11-19):**
  - **Tenant-Aware Cache Keys & Redis Sessions (`schoolsystem/cache.py`, `schoolsystem/settings/base.py`):** `CACHES["default"]["KEY_FUNCTION"]` uses `schoolsystem.cache.make_tenant_cache_key` to prefix keys by active tenant schema while keeping `platform:*` keys cross-tenant (`platform:domain:*`, `platform:subscription:*`). `SESSION_ENGINE` defaults to `django.contrib.sessions.backends.cache` when `CACHE_BACKEND` uses Redis (eliminating per-request `django_session` PostgreSQL writes) and `db` otherwise. Transaction-safe `cache_set_on_commit` / `cache_delete_now_and_on_commit` prevent uncommitted rollbacks from poisoning shared caches.
  - **Caching & Request-Path Overhead (`tenancy/middleware.py`, `tenancy/entitlements.py`, `tenancy/apps.py`, `core/models.py`, `core/context_processors.py`, `templates/components/global_search.html`):** Cached `Domain` -> `Tenant` routing, `TenantSubscription` entitlements, `SchoolConfiguration.get_solo()`, `SMSConfiguration.is_enabled()` (with `save`/`delete`/`QuerySet.update`/`delete` invalidation), and `sidebar_houses` (30s TTL). Memoized `get_user_profile(user)` per request (`profile.user = user`, cleared on `UserProfile`/`HouseMaster` save/delete). `header_context` short-circuits shell-only queries on non-boosted HTMX partials while retaining permission flags. Global search uses `delay:350ms` + `hx-sync="this:replace"`.
  - **Query Collapse & PostgreSQL Indexes (`core/views.py`, `core/models.py`, `core/migrations/0077_performance_indexes.py`):** Collapsed `dashboard_view` `Student` (5→1) and `Exeat` (6→1) counts and `exeat_list_view` chip counts into SQL `aggregate()` queries; skipped unused `houses`/chip queries on `request.htmx` in `exeat_list_view` and unused dropdown `filter_options` on `HX-Request` in `student_registry_view`. Added 7 portable B-tree/partial indexes on `Student`, `Exeat`, `ExeatMovement`, and `DisciplinaryRecord` (apply via `migrateschema` per tenant schema).
  - **Low-Bandwidth Photos & PWA Shell (`core/services/media_optimization.py`, `core/models.py`, `core/views.py`, avatar templates, `static/favicons/favicon.ico`):** Auto-transposes and downscales newly uploaded student portraits to max `800×800` progressive JPEG (or optimized PNG when alpha present) in `Student.save()`. `student_photo_view` preserves `@never_cache` (`no-store`) privacy headers and supports `?size=thumb` (`160×160` Redis-cached JPEG) with `loading="lazy" decoding="async"` on list/search avatars. `pwa_service_worker_view` (`shs-boarding-pwa-v2`) pre-caches core fingerprinted static shell assets. Shrunk `favicon.ico` from 102.7 KB to 6.8 KB.
  - **Non-Blocking Eager SMS & VPS Docs (`schoolsystem/settings/base.py`, `core/services/sms.py`, `core/tasks.py`, `README.md` §10):** Added opt-in `SMS_DEFER_DISPATCH_IN_EAGER_MODE` (default `False`; set `True` in VPS `.env`) so web requests in eager+cron mode leave `SMSDelivery` rows `QUEUED` for cron while `dispatch_queued_sms_deliveries` passes `force_immediate=True`. Updated `README.md` §10 with Nginx gzip/`http2`/`proxy_buffering`/1y immutable `/static/`, Gunicorn `gthread`, and PostgreSQL 16 SSD + optional `pg_trgm` tuning.
  - **Verification:** `manage.py check` (0 issues), `makemigrations --check --dry-run core` (clean), `npm run test:js` (25/25), isolated `perf_core_settings` (`core.test_performance_optimizations` 17/17 OK; Batch 1–4 regression suites green except 3 verified pre-existing `HEAD` failures unrelated to these changes), and isolated `perf_tenancy_settings` (`tenancy.test_tenants` + `tenancy.test_cache_performance` 36/36 OK with migration `0077`).

## Pilot Audit Resolutions & SHS Operational Features (2026-11-17)

- **Audit Issue Resolutions:**
  - `P-31`: Added colon-namespaced `htmx:after:settle` listeners and mutation observers in `static/js/exeat_approvals.js` to ensure bulk approval buttons and count badges synchronize on both standard and colon-namespaced HTMX events. Unit tested in `static/js/exeat_approvals.test.mjs` (all 21 JS tests passing).
  - `P-05`: Automated scheduled database backup task `backup_active_tenants` registered in `core/tasks.py`, periodic job runner `core/management/commands/run_periodic_job.py` (`backup-active-tenants`), and `CELERY_BEAT_SCHEDULE` with failure alerts (`SYSTEM_ALERT` notifications for Superusers and Admins).
  - `P-24`: Implemented 30-second Redis caching for `header_context` badge counts and queries (`header_alerts:{schema}:{user_id}`) in `core/context_processors.py`, alongside cache invalidation helper `invalidate_header_context_cache(user_id=None)`.
  - `P-49`: Visible amber alert banner displayed on exeat detail (`templates/core/exeats/detail.html`) when pending exeat has no active online guardian consent link or token has expired, with direct CTA to call guardian.
- **7 Practical Features for Ghanaian Senior High Schools:**
  1. **Phone-Call / Verbal Guardian Consent:** Housemasters/Admins can record direct telephone consent for exeats via `core/services/guardian_decisions.py:record_guardian_phone_decision` and `exeat_record_guardian_decision_view` (`/exeats/<pk>/guardian-decision/`). Stamps `Exeat.guardian_decision_channel = PHONE_CALL`, snapshot of recording officer, logs `AuditEvent` with `Action.GUARDIAN_DECISION_RECORDED`, invalidates online token, and sends staff notification.
  2. **Printable Roll-Call Muster Sheet:** `/operations/roll-call/print-sheet/?house=<id>` (`roll_call_print_sheet_view`) generates an A4 printable roster grouped by dormitory and room for power-outage (dumsor) roll calls and physical night lights-out inspections. Boarders on approved active exeats are pre-highlighted in green with pass reference numbers to prevent false-alarm search parties.
  3. **Printable Gate Transit & Movement Handover Sheet:** `/operations/gate/print-sheet/` (`gate_print_sheet_view`) generates an A4 landscape transit manifest listing all students currently off-campus, expected returns, and departure officers for security guard shift changes.
  4. **Gate Visitor Register & Visiting-Day Entry/Exit Log:** Added `GateVisitorLog` model (`core/models.py`) with admin registration and views `/operations/gate/visitors/`, `/operations/gate/visitors/<pk>/checkout/`, and `/operations/gate/visitors/print/`. Tracks visitor name, phone, Ghana Card ID, relationship (Parent, Vendor, etc.), purpose, student/host visited, badge number, and gate post with 1-click exit checkout and printable physical logbook.
  5. **CSSPS Placement List Import Support:** Extended `core/services/student_import.py` with Ghanaian CSSPS column aliases (`beceindexno`, `candidatename`, `boardingstatus`, `placementstatus`, `course`, `sex`), flexible value resolution (`m/f`, `boarder/day`), and optional `auto_admission_from_index=True` checkbox on `/students/import/` (`templates/core/students/import.html`) for new Form 1 enrollments without prior admission numbers.
  6. **Daily Morning Boarding Digest:** `core/services/daily_digest.py:generate_daily_boarding_digest` compiles daily boarding metrics (total boarders, off-campus, overdue, pending exeats, unplaced students, roll-call follow-ups) into notifications for Housemasters (house-scoped) and Senior Housemasters/Admins (school-wide). Executed via Celery task `send_daily_boarding_digest` and CLI `run_periodic_job send-daily-boarding-digest`.
  7. **Progressive Web App (PWA) Manifest:** `/manifest.webmanifest` (`pwa_manifest_view`) provides a dynamic web app manifest tailored to the school's configured name and brand color, with `<link rel="manifest">` and mobile meta tags added to `templates/base.html` for home-screen installation on Android and iOS.
- **Verification:** All 9 tests in `core.test_pilot_features_and_fixes` passed against an isolated test database (`Ran 9 tests in 39.158s - OK`). All 21 JS tests in `npm run test:js` passed. Tailwind CSS bundle compiled cleanly (`npm run build`). `manage.py check` confirmed 0 issues.
- **Conduct Filter Pill Highlighting & Reports Template Tag Resolutions (2026-11-18):**
  - **Conduct Quick Scope Toggle (`templates/core/conduct/list.html`):** Connected `Current Term` and `All Time` pills to Alpine.js state (`activePeriod`) with dynamic `:class` bindings and dark mode parity. Clicking either button immediately toggles the active highlight without waiting for an HTMX round-trip, staying synchronized with `#filter_period`.
  - **Reports Filter Interpolation Bug (`templates/core/reports/partials/report_filter_fields.html`):** Fixed multi-line `{{\n field.label }}` variable tag syntax. Django's default `tag_re` regex does not match newlines inside `{{ ... }}`, which previously caused literal `{{ field.label }}` to be printed above filter inputs.
  - **Report Navigation Spacing (`templates/core/reports/partials/report_nav.html`):** Ensured standard spacing across all `{% if active_report == '...' %}` comparison tags.
  - **Reports Table Card Spacing & Dark Mode Parity:** Added `{% if not forloop.first %} mt-4{% endif %}` and `space-y-4` across `boarding_kpi_results.html`, `boarding_kpi.html`, `boarding_demographics_results.html`, and `config_audit_results.html` so consecutive report breakdown tables render as distinct cards with 16px gaps instead of flushing together.
  - **Awaiting Lists Suppressed from Occupancy Report:** Suppressed redundant unassigned student lists (`Awaiting a room`, `Awaiting a bed`, `Awaiting a dormitory`) from the report attention section (`visible_attention` in `core/views.py:_reports_context`, `report_results.html`, and `print.html`). Operational student assignment workflows remain centered in Houses & Dorms (`/houses/<pk>/roster/`), preventing unpaginated lists of hundreds of students from cluttering institutional reports while preserving structural alerts (`Over capacity`, `Beds unrecorded`).
  - **Verification:** Django `manage.py check` confirmed 0 issues. All 21 JS tests passed (`npm run test:js`). CSS compiled cleanly with `npm run build`. Verified template rendering test confirms proper label interpolation without raw tags.
- **Guardian Consent & Exeat Workflow Fixes — Phase 1 (2026-11-18):**
  - **Retained Online Token Digest (`core/services/guardian_decisions.py:record_guardian_decision`):** Retains `guardian_decision_token_hash` (clearing only `guardian_decision_expires_at`) when a guardian answers via online SMS link so revisiting the link reports `LINK_ANSWERED` (HTTP `410`) while `guardian_decision` continues blocking replay. Verbal phone logging (`record_guardian_phone_decision`) still clears `guardian_decision_token_hash` to invalidate active SMS links.
  - **15-Minute Default Departure Buffer (`core/forms.py:ExeatRequestForm`):** Pre-fills `expected_departure` with `now + 15 minutes` (clamped inside `EXEAT_ALLOWED_START_HOUR..EXEAT_ALLOWED_END_HOUR`) so standard form-fill time does not push the default departure into the past and skip generating guardian consent links.
  - **Register Table & Gate Consent Visibility (`templates/core/exeats/partials/exeat_table.html`, `guardian_answer.html`, `gate_verification_card.html`):** Added inline `approval_remarks` rejection prompt inside the register table's 3-dots dropdown (`Reject Request`) so rejections submit the required reason instead of failing back to detail. Added dark-mode-ready `guardian_answer.html` (`compact=True`) pills to Pending/answered table rows and guardian consent / override badges to `gate_verification_card.html`.
  - **Verification:** `manage.py check` (0 issues), `npm run build`, `npm run test:js` (25/25), and 59 focused tests across `core.api.tests.test_guardian_decisions`, `core.test_exeat_night_window`, `core.test_gate_operations`, `core.tests.DashboardViewTests`, `core.test_pilot_features_and_fixes.PilotFeaturesAndFixesTests.test_record_guardian_phone_decision_service`, and `core.test_guardian_exeat_decision` (`GuardianDecisionLinkTests`, `GuardianDecisionPageTests`, `GuardianRejectionApprovalBlockTests`, `test_the_exeat_register_table_shows_guardian_consent_and_inline_reject_remarks`) passed against `shs_scratch7_settings`.

- **Guardian Consent & Exeat Workflow Fixes — Phases 2, 3, & 4 (2026-11-19):**
  - **Phase 2 (Policy Enforcement, Audited Decision Override & Link Reissuance):**
    - Enforced `ExeatCategory.guardian_consent_required` across `core/services/exeat_policy.py:evaluate_exeat_policy` (`missing_guardian_consent`), `core/services/exeat_workflow.py:approve_exeat`, `core/views.py:exeat_bulk_approve_view`, `core/api/views/exeats.py:approve_exeat`, and `bulk_approve_exeats`, retaining `approve_with_override` as audited emergency bypass.
    - Allowed `ADMIN` and `SENIOR_HOUSEMASTER` to supersede verbal phone decisions via `record_guardian_phone_decision(allow_update=True)` with mandatory call notes, audit snapshots (`guardian_decision_recorded_by_name_snapshot`), and `AuditEvent.Action.GUARDIAN_DECISION_RECORDED`.
    - Implemented `core/services/guardian_decisions.py:reissue_guardian_decision_link` and `exeat_reissue_guardian_link_view` (`POST /exeats/<pk>/reissue-guardian-link/`) with unique `reissue:` dedupe key for unreachable guardians.
    - Updated `reschedule_exeat` to refresh pending unexpired token expiration against the updated departure window (`min(departure, now + 48h)`).
    - Surfaced pre-departure cancellation guidance for approved passes on `templates/core/exeats/detail.html`.
  - **Phase 3 (SMS Dispatch Truthfulness, Fallback Link & Cancellation Notice):**
    - Added `SMSDelivery.EventType.CANCELLED` to `core/models.py` (`0076_alter_smsdelivery_event_type.py`), `core/services/sms.py` (`guardian_messages`, `event_messages`), dispatched on `core/services/exeat_workflow.py:cancel_exeat`.
    - Updated `core/services/sms.py:enqueue_secondary_guardian_fallback` to retain the consent link while the exeat is pending and unanswered (stripping only if already answered or expired).
    - Updated `core/views.py:exeat_detail_view` and `templates/core/exeats/detail.html` to display honest SMS delivery state (`sent`/`delivered`, `queued`, `failed` with last error) and secondary guardian fallback trace instead of misleading "Decision link sent to...".
    - Updated badge title in `templates/core/exeats/partials/guardian_answer.html` to "Online consent pending for ...".
  - **Phase 4 (Emergency Night-Window Step 1 Creation & Audit Polish):**
    - Allowed Emergency and Medical exeat passes (and categories with `allows_restricted_override=True`) to be drafted in Step 1 (`status == Exeat.Status.PENDING`) outside the standard 05:00-18:00 window in `core/models.py:Exeat.clean()`.
    - Maintained strict enforcement on ordinary approval (`Exeat.clean()` rejects approved passes scheduled outside 05:00-18:00 unless `is_emergency_override=True`; `approve_exeat` blocks Emergency passes from ordinary approval; gate departure blocks departure outside window without emergency override).
    - Updated `core/forms.py:ExeatRequestForm` help text to clarify that emergency and medical passes may be drafted outside the daytime window for emergency review.
    - Verified full emergency override workflow and 24-hour post-hoc review queue (`core/views.py:exeat_review_queue_view`, `exeat_review_decision_view`, `core/services/exeat_workflow.py:decide_exeat_review`).
  - **Verification:** All 70 tests in `core.test_guardian_exeat_decision`, 11 in `core.test_exeat_night_window`, 35 in `core.test_exeat_policy` + `core.test_exeat_lifecycle` + `core.test_gate_operations` + `core.api.tests.test_guardian_decisions`, 6 in `core.test_full_p1.EmergencyOverrideTests`, 26 in `core.api.tests.test_exeats`, 25/25 JS tests (`npm run test:js`), and Django system check (`python manage.py check`) passed cleanly.
- **Multistep Transitional Student Registration Form & Performance Optimization (2026-11-18):**
  - **Stitch Design System & Multistep Wizard:** Redesigned `templates/core/students/registration_form.html` based on Stitch MCP and the institutional design system (`#0F294A` navy, `#0D9488` teal, `#F8FAFC` slate canvas) into an accessible, animated 3-step wizard with Alpine.js:
    - **Step 1 (Student Identity & Bio):** Admission No, GES Index No, Full Legal Name, Gender, Date of Birth, and Passport Portrait upload card with instant client-side preview frame.
    - **Step 2 (Academics & Placement):** Academic Programme, Class Group, and Residency toggle (Boarder vs Day Student). When Day Student is selected, boarding fields collapse with clear notice; when Boarder, full cascading placement hierarchy (`House → Dormitory → Room → Bed`) operates with live bunk indicators.
    - **Step 3 (Guardians & Review):** Primary and Secondary Guardian fields with debounced phone lookup and 1-click Link Guardian card, followed by an interactive Enrollment Verification Summary card before submission.
    - **Progress & Transitions:** Top stepper navigation bar with step numbers, completion checkmarks, error badges, smooth transitions, and auto-jump to the earliest step with validation errors on server reload.
    - **Step Locking & Non-Focusable Error Elimination (2026-11-19):** Added strict sequential step locking (`canAccessStep`, `step1Complete`, `step2Complete`) so users cannot jump ahead to Step 2 or 3 without fulfilling required inputs first. Added `novalidate` to the form alongside pre-submit validation (`onFormSubmit`) to eliminate browser `An invalid form control is not focusable` console errors when hidden panels contain unpopulated inputs, seamlessly switching to the first invalid step and focusing the field.
  - **Save Lag & Bottleneck Elimination (>10s Latency Solved):**
    - **Redirect N+1 Query Elimination:** Fixed `core/views.py:student_registry_view` by adding `.select_related("house")` to `Dormitory.objects.all()`, `.select_related("dormitory__house")` to `DormitoryRoom.objects.all()`, and `.select_related("programme")` to `ClassGroup.objects.all()`. This stops hundreds of round-trip SQL queries during post-save redirection to the registry table.
    - **Photo Validation Cache:** Added validation memoization to `core/models.py:validate_student_photo` (`_is_photo_validated = True`), preventing PIL from re-opening, re-decoding, and re-verifying uploaded images 3 times on a single save.
    - **Room Occupancy Query Batching:** Combined occupant counting and occupied bed extraction into a single `values_list` query pass in `core/forms.py` (`StudentRegistrationForm` and `HouseBoardingAssignmentForm`).
    - **Database Index:** Added `db_index=True` to `Guardian.alt_phone_number` (`core/migrations/0075_alter_guardian_alt_phone_number.py`).
    - **Double-Submit Prevention & Instant Feedback:** Added `data-lock-submit` and a submit loading spinner to `registration_form.html`, providing instant visual feedback and preventing duplicate post requests.
  - **Verification:** `python manage.py check` confirmed 0 issues; `npm run test:js` passed (25/25); `npm run build` compiled cleanly; all 57 tests in `core.test_student_registry`, 11 in `core.test_room_allocation`, and 8 in `core.test_student_records` passed against the isolated test database.
- **Guardian Recognition, Cascading Order & Form Simplification (2026-11-18):**
  - **Live Parent/Guardian Recognition:** Extended `student_registration_options_view` (`type="guardian_lookup"`) to match existing guardians by normalized phone number, returning existing guardian details and enrolled dependents. Added debounced client lookup and inline "Recognized Guardian" card in `templates/core/students/registration_form.html` with a 1-click "Link Guardian" button that binds `existing_guardian_id` / `existing_secondary_guardian_id` without name conflict validation errors. Guarded against assigning the same guardian as both primary and secondary on the same student.
  - **Strict Cascading Placement Hierarchy:** Enforced `Programme → Class Group`, `House → Dormitory`, `Dormitory → Room`, and `Room → Bed Number` in `StudentRegistrationForm` and `registration_form.html`. Dependent fields initialize empty and disabled until their respective parent is selected; `student_registration_options_view` (`type="beds"`) returns vacant bed slots formatted via `format_bed_label` for the chosen room, and `bed_number` is persisted directly upon registration/edit.
  - **Redundant Status Field Removed:** Removed `status` from `StudentRegistrationForm`; new students default to `Enrolled` (`Student.EnrollmentStatus.ENROLLED`) and existing student enrollment statuses are preserved across edits.
  - **Verification:** `manage.py check` reported 0 issues; `npm run test:js` passed (25/25); `npm run build` compiled cleanly; all 57 tests in `core.test_student_registry` passed against the isolated test database.
- **Pilot Hardening, Security Fixes & Operational Improvements (2026-11-18):**
  - **Backup & Digest Semantics:** `backup_active_tenants` (`core/tasks.py`) now invokes `tenant_backup` with `schema=...` and creates failure `StaffNotification` alerts inside each tenant's schema context. `core/services/daily_digest.py` and `core/views.py:gate_print_sheet_view` restrict "currently out / overdue" counts to physically departed passes (`movement__actual_departure__isnull=False` / `reconciliation__outcome=STUDENT_OUT`) while tracking approved passes awaiting departure separately (`1B. Approved Passes Awaiting Gate Departure` in `templates/core/operations/gate_print_sheet.html`).
  - **Cache Invalidation & Guardian Phone Templates:** Wired `invalidate_header_context_cache` across `core/context_processors.py`, `core/services/guardian_decisions.py`, and `core/views.py` (notification reads, exeat actions/bulk approve/phone consent, gate terminal movements, and room/bed placement). Fixed `detail.html` phone input field name (`phone_number`), removed nonexistent `Student.parent_phone`/`emergency_contact` template lookups across `detail.html`, `approvals_hub.html`, and `student_search_results.html` (using `guardian` and `secondary_guardian` safely), and added inline phone consent drawers to `approvals_hub.html`.
  - **Security, CSV & Gate Visitor Enhancements:** Enforced `_is_gate_visitor_authorized` and `_safe_next_url` open-redirect validation across all gate visitor and phone-consent endpoints; added CSV formula injection sanitization (`_sanitize_csv_cell`) and `AuditEvent.Action.EXPORT` logging to `conduct_export_view`; kept unchecked-out overnight visitors visible across day boundaries with `Overnight` / `Overstay` badges, bulk checkout (`/operations/gate/visitors/bulk-checkout/`), and `?mode=visitor` HTMX student autocomplete with guardian auto-fill.
  - **One-Step Room + Auto-Bunk & PWA Offline Readiness:** Added default-on `auto_allocate_beds` sequential bunk assignment in `house_bulk_room_assignment_view` / `bulk_room_modal.html`, generated `192x192` and `512x512` PWA icons (`static/favicons/android-chrome-*.png`), and added `/sw.js` (`pwa_service_worker_view`, registered in `templates/base.html`).
  - **Verification:** `manage.py check` reported 0 issues; `npm run test:js` passed (21/21); `npm run build` compiled cleanly; `manage.py test core.test_pilot_features_and_fixes core.test_exeat_approvals_hub_roles --settings=shs_scratch7_settings --noinput` passed (`Ran 46 tests in 160.290s - OK`).

## Boarding Placement & Double Bed (Bunk) Convention

- **Double-Bed Bunk Mapping (`core/services/occupancy.py`):** Senior High School dormitories
  predominantly use double-decker (bunk) beds. `format_bed_label(bed_number, room_capacity=None, include_slot=False)`
  maps 1-based slot numbers to physical bunks:
  - Odd slot numbers: Upper bunks (`Bed 1 · Upper`, `Bed 2 · Upper`, etc.)
  - Even slot numbers: Lower bunks (`Bed 1 · Lower`, `Bed 2 · Lower`, etc.)
  - Odd capacity boundary slot: Single bed (`Bed X · Single`)
- **Student Model Integration (`core/models.py`):** `Student.bed_label` property formats bunk placement
  cleanly and handles fallback safely.
- **House Boarding Assignment Form (`core/forms.py`):** `HouseBoardingAssignmentForm` lists available
  double-bed bunk slots with human-friendly descriptions (e.g. `Bed 1 · Upper (Slot 1)`).
- **HTMX Dynamic Assignment (`templates/core/students/partials/placement_form_fields.html`):** Selecting
  a dormitory or room triggers a targeted HTMX reload of `#placement-form-fields`, dynamically repopulating
  available rooms and vacant bunk slots without full page refreshes.
- **Housemaster Real-time Placement Alerts (`core/context_processors.py`):** `header_context` computes
  active boarders awaiting dormitory, room, and bed assignments within staff jurisdiction. If `unassigned_placement_count > 0`,
  a `"placement"` category notification is pushed to the top command bar, and a quick-chip appears in
  `templates/components/header_notifications.html` linking directly to `/students/house/?placement=unplaced`.
- **House Roster (`core/views.py`, `templates/core/students/house_roster.html`):** Roster supports
  status filtering (`all`, `needs_dorm`, `needs_room`, `needs_bed`, `unplaced`, `placed`, `day`) with live
  count badges, multi-house switching for administrators, and direct "Assign Placement" action links.
- **Reporting Suite Architecture (`core/services/reports.py`, `templates/core/reports/`):**
  - 17 detailed operational reports grouped into 5 functional categories: Housing & Beds, Roll Call & Attendance,
    Exeats & Movement, Conduct & Welfare, Staff & System Hygiene.
  - Regular Housemasters are limited to Housing & Beds, Roll Call & Attendance, Exeats & Movement,
    Conduct & Welfare, and SMS Usage. Staff & System Hygiene, Termly KPI, and Demographics remain
    unavailable to Housemasters across browser, API, export, and scheduled-report delivery paths.
  - Interactive Categorized Report Directory Hub in `dashboard.html` with category tabs and fast report switching.
  - Executive verdict banners (`report.verdict`) rendered across all reports to provide instant answers before tabular review.
  - Actionable attention drill-downs link directly to `/students/house/<pk>/placement/` for unassigned boarders.
  - Full dark mode contrast parity (`dark:*`) across all report templates.
- **Verified 2026-11-17:** All 45 tests in `core.test_advanced_reports` and 14 tests in `core.test_staff_dashboards`
  and `core.tests.DashboardViewTests` passed against an isolated test database. `npm run build` rebuilt the Tailwind CSS bundle,
  and `manage.py check` reported 0 issues.
- **Housing & Boarding Roster Redesign & Simplification (2026-11-17):**
  - **Houses & Dorms Consolidation:** Enrolled house rosters are placed under `/houses/<house_pk>/roster/` (`core:house_roster`) with breadcrumbs (`Houses & Dorms › [House Name] › Boarding Roster`). Admin and Senior Housemaster can view and switch between all houses; Housemasters see only their assigned house in the sidebar and view.
  - **Modal-Based Placement & Bunk Map:** Single-student placement and room bunk allocations render in interactive HTMX modals (`#placement-modal-content`) with clean full-page fallbacks. Supports "Vacate bed" and "Vacate room" actions with two-phase bed swapping in `allocate_room_beds` to prevent unique constraint collisions.
  - **Bulk Room Assignment:** Housemasters can select multiple boarders via checkboxes and bulk assign them to a dormitory room in a single step with validation against room capacity and gender matching. Selection is managed by Alpine.js scoped across table elements with `getPageCheckboxes()`, `:checked="isAllOnPageSelected()"`, and `toggleAllOnPage()`, ensuring header bulk select and "Clear selection" stay synchronized across HTMX swaps and filter states.
  - **Audit Logging:** Every placement modification (single placement, bulk room assignment, bed slot allocation, vacate) logs an `AuditEvent` with `target_type="StudentPlacement"` and full before/after state snapshots without schema alterations.
  - **Bunk Chart & Notice Board Export:** `/houses/<house_pk>/bunk-chart/` generates printable double-decker bunk charts and CSV exports for dormitory notice boards.
  - **Housing Dashboard Simplification:**
    - Campus Dashboard (`/`): Dorm occupancy card accurately distinguishes boarders placed in beds from those awaiting room/bed placement (`{{ housed_boarders }} of {{ total_capacity }} beds occupied ({{ unassigned_placement_count }} need placement)`).
    - Houses & Dorms Overview (`/houses/`): Removed duplicate warning alert; each house card provides a concise 4-metric health summary with a direct `Boarding Roster & Bunks →` CTA, removing cluttered room-by-room drawer listings.
    - House Roster Workspace (`/houses/<pk>/roster/`): Removed redundant 6-card stat bar, simplified status tabs into 4 primary views (`Needs Placement`, `Fully Placed`, `All Students`, `Day Students`) with targeted sub-filter chips, made the Room Occupancy & Bunk Allocation strip collapsible via Alpine.js, and consolidated student details into a streamlined 3-column table.
- **Gender-Segregated Split Bulk Placement, Form-Mix Quotas & Auto-Placement (2026-11-18):**
  - **Split-Gender Bulk Room Assignment (`core/views.py:house_bulk_room_assignment_view`, `core/forms.py:BulkRoomAssignmentForm`, `templates/core/students/partials/bulk_room_modal.html`):** When both Male and Female boarders are selected on the House Roster, the modal splits into gender-locked Boys (`male-*`, Boys Dormitories only) and Girls (`female-*`, Girls Dormitories only) panels so both groups are placed cleanly into their respective dormitories and rooms in one atomic submission. Quick selection buttons (`Select Boys on Page`, `Select Girls on Page`) are provided in the Quick Select bar of `house_roster_workspace.html` (duplicate `Only Boys` / `Only Girls` buttons removed from the active selection toolbar).
  - **Configurable Room Form-Mix Quotas (`core/models.py:Dormitory`, migration `0074_dormitory_form_quotas.py`, `core/forms.py:DormitoryForm`):** Added per-room form target fields (`form3_per_room`, `form2_per_room`, `form1_per_room`, defaults `2/2/4`), `strict_form_quota`, and `bunk_pairing_strategy` (`senior_lower` vs `sequential`) on `Dormitory`. Live `F3 / F2 / F1` form counts appear on room cards and room selection dropdowns.
  - **Automatic Boarding Placement Engine (`core/services/placement.py:plan_auto_placement` / `execute_auto_placement`, `core/views.py:house_auto_placement_view`, `/houses/<house_pk>/roster/auto-place/`):** Provides dry-run room-by-room preview and atomic execution that strictly enforces gender matching, balances Form 3 / Form 2 / Form 1 room quotas (with proportional scaling for smaller rooms, programme interleaving, and optional flexible overflow), pairs Seniors (Form 3/2) on Lower bunks and Juniors (Form 1) on Upper bunks when configured, and logs `AuditEvent` placement snapshots.
  - **Verification:** `manage.py check` and `makemigrations --check --dry-run core` passed; `npm run build` and `npm run test:js` (21/21) passed; all 15 tests in `core.test_house_roster_placement` and `core.test_pilot_features_and_fixes.PilotFeaturesAndFixesTests.test_bulk_room_assignment_auto_allocates_bunk_beds` passed against the isolated `shs_scratch7_settings` database.

- **Conduct & Disciplinary Register Redesign (2026-11-17):**
  - **Toolbar & Actions:** Fixed the double plus CTA to `+ Record Incident`. Added 1-click `Export CSV` endpoint (`/conduct/export/` / `core:conduct_export`) that streams filtered records honoring all active search, severity, status, source, house, and period filters.
  - **Interactive KPI Tiles:** Converted top 4 stats cards (`Active Incidents`, `Critical Infractions`, `Major Offenses`, `Minor Infractions`) into 1-click filter toggles with ring/border active state styling and instant HTMX reload.
  - **Pending Teacher Referrals Banner:** Automatically surfaces pending classroom observations from teachers (`TeacherIncidentReport.Status.PENDING`) for eligible reviewers with a direct jump to the review queue.
  - **Repeat Offender Indicators:** Annotates students with active infractions in the period scope with a `{{ count }}x in term` badge in the table and surfaces their prior disciplinary history in the detail drawer.
  - **Source Attribution & Origins:** Added incident origin pills (`Roll Call`, `Teacher Referral`, `Direct Log`) in the table and expanded the slide-over detail drawer with teacher referral notes and prior infractions.
  - **In-Page Incident Creation Modal:** Added an Alpine/HTMX modal (`templates/core/conduct/partials/incident_modal_body.html`) for fast incident logging without leaving the register, preserving `/conduct/new/` as a full-page fallback.
  - **Verified 2026-11-17:** All 17 tests in `core.tests.ConductViewTests` passed. `manage.py check` reported 0 issues, and `npm run build` rebuilt the Tailwind CSS bundle.

## Dashboard presentation

- `templates/core/index.html` renders the administrator/housemaster dashboard from
  `core.views.dashboard_view`; keep the existing metrics and access-scoped values.
- `core.views.dashboard_view` renders Teacher and assigned House Tutor workspaces
  separately. Teachers have a read-only active-student lookup and their own incident
  reports; existing exeats remain scoped by `filter_exeats_for_user()`. The Teacher
  workspace does not grant full student records, student editing, exeat creation,
  approval, gate actions, or access to other staff members' conduct reports.
- `core.services.teacher_lookup.lookup_teacher_students` provides read-only active student
  lookup for teachers. It supports an optional `at=` datetime parameter to check pass
  status at a specific moment in the last 7 days (bounded by active term start; future
  times rejected). Guardian contact details are excluded from all teacher results and
  global search; only the student's assigned housemaster contact is returned.
- When a student has no valid approved pass at the checked time (or current time), a
  one-click "Report absence" button appears in the teacher student lookup results.
  "Report absence" and "Record incident" load the preselected form into a compact native
  dialog anchored to the clicked action (or centered when the modal preference/mobile
  viewport requires it); absence retains `category=absent`. Validation stays in the dialog,
  successful submission preserves the existing incident-detail destination, and the
  full-page `/teacher/incidents/new/` route remains available.
  The seeded minor conduct category is "Absent from class" (`code="absent"`).
  Migration `0072_seed_absent_from_class_conduct_category` idempotently provisions this
  category with default action if not already present.
- **Verified 2026-11-27:** `core.test_teacher_workspace.TeacherLookupTests` (32 tests) passed with
  `--settings=schoolsystem.settings.test --keepdb`; `manage.py check` reported no issues;
  `npm run test:js` passed (49/49); Tailwind built successfully to a temporary output so the
  existing generated `static/css/output.css` worktree change remained untouched.
- `core.views.student_photo_view` restricts Gate Officers to `active_students()`, matching
  Teacher photo authorization and returning 404 for completed students.
- **Verified 2026-11-17:** `core.test_teacher_workspace` (28 tests), `core.test_teacher_conduct`
  (43 tests), `core.test_gate_operations` (9 tests), `core.test_teacher_report_views` (14 tests),
  and `core.test_role_authorization.StudentPhotoAuthorizationTests` (5 tests) passed against
  an isolated test database. `npm run build` rebuilt the Tailwind CSS bundle, and `manage.py check`
  reported 0 issues.
- **Redesign Notes (2026-11-17):** Redesigned the Teacher and Gate Officer workspaces
  using the Stitch `Prefect Sentinel` high-contrast design tokens and layouts.
  - Teacher Workspace: Upgraded `templates/core/staff_dashboard.html`, `templates/core/teachers/student_lookup.html`,
    and `templates/core/teachers/partials/student_results.html` with modern bento metrics, semantic incident report
    cards, quick-action chips, and housemaster contact speed-dials.
  - Gate Officer Workspace: Added unified navigation header `templates/core/operations/partials/gate_header_nav.html`
    (with active duty badge and live occupancy indicator), updated `templates/core/operations/gate.html`,
    `templates/core/operations/gate_dashboard.html`, `templates/core/operations/gate_find_student.html`,
    `templates/core/operations/partials/gate_terminal_body.html`, and
    `templates/core/operations/partials/gate_verification_card.html`.
  - Maintained all strict role boundaries, HTMX triggers, and Alpine.js scanner integration. Tested clean with 87 tests passing.
  - Unified Global Search De-Duplication:
    - Suppressed redundant top command-bar search (`templates/base.html`) on dedicated search/scanner views (`gate_find_student`, `gate_security`, `teacher_student_lookup`) via `hide_global_search` context flag and resolver check so two search boxes never appear on the same screen.
    - Upgraded Global Search results (`templates/components/search_results.html`) with role-aware action cards:
      - Gate Officers: Student photo, live campus movement status (`Currently Out` vs. `Boarder On Campus`), Housemaster phone speed-dial, and Emergency Guardian contact speed-dial.
      - Teachers: Student photo, live pass validity status badge (`Out on exeat`, `No current pass`, etc.), Housemaster phone speed-dial, direct 1-click `Report absence` button, and timeline drill-down link without guardian details.
    - Verified clean with `core.test_gate_operations` (10 tests) and `core.test_teacher_workspace` (28 tests) passing.
- `core.views.house_student_roster_view` lists active students only in the
  Housemaster/House Tutor's assigned house. House Tutors can open those scoped
  student records, while the school-wide student registry remains management-only.
- Search and status filters refresh `templates/core/partials/dashboard_table.html`
  with HTMX. It includes the shared `templates/core/exeats/partials/exeat_table.html`,
  also used by the full exeat register; preserve workflow actions and permission
  conditions when changing presentation.
- Theme mode is class-based (`html.dark`); verify explicit light/dark contrast for
  dashboard surfaces and controls. Rebuild generated Tailwind CSS with `npm run build`.
- Focused dashboard coverage is `core.tests.DashboardViewTests`; follow `task_plan.md`
  §6–7 and use a unique test-database name before running it.
- Role-workspace and Tutor scope regressions are in `core.test_staff_dashboards`
  and `core.test_student_records`; run them on the isolated test database too.
- **Verified 2026-11-09:** `core.tests.DashboardViewTests` passed (6 tests) using
  an isolated test database; `npm run build` rebuilt the Tailwind bundle.

## Configuration hub inventory

- Superadmin-only Django Admin access is separate from the tenant Configuration hub.
- The hub covers academic setup, school structure, people, leave and gate operations,
  SMS, student ID defaults, notification timing, capacity exceptions, disciplinary
  codes, role guidance, and audit history.
- Default conduct categories are tenant data seeded by migration `0060`; existing
  tenant records are preserved and only missing category codes are added.
- The incident creation form and conduct guide read the active `DisciplinaryCode`
  records and surface each category’s default sanction suggestion so the UI stays
  aligned with the configured conduct model instead of hardcoded templates.
- Student ID layout/format defaults are stored on `SchoolConfiguration` and are used
  by card and export defaults. Migration `0059` adds the model fields; when the
  configuration form is used for a simple name/contact update, those defaults stay
  optional and preserve the existing singleton values instead of forcing a full
  resubmission of the card layout and file-format choices.
- `STUDENT_ID_LAYOUT_CHOICES` in `core/models.py` owns available layouts used by the
  school default and API; `templates/core/students/id_card.html` renders the preview,
  while `core/services/student_id_images.py` renders matching bulk-export images.
  Add new styles to both renderers and preserve CR80 dimensions and QR behavior.
- **Verified 2026-11-11:** the focused student-card, export API, and card metadata
  tests passed (25 tests) against an isolated PostgreSQL test database. Django's
  system check and `makemigrations --check --dry-run core` completed; the check
  reports the existing disabled-background-jobs warning.
- Notification timing uses the existing singleton `OperationalSettings`; dormitory
  exceptions reuse `DormitoryCapacityException`; conduct categories use
  `DisciplinaryCode`; staff role text remains a visible plain-language role guide
  until permission descriptions are formalized.
- Roll-call corrections navigation belongs beside “New Roll Call” on the
  `templates/core/operations/roll_call.html` page, not in the sidebar. Its
  `can_manage_roll_call_corrections` context flag is limited to Admin,
  Senior Housemaster, and superuser roles; retain separate existing endpoint
  authorization and disputes visibility.
- `templates/base.html` groups Dispute Cases and Late Returns directly under
  “Exeats & Movement”; each link retains its separate `can_view_disputes` or
  `can_view_late_returns` visibility and route.
- Dispute creation is available in a native dialog from
  `templates/core/operations/disputes.html`; the direct
  `core:dispute_create` route remains available. The shared dispute form partial
  provides name/admission-number filtering;
  `core:dispute_roll_call_entries` and `core:dispute_exeats` return only
  house-authorized records for the selected active student. The selected
  category controls the visible primary evidence selector, and an explicit
  supporting-record checkbox reveals the other selector (or both for "Other").
  Keep the form querysets and cross-student validation aligned with these
  endpoints. The inline controller uses the repository's CSP nonce pattern to
  avoid a dev-server static-finder refresh requirement.
  Focused web coverage is in `core.test_full_p1.DisputeWorkflowTests`.

## Working-tree and test cautions

- The working tree is shared and has unrelated uncommitted changes. Check status
  before edits, keep changes scoped, and never revert or overwrite others' work.
- PostgreSQL test databases may be shared by concurrent sessions. Follow the
  isolation guidance in `task_plan.md` §6–7 before running database tests. The
  `shs_scratch5_settings` module referenced during the exeat test attempt was not
  available in this checkout; do not assume it exists.
- `AcademicPeriod.is_current` intentionally avoids a database index in the model
  and migration because PostgreSQL can raise `cannot CREATE INDEX ... pending trigger events`
  when this tenant-migration path creates the index during a multi-schema run.
  The application logic still enforces single active term/semester behavior in the
  model `clean()` and `save()` methods.
- Run the narrowest relevant tests. For exeat create UI coverage, the selector is
  `core.tests.ExeatCreateViewTests` with `schoolsystem.settings.test`; isolate the
  test database before running it where other sessions may be active.

## Background jobs

- The production VPS runs scheduled work through Linux cron, not a Celery worker
  or Beat scheduler. Cron invokes `manage.py run_periodic_job <job-id>` with
  `CELERY_TASK_ALWAYS_EAGER=True`; `BACKGROUND_JOBS_ENABLED=False` keeps Beat
  disabled. The deployment notes list the cron jobs and their cadence above.
- When using Celery's scheduled mode instead of the VPS cron setup, enable
  `BACKGROUND_JOBS_ENABLED=True`, provide Redis, and run exactly one worker and
  one Beat scheduler; multiple Beat schedulers may dispatch duplicate work.
  Windows worker commands use the `solo` pool; see README §8.4.
- `schoolsystem/settings/development.py` explicitly permits a loopback Redis
  broker through `CELERY_ALLOW_LOOPBACK_BROKER`; production settings do not.
- **Verified 2026-11-11:** the development system check passed, all 9 tests in
  `core.test_deployment_checks` passed without database setup, Redis responded to
  PING, and the refreshed worker/Beat started against the local broker.
- **Verified 2026-11-12:** 9 no-database tests across
  `core.test_deployment_checks.BackgroundJobsCheckTests` and
  `core.test_run_periodic_job` passed. `manage.py check` passed with staging eager mode
  and SMS enabled (warning `core.W003`, no `core.E004`); no real SMS or periodic job
  was sent/run during validation.
- **Single-VPS Cron & Eager SMS Mode (2026-11-18):** `core/views.py:set_sms_enabled_view` and
  `core/api/views/configuration.py:sms_configuration` permit enabling SMS when either
  `BACKGROUND_JOBS_ENABLED` or `CELERY_TASK_ALWAYS_EAGER` is `True` (and reject when both are `False`).
  `/etc/cron.d/schoolsystem-tasks` (`README.md` §10.5) must export
  `DJANGO_SETTINGS_MODULE=schoolsystem.settings.production` alongside `CELERY_TASK_ALWAYS_EAGER=True`
  because `manage.py` runs `select_settings()` before `.env` is loaded.
  **Verified 2026-11-18:** `manage.py check` passed (0 issues); 64 of 65 tests across
  `core.test_sms`, `core.api.tests.test_configuration`, `core.test_run_periodic_job`, and
  `core.test_deployment_checks` passed against `shs_scratch7_settings` (1 unrelated pre-existing
  failure in `ExeatSMSTests.test_group_sms_denies_senior_housemaster_without_headmaster_role`).

## Neon production migrations

| File | Existing responsibility / preserve |
| --- | --- |
| `manage.py` | Defaults `migrate_neon` to production settings unless `--settings` is explicitly provided and disables background jobs for that command process because migrations do not need Redis; other command defaults are unchanged. |
| `core/management/commands/migrate_neon.py` | Production-only migration entry point; requires production settings and the Neon profile, rejects pooled Neon hosts, and runs public plus dynamic tenant migrations when tenancy is enabled. |
| `core/test_migrate_neon.py` | Tests settings selection, broker-check isolation, and command guards/tenancy dispatch; migrations are mocked and subprocess checks stop before database access, so tests do not connect to Neon. |

**Verified 2026-11-05:** `.\.venv\Scripts\python.exe .\manage.py test core.test_migrate_neon --settings=schoolsystem.settings.test --noinput` passed (6 tests). `manage.py migrate_neon --help` loads the production defaults without connecting to Neon.

**Verified 2026-11-12:** all nine tests in `core.test_migrate_neon` pass, including that `migrate_neon` runs its validation without a Redis broker while ordinary commands still report `core.E006` for an invalid broker. Production settings still require the complete production environment (including `DJANGO_ADMINS`); no live Neon migration was run.

## Exeat request workflow

| File | Existing responsibility / preserve |
| --- | --- |
| `templates/core/exeats/create.html` | Create-request form, student search/selection, leave details and approval messaging. UI simplified on 2026-11-05 to one column and one “Submit for approval” action. |
| `templates/core/exeats/detail.html` | Exeat review and compact printable pass; retain status-dependent actions, consent/audit details, gate records, and print behavior. Approval policy checks are shown only while pending; the slip presents student, leave-plan, and gate-activity sections in that order. |
| `core/views.py` — `exeat_create_view` | Saves a submitted request as pending, sends request notification, and does not create gate movement at submission. |
| `core/views.py` — `student_search_view` | New-exeat search and preselection expose boarding students only; preserve house scoping. |
| `core/forms.py` — `ExeatRequestForm` | Request fields, boarding-student validation, date-order validation, and server-side coercion to pending. |
| `core/tests.py` — `ExeatCreateViewTests` | Create-page, student search, valid pending submission, and day-student rejection integration coverage. UI assertions updated with the 2026-11-05 simplification. |
| `core/tests.py` — `ExeatCreateViewTests.test_exeat_detail_view` | Confirms detail sections render in student → leave plan → gate activity order. |
| `core/views.py` — `exeat_action_view` | Approval transition; gate movement is created after approval, not when a request is submitted. |

**Workflow invariant:** staff submit requests; the assigned Housemaster/Housemistress
or Senior Housemaster/mistress can approve or reject. A submitted request is not a
valid gate pass; approval is required before gate processing. Do not simplify the UI
by changing authorization, approval, status, notification, or gate-movement behavior.

**Verified 2026-11-05:** `ExeatCreateViewTests` passed (16 tests) against a unique,
isolated test database. `git diff --check` passed for `templates/core/exeats/create.html`
and `core/tests.py`.
**Verified 2026-11-07:** `test_exeat_detail_view` and
`test_rejected_exeat_detail_renders_rejection_reason` passed (2 tests) with the
isolated `shs_scratch7_settings` module.
**Verified 2026-11-08:** academic-policy frontend/API verification found and fixed
a legacy-POST compatibility case in `core/forms.py`: bound requests that submit
`exeat_type` without `category` now resolve the matching active category before
validation. Django check and migration checks are clean; 26 create/night-window
tests and 20 exeat API lifecycle tests pass.

- `core/services/exeat_policy.py` treats term/semester calendar spans as context,
  not restricted periods; explicit instructional, examination, holiday, and
  other-restriction periods still participate in exeat policy evaluation.
  `core.test_exeat_policy` covers a normal term and an overlapping examination
  period.
**Verified 2026-11-11:** the approved, pending, and rejected exeat detail-page
tests passed against an isolated PostgreSQL test database. Issued-pass pages no
longer show pending academic checks; the printable slip uses the current pass
state and a compact student, schedule, gate-log, and signature layout.
**Verified 2026-11-15:** boarding-only search, day-student preselection rejection,
direct day-student POST rejection, existing boarder search, and the Guardian
Communication dark-header rendering passed (5 focused tests) on an isolated
PostgreSQL test database. A broader run found a case-sensitive expectation
mismatch in `test_reconciliation_records_unused_pass_without_gate_events`
(`Movement Reconciliation` vs. the rendered `Movement reconciliation`); the
assertion now matches the existing label. All 32 tests in the exeat-create and
guardian-SMS page classes then passed on an isolated PostgreSQL test database.

## Exeat consent, attribution, and unresolved passes

- Guardian decisions are consent only; they never issue a pass. A rejected guardian
  decision blocks ordinary approval in `Exeat.clean()` and a database check
  constraint, with the documented emergency-override exception.
- Guardian consent remains optional for ordinary approval; no answer does not block
  the Housemaster decision, while a recorded rejection still does. Consent links use
  the verified public HTTPS tenant domain (or a secure public host in single-school
  mode); local/insecure origins do not get a link, and the staff create flow warns
  when a guardian number exists but no public link could be issued.
- `core/services/guardian_decisions.py` locks the Exeat row during answers. The
  token digest remains stored after an answer so the used-link page can report that
  it was answered; `guardian_decision` prevents replay. Decision links go only to
  the primary guardian number; alternate and secondary recipients are directed to
  the primary guardian or school.
- `approve_with_override()` queues the same approved exeat SMS as ordinary approval.
  The shared SMS service sends guardian and assigned housemaster copies, subject to
  SMS enablement, tenant quota, opt-outs, and delivery deduplication.
- `core/services/late_returns.py` and `core/tasks.py` send one in-app
  `EXEAT_REVIEW` notification to the Housemaster when an approved pass is overdue
  without a recorded departure or reconciliation. This is a movement check only:
  it does not open a late-return incident or message guardians until departure is
  confirmed.
- `static/js/form_drafts.js` stores drafts in same-browser local storage; the exeat
  form also saves/restores its Alpine-selected student card and hidden student ID
  together. One draft is kept per form; storage errors show an error toast and keep
  the form dirty. `npm run test:js` covers the draft round trip and storage failure.
  Drafts are not submitted until staff choose Submit.
- Exeat approver and decision-actor name snapshots preserve attribution after
  linked HouseMaster/user deletion. Migration `0052` backfills from historical user
  fields (migration-state user models do not provide model methods) and refuses to
  add the guardian-rejection constraint if invalid approvals need review. The
  method-free fallback is covered by `core.test_exeat_name_snapshot_migration`.
- Exeat categories with a `legacy_exeat_type` are canonical for new requests;
  API requests that submit a conflicting type/category pair are rejected, and
  model validation synchronizes direct model writes. Web and API reconciliation
  both use `core.services.gate_movements.reconcile_exeat()`, which locks the
  Exeat row shared with gate movement transitions before checking for conflicts.
  Rejections use `reject_exeat()` from every review path and emit the dedicated
  `EXEAT_REJECTED` audit action. Focused coverage lives in
  `core.api.tests.test_exeats` and `core.test_full_p1`.
- `templates/core/exeats/approvals_hub.html` keeps bulk checkboxes associated with
  a separate form, never nested around per-card actions. The detail page shows
  decision actor and guardian consent independently of pass status.
- Focused coverage: `core.test_exeat_approvals_hub_roles`,
  `core.test_guardian_exeat_decision`, `core.test_sms`, and
  `core.tests.ExeatCreateViewTests`; run against an isolated test database.
- **Verified 2026-11-06:** the 117-test focused run had one failure from an outdated
  `"Approve"` assertion after guardian wording changed; the updated test passed in
  isolation. The approvals-hub no-nested-forms test passed. `manage.py check`,
  `makemigrations --check --dry-run`, and `git diff --check` passed.
  **Verified 2026-11-11:** 23 focused guardian-link, optional-consent, unresolved
  departure follow-up, and exeat-form tests passed against the isolated
  `shs_scratch7_settings` database. Django's system check and `git diff --check`
  passed; the test run did not send SMS.
- **Verified 2026-11-13:** emergency override approval queues approved SMS outbox
  rows for the guardian and assigned housemaster. Four focused override, recipient,
  and overdue-reminder tests passed against the isolated `shs_scratch7_settings`
  database; the SMS task was mocked, so no provider delivery occurred.
- **Verified 2026-11-19 (Phase 1 & 2 Guardian Consent Workflow):**
  - **Phase 1:** `record_guardian_decision()` retains `guardian_decision_token_hash` on answers to surface HTTP 410 / `LINK_ANSWERED` on reuse; `ExeatRequestForm` default expected departure buffered by 15m; table, approvals hub, and gate verification cards updated with dark-mode contrast.
  - **Phase 2:** Enforced `ExeatCategory.guardian_consent_required` across `evaluate_exeat_policy()` (separate `missing_guardian_consent` key without mutating academic-period rules), `approve_exeat()`, `exeat_bulk_approve_view`, API `approve_exeat`, and API `bulk_approve_exeats`, retaining `approve_with_override()` as the audited emergency bypass; allowed `ADMIN` and `SENIOR_HOUSEMASTER` to supersede verbal decisions via `record_guardian_phone_decision(allow_update=True)` with mandatory call notes and audit snapshots; added `reissue_guardian_decision_link()` and view with unique `reissue:` dedupe key for fresh SMS dispatch; updated `reschedule_exeat()` to refresh pending token expiry against the new departure window; and surfaced pre-departure cancellation guidance for approved passes.
  - Verification: `python manage.py check` (0 issues), `cmd /c "npm run build && npm run test:js"` (25/25 passed), `git diff --check` (clean), and 104 focused tests passed against `--settings=shs_scratch7_settings --keepdb --noinput` across `core.api.tests.test_guardian_decisions`, `core.test_guardian_exeat_decision`, `core.test_exeat_policy`, `core.test_exeat_lifecycle`, `core.test_exeat_approvals_hub_roles`, `core.test_pilot_features_and_fixes`, `core.test_exeat_night_window`, `core.test_gate_operations`, `core.tests.DashboardViewTests`, and `core.api.tests.test_exeats`.

## Exeat night-window enforcement

- `core/services/exeat_times.py` reads each school's allowed hours from
  `SchoolConfiguration` (`D12`); the settings only seed new schools. Settings
  default to 05:00 inclusive through 18:00 exclusive, using `EXEAT_TIME_ZONE`
  (defaulting to `SMS_TIME_ZONE`); documented environment variables are in
  `README.md` §6.6.
- `Exeat.clean()` checks the scheduled departure when a pass is created, unless
  emergency override is active; scheduled returns are not window-restricted. `record_gate_departure()` independently checks the actual departure;
  returns remain unrestricted so late returns can still be recorded.
- `ExeatRequestForm` parses and displays its datetime-local schedule fields in the
  exeat timezone, supplies valid in-window defaults and shows the configured
  schedule window. Bulk approval skips out-of-window requests with an explicit
  message.
- Focused regression tests: `core.test_exeat_night_window`.
- Historical overdue-status and movement-concurrency tests override the allowed
  window to 00:00-24:00 because their fixtures intentionally model already-recorded
  overnight events; the night-window tests exercise the production defaults.
- **Verified 2026-11-06:** 127 focused tests covering night windows, gate movement,
  approvals, guardian decisions, SMS, and exeat creation passed in an isolated
  database. `manage.py check`, `makemigrations --check --dry-run`, and
  `git diff --check` passed; the feature requires no migration.
- **Verified 2026-11-06:** `manage.py test core.test_exeat_name_snapshot_migration
  --settings=schoolsystem.settings.test --noinput` passed (3 tests; `SimpleTestCase`,
  no test database required).

## Gate officer workspaces and focused terminal

- Gate operations are decomposed into three dedicated workspaces with primary sidebar navigation links for Gate Officers:
  1. **Dashboard** (`/operations/gate/dashboard/`, `gate_dashboard`): Station badge, high-signal non-duplicated status metrics (Boarders in Campus, Overdue at Gate alerts, Gate Exit Window open/closed status, Today's personal shift logs), dual live movement queues (Currently Departed and Approved Passes Awaiting Exit with enriched student admission/house context and actionable Log Return / Log Exit controls), and consolidated My Gate Operations audit history with embedded academic year selector and personal exit/return counters. Safe HTTP_REFERER redirect preserves the officer's dashboard position on action submit.
  2. **Scan QR** (`/operations/gate/`, `gate_security`): Streamlined scanning terminal focused exclusively on QR/barcode camera scanning and manual pass/admission number entry with live verification. Free of dashboard metric strips and active movement tables.
  3. **Find Student** (`/operations/gate/students/`, `gate_find_student`): Read-only basic school info lookup (full name, house, dormitory, class group, programme, housemaster/mistress name and phone contact, and campus status: on campus vs. out on exeat). Strictly blocks creating, approving, or rejecting exeats, or logging conduct incidents.
- `GateScanLog` model (`core.models.GateScanLog`, migration `0069_gatescanlog.py`) tracks all scan events (officer, student, exeat, raw query, scan result, gate station). Repeat scans of completed/returned passes or students with no open pass reveal their last exeat and departure/return status via `get_student_last_exeat_summary`.
- `templates/core/operations/partials/gate_terminal_body.html` contains the fast scanner, camera viewfinder, live verification card (`gate_verification_card.html`), and recent session scan tray.
- Header widescreen alignment: Header user menu and quick action cluster uses `ml-auto` in `templates/base.html` so controls dock to the far right on wide displays.
- Header navigation & alerts: `Gate Movement Log` and `Conduct & Logs` links are hidden from Gate Officers in `templates/components/header_notifications.html` and `templates/components/header_user_menu.html`. The top bar `Gate Movement` quick action button has been removed from `templates/base.html` for all roles (including administrators) to keep gate movement actions scoped to the dedicated Gate Officer terminal.
- Sidebar Access Isolation (2026-11-17): Gate operations sidebar links (`Scan QR`, `Find Student`) are strictly scoped to authenticated Gate Officers (`user_profile.role == 'GATE_OFFICER' and not request.user.is_superuser`). The legacy `Gate Security` link has been removed from sidebar navigation for Administrators, Superadmins, and all other non-gate staff in `templates/base.html`, while preserving direct route authorization.
- Focused test coverage: `core.test_gate_operations` (10 tests covering header alignment, 3 sidebar links, personal stats, referer redirects, repeat scan revelation, find student read-only restrictions, global search without house scope errors, focused scanner layout, and notification popover link hiding). Gate regression suite: `core.tests.RollCallAndGateTests`, `core.tests.HouseScopedAccessTests`, and `core.tests.HeaderComponentsTests`.

## Conduct actor-name snapshots

- Migration `0054_actor_name_snapshots` snapshots the disciplinary logger/corrector,
  correction requester/reviewer, absence-follow-up resolver, and late-return owner/
  resolver. Backfill uses historical model fields only and retains a clear legacy
  fallback when an actor is unavailable.
- Model display properties prefer the live actor, then the snapshot, then `—`.
  Conduct attribution counts still use nullable foreign keys; the detailed conduct
  report uses the snapshot only to preserve the exported logger name.
- Templates use the display properties in the conduct register/drawer, student
  record, roll-call corrections, and late-return pages.
- Focused coverage: `core.test_actor_name_snapshots`,
  `core.test_full_p1.RollCallCorrectionTests`, `core.test_student_records`, and
  `core.tests.ConductViewTests.test_conduct_list_view_get`; run with isolated
  settings when database access is needed.
- **Verified 2026-11-06:** snapshot, report, and rendered-template tests passed
  (4 tests); roll-call correction tests passed (3 tests); student-record and conduct
  page tests passed (8 tests). Migration consistency and `git diff --check` passed.

## Roll-call session voiding (retention, DECISIONS.md D1)

| File | Existing responsibility / preserve |
| --- | --- |
| `core/models.py` — `RollCallSession.Status` | `In Progress` / `Completed` / `Expired` / `Voided`. `Voided` is a *status*, not a flag, on purpose: the two partial unique constraints are conditioned on `status="In Progress"`, so voiding releases the house/dormitory/date/type slot and a fresh muster can start for it. Report and list filters keyed on an explicit status need no change. |
| `core/services/roll_call.py` — `void_roll_call_session(session, actor)` | Locks the row, sets `Voided`, writes one `AuditEvent` (`roll_call_session_voided`, before/after status + retained entry count). Idempotent: a second call adds no audit row. Never deletes. |
| `core/services/roll_call.py` — `_reject_voided` | Called by `update_entry_status`, `complete_roll_call_session`, `mark_all_present`, `resolve_absence_follow_up` so a voided muster cannot be edited or resurrected into reports. Corrections already refuse it (they require `Completed`/`Expired`). |
| `core/views.py` — `roll_call_delete_session_view` | URL name `core:roll_call_delete` is unchanged (templates + tests reference it) but the action now voids. Ownership/admin scoping is unchanged. |
| Voided exclusion points | `core/views.py` `roll_call_sessions_view` (`sessions_qs` also drives `current_session`, so `?session_id=` cannot reopen a voided muster; `pending_follow_ups_qs` excludes voided sessions' follow-ups so the panel offers no unresolvable work), `core/api/views/roll_call.py` `_session_queryset`, `core/api/views/dashboard.py`, `core/services/reports.py` attendance roster + staff-activity. Any new `RollCallSession.objects.all()` surface must exclude `Voided` explicitly. `reconcile_gate_departure_with_roll_calls` needs nothing — it already filters `status="In Progress"`. |
| `core/test_roll_call_session_void.py` | 10 tests: records retained, audit event, hidden from list, slot freed, marks/finalize/absence-resolution rejected, follow-up hidden from the pending panel, excluded from the attendance report, non-owner still 404s. |
| `core/migrations/0051_alter_auditevent_action_alter_rollcallsession_status.py` | Choices-only; `sqlmigrate` reports `-- (no-op)`, so no schema change and no tenant-schema dependency. |

**Verified 2026-11-05** on the shared tree with a private test DB: `core.test_roll_call_session_void`
- `core.tests.RollCallAndGateTests` → `Ran 41 tests — FAILED (failures=3)`; the 3 are the recorded
pre-existing template failures (corrections sidebar link, gate duty banner, `hx-trigger` regex).
`core.test_advanced_reports core.test_audit_batch1 core.test_audit_batch2` → `Ran 78 — errors=18`,
byte-identical to the same run at detached HEAD `0d3dcc9`, so not caused by this change.
`core.test_full_p1 core.test_mobile_hardening core.test_student_records core.test_calendar_parent_progression
core.test_exeat_decision_lock core.test_exeat_approvals_hub_roles core.test_academic_year_activation
core.test_htmx_event_contract` → `Ran 77 tests — OK`. `manage.py check` clean.

## Dormitory-scoped roll calls

- `UserProfile.roll_call_dormitories` is the house-staff roll-call allowlist.
  Staff may be assigned one or more dormitories; Admin and Senior Housemaster
  retain school-wide access. Dormitory gender remains block data, not an access
  or session selector.
- New web and API sessions require one selected dormitory and provision only
  that block's active boarders. `RollCallSession.gender` remains a nullable
  snapshot for historical/API compatibility; old house-wide sessions remain
  visible only to school-wide staff.
- `core.permissions.filter_queryset_by_roll_call_dormitory()` scopes session
  lists, entry actions, follow-ups, corrections, and session creation. API
  session starts require `dormitory_id`; `house_id` is optional and must match
  that dormitory.
- The dedicated Roll Call Staff page and Configuration hub both assign
  dormitories. Migration `0067_roll_call_dormitory_scope` transfers existing
  gender assignments to matching dormitories in the user's assigned house and
  preserves explicit HouseMaster dormitory assignments.
- `core/test_roll_call_dormitory_scope.py`, `core.api.tests.test_roll_call`,
  configuration/authentication tests cover one-block rosters, multi-dormitory
  assignments, server-side scope enforcement, and staff account administration.
- House-staff roll-call fixtures must assign `profile.roll_call_dormitories` and
  create dormitory-backed sessions; legacy sessions without a dormitory are
  intentionally visible only to school-wide staff.
- **Verified 2026-11-11:** 53 focused tests across roll-call APIs, correction
  APIs, session voiding, staff account deletion, duplicate-session handling,
  and dormitory scope passed against the isolated PostgreSQL test database.
- A separate `core.api.tests.test_meta.BootstrapTests.test_reference_includes_workflow_choices_for_house_staff`
  still fails: the disciplinary-code response contains eight rows while the
  test expects only its one newly created row; this is outside roll-call scope.

## Frontend event contract (shipped htmx build)

- `static/js/htmx.min.js` (custom build, 36,716 bytes) emits colon-namespaced events only —
  `htmx:error` (fetch rejected → `{ctx}`, so offline may be re-queued), `htmx:response:error`
  (status ≥ 400 → `{ctx}`, already reached the server, must not be re-queued),
  `htmx:config:request` (`{ctx.request.headers}` for the CSRF hook). The camelCase names
  (`htmx:sendError`, `htmx:responseError`, `htmx:configRequest`) never fire.
- `core/test_htmx_event_contract.py` derives the emitted names from the bundle at test time,
  so the assertion follows a future htmx upgrade instead of a hardcoded list.
- `npm run test:js` must name the file (`node --test static/js/roll_call_offline.test.mjs`);
  on this Windows/Node 24 pair both the quoted glob and the directory argument silently
  report `tests 0`.

## Notifications and flash toasts

- `templates/components/toasts.html` listens for `showToast` events with `{level, message}`;
  `templates/base.html` uses that same event for local draft-save feedback. Dynamic toasts
  have an explicit dismiss action, pause their timeout while hovered, and are announced
  through the live region.
- `templates/registration/login.html` includes the shared toast component so Django's
  post-logout flash message is visible after the session is ended. Logout remains a POST-only
  action in `core/views.py`.
- `templates/components/header_notifications.html` omits the summary row when all summary
  counts are zero and lets alert titles/details wrap instead of hiding them in a single line.
- Failed-SMS notifications open a protected, house-scoped delivery detail page showing the
  recipient, destination, message, attempt metadata, provider reference, and stored failure
  reason. Older `/reports/sms-usage/?alert=delivery-<uuid>` links redirect to that detail page.
- Missed-return notifications link to the related exeat; the former `?exeat=<uuid>` URL redirects
  there. Escalated late-return, new emergency-review, and new roll-call-correction notifications
  link to their specific review records. Older escalated late-return notices resolve by exeat
  reference to the incident, or to the exeat details if the incident no longer exists.
  The notifications inbox hides `Open` for these legacy incident notices when the referenced
  incident is resolved, closed, or missing; the notice and its read state remain intact, and
  unread notices still offer `Mark read`.
  Previously stored emergency-review and roll-call-correction notices may still point to a queue
  because their URLs lack record IDs.
- Other workflow-generated staff notices include the related student/pass or decision, a reason
  or requested action, and a destination link; keep their workflow content and ownership rules
  unchanged when adjusting shared notification presentation.
- Focused coverage: `core.tests.HeaderComponentsTests` and
  `core.test_auth_configuration.LogoutMethodTests`. Run with the isolated
  `shs_scratch7_settings` module using `PYTHONPATH=C:\RebuildEden\django\shs-scratch`.
- **Verified 2026-11-07:** both selectors passed (8 tests) against its private scratch test
  database.
- **Verified 2026-11-12:** 15 isolated SMS, missed-return, incident, emergency-review, and
  roll-call-correction destination regression tests passed. A broader `ExeatSMSTests` run had
  one unrelated failure in `test_group_sms_denies_senior_housemaster_without_headmaster_role`.
- **Verified 2026-11-12:** focused late-return notification inbox tests passed for open,
  investigating, resolved, closed, and missing incidents; Django system checks passed.

## Dark-mode palette

- `static/src/input.css` contains class-based dark-theme color remaps; rebuild
  `static/css/output.css` with `npm run build` after changing those mappings. Keep the
  supported utility variants aligned with classes used in templates (for example,
  rejected exeat cards use `bg-rose-50/80`).
- **Verified 2026-11-07:** rejected exeat detail rendering passed with
  `core.tests.ExeatCreateViewTests.test_rejected_exeat_detail_renders_rejection_reason`;
  generated CSS includes the `html.dark` rose background remap.

## Configuration hub

- `templates/core/config/hub.html` organizes admin controls into Academic Management,
  System Settings, and Advanced Actions tabs. The academic year/term POST and HTMX
  actions, staff-only admin links, and recent configuration audit history remain in
  place. The SMS state form is shown only when `sms_dispatch` is entitled; the student
  ID export panel is shown only when `student_id_cards` is entitled.
- `core/views.py` — `configuration_hub_view` passes entitlement state to the hub.
  `set_sms_enabled_view` also rejects attempts to enable SMS when `sms_dispatch` is
  disabled, so the hidden control cannot be bypassed with a direct POST.
- The tab widget uses ARIA tab/panel relationships, arrow/Home/End keyboard navigation,
  and responsive horizontal scrolling on narrow screens.
- Configuration Add, Edit, and Remove controls use fixed-dimension inline SVG icons
  (`w-9 h-9` action buttons plus explicit SVG width and height) so they remain visible
  in builds where generated `size-*` utility classes are unavailable.
- Focused coverage: `core.test_sms.SMSConfigurationViewTests`,
  `core.test_academic_year_activation.AcademicYearActivationTests`, and
  `core.test_auth_configuration`. Run with isolated scratch settings per §6–7 to avoid
  the shared test database.
- **Verified 2026-11-06:** those selectors passed (23 tests); the inline tab script passed
  a JavaScript syntax check; `git diff --check` passed for the hub template and SMS tests.
- **Verified 2026-11-06:** `SMSConfigurationViewTests` passed (11 tests) with isolated
  `shs_scratch7_settings`; coverage includes both entitlement-hidden panels and the
  direct SMS-enable guard.
- A follow-up regression asserts academic year/term headings are confined to the academic
  panel and the system panel starts hidden with both the `hidden` attribute and utility.
  The focused `test_configuration_hub_groups_controls_into_accessible_tabs` passed after
  this guard was added (1 test, 2026-11-06).
- Classgroups pagination's bundled HTMX request sends the selector-form target
  `div#structure-panel-classgroups`; `configuration_hub_view` accepts it and retains
  ID-only target compatibility. Focused Django regressions verify fragment-only responses
  and the optimized request path. Reloads with `classes_page` restore the Structure tab
  and Classgroups side tab.
- School identity is tenant-managed by `StaffRole.ADMIN` through the Configuration
  System Settings modal. `SchoolConfiguration` stores the school name, short name,
  logo, address, and contact number; updates are audit logged as
  `SCHOOL_IDENTITY_CHANGED`. The Django `/admin/` Platform Admin route remains
  restricted to Django Superusers and is not a tenant-admin configuration surface.
- Exeat categories are tenant-managed in Academic Management with 10-row pagination
  and add/edit/remove modals. A category used by any Exeat cannot be removed; staff
  should pause it with the active flag instead.
- Gate duty assignments are tenant-managed in People with 10-row pagination and
  add/edit/cancel modals. Assignments preserve history: cancellation is recorded
  rather than deleting the duty record.

## Guardian SMS opt-out and active-student eligibility

- `templates/core/reports/sms_opt_out.html` prefers guardian selection over raw
  phone entry, while keeping the legacy direct number field available during the
  transition. `SMSOptOutForm` resolves the selected guardian to the stored primary
  contact and rejects guardians not linked to active students.
- `core/services/sms_optout.py` blocks any guardian whose dependents are all
  completed/phased out from being added to the register, and prevents active SMS
  dispatch to those guardians by checking the guardian-to-student link before
  queueing messages.
- `core/services/sms.py` skips guardians without current active student links when
  building exeat and group SMS recipients, so phased-out guardians are not messaged
  again.
- `templates/core/reports/group_sms.html` keeps its Guardian Communication header
  readable in dark mode with paired dark styles for the panel, title, supporting
  copy, and approval badge. `GuardianSmsPageTests` covers the rendered dark styles.
- Focused coverage: `core.test_sms_opt_out`. Verified command:
  `./.venv/Scripts/python.exe ./manage.py test core.test_sms_opt_out --settings=schoolsystem.settings.test --noinput`.
- **Verified 2026-11-08:** the full opt-out test file passed (21 tests) with the
  guardian-selection workflow and phased-out guardian restrictions in place.

## Exeat approvals and student administration

- `core:exeat_bulk_approve` approves only currently pending requests in the user's
  approvable queryset. It refuses general emergencies and guardian-rejected requests,
  records the named actor/signatory, creates the gate movement, and queues the approval
  SMS; individual approval remains the source for its state-machine guards.
- `core/management/commands/retry_stuck_sms.py` is a manual, tenant-scoped outbox retry
  command with dry-run and age options. Preserve `CELERY_BEAT_SCHEDULE` in settings;
  `schoolsystem/celery.py` should not replace it.
- Student ID links are rendered from `feature_enabled("student_id_cards")`, not a tenant
  model attribute. House dormitory form counts use boarding students in active statuses.
- **Verified 2026-11-06:** 112 tests passed across
  `core.test_exeat_approvals_hub_roles`, `core.test_retry_stuck_sms`,
  `core.test_guardian_exeat_decision`, `core.test_student_records`,
  `core.test_student_registry`, and `core.test_house_access`; `manage.py check` was clean.

## Student promotion preview and confirmation

- `templates/core/students/promotion.html` presents the cohort summary and accessible
  roster table. `StudentPromotionForm` rejects completed academic years and incompatible
  target programmes before a preview can be confirmed.
- `student_promotion_view` signs a 20-minute preview token bound to the acting user,
  academic year, source/target classes, and a digest of enrolled student IDs.
  `promote_student_cohort` checks that digest against the locked cohort before writing
  progression records; a changed cohort must be previewed again.
- Focused coverage: `core.test_student_progression.StudentProgressionTests` promotion
  preview/confirmation, invalid token, roster changes, programme/year validation,
  SHS-level rules, completion year, and role access.
- **Verified 2026-11-06:** all 8 focused promotion tests passed against an isolated
  PostgreSQL test database; Python compilation, `manage.py check`, and `git diff --check`
  passed.

## Roll-call bulk present action

- `core/services/roll_call.py` `mark_all_present` marks only unmarked entries present
  (changed 2026-12-26; it used to include absent entries). It preserves absences,
  excused statuses and unresolved gate discrepancies; absent-related conduct
  corrections continue through `update_entry_status`.
- The web action and API both use this shared service. The web action wording and
  success message describe the eligible statuses.
- Focused coverage: the web regression in `core.tests.RollCallAndGateTests` and API
  coverage in `core.api.tests.test_roll_call`. Run them with
  `manage.py test core.tests.RollCallAndGateTests.test_roll_call_mark_all_present_changes_only_unmarked_entries core.api.tests.test_roll_call --settings=<isolated settings> --noinput`,
  using a unique test database as described in §6.
- **Verified 2026-11-06:** 13 roll-call API tests and the web bulk-action regression
  passed against a uniquely named isolated PostgreSQL test database; Django system
  checks passed.

## Application UI build and guardian broadcast confirmation

- The application stylesheet is built from `tailwind.config.js` and
  `static/src/input.css` into `static/css/output.css` with `npm run build` (Tailwind
  3.4.19). The public website uses its separate `tailwind.site.config.js` and
  `static/src/site.css`; do not rebuild that output for application-template changes.
- Keep template utility names and missing brand shades represented in the v3 config
  before rebuilding. Four focusable list links use the supported
  `focus-visible:outline` styling; the unsupported `outline-inset` token was removed.
- `templates/core/reports/group_sms.html` confirms an emergency broadcast before its
  POST. Server-side authorization, quota, opt-out, and review safeguards remain in
  `group_sms_view` and `core/services/group_sms.py`.
- `templates/base.html` declares `title`, `extra_head`, `content`, and `extra_scripts`,
  but not `page_title`. App templates retain their own visible headings and should
  override `title` for document titles.
- Icons are inline SVG; this repository has no SVG sprite or sprite generator.

## Housemaster roll-call, placement, and report updates

- `core.services.roll_call.validate_roll_call_start_time` enforces local Morning
  (04:30–06:30) and Evening (17:00–22:00) start windows. Special/Emergency roll calls
  remain unrestricted; both web and API start endpoints use this validator.
- Housemasters assign active boarders only within their assigned house. Bed numbers
  are one-based within a room; `Student.bed_number` and its database constraints are
  in migration `0068_student_bed_number_and_more`. `StudentRegistrationForm` clears
  the bed assignment when a student's residency changes to Day.
- Gate student lookup is read-only and school-wide. Its search control must submit
  `q`, matching `student_search_view`; exeat lookup remains boarding-only and
  house-scoped.
- `REPORTS_WITH_STUDENT_SCOPE` controls the all/boarding/day filter for student-
  population reports; roll-call, exeat/movement, and boarding-placement reports remain
  scoped to their operational population. Demographics defaults to all students.
- Focused coverage is in `core.test_roll_call_schedule`,
  `core.test_staff_dashboards`, `core.test_advanced_reports`, `core.tests`, and the
  roll-call API test modules.
- **Verified 2026-11-15:** 59 focused Housemaster/report/API tests and two targeted
  regression tests passed on an isolated PostgreSQL test database; `manage.py check`,
  migration drift check, `git diff --check`, and `npm run build` passed.
- **Verified 2026-11-06:** `npm run build` emitted the identified shadow, spacing,
  blur, scale, width, brand, and focus-outline rules. The isolated
  `EmergencyBroadcastPageTests.test_a_senior_housemaster_can_open_the_broadcast_page`
  passed; `git diff --check` passed.

## Cross-surface workflow guarantees

- `core.services.exeat_workflow.approve_exeat` is the canonical ordinary approval
  transition for bulk, quick-action, review-form, and API routes. It locks and
  validates the pending pass, writes the movement and SMS outbox entry atomically,
  and keeps emergency approvals on the separate override workflow.
- Approval authority comes from the authenticated account's linked role and
  HouseMaster assignment; username/display-name matches do not establish identity.
- `DynamicCsrfMiddleware` trusts verified tenant domains only when their tenant ID
  matches `request.tenant`. In-process cache invalidation signal receivers must use
  `weak=False` because their callback is local to `AppConfig.ready()`.
- Attendance, gate-conflict, and welfare reports exclude voided roll-call sessions
  while retaining in-progress sessions where the report previously included them.
- Active-calendar binding is required when creating term-scoped records, not when
  updating records already attached to an earlier term. API gate departure and
  return actions use the same configured gate-duty authorization as web actions.
- Offline roll-call marks use an idempotency fallback when `crypto.randomUUID` is
  unavailable, retain failed replays, and report local queue persistence failures.
- **Verified 2026-11-07:** 20 exeat API tests passed; focused web approval, atomic
  rollback, linked-authorizer, term-rollover, report-filter, gate-duty, and offline
  queue regressions passed. The isolated single-school provisioning tests passed
  (8), as did the isolated tenancy-scoped CSRF and signal tests. No migration is
  required. The full tenancy suite still needs PostgreSQL 16 client tools for its
  backup/restore integration test; local `pg_restore` is version 18, while
  `.github/workflows/tenant-postgres-integration.yml` installs and pins version 16.
- Shared sidebar active states in `templates/base.html` use the resolved Django URL
  name and cover nested create/detail/approval/action routes. Active links include
  `aria-current="page"` and a left accent marker.
- **Verified 2026-11-07:** focused
  `core.tests.HouseScopedAccessTests.test_exeat_subpage_keeps_main_sidebar_entry_active`
  passed under `schoolsystem.settings.test`; Django system check also passed.
- The Configuration dashboard keeps side tabs under School Structure: Houses,
  Dormitories, Rooms, Programmes, and Classgroups. Each tab reveals one list and
  keeps its existing 10-row pagination and protected create/edit/remove modals.
  Academic and school-structure row actions use accessible inline-SVG edit and
  remove buttons with labels/tooltips. Operational response timing is edited from
  an in-page dialog and saved through the existing operational settings POST route.

## Mobile API workflow extensions

- `core/api/views/meta.py` owns public school onboarding discovery. The
  unauthenticated `/public/schools/` endpoint queries only verified primary
  domains in the public schema and returns paginated school identity plus the
  client API origin; `/public/school/` verifies that the selected host resolves
  to the expected school. The Android app must keep the returned origin in
  internal configuration and never display or allow manual editing of it.
  `API_SCHOOL_DIRECTORY_PAGE_SIZE` controls the default page size; legacy
  `API_SCHOOL_DIRECTORY_LIMIT` remains its fallback. There is no Android
  project in this repository, so UI acceptance must be verified in that client.
- `core/api/views/conduct.py` owns the mobile conduct register and formal dispute
  endpoints. Conduct uses `DisciplinaryRecordForm`; disputes use
  `DisputeCaseForm` and `core.services.disputes` so API and web validation,
  house scope, reviewer separation, audit, and notifications stay aligned.
- `core/api/views/students.py` `register_student` uses
  `StudentRegistrationForm` for JSON or multipart student creation, guardian
  linking, calendar/placement validation, identifier conflicts, and photo size
  limits. `update_student` uses that same form for partial JSON/multipart edits,
  retaining omitted values, enforcing identifier/placement rules, and recording
  before/after audit snapshots; class changes remain on the progression
  workflow.
- Student roster import uses `POST /students/import/preview/` and
  `POST /students/import/commit/`, gated by `roster_import` and
  `STUDENT_MANAGEMENT_ROLES`. The signed 20-minute preview token binds the
  authenticated user and exact uploaded file digest; commit revalidates and
  uses the shared atomic roster-import service. Contract and request behavior
  are documented in `docs/API.md`.
- Student progression uses `POST /students/progression/preview/` and
  `POST /students/progression/confirm/`. Confirmation reuses
  `StudentPromotionForm` and `promote_student_cohort`, binds the signed preview
  to the user/selected records/cohort digest, records class history and an
  audit event atomically, and supports idempotent retry.
- `core/api/views/operations.py` provides feature-gated gate-duty list/create/
  cancel endpoints, house-scoped late-return list/detail/resolution endpoints,
  and admin/senior capacity-exception list/create endpoints. Gate assignment
  forms/models enforce approver, staff-role, timestamp, and overlap rules;
  late-return resolution calls the existing locked service and records the
  authenticated resolver. Capacity-exception creation reuses
  `DormitoryCapacityExceptionForm` and model validation, records the approver
  and audit event, and is idempotent. The resolution form is a plain form so
  model validation does not reject a completed transition before the service
  can attach the actor/timestamp.
- `core/api/views/scheduled_reports.py` exposes paginated, staff-owned
  scheduled-report subscriptions under `REPORT_ROLES` and the
  `advanced_reports` feature gate. It reuses `ScheduledReportEmailForm` and
  `next_report_run()`, mirrors the web create/update/reactivate and deactivate
  audit behavior, and rejects caller-supplied recipient addresses. Delivery
  remains in the existing scheduled-report service and targets only the
  subscriber's staff email.
- `core/api/views/sms_optouts.py` exposes the admin-only manual opt-out register
  using `SMSOptOutForm`, `record_opt_out()`, and `revoke_opt_out()`. Responses
  contain only the final four phone digits; actor attribution and historical
  rows remain on `SMSOptOut`. The related web template now renders the
  existing direct phone-number field and its validation errors.
- `core/api/views/configuration.py` exposes admin-only operational settings,
  SMS state, school identity, and academic year/term activation. It reuses the
  existing forms and activation services and records configuration audits.
  `configuration_entities.py` exposes paginated CRUD only for the explicit
  allowlist of academic, school-structure, exeat-category, and disciplinary
  code records; form validation is reused and deletion is blocked for active
  or referenced records. Staff accounts use dedicated form-backed endpoints;
  arbitrary model CRUD is not exposed. Multipart school-logo clearing accepts
  normal string boolean values as well as JSON boolean values.
- Staff account API updates accept `roll_call_dormitory_ids` and persist them
  on `UserProfile.roll_call_dormitories`; HouseMaster house assignment remains
  on the separate `HouseMaster` record. `/meta/` reports assigned dormitory IDs
  (`null` for school-wide access), and `/reference/` supplies active Exeat
  categories and conduct codes only to callers with the corresponding workflow
  capability.
- Teachers can list their role-required confirmations with
  `/exeats/?bucket=pending_confirmations`; their Exeat detail includes the
  guardian-consent state and chronological confirmation history. These
  confirmation requirements are role-scoped, not assigned to a named Teacher.
- General emergency authorization is restricted to Admin/Senior Housemaster;
  Medical overrides retain their separate medical-pass rule. Keep web/API
  override links and role tables aligned with `EXEAT_OVERRIDE_ROLES`.
- Gate overview includes only the signed-in Gate Officer's active shift in
  `current_duty`; it does not grant access to the school-wide duty roster.
- `core/api/views/reports.py` exposes the existing boarding KPI,
  point-in-time demographics, and SMS usage report services at
  `/reports/boarding-kpi/`, `/reports/demographics/`, and
  `/reports/sms-usage/`. These are gated by `advanced_reports` and `REPORT_ROLES`,
  preserve housemaster scope, and paginate rows across sections. SMS usage
  keeps monthly quota tenant-wide and does not serialize recipient contact
  details or message bodies.
- Housing-report “Awaiting room placement” counts only active boarding students
  already assigned to a dormitory but not to a room; it must stay aligned with
  the boarding KPI definition and separate from “Awaiting dorm placement.”
- `core/api/views/guardian.py` adds unauthenticated GET/POST consent handling
  for the one-time token delivered by guardian SMS. GET is non-consuming;
  POST applies the existing per-IP throttle and calls
  `record_guardian_decision()`. The response is no-store/noindex and omits the
  token, guardian phone, and student admission/index number.
- `core/api/views/roll_call.py` now also exposes session voiding and absence
  follow-up resolution. Voiding is limited to the session creator/conductor
  unless the caller is an admin, retains attendance entries, and uses the
  existing audit service. Entry payloads include the latest follow-up summary;
  resolution reuses `resolve_absence_follow_up()`, including house scope and
  confirmed-absence conduct creation.
- `core/permissions.py` is the shared source for `DISPUTE_ROLES`; web and API
  routes should import this constant rather than maintain parallel role lists.
- `AuditEvent.Action.CONDUCT` is added in migration
  `core/migrations/0062_alter_auditevent_action.py`.
- Gate departure/return already use `can_log_gate_check()`. Gate verification
  requires gate role and feature entitlement but intentionally does not require
  an active shift; keep this behavior documented unless product policy changes.
- Focused conduct/dispute coverage is in
  `core.api.tests.test_conduct_disputes`; student lifecycle tests are in
  `core.api.tests.test_students`; gate-duty and late-return coverage is in
  `core.api.tests.test_operations`. Always use an isolated PostgreSQL test DB as
  described in `task_plan.md` §6–7. The conduct/dispute class passed 8 tests,
  six focused roster-import tests and four focused progression tests passed,
  all 52 student and gate API tests passed, and the focused duplicate-identifier
  edit test passed on 2026-11-09. On 2026-11-10, all 12 operational API tests
  and four `core.test_full_p1.CapacityExceptionTests` web regressions passed
  against the isolated database. All 12 scheduled-report API plus existing
  web/service tests also passed. The 25 SMS opt-out API and existing
  web/service regression tests passed after restoring the omitted phone-number
  input in the web form. Django system checks, migration drift check,
  operational, scheduled-report, and SMS opt-out API Python compilation, and
  `git diff --check` passed. One
  combined web regression failed because a
  completed SHS 3 student was absent from the registry; this is outside the API
  changes. `manage.py check`,
  `makemigrations --check --dry-run`, Python compilation, and `git diff --check`
  passed.
- **Verified 2026-11-10:** configuration API and entity tests plus the narrow
  SMS configuration web guards passed (19 tests). The configuration API tests
  exposed a missing PUT response in the SMS handler; after restoring
  validation, entitlement/background-job checks, transactional update, and
  changed-only audit behavior, the tests passed. Multipart PATCH requests now
  parse their form data explicitly, and logo clearing accepts multipart string
  booleans. Django system and migration checks, Python compilation, and
  `git diff --check` all passed.
- **Verified 2026-11-10:** the combined configuration/entity/report API suite
  and SMS permission guards passed (28 tests), including cross-house scoping
  for KPI and demographics plus SMS usage filter forwarding. Five existing
  report-service/web scope regressions passed. Django system and migration
  checks, Python compilation, and `git diff --check` passed.
- **Verified 2026-11-10:** five public guardian decision API tests and the
  focused roll-call API suite passed together with the mobile report API and
  existing roll-call void/absence web regressions (42 tests). This covers
  single-use consent, feature/rate guards, session void audit/record retention,
  house-scoped absence resolution, and confirmed-absence conduct creation.
- **Verified 2026-11-10:** seven public student-pass API tests and all 14
  student-card web tests passed together (21 tests). The JSON pass-status and
  movement-concern routes share `public_student_pass_state()` with the web
  route; public feature gating is explicit because `api_endpoint` only applies
  its feature checks to authenticated requests. The web regression fixture now
  creates its required active academic calendar. The response exposes no
  student identity and both methods are non-cacheable/noindex.
- Admin student-card archive exports are exposed at
  `POST /api/v1/students/id-card-exports/`,
  `GET /api/v1/students/id-card-exports/<id>/`, and the corresponding
  `/download/` route. The endpoints reuse the existing Celery generator and
  private storage; only the requesting admin can poll/download, and downloads
  enforce completion and expiry. Queue broker errors are logged, recorded as
  failed exports, and returned as JSON `503`. The combined student registry,
  export, public-pass, and student-card web regression run passed 70 tests.
- **Verified 2026-11-10:** exeat bulk approval and post-hoc review queue/
  decision routes, gate-terminal overview, admin/senior housing occupancy,
  role-scoped global search, boarding-KPI export, and the roster CSV template
  are implemented and documented in `docs/API.md`. The gate overview reuses
  model fields in union projections; do not annotate a field using its own
  name, which Django rejects. The focused gate API module passed 14 tests.
  A combined 54-test API run exposed the gate projection alias conflict; after
  fixing it, the focused gate run passed. The same run's overview test fixture
  now records the movement under the authenticated Gate Officer so personal
  activity scoping is exercised.
- **Verified 2026-11-10:** `core/api/views/reports.py` now exposes the
  administrator-only, date-filtered `ConfigurationAuditLog` report separately
  from `/audit/events/`. `core/api/views/sms.py` reuses `GroupSMSForm`,
  `EmergencySMSForm`, and the group-SMS services for form/form-house campaigns,
  count-only previews, pause guards, emergency sends, and independent reviews.
  Campaign list/review remains available while local SMS sending is paused.
  `core.api.tests.test_mobile_operations` passed (15 tests); the final focused
  audit/SMS tests (5) and administrator-permission guard passed after the final
  changes. Django system and migration checks, Python compilation, and
  `git diff --check` passed. The entire `core.api.tests` suite passed (257
  tests) using a task-isolated PostgreSQL test database. The tenancy-enabled
  `tenancy.test_api_isolation` suite passed (3 tests), exercising two
  disposable tenant schemas, origin/token isolation, and tenant-local logout.
  Actual mobile-client acceptance and representative production-scale
  performance remain release checks.

## Android design reference capture

- `stitch_design_references/` contains the 2026-11-11 administrator-session
  screenshots and matching plain-text Stitch briefs for the main web workflows,
  forms, filters, notifications, reports, and configuration screens. Personal
  student/staff records and account email are blurred in saved images.
- The screenshots are desktop web references, not mobile layouts and not proof
  of every role's UI. Use `docs/API.md` as the contract for Android screens,
  tenant-pinned sign-in, role/house scope, and actions. Other role sessions and
  successful mutation toasts were not captured to avoid changing tenant data.
- `stitch_design_references/STITCH_PROMPT.txt` is the copy-ready Google Stitch
  prompt. It starts with a role/action matrix and distinguishes API-backed
  permissions for each staff role.

## WhatsApp Cloud API pilot

- `core/services/whatsapp.py` queues consent-gated exeat updates and copies of
  approved group notices, sends approved Meta templates, answers the parent help
  menu, and validates webhook signatures/status callbacks.
- Access follows the `guardian_communication` entitlement plus an own number.
  `sender_phone_number_id()` and `school_schema_for_phone_number_id()` are the only
  places that link schools to numbers (`WHATSAPP_PHONE_NUMBER_ID` with
  `WHATSAPP_TENANT_SCHEMA`, then `WHATSAPP_PHONE_NUMBER_TENANT_MAP`). Never fall back
  to another school's number: the parent's reply would reach that school.
- Queueing returns early when the school has no number, so exeat approval never
  fails because of WhatsApp. `WhatsAppAPIError.retryable` decides whether to retry.
- `core/models.py` / migration `0079_whatsapp_messaging.py` own the independent,
  default-off tenant switch, durable delivery outbox, and guardian/staff consent
  audit fields. Guardian alternate numbers are not used; changing a recorded
  primary phone clears its WhatsApp opt-in.
- Consent is managed in `StudentRegistrationForm` and staff account forms/API.
  `templates/core/config/hub.html` exposes a separate WhatsApp switch; group
  notice copies still follow the existing group-message approval workflow,
  which currently requires SMS to be enabled.
- `docs/whatsapp-cloud-api.md` documents Meta setup, environment variables,
  approved-template parameters, webhook setup, and pilot limitations. Never
  place Cloud API secrets in `.env.example` with values or in source control.
- Focused regression tests live in `core/test_whatsapp.py`; staff API parity is
  covered in `core/api/tests/test_configuration.py`. Run Django tests with a
  uniquely named scratch test database per §6–7; do not destroy or reuse the
  shared `test_schoolsystem_core` database.

## Critical pilot-audit fixes

- `Exeat.clean()` applies student eligibility and initial schedule validation
  only when creating a pass. Existing passes must remain transitionable after
  a student becomes completed or changes to day residency. Schedule edits must
  go through `reschedule_exeat()`, which still checks chronological order and
  the configured school-hour window.
- `core/checks.py` rejects a database host containing `pooler` with
  `core.E005` whenever `TENANCY_ENABLED=True`; single-school mode is unaffected.
- Focused regressions are in `core.test_exeat_lifecycle` and
  `core.test_deployment_checks`. Run the lifecycle tests only against a uniquely
  named isolated PostgreSQL test database as described in `task_plan.md` §6.
- `core.services.exeat_workflow.MAX_BULK_APPROVALS` is the shared 100-item cap
  for web and API bulk approvals. The quick-action view reports unknown actions,
  gate QR lookup no longer hides database errors, and notification redirects are
  restricted to the current host.
- Tenant roster/setup commands resolve active tenants through
  `tenancy.management.commands._school_setup.get_active_tenant`. The legacy
  `import_roster` command requires `--yes` outside an interactive terminal.
- Gate, approval, and SMS pages share an offline warning; marked POST forms lock
  after submission while preserving the clicked button's name/value. HTMX search
  controls expose request indicators.
- `/healthz` performs a bounded PostgreSQL readiness query and returns 503 when
  the database is unavailable; readiness behavior is covered in
  `core.test_deployment_checks.ReadinessViewTests`.
- Production requires an SMTP backend, valid `DJANGO_ADMINS`, and an explicit
  `SERVER_EMAIL`; the production environment checklist and `tenancy.test_production_settings`
  cover the required environment contract.
- **Verified 2026-11-11:** the 109-test remediation selection had two stale
  tenant-error-message assertions; after updating them, both passed in isolation
  (the other 107 passed in the selection). Separate runs passed 65 gate/SMS page
  tests, 11 readiness/tenant-guard tests, and 4 runtime/production-settings
  tests. `npm run test:js` passed (18 tests), Tailwind build,
  `manage.py check`, `makemigrations --check --dry-run`, Python compilation,
  and `git diff --check` passed. The system check's `core.W003` warning is
  expected while Celery/Beat scheduling is disabled; the VPS runs scheduled
  jobs through Linux cron.
- **Remaining operator/deployment follow-ups:** verify P-46 against a live
  provisioned tenant schema; complete a staging backup/restore drill including
  media and record measured recovery targets; verify rotation of any credentials
  implicated by the historical exposure and coordinate remote-history cleanup;
  complete provider registration and pilot operations.
- **VPS scheduled-task operations:** Linux cron invokes
  `manage.py run_periodic_job <job-id>` for scheduled tasks; Celery worker/Beat
  services are not part of this deployment path. Verify cron entries and task
  logs during operational checks. SMS still requires valid provider credentials
  and an approved sender ID.

## Modal & Dialog Styling Standard (2026-11-19)

- All modals and native HTML5 `<dialog>` elements across the application follow a standardized deep navy aesthetic:
  - **Backdrop Overlay:** `bg-slate-950/85 backdrop-blur-md` (8px blur, 85% opacity) for custom overlay containers, and `dialog::backdrop { background-color: rgba(2, 6, 23, 0.85); backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px); }` in [templates/base.html](file:///c:/RebuildEden/django/project%201/templates/base.html) for native `<dialog>` elements. This prevents background page text from bleeding through and distracting from modal forms.
  - **Modal Containers:** Deep solid navy card (`bg-[#131b2e]` or `bg-[#0f172a]`), `rounded-2xl`, crisp border `border-slate-700/80` or `border-slate-800`, and `shadow-2xl`.
  - **Form Controls:** Dark rounded input boxes (`bg-[#0f172a]/60 border-slate-700/80 text-white placeholder-slate-500 rounded-xl`) with sky accent focuses.
  - **Actions:** Pill buttons (`rounded-xl text-xs font-semibold`), secondary cancel button (`border border-slate-700/80 bg-slate-800/60 hover:bg-slate-800 text-slate-300 hover:text-white`), and primary submission button (`bg-[#0f172a] hover:bg-slate-800 text-white border border-slate-700/80 inline-flex items-center gap-1.5`).

## Placement Selector & Roll-Call Void Visibility (2026-11-30)

- The dormitory and room controls in `placement_form_fields.html` use `hx-include="closest form"` so their HTMX GETs cannot include duplicate fields from the roster filters outside the modal. Browser reproduction showed duplicate `room` query values ending in a blank value, which Django then used to render the placeholder. `HouseBoardingAssignmentForm` also normalizes the selected room/bed initial values on HTMX GET; tests assert the selected option in rendered HTML.
- The roll-call roster shows `Void Roll Call` only to authorized users for `In Progress` sessions that have not expired. Completed, expired, and voided sessions do not expose the button; server-side ownership and role checks remain authoritative.
- **Verification:** the placement selector regressions and roll-call action visibility regression passed; `manage.py check` passed; `npm run test:js` passed (50/50). Browser check reproduced the duplicate-parameter failure before the scoped-include fix.

## Platform Console — Phase 0

- `tenancy.middleware.VerifiedDomainRoutingMiddleware` routes only the configured
  `PLATFORM_ADMIN_DOMAIN` to `schoolsystem.urls_platform`; it keeps operator
  sessions, while the public marketing host still drops session cookies and
  tenant hosts remain routed through `schoolsystem.urls`.
- `schoolsystem.settings.base.PUBLIC_APPS` contains public-schema auth, sessions,
  messages and `platform_console`; tenant auth/session tables remain in tenant
  schemas. The `platform_console` app has no database models. With tenancy
  enabled, `core.ensure_user_profile` skips users created in `public` because
  `UserProfile` is tenant-only.
- `core.context_processors.header_context` must short-circuit for both
  `is_public_website` and `is_platform_console`; neither public host has school
  tables available to the global school header context.
- `platform_console.decorators` requires a public-schema request without a
  tenant and authorizes `platform_owner`, `platform_billing`, and
  `platform_support` groups. Create initial operators with
  `manage.py create_platform_operator`.
- Phase 0 dashboard counts active/inactive tenants, overdue invoices and recent
  `PlatformAuditLog` events. Jobs are intentionally deferred until their later
  plan phases; support-ticket counts are added in Phase 4.
- `tenancy.services.audit.record_platform_event` is the shared audit-writing
  entry point for upcoming web and CLI service extraction.
- Run host/dashboard tests with the isolated Django test settings documented in
  `task_plan.md`; run `python manage.py check`, tenancy migration checks, JS tests
  and a temporary-output Tailwind build after template changes.
- **Verified 2026-12-02:** Django checks passed with tenancy enabled and disabled;
  `makemigrations --check --dry-run tenancy` reported no changes; 58 focused
  platform, tenant-routing, CSRF, marketing-host and public-schema-safety tests
  passed on a uniquely named test database; `npm run test:js` passed (48 tests);
  `npm run build` regenerated `static/css/output.css` after the console templates
  were added.

## Platform Console — Phase 1 Tenant Management

- Phase 1 adds the Platform Console Schools directory and tenant detail tabs:
  overview, domains, plan/features, usage, local backup artifacts, and audit.
  The directory and detail pages remain public-schema-only and use
  `platform_required`; every mutation is recorded through
  `tenancy.services.audit.record_platform_event`.
- Shared tenant services live in `tenancy/services/tenants.py`,
  `domains.py`, `status.py`, `features.py`, `usage.py`, and `backups.py`.
  CLI domain/status operations delegate to the shared domain/status services;
  the existing backup command remains CLI-orchestrated and Phase 1 lists only
  existing local backup artifacts. Web-triggered backups stay deferred to
  `PlatformJob` work in Phase 2.
- Activation requires a verified domain, existing and migrated tenant schema,
  active academic term, and active administrator. Domain mutations preserve
  one primary domain and normalize/validate hostnames. Feature updates use plan
  defaults for display and persist explicit overrides.

## Platform Console — Phase 2 Provisioning and Onboarding

- Phase 2 adds `PlatformJob` and `OnboardingSession` public-schema models and
  a `0008_*` migration. Onboarding drafts persist step data and operator
  ownership; provisioning is represented by a queued job rather than executed
  synchronously in the wizard request.
- `tenancy.services.jobs.process_platform_jobs` is the periodic platform-job
  runner used by `run_periodic_job platform-jobs`. Provision jobs call shared
  onboarding/provisioning services; failures are recorded in job status/log
  fields and sessions remain resumable.
- Provisioning remains inactive-first: the shared provision service migrates
  the tenant schema and seeds `SchoolConfiguration`. Administrator/calendar
  setup and activation are applied only from wizard data and remain guarded by
  the existing tenant status readiness checks.
- The console exposes an Onboarding pipeline and 10-step wizard with HTMX job
  progress polling. Steps 1–4 are drafts, step 5 queues provisioning, and
  steps 6–10 cover administrator, calendar, structure, roster, and readiness.
- The provisioning worker records step 5 as complete only after its job
  succeeds. `current_step` is the next wizard step; `completed_step` tracks
  actual progress separately.
- Wizard steps cannot be skipped. Administrator, calendar, structures, roster,
  and readiness are applied by successful submissions. Step 10 validates
  readiness whether or not activation is requested; only then is the session
  marked complete. Migration `0010_onboarding_progress` reopens inactive legacy
  sessions at the first verifiable incomplete step.
- Structure entry supports up to 20 records per type (60 for class groups), with parent names
  resolved case-insensitively. Roster confirmation re-uploads the file and
  requires a matching SHA-256 preview fingerprint; the uploaded file itself is
  not persisted in the onboarding session. Preview data does not mark the roster
  step complete; only skipping or a successful import advances progress.
- The School Structure step keeps rows inline and updates parent selectors
  without a page reload: houses feed dormitories, dormitories feed rooms, and
  coded programmes feed generated class groups. Programme presets include
  Agricultural Science, Business, General Arts, General Science, Home Economics,
  Technical Studies, and Visual Arts; operators assign each programme's code.
  Class groups use `{form}{code}` for one division and `{form}{code}{division}`
  for multiple divisions (for example `1AS` or `1AS1`, `1AS2`). Add-row controls
  append drafts locally without submitting the wizard; trailing SVG discard
  controls are available for draft rows but omitted from persisted house rows.
  Structure duplicates are checked case-insensitively within the current
  submission using each type's natural key; matching saved records remain
  reusable, while duplicate pending rows are flagged live and rejected on save.
- Focused regression tests are `platform_console.tests.test_onboarding_wizard`,
  `tenancy.test_services_onboarding`, and
  `tenancy.test_services_subscriptions`; run them with an isolated test database
  rather than the shared `schoolsystem.settings.tenancy_test` database.
- Onboarding verification also includes `manage.py check`,
  `makemigrations --check --dry-run`, `npm run test:js`, and a Tailwind build
  directed to a temporary output file.

## Platform Console — Phase 3 Billing

- Phase 3 adds billing list/detail/rate-card screens plus invoice generation,
  issue, paid, cancel, print, and overdue tracking. `TenantInvoice.due_date`
  is stored in migration `0009`; invoices default to the billing period end
  when no explicit due date is supplied.
- Shared billing logic lives in `tenancy/services/subscriptions.py` and
  `tenancy/services/invoicing.py`. CLI invoice calculations and lifecycle
  actions delegate to shared invoicing functions; plan defaults and SMS package
  presets are shared with the subscription command.
- `run_periodic_job platform-invoices-overdue` marks issued invoices overdue
  once their due date is before the run date. Cancelled and paid invoices are
  excluded. Web actions remain public-schema-only and audited.
- **Verified 2026-12-03 (billing role changed by `D30`):** Billing staff may
  create and issue invoices, record payments and add SMS top-ups; other billing
  writes are for owners. Invoice generation
  validates date order and serializes same-tenant creation in both web and CLI
  paths; issue/cancel re-read and lock the invoice before changing its state.
  Focused coverage lives in the platform console billing, tenant, and onboarding
  tests plus `tenancy.test_services_invoicing` and
  `tenancy.test_platform_commands`.
- **Verification:** `manage.py check` passed; 19 focused platform/billing tests
  passed against a uniquely named isolated PostgreSQL test database with Django's
  `ModelBackend`. A broader 55-test run exposed four unrelated profile-table
  errors from the tenancy test authentication backend and an existing CLI
  calculation expectation mismatch (GHS 2,500 actual vs GHS 3,017.50 expected).

## Platform Console — Phase 4 Support and Help

- Phase 4 adds public-schema `SupportTicket`, `SupportTicketMessage`, and
  `HelpArticle` models in migration `0016_support_ticket_help_article`;
  Phase 5 adds tenant requester/message identity snapshots in
  `0017_supportticket_requester_username`.
- `tenancy.services.support_access` owns support-token generation, verification,
  revocation, status, and audit behavior; the existing `support_access` CLI
  delegates to it and preserves its JSON/text output. Tokens remain bcrypt-hashed
  and are never stored in plaintext.
- `tenancy.services.tickets` owns ticket creation, assignment/status updates,
  response timestamps, internal notes, and help-article saves. The console
  exposes ticket, access-token, and article workflows under the Support
  navigation item. `platform_support` and `platform_owner` can mutate support
  records; billing operators retain read-only console access.
- Tenant-side support-ticket submission and a published help-reader page remain
  intentionally deferred to a later phase.
- **Verification:** focused support and support-access tests pass on an isolated
  PostgreSQL database; existing `SupportAccessCommandTests` remain green,
  `manage.py check` and tenancy migration drift checks pass, and template
  changes are validated with `npm run test:js` plus a temporary-output Tailwind
  build.

## Platform Console — Phase 5 Tenant Help and Support

- Phase 5 adds tenant-side Help & Support routes in `core/support_views.py` and
  `core/urls.py`, with forms in `core/support_forms.py` and templates under
  `templates/core/support/`. The sidebar exposes the feature to authenticated
  school staff.
- `SupportTicket.requester_username` and `SupportTicketMessage.author_username`
  are stored as tenant-local identity snapshots. Tenant queries are scoped by
  both the current tenant and requester username; tenant replies never write a
  foreign key to the public auth table. Operator internal notes are filtered out
  of tenant ticket detail responses.
- Published `HelpArticle` records are readable by school staff. Ticket
  assignment, status changes, internal notes, and article publishing remain
  operator-only in the Platform Console.
- **Verification:** four focused tenant-support tests pass on an isolated
  PostgreSQL database, covering submission/replies, cross-user and cross-school
  isolation, internal-note hiding, and published-article visibility.

## Platform Console — Shell and Overview

- The console uses a full-viewport flex shell with a collapsible desktop sidebar,
  a mobile drawer, a fixed command bar, and an independently scrolling
  `#main-content` region. Its persistent operator workspace retains the dark
  `#0b1120` sidebar, violet navigation accent, environment badge, and
  Light/Dark/System theme preference.
- The overview reads only public-schema platform models (`Tenant`, `Domain`,
  `TenantSubscription`, `TenantInvoice`, `PlatformAuditLog`, and the public
  `website.DemoRequest` model); never query tenant `core_*` models from this
  console. Keep demo-enquiry snapshots limited to school, region, status, and
  date rather than exposing contact details.
- `platform_console.views.dashboard.dashboard_view` owns the dashboard metric
  context; `platform_console.context_processors.platform_navigation` owns
  operator navigation, initials, role labels, environment, and overdue-invoice
  badge context. When adding console templates, preserve CSP nonces and use
  `request.csp_nonce` for inline scripts and styles.
- Verify with the focused platform dashboard/host-isolation tests and
  `website.tests.test_public_schema_safety` on isolated PostgreSQL test
  settings; also run `python manage.py check`, `npm run build`, and
  `npm run test:js`.
- **Verified 2026-12-02:** 16 platform dashboard/host-isolation tests passed
  on a unique tenancy-enabled test database with Django's `ModelBackend`;
  8 public-schema safety tests passed on a separate unique tenancy-off test
  database. Django checks, Tailwind build, 48 JavaScript tests, and
  `git diff --check` passed. The default role-aware auth backend currently
  attempts to load tenant-only `core.UserProfile` during public-schema session
  reloads; authentication backend changes were outside this approved UI scope.

## Phase 3 reliability and release boundaries

- SMS outcomes are application states, not provider reconciliation claims:
  `sent` means a provider reference was received and accepted by this application,
  `failed` means a confirmed provider/HTTP rejection, `queue_failed` means broker
  dispatch was unavailable, and `ambiguous` means acceptance could not be confirmed.
  Ambiguous deliveries are never automatically resent or refunded. Stale processing
  deliveries become ambiguous and require operator reconciliation. The public
  SMSOnlineGH documentation inspected for this project did not verify a status-lookup
  or provider-side idempotency endpoint, so reconciliation must not be invented.
- Administrators can inspect ambiguous SMS deliveries and their provider references,
  attempts and stored errors in Django admin. Use the SMS transaction reservation
  entries together with the delivery record before any manual wallet decision.
  Manual reconciliation procedure: confirm provider evidence through the provider
  portal/support, then have an authorised platform operator record the decision;
  never retry or refund an uncertain delivery automatically. Reserved balances remain
  intentionally unresolved until that authorised procedure completes.
- Export lease updates require `worker_id`, `PROCESSING`, and a future
  `lease_expires_at`. A stale worker must stop on a lost lease and must not clear
  status, delete an archive, or mark failure after a newer worker owns the export.
- Tenant backups use `pg_restore -l` as archive verification only. A failed or
  unavailable verification is a failed backup result; it does not claim that a full
  database/media restore was performed. Scheduled backups count returned failed
  results and raised exceptions as errors. Real offsite and restore-liveness
  guarantees require configured infrastructure and restore drills outside this code.
- Offline roll-call retries preserve the original operation key only for an identical
  status and remarks payload. Changing status or remarks creates a new frontend key,
  and the backend rejects reuse of a key with conflicting stored payload data.
- Migration deployment sequence: migrations 0095, 0096 and 0097 are additive/
  table-additive changes. Apply migrations before starting new app or worker code,
  keep old instances stopped until migrations finish, then start new web/worker
  instances. 0095 adds roll-call replay records, 0096 only changes SMS choices,
  and 0097 adds nullable export lease fields. Mixed-version behavior cannot be
  considered fully verified until an explicit old-web/new-web and old-worker/new-
  worker staging rollout is exercised.
- **Phase 3.2 implementation verification (2026-12-11):** broker dispatch
  failures now remain durably `QUEUE_FAILED`; ambiguous provider handshakes no
  longer become definitive rejection; admin SMS resolution actions require
  either a usable provider reference for delivered resolution or an explicit
  reject action, with idempotent billing keys and platform audit records. Student
  ID exports use per-worker attempt archive names and publish only when the
  worker still owns the active lease. Offline roll-call fetches return explicit
  JSON conflicts and retain 409 operations in local storage. Backup offsite
  errors retain sanitised diagnostic text. Verified: Django check, `git
  diff --check`, 15 offline queue JS tests, 23 focused SMS/cache/export tests,
  7 mobile roll-call tests, and 5 backup command tests (tenant-enabled cases
  skipped by the scratch settings). Tenant-enabled restore and real offsite
  verification remain separate staging checks.

## Headmaster Role (2026-12-25, D36)
- `StaffRole.HEADMASTER` passes every `ADMIN` check: `UserProfile.has_role(StaffRole.ADMIN)` and `is_admin` are true for it, and each role tuple in `core/permissions.py` that has `ADMIN` has it too. Never compare `profile.role == StaffRole.ADMIN` to mean "administrator"; use `has_role` or `is_admin`.
- Final decisions ask `core.services.headmaster`: `has_final_say(user)`, `lacks_final_say(user)` (an administrator in a school with an active Headmaster) and `require_final_say(user, action)`. `UserProfile.has_final_say` is cached on the instance, so refetch the user after changing roles in a test.
- Approvals, reviews and alerts follow one set of rules (`D37`): `UserProfile.must_leave_to_another_approver` blocks approving your own ordinary exeat request in `approve_exeat` and the queue, but not in `Exeat.clean`, so older passes still save. Alerts naming a student go through `core.permissions.users_who_may_see`. Extra beds over seven days in a run need the final say (`DormitoryCapacityException._run_length`). Tests: `core.test_conflict_free_rules`.
- Every route that changes a staff account must call `require_account_change(actor, target=..., new_role=...)`.

## Staff Invitations (2026-12-25, D38)
- All rules are in `core/services/staff_invites.py`, for the website and the app. Never look a code up any other way: `open_invites()` decides which codes work (sender still an administrator, role still offered, campus chosen on purpose), and `join_school()` is the only place that turns a code into an account.
- The raw code is never saved. `create_invite` returns it only for `send_by="code"`. For SMS, `SMSDelivery.message` holds `HIDDEN_CODE` and `send_sms_delivery_task` calls `sms_with_new_code` just before sending. For email, `send_invite_email` makes it. Do not log or store either result.
- Waiting emails are sent by `dispatch-queued-sms-deliveries`, so there is no extra schedule.
- Uploads (`core/services/staff_invite_import.py`) wait in the sender's session between checking and sending, and every row is checked again when sending.
- A new role is offered for invitation automatically. Add it to `NEVER_INVITED` if it must not be.
- Tests: `core.test_staff_invites`, `core.test_staff_invite_sending`.

## Pop-up Forms That Keep What Was Typed (2026-12-26)
- Mark a settings pop-up form with `data-dialog-form` and its view with `@dialog_form` (outermost, `core/dialog_forms.py`). The view still uses `messages.error` and `redirect`; the decorator turns those into JSON for `static/js/config_dialog_forms.js`, which lists the reasons inside the open pop-up. Without JavaScript the redirect still works.
- Use `add_form_errors(request, form)` to report form errors, so general errors are not shown twice.
- The rooms list for student registration returns `needs_room`: true when the dormitory has any rooms, even if all are full. The room step uses it to match `StudentRegistrationForm.clean`.
- "Absent - review required" is still the stored label. Pages show plain "Absent" once no review is pending.
- Tests: `core.test_small_form_faults`, `static/js/config_dialog_forms.test.mjs`.

## Buttons That Fit the Current Workspace (2026-12-26)
- A person with two jobs keeps the authority of both, but `ActiveWorkspaceMiddleware` opens a page only in its own workspaces. Before showing a button on a page shared by several workspaces, check `_opens_in_workspace(request, route_name)` in `core/views.py`. `_mark_exeat_buttons` does this for exeat rows.
- When checking several exeats, pass `periods=active_periods()` to `evaluate_exeat_policy` so the calendar is read once.
- The app's transfer and re-admission endpoints (`core/api/views/student_status.py`) use the website's forms and `core.services.student_status`. Change the rules there, never in the endpoint.
- Tests: `core.test_portal_faults`, `core.api.tests.test_student_status`.

## Moved Passes and Form Master Exeats (2026-12-27, D41)
- `reschedule_exeat` checks the new dates with `evaluate_exeat_policy`. An approved exception covers only the periods saved in `Exeat.policy_evaluation["conflicts"]`. Emergency passes skip the refusal.
- A moved pass sends the `RESCHEDULED` SMS and WhatsApp message, once for each move.
- `form_class_ids(user)` in `core/permissions.py` lists the classes a Form Master has this year. `_exeats_for_workspace` uses it only in the `form_master` workspace.
- STOP on WhatsApp is obeyed even when two-way messaging, or WhatsApp itself, is switched off.
- `school_help_topics()` in `core/services/whatsapp.py` is the only way to list help questions: it leaves out the exeat one in schools without SHS or SHTS.
- `recurring_line_items()` in `tenancy/services/invoicing.py` prices both the setup quote and the invoice. Never price a plan anywhere else.
- `generate_invoice` refuses any period that overlaps an invoice that is not cancelled. An invoice with nothing to pay becomes Paid when issued.
- Tests: `core.test_remaining_audit_fixes`, `tenancy.test_services_onboarding`, `tenancy.test_services_invoicing`.

## Several Senior Housemasters and Optional Index Numbers (2026-12-28, D42 and D43)
- Never pick a Senior Housemaster with `.first()` on all of them. `senior_housemasters_for(student)` in `core/models.py` lists those who cover the student, their own campus first.
- `senior_housemaster_notice()` in `core/services/staff_invites.py` names the current ones when another is added. Nothing refuses a second one.
- `Student.index_number` is `""` when there is none, never `None`. `unique_student_index_number` ignores empty ones.
- `needs_index_number(class_group)` is the only level check. `Student.clean_fields` applies it to new students only, imports included, so that other saves are never stopped by it. `StudentRegistrationForm` applies it to edits too.
- Migration `0120` cannot be undone once a school has two Senior Housemasters or two pupils without a number.
- Tests: `core.test_senior_housemasters_and_index_numbers`.

## Admission Numbers, Prices While Billing and Failed Emails (2027-01-01, D44)
- `core/services/admission_numbers.py` is the only place that works out an admission number. It counts `Student.all_objects`, so students who left keep theirs.
- `StudentRegistrationForm.suggested_admission_no` holds the number the page filled in. The form swaps the number only when the one sent back is the same. `claim_admission_number` locks the `SchoolConfiguration` row, so call it inside the transaction that saves the student.
- The Admission Numbers pop-up posts to `core:school_identity_settings` with `settings_part=admission_numbers`.
- On Bill a class, `action=add_price` saves a price and reopens the preview. The class and term come from the address, never from the posted fields. It needs the final say (`D36`).
- `StaffInvite.email_error` keeps a short code, never the mail service's own message. The wording is in `EMAIL_ERRORS` in `core/services/staff_invites.py`.
- Every sidebar link in `templates/base.html` needs an icon, so that it still shows when the sidebar is collapsed.
- Test groups can run side by side when each process has its own `DATABASES["default"]["TEST"]["NAME"]`.
- Tests: `core.test_admission_numbers`, `finance.tests`, `core.test_staff_invite_sending`, `core.test_role_flows`.

## Gate Handover and Reopening Day (2027-01-02, D46 and D47)

- `resolve_handover` in `core/services/student_contacts.py` is the only check of who may collect. A web departure without a collector raises `HandoverRequired`; the API may still leave it out.
- The reopening list is `core/services/arrival_check.py`. Who is expected is worked out on each request; only arrivals are stored.
- `ArrivalCheck` allows one open list at a time (database constraint).
- The seven-batch plan is in `docs/ROADMAP.md`.

## Speak-up Box (2027-01-02, D48)

- `core/services/speak_up.py` is the only place that decides who reads a report. Never add a count, alert or audit entry that would tell the Headmaster about an `about_headmaster` report.
- The public page is `core:speak_up_public` and stores nothing about the sender. Do not add fields that would.
- Tests: `core.test_speak_up`.

## Setup Workbook (2027-01-02, D49)

- `core/services/setup_workbook.py` runs every sheet in one transaction and rolls back to check. Anything sent outside the database from an import must wait for `transaction.on_commit`.
- `PastResult` holds results from before SUKORA. `record_opening_balance` in `finance/services.py` is the only way to enter a balance brought forward.
- Tests: `core.test_setup_workbook`.

## Health Alerts and Medicines (2027-01-02, D50)

- `core/services/health.py` is the only place that decides who sees what. Care staff get `shared_alerts`, which templates must render as condition and `care_note` only.
- Never put a condition, note or medicine into an audit summary, notification or SMS.
- Tests: `core.test_health_records`.

## Cumulative Record Card (2027-01-02, D51)

- `core/services/pupil_record.py` builds the card. It is worked out on each request; only the conduct comment and activities are stored.
- Tests: `core.test_pupil_record`.

## Parent Sign-in (2027-01-02, D52)

- `core/services/parent_portal.py`. Parents have no user account: the session holds the phone number and the school's schema, and the children are looked up on every request.
- The text is stored with the code hidden. `core.tasks.send_sms_delivery_task` makes the code as it sends.
- Off by default (`SchoolConfiguration.parent_sign_in_enabled`). Tests: `core.test_parent_portal`.

## Mobile Money (2027-01-02, D53)

- `finance/online.py` talks to Paystack. `finance.OnlinePayment` is the attempt; a `finance.Payment` is made only after verification.
- Keys are environment variables, one per school. Webhook: `/payments/paystack/webhook/`.
- Not yet tried against Paystack itself. Tests mock the network: `finance.test_online`.
- Tests: `core.test_gate_handover`, `core.test_arrival_check`.
