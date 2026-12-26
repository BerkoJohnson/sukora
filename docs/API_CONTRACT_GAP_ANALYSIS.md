# Mobile API contract gap analysis

- **Status:** implementation and verification in progress; client acceptance remains open
- **Date:** 2026-11-10
- **Branch inspected:** `staging/render-preview`
- **Primary contract:** `docs/API.md`
- **Route inventory:** `core/api/urls.py`

This document separates what is verified in this checkout from what is still an
assumption or a client requirement. It supersedes the broad wording in the
earlier gap summary where that wording overstated or understated the code.

## 1. Method and evidence

“Verified” means directly observed in this checkout, including tests. “Not
implemented” means a repository-wide search found no implementation in the
Python code or migrations. “Assumption” means a client or product requirement
that cannot be settled from this repository.

The Android client is **not in this checkout**. Any statement about what the app
actually needs, renders, or retries is an assumption unless it is written in
`docs/API.md`.

## 2. Verified status

| Area | Verified position | Gap or correction |
| :--- | :--- | :--- |
| Exeat workflow parity | Individual and bulk decisions, role-required confirmations, public guardian consent, and post-hoc review queue/decisions are exposed through shared policies and services. Emergency passes remain individually reviewed. | Cross-client acceptance remains open; the web workflow remains authoritative for policy and side effects. |
| Gate terminal overview | A scoped overview returns presence counts, active and recent movements, awaiting-departure requests, and current-year activity. | Gate officer movement history is account-scoped; external client acceptance remains open. |
| Housing occupancy and global search | Admin/senior occupancy data and role-scoped cross-workflow search now have API routes with pagination and category-level scope. | These are newly added API read surfaces; client acceptance and performance on representative production-sized data remain open. |
| Roll-call workflows | Session start/list/detail, marking, bulk present, completion, voiding, absence follow-up resolution, and post-closure correction request/review/cancellation are available in the API. The routes reuse services, retain house/owner scope, and record append-only audit events. The pending queue includes requests awaiting second approval. | External client acceptance remains open. Correction cancellation is limited to the requester or school-wide boarding leadership and only while pending or awaiting second approval. |
| Sick-bay visits | Web and API access is limited to the Medical Lead (`D39`). API check-in/out share roll-call reconciliation and audit behavior with the Web workflow. The current record stores only brief notes and timestamps. | Clinical diagnosis and medication data remain intentionally out of scope until school medical policy is approved. |
| Reports and exports | Detailed reports, boarding KPI read/export, point-in-time boarding demographics, SMS usage, administrator-only configuration audit, and CSV/XLSX/PDF export are exposed. Report access is house-scoped where applicable; exports write `DataExportLog` and `AuditEvent`. Staff can manage their own scheduled report email subscriptions through the API. | There is no report-template metadata or asynchronous/signed download flow; scheduled delivery uses the existing background email service. |
| Report and audit filters | Reports support `report`, `date_from`, `date_to`, and `term`; the `AuditEvent` feed supports `action`, `date_from`, and `date_to`; configuration audit supports `date_from` and `date_to`. Housemasters are scoped to their house on operational reports. | No caller-selected house, form/class, or status report filters. No house/form/status audit filters. Point-in-time reports accept date/term filters but ignore them through the API. |
| Guardian SMS campaigns | Campaign list and preview, all four recipient scopes, standard admin approval, emergency send and second-person review, paused-SMS guards, shared quota/opt-out resolution, and campaign audit/delivery services are exposed. Preview and campaign responses do not reveal guardian phone numbers. | External client acceptance and tenant-enabled verification remain open; the web workflow remains authoritative for copy and interaction design. |
| Student lifecycle and form choices | Registration/edit, import preview/commit/template, progression preview/confirm, allocation, and dependent class/dormitory/room choices are exposed with shared form/service validation. | Actual mobile-client acceptance and tenant-enabled verification remain open. |
| Gate verification and pass tokens | Verify/depart/return exist; movements are idempotent and server-recorded. Departure/return call `can_log_gate_check()`; admission and index numbers are unique model fields. The QR identifier is a rotatable UUID `public_token` with optional expiry. | The token is not signed or short-lived; expiry defaults to never. Only successful student scans produce `STUDENT_SCAN` events. Verification does not require active gate duty. |
| Notifications and FCM | Notification feeds and device registration/deactivation exist. Logout deactivates push registrations. | No FCM/APNs sender, provider configuration, push outbox, retry task, or delivery audit exists in this checkout. |
| SMS opt-out register | Admin-only list, record/reactivate, and revoke API endpoints reuse the existing form and service, preserve actor/history fields, and return only the final four phone digits. A token-authenticated inbound webhook processes STOP/UNSUBSCRIBE and START/UNSTOP idempotently and records consent transitions. | The inbound webhook contract uses `Authorization: Bearer <SMS_WEBHOOK_SECRET>` and JSON `sender_phone` / `message_text`; provider-specific payload adaptation and external delivery acceptance remain unverified. |
| Public token workflows | Guardian consent previews a pending request and records a one-time answer through `record_guardian_decision`. Student-pass status and movement-concern reporting are also available through a public JSON endpoint. Both use feature gates, per-IP POST throttling where applicable, no-store/noindex headers, and avoid returning bearer tokens or unnecessary student identity. | No external guardian/client acceptance has been verified. The student token is rotatable and optionally expiring, but is not signed or short-lived by default. |
| Authorization and audit | Tenant-bound bearer tokens, role checks, house scoping, and `AuditEvent` model methods exist. Gate-duty management and capacity-exception list/create API routes enforce their role policies; API departure/return enforce the shared gate-duty policy. | Audit immutability is application-level only. Gate officers have no self-service shift-list API. Whether verification should require active duty remains a policy choice. |
| Configuration and staff accounts | Admin-only operational settings, SMS state, school identity/level/residency fields, campus CRUD, academic year/term activation, allowlisted entity CRUD, and staff-account list/create/update/remove are exposed. Active campus references are returned by `/api/v1/reference/`; campus assignments are supported for staff and configuration entities. Campus-scoped RBAC (`O-008`/`D11`) exposes `capabilities.campus_id`/`campus_name` and `dashboard.scope.campus` and restricts campus-assigned non-admin staff across reference, students, exeats, housing, roll call, sick bay, gate, visitors, search, and reports (`404` on out-of-campus lookups). These endpoints reuse existing forms and activation services, enforce dependent-record deletion guards, and audit mutations. | Arbitrary configuration/model access remains excluded. External client acceptance is not covered. Staff account removal prevents self-deletion and superuser deletion, matching the configuration hub. |
| Dormitory capacity exceptions | Admin/senior API list/create endpoints reuse web form/model validation, record approval and audit attribution, and support idempotent creation. | No cancellation operation exists in either the web workflow or API. |
| Conduct and disputes | Conduct list/detail/create and dispute list/detail/create/decision are exposed by the mobile API; the API reuses house scoping, forms, and the dispute service. | Conduct correction and any unmodeled review workflow remain unavailable. Client acceptance has not been verified because the Android client is outside this checkout. |
| Student cards | Staff API returns the student summary, `public_token`, expiry, public URL, and layout choices; admin API can queue, poll, and download private batch-card archives. Public JSON pass status and movement-concern reporting share the existing HTML pass-state logic and report form. | No separate card number or issue-date field in the response or the student model. No issue/reissue lifecycle beyond QR rotation. External client acceptance remains unverified. |

## 3. Area detail

### 3.1 Roll-call corrections

**Verified**

- `RollCallCorrection` stores the previous and requested status, remarks, reason,
  evidence, requester, reviewer, timestamps, and a `requires_second_approval`
  flag (`core/models.py`).
- A partial unique constraint allows only one pending correction per entry.
- `request_roll_call_correction()` and `review_roll_call_correction()` implement
  the workflow (`core/services/roll_call_corrections.py`).
- Present/Absent changes and conduct-linked entries require evidence.
- The reviewer must be an administrator, Domestic Head, or Senior Housemaster
  and cannot be the requester.
- Requests and decisions create `AuditEvent` rows; request and decision also
  create in-app `StaffNotification` rows.
- `cancel_roll_call_correction()` permits the requester or school-wide boarding
  leadership to cancel only `pending` or `awaiting_second` corrections. Web and
  API cancellation record `ROLL_CALL_CORRECTION_CANCELLED`; API cancellation
  supports idempotent replay and returns `409 correction_decided` after a
  terminal decision.
- The web pending queue includes both initial and second-approval requests and
  shows first-approver metadata on the review page.
- Ordinary entry updates on completed or expired sessions raise a state error
  from `update_entry_status()` and are returned by the API as `409
  roll_call_state_error`.
- Web routes exist for request, list, and review under
  `core/views.py`/`core/urls.py`.

**Gaps**

- The API exposes list, detail, request, decision, and cancellation routes.
  They apply house scope before calling the shared services and map domain
  errors to stable codes.
- The request service does not enforce the caller’s role or house scope; the
  review service checks the reviewer role but not the reviewer’s house. The API
  endpoints apply house scope before calling either service.
- A duplicate pending request is protected by the database constraint. The API
  maps the service’s `correction_pending` error, and also catches `IntegrityError`
  and the constraint `ValidationError`, to `409 correction_pending`.
- The reviewer identity comes from the bearer token, never from the request body.
- API tests cover the workflow, including evidence, duplicate pending, house
  boundaries, idempotent replay, self-review, stale entries, notifications, and
  audit events (`core/api/tests/test_roll_call_corrections.py`).

**Assumptions**

- The client needs list, detail, request, and decision operations. This is likely
  because the API already exposes every other roll-call action.
- Client adoption of the cancellation route remains unverified because the
  Android client is outside this checkout.
- Whether housemasters should see the evidence text in list responses is a
  privacy decision; the current web review page shows it to authorized viewers.

### 3.2 Report export

**Verified**

- `core/api/views/reports.py` calls
  `core/services/report_export.export_report_response()`.
- The service builds CSV, XLSX, and PDF responses and sets an attachment
  `Content-Disposition`.
- Each export writes a `DataExportLog` row and an `audit` `AuditEvent` with row
  count and filters.
- Housemasters receive only their assigned house’s report data.
- CSV values are guarded against spreadsheet formula injection; XLSX uses the
  same guard.
- A scheduled report email service exists in `core/services/scheduled_reports.py`
  and a Celery task. The mobile API now exposes staff-owned list, subscribe/
  update/reactivate, and deactivate operations; delivery remains asynchronous
  and only targets the subscriber's own account email.

**Gaps**

- No report-template metadata (template id, version, owner, layout) is stored or
  returned.
- The API export is a direct authenticated HTTP response. There is no stored
  export job, signed URL, expiry, or download-history endpoint.
- The export endpoint is a `GET`; repeated calls create repeated export audit
  rows. That is defensible for an audit trail, but it is not idempotent.
- Scheduled subscription management is available only for roles allowed by
  `REPORT_ROLES` and when `advanced_reports` is enabled. The API reuses
  `ScheduledReportEmailForm`, `next_report_run()`, model uniqueness, the
  existing delivery service, and web-equivalent audit behavior. It never
  accepts a caller-selected recipient address.
- The admin-only SMS opt-out API reuses `SMSOptOutForm`,
  `record_opt_out()`, and `revoke_opt_out()`. It retains the web workflow's
  active-student guardian check and operator attribution while omitting full
  phone numbers from responses. Inbound STOP processing remains absent.

**Assumptions**

- The client may only need the direct file response. Template metadata and
  asynchronous/signed downloads are unverified requirements.
- If asynchronous export is required, it needs a new export-job model, storage,
  a task, a status endpoint, and a short-lived download authorization model.
  That is a separate workstream, not a small change to the existing view.

### 3.3 Report and audit filters

**Verified**

- `ReportFilterForm` supports `report`, `date_from`, `date_to`, and `term`.
- It validates dates and rejects an end date before the start date.
- The report choice list contains 17 report types.
- `REPORTS_WITHOUT_PERIOD_FILTERS` defines the point-in-time reports:
  `housing`, `placement_exceptions`, `room_register`, and `data_completeness`.
- The web dashboard disables date/term controls for those reports.
- The API accepts date/term for every report and passes them to the service;
  point-in-time report functions simply do not consume them.
- Housemaster scope comes from `get_house_scope()`; administrators and Senior
  Housemasters receive school-wide data.
- `/audit/events/` supports `action`, `date_from`, and `date_to`; the distinct
  `/reports/config-audit/` report supports `date_from` and `date_to` and reads
  `ConfigurationAuditLog`.
- `AuditEvent` has `target_type`, `target_id`, and `metadata`, but no house,
  form, or status field.

**Gaps**

- No caller-selected house filter. A school-wide caller cannot narrow a report to
  one house, and a housemaster cannot widen beyond the assigned house.
- No form/class or status filter on report rows.
- No house/form/status filters on either audit surface.
- The API silently accepts date/term on point-in-time reports. This is a
  contract ambiguity: the web UI disables the controls, but the API does not
  reject or flag them.
- “Form” is ambiguous. It could mean `ClassGroup` (the student’s class) or a
  derived SHS form level. The client contract must choose one before a filter is
  added.

**Assumptions**

- The client may only need the existing filters. Adding a house selector changes
  the authorization model and should not be done speculatively.
- If a caller-selected house filter is added, the server must intersect it with
  the caller’s scope, never replace the scope.

### 3.4 Gate verification and pass tokens

**Verified**

- `POST /gate/verify/`, `POST /gate/depart/`, and `POST /gate/return/` exist.
- Depart and return are wrapped with `@idempotent` and call serialized movement
  services; a duplicate without a key returns `409 movement_recorded`.
- The student QR identifier is an opaque UUID `public_token`. It can be rotated
  through the API.
- `public_token_expires_at` is optional. `STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS`
  defaults to `0`, meaning a newly rotated token never expires.
- The approved `Exeat` is the pass record; depart/return use `exeat_id`.
- `can_log_gate_check()` enforces gate-duty assignment when
  `OperationalSettings.gate_duty_enforcement_enabled` is on. Web gate views and
  the API departure/return endpoints call it.
- Gate-duty assignment models, web create/cancel routes, and mobile API
  list/create/cancel routes exist. The mobile API limits management to admins
  and senior housemasters, matching the web policy.

**Gaps**

- `depart()` and `record_return()` enforce `can_log_gate_check()` and map
  denial to `403 gate_duty_required`; API tests cover the no-assignment case.
  `verify()` intentionally checks the `A/G` role and feature flag but does not
  require a current shift because it is a read/scan operation.
- Gate officers cannot list only their own assignments through the mobile API;
  the current management endpoint is admin/senior-only to match the web UI.
  Whether a gate-officer self-service shift endpoint is needed by the client
  remains unconfirmed.
- Admission and index number fields are `unique=True`, so duplicate student
  identifiers cannot be created through the model/database constraints. Only a
  partial **exeat number** returns a `200` ambiguous list.
- `STUDENT_SCAN` is written only after successful student QR or
  admission/index resolution. Exeat-number matches, ambiguous lists, no-match
  results, and expired QR scans do not currently write an audit event.
- Gate movement recording updates `ExeatMovement` or `ExeatReconciliation`; it
  does not write a separate `AuditEvent` row. The old documentation’s claim that
  gate movements are recorded in `AuditEvent` was inaccurate.
- The QR token is not a signed, short-lived pass token. It is a revocable opaque
  identifier, and its expiry can be unset. If the requirement truly demands
  signed, short-lived tokens, that is a new token model and migration.

**Assumptions**

- Whether a revocable UUID with optional expiry is sufficient is a product and
  security decision. The current code does not prove the requirement.
- If signed tokens are required, the design must cover key rotation, TTL,
  replay, revocation, printed-card migration, and gate error responses before
  implementation.
- Whether gate-duty enforcement should also apply to `verify` (a read/scan
  action) remains a product decision. Current behavior requires the gate role
  and entitlement but not an active shift.

### 3.4a Dormitory capacity exceptions

The web workflow is restricted to administrators and senior housemasters and
supports creating and listing temporary capacity increases. The API now exposes
the same scoped-role create/list operations through
`/operations/capacity-exceptions/`, reuses `DormitoryCapacityExceptionForm` and
model validation, records the authenticated approver and audit event, and
supports idempotent creation. The model enforces non-overlap and a maximum
seven-day period. Neither the web workflow nor this API exposes cancellation.

### 3.5 Notifications and push

**Verified**

- `GET /notifications/`, `POST /notifications/read-all/`, and
  `POST /notifications/<id>/read/` work with namespaced ids.
- `GET/POST /devices/` and `PATCH/DELETE /devices/<id>/` register and manage
  `PushDevice` rows.
- Logout deactivates the device associated with the current token; logout-all
  deactivates all of the user’s push devices.
- There is no FCM/APNs SDK, provider client, credentials, sender, outbox, retry
  worker, or push delivery audit in the Python code or requirements.

**Gaps**

- Registering a token does not cause a push to be delivered. The only working
  delivery path is in-app notification rows plus client polling.
- There is no invalid-token handling, retry/backoff, delivery receipt, or
  per-tenant provider configuration.
- `docs/API.md` describes push registration and says push may be used as a
  prompt, but the backend does not yet implement the send side. The document
  should not imply a delivery guarantee.

**Assumptions**

- FCM is the likely Android provider; APNs is only relevant if an iOS client is
  in scope.
- A delivery SLA, retry budget, and whether an outbox is required are product
  decisions. Reliable delivery needs an outbox and a worker, not an inline send
  in the request path.

### 3.6 Authorization and audit

**Verified**

- Bearer tokens are tenant-bound and stored per tenant schema; browser sessions
  are not accepted by the API.
- Role checks, superuser bypass, feature gates, and house-scoped querysets are
  implemented in `core/api/base.py`, `core/api/auth.py`, and
  `core/permissions.py`.
- `AuditEvent.save()` rejects edits to an existing row and `delete()` rejects
  deletion. `record()` is the normal creation path.
- Gate-duty assignment is validated by the model and managed through web routes.

**Gaps**

- Audit immutability is application-level only. A queryset `.update()` or direct
  SQL can still modify rows; no database trigger, permission, or constraint
  proves immutability at the database layer.
- Gate-duty assignment management is available to admins and senior
  housemasters through the API. Gate officers still cannot list only their own
  shifts; whether they need that self-service operation is unconfirmed.

**Assumptions**

- Database-level immutability and retention enforcement are deployment/security
  requirements, not established by the current model methods.
- A database trigger may complicate fixture loading and tests; it needs an
  explicit migration and rollback plan.

### 3.7 Student cards

**Verified**

- `GET /students/<id>/id-card/` returns:
  - the student summary, including `admission_no` and `index_number`;
  - `public_token`;
  - `public_token_expires_at`;
  - `public_qr_url`;
  - `layouts` (`classic`, `crest`, `modern`, `heritage`, `ocean`).
- `POST /students/<id>/rotate-public-token/` rotates the token and returns the
  new value and URL.
- The `Student` model has no `card_number`, `card_issued_at`, or card-specific
  expiry field. The public-token expiry is a QR-link expiry, not necessarily a
  card expiry.

**Gaps**

- No separate card number or issue date is returned or stored.
- There is no card issue/reissue lifecycle beyond rotating the QR token.
- No print batch, card status, or replacement reason is recorded.

**Assumptions**

- The school may intend `admission_no` to be the card number. That is not stated
  in the API contract and should not be assumed by the client.
- Card ownership, reissue semantics, and whether a card expiry is distinct from
  the QR expiry must be decided before a schema change.

### 3.8 School workflow routes added in the current implementation

The current API work adds:

- `POST /students/register/` and `POST /students/<id>/edit/` for
  administrator/senior-housemaster student creation and editing, reusing
  `StudentRegistrationForm` for calendar, identifier, guardian,
  programme/class, photo, and placement validation. Both record audit events
  and accept idempotency keys.
- `POST /students/import/preview/` and `/students/import/commit/` for
  feature-gated roster validation and atomic import. The signed preview is
  user- and file-bound.
- `POST /students/progression/preview/` and `/students/progression/confirm/`
  for signed, cohort-digest-bound promotion using the existing progression
  form and service, with audit and idempotent confirmation.
- `GET/POST /gate/duty-assignments/` and
  `POST /gate/duty-assignments/<id>/cancel/` for authorized, audited shift
  management with the existing overlap and staff-role model validation.
- `GET /late-returns/`, `GET /late-returns/<id>/`, and
  `POST /late-returns/<id>/resolve/` for house-scoped investigation review
  through the shared resolution service.
- `GET/POST /operations/capacity-exceptions/` for admin/senior list and
  creation, reusing the existing form/model validation and
  audit/idempotency behavior. Cancellation is unavailable in both the web
  workflow and API.
- `GET/POST /reports/scheduled-emails/` and
  `POST /reports/scheduled-emails/<id>/deactivate/` for each authorized staff
  member to manage only their own report subscriptions and deliver to only
  their own staff email.
- `GET/POST /sms/opt-outs/` and
  `POST /sms/opt-outs/<id>/revoke/` for administrator-only manual consent
  register management, without returning complete phone numbers.
- `POST /webhooks/sms/inbound/` for provider callbacks authenticated by the
  configured `SMS_WEBHOOK_SECRET`; JSON payloads use `sender_phone` and
  `message_text`. STOP/UNSUBSCRIBE opt out; START/UNSTOP revoke the active
  opt-out. Repeated keywords do not duplicate transition audit events.
- `POST /roll-call/corrections/<id>/cancel/` for requester or school-wide
  boarding-leadership cancellation of pending or second-approval corrections.
- `/sick-bay/` and `/sick-bay/<id>/checkout/` are restricted to the Medical
  Lead (`D39`); administrators, the Headmaster and superusers receive `403`.
  They use the same roll-call reconciliation/audit side effects
  as the Web workflow. The payload does not include diagnosis or medication
  fields.
- `GET/POST /conduct/` and `GET /conduct/<id>/` for scoped conduct register
  access and creation. Creation uses the existing form and records audit
  attribution.
- `GET/POST /disputes/`, `GET /disputes/<id>/`, and
  `POST /disputes/<id>/decision/` for scoped dispute intake and the existing
  decision service, including its reviewer separation and notifications.
- `POST /exeats/bulk-approve/`, `GET /exeats/reviews/`, and
  `POST /exeats/reviews/<id>/decision/` for eligible routine batch approvals
  and the administrator/senior post-hoc review queue. Emergency passes remain
  individually reviewed. The existing `POST /exeats/<id>/confirm/` route
  records required staff confirmations.
- `GET /gate/overview/` for the scoped gate terminal, including current
  presence, active/recent movements, awaiting departures, and academic-year
  activity.
- `GET /houses/occupancy/` and `GET /search/` for admin/senior occupancy
  oversight and category-level role-scoped global search.
- `GET /reports/boarding-kpi/export/` for the existing KPI report service's
  filtered CSV/XLSX/PDF export with shared export/audit records.
- `GET /students/import/template/` and
  `GET /students/registration-options/` for roster headers and dependent
  class/dormitory/available-room options.
- `GET/POST /configuration/staff/` and
  `PATCH/DELETE /configuration/staff/<id>/` for administrator-only staff
  account management through `StaffAccountForm`, with password exclusion from
  responses and configuration audit attribution.

These are bounded additions, not proof of system-wide parity. Student
lifecycle API coverage now also includes dependent form choices and the
downloadable roster template. The complete route-family disposition is in §9.8;
external client acceptance, representative-data performance, and
tenant-enabled verification remain open. A broader web progression regression
currently fails because a completed SHS 3 student is absent from the registry;
that failure is outside the API implementation. See `docs/API.md` for request
fields and response semantics.

## 4. Corrections to the earlier summary

| Earlier statement | Corrected position |
| :--- | :--- |
| “Status transitions” exist for corrections. | Pending, approved, and rejected transitions exist. `cancelled` exists only as a model choice; no service or route uses it. |
| Requests and decisions send notifications. | They create in-app `StaffNotification` rows. There is no push delivery. |
| Report export records audit data. | It writes both `DataExportLog` and `AuditEvent`; the response is synchronous and direct. |
| Report date filters are missing. | They are implemented for reports that consume a period. The narrower true statement is that point-in-time reports ignore them and the API does not reject them. |
| The QR identifier is a UUID with optional expiry. | Correct. It is not signed or short-lived by default; the default TTL is `0` (never expires). |
| FCM delivery is unverified. | Stronger: no sender or delivery mechanism exists in this checkout. Only registration and in-app feeds exist. |
| Audit events are append-only. | Model-enforced append-only at the application layer; database-level immutability is not proven. |
| Gate movements are recorded in the audit trail. | Movement timestamps live on `ExeatMovement`/`ExeatReconciliation`; they are not separate `AuditEvent` rows. |
| Student cards have no card number or issue date. | Correct for both the API response and the model. |
| Gate duty has web routes/models but no mobile routes. | Incorrect; the API exposes admin/senior list/create/cancel assignment routes and applies shared feature and validation policies. A gate-officer self-service shift list remains absent. |
| Report filters lack house/form/status. | Correct, and audit filters also lack house/form/status. |

## 5. Decisions required before implementation

These are blocking for the affected workstream. They should be recorded in the
contract or an ADR, not inferred from the current code.

| ID | Decision | Why it blocks |
| :--- | :--- | :--- |
| D1 | **Resolved 2026-10-27:** the v1 correction surface is defined from the existing web workflow as list, detail, request, and decision. The Android repository is still unavailable, so client acceptance is a Phase 7 gate. | Backend shape is unblocked. Exact client rendering and retry behavior remain unverified until the client is available. |
| D2 | Define report filter semantics: caller-selected house, form/class meaning, status filter, and whether point-in-time reports must reject or ignore period filters. | Adding filters changes authorization and report-service behavior. |
| D3 | Decide whether the gate token remains a revocable UUID with optional expiry or becomes a signed, short-lived token. | This is a token-model and printed-card migration, not a serializer change. |
| D4 | Define push provider(s), credentials, event payloads, retry budget, and delivery SLA. | No provider or outbox exists; reliable delivery needs infrastructure. |
| D5 | Define card number, issue date, card expiry, ownership, and reissue semantics. | A schema change without ownership rules creates duplicate identifiers and printing problems. |
| D6 | Decide whether audit immutability must be enforced at the database layer and what retention applies. | The current model methods do not stop queryset updates or direct SQL. |
| D7 | **Resolved 2026-10-27:** cancellation is not in v1. The `cancelled` status remains unused; callers must request a new correction instead. | The decision removes cancellation from the Phase 2 scope. A future cancellation feature needs a service transition, audit event, and permission rule. |
| D8 | **Resolved for v1:** verification requires the gate role and `exeat_gate` entitlement but not an active assignment; departure/return require `can_log_gate_check()`. | Verification is read-only and the gate role remains the access boundary; changing this policy requires explicit product approval. |

## 6. Backend-first plan and dependencies

### Phase 0 - Freeze the contract (blocking)

D1, D7, and D8 are resolved. Resolve the remaining decisions (D2-D6) and
produce a short contract addendum with endpoint lists, roles, payloads, status
codes, scope rules, and explicit “not in v1” items. Do not start schema or client
work before D2-D6 are decided.

**Exit criteria:** signed-off contract addendum; the Android client confirms the
same behaviors.

### Phase 1 - Publish the corrected API contract (this pass)

- Correct `docs/API.md` where it overstates gate scan auditing and ambiguous
  admission/index handling.
- Document the actual correction, report-filter, push, and card surfaces.
- Mark missing capabilities as “not in v1” rather than implying they exist.
- Keep the route inventory in `core/api/urls.py` as the implementation reference.

**Dependencies:** none, but final wording for D2-D5 waits on those decisions.
**Exit criteria:** no documented claim contradicts a test or a code path.

### Phase 2 - Roll-call corrections API (implemented 2026-10-27)

Reuses `RollCallCorrection` and `core/services/roll_call_corrections.py`; no
parallel workflow and no migration were introduced.

Implemented surface:

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/roll-call/corrections/` | A/S/H | List corrections, house-scoped for H; filters `status`, `session_id`, `student_id`; paginated. |
| `GET` | `/roll-call/corrections/<id>/` | A/S/H | Detail, including evidence, remarks, entry, and session. |
| `POST` | `/roll-call/sessions/<session_id>/entries/<entry_id>/corrections/` | A/S/H/T | Request a correction for a completed/expired entry. |
| `POST` | `/roll-call/corrections/<id>/decision/` | A/S | Approve or reject; reviewer from the token. |

Implementation notes:

- Every lookup is scoped with
  `filter_queryset_by_house(..., "entry__session__house_id")` before the service
  is called.
- The service now raises `RollCallCorrectionError`, a `ValueError` subclass with
  a stable code and optional field errors. Existing web views still catch
  `ValueError`, so their behavior is unchanged.
- Open sessions return `409 roll_call_state_error`.
- Duplicate pending requests return `409 correction_pending`; the view also maps
  `IntegrityError` and the unique-constraint `ValidationError` for the
  concurrent case.
- Self-review returns `403 approval_forbidden`; a stale entry returns
  `409 correction_stale`; a decided correction returns `409 correction_decided`.
- Evidence is required for Present/Absent and conduct-linked changes and is
  returned as an `evidence` field error.
- Create and decision use `@idempotent`; the key is scoped to the token and path.
- The requester and reviewer always come from `request.api_user`.
- Responses expose the correction status, timestamps, requester/reviewer, and
  audit-backed state, but no unrelated audit metadata.
- Cancellation is intentionally absent (D7).

**Dependencies:** D1 and D7, both resolved. No migration.
**Acceptance:** `core/api/tests/test_roll_call_corrections.py` covers closed and
open sessions, evidence, duplicate pending, self-review, stale entries, house
scope, idempotent replay, notifications, and audit events. The concurrent
duplicate path is mapped in code but is not stress-tested. Tenant isolation
relies on the existing tenant-bound token tests.

### Phase 3 - Complete the reporting contract

1. Document every report type and whether it consumes date/term.
2. Decide whether the API rejects or explicitly ignores period filters on
   point-in-time reports. Prefer a clear `400` or a documented `meta` flag over
   silent acceptance.
3. Add only the filters approved in D2. For a caller-selected house, intersect
   with `get_house_scope()`; never let a housemaster widen scope.
4. Keep CSV/XLSX/PDF behavior and both audit records. Add template metadata only
   if the client needs it.
5. If asynchronous or signed downloads are required, design a separate export
   job/artifact/download-token flow. Do not overload the existing synchronous
   endpoint.
6. Add audit filters only where the data model can support them; house/status
   filters likely need denormalized fields or a join and should not be inferred
   from free-text metadata.

**Dependencies:** D2, D6.
**Acceptance:** invalid dates and inverted ranges fail clearly; unknown report
types fail; point-in-time semantics are explicit; house/tenant boundaries cannot
be crossed; export audit rows contain the same filters the caller used.

### Phase 4 - Gate authorization and token decisions

1. **Implemented in this checkout:** API departure/return call
   `can_log_gate_check()` and return `403 gate_duty_required` when enforcement
   is on and the actor has no active assignment. Gate Officer denial and
   administrator bypass are tested in the API lifecycle suite.
2. Keep the resolved D8 policy: verification is a read/scan action that does
   not require an active shift; role and feature checks still apply.
3. Add mobile gate-duty read routes only if the client needs them. Reuse the
   existing assignment model and web validation; do not duplicate overlap or
   approver rules.
4. Fix the two contract mismatches:
   - admission and index identifiers are unique model/database fields; and
   - narrow the contract to the existing successful-student-scan audit
     behavior. Broader scan-outcome auditing remains optional.
5. If signed tokens are required (D3), design and migrate them separately. The
   current UUID is a public identifier, not a pass token; do not describe it as
   signed or short-lived.

**Dependencies:** D3. D8 is resolved for v1.
**Acceptance:** API and web enforce the same movement gate-duty rule; verification
policy is documented; scan auditing and identifier uniqueness are accurately
described; token rotation/revocation tests pass.

### Phase 5 - Implement push delivery

1. Add a provider abstraction and one concrete provider for the approved
   platform. FCM HTTP v1 is the usual Android choice; APNs is separate.
2. Add a durable outbox model with tenant, user, device, event key, payload,
   status, attempts, next attempt, provider message id, and last error.
3. Enqueue outbox rows when `StaffNotification`/`RollCallNotification` are
   created, preferably through one service hook rather than scattered signals.
4. Add a Celery task with retry/backoff, invalid-token deactivation, and
   per-tenant provider credentials.
5. Keep `/devices/` as the registration surface; add no client-visible push
   secrets.
6. Define the SLA as queued/best-effort, not guaranteed. The client must keep
   polling `/notifications/` and `/dashboard/`.

**Dependencies:** D4; FCM/APNs credentials; Celery worker and beat in the target
environment.
**Acceptance:** registration and rotation; logout deactivation; outbox dedupe;
retry and terminal failure; invalid-token removal; tenant isolation; no guardian
phone numbers or sensitive payloads in push bodies.

### Phase 6 - Card metadata (only if required)

If D5 confirms a separate card identity:

- Add card number, issue date, optional card expiry, issuing staff, and reissue
  reason/status to the student or a card-issue model.
- Define uniqueness per tenant and the relationship to `admission_no`.
- Add issue/reissue endpoints, audit events, and print-batch metadata.
- Decide whether card expiry is independent of `public_token_expires_at`.
- Migrate existing cards and keep QR rotation working.

**Dependencies:** D5, `student_id_cards` feature.
**Acceptance:** card number uniqueness, reissue history, printed-card migration,
tenant isolation, and role tests.

### Phase 7 - Client integration and end-to-end verification

- Publish the agreed contract and generate or hand-maintain client types.
- Run the Android client against a tenant test environment, not a shared host.
- Verify login/refresh, house scope, correction workflow, report filters and
  exports, gate enforcement, notification polling, and device logout.
- Run targeted API suites, then the full core suite.
- If D6 requires it, add database-level audit protection in a separate,
  reversible migration and test it against fixtures.

**Dependencies:** Phases 1-6 and the Android client.
**Exit criteria:** the client can perform every agreed flow using only documented
endpoints; no endpoint relies on undocumented behavior; audit and scope tests
pass on a tenant test environment.

## 7. Recommended sequence

```text
D1, D7, and D8 resolved; D2-D6 remain
    |
    +--> Phase 1 contract correction (done)
    |
    +--> Phase 2 corrections API (done; see the implementation note above)
    |
    +--> Phase 3 reporting contract (after D2)
    |
    +--> Phase 4 gate authorization/token (after D3)
    |
    +--> Phase 5 push delivery (after D4 and credentials)
    |
    +--> Phase 6 card metadata (after D5)
    |
    +--> Phase 7 client E2E (after all in-scope phases)
```

## 8. What not to do

- Do not build a second correction workflow beside `RollCallCorrection`.
- Do not add a caller-selected house filter without intersecting it with the
  caller’s existing scope.
- Do not describe the UUID `public_token` as a signed or short-lived pass token.
- Do not add push registration and claim delivery until an outbox and sender
  exist.
- Do not add a card number that duplicates `admission_no` without an explicit
  ownership decision.
- Do not rely on `AuditEvent.save()` as proof of database immutability.
- Do not let the API and web diverge on gate-duty enforcement.

## 9. System-wide API completion roadmap

The phases above address known mobile API contract gaps. They do **not** by
themselves establish that the API represents the whole school application. This
roadmap expands the scope to a deliberate, testable API parity target while
keeping the HTML interface and platform/operator surfaces separate.

### 9.1 Target and scope boundaries

**Target:** an authorized mobile or third-party client can complete every
approved school operational workflow using documented JSON endpoints, without
reimplementing business rules or bypassing web/API authorization. The API is a
supported interface to the system, not a second implementation of its business
logic.

**In scope by default:** tenant-scoped school workflows currently available
through `core/` web views, including students and progression, exeats and
guardian decisions, gate and roll call, conduct and disputes, notifications,
configuration, reports and exports, guardian messaging, and operational
follow-up. The API only exposes a workflow to roles already authorized for that
workflow; web availability does not imply every API role may use it.

**Out of scope unless separately approved:**

- Django Admin, server-rendered page/navigation behavior, and HTML-only
  interactions such as HTMX fragments.
- Public vendor marketing/enquiry pages in `website/`.
- Deployment, backup/restore, migration, import-seeding, and other operator
  management commands.
- A platform-operator API for tenant provisioning, subscriptions, billing,
  support access, or backups. These belong to a separately authenticated
  platform API and must not be mixed into tenant staff endpoints.
- Push delivery, signed QR/pass tokens, asynchronous exports, and expanded
  student-card lifecycle metadata unless the product decisions in §5 approve
  those capabilities.

**Initial assumptions:** the first client is the staff mobile app; parity means
approved school workflows rather than reproducing every screen; existing
services, models, roles, feature entitlements, and tenant boundaries remain
authoritative. Resolve these assumptions with the product owner before adding
new data models or changing workflow semantics.

### 9.2 Phase A — Establish the API parity baseline

1. Build a route inventory from `core/urls.py`, `core/api/urls.py`, and the
   school-facing forms/templates. Classify each web route as:
   - a reusable business operation;
   - a read/list/detail operation;
   - an HTML-only presentation route;
   - an operator/platform function; or
   - obsolete/duplicate behavior.
2. Map each in-scope operation to an existing API endpoint, shared service,
   model transition, permission check, audit event, and focused test. Record
   `implemented`, `partial`, `missing`, or `excluded` with evidence; do not
   infer completeness from route names alone.
3. Specifically validate API parity candidates visible in the web route map:
   student registration/import/promotion, conduct incidents, disputes,
   guardian exeat decisions, configuration entities/settings, and any
   remaining report/demographics operations. Reconfirm the implemented gate
   duty, late-return, capacity-exception, scheduled-report, and SMS opt-out
   flows against the current web behavior rather than treating them as missing.
4. Compare request methods, validation, side effects, response fields,
   pagination/filter behavior, feature gates, role/house scope, and error
   semantics for each corresponding web/API operation.
5. Add an API coverage matrix to this document or a linked contract appendix,
   recording the accepted scope and a named acceptance test for every row.

**Exit criteria:** all school-facing routes have a disposition; all required
workflows have an owner and priority; unclear or intentionally omitted
capabilities are explicitly marked as decisions or exclusions.

### 9.3 Phase B — Close authorization and workflow correctness gaps

1. Re-verify the existing API departure/return gate-duty checks and keep the
   resolved D8 verification policy consistent with §5 and Phase 4.
2. Audit each API mutation against its web counterpart for role, house,
   tenant, feature-entitlement, active-calendar, state-transition, and
   approval rules. Put rules in shared services/policies where possible.
3. Ensure request identity and approver identity always come from the
   authenticated token, never caller-supplied user IDs.
4. Make consequential state changes transactional and idempotent where
   retries could otherwise create duplicate records or side effects.
5. Verify sensitive read endpoints apply scope before serialization; test
   cross-house, cross-role, cross-feature, and cross-tenant denial paths.
6. Define consistent audit behavior for successful and rejected sensitive
   operations, without logging credentials, guardian phone numbers, or
   unnecessary student data.

**Exit criteria:** API permissions are no weaker than the corresponding web
workflow; shared business transitions behave identically; regression tests
prove tenant isolation and prevent privilege/scope widening.

### 9.4 Phase C — Implement approved missing school workflows

Use the Phase A matrix to sequence these bounded slices; only implement items
accepted as in-scope. Reuse existing forms' validation intent, domain services,
and models, but define JSON serializers and stable error shapes at the API
boundary.

1. **Student lifecycle:** registration/editing, roster import preview and
   commit, progression preview and confirmation, and any explicitly required
   lifecycle action. Preserve uniqueness, cohort confirmation, required-field,
   allocation, and audit behavior. Treat uploads as bounded, validated
   multipart operations with explicit limits and error responses.
2. **Conduct and disputes:** list/detail/create and authorized review or
   resolution transitions, including linked student/house scoping, state
   checks, evidence/reason validation where required, and audit/notification
   effects.
3. **Exeat/guardian workflows:** compare web request, review, confirmation,
   guardian consent/decision, override, reconciliation, and cancellation
   semantics. Expose only approved token flows; do not return reusable
   guardian decision secrets in ordinary authenticated responses.
4. **Gate and operational follow-up:** gate-duty assignment read/write if
   needed by the client, late-return incident resolution, and capacity
   exceptions. Reuse existing overlap, assignment, approver, and gate-duty
   policy; do not duplicate checks in views.
5. **Configuration:** expose only explicitly authorized settings and
   reference-data operations. Separate low-risk reference reads from
   privileged writes, preserve singleton/active-term invariants, enforce
   feature gates, and audit changes. Do not expose arbitrary model CRUD.
6. **Reports and scheduled work:** scheduled report subscription list/create/
   reactivate/deactivate is implemented; delivery remains asynchronous email
   to the subscribing staff member. Assess whether approved demographics are
   needed, clearly separate synchronous export from asynchronous jobs, and
   resolve D2 filter semantics and D6 audit retention before extending queries.
7. **Guardian messaging:** campaign approval and opt-out register API routes
   exist and reuse server-side recipient/consent safeguards. Verify paused-SMS
   behavior and quota/delivery parity against the web flow; never expose
   guardian contact lists to mobile clients.
8. **Optional infrastructure:** implement push, card metadata, signed pass
   tokens, or asynchronous export only after their decisions and operational
   prerequisites are approved in §5.

For each slice, define endpoint/methods, request and response schema, role and
scope matrix, feature key, state machine, idempotency behavior, audit and
notification effects, and error/status mapping before implementation.

**Exit criteria per slice:** focused API tests cover success, validation,
permission denial, scope denial, invalid state, replay/race behavior where
relevant, audit/notification effects, and tenant isolation; web regression
tests remain green for shared workflows; migrations are reversible and
tenant-safe when required.

### 9.5 Phase D — Publish a reliable API contract

1. Keep `core/api/urls.py` and tests authoritative; update `docs/API.md` in the
   same change as every endpoint or contract change.
2. Document authentication, role/scope rules, feature gates, pagination,
   ordering, filtering, upload limits, idempotency, status codes, and
   side-effects for every endpoint.
3. Choose and maintain a machine-readable OpenAPI contract if supported by
   the agreed client/tooling. It must match actual behavior and avoid
   undocumented generated defaults.
4. Add contract checks for representative success/error envelopes and ensure
   unknown API routes continue to return JSON.
5. Version incompatible changes deliberately; preserve `/api/v1/` behavior
   or publish a migration path rather than silently changing established
   clients.

**Exit criteria:** a client can implement the accepted workflows using the
published contract alone; no documented endpoint, role, field, or status
contradicts the implementation/tests.

### 9.6 Phase E — Client and release verification

1. Run API suites with tenancy disabled and enabled, using isolated PostgreSQL
   test databases and the repository's test-database cautions in
   `task_plan.md` §6–7.
2. Exercise each accepted workflow against a tenant test environment with the
   actual mobile client, including token refresh/revocation, retries, uploads,
   deep links, and offline behavior where applicable.
3. Verify representative users for every role and house assignment, plus
   disabled feature flags and two-tenant isolation.
4. Validate performance on large paginated lists, avoid unbounded nested
   responses, and confirm export/upload size limits and query behavior.
5. Release in slices behind existing feature controls where appropriate;
   provide migration/backfill/rollback steps for schema changes and monitor
   API error rates, task failures, and audit records.

**System-completion exit criteria:** every accepted school workflow in the
coverage matrix is either implemented and client-verified or explicitly
excluded with product-owner approval; all authorization and tenant-boundary
tests pass; API documentation is current; no known critical workflow gap or
web/API business-rule divergence remains.

### 9.7 Consolidated dependency order

```text
Scope and product decisions
        |
        v
Phase A: route/workflow coverage matrix
        |
        v
Phase B: authorization and shared-workflow correctness
        |
        +--> Phase C: prioritized feature slices
        |         (dependencies and policy decisions per slice)
        |
        v
Phase D: contract/docs/schema checks
        |
        v
Phase E: tenant-aware client and release verification
```

Known decisions D2-D6 in §5 remain blockers only for the capabilities
they affect. The route/workflow inventory and authorization review can proceed
without deciding optional push, card metadata, or signed-token work.

### 9.8 `core/urls.py` route-family disposition

This table classifies the school-facing route families declared in
`core/urls.py`. It records workflow/API coverage separately from HTML
presentation and external acceptance; API presence alone does not certify
tenant-enabled behavior or mobile-client usability.

| Web route family | API disposition | Explicit boundary or remaining check |
| :--- | :--- | :--- |
| Login, logout, and dashboard (`login/`, `logout/`, `/`) | Token login/refresh/logout, device/session management, metadata, dashboard summary, and search are available through `/auth/`, `/meta/`, `/dashboard/`, and `/search/`. | HTML sign-in/navigation and dashboard rendering remain web-only. |
| Houses and student registry (`houses/`, `students/`) | Reference data, occupancy, paginated list/detail/search, dependent registration/allocation options, register/edit, photo, import/template/preview/commit, progression preview/confirm, ID-card read/export, and public-token rotation are exposed. | HTML card layout and print presentation remain web-only; client and tenant-enabled checks remain open. |
| Exeats and public guardian/student flows (`exeats/`, `verify/student/`, guardian decision token route) | List/detail, request, approve/reject, bulk approval, confirmation, override, cancel, reschedule, reconcile, post-hoc review, public guardian decision, and public student pass/status routes exist. | Printable/HTMX page behavior is excluded. External public-link/client acceptance remains open. |
| Conduct and disputes (`conduct/`, `disputes/`) | Conduct list/detail/create and dispute list/detail/create/decision are exposed with role and house scoping. | Any unmodeled conduct correction/review transition remains excluded until a domain workflow exists. |
| Gate, roll call, and operational follow-up (`operations/`) | Gate overview/verify/depart/return; roll-call session, entry, correction, notification, and absence-follow-up operations; gate-duty assignments; late-return resolution; and capacity exceptions are exposed. | The API voids roll-call sessions to preserve history. Gate duty has no separate officer self-service shift-list operation. Active-duty verification policy remains the documented v1 decision. |
| Notifications and global search (`notifications/`, `search/`) | Paginated notifications, read/read-all, device registration/deactivation, and scoped global search are exposed. | Push provider delivery, retries, and delivery audit are not implemented in this checkout. |
| Reports and scheduled work (`reports/`) | Detailed reports, exports, KPI/demographics/SMS usage, scheduled report subscriptions, and configuration audit are exposed. | Print/HTMX rendering is web-only. Point-in-time reports currently accept but ignore period filters; asynchronous exports are excluded. |
| Guardian messaging (`reports/sms-group/`, `reports/sms-opt-out/`) | Campaign list/preview, all recipient scopes, standard approval, emergency send/review, pause behavior, opt-out record/revoke, and shared quota/delivery safeguards are exposed. | SMS broker/provider integration is existing infrastructure; inbound STOP processing is not implemented. Tenant-specific SMS workflow and client acceptance remain open. |
| Configuration (`configuration/`, `operations/settings/`) | School identity, SMS and operational settings, academic activation, allowlisted configuration entities, staff accounts, and student-card export operations have API routes. | The HTML hub and arbitrary model CRUD are excluded; only explicit settings/entity operations are supported. |

The route-family comparison found and closed the missing configuration-audit
report and guardian-SMS preview/emergency workflow routes. The disposition does
not imply the overall system-completion exit criteria above are met: tenant-
specific workflow verification beyond token isolation, client acceptance,
representative-data performance, and product-owner approval of optional
exclusions are still release gates.

**Verification evidence (2026-11-10):** all `core.api.tests` passed (257 tests)
against an isolated PostgreSQL test database. The tenancy-enabled
`tenancy.test_api_isolation` suite passed (3 tests), provisioning two disposable
tenant schemas and verifying hostname-bound token isolation, school-specific
metadata, and tenant-local logout. Django system and migration drift checks,
Python compilation, and `git diff --check` passed. This verifies server-side
API tests and tenant token isolation, not client acceptance or integrations
that are absent from this repository.
