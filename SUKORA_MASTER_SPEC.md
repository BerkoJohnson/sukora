# SUKORA — Product Master Specification
**Version:** 1.0  
**Prepared:** 7 December 2026  
**Product owner:** Eden Sys / eCreativeSys  
**Document status:** Working product baseline — decisions explicitly classified below  
**Primary market:** Ghana, with later expansion across Africa and other markets

---

## How to use this document

This is the product's central source of truth for product planning, design, implementation, QA, deployment, and AI-assisted development. It consolidates the supplied `project-spec.md`, `target-context.md`, and `pricing-model.md` with the product decisions made in the planning conversation.

It is not a claim that every described capability is already implemented. Each requirement must be read with its status:

- **[EXISTING — documented]**: the supplied project specification describes the capability as built or present. Verify against the current repository and tests before changing code or making a public claim.
- **[PARTIAL]**: some implementation exists, but operational prerequisites, acceptance, or complete workflow coverage remain outstanding.
- **[TARGET]**: desired product capability; do not represent it as already implemented.
- **[RECOMMENDED]**: a product or technical recommendation for approval and prioritisation.
- **[OPEN]**: a decision or evidence item that must be resolved before implementation or public commitment.
- **[GUARDRAIL]**: a rule that must not be bypassed without an explicit, recorded decision.

If this document conflicts with the repository, do not blindly overwrite either source. Inspect the code, tests, migrations, configuration, and decision records; identify the conflict; explain the consequences; then propose a controlled resolution. Never fabricate a feature, integration, legal compliance status, test result, price, or external requirement.

## 1. Executive product definition

### 1.1 Product identity

**SUKORA** is the preferred working product name for the complete school-management and education-technology platform developed by Eden Sys / eCreativeSys. The name is inspired by the Akan word *sukuu* (school). Trademark, Ghana company-name, domain, and other jurisdictional availability have not yet been verified. Do not claim that the name is legally cleared.

The legacy project/repository may still use `eCreativeSys`, `Eden Sys`, or existing technical identifiers. Do not perform a mass rename of code, database tables, domains, packages, or customer-facing assets merely because the product working name is SUKORA. Naming changes require a separate migration and brand decision.

### 1.2 Vision

Build one coherent, dependable, Ghana-ready school management ecosystem that connects school leadership, administrators, teachers, non-teaching staff, students, parents/guardians, and—when formally authorised—education authorities.

SUKORA should help schools run their daily operations, manage learning and student welfare, communicate with families, understand school performance, and produce accurate operational and management information.

### 1.3 Product promise

SUKORA should aim to provide:

1. **One integrated school platform** rather than disconnected tools and spreadsheets.
2. **School-level configurability** for KG, Primary, JHS, SHS and SHTS contexts, without forcing every school to use every workflow.
3. **Strong student lifecycle and academic administration**, from admission through progression, transfer, completion, and alumni engagement.
4. **Trusted parent/guardian communication**, with correct relationships, consent/preferences, delivery records, and clear accountability.
5. **Actionable insights and reporting**, not just attractive dashboards.
6. **Specialist boarding operations** for schools that have boarding: houses, dormitories, beds, exeat, gate movement, evening roll call, welfare and escalation.
7. **Ghana-context-aware operations**, including configurable academic calendars, assessment structures, local payment methods, communications and reporting needs.
8. **Low-bandwidth usability and a deliberately designed offline roadmap**, without falsely advertising full offline functionality.
9. **Strong tenant isolation, privacy, security, auditability and recoverability**.
10. **Transparent student-count subscription pricing**, with software modules included in the subscription and third-party consumption/professional services charged separately under clear terms.

### 1.4 Target users and market

SUKORA is intended to serve:
- KG and early childhood schools;
- Primary schools;
- Junior High Schools;
- Senior High Schools;
- Senior High Technical Schools;
- schools combining more than one of these levels;
- day schools and boarding schools;
- private, public, faith-based, and other school ownership models, subject to commercial, procurement and operational fit.

**[TARGET]** The product should support all these school levels through a shared platform and configurable school profiles. The current repository's documented implementation is more mature around SHS/SHTS boarding operations. Basic/JHS/KG/Primary coverage is a product expansion requirement, not a claim of completed implementation.

The platform should not be designed as an SHS-only product. Nor should it assume that every primary or JHS school needs boarding, SHS programme structures, WASSCE workflows, or dormitory management.

### 1.5 Initial go-to-market

**[RECOMMENDED]** Validate the first repeatable sales segment with real Ghanaian schools rather than assuming the largest market is the best starting point. Candidate segments include private Basic/JHS schools and SHS/SHTS boarding schools. The current implementation gives SUKORA a credible boarding-operations foundation; simpler Basic/JHS deployments may offer a wider entry market but require additional product work.

Do not lock the commercial beachhead until interviews, demonstrations, pilot conversion evidence, willingness-to-pay tests, implementation effort and support costs have been assessed.

---

## 2. Product principles and non-negotiable guardrails

1. **One platform, configurable workflows.** Avoid separate, duplicated products for each school level unless a genuine architectural reason is demonstrated.
2. **Preserve working functionality.** Do not remove or rewrite existing eCreativeSys features merely to make the code look cleaner. First establish usage, dependencies, tests, data impact and migration requirements.
3. **No fictional implementation status.** A model, API endpoint, menu item, migration or prototype is not proof that a user-facing workflow works end to end.
4. **No fake compliance claims.** Do not claim GES, NaCCA, WAEC, Data Protection Commission or other official approval/certification without written evidence.
5. **No assumed official integrations.** Build export/import adapters only against verified current specifications and test files. Do not label a generic spreadsheet export as an official GES/WAEC integration.
6. **Privacy by design.** Student, guardian, medical, discipline, financial and safeguarding records require purpose limitation and role-based access.
7. **Server-side authorisation.** Hiding a button or menu is never an access-control boundary.
8. **Accountability for sensitive actions.** Approvals, corrections, exports, payment adjustments, data access, support access and configuration changes must be auditable.
9. **No silent data loss.** Destructive actions need safeguards, retention rules, backups and, where appropriate, soft deletion or archival.
10. **No unbounded offline claims.** PWA shell caching and offline warnings are not full offline operation.
11. **No uncontrolled third-party messaging.** SMS and WhatsApp must respect consent, opt-outs, quotas, templates, approved sender identities and delivery audit.
12. **No hidden pricing surprises.** The subscription price is based on enrolled-student count. Third-party usage and separately scoped professional services must be disclosed before they are incurred.
13. **Ghana first, not Ghana only.** Use configurable currency, locale, academic calendar, school structures, assessment rules and jurisdiction-specific settings.
14. **Accessibility and usability.** Interfaces should work on common low-cost Android phones, school office computers and small screens; use clear language and accessible forms.
15. **Evidence before certainty.** Label assumptions, confidence, source date and unresolved questions.

---

## 3. Product scope and school configuration

### 3.1 School profile

Every tenant should have a structured school profile. At minimum:

- legal/operating name and display name;
- school identifier(s), where applicable;
- school level(s): KG, Primary, JHS, SHS, SHTS, or combination;
- ownership/management category, where relevant and verified;
- day, boarding, or mixed status;
- academic calendar and term/semester configuration;
- curriculum and assessment configuration;
- programmes, departments, classes and streams;
- campus/site structure;
- language, timezone, currency and locale;
- contact channels and notification preferences;
- enabled operational workflows;
- school policies and approval authorities;
- branding and document templates.

**[TARGET]** A school may operate more than one educational level under one tenant. The data model must avoid assuming that a school has only one level.

### 3.2 School-level applicability matrix

The matrix below is a product-design guide, not a statement that all features are already implemented.

| Capability | KG | Primary | JHS | SHS | SHTS |
|---|---|---|---|---|---|
| Admissions and student records | Core | Core | Core | Core | Core |
| Guardian/contact management | Core | Core | Core | Core | Core |
| Class/stream management | Core | Core | Core | Core | Core |
| Subject/curriculum management | Configurable | Core | Core | Core | Core |
| Timetable | Optional/basic | Core | Core | Core | Core |
| Attendance | Core | Core | Core | Core | Core |
| Assessment/report cards | Age-appropriate | Core | Core | Core | Core |
| Fees and finance | Core | Core | Core | Core | Core |
| Parent/guardian communication | Core | Core | Core | Core | Core |
| Discipline/behaviour | Age-appropriate | Configurable | Core | Core | Core |
| Health/welfare | Configurable | Configurable | Configurable | Core | Core |
| Boarding/hostel/exeat | Only if applicable | Only if applicable | Only if applicable | Only if applicable | Only if applicable |
| Gate/visitor/student movement | Configurable | Configurable | Configurable | Core where needed | Core where needed |
| Feeding/canteen | Optional | Optional | Optional | Optional | Optional |
| Transport | Optional | Optional | Optional | Optional | Optional |
| Library | Optional | Optional | Optional | Optional | Optional |
| Technical workshop/equipment | Not normally applicable | Not normally applicable | Configurable | Configurable | Important where applicable |
| GES/WAEC-related exports | Not applicable or verified | Level-specific | BECE-related, verified | WASSCE-related, verified | WASSCE/technical, verified |

A module may be available to all schools but activated only when relevant. For example, boarding is included in the software subscription under Option A, but a day school does not have to configure houses, dormitories or exeat workflows.

### 3.3 Day, boarding and mixed schools

- Day schools should not be forced to configure boarding data.
- Boarding schools may enable houses, dormitories, rooms, beds, boarding attendance, exeat and gate workflows.
- Mixed schools may classify students individually as day or boarding and apply relevant workflows by student.
- Boarding status changes must be dated, authorised and auditable.
- Capacity rules must be configurable and enforced at the point of allocation.

### 3.4 Multi-campus

**[OPEN]** The existing tenancy design supports separate school tenants and schema isolation. It does not prove that a complete multi-campus hierarchy inside one school tenant is implemented.

**[TARGET]** Design an explicit school → campus/site → operational unit hierarchy if customer discovery confirms demand. Do not confuse multiple tenants with multiple campuses belonging to one school. Ensure student IDs, staff assignments, inventory, attendance, reporting and permissions have clear campus scope.

---

## 4. Functional module catalogue

All software modules described in this catalogue are included in the SUKORA student-count subscription under **Option A**. This means there is no separate software-module unlock fee. It does not mean every feature is automatically enabled for every school or that every school is configured identically.

### 4.1 School administration and configuration

**Purpose:** Maintain the school's operational structure and settings.

**Requirements [TARGET unless already present in repository]:**
- school profile, contacts, logo, branding and document identity;
- academic years, terms/semesters, holidays and school calendar;
- levels, programmes, departments, classes, streams and houses;
- grading scales, assessment categories and promotion rules;
- configurable school policies and approval hierarchies;
- school-specific numbering and reference sequences;
- configurable notification templates and communication preferences;
- feature configuration based on school type and operational need;
- change history and configuration audit.

**Acceptance:** A school administrator can configure a new academic year and class structure without a code deployment; changes are tenant-scoped and audited.

### 4.2 Admissions, enrolment and student lifecycle

**Purpose:** Track each learner from application to exit.

**Requirements:**
- enquiries and applications;
- applicant profile and document checklist;
- admission decision and offer;
- admission number/index number generation under school rules;
- enrolment and class/stream allocation;
- guardian/contact capture and relationship designation;
- student photo and required documents;
- transfer-in and transfer-out;
- class progression/promotion;
- withdrawal, completion and graduation;
- re-admission where school policy permits;
- student status history with effective dates;
- bulk import with preview, validation, duplicate detection and error report;
- controlled corrections and audit history.

**Guardrails:** Do not overwrite historical class, programme, guardian or boarding status when a student progresses. Preserve dated history.

### 4.3 Student information system (SIS)

**Purpose:** Provide a trustworthy student record.

**Core data groups:**
- identity and demographic information;
- admission and enrolment history;
- academic level, programme, class and stream;
- guardian relationships and emergency contacts;
- attendance and assessment summaries;
- boarding/house allocation where applicable;
- welfare, discipline and health references with strict access boundaries;
- fee/account status references;
- student documents and portrait;
- status and data-completeness indicators.

**Requirements:**
- configurable mandatory fields by school level;
- duplicate detection and safe merge workflow;
- CSV/XLSX import/export with validation;
- student profile change history;
- restricted fields and field-level access where appropriate;
- student ID card generation and privacy-safe QR verification;
- record archival and retention policy.

### 4.4 Parent and guardian relationship management

**Purpose:** Represent family relationships accurately and support safe communication.

**Important existing model:** In the current design, guardians are contact records linked to students, not automatically central login identities. Do not assume every guardian is already a platform user.

**Target capabilities:**
- multiple guardians per student;
- one guardian linked to multiple students;
- relationship type (parent, legal guardian, caregiver, sponsor, emergency contact, etc.);
- primary contact and emergency contact designations;
- permitted pickup/collection authority;
- communication channels and preferences;
- consent/notice records and opt-out preferences;
- verified contact details and verification history;
- restricted-contact or safeguarding flags with limited access;
- guardian portal/mobile access through a separately designed identity lifecycle;
- guardian access to only the students and information they are authorised to see;
- change requests and school verification.

**[GUARDRAIL]** A guardian must not gain access to a student's records merely by knowing a phone number, admission number or public link. Public guardian decision links must be scoped, signed, time-limited, revocable and minimal in exposed information.

### 4.5 Staff, HR and workforce administration

**Purpose:** Maintain staff records and connect staff to duties and permissions.

**Target capabilities:**
- staff profile, employment status and contact details;
- job title, department, staff category and qualifications;
- subject/class/house/campus assignments;
- leave and absence records;
- timetable and workload;
- staff attendance where required;
- payroll data or payroll integration, subject to legal/accounting scope;
- onboarding/offboarding checklist;
- account provisioning and role assignment;
- staff activity and assignment history.

**Identity model constraint:** The current model is school-specific: a staff member has an account and a school-specific profile/role. The same individual may require a separate account at another school. The user has indicated that, in the current Ghana context, teachers generally teach at one school. Do not introduce complex cross-school identity federation until there is a validated need.

**Security:** HR, salary and personal staff records must not be visible to ordinary teachers or general administrators without explicit permission.

### 4.6 Academic structure, curriculum and teaching

**Purpose:** Organise teaching and learning.

**Requirements:**
- academic year and term;
- curriculum framework and subject catalogue;
- levels, programmes, departments and class groups;
- subject selection and student subject allocation;
- teacher assignment and workload checks;
- lesson/period structure;
- timetable creation, validation and publishing;
- teacher and class timetable views;
- lesson attendance and teaching records where required;
- curriculum coverage and lesson progress;
- school-defined academic calendars and instructional days;
- subject/class teacher dashboards.

**Existing documented implementation:** Academic programmes, classes, subjects, teacher allocation, schedules, timetable studios, departmental oversight, curriculum, lesson attendance and timetable constraints are described as built. Verify current repository and acceptance tests before refactoring.

**[GUARDRAIL]** Do not hardcode one national timetable or subject structure for all school levels.

### 4.7 Timetable management

**Purpose:** Generate and maintain workable timetables.

**Requirements:**
- configurable school days and periods;
- breaks and non-instructional periods;
- teacher availability;
- classroom/lab/workshop availability;
- subject frequency and consecutive-period constraints;
- class/stream conflicts;
- teacher double-booking prevention;
- room capacity and specialist-room constraints;
- manual editing with conflict detection;
- timetable versioning, approval and publishing;
- change notifications;
- timetable export/print.

**Existing project context:** A timetable generator has used teachers, classrooms, subjects and time slots; Monday–Friday scheduling and break periods were configured in a prior project discussion. Treat those as one project configuration, not universal constants.

### 4.8 Attendance and punctuality

**Purpose:** Record attendance consistently across the school.

**Target capabilities:**
- daily attendance by class/stream;
- lesson/period attendance;
- boarding roll call;
- staff attendance if required;
- late arrival and early departure;
- authorised absence and supporting reasons;
- attendance correction with reason and audit;
- absence follow-up and guardian notification;
- attendance analytics by student, class, subject, term and school;
- printable registers and exports.

**Existing boarding implementation:** Evening roll-call sessions are dormitory-scoped and support present/absent/on-exeat marks, completion/voiding, follow-up and post-closure corrections.

**Guardrail:** Attendance records must retain who marked, when, for which group/session, and who corrected or approved a correction.

### 4.9 Assessment, examinations and report cards

**Purpose:** Support formative and summative assessment.

**Requirements:**
- configurable assessment types and weighting;
- school-level grading scales;
- continuous assessment and examination components;
- marks entry with validation;
- moderation and approval workflow;
- missing/absent/exempt handling;
- class/subject analysis;
- report card generation;
- termly and cumulative summaries;
- promotion/progression rules;
- student and guardian access under permissions;
- export templates for verified official or school-specific formats;
- audit trail for mark changes.

**Ghana-specific caution:** GES, NaCCA, BECE, WASSCE and CASS structures and requirements can change and may differ by school level and year. Confirm the latest official documents before implementing calculations, templates, weighting or exports. Do not market a “WAEC-ready” or “GES-compliant” function without versioned evidence and successful validation.

### 4.10 Fees, finance and accounting

**Purpose:** Manage school charges and financial accountability.

**Target capabilities:**
- fee categories and fee schedules by level/class/term/student type;
- student invoices and statements;
- discounts, scholarships, sponsorships and approved concessions;
- receipts and payment allocations;
- arrears and ageing;
- credit notes/refunds with approval;
- cash, bank and mobile-money payment recording;
- bursar cashiering and daily reconciliation;
- income and expenditure tracking;
- budgets and cost centres;
- supplier and purchase records;
- financial reports and audit trail;
- role separation for initiating, approving and reconciling transactions.

**Important boundary:** A payment reference entered manually is not the same as a verified payment gateway integration. Never mark a payment as confirmed based solely on a user-supplied screenshot or unverified callback.

### 4.11 Payment integrations and MoMo reconciliation

**Purpose:** Reduce manual payment matching and improve financial accuracy.

**Target capabilities:**
- integration adapter for approved Ghana payment providers;
- provider transaction reference and idempotent callback processing;
- student invoice matching;
- unmatched/partial/duplicate payment queue;
- refunds and reversals;
- reconciliation report by provider, date and school account;
- settlement comparison and exception handling;
- audit log for manual allocation changes.

**[OPEN]** Provider selection, account ownership, fee schedules, settlement timing, callback security and commercial terms must be confirmed before implementation. Provider fees are third-party costs and are not included in the SUKORA software subscription.

### 4.12 Communications and notifications

**Purpose:** Make school-to-family and school-to-staff communication reliable and accountable.

**Channels:**
- in-app notifications;
- SMS;
- WhatsApp Business Platform where approved and configured;
- email;
- push notifications when provider infrastructure is implemented;
- downloadable letters/notices.

**Requirements:**
- approved message templates;
- recipient targeting by class, level, house, role or selected student;
- preview and recipient count before bulk send;
- permission/approval for sensitive or broad broadcasts;
- delivery status and provider reference;
- retry policy and duplicate suppression;
- usage quota and cost tracking;
- opt-out/suppression register;
- contact verification;
- message history and audit;
- emergency broadcast workflow and post-event review;
- separate transactional and promotional communication;
- language/template variants.

**Existing documented implementation:** SMS and WhatsApp delivery services, opt-out records, queued delivery, quotas, templates and emergency workflows are described as present or partial. SMS is disabled in deployment until provider, sender ID, worker/scheduler and quota controls are verified. Inbound STOP processing is not certified as automated. Push-provider delivery is not fully implemented.

**Privacy guardrails:**
- Do not send medical or detailed disciplinary information through ordinary SMS.
- Do not expose one guardian's contact details to another.
- Respect consent, opt-outs and applicable messaging laws/provider policies.
- A message queued is not a message delivered. Report statuses honestly.

### 4.13 Boarding and hostel management

**Purpose:** Manage residential student life in schools that operate boarding.

**Included under Option A:** Boarding is part of the subscription, not a separately priced software module. Day schools simply do not configure or use it.

**Existing documented capabilities:**
- houses and dormitory blocks;
- rooms and beds;
- capacity and occupancy;
- male/female dormitory configuration;
- approved capacity exceptions;
- student house/room allocation;
- boarding reports and occupancy views.

**Target capabilities:**
- boarding admission and boarding-status management;
- housemaster/tutor assignment;
- bed allocation and movement history;
- room inspections and maintenance issues;
- boarding inventory and student property records;
- leave/return calendar;
- house-level notices and welfare checks;
- boarding incident and escalation workflow;
- boarding fee reference/invoice link;
- boarding dashboards and occupancy forecasting.

**Capacity guardrail:** Enforce room/dormitory capacity. Temporary overcapacity must be time-bound, justified, approved by an authorised role and audited.

### 4.14 Exeat, leave, gate movement and student safety

**Purpose:** Maintain a reliable record of student movement and authorisation.

**Existing documented workflow:**
1. request;
2. review;
3. approve/reject;
4. gate departure;
5. gate return;
6. reconciliation/closure.

Existing functionality includes bulk decisions, rescheduling, cancellation, public guardian decision links, late-return handling and audit history.

**Role boundaries:**
- Gate officers may verify and record departure/return.
- Gate officers must not approve exeats or change approval authority.
- Housemasters operate within assigned house scope.
- School-wide boarding governance belongs to designated senior roles.
- Emergency authorisation is limited to named Headmaster/Senior Housemaster roles under approved policy.
- Medical emergency exceptions require a defined and authorised policy; do not invent authority for an unimplemented role.

**Late-return escalation baseline (configurable, subject to school policy):**
- at due time: notify guardian/housemaster;
- at +2 hours: notify Senior Housemaster and create/record an incident;
- at +6 hours: notify Headmaster;
- police contact is not automatic and may occur only through a Headmaster decision under approved policy.

**[GUARDRAIL]** Do not implement automatic police contact. Do not let an ordinary user silently rewrite a completed movement record. Every override must capture actor, time, reason, evidence where appropriate, and approval.

### 4.15 Evening roll call and boarding attendance

**Existing documented capabilities:**
- dormitory-scoped roll-call sessions;
- present/absent/on-exeat marks;
- completion and voiding;
- absence follow-up;
- post-closure correction requests.

**Correction safeguards:**
- post-closure correction requires a reason;
- history is append-only;
- ABSENT/PRESENT and conduct-linked corrections require evidence and second approval under the current policy;
- correction must preserve original value, new value, actor, approver and timestamp.

### 4.16 Discipline, behaviour and safeguarding

**Purpose:** Record concerns consistently while protecting students.

**Existing documented capability:** Student-linked disciplinary incidents and role-scoped conduct workflows are described as built.

**Target capabilities:**
- incident reporting;
- category, severity, date, location and people involved;
- restricted narrative and evidence attachments;
- review/investigation status;
- action and follow-up;
- guardian contact where authorised;
- repeat-pattern insights with safeguards;
- appeal/correction mechanism;
- safeguarding referral and restricted case handling.

**Guardrails:**
- Access must be strictly limited by role and case purpose.
- Do not expose sensitive details on general student profiles, bulk reports, SMS or ordinary dashboards.
- Avoid automated punitive decisions or risk labels.
- Retention and disclosure rules require approved policy and legal review.

### 4.17 Health, sickbay and student welfare

**Existing documented capability:** Infirmary visit records and some role-scoped clinical workflows are described as built; a dedicated scoped medical role remains a target.

**Target capabilities:**
- sickbay visit and attendance;
- basic clinical encounter record;
- authorised medication administration record, if approved by school policy and clinical governance;
- emergency contact and referral record;
- return-to-class/return-to-dormitory instruction;
- restricted medical notes and attachments;
- welfare follow-up;
- aggregate, de-identified operational reporting where appropriate.

**Guardrails:**
- Medical information is highly sensitive.
- Do not use the broad Admin role as a workaround for clinical access.
- Do not send clinical details in ordinary SMS/WhatsApp messages.
- Define retention, access, correction and disclosure policy with qualified guidance before production use.

### 4.18 Feeding, canteen and student services

**[TARGET]** Optional operational capabilities:
- meal plans and dietary restrictions;
- kitchen/feeding counts;
- supplier and stock records;
- canteen/POS sales;
- student meal entitlement or prepaid balance;
- daily consumption and wastage;
- reconciliation and reporting.

These features should be configurable and must not be imposed on schools that do not operate feeding or a canteen.

### 4.19 Transport and pickup management

**[TARGET]** Optional capabilities:
- routes, stops and vehicles;
- driver/attendant assignments;
- student route allocation;
- transport fees;
- pickup/drop-off attendance;
- authorised pickup contacts;
- incident reporting;
- vehicle maintenance and inspection records.

GPS tracking should be a separate, evidence-led integration decision. Do not claim live GPS tracking without a working device/provider integration and consent/privacy controls.

### 4.20 Library and learning resources

**[TARGET]** Optional capabilities:
- catalogue and classification;
- copies and item status;
- borrowing/returns/renewals;
- reservations;
- overdue reminders and fines where policy permits;
- student/staff borrowing history;
- digital resources and access rights;
- usage reports.

### 4.21 Inventory, procurement and asset management

**[TARGET]** Capabilities:
- asset register and unique asset IDs;
- categories, locations and custodians;
- stock items and reorder levels;
- requisitions and approvals;
- purchase orders and supplier records;
- goods received and stock issue;
- transfers, maintenance and disposal;
- audit and stocktaking;
- cost-centre reporting.

### 4.22 Technical/vocational workshop and equipment management

**[TARGET]** Particularly relevant to SHTS and technical programmes:
- workshop/laboratory register;
- tools and equipment inventory;
- student access/issue records;
- safety induction and competency records;
- consumables and material usage;
- maintenance and calibration schedules;
- practical session allocation;
- incident and damage reporting.

Do not assume every SHS/SHTS has the same workshops or equipment. Configure by school and programme.

### 4.23 Documents, letters and student identity

**Existing documented capability:** CR80 student ID cards with portraits and privacy-safe QR endpoint.

**Target capabilities:**
- admission letters;
- student status letters;
- report cards;
- receipts and statements;
- transfer/completion documents;
- staff documents;
- configurable school letterhead;
- document templates and versioning;
- secure QR verification with minimal public disclosure;
- export/download audit for sensitive documents.

### 4.24 Insights, analytics and reporting

**Purpose:** Turn school data into decisions.

**Existing documented reports include:** boarding KPIs, demographics, attendance, SMS usage, configuration audit and detailed reports, with CSV/XLSX/PDF outputs where documented.

**Target reporting areas:**
- enrolment, admissions and retention;
- class/level/subject attendance;
- assessment performance and trends;
- progression, completion and transfer;
- teacher workload and timetable utilisation;
- fees billed, collected, outstanding and ageing;
- payment reconciliation and exceptions;
- guardian communication delivery and response;
- boarding occupancy and capacity;
- exeat volume, late returns and unresolved cases;
- roll-call completion and absence follow-up;
- discipline and welfare trends, with privacy controls;
- feeding, transport, library, inventory and assets;
- platform usage, uptime and support metrics.

**Analytics principles:**
- show definitions, date ranges and data freshness;
- allow drill-down only when the user has permission;
- distinguish actual values from estimates;
- flag missing/incomplete data;
- avoid misleading rankings without context;
- support export with audit;
- prefer actionable exceptions and trends over decorative charts.

### 4.25 Alumni and school community

**[TARGET — later phase]**
- completed-student/alumni directory with consent;
- alumni updates and events;
- mentoring and career network;
- donations/fundraising tracking;
- alumni communication preferences.

Do not make alumni access a default continuation of student access. Graduated students' accounts and records need a defined lifecycle.

### 4.26 Public website, admissions enquiries and demonstration requests

**Existing documented capability:** A public marketing/enquiry site is separate from school data.

**Requirements:**
- product information and verified feature claims;
- demo request and enquiry capture;
- school onboarding application;
- privacy notice and contact details;
- public pricing only when commercial catalog and implementation are reconciled;
- anti-spam and rate limiting;
- no exposure of tenant records or private student information.

### 4.27 Platform operations and multi-tenancy

**Existing documented capability:** Platform operations include tenant provisioning, onboarding, domains, subscriptions, billing, rate cards, support, backups and lifecycle controls.

**Target operational controls:**
- tenant provisioning and deprovisioning;
- verified domain routing;
- schema health and isolation checks;
- subscription status and billing;
- feature configuration (not module paywalls under Option A);
- usage and third-party cost monitoring;
- backup status and restore requests;
- support access approval, scope, time limit and audit;
- tenant suspension/reactivation policy;
- data export and deletion lifecycle;
- platform-wide security and incident response.

---

## 5. Roles, permissions and access model

### 5.1 Core roles documented in the current project

| Role | Primary scope |
|---|---|
| Admin | Whole-school configuration, student management, permitted operational oversight and reporting |
| Executive Admin | Whole-school executive oversight; exact role split must follow current project decision records |
| Domestic Head | Housing/domestic governance, occupancy, capacity exceptions and designated welfare/communication oversight |
| Senior Housemaster | School-wide boarding governance, approvals, late returns, disputes, roll-call corrections and escalation |
| Housemaster | Assigned-house exeats, dormitory operations, roll call, absence follow-up and house reports |
| House Tutor | Assigned dormitory/roll-call operations and permitted student follow-up |
| Gate Officer | Student lookup, QR/exeat verification, departures and returns only |
| Teacher | Assigned teaching, lesson attendance and permitted own-created workflows |
| Form Master | Assigned class/group and permitted student/exeat workflows |
| Academic Head | Academic governance and scoped academic oversight |
| HOD | Department and subject allocation/academic operations |
| Bursar | Finance and designated messaging/billing reports; dedicated finance permissions need verification |
| Medical Staff | Restricted sickbay/clinical workflows; dedicated scoped role is a target |
| Platform Operator | Platform-level tenant provisioning, subscriptions, support and backup controls |

### 5.2 Permission design rules

- Use role-based access control combined with record scope (school, campus, class, department, house, dormitory, assigned student, case).
- Use least privilege by default.
- Separate read, create, edit, approve, export, delete/archive and administer permissions.
- Sensitive permissions should be explicit and independently testable.
- Enforce permissions in server-side services, views, API endpoints, querysets and export generation.
- UI visibility is not sufficient.
- Prevent privilege escalation through mass assignment, forged IDs, public URLs or API parameter manipulation.
- Log privileged access and high-risk changes.
- Shared named-user accounts are prohibited in production.
- Offboarding must revoke sessions, API tokens, assignments and access promptly.

### 5.3 Separation of duties

At minimum:
- Gate Officer cannot approve an exeat.
- Requester should not silently approve their own sensitive request where policy requires separation.
- Payment entry and reconciliation should be separable.
- Mark changes should be auditable and sensitive corrections may require second approval.
- Platform support should not access tenant data without authorised, scoped, logged access.
- Medical access must be limited to designated medical personnel.
- Bulk messaging requires preview, appropriate approval and quota validation.

### 5.4 Role matrix is not a substitute for detailed permissions

Before production release of each module, maintain a permission matrix listing each action, role, record scope, conditions and API equivalent. Tests must verify both allowed and denied paths.

---

## 6. Key end-to-end workflows

### 6.1 Student admission

1. Create enquiry/application.
2. Capture applicant and guardian details.
3. Validate required documents and duplicate records.
4. Record admission decision.
5. Generate admission/student identifier.
6. Enrol in academic year, level, programme and class.
7. Set student status and effective date.
8. Allocate boarding/transport/other services if applicable.
9. Notify authorised guardians.
10. Record audit history.

### 6.2 Student transfer or withdrawal

1. Initiate transfer/withdrawal request.
2. Verify authority and outstanding school processes.
3. Record effective date and reason category.
4. Close or transfer relevant allocations.
5. Preserve historical academic, attendance, finance and welfare records according to policy.
6. Issue authorised documents.
7. Update student status and access.
8. Notify relevant staff/guardian.
9. Retain audit trail.

### 6.3 Exeat lifecycle

1. A permitted staff member creates a request with student, reason category, destination/contact, requested departure and expected return.
2. Validate student status, boarding status and request completeness.
3. Route to authorised reviewer.
4. Approve/reject with actor, timestamp and reason.
5. Notify guardian through configured channel.
6. Gate officer verifies the approved pass and records departure.
7. System updates student campus status.
8. Gate officer records return.
9. Reconcile actual return against expected return.
10. Escalate late return according to school policy.
11. Close the case with immutable history.

### 6.4 Roll call

1. Authorised house staff opens a session for a defined dormitory/group and time.
2. Load the expected roster, including authorised exeat status.
3. Record present/absent/on-exeat.
4. Review missing/unexpected entries.
5. Complete the session.
6. Trigger absence follow-up.
7. Any post-closure correction is a separate, reasoned, audited request.
8. Sensitive corrections require evidence and second approval as defined.

### 6.5 Fees and payment reconciliation

1. Configure fee schedule and effective dates.
2. Generate student invoice/statement.
3. Record payment or receive verified provider callback.
4. Prevent duplicate callback processing with idempotency.
5. Match payment to student/invoice.
6. Place unmatched or ambiguous transactions in exception queue.
7. Authorised finance staff resolve exceptions.
8. Reconcile provider settlement against ledger.
9. Produce reports and audit all adjustments.

### 6.6 Bulk guardian communication

1. User selects a permitted audience.
2. Server validates audience scope and contact preferences.
3. Display recipient count, message template, estimated segments/cost and exclusions.
4. Obtain required approval.
5. Queue delivery with idempotency and rate/quota controls.
6. Record provider response and delivery state.
7. Retry only under safe retry policy.
8. Report sent, delivered, failed, suppressed and pending separately.
9. Retain audit and usage records.

### 6.7 Student/guardian portal access

1. School verifies guardian identity and relationship.
2. Guardian account is created/invited through a secure flow.
3. Guardian accepts terms and verifies contact method.
4. Access is linked to specific student relationships and allowed data scopes.
5. Changes to custody/relationship/authorised pickup are reviewed and recorded.
6. Revocation immediately removes access.
7. Every access to sensitive student data is subject to logging and appropriate controls.

### 6.8 Support and restore request

1. School submits support request.
2. Support classifies issue and requests minimum necessary access.
3. School authorises scope, duration and named support personnel.
4. System logs support access and actions.
5. Access expires or is revoked.
6. Restore requires written school authorisation and approved split-key custody.
7. Recovery is documented and measured against RTO/RPO.
8. School receives closure report.

---

## 7. Data architecture and tenancy

### 7.1 Current architecture baseline

The supplied project documentation describes:
- Django backend;
- PostgreSQL 14+ (PostgreSQL required; SQLite unsupported);
- `django-pgschemas` for schema-based multi-tenancy;
- shared platform records in the `public` schema;
- school-specific data in each tenant schema;
- verified-domain routing to the appropriate school schema;
- Django templates, Tailwind CSS and HTMX;
- REST API under `/api/v1/`;
- optional Redis/Celery workers and scheduled jobs;
- Gunicorn and Nginx/TLS for VPS deployment;
- Render + Neon as an alternative deployment pattern;
- optional private S3-compatible media storage.

### 7.2 Tenant isolation requirements

- Every tenant-owned query and mutation must execute in the correct tenant context.
- Tenant routing must rely on verified domain/tenant mapping, not untrusted request parameters.
- Cross-tenant reads/writes must be impossible through web, API, exports, background jobs and support tools.
- Background tasks must carry and validate tenant identity explicitly.
- Cache keys, file paths, exports and object-storage paths must be tenant-scoped.
- Public endpoints must expose only specifically approved minimal information.
- Tests must attempt cross-tenant ID substitution and domain manipulation.
- Schema migrations must be safe for both public and tenant schemas.
- Use direct PostgreSQL endpoints for schema-aware connections; transaction-pooling endpoints can break `search_path` isolation.

### 7.3 Suggested conceptual entity groups

This is a logical domain map, not a directive to create these exact models or duplicate existing models. Inspect the repository before schema changes.

- Platform: Tenant, Domain, Subscription, Invoice, Plan, Entitlement, UsageRecord, SupportGrant, BackupRecord.
- School: SchoolProfile, Campus, AcademicYear, Term, CalendarEvent, SchoolSetting.
- People: User, UserProfile, Staff, StaffAssignment, Student, GuardianContact, StudentGuardian, EmergencyContact.
- Academic: Level, Programme, Department, ClassGroup, Stream, Subject, CurriculumItem, TeacherAssignment, Timetable, Period, Lesson, AttendanceSession, AttendanceMark.
- Assessment: AssessmentScheme, Assessment, AssessmentComponent, Mark, GradeScale, ReportCard, PromotionDecision.
- Finance: FeeCategory, FeeSchedule, Invoice, InvoiceLine, Payment, PaymentAllocation, Refund, ProviderTransaction, ReconciliationBatch, Supplier, Expense, Budget.
- Boarding: House, Dormitory, Room, Bed, BoardingAllocation, CapacityException.
- Movement: ExeatRequest, ExeatDecision, GateEvent, ReturnReconciliation, LateReturnCase.
- Welfare: RollCallSession, RollCallMark, Incident, MedicalVisit, WelfareFollowUp.
- Communications: MessageTemplate, MessageCampaign, MessageRecipient, DeliveryAttempt, ConsentPreference, OptOut.
- Resources: LibraryItem, Loan, Asset, StockItem, Requisition, PurchaseOrder, Vehicle, Route, Workshop.
- Audit: AuditEvent, ExportEvent, AccessEvent, CorrectionRequest, ApprovalRecord.

Use the existing model names and conventions where they are sound. Avoid duplicate concepts introduced by parallel model families.

### 7.4 Data quality

- Validate identifiers and uniqueness within the correct school scope.
- Define canonical student identity and duplicate-resolution rules.
- Use explicit effective dates for status and assignment changes.
- Store timestamps consistently and display in school timezone.
- Use decimal types for money, never binary floating point.
- Use enumerated/controlled values where reporting depends on consistent categories.
- Validate imported files before commit and provide row-level errors.
- Track source and import batch for bulk data.
- Do not silently discard unknown columns or invalid records.

---

## 8. API, web application and mobile strategy

### 8.1 Current documented API

A Django-native `/api/v1/` API is documented for tenant-bound authentication, dashboards, students, exeats, housing, roll call, gate operations, reports, configuration, notifications and related operations.

Documented API families include:
- public school discovery and school identity;
- authentication, token refresh, logout and metadata;
- device registration surfaces;
- dashboard and notification feeds;
- student records, lookup, import, progression, allocation, photos and ID cards;
- housing, occupancy, rooms and role-scoped search;
- exeat requests, decisions, reconciliation and public guardian decisions/status;
- gate operations and gate-duty assignments;
- roll-call sessions, marks, bulk marking, completion, voiding, corrections and absence follow-up;
- conduct incidents;
- reports, report subscriptions, exports and audit feeds;
- school configuration and staff-account operations;
- SMS opt-out management;
- capability/metadata discovery;
- public and tenant-bound onboarding.

**Important:** API presence does not prove a complete external mobile app or production acceptance. Some web-only rendering, report filters/exports, inbound STOP automation, asynchronous signed exports, correction cancellation, push-provider delivery and full client acceptance are documented as incomplete or unverified.

### 8.2 API contract standards

- Consistent JSON success and error envelopes.
- Stable, documented status codes.
- Pagination and filtering limits.
- ISO 8601 timestamps.
- Decimal money serialisation.
- Tenant-bound authentication and authorisation.
- Idempotency keys for supported mutations.
- Rate limiting and abuse protection.
- Versioning and deprecation policy.
- OpenAPI/schema documentation kept in sync with code.
- Contract tests for web/API business-service parity where workflows are shared.
- No reliance on client-side validation for security.

### 8.3 Frontend direction

The documented web stack is Django templates, Tailwind CSS and HTMX. Preserve the existing server-rendered approach unless measured user needs justify a different architecture.

Design for:
- responsive layouts;
- common Android screen sizes;
- low-cost school computers;
- clear status and error messages;
- keyboard navigation;
- accessible contrast and form labels;
- small payloads and compressed assets;
- progressive enhancement;
- explicit loading, retry and offline states.

A mobile app should be justified by user research and a clear capability gap, not by fashion. The API can support future apps, but app development requires its own acceptance criteria and operational budget.

---

## 9. Offline, low-bandwidth and resilience strategy

### 9.1 What is documented as existing

- student portraits normalised/downscaled to a maximum 800×800 on upload;
- small thumbnail variants for lists/search with lazy loading and caching;
- PWA shell caches core fingerprinted static assets;
- server-rendered forms and compact report views;
- HTMX request indicators;
- offline warnings on gate, approval and SMS workflows;
- POST submission locking to reduce duplicate submissions;
- idempotency keys on selected API mutations;
- bounded PostgreSQL readiness checks through health endpoints.

These measures improve low-bandwidth use and some resilience. They do **not** establish a full offline transaction system.

### 9.2 Full offline target

**[TARGET — not currently certified]** Design an explicit offline capability by workflow, not one broad offline promise.

For every offline-capable workflow define:
- what data is downloaded and for how long;
- device authentication and encryption;
- local persistence mechanism;
- user/device enrolment and revocation;
- queued create/update operations;
- idempotency and duplicate handling;
- conflict detection and resolution;
- timestamp and actor provenance;
- sensitive data minimisation;
- device loss/theft handling;
- browser storage eviction handling;
- stale-data warning;
- synchronisation retry/backoff;
- audit and reconciliation;
- behaviour when two devices edit the same record;
- security testing and acceptance.

### 9.3 Workflow risk classification

**[RECOMMENDED]**
- Low risk: read-only timetable, notices or selected reference data may be cached with expiry.
- Medium risk: draft attendance or non-final data capture may be queued only after conflict rules are proven.
- High risk: exeat approval, gate departure/return, medical emergencies, finance posting and final roll-call status should remain online-authoritative until a rigorously tested offline protocol is approved.

Never allow offline state to masquerade as a server-confirmed approval, payment, departure, return or attendance finalisation.

### 9.4 Power and recovery

The documented recovery targets are provisional:
- RTO: 24 hours;
- RPO: 24 hours or better;
- daily encrypted backups;
- offsite backup copy;
- quarterly restore drills;
- split-key custody and written school authorisation for restores.

A staging restore has not been certified as complete in the supplied notes. Treat these as goals/policy notes, not proven service levels. Measure actual backup completion, restore duration, data loss window and test evidence before contractual SLA claims.

---

## 10. Security, privacy, safeguarding and compliance

### 10.1 Data ownership and processor relationship

The documented policy states that the school owns its school/student data and Eden Sys acts as processor under an agreed arrangement.

Formalise this in:
- service agreement;
- data processing terms;
- purpose and instruction schedule;
- subprocessor list;
- support access rules;
- breach notification process;
- export and termination procedure;
- retention/deletion schedule;
- backup handling;
- cross-border processing terms where relevant.

### 10.2 Data classification

At minimum classify:
- public marketing information;
- internal school administration;
- student personal data;
- guardian contact data;
- academic records;
- financial records;
- discipline/safeguarding records;
- medical/health data;
- authentication and security data;
- platform operational data.

Set access, encryption, logging, export, retention and disclosure controls per class.

### 10.3 Security baseline

- TLS for all production traffic.
- Secure session and token handling.
- MFA for platform operators and privileged school roles where feasible.
- Strong password and recovery controls.
- Secrets outside source control.
- Least privilege for database, storage and deployment accounts.
- Secure file upload validation and malware scanning where feasible.
- Rate limits and abuse protection.
- CSRF protection for web forms.
- CORS and origin restrictions for APIs.
- Dependency and vulnerability updates.
- Security event logging and alerting.
- Tested backup/restore.
- Tenant isolation tests.
- Regular access review and offboarding.
- Incident response and breach communication plan.

### 10.4 Privacy and Ghana legal context

The Data Protection Act, 2012 (Act 843), Data Protection Commission requirements and any other applicable Ghanaian law must be reviewed against current official sources and qualified legal advice before launch. Requirements, registration processes, fees, penalties and regulatory interpretations must not be guessed from old articles or AI-generated summaries.

Do not state that SUKORA is “Act 843 certified” unless a competent authority has actually issued such certification and the exact scope is verified. A privacy policy alone does not prove legal compliance.

### 10.5 Retention and deletion

**[OPEN]** The current project notes explicitly state that retention periods have not been formally approved. Do not invent fixed retention periods.

Create a retention schedule by record class with:
- purpose;
- legal/contractual basis;
- owner;
- retention trigger;
- retention period;
- archival state;
- disposal method;
- legal hold process;
- backup expiry treatment.

### 10.6 Support access

Remote support must be:
- approved by the school;
- limited to named support personnel;
- limited to a specific purpose and duration;
- logged;
- revocable;
- reviewed after use.

Platform operators should not have unrestricted routine access to all school records.

---

## 11. Integrations

### 11.1 Messaging

- SMS provider adapter(s);
- WhatsApp Business Platform Cloud API, subject to Meta onboarding, templates, opt-in, quality and pricing rules;
- email provider;
- push notifications only when sender/provider infrastructure is operational.

Treat each provider as replaceable through an adapter. Store provider IDs, delivery state and cost.

### 11.2 Payments

Integrate only after provider selection, commercial approval, security review and sandbox/production acceptance. The platform should support manual payment references while clearly distinguishing them from verified gateway transactions.

### 11.3 Government and examination bodies

Potential future interfaces include GES, NaCCA, WAEC and other education-authority reporting. These are **not assumed to be available APIs**.

For each proposed integration, require:
1. current official documentation or written authority instruction;
2. data dictionary and file format;
3. version and effective date;
4. authentication/transfer requirements;
5. privacy and legal approval;
6. test environment or approved sample;
7. validation and rejection handling;
8. named owner and support contact;
9. successful end-to-end test evidence.

Where no API exists, a validated export/import process may be appropriate. Label it accurately.

### 11.4 Identity and single sign-on

Cross-school identity federation is not a current requirement. Begin with the existing school-specific staff account model. Revisit federation only if customer research, school networks or staff mobility demonstrate a real need.

### 11.5 Storage and infrastructure

Private S3-compatible object storage may be used for media, with tenant-scoped access, signed URLs, lifecycle rules and backup/restore policy. Never expose private media through guessable public paths.

---

## 12. Commercial model — Option A confirmed

### 12.1 Confirmed pricing principle

**Option A is approved as the product direction: all SUKORA software modules are included in the student-count subscription.**

There will be no separate software subscription surcharge for boarding, guardian communication features, insights, finance, attendance, library, transport or other software modules. A school pays according to its enrolled-student count, subject to the agreed pricing bands/rules.

This does not mean that all external services are free. The following may be separately charged when disclosed and agreed:
- SMS consumption;
- WhatsApp Business Platform/provider consumption;
- payment gateway/provider fees;
- optional third-party licences or integrations;
- onboarding, data migration beyond the included standard scope, extra training or on-site services;
- custom development or bespoke integrations;
- hardware, devices, connectivity and school network equipment.

Routine hosting should be included in the subscription if that is the final commercial promise and the cost model supports it. Do not add hidden hosting charges contrary to published terms.

### 12.2 No module paywalls

- Boarding is included in the software subscription.
- A day school need not use boarding.
- A boarding school can activate boarding without buying a separate module.
- Parent/guardian communication software functionality is included; message-provider consumption may be charged separately.
- Insights/reporting software functionality is included; any separately purchased external BI service must be explicitly described.
- All included modules remain subject to role permissions, school configuration and release availability.

### 12.3 Student-count definition

**[OPEN — must be finalised before publishing prices]** Define “enrolled student” contractually and technically. Recommended starting rule:

- Count unique students with an active enrolled status in the school for the billing census date/period.
- Exclude applicants who have not enrolled, withdrawn students whose effective withdrawal date precedes the census date, alumni and duplicate/archived records.
- Include both day and boarding students; do not count boarders separately.
- Decide how to treat students on approved leave, suspended students, students who join mid-term and students who transfer out mid-term.
- Define how cross-level students and multi-campus records are counted to avoid double counting.
- Use one consistent source of truth and a transparent census report.

### 12.4 Recommended billing mechanics

**[RECOMMENDED]**
- Use student-count bands with published or contractually clear thresholds.
- Price each band so schools can estimate costs before signing.
- Apply capacity thresholds consistently; avoid surprise mid-term charges.
- Reconcile enrolled-student count at an agreed census date each term or billing cycle.
- Define treatment of over-capacity growth, new enrolments, withdrawals and temporary spikes.
- Provide invoice detail showing counted students, period, band/rate and third-party usage.
- Offer termly and annual payment options if cash flow and customer preference support them.
- Consider monthly billing only after collection costs, churn and payment operations are understood.

### 12.5 Existing commercial catalogue — migration warning

The supplied `pricing-model.md` describes an existing implementation with Starter, Standard, Premium and Enterprise packages, optional feature-group add-ons, capacity blocks and priority-support add-ons. It lists these legacy figures:

| Existing package | Termly | Monthly | Annual | Capacity |
|---|---:|---:|---:|---:|
| Starter | GH₵900 | GH₵350 | GH₵2,565 | 500 students |
| Standard | GH₵2,500 | GH₵950 | GH₵7,125 | 1,500 students |
| Premium | GH₵4,500 | GH₵1,700 | GH₵12,825 | 2,500 students |
| Enterprise | Custom | Custom | Custom | Negotiated |

The same file lists add-on prices for Student Identity, Boarding Management, Movement and Safety, Student Welfare, Guardian Communication and Insights and Reporting, plus extra-capacity blocks.

**These legacy module add-ons conflict with the newly confirmed Option A direction.** Treat the legacy catalogue as the current documented implementation baseline, not the final SUKORA commercial policy. Do not silently edit production billing logic or existing customer agreements. Prepare a versioned pricing migration plan covering:
- existing subscriptions and contracts;
- grandfathering and renewal;
- feature entitlement migration;
- invoice history;
- public website copy;
- tests and seeded catalogue;
- pilot agreement;
- tax and provider cost treatment.

Do not publish the old add-on catalogue as SUKORA's final offer after Option A is adopted.

### 12.6 Pilot agreement

The supplied pricing file documents a separate pilot arrangement:
- GH₵2,500 per term flat platform fee;
- hosting and message costs separate unless signed agreement says otherwise;
- four-term freeze from 5 November 2026;
- conversion requires one term's written notice and moves to separately confirmed Enterprise/current terms.

This is a specific pilot agreement, not a public price. Do not alter it, extend it, generalise it to other schools or reinterpret its terms without reviewing the signed agreement and obtaining authorisation.

### 12.7 Pricing validation

Before final public pricing:
- interview schools across levels and ownership types;
- test willingness to pay and price sensitivity;
- calculate cloud/database/storage/backup/support costs per school and per student;
- calculate messaging and payment integration costs separately;
- include onboarding and customer support time;
- model small-school economics;
- test the impact of large student counts and peak periods;
- compare competitor prices using dated, primary evidence;
- define tax treatment with qualified advice;
- set minimum viable gross margin and support capacity.

Do not treat competitor headline prices as verified total cost of ownership. Do not invent a final per-student price from incomplete research.

---

## 13. Competitor intelligence and market positioning

### 13.1 Research status

A NotebookLM competitive report reviewed Eduzaas, Skula, Pexiko, SchoolDeskGH, SkuulGH, MySchoolGH, GH School Manager and SkooPro. It raised potentially useful market gaps around boarding workflows, Ghana payment reconciliation, offline resilience, guardian communication, reporting and transparent pricing.

However, competitor claims and prices can change. Some statements in the report were later identified as stale, unsupported or requiring correction. Lack of public documentation does not prove a competitor lacks a feature. Marketing claims do not prove production capability.

The competitor list should be expanded to include eSchool Ghana and any other relevant providers identified through current primary-source research.

### 13.2 How to compare competitors

For each competitor, record:
1. what it promises in marketing;
2. what a live demo or verified documentation actually demonstrates;
3. public price and billing unit;
4. implementation, messaging, payment, training and support costs;
5. what it does not explain or evidence;
6. which Ghanaian school needs remain unmet;
7. source URL, access date, evidence type and confidence;
8. follow-up questions and unresolved claims.

Classify evidence:
- **Verified:** demonstrated or documented with strong primary evidence.
- **Advertised:** vendor says it exists, but not independently demonstrated.
- **Unclear:** evidence insufficient.
- **Not found:** no evidence found; not proof of absence.
- **Outdated:** previously reported, but not currently confirmed.

### 13.3 Potential SUKORA differentiation hypotheses

Validate rather than assume:
- end-to-end boarding movement and exeat accountability;
- reliable guardian relationship management and communication;
- actionable school insights and reporting;
- Ghana-ready payment and reconciliation workflows;
- genuine offline resilience, once built and tested;
- one platform spanning Basic, JHS and SHS/SHTS;
- student-count-only subscription with all software modules included;
- strong tenant privacy and operational accountability.

### 13.4 Positioning statement

**Working positioning:** SUKORA is an integrated school management platform for Ghanaian schools, bringing student administration, teaching and learning operations, finance, family communication, insights and specialist services such as boarding management into one configurable system.

Avoid claims such as “Ghana's first”, “only platform”, “fully offline”, “officially GES approved”, “WAEC integrated” or “Act 843 certified” unless independently verified and legally approved.

---

## 14. Deployment and operations

### 14.1 Documented deployment patterns

**Ubuntu VPS:**
- Ubuntu 24.04;
- PostgreSQL;
- Django/Gunicorn;
- Nginx;
- TLS;
- cron for scheduled jobs;
- local or external media storage;
- Redis optional for cache/workers.

**Render + Neon:**
- Render web service through Gunicorn;
- Neon PostgreSQL;
- optional Render workers/Beat;
- optional S3-compatible media storage;
- `/healthz` health check;
- direct PostgreSQL endpoint for schema-aware multi-tenancy, not transaction-pooling endpoint.

A live production deployment is not proven merely by the presence of deployment configuration. Verify each environment independently.

### 14.2 Production checklist

- supported Python and dependency versions pinned;
- PostgreSQL version and direct connection verified;
- tenant routing and isolation tests pass;
- secrets configured outside source control;
- HTTPS/TLS and domain ownership verified;
- SMTP and administrator contacts configured;
- background workers/cron tested;
- SMS disabled until all prerequisites pass;
- media storage private and tenant-safe;
- backup encryption and offsite copy verified;
- restore drill completed and measured;
- logs and monitoring active;
- error reporting and alerting active;
- migrations tested on staging;
- rollback procedure documented;
- data processing terms and privacy notice approved;
- support access workflow operational;
- school administrators trained;
- incident response contact path known.

### 14.3 Scheduled jobs

Any scheduled feature (SMS, reminders, recurring reports, billing events, cleanup) must have:
- defined schedule and timezone;
- idempotent execution;
- retry and failure handling;
- tenant context;
- execution log;
- alert on repeated failure;
- safe manual replay;
- test coverage.

---

## 15. Quality assurance and acceptance standards

### 15.1 Definition of done

A feature is not complete merely because a model, route, template or button exists. It is done only when:
- requirement and acceptance criteria are clear;
- authorised workflow works end to end;
- denied/unauthorised paths are tested;
- tenant boundaries are tested;
- validation and error states are handled;
- audit events are recorded where required;
- accessibility and responsive behaviour are checked;
- low-bandwidth behaviour is acceptable;
- API and web parity is addressed where relevant;
- documentation is updated;
- migrations and rollback are considered;
- automated tests pass;
- relevant manual QA is recorded;
- deployment prerequisites are documented.

### 15.2 Required test classes

- unit tests;
- model and constraint tests;
- service/workflow tests;
- view and API tests;
- role and record-scope tests;
- tenant isolation tests;
- import/export tests;
- idempotency and retry tests;
- background job tests;
- permission-negative tests;
- security tests;
- migration tests;
- performance tests on realistic data;
- responsive/mobile browser tests;
- low-bandwidth tests;
- backup/restore tests;
- user acceptance tests with school staff.

### 15.3 Critical workflows requiring regression protection

- create/edit student and guardian relationship;
- student progression/transfer/withdrawal;
- house/room/bed allocation and capacity exception;
- exeat request/approval/rejection;
- gate departure/return;
- late-return escalation;
- roll-call start/mark/complete/void;
- post-closure correction and second approval;
- discipline and medical record access;
- fee invoice/payment/allocation/reconciliation;
- bulk communication, opt-out and quota;
- report export and audit;
- tenant provisioning/domain routing;
- subscription and entitlement changes;
- support grant/revocation;
- backup/restore.

### 15.4 No-regression policy

Before changing existing behaviour:
1. identify current behaviour and tests;
2. identify dependent screens, APIs, jobs and data;
3. capture expected behaviour;
4. add/adjust tests;
5. implement the smallest safe change;
6. run relevant and full test suites;
7. inspect migration and data impact;
8. report exact files and behaviour changed;
9. document any unverified areas.

---

## 16. Product roadmap and delivery priorities

Priorities are proposed, not fixed delivery dates. Actual sequencing depends on repository audit, school feedback, available time, staffing and commercial constraints.

### Phase 0 — Establish a reliable baseline

- reconcile current repository with supplied specifications;
- identify active branch, environment, migrations and test state;
- map current models, roles, APIs, templates and jobs;
- create feature inventory with existing/partial/missing status;
- resolve conflicting product/pricing configuration;
- establish smoke tests and tenant-isolation tests;
- document production and pilot constraints.

**Exit criteria:** no major undocumented mismatch between product master spec and code; high-risk workflows have repeatable tests.

### Phase 1 — Stabilise current SHS/SHTS boarding foundation

- student records and guardian contacts;
- housing and allocation;
- exeat and gate operations;
- roll call and correction controls;
- discipline and restricted medical access;
- reports and exports;
- role separation;
- communication safety and delivery prerequisites;
- deployment, backup and restore readiness.

**Exit criteria:** a pilot school can complete critical boarding workflows with auditable results and safe recovery.

### Phase 2 — Strengthen shared school-management core

- school configuration;
- admissions and student lifecycle;
- staff and role management;
- academic structure and timetable;
- attendance;
- assessment/report cards;
- fee schedules, invoicing and reconciliation;
- guardian communication and access model;
- actionable insights.

**Exit criteria:** a school can manage routine administration and academic operations in the platform without depending on boarding-specific configuration.

### Phase 3 — Expand school-level coverage

- KG/Primary/JHS configurations;
- age-appropriate assessment/reporting;
- class/stream and guardian workflows;
- primary/JHS attendance and communication;
- validated BECE-related reporting where relevant;
- migration/import tools and school onboarding playbooks.

**Exit criteria:** pilot schools at selected non-SHS levels complete real workflows and accept the product.

### Phase 4 — Ecosystem and specialist operations

- payment gateway integrations and MoMo reconciliation;
- feeding/canteen;
- transport;
- library;
- inventory/procurement/assets;
- SHTS workshop/equipment management;
- alumni/community;
- verified official exports/integrations.

### Phase 5 — Advanced platform capabilities

- carefully scoped offline transaction support;
- guardian mobile experience;
- staff mobile experience if justified;
- advanced analytics;
- multi-campus operations;
- approved identity federation if demand exists;
- partner integrations and expansion beyond Ghana.

---

## 17. Requirements traceability and change control

Every requirement should have a stable ID. Suggested namespaces:

- `PLAT-###` platform and tenancy;
- `SCH-###` school configuration;
- `ADM-###` admissions/student lifecycle;
- `SIS-###` student records;
- `GUA-###` guardian management;
- `HR-###` staff/HR;
- `ACA-###` academics/curriculum;
- `TIM-###` timetable;
- `ATT-###` attendance;
- `ASM-###` assessment;
- `FIN-###` finance;
- `PAY-###` payment integrations;
- `COM-###` communications;
- `BRD-###` boarding;
- `EXE-###` exeat/movement;
- `WEL-###` discipline/health/welfare;
- `RPT-###` reporting/analytics;
- `OFF-###` offline/resilience;
- `SEC-###` security/privacy;
- `OPS-###` deployment/operations;
- `COML-###` commercial/pricing.

For each requirement record:
- ID and title;
- rationale;
- school levels and user roles;
- priority;
- status;
- dependencies;
- acceptance criteria;
- data sensitivity;
- API/web impact;
- test references;
- evidence/source;
- decision owner;
- last reviewed date.

Change requests must explain:
- problem being solved;
- user impact;
- affected workflows and roles;
- data and migration impact;
- security/privacy implications;
- pricing/contract impact;
- implementation and rollback plan;
- test plan;
- documentation changes.

---

## 18. AI coding-assistant operating instructions

The following instructions are mandatory when using Antigravity, Gemini, Claude Code, Copilot or another AI coding assistant on SUKORA.

### 18.1 Before making changes

1. Read this master specification and the repository's `README.md`, `PROJECT_CONTEXT.md`, `DECISIONS.md`, architecture docs and relevant module docs.
2. Inspect the actual code, models, migrations, URLs, views, templates, services, permissions, API serializers, jobs and tests related to the task.
3. Identify whether the request concerns an existing feature, a bug, a refactor or a new requirement.
4. Report conflicts between the repository and this document before making high-impact changes.
5. Do not assume a feature is missing because a screen or file was not immediately found; search the full relevant code path.
6. Do not invent requirements, fields, routes, provider APIs or official formats.
7. Ask one focused clarification only when an unresolved decision blocks safe progress. Otherwise state a reversible assumption and proceed.

### 18.2 During implementation

- Preserve the existing architecture and conventions unless a reasoned change is approved.
- Prefer small, coherent, testable changes.
- Reuse existing models/services instead of duplicating domain logic.
- Keep web and API behaviour consistent where they share workflows.
- Enforce permissions server-side and at record-query level.
- Preserve tenant isolation in synchronous and asynchronous code.
- Make financial operations decimal-safe and idempotent.
- Keep sensitive data out of logs, URLs, ordinary messages and broad exports.
- Use migrations carefully; never delete or rewrite production data casually.
- Do not remove existing functionality without explicit approval.
- Do not disable tests, loosen permissions or suppress errors merely to make a build pass.
- Do not add dependencies without explaining why and checking compatibility.
- Do not hardcode school-specific values, official requirements, credentials, prices or provider assumptions.

### 18.3 Before declaring completion

Run relevant tests, then broader tests when feasible. Inspect:
- migration status;
- URL and API contracts;
- permissions;
- tenant isolation;
- background tasks;
- template behaviour;
- responsive behaviour;
- data imports/exports;
- logs and error paths.

Report:
1. what was wrong or requested;
2. what changed;
3. files changed;
4. migrations/data impact;
5. tests run and exact results;
6. what remains incomplete or unverified;
7. deployment/configuration steps;
8. risks or follow-up decisions.

Never say “fully fixed”, “complete”, “secure”, “compliant”, “offline-ready” or “production-ready” unless evidence supports that exact claim.

### 18.4 Protect the project from uncontrolled AI changes

- Do not perform broad rewrites because they appear cleaner.
- Do not rename models, apps, fields, URLs, CSS classes or database tables without impact analysis.
- Do not change product direction based on a model's preference.
- Do not add speculative features to the codebase.
- Do not replace the current UI framework or tenancy architecture without an approved technical proposal.
- Keep a clear separation between confirmed requirement, recommendation and assumption.
- If the task is large, divide it into auditable stages and wait for approval before destructive or architecture-wide changes.

---

## 19. Decision register

### 19.1 Confirmed decisions

| ID | Decision | Status |
|---|---|---|
| D-001 | SUKORA is the preferred working product name for the complete product | Confirmed as working name; legal availability unverified |
| D-002 | Product should serve KG, Primary, JHS, SHS and SHTS through one configurable platform | Confirmed direction; implementation coverage varies |
| D-003 | Preserve most of the existing eCreativeSys functionality and integrate it coherently | Confirmed |
| D-004 | Boarding/exeat is specialist functionality for schools that need boarding | Confirmed |
| D-005 | Pricing is based on enrolled-student count | Confirmed |
| D-006 | Option A: all software modules included in the student-count subscription; no separate module fees | Confirmed |
| D-007 | Third-party messaging/payment consumption and separately scoped professional services may be charged separately when disclosed | Confirmed direction |
| D-008 | Ghana is the first market, with broader African/international potential later | Confirmed direction |

### 19.2 Existing implementation facts to verify against repository

| ID | Fact described in supplied project files | Verification needed |
|---|---|---|
| I-001 | PostgreSQL and schema-based multi-tenancy | Confirm active settings, migrations and isolation tests |
| I-002 | Student registry, houses/dormitories, exeat, roll call and gate operations | Run current end-to-end tests and inspect deployed status |
| I-003 | Discipline and infirmary records | Verify role scope and clinical privacy |
| I-004 | Academic programmes, timetable and teaching workflows | Verify current completeness and school-level flexibility |
| I-005 | `/api/v1/` tenant-bound API | Verify contract, permissions and external-client acceptance |
| I-006 | SMS/WhatsApp services, quotas and templates | Verify provider, worker, sender, opt-out and production status |
| I-007 | Platform provisioning, billing and subscription controls | Reconcile with Option A |
| I-008 | Public website and enquiry workflows | Verify copy and pricing state |
| I-009 | PWA shell and low-bandwidth optimisations | Do not treat as full offline operation |
| I-010 | Daily backups and recovery objectives documented | Complete and measure restore drills |

### 19.3 Open decisions

| ID | Question | Why it matters |
|---|---|---|
| O-001 | Exact student census date and treatment of joiners, leavers and temporary status | Prevents billing disputes |
| O-002 | Final student-count bands and actual prices | Requires cost and market validation |
| O-003 | Monthly, termly and annual billing availability | Cash flow and customer preference |
| O-004 | What standard onboarding, import and training are included | Avoids hidden service costs |
| O-005 | Which payment providers to integrate first | Security, fees and reconciliation |
| O-006 | Guardian portal identity and verification model | Student privacy and family access |
| O-007 | Detailed retention schedule by record class | Legal and operational compliance |
| O-008 | Multi-campus hierarchy and permissions | Data and reporting architecture |
| O-009 | First repeatable go-to-market segment | Sales focus and implementation scope |
| O-010 | Full offline workflow scope and priority | Cost, safety and technical complexity |
| O-011 | Dedicated Headmaster, Bursar and Medical Staff role definitions | Separation of duties |
| O-012 | Official GES/NaCCA/WAEC exports and integrations | Must be based on current official evidence |
| O-013 | Public product naming and brand clearance | Legal and brand risk |
| O-014 | Whether alumni, transport, library, feeding and inventory are phase 2/3 priorities | Roadmap and customer demand |

---

## 20. Evidence and source hierarchy

When deciding what is true, use this order:

1. Current production behaviour and authorised customer contract, where applicable.
2. Current repository code, migrations, tests and deployment configuration.
3. Current approved internal decision records and product specifications.
4. Current official Ghana government/regulator/examination-body documentation.
5. Direct vendor documentation and live product demonstrations.
6. Reputable independent research and dated market sources.
7. Older reports, AI summaries, search snippets and informal commentary.

For every external requirement or market claim, record source URL, publisher, publication/update date, access date and exact claim supported.

A prior NotebookLM report is a research lead, not an authority. Re-check prices, features, payment fees, legal claims, official reporting formats and competitor positioning before relying on them.

---

## 21. Product success measures

Establish baselines before setting numeric targets. Candidate measures:

### Adoption and usability
- active schools and active staff;
- weekly active users by role;
- completion rate of key workflows;
- time to complete admission, attendance, exeat and fee tasks;
- support requests per school;
- onboarding time and data-import error rate.

### Operational reliability
- uptime and incident duration;
- backup success rate;
- restore-test success and measured RTO/RPO;
- API and page latency under realistic network conditions;
- failed/duplicate job rate;
- tenant-isolation/security incidents.

### Education and school operations
- attendance data completeness;
- time to publish results/report cards;
- unresolved attendance exceptions;
- student record completeness;
- guardian contact verification coverage;
- boarding roll-call completion;
- late-return case closure;
- payment reconciliation time and unmatched transaction rate.

### Commercial sustainability
- recurring revenue per school;
- revenue per enrolled student;
- gross margin after infrastructure and support;
- customer acquisition cost;
- onboarding cost;
- renewal and churn;
- messaging/payment pass-through accuracy;
- support workload per school.

Do not claim SUKORA improves learning outcomes solely because it records academic data. Educational impact requires an appropriate evaluation design.

---

## 22. Final product direction

SUKORA should become a unified, configurable school-management platform—not merely a boarding application with unrelated features added around it. The existing boarding/exeat foundation is a meaningful specialist capability and should be preserved, while the wider product grows into a dependable shared core for school administration, academics, student lifecycle, finance, guardian communication, reporting and school services.

The commercial model is now clear at the product-policy level: **one student-count subscription includes all SUKORA software modules**. Schools use the modules relevant to their operations. Third-party usage and separately scoped professional services may be charged separately and transparently. The old tier/add-on catalogue must be migrated deliberately rather than treated as the final policy.

The next implementation step is not a blind rewrite. It is a repository-wide traceability audit: map every requirement in this document to existing code, tests, partially implemented work, missing work and production prerequisites. Then prioritise stabilisation and customer-validated delivery.

**The governing rule for every future change:** preserve what works, verify what exists, build what is justified, protect student data, and never claim more than the evidence proves.
