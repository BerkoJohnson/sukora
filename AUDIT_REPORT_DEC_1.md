# Comprehensive Read-Only Technical Audit Report

**Repository:** `C:/RebuildEden/django/project 1` (SHS Boarding, Dormitory, Exeat, Gate, Timetabling & Multi-School Management Platform)  
**Audit Date:** December 1, 2026  
**Audit Scope:** Full read-only source-code inspection across all 15 requested areas (`schoolsystem/`, `tenancy/`, `core/`, `core/api/`, `website/`, `templates/`, `static/`, CI/CD, and deployment configurations).  
**Companion Remediation Guide:** [AUDIT_REPORT_DEC_1_FIXES.md](file:///C:/RebuildEden/django/project%201/AUDIT_REPORT_DEC_1_FIXES.md) (contains exact `file:line:column` anchors and full drop-in fixes for every single finding and gap listed below).  
**Workspace Integrity:** Audit conducted strictly read-only. Only this report and its companion fixes guide were created; no existing source files were altered, no migrations or database-mutating commands were run, and no secrets, `.env` files, database dumps, or student PII were inspected or exposed.

---

## 1. Executive Summary

### Architectural Overview
The project is a multi-module Django 6 (`django-pgschemas`) platform combining:
- **Multi-School Schema Isolation (`tenancy/`):** PostgreSQL schema-per-school tenancy (`School`, `Domain`, `SchoolSubscription`, `SupportAccessGrant`), verified-host routing (`VerifiedDomainRoutingMiddleware`), plan entitlements, and schema backup/restore tooling.
- **Core Boarding, Safeguarding & Operations (`core/`):** 65 models spanning Houses, Dormitories, Rooms, Students, Guardians, Exeat Passes, Guardian Online/Phone Consent, Gate Movements, Manual Reconciliations, Late-Return Escalations, Roll-Call Musters, Post-Closure Corrections, Sick-Bay Visits, Formal Disputes, Disciplinary Records, Hubtel/SMSOnlineGH SMS, and Meta WhatsApp Cloud API integration.
- **Academic, Timetabling & Classroom Module ([core/timetable_views.py](file:///C:/RebuildEden/django/project%201/core/timetable_views.py), [core/teacher_views.py](file:///C:/RebuildEden/django/project%201/core/teacher_views.py), [core/services/timetable.py](file:///C:/RebuildEden/django/project%201/core/services/timetable.py), [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py)):** Dynamic yearly bell schedules, DSATUR/Kempe-chain hybrid genetic timetable solver (`GeneticTimetableGeneratorV2`), HOD subject-teacher allocations, Form Master daily registers, lesson attendance, and WASSCE SBA/Exam continuous assessment.
- **Mobile Staff API (`core/api/`):** Token-authenticated (`APIAccessToken` SHA-256 bearer tokens, cookie-free CSRF-immune design), explicit serializer allowlists ([core/api/serializers.py](file:///C:/RebuildEden/django/project%201/core/api/serializers.py)), and idempotency keys (`@idempotent`).
- **Public Marketing Website (`website/`):** Database-free public schema site with lead intake and separate Tailwind bundle ([tailwind.site.config.js](file:///C:/RebuildEden/django/project%201/tailwind.site.config.js)).

### Audit Summary Counts

| Severity | Confirmed Defects | Potential Risks | Total Distinct Findings | Missing Functionality Gaps |
| :--- | :---: | :---: | :---: | :---: |
| **CRITICAL** | 2 | 0 | **2** | — |
| **HIGH** | 12 | 2 | **14** | — |
| **MEDIUM** | 21 | 1 | **22** | — |
| **LOW** | 5 | 1 | **6** | — |
| **Total** | **40** | **4** | **44** (+ `FB-01` cross-ref = **45** findings) | **5 (`GAP-01`–`GAP-05`)** |

> *Note on ID Mapping:* All **44** distinct findings (`AUD-01`–`AUD-16`, `FB-02`–`FB-06`, `SEC-01`–`SEC-06`, `MOD-01`–`MOD-17`), plus `FB-01` (cross-referencing `AUD-13`) and all **5** missing functionality gaps (`GAP-01`–`GAP-05`, where `GAP-03` expands `MOD-10` and `GAP-05` expands `AUD-12`), yield **50 indexed remediation sections** in [AUDIT_REPORT_DEC_1_FIXES.md](file:///C:/RebuildEden/django/project%201/AUDIT_REPORT_DEC_1_FIXES.md).

### Key Strengths Verified in Code
- **Strong Tenant & API Foundations:** Tenant-scoped cache keys ([schoolsystem/cache.py](file:///C:/RebuildEden/django/project%201/schoolsystem/cache.py#L26-L36)), bearer-only API auth that ignores session cookies ([core/api/base.py](file:///C:/RebuildEden/django/project%201/core/api/base.py#L188-L192)), explicit serializer allowlists ([core/api/serializers.py](file:///C:/RebuildEden/django/project%201/core/api/serializers.py#L1-L5)), and `SELECT ... FOR UPDATE` row locking on gate movements, roll-call closures, late-return incidents, and guardian consent tokens.
- **Zero Template URL/Autoescape Regressions:** Static analysis across all 148 HTML templates confirmed **0 broken `{% url %}` names** and **0 unsafe `|safe` / `{% autoescape off %}` usages**.

### Top Systemic Problem Themes
1. **Role & Jurisdiction Leaks on Secondary Entrypoints:** Print views ([core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L11560-L11637)), global omni-search ([core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5914-L5944)), teacher exeat visibility ([core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L395-L401)), stale `HouseMaster` role computation ([core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L968-L976)), and mobile gate verification ([core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L396-L509)) bypass the strict house/class scoping enforced on primary views.
2. **Incomplete `ExeatReconciliation` (`STUDENT_OUT`) Integration:** While web dashboards and `record_gate_return` handle manually reconciled passes, the WhatsApp parent bot ([core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L842-L852)), mobile gate scanner/return serializer ([core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L84-L90)), and mobile dashboard ([core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L86-L96)) either misreport reconciled off-campus students as "On Campus", block return scans, or crash with HTTP 500.
3. **HTMX v4 Upgrade Event Mismatch:** The project upgraded `htmx.min.js` to **HTMX 4** (which emits colon-separated `htmx:after:swap`, `htmx:before:request`, `htmx:response:error`), leaving **5 custom JS modules** listening to dead HTMX v1/v2 camelCase events (`htmx:afterSwap`, `htmx:afterRequest`, `htmx:responseError`, `htmx:afterSettle`).
4. **Shared-Device Offline Caching of Student PII:** The PWA service worker ([core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L12043-L12101)) and `localStorage` draft/offline queues ([static/js/form_drafts.js](file:///C:/RebuildEden/django/project%201/static/js/form_drafts.js#L2-L5), [static/js/roll_call_offline.js](file:///C:/RebuildEden/django/project%201/static/js/roll_call_offline.js#L7)) persist sensitive student/guardian/visitor PII across user logouts on shared school terminals.

---

## 2. Critical and High-Severity Findings

### AUD-01 — Unprotected Roll-Call Print Sheet Exposes Full Boarding Rosters to Any Logged-In User
- **Classification:** Confirmed Defect | **Severity:** **CRITICAL**
- **Location:** [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L11559-L11637) (`roll_call_print_sheet_view`), [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L222-L245) (`get_house_scope`), [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L961-L973) (`_WORKSPACE_URL_ROUTE_MAP`)
- **Problem & Consequences:** `roll_call_print_sheet_view` is decorated only with `@login_required` — it omits both `@role_required(*ROLL_CALL_ROLES)` and `@tenant_feature_required("roll_call")`. Inside the view, `get_house_scope(request.user)` returns `None` for every non-house role (`GATE_OFFICER`, `TEACHER`, `FORM_MASTER`, `HOD`, `COUNSELLOR`, `MEDICAL`, and even `StaffRole.UNASSIGNED`). Consequently, `if not is_admin and house_scope and target_house.pk != house_scope.pk:` (`L11579`) evaluates to `False`, allowing **any authenticated account of any role** (and House Tutors restricted to one dormitory) to pass `?house=<uuid>` and download the complete A4 dormitory, room, bed number, and active-exeat roster for every boarding house in the school, even when the `roll_call` subscription feature is disabled (and fails to pass `"dormitory_id"` filtering for `HOUSE_TUTOR`). *(Note: `"roll_call_print_sheet"` is already present at `core/permissions.py:L963`, but `roll_call_print_sheet_view` itself lacks `@role_required`, `@tenant_feature_required`, and dormitory scoping.)*
- **Recommended Correction:** Add `@role_required(*ROLL_CALL_ROLES)` and `@tenant_feature_required("roll_call")` to `roll_call_print_sheet_view`, enforce dormitory scoping via `filter_queryset_by_roll_call_dormitory(request.user, students, "dormitory_id")`, and ensure explicit denial when an unauthorized non-house user has `house_scope is None`.

---

### AUD-02 — WhatsApp Parent Bot Misreports Reconciled Off-Campus Students as "On Campus" & Mobile Gate Return Crashes (HTTP 500)
- **Classification:** Confirmed Defect (Child Safeguarding & Runtime Crash) | **Severity:** **CRITICAL**
- **Location:**
  1. [core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L806-L888) (`_build_student_status_reply`)
  2. [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L73-L113) (`_gate_flags`), [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L140-L152) (`_active_exeat`), [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L537-L543) (`_movement_data`), [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L588-L628) (`record_return`)
- **Problem & Consequences:**
  1. **False Child-Location Assurance to Parents:** `_build_student_status_reply` only `select_related("movement")` (`L815`) and never inspects `exeat.reconciliation`. When a student leaves campus without a gate scan and the Housemaster reconciles the pass as `ExeatReconciliation.Outcome.STUDENT_OUT` (`actual_return=None`), `approved_waiting` matches (`L842–L852`) and the WhatsApp bot tells the parent: *"On Campus — Approved Exeat (...) awaiting gate departure"* while their child is physically off campus (and potentially overdue).
  2. **Mobile Gate Scanner Blocks Return & Crashes on `POST /api/v1/gate/return/`:** `_active_exeat` (`gate.py:L145–L149`) omits `Q(reconciliation__outcome="student_out", reconciliation__actual_return__isnull=True)`, returning `None` once `expected_return` passes. `_gate_flags` (`L84–L90`) sets `can_return=False` because it checks `movement.actual_departure` only. Worse, if `POST /api/v1/gate/return/` is called with `exeat_id`, `record_gate_return` returns an `ExeatReconciliation` object (`L613`), and `_movement_data(movement)` (`L542`) sets `"return_recorded_by": getattr(movement, "return_recorded_by", "")` — which on `ExeatReconciliation` is a **`User` model FK instance**, crashing `JsonResponse` with `TypeError: Object of type User is not JSON serializable` (HTTP 500) *after* committing the DB return and queuing SMS.
- **Recommended Correction:**
  - In `_build_student_status_reply`, `select_related("movement", "reconciliation")` and include `getattr(item, "reconciliation", None)` with `outcome == ExeatReconciliation.Outcome.STUDENT_OUT` and `actual_return is None` in `departed_exeat` while excluding reconciled passes (`STUDENT_OUT` / `RETURNED` / `UNUSED`) from `approved_waiting`.
  - In `core/api/views/gate.py`, update `_active_exeat` and `_gate_flags` to treat `reconciliation.outcome == "student_out" and reconciliation.actual_return is None` as `can_return = True`, and in `_movement_data` serialize `User` instances via `user.get_full_name() or user.get_username()`.

---

### AUD-03 — `GET /api/v1/students/?has_active_exeat=true` Crashes with HTTP 500 `FieldError` & Strips Eager Loading (Severe N+1)
- **Classification:** Confirmed Defect | **Severity:** **HIGH**
- **Location:** [core/api/views/students.py](file:///C:/RebuildEden/django/project%201/core/api/views/students.py#L92-L119) (`_student_queryset`, `_scoped_student_base`, `_scoped_students`), [core/api/views/students.py](file:///C:/RebuildEden/django/project%201/core/api/views/students.py#L151-L155) (`_apply_filters`), [core/api/views/students.py](file:///C:/RebuildEden/django/project%201/core/api/views/students.py#L813-L821) (`student_search`), [core/api/serializers.py](file:///C:/RebuildEden/django/project%201/core/api/serializers.py#L141-L167) (`student_summary`)
- **Problem & Consequences:** `_student_queryset()` (`L92–L105`) carefully defines `.select_related("programme", "house", "dormitory", "room", "class_group", "guardian", "secondary_guardian")` and `.annotate(_has_active_exeat=Exists(...))`. However, `_scoped_students(user)` (`L117–L118`) returns `_scoped_student_base(user).filter(pk__in=_student_queryset().values("pk"))`. Because the outer queryset is `Student.objects.all()`, **all `select_related` joins and the `_has_active_exeat` annotation are discarded**:
  1. Passing `?has_active_exeat=true` or `false` (`L153–L155`) raises an unhandled `django.core.exceptions.FieldError: Cannot resolve keyword '_has_active_exeat' into field` (**HTTP 500**).
  2. Every `GET /api/v1/students/` page of 50 students executes **~300 N+1 queries** (`house`, `dormitory`, `room`, `class_group`, plus `student.exeats.filter(is_active=True).exists()` at `serializers.py:L144`).
- **Recommended Correction:** Refactor `_scoped_student_base(user, queryset=None)` to accept `_student_queryset()` directly as its base queryset instead of wrapping it in `.filter(pk__in=...)`.

---

### AUD-04 — School-Wide Teacher Exeat Exposure, Unscoped Teacher Confirmations & Dual-Hat Form Master Lockout
- **Classification:** Confirmed Security & Privacy Defect | **Severity:** **HIGH**
- **Location:** [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L382-L418) (`filter_exeats_for_user`), [core/services/exeat_workflow.py](file:///C:/RebuildEden/django/project%201/core/services/exeat_workflow.py#L63-L125) (`decide_exeat_confirmation`), [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L190-L200) (`_apply_filters`)
- **Problem & Consequences:**
  1. **Cross-Class Privacy & Authorization Bypass:** In `filter_exeats_for_user` (`L397–L401`), any user with `profile.is_teaching_staff` receives `queryset.filter(Q(created_by=user) | Q(confirmations__confirmation_type="teacher")).distinct()`. Neither `filter_exeats_for_user` nor `decide_exeat_confirmation` (`exeat_workflow.py:L97–L101`) checks whether `actor` teaches `exeat.student`'s `class_group` (`TeacherClassification`) or is their Form Master. Any teacher in the school can read confidential medical/family exeat reasons and confirm or decline `"teacher"` confirmations for **any student school-wide**.
  2. **Dual-Hat Form Master Exclusion:** At `permissions.py:L395–L396`, `if profile.role == StaffRole.FORM_MASTER: return queryset.filter(created_by=user)` executes *before* `if profile.is_teaching_staff:`, blocking Form Masters who also teach (`is_teacher=True`) from viewing or acting on teacher confirmations, and preventing Form Masters from seeing passes for students in their assigned form class unless they personally created the pass.
- **Recommended Correction:** Scope `"teacher"` confirmations in both `filter_exeats_for_user` and `decide_exeat_confirmation` to `TeacherClassification` / `FormMasterAssignment` matching `exeat.student.class_group_id` in the active `AcademicYear`, combine `FORM_MASTER` + `is_teaching_staff` conditions rather than early-returning, and scope `pending_confirmations` in `core/api/views/exeats.py` accordingly.

---

### AUD-05 — Student Roster CSV Import Crashes on Graduated IDs, Duplicates Unnormalized Guardians, and Creates Non-Expiring QR Tokens
- **Classification:** Confirmed Defect | **Severity:** **HIGH**
- **Location:** [core/services/student_import.py](file:///C:/RebuildEden/django/project%201/core/services/student_import.py#L449-L470), [core/services/student_import.py](file:///C:/RebuildEden/django/project%201/core/services/student_import.py#L693-L738), [core/services/student_import.py](file:///C:/RebuildEden/django/project%201/core/services/student_import.py#L1122-L1175), [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L1715-L1799) (`Student.save`)
- **Problem & Consequences:**
  1. **`ActiveStudentManager` Blind Spot -> `IntegrityError` Batch Failure:** `existing_admission_numbers` and `existing_index_numbers` (`L449–L456`) query `Student.objects` (`ActiveStudentManager`, which excludes `COMPLETED` students), whereas PostgreSQL `UNIQUE` constraints on `admission_no` and `index_number` apply across all rows (`Student.all_objects`). Importing a CSV containing a graduated student's ID passes `validate_student_roster` (`is_valid=True`) and crashes `commit_student_roster` (`L1169`) with an `IntegrityError`.
  2. **Guardian Phone Normalization Bypass:** CSV guardian phones like `0244123456` match `Guardian.phone_regex` (`^\+?[0-9]{9,15}$`) without calling `normalize_phone_number()`. Lookups against E.164 DB rows (`+233244123456`) miss existing guardians, and `Guardian.objects.bulk_create()` (`L1145`) bypasses `Guardian.save()`, inserting unnormalized duplicate guardians that subsequently break WhatsApp/opt-out exact matching.
  3. **Non-Expiring Public QR Tokens & Stale Sidebar Cache:** Newly created students — both via `Student.objects.bulk_create()` (`student_import.py:L1169`) and `Student.save()` (`models.py:L1715–L1799`) — leave `public_token_expires_at = None` (only `rotate_public_token` sets an expiry), directly contradicting [production.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/production.py#L39-L43) which requires finite QR token TTLs in production. `bulk_create` also skips invalidating `sidebar_houses:{schema}`.
- **Recommended Correction:** Query `Student.all_objects` for uniqueness checks in `student_import.py`; normalize all CSV guardian phone numbers via `normalize_phone_number()` prior to lookup and `bulk_create`; populate `public_token_expires_at = default_public_token_expiry()` in `Student.save()` on creation and in `student_import.py`; and call `invalidate_header_context_cache()` after `commit_student_roster`.

---

### AUD-06 — Staff Account Creation, API Edits, and Password Reset Bypass `AUTH_PASSWORD_VALIDATORS` & Keep Compromised Bearer Tokens Alive
- **Classification:** Confirmed Security Defect | **Severity:** **HIGH**
- **Location:** [core/forms.py](file:///C:/RebuildEden/django/project%201/core/forms.py#L2502-L2649) (`StaffAccountForm`), [core/api/views/configuration.py](file:///C:/RebuildEden/django/project%201/core/api/views/configuration.py#L726-L771) (`staff_account_detail`), [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L9396-L9460) (`staff_password_reset_confirm_view`)
- **Problem & Consequences:**
  1. `StaffAccountForm` never invokes `django.contrib.auth.password_validation.validate_password()`.
  2. Worse, in `PATCH /api/v1/configuration/staff/<user_id>/` (`configuration.py:L726, L769–L770`), `StaffAccountForm(..., is_edit=True)` pops the `password` field (`forms.py:L2526`), and the API view reads `raw_password = str(payload.get("password") or "")` directly from raw JSON and calls `user.set_password(raw_password)` with **zero validation** (accepting `"1"` or `"password"`).
  3. `staff_password_reset_confirm_view` (`views.py:L9429–L9441`) only checks `len(new_password) < 8`, lacks `@never_cache` and `@sensitive_post_parameters`, has no rate limiting, and **neither password reset nor API password change revokes active `APIAccessToken` rows** (unlike `change_password` in `core/api/views/auth.py`).
- **Recommended Correction:** Run `validate_password(password, user=user)` in `StaffAccountForm.clean_password()`, `configuration.py:staff_account_detail`, and `staff_password_reset_confirm_view`; revoke active `APIAccessToken`s whenever a user's password is changed or reset; and add `@never_cache` + `@sensitive_post_parameters("new_password", "confirm_password")` to `staff_password_reset_confirm_view`.

---

### AUD-07 — `PATCH /api/v1/configuration/staff/<id>/` Silently Drops Academic Fields & Wipes HOD / Form Master Duties
- **Classification:** Confirmed Defect | **Severity:** **HIGH**
- **Location:** [core/api/views/configuration.py](file:///C:/RebuildEden/django/project%201/core/api/views/configuration.py#L442-L449) (`_STAFF_ACCOUNT_FIELDS`), [core/api/views/configuration.py](file:///C:/RebuildEden/django/project%201/core/api/views/configuration.py#L727-L806) (`staff_account_detail`), [core/services/staff_account.py](file:///C:/RebuildEden/django/project%201/core/services/staff_account.py#L39-L120) (`sync_staff_account_lifecycle`)
- **Problem & Consequences:** `_STAFF_ACCOUNT_FIELDS` accepts `department`, `headed_departments`, and `form_master_classes`, and `_staff_account_form` validates them into `data`. However, `staff_account_detail` (`L792–L806`) never passes `department`, `department_provided`, `headed_departments`, or `form_master_classes` to `sync_staff_account_lifecycle()`, and `form_payload` (`L727–L754`) omits them on partial `PATCH` requests. Even worse, when `duties_submitted = profile_created or data["role"] != profile.role` (`L802–L804`) is `True` (e.g., promoting a teacher to `HOD` or `FORM_MASTER` via API), `sync_staff_account_lifecycle` executes with `duties_submitted=True` and `headed_departments=None` / `form_master_classes=None`, **wiping existing `Department.head` and `FormMasterAssignment` records** and returning `200 OK` while ignoring the submitted assignments.
- **Recommended Correction:** Pre-populate `department`, `headed_departments`, and `form_master_classes` in `form_payload` for `PATCH`, and pass `department=data.get("department")`, `department_provided="department" in payload`, `headed_departments=data.get("headed_departments")`, and `form_master_classes=data.get("form_master_classes")` to `sync_staff_account_lifecycle()`.

---

### AUD-08 — Stale `HouseMaster` Relation Grants Boarding & Exeat Authority to `UNASSIGNED` or Reassigned Staff
- **Classification:** Confirmed Security / Authorization Defect | **Severity:** **HIGH**
- **Location:** [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L936-L976) (`UserProfile._compute_roles`), [core/admin.py](file:///C:/RebuildEden/django/project%201/core/admin.py#L134-L176) (`UserProfileAdmin`)
- **Problem & Consequences:** `UserProfile._compute_roles()` (`L968–L976`) unconditionally adds `StaffRole.SENIOR_HOUSEMASTER` or `StaffRole.HOUSEMASTER` to `profile.roles` whenever `getattr(self.user, "housemaster", None)` exists — **without checking `self.role not in _NON_TEACHING_ROLE_VALUES` / `StaffRole.UNASSIGNED`** (unlike `is_hod` and `is_teacher` right above it on `L944–L960`!). If an administrator changes a user's `UserProfile.role` to `UNASSIGNED`, `GATE_OFFICER`, `MEDICAL`, or `COUNSELLOR` via Django Admin (`UserProfileAdmin` does not delete `HouseMaster`), the user retains full `HOUSEMASTER` / `SENIOR_HOUSEMASTER` permissions across web views, mobile API capabilities, student records, and exeat approvals.
- **Recommended Correction:** Guard `HouseMaster` role derivation in `UserProfile._compute_roles()` so it only applies when `self.role not in {StaffRole.UNASSIGNED, StaffRole.GATE_OFFICER, StaffRole.MEDICAL, StaffRole.COUNSELLOR}`, and invoke `sync_staff_account_lifecycle()` from `UserProfileAdmin.save_model()`.

---

### AUD-09 — Shared-Device PII Leakage via PWA Service Worker Offline Cache & Unscoped `localStorage` Drafts/Queues
- **Classification:** Confirmed Security & Privacy Defect | **Severity:** **HIGH**
- **Location:** [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L12025-L12106) (`pwa_service_worker_view`), [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L11972-L12021) (`pwa_manifest_view`), [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5814-L5823) (`logout_view`), [static/js/form_drafts.js](file:///C:/RebuildEden/django/project%201/static/js/form_drafts.js#L2-L5), [static/js/roll_call_offline.js](file:///C:/RebuildEden/django/project%201/static/js/roll_call_offline.js#L7)
- **Problem & Consequences:**
  1. `pwa_service_worker_view` caches authenticated HTML responses for `/operations/roll-call/print-sheet/`, `/operations/gate/print-sheet/`, and `/operations/gate/visitors/print/` (containing full student rosters, bed locations, guardian phone numbers, and visitor ID/phone numbers) in browser Cache Storage (`shs-boarding-pwa-v2`).
  2. `form_drafts.js` auto-restores unsaved form inputs from `localStorage["dirty-form-draft:<path>"]` without scoping by user ID or tenant host, and `roll_call_offline.js` queues attendance mutations under global `localStorage["eden_roll_call_offline_queue"]`.
  3. `logout_view` clears only the Django server session — never clearing Cache Storage or `localStorage`. On shared gate kiosks or staff-room computers, a subsequent user (or unauthenticated browser user inspecting offline pages/forms) inherits cached rosters and confidential form drafts. Additionally, `pwa_manifest_view` sets `Cache-Control: public, max-age=3600` without `Vary: Host`, risking cross-tenant manifest caching behind shared proxies.
- **Recommended Correction:** Emit `Clear-Site-Data: "cache", "storage"` on `logout_view` (paired with explicit client-side cache cleanup if unsupported), prefix `localStorage` keys in `form_drafts.js` and `roll_call_offline.js` with `${location.host}:${userScope}:`, and set `Vary: Host` + `Cache-Control: private, max-age=3600` on `pwa_manifest_view`.

---

### AUD-10 — Approved Group Campaigns Never Dispatch WhatsApp Notices (Misplaced Call Inside Reject Branch)
- **Classification:** Confirmed Defect | **Severity:** **HIGH**
- **Location:** [core/services/group_sms.py](file:///C:/RebuildEden/django/project%201/core/services/group_sms.py#L236-L330) (`decide_group_sms_campaign`)
- **Problem & Consequences:** Inside `decide_group_sms_campaign`, `enqueue_group_campaign_whatsapp(campaign)` (`L262`) is placed inside the `if not approve:` (**rejection**) branch — where `campaign.status` was just set to `REJECTED`, causing `enqueue_group_campaign_whatsapp` (`whatsapp.py`) to immediately no-op — and is **completely missing** from the `approve=True` branch (`L275–L330`). Consequently, standard maker-checker approved `GroupSMSCampaign` broadcasts **never send WhatsApp notifications** to opted-in parents.
- **Recommended Correction:** Remove `enqueue_group_campaign_whatsapp(campaign)` from the `if not approve:` block (`L260–L262`) and call it after `campaign.save(...)` inside the approval path (around `L315`, after `status=GroupSMSCampaign.Status.APPROVED` is saved).

---

### AUD-11 — HODs, Academic Heads, and Non-Superuser Admins Locked Out of Viewing Subject Gradebooks (`403 PermissionDenied`)
- **Classification:** Confirmed Defect | **Severity:** **HIGH**
- **Location:** [core/teacher_views.py](file:///C:/RebuildEden/django/project%201/core/teacher_views.py#L1861-L1956) (`subject_assessment_view`)
- **Problem & Consequences:** `subject_assessment_view` (`L1863`) first rejects anyone failing `can_access_teaching_workspace(request.user)` (blocking dedicated `ACADEMIC_HEAD` and non-superuser `ADMIN` accounts), and then at `L1878–L1894` checks `is_assigned_teacher` (`TeacherClassification.objects.filter(..., teacher=profile, ...).exists()`) and immediately raises `PermissionDenied` on `GET`! This makes the lock-control logic at `L1902` (`can_lock = can_lock_subject_assessment(...)`) and the `if not is_assigned_teacher:` POST guard at `L1953` **unreachable dead code** for HODs, Academic Heads, and non-superuser Admins — they cannot open any teacher's SBA/Exam gradebook to review marks before locking it.
- **Recommended Correction:** Allow `can_lock_subject_assessment(request.user, subject)` (HOD of `subject.department`, `ACADEMIC_HEAD`, and `ADMIN`) and the class's Form Master (read-only) to `GET` `subject_assessment_view`, keeping mark-mutation POST actions restricted to `is_assigned_teacher` (`L1953`) and `toggle_lock` restricted to `can_lock` (`L1930`).

---

### AUD-12 — Synchronous Genetic Timetable Solver Inside HTTP Request Risks Worker Timeouts (502/504)
- **Classification:** Confirmed Scalability / Availability Defect | **Severity:** **HIGH** *(also tracked in [GAP-05](#gap-05))*
- **Location:** [core/timetable_views.py](file:///C:/RebuildEden/django/project%201/core/timetable_views.py#L294-L330) (`timetable_generate_view`), [core/services/timetable.py](file:///C:/RebuildEden/django/project%201/core/services/timetable.py#L3007-L3203) (`GeneticTimetableGeneratorV2._generate_claimed`), [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py)
- **Problem & Consequences:** `POST /timetable/generate/` runs `GeneticTimetableGeneratorV2.generate()` (`population_size=24`, `generations=50`, `max_repair_iterations=120`, heavy `copy.deepcopy` per chromosome) synchronously inside the Gunicorn web request. Even though `_generate_claimed` already implements `progress_callback` hooks, no Celery task or polling endpoint exists in `core/tasks.py`. For multi-stream SHS cohorts (30–60 classes), generation easily exceeds Gunicorn's 30-second worker timeout, killing the worker mid-transaction (`SIGABRT` / HTTP 502) and leaving `TimeTable.status` stuck or unfinished.
- **Recommended Correction:** Offload `GeneticTimetableGeneratorV2.generate()` to a tenant-aware Celery task when `BACKGROUND_JOBS_ENABLED=True`, store `progress_callback` percentages in tenant cache, and poll status via HTMX on `core/timetable/dashboard.html`.

---

### AUD-13 — Five Frontend JS Modules Broken by HTMX v4 Event-Name Upgrade (`htmx:camelCase` vs `htmx:colon:case`)
- **Classification:** Confirmed Frontend/Backend Integration Defect | **Severity:** **HIGH** *(also tracked as [FB-01](#3-frontend--backend-inconsistencies))*
- **Location:**
  1. [static/js/action_feedback.js](file:///C:/RebuildEden/django/project%201/static/js/action_feedback.js#L68-L73) (`htmx:afterRequest`, `htmx:responseError`)
  2. [static/js/gate_scanner.js](file:///C:/RebuildEden/django/project%201/static/js/gate_scanner.js#L212-L220) (`htmx:afterSwap`)
  3. [static/js/page_loading_indicator.js](file:///C:/RebuildEden/django/project%201/static/js/page_loading_indicator.js#L31-L38) (`htmx:beforeRequest`, `htmx:afterRequest`)
  4. [static/js/exeat_approvals.js](file:///C:/RebuildEden/django/project%201/static/js/exeat_approvals.js#L20) (`htmx:afterSettle`)
  5. [static/js/client_telemetry.js](file:///C:/RebuildEden/django/project%201/static/js/client_telemetry.js#L141-L153) (`htmx:responseError`, `evt.detail.pathInfo`)
- **Problem & Consequences:** Verification against bundled [static/js/htmx.min.js](file:///C:/RebuildEden/django/project%201/static/js/htmx.min.js) confirmed it is **HTMX 4**, which emits colon-delimited events (`htmx:before:request`, `htmx:after:request`, `htmx:after:swap`, `htmx:after:settle`, `htmx:response:error`) and **never emits** camelCase HTMX v1/v2 event names. Practical consequences:
  - `action_feedback.js`: Any HTMX `form[data-lock-submit]` permanently locks its submit buttons disabled after completion or error.
  - `gate_scanner.js`: Kiosk barcode/QR auto-refocus of `#gate-scan-input` after scanning a student pass never triggers.
  - `page_loading_indicator.js`: Top progress bar never activates on HTMX requests.
  - `exeat_approvals.js`: Bulk-approve button state is not updated after HTMX swaps.
  - `client_telemetry.js`: Zero HTMX 4xx/5xx errors are ever captured or reported.
- **Recommended Correction:** Register HTMX 4 colon-case event listeners (`htmx:before:request`, `htmx:after:request`, `htmx:after:swap`, `htmx:after:settle`, `htmx:response:error` reading `evt.detail.ctx`) alongside legacy camelCase aliases (as already done in [static/js/modal_controller.js](file:///C:/RebuildEden/django/project%201/static/js/modal_controller.js#L432-L433)).

---

### AUD-14 — Unhandled Exceptions in Mobile SMS Campaign & Roll-Call Filter Endpoints Cause HTTP 500s
- **Classification:** Confirmed Defect | **Severity:** **HIGH**
- **Location:**
  1. [core/api/views/sms.py](file:///C:/RebuildEden/django/project%201/core/api/views/sms.py#L242-L265) (`review_emergency_campaign`) & [core/api/views/sms.py](file:///C:/RebuildEden/django/project%201/core/api/views/sms.py#L274-L291) (`decide_campaign`)
  2. [core/api/views/roll_call.py](file:///C:/RebuildEden/django/project%201/core/api/views/roll_call.py#L237-L239) (`sessions`)
- **Problem & Consequences:**
  1. `decide_emergency_sms_review` and `decide_group_sms_campaign` raise `GroupSMSCampaign.DoesNotExist` (unknown `campaign_id`) and `ValueError` (maker-checker violation when creator tries to approve/review their own campaign, missing note, invalid outcome, or already decided). `core/api/views/sms.py` catches neither, returning **HTTP 500** instead of `404 NotFound` / `409 Conflict` / `400 APIError`.
  2. `GET /api/v1/roll-calls/?house_id=invalid` (`roll_call.py:L237–L239`) passes unvalidated `house_id` to `.filter(house_id=house_id)`, raising an unhandled Django `ValidationError` (**HTTP 500**).
- **Recommended Correction:** Catch `GroupSMSCampaign.DoesNotExist` -> `NotFound` and `ValueError` -> `Conflict` in `core/api/views/sms.py`, and validate `house_id` via `_uuid_filter(request, "house_id")` in `core/api/views/roll_call.py`.

---

### AUD-15 — WhatsApp Webhook Single-Callback Limitation in Multi-Tenant Mode & Synchronous Graph API Blocking
- **Classification:** Potential Risk (Confirmed Architectural Defect for Multi-Tenant WhatsApp) | **Severity:** **HIGH**
- **Location:** [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L10021-L10058) (`whatsapp_webhook_view`), [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L465), [schoolsystem/urls_public.py](file:///C:/RebuildEden/django/project%201/schoolsystem/urls_public.py), [core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L948-L1035)
- **Problem & Consequences:**
  1. Meta's WhatsApp Cloud API configures a single webhook URL per Meta App. `webhooks/whatsapp/` is mounted only in tenant `core/urls.py` (not `schoolsystem/urls_public.py`) and never switches PostgreSQL schemas using `metadata.phone_number_id` across tenants.
  2. `whatsapp_webhook_view` calls `process_webhook_messages(payload)` synchronously inside the HTTP request (`L10056`), executing blocking outbound `urlopen(..., timeout=15)` requests to `graph.facebook.com` before returning `200 EVENT_RECEIVED`. Slow Graph API responses cause Meta webhook timeouts and duplicate delivery retries.
- **Recommended Correction:** Expose a public-schema webhook endpoint that maps `entry[].changes[].value.metadata.phone_number_id` to the owning tenant schema, and enqueue inbound webhook payloads to Celery after HMAC signature verification.

---

### AUD-16 — Standard Alpine.js Build (`eval`) & Inline `style=` Attributes Will Break UI If CSP Is Enforced
- **Classification:** Potential Risk (Confirmed CSP Enforcement Blocker) | **Severity:** **HIGH**
- **Location:** [static/js/alpine.min.js](file:///C:/RebuildEden/django/project%201/static/js/alpine.min.js), [schoolsystem/security.py](file:///C:/RebuildEden/django/project%201/schoolsystem/security.py#L6-L28) (`ContentSecurityPolicyReportOnlyMiddleware`), [schoolsystem/settings/production.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/production.py#L116-L120), [templates/base.html](file:///C:/RebuildEden/django/project%201/templates/base.html#L17-L80)
- **Problem & Consequences:** `ContentSecurityPolicyReportOnlyMiddleware` prepares a report-only CSP with nonces. However, `static/js/alpine.min.js` uses `new Function` / `AsyncFunction` (`eval`), **20** `<script>` tags across `templates/` omit `nonce="{{ request.csp_nonce }}"`, and **24** non-email UI `style="..."` attributes (**40** total across `templates/` including HTML email templates) exist (nonces do not permit element `style=` attributes). Removing `'unsafe-eval'` and `'unsafe-inline'` and switching `Content-Security-Policy-Report-Only` to `Content-Security-Policy` will immediately break every Alpine component (navigation, modals, gate QR camera, pagination) and strip inline styles. Meanwhile, keeping it permanently `Report-Only` with `'unsafe-eval'` / `'unsafe-inline'` provides zero active XSS mitigation in production.
- **Recommended Correction:** Migrate to `@alpinejs/csp` (registering `Alpine.data(...)` components instead of inline JS expressions in HTML), replace inline UI `style=` attributes with Tailwind/CSS custom property classes, add `nonce="{{ request.csp_nonce }}"` to all 20 `<script>` tags, and add a configurable `CSP_ENFORCE` toggle in `schoolsystem/security.py` + `production.py`.

---

## 3. Frontend / Backend Inconsistencies

| ID | Severity | Type | Exact File Paths & Lines | Problem & Practical Consequence | Specific Correction |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **FB-01** | **HIGH** | Confirmed Defect | [static/js/htmx.min.js](file:///C:/RebuildEden/django/project%201/static/js/htmx.min.js), [static/js/action_feedback.js](file:///C:/RebuildEden/django/project%201/static/js/action_feedback.js#L68-L73), [static/js/gate_scanner.js](file:///C:/RebuildEden/django/project%201/static/js/gate_scanner.js#L212-L220), [static/js/page_loading_indicator.js](file:///C:/RebuildEden/django/project%201/static/js/page_loading_indicator.js#L31-L38), [static/js/exeat_approvals.js](file:///C:/RebuildEden/django/project%201/static/js/exeat_approvals.js#L20), [static/js/client_telemetry.js](file:///C:/RebuildEden/django/project%201/static/js/client_telemetry.js#L141-L153) | *(See AUD-13)* Frontend JS listens to HTMX v2 camelCase events (`htmx:afterSwap`, `htmx:afterRequest`, `htmx:responseError`, `htmx:afterSettle`, `htmx:beforeRequest`), whereas bundled HTMX 4 only fires colon-case events. | Bind HTMX 4 colon-case events (`htmx:after:swap`, `htmx:before:request`, `htmx:after:request`, `htmx:after:settle`, `htmx:response:error`). |
| **FB-02** | **MEDIUM** | Confirmed Defect | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5902-L5944) (`global_search_view`) & [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L6210-L6252) vs [templates/components/search_results.html](file:///C:/RebuildEden/django/project%201/templates/components/search_results.html#L81-L162) & [templates/components/search_results.html](file:///C:/RebuildEden/django/project%201/templates/components/search_results.html#L210) | `global_search_view` initializes `teacher_results = []` (`L5902`), never populates it, and passes `"teacher_students": teacher_results` (`L6252`). Consequently, the entire 82-line teacher pass-check & "Report absence" card UI in `search_results.html:L81–L162` is dead code. Also, `search_results.html:L210` accesses `student.programme.short_name`, which does not exist on `Programme` (`code` is the field name). Additionally, `views.py:L6210` titles the admin shortcut `"Platform Administration"` while legacy search expectations reference `"Django Administration"`. | Populate `teacher_results = lookup_teacher_students(request.user, query, include_passes=feature_enabled("exeat_gate"), limit=5)` and set `students = []` for classroom-scoped searchers; replace `student.programme.short_name` with `student.programme.code`. |
| **FB-03** | **MEDIUM** | Confirmed Defect | [core/middleware.py](file:///C:/RebuildEden/django/project%201/core/middleware.py#L43-L54) (`ActiveWorkspaceMiddleware`) & [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L440-L445) (`role_required`) | When an HTMX partial request (`HX-Request: true` without `HX-Boosted`) hits a route outside the user's active workspace or role, both middlewares return a standard HTTP `302` redirect to `core:dashboard`. Browser `fetch` follows the 302 and HTMX swaps the **entire full-page dashboard HTML** inside a small partial target (e.g., modal, table row, or search dropdown). | When `request.headers.get("HX-Request") == "true"` and `request.headers.get("HX-Boosted") != "true"`, return `HttpResponse(status=204, headers={"HX-Redirect": reverse("core:dashboard")})`. |
| **FB-04** | **MEDIUM** | Confirmed Defect | [schoolsystem/urls_public.py](file:///C:/RebuildEden/django/project%201/schoolsystem/urls_public.py#L24) vs [tenancy/middleware.py](file:///C:/RebuildEden/django/project%201/tenancy/middleware.py#L58-L60) & [tenancy/middleware.py](file:///C:/RebuildEden/django/project%201/tenancy/middleware.py#L147-L157) | `urls_public.py` mounts `/api/v1/telemetry/client-error/` for the public website, but `VerifiedDomainRoutingMiddleware.PUBLIC_API_PATHS` only allowlists `/api/v1/public/schools` and returns HTTP `404 tenant_not_found` for all other `/api/*` requests on public hosts when `TENANCY_ENABLED=True`. | Add `"/api/v1/telemetry/client-error"` and `"/api/v1/telemetry/client-error/"` to `PUBLIC_API_PATHS` in `tenancy/middleware.py`. |
| **FB-05** | **MEDIUM** | Confirmed Defect | [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L86-L96) & [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L141-L156) vs [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L151-L165) | Mobile `GET /api/v1/dashboard/` counts `on_pass` and `overdue` using `ExeatMovement` only (omitting `ExeatReconciliation(outcome=STUDENT_OUT)`), so Web and Mobile dashboards show different off-campus/overdue student counts. It also scopes `roll_call` by `house` instead of `filter_queryset_by_roll_call_dormitory()`, exposing `latest_session` IDs to dormitory-scoped tutors that 404 when opened at `/api/v1/roll-calls/<id>/`. | Include `ExeatReconciliation(outcome=STUDENT_OUT, actual_return__isnull=True)` in `dashboard.py` and apply `filter_queryset_by_roll_call_dormitory(user, sessions)`. |
| **FB-06** | **LOW** | Confirmed Defect | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L9310-L9313) (`roll_call_staff_assignments_view`) | Uncommitted working-tree edit passes raw `request.GET.get("edit")` to `get_object_or_404(staff_accounts, pk=edit_id)` (`User.pk` is an integer `AutoField`), raising an unhandled `ValueError` (HTTP 500) on non-integer `?edit=abc`. | Validate `edit_id.isdigit()` (or catch `(ValueError, TypeError)` and raise `Http404`). |

---

## 4. Security and Data-Isolation Findings

### Multi-School (Tenant) Isolation Assessment
- **Schema Isolation:** PostgreSQL schema routing (`VerifiedDomainRoutingMiddleware` + `django-pgschemas`) and tenant-prefixed cache keys (`make_tenant_cache_key` in [schoolsystem/cache.py](file:///C:/RebuildEden/django/project%201/schoolsystem/cache.py#L26-L36)) properly isolate database rows and Redis keys per school.
- **Media Storage Isolation:** `TenantScopedFileSystemStorage` and `TenantScopedS3Storage` ([core/storage.py](file:///C:/RebuildEden/django/project%201/core/storage.py#L40-L155)) enforce per-schema path prefixes and block path traversal (`..`).

### Additional Security, Role-Isolation & Privacy Findings

#### SEC-01 — `global_search_view` Leaks School-Wide Student Records to `UNASSIGNED`, `COUNSELLOR`, `MEDICAL`, `GATE_OFFICER`, and Unassigned House Staff
- **Classification:** Confirmed Security / Data-Scoping Defect | **Severity:** **MEDIUM**
- **Location:** [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5887-L5944) (`global_search_view`)
- **Problem & Consequences:** `student_results` starts from `Student.objects.filter(...)` school-wide (`L5914`). Classroom filtering (`L5921–L5941`) only runs for `TEACHER`, `FORM_MASTER`, `HOD`, or classroom workspaces, and house filtering (`L5942–L5943`) only runs `if house_scope is not None:`. Consequently:
  1. A `HOUSEMASTER` or `HOUSE_TUTOR` with **no house/dormitory assigned yet** (`house_scope is None`) bypasses `L5942` and receives **school-wide student matches** (whereas `filter_queryset_by_house` returns `.none()`).
  2. `StaffRole.UNASSIGNED`, `COUNSELLOR`, and `MEDICAL` receive school-wide student search matches despite having `can_view_student_records = False`.
- **Recommended Correction:** Default `student_results` to `Student.objects.none()` and explicitly grant scoped querysets only to `is_admin_search`, `house_scope is not None`, `GATE_OFFICER` (active boarders/students), or `can_submit_classroom_conduct(request.user)`.

---

#### SEC-02 — Mobile Gate `verify` Endpoint Exposes Full Private `exeat_detail` Across All Houses & Skips `GateScanLog`
- **Classification:** Confirmed Privacy & Audit Defect | **Severity:** **MEDIUM**
- **Location:** [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L395-L509) (`verify`), [core/api/serializers.py](file:///C:/RebuildEden/django/project%201/core/api/serializers.py#L248-L288) (`exeat_detail`)
- **Problem & Consequences:** `POST /api/v1/gate/verify/` is open to all `GATE_ROLES` (which includes `HOUSEMASTER`). Unlike `GET /api/v1/gate/overview/` (`L189`), `verify()` never applies `get_gate_house_scope(user)`, allowing a single-house Housemaster to query any student's admission number or pass number across other houses and receive `exeat_detail` (including private medical/family `reason`, `destination`, and `approval_remarks` — data that gate officers do not need beyond pass validity). It also never calls `log_gate_scan()`, bypassing `GateScanLog` audit trails and repeat-scan detection.
- **Recommended Correction:** Apply `get_gate_house_scope(request.api_user)` in `verify()`, use a gate-minimal pass serializer for `GATE_OFFICER` that omits confidential `reason` text, and record scans via `log_gate_scan()`.

---

#### SEC-03 — Web `@role_required` Ignores Disabled `academic_features` Entitlement on Shared Routes
- **Classification:** Confirmed Authorization Defect | **Severity:** **MEDIUM**
- **Location:** [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L421-L446) (`role_required`) vs [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L174-L193) (`has_entitled_role`)
- **Problem & Consequences:** Mobile API endpoints call `has_entitled_role()`, which strips `ACADEMIC_ENTITLEMENT_ROLES` (`ACADEMIC_HEAD`, `HOD`, `FORM_MASTER`, `TEACHER`) when a school's subscription has `academic_features=False`. Web `@role_required` calls `profile.has_role(*allowed_roles)` directly without checking `academic_features`, allowing `ACADEMIC_HEAD`, `FORM_MASTER`, and `TEACHER` accounts to access shared web routes (`/students/`, `/conduct/`, `/exeats/`, `/exeats/new/`) on boarding-only subscriptions.
- **Recommended Correction:** Replace `profile.has_role(*allowed_roles)` inside `role_required` (`permissions.py:L437`) with `has_entitled_role(request.user, *allowed_roles)`.

---

#### SEC-04 — Spoofable `X-Forwarded-For` Rate-Limit Bypass on Telemetry Email Endpoint & Rigid `TRUSTED_PROXY_COUNT >= 1`
- **Classification:** Confirmed Security Defect | **Severity:** **MEDIUM**
- **Location:** [core/api/views/telemetry.py](file:///C:/RebuildEden/django/project%201/core/api/views/telemetry.py#L47-L52) (`_get_client_ip`), [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L287), [core/throttling.py](file:///C:/RebuildEden/django/project%201/core/throttling.py#L38)
- **Problem & Consequences:** `telemetry.py:_get_client_ip` reads `x_forwarded_for.split(",")[0].strip()` (the leftmost, attacker-controlled `X-Forwarded-For` header) rather than `core.throttling.client_ip(request)`. Unauthenticated callers can rotate fake `X-Forwarded-For` IPs and unique error messages to bypass the 5/IP/hour cap up to the global hourly ceiling, spamming `ADMINS` via `mail_admins()`. Separately, `TRUSTED_PROXY_COUNT = max(1, ...)` in `base.py:L287` and `throttling.py:L38` prevents configuring `TRUSTED_PROXY_COUNT=0` on direct non-proxied deployments.
- **Recommended Correction:** Replace `_get_client_ip` in `telemetry.py` with `core.throttling.client_ip`, and change `max(1, ...)` to `max(0, ...)` in `base.py` and `throttling.py` (with `REMOTE_ADDR` returned immediately when `trusted == 0`).

---

#### SEC-05 — Spreadsheet Formula Injection on Report Filter Metadata & Missing `DataExportLog` on Conduct CSV Export
- **Classification:** Confirmed Security & Compliance Defect | **Severity:** **MEDIUM**
- **Location:** [core/services/report_export.py](file:///C:/RebuildEden/django/project%201/core/services/report_export.py#L237-L265) (`export_report_response`), [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L4629-L4704) (`conduct_export_view`)
- **Problem & Consequences:** `export_report_response` sanitizes row cells via `_safe_csv_value` / `_xlsx_value`, but writes `filters.items()` `value` raw into CSV (`L240`) and XLSX (`L257, L263–L264, L269`). Any user-supplied filter string starting with `=`, `+`, `-`, or `@` is written as an executable spreadsheet formula. Additionally, `conduct_export_view` (`views.py:L4692`) writes an `AuditEvent` row directly without creating a `DataExportLog` record (unlike `export_report_response` at `L323`), leaving bulk disciplinary CSV downloads absent from the `DataExportLog` compliance register.
- **Recommended Correction:** Wrap filter values, titles, and headers in `_safe_csv_value()` / `_xlsx_value()` in `report_export.py`, and log `DataExportLog.objects.create(...)` in `conduct_export_view`.

---

#### SEC-06 — Incomplete WhatsApp `STOP` Opt-Out Across Duplicate Guardian Rows & Separate SMS Opt-Out Register
- **Classification:** Confirmed Privacy / Compliance Defect | **Severity:** **MEDIUM**
- **Location:** [core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L1000-L1005) (`_route_inbound_message`)
- **Problem & Consequences:** When a parent replies `STOP` on WhatsApp, `_route_inbound_message` updates `whatsapp_opt_in=False` only on the single `guardian` returned by `match_guardian_and_active_students()`. Because `Guardian.phone_number` is not unique in `core/models.py` (siblings or CSV imports can create multiple `Guardian` records with the same phone, or phone may sit on `alt_phone_number`), other `Guardian` rows with the same E.164 number remain `whatsapp_opt_in=True` and continue receiving WhatsApp messages.
- **Recommended Correction:** Update **all** matching `Guardian` rows (`Guardian.objects.filter(Q(phone_number__in=variants) | Q(alt_phone_number__in=variants)).update(whatsapp_opt_in=False, whatsapp_consent_updated_at=timezone.now(), updated_at=timezone.now())`).

---

## 5. Module-by-Module Findings

### Area 1 & 12: Project Architecture, Django Settings, Logging, CI & Deployment
1. **MOD-01 [MEDIUM — Confirmed Defect] Duplicate `SERVER_EMAIL` & Silenced `INFO`/`WARNING` Application Logs** — [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L405), [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L673), [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L712-L721):
   - `SERVER_EMAIL` is defined at `L405` (with `DEFAULT_FROM_EMAIL` fallback) and overwritten at `L673` (`os.getenv("SERVER_EMAIL", "server-error@localhost").strip()`, which evaluates to `""` if `SERVER_EMAIL=` is blank in `.env`).
   - Loggers `"core"` and `"tenancy"` hardcode `"level": "ERROR"` (`L714, L719`) instead of `LOG_LEVEL`, dropping all operational `INFO` and security `WARNING` logs (including throttled login warnings, webhook warnings, and backup skip logs) across all environments.
   - *Fix:* Remove the duplicate `SERVER_EMAIL` at `L673`, and set `"level": LOG_LEVEL` on `"core"` and `"tenancy"` loggers while relying on `"level": "ERROR"` on the `mail_admins` handler (`L698`).
2. **MOD-02 [MEDIUM — Confirmed Defect] CI Production Check Step Fails & Skips `website` / `schoolsystem` Tests** — [.github/workflows/tenant-postgres-integration.yml](file:///C:/RebuildEden/django/project%201/.github/workflows/tenant-postgres-integration.yml#L118-L138), [schoolsystem/settings/production.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/production.py#L48-L59):
   - The GitHub Actions step `Check production security configuration` runs `manage.py check --deploy --settings=schoolsystem.settings.production` without `CACHE_BACKEND`, `CACHE_LOCATION`, or `EMAIL_BACKEND`, causing `production.py` to immediately raise `ImproperlyConfigured` before Django's check framework runs. The workflow also runs `core` only, skipping `tenancy`, `website`, and `schoolsystem` tests.
   - *Fix:* Provide dummy Redis `CACHE_BACKEND`/`CACHE_LOCATION` and SMTP `EMAIL_BACKEND` env vars in the CI step, and add `tenancy`, `website`, and `schoolsystem` to the test command.
3. **MOD-03 [LOW — Confirmed Defect] `asgi.py` Diverges from `wsgi.py` / `manage.py` Settings Selection** — [schoolsystem/asgi.py](file:///C:/RebuildEden/django/project%201/schoolsystem/asgi.py#L14-L18) vs [schoolsystem/settings/runtime.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/runtime.py#L11-L26):
   - `asgi.py` still infers settings from `os.getenv("PORT")` directly instead of calling `select_settings()` from `schoolsystem.settings.runtime` (which checks `RENDER` and `ENVIRONMENT` too).
   - *Fix:* Call `select_settings()` in `schoolsystem/asgi.py` identically to `wsgi.py`.
4. **MOD-04 [MEDIUM — Potential Risk] Automated Backups Are a Silent No-Op in Single-School Mode (`TENANCY_ENABLED=False`)** — [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py#L819-L839) (`backup_active_tenants`):
   - When `TENANCY_ENABLED=False` (the default single-school deployment mode), `backup_active_tenants` logs an `INFO` message (which is itself silenced by `"level": "ERROR"`!) and returns `{"backed_up": 0}` without backing up the `public` database.
   - *Fix:* Back up the default `public` schema via `tenant_backup` (`schema="public"`) when `TENANCY_ENABLED=False` (wrapping errors & notifying admins uniformly), so single-tenant deployments receive automated checkpoints identically to multi-tenant deployments.
5. **MOD-05 [LOW — Confirmed Unused Code] Orphaned Root `sms_utils.py`** — [sms_utils.py](file:///C:/RebuildEden/django/project%201/sms_utils.py#L1-L42):
   - Legacy synchronous helper with zero imports anywhere in the codebase (superseded by `core/services/sms.py`). Remove (or emit a `DeprecationWarning` if any external script imports it) to avoid accidental use.

---

### Area 2 & 8: Database Models, Constraints, Migrations & People Management
1. **MOD-06 [MEDIUM — Confirmed Defect] Duplicate `FormMasterAssignment.delete()` Overwrites Fallback Logic** — [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L6432-L6465):
   - `FormMasterAssignment` defines `def delete(self, *args, **kwargs):` twice (`L6432–L6452` and `L6454–L6465`). Python silently overwrites the first definition (which restored `class_group.form_master` to another active assignment) with the second (which unconditionally sets `class_group.form_master = None`).
   - *Fix:* Delete the duplicate second `delete()` method (`L6454–L6465`) and scope the fallback lookup in the first method to `academic_year__is_current=True`.
2. **MOD-07 [MEDIUM — Confirmed Defect] `create_school_user` Management Command Supports Only Half of `StaffRole` Choices & Breaks `HOUSE_TUTOR` Setup** — [tenancy/management/commands/create_school_user.py](file:///C:/RebuildEden/django/project%201/tenancy/management/commands/create_school_user.py#L17-L27), [tenancy/management/commands/create_school_user.py](file:///C:/RebuildEden/django/project%201/tenancy/management/commands/create_school_user.py#L209-L229):
   - `ROLE_CHOICES` omits `DOMESTIC_HEAD`, `ACADEMIC_HEAD`, `HOD`, `FORM_MASTER`, `MEDICAL` (has `medical` but omits `TEACHER`, `COUNSELLOR`, etc.), and `HOUSEMASTER_ROLES` omits `house-tutor` (`L210, L222–L225` raises `CommandError` when `--house` is passed with `--role house-tutor` — creating `HOUSE_TUTOR` accounts with no `HouseMaster` / dormitory link that immediately fail `get_house_scope()`).
   - *Fix:* Support all `StaffRole` choices (`domestic-head`, `academic-head`, `hod`, `form-master`, `teacher`, `counsellor`, `house-tutor` with optional/required `--house`) and delegate assignment syncing cleanly.
3. **MOD-08 [MEDIUM — Confirmed Defect] Staff Invite Redemption (`POST /api/v1/auth/invites/redeem/`) Crashes on Duplicate `staff_id` & Leaves Dormitory Scope Empty** — [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L430-L455) (`redeem_invite`):
   - `redeem_invite` creates `HouseMaster(staff_id=invite.staff_id or ..., ...)` directly without checking `HouseMaster.staff_id` uniqueness (`IntegrityError` -> HTTP 500), does not normalize `phone_number` via `normalize_phone_number()`, and never assigns `profile.roll_call_dormitories` for `HOUSEMASTER`/`HOUSE_TUTOR` invites (leaving them unable to run roll call until an admin edits them).
   - *Fix:* Normalize `phone_number`, validate unique `staff_id` (falling back safely on collision), invoke `sync_staff_account_lifecycle()`, and assign the house's default dormitories or expose unambiguous error handling.
4. **MOD-09 [LOW — Confirmed Defect] Missing Workspace Route Mapping for Bulk Room Creation** — [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L1018-L1029) (`_WORKSPACE_URL_ROUTE_MAP`), [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L417-L419):
   - `configuration_rooms_bulk_create` is missing from `_WORKSPACE_URL_ROUTE_MAP`, bypassing `ActiveWorkspaceMiddleware` for multi-hat admins currently in a non-admin workspace.
   - *Fix:* Add `"configuration_rooms_bulk_create": ("admin",)` to `_WORKSPACE_URL_ROUTE_MAP`.

---

### Area 3, 5 & 11: Boarding, Dormitories, Roll Call, Exeats, Gate & Rate Limiting
1. **MOD-10 [MEDIUM — Confirmed Defect] Post-Closure Roll-Call Correction to `ABSENT` Creates Orphaned Absences & Ignores `requires_second_approval`** — [core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L156), [core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L244-L289) (`review_roll_call_correction`), [core/services/roll_call.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call.py#L763-L772):
   - When a closed roll-call entry is corrected *to* `RollCallEntry.Status.ABSENT`, `review_roll_call_correction` updates `RollCallEntry.status = ABSENT` (`L252–L257`) and calls `resolve_pending_absence_follow_ups` (`L264`), **never creating a `RollCallAbsenceFollowUp` or `DisciplinaryRecord`**. Because `resolve_absence_follow_up` (`roll_call.py:L763–L772`) rejects `COMPLETED`/`EXPIRED` sessions, the absence can never be reviewed or converted into a conduct record.
   - Additionally, `requires_second_approval=True` (`L156, L244`) only checks that `evidence` text is non-empty — a single reviewer approves and immediately applies the change with no second approver step. *(Full two-approver workflow expanded in [GAP-03](#gap-03).)*
   - *Fix:* When `locked.requested_status == RollCallEntry.Status.ABSENT` and `locked.previous_status != ABSENT`, create a `RollCallAbsenceFollowUp` (or allow post-closure `APPROVED` correction follow-ups inside `resolve_absence_follow_up`), and implement explicit first/second approver tracking on `RollCallCorrection`.
2. **MOD-11 [MEDIUM — Confirmed Defect] Unhandled `RateLimitUnavailable` Returns HTTP 500 on Auth, Meta & Website Endpoints** — [website/views.py](file:///C:/RebuildEden/django/project%201/website/views.py#L277) (`demo_request`), [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L108) (`login`), [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L313) (`_enforce_invite_rate_limit`), [core/api/views/meta.py](file:///C:/RebuildEden/django/project%201/core/api/views/meta.py#L51) (`_enforce_public_rate_limit`):
   - `is_rate_limited()` raises `RateLimitUnavailable` when Redis is unreachable (`fail_closed=True` on auth endpoints or `RATELIMIT_FAIL_OPEN=False`). Unlike `public_students.py`, these four call sites do not catch `RateLimitUnavailable`, crashing with HTTP 500 instead of returning a clean `503 Service Unavailable`.
   - *Fix:* Catch `RateLimitUnavailable` in those four views and return HTTP `503` (JSON `APIError(..., status=503)` for API endpoints, rendered 503 template for `website.views.demo_request`).

---

### Area 9 & 10: Timetabling, Teaching, Learning & Assessments
1. **MOD-12 [MEDIUM — Confirmed Data Integrity Defect] Historical Class & Lesson Attendance Overwritten by Today's Live Sick-Bay / Exeat State, & Premature Morning Exeat Locking** — [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1793-L1838) (`_active_exeat_ids_for_students`, `_active_infirmary_ids_for_students`), [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1066-L1076), [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1915-L1929), [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L2040-L2047):
   - `_active_infirmary_ids_for_students` checks `checked_out_at__isnull=True` (ignoring `target_date` completely), and `_active_exeat_ids_for_students` unions currently unreturned movements regardless of `target_date`, plus any `APPROVED` pass overlapping `day_start..day_end` even before `expected_departure` and without excluding `ExeatReconciliation.Outcome.UNUSED` (`L1824`).
   - Because `is_on_exeat` / `is_in_infirmary` overrides `existing` (`L1066–L1076`, `L1915–L1925`), viewing or re-saving a past date's register overwrites historical marks with today's sick-bay/exeat status, and a student with a 4:00 PM weekend pass (or an `UNUSED` pass) is forcibly locked out of being marked `Present` or `Absent` during 8:00 AM lessons.
   - *Fix:* Filter both `SickBayVisit` (`checked_in_at__lte=ref_end` and `Q(checked_out_at__isnull=True) | Q(checked_out_at__gte=ref_start)`) and `Exeat` by actual timestamp overlap (`target_date`/`ref_time`, excluding `Outcome.UNUSED`, and requiring confirmed departure or `expected_departure <= check_time`), and preserve `existing` records on historical dates unless explicitly edited.
2. **MOD-13 [MEDIUM — Confirmed Defect] Form Master Overview Aggregates `TotalAssessment` Across All Terms in Academic Year & Zero-Mark `F9` Inflation** — [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L753-L762) (`get_form_master_class_overview`), [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1232-L1336) (`recalculate_total_assessments`):
   - `get_form_master_class_overview` queries `TotalAssessment.objects.filter(assessment__academic_year=academic_year, assessment__class_group=class_group)` without filtering by `active_term`, multiplying `subjects_assessed` across Terms 1–3 and mixing term averages.
   - `recalculate_total_assessments` creates `0.00 / F9` `TotalAssessment` rows for every enrolled student as soon as an empty `ClassWork` exercise is added, pulling class averages toward `0.00%` before marks are entered.
   - *Fix:* Filter `TotalAssessment` by `assessment__academic_term=active_term` when `active_term` is provided, and only create/rank `TotalAssessment` rows for students who have at least one recorded `ClassWorkMark` or `ExamMark` (deleting stale unassessed `TotalAssessment` rows if marks are removed).

---

### Area 13: Performance, Inefficient Queries & Scalability
1. **MOD-14 [MEDIUM — Confirmed Performance Defect] `mark_all_present` Executes ~1,500 SQL Queries Inside a Row-Locked Transaction** — [core/services/roll_call.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call.py#L597-L629) (`mark_all_present`):
   - Iterates over `eligible_entries` calling `update_entry_status(entry, ...)` one-by-one (`select_for_update` on `RollCallSession`, 3 exeat/sick-bay `SELECT`s, `entry.save()`, and `resolve_pending_absence_follow_ups` **per student** = 5–6 queries × 300 students) while holding a lock on `RollCallSession`.
   - *Fix:* Perform a vectorized `RollCallEntry.objects.filter(pk__in=eligible_ids).update(...)`, bulk-resolve pending `RollCallAbsenceFollowUp` rows in one `.update()`, and bulk-mark linked `DisciplinaryRecord` rows in one query.
2. **MOD-15 [MEDIUM — Confirmed Performance Defect] N+1 Queries on `GET /api/v1/exeats/` & `GET /api/v1/dashboard/` + Full-Table In-Memory Report Pagination** — [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L85-L95), [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L423-L429), [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L104-L108), [core/api/views/reports.py](file:///C:/RebuildEden/django/project%201/core/api/views/reports.py#L229-L242):
   - `EXEAT_QUERYSET` (`exeats.py:L85–L95`) omits `"category"`, while `exeat_summary` (`serializers.py:L221`) reads `exeat.category` on every row (25+ N+1 queries per page).
   - `dashboard.py:L104–L108` serializes `get_approvable_pending_for_user(user)[:5]` without `select_related("student", "category", "movement")`.
   - `exeats.py:L428` computes `sum(review.is_overdue for review in pending)` in Python across all pending reviews instead of `.filter(due_at__lte=timezone.now()).count()`.
   - `core/api/views/reports.py` (`_paginate_report_rows`) materializes 100% of historical rows across the entire tenant in Python (`get_detailed_report`) on every page request before slicing `rows[start:end]`.
   - *Fix:* Add `"category"` to `EXEAT_QUERYSET` and `dashboard.py`, replace the Python `overdue_count` loop with `.filter(due_at__lte=timezone.now()).count()`, and support sliced/bounded row fetching in `core/api/views/reports.py`.
3. **MOD-16 [LOW — Confirmed Redundant Code] Dead Cache Eviction Key in `invalidate_header_context_cache` & Unreferenced `dashboard_tabs.js`** — [core/context_processors.py](file:///C:/RebuildEden/django/project%201/core/context_processors.py#L66-L91), [static/js/dashboard_tabs.js](file:///C:/RebuildEden/django/project%201/static/js/dashboard_tabs.js#L1-L105):
   - `context_processors.py:L88–L90` deletes `header_alerts:{schema}:{user_id}` without `:v{header_version}` (never matches `L379`), and `L71, L79, L90` delete `"*:public"` keys that `make_tenant_cache_key` prefixes with the active tenant schema anyway.
   - `static/js/dashboard_tabs.js` (105 lines) is never included in any template.
   - *Fix:* Evict the active `header_alerts:{schema}:v{version}:{user_id}` key using `version_key` and drop the unreachable `:public` calls inside active tenant schemas; remove dead `static/js/dashboard_tabs.js`.

---

### Cross-Module Metric Discrepancy
- **MOD-17 [LOW — Potential Risk / Reporting Inconsistency] `RollCallSession.attendance_rate` vs `reports.py` Attendance Percentage Definition** — [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L3530-L3550) vs [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L36), [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L922-L925), [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L992):
  - On `RollCallSession` (and mobile API `/api/v1/roll-calls/`), `accounted_count` recognizes `ON_EXEAT`, `INFIRMARY`, and `OFFICIAL_ACTIVITY` as authorized, whereas `reports.py` computes `Present / Total Expected` (counting hospitalized and approved-exeat students against the house's attendance percentage) and omits `RollCallSession.Status.EXPIRED` from `_ROLL_CALL_STATUS_LABELS` (`reports.py:L36`) and `incomplete_sessions` (`reports.py:L992`).
  - *Fix:* Add `"Expired": "Expired (Unfinished)"` to `_ROLL_CALL_STATUS_LABELS`, include `"Expired (Unfinished)"` in `incomplete_sessions`, and display both Physical Presence Rate and Accounted Rate consistently.

---

## 6. Missing or Incomplete Functionality

1. **GAP-01 — No Mobile API (`/api/v1/`) Coverage for Academic, Timetabling, Classroom Attendance, Gradebook, or Teacher Conduct Workflows** ([core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py)):
   - While boarding, gate, roll call, exeats, housing, reports, and configuration have comprehensive `/api/v1/` endpoints, there are **zero API endpoints** for `TimeTable` / `Schedule`, `TeacherPreference`, `TeacherAttendance`, `ClassAttendance` (Form Master daily register), `LessonAttendance`, `Assessment` / `ClassWork` / `Examination` marks, or `TeacherIncidentReport`. Mobile app users holding `TEACHER`, `FORM_MASTER`, `HOD`, or `ACADEMIC_HEAD` roles cannot use academic features natively.
2. **GAP-02 — No Mobile API Endpoints for Sick Bay (`SickBayVisit`) or Gate Visitor Register (`GateVisitorLog`)** ([core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py) vs [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L11725-L11969)):
   - Both `SickBayVisit` (`/operations/sick-bay/`) and `GateVisitorLog` (`/operations/gate/visitors/`) exist in web views only; `MEDICAL` and `GATE_OFFICER` staff on mobile have no `/api/v1/` endpoints for clinic admissions/checkouts or campus visitor logging.
3. **GAP-03 — Incomplete Two-Person Approval on Sensitive Post-Closure Roll-Call Corrections** ([core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L156), [core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L244-L290)):
   - `RollCallCorrection.requires_second_approval` is persisted and serialized to the API (`serializers.py:L530`), but `review_roll_call_correction` applies the correction after a single reviewer's approval (only checking `evidence` presence).
4. **GAP-04 — No Student Terminal Report Card / Broadsheet Aggregation or PDF Export** ([core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1232-L1336)):
   - `Assessment` computes per-subject `TotalAssessment` (30% SBA + 70% Exam, WASSCE grade `A1`–`F9`, subject rank), but there is no termly student report card generator, class broadsheet export, or parent-facing terminal report view.
5. **GAP-05 — No Background Task Queueing for Timetable Generation** ([core/timetable_views.py](file:///C:/RebuildEden/django/project%201/core/timetable_views.py#L294-L330)):
   - `GeneticTimetableGeneratorV2` has `progress_callback` support built in, but lacks a Celery task wrapper and frontend progress bar.

---

## 7. Prioritized Recommendations

### Tier 1 — Immediate (Safeguarding, Access Control & HTTP 500 Crashes)
1. **Lock down `roll_call_print_sheet_view` (AUD-01):** Add `@role_required(*ROLL_CALL_ROLES)`, `@tenant_feature_required("roll_call")`, and `filter_queryset_by_roll_call_dormitory`.
2. **Fix `ExeatReconciliation` (`STUDENT_OUT`) across WhatsApp & Mobile Gate (AUD-02):** Check `exeat.reconciliation` in `_build_student_status_reply`, `_active_exeat`, `_gate_flags`, and `dashboard.py`, and fix `User` JSON serialization in `gate.py:_movement_data`.
3. **Fix `_scoped_students` subquery bug in `/api/v1/students/` (AUD-03):** Preserve `_student_queryset()` annotations and `select_related` to eliminate the `FieldError` HTTP 500 and N+1 storm.
4. **Scope teacher exeat visibility & confirmations to assigned classes (AUD-04) and guard stale `HouseMaster` role computation (AUD-08).**
5. **Fix HTMX v4 event names across all 5 JS files (AUD-13 / FB-01):** Restore submit-button unlocking, gate QR auto-refocus, page loading bar, and error telemetry.

### Tier 2 — Short-Term Sprint (Data Integrity, Security Hardening & Workflow Bugs)
6. **Enforce `validate_password()` & token revocation on all staff password paths (AUD-06), and pass academic duty fields in `PATCH /api/v1/configuration/staff/<id>/` (AUD-07).**
7. **Fix `student_import.py` (AUD-05):** Check `Student.all_objects`, normalize guardian phone numbers before lookup/`bulk_create`, set `public_token_expires_at` on new students, and invalidate `sidebar_houses` cache.
8. **Move `enqueue_group_campaign_whatsapp` from the reject branch to the approve branch in `decide_group_sms_campaign` (AUD-10), and expand WhatsApp `STOP` opt-out to all matching `Guardian` rows (SEC-06).**
9. **Fix `subject_assessment_view` permissions so HODs/Academic Heads/Admins can view and lock gradebooks (AUD-11), and fix date-bounded exeat/sick-bay checks in `teaching_learning.py` (MOD-12) + term-scoped `TotalAssessment` filtering (MOD-13).**
10. **Clear offline Cache Storage / `localStorage` on logout and namespace draft/offline keys per user & host (AUD-09).**
11. **Wrap unhandled exceptions in `core/api/views/sms.py`, `roll_call.py`, and `RateLimitUnavailable` callers (AUD-14, MOD-11).**

### Tier 3 — Medium-Term Hardening (Scalability, CSP Enforcement & Platform Polish)
12. **Offload `GeneticTimetableGeneratorV2` and inbound WhatsApp webhook processing to Celery tasks (AUD-12 / GAP-05, AUD-15), and vectorize `mark_all_present` (MOD-14).**
13. **Migrate `alpine.min.js` to `@alpinejs/csp`, remove inline `style=` attributes, add nonces to `<script>` tags, and enable enforcing CSP in production (AUD-16).**
14. **Fix CI `production` check env vars and add `tenancy`, `website`, and `schoolsystem` test suites to `.github/workflows/tenant-postgres-integration.yml` (MOD-02), restore `INFO`/`WARNING` logging levels in `settings/base.py` (MOD-01), and remove dead `FormMasterAssignment.delete()` (MOD-06), `sms_utils.py` (MOD-05), and `dashboard_tabs.js` (MOD-16).**

---

## 8. Overall Project Health Assessment

| Dimension | Rating | Assessment Summary |
| :--- | :---: | :--- |
| **Multi-Tenant & Schema Architecture** | **Strong** | Clean `django-pgschemas` isolation, verified-domain middleware, tenant-scoped storage and cache keys; needs public-host allowlisting for telemetry and schema routing for WhatsApp webhooks. |
| **Data Model & Transactional Integrity** | **Good** | Rich relational constraints, `CheckConstraint`s, UUID public tokens, and `select_for_update` concurrency guards; undermined in spots by `ActiveStudentManager` blind spots in CSV import and duplicate `FormMasterAssignment.delete()`. |
| **Core Boarding, Exeat & Gate Domain** | **Good (with Targeted Defects)** | Deep domain modeling (guardian consent, night-window blocks, maker-checker SMS, emergency reviews, roll-call reconciliations); primary risk is inconsistent handling of `ExeatReconciliation(STUDENT_OUT)` across WhatsApp and mobile endpoints. |
| **Security, Auth & Role Isolation** | **Needs Attention** | Strong session/token primitives and explicit API serializers, but undermined by `roll_call_print_sheet_view` missing role checks, unscoped teacher exeat access, password validator bypasses, stale `HouseMaster` role inheritance, and shared-browser PII caching. |
| **Timetabling & Teaching/Learning** | **Good** | Well-structured solver and WASSCE SBA/exam model; needs async Celery execution for generation, HOD/Academic Head gradebook view access, and date-accurate sick-bay/exeat attendance checks. |
| **Frontend & Mobile API Integration** | **Moderate** | Clean template hygiene (0 broken URLs, 0 unsafe HTML sinks), but the HTMX v4 upgrade silently broke 5 JS event listeners, and academic/sick-bay/visitor workflows lack `/api/v1/` parity. |

**Overall Verdict:** The codebase demonstrates **mature domain engineering, thoughtful Ghanaian SHS operational modeling, and strong database concurrency practices**, and is **not** in need of architectural rewrites. Addressing the **Tier 1 and Tier 2 defects** — almost all of which are localized, surgical fixes — will bring the platform to a high standard of production safety, child-welfare reliability, and multi-school security.
