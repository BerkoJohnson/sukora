# Project Requirements and Feature Specification

## 1. Product Summary

The SHS Boarding & Dorm Management System is a Django application for Ghanaian Senior High Schools and Senior High Technical Schools. It manages the daily operations of boarding life, including student records, houses, dormitories, rooms, exeat movements, evening roll calls, discipline, gate operations, reports, and communications.

The same codebase can operate in:

- **Single-school mode:** all application tables live in the PostgreSQL `public` schema.
- **Multi-school platform mode:** shared platform tables remain in `public`, while each school has an isolated PostgreSQL schema selected through verified domain routing.

The system uses PostgreSQL only. Core technology includes Django, `django-pgschemas`, Gunicorn, Redis/Celery for optional background work, Django templates, Tailwind CSS, HTMX, and optional S3-compatible media storage.

## 2. Current and Planned Functional Modules

| Module | Status | Requirements and implementation notes |
|---|---|---|
| Houses and dormitories | Built | Configure houses, male/female dormitory blocks, rooms, beds, capacities, occupancy, and capacity exceptions. |
| Student registry | Built | Store admission number, index number, programme, class group, house, dormitory, room, guardian details, and portrait. Display required-field completion percentages and support Excel/CSV import. |
| Exeat/leave workflow | Built | Staff submit requests; housemasters approve or reject; the gate records departure and return; reconciliation, rescheduling, cancellation, bulk decisions, public guardian decision links, late-return handling, and audit history are supported. |
| Evening roll call | Built | Housemasters and tutors start dormitory-scoped attendance sessions, mark present/absent/on-exeat, complete or void sessions, follow up absences, and request post-closure corrections. |
| Gate operations | Built | Gate officers verify exeats and QR codes, search for student campus status, and log departures and returns. Strict role boundaries prevent gate staff from approving or managing exeats. |
| Discipline | Built | Record disciplinary incidents against students and expose conduct information in role-appropriate web/API workflows. |
| Medical/sick bay | Built, partially policy-gated | Records infirmary visits and supports role-scoped clinical workflows. A scoped medical role is planned rather than using the existing Admin role as a workaround. |
| Reports and exports | Built | Boarding KPIs, demographics, attendance, SMS usage, configuration audit, detailed reports, and print views. CSV, XLSX, and PDF exports are implemented where documented. Report exports retain audit and export logs. |
| Student ID cards | Built | Generate printable CR80 cards with portraits and QR codes. The QR endpoint is privacy-safe and does not expose private student details. |
| Academic programmes and timetable | Built | Programmes, classes, subjects, teacher allocation, schedules, timetable studios, departmental oversight, curriculum, lesson attendance, and timetable constraints are implemented in the current codebase. |
| Teaching and class operations | Built | Staff dashboards, form-master workflows, teacher assignment checks, attendance, subject allocation, and academic reporting are included. |
| Communications | Partially implemented | SMS and WhatsApp delivery services, opt-out records, queued delivery, quotas, templates, and emergency workflows exist. SMS is currently disabled in deployment until worker/scheduler infrastructure and provider activation are confirmed. |
| REST/mobile API | Built | A Django-native `/api/v1/` JSON API provides tenant-bound authentication, dashboards, students, exeats, housing, roll call, gate operations, reports, configuration, notifications, and public onboarding endpoints. |
| Multi-school tenancy | Built | Verified domain routing and schema isolation are implemented, with platform provisioning, onboarding, subscriptions, feature flags, quotas, domains, backups, and support controls. |
| Billing and subscriptions | Built | Termly/monthly billing records, subscription plans, feature entitlements, quotas, package capacities, invoices, and platform billing screens are implemented. |
| Public website and enquiries | Built | A separate marketing/public website supports product information, pricing, and demonstration requests without mixing public traffic with school data. |
| Platform operations console | Built | Platform-owner management covers tenants, onboarding, domains, subscriptions, billing, rate cards, support, backups, and lifecycle controls. |

The implementation also includes the 2026-12 role/workspace separation recorded in `PROJECT_CONTEXT.md`: Domestic Head has a housing/domestic workspace, Senior Housemaster has boarding-governance operations, and Executive Admin retains whole-school oversight. Housemaster remains house-scoped.

## 3. Feature Status by User Role

| Role | Primary responsibilities |
|---|---|
| Admin | Whole-school configuration, student management, boarder operations, reporting, and school configuration. |
| Domestic Head | Housing and domestic governance, occupancy, capacity exceptions, emergency and guardian communication oversight. |
| Senior Housemaster | School-wide boarding oversight, roll-call corrections, approvals, late returns, disputes, and escalations. |
| Housemaster | Assigned-house exeats, dormitory operations, roll call, absences, and house reports. |
| House Tutor | Dormitory and roll-call operations within assigned scope, plus view/create capabilities allowed by policy. |
| Gate Officer | Student lookup and gate departures/returns only; no authorization or approval authority. |
| Teacher and Form Master | Academic operations and allowed exeat workflows within role and tenant scope. |
| Bursar | Finance and SMS reporting; a dedicated finance/reporting role remains a planned target. |
| Platform operator | Tenant provisioning, plan and entitlement management, support, billing, and backups. |
| Academic Head | Read-only or governance-oriented academic oversight; timetable and teaching workspaces are gated by the `academic_features` entitlement. |
| HOD | Department ownership, subject teaching allocation, and scoped academic operations. |
| Form Master | Student/class groups and exeat requests; own-created exeat scope applies in the active teaching workspace. |
| Teacher | Assigned teaching/attendance workflows and own-created exeat requests; school-wide movement approval remains excluded. |
| Medical staff | Sick-bay clinical workflows only under the current role model; a scoped dedicated medical role remains a target rather than an Admin workaround. |

Named accounts are required for approvals and support. Shared production accounts are prohibited.

## 4. Exeat and Roll-Call Rules

Approved operational decisions include:

- Exeat requests follow request → review → approval/rejection → gate departure → gate return.
- Emergency authorization is limited to named Headmaster/Senior Housemaster roles; medical emergencies require a scoped policy until a dedicated medical role exists.
- Late-return escalation is configurable. The approved graduated pattern is guardian/housemaster notification at due time, Senior Housemaster and incident creation at +2 hours, Headmaster notification at +6 hours, and optional police involvement only by Headmaster decision after policy review. No automatic police contact is permitted.
- Post-closure attendance corrections require a reason and append-only history.
- ABSENT/PRESENT and conduct-linked corrections require evidence and a second approval.
- Dormitory capacity is enforced; temporary overcapacity requires a short, time-bound, approved exception.
- Exeat, gate, conduct, medical, attendance, SMS, audit, and backup records are retained until a formal retention schedule is approved.

## 5. Data, Security, and API Architecture

### Database

- PostgreSQL 14 or newer is required.
- SQLite is not supported.
- Multi-school isolation uses PostgreSQL schemas and verified domain routing.
- Direct PostgreSQL hosts must be used for schema-aware connections; a transaction-pooling endpoint can break `search_path` isolation.
- Daily encrypted backups, offsite storage, quarterly restore testing, and measured RTO/RPO are approved recovery goals.
- Approved provisional recovery objectives are RTO 24 hours and RPO 24 hours or better.

### Authentication and authorization

- Web workflows use Django role and server-side permission checks.
- The mobile API uses opaque bearer tokens, tenant-bound origins, short display prefixes, 30-day token lifetime by default, refresh-token rotation, and a maximum of eight active tokens per user.
- Session cookies are not accepted by the API.
- UI hiding is usability only; business permissions are enforced on server routes and record queries.
- The school owns its data. Eden Sys is the data processor. Remote support requires school approval, scoped time-limited access, logging, and revocation.
- The Admin, Domestic Head, and Senior Housemaster roles have different report and API scopes. Admin is the whole-school reporting role; Domestic Head receives designated housing/welfare reports; Senior Housemaster and Housemaster receive operational boarding registers within their school/house scopes.
- The staff-account lifecycle is synchronized across Web Configuration, Roll-Call staff assignment, and API staff operations for roles and assignments including Housemasters, departments, Form Masters, and class-group pointers.
- Academic endpoints and workspaces require the `academic_features` tenant entitlement. If disabled, academic links and dashboards are hidden or replaced with access-pending behavior where applicable; pure and dual-role staff receive role-safe landing behavior.

### API and offline behavior

- The API uses consistent JSON success/error envelopes and pagination.
- Mutating workflow requests should use idempotency keys where an endpoint supports retries.
- API timestamps are ISO 8601.
- Public endpoints are limited to school discovery, public guardian decisions, and public student-pass status/reporting.
- Critical POST screens expose offline warnings and lock submitted POST forms to prevent duplicate submission.
- The PWA shell precaches fingerprinted core static assets.
- The system does not currently claim a complete client-side offline synchronization database for all workflows. A verified implementation is more limited: offline warnings, PWA shell caching, low-bandwidth assets, and retry guidance.

## 6. Deployment Architecture

Supported deployment patterns documented in the repository are:

1. **Single-VPS deployment:** Ubuntu with PostgreSQL, Django/Gunicorn, Nginx, TLS, cron for scheduled tasks, filesystem or external media storage, and Redis optionally for cache/workers.
2. **Render + Neon deployment:** Render hosts Django web services and optional workers/Beat; Neon provides PostgreSQL; optional S3-compatible Neon object storage holds media.
3. **Single-school mode:** one public-schema PostgreSQL database and a standalone school hostname.
4. **Multi-school mode:** shared platform tables and schema-per-school tenancy on verified domains.

In the current VPS deployment path, Linux cron invokes `run_periodic_job` entries. Celery worker/Beat services are optional for that deployment and scheduled SMS tasks require explicit activation.

Commercial billing is now implemented through package and rate-card configuration, invoicing, subscriptions, feature entitlements, SMS pricing, tax configuration, and platform audit records. The public catalog is not rendered until `PRICING_PUBLIC_ENABLED=true`; Enterprise and pilot terms remain custom/agreement-based.

## 7. Low-Bandwidth and Power-Interruption Considerations

Built support includes:

- Progressive downscaling and optimization of newly uploaded student portraits.
- Small thumbnail variants for lists/search results with lazy loading and caching.
- A PWA shell that caches core fingerprinted static assets.
- HTMX request indicators and compact server-rendered workflows.
- Offline warnings on gate, approval, and SMS workflows.
- POST submission locking to prevent duplicate actions after connectivity loss or accidental repeat submission.
- Health/readiness endpoints that can detect database outage.

The repository does not yet document a production-proven offline transaction queue that synchronizes all mutations across reconnect. Spotty-power operations should therefore rely on a reliable hosted deployment, UPS for local network/database equipment where applicable, short/atomic forms, and scheduled backups.

## 8. SMS and Guardian Communications

- SMS currently remains disabled during the pilot.
- Transactional SMS should be limited to exeat approval, departure/return, and late-return escalation.
- Medical and disciplinary details must not appear in SMS.
- A single approved sender ID is required.
- The bursar sets and reviews monthly caps.
- Group SMS requires a Headmaster/Bursar approval shape and recipient/quota preview.
- A manual opt-out register suppresses a phone number across outbound paths.
- Emergency broadcasts require reason/audit records and a 24-hour review by a different senior account.
- Background workers and a tested delivery queue are prerequisites for enabling delivery.

## 9. REST API Coverage

Documented API families include:

- Public school discovery and public school identity
- Authentication, token refresh, logout, metadata, and FCM/device registration surfaces
- Dashboard and notification feeds
- Student records, lookup, import, progression, allocation, photos, and ID cards
- Housing, occupancy, rooms, and global role-scoped search
- Exeat requests, decisions, reconciliation, public guardian decisions, and public pass status
- Gate operations and gate-duty assignments
- Roll-call sessions, marks, bulk present marking, completion, voiding, corrections, and absence follow-up
- Conduct incidents
- Reports, scheduled report subscriptions, exports, and audit feeds
- School configuration and named staff account operations
- SMS opt-out management
- Capability and metadata discovery
- Public and tenant-bound onboarding
- Staff, schedule/reference, student allocation, dormitory/room, and configuration entity operations
- Domestic Head, Senior Housemaster, late-return, dispute, and school-wide reference scopes where role policy allows

Notable boundaries or remaining checks documented by the repository:

- Printable/HTMX rendering remains web-only.
- Several report export or report-filter features are incomplete or awaiting client acceptance.
- Correction cancellation, inbound STOP handling, asynchronous signed exports, and full external mobile-client acceptance are not certified in this checkout.
- API presence alone is not treated as proof of production mobile-client acceptance.
- FCM/APNs sender and push-provider delivery infrastructure is not fully implemented even though device-registration surfaces and notification feeds exist.
- Inbound STOP processing remains manual through the SMS opt-out register.
- Web and API workflows share business services for major exeat, roll-call, gate, housing, dispute, and guardian-decision operations.

## 10. Features Skipped or Deferred

The following items are not established as completed requirements:

- Complete Basic/JHS product scope; the verified primary target is Ghanaian SHS/SHTS boarding operations.
- Private versus assisted-school entitlement differences are not specified; the billing and tenancy system can support configured plans but school category is not a completed product requirement.
- Single-campus versus multi-campus school structures are not established as a complete operational model. The codebase supports one or multiple schools through tenancy; it does not document a separate campus hierarchy as fully completed feature scope.
- Full offline mutation synchronization for all workflows.
- End-to-end payment gateway integration. No payment is taken through the public website.
- Public publishing of the price page until `PRICING_PUBLIC_ENABLED` is set.
- Automatic inbound STOP/SMS opt-out processing.
- A dedicated Headmaster, Medical/Infirmary, and finance role model beyond the current pilot mappings.
- Automated record disposal and completed retention automation.
- Completed staging restore and measured recovery drills.
- Automatic police notification.
- Full external mobile application acceptance and push-provider delivery.
- Direct live Render/Neon acceptance and external mobile-client acceptance remain unverified in this checkout.
- Completed multi-campus hierarchy, not merely separate school tenants, remains outside the established implementation scope.

## 11. Evidence Sources

Primary repository sources used for this specification include:

- `README.md`
- `PROJECT_CONTEXT.md`
- `DECISIONS.md`
- `docs/API.md`
- `docs/API_CONTRACT_GAP_ANALYSIS.md`
- `docs/PRICING_AND_PILOT_CONVERSION.md`
- `render.yaml`
- `tenancy/services/subscriptions.py`
- `tenancy/migrations/0014_seed_commercial_catalog.py`
- `website/pricing.py`
