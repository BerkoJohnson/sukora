# SUKORA Phase 0 — Repository Traceability Audit

- **Status:** Discovery complete; **P0.1/P0.2 test baseline & CI verified green (2026-12-14); D-A / P0.3 Option A commercial & entitlement migration implemented (2026-12-15 / Decision D10); P1 boarding-pilot stabilization tranche implemented and verified (2026-12-15)**; deployment checks remain.
- **Date:** 2026-12-15 (P1 verification update)
- **Workspace:** `C:\RebuildEden\django\sukura`
- **Branch / HEAD at audit close:** `feature/platform-console-phase-0` / `b2e0565`
- **Source of truth:** `SUKORA_MASTER_SPEC.md` (1,772 lines)
- **Scope:** Map every material requirement in the master specification to the
  code, tests, documentation, or verified absence in this repository; record the
  test baseline; propose a prioritised implementation plan for approval.

> **No application code, billing configuration, or existing behaviour was
> changed to produce this audit.** The only new file is this document;
> `PROJECT_CONTEXT.md` was updated with a short durable orientation note. The
> working tree also contains a pre-existing one-line change to
> `static/css/output.css`; it was not made or reverted by this audit. No commit
> or push has been made by the audit.

---

## 1. Executive summary

### 1.1 What is genuinely strong today

The repository is a mature **SHS/SHTS boarding-school application**, not a
greenfield prototype. Verified end-to-end strengths:

1. **Boarding operations:** houses, dormitories, rooms, beds, capacity
   exceptions, allocation, occupancy reporting, and placement audit events.
2. **Exeat and gate movement:** request, review, approval, guardian decision,
   departure, return, reconciliation, rescheduling, cancellation, late-return
   escalation, and audit history.
3. **Roll call:** dormitory-scoped sessions, present/absent/on-exeat marks,
   completion, voiding, absence follow-up, and post-closure corrections with
   evidence and second approval.
4. **Discipline and welfare basics:** disciplinary records, teacher incident
   reports, disputes, sickbay visits, and restricted medical role access.
5. **Communications:** production-quality SMS and WhatsApp Cloud API services
   with delivery records, deduplication, quotas, opt-out registers, emergency
   broadcast approval, and second-person review.
6. **Academic core for SHS:** timetable generation and conflict rules, lesson
   and class attendance, SBA/examination marks, A1–F9 grading, report cards,
   broadsheets, and progression records.
7. **Student identity:** CR80 ID cards, portrait normalisation, private export
   storage, and a privacy-safe public QR check.
8. **Platform operations:** schema-per-tenant provisioning, domains,
   subscriptions, invoices, feature entitlements, support tickets, time-limited
   support access, tenant backup/restore commands, and a platform console.
9. **API surface:** 124 `/api/v1/` paths with tenant-bound auth, idempotency
   keys, rate limiting, capability discovery, and documented contract gaps.
10. **Public website:** separate marketing host, demo-request capture with rate
    limiting, and explicit "not included" statements.

### 1.2 What is structurally absent or insufficient

| Area | Position |
|---|---|
| **School configuration** | `SchoolConfiguration` now stores legal and display identity, enabled levels, ownership, residency mode, language, timezone, currency, and locale; policies, approval hierarchies, notification templates, and document templates remain absent. |
| **Non-SHS levels** | `AcademicTerm.LevelChoice`, `ReservedPeriod.LevelScope`, and explicit `ClassGroup` level/grade/stream fields support KG, Primary, JHS, SHS, and SHTS. Legacy SHS name parsing remains a fallback. |
| **Admissions** | Staff-recorded applications, document checklists, decisions, and registration exist. Online enquiries/applications, offers, official transfer documents, duplicate merge, and effective-dated status history are absent or partial. |
| **Finance** | Prices, student bills, hand-recorded payments, receipts, arrears, approvals, and daily cash closing exist (`finance`, `D23`). Online payments, budgets, expenses, suppliers, and period reports do not. The `tenancy` billing models are platform-subscription billing, not school fees. |
| **Payments** | No Ghana payment-provider adapter, callback processing, invoice matching, exception queue, or settlement reconciliation. |
| **HR** | Staff accounts, roles, invites, teacher attendance, and assignments exist. Employment status, qualifications, leave, payroll, onboarding/offboarding checklists, and staff history are absent. |
| **Guardian portal** | Guardians are contact records. There is no guardian login, invitation lifecycle, scoped access, consent acceptance, or revocation. |
| **Optional modules** | Feeding/canteen, transport, library, inventory/procurement/assets, workshops, and alumni are absent. |
| **Multi-campus** | Tenant-local `Campus` records can be assigned to classes, houses, students, admissions, and staff. Non-admin staff assigned to a campus are limited to it server-side (`O-008` / `D11`; remaining gaps are listed in `PROJECT_CONTEXT.md`). Separate tenants are still separate schools. |
| **MFA / malware scanning** | Not implemented. Upload extension/size validation exists; no malware scanner. |
| **Offline transactions** | Only a static-asset PWA shell and a local-storage roll-call queue. No certified offline workflow, device enrolment, encryption, or conflict resolution. |
| **Commercial model** | Option A implemented under **D10** (`tenancy/feature_defaults.py`, `tenancy/migrations/0019_option_a_commercial_catalog.py`, `tenancy/services/{invoicing,subscriptions,onboarding}.py`, `website/pricing.py`): all software modules included across every band at GH₵0 add-on cost, paid-band staff caps removed, `Student.status == ENROLLED` census snapshotted in invoices, Founding Pilot freeze preserved, `PRICING_PUBLIC_ENABLED=False` gated until launch sign-off. |

### 1.3 Requirement inventory tally

Across the 344 requirement rows in section 4 (optional modules are grouped at
module level):

| Status | Rows |
|---|---:|
| Implemented | 165 |
| Partial | 123 |
| Missing | 50 |
| Blocked | 3 |
| Unverified | 3 |

The tally is a planning indicator, not a completion percentage: a "Partial"
row can represent a small gap (for example, a missing language variant) or a
large one (for example, no fee ledger). The per-domain tables carry the actual
evidence and gap.

### 1.4 Baseline verification — P0.1 / P0.2 Repaired (2026-12-14 Stage 1A / Stage 1B)

Initial audit discovery baseline (prior to P0.1/P0.2):
- `manage.py test core tenancy website schoolsystem --settings=schoolsystem.settings.test`: **1,736 tests; 33 failures, 49 errors, 54 skipped** (`6,748s`)
- `manage.py test tenancy --settings=schoolsystem.settings.tenancy_test`: **185 tests; 4 failures, 48 errors, 27 skipped** (`2,792s`)

**Post-repair isolated full-suite verification (2026-12-14):**

| Check | Result |
|---|---|
| `manage.py check --settings=schoolsystem.settings.test` | `0` issues (`0` silenced) |
| `manage.py check --settings=schoolsystem.settings.tenancy_test` | `0` issues (`0` silenced) |
| `makemigrations --check --dry-run --settings=schoolsystem.settings.test` | No changes detected |
| `npm run test:js` | **61/61** pass (`8` suites) |
| `npm run build` & `npm run build:site` | Pass (`git diff -- static/css/site.css` empty) |
| Single-school full suite (`core website schoolsystem tenancy.test_create_school_user tenancy.test_roster_import_command tenancy.test_school_setup_commands tenancy.test_tenant_wizard`, inheriting `schoolsystem.settings.test`) | **1,622 tests in 609.845s; 0 failures, 0 errors, 5 skipped** (4 `core.test_tenant_support` + 1 `core.test_admissions.AdmissionApplicationTenantIsolationTests` requiring `tenancy_test`) |
| Multi-tenant full suite (`tenancy platform_console core.test_tenant_support`, inheriting `schoolsystem.settings.tenancy_test`) | **273 tests in 935.688s; 0 failures, 0 errors, 27 skipped** (single-school CLI/schema tests covered by the single-school suite) |

The P0.1 / P0.2 test baseline, CI repair, and **P0.3 (`D-A` / `D10`) Option A commercial & entitlement migration** are now implemented and verified. Next priority track is **P1** (SHS/SHTS boarding pilot hardening).

### 1.5 Highest-priority defects found *(Updated 2026-12-14)*

1. **`Student.save` crashes on a common path** *(Resolved — covered by `core/test_public_token_expiry.py`)*.
2. **Closed-year exeat cancel/reject returns 500** *(Resolved — passing in full single-school suite)*.
3. **SHS3 completion is not idempotent** *(Resolved — passing in full single-school suite)*.
4. **Sensitive roll-call correction approval** *(Resolved — passing in full single-school suite)*.
5. **Tenant test database/schema setup & public-schema auth** *(Resolved — fixed via `tenancy/testing.py` `create_public_tenant`, `PrefetchStaffAuthBackend` public-schema short-circuit in `core/auth_backends.py`, `_DisposableTenantSchemaTestCase.tearDown()` schema/row cleanup, `_fixture_teardown()` in `tenancy/postgres_integration.py`, `LocMemCache` + DB sessions + `MD5PasswordHasher` in `schoolsystem/settings/{test,tenancy_test}.py`, and split CI in `.github/workflows/tenant-postgres-integration.yml`)*.

---

## 2. Verification baseline and method

### 2.1 Environment

- Python 3.12 virtual environment recreated in `sukura`; `requirements.txt`
  installed; `npm install` completed.
- PostgreSQL 18 running; the configured `.env` database connects.
- `.venv`, `node_modules`, `staticfiles`, caches, and `*.dump` were not copied
  from the source checkout; they were recreated locally.

### 2.2 Commands executed

```powershell
.\.venv\Scripts\python.exe manage.py check --settings=schoolsystem.settings.test
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py test core tenancy website schoolsystem --settings=schoolsystem.settings.test --noinput
.\.venv\Scripts\python.exe manage.py test tenancy --settings=schoolsystem.settings.tenancy_test --noinput
npm run test:js
```

### 2.3 Test-failure taxonomy

The 82 non-passing core-suite outcomes and 52 tenancy-suite outcomes are not 134
independent product defects. Verified clusters:

| Cluster | Observed evidence | Interpretation |
|---|---|---|
| Local `settings` import in `Student.save` | 2 `UnboundLocalError` tracebacks; latent on enrolled-status transitions | **Real bug**; fix first |
| `TENANCY_ENABLED=true` required by model validation | 10 `ValidationError` outcomes under `schoolsystem.settings.test`, which forces tenancy off | Test-environment mismatch; tenancy models must not be exercised under single-school settings, or the guard must be explicit in fixtures |
| `migrateschema` unavailable | 4 `KeyError: 'migrateschema'` outcomes under the single-school test settings, where `django_pgschemas` is not installed | Test-environment mismatch |
| Tenant schema/table setup | `relation "core_student" does not exist`, `relation "core_house" does not exist`, `cannot truncate a table referenced in a foreign key constraint` | Tenancy test harness/DB lifecycle defect |
| Patch targets not imported | `module 'tenancy.management.commands' has no attribute 'tenant_wizard'`, `_school_setup`, `_roster_import`; `ModuleNotFoundError` for command modules | Test isolation/import-order defect; the command files exist and `manage.py help` lists them |
| Stale expectations | CSP `style-src 'self' 'unsafe-inline'`; plan-default registration; dashboard/report text and template assertions | Test drift from later feature work |
| Candidate product regressions | Closed-year exeat 500s; SHS3 completion; sensitive correction second approver; guardian decision update restriction | Triage individually; do not blanket-update tests |

The tenancy suite took **2,792 seconds (~46 minutes)** and the full suite
**6,748 seconds (~1 h 52 min)** on this machine. This is itself a delivery
constraint: a red suite that takes hours will not be run before every change.

### 2.4 Stage 1A / Stage 1B Post-Repair Verification (2026-12-14)

After applying P0.1/P0.2 harness speed/isolation updates (`MD5PasswordHasher`, per-profile `LocMemCache`, database sessions), test-fixture schema/cleanup repairs (`tenancy/testing.py`, `core/auth_backends.py`, `tenancy/test_postgres_integration.py`, `tenancy/postgres_integration.py`, `platform_console/tests/*`), CI workflow splitting (`.github/workflows/tenant-postgres-integration.yml`), and stale-assertion/time-of-day alignment across approved `core`/`tenancy` test modules:

```powershell
# Single-school isolated suite (~10.2 min, 11x faster): 1,622 ran, 0 failures, 0 errors, 5 skipped
.\.venv\Scripts\python.exe manage.py test core website schoolsystem tenancy.test_create_school_user tenancy.test_roster_import_command tenancy.test_school_setup_commands tenancy.test_tenant_wizard --settings=schoolsystem.settings.test --noinput

# Multi-tenant isolated suite (~15.6 min, 3x faster): 273 ran, 0 failures, 0 errors, 27 skipped
.\.venv\Scripts\python.exe manage.py test tenancy platform_console core.test_tenant_support --settings=schoolsystem.settings.tenancy_test --noinput
```

System checks (`check` on both settings modules: 0 issues), `makemigrations --check --dry-run` (No changes detected), `npm run test:js` (`61/61` pass), `npm run build`, and `npm run build:site` (`static/css/site.css` unchanged) all pass. Option A commercial/billing files (`tenancy/feature_defaults.py`, `tenancy/services/subscriptions.py`, `website/pricing.py`, `DECISIONS.md`) were intentionally untouched pending `D-A`.

---

## 3. Traceability method and status vocabulary

Each requirement below has a stable ID using the namespaces recommended by
specification §17. Evidence is file/service/function based. Status meanings:

- **Implemented** — the workflow exists end to end in code, with tests or a
  verified UI/API path, and no material gap for the stated requirement.
- **Partial** — a model, service, screen, or API exists, but a stated capability,
  role boundary, audit control, or acceptance path is missing.
- **Missing** — no implementation found after searching models, services, views,
  URLs, templates, API routes, and tests.
- **Unverified** — code exists but end-to-end evidence (client acceptance,
  production deployment, official format validation, drill) is absent.
- **Blocked** — requires a product, legal, or commercial decision before safe
  implementation.

"Implemented" is deliberately conservative. A model or route alone is not
treated as a completed requirement.

---

## 4. Requirement traceability

### 4.1 School administration and configuration (SCH)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| SCH-01 | Legal/operating and display name | Implemented | `SchoolConfiguration.legal_name`, `name`, and `short_name` configure legal and displayed identity. |
| SCH-02 | School identifiers | Implemented | `SchoolConfiguration.school_code` and `ges_code` store school identifiers. |
| SCH-03 | School levels KG/Primary/JHS/SHS/SHTS or combination | Implemented | `SchoolConfiguration.enabled_levels`, expanded calendar scopes, and explicit `ClassGroup.school_level`/`grade_number` support the five levels; legacy SHS names remain readable. |
| SCH-04 | Ownership/management category | Implemented | `SchoolConfiguration.ownership_category` stores the configured category. |
| SCH-05 | Day/boarding/mixed status | Implemented | `SchoolConfiguration.residency_mode` and optional campus overrides constrain active student residency; mixed remains the compatibility default. |
| SCH-06 | Academic calendar, terms, holidays | Partial | `AcademicYear`, `AcademicTerm` (three terms plus two semesters, for any level or class year); records and totals follow every active calendar (`D21`); no holiday/calendar-event model. |
| SCH-07 | Curriculum and assessment configuration | Partial | `Programme`, `Department`, `Subject`, `SubjectAllocation`, `Assessment` weights; no configurable curriculum framework or grade scale. |
| SCH-08 | Programmes, departments, classes, streams | Partial | `Programme`, `Department`, `ClassGroup`; streams are encoded in `ClassGroup.name`; no `Stream` entity. |
| SCH-09 | Campus/site hierarchy | Implemented | `Campus` records can be assigned to classes, houses, students, admission applications, and staff profiles; deletion is blocked while referenced. Campus-scoped server-side authorization (`O-008` / `D11`) restricts non-admin campus-assigned staff across Web views, REST API endpoints, search, admissions, gate, sick bay, roll call, housing, and reports. |
| SCH-10 | Language, timezone, currency, locale | Implemented | `SchoolConfiguration.language_code`, `timezone`, `currency`, and `locale` are school-configurable. |
| SCH-11 | Contact channels and notification preferences | Partial | Phone/address on `SchoolConfiguration`; SMS/WhatsApp configs exist; no per-school channel preference matrix. |
| SCH-12 | Enabled operational workflows | Partial | Six canonical entitlement groups and feature flags; workflow-level enablement (for example day-school mode) is not modelled. |
| SCH-13 | School policies and approval hierarchies | Partial | Approval rules are hardcoded in `core/permissions.py` and `OperationalSettings`; no configurable policy/approval model. |
| SCH-14 | Branding and document templates | Partial | Logo and ID-card layout/format only; no letterhead or document-template versioning. |
| SCH-15 | Numbering and reference sequences | Partial | Invoice numbering in `tenancy/services/invoicing.py`; student admission/index numbers are manually entered (or copied from index); no school-configurable sequence engine. |
| SCH-16 | Configurable notification templates | Missing | SMS copy is constructed in services; WhatsApp help topics are configurable, but there is no general message-template model with versions/languages. |
| SCH-17 | Feature configuration by school type/need | Partial | Plans set the commercial groups, and the school's levels hide SHS-only features, roles, and fields (`D24`). Shared pages follow the same rule. |
| SCH-18 | Change history and configuration audit | Implemented | `ConfigurationAuditLog`, `AuditEvent`, platform `PlatformAuditLog`; verified views record changes. |
| SCH-19 | Grading scales, assessment categories, promotion rules | Partial | Grades follow the class's level, and schools can edit the KG, Primary, and SHS/SHTS scales in Django Admin (`D20`); promotion logic in `core/services/student_progression.py`; no configurable assessment-category or promotion-rule model. |

**Acceptance check:** a school administrator cannot yet configure a new
academic year and class structure for KG/Primary/JHS without code changes, so
§4.1 acceptance is **not met**.

### 4.2 Admissions, enrolment and student lifecycle (ADM)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| ADM-01 | Enquiries | Missing | No enquiry model; the public website captures demo requests, not school admissions enquiries. |
| ADM-02 | Applications | Partial | Staff-recorded `AdmissionApplication` only; no online parent/guardian application. |
| ADM-03 | Applicant profile and document checklist | Implemented | `AdmissionApplication`, `AdmissionDocumentRequirement`, `AdmissionApplicationDocument` with receipt/verification state. |
| ADM-04 | Admission decision and offer | Partial | Statuses `pending/accepted/declined/registered` and decision reason; no offer letter, acceptance deadline, or offer response. |
| ADM-05 | Admission/index number generation under school rules | Partial | Required unique fields; import can copy index to admission number; no configurable generation sequence. |
| ADM-06 | Enrolment and class/stream allocation | Partial | Registration creates `Student` and can allocate class/room; no stream model; allocation rules are SHS-oriented. |
| ADM-07 | Guardian capture and relationship designation | Partial | Application captures one guardian name/phone; `Student` links primary and secondary `Guardian`; no relationship type. |
| ADM-08 | Student photo and required documents | Partial | Photo validation/normalisation and document checklist; documents are status records, not stored files. |
| ADM-09 | Transfer-in and transfer-out | Partial | `StudentStatusRequest` records the reason, date, destination, and decision; admission applications record the previous school (`D22`). No official transfer document. |
| ADM-10 | Class progression/promotion | Implemented | `StudentProgressionRecord`, `core/services/student_progression.py`, promotion preview/confirm UI/API. Covers KG, Primary, JHS, SHS, and SHTS (`D18`). |
| ADM-11 | Withdrawal, completion, graduation | Partial | Withdrawal has a request, exit checks, and an administrator's decision (`D22`). Completion uses the rollover; Graduated is still set in Django Admin. |
| ADM-12 | Re-admission | Implemented | Transferred and withdrawn students return on the same record with a new class and bed (`core/services/student_status.py`, `D22`). |
| ADM-13 | Status history with effective dates | Partial | Completed `StudentStatusRequest` rows date each exit and return, and progression records date promotion and completion. Changes made before `D22`, and Graduated or Archived, have no dated entry. |
| ADM-14 | Bulk import with preview, validation, duplicates, error report | Implemented | `core/services/student_import.py`: CSV/XLSX parse, preview token, duplicate admission/index detection, row-level errors, commit. |
| ADM-15 | Controlled corrections and audit history | Partial | Admin edits and placement changes are audited; no general correction-request workflow for student identity fields. |

### 4.3 Student information system (SIS)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| SIS-01 | Identity and demographics | Implemented | `Student` identity fields, photo, gender, DOB. |
| SIS-02 | Admission and enrolment history | Partial | Current admission fields plus progression records; no full effective-dated enrolment history. |
| SIS-03 | Level, programme, class, stream | Partial | Programme/class exist; classes store explicit level, grade, and stream; older SHS classes may still derive them from the name. |
| SIS-04 | Guardians and emergency contacts | Partial | Primary/secondary guardian FKs and phones; no emergency-contact entity or relationship type. |
| SIS-05 | Attendance and assessment summaries | Partial | Student record and teaching dashboards expose summaries; not a single authoritative SIS summary with definitions. |
| SIS-06 | Boarding/house allocation | Implemented | `house`, `dormitory`, `room`, `bed_number`, placement audit. |
| SIS-07 | Welfare, discipline, health with access boundaries | Partial | Discipline and sickbay are role-gated; no field-level access or safeguarding case boundary. |
| SIS-08 | Fee/account status references | Implemented | The student record links to the fees account for administrators (`D23`). |
| SIS-09 | Documents and portrait | Partial | Portrait and ID export; admission/status documents absent. |
| SIS-10 | Status and data-completeness indicators | Implemented | `_data_completeness_report` flags missing photo, placement, guardian data, etc. |
| SIS-11 | Configurable mandatory fields by level | Missing | Form/model validation is global; no per-level mandatory-field configuration. |
| SIS-12 | Duplicate detection and safe merge | Partial | Import detects duplicate admission/index numbers; no interactive duplicate search or merge workflow. |
| SIS-13 | CSV/XLSX import/export with validation | Implemented | Student import and report exports (CSV/XLSX/PDF). |
| SIS-14 | Student profile change history | Partial | `AuditEvent` snapshots for admin edits/placement; no dedicated field-level history UI. |
| SIS-15 | Restricted fields and field-level access | Partial | Role/view restrictions and medical role scoping; no field-level permission layer. |
| SIS-16 | ID card generation and privacy-safe QR | Implemented | `StudentIDExport`, CR80 template, private storage, public token endpoint with expiry. |
| SIS-17 | Record archival and retention policy | Blocked | `docs/RETENTION_AND_DISPOSAL.md` and D1 forbid deletion until an approved schedule exists; no archival state. |

### 4.4 Parent and guardian relationship management (GUA)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| GUA-01 | Multiple guardians per student | Implemented | Main and second guardian on `Student`, plus any number of `StudentContact` rows (`D27`). |
| GUA-02 | One guardian linked to multiple students | Implemented | `Guardian.dependents` / `secondary_dependents`. |
| GUA-03 | Relationship type | Implemented | `StudentContact.relationship`, per child (`D27`). |
| GUA-04 | Primary and emergency contact designations | Implemented | Main and second guardian, plus `StudentContact.emergency_order` (`D27`). |
| GUA-05 | Permitted pickup/collection authority | Implemented | `StudentContact.can_collect`, shown to class teachers and the gate, with history (`D27`). No daily log of who collected each child. |
| GUA-06 | Communication channels and preferences | Partial | Phone, alternate phone, WhatsApp opt-in; no per-channel preference or language. |
| GUA-07 | Consent/notice records and opt-out | Partial | WhatsApp consent timestamp/actor and `SMSOptOut`; inbound STOP/START automation is available, but no general consent/notice register. |
| GUA-08 | Verified contact details and verification history | Implemented | Staff record that a number was checked; a changed number needs a new check. History is in `AuditEvent` (`D27`). |
| GUA-09 | Restricted-contact/safeguarding flags | Implemented | Administrators block a person for one child; `core/services/student_contacts.py` enforces it (`D27`). |
| GUA-10 | Guardian portal/mobile identity lifecycle | Missing | No guardian account, invitation, terms acceptance, or revocation. |
| GUA-11 | Guardian scoped access to authorised students | Missing | No guardian authentication or scoped data access. |
| GUA-12 | Change requests and school verification | Missing | No guardian-initiated change-request workflow. |

**Guardrail:** public guardian exeat decision links are scoped, minimal, and
rate-limited, but the student QR token is a rotatable UUID rather than a signed
short-lived token; expiry is optional. This is acceptable only while the public
endpoint exposes minimal data.

### 4.5 Staff, HR and workforce administration (HR)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| HR-01 | Staff profile, employment status, contact | Partial | `User`, `UserProfile`, `StaffInvite`; no employment status, contract dates, or HR contact record. |
| HR-02 | Job title, department, category, qualifications | Partial | `UserProfile.role`, `department`, `is_teacher`; no job title, staff category, or qualifications. |
| HR-03 | Subject/class/house/campus assignments | Partial | `SubjectAllocation`, `FormMasterAssignment`, `HouseMaster`, roll-call dormitories, and `UserProfile.campus`. |
| HR-04 | Leave and absence records | Missing | Exeat leave is student movement, not staff HR leave. |
| HR-05 | Timetable and workload | Implemented | Teacher timetable, `TeacherClassification`, workload/capacity checks in timetable services. |
| HR-06 | Staff attendance | Implemented | `TeacherAttendance`, department attendance sheets, academic-head dashboard. |
| HR-07 | Payroll data or integration | Missing | No payroll model, export, or provider integration. |
| HR-08 | Onboarding/offboarding checklist | Partial | `StaffInvite` and account creation; no checklist, asset return, or offboarding workflow. |
| HR-09 | Account provisioning and role assignment | Implemented | Staff invite/account views, role assignment, API configuration endpoints. |
| HR-10 | Staff activity and assignment history | Partial | `AuditEvent` and staff-activity report; no dedicated assignment-history entity. |

**Security check:** HR/salary data does not exist, so the sensitive-access
requirement cannot be tested yet. Existing staff role data is permission-gated.

### 4.6 Academic structure, curriculum and teaching (ACA)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| ACA-01 | Academic year and term | Implemented | `AcademicYear`, `AcademicTerm`. |
| ACA-02 | Curriculum framework and subject catalogue | Partial | `Department`, `Subject`, `Programme`, `SubjectAllocation`; no curriculum framework/versioning. |
| ACA-03 | Levels, programmes, departments, classes | Partial | Programmes/departments/classes exist for all five levels, with weekly periods set per class year (`D19`) and grades by level (`D20`). |
| ACA-04 | Subject selection and student allocation | Implemented | Students take their class's subjects. SHS and SHTS students can leave out electives or take subjects with another class (`StudentSubjectChoice`, `D25`). |
| ACA-05 | Teacher assignment and workload checks | Implemented | `SubjectAllocation`, `TeacherClassification`, timetable workload validation. |
| ACA-06 | Lesson/period structure | Implemented | `TimeTable`, `TimeSlot`, `Period`, breaks, double-period links. |
| ACA-07 | Timetable creation, validation, publishing | Partial | Generator, conflict validation, generation report; no explicit version/approval/publish lifecycle. |
| ACA-08 | Teacher and class timetable views | Implemented | Teacher workspace/class timetable views and print/export. |
| ACA-09 | Lesson attendance and teaching records | Implemented | `LessonAttendance`, `LessonAttendanceRecord`, topic/remarks. |
| ACA-10 | Curriculum coverage and lesson progress | Partial | Topic taught and remarks; no curriculum-item coverage tracking. |
| ACA-11 | School calendar and instructional days | Partial | Term dates; no holiday/instructional-day calendar. |
| ACA-12 | Subject/class teacher dashboards | Implemented | Teaching hub, academic-head dashboard, HOD views. |

### 4.7 Timetable management (TIM)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| TIM-01 | Configurable school days and periods | Implemented | `TimeTable` day/period configuration, `TimeSlot`. |
| TIM-02 | Breaks and non-instructional periods | Implemented | Break slots, `ReservedPeriod`, lesson start/end windows. |
| TIM-03 | Teacher availability | Implemented | `TeacherPreference`, conflict checks. |
| TIM-04 | Classroom/lab/workshop availability | Partial | Classroom/specialist-room allocation and capacity checks; no workshop entity. |
| TIM-05 | Subject frequency and consecutive-period constraints | Implemented | Max weekly slots per subject, double-period morphing. |
| TIM-06 | Class/stream conflicts | Implemented | Timetable conflict validation. |
| TIM-07 | Teacher double-booking prevention | Implemented | Generator and conflict tests. |
| TIM-08 | Room capacity and specialist constraints | Implemented | `validate_timetable_capacity`, room capacity. |
| TIM-09 | Manual editing with conflict detection | Implemented | Timetable studio and conflict errors. |
| TIM-10 | Versioning, approval and publishing | Missing | One `TimeTable` per academic year; no version/approval/publish state. |
| TIM-11 | Change notifications | Missing | No timetable-change notification workflow. |
| TIM-12 | Timetable export/print | Implemented | Timetable print/export views. |

### 4.8 Attendance and punctuality (ATT)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| ATT-01 | Daily attendance by class/stream | Implemented | `ClassAttendance`, `ClassAttendanceRecord`, teacher sheets. |
| ATT-02 | Lesson/period attendance | Implemented | `LessonAttendance`, `LessonAttendanceRecord`. |
| ATT-03 | Boarding roll call | Implemented | `RollCallSession`, `RollCallEntry`, dormitory scoping. |
| ATT-04 | Staff attendance | Implemented | `TeacherAttendance`, department sheets. |
| ATT-05 | Late arrival and early departure | Partial | Late-return incidents and gate movements for boarders; no general class late/early-departure record. |
| ATT-06 | Authorised absence and reasons | Implemented | Attendance statuses plus absence follow-up and roll-call correction reasons. |
| ATT-07 | Correction with reason and audit | Implemented | `RollCallCorrection`, `AuditEvent`; class/lesson attendance correction audit is less clear. |
| ATT-08 | Absence follow-up and guardian notification | Implemented | `RollCallAbsenceFollowUp` and SMS/notification paths. |
| ATT-09 | Analytics by student/class/subject/term/school | Partial | Attendance league/teaching dashboards; no unified attendance analytics across all dimensions. |
| ATT-10 | Printable registers and exports | Implemented | Muster sheets, report print/CSV/XLSX/PDF. |

**Guardrail check:** roll-call records retain marker, time, session, corrector,
and approver. Class/lesson attendance records retain teacher and timestamp, but
correction history is not as strong as roll call.

### 4.9 Assessment, examinations and report cards (ASM)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| ASM-01 | Configurable assessment types and weighting | Partial | `Assessment.classwork_percentage`/`exam_percentage`; only classwork/exam components; no arbitrary assessment-type catalogue. |
| ASM-02 | School-level grading scales | Implemented | `GradingScale`/`GradeBand` for KG, Primary, and SHS/SHTS; fixed NaCCA scale for JHS (`D20`). SHS A1 at 80 is not yet confirmed with WAEC. |
| ASM-03 | Continuous assessment and examination components | Implemented | `ClassWork`, `Examination`, `TotalAssessment` scaling. |
| ASM-04 | Marks entry with validation | Implemented | Score/max validation and services. |
| ASM-05 | Moderation and approval workflow | Implemented | Teachers submit marks and a second person approves or returns them (`core/services/mark_approval.py`, `D26`). |
| ASM-06 | Missing/absent/exempt handling | Implemented | Marks can be Absent (counts as 0) or Excused (left out). Blanks block submission (`D26`). |
| ASM-07 | Class/subject analysis | Partial | Broadsheets and teaching analytics; no configurable analysis pack. |
| ASM-08 | Report card generation | Implemented | Terminal report card service/templates. |
| ASM-09 | Termly and cumulative summaries | Partial | Terminal reports and progression; cumulative transcript/report is not a first-class output. |
| ASM-10 | Promotion/progression rules | Partial | Progression service covers all five levels (`D18`); rules are not configurable. |
| ASM-11 | Student and guardian access | Missing | No student/guardian login; staff print/share reports manually. |
| ASM-12 | Official or school-specific export templates | Partial | School report cards and broadsheets; no verified WAEC/GES export format. |
| ASM-13 | Audit trail for mark changes | Implemented | `MarkChange` keeps the old mark, new mark, person and time. Changes made before `D26` were not recorded. |

**Ghana caution:** term results are no longer labelled "WASSCE" (`D20`), but
the grades follow Ghanaian scales; there is no versioned official-document evidence or successful external validation in the
repository. Do not market these as WAEC/GES-compliant.

### 4.10 Fees, finance and accounting (FIN)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| FIN-01 | Fee categories and schedules by level/class/term/type | Implemented | Fees and prices per term, by school level, class year, and day or boarding (`finance`, `D23`). |
| FIN-02 | Student invoices and statements | Implemented | Bills per student, billed by class, with a printable statement (`finance/services.py`). |
| FIN-03 | Discounts, scholarships, sponsorships, concessions | Partial | Discounts and scholarships need an administrator's approval. No sponsor record that can be billed or pay for a group. |
| FIN-04 | Receipts and payment allocations | Implemented | Numbered receipts. Payments are shared across bills oldest first, worked out when read rather than stored. |
| FIN-05 | Arrears and ageing | Implemented | Who owes, grouped by how late the bill is and filtered by class. |
| FIN-06 | Credit notes/refunds with approval | Implemented | Bill cancellations, payment reversals, and refunds need an administrator's approval and stay on the record. |
| FIN-07 | Cash, bank, mobile-money recording | Implemented | Cash, bank, and mobile money are entered by hand; bank and mobile money need a reference. |
| FIN-08 | Bursar cashiering and daily reconciliation | Partial | Bursar role and daily cash closing with a note for any difference. No matching of bank or mobile money statements. |
| FIN-09 | Income and expenditure tracking | Missing | No ledger. |
| FIN-10 | Budgets and cost centres | Missing | No models. |
| FIN-11 | Suppliers and purchase records | Missing | No models. |
| FIN-12 | Financial reports and audit trail | Partial | Balances, arrears, cash closing, and finance audit events exist. No income report by period or export. |
| FIN-13 | Role separation for initiate/approve/reconcile | Partial | The bursar asks and an administrator approves. An administrator may approve their own request, and this is shown. |

### 4.11 Payment integrations and MoMo reconciliation (PAY)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| PAY-01 | Approved Ghana payment-provider adapter | Missing | No provider adapter. |
| PAY-02 | Provider reference and idempotent callback | Missing | No callback endpoint or provider transaction model. |
| PAY-03 | Student invoice matching | Missing | No student invoice domain. |
| PAY-04 | Unmatched/partial/duplicate payment queue | Missing | No exception queue. |
| PAY-05 | Refunds and reversals | Missing | No payment ledger. |
| PAY-06 | Reconciliation by provider/date/school account | Missing | No settlement/reconciliation model. |
| PAY-07 | Settlement comparison and exception handling | Missing | No provider settlement import. |
| PAY-08 | Audit log for manual allocation changes | Missing | No allocation domain. |

**Decision dependency:** provider selection, account ownership, fees,
settlement timing, callback security, and commercial terms are open per spec
§4.11. Do not implement against an assumed provider.

### 4.12 Communications and notifications (COM)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| COM-01 | In-app notifications | Implemented | `StaffNotification`, header alerts, notification feeds/API. |
| COM-02 | SMS | Implemented | `core/services/sms.py`, `SMSConfiguration`, `SMSDelivery`, provider adapter, quota/wallet. |
| COM-03 | WhatsApp Business Platform | Implemented | `WhatsAppConfiguration`, conversations/messages/delivery, Cloud API service, help topics. |
| COM-04 | Email | Partial | Staff invites, scheduled reports, and demo notices use Django email; no general guardian email campaigns. |
| COM-05 | Push notifications | Partial | `PushDevice` registration and API; no sender/provider integration. |
| COM-06 | Downloadable letters/notices | Partial | Report/ID-card print/export; no general letter/notice builder. |
| COM-07 | Approved message templates | Partial | WhatsApp help topics are configurable; SMS copy and email templates are code-defined. |
| COM-08 | Recipient targeting by class/level/house/role/student | Partial | Group SMS supports all boarders, house, form, form-in-house; no class/level/role/selected-student targeting in the web workflow. |
| COM-09 | Preview and recipient count before bulk send | Implemented | Group SMS preview, unreachable counts, cost estimate. |
| COM-10 | Permission/approval for sensitive or broad broadcasts | Implemented | Group SMS approval, emergency broadcast second-person review. |
| COM-11 | Delivery status and provider reference | Implemented | `SMSDelivery`, `WhatsAppDelivery`, provider references. |
| COM-12 | Retry policy and duplicate suppression | Implemented | Dedupe keys, retry/ambiguous-state handling. |
| COM-13 | Usage quota and cost tracking | Implemented | SMS wallet, usage summary, platform pricing. |
| COM-14 | Opt-out/suppression register | Implemented | `SMSOptOut` register and withholding; authenticated inbound STOP/UNSUBSCRIBE and START/UNSTOP updates are idempotent and audited. |
| COM-15 | Contact verification | Missing | No guardian contact verification state. |
| COM-16 | Message history and audit | Implemented | Campaign/delivery records and audit events. |
| COM-17 | Emergency broadcast and post-event review | Implemented | Emergency SMS service, review queue/decisions. |
| COM-18 | Separate transactional and promotional communication | Partial | Different workflows exist; no explicit consent/purpose category on messages. |
| COM-19 | Language/template variants | Missing | No message translation/variant model. |

**Deployment caveat:** SMS is intentionally disabled until provider, sender ID,
worker/scheduler, and quota controls are verified. "Queued" is not "delivered."

### 4.13 Boarding and hostel management (BRD)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| BRD-01 | Houses and dormitory blocks | Implemented | `House`, `Dormitory`, house-master assignment. |
| BRD-02 | Rooms and beds | Implemented | `DormitoryRoom`, `bed_number`, bunk validation. |
| BRD-03 | Capacity and occupancy | Implemented | Capacity checks, occupancy views, dashboard metrics. |
| BRD-04 | Male/female dormitory configuration | Implemented | `Dormitory.gender`, student/dormitory gender validation. |
| BRD-05 | Approved capacity exceptions | Implemented | `DormitoryCapacityException` with approver, reason, start/end, cancellation. |
| BRD-06 | Student house/room allocation | Implemented | Allocation services/views, bulk room assignment, placement audit. |
| BRD-07 | Boarding reports and occupancy views | Implemented | Boarding reports, occupancy dashboard, room register, demographics. |
| BRD-08 | Boarding admission and status management | Partial | `Student.residency` and status; no dated boarding-status history/approval workflow. |
| BRD-09 | Housemaster/tutor assignment | Implemented | `HouseMaster`, senior-housemaster flag, roll-call dormitory assignments. |
| BRD-10 | Bed allocation and movement history | Partial | Placement changes are `AuditEvent` snapshots; no dedicated allocation-history table or timeline UI. |
| BRD-11 | Room inspections and maintenance issues | Missing | Roll-call "inspection" is attendance inspection, not room condition/maintenance. |
| BRD-12 | Boarding inventory and student property records | Missing | No models. |
| BRD-13 | Leave/return calendar | Partial | Exeat scheduling/list views; no consolidated boarding leave calendar. |
| BRD-14 | House-level notices and welfare checks | Partial | House-scoped group SMS and welfare/infirmary report; no house notice board or welfare-check workflow. |
| BRD-15 | Boarding incident and escalation workflow | Partial | Discipline and late-return incidents; no boarding-specific incident model. |
| BRD-16 | Boarding fee reference/invoice link | Partial | Boarding prices are billed to boarders. A bill is not linked to a bed or dormitory. |
| BRD-17 | Boarding dashboards and occupancy forecasting | Partial | Dashboards/occupancy; no forecasting. |

### 4.14 Exeat, leave, gate movement and student safety (EXE)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| EXE-01 | Request with student, category, destination, times | Implemented | `Exeat`, forms, create views/API. |
| EXE-02 | Review and approve/reject with actor/time/reason | Implemented | Decision views/services, role checks, audit. |
| EXE-03 | Gate departure and return | Implemented | Gate verification, `GateScanLog`, `ExeatMovement`. |
| EXE-04 | Reconciliation and closure | Implemented | `ExeatReconciliation`, unused-pass handling. |
| EXE-05 | Bulk decisions | Implemented | Bulk approval/rejection and tests. |
| EXE-06 | Rescheduling and cancellation | Implemented | `ExeatScheduleChange`, cancellation paths; note current closed-year test failures. |
| EXE-07 | Scoped, signed, time-limited public guardian links | Partial | Public guardian decision flow is scoped/minimal/rate-limited; student QR token is unsigned UUID with optional expiry. |
| EXE-08 | Late-return escalation | Implemented | Configurable thresholds, `LateReturnIncident`, notifications; no automatic police contact (correct). |
| EXE-09 | Role boundaries (gate cannot approve, house scope) | Implemented | `core/permissions.py`, role-scope tests; some tests currently failing. |
| EXE-10 | Immutable completed movement and override audit | Implemented | Movement records, audit events; corrections are controlled. |
| EXE-11 | Audit history | Implemented | `AuditEvent`, exeat history and review models. |

### 4.15 Evening roll call and boarding attendance (ROL)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| ROL-01 | Dormitory-scoped sessions | Implemented | `RollCallSession`. |
| ROL-02 | Present/absent/on-exeat | Implemented | `RollCallEntry` statuses. |
| ROL-03 | Completion and voiding | Implemented | Session complete/void services and views. |
| ROL-04 | Absence follow-up | Implemented | `RollCallAbsenceFollowUp`, notifications. |
| ROL-05 | Post-closure correction request | Implemented | `RollCallCorrection` and API/web workflows. |
| ROL-06 | Append-only history | Implemented | Correction records preserve original/new values; void retains entries. |
| ROL-07 | Evidence and second approval for sensitive corrections | Implemented | Correction requests retain evidence and second-approval flow; requester or boarding leadership can cancel only pending/awaiting-second-approval requests, with append-only audit history and Web/API coverage. |
| ROL-08 | Preserve original/new/actor/approver/time | Implemented | Correction model fields and audit events. |

### 4.16 Discipline, behaviour and safeguarding (DIS)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| DIS-01 | Incident reporting | Implemented | `DisciplinaryRecord`, `TeacherIncidentReport`, conduct views/API. |
| DIS-02 | Category, severity, date, location, people | Partial | Category/severity/description; location and involved-persons fields are not first-class. |
| DIS-03 | Restricted narrative and evidence attachments | Missing | Text narrative only; no evidence attachment/access model. |
| DIS-04 | Review/investigation status | Implemented | `TeacherIncidentReport.status`, review fields, disputes. |
| DIS-05 | Action and follow-up | Implemented | `action_taken`, follow-up paths, intervention report. |
| DIS-06 | Guardian contact where authorised | Partial | Notification services available; no discipline-specific consent/authorisation workflow. |
| DIS-07 | Repeat-pattern insights with safeguards | Partial | Conduct-normalised/intervention reports; no explicit safeguarding safeguards or case-level access model. |
| DIS-08 | Appeal/correction mechanism | Implemented | `DisputeCase` and correction fields. |
| DIS-09 | Safeguarding referral and restricted case handling | Missing | No referral model, restricted case, or external-agency workflow. |

### 4.17 Health, sickbay and student welfare (WEL)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| WEL-01 | Sickbay visit and attendance | Implemented | `SickBayVisit` Web/API check-in/out and reconciliation; Web and API restricted to the Medical Lead (`D39`) with audit parity. |
| WEL-02 | Basic clinical encounter record | Partial | Only notes and timestamps; no structured complaint, diagnosis, treatment, or clinician. |
| WEL-03 | Medication administration record | Missing | No medication model. |
| WEL-04 | Emergency contact and referral record | Missing | No referral/emergency-contact workflow. |
| WEL-05 | Return-to-class/dormitory instruction | Missing | No instruction/clearance state. |
| WEL-06 | Restricted medical notes and attachments | Partial | API is limited to ADMIN/MEDICAL and rejects diagnosis/medication fields pending policy approval; no attachment model or broader field-level clinical workflow. |
| WEL-07 | Welfare follow-up | Partial | Welfare/infirmary report and absence follow-up; no dedicated welfare case. |
| WEL-08 | Aggregate de-identified reporting | Implemented | `welfare_infirmary` report deliberately avoids clinical notes. |

**Guardrail:** no clinical diagnosis/treatment data exists yet, which reduces
immediate privacy exposure, but the target clinical workflow cannot be built
without an approved access/retention policy.

### 4.18–4.22 Optional operational modules (OPT)

| ID | Module and required capabilities | Status | Evidence / gap |
|---|---|---|---|
| OPT-01 | Feeding/canteen: meal plans, dietary restrictions, kitchen counts, suppliers/stock, POS, entitlement/balance, consumption/wastage, reconciliation | Missing | No models, views, routes, or tests. |
| OPT-02 | Transport: routes/stops/vehicles, driver/attendant, route allocation, fees, pickup/drop-off attendance, authorised pickup, incidents, maintenance | Missing | No models, views, routes, or tests; no GPS claim should be made. |
| OPT-03 | Library: catalogue/classification, copies/status, borrowing/returns/renewals, reservations, overdue/fines, history, digital resources, usage reports | Missing | No models, views, routes, or tests. |
| OPT-04 | Inventory/procurement/assets: asset register/IDs, categories/locations/custodians, stock/reorder, requisitions/approvals, POs/suppliers, goods received/issue, transfers/maintenance/disposal, stocktaking, cost-centre reporting | Missing | No models, views, routes, or tests. |
| OPT-05 | Technical/vocational workshop: register, tools/equipment, issue records, safety induction/competency, consumables, maintenance/calibration, practical allocation, incident/damage | Missing | No models, views, routes, or tests. |
| OPT-06 | Alumni/community: consented directory, updates/events, mentoring, donations, communication preferences | Missing | No models, views, routes, or tests; `GateVisitorLog` has an "Alumni" visitor category only. |

### 4.23 Documents, letters and student identity (DOC)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| DOC-01 | Admission letters | Missing | Document checklist records only; no letter generation. |
| DOC-02 | Student status letters | Missing | No template/workflow. |
| DOC-03 | Report cards | Implemented | Terminal report card templates/services. |
| DOC-04 | Receipts and statements | Implemented | Printable fee receipts and statements (`templates/finance/`). |
| DOC-05 | Transfer/completion documents | Partial | Completion fields/progression; no document generation. |
| DOC-06 | Staff documents | Missing | No HR document generation. |
| DOC-07 | Configurable school letterhead | Partial | Logo/name available; no letterhead template. |
| DOC-08 | Document templates and versioning | Missing | No template model/versioning. |
| DOC-09 | Secure QR verification with minimal disclosure | Implemented | Public student check endpoint, token rotation/expiry, minimal payload. |
| DOC-10 | Export/download audit for sensitive documents | Implemented | `DataExportLog`, `AuditEvent`, private ID export storage. |

### 4.24 Insights, analytics and reporting (RPT)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| RPT-01 | Enrolment, admissions, retention | Partial | Registry/demographics; no admissions funnel or retention report. |
| RPT-02 | Class/level/subject attendance | Partial | Attendance league/teaching dashboards; no unified class/level/subject report. |
| RPT-03 | Assessment performance and trends | Partial | Broadsheets/teaching analytics; no trend report. |
| RPT-04 | Progression, completion, transfer | Partial | Progression records; no dedicated outcome report. |
| RPT-05 | Teacher workload and timetable utilisation | Partial | Teacher timetable/workload views; no utilisation report. |
| RPT-06 | Fees billed/collected/outstanding/ageing | Partial | Outstanding and ageing are on the Who owes page, and today's receipts on the fees page. No billed or collected report by period. |
| RPT-07 | Payment reconciliation and exceptions | Missing | No payments data. |
| RPT-08 | Guardian communication delivery and response | Partial | SMS usage/delivery report; no response analytics. |
| RPT-09 | Boarding occupancy and capacity | Implemented | Boarding KPIs, occupancy, room register, demographics. |
| RPT-10 | Exeat volume, late returns, unresolved cases | Implemented | Exeat analytics, overdue register, late-return incidents. |
| RPT-11 | Roll-call completion and absence follow-up | Implemented | Attendance league, dashboard metrics, follow-up views. |
| RPT-12 | Discipline and welfare trends with privacy controls | Implemented | Conduct-normalised, intervention, welfare/infirmary reports with role gates. |
| RPT-13 | Feeding, transport, library, inventory, assets | Missing | No source data. |
| RPT-14 | Platform usage, uptime, support metrics | Partial | Platform usage dashboard/command, support tickets; uptime not modelled. |
| RPT-15 | Definitions, date ranges, freshness | Partial | Reports show periods/filters; no uniform freshness/definition metadata. |
| RPT-16 | Drill-down only with permission | Partial | Role-scoped report/report-type checks; drill-down varies by report. |
| RPT-17 | Actual vs estimate distinction | Partial | Some estimates/labels; no consistent convention. |
| RPT-18 | Missing/incomplete data flags | Implemented | Data-completeness report and missing-placement flags. |
| RPT-19 | Avoid misleading rankings | Partial | Attendance league exists; context/definitions are limited. |
| RPT-20 | Export with audit | Implemented | CSV/XLSX/PDF export + `DataExportLog`. |
| RPT-21 | Actionable exceptions and trends over decorative charts | Partial | Overdue/exception reports exist; broader trend analytics absent. |

### 4.25 Public website, enquiries and demonstration requests (WEB)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| WEB-01 | Product information and verified feature claims | Partial | Public site exists. The fees line now says payments are recorded by hand (`D23`), but the site still says "No academic grading" although assessment exists. |
| WEB-02 | Demo request and enquiry capture | Implemented | `DemoRequest`, form, rate limiting, email/SMS notification. |
| WEB-03 | School onboarding application | Missing | Demo request only; platform onboarding is internal. |
| WEB-04 | Privacy notice and contact details | Implemented | Privacy/terms pages and contact page. |
| WEB-05 | Public pricing only when reconciled | Implemented | `website/pricing.py` reconciled with Option A (D10) and guarded by `website.tests.test_pricing`; `PRICING_PUBLIC_ENABLED=False` intentionally keeps public figures gated until final release. |
| WEB-06 | Anti-spam and rate limiting | Implemented | IP hash, `is_rate_limited`, notification controls. |
| WEB-07 | No tenant/student data exposure | Implemented | Separate marketing host; public tests assert no tenant data. |

### 4.26 Platform operations and multi-tenancy (PLAT)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| PLAT-01 | Tenant provisioning | Implemented | `provision_school`, `tenant_wizard`, onboarding models/services. |
| PLAT-02 | Tenant deprovisioning | Missing | No delete/deprovision command; `postgres_integration.py` can drop disposable schemas in tests only. |
| PLAT-03 | Verified domain routing | Implemented | `Domain`, domain verification, `DynamicCsrfMiddleware`, host routing tests. |
| PLAT-04 | Schema health and isolation checks | Partial | Commands/tests exist; tenancy suite is red, so evidence is not current. |
| PLAT-05 | Subscription status and billing | Implemented | `TenantSubscription`, invoices, payments, rate cards, usage. |
| PLAT-06 | Feature configuration, not module paywalls | Implemented | Option A (`D10` + `0019_option_a_commercial_catalog`) enables all six canonical groups at GH₵0 across every tier while preserving per-school workflow opt-outs (e.g. day schools). |
| PLAT-07 | Usage and third-party cost monitoring | Implemented | `collect_tenant_usage`, SMS/WhatsApp wallets, platform pricing. |
| PLAT-08 | Backup status and restore requests | Partial | `tenant_backup`/`tenant_restore`, offsite S3/KMS, runbook; no backup-status model/UI or school-authorised restore-request workflow. |
| PLAT-09 | Support access approval, scope, time limit, audit | Implemented | `tenancy/services/support_access.py`, support tickets, token TTL, audit. |
| PLAT-10 | Suspension/reactivation policy | Implemented | `set_school_status`, subscription/tenant status handling. |
| PLAT-11 | Data export and deletion lifecycle | Partial | Export exists; deletion blocked by retention policy; no tenant data-export package. |
| PLAT-12 | Platform-wide security and incident response | Partial | Security settings/runbooks; no incident-response drill evidence. |

### 4.27 Tenant isolation and data architecture (TEN)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| TEN-01 | Every query/mutation in correct tenant context | Partial | `django-pgschemas`, middleware, routers; tenancy suite red. |
| TEN-02 | Routing by verified domain, not request parameter | Implemented | `Domain` verification and host routing tests. |
| TEN-03 | Cross-tenant reads/writes impossible | Partial | Isolation tests exist (`test_api_isolation`, `test_teacher_workspace_isolation`) but currently error. |
| TEN-04 | Background tasks carry/validate tenant identity | Partial | Celery tasks and tenant context helpers; not verifiably green. |
| TEN-05 | Cache/file/export/object paths tenant-scoped | Implemented | Tenant-scoped caches/storage/export names; tests exist. |
| TEN-06 | Public endpoints expose minimal data | Implemented | Public student check/guardian decision endpoints and no-store/noindex tests. |
| TEN-07 | Cross-tenant ID substitution and domain tests | Partial | Tests exist but are not passing. |
| TEN-08 | Migrations safe for public and tenant schemas | Partial | `migrateschema` and migration commands; tenancy test setup failing. |
| TEN-09 | Direct PostgreSQL endpoint for schema-aware connections | Implemented | Settings/docs require direct endpoint; Render/Neon notes. |

### 4.28 API, web and mobile strategy (API)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| API-01 | Consistent success/error envelopes | Implemented | `core/api/base.py` response/error helpers; tests. |
| API-02 | Stable documented status codes | Implemented | Documented in `docs/API.md`; contract tests. |
| API-03 | Pagination and filtering limits | Implemented | Shared pagination/limits. |
| API-04 | ISO 8601 timestamps | Implemented | Serializers use ISO strings; tests. |
| API-05 | Decimal money serialisation | Partial | Platform billing uses decimals/strings; no school-finance API yet. |
| API-06 | Tenant-bound authentication/authorisation | Implemented | Token auth, tenant binding, role scopes. |
| API-07 | Idempotency keys for supported mutations | Implemented | `idempotent_post`, API tests. |
| API-08 | Rate limiting and abuse protection | Implemented | `core/throttling.py`, login/public/guardian limits. |
| API-09 | Versioning and deprecation policy | Partial | `/api/v1/` prefix; no documented deprecation process. |
| API-10 | OpenAPI/schema kept in sync | Missing | No OpenAPI/Swagger generation found; `docs/API.md` is prose. |
| API-11 | Contract tests for web/API parity | Partial | `test_operations_api_parity.py` and shared services; client acceptance open. |
| API-12 | No reliance on client-side validation | Implemented | Server-side forms/services and permission tests. |

### 4.29 Offline, low-bandwidth and resilience (OFF)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| OFF-01 | PWA shell caches static assets | Implemented | Dynamic service worker, static precache only, no PII pages. |
| OFF-02 | Offline warnings, POST locking, idempotency | Implemented | HTMX indicators, warnings, idempotency keys. |
| OFF-03 | Offline roll-call capture | Partial | `static/js/roll_call_offline.js` localStorage queue with tests; not a certified offline transaction system. |
| OFF-04 | Workflow-specific offline protocol and acceptance | Missing | No device enrolment, encryption, expiry, conflict resolution, or risk-classified certification. |
| OFF-05 | Device enrolment and revocation | Partial | `PushDevice` registration; not an offline-device trust model. |
| OFF-06 | Conflict detection/resolution and audit | Missing | No offline conflict protocol. |
| OFF-07 | High-risk workflows remain online-authoritative | Implemented | Exeat/gate/finance/final roll call are server-authoritative by design. |
| OFF-08 | Measured backup/restore RTO/RPO and drills | Unverified | Commands and runbook exist; no dated drill result. |

### 4.30 Security, privacy and compliance (SEC)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| SEC-01 | TLS for production traffic | Partial | Deployment config/docs; live TLS not verified from this workspace. |
| SEC-02 | Secure session/token handling | Implemented | Session age, CSRF, token auth, logout/device deactivation. |
| SEC-03 | MFA for platform/privileged roles | Missing | No TOTP/2FA/SSO implementation. |
| SEC-04 | Strong password and recovery | Implemented | Django auth, password reset, invite flow. |
| SEC-05 | Secrets outside source control | Implemented | `.env` pattern and ignored secrets; review deployment env. |
| SEC-06 | Least privilege for DB/storage/deploy | Partial | Private storage and DB roles; deployment role review not evidenced. |
| SEC-07 | Upload validation and malware scanning | Partial | Extension/size/image validation; no malware scanner. |
| SEC-08 | Rate limits and abuse protection | Implemented | API/public/guardian throttles. |
| SEC-09 | CSRF for web forms | Implemented | Django CSRF and dynamic tenant CSRF middleware. |
| SEC-10 | CORS and origin restrictions | Partial | Host/CSRF origin checks; no explicit CORS policy/package for a separate mobile/web origin. |
| SEC-11 | Dependency and vulnerability updates | Partial | Pinned requirements; no automated audit evidence. |
| SEC-12 | Security event logging and alerting | Partial | Audit logs and error reporting hooks; no verified alerting pipeline. |
| SEC-13 | Tested backup/restore | Partial | Commands + integration test; drill evidence absent. |
| SEC-14 | Tenant isolation tests | Partial | Tests exist but red. |
| SEC-15 | Access review and offboarding | Partial | Staff deactivation/invites; no periodic access-review workflow. |
| SEC-16 | Incident response and breach communication | Partial | Runbooks/contacts; no drill evidence. |
| SEC-17 | Retention schedule enforcement | Blocked | D1: retain everything; no approved schedule. |
| SEC-18 | Data classification controls | Partial | Role gates and private storage; no classification labels/enforcement per class. |
| SEC-19 | Ghana DPA/legal review | Blocked | Requires qualified legal review; no certification claim permitted. |
| SEC-20 | Support access controls | Implemented | Time-limited scoped tokens and audit. |

### 4.31 Deployment and operations (OPS)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| OPS-01 | Pinned Python/dependency versions | Implemented | Python 3.12, pinned `requirements.txt`. |
| OPS-02 | PostgreSQL and direct connection | Implemented | PostgreSQL 18 local; docs require direct endpoint. |
| OPS-03 | Tenant routing/isolation tests pass | Partial | Tests red. |
| OPS-04 | Secrets configured outside source control | Implemented | Env-based settings. |
| OPS-05 | HTTPS/TLS and domain ownership | Unverified | Deployment config only. |
| OPS-06 | SMTP and administrator contacts | Partial | Settings/docs; production delivery not verified. |
| OPS-07 | Background workers/cron tested | Partial | Celery config and scheduled tasks; Render worker/Beat disabled by default. |
| OPS-08 | SMS disabled until prerequisites pass | Implemented | Explicit setting and deployment notes. |
| OPS-09 | Private tenant-safe media | Implemented | Private storage classes and tenant-scoped paths. |
| OPS-10 | Encrypted backup and offsite copy | Implemented | `tenant_backup --offsite` with S3/KMS settings; runbook. |
| OPS-11 | Restore drill completed and measured | Implemented | Local disposable PostgreSQL 18.3 media-inclusive drill completed 2026-12-15; restore command wall time 12.08 s and controlled post-backup marker window 23 min 33.698 s. This is not a production SLA or scheduled-backup guarantee; see `RESTORE_RUNBOOK.md` section 9.2. |
| OPS-12 | Logs, monitoring, error alerting | Partial | Logging/health checks; alerting not verified. |
| OPS-13 | Migrations tested on staging and rollback documented | Partial | Migration commands and runbooks; staging evidence absent. |
| OPS-14 | Data processing terms and privacy notice | Partial | Privacy page; DPA/processor terms not verified. |
| OPS-15 | Support access workflow operational | Implemented | Support access service/tickets. |
| OPS-16 | School administrators trained | Unverified | No training records. |
| OPS-17 | Incident response contact path | Partial | Runbook; no drill. |
| OPS-18 | Scheduled jobs: schedule, idempotency, retry, tenant context, logs, alerts, replay, tests | Partial | Celery/scheduled-report code; not all controls evidenced. |

### 4.32 Commercial model — Option A (COML)

| ID | Requirement | Status | Evidence / gap |
|---|---|---|---|
| COML-01 | All software modules included in student-count subscription | Implemented | `DECISIONS.md` (`D10`), `tenancy/feature_defaults.py`, `tenancy/migrations/0019_option_a_commercial_catalog.py`: all 6 canonical module groups + core workflows enabled at GH₵0 module fee across all bands, with `max_staff=None` on paid tiers (`Starter <=500`, `Standard <=1,500`, `Premium <=2,500`, `Enterprise` custom). |
| COML-02 | No module paywalls | Implemented | `ADD_ON_PRICES_PER_TERM` retired (`{}`), `_active_paid_addons_for_tenant` returns `[]`, `FeatureGroupPrice` migrated to `is_included=True` / `0.00`, and `OnboardingFeaturesForm` removes monthly module add-on blocks while keeping day-school opt-outs. |
| COML-03 | Contractual/technical definition of enrolled student (`O-001`) | Implemented | `D10` defines active enrolled student strictly as `Student.status == Student.EnrollmentStatus.ENROLLED` (Day & Boarding counted once; pre-enrolment `AdmissionApplication` and non-enrolled statuses excluded), enforced in `Student.save`, `collect_tenant_usage`, and `_enrolled_student_census_for_tenant`. |
| COML-04 | Student-count bands, census, invoice detail | Implemented | `calculate_three_pillar_charges` records `enrolled_student_count` in `TenantInvoice.commercial_snapshot` alongside `extra_student_blocks` (+100 places), Priority Support SLA, separated SMS/WhatsApp usage, and immutable issued invoice snapshots. |
| COML-05 | Versioned migration from legacy catalogue | Implemented | `DECISIONS.md` `D10` and `tenancy/migrations/0019_option_a_commercial_catalog.py` migrate `SubscriptionPackageConfig`, `FeatureGroupPrice`, and active `TenantSubscription` rows while preserving explicit revocations, ineffective grant windows, and historical invoices. |
| COML-06 | Preserve pilot agreement | Implemented | Pilot flat-fee freeze (`GH₵2,500`/term, 4 terms from 2026-11-05, `max_students=2000`, `max_staff=40`, `max_sms_monthly=10000`) preserved intact across `feature_defaults.py`, migration `0019`, and `invoicing.py`. |
| COML-07 | Pricing validation with schools/costs | Missing | Field unit-economics and school willingness-to-pay validation outside repository code remains pending prior to enabling `PRICING_PUBLIC_ENABLED=True`. |
| COML-08 | Public pricing consistent with implementation | Partial | `website/pricing.py` and `website/tests/test_pricing.py` are reconciled with Option A package bands and uncapped paid-band staff copy; `PRICING_PUBLIC_ENABLED=False` remains gated until `COML-07` commercial sign-off. |

---

## 5. End-to-end workflow assessment (spec §6)

| Workflow | Status | Assessment |
|---|---|---|
| 6.1 Student admission | Partial | Staff application → document checklist → decision → registration works. No enquiry, online application, offer, effective-dated status history, or transport/boarding service allocation. |
| 6.2 Transfer or withdrawal | Missing | Status values exist, but no request, authority check, clearance, allocation closure, document issue, or notification workflow. |
| 6.3 Exeat lifecycle | Implemented | All 11 steps exist, including late-return escalation and immutable history. Closed-year error handling needs a fix. |
| 6.4 Roll call | Implemented | All 8 steps exist, including post-closure correction and second approval. Correction cancellation is absent. |
| 6.5 Fees and payment reconciliation | Partial | Pricing, billing, payments, approvals, and daily cash closing work (`D23`). No matching against bank or mobile money statements. |
| 6.6 Bulk guardian communication | Implemented | Audience selection, preview/count/cost, approval, queueing, delivery state, retry/dedupe, opt-out, audit. Targeting is narrower than the spec's full matrix. |
| 6.7 Student/guardian portal access | Missing | No guardian identity lifecycle or scoped portal. |
| 6.8 Support and restore request | Partial | Support ticket + time-limited access token exist. Restore is a CLI operation with checksum/dry-run; no school-authorised restore-request workflow or split-key custody evidence. |

---

## 6. Test baseline debt — recommended triage order

1. **Fix the `Student.save` bug and add regression tests.**
   Move the `settings` import to module scope (or immediately at function
   entry), and test both a new student with a preset token expiry and an update
   to `Enrolled`.
2. **Separate test settings from tenancy models.**
   Tests that create `Tenant`/schemas must run only under
   `schoolsystem.settings.tenancy_test`; do not run the whole tenancy suite under
   `schoolsystem.settings.test`. CI currently runs `tenancy` in both jobs.
3. **Repair the tenancy test database lifecycle.**
   Ensure tenant schemas are migrated before tests query `core_student`/
   `core_house`; use `TRUNCATE ... CASCADE` or Django's flush contract; keep the
   postgres integration tests separate and gated on `pg_dump`/`pg_restore`.
4. **Fix patch/import isolation.**
   Import command modules before patching, or patch the canonical service
   functions instead of package attributes. This removes the `tenant_wizard`,
   `_school_setup`, and `_roster_import` errors.
5. **Triage candidate product regressions individually.**
   Closed-year exeat cancel/reject, SHS3 completion, sensitive correction
   approval, and guardian decision update restriction. Do not rewrite these
   assertions without confirming intended behaviour.
6. **Refresh stale expectations.**
   CSP report-only policy, plan-default registration, dashboard/report text,
   template copy. Update tests only after verifying the current behaviour is
   intended.
7. **Make the suite affordable.**
   The full run takes ~2 hours. Split fast unit/regression suites from
   postgres/integration suites; add a documented `--keepdb` path; keep the full
   suite as a nightly/pre-merge gate.
8. **Add missing CI coverage.**
   `platform_console` tests are not in the full-suite target; add them. Keep
   `npm run test:js` and the CSS drift check.

---

## 7. Prioritised implementation plan (for approval)

> **No implementation starts until the user approves this plan.** Priorities
> are sequenced by risk and dependency, not by feature appeal.

### P0 — Restore a trustworthy baseline (blocking; target 1–2 days)

**P0.1 Fix real defects**

- `core/models.py`: fix `Student.save` `settings` scoping.
- `core/views.py`/exeat services: return a validated form error, not HTTP 500,
  when cancelling/rejecting in a closed academic year.
- `core/services/student_progression.py`: make SHS3 completion idempotent.
- Roll-call correction approval: verify evidence + different approver logic.
- Guardian decision update: verify admin-only + notes restriction.

**P0.2 Stabilise tests and CI**

- Correct test settings split and tenant DB setup.
- Fix command patch/import isolation.
- Refresh only verified-stale expectations.
- Add `platform_console` to the full-suite CI target.
- Document fast vs full test commands in `README.md`/`PROJECT_CONTEXT.md`.

**Acceptance**

- `manage.py check --settings=schoolsystem.settings.test` → 0 issues.
- `makemigrations --check --dry-run` → no changes.
- Full suite → 0 failures/errors (skips allowed only for documented
  environment-gated integration tests).
- Tenancy suite under `tenancy_test` → 0 failures/errors.
- `npm run test:js` → all pass.

**Files expected:** `core/models.py`, exeat/progression/correction views or
services, affected tests, `.github/workflows/tenant-postgres-integration.yml`,
`README.md`, `PROJECT_CONTEXT.md`. No schema change is expected for P0.1; if one
becomes necessary, stop for approval.

### P0.3 Commercial alignment — Option A (`D-A` / `D10`) *(Implemented 2026-12-15)*

- `DECISIONS.md` (`D10`) adopts Option A across software tiers while preserving Founding Pilot freeze, historical invoice immutability, separate SMS/WhatsApp/service billing, `TAXABLE=False`, and `PRICING_PUBLIC_ENABLED=False`.
- `tenancy/migrations/0019_option_a_commercial_catalog.py`, `tenancy/feature_defaults.py`, `tenancy/entitlements.py`, `tenancy/services/{subscriptions,invoicing,features,onboarding}.py`, `platform_console/` onboarding/rate cards UI, and `website/pricing.py` are migrated and verified.

### P1 — Stabilise the SHS/SHTS boarding foundation (in progress; first tranche verified 2026-12-15)

- Implemented and tested the focused API/Web permission matrix for roll-call,
  boarding, exeat, gate, corrections, and sick bay.
- Implemented correction cancellation with append-only audit history and
  preserved second-approval flow.
- Restricted sick-bay API access to ADMIN/MEDICAL and rejected unapproved
  diagnosis/medication API fields. Return-to-class, referral, and a broader
  clinical-data policy remain open.
- Implemented authenticated inbound STOP/UNSUBSCRIBE and START/UNSTOP handling.
  Provider verification, sender ID, worker/Beat, delivery-status honesty, and
  contact verification remain open.
- Completed a local disposable media-inclusive backup/restore drill with
  measured results; production/staging recovery guarantees remain unverified.
- Production checklist walk-through (TLS, SMTP, media privacy, monitoring,
  offboarding, incident contact) remains open.
- Focused verification: 88 Django tests passed; both Django system-check
  profiles, migration consistency, and 61 JavaScript tests passed.

**Exit criteria:** a pilot school can complete critical boarding workflows with
auditable results, a green regression suite, and a tested restore.

### P2 — Strengthen the shared school-management core (target 4–6 weeks)

Ordered by dependency:

1. **School profile and levels** (`SCH-03/04/05/09/10`): implemented in Stage 3
   under D11 with explicit school levels, campus assignments, ownership,
   locale/currency, and residency mode. Legacy SHS name parsing remains a
   compatibility fallback. Campus-scoped permissions are included (`O-008`).
2. **Admissions/lifecycle** (`ADM-01/04/09/11/12/13`): enquiry → application →
   offer → enrolment; transfer/withdrawal/re-admission; effective-dated status
   history; duplicate merge.
3. **Staff/HR basics** (`HR-01/02/04/07/08/10`): employment status,
   qualifications, leave, onboarding/offboarding, payroll export/integration
   boundary.
4. **Academic configuration** (`ASM-01/02`): configurable grade scales and
   assessment types. `ASM-05/06/13` are done (`D26`).
5. **Finance foundation** (`FIN-01–13`): fee schedules, invoices, receipts,
   manual payments, allocations, arrears, concessions, cashiering,
   reconciliation, reports, role separation. Build manual-first; no gateway.
6. **Guardian identity and portal** (`GUA-07/10/11/12`): separate guardian
   account lifecycle, invitations, scoped access, revocation, audit.
   `GUA-01/03/04/05/08/09` are done (`D27`).
7. **Actionable reporting** (`RPT-01–08`): admissions/retention, attendance,
   assessment trends, finance, communication delivery.

**Exit criteria:** routine administration and academic operations work without
boarding configuration; finance is manual-but-auditable; guardians have a safe,
scoped access path.

### P3 — Expand to non-SHS levels (target 3–4 weeks after P2)

- KG/Primary/JHS level configuration, class/stream structures, age-appropriate
  assessment and report cards.
- Primary/JHS attendance and guardian communication.
- BECE-related reporting only with verified official formats.
- Migration/import and onboarding playbooks for non-SHS schools.

**Exit criteria:** at least one non-SHS pilot completes real workflows and
accepts the product.

### P4 — Optional and specialist modules (separate releases)

Priority order based on customer demand and data readiness:

1. Payment gateway/MoMo reconciliation (after finance and provider decision).
2. Inventory/procurement/assets (shared with finance and workshops).
3. Library.
4. Transport.
5. Feeding/canteen.
6. SHTS workshop/equipment.
7. Alumni/community.
8. Verified GES/WAEC exports only after official evidence and end-to-end test.

### P5 — Advanced platform capabilities

- Scoped offline transactions (start with low-risk read-only/draft workflows).
- Guardian/staff mobile experiences (only with a validated gap).
- Advanced analytics.
- Multi-campus operations.
- Approved identity federation (only on demonstrated demand).

---

## 8. Decisions required before implementation

| ID | Decision | Recommended position |
|---|---|---|
| D-A | How to migrate legacy tiers/add-ons to Option A | **Adopted (`D10`, 2026-12-15):** Include all six canonical groups + core modules at GH₵0 across every band; keep student-count bands & base fees (`Starter <=500`, `Standard <=1,500`, `Premium <=2,500`, `Enterprise` custom); remove paid-band `max_staff` caps (`None`); define active student census as `Student.status == ENROLLED`; preserve Founding Pilot freeze and historical invoices; keep `PRICING_PUBLIC_ENABLED=False`. |
| D-B | How to model school levels and campuses | **Adopted (`D11`, 2026-12-19):** Explicit `SchoolLevel`, `SchoolConfiguration` profile/residency/locale fields, `Campus` with nullable FKs inside one tenant schema, and server-side campus-scoped authorization (`O-008`: `ADMIN`/unassigned stay all-campus; assigned non-admin roles strictly scoped with `404` on cross-campus lookups and inactive-campus fail-closed behavior). |
| D-C | Guardian identity model | Separate guardian account/invitation lifecycle linked to `Guardian` and student relationships; never reuse staff `UserProfile` roles; scope by relationship and school verification. |
| D-D | Finance scope for first release | Manual fee schedules/invoices/receipts/allocations/reconciliation first; provider integration only after commercial/security approval. |
| D-E | Retention and medical policy | Remain blocked until the school approves a retention schedule and clinical access/disclosure policy; do not implement deletion or clinical diagnosis fields before that. |
| D-F | Cost of a red, slow suite | Approve the P0 test-infrastructure work as a first-class deliverable, including splitting fast and integration suites; otherwise every later estimate is unreliable. |

---

## 9. Phase 0 exit assessment *(Updated 2026-12-15 P0.3 / D-A)*

| Exit criterion | Result |
|---|---|
| Reconcile repository with supplied specification | **Met by this document.** Mismatches are now explicit. |
| Identify active branch, environment, migrations, test state | **Met.** Branch/HEAD, Python/PostgreSQL, checks, migrations, and repaired test counts recorded. |
| Map models, roles, APIs, templates, jobs | **Met at inventory level.** 90 top-level declarations in `core/models.py`, 33 in `tenancy/models.py`, 159 core routes, 124 API paths, 37 platform web routes, 33 platform API routes. |
| Feature inventory with existing/partial/missing status | **Met.** Sections 4–5. |
| Resolve conflicting product/pricing configuration | **Met (`D10` / Option A, 2026-12-15).** Legacy add-on pricing retired; all 6 groups included at GH₵0; paid-band `max_staff` caps removed; `website/pricing.py` reconciled while keeping `PRICING_PUBLIC_ENABLED=False`. |
| Establish smoke and tenant-isolation tests | **Met for P0.1/P0.2/P0.3.** Single-school (`1,622` baseline) and multi-tenant (`273` baseline) isolated suites pass with `0` failures and `0` errors. |
| Document production and pilot constraints | **Met.** Sections 4.29–4.32 and the decision register. |
| No major undocumented mismatch | **Met for Phase 0 (`P0.1`–`P0.3`).** External commercial cost validation (`COML-07`) remains tracked prior to public price activation. |
| High-risk workflows have repeatable tests | **Met for current codebase.** Reproducible isolated suites and split CI jobs (`core-regression`, `tenant-provisioning`, `frontend`) are verified locally; invoke `core.test_admissions.AdmissionApplicationTenantIsolationTests` under `tenancy_test` as well when testing multi-tenant admissions isolation. |

**Conclusion:** Phase 0 (`P0.1` defect fixes, `P0.2` test/CI stabilization, and `P0.3` / `D-A` Option A commercial & entitlement migration) is complete. Ready to proceed to **P1** (SHS/SHTS boarding pilot hardening).

---

## Appendix A — Evidence commands

```powershell
# Route inventory
(Select-String -Path core\urls.py -Pattern '^\s*path\(').Count          # 159
(Select-String -Path core\api\urls.py -Pattern '^\s*path\(').Count      # 124
(Select-String -Path platform_console\urls.py -Pattern '^\s*path\(').Count     # 37
(Select-String -Path platform_console\api_urls.py -Pattern '^\s*path\(').Count # 33

# Model inventory
(Select-String -Path core\models.py -Pattern '^class [A-Z]').Count      # 90
(Select-String -Path tenancy\models.py -Pattern '^class [A-Z]').Count   # 33

# Management commands
Get-ChildItem tenancy\management\commands -File | Select-Object Name

# Test baseline
.\.venv\Scripts\python.exe manage.py test core tenancy website schoolsystem --settings=schoolsystem.settings.test --noinput
.\.venv\Scripts\python.exe manage.py test tenancy --settings=schoolsystem.settings.tenancy_test --noinput
```

## Appendix B — Key files inspected

- `SUKORA_MASTER_SPEC.md`, `README.md`, `PROJECT_CONTEXT.md`, `DECISIONS.md`,
  `docs/RETENTION_AND_DISPOSAL.md`, `docs/API_CONTRACT_GAP_ANALYSIS.md`,
  `docs/PRICING_AND_PILOT_CONVERSION.md`, `pricing-model.md`.
- `core/models.py` (90 top-level declarations), `core/views.py`, `core/urls.py`, `core/forms.py`,
  `core/permissions.py`, `core/services/*`, `core/api/*`, `core/tests*`.
- `tenancy/models.py` (33 top-level declarations), `tenancy/entitlements.py`,
  `tenancy/feature_defaults.py`, `tenancy/services/*`,
  `tenancy/management/commands/*`, `tenancy/tests*`.
- `platform_console/urls.py`, `platform_console/api_urls.py`, support/billing
  views and templates.
- `website/content.py`, `website/pricing.py`, `website/api.py`,
  `website/urls.py`.
- `schoolsystem/settings/*`, `.github/workflows/tenant-postgres-integration.yml`,
  `render.yaml`, `RESTORE_RUNBOOK.md`.
- `templates/core/*`, `static/js/roll_call_offline.js`.

---

*Prepared for approval. No commit or push has been made.*
