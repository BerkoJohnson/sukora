# Task plan — Guardian SMS and mobile API parity

> **State file, not a doc.** Trust entries here over re-exploring the codebase.
> Update in place — never append a second copy of a section. One line beats a paragraph.
> Re-verify a fact only if: its line anchor no longer matches, or `git status` shows edits you didn't make.

**Updated:** 2026-11-10 · **Session:** 1 · **Branch:** staging/render-preview · **HEAD:** 28493b1

The Guardian SMS task is complete. Section 10 records implementation and
verification of school-workflow API parity; external client acceptance and
capabilities absent from this repository remain explicit product/release
boundaries, not silently claimed as complete.

## 1. Outcome
- A senior account can message the guardians of a whole **form** (day students included) or of one form inside one house from
  `/reports/sms-group/`; the House/Form selects grey out when the chosen group cannot use them; New campaign and Emergency
  broadcast are tabs instead of a long scroll; and while SMS is paused the page is read-only, the sidebar entry is greyed,
  and every send/decide POST is refused.

**Non-goals:** per-class-group or per-dormitory recipient groups; messaging guardians who are not linked to a student; SMS
broker changes; new roles or permission systems; anything about the *usage* report page.

## 2. Verified orientation
<!-- The anti-re-exploration table. Log a row the first time you read a file; later sessions read this instead of the file.
     Keep the note behavioural (what breaks/changes if touched), not a summary of the code.
     NOTE: the repo map in the steering doc says `src/api`, `src/services`, `src/models` — those do not exist here.
     Real top-level dirs are `core/`, `tenancy/`, `schoolsystem/` (settings), plus `templates/` and `static/`. -->

| Path | Anchor | Role | Status |
|---|---|---|---|
| `core/services/group_sms.py` | `L34-120` | resolver; `residency=BOARDING` is now applied only to the boarder scopes; `FORM_SCOPES`, `describe_recipient_group`, `count_unreachable_for_form` | modified |
| `core/forms.py` | `L1311-1395` | `_available_form_choices()` + `GroupSMSForm` field matrix; `EmergencySMSForm` inherits it under prefix `emergency` | modified |
| `core/models.py` | `L2461-2540` | `GroupSMSCampaign`: Scope gains `FORM`/`FORM_IN_HOUSE`, new `form` CharField(max_length=1) | modified |
| `core/views.py` | `L4527+` `group_sms_view` | per-lane form binding; actions `preview/submit/approve/reject/review/emergency_send` | modified |
| `core/test_group_sms_form_scopes.py` | whole file | 20 tests: resolver, campaign storage, field matrix | modified |
| `core/test_emergency_sms_broadcast.py` | whole file | 22 tests: break-glass service, review, page | modified |
| `templates/core/reports/group_sms.html` | whole file | compose + emergency + pending-review + reviewed tables | modified |
| `templates/base.html` | `~L307` | sidebar "Message Guardians", gated by `can_send_guardian_sms` | modified |
| `core/context_processors.py` | `~L360` | `can_send_guardian_sms`; still needs `sms_enabled` for the paused nav state | modified |

**Status:** `read` (unchanged) · `modified` (do not re-read; diff is ours) · `verified` (live-checked) · `stale` (re-read needed)

## 3. Decisions — do not relitigate
| # | Decision | Why | Revisit if |
|---|---|---|---|
| D1 | A form is the **first character** of `ClassGroup.name` (`3A1` → Form 3); choices are derived from the rows that exist, no validator and no new table | `core/services/student_progression.py` already promotes students on `name__regex=r"^[123]"`, so this is the repo's existing convention, and Form 2 appears as soon as its classes are created | The school adopts class names that do not start with the form number |
| D2 | Form scopes reach **every** active student in the form (day + boarding); `ALL_BOARDERS` and `HOUSE` keep meaning boarders only | user's words: "we can send messages to all students, day or boarders"; "Add form scopes only" | A tutor asks for day-only or boarders-only inside a form |
| D3 | Paused SMS → read-only page + greyed-but-present nav entry + refused POSTs (not a 404, not a hidden link) | user chose "Read-only page, controls blocked"; the approval and review queues must stay readable during an outage | — |
| D4 | Field matrix: ALL_BOARDERS → neither, HOUSE → house, FORM → form, FORM_IN_HOUSE → both. Irrelevant selects are disabled in the DOM **and** cleared in `clean()` | a stale value from the previous group would otherwise silently narrow who is messaged | — |
| D5 | The preview names the population (`Form 3 (all houses)`) and reports how many active students have no class group at all, so a form send cannot quietly drop them | the progression service already counts `unmatched_enrolled` for the same reason | — |

## 4. Tasks
<!-- Order = execution order. A task is only `[x]` after its Verify line has passed in this session. -->

- [x] **T1 — Form scopes: model, migration, resolver**
  - **Do:** `Scope.FORM`/`FORM_IN_HOUSE`, `form` field, conditional residency filter, `form=` kwarg on both send paths
  - **Files:** `core/models.py`, `core/migrations/0048_group_sms_form_scopes.py`, `core/services/group_sms.py`
  - **Verify:** §6 command pattern with `core.test_group_sms_form_scopes`
  - **Evidence:** `Ran 11 tests in 10.9s — OK` (RED first: `AttributeError: type object 'Scope' has no attribute 'FORM'`) — 2026-11-05

- [x] **T2 — Field matrix in the forms + view wiring + unreachable count**
  - **Do:** `form` ChoiceField fed by `_available_form_choices()`, per-scope required/cleared, `describe_recipient_group`,
    `count_unreachable_for_form`, view passes `form` through preview/submit/emergency
  - **Files:** `core/forms.py`, `core/views.py`, `core/services/group_sms.py`
  - **Verify:** `manage.py test core.test_group_sms_form_scopes core.test_emergency_sms_broadcast core.test_sms core.test_sms_opt_out --settings=shs_scratch5_settings --keepdb`
  - **Evidence:** `Ran 93 tests in 232.9s — OK` (RED first: 5 errors + 4 failures, missing `form` field) — 2026-11-05

- [x] **T3 — Disabled selects per recipient group (item 1)**
  - **Do:** in both lanes, `disabled` on House when the group is a form/all-boarders group and on Form when it is a boarder group
  - **Files:** `templates/core/reports/group_sms.html`
  - **Verify:** page test asserting the rendered selects carry `disabled` for the irrelevant field
  - **Evidence:** `core/forms.py` renders the state (`GroupSMSForm.SCOPE_FIELDS` + `data-use-scopes` + `:disabled`), so no-JS and JS agree.
    Covered by `GuardianSmsPageTests` in `core/test_group_sms_form_scopes.py`; part of `Ran 110 tests in 179.9s — OK` — 2026-11-05

- [x] **T4 — Tabs for New campaign / Emergency broadcast (item 2)**
  - **Do:** Alpine `role="tablist"` pair; the lane owning a field error opens itself; tables stay outside the tabs
  - **Files:** `templates/core/reports/group_sms.html`
  - **Verify:** page test asserting both tab labels render and an invalid emergency POST reopens the emergency tab with its error
  - **Evidence:** `active_lane` context + `smsLane: 'emergency'` asserted in `GuardianSmsPageTests`; part of `Ran 110 tests in 179.9s — OK` — 2026-11-05

- [x] **T5 — Paused SMS: route guard + greyed nav (item 3)**
  - **Do:** `sms_enabled` in `header_context`; nav entry greyed with "Paused"; `group_sms_view` read-only (banner, no compose
    controls, POSTs refused) while `SMSConfiguration.is_enabled()` is False; approve/review queues stay usable
  - **Files:** `core/context_processors.py`, `core/views.py`, `templates/base.html`, `templates/core/reports/group_sms.html`
  - **Verify:** page tests for GET-while-paused and POST-while-paused + the nav test in `core/tests.py`
  - **Evidence:** `Ran 7 tests in 24.6s — OK` for `core.test_guardian_sms_paused` (RED first: `KeyError: 'sms_enabled'` and
    `AssertionError: 1 != 0` — a campaign *could* be created while paused). The same run also caught a real bug in
    `decide_group_sms_campaign`, which re-resolved recipients without `campaign.form` and so could never approve a form
    campaign (`ValidationError: Choose a form for this recipient group.`) — fixed. Nav/header regression:
    `Ran 6 tests in 19.3s — OK` (`HouseScopedAccessTests.test_guardian_sms_nav_entry_matches_the_page_role_gate`,
    `HeaderComponentsTests`) — 2026-11-05

- [x] **T6 — Preview wording (D5) in the template**
  - **Files:** `templates/core/reports/group_sms.html`
  - **Verify:** page test asserting `Form 3 (all houses)` and the unreachable-students note appear in a form-scope preview
  - **Evidence:** asserted in `GuardianSmsPageTests` + `test_the_preview_reports_students_no_form_send_can_reach`;
    part of `Ran 110 tests in 179.9s — OK` — 2026-11-05

## 5. Baseline — pre-existing failures
<!-- Anything red before this task started. Prevents "fixing" unrelated failures and re-running doomed tests. -->

**Measured 2026-11-05, full-suite census** on the **shared working tree** (HEAD `28493b1` + ~39 uncommitted entries from
concurrent sessions, incl. `core/models.py`, `core/views.py`, `core/api/views/exeats.py`, `core/urls.py`,
`core/test_mobile_hardening.py` +68, and three **untracked** migrations `0045`–`0047`).
Logs: `%TEMP%\shs-full\{core,tenancy_website,website}.log`.

| Suite | Tests | Result | Wall time |
|---|---|---|---|
| `core` (tenancy-off settings) | 684 | **FAILED — 37 failures + 54 errors** | 54.6 min |
| `tenancy` (`tenancy_test`) | 137 | **11 problem tests** | ~12 min |
| `website` (tenancy-off settings) | 143 | **OK** | 10.4 s |
| Total | 964 | 102 problem tests | ~67 min |

### `core` — one dominant mechanism, not 91 defects
The earlier baseline entry sampled only 4 core tests; the census shows the same cause across the suite.

| Count | Terminal error | Cause |
|---|---|---|
| 37 | `ValidationError: Operational Lock: No Academic Year is currently active` | fixture creates `AcademicYear` without `is_current=True`; `save()` only deactivates *others* when the flag is set, never auto-activates |
| 17 | `ValidationError: Cannot log records against an inactive or closed academic term` | same guard, next layer (`AcademicTerm` not opened) |
| 32 | `AssertionError: 400 != 201` with body `{"code": "validation_error"}` | the guard surfacing through the API as HTTP 400 |

Source: `core/services/calendar_guard.py:15` and `:20`, enforced from `core/models.py save() → full_clean()` (e.g.
`core/models.py:1722`) and by `core/services/roll_call.py`, `core/services/sms.py`.
Worst classes: `test_advanced_reports.AdvancedReportsTests` 16, `api.tests.test_roll_call_corrections` 15,
`api.tests.test_exeats.ExeatLifecycleTests` 12, `api.tests.test_roll_call.RollCallApiTests` 11,
`api.tests.test_gate.GateVerifyTests` 11, `api.tests.test_exeats.GateMovementApiTests` 5,
`api.tests.test_dashboard.DashboardApiTests` 5. `SMSSenderBatch1Tests` (`core/test_audit_batch1.py:543`) — the two
previously-recorded core errors — are just instances of this. **Not ours; don't fix unless asked.**

Non-guard core noise: `RuntimeError: Scheduled reports require a non-console email backend` (config), a few template
content assertions (roll-call corrections nav link, `Student GRAD-001`, "Movement logging is unavailable"), and
`RuntimeError: bell broke` — a deliberate test double, **not** a defect.

### `tenancy` — matches the recorded clusters exactly (verified)
- `CreateSchoolUserCommandTests` (`tenancy/test_create_school_user.py:13`) ×8 — `setUp` dies on
  `psycopg.errors.UndefinedTable: relation "core_house" does not exist` (tenant schema not migrated for that class).
- `TenantProvisioningMigrationTests` (`tenancy/test_tenant_provisioning_integration.py:19`) — **not a provisioning
  defect**: `StopIteration` from an exhausted mocked `input()` in `tenancy/management/commands/_guided.py:71`, reached
  via `tenant_wizard.py:1064 _support_access` → `:182 _school_schema` (the wizard prompts for a tenant; the test's
  `side_effect` list is one prompt short). Second error is teardown flush noise: `cannot truncate a table referenced in
  a foreign key constraint` (`auth_permission` → `django_content_type`).
- `TenantRestoreRoundTripTests` (`tenancy/test_postgres_integration.py:284`) — `AssertionError: 0 != 1` on
  `summary["successful"]`.
- `CsrfCacheInvalidationSignalTests` (`tenancy/test_tenants.py:490`) — `AssertionError: 0 != 1` on
  `mock_invalidate.call_count`.

### `website` — GREEN. Never run it under `tenancy_test`
`manage.py test website --settings=<tenancy-off>` → `Ran 143 tests in 10.4s, OK`. Running `website` in the same command
as `tenancy` under `tenancy_test` produced **75 bogus problem tests**: `404 != 200` on `/` and `/privacy-policy/`,
`'noindex, nofollow' != 'index, follow'`, `2 queries executed, 0 expected`, and 105 cascading
`InternalError: current transaction is aborted, commands ignored until end of transaction block`. Any claim about
website health must state which settings module ran it. (`schoolsystem.settings.tenancy_test` is for `tenancy` only —
see `README.md` §13.12.)

### Still unproven: pre-existing vs foreign-edit breakage
The guard is at HEAD (`git grep "Operational Lock"` hits `HEAD:core/services/calendar_guard.py`, and that file is
unmodified in the tree), so the **mechanism** is committed. But these 91 core problems were measured with other
sessions' uncommitted edits and 3 untracked migrations applied, so the **count** is not a HEAD number. Before calling a
specific core test "pre-existing", re-run it in a throwaway worktree at HEAD.

**Treat the above as expected-red.** Never report one of these as caused by the current change without re-running it at
HEAD: `git worktree add ../shs-baseline HEAD --detach`, copy `.env` in, run with the venv python, then
`git worktree remove --force`.

## 6. Commands
- **Used for this slice (2026-11-05, guardian SMS):** scratch module `C:\RebuildEden\django\shs-scratch\shs_scratch7_settings.py`
  (private DB `test_schoolsystem_smspause`), run as
  `cd "C:/RebuildEden/django/project 1" && cmd //c "set PYTHONPATH=C:\RebuildEden\django\shs-scratch&& .venv\Scripts\python.exe manage.py test <labels> --settings=shs_scratch7_settings --noinput > C:\RebuildEden\django\shs-scratch\<name>.log 2>&1"`.
  `--noinput` is safe here only because the DB name is private.
- **Interp wrapper:** `.venv/Scripts/python.exe` cannot be exec'd directly from the Bash tool (`spawn EPERM`).
  From the repo root use `cmd //c '.venv\Scripts\python.exe manage.py test …'`. From any other cwd the space in
  `project 1` breaks cmd quoting — use the 8.3 path `C:\RebuildEden\django\PROJEC~1\.venv\Scripts\python.exe`.
  Bare `python` on PATH is a stub with no project deps — never use it.
- **Core suite:** `cmd //c ".venv\Scripts\python.exe manage.py test core --settings=schoolsystem.settings.test --noinput > C:\RebuildEden\django\project 1\suite.log 2>&1"`
- **Tenancy suite:** same, with `--settings=schoolsystem.settings.tenancy_test` (DB `test_schoolsystem_tenancy`).
- **Website suite:** `manage.py test website --settings=schoolsystem.settings.test` — **not** `tenancy_test`. That
  settings module is for the `tenancy` label alone; passing `… test tenancy website` under it fabricates ~75 failures
  (404s on `/`, `'noindex, nofollow'`, and `current transaction is aborted` cascades). See `README.md` §13.12.
- **Isolated long runs (recipe that worked 2026-11-05):** put `shs_scratch_core.py` / `shs_scratch_tenancy.py` outside
  the repo (e.g. `%TEMP%\shs-full\iso\`), each `from schoolsystem.settings.test import *` then
  `DATABASES["default"].setdefault("TEST", {})["NAME"] = "test_shs_scratch_core"`. Run with
  `export PYTHONPATH="C:/Users/COBBY/AppData/Local/Temp/shs-full/iso"` then `--settings=shs_scratch_core`. This avoids
  the shared-DB destruction below and honours `README` §13.12's local-PostgreSQL warning by pinning the
  test database name. Set the `PG*` connection variables to the local test instance; profiles no longer
  switch database credentials.
- **Single test:** `… manage.py test core.test_audit_batch1.SMSSenderBatch1Tests --settings=schoolsystem.settings.test --noinput`
- **Never** pipe test output through `tail`/`head` — the pipeline exit code replaces the suite's and a 18-error run
  reports "exit code 0". Redirect to a log, then grep it for `^(Ran|OK|FAILED|ERROR:|FAIL:)`.
- **`--parallel` is unusable for `core`** (process-local `LocMemCache` + single-row config tables race → bogus failures).
  Run serially; don't install `tblib` to work around it. Full serial `core` pass takes tens of minutes — background it.
- **Shared-DB hazard (hit 2026-11-05):** a run without `--keepdb` finds `test_schoolsystem_core` /
  `test_schoolsystem_tenancy` already present and `--noinput` destroys + rebuilds them — those are the databases the
  concurrent sessions use. Before a run, check no other session is mid-suite; to be safe, isolate via the scratch
  settings module in §7 rather than relying on `--noinput`.
- Dev server: this project's server is **not** on 8000 — `C:\RebuildEden\django\myshop` (the POS app) owns
  127.0.0.1:8000. From the repo root: `cmd //c "C:\RebuildEden\django\PROJEC~1\.venv\Scripts\python.exe
  manage.py runserver 127.0.0.1:8001"`, then use a tenant host, not the loopback one:
  `http://atebubu-shs.localhost:8001/` / `http://amanten-shs.localhost:8001/` (both tenants carry
  `advanced_reports: true`; browsing the loopback host lands on `public`, where `core` tables do not exist and
  every feature check fails). Only the Celery worker runs by default, so a blank-looking UI usually means
  "the server isn't this project".
- Migration: `cmd //c "C:\RebuildEden\django\PROJEC~1\.venv\Scripts\python.exe manage.py migrateschema
  --settings=schoolsystem.settings.development"` (verified command name — `migrate_schemas` does **not** exist
  here; Django suggests `migrateschema`). Use `-s <schema_name>` to target one tenant schema. Local dev has
  `TENANCY_ENABLED=True` on `django_pgschemas`, so `core` tables live per tenant schema (`amanten_shs`,
  `atebubu_shs`); plain `migrate` would not cover them. Verified 2026-11-05: both tenant schemas already carry
  0046/0047.
- Read-only live render (no login, no writes): activate a tenant with
  `django_pgschemas.schema.activate(Tenant.objects.get(schema_name=…))`, then call the view with a
  `RequestFactory` request whose `user`/`session`/`_messages` are attached. `connection.set_schema()` does not
  exist in this stack.

## 7. Invariants & constraints
<!-- Rules that must survive the whole task; the things a fresh context would otherwise violate. -->
- **This working tree is shared with other agent sessions** (and a foreign worktree is registered against the repo).
  Uncommitted edits in `core/views.py`, `core/tests.py`, `pyproject.toml`, `uv.lock` may not be yours.
- **Never `git stash` / `clean` / `reset` / `checkout` to get a tidy tree** — use a throwaway worktree for baselines (§5).
- **Don't commit unprompted**; when asked, stage specific paths — never `git add -A`.
- Re-check `git status` before and after editing a hot file; a whole-file `Write` can clobber another session's edits.
- Test DBs are shared (`test_schoolsystem_core` via `--keepdb`) — a concurrent run can flush tables mid-suite and hand
  you phantom failures. Isolate with a scratch settings module **outside the repo** on `PYTHONPATH`, don't drop the DB.
- No CDN icon fonts or SVG sprite; icons are inline SVG, so reuse an existing glyph before adding one.

## 8. Open questions / blockers
- None open. (The former "Q1 blocking T3" was the leading-digit class-name assumption; confirmed against
  `core/services/student_progression.py`, recorded as D1, and shipped.)

## 9. Handoff
- **Done:** all four requested items. Form scopes (T1/T2), per-scope disabled selects (T3), the two compose lanes as
  tabs (T4), paused-SMS read-only page + refused POSTs + greyed nav (T5), preview wording (T6).
  Last green measurements 2026-11-05: `Ran 110 tests in 179.9s — OK`
  (`core.test_guardian_sms_paused core.test_group_sms_form_scopes core.test_emergency_sms_broadcast core.test_sms
  core.test_sms_opt_out`), `Ran 6 tests in 19.3s — OK` for the nav/header regression, `Ran 7 tests in 24.6s — OK`
  for the paused slice alone.
- **Next:** nothing in this plan. Uncommitted work still needs a commit decision from the user (the tree is shared —
  see §7), and the tenant schemas need `0048_group_sms_form_scopes` applied via `migrateschema` before browsing the
  page live at `http://atebubu-shs.localhost:8001/`.
- **Deliberately skipped:** forms beyond the digits already present in class names (the form list is read off
  `ClassGroup.name`, so opening Form 2/4 needs no code); a 404 for the paused page (approved as read-only instead);
  day-scope sends for the two legacy boarders-only scopes (D2).
- **Watch out:** `GroupSMSForm` is now the single source of truth for which field belongs to which recipient group —
  `SCOPE_FIELDS` drives both `clean()` clearing *and* the rendered `data-use-scopes` / `:disabled` attributes, so
  adding a scope means one dict entry, not a template edit. `decide_group_sms_campaign` must be handed
  `campaign.form`; without it every form campaign fails to approve, and only a test that actually approves one
  catches that.

## 10. Planned task — update, improve, and complete the school API

**Status:** in progress.
**Working document:** [`docs/API_CONTRACT_GAP_ANALYSIS.md`](docs/API_CONTRACT_GAP_ANALYSIS.md).
**API contract:** [`docs/API.md`](docs/API.md).

### 10.1 Outcome and boundaries

- Make the authenticated, tenant-bound `/api/v1/` interface sufficient for
  every **approved school operational workflow** needed by the staff mobile
  client, with documented behavior and web/API business-rule parity.
- The API is a supported interface to shared services and policies, not a
  second implementation of business logic. Preserve current roles,
  house-scoping, tenant isolation, feature gates, audit behavior, and workflow
  invariants.
- Do not equate complete workflow coverage with an endpoint for every HTML
  page. Classify HTMX/presentation-only routes separately from reusable
  operations and JSON-capable reads/writes.
- Exclude Django Admin, vendor marketing site, deployment/operator commands,
  and a platform-operator API for tenant provisioning/billing/backups unless
  separately approved. Keep platform APIs separate from tenant staff APIs.
- Push delivery, signed QR/pass tokens, asynchronous exports, and expanded
  student-card lifecycle metadata are optional, decision-gated work—not
  assumed requirements.
- **Do not overwrite this completed Guardian SMS plan.** Keep API tasks and
  their evidence in this section and the linked API gap analysis.

### 10.2 Baseline already present

The API is mounted at `/api/v1/` and already includes authentication and
onboarding, metadata/reference data, dashboard, student reads and allocation,
exeat actions, gate verify/depart/return, roll call and corrections, push
device registration, notifications, reports/exports, audit events, and SMS
campaigns. These are starting points to verify—not proof that every associated
web workflow is covered or behaviorally equivalent.

The gap analysis records report-filter decisions, no push sender, no mobile
gate-duty assignment routes, and optional card/token/export questions. The
API already calls `can_log_gate_check()` for departure/return; do not duplicate
that policy. V1 verification remains role/feature-gated without requiring an
active duty assignment. Recheck relevant implementation and tests before
treating older findings as current; do not duplicate already implemented
routes or correction workflows.

**Implementation progress (2026-11-10):** API routes were added for scoped
conduct list/detail/create, dispute list/detail/create/decision, student
registration/edit, roster-import preview/commit, and student progression
preview/confirmation. These reuse existing
forms/services, include audit/idempotency and upload validation, and are
documented in `docs/API.md`. Gate-duty assignment create/list/cancel and
house-scoped late-return list/detail/resolution now reuse existing models and
resolution services. Dormitory capacity exception list/create now reuse the
existing form and model validation, record the approver and audit event, and
support idempotent creation. Focused conduct/dispute tests passed (8), and
scheduled report subscription list/create/update/reactivate/deactivate now
reuses the web form and scheduler, limits records and delivery to the
authenticated staff member, and respects `REPORT_ROLES` and `advanced_reports`.
The report subscription API plus existing web/service tests passed (12).
Admin-only SMS opt-out list/record/revoke endpoints now reuse the existing form
and service while returning only phone suffixes. The API plus opt-out web/service
regressions passed (25); a missing phone-number field on the web form was also
rendered so its existing manual entry and validation path works.
Admin-only configuration endpoints now cover operational settings, SMS state,
school identity, academic activation, and a fixed allowlist of reference/config
entity CRUD with existing-form validation, audit attribution, and protected
deletion. The focused API/entity tests, multipart logo-clear regression, and
existing SMS switch guards passed (19). Django checks, migration drift check,
Python compilation, and `git diff --check` passed.
The existing boarding KPI, demographics, and SMS usage report services are now
also exposed through role/feature-gated, house-scoped API routes. The combined
configuration/entity/report API suite and SMS permission guards passed (28),
and five existing report-service/web scope regressions passed. Django checks,
migration drift check, Python compilation, and `git diff --check` passed.
Public guardian consent now has a non-cacheable JSON preview/answer endpoint
that applies the existing token, feature, and per-IP rate-limit rules. Roll-call
session voiding and absence-follow-up resolution are exposed through the API,
including retained evidence, audit, house scope, and confirmed-absence conduct
creation. The combined guardian/roll-call/report API and existing web
regressions passed (42).
Public student-pass status and movement-concern reporting now have JSON
endpoints sharing the existing pass-state query and report form. The status
response excludes student identity, and public requests enforce the
`student_id_cards` feature, expiry checks, non-cacheable/noindex headers, and
per-IP POST throttling. Seven API tests and 14 existing student-card web tests
passed together (21 total); the web test fixture was updated to create its
required active academic calendar. API inventory, tenant-enabled verification,
and client acceptance remain open.
Admin-only student ID batch exports now have JSON create, status, and private
download endpoints, reusing the existing background generator and storage.
The API enforces the requesting-admin boundary, feature/role gates, expiry,
idempotency, and queue-failure reporting. The combined student registry,
export, public-pass, and card-web regression run passed all 70 tests.
focused roster-import tests passed (6). Student progression preview/confirm
tests passed (4); student registration/edit and gate API coverage passed in a
52-test full student/gate run, followed by a focused duplicate-identifier edit
test. One unrelated web progression regression failed:
`core.test_student_progression.StudentProgressionTests.test_shs3_students_are_completed_after_year_end_only_once`
did not find the completed student in the registry. A prior API/web run also
reported an inactive-term fixture error in
`core.tests.ConductViewTests.test_conduct_register_period_filter_scopes_records_and_stats`.
`manage.py check`, `makemigrations --check --dry-run`, `compileall`, and
`git diff --check` passed. All 12 focused operational API tests (gate duty,
late returns, and capacity exceptions) and four existing capacity-exception
web regression tests passed against an isolated PostgreSQL test database.
`manage.py check`, `makemigrations --check --dry-run`, Python compilation of
the operational and scheduled-report API files, and `git diff --check` passed.
The unrelated web progression regression follow-up remains open; the API
route-family inventory is now documented in the gap analysis.

**Implementation progress (2026-11-10):** added exeat bulk approval and
post-hoc review queue/decision routes, a gate-terminal overview, admin/senior
housing occupancy, role-scoped global search, boarding-KPI export, and the
roster CSV template. These now appear in `docs/API.md` and the gap analysis.
The combined 54-test API run found a gate overview queryset alias conflict;
the projection now selects its existing field directly. The overview test now
records a movement under the authenticated Gate Officer, matching the web
terminal's personal-history scope. All 14 gate API tests then passed with the
isolated test database.

**Implementation progress (2026-11-10):** closed the remaining route-comparison
gaps by adding the administrator-only configuration audit report and completing
SMS form/form-in-house campaign scopes, non-mutating recipient preview,
paused-send guards, and emergency send/second-person review API routes. These
reuse `get_configuration_audit()`, `GroupSMSForm`/`EmergencySMSForm`, and the
existing group-SMS services. The API contract and gap analysis now document the
routes and the `core/urls.py` route-family disposition. The 15-test mobile
operations API suite passed; final focused audit/SMS tests (5) and the campaign
administrator-permission test passed after the final behavior changes.
`manage.py check`, `makemigrations --check --dry-run`, Python compilation, and
`git diff --check` passed. The full API and tenant-isolation suites are verified
below; mobile-client acceptance, representative-data performance, and approval
of optional infrastructure exclusions remain open.

**Verification completion (2026-11-10):** the entire `core.api.tests` package
passed (257 tests) on an isolated PostgreSQL test database. The tenancy-enabled
`tenancy.test_api_isolation` suite passed (3 tests) on a separate isolated
database, including two-schema token/origin/logout isolation. The Django
system check and migration drift check passed; no API test failures remain.
Actual client acceptance, representative production-scale performance, and
separately approved infrastructure outside the existing school workflows are
not covered by local server tests.

### 10.3 Tasks and dependencies

Tasks are ordered by dependency. A task is complete only after its acceptance
checks pass and evidence is recorded. Do not start a feature slice before the
coverage inventory and affected product/security decisions are clear.

- [ ] **A — Inventory and baseline coverage**
  - **Do:** Compare `core/urls.py` with `core/api/urls.py`; classify each
    school-facing web route as shared operation/read, API-covered workflow,
    HTML-only presentation, operator/platform, obsolete, or unresolved.
    Trace each in-scope workflow through views, forms, services, models,
    permissions, features, side effects, and API tests.
  - **Check candidate gaps:** student registration/import/promotion; conduct;
    disputes; guardian exeat decisions; configuration/settings; and any
    remaining report/demographics workflows.
  - **Reconfirm implemented slices:** gate duty, late-return follow-up,
    capacity exceptions, scheduled report subscriptions, and SMS opt-out;
    compare each against its web workflow and retain its focused tests.
  - **Files:** `core/urls.py`, `core/api/urls.py`, `core/api/views/`,
    `core/api/tests/`, `docs/API.md`,
    `docs/API_CONTRACT_GAP_ANALYSIS.md`.
  - **Accept when:** every school route has an evidence-backed disposition;
    each required workflow is marked `implemented`, `partial`, `missing`, or
    `excluded`; missing work is prioritized with an owner and focused test
    target.

- [ ] **B — Confirm product scope and blocking policy decisions**
  - **Do:** Confirm the first-client target, approved staff roles/workflows,
    and whether “complete” means staff-mobile workflow parity or additional
    third-party integrations. Resolve D2–D6 from the gap analysis only
    for features that are accepted into scope: report filters, QR/pass token
    lifecycle, push provider/SLA, card metadata, audit retention/immutability,
    and gate-duty requirements for verification.
  - **Accept when:** decisions are recorded in the API contract or an
    architecture decision record; deferred capabilities have explicit
    exclusions; no schema or provider design is based on an unstated
    assumption.
  - **Dependency:** A may proceed independently; B gates only the affected
    feature slices.

- [ ] **C — Close authorization and workflow-parity gaps**
  - **Do:** Compare API and web authorization and transitions for role,
    house, tenant, feature entitlement, active-calendar, state, and
    approver rules. Retain the existing gate-duty enforcement and v1
    verification policy. Ensure caller-supplied identity cannot
    replace token-derived actor/requester/reviewer identity. Reuse shared
    service/policy logic; make sensitive mutations atomic and idempotent
    where retries could duplicate effects.
  - **Verify:** Cross-role, cross-house, feature-disabled, and cross-tenant
    tests; positive/negative gate-duty cases; audit and notification effects;
    invalid-state and idempotent replay behavior. Check sensitive reads are
    scoped before serialization.
  - **Accept when:** API cannot widen the corresponding web permission or
    tenant boundary; shared transitions preserve web behavior; regressions
    are covered by focused tests.
  - **Dependency:** A; B for gate-specific policy.

- [ ] **D — Implement approved missing workflow slices**
  - **Do:** Implement only the missing rows in A and accepted by B, one
    bounded feature slice at a time. Priority order:
    1. Student lifecycle: registration/edit, roster import preview/commit,
       progression preview/confirmation, and required lifecycle actions.
    2. Conduct incidents and disputes: scoped list/detail/create and
       authorized review/resolution transitions.
    3. Exeat/guardian workflows: complete the approved request/review/
       confirmation/consent lifecycle without leaking decision secrets.
    4. Operations: gate-duty assignments, late-return resolution, and
       capacity exceptions where needed by the client.
    5. Configuration: explicitly authorized reference/settings operations;
       no arbitrary model CRUD.
    6. Reports and messaging: accepted demographics/scheduled report,
       filter, export, SMS campaign, paused-SMS, and opt-out workflows.
  - **For each slice:** specify methods, payloads, response schema, role and
    scope matrix, feature key, validation, state machine, errors, idempotency,
    audit/notification effects, and migration/rollback needs before editing.
    Validate uploads, size/type limits, and spreadsheet safety for import
    paths.
  - **Accept each slice when:** focused tests cover success, validation,
    permission/scope denial, invalid transitions, replay/concurrency where
    relevant, side effects, and tenant isolation; existing web tests for
    shared behavior remain green.
  - **Dependency:** A and C; B only for decisions that affect the slice.

- [ ] **E — Implement optional infrastructure only if approved**
  - **Do:** Separately design and implement push outbox/provider/retries,
    signed or expiring pass tokens, card issuance/reissue metadata, or
    asynchronous export jobs only when approved in B and operational
    prerequisites are available.
  - **Accept when:** design includes migration/backfill/rollback, tenant
    credential or data boundaries, retention, failure/retry behavior, and
    client contract; feature-specific tests pass. Otherwise record as
    explicitly deferred rather than presenting registration or metadata as
    delivered functionality.
  - **Dependency:** B and relevant infrastructure/credentials; independent
    of unrelated D slices.

- [ ] **F — Keep and validate the contract**
  - **Do:** Update `docs/API.md` in every endpoint change. Document methods,
    auth, roles, scoping, entitlements, filters/order, pagination, errors,
    idempotency, uploads, side effects, and known limitations. Decide whether
    to maintain OpenAPI based on existing client/tooling needs; do not add a
    generator dependency without approval.
  - **Verify:** Contract examples match actual API responses and tests;
    unknown `/api/` paths return JSON; versioned behavior is not silently
    broken.
  - **Accept when:** a client can implement every accepted workflow from the
    docs without relying on undocumented behavior.
  - **Dependency:** update continuously with C–E; final check follows D.

- [ ] **G — Tenant-aware client and release verification**
  - **Do:** Run focused API tests and relevant web regressions; then API suites
    with tenancy disabled and enabled; exercise the actual client against a
    tenant test environment for login/refresh/revocation, permissions,
    workflows, retries, uploads, and offline behavior where applicable.
    Check pagination/performance on representative data and feature-disabled
    behavior. Record deployment and rollback instructions for migrations.
  - **Test DB caution:** Follow §6–7. Use a uniquely named scratch PostgreSQL
    test database/settings module outside the repository; do not run
    destructive test setup against shared `test_schoolsystem_core` or
    `test_schoolsystem_tenancy`. Run the narrowest selectors first and do not
    use `--parallel` for core.
  - **Accept when:** every matrix row is client-verified or explicitly
    excluded with approval; authorization, tenant-isolation, relevant web
    regressions, and API contract checks pass; no accepted workflow depends
    on undocumented API behavior.
  - **Dependency:** C–F for all accepted feature slices.

### 10.4 Completion definition

The API is complete for the agreed system scope—not necessarily for every
screen—when every approved school operational workflow in the coverage matrix
is implemented and client-verified, or explicitly excluded by product-owner
decision; there are no known critical API/web authorization or business-rule
divergences; tenant isolation is tested; and `docs/API.md` matches the shipped
contract. Platform-operator, vendor website, and deferred optional
infrastructure remain outside that claim.
