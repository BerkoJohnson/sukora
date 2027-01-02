# Mobile API v1

The staff mobile API is a Django-native JSON API mounted at **`/api/v1/`** on
each school's verified hostname. It is intentionally not built on Django REST
Framework: the URL map, request parsing, role checks, envelopes and pagination
live in `core/api/` so the web application and the mobile API share the same
models, services and permission constants.

> **Tenant rule:** every request must go to the school's own hostname. A bearer
> token issued by School A must never work on School B. The app stores the
> school's canonical origin during onboarding and must never accept a
> user-supplied base URL afterwards.

---

## 1. Tenant binding and URL pinning

1. During onboarding the app loads
   `GET https://<marketing-host>/api/v1/public/schools/?page=1` (no token) and
   follows the response pagination until it has loaded every active school
   with a verified primary domain. It displays the school name, not the
   hostname or API address. Search is available with `q=<school-name>`.
2. When the user selects a school, the app reads that row's `api_base_url` and
   stores it with the school identity in private app configuration. It must not
   render the address, ask the user to type it, or allow the user to edit it.
   The endpoint contains the technical address for the app to use; it is not a
   user-facing value.
3. Before login, the app can call
   `GET https://<selected-school-host>/api/v1/public/school/` to verify the
   selected school's identity and canonical origin.
4. Login, refresh and `GET /meta/` also return the canonical origin. If the
   origin changes (for example, a school migrates from `school.example.org` to
   `portal.school.example.org`), the app must require a fresh onboarding
   rather than silently following a new host.

Hostnames are matched by `tenancy.VerifiedDomainRoutingMiddleware` against the
`Domain` table. Unknown hosts, inactive tenants and unverified domains receive a
JSON error for `/api/` paths instead of the web 404 page. Unauthenticated
school-host paths are limited to school discovery, public guardian decisions,
and public student-pass status/reporting. The public directory `public/schools/`
is served from the marketing host.

### Tokens

- Opaque bearer tokens; the raw value is shown **once** at login, refresh, or
  invite redemption.
- Stored in the school's schema as a SHA-256 hash plus a short display prefix.
  A database dump cannot recover a usable token.
- Default lifetime: **30 days** (`API_TOKEN_TTL_DAYS`).
- `POST /auth/refresh/` rotates the token and revokes the old one. The app must
  replace its stored token atomically.
- Maximum active tokens per user: **8** (`API_TOKEN_MAX_PER_USER`). Logging in
  on a ninth device revokes the oldest token.
- Session cookies are never accepted. A browser session alone gets
  `401 authentication_required`.
- Send `Authorization: Bearer <token>` and `Accept: application/json`.

### Biometric login

The server never receives fingerprint or face data. Biometric login is a local
unlock of the token already stored in the platform secure store:

- Android: Android Keystore-backed `EncryptedSharedPreferences` or equivalent.
- iOS: Keychain item with `kSecAccessControlBiometryCurrentSet` (or
  `BiometryAny` if the school accepts enrolment changes).
- Always keep the password/PIN fallback. If biometric enrolment changes and the
  secure item is invalidated, fall back to a normal login.
- Call `POST /auth/refresh/` on a schedule or before expiry. A revoked or
  expired token must send the user back to the login screen, not to a different
  school host.

---

## 2. Envelopes, errors and metadata

### Success

```json
{
  "data": { "...": "..." },
  "meta": {
    "request_id": "8f14e45fceea167a5a36dedd4bea2543",
    "server_time": "2026-10-23T09:15:00.123456+00:00",
    "school_timezone": "Africa/Accra",
    "api_version": "v1"
  }
}
```

Paginated collections add:

```json
"pagination": {
  "page": 1,
  "page_size": 25,
  "total": 132,
  "pages": 6,
  "has_next": true,
  "has_previous": false
}
```

### Errors

```json
{
  "error": {
    "code": "validation_error",
    "message": "The request could not be processed.",
    "request_id": "8f14e45fceea167a5a36dedd4bea2543",
    "fields": { "expected_return": ["Enter a valid ISO 8601 timestamp."] }
  }
}
```

- `X-Request-ID` is always returned. Supply `X-Request-ID` to correlate logs.
- `fields` is present only for field-level validation errors.
- Common codes: `authentication_required`, `role_forbidden`,
  `feature_unavailable`, `not_found`, `validation_error`, `conflict`,
  `rate_limited`, `upgrade_required`, `api_disabled`, `role_mismatch`,
  `account_not_ready`, `house_scope_denied`, `approval_forbidden`,
  `roll_call_state_error`, `gate_state_error`, `import_preview_invalid`,
  `import_preview_expired`, `promotion_preview_invalid`,
  `promotion_preview_expired`, `student_progression_conflict`,
  `gate_duty_already_cancelled`, `late_return_state_error`.
- Status codes: `200`, `201`, `204`, `400`, `401`, `403`, `404`, `405`, `409`,
  `413`, `415`, `426`, `429`, `503`.

### Common request rules

- All bodies are JSON objects. Empty bodies are accepted for action endpoints.
- Datetimes are ISO 8601 with an offset, for example
  `2026-10-24T14:30:00+00:00`. Dates are `YYYY-MM-DD`.
- IDs are UUID strings.
- Pagination: `?page=1&page_size=25` (max `API_MAX_PAGE_SIZE`, default 100).
- Ordering: `?ordering=full_name,-created_at`; only documented fields are
  accepted, and unknown fields return `400 invalid_ordering`.
- App version gate: send `X-App-Version: 1.4.0`. If
  `API_MIN_APP_VERSION` is configured and the supplied version is older, the
  API returns `426 upgrade_required`.

### Idempotency

State-changing POSTs that can be retried accept an `Idempotency-Key` header
(any opaque string, e.g. a UUID generated per user action):

```http
Idempotency-Key: 0f7e5c3a-8b1e-4f4f-9c3f-2b1a0d9e8c7b
```

Within the replay window (`API_IDEMPOTENCY_TTL`, default 24 hours) a replay
returns the original status and body with `Idempotent-Replayed: true`. A
concurrent duplicate gets `409 request_in_progress`. The key is scoped to the
token, path and key value, so reusing a key on a different endpoint is safe.

Idempotent endpoints include: exeat create/approve/reject/override/cancel/
reschedule/reconcile/review, gate depart/return, roll-call actions, student
registration/edit, roster-import commit, student progression confirmation,
student room allocation, capacity-exception creation, gate-duty management,
late-return resolution, staff-account creation, and SMS campaign creation/decisions.
Emergency SMS dispatch and review also accept an `Idempotency-Key`; preview is
read-only and does not.

### Feature gates

Roles are checked first, then subscription features. Feature keys:

`roll_call`, `exeat_gate`, `student_id_cards`, `sms_dispatch`,
`roster_import`, `advanced_reports`, `priority_support`.

A school without `exeat_gate` receives `403 feature_unavailable` from exeat and
gate endpoints even if the user's role is correct. When tenancy is disabled
(single-school deployment), every feature is treated as enabled.

---

## 3. Roles and scoping

| Role | Typical use |
| :--- | :--- |
| `HEADMASTER` | Everything `ADMIN` can do, plus the school's final decisions |
| `ADMIN` | School-wide administration, invites, all records. Makes the final decisions only while the school has no active `HEADMASTER` |
| `SENIOR_HOUSEMASTER` | School-wide student/exeat oversight |
| `HOUSEMASTER` | Own house's students, exeats, roll call |
| `HOUSE_TUTOR` | Own house's roll call; can request exeats, cannot approve |
| `TEACHER` | Requests requiring a Teacher confirmation, plus legacy requests created by that account |
| `GATE_OFFICER` | Gate verification and movements; no student registry |
| `MEDICAL` | Medical exeats only; can approve medical requests |

Scoping is enforced server-side by `core.permissions`:

- `filter_queryset_by_house()` scopes students, exeats and roll-call sessions.
- `filter_queryset_by_roll_call_dormitory()` scopes sessions, entries, absence
  follow-ups and corrections to the dormitories assigned to the account.
- `get_approvable_pending_for_user()` scopes the approval queue: admins and
  senior housemasters see all; housemasters see their house; the medical lead
  sees medical passes only.
- Teacher exeat lists and details are limited to requests requiring a Teacher
  confirmation and legacy requests created by that account; Teachers do not
  receive school-wide registry access. Confirmations are role-scoped rather
  than assigned to an individual Teacher.
- Gate officers see school-wide gate data but cannot list the student registry
  or create/approve exeats.
- A user with `UNASSIGNED` role cannot log in (`403 account_not_ready`).
- The `role` sent during login is a UX hint. If it differs from the stored
  `UserProfile.role`, login fails with `403 role_mismatch`.

---

## 4. Endpoint reference

Role abbreviations: **A** = admin, **S** = senior housemaster, **H** =
housemaster, **T** = house tutor, **G** = gate officer, **M** = medical lead.
The `TEACHER` role is written out where it applies.

### 4.1 Onboarding and session lifecycle

| Method | Path | Auth | Roles | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/public/school/` | No | — | School identity for this host |
| `GET` | `/public/schools/` | No | — | Public school directory (marketing host) |
| `GET` | `/public/students/<token>/pass/` | Public token | Student-pass status |
| `POST` | `/public/students/<token>/pass/` | Public token | Report a movement concern |
| `POST` | `/auth/invites/validate/` | No | — | Preview an invite code |
| `POST` | `/auth/invites/redeem/` | No | — | Create the staff account and sign in |
| `POST` | `/auth/login/` | No | — | Password login |
| `POST` | `/auth/refresh/` | Bearer | Any | Rotate the bearer token |
| `POST` | `/auth/logout/` | Bearer | Any | Revoke this device token |
| `POST` | `/auth/logout-all/` | Bearer | Any | Revoke every token for this user |
| `GET` | `/auth/me/` | Bearer | Any | Current user, school, features, unread counts |
| `POST` | `/auth/password/` | Bearer | Any | Change password; other tokens revoked |
| `GET` | `/auth/devices/` | Bearer | Any | List active device sessions |
| `DELETE` | `/auth/devices/<token_id>/` | Bearer | Any | Revoke one device session |
| `GET` | `/staff/invites/` | Bearer | A | List invites (`?status=open|accepted|revoked|expired`) |
| `POST` | `/staff/invites/` | Bearer | A | Create an invite; returns raw `code` once, or sends it |
| `DELETE` | `/staff/invites/<invite_id>/` | Bearer | A | Revoke an unaccepted invite |

**Invite validation**

```http
POST /api/v1/auth/invites/validate/
Content-Type: application/json

{"code": "EDEN-ABCD-EFGH"}
```

Returns role, name hints, house and campus (if any), expiry and school identity.
A wrong, used, expired or revoked code returns `404 invalid_invite`.

**Invite redemption**

```http
POST /api/v1/auth/invites/redeem/
Content-Type: application/json

{
  "code": "EDEN-ABCD-EFGH",
  "username": "ama.mensah",
  "password": "…",
  "first_name": "Ama",
  "last_name": "Mensah",
  "phone_number": "+233240000000"
}
```

Returns the same session payload as login with `201`. Invite codes are hashed at
rest, single-use, and expire after `API_INVITE_TTL_DAYS` (default 7). House
roles require a house on the invite; house staff and senior housemasters require
a phone number. A code also stops when its sender is switched off or is no longer
an `ADMIN` or `HEADMASTER`. Both endpoints return `403 subscription_read_only`
while the school's subscription is read-only.

**Creating an invite**

```http
POST /api/v1/staff/invites/
Authorization: Bearer <token>
Content-Type: application/json

{
  "role": "TEACHER",
  "first_name": "Ama",
  "last_name": "Mensah",
  "phone_number": "0240000000",
  "email": "",
  "campus_id": "…",
  "all_campuses": false,
  "send_by": "sms"
}
```

- `role` cannot be `HEADMASTER`, `ADMIN` or `UNASSIGNED`.
- In a school with campuses, send `campus_id`, or `"all_campuses": true` on
  purpose. House roles need `house_id` instead and follow the house's campus.
- `send_by` is `code` (the default), `sms` or `email`. `code` is in the response
  only for `code`; a sent code is never returned.
- Each invite has `status` (`open`, `accepted`, `expired`, `revoked`) and
  `sending` (`shown`, `waiting`, `sent`, `failed`, `unsure`). A code that stopped
  because of its sender, role, house or campus is reported as `revoked`.

**Login**

```http
POST /api/v1/auth/login/
Content-Type: application/json

{
  "username": "ama.mensah",
  "password": "…",
  "role": "HOUSEMASTER",
  "device": {
    "device_id": "android-installation-id",
    "device_name": "Pixel 8",
    "platform": "android",
    "app_version": "1.4.0"
  }
}
```

`role` is optional. `device_id` is strongly recommended: logging in again with
the same device id replaces that device's previous token.

**Session payload**

```json
{
  "token": "raw-opaque-token",
  "token_type": "Bearer",
  "expires_at": "2026-11-22T09:15:00+00:00",
  "canonical_origin": "https://school.example.org",
  "user": { "id": "…", "full_name": "…", "role": "HOUSEMASTER", "capabilities": { } },
  "school": { "name": "…", "short_name": "…", "logo_url": null },
  "features": { "roll_call": true, "exeat_gate": true }
}
```

**Change password**

```json
{"current_password": "…", "new_password": "…"}
```

Uses Django's configured password validators. All other tokens are revoked;
the current token stays valid.

### 4.2 Bootstrap, reference and home

| Method | Path | Auth | Roles | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/search/?q=` | Bearer | A/S/H/T/M/G/Teacher | Role-scoped cross-workflow search |
| `GET` | `/houses/occupancy/` | Bearer | A/S | House, dormitory, and room occupancy overview |
| `GET` | `/meta/` | Bearer | Any | User, school, canonical origin, features, enums |
| `GET` | `/reference/` | Bearer | Any | Terms, years, campuses, houses, dormitories, rooms, programmes, classes, staff |
| `GET` | `/dashboard/` | Bearer | Any | Role-aware home summary |
| `GET` | `/notifications/` | Bearer | Any | Merged staff + roll-call notification feed |
| `POST` | `/notifications/read-all/` | Bearer | Any | Mark all (or one `kind`) read |
| `POST` | `/notifications/<id>/read/` | Bearer | Any | Mark one notification read |

`/dashboard/` returns only sections the role may see:

- `scope` — `school_wide`, the assigned `house` (if any), and the assigned
  `campus` (if any). `school_wide` is `false` for staff limited to a campus.
- `students` — totals/enrolled/boarding/on-exeat for A/S/H (house-scoped for H).
- `exeats` — active, on-pass, overdue, today's departures/returns, upcoming;
  `pending_approvals` and `latest_pending` for approvers.
- `gate` — on-pass and overdue counts for A/G.
- `roll_call` — in-progress sessions, unmarked entries, latest session for
  A/S/H/T.
- `notifications` — unread counts and the five newest items.

`/reference/` limits houses, dormitories, rooms, staff, and student counts to
the assigned house for house-scoped staff. School-wide administrators and
senior housemasters receive school-wide structure. Other roles without a house
assignment receive no house structure; academic terms and class/programme
choices remain school-wide reference data.

Staff assigned to a campus (`capabilities.campus_id` and `campus_name` in
`/meta/`) receive only that campus's structure, including class groups, and
`campuses` contains just that campus. Administrators and staff without a campus
receive every active campus. Records on another campus return `404`, including
exeat reviews, incident-referral students, and academic class endpoints; a class
the caller directly teaches or manages stays open. A capacity exception for
another campus's dormitory returns `400 validation_error`. House and
student payloads carry `campus_id`; class groups also carry `school_level`,
`grade_number`, and `stream`; students also carry `school_level`. `programme`
is `null` for basic-level classes and students.

The response also includes active `exeat_categories` for callers with Exeat
access and active `disciplinary_codes` for callers with conduct access; each
list is empty when the caller lacks that capability. The `/meta/` capability
map includes `roll_call_dormitory_ids` (assigned dormitory IDs; school-wide
administrators and senior housemasters report `null`).

Notification IDs are namespaced: `staff:<uuid>` and `roll_call:<uuid>`. A bare
UUID is also accepted for convenience. Each item has `source`, `kind`,
`kind_display`, `title`, `message`, `url`, `read_at`, `is_read`, `created_at`.
Feed filters: `?unread=true`, `?kind=late_return|exeat_review|roll_call|…`,
`?page=`, `?page_size=`.

`POST /notifications/read-all/` accepts an optional body
`{"kind": "late_return"}` to mark only one kind.

`GET /search/?q=<query>` returns up to five students, exeats, and conduct
records, plus up to four houses and dormitories when the caller's role permits
those categories. Every category is independently role- and house-scoped;
categories the caller cannot access are empty. Queries shorter than two
characters return empty lists with `is_short: true`.

`GET /houses/occupancy/` is available to administrators and senior
housemasters. It returns paginated house records with nested dormitory/room
occupancy, effective capacity, active temporary capacity exceptions, placement
gaps, and house-health indicators. School-wide summary totals are independent
of pagination. This exposes the occupancy data used by the web house register.

### 4.2.1 Configuration

These configuration endpoints are restricted to `ADMIN` and `HEADMASTER`.
Staff-account management is exposed only through its dedicated endpoints;
arbitrary model access is not available. Once a school has a `HEADMASTER`
account, `ADMIN` gets `403` when creating, changing or deleting one. Nobody can
invite a `HEADMASTER` or an `ADMIN`.

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET`, `PATCH` | `/configuration/operational-settings/` | Read or partially update operational timing and gate enforcement settings |
| `GET`, `PUT` | `/configuration/sms/` | Read or change the SMS sending switch |
| `GET`, `PATCH` | `/configuration/school-identity/` | Read or partially update school identity and student ID defaults |
| `GET`, `POST` | `/configuration/staff/` | List staff accounts or create one |
| `PATCH`, `DELETE` | `/configuration/staff/<id>/` | Update or remove a staff account |
| `POST` | `/configuration/years/<id>/activate/` | Set the active academic year |
| `POST` | `/configuration/terms/<id>/activate/` | Set the active academic term |
| `GET`, `POST` | `/configuration/entities/<entity>/` | List or create an allowlisted configuration entity |
| `PATCH` | `/configuration/entities/<entity>/<id>/` | Partially update an entity |
| `DELETE` | `/configuration/entities/<entity>/<id>/delete/` | Delete an entity that has no dependent records |

Operational settings accept only `roll_call_timeout_minutes`,
`late_return_incident_after_minutes`,
`senior_housemaster_escalation_after_minutes`,
`headmaster_escalation_after_minutes`,
`absence_follow_up_deadline_hours`, and
`gate_duty_enforcement_enabled`. The existing form and model validation remain
authoritative. The SMS endpoint accepts `{"enabled": true|false}`; enabling
requires the `sms_dispatch` entitlement and background jobs. Changed values
are audit logged; repeating the current value does not create another audit
record.

School identity updates accept the editable `SchoolIdentityForm` fields:
`name`, `short_name`, `logo`, `address`, `contact_number`,
`student_id_default_layout`, `student_id_default_format`, `legal_name`,
`school_code`, `ges_code`, `enabled_levels` (an array of `KG`, `PRIMARY`, `JHS`,
`SHS`, `SHTS`), `ownership_category`, `residency_mode`, `timezone`, `currency`,
`language_code`, `locale`, `exeat_allowed_start_hour` (0–23),
`exeat_allowed_end_hour` (1–24, exclusive), `gate_departure_grace_minutes`
(0–1440), and `show_jhs_class_position` (`true` or `false`; whether JHS report
cards show class position). JSON requests
can update text/default fields. Use `multipart/form-data` for a logo upload;
`clear_logo` may be a multipart boolean string (`true` or `false`) to remove
the current logo. Uploading and clearing the logo in the same request is
rejected. The response includes `logo_url` and the current student ID defaults.

The allowlisted entity names are `year`, `term`, `period`, `programme`, `campus`, `house`,
`dormitory`, `room`, `classgroup`, `exeat_category`, and `disciplinary_code`.
Create and update payloads follow the corresponding existing model form fields;
unknown fields and invalid relationships return `400 validation_error`.
Lists are paginated. Deletion returns `409 configuration_entity_in_use` when
the entity has dependents or is the active year/term. Mutations are
audit-logged; entity creation accepts an `Idempotency-Key`. Academic activation
uses the shared activation services and records the acting administrator.

Staff-account endpoints reuse `StaffAccountForm` and the configuration-hub
role rules. The list includes only `is_staff` accounts and is paginated.
Creation requires `username`, `first_name`, `last_name`, `role`, and a starting
`password`; `email`, `phone_number`, `campus_id`, and `is_active` are optional.
Send `campus_id: null` to remove a campus assignment.
Housemasters and house tutors require `roll_call_dormitory_ids`, an array of
dormitory IDs they may access. Responses include those IDs and any linked
`house_id`/`house_name`. Housemaster house assignments are managed on the
separate HouseMaster assignment record, not through these staff-account
endpoints. Updates are partial, and an omitted or empty `password` preserves
the current password.
Responses never include a password or password hash. Create, update, and
removal write `ConfigurationAuditLog` entries. Administrators cannot remove
their own account or a superuser account; referenced accounts protected by the
database return `409 staff_account_in_use`.

Detailed reports are available at `GET /reports/` to administrators, senior
housemasters, and housemasters; housemasters receive only their assigned
house's data. Supported filters are `report` (default `housing`), `date_from`,
`date_to`, and `term`, plus `page` and `page_size` (maximum 100). There is no
caller-selected `house`, `class_group`/form, or `status` filter in v1. The
response contains report headers, the current rows, and the total
`record_count`.

The same roles can read the existing boarding KPI and demographics reports:

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/reports/boarding-kpi/` | Read the scoped boarding/welfare KPI pack |
| `GET` | `/reports/boarding-kpi/export/` | Export the filtered KPI pack |
| `GET` | `/reports/demographics/` | Read point-in-time boarding distributions |
| `GET` | `/reports/sms-usage/` | Read filtered SMS delivery health and monthly quota usage |
| `GET` | `/reports/config-audit/` | Read the administrator-only configuration change report |

The KPI endpoint accepts `term`, `date_from`, `date_to`, `page`, and
`page_size`; when no report filter is supplied it defaults to the current
academic term, matching the web report. The demographics endpoint is
point-in-time and accepts pagination only. Both reuse the report services,
scope housemasters to their assigned house, and paginate rows across report
sections. SMS usage accepts `date_from`, `date_to`, `term`, `page`, and
`page_size`; delivery figures use the requested house/date/term scope while
monthly quota usage remains tenant-wide, matching the existing report service.
Responses contain aggregate delivery statuses and failure reasons, not
recipient phone numbers or message bodies.

The KPI export accepts `term`, `date_from`, `date_to`, `format=csv|xlsx|pdf`,
and optional `purpose`. It applies the same house scope and current-term default
as the KPI read endpoint and records the shared data-export and audit records.

The configuration audit report accepts `date_from`, `date_to`, `page`, and
`page_size`; it is school-wide and administrator-only. It reads
`ConfigurationAuditLog`, which is distinct from the `/audit/events/` feed, and
returns configuration event summaries without exposing raw metadata.

The point-in-time reports `housing`, `placement_exceptions`, `room_register`,
and `data_completeness` do not consume `date_from`, `date_to`, or `term`. The
API currently accepts those parameters but they have no effect; the web
dashboard disables the controls. Invalid dates or an inverted range return
`400 validation_error`.

`GET /reports/export/?format=csv|xlsx|pdf` returns the file directly and records
both a `DataExportLog` row and an `export` `AuditEvent`. There is no
report-template metadata, asynchronous export job, or signed download URL in
v1.

Scheduled report email subscriptions are available only to administrators,
senior housemasters, and housemasters with the `advanced_reports` feature:

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/reports/scheduled-emails/` | List the authenticated staff member's subscriptions |
| `POST` | `/reports/scheduled-emails/` | Create, update, or reactivate a subscription |
| `POST` | `/reports/scheduled-emails/<id>/deactivate/` | Deactivate the member's subscription |

Creation accepts `report_type`, `frequency` (`daily` or `weekly`), `weekday`
(`0` Monday through `6` Sunday; required for weekly), `send_at` (`HH:MM` in
the school timezone), and `file_format` (`csv` or `xlsx`). Report type values
are `housing`, `attendance`, `exeats`, `discipline`, `placement_exceptions`,
`attendance_league`, `overdue_register`, `gate_conflicts`,
`approval_turnaround`, `exeat_analytics`, `room_register`, `staff_activity`,
`welfare_infirmary`, `data_completeness`, `movement_concerns`,
`conduct_normalized`, and `intervention_effectiveness`. Subscriptions are
unique per staff member, report type, and frequency; repeating a combination
updates and reactivates that subscription (`201` for create, `200` for update).
A staff account email is required.
The API never accepts a recipient address: scheduled delivery goes only to
that account's email and remains subject to its current report permissions.
Deactivation preserves the subscription record and audit history. Create and
deactivate accept an `Idempotency-Key`; list responses are paginated. The
subscription response includes its schedule, delivery state, and generic last
delivery error.

`GET /audit/events/` is restricted to administrators and senior housemasters.
It supports `action`, `date_from`, and `date_to` filters only; it has no
house/form/status filter. It returns paginated event summaries and deliberately
omits raw before/after payloads and metadata.

Administrators and Assistant Heads (Domestic) can list campaigns and preview recipient
counts. Standard campaign creation is administrator-only. Approval, emergency
sending and emergency review need the final say (`final_approvals` in the
sign-in capabilities): the `HEADMASTER`, or `ADMIN` while the school has no
active Headmaster. The Assistant Head (Domestic) keeps emergency sending and
review. `ADMIN` may still be the second person on a campaign the Headmaster
created.
Preview
uses `POST /sms/campaigns/preview/`; it accepts the same scope fields as campaign
creation and returns counts only, never phone numbers. Supported scopes are
`all_boarders`, `house` (requires `house_id`), `form` (requires `form`), and
`form_house` (requires both). `form` is one class year: `1`, `2`, or `3` for SHS
(`SHS1`–`SHS3` are also accepted and returned as `1`–`3`), or `KG1`–`KG2`,
`P1`–`P6`, `JHS1`–`JHS3`, or `SHTS1`–`SHTS3`. Only years that have classes are
accepted. Form scopes include active day and boarding
students; boarder scopes remain boarding-only. Preview returns
`estimated_recipients`, `withheld_opt_outs`, and `unreachable_students`
(`unreachable_students` is nonzero only for form scopes, and counts students
with no class or whose class does not say which year it is).

All three campaign endpoints accept an optional `campus_id`: a campus UUID, or
`all` for every campus. Administrators and staff without a campus default to
every campus. Staff assigned to a campus default to their own and may send `all`
only for an emergency broadcast; any other value returns `400 validation_error`.
Campaign and preview responses carry `campus` (`null` means every campus), and
campus staff list and review only campaigns that reach their campus.

Create a standard campaign with `POST /sms/campaigns/`, for example
`{"scope":"form_house","house_id":"…","form":"3","message":"…"}`. A different
administrator must approve a pending campaign through
`POST /sms/campaigns/<id>/decision/`. The final approver and Assistant Heads (Domestic)
can use `POST /sms/campaigns/emergency/` with the same scope fields plus a
required `reason`; emergency broadcasts dispatch immediately and must be
reviewed by a different senior-authorized account through
`POST /sms/campaigns/<id>/emergency-review/` with an `outcome` (`upheld`,
`escalated`, or `rejected`) and a required `note` for escalation or rejection.
A recorded review is final; a second one is refused.
The existing server SMS configuration, recipient opt-outs, quota checks,
durable delivery queue, and audit trail remain authoritative. Paused SMS blocks
preview and all new sends; campaign listing and emergency review remain
available. Campaign responses never include guardian phone numbers.

Administrators can maintain the manual opt-out register, including while SMS
sending is paused:

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/sms/opt-outs/` | List paginated opt-out history |
| `POST` | `/sms/opt-outs/` | Record or refresh an opt-out |
| `POST` | `/sms/opt-outs/<id>/revoke/` | Restore consent while preserving history |

Recording accepts `phone_number` or a `guardian` UUID, plus a required
`reason`. It uses the web form and shared opt-out service, which normalize
numbers, reject invalid requests, and require a selected guardian to have an
active student link. The stored phone is never returned; responses expose only
its final four digits. The authenticated administrator is recorded as the
operator. Revocation accepts an empty JSON object and records the revoking
administrator without deleting the entry. Record and revoke actions accept an
`Idempotency-Key`.

#### WhatsApp inbox

These need the `guardian_communication` feature and WhatsApp enabled for the
school. Administrators and domestic heads use them. Campus-limited staff see only
conversations with guardians of students on their campus; others return `404`.

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/whatsapp/conversations/` | List paginated conversations |
| `GET` | `/whatsapp/conversations/<id>/` | Read one conversation and its messages |
| `POST` | `/whatsapp/conversations/<id>/reply/` | Send a reply to the guardian |
| `POST` | `/whatsapp/conversations/<id>/resolve/` | Resolve a conversation, or reopen it |

The list accepts `q` (phone number or name) and `filter`: `all` (default),
`needs_reply`, `resolved`, `verified`, or `unrecognized`. Reply takes
`{"body": "..."}` and returns `201`. Resolve accepts an empty JSON object;
send `{"reopen": true}` to reopen. Both actions accept an `Idempotency-Key`.

### 4.3 Students

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/students/` | A/S/H | Paginated registry, house-scoped for H |
| `POST` | `/students/register/` | A/S | Create a student record |
| `POST` | `/students/<id>/edit/` | A/S | Partially update a student record |
| `POST` | `/students/import/preview/` | A/S | Validate a CSV/XLSX roster without writing records |
| `POST` | `/students/import/commit/` | A/S | Atomically import a previously validated roster |
| `GET` | `/students/import/template/` | A/S | Download the CSV roster template |
| `POST` | `/students/progression/preview/` | A/S | Preview promotion of one enrolled class cohort |
| `POST` | `/students/progression/confirm/` | A/S | Promote a previously previewed cohort |
| `GET` | `/students/search/?q=` | A/S/H | Fast search (name/admission/index, max 20) |
| `GET` | `/students/lookup/?q=` | A/S/H | Resolve scanned QR/URL or admission/index number |
| `GET` | `/students/options/` | A/S | Filter choices: houses, dormitories, rooms, programmes, classes, guardians. Campus-limited staff get only guardians of students on their campus |
| `GET` | `/students/registration-options/?type=` | A/S | Dependent class, dormitory, and available-room choices |
| `GET` | `/students/allocation-options/` | A/S | Dormitory rooms only for mobile placement |
| `GET` | `/students/<id>/` | A/S/H | Detail plus five recent exeats |
| `POST` | `/students/<id>/allocation/` | A/S | Assign a boarding student to a validated dormitory room |
| `GET` | `/students/<id>/photo/` | A/S/H | Private photo stream (`FileResponse`) |
| `GET` | `/students/<id>/id-card/` | A/S | ID-card metadata and QR URL |
| `POST` | `/students/<id>/rotate-public-token/` | A/S | Reissue the QR token |
| `POST` | `/students/id-card-exports/` | A | Queue a ZIP export of enrolled students' cards |
| `GET` | `/students/id-card-exports/<id>/` | A | Poll an export requested by this admin |
| `GET` | `/students/id-card-exports/<id>/download/` | A | Download the completed private ZIP |

`GET /students/registration-options/` supports `type=class_groups` with
`programme_id`, `type=dormitories` with `house_id` and optional student `gender`,
and `type=rooms` with `house_id`, `dormitory_id`, optional `gender`, and
optional `include_room_id`. Class choices include unassigned-programme classes;
dormitories are filtered by house and gender; rooms are limited to those with
available capacity, while a valid existing room can remain selectable for an
edit even when full. Unknown or invalid filters return `400`; missing
programme/house/dormitory records return `404`.

`POST /students/register/` accepts either a JSON object or
`multipart/form-data` when a `photo` is included. It uses the same
`StudentRegistrationForm` as the school interface, including active-calendar,
identifier uniqueness, guardian phone, class/programme, and dormitory/room
validation. Guardian records are linked or created by the shared form. A
successful request returns `201` with the student detail, writes an audit
event, and accepts an `Idempotency-Key`. The endpoint accepts a photo only
within `API_MAX_UPLOAD_BYTES`; the student-photo validator also enforces its
5 MiB and 25-megapixel limits. Housemasters cannot register students.

`POST /students/<id>/edit/` accepts a partial JSON object or multipart form and
fills omitted fields from the existing record before validating it with the
same form. Explicitly empty optional guardian fields clear those links.
A person blocked for that student (`D27`) is refused as a guardian, by name or
phone number, with `400 validation_error` on the guardian phone field.
Class progression is not editable here; use the preview/confirm workflow below.
Successful updates return `200`, record before/after audit snapshots, and accept
an `Idempotency-Key`. Housemasters cannot edit student records.

Roster import requires the `roster_import` feature and accepts only
`multipart/form-data` with a `roster_file` (`.csv` or `.xlsx`). Preview returns
`valid`, row count, recognized headers, sample rows, and validation errors. An
invalid roster returns `200` with `valid: false` and no `preview_token`; it
does not create records. A valid preview includes a signed `preview_token`
that expires after 20 minutes and is bound to the authenticated user and the
exact file name, size, and SHA-256 digest.

Commit must upload the same file and send the returned token as
`preview_token`. It revalidates the roster and commits all rows atomically;
changed, expired, or user-mismatched previews return `409` and import nothing.
Files are limited by `API_MAX_UPLOAD_BYTES` (default 10 MiB), and the shared
roster validator also enforces its file-type, row-count, active-calendar,
identifier, and placement rules. Commit returns `201` with `imported_count`,
writes an audit event, and accepts an `Idempotency-Key` to make retries safe.
Both operations are restricted to admins and senior housemasters.

`GET /students/import/template/` requires the `roster_import` feature and
returns the current CSV import headers as an attachment.

Student progression accepts JSON with `academic_year`, `source_class`, and
`target_class` UUIDs. The preview validates the same consecutive-form and
programme rules as the school interface, and returns the complete enrolled
cohort, count, and a signed 20-minute `preview_token` bound to the user,
selected records, and current cohort digest. Confirmation sends the same three
IDs and token. It rejects expired, mismatched, or stale previews with `409`,
then calls the shared atomic progression service to update class history and
student class assignments. The authenticated staff member is the recorded
actor; an audit event is written in the same transaction. Confirmation accepts
an `Idempotency-Key`. Both endpoints are restricted to admins and senior
housemasters.

`GET /students/<id>/id-card/` returns the nested student summary (including
`admission_no` and `index_number`, which is `""` for a KG, Primary or JHS pupil
without one), `public_token`, `public_token_expires_at`,
`public_qr_url`, and `layouts`. It does not return a separate card number or
issue date, and the student model stores neither. Card issuance and reissue
metadata beyond QR rotation are not implemented.

`POST /students/id-card-exports/` requires the `student_id_cards` feature and
the admin role. It accepts optional `layout` (`classic`, `crest`, `modern`,
`heritage`, or `ocean`) and `image_format` (`PNG` or `JPEG`), defaulting to the
school's configured card layout and format. The response is `202` with the
export ID, status and progress fields, plus `status_url` and `download_url`.
The task generates cards for enrolled students in the background; exports expire
after seven days.
Provide an `Idempotency-Key` to make request retries safe.

Poll `GET /students/id-card-exports/<id>/` for `Queued`, `Processing`,
`Completed`, or `Failed` state and processed/total counts. Exports are visible
only to the admin who requested them. Download returns a private ZIP only when
generation is complete (`409` otherwise); expired exports return `410`, and a
missing archive returns `503`. The response is non-cacheable.

List filters: `q`, `house_id`, `dormitory_id`, `class_group_id`,
`programme_id`, `status`, `residency`, `gender`,
`has_active_exeat=true|false`. Ordering: `full_name`, `admission_no`,
`created_at`, `updated_at`, `house__name`.

Room allocation accepts both `dormitory_id` and `room_id`. The server validates
that the room belongs to that dormitory and that house, gender, dormitory
capacity, and room capacity constraints hold. Successful moves are recorded in
the audit trail.

**QR and barcode handling.** The QR on a student ID card encodes an opaque
student `public_token` UUID, normally inside a public verification URL. The app
must treat the payload as an identifier only and resolve it against the pinned
tenant origin:

```http
GET /api/v1/students/lookup/?q=<scanned-value>
```

The server extracts the first UUID, checks expiry, records a `STUDENT_SCAN`
audit event and returns the student summary. Admission/index numbers typed by
older staff follow the same endpoint. Never trust a name or URL embedded in a
QR code.

#### Transfers, withdrawals and re-admissions

For the Headmaster, administrators, both Assistant Heads and Senior
Housemasters, within their campus. The rules are the website's (`D22`, `D36`).

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/students/former/?q=` | Find students who left |
| `GET` | `/students/<id>/status-requests/` | What can be asked for this student, its blockers and warnings, and past requests |
| `POST` | `/students/<id>/status-requests/` | Ask for a transfer, withdrawal or re-admission |
| `GET` | `/students/status-requests/` | Waiting requests. `status=all` or one status, and `q`, narrow the list |
| `GET` | `/students/status-requests/<request_id>/` | Detail, with `can_finalise`, `can_cancel` and, for a re-admission, `placement_options` |
| `POST` | `/students/status-requests/<request_id>/decision/` | `action`: `finalise`, `reject` or `cancel` |

Ask with `kind` (`transfer_out`, `withdrawal` or `readmission`), `reason`,
`effective_on` (`YYYY-MM-DD`), optional `details`, and `destination_school` for a
transfer. Use the `kinds` and `reasons` returned by `GET`. A second request for the
same student returns `409 request_pending`.

Only the final approver can finalise or reject (`403 forbidden` otherwise). The
person who asked can cancel. `reject` needs a `note`. Finalising a re-admission
also takes `class_group_id`, `residency`, and for a boarder `dormitory_id`,
`room_id` and `bed_number`. Finalising before the date, or while `blockers` is not
empty, returns `400 validation_error`. A request that was already decided returns
`409 invalid_state`.

### 4.4 Conduct and disputes

Conduct and dispute records use the existing server-side validation and
workflow services. All list endpoints are paginated and apply house scoping
before caller-supplied filters.

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/conduct/` | A/S/H/T | Paginated conduct register |
| `POST` | `/conduct/` | A/S/H/T | Record a student conduct incident |
| `GET` | `/conduct/<id>/` | A/S/H/T | Read one conduct record |
| `GET` | `/disputes/` | A/S/H | Paginated formal dispute register |
| `POST` | `/disputes/` | A/S/H | Open a formal dispute |
| `GET` | `/disputes/<id>/` | A/S/H | Read one dispute |
| `POST` | `/disputes/<id>/decision/` | A/S | Assign, review, or decide a dispute |

Conduct creation accepts a JSON object:

```json
{
  "student_id": "student-uuid",
  "offense": "Late to muster",
  "severity": "Minor",
  "action_taken": "Written warning",
  "description": "Optional incident details."
}
```

`severity` must be `Minor`, `Major`, or `Critical`. `student_id` must
identify a non-completed student inside the caller's house scope. The server
associates the record with the current academic term when one exists and the
authenticated staff member's HouseMaster record when available. Creation
returns `201`, records a `conduct` audit event, and accepts an
`Idempotency-Key`. The list supports `q`, `severity`, `house_id`,
`academic_term_id`, `corrected=true|false`, pagination, and ordering by
`created_at`, `offense`, `severity`, or `student__full_name`. The detail and
list payloads include the student summary, incident, logging attribution,
term, and correction metadata. Conduct corrections are not exposed through
these endpoints.

Opening a dispute accepts `student`, `category`, `details`, and optional
`exeat` and `roll_call_entry` UUIDs. `category` is `exeat`, `attendance`, or
`other`; the model requires an exeat link for `exeat` disputes and a roll-call
entry for `attendance` disputes. Related student/pass/entry selections are
validated against the caller's house scope and must refer to the same student.
Creation calls the shared dispute service, records its audit event, notifies
decision makers, and returns `201`.

The dispute list supports `status`, `category`, and `q` filters plus
pagination and ordering by `created_at`, `reference`, `status`, or `category`.
Valid statuses are `open`, `under_review`, `resolved`, `rejected`, and
`closed`.

The decision endpoint accepts the existing workflow fields:

```json
{
  "status": "resolved",
  "outcome": "upheld",
  "decision_notes": "The source record was verified.",
  "assigned_to": "optional-staff-user-id"
}
```

`status` may be `under_review`, `resolved`, `rejected`, or `closed`.
Final decisions require an `outcome` (`upheld`, `partially_upheld`,
`not_upheld`, or `corrected`) and non-empty `decision_notes`. Only an
administrator or senior housemaster may decide; the person who raised the
dispute cannot decide their own case. Transitions use the shared service,
which locks the dispute and writes audit/notification records. Repeated or
invalid transitions return `409 dispute_state_error`; self-review returns
`403 approval_forbidden`. Creation and decisions accept an `Idempotency-Key`.

### 4.5 Gate operations

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/gate/overview/` | A/G | Gate-terminal presence, movement, and awaiting-departure summary |
| `POST` | `/gate/verify/` | A/G | Resolve a card/QR/exeat/admission/index code |
| `POST` | `/gate/depart/` | A/G | Record departure against an exeat. May say who collected the student (D46) |
| `POST` | `/gate/return/` | A/G | Record return against an exeat |
| `POST` | `/gate/visitors/bulk-checkout/` | A/G | Sign out every visitor still on site; `{"only_overstay": true}` limits it to visits over four hours. Accepts an `Idempotency-Key`; staff assigned to a campus sign out only their own campus's visitors |
| `GET` | `/gate/duty-assignments/` | A/S | List shifts; supports `active=true|false` |
| `POST` | `/gate/duty-assignments/` | A/S | Create an approved gate shift |
| `POST` | `/gate/duty-assignments/<id>/cancel/` | A/S | Cancel a shift |

`POST /gate/visitors/` refuses a visitor who is blocked for the student they
name (`D27`) with `400 validation_error`. Nothing is recorded. If the school
office approves the visit, check the person in on the web gate page.

Gate-duty operations require the `exeat_gate` feature. Assignment creation
accepts `user`, `gate_name`, `starts_at`, `ends_at`, and optional
`is_temporary`/`reason`. The user must be an active staff Gate Officer or
administrator; the authenticated administrator/senior housemaster is the
approver. The shared model rejects invalid time ranges and overlapping shifts.
Creation and cancellation are audited; cancellation and creation accept
`Idempotency-Key`. Cancelled assignments cannot be cancelled again under a new
key.

**Verify** accepts exactly one `code`:

```json
{"code": "SHS-EXEAT-2026-00042"}
```

It tries, in order: student QR UUID, exeat number, admission number, index
number. A partial pass number can return `match: "ambiguous"` with
`candidates` (HTTP `200`). Admission and index numbers are exact-match lookups
and are unique fields in the student model. A successful response includes
`match`, `student`, `exeat`, `movement_state`, `can_depart`, `can_return` and
`warnings`.

`STUDENT_SCAN` is written only after a successful student QR or admission/index
resolution. Exeat-number matches, ambiguous lists, no-match results, and
expired QR scans do not currently write an audit event. Audit coverage is
scoped to successful student scans.

**Depart / return** accept `{"exeat_id": "<uuid>"}`. Departure requires an
approved pass whose scheduled departure has arrived and whose expected return
has not passed. From the expected return time an unused pass is expired, even
with an emergency override: verify returns `can_depart: false` with the warning
"Pass expired. Ask the housemaster to reschedule it.", and departure returns
`409 gate_state_error`. Return requires a recorded departure (missed departures
must go through reconciliation) and is allowed however late. Both are
idempotent and return the updated exeat plus movement timestamps. A second
attempt without an `Idempotency-Key` returns `409 movement_recorded`.

The student QR payload is an opaque UUID `public_token`, not a signed or
short-lived pass token. It can be rotated, and its expiry is optional:
`STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS` defaults to `0` (never expires). The pass
itself is the approved `Exeat` record; depart/return use `exeat_id`.

When `OperationalSettings.gate_duty_enforcement_enabled` is on, departure and
return require an active `GateDutyAssignment` through `can_log_gate_check()`;
an administrator remains a bypass. A Gate Officer without an active assignment
receives `403 gate_duty_required`. Verification is a read/scan operation and
requires the `A/G` role and `exeat_gate` feature, but not an active duty
assignment. Clients can check the shift before showing scan controls when
school policy expects scanning to be shift-bound.

The overview returns the currently-out, overdue, in-campus, and awaiting-
departure counts, current academic-year departure/return totals, and separately
paginated active-out, recent-movement, and awaiting-departure lists. A Gate
Officer's academic-year activity totals and recent-movement list include only
movements recorded by that account (or its recorded display-name snapshot),
matching the web terminal.
The response's `current_duty` is the authenticated Gate Officer's active shift
assignment (or `null` when the officer has no current shift); it does not grant
access to the school-wide duty roster.

### 4.6 Exeats

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/exeats/` | A/S/H/T/M | Scoped list with filters |
| `POST` | `/exeats/` | A/S/H/T | Create a pending request |
| `POST` | `/exeats/bulk-approve/` | A/S/H/M | Approve eligible routine pending requests |
| `GET` | `/exeats/reviews/` | A/Domestic Head | List pending or completed post-hoc reviews |
| `POST` | `/exeats/reviews/<review_id>/decision/` | A/Domestic Head | Decide a specific post-hoc review |
| `GET` | `/exeats/<id>/` | A/S/H/T/M | Detail |
| `POST` | `/exeats/<id>/confirm/` | Teacher/Form Master/Medical/A/D/S | Record a required exeat confirmation |
| `POST` | `/exeats/<id>/approve/` | A/S/H/M | Approve a normal pass |
| `POST` | `/exeats/<id>/reject/` | A/S/H/M | Reject with a required reason |
| `POST` | `/exeats/<id>/override/` | A/S/M | Emergency approval + 24h review |
| `POST` | `/exeats/<id>/cancel/` | A/S/H/M | Cancel an approved/pending pass |
| `POST` | `/exeats/<id>/withdraw/` | A/S/H/T/M/Form Master | Take back your own pending request |
| `POST` | `/exeats/<id>/reschedule/` | A/S/H/M | Change departure/return times |
| `POST` | `/exeats/<id>/reconcile/` | A/S/H/M | Reconcile a missed gate scan |
| `POST` | `/exeats/<id>/review/` | A/Domestic Head | Decide an exeat review case |
| `GET` | `/public/guardian-decisions/<token>/` | Public token | Preview the pending consent request |
| `POST` | `/public/guardian-decisions/<token>/` | Public token | Record one guardian consent/decline answer |

**Create**

```json
{
  "student_id": "…",
  "exeat_type": "Town",
  "expected_departure": "2026-10-24T14:30:00+00:00",
  "expected_return": "2026-10-24T20:00:00+00:00",
  "destination": "Accra Mall",
  "reason": "Family visit",
  "academic_term_id": "…"
}
```

`academic_term_id` is optional and defaults to the current term when omitted.
The server validates term rules, one active pass per student, and house scope.
A student outside the caller's house returns `404`.
The request SMS includes a guardian consent link only when the school has a
verified public domain; links are HTTPS and never use a development `.localhost`
host. An unverified/publicly unreachable development host cannot issue a usable
guardian link.

List filters: `status`, `exeat_type`, `student_id`, `house_id`,
`academic_term_id`, `q`, `active=true|false`, `from`, `to`,
`bucket=pending_approvals|pending_confirmations|active|overdue`, plus
pagination and ordering. Teachers can use `bucket=pending_confirmations` to
find requests with a pending Teacher confirmation. Their ordinary list/detail
scope includes requests requiring Teacher confirmation so history stays
accessible after a decision.
Approvers can use the API to see only what they may act on via
`get_approvable_pending_for_user`; the dashboard exposes that queue directly.

Bulk approval accepts `{"exeat_ids":["<uuid>", ...]}` for up to 100 requests
and an optional `Idempotency-Key`. Each result reports whether the request was
approved, not approvable, an emergency requiring individual review, blocked by
guardian rejection, missing guardian consent, missing a required sign-off
(`missing_confirmations`), outside the allowed time window, or invalid. Emergency
passes are never bulk-approved; each eligible request still uses the shared
approval policy and side effects. The review queue accepts
`status=pending|reviewed|all` (default `pending`) and standard pagination.
Review decisions accept `outcome` and optional `notes`; the authenticated
reviewer is recorded, and self-review is rejected. Reviewers are the
`HEADMASTER` (or `ADMIN` while the school has no active Headmaster) and the
Assistant Head (Domestic). `ADMIN` may also review what the Headmaster
authorized. A Senior Housemaster gets `403`.

`approve` returns `403 own_request` when the caller made the request and does
not have the final say. Bulk approval reports it as `not_approvable`, and
`bucket=pending_approvals` leaves it out. `Emergency` requests still appear,
because `override` does not refuse the person who made the request.

`POST /exeats/<id>/confirm/` accepts `confirmation_type`,
`status=confirmed|declined`, and optional `notes`. It reuses the shared
confirmation policy, records the authenticated staff member, returns the
updated exeat and policy state, accepts an `Idempotency-Key`, and returns
`409 confirmation_conflict` when the caller may not give that sign-off or the
request is no longer pending. Medical staff give `medical`; a Teacher or Form
Master of the student's class gives `teacher`; administrators, Domestic Heads
and Senior Housemasters may give either. `approve` returns
`409 approval_conflict` for a request from a closed term, which can still be
rejected, and `409 missing_confirmations` until every sign-off the category requires is
confirmed. A medical lead's own approval of a medical pass records the
`medical` sign-off, unless it was declined. `override` does not need one. Exeat details include
`guardian_consent` (`required`, `decision`, `decided_at`) and the full
chronological `confirmations` history, including confirmer, status, timestamps,
and notes. Exeat list summaries include `guardian_consent` for consent badges.

`override` cancels the student's unused approved pass, if there is one, and
names it in the new pass's `approval_remarks`. If the student is recorded as out
on another pass, it returns `409 override_rejected`. Ordinary approval never
replaces a pass.

Approval of an `Emergency` pass is refused with `409 override_required`; use
`/override/` with a reason so the 24-hour review is created. General Emergency
overrides are available to the final approver, the Assistant Head (Domestic) and
Senior Housemasters only; Medical overrides are also available to Medical staff
for medical passes. Housemasters may initiate emergency requests but cannot authorize a
general emergency override. `reject` requires
`approval_remarks` (or `reason`). `reschedule` requires both timestamps and
records a schedule change. No role may create or reschedule a pass into the
past: departure may be at most 5 minutes ago and return must be in the future.
Create returns `400 validation_error` and `reschedule` returns
`409 invalid_state`. A request whose return time has passed cannot be approved:
`approve` returns `409 approval_conflict`, and `override` and bulk approval
refuse it too. `reconcile` requires `outcome` (`student_out` or
`returned`), a reason, and the actual return time when applicable; see the
endpoint's validation errors for the exact shape. `review` accepts `outcome`
and `notes` and is limited to administrators and senior housemasters.

`withdraw` is only for the person who made the request, and only while it is
pending; otherwise it returns `409 invalid_state`. Exeat detail returns
`can_withdraw` for the signed-in person.

Guardian consent uses the single-use token sent in the request SMS and does not
require staff authentication. `GET` previews only the student name and leave
details; it does not consume the link. `POST` accepts exactly
`{"decision":"approved"}` or `{"decision":"rejected"}`. A successful answer
records guardian consent but leaves the exeat pending for the school's normal
approval workflow. Guardian consent is optional for ordinary approval: no
answer does not block the Housemaster decision, while a recorded rejection does.
The endpoint enforces the `exeat_gate` feature and the
configured per-IP decision rate limit, rejects expired/answered/closed links,
and returns `410` for a known but unavailable link or `404` for an unknown
token. Responses are non-cacheable and marked `noindex, nofollow`; they never
return the link token, guardian phone, or student admission/index number.

### 4.6.1 Academics

All of these need the `academic_features` feature. Classes on another campus
return `404` to campus-limited staff, except classes they teach or manage.
"Leadership" below means administrators and academic heads.

| Method | Path | Who | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/academics/timetable/` | Teaching staff, HODs, leadership | Current year's timetable, Monday to Friday |
| `GET` | `/academics/classes/<class_id>/attendance/` | The class's form master, leadership | Read the daily class register |
| `POST` | `/academics/classes/<class_id>/attendance/` | The class's form master | Save the daily class register |
| `GET` | `/academics/classes/<class_id>/subjects/<subject_id>/attendance/` | The assigned teacher, the class's form master, the subject's HOD, leadership | Read the lesson register |
| `POST` | `/academics/classes/<class_id>/subjects/<subject_id>/attendance/` | The assigned teacher | Save the lesson register |
| `GET`, `POST` | `/academics/classes/<class_id>/subjects/<subject_id>/assessments/` | The assigned teacher, the class's form master (read only), leadership | Read results, enter marks, or approve them |
| `POST` | `/academics/conduct/referrals/` | Teachers and form masters | Report a classroom incident (also needs `student_welfare`) |

The timetable returns the caller's own lessons, or every class for leadership;
`class_group_id` selects one class. A draft timetable is returned too, as on
the web.

Both register reads accept `date` (`YYYY-MM-DD`, default today) and return
`is_marked` and `rows` with `student_id`, `full_name`, `status`, `remarks`, and
`locked`. `locked` means the status comes from an exeat, sick-bay visit, or
official activity. The class register also returns `summary` counts. Leadership,
HODs, and form masters see the assigned teacher's lesson register.

Register saves accept an `Idempotency-Key` and this body:

```json
{
  "date": "2026-10-05",
  "entries": {"<student_id>": "Present"},
  "remarks": {"<student_id>": "Arrived at 8:15"},
  "notes": "Class register only",
  "topic": "Lesson register only"
}
```

- `entries` must list every enrolled student who is not `locked`. A missing or
  unknown student returns `400 validation_error` and nothing is saved.
- Class statuses are `Present`, `Absent`, `Late`, `Excused`, `OnExeat`, and
  `Infirmary`. Lesson statuses are `Present`, `Absent`, `Late`, and `Excused`.
- Saving again replaces that day's statuses and student remarks. `notes` and
  `topic` are kept when omitted. Text is limited to 200 characters.
- Future dates are refused, and an active academic year and term are required.
- Lesson saves do not accept a period. They update the register returned by the
  matching `GET`, or create one without a period.

Gradebook requests to `/assessments/`:

- `GET` returns `approval_state` (`open`, `submitted`, `returned` or `approved`),
  `return_reason`, and `is_locked`, which is true only for approved results.
  Each result has `exam_status`: `scored`, `absent` or `excused`. An excused
  result has a total of 0 and no grade or position.
- `POST {"component": "exam", "marks": {"<student_id>": 60}}` saves marks. Use
  `"Absent"` or `"Excused"` in place of a score, or `null` to clear it. For
  classwork, send `"component": "classwork"` and the exercise's `classwork_id`.
- `POST {"is_locked": true}` approves submitted marks. It returns
  `400 validation_error` if they have not been submitted.
- `POST {"is_locked": false, "reason": "..."}` returns or reopens them. `reason`
  is required.
- Marks are submitted on the web. Submitted and approved marks cannot be
  changed. Nobody can approve marks they submitted or a subject they teach to
  that class.

### Public student-pass status and concern reports

`GET /public/students/<token>/pass/` returns only the pass-status booleans
`movement_authorized`, `approved_exeat_active`, `departure_recorded`, and
`pass_expired`. Movement is authorized only when an approved pass is active,
departure is recorded by the gate or an audited reconciliation, and the return
time has not passed. From the return time until a return is recorded,
`pass_expired` is true, `movement_authorized` is false, and
`approved_exeat_active` stays true because the pass is still open. It does not disclose the
student's name, admission/index number, guardian, destination, or exeat number.
Unknown or expired tokens return `404`; the endpoint requires the
`student_id_cards` feature.

`POST /public/students/<token>/pass/` accepts exactly
`{"details":"..."}` and creates a movement-concern report for school review.
The existing `MovementConcernReportForm` validates the details; the active
approved pass, if any, is linked server-side rather than accepted from the
caller. Submissions use the configured per-IP `public-report` rate limit.
Unknown fields are rejected, and unknown/expired tokens return `404`. Both
methods are non-cacheable and marked `noindex, nofollow`; the POST response
contains only the submission status.

### 4.7 Late-return follow-up

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/late-returns/` | A/S/H | List house-scoped incidents (`status=open` by default) |
| `GET` | `/late-returns/<id>/` | A/S/H | Read one house-scoped incident |
| `POST` | `/late-returns/<id>/resolve/` | A/S/H | Record an investigation outcome |

These endpoints require `exeat_gate`; housemasters can access only their own
house, while administrators and senior housemasters can access all incidents.
The list accepts `status=open|all|open-status|investigating|resolved|closed`,
pagination, and ordering by `detected_at`, `expected_return`, or `status`.
Resolution requires `status` (`investigating`, `resolved`, or `closed`) and a
non-empty `resolution`. It calls the shared locked resolution service, records
the authenticated staff member as resolver, and writes the standard audit
event. A stale/invalid state returns `409 late_return_state_error`; validation
errors return `400`. Resolution accepts an `Idempotency-Key`.

### 4.8 Dormitory capacity exceptions

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/operations/capacity-exceptions/` | A/Domestic Head | List authorized temporary capacity |
| `POST` | `/operations/capacity-exceptions/` | A/Domestic Head | Approve a temporary capacity exception |

The list accepts `status=active|upcoming|expired|all` (default `active`),
pagination, and ordering by `starts_at`, `ends_at`, or `additional_capacity`.
Creation accepts `dormitory`, `starts_at`, `ends_at`, `additional_capacity`
(1–100), and a required `reason`. More than seven days in total for one dormitory,
counting exceptions less than seven days apart, returns `400` on `ends_at` unless
the caller has the final say. The caller is recorded as approver. Existing model validation enforces
non-overlapping exceptions per dormitory, positive capacity, and a maximum
seven-day duration. Successful creation writes an audit event and accepts an
`Idempotency-Key`. The web workflow has no cancellation operation; the API
does not add one.

### 4.9 Roll call

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/roll-call/sessions/` | A/S/H/T | List sessions, dormitory-scoped |
| `POST` | `/roll-call/sessions/` | A/S/H/T | Start (or reuse) a session |
| `GET` | `/roll-call/sessions/<id>/` | A/S/H/T | Session plus every roster entry |
| `POST` | `/roll-call/sessions/<id>/entries/<entry_id>/` | A/S/H/T | Set one entry's status |
| `POST` | `/roll-call/sessions/<id>/mark-all-present/` | A/S/H/T | Mark eligible `Unmarked` entries `Present` |
| `POST` | `/roll-call/sessions/<id>/complete/` | A/S/H/T | Finalize the muster |
| `POST` | `/roll-call/sessions/<id>/void/` | A/S/H/T | Void a session without deleting its attendance records |
| `POST` | `/roll-call/absence-follow-ups/<id>/resolve/` | A/S/H/T | Review an absence and optionally create a conduct incident |

Start:

```json
{
  "dormitory_id": "…",
  "session_type": "Evening",
  "inspection_date": "2026-10-23",
  "notes": ""
}
```

`dormitory_id` is required and must be assigned to the caller. `house_id` is
optional and, when provided, must match the selected dormitory's house. Each
session includes only active boarders assigned to that dormitory; the
dormitory's gender remains a property of that block, not a roll-call access
selector. Starting the same dormitory/type/date while an in-progress session
exists returns that session with `200` and
`meta.reused_existing: true` instead of creating a duplicate.

Entry update:

```json
{"status": "Present", "remarks": "Seen at muster."}
```

Valid statuses: `Unmarked`, `Present`, `Absent`, `On Exeat`, `Infirmary`,
`Activity`. The API wraps `core.services.roll_call.update_entry_status`, so gate
conflicts and absence follow-ups keep their existing semantics. `On Exeat` is
accepted only while the student is out, or holds an approved, unused exeat that
covers the present time. Otherwise it returns `409 roll_call_state_error`, as
does a completed or expired session.

`mark-all-present` marks eligible `Unmarked` entries `Present`. Absences, excused
statuses and unresolved gate discrepancies remain unchanged, and the
response's `updated` count reports how many entries changed. `complete` refuses
while any entry is `Unmarked` or has an unreviewed gate conflict (`409`).
House tutors can run a muster only for their assigned dormitories and cannot
approve exeats or use gate controls. Staff assigned to multiple dormitories may
choose among them, but each session covers exactly one dormitory.

Entries include the latest `absence_follow_up` summary (or `null`) so clients
can identify pending reviews. Resolve with `resolution` (`Confirmed`, `Excused`,
or `Corrected`), a required `resolution_note` (up to 1000 characters), and
`resulting_status` when excusing/correcting. The existing roll-call service
enforces eligible attendance statuses and locked/voided session rules. Once a
session is completed or expired, only `Confirmed` is accepted (unless an approved
correction set the entry to `Absent`); changing the mark takes a post-closure
correction. A confirmed absence creates a linked conduct record; the other
outcomes update attendance without creating a conduct incident. Resolutions are
house-scoped and accept `Idempotency-Key`.

Voiding is limited to the session creator (or its recorded conductor when no
creator is stored), unless the caller is an administrator. It retains all
attendance entries, records a `ROLL_CALL_SESSION_VOIDED` audit event, and
removes the session from active lists. The operation accepts `Idempotency-Key`.

**Post-closure corrections.** The API exposes the existing correction workflow
(`RollCallCorrection`, `core/services/roll_call_corrections.py`):

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/roll-call/corrections/` | A/S/H | List corrections; house-scoped for H; filters `status`, `session_id`, `student_id` |
| `GET` | `/roll-call/corrections/<id>/` | A/S/H | Detail, including evidence, remarks, entry, and session |
| `POST` | `/roll-call/sessions/<session_id>/entries/<entry_id>/corrections/` | A/S/H/T | Request a correction for a completed/expired entry |
| `POST` | `/roll-call/corrections/<id>/decision/` | A/S | Approve or reject a pending correction |

Request body:

```json
{
  "requested_status": "Present",
  "requested_remarks": "Seen at the dormitory.",
  "reason": "The student was present during the muster.",
  "evidence": "Dormitory register signed by the tutor."
}
```

Only completed or expired sessions accept corrections; an open session returns
`409 roll_call_state_error`. Direct entry updates on a completed or expired
session remain blocked with the same code. Present/Absent and conduct-linked
changes require evidence (`400 validation_error` with an `evidence` field
error). A second pending request for the same entry returns
`409 correction_pending`. The requester comes from the bearer token.

Decision body:

```json
{"decision": "approve", "review_note": "Evidence checked."}
```

`decision` must be `approve` or `reject`. The reviewer comes from the token and
cannot be the requester; self-review returns `403 approval_forbidden`. A stale
entry returns `409 correction_stale`; a correction that is already decided
returns `409 correction_decided`. Both request and decision accept an
`Idempotency-Key`. Cancellation is not in v1: the model's `cancelled` status
remains unused.

### 4.10 Push devices

| Method | Path | Roles | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/devices/` | Any | List active push registrations |
| `POST` | `/devices/` | Any | Register/update an FCM/APNs token |
| `PATCH` | `/devices/<id>/` | Any | Update `app_version` / `is_active` |
| `DELETE` | `/devices/<id>/` | Any | Deactivate a push registration |

Register:

```json
{
  "token": "fcm-or-apns-token",
  "platform": "android",
  "device_id": "android-installation-id",
  "app_version": "1.4.0"
}
```

Registering a new token for the same `device_id` deactivates the old token.
Logout deactivates the push device associated with the current API token;
logout-all deactivates all of the user's push devices.

Registration and logout cleanup are implemented. This checkout contains no
FCM/APNs sender, provider credentials, push outbox, retry task, or delivery
audit. A registered token does not cause a push to be delivered. Until the
send side is implemented, clients must poll `/notifications/` and `/dashboard/`;
push is a planned backend workstream, not a delivery guarantee.

### 4.11 Public onboarding endpoints

`GET /public/school/` (no token) returns the school identity, canonical origin,
API base URL, feature flags and API version for the host that served the
request. Use it to confirm a candidate school URL before login.

`GET /public/schools/?q=&page=1&page_size=25` (no token) returns a page of
active schools with verified primary domains. Follow the envelope's
`pagination.has_next` and increment `page` until false to load the full
directory; `q` searches school names and verified domains. `page_size` is
bounded by `API_MAX_PAGE_SIZE`, and `API_SCHOOL_DIRECTORY_PAGE_SIZE` controls
the default page size (legacy `API_SCHOOL_DIRECTORY_LIMIT` remains a
configuration fallback):

```json
{
  "data": [
    {
      "name": "Example Senior High School",
      "short_name": "",
      "domain": "school.example.org",
      "api_base_url": "https://school.example.org/api/v1"
    }
  ],
  "pagination": {
    "page": 1,
    "page_size": 25,
    "total": 42,
    "pages": 2,
    "has_next": true,
    "has_previous": false
  }
}
```

The directory is served from the marketing host and deliberately exposes no
per-tenant data. `domain` and `api_base_url` are machine-readable routing
fields; the Android onboarding UI should show only the school identity and
must keep the selected API base address internal. In single-school mode the
directory returns the current school as its sole entry.

---

## 5. Background tracking and push

The app should treat the API as the source of truth. When push is available, use
it only as a prompt to refresh, never as the only copy of an alert.

- Poll `/dashboard/` when the app returns to the foreground and after a push.
- Poll `/notifications/?unread=true` for the review queue and roll-call expiry
  alerts.
- Use `/devices/` to register the FCM/APNs token after login and after a token
  refresh. Tokens can rotate at any time; re-register on app start.
- Gate movements are online-only in v1. Do not queue a departure/return
  offline: retry with the same `Idempotency-Key` once connectivity returns.
- Exeat and roll-call state transitions are idempotent where documented, so a
  timed-out request can be retried safely with the same key.
- The server does not yet send push notifications. Polling `/notifications/`
  and `/dashboard/` is the only guaranteed delivery path in v1.
- When push delivery is implemented, payloads should carry an opaque
  notification id (`staff:<uuid>` or `roll_call:<uuid>`) and a type; the app
  resolves details through the API on the pinned origin.

---

## 6. Operational notes

- API access is controlled by `API_ENABLED`. Disabling it returns
  `503 api_disabled` on every API endpoint while leaving the web application
  untouched.
- Rate limits use the shared cache. Login attempts are limited per client IP +
  username (`API_LOGIN_RATE_LIMIT` / `API_LOGIN_RATE_WINDOW`), and invite
  validation/redemption per client IP (`API_INVITE_RATE_LIMIT`, default 60, over
  the same window); public onboarding uses `API_PUBLIC_RATE_LIMIT` /
  `API_PUBLIC_RATE_WINDOW`.
- Uploads are capped by `API_MAX_UPLOAD_BYTES` (default 10 MiB).
- All timestamps are ISO 8601. The client should render in
  `meta.school_timezone`, which reports the server's configured `TIME_ZONE`.
- The API returns JSON for unknown `/api/v1/` routes and for tenant-resolution
  failures on `/api/` paths, so clients never have to parse HTML error pages.
- Student photos are private. Use the authenticated photo endpoint; do not
  cache or share the URL outside the app's secure storage.
- Successful student scans, invite actions, token revocations, correction
  requests and decisions, exports, and gate-duty assignment changes are recorded
  in `AuditEvent`. Gate movement timestamps are stored on `ExeatMovement` and
  `ExeatReconciliation`, not as separate `AuditEvent` rows. Exeat-number,
  ambiguous, no-match, and expired-QR scan outcomes are not currently audited.

---

## 7. Quick smoke test

```bash
# 1. Confirm the host and pin the origin
curl -s https://school.example.org/api/v1/public/school/

# 2. Sign in
curl -s -X POST https://school.example.org/api/v1/auth/login/ \
  -H 'Content-Type: application/json' \
  -H 'X-App-Version: 1.4.0' \
  -d '{"username":"ama.mensah","password":"…","role":"HOUSEMASTER",
       "device":{"device_id":"curl-test","platform":"android","app_version":"1.4.0"}}'

# 3. Use the returned token
curl -s https://school.example.org/api/v1/dashboard/ \
  -H "Authorization: Bearer $TOKEN"

# 4. Scan a student ID QR / type an admission number
curl -s "https://school.example.org/api/v1/students/lookup/?q=$SCANNED_VALUE" \
  -H "Authorization: Bearer $TOKEN"
```
